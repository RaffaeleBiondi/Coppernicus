"""Coupled lines of a group (0.7.0): where the paths of several nets run side by side, one cross-section
per coupled stretch, and its N-conductor matrices with a stated error.

Members keep their names in the group's order; a member is a channel, its legs its paths. Copper that is not a
member is at 0 V in both solves (dielectric and vacuum) and ``L = mu0 eps0 inv(C0)`` of the members only, so
``L C = mu eps I`` holds in a homogeneous dielectric (a stripline shows no false far-end noise). It
differs from the single line's convention of ``si extract`` (neighbours carry no current) at second
order in the coupling. Net-less copper stays charge-neutral, as in ``si extract``.

Geometry (:func:`coupled_geometry`)
    The first member's paths are walked as :func:`~coppernicus.engine.si.sections.channel_sections` cuts them.
    At a point of its line, another member is where the cut (the line across the track) meets the centre-line
    of that member's own path: the meeting point gives its layer, its distance across and its path position,
    exact for straight and arc pieces. It is coupled there when its line (not a pad's, via's or branch's
    region, on either path) lies within 15 heights (:data:`REACH_SHARE` of the coupling window's 30) and runs
    within :data:`MAX_ANGLE_DEG` of the first member's direction; steeper copper is a crossing: listed, not
    coupled. The height is a line's distance to the plane it faces (:func:`line_heights`; of two lines, the
    larger), not to the next copper layer, which may be empty there. Where a line faces no plane, the largest
    distance known for it is used and the section's errors are not reliable. Only where the plane is open for
    the clearance hole of a via, or of a few grown together (any net's;
    :class:`~coppernicus.engine.si.sections.ViaRim`), is the stretch no line, as at a pad or a via: no
    section holds it, its length is in the assumptions, and the noise there is the caller's to add
    (:func:`~coppernicus.engine.si.crosstalk.outside_sections`).
    0 V copper that covers both lines from between their layers shields them: listed, not coupled.
    The member's place in the cut is its true width about that point (the chord of an oblique track is
    wider). Stretches where the first member is absent are not looked at.
    A stretch of a path belongs to one section only: where the first member passes the same stretch twice, the
    closer pass keeps it and a warning says so.

Sections
    Neighbouring stretches with the same members, layers and directions are one section while their cuts are
    the same within :data:`NEAR_H` heights of the members over their plane. Copper that changes beyond that
    is not followed: it moves L and C by at most :data:`FAR_CHANGE_PCT` (measured), which is added to the
    errors. A bend is inside its section: the outer member's extra length there (and the bit of the inner
    turn where the cut misses the other member) is in the spans, and the coupled length is the shortest span.
    Changed stretches of at most one dielectric height (:data:`LUMP_H`) are lumped into a longer one beside
    them: ``lumps`` keeps their lengths and cuts, and what each term of L and C is off by for taking the
    section's own cut there, weighted by its length, is added to the section's errors.
    A stretch whose cut varies along it (a gap that opens, a plane's round edge) is its own section, with its
    start, middle and end cuts. It is halved while the gap between two members changes too much from its
    middle to its ends (:data:`GAP_STEP`); its matrices are the middle cut's, and the change to the end cuts,
    term by term, is added to the errors. Nothing is averaged.

The cut of a section
    ``CoupledSection.cut`` is not a cut of the walk: its u runs from the middle of the members, its ``signal``
    is the member whose net sorts first (not always the group's first member), its "neighbour" copper is the
    other members, and all other copper is one 0 V net (:data:`ZERO_NET`). So the same stretch gives the same
    cut, hence the same solve, whichever member is walked. ``nets`` says which net each member has there.

At bends (:class:`Turn`)
    Two kinds of coupling are in no section and are counted instead, by whoever judges: a straight piece of a
    member steeper than :data:`MAX_ANGLE_DEG` to the first member's, and a stretch that the first member
    passes twice, no longer than the two are apart (:data:`TWICE_APART`). Each point of the steep piece counts
    as if the other line ran past it side by side at its distance, all along the piece (past the reach too),
    half a width added at its ends for the copper past the centre-line's. That is at least what they couple: a
    straight line has no more to give to a point than an endless one that near, and the current's part is less
    still, by the cosine of the angle (tests/test_si_turns.py, on lines up to eight times as wide as their
    gap). The coupling at a distance is a section's of the same two members, on the same layers and no further
    apart, scaled by :func:`_decay`; or what it is without the 0 V copper beside the section's lines, if more
    (:func:`turn_kb`): a leg may leave that copper. Where no section is that close, or copper lies between the
    two there, nothing bounds it: an issue, as a crossing is. What is not counted is in the assumptions: legs
    that never come within reach, curved pieces, and two members where the first one is absent.

Matrices (:func:`group_matrices`)
    Solved at the settings' level (``extract.COUPLED_LEVELS``) and kept in the cache with what every mesh
    level gave, so that the rule for their errors
    (:func:`~coppernicus.engine.si.coupling_error.matrix_errors`) can change without a new solve. Every cut
    of a section is solved: its own, its ends' and its lumps'.

What is not modelled is said
    ``CoupledSection.between``: the nets of copper that lies between two members and is neither a member there
    nor a reference: held at 0 V, it hides most of their coupling, which its own signal would pass on.
    ``CoupledGeometry.without_first``: over which length two members run side by side where the first one is
    absent."""

from __future__ import annotations

import math
import weakref
from dataclasses import dataclass, field, replace
from typing import Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

import numpy as np
import shapely
import shapely.ops
from kipi.core.geometry.copper import net_layer_copper
from kipi.core.model.board import BoardSnapshot

from coppernicus.engine.si.coupling_error import MatrixErrors, cut_features, kf_matrix, matrix_errors
from coppernicus.engine.si.extract import (
    LINE,
    NEAR_QUANTUM_MM,
    ExtractionCache,
    ExtractorSettings,
    JobProgress,
    coupled_entries,
    cut_cross_section,
)
from coppernicus.engine.si.sections import (
    EVENT_TOL_MM,
    MIN_CHORD_MM,
    ROLE_FLOATING,
    ROLE_NEIGHBOUR,
    ROLE_REFERENCE,
    ROLE_SIGNAL,
    Cancel,
    Cut,
    CutCopper,
    LineHeight,
    PathCutter,
    Section,
    SectionsError,
    _Arc,
    _edge_line,
    _frame,
    check_cancelled,
    facing_height_mm,
    joined_holes,
    line_heights,
)
from coppernicus.engine.si.stackup import DEFAULT_WINDOW_H_FACTOR
from coppernicus.engine.si.topology import ARC, CHORD_MM, Edge, board_tracks, track_line
from coppernicus.engine.si.via_holes import REACH_MM, TOUCH_MM, via_holes
from coppernicus.engine.si.xsection import CrossSection

#: A member runs beside the first one up to this angle between their directions (45 degrees, a usual bend,
#: included); steeper, it crosses it.
MAX_ANGLE_DEG = 45.0
#: The share of the coupling window (default 30 heights over the plane, each side) a member must lie in to be
#: coupled: 15 heights, where Kb is about 1e-3 at most; the rest keeps the 0 V walls of the solve away.
REACH_SHARE = 0.5
#: Copper further than this many heights from every member does not split a section. The height is the
#: distance to the plane a member faces (:func:`_near_mm`), here one that reaches :data:`NEAR_BESIDE` times
#: its distance beyond the member: over a narrower one, far copper moves L by up to 1.6 % (measured). A member
#: that faces none: everything in the window counts.
NEAR_BESIDE = 5.0
NEAR_H = 8.0
#: What copper beyond NEAR_H can move a term of L or C, in % of the two members' own terms. Measured on
#: fifteen cuts (microstrip and stripline, one to six layer gaps to the plane, gaps of 0.5 to 6 heights,
#: unequal widths, a mask, broadside, three members; tests/test_si_coupled.py has them), the far copper of
#: every layer full, ended or missing, on one side or both: at most 0.121 % (L of a microstrip); stated with a
#: margin.
FAR_CHANGE_PCT = 0.2
#: What it can move Kf, in % of the two lines' 1 / speed: L and C move together. Measured on the same cuts, a
#: three-line stripline and striplines of Er 3.8 and 4.5: at most 0.012 % (a microstrip); inner layers 0.0004.
FAR_KF_PCT = 0.02
#: A varying stretch is halved while the closeness 1 / (1 + gap / h)^2 of two members changes by more than
#: this from its middle to an end, down to MIN_PIECE_MM. The closeness only chooses where to cut: the change
#: that is left is measured by the solves at the ends.
GAP_STEP = 0.025
MIN_PIECE_MM = 0.05
#: A changed stretch of at most this many dielectric heights is lumped into a longer one beside it.
LUMP_H = 1.0
#: 0 V copper between two members' layers shields them when it covers both and, beside each, this many times
#: its own distance from it.
SHIELD_MARGIN = 5.0
#: Members whose L and C differ by less than this (relative) are a symmetric pair: the error of the averaged
#: modes is of second order in it.
SYMMETRY_TOL = 1e-3
#: A stretch that the first member passes twice is a :class:`Turn` up to this many times the distance between
#: the two lines there, across its cuts; a longer one is missing. At a corner of a degrees between two lines d
#: apart, the outer one is 2 d tan(a / 2) longer: 0.83 d at 45 degrees, the most a cut looks across. A stretch
#: longer than d comes from no such corner.
TWICE_APART = 1.0
#: A steep leg counts by a section's coupling from this much closer (mm) than the lines are there: rounding.
_AS_CLOSE_MM = 1e-3
#: Why the coupling at a bend is a doubt and not counted.
NOT_BOUNDED = ("no coupled section of the two bounds it: on the same layers, as close, as wide, with a plane "
               "and nothing between them")
#: Why a member may couple further than its cut looks (``CoupledSection.unsure``).
NO_FACING_PLANE = ("a member faces no plane (0 V copper as wide as the line and its distance on each side): "
                   "lines further away than those looked at may couple")
NARROW_WINDOW = "the window given is narrower than 30 heights over the plane: lines beyond it may couple"
#: The net of all 0 V copper in a section's cut.
ZERO_NET = "0 V"
#: The cut is taken this much wider than its window, which is centred on the members.
_CUT_ROOM = 1.25
_TOL_MM = 1e-6
#: No stretch shorter than this is cut off at an event (0.1 um); two sections' spans of one path that overlap
#: by about as little are trimmed.
_SLIVER_MM = 1e-4
_COS_LIMIT = math.cos(math.radians(MAX_ANGLE_DEG)) - 1e-6


class MemberSpan(NamedTuple):
    """The stretch of one member's path in a coupled section (mm along its path ``path``, start < end);
    ``reversed``: its path runs against the first member's there."""
    member: str
    path: int
    start_mm: float
    end_mm: float
    reversed: bool


class Lump(NamedTuple):
    """Changed stretches of a section with one cut: their length in all (mm) and their cuts, as the section's
    own (``cut_start`` / ``cut_end`` None: even); ``far_changes`` as :class:`CoupledSection`'s; ``at``: where
    each of them is on the first member's path (start and end, mm)."""
    length_mm: float
    cut: Cut
    cut_start: Optional[Cut] = None
    cut_end: Optional[Cut] = None
    far_changes: bool = False
    at: Tuple[Tuple[float, float], ...] = ()


class Between(NamedTuple):
    """Copper of ``net``, neither a member there nor a reference, between ``members`` (two, in the group's
    order), on the layer of either or on one between them, over ``length_mm`` of the first member's path."""
    net: str
    members: Tuple[str, str]
    length_mm: float


class Like(NamedTuple):
    """A section that bounds the coupling of a :class:`Turn`: its index; what its coupling is multiplied by
    for the turn's distance; and the two lines' mutual inductance (H/m) at that distance over the plane
    alone."""
    section: int
    factor: float
    open_lm_h_per_m: float


class Turn(NamedTuple):
    """Coupling at a bend that no section holds, of the first member (``at[0]``) and another (``at[1]``), each
    with the stretch of its path it is on: a steep leg after a turn, or (``twice``) a short
    stretch that a closer pass of the first member has. It counts as ``length_mm`` of the two side by
    side at ``distance_mm``, the closest (centre-lines; the length is then shorter than the leg, which moves
    away): at most the coupling by a section of ``like``, the largest of them (:func:`turn_kb`). ``at`` is
    where the two are within reach."""
    at: Tuple[MemberSpan, MemberSpan]
    length_mm: float
    distance_mm: float
    twice: bool
    like: Tuple[Like, ...]


class Beside(NamedTuple):
    """Two members side by side over ``length_mm`` where the first member is absent: not modelled."""
    members: Tuple[str, str]
    length_mm: float


@dataclass(frozen=True, eq=False)
class CoupledSection:
    """A stretch where the same members run side by side: one span per member, the cut (module docstring "The
    cut of a section"), and the coupled length (the shortest span; a longer member keeps its remainder as a
    single line). ``cut_start`` / ``cut_end``: the cuts at the first member's start and end of a stretch that
    varies along it (None: it does not). Per span, ``nets``: the member's net, ``layers``: its copper layer.
    ``far_changes``: copper beyond :data:`NEAR_H` changes along it. ``lumped_mm``: changed stretches lumped
    into it, ``lumps`` which. ``between``: the nets that hide its members from each other.
    ``no_reference``: the first member has no confirmed reference in the cut (or in a lump's). ``unsure``: why
    a member may couple further than its window looks (empty: it does not); the errors are then not
    reliable."""
    index: int
    spans: Tuple[MemberSpan, ...]
    cut: Cut
    length_mm: float
    cut_start: Optional[Cut] = None
    cut_end: Optional[Cut] = None
    nets: Tuple[str, ...] = ()
    layers: Tuple[str, ...] = ()
    far_changes: bool = False
    lumped_mm: float = 0.0
    no_reference: bool = False
    lumps: Tuple[Lump, ...] = ()
    between: Tuple[Between, ...] = ()
    unsure: str = ""

    @property
    def net_of(self) -> Dict[str, str]:
        """Member -> its net in this section."""
        return {s.member: n for s, n in zip(self.spans, self.nets)}

    def gap_mm(self, a: str, b: str) -> float:
        """The distance between the copper of members ``a`` and ``b`` in the (middle) cut: across and up."""
        lines = {c.net: c for c in (self.cut.signal, *self.cut.copper)
                 if c.role in (ROLE_SIGNAL, ROLE_NEIGHBOUR)}
        p, q = lines[self.net_of[a]], lines[self.net_of[b]]
        return math.hypot(max(p.u0_mm - q.u1_mm, q.u0_mm - p.u1_mm, 0.0),
                          max(p.z0_mm - q.z1_mm, q.z0_mm - p.z1_mm, 0.0))


@dataclass(frozen=True, eq=False)
class CoupledGeometry:
    """The coupled sections of a group, in the first member's path order. ``track_lengths_mm``: per member,
    the track length of each of its paths. ``without_first``: the members side by side where the first one is
    absent. ``turns``: the coupling at bends that is in no section and in no issue: whoever judges with the
    sections must add it (:func:`turn_kb`)."""
    members: Tuple[str, ...]
    sections: Tuple[CoupledSection, ...]
    issues: Tuple[str, ...] = ()
    assumptions: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()
    track_lengths_mm: Tuple[Tuple[float, ...], ...] = ()
    without_first: Tuple[Beside, ...] = ()
    turns: Tuple[Turn, ...] = ()

    def remainder_mm(self, member: str, path: int) -> float:
        """The track of ``member``'s path ``path`` that is in no coupled length (its single line, regions
        included): the track length minus the coupled lengths of the sections it is in."""
        return self.track_lengths_mm[self.members.index(member)][path] - math.fsum(
            s.length_mm for s in self.sections for x in s.spans if (x.member, x.path) == (member, path))


@dataclass(frozen=True, eq=False)
class GroupMatrices:
    """L (H/m) and Maxwell C (F/m) of ``members``, symmetric, in their order, with the absolute error of
    each term; ``error_reliable`` False: no error here is a bound, ``reason`` says why. ``level``: "full",
    "quick" or "super_quick"."""
    members: Tuple[str, ...]
    l_h_per_m: np.ndarray
    c_f_per_m: np.ndarray
    l_error_h_per_m: np.ndarray
    c_error_f_per_m: np.ndarray
    error_reliable: bool
    level: str
    reason: str = ""
    #: The absolute error of Kf (:func:`coupling`), [victim, other]; None: from L's and C's errors.
    kf_error_s_per_m: Optional[np.ndarray] = None
    #: The members with no reference in a cut but the walls of the box: their terms depend on the box.
    no_reference: Tuple[str, ...] = ()


class Coupling(NamedTuple):
    """Weak-coupling coefficients of ``other`` onto the victim (:func:`coupling` has the formulas): Kb (no
    unit), Kf (s/m, signed), their absolute errors, and the speeds of the victim's line and of the other's."""
    kb: float
    kf_s_per_m: float
    kb_error: float
    kf_error_s_per_m: float
    speed_m_per_s: float
    other_speed_m_per_s: float = math.nan


class PairZ(NamedTuple):
    """A pair's impedances (ohm): ``zdiff`` = 2 ``zodd``, ``zcm`` = ``zeven`` / 2, with absolute errors;
    ``symmetric`` False: unequal members, the values are a stated approximation."""
    zodd: float
    zeven: float
    zdiff: float
    zcm: float
    zdiff_error: float
    zcm_error: float
    symmetric: bool


# ---- the members' lines ---------------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class _Strip:
    """A stretch of one track piece of a member that is line (no region): ``t0``..``t1`` along the piece,
    which starts at path position ``offset``."""
    member: str
    path: int
    edge: Edge
    frame: object
    offset: float
    t0: float
    t1: float
    z0: float
    z1: float
    layer: str
    height: float
    found: bool

    @property
    def width(self) -> float:
        return self.edge.width_mm

    def xy(self, t: float):
        return self.frame.line(t)[0]


class _Place(NamedTuple):
    """Where a cut meets a strip's centre-line: along the piece, across the cut, and the cosine between the
    two directions (negative: opposite)."""
    t: float
    u: float
    cos: float


def _place(first, strip: _Strip, s: float, near_u: Optional[float] = None) -> Optional[_Place]:
    """The place of ``strip`` (its piece continued past its ends) in the cut at ``s`` of the first member's
    piece ``first``. An arc can meet the cut twice: the meeting nearest ``near_u``, or (None) one on the
    strip, the nearest to the first member."""
    p, n = first.line(s)
    px, py, nx, ny = float(p[0]), float(p[1]), float(n[0]), float(n[1])
    dx, dy = ny, -nx                                       # n is the left normal of the direction d
    f = strip.frame
    if not isinstance(f, _Arc):
        ax, ay, ex, ey = float(f.A[0]), float(f.A[1]), float(f.d[0]), float(f.d[1])
        cos = ex * dx + ey * dy
        if abs(cos) < 1e-9:
            return None
        t = ((px - ax) * dx + (py - ay) * dy) / cos
        return _Place(t, (ax + t * ex - px) * nx + (ay + t * ey - py) * ny, cos)
    wx, wy = px - float(f.C[0]), py - float(f.C[1])
    b = nx * wx + ny * wy
    disc = b * b - (wx * wx + wy * wy - f.R * f.R)
    if disc < 0.0:
        return None
    found = []
    for u in (-b - math.sqrt(disc), -b + math.sqrt(disc)):
        phi = math.atan2(wy + u * ny, wx + u * nx)
        turn = 2.0 * math.pi * f.R
        t = f.R * ((f.sigma * (phi - f.a0)) % (2.0 * math.pi))
        if t > f.L + 0.5 * (turn - f.L):                   # nearer the arc's start than its end
            t -= turn
        found.append(_Place(t, u, f.sigma * (-math.sin(phi) * dx + math.cos(phi) * dy)))
    if near_u is not None:
        return min(found, key=lambda x: abs(x.u - near_u))
    return min(found, key=lambda x: (not strip.t0 - _TOL_MM <= x.t <= strip.t1 + _TOL_MM, abs(x.u)))


def _beside(place: Optional[_Place], strip: _Strip, reach: float) -> bool:
    return (place is not None and strip.t0 - _TOL_MM <= place.t <= strip.t1 + _TOL_MM
            and abs(place.cos) >= _COS_LIMIT and abs(place.u) + 0.5 * strip.width <= reach + 1e-9)


def _strips(member: str, k: int, cutter: PathCutter, nets: Sequence[str]) -> List[_Strip]:
    """The line stretches of a member's path, piece by piece, each at one height over its plane (``nets``: the
    members'); none over a via's clearance hole."""
    out = []
    pieces = [(e, off, _frame(e, forward, 1.0)[0], cutter.layer(e.layer_id))
              for e, forward, off in cutter.track_pieces]
    # A region of no length (two pads' copper that just meets) ends a stretch too.
    joints = [r.start_mm for r in cutter.default.regions if r.end_mm - r.start_mm <= _TOL_MM]
    for a, b, h, found, *_ in (x for x in line_heights(cutter, nets) if not x.bare_rim):
        for e, off, frame, layer in pieces:
            lo, hi = max(a - off, 0.0), min(b - off, e.length_mm)
            if hi - lo <= _TOL_MM:
                continue
            cuts = [lo, *(x - off for x in joints if lo < x - off < hi), hi]
            out += [_Strip(member, k, e, frame, off, t0, t1, layer.z_bottom_mm, layer.z_top_mm, layer.name, h,
                           found) for t0, t1 in zip(cuts, cuts[1:]) if t1 - t0 > _TOL_MM]
    return out


def _region_in(cutter: PathCutter, a: float, b: float) -> bool:
    """Whether a pad, via or branch region of the path, or a via's clearance hole, lies in the gap [a, b]
    between two stretches of line (a region of length 0 at their joint included)."""
    holes = (x for x in cutter.via_rims if x.bare)
    return any(r.start_mm >= a - _TOL_MM and r.end_mm <= b + _TOL_MM
               for r in (*cutter.default.regions, *holes))


# ---- stretches of the first member ----------------------------------------------------------------------


class _Match(NamedTuple):
    """A member beside the first one over a stretch: its strip, and its place at the start, middle and end."""
    strip: _Strip
    start: _Place
    mid: _Place
    end: _Place

    @property
    def span(self) -> Tuple[float, float]:
        """Its path positions at the first member's start and end of the stretch (falling: reversed)."""
        return self.strip.offset + self.start.t, self.strip.offset + self.end.t


@dataclass
class _Bit:
    """A stretch [a, b] of piece ``piece`` of the first member's path ``path`` with no event inside."""
    path: int
    piece: int
    a: float
    b: float
    section: Section
    matches: Dict[str, _Match]
    height: LineHeight                      # the first member's there
    cuts: Tuple[Cut, ...] = ()              # its group cuts: one, or start, middle, end
    sig: Optional[tuple] = None             # what is near its members; None: it varies along it
    no_reference: bool = False
    between: frozenset = frozenset()        # (net, member, member): hiding copper in any of its cuts
    unsure: str = ""


@dataclass
class _Walk:
    """One path of the first member being walked: its cutter, pieces, frames, z and the strips near each."""
    k: int
    cutter: PathCutter
    window_mm: Optional[float]
    pieces: tuple = ()
    frames: list = field(default_factory=list)
    near: List[List[_Strip]] = field(default_factory=list)
    parts: List[List[Tuple[float, float, Section, LineHeight]]] = field(default_factory=list)

    def h(self, i: int) -> float:
        """The dielectric height beside piece ``i``."""
        return self.cutter.layer_window_mm(self.pieces[i][0].layer_id) / DEFAULT_WINDOW_H_FACTOR

    def reach(self, height: float) -> float:
        """How far across a member can lie to be coupled, for the larger height of the two lines."""
        return REACH_SHARE * (DEFAULT_WINDOW_H_FACTOR * height if self.window_mm is None else self.window_mm)


def _box(strip_or_frame, a: float, b: float) -> Tuple[float, float, float, float]:
    f = strip_or_frame
    if isinstance(f, _Arc):
        return (f.C[0] - f.R, f.C[1] - f.R, f.C[0] + f.R, f.C[1] + f.R)
    p, q = f.line(a)[0], f.line(b)[0]
    return (min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1]))


def _start_walk(k: int, cutter: PathCutter, strips: Sequence[_Strip], window_mm: Optional[float],
                nets: Sequence[str]) -> _Walk:
    w = _Walk(k, cutter, window_mm, cutter.track_pieces)
    at = {e.id: i for i, (e, _, _) in enumerate(w.pieces)}
    w.parts = [[] for _ in w.pieces]
    for x in (h for h in line_heights(cutter, nets) if not h.bare_rim) if w.pieces else ():
        runs: List[list] = []                              # its stretches by layer: (layer id, start, end)
        for s in cutter.sections_over(None, x.start_mm, x.end_mm):
            if runs and runs[-1][0] == s.layer_id:
                runs[-1][2] = min(s.end_mm, x.end_mm)
            else:
                runs.append([s.layer_id, max(s.start_mm, x.start_mm), min(s.end_mm, x.end_mm)])
        # A line higher than its layer's gap is walked again with its own window: copper changes further out.
        wide = DEFAULT_WINDOW_H_FACTOR * x.height_mm
        for layer_id, lo, hi in runs:
            narrow = window_mm is not None or wide <= cutter.layer_window_mm(layer_id) * (1 + 1e-3)
            for q in cutter.sections_over(window_mm if narrow else round(wide, 3), lo, hi):
                for p in q.pieces:
                    off = w.pieces[at[p.edge]][2]
                    a, b = max(p.start_mm, lo - off), min(p.end_mm, hi - off)
                    if b > a:
                        w.parts[at[p.edge]].append((a, b, q, x))
    boxes = [(s, _box(s.frame, s.t0, s.t1)) for s in strips]
    most = max((s.height for s in strips), default=0.0)
    for i, (e, forward, _) in enumerate(w.pieces):
        r = w.reach(max([most, *(x.height_mm for *_, x in w.parts[i])]))
        frame, _ = _frame(e, forward, max(r, e.width_mm))
        w.frames.append(frame)
        x0, y0, x1, y1 = _box(frame, 0.0, e.length_mm)
        w.near.append([s for s, q in boxes
                       if q[0] <= x1 + r and q[2] >= x0 - r and q[1] <= y1 + r and q[3] >= y0 - r])
    return w


def _events(w: _Walk, i: int, height: float) -> List[float]:
    """Where along piece ``i`` a member starts or stops being beside it: its strips' ends, and where its angle
    or distance passes the limit; ``height``: the first member's there."""
    frame, L = w.frames[i], w.pieces[i][0].length_mm
    out: List[float] = []
    for st in w.near[i]:
        reach = w.reach(max(height, st.height))
        ss, us = frame.params(np.array([st.xy(st.t0), st.xy(st.t1)]))
        out += [float(s) for s, u in zip(ss, us) if abs(u) <= reach + _TOL_MM]
        if not isinstance(frame, _Arc) and st.edge.kind != ARC:
            p0, p1 = _place(frame, st, 0.0), _place(frame, st, L)
            if p0 is not None and p1 is not None and abs(p1.u - p0.u) > _TOL_MM:
                x = reach - 0.5 * st.width
                out += [L * (lim - p0.u) / (p1.u - p0.u) for lim in (-x, x)]
            continue
        n = min(max(16, int(math.ceil(4.0 * L / reach))), 400)
        grid = [L * j / n for j in range(n + 1)]
        flags = [_beside(_place(frame, st, s), st, reach) for s in grid]
        for (a, fa), (b, fb) in zip(zip(grid, flags), zip(grid[1:], flags[1:])):
            if fa == fb:
                continue
            while b - a > 0.1 * _TOL_MM:
                m = 0.5 * (a + b)
                a, b = (m, b) if _beside(_place(frame, st, m), st, reach) == fa else (a, m)
            out.append(0.5 * (a + b))
    return [s for s in out if 0.0 < s < L]


def _closeness(gap: float, h: float) -> float:
    return 1.0 / (1.0 + gap / h) ** 2


def _gap(au: float, aw: float, az: Tuple[float, float], bu: float, bw: float, bz: Tuple[float, float]
         ) -> float:
    return math.hypot(max(abs(au - bu) - 0.5 * (aw + bw), 0.0), max(az[0] - bz[1], bz[0] - az[1], 0.0))


def _z(w: _Walk, i: int) -> Tuple[float, float]:
    layer = w.cutter.layer(w.pieces[i][0].layer_id)
    return layer.z_bottom_mm, layer.z_top_mm


def _strength(w: _Walk, i: int, m: _Match) -> float:
    st = m.strip
    return _closeness(_gap(0.0, w.pieces[i][0].width_mm, _z(w, i), m.mid.u, st.width, (st.z0, st.z1)), w.h(i))


def _bits(w: _Walk, i: int, extra: Sequence[float]) -> List[_Bit]:
    """Piece ``i``'s line stretches cut at every event, each with the closest place of every member there."""
    frame, out, events = w.frames[i], [], {}
    for a, b, sec, x in w.parts[i]:
        if x.height_mm not in events:
            events[x.height_mm] = sorted({*_events(w, i, x.height_mm), *extra})
        marks = [a]
        for s in events[x.height_mm]:
            if marks[-1] + _SLIVER_MM < s < b - _SLIVER_MM:
                marks.append(s)
        for lo, hi in zip(marks, marks[1:] + [b]):
            mid, matches = 0.5 * (lo + hi), {}
            for st in w.near[i]:
                p = _place(frame, st, mid)
                if not _beside(p, st, w.reach(max(x.height_mm, st.height))):
                    continue
                m = _match(frame, st, lo, mid, hi, p)
                if m is not None and (st.member not in matches or _strength(w, i, m)
                                      > _strength(w, i, matches[st.member])):
                    matches[st.member] = m
            out.append(_Bit(w.k, i, lo, hi, sec, matches, x))
    return out


def _match(frame, st: _Strip, lo: float, mid: float, hi: float, p: _Place) -> Optional[_Match]:
    a, b = _place(frame, st, lo, p.u), _place(frame, st, hi, p.u)
    return None if a is None or b is None else _Match(st, a, p, b)


def _overlaps(walks: Sequence[_Walk], bits: Sequence[_Bit]):
    """Pairs of (start, end, bit, match) of one member's path that hold the same stretch of it."""
    by_path: Dict[Tuple[str, int], List[tuple]] = {}
    for x in bits:
        for m in x.matches.values():
            lo, hi = sorted(m.span)
            by_path.setdefault((m.strip.member, m.strip.path), []).append((lo, hi, x, m))
    out = []
    for claims in by_path.values():
        claims.sort(key=lambda c: c[:2])
        open_: List[tuple] = []
        for c in claims:
            open_ = [o for o in open_ if o[1] > c[0] + 2 * _SLIVER_MM]
            out += [(o, c) for o in open_ if c[1] > c[0] + 2 * _SLIVER_MM]
            open_.append(c)
    return out


def _elementary(walks: Sequence[_Walk], cancelled: Cancel) -> Tuple[List[_Bit], List[tuple]]:
    """Every line stretch of the first member with its members, each stretch of a member's path in one of them
    only: the closer keeps it. Also what the others lost: (member, the bit, where its piece starts on the
    first member's path, the match)."""
    extra: Dict[Tuple[int, int], List[float]] = {}
    bits: List[_Bit] = []
    for _ in range(4):
        bits = []
        for n, w in enumerate(walks):
            for i in range(len(w.pieces)):
                check_cancelled(cancelled, "coupled geometry")
                bits += _bits(w, i, extra.get((n, i), ()))
        added = False
        for one, two in _overlaps(walks, bits):            # cut each where the other's claim ends inside it
            for (_, _, x, m), (lo, hi, _, _) in ((one, two), (two, one)):
                frame = walks[x.path].frames[x.piece]
                for t in (lo, hi):
                    s = float(frame.params(np.array([m.strip.xy(t - m.strip.offset)]))[0][0])
                    if x.a + _SLIVER_MM < s < x.b - _SLIVER_MM:
                        extra.setdefault((x.path, x.piece), []).append(s)
                        added = True
        if not added:
            break
    lost: List[tuple] = []

    def strength(claim: tuple) -> float:
        return _strength(walks[claim[2].path], claim[2].piece, claim[3])
    for one, two in sorted(_overlaps(walks, bits), key=lambda p: -max(map(strength, p))):
        if any(c[2].matches.get(c[3].strip.member) is not c[3] for c in (one, two)):
            continue                                       # one of them is already gone
        weak = min((two, one), key=strength)
        x, name = weak[2], weak[3].strip.member
        del x.matches[name]
        off = walks[x.path].pieces[x.piece][2]
        lost.append((name, x, off, weak[3]))
    return bits, lost


def _halved(w: _Walk, x: _Bit) -> List[_Bit]:
    """``x`` cut in halves while the closeness of two members changes too much along it (GAP_STEP)."""
    e = w.pieces[x.piece][0]
    h = max(x.height.height_mm, *(m.strip.height for m in x.matches.values()), 0.0)

    def places(which: str) -> List[tuple]:
        return [(0.0, e.width_mm, _z(w, x.piece))] + [
            (getattr(m, which).u, m.strip.width, (m.strip.z0, m.strip.z1)) for m in x.matches.values()]
    start, mid, end = places("start"), places("mid"), places("end")
    n = len(mid)
    change = max((abs(_closeness(_gap(*p[i], *p[j]), h) - _closeness(_gap(*mid[i], *mid[j]), h))
                  for p in (start, end) for i in range(n) for j in range(i)), default=0.0)
    if change <= GAP_STEP or x.b - x.a < 2 * MIN_PIECE_MM:
        return [x]
    frame, c, out = w.frames[x.piece], 0.5 * (x.a + x.b), []
    for lo, hi in ((x.a, c), (c, x.b)):
        m2 = 0.5 * (lo + hi)
        got = {k: _match(frame, m.strip, lo, m2, hi, _place(frame, m.strip, m2, m.mid.u))
               for k, m in x.matches.items()}
        out += _halved(w, _Bit(x.path, x.piece, lo, hi, x.section, {k: m for k, m in got.items() if m},
                                x.height))
    return out


# ---- the group's cut ------------------------------------------------------------------------------------


def _grid(x: float) -> float:
    """``x`` on the mesher's 1 nm grid (first freed of rounding noise, so that a walk and its reverse
    agree)."""
    return round(round(x, 9), 6)


def _group_cut(raw: Cut, members: Sequence[Tuple[str, str, float, float, float, float]],
               window_mm: float) -> Cut:
    """The section's cut (module docstring) from the walk's cut ``raw``; ``members``: (net, layer, u, width,
    z0, z1), the first member first."""
    nets = {m[0] for m in members}
    lo, hi = min(m[2] - 0.5 * m[3] for m in members), max(m[2] + 0.5 * m[3] for m in members)
    c = 0.5 * (lo + hi)
    w0, w1 = max(c - window_mm, raw.window_mm[0]), min(c + window_mm, raw.window_mm[1])
    lines = []
    for net, lay, u, width, z0, z1 in sorted(members):
        lines.append(CutCopper(ROLE_NEIGHBOUR if lines else ROLE_SIGNAL, net, lay, _grid(u - 0.5 * width - c),
                               _grid(u + 0.5 * width - c), z0, z1))
    copper = lines[1:]
    for x in raw.copper:
        if x.net in nets:                                  # a member's own other copper: not modelled
            continue
        u0, u1 = max(x.u0_mm, w0), min(x.u1_mm, w1)
        if u1 - u0 < MIN_CHORD_MM:
            continue
        loose = x.role == ROLE_FLOATING
        copper.append(CutCopper(ROLE_FLOATING if loose else ROLE_REFERENCE, x.net if loose else ZERO_NET,
                                x.layer, _grid(u0 - c), _grid(u1 - c), x.z0_mm, x.z1_mm))
    copper.sort(key=lambda x: (x.role, x.net, x.layer, x.z0_mm, x.u0_mm, x.u1_mm))
    return Cut(lines[0], tuple(copper), raw.dielectrics, (_grid(w0 - c), _grid(w1 - c)), raw.masks)


def _near_mm(cut: Cut) -> float:
    """How far from its members ``cut``'s copper counts as near: NEAR_H times the largest height of a member
    over the plane it faces (:data:`NEAR_BESIDE`); infinite when one faces none."""
    lines = [cut.signal, *(c for c in cut.copper if c.role == ROLE_NEIGHBOUR)]
    heights = [facing_height_mm(m, cut.copper, beside=NEAR_BESIDE, members=[x.net for x in lines])
               for m in lines]
    return math.inf if None in heights else NEAR_H * max(heights)


def _signature(cut: Cut, near_mm: float) -> tuple:
    """What of ``cut`` lies within ``near_mm`` of its members, on a 0.1 um grid (a floating island whole)."""
    lines = [cut.signal, *(c for c in cut.copper if c.role == ROLE_NEIGHBOUR)]
    lo, hi = min(c.u0_mm for c in lines) - near_mm, max(c.u1_mm for c in lines) + near_mm
    lo, hi = max(lo, cut.window_mm[0]), min(hi, cut.window_mm[1])

    def q(x: float) -> int:
        return round(x / NEAR_QUANTUM_MM)
    out = [(c.role, c.net, c.layer, q(c.z0_mm), q(c.z1_mm), q(c.u0_mm), q(c.u1_mm)) for c in lines]
    for c in cut.copper:
        if c.role == ROLE_NEIGHBOUR or c.u1_mm <= lo or c.u0_mm >= hi:
            continue
        u0, u1 = (c.u0_mm, c.u1_mm) if c.role == ROLE_FLOATING else (max(c.u0_mm, lo), min(c.u1_mm, hi))
        out.append((c.role, c.net, c.layer, q(c.z0_mm), q(c.z1_mm), q(u0), q(u1)))
    return tuple(sorted(out))


def _between(raw: Cut, rows: Sequence[Tuple[str, str, float, float, float, float]], names: Sequence[str]
             ) -> set:
    """(net, member, member) of the copper of ``raw`` that is neither a member's (``rows``, as
    :func:`_group_cut`'s, ``names`` theirs) nor a reference's nor net-less, and lies between two members: on
    the layer of either, between their facing edges; on a layer between theirs, anywhere over the two."""
    nets, out = {x[0] for x in rows}, set()
    others = [c for c in raw.copper if c.role == ROLE_NEIGHBOUR and c.net not in nets]
    for j, (_, _, ub, wb, zb0, zb1) in enumerate(rows):
        for i, (_, _, ua, wa, za0, za1) in enumerate(rows[:j]):
            (a0, a1), (b0, b1) = sorted(((ua - 0.5 * wa, ua + 0.5 * wa), (ub - 0.5 * wb, ub + 0.5 * wb)))
            z0, z1 = min(za1, zb1), max(za0, zb0)                      # the dielectric between two layers
            for c in others:
                same = any(min(c.z1_mm, hi) > max(c.z0_mm, lo) for lo, hi in ((za0, za1), (zb0, zb1)))
                lo, hi = (a1, b0) if same else (a0, max(a1, b1))
                if (same or (c.z0_mm >= z0 and c.z1_mm <= z1)) and min(c.u1_mm, hi) - max(c.u0_mm, lo) > 0.0:
                    out.add((c.net, names[i], names[j]))
    return out


def _shielded(raw: Cut, w: _Walk, x: _Bit, m: _Match, nets: set) -> bool:
    """Whether 0 V copper of a layer between the first member and ``m`` covers both (SHIELD_MARGIN)."""
    z, st = _z(w, x.piece), m.strip
    first = (-0.5 * w.pieces[x.piece][0].width_mm, 0.5 * w.pieces[x.piece][0].width_mm, z)
    other = (m.mid.u - 0.5 * st.width, m.mid.u + 0.5 * st.width, (st.z0, st.z1))
    low, high = sorted((first, other), key=lambda p: p[2])
    for c in raw.copper:
        if c.role == ROLE_FLOATING or not c.layer or c.net in nets:
            continue
        below, above = c.z0_mm - low[2][1], high[2][0] - c.z1_mm
        if below <= 0.0 or above <= 0.0:
            continue
        if all(c.u0_mm <= p[0] - SHIELD_MARGIN * d and c.u1_mm >= p[1] + SHIELD_MARGIN * d
               for p, d in ((low, below), (high, above))):
            return True
    return False


class _Cutter:
    """The group cuts of the stretches: the window, the raw cuts, and what each stretch gets from them."""

    def __init__(self, members: Mapping[str, Sequence[PathCutter]], window_mm: Optional[float]):
        self.members, self.window_mm = members, window_mm

    def _window(self, w: _Walk, x: _Bit) -> float:
        """The half-width of a stretch's cut: 30 of its members' largest height, at least the widest default
        window of their layers (or the one given)."""
        if self.window_mm is not None:
            return self.window_mm
        ids = {w.pieces[x.piece][0].layer_id, *(m.strip.edge.layer_id for m in x.matches.values())}
        return max(*(w.cutter.layer_window_mm(i) for i in ids), self._needed(x))

    @staticmethod
    def _needed(x: _Bit) -> float:
        return round(DEFAULT_WINDOW_H_FACTOR * max(x.height.height_mm, *(
            m.strip.height for m in x.matches.values())), 3)

    def unsure(self, x: _Bit) -> str:
        """Why a member of ``x`` may couple further than its cut looks."""
        if not (x.height.found and all(m.strip.found for m in x.matches.values())):
            return NO_FACING_PLANE
        return NARROW_WINDOW if self.window_mm is not None and self.window_mm < self._needed(x) - 1e-3 else ""

    def raw(self, w: _Walk, bits: Sequence[_Bit], ends: bool) -> List[List[Cut]]:
        """The walk's cuts of each stretch: at its middle, and with ``ends`` at its start and end too when it
        varies (start, middle, end)."""
        ask, counts = [], []
        for x in bits:
            off, room = w.pieces[x.piece][2], _CUT_ROOM * self._window(w, x)
            mid = (off + 0.5 * (x.a + x.b), room, None)
            three = ends and not self.even(x)
            ask += [(off + x.a, room, off + x.b), mid, (off + x.b, room, off + x.a)] if three else [mid]
            counts.append(3 if three else 1)
        got, out = iter(w.cutter.cuts(ask)), []
        for n in counts:
            out.append([next(got) for _ in range(n)])
        return out

    @staticmethod
    def even(x: _Bit) -> bool:
        """Whether nothing varies along ``x``: a uniform section of the walk, every member at one distance."""
        return x.section.uniform and all(abs(p.u - m.mid.u) <= NEAR_QUANTUM_MM for m in x.matches.values()
                                         for p in (m.start, m.end))

    def fill(self, w: _Walk, bits: Sequence[_Bit]) -> None:
        """Each stretch's group cuts, signature and reference."""
        for x, raws in zip(bits, self.raw(w, bits, ends=True)):
            e = w.pieces[x.piece][0]
            layer = w.cutter.layer(e.layer_id)
            window = self._window(w, x)
            whiches = ("mid",) if len(raws) == 1 else ("start", "mid", "end")
            cuts, between = [], set()
            names = [next(iter(self.members)), *x.matches]
            for raw, which in zip(raws, whiches):
                rows = [(w.cutter.net, layer.name, 0.0, e.width_mm, layer.z_bottom_mm, layer.z_top_mm)]
                for name, m in x.matches.items():
                    st = m.strip
                    rows.append((self.members[name][st.path].net, st.layer, getattr(m, which).u, st.width,
                                 st.z0, st.z1))
                cuts.append(_group_cut(raw, rows, window))
                between |= _between(raw, rows, names)
            sigs = {_signature(c, _near_mm(c)) for c in cuts}
            x.sig = sigs.pop() if len(sigs) == 1 else None
            x.cuts = (cuts[len(cuts) // 2],) if x.sig is not None else tuple(cuts)
            x.no_reference = not w.cutter.references(raws[len(raws) // 2])
            x.unsure = self.unsure(x)
            order = list(self.members).index
            x.between = frozenset((net, *sorted(pair, key=order)) for net, *pair in between)


# ---- sections -------------------------------------------------------------------------------------------


@dataclass
class _Run:
    """Stretches joined into one section: the first member's path positions, each member's own (at the start
    and at the end), and the stretch whose cuts stand for it (the longest)."""
    path: int
    a: float
    b: float
    spans: Dict[str, List[float]]
    main: _Bit
    ident: tuple
    h: float
    turn: float                             # how much path a bend may take from a member here (mm)
    keys: set
    between: Dict[tuple, float]             # (net, member, member) -> over which length (mm)
    lumps: List["_Run"] = field(default_factory=list)

    @property
    def sig(self) -> Optional[tuple]:
        return self.main.sig

    @property
    def length(self) -> float:
        return self.b - self.a


def _run(w: _Walk, x: _Bit) -> _Run:
    e, _, off = w.pieces[x.piece]
    far = max(abs(m.mid.u) for m in x.matches.values())
    ident = (x.path, e.layer_id, tuple((k, m.strip.path, m.strip.edge.layer_id, m.mid.cos < 0)
                                       for k, m in x.matches.items()))
    turn = 2.0 * far + e.width_mm + max(m.strip.width for m in x.matches.values())
    return _Run(x.path, off + x.a, off + x.b, {k: list(m.span) for k, m in x.matches.items()}, x, ident,
                w.h(x.piece), turn, {c.key for c in x.cuts}, dict.fromkeys(x.between, x.b - x.a))


def _follows(walks, members, p: _Run, q: _Run, gap_mm: float) -> bool:
    """Whether ``q`` continues ``p`` with the same members, at most ``gap_mm`` of path missing on each, no
    region in between."""
    if p.ident != q.ident or not -_TOL_MM <= q.a - p.b <= gap_mm + _TOL_MM:
        return False
    if _region_in(walks[p.path].cutter, p.b, q.a):
        return False
    for (name, k, _, back) in p.ident[2]:
        x, y = p.spans[name][1], q.spans[name][0]
        if not -_TOL_MM <= (x - y if back else y - x) <= gap_mm + _TOL_MM:
            return False
        if _region_in(members[name][k], min(x, y), max(x, y)):
            return False
    return True


def _hides(p: _Run, q: _Run) -> None:
    """``q``'s copper between members added to ``p``'s."""
    for key, d in q.between.items():
        p.between[key] = p.between.get(key, 0.0) + d


def _lump(p: _Run, q: _Run) -> None:
    """``q`` a changed stretch inside ``p``."""
    p.lumps += [q, *q.lumps]
    _hides(p, q)


def _join(p: _Run, q: _Run) -> None:
    """``q`` joined to the end of ``p``."""
    _hides(p, q)
    if q.main.b - q.main.a > p.main.b - p.main.a:
        p.main = q.main
    p.b = q.b
    for name, (_, y) in q.spans.items():
        p.spans[name][1] = y
    p.keys |= q.keys
    p.lumps += q.lumps


def _joined(walks, members, bits: Sequence[_Bit]) -> List[_Run]:
    """The stretches as sections (module docstring "Sections")."""
    runs: List[_Run] = []
    for x in bits:
        r = _run(walks[x.path], x)
        if (runs and r.sig is not None and runs[-1].sig == r.sig
                and _follows(walks, members, runs[-1], r, 0.0)):
            _join(runs[-1], r)
        else:
            runs.append(r)
    claims: Dict[Tuple[str, int], List[Tuple[float, float, int]]] = {}
    for n, x in enumerate(runs):
        for name, k, _, _ in x.ident[2]:
            claims.setdefault((name, k), []).append((*sorted(x.spans[name]), n))

    def free(p: _Run, q: _Run, first: int, last: int) -> bool:
        """Whether no stretch but ``first``..``last`` holds a member's path between ``p`` and ``q``."""
        for name, k, _, _ in p.ident[2]:
            lo, hi = sorted((p.spans[name][1], q.spans[name][0]))
            if any(min(hi, b) - max(lo, a) > 2 * _SLIVER_MM and not first <= n <= last
                   for a, b, n in claims[(name, k)]):
                return False
        return True

    def least(x: _Run) -> float:
        """The coupled length of ``x``: its shortest member's."""
        return min(x.length, *(abs(b - a) for a, b in x.spans.values()))

    def missing(p: _Run, q: _Run) -> float:
        """The coupled length a section across ``p`` and ``q`` takes on between them. At a bend it is 0: the
        inner member's path goes on there."""
        return min(q.a - p.b, *(abs(q.spans[n][0] - p.spans[n][1]) for n in p.spans))

    def bend(x: _Run, r: _Run) -> bool:
        """Whether ``x`` is ``r`` with a member missing (the inside of a turn), nothing else changed."""
        return x.ident != r.ident and x.ident[:2] == r.ident[:2] and set(x.ident[2]) < set(r.ident[2])
    # Across a bend, or a short change: the same section goes on after it.
    out: List[_Run] = []
    i = 0
    while i < len(runs):
        r, j, first = runs[i], i + 1, i
        while r.sig is not None and j < len(runs) and runs[j].path == r.path and runs[j].a - r.b <= r.turn:
            between = runs[i + 1:j]
            changed = [x for x in between if x.ident == r.ident]
            if (runs[j].sig == r.sig and all(x.ident == r.ident or bend(x, r) for x in between)
                    and math.fsum(x.length for x in changed) <= LUMP_H * r.h
                    and _follows(walks, members, r, runs[j], r.turn) and free(r, runs[j], first, j)
                    and missing(r, runs[j]) <= math.fsum(map(least, changed)) + _SLIVER_MM):
                for x in changed:
                    _lump(r, x)
                _join(r, runs[j])
                i = j
            j += 1
        out.append(r)
        i += 1
    # A changed stretch of at most one dielectric height beside a longer one.
    for r in sorted(out, key=lambda x: -x.length):
        if r.length <= LUMP_H * r.h or not any(x is r for x in out):
            continue
        for step in (1, -1):
            taken = 0.0
            while True:
                k = next(n for n, x in enumerate(out) if x is r) + step
                if not 0 <= k < len(out):
                    break
                q = out[k]
                pair = (r, q) if step > 0 else (q, r)
                if taken + q.length > LUMP_H * r.h or q.lumps or not _follows(walks, members, *pair, 0.0):
                    break
                taken += q.length
                if step > 0:
                    r.b = q.b
                else:
                    r.a = q.a
                for name in r.spans:
                    r.spans[name][step > 0] = q.spans[name][step > 0]
                _lump(r, out.pop(k))
    return [r for r in out if least(r) > 2 * _SLIVER_MM]


def _sections(first: str, walks: Sequence[_Walk], members, runs: Sequence[_Run]) -> List[CoupledSection]:
    out = []
    for r in runs:
        x = r.main
        w = walks[r.path]
        spans = [MemberSpan(first, r.path, r.a, r.b, False)]
        nets, layers = [w.cutter.net], [w.cutter.layer(w.pieces[x.piece][0].layer_id).name]
        for name, k, _, back in sorted(r.ident[2], key=lambda i: list(members).index(i[0])):
            lo, hi = sorted(r.spans[name])
            spans.append(MemberSpan(name, k, lo, hi, back))
            nets.append(members[name][k].net)
            layers.append(x.matches[name].strip.layer)
        cuts, lumps = x.cuts, {}
        for q in r.lumps:                                  # one per cut: a row of the same change is one lump
            c = q.main.cuts
            one = Lump(q.length, c[len(c) // 2], *((c[0], c[2]) if len(c) == 3 else (None, None)), _far(q),
                       ((q.a, q.b),))
            key = (tuple(k.key for k in c), one.far_changes)
            before = lumps.get(key)
            lumps[key] = one if before is None else before._replace(
                length_mm=before.length_mm + one.length_mm, at=before.at + one.at)
        out.append(CoupledSection(
            len(out), tuple(spans), cuts[len(cuts) // 2], min(s.end_mm - s.start_mm for s in spans),
            cut_start=cuts[0] if len(cuts) == 3 else None, cut_end=cuts[2] if len(cuts) == 3 else None,
            nets=tuple(nets), layers=tuple(layers), far_changes=_far(r),
            lumped_mm=math.fsum(q.length_mm for q in lumps.values()),
            no_reference=x.no_reference or any(q.main.no_reference for q in r.lumps),
            unsure="; ".join(dict.fromkeys(q.main.unsure for q in (r, *r.lumps) if q.main.unsure)),
            lumps=tuple(lumps.values()),
            between=tuple(Between(net, pair, d) for (net, *names), d in sorted(r.between.items())
                          for pair in (tuple(names),))))
    return out


def _far(r: _Run) -> bool:
    """Whether copper beyond NEAR_H changes along ``r`` (its near copper does not)."""
    return len(r.keys) > 1 and r.sig is not None


def _without_first(members: Mapping[str, Sequence[PathCutter]], sections: Sequence[CoupledSection],
                   window_mm: Optional[float], cancelled: Cancel) -> Tuple[Beside, ...]:
    """Per pair of the other members, the length over which they run side by side outside ``sections``: found
    as the group's own geometry is, one of them walked; 0 V copper that shields them is not looked for."""
    names, out = list(members)[1:], []
    nets = {c.net for cs in members.values() for c in cs}
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            strips = [s for k, c in enumerate(members[b]) for s in _strips(b, k, c, nets)]
            walks = [_start_walk(k, c, strips, window_mm, nets) for k, c in enumerate(members[a])]
            bits, _ = _elementary(walks, cancelled)
            total = 0.0
            for x in bits:
                if b not in x.matches:
                    continue
                off = walks[x.path].pieces[x.piece][2]
                held = [(max(off + x.a, s.start_mm), min(off + x.b, s.end_mm)) for sec in sections
                        if any(y.member == b for y in sec.spans)
                        for s in sec.spans if (s.member, s.path) == (a, x.path)]
                total += x.b - x.a - math.fsum(hi - lo for lo, hi in held if hi > lo)
            if total > 2 * _SLIVER_MM:
                out.append(Beside((a, b), total))
    return tuple(out)


def _untangled(runs: Sequence[_Run]) -> None:
    """The members' spans trimmed where two sections' overlap by a sliver (:data:`_SLIVER_MM`)."""
    ends: Dict[tuple, List[tuple]] = {}
    for r in runs:
        for name, k, _, back in r.ident[2]:
            ends.setdefault((name, k), []).append((min(r.spans[name]), back, r.spans[name]))
    for mine in ends.values():
        mine.sort(key=lambda e: e[0])
        for (_, back0, one), (_, back1, two) in zip(mine, mine[1:]):
            hi, lo = one[0 if back0 else 1], two[1 if back1 else 0]
            if lo < hi < two[0 if back1 else 1]:
                two[1 if back1 else 0] = hi


def _decay(height_mm: float, dz_mm: float, apart_mm: float) -> float:
    """How the coupling of two thin lines over a plane falls with their distance: ln of the distance to the
    other's mirror image over that to the other, squared (their mutual inductance; Cm in one dielectric)."""
    d = apart_mm * apart_mm
    return math.log((d + (2.0 * height_mm) ** 2) / max(d + dz_mm * dz_mm, 1e-12))


def _open_lm(height_mm: float, dz_mm: float, apart_mm: float, widths: Tuple[float, float]) -> float:
    """The mutual inductance (H/m) of two strips over a plane and nothing else, their currents crowded at the
    edges: more than with any other 0 V copper near them."""
    a, b = (0.5 * w * np.cos(math.pi * (np.arange(8) + 0.5) / 8) for w in widths)
    return 1e-7 * float(np.mean([_decay(height_mm, dz_mm, float(x))
                                 for x in (apart_mm + a[:, None] - b[None, :]).ravel()]))


def _like(sections: Sequence[CoupledSection], names: Tuple[str, str], layers: Tuple[str, str],
          widths: Tuple[float, float], height_mm: float, apart_mm: float, nets: Sequence[str]
          ) -> Tuple[Like, ...]:
    """The sections whose coupling bounds that of two lines ``apart_mm`` from each other: the same two members
    on the same layers, no narrower, nothing between them, a plane under them, and no further apart."""
    out = []
    for s in sections:
        own = {x.member: k for k, x in enumerate(s.spans)}
        if s.no_reference or s.unsure or any(n not in own for n in names) or any(
                set(b.members) == set(names) for b in s.between):
            continue
        if any(s.layers[own[n]] != layer for n, layer in zip(names, layers)):
            continue
        copper = [s.cut.signal, *s.cut.copper]
        a, b = (next(c for c in copper if c.net == s.nets[own[n]] and c.role in (ROLE_SIGNAL, ROLE_NEIGHBOUR))
                for n in names)
        if any(w > 1.01 * (c.u1_mm - c.u0_mm) for w, c in zip(widths, (a, b))):
            continue
        lo, hi = min(a.u1_mm, b.u1_mm), max(a.u0_mm, b.u0_mm)
        if any(c is not a and c is not b and c.u1_mm > lo and c.u0_mm < hi
               and c.z1_mm > min(a.z0_mm, b.z0_mm) and c.z0_mm < max(a.z1_mm, b.z1_mm) for c in copper):
            continue
        apart = 0.5 * abs(a.u0_mm + a.u1_mm - b.u0_mm - b.u1_mm)
        h = facing_height_mm(a, [c for c in s.cut.copper if c.net not in nets])
        if h is None or apart_mm < apart - _AS_CLOSE_MM:
            continue
        t, dz = a.z1_mm - a.z0_mm, abs(a.z0_mm + a.z1_mm - b.z0_mm - b.z1_mm) / 2.0
        here, there = _decay(max(h, height_mm) + t, dz, max(apart, apart_mm)), _decay(h + t, dz, apart)
        # The section's own L stands for the leg's, which over a nearer plane is less: at least in proportion.
        nearer = max(1.0, (h + t) / (height_mm + t))
        out.append(Like(s.index, here / there, nearer * _open_lm(height_mm + t, dz, apart_mm, widths)))
    return tuple(out)


def _twice(first: str, lost: Sequence[tuple], walks: Sequence[_Walk], sections: Sequence[CoupledSection],
           nets: Sequence[str]) -> Tuple[List[str], List[Turn]]:
    """The first member's track that stays without a member because a closer pass holds the same stretch of it
    (at a bend the section goes on across such a bit: nothing is missing there): a :class:`Turn` per stretch
    of at most TWICE_APART distances, a warning per member that has one that cannot be counted so."""
    total: Dict[str, float] = {}
    found: Dict[str, List[list]] = {}
    for name, x, off, m in sorted(lost, key=lambda q: (q[0], q[1].path, q[2] + q[1].a)):
        a, b, k = off + x.a, off + x.b, x.path
        held = [(max(a, s.spans[0].start_mm), min(b, s.spans[0].end_mm)) for s in sections
                if s.spans[0].path == k and any(y.member == name for y in s.spans)]
        missing = b - a - math.fsum(hi - lo for lo, hi in held if hi > lo)
        if missing <= _SLIVER_MM:
            continue
        total[name] = total.get(name, 0.0) + missing
        rows = found.setdefault(name, [])
        if rows and rows[-1][0] == k and a - rows[-1][2] <= EVENT_TOL_MM:
            rows[-1][2] = b
            rows[-1][3] += missing
            rows[-1][4].append((x, m))
        else:
            rows.append([k, a, b, missing, [(x, m)]])
    out, turns = [], []
    for name, rows in found.items():
        mine, long = [], False
        for k, a, b, missing, bits in rows:
            w = walks[k]
            tracks = [w.pieces[x.piece][0] for x, _ in bits]
            # What it couples goes by the distance to the other line, not by the offset in the cut, up to 1.4
            # times as much. How long a corner's stretch can be goes by the offset (TWICE_APART).
            d = min(_bit_line(w, x).distance(_edge_line(m.strip.edge)) for x, m in bits)
            layers = {(w.cutter.layer(e.layer_id).name, m.strip.layer) for e, (_, m) in zip(tracks, bits)}
            like = () if len(layers) > 1 else _like(
                sections, (first, name), next(iter(layers)),
                (max(e.width_mm for e in tracks), max(m.strip.width for _, m in bits)),
                max(max(x.height.height_mm, m.strip.height) for x, m in bits), d, nets)
            most = TWICE_APART * min(math.hypot(
                min(abs(q.u) for q in (m.start, m.mid, m.end)),
                0.5 * (sum(_z(w, x.piece)) - m.strip.z0 - m.strip.z1)) for x, m in bits)
            long = long or missing > most
            if missing <= most and like:
                ends = [t for _, m in bits for t in m.span]
                mine.append(Turn((MemberSpan(first, k, a, b, False),
                                  MemberSpan(name, bits[0][1].strip.path, min(ends), max(ends), False)),
                                 missing, d, True, like))
        if len(mine) == len(rows):
            turns += mine
        else:
            why = "a stretch is longer than the two are apart" if long else NOT_BOUNDED
            out.append(f"{first} passes the same stretch of {name} twice: over {total[name]:.3f} mm of "
                       f"{first} the coupling to {name} is not modelled, the closer pass has it ({why})")
    return out, turns


def _bit_line(w: _Walk, x: _Bit):
    """The centre-line of the first member over the bit ``x``."""
    ts = np.linspace(x.a, x.b, 9 if isinstance(w.frames[x.piece], _Arc) else 2)
    return shapely.LineString([w.frames[x.piece].line(float(t))[0] for t in ts])


def _crossings(walks: Sequence[_Walk], first: str, sections: Sequence[CoupledSection], nets: Sequence[str]
               ) -> Tuple[List[str], List[Turn]]:
    """The members' track that comes near the first one at too steep an angle: where it crosses it, and how
    close the rest comes. A straight leg no closer than the two run side by side in a section is a
    :class:`Turn`, not in the texts."""
    out, near, turns, seen = [], {}, [], set()
    for w in walks:
        for i, (e, _, off) in enumerate(w.pieces):
            frame, line = w.frames[i], _edge_line(e)
            tallest: Dict[tuple, float] = {}                 # over the whole of the other's piece
            for st in w.near[i]:
                key = st.member, st.path, st.edge.id
                tallest[key] = max(tallest.get(key, 0.0), st.height, *(x.height_mm for *_, x in w.parts[i]))
            for st in w.near[i]:
                other = _edge_line(st.edge)
                d = shapely.distance(line, other)
                height = max([st.height, *(x.height_mm for *_, x in w.parts[i])])
                if d > w.reach(height):
                    continue
                if d > EVENT_TOL_MM:
                    straight = e.kind != ARC and st.edge.kind != ARC
                    if straight and abs(float(frame.d @ st.frame.d)) < _COS_LIMIT:
                        one = st.member, st.path, st.edge.id
                        layers, high = (w.cutter.layer(e.layer_id).name, st.layer), tallest[one]
                        like = _like(sections, (first, st.member), layers, (e.width_mm, st.width), high, d,
                                     nets)
                        if not like:
                            n, least = near.get(st.member, (0, math.inf))
                            near[st.member] = (n + 1, min(least, d))
                        elif (w.k, i, one) not in seen:             # once per piece of track, not per strip
                            seen.add((w.k, i, one))
                            turns.append(_leg(w, i, off, first, st, line, other, high, d, like))
                    continue
                at = shapely.intersection(line, other).representative_point()
                s = float(frame.params(np.array([[at.x, at.y]]))[0][0])
                p = _place(frame, st, min(max(s, 0.0), e.length_mm), 0.0)
                if p is None or abs(p.cos) < _COS_LIMIT:
                    angle = 90.0 if p is None else math.degrees(math.acos(min(abs(p.cos), 1.0)))
                    out.append(f"{st.member} crosses {first} at {off + s:.3f} mm of its path {w.k} (on "
                               f"{st.layer}, at {angle:.0f} degrees): not coupled")
    out += [f"{m}: {n} stretch(es) of its track pass {first} at more than {MAX_ANGLE_DEG:g} degrees without "
            f"crossing it, the closest {d:.3f} mm away (centre-lines): not coupled ({NOT_BOUNDED})"
            for m, (n, d) in near.items()]
    return out, turns


def _leg(w: _Walk, i: int, off: float, first: str, st: _Strip, line, other, height: float, d: float,
         like: Tuple[Tuple[int, float], ...]) -> Turn:
    """The :class:`Turn` of a straight piece of the first member and a steep one of another. Its length: the
    coupling along either whole piece, half a width longer at each end (the track's copper), each point at its
    own distance, over that at the closest one; the smaller of the two (both bound it)."""
    spans, lengths = [], []
    one, two = w.cutter.layer(w.pieces[i][0].layer_id), (st.z0, st.z1)
    tall = height + one.z_top_mm - one.z_bottom_mm
    dz = 0.5 * abs(one.z_bottom_mm + one.z_top_mm - two[0] - two[1])
    a, b = w.pieces[i][0].width_mm, st.width
    for name, k, frame, at, mine, its, width, other_width in (
            (first, w.k, w.frames[i], off, line, other, a, b),
            (st.member, st.path, st.frame, st.offset, other, line, b, a)):
        # A buffer's polygon lies inside its circle: 1 % more.
        near = shapely.intersection(mine, its.buffer(1.01 * w.reach(height)))
        near = near if near.geom_type == "LineString" and not near.is_empty else mine
        ends = [at + float(frame.params(np.array([q]))[0][0]) for q in near.coords]
        spans.append(MemberSpan(name, k, min(ends), max(ends), False))
        whole = _with_ends(mine, width)
        n = max(400, int(math.ceil(20.0 * whole.length / d)))
        points = shapely.line_interpolate_point(whole, (np.arange(n) + 0.5) / n, normalized=True)
        away = shapely.distance(points, _with_ends(its, other_width))
        there = [_decay(tall, dz, max(d, float(x))) for x in away]
        lengths.append(math.fsum(there) / _decay(tall, dz, d) * whole.length / n)
    return Turn((spans[0], spans[1]), min(lengths), d, False, like)


def _with_ends(line, width_mm: float):
    """The straight ``line`` half a width longer at each end."""
    p, q = (np.array(x) for x in (line.coords[0], line.coords[-1]))
    t = 0.5 * width_mm * (q - p) / np.linalg.norm(q - p)
    return shapely.LineString([p - t, q + t])


def _turn_texts(first: str, turns: Sequence[Turn]) -> List[str]:
    """Per member, what is counted at bends instead of modelled."""
    out = []
    for name in dict.fromkeys(t.at[1].member for t in turns):
        for twice, what in ((False, "steep leg(s) after a turn"),
                            (True, "stretch(es) no longer than the two are apart, passed twice at a bend")):
            mine = [t for t in turns if t.at[1].member == name and t.twice == twice]
            if mine:
                out.append(f"at bends of {first} and {name}: {len(mine)} {what}, "
                           f"{math.fsum(t.at[1].end_mm - t.at[1].start_mm for t in mine):.3f} mm within "
                           f"reach, the closest {min(t.distance_mm for t in mine):.3f} mm away, are in no "
                           "coupled section; the most they can couple is in the noise or in the errors")
    return out


def coupled_geometry(members: Mapping[str, Sequence[PathCutter]], *, window_mm: Optional[float] = None,
                     cancelled: Cancel = None) -> CoupledGeometry:
    """Where the members of a group run side by side (module docstring "Geometry" and "Sections").

    ``members``: name -> the cutters of its paths (one per leg), all of one board; the first member (a victim)
    is walked. ``window_mm``: the coupling window's half-width (None: 30 heights over the plane the members
    face); lines are coupled within half of it. Raises ValueError for fewer than two members,
    :class:`~coppernicus.engine.si.sections.SectionsError` when two members share a net; ``cancelled()`` True
    raises Cancelled."""
    names = tuple(members)
    if len(names) < 2:
        raise ValueError("a coupled group needs at least two members")
    owner: Dict[str, str] = {}
    for name, cutters in members.items():
        for c in cutters:
            if owner.setdefault(c.net, name) != name:
                raise SectionsError(f"net {c.net} belongs to two members of the group ({owner[c.net]} and "
                                    f"{name})")
    first = names[0]
    strips = [s for n in names[1:] for k, c in enumerate(members[n]) for s in _strips(n, k, c, owner)]
    walks = [_start_walk(k, c, strips, window_mm, owner) for k, c in enumerate(members[first])]
    bits, lost = _elementary(walks, cancelled)
    cutter = _Cutter(members, window_mm)
    shielded: Dict[str, float] = {}
    done: List[_Bit] = []
    for w in walks:
        mine = [x for x in bits if x.path == w.k and x.matches]
        across = [x for x in mine if any(m.strip.edge.layer_id != w.pieces[x.piece][0].layer_id
                                         for m in x.matches.values())]
        for x, (raw,) in zip(across, cutter.raw(w, across, ends=False)):
            nets = {w.cutter.net, *(members[n][m.strip.path].net for n, m in x.matches.items())}
            for n in [n for n, m in x.matches.items() if _shielded(raw, w, x, m, nets)]:
                del x.matches[n]
                shielded[n] = shielded.get(n, 0.0) + x.b - x.a
        fine = [y for x in mine if x.matches for y in _halved(w, x)]
        cutter.fill(w, fine)
        done += fine
    runs = _joined(walks, members, done)
    _untangled(runs)
    sections = _sections(first, walks, members, runs)
    issues, turns = _crossings(walks, first, sections, tuple(owner))
    twice, passed = _twice(first, lost, walks, sections, tuple(owner))
    turns += passed
    issues += [f"{n}: 0 V copper between its layer and {first}'s covers both over {d:.3f} mm: not coupled "
               "there" for n, d in shielded.items()]
    coupled = {s.member for x in sections for s in x.spans}
    issues += [f"{n}: no stretch of it is coupled to {first}" for n in names[1:] if n not in coupled]
    issues += [f"section {s.index} ({first}, {s.spans[0].start_mm:.3f} to {s.spans[0].end_mm:.3f} mm): no "
               "copper of a confirmed reference net in its cut" for s in sections if s.no_reference]
    hidden: Dict[tuple, float] = {}
    for x in (x for s in sections for x in s.between):
        hidden[(x.net, x.members)] = hidden.get((x.net, x.members), 0.0) + x.length_mm
    issues += [f"net {net} lies between {a} and {b} over {d:.3f} mm of {first}: it is held at 0 V, so their "
               "coupling there is understated unless it is a member" for (net, (a, b)), d in hidden.items()]
    for why in dict.fromkeys(s.unsure for s in sections if s.unsure):
        d = math.fsum(s.length_mm for s in sections if s.unsure == why)
        issues.append(f"over {d:.3f} mm of {first}: {why}; the errors there are not reliable")
    lumped = math.fsum(s.lumped_mm for s in sections)
    without = _without_first(members, sections, window_mm, cancelled)
    return CoupledGeometry(names, tuple(sections), tuple(issues),
                           (*_over_holes(members), *_turn_texts(first, turns),
                            *_assumptions(first, lumped, without, window_mm)),
                           tuple(twice),
                           tuple(tuple(c.default.track_length_mm for c in members[n]) for n in names),
                           without, tuple(turns))


def track_over(cutter: PathCutter, start_mm: float, end_mm: float) -> Tuple[object, object]:
    """The path's track over [``start_mm``, ``end_mm``], seen from above: its centre-line, and its copper cut
    square at both ends (empty for a point); both empty when no track lies there."""
    lines, copper = [], []
    for e, forward, off in cutter.track_pieces:
        lo, hi = max(start_mm - off, 0.0), min(end_mm - off, e.length_mm)
        if hi < lo - _TOL_MM or e.length_mm <= 0.0:
            continue
        lo, hi = lo / e.length_mm, max(hi, lo) / e.length_mm
        if not forward:
            lo, hi = 1.0 - hi, 1.0 - lo
        lines.append(shapely.ops.substring(_edge_line(e), min(lo, 1.0), min(hi, 1.0), normalized=True))
        copper.append(lines[-1].buffer(0.5 * e.width_mm, cap_style="flat"))
    return shapely.union_all(lines), shapely.union_all(copper)


def only_via_holes(snapshot: BoardSnapshot, cutter: PathCutter, start_mm: float, end_mm: float,
                   layer: str) -> bool:
    """Whether the planes of the path's reference nets on ``layer`` cover its track over [``start_mm``,
    ``end_mm``] but for the clearance holes of vias (:mod:`~coppernicus.engine.si.via_holes`)."""
    layer_id = next(c.id for c in snapshot.stackup.copper if c.name == layer)
    nets, (_, track) = cutter.reference_nets.get(layer, ()), track_over(cutter, start_mm, end_mm)
    if track.is_empty:
        return False
    holes = [h.polygon for h in via_holes(snapshot).at(layer_id, nets, track, REACH_MM)]
    if not holes:
        return False
    planes = [net_layer_copper(snapshot, n, layer_id, cut_drills=False) for n in nets]
    return shapely.difference(track, shapely.union_all([*planes, *holes])).buffer(-TOUCH_MM).is_empty


def _height_over(cutter: PathCutter, nets: Sequence[str], start_mm: float, end_mm: float) -> float:
    heights = line_heights(cutter, nets)
    there = [x for x in heights if x.start_mm <= end_mm + _TOL_MM and x.end_mm >= start_mm - _TOL_MM]
    return max((x.height_mm for x in there or heights), default=0.0)


class _Tracks(NamedTuple):
    """A board's tracks with a net, seen from above: each by the points that give it, and the arcs again by
    their true shape."""
    nets: np.ndarray
    lines: np.ndarray
    arc_nets: np.ndarray
    arcs: np.ndarray


_TRACKS: Dict[int, Tuple[weakref.ref, _Tracks]] = {}


def _tracks_of(snapshot: BoardSnapshot) -> _Tracks:
    """The board's :class:`_Tracks`, kept as long as the snapshot is."""
    got = _TRACKS.get(id(snapshot))
    if got is None or got[0]() is not snapshot:
        key, tracks = id(snapshot), [t for t in board_tracks(snapshot) if t.net]
        arcs = [t for t in tracks if t.mid is not None]
        got = _TRACKS[key] = (weakref.ref(snapshot, lambda _: _TRACKS.pop(key, None)), _Tracks(
            np.array([t.net for t in tracks], dtype=object),
            np.array([shapely.LineString([p for p in (t.start, t.mid, t.end) if p is not None])
                      for t in tracks], dtype=object),
            np.array([t.net for t in arcs], dtype=object),
            np.array([track_line(t) for t in arcs], dtype=object)))
    return got[1]


def nets_within_reach(snapshot: BoardSnapshot, cutter: PathCutter, start_mm: float, end_mm: float, *,
                      window_mm: Optional[float] = None) -> Tuple[str, ...]:
    """As :func:`within_reach`, but every other net of the board with a track there: at the path's own
    height."""
    here, _ = track_over(cutter, start_mm, end_mm)
    if here.is_empty:
        return ()
    window = window_mm
    if window is None:
        window = DEFAULT_WINDOW_H_FACTOR * _height_over(cutter, (cutter.net,), start_mm, end_mm)
    reach, x = REACH_SHARE * window, _tracks_of(snapshot)
    found = {*x.nets[shapely.distance(here, x.lines) <= reach],
             *x.arc_nets[shapely.distance(here, x.arcs) <= reach + CHORD_MM]}      # nearer between the points
    return tuple(sorted(found - {cutter.net}))


def within_reach(members: Mapping[str, Sequence[PathCutter]], name: str, path: int, start_mm: float,
                 end_mm: float, *, window_mm: Optional[float] = None) -> Tuple[str, ...]:
    """The other members with track no further from the stretch [``start_mm``, ``end_mm``] of ``name``'s path
    ``path`` than lines are coupled (centre-lines; :func:`coupled_geometry`'s ``window_mm`` and 15 heights,
    the larger of the two lines' there), on any layer and at any angle. The stretch may be a point, or hold
    pads and vias."""
    nets = {c.net for cs in members.values() for c in cs}
    own = members[name][path]
    here, _ = track_over(own, start_mm, end_mm)
    if here.is_empty:
        return ()
    h = _height_over(own, nets, start_mm, end_mm)

    def near(st: _Strip) -> bool:
        window = DEFAULT_WINDOW_H_FACTOR * max(h, st.height) if window_mm is None else window_mm
        return shapely.distance(here, _edge_line(st.edge)) <= REACH_SHARE * window
    return tuple(n for n, cs in members.items() if n != name
                 and any(near(st) for k, c in enumerate(cs) for st in _strips(n, k, c, nets)))


def _over_holes(members: Mapping[str, Sequence[PathCutter]]) -> List[str]:
    """Per member, its track over vias' clearance holes, which no section holds."""
    out = []
    for name, cutters in members.items():
        rims = [x for c in cutters for x in c.via_rims if x.bare]
        if rims:
            out.append(f"{name}: {math.fsum(x.end_mm - x.start_mm for x in rims):.3f} mm of its track, in "
                       f"{len(rims)} place(s), lie over the clearance hole of a via (of "
                       f"{', '.join(sorted({n for x in rims for n in x.nets}))}) in the plane it faces "
                       "elsewhere: no coupled section there, as at a pad or a via" + joined_holes(rims))
    return out


def _assumptions(first: str, lumped: float, without: Sequence[Beside], window_mm: Optional[float]
                 ) -> Tuple[str, ...]:
    near = "15 heights over the plane it faces" if window_mm is None else (
        f"{REACH_SHARE * window_mm:g} mm (half the window given)")
    return (
        *(f"{x.members[0]} and {x.members[1]} run side by side over {x.length_mm:.3f} mm where {first} is "
          "absent: their coupling there is not modelled" for x in without),
        f"coupled stretches: looked for along {first}'s line; members beside each other where {first} is "
        "absent are not coupled",
        f"a member is coupled within {near} and at up to {MAX_ANGLE_DEG:g} degrees; in the "
        "cut it has its true width about its centre-line",
        "track in a pad's, via's or branch's copper is not coupled, nor are vias and pads",
        "copper that is not a member is at 0 V in the dielectric and in the vacuum solve (L of the members "
        "only); net-less copper is charge-neutral; a member's other copper beside its own line is left out",
        "bends: inside their section; its coupled length is the shortest member's, the others keep the "
        "rest as single line",
        f"at bends, not counted: track steeper than {MAX_ANGLE_DEG:g} degrees that never comes within "
        f"{near}; curved track that is steep to {first}'s; steep track between two members other than "
        f"{first}; and in a bend with a radius under the cut's half-width, copper past the centre of its arc",
        f"copper that changes beyond {NEAR_H:g} heights over the plane from the members does not split a "
        f"section; {FAR_CHANGE_PCT:g} % is added to the errors of a section where it does",
        f"changed stretches of at most {LUMP_H:g} dielectric height(s) are lumped into the section beside "
        f"them ({lumped:.3f} mm in all); what that changes is in the section's errors",
        "a stretch that varies along it has its middle cut's matrices; the change to its end cuts is in the "
        "errors")


# ---- matrices -------------------------------------------------------------------------------------------


#: The meshes' names in the error rule by their refinement in an entry.
_MESH = {1.0: "h", 0.5: "2h", 0.25: "4h", 0.125: "8h"}


def _rule(entry: Mapping, section: CrossSection) -> MatrixErrors:
    """L, C and their errors of a coupled entry of ``section``, in its conductors' order, by the rule of
    :mod:`~coppernicus.engine.si.coupling_error`."""
    if [c.name for c in section.conductors if c.role == ROLE_SIGNAL] != entry["names"]:
        raise ValueError("the coupled entry is not of this cross-section: other conductors")
    levels, last = entry["levels"], entry["levels"][-1]
    features = cut_features(section, last["c_box"], last["c0_box"],
                            last["field_edge_mm"] / levels[-2]["field_edge_mm"])
    m = matrix_errors(*({_MESH[x["refinement"]]: np.array(x[k], dtype=float) for x in levels}
                        for k in ("c", "c0")), entry["level"], features)
    if not entry["no_reference"]:
        return m
    why = "a member has no reference but the walls of the box"
    return replace(m, error_reliable=False, reason="; ".join(x for x in (m.reason, why) if x))


def _frozen(a: np.ndarray) -> np.ndarray:
    a = np.array(a, dtype=float)
    a.setflags(write=False)
    return a


def matrices_from_entry(entry: Mapping, section: CrossSection, conductors: Mapping[str, str]
                        ) -> GroupMatrices:
    """The matrices of a coupled entry (``extract.coupled_entry``) of ``section`` in the order of
    ``conductors``: member -> its conductor's name."""
    return _picked(_rule(entry, section), entry, conductors)


def _picked(m: MatrixErrors, entry: Mapping, conductors: Mapping[str, str]) -> GroupMatrices:
    order = [entry["names"].index(conductors[x]) for x in conductors]
    pick = np.ix_(order, order)
    return GroupMatrices(tuple(conductors), *(_frozen(a[pick]) for a in (
        m.l_h_per_m, m.c_f_per_m, m.l_error_h_per_m, m.c_error_f_per_m)), m.error_reliable, entry["level"],
        m.reason, None if m.kf_error_s_per_m is None else _frozen(m.kf_error_s_per_m[pick]),
        tuple(x for x in conductors if conductors[x] in entry["no_reference"]))


def _conductors(cut: Cut, nets: Mapping[str, str]) -> Dict[str, str]:
    return {m: LINE if n == cut.signal.net else f"neighbour:{n}" for m, n in nets.items()}


def _solved(cuts: Sequence[Cut], settings: ExtractorSettings, cache, **batch) -> Dict[str, dict]:
    """The coupled entries of ``cuts`` by key. Raises RuntimeError when one cannot be solved."""
    got = coupled_entries(cuts, settings, cache=cache, **batch)
    failed = [why for _, why in got.values() if why is not None]
    if failed:
        raise RuntimeError(f"{len(failed)} coupled cut(s) could not be solved: {failed[0]}")
    return {k: entry for k, (entry, _) in got.items()}


def cut_matrices(cut: Cut, nets: Mapping[str, str], settings: Optional[ExtractorSettings] = None, *,
                 cache: Optional[ExtractionCache] = None) -> GroupMatrices:
    """The matrices of one group cut; ``nets``: member -> its net in the cut (``CoupledSection.net_of``)."""
    settings = ExtractorSettings() if settings is None else settings
    return matrices_from_entry(_solved([cut], settings, cache)[cut.key],
                               cut_cross_section(cut, settings).section, _conductors(cut, nets))


def section_matrices(sections: Sequence[CoupledSection], settings: Optional[ExtractorSettings] = None, *,
                     cache: Optional[ExtractionCache] = None, workers: int = 1, progress: JobProgress = None,
                     cancelled: Cancel = None) -> List[GroupMatrices]:
    """:func:`group_matrices` of every section, their distinct cuts solved together (``workers``, ``progress``
    and ``cancelled`` as in :func:`~coppernicus.engine.si.extract.coupled_entries`)."""
    settings = ExtractorSettings() if settings is None else settings
    cuts = [c for s in sections for x in (s, *s.lumps) for c in _cuts_of(x)]
    entries = _solved(cuts, settings, cache, workers=workers, progress=progress, cancelled=cancelled)
    rules: Dict[str, MatrixErrors] = {}

    def of(cut: Cut, nets: Mapping[str, str]) -> GroupMatrices:
        if cut.key not in rules:
            check_cancelled(cancelled, "coupled matrices")
            rules[cut.key] = _rule(entries[cut.key], cut_cross_section(cut, settings).section)
        return _picked(rules[cut.key], entries[cut.key], _conductors(cut, nets))
    return [_with_lumps(s, of) for s in sections]


def _cuts_of(x) -> List[Cut]:
    """The cuts of a section or of a lump."""
    return [c for c in (x.cut_start, x.cut, x.cut_end) if c is not None]


def _stretch(x, nets: Mapping[str, str], of) -> GroupMatrices:
    """The matrices of a section's or lump's middle cut; in the errors, the change to its end cuts and the
    part of far copper. Kf's own error is the largest of the cuts': where Cm and Lm cancel in the middle
    they need not at an end."""
    m = of(x.cut, nets)
    l_err, c_err = np.array(m.l_error_h_per_m), np.array(m.c_error_f_per_m)
    ends = [of(c, nets) for c in (x.cut_start, x.cut_end) if c is not None]
    if ends:
        l_err += np.max([np.abs(e.l_h_per_m - m.l_h_per_m) for e in ends], axis=0)
        c_err += np.max([np.abs(e.c_f_per_m - m.c_f_per_m) for e in ends], axis=0)
    if x.far_changes:
        for err, a in ((l_err, m.l_h_per_m), (c_err, m.c_f_per_m)):
            err += FAR_CHANGE_PCT / 100.0 * np.sqrt(np.outer(np.diag(a), np.diag(a)))
    kf, kf_err = kf_matrix(m.l_h_per_m, m.c_f_per_m), np.max([e.kf_error_s_per_m for e in (m, *ends)], axis=0)
    if ends:
        kf_err += np.max([np.abs(kf_matrix(e.l_h_per_m, e.c_f_per_m) - kf) for e in ends], axis=0)
    if x.far_changes:
        slow = np.sqrt(np.diag(m.l_h_per_m) * np.diag(m.c_f_per_m))
        kf_err += FAR_KF_PCT / 100.0 * np.sqrt(np.outer(slow, slow))
    reasons = dict.fromkeys(e.reason for e in (m, *ends) if e.reason)
    return replace(m, l_error_h_per_m=l_err, c_error_f_per_m=c_err, kf_error_s_per_m=kf_err,
                   reason="; ".join(reasons),
                   error_reliable=all(e.error_reliable for e in (m, *ends)),
                   no_reference=tuple(n for n in m.members if any(n in e.no_reference for e in (m, *ends))))


def _with_lumps(s: CoupledSection, of) -> GroupMatrices:
    """The matrices of a section. Its lumps' part of the errors: over a stretch short against the edge, what
    counts is the mean of L and of C along it, so a lump of length d moves them by at most d / length times
    its own change (and what its errors have more than the section's); all lumps of one sign."""
    m = _stretch(s, s.net_of, of)
    l_err, c_err = np.array(m.l_error_h_per_m), np.array(m.c_error_f_per_m)
    kf, kf_err = kf_matrix(m.l_h_per_m, m.c_f_per_m), np.array(m.kf_error_s_per_m)
    reasons, reliable = dict.fromkeys([m.reason] if m.reason else []), m.error_reliable
    bare = m.no_reference
    for x in s.lumps:
        q, share = _stretch(x, s.net_of, of), min(x.length_mm / s.length_mm, 1.0)
        l_err += share * (np.abs(q.l_h_per_m - m.l_h_per_m)
                          + np.maximum(q.l_error_h_per_m - m.l_error_h_per_m, 0.0))
        c_err += share * (np.abs(q.c_f_per_m - m.c_f_per_m)
                          + np.maximum(q.c_error_f_per_m - m.c_error_f_per_m, 0.0))
        kf_err += share * (np.abs(kf_matrix(q.l_h_per_m, q.c_f_per_m) - kf)
                           + np.maximum(q.kf_error_s_per_m - m.kf_error_s_per_m, 0.0))
        reasons.update(dict.fromkeys([q.reason] if q.reason else []))
        reliable = reliable and q.error_reliable
        bare = tuple(n for n in m.members if n in (*bare, *q.no_reference))
    if s.no_reference:
        reasons["no copper of a confirmed reference in a cut"] = None
    if s.unsure:
        reasons[s.unsure] = None
    return replace(m, l_error_h_per_m=_frozen(l_err), c_error_f_per_m=_frozen(c_err),
                   kf_error_s_per_m=_frozen(kf_err), reason="; ".join(reasons),
                   error_reliable=reliable and not s.no_reference and not s.unsure, no_reference=bare)


def group_matrices(section: CoupledSection, settings: ExtractorSettings, *,
                   cache: Optional[ExtractionCache] = None) -> GroupMatrices:
    """L and C of the members of ``section``, in its spans' order, at ``settings``' level (module docstring
    "Matrices"), through ``cache`` (None: the default one). Raises RuntimeError when a cut cannot be
    solved."""
    return section_matrices([section], settings, cache=cache)[0]


def coupling(m: GroupMatrices, victim: str, other: str) -> Coupling:
    """The weak-coupling coefficients of ``other`` (the aggressor a) onto ``victim`` (v), each line matched::

        Kf = (Cm Z_v - Lm / Z_a) / 2 = (Cm / (C_v v_v) - Lm / (L_a v_a)) / 2
        Kb = (Cm Z_v + Lm / Z_a) / (2 (1/v_v + 1/v_a))

    The aggressor's wave V_a carries the current V_a / Z_a. Per unit length it puts on the victim the series
    voltage -Lm / Z_a dV_a/dt and the shunt current Cm dV_a/dt, which on Z_v is Cm Z_v dV_a/dt. Half their sum
    goes forward, with the aggressor: V_far = Kf length dV_a/dt. Half their difference goes back, and meets
    later parts of the edge at the rate 1/v_v + 1/v_a: V_near(t) = Kb (V_a(t) - V_a(t - T)), T = length
    (1/v_v + 1/v_a). Equal lines give the forms of ``tests/si_refs/crosstalk.py``. In one dielectric Kf is 0
    for two members. With more, a line between the two adds a part of second order in the coupling, which is
    there on a line short against the edge and fades on a longer one: Kf is then too large. Kb's error is the
    terms' errors carried through, all of one sign; Kf's is its own (``GroupMatrices.kf_error_s_per_m``), as
    the errors of Cm and Lm mostly cancel. Neither is a bound where ``m.error_reliable`` is False, nor holds
    what the weak-coupling form leaves out."""
    for name in (victim, other):
        if name not in m.members:
            raise ValueError(f"{name!r} is not a member of this section ({', '.join(m.members)})")
    if victim == other:
        raise ValueError("a line does not couple to itself: name two members")
    i, j = m.members.index(victim), m.members.index(other)
    ell, c, dl, dc = m.l_h_per_m, m.c_f_per_m, m.l_error_h_per_m, m.c_error_f_per_m
    # Of the victim and of the aggressor: impedance, 1 / speed (s/m), and the relative error of either.
    (z_v, slow_v, rel_v), (z_a, slow_a, rel_a) = (
        (math.sqrt(ell[n, n] / c[n, n]), math.sqrt(ell[n, n] * c[n, n]),
         0.5 * (dl[n, n] / ell[n, n] + dc[n, n] / c[n, n])) for n in (i, j))
    by_c, by_l, trip = -c[i, j] * z_v, ell[i, j] / z_a, slow_v + slow_a
    error = dc[i, j] * z_v + abs(by_c) * rel_v + dl[i, j] / z_a + abs(by_l) * rel_a
    kb = 0.5 * (by_c + by_l) / trip
    kb_error = 0.5 * error / trip + abs(kb) * (slow_v * rel_v + slow_a * rel_a) / trip
    kf_error = 0.5 * error if m.kf_error_s_per_m is None else m.kf_error_s_per_m[i, j]
    return Coupling(float(kb), float(0.5 * (by_c - by_l)), float(kb_error), float(kf_error), 1.0 / slow_v,
                    1.0 / slow_a)


def turn_kb(turn: Turn, matrices: Sequence[GroupMatrices], victim: str, other: str) -> Tuple[float, float]:
    """The most ``other`` couples to ``victim`` over ``turn``, as Kb (its error added, at most 0.5), and
    1 / speed (s/m) of the slower line; ``matrices``: one per section of the geometry. Both the near-end and
    the far-end noise of a steep leg count as this Kb's: Kf is the difference of two parts that need not
    cancel there.

    Per section the larger of two: its Kb, scaled; and the Kb without the other 0 V copper of its cut (fill
    beside the lines, a second plane), which lowers Kb by 10 to 40 % when it is as near as the lines are
    narrow. Without it Lm is ``open_lm_h_per_m`` at most and the lines' own L is more than the section's, so
    Lm / L is bounded; Cm / C counts as much as Lm / L, or as much more as it is in the section."""
    kb, slow = 0.0, 0.0
    for x in turn.like:
        m = matrices[x.section]
        c, i, j = coupling(m, victim, other), m.members.index(victim), m.members.index(other)
        ell, cap = m.l_h_per_m, m.c_f_per_m
        slow_v, slow_a = 1.0 / c.speed_m_per_s, 1.0 / c.other_speed_m_per_s
        z_v, z_a = (math.sqrt(ell[n, n] / cap[n, n]) for n in (i, j))
        by_c = max(1.0, abs(cap[i, j]) * z_v * z_a / ell[i, j]) if ell[i, j] > 0.0 else 1.0
        own = 1.0 - m.l_error_h_per_m[j, j] / ell[j, j]
        bare = 0.5 * (1.0 + by_c) * x.open_lm_h_per_m / (z_a * own * (slow_v + slow_a)) if own > 0.0 else 0.5
        kb, slow = max(kb, x.factor * (c.kb + c.kb_error), bare), max(slow, slow_v, slow_a)
    return min(0.5, kb), slow


def pair_impedances(m: GroupMatrices) -> PairZ:
    """The odd and even mode impedances of a section with two members, sqrt(L/C) of each mode of the averaged
    pair, with the terms' errors carried through. ``symmetric`` False: the two members' own terms differ by
    more than their errors and :data:`SYMMETRY_TOL`; the modes are then not exactly odd and even."""
    if len(m.members) != 2:
        raise ValueError(f"a pair has two members, this section has {len(m.members)}")
    z, dz = [], []
    terms = ((m.l_h_per_m, m.l_error_h_per_m), (m.c_f_per_m, m.c_error_f_per_m))
    for sign in (-1.0, 1.0):                                # odd: L - Lm and C + Cm; even: the opposite
        (ell, dl), (c, dc) = ((0.5 * (a[0, 0] + a[1, 1]) + sign * a[0, 1],
                               0.5 * (e[0, 0] + e[1, 1]) + e[0, 1])
                              for a, e in terms)
        z.append(math.sqrt(ell / c))
        dz.append(z[-1] * 0.5 * (dl / ell + dc / c))
    symmetric = all(abs(a[0, 0] - a[1, 1]) <= max(e[0, 0] + e[1, 1], SYMMETRY_TOL * a[0, 0])
                    for a, e in terms)
    return PairZ(z[0], z[1], 2.0 * z[0], 0.5 * z[1], 2.0 * dz[0], 0.5 * dz[1], symmetric)
