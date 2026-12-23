"""The clearance hole of one via, or of a few whose holes have grown together, in a plane.

A line over such a hole, or beside its rim, faces no plane for a few tenths of a millimetre. That is no
slot and no plane's end: the hole closes around the via, and what couples there can be estimated over its
length. So it is told apart (:meth:`ViaHoles.at`): closed, about round (:data:`ROUND`), with one barrel (a via
or a plated pad) and no other copper in it. The holes of up to :data:`MOST_VIAS` neighbours may have grown
together: the opening is then their round holes (circles to the nearest edge) and the webs between them that
the fill left out for being too thin (:data:`WEB_MM`), and nothing more; a web that is there keeps two holes.
Copper of the plane's net that touches the plane on that layer at the hole's edge (a stitching via's pad) is
the plane around the hole, not copper in it. More vias, a slot (between two vias too), a plane's end and a
hole with a track in it are no such hole."""

from __future__ import annotations

import math
import weakref
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

import shapely
from kipi.core.geometry.copper import poly_to_shapely
from kipi.core.model.board import BoardSnapshot
from shapely.geometry import LineString, Point, Polygon

from coppernicus.engine.si.topology import board_tracks

#: A clearance hole's furthest edge is at most this many times as far from the barrel's centre as its nearest
#: one (a square one: 1.42).
ROUND = 1.5
#: The most vias whose clearance holes may have grown together: a row of more cuts the plane like a slot.
MOST_VIAS = 3
#: The widest web between two holes (mm) that a fill leaves out: KiCad's default minimum width of a zone's
#: copper. The board model does not hold the zone's own width.
WEB_MM = 0.25
#: What the two rules above assume, for the texts.
JOINED_HOLES = (f"the holes of up to {MOST_VIAS} neighbouring vias count as one where the plane has no "
                f"copper between them and that web would be at most {WEB_MM:g} mm wide (KiCad's default "
                "minimum width of a zone's copper, not the zone's own)")
#: How far a filled plane's edge may be from its exact shape (mm): arcs drawn as straight pieces.
_FILL_TOL_MM = 0.01
#: Copper that reaches less than this into a hole (mm) only touches its edge.
TOUCH_MM = 1e-3
#: How far around a stretch :meth:`ViaHoles.around` looks for the hole it lies in (mm).
REACH_MM = 1.0
#: How far one via's hole is followed to its end, over the reach; and a row's as a whole, where each via's own
#: hole keeps the first limit.
_LOOK, _LOOK_ROW = 3, 6


class ViaHole(NamedTuple):
    """The hole in a plane of ``plane_net`` on layer ``layer_id`` around the barrels ``items`` (their ids) of
    ``nets`` (each net once, sorted); ``polygon``: seen from above, the vias' pads included."""
    nets: Tuple[str, ...]
    items: Tuple[str, ...]
    layer_id: int
    plane_net: str
    polygon: Polygon

    @property
    def extent_mm(self) -> float:
        """The hole's largest size across."""
        x0, y0, x1, y1 = shapely.minimum_bounding_circle(self.polygon).bounds
        return max(x1 - x0, y1 - y0)


class ViaHoles:
    """The clearance holes of a board, looked for where they are asked."""

    def __init__(self, snapshot: BoardSnapshot):
        self._snap = weakref.ref(snapshot)
        self._layers: Dict[int, tuple] = {}
        self._clips: Dict[tuple, object] = {}
        # Every barrel: net, id, centre, the layers it goes through (None: all).
        self._barrels: List[Tuple[str, str, Tuple[float, float], Optional[frozenset]]] = [
            (v.net, v.id or f"via#{i}", tuple(v.position), frozenset(v.layers))
            for i, v in enumerate(snapshot.vias)] + [
            (p.net, p.id or p.label, tuple(p.position), None) for p in snapshot.pads if p.pad_type == "pth"]
        self._barrel_tree = shapely.STRtree([Point(b[2]) for b in self._barrels])

    def _on(self, layer_id: int) -> tuple:
        """The layer's copper: (net, id, shape, whether a zone's) of each, and their tree."""
        if layer_id not in self._layers:
            snap, items = self._snap(), []
            for z in snap.zones:
                items += [(z.net, z.id, g, True) for q in z.filled.get(layer_id, ())
                          if (g := poly_to_shapely(q)) is not None and not g.is_empty]
            for p in snap.pads:
                items += [(p.net, p.id or p.label, g, False) for q in p.shapes.get(layer_id, ())
                          if (g := poly_to_shapely(q)) is not None and not g.is_empty]
            for i, v in enumerate(snap.vias):
                if layer_id in v.layers and v.pad_diameter(layer_id) > 0:
                    items.append((v.net, v.id or f"via#{i}",
                                  Point(v.position).buffer(0.5 * v.pad_diameter(layer_id)), False))
            for t in board_tracks(snap):
                if t.layer == layer_id:
                    way = [p for p in (t.start, t.mid, t.end) if p is not None]
                    items.append((t.net, t.id, LineString(way).buffer(0.5 * t.width_mm), False))
            self._layers[layer_id] = items, shapely.STRtree([x[2] for x in items])
        return self._layers[layer_id]

    def copper(self, layer_id: int, nets: Iterable[str], frame: Polygon):
        """The copper of ``nets`` on the layer in ``frame``; kept."""
        ask = layer_id, tuple(sorted(nets)), frame.bounds
        if ask not in self._clips:
            items, tree = self._on(layer_id)
            near = [items[i] for i in tree.query(frame, predicate="intersects")]
            self._clips[ask] = shapely.union_all([shapely.intersection(x[2], frame) for x in near
                                                  if x[0] in ask[1]])
        return self._clips[ask]

    def at(self, layer_id: int, plane_nets: Iterable[str], around, reach_mm: float) -> List[ViaHole]:
        """The clearance holes in the planes of ``plane_nets`` on the layer that come within ``reach_mm`` of
        ``around`` (a shape seen from above) and end within :data:`_LOOK` times that (a row of vias:
        :data:`_LOOK_ROW`)."""
        near, look, frame = (shapely.box(*(v + side * d for v, side in zip(around.bounds, (-1, -1, 1, 1))))
                             for d in (reach_mm, _LOOK * reach_mm, _LOOK_ROW * reach_mm))
        items, tree = self._on(layer_id)
        here = [items[i] for i in tree.query(frame, predicate="intersects")]
        out: List[ViaHole] = []
        for plane in sorted(set(plane_nets)):
            copper = [shapely.intersection(g, frame) for net, _, g, zone in here
                      if zone and net == plane]
            if not copper:
                continue
            solid = shapely.union_all(copper)
            open_ = shapely.difference(frame, solid)
            # Without what is thinner than twice TOUCH_MM: KiCad's fill joins a hole to its outline by a slit.
            open_ = open_.buffer(-TOUCH_MM, join_style="mitre").buffer(TOUCH_MM, join_style="mitre")
            for free in shapely.get_parts(open_):
                if free.geom_type != "Polygon" or not free.intersects(near) or free.interiors or (
                        shapely.distance(free, frame.exterior) <= TOUCH_MM):
                    continue
                got = self._of_vias(layer_id, plane, free, [
                    x for x in here if x[0] != plane or not x[2].intersects(solid)])
                if got is not None and self._ends(got, near, look, _LOOK * reach_mm):
                    out.append(got)
        return out

    def _ends(self, hole: ViaHole, near: Polygon, look: Polygon, most_mm: float) -> bool:
        """Whether one via's hole ends inside ``look``; of a row, each via's own round hole that comes into
        ``near`` does, and none is more than ``most_mm`` across."""
        own = [hole.polygon]
        if len(hole.items) > 1:
            own = [Point(b[2]).buffer(hole.polygon.exterior.distance(Point(b[2])))
                   for b in self._barrels if b[1] in hole.items]
            if any(x.bounds[2] - x.bounds[0] > most_mm for x in own):
                return False
        inner = look.buffer(-TOUCH_MM, join_style="mitre")
        return all(inner.contains(x) for x in own if x.intersects(near))

    def around(self, layer_id: int, plane_nets: Iterable[str], points: Sequence[Tuple[float, float]]
               ) -> Optional[ViaHole]:
        """The clearance hole in a plane of ``plane_nets`` on the layer that holds the whole stretch of line
        ``points`` (seen from above), no longer than the hole is across; None: no such hole."""
        line = LineString(points)
        for hole in self.at(layer_id, plane_nets, line, REACH_MM):
            if line.length <= hole.extent_mm + TOUCH_MM and hole.polygon.buffer(2 * TOUCH_MM).covers(line):
                return hole
        return None

    def _of_vias(self, layer_id: int, plane: str, free: Polygon, here: list) -> Optional[ViaHole]:
        inside = [self._barrels[i] for i in self._barrel_tree.query(free, predicate="contains")]
        inside = sorted((b for b in inside if b[3] is None or layer_id in b[3]), key=lambda b: b[:3])
        if not 1 <= len(inside) <= MOST_VIAS or any(not b[0] or b[0] == plane for b in inside):
            return None
        if not _about_round(free, [b[2] for b in inside]):
            return None
        items, core = tuple(b[1] for b in inside), free.buffer(-TOUCH_MM)
        if any(item not in items and g.intersects(core) for _, item, g, _ in here):
            return None
        return ViaHole(tuple(sorted({b[0] for b in inside})), items, layer_id, plane, free)


def _about_round(free: Polygon, centres: Sequence[Tuple[float, float]]) -> bool:
    """Whether ``free`` is the round hole of the one centre, or those of several and the webs too thin to be
    filled between them, and nothing more (module docstring)."""
    clear = [free.exterior.distance(Point(c)) for c in centres]
    if len(centres) == 1:
        return max(math.dist(centres[0], p) for p in free.exterior.coords) <= ROUND * clear[0]
    holes = shapely.union_all([Point(c).buffer(r, quad_segs=64) for c, r in zip(centres, clear)])
    # Copper narrower than WEB_MM between the holes: what closing them by half of it adds.
    filled = holes.buffer(0.5 * WEB_MM, quad_segs=64).buffer(-0.5 * WEB_MM, quad_segs=64)
    return bool(filled.buffer(_FILL_TOL_MM).covers(free))


_KEPT: Dict[int, Tuple[weakref.ref, ViaHoles]] = {}


def via_holes(snapshot: BoardSnapshot) -> ViaHoles:
    """The board's :class:`ViaHoles`, kept as long as the snapshot is."""
    got = _KEPT.get(id(snapshot))
    if got is None or got[0]() is not snapshot:
        key = id(snapshot)
        got = _KEPT[key] = (weakref.ref(snapshot, lambda _: _KEPT.pop(key, None)), ViaHoles(snapshot))
    return got[1]
