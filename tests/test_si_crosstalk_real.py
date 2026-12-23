"""The crosstalk service (0.7.0) with the real engine, on small synthetic boards at the quick level: the noise
of a whole group against the exact solution of the pair (``si_refs.crosstalk``), and the cases where a line
hidden or left out would make a pass wrong."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pytest
import shapely
from shapely.geometry import Point, box
from si_refs import crosstalk as xt
from si_refs import lattice
from test_si_group import EDGE_10_90_S, LENGTH_MM, R_OUT, SWING_V, channel, confirmed, parallel

from coppernicus import crosstalk_results as X
from coppernicus.engine import synthetic as SY
from coppernicus.engine.si import coupled, sections
from coppernicus.project import Project, SiAggressor
from coppernicus.service import ServiceError
from coppernicus.service import si as S
from coppernicus.service import si_crosstalk as XT
from coppernicus.service import si_group as G

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "si"
OTHER = {"swing_v": SWING_V, "edge_10_90_s": EDGE_10_90_S, "confirmed": True}


@pytest.fixture(scope="module", autouse=True)
def _own_cache(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))
        mp.setattr(SY.SiLine, "PAD", 0.2)               # small pads: a line's end is an end
        yield


def project(folder, lines, names, *, planes=(SY.IN1,), extra=None, **group):
    """``lines`` with a channel on each of ``names``, none with a stimulus, and the group G on VIC."""
    SY.save_snapshot(SY.lines_board("si_crosstalk", lines, planes=planes, extra=extra),
                     folder / "board.kipi.json")
    channels = [confirmed({k: v for k, v in channel(i, n).items() if k != "stimulus"})
                for i, n in enumerate(lines, 1) if n in names]
    cfg = {"name": "G", "victim": "VIC", "aggressors": "auto", "other_nets": OTHER, **group}
    path = folder / "p.coppernicus.yml"
    Project.from_dict({"board": "board.kipi.json", "si": {"channels": channels, "crosstalk": [cfg]}},
                      path).save(path)
    return path


def solve(path, **kw):
    doc = XT.solve_crosstalk(path, quick=True, workers=1, out_dir=path.parent / "out", **kw)
    return doc["groups"][0]


def striplines(*nets, pitch=0.25):
    """Lines side by side on In2.Cu, between two planes."""
    return {n: [(SY.IN2, ((0.0, k * pitch), (LENGTH_MM, k * pitch)))] for k, n in enumerate(nets)}


STRIP = {"planes": (SY.IN1, SY.B)}


def by_net(g):
    return {a["net"]: a for a in g["aggressors"]}


# ---------------------------------------------------------------------- against the exact solution

def test_the_noise_of_a_group_is_the_exact_solution_of_the_pair(tmp_path, monkeypatch):
    seen, solving = [], coupled.section_matrices
    monkeypatch.setattr(coupled, "section_matrices",
                        lambda *a, **k: seen.append(solving(*a, **k)) or seen[-1])
    held = S.SiHeld()
    path = project(tmp_path, parallel("VIC", "AGG"), ("VIC", "AGG"))
    g = solve(path, held=held)
    ((m,),) = seen
    ell, c = (0.5 * (a + a[::-1, ::-1]) for a in (m.l_h_per_m, m.c_f_per_m))
    ends = xt.PiTermination(R_OUT), xt.PiTermination(1e9)
    assert [(r["victim_state"], r["aggressor_edge"]) for r in g["runs"]] == [
        ("low", "rising"), ("low", "falling"), ("high", "rising"), ("high", "falling")]
    for run, w in zip(g["runs"], held.waves["G"], strict=True):
        v0, v1 = (0.0, SWING_V) if run["aggressor_edge"] == "rising" else (SWING_V, 0.0)
        exact = xt.symmetric_pair_voltages(
            np.asarray(w.times_s), l_h_per_m=ell, c_f_per_m=c, length_m=LENGTH_MM * 1e-3, near=ends[0],
            far=ends[1], source=lattice.Ramp(v0_v=v0, v1_v=v1, t0_s=0.0, rise_s=EDGE_10_90_S / 0.8))
        near, far = run["ends"]
        for end, true in ((near, exact.near_2_v), (far, exact.far_2_v)):
            assert end["level_v"] == pytest.approx(0.0 if run["victim_state"] == "low" else SWING_V)
            assert end["peak_above_v"] == pytest.approx(true.max(), rel=0.05)
            assert end["peak_below_v"] == pytest.approx(-true.min(), rel=0.05)
    peaks = [r["ends"][1][k] for r in g["runs"] for k in ("peak_above_v", "peak_below_v")]
    assert g["worst"]["peak_v"] == max(peaks) > 0.04
    assert g["runs"][1]["step_s"] == g["runs"][0]["step_s"]                 # the first run's step, reused
    assert by_net(g)["AGG"]["sections"][0]["path"] == 0 and 0 in held.walks["G"]


def test_only_what_no_section_holds_is_extracted_and_the_estimate_says_so(tmp_path):
    """The lines run side by side but for their ends: the estimate before the ranking is an upper one, the
    result's is what was left."""
    path = project(tmp_path, parallel("VIC", "AGG", "FAR"), ("VIC", "AGG", "FAR"))
    before = XT.crosstalk_estimate(path, quick=True, workers=1)["groups"][0]["extraction"]
    said = []
    doc = XT.solve_crosstalk(path, quick=True, workers=1, out_dir=tmp_path / "out", progress=said.append)
    after = doc["estimate"]["groups"][0]["extraction"]
    assert "at most" in before["text"] and before["channels"] == ["VIC"]
    assert after["channels"][0] == "VIC" and len(after["channels"]) == 3
    assert "outside the coupled sections" in after["text"]
    assert sum("outside the coupled sections (theirs" in t for t in said) == 3


def test_what_no_section_holds_is_added_by_the_estimate(tmp_path, monkeypatch):
    """Over the pads at both ends there is no coupled section. Without the ranking's trace nobody can say how
    much that is, and nothing passes."""
    path = project(tmp_path, striplines("VIC", "AGG", pitch=0.35), ("VIC", "AGG"),
                   limits={"noise_peak_v": 0.2}, **STRIP)
    g = solve(path)
    assert g["verdict"] == "pass" and g["doubts"] == []
    (a,) = g["aggressors"]
    whole = X.open_end_v(a) + X.open_end_error_v(a)
    assert 0.0 < g["noise"]["pads_vias_v"] < 0.2 * whole
    assert 0.9 * X.open_end_v(a) < g["inside_v"] <= X.open_end_v(a) * (1 + 1e-9)
    rank = XT.rank_aggressors
    monkeypatch.setattr(XT, "rank_aggressors", lambda *a, **k: dataclasses.replace(rank(*a, **k), trace=None))
    g = solve(path)
    assert g["verdict"] == "not_judged" and g["doubts"] == []
    assert g["noise"]["pads_vias_v"] is None and "pads and vias" in g["not_judged"][0]["reason"]


def test_a_neighbour_beside_the_victim_s_via_counts(tmp_path):
    """The victim changes layer next to the aggressor's via: no section there, more in the estimate."""
    def lines(vias):
        out = {}
        for k, net in enumerate(("VIC", "AGG")):
            y = 0.7 * k
            out[net] = ([(SY.F, ((0.0, y), (15.0, y))), (SY.B, ((15.0, y), (30.0, y)))] if vias
                        else [(SY.F, ((0.0, y), (30.0, y)))])
        return out
    found = []
    for vias in (False, True):
        folder = tmp_path / str(vias)
        folder.mkdir()
        found.append(solve(project(folder, lines(vias), ("VIC", "AGG"), planes=(SY.IN1, SY.IN2))))
    assert found[1]["noise"]["pads_vias_v"] > 2.0 * found[0]["noise"]["pads_vias_v"] > 0.0


# ---------------------------------------------------------------------- a series capacitor

def with_capacitor(folder, **group):
    """VIC, AC and AGG side by side; AC has a capacitor in the middle, its second net AC_B."""
    lines = {**parallel("VIC", "AGG"), "AC": [(SY.F, ((0.0, -0.7), (14.5, -0.7)))],
             "AC_B": [(SY.F, ((15.5, -0.7), (LENGTH_MM, -0.7)))]}

    def extra(b):
        for pin, net, x in (("1", "AC", 14.5), ("2", "AC_B", 15.5)):
            b.square_pad("C1", pin, net, x, -0.7, 0.2, value="100n",
                         lib_id="Capacitor_SMD:C_0402_1005Metric")
    SY.save_snapshot(SY.lines_board("si_capacitor", lines, extra=extra), folder / "board.kipi.json")
    c1 = {"capacitance_f": 1e-7, "from_value": "100n", "confirmed": True}
    ac = channel(3, "AC", series_parts={"C1": c1})
    ac["receivers"][0]["pin"] = "R4.1"
    channels = [confirmed({k: v for k, v in c.items() if k != "stimulus"})
                for c in (channel(1, "VIC"), channel(2, "AGG"), ac)]
    cfg = {"name": "G", "victim": "VIC", "aggressors": "auto", "other_nets": OTHER, **group}
    path = folder / "p.coppernicus.yml"
    Project.from_dict({"board": "board.kipi.json", "si": {"channels": channels, "crosstalk": [cfg]}},
                      path).save(path)
    return path


@pytest.mark.parametrize("group", [
    {"victim": "AC"}, {"aggressors": [{"channel": "AC", "direction": "rise"}]}])
def test_a_series_capacitor_is_refused_before_any_extraction(tmp_path, monkeypatch, group):
    path = with_capacitor(tmp_path, **group)
    found = solve(path, find_only=True)                      # the neighbours are still ranked
    expected = {"VIC"} if "victim" in group else {"AGG", "AC", "AC_B"}
    assert expected <= {a["net"] for a in found["aggressors"]}
    for call in ("rank_aggressors", "_extraction_estimate", "_prepare"):
        monkeypatch.setattr(XT, call, lambda *a, **k: pytest.fail("nothing may be extracted"))
    with pytest.raises(ServiceError, match="AC: series capacitor C1") as e:
        solve(path)
    assert "--find-only" in e.value.hint


def test_a_neighbour_with_a_series_capacitor_stays_in_the_list_and_blocks_a_pass(tmp_path):
    g = solve(with_capacitor(tmp_path, limits={"noise_peak_v": 5.0}))
    a = by_net(g)["AC"]
    assert a["state"] == "no_channel" and "series capacitor C1" in a["reason"]
    assert by_net(g)["AGG"]["state"] == "simulated" and "AC_B" in by_net(g)
    assert g["verdict"] == "not_judged" and [d for d in g["doubts"] if "series capacitor C1" in d]


def ibis_project(tmp_path, monkeypatch, *corners, **group):
    """VIC and AGG with synthetic 3.3 V buffers without a stimulus, their drivers at ``corners``."""
    from coppernicus.service import ibis as LIB
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path / "ibis"))
    LIB.import_ibis(str(EXAMPLES / "synthetic_io33.ibs"))
    (tmp_path / "board").mkdir()
    path = project(tmp_path / "board", parallel("VIC", "AGG"), ("VIC", "AGG"), **group)
    p, example = Project.load(path), Project.load(EXAMPLES / "si-ibis.coppernicus.yml").si
    p.si.models = [dataclasses.replace(m, package_model="", package_pkg=None) for m in example.models]
    ends = example.channels[0]
    for ch, at in zip(p.si.channels, corners):
        ch.driver = dataclasses.replace(ends.driver, pin=ch.driver.pin, corners=at)
        ch.receivers = [dataclasses.replace(ends.receivers[0], pin=ch.receivers[0].pin)]
    p.save(path)
    return path


ALL = ("typ", "min", "max")


def test_ibis_members_run_every_corner_together(tmp_path, monkeypatch):
    """Each corner with its own swing and Vinl; the corner with the shortest edge is solved first, the runs
    are listed in the corners' order."""
    path = ibis_project(tmp_path, monkeypatch, ALL, ALL)
    solved, run = [], XT._solve_run
    monkeypatch.setattr(XT, "_solve_run", lambda ctx, plan, g, spec, *a: solved.append(
        spec.corner) or run(ctx, plan, g, spec, *a))
    g = solve(path)
    assert list(dict.fromkeys(r["corner"] for r in g["runs"])) == ["typ", "min", "max"]
    assert len(g["runs"]) == 12 and solved[0] == "max" and sorted(solved) == sorted(
        r["corner"] for r in g["runs"])
    high = {r["corner"]: r["ends"][1]["level_v"] for r in g["runs"] if r["victim_state"] == "high"}
    assert all(r["ends"][1]["ended"] for r in g["runs"])
    assert high["min"] < high["typ"] < high["max"]
    assert {v["source"]["kind"] for v in g["verdicts"]} == {"ibis"}


@pytest.mark.parametrize("corners, short", [((ALL, ("min",)), "AGG"), ((("min",), ALL), "VIC")])
def test_a_member_without_a_corner_never_runs_at_another(tmp_path, monkeypatch, corners, short):
    """0.7 V: the weak corner alone is below it with everything added, the strong one is not."""
    g = solve(ibis_project(tmp_path, monkeypatch, *corners, limits={"noise_peak_v": 0.7}))
    assert {r["corner"] for r in g["runs"]} == {v["corner"] for v in g["verdicts"]} == {"min"}
    assert g["verdict"] == "not_judged"
    assert any(short in d and "typ, max" in d for d in g["doubts"])
    assert any(a.startswith("runs: corner min,") for a in g["assumptions"])


@pytest.mark.parametrize("aggressors", ["auto", [{"channel": "AGG", "direction": "rise"}]])
def test_members_without_a_common_corner_are_refused(tmp_path, monkeypatch, aggressors):
    path = ibis_project(tmp_path, monkeypatch, ("min",), ("max",), aggressors=aggressors)
    monkeypatch.setattr(XT, "_prepare", lambda *a: pytest.fail("nothing may be built"))
    with pytest.raises(ServiceError, match="no common corner: VIC min; AGG max"):
        solve(path)


# ---------------------------------------------------------------------- two channels on one net

def bus(folder, order, listed=()):
    """VIC beside BUS, which a weak driver drives from one end and a strong one from the other: two channels,
    in the project in ``order``. Receivers judged at 0.3 V and 0.7 V."""
    path = project(folder, parallel("VIC", "BUS", pitch=0.45), ("VIC", "BUS"))
    p = Project.load(path)
    vic, one = p.si.channels
    vic.receivers[0].thresholds = dataclasses.replace(vic.receivers[0].thresholds, vinl_v=0.3, vinh_v=0.7)
    ends = one.driver.pin, one.receivers[0].pin
    made = {}
    for name, swing_v, (a, b) in (("WEAK", 0.1, ends), ("STRONG", 5.0, ends[::-1])):
        made[name] = dataclasses.replace(
            one, name=name, driver=dataclasses.replace(
                one.driver, pin=a, simple=dataclasses.replace(one.driver.simple, v_low_v=0.0,
                                                              v_high_v=swing_v)),
            receivers=[dataclasses.replace(one.receivers[0], pin=b)])
    p.si.channels = [vic, *(made[n] for n in order)]
    if listed:
        p.si.crosstalk[0].aggressors = [SiAggressor(n, "rise") for n in listed]
    p.save(path)
    return path


ORDERS = [("WEAK", "STRONG"), ("STRONG", "WEAK")]


def test_two_channels_on_one_net_give_the_same_answer_in_any_order(tmp_path):
    found = []
    for k, order in enumerate(ORDERS):
        folder = tmp_path / str(k)
        folder.mkdir()
        g = solve(bus(folder, order))
        found.append((g["verdict"], g["noise"], g["doubts"], by_net(g)["BUS"]))
    assert found[0] == found[1]
    verdict, _, doubts, a = found[0]
    assert verdict == "fail" and a["channel"] == "STRONG"
    assert any("STRONG and WEAK" in d and "BUS" in d for d in doubts)


@pytest.mark.parametrize("order", ORDERS)
def test_the_listed_channel_of_two_is_the_users_choice(tmp_path, order):
    g = solve(bus(tmp_path, order, listed=["WEAK"]))
    assert g["verdict"] == "pass" and g["doubts"] == []
    assert by_net(g)["BUS"]["channel"] == "WEAK"
    assert any("BUS" in a and "STRONG" in a and "left out" in a for a in g["assumptions"])


def cut_at_the_peak(monkeypatch, g):
    """Windows that end when the noise at the receiver of ``g``'s first run is at its peak."""
    end = g["runs"][0]["ends"][1]
    t = end["t_above_s"] if end["peak_above_v"] > end["peak_below_v"] else end["t_below_s"]
    monkeypatch.setattr(G, "window_s", lambda members: t)


def test_a_window_too_short_is_lengthened_until_the_noise_ends(tmp_path, monkeypatch):
    path = project(tmp_path, parallel("VIC", "AGG"), ("VIC", "AGG"))
    long = solve(path)
    cut_at_the_peak(monkeypatch, long)
    short = solve(path)
    assert any("window lengthened" in w for w in short["warnings"])
    assert not any("window lengthened" in w for w in long["warnings"])
    for a, b in zip(long["runs"], short["runs"], strict=True):
        assert b["ends"][1]["ended"]
        for k in ("peak_above_v", "peak_below_v"):
            assert b["ends"][1][k] == pytest.approx(a["ends"][1][k], abs=2e-3)


def test_noise_that_does_not_end_is_not_judged(tmp_path, monkeypatch):
    """Neither without a longer window, nor when the run budget has no room for it."""
    path = project(tmp_path, parallel("VIC", "AGG"), ("VIC", "AGG"), limits={"noise_peak_v": 5.0})
    long = solve(path)
    assert long["verdict"] == "pass"
    cut_at_the_peak(monkeypatch, long)
    run, stops = G.run, []

    def small_budget(*a, stop_s, **k):
        stops.append(stop_s)
        if stop_s > stops[0]:
            assert k["confirm_large"] is False
            raise ServiceError("solve_too_large", "over the budget")
        return run(*a, stop_s=stop_s, **k)
    monkeypatch.setattr(G, "run", small_budget)
    for doublings in (0, 2):
        monkeypatch.setattr(XT, "MAX_DOUBLINGS", doublings)
        g = solve(path, confirm_large=True)
        assert not g["runs"][0]["ends"][1]["ended"] and g["verdict"] == "not_judged"
        assert any("has not ended by the window's end" in n["reason"] for n in g["not_judged"])
    assert any("over the run budget" in w for w in g["warnings"])


# ---------------------------------------------------------------------- the wrong passes

def test_an_aggressor_behind_a_line_not_simulated_does_not_pass(tmp_path):
    """Three striplines, the middle one quiet. With all three solved the noise is over the limit; without the
    middle one its copper is held at 0 V and hides nine tenths of it, and the peak alone is far below."""
    lines, limit = striplines("VIC", "MID", "AGG"), 0.012
    group = {"quiet_nets": ["MID"], "limits": {"noise_peak_v": limit}, **STRIP}
    folders = [tmp_path / n for n in ("three", "two")]
    for f in folders:
        f.mkdir()
    three = solve(project(folders[0], lines, ("VIC", "MID", "AGG"), **group))
    truth = three["noise"]["simulated_v"]
    assert truth - three["noise"]["step_error_v"] > limit and three["verdict"] != "pass"
    assert [(a["channel"], a["switches"]) for a in three["added_lines"]] == [("MID", False)]
    assert three["hidden_aggressors"] == []
    two = solve(project(folders[1], lines, ("VIC", "AGG"), **group))
    n = two["noise"]
    assert n["simulated_v"] < 0.2 * truth and n["simulated_v"] < 0.2 * limit
    assert two["verdict"] == "not_judged" and two["doubts"] == []
    assert two["hidden_aggressors"][0]["hidden_by"] == ["MID"]
    assert n["hidden_v"] > truth                                   # the estimate alone holds the real noise


def test_an_aggressor_left_out_does_not_pass(tmp_path):
    """Two equal aggressors, one on each side: only one simulated, the limit between one and both."""
    path = project(tmp_path, striplines("AGG", "VIC", "AGG2"), ("VIC", "AGG", "AGG2"),
                   limits={"noise_peak_v": 0.235}, **STRIP)
    both = solve(path)
    truth = both["noise"]["simulated_v"]
    assert truth - both["noise"]["step_error_v"] > 0.235 and both["verdict"] != "pass"
    p = Project.load(path)
    p.si.crosstalk[0].max_aggressors = 1
    p.save(path)
    one = solve(path)
    n = one["noise"]
    assert n["total_v"] - n["left_out_v"] < 0.235 < n["total_v"]
    assert one["verdict"] == "not_judged" and n["total_v"] > truth


# ---------------------------------------------------------------------- the netlist

def test_the_netlist_of_a_group_holds_the_coupled_circuit(tmp_path, monkeypatch):
    """At the quick level, only for the test's time."""
    path = project(tmp_path, parallel("VIC", "AGG"), ("VIC", "AGG"))
    settings = S.project_settings
    monkeypatch.setattr(S, "project_settings", lambda p, *a, **k: settings(p, True))
    out = tmp_path / "g.cir"
    doc = S.si_export_spice(path, path=out, group="G", workers=1)
    text = out.read_text(encoding="ascii")
    assert Path(doc["netlist_file"]) == out.resolve() and doc["group"] == "G"
    assert doc["run"].startswith("nominal, victim ")
    assert set(doc["probes"]) == {"D1.1", "R1.1", "D2.1", "R2.1"}
    assert ".tran" in text and str(tmp_path) not in text
    with pytest.raises(ServiceError, match="no corner 'max'"):
        S.si_export_spice(path, path=out, group="G", corner="max", workers=1)
    with pytest.raises(ServiceError, match="no crosstalk group named X"):
        S.si_export_spice(path, path=out, group="X")


# ---------------------------------------------------------------------- a broken return path

def ground(*rects, holes=(), vias=(), openings=()):
    """GND on In1.Cu over ``rects`` (x0, x1) of the board's length without ``openings`` (shapes), and on all
    of In2.Cu; ``holes`` in both, vias ``vias`` (net, x, y)."""
    def extra(b):
        for x0, x1 in rects:
            if openings:
                b.zone("GND", SY.IN1, box(x0, -15.0, x1, 15.0).difference(shapely.union_all(openings)))
            else:
                SY._si_plane(b, SY.IN1, (x0, -15.0, x1, 15.0), holes=holes)
        SY._si_plane(b, SY.IN2, (-5.0, -15.0, 65.0, 15.0), holes=holes)
        for net, x, y in vias:
            b.typed_via(net, x, y, SY.SiLine.LAYERS, "through", SY.SiLine.DRILL, SY.SiLine.VIA)
    return {"planes": (), "extra": extra}


def returns(g):
    return [d for d in g["doubts"] if "return" in d]


def test_a_split_plane_under_two_members_is_no_pass(tmp_path):
    """The same board but for a slot of 1 mm across the whole plane, 15 mm from the drivers."""
    found = []
    for k, rects in enumerate([((-5.0, 65.0),), ((-5.0, 15.0), (16.0, 65.0))]):
        folder = tmp_path / str(k)
        folder.mkdir()
        found.append(solve(project(folder, parallel("VIC", "AGG", pitch=0.7), ("VIC", "AGG"),
                                   **ground(*rects))))
    whole, split = found
    assert (whole["verdict"], whole["doubts"]) == ("pass", [])
    assert split["verdict"] == "not_judged"
    assert {d.split(" ")[1].rstrip(":,") for d in returns(split)} == {"VIC", "AGG"} and returns(
        split) == split["doubts"]
    assert all("plane split" in d and "15.000 to 16.000 mm" in d and "GND on In1.Cu" in d
               for d in returns(split))


@pytest.mark.parametrize("names, group, doubt", [
    (("VIC", "AGG"), {}, True),                                             # NEXT has no channel
    (("VIC", "AGG", "NEXT"), {"max_aggressors": 1}, True),
    (("VIC", "AGG"), {"quiet_nets": ["NEXT"]}, False)], ids=["no_channel", "left_out", "quiet"])
def test_a_neighbour_not_simulated_beside_the_victim_over_a_split_counts(tmp_path, names, group, doubt):
    """AGG, the only line simulated, has left VIC before the slot; NEXT runs beside it there."""
    lines = {"VIC": [(SY.F, ((0.0, 0.0), (30.0, 0.0)))],
             "AGG": [(SY.F, ((0.0, 0.7), (8.0, 0.7), (8.0, 12.0)))],
             "NEXT": [(SY.F, ((12.0, -1.0), (20.0, -1.0)))]}
    g = solve(project(tmp_path, lines, names, **ground((-5.0, 15.0), (16.0, 65.0)), **group))
    assert by_net(g)["AGG"]["state"] == "simulated" and by_net(g)["NEXT"]["state"] != "simulated"
    assert [("channel VIC" in d, "NEXT beside" in d) for d in returns(g)] == [(True, True)] * doubt
    assert not doubt or g["verdict"] == "not_judged"


def test_a_quiet_line_in_the_simulation_is_not_beside_a_split(tmp_path):
    """Q runs between the two others and is held: its return carries nothing."""
    names = ("VIC", "Q", "AGG")
    g = solve(project(tmp_path, parallel(*names, pitch=0.5), names, quiet_nets=["Q"],
                      **ground((-5.0, 15.0), (16.0, 65.0))))
    assert [a["channel"] for a in g["added_lines"]] == ["Q"]
    (vic,) = [d for d in returns(g) if "channel VIC" in d]
    assert "with AGG beside" in vic


#: 1 mm wide, under both lines: closed, and open at the plane's edge.
OPENINGS = {"slot": box(15.0, -3.0, 16.0, 3.0), "notch": box(15.0, -20.0, 16.0, 3.0)}


@pytest.mark.parametrize("kind", OPENINGS)
def test_an_open_plane_under_two_members_is_no_pass(tmp_path, kind):
    """The plane is one piece, but both returns go round the same opening."""
    g = solve(project(tmp_path, parallel("VIC", "AGG", pitch=0.7), ("VIC", "AGG"),
                      **ground((-5.0, 65.0), openings=[OPENINGS[kind]])))
    assert g["verdict"] == "not_judged" and returns(g) == g["doubts"]
    assert [d.split(",")[0] for d in returns(g)] == ["channel VIC", "channel AGG"]
    assert all(f"{kind} in the plane (In1.Cu)" in d and "15.000 to 16.000 mm" in d and "near (15.500, " in d
               for d in returns(g))


@pytest.mark.parametrize("kind", OPENINGS)
def test_an_open_plane_under_the_victim_alone_is_as_before(tmp_path, kind):
    lines = {"VIC": [(SY.F, ((0.0, 0.0), (30.0, 0.0)))],
             "AGG": [(SY.F, ((0.0, 0.7), (5.0, 0.7), (5.0, 12.0)))]}
    g = solve(project(tmp_path, lines, ("VIC", "AGG"), **ground((-5.0, 65.0), openings=[OPENINGS[kind]])))
    assert any(kind in w for w in g["warnings"]) and returns(g) == []


def test_a_split_with_no_member_beside_is_no_doubt(tmp_path):
    """AGG leaves VIC 10 mm before the slot: further off than the group couples lines."""
    lines = {"VIC": [(SY.F, ((0.0, 0.0), (30.0, 0.0)))],
             "AGG": [(SY.F, ((0.0, 0.7), (5.0, 0.7), (5.0, 12.0)))]}
    g = solve(project(tmp_path, lines, ("VIC", "AGG"), **ground((-5.0, 15.0), (16.0, 65.0))))
    assert any("plane split" in w for w in g["warnings"]) and returns(g) == []


@pytest.mark.parametrize("x", [0.0, 0.3, 15.0, LENGTH_MM])
def test_a_vias_clearance_hole_is_no_split(tmp_path, x):
    """The hole of another net's via under the victim: along the line, and where the line starts or ends."""
    via = (("OTHER", x, -0.55),)
    g = solve(project(tmp_path, parallel("VIC", "AGG", pitch=0.7), ("VIC", "AGG"),
                      **ground((-5.0, 65.0), holes=[(x, -0.55)], vias=via)))
    assert (g["verdict"], g["doubts"]) == ("pass", [])


def antipads(*xs):
    """The holes of vias of other nets beside VIC, 0.05 mm past its middle: apart by less than 1.5 mm, one."""
    return [Point(x, -0.7).buffer(0.75, quad_segs=16) for x in xs]


@pytest.mark.parametrize("xs, slot, ok", [
    ((15.0, 15.8), None, True), ((15.0, 15.8, 16.6), None, True), ((15.0, 15.8, 16.6, 17.4), None, False),
    ((15.0, 18.0), box(15.0, -0.4, 18.0, 0.05), False)], ids=["two", "three", "four", "slot_between"])
def test_the_grown_hole_of_a_few_vias_is_no_slot(tmp_path, xs, slot, ok):
    """What ``engine.si.via_holes`` takes for the clearance hole of vias is none; anything larger is."""
    vias = [(f"OTHER{k}", x, -0.7) for k, x in enumerate(xs)]
    g = solve(project(tmp_path, parallel("VIC", "AGG", pitch=0.7), ("VIC", "AGG"),
                      **ground((-5.0, 65.0), openings=antipads(*xs) + ([slot] if slot else []), vias=vias)))
    assert any("slot" in w for w in g["warnings"])                 # what 0.6 sees there
    assert ([], ["channel VIC"])[not ok] == [d.split(",")[0] for d in returns(g)]


@pytest.mark.parametrize("pitch", [0.7, 1.3])                      # the two holes grown together, and apart
@pytest.mark.parametrize("stitched", [False, True])
def test_a_layer_change_needs_a_via_for_the_return(tmp_path, stitched, pitch):
    lines = {n: [(SY.F, ((0.0, y), (15.0, y))), (SY.B, ((15.0, y), (30.0, y)))]
             for n, y in (("VIC", 0.0), ("AGG", pitch))}
    near = (("GND", 15.0, -1.5),) if stitched else ()
    g = solve(project(tmp_path, lines, ("VIC", "AGG"),
                      **ground((-5.0, 65.0), holes=[(15.0, 0.0), (15.0, pitch)], vias=near)))
    assert len(returns(g)) == len(g["doubts"]) == (0 if stitched else 2)
    assert all("reference change" in d and "GND on In1.Cu to GND on In2.Cu" in d for d in returns(g))


# ---------------------------------------------------------------------- what was not tried, or not found

@pytest.mark.parametrize("group, said", [
    ({}, None), ({"victim_states": ["low"]}, "Not tried: the victim held high."),
    ({"aggressors": [{"channel": "AGG", "direction": "rise"}]},
     "Not tried: directions and delays of the aggressors other than those listed.")])
def test_the_note_says_what_was_not_tried(tmp_path, group, said):
    path = project(tmp_path, parallel("VIC", "AGG", pitch=0.7), ("VIC", "AGG"), **group)
    doc = XT.solve_crosstalk(path, quick=True, workers=1, out_dir=tmp_path / "out")
    g = doc["groups"][0]
    assert g["verdict"] == "pass"
    assert (said in g["verdict_note"]) if said else "Not tried" not in g["verdict_note"]
    assert (f"  {said}" in X.crosstalk_text(doc)) if said else True


def test_a_quiet_net_that_is_not_on_the_board_is_said(tmp_path):
    lines = parallel("VIC", "AGG", pitch=0.7)
    path = project(tmp_path, lines, ("VIC", "AGG"), quiet_nets=["AGGG"])
    g = solve(path)
    assert any("quiet_nets" in w and "AGGG" in w for w in g["warnings"])
    assert by_net(g)["AGG"]["state"] == "simulated"


# ---------------------------------------------------------------------- the lines searched once

def _searches(monkeypatch):
    seen, search = [], coupled.coupled_geometry

    def counted(members, **kw):
        seen.append(tuple(members))
        return search(members, **kw)
    monkeypatch.setattr(coupled, "coupled_geometry", counted)
    return seen


def test_the_lines_side_by_side_are_searched_once(tmp_path, monkeypatch):
    """The search for lines in between is the one the circuit is built from: the same document as with two."""
    path = project(tmp_path, parallel("VIC", "AGG", "OTHER"), ("VIC", "AGG", "OTHER"))
    seen = _searches(monkeypatch)
    once = solve(path)
    assert seen == [("VIC", "AGG", "OTHER")]
    monkeypatch.setattr(G.Context, "searched", lambda self, cutters: coupled.coupled_geometry(
        cutters, window_mm=self.window_mm, cancelled=self.cancelled))
    assert solve(path) == once and len(seen) == 3


def test_a_search_is_used_again_only_for_the_same_walks_in_order(tmp_path, monkeypatch):
    path = project(tmp_path, parallel("VIC", "AGG", "OTHER"), ("VIC", "AGG", "OTHER"))
    _, proj, board, _, plans, blocked, _ = S.load_channels(path, ["VIC", "AGG", "OTHER"], S.Session())
    assert blocked == []
    ctx = G.Context(board, proj, S.project_stackup(board, proj, "p"), S.project_settings(proj, quick=True),
                    S.default_cache(), 1)
    seen = _searches(monkeypatch)

    def search(*names):
        by = {p.name: p for p in plans}
        return G.side_by_side(ctx, {n: (by[n], G.planned_lines(by[n])) for n in names})
    first = search("VIC", "AGG", "OTHER")
    assert search("VIC", "AGG", "OTHER") is first and len(seen) == 1
    search("VIC", "OTHER", "AGG")                                   # another order is another search
    search("VIC", "AGG")
    assert len(seen) == 3
    ctx.project.si.options.window_mm = 1.5
    narrow = search("VIC", "AGG")
    assert len(seen) == 4
    assert search("VIC", "AGG") is narrow and len(seen) == 4
    ctx.forget()                                                    # new walks
    assert search("VIC", "AGG") is not narrow and len(seen) == 5


# ---------------------------------------------------------------------- the walks of an earlier run

def _made(monkeypatch):
    made, walk = [], sections._channel_sections

    def counted(*a, **k):
        made.append(a[1].net)
        return walk(*a, **k)
    monkeypatch.setattr(sections, "_channel_sections", counted)
    return made


@pytest.mark.parametrize("level", ["quick", "super_quick"])
def test_the_same_answer_with_and_without_the_stored_walks(tmp_path, monkeypatch, level):
    """Cold, warm and without a store: one document. A warm run walks nothing; a plane changed since is
    walked again and gives what a run without a store gives."""
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache"))
    lines = parallel("VIC", "AGG", "OTHER")
    path = project(tmp_path, lines, ("VIC", "AGG", "OTHER"))

    def run():
        doc = XT.solve_crosstalk(path, workers=1, out_dir=tmp_path / "out", **{level: True})
        return doc["groups"]

    def without():
        with monkeypatch.context() as mp:
            mp.setattr(G.WalkStore, "beside", classmethod(lambda cls, cache: None))
            return run()
    made = _made(monkeypatch)
    cold = run()
    walked = len(made)
    assert walked > 0
    warm = run()
    assert len(made) == walked
    assert warm == cold == without() and len(made) > walked
    project(tmp_path, lines, ("VIC", "AGG", "OTHER"),
            extra=lambda b: b.via("GND", 12.0, -0.6, 0.2, 0.4))
    made.clear()
    changed = run()
    assert made and changed != cold and changed == without()
