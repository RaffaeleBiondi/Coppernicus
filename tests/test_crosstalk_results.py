"""The verdicts and files of a crosstalk run (0.7.0) on written numbers: each row of the verdict table, the
passes that must never be given, and the document's shape against ``tests/data/si_crosstalk_doc.json``."""

from __future__ import annotations

import copy
import csv
import json
from pathlib import Path

import numpy as np
import pytest
from cli_run import run_py

from coppernicus import crosstalk_results as X
from coppernicus.results import SiCornerWaves
from coppernicus.si_verdicts import (
    FAIL,
    NO_THRESHOLDS_REASON,
    NOT_JUDGED,
    PASS,
    preset_thresholds,
    user_thresholds,
)
from coppernicus.signal_integrity import SUPER_QUICK_DISCLAIMER, SUPER_QUICK_REASON

SAMPLE = json.loads((Path(__file__).parent / "data" / "si_crosstalk_doc.json").read_text(encoding="utf-8"))
TH = user_thresholds(vinl_v=0.8, vinh_v=2.0)
AT = {"group": "G", "probe": "U2.1", "corner": "typ", "aggressor_edge": "rising"}


def _parts(simulated, coupling=0.02, step=0.01, left_out=0.05, unseen=0.02, merge=0.0, hidden=0.0,
           elsewhere=0.0, chains=0.0, pads=0.0):
    return X.NoiseParts(simulated_v=simulated, coupling_error_v=coupling, merge_error_v=merge,
                        step_error_v=step, hidden_v=hidden, left_out_v=left_out, elsewhere_v=elsewhere,
                        chains_v=chains, pads_vias_v=pads, unseen_v=unseen)


def _judge(simulated, coupling=0.02, step=0.01, left_out=0.05, unseen=0.02, *, merge=0.0, hidden=0.0,
           elsewhere=0.0, chains=0.0, pads=0.0, state="low", level=None, **kw):
    kw.setdefault("thresholds", TH)
    level = (0.0 if state == "low" else 3.3) if level is None else level
    parts = _parts(simulated, coupling, step, left_out, unseen, merge, hidden, elsewhere, chains, pads)
    return X.judge_noise(parts, victim_state=state, level_v=level, **AT, **kw)


def _one(*args, **kw):
    (v,) = _judge(*args, **kw)
    return v


# ---------------------------------------------------------------------- the table, on written numbers

@pytest.mark.parametrize("simulated, verdict", [
    (0.60, PASS),              # 0.70 with everything added
    (0.71, NOT_JUDGED),        # 0.74 with its errors: inside; 0.81 with the nets left out
    (0.79, NOT_JUDGED),        # inside alone, 0.82 with its errors
    (0.82, NOT_JUDGED),        # beyond alone, 0.79 less its errors
    (0.84, FAIL),              # 0.81 less its errors
])
def test_held_low_against_vinl_from_below(simulated, verdict):
    v = _one(simulated)
    assert (v.item, v.verdict, v.limit, v.limit_kind) == ("held_level_v", verdict, 0.8, "max")
    assert v.value == pytest.approx(simulated) and v.value_with_errors == pytest.approx(simulated + 0.1)
    assert v.source.text() == "user thresholds.vinl_v"


@pytest.mark.parametrize("simulated, verdict", [(1.1, PASS), (1.25, NOT_JUDGED), (1.31, NOT_JUDGED),
                                                (1.34, FAIL)])
def test_held_high_against_vinh_from_above(simulated, verdict):
    v = _one(simulated, state="high")
    assert (v.verdict, v.limit, v.limit_kind) == (verdict, 2.0, "min")
    assert v.value == pytest.approx(3.3 - simulated)
    assert v.value_with_errors == pytest.approx(3.3 - simulated - 0.1)


def test_a_straddle_gives_both_values_and_what_pushes_it_over():
    by_nets = _one(0.71)
    assert "straddles" in by_nets.reason and "0.71 V" in by_nets.reason and "0.81 V" in by_nets.reason
    assert "only with the neighbours not simulated" in by_nets.reason
    assert "only with" not in _one(0.79).reason


def test_the_held_level_counts_not_only_the_noise():
    assert _one(0.5, level=0.0).verdict == PASS
    assert _one(0.5, level=0.25).verdict == NOT_JUDGED
    assert _one(0.0, level=0.9).verdict == FAIL                # the level alone is beyond it


def test_the_users_limit_judges_the_peak_beside_the_level():
    level, peak = _judge(0.60, limit_v=0.5)
    assert (level.verdict, peak.item, peak.verdict) == (PASS, "noise_peak_v", FAIL)
    assert peak.source.key == "limits.noise_peak_v" and X.overall([level, peak])[0] == FAIL
    assert _judge(0.45, limit_v=0.5)[1].verdict == NOT_JUDGED
    assert _judge(0.39, limit_v=0.5)[1].verdict == PASS


def test_without_thresholds_and_limit_nothing_is_judged():
    v = _one(0.01, thresholds=None)
    assert (v.verdict, v.limit, v.source) == (NOT_JUDGED, None, None) and NO_THRESHOLDS_REASON in v.reason
    assert X.overall([v])[0] == NOT_JUDGED and X.overall([v])[2] == [v]


@pytest.mark.parametrize("state, name", [("low", "Vinl"), ("high", "Vinh")])
def test_without_thresholds_the_limit_passes_and_the_line_stays_not_judged(state, name):
    level, peak = _judge(0.1, thresholds=None, limit_v=0.5, state=state)
    assert (level.verdict, peak.verdict) == (NOT_JUDGED, PASS)
    assert level.reason.startswith(f"receiver U2.1 has no {name}: ")
    assert X.overall([level, peak]) == (NOT_JUDGED, [], [level])


def test_for_a_pair_the_users_limit_alone_decides():
    entries = _judge(0.1, thresholds=None, limit_v=0.5, pair=True)
    assert [e.verdict for e in entries] == [NOT_JUDGED, PASS] and X.overall(entries) == (PASS, [], [])
    assert X.overall(_judge(0.1, thresholds=None, pair=True))[0] == NOT_JUDGED      # and no limit


@pytest.mark.parametrize("simulated", [0.1, 0.79, 3.0])
def test_super_quick_is_never_judged_and_does_not_hint_the_outcome(simulated):
    entries = _judge(simulated, limit_v=0.5, super_quick=True)
    assert {(e.verdict, e.reason) for e in entries} == {(NOT_JUDGED, SUPER_QUICK_REASON)}
    assert X.overall(entries)[0] == NOT_JUDGED


# ---------------------------------------------------------------------- the passes that must not be given

@pytest.mark.parametrize("change", [
    {"coupling": None}, {"step": None}, {"merge": None}, {"hidden": None}, {"left_out": None},
    {"elsewhere": None}, {"chains": None}, {"pads": None},
    {"unseen": None}, {"left_out": float("nan")}, {"unseen": float("inf")},
    {"level": float("nan")}, {"ended": False}, {"doubts": ["AGG3: doubt"]}])
def test_anything_unknown_or_doubtful_holds_a_pass_back(change):
    assert _one(0.1).verdict == PASS
    v = _one(0.1, **change)
    assert v.verdict == NOT_JUDGED and v.reason


@pytest.mark.parametrize("simulated", [None, float("nan")])
def test_a_peak_not_measured_is_not_judged(simulated):
    v = _one(simulated)
    assert (v.verdict, v.value, v.value_with_errors) == (NOT_JUDGED, None, None)


def test_a_doubt_does_not_soften_a_fail():
    assert _one(0.9, doubts=["AGG3: doubt"], ended=False, left_out=None).verdict == FAIL


def test_a_large_peak_beyond_the_rail_holds_the_limits_pass_back_and_never_fails():
    level, peak = _judge(0.1, limit_v=0.5, other_side_v=0.9)
    assert level.verdict == PASS                               # away from the threshold: reported only
    assert peak.verdict == NOT_JUDGED and "other side" in peak.reason


def test_a_negative_part_and_a_bad_state_are_refused():
    with pytest.raises(ValueError, match="left_out_v"):
        _parts(0.1, left_out=-0.1)
    with pytest.raises(ValueError, match="low or high"):
        _judge(0.1, state="rising", level=0.0)


# ---------------------------------------------------------------------- a group in the document's shape

def _aggressor(net, peak, *, state="simulated", error=0.0, assumed=False, reliable=True):
    return {**copy.deepcopy(SAMPLE["groups"][0]["aggressors"][0]), "net": net, "state": state, "peak_v": peak,
            "next_v": peak, "fext_v": 0.0, "error_v": error, "drive_assumed": assumed,
            "error_reliable": reliable, "elsewhere_mm": 0.0}


def _run(peak, *, state="low", edge="rising", corner="typ", ended=True):
    toward, away = ("peak_above_v", "peak_below_v") if state == "low" else ("peak_below_v", "peak_above_v")
    ends = [{"probe": pin, "end": end, "level_v": 0.0 if state == "low" else 3.3, toward: peak, away: 0.0,
             "t_above_s": 1e-9, "t_below_s": 1e-9, "end_offset_v": 0.0, "ended": ended}
            for pin, end in (("U1.1", "near"), ("U2.1", "far"))]
    return {"corner": corner, "victim_state": state, "aggressor_edge": edge, "step_s": 1e-12,
            "label": f"{corner}, victim {state}, aggressors {edge}", "step_error_v": 0.001,
            "merge_error_v": 0.0, "ends": ends}


def _group(aggressors, runs, *, thresholds=TH, unseen=0.001, **kw):
    left = sum(a["peak_v"] + a["error_v"] for a in aggressors if a["state"] in ("left_out", "no_channel"))
    corners = {r["corner"] for r in runs}
    kw.setdefault("left_out_total_v", left)
    kw.setdefault("stripline", False)
    kw.setdefault("pads_vias_v", 0.0)
    return X.group_doc(name="G", victim={"name": "V", "kind": "channel", "nets": ["V"], "driver": "U1.1",
                                         "receivers": ["U2.1"]}, aggressors=aggressors, max_aggressors=4,
                       unseen_bound_v=unseen, runs=runs,
                       thresholds={c: {"U2.1": thresholds} for c in corners}, **kw)


@pytest.mark.parametrize("part", ["merge", "hidden"])
def test_the_joining_error_and_a_hidden_aggressor_count_both_ways(part):
    assert _one(0.60, **{part: 0.15}).verdict == NOT_JUDGED        # 0.70 without it
    assert _one(0.84).verdict == FAIL and _one(0.84, **{part: 0.05}).verdict == NOT_JUDGED
    assert _one(0.95, **{part: 0.05}).verdict == FAIL


def test_an_aggressor_behind_a_line_not_simulated_counts_whole():
    """0.02 V simulated, as the line in between is held at 0 V; the estimate says 2 x (0.2 + 0) V and more."""
    quiet = _aggressor("MID", 0.0, state="quiet")
    seen = _aggressor("A", 0.2, error=0.01)
    assert _group([seen, quiet], [_run(0.02)])["verdict"] == PASS
    g = _group([{**seen, "hidden_by": ["MID"]}, quiet], [_run(0.5)])
    assert g["verdict"] == NOT_JUDGED and "straddles" in g["not_judged"][0]["reason"]
    assert g["noise"]["hidden_v"] == pytest.approx(g["ends_factor"] * (0.4 + 0.04))
    assert g["hidden_aggressors"] == [{"net": "A", "channel": "AGG1", "hidden_by": ["MID"],
                                       "noise_v": pytest.approx(0.44)}]
    loose = _group([{**seen, "hidden_by": ["MID"], "error_reliable": False}, quiet], [_run(0.02)])
    assert loose["verdict"] == NOT_JUDGED and "A: its coupling error is not reliable" in \
        loose["not_judged"][0]["reason"]
    assert any("A is behind MID" in x for x in X.crosstalk_text(_document([g])))


def test_the_errors_of_the_coupled_sections_replace_the_rankings():
    a = {**_aggressor("A", 0.3, error=0.2), "coupling_next_error_v": 0.01, "coupling_fext_error_v": 0.02,
         "coupling_error_reliable": True, "through_v": 0.0}
    g = _group([a], [_run(0.3)])
    assert g["verdict"] == PASS and g["noise"]["coupling_error_v"] == pytest.approx(0.06)
    for change in ({"coupling_next_error_v": None}, {"coupling_error_reliable": False}):
        assert _group([{**a, **change}], [_run(0.3)])["verdict"] == NOT_JUDGED


def _added(*aggressors, factor=1.0, stripline=False, unseen=0.0, total=None, swing=3.3, pads=0.0):
    left = sum(a["peak_v"] + a["error_v"] for a in aggressors if a["state"] in ("left_out", "no_channel"))
    return X.added_noise(aggressors, left_out_total_v=left if total is None else total, unseen_bound_v=unseen,
                         ends_factor=factor, stripline=stripline, largest_swing_v=swing, pads_vias_v=pads)


def _net(name, near, far, near_error, far_error, *, state="simulated", **more):
    return {**_aggressor(name, max(near, abs(far)), state=state, error=max(near_error, far_error)),
            "next_v": near, "fext_v": far, "next_error_v": near_error, "fext_error_v": far_error, **more}


def test_the_added_parts_on_written_numbers():
    """A 0.2 / -0.1 V net with errors 0.03 / 0.02 V, 0.01 V of each through other lines: 0.6 V at an open
    receiver, with an error of 2 (0.03 + 0.02) - 2 x 0.01 = 0.08 V."""
    a = _net("A", 0.2, -0.1, 0.03, 0.02, through_v=0.01)
    assert _added(a, factor=2.0) == pytest.approx({
        "coupling_error_v": 0.16, "hidden_v": 0.0, "left_out_v": 0.0, "elsewhere_v": 0.0, "chains_v": 0.0,
        "pads_vias_v": 0.0,
        "unseen_v": 0.0})
    assert _added({**a, "hidden_by": ["M"]}, factor=2.0)["hidden_v"] == pytest.approx(2.0 * 0.68)
    assert _added({**a, "state": "left_out"}, factor=2.0)["left_out_v"] == pytest.approx(2.0 * 0.68)
    assert _added({**a, "state": "left_out"}, total=0.33)["left_out_v"] == pytest.approx(0.68 + 4 * 0.1)
    assert _added(a, factor=2.0, unseen=0.05)["unseen_v"] == pytest.approx(0.4)


@pytest.mark.parametrize("state", ["simulated", "left_out", "no_channel", "quiet"])
def test_a_net_that_can_bring_noise_from_elsewhere_counts_once_more(state):
    a = _net("A", 0.2, -0.1, 0.03, 0.02, state=state, through_v=0.01, elsewhere_mm=12.0)
    assert _added(a, factor=1.5)["elsewhere_v"] == pytest.approx(1.5 * 0.68)
    del a["elsewhere_mm"]
    assert _added(a)["elsewhere_v"] is None                    # not known: nothing passes


def test_a_stripline_beside_other_nets_gets_a_share_of_the_largest_swing():
    """Of any net that may switch: here the only one listed is quiet, and one that is not starts the chain."""
    quiet = _net("A", 0.1, 0.0, 0.0, 0.0, state="quiet", swing_v=1.8)
    assert _added(quiet, stripline=True, factor=3.0)["chains_v"] == pytest.approx(0.033)
    assert _added(quiet, stripline=False)["chains_v"] == 0.0
    assert _added(quiet, stripline=None)["chains_v"] is None
    assert _added(quiet, stripline=True, swing=None)["chains_v"] is None


def test_what_goes_through_other_lines_stays_beside_the_sections_errors():
    a = _net("A", 0.2, -0.1, 0.03, 0.02, coupling_next_error_v=0.004, coupling_fext_error_v=0.001,
             coupling_error_reliable=True)
    assert _added({**a, "through_v": 0.01})["coupling_error_v"] == pytest.approx(0.01 + 0.02)
    del a["through_v"]                                         # not told apart: all of it
    assert _added(a)["coupling_error_v"] == pytest.approx(0.01 + 0.1)


def test_an_unreliable_quiet_net_counts_only_when_it_can_bring_noise():
    quiet = _aggressor("Q", 0.001, state="quiet", reliable=False)
    assert _group([_aggressor("A", 0.1), quiet], [_run(0.1)])["verdict"] == PASS
    g = _group([_aggressor("A", 0.1), {**quiet, "elsewhere_mm": 9.0}], [_run(0.1)])
    assert g["verdict"] == NOT_JUDGED and "Q: its coupling error" in g["not_judged"][0]["reason"]


def test_the_coupling_at_pads_and_vias_is_never_taken_as_zero():
    assert _added(pads=0.02)["pads_vias_v"] == 0.02 and _added(pads=None)["pads_vias_v"] is None
    assert _group([_aggressor("A", 0.1)], [_run(0.1)], pads_vias_v=0.0)["verdict"] == PASS
    g = _group([_aggressor("A", 0.1)], [_run(0.1)], pads_vias_v=None)
    assert g["verdict"] == NOT_JUDGED and "pads and vias" in g["not_judged"][0]["reason"]


def test_the_ends_factor_compares_the_peak_with_what_the_simulation_holds():
    a, runs = _aggressor("A", 0.1), [_run(0.3)]
    assert X.ends_factor([a], runs, inside_v=0.1) == pytest.approx(3.0)
    assert X.ends_factor([a], runs, inside_v=0.0) is None                    # a peak that nothing explains
    assert X.ends_factor([a], [_run(1e-12, near=0.0)], inside_v=0.0) == 1.0
    g = _group([a], runs, inside_v=0.1, pads_vias_v=0.01)
    assert g["ends_factor"] == pytest.approx(3.0) and g["noise"]["pads_vias_v"] == pytest.approx(0.03)


def test_an_end_that_is_not_judged_and_has_not_ended_is_said():
    run = _run(0.1)
    run["ends"][0]["ended"] = False
    g = _group([_aggressor("A", 0.1)], [run])
    assert g["verdict"] == PASS
    (text,) = [w for w in g["warnings"] if "has not ended" in w]
    assert text.startswith(f"the noise at {run['ends'][0]['probe']}, an end that is not judged")
    assert not [w for w in _group([_aggressor("A", 0.1)], [_run(0.1)])["warnings"] if "has not ended" in w]


def test_a_doubt_of_the_group_holds_its_pass_back():
    g = _group([_aggressor("A", 0.1)], [_run(0.1)], doubts=["coupling that may be missing: A crosses V"])
    assert g["verdict"] == NOT_JUDGED and "A crosses V" in g["not_judged"][0]["reason"]
    assert _group([_aggressor("A", 0.1)], [_run(1.5)], doubts=["x"])["verdict"] == FAIL


def test_a_clean_group_passes():
    g = _group([_aggressor("A", 0.3), _aggressor("B", 0.05, state="left_out")], [_run(0.3)])
    assert g["verdict"] == PASS and g["not_judged"] == [] and g["ends_factor"] == 1.0


def test_a_strong_neighbour_without_a_channel_gives_no_pass():
    g = _group([_aggressor("A", 0.1), _aggressor("N", 0.2, state="no_channel", assumed=True)], [_run(0.1)])
    (v,) = g["not_judged"]
    assert g["verdict"] == NOT_JUDGED
    assert v["reason"] == "N: its drive is assumed (no confirmed channel)"


def test_a_neighbour_without_a_channel_with_a_confirmed_drive_can_pass():
    g = _group([_aggressor("A", 0.1), _aggressor("N", 0.2, state="no_channel")], [_run(0.1)])
    assert g["verdict"] == PASS


@pytest.mark.parametrize("state", ["simulated", "left_out"])
def test_an_unreliable_coupling_error_gives_no_pass(state):
    g = _group([_aggressor("A", 0.1), _aggressor("B", 0.01, state=state, reliable=False)], [_run(0.1)])
    assert g["verdict"] == NOT_JUDGED
    assert "B: its coupling error is not reliable" in g["not_judged"][0]["reason"]


def test_a_left_out_net_that_alone_crosses_the_threshold_gives_no_pass():
    g = _group([_aggressor("A", 0.01), _aggressor("B", 0.9, state="left_out")], [_run(0.01)])
    assert g["verdict"] == NOT_JUDGED and "(B)" in g["not_judged"][0]["reason"]


def test_one_of_two_equal_neighbours_simulated_counts_the_other():
    g = _group([_aggressor("A", 0.45), _aggressor("B", 0.45, state="left_out")], [_run(0.45)])
    assert g["verdict"] == NOT_JUDGED                          # 0.45, 2 x 0.45, the step, 4 x the unseen
    assert g["noise"]["total_v"] == pytest.approx(0.45 + 0.9 + 0.001 + 0.004)


def test_a_net_left_out_counts_as_at_an_open_receiver():
    """Its peak alone stays inside (0.2 + 0.25 < 0.8); its near-end and far-end noise, both doubled at an open
    receiver, do not (0.2 + 2 x (0.25 + 0.2) > 0.8)."""
    b = {**_aggressor("B", 0.25, state="left_out"), "fext_v": -0.2}
    g = _group([_aggressor("A", 0.2), b], [_run(0.2)])
    assert g["left_out_total_v"] == 0.25 and g["ends_factor"] == 1.0
    assert g["noise"]["left_out_v"] == pytest.approx(0.9) and g["noise"]["unseen_v"] == pytest.approx(0.004)
    assert g["verdict"] == NOT_JUDGED and "(B)" in g["not_judged"][0]["reason"]


def test_a_simulation_above_the_open_end_sum_raises_every_estimate():
    """0.6 V simulated where the simulated net's open-end noise is 2 x (0.1 + 0.05) = 0.3 V: all x 2."""
    a = {**_aggressor("A", 0.1, error=0.01), "fext_v": -0.05}
    g = _group([a, _aggressor("B", 0.01, state="left_out")], [_run(0.6)])
    assert g["ends_factor"] == pytest.approx(2.0)
    assert g["noise"]["left_out_v"] == pytest.approx(0.04) and g["noise"]["unseen_v"] == pytest.approx(0.008)
    assert g["noise"]["coupling_error_v"] == pytest.approx(2 * 2 * (0.01 + 0.01))


def test_the_separate_errors_of_near_and_far_end_are_used_when_given():
    a = {**_aggressor("A", 0.1, error=0.01), "next_error_v": 0.01, "fext_error_v": 0.03}
    assert _group([a], [_run(0.1)])["noise"]["coupling_error_v"] == pytest.approx(0.08)


def test_a_fail_with_an_unreliable_error_says_so():
    nets = [_aggressor("A", 1.5, reliable=False), _aggressor("B", 0.1, state="left_out", reliable=False)]
    (v,) = _group(nets, [_run(1.5)])["failed"]
    assert v["reason"].endswith("the coupling error of A is not reliable")


def test_a_left_out_total_below_its_nets_is_not_believed():
    nets = [_aggressor("A", 0.1), _aggressor("B", 0.75, state="left_out")]
    assert _group(nets, [_run(0.1)], left_out_total_v=0.0)["verdict"] == NOT_JUDGED
    assert _group(nets, [_run(0.1)], left_out_total_v=None)["verdict"] == NOT_JUDGED
    only = [_aggressor("A", 0.1)]                              # a total with more in it than the nets listed
    assert _group(only, [_run(0.1)], left_out_total_v=0.2)["noise"]["left_out_v"] == pytest.approx(0.8)


def test_a_quiet_net_is_listed_and_not_counted():
    g = _group([_aggressor("A", 0.1), _aggressor("Q", 5.0, state="quiet", assumed=True)], [_run(0.1)])
    assert g["verdict"] == PASS and "declared quiet by the user: Q" in g["verdict_note"]


@pytest.mark.parametrize("key", ["error_reliable", "drive_assumed", "error_v", "fext_v"])
def test_an_estimate_that_states_nothing_about_itself_is_a_doubt(key):
    a = _aggressor("A", 0.1)
    del a[key]
    assert _group([a], [_run(0.1)])["verdict"] == NOT_JUDGED


def test_every_run_and_receiver_must_pass():
    runs = [_run(0.1), _run(1.5, state="high", edge="falling")]
    g = _group([_aggressor("A", 1.5)], runs)
    assert g["verdict"] == FAIL and [v["verdict"] for v in g["verdicts"]] == [PASS, FAIL]
    assert g["worst"] == {"run": 1, "probe": "U2.1", "peak_v": 1.5}
    runs[1]["ends"] = runs[1]["ends"][:1]                      # the receiver was not measured in that run
    assert _group([_aggressor("A", 1.5)], runs)["verdict"] == NOT_JUDGED


def test_only_the_receivers_are_judged():
    run = _run(0.1)
    run["ends"][0]["peak_above_v"] = 0.12
    g = _group([_aggressor("A", 0.2)], [run])
    assert [v["probe"] for v in g["verdicts"]] == ["U2.1"]


def test_each_corner_is_judged_with_its_own_thresholds():
    runs = [_run(0.5, corner="min"), _run(0.5, corner="max")]
    th = {"min": {"U2.1": user_thresholds(vinl_v=0.4, vinh_v=2.0)}, "max": {"U2.1": TH}}
    g = X.group_doc(name="G", victim={"name": "V", "receivers": ["U2.1"]}, aggressors=[_aggressor("A", 0.5)],
                    max_aggressors=4, left_out_total_v=0.0, unseen_bound_v=0.0, runs=runs, thresholds=th,
                    stripline=False, pads_vias_v=0.0)
    assert [v["verdict"] for v in g["verdicts"]] == [FAIL, PASS]
    assert g["thresholds"] == {"U2.1": {"vinl_v": 0.4, "vinh_v": 2.0}}


def test_nothing_simulated_is_not_a_pass():
    g = _group([_aggressor("N", 0.001, state="no_channel")], [])
    assert g["verdict"] == NOT_JUDGED and g["not_judged"][0]["reason"] == X.NOTHING_SIMULATED
    json.dumps(g, allow_nan=False)


def test_find_only_judges_nothing():
    g = _group([_aggressor("A", 0.1)], [], find_only=True)
    assert (g["verdict"], g["verdicts"], g["verdict_note"]) == (NOT_JUDGED, [], X.FIND_ONLY_NOTE)


# ---------------------------------------------------------------------- the document and its files

def _sample_group():
    s = SAMPLE["groups"][0]
    keys = ("name", "victim", "aggressors", "max_aggressors", "left_out_total_v", "unseen_bound_v", "runs",
            "sections", "assumptions", "warnings", "stripline", "pads_vias_v",
            "inside_v")
    return X.group_doc(**{k: s[k] for k in keys}, thresholds={"typ": {"U2.1": TH}})


def _document(groups=None, blocked=(), **kw):
    groups = [_sample_group()] if groups is None else groups
    return X.crosstalk_document(groups, blocked, [g["name"] for g in groups], project="p.yml", **kw)


def _missing(want, got, path="$"):
    """The keys of the agreed document that ``got`` does not have."""
    if isinstance(want, dict):
        lost = [f"{path}.{k}" for k in want if k not in (got or {})]
        return lost + [x for k in want if k in (got or {}) for x in _missing(want[k], got[k], f"{path}.{k}")]
    if isinstance(want, list) and want and got:
        return _missing(want[0], got[0], f"{path}[0]")
    return []


def test_the_document_has_every_key_of_the_agreed_one():
    doc = _document()
    assert _missing({k: v for k, v in SAMPLE.items() if k != "extraction_mode"}, doc) == []
    assert (doc["verdict"], doc["groups"][0]["worst"]) == (NOT_JUDGED, SAMPLE["groups"][0]["worst"])
    first = doc["groups"][0]["verdicts"][0]
    want = SAMPLE["groups"][0]["verdicts"][0]
    assert [first[k] for k in ("verdict", "reason", "value")] == [want[k] for k in ("verdict", "reason",
                                                                                     "value")]
    json.dumps(doc, allow_nan=False)


def test_the_documents_verdict_is_the_worst_of_its_groups():
    ok, bad = (_group([_aggressor("A", p)], [_run(p)]) for p in (0.1, 1.0))
    held = _group([_aggressor("A", 0.1, reliable=False)], [_run(0.1)])
    error = {"name": "E", "code": "si_not_confirmed", "message": "m", "hint": "h"}
    assert _document([ok])["verdict"] == PASS
    assert _document([ok, held])["verdict"] == NOT_JUDGED
    assert _document([ok, held, bad])["verdict"] == FAIL
    assert _document([ok, bad], [error])["verdict"] == "error"
    absent = _document([ok], [{**error, "verdict": NOT_JUDGED}])
    assert absent["verdict"] == NOT_JUDGED and absent["not_judged"][0]["reason"] == "m"
    assert _document([])["verdict"] == NOT_JUDGED


def test_a_preset_is_cited():
    th = preset_thresholds("p33", vinl_v=0.8, vinh_v=2.0, citation="JESD8C")
    src = _group([_aggressor("A", 0.1)], [_run(0.1)], thresholds=th)["verdicts"][0]["source"]
    assert (src["kind"], src["name"], src["citation"], src["text"]) == ("preset", "p33", "JESD8C",
                                                                       "preset p33 (JESD8C)")


def test_the_text_names_every_neighbour_and_the_verdict():
    error = {"name": "E", "code": "si_not_confirmed", "message": "m", "hint": "h"}
    text = "\n".join(X.crosstalk_text(_document(blocked=[error])))
    for a in SAMPLE["groups"][0]["aggressors"]:
        assert f"    {a['net']}: " in text
    assert "NOT_JUDGED U2.1 held_level_v (typ, victim low, aggressors rising)" in text
    assert "BLOCKED E (si_not_confirmed): m" in text and "Verdict: error." in text
    X.crosstalk_text(_document([_group([], [])]))              # nothing found: still a report


def test_the_table_holds_verdicts_peaks_and_neighbours(tmp_path):
    doc = _document()
    rows = list(csv.DictReader(open(X.write_crosstalk_csv(doc, tmp_path / "t.csv"), encoding="utf-8")))
    kinds = [r["row"] for r in rows]
    assert (kinds.count("verdict"), kinds.count("peak"), kinds.count("neighbour")) == (4, 16, 4)
    assert float(rows[0]["value"]) == 0.31 and rows[0]["verdict"] == NOT_JUDGED
    doc["disclaimer"] = SUPER_QUICK_DISCLAIMER
    first = X.write_crosstalk_csv(doc, tmp_path / "q.csv").read_text(encoding="utf-8").splitlines()[0]
    assert SUPER_QUICK_DISCLAIMER in first


def test_the_waveforms_are_written_per_run(tmp_path):
    runs = [_run(0.1), _run(0.1, state="high")]
    t = np.linspace(0.0, 1e-9, 5)
    waves = [SiCornerWaves(r["label"], 2.5e-10, t, {"U1.1": t * 0, "U2.1": t * 1e8}) for r in runs]
    path = X.write_crosstalk_wave_csv(runs, waves, tmp_path / "w.csv")
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    assert len(rows) == 10 and rows[-1]["victim_state"] == "high" and float(rows[-1]["U2.1_v"]) == 0.1
    png = X.write_crosstalk_png(runs, waves, {"U2.1": {"vinl_v": 0.8, "vinh_v": 2.0}}, tmp_path / "w.png")
    assert png.read_bytes()[:4] == b"\x89PNG"
    with pytest.raises(ValueError):
        X.write_crosstalk_wave_csv(runs, waves[:1], tmp_path / "x.csv")


def test_the_module_loads_no_engine_and_no_qt():
    code = ("import sys, coppernicus.crosstalk_results; "
            "print([m for m in sys.modules if m.split('.')[0] in ('kipi', 'PySide6') "
            "or m.startswith('coppernicus.engine')])")
    assert run_py(["-c", code], check=True, timeout=120).stdout.strip() == "[]"
