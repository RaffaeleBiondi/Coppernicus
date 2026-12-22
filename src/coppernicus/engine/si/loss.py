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
out is estimated at one frequency, the stimulus knee f_k = 0.35/t_10_90 (spec D5; t_10_90 the 10-90 %
edge; 0.35 ≈ ln 9/(2π) = 0.3497 is the -3 dB bandwidth of a first-order response with that rise time:
t_10_90 = τ ln 9 and f_3dB = 1/(2πτ), derived here), per section. The argument ``t_r_s`` is the 0-100 %
ramp, as every t_r_s of the SI engine (build, extract, solve; ruling E-M10 = V-M11), converted here in
one place: t_10_90 = 0.8·t_r (:data:`EDGE_10_90_PER_RAMP`; exact for a linear ramp, declared for any
other edge shape):

- Skin depth δ = √(ρ/(π f_k μ0)) (copper non-magnetic, μr = 1, declared) and surface resistance
  R_s = ρ/δ = √(π f_k μ0 ρ). Source: D. M. Pozar, Microwave Engineering, 4th ed., Wiley 2012, ch. 1,
  sec. 1.7 "Plane wave propagation in a good conductor", δ_s = √(2/(ωμσ)) and R_s = 1/(σδ_s) = ωμδ_s/2
  (UNVERIFIED: from memory, not checked against the book).
- Conductor: the perturbation (power-loss) method on the extraction's own vacuum solve (Pozar, ch. 2,
  sec. 2.7 "Lossy transmission lines", "The perturbation method for calculating attenuation";
  UNVERIFIED: from memory). A good conductor under a surface current J_s dissipates (R_s/2)|J_s|² per
  unit area, so with the lossless line's fields R' = R_s ∮|J_s|² dl / |I|². For TEM, and for quasi-TEM
  (non-magnetic media: the magnetic field is the vacuum solve's), H = ẑ × E / η0 at a perfect
  conductor, so |J_s| = |H_t| = E_n/η0 = c·ρ_s (ρ_s = ε0 E_n; Pozar, ch. 3, sec. 3.1, TEM waves;
  UNVERIFIED) and I = c·Q: R' = R_s Σ ρ_s² Δl / Q², c cancelling. ρ_s at a mesh node is its vacuum
  residual q (the q = K0·Φ0 that C0 sums: :class:`~coppernicus.engine.si.xsection.SurfaceCharge`, an
  additive accessor of the solver for this estimate) over the surface length l it stands for (half of
  each mesh-boundary edge it ends), so ρ_s² Δl = q²/l. The excitation is a unit charge on the line and
  zero net charge on the other signal conductors (potentials C0⁻¹ e0 on each mesh level): the current
  excitation of L00 = μ0ε0 (C0⁻¹)00, behind Z0 and Wheeler's rule. The return current therefore splits
  across the reference copper as the return charge does: each reference carries −q_ref/Q of the line's
  current, distributed along it as ρ_s (the high-frequency, inductive split, crowding under the line;
  at DC the return spreads by conductance instead, a regime this estimate does not cover); neighbours
  and floating copper carry no net current but their induced surface currents, whose loss R' counts;
  the domain box (an artificial wall at 0 V) is counted as copper with the same R_s and its share is
  reported (:class:`ConductorLoss`; the box ×2 check measures how much R' depends on it). R' is the
  whole circuit's (the line and its returns), R_dc the line's: their difference is what the transient
  leaves out. No solve beyond the extraction: the factor S = Σ q²/l / Q² (1/m) is geometric, R' = R_s·S
  at every f_k and temperature (:class:`SkinFactor`, :func:`skin_factor`), and the cut's extraction
  (:func:`coppernicus.engine.si.extract.extract_cut`) keeps it with its cached result.
- Its value and error: Richardson over the mesh levels with S's declared order, the level floor added,
  plus the truncation from a box ×2 and ×4 check of S under the extractor's tail rules (Task 0.3b's rules
  for C, adapted to S's mesh noise by the lossrobust fix), on one mesh (below, "Box check"). The order
  (derived here):
  at a convex copper corner of angle θ the field fills the angle 2π − θ, ρ_s ~ r^(π/(2π − θ) − 1)
  (square-integrable for θ > 0), and the corner's cell errs by ~h^(θ/(2π − θ)): 1/3 at a rectangle's
  corner, lower at an etched trapezoid's acute base. So S's order range is [p_c, 2], p_c =
  :func:`corner_order` (the sharpest convex copper corner off the box wall; 2 for smooth copper, the P1
  ceiling). S's order is not measured: S sums q² over the boundary nodes, corner singularities included,
  and re-meshing moves it by a few 0.1 % per level, the size of its level changes. Measured for this rule
  (the lossrobust fix): on the SI example's line cut (both boards, with and without masks) a 0.3 % change
  of the size field, or the cut's mirror image, moved the observed order between "not monotone", 0.03,
  0.74, 1.71 and 6.2 and the finest level by up to 0.4 % (the mirror image the 2h level by 0.8 %); on the
  0.3 × 0.035 mm microstrip ±1 % of the size field moved it between 0.26 and 2.75. An observed order is
  reported (``observed_order``), never used:

  - value: the extrapolation with p_c, S = S_h + (S_h − S_2h)/(2^p_c − 1), the lowest order of the range
    (the largest correction; the extractor's declared order, for a measurement that is not one);
  - discretisation error: that correction plus the level floor, the largest change between successive
    levels (``LEVEL_FLOOR_FACTOR`` times it). The correction covers the order: every extrapolation with an
    order in [p_c, 2] lies between S_h and S. The floor stands for the noise, which moves S_h itself, in
    either direction, by up to about a level change, independently of the convergence the correction
    extrapolates, so the two add (the extractor takes the larger of the two for C, whose re-meshing
    noise, ~0.02 %, is far below its level changes). Measured, against S on the size field refined ×8
    (about 1.2 M nodes): with the larger of the two, the interval S ± error of the example's cut before
    its masks missed the refined values of the cut's two images (S within 2625.6..2627.0 1/m) at 8 of
    21 size fields within ±1 %, by up to 0.034 %; with the sum, every interval of the example's cuts
    (both boards, both images) and of the microstrip holds them at all 21. The noise is seen through the
    levels only: three levels that agree by chance understate it (more solves would measure it);
  - reliable (else ``reasons`` and ``warnings`` say why) when: three distinct levels; the extrapolations
    at the ends of the order range, p_c and 2, agree within :data:`ORDER_SPREAD_MAX_SHARE` = 10 % of S
    (the order is not known, so its effect must be small against the accuracy R' needs: follow-up
    ruling 4's 10 % of R', :data:`CROSS_CHECK_MAX_ERROR_SHARE`'s criterion, an R' error that moves the
    warning's conductor part by a tenth of its budget at the threshold; measured at most 4 % on the
    default meshes above, so there the levels, the field refinement and the box decay decide); the field
    region refining (the extractor's MAX_FIELD_EDGE_RATIO); the box changes of S decaying. None of these
    reads the observed order: the mesh noise moves the value and the error, not the verdict.

  Box check (0.6.2). What the box cuts off is a far-field effect of a few 0.1 % of S, and meshing each box
  anew moves S by as much (up to 0.2 % between a cut and its mirror image, through the corners' nodes), so
  separately meshed boxes made the decay ratio d2/d1 noise: 0.155 and 0.6 on the two images of one cut, 2.5
  and 54 on another's. So the box ×4 cut is meshed once, with the walls of the box and of the box ×2 as
  mesh edges, and S is solved in each of the three on that mesh
  (:func:`~coppernicus.engine.si.xsection.solve_vacuum_nested`): the nodes at the copper are the same, and
  their noise cancels in d1 and d2. That mesh is the coarsest level's (4h): a far-field effect needs no
  finer one, and the check takes a third to a quarter of the 2h mesh's time. Measured (23 synthetic cuts,
  4h against 2h): d1 lower by at most 7 % of itself, the ratio d2/d1 within 0.006. The noise
  (tools/bench/si_skin_box_noise.py: five synthetic cuts, the size field ×(1 ∓ 0.3 %) and the mirror
  image): d1 and d2 move by at most 0.0027 % (0.198 % before), and the ratio of every cut above the
  resolved level is 0.29 to 0.31 (a 2-D dipole's is 1/4). The rule and its threshold (0.5) are unchanged,
  so a reference too weak for its tail to decay is refused as before. The check is in vacuum, as S is: the
  dielectric interfaces and the coats are not meshed.

  S is one total over terms that need not converge alike (on the microstrip the line's terms fall with
  refinement, observed order 0.55, and the plane's rise, 1.6): every term is extrapolated with p_c, so
  the terms add up to S, their split indicative. The perfect-conductor ρ_s is integrated into the
  corners, where the true current is bounded within ~δ (a higher-order correction in δ, not modelled).
- Cross-check (``cross_check=True``, two more extractions): Wheeler's incremental-inductance rule (H. A.
  Wheeler, "Formulas for the skin effect", Proc. IRE 30 (9), 1942, pp. 412-424; Pozar, ch. 2, sec. 2.7,
  "The Wheeler incremental inductance rule"; both UNVERIFIED: from memory): a good conductor's surface
  impedance (1 + j)R_s equals that of a perfect conductor whose surface lies δ/2 deeper, so receding
  every copper surface by δ/2 (:func:`receded`: mitre joins; copper on the box wall keeps its wall
  contact) gives R_W = ω_k (L_r − L), L and L_r the extrapolated L00 of the cut and of the receded cut,
  both in vacuum on one size field (no vacuum sliver between a receded trace and its substrate), with
  the error ω_k (e·L + e_r·L_r), e and e_r the two extractions' estimates (in vacuum C = C0: L's own).
  Reported beside the primary only when both estimates are reliable and that error is below
  :data:`CROSS_CHECK_MAX_ERROR_SHARE` = 10 % of R'. Why 10 %: a cross-check is there to catch a gross
  error of the primary (a conductor or the return left out moves R' by tens of per cent: 17 % on the
  coax), which a check of larger error cannot resolve; and 10 % of R' moves the warning's conductor
  part by 10 %, at the threshold a tenth of its budget (spec A3's 1 % of swing). Wheeler's error grows
  as √f_k relative to R' (an absolute ω·e·L against a difference ∝ √f_k): measured 63 % of R' on the
  microstrip at 1 ns, 3 % on the coax at 1 MHz. The two methods agree to first order in δ; their
  difference is second order in δ over the copper's radius of curvature (on a coax (δ/4)(1/a − 1/b)),
  so a disagreement beyond both errors is a warning, not a correction.
- The skin approximation (the perturbation method and Wheeler's rule alike) needs δ ≪ the copper
  thickness. The criterion (derived here): a slab of thickness T with equal fields on both faces (a
  strip between its returns) carries J ∝ cosh(kx), k = (1 + j)/δ (1-D diffusion in a good conductor),
  so its internal impedance per unit width is (ρk/2)·coth(kT/2) and R_ac/R_dc = f(u) =
  Re[(1 + j)u·coth((1 + j)u)] = u (sinh 2u + sin 2u)/(cosh 2u − cos 2u), u = T/(2δ); both methods give
  u (the thick-slab limit: a surface current I/(2w) on each face). f(u) = u first at u*, the root of
  exp(−2u) = sin 2u + cos 2u (u* = 1.1421, :data:`SLAB_CROSSOVER_U`). Below it the slab loses more than
  u says (u even falls below R_dc for u < 1); above it u is an upper estimate within
  :data:`SLAB_MARGIN` (0.37 %: f/u − 1 oscillates with an amplitude ~2√2·e^(−2u)). So the estimate is
  made when every copper part of the cut contains a disc of diameter 2u*·δ
  (:data:`SKIN_MIN_THICKNESS_PER_DELTA` = 2.284 δ; the inscribed-disc test is an erosion); otherwise,
  and for zero-thickness copper (a segment: its two faces are not separated, and a knife edge's
  ρ_s² ~ 1/r is not integrable), R' = R_dc and an assumption says the conductor loss above DC is not
  estimated (in the slab model the line's own excess left out is below (u* − 1)·R_dc = 14 % of R_dc, f
  increasing from 1; the return's resistance at f_k is not bounded). A cut extraction whose skin factor
  could not be computed (:attr:`~coppernicus.engine.si.extract.CutExtraction.skin` None, its reason in
  ``skin_reason``) is not estimated in the same way, with that reason. Either way, and when R' is
  estimated but not reliable (its error is not a bound), the channel's accuracy warning is given, with
  the reason (Step C fix-wave rulings: never quiet; cost: more warnings than needed, never fewer).
  The thickness test covers every conductor, not only the line and its references: a thin neighbour's
  induced currents are not shown to lose less than the thick-copper estimate (for an antisymmetric
  slab current Re[(1+j)u·tanh((1+j)u)]/u peaks at 1.09, near u = π/2), so narrowing the test could
  quieten a warning.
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
  of the edge amplitude at f_k lost and not modelled (:func:`channel_loss`). The warning compares the
  upper end of A_u with the threshold = the project's waveform_error_pct_of_swing / 100 (part-2 Q10
  ruling (a): the same 1 % of swing budget as the timestep, spec A3), every estimate at its error's
  end (follow-up ruling 3): R' plus its error, Z0 low by the extraction's estimate e (α_c ∝ 1/Z0), α_d
  high by 2e (the delay √(L C) within e, and tanδ_eff = C_tand/C, an energy-weighted mean of tanδ, exact
  in one medium, taken within e too): "results optimistic". When a section's R' is not estimated or
  not reliable that upper end is no bound, so the warning is given whatever A_u, with the reason
  (Step C fix-wave rulings, V-M10: never quiet). Never a verdict change (D5 REVISED).

Not modelled, declared: copper surface roughness (it raises the conductor loss above the smooth-copper
value: the estimate is optimistic there), the spread of the edge's spectrum beyond f_k, the frequency
dependence of εr and tanδ (the causal dielectric is the later milestone, D5 REVISED), and the return
path's DC resistance (spec A2).
"""

from __future__ import annotations

import math
import numbers
from dataclasses import dataclass, replace
from typing import Callable, List, Optional, Sequence, Tuple, Union

import numpy as np
import shapely
from scipy.constants import epsilon_0, mu_0
from scipy.optimize import brentq, minimize_scalar
from shapely.geometry.polygon import orient

from coppernicus.engine.si.xsection import (
    ROLE_FLOATING,
    ROLE_SIGNAL,
    TOUCH_MM,
    CrossSection,
    CrossSectionResult,
    MeshSettings,
    PolygonShape,
    SegmentShape,
    VacuumSolve,
    resolved,
    solve_vacuum_nested,
)
from coppernicus.engine.si.xsection_accuracy import (
    BOX_FACTOR,
    LEVEL_FLOOR_FACTOR,
    LEVEL_RATIO,
    MAX_FIELD_EDGE_RATIO,
    ORDER_CEILING,
    ORDER_DECLARED,
    SAME_LEVEL_REL,
    TRUNCATION_DECAY,
    TRUNCATION_RESOLVED_PCT,
    WEAK_REFERENCE_DECAY_RATIO,
    ErrorControl,
    Extraction,
    enlarged,
    extract,
)

#: mm² → m².
_MM2_TO_M2 = 1e-6

#: Declared with every R_dc (spec A2).
R_DC_ASSUMPTION = ("R_dc = ρ(T)/A of the line's copper area in the cut (uniform DC current density; the "
                   "etched shape when the cut is etched); the return path's resistance is neglected "
                   "(spec A2)")

#: The stimulus knee f_k = KNEE_FACTOR / t_10_90 (spec D5, A2).
KNEE_FACTOR = 0.35
#: A linear ramp's 10-90 % time over its 0-100 % time: t_r_s (the 0-100 % ramp, ruling E-M10) to the
#: 10-90 % edge of the knee, converted here only.
EDGE_10_90_PER_RAMP = 0.8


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
#: The skin estimate is made when every copper part contains a disc of this diameter, in skin depths.
SKIN_MIN_THICKNESS_PER_DELTA = 2.0 * SLAB_CROSSOVER_U
#: Wheeler's cross-check is reported only when its error is below this share of R' (module docstring:
#: a gross error of the primary is tens of per cent; 10 % of R' is a tenth of the warning's budget).
CROSS_CHECK_MAX_ERROR_SHARE = 0.10
#: S's extrapolations with the two ends of its order range (the corner order and 2) must agree within
#: this share of S for a reliable estimate (module docstring): the R' accuracy of follow-up ruling 4, the
#: same criterion as :data:`CROSS_CHECK_MAX_ERROR_SHARE` (an R' error moving the warning's conductor part
#: by a tenth of its budget at the threshold).
ORDER_SPREAD_MAX_SHARE = CROSS_CHECK_MAX_ERROR_SHARE
#: Why a skin factor is not reliable (:attr:`SkinFactor.reasons`).
SKIN_TWO_LEVELS = "two_levels"
SKIN_SAME_LEVELS = "same_levels"
SKIN_ORDER_SPREAD = "order_spread"
SKIN_FIELD_NOT_REFINING = "field_not_refining"
SKIN_WEAK_TRUNCATION = "weak_truncation"
SKIN_BOX_UNSOLVED = "box_unsolved"

#: The assumptions of every estimate (numbers per section are in the fields).
ASSUMPTIONS = (
    f"loss estimate at the stimulus knee f_k = {KNEE_FACTOR:g}/t_10_90 only (spec D5; the -3 dB bandwidth of "
    "a first-order edge of 10-90 % rise time t_10_90); the edge's spectrum beyond f_k is not estimated",
    f"t_r is the 0-100 % ramp (ruling E-M10); t_10_90 = {EDGE_10_90_PER_RAMP:g}·t_r, exact for a linear "
    "ramp, declared for any other edge shape",
    "skin depth δ = √(ρ/(π f_k μ0)) and R_s = ρ/δ, copper non-magnetic (Pozar, Microwave Engineering, 4th "
    "ed., ch. 1, sec. 1.7; UNVERIFIED)",
    "conductor loss by the perturbation (power-loss) method on the extraction's vacuum solve: TEM surface "
    "current J_s = c·ρ_s, R' = R_s Σ ρ_s² Δl / Q² over every conductor and the box, ρ_s = q/l the vacuum "
    "residual of a mesh node over its surface length (Pozar ch. 2, sec. 2.7 and ch. 3, sec. 3.1; "
    "UNVERIFIED); R' is the line's and its returns'",
    "excitation: a unit charge on the line, zero net charge on the other signal conductors (L00's); the "
    "return current splits across the reference copper as the vacuum return charge (the high-frequency "
    "split, crowding under the line); neighbours and floating copper carry no net current, their induced "
    "currents' loss is counted; the domain box is counted as copper with the same R_s",
    "R' value and error: Richardson over the mesh levels of S = Σ q²/l / Q² with its declared order, the "
    "sharpest convex copper corner's θ/(2π − θ) (1/3 for a rectangle), the low end of its range [θ/(2π − θ), "
    "2]: the largest correction, covering every order of the range; S's observed order is reported, not "
    "used (S's re-meshing noise is of the size of its level changes, so the observed order is noise); error "
    "= that correction + the largest change between levels (the noise moves the finest level by up to about "
    "a level change, independently of the convergence) + the truncation (S in the box, the box ×2 and the "
    "box ×4, on one mesh); reliable on three distinct "
    "levels whose extrapolations with the range's two ends agree within "
    f"{100 * ORDER_SPREAD_MAX_SHARE:g} % of S (follow-up ruling 4's R' accuracy: a tenth of the warning's "
    "budget), the field region refining and the box changes decaying; corners integrated with the "
    "perfect-conductor field (bounded within ~δ in reality)",
    "flat copper: a round conductor's own curvature correction (δ/(2a) relative for a wire of radius a) is "
    "outside the skin estimate (and Wheeler's rule); PCB cuts are rectangles and trapezoids",
    f"the skin estimate assumes δ ≪ the copper thickness: made when every copper part holds a disc of "
    f"{SKIN_MIN_THICKNESS_PER_DELTA:.4g} δ (the slab whose exact loss first meets the thick-slab value, "
    "derived in engine/si/loss.py), else R' = R_dc",
    "copper surface roughness not modelled (it raises the conductor loss: the estimate is optimistic)",
    "dielectric attenuation α_d = ω_k C_tand Z0 / 2 (low-loss line, G = ω_k C_tand, energy-weighted, "
    "frequency-independent tanδ; Pozar ch. 2, sec. 2.7 and ch. 3, sec. 3.1; UNVERIFIED); Z0 = √(L00/C00) "
    "and C_tand,00 of the line with its neighbours present (extrapolated)",
    "unmodelled attenuation α_u = max(0, R' − R_dc)/(2 Z0) + α_d: the transient uses R_dc only and G = 0 "
    "(spec D5 REVISED); an accuracy estimate, never a verdict change; its upper end takes R' + its error, "
    "Z0 low by the extraction's estimate e and α_d high by 2e (the delay and tanδ_eff each within e)",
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
    """f_k = 0.35 / t_10_90 (spec D5, A2) with t_10_90 = :data:`EDGE_10_90_PER_RAMP`·``t_r_s``, ``t_r_s``
    the 0-100 % ramp (s; the convention of every t_r_s in the SI engine, ruling E-M10)."""
    return KNEE_FACTOR / (EDGE_10_90_PER_RAMP * _positive("t_r_s", t_r_s))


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


def skin_limit(section: CrossSection, skin_depth_mm: float) -> Optional[str]:
    """Why the skin estimate does not apply to ``section`` at ``skin_depth_mm`` (None when it does): a
    conductor with zero-thickness copper, or a copper part holding no disc of diameter
    :data:`SKIN_MIN_THICKNESS_PER_DELTA`·δ (module docstring; an erosion by half that diameter)."""
    _check_section(section)
    delta = _positive("skin_depth_mm", skin_depth_mm)
    half = 0.5 * SKIN_MIN_THICKNESS_PER_DELTA * delta
    for c in section.conductors:
        if any(isinstance(s, SegmentShape) for s in c.shapes):
            return (f"conductor {c.name!r} holds zero-thickness copper (a segment: its two faces are not "
                    "separated and a knife edge's ρ_s² is not integrable)")
        for part in shapely.get_parts(_copper(c)):
            if shapely.buffer(part, -half).is_empty:
                return (f"conductor {c.name!r} has copper thinner than "
                        f"{SKIN_MIN_THICKNESS_PER_DELTA:.4g} δ = {2e3 * half:.4g} µm "
                        f"(δ {1e3 * delta:.4g} µm at f_k)")
    return None


def corner_order(section: CrossSection) -> float:
    """The lowest asymptotic order of S = Σ q²/l / Q² on ``section`` (module docstring): over the convex
    corners of its copper (clipped to the box; a corner within the solver's touch distance of the box
    wall is no corner of the field), θ/(2π − θ) of the sharpest, θ the copper's angle; at most
    :data:`~coppernicus.engine.si.xsection_accuracy.ORDER_CEILING` (2, smooth copper)."""
    _check_section(section)
    b = section.box
    box = shapely.box(b.x0_mm, b.z0_mm, b.x1_mm, b.z1_mm)
    worst = ORDER_CEILING
    for c in section.conductors:
        polys = [shapely.Polygon(s.exterior_mm, list(s.holes_mm)) for s in c.shapes
                 if isinstance(s, PolygonShape)]
        if not polys:
            continue
        for part in shapely.get_parts(shapely.union_all(polys).intersection(box)):
            if part.geom_type != "Polygon" or part.is_empty:
                continue
            part = orient(part, 1.0)        # exterior counter-clockwise, holes clockwise: copper on the left
            for ring in (part.exterior, *part.interiors):
                xy = np.asarray(ring.coords)[:-1]
                d1, d2 = xy - np.roll(xy, 1, axis=0), np.roll(xy, -1, axis=0) - xy
                turn = np.arctan2(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0], np.sum(d1 * d2, axis=1))
                theta = math.pi - turn               # the copper's angle at the vertex
                off_wall = shapely.distance(box.exterior, shapely.points(xy)) > TOUCH_MM
                convex = (theta < math.pi) & off_wall
                if np.any(convex):
                    th = theta[convex]
                    worst = min(worst, float(np.min(th / (2.0 * math.pi - th))))
    return worst


@dataclass(frozen=True)
class CurrentPart:
    """One conductor's part of the line's TEM current (the line first, the box last): ``current_share``
    its share of the line's current (1 for the line; −q/Q of the vacuum solve for the others, the
    return; 0 net on neighbours and floating copper, which still carry induced currents),
    ``factor_per_m`` its Σ q²/l / Q² (1/m; extrapolated with the total's order, which a term's own
    convergence may not share: the split is indicative to about 1 %, module docstring)."""
    name: str
    current_share: float
    factor_per_m: float


@dataclass(frozen=True)
class SkinFactor:
    """S = Σ q²/l / Q² (1/m) of a section's extraction: R' = R_s·S at every f_k (module docstring).

    ``factor_per_m`` extrapolated with ``order`` = ``corner_order``, the declared order (``order_source``
    "declared": S's order is not measured, module docstring); ``observed_order`` the levels' observed
    order, reported only (None: two levels, or levels not monotone and convergent); ``levels_per_m`` per
    mesh level, coarsest first; ``box_base_per_m`` / ``box_per_m`` / ``box_2_per_m`` the box check: S in
    the section's box, the box ×2 and the box ×4, on one mesh of the coarsest level's size field (module
    docstring; when it could not be solved, the 2h level's S and the extraction's own box checks, None: not
    done); ``discretisation_error_pct`` (the Richardson correction plus the level
    floor) + ``truncation_error_pct`` = :attr:`error_pct`; ``order_spread_pct``: how far apart the
    extrapolations with the order range's ends (the corner order and 2) are, % of S; ``reliable``: no
    ``reasons`` (codes ``SKIN_*``: two levels, identical levels, the order spread above
    :data:`ORDER_SPREAD_MAX_SHARE`, a field region that barely refines, box changes that do not decay, a
    box check that could not be solved),
    each said in ``warnings``; ``parts`` per conductor. ``situation_cuts``: 0 for the cut's own factor; else
    an accuracy target's cell's (:mod:`~coppernicus.engine.si.skin_situations`): from that many cuts solved in
    its layer situation, with ``situation_error_pct`` more error."""
    factor_per_m: float
    levels_per_m: Tuple[float, ...]
    box_base_per_m: float
    box_per_m: float
    box_2_per_m: Optional[float]
    order: float
    order_source: str
    observed_order: Optional[float]
    corner_order: float
    discretisation_error_pct: float
    truncation_error_pct: float
    order_spread_pct: float
    reliable: bool
    reasons: Tuple[str, ...]
    parts: Tuple[CurrentPart, ...]
    warnings: Tuple[str, ...]
    situation_error_pct: float = 0.0
    situation_cuts: int = 0

    @property
    def error_pct(self) -> float:
        return self.discretisation_error_pct + self.truncation_error_pct + self.situation_error_pct

    def to_json(self) -> dict:
        d = {k: getattr(self, k) for k in self.__dataclass_fields__}
        d["parts"] = [[p.name, p.current_share, p.factor_per_m] for p in self.parts]
        d["levels_per_m"], d["warnings"] = list(self.levels_per_m), list(self.warnings)
        d["reasons"] = list(self.reasons)
        return d

    @classmethod
    def from_json(cls, d: dict) -> "SkinFactor":
        """The factor of :meth:`to_json`'s dict. A dict of the layout before the lossrobust fix (no
        ``reasons``, no ``order_spread_pct``: a verdict of the old rule) or before 0.6.2 (no
        ``box_base_per_m``: its box changes were taken on separate meshes) raises TypeError, a cache miss
        for the extractor (it solves the cut again)."""
        d = dict(d)
        d["parts"] = tuple(CurrentPart(str(n), float(c), float(f)) for n, c, f in d["parts"])
        d["levels_per_m"], d["warnings"] = tuple(float(x) for x in d["levels_per_m"]), tuple(d["warnings"])
        if "reasons" in d:
            d["reasons"] = tuple(str(r) for r in d["reasons"])
        return cls(**d)


class SkinNotApplicable(ValueError):
    """The skin factor does not apply to this input (a solve without the vacuum surface charge, or
    zero-thickness copper, which has no surface charge density): a property of the section, so an
    extraction without its skin factor may be stored. Any other error from :func:`skin_factor` is
    unexpected (the extractor then does not store the result: a later run computes it again)."""


def _level_factors(result: Union[CrossSectionResult, VacuumSolve]
                   ) -> Tuple[np.ndarray, np.ndarray, Tuple[str, ...], int]:
    """Per conductor of one solve (the box last): Σ q²/l (1/m) and Σ q (C/m) for a unit charge on the
    line (the first signal) and zero net charge on the other signals; the names; the line's index."""
    surf = result.vacuum_surface
    if surf is None:
        raise SkinNotApplicable("the solve carries no vacuum surface charge (xsection.SurfaceCharge)")
    line = surf.excitation_conductor[0]
    if surf.conductor_names[line] != result.names[0]:
        raise ValueError("the surface charge's first excitation is not the line")
    zero = surf.dual_length_mm <= 0.0
    if np.any(zero):
        k = int(surf.owner[np.flatnonzero(zero)[0]])
        raise SkinNotApplicable(f"conductor {surf.conductor_names[k]!r} holds zero-thickness copper: no "
                                "surface charge density (its two faces are not separated)")
    unit = np.zeros(len(result.names))
    unit[0] = 1.0
    q = surf.charge_f_per_m @ np.linalg.solve(np.asarray(result.c0_f_per_m, dtype=float), unit)
    n = len(surf.conductor_names)
    q_k = np.bincount(surf.owner, weights=q, minlength=n)
    s_k = np.bincount(surf.owner, weights=q * q / (surf.dual_length_mm * 1e-3), minlength=n) / q_k[line] ** 2
    return s_k, q_k / q_k[line], surf.conductor_names, line


def _richardson_scalar(values: Sequence[float], *, declared: float):
    """S's extrapolation over its mesh levels (coarsest first), order-free (module docstring): with the
    ``declared`` order (the corner order, the low end of S's range [declared, ORDER_CEILING]). Returns
    (extrapolated, the observed order or None (reported only, never used), the Richardson correction %,
    the level floor %, the order spread % (the extrapolations with the range's two ends), reasons,
    warnings); all % of the extrapolated value except the level changes behind the floor (of the finer
    level of each pair, as the extractor's)."""
    v = [float(x) for x in values]
    changes = tuple(100.0 * abs(v[k + 1] - v[k]) / abs(v[k + 1]) for k in range(len(v) - 1))
    observed: Optional[float] = None
    reasons: List[str] = []
    warnings: List[str] = []
    if any(d <= 100.0 * SAME_LEVEL_REL for d in changes):
        reasons.append(SKIN_SAME_LEVELS)
        warnings.append("mesh levels give the same S (the size field did not refine the mesh where the field "
                        "is): the levels show neither the convergence nor the noise, no reliable error "
                        "estimate")
    elif len(v) == 3:
        d1, d2 = v[1] - v[0], v[2] - v[1]
        if d1 * d2 > 0 and abs(d2) < abs(d1):
            observed = math.log(d1 / d2) / math.log(LEVEL_RATIO)
    else:
        reasons.append(SKIN_TWO_LEVELS)
        warnings.append(f"two mesh levels: one change only, the noise between levels not seen (S "
                        f"extrapolated with the declared order {declared:.3g}, the corner order): no "
                        "reliable error estimate")

    def extrapolated(order: float) -> float:
        return v[-1] + (v[-1] - v[-2]) / (LEVEL_RATIO ** order - 1.0)

    ext = extrapolated(declared)
    spread = 100.0 * abs(extrapolated(ORDER_CEILING) - ext) / abs(ext)
    if spread > 100.0 * ORDER_SPREAD_MAX_SHARE:
        reasons.append(SKIN_ORDER_SPREAD)
        warnings.append(f"S extrapolated with the corner order {declared:.3g} and with {ORDER_CEILING:g}, "
                        f"the ends of its order range, differs by {spread:.3g} % (above "
                        f"{100 * ORDER_SPREAD_MAX_SHARE:g} %, the R' accuracy needed): the mesh is too "
                        "coarse for S, no reliable error estimate")
    floor = LEVEL_FLOOR_FACTOR * max(changes)
    return ext, observed, 100.0 * abs(ext - v[-1]) / abs(ext), floor, spread, reasons, warnings


def _truncation_pct(s_own: float, s_box: float, s_box_2: Optional[float]) -> Tuple[float, Optional[str]]:
    """The extractor's truncation rules on S's box changes (xsection_accuracy.extract): (truncation %, why
    it is not reliable: box changes that do not decay, else None). ``s_own``, ``s_box``, ``s_box_2``: S in the
    section's box, the box ×2 and the box ×4, on one mesh (:func:`_box_check`). Without the box ×4 (only when
    that check could not be solved: the estimate is then not reliable) the dipole tail is assumed."""
    d1 = 100.0 * abs(s_box - s_own) / abs(s_own)
    dipole = 1.0 / (1.0 - BOX_FACTOR ** -TRUNCATION_DECAY)
    if s_box_2 is None:
        return d1 * dipole, None
    d2 = 100.0 * abs(s_box_2 - s_box) / abs(s_box)
    if d1 + d2 <= TRUNCATION_RESOLVED_PCT:
        return d1 + d2 * dipole, None
    ratio = d2 / d1 if d1 > 0.0 else math.inf
    if ratio >= WEAK_REFERENCE_DECAY_RATIO:            # growing (>= 1) or decaying too slowly
        how = "" if ratio >= 1.0 else " fast enough"
        return d1 + d2, (f"the box changes of S do not decay{how} (ratio d2/d1 = {ratio:.3g} per box "
                         f"doubling, at least {WEAK_REFERENCE_DECAY_RATIO:g} gives no estimate; {d1:.3g} %, "
                         f"then {d2:.3g} %): no reliable truncation estimate (the measured changes only)")
    return d1 + d2 / (1.0 - ratio), None


def _line_excited(section: CrossSection) -> CrossSection:
    """``section`` with every signal but the line (the first) floating. S's other signals carry no net charge
    (:func:`_level_factors`), which is what a floating conductor is, so S is the same (to round-off, on the
    same mesh) from one excitation instead of one per signal: on a cut with tens of neighbours the solve
    takes a fraction of the memory."""
    line = next(i for i, c in enumerate(section.conductors) if c.role == ROLE_SIGNAL)
    return replace(section, conductors=tuple(
        replace(c, role=ROLE_FLOATING) if i != line and c.role == ROLE_SIGNAL else c
        for i, c in enumerate(section.conductors)))


def _box_check(section: CrossSection, settings: MeshSettings) -> Tuple[VacuumSolve, VacuumSolve, VacuumSolve]:
    """The vacuum solves of ``section`` (the line excited alone, :func:`_line_excited`) in its own box, in the
    box ×2 and in the box ×4 (the extractor's enlarged cuts), on one mesh with the size field ``settings``
    (module docstring)."""
    big = enlarged(section)
    big_2 = enlarged(big)
    return solve_vacuum_nested(_line_excited(big_2), (section.box, big.box), settings)       # type: ignore[return-value]


def _total(result: Union[CrossSectionResult, VacuumSolve]) -> float:
    return float(np.sum(_level_factors(result)[0]))


def skin_factor(section: CrossSection, extraction: Extraction) -> SkinFactor:
    """S = Σ q²/l / Q² of ``extraction`` (:func:`~coppernicus.engine.si.xsection_accuracy.extract` of
    ``section``) from its mesh levels' vacuum surface charge, with its error (module docstring: the declared
    corner order, the level floor added, the verdict independent of the observed order). One mesh and three
    vacuum solves, for the box check; when they fail, the factor is not reliable
    (:data:`SKIN_BOX_UNSOLVED`) and its truncation is the extraction's own box changes'. Raises ValueError
    for zero-thickness copper or solves without the surface charge."""
    levels = extraction.levels
    per = [_level_factors(r) for r in levels]
    unsolved = None
    try:
        boxes = tuple(_total(r) for r in _box_check(section, levels[0].settings))
    except (ValueError, RuntimeError) as err:
        unsolved = str(err)
        boxes = (float(np.sum(per[-2][0])), _total(extraction.box_check),
                 None if extraction.box_check_2 is None else _total(extraction.box_check_2))
    return _skin_factor(section, per, (levels[-2].mesh.field_edge_mm, levels[-1].mesh.field_edge_mm), boxes,
                        unsolved)


def skin_factor_of_section(section: CrossSection, settings: Optional[MeshSettings] = None,
                           control: Optional[ErrorControl] = None) -> SkinFactor:
    """S of ``section`` from its vacuum field alone, no extraction: the mesh levels of ``control`` (the
    extractor's: ``settings``, resolved, is the finest) and the box check, all without the dielectrics and
    the coats, which S does not depend on, so on fewer nodes than an extraction's. The coarsest level is
    the box check's solve in the section's own box. The same value and error rules as :func:`skin_factor`; the
    two differ by the re-meshing noise their errors carry. Raises :class:`SkinNotApplicable` for
    zero-thickness copper, else as :func:`~coppernicus.engine.si.xsection.solve_vacuum_nested`."""
    _check_section(section)
    if any(isinstance(s, SegmentShape) for c in section.conductors for s in c.shapes):
        raise SkinNotApplicable("the section holds zero-thickness copper: no surface charge density")
    control = ErrorControl() if control is None else control
    fine = resolved(section, MeshSettings() if settings is None else settings)
    base, *larger = _box_check(section, fine.refined(LEVEL_RATIO ** -(control.levels - 1)))
    alone = _line_excited(section)
    levels = [base, *(solve_vacuum_nested(alone, (), fine.refined(LEVEL_RATIO ** -k))[0]
                      for k in range(control.levels - 2, -1, -1))]
    per = [_level_factors(r) for r in levels]
    return _skin_factor(section, per, (levels[-2].field_edge_mm, levels[-1].field_edge_mm),
                        (float(np.sum(per[0][0])), *(_total(r) for r in larger)), None)


def quick_skin_factor_of_section(section: CrossSection, settings: Optional[MeshSettings] = None,
                                 control: Optional[ErrorControl] = None) -> Tuple[float, float]:
    """(S in 1/m, the line's inductance per metre in H/m) of ``section`` on the coarsest mesh level alone: the
    first of :func:`skin_factor_of_section`'s ``levels_per_m``, with no error estimate. Raises as there."""
    _check_section(section)
    if any(isinstance(s, SegmentShape) for c in section.conductors for s in c.shapes):
        raise SkinNotApplicable("the section holds zero-thickness copper: no surface charge density")
    control = ErrorControl() if control is None else control
    fine = resolved(section, MeshSettings() if settings is None else settings)
    r = solve_vacuum_nested(_line_excited(section), (), fine.refined(LEVEL_RATIO ** -(control.levels - 1)))[0]
    return _total(r), mu_0 * epsilon_0 / float(r.c0_f_per_m[0, 0])


def _skin_factor(section: CrossSection, per: Sequence[tuple], edges: Tuple[Optional[float], Optional[float]],
                 boxes: Tuple[float, float, Optional[float]], unsolved: Optional[str]) -> SkinFactor:
    """The factor from its mesh levels' :func:`_level_factors` (coarsest first), the two finest levels'
    field edges and S in the box, the box ×2 and the box ×4 (``unsolved``: why these are not one mesh's)."""
    names, line = per[-1][2], per[-1][3]
    totals = [float(np.sum(f[0])) for f in per]
    p_c = corner_order(section)
    ext, observed, corr, floor, spread, reasons, warnings = _richardson_scalar(totals, declared=p_c)
    fine, coarse = per[-1][0], per[-2][0]
    parts_s = fine + (fine - coarse) / (LEVEL_RATIO ** p_c - 1.0)
    if None not in edges and edges[1] / edges[0] > MAX_FIELD_EDGE_RATIO:      # type: ignore[operator]
        reasons.append(SKIN_FIELD_NOT_REFINING)
        warnings.append(f"the mesh where the field is barely refines (field-energy-weighted edge "
                        f"{edges[0]:.4g} → {edges[1]:.4g} mm): the level changes are re-meshing, not "
                        "convergence, no reliable error estimate")
    s_own, s_box, s_box_2 = boxes
    trunc, weak = _truncation_pct(s_own, s_box, s_box_2)
    trunc *= s_own / float(ext)                       # % of the box check's mesh's S -> % of the factor
    if unsolved is not None:
        reasons.append(SKIN_BOX_UNSOLVED)
        warnings.append(f"the box check of S could not be solved on one mesh ({unsolved}): whether its box "
                        "changes decay is not known, no reliable truncation estimate")
    elif weak is not None:
        reasons.append(SKIN_WEAK_TRUNCATION)
        warnings.append(weak)
    order_of = [line] + [k for k in range(len(names)) if k != line]
    shares = per[-1][1]
    parts = tuple(CurrentPart(names[k], 1.0 if k == line else float(-shares[k]), float(parts_s[k]))
                  for k in order_of)
    return SkinFactor(factor_per_m=float(ext), levels_per_m=tuple(totals), box_base_per_m=s_own,
                      box_per_m=s_box, box_2_per_m=s_box_2, order=float(p_c), order_source=ORDER_DECLARED,
                      observed_order=None if observed is None else float(observed), corner_order=p_c,
                      discretisation_error_pct=float(corr + floor), truncation_error_pct=float(trunc),
                      order_spread_pct=float(spread), reliable=not reasons, reasons=tuple(reasons),
                      parts=parts, warnings=tuple(warnings))


# ---- the estimate ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ConductorLoss:
    """One conductor's part of R' (the line first, the box last): ``current_share`` its share of the
    line's current (:class:`CurrentPart`), ``r_ohm_per_m`` its term R_s·Σ q²/l / Q² (ohm/m)."""
    name: str
    current_share: float
    r_ohm_per_m: float


@dataclass(frozen=True)
class LossEstimate:
    """The loss of one section the transient does not model, at f_k (module docstring).

    ``f_k_hz`` = 0.35/(0.8·``t_r_s``), ``t_r_s`` the 0-100 % ramp (:attr:`edge_10_90_s` its 10-90 %
    edge); ``r_ac_reason``: why R' is not estimated or not reliable (None when it is both; the channel
    then warns, :func:`channel_loss`); ``temp_c``, ``rho_ohm_m`` (ρ at it), ``skin_depth_m``,
    ``surface_resistance_ohm`` (R_s = ρ/δ); ``r_dc_ohm_per_m`` (the line's, modelled);
    ``r_ac_ohm_per_m`` the perturbational R' (the line's and its returns'; = R_dc when not estimated),
    ``r_ac_error_ohm_per_m`` its estimated error (0 when not estimated), ``r_ac_estimated`` (False: δ
    comparable to the copper, see the assumptions), ``r_ac_reliable`` (None when not estimated; False:
    the error estimate is not a bound, see the warnings); ``r_ac_line_ohm_per_m`` /
    ``r_ac_return_ohm_per_m`` the line's own term and the rest's, ``current_split`` per conductor,
    ``skin`` the geometric factor with its error (None / () when not estimated);
    ``wheeler_r_ohm_per_m`` / ``wheeler_error_ohm_per_m`` Wheeler's cross-check, None unless run and
    reported (its error below :data:`CROSS_CHECK_MAX_ERROR_SHARE` of R'); ``z0_ohm`` = √(L00/C00),
    ``c_tand_f_per_m`` = C_tand,00, ``effective_loss_tangent`` = C_tand,00/C00, ``extraction_error_pct``
    the extraction's estimate for Z0 and the delay (``extraction_reliable``); the attenuations in Np/m:
    ``alpha_c_np_per_m`` = max(0, R' − R_dc)/(2 Z0), ``alpha_d_np_per_m`` = ω C_tand Z0/2,
    ``alpha_u_np_per_m`` their sum, and each ``_upper`` (every estimate at its error's end)."""
    f_k_hz: float
    t_r_s: float
    temp_c: float
    rho_ohm_m: float
    skin_depth_m: float
    surface_resistance_ohm: float
    r_dc_ohm_per_m: float
    r_ac_ohm_per_m: float
    r_ac_error_ohm_per_m: float
    r_ac_estimated: bool
    r_ac_reliable: Optional[bool]
    r_ac_line_ohm_per_m: Optional[float]
    r_ac_return_ohm_per_m: Optional[float]
    current_split: Tuple[ConductorLoss, ...]
    skin: Optional[SkinFactor]
    wheeler_r_ohm_per_m: Optional[float]
    wheeler_error_ohm_per_m: Optional[float]
    z0_ohm: float
    c_tand_f_per_m: float
    effective_loss_tangent: float
    extraction_error_pct: float
    extraction_reliable: bool
    alpha_c_np_per_m: float
    alpha_c_upper_np_per_m: float
    alpha_d_np_per_m: float
    alpha_d_upper_np_per_m: float
    alpha_u_np_per_m: float
    alpha_u_upper_np_per_m: float
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]
    r_ac_reason: Optional[str] = None

    @property
    def edge_10_90_s(self) -> float:
        """The 10-90 % edge the knee is taken from: :data:`EDGE_10_90_PER_RAMP`·``t_r_s`` (s)."""
        return EDGE_10_90_PER_RAMP * self.t_r_s


SkinSource = Callable[[], Tuple[Optional[SkinFactor], Optional[str]]]


def _source(section: CrossSection, extraction, settings: Optional[MeshSettings],
            control: Optional[ErrorControl]) -> Tuple[object, bool, float, bool, SkinSource]:
    """(the extraction, the line has no reference, the extraction's estimate %, reliable, the skin factor
    on demand as (factor, None) or (None, why it is missing)) from ``extraction``: None (extract
    ``section`` once), an :class:`~coppernicus.engine.si.xsection_accuracy.Extraction` or a
    :class:`~coppernicus.engine.si.extract.CutExtraction` of ``section`` (whose skin factor may be
    missing: its ``skin_reason`` says why, M1 fix-wave FA-2)."""
    from coppernicus.engine.si.extract import CutExtraction  # extract imports this module

    if extraction is None:
        extraction = extract(section, resolved(section, MeshSettings() if settings is None else settings),
                             control)
    signals = tuple(c.name for c in section.conductors if c.role == ROLE_SIGNAL)
    if isinstance(extraction, Extraction):
        ext = extraction
        line_no_ref = ext.names[0] in ext.no_reference
        estimate, reliable = float(ext.error_estimate_pct), bool(ext.estimate_reliable)

        def skin() -> Tuple[Optional[SkinFactor], Optional[str]]:
            return skin_factor(section, ext), None
    elif isinstance(extraction, CutExtraction):
        cut = extraction
        line_no_ref = bool(cut.no_reference)
        estimate, reliable = float(cut.estimate_pct), bool(cut.estimate_reliable)

        def skin() -> Tuple[Optional[SkinFactor], Optional[str]]:
            if cut.skin is None:
                why = getattr(cut, "skin_reason", None) or "no reason recorded"
                return None, f"the cut's extraction carries no skin factor ({why})"
            return cut.skin, None
    else:
        raise ValueError(f"extraction must be an xsection_accuracy.Extraction or an extract.CutExtraction of "
                         f"the section, not {type(extraction).__name__}")
    if tuple(extraction.names) != signals:
        raise ValueError(f"the extraction's signal conductors {tuple(extraction.names)} are not the "
                         f"section's {signals}: not this section's extraction")
    return extraction, line_no_ref, estimate, reliable, skin


def _wheeler(section: CrossSection, omega: float, delta_mm: float, settings: Optional[MeshSettings],
             control: Optional[ErrorControl]) -> Tuple[float, float, bool]:
    """Wheeler's R_W = ω (L_r − L) of the extrapolated L00 in vacuum, its error ω (e L + e_r L_r), and
    whether both extractions' estimates are reliable (module docstring; two extractions)."""
    mesh = resolved(section, MeshSettings() if settings is None else settings)
    vacuum = replace(section, dielectrics=(), coats=())
    x0 = extract(vacuum, mesh, control)
    x1 = extract(receded(vacuum, 0.5 * delta_mm), mesh, control)
    l0, l1 = float(x0.l_h_per_m[0, 0]), float(x1.l_h_per_m[0, 0])
    err = omega * (x0.error_estimate_pct * l0 + x1.error_estimate_pct * l1) / 100.0
    return omega * (l1 - l0), err, bool(x0.estimate_reliable and x1.estimate_reliable)


def loss_estimate(section: CrossSection, stackup, *, t_r_s: float, temp_c: float, extraction=None,
                  settings: Optional[MeshSettings] = None, control: Optional[ErrorControl] = None,
                  cross_check: bool = False) -> LossEstimate:
    """The loss of ``section`` (a :class:`~coppernicus.engine.si.xsection.CrossSection`, the line its first
    signal conductor) that the transient does not model, at f_k = 0.35/(0.8·``t_r_s``), ``t_r_s`` the 0-100 %
    ramp (module docstring).
    ``stackup``: the board's :class:`~coppernicus.engine.si.stackup.SiStackup` (ρ at ``temp_c`` degC from
    ``copper_resistivity_at``; the dielectrics come with the section). ``extraction``: the section's
    extraction, reused (no solve): an :class:`~coppernicus.engine.si.xsection_accuracy.Extraction`, or
    the cut's :class:`~coppernicus.engine.si.extract.CutExtraction` (``section`` then
    ``extract.cut_cross_section(cut, settings).section``); None: the section is extracted once with
    ``settings`` / ``control`` (None: their defaults). ``cross_check``: also run Wheeler's rule (two
    more extractions in vacuum, on ``settings`` / ``control``; pass the extractor's), reported only
    when its error is below :data:`CROSS_CHECK_MAX_ERROR_SHARE` of R'.

    Raises ValueError for a non-positive or non-finite ``t_r_s``, a non-finite ``temp_c``, a resistivity
    at ``temp_c`` that is not positive, a line with no copper area, a line with no reference (no Z0; a
    neighbour with none only makes the extraction's estimate not reliable, said in the warnings), or an
    ``extraction`` that is not one of this section's; the extraction's errors as
    :func:`~coppernicus.engine.si.xsection_accuracy.extract` raises them."""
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
    rs = rho / delta
    r_dc = r_dc_ohm_per_m(section, rho)

    ext, line_no_ref, e_pct, ext_reliable, skin_of = _source(section, extraction, settings, control)
    if line_no_ref:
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
    if not ext_reliable:
        warnings.append(f"the extraction's error estimate ({e_pct:.3g} %) is not reliable: Z0 and α_d carry "
                        "an unknown error")
    limit = skin_limit(section, delta * 1e3)
    skin: Optional[SkinFactor] = None
    missing: Optional[str] = None
    if limit is None:
        skin, missing = skin_of()
    split: Tuple[ConductorLoss, ...] = ()
    r_line = r_return = w_r = w_err = None
    r_ac_reason: Optional[str] = None
    if limit is not None:
        r_ac_reason = limit
        assumptions.append(f"the conductor loss above DC is not estimated (R' = R_dc): {limit}; the skin "
                           "estimate needs δ ≪ the copper (the slab model leaves out less than "
                           f"{SLAB_CROSSOVER_U - 1:.3g} × R_dc of the line's own resistance there)")
    elif skin is None:
        r_ac_reason = missing
        assumptions.append(f"the conductor loss above DC is not estimated (R' = R_dc): {missing}")
    if skin is None:
        warnings.append(f"the conductor loss above DC is not estimated ({r_ac_reason}): A_u leaves it out, "
                        "so the channel's accuracy warning is given whatever A_u")
        r_ac, r_err, reliable = r_dc, 0.0, None
    else:
        r_ac = rs * skin.factor_per_m
        r_err = r_ac * skin.error_pct / 100.0
        split = tuple(ConductorLoss(p.name, p.current_share, rs * p.factor_per_m) for p in skin.parts)
        r_line = split[0].r_ohm_per_m
        r_return = rs * sum(p.factor_per_m for p in skin.parts[1:])
        reliable = skin.reliable and r_err < r_ac
        observed = ("none (levels not monotone and convergent, or two)" if skin.observed_order is None
                    else f"{skin.observed_order:.3g}")
        levels = ", ".join(f"{x:.6g}" for x in skin.levels_per_m)
        tail = ("" if skin.box_2_per_m is not None else
                f"; no box ×{BOX_FACTOR ** 2:g} check (the extraction's own box change at its noise level): "
                "a dipole tail assumed")
        assumptions.append(
            f"R' = R_s·S, S {skin.factor_per_m:.6g} 1/m (mesh levels {levels}; extrapolated with the corner "
            f"order {skin.order:.3g} ({skin.order_source}); the order range's ends give S "
            f"{skin.order_spread_pct:.3g} % apart; order observed {observed}, reported only); error "
            f"{skin.error_pct:.3g} % (discretisation {skin.discretisation_error_pct:.3g} %: the Richardson "
            f"correction plus the largest level change; truncation {skin.truncation_error_pct:.3g} %{tail}"
            + (f"; {skin.situation_error_pct:.3g} % for the cell's cuts, scaled from {skin.situation_cuts} "
               "solved in its layer situation" if skin.situation_cuts else "") + ")")
        assumptions.append("current split (share of the line's current, R' term): " + "; ".join(
            f"{p.name} {p.current_share:.4g}, {p.r_ohm_per_m:.4g} ohm/m" for p in split))
        if not reliable:
            why = list(skin.warnings) or ["the error reaches R' itself"]
            r_ac_reason = "; ".join(why)
            warnings.append(f"the skin estimate R' {r_ac:.4g} ohm/m is not reliable ({r_ac_reason}): A_u "
                            f"uses its upper end R' + {r_err:.3g} ohm/m, which is no bound, so the channel's "
                            "accuracy warning is given whatever A_u")
        if cross_check:
            w, err_w, rel_w = _wheeler(section, omega, delta * 1e3, settings, control)
            share = err_w / r_ac
            if rel_w and share < CROSS_CHECK_MAX_ERROR_SHARE:
                w_r, w_err = w, err_w
                assumptions.append(f"Wheeler's cross-check reported: R_W {w:.4g} ± {err_w:.3g} ohm/m (its "
                                   f"error {100 * share:.3g} % of R', below "
                                   f"{100 * CROSS_CHECK_MAX_ERROR_SHARE:g} %)")
                if abs(w - r_ac) > err_w + r_err:
                    warnings.append(f"Wheeler's cross-check R_W {w:.4g} ohm/m differs from R' {r_ac:.4g} "
                                    f"by more than both errors ({err_w:.3g} + {r_err:.3g}): the methods "
                                    "agree to first order in δ only (their difference is second order, δ "
                                    "over the copper's radius of curvature or thickness), or one is off")
            else:
                why = (f"its error {err_w:.3g} ohm/m is {100 * share:.3g} % of R' (above "
                       f"{100 * CROSS_CHECK_MAX_ERROR_SHARE:g} %)" if rel_w else
                       f"its extractions' estimates are not reliable (error {100 * share:.3g} % of R')")
                assumptions.append(f"Wheeler's cross-check not reported: {why}")
        else:
            assumptions.append("Wheeler's cross-check not run (cross_check=False)")
    k = 1.0 - e_pct / 100.0
    excess = max(0.0, r_ac + r_err - r_dc)
    alpha_c = max(0.0, r_ac - r_dc) / (2.0 * z0)
    alpha_c_upper = excess / (2.0 * z0 * k) if k > 0 else (math.inf if excess > 0 else 0.0)
    alpha_d_upper = alpha_d * (1.0 + 2.0 * e_pct / 100.0)
    return LossEstimate(
        f_k_hz=f_k, t_r_s=float(t_r_s), temp_c=float(temp_c), rho_ohm_m=rho, skin_depth_m=delta,
        surface_resistance_ohm=rs, r_dc_ohm_per_m=r_dc, r_ac_ohm_per_m=r_ac, r_ac_error_ohm_per_m=r_err,
        r_ac_estimated=skin is not None, r_ac_reliable=reliable, r_ac_line_ohm_per_m=r_line,
        r_ac_return_ohm_per_m=r_return, current_split=split, skin=skin, wheeler_r_ohm_per_m=w_r,
        wheeler_error_ohm_per_m=w_err, z0_ohm=z0, c_tand_f_per_m=ct00, effective_loss_tangent=ct00 / c00,
        extraction_error_pct=e_pct, extraction_reliable=ext_reliable,
        alpha_c_np_per_m=alpha_c, alpha_c_upper_np_per_m=alpha_c_upper, alpha_d_np_per_m=alpha_d,
        alpha_d_upper_np_per_m=alpha_d_upper, alpha_u_np_per_m=alpha_c + alpha_d,
        alpha_u_upper_np_per_m=alpha_c_upper + alpha_d_upper,
        assumptions=tuple(assumptions), warnings=tuple(warnings), r_ac_reason=r_ac_reason)


# ---- the channel -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ChannelLoss:
    """The channel's share of the edge amplitude at f_k lost and not modelled (module docstring).

    ``lost_pct`` = 100 (1 − exp(−Σ α_u,k l_k)) and ``lost_upper_pct`` with every estimate at its error's
    end (follow-up ruling 3); ``conductor_lost_pct`` / ``conductor_lost_upper_pct`` and
    ``dielectric_lost_pct`` / ``dielectric_lost_upper_pct`` the same for each part alone;
    ``length_mm`` the sections' total; ``threshold_pct`` = waveform_error_pct_of_swing (the
    threshold is that over 100, Q10 ruling (a)); ``warn``: ``lost_upper_pct`` > ``threshold_pct``, or a
    section whose R' was not estimated or is not reliable (``lost_upper_pct`` is then no bound; Step C
    fix-wave rulings: never quiet; the warning and its reason are in ``warnings``; never a verdict
    change); ``not_estimated`` / ``unreliable``: the indices of those sections."""
    f_k_hz: float
    t_r_s: float
    length_mm: float
    lost_pct: float
    lost_upper_pct: float
    conductor_lost_pct: float
    conductor_lost_upper_pct: float
    dielectric_lost_pct: float
    dielectric_lost_upper_pct: float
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
    option, required: part-2 Q10 ruling (a); module docstring), or when a section's R' is not estimated
    or not reliable (its upper end then no bound), with the reason. Raises ValueError for no section,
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
    x_du = sum(e.alpha_d_upper_np_per_m * li for e, li in zip(estimates, m))
    lost, lost_upper = _lost_pct(x_c + x_d), _lost_pct(x_cu + x_du)
    f_k = estimates[0].f_k_hz
    not_estimated = tuple(k for k, e in enumerate(estimates) if not e.r_ac_estimated)
    unreliable = tuple(k for k, e in enumerate(estimates) if e.r_ac_reliable is False)
    assumptions: List[str] = []
    for e in estimates:
        assumptions += [a for a in e.assumptions if a not in assumptions]
    assumptions += [
        "channel: A_u = 1 − exp(−Σ α_u,k l_k), the share of the edge amplitude at f_k lost in the copper "
        "above DC and in the dielectric, which the transient does not model; warning when its upper end "
        "(every estimate at its error's end: R' + its error, Z0 low and α_d high by the extraction's "
        "estimates) exceeds waveform_error_pct_of_swing / 100 (part-2 Q10 ruling (a)), and whenever a "
        "section's conductor loss above DC is not estimated or not reliable (no bound then); never a verdict "
        "change (spec D5 REVISED)",
    ]
    warnings = [f"section {k}: {w}" for k, e in enumerate(estimates) for w in e.warnings]
    if not_estimated:
        why = "; ".join(f"{k}: {estimates[k].r_ac_reason}" for k in not_estimated)
        warnings.append(f"the conductor loss above DC is not estimated on section(s) {list(not_estimated)} "
                        f"({why}): A_u leaves it out, so its upper end is no bound")
    if unreliable:
        why = "; ".join(f"{k}: {estimates[k].r_ac_reason}" for k in unreliable)
        warnings.append(f"the skin estimate is not reliable on section(s) {list(unreliable)} ({why}): A_u's "
                        "upper end is no bound")
    unbounded = bool(not_estimated or unreliable)
    warn = lost_upper > pct or unbounded
    if warn and lost_upper <= pct:
        warnings.append(
            f"A_u's upper end {lost_upper:.2g} % at f_k {f_k / 1e6:.4g} MHz is below the threshold {pct:g} % "
            "but is no bound (the conductor loss above DC not estimated or not reliable on a section, said "
            "above): the accuracy warning is given, results may be optimistic (Step C fix-wave rulings: "
            "never quiet; verdicts unchanged)")
    elif warn:
        warnings.append(
            f"about {lost_upper:.2g} % of the edge amplitude at f_k {f_k / 1e6:.4g} MHz is lost in the "
            f"copper and dielectric and is not modelled: results optimistic (estimate {lost:.2g} %, "
            f"{lost_upper:.2g} % with the estimates' errors; copper above DC {_lost_pct(x_cu):.2g} %, "
            f"dielectric {_lost_pct(x_du):.2g} %, over {sum(lengths):.4g} mm at t_r {t_r * 1e12:.4g} ps; "
            f"threshold {pct:g} %, the waveform error target; verdicts unchanged)")
    return ChannelLoss(
        f_k_hz=f_k, t_r_s=t_r, length_mm=sum(lengths), lost_pct=lost, lost_upper_pct=lost_upper,
        conductor_lost_pct=_lost_pct(x_c), conductor_lost_upper_pct=_lost_pct(x_cu),
        dielectric_lost_pct=_lost_pct(x_d), dielectric_lost_upper_pct=_lost_pct(x_du), threshold_pct=pct,
        warn=warn, not_estimated=not_estimated,
        unreliable=unreliable, assumptions=tuple(assumptions), warnings=tuple(warnings))
