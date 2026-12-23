"""A crosstalk group or a channel whose circuit cannot be built is refused before anything is solved (0.7.0),
everything missing at once. Synthetic boards."""

from __future__ import annotations

import dataclasses

import pytest
from test_si_crosstalk_real import _own_cache, ibis_project, project, with_capacitor  # noqa: F401
from test_si_group import STEP, parallel

from coppernicus.engine.si import xsection
from coppernicus.project import Project, SiPartValue, SiStimulus
from coppernicus.service import ServiceError
from coppernicus.service import si as S
from coppernicus.service import si_crosstalk as XT

LINES = ("VIC", "AGG", "FAR")
PITCH = 0.7
VALUE, RESISTOR = "10k", "Resistor_SMD:R_0402_1005Metric"
LISTED = [{"channel": "AGG", "direction": "rise"}]


def pulled_up(folder, parts, **group):
    """Three lines; ``parts``: reference -> (its line, the rail it ends on, its rail_v)."""
    def extra(b):
        for k, (ref, (net, rail, _)) in enumerate(parts.items()):
            x, y = 10.0 + 5.0 * k, LINES.index(net) * PITCH
            b.square_pad(ref, "1", net, x, y, 0.2, value=VALUE, lib_id=RESISTOR)
            b.square_pad(ref, "2", rail, x, y + 8.0, 0.2, value=VALUE, lib_id=RESISTOR)
    path = project(folder, parallel(*LINES, pitch=PITCH), LINES, extra=extra, **group)
    p = Project.load(path)
    for ch in p.si.channels:
        ch.shunt_parts = {ref: SiPartValue(VALUE, resistance_ohm=1e4, confirmed=True, rail_v=rail_v)
                          for ref, (net, _, rail_v) in parts.items() if net == ch.name}
    p.save(path)
    return path


@pytest.fixture
def no_solve(monkeypatch):
    """No field solve and no search for neighbours."""
    for owner, name in ((XT, "_rank"), (xsection, "solve"), (xsection, "solve_vacuum_nested")):
        monkeypatch.setattr(owner, name, lambda *a, _n=name, **k: pytest.fail(f"{_n} was called"))


def refused(path, **kw):
    with pytest.raises(ServiceError) as e:
        XT.solve_crosstalk(path, quick=True, workers=1, out_dir=path.parent / "out", **kw)
    return e.value


def test_two_missing_rail_voltages_of_the_victim_in_one_message(tmp_path, no_solve):
    e = refused(pulled_up(tmp_path, {"R71": ("VIC", "+3V3", None), "R72": ("VIC", "+1V8", None)}))
    assert e.code == "si_channel_blocked"
    assert "channel VIC: cannot be built: " in e.message and e.message.count("give rail_v for") == 2
    assert all(x in e.message for x in ("R71", "+3V3", "R72", "+1V8"))


def test_the_victim_and_a_listed_aggressor_in_one_message(tmp_path, no_solve):
    e = refused(pulled_up(tmp_path, {"R71": ("VIC", "+3V3", None), "R72": ("AGG", "+3V3", None)},
                          aggressors=LISTED))
    assert "channel VIC: " in e.message and "channel AGG: " in e.message
    assert "rail_v for R71" in e.message and "rail_v for R72" in e.message


def test_the_early_message_is_the_builds(tmp_path, monkeypatch):
    path = pulled_up(tmp_path, {"R71": ("VIC", "+3V3", None)}, aggressors=LISTED)
    early = refused(path)
    monkeypatch.setattr(XT, "_checked", lambda ctx, g: g)
    late = refused(path)
    assert (early.code, early.message, early.hint) == (late.code, late.message, late.hint)


@pytest.mark.parametrize("role", ["driver", "receiver"])
def test_a_model_that_is_not_in_the_library(tmp_path, monkeypatch, no_solve, role):
    path = ibis_project(tmp_path, monkeypatch, ("typ",), ("typ",))
    p = Project.load(path)
    vic = p.si.channels[0]
    if role == "receiver":                             # the driver a simple one: the receiver's file alone
        (tmp_path / "simple").mkdir()
        vic.driver = Project.load(pulled_up(tmp_path / "simple", {})).si.channels[0].driver
        p.save(path)
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path / "empty"))
    doc = XT.solve_crosstalk(path, quick=True, workers=1, out_dir=tmp_path / "out")
    (g,) = doc["groups"]
    assert doc["verdict"] == "not_judged" and g["error"]["code"] == "si_ibis_not_in_library"
    assert "channel VIC: " in g["error"]["message"]


def test_a_candidate_that_is_not_chosen_refuses_nothing(tmp_path):
    parts = {"R71": ("FAR", "+3V3", None)}
    path = pulled_up(tmp_path, parts, max_aggressors=1)
    doc = XT.solve_crosstalk(path, quick=True, workers=1, out_dir=tmp_path / "out")
    (g,) = doc["groups"]
    assert [a["channel"] for a in g["aggressors"] if a["state"] == "simulated"] == ["AGG"]
    (said,) = [w for w in g["warnings"] if "channel FAR: cannot be built" in w]
    assert "R71" in said and said.endswith("the group is refused if the ranking chooses it")


def test_a_group_that_can_be_built_is_not_refused(tmp_path):
    path = pulled_up(tmp_path, {"R71": ("VIC", "+3V3", 3.3)}, aggressors=LISTED)
    doc = XT.solve_crosstalk(path, quick=True, workers=1, out_dir=tmp_path / "out")
    assert "error" not in doc["groups"][0] and doc["groups"][0]["runs"]


# ---------------------------------------------------------------------- one line alone (si solve)

def with_stimulus(path, *unconfirmed):
    """The project's channels with a step each; the receivers of ``unconfirmed`` not confirmed."""
    p = Project.load(path)
    for ch in p.si.channels:
        ch.stimulus = SiStimulus(**STEP)
        if ch.name in unconfirmed:
            ch.receivers = [dataclasses.replace(r, confirmed=False) for r in ch.receivers]
    p.save(path)
    return path


def solve_lines(path, *names):
    return S.solve_si(path, list(names) or None, quick=True, workers=1, out_dir=path.parent / "out")


def test_a_line_with_a_series_capacitor_is_refused_before_its_extraction(tmp_path, monkeypatch, no_solve):
    path = with_stimulus(with_capacitor(tmp_path))
    monkeypatch.setattr(S, "extraction_estimate", lambda *a, **k: pytest.fail("nothing may be walked"))
    with pytest.raises(ServiceError, match="AC: not extracted: series capacitor C1: such a line is not") as e:
        solve_lines(path, "AC")
    assert e.value.code == "si_channel_blocked"


def test_a_line_with_an_unconfirmed_end_is_refused_before_its_extraction(tmp_path, no_solve):
    path = with_stimulus(pulled_up(tmp_path, {}), "VIC")
    with pytest.raises(ServiceError, match=r"VIC: not extracted: not confirmed: receiver R1\.1") as e:
        solve_lines(path, "VIC")
    assert e.value.code == "si_channel_blocked"


def test_all_that_a_line_misses_is_in_one_message(tmp_path, no_solve):
    parts = {"R71": ("VIC", "+3V3", None), "R72": ("VIC", "+1V8", None)}
    with pytest.raises(ServiceError) as e:
        solve_lines(with_stimulus(pulled_up(tmp_path, parts), "VIC"), "VIC")
    assert e.value.code == "si_channel_blocked" and e.value.message.count("give rail_v for") == 2
    assert e.value.message.count("R1.1") == 1


def test_the_other_lines_are_still_solved(tmp_path):
    doc = solve_lines(with_stimulus(with_capacitor(tmp_path)))
    by_name = {c["name"]: c for c in doc["channels"]}
    assert by_name["AC"]["error"]["code"] == "si_channel_blocked"
    assert all("error" not in by_name[n] and by_name[n]["corners"] for n in ("VIC", "AGG"))
