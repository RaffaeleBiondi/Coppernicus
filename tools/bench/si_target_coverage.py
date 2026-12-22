"""Check the SI accuracy target's stated errors against the full level on synthetic boards (0.6.x).

    uv run python tools/bench/si_target_coverage.py [--case NAME]... [--set standard|one_end|situation]...
                                                    [--workers N] [--cache DIR] [--json FILE]

Every board of ``tests/si_target_cases.py`` is extracted at the full level and at the 5 % target at
t_r = 0.3, 1 and 3 ns. Per cell with a reliable estimate: its measured error (its Z0 and delay against the
full level's sections over the same span, L and C summed) must not pass its stated one, and its coupling
window should be the full level's there. Per line with cells of several pieces: the change of the lossless
response (a trapezoid edge through 20 and 50 ohm into an open end) from the pieces' profile to the cells'
must not pass the waveform term 2·B. Prints one line per case and edge and the totals quoted in
docs/signal-integrity.md ("The accuracy target"). Exit code 1 when a cell states less than it measures or a
line's response changes by more than 2·B. Synthetic boards only.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))

import si_target_cases as C  # noqa: E402

from coppernicus.engine.si import extract as X  # noqa: E402

EDGES_S = (0.3e-9, 1e-9, 3e-9)
SETS = {"standard": C.standard_cases, "one_end": C.one_end_cases, "situation": C.situation_cases}


def waveform_change_pct(profile, t_r: float) -> float:
    pieces, cells = [(a, b, z, d) for _, a, b, z, d in profile], C.cells_profile(profile)
    change = 0.0
    for rs in (20.0, 50.0):
        for one, other in zip(C.lossless_response(pieces, t_r, rs), C.lossless_response(cells, t_r, rs)):
            change = max(change, 100.0 * float(np.abs(one - other).max()))
    return change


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
                profile = ex.target["profile"]
                if any(s.cell is not None and s.cell.pieces > 1 for s in ex.segments):
                    waves.append({"case": name, "t_r_ns": t_r * 1e9,
                                  "dv_pct": waveform_change_pct(profile, t_r),
                                  "bound_pct": ex.target["waveform_bound_pct_of_swing"]})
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
    over = [w for w in waves if w["dv_pct"] > w["bound_pct"] + 1e-9]
    print(f"\n{len(cases)} boards, {len(rows)} cells, stated below measured {len(low)}, "
          f"{sum(r['stated_pct'] <= 5.0 for r in rows)} within 5 %")
    for label, some in (("all", rows), ("by situation", [r for r in rows if r["situation"]]),
                        ("grown", [r for r in rows if r["grown"]])):
        if some:
            q = ratios(some)
            print(f"{label}: {len(some)} cells, measured max {max(r['measured_pct'] for r in some):.2f} %, "
                  f"stated/measured smallest {q[0]:.2f}, median {statistics.median(q):.2f}; another window "
                  f"than the full level's: {sum(not r['window_is_full_s'] for r in some)}")
    if waves:
        print(f"waveform: {len(waves)} lines with cells of several pieces, above 2B {len(over)}, "
              f"largest change {max(w['dv_pct'] for w in waves):.3f} %, 2B/change smallest "
              f"{min(w['bound_pct'] / max(w['dv_pct'], 1e-9) for w in waves):.2f}")
    for r in low:
        print("BELOW", r)
    print(f"{time.perf_counter() - t0:.0f} s")
    if args.json:
        Path(args.json).write_text(json.dumps({"cells": rows, "waveforms": waves}, indent=1),
                                   encoding="utf-8")
    return 1 if low or over else 0


if __name__ == "__main__":
    sys.exit(main())
