"""SI service, differential pairs (0.7.0) on the real coupled engine: ``solve_pair``'s impedances, lengths,
delays, copper paths and waveforms of small synthetic boards, against closed forms and against each other."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np
import pytest
from si_ngspice import needs_ngspice, run_ngspice
from si_refs import closed_forms as cf

from coppernicus.engine import meshing
from coppernicus.engine import synthetic as SY
from coppernicus.engine.si.spice_export import SpiceNetlist, netlist_problems
from coppernicus.engine.synthetic import IN1, IN2, B, F
from coppernicus.project import Project
from coppernicus.service import ServiceError
from coppernicus.service import errors as E
from coppernicus.service import ibis as LIB
from coppernicus.service import si as S
from coppernicus.service import si_pair as SP

pytestmark = pytest.mark.skipif("rust" not in meshing.available(), reason="needs the rust mesher")
EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "si"
THIN_MM = 3e-6                  # copper this thin is the closed forms' zero thickness (within 0.01 %)
DOC = 1e-6                      # documents round numbers to 7 significant digits


@pytest.fixture(scope="module", autouse=True)
def _own_cache(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))
        mp.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path_factory.mktemp("ibis")))
        yield


def _snapshot(*, w=(0.2, 0.2), gap=0.2, length=20.0, extra=0.0, layer=F, planes=(IN1,), copper=0.035, er=4.5,
              split=None, crossing=False, plane_to=None, arms=False, across=False, between=False,
              series=("R", "22")):
    """P (above) and N (below) from U3 to U4, straight, N ``extra`` longer. ``w``: P's and N's width;
    ``crossing``: N goes down to B.Cu near its end and crosses P there; ``plane_to``: the planes end at this
    x. ``split``: (x0, x1), each line cut there by a series part (R1 on P, R2 on N, pads at x0 and x1, the
    nets after it ..2; ``series``: its reference's letter and its Value). ``arms``: at x = 10 each line has a
    branch of 6 mm away from the other, to U5; ``across``: R9, 100R, on the two lines at their end;
    ``between``: a track of the net GUARD in the gap from x = 8 to 12."""
    b = SY.SyntheticBoard("pair", SY.four_layer_stackup(copper=(copper,) * 4, diel=(0.2,) * 3, er=er))
    for pin, net, width, side, end in (("1", "CLK_P", w[0], 1.0, length),
                                       ("2", "CLK_N", w[1], -1.0, length + extra)):
        y, pad, last = side * 0.5 * (gap + width), min(0.1, width), net
        b.square_pad("U3", pin, net, 0.0, y, pad, layers=(layer,), value="DRIVER")
        if crossing and net == "CLK_N":
            b.track(net, F, width, (0.0, y), (15.0, y))
            b.typed_via(net, 15.0, y, (F, IN1, IN2, B), "through", 0.1, 0.18)
            b.track(net, B, width, (15.0, y), (15.0, 3.0))
            b.square_pad("U4", pin, net, 15.0, 3.0, pad, layers=(B,), value="RECEIVER")
            continue
        if split is None:
            b.track(net, layer, width, (0.0, y), (end, y))
        else:
            last = f"{net}2"
            b.track(net, layer, width, (0.0, y), (split[0], y))
            b.track(last, layer, width, (split[1], y), (end, y))
            for p, n, x in (("1", net, split[0]), ("2", last, split[1])):
                b.square_pad(f"{series[0]}{pin}", p, n, x, y, pad, layers=(layer,), value=series[1])
        b.square_pad("U4", pin, last, end, y, pad, layers=(layer,), value="RECEIVER")
        if arms:
            b.track(net, layer, width, (10.0, y), (10.0, y + side * 6.0))
            b.square_pad("U5", pin, net, 10.0, y + side * 6.0, pad, layers=(layer,), value="RECEIVER")
        if across:
            b.square_pad("R9", pin, net, end - 0.5, y, pad, layers=(layer,), value="100R")
    if between:
        b.track("GUARD", layer, 0.1, (8.0, 0.0), (12.0, 0.0))
    for at in planes:
        SY._si_plane(b, at, (-10.0, -15.0, length + extra + 10.0 if plane_to is None else plane_to, 15.0),
                     holes=[(15.0, -0.5 * (gap + w[1]))] if crossing else ())
    return b.snapshot()


def _pair(folder, snapshot, *, swapped=False, limits=None, planes=("In1.Cu",), split=False, receivers=("U4",),
          across=False, solve=False, end=None, models=None,
          capacitors=False, **kw):
    """The document of ``solve_pair`` for the pair CLK of ``snapshot``; ``solve``: with its waveforms, or by
    another function of the service. ``end``: an IBIS end (of ``models``) for every pin. ``split``
    with ``capacitors``: the series parts are C1 and C2, 100 nF."""
    def channel(name, pin):
        part = {"resistance_ohm": 22.0, "from_value": "22", "confirmed": True}
        series = {"series_parts": {f"R{pin}": part}}
        if capacitors:
            part = {"capacitance_f": 1e-7, "from_value": "100n", "confirmed": True}
            series = {"series_parts": {f"C{pin}": part}}
        return {"name": name, "nets": [name, f"{name}2"] if split else [name], **(series if split else {}),
                "reference_nets": {x: [{"net": "GND", "confirmed": True}] for x in planes},
                "driver": {"pin": f"U3.{pin}", "confirmed": True,
                           "simple": {"r_out_ohm": 50.0, "v_high_v": 1.8, "edge_10_90_s": 1e-10}},
                "receivers": [{"pin": f"{ref}.{pin}", "confirmed": True, "simple": {"c_in_f": 0.0}}
                              for ref in receivers],
                "stimulus": {"kind": "step", "delay_s": 1e-10, "stop_s": 1.5e-9 if end is None else 8e-9}}
    folder.mkdir(parents=True, exist_ok=True)
    SY.save_snapshot(snapshot, folder / "board.kipi.json")
    p, n = ("CLK_N", "CLK_P") if swapped else ("CLK_P", "CLK_N")
    path = folder / "p.coppernicus.yml"
    channels = [channel("CLK_P", 1), channel("CLK_N", 2)]
    if end is not None:
        for c in channels:
            c["driver"], c["receivers"] = ({"pin": x["pin"], "confirmed": True, **end}
                                           for x in (c["driver"], c["receivers"][0]))
            c["receivers"] = [c["receivers"]]
    parts = {"R9": {"resistance_ohm": 100.0, "from_value": "100R", "confirmed": True}} if across else {}
    Project.from_dict({"board": "board.kipi.json", "si": {
        "channels": channels, "models": models or [],
        "pairs": [{"name": "CLK", "p": p, "n": n, "confirmed": True, "limits": limits or {},
                   "across_parts": parts}]}},
        path).save(path)
    return (solve if callable(solve) else SP.solve_pair)(
        path, **({} if solve else {"extract_only": True}), workers=1, out_dir=folder / "out", **kw)


def _coupled(pair):
    """The coupled sections of the pair's profile."""
    return [s for s in pair["profile"] if s["coupled"]]


@pytest.mark.parametrize("quick", [False, True])
@pytest.mark.parametrize("kind, w, gap, gate", [
    ("cohn", 0.15, 0.1, 0.0015), ("cohn", 0.15, 0.3, 0.0015),
    ("kj", 0.3, 0.15, 0.006), ("kj", 0.3, 0.6, 0.006)])
def test_zdiff_and_zcm_of_a_board_follow_cohn_and_kirschning_jansen(tmp_path, kind, w, gap, gate, quick):
    """From the board file to the document: a coupled stripline between two planes, a coupled microstrip. At
    the full level within the forms' own accuracy, at both levels within the stated error. The copper is as
    good as without thickness, because the forms have none. With 1 um of copper the stripline's Zdiff (gap
    0.1 mm) is 1.23 % under Cohn's at the full level, where its stated error is 0.77 %: the thickness is not
    proven to be the cause."""
    if kind == "cohn":
        ref = cf.cohn_coupled_stripline(w, gap, 0.4 + THIN_MM, 4.0)
        board, planes = dict(layer=IN2, planes=(IN1, B), er=4.0), ("In1.Cu", "B.Cu")
    else:
        ref = cf.kirschning_jansen_coupled_microstrip(w, gap, 0.2, 4.3)
        board, planes = dict(er=4.3), ("In1.Cu",)
    doc = _pair(tmp_path, _snapshot(w=(w, w), gap=gap, copper=THIN_MM, **board), planes=planes,
                limits={"zdiff_min_ohm": 1.0}, quick=quick)
    (pair,) = doc["pairs"]
    (s,) = _coupled(pair)
    for key, theirs in (("zdiff", 2.0 * ref.z_odd_ohm), ("zcm", 0.5 * ref.z_even_ohm)):
        off = abs(s[f"{key}_ohm"] - theirs)
        assert off <= s[f"{key}_error_ohm"] < (0.025 if quick else 0.01) * theirs
        assert quick or off <= gate * theirs
    assert s["zdiff_ohm"] == pytest.approx(2 * s["zodd_ohm"], rel=DOC) and s["symmetric"] is True
    assert s["gap_mm"] == pytest.approx(gap) and s["width_p_mm"] == pytest.approx(w)
    assert s["layer"] == ("In2.Cu" if kind == "cohn" else "F.Cu")
    assert s["error_reliable"] is True and pair["verdict"] == doc["verdict"] == "pass"


def test_swapping_p_and_n_changes_the_sign_of_the_differences_and_nothing_else(tmp_path):
    board = _snapshot(w=(0.3, 0.2), extra=5.0)
    (a,), (b,) = (_pair(tmp_path / str(x), board, swapped=x, quick=True)["pairs"] for x in (False, True))
    (s,), (t,) = _coupled(a), _coupled(b)
    for key in ("zodd_ohm", "zeven_ohm", "zdiff_ohm", "zcm_ohm", "zdiff_error_ohm", "length_mm", "gap_mm"):
        assert s[key] == pytest.approx(t[key], rel=DOC), key
    assert (s["width_p_mm"], s["width_n_mm"]) == (t["width_n_mm"], t["width_p_mm"])
    assert a["p"] == b["n"] and a["n"] == b["p"]
    for key in ("length_difference_mm", "delay_difference_s"):
        assert a[key] == pytest.approx(-b[key], rel=DOC, abs=0.0) and abs(a[key]) > 0.0
    assert a["uncoupled_length_p_mm"] == pytest.approx(b["uncoupled_length_n_mm"], rel=DOC)


def test_unequal_members_are_said_and_not_judged(tmp_path):
    (pair,) = _pair(tmp_path, _snapshot(w=(0.3, 0.15)), quick=True, limits={"zdiff_min_ohm": 1.0})["pairs"]
    assert pair["profile"][0]["symmetric"] is False
    assert pair["verdict"] == "not_judged" and "approximation" in pair["verdicts"][0]["reason"]


def test_the_extra_length_of_n_is_alone_and_is_its_delay(tmp_path):
    """N 5 mm longer: 5 mm more of single line, and the delay of 5 mm of N within 1 %."""
    (pair,) = _pair(tmp_path, _snapshot(extra=5.0), quick=True)["pairs"]
    assert pair["length_difference_mm"] == pytest.approx(5.0, rel=DOC)
    assert pair["uncoupled_length_n_mm"] - pair["uncoupled_length_p_mm"] == pytest.approx(5.0, rel=DOC)
    assert pair["coupled_length_mm"] + pair["uncoupled_length_p_mm"] == pytest.approx(20.0, rel=DOC)
    assert pair["delay_difference_s"] == pytest.approx(pair["n"]["delay_s"] * 5.0 / 25.0, rel=0.01, abs=0.0)


def test_the_profile_and_the_copper_paths_count_from_the_driver(tmp_path):
    """Two nets on each line, a series resistor between them (its pads 1 mm apart): two paths. The profile's
    stretch on the second one, looked up in the held path of the same number, is where the copper is."""
    held = S.SiHeld()
    doc = _pair(tmp_path, _snapshot(split=(8.0, 9.0)), split=True, quick=True, held=held)
    (pair,) = doc["pairs"]
    assert {s["path"] for s in _coupled(pair)} == {0, 1} and set(held.walks) == {"CLK_P", "CLK_N"}
    for name, y in (("CLK_P", 0.2), ("CLK_N", -0.2)):
        walks = held.walks[name]
        assert set(walks) == {0, 1} and walks[0][-1]["to_mm"] == pytest.approx(8.0)
        assert walks[1][0]["from_mm"] == pytest.approx(8.0) and walks[1][-1]["to_mm"] == pytest.approx(19.0)
        (track,) = [s for s in walks[1] if s["kind"] == "track"]
        assert track["start_xy_mm"] == pytest.approx([9.0, y])
        assert track["end_xy_mm"] == pytest.approx([20.0, y])
    for s in _coupled(pair):
        first, last = held.walks["CLK_P"][s["path"]][0], held.walks["CLK_P"][s["path"]][-1]
        assert first["from_mm"] <= s["start_mm"] < s["end_mm"] <= last["to_mm"] + 1e-6


def test_series_capacitors_are_refused_with_waveforms_before_any_extraction(tmp_path, monkeypatch):
    def extracted(*a, **k):
        raise AssertionError("extracted")
    monkeypatch.setattr(SP, "_prepare_member", extracted)
    board = _snapshot(split=(9.0, 11.0), series=("C", "100n"))
    with pytest.raises(ServiceError) as e:
        _pair(tmp_path, board, split=True, capacitors=True, solve=True, quick=True)
    assert e.value.code == E.SI_CHANNEL_BLOCKED
    for words in ("C1", "C2", "capacitor"):
        assert words in e.value.message
    assert e.value.hint == SP.CAPACITOR_HINT and "--extract-only" in e.value.hint


def test_series_capacitors_do_not_stop_extract_only(tmp_path):
    board = _snapshot(split=(9.0, 11.0), series=("C", "100n"), extra=5.0)
    (pair,) = _pair(tmp_path, board, split=True, capacitors=True, quick=True,
                    limits={"zdiff_min_ohm": 1.0, "zcm_min_ohm": 1.0})["pairs"]
    assert len(_coupled(pair)) == 2
    assert all(s["zdiff_ohm"] > 0.0 and s["zcm_ohm"] > 0.0 for s in _coupled(pair))
    held = [v for v in pair["verdicts"] if v["verdict"] != "pass"]       # N's last 5 mm, where P has ended
    assert pair["verdict"] == "not_judged" and {v["item"] for v in held} == {"zdiff_ohm", "zcm_ohm"}
    assert all("mm of CLK_N have no partner" in v["reason"] for v in held)
    assert pair["delay_difference_s"] == pytest.approx(2.92e-11, rel=0.01, abs=0.0)


def test_a_stretch_without_a_plane_is_blocked_and_holds_the_pair_back(tmp_path):
    (pair,) = _pair(tmp_path, _snapshot(plane_to=10.0), quick=True, limits={"zdiff_min_ohm": 1.0})["pairs"]
    blocked = [s for s in pair["profile"] if s["blocking"]]
    assert blocked and all("confirmed reference" in s["blocking"][0] for s in blocked)
    assert blocked[-1]["end_mm"] > 19.0 and pair["verdict"] == "not_judged"
    assert "no copper of a confirmed reference" in pair["verdicts"][-1]["reason"]


def test_a_crossing_is_not_modelled_and_holds_the_pair_back(tmp_path):
    (pair,) = _pair(tmp_path, _snapshot(crossing=True, planes=(IN1, IN2)), planes=("In1.Cu", "In2.Cu"),
                    quick=True, limits={"zdiff_min_ohm": 1.0})["pairs"]
    (own,) = [v for v in pair["verdicts"] if v["item"] == "coupling_modelled"]
    assert "CLK_N crosses CLK_P" in own["reason"] and own["verdict"] == pair["verdict"] == "not_judged"
    assert own["reason"] in "; ".join(pair["warnings"])


def test_a_net_between_the_two_lines_is_not_judged_where_it_lies(tmp_path):
    """The track's round ends reach 0.05 mm into the sections beside it, which are held back too."""
    (pair,) = _pair(tmp_path, _snapshot(gap=0.4, between=True), quick=True,
                    limits={"zdiff_min_ohm": 1.0})["pairs"]
    before, under, after = _coupled(pair)
    assert (under["start_mm"], under["end_mm"]) == pytest.approx((8.0, 12.0), abs=0.06)
    assert "copper of GUARD lies between P and N over 4 mm" in under["blocking"][0]
    assert before["blocking"] and after["blocking"] and under["zdiff_ohm"] > 0.0
    assert {v["verdict"] for v in pair["verdicts"] if v.get("coupled", True)} == {"not_judged"}
    assert pair["verdict"] == "not_judged"


# ---------------------------------------------------------------------- where the lines run apart

def _parting(thin, to=55.0):
    """P and N 0.2 mm apart and 0.2 mm wide over 30 mm, then 4 mm to each side, straight on to ``to``, the
    last 16 mm ``thin`` wide."""
    b = SY.SyntheticBoard("pair", SY.four_layer_stackup(copper=(0.035,) * 4, diel=(0.2,) * 3, er=4.5))
    for pin, net, side in (("1", "CLK_P", 1.0), ("2", "CLK_N", -1.0)):
        at = [(0.0, 0.2), (30.0, 0.2), (38.0, 4.2), (to - 16.0, 4.2), (to, 4.2)]
        at = [(x, side * y) for x, y in at]
        b.square_pad("U3", pin, net, *at[0], 0.1, layers=(F,), value="DRIVER")
        for k, (p, q) in enumerate(zip(at, at[1:])):
            b.track(net, F, thin if k == 3 else 0.2, p, q)
        b.square_pad("U4", pin, net, *at[-1], 0.05, layers=(F,), value="RECEIVER")
    SY._si_plane(b, IN1, (-10.0, -15.0, to + 10.0, 15.0), holes=())
    return b.snapshot()


def _adds_up(pair):
    """Coupled and uncoupled lengths make each line, and are the document's own (the way to U4)."""
    for x in "pn":
        alone = math.fsum(s[f"uncoupled_{x}_mm"] for s in pair["profile"] if s["receiver"] in (None, "U4.1"))
        assert alone == pytest.approx(pair[f"uncoupled_length_{x}_mm"], abs=1e-5), x
        assert alone + pair["coupled_length_mm"] == pytest.approx(pair[x]["length_mm"], abs=1e-5), x


@pytest.mark.parametrize("solve", [False, True])
def test_thin_lines_far_apart_after_a_good_pair_are_no_pass(tmp_path, solve):
    """The coupled part keeps the limits; the last 16 mm, each line alone, are two lines of the thin width:
    Zdiff there is twice Hammerstad and Jensen's Z0 of one (with the copper's thickness), 171 ohm, and it
    fails with and without the waveforms."""
    (pair,) = _pair(tmp_path, _parting(0.1), quick=True, solve=solve,
                    limits={"zdiff_min_ohm": 80.0, "zdiff_max_ohm": 135.0})["pairs"]
    assert {v["verdict"] for v in pair["verdicts"] if v["item"] == "zdiff_ohm" and v["coupled"]} == {"pass"}
    failed = [v for v in pair["verdicts"] if v["verdict"] == "fail"]
    assert pair["verdict"] == "fail" and failed and not any(v["coupled"] for v in failed)
    last = max((s for s in pair["profile"] if not s["coupled"] and s["zdiff_ohm"]), key=lambda s: s["end_mm"])
    assert last["zdiff_ohm"] == pytest.approx(last["z0_p_ohm"] + last["z0_n_ohm"], rel=DOC)
    theirs = 2.0 * cf.hammerstad_jensen_microstrip(0.1, 0.2, 4.5, 0.035).z0_ohm
    assert last["zdiff_ohm"] == pytest.approx(theirs, rel=0.03)
    _adds_up(pair)


@pytest.mark.parametrize("board", [dict(), dict(extra=5.0), dict(gap=3.0, extra=5.0), dict(split=(8.0, 9.0)),
                                   dict(w=(0.3, 0.15), extra=2.0)])
def test_coupled_and_uncoupled_lengths_make_the_line(tmp_path, board):
    (pair,) = _pair(tmp_path, _snapshot(**board), split="split" in board, quick=True)["pairs"]
    _adds_up(pair)


def _detour(up, *, wide=0.2, tail=0.0, at=12.0, end=30.0, slope=1.0):
    """P straight, 30 mm; N 0.2 mm beside it, away by ``up`` from x = ``at`` (its slopes rise ``slope`` per
    mm), 6 mm along there ``wide`` wide, back beside P to ``end``, and ``tail`` further than P."""
    b = SY.SyntheticBoard("pair", SY.four_layer_stackup(copper=(0.035,) * 4, diel=(0.2,) * 3, er=4.5))
    far = at + up / slope
    n = [(0.0, -0.2), (at, -0.2), (far, -0.2 - up), (far + 6.0, -0.2 - up), (far + 6.0 + up / slope, -0.2),
         (end + tail, -0.2)]
    for pin, net, line in (("1", "CLK_P", [(0.0, 0.2), (end, 0.2)]), ("2", "CLK_N", n)):
        b.square_pad("U3", pin, net, *line[0], 0.1, layers=(F,), value="DRIVER")
        for k, (p, q) in enumerate(zip(line, line[1:])):
            b.track(net, F, wide if net == "CLK_N" and k == 2 else 0.2, p, q)
        b.square_pad("U4", pin, net, *line[-1], 0.1, layers=(F,), value="RECEIVER")
    SY._si_plane(b, IN1, (-10.0, -20.0, end + tail + 10.0, 15.0), holes=())
    return b.snapshot()


#: 107 ohm coupled, 130 apart; to 149 with the errors, where N still comes back and P is beside its end.
DETOUR_LIMITS = {"zdiff_min_ohm": 90.0, "zdiff_max_ohm": 150.0}


@pytest.mark.parametrize("solve", [False, True])
def test_a_detour_in_the_middle_does_not_hold_back_the_coupled_end(tmp_path, solve):
    """N is 3 to 4 mm longer by a detour out of P's reach. Its end lies past P's length but beside P, in a
    coupled section: listed. The detour is judged from the two lines' own Z0, and all of it passes."""
    (pair,) = _pair(tmp_path, _detour(5.0), quick=True, solve=solve, limits=DETOUR_LIMITS)["pairs"]
    assert pair["n"]["length_mm"] - pair["p"]["length_mm"] > 3.0
    p_ends = pair["p"]["length_mm"] - 1e-6
    past = [s for s in pair["profile"] if not s["coupled"] and s["start_mm"] >= p_ends]
    assert past and all(s["note"] and s["verdict"] == "" for s in past)
    away = [v for v in pair["verdicts"] if v["item"] == "zdiff_ohm" and not v["coupled"]]
    assert away and all(v["value"] == pytest.approx(130.5, rel=0.01) for v in away)
    assert {v["verdict"] for v in pair["verdicts"]} == {"pass"} and pair["verdict"] == "pass"
    _adds_up(pair)


def test_a_detour_outside_the_limit_is_still_a_fail(tmp_path):
    """The 6 mm of N away from P 0.9 mm wide: with P they are under 99 ohm, a limit the coupled part keeps."""
    (pair,) = _pair(tmp_path, _detour(5.0, wide=0.9), quick=True,
                    limits=dict(DETOUR_LIMITS, zdiff_min_ohm=99.0))["pairs"]
    failed = [v for v in pair["verdicts"] if v["verdict"] == "fail"]
    assert pair["verdict"] == "fail" and failed and not any(v["coupled"] for v in failed)
    assert not any(v["verdict"] == "fail" for v in pair["verdicts"] if v["coupled"])


@pytest.mark.parametrize("board", [_detour(5.0, tail=1.0), _snapshot(extra=1.0), _detour(8.0, end=34.0)],
                         ids=["after a detour", "straight", "still away"])
def test_a_line_that_ends_alone_is_no_pass(tmp_path, board):
    """N goes on 1 mm past P's end, after a detour or without one; and a detour of which P's length ends
    before N is back in reach."""
    (pair,) = _pair(tmp_path, board, quick=True, limits=DETOUR_LIMITS)["pairs"]
    held = [v for v in pair["verdicts"] if v["verdict"] != "pass"]
    assert pair["verdict"] == "not_judged" and held
    assert all("mm of CLK_N have no partner" in v["reason"] for v in held)


@pytest.mark.parametrize("neck, verdict", [(0.2, "pass"), (0.08, "not_judged")])
def test_a_neck_at_a_bend_is_not_hidden_in_the_section_around_it(tmp_path, neck, verdict):
    """A 90 degree turn of two corners: the coupled section goes on across it, and 0.4 mm of N, the outer
    line, lie in its span and in none of its cuts. N 0.08 mm wide there has 90 ohm for the section's 64."""
    b = SY.SyntheticBoard("pair", SY.four_layer_stackup(copper=(0.035,) * 4, diel=(0.2,) * 3, er=4.5))
    t = 0.4 * math.tan(math.pi / 8)
    for pin, net, line in (("1", "CLK_P", [(0.0, 0.2), (10.0, 0.2), (10.05, 0.25), (10.05, 15.0)]),
                           ("2", "CLK_N", [(0.0, -0.2), (10.0 + t, -0.2), (10.45, 0.25 - t), (10.45, 15.0)])):
        b.square_pad("U3", pin, net, *line[0], 0.1, layers=(F,), value="DRIVER")
        for k, (p, q) in enumerate(zip(line, line[1:])):
            b.track(net, F, neck if net == "CLK_N" and k == 1 else 0.2, p, q)
        b.square_pad("U4", pin, net, *line[-1], 0.1, layers=(F,), value="RECEIVER")
    SY._si_plane(b, IN1, (-10.0, -15.0, 30.0, 30.0), holes=())
    (pair,) = _pair(tmp_path, b.snapshot(), quick=True,
                    limits={"zdiff_min_ohm": 95.0, "zdiff_max_ohm": 125.0})["pairs"]
    own = [v for v in pair["verdicts"] if v["item"] == "zdiff_ohm" and v["coupled"]]
    assert [v["verdict"] for v in own] == [verdict]
    assert neck == 0.2 or ("CLK_N alone has 90" in own[0]["reason"] and "above 125" in own[0]["reason"])


def _bump(high_mm):
    """Two lines of 0.15 mm, 0.15 mm apart, 30 mm; N goes ``high_mm`` further away at 45 degrees and back."""
    b = SY.SyntheticBoard("pair", SY.si_stackup())
    n = [(0.0, 0.3), (5.0, 0.3), (5.0 + high_mm, 0.3 + high_mm), (5.02 + high_mm, 0.3 + high_mm),
         (5.02 + 2 * high_mm, 0.3), (30.0, 0.3)]
    for pin, net, line in (("1", "CLK_P", [(0.0, 0.0), (30.0, 0.0)]), ("2", "CLK_N", n)):
        b.square_pad("U3", pin, net, *line[0], 0.1, layers=(F,), value="DRIVER")
        for p, q in zip(line, line[1:]):
            b.track(net, F, 0.15, p, q)
        b.square_pad("U4", pin, net, *line[-1], 0.1, layers=(F,), value="RECEIVER")
    SY._si_plane(b, IN1, (-10.0, -10.0, 40.0, 10.0), holes=())
    return b.snapshot()


@pytest.mark.parametrize("high_mm, verdict", [(0.16, "not_judged"), (0.25, "fail"), (0.30, "fail")])
def test_a_bump_cut_into_short_pieces_is_no_pass(tmp_path, high_mm, verdict):
    """112 ohm, and to 137 at the top of the bump, which is cut into pieces under 0.1 mm (0.30) or folded into
    the sections beside it (0.16): a larger bump never passes where a smaller one does not."""
    (pair,) = _pair(tmp_path, _bump(high_mm), quick=True, limits={"zdiff_max_ohm": 122.0})["pairs"]
    assert pair["verdict"] == verdict
    if high_mm == 0.30:
        failed = [v for v in pair["verdicts"] if v["verdict"] == "fail"]
        assert len(failed) > 2 and all("in a run of 0.38" in v["reason"] for v in failed)


def test_a_run_under_a_tenth_of_a_millimetre_is_only_listed(tmp_path):
    """Only the top of the bump, 0.02 mm, reaches over the limit with its error: listed as short."""
    board = _bump(0.20)
    (seen,) = _pair(tmp_path / "a", board, quick=True)["pairs"]
    top = max(_coupled(seen), key=lambda s: s["zdiff_ohm"])
    limit = top["zdiff_ohm"] + top["zdiff_error_ohm"] - 0.03
    (pair,) = _pair(tmp_path / "b", board, quick=True, limits={"zdiff_max_ohm": limit})["pairs"]
    row = next(s for s in _coupled(pair) if s["index"] == top["index"])
    assert row["length_mm"] < 0.1 and row["verdict"] == "short" and pair["verdict"] == "pass"
    assert not any(v["section"] == top["index"] for v in pair["verdicts"])


@pytest.mark.parametrize("off_mm, verdict", [(0.0, "pass"), (3e-4, "not_judged")])
def test_a_bend_is_no_fail_of_lines_that_stay_side_by_side(tmp_path, off_mm, verdict):
    """An exact 45 degree bend leaves nothing uncoupled. With N's corner 0.3 um off, the coupling leaves
    0.33 mm of each line single though the other is still beside it: its coupling is in the error, so the
    sum of the two Z0 is no fail there."""
    b = SY.SyntheticBoard("pair", SY.four_layer_stackup(copper=(0.035,) * 4, diel=(0.2,) * 3, er=4.5))
    turn = 0.4 * math.tan(math.pi / 8) + off_mm
    for pin, net, at in (("1", "CLK_P", [(0.0, 0.2), (10.0, 0.2), (15.0, 5.2), (25.0, 5.2)]),
                         ("2", "CLK_N", [(0.0, -0.2), (10.0 + turn, -0.2), (15.0 + turn, 4.8), (25.0, 4.8)])):
        b.square_pad("U3", pin, net, *at[0], 0.1, layers=(F,), value="DRIVER")
        for p, q in zip(at, at[1:]):
            b.track(net, F, 0.2, p, q)
        b.square_pad("U4", pin, net, *at[-1], 0.1, layers=(F,), value="RECEIVER")
    SY._si_plane(b, IN1, (-10.0, -15.0, 40.0, 15.0), holes=())
    (pair,) = _pair(tmp_path, b.snapshot(), quick=True,
                    limits={"zdiff_min_ohm": 90.0, "zdiff_max_ohm": 120.0})["pairs"]
    rows = [s for s in pair["profile"] if not s["coupled"] and s["zdiff_ohm"]]
    assert bool(rows) is (off_mm > 0.0) and {s["verdict"] for s in rows} <= {"not_judged", "short"}
    assert pair["verdict"] == verdict
    _adds_up(pair)


# ---------------------------------------------------------------------- waveforms

SWING_V = 1.8


def _solved(folder, snapshot, **kw):
    """(the pair's document, its one receiver, the held waves)."""
    held = S.SiHeld()
    (pair,) = _pair(folder, snapshot, solve=True, quick=True, held=held, **kw)["pairs"]
    return pair, pair["corners"]["nominal"]["receivers"][0], held.waves["CLK"][0]


def test_a_symmetric_pair_has_no_common_mode_and_no_skew(tmp_path):
    pair, rx, _ = _solved(tmp_path, _snapshot(), limits={"skew_max_s": 5e-12})
    assert rx["cm_peak_to_peak_v"] <= 1e-4 * SWING_V
    assert rx["skew_s"] <= 1e-14 and rx["skew_reliable"] is True
    assert rx["v_diff_high_v"] == pytest.approx(SWING_V, rel=0.02)
    assert rx["v_diff_low_v"] == pytest.approx(-SWING_V, abs=1e-4 * SWING_V)
    assert rx["skew_error_s"] == pytest.approx(
        rx["skew_step_error_s"] + rx["skew_line_error_s"], rel=DOC, abs=0.0)
    (v,) = [x for x in pair["verdicts"] if x["item"] == "skew_s"]
    assert (v["verdict"] == "pass") is all(s["error_reliable"] for s in _coupled(pair))


@pytest.mark.parametrize("gap,more", [(3.0, (0.99, 1.01)), (0.2, (1.10, 1.20))])
def test_five_more_millimetres_on_n_are_its_delay_later(tmp_path, gap, more):
    """Uncoupled lines (3 mm apart): the extra length's delay, within 1 %. At a gap of one height the skew is
    15 % more than it: P's open end, reached first, sends a wave back that N takes up on its way. ngspice
    says the same (below)."""
    pair, rx, _ = _solved(tmp_path, _snapshot(gap=gap, extra=5.0))
    assert (pair["coupled_length_mm"] > 0.0) is (gap < 1.0)
    assert more[0] <= rx["skew_n_minus_p_s"] / pair["delay_difference_s"] <= more[1]


def test_swapped_members_turn_the_difference_over_and_nothing_else(tmp_path):
    """Unequal lines, the same two pins: with N as the pair's P the drives are exchanged, so every voltage
    is the swing less what it was."""
    board = _snapshot(w=(0.3, 0.2), extra=3.0)
    (_, a, x), (_, b, y) = (_solved(tmp_path / str(k), board, swapped=k) for k in (False, True))
    assert np.array_equal(x.times_s, y.times_s)
    for pin in ("U4.1", "U4.2"):
        assert np.max(np.abs(x.voltages_v[pin] + y.voltages_v[pin] - SWING_V)) <= 1e-9 * SWING_V
    assert a["skew_n_minus_p_s"] == pytest.approx(-b["skew_n_minus_p_s"], rel=DOC, abs=0.0)
    assert a["cm_peak_to_peak_v"] == pytest.approx(b["cm_peak_to_peak_v"], rel=DOC)


def test_a_part_across_divides_the_settled_difference(tmp_path):
    """100 ohm between the two ends, 50 ohm in each driver: half the swing is left, less the copper's
    resistance."""
    pair, rx, _ = _solved(tmp_path, _snapshot(across=True), across=True)
    assert rx["v_diff_high_v"] == pytest.approx(0.5 * SWING_V, rel=0.01) and rx["v_diff_high_v"] < 0.9
    assert pair["across_parts"][0]["ref"] == "R9"
    assert any("R9 joins CLK_P and CLK_N" in x for x in pair["assumptions"])


def test_a_pair_with_branches_keeps_places_and_lengths(tmp_path):
    """Two receivers per line, the arms at x = 10 away from each other. Whatever paths the circuit has, the
    profile lies on the trunk, its place on the held copper is the board's, and the route to U4 is coupled
    over the same length as when it is only looked at."""
    board, held = _snapshot(arms=True), S.SiHeld()
    kw = dict(receivers=("U4", "U5"), quick=True)
    (seen,) = _pair(tmp_path / "a", board, **kw)["pairs"]
    (pair,) = _pair(tmp_path / "b", board, solve=True, held=held, **kw)["pairs"]
    assert [r["probe_p"] for r in pair["corners"]["nominal"]["receivers"]] == ["U4.1", "U5.1"]
    for key in ("coupled_length_mm", "uncoupled_length_p_mm", "uncoupled_length_n_mm"):
        assert pair[key] == pytest.approx(seen[key], abs=1e-3), key
    assert pair["coupled_length_mm"] + pair["uncoupled_length_p_mm"] == pytest.approx(20.0, abs=1e-3)
    walks = held.walks["CLK_P"]
    for s in _coupled(pair):
        for step in walks[s["path"]]:
            a, b = max(step["from_mm"], s["start_mm"]), min(step["to_mm"], s["end_mm"])
            if step["kind"] == "track" and b - a > 1e-6:
                (x0, y0), (_, y1) = step["start_xy_mm"], step["end_xy_mm"]
                assert y0 == y1 == pytest.approx(0.2) and x0 == pytest.approx(step["from_mm"])
    top = [w for w in walks.values() for step in w if step["to_mm"] == pytest.approx(16.0, abs=0.2)]
    assert top                                    # the arm of 6 mm counts from the driver, over the trunk


def test_a_pair_of_ibis_buffers_at_its_three_corners(tmp_path):
    """The example's synthetic 3.3 V buffer drives and receives both lines, N inverted: at every corner the
    difference settles at plus and minus one supply. The buffer falls sooner than it rises, so equal lines
    have a skew too, N first; 5 mm more on N add their delay to it."""
    file = EXAMPLES / "synthetic_io33.ibs"
    LIB.import_ibis(str(file))
    sha = hashlib.sha256(file.read_bytes()).hexdigest()
    model = {"name": "IO33", "ibis": {"library": file.name, "sha256": sha}, "component": "SYNTHETIC_IO33"}
    equal, longer = (_pair(tmp_path / str(x), _snapshot(gap=3.0, extra=x), solve=True, quick=True,
                           models=[model], end={"model": "IO33", "buffer": "SYN_LVC33_DRV12"})["pairs"][0]
                     for x in (0.0, 5.0))
    assert set(longer["corners"]) == {"typ", "min", "max"}
    for corner, supply in (("typ", 3.3), ("min", 3.135), ("max", 3.465)):
        (a,), (b,) = (x["corners"][corner]["receivers"] for x in (equal, longer))
        assert b["v_diff_high_v"] == pytest.approx(supply, rel=0.01), corner
        assert b["v_diff_low_v"] == pytest.approx(-supply, rel=0.01), corner
        assert a["skew_reliable"] is b["skew_reliable"] is True and a["skew_n_minus_p_s"] < 0.0
        assert b["skew_n_minus_p_s"] - a["skew_n_minus_p_s"] == pytest.approx(
            longer["delay_difference_s"], rel=0.05), corner


# ---------------------------------------------------------------------- the SPICE export

def _exported(folder, snapshot, **kw):
    """(the export's document, the netlist's text) of the pair, through the CLI's and the MCP's function."""
    doc = _pair(folder, snapshot, solve=lambda path, **o: S.si_export_spice(path, pair="CLK", **o), **kw)
    with open(doc["netlist_file"], encoding="ascii") as f:
        return doc, f.read()


def test_the_netlist_of_a_pair_is_safe_and_says_what_it_is(tmp_path):
    doc, text = _exported(tmp_path, _snapshot(length=6.0, across=True), across=True)
    assert (doc["kind"], doc["pair"], doc["corner"]) == ("si_export", "CLK", "nominal")
    assert netlist_problems(text) == [] and doc["netlist_file"].endswith("_CLK_pair_si_nominal.cir")
    assert set(doc["probes"]) == {"U3.1", "U3.2", "U4.1", "U4.2"}
    assert any("N is CLK_N with the stimulus inverted" in x for x in doc["assumptions"])
    assert any("technical trial" in x for x in doc["assumptions"])
    assert str(tmp_path) not in text
    for kw, words in (({"corner": "typ"}, "no corner"), ({"channel": "CLK_P"}, "one channel, one"),
                      ({"pair": "X"}, "no SI pair named X")):
        with pytest.raises(ServiceError, match=words):
            S.si_export_spice(tmp_path / "p.coppernicus.yml", **{"pair": "CLK", **kw})


@needs_ngspice
@pytest.mark.parametrize("across", [False, True])
def test_ngspice_runs_the_exported_pair_to_the_same_waveforms(tmp_path, across):
    """Within 1 % of the swing at every native sample and 1 % of the skew, N 5 mm longer. With a part across
    there are 8 lines: at ngspice's own ``REL`` it did not end in 5 minutes."""
    board = _snapshot(extra=5.0, across=across)
    doc, text = _exported(tmp_path / "e", board, across=across)
    held = S.SiHeld()
    (pair,) = _pair(tmp_path / "s", board, solve=True, held=held, across=across)["pairs"]
    (wave,) = held.waves["CLK"]
    raw = run_ngspice(SpiceNetlist(text, {}, {}, doc["step_s"], doc["stop_s"]))
    assert wave.step_s == pytest.approx(doc["step_s"], rel=DOC, abs=0.0)
    for pin, vector in doc["probes"].items():
        theirs = np.interp(wave.times_s, raw.times_s, raw.vectors[vector])
        assert np.max(np.abs(theirs - wave.voltages_v[pin])) <= 0.01 * SWING_V, pin

    def crossing_s(pin, k):
        """When the rising (``k`` 1) or falling (-1) edge passes 50 %, between ngspice's two samples."""
        t, v = raw.times_s, k * (raw.vectors[doc["probes"][pin]] - 0.5 * SWING_V)
        i = int(np.argmax(v >= 0.0))
        return float(np.interp(0.0, v[i - 1:i + 1], t[i - 1:i + 1]))
    at = [crossing_s("U4.1", 1.0), crossing_s("U4.2", -1.0)]
    skew = pair["corners"]["nominal"]["receivers"][0]["skew_n_minus_p_s"]
    assert at[1] - at[0] == pytest.approx(skew, rel=0.01, abs=0.0)
