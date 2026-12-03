"""SI benchmark (task 0.6; spec D1 gate "typical net < 5 s"): a synthetic channel built in code, its
lines extracted by the production extractor and its transient solved, timed per IBIS corner, with
the peak memory, written as JSON for the G0 report.

The channel: the synthetic IBIS driver of task 0.R2 (``tests/data/ibis/synthetic_io33.ibs``, model
SYN_LVC33_DRV12, I/O, also used as the two receivers: its clamps and C_comp) drives a 33 ohm series
resistor into 150 mm of line in 12 sections on two layers (L1 microstrip, L3 stripline), with 4
vias, branching to two receivers::

    U1 - R33 - S1 - S2 - S3 - via1 - S4 - S5 - S6 - S7 - via2 - S8 -+- S9 - S10 - U2 (rxa)
                                                                     +- via3 - S11 - via4 - S12 - U3 (rxb)

* Board: the channel drawn as a synthetic board (:func:`bench_board`, no file): four copper layers,
  F.Cu (L1) | 0.2 mm | In1.Cu GND plane | 0.2075 mm | In2.Cu (L3) | 0.2075 mm | B.Cu GND plane, FR-4
  εr 4.3, 35 µm copper (the stripline's planes 0.45 mm apart, the track midway). S1-S10 run along
  +x on y = 0, the branch S11-S12 along -y from via3. Blind F.Cu-In2.Cu vias (drill 0.3, pad 0.6 mm)
  with a 0.9 mm clearance hole in the In1.Cu plane; 0.6 mm square pads for U1 (at the start of S1:
  the 33 ohm resistor is a lumped element of the transient, not drawn) and the receivers. The planes
  reach :data:`PLANE_MARGIN_MM` beyond every track, past the largest window the extractor can grow
  to, so every section is the documented line over its plane(s).
* Lines: task 1.5's production path, ``extract.extract_channel`` on both paths (U1 → U2, U1 → U3),
  ``workers=1`` (the frozen-app policy), through the default cache with ``COPPERNICUS_CACHE_DIR``
  set to a fresh temporary directory per repeat (cold: an empty cache in a process that has already
  run the extractor in earlier repeats; warm: the same directory after the in-memory copy is
  dropped, every cut read from disk). The extraction leg's time is the net graph plus both
  ``extract_channel`` calls (the second path's shared cuts are cache hits). The extractor also cuts
  the short transition pieces where a line crosses a via's clearance hole (non-uniform, 7-70 µm,
  split to its subdivision limit); their solves are counted and timed apart from the lines' own.
* Transient lines: the 12 sections of the drawing, each a lossless ``TLine`` of its drawn length
  with Z0 and delay per metre of its uniform segment in the production extraction (the segment
  overlapping it most; layer and width checked). The transition pieces are not separate lines here:
  lumping sections shorter than v·h is Task 2.1's (not written yet); taken as lines they would set
  the shortest line delay (recorded as ``shortest_segment``). R_dc and the attenuation estimate of
  D5 are not part of this benchmark.
* Vias: task 1.6a's closed-form pi model (``discontinuities.via_model``, C/2 - L - C/2), the
  traversed span only (no stub), from the :data:`VIA` dimensions (not extracted from the board).
  This L1-L3 via (0.4 mm traversed, 0.3 mm barrel: length/diameter 1.33) is outside 1.6a's judgement
  limit length/diameter >= 5 for the inductance [7.9]; the model's warning is kept in the JSON.
* Stimulus: a rising edge at 1 ns and a falling edge at 21 ns, 40 ns run, corners in the order given
  (default typ, min, max).
* Steps, per corner (every run's time is counted):
  - rule (spec A3/A9): start h = min(t_r/20, tau_min/2, the shortest section delay), t_r the [Ramp]
    20-80 % time of the faster edge at the corner, tau_min the smallest time constant of the linear
    reactive elements with the resistance they see while the lines look resistive (a shunt C: the
    parallel Z0/R at its node times C; a series L: L over the sum at its two ends; the coordinator
    ruling of task 0.4b: tau_min from the linear elements only); then halve until the h vs h/2
    difference at the probes is <= 1 % of the swing.
  - option B (NOT the spec's rule; an owner option): start h = min(t_r/20, shortest section
    delay), the same h vs h/2 acceptance.
  - option B + D (NOT the spec's rule): the first corner runs option B; every later corner reuses
    the first corner's accepted h in a single run, unchecked (``h_over_own_t_r_over_20`` > 1 says
    the reused h is coarser than that corner's own t_r/20).
  Option B's and B + D's waveforms are compared with the rule's finest run (its h/2), at their own
  samples, as a fraction of the swing.
* ngspice (``--ngspice``, first corner only): the channel exported by task 0.5's
  ``spice_export`` (``.tran h stop 0 h``, no forced time points) and run as ``ngspice -b -n -r``
  in a temporary directory (binary raw file, the default format), with only the environment
  allowlist of the oracle runner (``tests/si_ngspice.py``: PATH, HOME, the temporary folders, LANG
  and LC_*, SYSTEMROOT on Windows; ``-n`` does not stop a spinit that SPICE_SCRIPTS points to); the
  subprocess's wall time at the rule's and option B's start h, beside the native single run at that
  h, with checks that it finished (exit code, end time, points) and its difference from the native
  run at the probes. NOT a like-for-like speed comparison (M1 review C, M2), and no ratio is
  reported: the netlist writes each IBIS driver's Ku/Kd as PWL sources (``kt_pwl_points`` points in
  all, thousands per source), every PWL point is a breakpoint where ngspice cuts its step and
  restarts its integration order, and ngspice runs its own error control, finer than the native
  fixed h; so most of ngspice's time points (``points``, against the native ``native_steps``) are
  the exported k(t) representation, not the circuit. Each record says so in ``note``.
* Timing: ``time.perf_counter`` in this process; ``--repeats N`` repeats everything (a fresh cache
  directory each time) and reports the median and the max of each quantity over the repeats, with
  the load average at each repeat's start and end (wall times on a shared machine vary). Memory:
  the process's maximum resident set size at the end (one corner per fresh process, ``--corners typ
  --no-memory``, for that corner's peak; it includes the imports and the rust mesher's native
  allocations), and the tracemalloc peak of one corner's extract + solve in a separate pass (Python
  and NumPy allocations only, not the mesher's).

Usage::

    uv run --no-sync python tools/si_bench.py [--corners typ min max] [--repeats N] [--out FILE.json]
                                              [--no-memory] [--ngspice]

Gate D1 (one corner, extract + solve < 5 s on the owner's Mac): computed and recorded in the JSON
for each step variant with the cold and the warm extraction, never asserted in CI
(``tests/test_si_bench.py`` asserts the functional result only).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tracemalloc
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from shapely.geometry import Point, box

from coppernicus import __version__
from coppernicus.engine.si import extract as X
from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.circuit import Capacitor, Inductor, Resistor, TableConductance, TLine, assemble
from coppernicus.engine.si.discontinuities import via_model
from coppernicus.engine.si.ibis import index_ibis_file
from coppernicus.engine.si.ibis.driver import driver_model, ibis_receiver
from coppernicus.engine.si.spice_export import export_spice_items, netlist_problems, waveform_points
from coppernicus.engine.si.stackup import DEFAULTS, Dielectric, Material, SiStackup, SubLayer
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.synthetic import IN1, IN2, B, F, SyntheticBoard, four_layer_stackup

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
NGSPICE_TIMEOUT_S = 600

# Stack-up (mm): L1 microstrip over 0.2 mm, L3 stripline between planes 0.45 mm apart, FR-4 er 4.3,
# 35 um copper. Vias L1-L3: 0.4 mm traversed, barrel 0.3, pad 0.6, antipad 0.9 mm.
ER = 4.3
LOSS_TANGENT = 0.02                  # the lines are lossless here; the extractor wants a value
T_CU_MM = 0.035
MS_H_MM = 0.2
SL_B_MM = 0.45
DIEL_MM = (MS_H_MM, (SL_B_MM - T_CU_MM) / 2, (SL_B_MM - T_CU_MM) / 2)      # F|In1, In1|In2, In2|B
VIA = dict(length_mm=0.4, barrel_diameter_mm=0.3, pad_diameter_mm=0.6, antipad_diameter_mm=0.9, eps_r=ER)
PAD_MM = 0.6                         # the driver's and receivers' square pads
PLANE_MARGIN_MM = 30.0               # > 4 x 6.225 mm, the largest window the extractor grows to here
NET, GND = "SIG", "GND"
REFERENCE_NETS = (GND,)
LAYER_ID = {"L1": F, "L3": IN2}
LAYER_NAME = {"L1": "F.Cu", "L3": "In2.Cu"}
COPPER_NAMES = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")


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
DIRECTION = {"S11": (0.0, -1.0), "S12": (0.0, -1.0)}          # the others run along +x
# the two paths, driver to each receiver (pad reference, sections in path order)
PATHS = {"rxa": ("U2", ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9", "S10")),
         "rxb": ("U3", ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S11", "S12"))}
BY_NAME = {s.name: s for s in SECTIONS}


# ---- the board and its extraction (task 1.5's production path) ---------------------------------------


def node_xy() -> dict:
    """Every node's position (mm): S1 starts at the origin, each section runs from its near node in
    its direction; a via's two nodes share a position."""
    xy = {"r_out": (0.0, 0.0)}
    for s in SECTIONS:
        (x, y), (dx, dy) = xy[s.a], DIRECTION.get(s.name, (1.0, 0.0))
        xy[s.b] = (x + dx * s.length_mm, y + dy * s.length_mm)
        for _, a, b in VIAS:
            if a == s.b:
                xy[b] = xy[a]
    return xy


def bench_board():
    """The channel as a synthetic board (module docstring)."""
    xy = node_xy()
    b = SyntheticBoard("si_bench", four_layer_stackup(copper=(T_CU_MM,) * 4, diel=DIEL_MM, er=ER))
    for ref, node, value in (("U1", "r_out", "DRIVER"), ("U2", "rxa", "RECEIVER"), ("U3", "rxb", "RECEIVER")):
        b.square_pad(ref, "1", NET, *xy[node], PAD_MM, value=value)
    for s in SECTIONS:
        b.track(NET, LAYER_ID[s.layer], s.width_mm, xy[s.a], xy[s.b])
    for _, a, _ in VIAS:
        b.typed_via(NET, *xy[a], (F, IN1, IN2), "blind", VIA["barrel_diameter_mm"], VIA["pad_diameter_mm"])
    xs, ys = [p[0] for p in xy.values()], [p[1] for p in xy.values()]
    m = PLANE_MARGIN_MM
    plane = box(min(xs) - m, min(ys) - m, max(xs) + m, max(ys) + m)
    in1 = plane
    for _, a, _ in VIAS:
        in1 = in1.difference(Point(*xy[a]).buffer(VIA["antipad_diameter_mm"] / 2, quad_segs=16))
    b.zone(GND, IN1, in1)
    b.zone(GND, B, plane)
    return b.snapshot()


def bench_materials() -> SiStackup:
    """The board's SI materials in task 1.1's form: its three dielectrics, εr :data:`ER`, no mask."""
    src = "tools/si_bench.py synthetic stack-up"
    er = Material(ER, "board", src, DEFAULTS["fr4_epsilon_r"].typical_range)
    tand = Material(LOSS_TANGENT, "board", src, DEFAULTS["fr4_loss_tangent"].typical_range)
    return SiStackup(tuple(Dielectric(f"dielectric {i}", (COPPER_NAMES[i - 1], COPPER_NAMES[i]),
                                      (SubLayer(DIEL_MM[i - 1], "FR4", er, tand),)) for i in range(1, 4)))


def _extract_paths(board, materials) -> tuple:
    """(extraction per receiver, net graph time, total time): the net graph and ``extract_channel``
    on each path, through the default cache, one worker."""
    t0 = time.perf_counter()
    graph = net_graph(board, NET)
    t_graph = time.perf_counter() - t0
    start = graph.pad_nodes("U1", "1")[0].id
    out = {}
    for rx, (ref, _) in PATHS.items():
        path = graph.path(start, graph.pad_nodes(ref, "1")[0].id)
        out[rx] = X.extract_channel(board, graph, path, REFERENCE_NETS, materials, workers=1)
    return out, t_graph, time.perf_counter() - t0


def line_constants(channels: dict) -> list:
    """Per drawn section (in :data:`SECTIONS` order): its length, and Z0 and delay from the uniform
    segment of the production extraction that overlaps it most (layer and width checked)."""
    found = {}
    for rx, (_, names) in PATHS.items():
        pos = 0.0
        for name in names:
            s = BY_NAME[name]
            a, b = pos, pos + s.length_mm
            pos = b
            if name in found:
                continue

            def overlap(g, a=a, b=b):
                return min(g.end_mm, b) - max(g.start_mm, a)

            segs = [g for g in channels[rx].segments
                    if g.uniform and g.extraction is not None and overlap(g) > 0]
            if not segs:
                raise RuntimeError(f"{name}: no uniform segment of the production extraction overlaps it")
            g = max(segs, key=overlap)
            if g.layer != LAYER_NAME[s.layer] or abs(g.width_mm - s.width_mm) > 1e-9:
                raise RuntimeError(f"{name}: its segment is {g.layer} {g.width_mm} mm, "
                                   f"not {s.layer} {s.width_mm} mm")
            e = g.extraction
            found[name] = {"name": name, "layer": s.layer, "width_mm": s.width_mm, "length_mm": s.length_mm,
                           "z0_ohm": e.z_line_ohm, "delay_s": s.length_mm * 1e-3 * e.delay_s_per_m,
                           "eps_eff": e.eps_eff_line, "path": rx, "segment": g.index,
                           "segment_span_mm": [g.start_mm, g.end_mm], "within_target": g.within_target,
                           "error": g.error_text}
    return [found[s.name] for s in SECTIONS]


def extract_lines() -> dict:
    """The production extraction of both paths, cold then warm (module docstring), the cold solves
    split into the lines' own cuts and the transition pieces', and the 12 lines' constants."""
    t0 = time.perf_counter()
    board, materials = bench_board(), bench_materials()
    t_board = time.perf_counter() - t0
    old = os.environ.get(X.CACHE_ENV)
    with tempfile.TemporaryDirectory(prefix="coppernicus-si-bench-") as tmp:
        os.environ[X.CACHE_ENV] = tmp
        try:
            cold, t_graph, t_cold = _extract_paths(board, materials)
            X.default_cache().clear_memory()            # warm: the same directory, every cut from disk
            warm, _, t_warm = _extract_paths(board, materials)
            X.default_cache().clear_memory()
        finally:
            if old is None:
                os.environ.pop(X.CACHE_ENV, None)
            else:
                os.environ[X.CACHE_ENV] = old
    uniform_keys = {g.cut_keys[1] for ch in cold.values() for g in ch.segments if g.uniform}
    solved: dict = {}
    for ch in cold.values():
        for k, e in ch.cuts.items():
            if not e.from_cache:
                solved.setdefault(k, e)
    own = [e for k, e in solved.items() if k in uniform_keys]
    transition = [e for k, e in solved.items() if k not in uniform_keys]
    segs = [(rx, g) for rx, ch in cold.items() for g in ch.segments
            if g.extraction is not None and g.extraction.delay_s_per_m is not None]
    rx_s, short = min(segs, key=lambda p: p[1].length_mm * p[1].extraction.delay_s_per_m)
    issues = {(i.kind, i.message) for ch in cold.values() for i in ch.issues}
    return {"board_build_s": t_board, "graph_s": t_graph, "cold_s": t_cold, "warm_s": t_warm,
            "cold_counts": {rx: dict(ch.counts) for rx, ch in cold.items()},
            "cold_timing_s": {rx: dict(ch.timing_s) for rx, ch in cold.items()},
            "warm_counts": {rx: dict(ch.counts) for rx, ch in warm.items()},
            "warm_solves": sum(ch.counts["solves"] + ch.counts["probes"] for ch in warm.values()),
            "lines_own_cuts": {"count": len(own), "solve_s": math.fsum(e.solve_s for e in own)},
            "transition_cuts": {"count": len(transition),
                                "solve_s": math.fsum(e.solve_s for e in transition)},
            "segments": {rx: len(ch.segments) for rx, ch in cold.items()},
            "non_uniform_segments": {rx: sum(not g.uniform for g in ch.segments) for rx, ch in cold.items()},
            "segments_not_within_target": {rx: sum(not g.within_target for g in ch.segments)
                                           for rx, ch in cold.items()},
            "shortest_segment": {"path": rx_s, "index": short.index, "length_mm": short.length_mm,
                                 "delay_s": short.length_mm * 1e-3 * short.extraction.delay_s_per_m,
                                 "uniform": short.uniform},
            "issue_kinds": dict(Counter(k for k, _ in issues)),
            "sections": line_constants(cold)}


# ---- the transient --------------------------------------------------------------------------------------


def channel(lines: dict, corner: str, model) -> tuple:
    """(nodes, items, probes, driver model, model build time, (tau_min_s, what sets it), vias) at
    ``corner``."""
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


def solve_with_check(circuit, probes, h0: float) -> dict:
    """Runs at h0, h0/2 (halving while the h vs h/2 difference exceeds H_CHECK of the swing).
    ``result``: the accepted run; ``first``: the run at h0; ``finest``: the last (smallest h) run."""
    runs = []
    t0 = time.perf_counter()
    res = first = tr.simulate(circuit, step_s=h0, stop_s=STOP_S)
    runs.append({"h_s": h0, "steps": len(res.times_s) - 1, "time_s": time.perf_counter() - t0})
    h = h0
    for _ in range(MAX_HALVINGS):
        t0 = time.perf_counter()
        half = tr.simulate(circuit, step_s=h / 2, stop_s=STOP_S)
        runs.append({"h_s": h / 2, "steps": len(half.times_s) - 1, "time_s": time.perf_counter() - t0})
        swing = max(float(np.ptp(half.node_voltages_v[p])) for p in probes)
        diff = max_diff(res, half, probes)                  # at the coarse run's samples
        if diff <= H_CHECK * swing:
            break
        res, h = half, h / 2
    return {"runs": runs, "h_start_s": h0, "h_accepted_s": h, "h_vs_h2_of_swing": diff / swing,
            "h_check_passed": diff <= H_CHECK * swing, "swing_v": swing,
            "transient_s": sum(r["time_s"] for r in runs), "result": res, "first": first, "finest": half}


def max_diff(res, ref, probes) -> float:
    """max over the probes of |res - ref| (V) at ``res``'s samples (``ref`` interpolated)."""
    return max(float(np.max(np.abs(res.node_voltages_v[p]
                                   - np.interp(res.times_s, ref.times_s, ref.node_voltages_v[p]))))
               for p in probes)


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


def _public(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in ("result", "first", "finest")}


def run_corner(lines: dict, model, corner: str, reuse=None, ngspice: bool = False) -> dict:
    """One corner: the rule, option B, option B + D (``reuse``: (first corner, its option-B h), None
    at the first corner), their totals with the cold and the warm extraction; ngspice if asked."""
    nodes, items, probes, dm, t_models, (tau_min, tau_what), vias = channel(lines, corner, model)
    circuit = assemble(nodes, items, probes)
    h0, t_r, d_min = start_step(model, corner, tau_min, lines)
    rule = solve_with_check(circuit, probes, h0)
    b = solve_with_check(circuit, probes, min(t_r / 20.0, d_min))
    fine, swing = rule["finest"], rule["swing_v"]
    if reuse is None:
        bd = {"h_s": b["h_accepted_s"], "reused_from": None, "checked": True, "runs": b["runs"],
              "transient_s": b["transient_s"], "result": b["result"]}
    else:
        t0 = time.perf_counter()
        res = tr.simulate(circuit, step_s=reuse[1], stop_s=STOP_S)
        dt = time.perf_counter() - t0
        bd = {"h_s": reuse[1], "reused_from": reuse[0], "checked": False,
              "runs": [{"h_s": reuse[1], "steps": len(res.times_s) - 1, "time_s": dt}], "transient_s": dt,
              "result": res}
    bd["h_over_own_t_r_over_20"] = bd["h_s"] / (t_r / 20.0)
    for v in (b, bd):
        v["max_diff_vs_rule_of_swing"] = max_diff(v["result"], fine, probes) / swing
    totals = {f"{name}_{kind}": ex + t_models + v["transient_s"]
              for name, v in (("rule", rule), ("b", b), ("bd", bd))
              for kind, ex in (("cold", lines["cold_s"]), ("warm", lines["warm_s"]))}
    out = {"model_build_s": t_models, "t_r_s": t_r, "tau_min_s": tau_min, "tau_min_from": tau_what,
           "shortest_section_delay_s": d_min, **_public(rule), "option_b": _public(b),
           "option_bd": _public(bd), "totals_s": totals, "extract_plus_solve_s": totals["rule_cold"],
           "functional": functional(rule["result"], dm.buffer),
           "via": {"l_h": vias[0].l_h, "c_f": vias[0].c_f, "warnings": list(vias[0].warnings)}}
    if ngspice:
        out["ngspice"] = {name: ngspice_run(nodes, items, probes, v["h_start_s"], v["first"], swing,
                                            v["runs"][0]["time_s"])
                          for name, v in (("rule", rule), ("b", b))}
    return out


# ---- ngspice (speed reference) ----------------------------------------------------------------------------


def read_binary_raw(path: Path) -> tuple:
    """(variable names, values points x variables) of ngspice's binary raw file with one real plot
    (header lines, ``Variables:``, ``Binary:``, then float64 values point by point)."""
    head, sep, body = path.read_bytes().partition(b"Binary:\n")
    if not sep:
        raise ValueError("no 'Binary:' section")
    text = head.decode("ascii")
    if "Flags: real" not in text:
        raise ValueError("only real (transient) raw files are read")
    n_vars = int(re.search(r"No\. Variables:\s*(\d+)", text).group(1))
    n_points = int(re.search(r"No\. Points:\s*(\d+)", text).group(1))
    names = [line.split()[1].lower() for line in text.split("Variables:\n", 1)[1].splitlines()[:n_vars]]
    if len(body) < 8 * n_vars * n_points:
        raise ValueError(f"{len(body)} bytes of values, {8 * n_vars * n_points} announced")
    return names, np.frombuffer(body, dtype="<f8", count=n_vars * n_points).reshape(n_points, n_vars)


def ngspice_version() -> str | None:
    exe = shutil.which("ngspice")
    if exe is None:
        return None
    out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=60,
                         env=ngspice_env()).stdout
    found = re.search(r"ngspice-[0-9A-Za-z.+\-]+", out)
    return found.group(0) if found else None


#: The environment variables ngspice gets: the oracle runner's allowlist (tests/si_ngspice.py), without
#: its SPICE_ASCIIRAWFILE (the bench reads the binary raw file); SYSTEMROOT on Windows only.
NGSPICE_ENV_KEEP = ("PATH", "HOME", "TMPDIR", "TMP", "TEMP", "LANG")
NGSPICE_ENV_KEEP_PREFIXES = ("LC_",)
NGSPICE_ENV_KEEP_WINDOWS = ("SYSTEMROOT",)
NGSPICE_NOTE = ("not a like-for-like speed comparison, and no ratio is given: the netlist writes each IBIS "
                "driver's Ku/Kd as PWL sources (kt_pwl_points points in all), each PWL point is a breakpoint "
                "where ngspice cuts its step and restarts its integration order, and ngspice runs its own "
                "error control (finer than the native fixed h): most of its time points are the exported "
                "k(t), not the circuit")


def ngspice_env(environ=None, *, windows: bool = os.name == "nt") -> dict:
    """The allowlisted part of ``environ`` (default ``os.environ``) for the ngspice subprocess."""
    environ = os.environ if environ is None else environ
    keep = NGSPICE_ENV_KEEP + (NGSPICE_ENV_KEEP_WINDOWS if windows else ())
    return {k: v for k, v in environ.items() if k in keep or k.startswith(NGSPICE_ENV_KEEP_PREFIXES)}


def kt_pwl_points(nodes, items, probes, stop_s: float) -> int:
    """The PWL points of every table conductance's k(t) in the circuit (each one an ngspice breakpoint)."""
    circuit = assemble(nodes, items, probes)
    return sum(len(waveform_points(e.k, stop_s) or ()) for e in circuit.elements
               if isinstance(e, TableConductance) and e.k is not None)


def ngspice_run(nodes, items, probes, h: float, native, swing: float, native_s: float,
                stop_s: float = STOP_S) -> dict:
    """The channel in ngspice at max step ``h`` to ``stop_s`` (module docstring): the subprocess's wall
    time only, whether it finished, its difference from ``native`` (the native run at ``h``) at the
    probes, the ngspice points against the native steps and the k(t) PWL points (``note``: not a
    like-for-like comparison)."""
    exe = shutil.which("ngspice")
    if exe is None:
        return {"ran": False, "why": "ngspice is not on PATH"}
    netlist = export_spice_items(nodes, items, probes, step_s=h, stop_s=stop_s, title="si_bench channel")
    problems = netlist_problems(netlist.text)
    if problems:
        return {"ran": False, "why": f"unsafe netlist: {problems[:2]}"}
    out = {"ran": True, "h_s": h, "native_single_run_s": native_s, "native_steps": len(native.times_s) - 1,
           "kt_pwl_points": kt_pwl_points(nodes, items, probes, stop_s), "note": NGSPICE_NOTE,
           "netlist_lines": len(netlist.text.splitlines())}
    with tempfile.TemporaryDirectory(prefix="coppernicus-si-bench-ngspice-") as tmp:
        folder = Path(tmp)
        (folder / "circuit.cir").write_text(netlist.text, encoding="ascii")
        env = ngspice_env()
        t0 = time.perf_counter()
        try:
            proc = subprocess.run([exe, "-b", "-n", "-r", "out.raw", "circuit.cir"], cwd=folder, env=env,
                                  capture_output=True, text=True, timeout=NGSPICE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            out.update(finished=False, why=f"timeout after {NGSPICE_TIMEOUT_S} s")
            return out
        out["subprocess_s"] = time.perf_counter() - t0
        out["returncode"] = proc.returncode
        try:
            names, data = read_binary_raw(folder / "out.raw")
        except (OSError, ValueError, AttributeError) as e:
            out.update(finished=False, why=f"raw file not read: {e}")
            return out
    t = data[:, names.index("time")]
    out["points"] = int(len(t))
    out["end_time_s"] = float(t[-1])
    out["finished"] = bool(proc.returncode == 0 and t[-1] >= stop_s * (1 - 1e-9))
    diffs = []
    for p in probes:
        v = data[:, names.index(f"v({netlist.node_names[p]})")]
        diffs.append(float(np.max(np.abs(np.interp(native.times_s, t, v) - native.node_voltages_v[p]))))
    out["max_diff_vs_native_same_h_of_swing"] = max(diffs) / swing
    return out


# ---- the benchmark ----------------------------------------------------------------------------------------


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


def load_average() -> list | None:
    try:
        return [round(x, 2) for x in os.getloadavg()]
    except (AttributeError, OSError):
        return None


def machine() -> dict:
    info = {"platform": platform.platform(), "machine": platform.machine(), "cpus": os.cpu_count(),
            "python": platform.python_version(), "numpy": np.__version__, "ngspice": ngspice_version()}
    if sys.platform == "darwin":
        try:
            info["cpu"] = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True,
                                         text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return info


def _get(d: dict, path: tuple):
    for k in path:
        d = d[k]
    return d


def _stats(values: list) -> dict:
    return {"median": float(np.median(values)), "max": float(max(values)), "min": float(min(values))}


CORNER_QUANTITIES = (
    ("transient_s",), ("option_b", "transient_s"), ("option_bd", "transient_s"),
    ("totals_s", "rule_cold"), ("totals_s", "rule_warm"), ("totals_s", "b_cold"), ("totals_s", "b_warm"),
    ("totals_s", "bd_cold"), ("totals_s", "bd_warm"), ("option_b", "max_diff_vs_rule_of_swing"),
    ("option_bd", "max_diff_vs_rule_of_swing"), ("h_vs_h2_of_swing",), ("option_b", "h_vs_h2_of_swing"),
    ("model_build_s",))


def summary(trials: list, corners) -> dict:
    """Median, max and min of each quantity over the repeats."""
    out = {"extraction_cold_s": _stats([t["extraction"]["cold_s"] for t in trials]),
           "extraction_warm_s": _stats([t["extraction"]["warm_s"] for t in trials]),
           "lines_own_cuts_solve_s": _stats([t["extraction"]["lines_own_cuts"]["solve_s"] for t in trials]),
           "transition_cuts_solve_s": _stats([t["extraction"]["transition_cuts"]["solve_s"] for t in trials]),
           "corners": {}}
    for c in corners:
        rec = {".".join(q): _stats([_get(t["corners"][c], q) for t in trials]) for q in CORNER_QUANTITIES}
        if "ngspice" in trials[0]["corners"][c]:
            for name in ("rule", "b"):
                vals = [t["corners"][c]["ngspice"][name].get("subprocess_s") for t in trials]
                if all(v is not None for v in vals):
                    rec[f"ngspice.{name}.subprocess_s"] = _stats(vals)
                rec[f"ngspice.{name}.native_single_run_s"] = _stats(
                    [t["corners"][c]["ngspice"][name]["native_single_run_s"] for t in trials])
        out["corners"][c] = rec
    return out


def run(corners=CORNERS, memory: bool = True, repeats: int = 1, ngspice: bool = False) -> dict:
    """The benchmark, ``repeats`` times (each with a fresh cache directory): every repeat in full in
    ``trials``, the median and max of each quantity in ``summary``."""
    model = index_ibis_file(IBIS_FILE).parse_model(MODEL)
    trials = []
    for _ in range(max(1, int(repeats))):
        load0 = load_average()
        lines = extract_lines()
        per_corner, reuse = {}, None
        for k, corner in enumerate(corners):
            per_corner[corner] = run_corner(lines, model, corner, reuse, ngspice=ngspice and k == 0)
            if reuse is None:
                reuse = (corner, per_corner[corner]["option_b"]["h_accepted_s"])
        trials.append({"load_average_start": load0, "load_average_end": load_average(), "extraction": lines,
                       "corners": per_corner})
    summ = summary(trials, corners)
    doc = {"tool": "tools/si_bench.py", "task": "0.6 (re-measure with the production extractor)",
           "coppernicus": __version__, "machine": machine(),
           "channel": {"sections": [s.__dict__ for s in SECTIONS], "vias": [v[0] for v in VIAS], "via": VIA,
                       "r_series_ohm": R_SERIES_OHM, "driver": MODEL, "receivers": [MODEL, MODEL],
                       "edges": [list(e) for e in EDGES], "stop_s": STOP_S,
                       "total_length_mm": sum(s.length_mm for s in SECTIONS)},
           "board": {"dielectrics_mm": list(DIEL_MM), "eps_r": ER, "copper_mm": T_CU_MM, "pad_mm": PAD_MM,
                     "plane_margin_mm": PLANE_MARGIN_MM, "vias": "blind F.Cu-In2.Cu, antipad in In1.Cu"},
           "extractor": {"module": "coppernicus.engine.si.extract", "version": X.EXTRACTOR_VERSION,
                         "workers": 1, "cache": "COPPERNICUS_CACHE_DIR: a fresh temporary directory per "
                         "repeat (cold); warm: the same directory after clear_memory (disk hits)"},
           "corner_order": list(corners), "repeats": len(trials), "summary": summ, "trials": trials}
    doc["gate_d1"] = {"limit_s": GATE_D1_S, "note": "one corner: net graph + both paths extracted + "
                      "driver/receiver models + transient; recorded, not asserted in CI"}
    for key in ("rule_cold", "rule_warm", "b_cold", "b_warm", "bd_cold", "bd_warm"):
        med = max(summ["corners"][c][f"totals_s.{key}"]["median"] for c in corners)
        top = max(summ["corners"][c][f"totals_s.{key}"]["max"] for c in corners)
        doc["gate_d1"][key] = {"worst_corner_median_s": med, "worst_corner_max_s": top,
                               "pass_median": med < GATE_D1_S, "pass_max": top < GATE_D1_S}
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
    ap.add_argument("--repeats", type=int, default=1,
                    help="whole-benchmark repeats (median and max reported)")
    ap.add_argument("--ngspice", action="store_true", help="also time ngspice on the first corner")
    args = ap.parse_args(argv)
    doc = run(tuple(args.corners), memory=not args.no_memory, repeats=args.repeats, ngspice=args.ngspice)
    text = json.dumps(doc, indent=2, default=float)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
