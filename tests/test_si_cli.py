"""SI Task 1.8 / 1.9: results, the service (``coppernicus.service.si``), the CLI ``coppernicus si
propose|extract`` and the SI examples.

Synthetic boards only (engine/synthetic.py), saved as plain ``.kipi.json`` snapshots; the
extraction cache is kept in a temp dir for every test (and every subprocess) by an autouse
fixture. Gates: the CLI's JSON shape and unit-keyed names, the exit codes (0 pass or nothing
judged, 1 a section's Z0 band outside the channel's limits, 3 a section with a limit not judged,
2 an error, a blocked channel included; precedence 2, 1, 3, 0), the same numbers from the service
and the CLI, and the examples' exit codes and byte-identical regeneration. Fix round (owner
rulings): short stretches are listed and left out of the verdict; an accuracy shortfall is never
a fail; Z0 is judged with its estimate band; a blocked channel blocks only itself.
"""

from __future__ import annotations

import ast
import csv
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from shapely.geometry import box

from coppernicus import cli
from coppernicus import signal_integrity as SI
from coppernicus.engine import EngineError
from coppernicus.engine import synthetic as S
from coppernicus.engine.si.extract import ExtractorSettings
from coppernicus.project import Project, ProjectError
from coppernicus.results import SiChannelResult, SiLeg, SiSegment
from coppernicus.service import ServiceError
from coppernicus.service import si as service

ROOT = Path(__file__).resolve().parents[1]
REL = 1e-9          # on result dataclasses
DOC = 1e-6          # on documents (the service rounds numbers to 7 significant digits)


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    """Every default extraction cache (and a subprocess's, through the environment) in a temp dir:
    never the user's cache dir."""
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))


# ---------------------------------------------------------------------- helpers

def _channel(name="CLK", *, refs=None, series=None, driver="U1.1", receivers=("U2.1",), nets=None,
             confirm_ends=True, z0=None):
    ch = {"name": name,
          "reference_nets": [{"net": "GND", "confirmed": True}] if refs is None else refs,
          "driver": {"pin": driver, **({"confirmed": True} if confirm_ends else {})},
          "receivers": [{"pin": r, **({"confirmed": True} if confirm_ends else {})} for r in receivers]}
    if series is not None:
        ch["series_parts"] = series
    if nets is not None:
        ch["nets"] = list(nets)
    if z0 is not None:
        ch["limits"] = {k: v for k, v in zip(("z0_min_ohm", "z0_max_ohm"), z0) if v is not None}
    return ch


R1_33 = {"R1": {"resistance_ohm": 33.0, "from_value": "33R", "confirmed": True}}
Z0_OK = (45.0, 55.0)        # 50 ohm +-10 %: the synthetic 0.35 mm microstrips are about 49.7 ohm


def _project(tmp_path, board_fn, channels, *, target_pct=None, name="p", copper=None, window_mm=None):
    """A board (``board_fn()``) saved as ``board.kipi.json`` and a project file with ``channels``."""
    board = tmp_path / "board.kipi.json"
    if not board.exists():
        S.save_snapshot(board_fn(), board)
    si = {"channels": channels}
    options = {}
    if target_pct is not None:
        options["extraction_error_pct"] = target_pct
    if window_mm is not None:
        options["window_mm"] = window_mm
    if options:
        si["options"] = options
    if copper is not None:
        si["materials"] = {"copper": copper}
    path = tmp_path / f"{name}.coppernicus.yml"
    Project.from_dict({"board": board.name, "si": si}, path).save(path)
    return path


def _extract(path, **kw):
    kw.setdefault("workers", 1)
    kw.setdefault("out_dir", Path(path).parent / "out")
    return service.si_extract(path, **kw)


def _cli(argv, capsys):
    code = cli.main(argv)
    out = capsys.readouterr().out
    return code, out


# Keys whose numbers carry no unit (counts, indices, ratios, flags) and keys whose value is
# not a number: everything else holding a number must name its unit. "_count": a number of things (the
# count is its unit; a mapping under such a key holds counts, e.g. the IBIS model's elements per corner).
UNIT_SUFFIXES = ("_mm", "_mm2", "_ohm", "_s", "_s_per_m", "_f", "_f_per_m", "_h", "_h_per_m", "_hz",
                 "_pct", "_v", "_mb", "_bytes", "_ohm_m", "_per_k", "_mm_per_mm", "_pct_of_swing", "_count")
UNITLESS = {"index", "depth", "leg", "next_kb", "eps_eff", "eps_r", "eps_r_fringe", "workers",
            "solves", "probes", "memory_hits", "disk_hits", "misses", "writes", "write_errors",
            "distinct_cuts", "legs", "sections", "cuts", "cached_cuts", "cuts_to_solve", "segments",
            "channels", "routes", "covered_fraction", "end_node", "node", "kb_limit", "max_window_factor",
            "max_subdivision_depth", "variation_share", "window_capped_sections"}
# Task 3.6: a material range's assumed εr or loss tangent and its range's ends (ratios, no unit)
UNITLESS |= {"epsilon_r", "epsilon_r_low", "epsilon_r_high", "loss_tangent", "loss_tangent_low",
             "loss_tangent_high"}
# Task sectmerge: the section-merging counts (per channel and in the stats)
UNITLESS |= {"d_rel_situations", "d_rel_solves", "pieces_before_pruning", "pieces_uniform_within_d_rel",
             "pieces_joined", "pieces_after_pruning", "coarse_solves", "merge_groups", "pieces_merged",
             "pieces_after_merging"}
# Task sectmerge: the far hold's counts (per channel and in the stats)
UNITLESS |= {"sections_held_far", "pieces_held_far"}
# FX-E: the relevance distance in multiples of h (review M4), the d_rel and 2h failures (review M12)
UNITLESS |= {"d_rel_over_h", "d_rel_failures", "coarse_failures"}


def _unit_problems(doc, path="$"):
    """Keys holding a number with no unit in their name (recursive)."""
    bad = []
    if isinstance(doc, dict):
        for k, v in doc.items():
            key = str(k).split("@", 1)[0]
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                parent = path.rsplit(".", 1)[-1]
                if not (key.endswith(UNIT_SUFFIXES) or key in UNITLESS or parent in ("kb", "counts")):
                    bad.append(f"{path}.{k}")
            bad += _unit_problems(v, f"{path}.{k}")
    elif isinstance(doc, list):
        for i, v in enumerate(doc):
            bad += _unit_problems(v, f"{path}[{i}]")
    return bad


# ---------------------------------------------------------------------- accuracy and verdicts

ACCURACY = [  # (within, blocking, reliable, estimate, short, electrically short) -> class
    (True, [], True, 0.2, False, False, SI.WITHIN),           # within: the extractor's own flag
    (True, [], True, 0.2, True, False, SI.WITHIN),            # a short stretch within the target counts
    (False, ["no reference"], False, None, False, False, SI.NO_ESTIMATE),
    (False, [], False, 3.0, False, False, SI.NO_ESTIMATE),    # unreliable: never a bare number
    (False, [], True, 0.8, False, False, SI.ABOVE),
    (False, [], True, 6.0, True, False, SI.SHORT),
    (False, [], False, 6.0, True, False, SI.SHORT),           # short whatever its estimate
    # FA-1 (Step C fix wave): something blocking is never hidden as short (was SHORT before the wave)
    (False, ["coupling beyond the window"], True, 0.2, True, False, SI.NO_ESTIMATE),
    (False, ["variation along it not measured: refused"], False, None, True, False, SI.NO_ESTIMATE),
    (False, [], True, 0.2, False, True, SI.ELECTRICALLY_SHORT),   # its own class, never within
    (False, [], True, 6.0, True, True, SI.ELECTRICALLY_SHORT),
]


@pytest.mark.parametrize("within,blocking,reliable,estimate,short,eshort,expected", ACCURACY)
def test_segment_accuracy_truth_table(within, blocking, reliable, estimate, short, eshort, expected):
    cls, reason = SI.segment_accuracy(within_target=within, blocking=blocking, estimate_reliable=reliable,
                                      estimate_pct=estimate, target_pct=0.5, short=short,
                                      electrically_short=eshort)
    assert cls == expected
    assert (reason == "") == (cls == SI.WITHIN)


VERDICT = [  # (short, blocking, reliable, estimate %, Z ohm, min, max) -> (verdict, limit key)
    (False, [], True, 1.0, 50.0, 45.0, 55.0, SI.PASS, None),
    (False, [], True, 1.0, 40.0, 45.0, 55.0, SI.FAIL, "z0_min_ohm"),
    (False, [], True, 1.0, 60.0, 45.0, 55.0, SI.FAIL, "z0_max_ohm"),
    (False, [], True, 1.0, 45.2, 45.0, 55.0, SI.NOT_JUDGED, "z0_min_ohm"),    # 44.75..45.65 straddles
    (False, [], True, 1.0, 54.8, 45.0, 55.0, SI.NOT_JUDGED, "z0_max_ohm"),
    (False, [], True, 5.0, 50.0, 49.0, 51.0, SI.NOT_JUDGED, "z0_min_ohm"),    # both: the min named
    (False, [], False, 1.0, 50.0, 45.0, 55.0, SI.NOT_JUDGED, None),           # unreliable: not a bound
    (False, ["no reference"], False, None, None, 45.0, 55.0, SI.NOT_JUDGED, None),
    (False, [], True, 0.2, 50.0, None, None, SI.NOT_JUDGED, None),            # no limit: nothing judged
    (False, [], True, 1.0, 50.0, 45.0, None, SI.PASS, None),                  # one-sided
    (False, [], True, 1.0, 44.0, 45.0, None, SI.FAIL, "z0_min_ohm"),
    (False, [], True, 1.0, 56.0, None, 55.0, SI.FAIL, "z0_max_ohm"),
    (True, [], True, 11.0, 70.0, 45.0, 55.0, SI.SHORT, None),                # listed, never judged
    (True, [], False, 6.0, 70.0, 45.0, 55.0, SI.SHORT, None),                # unreliable alone: still short
    # FA-1 (Step C fix wave): something blocking is never hidden as short (was SHORT before the wave)
    (True, ["no reference"], False, None, None, 45.0, 55.0, SI.NOT_JUDGED, None),
    (True, ["variation along it not measured: refused"], False, None, 50.0, 45.0, 55.0, SI.NOT_JUDGED, None),
    (True, ["variation along it not measured: refused"], False, None, 50.0, None, None, SI.NOT_JUDGED, None),
]


@pytest.mark.parametrize("short,blocking,reliable,estimate,z,lo,hi,expected,limit", VERDICT)
def test_segment_verdict_truth_table(short, blocking, reliable, estimate, z, lo, hi, expected, limit):
    verdict, reason, key = SI.segment_verdict(short=short, blocking=blocking, estimate_reliable=reliable,
                                              estimate_pct=estimate, z_ohm=z, z0_min_ohm=lo, z0_max_ohm=hi)
    assert (verdict, key) == (expected, limit)
    assert reason                                                  # always said in words


@pytest.mark.parametrize("z", [70.0, 30.0, 50.0])
def test_an_electrically_short_piece_is_listed_and_never_judged(z):
    verdict, reason, key = SI.segment_verdict(short=False, electrically_short=True, blocking=[],
                                              estimate_reliable=True, estimate_pct=0.2, z_ohm=z,
                                              z0_min_ohm=45.0, z0_max_ohm=55.0)
    assert (verdict, key) == (SI.ELECTRICALLY_SHORT, None) and "electrically short" in reason


def test_the_band_is_z0_times_one_plus_or_minus_the_estimate():
    assert SI.z0_band(50.0, 2.0) == pytest.approx((49.0, 51.0), rel=REL, abs=0.0)


def test_the_short_stretch_threshold_is_a_named_constant_electrically_short_for_100_ps_edges():
    assert SI.SHORT_STRETCH_MM == 0.1
    delay_s = SI.SHORT_STRETCH_MM * 1e-3 * math.sqrt(3.0) / 299792458.0      # eps_eff about 3
    assert 0.5e-12 < delay_s < 0.7e-12                                         # about 0.6 ps
    assert 100e-12 / delay_s > 100                                             # far under a 100 ps edge


def _seg(i, a, b, *, est=0.2, rel=True, within=True, z=50.0, blocking=(), short=False, bound=None):
    return SiSegment(index=i, start_mm=a, end_mm=b, layer="F.Cu", width_mm=0.35, uniform=True,
                     depth=0, z_ohm=z, delay_s_per_m=6e-9, eps_eff=3.3, c_f_per_m=1e-10,
                     l_h_per_m=3e-7, estimate_pct=est, estimate_reliable=rel, error_text="x",
                     variation_pct=None, within_target=within, at_subdivision_limit=False,
                     window_mm=6.0, default_window_mm=6.0, blocking=list(blocking), electrically_short=short,
                     reflection_bound_pct_of_swing=bound)


def _chan(segments, z0=(None, None)):
    leg = SiLeg(index=0, net="N", start="U1.1", end="U2.1", track_length_mm=40.0, barrel_length_mm=0.0,
                unique=True, segments=segments)
    return SiChannelResult(name="C", nets=["N"], driver="U1.1", receivers=["U2.1"], legs=[leg],
                           target_pct=0.5, short_stretch_mm=0.1, z0_min_ohm=z0[0], z0_max_ohm=z0[1])


def test_channel_accuracy_is_length_weighted_and_lists_the_short_stretches():
    ch = _chan([_seg(0, 0.0, 10.0), _seg(1, 10.0, 10.05, est=6.0, within=False),
                _seg(2, 10.05, 10.55, est=1.0, within=False, short=True, bound=0.3),   # the extractor's flag
                _seg(3, 10.55, 20.0, est=None, rel=False, within=False, z=None, blocking=["no reference"]),
                _seg(4, 20.0, 30.0, est=0.8, within=False), _seg(5, 30.0, 40.0)])
    acc = SI.channel_accuracy(ch)
    assert acc["line_length_mm"] == pytest.approx(40.0, rel=REL, abs=0.0)
    assert acc["within_target_length_mm"] == pytest.approx(20.0, rel=REL, abs=0.0)
    assert acc["electrically_short_length_mm"] == pytest.approx(0.5, rel=1e-6, abs=0.0)
    assert acc["not_within_target_length_mm"] == pytest.approx(19.5, rel=1e-6, abs=0.0)
    assert acc["short_length_mm"] == pytest.approx(0.05, rel=1e-6, abs=0.0)           # the rest, split
    assert acc["no_estimate_length_mm"] == pytest.approx(9.45, rel=1e-6, abs=0.0)
    assert acc["above_target_length_mm"] == pytest.approx(10.0, rel=REL, abs=0.0)
    assert acc["within_target_pct"] == pytest.approx(50.0, rel=REL, abs=0.0)
    assert [(s["kind"], s["length_mm"]) for s in acc["short_stretches"]] == [
        ("short", pytest.approx(0.05, rel=1e-6, abs=0.0)),
        ("electrically_short", pytest.approx(0.5, rel=1e-6, abs=0.0))]
    assert [s["estimate_pct"] for s in acc["short_stretches"]] == [6.0, 1.0]
    assert acc["short_stretches"][1]["reflection_bound_pct_of_swing"] == 0.3
    assert acc["extraction_err_pct"] == 0.8                        # the judged segments' largest
    assert "verdict" not in acc                                    # accuracy is never a verdict


def test_the_channel_summary_takes_the_extractors_accuracy_of_each_leg():
    ch = _chan([_seg(0, 0.0, 40.0)])
    ch.legs[0].accuracy = {"length_mm": 40.0, "within_target_mm": 30.0, "electrically_short_mm": 4.0,
                           "not_within_target_mm": 6.0}
    acc = SI.channel_accuracy(ch)
    assert (acc["within_target_length_mm"], acc["electrically_short_length_mm"],
            acc["not_within_target_length_mm"]) == (30.0, 4.0, 6.0)
    assert acc["within_target_pct"] == pytest.approx(75.0, rel=REL, abs=0.0)


CASES = [
    ([_seg(0, 0, 40)], Z0_OK, "pass", 0),
    ([_seg(0, 0, 40)], (None, None), "not_judged", 0),                         # no limit: nothing judged
    ([_seg(0, 0, 40, z=40.0)], Z0_OK, "fail", 1),
    ([_seg(0, 0, 20), _seg(1, 20, 40, est=None, rel=False, within=False, z=None, blocking=["no reference"])],
     Z0_OK, "not_judged", 3),
    ([_seg(0, 0, 39.95), _seg(1, 39.95, 40, est=None, rel=False, within=False)], Z0_OK, "pass", 0),
    ([_seg(0, 0, 40, est=0.8, within=False)], Z0_OK, "pass", 0),             # accuracy short: not a fail
    ([_seg(0, 0, 10, z=40.0), _seg(1, 10, 40, est=None, rel=False, within=False)], Z0_OK, "fail", 1),
    ([_seg(0, 0, 0.05)], Z0_OK, "not_judged", 3),                             # limits, nothing to judge
]


@pytest.mark.parametrize("segments,z0,verdict,code", CASES)
def test_the_verdict_maps_to_the_cli_exit_code(segments, z0, verdict, code, si_row):
    si_row("1.8-exit-codes", case="si extract: verdict to exit code")
    verdict_, note, failed, not_judged = SI.extraction_verdict([_chan(segments, z0)])
    assert verdict_ == verdict
    assert cli._exit_for_si({"verdict": verdict_, "not_judged": not_judged, "failed": failed}) == code
    assert note
    if z0 == (None, None):
        assert not_judged == [] and "nothing is judged" in note


def test_a_blocked_channel_makes_the_run_an_error_whatever_the_others_say():
    blocked = [{"name": "B", "code": "si_not_confirmed", "message": "B: m", "hint": "h"}]
    verdict, note, failed, _ = SI.extraction_verdict([_chan([_seg(0, 0, 40, z=40.0)], Z0_OK)], blocked)
    assert verdict == "error" and failed                           # the fail is still listed
    assert cli._exit_for_si({"verdict": verdict, "failed": failed, "not_judged": []}) == 2


def test_the_service_reads_the_extractors_electrically_short_flag_and_its_bound():
    base = dict(index=0, start_mm=0.0, end_mm=1.0, layer="F.Cu", width_mm=0.35, uniform=True, depth=0,
                estimate_pct=0.2, estimate_reliable=True, error_text="", variation_pct=None,
                within_target=True, window_mm=6.0, default_window_mm=6.0, window_reasons=(),
                next_neighbour=None, next_kb=None, beyond_probed=True, blocking=(), extraction=None)
    settings = ExtractorSettings()
    plain = service._segment(SimpleNamespace(**base, electrically_short=False,
                                             reflection_bound_pct_of_swing=None), settings)
    assert plain.electrically_short is False and plain.reflection_bound_pct_of_swing is None
    flagged = service._segment(SimpleNamespace(**dict(base, within_target=False), electrically_short=True,
                                               reflection_bound_pct_of_swing=0.25), settings)
    assert flagged.electrically_short is True and flagged.reflection_bound_pct_of_swing == 0.25
    assert SI.classify(flagged, _chan([flagged]))[0] == SI.ELECTRICALLY_SHORT


def test_si_extract_passes_no_edge_in_m1_and_carries_one_for_m2(tmp_path, monkeypatch):
    """M1: no t_r_s reaches the extractor (no edge is known yet); the plumbing is there for M2, and
    with an edge the extractor's electrically short pieces come out as their own class, listed and
    left out of the verdict, the summary being the extractor's accuracy() of each leg."""
    seen = []
    real = service.extract_channel

    def spy(*a, **kw):
        seen.append((kw.get("t_r_s"), kw.get("waveform_error_pct_of_swing")))
        return real(*a, **kw)
    monkeypatch.setattr(service, "extract_channel", spy)
    path = _project(tmp_path, S.layer_change_board, [_channel(name="V", z0=Z0_OK)])
    doc = _extract(path)
    assert seen and all(t is None and w == 1.0 for t, w in seen)
    assert doc["settings"]["t_r_s"] is None and doc["settings"]["waveform_error_pct_of_swing"] == 1.0
    assert doc["channels"][0]["accuracy"]["electrically_short_length_mm"] == 0.0
    doc = _extract(path, t_r_s=1e-9, out_dir=tmp_path / "m2")
    assert seen[-1][0] == 1e-9
    (ch,) = doc["channels"]
    acc = ch["accuracy"]
    flagged = [s for leg in ch["legs"] for s in leg["segments"] if s["electrically_short"]]
    assert flagged and all(s["accuracy"] == "electrically_short" and s["verdict"] == "electrically_short"
                           and s["reflection_bound_pct_of_swing"] is not None for s in flagged)
    assert {s["kind"] for s in acc["short_stretches"]} >= {"electrically_short"}
    for key, leg_key in (("within_target_length_mm", "within_target_mm"),
                         ("electrically_short_length_mm", "electrically_short_mm"),
                         ("not_within_target_length_mm", "not_within_target_mm")):
        assert acc[key] == pytest.approx(sum(leg["accuracy"][leg_key] for leg in ch["legs"]), rel=DOC,
                                         abs=0.0)
    assert acc["electrically_short_length_mm"] == pytest.approx(sum(s["length_mm"] for s in flagged),
                                                                rel=DOC, abs=0.0)
    assert doc["verdict"] == "pass" and doc["failed"] == []


def test_z0_limits_round_trip_and_are_checked(tmp_path):
    path = _project(tmp_path, S.microstrip_board, [_channel(z0=Z0_OK)])
    lim = Project.load(path).si.channel("CLK").limits
    assert (lim.z0_min_ohm, lim.z0_max_ohm) == Z0_OK
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert saved["si"]["channels"][0]["limits"] == {"z0_min_ohm": 45.0, "z0_max_ohm": 55.0}
    for bad, word in (({"z0_min_ohm": 0}, "z0_min_ohm"),
                      ({"z0_min_ohm": 55.0, "z0_max_ohm": 45.0}, "z0_max_ohm"),
                      ({"z0_min_ohm": 50.0, "z0_max_ohm": 50.0}, "z0_max_ohm"), ({"z0_ohm": 50.0}, "z0_ohm")):
        with pytest.raises(ProjectError) as e:
            Project.from_dict({"board": "board.kipi.json",
                               "si": {"channels": [{**_channel(), "limits": bad}]}}, path)
        assert word in str(e.value)


# ---------------------------------------------------------------------- si propose

def test_propose_lists_the_candidates_and_a_project_entry_with_nothing_confirmed(tmp_path):
    board = tmp_path / "board.kipi.json"
    S.save_snapshot(S.series_r_board(), board)
    doc = service.si_propose_channel(board, driver="U1.1")
    assert doc["kind"] == "si_proposal"
    assert doc["nets"] == ["SIG_A", "SIG_B"]
    assert doc["driver"]["pin"] == "U1.1" and [r["pin"] for r in doc["receivers"]] == ["U2.1"]
    (r1,) = doc["series_parts"]
    assert (r1["ref"], r1["resistance_ohm"], r1["from_value"], r1["confirmed"]) == ("R1", 33.0, "33R", False)
    refs = {r["layer"]: [n["net"] for n in r["nets"]] for r in doc["references"]}
    assert refs["In1.Cu"] == ["GND"] and all(not n["confirmed"] for r in doc["references"] for n in r["nets"])
    entry = doc["project_entry"]
    assert "confirmed" not in json.dumps(entry)                    # the user confirms, never the proposal
    assert entry["series_parts"]["R1"] == {"resistance_ohm": 33.0, "from_value": "33R"}
    assert entry["reference_nets"] == {"In1.Cu": [{"net": "GND"}]}
    project = Project.from_dict({"board": "b.kipi.json", "si": {"channels": [entry]}}, tmp_path / "x.yml")
    assert project.si.channels[0].unconfirmed()                   # loads, and lists what to confirm
    assert not _unit_problems(doc)


def test_propose_cli_prints_the_service_document_and_exits_0(tmp_path, capsys):
    board = tmp_path / "board.kipi.json"
    S.save_snapshot(S.t_branch_board(), board)
    code, out = _cli(["si", "propose", str(board), "--net", "SIG", "--json"], capsys)
    assert code == 0
    doc = json.loads(out)
    assert doc == service.si_propose_channel(board, net="SIG")
    assert doc["ambiguous"] and doc["driver"] is None             # three pins could drive it
    code, out = _cli(["si", "propose", str(board), "--driver", "U1.1"], capsys)
    assert code == 0 and "U3.1" in out and "si:" in out and "channels:" in out


@pytest.mark.parametrize("argv,code", [
    (["--net", "NOPE"], "net_not_found"),
    (["--driver", "U9.1"], "invalid_input"),
    ([], "invalid_input"),
    (["--net", "SIG", "--driver", "U1.1"], "invalid_input"),
])
def test_propose_errors_exit_2_with_code_and_hint(tmp_path, capsys, argv, code, si_row):
    si_row("1.8-exit-codes", case="si propose errors exit 2")
    board = tmp_path / "board.kipi.json"
    S.save_snapshot(S.microstrip_board(), board)
    rc, out = _cli(["si", "propose", str(board), *argv, "--json"], capsys)
    assert rc == 2
    err = json.loads(out)["error"]
    assert err["code"] == code and err["message"] and err["hint"]


def test_propose_of_a_missing_board_is_file_not_found(tmp_path):
    with pytest.raises(ServiceError) as e:
        service.si_propose_channel(tmp_path / "none.kipi.json", net="SIG")
    assert e.value.code == "file_not_found"


# ---------------------------------------------------------------------- si extract: verdicts

def _run(tmp_path, capsys, path, out):
    code, text = _cli(["si", "extract", str(path), "--workers", "1", "--out", str(tmp_path / out), "--json"],
                      capsys)
    return code, json.loads(text)


def test_extract_judges_each_section_z0_with_its_estimate_band(tmp_path, capsys):
    def run(name, z0):
        return _run(tmp_path, capsys, _project(tmp_path, S.series_r_board, [_channel(series=R1_33, z0=z0)],
                                               name=name), name)
    code, doc = run("ok", Z0_OK)
    assert code == 0 and doc["verdict"] == "pass" and doc["failed"] == [] and doc["not_judged"] == []
    segs = [s for leg in doc["channels"][0]["legs"] for s in leg["segments"]]
    assert segs and all(s["verdict"] == "pass" for s in segs)
    for s in segs:
        assert s["z_low_ohm"] == pytest.approx(s["z_ohm"] * (1 - s["estimate_pct"] / 100), rel=DOC, abs=0.0)
        assert s["z_high_ohm"] == pytest.approx(s["z_ohm"] * (1 + s["estimate_pct"] / 100), rel=DOC, abs=0.0)
    assert doc["channels"][0]["z0_limits"] == {"z0_min_ohm": 45.0, "z0_max_ohm": 55.0}
    code, doc = run("low", (52.0, 58.0))                            # the line is below a 52 ohm minimum
    assert code == 1 and doc["verdict"] == "fail"
    assert {f["limit"] for f in doc["failed"]} == {"z0_min_ohm"}
    assert all(f["z_high_ohm"] < f["limit_ohm"] == 52.0 for f in doc["failed"])
    code, doc = run("edge", (segs[0]["z_ohm"], 58.0))               # the minimum inside the band
    assert code == 3 and doc["verdict"] == "not_judged" and doc["failed"] == []
    assert doc["not_judged"] and all("straddles" in n["reason"] for n in doc["not_judged"])


def test_an_accuracy_shortfall_is_never_a_fail(tmp_path):
    doc = _extract(_project(tmp_path, S.series_r_board, [_channel(series=R1_33, z0=Z0_OK)], target_pct=0.08))
    acc = doc["accuracy"]
    assert acc["within_target_pct"] == 0.0 and acc["above_target_length_mm"] > 0
    assert doc["verdict"] == "pass" and doc["failed"] == [] and cli._exit_for_si(doc) == 0


@pytest.mark.parametrize("z0,code", [(Z0_OK, 3), (None, 0)])
def test_a_line_over_a_gap_in_its_plane_is_not_judged_only_against_a_limit(tmp_path, capsys, z0, code):
    rc, doc = _run(tmp_path, capsys, _project(tmp_path, S.no_reference_board, [_channel(name="DATA", z0=z0)]),
                   "o")
    assert rc == code and doc["verdict"] == "not_judged"
    (ch,) = doc["channels"]
    assert ch["accuracy"]["no_estimate_length_mm"] == pytest.approx(10.0, rel=DOC, abs=0.0)
    gap = [s for s in ch["legs"][0]["segments"] if s["z_ohm"] is None]
    assert len(gap) == 1 and gap[0]["start_mm"] == pytest.approx(15.0, rel=REL, abs=0.0)
    assert gap[0]["accuracy"] == "no_estimate"
    assert "no reference" in gap[0]["accuracy_reason"] and "no reference" in gap[0]["verdict_reason"]
    assert any("no reference" in w and "15" in w for w in doc["warnings"])
    if z0 is None:
        assert doc["not_judged"] == [] and "nothing is judged" in doc["verdict_note"]
    else:
        assert [n["start_mm"] for n in doc["not_judged"]] == [pytest.approx(15.0, rel=REL, abs=0.0)]
    kinds = [d["kind"] for d in ch["legs"][0]["discontinuities"]]
    assert "plane_split" in kinds
    assert not _unit_problems(doc), _unit_problems(doc)                # returns of the split


def test_short_stretches_are_listed_with_length_and_estimate_and_left_out_of_the_verdict(tmp_path):
    doc = _extract(_project(tmp_path, S.stripline_board, [_channel(name="S", z0=(20.0, 100.0))]))
    (ch,) = doc["channels"]
    acc = ch["accuracy"]
    assert acc["short_stretches"], "the antipad stretches"
    for s in acc["short_stretches"]:
        assert s["length_mm"] < SI.SHORT_STRETCH_MM and "estimate_pct" in s and "estimate_reliable" in s
    assert max(s["estimate_pct"] for s in acc["short_stretches"]) > 0.5     # above the target: no matter
    total = (acc["within_target_length_mm"] + acc["electrically_short_length_mm"] + acc["short_length_mm"]
             + acc["above_target_length_mm"] + acc["no_estimate_length_mm"])
    assert total == pytest.approx(acc["line_length_mm"], rel=DOC, abs=0.0)
    assert acc["short_length_mm"] + acc["above_target_length_mm"] + acc["no_estimate_length_mm"] == \
        pytest.approx(acc["not_within_target_length_mm"], rel=DOC, abs=0.0)
    segs = [s for leg in ch["legs"] for s in leg["segments"]]
    within = sum(s["length_mm"] for s in segs if s["accuracy"] == "within")
    assert within == pytest.approx(acc["within_target_length_mm"], rel=DOC,
                                   abs=0.0)   # = accuracy() of the legs
    assert {s["verdict"] for s in segs if s["length_mm"] < SI.SHORT_STRETCH_MM} == {"short"}
    assert all(s["kind"] == "short" for s in acc["short_stretches"])
    assert {s["verdict"] for s in segs if s["length_mm"] >= SI.SHORT_STRETCH_MM} == {"pass"}
    assert ch["accuracy"]["short_stretch_mm"] == SI.SHORT_STRETCH_MM
    assert doc["verdict"] == "pass" and cli._exit_for_si(doc) == 0
    assert not _unit_problems(doc), _unit_problems(doc)                # via, via_stub, reference_change


def test_a_through_via_channel_passes_with_its_short_stretches_listed(tmp_path):
    """Owner ruling (fix round): F.Cu -> through via -> B.Cu. The stretches by the via are under
    0.1 mm, one of them without a reliable estimate: listed with length and estimate, left out of
    the Z0 verdict, so the channel passes its limits (exit 0) instead of "not judged" for them."""
    doc = _extract(_project(tmp_path, S.layer_change_board, [_channel(name="V", z0=Z0_OK)]))
    assert doc["verdict"] == "pass" and doc["failed"] == [] and doc["not_judged"] == []
    assert cli._exit_for_si(doc) == 0
    acc = doc["channels"][0]["accuracy"]
    assert len(acc["short_stretches"]) >= 5
    assert any(not s["estimate_reliable"] for s in acc["short_stretches"])
    assert acc["within_target_pct"] > 98.0


# ---------------------------------------------------------------------- blocking (ruling 3)

def test_an_unconfirmed_reference_blocks_with_a_code_and_a_hint_before_anything_runs(tmp_path, capsys):
    path = _project(tmp_path, S.microstrip_board, [_channel(refs=[{"net": "GND"}])])
    with pytest.raises(ServiceError) as e:
        _extract(path)
    assert e.value.code == "si_not_confirmed"
    assert "GND" in e.value.message and "In1.Cu" in e.value.message and "CLK" in e.value.message
    assert "confirmed: true" in e.value.hint and "si propose" in e.value.hint
    code, out = _cli(["si", "extract", str(path), "--workers", "1", "--out", str(tmp_path / "o"), "--json"],
                     capsys)
    assert code == 2 and json.loads(out)["error"]["code"] == "si_not_confirmed"
    assert not (tmp_path / "o").exists() or not list((tmp_path / "o").iterdir())


def test_no_confirmed_reference_at_all_blocks(tmp_path):
    with pytest.raises(ServiceError) as e:
        _extract(_project(tmp_path, S.microstrip_board, [_channel(refs=[])]))
    assert e.value.code == "si_not_confirmed" and "reference" in e.value.message


@pytest.mark.parametrize("series,word", [
    ({"R1": {"resistance_ohm": 33.0, "from_value": "33R"}}, "R1"),          # not confirmed
    (None, "R1"),                                                           # on the walk, not entered
])
def test_an_unconfirmed_series_value_blocks(tmp_path, series, word):
    with pytest.raises(ServiceError) as e:
        _extract(_project(tmp_path, S.series_r_board, [_channel(series=series)]))
    assert e.value.code == "si_not_confirmed" and word in e.value.message
    assert "series_parts" in e.value.hint


def test_a_series_part_that_joins_no_two_channel_nets_is_invalid(tmp_path):
    series = {**R1_33, "R9": {"resistance_ohm": 1.0, "confirmed": True}}
    with pytest.raises(ServiceError) as e:
        _extract(_project(tmp_path, S.series_r_board, [_channel(series=series)]))
    assert e.value.code == "si_channel_invalid" and "R9" in e.value.message


def test_an_unconfirmed_reference_on_a_layer_the_channel_uses_blocks_naming_the_layer(tmp_path):
    refs = {"In1.Cu": [{"net": "GND"}], "B.Cu": [{"net": "GND", "confirmed": True}]}
    with pytest.raises(ServiceError) as e:
        _extract(_project(tmp_path, S.microstrip_board, [_channel(refs=refs)]))
    assert e.value.code == "si_not_confirmed" and "GND on In1.Cu" in e.value.message


def test_a_reference_net_used_on_a_layer_with_no_entry_for_it_blocks_naming_the_layer(tmp_path):
    """Per-layer form: GND confirmed on B.Cu only, while the channel runs over the GND plane on
    In1.Cu. The engine would take GND as reference copper there too, where it was never confirmed:
    that blocks the channel, naming In1.Cu (deleting an unconfirmed entry is no way around it)."""
    refs = {"B.Cu": [{"net": "GND", "confirmed": True}]}
    with pytest.raises(ServiceError) as e:
        _extract(_project(tmp_path, S.microstrip_board, [_channel(refs=refs)]))
    assert e.value.code == "si_not_confirmed" and "GND on In1.Cu" in e.value.message
    assert "not entered" in e.value.message


def test_the_text_report_lists_a_blocked_channel_apart_from_the_workers(tmp_path, capsys):
    channels = [_channel(name="A", refs=[{"net": "GND"}]), _channel(name="B")]
    path = _project(tmp_path, S.microstrip_board, channels)
    code, out = _cli(["si", "extract", str(path), "--workers", "1", "--out", str(tmp_path / "o")], capsys)
    used = next(line for line in out.splitlines() if line.startswith("Workers:"))
    assert code == 2 and "used: B 1" in used and "A" not in used.split("used:")[1]


def test_an_unconfirmed_reference_on_a_layer_the_channel_does_not_use_is_a_warning(tmp_path):
    refs = {"In1.Cu": [{"net": "GND", "confirmed": True}], "F.Cu": [{"net": "GND"}]}
    doc = _extract(_project(tmp_path, S.microstrip_board, [_channel(refs=refs)]))
    (ch,) = doc["channels"]
    assert any("GND on F.Cu" in w and "not used" in w for w in ch["warnings"])
    assert ch["reference_nets"] == {"In1.Cu": ["GND"], "F.Cu": []}
    # M1 fix wave (review S I1): an unconfirmed net must be on the board too, so +3V3 is on this one,
    # its plane 50 mm away (outside the window): "no copper of it within the window" is measured
    flat = [{"net": "GND", "confirmed": True}, {"net": "+3V3"}]
    (tmp_path / "flat").mkdir()
    board = lambda: _planes_board("GND", "GND", far="+3V3")                       # noqa: E731
    doc = _extract(_project(tmp_path / "flat", board, [_channel(refs=flat)], name="flat"))
    warnings = doc["channels"][0]["warnings"]
    assert any("+3V3" in w and "not used" in w and "no copper of it" in w for w in warnings)


def test_a_blocked_channel_blocks_only_itself_and_the_others_run(tmp_path, capsys):
    channels = [_channel(name="A", refs=[{"net": "GND"}]), _channel(name="B", z0=Z0_OK)]
    path = _project(tmp_path, S.microstrip_board, channels)
    doc = _extract(path)
    assert doc["verdict"] == "error"
    a, b = doc["channels"]
    assert a["name"] == "A" and a["verdict"] == "error" and a["error"]["code"] == "si_not_confirmed"
    assert "GND on In1.Cu" in a["error"]["message"] and "confirmed: true" in a["error"]["hint"]
    assert b["name"] == "B" and b["verdict"] == "pass" and Path(b["csv_file"]).exists()
    assert not _unit_problems(doc), _unit_problems(doc)
    code, cli_doc = _run(tmp_path, capsys, path, "cli")
    assert code == 2 and "error" not in cli_doc
    assert cli_doc["channels"][0]["error"]["code"] == "si_not_confirmed"
    assert Path(cli_doc["summary_file"]).exists()
    code, out = _cli(["si", "extract", str(path), "--workers", "1", "--out", str(tmp_path / "txt")], capsys)
    assert code == 2 and "BLOCKED A (si_not_confirmed)" in out and "Verdict: error" in out


def test_a_blocked_channel_outranks_a_fail_in_the_exit_code(tmp_path, capsys):
    channels = [_channel(name="A", refs=[{"net": "GND"}]), _channel(name="B", z0=(52.0, 58.0))]
    code, doc = _run(tmp_path, capsys, _project(tmp_path, S.microstrip_board, channels), "o")
    assert code == 2 and doc["verdict"] == "error" and doc["failed"]


def test_when_every_channel_is_blocked_nothing_runs_and_one_error_names_them_all(tmp_path):
    channels = [_channel(name="A", refs=[{"net": "GND"}]), _channel(name="B", receivers=("U9.1",))]
    path = _project(tmp_path, S.microstrip_board, channels)
    for call in (_extract, service.si_extract_estimate):
        with pytest.raises(ServiceError) as e:
            call(path)
        assert e.value.code == "si_channel_invalid"                    # invalid first, then not confirmed
        assert "A:" in e.value.message and "B:" in e.value.message and "U9.1" in e.value.message
        assert "confirmed: true" in e.value.hint
    assert not (tmp_path / "out").exists()


def test_the_estimate_lists_a_blocked_channel_and_counts_the_others(tmp_path):
    channels = [_channel(name="A", refs=[{"net": "GND"}]), _channel(name="B")]
    est = service.si_extract_estimate(_project(tmp_path, S.microstrip_board, channels))
    a, b = est["channels"]
    assert a["channel"] == "A" and a["error"]["code"] == "si_not_confirmed"
    assert b["channel"] == "B" and b["distinct_cuts"] >= 1 and "error" not in b


def test_unknown_channel_and_no_channels_are_input_errors(tmp_path):
    path = _project(tmp_path, S.microstrip_board, [_channel()])
    with pytest.raises(ServiceError) as e:
        _extract(path, channels=["NOPE"])
    assert e.value.code == "invalid_input" and "CLK" in e.value.hint
    bare = tmp_path / "bare.coppernicus.yml"
    Project.from_dict({"board": "board.kipi.json"}, bare).save(bare)
    with pytest.raises(ServiceError) as e:
        _extract(bare)
    assert e.value.code == "invalid_input" and "si propose" in e.value.hint


def test_unconfirmed_ends_are_warnings_not_blockers(tmp_path):
    doc = _extract(_project(tmp_path, S.microstrip_board, [_channel(confirm_ends=False)]))
    warnings = doc["channels"][0]["warnings"]
    assert any("driver U1.1" in w for w in warnings) and any("receiver U2.1" in w for w in warnings)


def test_a_receiver_off_the_channel_is_invalid(tmp_path):
    with pytest.raises(ServiceError) as e:
        _extract(_project(tmp_path, S.series_r_board, [_channel(series=R1_33, receivers=("U9.1",))]))
    assert e.value.code == "si_channel_invalid" and "U9.1" in e.value.message


# ---------------------------------------------------------------------- legs and routes

def test_t_branch_legs_tile_the_copper_once_and_routes_share_the_trunk(tmp_path):
    doc = _extract(_project(tmp_path, S.t_branch_board, [_channel(receivers=("U2.1", "U3.1"))]))
    (ch,) = doc["channels"]
    legs = ch["legs"]
    assert len(legs) == 3
    assert sorted(round(leg["track_length_mm"], 6) for leg in legs) == [15.0, 20.0, 30.0]
    line = sum(s["length_mm"] for leg in legs for s in leg["segments"])
    regions = sum(r["end_mm"] - r["start_mm"] for leg in legs for r in leg["regions"])
    assert line + regions == pytest.approx(65.0, rel=DOC, abs=0.0)          # the net's copper, once
    assert ch["accuracy"]["line_length_mm"] == pytest.approx(line, rel=DOC, abs=0.0)
    routes = {r["receiver"]: r for r in ch["routes"]}
    assert routes["U2.1"]["length_mm"] == pytest.approx(50.0, rel=DOC, abs=0.0)
    assert routes["U3.1"]["length_mm"] == pytest.approx(35.0, rel=DOC, abs=0.0)
    assert routes["U2.1"]["legs"][0] == routes["U3.1"]["legs"][0]   # one trunk
    assert routes["U2.1"]["joints"] == [""]                         # a branch point, no part
    branches = [m for m in routes["U2.1"]["markers"] if m["kind"] == "branch"]
    assert len(branches) == 1 and branches[0]["start_mm"] == pytest.approx(19.825, rel=REL, abs=0.0)
    assert branches[0]["end_mm"] == pytest.approx(20.175, rel=REL, abs=0.0)
    assert not _unit_problems(doc), _unit_problems(doc)                # the branch's arms


def test_a_series_part_joins_two_legs_on_the_route(tmp_path):
    doc = _extract(_project(tmp_path, S.series_r_board, [_channel(series=R1_33)]))
    (ch,) = doc["channels"]
    assert [leg["net"] for leg in ch["legs"]] == ["SIG_A", "SIG_B"]
    (route,) = ch["routes"]
    assert route["joints"] == ["R1"]
    part = [m for m in route["markers"] if m["kind"] == "series_part"]
    assert len(part) == 1 and part[0]["items"] == ["R1"] and part[0]["resistance_ohm"] == 33.0
    assert part[0]["start_mm"] == pytest.approx(ch["legs"][0]["track_length_mm"], rel=DOC, abs=0.0)
    assert ch["series_parts"][0]["nets"] == ["SIG_A", "SIG_B"]


# ---------------------------------------------------------------------- documents and files

def test_the_document_has_its_shape_and_units_in_every_key(tmp_path, si_row):
    si_row("1.8-json-shape", case="si extract --json")
    doc = _extract(_project(tmp_path, S.series_r_board, [_channel(series=R1_33, z0=Z0_OK)]))
    for key in ("kind", "verdict", "verdict_note", "failed", "not_judged", "accuracy", "channels",
                "assumptions", "warnings", "mesher", "versions", "settings", "estimate", "stats",
                "summary_file"):
        assert key in doc, key
    assert doc["kind"] == "si_extraction"
    assert set(doc["accuracy"]) >= {"extraction_target_pct", "extraction_err_pct", "timestep_err_v",
                                    "line_length_mm", "within_target_pct"}
    assert doc["accuracy"]["timestep_err_v"] is None                # no transient in M1
    assert doc["mesher"]["name"] == "rust"
    assert {"coppernicus", "extractor"} <= set(doc["versions"])
    assert doc["settings"]["workers"] == 1 and doc["settings"]["workers_policy"]
    assert not _unit_problems(doc), _unit_problems(doc)
    seg = doc["channels"][0]["legs"][0]["segments"][0]
    assert {"z_ohm", "delay_s_per_m", "c_f_per_m", "l_h_per_m", "estimate_pct", "error_text",
            "window_mm", "accuracy", "accuracy_reason", "verdict", "verdict_reason", "z_low_ohm",
            "z_high_ohm", "electrically_short"} <= set(seg)
    ch = doc["channels"][0]
    assert {"verdict", "verdict_note", "z0_limits"} <= set(ch) and ch["verdict"] == "pass"
    assert all(isinstance(a, str) for a in doc["assumptions"]) and doc["assumptions"]


def test_files_csv_png_and_summary_are_written(tmp_path):
    doc = _extract(_project(tmp_path, S.series_r_board, [_channel(series=R1_33)]))
    ch = doc["channels"][0]
    csv_path, png_path = Path(ch["csv_file"]), Path(ch["png_file"])
    assert (csv_path.name, png_path.name) == ("p.coppernicus_CLK_si.csv", "p.coppernicus_CLK_si_z0.png")
    rows = csv_path.read_text(encoding="utf-8").splitlines()
    header = rows[0].split(",")
    assert {"route", "kind", "start_mm", "end_mm", "length_mm", "z_ohm", "estimate_pct",
            "accuracy", "verdict"} <= set(header)
    assert any(",segment," in r for r in rows[1:]) and any(",series_part," in r for r in rows[1:])
    assert png_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    summary = json.loads(Path(doc["summary_file"]).read_text(encoding="utf-8"))
    assert summary == doc


def test_same_numbers_from_the_service_and_the_cli(tmp_path, capsys, si_row):
    si_row("1.8-same-numbers", case="si extract")
    path = _project(tmp_path, S.series_r_board, [_channel(series=R1_33)])
    ours = _extract(path, out_dir=tmp_path / "svc")
    code, out = _cli(["si", "extract", str(path), "--workers", "1", "--out", str(tmp_path / "cli"), "--json"],
                     capsys)
    theirs = json.loads(out)

    def numbers(doc):
        return [(leg["net"], s["start_mm"], s["end_mm"], s["z_ohm"], s["delay_s_per_m"], s["estimate_pct"])
                for ch in doc["channels"] for leg in ch["legs"] for s in leg["segments"]]
    assert numbers(ours) == numbers(theirs)
    assert ours["accuracy"] == theirs["accuracy"] and ours["verdict"] == theirs["verdict"]


def test_text_report_names_the_route_the_accuracy_and_the_verdict(tmp_path, capsys):
    path = _project(tmp_path, S.series_r_board, [_channel(series=R1_33, z0=Z0_OK)])
    code, out = _cli(["si", "extract", str(path), "--workers", "1", "--out", str(tmp_path / "o")], capsys)
    assert code == 0
    assert "\nSI extraction: the channels' line constants" in "\n" + out and "0.6 M" not in out
    assert "U1.1 → U2.1" in out and "R1" in out and "within the 0.5 % target" in out
    assert "Verdict: pass" in out and "Z0 limits 45..55 Ω" in out and "[within; Z0 pass]" in out
    bare = _project(tmp_path, S.series_r_board, [_channel(series=R1_33)], name="bare")
    code, out = _cli(["si", "extract", str(bare), "--workers", "1", "--out", str(tmp_path / "b")], capsys)
    assert code == 0 and "nothing is judged" in out and "no Z0 limits" in out


def test_estimate_counts_cuts_and_the_cache(tmp_path):
    path = _project(tmp_path, S.series_r_board, [_channel(series=R1_33)])
    est = service.si_extract_estimate(path)
    (ch,) = est["channels"]
    assert ch["legs"] == 2 and ch["distinct_cuts"] >= 1 and ch["cuts_to_solve"] == ch["distinct_cuts"]
    assert ch["text"]
    _extract(path)
    (again,) = service.si_extract_estimate(path)["channels"]
    assert again["cached_cuts"] == again["distinct_cuts"] and again["cuts_to_solve"] == 0


def test_the_estimate_counts_the_relevance_and_range_solves_a_cold_run_makes(tmp_path):
    """Step E review W I2: on a cold cache the estimate counts the D6 range solves (each cut carrying a
    cited default, at both ends and its nominal, 2h) and the relevance-distance cuts the extraction then
    makes (one segment, no merge candidate, no window growth: the counts are equal), and its total is their
    sum with the cuts; quick and material_ranges reach it (M11)."""
    path = _project(tmp_path, S.microstrip_board, [_channel()])
    (est,) = service.si_extract_estimate(path)["channels"]
    assert est["ranged_defaults_count"] >= 1 and est["range_solves_count"] >= 2
    assert est["range_cached_count"] == 0
    assert est["total_to_solve_count"] == (est["cuts_to_solve"] + est["relevance_to_solve_count"]
                                           + est["range_solves_count"])
    assert "material ranges" in est["text"]
    doc = _extract(path)
    (ch,) = doc["channels"]
    solved = sum(r[end]["counts"].get("solves", 0) for r in ch["material_ranges"]
                 for end in ("low_end", "high_end", "nominal_2h"))
    assert solved == est["range_solves_count"]
    (again,) = service.si_extract_estimate(path)["channels"]
    assert again["range_solves_count"] == 0 and again["range_cached_count"] == est["range_solves_count"]
    assert again["relevance_to_solve_count"] == 0
    (bare,) = service.si_extract_estimate(path, material_ranges=False)["channels"]
    assert bare["range_solves_count"] == 0 and "material ranges" not in bare["text"]
    (quick,) = service.si_extract_estimate(path, quick=True)["channels"]
    assert quick["cuts_to_solve"] == quick["distinct_cuts"]          # quick cuts are cached apart


def test_said_hears_each_channel_cost_before_it_is_solved(tmp_path):
    heard = []
    _extract(_project(tmp_path, S.microstrip_board, [_channel()]), said=lambda name, e: heard.append(name))
    assert heard == ["CLK"]


# ---------------------------------------------------------------------- settings

def test_the_workers_policy_is_one_when_frozen_else_bounded(monkeypatch):
    from coppernicus import bootstrap_triangle
    monkeypatch.setattr(bootstrap_triangle, "frozen", lambda: True)
    assert service.default_workers()[0] == 1
    monkeypatch.setattr(bootstrap_triangle, "frozen", lambda: False)
    monkeypatch.setattr(os, "cpu_count", lambda: 64)
    n, policy = service.default_workers()
    assert n == service.MAX_WORKERS and str(service.MAX_WORKERS) in policy
    monkeypatch.setattr(os, "cpu_count", lambda: 1)
    assert service.default_workers()[0] == 1


def test_a_workers_count_given_is_one_when_frozen_and_at_most_the_cpus(monkeypatch, tmp_path):
    from coppernicus import bootstrap_triangle
    monkeypatch.setattr(os, "cpu_count", lambda: 10)
    monkeypatch.setattr(bootstrap_triangle, "frozen", lambda: False)
    assert service.resolve_workers(4)[0] == 4 and service.resolve_workers(64)[0] == 10
    monkeypatch.setattr(bootstrap_triangle, "frozen", lambda: True)
    n, policy = service.resolve_workers(4)
    assert n == 1 and "packaged app" in policy
    doc = _extract(_project(tmp_path, S.microstrip_board, [_channel()]), workers=4)
    assert doc["settings"]["workers"] == 1
    with pytest.raises(ServiceError) as e:
        service.resolve_workers(0)
    assert e.value.code == "invalid_input"


GB = 2 ** 30


def _free(monkeypatch, gb, cpus=10):
    """A memory budget of ``gb`` GB (None: no memory figure can be read), 2 of them the main process's, on a
    machine of ``cpus`` CPUs, not frozen."""
    from coppernicus import bootstrap_triangle
    from coppernicus.engine.si.memory_budget import MemoryBudget
    monkeypatch.setattr(bootstrap_triangle, "frozen", lambda: False)
    monkeypatch.setattr(os, "cpu_count", lambda: cpus)
    budget = (MemoryBudget(None, None, None, "") if gb is None else
              MemoryBudget(int(gb * GB), 256 * GB, int(gb * GB), "available"))
    monkeypatch.setattr(service, "memory_budget", lambda: budget)


@pytest.mark.parametrize("free_gb,solve_gb,workers", [
    (12, 0.5, 6),                   # 10 GB for solves: 20 fit, the CPUs' 6 stay
    (12, 3.0, 3), (12, 5.0, 2), (12, 5.1, 1), (12, 40.0, 1),
    (1, 0.5, 1),                    # less than the margin free: one
    (None, 40.0, 6),                # not readable: the CPUs' count
])
def test_a_default_count_is_lowered_to_the_solves_the_memory_holds(monkeypatch, free_gb, solve_gb, workers):
    _free(monkeypatch, free_gb)
    asked, _ = service.resolve_workers(None)
    n, why, warning = service.workers_for_memory(asked, 100, solve_gb * GB)
    assert asked == 6 and n == workers
    assert ("chosen from the memory" in why) == (workers < 6)
    if free_gb is None:
        assert "budget" not in why
    room = float("inf") if free_gb is None else (free_gb - 2) * GB
    if workers > 1:
        assert warning is None
    elif solve_gb * GB > room:
        assert "does not hold it" in warning and f"memory budget {free_gb} GB" in warning


def test_a_given_count_over_the_memory_is_kept_with_a_warning(monkeypatch):
    _free(monkeypatch, 12)
    n, why, warning = service.workers_for_memory(service.resolve_workers(4)[0], 100, 3 * GB)
    assert (n, why) == (4, "given by the caller") and "at most 3" in warning
    assert service.workers_for_memory(service.resolve_workers(3)[0], 100, 3 * GB)[2] is None
    assert service.workers_for_memory(4, 100, 3 * GB)[0] == 4                      # a plain int: given
    n, why, warning = service.workers_for_memory(service.resolve_workers(4)[0], 3, 3 * GB)
    assert n == 1 and "fewer than" in why and warning is None                     # few cuts: one process


def test_the_estimate_says_the_workers_and_why_and_the_run_uses_them(tmp_path, monkeypatch):
    """The count reaches the extractor and the estimate's text says it (the command line, the app and the MCP
    server print this text); a count given over the memory is a warning of the document; the lines are the
    same whatever the count."""
    monkeypatch.setattr(service, "POOL_MIN_CUTS", 1)
    path = _project(tmp_path, S.series_r_board, [_channel(series=R1_33)])
    _free(monkeypatch, 64)
    (est,) = service.si_extract_estimate(path)["channels"]
    solve = est["worker_memory_bytes"]
    assert est["workers"] == 6 and solve > 50e6 and est["workers_warning"] is None
    assert ("; memory budget 64 GB (what is available now, less than 75% of this machine's 256 GB), 2 GB of "
            "it for the main process; 6 worker(s) used: the CPUs but one") in est["text"]
    assert (est["memory_budget_bytes"], est["memory_budget_limited_by"]) == (64 * GB, "available")
    assert "the largest cut's solve" in est["text"]
    used = []
    real = service.extract_channel
    monkeypatch.setattr(service, "extract_channel",
                        lambda *a, **k: (used.append(k["workers"]), real(*a, **{**k, "workers": 1}))[1])
    docs = []
    for k, (workers, count) in enumerate(((None, 2), (3, 3))):
        monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / f"cache{k}"))
        _free(monkeypatch, 2 + 2.5 * solve / GB)
        used.clear()
        docs.append(_extract(path, workers=workers))
        (est,) = docs[-1]["estimate"]["channels"]
        assert est["workers"] == count and set(used) == {count}
        assert f"{count} worker(s) used" in est["text"]
    auto, given = docs
    assert "chosen from the memory" in auto["estimate"]["channels"][0]["workers_why"]
    assert not any("workers asked" in w for w in auto["warnings"])
    assert any("3 workers asked" in w and "at most 2" in w for w in given["warnings"])
    assert auto["channels"][0]["legs"] == given["channels"][0]["legs"]


def test_the_etch_key_round_trips_and_narrows_the_line(tmp_path):
    rect = _extract(_project(tmp_path, S.microstrip_board, [_channel()], name="rect"))
    etched_path = _project(tmp_path, S.microstrip_board, [_channel()], name="etch",
                           copper={"etch": {"top_width_reduction_mm_per_mm": 0.7}})
    assert Project.load(etched_path).si.materials.copper.etch_top_width_reduction_mm_per_mm == 0.7
    assert "top_width_reduction_mm_per_mm: 0.7" in etched_path.read_text(encoding="utf-8")
    etched = _extract(etched_path)
    assert etched["settings"]["etch_top_width_reduction_mm_per_mm"] == 0.7
    z = lambda d: d["channels"][0]["legs"][0]["segments"][0]["z_ohm"]   # noqa: E731
    assert z(etched) > z(rect)                                     # a narrower top: higher Z


def test_the_window_option_reaches_the_extraction(tmp_path):
    doc = _extract(_project(tmp_path, S.microstrip_board, [_channel()], window_mm=4.0))
    assert doc["channels"][0]["legs"][0]["segments"][0]["default_window_mm"] == 4.0
    assert doc["settings"]["window_mm"] == 4.0


def test_board_si_stackup_from_a_snapshot_reads_eps_r_and_defaults_the_loss_tangent():
    from coppernicus.engine.board import Board
    from coppernicus.engine.si.stackup import board_si_stackup
    board = Board(S.microstrip_board(), None, [])
    st = board_si_stackup(board)
    assert [d.between for d in st.dielectrics] == [("F.Cu", "In1.Cu"), ("In1.Cu", "In2.Cu"),
                                                   ("In2.Cu", "B.Cu")]
    sub = st.dielectrics[0].sublayers[0]
    assert (sub.epsilon_r.value, sub.epsilon_r.source) == (4.5, "board")
    assert sub.loss_tangent.source == "default"
    assert any("loss tangent" in a for a in st.assumptions)


KICAD_STACKUP = """  (setup (stackup
    (layer "F.Cu" (type "copper") (thickness 0.035))
    (layer "dielectric 1" (type "core") (thickness 0.2) (material "FR4") (epsilon_r 4.5)
      (loss_tangent 0.02))
    (layer "B.Cu" (type "copper") (thickness 0.035))))
"""


def _kicad_microstrip(path, stackup=True):
    """A .kicad_pcb (synthetic): U1.1 (0, 0) -> 0.35 mm F.Cu track -> U2.1 (40, 0) over a filled GND
    zone on B.Cu, 0.2 mm below with the stackup section."""
    ids = iter(f"00000000-0000-4000-8000-{n:012d}" for n in range(1, 99))

    def pad(ref, x):
        return (f'  (footprint "Synthetic:Pad" (layer "F.Cu") (uuid "{next(ids)}") (at {x} 0)\n'
                f'    (property "Reference" "{ref}" (at 0 0 0) (layer "F.Fab") (uuid "{next(ids)}"))\n'
                f'    (pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "SIG") '
                f'(uuid "{next(ids)}")))\n')
    pts = "(pts (xy -5 -5) (xy 45 -5) (xy 45 5) (xy -5 5))"
    path.write_text(
        '(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")\n'
        '  (general (thickness 0.27))\n'
        '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))\n'
        + (KICAD_STACKUP if stackup else "")
        + '  (net 0 "") (net 1 "SIG") (net 2 "GND")\n' + pad("U1", 0) + pad("U2", 40)
        + f'  (segment (start 0 0) (end 40 0) (width 0.35) (layer "F.Cu") (net 1) (uuid "{next(ids)}"))\n'
        f'  (zone (net 2) (net_name "GND") (layer "B.Cu") (uuid "{next(ids)}") (hatch edge 0.5)\n'
        '    (connect_pads (clearance 0.2)) (min_thickness 0.2) (filled_areas_thickness no)\n'
        '    (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))\n'
        f'    (polygon {pts})\n    (filled_polygon (layer "B.Cu") {pts}))\n'
        f'  (gr_rect (start -5 -5) (end 45 5) (stroke (width 0.1) (type default)) (fill none) '
        f'(layer "Edge.Cuts") (uuid "{next(ids)}"))\n)\n', encoding="utf-8")
    return path


def _project_on(board, channels):
    path = board.parent / "k.coppernicus.yml"
    Project.from_dict({"board": board.name, "si": {"channels": channels}}, path).save(path)
    return path


def test_a_kicad_board_is_extracted_with_its_own_stackup_values(tmp_path):
    board = _kicad_microstrip(tmp_path / "k.kicad_pcb")
    doc = _extract(_project_on(board, [_channel(z0=Z0_OK)]))
    assert doc["verdict"] == "pass"
    assert 45.0 < doc["channels"][0]["legs"][0]["segments"][0]["z_ohm"] < 55.0
    defaults = [a for a in doc["assumptions"] if " of dielectric 1 " in a and "is a default" in a]
    assert defaults == []                                          # epsilon_r and loss tangent read


def test_a_board_without_a_stackup_is_refused_whatever_its_format(tmp_path):
    board = _kicad_microstrip(tmp_path / "k.kicad_pcb", stackup=False)
    with pytest.raises(ServiceError) as e:
        _extract(_project_on(board, [_channel()]))
    assert e.value.code == "invalid_input" and "stackup" in e.value.message
    assert "Physical Stackup" in e.value.hint
    snap = S.microstrip_board()
    snap.stackup.from_board = False                                # KiPI made its stackup up
    other = tmp_path / "snap"
    other.mkdir()
    S.save_snapshot(snap, other / "s.kipi.json")
    with pytest.raises(ServiceError) as e:
        _extract(_project_on(other / "s.kipi.json", [_channel()]))
    assert e.value.code == "invalid_input"


# ---------------------------------------------------------------------- layering

def _imports(path):
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
    return out


def test_signal_integrity_imports_no_engine_no_kipi_no_qt():
    names = _imports(ROOT / "src/coppernicus/signal_integrity.py")
    assert not any(n.startswith(("coppernicus.engine", "kipi", "PySide6", "PyQt")) for n in names), names


def test_the_service_imports_no_kipi():
    names = _imports(ROOT / "src/coppernicus/service/si.py")
    assert not any(n.startswith(("kipi", "PySide6", "PyQt")) for n in names), names


def test_bare_si_command_prints_its_usage_and_exits_2(capsys):
    assert cli.main(["si"]) == 2
    assert "propose" in capsys.readouterr().err


# ---------------------------------------------------------------------- examples (Task 1.9)

SI_EXAMPLES = ROOT / "examples" / "si"


def _write_examples(folder: Path) -> None:
    code = ("import runpy, sys; from pathlib import Path; "
            f"m = runpy.run_path({str(ROOT / 'examples' / 'make_examples.py')!r}); "
            "m['write_si_example'](Path(sys.argv[1]))")
    subprocess.run([sys.executable, "-c", code, str(folder)], check=True, capture_output=True)


def test_the_si_examples_regenerate_byte_identically(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    _write_examples(a)
    _write_examples(b)                                             # another process
    names = sorted(p.name for p in a.iterdir())
    assert names == sorted(p.name for p in SI_EXAMPLES.iterdir() if p.is_file())
    for name in names:
        assert (a / name).read_bytes() == (b / name).read_bytes(), name

        def lf(path):                         # a Windows checkout or save may use CRLF
            return path.read_bytes().replace(b"\r\n", b"\n")
        assert lf(a / name) == lf(SI_EXAMPLES / name), name


@pytest.mark.parametrize("name,code,verdict", [("si-relaxed", 0, "pass"), ("si-tight", 1, "fail")])
def test_the_si_examples_exit_as_designed(tmp_path, capsys, name, code, verdict, si_row):
    si_row("1.8-exit-codes", case="the SI examples: relaxed 0, tight 1")
    path = SI_EXAMPLES / f"{name}.coppernicus.yml"
    rc, out = _cli(["si", "extract", str(path), "--workers", "1", "--out", str(tmp_path), "--json"], capsys)
    doc = json.loads(out)
    assert (rc, doc["verdict"]) == (code, verdict)
    (ch,) = doc["channels"]
    lo, hi = ch["z0_limits"]["z0_min_ohm"], ch["z0_limits"]["z0_max_ohm"]
    segs = [s for leg in ch["legs"] for s in leg["segments"]]
    half = max(s["z_high_ohm"] - s["z_ohm"] for s in segs)            # the band's half-width
    if verdict == "pass":                                            # well inside, both sides
        assert all(s["z_low_ohm"] - lo >= 5 * half and hi - s["z_high_ohm"] >= 5 * half for s in segs)
    else:                                                            # well below the minimum
        assert all(lo - s["z_high_ohm"] >= 5 * half for s in segs)
    assert not list(SI_EXAMPLES.glob("*.png")) and not list(SI_EXAMPLES.glob("*.csv"))   # nothing beside


@pytest.mark.parametrize("name,code,verdict", [("si-relaxed", 0, "pass"), ("si-tight", 1, "fail"),
                                               ("si-line", 0, "pass")])
def test_the_si_examples_solve_as_designed(tmp_path, capsys, monkeypatch, name, code, verdict, si_row):
    """Brief 2.6: si-relaxed passes (exit 0), si-tight fails (exit 1: its Z0 band below the minimum and
    its delays above 0.1 ns), si-line (the closed-form channel) passes; nothing is written beside them."""
    si_row("2.6-exit-codes", case="the SI examples: tight 1, relaxed 0")
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache"))
    path = SI_EXAMPLES / f"{name}.coppernicus.yml"
    rc, out = _cli(["si", "solve", str(path), "--out", str(tmp_path), "--json"], capsys)
    doc = json.loads(out)
    assert (rc, doc["verdict"]) == (code, verdict)
    (ch,) = doc["channels"]
    corner = ch["corners"]["nominal"]
    assert corner["accuracy"]["within_target"] and corner["verdicts"]
    if name == "si-tight":
        assert {x["check"] for x in doc["failed"]} == {"z0", "waveform"}
        waveform = {x["item"] for x in doc["failed"] if x["check"] == "waveform"}
        assert waveform == {"delay_50_s", "delay_threshold_s"}
    else:
        assert not doc["failed"] and not doc["not_judged"]
    assert not list(SI_EXAMPLES.glob("*.png")) and not list(SI_EXAMPLES.glob("*.csv"))


def test_a_clean_monotonic_edge_without_a_ringback_limit_exits_0(tmp_path, capsys, monkeypatch):
    """Step E review W I4 (coordinator ruling): si-relaxed with a 7 pF receiver (the review's "c7" case)
    gives a monotonic edge at U2.1: no ringback, and si-relaxed sets no ringback limit. That entry is
    informational (no limit set, no value): it stays among the corner's verdicts with its reason and is
    not listed as not judged, so the channel passes on its judged items: exit 0, as si-relaxed itself
    (before the ruling: not judged, exit 3, while a ringing design exited 0)."""
    import shutil
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache"))
    shutil.copy(SI_EXAMPLES / "si.kicad_pcb", tmp_path / "si.kicad_pcb")
    data = yaml.safe_load((SI_EXAMPLES / "si-relaxed.coppernicus.yml").read_text(encoding="utf-8"))
    (rx,) = data["si"]["channels"][0]["receivers"]
    rx["simple"]["c_in_f"] = 7e-12
    path = tmp_path / "c7.coppernicus.yml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    rc, out = _cli(["si", "solve", str(path), "--out", str(tmp_path / "out"), "--json"], capsys)
    doc = json.loads(out)
    (ch,) = doc["channels"]
    corner = ch["corners"]["nominal"]
    rb = [v for v in corner["verdicts"] if v["item"] == "ringback_margin_v" and v["probe"] == "U2.1"]
    assert rb and all(v["value"] is None and v["limit"] is None and "monotonic" in v["reason"] for v in rb)
    assert (rc, doc["verdict"], ch["verdict"]) == (0, "pass", "pass")
    assert doc["not_judged"] == [] and not doc["failed"] and corner["verdict"] == "pass"


def test_the_si_examples_give_the_same_numbers_in_service_cli_and_mcp(tmp_path, capsys, monkeypatch, si_row):
    """Brief 2.6 gate: service, CLI and MCP give the same numbers on the examples (one code path; exact
    equality of every number, the paths, wall times and cache counts aside)."""
    si_row("2.6-same-numbers", case="the SI examples")
    from test_mcp import call, run_with_client, si_numbers
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache"))
    for name in ("si-relaxed", "si-tight"):
        path = SI_EXAMPLES / f"{name}.coppernicus.yml"
        direct = service.solve_si(path, out_dir=tmp_path / name / "service")
        _, out = _cli(["si", "solve", str(path), "--out", str(tmp_path / name / "cli"), "--json"], capsys)

        async def scenario(client, path=path):
            return await call(client, "si_solve", project_path=str(path))
        mcp = run_with_client(tmp_path / name, scenario)
        assert si_numbers(json.loads(out)) == si_numbers(direct) == si_numbers(mcp), name


def test_the_si_example_board_proposes_its_channel():
    board = Project.load(SI_EXAMPLES / "si-relaxed.coppernicus.yml").board_path()
    doc = service.si_propose_channel(board, driver="U1.1")
    assert doc["nets"] == ["CLK_DRV", "CLK"] and not doc["blocked"] and not doc["ambiguous"]
    saved = yaml.safe_load((SI_EXAMPLES / "si-relaxed.coppernicus.yml").read_text(encoding="utf-8"))
    entry = saved["si"]["channels"][0]
    assert entry["series_parts"]["R1"]["resistance_ohm"] == doc["series_parts"][0]["resistance_ohm"]
    assert math.isclose(doc["references"][1]["nets"][0]["overlap_length_mm"], 39.0, rel_tol=1e-9)


# ---------------------------------------------------------------------- si solve (Task 2.6)

def _solve_channel(name="LINE", *, thresholds="jesd8_lvcmos33", limits=None):
    """A simple driver (20 ohm, 3.3 V, 100 ps) into the microstrip, an open receiver."""
    rx = {"pin": "U2.1", "confirmed": True, "simple": {"c_in_f": 0.0}}
    if thresholds is not None:
        rx["thresholds"] = thresholds
    ch = {"name": name, "reference_nets": {"In1.Cu": [{"net": "GND", "confirmed": True}]},
          "driver": {"pin": "U1.1", "confirmed": True,
                     "simple": {"r_out_ohm": 20.0, "v_high_v": 3.3, "edge_10_90_s": 100e-12}},
          "receivers": [rx], "stimulus": {"kind": "step", "delay_s": 0.1e-9, "stop_s": 3e-9}}
    if limits is not None:
        ch["limits"] = limits
    return ch


SOLVE_CASES = [  # (limits, thresholds) -> exit code, verdict
    ({"overshoot_v": 2.0, "delay_max_s": 1e-9}, "jesd8_lvcmos33", 0, "pass"),
    ({"delay_max_s": 50e-12}, "jesd8_lvcmos33", 1, "fail"),
    (None, None, 3, "not_judged"),
]


@pytest.mark.parametrize("limits,thresholds,code,verdict", SOLVE_CASES, ids=["pass", "fail", "no threshold"])
def test_si_solve_exits_as_the_other_clis(tmp_path, capsys, limits, thresholds, code, verdict, si_row):
    """Brief 2.6: exit 0 pass, 1 a limit exceeded, 3 a channel without any threshold or limit (nothing
    judged, its measurements ranked), 2 an error; precedence 2 > 1 > 3 > 0. --json prints the service's
    document (same numbers); --csv writes the verdict table and --html the offline report."""
    si_row("2.6-exit-codes", case="pass 0, fail 1, no threshold 3")
    path = _project(tmp_path, S.microstrip_board, [_solve_channel(thresholds=thresholds, limits=limits)])
    out_dir = tmp_path / "out"
    rc, out = _cli(["si", "solve", str(path), "--out", str(out_dir), "--json",
                    "--csv", str(tmp_path / "v.csv"), "--html", str(tmp_path / "r.html")], capsys)
    doc = json.loads(out)
    assert (rc, doc["verdict"]) == (code, verdict)
    assert Path(doc["csv_file"]).is_file() and Path(doc["report_file"]).is_file()
    rows = list(csv.DictReader(open(doc["csv_file"], encoding="utf-8")))
    (ch,) = doc["channels"]
    nominal = ch["corners"]["nominal"]
    assert len([r for r in rows if r["check"] == "waveform"]) == len(nominal["verdicts"])
    warned = [r["reason"] for r in rows if r["check"] == "warning"]       # Step E fix I1: the corner's
    assert warned == nominal["warnings"] and len(rows) == len(nominal["verdicts"]) + len(warned)
    service_doc = json.loads(Path(doc["summary_file"]).read_text(encoding="utf-8"))
    assert {k: v for k, v in doc.items() if k not in ("csv_file", "report_file")} == service_doc


def test_si_solve_text_report_and_errors(tmp_path, capsys, si_row):
    si_row("2.6-exit-codes", case="a broken project 2")
    path = _project(tmp_path, S.microstrip_board, [_solve_channel(limits={"delay_max_s": 50e-12})])
    rc, out = _cli(["si", "solve", str(path), "--out", str(tmp_path / "out")], capsys)
    assert rc == 1 and "Channel LINE: FAIL" in out and "timestep error" in out and "Summary:" in out
    assert "\nSI solve: each channel's transient" in "\n" + out and "0.6 M" not in out
    rc, out = _cli(["si", "solve", str(tmp_path / "missing.coppernicus.yml"), "--json"], capsys)
    assert rc == 2 and json.loads(out)["error"]["code"] == "file_not_found"
    broken = tmp_path / "broken.coppernicus.yml"
    broken.write_text("board: board.kipi.json\nsi: {channels: [{name: X, driver: 3}]}\n", encoding="utf-8")
    rc, out = _cli(["si", "solve", str(broken), "--json"], capsys)
    assert rc == 2 and json.loads(out)["error"]["code"] == "invalid_project"
    rc, out = _cli(["si", "solve", str(path), "--channel", "NOPE", "--json"], capsys)
    assert rc == 2 and "NOPE" in json.loads(out)["error"]["message"]


def test_si_solve_with_a_blocked_channel_exits_2_and_solves_the_others(tmp_path, capsys):
    bad = {**_solve_channel("BAD"), "stimulus": None}
    bad.pop("stimulus")
    path = _project(tmp_path, S.microstrip_board, [_solve_channel(limits={"delay_max_s": 50e-12}), bad])
    rc, out = _cli(["si", "solve", str(path), "--out", str(tmp_path / "out"), "--json"], capsys)
    doc = json.loads(out)
    assert rc == 2 and doc["verdict"] == "error"
    assert [c["name"] for c in doc["channels"]] == ["LINE", "BAD"] and "error" in doc["channels"][1]


def test_si_solve_too_large_needs_confirm_large(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(service, "machine_memory_bytes", lambda: 1000)
    path = _project(tmp_path, S.microstrip_board, [_solve_channel()])
    rc, out = _cli(["si", "solve", str(path), "--out", str(tmp_path / "out"), "--json"], capsys)
    assert rc == 2 and json.loads(out)["error"]["code"] == "solve_too_large"
    rc, out = _cli(["si", "solve", str(path), "--out", str(tmp_path / "out"), "--json", "--confirm-large"],
                   capsys)
    assert rc == 0 and json.loads(out)["verdict"] == "pass"


# ---------------------------------------------------------------------- M1 fix wave (review S)

def _planes_board(net1="GND", net2="GND", far=None):
    """U1.1 (0, 0) -> 0.35 mm F.Cu track SIG -> U2.1 (40, 0), a plane of ``net1`` on In1.Cu and one
    of ``net2`` on In2.Cu under the whole line (the review's probe board); ``far``: a net whose
    plane on B.Cu lies 50 mm away, outside any window."""
    b = S.SyntheticBoard("planes", S.si_stackup())
    b.square_pad("U1", "1", "SIG", 0, 0, 0.6, value="DRIVER")
    b.square_pad("U2", "1", "SIG", 40, 0, 0.6, value="RECEIVER")
    b.track("SIG", S.F, 0.35, (0, 0), (40, 0))
    b.zone(net1, S.IN1, box(-5, -5, 45, 5))
    b.zone(net2, S.IN2, box(-5, -5, 45, 5))
    if far:
        b.zone(far, S.B, box(-5, 50, 45, 60))
    return b.snapshot()


def _series_board(value="33R", shunt=None):
    """``S.series_r_board`` with R1's Value ``value``; ``shunt``: the Value of a shunt R2 from SIG_B
    (on the track at x = 30 mm) to GND."""
    g, b = S.SeriesR, S.SyntheticBoard("series", S.si_stackup())
    a, c = g.NETS
    b.square_pad("U1", "1", a, 0.0, 0.0, g.PAD, value="DRIVER")
    for pin, net, x in (("1", a, g.R_X[0]), ("2", c, g.R_X[1])):
        b.square_pad("R1", pin, net, x, 0.0, g.R_PAD, value=value, lib_id=g.LIB_ID)
    b.square_pad("U2", "1", c, g.X1, 0.0, g.PAD, value="RECEIVER")
    b.track(a, S.F, g.W, (0.0, 0.0), (g.R_X[0], 0.0))
    b.track(c, S.F, g.W, (g.R_X[1], 0.0), (g.X1, 0.0))
    if shunt is not None:
        b.square_pad("R2", "1", c, 30.0, 0.0, g.R_PAD, value=shunt, lib_id=g.LIB_ID)
        b.square_pad("R2", "2", "GND", 30.0, 1.0, g.R_PAD, value=shunt, lib_id=g.LIB_ID)
    b.zone("GND", S.IN1, box(*g.PLANE))
    return b.snapshot()


# I1: the used-layer rule sees every net the channel's reference_nets names, whatever its name

@pytest.mark.parametrize("net", ["GND", "SHLD"])
@pytest.mark.parametrize("case", ["unconfirmed entry", "no entry"])
def test_a_reference_net_of_any_name_unconfirmed_on_a_used_layer_blocks(tmp_path, net, case):
    """Review S I1 (probe_refs2): planes of one net on In1.Cu and In2.Cu under the whole line, the
    net confirmed on In2.Cu only. The In1.Cu plane, 0.2 mm under the line, is its reference: an
    unconfirmed entry there, or none, blocks whatever the net is called (SHLD is no ground or power
    name to KiPI's classify_nets)."""
    refs = {"In2.Cu": [{"net": net, "confirmed": True}]}
    if case == "unconfirmed entry":
        refs["In1.Cu"] = [{"net": net}]
    path = _project(tmp_path, lambda: _planes_board(net, net), [_channel(refs=refs, z0=Z0_OK)])
    with pytest.raises(ServiceError) as e:
        _extract(path)
    assert e.value.code == "si_not_confirmed" and f"{net} on In1.Cu" in e.value.message
    assert ("not entered" if case == "no entry" else "is not confirmed") in e.value.message


def test_an_unconfirmed_reference_net_not_on_the_board_is_invalid(tmp_path):
    """Review S I1: an unconfirmed reference net must exist on the board too (as a confirmed one)."""
    refs = [{"net": "GND", "confirmed": True}, {"net": "NOPE"}]
    with pytest.raises(ServiceError) as e:
        _extract(_project(tmp_path, S.microstrip_board, [_channel(refs=refs)]))
    assert e.value.code == "si_channel_invalid" and "NOPE" in e.value.message


def test_a_named_net_beyond_the_window_is_said_to_have_no_copper_there(tmp_path):
    """Review S I1 (a guard, green before the fix too): the 'not used' warning is a measurement for
    any name: SHLD's plane lies 50 mm away on B.Cu, outside the window."""
    gnd = [{"net": "GND", "confirmed": True}]
    refs = {"In1.Cu": gnd, "In2.Cu": gnd, "B.Cu": [{"net": "SHLD"}]}
    doc = _extract(_project(tmp_path, lambda: _planes_board("GND", "GND", far="SHLD"), [_channel(refs=refs)]))
    (w,) = [w for w in doc["channels"][0]["warnings"] if "SHLD" in w]
    assert "SHLD on B.Cu" in w and "not used" in w and "no copper of it on B.Cu" in w


# I2: an invalid reference, or an engine error, in one channel blocks only that channel

@pytest.mark.parametrize("board,own", [(S.microstrip_board, "SIG"), (S.series_r_board, "SIG_A")])
def test_a_reference_net_that_is_one_of_the_channels_nets_blocks_only_that_channel(tmp_path, board, own):
    """Review S I2 (probe_iso): BAD names one of its own nets as a reference (the line's, or the
    other net of a series-terminated channel): BAD is invalid, named; A runs and is written."""
    series = R1_33 if board is S.series_r_board else None
    bad = {"In1.Cu": [{"net": "GND", "confirmed": True}], "F.Cu": [{"net": own, "confirmed": True}]}
    channels = [_channel(name="A", series=series, z0=Z0_OK), _channel(name="BAD", refs=bad, series=series)]
    doc = _extract(_project(tmp_path, board, channels))
    a, b = doc["channels"]
    assert doc["verdict"] == "error" and a["verdict"] == "pass" and Path(a["csv_file"]).exists()
    assert b["name"] == "BAD" and b["error"]["code"] == "si_channel_invalid" and own in b["error"]["message"]


def _failing(monkeypatch, name, what="_extract"):
    real = getattr(service, what)

    def fake(board, plan, *args, **kw):
        if plan.name == name:
            raise EngineError("the cut could not be meshed")
        return real(board, plan, *args, **kw)
    monkeypatch.setattr(service, what, fake)


def test_an_engine_error_in_one_channel_is_its_error_entry_and_the_others_run(tmp_path, monkeypatch, capsys):
    """Review S I2: an EngineError while one channel is solved is that channel's error entry
    (solve_failed, the channel named), the others are extracted and written; exit 2."""
    _failing(monkeypatch, "B")
    channels = [_channel(name="A", z0=Z0_OK), _channel(name="B", z0=Z0_OK)]
    path = _project(tmp_path, S.microstrip_board, channels)
    doc = _extract(path)
    a, b = doc["channels"]
    assert doc["verdict"] == "error" and a["verdict"] == "pass" and Path(a["csv_file"]).exists()
    assert b["verdict"] == "error" and b["error"]["code"] == "solve_failed"
    assert b["error"]["message"].startswith("B: ") and "meshed" in b["error"]["message"]
    assert b["error"]["hint"]
    assert Path(doc["summary_file"]).exists() and not _unit_problems(doc)
    code, cli_doc = _run(tmp_path, capsys, path, "cli")
    assert code == 2 and cli_doc["channels"][1]["error"]["code"] == "solve_failed"


def test_an_engine_error_in_one_channels_estimate_is_its_error_entry(tmp_path, monkeypatch):
    _failing(monkeypatch, "B", "extraction_estimate")
    path = _project(tmp_path, S.microstrip_board, [_channel(name="A"), _channel(name="B")])
    est = service.si_extract_estimate(path)
    a, b = est["channels"]
    assert a["channel"] == "A" and a["distinct_cuts"] >= 1 and "error" not in a
    assert b["channel"] == "B" and b["error"]["code"] == "solve_failed"
    assert b["error"]["message"].startswith("B: ")
    doc = _extract(path)                                   # si_extract estimates per channel too
    assert [c["verdict"] for c in doc["channels"]] == ["not_judged", "error"]


def test_when_every_channel_fails_one_error_names_them_and_nothing_is_written(tmp_path, monkeypatch):
    _failing(monkeypatch, "A")
    path = _project(tmp_path, S.microstrip_board, [_channel(name="A")])
    with pytest.raises(ServiceError) as e:
        _extract(path)
    assert e.value.code == "solve_failed" and "A: " in e.value.message and "meshed" in e.value.message
    assert not (tmp_path / "out").exists() or not list((tmp_path / "out").iterdir())


# I3: a confirmed series value whose board Value changed since its confirmation blocks

def test_a_series_value_whose_board_value_changed_since_confirmation_blocks(tmp_path):
    """Review S I3 (probe_value): R1 confirmed at 33 ohm from Value 33R; the board's Value is now
    220R. A confirmation of 33R is not one of 220R (D7): the channel blocks, both Values named."""
    path = _project(tmp_path, lambda: _series_board("220R"), [_channel(series=R1_33, z0=Z0_OK)])
    with pytest.raises(ServiceError) as e:
        _extract(path)
    assert e.value.code == "si_value_changed"
    assert "R1" in e.value.message and "220R" in e.value.message and "33R" in e.value.message
    assert "from_value" in e.value.hint and "confirm" in e.value.hint


def test_the_document_shows_the_boards_value_next_to_the_confirmed_one(tmp_path):
    doc = _extract(_project(tmp_path, S.series_r_board, [_channel(series=R1_33)]))
    (part,) = doc["channels"][0]["series_parts"]
    assert part["from_value"] == "33R" and part["board_value"] == "33R"


def test_a_shunt_value_whose_board_value_changed_is_a_warning(tmp_path):
    """Review S I3: the same for a confirmed shunt part, as a warning in M1 (shunt parts are not
    used by the extraction)."""
    shunt = {"R2": {"resistance_ohm": 50.0, "from_value": "50R", "confirmed": True}}
    ch = _channel(series=R1_33)
    ch["shunt_parts"] = shunt
    doc = _extract(_project(tmp_path, lambda: _series_board("33R", shunt="49R9"), [ch]))
    (w,) = [w for w in doc["channels"][0]["warnings"] if "R2" in w and "49R9" in w]
    assert "50R" in w


# I4: channel names equal once made file names get files of their own

def test_channel_names_equal_as_file_names_get_files_of_their_own(tmp_path):
    """Review S I4 (probe_names): CLK+ and CLKP are both CLKP as a file name, clk and CLK are one
    file on a case-insensitive file system: each channel gets its own CSV and PNG, holding its own
    data, the name derived over the project's channels in order (the same with --channel)."""
    channels = [_channel(name="CLK+", z0=Z0_OK), _channel(name="CLKP", z0=(50.5, 51.5)),
                _channel(name="CLK", z0=Z0_OK), _channel(name="clk", z0=(50.5, 51.5)),
                _channel(name="CLKP_2", z0=Z0_OK)]
    path = _project(tmp_path, S.microstrip_board, channels)
    doc = _extract(path)
    files = [(Path(c["csv_file"]), Path(c["png_file"])) for c in doc["channels"]]
    names = [p.name.lower() for pair in files for p in pair]
    assert len(set(names)) == len(names), names
    for c, (csv_path, png_path) in zip(doc["channels"], files):
        rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
        judged = {r["verdict"] for r in rows if r["kind"] == "segment"} - {SI.SHORT, SI.ELECTRICALLY_SHORT}
        assert judged == {c["verdict"]}, c["name"]
        assert png_path.exists()
    assert files[0][0].name == "p.coppernicus_CLKP_si.csv"
    alone = _extract(path, channels=["CLKP"], out_dir=tmp_path / "alone")
    assert Path(alone["channels"][0]["csv_file"]).name == files[1][0].name
    assert any("CLKP" in w and files[1][0].stem in w for w in doc["warnings"])


# I5: the exit codes in --help are the fix round's

def test_si_extract_help_states_the_fix_round_exit_codes(capsys):
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["si", "extract", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "0 every judged section's Z0 band inside the channel's limits (or no Z0 limit set" in text
    assert "1 a section's band outside them" in text and "3 a section with a limit not judged" in text
    assert "2 an error or a blocked channel" in text and "precedence 2, 1, 3, 0" in text
    assert "never a fail" in text and "a segment above it" not in text


# Minors

def test_propose_on_a_board_without_a_stackup_says_the_window_is_from_made_up_thicknesses(tmp_path):
    """Review S M1: si extract refuses such a board; si propose warns, naming --window-mm."""
    board = _kicad_microstrip(tmp_path / "k.kicad_pcb", stackup=False)
    doc = service.si_propose_channel(board, driver="U1.1")
    (issue,) = [i for i in doc["issues"] if i["kind"] == "no_stackup"]
    assert issue["severity"] == "warning" and "--window-mm" in issue["message"]
    assert "Physical Stackup" in issue["message"] and "made-up" in issue["message"]
    doc = service.si_propose_channel(board, driver="U1.1", window_mm=2.0)
    (issue,) = [i for i in doc["issues"] if i["kind"] == "no_stackup"]
    assert "made-up" not in issue["message"] and "si extract" in issue["message"]
    ok = service.si_propose_channel(_kicad_microstrip(tmp_path / "s.kicad_pcb"), driver="U1.1")
    assert not [i for i in ok["issues"] if i["kind"] == "no_stackup"]


def test_the_scope_of_the_headline_extraction_error_is_stated(tmp_path):
    """Review S M2: extraction_err_pct is the largest estimate of the sections within or above the
    target only; the accuracy block's source and the assumptions say so."""
    doc = _extract(_project(tmp_path, S.microstrip_board, [_channel()]))
    source = doc["channels"][0]["accuracy"]["source"]
    assert "extraction_err_pct" in source and "short stretches" in source
    assert any("extraction_err_pct" in a and "short stretches" in a for a in doc["assumptions"])


def test_a_pi_copper_thickness_what_if_is_said_not_to_apply_to_si(tmp_path):
    """Review S M3: settings.copper_thickness_mm is a PI what-if: a warning says SI does not use it."""
    path = _project(tmp_path, S.microstrip_board, [_channel()])
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["settings"] = {"copper_thickness_mm": {"F.Cu": 0.07}}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    doc = _extract(path)
    assert any("copper_thickness_mm" in w and "not applied to SI" in w for w in doc["warnings"])
    plain = _extract(_project(tmp_path, S.microstrip_board, [_channel()], name="plain"))
    assert not any("copper_thickness_mm" in w for w in plain["warnings"])


def test_an_out_folder_that_is_a_file_is_an_input_error_before_anything_is_solved(tmp_path, capsys):
    """Review S M4: --out naming an existing file: invalid_input with a hint, nothing solved."""
    path = _project(tmp_path, S.microstrip_board, [_channel()])
    afile = tmp_path / "afile"
    afile.write_text("")
    heard = []
    with pytest.raises(ServiceError) as e:
        _extract(path, out_dir=afile, said=lambda name, est: heard.append(name))
    assert e.value.code == "invalid_input" and "afile" in e.value.message and e.value.hint
    assert heard == []
    code, out = _cli(["si", "extract", str(path), "--workers", "1", "--out", str(afile), "--json"], capsys)
    assert code == 2 and json.loads(out)["error"]["code"] == "invalid_input"


def test_the_z0_limit_keys_are_defined_once():
    """Review S M6: project.SI_Z0_LIMIT_KEYS is the one definition."""
    assert not hasattr(SI, "Z0_LIMIT_KEYS")


# ---------------------------------------------------------------------- Step C fix wave (part S)

UNKNOWN = "variation along it not measured: refused by the test"


def test_a_blocked_short_piece_holds_the_channel_not_judged_with_its_reason():
    """FA-1: a piece under 0.1 mm that something blocks (here its variation is not measured) is never
    hidden as a short stretch: it is no_estimate and not judged with the reason, so the channel cannot
    pass on its other sections. A short stretch with only an unreliable estimate stays a short stretch
    (owner ruling of Task 1.8's fix round)."""
    segs = [_seg(0, 0.0, 20.0), _seg(1, 20.0, 20.0875, est=None, rel=False, within=False, blocking=[UNKNOWN]),
            _seg(2, 20.0875, 20.175, est=6.0, rel=False, within=False), _seg(3, 20.175, 40.0)]
    ch = _chan(segs, Z0_OK)
    verdict, _, failed, held = SI.channel_verdict(ch)
    assert verdict == SI.NOT_JUDGED and failed == []
    (h,) = held
    assert h["start_mm"] == 20.0 and UNKNOWN in h["reason"]
    acc = SI.channel_accuracy(ch)
    assert [s["start_mm"] for s in acc["short_stretches"]] == [20.0875]
    assert acc["no_estimate_length_mm"] == pytest.approx(0.0875, rel=1e-6, abs=0.0)
    assert acc["short_length_mm"] == pytest.approx(0.0875, rel=1e-6, abs=0.0)
    assert SI.extraction_verdict([_chan(segs)])[0] == SI.NOT_JUDGED          # no limit: nothing judged


def test_an_unknown_short_piece_on_a_board_holds_the_channel_not_judged(tmp_path, monkeypatch):
    """FA-1 with the M1 fix wave's probe A: the neighbour board passes 45..55 ohm. With the end cuts of
    its first split section refused by the solver, that section's variation is unknown and its halves
    (0.0875 mm, under the short-stretch length) are blocked: not judged with the reason (they were
    short stretches before the wave), never listed as short stretches, and said in the warnings. The
    refused cuts have the geometry of the uniform sections beside them (the same keys), so those are
    not extracted either: the channel-level rule alone is the test above."""
    from coppernicus.engine.si import extract as X
    path = _project(tmp_path, S.neighbour_board, [_channel(z0=Z0_OK)])
    seen = []
    real_extract = service.extract_channel

    def spy(*a, **k):
        seen.append(real_extract(*a, **k))
        return seen[-1]
    monkeypatch.setattr(service, "extract_channel", spy)
    assert _extract(path)["verdict"] == "pass"
    (ext,) = seen
    k = next(s.section for s in ext.segments if not s.uniform and s.depth >= 1)
    mine = [s for s in ext.segments if s.section == k]
    ends = {mine[0].cut_keys[0], mine[-1].cut_keys[2]}
    refused = []
    real_solve = X._solve_cut

    def solve(cut, settings, cache, key):
        if cut.key in ends:
            refused.append(cut.key)
            raise ValueError("refused by the test")
        return real_solve(cut, settings, cache, key)
    monkeypatch.setattr(X, "_solve_cut", solve)
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "fresh-cache"))     # nothing cached: solved
    doc = _extract(path, out_dir=tmp_path / "out2")
    assert refused, "the patched solver was reached (no cache hit)"
    (ch,) = doc["channels"]
    segs = [s for leg in ch["legs"] for s in leg["segments"]]
    unknown = [s for s in segs if any(b.startswith("variation along it not measured") for b in s["blocking"])]
    assert unknown and all(s["length_mm"] < SI.SHORT_STRETCH_MM for s in unknown)
    for s in unknown:
        assert (s["accuracy"], s["verdict"]) == ("no_estimate", "not_judged")
        assert "variation along it not measured" in s["verdict_reason"]
        assert "variation along it not measured" in s["accuracy_reason"]
    assert (doc["verdict"], ch["verdict"], cli._exit_for_si(doc)) == ("not_judged", "not_judged", 3)
    held = {n["start_mm"]: n["reason"] for n in doc["not_judged"]}
    assert all("variation along it not measured" in held[s["start_mm"]] for s in unknown)
    listed = {s["start_mm"] for s in ch["accuracy"]["short_stretches"]}
    assert not listed & {s["start_mm"] for s in unknown}
    for s in unknown:                                                  # said once in the warnings too
        assert any(f"{s['start_mm']:.4g}..{s['end_mm']:.4g} mm" in w and "no Z0 judged there" in w
                   for w in ch["warnings"])


GND_OK = {"net": "GND", "confirmed": True}


def _unlisted_board(line_layer, planes, pour_gap_mm=None):
    """U1.1 (0, 0) -> a 0.35 mm SIG track on ``line_layer`` -> U2.1 (40, 0), both pads on that layer;
    ``planes``: {layer id: net} of planes under the whole line; ``pour_gap_mm``: a SHLD pour on the
    line's own layer beside it, that far from the track's edge (coplanar)."""
    b = S.SyntheticBoard("unlisted", S.si_stackup())
    b.square_pad("U1", "1", "SIG", 0, 0, 0.6, layers=(line_layer,), value="DRIVER")
    b.square_pad("U2", "1", "SIG", 40, 0, 0.6, layers=(line_layer,), value="RECEIVER")
    b.track("SIG", line_layer, 0.35, (0, 0), (40, 0))
    for layer, net in planes.items():
        b.zone(net, layer, box(-5, -5, 45, 5))
    if pour_gap_mm is not None:
        y = 0.175 + pour_gap_mm
        b.zone("SHLD", line_layer, box(-5, y, 45, y + 3))
    return b.snapshot()


UNDER = [  # the probes of the M1 fix wave's report S, concern 1 (and the far side's mirror image)
    ("under the line", S.F, {S.IN1: "X", S.IN2: "GND"}, "In1.Cu", "F.Cu"),
    ("far side", S.IN2, {S.IN1: "X", S.B: "GND"}, "In1.Cu", "In2.Cu"),
    ("far side, mirror", S.IN2, {S.IN1: "GND", S.B: "X"}, "B.Cu", "In2.Cu"),
]


@pytest.mark.parametrize("net", ["SHLD", "VCC"])
@pytest.mark.parametrize("probe,line,planes,where,line_layer", UNDER, ids=[u[0] for u in UNDER])
def test_an_unlisted_net_under_the_line_on_the_next_layer_blocks_naming_net_and_layer(
        tmp_path, net, probe, line, planes, where, line_layer):
    """FS-1: copper of a net reference_nets does not list, under the line's projection on the copper
    layer next to the line's own (between the line and its confirmed reference, or on its far side),
    acts as a reference there (the extraction would hold it at 0 V): the channel blocks with
    si_not_confirmed naming the net and its layer, whatever the net is called."""
    planes = {lay: (net if n == "X" else n) for lay, n in planes.items()}
    path = _project(tmp_path, lambda: _unlisted_board(line, planes), [_channel(refs=[GND_OK], z0=Z0_OK)])
    with pytest.raises(ServiceError) as e:
        _extract(path)
    assert e.value.code == "si_not_confirmed"
    assert f"net {net} on {where}" in e.value.message and line_layer in e.value.message
    assert "acts as a reference" in e.value.message and "reference_nets" in e.value.message


def test_an_unlisted_net_entered_only_under_another_layer_blocks_too(tmp_path):
    """FS-1, per-layer form: SHLD entered (unconfirmed) under B.Cu only, its plane on In1.Cu under the
    F.Cu line: it has no entry for In1.Cu and is confirmed nowhere, so it blocks there (before the wave
    only the B.Cu entry's 'not used' warning was given)."""
    refs = {"In2.Cu": [GND_OK], "B.Cu": [{"net": "SHLD"}]}
    board = lambda: _unlisted_board(S.F, {S.IN1: "SHLD", S.IN2: "GND"})        # noqa: E731
    with pytest.raises(ServiceError) as e:
        _extract(_project(tmp_path, board, [_channel(refs=refs)]))
    assert e.value.code == "si_not_confirmed" and "net SHLD on In1.Cu" in e.value.message


def _gap_board(far_layer):
    """U1.1 -> SIG on F.Cu -> U2.1 (40 mm); In1.Cu: a GND plane with a gap across the line at x 15..25
    mm; ``far_layer``: a SHLD plane under the whole line."""
    b = S.SyntheticBoard("gap", S.si_stackup())
    b.square_pad("U1", "1", "SIG", 0, 0, 0.6, value="DRIVER")
    b.square_pad("U2", "1", "SIG", 40, 0, 0.6, value="RECEIVER")
    b.track("SIG", S.F, 0.35, (0, 0), (40, 0))
    b.zone("GND", S.IN1, box(-5, -5, 45, 5).difference(box(15, -5, 25, 5)))
    b.zone("SHLD", far_layer, box(-5, -5, 45, 5))
    return b.snapshot()


@pytest.mark.parametrize("far_layer,where", [(S.IN2, "In2.Cu"), (S.B, "B.Cu")], ids=["In2.Cu", "B.Cu"])
def test_an_unlisted_net_seen_through_a_gap_in_the_next_layer_blocks(tmp_path, far_layer, where):
    """FS-1 gap (Step D coordinator note): the unlisted-reference check uses, on each side of the line's
    layer, the first copper layer with copper under each stretch: an unlisted SHLD plane behind a gap
    in the In1.Cu GND plane lies under the line there, so the channel blocks naming SHLD and its layer."""
    path = _project(tmp_path, lambda: _gap_board(far_layer), [_channel(refs=[GND_OK], z0=Z0_OK)])
    with pytest.raises(ServiceError) as e:
        _extract(path)
    assert e.value.code == "si_not_confirmed"
    assert f"net SHLD on {where}" in e.value.message and "F.Cu (10 mm" in e.value.message


NEIGHBOURS = [
    ("far side, not adjacent", {S.IN1: "GND", S.IN2: "SHLD"}, None),
    ("far side, not adjacent, B.Cu", {S.IN1: "GND", S.B: "SHLD"}, None),
    ("coplanar 0.3 mm", {S.IN1: "GND"}, 0.3),
    ("coplanar 1.0 mm", {S.IN1: "GND"}, 1.0),
    ("coplanar 2.0 mm", {S.IN1: "GND"}, 2.0),
]


@pytest.mark.parametrize("case,planes,gap", NEIGHBOURS, ids=[n[0] for n in NEIGHBOURS])
def test_coplanar_or_non_adjacent_unlisted_copper_stays_a_neighbour(tmp_path, case, planes, gap):
    """FS-1: an unlisted net's copper on the line's own layer (coplanar), or on a far-side layer that is
    not next to the line's (behind the confirmed reference), is a neighbour as before: nothing blocks."""
    path = _project(tmp_path, lambda: _unlisted_board(S.F, planes, gap), [_channel(refs=[GND_OK])])
    (ch,) = _extract(path)["channels"]
    assert "error" not in ch and ch["legs"] and ch["legs"][0]["segments"]


# ---------------------------------------------------------------------- Step D fix wave (part S)

def test_z0_entries_cite_their_source_in_the_waveform_entries_form():
    """Review S M9: one schema for failed / not_judged. A Z0 entry carries ``source`` {kind user, key
    limits.z0_...}, ``limit_kind`` and ``verdict`` beside ``limit`` (the key name), ``limit_ohm`` and
    ``z_ohm`` (no bare ``value``: GC3); a held section with no one limit concerned cites every limit
    set; the si extract document keeps a unit in every key with such entries in it."""
    failed = SI.channel_verdict(_chan([_seg(0, 0.0, 40.0, z=44.0)], Z0_OK))[2]
    (f,) = failed
    assert f["source"] == {"kind": "user", "key": "limits.z0_min_ohm", "text": "user limits.z0_min_ohm"}
    assert (f["z_ohm"], f["limit"], f["limit_ohm"], f["limit_kind"], f["verdict"]) == (
        44.0, "z0_min_ohm", 45.0, "min", "fail")
    straddle = SI.channel_verdict(_chan([_seg(0, 0.0, 40.0, z=55.0, est=1.0)], Z0_OK))[3]
    assert (straddle[0]["limit"], straddle[0]["limit_ohm"], straddle[0]["limit_kind"]) == (
        "z0_max_ohm", 55.0, "max")
    held = SI.channel_verdict(_chan([_seg(0, 0.0, 40.0, est=None, rel=False, within=False)], Z0_OK))[3]
    (h,) = held
    assert h["limit"] is None and h["limit_ohm"] is None and h["z_ohm"] == 50.0
    assert h["source"]["key"] == "limits.z0_min_ohm, limits.z0_max_ohm" and h["verdict"] == "not_judged"
    assert not _unit_problems({"failed": failed, "not_judged": held + straddle})


def test_si_solve_writes_its_csv_and_html_only_to_their_own_file_types(tmp_path, capsys, monkeypatch):
    """Review S M10 (the review's probe: --csv onto the board and --html onto the project overwrote
    both, exit 0): --csv takes only a .csv file and --html only a .html or .htm file, checked before
    the solve, so the board and the project file (and an IBIS model) are never written."""
    path = _project(tmp_path, S.microstrip_board, [_solve_channel(limits={"delay_max_s": 1e-9})])
    board = tmp_path / "board.kipi.json"
    before = (board.read_bytes(), path.read_bytes())
    ran = []
    monkeypatch.setattr(service, "solve_si", lambda *a, **k: ran.append(1))
    for opt, target in (("--csv", board), ("--html", path), ("--csv", tmp_path / "m.ibs"),
                        ("--html", tmp_path / "r.csv")):
        rc, out = _cli(["si", "solve", str(path), "--json", opt, str(target)], capsys)
        err = json.loads(out)["error"]
        assert rc == 2 and err["code"] == "invalid_input" and opt in err["message"], (opt, target)
    assert ran == [] and (board.read_bytes(), path.read_bytes()) == before
