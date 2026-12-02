"""Zone fills of one net that meet only along an edge, joined as the one copper KiCad takes them for.

KiCad's same-net priority knockout cuts a lower-priority zone's fill along a higher one's, so the
two fills meet edge to edge. Their edges match only as far as the board's 1 nm coordinates let
them: each knockout vertex is rounded to the grid on its own, a fraction of a nanometre off the
other fill's edge, either way. The union of the two fills (KiPI's copper of the net on that layer)
then keeps gaps narrower than a nanometre between them: slits open at one end and slivers closed
at both (hole rings). The mesher nodes the copper on a 1 nm grid (KiPI's ``NODING_GRID_MM``), where
neither closes:

- a slit stays a cut in the copper: the current goes round its end, more drop, a current-crowding
  spot at the end;
- a sliver ring collapses on the grid while its hole seed (checked on the exact geometry) stays,
  in copper: the mesher's hole flood from it empties the fills around it, but what the pads'
  outlines enclose. Copper lost without a word, or "no copper path" when a pad is cut off.

:func:`join_touching_fills` closes those gaps where the fills of one net on one layer touch: their
union is closed by the grid, ``ε`` = :data:`~coppernicus.results.GEOMETRY_RESOLUTION_MM` (grown by
ε and shrunk back, mitred: every gap narrower than 2ε fills, every other edge and corner comes
back where it was), and the closed copper goes to the largest of those zones; the others' fills on
that layer are emptied (every reader adds a net's fills up by layer). Where closing changes
nothing, fills that meet cleanly or stay apart, the board stays exactly as read.
See docs/technical.md#zone-fills-that-meet-along-an-edge.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Tuple

import numpy as np
import shapely
from kipi.core.geometry.copper import poly_to_shapely, shapely_to_polys
from kipi.core.model.board import BoardSnapshot, Zone

from coppernicus.results import GEOMETRY_RESOLUTION_MM

EPS_MM = GEOMETRY_RESOLUTION_MM


def join_touching_fills(snapshot: BoardSnapshot) -> List[str]:
    """Join the fills of one net on one layer that touch, closing the gaps between them narrower
    than 2 nm, where that changes the copper's shape. The snapshot is changed in place; returns
    one note per (net, layer) joined, for the board's warnings."""
    by_key: Dict[Tuple[str, int], List[Zone]] = defaultdict(list)
    for z in snapshot.zones:
        if not z.net:
            continue
        for lid, polys in z.filled.items():
            if polys:
                by_key[(z.net, lid)].append(z)
    order = {c.id: i for i, c in enumerate(snapshot.stackup.copper)}
    notes = []
    for (net, lid) in sorted(by_key, key=lambda k: (k[0], order.get(k[1], len(order)))):
        zones = by_key[(net, lid)]
        if len(zones) < 2:
            continue
        geoms = [_fill(z, lid) for z in zones]
        for group in _touching(geoms):
            joined = _join([geoms[i] for i in group])
            if joined is None:
                continue
            keep = max(group, key=lambda i: geoms[i].area)
            for i in group:
                zones[i].filled[lid] = shapely_to_polys(joined) if i == keep else []
            name = snapshot.stackup.layer(lid).name
            priorities = ", ".join(str(p) for p in sorted({zones[i].priority for i in group}))
            notes.append(
                f"{net} on {name}: {len(group)} zone fills meet only along an edge (zone "
                f"priorities {priorities}), where their edges match only to within a nanometre: "
                f"joined as one copper, as KiCad takes them, closing the gaps between them "
                f"narrower than twice the board's 1 nm grid; on that grid they would cut the copper "
                f"or empty the zones (docs/technical.md#zone-fills-that-meet-along-an-edge).")
    if notes:
        snapshot.invalidate_index()
    return notes


def _fill(zone: Zone, lid: int):
    parts = [g for g in (poly_to_shapely(p) for p in zone.filled[lid]) if g is not None]
    return shapely.union_all(parts)


def _touching(geoms) -> List[List[int]]:
    """The groups of two or more fills that touch (within ε), each through the others."""
    parent = list(range(len(geoms)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    a, b = shapely.STRtree(geoms).query(geoms, predicate="dwithin", distance=EPS_MM)
    for i, j in zip(a.tolist(), b.tolist()):
        if i != j:
            parent[root(i)] = root(j)
    groups: Dict[int, List[int]] = defaultdict(list)
    for i in range(len(geoms)):
        groups[root(i)].append(i)
    return [g for g in groups.values() if len(g) > 1]


def _join(geoms):
    """The fills' union closed by ε, or None where closing changes nothing: no fewer parts, no
    fewer hole rings, no outline shorter by more than the grid."""
    union = shapely.union_all(geoms)
    closed = union.buffer(EPS_MM, join_style="mitre").buffer(-EPS_MM, join_style="mitre")
    if (_count(closed) < _count(union) or _rings(closed) < _rings(union)
            or union.length - closed.length > EPS_MM):
        return closed
    return None


def _parts(g):
    return list(getattr(g, "geoms", [g]))


def _count(g) -> int:
    return len([p for p in _parts(g) if not p.is_empty])


def _rings(g) -> int:
    return int(np.sum([len(p.interiors) for p in _parts(g) if not p.is_empty]))
