"""Per-step cost of the SI transient engine on the benchmark channel of ``tools/si_bench.py`` (task 2.2,
G0 decision A: a per-step speed-up, target >= 2x on the same cases and machine, waveforms identical
to the pre-change engine to 1e-12 relative at the same h).

The channel, its lines and its IBIS driver/receivers are the benchmark's own (``tools/si_bench.py``,
imported, not changed); the lines are extracted once and kept in a JSON file (``--lines``) so every
run solves the same circuit. For each corner and each step of ``--steps`` the transient is run
``--repeats`` times; the median wall time per grid step is reported with the machine's load average
(``os.getloadavg``: other processes share the machine, so compare medians taken close together).

Two step rules are measured per corner: ``rule_A9`` the pre-G0 start step min(t_r/20, tau_min/2,
shortest section delay) with the benchmark's own lumped tau_min (h = 0.915 ps), and ``rule_B`` the
G0 start step min(t_r/20, shortest section delay).

``--save FILE.npz`` stores every run's waveforms (probes and source currents); ``--compare FILE.npz``
reports the largest relative difference against such a file (max |a - b| / max |b| per waveform).
To measure the engine of another checkout, put its ``src`` first on ``PYTHONPATH``.

Usage::

    uv run --no-sync python tools/si_step_speed.py --lines LINES.json [--corners typ min max]
        [--rules rule_A9 rule_B] [--repeats 3] [--save FILE.npz] [--compare FILE.npz] [--out FILE.json]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import statistics
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def si_bench():
    """``tools/si_bench.py`` as a module (it is not a package)."""
    if "si_bench" in sys.modules:
        return sys.modules["si_bench"]
    spec = importlib.util.spec_from_file_location("si_bench", ROOT / "tools" / "si_bench.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["si_bench"] = module                  # dataclasses look their module up while it loads
    spec.loader.exec_module(module)
    return module


def lines_of(path: Path | None) -> dict:
    """The benchmark's extracted lines, from ``path`` when it exists, else extracted (and written)."""
    bench = si_bench()
    if path is not None and path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    lines = bench.extract_lines()
    if path is not None:
        path.write_text(json.dumps(lines, indent=1, default=float) + "\n", encoding="utf-8")
    return lines


def case(lines: dict, model, corner: str, rule: str):
    """(circuit, h, stop) of one benchmark case."""
    bench = si_bench()
    from coppernicus.engine.si.circuit import assemble
    nodes, items, probes, _dm, _t, (tau_min, _what), _vias = bench.channel(lines, corner, model)
    h_a9, t_r, d_min = bench.start_step(model, corner, tau_min, lines)
    h = h_a9 if rule == "rule_A9" else min(t_r / 20.0, d_min)
    return assemble(nodes, items, probes), h, bench.STOP_S


def synthetic_cases() -> dict:
    """Small circuits that reach the engine paths the benchmark does not (it solves on the grid only,
    with Newton): ``{name: (circuit, h, stop)}``. Synthetic values only.

    * ``line_into_c``: an ideal step at t = 0 (BE sub-steps) through a line into a capacitor;
    * ``split_newton``: an ideal step inside the last sub-step before a grid time (a split sub-step)
      through a line into a diode clamp and a capacitor (Newton in BE and trapezoidal sub-steps and in
      the split pieces), the delay not a multiple of h;
    * ``mtl_pair``: a coupled two-conductor line, ramp drive, modal delays not multiples of h;
    * ``linear_ladder``: an RLC ladder under an ideal periodic pulse with edges between grid times
      (the linear path: BE intervals, sub-step means, splits);
    * ``k_jump``: a table conductance whose k(t) jumps between grid times, behind a line;
    * ``current_source``: a current source with jumps into an RC (imposed-current report).
    """
    from coppernicus.engine.si.circuit import (
        MTL,
        Capacitor,
        Circuit,
        CurrentSource,
        Dc,
        Inductor,
        Pulse,
        Pwl,
        Resistor,
        Step,
        TableConductance,
        TLine,
        VoltageSource,
    )
    diode_v = tuple(np.linspace(-1.0, 1.0, 50).tolist())
    diode_i = tuple((1e-14 * np.expm1(np.array(diode_v) / 0.025852)).tolist())
    h = 7e-12
    out = {}
    out["line_into_c"] = (Circuit(nodes=["s", "n1", "f"], probes=["n1", "f"], elements=[
        VoltageSource("VS", "s", "0", Step(0.0, 3.3)), Resistor("RS", "s", "n1", 50.0),
        TLine("T1", "n1", "f", 50.0, 1e-9), Capacitor("CL", "f", "0", 0.2e-12)]), 50e-12, 6e-9)
    out["split_newton"] = (Circuit(nodes=["s", "n1", "f", "rail"], probes=["n1", "f"], elements=[
        VoltageSource("VS", "s", "0", Step(0.0, 5.0, t0_s=(20 + 15.5 / 16) * h)),
        Resistor("RS", "s", "n1", 25.0), TLine("T1", "n1", "f", 50.0, 0.3337e-9),
        VoltageSource("VR", "rail", "0", Dc(3.3)), TableConductance("DCLAMP", "f", "rail", diode_v, diode_i),
        Capacitor("CF", "f", "0", 1e-12)]), h, 3e-9)
    l_m = ((420e-9, 70e-9), (70e-9, 310e-9))
    c_m = ((95e-12, -14e-12), (-14e-12, 125e-12))
    out["mtl_pair"] = (Circuit(nodes=["s", "n1", "n2", "f1", "f2"], probes=["n1", "n2", "f1", "f2"],
                               elements=[
        VoltageSource("VS", "s", "0", Pwl((0.05e-9, 0.2e-9), (0.0, 1.0))), Resistor("RS", "s", "n1", 50.0),
        Resistor("RN2", "n2", "0", 50.0), MTL("M1", ("n1", "n2"), ("f1", "f2"), l_m, c_m, 0.07),
        Resistor("RF1", "f1", "0", 50.0), Resistor("RF2", "f2", "0", 50.0)]), 6.1e-12, 4e-9)
    nodes, elements = ["in"], [VoltageSource("VP", "in", "0", Pulse(0.0, 1.0, 0.1234e-9, 0.0, 0.0, 0.3e-9,
                                                                         0.7e-9))]
    prev = "in"
    for k in range(20):
        a, b = f"a{k}", f"b{k}"
        nodes += [a, b]
        elements += [Resistor(f"R{k}", prev, a, 5.0), Inductor(f"L{k}", a, b, 2e-9),
                     Capacitor(f"C{k}", b, "0", 0.8e-12)]
        prev = b
    elements.append(Resistor("RT", prev, "0", 50.0))
    out["linear_ladder"] = (Circuit(nodes=nodes, probes=["a0", "b9", prev], elements=elements), 1e-12, 4e-9)
    out["k_jump"] = (Circuit(nodes=["s", "n1", "f"], probes=["n1", "f"], elements=[
        VoltageSource("VS", "s", "0", Dc(2.0)), Resistor("RS", "s", "n1", 50.0),
        TLine("T1", "n1", "f", 50.0, 0.41e-9),
        TableConductance("GK", "f", "0", (-1.0, 1.0), (-0.01, 0.01),
                         k=Pwl((0.5e-9, (100 + 3.3 / 16) * h, (100 + 3.3 / 16) * h, 1.5e-9),
                               (1.0, 2.0, 0.5, 3.0))),
        Capacitor("CF", "f", "0", 0.5e-12)]), h, 3e-9)
    out["current_source"] = (Circuit(nodes=["n"], probes=["n"], elements=[
        CurrentSource("I1", "0", "n", Pwl((0.2e-9, 0.2e-9, 0.9e-9, (130 + 15.7 / 16) * h,
                                           (130 + 15.7 / 16) * h), (0.0, 0.01, 0.02, 0.02, -0.005))),
        Resistor("R1", "n", "0", 50.0), Capacitor("C1", "n", "0", 3e-12)]), h, 2e-9)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--lines", type=Path, default=None)
    ap.add_argument("--synthetic", action="store_true", help="also run the synthetic coverage cases")
    ap.add_argument("--no-bench", action="store_true", help="skip the benchmark channel")
    ap.add_argument("--corners", nargs="+", default=["typ", "min", "max"])
    ap.add_argument("--rules", nargs="+", default=["rule_A9", "rule_B"], choices=["rule_A9", "rule_B"])
    ap.add_argument("--halves", type=int, default=0, help="also run h/2 ... h/2^n (the acceptance's runs)")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--save", type=Path, default=None)
    ap.add_argument("--compare", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    from coppernicus.engine.si import transient as tr
    from coppernicus.engine.si.ibis import index_ibis_file
    runs = []                                         # (corner or case name, rule, circuit, h0, stop)
    if not args.no_bench:
        bench = si_bench()
        model = index_ibis_file(bench.IBIS_FILE).parse_model(bench.MODEL)
        lines = lines_of(args.lines)
        for corner in args.corners:
            for rule in args.rules:
                runs.append((corner, rule, *case(lines, model, corner, rule)))
    if args.synthetic:
        for name, (circuit, h0, stop) in synthetic_cases().items():
            runs.append((name, "synthetic", circuit, h0, stop))
    ref = dict(np.load(args.compare)) if args.compare else None
    saved: dict = {}
    rows = []
    for corner, rule, circuit, h0, stop in runs:
        for halving in range(args.halves + 1):
            h = h0 / 2 ** halving
            times, res = [], None
            for _ in range(max(1, args.repeats)):
                t0 = time.perf_counter()
                res = tr.simulate(circuit, step_s=h, stop_s=stop)
                times.append(time.perf_counter() - t0)
            steps = len(res.times_s) - 1
            key = f"{corner}/{rule}/{halving}"
            waves = {f"{key}/v/{p}": v for p, v in res.node_voltages_v.items()}
            waves.update({f"{key}/i/{s}": v for s, v in res.source_currents_a.items()})
            waves[f"{key}/t"] = res.times_s
            saved.update(waves)
            row = {"corner": corner, "rule": rule, "h_s": h, "steps": steps, "n_solves": res.n_solves,
                   "newton_iterations": res.newton_iterations, "n_factorizations": res.n_factorizations,
                   "seconds": times, "median_s": statistics.median(times),
                   "us_per_step": 1e6 * statistics.median(times) / steps,
                   "loadavg_1min": os.getloadavg()[0]}
            if ref is not None:
                worst = 0.0
                for name, v in waves.items():
                    b = ref[name]
                    if v.shape != b.shape:
                        worst = float("inf")
                        break
                    scale = float(np.max(np.abs(b))) or 1.0
                    worst = max(worst, float(np.max(np.abs(v - b))) / scale)
                row["max_rel_diff_vs_ref"] = worst
            rows.append(row)
            print(f"{corner:>3} {rule:>7} h={h:.4g} s steps={steps} solves={res.n_solves} "
                  f"newton={res.newton_iterations} fact={res.n_factorizations} "
                  f"median {row['median_s']:.3f} s = {row['us_per_step']:.1f} us/step "
                  f"(runs {', '.join(f'{t:.3f}' for t in times)}; load {row['loadavg_1min']:.2f})"
                  + (f" max rel diff {row['max_rel_diff_vs_ref']:.3g}" if ref is not None else ""),
                  flush=True)
    if args.save:
        np.savez(args.save, **saved)
    if args.out:
        args.out.write_text(json.dumps({"rows": rows, "loadavg": os.getloadavg()}, indent=1) + "\n",
                            encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
