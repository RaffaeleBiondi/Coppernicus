"""The aggressors of a victim line (0.7.0): every neighbouring net's weak-coupling estimate of the noise it
puts on the victim, ranked, with the sections responsible. An estimate for the choice of the nets to solve
and for the ones left out; never a verdict by itself.

**The estimate** (:func:`next_peak_v`, :func:`fext_peak_v`; pure functions of a list of :class:`Stretch`).
The aggressor launches a ramp of swing V_A and 0-100 % time t_r; both lines are matched and lossless, the
coupling weak (the formulas and signs of ``tests/si_refs/crosstalk.py``):

    NEXT = max over t of  integral Kb(s) (2/v) dV/dt(t - 2 s/v) ds
    FEXT = sum of Kf(s) ds * V_A / t_r, at most V_A / 2 in size
    peak = max(NEXT, |FEXT|)

A victim whose ends are not matched can see more: a wave doubles at an open receiver. The coupled solve has
the real ends; this estimate does not. An aggressor behind another line also reaches the far end through that
line, as narrow spikes at the ramp's corners that no first-order formula holds.

**The coefficients** (:func:`line_couplings`) come from the N x N matrices of the cut, line 0 the victim and
every other net of the coupling window a conductor of the matrix:

    Kb_j = (L_0j / L_jj + |C_0j| / C_00) / 4        Kf_j = -(v/2) (L C)_0j        v = 1 / sqrt(L_00 C_00)

For two equal lines these are exactly Kb = (Lm/L + Cm/C)/4 and Kf = (Cm/C - Lm/L)/(2 v). For unequal lines
the noise goes as Cm Z_victim and Lm / Z_aggressor, hence C of the victim and L of the aggressor. With lines
in between, the product L C keeps a homogeneous dielectric free of false far-end noise (L C = mu eps I), and
L_0j holds what reaches the victim through them. A net that the window's edge cuts is at 0 V in the cut, as
in ``si extract``; its coupling is read from its charge.

**The cuts.** The victim's own sections at one fixed window, each distinct cut solved once on the 8h and the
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
  stays inside, a lower limit of the true one), the Kb of all the copper outside add up to at most (b +
  b0)/4, and their |Kf| to at most max(b, b0)/(2 v).
* Timing. The nets outside can differ from place to place and switch at any moment, so their peaks add up.
  Over a stretch of delay T, NEXT adds at most 2 T/t_r x (b + b0)/4 of the swing and FEXT at most T/t_r x
  max(b, b0)/2, which is never more. So the bound is the sum of (b + b0)/2 x T/t_r, times the swing: the
  largest swing and the shortest edge of every drive given.
* A cut that cannot be solved counts as b = b0 = 1 (nothing couples more than the line's whole charge).
* ``kb_limit``. A net whose Kb stays under it everywhere is not listed: its own estimate and error are added
  to the bound (a quiet net is always listed and never added).
* Window cap. The window does not grow here, so ``max_window_factor`` plays no part: the bound is that of the
  window used, and falls about as one over its width (``window_mm`` widens it).

The bound holds for NEXT and for |FEXT| each, not for their sum. It is of first order in the coupling, as the
estimate. It does not cover the track over pads, vias and branches, which has no cut: the assumptions give
its length."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

import numpy as np
from scipy.constants import c as C_VACUUM
from scipy.constants import epsilon_0, mu_0

from coppernicus.engine.si import extract as _extract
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
    ROLE_NEIGHBOUR,
    Cancel,
    Cut,
    PathCutter,
    Section,
    check_cancelled,
)
from coppernicus.engine.si.solve_memory import cut_bytes
from coppernicus.engine.si.xsection import resolved, solve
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
    victim's leg it is on (its index in the cutters given)."""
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
    :func:`rank_aggressors`; ``error_v``: the larger one (either can belong to the smaller peak)."""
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


@dataclass(frozen=True)
class AggressorRanking:
    """``items``: strongest first. ``left_out_total_v``: the sum of the peaks (errors included) of the nets
    that are neither simulated nor quiet; ``unseen_bound_v``: what copper outside the window or under the
    coupling limit can add at most, for NEXT and for |FEXT| each. ``unseen_assumed``: that bound rests on a
    drive the user did not confirm (as an item's ``drive.assumed``: never for a pass)."""
    items: Tuple[AggressorEstimate, ...]
    left_out_total_v: float
    unseen_bound_v: float
    assumptions: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()
    unseen_assumed: bool = False


class Stretch(NamedTuple):
    """A stretch of the victim's line with one aggressor's coupling: its ends (mm along the victim), Kb, Kf
    (s/m, signed) and the victim's speed (m/s)."""
    start_mm: float
    end_mm: float
    kb: float
    kf_s_per_m: float
    speed_m_per_s: float


#: The cache entries' kind (its number grows whenever a stored value would change).
CACHE_KIND = "aggressors-1"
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
    "along a section, the change at the last halving",
    "nets left out add up peak on peak, whatever their timing",
    "any net that is not a reference, the victim's or declared quiet counts as an aggressor, supplies "
    "included",
)


# ---- the estimate ---------------------------------------------------------------------------------------


def next_peak_v(stretches: Sequence[Stretch], drive: Drive) -> float:
    """The near-end peak (V) of ``drive`` over ``stretches`` (module docstring): the largest integral of Kb
    over a round-trip delay of one ramp time. The line between two stretches couples nothing and takes the
    speed of the stretch after it. An ideal step (``rise_s`` 0): the largest Kb x the swing."""
    line = sorted(s for s in stretches if s.end_mm > s.start_mm)
    if not line:
        return 0.0
    if drive.rise_s <= 0:
        return max(s.kb for s in line) * drive.swing_v
    at, total = [0.0], [0.0]                    # round-trip delay (s) and the integral of Kb up to it
    end = line[0].start_mm
    for s in line:
        if s.start_mm > end:
            at.append(at[-1] + 2e-3 * (s.start_mm - end) / s.speed_m_per_s)
            total.append(total[-1])
        width = 2e-3 * (s.end_mm - s.start_mm) / s.speed_m_per_s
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


def line_couplings(c_f_per_m, c0_f_per_m) -> Tuple[np.ndarray, np.ndarray, float]:
    """(Kb, Kf (s/m), speed (m/s)) of every conductor onto conductor 0, from the Maxwell capacitance matrices
    with the dielectrics and in vacuum (module docstring "The coefficients"; the entries of conductor 0
    itself are 0)."""
    c, c0 = np.asarray(c_f_per_m, dtype=float), np.asarray(c0_f_per_m, dtype=float)
    ell = mu_0 * epsilon_0 * np.linalg.inv(c0)
    speed = 1.0 / math.sqrt(ell[0, 0] * c[0, 0])
    kb = 0.25 * (ell[0] / np.diag(ell) - c[0] / c[0, 0])
    kf = -0.5 * speed * (ell[0] @ c)
    kb[0] = kf[0] = 0.0
    return kb, kf, speed


# ---- one cut --------------------------------------------------------------------------------------------


class _Terms(NamedTuple):
    """One net's Kb and Kf (s/m) in a cut, and their errors."""
    kb: float
    kf: float
    kb_error: float
    kf_error: float


class _CutCoupling(NamedTuple):
    """A solved cut: the victim's speed, ``unseen`` = (b + b0)/2 of the module docstring with its error,
    whether the line has no reference, and each net's terms."""
    speed_m_per_s: float
    unseen: float
    no_reference: bool
    nets: Dict[str, _Terms]


def _solve_level(cut: Cut, settings: ExtractorSettings, level: str
                 ) -> Tuple[Dict[str, Tuple[float, float]], float, float, bool]:
    """(Kb and Kf by net, speed, (b + b0)/2, no reference) of ``cut`` on one mesh level."""
    built = cut_cross_section(cut, settings)
    r = solve(built.section, resolved(built.section, settings.mesh).refined(COARSE_LEVELS[level]))
    c, c0 = r.c_f_per_m, r.c0_f_per_m
    ref, ref0 = r.c_to_reference_f_per_m[0], r.c0_to_reference_f_per_m[0]
    kb, kf, speed = line_couplings(c, c0)
    nets = {str(r.nets[j]): (max(float(kb[j]), 0.0), float(kf[j])) for j in range(1, len(r.names))}
    net_of = {k.name: k.net for k in built.section.conductors}
    for name in built.held:                     # cut by the window's edge: a reference, read by its charge
        if net_of[name] is not None:            # (a floating island is no aggressor)
            j = r.reference_names.index(name)
            kc, kl = float(ref[j] / c[0, 0]), float(ref0[j] / c0[0, 0])
            nets[str(net_of[name])] = (0.25 * (kc + kl), (kc - kl) / (2.0 * speed))
    walls = [min(1.0, max(0.0, q) / (own - q)) if own > q else 1.0
             for q, own in ((float(ref[-1]), float(c[0, 0])), (float(ref0[-1]), float(c0[0, 0])))]
    return nets, speed, 0.5 * sum(walls), bool(ref[-1] / ref.sum() > NO_REFERENCE_BOX_SHARE)


def _coupling_job(cut: Cut, settings: ExtractorSettings) -> dict:
    """A cut's cache entry (:func:`_stored` reads it): both levels solved. Also a pool worker's job."""
    def both(c: Cut):
        return [_solve_level(c, settings, level) for level in LEVELS]
    try:
        (coarse, _, wall_8h, _), (fine, speed, wall_4h, no_ref) = both(cut)
    except RuntimeError as first:
        if not _extract._mesher_refused(first):
            raise
        try:                                    # once: the copper on the mesher's grid, as an extraction
            (coarse, _, wall_8h, _), (fine, speed, wall_4h, no_ref) = both(_extract._snapped(cut.oriented()))
        except (ValueError, RuntimeError):
            raise first from None
    return {"speed_m_per_s": speed, "no_reference": no_ref,
            "unseen": min(1.0, wall_4h + QUICK_FACTOR * abs(wall_4h - wall_8h)),
            "nets": {n: [kb, kf, QUICK_FACTOR * abs(kb - coarse[n][0]), QUICK_FACTOR * abs(kf - coarse[n][1])]
                     for n, (kb, kf) in fine.items()}}


def _stored(d: Optional[dict]) -> Optional[_CutCoupling]:
    """A cache entry's coupling, None when it is not one (a miss)."""
    try:
        nets = {str(n): _Terms(*(float(x) for x in v)) for n, v in d["nets"].items()}     # type: ignore[index]
        out = _CutCoupling(float(d["speed_m_per_s"]), float(d["unseen"]),                 # type: ignore[index]
                           bool(d["no_reference"]), nets)                                 # type: ignore[index]
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    ok = out.speed_m_per_s > 0 and 0.0 <= out.unseen <= 1.0 and all(
        math.isfinite(x) for t in nets.values() for x in t)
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


class _Piece(NamedTuple):
    """A piece of a section taken with its middle cut (mm along its leg); ``off``: by net, how far Kb and Kf
    moved when the piece twice as long was halved."""
    start_mm: float
    end_mm: float
    cut: Cut
    off: Mapping[str, Tuple[float, float]] = {}


def _halved(whole: _CutCoupling, halves: Sequence[_CutCoupling]) -> Dict[str, Tuple[float, float]]:
    """By net, the change of Kb and Kf from a piece's middle cut to the mean of its halves' middle cuts."""
    none = _Terms(0.0, 0.0, 0.0, 0.0)
    out = {}
    for net in {n for got in (whole, *halves) for n in got.nets}:
        w, a, b = (got.nets.get(net, none) for got in (whole, *halves))
        out[net] = (abs((a.kb + b.kb) / 2 - w.kb), abs((a.kf + b.kf) / 2 - w.kf))
    return out


def _pieces(cutters: Sequence[PathCutter], sections: Sequence[Sequence[Section]], window_mm: Optional[float],
            rise_s: float, solver: _Solver) -> List[List[List[_Piece]]]:
    """Per leg and section, its pieces, every cut solved. A section along which the cut varies is halved until
    halving moves no net's noise by ``kb_limit`` of the swing (at an edge of ``rise_s``), at most
    :data:`MAX_HALVINGS` times and never into pieces under ``min_segment_mm``."""
    out: List[List[List[_Piece]]] = [[[] for _ in leg] for leg in sections]
    shortest, limit = 2.0 * solver.settings.min_segment_mm, solver.settings.kb_limit
    solver.run([s.cut for leg in sections for s in leg], "aggressor search")
    todo = []                                   # (leg, section, piece) still to be halved
    for i, leg in enumerate(sections):
        for k, s in enumerate(leg):
            piece = _Piece(s.start_mm, s.end_mm, s.cut)
            if s.uniform or s.end_mm - s.start_mm < shortest:
                out[i][k].append(piece)
            else:
                todo.append((i, k, piece))
    for depth in range(1, MAX_HALVINGS + 1):
        asked: Dict[int, List[Tuple[float, Optional[float], Optional[float]]]] = {}
        spans = []
        for i, _, p in todo:
            mid = 0.5 * (p.start_mm + p.end_mm)
            two = ((p.start_mm, mid), (mid, p.end_mm))
            spans.append(two)
            asked.setdefault(i, []).extend((0.5 * (a + b), window_mm, None) for a, b in two)
        cuts = {i: iter(cutters[i].cuts(req)) for i, req in asked.items()}
        halves = [[_Piece(a, b, next(cuts[i])) for a, b in two] for (i, _, _), two in zip(todo, spans)]
        solver.run([h.cut for two in halves for h in two], f"aggressor search, halving {depth}")
        again = []
        for (i, k, p), two in zip(todo, halves):
            whole, got = solver.done.get(p.cut.key), [solver.done.get(h.cut.key) for h in two]
            known = whole is not None and None not in got
            off = _halved(whole, got) if known else {}                      # type: ignore[arg-type]
            length = 1e-3 * (p.end_mm - p.start_mm)
            rough = not known or any(
                max(dkb * min(1.0, 2.0 * length / (whole.speed_m_per_s * rise_s)),      # type: ignore[union-attr]
                    dkf * length / rise_s) > limit for dkb, dkf in off.values())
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
    """The smallest edge-to-edge distance in the cut from the line to ``net``'s copper."""
    s = cut.signal
    return min(math.hypot(max(c.u0_mm - s.u1_mm, s.u0_mm - c.u1_mm, 0.0),
                          max(c.z0_mm - s.z1_mm, s.z0_mm - c.z1_mm, 0.0))
               for c in cut.copper if c.role == ROLE_NEIGHBOUR and c.net == net)


class _Span(NamedTuple):
    """One net along one section of a leg: the pieces' stretches and the errors' (mm along the leg)."""
    leg: int
    layer: str
    gap_mm: float
    stretches: Tuple[Stretch, ...]
    errors: Tuple[Stretch, ...]


def _shifted(stretches: Sequence[Stretch], by_mm: float) -> List[Stretch]:
    return [s._replace(start_mm=s.start_mm + by_mm, end_mm=s.end_mm + by_mm) for s in stretches]


def _mean(stretches: Sequence[Stretch], k: int) -> float:
    """The length-weighted mean of field ``k``."""
    return (math.fsum(s[k] * (s.end_mm - s.start_mm) for s in stretches)
            / math.fsum(s.end_mm - s.start_mm for s in stretches))


def _span(leg: int, layer: str, net: str, solved: Sequence[Tuple[_Piece, _CutCoupling]]) -> _Span:
    none = _Terms(0.0, 0.0, 0.0, 0.0)
    stretches, errors = [], []
    for p, got in solved:
        t, (dkb, dkf) = got.nets.get(net, none), p.off.get(net, (0.0, 0.0))
        stretches.append(Stretch(p.start_mm, p.end_mm, t.kb, t.kf, got.speed_m_per_s))
        errors.append(Stretch(p.start_mm, p.end_mm, t.kb_error + dkb, t.kf_error + dkf, got.speed_m_per_s))
    return _Span(leg, layer, min(_gap_mm(p.cut, net) for p, got in solved if net in got.nets),
                 tuple(stretches), tuple(errors))


def _sections(spans: Sequence[_Span], offsets: Sequence[float], drive: Drive) -> Tuple[AggressorSection, ...]:
    """The spans as reported, along the victim: the ones that touch, on one leg, on one layer and at about one
    gap (:data:`SAME_GAP_RATIO`), joined."""
    joined: List[Tuple[Tuple[str, int], List[float], List[Stretch]]] = []    # (layer, leg), gaps, stretches
    for sp in sorted(spans, key=lambda sp: offsets[sp.leg] + sp.stretches[0].start_mm):
        mine = _shifted(sp.stretches, offsets[sp.leg])
        if joined:
            at, gaps, before = joined[-1]
            if (at == (sp.layer, sp.leg) and abs(before[-1].end_mm - mine[0].start_mm) <= 1e-6
                    and max(*gaps, sp.gap_mm) <= SAME_GAP_RATIO * min(*gaps, sp.gap_mm)):
                gaps.append(sp.gap_mm)
                before += mine
                continue
        joined.append(((sp.layer, sp.leg), [sp.gap_mm], mine))
    return tuple(AggressorSection(m[0].start_mm, m[-1].end_mm, layer, min(gaps), _mean(m, 2), _mean(m, 3),
                                  next_peak_v(m, drive), fext_peak_v(m, drive), leg)
                 for (layer, leg), gaps, m in joined)


def _check_drive(what: str, d: Drive) -> None:
    if not (math.isfinite(d.swing_v) and d.swing_v > 0 and math.isfinite(d.rise_s) and d.rise_s > 0):
        raise ValueError(f"{what}: the swing and the ramp time must be > 0, not {d.swing_v!r} V and "
                         f"{d.rise_s!r} s")


def _assumed_drive(victim: Drive) -> Drive:
    """The victim's own drive standing in for an unknown aggressor's."""
    return victim._replace(source=ASSUMED_SOURCE, assumed=True)


def _windows_text(walks) -> str:
    windows = {layer: w for walk in walks for layer, w in walk.window_mm.items()}
    return ", ".join(f"{layer} {w:g} mm" for layer, w in sorted(windows.items()))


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
    (None: each layer's default); ``cache``: None, the default one. ``cancelled()`` True raises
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
    walks = []
    for cutter in victim_cutters:
        check_cancelled(cancelled, "aggressor search")
        walks.append(cutter.sections(window_mm))
    middles = [s.cut for w in walks for s in w.sections]
    runner = _extract._Runner(_workers(workers, middles, settings), cancelled, progress)
    solver = _Solver(settings, cache, runner)
    try:
        pieces = _pieces(victim_cutters, [w.sections for w in walks], window_mm, rise, solver)
    finally:
        runner.close()
    done = solver.done

    offsets: List[Optional[float]] = [None] * len(walks)         # each leg's start on its first route (mm)
    for r in routes:
        at = 0.0
        for i in r:
            offsets[i] = at if offsets[i] is None else offsets[i]
            at += walks[i].track_length_mm
    spans: Dict[str, List[_Span]] = {}
    unseen_s = [0.0] * len(walks)               # per leg: the sum of (b + b0)/2 x delay (s)
    unreliable, lost_mm = set(), 0.0
    for i, w in enumerate(walks):
        for s, mine in zip(w.sections, pieces[i]):
            solved = [(p, done[p.cut.key]) for p in mine if p.cut.key in done]
            for p in mine:
                length = p.end_mm - p.start_mm
                got = done.get(p.cut.key)
                if got is None:                 # nothing known: the whole charge, at the slowest speed
                    lost_mm += length
                    slow = math.sqrt(max([1.0] + [b.epsilon_r for b in p.cut.dielectrics]
                                         + [m.epsilon_r for m in p.cut.masks]))
                    unseen_s[i] += 1e-3 * length * slow / C_VACUUM
                    continue
                unseen_s[i] += got.unseen * 1e-3 * length / got.speed_m_per_s
                if got.no_reference:
                    unreliable |= set(got.nets)
            for net in sorted({n for _, got in solved for n in got.nets} - own):
                spans.setdefault(net, []).append(_span(i, s.layer, net, solved))

    items: List[AggressorEstimate] = []
    under_v, n_under = 0.0, 0
    for net, mine in spans.items():
        channel = channels.get(net)
        drive = drives[channel] if channel is not None else unknown
        near = far = near_error = far_error = 0.0
        for r in routes:
            line, errors, at = [], [], 0.0
            for i in r:
                for sp in mine:
                    if sp.leg == i:
                        line += _shifted(sp.stretches, at)
                        errors += _shifted(sp.errors, at)
                at += walks[i].track_length_mm
            near = max(near, next_peak_v(line, drive))
            far = max(far, fext_peak_v(line, drive), key=abs)
            near_error = max(near_error, next_peak_v(errors, drive))
            far_error = max(far_error, fext_peak_v(errors, drive))
        peak, error = max(near, abs(far)), max(near_error, far_error)
        felt = [sp for sp in mine if max(s.kb for s in sp.stretches) >= settings.kb_limit]
        if not felt and net not in quiet:
            under_v += peak + error
            n_under += 1
            continue
        items.append(AggressorEstimate(
            net=net, channel=channel, drive=drive, next_v=near, fext_v=far, peak_v=peak,
            coupled_length_mm=math.fsum(sp.stretches[-1].end_mm - sp.stretches[0].start_mm for sp in felt),
            sections=_sections(felt or mine, [x or 0.0 for x in offsets], drive),
            state="quiet" if net in quiet else "no_channel" if channel is None else "left_out",
            error_v=error, error_reliable=net not in unreliable, next_error_v=near_error,
            fext_error_v=far_error))
    items.sort(key=lambda a: (-a.peak_v, a.net))
    chosen = list(dict.fromkeys(a.channel for a in items if a.state == "left_out"))[:max_aggressors]
    items = [replace(a, state="simulated") if a.state == "left_out" and a.channel in chosen else a
             for a in items]

    outside_v = swing / rise * max(math.fsum(unseen_s[i] for i in r) for r in routes)
    bare_mm = math.fsum(w.region_length_mm for w in walks)
    assumptions = list(_ASSUMPTIONS)
    if other_nets is None:
        assumptions.append("nets without a channel, seen or not: the victim's own driver's swing and edge, "
                           "assumed (good for ranking, never for a pass)")
    assumptions.append(f"copper outside the coupling window ({_windows_text(walks)}) and what its edge "
                       f"takes from the nets inside: at most {outside_v:.3g} V in all, from the line's "
                       f"charge on the window's walls, for a {swing:g} V swing and a {rise * 1e12:.4g} ps "
                       "edge")
    if n_under:
        assumptions.append(f"{n_under} net(s) under the coupling limit (Kb < {settings.kb_limit:g}) not "
                           f"listed: their {under_v:.3g} V added to the bound of what is not seen")
    if bare_mm > 0:
        assumptions.append(f"{bare_mm:.3g} mm of the victim's track lie over pads, vias and branches: no "
                           "coupling is estimated there")
    warnings = []
    if lost_mm > 0:
        why = "; ".join(sorted(set(solver.failed.values()))[:3])
        warnings.append(f"the cuts of {lost_mm:.3g} mm of line could not be solved ({why}): any net may "
                        "couple there, counted whole in the bound of what is not seen")
    if unreliable - own:
        warnings.append("the victim has no reference copper on part of its length: the estimates of the nets "
                        "there have no reliable error")
    left_v = math.fsum(a.peak_v + a.error_v for a in items if a.state in ("left_out", "no_channel"))
    return AggressorRanking(items=tuple(items), left_out_total_v=left_v, unseen_bound_v=outside_v + under_v,
                            assumptions=tuple(assumptions), warnings=tuple(warnings),
                            unseen_assumed=unknown.assumed)
