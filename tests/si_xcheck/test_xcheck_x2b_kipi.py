"""X2b (SI Task 6.7): our cross-section extractor against KiPI's own cross-section solve (spec A6; plan Task
6.7, X2b).

KiPI 1.0.1 (already a dependency, GPL-3.0) has a 2D quasi-static cut solver for its noise analysis,
``kipi.noise.extract.xsection.solve(rects, bands, box, fine_mm)``: P1 triangles from Shewchuk's Triangle,
graded from ``fine_mm`` at the victim and aggressor copper, a grounded box, the victim at 1 V and every
other group at 0 V, the charge from the stiffness residual; it returns C' (victim to everything: the Maxwell
C11), Cm' per aggressor group (-C12) and C0' (vacuum), hence Z0 and eps_eff. Ours (``engine/si/xsection``
+ ``xsection_accuracy.extract``) is a separate implementation (rust mesher, its own size field, Richardson
over three mesh levels). Only KiPI's PUBLIC names are used (``solve``, ``Rect``, ``Band``, the group
names); its ``triangle`` import must be the real package (skipped where Triangle is absent, the stand-in is
active, or a meshing backend's shim holds ``sys.modules["triangle"]``).

The same physical problem on both sides: the same rectangles (mm), the same dielectric bands, the same
closed 0 V box (a physical boundary in both, so our truncation estimate does not apply: only our
discretisation estimate e_ours, ``Extraction.discretisation_error_pct``). KiPI states no error estimate of
its own; its discretisation error e_K is measured here by its own h vs h/2: ``fine_mm`` = its default f and
f/2 (``solve``'s public argument; its far size, box width / 40, is not an argument of ``solve`` and stays:
e_K covers the near field only, stated), ours compared with K(f/2).

Acceptance, fixed before the first run (plan X2b: within the sum of both numerical error estimates and no
looser than KiPI's own test tolerance against closed forms):

* Z0: |ours - K| / K <= min(3 %, e_ours + e_K)            (3 %: KiPI's microstrip/stripline Z0 tests);
* eps_eff: <= min(1 %, 2 e_ours + e_K)                     (1 %: KiPI's eps_eff test; C/C0 errs by up to
  dC + dC0 = 2 e_ours);
* C11, C0_11 and the pair's C12: <= min(3 %, 2 e_ours + e_K) (3 %: KiPI's two-wire C and Cm test);
* our estimate not reliable (an order not measured): the row is "deviation recorded" (no bound to judge by).
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from typing import Optional

import numpy as np
import pytest
from xcheck_rows import DEVIATION, record, status

#: Ceilings of the acceptance (KiPI's own test tolerances against closed forms); fixed before the first run.
KIPI_Z0_TOL = 0.03
KIPI_EPS_TOL = 0.01
KIPI_C_TOL = 0.03

MM = 1e-3


def real_triangle() -> Optional[str]:
    """None when ``import triangle`` gives the real package, else why not (the skip reason)."""
    try:
        import triangle
    except ImportError:
        return "the triangle package is not installed (KiPI's cross-section needs it)"
    from coppernicus.triangle_standin import is_standin
    mod = sys.modules.get("triangle", triangle)
    if is_standin(mod):
        return "the Triangle stand-in is active (no real Triangle)"
    path = str(getattr(mod, "__file__", "") or "").replace("\\", "/")
    if not path.endswith("triangle/__init__.py"):
        return f"sys.modules['triangle'] is not the real package ({mod!r}): a meshing backend's shim"
    return None


pytestmark = pytest.mark.skipif(real_triangle() is not None, reason=str(real_triangle()))


@dataclass(frozen=True)
class Case:
    """Rectangles (x0, x1, z0, z1, role) with role "victim", "aggressor" or "ground"; bands (z0, z1, er);
    the box (x0, x1, z0, z1)."""
    name: str
    rects: tuple
    bands: tuple
    box: tuple


T = 0.035
CASES = [
    Case("microstrip w0.3 h0.2 t0.035 er4.5",
         ((-8.0, 8.0, -T, 0.0, "ground"), (-0.15, 0.15, 0.2, 0.2 + T, "victim")),
         ((0.0, 0.2, 4.5),), (-8.0, 8.0, -0.5, 8.0)),
    Case("stripline w0.2 b0.4 t0.035 er4.2",
         ((-6.0, 6.0, -T, 0.0, "ground"), (-6.0, 6.0, 0.4, 0.4 + T, "ground"),
          (-0.1, 0.1, 0.2 - T / 2, 0.2 + T / 2, "victim")),
         ((0.0, 0.4, 4.2),), (-6.0, 6.0, -0.5, 0.9)),
    Case("coupled microstrip w0.2 s0.2 h0.2 t0.035 er4.5",
         ((-8.0, 8.0, -T, 0.0, "ground"), (-0.3, -0.1, 0.2, 0.2 + T, "victim"),
          (0.1, 0.3, 0.2, 0.2 + T, "aggressor")),
         ((0.0, 0.2, 4.5),), (-8.0, 8.0, -0.5, 8.0)),
]


def kipi_solve(case: Case, fine_mm: Optional[float]):
    from kipi.noise.extract import xsection as kx
    group = {"victim": kx.VICTIM, "aggressor": kx.AGGRESSOR, "ground": kx.GROUND}
    rects = [kx.Rect(x0, x1, z0, z1, group[g]) for x0, x1, z0, z1, g in case.rects]
    bands = [kx.Band(z0, z1, er) for z0, z1, er in case.bands]
    r = kx.solve(rects, bands, case.box, fine_mm=fine_mm)
    out = {"C11": r.c_f_per_mm / MM, "C0_11": r.c0_f_per_mm / MM, "triangles": r.triangles}
    if any(g == "aggressor" for *_, g in case.rects):
        out["C12"] = -r.cm[kx.AGGRESSOR] / MM
    else:
        out["Z0"] = r.z0_ohm
        out["eps_eff"] = r.er_eff
    return out


def kipi_default_fine(case: Case) -> float:
    """KiPI ``solve``'s default ``fine_mm``: clip(narrowest victim width / 30, 0.001, 0.02) (its code)."""
    w = min(x1 - x0 for x0, x1, _, _, g in case.rects if g == "victim")
    return float(np.clip(w / 30, 0.001, 0.02))


def ours_extract(case: Case):
    from coppernicus.engine.si import xsection as X
    from coppernicus.engine.si import xsection_accuracy as XA
    conductors = []
    refs = [X.PolygonShape.rectangle(x0, x1, z0, z1) for x0, x1, z0, z1, g in case.rects if g == "ground"]
    for role in ("victim", "aggressor"):
        for x0, x1, z0, z1, g in case.rects:
            if g == role:
                shape = X.PolygonShape.rectangle(x0, x1, z0, z1)
                conductors.append(X.Conductor(role, X.ROLE_SIGNAL, (shape,)))
    conductors.append(X.Conductor("ground", X.ROLE_REFERENCE, tuple(refs)))
    bands = tuple(X.DielectricBand(z0, z1, er) for z0, z1, er in case.bands)
    section = X.CrossSection(tuple(conductors), bands, X.DomainBox(*case.box))
    e = XA.extract(section)
    out = {"C11": float(e.c_f_per_m[0, 0]), "C0_11": float(e.c0_f_per_m[0, 0])}
    if len(e.names) == 2:
        out["C12"] = float(e.c_f_per_m[0, 1])
    else:
        out["Z0"] = float(e.z0_ohm)
        out["eps_eff"] = float(e.eps_eff)
    reliable = bool(e.c_extrapolation.reliable and e.c0_extrapolation.reliable)
    return out, float(e.discretisation_error_pct) / 100.0, reliable


def acceptance(quantity: str, e_ours: float, e_k: float) -> float:
    """The pre-fixed acceptance of one quantity (module docstring), a fraction."""
    if quantity == "Z0":
        return min(KIPI_Z0_TOL, e_ours + e_k)
    if quantity == "eps_eff":
        return min(KIPI_EPS_TOL, 2 * e_ours + e_k)
    return min(KIPI_C_TOL, 2 * e_ours + e_k)


@pytest.mark.parametrize("case", CASES, ids=[c.name.split()[0] + "-" + c.name.split()[1] for c in CASES])
def test_xcheck_x2b_extraction_vs_kipi_xsection(case):
    """X2b: every quantity of the cut within its pre-fixed acceptance (module docstring)."""
    import kipi
    f = kipi_default_fine(case)
    k_f, k_f2 = kipi_solve(case, f), kipi_solve(case, f / 2)
    ours, e_ours, reliable = ours_extract(case)
    rows, ok_all = [], True
    for q in ("Z0", "eps_eff", "C11", "C0_11", "C12"):
        if q not in ours:
            continue
        e_k = abs(k_f[q] - k_f2[q]) / abs(k_f2[q])
        dev = abs(ours[q] - k_f2[q]) / abs(k_f2[q])
        acc = acceptance(q, e_ours, e_k)
        ok = dev <= acc
        ok_all &= ok or not reliable
        rows.append((q, ours[q], k_f2[q], dev, e_k, acc, ok))
        version = getattr(kipi, "__version__", "1.0.1")
        record({"id": f"X2b {case.name} {q}",
                "reference": f"KiPI {version} kipi.noise.extract.xsection.solve, same rectangles, bands and "
                             f"closed box, fine_mm {f / 2:g} (h/2 of its default {f:g})",
                "result": f"ours {ours[q]:.6g} vs KiPI {k_f2[q]:.6g}: {100 * dev:.3f} %",
                "acceptance": f"<= {100 * acc:.3f} % = min(KiPI test tolerance, our discretisation estimate "
                              f"{100 * e_ours:.3f} % (x2 for C, eps_eff) + KiPI h vs h/2 {100 * e_k:.3f} %); "
                              "fixed before the run",
                "status": status(ok) if reliable else DEVIATION, "tool": "KiPI", "version": version,
                "measured": {"ours": ours[q], "kipi_h": k_f[q], "kipi_h2": k_f2[q], "deviation": dev,
                             "e_ours": e_ours, "e_kipi": e_k, "acceptance": acc, "reliable": reliable,
                             "kipi_triangles": [k_f["triangles"], k_f2["triangles"]]}})
    print(f"\nX2b {case.name}: e_ours {100 * e_ours:.3f} % (reliable {reliable}), KiPI triangles "
          f"{k_f['triangles']} / {k_f2['triangles']}")
    for q, o, k, dev, e_k, acc, ok in rows:
        print(f"  {q:8s} ours {o:.6g}  KiPI(h/2) {k:.6g}  dev {100 * dev:.3f} %  e_K {100 * e_k:.3f} %  "
              f"acc {100 * acc:.3f} %  {'ok' if ok else 'OUT'}")
    assert reliable, "our discretisation estimate is not reliable on this cut (row: deviation recorded)"
    assert ok_all
    assert all(math.isfinite(r[1]) for r in rows)
