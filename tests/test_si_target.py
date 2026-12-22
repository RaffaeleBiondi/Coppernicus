"""SI accuracy target and speed (0.6.x Task 3.2): the build takes the service's extraction (no second pass),
the loss estimate from each segment's own extraction, the target level's rise-time cells and their stated
error. Synthetic boards only."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import test_si_service as T
from si_target_cases import (
    ENDS,
    cell_truth,
    extract,
    full_windows,
    measured_pct,
    one_end_cases,
    situation_cases,
    tight_cases,
    waveform_terms,
)
from test_si_service_inmemory import _stripped

from coppernicus.engine import meshing
from coppernicus.engine import synthetic as S
from coppernicus.engine.si import build as B

pytestmark = pytest.mark.skipif("rust" not in meshing.available(), reason="needs the rust mesher")


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))


#: Processes for the solves of the coverage tests (the results do not depend on it).
WORKERS = max(1, min(4, (os.cpu_count() or 1) - 1))


@pytest.fixture(scope="module")
def _solved_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("si-solved")


@pytest.fixture
def solved(_cache_in_tmp, _solved_dir, monkeypatch):
    """The extraction cache of every test that asks for it (its folder, and the service's cache): the file's
    boards are few, so a cut one test solved is read by the next. Not for a test that counts solves, needs a
    cold cache, or makes a solve itself give something else (that would be stored)."""
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(_solved_dir))
    return _solved_dir


# ---------------------------------------------------------------- fix 3: no second extraction pass

@pytest.mark.parametrize("board,own", [(S.microstrip_board, 0), (S.stub_board, 1)],
                         ids=["line", "stub"])
def test_the_build_takes_the_service_s_extraction_and_the_document_is_the_same(board, own, tmp_path, solved,
                                                                               monkeypatch):
    """si solve extracts each leg once: the build takes the service's extraction of every path it shares
    (an arm the service does not walk, the stub, is extracted by the build as before), and the document is
    the one of a build that extracts every path itself (warm cache on both sides)."""
    path = T._project(tmp_path, [T._line_channel()], board=board)
    T._solve(path, out_dir=tmp_path / "warm")                     # every cut in the cache
    calls = []
    original = B.extract_channel

    def counted(*a, **k):
        calls.append(a[2])
        return original(*a, **k)
    monkeypatch.setattr(B, "extract_channel", counted)
    reused = T._solve(path, out_dir=tmp_path / "reused")
    assert len(calls) == own
    monkeypatch.setattr(B, "extraction_key", lambda *a, **k: object())      # never found: a second pass
    calls.clear()
    again = T._solve(path, out_dir=tmp_path / "again")
    assert len(calls) == own + 1
    assert _stripped(reused) == _stripped(again)


# ---------------------------------------------------------------- fix 2: the loss estimate, cached and pooled

def test_the_loss_stand_in_is_the_in_place_re_extraction_s_numbers(tmp_path):
    """A merged segment whose extraction is another section's cut: its loss estimate takes the section's cut
    extracted at full accuracy through the cache (extract_cuts), read with the matrices' estimate, which
    gives the numbers the in-place re-extraction of the section's cross-section gave (field by field)."""
    import dataclasses

    import test_si_sections_batch as TB

    from coppernicus.engine.si import extract as X
    from coppernicus.engine.si import loss as LS
    from coppernicus.engine.si.xsection import ROLE_SIGNAL
    board, g, na, nb, materials = TB._setup(S.neighbour_board, "SIG", TB.U, None)
    cache = X.ExtractionCache(tmp_path / "cache")
    settings = X.ExtractorSettings(quick=True)
    ex = X.extract_channel(board, g, g.path(na, nb), TB.REFS, materials, settings=settings, cache=cache)
    found = 0
    for seg in ex.segments:
        cut = ex.sections.sections[seg.section].cut
        xs = X.cut_cross_section(cut, settings).section
        if tuple(seg.extraction.names) == tuple(c.name for c in xs.conductors if c.role == ROLE_SIGNAL):
            continue
        found += 1
        old = LS.loss_estimate(xs, materials, t_r_s=125e-12, temp_c=20.0, control=settings.control)
        e = X.extract_cuts([cut], X.full_level_settings(settings), cache=cache).extractions[cut.key]
        e = dataclasses.replace(e, estimate_pct=e.matrix_estimate_pct,
                                estimate_reliable=e.matrix_estimate_reliable)
        new = LS.loss_estimate(xs, materials, t_r_s=125e-12, temp_c=20.0, extraction=e)
        assert repr(new) == repr(old)
    assert found


def test_the_loss_estimate_never_re_extracts_in_place_and_a_rerun_solves_nothing(tmp_path, monkeypatch):
    """si solve (quick) on the board with a merged segment of another section's cut: no loss estimate
    extracts its section in place (every stand-in comes from extract_cuts, cached), and a second run reads
    every one from the cache (no solve)."""
    from coppernicus.engine.si import extract as X
    from coppernicus.engine.si import loss as LS
    original, batches = LS.loss_estimate, []

    def no_in_place(section, stackup, **kw):
        assert kw.get("extraction") is not None, "an in-place re-extraction"
        return original(section, stackup, **kw)
    monkeypatch.setattr(LS, "loss_estimate", no_in_place)
    extract_cuts = X.extract_cuts

    def counted(cuts, *a, **k):
        out = extract_cuts(cuts, *a, **k)
        batches.append(out.counts["solves"])
        return out
    monkeypatch.setattr(X, "extract_cuts", counted)
    ch = T._line_channel()
    ch["reference_nets"] = {name: [{"net": "GND", "confirmed": True}]
                            for name in (c.name for c in S.neighbour_board().stackup.copper)}
    path = T._project(tmp_path, [ch], board=S.neighbour_board)
    first = T._solve(path, quick=True, out_dir=tmp_path / "a")
    second = T._solve(path, quick=True, out_dir=tmp_path / "b")
    assert batches[0] >= 1 and batches[1] == 0
    assert first["channels"][0]["loss"] == second["channels"][0]["loss"]


# ---------------------------------------------------------------- the accuracy target: settings and surfaces

def test_the_target_is_5_and_its_own_level():
    """ExtractorSettings and the service take target 5 only, never with quick or super quick; the target is
    not in the solve key (its solves are the 8h and quick entries every level shares)."""
    from coppernicus.engine.si import extract as X
    from coppernicus.service import ServiceError
    from coppernicus.service import si as service
    assert X.ExtractorSettings(target_pct=5).solve_key() == X.ExtractorSettings().solve_key()
    for bad in (dict(target_pct=2.0), dict(target_pct=True), dict(target_pct=5, quick=True),
                dict(target_pct=5, super_quick=True)):
        with pytest.raises(ValueError):
            X.ExtractorSettings(**bad)
    for args in ((False, False, 2.0), (True, False, 5.0), (False, True, 5.0)):
        with pytest.raises(ServiceError):
            service.check_level(*args)


def test_the_target_round_trips_in_the_project_and_is_the_default_level(tmp_path):
    """si.options.target_pct: 5 is read, written back and omitted when not set; a run that asks no level takes
    it, a run asking quick or super quick takes that level; 2 is refused with a hint."""
    from coppernicus.project import Project
    from coppernicus.service import si as service
    path = T._project(tmp_path, [T._line_channel()], extra={})
    p = Project.load(path)
    assert p.si.options.target_pct is None and "options" not in (p.to_dict().get("si") or {})
    data = p.to_dict()
    data["si"]["options"] = {"target_pct": 5}
    q = Project.from_dict(data, path)
    assert q.si.options.target_pct == 5.0 and q.to_dict()["si"]["options"] == {"target_pct": 5.0}
    assert service.project_settings(q).target_pct == 5.0
    assert service.project_settings(q, quick=True).target_pct is None
    assert service.extraction_mode(q)["mode"] == "target"
    data["si"]["options"] = {"target_pct": 2}
    with pytest.raises(ValueError, match="not built yet"):
        Project.from_dict(data, path)


def test_target_flag_on_the_command_line(capsys):
    """--target on si extract, solve, sweep and export; not with --quick or --super-quick."""
    from coppernicus import cli
    ap = cli.build_parser()
    for cmd in ("extract", "solve", "sweep"):
        assert ap.parse_args(["si", cmd, "p.coppernicus.yml", "--target", "5"]).target == 5.0
        assert ap.parse_args(["si", cmd, "p.coppernicus.yml"]).target is None
        for other in ("--quick", "--super-quick"):
            with pytest.raises(SystemExit):
                ap.parse_args(["si", cmd, "p.coppernicus.yml", "--target", "5", other])
    export = ap.parse_args(["si", "export", "p.coppernicus.yml", "--spice", "x.cir", "--target", "5"])
    assert export.target == 5
    capsys.readouterr()


def test_without_an_edge_the_target_runs_the_quick_level_and_says_so(solved):
    """D3: an accuracy target with no edge time is never given a default edge: the quick level runs (its
    sections the quick run's, judged against the target) and the result says so."""
    import test_si_sections_batch as TB

    from coppernicus.engine.si import extract as X
    board, g, na, nb, materials = TB._setup(S.layer_change_board, "SIG", TB.U, None)
    cache = X.ExtractionCache(solved)
    path = g.path(na, nb)
    quick = X.extract_channel(board, g, path, TB.REFS, materials, settings=X.ExtractorSettings(quick=True),
                              cache=cache)
    fell = X.extract_channel(board, g, path, TB.REFS, materials, settings=X.ExtractorSettings(target_pct=5),
                             cache=cache)
    assert fell.settings.quick and fell.target["fallback"] == X.target_fallback_text(5.0)
    assert fell.target["fallback"] in fell.warnings and "no edge was assumed" in fell.target["fallback"]
    assert [(s.start_mm, s.end_mm, s.extraction.z_line_ohm, s.estimate_pct) for s in fell.segments] == \
        [(s.start_mm, s.end_mm, s.extraction.z_line_ohm, s.estimate_pct) for s in quick.segments]
    assert all(s.cell is None for s in fell.segments)


def test_a_channel_without_an_edge_says_so_in_the_document(tmp_path, solved, monkeypatch):
    """si extract with the target: a channel whose edge cannot be read runs the quick level, its ``target``
    entry carries the fallback and why, no waveform term and no t_r."""
    from coppernicus.service import si as service
    monkeypatch.setattr(service, "channel_edge_s", lambda *a: (None, "no edge here"))
    path = T._project(tmp_path, [T._line_channel()])
    doc = service.si_extract(path, target_pct=5, out_dir=tmp_path / "out", material_ranges=False)
    t = doc["channels"][0]["target"]
    assert t["fallback"] and t["t_r_s"] is None and t["waveform_bound_pct_of_swing"] is None
    assert t["t_r_source"] == "no edge here"
    assert any("no edge was assumed" in w for w in doc["warnings"])
    assert doc["extraction_mode"]["mode"] == "target"
    # step 3 review M1: what the quick level ran with: its warning, each section flagged quick, its merge
    # settings; M6: the estimate counts the quick level's cuts and says why
    from coppernicus.engine.si.extract import QUICK_MERGE_TOL_PCT, QUICK_TEXT
    ch = doc["channels"][0]
    assert any(w.startswith(QUICK_TEXT) for w in ch["warnings"])
    segs = [s for leg in ch["legs"] for s in leg["segments"]]
    assert segs and all(s.get("quick") for s in segs)
    assert t["fallback_settings"]["quick_merge_tolerance_pct"] == QUICK_MERGE_TOL_PCT
    assert t["fallback_settings"]["quick_error_pct"] == 5
    est = service.si_extract_estimate(path, target_pct=5)["channels"][0]
    quick = service.si_extract_estimate(path, quick=True)["channels"][0]
    assert est["text"].startswith("accuracy target without an edge time, so the quick level: ")
    assert (est["distinct_cuts"], est["cuts_to_solve"]) == (quick["distinct_cuts"], quick["cuts_to_solve"])


UNITLESS_TARGET = {"max_delay_fraction_of_t_r", "delay_over_t_r", "calibration_ratio_z",
                   "calibration_ratio_delay"}


def test_the_target_on_the_examples_gives_full_s_verdicts_and_judges_each_cell_s_band(tmp_path, solved):
    """The SI examples solved at the target and at the full level: the same channel verdicts and the same
    Z0 verdict per section; each cell's Z0 verdict is its average ± its stated error against the limits
    (D4); the document carries the target (t_r from the driver's edge, the rule, the waveform term) and each
    cell (the unit in every key)."""
    import test_si_service as TS

    from coppernicus.signal_integrity import segment_verdict
    examples = Path(__file__).resolve().parents[1] / "examples" / "si"
    for name in ("si-line", "si-tight", "si-relaxed"):
        project = examples / f"{name}.coppernicus.yml"
        full = T.service.solve_si(project, out_dir=tmp_path / name / "full")
        tgt = T.service.solve_si(project, out_dir=tmp_path / name / "target", target_pct=5)
        mode = tgt["extraction_mode"]
        assert mode["mode"] == "target" and "rise-time cells" in mode["text"]
        assert tgt["verdict"] == full["verdict"]
        for cf, ct in zip(full["channels"], tgt["channels"]):
            assert ct["verdict"] == cf["verdict"]
            xt = ct["extraction"]
            assert xt["target"]["t_r_s"] == pytest.approx(1e-10 / 0.8) and xt["target"]["fallback"] is None
            sf = [s for leg in cf["extraction"]["legs"] for s in leg["segments"]]
            st = [s for leg in xt["legs"] for s in leg["segments"]]
            assert [s["verdict"] for s in st] == [s["verdict"] for s in sf]
            lo, hi = xt["z0_limits"]["z0_min_ohm"], xt["z0_limits"]["z0_max_ohm"]
            for s in st:
                assert "cell" in s and s["cell"]["pieces_count"] >= 1
                v, _, _ = segment_verdict(short=s["length_mm"] < 0.1, blocking=s["blocking"],
                                          estimate_reliable=s["estimate_reliable"],
                                          estimate_pct=s["estimate_pct"], z_ohm=s["z_ohm"], z0_min_ohm=lo,
                                          z0_max_ohm=hi)
                assert s["verdict"] == v
            for c in ct["corners"].values():
                assert (c["accuracy"]["segmentation_err_pct_of_swing"]
                        >= xt["target"]["waveform_bound_pct_of_swing"])
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(TS, "SOLVE_UNITLESS", TS.SOLVE_UNITLESS | UNITLESS_TARGET)
            assert TS._unit_problems({k: v for k, v in tgt.items() if k != "mesher"}) == []


# ---------------------------------------------------------------- the coverage of the stated errors

@pytest.mark.parametrize("name", ["stripline", "layer_change", "arc_edge", "unequal_windows"])
def test_each_cell_s_stated_error_covers_the_full_level_and_its_term_covers_the_waveform(solved, name):
    """D2, on synthetic coverage boards: each cell's stated error is never below its measured error against
    the full level (its sections' L and C over the cell), and the waveform term si solve states is never
    below the largest difference between the pieces' profile and the cells' (lossless, drivers of 5 to
    100 ohm, reactive ends, a stub, a clock). Every synthetic board: tools/bench/si_target_coverage.py."""
    import test_si_sections_batch as TB

    from coppernicus.engine.si import extract as X
    (make, net, ends, refs, thick), = [b[1:] for b in TB.BOARDS if b[0] == name]
    board, g, na, nb, materials = TB._setup(make, net, ends, thick)
    path = g.path(na, nb)
    cache = X.ExtractionCache(solved)
    full = X.extract_channel(board, g, path, refs, materials, cache=cache, workers=WORKERS)
    compared = 0
    for t_r in (0.3e-9, 1e-9):
        ex = X.extract_channel(board, g, path, refs, materials, settings=X.ExtractorSettings(target_pct=5.0),
                               cache=cache, t_r_s=t_r, workers=WORKERS)
        assert ex.target["fallback"] is None
        assert all((s.cell is None) == (s.extraction is None or s.extraction.z_line_ohm is None)
                   for s in ex.segments)            # a cell without a value (no reference) states nothing
        for s in ex.segments:
            if not s.estimate_reliable:
                continue
            truth = cell_truth(full.segments, s.start_mm, s.end_mm)
            if truth is None:
                continue
            e = s.extraction
            actual = 100 * max(abs(e.z_line_ohm / truth[0] - 1), abs(e.delay_s_per_m / truth[1] - 1))
            assert actual <= s.estimate_pct, (t_r, s.start_mm, s.end_mm, actual, s.estimate_pct)
            c = s.cell
            if c.pieces > 1:                   # D4: the pieces' extremes shown, never judged
                assert c.extremes and "not judged" in s.error_text
                assert c.to_dict()["extremes_not_judged"][0]["z_ohm"] == c.extremes[0][0]
            assert s.estimate_pct == pytest.approx(c.rep_pct + c.calibration_pct + c.noise_pct
                                                   + c.variation_pct + c.relevance_pct)
            compared += 1
        profile = ex.target["profile"]
        if len(profile) > 1:
            for what, end in ENDS.items():
                dv, stated, _ = waveform_terms(ex.target, t_r, end)
                assert dv <= stated + 1e-9, (t_r, what, dv, stated)
    assert compared


@pytest.mark.parametrize("name", ["fingers_steep", "holes_beside", "notches"])
def test_the_cells_calibrated_by_their_situation_state_at_least_their_measured_error(solved, name):
    """0.6.1 follow-up: more evidence for the situation calibration (short cells between long ones; every
    board is in tools/bench/si_target_coverage.py)."""
    from coppernicus.engine.si import extract as X
    case = situation_cases()[name]
    cache = X.ExtractionCache(solved)
    full = extract(case, cache, workers=WORKERS)
    ex = extract(case, cache, X.ExtractorSettings(target_pct=5.0), WORKERS, t_r_s=0.3e-9)
    mine = [s for s in ex.segments if s.cell is not None and s.cell.calibration.startswith("its situation")]
    assert len(mine) >= 2 and ex.counts["cells_by_situation"] == len(mine)
    for s in ex.segments:
        assert s.estimate_reliable and measured_pct(full, s) <= s.estimate_pct, (s.start_mm, s.end_mm)


@pytest.mark.parametrize("name", ["tight_0.05", "tight_0.09", "tight_one_side_0.05", "pinch_0.05"])
def test_a_short_cell_beside_closer_copper_than_its_situation_s_is_solved(solved, name):
    """0.6.1 gave such a cell the calibration of cells with other copper near them: it could state less than
    its error (3.4 % stated, 5.5 % measured beside 0.05 mm gaps), and so pass a Z0 limit the full level fails
    (z0_max_ohm 40.45 with a line of 40.55 ohm)."""
    from coppernicus.engine.si import extract as X
    from coppernicus.signal_integrity import segment_verdict
    case, cache = tight_cases()[name], X.ExtractionCache(solved)
    full = extract(case, cache, workers=WORKERS)
    ex = extract(case, cache, X.ExtractorSettings(target_pct=5.0), WORKERS, t_r_s=1.3e-9)
    assert ex.counts["cells_unlike_situation"] >= 1
    for s in ex.segments:
        assert s.estimate_reliable and measured_pct(full, s) <= s.estimate_pct, (s.start_mm, s.end_mm)
    if name == "tight_0.09":
        s = max(ex.segments, key=lambda s: s.end_mm - s.start_mm)
        true = cell_truth(full.segments, s.start_mm, s.end_mm)[0]
        assert 40.5 < true < 40.6
        verdict, _, _ = segment_verdict(short=False, blocking=s.blocking, estimate_reliable=True,
                                        estimate_pct=s.estimate_pct, z_ohm=s.extraction.z_line_ohm,
                                        z0_min_ohm=None, z0_max_ohm=40.45)
        assert verdict != "pass"


# ---------------------------------------------------------------- the cells' waveform term on the circuit

def _random_target(rng, t_r, z0=50.0, spread=0.05, cells=5, per=4):
    """An extraction's ``target`` of a random line: cells of ``per`` pieces, at most 0.1 t_r long."""
    import numpy as np
    n = cells * per
    x = np.r_[0.0, np.cumsum(rng.dirichlet(np.ones(n)) * 0.08 * cells * t_r / 6e-9 * 1e3)]
    profile = tuple((i // per, x[i], x[i + 1], z0 * float(np.exp(spread * rng.standard_normal())), 6e-9)
                    for i in range(n))
    return {"profile": profile, "profile_variation_pct": (0.0,) * n, "waveform_bound_pct_of_swing": 0.0}


def test_the_computed_waveform_change_is_the_chain_matrices():
    """segmentation.cells_change against an independent computation of the same change (chain matrices on the
    sampled stimulus) with every kind of end: within 4 %, so twice it
    (MARGIN, what si solve states) covers the change. No help from 2·B: the target here states none."""
    import numpy as np

    from coppernicus.engine.si import segmentation as sg
    rng = np.random.default_rng(3)
    for t_r in (0.3e-9, 3e-9):
        target = _random_target(rng, t_r)
        for what, end in ENDS.items():
            dv, stated, _ = waveform_terms(target, t_r, end)
            assert stated / sg.MARGIN == pytest.approx(dv, rel=0.04), (t_r, what)


@pytest.mark.parametrize("corner", ["typ", "max"])
def test_the_waveform_change_of_an_ibis_driver_covers_the_transient_s(corner):
    """The same channel run through the transient with its cells and with their pieces: the synthetic IBIS
    driver (switched tables, C_comp, package) into a line and a capacitance. The linear stand-in's change is
    not below the transient's own, and is used twice over."""
    import numpy as np
    from si_refs import ibis_truth as it

    from coppernicus.engine.si import segmentation as sg
    from coppernicus.engine.si import transient as tr
    from coppernicus.engine.si.circuit import GROUND, Capacitor, Resistor, TLine, assemble
    from coppernicus.engine.si.ibis.driver import ibis_driver, package_for_pin
    from coppernicus.engine.si.ibis.parser import index_ibis_file
    index = index_ibis_file(it.DATA_DIR / it.IBS_FILE_NAME)
    model = index.parse_model(it.MODEL_WAVEFORMS)
    package = package_for_pin(index.components[0], "A2", corner)
    edges = [(0.1e-9, "rising"), (6e-9, "falling")]
    drive = ibis_driver("U1", "pin", model, corner, edges, package=package).subcircuit
    pieces = {"line:0.0": ((0.5, 1.12), (0.5, 0.9)), "line:1.0": ((0.5, 0.92), (0.5, 1.1))}
    whole = [TLine("line:0.0", "a", "b", 50.0, 60e-12), TLine("line:1.0", "b", "far", 50.0, 60e-12)]
    cut = [TLine(f"{e.name}.{k}", (e.p1, f"{e.name}~")[k], (f"{e.name}~", e.p2)[k], e.z0_ohm * z,
                 e.delay_s * share) for e in whole for k, (share, z) in enumerate(pieces[e.name])]
    others = [Resistor("rs", "pin", "a", 1.0), Capacitor("cl", "far", GROUND, 3e-12)]
    nodes = ["pin", "a", "b", "far"]
    one = assemble(nodes, [drive, *others, *whole], ["pin", "far"])
    other = assemble(nodes + [f"{e.name}~" for e in whole], [drive, *others, *cut], ["pin", "far"])
    runs = [tr.simulate(c, 6e-12, 12e-9).node_voltages_v for c in (one, other)]
    native = max(float(np.abs(runs[0][n] - runs[1][n]).max()) for n in ("pin", "far"))
    swing = max(e.wave.level for e in one.elements if type(e).__name__ == "VoltageSource")
    t_r = min(it.MODELS[it.MODEL_WAVEFORMS].ramp(e, corner).dt_s for e in it.EDGES) / 0.6
    change = sg.cells_change(one, [pieces], ("pin", "far"), t_r_s=t_r, stop_s=12e-9,
                             steps=[(0.1e-9, 1.0), (6e-9, -1.0)])
    assert native > 1e-3 * swing                       # the pieces do change the waveform
    assert native <= change * swing <= 6.0 * native


def test_a_change_that_cannot_be_computed_is_stated_as_the_whole_swing(monkeypatch):
    """No number comes out, and none is made up."""
    import math
    import types

    from coppernicus.engine.si import segmentation as sg
    from coppernicus.engine.si.circuit import Pwl
    from coppernicus.service import si as service
    monkeypatch.setattr(sg, "cells_change", lambda *a, **k: math.nan)
    view = types.SimpleNamespace(
        segmentation_pct_of_swing=0.1, line_pieces=({"line:0.0": ((0.5, 1.1), (0.5, 0.9))},), t_r_s=1e-9,
        window_stop_s=2e-8, stimulus=types.SimpleNamespace(pwl=Pwl((0.0, 1e-9), (0.0, 1.0))),
        built=types.SimpleNamespace(circuit=None, probes={"U2.1": "x"}))
    stated, warnings = service._cells_waveform(view, None)
    assert stated == 100.0 and "could not be computed" in warnings[0]


def test_a_low_ohm_driver_s_solve_states_and_budgets_what_its_cells_change(tmp_path, solved, monkeypatch):
    """si solve at a target: the corner's stated term is the change on its own circuit, not 2·B alone, and
    the time step's budget is what is left of the waveform budget after it."""
    from coppernicus.engine.si import segmentation as sg
    from coppernicus.engine.si import solve as so
    from coppernicus.service import si as service
    monkeypatch.setattr(sg, "cells_change", lambda *a, **k: 0.001)        # 0.1 % of the swing
    seen = []
    real = so.accept_transient
    monkeypatch.setattr(so, "accept_transient", lambda *a, **k: (seen.append(k), real(*a, **k))[1])
    monkeypatch.setattr(service, "_line_pieces", lambda *a: ({"line": ((0.5, 1.1), (0.5, 0.9))},))
    project = Path(__file__).resolve().parents[1] / "examples" / "si" / "si-line.coppernicus.yml"
    doc = service.solve_si(project, out_dir=tmp_path, target_pct=5)
    a = doc["channels"][0]["corners"]["nominal"]["accuracy"]
    term = a["segmentation_err_pct_of_swing"]
    assert term == pytest.approx(max(100.0 * sg.MARGIN * 0.001,
                                     doc["channels"][0]["extraction"]["target"]["waveform_bound_pct_of_swing"]))
    assert seen[0]["waveform_error_pct_of_swing"] == pytest.approx(1.0 - term)


def test_a_cell_is_split_around_a_representative_without_a_reliable_estimate(solved, monkeypatch):
    """Owner decision 2026-12-16: one representative whose quick solve has no reliable estimate is a cell of
    its own, not judged; the rest of its cell is split around it, takes representatives of its own and is
    judged (only that piece's length is lost)."""
    import dataclasses

    import test_si_sections_batch as TB

    from coppernicus.engine.si import extract as X
    (make, net, ends, refs, thick), = [b[1:] for b in TB.BOARDS if b[0] == "stripline"]
    board, g, na, nb, materials = TB._setup(make, net, ends, thick)
    path = g.path(na, nb)
    cache = X.ExtractionCache(solved)
    settings = X.ExtractorSettings(target_pct=5.0)
    first = X.extract_channel(board, g, path, refs, materials, settings=settings, cache=cache, t_r_s=0.3e-9)
    long = max((s for s in first.segments if s.cell is not None and len(s.cell.reps) == X.CELL_REPS
                and s.cell.pieces > X.CELL_REPS and s.estimate_reliable), key=lambda s: s.cell.pieces)
    bad_key = long.cut_keys[1]                           # its median representative's cut
    real = X._Batch.get

    def get(self, cut):
        e = real(self, cut)
        return dataclasses.replace(e, estimate_reliable=False) if e is not None and cut.key == bad_key else e
    monkeypatch.setattr(X._Batch, "get", get)
    again = X.extract_channel(board, g, path, refs, materials, settings=settings, cache=cache, t_r_s=0.3e-9)
    inside = [s for s in again.segments
              if s.start_mm >= long.start_mm - 1e-9 and s.end_mm <= long.end_mm + 1e-9]
    lost = [s for s in inside if not s.estimate_reliable]
    assert len(inside) >= 3 and len(lost) == 1 and lost[0].cell.pieces == 1
    assert again.counts["cells_split"] >= 2
    assert all(s.estimate_reliable for s in inside if s is not lost[0])


def test_the_target_through_sweep_export_estimate_and_the_project_key(tmp_path, solved):
    """si sweep, si export and the extraction estimate run at the target; a project with
    si.options.target_pct and no level asked runs the target too."""
    import json

    import test_si_sweep as TW
    import yaml
    path = TW._r_project(tmp_path)
    doc = T.service.solve_si(path, sweep=["series_r_ohm"], target_pct=5, out_dir=tmp_path / "sweep")
    assert doc["extraction_mode"]["mode"] == "target" and len(doc["runs"]) == 1 + len(TW.R_VALUES)
    assert all(r.get("error") is None for r in doc["runs"])
    cir = tmp_path / "r.cir"
    exp = T.service.si_export_spice(path, None, str(cir), target_pct=5)
    assert cir.is_file() and exp["corner"] == "nominal"
    est = T.service.si_extract_estimate(path, target_pct=5)
    assert "accuracy target" in est["channels"][0]["text"]
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    data["si"].setdefault("options", {})["target_pct"] = 5
    Path(path).write_text(yaml.safe_dump(data), encoding="utf-8")
    solved = T.service.solve_si(path, out_dir=tmp_path / "solve")
    assert solved["extraction_mode"]["mode"] == "target"
    assert solved["channels"][0]["extraction"]["target"]["cells_count"] >= 1
    # how a cell's loss is estimated is said in the assumptions
    assert T.service.TARGET_LOSS_NOTE in json.dumps(solved, ensure_ascii=False)
    quick = T.service.solve_si(path, out_dir=tmp_path / "quick", quick=True)
    assert quick["extraction_mode"]["mode"] == "quick"


# ---------------------------------------------------------------- the cells' loss (0.6.2)

def _edge_project(tmp_path, edge_10_90_s, name):
    ch = T._line_channel(driver={"pin": "U1.1", "confirmed": True,
                                 "simple": {"r_out_ohm": T.R_OUT_OHM, "v_high_v": T.SWING_V,
                                            "edge_10_90_s": edge_10_90_s}},
                         stimulus={"kind": "step", "delay_s": T.T0_S, "stop_s": max(12e-9, 3 * edge_10_90_s)})
    return T._project(tmp_path, [ch], name=name)


@pytest.mark.parametrize("edge_10_90_s,warns", [(2.4e-9, False), (0.24e-9, True)], ids=["slow", "fast"])
def test_the_target_s_loss_warning_follows_the_estimate(tmp_path, solved, edge_10_90_s, warns):
    """The unmodelled-loss warning at the target is given when the estimated loss is above the threshold, not
    always: on one microstrip, an edge of 3 ns (0-100 %) is below 1 % and quiet, one of 0.3 ns above it and
    warned about. The loss is the full level's within 5 % of itself, conductor and dielectric, and its upper
    end is not below the full level's own estimate."""
    path = _edge_project(tmp_path, edge_10_90_s, "p")
    doc = T._solve(path, target_pct=5, out_dir=tmp_path / "target")
    (cell,) = doc["channels"]
    (full,) = T._solve(path, out_dir=tmp_path / "full")["channels"]
    a, b = cell["loss"], full["loss"]
    print({k: (a[k], b[k]) for k in ("conductor_lost_pct", "dielectric_lost_pct", "lost_upper_pct")})
    assert a["warn"] is b["warn"] is warns
    assert (a["lost_upper_pct"] > a["threshold_pct"]) is warns
    assert any("not modelled: results optimistic" in w for w in doc["warnings"]) is warns
    assert not any("no bound" in w or "not estimated" in w for w in doc["warnings"])
    for k in ("conductor_lost_pct", "dielectric_lost_pct"):
        assert a[k] == pytest.approx(b[k], rel=0.05)
    assert a["conductor_lost_pct"] > 0 and a["lost_upper_pct"] >= b["lost_pct"]


def test_the_cells_skin_factor_changes_the_loss_estimate_only(tmp_path, solved, monkeypatch):
    """Against the same run with 0.6.1's estimate (no skin factor on any cell), the document is identical but
    for the loss, the warnings and the assumptions, and the waveforms are the same bytes: a cell's L, C, Z0
    and delay, the time step and the verdicts do not depend on the skin factor."""
    from coppernicus.engine.si import extract as X
    ch = T._line_channel()
    ch["reference_nets"] = {c.name: [{"net": "GND", "confirmed": True}]
                            for c in S.neighbour_board().stackup.copper}
    path = T._project(tmp_path, [ch], board=S.neighbour_board)
    T._solve(path, target_pct=5, out_dir=tmp_path / "warm")                 # every cut in the cache
    new = T._solve(path, target_pct=5, out_dir=tmp_path / "new")
    monkeypatch.setattr(X, "skin_factors", lambda cuts, *a, **k: {
        c.key: (None, "quick level: no skin factor") for c in cuts})
    old = T._solve(path, target_pct=5, out_dir=tmp_path / "old")
    (a,), (b,) = new["channels"], old["channels"]
    assert Path(a["waveform_csv"]).read_bytes() == Path(b["waveform_csv"]).read_bytes()
    assert a["loss"] != b["loss"] and a["loss"]["conductor_lost_pct"] > b["loss"]["conductor_lost_pct"] == 0
    assert a["loss"]["dielectric_lost_pct"] == b["loss"]["dielectric_lost_pct"]

    def rest(doc):
        doc = _stripped(doc)
        for d in (doc, *doc["channels"]):
            for k in ("loss", "warnings", "assumptions"):
                d.pop(k, None)
        return doc
    assert rest(new) == rest(old)


def test_skin_factors_are_cached_pooled_and_never_stored_when_they_fail(tmp_path, monkeypatch):
    """extract.skin_factors: the pool gives the numbers of this process, a second call solves nothing, a cut
    whose solve fails says why and is solved again by the next call."""
    import dataclasses

    import test_si_loss as TL

    from coppernicus.engine.si import extract as X
    cut = TL._cut()
    wide = dataclasses.replace(cut, signal=dataclasses.replace(cut.signal, u0_mm=-0.2, u1_mm=0.2))
    cache = X.ExtractionCache(tmp_path / "a")
    original = X._skin_job

    def fail(*a):
        raise RuntimeError("an invented failure")
    monkeypatch.setattr(X, "_skin_job", fail)
    lost = X.skin_factors([cut], cache=cache)[cut.key]
    assert lost[0] is None and "an invented failure" in lost[1]
    monkeypatch.setattr(X, "_skin_job", original)
    here = X.skin_factors([cut, wide, cut], cache=cache)
    assert set(here) == {cut.key, wide.key} and all(s.reliable and why is None for s, why in here.values())
    assert here[wide.key][0].factor_per_m < here[cut.key][0].factor_per_m      # a wider line loses less
    pooled = X.skin_factors([cut, wide], cache=X.ExtractionCache(tmp_path / "b"), workers=2)
    assert pooled == here
    monkeypatch.setattr(X, "_skin_job", fail)
    fresh = X.ExtractionCache(tmp_path / "a")                                  # from the disk
    assert X.skin_factors([cut, wide], cache=fresh) == here


def test_the_skin_factors_report_progress_and_can_be_cancelled(tmp_path, monkeypatch):
    """The cells' skin solves run after the extraction and can take minutes on a long dense line: their count
    is heard, and a cancel asked while they run stops the call there."""
    from coppernicus.service import errors as E
    from coppernicus.service.errors import ServiceError
    path, heard = _edge_project(tmp_path, 2.4e-9, "p"), []

    def skins():
        return [t for t in heard if "loss estimate, skin factors" in t]
    T._solve(path, target_pct=5, out_dir=tmp_path / "a", progress=heard.append)
    assert skins() and skins()[0].startswith("LINE: loss estimate, skin factors, 4h mesh: 0 / ")
    heard.clear()
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache_b"))     # cold again
    with pytest.raises(ServiceError) as stopped:
        T._solve(path, target_pct=5, out_dir=tmp_path / "b", progress=heard.append,
                 cancelled=lambda: bool(skins()))
    assert stopped.value.code == E.CANCELLED and not any("transient" in t for t in heard)


def test_a_cell_whose_skin_factor_fails_or_does_not_apply_still_warns(tmp_path, solved, monkeypatch):
    """Never quiet: a cell's skin solve failing, or copper too thin at the knee (no solve asked then), leaves
    the conductor loss above DC not estimated and the warning given, with the reason, however small the
    estimate is."""
    from coppernicus.engine.si import extract as X
    asked = []

    def fail(cuts, *a, **k):
        asked.extend(cuts)
        return {c.key: (None, "its solve failed: an invented failure") for c in cuts}
    monkeypatch.setattr(X, "skin_factors", fail)
    doc = T._solve(_edge_project(tmp_path, 2.4e-9, "p"), target_pct=5, out_dir=tmp_path / "a")
    (ch,) = doc["channels"]
    assert asked and ch["loss"]["lost_upper_pct"] < ch["loss"]["threshold_pct"] and ch["loss"]["warn"]
    assert any("an invented failure" in w for w in doc["warnings"])
    asked.clear()
    doc = T._solve(_edge_project(tmp_path, 100e-9, "q"), target_pct=5, out_dir=tmp_path / "b")
    assert not asked and doc["channels"][0]["loss"]["warn"]
    assert any("copper thinner than" in w for w in doc["warnings"])


# ---------------------------------------------------------------- the target's window growth (step 3 review)

def _growing_cases():
    import test_si_extract as TE
    import test_si_sectmerge as TS
    return {"neighbour_cut": (S.neighbour_board, 0.7), "neighbour_beyond": (S.neighbour_board, 0.5),
            "reference_side_wall": (TE._reference_beyond_board, 3.0),
            "narrow_probed": (TS._narrow_board, 1.0), "hold_4x": (TS.hold_board, None)}


@pytest.mark.parametrize("case", ["neighbour_cut", "neighbour_beyond", "reference_side_wall", "narrow_probed",
                                  "hold_4x"])
def test_grown_cells_take_the_full_level_s_window_and_their_stated_error_covers_it(solved, case):
    """The boards whose window grows at the other levels (copper cut by the window's edge, copper beyond it
    that couples, reference copper reaching a side wall, a window narrower than its layer's default, a 4x
    growth), at the target: each cell's window is the one the full level's walk reaches there (a cell whose
    sections settle at different windows is split there), a grown cell says why, and each cell's stated error
    covers the full level (D2 on grown cells)."""
    import test_si_extract as TE

    from coppernicus.engine.si import extract as X
    make, window = _growing_cases()[case]
    cache = X.ExtractionCache(solved)
    full = TE._channel(make(), window, cache=cache, workers=WORKERS)
    for t_r in (0.3e-9, 1e-9):
        ex = TE._channel(make(), window, cache=cache, settings=X.ExtractorSettings(target_pct=5.0), t_r_s=t_r,
                         workers=WORKERS)
        assert ex.counts["cells_grown"] >= 1
        for s in ex.segments:
            there = {f.window_mm for f in full.segments
                     if min(f.end_mm, s.end_mm) - max(f.start_mm, s.start_mm) > 1e-6}
            assert there == {s.window_mm}, (t_r, s.start_mm, s.end_mm, s.window_mm, there)
            if s.window_mm != s.default_window_mm:
                assert any("grown to" in r for r in s.window_reasons)
            assert s.estimate_reliable
            truth = cell_truth(full.segments, s.start_mm, s.end_mm)
            e = s.extraction
            actual = 100 * max(abs(e.z_line_ohm / truth[0] - 1), abs(e.delay_s_per_m / truth[1] - 1))
            assert actual <= s.estimate_pct, (t_r, s.start_mm, s.end_mm, actual, s.estimate_pct)


@pytest.mark.parametrize("name", list(one_end_cases()))
def test_a_section_that_grows_at_one_end_only_grows_whole_and_its_stated_error_covers_it(solved, name):
    """0.6.1 follow-up m4: a section whose window grows for copper near one of its ends, cut into cells that
    do not all see that copper (or one piece whose middle cut does not): the full level grows the whole
    section, and so does the target. A cell left at its starting window stated less than its measured one.
    The pour at the default window is capped at twice it here (its section reaches the 4x cap too, on meshes
    of 650,000 nodes: tools/bench/si_target_coverage.py; hold_4x above grows to 4x)."""
    from coppernicus.engine.si import extract as X
    case = one_end_cases()[name]
    cache = X.ExtractionCache(solved)
    cap = {"max_window_factor": 2.0} if name == "one_end_pour_default" else {}
    full = extract(case, cache, X.ExtractorSettings(**cap), WORKERS)
    split = False
    for t_r in (0.3e-9, 1e-9):
        ex = extract(case, cache, X.ExtractorSettings(target_pct=5.0, **cap), WORKERS, t_r_s=t_r)
        assert ex.counts["cells_grown"] >= 1
        grown = [s for s in ex.segments if s.window_mm != s.default_window_mm]
        split |= any(a.section == b.section for a, b in zip(grown, grown[1:]))
        for s in ex.segments:
            assert full_windows(full, s) == {s.window_mm}, (t_r, s.start_mm, s.end_mm, s.window_mm)
            assert s.window_mm == s.default_window_mm or any("grown to" in r for r in s.window_reasons)
            actual = measured_pct(full, s)
            if s.estimate_reliable and actual is not None:
                assert actual <= s.estimate_pct, (t_r, s.start_mm, s.end_mm, actual, s.estimate_pct)
    assert split or name == "far_start"        # a grown section cut into two or more cells


def _forced_growth(X, monkeypatch, w0):
    """Every cut at the starting window has copper cut by its edge near the line, none at the doubled one:
    each cell's window grows from w0 to 2·w0 (stage W's growth branch, the re-cut and the grown cells' 8h
    profile). Every reference reaches a side wall, so that no section is grown by the walk in stage A."""
    monkeypatch.setattr(X, "_reaches_side_wall", lambda c: True)
    monkeypatch.setattr(X, "_near_clipped",
                        lambda c, d_rel: ["NB"] if c.window_mm[1] - c.window_mm[0] < 2.02 * w0 else [])


def test_a_cut_that_fails_at_a_grown_window_blocks_its_own_cell_only(solved, monkeypatch):
    """0.6.1 follow-up m8: the cut where two pieces of a cell meet raises at the doubled window, which is
    taken once the cell has grown (stripline at t_r 0.3 ns, every cell grown once). The error was raised again
    when the cell was re-cut and the whole channel was lost. Now that cell stays at its starting window,
    "coupling window not checked", and the others grow and are judged."""
    import test_si_sections_batch as TB

    from coppernicus.engine.si import extract as X
    (make, net, ends, refs, thick), = [b[1:] for b in TB.BOARDS if b[0] == "stripline"]
    board, g, na, nb, materials = TB._setup(make, net, ends, thick)
    path = g.path(na, nb)
    cache = X.ExtractionCache(solved)
    settings = X.ExtractorSettings(target_pct=5.0)
    first = X.extract_channel(board, g, path, refs, materials, settings=settings, cache=cache, t_r_s=0.3e-9)
    w0 = first.segments[0].default_window_mm
    _forced_growth(X, monkeypatch, w0)
    victim = max(first.segments, key=lambda s: s.cell.pieces)
    inner = [b for _, _, b, _, _ in first.target["profile"]
             if victim.start_mm + 1e-9 < b < victim.end_mm - 1e-9]
    bad = inner[-1]
    cut, cuts = X.PathCutter.cut, X.PathCutter.cuts

    def refuse(pos, w):
        if abs(pos - bad) < 1e-9 and w is not None and w > 1.01 * w0:
            raise ValueError("no cut here")

    def one(self, pos, window_mm=None, toward_mm=None):
        refuse(pos, window_mm)
        return cut(self, pos, window_mm, toward_mm=toward_mm)

    def many(self, requests):
        for pos, w, _ in requests:
            refuse(pos, w)
        return cuts(self, requests)
    monkeypatch.setattr(X.PathCutter, "cut", one)
    monkeypatch.setattr(X.PathCutter, "cuts", many)
    ex = X.extract_channel(board, g, path, refs, materials, settings=settings, cache=cache, t_r_s=0.3e-9)
    lost = [s for s in ex.segments if "coupling window not checked" in s.blocking]
    assert len(lost) == 1 and lost[0].start_mm - 1e-9 <= bad <= lost[0].end_mm + 1e-9
    assert lost[0].window_mm == w0 and not lost[0].window_reasons
    assert sum(1 for i in ex.issues if i.kind == X.WINDOW_FAILED and "no cut here" in i.message) == 1
    others = [s for s in ex.segments if s is not lost[0]]
    assert others and all(s.window_mm > w0 and s.estimate_reliable and not s.blocking for s in others)


def test_the_capped_sections_are_counted_once_each_not_per_cell(solved):
    """0.6.1 follow-up m1: a section that reaches the window cap and is cut into several cells is one section
    in the count the service's cap warning gives, and one window_cap issue."""
    from coppernicus.engine.si import extract as X
    ex = extract(one_end_cases()["one_end_pour_default"], X.ExtractionCache(solved),
                 X.ExtractorSettings(target_pct=5.0, max_window_factor=2.0), t_r_s=0.3e-9)
    capped = [s for s in ex.segments if s.window_capped]
    assert len(capped) >= 2 and len({s.section for s in capped}) == 1
    assert ex.counts["window_capped_sections"] == 1
    assert sum(1 for i in ex.issues if i.kind == X.WINDOW_CAP) == 1


def _failing_grown_profile(X, monkeypatch, fails):
    """The grown cells' 8h profile with the cuts ``fails(key)`` holds for not solved."""
    real = X.coarse_lines

    def coarse(cuts, settings, cache, runner, counts, notes=None, stage="", *rest):
        out = real(cuts, settings, cache, runner, counts, notes, stage, *rest)
        if "grown cells" in stage:
            out = {k: (None if fails(k) else v) for k, v in out.items()}
        return out
    monkeypatch.setattr(X, "coarse_lines", coarse)


def test_a_grown_cell_s_piece_whose_profile_fails_is_reported_not_a_crash(solved, monkeypatch):
    """Step 3 review I2: every 8h solve of the grown cells' profile fails (stripline at t_r 0.3 ns, each cell
    grown once). Before the fix, a cell of more than 3 pieces read an extraction it never solved (KeyError,
    the whole channel lost). Now each piece without a profile is a cell of its own: a non-uniform one not
    judged (its variation unknown), a uniform one from its own quick solve, as before the growth."""
    import test_si_sections_batch as TB

    from coppernicus.engine.si import extract as X
    (make, net, ends, refs, thick), = [b[1:] for b in TB.BOARDS if b[0] == "stripline"]
    board, g, na, nb, materials = TB._setup(make, net, ends, thick)
    path = g.path(na, nb)
    cache = X.ExtractionCache(solved)
    settings = X.ExtractorSettings(target_pct=5.0)
    first = X.extract_channel(board, g, path, refs, materials, settings=settings, cache=cache, t_r_s=0.3e-9)
    assert max(s.cell.pieces for s in first.segments) > X.CELL_REPS
    _forced_growth(X, monkeypatch, first.segments[0].default_window_mm)
    _failing_grown_profile(X, monkeypatch, lambda key: True)
    ex = X.extract_channel(board, g, path, refs, materials, settings=settings, cache=cache, t_r_s=0.3e-9)
    assert ex.counts["cells_grown"] >= 1 and ex.counts["cells_split_unprofiled"] >= 1
    grown = [s for s in ex.segments if s.window_mm != s.default_window_mm]
    assert grown and all(s.cell.pieces == 1 for s in grown)
    lost = [s for s in grown if not s.uniform]
    for s in lost:
        assert not s.estimate_reliable and "at the grown window" in (s.variation_unmeasured or "")
    assert {i.kind for i in ex.issues} >= ({X.VARIATION_UNMEASURED} if lost else set())
    assert all(s.estimate_reliable for s in grown if s.uniform)


def test_one_failed_profile_cut_in_a_grown_cell_loses_only_that_piece(solved, monkeypatch):
    """Step 3 review I2, one piece: the middle 8h solve of one non-representative piece of a grown cell of
    more than 3 pieces fails. That piece becomes a cell of its own; the rest of its cell is judged."""
    import test_si_sections_batch as TB

    from coppernicus.engine.si import extract as X
    (make, net, ends, refs, thick), = [b[1:] for b in TB.BOARDS if b[0] == "stripline"]
    board, g, na, nb, materials = TB._setup(make, net, ends, thick)
    path = g.path(na, nb)
    cache = X.ExtractionCache(solved)
    settings = X.ExtractorSettings(target_pct=5.0)
    first = X.extract_channel(board, g, path, refs, materials, settings=settings, cache=cache, t_r_s=0.3e-9)
    _forced_growth(X, monkeypatch, first.segments[0].default_window_mm)
    keys = {}
    real_value = X._profile_value

    def value(p, coarse):
        keys[(round(p.start_mm, 9), round(p.end_mm, 9))] = p.cut.key
        return real_value(p, coarse)
    monkeypatch.setattr(X, "_profile_value", value)
    grown = X.extract_channel(board, g, path, refs, materials, settings=settings, cache=cache, t_r_s=0.3e-9)
    long = next(s for s in grown.segments
                if s.window_mm != s.default_window_mm and s.cell.pieces > X.CELL_REPS)
    pieces = [(a, b) for c, a, b, _, _ in grown.target["profile"]
              if long.start_mm - 1e-9 <= a and b <= long.end_mm + 1e-9]
    victim = next(p for p in pieces if p not in long.cell.reps)
    bad_key = keys[(round(victim[0], 9), round(victim[1], 9))]
    _failing_grown_profile(X, monkeypatch, lambda key: key == bad_key)
    ex = X.extract_channel(board, g, path, refs, materials, settings=settings, cache=cache, t_r_s=0.3e-9)
    inside = [s for s in ex.segments if s.start_mm >= long.start_mm - 1e-9 and s.end_mm <= long.end_mm + 1e-9]
    alone = [s for s in inside if abs(s.start_mm - victim[0]) < 1e-9 and abs(s.end_mm - victim[1]) < 1e-9]
    assert len(alone) == 1 and alone[0].cell.pieces == 1
    assert sum(s.cell.pieces for s in inside) == len(pieces)
    assert all(s.estimate_reliable for s in inside if s is not alone[0])


def test_a_short_cell_solved_piece_by_piece_is_split_around_a_piece_without_a_reliable_estimate(solved,
                                                                                               monkeypatch):
    """Step 3 review I1: a cell of 3 pieces that waited for its situation's calibration but found fewer than
    3 representatives there (layer_change at t_r 0.3 ns) is solved piece by piece after the split stage.
    One of its pieces without a reliable estimate now loses that piece only, as in a longer cell."""
    import dataclasses

    import test_si_sections_batch as TB

    from coppernicus.engine.si import extract as X
    (make, net, ends, refs, thick), = [b[1:] for b in TB.BOARDS if b[0] == "layer_change"]
    board, g, na, nb, materials = TB._setup(make, net, ends, thick)
    path = g.path(na, nb)
    cache = X.ExtractionCache(solved)
    settings = X.ExtractorSettings(target_pct=5.0)
    first = X.extract_channel(board, g, path, refs, materials, settings=settings, cache=cache, t_r_s=0.3e-9)
    short = next(s for s in first.segments if s.cell is not None and s.cell.pieces == X.CELL_REPS
                 and s.cell.calibration == "each piece by its own quick solve")
    assert first.counts["cells_by_situation"] == 0 and short.estimate_reliable
    bad_key = short.cut_keys[1]                          # its middle piece's cut
    stages = []
    real_run, real_get = X._Batch.run, X._Batch.get

    def run(self, cuts, stage="cut extractions"):
        stages.append((stage, {c.key for c in cuts}))
        return real_run(self, cuts, stage)

    def get(self, cut):
        e = real_get(self, cut)
        return dataclasses.replace(e, estimate_reliable=False) if e is not None and cut.key == bad_key else e
    monkeypatch.setattr(X._Batch, "run", run)
    monkeypatch.setattr(X._Batch, "get", get)
    again = X.extract_channel(board, g, path, refs, materials, settings=settings, cache=cache, t_r_s=0.3e-9)
    assert any("short cells" in st and bad_key in keys for st, keys in stages)    # solved after the split
    inside = [s for s in again.segments
              if s.start_mm >= short.start_mm - 1e-9 and s.end_mm <= short.end_mm + 1e-9]
    lost = [s for s in inside if not s.estimate_reliable]
    assert len(inside) == 3 and len(lost) == 1 and lost[0].cell.pieces == 1
    assert lost[0].cut_keys[1] == bad_key


def test_a_piece_under_the_short_length_without_a_reliable_estimate_is_not_judged(tmp_path, solved,
                                                                                  monkeypatch):
    """Owner ruling 2026-12-17 (step 3 review I0): a piece split out of its cell because its representative
    has no reliable estimate is not judged whatever its length, never listed as a short stretch. layer_change
    at t_r 0.3 ns: the 3-piece cell 19.5..19.7 mm, every piece under 0.1 mm; its middle piece's quick solve
    made unreliable. With Z0 limits every other section meets, the channel is not judged (it was a pass)."""
    import dataclasses

    from coppernicus.engine.si import extract as X
    from coppernicus.signal_integrity import SHORT_STRETCH_MM
    ch = T._line_channel(limits={"z0_min_ohm": 10.0, "z0_max_ohm": 200.0})
    ch["reference_nets"] = [{"net": "GND", "confirmed": True}]
    path = T._project(tmp_path, [ch], board=S.layer_change_board)
    spans = {}
    real_value, real_get = X._profile_value, X._Batch.get

    def value(p, coarse):
        spans[p.cut.key] = (p.start_mm, p.end_mm)
        return real_value(p, coarse)

    def get(self, cut):
        e = real_get(self, cut)
        a, b = spans.get(cut.key, (0.0, 0.0))
        bad = 19.52 < a < 19.54 and 19.6 < b < 19.62 and b - a < SHORT_STRETCH_MM
        return dataclasses.replace(e, estimate_reliable=False) if e is not None and bad else e
    monkeypatch.setattr(X, "_profile_value", value)
    before = T.service.si_extract(path, target_pct=5, t_r_s=0.3e-9, out_dir=tmp_path / "a",
                               material_ranges=False)
    assert before["channels"][0]["verdict"] == "pass"
    monkeypatch.setattr(X._Batch, "get", get)
    doc = T.service.si_extract(path, target_pct=5, t_r_s=0.3e-9, out_dir=tmp_path / "b",
                               material_ranges=False)
    c = doc["channels"][0]
    segs = [s for leg in c["legs"] for s in leg["segments"]]
    lost = [s for s in segs if 19.52 < s["start_mm"] < 19.54]
    assert len(lost) == 1 and lost[0]["end_mm"] - lost[0]["start_mm"] < SHORT_STRETCH_MM
    assert lost[0]["verdict"] == "not_judged" and X.NO_RELIABLE_REP in lost[0]["verdict_reason"]
    assert all(s["verdict"] in ("pass", "short") for s in segs if s is not lost[0])
    assert c["verdict"] == "not_judged"
    assert any(X.NO_RELIABLE_REP in w and "1 cell(s)" in w for w in c["warnings"])


def _numbers(doc):
    """Each channel's verdict, and each section's Z0, delay, estimate, window and verdict."""
    keys = ("start_mm", "end_mm", "z_ohm", "delay_s_per_m", "estimate_pct", "estimate_reliable", "window_mm",
            "verdict", "verdict_reason")
    out = [(c["name"], c["verdict"],
            [[tuple(s[k] for k in keys) for s in leg["segments"]] for leg in c["legs"]])
           for c in doc["channels"]]
    assert out and all(legs and all(legs) for _, _, legs in out)
    return out


def test_the_full_level_on_a_project_that_sets_the_target_from_the_cli_and_mcp(tmp_path, solved, capsys):
    """Owner ruling 2026-12-17 (step 3 review M7): the full level stays reachable from every surface on a
    project that sets si.options.target_pct: ``--full`` on si extract / solve / sweep / export (as
    ``--target 0``, not with another level), target_pct 0 in the service and on the MCP tools. Without it
    such a project runs the target."""
    import json

    import yaml
    from test_mcp import call, run_with_client

    from coppernicus import cli
    ap = cli.build_parser()
    for cmd in ("extract", "solve", "sweep"):
        assert ap.parse_args(["si", cmd, "p.coppernicus.yml", "--full"]).target == 0
        for other in ("--quick", "--super-quick", "--target=5"):
            with pytest.raises(SystemExit):
                ap.parse_args(["si", cmd, "p.coppernicus.yml", "--full", other])
    assert ap.parse_args(["si", "export", "p.coppernicus.yml", "--spice", "x.cir", "--full"]).target == 0
    capsys.readouterr()
    path = T._project(tmp_path, [T._line_channel()])
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["si"].setdefault("options", {})["target_pct"] = 5
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(T.service.ServiceError):
        T.service.si_extract(path, target_pct=0, quick=True, out_dir=tmp_path / "x")
    assert cli.main(["si", "extract", str(path), "--full", "--json", "--out", str(tmp_path / "cli")]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["extraction_mode"]["mode"] == "full" and not doc["channels"][0].get("target")
    # the numbers are the full level's on the same project without the key
    del data["si"]["options"]["target_pct"]
    plain = path.with_name("plain" + "".join(path.suffixes))
    plain.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert cli.main(["si", "extract", str(plain), "--json", "--out", str(tmp_path / "cli-p")]) == 0
    unkeyed = json.loads(capsys.readouterr().out)
    assert _numbers(doc) == _numbers(unkeyed) and doc["extraction_mode"] == unkeyed["extraction_mode"]
    assert cli.main(["si", "extract", str(path), "--json", "--out", str(tmp_path / "cli-t")]) == 0
    assert json.loads(capsys.readouterr().out)["extraction_mode"]["mode"] == "target"

    async def scenario(client):
        full = await call(client, "si_extract", project_path=str(path), target_pct=0)
        keyed = await call(client, "si_extract", project_path=str(path))
        return full, keyed
    full, keyed = run_with_client(tmp_path, scenario)
    assert full["extraction_mode"]["mode"] == "full" and keyed["extraction_mode"]["mode"] == "target"
    assert all(s.get("cell") is None for leg in full["channels"][0]["legs"] for s in leg["segments"])


# ---------------------------------------------------------------------- the project's IBIS file is missing

def _missing_ibis_project(tmp_path, *, target_pct=None, others=(), file="x.ibs", sha256="0" * 64):
    """A channel whose driver's model file, x.ibs, is not in the IBIS library (an empty one)."""
    import yaml
    S.save_snapshot(S.microstrip_board(), tmp_path / "board.kipi.json")
    driver = {"pin": "U1.1", "confirmed": True, "model": "io", "buffer": "OUT"}
    si = {"channels": [T._line_channel("IO", driver=driver), *others],
          "models": [{"name": "io", "ibis": {"library": file, "sha256": sha256}}]}
    if target_pct is not None:
        si["options"] = {"target_pct": target_pct}
    path = tmp_path / "p.coppernicus.yml"
    path.write_text(yaml.safe_dump({"board": "board.kipi.json", "si": si}, sort_keys=False), encoding="utf-8")
    return path


@pytest.fixture()
def empty_library(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path_factory.mktemp("ibis") / "library"))


def _names_the_file_and_the_ways_out(message, hint):
    assert "channel IO" in message and "x.ibs" in message and "not in the IBIS library" in message
    assert "coppernicus si ibis import x.ibs" in hint and "--quick" in hint


@pytest.mark.parametrize("in_project", [False, True])
def test_a_missing_ibis_file_stops_a_target_run_before_any_solve(tmp_path, empty_library, monkeypatch,
                                                                 in_project):
    """Owner decision 2026-12-22: no silent fallback when the project names a file that is not in the
    library. Every channel is checked first: the good one is not solved either."""
    from coppernicus.service import ServiceError
    from coppernicus.service import si as service
    path = _missing_ibis_project(tmp_path, target_pct=5 if in_project else None,
                                 others=[T._line_channel("OK")])
    monkeypatch.setattr(service, "_extract", lambda *a, **k: pytest.fail("solved"))
    kw = {} if in_project else {"target_pct": 5}
    for run in (service.si_extract_estimate, service.si_extract):
        with pytest.raises(ServiceError) as e:
            run(path, **kw)
        assert e.value.code == "si_ibis_not_in_library"
        _names_the_file_and_the_ways_out(e.value.message, e.value.hint)


def test_the_other_channels_and_the_other_levels_run_without_the_missing_file(tmp_path, empty_library):
    from coppernicus.service import si as service
    path = _missing_ibis_project(tmp_path, target_pct=5, others=[T._line_channel("OK")])
    [ok] = service.si_extract_estimate(path, channels=["OK"])["channels"]
    assert ok["channel"] == "OK" and "accuracy target: " in ok["text"]
    for level in ({"quick": True}, {"target_pct": 0}):
        assert [c["channel"] for c in service.si_extract_estimate(path, **level)["channels"]] == ["IO", "OK"]


def test_the_cli_exits_3_and_mcp_returns_the_error_for_a_missing_ibis_file(tmp_path, empty_library, capsys):
    import json

    import anyio
    from mcp import Client

    from coppernicus import cli
    from coppernicus.mcp_server import build_server
    from coppernicus.service import Session
    path = _missing_ibis_project(tmp_path)
    args = ["si", "extract", str(path), "--target", "5", "--out", str(tmp_path / "o")]
    assert cli.main(args) == 3                                       # as si solve and si sweep
    captured = capsys.readouterr()
    _names_the_file_and_the_ways_out(captured.err, captured.err)
    assert "Extraction of" not in captured.out + captured.err
    assert cli.main([*args, "--json"]) == 3
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == "si_ibis_not_in_library"
    _names_the_file_and_the_ways_out(error["message"], error["hint"])

    async def scenario():
        async with Client(build_server(Session(out_dir=tmp_path / "out"))) as c:
            return await c.call_tool("si_extract", {"project_path": str(path), "target_pct": 5})
    result = anyio.run(scenario)
    text = json.dumps(result.structured_content) + "".join(getattr(c, "text", "") for c in result.content)
    assert "si_ibis_not_in_library" in text
    _names_the_file_and_the_ways_out(text, text)


def test_the_cli_s_sweep_and_export_print_the_ways_out_too(tmp_path, empty_library, capsys):
    from coppernicus import cli
    path = str(_missing_ibis_project(tmp_path))
    for args, code in ((["si", "sweep", path, "--out", str(tmp_path / "o")], 3),
                       (["si", "export", path, "--spice", str(tmp_path / "c.cir")], 2)):
        assert cli.main(args) == code
        err = capsys.readouterr().err
        assert "x.ibs" in err and "\n  hint: " in err and "si ibis import" in err


@pytest.mark.parametrize("what, cause, remedy", [
    ("changed", "has changed since it was imported", "import x.ibs again"),
    ("invalid", "is not a valid IBIS file", "ask its vendor for a valid one"),
    ("refused", "never go into a board project", "outside every project"),
])
def test_an_ibis_file_that_cannot_be_used_stops_a_target_run_too(tmp_path, tmp_path_factory, monkeypatch,
                                                                 capsys, what, cause, remedy):
    """In the library but changed since its import, not an IBIS file, or in a folder that is refused: the same
    stop as a missing file, before any solve, with its own reason and remedy; exit 3."""
    import hashlib
    import json

    from coppernicus import cli
    from coppernicus.service import ServiceError
    from coppernicus.service import si as service
    data = b"not an IBIS file"
    sha = hashlib.sha256(b"as imported" if what == "changed" else data).hexdigest()
    path = _missing_ibis_project(tmp_path, sha256=sha, others=[T._line_channel("OK")])
    library = (tmp_path if what == "refused" else tmp_path_factory.mktemp("ibis")) / "library"
    (library / sha).mkdir(parents=True)
    (library / sha / "x.ibs").write_bytes(data)
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(library))
    monkeypatch.setattr(service, "_extract", lambda *a, **k: pytest.fail("solved"))
    for run in (service.si_extract_estimate, service.si_extract):
        with pytest.raises(ServiceError) as e:
            run(path, target_pct=5)
        assert e.value.code == "si_ibis_invalid"
        assert "nothing was extracted" in e.value.message and "channel IO" in e.value.message
        assert cause in e.value.message and remedy in e.value.hint and "--quick" in e.value.hint
    args = ["si", "extract", str(path), "--target", "5", "--json", "--out", str(tmp_path / "o")]
    assert cli.main(args) == 3
    captured = capsys.readouterr()
    assert json.loads(captured.out)["error"]["code"] == "si_ibis_invalid"
    assert cause in captured.err and remedy in captured.err


def test_a_missing_and_a_damaged_file_are_both_named(tmp_path, tmp_path_factory, monkeypatch):
    """Two drivers, one file missing, one that does not read: both reasons, both remedies."""
    from coppernicus.service import ServiceError
    from coppernicus.service import si as service
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path_factory.mktemp("ibis") / "library"))
    path = _missing_ibis_project(tmp_path, others=[T._line_channel("OK")])
    real = service.channel_edge_s
    text = "[Model] IO cannot be read"
    broken = service._IbisProblem("si_ibis_invalid", text, "ask for a valid file", cause=text)

    def edge(board, project, ch):
        if ch.name == "OK":
            raise broken
        return real(board, project, ch)
    monkeypatch.setattr(service, "channel_edge_s", edge)
    with pytest.raises(ServiceError) as e:
        service.si_extract(path, target_pct=5)
    assert e.value.code == "si_ibis_not_in_library"
    assert "channel IO" in e.value.message and "channel OK: [Model] IO cannot be read" in e.value.message
    for words in ("si ibis import x.ibs", "ask for a valid file", "--quick"):
        assert words in e.value.hint
    assert e.value.hint.count("--quick") == 1


def test_a_damaged_model_stops_the_target_run(tmp_path, tmp_path_factory, monkeypatch):
    """The file reads as IBIS but the driver's own [Model] does not: the file's problem, so a stop."""
    import dataclasses
    import hashlib

    from coppernicus.engine.si.ibis import assembly
    from coppernicus.service import ServiceError
    from coppernicus.service import ibis as IB
    from coppernicus.service import si as service
    source = Path(__file__).resolve().parents[1] / "examples" / "si" / "synthetic_io33.ibs"
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path_factory.mktemp("ibis") / "library"))
    IB.import_ibis(source)
    path = _missing_ibis_project(tmp_path, file=source.name,
                                 sha256=hashlib.sha256(source.read_bytes()).hexdigest())
    real = assembly.assemble_pin

    def damaged(*a, **k):
        ap = real(*a, **k)
        return dataclasses.replace(ap, issues=(assembly.AssemblyIssue(
            "ibis_model_error", "[Ramp] cannot be read", source.name, "", "1", (), "ask for a valid file"),))
    monkeypatch.setattr(assembly, "assemble_pin", damaged)
    with pytest.raises(ServiceError) as e:
        service.si_extract_estimate(path, target_pct=5)
    assert e.value.code == "si_ibis_invalid" and "[Ramp] cannot be read" in e.value.message
    assert "ask for a valid file" in e.value.hint and "--quick" in e.value.hint


def test_a_wrong_buffer_name_is_no_file_problem(tmp_path, tmp_path_factory, monkeypatch):
    """The file is there and valid; the project names a buffer it does not have: no edge time, as before."""
    import hashlib

    from coppernicus.service import ibis as IB
    from coppernicus.service import si as service
    source = Path(__file__).resolve().parents[1] / "examples" / "si" / "synthetic_io33.ibs"
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path_factory.mktemp("ibis") / "library"))
    IB.import_ibis(source)
    path = _missing_ibis_project(tmp_path, file=source.name,
                                 sha256=hashlib.sha256(source.read_bytes()).hexdigest())
    [io] = service.si_extract_estimate(path, target_pct=5)["channels"]
    assert io["text"].startswith("accuracy target without an edge time, so the quick level: ")
