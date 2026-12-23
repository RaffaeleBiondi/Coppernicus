"""The aggressors of a victim line (0.7.0): every neighbouring net's weak-coupling estimate of the noise it
puts on the victim, ranked, with the sections responsible. An estimate for the choice of the nets to solve
and for the ones left out; never a verdict by itself.

**The estimate** (:func:`next_peak_v`, :func:`fext_peak_v`; pure functions of a list of :class:`Stretch`).
The aggressor launches a ramp of swing V_A and 0-100 % time t_r; both lines are matched and lossless, the
coupling weak (the formulas and signs of ``tests/si_refs/crosstalk.py``):

    NEXT = max over t of  integral Kb(s) w dV/dt(t - w s) ds        w = 1/v_victim + 1/v_aggressor
    FEXT = sum of Kf(s) ds * V_A / t_r, at most V_A / 2 in size
    peak = max(NEXT, |FEXT|)

A victim whose ends are not matched can see more: a wave doubles at an open receiver. The coupled solve has
the real ends; this estimate does not.

**The coefficients** (:func:`line_couplings`) come from the N x N matrices of the cut, line 0 the victim and
every other net of the coupling window a conductor of the matrix, by the forms for unequal lines of
:func:`~coppernicus.engine.si.coupled.coupling`: Cm goes with the victim's impedance, Lm with the aggressor's,
and each line has its own speed. Kb is taken from the full matrices, whose L holds what reaches the near end
through the lines in between. Kf is the pair's own, every other net at 0 V: from the full matrices it would
hold a part of second order that fades on a long line and would be far too large there. A net that the
window's edge cuts is at 0 V in the cut, as in ``si extract``; its coupling is read from its charge, at the
victim's speed.

**Through other lines** (:func:`through_peak_v`, :func:`relayed_peak_v`; in the errors, never in the peaks).
An aggressor behind another line also reaches the far end through it, as narrow spikes at the ramp's corners,
often larger than its own Kf gives. Two bounds, matched ends, each line's wave scaled by the root of its
impedance; q = sqrt(Z_victim / Z_aggressor) brings them back to volts:

* One cut over a length l. The wave that crosses the line once is exact: the modes of sqrt(L C), with delays
  l x_1 <= l x_2 <= ..., give the victim a step response S that is a staircase of these delays. The answer to
  the ramp is the mean of S over a sliding window of t_r, and the mode vectors are orthogonal, so

      |FEXT| <= min(q V_A / 2, V_A l A / t_r) + V_A |S_end|      A = sum over m of |S_m| (x_(m+1) - x_m)

  S_end, the level after the last mode, is of second order. Over several cuts l A adds up, and the largest
  S_end counts.
* A line b that takes the noise in one cut and passes it on in another. With w the couplings between two lines
  per unit length, sqrt(L C) off its diagonal, the victim gets from b the integral of w_vb dV_b/dt. V_b is
  the mean over t_r of a step response that stays within 1/2 (the modes again, in any row of cuts), so its
  slope is at most V_A / (2 t_r). The same holds seen from the aggressor. Hence, over the whole route,

      |FEXT| <= |Kf's own| + q V_A / (2 t_r) x sum over b of min(sum of |w_vb| l, sum of |w_ba| l)

  This one holds for one line in between; the first holds for any number of them.

``fext_error_v`` holds what the larger bound exceeds |FEXT| by. ``next_error_v`` holds it too: the spikes also
return to the near end, by less (tested, not derived). Both hold NEXT^2 / V_A for the second order of the
direct coupling. The peaks alone set the order: a net strong only through others never takes a stronger direct
neighbour's place in the coupled solve, and counts with its error where it is left out.

Outside the bounds: noise that a line picked up where it does not run in the victim's coupling window, and
passes on beside the victim. ``elsewhere_mm`` says where that can be: the length of the net's tracks outside
the window that has another net's track within half a window, on any layer (0 when it is shorter than half a
window).

**The cuts.** The victim's own sections, in a window of 30 heights over the plane the line faces there (not
over the next copper layer, which may be empty) or of ``window_mm``. The height is the coupled geometry's
(:func:`~coppernicus.engine.si.coupled.line_heights`); where the line faces no plane, the nets beside it have
no reliable error and ``AggressorRanking.unsure`` says why. Not over the clearance hole of a via
(:class:`~coppernicus.engine.si.sections.ViaRim`): the cuts there have the hole, so the estimate holds the
noise, as long as each of its vias' own copper is in them (:func:`_via_counted`).
Each distinct cut solved once on the 8h and the
4h mesh (the super quick level's) through the extraction's cache, as entries of their own kind. The
extraction's batch (``extract_cuts``) does not fit: it keeps only the finer level's matrices, and the error
needs both. The values are the 4h ones; the error is their change from 8h x ``extract.QUICK_FACTOR``. A
section along which the cut varies is halved, each piece taken with its middle cut, until halving moves no
net's noise by ``kb_limit`` of the swing; the last halving's change is added to the error.

**What is not seen** (``unseen_bound_v``) is bounded, not guessed:

* Window edge. The solve's box has 0 V walls at the window's edges and half its width above and below. With
  the line at 1 V and everything else at 0 V, the true potential on those walls is >= 0, so by the maximum
  principle it is >= the solved one everywhere inside: the line's true charge is smaller than the solved one,
  and the charge of each conductor inside is larger. What is left for the copper outside, together with what
  the walls took from the nets inside, is therefore at most the solved charge on the walls. This holds with
  the dielectrics and in vacuum: with b and b0 the walls' shares of the line's charge (over the charge that
  stays inside, a lower limit of the true one), Cm Z_victim of all the copper outside adds up to at most
  b/v and Lm / Z_aggressor to at most b0/v_min, v the victim's speed and v_min that of the slowest dielectric
  of the cut.
* Timing. The nets outside can differ from place to place and switch at any moment, so their peaks add up.
  Over a length l, NEXT adds at most (b/v + b0/v_min)/2 x l/t_r of the swing and FEXT at most the larger of
  the two terms, which is never more. So the bound is the sum of (b/v + b0/v_min)/2 x l/t_r, times the swing:
  the largest swing and the shortest edge of every drive given.
* A cut that cannot be solved counts as b = b0 = 1 (nothing couples more than the line's whole charge).
* ``kb_limit``. A net whose Kb stays under it everywhere is not listed: its own estimate and error are added
  to the bound (a quiet net is always listed and never added).
* Window cap. The window does not grow here, so ``max_window_factor`` plays no part: the bound is that of the
  window used, and falls about as one over its width (``window_mm`` widens it).

The bound holds for NEXT and for |FEXT| each, not for their sum. It is of first order in the coupling, as the
estimate.

**The victim's pads, vias and branches.** ``si extract`` has no section there; this search cuts the track
there too, so that the ranking covers the whole length:

* Over its own pad, via or zone, the cut holds that copper on every layer, the barrel included, as part of the
  line. A larger conductor takes more charge from its neighbours, never less. With the pad's own matrices,
  Cm Z would have the pad's low impedance: the part with Cm is raised by the line's impedance over the pad's
  (the leg's largest). The part of a pad past the track's end counts as more length.
* Two barrels side by side (the victim's own via and another net's) run across the cuts. Along the height they
  share: Cm of two cylinders alone (copper around them lowers it), and the mutual inductance of two straight
  currents (:func:`barrel_mutual_h`), whose returns are not known: the error is 100 %. Noise through a common
  return path (one stitching via for both, a gap in a plane) is in no estimate here, nor in the coupled solve.
* A track of the victim's net off the path (a stub, a test point) is cut as a leg of its own. Its noise splits
  at the joint in a way not worked out here: its NEXT and its |FEXT| both count whole, in both errors. So do
  the legs of a route that lead to another receiver.
* What cannot be cut or solved counts with the line's whole charge in ``unseen_bound_v``: nothing couples
  more.

So no length of track is left out, and none has to be "small": what is not known is a number of volts, and it
is small when a verdict still passes with it.

A net's own pad, barrel, zone or steep track (over 45 degrees) beside the victim is in the cuts as if its
current ran along the line. It need not: the error of Kf there holds the case without any Lm.

**What a coupled section does not hold** (:func:`outside_sections`). The solve of a group couples track beside
track, on the victim's sections. The estimate over the rest of the length is given per net, by the same
formulas: where the net has a pad, a via, a zone, a steep track or a second track beside the victim, over the
victim's own pads, vias and branches, and over a via's clearance hole in the plane.
The two parts are summed peak on peak, as NEXT is a sliding maximum:
that of the whole is at most the sum of the parts'. For the noise through a line in between, a way counts when
at least one of its two couplings is outside. The second order holds the product with the simulated part."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Dict, FrozenSet, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

import numpy as np
import shapely
from scipy.constants import c as C_VACUUM
from scipy.constants import epsilon_0, mu_0

from coppernicus.engine.si import extract as _extract
from coppernicus.engine.si.coupled import (
    NO_FACING_PLANE,
    CoupledGeometry,
    GroupMatrices,
    LineHeight,
    coupling,
    line_heights,
    turn_kb,
)
from coppernicus.engine.si.extract import (
    COARSE_LEVELS,
    QUICK_FACTOR,
    ExtractionCache,
    ExtractorSettings,
    JobProgress,
    cache_key,
    cut_cross_section,
    default_cache,
)
from coppernicus.engine.si.memory_budget import memory_budget
from coppernicus.engine.si.sections import (
    EVENT_TOL_MM,
    ROLE_NEIGHBOUR,
    ROLE_SIGNAL,
    Cancel,
    Cut,
    PathCutter,
    SectionsError,
    ViaRim,
    _arc_of,
    _ArcShape,
    _cut_copper,
    _evaluate,
    _redundant,
    _TrackShape,
    check_cancelled,
    joined_holes,
)
from coppernicus.engine.si.solve_memory import cut_bytes
from coppernicus.engine.si.stackup import DEFAULT_WINDOW_H_FACTOR
from coppernicus.engine.si.topology import BARREL_KINDS, TRACK_KINDS, Path, Step, board_tracks
from coppernicus.engine.si.xsection import CrossSection, resolved, solve
from coppernicus.engine.si.xsection_accuracy import NO_REFERENCE_BOX_SHARE

#: What happens to a ranked net: in the coupled solve, left out of it (over ``max_aggressors``), without a
#: channel with a confirmed driver, or declared quiet by the user.
STATES = ("simulated", "left_out", "no_channel", "quiet")


class Drive(NamedTuple):
    """An aggressor's launched swing (V) and 0-100 % ramp time (s), where they come from, and ``assumed``:
    not confirmed by the user (good for ranking, never for a pass)."""
    swing_v: float
    rise_s: float
    source: str
    assumed: bool


class AggressorSection(NamedTuple):
    """One stretch of a net beside the victim: position on the victim's path (mm), the victim's layer, the
    edge-to-edge gap, Kb, Kf and the noise this stretch alone would give (V, signed far-end). ``path``: the
    victim's leg it is on (its index in the cutters given). Along a via's barrel: ``layer`` "", both ends at
    the via."""
    start_mm: float
    end_mm: float
    layer: str
    gap_mm: float
    kb: float
    kf_s_per_m: float
    next_v: float
    fext_v: float
    path: Optional[int] = None


@dataclass(frozen=True)
class AggressorEstimate:
    """One net's estimate (V; ``fext_v`` signed, ``peak_v`` the larger size of the two). ``next_error_v`` and
    ``fext_error_v``: the absolute errors of ``next_v`` and ``fext_v``, always given by
    :func:`rank_aggressors`, with what can come through other lines (module docstring); ``error_v``: the
    larger one (either can belong to the smaller peak). ``through_v``: the part of both errors that can come
    through other lines. ``elsewhere_mm``: the length over which the net can pick up noise that is in no
    estimate and in no error here (module docstring "Through other lines"); a quiet net too passes it on."""
    net: str
    channel: Optional[str]
    drive: Drive
    next_v: float
    fext_v: float
    peak_v: float
    coupled_length_mm: float
    sections: Tuple[AggressorSection, ...]
    state: str
    error_v: float = 0.0
    error_reliable: bool = True
    next_error_v: Optional[float] = None
    fext_error_v: Optional[float] = None
    through_v: Optional[float] = None
    elsewhere_mm: Optional[float] = None


@dataclass(frozen=True)
class AggressorRanking:
    """``items``: strongest first. ``left_out_total_v``: the sum of the peaks (errors included) of the nets
    that are neither simulated nor quiet; ``unseen_bound_v``: what copper outside the window or under the
    coupling limit can add at most, for NEXT and for |FEXT| each. ``unseen_assumed``: that bound rests on a
    drive the user did not confirm (as an item's ``drive.assumed``: never for a pass). ``unsure``: why the
    window may be too narrow (empty: it is not): then nothing passes, as with a coupled section's. ``trace``:
    what :func:`outside_sections` works from."""
    items: Tuple[AggressorEstimate, ...]
    left_out_total_v: float
    unseen_bound_v: float
    assumptions: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()
    unseen_assumed: bool = False
    unsure: str = ""
    trace: Optional["_Trace"] = field(default=None, repr=False, compare=False)


class Stretch(NamedTuple):
    """A stretch of the victim's line with one aggressor's coupling: its ends (mm along the victim), Kb, Kf
    (s/m, signed), the victim's speed (m/s) and the aggressor's (None: the same). ``through_s_per_m`` and
    ``through_end``: A and |S_end| of the module docstring, "Through other lines"; ``through_level``: q
    there."""
    start_mm: float
    end_mm: float
    kb: float
    kf_s_per_m: float
    speed_m_per_s: float
    other_speed_m_per_s: Optional[float] = None
    through_s_per_m: float = 0.0
    through_end: float = 0.0
    through_level: float = 1.0


#: The cache entries' kind (its number grows whenever a stored value would change).
CACHE_KIND = "aggressors-3"
#: The two mesh levels, coarse first: the super quick level's.
LEVELS = ("8h", "4h")
#: Stretches that touch, on one layer, are reported as one while their gaps are within this ratio (the
#: smallest is reported; a track's round end is then part of it).
SAME_GAP_RATIO = 1.1
#: A section along which the cut varies is halved at most this many times (32 pieces).
MAX_HALVINGS = 5
#: What a net without a channel and without ``other_nets`` is driven by.
ASSUMED_SOURCE = "assumed: the victim's own driver"

_ASSUMPTIONS = (
    "aggressor estimate: weak coupling, lossless lines, both lines matched at both ends, a linear ramp; an "
    "open receiver or a strong driver on the victim can raise the noise above it (a wave doubles at an open "
    "end)",
    "Kb and Kf from the 4h mesh's matrices with every net of the coupling window a conductor (a net cut by "
    f"the window's edge at 0 V); error: the 8h to 4h change x {QUICK_FACTOR:.3g}, plus, where the cut varies "
    "along a section, the change at the last halving, and what can reach the victim through other lines (a "
    "bound, for the length where those lines run beside the victim, in the coupling window)",
    "nets left out add up peak on peak, whatever their timing",
    "any net that is not a reference, the victim's or declared quiet counts as an aggressor, supplies "
    "included",
)


def _trip(s: Stretch) -> float:
    """The round trip of ``s`` (s per mm): out with the aggressor's wave, back with the victim's."""
    return 1e-3 * (1.0 / s.speed_m_per_s + 1.0 / (s.other_speed_m_per_s or s.speed_m_per_s))


# ---- the estimate ---------------------------------------------------------------------------------------


def next_peak_v(stretches: Sequence[Stretch], drive: Drive) -> float:
    """The near-end peak (V) of ``drive`` over ``stretches`` (module docstring): the largest integral of Kb
    over a round-trip delay of one ramp time. The line between two stretches couples nothing and takes the
    speeds of the stretch after it. An ideal step (``rise_s`` 0): the largest Kb x the swing."""
    line = sorted((s for s in stretches if s.end_mm > s.start_mm), key=lambda s: (s.start_mm, s.end_mm))
    if not line:
        return 0.0
    if drive.rise_s <= 0:
        return max(s.kb for s in line) * drive.swing_v
    at, total = [0.0], [0.0]                    # round-trip delay (s) and the integral of Kb up to it
    end = line[0].start_mm
    for s in line:
        if s.start_mm > end:
            at.append(at[-1] + (s.start_mm - end) * _trip(s))
            total.append(total[-1])
        width = (s.end_mm - s.start_mm) * _trip(s)
        at.append(at[-1] + width)
        total.append(total[-1] + s.kb * width)
        end = s.end_mm
    x, y = np.array(at), np.array(total)        # piecewise linear: the best window starts or ends on a break
    starts = np.concatenate([x, x - drive.rise_s])
    return float(np.max(np.interp(starts + drive.rise_s, x, y) - np.interp(starts, x, y))
                 * drive.swing_v / drive.rise_s)


def fext_peak_v(stretches: Sequence[Stretch], drive: Drive) -> float:
    """The far-end peak (V, signed) of ``drive`` over ``stretches`` (module docstring): stretches of opposite
    signs cancel; at most half the swing."""
    total = math.fsum(s.kf_s_per_m * (s.end_mm - s.start_mm) * 1e-3 for s in stretches)
    half = drive.swing_v / 2.0
    if drive.rise_s <= 0:
        return math.copysign(half, total) if total else 0.0
    return max(-half, min(half, total * drive.swing_v / drive.rise_s))


def through_peak_v(stretches: Sequence[Stretch], drive: Drive) -> float:
    """The most (V, a size) that ``drive`` puts on the victim's far end over ``stretches``, other lines' part
    included (module docstring "Through other lines")."""
    if not stretches:
        return 0.0
    area = math.fsum(s.through_s_per_m * (s.end_mm - s.start_mm) * 1e-3 for s in stretches)
    most = 0.5 * max(s.through_level for s in stretches)
    once = most if drive.rise_s <= 0 else min(most, area / drive.rise_s)
    return drive.swing_v * (once + max(s.through_end for s in stretches))


#: Between two lines, by name, |sqrt(L C)| off its diagonal (s/m), or its sum over a route (s). Both ways.
Links = Dict[str, Dict[str, float]]
#: The victim's line in :data:`Links`.
LINE = ""
#: A link under this share of the victim's delay is not kept.
LINK_LIMIT = 1e-4


def relayed_peak_v(links_s: Links, net: str, level: float, drive: Drive) -> float:
    """The most (V, a size) that ``drive`` on ``net`` puts on the victim's far end through one line in between
    (module docstring "Through other lines"): ``links_s`` summed over the route (s), ``level`` its q."""
    mine, line = links_s.get(net, {}), links_s.get(LINE, {})
    both = math.fsum(min(x, line[b]) for b, x in mine.items() if b in line and b != net)
    return 0.5 * level * drive.swing_v * both / drive.rise_s


class LineCouplings(NamedTuple):
    """Every conductor's coupling onto conductor 0 (whose own entries of ``kb``, ``kf_s_per_m``, A and |S_end|
    are 0), and every conductor's speed (m/s): the fields of :class:`Stretch`. ``links_s_per_m``: w between
    every two conductors (module docstring "Through other lines"; the diagonal is 0)."""
    kb: np.ndarray
    kf_s_per_m: np.ndarray
    speed_m_per_s: np.ndarray
    through_s_per_m: np.ndarray
    through_end: np.ndarray
    through_level: np.ndarray
    links_s_per_m: np.ndarray


def _exact(c: np.ndarray, c0: np.ndarray) -> GroupMatrices:
    """The matrices as :func:`~coppernicus.engine.si.coupled.coupling` takes them, without errors."""
    none = np.zeros_like(c)
    return GroupMatrices(tuple(map(str, range(len(c)))), mu_0 * epsilon_0 * np.linalg.inv(c0), c, none, none,
                         True, LEVELS[-1])


def _through(c: np.ndarray, c0: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """A (s/m), |S_end| and q of every conductor onto conductor 0, and w between every two (module docstring
    "Through other lines")."""
    c, c0 = 0.5 * (c + c.T), 0.5 * (c0 + c0.T)
    ell = mu_0 * epsilon_0 * np.linalg.inv(c0)
    root = np.linalg.cholesky(0.5 * (ell + ell.T))
    squared, turn = np.linalg.eigh(root.T @ c @ root)
    slow, modes = np.sqrt(squared), root @ turn                 # L C = modes diag(slow^2) modes^-1
    back = np.linalg.inv(modes)
    line_z = (modes / slow) @ back @ ell
    z = np.sqrt(np.diag(ell) / np.diag(c))
    own_z = np.diag(z)
    reflected = (line_z - own_z) @ np.linalg.inv(line_z + own_z)
    one = np.eye(len(c))
    steps = np.cumsum(((one - reflected)[0] @ modes)[:, None] * (back @ (one + reflected)), axis=0)
    area, end = np.diff(slow) @ np.abs(steps[:-1]), np.abs(steps[-1])
    area[0] = end[0] = 0.0
    links = np.abs((modes * slow) @ back) * np.sqrt(z[None, :] / z[:, None])
    np.fill_diagonal(links, 0.0)
    return area, end, np.sqrt(z[0] / z), 0.5 * (links + links.T)


def line_couplings(c_f_per_m, c0_f_per_m) -> LineCouplings:
    """The coupling of every conductor onto conductor 0, from the Maxwell capacitance matrices with the
    dielectrics and in vacuum (module docstring "The coefficients" and "Through other lines")."""
    c, c0 = np.asarray(c_f_per_m, dtype=float), np.asarray(c0_f_per_m, dtype=float)
    n, whole = len(c), _exact(c, c0)
    kb, kf = np.zeros(n), np.zeros(n)
    for j in range(1, n):
        two = np.ix_([0, j], [0, j])
        kb[j] = coupling(whole, "0", str(j)).kb
        kf[j] = coupling(_exact(c[two], c0[two]), "0", "1").kf_s_per_m
    return LineCouplings(kb, kf, 1.0 / np.sqrt(np.diag(whole.l_h_per_m) * np.diag(c)), *_through(c, c0))


# ---- one cut --------------------------------------------------------------------------------------------


class _Terms(NamedTuple):
    """One net's Kb and Kf (s/m) in a cut, their errors, its speed (m/s), and its ``through`` terms, the
    first two with their errors in them (fields of :class:`Stretch`)."""
    kb: float
    kf: float
    kb_error: float
    kf_error: float
    speed: float
    through: float
    through_end: float
    through_level: float


#: A net that a cut does not hold.
_NONE = _Terms(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)


class _CutCoupling(NamedTuple):
    """A solved cut: the victim's speed, ``unseen`` = (b/v + b0/v_min)/2 (s/m) of the module docstring with
    its error, whether the line has no reference, each net's terms, the ``links`` (s/m, errors in them)
    and the victim's impedance."""
    speed_m_per_s: float
    unseen: float
    no_reference: bool
    nets: Dict[str, _Terms]
    links: Links
    z_ohm: float


def _slowest(cut: Cut) -> float:
    """1 / speed (s/m) in the cut's densest dielectric: no line there is slower."""
    return math.sqrt(max([1.0] + [b.epsilon_r for b in cut.dielectrics]
                         + [m.epsilon_r for m in cut.masks])) / C_VACUUM


def _with_held(m: np.ndarray, to_held: np.ndarray, scale: float) -> np.ndarray:
    """``m`` with one more conductor, whose charge from each line is ``to_held``: its own term ``scale`` times
    the victim's."""
    return np.block([[m, -to_held[:, None]], [-to_held[None, :], np.array([[scale * m[0, 0]]])]])


class _Level(NamedTuple):
    """A cut on one mesh level. ``nets``: Kb, Kf, speed and the three ``through`` terms; ``links``: by two
    names in order, the victim's :data:`LINE`; the rest as :class:`_CutCoupling`."""
    speed_m_per_s: float
    unseen: float
    no_reference: bool
    nets: Dict[str, Tuple[float, ...]]
    links: Dict[Tuple[str, str], float]
    z_ohm: float


def _one_line(section: CrossSection, net: str) -> CrossSection:
    """``section`` with the line's own other copper (a pad, a via) part of the line."""
    line, *others = section.conductors
    own = [c for c in others if c.net == net]
    if not own:
        return section
    if any(c.role != ROLE_SIGNAL for c in own):
        raise ValueError(f"the copper of {net} at the line reaches the coupling window's edge")
    line = replace(line, shapes=line.shapes + tuple(x for c in own for x in c.shapes))
    return replace(section, conductors=(line, *(c for c in others if c.net != net)))


def _solve_level(cut: Cut, settings: ExtractorSettings, level: str) -> _Level:
    """``cut`` solved on one mesh level."""
    built = cut_cross_section(cut, settings)
    built = replace(built, section=_one_line(built.section, cut.signal.net))
    r = solve(built.section, resolved(built.section, settings.mesh).refined(COARSE_LEVELS[level]))
    c, c0 = r.c_f_per_m, r.c0_f_per_m
    ref, ref0 = r.c_to_reference_f_per_m[0], r.c0_to_reference_f_per_m[0]
    k = line_couplings(c, c0)
    speed = float(k.speed_m_per_s[0])
    nets = {str(r.nets[j]): (max(float(k.kb[j]), 0.0), *(float(x[j]) for x in k[1:-1]))
            for j in range(1, len(r.names))}
    names = [LINE, *(str(r.nets[j]) for j in range(1, len(r.names)))]
    links = {(min(a, b), max(a, b)): float(k.links_s_per_m[i, j])
             for i, a in enumerate(names) for j, b in enumerate(names[:i])}
    net_of = {k.name: k.net for k in built.section.conductors}
    for name in built.held:                     # cut by the window's edge: a reference, read by its charge
        if net_of[name] is not None:            # (a floating island is no aggressor)
            j = r.reference_names.index(name)
            kc, kl = float(ref[j] / c[0, 0]), float(ref0[j] / c0[0, 0])
            # Through other lines: a line of the victim's speed, and of its impedance or a lower one where the
            # charge it takes from the lines asks for it.
            q, q0 = r.c_to_reference_f_per_m[:, j], r.c0_to_reference_f_per_m[:, j]
            scale = max(1.0, 1.1 * float(q.sum()) / c[0, 0], 1.1 * float(q0.sum()) / c0[0, 0])
            area, end, high, w = _through(_with_held(c, q, scale), _with_held(c0, q0, scale))
            net = str(net_of[name])
            nets[net] = (0.25 * (kc + kl), (kc - kl) / (2.0 * speed), speed, float(area[-1]), float(end[-1]),
                         float(high[-1]))
            links.update({(min(a, net), max(a, net)): float(x) for a, x in zip(names, w[-1])})
    b, b0 = (min(1.0, max(0.0, q) / (own - q)) if own > q else 1.0
             for q, own in ((float(ref[-1]), float(c[0, 0])), (float(ref0[-1]), float(c0[0, 0]))))
    return _Level(speed, 0.5 * (b / speed + b0 * _slowest(cut)),
                  bool(ref[-1] / ref.sum() > NO_REFERENCE_BOX_SHARE), nets, links,
                  1.0 / (speed * float(c[0, 0])))


def _terms(coarse: Sequence[float], fine: Sequence[float]) -> _Terms:
    """One net's terms from both levels' :func:`_solve_level` values."""
    off = [QUICK_FACTOR * abs(a - b) for a, b in zip(fine, coarse)]
    kb, kf, speed, through, end, high = fine
    return _Terms(kb, kf, off[0], off[1], speed, through + off[3], end + off[4], high)


def _coupling_job(cut: Cut, settings: ExtractorSettings) -> dict:
    """A cut's cache entry (:func:`_stored` reads it): both levels solved. Also a pool worker's job."""
    def both(c: Cut):
        return [_solve_level(c, settings, level) for level in LEVELS]
    try:
        coarse, fine = both(cut)
    except RuntimeError as first:
        if not _extract._mesher_refused(first):
            raise
        try:                                    # once: the copper on the mesher's grid, as an extraction
            coarse, fine = both(_extract._snapped(cut.oriented()))
        except (ValueError, RuntimeError):
            raise first from None
    links = {ab: w + QUICK_FACTOR * abs(w - coarse.links[ab]) for ab, w in fine.links.items()}
    return {"speed_m_per_s": fine.speed_m_per_s, "z_ohm": fine.z_ohm, "no_reference": fine.no_reference,
            "unseen": min(_slowest(cut), fine.unseen + QUICK_FACTOR * abs(fine.unseen - coarse.unseen)),
            "nets": {n: list(_terms(coarse.nets[n], mine)) for n, mine in fine.nets.items()},
            "links": [[a, b, w] for (a, b), w in links.items() if w * fine.speed_m_per_s >= LINK_LIMIT]}


def _stored(d: Optional[dict]) -> Optional[_CutCoupling]:
    """A cache entry's coupling, None when it is not one (a miss)."""
    try:
        nets = {str(n): _Terms(*(float(x) for x in v)) for n, v in d["nets"].items()}     # type: ignore[index]
        links: Links = {}
        for a, b, w in d["links"]:                                                        # type: ignore[index]
            links.setdefault(str(a), {})[str(b)] = links.setdefault(str(b), {})[str(a)] = float(w)
        out = _CutCoupling(float(d["speed_m_per_s"]), float(d["unseen"]),                 # type: ignore[index]
                           bool(d["no_reference"]), nets, links, float(d["z_ohm"]))       # type: ignore[index]
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    ok = out.speed_m_per_s > 0 and 0.0 < out.z_ohm < math.inf and 0.0 <= out.unseen < math.inf and all(
        t.speed > 0 and all(math.isfinite(x) for x in t) for t in nets.values()) and all(
        math.isfinite(w) for mine in links.values() for w in mine.values())
    return out if ok else None


class _Solver:
    """Every distinct cut solved once, through ``cache``: ``done`` by cut key, ``failed`` why the others are
    not. One pool of ``runner`` for every batch."""

    def __init__(self, settings: ExtractorSettings, cache: ExtractionCache, runner: _extract._Runner):
        self.settings, self.cache, self.runner = settings, cache, runner
        self.done: Dict[str, _CutCoupling] = {}
        self.failed: Dict[str, str] = {}

    def run(self, cuts: Sequence[Cut], stage: str) -> None:
        todo: Dict[str, Tuple[str, Cut]] = {}           # cut key -> (cache key, cut)
        hits = 0
        for cut in cuts:
            if cut.key in self.done or cut.key in self.failed or cut.key in todo:
                continue
            key = cache_key(cut, self.settings, kind=CACHE_KIND)
            stored = _stored(self.cache.get(key))
            if stored is None:
                todo[cut.key] = (key, cut)
            else:
                self.done[cut.key] = stored
                hits += 1
        entries = list(todo.values())
        tick = self.runner.counter(stage, "cuts", hits + len(todo), hits)

        def finished(i: int, entry, err) -> None:       # stored as it finishes: a stop keeps it
            if err is None:
                self.cache.put(entries[i][0], entry)
            if tick is not None:
                tick()
        results, _ = self.runner.map(_coupling_job, [(c, self.settings) for _, c in entries], finished)
        for key, (entry, err) in zip(todo, results):
            got = None if err is not None else _stored(entry)           # type: ignore[arg-type]
            if got is None:
                self.failed[key] = str(err) if err is not None else "a result that is not finite"
            else:
                self.done[key] = got


def _workers(asked: int, cuts: Sequence[Cut], settings: ExtractorSettings) -> int:
    """``asked`` workers, or fewer when that many of the largest solve would not fit the memory budget."""
    budget = memory_budget().solves_bytes if asked > 1 and len(cuts) > 1 else None
    if budget is None:
        return asked
    largest = max(cut_bytes(c, settings.mesh, COARSE_LEVELS[LEVELS[-1]]) for c in cuts)
    return max(1, min(asked, int(budget // largest)))


# ---- the search -----------------------------------------------------------------------------------------


class _Place(NamedTuple):
    """A stretch of a leg (mm along it) taken with one kind of cut: a section, or a region (the track over the
    line's own pad, via or branch; ``region``). ``cut``: its middle cut; ``items``: the line's own copper
    that a region's cuts hold as part of the line; ``more``: how much longer that copper is than the track in
    it (>= 1)."""
    start_mm: float
    end_mm: float
    layer: str
    window_mm: Optional[float]
    cut: Cut
    uniform: bool
    region: bool = False
    items: FrozenSet[str] = frozenset()
    more: float = 1.0


def _own_cut(cutter: PathCutter, window_mm: Optional[float], path_mm: float, items: FrozenSet[str]) -> Cut:
    """The cut at ``path_mm`` with the line's own pads, vias and zones of ``items`` in it, as copper of the
    line's net: the solve makes them one with the line (:func:`_one_line`)."""
    cut = cutter.cut(path_mm, window_mm)
    k, s = cutter.locate(path_mm)
    frame, lo, hi, _, _ = cutter._piece(k, window_mm)
    shapes = [x for x in cutter._copper_at(window_mm).own if x.item in items]
    line, others = cut.signal, []
    for c in _cut_copper({}, _evaluate(frame, s, shapes, lo, hi), lambda _: ROLE_NEIGHBOUR):
        if c.layer == line.layer and c.u0_mm <= line.u1_mm and c.u1_mm >= line.u0_mm:
            line = replace(line, u0_mm=min(line.u0_mm, c.u0_mm), u1_mm=max(line.u1_mm, c.u1_mm))
        else:
            others.append(c)
    return Cut(line, cut.copper + tuple(others), cut.dielectrics, cut.window_mm, cut.masks)


def _past_the_end_mm(cutter: PathCutter, items: FrozenSet[str], at_start: bool) -> float:
    """How far the line's own copper of ``items`` reaches past the path's start or end (mm)."""
    k = 0 if at_start else len(cutter.track_pieces) - 1
    frame = cutter._piece(k, None)[0]
    p, n = frame.line(0.0 if at_start else cutter.track_pieces[k][0].length_mm)
    way = np.array([n[1], -n[0]]) * (-1.0 if at_start else 1.0)
    return max([0.0, *(float((np.array([x, y]) - p) @ way) for c in cutter._copper_at(None).own
                       if c.item in items for x in c.bbox[::2] for y in c.bbox[1::2])])


def _via_counted(rim: ViaRim, leg: int, own: Set[str], cutter: PathCutter, spans: Mapping[str, Sequence]
                 ) -> bool:
    """Whether nothing of the vias in the hole ``rim`` is missing from the estimate: each is the victim's, or
    of a reference net (at 0 V), or its copper is in the victim's cuts there (``spans``)."""
    return all(net in own or net in cutter._refs or any(
        s.start_mm < rim.end_mm and s.end_mm > rim.start_mm
        for x in spans.get(net, ()) if x.leg == leg and not x.barrel for s in x.stretches)
        for net in rim.nets)


def _windows(cutter: PathCutter, heights: Sequence[LineHeight]) -> List[Tuple[float, float, Optional[float]]]:
    """The window (mm each side; None: the layer's default) stretch by stretch of a leg's sections:
    ``DEFAULT_WINDOW_H_FACTOR`` heights over the plane that the line faces there, the coupled geometry's rule;
    never under the default."""
    out: List[Tuple[float, float, Optional[float]]] = []
    for x in heights:
        wide = DEFAULT_WINDOW_H_FACTOR * x.height_mm
        for s in cutter.sections_over(None, x.start_mm, x.end_mm):
            a, b = max(s.start_mm, x.start_mm), min(s.end_mm, x.end_mm)
            w = None if wide <= cutter.layer_window_mm(s.layer_id) * (1 + 1e-3) else round(wide, 3)
            if out and out[-1][1:] == (a, w):
                out[-1] = (out[-1][0], b, w)
            else:
                out.append((a, b, w))
    return out


def _places(cutter: PathCutter, window_mm: Optional[float], heights: Sequence[LineHeight]) -> List[_Place]:
    """The whole track of a leg: its sections, and its regions piece by piece, at ``window_mm`` or at
    :func:`_windows`' (a region: the widest of the stretches at its ends)."""
    walk = cutter.default
    windows = [(0.0, walk.track_length_mm, window_mm)] if window_mm is not None else _windows(cutter, heights)
    out = []
    for lo, hi, w in windows:
        for s in cutter.sections_over(w, lo, hi):
            a, b = max(s.start_mm, lo), min(s.end_mm, hi)
            if b - a > EVENT_TOL_MM:
                whole = s.uniform or b - a >= s.end_mm - s.start_mm - EVENT_TOL_MM
                out.append(_Place(a, b, s.layer, w, s.cut if whole else cutter.cut(0.5 * (a + b), w),
                                  s.uniform))
    for r in walk.regions:
        length = r.length_mm
        beside = [w for a, b, w in windows if a <= r.end_mm + EVENT_TOL_MM and b >= r.start_mm - EVENT_TOL_MM]
        window_mm = max(beside, key=lambda w: w or 0.0, default=None)
        if length <= EVENT_TOL_MM:
            continue
        items = frozenset(r.items) | {i for mine in r.node_items for i in mine}
        first, last = r.start_mm <= EVENT_TOL_MM, r.end_mm >= walk.track_length_mm - EVENT_TOL_MM
        past = sum(_past_the_end_mm(cutter, items, at_start) for at_start in [True] * first + [False] * last)
        for e, _, at in cutter.track_pieces:
            a, b = max(r.start_mm, at), min(r.end_mm, at + e.length_mm)
            if b - a > EVENT_TOL_MM:
                out.append(_Place(a, b, cutter.layer(e.layer_id).name, window_mm,
                                  _own_cut(cutter, window_mm, 0.5 * (a + b), items), False, True, items,
                                  1.0 + past / length))
    return sorted(out, key=lambda p: p.start_mm)


def _branches(cutters: Sequence[PathCutter], cancelled: Cancel) -> Tuple[List[PathCutter], float]:
    """The tracks of the victim's nets that no leg walks, as legs of their own (a stub, a test point's track),
    and the length (mm) of those that cannot be cut."""
    out, lost = [], 0.0
    graphs = {id(c._graph): c for c in cutters}
    for c in graphs.values():
        graph = c._graph
        walked = {st.edge.id for x in cutters if x._graph is graph for st in x._path.steps}
        spare = [e for e in graph.edges if e.id not in walked]
        thin = _redundant(graph, walked, [e for e in spare if e.kind in TRACK_KINDS])
        left = {e.id for e in spare if e.id not in thin}
        reached = [n for x in cutters if x._graph is graph for n in x._path.nodes]
        while reached:
            at = node = reached[-1]
            steps: List[Step] = []
            nodes = [at]
            while True:
                ways = [e for e in graph.incident(node) if e.id in left]
                if not ways:
                    break
                e = min(ways, key=lambda e: (e.kind not in TRACK_KINDS, e.id))
                left.discard(e.id)
                steps.append(Step(e, e.a == node))
                node = e.b if e.a == node else e.a
                nodes.append(node)
            if not steps:
                reached.pop()
                continue
            reached += nodes
            track = math.fsum(s.edge.length_mm for s in steps if s.edge.kind in TRACK_KINDS)
            if track <= EVENT_TOL_MM:
                continue
            path = Path(tuple(nodes), tuple(steps), track,
                        math.fsum(s.edge.length_mm for s in steps if s.edge.kind in BARREL_KINDS), True)
            try:
                out.append(PathCutter(c._board, graph, path, c._reference_input, c._stackup, cancelled,
                                      store=c.store))
            except SectionsError:
                lost += track
    return out, lost


class _Piece(NamedTuple):
    """A piece of a place taken with its middle cut (mm along its leg); ``off``: by net, how far Kb, Kf,
    A and |S_end| moved when the piece twice as long was halved."""
    start_mm: float
    end_mm: float
    cut: Cut
    off: Mapping[str, Tuple[float, ...]] = {}


def _halved(whole: _CutCoupling, halves: Sequence[_CutCoupling]) -> Dict[str, Tuple[float, ...]]:
    """By net, the change of Kb, Kf, A and |S_end| from a piece's middle cut to the mean of its
    halves' middle cuts."""
    out = {}
    for net in {n for got in (whole, *halves) for n in got.nets}:
        w, a, b = (got.nets.get(net, _NONE) for got in (whole, *halves))
        out[net] = tuple(abs((y + z) / 2 - x) for x, y, z in (
            (w.kb, a.kb, b.kb), (w.kf, a.kf, b.kf), (w.through, a.through, b.through),
            (w.through_end, a.through_end, b.through_end)))
    return out


def _pieces(cutters: Sequence[PathCutter], places: Sequence[Sequence[_Place]], rise_s: float,
            solver: _Solver) -> List[List[List[_Piece]]]:
    """Per leg and place, its pieces, every cut solved. A place along which the cut varies is halved until
    halving moves no net's noise by ``kb_limit`` of the swing (at an edge of ``rise_s``), at most
    :data:`MAX_HALVINGS` times and never into pieces under ``min_segment_mm``."""
    out: List[List[List[_Piece]]] = [[[] for _ in leg] for leg in places]
    shortest, limit = 2.0 * solver.settings.min_segment_mm, solver.settings.kb_limit
    solver.run([s.cut for leg in places for s in leg], "aggressor search")
    todo = []                                   # (leg, place, piece) still to be halved
    for i, leg in enumerate(places):
        for k, s in enumerate(leg):
            piece = _Piece(s.start_mm, s.end_mm, s.cut)
            if s.uniform or s.end_mm - s.start_mm < shortest:
                out[i][k].append(piece)
            else:
                todo.append((i, k, piece))
    for depth in range(1, MAX_HALVINGS + 1):
        asked: Dict[int, List[Tuple[float, Optional[float], Optional[float]]]] = {}
        spans = []
        for i, k, p in todo:
            mid = 0.5 * (p.start_mm + p.end_mm)
            two = ((p.start_mm, mid), (mid, p.end_mm))
            spans.append(two)
            asked.setdefault(i, []).extend((0.5 * (a + b), places[i][k].window_mm, None) for a, b in two)
        for i, req in asked.items():
            cutters[i].cuts(req)                    # all at once; asked again below, they are kept
        halves = [[_Piece(a, b, _own_cut(cutters[i], at.window_mm, 0.5 * (a + b), at.items) if at.region
                          else cutters[i].cut(0.5 * (a + b), at.window_mm)) for a, b in two]
                  for (i, at, two) in ((i, places[i][k], two) for (i, k, _), two in zip(todo, spans))]
        solver.run([h.cut for two in halves for h in two], f"aggressor search, halving {depth}")
        again = []
        for (i, k, p), two in zip(todo, halves):
            whole, got = solver.done.get(p.cut.key), [solver.done.get(h.cut.key) for h in two]
            known = whole is not None and None not in got
            off = _halved(whole, got) if known else {}                      # type: ignore[arg-type]
            length = 1e-3 * (p.end_mm - p.start_mm)
            rough = not known or any(
                max(dkb * min(1.0, 2.0 * length / (whole.speed_m_per_s * rise_s)),      # type: ignore[union-attr]
                    dkf * length / rise_s) > limit for dkb, dkf, *_ in off.values())
            if rough and depth < MAX_HALVINGS and p.end_mm - p.start_mm >= 2.0 * shortest:
                again += [(i, k, h) for h in two]
            else:
                out[i][k] += [h._replace(off=off) for h in two]
        todo = again
        if not todo:
            break
    for leg in out:
        for mine in leg:
            mine.sort(key=lambda p: p.start_mm)
    return out


def _gap_mm(cut: Cut, net: str) -> float:
    """The smallest edge-to-edge distance in the cut from the line's copper to ``net``'s."""
    line = [cut.signal, *(c for c in cut.copper if c.net == cut.signal.net)]
    return min(math.hypot(max(c.u0_mm - s.u1_mm, s.u0_mm - c.u1_mm, 0.0),
                          max(c.z0_mm - s.z1_mm, s.z0_mm - c.z1_mm, 0.0))
               for s in line for c in cut.copper if c.role == ROLE_NEIGHBOUR and c.net == net)


#: A track's chord in a cut, over its width, at the steepest angle that is beside the line (45 degrees).
_WIDEST_CHORD = math.sqrt(2.0) * (1.0 + 1e-6)


def _single_tracks(cutter: PathCutter, window_mm: Optional[float], path_mm: float) -> Set[str]:
    """The nets that are one track beside the line in the cut at ``path_mm``, within 45 degrees of it, and
    nothing else: no pad, no barrel, no zone, no second track. Only such copper is in a coupled section."""
    k, s = cutter.locate(path_mm)
    frame, lo, hi, shapes, tree = cutter._piece(k, window_mm)
    p, d = frame.line(s)
    if tree is not None:
        shapes = [shapes[i] for i in tree.query(shapely.linestrings([p + lo * d, p + hi * d]))]
    found: Dict[str, List[Tuple[str, float, float]]] = {}
    other = set()
    for x in shapes:
        for a, b in x.chords(p, d, lo, hi):
            if not isinstance(x, (_TrackShape, _ArcShape)) or not x.layer or b - a > 2 * x.r * _WIDEST_CHORD:
                other.add(x.net)
            found.setdefault(x.net, []).append((x.layer, a, b))
    for net, mine in found.items():
        mine.sort()
        end = mine[0][2]
        for (la, _, _), (lb, a, b) in zip(mine, mine[1:]):
            if la != lb or a > end + EVENT_TOL_MM:
                other.add(net)
            end = max(end, b)
    return set(found) - other


class _Span(NamedTuple):
    """One net along one place of a leg: the pieces' stretches and the errors' (mm along the leg), and per
    piece whether the net is a single track there (:func:`_single_tracks`). ``barrel``: along a via's barrel,
    at the leg position of its first stretch's start. ``more``: the place's, a length held in the stretches'
    couplings."""
    leg: int
    layer: str
    gap_mm: float
    stretches: Tuple[Stretch, ...]
    errors: Tuple[Stretch, ...]
    single: Tuple[bool, ...]
    barrel: bool = False
    more: float = 1.0

    @property
    def kb(self) -> float:
        """The largest Kb."""
        return max(s.kb for s in self.stretches) / self.more


def _shifted(stretches: Sequence[Stretch], by_mm: float) -> List[Stretch]:
    return [s._replace(start_mm=s.start_mm + by_mm, end_mm=s.end_mm + by_mm) for s in stretches]


def _mean(stretches: Sequence[Stretch], k: int) -> float:
    """The length-weighted mean of field ``k``."""
    return (math.fsum(s[k] * (s.end_mm - s.start_mm) for s in stretches)
            / math.fsum(s.end_mm - s.start_mm for s in stretches))


def _span(leg: int, place: _Place, net: str, solved: Sequence[Tuple[_Piece, _CutCoupling]],
          single: Sequence[Set[str]], line_z_ohm: Optional[float]) -> _Span:
    """The net's span (module docstring "The victim's pads, vias and branches" for a region)."""
    stretches, errors = [], []
    for (p, got), alone in zip(solved, single):
        t, (dkb, dkf, darea, dend) = got.nets.get(net, _NONE), p.off.get(net, (0.0, 0.0, 0.0, 0.0))
        up = max(1.0, line_z_ohm / got.z_ohm) if place.region and line_z_ohm else 1.0
        s = Stretch(p.start_mm, p.end_mm, t.kb, t.kf, got.speed_m_per_s, t.speed or None, t.through + darea,
                    t.through_end + dend, t.through_level)
        trip = 1e3 * _trip(s)
        electric, magnetic = trip * s.kb + s.kf_s_per_m, trip * s.kb - s.kf_s_per_m     # Cm Zv, Lm / Za
        dkb, dkf = t.kb_error + dkb, t.kf_error + dkf
        if up > 1.0:
            s = s._replace(kb=(up * electric + magnetic) / (2 * trip),
                           kf_s_per_m=(up * electric - magnetic) / 2,
                           through_s_per_m=up * s.through_s_per_m, through_end=min(1.0, up * s.through_end))
        if net not in alone:                    # its current need not run along the line: no Lm then
            dkf += 0.5 * abs(magnetic)
        s = s._replace(kb=place.more * s.kb, kf_s_per_m=place.more * s.kf_s_per_m,
                       through_s_per_m=place.more * s.through_s_per_m)
        stretches.append(s)
        errors.append(s._replace(kb=place.more * up * dkb, kf_s_per_m=place.more * up * dkf))
    return _Span(leg, place.layer, min(_gap_mm(p.cut, net) for p, got in solved if net in got.nets),
                 tuple(stretches), tuple(errors), tuple(net in alone for alone in single),
                 more=place.more)


# ---- barrels --------------------------------------------------------------------------------------------


class _Barrel(NamedTuple):
    """A via's or plated pad's barrel: its net, centre (mm), radius and z range (mm)."""
    net: str
    xy_mm: Tuple[float, float]
    radius_mm: float
    z_mm: Tuple[float, float]


def barrel_mutual_h(a_mm: Tuple[float, float], b_mm: Tuple[float, float], distance_mm: float) -> float:
    """The mutual inductance (H) of two parallel straight currents over the z ranges ``a_mm`` and ``b_mm``,
    ``distance_mm`` apart: Neumann's double integral, the returns not counted."""
    def f(x: float) -> float:
        return x * math.asinh(x / distance_mm) - math.hypot(x, distance_mm)
    (a0, a1), (b0, b1) = a_mm, b_mm
    return 1e-3 * mu_0 / (4 * math.pi) * (f(a1 - b0) + f(a0 - b1) - f(a0 - b0) - f(a1 - b1))


def _barrels(cutter: PathCutter) -> List[_Barrel]:
    """Every barrel of the board, by the copper it joins."""
    z = {c.id: (c.z_bottom_mm, c.z_top_mm) for c in cutter._cu}
    out = []
    for net, xy, drill, layers in (
            *((v.net, v.position, (v.drill_mm, v.drill_mm), v.layers) for v in cutter._snap.vias),
            *((p.net, p.position, p.drill_mm, list(p.shapes)) for p in cutter._snap.pads
              if p.pad_type == "pth")):
        ends = [z[i] for i in layers if i in z]
        if net and len(ends) > 1 and max(drill) > 0:
            out.append(_Barrel(net, (float(xy[0]), float(xy[1])), 0.5 * max(drill),
                               (min(a for a, _ in ends), max(b for _, b in ends))))
    return out


def _barrel_spans(leg: int, cutter: PathCutter, every: Sequence[_Barrel], reach_mm: float,
                  line_z_ohm: float) -> List[Tuple[str, _Span]]:
    """Along each barrel that the leg goes through, every other net's barrel within ``reach_mm`` (module
    docstring "The victim's pads, vias and branches")."""
    out: List[Tuple[str, _Span]] = []
    refs, at = set(cutter._refs), 0.0
    slow = max(math.sqrt(b.epsilon_r) for b in cutter._bands) / C_VACUUM
    through: List[Tuple[float, Tuple[float, float], List[float]]] = []     # per via: leg position, centre, z
    last = None
    for st in cutter._path.steps:
        e = st.edge
        if e.kind in TRACK_KINDS:
            at += e.length_mm
        if e.kind in BARREL_KINDS and e.length_mm > EVENT_TOL_MM:
            nodes = [cutter._graph.nodes[n] for n in (e.a, e.b)]
            if last != e.item:                      # one via is one edge per dielectric it goes through
                through.append((at, nodes[0].xy_mm, []))
            through[-1][2].extend(z for n in nodes for z in (cutter.layer(n.layer_id).z_bottom_mm,
                                                             cutter.layer(n.layer_id).z_top_mm))
        last = e.item if e.kind in BARREL_KINDS else None
    for at, xy, ends in through:
        z = (min(ends), max(ends))
        r = next((x.radius_mm for x in every if x.net == cutter.net
                  and math.dist(x.xy_mm, xy) < x.radius_mm), 0.0)
        height = z[1] - z[0]
        for x in every:
            d = math.dist(x.xy_mm, xy)
            beside = min(z[1], x.z_mm[1]) - max(z[0], x.z_mm[0])
            if x.net == cutter.net or x.net in refs or d > reach_mm or beside <= 0 or d <= r + x.radius_mm:
                continue
            wide = max(r, x.radius_mm)
            electric = (math.pi * epsilon_0 * (slow * C_VACUUM) ** 2 * 1e-3 * beside * line_z_ohm
                        / math.acosh(max(d / (2 * wide), 1.0 + 1e-3)))
            magnetic = barrel_mutual_h(z, x.z_mm, d) / line_z_ohm
            s = Stretch(at, at + height, (electric + magnetic) / (4e-3 * slow * height),
                        (electric - magnetic) / (2e-3 * height), 1.0 / slow)
            out.append((x.net, _Span(leg, "", d - r - x.radius_mm, (s,),
                                     (s._replace(kf_s_per_m=(electric + magnetic) / (2e-3 * height)),),
                                     (False,), True)))
    return out


#: How far a chord of an arc may stay from it (mm).
_SAGITTA_MM = 1e-4


class _Bars(NamedTuple):
    """Straight pieces of centre-lines (mm), one row each: the ends; an arc's chord: how far it stays from the
    arc (``off``) and the arc's length over its own (``longer``)."""
    a: np.ndarray
    b: np.ndarray
    off: np.ndarray
    longer: np.ndarray

    def take(self, k) -> "_Bars":
        return _Bars(*(x[k] for x in self))

    @property
    def length(self) -> np.ndarray:
        return np.hypot(*(self.b - self.a).T)

    def lines(self) -> np.ndarray:
        """Each as a line; one of no length as a point: an STRtree's "dwithin" never finds a line without
        length."""
        out = shapely.linestrings(np.stack([self.a, self.b], axis=1))
        dots = np.all(self.a == self.b, axis=1)
        out[dots] = shapely.points(self.a[dots])
        return out


def _bars(lines: Sequence[tuple]) -> Tuple[_Bars, np.ndarray]:
    """The bars of centre-lines (start, middle, end) (no middle: straight), and per bar its line's index."""
    rows, of = [], []
    for k, (start, mid, end) in enumerate(lines):
        arc = _arc_of(start, mid, end) if mid is not None else None
        if arc is None:
            points = [start, end] if mid is None else [start, mid, end]
            rows += [(*p, *q, 0.0, 1.0) for p, q in zip(points, points[1:])]
            of += [k] * (len(points) - 1)
            continue
        (cx, cy), r, first, sweep = arc
        step = min(math.pi, 2.0 * math.sqrt(2.0 * _SAGITTA_MM / r))
        n = max(1, math.ceil(abs(sweep) / step))
        half = 0.5 * abs(sweep) / n
        at = first + sweep * np.linspace(0.0, 1.0, n + 1)
        x, y = cx + r * np.cos(at), cy + r * np.sin(at)
        (x[0], y[0]), (x[-1], y[-1]) = start, end               # exact, however large the radius
        more = (r * (1.0 - math.cos(half)), half / math.sin(half) if half > 0.0 else 1.0)
        rows += [(*row, *more) for row in zip(x[:-1], y[:-1], x[1:], y[1:])]
        of += [k] * n
    t = np.array(rows, dtype=float).reshape(-1, 6)
    return _Bars(t[:, :2], t[:, 2:4], t[:, 4], t[:, 5]), np.array(of, dtype=int)


def _within(p: _Bars, q: _Bars, radius: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Row by row, from where to where along ``p`` (mm from its start) it is within ``radius`` of ``q``: one
    interval, as the distance to a straight piece is convex; exact. None: the start is beyond the end."""
    length, other = p.length, q.length
    u = (p.b - p.a) / np.where(length > 0.0, length, 1.0)[:, None]
    v = (q.b - q.a) / np.where(other > 0.0, other, 1.0)[:, None]
    lo, hi = np.full(len(length), np.inf), np.full(len(length), -np.inf)
    for end in (q.a, q.b):                                          # within the circles about q's ends
        w = end - p.a
        mid, d = (w * u).sum(1), w[:, 0] * u[:, 1] - w[:, 1] * u[:, 0]
        reach = radius ** 2 - d ** 2
        ok, root = reach >= 0.0, np.sqrt(np.maximum(reach, 0.0))
        lo, hi = np.where(ok, np.minimum(lo, mid - root), lo), np.where(ok, np.maximum(hi, mid + root), hi)
    # and beside q: 0 <= along q <= its length, the distance across within the radius
    w = p.a - q.a
    start, stop = np.full(len(length), -np.inf), np.full(len(length), np.inf)
    for at, slope, least, most in (((w * v).sum(1), (u * v).sum(1), 0.0, other),
                                   (w[:, 0] * v[:, 1] - w[:, 1] * v[:, 0],
                                    u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0], -radius, radius)):
        flat = np.abs(slope) < 1e-15
        by = np.where(flat, 1.0, slope)
        x, y = (least - at) / by, (most - at) / by
        inside = (at >= least) & (at <= most)
        start = np.maximum(start, np.where(flat, np.where(inside, -np.inf, np.inf), np.minimum(x, y)))
        stop = np.minimum(stop, np.where(flat, np.where(inside, np.inf, -np.inf), np.maximum(x, y)))
    ok = (start <= stop) & (other > 0.0)
    lo, hi = np.where(ok, np.minimum(lo, start), lo), np.where(ok, np.maximum(hi, stop), hi)
    return np.maximum(lo, 0.0), np.minimum(hi, length)


class _Stretched(NamedTuple):
    """Intervals on bars, joined and in order: the bar, from and to (mm along it)."""
    bar: np.ndarray
    lo: np.ndarray
    hi: np.ndarray


def _joined_on(parts: Sequence[_Stretched]) -> _Stretched:
    """The union of ``parts``, bar by bar."""
    bar, lo, hi = (np.concatenate(x) for x in zip(*parts))
    keep = hi > lo
    bar, lo, hi = bar[keep], lo[keep], hi[keep]
    if not len(bar):
        return _Stretched(bar, lo, hi)
    order = np.lexsort((lo, bar))
    bar, lo, hi = bar[order], lo[order], hi[order]
    room = float(hi.max()) + 1.0                    # each bar on its own part of one axis
    far = np.maximum.accumulate(bar * room + hi)
    new = np.concatenate([[True], bar[1:] * room + lo[1:] > far[:-1]])
    first = np.flatnonzero(new)
    return _Stretched(bar[first], lo[first], np.maximum.reduceat(hi, first))


def _covered_mm(on: _Stretched, count: int) -> np.ndarray:
    return np.bincount(on.bar, weights=on.hi - on.lo, minlength=count)


#: The bars, and the pairs of bars, looked at in one step (memory).
_BARS, _PAIRS = 2_000, 1_000_000
#: With more steps than these it can last over 10 s: each is then reported.
_MANY_STEPS = 50


def _elsewhere_mm(cutters: Sequence[PathCutter], places: Sequence[Sequence[_Place]], nets: Sequence[str],
                  own: Set[str], runner: Optional[_extract._Runner] = None) -> Dict[str, float]:
    """``elsewhere_mm`` of each of ``nets`` (module docstring "Through other lines"), from the tracks: the
    length of a net's centre-lines further than half a window from the victim's and within half a window of
    another net's. All nets at once, bar by bar: what lies near one other bar is an interval of it
    (:func:`_within`), and the intervals are joined along the bar. Never under the true length: an arc is
    taken by chords, each counted with its arc's length and reaching as much further as it stays from it."""
    if not nets:
        return {}
    pieces = [(e, max([c._window(e, p.window_mm) for p in mine
                       if p.start_mm < at + e.length_mm and p.end_mm > at], default=c._window(e, None)))
              for c, mine in zip(cutters, places) for e, _, at in c.track_pieces]
    half = 0.5 * max(w for _, w in pieces)
    refs = {n for c in cutters for names in c.reference_nets.values() for n in names}
    # A track drawn twice counts once.
    tracks = {(t.net, *sorted((tuple(t.start), tuple(t.end))), t.mid): t
              for t in board_tracks(cutters[0]._snap)
              if t.net and t.net not in refs and t.net not in own}
    number = {n: k for k, n in enumerate(dict.fromkeys((*nets, *(t.net for t in tracks.values()))))}
    every, of = _bars([(t.start, t.mid, t.end) for t in tracks.values()])
    net = np.array([number[t.net] for t in tracks.values()], dtype=int)[of]
    asked = np.flatnonzero(net < len(nets))
    mine, my_net, count = every.take(asked), net[asked], len(asked)
    length = mine.length
    victim, of_piece = _bars([(e.start_mm, e.mid_mm, e.end_mm) for e, _ in pieces])
    reach = 0.5 * np.array([w for _, w in pieces])[of_piece]

    def near(k: np.ndarray, i: np.ndarray, bars: _Bars, radius: np.ndarray) -> _Stretched:
        """Where bar k[n] of ``mine`` is within radius[n] of bar i[n] of ``bars``, joined."""
        parts = []
        for at in range(0, max(len(k), 1), _PAIRS):
            if runner is not None:
                runner.check()
            a, b = k[at:at + _PAIRS], i[at:at + _PAIRS]
            parts.append(_Stretched(a, *_within(mine.take(a), bars.take(b), radius[at:at + _PAIRS])))
        return _joined_on(parts)

    # What the victim's window sees, and what lies on another bar of the same net (counted there).
    lines = mine.lines()
    i, k = shapely.STRtree(lines).query(victim.lines(), predicate="dwithin", distance=reach)
    gone = near(k, i, victim, np.maximum(0.0, reach[i] - victim.off[i] - mine.off[k]))
    a, b = shapely.STRtree(lines).query(lines, predicate="dwithin", distance=1e-9)
    same = (my_net[a] == my_net[b]) & (b < a)
    a, b = a[same], b[same]
    d, e = mine.b[a] - mine.a[a], mine.b[b] - mine.a[b]
    along = np.abs(d[:, 0] * e[:, 1] - d[:, 1] * e[:, 0]) <= 1e-9 * np.maximum(length[a], length[b])
    gone = _joined_on([gone, near(a[along], b[along], mine, np.full(int(along.sum()), 1e-9))])
    seen = _covered_mm(gone, count)

    # A few of the other bars first: near many, a short bar is whole within reach of one, and is done with.
    found, left = gone, np.flatnonzero(length - seen > 1e-9)
    for step in (256, 16, 1):
        some = np.arange(0, len(net), step)
        tree, parts = shapely.STRtree(every.take(some).lines()), [found]
        blocks = range(0, len(left), _BARS)
        tick = (runner.counter("noise from elsewhere", "steps", len(blocks), 0)
                if runner is not None and len(blocks) > _MANY_STEPS else None)
        for at in blocks:
            block = left[at:at + _BARS]
            k, i = tree.query(lines[block], predicate="dwithin", distance=half + 2 * _SAGITTA_MM)
            k, i = block[k], some[i]
            others = net[i] != my_net[k]
            k, i = k[others], i[others]
            parts.append(near(k, i, every, half + every.off[i] + mine.off[k]))
            if tick is not None:
                tick()
        found = _joined_on(parts)
        left = left[length[left] - _covered_mm(found, count)[left] > 1e-9]
    away = np.maximum(0.0, _covered_mm(found, count) - seen) * mine.longer
    total = np.bincount(my_net, weights=away, minlength=len(nets))
    return {n: float(x) if x >= half else 0.0 for n, x in zip(nets, total)}


def _sections(spans: Sequence[_Span], offsets: Sequence[float], drive: Drive) -> Tuple[AggressorSection, ...]:
    """The spans as reported, along the victim: the ones that touch, on one leg, on one layer and at about one
    gap (:data:`SAME_GAP_RATIO`), joined."""
    joined: List[Tuple[Tuple[str, int], List[float], List[Stretch], List[Stretch]]] = []
    barrels = []                    # joined: (layer, leg), gaps, stretches, the same at their own Kb and Kf
    for sp in sorted(spans, key=lambda sp: offsets[sp.leg] + sp.stretches[0].start_mm):
        if sp.barrel:
            at, (s,) = offsets[sp.leg] + sp.stretches[0].start_mm, sp.stretches
            barrels.append(AggressorSection(at, at, "", sp.gap_mm, s.kb, s.kf_s_per_m,
                                            next_peak_v([s], drive), fext_peak_v([s], drive), sp.leg))
            continue
        mine = _shifted(sp.stretches, offsets[sp.leg])
        plain = [s._replace(kb=s.kb / sp.more, kf_s_per_m=s.kf_s_per_m / sp.more) for s in mine]
        if joined:
            where, gaps, before, plain_before = joined[-1]
            if (where == (sp.layer, sp.leg) and abs(before[-1].end_mm - mine[0].start_mm) <= 1e-6
                    and max(*gaps, sp.gap_mm) <= SAME_GAP_RATIO * min(*gaps, sp.gap_mm)):
                gaps.append(sp.gap_mm)
                before += mine
                plain_before += plain
                continue
        joined.append(((sp.layer, sp.leg), [sp.gap_mm], mine, plain))
    out = [AggressorSection(m[0].start_mm, m[-1].end_mm, layer, min(gaps), _mean(x, 2), _mean(x, 3),
                            next_peak_v(m, drive), fext_peak_v(m, drive), leg)
           for (layer, leg), gaps, m, x in joined]
    return tuple(sorted(out + barrels, key=lambda x: (x.start_mm, x.end_mm)))


# ---- a net's noise over the route -----------------------------------------------------------------------


class _Linked(NamedTuple):
    """A solved piece of a leg (mm along it), its links and what they are multiplied by."""
    start_mm: float
    end_mm: float
    links: Links
    more: float


class _Trace(NamedTuple):
    """What the ranking worked from: each route's legs in order and each leg's track length (legs past the
    ranking's own are branches, on no route), every net's spans and drive, each leg's solved pieces."""
    routes: Tuple[Tuple[int, ...], ...]
    lengths_mm: Tuple[float, ...]
    spans: Dict[str, Tuple[_Span, ...]]
    drives: Dict[str, Drive]
    pieces: Tuple[Tuple[_Linked, ...], ...]

    def aside(self, route: Sequence[int]) -> List[int]:
        """The legs that are not on ``route``."""
        return [i for i in range(len(self.lengths_mm)) if i not in route]


#: Per leg, stretches (mm along it).
Stretches = Dict[int, List[Tuple[float, float]]]


def _linked(trace: _Trace, route: Sequence[int], only: Optional[Stretches] = None) -> Links:
    """The links times the length (s) over ``route`` and the legs aside; ``only``: over these stretches."""
    total: Links = {}
    for i in (*route, *trace.aside(route)):
        for p in trace.pieces[i]:
            mm = p.end_mm - p.start_mm if only is None else math.fsum(
                max(0.0, min(b, p.end_mm) - max(a, p.start_mm)) for a, b in only.get(i, ()))
            if mm <= 0.0:
                continue
            for a, with_a in p.links.items():
                row = total.setdefault(a, {})
                for b, w in with_a.items():
                    row[b] = row.get(b, 0.0) + w * p.more * 1e-3 * mm
    return total


class _Noise(NamedTuple):
    next_v: float
    fext_v: float
    next_error_v: float
    fext_error_v: float
    through_v: float


def _noise(trace: _Trace, spans: Sequence[_Span], drive: Drive, relayed_v: Sequence[float]) -> _Noise:
    """The largest noise of ``spans`` over the routes, without the second order. A leg aside of a route sends
    its near- and its far-end noise into it: both count whole, in the errors. ``relayed_v``: per route."""
    near = far = near_error = far_error = above = 0.0
    for r, relayed in zip(trace.routes, relayed_v):
        line, errors, at, side = [], [], 0.0, 0.0
        for i in r:
            for sp in spans:
                if sp.leg == i:
                    line += _shifted(sp.stretches, at)
                    errors += _shifted(sp.errors, at)
            at += trace.lengths_mm[i]
        most = through_peak_v(line, drive) - abs(fext_peak_v(line, drive))
        for i in trace.aside(r):
            mine = [s for sp in spans if sp.leg == i for s in sp.stretches]
            off = [s for sp in spans if sp.leg == i for s in sp.errors]
            side += math.fsum(next_peak_v(x, drive) + abs(fext_peak_v(x, drive)) for x in (mine, off))
            most += max(0.0, through_peak_v(mine, drive) - abs(fext_peak_v(mine, drive)))
        near = max(near, next_peak_v(line, drive))
        far = max(far, fext_peak_v(line, drive), key=abs)
        near_error = max(near_error, side + next_peak_v(errors, drive))
        far_error = max(far_error, side + fext_peak_v(errors, drive))
        above = max(above, most, relayed)
    return _Noise(near, far, near_error + above, max(far_error, above), above)


def _level(spans: Sequence[_Span]) -> float:
    return max((s.through_level for sp in spans for s in sp.stretches), default=0.0)


# ---- what a group's coupled sections do not hold --------------------------------------------------------

#: A stretch of the victim that a group's solve covers: the leg (the index in ``victim_cutters``), from and to
#: (mm along that leg's track).
Covered = Tuple[int, float, float]


class Outside(NamedTuple):
    """A net's noise over what no coupled section holds (V, at matched ends; the fields as
    :class:`AggressorEstimate`'s), and that length. ``inside_v``: 2 (NEXT + |FEXT|) of the rest, what the
    solve should show at an open receiver; not the whole less this one, as NEXT does not add up."""
    length_mm: float
    next_v: float
    fext_v: float
    next_error_v: float
    fext_error_v: float
    through_v: float
    inside_v: float = 0.0

    @property
    def open_end_v(self) -> float:
        """The most it puts on an open receiver: both ends' noise and errors doubled, what comes through other
        lines counted twice in all (it is in both errors, and reaches the receiver once, doubled)."""
        return 2.0 * (self.next_v + abs(self.fext_v) + self.next_error_v + self.fext_error_v - self.through_v)


class OutsideSections(NamedTuple):
    """:func:`outside_sections`'s answer: ``nets``, each net's part."""
    nets: Dict[str, Outside]

    @property
    def open_end_v(self) -> float:
        """The nets' parts at an open receiver, peak on peak (V)."""
        return math.fsum(x.open_end_v for x in self.nets.values())

    @property
    def inside_v(self) -> float:
        """What the sections hold of the nets, at an open receiver (V): the simulated peak over it is how much
        the real ends raise the estimates."""
        return math.fsum(x.inside_v for x in self.nets.values())


def coupled_lengths(geometry: CoupledGeometry, victim: Optional[str] = None) -> Dict[str, List[Covered]]:
    """Per net, the stretches of the first member (the victim) that ``geometry``'s sections couple to it, as
    :func:`outside_sections` takes them; the victim's paths in the order of the ranking's legs. ``victim``:
    another member's name, for its own stretches (a pair's second line)."""
    out: Dict[str, List[Covered]] = {}
    for s in geometry.sections:
        mine = s.spans[0] if victim is None else next((x for x in s.spans if x.member == victim), None)
        for x in s.spans:
            if mine is not None and x.member != mine.member:
                out.setdefault(s.net_of[x.member], []).append((mine.path, mine.start_mm, mine.end_mm))
    return out


def turns_open_end_v(geometry: CoupledGeometry, matrices: Sequence[GroupMatrices], victim: str,
                     drives: Mapping[str, Optional[Drive]]) -> Optional[float]:
    """The most (V) that the coupling at bends that is in no section (``geometry.turns``) puts on an open
    receiver of ``victim``, peak on peak: each turn's near-end and far-end noise doubled there, both by
    :func:`~coppernicus.engine.si.coupled.turn_kb`. ``drives``: the members that switch; None: a drive that is
    not known, and then neither is the sum. The stretches passed twice are in :func:`outside_sections` too, as
    every stretch of the victim that no section holds, but there by the distance across the cut, which is up
    to 1.4 times the distance to the other line: counted in both, more and never less."""
    parts = []
    for t in geometry.turns:
        names = {x.member for x in t.at}
        other = next(iter(names - {victim}), None)
        if victim not in names or other not in drives:
            continue
        drive = drives[other]
        if drive is None:
            return None
        kb, slow = turn_kb(t, matrices, victim, other)
        trip = 2.0 * slow * t.length_mm * 1e-3
        share = 1.0 if drive.rise_s <= 0 else trip / drive.rise_s
        near, far = kb * min(1.0, share), min(0.5, kb * share)
        parts.append(2.0 * drive.swing_v * (near + far))
    return math.fsum(parts)


def _joined(stretches: Iterable[Tuple[float, float]]) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []
    for a, b in sorted(stretches):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        elif b > a:
            out.append((a, b))
    return out


def _uncovered(a: float, b: float, covered: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """[a, b] without ``covered`` (joined); bits under the event tolerance left out."""
    out = []
    for lo, hi in covered:
        if lo > a:
            out.append((a, min(lo, b)))
        a = max(a, hi)
    return [(x, y) for x, y in (*out, (a, b)) if y - x > EVENT_TOL_MM]


def _parted(spans: Sequence[_Span], held: Stretches) -> Tuple[List[_Span], List[_Span]]:
    """A net's spans outside and inside ``held``; where it is no single track, it is outside."""
    outside, inside = [], []
    for sp in spans:
        parts: Tuple[list, list] = ([], [])             # (stretch, error, single) outside, inside
        for s, e, alone in zip(sp.stretches, sp.errors, sp.single):
            free = _uncovered(s.start_mm, s.end_mm, held.get(sp.leg, ()) if alone else ())
            for part, mine in zip(parts, (free, _uncovered(s.start_mm, s.end_mm, free))):
                part += [(s._replace(start_mm=a, end_mm=b), e._replace(start_mm=a, end_mm=b), alone)
                         for a, b in mine]
        for part, into in zip(parts, (outside, inside)):
            if part:
                lines, errors, single = zip(*part)
                into.append(sp._replace(stretches=lines, errors=errors, single=single))
    return outside, inside


def outside_sections(ranking: AggressorRanking, covered: Mapping[str, Sequence[Covered]]) -> OutsideSections:
    """The noise of each net of ``covered`` over the part of the victim that a group's coupled sections do not
    hold: its vias, pads and crossings beside the victim, and all of it over the victim's own pads, vias and
    branches (module docstring "What a coupled section does not hold").

    ``covered``: per simulated net, the stretches of the victim whose section holds it
    (:func:`coupled_lengths`); an empty one: nothing of it is simulated, and its whole estimate is returned. A
    net the ranking does not list gives 0: it is in ``unseen_bound_v``. A covered stretch counts as covered
    only where the net is one track beside the line; where it has a pad, a via or a second track there too,
    the whole estimate of that place is returned (its track counted twice: never too little)."""
    trace = ranking.trace
    if trace is None:
        raise ValueError("a ranking made by rank_aggressors is needed")
    legs = len(trace.lengths_mm)
    by_leg: Dict[str, Stretches] = {}
    for net, mine in covered.items():
        if any(not 0 <= i < legs for i, _, _ in mine):
            raise ValueError(f"{net}: a covered stretch names a leg the ranking does not have")
        by_leg[net] = {i: _joined((a, b) for j, a, b in mine if j == i) for i in {i for i, _, _ in mine}}
    listed = {a.net: a for a in ranking.items}
    out: Dict[str, Outside] = {}
    for net, held in by_leg.items():
        item = listed.get(net)
        if item is None:
            out[net] = Outside(0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
            continue
        drive, spans = trace.drives[net], trace.spans[net]
        rest, simulated = _parted(spans, held)
        near, far, *_ = _noise(trace, simulated, drive, [0.0] * len(trace.routes))
        inside = 2.0 * (near + abs(far))
        if not rest:
            out[net] = Outside(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, inside)
            continue
        gone: Stretches = {}                        # where its coupling to the victim is not simulated
        for sp in rest:
            if not sp.barrel:
                gone.setdefault(sp.leg, []).extend((x.start_mm, x.end_mm) for x in sp.stretches)
        relayed = [_relayed_outside_v(_linked(trace, r), _linked(trace, r, gone), net, _level(spans), drive)
                   for r in trace.routes]
        got = _noise(trace, rest, drive, relayed)
        second = got.next_v * (got.next_v + 2.0 * item.next_v) / drive.swing_v
        length = math.fsum(b - a for mine in gone.values() for a, b in mine)
        out[net] = Outside(length, got.next_v, got.fext_v, got.next_error_v + second,
                           got.fext_error_v + second, got.through_v, inside)
    return OutsideSections(out)


def _relayed_outside_v(whole: Links, part: Links, net: str, level: float, drive: Drive) -> float:
    """:func:`relayed_peak_v` for the ways through a line in between that have at least one of their two
    couplings in ``part`` of the route."""
    mine, line, my_part, line_part = (x.get(n, {}) for x in (whole, part) for n in (net, LINE))
    both = math.fsum(min(x, line[b], min(my_part.get(b, 0.0), line[b]) + min(x, line_part.get(b, 0.0)))
                     for b, x in mine.items() if b in line and b != net)
    return 0.5 * level * drive.swing_v * both / drive.rise_s


def _check_drive(what: str, d: Drive) -> None:
    if not (math.isfinite(d.swing_v) and d.swing_v > 0 and math.isfinite(d.rise_s) and d.rise_s > 0):
        raise ValueError(f"{what}: the swing and the ramp time must be > 0, not {d.swing_v!r} V and "
                         f"{d.rise_s!r} s")


def _assumed_drive(victim: Drive) -> Drive:
    """The victim's own drive standing in for an unknown aggressor's."""
    return victim._replace(source=ASSUMED_SOURCE, assumed=True)


def _windows_text(places: Sequence[Sequence[_Place]]) -> str:
    windows: Dict[str, float] = {}
    for p in (p for leg in places for p in leg):
        windows[p.layer] = max(windows.get(p.layer, 0.0), p.cut.window_mm[1])
    return ", ".join(f"{layer} {w:g} mm" for layer, w in sorted(windows.items()))


def _line_impedances(places: Sequence[Sequence[_Place]], pieces: Sequence[Sequence[Sequence[_Piece]]],
                     done: Mapping[str, _CutCoupling]) -> List[Optional[float]]:
    """Per leg, the largest impedance of its line (of any leg's where it has no solved section; None: no leg
    has one)."""
    found = []
    for leg, of_leg in zip(places, pieces):
        got = [done[p.cut.key] for place, mine in zip(leg, of_leg) if not place.region
               for p in mine if p.cut.key in done]
        found.append(max((x.z_ohm for x in got if not x.no_reference), default=None)
                     or max((x.z_ohm for x in got), default=None))
    known = max((z for z in found if z), default=None)
    return [z or known for z in found]


def rank_aggressors(victim_cutters: Sequence[PathCutter], victim_drive: Drive, *,
                    channels: Mapping[str, str], drives: Mapping[str, Drive],
                    other_nets: Optional[Drive] = None, quiet_nets: Sequence[str] = (),
                    max_aggressors: int = 4, victim_nets: Sequence[str] = (),
                    routes: Optional[Sequence[Sequence[int]]] = None,
                    settings: Optional[ExtractorSettings] = None, window_mm: Optional[float] = None,
                    cache: Optional[ExtractionCache] = None, workers: int = 1, progress: JobProgress = None,
                    cancelled: Cancel = None) -> AggressorRanking:
    """Every net beside the victim, strongest first (module docstring).

    ``victim_cutters``: the victim's legs. ``routes``: the legs (indices) of each route from the driver to a
    receiver, end to end; None: one route, every leg in order. A net's noise is the largest over the routes; a
    leg's positions are those on the first route that holds it. ``victim_nets``: the victim's nets that
    have no leg here (a pair's other line, a stub): like the legs' nets, never aggressors.

    ``channels``: net to channel, only channels with a confirmed driver; ``drives``: channel to drive. A net
    without a channel takes ``other_nets``, and without it the victim's own drive, marked ``assumed``. The
    channels of the ``max_aggressors`` strongest nets are ``simulated`` (several nets of one channel count
    once); ``quiet_nets`` are listed with their estimate and never simulated or added.

    ``settings``: the etch and mesh (the level flags change nothing here); ``window_mm``: the coupling window
    (None: 30 heights over the plane the line faces); ``cache``: None, the default one. ``cancelled()`` True
    raises
    :class:`~coppernicus.engine.solve.Cancelled`. A cut the solver refuses is a warning and counts whole in
    ``unseen_bound_v``."""
    if not victim_cutters:
        raise ValueError("the victim has no path")
    if isinstance(max_aggressors, bool) or not isinstance(max_aggressors, int) or max_aggressors < 0:
        raise ValueError(f"max_aggressors must be an int >= 0, not {max_aggressors!r}")
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise ValueError(f"workers must be an int >= 1, not {workers!r}")
    routes = [list(range(len(victim_cutters)))] if routes is None else [list(r) for r in routes]
    if {i for r in routes for i in r} != set(range(len(victim_cutters))):
        raise ValueError(f"the routes must hold every one of the {len(victim_cutters)} legs, and no other")
    missing = sorted(set(channels.values()) - set(drives))
    if missing:
        raise ValueError(f"no drive given for channel {', '.join(missing)}")
    unknown = other_nets if other_nets is not None else _assumed_drive(victim_drive)
    for what, d in (("the victim's drive", victim_drive), ("other_nets", unknown),
                    *((f"channel {n}", d) for n, d in drives.items())):
        _check_drive(what, d)
    settings = ExtractorSettings() if settings is None else settings
    cache = default_cache() if cache is None else cache
    own = {c.net for c in victim_cutters} | set(victim_nets)
    quiet = set(quiet_nets)

    every = [unknown, *drives.values()]
    swing, rise = max(d.swing_v for d in every), min(d.rise_s for d in every)
    branches, uncut_mm = _branches(victim_cutters, cancelled)
    legs = [*victim_cutters, *branches]
    places, heights = [], []
    for cutter in legs:
        check_cancelled(cancelled, "aggressor search")
        heights.append(line_heights(cutter, sorted(own)))
        places.append(_places(cutter, window_mm, heights[-1]))
    runner = _extract._Runner(_workers(workers, [p.cut for leg in places for p in leg], settings), cancelled,
                              progress)
    solver = _Solver(settings, cache, runner)
    try:
        pieces = _pieces(legs, places, rise, solver)
    finally:
        runner.close()
    done = solver.done

    lengths = [c.default.track_length_mm for c in legs]
    offsets: List[Optional[float]] = [None] * len(legs)          # each leg's start on its first route (mm)
    for r in routes:
        at = 0.0
        for i in r:
            offsets[i] = at if offsets[i] is None else offsets[i]
            at += lengths[i]
    line_z = _line_impedances(places, pieces, done)
    spans: Dict[str, List[_Span]] = {}
    unseen_s = [0.0] * len(legs)                # per leg: the sum of (b/v + b0/v_min)/2 x length (s)
    linked: List[List[_Linked]] = [[] for _ in legs]
    unreliable, lost_mm = set(), uncut_mm
    for i, leg in enumerate(places):
        for place, mine in zip(leg, pieces[i]):
            solved = [(p, done[p.cut.key]) for p in mine if p.cut.key in done]
            for p in mine:
                length = place.more * (p.end_mm - p.start_mm)
                got = done.get(p.cut.key)
                if got is None:                 # nothing known: the whole charge, at the slowest speed
                    lost_mm += length
                    unseen_s[i] += 1e-3 * length * _slowest(p.cut)
                    continue
                more = place.more * (max(1.0, (line_z[i] or 0.0) / got.z_ohm) if place.region else 1.0)
                unseen_s[i] += got.unseen * more * 1e-3 * (p.end_mm - p.start_mm)
                linked[i].append(_Linked(p.start_mm, p.end_mm, got.links, more))
                if got.no_reference or any(not (x.found or x.bare_rim) and x.start_mm < p.end_mm
                                           and x.end_mm > p.start_mm for x in heights[i]):
                    unreliable |= set(got.nets)
            single = [_single_tracks(legs[i], place.window_mm, 0.5 * (p.start_mm + p.end_mm))
                      for p, _ in solved]
            for net in sorted({n for _, got in solved for n in got.nets} - own):
                spans.setdefault(net, []).append(_span(i, place, net, solved, single, line_z[i]))
    every_barrel = _barrels(victim_cutters[0])
    for i, cutter in enumerate(legs):
        reach = max((-p.cut.window_mm[0] for p in places[i]), default=0.0)
        for net, sp in _barrel_spans(i, cutter, every_barrel, reach, line_z[i]) if line_z[i] else ():
            if net not in own:
                spans.setdefault(net, []).append(sp)

    items: List[AggressorEstimate] = []
    under_v, n_under = 0.0, 0
    drive_of = {n: unknown if channels.get(n) is None else drives[channels[n]] for n in spans}
    trace = _Trace(tuple(tuple(r) for r in routes), tuple(lengths), {n: tuple(x) for n, x in spans.items()},
                   drive_of, tuple(tuple(x) for x in linked))
    totals = [_linked(trace, r) for r in trace.routes]
    for net, mine in spans.items():
        channel, drive = channels.get(net), drive_of[net]
        got = _noise(trace, mine, drive, [relayed_peak_v(x, net, _level(mine), drive) for x in totals])
        near, far, near_error, far_error, above = got
        second = near * near / drive.swing_v
        near_error, far_error = near_error + second, far_error + second
        peak, error = max(near, abs(far)), max(near_error, far_error)
        felt = [sp for sp in mine if sp.kb >= settings.kb_limit]
        if not felt and net not in quiet:
            under_v += peak + error
            n_under += 1
            continue
        shown = [sp for sp in felt or mine if sp.leg < len(victim_cutters)]
        items.append(AggressorEstimate(
            net=net, channel=channel, drive=drive, next_v=near, fext_v=far, peak_v=peak,
            coupled_length_mm=math.fsum(sp.stretches[-1].end_mm - sp.stretches[0].start_mm for sp in felt
                                        if not sp.barrel),
            sections=_sections(shown, [x or 0.0 for x in offsets], drive),
            state="quiet" if net in quiet else "no_channel" if channel is None else "left_out",
            error_v=error, error_reliable=net not in unreliable, next_error_v=near_error,
            fext_error_v=far_error, through_v=above))
    away = _elsewhere_mm(legs, places, [a.net for a in items], own, runner)
    items = [replace(a, elsewhere_mm=away[a.net]) for a in items]
    items.sort(key=lambda a: (-a.peak_v, a.net))
    chosen = list(dict.fromkeys(a.channel for a in items if a.state == "left_out"))[:max_aggressors]
    items = [replace(a, state="simulated") if a.state == "left_out" and a.channel in chosen else a
             for a in items]

    # A leg aside of a route sends what couples into it both ways: twice.
    outside_v = swing / rise * (max(math.fsum(unseen_s[i] * (1 if i in r else 2) for i in range(len(legs)))
                                    for r in routes)
                                + 2e-3 * uncut_mm * max((_slowest(p.cut) for leg in places for p in leg),
                                                         default=1.0 / C_VACUUM))
    bare_mm = math.fsum(c.default.region_length_mm for c in legs)
    assumptions = list(_ASSUMPTIONS)
    if other_nets is None:
        assumptions.append("nets without a channel, seen or not: the victim's own driver's swing and edge, "
                           "assumed (good for ranking, never for a pass)")
    assumptions.append(f"copper outside the coupling window ({_windows_text(places)}) and what its edge "
                       f"takes from the nets inside: at most {outside_v:.3g} V in all, from the line's "
                       f"charge on the window's walls, for a {swing:g} V swing and a {rise * 1e12:.4g} ps "
                       "edge")
    if n_under:
        assumptions.append(f"{n_under} net(s) under the coupling limit (Kb < {settings.kb_limit:g}) not "
                           f"listed: their {under_v:.3g} V added to the bound of what is not seen")
    if bare_mm > 0:
        assumptions.append(f"{bare_mm:.3g} mm of the victim's track lie over its own pads, vias and "
                           "branches: its cuts there have that copper as part of the line; two vias side by "
                           "side: the mutual capacitance and inductance of their barrels alone, 100 % error")
    if branches:
        assumptions.append(f"{math.fsum(lengths[len(victim_cutters):]):.3g} mm of branches off the victim's "
                           "path: their near- and far-end noise added whole to the errors")
    warnings = []
    if lost_mm > 0:
        why = "; ".join(sorted(set(solver.failed.values()))[:3])
        warnings.append(f"the cuts of {lost_mm:.3g} mm of line could not be solved ({why}): any net may "
                        "couple there, counted whole in the bound of what is not seen")
    if unreliable - own:
        warnings.append("the victim faces no plane, or has no reference copper, on part of its length: the "
                        "estimates of the nets there have no reliable error")
    rims = [(x, _via_counted(x.rim, i, own, legs[i], spans)) for i, mine in enumerate(heights) for x in mine
            if x.bare_rim]
    blind = [x for mine in heights for x in mine if not (x.found or x.bare_rim)]
    blind += [x for x, counted in rims if not counted]
    blind_mm = math.fsum(x.end_mm - x.start_mm for x in blind)
    if any(counted for _, counted in rims):
        mine = [x for x, counted in rims if counted]
        assumptions.append(f"{math.fsum(x.end_mm - x.start_mm for x in mine):.3g} mm of the victim, in "
                           f"{len(mine)} place(s), lie over the clearance hole of a via (of "
                           f"{', '.join(sorted({n for x in mine for n in x.rim.nets}))}) in the plane it "
                           "faces elsewhere: its cuts there have no plane next to it, no coupled section "
                           f"holds it{joined_holes(x.rim for x in mine)}")
    unsure = f"{NO_FACING_PLANE} ({blind_mm:.3g} mm of the victim)" if blind_mm > 0 else ""
    if None in line_z:                          # then no barrel of the victim is compared with another's
        unsure = "; ".join(x for x in (unsure, "no section of the victim's line away from its pads could be "
                                               "solved: the coupling of its vias is not known") if x)
    left_v = math.fsum(a.peak_v + a.error_v for a in items if a.state in ("left_out", "no_channel"))
    return AggressorRanking(items=tuple(items), left_out_total_v=left_v, unseen_bound_v=outside_v + under_v,
                            assumptions=tuple(assumptions), warnings=tuple(warnings),
                            unseen_assumed=unknown.assumed, unsure=unsure, trace=trace)
