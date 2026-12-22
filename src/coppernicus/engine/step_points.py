"""Points that hold the body of a STEP file (ISO 10303-21), read without a CAD library.

A STEP file's ``CARTESIAN_POINT``s alone do not give the body's box: they include the centres of
arcs and the origins of planes, which can lie far outside it, and a cylinder has points on one side
only. So the body's edges are read: both ends of each ``EDGE_CURVE``, points along its arc when it
is a circle, an ellipse or a B-spline (a trimmed spline's whole curve). An edgeless
faceted body gives its polygons' points. Each part of an assembly is put where the assembly places
it. A file with none of these gives all its points, with a note.

A face that bulges past all of its edges is not seen; the seam edge of a cylinder, a cone or a
sphere is an edge, so those are.
"""

from __future__ import annotations

import math
import re
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy.interpolate import BSpline

ARC_STEP = 2 * math.pi / 64               # points along an arc: within 0.12 % of its radius

_ENTITY = re.compile(rb"#(\d+)\s*=\s*((?:[^;']|'[^']*')*);")
_REF = re.compile(rb"#(\d+)")
_NAME = re.compile(rb"\s*([A-Z0-9_]+)\s*\(")
_STRING = re.compile(rb"'[^']*'")
_NUMBER = re.compile(rb"[-+]?(?:\d+\.?\d*|\.\d+)(?:[Ee][-+]?\d+)?")
_NUMBERS = re.compile(rb"\(([-+.,\sEe]*\d[-+.,\sEe\d]*)\)")        # a list of plain numbers
_DEGREE = re.compile(rb"\bB_SPLINE_CURVE(?:_WITH_KNOTS)?\s*\(\s*(?:''\s*,\s*)?(\d+)\s*,")
_INCH = re.compile(rb"CONVERSION_BASED_UNIT\s*\(\s*'INCH", re.IGNORECASE)
_METRE = re.compile(rb"SI_UNIT\s*\(\s*(\$|\.[A-Z]+\.)\s*,\s*\.METRE\.\s*\)")
_PREFIX_MM = {b"$": 1000.0, b".CENTI.": 10.0, b".MILLI.": 1.0, b".MICRO.": 1e-3}
_WITH_TRANSFORM = b"REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION"


class StepError(ValueError):
    """Why a STEP file gives no points."""


class _File:
    def __init__(self, data: bytes):
        if b"ISO-10303-21" not in data[:4096]:
            raise StepError("it is not a STEP file")
        found = _METRE.search(data)
        if _INCH.search(data):
            self.unit = 25.4
        elif found is not None and found.group(1) in _PREFIX_MM:
            self.unit = _PREFIX_MM[found.group(1)]
        else:
            raise StepError("its STEP length unit is not recognized")
        self.text: Dict[int, bytes] = {}
        self.by_name: Dict[bytes, List[int]] = {}
        for m in _ENTITY.finditer(data):
            number, text = int(m.group(1)), _STRING.sub(b"''", m.group(2))      # names hold no data
            name = _NAME.match(text)
            self.text[number] = text
            self.by_name.setdefault(name.group(1) if name else b"", []).append(number)

    def name(self, number: int) -> bytes:
        m = _NAME.match(self.text.get(number, b""))
        return m.group(1) if m else b""

    def refs(self, number: int) -> List[int]:
        return [int(r) for r in _REF.findall(self.text.get(number, b""))]

    def numbers(self, number: int) -> List[float]:
        """The plain numbers of an entity, its references left out."""
        body = _REF.sub(b"", self.text.get(number, b""))
        return [float(x) for x in _NUMBER.findall(body[body.find(b"("):])]

    def triple(self, number: int) -> np.ndarray:
        """A CARTESIAN_POINT's or a DIRECTION's three numbers."""
        v = self.numbers(number)
        if len(v) != 3:
            raise StepError("its coordinates cannot be read")
        return np.array(v)

    def frame(self, number: int) -> Tuple[np.ndarray, np.ndarray]:
        """An AXIS2_PLACEMENT_3D as (its x, y, z axes as columns, its origin)."""
        refs = self.refs(number)
        # The axis and the reference direction are optional ($).
        fields = self.text.get(number, b"").rstrip(b" )").split(b",")
        given = [bool(_REF.search(f)) for f in fields[-2:]]
        rest = iter(refs[1:])
        z = self.triple(next(rest)) if given[0] else np.array([0.0, 0.0, 1.0])
        x = self.triple(next(rest)) if given[1] else np.array([1.0, 0.0, 0.0])
        z = z / np.linalg.norm(z)
        x = x - (x @ z) * z
        if np.linalg.norm(x) < 1e-9:                        # no usable reference direction
            x = np.eye(3)[int(np.argmin(np.abs(z)))]
            x = x - (x @ z) * z
        x = x / np.linalg.norm(x)
        return np.column_stack([x, np.cross(z, x), z]), self.triple(refs[0])

    # ------------------------------------------------------------------ edges
    def edge(self, number: int) -> List[np.ndarray]:
        """Points whose hull holds an EDGE_CURVE."""
        a, b, curve = self.refs(number)[:3]
        ends = [self.triple(self.refs(v)[0]) for v in (a, b)]
        name = self.name(curve)
        while name in (b"SURFACE_CURVE", b"SEAM_CURVE", b"INTERSECTION_CURVE", b"TRIMMED_CURVE"):
            curve = self.refs(curve)[0]                     # the curve in space
            name = self.name(curve)
        if name in (b"CIRCLE", b"ELLIPSE"):
            forward = b".F." not in self.text[number]
            return ends + self.arc(curve, *(ends if forward else ends[::-1]), closed=a == b)
        if b"B_SPLINE_CURVE" in self.text.get(curve, b"") or name == b"BEZIER_CURVE":
            ends += self.spline(curve)
        elif name == b"POLYLINE":
            ends += [self.triple(p) for p in self.refs(curve)]
        return ends

    def arc(self, curve: int, start: np.ndarray, end: np.ndarray, closed: bool) -> List[np.ndarray]:
        axes, origin = self.frame(self.refs(curve)[0])
        radii = self.numbers(curve)
        rx, ry = radii[0], radii[-1]

        def angle(p):
            x, y, _ = axes.T @ (p - origin)
            return math.atan2(y / ry, x / rx)
        a0 = angle(start)
        turn = 2 * math.pi if closed else (angle(end) - a0) % (2 * math.pi)
        t = a0 + np.linspace(0.0, turn, max(2, math.ceil(turn / ARC_STEP) + 1))
        return list(origin + np.outer(rx * np.cos(t), axes[:, 0]) + np.outer(ry * np.sin(t), axes[:, 1]))

    def spline(self, curve: int) -> List[np.ndarray]:
        """Points along a B-spline, weighted or not; its poles when its knots cannot be read."""
        text = _REF.sub(b"", self.text[curve])
        poles = np.array([self.triple(p) for p in self.refs(curve) if self.name(p) == b"CARTESIAN_POINT"])
        degree = _DEGREE.search(text)
        lists = [[float(x) for x in _NUMBER.findall(m)] for m in _NUMBERS.findall(text)]
        if degree is None or len(lists) < 2 or len(lists[0]) != len(lists[1]):
            return list(poles)
        k, knots = int(degree.group(1)), np.repeat(lists[1], np.array(lists[0], dtype=int))
        weights = lists[2] if len(lists) > 2 else [1.0] * len(poles)
        if len(knots) != len(poles) + k + 1 or len(weights) != len(poles) or min(weights) <= 0:
            return list(poles)
        w = np.array(weights)[:, None]
        t = np.linspace(knots[k], knots[-k - 1], max(65, 8 * len(poles)))
        out = BSpline(knots, np.hstack([poles * w, w]), k)(t)
        return list(out[:, :3] / out[:, 3:])

    def points(self, numbers: Sequence[int]) -> np.ndarray:
        """Of these entities, the edges' points, else the polygons'."""
        out: List[np.ndarray] = []
        for n in numbers:
            if self.name(n) == b"EDGE_CURVE":
                out += self.edge(n)
        if not out:
            out = [self.triple(p) for n in numbers if self.name(n) == b"POLY_LOOP" for p in self.refs(n)]
        return np.array(out).reshape(-1, 3)

    # ------------------------------------------------------------------ assemblies
    def below(self, number: int) -> List[int]:
        """Every entity ``number`` leads to."""
        seen, todo = {number}, [number]
        while todo:
            for r in self.refs(todo.pop()):
                if r not in seen and r in self.text:
                    seen.add(r)
                    todo.append(r)
        return sorted(seen)

    def placed_points(self) -> Optional[np.ndarray]:
        """The points of an assembly, each part's where it is placed; None when the file has no
        placements that can be followed."""
        same: Dict[int, List[int]] = {}                     # a representation -> its equals
        parents: Dict[int, List[tuple]] = {}                # -> (the one it is placed in, R, t)
        for n in self.by_name.get(b"SHAPE_REPRESENTATION_RELATIONSHIP", []):
            a, b = self.refs(n)[:2]
            same.setdefault(a, []).append(b)
            same.setdefault(b, []).append(a)
        for n, text in self.text.items():
            if _WITH_TRANSFORM not in text:
                continue
            child, parent, move = self.refs(n)[:3]
            if self.name(move) != b"ITEM_DEFINED_TRANSFORMATION":
                return None
            here, there = self.refs(move)[:2]
            if here not in self.refs(child) and here in self.refs(parent):
                child, parent = parent, child               # some writers give them the other way
            (r0, t0), (r1, t1) = self.frame(here), self.frame(there)
            turn = r1 @ r0.T
            parents.setdefault(child, []).append((parent, turn, t1 - turn @ t0))
        if not parents:
            return None

        def group(rep: int) -> set:
            seen, todo = {rep}, [rep]
            while todo:
                for r in same.get(todo.pop(), ()):
                    if r not in seen:
                        seen.add(r)
                        todo.append(r)
            return seen

        def places(rep: int, above: frozenset) -> List[tuple]:
            """Every (R, t) that puts ``rep`` in the whole."""
            mine = group(rep)
            if mine & above:
                raise StepError("its STEP assembly contains itself")
            out = [(turn @ r, turn @ t + shift)
                   for m in mine for parent, r, t in parents.get(m, ())
                   for turn, shift in places(parent, above | mine)]
            return out or [(np.eye(3), np.zeros(3))]
        out = []
        for name, numbers in self.by_name.items():
            # A CONTEXT_DEPENDENT_SHAPE_REPRESENTATION is a placement, not a shape.
            if not name.endswith(b"SHAPE_REPRESENTATION") or name.startswith(b"CONTEXT_DEPENDENT"):
                continue
            for rep in numbers:
                points = self.points(self.below(rep))
                if len(points):
                    out += [points @ turn.T + shift for turn, shift in places(rep, frozenset())]
        return np.concatenate(out) if out else None


def step_points(data: bytes) -> Tuple[np.ndarray, str]:
    """((n, 3) points in mm whose hull holds the body, a note or ""). Raises :class:`StepError`
    (or another ValueError, for numbers it cannot read)."""
    f = _File(data)
    try:
        points = f.placed_points() if _WITH_TRANSFORM in data else None
        note = ""
        if points is None:
            points = f.points([*f.by_name.get(b"EDGE_CURVE", []), *f.by_name.get(b"POLY_LOOP", [])])
            if _WITH_TRANSFORM in data or b"MAPPED_ITEM" in data:
                note = "the placements inside its STEP assembly are not applied"
    except (IndexError, KeyError, StopIteration, ZeroDivisionError):
        raise StepError("its STEP edges cannot be read") from None
    if not len(points):
        # Points of two coordinates are a surface's parameters, not positions.
        rows = [f.numbers(n) for n in f.by_name.get(b"CARTESIAN_POINT", [])]
        points = np.array([r for r in rows if len(r) == 3], dtype=float).reshape(-1, 3)
        note = "its STEP file has no edges: the box is that of all its points, construction points included"
    return points * f.unit, note
