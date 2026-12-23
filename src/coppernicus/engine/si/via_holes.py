"""The clearance hole of one via in a plane.

A line over such a hole, or beside its rim, faces no plane for a few tenths of a millimetre. That is no
slot and no plane's end: the hole closes around the via, and what couples there can be estimated over its
length. So it is told apart (:meth:`ViaHoles.at`): the hole of ONE barrel (a via or a plated pad), closed,
about round (:data:`ROUND`), with no other copper in it. Holes grown together, a slot, a plane's end and a
hole with a track in it are not one."""

from __future__ import annotations

import math
import weakref
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

import shapely
from kipi.core.geometry.copper import poly_to_shapely
from kipi.core.model.board import BoardSnapshot
from shapely.geometry import LineString, Point, Polygon

#: A clearance hole's furthest edge is at most this many times as far from the barrel's centre as its nearest
#: one (a square one: 1.42).
ROUND = 1.5
#: Copper that reaches less than this into a hole (mm) only touches its edge.
TOUCH_MM = 1e-3
#: How far around a stretch :meth:`ViaHoles.around` looks for the hole it lies in (mm).
REACH_MM = 1.0


class ViaHole(NamedTuple):
    """The hole in a plane of ``plane_net`` on layer ``layer_id`` around a barrel of ``net`` (``item``: its
    id); ``polygon``: seen from above, the via's pad included."""
    net: str
    item: str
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
            for t in snap.tracks:
                if t.layer == layer_id:
                    way = [p for p in (t.start, t.mid, t.end) if p is not None]
                    items.append((t.net, t.id, LineString(way).buffer(0.5 * t.width_mm), False))
            self._layers[layer_id] = items, shapely.STRtree([x[2] for x in items])
        return self._layers[layer_id]

    def at(self, layer_id: int, plane_nets: Iterable[str], around, reach_mm: float) -> List[ViaHole]:
        """The clearance holes in the planes of ``plane_nets`` on the layer that come within ``reach_mm`` of
        ``around`` (a shape seen from above) and end within three times that."""
        x0, y0, x1, y1 = around.bounds
        near = shapely.box(x0 - reach_mm, y0 - reach_mm, x1 + reach_mm, y1 + reach_mm)
        frame = shapely.box(x0 - 3 * reach_mm, y0 - 3 * reach_mm, x1 + 3 * reach_mm, y1 + 3 * reach_mm)
        items, tree = self._on(layer_id)
        here = [items[i] for i in tree.query(frame, predicate="intersects")]
        out: List[ViaHole] = []
        for plane in sorted(set(plane_nets)):
            copper = [shapely.intersection(g, frame) for net, _, g, zone in here
                      if zone and net == plane]
            if not copper:
                continue
            open_ = shapely.difference(frame, shapely.union_all(copper))
            # Without what is thinner than twice TOUCH_MM: KiCad's fill joins a hole to its outline by a slit.
            open_ = open_.buffer(-TOUCH_MM, join_style="mitre").buffer(TOUCH_MM, join_style="mitre")
            for free in shapely.get_parts(open_):
                if free.geom_type != "Polygon" or not free.intersects(near) or free.interiors or (
                        shapely.distance(free, frame.exterior) <= TOUCH_MM):
                    continue
                got = self._one_via(layer_id, plane, free, here)
                if got is not None:
                    out.append(got)
        return out

    def around(self, layer_id: int, plane_nets: Iterable[str], points: Sequence[Tuple[float, float]]
               ) -> Optional[ViaHole]:
        """The clearance hole in a plane of ``plane_nets`` on the layer that holds the whole stretch of line
        ``points`` (seen from above), no longer than the hole is across; None: no such hole."""
        line = LineString(points)
        for hole in self.at(layer_id, plane_nets, line, REACH_MM):
            if line.length <= hole.extent_mm + TOUCH_MM and hole.polygon.buffer(2 * TOUCH_MM).covers(line):
                return hole
        return None

    def _one_via(self, layer_id: int, plane: str, free: Polygon, here: list) -> Optional[ViaHole]:
        inside = [self._barrels[i] for i in self._barrel_tree.query(free, predicate="contains")]
        inside = [b for b in inside if b[3] is None or layer_id in b[3]]
        if len(inside) != 1 or not inside[0][0] or inside[0][0] == plane:
            return None
        net, item, xy, _ = inside[0]
        if max(math.dist(xy, p) for p in free.exterior.coords) > ROUND * free.exterior.distance(Point(xy)):
            return None
        core = free.buffer(-TOUCH_MM)
        if any(x_item != item and g.intersects(core) for _, x_item, g, _ in here):
            return None
        return ViaHole(net, item, layer_id, plane, free)


_KEPT: Dict[int, Tuple[weakref.ref, ViaHoles]] = {}


def via_holes(snapshot: BoardSnapshot) -> ViaHoles:
    """The board's :class:`ViaHoles`, kept as long as the snapshot is."""
    got = _KEPT.get(id(snapshot))
    if got is None or got[0]() is not snapshot:
        key = id(snapshot)
        got = _KEPT[key] = (weakref.ref(snapshot, lambda _: _KEPT.pop(key, None)), ViaHoles(snapshot))
    return got[1]
