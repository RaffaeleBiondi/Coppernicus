"""The synthetic cross-sections the stated error of the coupling terms is checked on, shared by
tests/test_si_coupling_error.py (a few of them) and tools/bench/si_coupling_error.py (all of them). Not a
test module.

A cut has 2 to 5 members side by side (microstrip, stripline, or broadside on two inner layers), with gaps
of 0.5 to 5 widths, equal or unequal widths, and in part of the cuts a solder mask, floating copper, copper
pours or a grounded track beside or between the members, and etched sides. The box is the extractor's: the
coupling window (30 x the smallest dielectric gap on each side of the first member, doubled until every
member is well inside it) across, the copper plus half of it up and down."""

from __future__ import annotations

import random
from dataclasses import dataclass, replace
from typing import Dict, List, Mapping, NamedTuple, Optional, Tuple

import numpy as np
from scipy.constants import epsilon_0, mu_0

from coppernicus.engine.si.coupling_error import (
    CutFeatures,
    MatrixErrors,
    coupling_terms,
    cut_features,
    kf_matrix,
)
from coppernicus.engine.si.stackup import DEFAULT_WINDOW_H_FACTOR
from coppernicus.engine.si.xsection import (
    Conductor,
    ConformalCoat,
    CrossSection,
    DielectricBand,
    DomainBox,
    PolygonShape,
    resolved,
    solve,
)
from coppernicus.engine.si.xsection_accuracy import enlarged, richardson

KINDS = ("microstrip", "stripline", "broadside")
PLANE_T_MM = 0.035


@dataclass(frozen=True)
class Spec:
    """One cut (mm). ``gaps_mm``: copper to copper between successive members of a layer. ``below_mm``,
    ``above_mm``: the dielectric to the planes (``above_mm`` unused by a microstrip); ``between_mm``: the
    dielectric between a broadside cut's two layers, ``shift_mm`` the upper layer's shift across. ``pour``:
    "", "left", "right", "both" (0 V copper from ``beside_mm`` off the outer members to the window), or
    "guard" (a 0 V track in the middle of the first gap). ``plane``: "full", "slot" (the lower plane open for
    ``slot_mm`` under the first gap), "edge" (it ends ``slot_mm`` past the last member) or "none" (no plane:
    0 V only in the pours). ``floating``: "", "beside" (an island
    ``beside_mm`` off the last member) or "between" (in the middle of the last gap). ``etch``: the narrow
    side is this x thickness less wide."""
    name: str
    kind: str
    widths_mm: Tuple[float, ...]
    gaps_mm: Tuple[float, ...]
    below_mm: float
    above_mm: float = 0.0
    between_mm: float = 0.0
    shift_mm: float = 0.0
    thickness_mm: float = 0.035
    er_below: float = 4.3
    er_above: float = 4.3
    mask_mm: float = 0.0
    pour: str = ""
    floating: str = ""
    beside_mm: float = 0.2
    etch: float = 0.0
    plane: str = "full"
    slot_mm: float = 0.0
    window_mm: Optional[float] = None


def member_names(spec: Spec) -> Tuple[str, ...]:
    return tuple(f"M{k + 1}" for k in range(len(spec.widths_mm)))


def section(spec: Spec) -> CrossSection:
    """``spec`` as the cross-section the extractor would build of it, the members its signal conductors."""
    t, h1 = spec.thickness_mm, spec.below_mm
    z_low = h1
    z_high = h1 + t + spec.between_mm
    broadside = spec.kind == "broadside"
    rects = []                                             # per member (x0, x1, z0)
    if broadside:
        x = {0: 0.0, 1: spec.shift_mm}
        for k, w in enumerate(spec.widths_mm):
            layer = k % 2
            rects.append((x[layer], x[layer] + w, z_high if layer else z_low))
            x[layer] += w + spec.gaps_mm[k // 2]
    else:
        x = 0.0
        for k, w in enumerate(spec.widths_mm):
            rects.append((x, x + w, z_low))
            x += w + (spec.gaps_mm[k] if k < len(spec.gaps_mm) else 0.0)
    lo, hi = min(r[0] for r in rects), max(r[1] for r in rects)
    heights = [h1] + ([spec.above_mm] if spec.kind != "microstrip" else []) + \
        ([spec.between_mm] if broadside else [])
    centre = 0.5 * (rects[0][0] + rects[0][1])
    window = spec.window_mm
    if window is None:
        window = DEFAULT_WINDOW_H_FACTOR * min(heights)
        while max(centre - lo, hi - centre) + spec.beside_mm + 1.0 > 0.7 * window:
            window *= 2.0
    x0, x1 = centre - window, centre + window

    def track(a: float, b: float, z: float) -> PolygonShape:
        inset = min(0.5 * spec.etch * t, 0.25 * (b - a))
        return PolygonShape.trapezoid(a, b, z, z + t, inset_left_mm=inset, inset_right_mm=inset)

    conductors = [Conductor(n, "signal", (track(a, b, z),), n) for n, (a, b, z)
                  in zip(member_names(spec), rects)]
    ground = [PolygonShape.rectangle(a, b, -PLANE_T_MM, 0.0) for a, b in _plane(spec, rects, x0, x1)]
    top_of_copper = (z_high if broadside else z_low) + t
    if spec.kind == "microstrip":
        bands = [DielectricBand(0.0, h1, spec.er_below, 0.02, "below")]
        z_top = top_of_copper
    else:
        z_top = top_of_copper + spec.above_mm
        ground.append(PolygonShape.rectangle(x0, x1, z_top, z_top + PLANE_T_MM))
        middle = z_high if broadside else z_low
        bands = [DielectricBand(0.0, h1, spec.er_below, 0.02, "below")]
        if broadside:
            bands.append(DielectricBand(h1, middle, spec.er_above, 0.02, "between"))
            bands.append(DielectricBand(middle, z_top, spec.er_below, 0.02, "above"))
        else:
            bands.append(DielectricBand(h1, z_top, spec.er_above, 0.02, "above"))
        z_top += PLANE_T_MM
    if spec.pour in ("left", "both"):
        ground.append(PolygonShape.rectangle(x0, lo - spec.beside_mm, z_low, z_low + t))
    if spec.pour in ("right", "both"):
        ground.append(PolygonShape.rectangle(hi + spec.beside_mm, x1, z_low, z_low + t))
    row = [r for r in rects if r[2] == z_low]
    if spec.pour == "guard" and len(row) > 1:
        a, b = row[0][1], row[1][0]
        ground.append(PolygonShape.rectangle(a + (b - a) / 3, b - (b - a) / 3, z_low, z_low + t))
    conductors.append(Conductor("reference:GND", "reference", tuple(ground), "GND"))
    if spec.floating == "beside":
        at = max(r[1] for r in row) + spec.beside_mm
        conductors.append(Conductor("floating:1", "floating",
                                    (PolygonShape.rectangle(at, at + 0.5, z_low, z_low + t),)))
    elif spec.floating == "between" and len(row) > 1:
        a, b = row[-2][1], row[-1][0]
        conductors.append(Conductor("floating:1", "floating", (PolygonShape.rectangle(
            a + (b - a) / 3, b - (b - a) / 3, z_low, z_low + t),)))
    coats = ()
    if spec.kind == "microstrip" and spec.mask_mm > 0:
        coats = (ConformalCoat(h1, "top", spec.mask_mm, 3.5, 0.0, "F.Mask"),)
    box = DomainBox(x0, x1, -PLANE_T_MM - window, z_top + window)
    return CrossSection(tuple(conductors), tuple(bands), box, coats)


def _plane(spec: Spec, rects, x0: float, x1: float) -> List[Tuple[float, float]]:
    """The lower plane's spans across."""
    if spec.plane == "full":
        return [(x0, x1)]
    if spec.plane == "none":
        return []
    if spec.plane == "edge":
        return [(x0, max(r[1] for r in rects) + spec.slot_mm)]
    row = [r for r in rects if r[2] == rects[0][2]]
    middle = 0.5 * (row[0][1] + row[1][0]) if len(row) > 1 else 0.5 * (row[0][0] + row[0][1])
    return [(x0, middle - 0.5 * spec.slot_mm), (middle + 0.5 * spec.slot_mm, x1)]


def specs(count: int = 240, seed: int = 7) -> List[Spec]:
    """``count`` cuts, the same for the same arguments; the first n of a longer list are the n of a shorter
    one."""
    out = []
    for i in range(count):
        r = random.Random(f"{seed}/{i}")
        kind = KINDS[i % 3]
        members = 2 + (i // 3) % 4
        w = round(r.uniform(0.09, 0.4), 3)
        equal = r.random() < 0.5
        widths = tuple(w if equal else round(min(max(w * r.uniform(0.5, 2.0), 0.09), 0.6), 3)
                       for _ in range(members))
        gap = 0.5 * 10.0 ** r.uniform(0.0, 1.0)                # 0.5 to 5 widths
        gaps = tuple(round(w * (gap if equal else min(max(gap * r.uniform(0.7, 1.4), 0.5), 5.0)), 3)
                     for _ in range(members - 1))
        outer = kind == "microstrip"
        below = round(r.choice((0.07, 0.1, 0.12, 0.2, 0.2, 0.36) + ((0.8, 1.5) if outer else ())), 3)
        above = 0.0 if outer else round(r.choice((0.1, 0.2, 0.36, 0.5, 1.0)), 3)
        er = round(r.uniform(3.2, 4.6), 2)
        extra = r.choice(("", "", "pour", "guard", "floating", "between"))
        out.append(Spec(
            name=f"{kind[:5]}{i:03d}", kind=kind, widths_mm=widths, gaps_mm=gaps, below_mm=below,
            above_mm=above, between_mm=round(r.choice((0.1, 0.2, 0.36)), 3) if kind == "broadside" else 0.0,
            shift_mm=round(w * r.uniform(0.0, 3.0), 3) if kind == "broadside" else 0.0,
            thickness_mm=r.choice((0.018, 0.035)) if outer else r.choice((0.015, 0.018, 0.035)),
            er_below=er, er_above=er if outer or r.random() < 0.4 else round(r.uniform(3.2, 4.6), 2),
            mask_mm=r.choice((0.0, 0.01, 0.02, 0.03)) if outer else 0.0,
            pour=r.choice(("left", "right", "both")) if extra == "pour" else "guard" if extra == "guard"
            else "",
            floating={"floating": "beside", "between": "between"}.get(extra, ""),
            beside_mm=round(w * r.uniform(0.5, 3.0), 3), etch=r.choice((0.0, 0.0, 0.7))))
    return out


def broken_plane_specs(count: int = 72, seed: int = 7) -> List[Spec]:
    """Cuts of :func:`specs` whose lower plane has a slot, ends beside the members, or is missing (then with
    pours on both sides of a microstrip): the return current is not under the lines."""
    out = []
    for i, s in enumerate(specs(count, seed + 1)):
        r = random.Random(f"{seed}/broken/{i}")
        plane = ("slot", "edge", "none")[(i // 3) % 3]
        slot = round(max(s.widths_mm) * r.uniform(0.5, 6.0), 3)
        pour = "both" if plane == "none" and s.kind == "microstrip" else s.pour
        out.append(replace(s, name=f"{plane}-{s.name}", plane=plane, slot_mm=slot, pour=pour))
    return out


def core_prepreg_specs(count: int = 60, seed: int = 7) -> List[Spec]:
    """Dense inner layers: striplines of 2 to 5 lines at a small pitch between a core and a prepreg of near
    but different Er."""
    out = []
    for i in range(count):
        r = random.Random(f"{seed}/core/{i}")
        n = 2 + i % 4
        w = round(r.uniform(0.09, 0.2), 3)
        same = r.random() < 0.7
        out.append(Spec(
            name=f"core{i:03d}", kind="stripline",
            widths_mm=tuple(w if same else round(w * r.uniform(0.8, 1.6), 3) for _ in range(n)),
            gaps_mm=(round(w * r.uniform(0.7, 3.0), 3),) * (n - 1),
            below_mm=r.choice((0.1, 0.13, 0.2, 0.3)), above_mm=r.choice((0.1, 0.2, 0.36, 0.5)),
            thickness_mm=r.choice((0.015, 0.03)), er_below=round(r.uniform(4.2, 4.7), 2),
            er_above=round(r.uniform(3.6, 4.3), 2), etch=r.choice((0.0, 0.7)),
            pour=r.choice(("", "", "left", "both")), beside_mm=round(w * r.uniform(1.0, 3.0), 3)))
    return out


def fresh_specs(count: int = 48) -> List[Spec]:
    """:func:`specs` of another seed."""
    return [replace(s, name=f"fresh-{s.name}") for s in specs(count, 11)]


def held_out_specs(count: int = 108) -> List[Spec]:
    """Cuts to check the Kf error's constants, frozen before these were solved: never to be tuned on. Of a new
    seed of :func:`specs`, in turn: a broadside cut of two Er with a guard track, one without, a stripline of
    two Er, and a cut of any kind."""
    def guard(s: Spec) -> bool:
        return s.pour == "guard" and len(s.widths_mm) > 2          # a broadside row of one has no gap for it

    pool = specs(40 * max(count, 108), 23)
    mixed = [s for s in pool if s.er_below != s.er_above]
    broad = [s for s in mixed if s.kind == "broadside"]
    kinds = ([s for s in broad if guard(s)], [s for s in broad if not guard(s)],
             [s for s in mixed if s.kind == "stripline"], pool)
    out, used = [], set()
    for i in range(count):
        s = next(s for s in kinds[i % 4] if s.name not in used)
        used.add(s.name)
        out.append(replace(s, name=f"held-{s.name}"))
    return out


# ---- solves, truth and comparison ------------------------------------------------------------------------

#: The mesh levels by name: the refinement of the finest mesh of the full extraction ("h").
LEVELS = {"8h": 0.125, "4h": 0.25, "2h": 0.5, "h": 1.0, "h/2": 2.0}


def _solved(cut: CrossSection, mesh) -> dict:
    r = solve(cut, mesh)
    return {"c": r.c_f_per_m.tolist(), "c0": r.c0_f_per_m.tolist(), "nodes": r.mesh.nodes,
            "c_box": r.c_to_reference_f_per_m[:, -1].tolist(),
            "c0_box": r.c0_to_reference_f_per_m[:, -1].tolist()}


def solved_levels(cut: CrossSection, levels: Mapping[str, float], boxes: int = 0) -> Dict[str, dict]:
    """The matrices of ``cut`` on each level, and at "h" in the box doubled 1 to ``boxes`` times ("box2",
    "box4"): plain lists, for a file."""
    mesh = resolved(cut)
    out = {name: _solved(cut, mesh.refined(f)) for name, f in levels.items()}
    for k in range(1, boxes + 1):
        cut = enlarged(cut)
        out[f"box{2 ** k}"] = _solved(cut, mesh)
    return out


def inductance(c0: np.ndarray) -> np.ndarray:
    return mu_0 * epsilon_0 * np.linalg.inv(c0)


def by_level(solves: Mapping[str, dict]) -> Tuple[Dict[str, np.ndarray], Dict[str, np.ndarray]]:
    """(C, C0) by level, as the extraction would give them (without the finer level and the boxes)."""
    names = [n for n in ("h", "2h", "4h", "8h") if n in solves]
    return {n: np.array(solves[n]["c"]) for n in names}, {n: np.array(solves[n]["c0"]) for n in names}


def features(spec: Spec, solves: Mapping[str, dict], level: str) -> CutFeatures:
    at = solves[{"full": "h", "quick": "2h", "super_quick": "4h"}[level]]
    return cut_features(section(spec), at["c_box"], at["c0_box"])


class Truth(NamedTuple):
    l: np.ndarray                                                                   # noqa: E741
    c: np.ndarray


def truth(solves: Mapping[str, dict]) -> Truth:
    """L and C one mesh level finer than the full extraction's, extrapolated; with the boxes solved, plus
    their change to an unbounded box: the two doublings' and a dipole's tail (a third of the last)."""
    def at(name: str, key: str) -> np.ndarray:
        m = np.array(solves[name][key])
        return 0.5 * (m + m.T)
    c, c0 = (richardson([at(n, key) for n in ("2h", "h", "h/2")])[0] for key in ("c", "c0"))
    if "box4" in solves:
        c, c0 = (m + at("box2", key) - at("h", key) + 4.0 / 3.0 * (at("box4", key) - at("box2", key))
                 for m, key in ((c, "c"), (c0, "c0")))
    return Truth(inductance(c0), c)


def compared(stated: MatrixErrors, true: Truth) -> List[Tuple[str, float, float]]:
    """(term, stated error, true error) of every term of L and C, and of Kb and Kf for every ordered pair of
    members."""
    out = []
    n = len(true.l)
    for what, value, error, ref in (("L", stated.l_h_per_m, stated.l_error_h_per_m, true.l),
                                    ("C", stated.c_f_per_m, stated.c_error_f_per_m, true.c)):
        for i in range(n):
            for j in range(i, n):
                out.append((f"{what} {'self' if i == j else 'mutual'} {i}{j}", float(error[i, j]),
                            float(abs(value[i, j] - ref[i, j]))))
    zero = np.zeros((n, n))
    kf_off = np.abs(kf_matrix(stated.l_h_per_m, stated.c_f_per_m) - kf_matrix(true.l, true.c))
    for i in range(n):
        for j in range(n):
            if i != j:
                got = coupling_terms(stated.l_h_per_m, stated.c_f_per_m, i, j, stated.l_error_h_per_m,
                                     stated.c_error_f_per_m)
                ref = coupling_terms(true.l, true.c, i, j, zero, zero)
                out.append((f"Kb {i}{j}", got.kb_error, abs(got.kb - ref.kb)))
                out.append((f"Kf {i}{j}", float(stated.kf_error_s_per_m[i, j]), float(kf_off[i, j])))
    return out
