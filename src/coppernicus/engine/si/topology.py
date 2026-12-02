"""Layer-aware connectivity of one net: the graph an SI channel is walked on.

What it is
    For one net, an undirected multigraph. A node is copper on ONE copper layer at one point; an
    edge is the copper joining two nodes: a track or arc piece (its centre-line), a via barrel
    between two layers the via spans, a plated pad's barrel between two layers of its shapes, or
    a via-in-pad contact. Coordinates are KiCad's (mm, y down).

Why not KiPI's noise network
    ``kipi/noise/network.py`` keys its nodes on XY alone (1 µm snap): two track ends at the same XY
    on different layers become one node, as if a via joined them. For SI that invents (or hides) a
    layer change. It is replaced here (design spec A10 item 5): contact is decided per layer, by
    geometry, and copper the graph does not model is listed as an issue, never dropped silently.

Rules (tolerance: KiPI's noding grid, ``NODING_GRID_MM`` = 1e-6 mm, the board coordinates'
resolution)
    Nodes: ``pad`` — one per pad and copper layer of its shapes, at the pad's position (only a
    plated pad, KiPI ``pad_type`` "pth", has a barrel joining them; a pad of any other type with
    copper on several layers is NOT joined across them: an ``unplated_pad`` issue); ``via`` —
    one per via and copper layer it spans (``Via.layers``: through, blind, buried, micro), at the
    via's position; ``point`` — track ends that touch no pad or via (ends within the tolerance are
    one point), and points where a track end lands on another track's centre-line between that
    track's ends (the host track is split there; an arc by angle, so its pieces keep exact lengths).
    Contacts, on the same copper layer only: a track end inside a pad's copper joins the pad (the
    first pad on the board, when several hold it); else inside a via's copper on that layer (its
    pad there, or its drill where the pad was removed) joins the via; else it is a point. A via
    whose centre lies in a pad's copper, or in another via's copper (stacked vias), on a layer both
    have is joined to it (a ``contact`` edge of length 0). A track lying wholly inside one pad's or
    via's copper is part of that node, not an edge (listed in the assumptions).
    Copper joins (physics first: same-net copper overlapping on one layer IS connected, as KiCad's
    connectivity also has it). Every pair of items whose copper overlaps after those contacts,
    whether or not they already share a node, is searched for the places they touch: every track
    end inside the other track's copper, joined at its nearest point of that centre-line (the
    track split there; an assumption gives the end's distance_mm off it); every crossing of two
    tracks' centre-lines (exact on arcs, from their circles) that is not that same contact; each
    part of the overlap with neither, at the centre-lines' closest points there (the middle of the
    stretch parallel tracks share); each stretch of a track whose copper touches a pad's or
    via's, at its point nearest their centre; two pads or vias, by a contact. Each but the first
    is an ``overlap`` issue (connected by copper; unusual routing). Left out, and stated in the
    assumptions with their numbers: (1) a candidate whose loop, the shortest walk it would close
    through the graph, is no longer than the reach, half the two tracks' widths added (a pad or
    via adds 0: its copper is its node; every track the walk runs along, the candidate's and those
    it passes, is walked only off pad and via copper: a piece that ends on a pad or via, from
    where its copper stops touching that copper), such as a chamfer's, a fan-out's from one pad
    or a bend just outside a pad (a track end that touches nothing else is joined even then: it
    does touch copper). Each candidate is judged alone, against the graph of the contacts above
    (before any copper join): two joins that close a loop only together are both made, and that
    loop is listed however short its walk; (2) a crossing or closest-points candidate within
    the reach of a point already joined
    for the same pair (a joined end, the point it joined at, either track's point of an earlier
    crossing or closest-points join): the same contact; (3) closest points for a part of the
    overlap that holds a candidate end or crossing, within 1 % of the reach (at least the
    tolerance). A join is one node; every track piece still starts and ends on its own
    centre-line (so lengths stay exact), and where the two centre-lines do not meet, the node lies
    on one of them (at the track end, or on the first track) and the other's pieces end
    distance_mm away, inside the shared copper. A track joined to a pad or via where it does not
    end is joined at the point of its contact stretch nearest their centre (of two stretch ends
    as near within the tolerance, the one with the smaller (x, y)). A contact stretch is a part
    of the centre-line within half the track's width of that copper; its ends are exact at any
    length, in closed form from the copper's outline (a pad's polygon, a via's circle), and the
    same stretches place the junction, merge the cuts and start the walks of (1). A path through
    the junction so counts, beside or over that copper (the track may cross the pad's inside), up
    to the stretch's length (e.g. a track grazing a long pad lengthwise). A track's cuts at one
    pad or via are one cut while they lie in one contact region: a contact stretch, together with
    every cut at that pad or via outside the stretches (made by another track whose own copper
    touches it: a wider stub ending on the track just before the pad, a corner there) whose walk
    along the track to the stretch, or to another such cut, is no longer than the reach of the
    join that made it: rule (1) applied to the cuts, so that joins judged alone do not leave a
    loop that short on one pad. The cut kept is the track's own end there, else its junction
    there, else (no junction: that join was left out by (1)) the cut nearest the centre (of cuts
    as near within the tolerance, the one with the smaller (x, y)), whichever way the track is
    drawn; the overlap issue names the cut kept. Only a track that leaves that copper and comes
    back (two stretches), or is cut there further than the reach from its stretch, gets a second
    cut there, the piece between being a loop on that node.
    Contact is decided by the exact copper. Overlapping pairs are found from the copper as drawn
    (polygons; an arc's from its chords, which reach past the arc on its inner side by up to
    their sagitta); a track with no contact stretch with a pad or via its drawn copper overlaps
    is NOT joined to it: a ``near_miss`` issue naming both. Two tracks whose drawn copper overlaps
    where neither ends nor crosses are joined only when the closest points found on their
    centre-lines are within the reach of each other; else a ``near_miss`` issue (found from the
    polygons and then projected onto the other centre-line, those points are never nearer than
    the centre-lines truly are: copper touching by a hair may be listed as a ``near_miss``, never
    the reverse).
    The same XY on two layers is NOT a connection unless one via or plated pad spans both layers
    there.
    Lengths: a track piece's centre-line length between its two cuts (the track's own end
    points and its junctions, also where they lie inside a pad's or via's copper; nothing is added
    from there to the pad's or via's position); an arc's r·|sweep|; a barrel's
    |z_mid(a) - z_mid(b)| between the copper mid-planes of its two layers, kept apart from the
    track length.

Issues (:class:`Issue`, ``kind``): ``dangling_end`` (a track end touching nothing), ``overlap``
(same-layer copper of the net overlapping where no contact joined it: joined by a copper join, and
listed as unusual routing), ``zone`` (zones are not part
of the SI graph in 0.6: listed, their copper ignored), ``coincident_xy`` (nodes at the same XY on
different layers that no via or plated pad joins there: NOT connected), ``loop`` (each edge that
closes a cycle), ``islands`` (the net's copper in several pieces), ``zero_length`` (a track whose
ends coincide: left out), ``unplated_pad`` (a pad that is not plated, with copper on several
layers: its layers are NOT joined; named once, not again as ``coincident_xy``), ``near_miss`` (a
track whose copper as drawn overlaps a pad's, a via's or another track's while its exact copper does
not touch it: NOT joined).

Paths: shortest by length (track + barrel, Dijkstra). ``Path.unique`` is False when another simple
path exists between the same two nodes, i.e. an edge of the path lies on a cycle (a path is unique
iff every edge on it is a bridge).
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import shapely
from kipi.core.geometry.arcs import arc_points
from kipi.core.geometry.copper import poly_to_shapely
from kipi.core.mesh.mesher import NODING_GRID_MM
from kipi.core.model.board import BoardSnapshot, Pad, Track, Via
from scipy.spatial import cKDTree
from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon, box

from coppernicus.engine.board import Board, EngineError

#: Contact tolerance, mm: KiPI's noding grid (kipi/core/mesh/mesher.py).
TOLERANCE_MM = NODING_GRID_MM

# Issue kinds
DANGLING_END = "dangling_end"
OVERLAP = "overlap"
ZONE = "zone"
COINCIDENT_XY = "coincident_xy"
LOOP = "loop"
ISLANDS = "islands"
ZERO_LENGTH = "zero_length"
UNPLATED_PAD = "unplated_pad"
NEAR_MISS = "near_miss"
ISSUE_KINDS = (DANGLING_END, OVERLAP, ZONE, COINCIDENT_XY, LOOP, ISLANDS, ZERO_LENGTH, UNPLATED_PAD,
               NEAR_MISS)

# Node kinds
PAD, VIA, POINT = "pad", "via", "point"
# Edge kinds
TRACK, ARC, VIA_BARREL, PAD_BARREL, CONTACT = "track", "arc", "via", "pad", "contact"
TRACK_KINDS = (TRACK, ARC)
BARREL_KINDS = (VIA_BARREL, PAD_BARREL)

XY = Tuple[float, float]


class TopologyError(EngineError):
    """A net the graph cannot be built for, or a path between nodes that are not connected."""


@dataclass(frozen=True)
class Node:
    id: int                 # its index in NetGraph.nodes
    kind: str               # "pad" | "via" | "point"
    layer_id: int           # KiCad copper layer id
    layer: str              # the copper layer's name
    x_mm: float
    y_mm: float
    item: str = ""          # the pad's or via's id; "" for a point
    ref: str = ""           # pad: its footprint's reference
    pin: str = ""           # pad: its number

    @property
    def xy_mm(self) -> XY:
        return (self.x_mm, self.y_mm)


@dataclass(frozen=True)
class Edge:
    id: int                         # its index in NetGraph.edges
    kind: str                       # "track" | "arc" | "via" | "pad" | "contact"
    a: int                          # node ids; the geometry below runs from a to b
    b: int
    length_mm: float                # centre-line (track, arc) or barrel length; 0 for a contact
    item: str                       # the track, via or pad it comes from
    index: int                      # that item's index in the board's tracks / vias / pads
    #                                 (a contact: node b's item, a via -> vias, a pad -> pads;
    #                                 see nodes[b].kind)
    layer_id: Optional[int] = None  # track and arc pieces; None for barrels and contacts
    width_mm: float = 0.0           # track and arc pieces
    start_mm: XY = (0.0, 0.0)       # the piece's own end points (not the nodes' positions)
    end_mm: XY = (0.0, 0.0)
    center_mm: Optional[XY] = None  # arc pieces: exact centre, radius, signed sweep (board
    radius_mm: float = 0.0          # coordinates, y down) and the point halfway along
    sweep_rad: float = 0.0
    mid_mm: Optional[XY] = None


@dataclass(frozen=True)
class Issue:
    kind: str                       # one of ISSUE_KINDS
    message: str
    layer_id: Optional[int] = None
    x_mm: Optional[float] = None
    y_mm: Optional[float] = None
    items: Tuple[str, ...] = ()     # the tracks, vias, pads or zones involved
    distance_mm: Optional[float] = None   # overlap: an end's distance from the other centre-line;
    #                                       near_miss of two tracks: their centre-lines' distance there


@dataclass(frozen=True)
class Step:
    edge: Edge
    forward: bool                   # True: walked from edge.a to edge.b


@dataclass(frozen=True)
class Path:
    nodes: Tuple[int, ...]
    steps: Tuple[Step, ...]
    track_length_mm: float          # track and arc pieces
    barrel_length_mm: float         # via and plated-pad barrels (between copper mid-planes)
    unique: bool                    # False: another simple path joins the same two nodes


@dataclass
class NetGraph:
    """The graph of one net (see the module docstring for the rules). Plain data: no KiPI objects."""
    net: str
    nodes: Tuple[Node, ...]
    edges: Tuple[Edge, ...]
    issues: Tuple[Issue, ...]
    assumptions: Tuple[str, ...]
    tolerance_mm: float = TOLERANCE_MM

    def __post_init__(self):
        adj: List[List[Edge]] = [[] for _ in self.nodes]
        for e in self.edges:
            adj[e.a].append(e)
            if e.b != e.a:
                adj[e.b].append(e)
        self._adj = [tuple(x) for x in adj]
        self._comp: Optional[List[int]] = None
        self._cycle_edges: Optional[set] = None

    # ------------------------------------------------------------------ queries
    def incident(self, node: int) -> Tuple[Edge, ...]:
        return self._adj[node]

    def degree(self, node: int) -> int:
        """Edge ends at ``node`` (a self-loop counts twice)."""
        return sum(2 if e.a == e.b else 1 for e in self._adj[node])

    def pad_nodes(self, ref: str, pin: Optional[str] = None) -> List[Node]:
        """The nodes of pad ``ref``.``pin`` (every pin of ``ref`` when ``pin`` is None), one per
        copper layer of its shapes, top to bottom."""
        return [n for n in self.nodes if n.kind == PAD and n.ref == ref and (pin is None or n.pin == pin)]

    def components(self) -> List[Tuple[int, ...]]:
        """Node ids of each connected piece, each sorted, pieces ordered by their first node."""
        comp = self._components()
        out: Dict[int, List[int]] = {}
        for n, c in enumerate(comp):
            out.setdefault(c, []).append(n)
        return [tuple(v) for _, v in sorted(out.items())]

    def connected(self, a: int, b: int) -> bool:
        comp = self._components()
        return comp[a] == comp[b]

    def path(self, a: int, b: int) -> Path:
        """The shortest path from node ``a`` to node ``b`` by length (track + barrel). Raises
        :class:`TopologyError` when they are not connected; ``unique`` says whether it is the
        only simple path (False when the graph has a loop on the way)."""
        if not self.connected(a, b):
            raise TopologyError(f"Net {self.net}: node {a} ({self._describe(a)}) and node {b} "
                                f"({self._describe(b)}) are not connected")
        dist = {a: 0.0}
        prev: Dict[int, Tuple[Edge, bool]] = {}
        heap = [(0.0, a)]
        while heap:
            d, u = heapq.heappop(heap)
            if u == b:
                break
            if d > dist[u]:
                continue
            for e in self._adj[u]:
                if e.a == e.b:
                    continue
                forward = e.a == u
                v = e.b if forward else e.a
                nd = d + e.length_mm
                if nd < dist.get(v, math.inf):
                    dist[v] = nd
                    prev[v] = (e, forward)
                    heapq.heappush(heap, (nd, v))
        steps: List[Step] = []
        nodes = [b]
        while nodes[-1] != a:
            e, forward = prev[nodes[-1]]
            steps.append(Step(e, forward))
            nodes.append(e.a if forward else e.b)
        steps.reverse()
        nodes.reverse()
        cycles = self._cycles()
        return Path(tuple(nodes), tuple(steps),
                    math.fsum(s.edge.length_mm for s in steps if s.edge.kind in TRACK_KINDS),
                    math.fsum(s.edge.length_mm for s in steps if s.edge.kind in BARREL_KINDS),
                    not any(s.edge.id in cycles for s in steps))

    # ------------------------------------------------------------------ internals
    def _describe(self, n: int) -> str:
        node = self.nodes[n]
        what = f"{node.ref}.{node.pin}" if node.kind == PAD else (node.item or "track end")
        return f"{what} on {node.layer} at {_fmt(node.xy_mm)}"

    def _components(self) -> List[int]:
        if self._comp is None:
            comp = [-1] * len(self.nodes)
            for start in range(len(self.nodes)):
                if comp[start] >= 0:
                    continue
                comp[start] = start
                stack = [start]
                while stack:
                    u = stack.pop()
                    for e in self._adj[u]:
                        for v in (e.a, e.b):
                            if comp[v] < 0:
                                comp[v] = start
                                stack.append(v)
            self._comp = comp
        return self._comp

    def _cycles(self) -> set:
        """Ids of the edges that lie on a cycle (the non-bridges): each edge outside a spanning
        forest plus the forest path between its two ends (its fundamental cycle)."""
        if self._cycle_edges is None:
            parent: Dict[int, Tuple[int, int]] = {}      # node -> (parent node, edge id)
            depth: Dict[int, int] = {}
            tree = set()
            for root in range(len(self.nodes)):
                if root in depth:
                    continue
                depth[root] = 0
                queue = [root]
                for u in queue:
                    for e in self._adj[u]:
                        v = e.b if e.a == u else e.a
                        if v not in depth:
                            depth[v] = depth[u] + 1
                            parent[v] = (u, e.id)
                            tree.add(e.id)
                            queue.append(v)
            cyc = set()
            for e in self.edges:
                if e.id in tree:
                    continue
                cyc.add(e.id)
                u, v = e.a, e.b
                while u != v:
                    if depth[u] < depth[v]:
                        u, v = v, u
                    u, eid = parent[u]
                    cyc.add(eid)
            self._cycle_edges = cyc
        return self._cycle_edges


def net_graph(board: Union[Board, BoardSnapshot], net: str) -> NetGraph:
    """The layer-aware graph of ``net`` (rules and issues: module docstring)."""
    snap = board.snapshot if isinstance(board, Board) else board
    if net not in snap.net_names():
        raise TopologyError(f"No net named {net!r} on this board")
    return _Builder(snap, net).build()


# ---------------------------------------------------------------------- building

def _fmt(p: Sequence[float]) -> str:
    return f"({round(p[0], 6)}, {round(p[1], 6)}) mm"


class _UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, i: int, j: int) -> bool:
        ri, rj = self.find(i), self.find(j)
        if ri == rj:
            return False
        self.parent[max(ri, rj)] = min(ri, rj)
        return True


@dataclass
class _Geom:
    """A track's centre-line: a straight from ``start`` to ``end``, or an arc about ``center``
    (radius ``r``) from angle ``a0`` by ``sweep`` (signed)."""
    start: XY
    end: XY
    length: float
    center: Optional[XY] = None
    r: float = 0.0
    a0: float = 0.0
    sweep: float = 0.0

    @property
    def is_arc(self) -> bool:
        return self.center is not None

    def at(self, t: float) -> XY:
        if t <= 0.0:
            return self.start
        if t >= 1.0:
            return self.end
        if self.is_arc:
            a = self.a0 + self.sweep * t
            return (self.center[0] + self.r * math.cos(a), self.center[1] + self.r * math.sin(a))
        return (self.start[0] + (self.end[0] - self.start[0]) * t,
                self.start[1] + (self.end[1] - self.start[1]) * t)

    def project(self, p: XY) -> Tuple[float, float]:
        """(t, distance) of ``p`` from the centre-line: t the parameter of its nearest point
        (0..1 along the track; outside when the nearest point would be off the ends)."""
        if self.is_arc:
            dx, dy = p[0] - self.center[0], p[1] - self.center[1]
            dist = abs(math.hypot(dx, dy) - self.r)
            turn = (math.atan2(dy, dx) - self.a0) * (1.0 if self.sweep > 0 else -1.0)
            return (turn % (2 * math.pi)) / abs(self.sweep), dist
        sx, sy = self.start
        dx, dy = self.end[0] - sx, self.end[1] - sy
        l2 = dx * dx + dy * dy
        t = ((p[0] - sx) * dx + (p[1] - sy) * dy) / l2
        return t, abs(dx * (p[1] - sy) - dy * (p[0] - sx)) / math.sqrt(l2)

    def nearest_t(self, p: XY) -> float:
        """The parameter (0..1) of the centre-line point nearest ``p``."""
        t, _ = self.project(p)
        if 0.0 <= t <= 1.0:
            return t
        return 0.0 if math.dist(p, self.start) <= math.dist(p, self.end) else 1.0

    def distance(self, p: XY) -> float:
        """Distance from ``p`` to the centre-line (its nearest point on the piece)."""
        t, d = self.project(p)
        if 0.0 <= t <= 1.0:
            return d
        return min(math.dist(p, self.start), math.dist(p, self.end))

    def bounds(self, margin: float) -> Tuple[float, float, float, float]:
        """The exact bounding box of the centre-line, grown by ``margin``."""
        xs, ys = [self.start[0], self.end[0]], [self.start[1], self.end[1]]
        if self.is_arc:
            lo, hi = sorted((self.a0, self.a0 + self.sweep))
            k = math.ceil(lo / (math.pi / 2))
            while k * math.pi / 2 <= hi:            # the axis extremes the arc passes
                a = k * math.pi / 2
                xs.append(self.center[0] + self.r * math.cos(a))
                ys.append(self.center[1] + self.r * math.sin(a))
                k += 1
        return (min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin)

    def line(self) -> LineString:
        if self.is_arc:
            mid = self.at(0.5)
            return LineString(arc_points(self.start, mid, self.end, include_start=True))
        return LineString([self.start, self.end])


def _track_geom(t: Track) -> Tuple[_Geom, bool]:
    """The track's centre-line, and whether an arc track had to be taken as straight (its three
    points collinear)."""
    start = (float(t.start[0]), float(t.start[1]))
    end = (float(t.end[0]), float(t.end[1]))
    if t.mid is None:
        return _Geom(start, end, math.dist(start, end)), False
    # The circumcentre, worked out relative to the start point: board coordinates of a few
    # hundred mm squared would cost a small arc most of its precision.
    ox, oy = start
    x2, y2 = float(t.mid[0]) - ox, float(t.mid[1]) - oy
    x3, y3 = end[0] - ox, end[1] - oy
    d = 2.0 * (x2 * y3 - x3 * y2)
    if abs(d) < 1e-12:                      # collinear, as kipi.core.geometry.arcs.arc_points
        return _Geom(start, end, math.dist(start, end)), True
    ux = ((x2 * x2 + y2 * y2) * y3 - (x3 * x3 + y3 * y3) * y2) / d
    uy = ((x3 * x3 + y3 * y3) * x2 - (x2 * x2 + y2 * y2) * x3) / d
    r = math.hypot(ux, uy)
    a1, a2, a3 = (math.atan2(y - uy, x - ux) for x, y in ((0.0, 0.0), (x2, y2), (x3, y3)))
    sweep = (a3 - a1) % (2 * math.pi)               # towards increasing atan2(y, x)
    if (a2 - a1) % (2 * math.pi) > sweep:           # the mid point is the other way round
        sweep -= 2 * math.pi
    return _Geom(start, end, r * abs(sweep), (ux + ox, uy + oy), r, a1, sweep), False


def _filled(geoms) -> Optional[Polygon]:
    """A pad's copper with any holes filled: a track ending in a pad's hole ends on its barrel."""
    parts = []
    for g in geoms:
        for p in getattr(g, "geoms", [g]):
            if p.geom_type == "Polygon" and not p.is_empty:
                parts.append(Polygon(p.exterior))
    return shapely.union_all(parts) if parts else None


class _KeyUnion:
    """Union-find over hashable keys; a class's root is its smallest key."""

    def __init__(self):
        self.parent: Dict[tuple, tuple] = {}

    def add(self, key: tuple):
        self.parent.setdefault(key, key)

    def keys(self) -> List[tuple]:
        return list(self.parent)

    def find(self, key: tuple) -> tuple:
        self.add(key)
        root = key
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[key] != root:
            self.parent[key], key = root, self.parent[key]
        return root

    def union(self, a: tuple, b: tuple):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


@dataclass
class _Item:
    """Copper of the net on one layer for the overlap search: a track, a pad or a via."""
    kind: str
    item: str
    label: str
    copper: object
    size: float                     # a track's width; 0 for a pad or via (its copper is its node)
    track: int = -1                 # a track: its index, centre-line, polyline and cuts
    geom: Optional[_Geom] = None
    line: Optional[LineString] = None
    cuts: Sequence[Tuple[float, int]] = ()          # (parameter 0..1, node), in order
    node: int = -1                  # a pad or via: its node


def _crossings(A: _Item, B: _Item) -> List[XY]:
    """Where two tracks' centre-lines cross: every crossing, exact (an arc's from its circle, the
    polyline crossing only picking the root), and the midpoint of each stretch they share."""
    inter = A.line.intersection(B.line)
    out: List[XY] = []
    for g in getattr(inter, "geoms", [inter]):
        if g.is_empty:
            continue
        if g.geom_type == "Point":
            x = _exact_crossing(A.geom, B.geom, (g.x, g.y))
        else:
            q = g.interpolate(0.5, normalized=True)
            x = (q.x, q.y)
        if all(math.dist(x, q) > TOLERANCE_MM for q in out):
            out.append(x)
    return out


def _closest(A: _Item, B: _Item, region) -> Tuple[XY, XY]:
    """The closest points of two tracks' centre-lines within ``region`` (a part of their copper
    overlap, grown): parallel straights side by side, the middle of the stretch they share
    there; otherwise the nearest points."""
    ga, gb = A.geom, B.geom
    la, lb = A.line.intersection(region), B.line.intersection(region)
    if la.is_empty or lb.is_empty:
        la, lb = A.line, B.line
    if not ga.is_arc and not gb.is_arc:
        dax, day = ga.end[0] - ga.start[0], ga.end[1] - ga.start[1]
        dbx, dby = gb.end[0] - gb.start[0], gb.end[1] - gb.start[1]
        if abs(dax * dby - day * dbx) <= 1e-12 * ga.length * gb.length:
            on_a = sorted(ga.project(c)[0] for c in shapely.get_coordinates(la).tolist())
            on_b = sorted(ga.project(c)[0] for c in shapely.get_coordinates(lb).tolist())
            lo, hi = max(on_a[0], on_b[0], 0.0), min(on_a[-1], on_b[-1], 1.0)
            if lo <= hi:
                pa = ga.at(0.5 * (lo + hi))
                return pa, gb.at(gb.nearest_t(pa))
    (x0, y0), (x1, y1) = shapely.shortest_line(la, lb).coords
    return (x0, y0), (x1, y1)


def _nearest(found: Sequence[Tuple[XY, float]], centre: XY) -> float:
    """Of ``found`` (point, parameter), the parameter of the point nearest ``centre``; among
    points as near (within the tolerance), the one with the smaller (x, y) on the tolerance's
    grid: a choice that does not depend on the order they come in."""
    nearest = min(math.dist(p, centre) for p, _ in found)
    tied = [(p, t) for p, t in found if math.dist(p, centre) <= nearest + TOLERANCE_MM]
    return min(tied, key=lambda c: (round(c[0][0] / TOLERANCE_MM), round(c[0][1] / TOLERANCE_MM), c[1]))[1]


def _parts(geom) -> List:
    """The polygon parts of an overlap."""
    return [g for g in getattr(geom, "geoms", [geom]) if g.geom_type == "Polygon" and not g.is_empty]


def _exact_crossing(ga: _Geom, gb: _Geom, p: XY) -> XY:
    """The crossing of the two centre-lines' lines or circles nearest ``p`` (where their
    polylines cross): exact where an arc's polyline is only a chord approximation."""
    if not ga.is_arc and not gb.is_arc:
        return p
    if ga.is_arc and gb.is_arc:
        roots = _circle_circle(ga.center, ga.r, gb.center, gb.r)
    else:
        arc, line = (ga, gb) if ga.is_arc else (gb, ga)
        roots = _line_circle(line.start, line.end, arc.center, arc.r)
    return min(roots, key=lambda q: math.dist(q, p)) if roots else p


def _line_circle(s: XY, e: XY, c: XY, r: float) -> List[XY]:
    """Where the line through s and e meets the circle (c, r); relative to c for precision."""
    sx, sy = s[0] - c[0], s[1] - c[1]
    dx, dy = e[0] - s[0], e[1] - s[1]
    a = dx * dx + dy * dy
    b = sx * dx + sy * dy
    disc = b * b - a * (sx * sx + sy * sy - r * r)
    root = math.sqrt(max(disc, 0.0))
    return [(c[0] + sx + u * dx, c[1] + sy + u * dy) for u in ((-b - root) / a, (-b + root) / a)]


def _circle_circle(c1: XY, r1: float, c2: XY, r2: float) -> List[XY]:
    """Where two circles meet; relative to c1 for precision."""
    dx, dy = c2[0] - c1[0], c2[1] - c1[1]
    d = math.hypot(dx, dy)
    if d == 0.0:
        return []
    a = (r1 * r1 - r2 * r2 + d * d) / (2.0 * d)
    h = math.sqrt(max(r1 * r1 - a * a, 0.0))
    mx, my = a * dx / d, a * dy / d
    return [(c1[0] + mx - h * dy / d, c1[1] + my + h * dx / d),
            (c1[0] + mx + h * dy / d, c1[1] + my - h * dx / d)]


class _Builder:
    def __init__(self, snap: BoardSnapshot, net: str):
        self.snap, self.net = snap, net
        self.layers = {c.id: c for c in snap.stackup.copper}
        self.order = {c.id: c.index for c in snap.stackup.copper}
        self.nodes: List[Node] = []
        self.edges: List[Edge] = []
        self.issues: List[Issue] = []
        self.assumptions: List[str] = [
            f"Contact tolerance: KiPI's noding grid, {TOLERANCE_MM:g} mm (NODING_GRID_MM).",
            "Contact only on the same copper layer: a track end inside a pad's copper joins the pad, "
            "else inside a via's copper there (its pad, or its drill where the pad was removed) joins the "
            "via, else track ends within the tolerance are one point, and a track end on another track's "
            "centre-line (within the tolerance) splits that track there.",
            "Same-net copper overlapping on one layer is connected: for every pair of items whose copper "
            "overlaps (shared node or not), each track end inside the other track's copper is joined at "
            "its nearest centre-line point; each crossing of two centre-lines, each other part of their "
            "overlap (at the closest points), each stretch of a track over a pad or via (at its point "
            "nearest their centre) and each pair of overlapping pads or vias (by a contact) is joined and "
            "listed as an overlap issue.",
            "Corner copper: a copper join is left out when the loop it would close, the shortest walk "
            "through the graph from one item back to the other, is no longer than the reach, half the "
            "two tracks' widths added (a pad or via adds 0: its copper is its node). Every track the "
            "walk runs along, the candidate's and those it passes, is walked only off pad and via "
            "copper: a piece that ends on a pad or via, from where its copper stops touching that "
            "copper (copper beside a pad or via the piece does not end on is walked in full). Each "
            "candidate is judged alone, against the graph of the contacts the tracks' ends make, "
            "before any copper join: one that would by itself close a loop that short is left out "
            "(e.g. a chamfer's, a fan-out's from one pad, a bend just outside a pad or via), but two "
            "joins that close a loop only together are both made and that loop is listed, however "
            "short its walk (e.g. a track ending beside a pad and taken into it by a short track, "
            "with a stub joined to both further along). A track end that touches nothing else is "
            "joined even then.",
            "Same contact: for one pair of tracks, a crossing or closest-points join within the reach "
            "of a point already joined for that pair (a joined end, the point it joined at, either "
            "track's point of an earlier crossing or closest-points join) is left out; and a part of "
            "their copper overlap is taken to hold an end or crossing found for the pair when it lies "
            "within 1 % of the reach (at least the tolerance) of it, else it is joined at its closest "
            "points.",
            "Track over a pad or via: a track joined to a pad or via where it does not end is joined at "
            "the point of its contact stretch (the part of its centre-line within half its width of "
            "that copper; its ends exact, from the pad's polygon or the via's circle) nearest their "
            "centre; of two stretch ends as near within the tolerance, the one with the smaller (x, y). "
            "A path through it so counts, beside or over that copper (the track may cross the pad's "
            "inside), up to the stretch's length (e.g. a track grazing a long pad lengthwise). A "
            "track's cuts at one pad or via are one cut while they lie in one contact region: a "
            "contact stretch, together with every cut at that pad or via outside the stretches (made "
            "by another track whose own copper touches it, e.g. a wider stub ending on the track just "
            "before the pad, or a corner there) whose walk along the track to the stretch, or to "
            "another such cut, is no longer than the reach of the join that made it (half the two "
            "tracks' widths added). The cut kept is the track's own end there, else its junction "
            "there, else (no junction: that join was left out as corner copper) the cut nearest the "
            "centre (of cuts as near within the tolerance, the one with the smaller (x, y)), whichever "
            "way the track is drawn; the overlap issue names the cut kept. Only a track that leaves "
            "that copper and comes back (two stretches), or is cut at that pad or via further than "
            "the reach from its stretch, gets a second cut there (the piece between: a loop on it). "
            "Contact is decided by the exact copper: overlapping pairs are found from the copper as "
            "drawn (an arc as a polygon of chords, which reaches past the arc on its inner side by up "
            "to the chords' sagitta), and where a track has no contact stretch with the pad or via "
            "no join is made: a near_miss issue naming both. Likewise two tracks whose copper as "
            "drawn overlaps where neither ends nor crosses are joined only when the centre-line "
            "points found there are no further apart than half their widths added; else a near_miss "
            "issue (those points come from the drawn polygons, each then projected onto the other "
            "centre-line: they are never nearer than the centre-lines truly are, so a join is only "
            "made where the exact copper touches; copper touching by a hair may be listed as a "
            "near_miss).",
            "Via in pad and stacked vias: a via whose centre lies in a pad's copper, or in another via's "
            "copper, on a layer both have is joined to it there (a contact of length 0).",
            "A pad's or via's copper on one layer is one node at its position: nothing is added for the "
            "way across it. Track lengths are centre-line lengths between the tracks' own end points "
            "and junctions, also where those lie inside a pad's or via's copper (an arc's: radius times "
            "sweep).",
            "Only a plated pad (KiPI pad_type \"pth\") joins its copper layers; a pad of another type "
            "with copper on several layers is not joined across them (an unplated_pad issue).",
            "Via and plated-pad barrels: one edge between consecutive copper layers spanned, its length "
            "the distance between the two layers' copper mid-planes, reported apart from track length.",
            "Zones on the net are not part of the graph in 0.6: listed as issues, their copper ignored.",
            "The same XY on two layers is not a connection unless one via or plated pad spans both "
            "layers there.",
        ]
        # per node: copper for contact / overlap tests
        self.pad_geom: Dict[int, Polygon] = {}
        self.via_radius: Dict[int, float] = {}
        self.anchor_index: Dict[int, int] = {}       # pad / via node -> its index on the board
        self.track_label: Dict[int, str] = {}

    # ------------------------------------------------------------------ helpers
    def _layer(self, layer_id: int, what: str):
        layer = self.layers.get(layer_id)
        if layer is None:
            raise TopologyError(f"Net {self.net}: {what} is on copper layer {layer_id}, which the "
                                f"board's stackup does not list")
        return layer

    def _node(self, kind, layer_id, xy, item="", ref="", pin="") -> int:
        layer = self.layers[layer_id]
        self.nodes.append(Node(len(self.nodes), kind, layer_id, layer.name, float(xy[0]), float(xy[1]),
                               item, ref, pin))
        return len(self.nodes) - 1

    def _edge(self, kind, a, b, length, item, index, **kw) -> int:
        self.edges.append(Edge(len(self.edges), kind, a, b, length, item, index, **kw))
        return len(self.edges) - 1

    def _barrels(self, kind: str, node_ids: List[int], item: str, index: int, xy: XY):
        for a, b in zip(node_ids, node_ids[1:]):
            za = self.layers[self.nodes[a].layer_id].z_mid_mm
            zb = self.layers[self.nodes[b].layer_id].z_mid_mm
            self._edge(kind, a, b, abs(za - zb), item, index, start_mm=xy, end_mm=xy)

    def _issue(self, kind, message, layer_id=None, xy=None, items=(), distance_mm=None):
        self.issues.append(Issue(kind, message, layer_id, None if xy is None else float(xy[0]),
                                 None if xy is None else float(xy[1]), tuple(items), distance_mm))

    def _over_issue(self, layer_id: int, track: _Item, anchor: _Item, x: XY) -> Issue:
        """The overlap issue of a track joined to a pad or via where it does not end, at ``x``."""
        return Issue(OVERLAP, f"The copper of {track.label} overlaps {anchor.label} where the track "
                     f"does not end: joined at {_fmt(x)} (connected by copper; unusual routing)",
                     layer_id, float(x[0]), float(x[1]), (track.item, anchor.item),
                     math.dist(x, self.nodes[anchor.node].xy_mm))

    def _name_kept_cuts(self):
        """Each track-over-pad/via overlap issue names the point the graph is cut at: the cut
        kept for that contact stretch (see :meth:`_assemble`), which is the junction itself unless
        it was merged into the track's own end or another cut within the tolerance of it."""
        for k, layer_id, track, anchor, t in self.over_joins:
            kept = self.cut_of.get((track.track, self._contact(track.track, t, anchor.node)), t)
            if kept != t:
                self.issues[k] = self._over_issue(layer_id, track, anchor, track.geom.at(kept))

    # ------------------------------------------------------------------ build
    def build(self) -> NetGraph:
        snap, net = self.snap, self.net
        pads = [(i, p) for i, p in enumerate(snap.pads) if p.net == net]
        vias = [(i, v) for i, v in enumerate(snap.vias) if v.net == net]
        tracks = [(i, t) for i, t in enumerate(snap.tracks) if t.net == net]
        zones = [z for z in snap.zones if z.net == net]

        self.pad_nodes_on: Dict[int, List[int]] = {}
        self.via_nodes_on: Dict[int, List[int]] = {}
        self.unplated: List[List[int]] = []          # node ids of each multi-layer unplated pad
        self.track_geom: Dict[int, Tuple[_Geom, float]] = {}       # track -> centre-line, width
        self.stretch_cache: Dict[Tuple[int, int], List[Tuple[float, float]]] = {}
        self.pad_edges: Dict[int, Tuple[np.ndarray, np.ndarray]] = {}   # pad node -> its outline's edges
        # track-over-pad/via joins: (issue index, layer, the track's _Item, the pad's or via's, parameter)
        self.over_joins: List[tuple] = []
        for i, p in pads:
            self._add_pad(i, p)
        for i, v in vias:
            self._add_via(i, v)
        self._anchor_index()
        self._contacts()
        live = self._prepare(tracks)
        self._ends(live)
        self.base_nodes, self.base_edges = len(self.nodes), len(self.edges)
        self._assemble(live)                       # the strict graph
        joins = self._copper_joins(live)           # overlapping copper it leaves apart
        if joins:
            self._assemble(live, joins)
            self._name_kept_cuts()
        self.assumptions.extend(self.inside_notes)
        self._zones(zones)
        self._dangling()
        self._coincident(live)
        self._loops()
        graph = NetGraph(net, tuple(self.nodes), tuple(self.edges), (), ())
        self._islands(graph)
        graph.issues = tuple(self.issues)
        graph.assumptions = tuple(self.assumptions)
        return graph

    def _add_pad(self, index: int, p: Pad):
        ids = []
        for layer_id in sorted(p.shapes, key=lambda lid: self.order.get(lid, -1)):
            self._layer(layer_id, f"pad {p.label}")
            geom = _filled(g for g in (poly_to_shapely(q) for q in p.shapes[layer_id]) if g is not None)
            if geom is None or geom.is_empty:
                continue
            n = self._node(PAD, layer_id, p.position, p.id, p.footprint, p.number)
            self.pad_geom[n] = geom
            self.anchor_index[n] = index
            self.pad_nodes_on.setdefault(layer_id, []).append(n)
            ids.append(n)
        xy = (float(p.position[0]), float(p.position[1]))
        if p.pad_type == "pth":
            self._barrels(PAD_BARREL, ids, p.id, index, xy)
        elif len(ids) > 1:                          # copper on several layers, no plating
            self.unplated.append(ids)
            names = ", ".join(self.nodes[n].layer for n in ids)
            self._issue(UNPLATED_PAD, f"Pad {p.label} ({p.pad_type}) has copper on {names} but is not "
                        "plated: its layers are NOT joined there", self.nodes[ids[0]].layer_id, xy, (p.id,))

    def _add_via(self, index: int, v: Via):
        item = v.id or f"via#{index}"
        ids = []
        for layer_id in sorted(v.layers, key=lambda lid: self.order.get(lid, -1)):
            self._layer(layer_id, f"via {item}")
            n = self._node(VIA, layer_id, v.position, item)
            self.via_radius[n] = max(v.pad_diameter(layer_id), v.drill_mm) / 2.0
            self.anchor_index[n] = index
            self.via_nodes_on.setdefault(layer_id, []).append(n)
            ids.append(n)
        self._barrels(VIA_BARREL, ids, item, index, (float(v.position[0]), float(v.position[1])))

    def _contacts(self):
        """Via in pad, and stacked vias: a via whose centre lies in a pad's copper, or in another
        via's copper, on a layer both have is joined to it there."""
        for layer_id in sorted(self.via_nodes_on, key=lambda lid: self.order[lid]):
            via_nodes = self.via_nodes_on[layer_id]
            if layer_id in self.pad_tree:
                pad_nodes = self.pad_nodes_on[layer_id]
                v_idx, p_idx = self.pad_tree[layer_id].query(
                    [Point(self.nodes[vn].xy_mm) for vn in via_nodes], predicate="dwithin",
                    distance=TOLERANCE_MM)
                for vi, pi in sorted(zip(v_idx.tolist(), p_idx.tolist())):
                    vn, pn = via_nodes[vi], pad_nodes[pi]
                    via = self.nodes[vn]
                    self._edge(CONTACT, pn, vn, 0.0, via.item, self.anchor_index[vn],
                               start_mm=via.xy_mm, end_mm=via.xy_mm)
            if len(via_nodes) < 2:
                continue
            reach = max(self.via_radius[n] for n in via_nodes) + TOLERANCE_MM
            tree = cKDTree([self.nodes[n].xy_mm for n in via_nodes])
            for i, j in sorted(tree.query_pairs(reach)):
                a, b = via_nodes[i], via_nodes[j]
                gap = math.dist(self.nodes[a].xy_mm, self.nodes[b].xy_mm)
                if gap <= max(self.via_radius[a], self.via_radius[b]) + TOLERANCE_MM:
                    self._edge(CONTACT, a, b, 0.0, self.nodes[b].item, self.anchor_index[b],
                               start_mm=self.nodes[a].xy_mm, end_mm=self.nodes[b].xy_mm)

    def _anchor_index(self):
        """Per layer: an STRtree of the pads' copper, and the vias' centres and radii."""
        self.pad_tree = {lid: STRtree([self.pad_geom[n] for n in ns])
                         for lid, ns in self.pad_nodes_on.items()}
        self.via_arrays = {lid: (np.array([self.nodes[n].xy_mm for n in ns]),
                                 np.array([self.via_radius[n] for n in ns]))
                           for lid, ns in self.via_nodes_on.items()}

    def _attach(self, p: XY, layer_id: int) -> Optional[int]:
        """The pad (the first on the board, when several hold it), else via, node whose copper on
        ``layer_id`` holds ``p``; None for neither."""
        tree = self.pad_tree.get(layer_id)
        if tree is not None:
            hits = tree.query(Point(p), predicate="dwithin", distance=TOLERANCE_MM)
            if len(hits):
                return self.pad_nodes_on[layer_id][int(min(hits))]
        if layer_id in self.via_arrays:
            xy, r = self.via_arrays[layer_id]
            hits = np.nonzero(np.hypot(xy[:, 0] - p[0], xy[:, 1] - p[1]) <= r + TOLERANCE_MM)[0]
            if hits.size:
                return self.via_nodes_on[layer_id][int(hits[0])]
        return None

    def _prepare(self, tracks) -> List[Tuple[int, Track, _Geom, str]]:
        """The tracks that take part: zero-length ones listed and left out."""
        live = []
        for i, t in tracks:
            item = t.id or f"track#{i}"
            layer = self._layer(t.layer, f"track {item}")
            geom, straightened = _track_geom(t)
            if geom.length <= TOLERANCE_MM:
                self._issue(ZERO_LENGTH, f"Track {item} on {layer.name} at {_fmt(geom.start)} has no "
                            "length: left out of the graph", t.layer, geom.start, (item,))
                continue
            if straightened:
                self.assumptions.append(f"Arc track {item} on {layer.name}: its start, mid and end "
                                        "points are collinear, taken as a straight track.")
            self.track_label[i] = f"track {t.id or '#' + str(i)} on {layer.name}"
            self.track_geom[i] = (geom, float(t.width_mm))
            live.append((i, t, geom, item))
        return live

    def _ends(self, live):
        """Each track end: on a pad, else a via (``attached``), else free; and per layer the
        tracks and an STRtree of their centre-lines' exact bounds."""
        self.attached: Dict[Tuple[int, int], int] = {}
        self.free: Dict[int, List[Tuple[int, int, XY]]] = {}
        self.layer_tracks: Dict[int, List[Tuple[int, _Geom, float]]] = {}
        for i, t, geom, _ in live:
            self.layer_tracks.setdefault(t.layer, []).append((i, geom, float(t.width_mm)))
            for which, p in ((0, geom.start), (1, geom.end)):
                n = self._attach(p, t.layer)
                if n is None:
                    self.free.setdefault(t.layer, []).append((i, which, p))
                else:
                    self.attached[(i, which)] = n
        self.line_tree = {lid: STRtree([box(*g.bounds(TOLERANCE_MM)) for _, g, _ in lst])
                          for lid, lst in self.layer_tracks.items()}

    def _assemble(self, live, joins: Sequence[tuple] = ()):
        """Point nodes and track edges from the ends, the strict contacts and ``joins`` (copper
        joins, see :meth:`_copper_joins`). Node keys: ("end", track, 0|1), ("anchor", pad/via
        node), ("new", k) for a junction a join makes; keys in one class are one node."""
        del self.nodes[self.base_nodes:]
        del self.edges[self.base_edges:]
        uf = _KeyUnion()
        where: Dict[tuple, Tuple[int, XY]] = {}          # point keys: (layer, position)
        order: List[tuple] = []
        widths = {i: float(t.width_mm) for i, t, _, _ in live}
        # Every cut carries the reach of the join that made it (half the two tracks' widths
        # added); a track's own end, the largest of those of the joins made at it.
        end_reach: Dict[Tuple[int, int], float] = {}

        def at_end(end: Tuple[int, int], reach: float):
            end_reach[end] = max(end_reach.get(end, 0.0), reach)

        for (i, which), n in sorted(self.attached.items()):
            uf.union(("end", i, which), ("anchor", n))
        for layer_id in sorted(self.free, key=lambda lid: self.order[lid]):
            ends = self.free[layer_id]
            for i, which, p in ends:
                where[("end", i, which)] = (layer_id, p)
                order.append(("end", i, which))
                uf.add(("end", i, which))
            for a, b in sorted(cKDTree([p for _, _, p in ends]).query_pairs(TOLERANCE_MM)):
                uf.union(("end", *ends[a][:2]), ("end", *ends[b][:2]))
                for end in (ends[a][:2], ends[b][:2]):
                    at_end(end, (widths[ends[a][0]] + widths[ends[b][0]]) / 2.0)

        # strict: a free end on another track's centre-line, between its ends, splits that track
        splits: Dict[int, List[Tuple[float, tuple, float]]] = {}      # track -> (t, key, reach)
        for layer_id, ends in self.free.items():
            tracks = self.layer_tracks[layer_id]
            p_idx, t_idx = self.line_tree[layer_id].query([Point(p) for _, _, p in ends])
            for pk, tk in sorted(zip(p_idx.tolist(), t_idx.tolist())):
                (i, which, p), (j, geom, _) = ends[pk], tracks[tk]
                if j == i:
                    continue
                tt, d = geom.project(p)
                if d <= TOLERANCE_MM and geom.length * tt > TOLERANCE_MM and \
                        geom.length * (1 - tt) > TOLERANCE_MM:
                    splits.setdefault(j, []).append((tt, ("end", i, which), (widths[i] + widths[j]) / 2.0))
                    at_end((i, which), (widths[i] + widths[j]) / 2.0)

        extra_contacts: List[Tuple[int, int]] = []
        junctions: Dict[int, List[Tuple[float, tuple]]] = {}
        for k, join in enumerate(joins):
            if join[0] == "split":                       # ("split", track, t, key, reach)
                uf.add(join[3])
                splits.setdefault(join[1], []).append((join[2], join[3], join[4]))
                if join[3][0] == "anchor":               # the track's junction over a pad or via
                    junctions.setdefault(join[1], []).append((join[2], join[3]))
                else:                                    # another track's end
                    at_end(join[3][1:], join[4])
            elif join[0] == "cross":                     # ("cross", i, ti, j, tj, layer, xy, reach)
                key = ("new", k)
                where[key] = (join[5], join[6])
                order.append(key)
                uf.add(key)
                splits.setdefault(join[1], []).append((join[2], key, join[7]))
                splits.setdefault(join[3], []).append((join[4], key, join[7]))
            else:                                        # ("contact", node, node)
                extra_contacts.append((join[1], join[2]))

        # a cut at a track's end joins that end; cuts within the tolerance of each other are one
        geoms = {i: geom for i, _, geom, _ in live}
        kept: Dict[int, List[Tuple[float, tuple, float]]] = {}
        for j in sorted(splits):
            length, out = geoms[j].length, []
            for t, key, reach in sorted(splits[j], key=lambda c: c[0]):
                if length * t <= TOLERANCE_MM:
                    uf.union(key, ("end", j, 0))
                    at_end((j, 0), reach)
                elif length * (1 - t) <= TOLERANCE_MM:
                    uf.union(key, ("end", j, 1))
                    at_end((j, 1), reach)
                elif out and length * (t - out[-1][0]) <= TOLERANCE_MM:
                    uf.union(key, out[-1][1])
                    out[-1] = (*out[-1][:2], max(out[-1][2], reach))
                else:
                    out.append((t, key, reach))
            kept[j] = out

        # one node per class: its first pad/via node, else a point at its first key
        node_of: Dict[tuple, int] = {}
        for key in sorted(k for k in uf.keys() if k[0] == "anchor"):
            root = uf.find(key)
            if root in node_of:
                extra_contacts.append((node_of[root], key[1]))
            else:
                node_of[root] = key[1]
        for key in order:
            root = uf.find(key)
            if root not in node_of:
                layer_id, xy = where[key]
                node_of[root] = self._node(POINT, layer_id, xy)

        def node(key):
            return node_of[uf.find(key)]

        self.inside: Dict[int, int] = {}
        self.inside_notes: List[str] = []           # rebuilt on each assembly, added once
        self.track_cuts: Dict[int, List[Tuple[float, int]]] = {}
        self.walk_len: Dict[int, float] = {}       # track piece -> mm walked (see _loop_mm)
        self.cut_of: Dict[tuple, float] = {}        # (track, contact) -> the parameter of its one cut
        self.regions: Dict[Tuple[int, int], List[Tuple[float, float]]] = {}
        for i, t, geom, item in live:
            # A pad or via met twice: the cuts in one contact region of the track with its copper
            # (a contact stretch, and the cuts within their reach of it: :meth:`_regions`) are one
            # cut: the track's own end there, else its junction there (a track joined over that
            # copper), else the cut nearest the pad's or via's centre (within the tolerance: the
            # smaller (x, y)), whichever way the track is drawn. In separate regions (the track
            # leaves that copper and comes back) both stay, and the piece between them is a loop
            # on that node.
            start, end = node(("end", i, 0)), node(("end", i, 1))
            inner_cuts = [(tt, node(key), reach) for tt, key, reach in kept.get(i, [])]
            self._regions(i, [(0.0, start, end_reach.get((i, 0), widths[i] / 2.0)), *inner_cuts,
                              (1.0, end, end_reach.get((i, 1), widths[i] / 2.0))])
            own = {c: tt for tt, c in ((1.0, self._contact(i, 1.0, end)),
                                       (0.0, self._contact(i, 0.0, start))) if c is not None}
            inner: List[Tuple[float, int]] = []
            held: Dict[tuple, List[Tuple[XY, float]]] = {}
            for tt, n, _ in inner_cuts:
                c = self._contact(i, tt, n)
                if c is None:
                    inner.append((tt, n))
                elif c not in own:
                    held.setdefault(c, []).append((geom.at(tt), tt))
            for c, tt in own.items():
                self.cut_of[(i, c)] = tt
            # the junctions in each contact, by the pad or via they were made with (pads or vias
            # sharing the node: the last one's counts; two of one pad or via, where a cut outside
            # its stretches links two of them into one region: the one nearest its centre)
            joined: Dict[tuple, Dict[int, List[Tuple[XY, float]]]] = {}
            for tt, key in junctions.get(i, []):
                made = joined.setdefault(self._contact(i, tt, node(key)), {})
                made.setdefault(key[1], []).append((geom.at(tt), tt))
            for c, found in held.items():
                if c in joined:             # the junction's cut (or the one it was merged into)
                    anchor, made = list(joined[c].items())[-1]
                    junction = _nearest(made, self.nodes[anchor].xy_mm)
                    self.cut_of[(i, c)] = min(found, key=lambda f: abs(f[1] - junction))[1]
                else:
                    self.cut_of[(i, c)] = _nearest(found, self.nodes[c[0]].xy_mm)
                inner.append((self.cut_of[(i, c)], c[0]))
            cuts = [(0.0, start)] + sorted(inner) + [(1.0, end)]
            self.track_cuts[i] = cuts
            if len(cuts) == 2 and cuts[0][1] == cuts[1][1] and self._within(cuts[0][1], geom):
                n = self.nodes[cuts[0][1]]
                what = f"pad {n.ref}.{n.pin}" if n.kind == PAD else f"via {n.item}"
                self.inside_notes.append(f"{self.track_label[i][0].upper()}{self.track_label[i][1:]} lies "
                                         f"inside the copper of {what}: part of that node, not an edge.")
                self.inside[i] = cuts[0][1]
                continue
            for (t0, n0), (t1, n1) in zip(cuts, cuts[1:]):
                kw = dict(layer_id=t.layer, width_mm=float(t.width_mm), start_mm=geom.at(t0),
                          end_mm=geom.at(t1))
                if geom.is_arc:
                    kw.update(center_mm=geom.center, radius_mm=geom.r, sweep_rad=geom.sweep * (t1 - t0),
                              mid_mm=geom.at(0.5 * (t0 + t1)))
                kind = ARC if geom.is_arc else TRACK
                eid = self._edge(kind, n0, n1, geom.length * (t1 - t0), item, i, **kw)
                # walked from where its copper leaves a pad's or via's copper at either end
                a = self._held(i, n0, t0)[1] if self.nodes[n0].kind != POINT else t0
                z = self._held(i, n1, t1)[0] if self.nodes[n1].kind != POINT else t1
                self.walk_len[eid] = geom.length * max(min(z, t1) - max(a, t0), 0.0)
        for a, b in sorted(set(extra_contacts)):
            na, nb = self.nodes[a], self.nodes[b]
            self._edge(CONTACT, a, b, 0.0, nb.item, self.anchor_index[b], start_mm=na.xy_mm, end_mm=nb.xy_mm)

    def _within(self, n: int, geom: _Geom) -> bool:
        """Whether the centre-line ``geom`` lies inside pad or via node ``n``'s copper."""
        node = self.nodes[n]
        if node.kind == PAD:
            copper = self.pad_geom[n]
        elif node.kind == VIA:
            copper = Point(node.xy_mm).buffer(self.via_radius[n])
        else:
            return False
        return copper.buffer(TOLERANCE_MM).covers(geom.line())

    # ------------------------------------------------------------------ copper joins
    def _copper_items(self, live) -> Dict[int, List[_Item]]:
        """Per layer, the copper of every track, pad and via of the net, with where it is on the
        graph: a track's cuts (parameter, node), a pad's or via's node."""
        by_layer: Dict[int, List[_Item]] = {}
        for i, t, geom, item in live:
            line = geom.line()
            by_layer.setdefault(t.layer, []).append(_Item(
                TRACK, item, self.track_label[i], line.buffer(t.width_mm / 2.0), float(t.width_mm),
                track=i, geom=geom, line=line, cuts=self.track_cuts[i]))
        for n in self.nodes:
            if n.kind == PAD:
                label = f"pad {n.ref}.{n.pin} on {n.layer}"
            elif n.kind == VIA and self.via_radius[n.id] > 0:
                label = f"via {n.item} on {n.layer}"
            else:
                continue
            # size 0: a pad's or via's copper is its node, walks are measured from its edge
            by_layer.setdefault(n.layer_id, []).append(_Item(n.kind, n.item, label, self._copper_of(n.id),
                                                             0.0, node=n.id))
        return by_layer

    def _copper_joins(self, live) -> List[tuple]:
        """Same-net copper that overlaps on one layer is connected. For every pair of items whose
        copper overlaps (area above the tolerance squared), every place they may touch is a
        candidate (see :meth:`_pair_joins`); a candidate is joined unless the loop it would close
        (the shortest walk through the graph, see :meth:`_along`) is no longer than ``reach``,
        half the two items' sizes added (a track's width; a pad or via 0), e.g. a chamfer's or a
        fan-out's from one pad. Each candidate is judged alone against the strict graph; the
        cuts two joins leave on one track at one pad or via are merged by the same reach in
        :meth:`_assemble` (:meth:`_regions`); other loops only two joins together close stay."""
        self.adj: List[List[Edge]] = [[] for _ in self.nodes]
        self.degree = [0] * len(self.nodes)
        for e in self.edges:
            self.adj[e.a].append(e)
            self.degree[e.a] += 1
            self.degree[e.b] += 1
            if e.b != e.a:
                self.adj[e.b].append(e)
        joins = []
        for layer_id, items in sorted(self._copper_items(live).items(), key=lambda kv: self.order[kv[0]]):
            tree = STRtree([it.copper for it in items])
            a_idx, b_idx = tree.query([it.copper for it in items], predicate="intersects")
            pairs = {(min(a, b), max(a, b)) for a, b in zip(a_idx.tolist(), b_idx.tolist()) if a != b}
            for a, b in sorted(pairs):
                A, B = items[a], items[b]
                inter = A.copper.intersection(B.copper)
                if inter.area <= TOLERANCE_MM ** 2:
                    continue
                joins.extend(self._pair_joins(layer_id, A, B, inter, (A.size + B.size) / 2.0))
        return joins

    def _loop_mm(self, starts: Dict[int, float], targets: Dict[int, float], bound: float) -> float:
        """The shortest walk from ``starts`` (node -> mm already walked) to ``targets`` (node ->
        mm still to walk), when it is no longer than ``bound``; else infinity. A track piece is
        walked only off pad and via copper (``walk_len``: from where its copper stops touching the
        copper of a pad or via at its ends), as the candidate's own track is (:meth:`_along`)."""
        dist = dict(starts)
        heap = [(d, n) for n, d in sorted(starts.items())]
        heapq.heapify(heap)
        best = math.inf
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist[u] or d > bound:
                continue
            if u in targets:
                best = min(best, d + targets[u])
            for e in self.adj[u]:
                v = e.b if e.a == u else e.a
                nd = d + self.walk_len.get(e.id, e.length_mm)
                if nd <= bound and nd < dist.get(v, math.inf):
                    dist[v] = nd
                    heapq.heappush(heap, (nd, v))
        return best if best <= bound else math.inf

    def _along(self, it: _Item, t0: float, t1: Optional[float] = None) -> Dict[int, float]:
        """mm along item ``it``'s centre-line from its stretch [t0, t1] (a point when t1 is None)
        to each of its nodes: to a point, its cut; to a pad or via, the stretch where the item's
        copper touches that copper holding the cut (so the walk starts where the copper leaves
        the pad or via, never straight across to it). A pad or via item is its node, at 0."""
        if it.kind != TRACK:
            return {it.node: 0.0}
        t1 = t0 if t1 is None else t1
        out: Dict[int, float] = {}
        for t, n in it.cuts:
            s0, s1 = (t, t) if self.nodes[n].kind == POINT else self._held(it.track, n, t)
            d = it.geom.length * max(s0 - t1, t0 - s1, 0.0)
            out[n] = min(out.get(n, math.inf), d)
        return out

    def _held(self, i: int, n: int, t: float) -> Tuple[float, float]:
        """The stretch of track ``i`` touching pad or via node ``n``'s copper that holds
        parameter ``t``; (t, t) when none does. A junction is a stretch's own end or a point
        between its ends (:meth:`_junction`), so it is held by the stretch it was made on; the
        tolerance is the one cuts of a track are merged within (:meth:`_assemble`)."""
        slack = TOLERANCE_MM / self.track_geom[i][0].length
        for s0, s1 in self._stretches(i, n):
            if s0 - slack <= t <= s1 + slack:
                return s0, s1
        return t, t

    def _contact(self, i: int, t: float, n: int) -> Optional[tuple]:
        """A cut of track ``i`` at pad or via node ``n``: (n, the contact region holding it, see
        :meth:`_regions`; where no cut lies outside the stretches, the stretch); None at a point."""
        if self.nodes[n].kind == POINT:
            return None
        slack = TOLERANCE_MM / self.track_geom[i][0].length
        for lo, hi in self.regions.get((i, n), ()):
            if lo - slack <= t <= hi + slack:
                return n, (lo, hi)
        return n, self._held(i, n, t)

    def _regions(self, i: int, cuts: Sequence[Tuple[float, int, float]]):
        """The contact regions of track ``i`` with each pad or via it is cut at, from its ``cuts``
        (parameter, node, the reach of the join that made the cut). A cut at a pad or via may lie
        outside the track's contact stretches there: the cut was made by another track whose own
        copper touches that pad or via (a wider stub ending on this track just before the pad, a
        corner there). Such a cut and the stretch (or other such cut) next to it along the track
        are one contact when the walk between them, along the track off that copper, is no
        longer than the cut's reach: the corner-copper rule of :meth:`_copper_joins`, applied to
        the cuts. Two stretches are never joined directly: a track that leaves the copper and
        comes back has two contacts. Kept in ``self.regions`` for (track, node) with such a cut."""
        length = self.track_geom[i][0].length
        outside: Dict[int, List[Tuple[float, float, float]]] = {}
        for t, n, reach in cuts:
            if self.nodes[n].kind != POINT and self._held(i, n, t) == (t, t):
                outside.setdefault(n, []).append((t, t, reach))
        for n, points in outside.items():
            # a stretch has no reach of its own (-1): only a cut outside the stretches links
            spans = sorted([(s0, s1, -1.0) for s0, s1 in self._stretches(i, n)] + points)
            regions: List[Tuple[float, float]] = []
            last = spans[0]
            for k, span in enumerate(spans):
                reach = max(span[2], last[2])
                if k and reach >= 0.0 and length * (span[0] - last[1]) <= reach:
                    regions[-1] = (regions[-1][0], span[1])
                else:
                    regions.append(span[:2])
                last = span
            self.regions[(i, n)] = regions

    def _stretches(self, i: int, n: int) -> List[Tuple[float, float]]:
        """The stretches [t0, t1] of track ``i``'s centre-line within half its width of pad or
        via node ``n``'s copper (where their copper touches), in order. Exact, with no polyline:
        the centre-line (a segment, or the arc's circle) can only enter or leave that distance
        where it is half the width from one edge or corner of the copper's outline (a via: from
        its circle), which is solved in closed form (:meth:`_touch_ends`); between two such
        points the stretch is in or out as its middle is, by :meth:`_copper_distances`. These
        stretches place the junctions, merge the cuts and start the walks."""
        key = (i, n)
        if key not in self.stretch_cache:
            geom, width = self.track_geom[i]
            ts = [0.0] + sorted(set(self._touch_ends(geom, n, width / 2.0))) + [1.0]
            mids = np.array([geom.at(0.5 * (a + b)) for a, b in zip(ts, ts[1:])])
            touching = self._copper_distances(n, mids) <= width / 2.0
            out: List[Tuple[float, float]] = []
            for a, b, held in zip(ts, ts[1:], touching.tolist()):
                if not held:
                    continue
                if out and out[-1][1] == a:
                    out[-1] = (out[-1][0], b)
                else:
                    out.append((a, b))
            self.stretch_cache[key] = out
        return self.stretch_cache[key]

    def _touch_ends(self, geom: _Geom, n: int, h: float) -> List[float]:
        """Every parameter (0..1, ends excluded) where the centre-line ``geom`` may come to
        distance ``h`` of pad or via node ``n``'s copper: where it is ``h`` from a corner of the
        pad's outline, or ``h`` off one of its edges with its foot on that edge (a via: where it
        is radius + ``h`` from the centre). Closed form: a line or a circle against circles and
        parallel lines, worked out relative to the track's start or the arc's centre."""
        if self.nodes[n].kind == PAD:
            p1, p2 = self._pad_edges(n)
            radius = h
        else:
            p1 = p2 = np.array([self.nodes[n].xy_mm])
            radius = self.via_radius[n] + h
        edge = p2 - p1
        length = np.hypot(edge[:, 0], edge[:, 1])
        ok = length > 0.0
        unit = edge[ok] / length[ok, None]
        normal = np.stack([-unit[:, 1], unit[:, 0]], axis=1)
        if not geom.is_arc:
            s = np.array(geom.start)
            d = np.array(geom.end) - s
            with np.errstate(divide="ignore", invalid="ignore"):
                # a corner's (or the via's) circle: |s - v + t d| = radius
                w = s - p1
                a, b, c = d @ d, w @ d, np.einsum("ij,ij->i", w, w) - radius * radius
                root = np.sqrt(b * b - a * c)                    # nan where the line misses it
                ts = [(-b - root) / a, (-b + root) / a]
                # an edge's two parallels at h, where the foot lies on the edge
                w, k = s - p1[ok], normal @ d
                for side in (h, -h):
                    t = (side - np.einsum("ij,ij->i", w, normal)) / k
                    foot = np.einsum("ij,ij->i", w + t[:, None] * d, unit)
                    ts.append(t[(foot >= 0.0) & (foot <= length[ok])])
            t = np.concatenate(ts)
        else:
            c0 = np.array(geom.center)
            pts = []
            with np.errstate(divide="ignore", invalid="ignore"):
                # the arc's circle against a corner's (or the via's) circle
                v = p1 - c0
                dist = np.hypot(v[:, 0], v[:, 1])
                # the chord's foot, `along` from the arc's centre, and its half-length `off`; the
                # products keep their precision on an arc of large radius (no r*r - along*along)
                gap = dist - geom.r
                short = (radius - gap) * (radius + gap) / (2.0 * dist)       # r - along
                along = geom.r - short
                off = np.sqrt(short * (geom.r + along))          # nan where the circles miss
                u = v / dist[:, None]
                perp = np.stack([-u[:, 1], u[:, 0]], axis=1)
                for sign in (1.0, -1.0):
                    pts.append(along[:, None] * u + sign * off[:, None] * perp)
                # the arc's circle against an edge's two parallels at h, the foot on the edge
                for side in (h, -h):
                    q = p1[ok] + side * normal - c0
                    foot0 = np.einsum("ij,ij->i", q, unit)
                    away = q - foot0[:, None] * unit
                    far = np.hypot(away[:, 0], away[:, 1])
                    half = np.sqrt((geom.r - far) * (geom.r + far))
                    for sign in (1.0, -1.0):
                        foot = sign * half - foot0
                        on = (foot >= 0.0) & (foot <= length[ok])
                        pts.append((away + (sign * half)[:, None] * unit)[on])
            p = np.concatenate(pts)
            turn = (np.arctan2(p[:, 1], p[:, 0]) - geom.a0) * (1.0 if geom.sweep > 0 else -1.0)
            t = (turn % (2 * math.pi)) / abs(geom.sweep)
        return t[(t > 0.0) & (t < 1.0)].tolist()            # nan (no meeting) compares False

    def _pad_edges(self, n: int) -> Tuple[np.ndarray, np.ndarray]:
        """The edges (start points, end points) of pad node ``n``'s copper outline."""
        if n not in self.pad_edges:
            rings = [r for g in getattr(self.pad_geom[n], "geoms", [self.pad_geom[n]])
                     for r in (g.exterior, *g.interiors)]
            coords = [shapely.get_coordinates(r) for r in rings]
            self.pad_edges[n] = (np.concatenate([c[:-1] for c in coords]),
                                 np.concatenate([c[1:] for c in coords]))
        return self.pad_edges[n]

    def _copper_distances(self, n: int, points: np.ndarray) -> np.ndarray:
        """Distance from each of ``points`` to pad or via node ``n``'s copper (a pad's: its
        polygon; a via's: its exact circle); 0 inside it."""
        if self.nodes[n].kind == PAD:
            return shapely.distance(self.pad_geom[n], shapely.points(points))
        cx, cy = self.nodes[n].xy_mm
        return np.maximum(np.hypot(points[:, 0] - cx, points[:, 1] - cy) - self.via_radius[n], 0.0)

    def _copper_distance(self, n: int, p: XY) -> float:
        """Distance from ``p`` to pad or via node ``n``'s copper."""
        return float(self._copper_distances(n, np.array([p]))[0])

    def _junction(self, i: int, t0: float, t1: float, centre: XY) -> float:
        """Where track ``i`` joins a pad or via on its contact stretch [t0, t1]: the stretch
        point nearest the centre: its projection when that lies in the stretch, else the nearer
        end of the stretch (an arc may wrap round; as near within the tolerance: the smaller
        (x, y)), which is returned as :meth:`_stretches` gave it, so the junction lies in its
        stretch by construction."""
        geom = self.track_geom[i][0]
        t, _ = geom.project(centre)
        if t0 <= t <= t1:
            return t
        return _nearest([(geom.at(v), v) for v in (t0, t1)], centre)

    def _copper_of(self, n: int):
        """A pad's or via node's copper on its layer."""
        if self.nodes[n].kind == PAD:
            return self.pad_geom[n]
        return Point(self.nodes[n].xy_mm).buffer(self.via_radius[n])

    def _pair_joins(self, layer_id: int, A: _Item, B: _Item, inter, reach: float) -> List[tuple]:
        """The joins of two items whose copper overlaps.
        Two tracks: every end of one inside the other's copper, at its nearest point of that
        centre-line (an assumption each, with the end's distance off it); every crossing of their
        centre-lines that is not that same contact (within ``reach`` of a point already joined
        for the pair: a joined end, the point it joined at, either track's point of an earlier
        crossing or closest-points join); and each part of their overlap holding neither, at the
        centre-lines' closest points there (an ``overlap`` issue each; when those points, and
        each one's projection on the other centre-line, are further apart than ``reach``, only
        the copper as drawn overlaps: no join, a ``near_miss`` issue). A track and a pad or via:
        each contact stretch of the track (:meth:`_stretches`), at its point nearest their centre
        (:meth:`_junction`; an issue, which names the cut kept for that stretch, see
        :meth:`_assemble`); where only the polygons drawn for an arc's copper overlap theirs and
        no stretch exists, the exact copper does not touch: no join, a ``near_miss`` issue. Two
        pads or vias: a contact (an issue). A candidate whose loop is no longer than ``reach`` is
        left out (:meth:`_copper_joins`), except a free track end (a point touching nothing else):
        it touches copper, so it is always joined."""
        if A.kind == TRACK and B.kind == TRACK:
            joins: List[tuple] = []
            kept: List[XY] = []
            seen: List[XY] = []
            for one, other in ((A, B), (B, A)):
                for which, p in ((0, one.geom.start), (1, one.geom.end)):
                    d = other.geom.distance(p)
                    if d > other.size / 2.0 + TOLERANCE_MM:
                        continue
                    seen.append(p)
                    t = other.geom.nearest_t(p)
                    n = one.cuts[0][1] if which == 0 else one.cuts[-1][1]
                    free = self.nodes[n].kind == POINT and self.degree[n] == 1
                    if not free and self._loop_mm({n: 0.0}, self._along(other, t), reach) <= reach:
                        continue
                    self.assumptions.append(
                        f"The end of {one.label} at {_fmt(p)} lies inside the copper of {other.label}, "
                        f"off its centre-line by distance_mm = {round(d, 9)}: joined at the nearest "
                        f"point of that centre-line, {_fmt(other.geom.at(t))}.")
                    joins.append(("split", other.track, t, ("end", one.track, which), reach))
                    kept += [p, other.geom.at(t)]
            crossings = _crossings(A, B)
            seen += crossings
            meets = [(x, x, True) for x in crossings]
            slack = max(TOLERANCE_MM, 0.01 * reach)
            for part in _parts(inter):
                if not any(part.distance(Point(q)) <= slack for q in seen):
                    pa, pb = _closest(A, B, part.buffer(reach))
                    meets.append((pa, pb, False))
            for pa, pb, crossing in meets:
                ta, tb = A.geom.nearest_t(pa), B.geom.nearest_t(pb)
                xa, xb = A.geom.at(ta), B.geom.at(tb)
                if any(math.dist(xa, q) <= reach or math.dist(xb, q) <= reach for q in kept):
                    continue                                   # that same contact, joined already
                if self._loop_mm(self._along(A, ta), self._along(B, tb), reach) <= reach:
                    continue
                gap = math.dist(xa, xb)
                if not crossing and gap > reach + TOLERANCE_MM:
                    # The copper as drawn (an arc's chords) overlaps, but these two points, found
                    # from the polygons, are further apart than the reach: each is projected onto
                    # the other centre-line (exact, and never further), and the nearer pair kept.
                    for ua, ub in ((A.geom.nearest_t(xb), tb), (ta, B.geom.nearest_t(xa))):
                        if math.dist(A.geom.at(ua), B.geom.at(ub)) < gap:
                            ta, tb, xa, xb = ua, ub, A.geom.at(ua), B.geom.at(ub)
                            gap = math.dist(xa, xb)
                if not crossing and gap > reach + TOLERANCE_MM:
                    self._issue(NEAR_MISS, f"The copper drawn for {A.label} overlaps that of {B.label} at "
                                f"{_fmt(xa)}, but their centre-lines are {round(gap, 6)} mm apart there, "
                                f"more than half their widths added ({round(reach, 6)} mm): the exact copper "
                                "does not touch (an arc is drawn as a polygon of chords, which reaches past "
                                "the arc on its inner side by up to the chords' sagitta): NOT joined there",
                                layer_id, xa, (A.item, B.item), gap)
                    continue
                what = "centre-lines cross" if crossing else \
                    f"copper overlaps, centre-lines {round(gap, 6)} mm apart"
                self._issue(OVERLAP, f"{A.label} and {B.label}: {what} at {_fmt(xa)}, where neither ends: "
                            "joined there (connected by copper; unusual routing)", layer_id, xa,
                            (A.item, B.item), gap)
                joins.append(("cross", A.track, ta, B.track, tb, layer_id, xa, reach))
                kept += [xa, xb]
            return joins
        if A.kind == TRACK or B.kind == TRACK:
            track, anchor = (A, B) if A.kind == TRACK else (B, A)
            centre = self.nodes[anchor.node].xy_mm
            stretches = self._stretches(track.track, anchor.node)
            if not stretches:              # the copper as drawn overlaps, the exact copper does not
                p = inter.representative_point()
                why = " (an arc is drawn as a polygon of chords, which reaches past the arc on its " \
                      "inner side by up to the chords' sagitta)" if track.geom.is_arc else ""
                self._issue(NEAR_MISS, f"The copper drawn for {track.label} overlaps {anchor.label} at "
                            f"{_fmt((p.x, p.y))}, but the track's exact copper does not touch it{why}: "
                            "NOT joined there", layer_id, (p.x, p.y), (track.item, anchor.item))
                return []
            joins = []
            for t0, t1 in stretches:
                if self._loop_mm(self._along(track, t0, t1), {anchor.node: 0.0}, reach) <= reach:
                    continue
                t = self._junction(track.track, t0, t1, centre)
                self.over_joins.append((len(self.issues), layer_id, track, anchor, t))
                self.issues.append(self._over_issue(layer_id, track, anchor, track.geom.at(t)))
                joins.append(("split", track.track, t, ("anchor", anchor.node), reach))
            return joins
        if self._loop_mm({A.node: 0.0}, {B.node: 0.0}, reach) <= reach:
            return []
        p = inter.representative_point()
        self._issue(OVERLAP, f"The copper of {A.label} and of {B.label} overlaps: joined (connected by "
                    "copper; unusual routing)", layer_id, (p.x, p.y), (A.item, B.item))
        return [("contact", A.node, B.node)]

    # ------------------------------------------------------------------ issues
    def _zones(self, zones):
        for z in zones:
            layer_ids = sorted((lid for lid, polys in z.filled.items() if polys),
                               key=lambda lid: self.order.get(lid, -1))
            names = ", ".join(self.layers[lid].name if lid in self.layers else str(lid) for lid in layer_ids)
            label = z.name or z.id
            self._issue(ZONE, f"Zone {label} on the net ({names or 'not filled'}): zones are not part of the "
                        "SI graph in 0.6, its copper is ignored", layer_ids[0] if layer_ids else None,
                        items=(z.id,))

    def _dangling(self):
        degree = [0] * len(self.nodes)
        for e in self.edges:
            degree[e.a] += 1
            degree[e.b] += 1
        last_edge = {}
        for e in self.edges:
            last_edge[e.a] = last_edge[e.b] = e
        for n in self.nodes:
            if n.kind == POINT and degree[n.id] == 1:
                e = last_edge[n.id]
                self._issue(DANGLING_END, f"The end of {self.track_label[e.index]} at {_fmt(n.xy_mm)} "
                            "touches nothing", n.layer_id, n.xy_mm, (e.item,))

    def _coincident(self, live):
        """Nodes at the same XY on different layers that no via or plated pad joins there."""
        if len(self.nodes) < 2:
            return
        tree = cKDTree([n.xy_mm for n in self.nodes])
        uf = _UnionFind(len(self.nodes))
        for a, b in tree.query_pairs(TOLERANCE_MM):
            uf.union(a, b)
        clusters: Dict[int, List[int]] = {}
        for n in self.nodes:
            clusters.setdefault(uf.find(n.id), []).append(n.id)
        joined = _UnionFind(len(self.nodes))
        for e in self.edges:
            if e.kind in BARREL_KINDS or e.kind == CONTACT:
                joined.union(e.a, e.b)
        for ids in self.unplated:                    # reported once, as unplated_pad
            for n in ids[1:]:
                joined.union(ids[0], n)
        tracks_at: Dict[int, List[str]] = {}
        for e in self.edges:
            if e.kind in TRACK_KINDS:
                for n in (e.a, e.b):
                    tracks_at.setdefault(n, []).append(e.item)
        for members in clusters.values():
            if len({self.nodes[m].layer_id for m in members}) < 2:
                continue
            groups: Dict[int, List[int]] = {}
            for m in members:
                groups.setdefault(joined.find(m), []).append(m)
            if len(groups) < 2:
                continue
            first = self.nodes[min(members)]
            parts, items = [], []
            for g in sorted(groups.values()):
                layers = sorted({self.nodes[m].layer_id for m in g}, key=lambda lid: self.order[lid])
                what = sorted({w for m in g for w in ([self.nodes[m].item] if self.nodes[m].item
                                                      else tracks_at.get(m, []))})
                parts.append(f"{'/'.join(self.layers[lid].name for lid in layers)} ({', '.join(what)})")
                items += what
            self._issue(COINCIDENT_XY, f"At {_fmt(first.xy_mm)} the net has copper on "
                        + " and on ".join(parts) + " at the same point, but no via or plated pad joins these "
                        "layers there: NOT connected there", first.layer_id, first.xy_mm,
                        tuple(dict.fromkeys(items)))

    def _loops(self):
        uf = _UnionFind(len(self.nodes))
        for e in self.edges:
            if not uf.union(e.a, e.b):
                what = self.track_label.get(e.index, f"{e.kind} {e.item}") if e.kind in TRACK_KINDS \
                    else f"{e.kind} {e.item}"
                a, b = self.nodes[e.a], self.nodes[e.b]
                self._issue(LOOP, f"{what} closes a loop (between {_fmt(a.xy_mm)} on {a.layer} and "
                            f"{_fmt(b.xy_mm)} on {b.layer}): more than one path joins its ends",
                            e.layer_id if e.layer_id is not None else a.layer_id, e.start_mm, (e.item,))

    def _islands(self, graph: NetGraph):
        pieces = graph.components()
        if len(pieces) < 2:
            return
        words = []
        for piece in pieces:
            pads = sorted(dict.fromkeys(f"{graph.nodes[n].ref}.{graph.nodes[n].pin}" for n in piece
                                        if graph.nodes[n].kind == PAD))
            words.append("[" + (", ".join(pads) if pads else "no pad") + "]")
        self._issue(ISLANDS, f"The net's copper is in {len(pieces)} pieces not joined to each other: "
                    + " | ".join(words))
