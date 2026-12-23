"""The waveform verdicts of a line with tight arcs, whose Z0 and delay have no known error: the arcs are moved
by 35 % and 20 % on the line's own circuit, and from 1 % of the swing on nothing passes. Synthetic boards and
models only."""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
from test_si_crosstalk_real import EXAMPLES
from test_si_group import channel, confirmed

from coppernicus import si_verdicts as V
from coppernicus.engine import synthetic as SY
from coppernicus.engine.si import build as B
from coppernicus.engine.si import segmentation as sg
from coppernicus.engine.si import solve as so
from coppernicus.engine.si.circuit import TLine
from coppernicus.project import Project
from coppernicus.service import si as S
from coppernicus.service.session import Session

ARCS = "tight arcs have no known error"
#: The plane's layer, the arcs' radius, the track's width: the cut's edge near the line, and hiding the plane.
KINDS = {"near": (SY.IN1, 0.15, 0.13), "deep": (SY.B, 0.3, 0.3)}


@pytest.fixture(scope="module", autouse=True)
def _own_cache(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))
        mp.setattr(SY.SiLine, "PAD", 0.2)
        yield


def line(folder, kind="deep", edge=1e-10, r_out=50.0, arcs=1, vinl=0.3, vinh=0.7, limits=None, apart=1.0):
    """The project of a line with ``arcs`` quarter turns, ``apart`` mm apart (0 arcs: straight)."""
    layer, r, width = KINDS[kind]
    x, y, right, s, points = 10.0, 0.0, True, math.sin(math.pi / 4), [(0.0, 0.0), (10.0, 0.0)]
    for k in range(arcs):
        mid = (x + r * s, y + r - r * s) if right else (x + r - r * s, y + r * s)
        points.append(((x, y), mid, (x + r, y + r)))
        right, step = not right, 10.0 if k == arcs - 1 else apart
        x, y = (x + r + step, y + r) if right else (x + r, y + r + step)
        points.append((x, y))
    SY.save_snapshot(SY.lines_board("arcs", {"VIC": [(SY.F, points)]}, planes=(), width={"VIC": width},
                                    extra=lambda b: SY._si_plane(b, layer, (-40.0, -40.0, 60.0, 60.0))),
                     folder / "board.kipi.json")
    ch = confirmed(channel(1, "VIC", stimulus={"kind": "step", "stop_s": 3 * edge}))
    ch["driver"]["simple"].update(r_out_ohm=r_out, edge_10_90_s=edge)
    ch["receivers"][0].update(simple={"c_in_f": 1e-12}, thresholds={"vinl_v": vinl, "vinh_v": vinh})
    path = folder / "p.coppernicus.yml"
    Project.from_dict({"board": "board.kipi.json", "si": {"channels": [dict(ch, limits=limits or {})]}},
                      path).save(path)
    return path


def solve(path, **kw):
    """(the channel's document, its corners)."""
    d = S.solve_si(path, workers=1, out_dir=path.parent / "out", **(kw or {"quick": True}))["channels"][0]
    return d, d["corners"]


def only(corners):
    (got,) = corners.values()
    return got


@pytest.mark.parametrize("kind, arcs", [("near", 3), ("deep", 3)])
def test_a_fast_edge_through_tight_arcs_does_not_pass(tmp_path, kind, arcs):
    d, corners = solve(line(tmp_path, kind, 1e-10, arcs=arcs))
    c = only(corners)
    assert d["verdict"] == c["verdict"] == "not_judged" and c["accuracy"]["arcs_change_pct_of_swing"] > 1.0
    judged = [v for v in c["verdicts"] if v["limit"] is not None]
    assert judged and all(v["verdict"] == "not_judged" and ARCS in v["reason"] for v in judged)
    assert "of VIC" in judged[0]["reason"] and "a pass needs less than 1 %" in judged[0]["reason"]


@pytest.mark.parametrize("kind", KINDS)
def test_a_slow_edge_passes_and_the_arcs_are_named(tmp_path, kind):
    d, corners = solve(line(tmp_path, kind, 1e-9))
    c = only(corners)
    assert d["verdict"] == c["verdict"] == "pass" and 0.0 < c["accuracy"]["arcs_change_pct_of_swing"] < 0.98
    assert not any(ARCS in v["reason"] for v in c["verdicts"])
    assert any("tight arc: its cut stops" in str(w) for w in c["warnings"] + S.channel_warnings(ready(
        line(tmp_path, kind, 1e-9))))


def ready(path, **hooks):
    file, proj, board, _, (plan,), blocked, _ = S.load_channels(path, None, Session())
    assert not blocked
    return S.prepare_channel(board, proj, plan, S.project_stackup(board, proj, file.name),
                             S.project_settings(proj, quick=True), proj.si.options.window_mm,
                             S.default_cache(), 1, None, None, hooks=S.RunHooks(**hooks))


def test_a_fail_stays_a_fail_and_names_the_arcs(tmp_path):
    d, corners = solve(line(tmp_path, "deep", 1e-10, 15.0, limits={"overshoot_v": 0.01}))
    found = [v for v in only(corners)["verdicts"] if v["item"] == "overshoot_v" and v["limit"] is not None]
    assert d["verdict"] == "fail" and [v["verdict"] for v in found] == ["fail"] and ARCS in found[0]["reason"]


def test_a_line_without_tight_arcs_is_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(sg, "circuits_change", None)
    d, corners = solve(line(tmp_path, arcs=0))
    assert d["verdict"] == "pass" and "arcs_change_pct_of_swing" not in only(corners)["accuracy"]


@pytest.mark.parametrize("change, held", [(0.97, False), (0.98, True), (math.nan, True)])
def test_a_change_close_to_the_limit_or_unknown_holds_a_pass_back(tmp_path, monkeypatch, change, held):
    monkeypatch.setattr(sg, "circuits_change", lambda *a, **k: change / 100.0)
    c = only(solve(line(tmp_path, "deep", 1e-9))[1])
    assert (c["verdict"] == "not_judged") == held
    shown = c["accuracy"]["arcs_change_pct_of_swing"]
    assert shown is None if math.isnan(change) else shown == pytest.approx(change)


def test_a_stricter_time_step_target_is_the_arcs_limit_too(tmp_path, monkeypatch):
    path = line(tmp_path, "deep", 1e-9)
    p = Project.load(path)
    p.si.options = dataclasses.replace(p.si.options, waveform_error_pct_of_swing=0.5)
    p.save(path)
    monkeypatch.setattr(sg, "circuits_change", lambda *a, **k: 0.006)
    c = only(solve(path)[1])
    assert c["verdict"] == "not_judged" and any("less than 0.5 %" in v["reason"] for v in c["verdicts"])


def keeps_each_z0(built):
    """Whether every section is a line, or part of one of its own Z0."""
    z0 = {(s.path, s.segment): s.z0_ohm for s in built.sections}
    return all(s.how == B.LINE or (s.how == B.MERGED and z0[s.path, s.into] == s.z0_ohm)
               for s in built.sections)


def simulated(r):
    """The largest change (% of the swing) between the transients of ``r``'s circuit and of those with the
    arcs moved, each section with its own Z0, the time step's error out of the way."""
    def volts(built):
        v = dataclasses.replace(r, built=built, waveform_error_pct_of_swing=0.1, arcs_moved=None, views={},
                                corners=r.corners[:1], order=[],
                                start=so.start_step(built.circuit, r.t_r_s, 1.0))
        (w,) = S.run_corners(v, True, None, None)[2]
        return w.times_s, w.voltages_v
    first, *moved_ones = r.arcs_moved()
    assert all(keeps_each_z0(b) for b in (first, *moved_ones))
    (t, base), worst = volts(first), 0.0
    for b in moved_ones:
        t1, moved = volts(b)
        inside = t <= t1[-1]
        worst = max([worst, *(float(np.abs(np.interp(t[inside], t1, moved[p]) - base[p][inside]).max())
                              for p in base)])
    return 100.0 * worst / (r.v_high_v - r.v_low_v)


@pytest.mark.parametrize("edge, r_out, arcs", [(1.5e-10, 5.0, 2), (3e-10, 15.0, 2), (1e-9, 5.0, 1)])
def test_the_computed_change_is_the_simulated_one(tmp_path, edge, r_out, arcs):
    r = ready(line(tmp_path, "deep", edge, r_out, arcs=arcs))
    want = simulated(r)
    assert want > 1.0 and S._arcs_change_pct(r, None) == pytest.approx(want, rel=0.05)


def test_an_arc_merged_into_the_track_beside_it_still_counts(tmp_path):
    """On a slow edge the solved circuit merges the short arcs into the straight track and so drops their Z0;
    the check does not: 0.0604 V is a limit the arcs' error can pass (0.0621 V against the reported 0.049)."""
    path = line(tmp_path, "deep", 2e-9, 5.0, arcs=4, apart=0.5, limits={"overshoot_v": 0.0604})
    r = ready(path)
    assert any(s.how == B.MERGED for s in r.built.sections)
    c = only(solve(path)[1])
    (got,) = [v for v in c["verdicts"] if v["item"] == "overshoot_v" and v["limit"] is not None]
    assert got["value"] < 0.0604 and got["verdict"] == "not_judged" and ARCS in got["reason"]
    assert c["accuracy"]["arcs_change_pct_of_swing"] > 1.2


def test_the_circuits_of_the_check_keep_the_z0_of_every_section(tmp_path):
    r = ready(line(tmp_path, "deep", 2e-9, 5.0, arcs=4, apart=0.5))
    builds = r.arcs_moved()
    assert len(builds) == 9 and all(keeps_each_z0(b) for b in builds)
    delay = [sum(s.line_delay_s for s in b.sections if s.how == B.LINE) for b in (r.built, builds[0])]
    assert delay[0] == pytest.approx(delay[1], rel=1e-9)


def test_two_circuits_and_a_line_replaced_in_one_agree(tmp_path):
    """The change between two circuits is that of the same line replaced by a piece of other Z0 and delay."""
    r = ready(line(tmp_path, arcs=0))
    a, nodes = r.built.circuit, tuple(r.built.probes.values())
    one = max((e for e in a.elements if isinstance(e, TLine)), key=lambda e: e.delay_s)
    b = dataclasses.replace(a, elements=tuple(
        dataclasses.replace(e, z0_ohm=1.2 * e.z0_ohm, delay_s=0.9 * e.delay_s) if e is one else e
        for e in a.elements))
    kw = dict(t_r_s=r.t_r_s, stop_s=r.window_stop_s, steps=sg.stimulus_steps(r.stimulus.pwl))
    want = sg.cells_change(a, [{one.name: ((0.9, 1.2),)}], nodes, **kw)
    assert want > 0.01 and sg.circuits_change(a, nodes, [(b, nodes)], **kw) == pytest.approx(want, rel=1e-9)
    assert sg.circuits_change(a, nodes, [(a, nodes)], **kw) == 0.0


def test_each_ibis_corner_has_its_own_change(tmp_path, monkeypatch):
    """Not below the simulated one: the driver is taken as two resistances, the larger change kept."""
    from coppernicus.service import ibis as LIB
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path / "ibis"))
    LIB.import_ibis(str(EXAMPLES / "synthetic_io33.ibs"))
    (tmp_path / "board").mkdir()
    path = line(tmp_path / "board", "deep", 1e-9, arcs=8)
    p, example = Project.load(path), Project.load(EXAMPLES / "si-ibis.coppernicus.yml").si
    p.si.models = [dataclasses.replace(m, package_model="", package_pkg=None) for m in example.models]
    ch, ends = p.si.channels[0], example.channels[0]
    ch.driver = dataclasses.replace(ends.driver, pin=ch.driver.pin, corners=("typ", "min", "max"))
    ch.receivers = [dataclasses.replace(ends.receivers[0], pin=ch.receivers[0].pin)]
    p.save(path)
    r = ready(path)
    change = {k: S._arcs_change_pct(v, None) for k, v in r.views.items()}
    assert change["typ"] >= simulated(r.views["typ"]) > 1.0
    assert set(change) == {"typ", "min", "max"} and len(set(change.values())) == 3
    _, corners = solve(path)
    for k, c in corners.items():
        assert c["accuracy"]["arcs_change_pct_of_swing"] == pytest.approx(change[k])
        assert not any(v["verdict"] == "pass" for v in c["verdicts"]) or change[k] < 0.98


def test_a_sweep_moves_the_arcs_of_each_run(tmp_path):
    """The run's own edits (here a capacitive load) are in the circuits with the arcs moved."""
    path = line(tmp_path, "deep", 1e-10, 15.0)
    nominal = ready(path)
    from coppernicus.service.si_sweep import _with_c_load
    loaded = ready(path, reuse=nominal, edit_built=_with_c_load(2e-11, ["R1.1"]))
    assert S._arcs_change_pct(loaded, None) < 0.5 * S._arcs_change_pct(nominal, None)


def test_only_passes_are_held_back():
    def item(name, verdict, reason=""):
        return V.Verdict(name, "R1.1", "rising", 0, 1.0, 2.0, "max", None, verdict, reason)
    got = V.without_passes([item("a", V.PASS), item("b", V.FAIL, "1 V over"), item("c", V.NOT_JUDGED, "x")],
                           "arcs")
    assert [(v.verdict, v.reason) for v in got] == [
        (V.NOT_JUDGED, "arcs"), (V.FAIL, "1 V over; arcs"), (V.NOT_JUDGED, "x")]
