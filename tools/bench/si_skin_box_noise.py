"""Measure the noise of the skin estimate's box changes: how far re-meshing moves them (0.6.x Task 1.3).

    uv run python tools/bench/si_skin_box_noise.py [--json FILE]

The skin factor S's truncation is judged from its box changes d1 = |S_box×2 − S_2h| / S_2h and
d2 = |S_box×4 − S_box×2| / S_box×2 (%, :func:`coppernicus.engine.si.loss._truncation_pct`). Both are
taken on one mesh each, so re-meshing moves them. This script solves the synthetic loss-test cuts (the
ones of ``tests/test_si_loss.py``: the SI example's line cut, the microstrip, the microstrip with a
neighbour and a solder mask, the extractor's test cut, the coax) under the perturbations
``engine/si/loss.py`` describes: the whole size field scaled by 1 − 0.3 %, 1 and 1 + 0.3 %
(``MeshSettings.refined``, the extractor's knob), each on the cut and on its mirror image (x → −x): six
meshes per cut, the same physics. The noise of d1 (and of d2) is how far it moves between two of a cut's
meshes: every pair of the six (15 per cut). Printed: per mesh d1, d2, the ratio and the verdict of the
current rule; the distribution of the changes (count, median, p90, largest); per cut the verdict classes
seen on its meshes. If ``loss.SKIN_BOX_NOISE_PCT`` exists (a rule that takes the noise into account;
0.6.x keeps the 0.6.0 rule, so it does not), the "after" columns give that rule's verdicts too.
Synthetic cuts only; numbers only.

Measured at 0.6.x (the "Known limits" in docs/signal-integrity.md): with the mirror image, d1 and d2 move
by up to 0.198 % (mostly in the enlarged-box solves); with the size field alone, by up to 0.024 %. A rule
that allowed for 0.2 % would make the plain microstrip's estimate not reliable, so the fix is left to
the extractor's box solves (less noise there).
"""

from __future__ import annotations

import argparse
import inspect
import itertools
import json
import math
import sys
import time
from dataclasses import replace

import numpy as np

from coppernicus.engine.si import loss
from coppernicus.engine.si.extract import ExtractorSettings, cut_cross_section
from coppernicus.engine.si.sections import Cut, CutCopper
from coppernicus.engine.si.xsection import (
    Conductor,
    ConformalCoat,
    CrossSection,
    DielectricBand,
    DomainBox,
    MeshSettings,
    PolygonShape,
    SegmentShape,
    resolved,
)
from coppernicus.engine.si.xsection_accuracy import extract

SCALES_PCT = (-0.3, 0.0, 0.3)


def _ngon(r: float, n: int = 720):
    return tuple((r * math.cos(2 * math.pi * k / n), r * math.sin(2 * math.pi * k / n)) for k in range(n))


def _microstrip() -> CrossSection:
    plane = Conductor("reference:GND", "reference", (PolygonShape.rectangle(-3.0, 3.0, -0.035, 0.0),), "GND")
    line = Conductor("signal", "signal", (PolygonShape.rectangle(-0.15, 0.15, 0.2, 0.235),), "SIG")
    return CrossSection((plane, line), (DielectricBand(0.0, 0.2, epsilon_r=4.3, loss_tangent=0.02),),
                        DomainBox(-3.0, 3.0, -0.5, 3.0))


def _neighbour_mask() -> CrossSection:
    base = _microstrip()
    neighbour = Conductor("neighbour:N", "signal", (PolygonShape.rectangle(0.45, 0.75, 0.2, 0.235),), "N")
    coat = ConformalCoat(surface_z_mm=0.2, side="top", thickness_mm=0.02, epsilon_r=3.5)
    return CrossSection((*base.conductors, neighbour), base.dielectrics, base.box, coats=(coat,))


def _example_line() -> CrossSection:
    line = Conductor("signal", "signal", (PolygonShape.rectangle(-0.175, 0.175, 0.705, 0.74),), "SIG")
    plane = Conductor("reference:GND", "reference", (PolygonShape.rectangle(-5.0, 6.0, 0.47, 0.505),), "GND")
    bands = (DielectricBand(0.035, 0.2525, 4.5, 0.02, "dielectric 3"),
             DielectricBand(0.2525, 0.4875, 4.5, 0.02, "dielectric 2"),
             DielectricBand(0.4875, 0.705, 4.5, 0.02, "dielectric 1"))
    coats = (ConformalCoat(0.705, "top", 0.01, 4.3, 0.0, "F.Mask"),
             ConformalCoat(0.035, "bottom", 0.01, 4.3, 0.0, "B.Mask"))
    return CrossSection((line, plane), bands, DomainBox(-6.0, 6.0, -5.965, 6.74), coats)


def _test_cut() -> CrossSection:
    line = CutCopper("signal", "S", "F.Cu", -0.15, 0.15, 0.4, 0.435)
    plane = CutCopper("reference", "GND", "In1.Cu", -2.0, 2.0, 0.165, 0.2)
    bands = (DielectricBand(0.2, 0.4, 4.3, 0.02, "d1"), DielectricBand(0.0, 0.165, 4.3, 0.02, "d2"))
    return cut_cross_section(Cut(line, (plane,), bands, (-2.0, 2.0), ()), ExtractorSettings()).section


def _coax() -> CrossSection:
    inner = Conductor("signal", "signal", (PolygonShape(_ngon(0.2)),), "SIG")
    shield = Conductor("shield", "reference", (PolygonShape(_ngon(1.2), holes_mm=(_ngon(1.0),)),), "GND")
    return CrossSection((inner, shield), (DielectricBand(-2.0, 2.0, epsilon_r=4.3, loss_tangent=0.02),),
                        DomainBox(-1.5, 1.5, -1.5, 1.5))


CUTS = {"example line": _example_line, "microstrip": _microstrip, "neighbour + mask": _neighbour_mask,
        "extractor test cut": _test_cut, "coax": _coax}


def mirrored(section: CrossSection) -> CrossSection:
    """The section's mirror image x → −x (each ring reversed back to its orientation)."""
    def ring(pts):
        return tuple((-x, z) for x, z in reversed(pts))

    def shape(s):
        if isinstance(s, SegmentShape):
            return SegmentShape((-s.a_mm[0], s.a_mm[1]), (-s.b_mm[0], s.b_mm[1]))
        return PolygonShape(ring(s.exterior_mm), tuple(ring(h) for h in s.holes_mm))

    conductors = tuple(replace(c, shapes=tuple(shape(s) for s in c.shapes)) for c in section.conductors)
    b = section.box
    return replace(section, conductors=conductors, box=DomainBox(-b.x1_mm, -b.x0_mm, b.z0_mm, b.z1_mm))


def box_changes(section: CrossSection, scale_pct: float):
    """(S_2h, S_box×2, S_box×4 or None) of the section's extraction with the size field scaled."""
    base = resolved(section, MeshSettings())
    ex = extract(section, base.refined(1.0 / (1.0 + scale_pct / 100.0)), None)
    s = loss.skin_factor(section, ex)
    return s.levels_per_m[-2], s.box_per_m, s.box_2_per_m


def d1_d2(s_2h, s_box, s_box_2):
    d1 = 100.0 * abs(s_box - s_2h) / abs(s_2h)
    d2 = None if s_box_2 is None else 100.0 * abs(s_box_2 - s_box) / abs(s_box)
    return d1, d2


def verdict(s_2h, s_box, s_box_2, noise_pct):
    """'resolved', 'reliable' or 'not reliable' under the rule with ``noise_pct`` (0: the 0.6.0 rule)."""
    d1, d2 = d1_d2(s_2h, s_box, s_box_2)
    if d2 is None:
        return "no box x4"
    if d1 + d2 <= loss.TRUNCATION_RESOLVED_PCT:
        return "resolved"
    if "noise_pct" in inspect.signature(loss._truncation_pct).parameters:
        kw = {} if noise_pct is None else {"noise_pct": noise_pct}
    elif noise_pct:                     # the 0.6.0 function has no noise argument
        raise TypeError("this loss._truncation_pct has no noise_pct argument")
    else:
        kw = {}
    _, weak = loss._truncation_pct(s_2h, s_box, s_box_2, **kw)
    return "reliable" if weak is None else "not reliable"


def _stats(xs):
    a = np.asarray(xs, dtype=float)
    return {"count": int(a.size), "median": float(np.median(a)), "p90": float(np.percentile(a, 90)),
            "max": float(a.max())}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", help="write the per-mesh numbers and the statistics here")
    args = ap.parse_args(argv)
    noise_after = getattr(loss, "SKIN_BOX_NOISE_PCT", None)
    rows = []
    t0 = time.monotonic()
    for name, make in CUTS.items():
        section = make()
        for image, sec in (("cut", section), ("mirror", mirrored(section))):
            for pct in SCALES_PCT:
                s_2h, s_box, s_box_2 = box_changes(sec, pct)
                d1, d2 = d1_d2(s_2h, s_box, s_box_2)
                row = {"cut": name, "image": image, "scale_pct": pct, "s_2h": s_2h, "s_box": s_box,
                       "s_box_2": s_box_2, "d1_pct": d1, "d2_pct": d2,
                       "ratio": None if d2 is None or d1 == 0 else d2 / d1,
                       "before": verdict(s_2h, s_box, s_box_2, 0.0),
                       "after": None if noise_after is None else verdict(s_2h, s_box, s_box_2, None)}
                rows.append(row)
                d2_txt = "-" if d2 is None else f"{d2:.4f}"
                ratio_txt = "-" if row["ratio"] is None else f"{row['ratio']:.3g}"
                print(f"{name:20s} {image:6s} {pct:+.1f} %: d1 {d1:.4f} %, d2 {d2_txt} %, ratio {ratio_txt}, "
                      f"before {row['before']}, after {row['after']}", flush=True)
    dd1, dd2 = [], []
    for name in CUTS:
        mine = [r for r in rows if r["cut"] == name]
        for a, b in itertools.combinations(mine, 2):
            dd1.append(abs(a["d1_pct"] - b["d1_pct"]))
            if a["d2_pct"] is not None and b["d2_pct"] is not None:
                dd2.append(abs(a["d2_pct"] - b["d2_pct"]))
    stats = {"d1_change_pct": _stats(dd1), "d2_change_pct": _stats(dd2),
             "both_change_pct": _stats(dd1 + dd2)}
    flips = {}
    for when in ("before", "after"):
        flipping = [name for name in CUTS if len({r[when] for r in rows if r["cut"] == name}) > 1]
        flips[when] = flipping
    lost = [(r["cut"], r["image"], r["scale_pct"]) for r in rows
            if r["before"] == "reliable" and r["after"] not in (None, "reliable")]
    print(f"\n{len(rows)} meshes, {time.monotonic() - t0:.0f} s")
    for k, v in stats.items():
        print(f"{k}: count {v['count']}, median {v['median']:.4f} %, p90 {v['p90']:.4f} %, "
              f"largest {v['max']:.4f} %")
    for when, names in flips.items():
        if when == "after" and noise_after is None:
            continue
        print(f"cuts whose verdict class differs between their meshes, {when}: {len(names)} {names}")
    if noise_after is not None:
        print(f"noise used after: {noise_after} %")
        print(f"meshes reliable before and not after: {len(lost)} {lost}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"rows": rows, "stats": stats, "flips": flips, "lost": lost,
                       "noise_after_pct": noise_after}, fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
