"""Error control of the quasi-TEM cross-section extraction (spec A3, A9): Richardson extrapolation over
mesh levels with the measured order, a domain-truncation check by enlarging the box, "no reference"
detection, and the line impedances of the extrapolated matrices.

Physics. The P1 FEM capacitance is the field energy of the discrete solution, an upper bound that
converges from above as the mesh is refined (Dirichlet's principle). Near a conductor wedge of exterior
angle β the potential behaves as r^α, α = π/β (the wedge solution r^(π/β)·sin(πθ/β)): α = 1/2 at the
knife edge of a zero-thickness strip (β = 2π), 2/3 at a rectangular trace's corner (β = 3π/2), with
shifts where dielectric interfaces meet the copper; on a mesh of size h there the energy error goes
as h^(2α). For the cuts of a PCB the asymptotic order of C therefore lies between 1 (knife edge) and 2
(smooth field): the "P1 range" [1, 2] below (G. Strang, G. J. Fix, An Analysis of the Finite Element
Method, 1973, ch. 8 "Singularities"; J. Van Bladel, Singular Electromagnetic Fields and Sources, 1991,
ch. 4; cited, not re-read for this module). The domain box is an artificial 0 V boundary: a line with
a real reference has, far away, the field of a 2-D dipole (its charge returns on the reference), whose
energy beyond a distance R falls as R^-2, so the truncation error falls as the box clearance^-2; a line
whose only 0 V conductor near it is the box has the field of a 2-D monopole instead, whose C keeps
falling as 1/ln(R) and never converges (the "no reference" case of spec A9).

Method.
- Mesh levels: the given settings (resolved; the finest level) and coarser ones with the whole size
  field (h_near, grading, h_far) ×2 and ×4 (:meth:`MeshSettings.refined`): spec A3's "h and h/2" are
  the levels 2h and h, the third level 4h makes the order measurable.
- Richardson extrapolation (L. F. Richardson, Phil. Trans. R. Soc. A 210 (1911) 307-357): with values
  v(4h), v(2h), v(h), the observed order p = log2((v(2h) − v(4h)) / (v(h) − v(2h))) (P. J. Roache,
  Annu. Rev. Fluid Mech. 29 (1997) 123-160, the "observed order"), measured on the trace of the matrix
  (the sum of the self-capacitances: each an energy, monotone), clipped to the P1 range; then, element
  by element, v = v(h) + (v(h) − v(2h)) / (2^p − 1). C and C0 each get their own order; C_tand takes C's
  (it is the same field energy, weighted by tanδ: a homogeneous C_tand = tanδ·C stays exact). Levels
  not monotone and convergent, or two levels only: the declared order on the two finest, and the
  result says which. L = μ0ε0·C0⁻¹ of the extrapolated C0.
- What the estimate bounds: the impedance Z0 = √(L/C) = 1/(c0·√(C·C0)) and the delay √(L·C) =
  √(C/C0)/c0 of every mode. A mode's C and C0 are vᵀCv and vᵀC0v (v its excitation vector), so if
  every vᵀCv is known within δC and every vᵀC0v within δC0 (relative), Z0 and the delay are known
  within ½(δC + δC0) to first order. δ of a matrix change ΔC is the largest |vᵀΔCv| / vᵀCv over every
  v: the largest |generalized eigenvalue| of ΔC against C, which covers every mode of a coupled group
  (even and odd alike). C and L on their own can err by up to δC and δC0, reported separately.
- Discretisation error: ½(δC + δC0) of the Richardson corrections, finest mesh → extrapolated. It is
  the finest mesh's estimated error: in the asymptotic range an upper estimate of the extrapolated
  values' error (conservative).
- Domain check: the box clearance to the signal copper doubled on every side; reference copper and
  dielectric bands reaching the box wall are continued straight to the new wall (the cut already
  assumes they continue beyond the box: the 0 V wall stands in for them), bands outside the box are
  dropped; solved on the 2h level's resolved settings, the base box at 2h being one of the levels
  (h_far fixed, so only the domain changes). Not the coarsest level: there the two meshes' different
  node layouts near the copper changed C by up to ~0.1 % (a T = 0 microstrip, 12 mm clearance: +0.09 %
  against −0.005 % at h), at 2h by ~0.02 %. The box delta is ½(δC + δC0) of the change; the truncation
  error is estimated as box delta / (1 − 2^-2) (dipole decay: E(R) − E(2R) = ¾·E(R)).
- Estimate: error_estimate_pct = discretisation + truncation; above the target (option, default
  0.5 %, spec A3) the result carries a warning.
- "No reference" (spec A9): a signal conductor whose self-capacitance C_ii changes by more than the
  target when the box is enlarged (the brief's criterion) AND whose largest return-charge share is on
  the box (``c_to_reference_f_per_m``: the box takes more of its charge than any real reference). The
  second condition tells a missing reference from a box that is merely too close to a real one: the
  latter keeps its Z0 and gets the truncation warning. A no-reference conductor gets no Z0.
- Impedances: one signal conductor: Z0 = √(L/C), εeff = C/C0. Two, symmetric within the target: the
  even and odd modes of the symmetrised pair (Z = √(L_mode/C_mode), Zdiff = 2·Z_odd, Zcommon =
  Z_even/2). More conductors or an asymmetric pair: the matrices only.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import shapely
from scipy.constants import epsilon_0, mu_0
from scipy.linalg import LinAlgError, eigh

from coppernicus.engine.si.xsection import (
    ROLE_SIGNAL,
    TOUCH_MM,
    Conductor,
    CrossSection,
    CrossSectionResult,
    DielectricBand,
    DomainBox,
    MeshSettings,
    PolygonShape,
    SegmentShape,
    solve,
)

#: The numerical error target (%): an order below the usual ±10 % controlled-impedance fab tolerance
#: (spec A3, A9; the ``extraction_error_pct`` option of spec A4).
DEFAULT_TARGET_ERROR_PCT = 0.5
#: Size-field ratio between successive mesh levels.
LEVEL_RATIO = 2.0
#: The range of the asymptotic order of the P1 capacitance error in a PCB cut (knife edge 1, smooth 2).
P1_ORDER_RANGE = (1.0, 2.0)
#: The order used when it is not measured: the knife edge's, the lowest of the P1 range (the largest
#: correction, so the largest error estimate).
DEFAULT_DECLARED_ORDER = 1.0
#: The domain check's clearance factor (spec A3: "box ×2").
BOX_FACTOR = 2.0
#: The decay exponent of the truncation error with the box clearance (a 2-D dipole far field).
TRUNCATION_DECAY = 2.0
#: Copper within this distance (mm) of the box wall counts as reaching it (the solver's touch distance).
WALL_MM = TOUCH_MM

ORDER_MEASURED = "measured"
ORDER_DECLARED = "declared"


@dataclass(frozen=True)
class ErrorControl:
    """Options of the error control. ``target_error_pct``: above it the result carries a warning (and a
    box ×2 change of C_ii above it is the "no reference" criterion); ``levels``: 3 (4h, 2h, h: the order
    is measured) or 2 (2h, h: ``declared_order`` is used); ``declared_order``: the order for two levels
    or for levels with no measurable order."""
    target_error_pct: float = DEFAULT_TARGET_ERROR_PCT
    levels: int = 3
    declared_order: float = DEFAULT_DECLARED_ORDER

    def __post_init__(self):
        if not (math.isfinite(self.target_error_pct) and self.target_error_pct > 0):
            raise ValueError(f"target_error_pct must be > 0, not {self.target_error_pct!r}")
        if self.levels not in (2, 3):
            raise ValueError(f"levels must be 2 or 3, not {self.levels!r}")
        if not (math.isfinite(self.declared_order) and self.declared_order > 0):
            raise ValueError(f"declared_order must be > 0, not {self.declared_order!r}")


@dataclass(frozen=True)
class Extrapolation:
    """How one matrix was extrapolated. ``order``: the order used; ``order_source``: "measured" (three
    monotone levels; clipped to the P1 range) or "declared"; ``measured_order``: the raw observed order
    (None: two levels, or levels with no measurable order); ``correction_pct``: the Richardson
    correction finest → extrapolated, the largest over every excitation (%); ``warnings``."""
    order: float
    order_source: str
    measured_order: Optional[float]
    correction_pct: float
    warnings: Tuple[str, ...] = ()


@dataclass(frozen=True)
class DomainCheck:
    """The box ×2 check. ``box``: the enlarged box solved; ``settings``: its mesh (the 2h level's);
    ``delta_c_pct`` / ``delta_c0_pct``: the change of C / C0, the largest over every excitation (%);
    ``delta_c_self_pct``: per signal conductor |ΔC_ii| / C_ii (%); ``box_charge_share``: per signal
    conductor, the box's share of its charge returning on the references (fraction, finest level);
    ``truncation_error_pct``: the estimated truncation error of the reported values (%)."""
    box: DomainBox
    settings: MeshSettings
    delta_c_pct: float
    delta_c0_pct: float
    delta_c_self_pct: Tuple[float, ...]
    box_charge_share: Tuple[float, ...]
    truncation_error_pct: float


@dataclass(frozen=True)
class PairModes:
    """Even and odd modes of a symmetric coupled pair (per line, ohm; Zdiff = 2·Z_odd, Zcommon =
    Z_even/2); ``asymmetry_rel``: how far the matrices were from symmetric before symmetrising."""
    z_even_ohm: float
    z_odd_ohm: float
    z_diff_ohm: float
    z_common_ohm: float
    eps_eff_even: float
    eps_eff_odd: float
    asymmetry_rel: float


@dataclass(frozen=True, eq=False)
class Extraction:
    """A cross-section extracted with error control. Matrices (SI per metre, signal conductors in
    ``names`` order) are the extrapolated ones; ``l_h_per_m`` = μ0ε0·C0⁻¹ of them. ``z0_ohm`` /
    ``eps_eff``: one signal conductor only; ``pair``: two, symmetric within the target; both None for a
    "no reference" conductor (``no_reference`` names them: their matrices depend on the artificial box
    and are no line model). ``error_estimate_pct`` = ``discretisation_error_pct`` +
    ``truncation_error_pct``: the estimated relative error of the impedance and the delay of every
    mode (C and L alone: see ``c_extrapolation``, ``c0_extrapolation`` and ``domain``);
    ``box_delta_pct``: the box ×2 change, ½(δC + δC0); ``within_target``: estimate ≤
    ``target_error_pct``. ``levels``: the solves, coarsest first; ``box_check``: the enlarged-box solve
    (on the 2h level's mesh)."""
    names: Tuple[str, ...]
    nets: Tuple[Optional[str], ...]
    c_f_per_m: np.ndarray
    c0_f_per_m: np.ndarray
    l_h_per_m: np.ndarray
    c_tand_f_per_m: np.ndarray
    z0_ohm: Optional[float]
    eps_eff: Optional[float]
    pair: Optional[PairModes]
    error_estimate_pct: float
    discretisation_error_pct: float
    truncation_error_pct: float
    box_delta_pct: float
    target_error_pct: float
    within_target: bool
    c_extrapolation: Extrapolation
    c0_extrapolation: Extrapolation
    domain: DomainCheck
    no_reference: Tuple[str, ...]
    levels: Tuple[CrossSectionResult, ...]
    box_check: CrossSectionResult
    timing_s: Dict[str, float]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]


# ---- Richardson -------------------------------------------------------------------------------------------


def _relative_change(delta: np.ndarray, ref: np.ndarray, what: str) -> float:
    """max over v of |vᵀ·delta·v| / vᵀ·ref·v: the largest |generalized eigenvalue| of the symmetrised
    pair (ref must be positive definite)."""
    a, b = 0.5 * (delta + delta.T), 0.5 * (ref + ref.T)
    try:
        lam = eigh(a, b, eigvals_only=True)
    except LinAlgError:
        raise RuntimeError(f"{what} is not positive definite") from None
    return float(np.max(np.abs(lam)))


def _extrapolate(values: Sequence[np.ndarray], order: float, ratio: float) -> np.ndarray:
    coarse, fine = values[-2], values[-1]
    return fine + (fine - coarse) / (ratio ** order - 1.0)


def richardson(values: Sequence[np.ndarray], *, declared_order: float = DEFAULT_DECLARED_ORDER,
               ratio: float = LEVEL_RATIO) -> Tuple[np.ndarray, Extrapolation]:
    """Extrapolate symmetric positive-definite matrices (capacitances) computed on meshes whose size
    field shrinks by ``ratio`` from one level to the next (coarsest first) to h → 0.

    Three levels: the order is measured on the traces (see the module docstring) and clipped to
    :data:`P1_ORDER_RANGE`, with a warning when clipped; levels whose trace is not monotone and
    convergent fall back to ``declared_order`` on the two finest, with a warning. Two levels:
    ``declared_order``. Returns the extrapolated matrix and how it was obtained."""
    mats = [np.asarray(v, dtype=float) for v in values]
    if len(mats) not in (2, 3):
        raise ValueError(f"richardson takes 2 or 3 mesh levels, not {len(mats)}")
    if any(m.shape != mats[0].shape or m.ndim != 2 or m.shape[0] != m.shape[1] for m in mats):
        raise ValueError("richardson needs square matrices of one shape")
    if not (math.isfinite(declared_order) and declared_order > 0):
        raise ValueError(f"declared_order must be > 0, not {declared_order!r}")
    warnings: List[str] = []
    measured = None
    order, source = declared_order, ORDER_DECLARED
    if len(mats) == 3:
        s = [float(np.trace(m)) for m in mats]
        d1, d2 = s[1] - s[0], s[2] - s[1]
        if d1 * d2 > 0 and abs(d2) < abs(d1):
            measured = math.log(d1 / d2) / math.log(ratio)
            lo, hi = P1_ORDER_RANGE
            order, source = min(max(measured, lo), hi), ORDER_MEASURED
            if order != measured:
                warnings.append(f"measured order {measured:.3g} outside the P1 range [{lo:g}, {hi:g}] "
                                f"(pre-asymptotic mesh levels): clipped to {order:g}")
        else:
            warnings.append(f"mesh levels not monotone and convergent (traces {s[0]:.6g}, {s[1]:.6g}, "
                            f"{s[2]:.6g}): no measured order; the declared order {declared_order:g} is used "
                            "on the two finest levels")
    ext = _extrapolate(mats, order, ratio)
    corr = _relative_change(ext - mats[-1], ext, "the extrapolated matrix")
    return ext, Extrapolation(order=float(order), order_source=source, measured_order=measured,
                              correction_pct=100.0 * corr, warnings=tuple(warnings))


# ---- the enlarged domain ----------------------------------------------------------------------------------


def _parts(geom) -> list:
    return [g for g in shapely.get_parts(geom) if not g.is_empty]


def _copper(c: Conductor):
    polys = [shapely.Polygon(s.exterior_mm, [h for h in s.holes_mm]) for s in c.shapes
             if isinstance(s, PolygonShape)]
    lines = [shapely.LineString([s.a_mm, s.b_mm]) for s in c.shapes if isinstance(s, SegmentShape)]
    return (shapely.union_all(polys) if polys else shapely.Polygon()), lines


def _merge(intervals: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1] + WALL_MM:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _wall_contacts(poly, wall: str, box: DomainBox) -> List[Tuple[float, float]]:
    """The intervals along a box wall ("left", "right", "bottom", "top") where the polygon's outline runs
    on the wall (within :data:`WALL_MM`)."""
    t = WALL_MM
    if wall in ("left", "right"):
        x = box.x0_mm if wall == "left" else box.x1_mm
        strip = shapely.box(x - t, box.z0_mm - t, x + t, box.z1_mm + t)
    else:
        z = box.z0_mm if wall == "bottom" else box.z1_mm
        strip = shapely.box(box.x0_mm - t, z - t, box.x1_mm + t, z + t)
    spans = []
    for p in _parts(shapely.intersection(poly.boundary, strip)):
        if p.geom_type not in ("LineString", "LinearRing"):
            continue
        x0, z0, x1, z1 = p.bounds
        along, across = ((z0, z1), x1 - x0) if wall in ("left", "right") else ((x0, x1), z1 - z0)
        if along[1] - along[0] > 4 * t and across <= 2 * t:
            spans.append(along)
    return _merge(spans)


def _continued(c: Conductor, old: DomainBox, new: DomainBox) -> Conductor:
    """Reference copper clipped to the old box, continued straight from where it reaches the old box's
    walls to the new box's walls (corners included). Copper away from the walls is returned as is."""
    poly, lines = _copper(c)
    box = shapely.box(old.x0_mm, old.z0_mm, old.x1_mm, old.z1_mm)
    whole = shapely.union_all([poly, *lines])
    if shapely.distance(box.exterior, whole) > WALL_MM and shapely.contains_properly(box, whole):
        return c
    clipped = shapely.union_all([g for g in _parts(poly.intersection(box)) if g.geom_type == "Polygon"]
                                or [shapely.Polygon()])
    shapes: List[object] = []
    for g in _parts(clipped):
        shapes.append(PolygonShape(tuple(g.exterior.coords)[:-1],
                                   tuple(tuple(r.coords)[:-1] for r in g.interiors)))
    if not clipped.is_empty:
        contact = {w: _wall_contacts(clipped, w, old) for w in ("left", "right", "bottom", "top")}
        for a, b in contact["left"]:
            shapes.append(PolygonShape.rectangle(new.x0_mm, old.x0_mm, a, b))
        for a, b in contact["right"]:
            shapes.append(PolygonShape.rectangle(old.x1_mm, new.x1_mm, a, b))
        for a, b in contact["bottom"]:
            shapes.append(PolygonShape.rectangle(a, b, new.z0_mm, old.z0_mm))
        for a, b in contact["top"]:
            shapes.append(PolygonShape.rectangle(a, b, old.z1_mm, new.z1_mm))
        corners = ((("left", "bottom"), (new.x0_mm, old.x0_mm, new.z0_mm, old.z0_mm)),
                   (("right", "bottom"), (old.x1_mm, new.x1_mm, new.z0_mm, old.z0_mm)),
                   (("left", "top"), (new.x0_mm, old.x0_mm, old.z1_mm, new.z1_mm)),
                   (("right", "top"), (old.x1_mm, new.x1_mm, old.z1_mm, new.z1_mm)))
        at = {"left": old.x0_mm, "right": old.x1_mm, "bottom": old.z0_mm, "top": old.z1_mm}
        for (side, end), rect in corners:
            # the corner is in the contact along both walls meeting there
            if (any(a <= at[end] + WALL_MM and b >= at[end] - WALL_MM for a, b in contact[side])
                    and any(a <= at[side] + WALL_MM and b >= at[side] - WALL_MM for a, b in contact[end])):
                shapes.append(PolygonShape.rectangle(*rect))
    for line in lines:
        for g in _parts(line.intersection(box)):
            if g.geom_type != "LineString" or g.length <= 0:
                continue
            ends = (g.coords[0], g.coords[-1])
            shapes.append(SegmentShape(*ends))
            for x, z in ends:
                nx = (new.x0_mm if abs(x - old.x0_mm) <= WALL_MM else
                      new.x1_mm if abs(x - old.x1_mm) <= WALL_MM else x)
                nz = (new.z0_mm if abs(z - old.z0_mm) <= WALL_MM else
                      new.z1_mm if abs(z - old.z1_mm) <= WALL_MM else z)
                if (nx, nz) != (x, z):
                    shapes.append(SegmentShape((x, z), (nx, nz)))
    return Conductor(c.name, c.role, tuple(shapes), c.net)


def _continued_band(d: DielectricBand, old: DomainBox, new: DomainBox) -> Optional[DielectricBand]:
    if d.z1_mm <= old.z0_mm or d.z0_mm >= old.z1_mm:
        return None                                  # outside the solved box: not part of the cut
    z0 = min(d.z0_mm, new.z0_mm) if d.z0_mm <= old.z0_mm else d.z0_mm
    z1 = max(d.z1_mm, new.z1_mm) if d.z1_mm >= old.z1_mm else d.z1_mm
    return d if (z0, z1) == (d.z0_mm, d.z1_mm) else replace(d, z0_mm=z0, z1_mm=z1)


def enlarged(section: CrossSection, factor: float = BOX_FACTOR) -> CrossSection:
    """The domain check's cut: the box's clearance to the signal copper multiplied by ``factor`` on
    every side (the box scaled about the signal copper's bounding box); reference copper reaching the
    old box's walls continued straight to the new walls; dielectric bands crossing or reaching the old
    top/bottom wall continued to the new one, bands outside the old box dropped; signal copper
    unchanged."""
    if not (math.isfinite(factor) and factor > 1):
        raise ValueError(f"the enlargement factor must be > 1, not {factor!r}")
    old = section.box
    pieces = []
    for c in section.conductors:
        if c.role == ROLE_SIGNAL:
            poly, lines = _copper(c)
            pieces += [g for g in (poly, *lines) if not g.is_empty]
    signal = shapely.union_all(pieces) if pieces else shapely.Polygon()
    if signal.is_empty:
        raise ValueError("the cross-section has no signal conductor")
    sx0, sz0, sx1, sz1 = signal.bounds
    new = DomainBox(sx0 - factor * (sx0 - old.x0_mm), sx1 + factor * (old.x1_mm - sx1),
                    sz0 - factor * (sz0 - old.z0_mm), sz1 + factor * (old.z1_mm - sz1))
    conductors = tuple(c if c.role == ROLE_SIGNAL else _continued(c, old, new) for c in section.conductors)
    bands = tuple(b for b in (_continued_band(d, old, new) for d in section.dielectrics) if b is not None)
    return CrossSection(conductors, bands, new)


# ---- impedances -------------------------------------------------------------------------------------------


def pair_modes(c_f_per_m: np.ndarray, c0_f_per_m: np.ndarray, *,
               max_asymmetry_rel: float) -> Optional[PairModes]:
    """Even/odd modes of a two-conductor C, C0 (F/m) after symmetrising them; None when the pair is
    asymmetric by more than ``max_asymmetry_rel`` (|C11 − C22| or |C12 − C21| over the mean C_ii, for
    C and C0): its modes are then not even and odd."""
    c, c0 = np.asarray(c_f_per_m, dtype=float), np.asarray(c0_f_per_m, dtype=float)
    if c.shape != (2, 2) or c0.shape != (2, 2):
        raise ValueError("pair_modes needs 2 × 2 matrices")

    def asym(m):
        return max(abs(m[0, 0] - m[1, 1]), abs(m[0, 1] - m[1, 0])) / (0.5 * (m[0, 0] + m[1, 1]))

    a = max(asym(c), asym(c0))
    if a > max_asymmetry_rel:
        return None
    c11, c12 = 0.5 * (c[0, 0] + c[1, 1]), 0.5 * (c[0, 1] + c[1, 0])
    d11, d12 = 0.5 * (c0[0, 0] + c0[1, 1]), 0.5 * (c0[0, 1] + c0[1, 0])
    c_even, c_odd, c0_even, c0_odd = c11 + c12, c11 - c12, d11 + d12, d11 - d12
    l_even, l_odd = mu_0 * epsilon_0 / c0_even, mu_0 * epsilon_0 / c0_odd     # eigenvalues of μ0ε0·C0⁻¹
    z_even, z_odd = math.sqrt(l_even / c_even), math.sqrt(l_odd / c_odd)
    return PairModes(z_even_ohm=z_even, z_odd_ohm=z_odd, z_diff_ohm=2.0 * z_odd, z_common_ohm=0.5 * z_even,
                     eps_eff_even=c_even / c0_even, eps_eff_odd=c_odd / c0_odd, asymmetry_rel=float(a))


# ---- extraction -------------------------------------------------------------------------------------------


def _frozen(a: np.ndarray) -> np.ndarray:
    a = np.array(a, dtype=float)
    a.setflags(write=False)
    return a


def _unique(items) -> List[str]:
    out: List[str] = []
    for s in items:
        if s not in out:
            out.append(s)
    return out


def extract(section: CrossSection, settings: Optional[MeshSettings] = None,
            control: Optional[ErrorControl] = None) -> Extraction:
    """Solve ``section`` on the mesh levels of ``control`` (``settings``, resolved, is the finest; None:
    the solver's defaults; ``control`` None: :class:`ErrorControl`'s defaults), extrapolate, check the
    domain, and return the extrapolated matrices with their error estimate.

    Raises as :func:`coppernicus.engine.si.xsection.solve` does; RuntimeError when an extrapolated
    matrix is not positive definite."""
    t0 = time.perf_counter()
    settings = MeshSettings() if settings is None else settings
    control = ErrorControl() if control is None else control
    target = control.target_error_pct
    finest = solve(section, settings)
    s = finest.settings
    coarse = [solve(section, s.refined(LEVEL_RATIO ** -k)) for k in range(control.levels - 1, 0, -1)]
    levels = (*coarse, finest)
    t_levels = time.perf_counter()

    c, c_info = richardson([r.c_f_per_m for r in levels], declared_order=control.declared_order)
    c0, c0_info = richardson([r.c0_f_per_m for r in levels], declared_order=control.declared_order)
    c_tand = _extrapolate([r.c_tand_f_per_m for r in levels], c_info.order, LEVEL_RATIO)
    ell = mu_0 * epsilon_0 * np.linalg.inv(c0)

    t_box0 = time.perf_counter()
    big = enlarged(section)
    base = levels[-2]                                       # the 2h level (see the module docstring)
    box_res = solve(big, base.settings)
    t_box = time.perf_counter()
    d_c = _relative_change(box_res.c_f_per_m - base.c_f_per_m, base.c_f_per_m, "C")
    d_c0 = _relative_change(box_res.c0_f_per_m - base.c0_f_per_m, base.c0_f_per_m, "C0")
    d_self = np.abs(np.diag(box_res.c_f_per_m) / np.diag(base.c_f_per_m) - 1.0)
    to_ref = finest.c_to_reference_f_per_m                  # (N, references + box), the box last
    share = to_ref[:, -1] / to_ref.sum(axis=1)
    if to_ref.shape[1] > 1:
        box_main = to_ref[:, -1] >= to_ref[:, :-1].max(axis=1)
    else:                                                   # no reference conductor at all
        box_main = np.ones(len(share), dtype=bool)
    box_delta = 50.0 * (d_c + d_c0)
    trunc = box_delta / (1.0 - BOX_FACTOR ** -TRUNCATION_DECAY)
    domain = DomainCheck(box=big.box, settings=base.settings, delta_c_pct=100.0 * d_c,
                         delta_c0_pct=100.0 * d_c0, delta_c_self_pct=tuple(float(100.0 * x) for x in d_self),
                         box_charge_share=tuple(float(x) for x in share), truncation_error_pct=trunc)
    disc = 0.5 * (c_info.correction_pct + c0_info.correction_pct)
    estimate = disc + trunc

    names = finest.names
    no_ref = tuple(n for n, d, m in zip(names, d_self, box_main) if 100.0 * d > target and m)
    warnings = _unique(w for r in (*levels, box_res) for w in r.warnings)
    warnings += [f"C: {w}" for w in c_info.warnings] + [f"C0: {w}" for w in c0_info.warnings]
    for n, d, sh in zip(names, d_self, share):
        if n in no_ref:
            warnings.append(f"no reference for {n!r}: the artificial domain box is its reference (it takes "
                            f"{100 * sh:.3g} % of the return charge, more than any reference conductor, and "
                            f"enlarging the box ×{BOX_FACTOR:g} changes its C by {100 * d:.3g} %, above the "
                            f"{target:g} % target): no Z0; give the section its reference copper")
    if estimate > target:
        cause = ("the domain truncation dominates: enlarge the box" if trunc >= disc else
                 "the discretisation dominates: refine the mesh (a smaller h_near_mm)")
        warnings.append(f"estimated error {estimate:.3g} % exceeds the target {target:g} % (discretisation "
                        f"{disc:.3g} %, domain truncation {trunc:.3g} %): {cause}")

    def order_note(what, e):
        if e.order_source == ORDER_DECLARED:
            return f"{what}: Richardson order declared {e.order:g}"
        clipped = f", clipped to {e.order:g}" if e.order != e.measured_order else ""
        return f"{what}: Richardson order measured {e.measured_order:.3g}{clipped}"

    hs = ", ".join(f"{r.settings.h_near_mm:.4g}" for r in levels)
    assumptions = list(finest.assumptions) + [
        f"error control: {len(levels)} mesh levels, the whole size field ×"
        f"{', ×'.join(f'{LEVEL_RATIO ** k:g}' for k in range(len(levels) - 1, -1, -1))} (h_near_mm {hs}); "
        "the finest is the given (or default) mesh",
        "Richardson extrapolation of C and C0 element by element, one order per matrix from its trace "
        f"(measured with 3 levels, clipped to the P1 range [{P1_ORDER_RANGE[0]:g}, {P1_ORDER_RANGE[1]:g}]; "
        "declared otherwise); C_tand with C's order; L = μ0ε0·C0⁻¹ of the extrapolated C0",
        order_note("C", c_info), order_note("C0", c0_info),
        "error estimate: of the impedance and delay of every mode, to first order ½(δC + δC0), δ the "
        "largest relative change over every excitation (generalized eigenvalues); C or L alone may err "
        "by up to δC or δC0 (reported per matrix)",
        "discretisation error = ½(δC + δC0) of the Richardson correction finest → extrapolated (the "
        "finest mesh's estimated error: conservative for the extrapolated values)",
        f"domain check: box clearance to the signal copper ×{BOX_FACTOR:g}; reference copper and dielectric "
        "bands reaching the box wall continued straight to the new wall, bands outside the box dropped; "
        "solved on the 2h level's mesh settings",
        f"truncation error = ½(δC + δC0) of the box ×{BOX_FACTOR:g} change / "
        f"(1 − {BOX_FACTOR:g}^-{TRUNCATION_DECAY:g}): a far field decaying as a 2-D dipole's",
        "error_estimate_pct = discretisation + truncation",
        f"no reference: C_ii changed by more than the {target:g} % target by the box ×{BOX_FACTOR:g} AND the "
        "box takes the largest share of the conductor's return charge",
    ]
    z0 = eps_eff = None
    pair = None
    if no_ref:
        assumptions.append("no Z0: a signal conductor has no reference")
    elif len(names) == 1:
        z0 = math.sqrt(ell[0, 0] / c[0, 0])
        eps_eff = c[0, 0] / c0[0, 0]
        assumptions.append("Z0 = √(L/C), εeff = C/C0 of the extrapolated matrices")
    elif len(names) == 2:
        pair = pair_modes(c, c0, max_asymmetry_rel=target / 100.0)
        if pair is None:
            assumptions.append(f"the pair is asymmetric by more than the {target:g} % target: no even/odd "
                               "impedances (use the matrices)")
        else:
            assumptions.append(f"even/odd modes of the symmetrised pair (asymmetry "
                               f"{pair.asymmetry_rel:.2g}): Z = √(L_mode/C_mode), Zdiff = 2·Z_odd, "
                               "Zcommon = Z_even/2")
    else:
        assumptions.append(f"{len(names)} signal conductors: no scalar impedance (use the matrices)")
    t_end = time.perf_counter()
    return Extraction(
        names=names, nets=finest.nets,
        c_f_per_m=_frozen(c), c0_f_per_m=_frozen(c0), l_h_per_m=_frozen(ell), c_tand_f_per_m=_frozen(c_tand),
        z0_ohm=z0, eps_eff=eps_eff, pair=pair,
        error_estimate_pct=estimate, discretisation_error_pct=disc, truncation_error_pct=trunc,
        box_delta_pct=box_delta, target_error_pct=target, within_target=estimate <= target,
        c_extrapolation=c_info, c0_extrapolation=c0_info, domain=domain, no_reference=no_ref,
        levels=levels, box_check=box_res,
        timing_s={"levels_s": t_levels - t0, "box_check_s": t_box - t_box0, "total_s": t_end - t0},
        assumptions=tuple(assumptions), warnings=tuple(warnings))
