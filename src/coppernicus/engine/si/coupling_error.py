"""The stated error of a coupled cut's matrices, term by term (0.7.0): L and Maxwell C of the members, each
term with an absolute error, and what those errors give on the coupling coefficients Kb and Kf.

Convention (:mod:`coppernicus.engine.si.coupled`): the members are the only free conductors, floating copper
is eliminated, all other copper is at 0 V in both solves, L = μ0ε0·C0⁻¹ of the members.

The values (:func:`matrix_errors`). Full: C and C0 extrapolated over the meshes 4h, 2h, h
(:func:`~coppernicus.engine.si.xsection_accuracy.richardson`: the matrices ``si extract`` gives). Quick: the
2h values as they come. Super quick: the 4h values as they come.

The error of a term is the sum of two parts.

* Mesh: :data:`LEVEL_FACTOR` x d, d the term's change between the two finest meshes used (full: 2h → h,
  quick: 4h → 2h, super quick: 8h → 4h). The change of one mutual term alone is not enough: it can cross zero
  between two meshes (a self capacitance is an energy and only falls as the mesh is refined, a mutual term
  goes either way), and the term then looks exact. So d is at least the term's share of its two lines' own
  changes: d_ij ≥ s_ij·√(d_ii·d_jj), with
  s_ij = |X_ij| / √(X_ii·X_jj), or :data:`SHARE_FLOOR` when that is more. (For C, √(d_ii·d_jj) itself is the
  Cauchy-Schwarz bound: the error of C is the energy product of the two lines' field errors. The share keeps
  the error of weakly coupled lines useful; that it is enough is measured, not proven.)
* Box: the 0 V walls of the domain, not seen by the mesh levels. Far from the copper, a line and its return
  current are a dipole. In a half circle of radius R over a plane it leaves the charge Q = 4h/(πR) of its own
  on the wall, and the wall changes C by π/16·Q_i·Q_j/ε0 (Q_i, F/m: the wall's charge with line i at 1 V;
  derived here from the image of a dipole in a grounded circle). The solve gives Q, so the part needs no
  solve in a larger box and is there at quick too: :data:`BOX_FACTOR` x π/16·Q_i·Q_j/ε0 on C, the same on C0
  carried to L. With the default window (30 dielectric heights each side) it is up to about 0.2 % of L, more
  than the mesh part at full, and nearly zero between two planes.

Not reliable (``error_reliable`` False, the errors shown are not a bound), each with its ``reason``:

* super quick, always: at 4h the levels are not yet in their range of convergence;
* a member with no 0 V plane facing it over its full width, above or below (a slot under it, a plane that ends
  under it, no plane). The return current then runs in copper edges far from the members, where the mesh is
  coarse: one such cut stated 0.83 x its true error at full (:data:`LEVEL_FACTOR` was not raised for it);
* mesh levels that do not converge (full: no measured order; quick: a self capacitance that does not fall
  from 4h to 2h, or does not change), or, when given, a mesh that does not refine where the field is;
* a wall that takes more than :data:`BOX_SHARE_LIMIT` of a line's charge: the box is no far wall.

Kb (:func:`coupling_terms`; :func:`~coppernicus.engine.si.coupled.coupling` for unequal lines): the errors of
its terms added at their worst signs.

Kf (:func:`kf_matrix`) is a difference of two nearly equal terms, of Cm and of Lm. Their errors are not
independent: added at their worst signs they gave, median, over 90 times the true error between two planes.
So Kf has an error of its own (``MatrixErrors.kf_error_s_per_m``), absolute, never above the independent one:

* the change of Kf itself between the two finest meshes, or, when that is more, |Kf| x the relative change of
  the two lines' self capacitances (Kf's change can cross zero), x :data:`LEVEL_FACTOR`;
* :data:`KF_SHARE` of the independent error of the mesh parts: what does not cancel;
* the independent error of the box parts, whole: they are not of one mesh, and in a microstrip they lead;
* in one dielectric, where that is less: C's errors alone. There C = εr·C0 on every mesh, so L·C = με·I and Kf
  follows from C: it is 0 for two members, whatever C's error, and with more it is of second order in the
  coupling. The matrices themselves say it (:data:`ONE_DIELECTRIC_REL`), so a slot that lets air in counts.

Evidence (``tools/bench/si_coupling_error.py``, synthetic cuts only, 2026-12-23). Truth: one mesh finer than
full, extrapolated, plus the change of the box doubled twice.

* 240 cuts (microstrip, stripline, broadside; 2 to 5 members; gaps of 0.5 to 5 widths; masks, floating copper,
  pours, guard tracks, unequal widths, etched sides), 8,880 terms per level (L, C, Kb, Kf): no stated error
  below the true one, at full or at quick. The constants of L and C were chosen on the first 170. Smallest
  stated / true: 1.48 at full, 1.29 at quick (both a mutual L); medians 72 to 141 at full, 6 to 20 at quick.
* 72 cuts whose lower plane has a slot, ends beside the lines, or is missing: 56 reliable, none below
  (smallest 1.53 and 1.16); 16 not reliable by the facing-plane rule, one of them stated below its true error.
* The truth against the finite differences of ``tests/si_refs/fd.py`` on ten cuts: every term of L and C
  within 0.023 % of √(X_ii·X_jj).
* What each part is worth on the 240 cuts (stated below true at full / quick): only the term's own change, 20
  / 35 cuts; no box part, 42 / 9; no :data:`SHARE_FLOOR`, 5 / 10; a factor of 1.5, 0 / 1, of 1, 1 / 9.
* Kb's stated error, median over the 240 cuts: 0.0003 at full, 0.0009 at quick.
* Kf's constants, tuning cuts: the 240, the 72, 60 dense striplines between a core and a prepreg, 48 more of
  any kind. None below the true error; smallest stated / true 1.84 at full and 1.71 at quick. Without
  :data:`KF_SHARE` 38 terms are below it, and with 0.05 the smallest is 1.24 (a broadside cut whose Kf hardly
  changes from 4h to 2h).
* Held out: 108 cuts of a new seed, solved after all constants were frozen (58 broadside, 33 with a guard
  track, 81 of two Er), 4,360 terms per level: none below the true one. Smallest stated / true, full / quick:
  Kf 2.41 / 1.62, Kb 1.80 / 2.94, mutual C 2.06 / 2.20, mutual L 1.50 / 1.21.
* The thinnest margins of all are a mutual L's at quick: 1.16 with a broken plane, 1.21 on the held-out cuts,
  1.26 on the 48, 1.29 on the 240.
* Median stated error of Kf on the 240, 1e-12 s/m, as independent errors → as stated, full / quick: microstrip
  6.0 → 3.7 / 11.9 → 5.9, stripline in one dielectric 1.9 → 0.01 / 6.5 → 0.04, stripline of two 2.1 → 0.3 /
  7.5 → 1.2, broadside of two 6.2 → 1.5 / 22 → 5.4.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import List, Mapping, NamedTuple, Optional, Sequence, Tuple

import numpy as np
from scipy.constants import epsilon_0, mu_0

from coppernicus.engine.si.xsection import ROLE_FLOATING, ROLE_REFERENCE, ROLE_SIGNAL, CrossSection
from coppernicus.engine.si.xsection_accuracy import (
    MAX_FIELD_EDGE_RATIO,
    SAME_LEVEL_REL,
    WALL_MM,
    richardson,
)

LEVELS = ("full", "quick", "super_quick")
#: The meshes a level needs, finest first; the values are the finest's (full: extrapolated over the three).
LEVEL_MESHES = {"full": ("h", "2h", "4h"), "quick": ("2h", "4h"), "super_quick": ("4h", "8h")}
#: A term's stated mesh error over its change between the two finest meshes, one factor per level: the
#: extraction's own (``extract.QUICK_FACTOR``: what is left after the finest mesh at an order of 0.5 or more).
#: The campaign needs 1.75 at quick and 1.05 at full, whose value is extrapolated.
LEVEL_FACTOR = dict.fromkeys(LEVELS, 1.0 / (2.0 ** 0.5 - 1.0))
#: The least share of its lines' own changes a mutual term's change counts for (module docstring): below it
#: the change is the noise of re-meshing.
SHARE_FLOOR = 0.05
#: The margin on the box part.
BOX_FACTOR = 1.25
#: A line with more of its charge than this on the box's walls: not reliable.
BOX_SHARE_LIMIT = 0.2
#: The share of Kf's independent error (every term of L and C off by its own error, at the worst signs) that
#: stays in its stated error between dielectrics (module docstring). 0.05 covers the tuning cuts too, with a
#: smallest stated / true of 1.24 at quick.
KF_SHARE = 0.1
#: L·C of the members a multiple of the identity within this (relative): one dielectric around them. Such cuts
#: give 3e-13 or less; two dielectrics 0.01 apart in Er give 7e-7.
ONE_DIELECTRIC_REL = 1e-9
#: Least stated error of Kf, relative to 1 / speed: the arithmetic's rounding.
KF_ROUNDING = 1e-9

SUPER_QUICK = "super quick level: indicative values, their errors are not a bound"
NO_PLANE = "a member has no 0 V plane facing its full width (a slot, a plane's end, or no plane)"
NOT_CONVERGED = "the mesh levels do not converge"
NOT_REFINED = "the mesh does not refine where the field is"
NEAR_BOX = f"the box's walls take more than {BOX_SHARE_LIMIT:.0%} of a member's charge"


@dataclass(frozen=True)
class CutFeatures:
    """What :func:`matrix_errors` needs of a cut beside its matrices (:func:`cut_features`).

    ``gap_over_width``: the narrowest gap between two members over the narrower one's width; ``mask``: a
    solder mask; ``floating``: floating conductors; ``layers``: the layers the members are on (these four
    describe the cut: the rule treats them alike, the campaign has them all). ``facing_plane``: every member
    has a 0 V conductor facing its full width, above or below. ``c_box_f_per_m``, ``c0_box_f_per_m``: per
    member, its capacitance to the box, with the dielectrics and in vacuum, on the finest mesh of the level.
    ``field_edge_ratio``: the mesh size where the field is (``MeshStats.field_edge_mm``), the finest level's
    over the next one's (None: not checked)."""
    gap_over_width: float
    mask: bool
    floating: int
    layers: int
    facing_plane: bool
    c_box_f_per_m: Tuple[float, ...]
    c0_box_f_per_m: Tuple[float, ...]
    field_edge_ratio: Optional[float] = None


@dataclass(frozen=True, eq=False)
class MatrixErrors:
    """The level's L (H/m) and C (F/m), symmetric, and each term's absolute error; ``error_reliable`` False:
    the errors are not a bound, ``reason`` says why (empty when reliable). ``kf_error_s_per_m``: the absolute
    error of :func:`kf_matrix` of these values, [victim, other]; far less than L's and C's errors give when
    they are taken as independent."""
    l_h_per_m: np.ndarray
    c_f_per_m: np.ndarray
    l_error_h_per_m: np.ndarray
    c_error_f_per_m: np.ndarray
    error_reliable: bool
    reason: str = ""
    kf_error_s_per_m: Optional[np.ndarray] = None


class CouplingTerms(NamedTuple):
    """Kb (no unit), Kf (s/m, signed), their absolute errors, and the victim line's speed."""
    kb: float
    kf_s_per_m: float
    kb_error: float
    kf_error_s_per_m: float
    speed_m_per_s: float


def _bounds(shape) -> Tuple[float, float, float, float]:
    points = getattr(shape, "exterior_mm", None) or (shape.a_mm, shape.b_mm)
    x, z = [p[0] for p in points], [p[1] for p in points]
    return min(x), min(z), max(x), max(z)


def _faces_a_plane(member: Tuple[float, float, float, float], references) -> bool:
    x0, z0, x1, z1 = member
    return any(a <= x0 + WALL_MM and e >= x1 - WALL_MM and (hi <= z0 or lo >= z1)
               for a, lo, e, hi in references)


def cut_features(section: CrossSection, c_box_f_per_m: Sequence[float], c0_box_f_per_m: Sequence[float],
                 field_edge_ratio: Optional[float] = None) -> CutFeatures:
    """The :class:`CutFeatures` of ``section``, whose signal conductors are the members. The capacitances
    to the box are the last column of the finest solve's ``c_to_reference_f_per_m`` and
    ``c0_to_reference_f_per_m``."""
    def shapes(role: str) -> list:
        return [[_bounds(s) for s in c.shapes] for c in section.conductors if c.role == role]

    members, references = shapes(ROLE_SIGNAL), [b for c in shapes(ROLE_REFERENCE) for b in c]
    gaps = [math.hypot(max(a[0] - b[2], b[0] - a[2], 0.0), max(a[1] - b[3], b[1] - a[3], 0.0))
            / min(a[2] - a[0], b[2] - b[0])
            for i, one in enumerate(members) for other in members[i + 1:] for a in one for b in other]
    return CutFeatures(
        gap_over_width=min(gaps, default=math.inf), mask=bool(section.coats),
        floating=len(shapes(ROLE_FLOATING)), layers=len({round(b[1], 6) for m in members for b in m}),
        facing_plane=all(_faces_a_plane(b, references) for m in members for b in m),
        c_box_f_per_m=tuple(float(v) for v in c_box_f_per_m),
        c0_box_f_per_m=tuple(float(v) for v in c0_box_f_per_m), field_edge_ratio=field_edge_ratio)


def _inductance(c0: np.ndarray) -> np.ndarray:
    ell = mu_0 * epsilon_0 * np.linalg.inv(c0)
    return 0.5 * (ell + ell.T)


def _level_change(fine: np.ndarray, coarse: np.ndarray) -> np.ndarray:
    """|fine − coarse| term by term, at least the term's share of its lines' changes (module docstring)."""
    d = np.abs(fine - coarse)
    size, own = np.sqrt(np.diag(fine)), np.sqrt(np.diag(d))
    share = np.maximum(np.abs(fine) / np.outer(size, size), SHARE_FLOOR)
    return np.maximum(d, share * np.outer(own, own))


def _box_part(c_box: np.ndarray) -> np.ndarray:
    """The walls' effect on a capacitance matrix (F/m), from the members' charge on them (see above)."""
    return BOX_FACTOR * math.pi / 16.0 / epsilon_0 * np.outer(c_box, c_box)


def _matrices(by_level: Mapping[str, np.ndarray], names: Sequence[str], what: str, n: int
              ) -> List[np.ndarray]:
    missing = [m for m in names if m not in by_level]
    if missing:
        raise ValueError(f"{what}: mesh {', '.join(missing)} missing (needs {', '.join(names)})")
    out = [np.asarray(by_level[m], dtype=float) for m in names]
    if any(m.shape != (n, n) for m in out):
        raise ValueError(f"{what}: every level must be {n} x {n}, one row per member of the features")
    return [0.5 * (m + m.T) for m in out]


def _falls(levels: Sequence[np.ndarray]) -> bool:
    """Whether every self capacitance falls from the coarser of two meshes to the finer (an energy does)."""
    fine, coarse = np.diag(levels[0]), np.diag(levels[1])
    return bool(np.all(coarse - fine > SAME_LEVEL_REL * fine))


def kf_matrix(l_h_per_m: np.ndarray, c_f_per_m: np.ndarray) -> np.ndarray:
    """Kf (s/m) of every member onto every other, [victim, other], as
    :func:`~coppernicus.engine.si.coupled.coupling` defines it: (Cm Z_v − Lm / Z_a) / 2; 0 on the diagonal."""
    ell, c = np.asarray(l_h_per_m, dtype=float), np.asarray(c_f_per_m, dtype=float)
    z = np.sqrt(np.diag(ell) / np.diag(c))
    kf = 0.5 * (-c * z[:, None] - ell / z[None, :])
    np.fill_diagonal(kf, 0.0)
    return kf


def _kf_independent(ell: np.ndarray, c: np.ndarray, dl: np.ndarray, dc: np.ndarray) -> np.ndarray:
    """The error of :func:`kf_matrix` with every term of L and C off by its own error, at the worst signs."""
    z = np.sqrt(np.diag(ell) / np.diag(c))
    rel = 0.5 * (np.diag(dl) / np.diag(ell) + np.diag(dc) / np.diag(c))
    out = 0.5 * ((dc + np.abs(c) * rel[:, None]) * z[:, None]
                 + (dl + np.abs(ell) * rel[None, :]) / z[None, :])
    np.fill_diagonal(out, 0.0)
    return out


def _kf_from_c(ell: np.ndarray, c: np.ndarray, dc: np.ndarray) -> np.ndarray:
    """The same in one dielectric, where L = με·C⁻¹: only C's terms are off, L follows (first order)."""
    n, inv = len(c), np.linalg.inv(c)
    z, out = np.sqrt(np.diag(ell) / np.diag(c)), np.zeros_like(c)
    for a in range(n):
        for b in range(a, n):
            by_c = np.zeros_like(c)
            by_c[a, b] = by_c[b, a] = dc[a, b]
            by_l = -ell @ by_c @ inv
            rel = 0.5 * (np.diag(by_l) / np.diag(ell) - np.diag(by_c) / np.diag(c))
            out += np.abs(0.5 * ((by_c + c * rel[:, None]) * z[:, None]
                                 + (by_l - ell * rel[None, :]) / z[None, :]))
    np.fill_diagonal(out, 0.0)
    return out


def _one_dielectric(ell: np.ndarray, c: np.ndarray) -> bool:
    lc = ell @ c
    mean = np.trace(lc) / len(lc)
    return bool(np.max(np.abs(lc / mean - np.eye(len(lc)))) <= ONE_DIELECTRIC_REL)


def _kf_error(ell: Sequence[np.ndarray], c: Sequence[np.ndarray], factor: float, value: MatrixErrors,
              box_l: np.ndarray, box_c: np.ndarray) -> np.ndarray:
    """The error of ``value``'s :func:`kf_matrix` (module docstring). ``ell``, ``c``: the levels, finest
    first; ``box_l``, ``box_c``: the box's part of L's and C's errors."""
    l_v, c_v, dl, dc = value.l_h_per_m, value.c_f_per_m, value.l_error_h_per_m, value.c_error_f_per_m
    fine, coarse = kf_matrix(ell[0], c[0]), kf_matrix(ell[1], c[1])
    change = np.abs(fine - coarse)
    falls = np.sqrt(np.abs(np.diag(c[1]) - np.diag(c[0])) / np.diag(c[0]))
    change = np.maximum(np.maximum(change, change.T), np.abs(fine) * np.outer(falls, falls))
    box, all_ = _kf_independent(l_v, c_v, box_l, box_c), _kf_independent(l_v, c_v, dl, dc)
    out = np.minimum(factor * change + KF_SHARE * (all_ - box) + box, all_)
    if all(_one_dielectric(a, b) for a, b in zip(ell, c)):
        out = np.minimum(out, _kf_from_c(l_v, c_v, dc))
    slow = np.sqrt(np.diag(l_v) * np.diag(c_v))
    out = out + KF_ROUNDING * np.sqrt(np.outer(slow, slow))
    np.fill_diagonal(out, 0.0)
    return out


def matrix_errors(c_by_level: Mapping[str, np.ndarray], c0_by_level: Mapping[str, np.ndarray], level: str,
                  features: CutFeatures) -> MatrixErrors:
    """L and C of a cut's members at ``level`` ("full", "quick", "super_quick") with the error of every term
    (module docstring). ``c_by_level`` and ``c0_by_level``: the members' Maxwell matrices (F/m) with the
    dielectrics and in vacuum by mesh ("h", "2h", "4h", "8h"); :data:`LEVEL_MESHES` says which a level needs,
    others are ignored. Raises ValueError for an unknown level, a missing mesh or matrices of another size."""
    if level not in LEVELS:
        raise ValueError(f"level must be one of {LEVELS}, not {level!r}")
    names, n = LEVEL_MESHES[level], len(features.c_box_f_per_m)
    c, c0 = _matrices(c_by_level, names, "C", n), _matrices(c0_by_level, names, "C0", n)
    ell = [_inductance(m) for m in c0]
    factor = LEVEL_FACTOR[level]
    c_box, c0_box = np.asarray(features.c_box_f_per_m), np.asarray(features.c0_box_f_per_m)
    to_l = ell[0] @ c0_box                                 # dL = L·dC0·L / (μ0ε0), dC0 the box part of C0
    box_c, box_l = _box_part(c_box), np.abs(_box_part(to_l)) / (mu_0 * epsilon_0)
    c_error = factor * _level_change(c[0], c[1]) + box_c
    l_error = factor * _level_change(ell[0], ell[1]) + box_l

    c_value, l_value, converged = c[0], ell[0], _falls(c) and _falls(c0)
    if level == "full":
        c_value, how = richardson(c[::-1])
        c0_value, how0 = richardson(c0[::-1])
        l_value = _inductance(c0_value)
        converged = converged and how.reliable and how0.reliable
    share = max(np.max(c_box / np.diag(c[0])), np.max(c0_box / np.diag(c0[0])))
    ratio = features.field_edge_ratio
    reasons = [text for text, there in (
        (SUPER_QUICK, level == "super_quick"), (NO_PLANE, not features.facing_plane),
        (NOT_CONVERGED, not converged), (NOT_REFINED, ratio is not None and ratio > MAX_FIELD_EDGE_RATIO),
        (NEAR_BOX, share > BOX_SHARE_LIMIT)) if there]
    out = MatrixErrors(l_value, c_value, l_error, c_error, not reasons, "; ".join(reasons))
    return replace(out, kf_error_s_per_m=_kf_error(ell, c, factor, out, box_l, box_c))


def coupling_terms(l_h_per_m, c_f_per_m, victim: int, other: int, l_error_h_per_m, c_error_f_per_m
                   ) -> CouplingTerms:
    """Kb and Kf of member ``other`` onto member ``victim`` (indices) with their absolute errors: the largest
    each can move when every term of L and C moves within its own error (infinite when a self term's error is
    as large as the term). Kf's error here takes L's and C's as independent: ``MatrixErrors.kf_error_s_per_m``
    is the useful one."""
    v, o = victim, other
    l_self, c_self = float(l_h_per_m[v][v]), float(c_f_per_m[v][v])
    k_l, k_c = float(l_h_per_m[v][o]) / l_self, -float(c_f_per_m[v][o]) / c_self
    slow = math.sqrt(l_self * c_self)                                                         # 1 / v
    kb, kf = 0.25 * (k_l + k_c), 0.5 * (k_c - k_l) * slow
    dl, dc = float(l_error_h_per_m[v][v]), float(c_error_f_per_m[v][v])
    if dl >= l_self or dc >= c_self:
        return CouplingTerms(kb, kf, math.inf, math.inf, 1.0 / slow)
    ratio_l = (float(l_error_h_per_m[v][o]) + abs(k_l) * dl) / (l_self - dl)
    ratio_c = (float(c_error_f_per_m[v][o]) + abs(k_c) * dc) / (c_self - dc)
    slowest, fastest = math.sqrt((l_self + dl) * (c_self + dc)), math.sqrt((l_self - dl) * (c_self - dc))
    kf_error = 0.5 * ((ratio_l + ratio_c) * slowest + abs(k_c - k_l) * max(slowest - slow, slow - fastest))
    return CouplingTerms(kb, kf, 0.25 * (ratio_l + ratio_c), kf_error, 1.0 / slow)
