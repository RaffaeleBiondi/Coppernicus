"""A channel path cut into uniform sections at geometry events, one cross-section cut per section.

What it is
    The track of one channel path (Task 1.2's :class:`~coppernicus.engine.si.topology.Path`) is
    walked piece by piece and cut into *sections*, each with one *cut*: the copper and dielectrics
    across the line, the input of the cross-section extractor (Task 0.3a, :mod:`xsection`). The
    stretches of track over a pad's, a via's or a branch's copper are *regions* instead: they
    belong to those discontinuities (Tasks 1.6a/b), not to a line. Sections and regions tile the
    path's track length. There is no fixed segment length (spec A1, A10 item 3: KiPI's fixed
    0.5 mm splitting is replaced by events).

The cut (quasi-TEM, spec A2)
    At a point of the track's centre-line, the cut is the line through it perpendicular to the
    centre-line (on an arc: the radial line), restricted to the coupling window, |u| <= window_mm,
    u the distance across from the centre-line, positive to the left of the walk (on an arc whose
    radius is below the window, the inner side stops at the arc's centre: a ``tight_arc`` issue).
    On it lie, per copper layer, the intervals of every other net's copper (tracks with round
    ends, arcs, pads, vias, zones' filled copper), each a rectangle over that layer's copper
    thickness; a via's or plated pad's hole is a solid barrel of the drill's width from its top
    to its bottom copper layer. The user confirms the reference nets (spec A9; per layer as Task
    1.3 proposes them, or one list for every layer; never classified here). A net is one
    conductor: the copper of a net confirmed on any layer is "reference" copper (0 V) wherever
    it lies in the cut; only the copper on a layer that lists the net (a barrel: a layer it
    spans) is the section's reference (:attr:`Section.references`, the ``no_reference``
    verdict). Copper of any other net is a "neighbour" (a conductor of the matrix, spec A2);
    net-less copper is "floating" (Task 1.5 adds charge-neutral conductors; until then
    :meth:`Cut.cross_section` refuses it). Copper chords narrower than ``MIN_CHORD_MM`` across
    the cut are dropped (counted in the assumptions): at a tangent event rounding leaves a
    ~1e-8 mm chord the mesher cannot mesh. The line
    itself is the "signal": its width across, its layer's copper thickness (a rectangle; the
    trapezoid etch is Task 1.5's). Copper of the line's own net is never in a cut (other
    branches, stubs, the path's own other pieces): where it lies in a section's window it is
    listed (``self_coupling``), its coupling not modelled; the pieces meeting at the section's
    end nodes are listed only where they reach back past half the widest piece there (a stub or
    hairpin folded back along the line; a square-on or forward-going piece never does), the pads
    and vias of its nodes never (their discontinuity). Dielectric bands come from Task 1.1's
    SI stackup, placed at the board's copper z: each dielectric between its two copper layers;
    an inner copper layer's own thickness is split at its mid-plane, the half above filled with
    the dielectric above, the half below with the one below; an outer layer's is air. The solder
    mask is not a band (Task 1.5's conformal mask): its thickness and epsilon_r are carried in
    the cut (and its key). Copper reaching the window's edge is cut there (:meth:`Cut.clipped`):
    reference copper as 0.3a clips it at its box (0.3b continues it when the box grows), neighbour
    copper is listed (``window_edge``) and not solver input until the window grows (Task 1.5).

Regions (a pad's, a via's, a branch's copper)
    The *slice* of the track at a point is the cut's part within the track's own width,
    |u| <= w/2, on every copper layer. A stretch of a piece belongs to a region while its slice
    meets copper of its own net other than the path's own pieces: on the piece's layer, any of
    that net's pads, vias, zones and track pieces not on the path (a branch's or stub's copper);
    on every layer, the copper of the pads and vias of the piece's end nodes (joined to them by
    barrels and via-in-pad contacts). The line starts where the track's copper leaves that
    copper, measured on the slice: exact, from the copper's outline (polygon edges, via and track
    circles) crossing u = ±w/2, its vertices and circles' extremes between them, tested at the
    midpoints. (Task 1.2 counts a track over a pad up to its contact stretch, where the
    centre-line is within w/2 of the copper; the slice ends earlier by up to w/2 where the track
    leaves the copper square-on: on the slice, no pad copper lies in a section's cut.) Touching
    stretches that meet along the path, also across a node, are one region; it holds the path's
    pad, via and branch nodes it contains (a pad, via or branch with no such stretch is a region
    of length 0). A region holding no node (same-net copper touching the line where the topology
    made no junction, e.g. corner copper) is kind "copper" and a ``copper_contact`` issue. Track
    pieces off the path lying wholly on the path's own track copper on their layer (a collinear
    overlap left by re-routing, which Task 1.2 joins as a loop) are redundant copper, the line
    itself: neither a branch nor a region (a ``redundant_copper`` issue). Copper that Task 1.2
    joined by overlap is joined copper, never a cut: a track ending on the line's side is a branch.

Events and sections
    A section never spans a pad, via or branch (its region), and each graph piece (track or arc)
    is cut at the events along it. Events are the points where the cut's structure changes: per
    net and layer, an interval appears, vanishes, splits or merges, or starts or stops reaching
    the window's edge (neighbouring copper's start or end within the window); where copper's
    outline crosses the centre-line or either of the track's copper edges, u = 0, ±w/2 (the
    reference-plane edge: a zone outline crossing the line); and where the cut stops being
    constant or starts (copper parallel to the line meeting copper that is not, e.g. a
    neighbour's round end) or jumps (an outline across the line: a step). Width and layer
    changes happen at joints and vias, where pieces end anyway. Between events a section's cut
    is constant ("uniform") or varies continuously (copper not parallel to the line: a
    clearance hole, a round end, a diverging neighbour): such a section is marked not uniform
    and carries three cuts, at its midpoint along the centre-line and at both ends, the
    one-sided limits from inside it (the outlines' crossings at the end, inside/outside decided
    just inside); no bound is set here: Task 1.5 turns the end-to-middle difference into an
    error estimate and subdivides. Sections are never merged for being short (6 µm ones occur at
    clearance holes); their count and total length under 0.01 mm are in the assumptions (Task
    2.1 lumps sections shorter than v·h). Consecutive uniform sections with
    the same cut, joined at a plain joint (a node of two pieces, e.g. a bend or a track-to-arc
    joint), are one section: the brief's events do not include bends (bends count their
    centre-line length, no excess capacitance; spec A2). Arc lengths are exact: radius x angle.
    Method: the board's copper is first clipped to the path's corridor (each piece's centre-line
    buffered by its window plus a margin), so the cost follows the copper near the line. The
    candidate points are computed in closed form (polygon vertices that are extremes of s or u
    along their ring or end an edge of constant s or u, other shapes' vertices; intersections
    of outlines with the lines u = c, or the circles about the arc's centre, for c the window's
    edges, ±w/2 and 0; the circles' tangent and extreme points; same-net outlines' mutual
    intersections); between two candidates the cut's structure is constant and its interval
    ends monotone, so each stretch is classified from two evaluations inside it, and stretches
    are joined where nothing changes. The cuts a walk needs are evaluated in batches (every
    stretch's two, then the cuts either side of the joints between varying stretches, then the
    varying sections' middle and end cuts), each shape's chords on all of a batch's cut lines in
    one NumPy pass: the same arithmetic on the same operands as one cut at a time, so the same
    values (tested against the cut-by-cut walk, exactly).

Keys
    Identical cuts share one key: the SHA-256 of a canonical form, the cut in its own frame (u
    across from the centre-line, z from the board stackup; no position, length or item id): the
    signal's rectangle and layer name (Task 1.5's per-layer etch base reads it), every copper
    rectangle with its role, net and layer, the window, the
    dielectric bands with epsilon_r and loss tangent, the masks; lengths quantized to the 1 nm
    noding grid (``xsection.GRID_MM``, the grid the extractor snaps to), material values to 12
    significant digits; the smaller of the form and its mirror image (u -> -u), so that a path
    and its reverse share keys. Two cuts closer than the grid may fall either side of a grid
    step: a cache miss, never a wrong hit. Task 1.5 hashes it with the solver settings and the
    engine version, and solves every cut in the orientation its key stands for
    (:meth:`Cut.oriented`): the mesh is not mirror-invariant, so a solve of the cut as given
    would make a key's result depend on which image was solved first.

The window: ``window_mm``, default 30 x the height of the dielectric between the signal's
layer and its nearest copper layer, rounded to 1 µm (Task 0.3b: an open line needs ~30·h of box
clearance for the 0.5 % target); growing it (spec A9) is Task 1.5's.
"""

from __future__ import annotations

import bisect
import copy
import hashlib
import math
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Mapping,
    NamedTuple,
    Optional,
    Sequence,
    Set,
    Tuple,
    Union,
)

import numpy as np
import shapely
from kipi.core.geometry.copper import poly_to_shapely
from kipi.core.model.board import BoardSnapshot, Pad, Track, Via
from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon

from coppernicus.engine.board import Board, EngineError
from coppernicus.engine.si.stackup import DEFAULT_WINDOW_H_FACTOR, SiStackup, default_window_mm
from coppernicus.engine.si.topology import (
    ARC,
    BARREL_KINDS,
    CONTACT,
    PAD,
    POINT,
    TRACK_KINDS,
    VIA,
    Edge,
    NetGraph,
    Path,
    board_tracks,
)
from coppernicus.engine.si.via_holes import JOINED_HOLES, ViaHole, via_holes
from coppernicus.engine.si.xsection import (
    GRID_MM,
    ROLE_REFERENCE,
    ROLE_SIGNAL,
    TOUCH_MM,
    Conductor,
    CrossSection,
    DielectricBand,
    DomainBox,
    PolygonShape,
)
from coppernicus.engine.solve import Cancelled

#: Events closer than this (mm) are one; positions and lengths are exact to well within it.
EVENT_TOL_MM = 1e-9
#: An interval end that jumps by more than this (mm) across an event is a step (KiPI's grid).
STEP_TOL_MM = GRID_MM
#: The corridor the board's copper is clipped to: each piece's centre-line buffered by its window
#: x (1 + CORRIDOR_MARGIN) + CORRIDOR_MARGIN_MM (clear of the 16-per-quarter buffer and arc chords).
CORRIDOR_MARGIN = 0.1
CORRIDOR_MARGIN_MM = 0.1
#: Sections shorter than this (mm) are counted in the assumptions (not merged: Task 2.1 lumps).
SHORT_SECTION_MM = 0.01
#: Copper chords of a cut shorter than this (mm) are dropped from it and counted in the
#: assumptions: where a circle (a via's disc or barrel, a track's round end) is tangent to the cut
#: line, rounding leaves a chord of ~1e-8 mm instead of none, which the cross-section mesher
#: cannot mesh; real copper this narrow across a line is below any etch.
MIN_CHORD_MM = 1e-3
#: The canonical form's version: changes when the form does.
KEY_VERSION = "si-cut-2"

# Roles of the copper in a cut
ROLE_NEIGHBOUR = "neighbour"
ROLE_FLOATING = "floating"
# Region kinds (a pad's, via's, branch's copper; "copper": same-net copper at no junction)
REGION_PAD, REGION_VIA, REGION_BRANCH, REGION_COPPER = "pad", "via", "branch", "copper"
# Boundary kinds: a region's kinds, and these
JOINT, CUT, OPEN_END = "joint", "cut", "open_end"
# Issue kinds
NO_REFERENCE = "no_reference"
SELF_COUPLING = "self_coupling"
COPPER_CONTACT = "copper_contact"
TOUCHING = "touching"
TIGHT_ARC = "tight_arc"
FLOATING = "floating"
WINDOW_EDGE = "window_edge"
REDUNDANT_COPPER = "redundant_copper"
ISSUE_KINDS = (NO_REFERENCE, SELF_COUPLING, COPPER_CONTACT, TOUCHING, TIGHT_ARC, FLOATING, WINDOW_EDGE,
               REDUNDANT_COPPER)

_EPS = 1e-12
_TWO_PI = 2.0 * math.pi
_TREE_MIN_SEGS = 64             # outlines longer than this are searched with an STRtree
_VERTEX_TOL = 1e-9              # an edge with |ds| or |du| below this x its length is along s or u
#: The walk evaluates its cuts in batches (:func:`_evaluate_many`); False: one at a time
#: (:func:`_evaluate`), the reference the batched walk is tested against (identical results).
_BATCHED = True
#: The most stretches between two candidate events the walk holds the cuts of at once, and the most lines
#: :meth:`PathCutter.cuts` evaluates in one call (dense copper: tens of kB per cut): memory only, the cuts
#: do not depend on them.
_WALK_BLOCK = 1000
_CUTS_BLOCK = 2000
XY = Tuple[float, float]


class SectionsError(EngineError):
    """Input the sections cannot be built from (path, nets, window, stackup)."""


#: A caller's ``cancelled()``: asked before each piece of a walk and each of its cut batches (and
#: each batch of :meth:`PathCutter.cuts`); True stops there with :class:`Cancelled` (a RuntimeError:
#: whoever handles errors per section or per channel lets it through).
Cancel = Optional[Callable[[], bool]]


def check_cancelled(cancelled: Cancel, what: str = "SI sections") -> None:
    """Raise :class:`~coppernicus.engine.solve.Cancelled` when ``cancelled()`` says True."""
    if cancelled is not None and cancelled():
        raise Cancelled(f"{what} cancelled")


# ====================================================================== output

def _q(x: float) -> int:
    return int(round(x / GRID_MM))


def _f(x: float) -> float:
    return float(f"{x:.12g}")


@dataclass(frozen=True, slots=True)
class CutCopper:
    """One copper rectangle of a cut: u across the line (mm, from its centre-line, positive to
    the left of the walk), z up (mm, the board stackup's). ``layer``: the copper layer's name, ""
    for a barrel (a via's or plated pad's hole, through the dielectrics)."""
    role: str               # "signal" | "reference" | "neighbour" | "floating"
    net: str
    layer: str
    u0_mm: float
    u1_mm: float
    z0_mm: float
    z1_mm: float

    def mirrored(self) -> "CutCopper":
        return CutCopper(self.role, self.net, self.layer, -self.u1_mm, -self.u0_mm, self.z0_mm, self.z1_mm)

    def rectangle(self) -> PolygonShape:
        return PolygonShape.rectangle(self.u0_mm, self.u1_mm, self.z0_mm, self.z1_mm)


@dataclass(frozen=True)
class CutMask:
    """A solder mask of the board, for Task 1.5's conformal mask: KiCad's layer name ("F.Mask"),
    its thickness (None when the file gives none) and epsilon_r."""
    layer: str
    thickness_mm: Optional[float]
    epsilon_r: float


@dataclass(frozen=True)
class Cut:
    """The cross-section of a section (see the module docstring): the line (``signal``), the other
    copper in the window, the dielectric bands, the window (u_lo, u_hi) and the solder masks
    for Task 1.5. ``key``: the hash of
    :meth:`canonical`."""
    signal: CutCopper
    copper: Tuple[CutCopper, ...]
    dielectrics: Tuple[DielectricBand, ...]
    window_mm: Tuple[float, float]
    masks: Tuple[CutMask, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "copper", tuple(self.copper))
        object.__setattr__(self, "dielectrics", tuple(self.dielectrics))
        object.__setattr__(self, "window_mm", (float(self.window_mm[0]), float(self.window_mm[1])))
        object.__setattr__(self, "masks", tuple(self.masks))

    @cached_property
    def key(self) -> str:
        """The hash of :meth:`canonical`, taken when first asked: most cuts of a wider window's walk are only
        looked at."""
        return hashlib.sha256(repr(self.canonical()).encode()).hexdigest()

    @property
    def no_reference(self) -> bool:
        """No reference (0 V) copper in the cut at all: the solver has nothing to refer the line to.
        The section's verdict, by the per-layer confirmation, is :attr:`Section.no_reference`."""
        return not any(c.role == ROLE_REFERENCE for c in self.copper)

    def all_copper(self) -> Tuple[CutCopper, ...]:
        return (self.signal,) + self.copper

    def clipped(self) -> Tuple[CutCopper, ...]:
        """The copper cut by the window's edge (an interval end on it, within the 1 nm grid): its
        true extent lies beyond the window."""
        lo, hi = self.window_mm
        return tuple(c for c in self.copper if c.u0_mm <= lo + GRID_MM or c.u1_mm >= hi - GRID_MM)

    def canonical(self) -> tuple:
        """The canonical form (module docstring "Keys"): the smaller of the cut's and its mirror's."""
        return min(self._canonical(1.0), self._canonical(-1.0))

    @property
    def key_is_mirror(self) -> bool:
        """Whether the key stands for the cut's mirror image (u -> -u): the mirror's form is the smaller."""
        return self._canonical(-1.0) < self._canonical(1.0)

    def mirror(self) -> "Cut":
        """The cut's mirror image (u -> -u): the same key."""
        lo, hi = self.window_mm
        return Cut(self.signal.mirrored(), tuple(c.mirrored() for c in self.copper), self.dielectrics,
                   (-hi, -lo), self.masks)

    def oriented(self) -> "Cut":
        """The cut in the orientation its key stands for (module docstring "Keys"): its mirror image
        when the key is the mirror's form, else the cut itself. Both images of a key give the same
        oriented cut, so a solve of it is a function of the key alone."""
        return self.mirror() if self.key_is_mirror else self

    def _canonical(self, sign: float) -> tuple:
        def iv(a: float, b: float) -> Tuple[int, int]:
            x, y = sorted((sign * a, sign * b))
            return (_q(x), _q(y))
        s = self.signal
        signal = (s.layer, iv(s.u0_mm, s.u1_mm), _q(s.z0_mm), _q(s.z1_mm))
        copper = tuple(sorted((c.role, c.net, c.layer, _q(c.z0_mm), _q(c.z1_mm)) + iv(c.u0_mm, c.u1_mm)
                              for c in self.copper))
        bands = tuple(sorted((_q(b.z0_mm), _q(b.z1_mm), _f(b.epsilon_r), _f(b.loss_tangent))
                             for b in self.dielectrics))
        masks = tuple(sorted((m.layer, None if m.thickness_mm is None else _q(m.thickness_mm),
                              _f(m.epsilon_r)) for m in self.masks))
        return (KEY_VERSION, signal, copper, iv(*self.window_mm), bands, masks)

    def cross_section(self, box: Optional[DomainBox] = None) -> CrossSection:
        """The cut as Task 0.3a's input: the line first ("signal"), each neighbour net a signal
        conductor of the matrix ("neighbour:NET"), each reference net a reference
        ("reference:NET"), the bands; ``box`` by default the window across and, up and down, the
        copper and bands plus half the window's width. Rectangles only, no mask: the production
        builder is :func:`coppernicus.engine.si.extract.cut_cross_section` (Task 1.5: etch, mask,
        floating copper, copper held at the window). Raises ValueError on floating copper (this
        helper has no charge-neutral conductor) and on neighbour copper cut by the window's edge
        (:meth:`clipped`; 0.3a's signal conductors lie strictly inside the box, and a neighbour
        truncated at the window would be silent physics)."""
        floating = [c for c in self.copper if c.role == ROLE_FLOATING]
        if floating:
            where = floating[0].layer or "a barrel"
            raise ValueError(f"the cut holds floating (net-less) copper on {where}: this helper has no "
                             "charge-neutral conductor (extract.cut_cross_section has, Task 1.5)")
        cut_off = sorted({c.net for c in self.clipped() if c.role == ROLE_NEIGHBOUR})
        if cut_off:
            raise ValueError(f"neighbour copper of {', '.join(cut_off)} reaches the coupling window's edge "
                             "(it is cut there): the cross-section solver needs every signal conductor "
                             "strictly inside its box; grow the window until the copper is inside or its "
                             "coupling is negligible (spec A9, Task 1.5), or confirm the net as a reference")
        conductors = [Conductor("signal", ROLE_SIGNAL, (self.signal.rectangle(),), self.signal.net)]
        for role, prefix, sr in ((ROLE_NEIGHBOUR, "neighbour", ROLE_SIGNAL),
                                 (ROLE_REFERENCE, "reference", ROLE_REFERENCE)):
            nets = sorted({c.net for c in self.copper if c.role == role})
            for net in nets:
                shapes = tuple(c.rectangle() for c in self.copper if c.role == role and c.net == net)
                conductors.append(Conductor(f"{prefix}:{net}", sr, shapes, net))
        if box is None:
            lo, hi = self.window_mm
            zs = [z for c in self.all_copper() for z in (c.z0_mm, c.z1_mm)]
            zs += [z for b in self.dielectrics for z in (b.z0_mm, b.z1_mm)]
            m = (hi - lo) / 2
            box = DomainBox(lo, hi, min(zs) - m, max(zs) + m)
        return CrossSection(tuple(conductors), self.dielectrics, box)


@dataclass(frozen=True)
class Piece:
    """The part of one graph piece (track or arc edge) in a section: ``start_mm``/``end_mm``
    along the piece in the walk's direction, from the piece's start."""
    edge: int
    kind: str               # "track" | "arc"
    item: str
    start_mm: float
    end_mm: float


@dataclass(frozen=True)
class Boundary:
    """Why a section starts or ends: a region's kind ("pad", "via", "branch", "copper"), "joint"
    (pieces meet; the cut changes there: width, track/arc, direction), "cut" (the cut changes
    inside a piece; ``nets``: whose copper), "open_end" (the path ends at a track end)."""
    kind: str
    path_mm: float
    node: Optional[int] = None
    nets: Tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class Section:
    """A stretch of line between two events. Positions along the path's track length (mm, from
    its start). ``uniform``: the cut is the same all along (``cut_start``, ``cut`` and
    ``cut_end`` are one object); else the geometry varies along it and the section carries its
    cut at both ends (the limits from inside the section) and at the middle (``cut``): Task 1.5
    turns their difference into an error estimate and subdivides (no bound here)."""
    index: int
    start_mm: float
    end_mm: float
    layer: str
    layer_id: int
    width_mm: float
    pieces: Tuple[Piece, ...]
    start: Boundary
    end: Boundary
    uniform: bool
    cut: Cut
    cut_start: Cut
    cut_end: Cut
    #: (net, layer) of the middle cut's copper that counts as the section's reference: a net
    #: confirmed on that copper's layer (layer "" for a barrel: on a layer it spans). Copper of a
    #: net confirmed on other layers only is reference (0 V) in the cut but not listed here.
    references: Tuple[Tuple[str, str], ...] = ()

    @property
    def length_mm(self) -> float:
        return math.fsum(p.end_mm - p.start_mm for p in self.pieces)

    @property
    def key(self) -> str:
        """The key of the middle cut (the only cut of a uniform section)."""
        return self.cut.key

    @property
    def keys(self) -> Tuple[str, str, str]:
        """The keys of the cuts at the start, the middle and the end."""
        return (self.cut_start.key, self.cut.key, self.cut_end.key)

    @property
    def no_reference(self) -> bool:
        """The verdict (spec A9): no copper of a net confirmed on its layer in the middle cut."""
        return not self.references


@dataclass(frozen=True)
class Region:
    """A stretch of track the line does not cover: the track over its net's other copper (see
    the module docstring), which belongs to the pad, via or branch discontinuity (Task 1.6a/b
    take its length from here). ``kinds``: of the path nodes it holds, in path order ("pad",
    "via", "branch"; ("copper",) for none); ``nodes`` and, per node, ``node_items``: a tuple of
    the pad's or via's id, or for a branch point its off-path track pieces' items; ``items``: all the copper
    that touches the track's slice in it. Positions along the path's track length (mm)."""
    kinds: Tuple[str, ...]
    nodes: Tuple[int, ...]
    node_items: Tuple[Tuple[str, ...], ...]
    items: Tuple[str, ...]
    start_mm: float
    end_mm: float

    @property
    def length_mm(self) -> float:
        return self.end_mm - self.start_mm


@dataclass(frozen=True)
class SectionIssue:
    kind: str               # one of ISSUE_KINDS
    message: str
    section: Optional[int] = None
    items: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ChannelSections:
    """The sections and regions of one path, in path order, with the cuts to solve (``cuts``: one
    per key, first seen first), the issues, the assumptions (data, spec global constraint 4) and
    the stackup's warnings; ``window_mm`` per copper layer used."""
    net: str
    path: Path
    reference_nets: Dict[str, Tuple[str, ...]]     # per copper layer name, every layer listed
    sections: Tuple[Section, ...]
    regions: Tuple[Region, ...]
    issues: Tuple[SectionIssue, ...]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]
    window_mm: Dict[str, float]

    @property
    def cuts(self) -> Dict[str, Cut]:
        """Every distinct cut (start, middle and end of each section), by key, first seen first."""
        out: Dict[str, Cut] = {}
        for s in self.sections:
            for cut in (s.cut_start, s.cut, s.cut_end):
                out.setdefault(cut.key, cut)
        return out

    def short_sections(self, limit_mm: float = SHORT_SECTION_MM) -> Tuple[Section, ...]:
        """The sections shorter than ``limit_mm``: kept exact here (lumping them is the IR
        builder's, Task 2.1)."""
        return tuple(s for s in self.sections if s.length_mm < limit_mm)

    @property
    def track_length_mm(self) -> float:
        return self.path.track_length_mm

    @property
    def line_length_mm(self) -> float:
        return math.fsum(s.length_mm for s in self.sections)

    @property
    def region_length_mm(self) -> float:
        return math.fsum(r.length_mm for r in self.regions)


# ====================================================================== geometry kernel
# Copper as exact primitives: boundary elements are segments (x0, y0, x1, y1) and circular arcs
# (cx, cy, r, a0, sweep), sweep 2π for a full circle; each shape also tests points for inside.

def _on_arc(px, py, cx, cy, a0, sw) -> np.ndarray:
    if abs(sw) >= _TWO_PI - _EPS:
        return np.ones(np.shape(px), dtype=bool)
    ang = np.arctan2(np.asarray(py) - cy, np.asarray(px) - cx)
    d = np.mod(math.copysign(1.0, sw) * (ang - a0), _TWO_PI)
    tol = 1e-12
    return (d <= abs(sw) + tol) | (d >= _TWO_PI - tol)


class _Shape:
    """Copper of one item on one slab (a copper layer, or a barrel's z range)."""

    def __init__(self, net: str, layer: str, z0: float, z1: float, item: str, segs, circs, bbox):
        self.net, self.layer, self.z0, self.z1, self.item = net, layer, z0, z1, item
        self.gkey = (net, layer, z0, z1)
        self.segs = np.asarray(segs, dtype=float).reshape(-1, 4)
        self.circs: List[Tuple[float, float, float, float, float]] = list(circs)
        self.bbox = bbox
        self._tree: Optional[STRtree] = None
        self._E: Optional[np.ndarray] = None

    def contains(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        raise NotImplementedError

    def _segs_near(self, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        """The segments whose boxes meet the segment a-b (an STRtree for long outlines)."""
        if len(self.segs) <= _TREE_MIN_SEGS:
            return self.segs
        if self._tree is None:
            self._tree = STRtree(shapely.linestrings(self.segs.reshape(-1, 2, 2)))
        return self.segs[self._tree.query(shapely.linestrings([a, b]))]

    # crossings of the line p0 + u d (|d| = 1), u in [lo, hi], with the boundary, as u
    def line_hits(self, p0: np.ndarray, d: np.ndarray, lo: float, hi: float) -> np.ndarray:
        out = []
        segs = self._segs_near(p0 + lo * d, p0 + hi * d) if len(self.segs) else self.segs
        if len(segs):
            P, E = segs[:, :2], segs[:, 2:] - segs[:, :2]
            den = E[:, 0] * d[1] - E[:, 1] * d[0]
            w = p0 - P
            ok = np.abs(den) > 1e-300
            with np.errstate(divide="ignore", invalid="ignore"):
                t = (w[:, 0] * d[1] - w[:, 1] * d[0]) / den
                u = (w[:, 0] * E[:, 1] - w[:, 1] * E[:, 0]) / den
            ok &= (t >= -1e-12) & (t <= 1 + 1e-12)
            out.append(u[ok])
        for cx, cy, r, a0, sw in self.circs:
            us = _line_circle_u(p0, d, cx, cy, r)
            if us.size:
                pts = p0[None, :] + us[:, None] * d[None, :]
                out.append(us[_on_arc(pts[:, 0], pts[:, 1], cx, cy, a0, sw)])
        return np.concatenate(out) if out else np.zeros(0)

    def chords(self, p0: np.ndarray, d: np.ndarray, lo: float, hi: float,
               probe: Optional[Tuple[np.ndarray, np.ndarray]] = None) -> List[Tuple[float, float]]:
        """The intervals [u0, u1] within [lo, hi] where the line p0 + u d is in this copper.
        ``probe`` (q0, qd): decide inside/outside on the line q0 + u qd instead (a cut a little
        way into a section): the one-sided limit at an event, where an outline may lie along the
        cut line itself."""
        us = self.line_hits(p0, d, lo, hi)
        us = np.unique(np.concatenate([[lo, hi], us[(us > lo) & (us < hi)]]))
        if len(us) < 2:
            return []
        keep = np.concatenate([[True], np.diff(us) > _EPS])
        us = us[keep]
        mids = 0.5 * (us[:-1] + us[1:])
        q0, qd = probe if probe is not None else (p0, d)
        inside = self.contains(q0[0] + mids * qd[0], q0[1] + mids * qd[1])
        return _runs(us, inside)

    # ---- the same, for many lines at once (_evaluate_many): the same operations on the same
    # operands per line (only the array shapes differ), so the same values, bit for bit

    def _line_hits_many(self, P0: np.ndarray, D: np.ndarray, lo: float, hi: float
                        ) -> Tuple[np.ndarray, np.ndarray]:
        """:meth:`line_hits` on the lines P0[k] + u D[k]: (k, u) of every crossing."""
        K = len(P0)
        ks: List[np.ndarray] = [np.zeros(0, dtype=np.intp)]
        us: List[np.ndarray] = [np.zeros(0)]
        n = len(self.segs)
        if n:
            if n <= _TREE_MIN_SEGS:
                ki, si = np.repeat(np.arange(K), n), np.tile(np.arange(n), K)
            else:       # the segments whose boxes meet each cut line, as _segs_near finds them
                if self._tree is None:
                    self._tree = STRtree(shapely.linestrings(self.segs.reshape(-1, 2, 2)))
                ki, si = self._tree.query(shapely.linestrings(np.stack([P0 + lo * D, P0 + hi * D], axis=1)))
            if self._E is None:     # each segment's end minus its start, as line_hits takes it
                self._E = self.segs[:, 2:] - self.segs[:, :2]
            ex, ey = self._E[si, 0], self._E[si, 1]
            dx, dy = D[ki, 0], D[ki, 1]
            den = ex * dy - ey * dx
            wx, wy = P0[ki, 0] - self.segs[si, 0], P0[ki, 1] - self.segs[si, 1]
            with np.errstate(divide="ignore", invalid="ignore"):
                t = (wx * dy - wy * dx) / den
            hit = np.nonzero((np.abs(den) > 1e-300) & (t >= -1e-12) & (t <= 1 + 1e-12))[0]
            ks.append(ki[hit])
            us.append((wx[hit] * ey[hit] - wy[hit] * ex[hit]) / den[hit])
        for cx, cy, r, a0, sw in self.circs:
            kc, uc = _line_circle_u_many(P0, D, cx, cy, r)
            if len(kc) and abs(sw) < _TWO_PI - _EPS:        # an arc: the crossings on it
                on = _on_arc(P0[kc, 0] + uc * D[kc, 0], P0[kc, 1] + uc * D[kc, 1], cx, cy, a0, sw)
                kc, uc = kc[on], uc[on]
            ks.append(kc)
            us.append(uc)
        return np.concatenate(ks), np.concatenate(us)

    def chords_many(self, P0: np.ndarray, D: np.ndarray, Q0: np.ndarray, QD: np.ndarray,
                    probe: np.ndarray, lo: float, hi: float) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """:meth:`chords` on the lines P0[k] + u D[k], inside/outside decided on Q0[k] + u QD[k]
        (the line itself where ``probe[k]`` is False: Q0[k], QD[k] are then P0[k], D[k]): (k, u0,
        u1) of every interval, by k, then u. Per line, as :meth:`chords`: the crossings strictly
        inside (lo, hi) with lo and hi, sorted, exact repeats dropped, then every value within
        _EPS of the one before it; the gaps' midpoints tested; the runs inside joined."""
        K = len(P0)
        ks, us = self._line_hits_many(P0, D, lo, hi)
        inner = (us > lo) & (us < hi)
        kk = np.concatenate([np.arange(K), np.arange(K), ks[inner]])
        uu = np.concatenate([np.full(K, float(lo)), np.full(K, float(hi)), us[inner]])
        order = np.lexsort((uu, kk))
        kk, uu = kk[order], uu[order]
        same = np.zeros(len(kk), dtype=bool)                 # the same line as the value before
        same[1:] = kk[1:] == kk[:-1]
        dup = np.zeros(len(kk), dtype=bool)
        dup[1:] = same[1:] & (uu[1:] == uu[:-1])
        kk, uu, same = kk[~dup], uu[~dup], same[~dup]        # np.unique, per line
        step = np.zeros(len(uu))
        step[1:] = uu[1:] - uu[:-1]
        keep = ~same | (step > _EPS)                         # np.diff(us) > _EPS, per line
        kk, uu = kk[keep], uu[keep]
        pair = np.nonzero(kk[:-1] == kk[1:])[0]              # each gap: uu[pair], uu[pair + 1]
        mids = 0.5 * (uu[pair] + uu[pair + 1])
        mk = kk[pair]
        inside = np.asarray(self.contains(Q0[mk, 0] + mids * QD[mk, 0], Q0[mk, 1] + mids * QD[mk, 1]),
                            dtype=bool)
        cont = mk[1:] == mk[:-1]
        prev_in = np.zeros(len(inside), dtype=bool)
        prev_in[1:] = inside[:-1] & cont
        next_in = np.zeros(len(inside), dtype=bool)
        next_in[:-1] = inside[1:] & cont
        first, last = np.nonzero(inside & ~prev_in)[0], np.nonzero(inside & ~next_in)[0]
        return mk[first], uu[pair[first]], uu[pair[last] + 1]


def _line_circle_u_many(P0: np.ndarray, D: np.ndarray, cx, cy, r) -> Tuple[np.ndarray, np.ndarray]:
    """:func:`_line_circle_u` on the lines P0[k] + u D[k]: (k, u) of both crossings of every line
    that meets the circle (the smaller u first, line by line, after all the lines' smaller ones)."""
    fx, fy = P0[:, 0] - cx, P0[:, 1] - cy
    b = fx * D[:, 0] + fy * D[:, 1]
    c = fx * fx + fy * fy - r * r
    disc = b * b - c
    m = np.nonzero(~(disc < 0))[0]
    sq = np.sqrt(disc[m])
    nb = -b[m]
    return np.concatenate([m, m]), np.concatenate([nb - sq, nb + sq])


def _runs(us: np.ndarray, inside: np.ndarray) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []
    start = None
    for i, flag in enumerate(inside):
        if flag and start is None:
            start = us[i]
        elif not flag and start is not None:
            out.append((float(start), float(us[i])))
            start = None
    if start is not None:
        out.append((float(start), float(us[-1])))
    return out


def _line_circle_u(p0, d, cx, cy, r) -> np.ndarray:
    fx, fy = p0[0] - cx, p0[1] - cy
    b = fx * d[0] + fy * d[1]
    c = fx * fx + fy * fy - r * r
    disc = b * b - c
    if disc < 0:
        return np.zeros(0)
    sq = math.sqrt(disc)
    return np.array([-b - sq, -b + sq])


class _PolyShape(_Shape):
    def __init__(self, net, layer, z0, z1, item, geom: Polygon):
        rings = [np.asarray(geom.exterior.coords)] + [np.asarray(r.coords) for r in geom.interiors]
        segs = np.concatenate([np.hstack([r[:-1], r[1:]]) for r in rings])
        super().__init__(net, layer, z0, z1, item, segs, [], geom.bounds)
        self.rings = [r[:-1] for r in rings]        # open rings
        self.geom = geom
        shapely.prepare(geom)
        self._ring_boxes: Optional[np.ndarray] = None

    def contains(self, x, y):
        return shapely.contains_xy(self.geom, x, y)

    def near(self, box) -> "_PolyShape":
        """This shape with only the rings whose box meets ``box``, for the events in it (a plane has a ring
        per clearance hole); its ``geom`` stays whole."""
        if len(self.rings) < 2:
            return self
        if self._ring_boxes is None:
            self._ring_boxes = np.array([(*r.min(axis=0), *r.max(axis=0)) for r in self.rings])
        b, m = self._ring_boxes, EVENT_TOL_MM
        keep = np.nonzero((b[:, 0] <= box[2] + m) & (box[0] <= b[:, 2] + m)
                          & (b[:, 1] <= box[3] + m) & (box[1] <= b[:, 3] + m))[0]
        out = copy.copy(self)
        out.rings = [self.rings[i] for i in keep]
        out.segs = np.concatenate([np.zeros((0, 4))] + [np.hstack([r, np.roll(r, -1, axis=0)])
                                                       for r in out.rings])
        out._tree = out._E = None
        return out


class _DiscShape(_Shape):
    def __init__(self, net, layer, z0, z1, item, c: XY, r: float):
        super().__init__(net, layer, z0, z1, item, np.zeros((0, 4)), [(c[0], c[1], r, 0.0, _TWO_PI)],
                         (c[0] - r, c[1] - r, c[0] + r, c[1] + r))
        self.c, self.r = c, r

    def contains(self, x, y):
        return np.hypot(np.asarray(x) - self.c[0], np.asarray(y) - self.c[1]) <= self.r

    def chords(self, p0, d, lo, hi, probe=None):
        us = _line_circle_u(p0, d, self.c[0], self.c[1], self.r)
        if us.size == 0:
            return []
        a, b = max(float(us[0]), lo), min(float(us[1]), hi)
        if not b - a > _EPS:
            return []
        if probe is not None:       # the one-sided limit: inside/outside decided on the probe line
            (q0, qd), m = probe, 0.5 * (a + b)
            if not self.contains(q0[0] + m * qd[0], q0[1] + m * qd[1]):
                return []
        return [(a, b)]

    def chords_many(self, P0, D, Q0, QD, probe, lo, hi):
        fx, fy = P0[:, 0] - self.c[0], P0[:, 1] - self.c[1]
        b = fx * D[:, 0] + fy * D[:, 1]
        c = fx * fx + fy * fy - self.r * self.r
        disc = b * b - c
        k = np.nonzero(~(disc < 0))[0]
        sq = np.sqrt(disc[k])
        nb = -b[k]
        u0, u1 = np.maximum(nb - sq, lo), np.minimum(nb + sq, hi)
        ok = (u1 - u0) > _EPS
        k, u0, u1 = k[ok], u0[ok], u1[ok]
        at = np.nonzero(probe[k])[0]                # the one-sided limits: decided on the probe line
        if len(at):
            m, kq = 0.5 * (u0[at] + u1[at]), k[at]
            out = ~np.asarray(self.contains(Q0[kq, 0] + m * QD[kq, 0], Q0[kq, 1] + m * QD[kq, 1]), dtype=bool)
            keep = np.ones(len(k), dtype=bool)
            keep[at[out]] = False
            k, u0, u1 = k[keep], u0[keep], u1[keep]
        return k, u0, u1


class _TrackShape(_Shape):
    """A straight track's copper: the points within r of the segment a-b (round ends)."""

    def __init__(self, net, layer, z0, z1, item, a: XY, b: XY, r: float):
        ax, ay = a
        bx, by = b
        L = math.hypot(bx - ax, by - ay)
        nx, ny = (-(by - ay) / L, (bx - ax) / L) if L > 0 else (0.0, 1.0)
        segs = [(ax + r * nx, ay + r * ny, bx + r * nx, by + r * ny),
                (ax - r * nx, ay - r * ny, bx - r * nx, by - r * ny)] if L > 0 else []
        circs = [(ax, ay, r, 0.0, _TWO_PI), (bx, by, r, 0.0, _TWO_PI)]
        super().__init__(net, layer, z0, z1, item, segs, circs,
                         (min(ax, bx) - r, min(ay, by) - r, max(ax, bx) + r, max(ay, by) + r))
        self.a, self.b, self.r, self.L = (ax, ay), (bx, by), r, L

    def contains(self, x, y):
        x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
        ax, ay = self.a
        ex, ey = self.b[0] - ax, self.b[1] - ay
        L2 = ex * ex + ey * ey
        t = np.clip(((x - ax) * ex + (y - ay) * ey) / L2, 0.0, 1.0) if L2 > 0 else np.zeros_like(x)
        return np.hypot(x - ax - t * ex, y - ay - t * ey) <= self.r


class _ArcShape(_Shape):
    """An arc track's copper: the points within r of the arc (centre c, radius R, from angle a0
    sweeping sw)."""

    def __init__(self, net, layer, z0, z1, item, c: XY, R: float, a0: float, sw: float, r: float):
        cx, cy = c
        p0 = (cx + R * math.cos(a0), cy + R * math.sin(a0))
        p1 = (cx + R * math.cos(a0 + sw), cy + R * math.sin(a0 + sw))
        circs = [(cx, cy, R + r, a0, sw), (p0[0], p0[1], r, 0.0, _TWO_PI), (p1[0], p1[1], r, 0.0, _TWO_PI)]
        if R - r > _EPS:
            circs.append((cx, cy, R - r, a0, sw))
        ri = max(R - r, 0.0)
        segs = []
        for a in (a0, a0 + sw):
            ca, sa = math.cos(a), math.sin(a)
            segs.append((cx + ri * ca, cy + ri * sa, cx + (R + r) * ca, cy + (R + r) * sa))
        e = R + r
        super().__init__(net, layer, z0, z1, item, segs, circs, (cx - e, cy - e, cx + e, cy + e))
        self.c, self.R, self.a0, self.sw, self.r, self.ends = c, R, a0, sw, r, (p0, p1)

    def contains(self, x, y):
        x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
        cx, cy = self.c
        on = _on_arc(x, y, cx, cy, self.a0, self.sw)
        rad = np.abs(np.hypot(x - cx, y - cy) - self.R) <= self.r
        (p0x, p0y), (p1x, p1y) = self.ends
        ends = (np.hypot(x - p0x, y - p0y) <= self.r) | (np.hypot(x - p1x, y - p1y) <= self.r)
        return (on & rad) | ends


# ---------------------------------------------------------------------- intersections (points)

def _seg_line_pts(segs: np.ndarray, p0, d) -> np.ndarray:
    """Points where segments cross the infinite line p0 + t d."""
    if not len(segs):
        return np.zeros((0, 2))
    P, E = segs[:, :2], segs[:, 2:] - segs[:, :2]
    den = E[:, 0] * d[1] - E[:, 1] * d[0]
    w = p0 - P
    ok = np.abs(den) > 1e-300
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (w[:, 0] * d[1] - w[:, 1] * d[0]) / den
    ok &= (t >= -1e-12) & (t <= 1 + 1e-12)
    return P[ok] + t[ok, None] * E[ok]


def _seg_circle_pts(segs: np.ndarray, cx, cy, r) -> np.ndarray:
    if not len(segs) or r <= 0:
        return np.zeros((0, 2))
    P, E = segs[:, :2], segs[:, 2:] - segs[:, :2]
    fx, fy = P[:, 0] - cx, P[:, 1] - cy
    a = E[:, 0] ** 2 + E[:, 1] ** 2
    b = fx * E[:, 0] + fy * E[:, 1]
    c = fx * fx + fy * fy - r * r
    disc = b * b - a * c
    ok = (disc >= 0) & (a > 0)
    sq = np.sqrt(np.where(ok, disc, 0.0))
    out = []
    for sgn in (-1.0, 1.0):
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (-b + sgn * sq) / a
        m = ok & (t >= -1e-12) & (t <= 1 + 1e-12)
        out.append(P[m] + t[m, None] * E[m])
    return np.concatenate(out)


def _circle_circle_pts(c1x, c1y, r1, c2x, c2y, r2) -> np.ndarray:
    dx, dy = c2x - c1x, c2y - c1y
    dd = math.hypot(dx, dy)
    if dd < _EPS or dd > r1 + r2 + 1e-12 or dd < abs(r1 - r2) - 1e-12:
        return np.zeros((0, 2))
    a = (r1 * r1 - r2 * r2 + dd * dd) / (2 * dd)
    h = math.sqrt(max(r1 * r1 - a * a, 0.0))
    mx, my = c1x + a * dx / dd, c1y + a * dy / dd
    return np.array([[mx - h * dy / dd, my + h * dx / dd], [mx + h * dy / dd, my - h * dx / dd]])


def _filter_arc(pts: np.ndarray, circ) -> np.ndarray:
    if not len(pts):
        return pts
    cx, cy, _, a0, sw = circ
    return pts[_on_arc(pts[:, 0], pts[:, 1], cx, cy, a0, sw)]


def _shape_line_pts(sh: _Shape, p0, d) -> np.ndarray:
    out = [_seg_line_pts(sh.segs, p0, d)]
    for circ in sh.circs:
        us = _line_circle_u(p0, d, circ[0], circ[1], circ[2])
        if us.size:
            out.append(_filter_arc(p0[None, :] + us[:, None] * d[None, :], circ))
    return np.concatenate(out)


def _shape_circle_pts(sh: _Shape, cx, cy, r) -> np.ndarray:
    out = [_seg_circle_pts(sh.segs, cx, cy, r)]
    for circ in sh.circs:
        out.append(_filter_arc(_circle_circle_pts(circ[0], circ[1], circ[2], cx, cy, r), circ))
    return np.concatenate(out)


def _vertices(sh: _Shape) -> np.ndarray:
    out = [sh.segs[:, :2], sh.segs[:, 2:]]
    for cx, cy, r, a0, sw in sh.circs:
        if abs(sw) < _TWO_PI - _EPS:
            out.append(np.array([[cx + r * math.cos(a0), cy + r * math.sin(a0)],
                                 [cx + r * math.cos(a0 + sw), cy + r * math.sin(a0 + sw)]]))
    return np.concatenate(out)


def _event_vertices(frame, sh: _Shape) -> np.ndarray:
    """The vertices that can be events. A polygon's vertex where its outline goes on monotone in
    both s (along the line) and u (across), with neither edge parallel to the line nor along the
    cut, only bends an interval end that keeps moving: not an event (the stretch either side
    varies, with the same structure, and joins). Kept: extremes of s or u along the ring (an
    interval appears, vanishes, splits, merges, turns), and the ends of edges of constant s or u
    (a jump; a constant interval end). Other shapes: every vertex."""
    if not isinstance(sh, _PolyShape):
        return _vertices(sh)
    out = []
    for ring in sh.rings:
        if len(ring) < 3:
            out.append(ring)
            continue
        s, u = frame.params(ring)
        ds_in, du_in = s - np.roll(s, 1), u - np.roll(u, 1)
        ds_out, du_out = np.roll(s, -1) - s, np.roll(u, -1) - u
        tol_in = _VERTEX_TOL * np.hypot(ds_in, du_in)
        tol_out = _VERTEX_TOL * np.hypot(ds_out, du_out)
        flat = ((np.abs(ds_in) <= tol_in) | (np.abs(du_in) <= tol_in)
                | (np.abs(ds_out) <= tol_out) | (np.abs(du_out) <= tol_out))
        keep = flat | (ds_in * ds_out <= 0) | (du_in * du_out <= 0)
        out.append(ring[keep])
    return np.concatenate(out) if out else np.zeros((0, 2))


def _pair_pts(a: _Shape, b: _Shape, bbox) -> np.ndarray:
    """Where the outlines of two shapes cross (within ``bbox`` for two polygons)."""
    out = []
    if isinstance(a, _PolyShape) and isinstance(b, _PolyShape):
        # two polygons: GEOS's segment intersection, on the outlines clipped to the window's box
        # (two zones' outlines are long: a segment x segment product would be quadratic)
        ea = shapely.clip_by_rect(a.geom.boundary, *bbox)
        eb = shapely.clip_by_rect(b.geom.boundary, *bbox)
        return shapely.get_coordinates(shapely.intersection(ea, eb))
    if len(a.segs) and len(b.segs):
        P, E = a.segs[:, None, :2], a.segs[:, None, 2:] - a.segs[:, None, :2]
        Q, F = b.segs[None, :, :2], b.segs[None, :, 2:] - b.segs[None, :, :2]
        den = E[..., 0] * F[..., 1] - E[..., 1] * F[..., 0]
        w = Q - P
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (w[..., 0] * F[..., 1] - w[..., 1] * F[..., 0]) / den
            s = (w[..., 0] * E[..., 1] - w[..., 1] * E[..., 0]) / den
        ok = (np.abs(den) > 1e-300) & (t >= -1e-12) & (t <= 1 + 1e-12) & (s >= -1e-12) & (s <= 1 + 1e-12)
        ii, jj = np.nonzero(ok)
        out.append(a.segs[ii, :2] + t[ii, jj, None] * (a.segs[ii, 2:] - a.segs[ii, :2]))
    for x, y in ((a, b), (b, a)):
        for circ in y.circs:
            out.append(_filter_arc(_seg_circle_pts(x.segs, circ[0], circ[1], circ[2]), circ))
    for ca in a.circs:
        for cb in b.circs:
            pts = _filter_arc(_circle_circle_pts(ca[0], ca[1], ca[2], cb[0], cb[1], cb[2]), ca)
            out.append(_filter_arc(pts, cb))
    return np.concatenate(out) if out else np.zeros((0, 2))


def _bbox_overlap(a, b, m: float = 0.0) -> bool:
    return a[0] <= b[2] + m and b[0] <= a[2] + m and a[1] <= b[3] + m and b[1] <= a[3] + m


# ---------------------------------------------------------------------- frames along a piece

class _Straight:
    """A straight piece walked from A: s along, u across (left of the walk)."""

    def __init__(self, a: XY, b: XY, L: float, lo: float, hi: float):
        self.A = np.array(a, dtype=float)
        d = np.array(b, dtype=float) - self.A
        n = float(np.hypot(*d))
        self.d = d / n
        self.n = np.array([-self.d[1], self.d[0]])
        self.L, self.lo, self.hi = L, lo, hi

    def line(self, s: float):
        return self.A + s * self.d, self.n

    def params(self, pts: np.ndarray):
        w = pts - self.A
        return w @ self.d, w @ self.n

    def crit_pts(self, sh: _Shape, cs: Sequence[float]) -> np.ndarray:
        return np.concatenate([_shape_line_pts(sh, self.A + c * self.n, self.d) for c in cs])

    def special_pts(self, sh: _Shape) -> np.ndarray:
        """Circles' tangent (extreme s) and extreme-u points."""
        out = []
        for circ in sh.circs:
            cx, cy, r = circ[:3]
            c = np.array([cx, cy])
            pts = np.array([c + r * self.d, c - r * self.d, c + r * self.n, c - r * self.n])
            out.append(_filter_arc(pts, circ))
        return np.concatenate(out) if out else np.zeros((0, 2))

    def bbox(self) -> Tuple[float, float, float, float]:
        pts = np.array([self.A + s * self.d + u * self.n for s in (0.0, self.L) for u in (self.lo, self.hi)])
        return (*pts.min(axis=0), *pts.max(axis=0))

    def window_polygon(self, s0: float, s1: float) -> Polygon:
        return Polygon([tuple(self.A + s * self.d + u * self.n)
                        for s, u in ((s0, self.lo), (s1, self.lo), (s1, self.hi), (s0, self.hi))])


class _Arc:
    """An arc piece walked from angle a0 (sigma +1: increasing angle): s = R x angle walked,
    u = sigma (R - rho)."""

    def __init__(self, c: XY, R: float, a0: float, sigma: float, L: float, lo: float, hi: float):
        self.C = np.array(c, dtype=float)
        self.R, self.a0, self.sigma, self.L, self.lo, self.hi = R, a0, sigma, L, lo, hi

    def line(self, s: float):
        phi = self.a0 + self.sigma * s / self.R
        e = np.array([math.cos(phi), math.sin(phi)])
        return self.C + self.R * e, -self.sigma * e

    def params(self, pts: np.ndarray):
        w = pts - self.C
        phi = np.arctan2(w[:, 1], w[:, 0])
        s = self.R * np.mod(self.sigma * (phi - self.a0), _TWO_PI)
        return s, self.sigma * (self.R - np.hypot(w[:, 0], w[:, 1]))

    def crit_pts(self, sh: _Shape, cs: Sequence[float]) -> np.ndarray:
        out = [np.zeros((0, 2))]
        for c in cs:
            rho = self.R - self.sigma * c
            if rho > _EPS:
                out.append(_shape_circle_pts(sh, self.C[0], self.C[1], rho))
        return np.concatenate(out)

    def special_pts(self, sh: _Shape) -> np.ndarray:
        """Radial lines tangent to circles (Thales), circles' points nearest and farthest from
        the centre, and segments' feet of the perpendicular from it."""
        out = [np.zeros((0, 2))]
        C = self.C
        for circ in sh.circs:
            cx, cy, r = circ[:3]
            v = np.array([cx, cy]) - C
            dd = float(np.hypot(*v))
            if dd < _EPS:
                continue
            e = v / dd
            pts = [np.array([[cx, cy]]) + np.array([[r], [-r]]) * e]
            m = 0.5 * (C + np.array([cx, cy]))
            pts.append(_circle_circle_pts(cx, cy, r, m[0], m[1], dd / 2))
            out.append(_filter_arc(np.concatenate(pts), circ))
        if len(sh.segs):
            P, E = sh.segs[:, :2], sh.segs[:, 2:] - sh.segs[:, :2]
            a = E[:, 0] ** 2 + E[:, 1] ** 2
            with np.errstate(divide="ignore", invalid="ignore"):
                t = ((C - P) * E).sum(axis=1) / a
            ok = (a > 0) & (t > 0) & (t < 1)
            out.append(P[ok] + t[ok, None] * E[ok])
        return np.concatenate(out)

    def bbox(self) -> Tuple[float, float, float, float]:
        e = self.R + max(abs(self.lo), abs(self.hi))
        return (self.C[0] - e, self.C[1] - e, self.C[0] + e, self.C[1] + e)

    def window_polygon(self, s0: float, s1: float) -> Polygon:
        n = max(2, int(math.ceil(abs(s1 - s0) / self.R / (math.pi / 64))) + 1)
        ss = np.linspace(s0, s1, n)
        outer = [self.line(s)[0] + self.hi * self.line(s)[1] for s in ss]
        inner = [self.line(s)[0] + self.lo * self.line(s)[1] for s in ss[::-1]]
        return Polygon([tuple(p) for p in outer + inner]).buffer(0)


_Frame = Union[_Straight, _Arc]


# ---------------------------------------------------------------------- cuts along a frame

_Ivs = Dict[tuple, Tuple[Tuple[float, float], ...]]
_Shared = Dict[tuple, Dict[Tuple[float, float], CutCopper]]        # by (role, copper key), then interval


def _evaluate(frame: _Frame, s: float, shapes: Sequence[_Shape], lo: float, hi: float,
              tree: Optional[STRtree] = None, toward: Optional[float] = None) -> _Ivs:
    """Per group (net, layer, z0, z1): the copper intervals of the cut at ``s`` within [lo, hi]
    (``tree``: an STRtree of the shapes' boxes, to skip the shapes away from the cut). With
    ``toward``, the one-sided limit at ``s`` from that side: the outlines' crossings at ``s``,
    inside/outside decided on the cut at ``toward`` (no event between the two)."""
    p0, d = frame.line(s)
    probe = frame.line(toward) if toward is not None else None
    if tree is not None:
        shapes = [shapes[i] for i in sorted(tree.query(shapely.linestrings([p0 + lo * d, p0 + hi * d])))]
    raw: Dict[tuple, List[Tuple[float, float]]] = {}
    for sh in shapes:
        ivs = sh.chords(p0, d, lo, hi, probe)
        if ivs:
            raw.setdefault(sh.gkey, []).extend(ivs)
    out: _Ivs = {}
    for k, ivs in raw.items():
        ivs.sort()
        merged = [list(ivs[0])]
        for a, b in ivs[1:]:
            if a <= merged[-1][1] + _EPS:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        out[k] = tuple((a, b) for a, b in merged)
    return out


def _evaluate_many(frame: _Frame, ss: Sequence[float], towards: Sequence[Optional[float]],
                   shapes: Sequence[_Shape], lo: float, hi: float, tree: Optional[STRtree] = None,
                   crits: Optional[Sequence[float]] = None):
    """:func:`_evaluate` at each ``ss[k]`` (with ``towards[k]``), all at once, the same values: each
    cut line from ``frame.line`` as there; the shapes each line meets from one bulk query of
    ``tree`` (the same boxes as one query per line); each shape's chords on all its lines in one
    pass (:meth:`_Shape.chords_many`, the same operations per line as :meth:`_Shape.chords`); per
    line and group, the chords sorted and joined where they meet within _EPS, the groups in the
    order of their first shape, as :func:`_evaluate` does. Only the number of cuts one NumPy call
    computes changes: the walk's cost per cut no longer has a Python loop over its shapes.
    With ``crits``: (the cuts, their :func:`_signature` at ``crits``, the same tuples), the interval
    ends tagged all at once."""
    K = len(ss)
    out: List[_Ivs] = [{} for _ in range(K)]
    if not K or not len(shapes):
        return out if crits is None else (out, [() for _ in range(K)])
    P0, D, Q0, QD = (np.empty((K, 2)) for _ in range(4))
    probe = np.zeros(K, dtype=bool)
    for k, (s, toward) in enumerate(zip(ss, towards)):
        p0, d = frame.line(s)
        P0[k], D[k] = p0, d
        if toward is None:
            Q0[k], QD[k] = p0, d
        else:
            Q0[k], QD[k] = frame.line(toward)
            probe[k] = True
    if tree is not None:
        ks, js = tree.query(shapely.linestrings(np.stack([P0 + lo * D, P0 + hi * D], axis=1)))
    else:
        ks, js = np.repeat(np.arange(K), len(shapes)), np.tile(np.arange(len(shapes)), K)
    if not len(ks):
        return out if crits is None else (out, [() for _ in range(K)])
    order = np.lexsort((ks, js))
    ks, js = ks[order], js[order]
    cuts = np.concatenate([[0], np.nonzero(js[1:] != js[:-1])[0] + 1, [len(js)]])
    groups: Dict[tuple, int] = {}
    parts: List[Tuple[np.ndarray, int, int, np.ndarray, np.ndarray]] = []
    for i0, i1 in zip(cuts[:-1], cuts[1:]):
        j = int(js[i0])
        sh, kk = shapes[j], ks[i0:i1]
        k, a, b = sh.chords_many(P0[kk], D[kk], Q0[kk], QD[kk], probe[kk], lo, hi)
        if len(k):
            parts.append((kk[k], groups.setdefault(sh.gkey, len(groups)), j, a, b))
    if not parts:
        return out if crits is None else (out, [() for _ in range(K)])
    Kc = np.concatenate([p[0] for p in parts])
    G = np.concatenate([np.full(len(p[0]), p[1]) for p in parts])
    J = np.concatenate([np.full(len(p[0]), p[2]) for p in parts])
    A = np.concatenate([p[3] for p in parts])
    Bv = np.concatenate([p[4] for p in parts])
    # per line and group, chords by (a, b) (ivs.sort()), joined where a <= the end so far + _EPS
    order = np.lexsort((Bv, A, G, Kc))
    Kc, G, J, A, Bv = Kc[order], G[order], J[order], A[order], Bv[order]
    n = len(A)
    new_block = np.ones(n, dtype=bool)
    new_block[1:] = (Kc[1:] != Kc[:-1]) | (G[1:] != G[:-1])
    block = np.cumsum(new_block) - 1
    # the end so far: the running maximum of b within the block (a chord that starts a new joined
    # interval ends past every chord before it, so the running maximum is that interval's end),
    # taken on b's ranks offset per block, so that it never carries over from the block before
    by_b = np.argsort(Bv, kind="stable")
    rank = np.empty(n, dtype=np.int64)
    rank[by_b] = np.arange(n)
    offset = block.astype(np.int64) * n
    end_so_far = Bv[by_b[np.maximum.accumulate(offset + rank) - offset]]
    new_run = new_block.copy()
    new_run[1:] |= ~(A[1:] <= end_so_far[:-1] + _EPS)
    first = np.nonzero(new_run)[0]
    last = np.concatenate([first[1:] - 1, [n - 1]])
    run_a, run_b, run_block = A[first], end_so_far[last], block[first]
    starts = np.nonzero(new_block)[0]
    n_blocks = len(starts)
    r0 = np.searchsorted(run_block, np.arange(n_blocks), side="left").tolist()
    r1 = np.searchsorted(run_block, np.arange(n_blocks), side="right").tolist()
    first_shape = np.minimum.reduceat(J, starts)
    lines, gids = Kc[starts], G[starts]
    block_order = np.lexsort((first_shape, lines)).tolist()        # per line, its groups in shape order
    lines, gids, keys = lines.tolist(), gids.tolist(), list(groups)
    runs = list(zip(run_a.tolist(), run_b.tolist()))
    for bi in block_order:
        out[lines[bi]][keys[gids[bi]]] = tuple(runs[r0[bi]:r1[bi]])
    if crits is None:
        return out
    # _signature: each interval end x tagged 2 x #{c < x - _EPS} + (any |x - c| <= _EPS), the same
    # comparisons of the same differences; per line, its groups by key, each with its ends' tags
    c = np.asarray(crits, dtype=float)
    ends = np.stack([run_a, run_b], axis=1).ravel()                      # a, b of each run, in order
    tags = (2 * (c[None, :] < (ends - _EPS)[:, None]).sum(axis=1)
            + (np.abs(ends[:, None] - c[None, :]) <= _EPS).any(axis=1)).tolist()
    rank = {g: i for i, g in enumerate(sorted(groups))}
    key_rank = np.array([rank[g] for g in keys])[G[starts]]
    sigs: List[list] = [[] for _ in range(K)]
    for bi in np.lexsort((key_rank, Kc[starts])).tolist():
        sigs[lines[bi]].append((keys[gids[bi]], tuple(tags[2 * r0[bi]:2 * r1[bi]])))
    return out, [tuple(x) for x in sigs]


def _signature(ivs: _Ivs, crits: Sequence[float]) -> tuple:
    def tag(x: float) -> int:
        on = any(abs(x - c) <= _EPS for c in crits)
        return 2 * sum(1 for c in crits if c < x - _EPS) + (1 if on else 0)
    return tuple(sorted((k, tuple(tag(x) for iv in v for x in iv)) for k, v in ivs.items()))


def _close(a: _Ivs, b: _Ivs, tol: float) -> bool:
    if a.keys() != b.keys():
        return False
    for k, va in a.items():
        vb = b[k]
        if len(va) != len(vb):
            return False
        for (a0, a1), (b0, b1) in zip(va, vb):
            if abs(a0 - b0) > tol or abs(a1 - b1) > tol:
                return False
    return True


def _differing_nets(a: _Ivs, b: _Ivs, tol: float) -> Set[str]:
    nets = {k[0] for k in a.keys() ^ b.keys()}
    for k in a.keys() & b.keys():
        if not _close({k: a[k]}, {k: b[k]}, tol):
            nets.add(k[0])
    return nets


def _candidates(frame: _Frame, shapes: Sequence[_Shape], crits: Sequence[float], s0: float, s1: float,
                lo: float, hi: float, pairwise: bool = True) -> List[float]:
    """Candidate event positions in (s0, s1) (module docstring "Method"), sorted, with s0, s1."""
    out = [s0]
    for x in _event_positions(frame, shapes, crits, s0, s1, lo, hi, pairwise):
        if x - out[-1] > EVENT_TOL_MM:
            out.append(float(x))
    if s1 - out[-1] <= EVENT_TOL_MM and len(out) > 1:
        out.pop()
    out.append(s1)
    return out


def _event_positions(frame: _Frame, shapes: Sequence[_Shape], crits: Sequence[float], s0: float, s1: float,
                     lo: float, hi: float, pairwise: bool = True) -> np.ndarray:
    """The positions of ``shapes``' event points in (s0, s1), sorted, the coincident ones too."""
    pts = [np.zeros((0, 2))]
    for sh in shapes:
        pts += [_event_vertices(frame, sh), frame.crit_pts(sh, crits), frame.special_pts(sh)]
    if pairwise:
        groups: Dict[tuple, List[_Shape]] = {}
        for sh in shapes:
            groups.setdefault(sh.gkey, []).append(sh)
        for members in groups.values():
            for i in range(len(members)):
                for j in range(i + 1, len(members)):
                    if _bbox_overlap(members[i].bbox, members[j].bbox):
                        pts.append(_pair_pts(members[i], members[j], frame.bbox()))
    P = np.concatenate(pts)
    if not len(P):
        return np.zeros(0)
    s, u = frame.params(P)
    keep = (s > s0 + EVENT_TOL_MM) & (s < s1 - EVENT_TOL_MM) & (u >= lo - 1e-9) & (u <= hi + 1e-9)
    return np.sort(s[keep])


@dataclass
class _Sub:
    s0: float
    s1: float
    sig: tuple
    const: bool
    e1: _Ivs
    e2: _Ivs


@dataclass
class _Run:
    s0: float
    s1: float
    uniform: bool
    e1: Optional[_Ivs]                      # its first stretch's first cut (None once ``cut`` is made)
    start_nets: Tuple[str, ...] = ()
    cut: Optional[Cut] = None               # the middle cut (the cut, when uniform)
    cut_start: Optional[Cut] = None         # the limits at the ends (uniform: ``cut``)
    cut_end: Optional[Cut] = None


def _runs_along(frame: _Frame, shapes: Sequence[_Shape], crits: Sequence[float], s0: float, s1: float,
                notes: List[str], make_cut: Callable[[_Ivs], Cut], cancelled: Cancel = None,
                cands: Optional[List[float]] = None) -> List[_Run]:
    """The stretches of (s0, s1) with one cut (module docstring "Events and sections"), each with its cuts
    (``make_cut`` of their intervals); ``cancelled()`` asked before each batch of cuts. Walked
    :data:`_WALK_BLOCK` candidate stretches at a time: only two neighbours are ever compared, so a block's
    intervals are dropped once its runs are found and the finished ones' cuts are made. ``cands``: the
    candidate positions from s0 to s1, when the caller has them (:func:`_runs_over`)."""
    lo, hi = frame.lo, frame.hi
    if cands is None:
        cands = _candidates(frame, shapes, crits, s0, s1, lo, hi)
    tree = STRtree([shapely.box(*sh.bbox) for sh in shapes]) if len(shapes) > 4 else None
    # The cuts each pass below needs are evaluated ahead in one batch (:func:`_evaluate_many`, the
    # same values as :func:`_evaluate`); a cut not fetched (a bisection's) is evaluated alone.
    fetched: Dict[Tuple[float, Optional[float]], _Ivs] = {}
    signed: Dict[float, tuple] = {}                 # the fetched cuts' signatures (toward None)

    def fetch(wanted: Sequence[Tuple[float, Optional[float]]]) -> None:
        check_cancelled(cancelled)
        if not _BATCHED:
            return
        todo = [w for w in dict.fromkeys(wanted) if w not in fetched]
        if todo:
            try:
                found, sigs = _evaluate_many(frame, [s for s, _ in todo], [t for _, t in todo], shapes, lo,
                                             hi, tree, crits)
            except (ValueError, RuntimeError):      # evaluated one at a time when needed, as the reference
                return
            fetched.update(zip(todo, found))
            signed.update((s, g) for (s, t), g in zip(todo, sigs) if t is None)

    def ev(s, toward=None):
        got = fetched.get((s, toward))
        return got if got is not None else _evaluate(frame, s, shapes, lo, hi, tree, toward)

    def sig(s, ivs):
        """The signature of the cut ``ivs`` at ``s`` (toward None)."""
        got = signed.get(s)
        return got if got is not None else _signature(ivs, crits)

    def finish(done: Sequence[_Run]) -> None:
        """The cuts of the runs of ``done``: a varying run's middle cut and its limits at both ends."""
        ends = []
        for r in done:
            if not r.uniform:
                step = min(EVENT_TOL_MM, (r.s1 - r.s0) / 4)
                ends += [(0.5 * (r.s0 + r.s1), None), (r.s0, r.s0 + step), (r.s1, r.s1 - step)]
        fetch(ends)
        for r in done:
            if r.uniform:
                r.cut = r.cut_start = r.cut_end = make_cut(r.e1)
            else:
                step = min(EVENT_TOL_MM, (r.s1 - r.s0) / 4)
                r.cut = make_cut(ev(0.5 * (r.s0 + r.s1)))
                r.cut_start = make_cut(ev(r.s0, toward=r.s0 + step))
                r.cut_end = make_cut(ev(r.s1, toward=r.s1 - step))
            r.e1 = None

    def stretches(at: List[float]) -> List[_Sub]:
        """The stretches between the consecutive candidates ``at``, each with two cuts."""
        fetch([w for a, b in zip(at, at[1:])
               for w in ((a + (b - a) / 3, None), (a + 2 * (b - a) / 3, None))])
        subs: List[_Sub] = []
        i = 0
        while i < len(at) - 1:
            a, b = at[i], at[i + 1]
            t1, t2 = a + (b - a) / 3, a + 2 * (b - a) / 3
            e1, e2 = ev(t1), ev(t2)
            sig1, sig2 = sig(t1, e1), sig(t2, e2)
            if sig1 != sig2 and b - a > 4 * EVENT_TOL_MM:
                # a structure change no candidate caught: locate it by bisection (reported)
                x0, x1 = t1, t2
                while x1 - x0 > EVENT_TOL_MM / 4:
                    xm = 0.5 * (x0 + x1)
                    if _signature(ev(xm), crits) == sig1:
                        x0 = xm
                    else:
                        x1 = xm
                at.insert(i + 1, 0.5 * (x0 + x1))
                notes.append(f"an event at {0.5 * (x0 + x1):.9f} mm along a piece was found by bisection")
                continue
            subs.append(_Sub(a, b, sig1, sig1 == sig2 and _close(e1, e2, EVENT_TOL_MM), e1, e2))
            i += 1
        return subs

    runs: List[_Run] = []
    made = 0                                    # the runs whose cuts are made
    before: Optional[_Sub] = None               # the last stretch of the block before
    for k in range(0, len(cands) - 1, _WALK_BLOCK):
        subs = stretches(cands[k:k + _WALK_BLOCK + 1])
        if before is None:
            runs.append(_Run(subs[0].s0, subs[0].s1, subs[0].const, subs[0].e1))
        else:
            subs.insert(0, before)
        joins = []                          # the cuts either side of a joint between two varying stretches
        for prev, cur in zip(subs, subs[1:]):
            if prev.sig == cur.sig and not prev.const and not cur.const:
                c = cur.s0
                delta = min(EVENT_TOL_MM, (c - prev.s0) / 4, (cur.s1 - c) / 4)
                joins += [(c - delta, None), (c + delta, None)]
        fetch(joins)
        for prev, cur in zip(subs, subs[1:]):
            c = cur.s0
            same = False
            if prev.sig == cur.sig:
                if prev.const and cur.const:
                    same = _close(prev.e1, cur.e1, EVENT_TOL_MM)
                elif not prev.const and not cur.const:
                    delta = min(EVENT_TOL_MM, (c - prev.s0) / 4, (cur.s1 - c) / 4)
                    left, right = ev(c - delta), ev(c + delta)
                    same = (sig(c - delta, left) == sig(c + delta, right)
                            and _close(left, right, STEP_TOL_MM))
            if same:
                runs[-1].s1 = cur.s1
                runs[-1].uniform = runs[-1].uniform and cur.const
                continue
            nets = _differing_nets(prev.e2, cur.e1, STEP_TOL_MM)
            for sub in (prev, cur):
                if not sub.const:
                    nets |= _differing_nets(sub.e1, sub.e2, EVENT_TOL_MM)
            runs.append(_Run(cur.s0, cur.s1, cur.const, cur.e1, tuple(sorted(nets))))
        before = subs[-1]
        fetched.clear()
        signed.clear()
        finish(runs[made:-1])               # the last run may go on in the next block
        made = len(runs) - 1
        fetched.clear()
    finish(runs[made:])
    return runs


#: How far beyond a span :func:`_runs_over` first looks for events (mm; doubled until it has found enough).
_OVER_MARGIN_MM = 0.1


def _runs_over(frame: _Frame, shapes: Sequence[_Shape], crits: Sequence[float], s0: float, s1: float,
               a: float, b: float, notes: List[str], make_cut: Callable[[_Ivs], Cut],
               cancelled: Cancel = None) -> List[_Run]:
    """The runs of :func:`_runs_along` on (s0, s1) that meet [a, b], found from the copper near [a, b] alone:
    the same runs with the same cuts, but one that goes on past an end of [a, b] may stop short of its own
    end there, always more than EVENT_TOL_MM outside [a, b] (a uniform one keeps its true start, where its
    cut is taken)."""
    beyond = 2 * EVENT_TOL_MM
    margin = _OVER_MARGIN_MM
    while True:
        p, q = max(s0, a - margin), min(s1, b + margin)
        if p <= s0 and q >= s1:
            return _runs_along(frame, shapes, crits, s0, s1, notes, make_cut, cancelled)
        box = shapely.bounds(frame.window_polygon(p, q)) if isinstance(frame, _Straight) else frame.bbox()
        near = [sh for sh in shapes if _bbox_overlap(sh.bbox, box, EVENT_TOL_MM)]
        found = _event_positions(frame, [sh.near(box) if isinstance(sh, _PolyShape) else sh for sh in near],
                                 crits, s0, s1, frame.lo, frame.hi)
        found = found[(found > p) & (found < q)]
        if p <= s0:
            cands = [s0]
        else:           # from an event further than the tolerance from the one before: kept on the whole walk
            first = np.nonzero(np.diff(found) > EVENT_TOL_MM)[0]
            found = found[first[0] + 1:] if len(first) else found[:0]
            cands = found[:1].tolist()
            found = found[1:]
        margin *= 2
        if not cands:
            continue
        for x in found.tolist():
            if x - cands[-1] > EVENT_TOL_MM:
                cands.append(x)
        if q >= s1:
            if s1 - cands[-1] <= EVENT_TOL_MM and len(cands) > 1:
                cands.pop()
            cands.append(s1)
        if (p > s0 and cands[0] >= a - beyond) or (q < s1 and cands[-1] <= b + beyond):
            continue
        i = max((k for k, x in enumerate(cands) if x < a - beyond), default=0)
        j = min((k for k, x in enumerate(cands) if x > b + beyond), default=len(cands) - 1)
        back = 1
        while True:
            local: List[str] = []
            runs = _runs_along(frame, near, crits, cands[i], cands[j], local, make_cut, cancelled,
                               cands[i:j + 1])
            if i == 0 or not runs[0].uniform or runs[0].s1 < a - beyond:
                break
            i, back = max(0, i - back), 2 * back            # a uniform run: back to its start
        if i == 0 and p > s0 and runs[0].uniform and runs[0].s1 >= a - beyond:
            continue
        notes.extend(local)
        return [r for r in runs if r.s1 > a - beyond]


def _joined(runs: Sequence[_Run]) -> List[_Run]:
    """The runs found over several spans of one piece, in order, those that are parts of one run joined
    (:func:`_runs_over` stops a run short only outside its span)."""
    out: List[_Run] = []
    for r in sorted(runs, key=lambda r: (r.s0, r.s1)):
        if not out or r.s0 >= out[-1].s1:
            out.append(r)
        elif r.s1 > out[-1].s1:
            out[-1] = replace(out[-1], s1=r.s1, cut_end=r.cut_end)
    return out


def _touch_runs(frame: _Frame, shapes: Sequence[_Shape], half: float, L: float
                ) -> List[Tuple[float, float, Set[str]]]:
    """The stretches of [0, L] where the slice |u| <= half meets ``shapes``, with the items met."""
    if not shapes:
        return []
    cands = _candidates(frame, shapes, (-half, half), 0.0, L, -half, half, pairwise=False)
    p_out: List[Tuple[float, float, Set[str]]] = []
    for a, b in zip(cands, cands[1:]):
        p0, d = frame.line(0.5 * (a + b))
        items = {sh.item for sh in shapes if sh.chords(p0, d, -half, half)}
        if not items:
            continue
        if p_out and abs(p_out[-1][1] - a) <= EVENT_TOL_MM:
            p_out[-1] = (p_out[-1][0], b, p_out[-1][2] | items)
        else:
            p_out.append((a, b, items))
    return p_out


# ====================================================================== board copper

def _arc_of(start: XY, mid: XY, end: XY):
    """Centre, radius, start angle and signed sweep of the arc start -> mid -> end (circumcentre
    taken relative to the start, as Task 1.2 does), or None when the points are collinear."""
    ax, ay = mid[0] - start[0], mid[1] - start[1]
    bx, by = end[0] - start[0], end[1] - start[1]
    den = 2.0 * (ax * by - ay * bx)
    if abs(den) < 1e-15:
        return None
    a2, b2 = ax * ax + ay * ay, bx * bx + by * by
    ux, uy = (by * a2 - ay * b2) / den, (ax * b2 - bx * a2) / den
    c = (start[0] + ux, start[1] + uy)
    r = math.hypot(ux, uy)
    a0 = math.atan2(start[1] - c[1], start[0] - c[0])
    am = math.atan2(mid[1] - c[1], mid[0] - c[0])
    a1 = math.atan2(end[1] - c[1], end[0] - c[0])
    sw = (a1 - a0) % _TWO_PI
    if (am - a0) % _TWO_PI > sw:
        sw -= _TWO_PI
    return c, r, a0, sw


class _Copper:
    """The board's copper as shapes, with the layers' z."""

    def __init__(self, snap: BoardSnapshot, net: str, warnings: List[str], corridor):
        self.snap, self.net = snap, net
        self.corridor = corridor
        shapely.prepare(corridor)
        self.layers = {c.id: c for c in snap.stackup.copper}
        self.warnings = warnings
        self.other: List[_Shape] = []               # other nets' copper
        self.own: List[_Shape] = []                 # the net's pads, vias, zones (not its tracks)
        self.own_zones: List[_PolyShape] = []       # the net's zones
        self.own_pad: Dict[int, List[_Shape]] = {}  # index -> shapes (all layers)
        self.own_via: Dict[int, List[_Shape]] = {}
        self.skipped: Set[str] = set()
        for i, t in enumerate(board_tracks(snap)):
            if t.net != net:
                self.other.extend(self._near(self._track(i, t)))
        for i, v in enumerate(snap.vias):
            shapes = self._near(self._via(i, v))
            if shapes:
                (self.own_via.setdefault(i, []) if v.net == net else self.other).extend(shapes)
        for i, p in enumerate(snap.pads):
            shapes = self._near(self._pad(p))
            if shapes:
                (self.own_pad.setdefault(i, []) if p.net == net else self.other).extend(shapes)
        for z in snap.zones:
            shapes = [s for lid, polys in z.filled.items() if self._z(lid, f"zone {z.id}")
                      for q in polys for s in self._polys(z.net, lid, z.id, self._clip(poly_to_shapely(q)))]
            if z.net == net:
                self.own_zones.extend(shapes)
            else:
                self.other.extend(shapes)
        for shapes in [self.own_zones] + list(self.own_pad.values()) + list(self.own_via.values()):
            self.own.extend(shapes)
        if self.skipped:
            warnings.append("copper on layers the stackup does not list is left out of the cuts: "
                            + ", ".join(sorted(self.skipped)))
        self.tree = STRtree([shapely.box(*s.bbox) for s in self.other]) if self.other else None

    def _near(self, shapes: List[_Shape]) -> List[_Shape]:
        """The shapes whose box meets the corridor."""
        return [s for s in shapes if self.corridor.intersects(shapely.box(*s.bbox))]

    def _clip(self, geom):
        """A zone's copper clipped to the corridor: the cost follows the copper near the line."""
        if geom is None or geom.is_empty or not self.corridor.intersects(geom):
            return None
        return geom if self.corridor.covers(geom) else shapely.intersection(geom, self.corridor)

    def _z(self, layer_id: int, what: str):
        layer = self.layers.get(layer_id)
        if layer is None:
            self.skipped.add(what)
        return layer

    def _polys(self, net, layer_id, item, geom) -> List[_Shape]:
        layer = self.layers[layer_id]
        if geom is None or geom.is_empty:
            return []
        parts = [g for g in shapely.get_parts(geom) if not g.is_empty and g.area > 0]
        return [_PolyShape(net, layer.name, layer.z_bottom_mm, layer.z_top_mm, item, g) for g in parts]

    def _track(self, i: int, t: Track) -> List[_Shape]:
        layer = self._z(t.layer, f"track#{i}")
        if layer is None:
            return []
        item, r = t.id or f"track#{i}", t.width_mm / 2.0
        z = (layer.z_bottom_mm, layer.z_top_mm)
        if t.mid is not None:
            arc = _arc_of(t.start, t.mid, t.end)
            if arc is not None:
                c, R, a0, sw = arc
                return [_ArcShape(t.net, layer.name, *z, item, c, R, a0, sw, r)]
        return [_TrackShape(t.net, layer.name, *z, item, tuple(t.start), tuple(t.end), r)]

    def _barrel(self, net, item, xy, layer_ids, drill: Tuple[float, float], angle_deg) -> List[_Shape]:
        layers = [self.layers[i] for i in layer_ids if i in self.layers]
        if len(layers) < 2 or not max(drill) > 0:
            return []
        z0 = min(c.z_bottom_mm for c in layers)
        z1 = max(c.z_top_mm for c in layers)
        dx, dy = drill
        if abs(dx - dy) <= _EPS:
            return [_DiscShape(net, "", z0, z1, item, tuple(xy), dx / 2.0)]
        # a slot: a stadium along its longer axis, turned by the pad's angle
        r, half = min(dx, dy) / 2.0, (max(dx, dy) - min(dx, dy)) / 2.0
        ang = math.radians(angle_deg or 0.0) + (0.0 if dx > dy else math.pi / 2)
        ex, ey = half * math.cos(ang), half * math.sin(ang)
        return [_TrackShape(net, "", z0, z1, item, (xy[0] - ex, xy[1] - ey), (xy[0] + ex, xy[1] + ey), r)]

    def _via(self, i: int, v: Via) -> List[_Shape]:
        item = v.id or f"via#{i}"
        out: List[_Shape] = []
        for lid in v.layers:
            layer = self._z(lid, item)
            if layer is not None:
                r = max(v.pad_diameter(lid), v.drill_mm) / 2.0
                out.append(_DiscShape(v.net, layer.name, layer.z_bottom_mm, layer.z_top_mm, item,
                                      tuple(v.position), r))
        return out + self._barrel(v.net, item, v.position, v.layers, (v.drill_mm, v.drill_mm), None)

    def _pad(self, p: Pad) -> List[_Shape]:
        out: List[_Shape] = []
        for lid, polys in p.shapes.items():
            if self._z(lid, f"pad {p.id}") is None:
                continue
            for q in polys:
                g = poly_to_shapely(q)
                if g is not None and not g.is_empty:
                    filled = shapely.union_all([Polygon(x.exterior) for x in shapely.get_parts(g)])
                    out.extend(self._polys(p.net, lid, p.id, filled))
        if p.pad_type == "pth":
            out += self._barrel(p.net, p.id, p.position, list(p.shapes), tuple(p.drill_mm), p.angle_deg)
        return out

    def others_near(self, bbox) -> List[_Shape]:
        if self.tree is None:
            return []
        return [self.other[i] for i in self.tree.query(shapely.box(*bbox))]


def _edge_shape(e: Edge, net: str, layer) -> _Shape:
    r = e.width_mm / 2.0
    item = f"{e.item} (piece {e.id})"
    if e.kind == ARC and e.center_mm is not None:
        a0 = math.atan2(e.start_mm[1] - e.center_mm[1], e.start_mm[0] - e.center_mm[0])
        return _ArcShape(net, layer.name, layer.z_bottom_mm, layer.z_top_mm, item, e.center_mm,
                         e.radius_mm, a0, e.sweep_rad, r)
    return _TrackShape(net, layer.name, layer.z_bottom_mm, layer.z_top_mm, item, e.start_mm, e.end_mm, r)


def _edge_line(e: Edge):
    """An edge's centre-line as a LineString (arcs: chords every π/64 at most)."""
    if e.kind == ARC and e.center_mm is not None:
        a0 = math.atan2(e.start_mm[1] - e.center_mm[1], e.start_mm[0] - e.center_mm[0])
        n = max(2, int(math.ceil(abs(e.sweep_rad) / (math.pi / 64))) + 1)
        angs = np.linspace(a0, a0 + e.sweep_rad, n)
        cx, cy = e.center_mm
        line = LineString([(cx + e.radius_mm * math.cos(a), cy + e.radius_mm * math.sin(a)) for a in angs])
    else:
        line = LineString([e.start_mm, e.end_mm]) if e.start_mm != e.end_mm else Point(e.start_mm)
    return line


def _edge_polygon(e: Edge) -> Polygon:
    """An edge's copper as a polygon (for the self-coupling and redundancy checks only)."""
    return _edge_line(e).buffer(e.width_mm / 2.0, quad_segs=16)


# ====================================================================== stackup

def _bands(snap: BoardSnapshot, si: SiStackup, warnings: List[str]) -> Tuple[DielectricBand, ...]:
    if not si.has_stackup:
        raise SectionsError("the SI stackup has no dielectrics (the board file has no stackup "
                            "section): the cuts need each dielectric's thickness and epsilon_r")
    cu = sorted(snap.stackup.copper, key=lambda c: c.index)
    by_between = {tuple(d.between): d for d in si.dielectrics}
    bands: List[DielectricBand] = []
    for k, (up, lw) in enumerate(zip(cu, cu[1:])):
        d = by_between.get((up.name, lw.name))
        if d is None:
            raise SectionsError(f"the SI stackup has no dielectric between {up.name} and {lw.name}")
        top, bot = up.z_bottom_mm, lw.z_top_mm
        gap, total = top - bot, d.thickness_mm
        if not (gap > 0 and total > 0):
            raise SectionsError(f"the dielectric between {up.name} and {lw.name} has no thickness "
                                f"(board {gap:g} mm, SI stackup {total:g} mm)")
        if abs(gap - total) > GRID_MM:
            warnings.append(f"{d.name} ({up.name} to {lw.name}): the SI stackup gives {total:g} mm, the "
                            f"board's copper positions {gap:g} mm; its sublayers are scaled to the board's")
        z, subs = top, d.sublayers
        for i, sl in enumerate(subs):
            z_next = bot if i == len(subs) - 1 else z - sl.thickness_mm * gap / total
            z1 = up.z_mid_mm if (i == 0 and k > 0) else z
            z0 = lw.z_mid_mm if (i == len(subs) - 1 and k + 1 < len(cu) - 1) else z_next
            name = d.name + (f" sublayer {i + 1}" if len(subs) > 1 else "")
            bands.append(DielectricBand(z0, z1, sl.epsilon_r.value, sl.loss_tangent.value, name))
            z = z_next
    return tuple(sorted(bands, key=lambda b: b.z0_mm))


def _masks(si: SiStackup) -> Tuple[CutMask, ...]:
    return tuple(CutMask(m.layer, m.thickness_mm, m.epsilon_r.value) for m in (si.mask_top, si.mask_bottom)
                 if m is not None)


# ====================================================================== the walk

@dataclass
class _PieceWalk:
    k: int
    edge: Edge
    forward: bool
    a: int                  # start node (walk order)
    b: int
    offset: float           # path position of its start
    L: float
    layer: object
    frame: _Frame
    lo: float
    hi: float
    touch: List[Tuple[float, float, Set[str]]] = field(default_factory=list)  # region stretches
    runs: List[_Run] = field(default_factory=list)


def _frame(e: Edge, forward: bool, window: float):
    a, b = (e.start_mm, e.end_mm) if forward else (e.end_mm, e.start_mm)
    if e.kind == ARC and e.center_mm is not None:
        sweep = e.sweep_rad if forward else -e.sweep_rad
        sigma = 1.0 if sweep > 0 else -1.0
        a0 = math.atan2(a[1] - e.center_mm[1], a[0] - e.center_mm[0])
        R = e.radius_mm
        lo, hi = (-window, min(window, R)) if sigma > 0 else (max(-window, -R), window)
        return _Arc(e.center_mm, R, a0, sigma, e.length_mm, lo, hi), (lo, hi)
    return _Straight(a, b, e.length_mm, -window, window), (-window, window)


ReferenceNets = Union[Sequence[str], Mapping[Union[str, int], Sequence[str]]]
Spans = Sequence[Tuple[float, float]]                   # stretches of a path (start, end, mm), in order


def channel_sections(board: Union[Board, BoardSnapshot], graph: NetGraph, path: Path,
                     reference_nets: ReferenceNets, stackup: SiStackup, *,
                     window_mm: Optional[float] = None, cancelled: Cancel = None) -> ChannelSections:
    """The sections and regions of ``path`` (a path of ``graph``, Task 1.2's graph of one net of
    ``board``), with one cut per section. ``reference_nets``: the nets the user confirmed as
    references (Task 1.3 proposes them; never chosen here), either per copper layer
    ``{layer: [nets]}`` (the layer's name or KiCad id; a layer not given has none) or a flat list
    that applies to every layer. A net given on any layer is reference copper wherever it lies in
    a cut (one net, one conductor); the per-layer lists decide only which copper is the
    section's reference (:attr:`Section.references`, ``no_reference``; a barrel by the layers it
    spans). ``stackup``: Task 1.1's SI stackup of the board.
    ``window_mm``: the coupling window's half-width (default: module docstring). Raises
    :class:`SectionsError` on a path not of this graph, an unknown layer, an unknown or own
    reference net, a window not wider than a track, or a stackup without the board's
    dielectrics. ``cancelled()`` (optional) is asked before each piece of the walk and each of its
    cut batches; True raises :class:`~coppernicus.engine.solve.Cancelled`."""
    return _channel_sections(board, graph, path, reference_nets, stackup, window_mm, {}, cancelled)


def _cut_copper(shared: _Shared, ivs: _Ivs, role: Callable[[str], str]) -> Tuple[CutCopper, ...]:
    """A cut's copper: its intervals of at least :data:`MIN_CHORD_MM`, by copper. Equal copper of the cuts
    of one ``shared`` is one object: the walks at several windows and the cuts taken again at their positions
    repeat most of it (dense copper: millions of rectangles)."""
    out: List[CutCopper] = []
    for k, v in sorted(ivs.items()):
        r = role(k[0])
        known = shared.setdefault((r, k), {})
        for iv in v:
            u0, u1 = iv
            if u1 - u0 >= MIN_CHORD_MM:
                c = known.get(iv)
                if c is None:
                    c = CutCopper(r, k[0], k[1], u0, u1, k[2], k[3])
                    if u0 != 0.0 and u1 != 0.0:         # 0.0 and -0.0 are one dict key, not the same bits
                        known[iv] = c
                out.append(c)
    return tuple(out)


def _corridor_key(pieces: Sequence[Tuple[Edge, float, float]]) -> tuple:
    """What the copper clipped to a path's corridor depends on: each piece (edge, lo, hi), in order."""
    return tuple((e.id, lo, hi) for e, lo, hi in pieces)


def _corridor_copper(snap: BoardSnapshot, net: str, pieces: Sequence[Tuple[Edge, float, float]],
                     coppers: Dict[tuple, "_Copper"]) -> "_Copper":
    """The board's copper clipped to the corridor of ``pieces`` ((edge, lo, hi) in walk order: each
    centre-line buffered by its window x (1 + CORRIDOR_MARGIN) + CORRIDOR_MARGIN_MM), kept in
    ``coppers`` by :func:`_corridor_key` (the same pieces and windows, the same corridor)."""
    key = _corridor_key(pieces)
    if key not in coppers:
        corridor = shapely.union_all([
            _edge_line(e).buffer(max(-lo, hi) * (1 + CORRIDOR_MARGIN) + CORRIDOR_MARGIN_MM, quad_segs=16)
            for e, lo, hi in pieces]) if pieces else Polygon()
        coppers[key] = _Copper(snap, net, [], corridor)
    return coppers[key]


def _channel_sections(board: Union[Board, BoardSnapshot], graph: NetGraph, path: Path,
                      reference_nets: ReferenceNets, stackup: SiStackup, window_mm: Optional[float],
                      coppers: Dict[tuple, "_Copper"], cancelled: Cancel = None,
                      shared: Optional[_Shared] = None, over: Optional[Spans] = None) -> ChannelSections:
    """:func:`channel_sections`, the copper clipped to the corridor taken from (and kept in)
    ``coppers`` (:func:`_corridor_copper`; :class:`PathCutter` shares it with its cuts), the cuts' copper
    objects from (and in) ``shared`` (:func:`_cut_copper`). ``over`` (ordered path spans, mm): only the
    sections that meet them, one that goes on past a span possibly stopped short outside it
    (:func:`_runs_over`), without the sections' issues: :meth:`PathCutter.over`'s."""
    shared = {} if shared is None else shared
    check_cancelled(cancelled)
    snap = board.snapshot if isinstance(board, Board) else board
    net = graph.net
    names = set(snap.net_names())
    if net not in names:
        raise SectionsError(f"net {net!r} of the graph is not on this board")
    for st in path.steps:
        e = st.edge
        if not (0 <= e.id < len(graph.edges)) or graph.edges[e.id] != e:
            raise SectionsError(f"the path is not a path of the graph of {net!r} (edge {e.id})")
    ref_map = _reference_map(snap, reference_nets)
    refs = tuple(dict.fromkeys(n for nets in ref_map.values() for n in nets))
    unknown = [r for r in refs if r not in names]
    if unknown:
        raise SectionsError(f"reference net(s) not on this board: {', '.join(map(repr, unknown))}")
    if net in refs:
        raise SectionsError(f"the line's own net {net!r} cannot be a reference net")
    if window_mm is not None and not window_mm > 0:
        raise SectionsError(f"window_mm must be > 0, not {window_mm}")

    warnings: List[str] = list(stackup.warnings)
    bands = _bands(snap, stackup, warnings)
    masks = _masks(stackup)
    cu_sorted = sorted(snap.stackup.copper, key=lambda c: c.index)
    layers = {c.id: c for c in cu_sorted}
    issues: List[SectionIssue] = []
    notes: List[str] = []

    def role(n: str) -> str:
        """A net is one conductor: a reference (0 V) wherever its copper lies once it is confirmed
        on any layer (fix round 1, I2), never part reference and part matrix conductor."""
        if n == "":
            return ROLE_FLOATING
        return ROLE_REFERENCE if n in refs else ROLE_NEIGHBOUR

    def listed(c: CutCopper) -> bool:
        """Copper that counts as the section's reference: its net confirmed on its layer (a barrel:
        on a layer it spans)."""
        if c.role != ROLE_REFERENCE:
            return False
        if c.layer:
            return c.net in ref_map.get(c.layer, ())
        spanned = [x.name for x in cu_sorted
                   if x.z_bottom_mm >= c.z0_mm - GRID_MM and x.z_top_mm <= c.z1_mm + GRID_MM]
        return any(c.net in ref_map.get(x, ()) for x in spanned)

    # ---- pieces in walk order
    path_edges = {st.edge.id for st in path.steps if st.edge.kind in TRACK_KINDS}
    walks: List[_PieceWalk] = []
    offset = 0.0
    windows: Dict[str, float] = {}
    nodes_at: List[Tuple[float, int]] = []          # (path position, node) of every path node
    pos = 0.0
    nodes_at.append((0.0, path.nodes[0]))
    for st in path.steps:
        e = st.edge
        a, b = (e.a, e.b) if st.forward else (e.b, e.a)
        if e.kind in TRACK_KINDS:
            layer = layers[e.layer_id]
            w = window_mm
            if w is None:
                try:
                    w = default_window_mm(snap, e.layer_id)     # Task 1.3's, shared (stackup.py)
                except EngineError as err:
                    raise SectionsError(f"{e.item}: {err}") from err
            windows.setdefault(layer.name, w)
            if not w > e.width_mm / 2.0 + EVENT_TOL_MM:
                raise SectionsError(f"the coupling window ({w:g} mm each side) must be wider than half "
                                    f"the track ({e.item}: {e.width_mm:g} mm)")
            if e.kind == ARC and e.center_mm is not None and not e.radius_mm > e.width_mm / 2.0:
                raise SectionsError(f"{e.item}: arc radius {e.radius_mm:g} mm is not above half its width "
                                    f"({e.width_mm:g} mm): its copper has no centre-line cut")
            frame, (lo, hi) = _frame(e, st.forward, w)
            if e.kind == ARC and e.center_mm is not None and e.radius_mm < w:
                issues.append(SectionIssue(TIGHT_ARC, f"{e.item}: arc radius {e.radius_mm:g} mm is below the "
                                           f"{w:g} mm window: its cuts stop at the arc's centre on the "
                                           "inner side", None, (e.item,)))
            walks.append(_PieceWalk(len(walks), e, st.forward, a, b, offset, e.length_mm, layer, frame,
                                    lo, hi))
            offset += e.length_mm
        pos = offset
        nodes_at.append((pos, b))

    # ---- the board's copper near the line: clipped to the path's corridor
    copper = _corridor_copper(snap, net, [(pw.edge, pw.lo, pw.hi) for pw in walks], coppers)
    warnings.extend(copper.warnings)
    # the pieces walked: all, or those the spans meet
    walked = walks if over is None else [
        pw for pw in walks if any(a < pw.offset + pw.L and b > pw.offset for a, b in over)]

    # ---- node clusters (barrels and contacts) and region shapes
    def cluster(n: int) -> Set[int]:
        seen, stack = {n}, [n]
        while stack:
            u = stack.pop()
            for e in graph.incident(u):
                if e.kind in BARREL_KINDS or e.kind == CONTACT:
                    v = e.b if e.a == u else e.a
                    if v not in seen:
                        seen.add(v)
                        stack.append(v)
        return seen

    pad_index = {p.id: i for i, p in enumerate(snap.pads)}
    via_index = {(v.id or f"via#{i}"): i for i, v in enumerate(snap.vias)}

    def cluster_shapes(n: int) -> List[_Shape]:
        out: List[_Shape] = []
        for m in cluster(n):
            node = graph.nodes[m]
            if node.kind == PAD and node.item in pad_index:
                out += copper.own_pad.get(pad_index[node.item], [])
            elif node.kind == VIA and node.item in via_index:
                out += copper.own_via.get(via_index[node.item], [])
        unique: Dict[int, _Shape] = {id(s): s for s in out}
        return list(unique.values())

    nonpath = [e for e in graph.edges if e.kind in TRACK_KINDS and e.id not in path_edges]
    redundant = _redundant(graph, path_edges, nonpath)
    if redundant:
        items = tuple(sorted({graph.edges[i].item for i in redundant}))
        issues.append(SectionIssue(REDUNDANT_COPPER, f"copper of {net} lying wholly on the path's own copper "
                                   f"on its layer is redundant (neither a branch nor a region): "
                                   f"{', '.join(items)}", None, items))
    nonpath = [e for e in nonpath if e.id not in redundant]
    nonpath_shapes = {e.id: _edge_shape(e, net, layers[e.layer_id]) for e in nonpath}

    def degree(n: int) -> int:
        """Incident edges, redundant copper not counted."""
        return sum(1 for e in graph.incident(n) if e.id not in redundant)

    for pw in walked:
        layer_name = pw.layer.name
        touch: Dict[int, _Shape] = {}
        for sh in copper.own:
            if sh.layer == layer_name:
                touch[id(sh)] = sh
        for sh in nonpath_shapes.values():
            if sh.layer == layer_name:
                touch[id(sh)] = sh
        for n in (pw.a, pw.b):
            for sh in cluster_shapes(n):
                touch[id(sh)] = sh
        half = pw.edge.width_mm / 2.0
        bb = pw.frame.bbox()
        near = [sh for sh in touch.values() if _bbox_overlap(sh.bbox, bb)]
        pw.touch = _touch_runs(pw.frame, near, half, pw.L)

    # ---- regions: touching stretches along the path, with the path's pad/via/branch nodes
    raw: List[List] = []                       # [start, end, items]
    for pw in walks:
        for s0, s1, items in pw.touch:
            a, b = pw.offset + s0, pw.offset + s1
            if raw and a - raw[-1][1] <= EVENT_TOL_MM:
                raw[-1][1] = max(raw[-1][1], b)
                raw[-1][2] |= items
            else:
                raw.append([a, b, set(items)])

    def node_kind(n: int) -> Optional[str]:
        node = graph.nodes[n]
        if node.kind == PAD:
            return REGION_PAD
        if node.kind == VIA:
            return REGION_VIA
        if node.kind == POINT and degree(n) >= 3:
            return REGION_BRANCH
        return None

    attached: List[List[Tuple[int, str]]] = [[] for _ in raw]
    extra: List[Tuple[float, int, str]] = []
    for p, n in nodes_at:
        kind = node_kind(n)
        if kind is None:
            continue
        hit = next((i for i, r in enumerate(raw) if r[0] - EVENT_TOL_MM <= p <= r[1] + EVENT_TOL_MM), None)
        if hit is None:
            extra.append((p, n, kind))
        else:
            attached[hit].append((n, kind))
    regions_raw = [(r[0], r[1], att, r[2]) for r, att in zip(raw, attached)]
    regions_raw += [(p, p, [(n, kind)], set()) for p, n, kind in extra]
    regions_raw.sort(key=lambda r: (r[0], r[1]))
    def node_item(n: int) -> Tuple[str, ...]:
        node = graph.nodes[n]
        if node.kind in (PAD, VIA):
            return (node.item,)
        return tuple(sorted({e.item for e in graph.incident(n) if e.kind in TRACK_KINDS
                             and e.id not in path_edges and e.id not in redundant}))

    regions: List[Region] = []
    for a, b, att, items in regions_raw:
        kinds: List[str] = []
        for _, kind in att:
            if not kinds or kinds[-1] != kind:
                kinds.append(kind)
        nodes_t = tuple(n for n, _ in att)
        if not kinds:
            kinds = [REGION_COPPER]
            what = ", ".join(sorted(items))
            issues.append(SectionIssue(COPPER_CONTACT, f"copper of {net} ({what}) touches "
                                       f"the line from {a:.6f} to {b:.6f} mm along the path where the "
                                       "topology has no junction: a region of its own", None,
                                       tuple(sorted(items))))
        regions.append(Region(tuple(kinds), nodes_t, tuple(node_item(n) for n in nodes_t),
                              tuple(sorted(items)), a, b))

    # ---- line parts and their runs
    slivers: Dict[int, int] = {}            # id(cut) -> its chords dropped (< MIN_CHORD_MM)

    def make_cut(pw: _PieceWalk, ivs: _Ivs) -> Cut:
        w2 = pw.edge.width_mm / 2.0
        signal = CutCopper(ROLE_SIGNAL, net, pw.layer.name, -w2, w2, pw.layer.z_bottom_mm, pw.layer.z_top_mm)
        cop = _cut_copper(shared, ivs, role)
        cut = Cut(signal, cop, bands, (pw.lo, pw.hi), masks)
        slivers[id(cut)] = sum(len(v) for v in ivs.values()) - len(cop)
        return cut

    for pw in walked:
        cur = 0.0
        parts = []
        for s0, s1, _ in pw.touch:
            if s0 - cur > EVENT_TOL_MM:
                parts.append((cur, s0))
            cur = max(cur, s1)
        if pw.L - cur > EVENT_TOL_MM:
            parts.append((cur, pw.L))
        if not parts:
            continue
        w2 = pw.edge.width_mm / 2.0
        crits = sorted({pw.lo, -w2, 0.0, w2, pw.hi})
        others = copper.others_near(pw.frame.bbox())
        for s0, s1 in parts:
            check_cancelled(cancelled)
            if over is None:
                pw.runs.extend(_runs_along(pw.frame, others, crits, s0, s1, notes,
                                           lambda ivs, pw=pw: make_cut(pw, ivs), cancelled))
                continue
            some: List[_Run] = []
            for a, b in over:
                a, b = max(a - pw.offset, s0), min(b - pw.offset, s1)
                if b > a:
                    some += _runs_over(pw.frame, others, crits, s0, s1, a, b, notes,
                                       lambda ivs, pw=pw: make_cut(pw, ivs), cancelled)
            pw.runs.extend(_joined(some))

    # ---- sections
    def region_at(p: float, at_end: bool) -> Optional[Region]:
        for r in regions:
            if abs((r.end_mm if at_end else r.start_mm) - p) <= EVENT_TOL_MM:
                return r
        return None

    def boundary(p: float, pw: _PieceWalk, s: float, at_start: bool, run: _Run) -> Boundary:
        r = region_at(p, at_end=at_start)
        if r is not None:
            node = (r.nodes[-1] if at_start else r.nodes[0]) if r.nodes else None
            kind = r.kinds[-1] if at_start else r.kinds[0]
            return Boundary(kind, p, node, detail=", ".join(r.items))
        if abs(s) <= EVENT_TOL_MM or abs(s - pw.L) <= EVENT_TOL_MM:
            n = pw.a if abs(s) <= EVENT_TOL_MM else pw.b
            if degree(n) <= 1:
                return Boundary(OPEN_END, p, n)
            return Boundary(JOINT, p, n, detail=_joint_detail(walks, pw, at_start))
        return Boundary(CUT, p, None, run.start_nets)

    pending: List[dict] = []
    for pw in walks:
        for idx, run in enumerate(pw.runs):
            start_p, end_p = pw.offset + run.s0, pw.offset + run.s1
            nxt = pw.runs[idx + 1] if idx + 1 < len(pw.runs) else None
            start = boundary(start_p, pw, run.s0, True, run)
            end_b = (Boundary(CUT, end_p, None, nxt.start_nets) if nxt is not None and abs(nxt.s0 - run.s1)
                     <= EVENT_TOL_MM else boundary(end_p, pw, run.s1, False, run))
            pending.append(dict(pw=pw, run=run, start=start, end=end_b,
                                pieces=[Piece(pw.edge.id, pw.edge.kind, pw.edge.item, run.s0, run.s1)],
                                cut=run.cut, cut_start=run.cut_start, cut_end=run.cut_end,
                                uniform=run.uniform,
                                a=start_p, b=end_p))
    merged: List[dict] = []
    for sec in pending:
        prev = merged[-1] if merged else None
        if (prev is not None and prev["end"].kind == JOINT and sec["start"].kind == JOINT
                and abs(prev["b"] - sec["a"]) <= EVENT_TOL_MM and prev["uniform"] and sec["uniform"]
                and prev["cut"].key == sec["cut"].key):
            prev["pieces"] += sec["pieces"]
            prev["end"], prev["b"] = sec["end"], sec["b"]
            continue
        merged.append(sec)
    sections = []
    for i, m in enumerate(merged):
        pw = m["pw"]
        own_refs = tuple(sorted({(c.net, c.layer) for c in m["cut"].copper if listed(c)}))
        sections.append(Section(i, m["a"], m["b"], pw.layer.name, pw.layer.id, pw.edge.width_mm,
                                tuple(m["pieces"]), m["start"], m["end"], m["uniform"], m["cut"],
                                m["cut_start"], m["cut_end"], own_refs))
    cuts_out = {id(c): c for x in sections for c in (x.cut_start, x.cut, x.cut_end)}
    n_slivers = sum(slivers[k] for k in cuts_out)
    n_sliver_cuts = sum(1 for k in cuts_out if slivers[k])

    # ---- per-section issues
    if over is None:
        _section_issues(sections, walks, graph, copper, cluster, net, ref_map, issues, redundant)

    assumptions = list(_ASSUMPTIONS)
    assumptions.append(_window_assumption(window_mm, windows))
    assumptions.append("Reference nets as given (confirmed by the user, never classified here), per copper "
                       "layer: " + "; ".join(f"{k} {', '.join(v) or 'none'}" for k, v in ref_map.items())
                       + ("" if refs else " (none, so every section has no reference)"))
    assumptions.append("A net confirmed as a reference on any layer is reference copper (0 V) wherever its "
                       "copper lies in a cut, a net being one conductor (never part reference, part matrix "
                       "conductor); only copper on a layer that lists it (a barrel: a layer it spans) counts "
                       "as the section's reference (Section.references) and decides its no_reference verdict")
    assumptions.append(f"{n_slivers} copper chord{'' if n_slivers == 1 else 's'} shorter than "
                       f"{MIN_CHORD_MM:g} mm dropped from the cuts ({n_sliver_cuts} cut"
                       f"{'' if n_sliver_cuts == 1 else 's'}): slivers left by rounding where a circle (a "
                       "disc, a barrel, a round end) is tangent to the cut, which the cross-section mesher "
                       "cannot mesh")
    short = [x for x in sections if x.length_mm < SHORT_SECTION_MM]
    short_mm = math.fsum(x.length_mm for x in short)
    assumptions.append(f"{len(short)} section{'' if len(short) == 1 else 's'} shorter than "
                       f"{SHORT_SECTION_MM:g} mm, {short_mm:.6f} mm in all: kept exact, not merged "
                       "(lumping sections shorter than v·h is the IR builder's, Task 2.1)")
    assumptions.extend(stackup.assumptions)
    warnings.extend(notes)
    return ChannelSections(net, path, ref_map, tuple(sections), tuple(regions), tuple(issues),
                           tuple(assumptions), tuple(warnings), windows)


def _window_assumption(window_mm: Optional[float], windows: Mapping[str, float]) -> str:
    """The assumption naming the coupling window (the one entry of a result's assumptions that
    differs between a window given and the same windows by default)."""
    if window_mm is not None:
        how = f"{window_mm:g} mm each side (given)"
    else:
        how = (f"{DEFAULT_WINDOW_H_FACTOR:g} x the height of the dielectric between the signal's layer and "
               "its nearest copper layer (Task 0.3b: an open line needs about 30·h of clearance): "
               + ", ".join(f"{k} {v:g} mm" for k, v in windows.items()))
    return ("Coupling window: " + how
            + "; the extractor (Task 1.5) grows it per section per spec A9 and reports the window used")


def _reference_map(snap: BoardSnapshot, reference_nets: ReferenceNets) -> Dict[str, Tuple[str, ...]]:
    """``reference_nets`` per copper layer name (every layer of the stackup, top to bottom)."""
    cu = sorted(snap.stackup.copper, key=lambda c: c.index)
    if isinstance(reference_nets, Mapping):
        by_name = {c.name: c.name for c in cu}
        by_id = {c.id: c.name for c in cu}
        out: Dict[str, Tuple[str, ...]] = {c.name: () for c in cu}
        for key, nets in reference_nets.items():
            name = by_id.get(key) if isinstance(key, int) else by_name.get(key)
            if name is None:
                raise SectionsError(f"reference nets given for copper layer {key!r}, which is not in the "
                                    "board's stackup")
            if isinstance(nets, str):
                raise SectionsError(f"reference nets of {name} must be a list of net names, not {nets!r}")
            out[name] = tuple(dict.fromkeys(out[name] + tuple(nets)))
        return out
    if isinstance(reference_nets, str):
        raise SectionsError(f"reference_nets must be a list of net names, not {reference_nets!r}")
    flat = tuple(dict.fromkeys(reference_nets))
    return {c.name: flat for c in cu}


def _redundant(graph: NetGraph, path_edges: Set[int], nonpath: Sequence[Edge]) -> Set[int]:
    """Track pieces not on the path whose copper lies wholly on the path's own track copper on
    their layer (e.g. a collinear partial overlap left by re-routing): redundant copper, the
    line itself. Polygons (64-gon caps, chords every π/64 on arcs), within 1 nm."""
    by_layer: Dict[int, List[Polygon]] = {}
    for e in graph.edges:
        if e.id in path_edges:
            by_layer.setdefault(e.layer_id, []).append(_edge_polygon(e))
    union = {k: shapely.union_all(v).buffer(GRID_MM) for k, v in by_layer.items()}
    return {e.id for e in nonpath if e.layer_id in union and union[e.layer_id].covers(_edge_polygon(e))}


def _joint_detail(walks: List[_PieceWalk], pw: _PieceWalk, at_start: bool) -> str:
    other_k = pw.k - 1 if at_start else pw.k + 1
    if not 0 <= other_k < len(walks):
        return ""
    a, b = (walks[other_k], pw) if at_start else (pw, walks[other_k])
    out = []
    if abs(a.edge.width_mm - b.edge.width_mm) > EVENT_TOL_MM:
        out.append(f"width {a.edge.width_mm:g} -> {b.edge.width_mm:g} mm")
    if a.edge.kind != b.edge.kind:
        out.append(f"{a.edge.kind} -> {b.edge.kind}")
    return "; ".join(out) or "the cut changes"


def _section_issues(sections, walks, graph: NetGraph, copper: _Copper, cluster,
                    net: str, ref_map: Dict[str, Tuple[str, ...]], issues: List[SectionIssue],
                    redundant: Set[int]):
    by_edge = {pw.edge.id: pw for pw in walks}
    # same-net copper as polygons: every track piece of the net, its pads, vias and zones
    own_items: List[Tuple[str, str, Polygon]] = []      # (key, label, polygon)
    for e in graph.edges:
        if e.kind in TRACK_KINDS and e.id not in redundant:
            own_items.append((f"edge:{e.id}", e.item, _edge_polygon(e)))
    for i, shapes in copper.own_pad.items():
        polys = [s.geom for s in shapes if isinstance(s, _PolyShape)]
        if polys:
            own_items.append((f"pad:{i}", copper.snap.pads[i].id, shapely.union_all(polys)))
    for i, shapes in copper.own_via.items():
        r = max((s.r for s in shapes if isinstance(s, _DiscShape)), default=0.0)
        if r > 0:
            v = copper.snap.vias[i]
            own_items.append((f"via:{i}", v.id or f"via#{i}", Point(v.position).buffer(r, quad_segs=16)))
    for j, sh in enumerate(copper.own_zones):
        own_items.append((f"zone:{sh.item}:{j}", sh.item, sh.geom))
    pad_index = {p.id: i for i, p in enumerate(copper.snap.pads)}
    via_index = {(v.id or f"via#{i}"): i for i, v in enumerate(copper.snap.vias)}

    def reach(n: int) -> float:
        """How far a forward-going or square-on piece's copper reaches back past node n."""
        widest = max((e.width_mm for e in graph.incident(n) if e.kind in TRACK_KINDS), default=0.0)
        return widest / 2 + GRID_MM

    for s in sections:
        skip: Set[str] = set()
        near: Set[str] = set()          # pieces at the section's end nodes: tested past their reach
        window, trimmed = [], []
        touched: Set[str] = set()
        own = {f"edge:{p.edge}" for p in s.pieces}
        for k, p in enumerate(s.pieces):
            pw = by_edge[p.edge]
            for n in (pw.a, pw.b):
                for m in cluster(n):
                    node = graph.nodes[m]
                    if node.kind == PAD and node.item in pad_index:
                        skip.add(f"pad:{pad_index[node.item]}")
                    elif node.kind == VIA and node.item in via_index:
                        skip.add(f"via:{via_index[node.item]}")
            for _, _, items in pw.touch:
                touched |= items
            window.append(pw.frame.window_polygon(p.start_mm, p.end_mm))
            t0, t1 = p.start_mm, p.end_mm
            if k == 0:
                near |= {f"edge:{e.id}" for e in graph.incident(pw.a)}
                t0 = max(t0, reach(pw.a))
            if k == len(s.pieces) - 1:
                near |= {f"edge:{e.id}" for e in graph.incident(pw.b)}
                t1 = min(t1, pw.L - reach(pw.b))
            if t1 - t0 > EVENT_TOL_MM:
                trimmed.append(pw.frame.window_polygon(t0, t1))
        skip |= own
        area = shapely.union_all(window)
        area_near = shapely.union_all(trimmed) if trimmed else Polygon()

        found = sorted({label for key, label, poly in own_items
                        if key not in skip and label not in touched
                        and (area_near if key in near else area).intersection(poly).area > 1e-9})
        if found:
            where = f"section {s.index} ({s.start_mm:.6f} to {s.end_mm:.6f} mm)"
            issues.append(SectionIssue(SELF_COUPLING, f"{where}: "
                                       f"copper of its own net {net} lies in its coupling window and is not "
                                       f"in its cut (its coupling is not modelled): {', '.join(found)}",
                                       s.index, tuple(found)))
        cut, sig = s.cut, s.cut.signal
        touching = sorted({c.net for c in cut.copper
                           if c.z0_mm < sig.z1_mm + TOUCH_MM and c.z1_mm > sig.z0_mm - TOUCH_MM
                           and c.u0_mm < sig.u1_mm + TOUCH_MM and c.u1_mm > sig.u0_mm - TOUCH_MM})
        if touching:
            nets = ", ".join(touching)
            issues.append(SectionIssue(TOUCHING, f"section {s.index}: copper of {nets} touches or "
                                       f"overlaps the line (closer than {TOUCH_MM:g} mm: a short?) in its "
                                       "cut", s.index, tuple(touching)))
        cut_off = sorted({c.net for c in cut.clipped() if c.role == ROLE_NEIGHBOUR})
        if cut_off:
            nets = ", ".join(cut_off)
            issues.append(SectionIssue(WINDOW_EDGE, f"section {s.index}: copper of {nets} (not a "
                                       "reference) reaches the coupling window's edge and is cut there: "
                                       "its cut is not yet solver input (grow the window, Task 1.5, or "
                                       "confirm the net as a reference)", s.index, tuple(cut_off)))
        floating = [c for c in cut.copper if c.role == ROLE_FLOATING]
        if floating:
            issues.append(SectionIssue(FLOATING, f"section {s.index}: net-less (floating) copper in its "
                                       "cut (the extractor solves it as a charge-neutral conductor, Task "
                                       "1.5)",
                                       s.index, ()))
        if s.no_reference:
            where = f"section {s.index} ({s.start_mm:.6f} to {s.end_mm:.6f} mm, "
            given = "; ".join(f"{k} {', '.join(v)}" for k, v in ref_map.items() if v) or "none given"
            other = sorted({f"{c.net} on {c.layer or 'a barrel'}" for c in cut.copper
                            if c.role == ROLE_REFERENCE})
            extra = (f" (reference copper of a net confirmed on other layers only, at 0 V in the cut: "
                     f"{', '.join(other)})" if other else "")
            issues.append(SectionIssue(NO_REFERENCE, where +
                                       f"{s.layer}): no copper of a net confirmed as a reference on its "
                                       f"layer ({given}) in its cut: no reference" + extra,
                                       s.index, ()))


_ASSUMPTIONS = (
    "Cut: the line through a point of the track's centre-line perpendicular to it (on an arc the radial "
    "line), within the coupling window; every other net's copper on it is a rectangle over its layer's "
    "copper thickness (round track ends, arcs, vias and pads exact; zones as filled); a via's or plated "
    "pad's hole is a solid barrel of the drill's width between its outer copper layers; the line itself "
    "is a rectangle in the cut (the extractor, Task 1.5, applies its etch model to every layer chord).",
    "Copper of the line's own net is never in a cut; where it lies in a section's coupling window it is "
    "listed as self_coupling (its coupling not modelled); pieces meeting at the section's end nodes only "
    "where they reach back past half the widest piece there (a folded-back stub or hairpin). Net-less "
    "copper is floating (listed; the extractor, Task 1.5, solves it as charge-neutral conductors). "
    "Neighbour copper reaching the window's edge is cut there and listed (window_edge): the extractor "
    "grows the window or, at its maximum, holds that copper at 0 V. Same-net track lying wholly on the "
    "path's own copper is redundant "
    "(the line itself).",
    "Regions: the track's slice (its own width across the centre-line, on every copper layer) over copper "
    "of its own net (pads, vias, zones and tracks not on the path on its layer; the end nodes' pads and "
    "vias on every layer) belongs to that pad, via or branch, not to a line (returned as regions with "
    "their items and lengths: Tasks 1.6a/b take them from here): the line starts where the "
    "track's copper leaves that copper, measured on the slice (exact). Task 1.2 counts a track over a "
    "pad up to its contact stretch (centre-line within w/2 of the copper), up to w/2 further.",
    "Events: per net and layer, copper intervals appearing, vanishing, splitting, merging or reaching "
    "the window's edge; outlines crossing the track's centre-line or copper edges; the cut starting or "
    "stopping to vary, or jumping. A section whose cut varies (copper not parallel to the line) is "
    "marked not uniform (uniform False) and carries its cut at both ends (the one-sided limits from "
    "inside it) and at its midpoint along the centre-line; no bound is set here: Task 1.5 turns the "
    "end-to-middle difference into an error estimate and subdivides until it meets its target.",
    "Clearance holes: the line over a reference plane's clearance hole (antipad) is line, its sections "
    "real cuts with a hole in the reference; Task 1.6b's via model must count only the via's own pad, "
    "barrel and antipad capacitance, not the line over the hole.",
    "Bends and arcs: a plain joint (a bend, a track-to-arc joint) where the cut is unchanged is not a "
    "section boundary: consecutive uniform sections with the same cut meeting there are one section. "
    "Spec A1 lists arcs among the events; read with spec A2, an arc's ends are events only where the cut "
    "changes: lengths along the centre-line, arcs radius x angle, no excess capacitance at a bend or a "
    "track-to-arc joint.",
    "Dielectric bands from the SI stackup at the board's copper z; an inner copper layer's thickness split "
    "at its mid-plane between the dielectrics above and below; outer copper in air. The solder mask is not "
    "a band (Task 1.5's conformal mask); its thickness and epsilon_r are carried in the cut and its key.",
    "Key: SHA-256 of the cut in its own frame (no position or item id), lengths quantized to the 1 nm "
    "noding grid, materials to 12 significant digits, the smaller of the form and its mirror image "
    "(u -> -u) so that a reversed walk has the same keys.",
)


# ====================================================================== for the discontinuities (Task 1.6b)

def cut_point_mm(edge: Edge, forward: bool, s_mm: float, u_mm: float = 0.0) -> XY:
    """The board point (mm) at cut coordinates on a track or arc piece walked ``forward`` (from
    ``edge.a`` to ``edge.b``) or back: ``s_mm`` along its centre-line from the walk's start,
    ``u_mm`` across it, positive to the left of the walk (the cuts' own frame, module
    docstring). Task 1.6b maps a cut's copper intervals back onto the board with it."""
    frame, _ = _frame(edge, forward, abs(u_mm) + 1.0)
    p, n = frame.line(s_mm)
    return (float(p[0] + u_mm * n[0]), float(p[1] + u_mm * n[1]))


def dielectric_bands(board: Union[Board, BoardSnapshot], stackup: SiStackup) -> Tuple[DielectricBand, ...]:
    """The dielectric bands every cut of ``board`` carries (module docstring "The cut": each
    dielectric between its copper layers at the board's z, an inner copper layer split at its
    mid-plane, outer copper in air). Raises :class:`SectionsError` as :func:`channel_sections`
    does; the stackup's warnings are :func:`channel_sections`'s to report."""
    snap = board.snapshot if isinstance(board, Board) else board
    return _bands(snap, stackup, [])


# ====================================================================== cuts anywhere (Task 1.5)

def _ordered_ends(sections: Sequence[Section]) -> Tuple[List[float], List[float], bool]:
    """The sections' starts and ends, and whether both are in order (then they can be bisected)."""
    starts, ends = [t.start_mm for t in sections], [t.end_mm for t in sections]
    return starts, ends, (all(x <= y for x, y in zip(starts, starts[1:]))
                          and all(x <= y for x, y in zip(ends, ends[1:])))


class PathCutter:
    """The cut of one channel path at any position along its line and with any coupling window, for
    the extractor's window growth (spec A9) and its subdivision of non-uniform sections (Task 1.5).

    A cut here is the cut :func:`channel_sections` makes at the same position with the same window
    (same roles, bands, masks, chord filter, hence the same key): the board's copper is clipped to
    the path's corridor at that window, the piece's frame is taken at that window, and the chords
    are evaluated at the position (or, with ``toward_mm``, as the one-sided limit from that side).
    ``sections(window_mm)`` is :func:`channel_sections` at that window (kept per window). The inputs
    are those of :func:`channel_sections`, which validates them.

    What is computed once and shared (each the same values as computed afresh): the copper clipped
    to a corridor, between the walks and the cuts at the windows that give the same corridor; the
    walk of two windows that give every piece the same window (a window equal to every piece's
    default and the default), the results differing only in their window assumption; every cut
    asked (by position, window and toward), :meth:`cuts` evaluating those not yet kept in batches
    per piece and window. Equal copper of all these cuts is one object (:func:`_cut_copper`).

    ``cancelled()`` (optional) is asked by every walk (:func:`channel_sections`) and before each
    batch of :meth:`cuts`; True raises :class:`~coppernicus.engine.solve.Cancelled`. ``store`` (optional, a
    :class:`~coppernicus.engine.si.walk_store.WalkStore`): the walks are read from it, and kept in it."""

    def __init__(self, board: Union[Board, BoardSnapshot], graph: NetGraph, path: Path,
                 reference_nets: ReferenceNets, stackup: SiStackup, cancelled: Cancel = None, *,
                 store: Any = None):
        self.store = store
        snap = board.snapshot if isinstance(board, Board) else board
        self._over: Optional[Spans] = None              # the spans of a cutter made by over()
        self._over_walks: Dict[Optional[float], List[tuple]] = {}      # window -> (spans, sections, ends)
        self._board, self._snap, self._graph, self._path = board, snap, graph, path
        self._reference_input, self._stackup = reference_nets, stackup
        self.cancelled = cancelled
        self._coppers: Dict[tuple, _Copper] = {}         # by corridor (_corridor_key), walks' and cuts'
        self._shared: _Shared = {}                       # the cuts' copper objects (_cut_copper)
        self._default = self._walk(None)                 # validates
        self._sections: Dict[Optional[float], ChannelSections] = {None: self._default}
        self.net = graph.net
        self.reference_nets = dict(self._default.reference_nets)
        self._refs = tuple(dict.fromkeys(n for nets in self.reference_nets.values() for n in nets))
        warnings: List[str] = []
        self._bands = _bands(snap, stackup, warnings)
        self._masks = _masks(stackup)
        self._cu = sorted(snap.stackup.copper, key=lambda c: c.index)
        self._layers = {c.id: c for c in self._cu}
        self._pieces: List[Tuple[Edge, bool, float]] = []     # (edge, forward, path position of its start)
        offset = 0.0
        for st in path.steps:
            if st.edge.kind in TRACK_KINDS:
                self._pieces.append((st.edge, st.forward, offset))
                offset += st.edge.length_mm
        self._walks: Dict[Tuple[float, ...], ChannelSections] = {self._piece_windows(None): self._default}
        self._frames: Dict[Tuple[int, Optional[float]], tuple] = {}
        self._cuts: Dict[Tuple[float, Optional[float], Optional[float]], Cut] = {}
        self._bounds: Dict[Optional[float], Tuple[List[float], List[float], bool]] = {}
        self._rims: Optional[Tuple[ViaRim, ...]] = None

    @property
    def via_rims(self) -> Tuple["ViaRim", ...]:
        """Where the plane next to the line is open for a via's clearance hole (:class:`ViaRim`), in path
        order; found when first asked."""
        if self._rims is None:
            self._rims = _via_rims(self)
        return self._rims

    @property
    def default(self) -> ChannelSections:
        """The sections at the default window (:func:`channel_sections` with no window given)."""
        return self._default

    def made_from(self, board, graph: NetGraph, path: Path, reference_nets: ReferenceNets,
                  stackup: SiStackup) -> bool:
        """Whether this cutter was made from these very inputs (the same objects: no comparison of
        their contents), so that its walks and cuts are theirs."""
        return (self._board is board and self._graph is graph and self._path is path
                and self._reference_input is reference_nets and self._stackup is stackup)

    def sections(self, window_mm: Optional[float] = None) -> ChannelSections:
        """:func:`channel_sections` of the path at ``window_mm`` (None: the default), kept per window;
        the walk shared with a window that gives every piece the same window (class docstring)."""
        if window_mm not in self._sections:
            key = self._piece_windows(window_mm)
            # an invalid window is never shared: _channel_sections refuses it (a path of no pieces too)
            walk = self._walks.get(key) if window_mm is None or window_mm > 0 else None
            if walk is None:
                walk = self._walks[key] = self._walk(window_mm)
                self._sections[window_mm] = walk
            else:       # the same walk; only the window assumption says how the window was set
                assumptions = list(walk.assumptions)
                assumptions[len(_ASSUMPTIONS)] = _window_assumption(window_mm, walk.window_mm)
                self._sections[window_mm] = replace(walk, assumptions=tuple(assumptions),
                                                    reference_nets=dict(walk.reference_nets),
                                                    window_mm=dict(walk.window_mm))
        return self._sections[window_mm]

    def sections_over(self, window_mm: Optional[float], a: float, b: float) -> Sequence[Section]:
        """The sections of :meth:`sections` at ``window_mm`` that may overlap the path positions
        [a, b], in walk order: every one that overlaps it by more than 0 (and none that ends by a or
        starts from b), found by bisection on their ends; all of them if the walk's ends were not in
        order. A cutter made by :meth:`over` walks its spans alone when [a, b] lies in one (a section that
        goes on past what was walked may then end early, outside it)."""
        walked = self._walked_over(window_mm, a, b)
        if walked is not None:
            secs, (starts, ends, ordered) = walked
        else:
            secs = self.sections(window_mm).sections
            if window_mm not in self._bounds:
                self._bounds[window_mm] = _ordered_ends(secs)
            starts, ends, ordered = self._bounds[window_mm]
        if not ordered:
            return secs
        return secs[bisect.bisect_right(ends, a):bisect.bisect_left(starts, b)]

    def over(self, spans: Spans) -> "PathCutter":
        """This cutter for work on ``spans`` of the path alone (start, end, mm; in order, apart): the same
        sections and cuts, but :meth:`sections_over` inside a span walks a wider window over that span only,
        or over what :meth:`walk_ahead` named, never the whole path. What it takes stays its own (this
        cutter keeps its default walk and no more), so ``over(())`` is a cutter whose other windows go with
        it."""
        out = copy.copy(self)
        out._over = tuple((float(a), float(b)) for a, b in spans)
        out._over_walks = {}
        out._sections, out._walks, out._bounds = dict(self._sections), dict(self._walks), dict(self._bounds)
        out._coppers, out._frames, out._cuts = dict(self._coppers), dict(self._frames), dict(self._cuts)
        out._shared = {}
        return out

    def walk_ahead(self, window_mm: Optional[float], spans: Spans) -> None:
        """Walk ``spans`` (in order) at ``window_mm`` together, before :meth:`sections_over` asks for each:
        for a cutter made by :meth:`over`, those inside its spans not walked yet; else nothing (the whole path
        is walked once, when asked)."""
        if self._over is None or self._whole_walk(window_mm):
            return
        todo: List[Tuple[float, float]] = []
        for a, b in spans:
            if not any(p <= a and b <= q for p, q in self._over) or self._over_walk(window_mm, a, b):
                continue
            if todo and a - todo[-1][1] <= EVENT_TOL_MM:
                todo[-1] = (todo[-1][0], max(b, todo[-1][1]))
            else:
                todo.append((a, b))
        if todo:
            secs = self._walk(window_mm, todo).sections
            self._over_walks.setdefault(window_mm, []).append((tuple(todo), secs, _ordered_ends(secs)))

    def _walk(self, window_mm: Optional[float], over: Optional[Spans] = None) -> ChannelSections:
        """:func:`channel_sections` at ``window_mm`` (over the stretches ``over``), from the store if any."""
        def walked() -> ChannelSections:
            return _channel_sections(self._board, self._graph, self._path, self._reference_input,
                                     self._stackup, window_mm, self._coppers, self.cancelled, self._shared,
                                     over)
        if self.store is None:
            return walked()
        check_cancelled(self.cancelled)
        return self.store.walk(walked, self._snap, self._graph, self._path, self._reference_input,
                               self._stackup, window_mm, over, self._shared)

    def _whole_walk(self, window_mm: Optional[float]) -> bool:
        return window_mm in self._sections or self._piece_windows(window_mm) in self._walks

    def _over_walk(self, window_mm: Optional[float], a: float, b: float) -> Optional[tuple]:
        return next((w for w in self._over_walks.get(window_mm, ())
                     if any(p <= a and b <= q for p, q in w[0])), None)

    def _walked_over(self, window_mm: Optional[float], a: float, b: float) -> Optional[tuple]:
        """The sections walked over spans that hold [a, b] and their :func:`_ordered_ends`; None: the whole
        path's walk is the one to take."""
        if self._over is None or self._whole_walk(window_mm):
            return None
        span = next(((p, q) for p, q in self._over if p <= a and b <= q), None)
        if span is None:
            return None
        if self._over_walk(window_mm, a, b) is None:
            self.walk_ahead(window_mm, [span])
        got = self._over_walk(window_mm, a, b)
        return None if got is None else got[1:]

    def _piece_windows(self, window_mm: Optional[float]) -> Tuple[float, ...]:
        """Each piece's window at ``window_mm``: what a walk depends on the window through."""
        return tuple(self._window(e, window_mm) for e, _, _ in self._pieces)

    def layer_window_mm(self, layer_id: int) -> float:
        """The default coupling window of a line on ``layer_id`` (:func:`default_window_mm`)."""
        return default_window_mm(self._snap, layer_id)

    def layer_gaps_mm(self, layer_id: int) -> Tuple[float, ...]:
        """The dielectric gaps (mm) between copper layer ``layer_id`` and the copper layers next to it."""
        z = sorted((c.z_bottom_mm, c.z_top_mm, c.id) for c in self._snap.stackup.copper)
        i = next(n for n, c in enumerate(z) if c[2] == layer_id)
        return tuple(b[0] - a[1] for a, b in zip(z, z[1:]) if z[i] in (a, b))

    def layer(self, layer_id: int):
        """The board stackup's copper layer ``layer_id`` (name, z)."""
        return self._layers[layer_id]

    def _window(self, e: Edge, window_mm: Optional[float]) -> float:
        return window_mm if window_mm is not None else default_window_mm(self._snap, e.layer_id)

    def _copper_at(self, window_mm: Optional[float]) -> _Copper:
        pieces = []
        for e, forward, _ in self._pieces:
            _, (lo, hi) = _frame(e, forward, self._window(e, window_mm))
            pieces.append((e, lo, hi))
        return _corridor_copper(self._snap, self.net, pieces, self._coppers)

    def _piece(self, k: int, window_mm: Optional[float]):
        if (k, window_mm) not in self._frames:
            e, forward, _ = self._pieces[k]
            w = self._window(e, window_mm)
            if not w > e.width_mm / 2.0 + EVENT_TOL_MM:
                raise SectionsError(f"the coupling window ({w:g} mm each side) must be wider than half "
                                    f"the track ({e.item}: {e.width_mm:g} mm)")
            frame, (lo, hi) = _frame(e, forward, w)
            shapes = self._copper_at(window_mm).others_near(frame.bbox())
            tree = STRtree([shapely.box(*sh.bbox) for sh in shapes]) if len(shapes) > 4 else None
            self._frames[(k, window_mm)] = (frame, lo, hi, shapes, tree)
        return self._frames[(k, window_mm)]

    @property
    def track_pieces(self) -> Tuple[Tuple[Edge, bool, float], ...]:
        """The path's track and arc pieces in walk order: (edge, walked from ``edge.a``, the path position of
        its start, mm)."""
        return tuple(self._pieces)

    def position_of(self, xy_mm: XY, layer_id: Optional[int] = None) -> Optional[Tuple[float, float]]:
        """The path position (mm) of the centre-line point nearest the board point ``xy_mm``, and how far that
        point is (mm), over the pieces on ``layer_id`` (None: every layer). The first of equally near ones;
        None when no piece is on that layer. The inverse of :func:`cut_point_mm` at ``u_mm`` = 0."""
        best: Optional[Tuple[float, float]] = None
        q = np.array([xy_mm], dtype=float)
        for e, forward, off in self._pieces:
            if layer_id is not None and e.layer_id != layer_id:
                continue
            frame, _ = _frame(e, forward, 1.0)
            along = float(frame.params(q)[0][0])
            if isinstance(frame, _Straight):
                along = min(max(along, 0.0), frame.L)
            elif along > frame.L:               # off the arc: its nearer end
                along = min((0.0, frame.L), key=lambda x: math.dist(frame.line(x)[0], xy_mm))
            d = math.dist(frame.line(along)[0], xy_mm)
            if best is None or d < best[1] - EVENT_TOL_MM:
                best = (off + along, d)
        return best

    def locate(self, path_mm: float, toward_mm: Optional[float] = None) -> Tuple[int, float]:
        """The piece (index in walk order) and the position along it of the path position ``path_mm``;
        at a joint, the earlier piece when ``toward_mm`` lies before ``path_mm``, else the later one."""
        hits = [k for k, (e, _, off) in enumerate(self._pieces)
                if off - EVENT_TOL_MM <= path_mm <= off + e.length_mm + EVENT_TOL_MM]
        if not hits:
            raise SectionsError(f"path position {path_mm:g} mm is not on the path's track")
        k = hits[0] if (toward_mm is not None and toward_mm < path_mm) else hits[-1]
        e, _, off = self._pieces[k]
        return k, min(max(path_mm - off, 0.0), e.length_mm)

    def cut(self, path_mm: float, window_mm: Optional[float] = None,
            toward_mm: Optional[float] = None) -> Cut:
        """The cut at path position ``path_mm`` with the coupling window ``window_mm`` (None: the
        default of the piece's layer); with ``toward_mm`` (the other end of a section), the one-sided
        limit from that side (the outlines' crossings at the position, inside/outside decided one step
        of min(EVENT_TOL_MM, distance / 4) toward it, as :func:`channel_sections` takes end cuts).
        Kept: asked again, the same object."""
        req = (path_mm, window_mm, toward_mm)
        got = self._cuts.get(req)
        if got is None:
            k, s, toward = self._request(path_mm, toward_mm)
            frame, lo, hi, shapes, tree = self._piece(k, window_mm)
            got = self._cuts[req] = self._cut_of(k, window_mm, _evaluate(frame, s, shapes, lo, hi, tree,
                                                                         toward=toward))
        return got

    def cuts(self, requests: Sequence[Tuple[float, Optional[float], Optional[float]]]) -> List[Cut]:
        """:meth:`cut` of each (path_mm, window_mm, toward_mm) of ``requests``, in order: the cuts not
        yet kept evaluated together, one batch per piece and window (:func:`_evaluate_many`, the
        same cuts as one at a time). A request that fails raises what :meth:`cut` raises, the first
        failing one in order, as taking them one at a time does (the cuts before it kept).
        ``cancelled()`` is asked first and before each batch."""
        check_cancelled(self.cancelled)
        if _BATCHED:
            try:
                self._cuts_together(requests)
            except Cancelled:
                raise
            except (ValueError, RuntimeError):      # the input errors: taken one at a time next, in order
                pass
        return [self.cut(*req) for req in requests]

    def _cuts_together(self, requests: Sequence[Tuple[float, Optional[float], Optional[float]]]) -> None:
        todo: Dict[Tuple[int, Optional[float]], List[Tuple[tuple, float, Optional[float]]]] = {}
        for req in dict.fromkeys(requests):
            if req not in self._cuts:
                k, s, toward = self._request(req[0], req[2])
                todo.setdefault((k, req[1]), []).append((req, s, toward))
        for (k, window_mm), items in todo.items():
            check_cancelled(self.cancelled)
            frame, lo, hi, shapes, tree = self._piece(k, window_mm)
            for i in range(0, len(items), _CUTS_BLOCK):
                block = items[i:i + _CUTS_BLOCK]
                found = _evaluate_many(frame, [s for _, s, _ in block], [t for _, _, t in block], shapes, lo,
                                       hi, tree)
                for (req, _, _), ivs in zip(block, found):
                    self._cuts[req] = self._cut_of(k, window_mm, ivs)

    def _request(self, path_mm: float, toward_mm: Optional[float]) -> Tuple[int, float, Optional[float]]:
        """The piece, the position along it and the probe's (one step toward ``toward_mm``, as
        channel_sections takes a section's end cuts; None without) of a cut at ``path_mm``."""
        k, s = self.locate(path_mm, toward_mm)
        toward = None
        if toward_mm is not None and toward_mm != path_mm:
            step = min(EVENT_TOL_MM, abs(toward_mm - path_mm) / 4)
            toward = s + step if toward_mm > path_mm else s - step
        return k, s, toward

    def _cut_of(self, k: int, window_mm: Optional[float], ivs: _Ivs) -> Cut:
        e = self._pieces[k][0]
        _, lo, hi, _, _ = self._piece(k, window_mm)
        layer = self._layers[e.layer_id]
        w2 = e.width_mm / 2.0
        signal = CutCopper(ROLE_SIGNAL, self.net, layer.name, -w2, w2, layer.z_bottom_mm, layer.z_top_mm)
        return Cut(signal, _cut_copper(self._shared, ivs, self._role), self._bands, (lo, hi), self._masks)

    def _role(self, net: str) -> str:
        if net == "":
            return ROLE_FLOATING
        return ROLE_REFERENCE if net in self._refs else ROLE_NEIGHBOUR

    def references(self, cut: Cut) -> Tuple[Tuple[str, str], ...]:
        """(net, layer) of the cut's copper that counts as the section's reference, as
        :attr:`Section.references`: a net confirmed on that copper's layer (a barrel: on a layer it
        spans)."""
        out = set()
        for c in cut.copper:
            if c.role != ROLE_REFERENCE:
                continue
            if c.layer:
                if c.net in self.reference_nets.get(c.layer, ()):
                    out.add((c.net, c.layer))
                continue
            spanned = [x.name for x in self._cu
                       if x.z_bottom_mm >= c.z0_mm - GRID_MM and x.z_top_mm <= c.z1_mm + GRID_MM]
            if any(c.net in self.reference_nets.get(x, ()) for x in spanned):
                out.add((c.net, c.layer))
        return tuple(sorted(out))


#: 0 V copper is the plane a line faces when it covers the line's width and, on each side, this many times its
#: distance from it: a track under the line is no plane.
PLANE_BESIDE = 1.0
_FACE_TOL_MM = 1e-6


def facing_height_mm(line: CutCopper, copper: Sequence[CutCopper], *, beside: float = PLANE_BESIDE,
                     members: Sequence[str] = ()) -> Optional[float]:
    """The distance (mm) from ``line`` to the nearest plane it faces in a cut, below or above: the nearest of
    ``copper`` (a cut's) that is neither net-less nor of a net of ``members`` and covers the line's width
    and ``beside`` times its distance on each side. None: no such copper."""
    best = None
    for c in copper:
        if c.role == ROLE_FLOATING or c.net in members:
            continue
        d = max(c.z0_mm - line.z1_mm, line.z0_mm - c.z1_mm)
        if d > 0.0 and (best is None or d < best) and c.u0_mm <= line.u0_mm - beside * d + _FACE_TOL_MM and (
                c.u1_mm >= line.u1_mm + beside * d - _FACE_TOL_MM):
            best = d
    return best


#: How far before an arc's centre the copper past it is read from (mm).
_BEFORE_MM = 1e-3


def _beyond_arc(cutter: PathCutter, at_mm: float, cut: Cut, layer_id: int, nets: Sequence[str]
                ) -> List[Tuple[float, float]]:
    """The copper of ``nets`` on ``layer_id`` past the inner edge of a tight arc's cut, which stops at the
    arc's centre (:data:`TIGHT_ARC`): (u0, u1) along the cut's line, straight on through the centre as far as
    the window looks, read from the board. Nothing for any other cut."""
    k, s = cutter.locate(at_mm)
    e = cutter.track_pieces[k][0]
    window = cutter.layer_window_mm(e.layer_id)
    if e.kind != ARC or e.center_mm is None or not e.radius_mm < window or not nets:
        return []
    p, n = cutter._piece(k, None)[0].line(s)
    c = np.array(e.center_mm, dtype=float)
    side = 1.0 if float((c - p) @ n) > 0 else -1.0
    copper = via_holes(cutter._snap).copper(layer_id, nets, shapely.box(
        *(c - e.radius_mm - window), *(c + e.radius_mm + window)))
    # From just before the centre: the cut's copper ends a rounding error short of it.
    found = shapely.intersection(LineString([c - side * _BEFORE_MM * n, p + side * window * n]), copper)
    out = []
    for g in shapely.get_parts(found):
        us = [float((np.asarray(q) - p) @ n) for q in g.coords]
        if len(us) > 1:
            out.append((min(us), max(us)))
    return out


def _covers(lo: float, hi: float, spans: Iterable[Tuple[float, float]], tol: float) -> bool:
    """Whether ``spans`` together cover [lo, hi], gaps of ``tol`` aside."""
    for a, b in sorted(spans):
        if a <= lo + tol:
            lo = max(lo, b)
    return lo >= hi - tol


def _faced_mm(cutter: PathCutter, at_mm: float, cut: Cut, members: Sequence[str] = ()) -> Optional[float]:
    """:func:`facing_height_mm` of the line of ``cut``, the cut at ``at_mm`` of the path, where the cut shows
    no plane because a tight arc's stops at its centre: the nearest plane of a confirmed reference net that
    the board has there, the line's width and one distance past it on each side."""
    line, best = cut.signal, None
    for net, name in cutter.references(cut):
        layer = next((q for q in cutter._cu if q.name == name), None)
        if layer is None or net in members:
            continue
        d = max(layer.z_bottom_mm - line.z1_mm, line.z0_mm - layer.z_top_mm)
        if d <= 0.0 or (best is not None and d >= best):
            continue
        beyond = _beyond_arc(cutter, at_mm, cut, layer.id, (net,))
        spans = [(c.u0_mm, c.u1_mm) for c in cut.copper if (c.net, c.layer) == (net, name)]
        if beyond and _covers(line.u0_mm - PLANE_BESIDE * d, line.u1_mm + PLANE_BESIDE * d, spans + beyond,
                              _FACE_TOL_MM):
            best = d
    return best


#: A section's end cuts are looked at this far inside it (mm), where a hole's edge moves by less than the next
#: one, which is what may stay open between a plane and its filled hole.
_RIM_INSET_MM, _RIM_TOL_MM = 1e-5, 5e-3


class ViaRim(NamedTuple):
    """A stretch of line (``start_mm`` to ``end_mm`` of its path) where the plane of a confirmed reference
    net on ``layer`` would be the one it faces, were it not open for the clearance hole of a via, or
    of a few grown together, of ``nets`` (:mod:`~coppernicus.engine.si.via_holes`); the line's own vias too.
    ``bare``: it faces no other plane of a confirmed reference net there. ``vias``: how many the hole has.
    Never longer than the hole is across."""
    start_mm: float
    end_mm: float
    nets: Tuple[str, ...]
    layer: str
    bare: bool
    vias: int = 1


def joined_holes(rims: Iterable[ViaRim]) -> str:
    """What is assumed where one of ``rims`` is over holes grown together, to end a text with; else empty."""
    return f"; {JOINED_HOLES}" if any(x.vias > 1 for x in rims) else ""


def _via_rims(cutter: PathCutter) -> Tuple[ViaRim, ...]:
    runs: List[Tuple[ViaHole, List[ViaRim]]] = []       # the stretches over one hole, one after the other
    for s in cutter.default.sections:
        gap = min(cutter.layer_gaps_mm(s.layer_id))
        open_ = []                      # (path position, cut, what it faces) with no plane next to it
        inset = min(_RIM_INSET_MM, 0.25 * (s.end_mm - s.start_mm))
        at_cut = ((s.start_mm + inset, s.cut_start), (s.end_mm - inset, s.cut_end),
                  (0.5 * (s.start_mm + s.end_mm), s.cut))
        for at, c in {id(c): (at, c) for at, c in at_cut}.values():
            sure = cutter.references(c)
            h = facing_height_mm(c.signal, [x for x in c.copper if (x.net, x.layer) in sure])
            h = _faced_mm(cutter, at, c) if h is None else h
            if h is None or h > gap * (1.0 + 1e-3):
                open_.append((at, c, h))
        hole = _hole_over(cutter, s, open_) if open_ else None
        if hole is None:
            continue
        x = ViaRim(s.start_mm, s.end_mm, hole.nets, cutter.layer(hole.layer_id).name,
                   any(h is None for _, _, h in open_), len(hole.items))
        if not runs or runs[-1][0][:4] != hole[:4] or x.start_mm - runs[-1][1][-1].end_mm > _FACE_TOL_MM:
            runs.append((hole, [x]))
        elif runs[-1][1][-1].bare == x.bare:
            runs[-1][1][-1] = runs[-1][1][-1]._replace(end_mm=x.end_mm)
        else:
            runs[-1][1].append(x)
    return tuple(x for hole, xs in runs if xs[-1].end_mm - xs[0].start_mm <= hole.extent_mm + GRID_MM
                 for x in xs)


def _hole_over(cutter: PathCutter, s: Section, open_: Sequence[tuple]) -> Optional[ViaHole]:
    """The one clearance hole that, filled, would give the line of ``s`` a nearer plane in each of
    ``open_``."""
    window, places = cutter.layer_window_mm(s.layer_id), []
    for at, c, h in open_:
        k, x = cutter.locate(at)
        p, n = cutter._piece(k, None)[0].line(x)
        places.append((LineString([p - window * n, p + window * n]), p, n, c, h, at))
    around = shapely.union_all([Point(p) for _, p, *_ in places])
    line = cutter.layer(s.layer_id)
    planes = sorted((max(q.z_bottom_mm - line.z_top_mm, line.z_bottom_mm - q.z_top_mm), q.id, q.name)
                    for q in cutter._cu if q.id != s.layer_id)
    for d, layer_id, name in planes:
        nets = cutter.reference_nets.get(name)
        if not nets or d >= window / 3:
            continue
        for hole in via_holes(cutter._snap).at(layer_id, nets, around, max(2 * d + s.width_mm, window / 6)):
            if all(_fills(hole, cutter, *place) for place in places):
                return hole
    return None


def _fills(hole: ViaHole, cutter: PathCutter, across: LineString, p, n, cut: Cut, h: Optional[float],
           at_mm: float) -> bool:
    """Whether the line of ``cut`` faces ``hole``'s plane once it is filled, nearer than what it faces
    (``h``)."""
    layer, line = cutter.layer(hole.layer_id), cut.signal
    d = max(layer.z_bottom_mm - line.z1_mm, line.z0_mm - layer.z_top_mm)
    if d <= 0.0 or (h is not None and h <= d * (1.0 + 1e-3)):
        return False
    spans = [(c.u0_mm, c.u1_mm) for c in cut.copper if c.layer == layer.name and c.net == hole.plane_net]
    for g in shapely.get_parts(shapely.intersection(across, hole.polygon)):
        us = [float((np.asarray(q) - p) @ n) for q in g.coords]
        if us:
            spans.append((min(us), max(us)))
    spans += _beyond_arc(cutter, at_mm, cut, hole.layer_id, (hole.plane_net,))
    return _covers(line.u0_mm - PLANE_BESIDE * d, line.u1_mm + PLANE_BESIDE * d, spans, _RIM_TOL_MM)


class LineHeight(NamedTuple):
    """The height of a line over the plane it faces, along [``start_mm``, ``end_mm``] of its path; ``found``
    False: it faces no plane there, and ``height_mm`` is the largest distance known for it. ``rim``: the
    stretch is a :class:`ViaRim`: no slot and no plane's end. ``arc_mm``: the height where only the board
    shows the plane, a tight arc's cut being too narrow for it (:func:`_faced_mm`); ``height_mm`` is then the
    one used without a plane, so that nothing solved depends on it."""
    start_mm: float
    end_mm: float
    height_mm: float
    found: bool
    rim: Optional[ViaRim] = None
    arc_mm: Optional[float] = None

    @property
    def bare_rim(self) -> bool:
        """No confirmed plane, but only for a via's clearance hole: no line there, as at a via."""
        return self.rim is not None and self.rim.bare


def line_heights(cutter: PathCutter, members: Sequence[str] = ()) -> List[LineHeight]:
    """The height of a path's line over the plane it faces, stretch by stretch (its line sections at the
    default window; pads, vias and branches are left out): the largest of a section's cuts
    (:func:`facing_height_mm`). Where one of them faces none, the largest of what is known: the dielectric
    gaps to the next copper layers and the heights found elsewhere on the path. ``members``: the nets that
    are no plane, whatever their copper."""
    secs, rims = cutter.default.sections, cutter.via_rims
    found = [[facing_height_mm(c.signal, c.copper, members=members) for c in {id(c): c for c in (
        s.cut_start, s.cut, s.cut_end)}.values()] for s in secs]
    known = max((h for hs in found for h in hs if h is not None), default=0.0)
    out: List[LineHeight] = []
    for s, hs in zip(secs, found):
        ok, arc = None not in hs, None
        if not ok:
            mid = 0.5 * (s.start_mm + s.end_mm)
            on_board = []
            for c, at in ((s.cut_start, min(s.start_mm + _RIM_INSET_MM, mid)), (s.cut, mid),
                          (s.cut_end, max(s.end_mm - _RIM_INSET_MM, mid))):
                h = facing_height_mm(c.signal, c.copper, members=members)
                on_board.append(_faced_mm(cutter, at, c, members) if h is None else h)
            arc = None if None in on_board else round(max(on_board), 6)
        h = round(max(hs) if ok else max(known, *cutter.layer_gaps_mm(s.layer_id)), 6)
        rim = next((x for x in rims if x.start_mm < s.end_mm and x.end_mm > s.start_mm), None)
        ok = ok or arc is not None
        if out and out[-1][2:] == (h, ok, rim, arc) and s.start_mm - out[-1].end_mm <= _FACE_TOL_MM:
            out[-1] = out[-1]._replace(end_mm=s.end_mm)
        else:
            out.append(LineHeight(s.start_mm, s.end_mm, h, ok, rim, arc))
    return out
