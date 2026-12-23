"""The differential pair's document (``coppernicus.pair_results``, 0.7.0): the verdicts on written
numbers (pass, fail, straddle, not reliable), the document's shape against ``tests/data/si_pair_doc.json``,
its text, CSVs and PNGs. No engine, no Qt."""

from __future__ import annotations

import csv
import dataclasses
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from coppernicus import pair_results as PR
from coppernicus.results import SiCornerWaves

SAMPLE = json.loads((Path(__file__).parent / "data" / "si_pair_doc.json").read_text(encoding="utf-8"))
LIMITS = {"zdiff_min_ohm": 90.0, "zdiff_max_ohm": 110.0, "zcm_min_ohm": None, "zcm_max_ohm": None,
          "skew_max_s": 2e-11}


def _section(**kw):
    base = dict(index=0, start_mm=2.0, end_mm=48.0, length_mm=46.0, layer="F.Cu", width_p_mm=0.15,
                width_n_mm=0.15, gap_mm=0.2, zodd_ohm=50.6, zeven_ohm=66.0, zdiff_ohm=101.2, zcm_ohm=33.0,
                zdiff_error_ohm=2.1, zcm_error_ohm=0.9, error_reliable=True, symmetric=True, path=0)
    return PR.PairSection(**{**base, **kw})


def _receiver(**kw):
    base = dict(probe_p="U4.1", probe_n="U4.2", v_diff_high_v=1.9, v_diff_low_v=-1.9, cm_peak_to_peak_v=0.08,
                skew_s=1.2e-11, skew_n_minus_p_s=1.2e-11, skew_error_s=5e-13, skew_reliable=True,
                skew_reason="", skew_step_error_s=2e-13, skew_line_error_s=3e-13)
    return PR.PairReceiver(**{**base, **kw})


def _member(name, pins, length, delay):
    return PR.PairMember(channel=name, nets=[name], driver=pins[0], receivers=[pins[1]], length_mm=length,
                         delay_s=delay)


def _result(**kw):
    base = dict(name="CLK", p=_member("CLK_P", ("U3.1", "U4.1"), 50.0, 3.1e-10),
                n=_member("CLK_N", ("U3.2", "U4.2"), 52.0, 3.22e-10), sections=[_section()],
                limits=dict(LIMITS),
                across_parts=[{"ref": "R9", "resistance_ohm": 100.0, "pins": ["U4.1", "U4.2"]}],
                corners=[PR.PairCorner("typ", 6.25e-12, 0.002, [_receiver()])])
    return PR.PairResult(**{**base, **kw})


def _items(doc, item):
    return [v for v in doc["verdicts"] if v["item"] == item]


# ---------------------------------------------------------------------- what is not modelled

def test_an_open_point_turns_a_pass_and_leaves_a_fail():
    """Coupling left out: the pair and its skew no longer pass; a skew that fails still fails; with no limit
    nothing is added."""
    held = PR.pair_doc(_result(open_points=["N crosses P"]))
    assert held["verdict"] == "not_judged" and _items(held, "zdiff_ohm")[0]["verdict"] == "pass"
    assert _items(held, "skew_s")[0]["verdict"] == "not_judged"
    (own,) = _items(held, PR.COUPLING_ITEM)
    assert own["reason"] == "N crosses P" and own["limit"] is None
    text = PR.pair_text(PR.pair_summary([held], [], ["CLK"]))
    assert any("coupling_modelled: N crosses P" in x for x in text)
    late = [PR.PairCorner("typ", 6.25e-12, 0.002, [_receiver(skew_s=5e-11)])]
    assert PR.pair_doc(_result(open_points=["N crosses P"], corners=late))["verdict"] == "fail"
    assert PR.pair_doc(_result(open_points=["x"], limits=dict.fromkeys(LIMITS)))["verdicts"] == []


# ---------------------------------------------------------------------- the judges

@pytest.mark.parametrize("value, error, reliable, lo, hi, verdict, words", [
    (101.2, 2.1, True, 90.0, 110.0, "pass", ""),
    (100.0, 10.0, True, 90.0, 110.0, "pass", ""),                # the band touches both limits: inside
    (120.0, 2.0, True, 90.0, 110.0, "fail", "above"),
    (80.0, 2.0, True, 90.0, 110.0, "fail", "below"),
    (109.0, 2.0, True, 90.0, 110.0, "not_judged", "straddles"),
    (111.0, 2.0, True, 90.0, 110.0, "not_judged", "straddles"),  # the value beyond, its band across
    (89.0, 2.0, True, 90.0, None, "not_judged", "straddles"),
    (101.2, 2.1, False, 90.0, 110.0, "not_judged", "no reliable"),
    (300.0, 2.1, False, 90.0, 110.0, "not_judged", "no reliable"),
    (101.2, None, True, 90.0, 110.0, "not_judged", "no reliable"),
    (None, 2.1, True, 90.0, 110.0, "not_judged", "no value"),
    (float("nan"), 2.1, True, 90.0, 110.0, "not_judged", "no value"),
    (101.2, float("nan"), True, 90.0, 110.0, "not_judged", "no reliable"),
])
def test_a_value_is_judged_with_its_whole_error_band(value, error, reliable, lo, hi, verdict, words):
    got, reason = PR.judge_band(value, error, reliable, lo, hi, unit="ohm")
    assert got == verdict and words in reason


def test_something_blocking_is_never_a_pass():
    got, reason = PR.judge_band(100.0, 1.0, True, 90.0, 110.0, unit="ohm", blocking=["no reference"])
    assert (got, "no reference" in reason) == ("not_judged", True)


@pytest.mark.parametrize("skew, error, reliable, verdict", [
    (1.2e-11, 5e-13, True, "pass"),
    (2.1e-11, 5e-13, True, "fail"),
    (1.98e-11, 5e-13, True, "not_judged"),
    (2.02e-11, 5e-13, True, "not_judged"),
    (1.2e-11, 5e-13, False, "not_judged"),
    (None, None, False, "not_judged"),
    (1.2e-11, None, True, "not_judged"),
])
def test_the_skew_is_judged_with_the_step_error(skew, error, reliable, verdict):
    r = _receiver(skew_s=skew, skew_error_s=error, skew_reliable=reliable,
                  skew_reason="" if reliable else "n crosses 50 % more than once on edge 1")
    doc = PR.pair_doc(_result(corners=[PR.PairCorner("typ", 6.25e-12, 0.002, [r])]))
    (v,) = _items(doc, "skew_s")
    assert v["verdict"] == verdict and v["limit"] == 2e-11 and v["limit_kind"] == "max"
    assert (v["corner"], v["probe_p"], v["probe_n"]) == ("typ", "U4.1", "U4.2")
    assert v["source"]["kind"] == "user" and v["source"]["name"] == "skew_max_s"
    if not reliable:
        assert "more than once" in v["reason"]
    assert doc["verdict"] == verdict


# ---------------------------------------------------------------------- the pair

def test_the_document_has_the_agreed_shape():
    pair = PR.pair_doc(_result(), files={"waveform_csv": "", "waveform_png": "", "zdiff_png": ""})
    doc = PR.pair_summary([pair], [], ["CLK"], project="p.yml", board="b.kicad_pcb")
    assert set(SAMPLE) <= set(doc)
    want = SAMPLE["pairs"][0]
    assert set(want) <= set(pair)
    for key in ("p", "n", "limits", "coupled_length_mm", "uncoupled_length_p_mm", "uncoupled_length_n_mm",
                "length_difference_mm", "across_parts", "technical_trial", "verdict"):
        assert pair[key] == want[key], key
    assert pair["delay_difference_s"] == pytest.approx(want["delay_difference_s"], rel=1e-9, abs=0.0)
    assert {k: pair["profile"][0][k] for k in want["profile"][0]} == want["profile"][0]
    receiver = want["corners"]["typ"]["receivers"][0]
    assert {k: pair["corners"]["typ"]["receivers"][0][k] for k in receiver} == receiver
    (z,) = _items(pair, "zdiff_ohm")
    assert {k: z[k] for k in want["verdicts"][0]} == want["verdicts"][0]
    json.dumps(doc, allow_nan=False)


def test_a_fail_wins_over_a_not_judged_and_both_are_listed():
    bad = _section(index=1, zdiff_ohm=130.0)
    near = _section(index=2, zdiff_ohm=109.0)
    pair = PR.pair_doc(_result(sections=[_section(), bad, near]))
    assert pair["verdict"] == "fail"
    assert [p["verdict"] for p in pair["profile"]] == ["pass", "fail", "not_judged"]
    doc = PR.pair_summary([pair], [], ["CLK"])
    assert doc["verdict"] == "fail"
    assert [(v["pair"], v["section"]) for v in doc["failed"]] == [("CLK", 1)]
    assert [(v["pair"], v["section"]) for v in doc["not_judged"]] == [("CLK", 2)]


def test_one_side_of_a_limit_and_the_common_mode():
    lim = {**LIMITS, "zdiff_min_ohm": None, "zcm_min_ohm": 33.5}
    pair = PR.pair_doc(_result(limits=lim))
    (z,), (c,) = _items(pair, "zdiff_ohm"), _items(pair, "zcm_ohm")
    assert (z["limit"], z["limit_kind"], z["source"]["name"]) == (110.0, "max", "zdiff_max_ohm")
    assert (c["limit"], c["limit_kind"], c["verdict"]) == (33.5, "min", "not_judged")   # 33 +- 0.9
    assert pair["profile"][0]["verdict"] == "not_judged" and pair["verdict"] == "not_judged"


def test_an_unsymmetric_section_is_not_judged_and_says_why():
    pair = PR.pair_doc(_result(sections=[_section(symmetric=False, width_n_mm=0.3)]))
    (z,) = _items(pair, "zdiff_ohm")
    assert z["verdict"] == "not_judged" and "approximation" in z["reason"]
    assert pair["profile"][0]["symmetric"] is False


def test_a_short_stretch_is_listed_and_never_judged():
    short = _section(index=1, start_mm=48.0, end_mm=48.05, length_mm=0.05, zdiff_ohm=300.0)
    pair = PR.pair_doc(_result(sections=[_section(), short]))
    assert [p["verdict"] for p in pair["profile"]] == ["pass", "short"] and pair["verdict"] == "pass"
    alone = PR.pair_doc(_result(sections=[short]))
    assert alone["verdict"] == "not_judged" and _items(alone, "zdiff_ohm")[0]["section"] is None
    blocked = PR.pair_doc(_result(sections=[_section(), _section(index=1, length_mm=0.05,
                                                                 blocking=["no reference"])]))
    assert blocked["verdict"] == "not_judged"


def _cut_up(*zdiff, each=0.06, apart=0.0, on="p"):
    """A good section, then one of ``each`` mm per value of ``zdiff``, ``apart`` mm between them on the line
    ``on`` and none on the other."""
    out = [_section(start_n_mm=2.0, end_n_mm=48.0, path_n=0)]
    for k, z in enumerate(zdiff):
        at = {x: 48.0 + k * (each + (apart if x == on else 0.0)) for x in "pn"}
        out.append(_section(index=k + 1, start_mm=at["p"], end_mm=at["p"] + each, start_n_mm=at["n"],
                            end_n_mm=at["n"] + each, path_n=0, length_mm=each, zdiff_ohm=z))
    return out


@pytest.mark.parametrize("pieces, verdict, own", [
    (_cut_up(140.0, 141.0), "fail", ["fail", "fail"]),                    # 0.12 mm in a row outside
    (_cut_up(140.0, 109.0), "not_judged", ["not_judged", "not_judged"]),  # not inside, 0.06 mm of it outside
    (_cut_up(140.0), "pass", ["short"]),                                  # 0.06 mm: only listed
    (_cut_up(140.0, 141.0, each=0.04), "pass", ["short", "short"]),
    (_cut_up(140.0, 101.0, 140.0), "pass", ["short"] * 3),                # what lies between them passes
    (_cut_up(140.0, 141.0, apart=0.3), "fail", ["fail", "fail"]),         # they touch on N
    (_cut_up(140.0, 141.0, apart=0.3, on="n"), "fail", ["fail", "fail"]),  # and on P
])
def test_short_is_the_whole_run_of_touching_pieces(pieces, verdict, own):
    """A taper is cut into pieces under 0.1 mm: together they are as long as they are."""
    pair = PR.pair_doc(_result(sections=pieces))
    assert [s["verdict"] for s in pair["profile"]] == ["pass", *own] and pair["verdict"] == verdict
    judged = [v for v in _items(pair, "zdiff_ohm") if v["section"]]
    assert len(judged) == sum(x != "short" for x in own)
    assert all("in a run of 0.12 mm" in v["reason"] for v in judged)


def test_a_run_goes_on_over_every_kind_of_piece():
    """0.06 mm of a coupled section, 0.03 mm where the lines run apart and 0.03 mm that the next section
    hides, touching and none inside the limits: not judged. Without the middle they are three short ones."""
    def pair(middle):
        next_one = _section(index=2, start_mm=48.09, end_mm=60.0, length_mm=11.91, differing=[
            PR.PairDiffering("", 48.09, 48.12, zdiff_ohm=140.0, zdiff_error_ohm=2.0, error_reliable=True)])
        return PR.pair_doc(_result(sections=[*_cut_up(140.0), next_one], apart=[_apart(
            start_mm=48.06, end_mm=48.09, uncoupled_p_mm=0.03, uncoupled_n_mm=0.03, run_mm=0.03,
            zdiff_ohm=middle)]))
    held = pair(140.0)
    assert [s["verdict"] for s in held["profile"]] == ["pass", "not_judged", "not_judged", "not_judged"]
    assert held["verdict"] == "not_judged" and "under 0.1 mm" not in held["verdict_note"]
    assert "a changed stretch at 48.09 to 48.12 mm" in _items(held, "zdiff_ohm")[2]["reason"]
    assert pair(102.0)["verdict"] == "pass"


@pytest.mark.parametrize("odd, verdict, own", [
    (dict(zdiff_ohm=109.0), "not_judged", "not_judged"),                          # across the limit
    (dict(error_reliable=False), "not_judged", "not_judged"),
    (dict(zdiff_error_ohm=None), "not_judged", "not_judged"),
    (dict(zdiff_ohm=None), "not_judged", "not_judged"),
    (dict(symmetric=False), "not_judged", "not_judged"),
    (dict(blocking=["no reference"]), "not_judged", "not_judged"),
    (dict(start_mm=48.0, end_mm=48.05, length_mm=0.05, zdiff_ohm=109.0), "pass", "short"),    # only listed
    (dict(length_mm=0.05, blocking=["no reference"]), "not_judged", "not_judged"),
])
def test_one_section_not_judged_holds_back_the_pair_and_the_document(odd, verdict, own):
    """Any section not judged against a set limit: the pair and the document are not judged, or fail when
    another section fails, whatever passes beside it; only a short stretch does not hold them back."""
    good, held = _section(), _section(index=1, **odd)
    pair = PR.pair_doc(_result(sections=[good, held]))
    assert pair["profile"][1]["verdict"] == own and pair["profile"][0]["verdict"] == "pass"
    assert pair["verdict"] == verdict
    passed = {**PR.pair_doc(_result()), "name": "OTHER"}
    doc = PR.pair_summary([passed, pair], [], ["OTHER", "CLK"])
    assert passed["verdict"] == "pass" and doc["verdict"] == verdict
    bad = PR.pair_doc(_result(sections=[good, held, _section(index=2, zdiff_ohm=130.0)]))
    assert bad["verdict"] == "fail"
    assert PR.pair_summary([passed, bad], [], ["OTHER", "CLK"])["verdict"] == "fail"


def test_a_pair_without_limits_beside_one_that_passes_does_not_hold_the_document():
    free = {**PR.pair_doc(_result(limits=dict.fromkeys(LIMITS))), "name": "FREE"}
    doc = PR.pair_summary([PR.pair_doc(_result()), free], [], ["CLK", "FREE"])
    assert doc["verdict"] == "pass" and free["verdict"] == "not_judged"
    assert "nothing judged: FREE" in doc["verdict_note"]


def test_limits_that_nothing_could_be_judged_against_are_not_a_pass():
    none = PR.pair_doc(_result(sections=[], corners=[PR.PairCorner("typ", 1e-12, 0.001, [_receiver()])]))
    assert none["verdict"] == "not_judged" and "no coupled" in _items(none, "zdiff_ohm")[0]["reason"]
    dry = PR.pair_doc(_result(corners=[]))                              # extract only: no waveforms
    (skew,) = _items(dry, "skew_s")
    assert dry["verdict"] == skew["verdict"] == "not_judged" and skew["value"] is None
    assert "no skew to judge against skew_max_s" in skew["reason"] and "delay difference" in skew["reason"]
    text = "\n".join(PR.pair_text(PR.pair_summary([dry], [], ["CLK"])))
    assert "delay difference" in text and PR.NO_SKEW_REASON in text


def test_the_assumptions_say_what_a_skew_limit_judges():
    (text,) = [a for a in PR.ASSUMPTIONS if "skew_max_s" in a]
    assert "judges the buffers' rise and fall as well as the lines" in text
    assert "not the delay difference" in text


def test_without_limits_nothing_is_judged():
    pair = PR.pair_doc(_result(limits=dict.fromkeys(LIMITS)))
    assert pair["verdict"] == "not_judged" and pair["verdicts"] == []
    assert "No limits" in pair["verdict_note"]
    doc = PR.pair_summary([pair], [], ["CLK"])
    assert doc["verdict"] == "not_judged" and doc["not_judged"] == []


def test_super_quick_never_gives_a_verdict():
    pair = PR.pair_doc(_result(sections=[_section(zdiff_ohm=300.0)], super_quick=True))
    assert pair["verdict"] == "not_judged"
    assert {v["verdict"] for v in pair["verdicts"]} == {"not_judged"}
    assert [p["verdict"] for p in pair["profile"]] == ["not_judged"]


# ---------------------------------------------------------------------- where the lines run apart

def _apart(**kw):
    base = dict(start_mm=0.0, end_mm=2.0, uncoupled_p_mm=2.0, uncoupled_n_mm=2.0, run_mm=2.0,
                receiver="U4.1", layer="F.Cu", width_p_mm=0.15, width_n_mm=0.15, z0_p_ohm=50.0,
                z0_n_ohm=52.0, zdiff_ohm=102.0, zcm_ohm=25.5, zdiff_error_ohm=2.0, zcm_error_ohm=0.6,
                error_reliable=True)
    return PR.PairApart(**{**base, **kw})


@pytest.mark.parametrize("change, verdict, own", [
    ({}, "pass", "pass"),
    (dict(zdiff_ohm=160.0, zdiff_error_ohm=5.0), "fail", "fail"),
    (dict(zdiff_ohm=109.0), "not_judged", "not_judged"),
    (dict(error_reliable=False, error_reason="P: no reliable error on its Z0"), "not_judged", "not_judged"),
    (dict(zdiff_ohm=None, blocking=["5 mm of N have no partner"]), "not_judged", "not_judged"),
    (dict(zdiff_ohm=160.0, end_mm=0.05, run_mm=0.05), "pass", "short"),
    (dict(zdiff_ohm=160.0, end_mm=0.05), "fail", "fail"),                # a sliver of a stretch of 2 mm
    (dict(blocking=["no reference"], end_mm=0.05, run_mm=0.05), "not_judged", "not_judged"),
    (dict(zdiff_ohm=None, listed="over a pad"), "pass", ""),
])
def test_a_stretch_where_the_lines_run_apart_is_judged_too(change, verdict, own):
    pair = PR.pair_doc(_result(apart=[_apart(**change)]))
    row = pair["profile"][1]
    assert (row["index"], row["coupled"], row["verdict"], pair["verdict"]) == (1, False, own, verdict)
    entries = [v for v in _items(pair, "zdiff_ohm") if not v["coupled"]]
    assert [v["section"] for v in entries] == ([] if own in ("", "short") else [1])
    assert all("0 to" in v["reason"] and "apart" in v["reason"] for v in entries if v["verdict"] != "pass")


def _differing(**kw):
    base = dict(line="CLK_N", start_mm=20.0, end_mm=20.5, z0_ohm=80.0, section_z0_ohm=50.0,
                zdiff_ohm=131.0, zcm_ohm=36.0, zdiff_error_ohm=2.5, zcm_error_ohm=0.6, error_reliable=True)
    return PR.PairDiffering(**{**base, **kw})


@pytest.mark.parametrize("change, verdict, words", [
    ({}, "not_judged", "above 110"),
    (dict(zdiff_ohm=109.0), "not_judged", "straddles 110"),
    (dict(zdiff_ohm=104.0), "pass", ""),
    (dict(end_mm=20.05), "pass", ""),                                               # a short stretch
    (dict(error_reliable=False, error_reason="CLK_N: no Z0"), "not_judged", "CLK_N: no Z0"),
])
def test_a_section_passes_only_if_each_lines_own_z0_agrees_along_it(change, verdict, words):
    """The section's Zdiff passes; where a line's own Z0 is another, Zdiff with it must pass too. Its
    coupling is the section's, not measured there: never a fail."""
    along = [_differing(zdiff_ohm=102.0), _differing(**change)]
    pair = PR.pair_doc(_result(sections=[_section(differing=along)]))
    (z,) = _items(pair, "zdiff_ohm")
    assert z["verdict"] == pair["verdict"] == verdict and z["value"] == 101.2 and words in z["reason"]
    assert verdict == "pass" or "CLK_N" in z["reason"]
    bad = PR.pair_doc(_result(sections=[_section(zdiff_ohm=130.0, differing=along)]))
    assert bad["verdict"] == "fail"


def test_the_text_joins_the_lengths_inside_coupled_sections(tmp_path):
    """Three rows only longer inside a section: one line with their number and sums; each stays in the
    document and the CSV. A pad and an end not judged keep their lines."""
    rows = [_apart(start_mm=k, end_mm=k + 1.0, uncoupled_p_mm=0.0, uncoupled_n_mm=0.25, zdiff_ohm=None,
                   listed=PR.INSIDE) for k in range(3)]
    rows += [_apart(zdiff_ohm=None, listed="over a pad"),
             _apart(zdiff_ohm=None, blocking=["5 mm of N have no partner"])]
    doc = PR.pair_summary([PR.pair_doc(_result(apart=rows))], [], ["CLK"])
    lines = [x for x in PR.pair_text(doc) if "(uncoupled)" in x and "_ohm" not in x]
    assert len(lines) == 3
    assert "3 of the sections 1..3 (uncoupled): 0 mm of P and 0.75 mm of N in all" in lines[0]
    assert PR.INSIDE in lines[0] and "over a pad" in lines[1]
    assert len(doc["pairs"][0]["profile"]) == 6
    out = list(csv.reader(open(PR.write_pair_csv(doc, tmp_path / "v.csv"), encoding="utf-8")))
    assert [r[1] for r in out].count("uncoupled") == 5
    note = doc["pairs"][0]["verdict_note"]
    assert "2 mm of P and 2 mm of N over pads" in note and "0 mm of P and 0.75 mm of N" in note


def test_a_common_mode_limit_judges_the_apart_stretch_too():
    lim = {**LIMITS, "zcm_min_ohm": 30.0}
    pair = PR.pair_doc(_result(limits=lim, apart=[_apart()]))
    assert [(v["section"], v["verdict"]) for v in _items(pair, "zcm_ohm")] == [(0, "pass"), (1, "fail")]


def test_lines_apart_all_along_do_not_pass_and_a_fail_is_a_fail():
    """No coupled section: no pass, whatever the two lines' own Z0 give."""
    assert PR.pair_doc(_result(sections=[], apart=[_apart()]))["verdict"] == "not_judged"
    assert PR.pair_doc(_result(sections=[], apart=[_apart(zdiff_ohm=160.0)]))["verdict"] == "fail"


def test_the_note_gives_the_lengths_that_are_only_listed():
    pair = PR.pair_doc(_result(apart=[_apart(listed="over a pad", uncoupled_n_mm=1.5),
                                      _apart(run_mm=0.05, end_mm=0.05, uncoupled_p_mm=0.05,
                                             uncoupled_n_mm=0.0),
                                      _apart(receiver="U5.1", listed="over a pad")]))
    note = pair["verdict_note"]
    assert "2 mm of P and 1.5 mm of N over pads" in note and "0.05 mm of P and 0 mm of N in stretches" in note
    assert "Listed" not in PR.pair_doc(_result(apart=[_apart()]))["verdict_note"]


def test_the_text_csv_and_drawing_show_the_uncoupled_part(tmp_path):
    rows = [_apart(zdiff_ohm=160.0), _apart(start_mm=48.0, end_mm=50.0, zdiff_ohm=None, listed="over a pad")]
    doc = PR.pair_summary([PR.pair_doc(_result(apart=rows))], [], ["CLK"])
    text = "\n".join(PR.pair_text(doc))
    for words in ("section 1 (uncoupled): 0..2 mm to U4.1, 2 mm of P and 2 mm of N: Z0 P 50 Ω, N 52 Ω, "
                  "Zdiff 160",
                  "FAIL       zdiff_ohm section 1 (uncoupled): 160", "48..50 mm", "over a pad, not judged"):
        assert words in text, words
    out = list(csv.reader(open(PR.write_pair_csv(doc, tmp_path / "v.csv"), encoding="utf-8")))
    apart = [dict(zip(out[0], r)) for r in out[1:] if r[1] == "uncoupled"]
    assert [(r["section"], r["value"], r["verdict"]) for r in apart] == [("1", "160.0", "fail"),
                                                                         ("2", "", "")]
    assert "2 mm of P" in apart[0]["reason"] and "over a pad" in apart[1]["reason"]
    assert PR.write_zdiff_png(doc["pairs"][0], tmp_path / "z.png").stat().st_size > 0


def test_a_blocked_pair_is_an_error_and_a_model_not_in_the_library_is_not_judged():
    ok = PR.pair_doc(_result())
    b = {"name": "TX", "code": "si_not_confirmed", "message": "pair TX is not confirmed", "hint": "confirm"}
    doc = PR.pair_summary([ok], [b], ["TX", "CLK"])
    assert doc["verdict"] == "error" and [p["name"] for p in doc["pairs"]] == ["TX", "CLK"]
    assert doc["pairs"][0]["error"]["code"] == "si_not_confirmed"
    held = PR.pair_summary([ok], [{**b, "verdict": "not_judged"}], ["CLK", "TX"])
    assert held["verdict"] == "not_judged" and held["not_judged"][0]["pair"] == "TX"
    assert any("BLOCKED TX" in line for line in PR.pair_text(doc))


# ---------------------------------------------------------------------- text, CSV, PNG

def test_the_text_says_what_was_judged_and_that_it_is_a_trial():
    doc = PR.pair_summary([PR.pair_doc(_result())], [], ["CLK"], warnings=["one warning"])
    text = "\n".join(PR.pair_text(doc))
    for words in ("Pair CLK: PASS", "Zdiff 101.2", "± 2.1", "Zcm 33", "skew", "12 ps", "R9",
                  "technical trial", "uncoupled", "warning: one warning", "Verdict: pass"):
        assert words in text, words


def test_the_text_of_the_agreed_sample_document():
    """A document as written by hand in the interface commit: every optional key may be missing."""
    assert any("Pair CLK" in line for line in PR.pair_text(SAMPLE))


def test_the_verdict_csv_has_a_row_per_section_and_per_verdict(tmp_path):
    doc = PR.pair_summary([PR.pair_doc(_result())], [], ["CLK"])
    rows = list(csv.reader(open(PR.write_pair_csv(doc, tmp_path / "v.csv"), encoding="utf-8")))
    assert rows[0] == PR.PAIR_CSV_HEADER
    kinds = [r[1] for r in rows[1:]]
    assert kinds.count("section") == 1 and kinds.count("verdict") == 2 and kinds.count("receiver") == 1


def _waves():
    t = np.linspace(0.0, 1e-9, 101)
    p = np.clip((t - 2e-10) / 1e-10, 0.0, 1.0)
    return [SiCornerWaves("typ", 1e-11, t, {"U3.1": p, "U3.2": 1.0 - p, "U4.1": p, "U4.2": 1.0 - p})]


def test_the_waveform_csv_holds_p_n_their_difference_and_the_common_mode(tmp_path):
    probes = [("U3.1", "U3.2"), ("U4.1", "U4.2")]
    path = PR.write_pair_wave_csv(_waves(), probes, tmp_path / "w.csv", disclaimer="indicative")
    rows = list(csv.reader(open(path, encoding="utf-8")))
    assert rows[0] == ["# indicative"]
    assert rows[1][:2] == ["corner", "time_s"] and "U4.1-U4.2_diff_v" in rows[1]
    last = dict(zip(rows[1], rows[-1]))
    assert float(last["U4.1-U4.2_diff_v"]) == 1.0 and float(last["U4.1-U4.2_cm_v"]) == 0.5
    assert len(rows) == 2 + 101


def test_the_pngs_are_written(tmp_path):
    a = PR.write_pair_wave_png(_waves(), [("U4.1", "U4.2")], tmp_path / "w.png", title="CLK")
    pair = PR.pair_doc(_result(sections=[_section(), _section(index=1, start_mm=48.0, end_mm=50.0,
                                                              zdiff_ohm=None, zcm_ohm=None)]))
    b = PR.write_zdiff_png(pair, tmp_path / "z.png")
    c = PR.write_zdiff_png(PR.pair_doc(_result(sections=[])), tmp_path / "none.png")
    assert all(x.read_bytes()[:4] == b"\x89PNG" for x in (a, b, c))


def test_no_engine_and_no_qt_import():
    code = ("import sys, coppernicus.pair_results; "
            "print([m for m in sys.modules if m.startswith(('coppernicus.engine', 'PySide6', 'kipi'))])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_the_section_dataclass_is_plain_data():
    json.dumps(dataclasses.asdict(_section()))
