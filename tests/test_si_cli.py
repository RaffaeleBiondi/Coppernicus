"""SI Task 1.8 / 1.9: results, the service (``coppernicus.service.si``), the CLI ``coppernicus si
propose|extract`` and the SI examples.

Synthetic boards only (engine/synthetic.py), saved as plain ``.kipi.json`` snapshots; the
extraction cache is kept in a temp dir for every test (and every subprocess) by an autouse
fixture. Gates: the CLI's JSON shape and unit-keyed names, the exit codes (0 pass, 1 an
extraction above its target, 3 not judged, 2 an error), the same numbers from the service and
the CLI, and the examples' exit codes and byte-identical regeneration.
"""

from __future__ import annotations

import ast
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from coppernicus import cli
from coppernicus import signal_integrity as SI
from coppernicus.engine import synthetic as S
from coppernicus.project import Project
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
             confirm_ends=True):
    ch = {"name": name,
          "reference_nets": [{"net": "GND", "confirmed": True}] if refs is None else refs,
          "driver": {"pin": driver, **({"confirmed": True} if confirm_ends else {})},
          "receivers": [{"pin": r, **({"confirmed": True} if confirm_ends else {})} for r in receivers]}
    if series is not None:
        ch["series_parts"] = series
    if nets is not None:
        ch["nets"] = list(nets)
    return ch


R1_33 = {"R1": {"resistance_ohm": 33.0, "from_value": "33R", "confirmed": True}}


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
# not a number: everything else holding a number must name its unit.
UNIT_SUFFIXES = ("_mm", "_mm2", "_ohm", "_s", "_s_per_m", "_f", "_f_per_m", "_h", "_h_per_m", "_hz",
                 "_pct", "_v", "_mb", "_bytes", "_ohm_m", "_per_k", "_mm_per_mm")
UNITLESS = {"index", "depth", "leg", "next_kb", "eps_eff", "eps_r", "eps_r_fringe", "workers",
            "solves", "probes", "memory_hits", "disk_hits", "misses", "writes", "write_errors",
            "distinct_cuts", "legs", "sections", "cuts", "cached_cuts", "cuts_to_solve", "segments",
            "channels", "routes", "covered_fraction", "end_node", "node", "kb_limit", "max_window_factor",
            "max_subdivision_depth", "variation_share"}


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

TRUTH = [  # (within, blocking, reliable, estimate, at_limit, length) -> class
    (True, [], True, 0.2, False, 10.0, SI.WITHIN),
    (False, ["no reference"], False, None, False, 10.0, SI.NOT_JUDGED),
    (False, [], False, 3.0, False, 10.0, SI.NOT_JUDGED),                 # unreliable: never a bare number
    (False, [], True, 0.8, False, 10.0, SI.ABOVE),
    (False, [], True, 6.0, True, 0.05, SI.SHORT),                        # at the limit and short
    (False, [], True, 6.0, True, 0.5, SI.ABOVE),                         # at the limit, long (depth)
    (False, [], False, 6.0, True, 0.05, SI.NOT_JUDGED),                  # short but unreliable
    (False, ["coupling beyond the window"], True, 0.2, True, 0.05, SI.NOT_JUDGED),
]


@pytest.mark.parametrize("within,blocking,reliable,estimate,at_limit,length,expected", TRUTH)
def test_segment_accuracy_truth_table(within, blocking, reliable, estimate, at_limit, length, expected):
    cls, reason = SI.segment_accuracy(within_target=within, blocking=blocking, estimate_reliable=reliable,
                                      estimate_pct=estimate, target_pct=0.5, at_subdivision_limit=at_limit,
                                      length_mm=length, short_mm=0.1)
    assert cls == expected
    assert (reason == "") == (cls == SI.WITHIN)


def _seg(i, a, b, *, est=0.2, rel=True, within=True, at_limit=False, blocking=()):
    return SiSegment(index=i, start_mm=a, end_mm=b, layer="F.Cu", width_mm=0.35, uniform=not at_limit,
                     depth=0, z_ohm=50.0 if rel else None, delay_s_per_m=6e-9, eps_eff=3.3, c_f_per_m=1e-10,
                     l_h_per_m=3e-7, estimate_pct=est, estimate_reliable=rel, error_text="x",
                     variation_pct=None, within_target=within, at_subdivision_limit=at_limit,
                     window_mm=6.0, default_window_mm=6.0, blocking=list(blocking))


def _chan(segments):
    leg = SiLeg(index=0, net="N", start="U1.1", end="U2.1", track_length_mm=40.0, barrel_length_mm=0.0,
                unique=True, segments=segments)
    return SiChannelResult(name="C", nets=["N"], driver="U1.1", receivers=["U2.1"], legs=[leg],
                           target_pct=0.5, short_stretch_mm=0.1)


def test_channel_accuracy_is_length_weighted_in_four_buckets():
    ch = _chan([_seg(0, 0.0, 10.0), _seg(1, 10.0, 10.05, est=6.0, within=False, at_limit=True),
                _seg(2, 10.05, 20.0, est=None, rel=False, within=False, blocking=["no reference"]),
                _seg(3, 20.0, 40.0)])
    acc = SI.channel_accuracy(ch)
    assert acc["line_length_mm"] == pytest.approx(40.0, rel=REL)
    assert acc["within_target_length_mm"] == pytest.approx(30.0, rel=REL)
    assert acc["short_length_mm"] == pytest.approx(0.05, rel=1e-6)
    assert acc["not_judged_length_mm"] == pytest.approx(9.95, rel=1e-6)
    assert acc["above_target_length_mm"] == 0.0
    assert acc["within_target_pct"] == pytest.approx(75.0, rel=REL)
    assert [s["length_mm"] for s in acc["short_stretches"]] == [pytest.approx(0.05, rel=1e-6)]
    assert acc["short_stretches"][0]["estimate_pct"] == 6.0
    assert acc["verdict"] == "not_judged"


@pytest.mark.parametrize("segments,verdict,code", [
    ([_seg(0, 0, 40)], "pass", 0),
    ([_seg(0, 0, 39.95), _seg(1, 39.95, 40, est=6.0, within=False, at_limit=True)], "pass", 0),
    ([_seg(0, 0, 20), _seg(1, 20, 40, est=0.8, within=False)], "fail", 1),
    ([_seg(0, 0, 20), _seg(1, 20, 40, est=None, rel=False, within=False, blocking=["no reference"])],
     "not_judged", 3),
    ([_seg(0, 0, 10, est=0.8, within=False), _seg(1, 10, 40, est=None, rel=False, within=False)], "fail", 1),
])
def test_the_verdict_maps_to_the_cli_exit_code(segments, verdict, code):
    verdict_, note, failed, not_judged = SI.extraction_verdict([_chan(segments)])
    assert verdict_ == verdict
    assert cli._exit_for({"verdict": verdict_, "not_judged": not_judged}) == code
    assert note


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
def test_propose_errors_exit_2_with_code_and_hint(tmp_path, capsys, argv, code):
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

def test_extract_passes_within_the_target_and_fails_above_it(tmp_path, capsys):
    ok = _project(tmp_path, S.series_r_board, [_channel(series=R1_33)], name="ok")
    tight = _project(tmp_path, S.series_r_board, [_channel(series=R1_33)], target_pct=0.08, name="tight")
    code, out = _cli(["si", "extract", str(ok), "--workers", "1", "--out", str(tmp_path / "o1"), "--json"],
                     capsys)
    doc = json.loads(out)
    assert code == 0 and doc["verdict"] == "pass" and doc["failed"] == [] and doc["not_judged"] == []
    (ch,) = doc["channels"]
    assert ch["accuracy"]["within_target_pct"] == pytest.approx(100.0, rel=DOC)
    est = max(s["estimate_pct"] for leg in ch["legs"] for s in leg["segments"])
    assert 2 * est <= 0.5                                          # a margin of 2x under the target
    code, out = _cli(["si", "extract", str(tight), "--workers", "1", "--out", str(tmp_path / "o2"), "--json"],
                     capsys)
    doc = json.loads(out)
    assert code == 1 and doc["verdict"] == "fail"
    assert doc["failed"] and doc["failed"][0]["limit"] == "extraction_error_pct"
    assert min(s["estimate_pct"] for leg in doc["channels"][0]["legs"] for s in leg["segments"]) >= 2 * 0.08


def test_a_line_over_a_gap_in_its_plane_is_not_judged_exit_3(tmp_path, capsys):
    path = _project(tmp_path, S.no_reference_board, [_channel(name="DATA")])
    code, out = _cli(["si", "extract", str(path), "--workers", "1", "--out", str(tmp_path / "o"), "--json"],
                     capsys)
    doc = json.loads(out)
    assert code == 3 and doc["verdict"] == "not_judged"
    (ch,) = doc["channels"]
    acc = ch["accuracy"]
    assert acc["not_judged_length_mm"] == pytest.approx(10.0, rel=DOC)
    gap = [s for s in ch["legs"][0]["segments"] if s["z_ohm"] is None]
    assert len(gap) == 1 and gap[0]["start_mm"] == pytest.approx(15.0) and gap[0]["accuracy"] == "not_judged"
    assert "no reference" in gap[0]["reason"]
    kinds = [d["kind"] for d in ch["legs"][0]["discontinuities"]]
    assert "plane_split" in kinds
    assert not _unit_problems(doc), _unit_problems(doc)                # returns of the split


def test_short_stretches_at_the_subdivision_limit_are_listed_not_failures(tmp_path):
    doc = _extract(_project(tmp_path, S.stripline_board, [_channel(name="S")]))
    acc = doc["channels"][0]["accuracy"]
    assert acc["short_stretches"], "the antipad stretches"
    for s in acc["short_stretches"]:
        assert s["length_mm"] < 0.1 and s["estimate_pct"] > 0.5
    total = (acc["within_target_length_mm"] + acc["short_length_mm"] + acc["above_target_length_mm"]
             + acc["not_judged_length_mm"])
    assert total == pytest.approx(acc["line_length_mm"], rel=DOC)
    assert doc["verdict"] == "pass"
    assert not _unit_problems(doc), _unit_problems(doc)                # via, via_stub, reference_change


def test_a_through_via_channel_is_not_judged_by_one_short_stretch_without_a_reliable_estimate(tmp_path):
    """Pinned (an owner item of the report): F.Cu -> through via -> B.Cu. By the via one 0.08 mm
    stretch at the subdivision limit has a weak reference, so no reliable estimate: it is not
    judged (an unreliable estimate is never a bound), the channel exits 3; the other stretches by
    the via have reliable estimates above the target and are listed as short."""
    doc = _extract(_project(tmp_path, S.layer_change_board, [_channel(name="V")]))
    assert doc["verdict"] == "not_judged" and doc["failed"] == []
    assert cli._exit_for(doc) == 3
    acc = doc["channels"][0]["accuracy"]
    assert 0 < acc["not_judged_length_mm"] < 0.1 and acc["short_stretches"]
    assert all("no reliable estimate" in n["reason"] for n in doc["not_judged"])
    assert acc["within_target_pct"] > 98.0


# ---------------------------------------------------------------------- blocking (ruling 3)

def test_an_unconfirmed_reference_blocks_with_a_code_and_a_hint_before_anything_runs(tmp_path, capsys):
    path = _project(tmp_path, S.microstrip_board, [_channel(refs=[{"net": "GND"}])])
    with pytest.raises(ServiceError) as e:
        _extract(path)
    assert e.value.code == "si_not_confirmed"
    assert "GND" in e.value.message and "CLK" in e.value.message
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


def test_a_net_confirmed_on_one_layer_is_listed_not_blocking_on_another(tmp_path):
    refs = {"In1.Cu": [{"net": "GND", "confirmed": True}], "F.Cu": [{"net": "GND"}]}
    doc = _extract(_project(tmp_path, S.microstrip_board, [_channel(refs=refs)]))
    (ch,) = doc["channels"]
    assert any("GND on F.Cu" in w and "not used for this layer's reference verdict" in w
               for w in ch["warnings"])
    assert ch["reference_nets"] == {"In1.Cu": ["GND"], "F.Cu": []}


def test_blockers_of_every_channel_are_named_in_one_error(tmp_path):
    channels = [_channel(name="A", refs=[{"net": "GND"}]),
                _channel(name="B", refs=[{"net": "GND", "confirmed": True}, {"net": "+3V3"}])]
    with pytest.raises(ServiceError) as e:
        _extract(_project(tmp_path, S.microstrip_board, channels))
    assert "A:" in e.value.message and "B:" in e.value.message and "+3V3" in e.value.message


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
    assert line + regions == pytest.approx(65.0, rel=DOC)          # the net's copper, once
    assert ch["accuracy"]["line_length_mm"] == pytest.approx(line, rel=DOC)
    routes = {r["receiver"]: r for r in ch["routes"]}
    assert routes["U2.1"]["length_mm"] == pytest.approx(50.0, rel=DOC)
    assert routes["U3.1"]["length_mm"] == pytest.approx(35.0, rel=DOC)
    assert routes["U2.1"]["legs"][0] == routes["U3.1"]["legs"][0]   # one trunk
    assert routes["U2.1"]["joints"] == [""]                         # a branch point, no part
    branches = [m for m in routes["U2.1"]["markers"] if m["kind"] == "branch"]
    assert len(branches) == 1 and branches[0]["start_mm"] == pytest.approx(19.825)
    assert branches[0]["end_mm"] == pytest.approx(20.175)
    assert not _unit_problems(doc), _unit_problems(doc)                # the branch's arms


def test_a_series_part_joins_two_legs_on_the_route(tmp_path):
    doc = _extract(_project(tmp_path, S.series_r_board, [_channel(series=R1_33)]))
    (ch,) = doc["channels"]
    assert [leg["net"] for leg in ch["legs"]] == ["SIG_A", "SIG_B"]
    (route,) = ch["routes"]
    assert route["joints"] == ["R1"]
    part = [m for m in route["markers"] if m["kind"] == "series_part"]
    assert len(part) == 1 and part[0]["items"] == ["R1"] and part[0]["resistance_ohm"] == 33.0
    assert part[0]["start_mm"] == pytest.approx(ch["legs"][0]["track_length_mm"], rel=DOC)
    assert ch["series_parts"][0]["nets"] == ["SIG_A", "SIG_B"]


# ---------------------------------------------------------------------- documents and files

def test_the_document_has_its_shape_and_units_in_every_key(tmp_path):
    doc = _extract(_project(tmp_path, S.series_r_board, [_channel(series=R1_33)]))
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
            "window_mm", "accuracy"} <= set(seg)
    assert all(isinstance(a, str) for a in doc["assumptions"]) and doc["assumptions"]


def test_files_csv_png_and_summary_are_written(tmp_path):
    doc = _extract(_project(tmp_path, S.series_r_board, [_channel(series=R1_33)]))
    ch = doc["channels"][0]
    csv_path, png_path = Path(ch["csv_file"]), Path(ch["png_file"])
    assert (csv_path.name, png_path.name) == ("p.coppernicus_CLK_si.csv", "p.coppernicus_CLK_si_z0.png")
    rows = csv_path.read_text(encoding="utf-8").splitlines()
    header = rows[0].split(",")
    assert {"route", "kind", "start_mm", "end_mm", "length_mm", "z_ohm", "estimate_pct",
            "accuracy"} <= set(header)
    assert any(",segment," in r for r in rows[1:]) and any(",series_part," in r for r in rows[1:])
    assert png_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    summary = json.loads(Path(doc["summary_file"]).read_text(encoding="utf-8"))
    assert summary == doc


def test_same_numbers_from_the_service_and_the_cli(tmp_path, capsys):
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
    path = _project(tmp_path, S.series_r_board, [_channel(series=R1_33)])
    code, out = _cli(["si", "extract", str(path), "--workers", "1", "--out", str(tmp_path / "o")], capsys)
    assert code == 0
    assert "U1.1 → U2.1" in out and "R1" in out and "within the 0.5 % target" in out
    assert "Verdict: pass" in out


def test_estimate_counts_cuts_and_the_cache(tmp_path):
    path = _project(tmp_path, S.series_r_board, [_channel(series=R1_33)])
    est = service.si_extract_estimate(path)
    (ch,) = est["channels"]
    assert ch["legs"] == 2 and ch["distinct_cuts"] >= 1 and ch["cuts_to_solve"] == ch["distinct_cuts"]
    assert ch["text"]
    _extract(path)
    (again,) = service.si_extract_estimate(path)["channels"]
    assert again["cached_cuts"] == again["distinct_cuts"] and again["cuts_to_solve"] == 0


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
    assert service._workers(4)[0] == 4 and service._workers(64)[0] == 10
    monkeypatch.setattr(bootstrap_triangle, "frozen", lambda: True)
    n, policy = service._workers(4)
    assert n == 1 and "packaged app" in policy
    doc = _extract(_project(tmp_path, S.microstrip_board, [_channel()]), workers=4)
    assert doc["settings"]["workers"] == 1
    with pytest.raises(ServiceError) as e:
        service._workers(0)
    assert e.value.code == "invalid_input"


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
    doc = _extract(_project_on(board, [_channel()]))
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
def test_the_si_examples_exit_as_designed(tmp_path, capsys, name, code, verdict):
    path = SI_EXAMPLES / f"{name}.coppernicus.yml"
    rc, out = _cli(["si", "extract", str(path), "--workers", "1", "--out", str(tmp_path), "--json"], capsys)
    doc = json.loads(out)
    assert (rc, doc["verdict"]) == (code, verdict)
    target = doc["accuracy"]["extraction_target_pct"]
    est = [s["estimate_pct"] for ch in doc["channels"] for leg in ch["legs"] for s in leg["segments"]]
    if verdict == "pass":
        assert max(est) * 2 <= target
    else:
        assert min(est) >= 2 * target
    assert not list(SI_EXAMPLES.glob("*.png")) and not list(SI_EXAMPLES.glob("*.csv"))   # nothing beside


def test_the_si_example_board_proposes_its_channel():
    board = Project.load(SI_EXAMPLES / "si-relaxed.coppernicus.yml").board_path()
    doc = service.si_propose_channel(board, driver="U1.1")
    assert doc["nets"] == ["CLK_DRV", "CLK"] and not doc["blocked"] and not doc["ambiguous"]
    saved = yaml.safe_load((SI_EXAMPLES / "si-relaxed.coppernicus.yml").read_text(encoding="utf-8"))
    entry = saved["si"]["channels"][0]
    assert entry["series_parts"]["R1"]["resistance_ohm"] == doc["series_parts"][0]["resistance_ohm"]
    assert math.isclose(doc["references"][1]["nets"][0]["overlap_length_mm"], 39.0, rel_tol=1e-9)
