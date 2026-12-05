"""Task 0.6: the SI benchmark (``tools/si_bench.py``) runs end to end on one corner and its channel
behaves. Times are informative only (printed, never asserted: the D1 gate, < 5 s for one corner's
extract + solve on the owner's Mac, is recorded in the JSON the G0 report quotes); the assertions are
the functional result: the channel is the one specified (150 mm in 12 sections on two layers, 4
vias, two receivers, 33 ohm), the 12 lines' own cuts (their uniform segments in the production
extraction) within their error target (the short transition pieces where a line crosses a via's
clearance hole are at the extractor's subdivision limit: recorded in the JSON, not asserted), the
warm extraction read wholly from the cache, the step accepted by the h vs h/2 check, and both
receivers switching to the rails' levels."""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

from coppernicus.engine import meshing

EXACT = 1e-9        # GC9: exact-by-construction identities (the same arithmetic, a stored or parsed
                    # value, a sum of exact inputs): 1e-9 relative, no absolute floor

ROOT = Path(__file__).resolve().parents[1]
needs_rust = pytest.mark.skipif("rust" not in meshing.available(),
                                reason="the rust mesher (coppermesh, tools/mesher_rs) is not built here")


def _si_bench():
    if "si_bench" in sys.modules:
        return sys.modules["si_bench"]
    spec = importlib.util.spec_from_file_location("si_bench", ROOT / "tools" / "si_bench.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["si_bench"] = module                  # dataclasses look their module up while it loads
    spec.loader.exec_module(module)
    return module


@needs_rust
def test_benchmark_channel_runs_and_switches_both_receivers(si_row):
    si_row("0.6-functional", case="the benchmark channel, one corner")
    bench = _si_bench()
    doc = bench.run(("typ",), memory=False)
    channel, ex, typ = doc["channel"], doc["trials"][0]["extraction"], doc["trials"][0]["corners"]["typ"]
    assert len(channel["sections"]) == 12 and channel["total_length_mm"] == pytest.approx(150.0, rel=EXACT,
                                                                                          abs=0.0)
    assert {s["layer"] for s in channel["sections"]} == {"L1", "L3"} and len(channel["vias"]) == 4
    assert channel["r_series_ohm"] == 33.0 and len(channel["receivers"]) == 2
    assert len(ex["sections"]) == 12 and all(s["within_target"] for s in ex["sections"])
    assert ex["warm_solves"] == 0
    assert typ["h_check_passed"] and typ["h_vs_h2_of_swing"] <= 0.01
    for rx in ("rxa", "rxb"):
        f = typ["functional"][rx]
        assert f["high_at_20ns_of_vcc"] == pytest.approx(1.0, abs=0.05)
        assert f["low_at_40ns_of_vcc"] == pytest.approx(0.0, abs=0.05)
    assert set(doc["gate_d1"]) >= {"limit_s", "note", "rule_cold", "rule_warm", "b_cold", "b_warm"}
    print(f"\n(informative) typ: extraction cold {ex['cold_s']:.2f} s ({ex['lines_own_cuts']['count']} line "
          f"cuts, {ex['transition_cuts']['count']} transition cuts), warm {ex['warm_s']:.2f} s, models "
          f"{typ['model_build_s']:.3f} s, transient {typ['transient_s']:.2f} s at h {typ['h_start_s']:.3g} s "
          f"and h/2 (h vs h/2 {typ['h_vs_h2_of_swing']:.2e} of the swing), extract + solve "
          f"{typ['extract_plus_solve_s']:.2f} s; option B {typ['totals_s']['b_cold']:.2f} s")


def test_benchmark_ngspice_environment_is_the_runners_allowlist():
    """M1 review C, M1: the bench's ngspice gets the oracle runner's allowlist (tests/si_ngspice.py),
    without the runner's SPICE_ASCIIRAWFILE (the bench reads the binary raw file)."""
    import si_ngspice
    import test_si_ngspice_oracle as oracle

    bench = _si_bench()
    for windows in (False, True):
        runner = si_ngspice.ngspice_env(oracle.HOSTILE_ENV, windows=windows)
        assert bench.ngspice_env(oracle.HOSTILE_ENV, windows=windows) == {
            k: v for k, v in runner.items() if k != "SPICE_ASCIIRAWFILE"}
    assert not any(k.startswith(("SPICE", "NGSPICE")) for k in bench.ngspice_env(oracle.HOSTILE_ENV))


@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice is not installed (dev/CI tool)")
def test_benchmark_ngspice_record_says_it_is_not_like_for_like():
    """M1 review C, M2: ngspice's time includes the exported k(t) PWL breakpoints (each point cuts its
    step and order), so the record says the comparison is not like-for-like, counts those points and
    gives no ratio. A two-edge driver into 50 ohm stands for the channel (the record's form only)."""
    from coppernicus.engine.si import transient as tr
    from coppernicus.engine.si.circuit import Resistor, assemble
    from coppernicus.engine.si.ibis import index_ibis_file
    from coppernicus.engine.si.ibis.driver import driver_model

    bench = _si_bench()
    dm = driver_model(index_ibis_file(bench.IBIS_FILE).parse_model(bench.MODEL), "typ")
    items = [dm.element("U1", "pad", [(0.0, "rising"), (2e-9, "falling")]).subcircuit,
             Resistor("RL", "pad", "0", 50.0)]
    h, stop = 20e-12, 4e-9
    native = tr.simulate(assemble(("pad",), items, ("pad",)), step_s=h, stop_s=stop)
    rec = bench.ngspice_run(("pad",), items, ("pad",), h, native, 3.3, 0.0, stop_s=stop)
    assert rec["ran"] and rec["finished"], rec
    assert "not a like-for-like" in rec["note"] and "breakpoint" in rec["note"]
    assert rec["kt_pwl_points"] > 1000
    assert not any(w in k for k in rec for w in ("ratio", "speedup", "faster", "times_"))
