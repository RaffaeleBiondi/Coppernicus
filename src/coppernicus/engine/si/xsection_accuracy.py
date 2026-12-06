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
  (the sum of the self-capacitances: each an energy, monotone), floored at 0.5 and clipped at the P1
  ceiling 2 (never raised to the P1 range: a lower order is a larger correction); then, element by
  element, v = v(h) + (v(h) − v(2h)) / (2^p − 1). C and C0 each get their own order; C_tand takes C's
  (it is the same field energy, weighted by tanδ: a homogeneous C_tand = tanδ·C stays exact). Levels
  not monotone and convergent, identical levels, or two levels only: the declared order on the two
  finest, and the result says which. L = μ0ε0·C0⁻¹ of the extrapolated C0.
- What the estimate bounds: the impedance Z0 = √(L/C) = 1/(c0·√(C·C0)) and the delay √(L·C) =
  √(C/C0)/c0 of every mode. A mode's C and C0 are vᵀCv and vᵀC0v (v its excitation vector), so if
  every vᵀCv is known within δC and every vᵀC0v within δC0 (relative), Z0 and the delay are known
  within ½(δC + δC0) to first order. δ of a matrix change ΔC is the largest |vᵀΔCv| / vᵀCv over every
  v: the largest |generalized eigenvalue| of ΔC against C, which covers every mode of a coupled group
  (even and odd alike). C and L on their own can err by up to δC and δC0, reported separately.
- Discretisation error: ½(δC + δC0) of the Richardson corrections, finest mesh → extrapolated: the
  finest mesh's estimated error, in the asymptotic range an upper estimate of the extrapolated values'
  error (conservative). A matrix whose order was not measured (two levels, identical or non-monotone
  levels) or was measured and clipped (at 0.5 or 2) contributes instead the larger of its correction
  and its largest change between successive levels, d (the level floor, safety factor 1; Task 0.3b
  review ruling (b), narrowed to those cases): there the correction rests on an order the levels do not
  confirm. A measured, unclipped order keeps the Richardson correction (the floor would be about
  2^p·(2^p − 1) times it).
- Reliability: the estimate is reliable only when both orders were measured on three distinct levels
  and are not below the floor 0.5, and the reference is not weak. Otherwise (two levels; levels not
  monotone and convergent; identical levels, i.e. a size field that does not refine the mesh where the
  field is; a finest pair of levels whose mesh where the field is barely refines, i.e. the
  field-energy-weighted edge (``MeshStats.field_edge_mm``) shrinks by less than 1/√2, so the "order" is
  re-meshing noise; an order below 0.5; a weak reference; a conductor with no reference) the value
  shown is not a bound (a floored discretisation part may be far above the true error, a weak
  reference's truncation part below it), the result is never "within target", and a warning says
  why. An untrusted order also takes the level floor (below).
- Refinement where the field is (Task 0.3b re-reviews 1 N1, 2 NB1): ``MeshStats.field_edge_mm`` is each
  triangle's longest edge weighted by its share of the field energy, so it follows the elements that
  carry the capacitance. A ×2 finer size field halves it (0.495-0.517 on the default cuts); the trust
  threshold 1/√2 is the geometric mean of no refinement (1) and that halving (0.5). Measured: the N1
  mesh (V1 In5 SE, h_near 0.005, grading 0.6: a thin slab in the gap held by the geometry) 0.851, not
  trusted; the NB1 cuts (thin full-width mask or substrate bands, whose nodes far from the field never
  refine and keep the node growth below ×2) 0.50-0.51, trusted. A node count fails NB1; the conductor-
  boundary edges fail N1 (they halve there too: mean ratio 0.40), so neither is used.
- Domain check: the box clearance to the signal copper doubled on every side; reference copper and
  dielectric bands reaching the box wall are continued straight to the new wall (the cut already
  assumes they continue beyond the box: the 0 V wall stands in for them), bands outside the box are
  dropped; copper held at 0 V because the coupling window cuts it (named :data:`HELD_PREFIX`…, the
  extractor's neighbour or floating copper at the window's largest size) is no such plane: it keeps its
  drawn extent and does not count as a reference reaching a side wall (M1 review A, M6); solved on the
  2h level's resolved settings, the base box at 2h being one of the levels (h_far fixed, so only the
  domain changes). Not the coarsest level: there the two meshes' different node layouts near the copper
  changed C by up to ~0.1 % (a T = 0 microstrip, 12 mm clearance: +0.09 % against −0.005 % at h), at 2h
  by ~0.02 %. Copper drawn beyond the old box keeps its drawn extent. The
  box delta δ1 is ½(δC + δC0) of the change. When δ1 is at the noise level (≤ 0.05 %, a fixed threshold
  independent of the target), the truncation error is δ1 / (1 − 2^-2) (dipole decay: E(R) − E(2R) =
  ¾·E(R)). Above it, the far field is measured instead of assumed (Task 0.3b review I2 and re-review R1
  rulings): a second doubling gives δ2 and the decay ratio
  r = δ2/δ1, and the truncation error of the returned (original-box) values is δ1 + δ2 + the geometric
  tail δ2·r/(1 − r) = δ1 + δ2/(1 − r) (r = ¼, a dipole: 4/3·δ1 as above). r ≥ ½, slower than the R^-1
  of a half-plane edge: a weak reference (a plane that does not reach the walls, an island: the field
  returning to infinity decays as 1/ln R): the impedance depends on copper outside the window, the
  truncation shown is δ1 + δ2 (a lower bound), and the estimate is not reliable. When no reference
  conductor reaches either side wall of the box (a narrow reference; held copper does not count), the
  second doubling runs whatever δ1 (Task 0.3b re-review 2 C1: a slow tail can sit under the 0.05 %
  trigger). Just above the trigger, r is
  close to the box check's noise: a dipole case has been seen at r 0.506 (falsely weak) and a weak one
  at 0.495 (re-review 2 NB2); the verdict near r = ½ is uncertain. r is judged only when the two changes
  are resolved, δ1 + δ2 > 0.05 % (round 3b ruling): where the references stop short of the side walls but
  hold the field (a stripline whose planes end before the walls), δ1 and δ2 are both noise (~10^-3 %) and
  r came back anywhere from 0.01 to 10^8 (21 of 49 such sections falsely "weak" before the ruling);
  there the dipole tail applies, δ1 + δ2 + δ2·¼/(1 − ¼) = δ1 + 4/3·δ2, and ``decay_resolved`` is False.
- Estimate: error_estimate_pct = discretisation + truncation; above the target (option, default
  0.5 %, spec A3), or not reliable, the result carries a warning and is not "within target".
  Validated (:data:`VALIDATED_ESTIMATE_FACTOR`, the Step F review's S1 rerun, 2026-12-06): over 966 coarse
  extractions of 9 LordOfTheOhms cuts (the 7 unmasked rectangles and the 2 unmasked trapezoids, single and
  coupled; h_near 0.004-0.04 mm, grading 0.1-0.8, h_far default / 0.05 / 0.02 mm; truth: each cut
  re-extracted at h_near 0.0003 mm, grading 0.03, in the same box), the line-scoped estimate
  (:class:`LineExtrapolation`, the one an SI cut is judged by) was reliable on 408 (190 on the 4 pairs) and
  ≥ 0.6262 × the true error of its own two scalars, C[0, 0] and 1/(C0⁻¹)[0, 0] (≥ 0.6437 × that of Z and
  delay); the matrix estimate was reliable on 400 and ≥ 0.6281 × the relative error of the diagonals of C
  and C0. The factor is the lower, rounded down: 0.626, for both estimates. (Task 0.3b round 3 had
  recorded 0.648 over 416 reliable of 982 matrix estimates, its true-error metric not on file; the rerun's
  worst point has the same estimate and a larger true error.) "within_target" compares the estimate with
  the target, so the true error of a reliable result has been up to 1/0.626 ≈ 1.60 × its estimate (the
  worst: a coupled inner pair at h_near 0.01 mm, grading 0.7: line estimate 1.08 %, true 1.73 %).
- "No reference" (spec A9): a signal conductor whose return charge goes more than half to the box
  (``c_to_reference_f_per_m``: the box against all the reference conductors together), a threshold
  independent of the error target. Such a box is the conductor's main 0 V conductor, so enlarging it
  changes C_ii strongly (the brief's symptom, reported as ``delta_c_self_pct``); a box merely too close
  to a real reference takes a smaller share, keeps the Z0 and gets the truncation warning. A
  no-reference conductor gets no Z0.
- Impedances: one signal conductor: Z0 = √(L/C), εeff = C/C0. Two, symmetric within the estimated
  discretisation error (an asymmetry the mesh's own cannot be told from): the even and odd modes of the
  symmetrised pair (Z = √(L_mode/C_mode), Zdiff = 2·Z_odd, Zcommon = Z_even/2). More conductors or an
  asymmetric pair: the matrices only.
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
    ASYMMETRY_WARN,
    ROLE_REFERENCE,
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
#: The orders a measured order is kept within: floored at 0.5, never raised to the P1 range (a lower
#: order means a larger correction; Task 0.3b review ruling (c)), clipped at the P1 ceiling 2 (lowering
#: it is the conservative direction). Below the floor the levels are taken as pre-asymptotic: the floored
#: order is used, and the estimate is not reliable.
ORDER_FLOOR = 0.5
ORDER_CEILING = P1_ORDER_RANGE[1]
#: The level floor's safety factor: a matrix whose order was not measured (two levels, identical or non-
#: monotone levels) or was measured and clipped (at the floor or the ceiling) contributes no less than this
#: factor × its largest change between successive mesh levels (Task 0.3b review ruling (b), narrowed to
#: those cases). A measured, unclipped order keeps the Richardson correction: the floor there would be
#: ~2^p·(2^p − 1) times it (about 9× at p 1.8) on levels whose behaviour the measurement confirms.
LEVEL_FLOOR_FACTOR = 1.0
#: Successive levels whose matrices differ by less than this (relative, every excitation) count as the
#: same: the size field did not refine the mesh where the field is, so they say nothing about the error.
SAME_LEVEL_REL = 1e-12
#: The largest ratio finest / 2h of the mesh size where the field is (``MeshStats.field_edge_mm``, the
#: triangles' longest edge weighted by their share of the field energy) for a trusted order: 1/√2, the
#: geometric mean of no refinement (1) and the full halving a ×2 finer size field gives (0.5). Above it
#: the field region barely refines (elements held by the geometry, e.g. thin dielectric bands in the
#: field), the level changes are re-meshing, not convergence, and the order is not trusted (Task 0.3b
#: re-reviews 1 N1 and 2 NB1: a count of nodes, or of edges on the conductors, does not see where the
#: field is: thin bands far from it hold nodes without harm, and boundary edges refine while the gap's
#: elements stay put).
MAX_FIELD_EDGE_RATIO = 1.0 / math.sqrt(2.0)
#: The least ratio estimate / true error measured over the reliable results of the coarse LordOfTheOhms
#: envelope (966 extractions of 9 cuts, the S1 rerun; see the module docstring): 0.6262 for the line-scoped
#: estimate, 0.6281 for the matrix one, rounded down to one floor for both (round 3's 0.648 superseded):
#: what a reliable estimate has been validated to, for display ("within_target" compares the estimate).
VALIDATED_ESTIMATE_FACTOR = 0.626
#: The domain check's clearance factor (spec A3: "box ×2").
BOX_FACTOR = 2.0
#: The decay exponent of the truncation error with the box clearance (a 2-D dipole far field), used when
#: the first doubling's change is not resolved.
TRUNCATION_DECAY = 2.0
#: The second doubling runs, and the box changes' decay ratio is judged, when the first doubling's
#: ½(δC + δC0) exceeds this (%): one tenth of the default target, above the box check's own noise on the
#: 2h mesh (~0.02 %, see the module docstring); below it the change is noise-level and the dipole factor
#: is used. Fixed, independent of the user's target (Task 0.3b re-review R1: a second doubling for every
#: section cost +36 % per single microstrip section, above the 30 % allowed, so this trigger instead).
TRUNCATION_RESOLVED_PCT = 0.05
#: A measured decay ratio of the box changes (second doubling / first) at or above this is slower than
#: R^-1 (a half-plane edge's): a weak reference, whose Z0 depends on copper outside the window, and no
#: reliable truncation estimate (Task 0.3b review I2 ruling).
WEAK_REFERENCE_DECAY_RATIO = 0.5
#: A signal conductor whose return charge goes more than this share to the artificial box (against all
#: the reference conductors together) has no reference. Independent of the error target.
NO_REFERENCE_BOX_SHARE = 0.5
#: Copper within this distance (mm) of the box wall counts as reaching it (the solver's touch distance).
WALL_MM = TOUCH_MM
#: Name prefix of reference copper held at 0 V because the coupling window cuts it (the extractor's
#: "held:NET", :func:`coppernicus.engine.si.extract.cut_cross_section`): it reaches the box's side wall
#: only because the window cuts it, so the domain check neither counts it as a reference reaching a side
#: wall nor continues it to the enlarged box's walls as if it were a plane (M1 review A, M6).
HELD_PREFIX = "held:"

ORDER_MEASURED = "measured"
ORDER_DECLARED = "declared"


@dataclass(frozen=True)
class ErrorControl:
    """Options of the error control. ``target_error_pct``: above it the result carries a warning (it
    sets nothing else: not the domain check, not the "no reference" rule); ``levels``: 3 (4h, 2h, h: the order
    is measured) or 2 (2h, h: ``declared_order`` is used, and the estimate is not reliable);
    ``declared_order``: the order for two levels or for levels with no measurable order."""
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
    monotone, convergent levels; floored at :data:`ORDER_FLOOR`, clipped at :data:`ORDER_CEILING`) or
    "declared"; ``measured_order``: the raw observed order (None: two levels, or levels with no
    measurable order); ``correction_pct``: the Richardson correction finest → extrapolated, the largest
    over every excitation (%); ``level_changes_pct``: the change between successive levels, coarsest
    pair first, relative to the finer one, the largest over every excitation (%); ``reliable``: the
    order was measured on distinct levels and is not below the floor; ``warnings``."""
    order: float
    order_source: str
    measured_order: Optional[float]
    correction_pct: float
    level_changes_pct: Tuple[float, ...] = ()
    reliable: bool = False
    warnings: Tuple[str, ...] = ()


@dataclass(frozen=True)
class DomainCheck:
    """The box ×2 check. ``box``: the enlarged box solved; ``settings``: its mesh (the 2h level's);
    ``delta_c_pct`` / ``delta_c0_pct``: the change of C / C0, the largest over every excitation (%);
    ``delta_c_self_pct``: per signal conductor |ΔC_ii| / C_ii (%); ``box_charge_share``: per signal
    conductor, the box's share of its charge returning on the references (fraction, finest level);
    ``truncation_error_pct``: the estimated truncation error of the reported values (%). When the first
    doubling's ½(δC + δC0) exceeds :data:`TRUNCATION_RESOLVED_PCT`, or no reference conductor reaches
    a side wall of the box, a second one: ``box_2`` (None: not done), its changes ``delta_c_2_pct`` /
    ``delta_c0_2_pct`` against the first enlarged box, ``delta_2_pct`` = ½(δC + δC0) of them,
    ``decay_ratio`` = delta_2 / the first doubling's ½(δC + δC0), ``decay_resolved``: δ1 + δ2 above
    :data:`TRUNCATION_RESOLVED_PCT` (False: both changes are noise, the ratio is not judged and the
    dipole tail applies; None: no second doubling), and ``weak_reference``: resolved and the ratio at or
    above :data:`WEAK_REFERENCE_DECAY_RATIO`."""
    box: DomainBox
    settings: MeshSettings
    delta_c_pct: float
    delta_c0_pct: float
    delta_c_self_pct: Tuple[float, ...]
    box_charge_share: Tuple[float, ...]
    truncation_error_pct: float
    box_2: Optional[DomainBox] = None
    delta_c_2_pct: Optional[float] = None
    delta_c0_2_pct: Optional[float] = None
    delta_2_pct: Optional[float] = None
    decay_ratio: Optional[float] = None
    weak_reference: bool = False
    decay_resolved: Optional[bool] = None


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
class LineExtrapolation:
    """The first signal conductor's own line constants (an SI cut's line), extrapolated with the line's own
    measured orders (the line-scoped estimate, sectmerge (b)): its self capacitance ``c_self`` = C[0, 0]
    (the other conductors at 0 V) and its vacuum capacitance with the other conductors carrying no charge
    ``c0_free`` = 1 / (C0⁻¹)[0, 0] (the Schur complement; L[0, 0] = μ0ε0 / c0_free), each by
    :func:`richardson` on its own three levels, so that the convergence of other conductors' elements does
    not set the order applied to the line's. Z = √(μ0ε0 / (c_self · c0_free)), delay = √(μ0ε0 · c_self /
    c0_free) (L[0, 0] and C[0, 0], as the matrices' line terms); εeff = c_self / C0[0, 0], C0[0, 0] too by
    its own order (in one dielectric C = εr·C0 on every level, so εeff = εr). Its estimate follows the
    matrix rules on the first two scalars (εeff is not judged): the
    discretisation part (correction, or the level floor when the order is not trusted), the box ×2 change
    and its tail (the second doubling when the extraction made one), reliable on the same conditions.
    One signal conductor: the same numbers as the matrices'. ``warnings``: the line's own (its orders, a weak
    reference by its own box changes, no reliable estimate, an estimate above the target), each prefixed
    "line"."""
    z_ohm: float
    delay_s_per_m: float
    eps_eff: float
    c_extrapolation: Extrapolation
    c0_extrapolation: Extrapolation
    discretisation_error_pct: float
    truncation_error_pct: float
    box_delta_pct: float
    error_estimate_pct: float
    estimate_reliable: bool
    weak_reference: bool
    warnings: Tuple[str, ...] = ()


def _line_scalars(c: np.ndarray, c0: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """[[C[0, 0]]] and [[1 / (C0⁻¹)[0, 0]]] (C0's Schur complement onto the line; C0[0, 0] itself for one
    conductor, exactly)."""
    c, c0 = np.asarray(c, dtype=float), np.asarray(c0, dtype=float)
    if c0.shape[0] == 1:
        return c[:1, :1].copy(), c0[:1, :1].copy()
    rest = np.linalg.solve(c0[1:, 1:], c0[1:, :1])
    return c[:1, :1].copy(), np.array([[c0[0, 0] - (c0[:1, 1:] @ rest)[0, 0]]])


def _line_box(base: CrossSectionResult, box_res: CrossSectionResult,
              box_res_2: Optional[CrossSectionResult]) -> Tuple[float, float, bool, Optional[float],
                                                                 Optional[float]]:
    """The line's box ×2 change ½(δc + δc0), its truncation, whether weak (by the matrix rules), and the
    second doubling's change and decay ratio (None: no second doubling)."""
    a1, b1 = _line_scalars(base.c_f_per_m, base.c0_f_per_m)
    a2, b2 = _line_scalars(box_res.c_f_per_m, box_res.c0_f_per_m)
    delta = 50.0 * (_relative_change(a2 - a1, a1, "C") + _relative_change(b2 - b1, b1, "C0"))
    if box_res_2 is None:
        return delta, delta / (1.0 - BOX_FACTOR ** -TRUNCATION_DECAY), False, None, None
    a3, b3 = _line_scalars(box_res_2.c_f_per_m, box_res_2.c0_f_per_m)
    delta_2 = 50.0 * (_relative_change(a3 - a2, a2, "C") + _relative_change(b3 - b2, b2, "C0"))
    ratio = delta_2 / delta if delta > 0.0 else math.inf
    resolved = delta + delta_2 > TRUNCATION_RESOLVED_PCT
    weak = resolved and ratio >= WEAK_REFERENCE_DECAY_RATIO
    if not resolved:
        return delta, delta + delta_2 / (1.0 - BOX_FACTOR ** -TRUNCATION_DECAY), False, delta_2, ratio
    return delta, delta + (delta_2 if weak else delta_2 / (1.0 - ratio)), weak, delta_2, ratio


def _weak_text(ratio: float, delta: float, delta_2: float, trunc: float, who: str = "") -> str:
    """The weak-reference warning: the box changes do not decay (ratio ≥ 1, they grow) or not fast enough
    (½ ≤ ratio < 1), with the ratio (Step E fix W's wording of ``loss._truncation_pct``)."""
    how = "" if ratio >= 1.0 else " fast enough"
    return (f"{who}weak reference: the box changes do not decay{how} (ratio δ2/δ1 = {ratio:.3g} per box "
            f"doubling, at least {WEAK_REFERENCE_DECAY_RATIO:g} is weak; {delta:.3g} %, then "
            f"{delta_2:.3g} %): the impedance depends on copper outside the window (the reference does not "
            f"hold the return field); no reliable error estimate (the truncation {trunc:.3g} % is the "
            "measured change only, a lower bound)")


@dataclass(frozen=True, eq=False)
class Extraction:
    """A cross-section extracted with error control. Matrices (SI per metre, signal conductors in
    ``names`` order) are the extrapolated ones; ``l_h_per_m`` = μ0ε0·C0⁻¹ of them. ``z0_ohm`` /
    ``eps_eff``: one signal conductor only; ``pair``: two, symmetric within the target; both None for a
    "no reference" conductor (``no_reference`` names them: their matrices depend on the artificial box
    and are no line model). ``error_estimate_pct`` = ``discretisation_error_pct`` +
    ``truncation_error_pct``: the estimated relative error of the impedance and the delay of every
    mode (C and L alone: see ``c_extrapolation``, ``c0_extrapolation`` and ``domain``);
    ``box_delta_pct``: the box ×2 change, ½(δC + δC0); ``estimate_reliable``: False when the order could
    not be measured (two levels, levels not monotone and convergent or identical, an order below the
    floor, a field region that barely refines) or the reference is weak or missing: the estimate is
    then not a bound (see the module docstring), said in ``warnings``;
    ``within_target``: reliable AND estimate ≤ ``target_error_pct``. ``levels``: the solves, coarsest
    first; ``box_check`` / ``box_check_2``: the enlarged-box solves (box ×2 and ×4, on the 2h level's
    mesh; the second None when not done). ``line``: the first signal conductor's own extrapolation
    (:class:`LineExtrapolation`, None for a conductor with no reference). ``matrix_warnings``: those of
    ``warnings`` that describe the matrices' own estimate (their orders, a weak reference by the matrices'
    box changes, no reliable estimate, above the target): a caller that judges the line's own estimate
    instead reports them as information (``engine.si.extract``)."""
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
    estimate_reliable: bool
    within_target: bool
    c_extrapolation: Extrapolation
    c0_extrapolation: Extrapolation
    domain: DomainCheck
    no_reference: Tuple[str, ...]
    levels: Tuple[CrossSectionResult, ...]
    box_check: CrossSectionResult
    box_check_2: Optional[CrossSectionResult]
    timing_s: Dict[str, float]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]
    line: Optional[LineExtrapolation] = None
    matrix_warnings: Tuple[str, ...] = ()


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

    Three levels: the order is measured on the traces (see the module docstring), floored at
    :data:`ORDER_FLOOR` (below it: not reliable) and clipped at :data:`ORDER_CEILING`, with a warning
    either way; levels that are identical, or whose trace is not monotone and convergent, fall back to
    ``declared_order`` on the two finest, not reliable, with a warning. Two levels: ``declared_order``,
    not reliable (the order is not measured). Returns the extrapolated matrix and how it was obtained."""
    mats = [np.asarray(v, dtype=float) for v in values]
    if len(mats) not in (2, 3):
        raise ValueError(f"richardson takes 2 or 3 mesh levels, not {len(mats)}")
    if any(m.shape != mats[0].shape or m.ndim != 2 or m.shape[0] != m.shape[1] for m in mats):
        raise ValueError("richardson needs square matrices of one shape")
    if not (math.isfinite(declared_order) and declared_order > 0):
        raise ValueError(f"declared_order must be > 0, not {declared_order!r}")
    warnings: List[str] = []
    changes = tuple(_relative_change(mats[k + 1] - mats[k], mats[k + 1], "a mesh level")
                    for k in range(len(mats) - 1))
    measured = None
    order, source, reliable = declared_order, ORDER_DECLARED, False
    same = [k for k, d in enumerate(changes) if d <= SAME_LEVEL_REL]
    if same:
        warnings.append("mesh levels " + ", ".join(f"{k + 1} and {k + 2}" for k in same) + " (coarsest "
                        "first) give the same matrix: refining the size field did not change the mesh where "
                        "the field is (h_near_mm too coarse for the geometry); no measured order, no "
                        f"reliable error estimate; the declared order {declared_order:g} is used on the two "
                        "finest")
    elif len(mats) == 3:
        s = [float(np.trace(m)) for m in mats]
        d1, d2 = s[1] - s[0], s[2] - s[1]
        if d1 * d2 > 0 and abs(d2) < abs(d1):
            measured = math.log(d1 / d2) / math.log(ratio)
            order, source = min(max(measured, ORDER_FLOOR), ORDER_CEILING), ORDER_MEASURED
            reliable = measured >= ORDER_FLOOR
            if measured < ORDER_FLOOR:
                warnings.append(f"measured order {measured:.3g} below {ORDER_FLOOR:g} (pre-asymptotic mesh "
                                f"levels): floored at {order:g}; no reliable error estimate")
            elif measured > ORDER_CEILING:
                warnings.append(f"measured order {measured:.3g} above the P1 ceiling {ORDER_CEILING:g} "
                                f"(pre-asymptotic mesh levels): clipped to {order:g}")
        else:
            warnings.append(f"mesh levels not monotone and convergent (traces {s[0]:.6g}, {s[1]:.6g}, "
                            f"{s[2]:.6g}): no measured order, no reliable error estimate; the declared order "
                            f"{declared_order:g} is used on the two finest levels")
    else:
        warnings.append(f"two mesh levels: the order is declared ({declared_order:g}), not measured: no "
                        "reliable error estimate")
    ext = _extrapolate(mats, order, ratio)
    corr = _relative_change(ext - mats[-1], ext, "the extrapolated matrix")
    return ext, Extrapolation(order=float(order), order_source=source, measured_order=measured,
                              correction_pct=100.0 * corr,
                              level_changes_pct=tuple(float(100.0 * d) for d in changes),
                              reliable=reliable, warnings=tuple(warnings))


def _order_trusted(e: Extrapolation) -> bool:
    """The order was measured on three distinct, monotone, convergent levels and used unclipped."""
    return e.reliable and e.order_source == ORDER_MEASURED and e.order == e.measured_order


def discretisation_error_pct(c_info: Extrapolation, c0_info: Extrapolation) -> float:
    """The discretisation error of the impedance and the delay (%): ½ of the per-matrix parts of C and C0.
    A matrix's part is its Richardson correction when its order is trusted (measured on three distinct
    levels and used unclipped), else the larger of the correction and :data:`LEVEL_FLOOR_FACTOR` × its
    largest change between successive levels (the level floor)."""
    def part(e: Extrapolation) -> float:
        if _order_trusted(e):
            return e.correction_pct
        return max(e.correction_pct, LEVEL_FLOOR_FACTOR * max(e.level_changes_pct, default=0.0))
    return 0.5 * (part(c_info) + part(c0_info))


def _reference_reaches_a_side_wall(section: CrossSection) -> bool:
    """Whether any reference copper reaches the box's left or right wall (within :data:`WALL_MM`); copper
    held at the window's edge (:data:`HELD_PREFIX`) does not count. None does: every reference is
    narrower than the window, and its tail may be logarithmic (re-review 2 C1).
    A reference reaching one side wall only keeps the δ1 trigger: its far side is a half-plane edge,
    whose changes halve per doubling (a tail 2·δ1, against the dipole's 4/3·δ1: under the trigger at most
    0.033 % more than shown, by the half-plane model; not measured)."""
    box = section.box
    for c in section.conductors:
        if c.role != ROLE_REFERENCE:            # signal and floating copper are no reference
            continue
        if c.name.startswith(HELD_PREFIX):      # held at the window's edge: cut there, not a plane
            continue
        poly, lines = _copper(c)
        geom = shapely.union_all([poly, *lines])
        if geom.is_empty:
            continue
        x0, _, x1, _ = geom.bounds
        if x0 <= box.x0_mm + WALL_MM or x1 >= box.x1_mm - WALL_MM:
            return True
    return False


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


def _ray_to_box(p: Tuple[float, float], d: Tuple[float, float], box: DomainBox) -> float:
    """The distance from p (inside the box) along the unit direction d to the box's boundary."""
    ts = []
    for v, dv, lo, hi in ((p[0], d[0], box.x0_mm, box.x1_mm), (p[1], d[1], box.z0_mm, box.z1_mm)):
        if dv > 0:
            ts.append((hi - v) / dv)
        elif dv < 0:
            ts.append((lo - v) / dv)
    return max(0.0, min(ts)) if ts else 0.0


def _continued(c: Conductor, old: DomainBox, new: DomainBox) -> Conductor:
    """Reference copper in the enlarged box. Copper drawn beyond the old box keeps its drawn extent
    (clipped to the new box); copper ENDING on an old wall is taken to continue (the old 0 V wall stood in
    for it): a polygon straight to the new walls where its outline runs on the old wall (the corner too
    when both walls meeting there are continued), a segment along its own line from an end where it
    leaves the old box through a wall to the new box's boundary. A segment lying along a wall keeps its
    drawn ends, and, having no thickness, is not continued across the wall either (a polygon there is).
    Copper away from the walls is returned as is. A polygon running on a wall where the drawn copper also
    goes beyond it over part of that stretch only is continued as drawn there (not detected per
    sub-stretch)."""
    poly, lines = _copper(c)
    box = shapely.box(old.x0_mm, old.z0_mm, old.x1_mm, old.z1_mm)
    whole = shapely.union_all([poly, *lines])
    if shapely.distance(box.exterior, whole) > WALL_MM and shapely.contains_properly(box, whole):
        return c
    new_box = shapely.box(new.x0_mm, new.z0_mm, new.x1_mm, new.z1_mm)
    pieces = [g for g in _parts(poly.intersection(new_box)) if g.geom_type == "Polygon"]
    clipped = shapely.union_all([g for g in _parts(poly.intersection(box)) if g.geom_type == "Polygon"]
                                or [shapely.Polygon()])
    if not clipped.is_empty:
        rects = {"left": lambda a, b: (new.x0_mm, old.x0_mm, a, b),
                 "right": lambda a, b: (old.x1_mm, new.x1_mm, a, b),
                 "bottom": lambda a, b: (a, b, new.z0_mm, old.z0_mm),
                 "top": lambda a, b: (a, b, old.z1_mm, new.z1_mm)}
        continued: Dict[str, List[Tuple[float, float]]] = {}
        for wall, rect in rects.items():
            continued[wall] = []
            for a, b in _wall_contacts(clipped, wall, old):
                r = rect(a, b)
                if poly.intersection(shapely.box(r[0], r[2], r[1], r[3])).area > WALL_MM ** 2:
                    continue                    # drawn beyond the old wall: its drawn extent is in pieces
                pieces.append(shapely.box(r[0], r[2], r[1], r[3]))
                continued[wall].append((a, b))
        corners = ((("left", "bottom"), (new.x0_mm, old.x0_mm, new.z0_mm, old.z0_mm)),
                   (("right", "bottom"), (old.x1_mm, new.x1_mm, new.z0_mm, old.z0_mm)),
                   (("left", "top"), (new.x0_mm, old.x0_mm, old.z1_mm, new.z1_mm)),
                   (("right", "top"), (old.x1_mm, new.x1_mm, old.z1_mm, new.z1_mm)))
        at = {"left": old.x0_mm, "right": old.x1_mm, "bottom": old.z0_mm, "top": old.z1_mm}
        for (side, end), (x0, x1, z0, z1) in corners:
            # the corner is in the continued contact along both walls meeting there
            if (any(a <= at[end] + WALL_MM and b >= at[end] - WALL_MM for a, b in continued[side])
                    and any(a <= at[side] + WALL_MM and b >= at[side] - WALL_MM for a, b in continued[end])):
                pieces.append(shapely.box(x0, z0, x1, z1))
    shapes: List[object] = []
    for g in _parts(shapely.union_all(pieces)) if pieces else ():
        if g.geom_type == "Polygon":
            shapes.append(PolygonShape(tuple(g.exterior.coords)[:-1],
                                       tuple(tuple(r.coords)[:-1] for r in g.interiors)))
    for line in lines:
        for g in _parts(line.intersection(new_box)):
            if g.geom_type == "LineString" and g.length > 0:
                shapes.append(SegmentShape(g.coords[0], g.coords[-1]))
        (x0, z0), (x1, z1) = line.coords[0], line.coords[-1]
        length = math.hypot(x1 - x0, z1 - z0)
        for end, other in (((x0, z0), (x1, z1)), ((x1, z1), (x0, z0))):
            if length <= 0:
                continue
            d = ((end[0] - other[0]) / length, (end[1] - other[1]) / length)
            # continued only where the segment leaves the box through the wall its end is on (a segment
            # lying along a wall keeps its drawn ends: re-review N3)
            leaves = ((abs(end[0] - old.x0_mm) <= WALL_MM and d[0] < -WALL_MM)
                      or (abs(end[0] - old.x1_mm) <= WALL_MM and d[0] > WALL_MM)
                      or (abs(end[1] - old.z0_mm) <= WALL_MM and d[1] < -WALL_MM)
                      or (abs(end[1] - old.z1_mm) <= WALL_MM and d[1] > WALL_MM))
            if not leaves or box.exterior.distance(shapely.Point(end)) > WALL_MM:
                continue                        # not leaving through the old wall: drawn extent only
            t = _ray_to_box(end, d, new)
            if t > WALL_MM:
                shapes.append(SegmentShape(end, (end[0] + t * d[0], end[1] + t * d[1])))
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
    old box's walls continued straight to the new walls, except copper held at the window's edge
    (:data:`HELD_PREFIX`: its drawn extent, it is no plane); dielectric bands crossing or reaching the old
    top/bottom wall continued to the new one, bands outside the old box dropped; signal and floating
    copper unchanged (both lie inside the box); conformal coats kept (their regions follow the copper
    and the new box when solved)."""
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
    conductors = tuple(_continued(c, old, new) if c.role == ROLE_REFERENCE
                       and not c.name.startswith(HELD_PREFIX) else c for c in section.conductors)
    bands = tuple(b for b in (_continued_band(d, old, new) for d in section.dielectrics) if b is not None)
    # every other field (the conformal coats: derived from the copper when solved) carries over
    return replace(section, conductors=conductors, dielectrics=bands, box=new)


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


def _unreliable_text(estimate: float, who: str = "") -> str:
    """The no-reliable-estimate warning, prefixed ``who`` ("line: " for the line-scoped estimate)."""
    return (f"{who}no reliable error estimate: the {estimate:.3g} % shown is not a bound (it may be far "
            "above or below the true error; see the warnings above); not within the target")


def _over_target_text(estimate: float, target: float, disc: float, trunc: float, who: str = "") -> str:
    """The above-the-target warning with the part that dominates, prefixed ``who`` (as above)."""
    cause = ("the domain truncation dominates: enlarge the box" if trunc >= disc else
             "the discretisation dominates: refine the mesh (a smaller h_near_mm)")
    return (f"{who}estimated error {estimate:.3g} % exceeds the target {target:g} % (discretisation "
            f"{disc:.3g} %, domain truncation {trunc:.3g} %): {cause}")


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
    domain, and return the extrapolated matrices with their error estimate, the first signal conductor's
    own line-scoped extrapolation (``line``) and which warnings are the matrices' own
    (``matrix_warnings``; :class:`Extraction`).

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
    d_c = _relative_change(box_res.c_f_per_m - base.c_f_per_m, base.c_f_per_m, "C")
    d_c0 = _relative_change(box_res.c0_f_per_m - base.c0_f_per_m, base.c0_f_per_m, "C0")
    d_self = np.abs(np.diag(box_res.c_f_per_m) / np.diag(base.c_f_per_m) - 1.0)
    to_ref = finest.c_to_reference_f_per_m                  # (N, references + box), the box last
    share = to_ref[:, -1] / to_ref.sum(axis=1)
    box_delta = 50.0 * (d_c + d_c0)
    box_res_2 = None
    second: Dict[str, object] = {}
    weak = False
    lateral = _reference_reaches_a_side_wall(section)
    if box_delta > TRUNCATION_RESOLVED_PCT or not lateral:
        # a resolved first change, or no reference reaching the box's side walls (a narrow reference: a
        # slow tail can sit under the trigger, re-review 2 C1): a second doubling measures how fast the
        # box changes decay (review I2; re-review R1: independent of the user's target)
        big_2 = enlarged(big)
        box_res_2 = solve(big_2, base.settings)
        d2_c = _relative_change(box_res_2.c_f_per_m - box_res.c_f_per_m, box_res.c_f_per_m, "C")
        d2_c0 = _relative_change(box_res_2.c0_f_per_m - box_res.c0_f_per_m, box_res.c0_f_per_m, "C0")
        delta_2 = 50.0 * (d2_c + d2_c0)
        ratio = delta_2 / box_delta if box_delta > 0.0 else math.inf
        resolved = box_delta + delta_2 > TRUNCATION_RESOLVED_PCT
        weak = resolved and ratio >= WEAK_REFERENCE_DECAY_RATIO
        # the result is the original box's: its truncation is the measured changes plus their tail. Resolved:
        # the geometric tail δ2·r/(1 − r), or, weak (r ≥ ½), the measured changes alone (a lower bound).
        # Unresolved (both changes noise, round 3b ruling): r is not judged, the dipole tail δ2·¼/(1 − ¼).
        if not resolved:
            trunc = box_delta + delta_2 / (1.0 - BOX_FACTOR ** -TRUNCATION_DECAY)
        else:
            trunc = box_delta + (delta_2 if weak else delta_2 / (1.0 - ratio))
        second = dict(box_2=big_2.box, delta_c_2_pct=100.0 * d2_c, delta_c0_2_pct=100.0 * d2_c0,
                      delta_2_pct=delta_2, decay_ratio=ratio, weak_reference=weak, decay_resolved=resolved)
    else:
        # a noise-level change: no decay to measure; a dipole tail
        trunc = box_delta / (1.0 - BOX_FACTOR ** -TRUNCATION_DECAY)
    t_box = time.perf_counter()
    domain = DomainCheck(box=big.box, settings=base.settings, delta_c_pct=100.0 * d_c,
                         delta_c0_pct=100.0 * d_c0, delta_c_self_pct=tuple(float(100.0 * x) for x in d_self),
                         box_charge_share=tuple(float(x) for x in share), truncation_error_pct=trunc,
                         **second)
    edges = (levels[-2].mesh.field_edge_mm, levels[-1].mesh.field_edge_mm)
    edge_ratio = edges[1] / edges[0]
    barely = edge_ratio > MAX_FIELD_EDGE_RATIO
    if barely:                                  # the order rests on re-meshing, not convergence (N1)
        c_info, c0_info = replace(c_info, reliable=False), replace(c0_info, reliable=False)
    disc = discretisation_error_pct(c_info, c0_info)
    estimate = disc + trunc
    names = finest.names
    no_ref = tuple(n for n, sh in zip(names, share) if sh > NO_REFERENCE_BOX_SHARE)
    reliable = c_info.reliable and c0_info.reliable and not weak and not no_ref

    solves = (*levels, box_res) + ((box_res_2,) if box_res_2 is not None else ())
    warnings = _unique(w for r in solves for w in r.warnings)
    orders = [f"C: {w}" for w in c_info.warnings] + [f"C0: {w}" for w in c0_info.warnings]
    warnings += orders
    matrix_warnings = list(orders)
    if barely:
        n = len(levels)
        warnings.append(f"mesh levels {n - 1} and {n} (coarsest first): the mesh where the field is barely "
                        f"refines (field-energy-weighted edge {edges[0]:.4g} → {edges[1]:.4g} mm, ratio "
                        f"{edge_ratio:.3g}; a ×2 finer size field halves it, the trust threshold is "
                        f"{MAX_FIELD_EDGE_RATIO:.3g}): elements held by the geometry, the level changes are "
                        "re-meshing, not convergence; the order is not trusted (level floor applied), no "
                        "reliable error estimate")
    for k in range(len(levels) - 1):
        a, b = levels[k], levels[k + 1]
        if (max(c_info.level_changes_pct[k], c0_info.level_changes_pct[k]) <= 100.0 * SAME_LEVEL_REL
                and (a.mesh.nodes, a.mesh.triangles) == (b.mesh.nodes, b.mesh.triangles)):
            warnings.append(f"mesh levels {k + 1} and {k + 2} are the same mesh ({a.mesh.nodes} nodes, "
                            f"{a.mesh.triangles} triangles): the size field does not control it")
    for n, d, sh in zip(names, d_self, share):
        if n in no_ref:
            warnings.append(f"no reference for {n!r}: the artificial domain box is its reference (it takes "
                            f"{100 * sh:.3g} % of the return charge, more than all the reference conductors "
                            f"together; enlarging the box ×{BOX_FACTOR:g} changes its C by {100 * d:.3g} %): "
                            "no Z0; give the section its reference copper")
    judged = []
    if weak:
        judged.append(_weak_text(second["decay_ratio"], box_delta, second["delta_2_pct"], trunc))
    if not reliable:
        judged.append(_unreliable_text(estimate))
    if estimate > target:
        judged.append(_over_target_text(estimate, target, disc, trunc))
    warnings += judged
    matrix_warnings += judged

    def order_note(what, e):
        if e.order_source == ORDER_DECLARED:
            return f"{what}: Richardson order declared {e.order:g}"
        clipped = f", used as {e.order:g}" if e.order != e.measured_order else ""
        return f"{what}: Richardson order measured {e.measured_order:.3g}{clipped}"

    hs = ", ".join(f"{r.settings.h_near_mm:.4g}" for r in levels)
    assumptions = list(finest.assumptions) + [
        f"error control: {len(levels)} mesh levels, the whole size field ×"
        f"{', ×'.join(f'{LEVEL_RATIO ** k:g}' for k in range(len(levels) - 1, -1, -1))} (h_near_mm {hs}); "
        "the finest is the given (or default) mesh",
        "Richardson extrapolation of C and C0 element by element, one order per matrix from its trace "
        f"(measured with 3 levels, floored at {ORDER_FLOOR:g} and clipped at {ORDER_CEILING:g}; declared "
        "otherwise); C_tand with C's order; L = μ0ε0·C0⁻¹ of the extrapolated C0",
        order_note("C", c_info), order_note("C0", c0_info),
        "error estimate: of the impedance and delay of every mode, to first order ½(δC + δC0), δ the "
        "largest relative change over every excitation (generalized eigenvalues); C or L alone may err "
        "by up to δC or δC0 (reported per matrix)",
        "discretisation error = ½(δC + δC0) of the Richardson corrections finest → extrapolated (the "
        "finest mesh's estimated error: conservative for the extrapolated values); a matrix whose order "
        f"was not measured or was clipped contributes at least {LEVEL_FLOOR_FACTOR:g} × its largest change "
        "between successive mesh levels (the level floor)"
        + "".join(f"; {w}: level floor applied" for w, e in (("C", c_info), ("C0", c0_info))
                  if not _order_trusted(e)),
        f"domain check: box clearance to the signal copper ×{BOX_FACTOR:g}; copper drawn beyond the box kept "
        "as drawn; reference copper and dielectric bands ending on the box wall continued straight to the "
        "new wall (a reference segment only where it leaves through the wall: one lying along a wall keeps "
        "its drawn ends), bands outside the box dropped; solved on the 2h level's mesh settings",
        f"truncation error: when the box ×{BOX_FACTOR:g} change δ1 = ½(δC + δC0) is at the noise level "
        f"(≤ {TRUNCATION_RESOLVED_PCT:g} %, independent of the target) and reference copper reaches a side "
        f"wall, δ1 / (1 − {BOX_FACTOR:g}^-{TRUNCATION_DECAY:g}) (a far field decaying as a 2-D "
        "dipole's); above it, or when no reference reaches a side wall (a narrow reference, whose tail "
        "can be logarithmic), a second doubling, the decay ratio r of the two changes, and the changes "
        f"plus their geometric tail, δ1 + δ2/(1 − r); r ≥ {WEAK_REFERENCE_DECAY_RATIO:g}: a weak reference, "
        f"no reliable estimate; r judged only when δ1 + δ2 > {TRUNCATION_RESOLVED_PCT:g} % (below, both are "
        "noise: the dipole tail δ1 + 4/3·δ2, not weak)",
        "error_estimate_pct = discretisation + truncation; within the target only when the estimate is "
        "reliable (a measured order on distinct levels, not below the floor, the mesh where the field is "
        f"refining by at least the ratio {MAX_FIELD_EDGE_RATIO:.3g} on the finest pair; no weak reference; "
        "every conductor referenced)",
        f"validated: a reliable estimate was ≥ {VALIDATED_ESTIMATE_FACTOR:g} × the true error over the "
        "reliable results of 966 coarse extractions of 9 LordOfTheOhms cuts (unmasked rectangles and "
        "trapezoids, single and coupled; the truth the same box's discretisation), for the matrix estimate "
        "and the line-scoped one; within_target compares that estimate with the target",
        f"no reference: the box takes more than {NO_REFERENCE_BOX_SHARE:g} of the conductor's return charge "
        "(against all the reference conductors together; independent of the target)",
    ]
    if domain.decay_resolved is False:
        assumptions.append(f"truncation: the two box changes ({box_delta:.3g} %, then "
                           f"{domain.delta_2_pct:.3g} %) are at the noise level (sum ≤ "
                           f"{TRUNCATION_RESOLVED_PCT:g} %): their ratio {domain.decay_ratio:.3g} is not "
                           "judged, the dipole tail applied")
    z0 = eps_eff = None
    pair = None
    if no_ref:
        assumptions.append("no Z0: a signal conductor has no reference")
    elif len(names) == 1:
        z0 = math.sqrt(ell[0, 0] / c[0, 0])
        eps_eff = c[0, 0] / c0[0, 0]
        assumptions.append("Z0 = √(L/C), εeff = C/C0 of the extrapolated matrices")
    elif len(names) == 2:
        # an asymmetry within the estimated discretisation error cannot be told from the mesh's own
        tolerance = max(disc / 100.0, ASYMMETRY_WARN)
        pair = pair_modes(c, c0, max_asymmetry_rel=tolerance)
        if pair is None:
            assumptions.append(f"the pair is asymmetric by more than the estimated discretisation error "
                               f"({disc:.3g} %): no even/odd impedances (use the matrices)")
        else:
            assumptions.append(f"even/odd modes of the symmetrised pair (asymmetry "
                               f"{pair.asymmetry_rel:.2g}, within the estimated discretisation error "
                               f"{disc:.3g} %): Z = √(L_mode/C_mode), Zdiff = 2·Z_odd, Zcommon = Z_even/2")
    else:
        assumptions.append(f"{len(names)} signal conductors: no scalar impedance (use the matrices)")
    line = None
    if names and names[0] not in no_ref:
        a_ext, a_info = richardson([_line_scalars(r.c_f_per_m, r.c0_f_per_m)[0] for r in levels],
                                   declared_order=control.declared_order)
        b_ext, b_info = richardson([_line_scalars(r.c_f_per_m, r.c0_f_per_m)[1] for r in levels],
                                   declared_order=control.declared_order)
        d_ext = b_ext if len(names) == 1 else richardson(
            [np.asarray(r.c0_f_per_m, dtype=float)[:1, :1].copy() for r in levels],
            declared_order=control.declared_order)[0]
        if barely:
            a_info, b_info = replace(a_info, reliable=False), replace(b_info, reliable=False)
        l_disc = discretisation_error_pct(a_info, b_info)
        l_delta, l_trunc, l_weak, l_delta_2, l_ratio = _line_box(base, box_res, box_res_2)
        l_ell = mu_0 * epsilon_0 * np.linalg.inv(b_ext)
        l_est = l_disc + l_trunc
        l_reliable = a_info.reliable and b_info.reliable and not l_weak and not no_ref
        l_warn = [f"line C[0,0]: {w}" for w in a_info.warnings]
        l_warn += [f"line 1/(C0⁻¹)[0,0]: {w}" for w in b_info.warnings]
        if l_weak:
            l_warn.append(_weak_text(l_ratio, l_delta, l_delta_2, l_trunc, "line: "))  # type: ignore[arg-type]
        if not l_reliable:
            l_warn.append(_unreliable_text(l_est, "line: "))
        if l_est > target:
            l_warn.append(_over_target_text(l_est, target, l_disc, l_trunc, "line: "))
        line = LineExtrapolation(
            z_ohm=math.sqrt(l_ell[0, 0] / a_ext[0, 0]), delay_s_per_m=math.sqrt(l_ell[0, 0] * a_ext[0, 0]),
            eps_eff=float(a_ext[0, 0] / d_ext[0, 0]), c_extrapolation=a_info, c0_extrapolation=b_info,
            discretisation_error_pct=l_disc, truncation_error_pct=l_trunc, box_delta_pct=l_delta,
            error_estimate_pct=l_est, estimate_reliable=l_reliable, weak_reference=l_weak,
            warnings=tuple(l_warn))
    t_end = time.perf_counter()
    return Extraction(
        names=names, nets=finest.nets,
        c_f_per_m=_frozen(c), c0_f_per_m=_frozen(c0), l_h_per_m=_frozen(ell), c_tand_f_per_m=_frozen(c_tand),
        z0_ohm=z0, eps_eff=eps_eff, pair=pair,
        error_estimate_pct=estimate, discretisation_error_pct=disc, truncation_error_pct=trunc,
        box_delta_pct=box_delta, target_error_pct=target, estimate_reliable=reliable,
        within_target=reliable and estimate <= target,
        c_extrapolation=c_info, c0_extrapolation=c0_info, domain=domain, no_reference=no_ref,
        levels=levels, box_check=box_res, box_check_2=box_res_2,
        timing_s={"levels_s": t_levels - t0, "box_check_s": t_box - t_box0, "total_s": t_end - t0},
        assumptions=tuple(assumptions), warnings=tuple(warnings), line=line,
        matrix_warnings=tuple(matrix_warnings))
