"""SI sweeps, Task 3.6 (spec D9, A3 "sweeps reuse the accepted h", A5 ``solve_si(..., sweep=...)``,
CLI ``si sweep``, MCP ``si_sweep``, E4 M3 and M4): the non-IBIS kinds (series R per part, receiver C load,
stackup variants) and, part 2, the IBIS kinds (the corners every IBIS run is solved at, the driver's
buffers: named, or a [Model Selector]'s entries), one kind at a time around the nominal (Q1 a), each IBIS
run over its corners, the extraction done once for the kinds
that change no geometry, each stackup variant re-extracted through the content-addressed cache with its
hits reported, rule D across runs, the estimate in two parts (the extractions before any, the transients
expected and worst case once built; each run gated as si solve gates a channel), a cancel between runs
keeping the finished runs, a failing run kept as its error; the document, the CSVs, the overlays and the
HTML section. And the 4.1 material
ranges in the ``si extract`` document. Synthetic boards only.

Gates (brief 3.6): the series-R plateau (the lattice identity to 1e-9, from the built circuit's own
elements), the cut solves of a non-geometry sweep (solves = one run's; each later run reuses the
nominal's cuts, none looked up: Step E review W M5), the stackup
sweep's hits per variant, the C-load sweep's rise time (sign only), and the corner sweep's ordering from
``ibis_truth`` (ordering only; the synthetic IBIS file imported into a temporary COPPERNICUS_IBIS_LIBRARY,
never the user's)."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import box
from test_si_ibis_production import DRV8, DRV12, IBS_SRC, PKG_SRC, TRUTH, file_ramp_t_r, it, model_entry
from test_si_service import (
    DOC_REL,
    R_OUT_OHM,
    SWING_V,
    T0_S,
    _line_channel,
    _project,
    _solve,
    _unit_problems,
)

from coppernicus import cli
from coppernicus.engine import synthetic as S
from coppernicus.engine.si.ibis import index_ibis_file
from coppernicus.ibis_library import ENV_LIBRARY
from coppernicus.service import ServiceError
from coppernicus.service import ibis as service_ibis
from coppernicus.service import si as service

EXACT = 1e-9                     # GC9: the lattice identity's tolerance (brief 3.6), relative
R_LINE_MM = 150.0                # the series-R board's long line: 2 x its delay leaves a long plateau
R_VALUES = [10.0, 33.0, 68.0]
R1_33 = {"R1": {"resistance_ohm": 33.0, "from_value": "33R", "confirmed": True}}


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    """Every default extraction cache in a temp dir: never the user's cache dir."""
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))


def _r_board(end_pad="1", line_mm=R_LINE_MM):
    """U1.1 (0, 0) -> 1.5 mm of F.Cu -> R1 (pads at 1.5 and 2.5 mm, Value 33R) -> R_LINE_MM of F.Cu -> U2.1,
    over a GND plane on In1.Cu (the synthetic microstrip's stackup and widths): the series resistor at
    the driver, so the wave the line takes is set by r_out, the short stub's R_dc and R. ``end_pad``: the
    ends' pad number (an IBIS [Pin] row for the IBIS tests), ``line_mm`` the long line."""
    g, w, pad = S.SiLine, S.SiLine.W, S.SeriesR.R_PAD
    b = S.SyntheticBoard("si_sweep_r", S.si_stackup())
    b.square_pad("U1", end_pad, "SIG_A", 0.0, 0.0, g.PAD, value="DRIVER")
    for pin, net, x in (("1", "SIG_A", 1.5), ("2", "SIG_B", 2.5)):
        b.square_pad("R1", pin, net, x, 0.0, pad, value="33R", lib_id=S.SeriesR.LIB_ID)
    b.square_pad("U2", end_pad, "SIG_B", 2.5 + line_mm, 0.0, g.PAD, layers=(S.F,), value="RECEIVER")
    b.track("SIG_A", S.F, w, (0.0, 0.0), (1.5, 0.0))
    b.track("SIG_B", S.F, w, (2.5, 0.0), (2.5 + line_mm, 0.0))
    b.zone("GND", S.IN1, box(-5.0, -5.0, line_mm + 8.0, 5.0))
    return b.snapshot()


def _r_channel(name="R", sweep=None, **kw):
    ch = _line_channel(name, series=R1_33, **kw)
    ch["observe"] = ["R1.2"]
    ch["sweep"] = sweep if sweep is not None else {"series_r_ohm": {"R1": R_VALUES}}
    return ch


def _r_project(tmp_path, sweep=None, extra=None, **kw):
    return _project(tmp_path, [_r_channel(sweep=sweep, **kw)], board=_r_board, extra=extra)


def _spy_runs(monkeypatch):
    """Record each transient run of the service: (the run's _Ready, its waves), full precision."""
    seen = []
    real = service.run_corners

    def run(r, *a, **kw):
        out = real(r, *a, **kw)
        seen.append((r, out[2]))
        return out
    monkeypatch.setattr(service, "run_corners", run)
    return seen


def _by_label(doc):
    return {r["label"]: r for r in doc["runs"]}


# ---------------------------------------------------------------------- gate: the series-R plateau

def test_the_series_r_sweep_launches_the_lattice_plateau(tmp_path, monkeypatch, si_row):
    """Gate (brief 3.6): a series-R sweep with a simple driver. For each R the wave the line takes, seen at
    R1.2 between its launch and the first reflection's return, is the lattice's plateau swing x Z0 / (Z0 +
    r_out + R) times the built circuit's R_dc factor, to 1e-9 relative. The expected value takes the
    elements from BuiltChannel (R, the lines' Z0 and delays, the R_dc pieces); r_out is the driver model's.
    On the plateau the 1.5 mm stub before R is at its DC (its reflections and the pads' C decayed: the
    window starts SETTLE_S after the ramp, checked below to be past 21 time constants of every decay, e^-21
    < 1e-9) and the long line is still Z0 to R1.2 (its far end's reflection returns 2 t_line later)."""
    seen = _spy_runs(monkeypatch)
    doc = _solve(_r_project(tmp_path), sweep=["series_r_ohm"])
    assert [r["label"] for r in doc["runs"]] == ["nominal"] + [f"R1 = {r:g} ohm" for r in R_VALUES]
    assert [r["value"].get("resistance_ohm") for r in doc["runs"][1:]] == R_VALUES
    assert len(seen) == 1 + len(R_VALUES)
    settle_s = 0.5e-9
    for (r, waves), want_r in zip(seen, [33.0] + R_VALUES):
        built = r.built
        el = {e.name: e for e in built.circuit.elements}
        lines = {s.net: s for s in built.sections if s.how == "line"}
        assert set(lines) == {"SIG_A", "SIG_B"} and all(s.n_subsections == 1 for s in lines.values())

        def pieces(net, kind, el=el, lines=lines):
            return [el[n] for n in lines[net].elements if n.startswith(kind + ":")]
        (stub,), (line,) = pieces("SIG_A", "line"), pieces("SIG_B", "line")
        r_a = math.fsum(x.r_ohm for x in pieces("SIG_A", "rdc"))
        (r_b,) = [x.r_ohm for x in pieces("SIG_B", "rdc")]
        (part,) = [m for m in built.lumped if m.kind == "part"]
        big_r = el[part.elements[0]].r_ohm
        assert big_r == want_r       # exact: the run sets the part's value as the sweep gives it (copied)
        z0, r_out = line.z0_ohm, r.channel.driver.simple.r_out_ohm
        assert r_out == R_OUT_OHM
        expected = SWING_V * (z0 + r_b) / (r_out + r_a + big_r + r_b + z0)
        brief = SWING_V * z0 / (z0 + r_out + big_r)
        factor = expected / brief                                    # the built circuit's R_dc factor
        decomposed = (z0 + r_b) * (z0 + r_out + big_r) / (z0 * (r_out + r_a + big_r + r_b + z0))
        assert factor == pytest.approx(decomposed, rel=1e-12, abs=0.0)
        # the decays the window must be past: the pads' C and the stub's reflections
        h = waves[0].step_s
        c_max = max(m.values["c_f"] for m in built.lumped if m.kind == "pad")
        tau = c_max * (z0 + r_out + big_r)
        rho = abs((r_out - stub.z0_ohm) / (r_out + stub.z0_ohm)
                  * (big_r + r_b + z0 - stub.z0_ohm) / (big_r + r_b + z0 + stub.z0_ohm))
        trips = math.log(1e9) / -math.log(rho)
        trap = abs((1 - h / (2 * tau)) / (1 + h / (2 * tau)))       # the trapezoid's own decay per step
        assert settle_s > 21 * tau and settle_s > trips * 2 * stub.delay_s
        assert settle_s > h * math.log(1e9) / -math.log(trap)
        (w,) = waves
        t, v = np.asarray(w.times_s), np.asarray(w.voltages_v["R1.2"])
        t_a = T0_S + stub.delay_s + r.t_r_s + settle_s
        t_b = T0_S + stub.delay_s + 2 * line.delay_s - 2 * h
        sel = (t >= t_a) & (t <= t_b)
        assert sel.sum() > 50
        worst = float(np.max(np.abs(v[sel] - expected)))
        si_row("3.6-series-r", worst, EXACT * expected, case=f"R {big_r:g} ohm")
        assert worst <= EXACT * expected, (want_r, worst / expected)
        print(f"\nR = {big_r:g} ohm: plateau {v[sel].mean():.12g} V vs {expected:.12g} V (brief "
              f"{brief:.12g} V x R_dc factor {factor:.9g}); worst {worst / expected:.3g} relative over "
              f"{sel.sum()} samples")


# ---------------------------------------------------------------------- gate: one extraction for R and C

def test_a_non_geometry_sweep_solves_each_cut_once(tmp_path, monkeypatch, si_row):
    """Gate (brief 3.6, A3): a sweep of kinds that change no geometry (series R, C load) extracts once:
    its cut solves are one solve's, and each later run reuses the nominal's cuts, so the hits over the
    later runs are (n - 1) x the cuts. Solves counted at the solver itself (every cut solve, in process)."""
    si_row("3.6-solves-once", case="series R and C load runs")
    from coppernicus.engine.si import extract as X
    solved = []
    real = X._cut_result

    def counted(cut, settings, key):
        solved.append(key)
        return real(cut, settings, key)
    monkeypatch.setattr(X, "_cut_result", counted)
    sweep = {"series_r_ohm": {"R1": R_VALUES}, "c_load_f": [1e-12, 4e-12]}
    path = _r_project(tmp_path, sweep=sweep)
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache-single"))
    single = _solve(path, workers=1)
    one_run = len(solved)
    assert one_run > 0 and single["channels"][0]["extraction"]["counts"]["solves"] > 0
    solved.clear()
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache-sweep"))
    doc = _solve(path, sweep=True, workers=1, out_dir=tmp_path / "sweep")
    runs = doc["runs"]
    assert [r["kind"] for r in runs] == ["nominal"] + ["series_r_ohm"] * 3 + ["c_load_f"] * 2
    assert len(solved) == one_run                                  # the cut solves of one run
    cuts = runs[0]["counts"]["distinct_cuts"]
    assert cuts > 0 and runs[0]["counts"]["solves"] == single["channels"][0]["extraction"]["counts"]["solves"]
    for r in runs[1:]:              # reuse reported as reuse: no cut looked up (Step E review W M5)
        c = r["counts"]
        assert r["extraction_from"] == "nominal" and c["solves"] == 0 and c["cut_hits"] == 0, r["label"]
        assert c["memory_hits"] == c["disk_hits"] == c["misses"] == 0 and c["reused_cuts"] == cuts, r["label"]
    assert runs[0]["counts"]["reused_cuts"] == 0


# ---------------------------------------------------------------------- gate: stackup variants (E4 M4)

VARIANTS = [{"name": "thin", "dielectrics": [{"between": ["F.Cu", "In1.Cu"], "thickness_mm": 0.15}]},
            {"name": "low_k", "dielectrics": [{"between": ["F.Cu", "In1.Cu"], "epsilon_r": 3.6}]},
            {"name": "etched", "copper": {"etch": {"top_width_reduction_mm_per_mm": 1.5}}},
            {"name": "heavy", "copper": {"thickness_mm": {"F.Cu": 0.07}}}]


def _z0(run):
    (sec,) = [s for s in run["channel"]["model"]["sections"] if s["how"] == "line"]
    return sec["z0_ohm"]


def test_a_stackup_sweep_reextracts_each_variant_and_reports_its_hits(tmp_path, si_row):
    """Gate (E4 M4): the stackup sweep re-extracts each variant through the content-addressed cache and
    reports its hit counts per variant (solves, cut hits, distinct cuts and the cache's counters); a second
    sweep solves nothing (its cut hits are its distinct cuts). Each variant reaches the extraction: a
    thinner dielectric or heavier copper lowers Z0, a lower εr or an etch (the variant's extractor setting,
    the Step D fix V carry) raises it."""
    si_row("3.6-stackup-hits", case="four variants")
    path = _project(tmp_path, [_line_channel(limits={"delay_max_s": 1e-9})],
                    extra={"si": {"channels": [_line_channel(limits={"delay_max_s": 1e-9})],
                                  "stackup_variants": VARIANTS}})
    doc = _solve(path, sweep=["stackup_variants"])
    runs = _by_label(doc)
    assert list(runs) == ["nominal"] + [f"variant {v['name']}" for v in VARIANTS]
    nominal = _z0(runs["nominal"])
    assert _z0(runs["variant thin"]) < nominal and _z0(runs["variant heavy"]) < nominal
    assert _z0(runs["variant low_k"]) > nominal and _z0(runs["variant etched"]) > nominal
    keys = set(runs["nominal"]["counts"])
    assert {"solves", "cut_hits", "distinct_cuts", "memory_hits", "disk_hits", "misses"} <= keys
    for label, run in runs.items():
        assert set(run["counts"]) == keys and run["extraction_from"] is None, label
        assert run["counts"]["solves"] > 0 and run["counts"]["distinct_cuts"] > 0, label
        if label != "nominal":
            assert any("stackup variant" in a for a in run["changes"]), label
    again = _by_label(_solve(path, sweep=["stackup_variants"], out_dir=tmp_path / "again"))
    for label, run in again.items():
        c = run["counts"]
        assert c["solves"] == 0 and c["cut_hits"] == c["distinct_cuts"] > 0, (label, c)
        assert _z0(run) == pytest.approx(_z0(runs[label]), rel=EXACT, abs=0.0)


def test_each_extracting_run_walks_its_legs_once(tmp_path, monkeypatch):
    """Step E fix W ruling 2 (review W I3): the sweep's estimate walks each extracting run's legs (the
    nominal and each stackup variant) and that run's extraction reuses those walks: one PathCutter per leg
    per run, and every leg extracted with one."""
    made, given = [], []
    real_cutter, real_extract = service.PathCutter, service.extract_channel

    def cutter(*a, **k):
        made.append(1)
        return real_cutter(*a, **k)

    def extract(*a, **k):
        given.append(k.get("cutter") is not None)
        return real_extract(*a, **k)
    monkeypatch.setattr(service, "PathCutter", cutter)
    monkeypatch.setattr(service, "extract_channel", extract)
    path = _project(tmp_path, [_line_channel()],
                    extra={"si": {"channels": [_line_channel()], "stackup_variants": VARIANTS[:2]}})
    service.si_extract_estimate(path, material_ranges=False)
    legs = len(made)
    assert legs >= 1
    made.clear()
    _solve(path, sweep=["stackup_variants"], workers=1)
    assert len(made) == 3 * legs                    # the nominal and two variants, each leg walked once
    assert given and all(given)


def test_the_sweep_uses_only_the_public_names_of_the_service_and_the_engine():
    """Step E review W I3: ``service/si_sweep.py`` reaches ``service.si`` (S), ``engine.si.variants`` (V),
    ``signal_integrity`` (SI) and the session through their documented names only: no attribute of theirs
    that starts with an underscore."""
    import ast

    import coppernicus.service.si_sweep as sweep_module
    tree = ast.parse(Path(sweep_module.__file__).read_text(encoding="utf-8"))
    private = sorted({f"{n.value.id}.{n.attr}" for n in ast.walk(tree)
                      if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                      and n.value.id in ("S", "V", "SI", "session") and n.attr.startswith("_")})
    assert private == []


def test_a_variant_the_board_cannot_take_is_that_run_s_error(tmp_path):
    """A variant naming a layer the board does not have is its run's error (the others kept)."""
    bad = {"name": "nope", "copper": {"thickness_mm": {"In9.Cu": 0.07}}}
    path = _project(tmp_path, [_line_channel()],
                    extra={"si": {"channels": [_line_channel()], "stackup_variants": [VARIANTS[1], bad]}})
    doc = _solve(path, sweep=True)
    runs = _by_label(doc)
    assert doc["verdict"] == "error" and "channel" in runs["variant low_k"]
    err = runs["variant nope"]["error"]
    assert err["code"] == "invalid_project" and "In9.Cu" in err["message"]


# ---------------------------------------------------------------------- gate: C load (sign only)

def test_the_c_load_sweep_slows_the_receiver_rise(tmp_path, si_row):
    """Gate (brief 3.6, sign only): on an RC-dominated case (a 500 ohm driver into 40 mm of line, 2 t_line
    ~0.5 ns, against r_out x C of 1 to 16 ns) the receiver's rise time grows with the load C, added at the
    receiver's pad on top of its model's own input capacitance."""
    si_row("3.6-c-load", case="RC-dominated receiver")
    driver = {"pin": "U1.1", "confirmed": True,
              "simple": {"r_out_ohm": 500.0, "v_high_v": SWING_V, "edge_10_90_s": 1e-9}}
    loads = [2e-12, 8e-12, 3.2e-11]
    ch = _line_channel(driver=driver, stimulus={"kind": "step", "delay_s": T0_S, "stop_s": 80e-9})
    ch["sweep"] = {"c_load_f": loads}
    doc = _solve(_project(tmp_path, [ch]), sweep=["c_load_f"])
    runs = doc["runs"]
    assert [r["value"].get("c_load_f") for r in runs] == [None] + loads
    rise = [r["channel"]["corners"]["nominal"]["probes"]["U2.1"]["edges"][0]["rise_time_s"] for r in runs]
    assert all(x is not None for x in rise) and all(a < b for a, b in zip(rise, rise[1:])), rise
    assert any("c_load" in a or "load" in a for a in runs[1]["changes"])


# ---------------------------------------------------------------------- the document

@pytest.fixture(scope="module")
def sweep_doc(tmp_path_factory):
    """One sweep of two kinds on the series-R board, with limits that pass (shared by the document tests)."""
    tmp = tmp_path_factory.mktemp("sweep")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache-sweep")))
        path = _r_project(tmp, sweep={"series_r_ohm": {"R1": [22.0, 47.0]}, "c_load_f": [3e-12]},
                          limits={"overshoot_v": 2.0, "delay_max_s": 5e-9})
        return _solve(path, sweep=True)


def test_the_sweep_document_has_its_parts_with_a_unit_in_every_key(sweep_doc):
    """A5, D9: kind si_sweep, the channel, the kinds, the runs in order (the nominal first, then each kind's
    values), each with its kind, value, changes, extraction counts and the channel's solve document (its
    corners, measurements, verdicts and accuracy); the comparison rows; the files; JSON with a unit in
    every number's key; the summary file is the document."""
    doc = sweep_doc
    assert doc["kind"] == "si_sweep" and doc["channel"] == "R"
    assert doc["kinds"] == ["series_r_ohm", "c_load_f"]
    assert [r["label"] for r in doc["runs"]] == ["nominal", "R1 = 22 ohm", "R1 = 47 ohm", "c_load = 3e-12 F"]
    assert [r["value"] for r in doc["runs"]] == [{}, {"ref": "R1", "resistance_ohm": 22.0},
                                                 {"ref": "R1", "resistance_ohm": 47.0}, {"c_load_f": 3e-12}]
    for run in doc["runs"]:
        ch = run["channel"]
        assert ch["corners"]["nominal"]["verdicts"] and run["verdict"] == ch["verdict"]
        assert ch["corners"]["nominal"]["accuracy"]["timestep_err_v"] is not None
        assert run["changes"] and run["counts"]["distinct_cuts"] > 0
    # R = 22 and 47 ohm ring back; at 33 ohm and with the C load the edge is monotonic: its ringback margin
    # has no value and no limit is set for it, so it is informational (Step E review W I4, coordinator
    # ruling) and holds nothing back: every run passes on its judged items, and so does the sweep
    assert [r["verdict"] for r in doc["runs"]] == ["pass", "pass", "pass", "pass"]
    assert doc["verdict"] == "pass" and not doc["failed"] and doc["not_judged"] == []
    monotonic = [v for v in doc["runs"][0]["channel"]["corners"]["nominal"]["verdicts"]
                 if v["item"] == "ringback_margin_v" and v["probe"] == "U2.1"]
    assert monotonic and all(v["value"] is None and v["limit"] is None and "monotonic" in v["reason"]
                             for v in monotonic)
    assert not _unit_problems(doc), _unit_problems(doc)
    assert json.loads(Path(doc["summary_file"]).read_text(encoding="utf-8")) == doc
    assert any("D9" in a and "one kind at a time" in a for a in doc["assumptions"])


def test_a_run_s_channel_document_states_its_own_extraction_and_resistance(sweep_doc):
    """GC4: a run that reuses the nominal extraction never shows the nominal's solves or resistance as its
    own: its channel's extraction counts are the run's (one definition across the sweep: solves 0 here),
    and a series R run's part has the resistance it ran with, the board's beside it; the built model
    agrees."""
    for run in sweep_doc["runs"]:
        assert run["channel"]["extraction"]["counts"] == run["counts"]
    runs = _by_label(sweep_doc)
    assert runs["R1 = 22 ohm"]["channel"]["extraction"]["counts"]["solves"] == 0
    used = {"nominal": 33.0, "R1 = 22 ohm": 22.0, "R1 = 47 ohm": 47.0, "c_load = 3e-12 F": 33.0}
    for label, r in used.items():
        (part,) = runs[label]["channel"]["extraction"]["series_parts"]
        (lumped,) = [x for x in runs[label]["channel"]["model"]["lumped"] if x["kind"] == "part"]
        assert part["resistance_ohm"] == pytest.approx(r, rel=1e-9)
        assert lumped["values"]["r_ohm"] == pytest.approx(r, rel=1e-9)
        assert part.get("nominal_resistance_ohm", 33.0) == pytest.approx(33.0, rel=1e-9)
    (part,) = runs["R1 = 22 ohm"]["channel"]["extraction"]["series_parts"]
    assert part["nominal_resistance_ohm"] == pytest.approx(33.0, rel=1e-9)


def test_the_estimate_gives_the_extractions_and_the_expected_and_worst_case_transients(sweep_doc):
    """Step E review W I1: the estimate in two parts. The extractions (before any: the nominal's own, the
    later runs reusing it) and, per run, its first pair, its expected steps (rule D: the first run's own
    acceptance, each later run one run per corner at the first run's start step) and its worst case (it
    repeats its acceptance), the totals of both (sums, exact integers), the largest run's memory, and no
    revised total unless the first run's acceptance halved its step. Times: document floats, each rounded
    once to 7 significant digits (DOC_REL of itself): a sum of rounded positive times, or a rounded product
    of a rounded per-step figure, agrees within 2 x DOC_REL."""
    est = sweep_doc["estimate"]
    rows = est["runs"]
    assert [e["run"] for e in rows] == [r["label"] for r in sweep_doc["runs"]]
    total = est["total"]
    for key in ("expected", "worst_case"):
        assert total[key]["steps"] == sum(e[key]["steps"] for e in rows)
        assert total[key]["time_s"] == pytest.approx(math.fsum(e[key]["time_s"] for e in rows),
                                                     rel=2 * DOC_REL, abs=0.0)
    first, later = rows[0], rows[1:]
    assert first["repeats_acceptance"] and first["expected"]["steps"] == first["worst_case"]["steps"]
    for e in later:
        assert not e["repeats_acceptance"] and e["expected"]["steps"] < e["worst_case"]["steps"], e["run"]
        assert e["expected"]["steps"] == e["corner_count"] * math.ceil(e["stop_s"] / first["start_step_s"]
                                                                        - 1e-9), e["run"]
        assert e["worst_case"]["time_s"] == pytest.approx(e["worst_case"]["steps"] * e["time_per_step_s"],
                                                          rel=2 * DOC_REL, abs=0.0)
    assert total["memory_bytes"] == max(e["memory_bytes"] for e in rows)
    assert total["runs_over_budget"] == []
    assert "4 run(s)" in est["text"] and "expected" in est["text"] and "worst case" in est["text"]
    ext = est["extraction"]
    assert [r["run"] for r in ext["runs"]] == [r["label"] for r in sweep_doc["runs"]]
    assert ext["runs"][0]["cuts_to_solve"] == ext["total"]["cuts_to_solve"] > 0      # a cold cache
    assert all(r["extraction_from"] == "nominal" for r in ext["runs"][1:])
    assert "before any run" in ext["text"] and "at most" in ext["text"]
    halved = sweep_doc["rule_d"]["halvings"] > 0
    assert (est["revised"] is not None) == halved


def test_rule_d_reuses_the_first_run_s_step_and_says_so(sweep_doc):
    """A3, rule D: the step accepted at the first run is reused by every later run (one run each); the
    document states that every run's timestep error is the first run's estimate."""
    runs = sweep_doc["runs"]
    first = runs[0]["channel"]["corners"]["nominal"]
    assert first["reused"] is False
    for run in runs[1:]:
        c = run["channel"]["corners"]["nominal"]
        assert c["reused"] is True and c["step_s"] == first["step_s"], run["label"]
    d = sweep_doc["rule_d"]
    assert d["accepted_step_s"] == first["step_s"] and d["accepted_in"] == "nominal"
    assert "first run" in d["text"] and "timestep error" in d["text"]


def test_the_sweep_writes_its_comparison_waves_and_overlays(sweep_doc):
    """The comparison (per run, corner, probe and edge: the measurements, the delay, the run's verdict and
    accuracy) in the document and as CSV; the waveforms of every run in one CSV (a run column); one overlay
    PNG per kind (the nominal and that kind's runs)."""
    doc = sweep_doc
    files = doc["files"]
    rows = doc["comparison"]
    probes = doc["runs"][0]["channel"]["probes"]
    assert len(rows) == len(doc["runs"]) * len(probes)              # one edge per probe (a step)
    assert {r["run"] for r in rows} == {r["label"] for r in doc["runs"]}
    rx = [r for r in rows if r["probe"] == "U2.1"]
    assert all(r["delay_50_s"] is not None for r in rx)
    assert [r["verdict"] for r in rx] == [r["verdict"] for r in doc["runs"]]
    with open(files["comparison_csv"], encoding="utf-8") as f:
        table = list(csv.DictReader(f))
    assert len(table) == len(rows) and {"run", "kind", "corner", "probe", "edge_index", "overshoot_v",
                                        "rise_time_s", "delay_50_s", "step_s", "verdict"} <= set(table[0])
    with open(files["waveform_csv"], encoding="utf-8") as f:
        reader = csv.reader(f)
        head = next(reader)
        labels = {row[0] for row in reader}
    assert head[:3] == ["run", "corner", "time_s"] and labels == {r["label"] for r in doc["runs"]}
    assert set(files["overlay_png"]) == {"series_r_ohm", "c_load_f"}
    for png in files["overlay_png"].values():
        assert Path(png).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------------- estimate, cancel, errors

def _single_first_pair(path):
    """The nominal channel's first pair as si solve sizes it (grid steps)."""
    return _solve(path)["estimate"]["channels"][0]["transient"]["steps"]


def test_runs_that_each_fit_the_run_budget_run_whatever_their_sum(tmp_path, monkeypatch):
    """Step E review W I1: the sweep gates each run as si solve gates a channel (its first pair against
    the one-run budget), never the sum of its runs: four runs that each fit run without confirm_large
    even though their steps in all exceed the budget; the totals say so, ungated."""
    from coppernicus.engine.si import solve as so
    path = _r_project(tmp_path)
    one = _single_first_pair(path)
    monkeypatch.setattr(so, "DEFAULT_MAX_STEPS", one + 1)
    doc = _solve(path, sweep=True)
    total = doc["estimate"]["total"]
    assert len(doc["runs"]) == 4 and all("channel" in r for r in doc["runs"])
    assert total["max_steps"] == one + 1 and total["runs_over_budget"] == []
    assert total["worst_case"]["steps"] > total["expected"]["steps"] > one + 1        # the sum is over it


def test_a_run_over_the_run_budget_is_refused_before_any_transient(tmp_path, monkeypatch):
    """Step E review W I1: a run whose first pair exceeds the one-run budget is refused as soon as it is
    built, before any transient runs (solve_too_large; the message names the run, the hint confirm_large);
    confirm_large lifts it and the estimate lists the runs over the budget."""
    from coppernicus.engine.si import solve as so
    path = _r_project(tmp_path)
    one = _single_first_pair(path)
    monkeypatch.setattr(so, "DEFAULT_MAX_STEPS", one - 1)
    ran = []
    real = service.run_corners
    monkeypatch.setattr(service, "run_corners", lambda *a, **k: (ran.append(1), real(*a, **k))[1])
    with pytest.raises(ServiceError) as e:
        _solve(path, sweep=True)
    assert e.value.code == "solve_too_large" and "run nominal" in e.value.message
    assert "before any transient" in e.value.message and "confirm_large" in e.value.hint
    assert ran == []
    doc = _solve(path, sweep=True, confirm_large=True)
    assert all("channel" in r for r in doc["runs"])
    assert doc["estimate"]["total"]["runs_over_budget"] == [r["label"] for r in doc["runs"]]


def test_the_extraction_estimate_is_said_before_any_extraction(tmp_path, monkeypatch):
    """Step E review W I1 and M2: ``said`` hears the sweep's extraction estimate before any cut is solved
    (the nominal and each stackup variant, each its own cuts to solve on a cold cache), then the
    transients' once every run is built, before any transient, and a revised total only once the first
    run's acceptance halved its step; no run's own estimate (one line per part of the sweep's)."""
    from coppernicus.engine.si import extract as X
    events = []
    real_cut, real_run = X._cut_result, service.run_corners
    monkeypatch.setattr(X, "_cut_result", lambda *a, **k: (events.append("cut"), real_cut(*a, **k))[1])
    monkeypatch.setattr(service, "run_corners", lambda *a, **k: (events.append("run"), real_run(*a, **k))[1])
    path = _project(tmp_path, [_line_channel()],
                    extra={"si": {"channels": [_line_channel()], "stackup_variants": VARIANTS[:2]}})
    said = []

    def hear(name, est):
        events.append(est["stage"])
        said.append(est)
    doc = _solve(path, sweep=["stackup_variants"], said=hear, workers=1)
    stages = [e for e in events if e not in ("cut", "run")]
    revised = doc["estimate"]["revised"]
    assert stages == ["sweep_extraction", "sweep"] + (["sweep_revised"] if revised else [])
    assert (revised is not None) == (doc["rule_d"]["halvings"] > 0)
    if revised:                                     # heard once the first run is solved, before the next
        first = events.index("run")
        assert first < events.index("sweep_revised") < events.index("run", first + 1)
    assert events[0] == "sweep_extraction" and "cut" in events
    assert events.index("sweep") > max(i for i, e in enumerate(events) if e == "cut")
    assert events.index("sweep") < events.index("run")
    ext = said[0]["extraction"]
    assert [r["run"] for r in ext["runs"]] == ["nominal", "variant thin", "variant low_k"]
    assert all(r["cuts_to_solve"] > 0 for r in ext["runs"])
    assert ext["total"]["cuts_to_solve"] == sum(r["cuts_to_solve"] for r in ext["runs"])
    # the time counts the relevance-distance solves too, so the rows and the text name them (FX-E)
    rel = sum(r["relevance_to_solve_count"] for r in ext["runs"])
    assert ext["total"]["relevance_to_solve_count"] == rel
    assert (f"and {rel} relevance-distance cut(s)" in ext["text"]) == (rel > 0)
    assert doc["estimate"]["extraction"] == ext


def test_the_revised_total_counts_the_halved_step():
    """Step E review W I1: once the first run's acceptance halved its step, the expected total again:
    the first run's acceptance as run and its later corners at the accepted step, each later run at the
    accepted step (one run per corner), a run that repeats its acceptance at its own figure (exact
    integers); none when the step was not halved."""
    from types import SimpleNamespace as NS

    from coppernicus.service import si_sweep as sw
    rows = [{"run": "nominal", "stop_s": 10e-9, "corner_count": 3, "repeats_acceptance": True,
             "expected": {"steps": 9000}, "time_per_step_s": 1e-6},
            {"run": "a", "stop_s": 10e-9, "corner_count": 3, "repeats_acceptance": False,
             "expected": {"steps": 3000}, "time_per_step_s": 1e-6},
            {"run": "b", "stop_s": 10e-9, "corner_count": 3, "repeats_acceptance": True,
             "expected": {"steps": 7000}, "time_per_step_s": 1e-6},
            {"run": "c", "error": "solve_failed"}]
    estimate = {"runs": rows, "total": {"expected": {"steps": 19000}}}
    done = [NS(ready=NS(start=NS(h0_s=10e-12)))]
    halved = NS(step_s=5e-12, halvings=1, estimate=NS(steps=6000))
    r = sw._revised(estimate, done, halved, "CH")
    assert r["expected"]["steps"] == (6000 + 2 * 2000) + 3 * 2000 + 7000
    assert r["accepted_step_s"] == 5e-12 and r["halvings"] == 1             # copied, exact
    assert "halved the step 1 time(s)" in r["text"] and "was 19000" in r["text"]
    assert sw._revised(estimate, done, NS(step_s=10e-12, halvings=0, estimate=NS(steps=2000)), "CH") is None


def test_a_cancel_between_runs_keeps_the_finished_runs(tmp_path):
    """Step E review W M9 (a multi-run call never loses finished runs): a cancel between runs writes the
    finished runs' document with the cancel stated, each run not solved a cancelled error, the sweep's
    verdict error (exit 2)."""
    heard = []
    doc = _solve(_r_project(tmp_path), sweep=True, progress=heard.append,
                 cancelled=lambda: any("run 2 of 4" in m for m in heard))
    runs = doc["runs"]
    assert doc["verdict"] == "error" and cli._exit_for_si(doc) == 2
    assert doc["cancelled"]["finished_count"] == 1 and doc["cancelled"]["run_count"] == 4
    assert "cancelled after 1 of 4" in doc["verdict_note"].lower()
    assert "channel" in runs[0] and runs[0]["verdict"] != "error"
    assert [r["error"]["code"] for r in runs[1:]] == ["cancelled"] * 3
    assert [x["run"] for x in doc["errors"]] == [r["label"] for r in runs[1:]]
    assert Path(doc["files"]["waveform_csv"]).is_file() and Path(doc["summary_file"]).is_file()
    assert any("transient" in m for m in heard)


def test_a_cancel_before_the_first_run_is_solved_is_the_call_s_cancelled(tmp_path):
    """Nothing finished, nothing to keep: a cancel before the first run is solved (here while it is
    prepared) is the call's cancelled error, as si solve's."""
    heard = []
    with pytest.raises(ServiceError) as e:
        _solve(_r_project(tmp_path), sweep=True, progress=heard.append,
               cancelled=lambda: any("run 1 of 4" in m for m in heard))
    assert e.value.code == "cancelled"


def test_a_failing_run_is_its_error_and_the_finished_runs_are_kept(tmp_path, monkeypatch):
    """Brief 3.6: a run that fails (over the run budget while it runs, or an engine error) is reported as
    that run's error; the finished runs are kept and written; the sweep's verdict is error (exit 2)."""
    real = service.run_corners

    def run(r, *a, **kw):
        value = next((m.values.get("r_ohm") for m in r.built.lumped if m.kind == "part"), None)
        if value == 33.0 and kw.get("reuse") is not None:
            raise ServiceError("solve_too_large", "R, corner nominal: over the run budget", "the hint")
        if value == 68.0:
            raise RuntimeError("the engine broke")
        return real(r, *a, **kw)
    monkeypatch.setattr(service, "run_corners", run)
    doc = _solve(_r_project(tmp_path), sweep=True)
    runs = _by_label(doc)
    assert doc["verdict"] == "error"
    assert runs["R1 = 33 ohm"]["error"]["code"] == "solve_too_large"
    assert runs["R1 = 33 ohm"]["verdict"] == "error"
    assert runs["R1 = 68 ohm"]["error"]["code"] == "solve_failed"
    assert "engine broke" in runs["R1 = 68 ohm"]["error"]["message"]
    assert "channel" in runs["nominal"] and "channel" in runs["R1 = 10 ohm"]
    assert Path(doc["files"]["waveform_csv"]).is_file()
    assert [x["run"] for x in doc["errors"]] == ["R1 = 33 ohm", "R1 = 68 ohm"]


@pytest.mark.parametrize("sweep, channel_sweep, words", [
    (["bogus"], None, "no sweep kind bogus"),
    (["corners"], None, "defines no corners"),
    (["corners"], None, "simple"),
    (["buffers"], None, "defines no buffers"),
    (["c_load_f"], None, "defines no c_load_f"),
    (True, {}, "defines no sweep"),
    ({"series_r_ohm": {"R1": [22.0]}}, None, "kinds"),
    (["series_r_ohm"], {"series_r_ohm": {"R9": [22.0]}}, "R9 is not a series part"),
])
def test_a_sweep_the_channel_does_not_define_is_refused(tmp_path, sweep, channel_sweep, words):
    """The kinds come from the project (the channel's sweep: and si.stackup_variants): a kind the channel
    does not define, or a value list naming a part that is not one of its series resistors, is refused
    before anything is extracted."""
    path = _r_project(tmp_path, sweep=channel_sweep)
    with pytest.raises(ServiceError) as e:
        _solve(path, sweep=sweep)
    assert e.value.code == "invalid_input" and words in e.value.message + e.value.hint, e.value.message


def test_a_sweep_takes_one_channel(tmp_path, monkeypatch):
    """A sweep runs one channel: none named on a project of several is refused before any channel is
    planned (Step E review W M7: no net graph built for the refusal)."""
    path = _project(tmp_path, [_r_channel("A"), _r_channel("B")], board=_r_board)
    planned = []
    real = service._plan
    monkeypatch.setattr(service, "_plan", lambda *a, **k: (planned.append(1), real(*a, **k))[1])
    with pytest.raises(ServiceError) as e:
        _solve(path, sweep=True)
    assert e.value.code == "invalid_input" and "--channel" in e.value.hint
    assert "name the channel to sweep" in e.value.message and planned == []
    doc = _solve(path, channel="B", sweep=["series_r_ohm"])
    assert doc["channel"] == "B" and len(doc["runs"]) == 4


# ---------------------------------------------------------------------- CLI, HTML and MCP

def test_the_cli_runs_the_sweep_with_its_report_and_verdict_table(tmp_path, capsys):
    """CLI ``si sweep``: the document as JSON (or text), ``--kind`` the kinds, ``--csv`` the verdict table
    with a run column (every item that decides the exit, Step D review S I1), ``--html`` the offline page
    with the comparison table and the overlays; the exit code from the verdict (2, 1, 3, 0)."""
    path = _r_project(tmp_path, sweep={"series_r_ohm": {"R1": [22.0]}, "c_load_f": [3e-12]},
                      limits={"overshoot_v": 2.0, "delay_max_s": 0.1e-9})          # the delay fails
    out = tmp_path / "out"
    code = cli.main(["si", "sweep", str(path), "--json", "--out", str(out), "--kind", "series_r_ohm",
                     "--csv", str(tmp_path / "v.csv"), "--html", str(tmp_path / "r.html")])
    doc = json.loads(capsys.readouterr().out)
    assert code == 1 and doc["verdict"] == "fail" and doc["kinds"] == ["series_r_ohm"]
    assert [r["label"] for r in doc["runs"]] == ["nominal", "R1 = 22 ohm"]
    with open(tmp_path / "v.csv", encoding="utf-8") as f:
        table = list(csv.DictReader(f))
    assert {r["run"] for r in table} == {"nominal", "R1 = 22 ohm"}
    assert any(r["verdict"] == "fail" and r["item"] == "delay_50_s" for r in table)      # delay_max_s's
    page = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "R1 = 22 ohm" in page and "data:image/png;base64," in page and "Comparison" in page
    assert doc["report_file"].endswith("r.html") and doc["csv_file"].endswith("v.csv")
    assert "corner nominal, edge 0 (rising)" in page                       # Step E review W M3
    code = cli.main(["si", "sweep", str(path), "--out", str(out)])
    text = capsys.readouterr().out
    assert code == 1 and "SI sweep" in text and "c_load = 3e-12 F" in text and "Summary:" in text
    fails = [x for x in text.splitlines() if x.lstrip().startswith("FAIL ")]
    assert fails and all(", corner nominal, edge " in x and "(rising)" in x for x in fails)      # M3
    estimates = [x for x in text.splitlines() if x.startswith("Estimate")]                    # M2: once each
    assert len(estimates) == 2 + ("Estimate revised" in text), estimates
    assert "its extractions before any run" in estimates[0] and "its transients" in estimates[1]
    assert cli.main(["si", "sweep", str(path), "--html", str(tmp_path / "r.txt")]) == 2


def test_the_mcp_tool_runs_the_sweep_behind_the_estimate(tmp_path, monkeypatch):
    """MCP ``si_sweep`` (WRITES_FILE, heavy): the service's document; over this machine's memory it is
    refused (solve_too_large, with the estimate) unless confirm_large."""
    from test_mcp import call, run_with_client
    (tmp_path / "p").mkdir()
    path = _r_project(tmp_path / "p", sweep={"c_load_f": [3e-12]})
    direct = service.solve_si(path, sweep=True, out_dir=tmp_path / "direct")

    async def scenario(client):
        tools = {t.name: t for t in (await client.list_tools()).tools}
        swept = await call(client, "si_sweep", project_path=str(path))
        monkeypatch.setattr(service, "machine_memory_bytes", lambda: 1000)
        large = await client.call_tool("si_sweep", {"project_path": str(path)})
        confirmed = await call(client, "si_sweep", project_path=str(path), confirm_large=True)
        return tools, swept, large, confirmed
    tools, swept, large, confirmed = run_with_client(tmp_path, scenario)
    assert tools["si_sweep"].annotations == tools["si_solve"].annotations
    assert "confirm_large" in json.dumps(tools["si_sweep"].input_schema)
    assert [r["label"] for r in swept["runs"]] == [r["label"] for r in direct["runs"]]
    assert swept["verdict"] == direct["verdict"]
    err = json.loads(large.content[0].text)["error"]
    assert large.is_error and err["code"] == "solve_too_large"
    assert [r["label"] for r in confirmed["runs"]] == [r["label"] for r in direct["runs"]]


# ---------------------------------------------------------------------- si extract: the 4.1 ranges

def test_si_extract_shows_each_assumed_material_s_range(tmp_path):
    """Task 4.1 carried into the service (D6): the ``si extract`` document gives, per channel, each cited
    default's range (its value, range, what it moves, the percentages, the line of text labelled
    UNVERIFIED) and the ranges' assumptions; a unit in every key."""
    from test_si_cli import _unit_problems as extract_unit_problems
    doc = service.si_extract(_project(tmp_path, [_line_channel()]), out_dir=tmp_path / "x", workers=1)
    (ch,) = doc["channels"]
    ranges = ch["material_ranges"]
    assert ranges and all("UNVERIFIED" in r["text"] for r in ranges)
    keys = {r["key"] for r in ranges}
    assert "copper_resistivity_ohm_m" in keys and any(k.startswith("loss_tangent:") for k in keys)
    rho = next(r for r in ranges if r["key"] == "copper_resistivity_ohm_m")
    assert rho["resistivity_low_ohm_m"] < rho["resistivity_ohm_m"] < rho["resistivity_high_ohm_m"]
    assert rho["r_dc_minus_pct"] > 0 and rho["r_dc_plus_pct"] > 0 and rho["source"] == "default"
    tan = next(r for r in ranges if r["key"].startswith("loss_tangent:"))
    assert tan["loss_tangent_low"] < tan["loss_tangent"] < tan["loss_tangent_high"]
    assert set(tan["low_end"]["counts"]) == set(tan["high_end"]["counts"])
    assert any("material ranges (spec D6)" in a for a in doc["assumptions"])
    assert not extract_unit_problems(doc), extract_unit_problems(doc)


# ---------------------------------------------------------------------- part 2: the IBIS kinds

IBIS_PAD = "A2"                  # a [Pin] row of the synthetic component without R/L/C (its [Package])
IBIS_LINE_MM = 40.0
SELECTOR = "SYN_IO33_SEL"        # a [Model Selector] of DRV12 then DRV8, written into a temp copy only


@pytest.fixture(scope="module")
def ibis_library(tmp_path_factory):
    """A temporary IBIS library with the synthetic .ibs (and its .pkg) imported, as a user does; and a copy
    of the file with a [Model Selector] (as test_si_ibis_assembly builds one), imported too."""
    folder = tmp_path_factory.mktemp("sweep-ibis") / "library"
    src = tmp_path_factory.mktemp("sweep-ibis-selector")
    text = IBS_SRC.read_text(encoding="utf-8")
    model = f"[Model]          {DRV12}\n"
    assert text.count(model) == 1
    selector = src / "synthetic_io33_sel.ibs"
    block = f"[Model Selector] {SELECTOR}\n{DRV12}   12 mA\n{DRV8}    8 mA\n|\n"
    selector.write_text(text.replace(model, block + model), encoding="utf-8")
    (src / PKG_SRC.name).write_bytes(PKG_SRC.read_bytes())
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(ENV_LIBRARY, str(folder))
        service_ibis.import_ibis(IBS_SRC)
        service_ibis.import_ibis(selector)
    return {"folder": folder, "selector": selector}


@pytest.fixture
def ibis(ibis_library, monkeypatch):
    monkeypatch.setenv(ENV_LIBRARY, str(ibis_library["folder"]))
    return ibis_library


def _ibis_channel(sweep=None, *, buffer=DRV12, corners=None, **kw):
    """The series-R channel with the synthetic IBIS buffer at both ends (model ``io``)."""
    ch = _line_channel("IO", series=R1_33, driver_pin=f"U1.{IBIS_PAD}", receiver_pin=f"U2.{IBIS_PAD}", **kw)
    ch["driver"] = {"pin": f"U1.{IBIS_PAD}", "confirmed": True, "model": "io", "buffer": buffer}
    if corners is not None:
        ch["driver"]["corners"] = list(corners)
    ch["receivers"] = [{"pin": f"U2.{IBIS_PAD}", "confirmed": True, "model": "io", "buffer": DRV12,
                        "thresholds": "jesd8_lvcmos33"}]
    ch["observe"] = ["R1.2"]
    if sweep is not None:
        ch["sweep"] = sweep
    return ch


def _ibis_project(tmp_path, sweep=None, *, models=None, variants=None, **kw):
    si = {"models": models or [model_entry()], "channels": [_ibis_channel(sweep, **kw)]}
    if variants:
        si["stackup_variants"] = variants
    return _project(tmp_path, [], board=lambda: _r_board(IBIS_PAD, IBIS_LINE_MM), extra={"si": si})


def _probe_edge(run, corner, pin, key):
    return run["channel"]["corners"][corner]["probes"][pin]["edges"][0][key]


def test_gate_the_corner_sweep_orders_the_corners_as_the_truth_ramp(ibis, tmp_path, si_row):
    """Gate (brief 3.6): the corner sweep's ordering from ``ibis_truth`` (ordering only). Corners are the
    default kind of an IBIS channel (D9: every IBIS simulation runs typ, min and max) and, each IBIS run
    being solved over its corners (Q1 a), the kind adds no run: it is the nominal compared across its
    corners. The corners fastest to slowest: the production t_r of each and the driver pad's 10-90 % rise
    in the comparison rows, against the truth's [Ramp] 20-80 % times; rule D: the shortest edge's corner
    (max) accepts, the others reuse."""
    si_row("3.6-corner-order", case="typ, min, max")
    doc = _solve(_ibis_project(tmp_path), sweep=True)
    assert doc["kinds"] == ["corners"] and [r["label"] for r in doc["runs"]] == ["nominal"]
    (run,) = doc["runs"]
    assert list(run["channel"]["corners"]) == list(it.CORNERS)
    truth = {c: min(TRUTH.ramp(e, c).dt_s for e in it.EDGES) for c in it.CORNERS}
    order = sorted(it.CORNERS, key=truth.get)
    assert order == ["max", "typ", "min"]
    drv = run["channel"]["model"]["driver"]
    assert sorted(it.CORNERS, key=lambda c: drv["corners"][c]["t_r_s"]) == order
    rise = {r["corner"]: r["rise_time_s"] for r in doc["comparison"]
            if r["probe"] == drv["pin"] and r["edge_index"] == 0}
    assert set(rise) == set(it.CORNERS)
    assert sorted(it.CORNERS, key=rise.get) == sorted(it.CORNERS, key=lambda c: TRUTH.ramp("rising", c).dt_s)
    corners = run["channel"]["corners"]
    assert corners["max"]["reused"] is False and corners["typ"]["reused"] and corners["min"]["reused"]
    assert Path(doc["files"]["overlay_png"]["corners"]).is_file()
    assert not _unit_problems(doc), _unit_problems(doc)       # GC3, the elements per corner included
    counts = run["channel"]["model"]["circuit_element_count"]
    assert set(counts) == set(it.CORNERS) and all(isinstance(n, int) and n > 0 for n in counts.values())


def test_a_variant_needing_a_smaller_step_searches_once_and_its_corners_reuse_it(ibis, tmp_path):
    """Notes, rule D: a variant whose shortest line delay needs a smaller start step gets its own h search,
    stated in its run: once, at its first corner (the shortest edge), its later corners reusing that
    run's own step, as its estimate row counts it (its own first pair and its later corners). And the
    stackup kind on an IBIS channel: the variant extracted on its own (its counts), a lower εr raising Z0."""
    doc = _solve(_ibis_project(tmp_path, variants=[VARIANTS[1]]), sweep=["stackup_variants"])
    runs = _by_label(doc)
    nominal, low_k = runs["nominal"], runs["variant low_k"]
    h_first = doc["rule_d"]["accepted_step_s"]
    corners = low_k["channel"]["corners"]
    first = corners["max"]
    assert first["reused"] is False and first["step_s"] < h_first
    assert any("rule D" in w and "below" in w for w in first["warnings"])
    for c in ("typ", "min"):
        assert corners[c]["reused"] is True, c
        assert corners[c]["step_s"] == pytest.approx(first["step_s"], rel=EXACT, abs=0.0), c
    assert all(nominal["channel"]["corners"][c]["step_s"] == pytest.approx(h_first, rel=EXACT, abs=0.0)
               for c in it.CORNERS)
    (row,) = [r for r in doc["estimate"]["runs"] if r["run"] == "variant low_k"]
    assert row["repeats_acceptance"] is True and row["start_step_s"] < h_first
    assert low_k["extraction_from"] is None and low_k["counts"]["solves"] >= 1
    z0 = {r["label"]: [x["z0_ohm"] for x in r["channel"]["model"]["sections"] if x["how"] == "line"]
          for r in (nominal, low_k)}
    assert len(z0["nominal"]) == len(z0["variant low_k"]) == 2
    assert all(v > n for v, n in zip(z0["variant low_k"], z0["nominal"]))


def test_the_sweep_corners_are_every_run_s_corners(ibis, tmp_path):
    """The channel's sweep corners (``sweep: corners``, None: the driver's) are the corners every run of
    the sweep is solved at, whatever kinds run: the rows compare like for like."""
    path = _ibis_project(tmp_path, {"corners": ["min", "max"], "c_load_f": [5e-12]})
    for kinds, out in ((True, "all"), (["c_load_f"], "c_load")):
        doc = _solve(path, sweep=kinds, out_dir=tmp_path / out)
        assert [r["label"] for r in doc["runs"]] == ["nominal", "c_load = 5e-12 F"]
        assert all(list(r["channel"]["corners"]) == ["min", "max"] for r in doc["runs"])
        assert doc["kinds"] == (["corners", "c_load_f"] if kinds is True else ["c_load_f"])


def test_the_part_1_kinds_change_an_ibis_channel_and_solve_its_cuts_once(ibis, tmp_path, monkeypatch):
    """Series R and C load on an IBIS channel (GC4: the run solves what its document says): each run's
    circuit has its value (the model's lumped part and C load), its waveform differs from the nominal's
    at every corner, and the cuts are solved once for the sweep (the single run's count), each later run
    reusing the nominal extraction (solves 0, hits = the nominal's distinct cuts); rule D across the runs
    and corners."""
    from coppernicus.engine.si import extract as X
    solved = []
    real = X._cut_result

    def counted(cut, settings, key):
        solved.append(key)
        return real(cut, settings, key)
    monkeypatch.setattr(X, "_cut_result", counted)
    path = _ibis_project(tmp_path, {"series_r_ohm": {"R1": [5.0]}, "c_load_f": [5e-12]})
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache-single"))
    single = _solve(path, workers=1)
    one_run = len(solved)
    assert one_run > 0 and single["channels"][0]["verdict"] != "error"
    solved.clear()
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache-sweep"))
    doc = _solve(path, sweep=["series_r_ohm", "c_load_f"], workers=1, out_dir=tmp_path / "sweep")
    assert len(solved) == one_run
    runs = _by_label(doc)
    assert list(runs) == ["nominal", "R1 = 5 ohm", "c_load = 5e-12 F"]
    cuts = runs["nominal"]["counts"]["distinct_cuts"]
    for label in ("R1 = 5 ohm", "c_load = 5e-12 F"):
        run = runs[label]
        assert run["extraction_from"] == "nominal" and run["counts"]["solves"] == 0
        assert run["counts"]["cut_hits"] == 0 and run["counts"]["reused_cuts"] == cuts      # W M5
        assert list(run["channel"]["corners"]) == list(it.CORNERS)
        assert all(c["reused"] for c in run["channel"]["corners"].values()), label
    (part,) = [x for x in runs["R1 = 5 ohm"]["channel"]["model"]["lumped"] if x["kind"] == "part"]
    assert part["values"]["r_ohm"] == pytest.approx(5.0, rel=EXACT)
    assert any(x["kind"] == "c_load" for x in runs["c_load = 5e-12 F"]["channel"]["model"]["lumped"])
    rx = f"U2.{IBIS_PAD}"
    for c in it.CORNERS:
        r_nom = _probe_edge(runs["nominal"], c, "R1.2", "v_max_v")
        assert abs(_probe_edge(runs["R1 = 5 ohm"], c, "R1.2", "v_max_v") - r_nom) > 1e-3, c
        assert (_probe_edge(runs["c_load = 5e-12 F"], c, rx, "rise_time_s")
                > _probe_edge(runs["nominal"], c, rx, "rise_time_s")), c


def test_a_buffer_sweep_runs_each_named_buffer(ibis, tmp_path):
    """Buffers (D9 drive/slew, spec: a list of model names): each named buffer replaces the driver's,
    resolved as the driver's ``buffer:`` key is; the run names the [Model] it used, its edge is that
    model's (the file's [Ramp] per corner, exact) and its extraction is the nominal's when the edge is
    the same, else its own through the cache (the geometry unchanged: nothing solved again)."""
    doc = _solve(_ibis_project(tmp_path, {"buffers": [DRV8]}), sweep=["buffers"])
    runs = _by_label(doc)
    assert list(runs) == ["nominal", f"buffer {DRV8}"]
    run = runs[f"buffer {DRV8}"]
    assert run["kind"] == "buffers" and run["value"] == {"buffer": DRV8}
    drv = run["channel"]["model"]["driver"]
    assert drv["buffer"] == DRV8 and runs["nominal"]["channel"]["model"]["driver"]["buffer"] == DRV12
    model = index_ibis_file(IBS_SRC).parse_model(DRV8)
    for c in it.CORNERS:
        assert drv["corners"][c]["t_r_s"] == pytest.approx(file_ramp_t_r(model, c), rel=EXACT)
    same_edge = math.isclose(drv["corners"]["max"]["t_r_s"],
                             runs["nominal"]["channel"]["model"]["driver"]["corners"]["max"]["t_r_s"],
                             rel_tol=EXACT)
    assert run["extraction_from"] == ("nominal" if same_edge else None)
    assert run["counts"]["solves"] == 0 and run["counts"]["cut_hits"] == run["counts"]["distinct_cuts"]


def test_a_model_selector_in_the_buffers_runs_each_of_its_entries(ibis, tmp_path):
    """"Model Selector alternatives or named" (brief 3.6): a [Model Selector] named in sweep: buffers runs
    each of its entries (the [Model] each run used named in its label and value, the selector beside it);
    a [Model] name runs itself."""
    sel = ibis["selector"]
    models = [model_entry(sha=__import__("hashlib").sha256(sel.read_bytes()).hexdigest())]
    models[0]["ibis"]["library"] = sel.name
    doc = _solve(_ibis_project(tmp_path, {"buffers": [SELECTOR, DRV8]}, models=models), sweep=["buffers"])
    runs = _by_label(doc)
    label = f"buffer {DRV8} ({SELECTOR})"
    assert list(runs) == ["nominal", label], list(runs)
    assert runs[label]["value"] == {"buffer": DRV8, "model_selector": SELECTOR}
    assert runs[label]["channel"]["model"]["driver"]["buffer"] == DRV8
    # Step E review W M1: one run per [Model]: the nominal's own (DRV12, the selector's other entry) and
    # DRV8 named again add no run; the document says which and why
    assert runs["nominal"]["channel"]["model"]["driver"]["buffer"] == DRV12
    skipped = {x["label"]: x for x in doc["skipped_runs"]}
    assert set(skipped) == {f"buffer {DRV12} ({SELECTOR})", f"buffer {DRV8}"}
    assert "nominal's own buffer" in skipped[f"buffer {DRV12} ({SELECTOR})"]["reason"]
    assert f"run once, as {label}" in skipped[f"buffer {DRV8}"]["reason"]
    assert skipped[f"buffer {DRV8}"]["kind"] == "buffers"
    assert skipped[f"buffer {DRV8}"]["value"] == {"buffer": DRV8}
    planned = {r["run"]: r for r in doc["estimate"]["extraction"]["runs"]}   # skipped before planning
    assert list(planned) == ["nominal", label] and planned[label]["extraction_from"] == "nominal_or_cache"


def test_a_buffer_the_file_does_not_give_is_that_run_s_error(ibis, tmp_path):
    """A buffer that cannot be built is that run's error with the IBIS problem's own hint; the others are
    kept."""
    doc = _solve(_ibis_project(tmp_path, {"buffers": ["NO_SUCH_BUFFER", DRV8]}), sweep=["buffers"])
    runs = _by_label(doc)
    err = runs["buffer NO_SUCH_BUFFER"]["error"]
    assert doc["verdict"] == "error" and err["code"] == "si_ibis_invalid"
    assert "NO_SUCH_BUFFER" in err["message"] and err["hint"] != service.HINTS["si_ibis_invalid"]
    assert "channel" in runs["nominal"] and "channel" in runs[f"buffer {DRV8}"]


def test_a_sweep_whose_model_is_not_in_the_library_is_not_judged(ibis, tmp_path, capsys):
    """Task 3.3's rule for a model whose file is not in the IBIS library (not judged, exit 3, the import
    hint): the sweep has nothing to run, so the call says so with that code and hint; the CLI exits 3."""
    path = _ibis_project(tmp_path, {"c_load_f": [1e-12]}, models=[model_entry(sha="0" * 64)])
    with pytest.raises(ServiceError) as e:
        _solve(path, sweep=True)
    assert e.value.code == "si_ibis_not_in_library" and "import" in e.value.hint
    assert "not judged" in e.value.message
    assert cli.main(["si", "sweep", str(path), "--out", str(tmp_path / "o")]) == 3


def test_a_super_quick_sweep_judges_nothing_and_heads_each_file_with_the_disclaimer(tmp_path, monkeypatch):
    """Owner ruling 2026-12-07 (the super quick level): a sweep at the super quick level flags its document
    super_quick, gives the disclaimer as its ``disclaimer`` key and first warning, the first line of its text
    and HTML reports and the first row of its comparison, waveform and verdict CSVs, and fails nothing (a
    limit it would pass or fail is not judged)."""
    from coppernicus.report import write_si_sweep_report
    from coppernicus.signal_integrity import SUPER_QUICK_DISCLAIMER, sweep_text, write_sweep_verdict_csv
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache"))
    ch = _line_channel()
    ch["sweep"] = {"c_load_f": [3e-12]}
    ch["limits"] = {"overshoot_v": 0.0}                # failed by any edge at the full level
    doc = _solve(_project(tmp_path, [ch]), sweep=["c_load_f"], super_quick=True)
    assert doc["super_quick"] is True and doc["disclaimer"] == SUPER_QUICK_DISCLAIMER
    assert doc["warnings"][0] == SUPER_QUICK_DISCLAIMER and doc["extraction_mode"]["mode"] == "super_quick"
    assert doc["verdict"] != "fail" and not doc["failed"] and cli._exit_for_si(doc) != 1
    assert sweep_text(doc)[0] == SUPER_QUICK_DISCLAIMER
    page = write_si_sweep_report(doc, tmp_path / "p.html").read_text(encoding="utf-8")
    assert page.split("<body>", 1)[1].lstrip().startswith(f"<p class=fail>{SUPER_QUICK_DISCLAIMER}</p>")
    first = f"# {SUPER_QUICK_DISCLAIMER}"
    for path in (doc["files"]["comparison_csv"], doc["files"]["waveform_csv"],
                 write_sweep_verdict_csv(doc, tmp_path / "v.csv")):
        assert next(csv.reader(open(path, encoding="utf-8"))) == [first]
    with pytest.raises(ServiceError):
        _solve(_project(tmp_path, [ch]), sweep=["c_load_f"], super_quick=True, quick=True)
