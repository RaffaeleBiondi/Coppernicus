"""SI benchmark (task 0.6; spec D1 gate "typical net < 5 s"): a synthetic channel built in code, its
lines extracted and its transient solved, timed per IBIS corner, with the peak memory, written as
JSON for the G0 report.

The channel (no board, no topology code yet): the synthetic IBIS driver of task 0.R2
(``tests/data/ibis/synthetic_io33.ibs``, model SYN_LVC33_DRV12, I/O, also used as the two receivers:
its clamps and C_comp) drives a 33 ohm series resistor into 150 mm of line in 12 sections on two
layers (L1 microstrip, L3 stripline), with 4 vias, branching to two receivers::

    U1 - R33 - S1 - S2 - S3 - via1 - S4 - S5 - S6 - S7 - via2 - S8 -+- S9 - S10 - U2 (rxa)
                                                                     +- via3 - S11 - via4 - S12 - U3 (rxb)

* Sections: each cross-section extracted by task 0.3b's solver with its error control
  (``xsection_accuracy.extract``: Richardson over mesh levels, domain check); one per section, no
  cache (task 1.5's cache is not used: the extraction time below is what a first solve without it
  costs; the distinct cross-sections, 4 of the 12, are what a per-geometry cache would extract).
  Each section is a lossless ``TLine`` with Z0 = sqrt(L/C), delay = length·sqrt(L·C) (R_dc and the
  attenuation estimate of D5 are not part of this benchmark).
* Vias: task 1.6a's closed-form pi model (``discontinuities.via_model``, C/2 - L - C/2), the
  traversed span only (no stub: a stated simplification of the benchmark). This L1-L3 via (0.4 mm
  traversed, 0.3 mm barrel: length/diameter 1.33) is outside 1.6a's judgement limit length/diameter
  >= 5 for the inductance [7.9]; the model's warning is kept in the JSON.
* Stimulus: a rising edge at 1 ns and a falling edge at 21 ns, 40 ns run, corners typ/min/max.
* Step (spec A3/A9): start h = min(t_r/20, tau_min/2, the shortest section delay), t_r the [Ramp]
  20-80 % time of the faster edge at the corner, tau_min the smallest time constant of the linear
  reactive elements with the resistance they see while the lines look resistive (a shunt C: the
  parallel Z0/R at its node times C; a series L: L over the sum at its two ends; the coordinator
  ruling of task 0.4b: tau_min from the linear elements only); then halve until the h vs h/2
  difference at the probes is <= 1 % of the swing. Every run's time is counted ("transient time
  including the h/2 check"). Each corner also records an INFORMATIVE variant that is not the rule:
  start h = min(t_r/20, shortest section delay), the lumped elements' tau_min left out, with its own
  h vs h/2 check and its difference from the rule's waveform (how much the gate depends on the rule).
* Timing: ``time.perf_counter`` in this process, each stage once per repeat (no warm-up beyond the
  imports); ``--repeats N`` reports the median repeat and lists every repeat's totals (wall times on
  a shared machine vary). Memory: the process's maximum resident set size at the end (run one corner
  per fresh process, ``--corners typ --no-memory``, for that corner's peak; it includes the imports
  and the rust mesher's native allocations), and the tracemalloc peak of one corner's extract + solve
  in a separate pass (Python and NumPy allocations only, not the mesher's).

Usage::

    uv run --no-sync python tools/si_bench.py [--corners typ min max] [--repeats N] [--out FILE.json]
                                              [--no-memory]

Gate D1 (one corner, extract + solve < 5 s on the owner's Mac): computed and recorded in the JSON,
never asserted in CI (``tests/test_si_bench.py`` asserts the functional result only).
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import subprocess
import sys
import time
import tracemalloc
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from coppernicus import __version__
from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.circuit import Capacitor, Inductor, Resistor, TLine, assemble
from coppernicus.engine.si.discontinuities import via_model
from coppernicus.engine.si.ibis import index_ibis_file
from coppernicus.engine.si.ibis.driver import driver_model, ibis_receiver
from coppernicus.engine.si.xsection import Conductor, CrossSection, DielectricBand, DomainBox, PolygonShape
from coppernicus.engine.si.xsection_accuracy import extract

ROOT = Path(__file__).resolve().parents[1]
IBIS_FILE = ROOT / "tests" / "data" / "ibis" / "synthetic_io33.ibs"
MODEL = "SYN_LVC33_DRV12"
CORNERS = ("typ", "min", "max")
GATE_D1_S = 5.0
H_CHECK = 0.01                       # h vs h/2 within 1 % of the swing (spec A9)
MAX_HALVINGS = 4
STOP_S = 40e-9
EDGES = ((1e-9, "rising"), (21e-9, "falling"))
R_SERIES_OHM = 33.0

# Stack-up (mm): L1 microstrip over 0.2 mm, L3 stripline between planes 0.45 mm apart, FR-4 er 4.3,
# 35 um copper. Vias L1-L3: 0.4 mm traversed, barrel 0.3, pad 0.6, antipad 0.9 mm.
ER = 4.3
T_CU_MM = 0.035
MS_H_MM = 0.2
MS_CLEARANCE_MM = 12.0               # task 0.3b's open-microstrip box clearance
SL_B_MM = 0.45
SL_HALF_BOX_MM = 5.0
VIA = dict(length_mm=0.4, barrel_diameter_mm=0.3, pad_diameter_mm=0.6, antipad_diameter_mm=0.9, eps_r=ER)


@dataclass(frozen=True)
class Section:
    name: str
    layer: str                       # "L1" microstrip | "L3" stripline
    width_mm: float
    length_mm: float
    a: str                           # near node
    b: str                           # far node


SECTIONS = (
    Section("S1", "L1", 0.20, 5.0, "r_out", "j1"),
    Section("S2", "L1", 0.35, 20.0, "j1", "j2"),
    Section("S3", "L1", 0.35, 15.0, "j2", "v1a"),
    Section("S4", "L3", 0.15, 25.0, "v1b", "j4"),
    Section("S5", "L3", 0.15, 20.0, "j4", "j5"),
    Section("S6", "L3", 0.12, 10.0, "j5", "j6"),
    Section("S7", "L3", 0.15, 15.0, "j6", "v2a"),
    Section("S8", "L1", 0.35, 10.0, "v2b", "br"),
    Section("S9", "L1", 0.35, 12.0, "br", "j9"),
    Section("S10", "L1", 0.20, 3.0, "j9", "rxa"),
    Section("S11", "L3", 0.15, 12.0, "v3b", "v4a"),
    Section("S12", "L1", 0.20, 3.0, "v4b", "rxb"),
)
VIAS = (("via1", "v1a", "v1b"), ("via2", "v2a", "v2b"), ("via3", "br", "v3b"), ("via4", "v4a", "v4b"))


def cross_section(layer: str, width_mm: float) -> CrossSection:
    """The cut of one section: a 35 um trace of ``width_mm`` as microstrip (L1) or stripline (L3)."""
    w, t = width_mm, T_CU_MM
    if layer == "L1":
        x = w / 2 + MS_CLEARANCE_MM
        plane = Conductor("GND", "reference", (PolygonShape.rectangle(-x, x, -T_CU_MM, 0.0),))
        trace = Conductor("SIG", "signal", (PolygonShape.rectangle(-w / 2, w / 2, MS_H_MM, MS_H_MM + t),))
        return CrossSection((plane, trace), (DielectricBand(0.0, MS_H_MM, ER),),
                            DomainBox(-x, x, -T_CU_MM, MS_H_MM + t + MS_CLEARANCE_MM))
    x = SL_HALF_BOX_MM
    planes = Conductor("GND", "reference", (PolygonShape.rectangle(-x, x, -T_CU_MM, 0.0),
                                            PolygonShape.rectangle(-x, x, SL_B_MM, SL_B_MM + T_CU_MM)))
    z0 = (SL_B_MM - t) / 2
    trace = Conductor("SIG", "signal", (PolygonShape.rectangle(-w / 2, w / 2, z0, z0 + t),))
    return CrossSection((planes, trace), (DielectricBand(0.0, SL_B_MM, ER),),
                        DomainBox(-x, x, -T_CU_MM, SL_B_MM + T_CU_MM))


def extract_lines() -> dict:
    """Every section's cut extracted (one extraction per section, no cache): per section Z0 and
    delay, the times, and per distinct cut its accuracy figures."""
    out = {"sections": [], "distinct": {}}
    t_all = 0.0
    for s in SECTIONS:
        t0 = time.perf_counter()
        ex = extract(cross_section(s.layer, s.width_mm))
        dt = time.perf_counter() - t0
        t_all += dt
        ll, cc = float(ex.l_h_per_m[0, 0]), float(ex.c_f_per_m[0, 0])
        z0, v = math.sqrt(ll / cc), 1.0 / math.sqrt(ll * cc)
        out["sections"].append({"name": s.name, "layer": s.layer, "width_mm": s.width_mm,
                                "length_mm": s.length_mm, "z0_ohm": z0, "delay_s": s.length_mm * 1e-3 / v,
                                "extraction_s": dt})
        key = f"{s.layer} w{s.width_mm:g}"
        if key not in out["distinct"]:
            out["distinct"][key] = {"z0_ohm": z0, "eps_eff": ex.eps_eff,
                                    "error_estimate_pct": ex.error_estimate_pct,
                                    "within_target": bool(ex.within_target), "extraction_s": dt,
                                    "warnings": len(ex.warnings)}
    out["time_s_all_sections"] = t_all
    out["time_s_distinct_only"] = sum(d["extraction_s"] for d in out["distinct"].values())
    return out


def channel(lines: dict, corner: str, model) -> tuple:
    """(nodes, items, probes, driver model, receivers, tau_min_s with what sets it) at ``corner``."""
    t0 = time.perf_counter()
    dm = driver_model(model, corner)
    driver = dm.element("U1", "pad", list(EDGES))
    rxa = ibis_receiver("U2", "rxa", model, corner)
    rxb = ibis_receiver("U3", "rxb", model, corner)
    t_models = time.perf_counter() - t0
    items = [driver.subcircuit, Resistor("R33", "pad", "r_out", R_SERIES_OHM)]
    z_at: dict = {}
    for s, info in zip(SECTIONS, lines["sections"]):
        items.append(TLine(s.name, s.a, s.b, info["z0_ohm"], info["delay_s"]))
        for node in (s.a, s.b):
            z_at.setdefault(node, []).append(info["z0_ohm"])
    vias = []
    taus = []
    for name, a, b in VIAS:
        vm = via_model(**VIA)
        vias.append(vm)
        items += [Capacitor(f"{name}.c1", a, "0", vm.c_end_f), Inductor(f"{name}.l", a, b, vm.l_h),
                  Capacitor(f"{name}.c2", b, "0", vm.c_end_f)]
        r_a = 1.0 / sum(1.0 / z for z in z_at[a])
        r_b = 1.0 / sum(1.0 / z for z in z_at[b])
        taus += [(r_a * vm.c_end_f, f"{name} C/2 at {a}"), (r_b * vm.c_end_f, f"{name} C/2 at {b}"),
                 (vm.l_h / (r_a + r_b), f"{name} L")]
    items += [rxa.subcircuit, rxb.subcircuit]
    c_rx = rxa.buffer.c_comp.total_f
    taus += [(z_at["rxa"][0] * c_rx, "U2 C_comp"), (z_at["rxb"][0] * c_rx, "U3 C_comp"),
             ((R_SERIES_OHM + z_at["r_out"][0]) * dm.buffer.c_comp.total_f, "U1 C_comp")]
    nodes = sorted({n for s in SECTIONS for n in (s.a, s.b)} | {"pad"})
    tau_min = min(taus)
    return nodes, items, ("pad", "rxa", "rxb"), dm, t_models, tau_min, vias


def start_step(model, corner: str, tau_min_s: float, lines: dict) -> tuple:
    t_r = min(getattr(model.ramp.dv_dt_r, corner).dt_s, getattr(model.ramp.dv_dt_f, corner).dt_s)
    d_min = min(s["delay_s"] for s in lines["sections"])
    h = min(t_r / 20.0, tau_min_s / 2.0, d_min)
    return h, t_r, d_min


def solve_with_check(nodes, items, probes, h0: float) -> dict:
    """Runs at h0, h0/2 (halving while the h vs h/2 difference exceeds H_CHECK of the swing)."""
    circuit = assemble(nodes, items, probes)
    runs = []
    t0 = time.perf_counter()
    res = tr.simulate(circuit, step_s=h0, stop_s=STOP_S)
    runs.append({"h_s": h0, "steps": len(res.times_s) - 1, "time_s": time.perf_counter() - t0})
    h = h0
    for _ in range(MAX_HALVINGS):
        t0 = time.perf_counter()
        half = tr.simulate(circuit, step_s=h / 2, stop_s=STOP_S)
        runs.append({"h_s": h / 2, "steps": len(half.times_s) - 1, "time_s": time.perf_counter() - t0})
        swing = max(float(np.ptp(half.node_voltages_v[p])) for p in probes)
        diff = max(float(np.max(np.abs(res.node_voltages_v[p] - np.interp(res.times_s, half.times_s,
                                                                           half.node_voltages_v[p]))))
                   for p in probes)                    # at the coarse run's samples
        if diff <= H_CHECK * swing:
            break
        res, h = half, h / 2
    return {"runs": runs, "h_accepted_s": h, "h_vs_h2_of_swing": diff / swing,
            "accepted": diff <= H_CHECK * swing,
            "result": res, "swing_v": swing, "transient_s": sum(r["time_s"] for r in runs)}


def functional(res, buffer) -> dict:
    """What the receivers saw: the level reached after the rising edge (at 20 ns) and after the
    falling one (at 40 ns) as a fraction of the corner's supply, and the peak over/undershoot."""
    vcc = buffer.power_v
    t = res.times_s
    out = {"vcc_v": vcc}
    for p in ("rxa", "rxb"):
        v = res.node_voltages_v[p]
        out[p] = {"high_at_20ns_of_vcc": float(np.interp(20e-9, t, v)) / vcc,
                  "low_at_40ns_of_vcc": float(v[-1]) / vcc,
                  "max_v": float(v.max()), "min_v": float(v.min())}
    return out


def run_corner(lines: dict, model, corner: str) -> dict:
    nodes, items, probes, dm, t_models, (tau_min, tau_what), vias = channel(lines, corner, model)
    h0, t_r, d_min = start_step(model, corner, tau_min, lines)
    sol = solve_with_check(nodes, items, probes, h0)
    total = lines["time_s_all_sections"] + t_models + sol["transient_s"]
    h_v = min(t_r / 20.0, d_min)                     # informative: the rule without the lumped tau_min
    var = solve_with_check(nodes, items, probes, h_v)
    variant = {"what": "NOT the spec's step rule: start h = min(t_r/20, shortest section delay), the lumped "
                       "elements' tau_min left out (sensitivity of the gate to the rule)",
               "h_start_s": h_v, "runs": var["runs"], "h_accepted_s": var["h_accepted_s"],
               "h_vs_h2_of_swing": var["h_vs_h2_of_swing"], "h_check_passed": var["accepted"],
               "transient_s": var["transient_s"],
               "extract_plus_solve_s": lines["time_s_all_sections"] + t_models + var["transient_s"],
               "extract_distinct_plus_solve_s": lines["time_s_distinct_only"] + t_models + var["transient_s"],
               "max_diff_vs_rule_of_swing": max(
                   float(np.max(np.abs(np.interp(sol["result"].times_s, var["result"].times_s,
                                                 var["result"].node_voltages_v[p])
                                       - sol["result"].node_voltages_v[p]))) for p in probes)
               / sol["swing_v"]}
    return {"model_build_s": t_models, "t_r_s": t_r, "tau_min_s": tau_min, "tau_min_from": tau_what,
            "shortest_section_delay_s": d_min, "h_start_s": h0, "runs": sol["runs"],
            "h_accepted_s": sol["h_accepted_s"], "h_vs_h2_of_swing": sol["h_vs_h2_of_swing"],
            "h_check_passed": sol["accepted"], "swing_v": sol["swing_v"], "transient_s": sol["transient_s"],
            "extract_plus_solve_s": total,
            "extract_distinct_plus_solve_s": lines["time_s_distinct_only"] + t_models + sol["transient_s"],
            "informative_variant": variant, "functional": functional(sol["result"], dm.buffer),
            "via": {"l_h": vias[0].l_h, "c_f": vias[0].c_f, "warnings": list(vias[0].warnings)}}


def memory_pass(model, corner: str) -> float:
    """The tracemalloc peak (MB) of one corner's extract + solve."""
    tracemalloc.start()
    try:
        lines = extract_lines()
        run_corner(lines, model, corner)
        return tracemalloc.get_traced_memory()[1] / 2 ** 20
    finally:
        tracemalloc.stop()


def max_rss_mb() -> float | None:
    """The process's maximum resident set size (MB), None where ``resource`` does not exist (Windows)."""
    try:
        import resource
    except ImportError:
        return None
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss / 2 ** 20 if sys.platform == "darwin" else rss / 2 ** 10      # bytes on macOS, KB on Linux


def machine() -> dict:
    info = {"platform": platform.platform(), "machine": platform.machine(),
            "python": platform.python_version(),
            "numpy": np.__version__}
    if sys.platform == "darwin":
        try:
            info["cpu"] = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True,
                                         text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return info


def run(corners=CORNERS, memory: bool = True, repeats: int = 1) -> dict:
    """The benchmark: ``repeats`` times (each extracts and solves every corner anew), the repeat whose
    worst corner's extract + solve is the median reported in full, every repeat's totals listed."""
    model = index_ibis_file(IBIS_FILE).parse_model(MODEL)
    trials = []
    for _ in range(max(1, int(repeats))):
        lines = extract_lines()
        trials.append((lines, {corner: run_corner(lines, model, corner) for corner in corners}))
    worst = [max(c["extract_plus_solve_s"] for c in rec.values()) for _, rec in trials]
    order = sorted(range(len(trials)), key=worst.__getitem__)
    lines, per_corner = trials[order[len(order) // 2]]
    doc = {"tool": "tools/si_bench.py", "task": "0.6", "coppernicus": __version__, "machine": machine(),
           "channel": {"sections": [s.__dict__ for s in SECTIONS], "vias": [v[0] for v in VIAS], "via": VIA,
                       "r_series_ohm": R_SERIES_OHM, "driver": MODEL, "receivers": [MODEL, MODEL],
                       "edges": [list(e) for e in EDGES], "stop_s": STOP_S,
                       "total_length_mm": sum(s.length_mm for s in SECTIONS)},
           "extraction": {k: v for k, v in lines.items()}, "corners": per_corner,
           "repeats": [{"extraction_s": ln["time_s_all_sections"],
                        "transient_s": {c: r["transient_s"] for c, r in rec.items()},
                        "extract_plus_solve_s": {c: r["extract_plus_solve_s"] for c, r in rec.items()},
                        "variant_extract_plus_solve_s": {c: r["informative_variant"]["extract_plus_solve_s"]
                                                         for c, r in rec.items()}} for ln, rec in trials]}
    worst = max(c["extract_plus_solve_s"] for c in doc["corners"].values())
    doc["gate_d1"] = {"limit_s": GATE_D1_S, "worst_corner_extract_plus_solve_s": worst,
                      "pass": worst < GATE_D1_S,
                      "note": "one corner: all 12 sections extracted (no cache) + driver/receiver models + "
                              "transient at h and h/2; recorded, not asserted in CI"}
    if memory:
        doc["memory"] = {"tracemalloc_peak_mb_one_corner": memory_pass(model, corners[0]),
                         "corner": corners[0]}
    doc.setdefault("memory", {})["max_rss_mb_process"] = max_rss_mb()
    return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--corners", nargs="+", default=list(CORNERS), choices=CORNERS)
    ap.add_argument("--out", type=Path, default=None, help="JSON file (default: stdout)")
    ap.add_argument("--no-memory", action="store_true", help="skip the tracemalloc pass")
    ap.add_argument("--repeats", type=int, default=1, help="whole-benchmark repeats (the median is reported)")
    args = ap.parse_args(argv)
    doc = run(tuple(args.corners), memory=not args.no_memory, repeats=args.repeats)
    text = json.dumps(doc, indent=2, default=float)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
