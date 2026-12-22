"""Check the SI accuracy target's stated errors against the full level on synthetic boards (0.6.x).

    uv run python tools/bench/si_target_coverage.py [--case NAME]... [--workers N] [--cache DIR] [--json FILE]
                                                    [--set standard|one_end|situation|tight]...

Every board of ``tests/si_target_cases.py`` is extracted at the full level and at the 5 % target at
t_r = 0.3, 1 and 3 ns. Two things are checked:

* per cell with a reliable estimate, its measured error (its Z0 and delay against the full level's sections
  over the same span, L and C summed) must not pass its stated one, and its coupling window should be the
  full level's there. The set "tight" has copper 0.05 to 0.5 mm beside the line (0.6.2);
* per line with cells of several pieces and per kind of end (``ENDS``: drivers of 5 to 100 ohm, a die
  capacitance and package, a series resistor, open, capacitive and resistive loads, a stub, a clock at the
  line's resonance), the change of the response from the pieces' profile to the cells' must not pass the
  waveform term ``si solve`` states. The extraction's own 2·B (one passage of one edge) is printed beside it.

Prints one line per case and edge and the totals quoted in docs/signal-integrity.md ("The accuracy target").
Exit code 0 when no stated figure is below its measured one, 1 when one is. Synthetic boards only.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))

import si_target_cases as C  # noqa: E402

from coppernicus.engine.si import extract as X  # noqa: E402

EDGES_S = (0.3e-9, 1e-9, 3e-9)
SETS = {"standard": C.standard_cases, "one_end": C.one_end_cases, "situation": C.situation_cases,
        "tight": C.tight_cases}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--case", action="append", help="this board only (repeatable)")
    ap.add_argument("--set", action="append", choices=list(SETS), help="this set only (repeatable)")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--cache", help="the extraction cache's folder (default: a temporary one)")
    ap.add_argument("--json", help="write every cell's figures here")
    args = ap.parse_args(argv)
    cases = {n: (kind, c) for kind in (args.set or SETS) for n, c in SETS[kind]().items()
             if not args.case or n in args.case}
    unknown = set(args.case or ()) - set(cases)
    if unknown:
        ap.error(f"no case {', '.join(sorted(unknown))}")
    rows, waves, t0 = [], [], time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        cache = X.ExtractionCache(args.cache or tmp)
        for name, (kind, case) in cases.items():
            t = time.perf_counter()
            full = C.extract(case, cache, workers=args.workers)
            for t_r in EDGES_S:
                ex = C.extract(case, cache, X.ExtractorSettings(target_pct=5.0), args.workers, t_r)
                mine = []
                for s in ex.segments:
                    measured = C.measured_pct(full, s)
                    if s.cell is None or not s.estimate_reliable or measured is None:
                        continue
                    mine.append({
                        "case": name, "set": kind, "t_r_ns": t_r * 1e9, "start_mm": s.start_mm,
                        "end_mm": s.end_mm, "pieces": s.cell.pieces, "stated_pct": s.estimate_pct,
                        "measured_pct": measured, "grown": s.window_mm != s.default_window_mm,
                        "window_is_full_s": C.full_windows(full, s) == {s.window_mm},
                        "situation": s.cell.calibration.startswith("its situation")})
                rows += mine
                if any(s.cell is not None and s.cell.pieces > 1 for s in ex.segments):
                    for end, what in C.ENDS.items():
                        dv, stated, two_b = C.waveform_terms(ex.target, t_r, what)
                        waves.append({"case": name, "t_r_ns": t_r * 1e9, "end": end, "dv_pct": dv,
                                      "stated_pct": stated, "two_b_pct": two_b})
                low = [r for r in mine if r["measured_pct"] > r["stated_pct"]]
                print(f"{name:22s} {t_r * 1e9:4.1f} ns  {len(mine):3d} cells, "
                      f"{sum(r['situation'] for r in mine):2d} by situation, "
                      f"{sum(r['grown'] for r in mine):2d} grown, "
                      f"{sum(not r['window_is_full_s'] for r in mine)} with another window than full"
                      + (f", {len(low)} STATED BELOW MEASURED" if low else ""), flush=True)
            print(f"{'':22s} {time.perf_counter() - t:.1f} s", flush=True)

    def ratios(some):
        return sorted(r["stated_pct"] / max(r["measured_pct"], 1e-9) for r in some)
    low = [r for r in rows if r["measured_pct"] > r["stated_pct"]]
    over = [w for w in waves if w["dv_pct"] > w["stated_pct"] + 1e-9]
    print(f"\n{len(cases)} boards, {len(rows)} cells, stated below measured {len(low)}, "
          f"{sum(r['stated_pct'] <= 5.0 for r in rows)} within 5 %")
    for label, some in (("all", rows), ("by situation", [r for r in rows if r["situation"]]),
                        ("grown", [r for r in rows if r["grown"]])):
        if some:
            q = ratios(some)
            print(f"{label}: {len(some)} cells, measured max {max(r['measured_pct'] for r in some):.2f} %, "
                  f"stated/measured smallest {q[0]:.2f}, median {statistics.median(q):.2f}; another window "
                  f"than the full level's: {sum(not r['window_is_full_s'] for r in some)}")
    for end in C.ENDS:
        some = [w for w in waves if w["end"] == end]
        if some:
            print(f"waveform, {end}: {len(some)} lines, largest change "
                  f"{max(w['dv_pct'] for w in some):.3f} %, "
                  f"stated/change smallest {min(w['stated_pct'] / max(w['dv_pct'], 1e-9) for w in some):.2f} "
                  f"(2B alone {min(w['two_b_pct'] / max(w['dv_pct'], 1e-9) for w in some):.2f})")
    if waves:
        print(f"waveform: {len(waves)} checks, stated below the change {len(over)}")
    for r in low:
        print("BELOW", r)
    for w in over:
        print("WAVEFORM BELOW", w)
    print(f"{time.perf_counter() - t0:.0f} s")
    if args.json:
        Path(args.json).write_text(json.dumps({"cells": rows, "waveforms": waves}, indent=1),
                                   encoding="utf-8")
    return 1 if low or over else 0


if __name__ == "__main__":
    sys.exit(main())
