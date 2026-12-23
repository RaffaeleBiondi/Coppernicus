"""Check the stated errors of the coupling terms (L, C, Kb, Kf of 2 to 5 lines) on synthetic cuts (0.7.0).

    uv run python tools/bench/si_coupling_error.py run DIR [--set NAME] [--from I] [--to J] [--workers N]
    uv run python tools/bench/si_coupling_error.py report DIR [--set NAME]
    uv run python tools/bench/si_coupling_error.py fd DIR
    uv run python tools/bench/si_coupling_error.py hidden

``run`` solves the cuts of ``tests/si_coupling_cases.py`` (sets "standard"; "broken", planes with a slot, an
edge or none; "core", dense striplines between a core and a prepreg; "fresh", more standard ones; "held",
kept out of the choice of the Kf error's constants, only to check them) on the meshes 8h, 4h, 2h, h and h/2,
and at h in the box doubled once and twice. It appends each cut's matrices to DIR/<set>.jsonl and skips the
cuts already there, so it can be run in parts. About 5 s and up to 1 GB per cut and process.

``report`` states the errors of :func:`coppernicus.engine.si.coupling_error.matrix_errors` at full and at
quick on every cut and compares them with the true ones, term by term (L, C, Kb, Kf). Truth: the values of
2h, h and h/2 extrapolated, plus the change of the two larger boxes and its tail (a dipole's: a quarter per
doubling). Exit code 1 when a reliable stated error is below the true one.

``fd`` checks that truth against an independent method: the finite differences of ``tests/si_refs/fd.py``
on grids of 0.01, 0.005 and 0.0025 mm, extrapolated, on ten cuts in a small grounded box (the same box in
both, so no box term). Each excitation is one solve; about 5 min, up to 1 GB. The numbers are kept in
DIR/fd.jsonl.

``hidden`` measures what a quiet line between two others does to their coupling: the middle line a member
closed on its own impedance (and one held by a 25 ohm driver, open into 5 pF), against the middle line as
0 V copper, and against no line there. Peaks on the third line per volt launched on the first, both matched.

Synthetic cuts only. The numbers are quoted in ``engine/si/coupling_error.py``.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))

import si_coupling_cases as K  # noqa: E402
from si_refs import fd  # noqa: E402

from coppernicus.engine.si.circuit import (  # noqa: E402
    MTL,
    Capacitor,
    Circuit,
    Resistor,
    Step,
    VoltageSource,
)
from coppernicus.engine.si.coupling_error import coupling_terms, matrix_errors  # noqa: E402
from coppernicus.engine.si.transient import simulate  # noqa: E402
from coppernicus.engine.si.xsection import resolved, solve  # noqa: E402

SETS = {"standard": K.specs, "broken": K.broken_plane_specs, "core": K.core_prepreg_specs,
        "fresh": K.fresh_specs, "held": K.held_out_specs}
#: The rule's constants were chosen on the standard cuts below this number; the later ones check them.
CHOSEN_ON = 170


def _rows(path: Path) -> list:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


# ---- the campaign ---------------------------------------------------------------------------------------


def campaign_cut(kind: str, i: int) -> dict:
    t0 = time.perf_counter()
    solves = K.solved_levels(K.section(SETS[kind](i + 1)[i]), K.LEVELS, boxes=2)
    return {"set": kind, "i": i, "solves": solves, "s": time.perf_counter() - t0}


def run(args) -> int:
    path = Path(args.dir) / f"{args.set}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = {r["i"] for r in _rows(path)}
    todo = [i for i in range(args.first, args.to) if i not in done]
    failed = 0
    for k in range(0, len(todo), 10):                 # new processes every ten cuts: the memory goes back
        with ProcessPoolExecutor(args.workers) as pool, path.open("a", encoding="utf-8") as f:
            jobs = {pool.submit(campaign_cut, args.set, i): i for i in todo[k:k + 10]}
            for job in as_completed(jobs):
                try:
                    row = job.result()
                except (ValueError, RuntimeError) as e:
                    failed += 1
                    print(f"cut {jobs[job]}: {type(e).__name__}: {e}", flush=True)
                    continue
                f.write(json.dumps(row) + "\n")
                f.flush()
    print(f"{len(todo) - failed} cuts added, {failed} failed, {len(done)} already there")
    return 1 if failed else 0


def report(args) -> int:
    rows = sorted(_rows(Path(args.dir) / f"{args.set}.jsonl"), key=lambda r: r["i"])
    specs = SETS[args.set](max(r["i"] for r in rows) + 1)
    below = 0
    print(f"{args.set}: {len(rows)} cuts, {sum(r['s'] for r in rows) / len(rows):.1f} s each")
    for level in ("full", "quick"):
        checks, unreliable = [], {}
        for r in rows:
            spec = specs[r["i"]]
            truth = K.truth(r["solves"])
            stated = matrix_errors(*K.by_level(r["solves"]), level, K.features(spec, r["solves"], level))
            if not stated.error_reliable:
                unreliable[spec.name] = stated.reason
            checks += [(spec.name, stated.error_reliable, *c) for c in K.compared(stated, truth)]
        parts = [("all cuts", lambda k: True)]
        if args.set == "standard":
            parts = [(f"cuts below {CHOSEN_ON}", lambda k: k < CHOSEN_ON),
                     (f"cuts from {CHOSEN_ON}", lambda k: k >= CHOSEN_ON)]
        for part, keep in parts:
            names = {specs[r["i"]].name for k, r in enumerate(rows) if keep(r["i"])}
            some = [c for c in checks if c[0] in names and c[1]]
            low = [c for c in some if c[4] > c[3]]
            below += len(low)
            print(f"  {level}, {part}: {len({c[0] for c in some})} reliable cuts, {len(some)} terms, stated "
                  f"below true {len(low)}")
            for c in low:
                print(f"    BELOW {c[0]} {c[2]}: stated {c[3]:.3g}, true {c[4]:.3g}")
        for what in ("L self", "L mutual", "C self", "C mutual", "Kb", "Kf"):
            some = [c for c in checks if c[1] and c[2].startswith(what)]
            q = sorted(c[3] / max(c[4], 1e-30) for c in some)
            if q:
                print(f"  {level} {what:9s} stated/true smallest {q[0]:.2f}, 1 % {q[len(q) // 100]:.2f}, "
                      f"median {statistics.median(q):.2f}; stated median "
                      f"{statistics.median(c[3] for c in some):.3g}, largest {max(c[3] for c in some):.3g}")
        reasons = {}
        for name, why in unreliable.items():
            reasons.setdefault(why, []).append(name)
        for why, names in reasons.items():
            wrong = {c[0] for c in checks if c[0] in names and c[4] > c[3]}
            print(f"  {level}: {len(names)} not reliable ({why}); a stated error below the true one on "
                  f"{len(wrong)} of them")
    return 1 if below else 0


# ---- finite differences ------------------------------------------------------------------------------------


def fd_specs() -> list:
    """Ten cuts whose every edge is on the 0.01 mm grid, in a box 0.8 or 1.2 mm off the first member."""
    def s(name, kind, w, g, h, *a, **k):
        t = 0.04 if kind == "microstrip" else 0.02
        window = 0.8 if sum(g) < 0.25 else 1.2
        return K.Spec(f"fd-{name}", kind, w, g, h, *a, thickness_mm=t, window_mm=window, **k)
    return [
        s("micro-2", "microstrip", (.2, .2), (.2,), .12, er_below=4.2),
        s("micro-2-close", "microstrip", (.2, .2), (.1,), .2, er_below=4.2),
        s("micro-3-mask", "microstrip", (.16, .16, .16), (.24, .24), .12, er_below=4.2, mask_mm=.02),
        s("micro-2-guard", "microstrip", (.2, .2), (.48,), .12, er_below=4.2, pour="guard"),
        s("micro-2-pour", "microstrip", (.2, .2), (.3,), .12, er_below=4.2, pour="both", beside_mm=.16),
        s("strip-2", "stripline", (.16, .16), (.16,), .2, .2),
        s("strip-3-unequal", "stripline", (.12, .2, .16), (.16, .24), .12, .3, er_below=3.6, er_above=4.4),
        s("strip-2-floating", "stripline", (.16, .16), (.48,), .2, .2, floating="between"),
        s("broad-2", "broadside", (.2, .2), (.2,), .2, .2, .12, .06, er_above=3.4),
        s("broad-4", "broadside", (.12, .12, .12, .12), (.24, .24), .16, .16, .16, .18)]


def fd_matrices(spec, d: float) -> tuple:
    """(C, C0) (F/m) of the members on a grid of step ``d``: the energy of each pair of lines at 1 V."""
    sec = K.section(spec)
    x0, tol = sec.box.x0_mm, 1e-9
    live = [c for c in sec.conductors if c.role != "reference"]
    ground = [s for c in sec.conductors if c.role == "reference" for s in c.shapes]

    def corners(s):
        return s.exterior_mm[0] + s.exterior_mm[2]             # rectangles: (x0, z0), (x1, z1)
    copper_top = max(corners(s)[3] for c in live for s in c.shapes)
    lids = [corners(s)[1] for s in ground if corners(s)[1] > copper_top]
    top = min(lids, default=sec.box.z1_mm)                   # the lower plane is y = 0, the upper the top
    ground = [s for s in ground if 0.0 < corners(s)[1] < top]

    def cells(length: float) -> int:
        n = round(length / d)
        if abs(n * d - length) > 1e-6:
            raise ValueError(f"{spec.name}: {length} mm is off the {d} mm grid")
        return n
    for s in [s for c in live for s in c.shapes] + ground:
        a, b, e, f = corners(s)
        for v in (a - x0, b, e - x0, f):
            cells(v)
    nx, ny = cells(sec.box.x1_mm - x0) + 1, cells(top) + 1

    def nodes(s, x, y):
        a, b, e, f = corners(s)
        return (x + x0 >= a - tol) & (x + x0 <= e + tol) & (y >= b - tol) & (y <= f + tol)

    def eps(x, y):
        out = np.ones_like(x)
        for q in sec.dielectrics:
            out = np.where((y > q.z0_mm) & (y < q.z1_mm), q.epsilon_r, out)
        for q in sec.coats:
            z, t = q.surface_z_mm, q.thickness_mm
            inside = (y > z) & (y < z + t)
            for s in [s for c in live for s in c.shapes] + ground:
                a, _, e, f = corners(s)
                inside |= (y > z) & (y < f + t) & (x + x0 > a - t) & (x + x0 < e + t)
            out = np.where(inside, q.epsilon_r, out)
        return out

    def matrix(medium):
        def energy(volts) -> float:
            def cond(x, y):
                for c, v in zip(live, volts):
                    for s in c.shapes:
                        yield nodes(s, x, y), v
                for s in ground:
                    yield nodes(s, x, y), 0.0
            return fd.EPS0_F_PER_M * fd.solve(nx, ny, d, medium, cond)
        n = len(live)
        one = np.eye(n)
        out = np.diag([energy(one[i]) for i in range(n)])
        for i in range(n):
            for j in range(i + 1, n):
                out[i, j] = out[j, i] = 0.5 * (energy(one[i] + one[j]) - out[i, i] - out[j, j])
        f = [k for k, c in enumerate(live) if c.role == "floating"]
        m = [k for k in range(n) if k not in f]
        if f:                                                  # charge-neutral: eliminated
            out = out[np.ix_(m, m)] - out[np.ix_(m, f)] @ np.linalg.solve(out[np.ix_(f, f)],
                                                                         out[np.ix_(f, m)])
        return out
    return matrix(eps), matrix(lambda x, y: np.ones_like(x))


def _fd_limit(grids) -> np.ndarray:
    """Term by term to d -> 0, at the observed order; 4/3 (a square corner's) where none is observed."""
    out = np.empty_like(grids[0])
    for ij in np.ndindex(out.shape):
        v = [g[ij] for g in grids]
        try:
            e = fd.richardson(v)
            if not 0.5 <= e.order <= 3.0:
                raise ValueError
        except ValueError:
            e = fd.richardson(v[1:], order=4.0 / 3.0)
        out[ij] = e.value
    return out


def check_fd(args) -> int:
    path = Path(args.dir) / "fd.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = {r["name"]: r for r in _rows(path)}
    below = 0
    print("largest difference of any term, % of sqrt(self x self): truth against finite differences (their "
          "last extrapolation step), and the least stated error / difference, terms over 0.02 %")
    for spec in fd_specs():
        if spec.name not in done:
            grids = [fd_matrices(spec, d) for d in (0.01, 0.005, 0.0025)]
            done[spec.name] = {"name": spec.name, "grids": [[m.tolist() for m in g] for g in grids],
                               "solves": K.solved_levels(K.section(spec), K.LEVELS)}
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(done[spec.name]) + "\n")
        r = done[spec.name]
        c, c0 = ([np.array(g[k]) for g in r["grids"]] for k in (0, 1))
        ref = {"C": _fd_limit(c), "L": K.inductance(_fd_limit(c0))}
        last = {"C": c[-1], "L": K.inductance(c0[-1])}
        true = K.truth(r["solves"])
        got = {"C": true.c, "L": true.l}
        text = []
        for what in ("L", "C"):
            s = np.sqrt(np.diag(ref[what]))
            scale = np.outer(s, s)
            diff = np.abs(got[what] - ref[what])
            text.append(f"{what} {100 * np.max(diff / scale):.3f} "
                        f"({100 * np.max(np.abs(last[what] - ref[what]) / scale):.3f})")
            for level in ("full", "quick"):
                e = matrix_errors(*K.by_level(r["solves"]), level, K.features(spec, r["solves"], level))
                value, stated = ((e.l_h_per_m, e.l_error_h_per_m) if what == "L" else
                                 (e.c_f_per_m, e.c_error_f_per_m))
                off = np.abs(value - ref[what])
                seen = off / scale > 2e-4
                q = np.min(stated[seen] / off[seen]) if seen.any() else math.inf
                below += q < 1.0
                text.append(f"{level} {q:.2f}")
        print(f"{spec.name:22s} " + ", ".join(text), flush=True)
    return 1 if below else 0


# ---- a quiet line between two others ----------------------------------------------------------------------


def _group(section) -> tuple:
    r = solve(section, resolved(section))
    c = 0.5 * (r.c_f_per_m + r.c_f_per_m.T)
    return 0.5 * (r.l_h_per_m + r.l_h_per_m.T), c


def _peaks(ell, c, length_m: float, rise_s: float, driven_middle: bool = False) -> tuple:
    """The near and far peaks (mV) on the last line for 1 V launched on the first, both matched."""
    n = len(ell)
    z = np.sqrt(np.diag(ell) / np.diag(c))
    near, far = [f"n{k}" for k in range(n)], [f"f{k}" for k in range(n)]
    delay = length_m * math.sqrt(ell[0, 0] * c[0, 0])
    items = [VoltageSource("V", "s", "0", Step(0.0, 2.0, 1e-10, rise_s)), Resistor("RS", "s", near[0], z[0]),
             MTL("M", tuple(near), tuple(far), tuple(map(tuple, ell)), tuple(map(tuple, c)), length_m)]
    items += [Resistor(f"RF{k}", far[k], "0", z[k]) for k in range(n)
              if not (driven_middle and k == 1)]
    items += [Resistor(f"RN{k}", near[k], "0", 25.0 if driven_middle and k == 1 else z[k])
              for k in range(1, n)]
    if driven_middle:
        items.append(Capacitor("CF1", far[1], "0", 5e-12))
    r = simulate(Circuit(("s", *near, *far), tuple(items), (near[-1], far[-1])),
                 min(rise_s, delay) / 100, 1e-10 + rise_s + 10 * delay)
    return tuple(1e3 * float(np.max(np.abs(r.node_voltages_v[p]))) for p in (near[-1], far[-1]))


def hidden(args) -> int:
    print("coupling of the outer two of three lines (w 0.2 mm); Kb and Kf (ns/m) of the matrices; peaks "
          "near / far, mV per V")
    for kind, h in (("microstrip", 0.12), ("stripline", 0.2)):
        for ratio in (0.5, 1.0, 2.0, 3.0):
            three = K.section(K.Spec("hidden", kind, (0.2,) * 3, (0.2 * ratio,) * 2, h, 0.2))
            zero = replace(three, conductors=tuple(replace(c, role="reference") if c.name == "M2" else c
                                                   for c in three.conductors))
            none = replace(three, conductors=tuple(c for c in three.conductors if c.name != "M2"))
            ways = {"member": _group(three), "0 V": _group(zero), "absent": _group(none)}
            print(f"{kind}, gaps {ratio:g} w: " + "; ".join(
                f"{n} Kb {t.kb:.5f} Kf {1e9 * t.kf_s_per_m:.4f}" for n, t in
                ((n, coupling_terms(m[0], m[1], len(m[0]) - 1, 0)) for n, m in ways.items())))
            for length, rise in ((0.02, 3e-10), (0.1, 3e-10), (0.1, 1e-9)):
                got = {n: _peaks(*m, length, rise) for n, m in ways.items()}
                got["member, driven"] = _peaks(*ways["member"], length, rise, driven_middle=True)
                print(f"    {1e3 * length:g} mm, {1e9 * rise:g} ns: " + "; ".join(
                    f"{n} {a:.3f} / {b:.3f}" for n, (a, b) in got.items()), flush=True)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="what", required=True)
    p = sub.add_parser("run")
    p.add_argument("dir")
    p.add_argument("--set", choices=list(SETS), default="standard")
    p.add_argument("--from", dest="first", type=int, default=0)
    p.add_argument("--to", type=int, default=240)
    p.add_argument("--workers", type=int, default=2)
    p = sub.add_parser("report")
    p.add_argument("dir")
    p.add_argument("--set", choices=list(SETS), default="standard")
    p = sub.add_parser("fd")
    p.add_argument("dir")
    sub.add_parser("hidden")
    args = ap.parse_args(argv)
    return {"run": run, "report": report, "fd": check_fd, "hidden": hidden}[args.what](args)


if __name__ == "__main__":
    sys.exit(main())
