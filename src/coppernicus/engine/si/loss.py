"""The line's losses: its DC resistance, and the estimate of the loss the transient does not model, with
its accuracy warning (spec A2, D5 REVISED).

R_dc (spec A2: R = diag(ρ(T)/A), DC). A uniform conductor of cross-section area A and resistivity ρ
carries a uniform current density at DC, so its resistance per unit length is ρ/A (Ohm's law for a
prism). Here A is the copper area of the line in the cut: the first signal conductor of a
:class:`~coppernicus.engine.si.xsection.CrossSection` (row 0 of the matrices; both cut builders,
:meth:`coppernicus.engine.si.sections.Cut.cross_section` and
:func:`coppernicus.engine.si.extract.cut_cross_section`, put the line there), its polygons unioned and
their holes subtracted, so an etched trapezoid (Task 1.5) counts with its etched area. ρ is the
caller's, normally ``SiStackup.copper_resistivity_at(T)`` (Task 1.1). Declared (spec A2): the return
path's resistance is neglected; the transient carries R_dc as lumped series resistors on lossless
lines (Task 2.1) and no shunt G (D5 REVISED).

The loss estimate (spec D5 REVISED, A2). The transient's lines are lossless plus R_dc; what they leave
out is estimated at one frequency, the stimulus knee f_k = 0.35/t_r (spec D5; t_r the 10-90 % edge;
0.35 ≈ ln 9/(2π) = 0.3497 is the -3 dB bandwidth of a first-order response with that rise time:
t_r = τ ln 9 and f_3dB = 1/(2πτ), derived here), per section:

- Skin depth δ = √(ρ/(π f_k μ0)) (copper non-magnetic, μr = 1, declared). Source: D. M. Pozar,
  Microwave Engineering, 4th ed., Wiley 2012, ch. 1, sec. 1.7 "Plane wave propagation in a good
  conductor", δ_s = √(2/(ωμσ)) and the surface resistance R_s = 1/(σδ_s) = ωμδ_s/2 (UNVERIFIED: from
  memory, not checked against the book).
- Conductor: Wheeler's incremental-inductance rule (H. A. Wheeler, "Formulas for the skin effect",
  Proc. IRE 30 (9), 1942, pp. 412-424; also Pozar, ch. 2, sec. 2.7 "Lossy transmission lines", "The
  Wheeler incremental inductance rule"; both UNVERIFIED: from memory): a good conductor's surface
  impedance (1 + j)R_s equals that of a perfect conductor whose surface lies δ/2 deeper, so receding
  every copper surface by δ/2 adds the internal inductance and R' = ω_k (L_receded − L). Here every
  conductor of the cut (the line, its neighbours, the references, floating copper) is receded by δ/2
  (:func:`receded`: mitre joins, so a rectangle stays a rectangle; the box wall is not copper, so
  copper reaching it keeps reaching it and the domain check continues it in both cuts alike), and L is
  the external inductance L = μ0ε0·C0⁻¹ of the same FEM with the same error control
  (:func:`coppernicus.engine.si.xsection_accuracy.extract`), on the cut in vacuum (L depends on C0
  only; dropping the dielectrics and coats keeps the two meshes alike: no vacuum sliver between a
  receded trace and its substrate) and on one mesh size field for both cuts (resolved on the original).
  R' takes each cut's finest-mesh L, L00 = (μ0ε0·C0⁻¹)00: the extraction's estimate is that mesh's
  estimated error (its Richardson correction plus the truncation), while the two extrapolations, each
  with its own measured order, put the mismatch of their corrections into the small difference.
  Measured, self-convergence over the size fields ×1, ×½, ×¼ (Task 2.8 report): on Task 0.3a's coax
  at f_k 1 GHz the finest-mesh R' changed by +0.18 % then −0.01 %, the extrapolated one by +5.6 %
  then −0.52 %; on a microstrip (w 0.3, h 0.2, t 0.035 mm, f_k 350 MHz) by +0.054 %, +0.040 % and
  +0.068 %, +0.074 %, the two within 0.03 % of each other. R' carries the propagated error
  ω (e·L + e_r·L_r), e and e_r the two extractions' estimated errors added worst case (they are largely
  common, the same box and size field, so the sum is conservative); it is "not reliable" when either
  extraction's estimate is not reliable, or when that error reaches R' itself (the difference is not
  resolved). The warning
  uses R' plus its error (conservative). R' is the whole circuit's (the line and its return), R_dc
  the line's: their difference is what the transient leaves out.
- Wheeler's rule needs δ ≪ the copper thickness. The criterion (derived here): a slab of thickness T
  with equal fields on both faces (a strip between its returns) carries J ∝ cosh(kx), k = (1 + j)/δ
  (1-D diffusion in a good conductor), so its internal impedance per unit width is (ρk/2)·coth(kT/2)
  and R_ac/R_dc = f(u) = Re[(1 + j)u·coth((1 + j)u)] = u (sinh 2u + sin 2u)/(cosh 2u − cos 2u), u =
  T/(2δ); Wheeler's recession of both faces gives u (the thick-slab limit). f(u) = u first at u*, the
  root of exp(−2u) = sin 2u + cos 2u (u* = 1.1421, :data:`SLAB_CROSSOVER_U`). Below it the slab
  loses more than Wheeler says (Wheeler even falls below R_dc for u < 1); above it Wheeler is an upper
  estimate within :data:`SLAB_MARGIN` (0.37 %: f/u − 1 oscillates with an amplitude ~2√2·e^(−2u)).
  So the rule is applied when every copper part of the cut contains a disc of diameter
  2u*·δ (:data:`WHEELER_MIN_THICKNESS_PER_DELTA` = 2.284 δ; the inscribed-disc test is an erosion);
  otherwise, and for zero-thickness copper (segments, which cannot be receded), R' = R_dc and an
  assumption says the conductor loss above DC is not estimated (in the slab model the excess left out
  is below (u* − 1)·R_dc = 14 % of R_dc, f increasing from 1).
- Dielectric: G = ω_k·C_tand (C_tand the energy-weighted Φᵀ K(ε tanδ) Φ of Task 0.3a, frequency-
  independent tanδ), and for a low-loss line α_d = G·Z0/2 (Pozar, ch. 2, sec. 2.7 "The low-loss
  line", α ≈ ½(R/Z0 + G·Z0); UNVERIFIED: from memory); in a homogeneous medium this is the TEM
  α_d = k·tanδ/2 = π f √εr tanδ / c (Pozar, ch. 3, sec. 3.1, "Attenuation due to dielectric loss";
  UNVERIFIED: from memory), exactly. Z0 = √(L00/C00) and C_tand,00 of the line with its neighbours
  present (the extractor's line convention, Task 1.5; with neighbours it overstates the line's delay
  √(L00 C00), so α_d, which is ω tanδ_eff √(L00 C00)/2, errs high: conservative), from the extraction
  with the dielectrics (extrapolated).
- Unmodelled attenuation per section α_u = max(0, R' − R_dc)/(2 Z0) + α_d (the low-loss α = R/(2 Z0)
  for the part of R the transient leaves out), and per channel A_u = 1 − exp(−Σ α_u,k l_k), the share
  of the edge amplitude at f_k lost and not modelled (:func:`channel_loss`). Warning when A_u (upper
  end) exceeds the threshold = the project's waveform_error_pct_of_swing / 100 (part-2 Q10 ruling (a):
  the same 1 % of swing budget as the timestep, spec A3): "results optimistic". Never a verdict change
  (D5 REVISED).

Not modelled, declared: copper surface roughness (it raises the conductor loss above Wheeler's smooth-
copper value: the estimate is optimistic there), the spread of the edge's spectrum beyond f_k, the
frequency dependence of εr and tanδ (the causal dielectric is the later milestone, D5 REVISED), and
the return path's DC resistance (spec A2).
"""

from __future__ import annotations

import math
import numbers
from dataclasses import dataclass, replace
from typing import List, Optional, Sequence, Tuple

import numpy as np
import shapely
from scipy.constants import mu_0
from scipy.optimize import brentq, minimize_scalar

from coppernicus.engine.si.xsection import (
    ROLE_SIGNAL,
    TOUCH_MM,
    CrossSection,
    MeshSettings,
    PolygonShape,
    SegmentShape,
    resolved,
)
from coppernicus.engine.si.xsection_accuracy import ErrorControl, extract

#: mm² → m².
_MM2_TO_M2 = 1e-6

#: Declared with every R_dc (spec A2).
R_DC_ASSUMPTION = ("R_dc = ρ(T)/A of the line's copper area in the cut (uniform DC current density; the "
                   "etched shape when the cut is etched); the return path's resistance is neglected "
                   "(spec A2)")

#: The stimulus knee f_k = KNEE_FACTOR / t_r (spec D5, A2).
KNEE_FACTOR = 0.35


def slab_resistance_ratio(u):
    """R_ac/R_dc of a slab of thickness T = 2u·δ with equal fields on both faces (module docstring):
    u (sinh 2u + sin 2u)/(cosh 2u − cos 2u); 1 at u → 0, u for u ≫ 1. Accepts arrays."""
    u = np.asarray(u, dtype=float)
    two = 2.0 * u
    with np.errstate(over="ignore", invalid="ignore"):
        big = u > 20.0                      # cosh overflows far beyond; the ratio is u to 1e-17 there
        safe = np.where(big, 1.0, two)
        out = np.where(big, u, u * (np.sinh(safe) + np.sin(safe)) / (np.cosh(safe) - np.cos(safe)))
    out = np.where(u < 1e-3, 1.0 + 2.0 * u ** 4 / 45.0, out)     # the series 1 + (2/45)u⁴ near 0
    return out if out.ndim else float(out)


def _crossover() -> float:
    return brentq(lambda u: math.exp(-2.0 * u) - math.sin(2.0 * u) - math.cos(2.0 * u), 1.0, 1.2, xtol=1e-15)


#: u* (module docstring): the first root of exp(−2u) = sin 2u + cos 2u, where the slab's exact
#: resistance meets Wheeler's thick-slab value.
SLAB_CROSSOVER_U = _crossover()
#: Above u*, f(u)/u − 1 ≤ SLAB_MARGIN: its largest value, in the first lobe where sin 2u + cos 2u is
#: positive again (2u + π/4 in (2π, 3π)); later lobes are smaller by e^(−2π) each.
SLAB_MARGIN = float(-minimize_scalar(lambda u: -(float(slab_resistance_ratio(u)) / u - 1.0),
                                     bounds=(7 * math.pi / 8, 11 * math.pi / 8), method="bounded",
                                     options={"xatol": 1e-12}).fun)
#: Wheeler's rule is applied when every copper part contains a disc of this diameter, in skin depths.
WHEELER_MIN_THICKNESS_PER_DELTA = 2.0 * SLAB_CROSSOVER_U

#: The assumptions of every estimate (numbers per section are in the fields).
ASSUMPTIONS = (
    f"loss estimate at the stimulus knee f_k = {KNEE_FACTOR:g}/t_r only (spec D5; the -3 dB bandwidth of a "
    "first-order edge of 10-90 % rise time t_r); the edge's spectrum beyond f_k is not estimated",
    "skin depth δ = √(ρ/(π f_k μ0)), copper non-magnetic (Pozar, Microwave Engineering, 4th ed., ch. 1, "
    "sec. 1.7; UNVERIFIED)",
    "conductor loss by Wheeler's incremental-inductance rule: every copper surface of the cut receded by δ/2 "
    "(mitre joins; copper on the box wall keeps its wall contact), R' = ω_k (L_receded − L), L = μ0ε0·C0⁻¹ "
    "of the same "
    "FEM and error control on the cut in vacuum, one size field for both, each cut's finest mesh; R' is "
    "the line's and its return's; its error is the two extraction estimates added (worst case) "
    "(Wheeler, Proc. IRE 30 (1942) 412-424; Pozar ch. 2, sec. 2.7; UNVERIFIED)",
    f"Wheeler's rule assumes δ ≪ the copper thickness: applied when every copper part holds a disc of "
    f"{WHEELER_MIN_THICKNESS_PER_DELTA:.4g} δ (the slab whose exact loss first meets Wheeler's, derived in "
    "engine/si/loss.py), else R' = R_dc",
    "copper surface roughness not modelled (it raises the conductor loss: the estimate is optimistic)",
    "dielectric attenuation α_d = ω_k C_tand Z0 / 2 (low-loss line, G = ω_k C_tand, energy-weighted, "
    "frequency-independent tanδ; Pozar ch. 2, sec. 2.7 and ch. 3, sec. 3.1; UNVERIFIED); Z0 = √(L00/C00) "
    "and C_tand,00 of the line with its neighbours present (extrapolated)",
    "unmodelled attenuation α_u = max(0, R' − R_dc)/(2 Z0) + α_d: the transient uses R_dc only and G = 0 "
    "(spec D5 REVISED); an accuracy estimate, never a verdict change",
    R_DC_ASSUMPTION,
)


def _line(section: CrossSection):
    """The line: the first signal conductor (matrix row 0)."""
    for c in section.conductors:
        if c.role == ROLE_SIGNAL:
            return c
    raise ValueError("the cross-section has no signal conductor: no line to take R_dc of")


def _check_section(section) -> None:
    if not isinstance(section, CrossSection):
        raise TypeError(f"expected a CrossSection (xsection), not {type(section).__name__}: for a "
                        "sections.Cut use extract.cut_cross_section(cut, settings).section")


def _positive(name: str, x) -> float:
    if not (isinstance(x, numbers.Real) and math.isfinite(x) and x > 0):
        raise ValueError(f"{name} must be finite and > 0, not {x!r}")
    return float(x)


def line_area_mm2(section: CrossSection) -> float:
    """The copper area (mm²) of the line (the first signal conductor): its polygons unioned, holes
    subtracted. Raises ValueError when it holds zero-thickness copper (a segment has no area)."""
    _check_section(section)
    line = _line(section)
    if any(isinstance(s, SegmentShape) for s in line.shapes):
        raise ValueError(f"the line {line.name!r} holds zero-thickness copper (a segment): it has no copper "
                         "area, so no DC resistance per unit length; give it a thickness")
    polys = [shapely.Polygon(s.exterior_mm, list(s.holes_mm)) for s in line.shapes
             if isinstance(s, PolygonShape)]
    area = float(shapely.union_all(polys).area) if polys else 0.0
    if not area > 0.0:
        raise ValueError(f"the line {line.name!r} has no copper area")
    return area


def r_dc_ohm_per_m(section: CrossSection, rho_ohm_m: float) -> float:
    """The line's DC resistance per unit length (ohm/m): ``rho_ohm_m`` / A, A the copper area of the
    line (the first signal conductor of ``section``, see :func:`line_area_mm2`) in m². ``section`` is
    a :class:`~coppernicus.engine.si.xsection.CrossSection`: for a :class:`sections.Cut` pass
    ``extract.cut_cross_section(cut, settings).section`` (the etched shape). ``rho_ohm_m``: the
    copper resistivity at the board temperature (``SiStackup.copper_resistivity_at``).

    Raises ValueError for a resistivity that is not finite and positive, a line with zero-thickness
    copper or no copper area; TypeError when ``section`` is not a CrossSection."""
    rho = _positive("rho_ohm_m", rho_ohm_m)
    return rho / (line_area_mm2(section) * _MM2_TO_M2)


# ---- the knee, the skin depth, the recession ---------------------------------------------------------------


def knee_frequency_hz(t_r_s: float) -> float:
    """f_k = 0.35 / t_r (spec D5, A2), ``t_r_s`` the 10-90 % edge."""
    return KNEE_FACTOR / _positive("t_r_s", t_r_s)


def skin_depth_m(rho_ohm_m: float, f_hz: float) -> float:
    """δ = √(ρ / (π f μ0)) (m), non-magnetic copper (module docstring, source there)."""
    return math.sqrt(_positive("rho_ohm_m", rho_ohm_m) / (math.pi * _positive("f_hz", f_hz) * mu_0))


def _copper(conductor) -> object:
    """A conductor's polygons unioned; ValueError for zero-thickness copper."""
    if any(isinstance(s, SegmentShape) for s in conductor.shapes):
        raise ValueError(f"conductor {conductor.name!r} holds zero-thickness copper (a segment): it cannot "
                         "be receded")
    return shapely.union_all([shapely.Polygon(s.exterior_mm, list(s.holes_mm)) for s in conductor.shapes])


def _shapes(geom) -> Tuple[PolygonShape, ...]:
    parts = [g for g in shapely.get_parts(geom) if g.geom_type == "Polygon" and g.area > 0]
    return tuple(PolygonShape(tuple(g.exterior.coords)[:-1], tuple(tuple(h.coords)[:-1] for h in g.interiors))
                 for g in parts)


def receded(section: CrossSection, depth_mm: float) -> CrossSection:
    """``section`` with every copper surface receded by ``depth_mm`` (Wheeler's rule, module docstring):
    each conductor's copper eroded with mitre joins (a rectangle stays a rectangle, a hole grows), except
    against the domain box's wall: copper within the solver's touch distance of it keeps reaching it (the
    wall is no copper surface; the domain check continues such copper in both cuts alike). Dielectrics,
    coats and the box are kept. Raises ValueError for zero-thickness copper (a segment) or copper with
    nothing left."""
    _check_section(section)
    d = _positive("depth_mm", depth_mm)
    b = section.box
    box = shapely.box(b.x0_mm, b.z0_mm, b.x1_mm, b.z1_mm)
    copper = [_copper(c) for c in section.conductors]
    x0, z0, x1, z1 = shapely.union_all([box, *copper]).bounds
    pad = 4.0 * d + max(x1 - x0, z1 - z0)
    # the outside of the box, reaching TOUCH_MM inside it: copper on the wall merges with it, so the
    # erosion does not move that face; ∩ the copper takes the outside away again
    frame = shapely.box(x0 - pad, z0 - pad, x1 + pad, z1 + pad).difference(
        shapely.buffer(box, -TOUCH_MM, join_style="mitre"))
    out = []
    for c, geom in zip(section.conductors, copper):
        eroded = shapely.buffer(shapely.union(geom, frame), -d, join_style="mitre").intersection(geom)
        shapes = _shapes(eroded)
        if not shapes:
            raise ValueError(f"conductor {c.name!r}: nothing left after receding its copper by {d:g} mm")
        out.append(replace(c, shapes=shapes))
    return replace(section, conductors=tuple(out))


def wheeler_limit(section: CrossSection, skin_depth_mm: float) -> Optional[str]:
    """Why Wheeler's rule does not apply to ``section`` at ``skin_depth_mm`` (None when it does): a
    conductor with zero-thickness copper, or a copper part holding no disc of diameter
    :data:`WHEELER_MIN_THICKNESS_PER_DELTA`·δ (module docstring; an erosion by half that diameter)."""
    _check_section(section)
    delta = _positive("skin_depth_mm", skin_depth_mm)
    half = 0.5 * WHEELER_MIN_THICKNESS_PER_DELTA * delta
    for c in section.conductors:
        if any(isinstance(s, SegmentShape) for s in c.shapes):
            return f"conductor {c.name!r} holds zero-thickness copper (a segment), which cannot be receded"
        for part in shapely.get_parts(_copper(c)):
            if shapely.buffer(part, -half).is_empty:
                return (f"conductor {c.name!r} has copper thinner than "
                        f"{WHEELER_MIN_THICKNESS_PER_DELTA:.4g} δ = {2e3 * half:.4g} µm "
                        f"(δ {1e3 * delta:.4g} µm at f_k)")
    return None


# ---- the estimate ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class LossEstimate:
    """The loss of one section the transient does not model, at f_k (module docstring).

    ``f_k_hz`` = 0.35/``t_r_s``; ``temp_c``, ``rho_ohm_m`` (ρ at it), ``skin_depth_m``;
    ``r_dc_ohm_per_m`` (the line's, modelled); ``r_ac_ohm_per_m`` Wheeler's R' (the line's and its
    return's; = R_dc when not estimated), ``r_ac_error_ohm_per_m`` its propagated error (0 when not
    estimated), ``r_ac_estimated`` (False: δ comparable to the copper, see the assumptions),
    ``r_ac_reliable`` (None when not estimated; False: an extraction estimate not reliable or the error
    reaching R'); ``l_h_per_m`` / ``l_receded_h_per_m`` the two finest-mesh L00 in vacuum and their
    estimated errors ``l_error_pct`` / ``l_receded_error_pct`` (None when not estimated); ``z0_ohm`` =
    √(L00/C00), ``c_tand_f_per_m`` = C_tand,00, ``effective_loss_tangent`` = C_tand,00/C00,
    ``extraction_error_pct`` the extraction's estimate for Z0 (``extraction_reliable``); the
    attenuations in Np/m: ``alpha_c_np_per_m`` = max(0, R' − R_dc)/(2 Z0) and its ``_upper`` (R' + its
    error), ``alpha_d_np_per_m`` = ω C_tand Z0/2, ``alpha_u_np_per_m`` = α_c + α_d and its ``_upper``."""
    f_k_hz: float
    t_r_s: float
    temp_c: float
    rho_ohm_m: float
    skin_depth_m: float
    r_dc_ohm_per_m: float
    r_ac_ohm_per_m: float
    r_ac_error_ohm_per_m: float
    r_ac_estimated: bool
    r_ac_reliable: Optional[bool]
    l_h_per_m: Optional[float]
    l_receded_h_per_m: Optional[float]
    l_error_pct: Optional[float]
    l_receded_error_pct: Optional[float]
    z0_ohm: float
    c_tand_f_per_m: float
    effective_loss_tangent: float
    extraction_error_pct: float
    extraction_reliable: bool
    alpha_c_np_per_m: float
    alpha_c_upper_np_per_m: float
    alpha_d_np_per_m: float
    alpha_u_np_per_m: float
    alpha_u_upper_np_per_m: float
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]


def loss_estimate(section: CrossSection, stackup, *, t_r_s: float, temp_c: float,
                  settings: Optional[MeshSettings] = None,
                  control: Optional[ErrorControl] = None) -> LossEstimate:
    """The loss of ``section`` (a :class:`~coppernicus.engine.si.xsection.CrossSection`, the line its first
    signal conductor) that the transient does not model, at f_k = 0.35/``t_r_s`` (module docstring).
    ``stackup``: the board's :class:`~coppernicus.engine.si.stackup.SiStackup` (ρ at ``temp_c`` degC from
    ``copper_resistivity_at``; the dielectrics come with the section); ``settings`` / ``control``: the mesh
    and the error control of every extraction (None: their defaults; the mesh is resolved once, on the
    section, and used for all three extractions: with the dielectrics, and the two vacuum cuts of
    Wheeler's rule).

    Raises ValueError for a non-positive or non-finite ``t_r_s``, a non-finite ``temp_c``, a resistivity
    at ``temp_c`` that is not positive, a line with no copper area, or a line with no reference (no Z0; a
    neighbour with none only makes the extraction's estimate not reliable, said in the warnings);
    the extraction's errors as :func:`~coppernicus.engine.si.xsection_accuracy.extract` raises them."""
    _check_section(section)
    f_k = knee_frequency_hz(t_r_s)
    if not (isinstance(temp_c, numbers.Real) and math.isfinite(temp_c)):
        raise ValueError(f"temp_c must be finite, not {temp_c!r}")
    rho = stackup.copper_resistivity_at(temp_c)
    if not (math.isfinite(rho) and rho > 0):
        raise ValueError(f"the copper resistivity at {temp_c:g} degC is {rho!r} ohm m (not positive): the "
                         "linear temperature model does not reach that temperature")
    omega = 2.0 * math.pi * f_k
    delta = skin_depth_m(rho, f_k)
    r_dc = r_dc_ohm_per_m(section, rho)
    mesh = resolved(section, MeshSettings() if settings is None else settings)

    ext = extract(section, mesh, control)
    if ext.names[0] in ext.no_reference:
        raise ValueError(f"the line {ext.names[0]!r} has no reference: no Z0, no loss estimate")
    l00, c00 = float(ext.l_h_per_m[0, 0]), float(ext.c_f_per_m[0, 0])
    ct00 = float(ext.c_tand_f_per_m[0, 0])
    z0 = math.sqrt(l00 / c00)
    alpha_d = omega * ct00 * z0 / 2.0

    assumptions: List[str] = list(ASSUMPTIONS)
    material = getattr(stackup, "copper_resistivity_ohm_m", None)
    tempco = getattr(stackup, "copper_tempco_per_k", None)
    if material is not None and tempco is not None:
        assumptions.append(f"copper resistivity ρ = ρ20 (1 + α (T − 20 degC)) = {rho:.5g} ohm m at "
                           f"{temp_c:g} degC (ρ20 {material.value:.5g} ohm m from the {material.source}, "
                           f"α {tempco.value:g} /K from the {tempco.source}; citations in the stackup's "
                           "assumptions)")
    warnings: List[str] = []
    if not ext.estimate_reliable:
        warnings.append(f"the extraction's error estimate ({ext.error_estimate_pct:.3g} %) is not reliable: "
                        "Z0 and α_d carry an unknown error")
    limit = wheeler_limit(section, delta * 1e3)
    if limit is not None:
        assumptions.append(f"the conductor loss above DC is not estimated (R' = R_dc): {limit}; Wheeler's "
                           "rule needs δ ≪ the copper (the slab model leaves out less than "
                           f"{SLAB_CROSSOVER_U - 1:.3g} × R_dc there)")
        r_ac, r_err, reliable = r_dc, 0.0, None
        l0 = l1 = e0 = e1 = None
    else:
        vacuum = replace(section, dielectrics=(), coats=())
        x0 = extract(vacuum, mesh, control)
        x1 = extract(receded(vacuum, 0.5 * delta * 1e3), mesh, control)
        l0, l1 = float(x0.levels[-1].l_h_per_m[0, 0]), float(x1.levels[-1].l_h_per_m[0, 0])
        e0, e1 = x0.error_estimate_pct, x1.error_estimate_pct
        r_ac = omega * (l1 - l0)
        r_err = omega * (e0 * l0 + e1 * l1) / 100.0
        resolved_diff = r_err < r_ac
        reliable = x0.estimate_reliable and x1.estimate_reliable and resolved_diff
        if not reliable:
            why = []
            if not (x0.estimate_reliable and x1.estimate_reliable):
                why.append("an extraction's error estimate is not reliable (not a bound)")
            if not resolved_diff:
                why.append(f"the propagated error {r_err:.3g} ohm/m reaches R' itself (L_receded − L is not "
                           "resolved)")
            warnings.append(f"the skin-effect estimate R' {r_ac:.4g} ohm/m is not reliable: "
                            f"{'; '.join(why)}; the warning uses its upper end R' + {r_err:.3g} ohm/m")
    alpha_c = max(0.0, r_ac - r_dc) / (2.0 * z0)
    alpha_c_upper = max(0.0, r_ac + r_err - r_dc) / (2.0 * z0)
    return LossEstimate(
        f_k_hz=f_k, t_r_s=float(t_r_s), temp_c=float(temp_c), rho_ohm_m=rho, skin_depth_m=delta,
        r_dc_ohm_per_m=r_dc, r_ac_ohm_per_m=r_ac, r_ac_error_ohm_per_m=r_err, r_ac_estimated=limit is None,
        r_ac_reliable=reliable, l_h_per_m=l0, l_receded_h_per_m=l1, l_error_pct=e0, l_receded_error_pct=e1,
        z0_ohm=z0, c_tand_f_per_m=ct00, effective_loss_tangent=ct00 / c00,
        extraction_error_pct=ext.error_estimate_pct, extraction_reliable=ext.estimate_reliable,
        alpha_c_np_per_m=alpha_c, alpha_c_upper_np_per_m=alpha_c_upper, alpha_d_np_per_m=alpha_d,
        alpha_u_np_per_m=alpha_c + alpha_d, alpha_u_upper_np_per_m=alpha_c_upper + alpha_d,
        assumptions=tuple(assumptions), warnings=tuple(warnings))


# ---- the channel -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ChannelLoss:
    """The channel's share of the edge amplitude at f_k lost and not modelled (module docstring).

    ``lost_pct`` = 100 (1 − exp(−Σ α_u,k l_k)) and ``lost_upper_pct`` with each R' at its upper end;
    ``conductor_lost_pct`` / ``conductor_lost_upper_pct`` and ``dielectric_lost_pct`` the same for each
    part alone; ``length_mm`` the sections' total; ``threshold_pct`` = waveform_error_pct_of_swing (the
    threshold is that over 100, Q10 ruling (a)); ``warn``: ``lost_upper_pct`` > ``threshold_pct`` (the
    warning is in ``warnings``; never a verdict change); ``not_estimated`` / ``unreliable``: the indices
    of the sections whose R' was not estimated / is not reliable."""
    f_k_hz: float
    t_r_s: float
    length_mm: float
    lost_pct: float
    lost_upper_pct: float
    conductor_lost_pct: float
    conductor_lost_upper_pct: float
    dielectric_lost_pct: float
    threshold_pct: float
    warn: bool
    not_estimated: Tuple[int, ...]
    unreliable: Tuple[int, ...]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]


def _lost_pct(exponent_np: float) -> float:
    return 100.0 * -math.expm1(-exponent_np)


def channel_loss(estimates: Sequence[LossEstimate], lengths_mm: Sequence[float], *,
                 waveform_error_pct_of_swing: float) -> ChannelLoss:
    """A_u = 1 − exp(−Σ α_u,k l_k) over the sections (``estimates`` with their ``lengths_mm``), and the
    accuracy warning when its upper end exceeds ``waveform_error_pct_of_swing`` / 100 (the project's
    option, required: part-2 Q10 ruling (a); module docstring). Raises ValueError for no section,
    mismatched or negative lengths, a non-positive threshold, or estimates at different rise times."""
    estimates = list(estimates)
    lengths = [float(x) for x in lengths_mm]
    pct = _positive("waveform_error_pct_of_swing", waveform_error_pct_of_swing)
    if not estimates:
        raise ValueError("no section: nothing to estimate")
    if len(lengths) != len(estimates):
        raise ValueError(f"lengths_mm has {len(lengths)} entries for {len(estimates)} estimates")
    if not all(math.isfinite(x) and x >= 0 for x in lengths):
        raise ValueError(f"lengths_mm must be finite and >= 0, not {lengths}")
    t_r = estimates[0].t_r_s
    if any(abs(e.t_r_s - t_r) > 1e-12 * t_r for e in estimates):
        raise ValueError("the estimates are at different rise times: one channel has one stimulus knee")
    m = [x * 1e-3 for x in lengths]
    x_c = sum(e.alpha_c_np_per_m * li for e, li in zip(estimates, m))
    x_cu = sum(e.alpha_c_upper_np_per_m * li for e, li in zip(estimates, m))
    x_d = sum(e.alpha_d_np_per_m * li for e, li in zip(estimates, m))
    lost, lost_upper = _lost_pct(x_c + x_d), _lost_pct(x_cu + x_d)
    f_k = estimates[0].f_k_hz
    not_estimated = tuple(k for k, e in enumerate(estimates) if not e.r_ac_estimated)
    unreliable = tuple(k for k, e in enumerate(estimates) if e.r_ac_reliable is False)
    assumptions: List[str] = []
    for e in estimates:
        assumptions += [a for a in e.assumptions if a not in assumptions]
    assumptions += [
        "channel: A_u = 1 − exp(−Σ α_u,k l_k), the share of the edge amplitude at f_k lost in the copper "
        "above DC and in the dielectric, which the transient does not model; warning when its upper end "
        "(each R' plus its error) exceeds waveform_error_pct_of_swing / 100 (part-2 Q10 ruling (a)); never "
        "a verdict change (spec D5 REVISED)",
    ]
    warnings = [f"section {k}: {w}" for k, e in enumerate(estimates) for w in e.warnings]
    if not_estimated:
        warnings.append(f"the conductor loss above DC is not estimated on section(s) {list(not_estimated)} "
                        "(δ comparable to the copper): A_u leaves it out")
    warn = lost_upper > pct
    if warn:
        warnings.append(
            f"about {lost_upper:.2g} % of the edge amplitude at f_k {f_k / 1e6:.4g} MHz is lost in the "
            f"copper and dielectric and is not modelled: results optimistic (estimate {lost:.2g} %, "
            f"{lost_upper:.2g} % with the skin estimate's error; copper above DC {_lost_pct(x_cu):.2g} %, "
            f"dielectric {_lost_pct(x_d):.2g} %, over {sum(lengths):.4g} mm at t_r {t_r * 1e12:.4g} ps; "
            f"threshold {pct:g} %, the waveform error target; verdicts unchanged)")
    return ChannelLoss(
        f_k_hz=f_k, t_r_s=t_r, length_mm=sum(lengths), lost_pct=lost, lost_upper_pct=lost_upper,
        conductor_lost_pct=_lost_pct(x_c), conductor_lost_upper_pct=_lost_pct(x_cu),
        dielectric_lost_pct=_lost_pct(x_d), threshold_pct=pct, warn=warn, not_estimated=not_estimated,
        unreliable=unreliable, assumptions=tuple(assumptions), warnings=tuple(warnings))
