"""Points that hold the body of a STEP file (ISO 10303-21), read without a CAD library.

A STEP file's ``CARTESIAN_POINT``s alone do not give the body's box: they include the centres of
arcs and the origins of planes, which can lie far outside it, and a cylinder has points on one side
only. So the body's edges are read: both ends of each ``EDGE_CURVE``, points along its arc when it
is a circle, an ellipse or a B-spline (a trimmed spline's whole curve). An edgeless
faceted body gives its polygons' points. A whole sphere without an edge (a BGA's ball) gives points all
over it. Each part of an assembly is put where the assembly places it; a representation that belongs to no
product (a second one of the same solid, for the drawing's notes) is left out. A file with none of these
gives all its points, with a note.

Another face that bulges past all of its edges is not seen; the seam edge of a cylinder, a cone or a
sphere is an edge, so those are.

A board and its models are often someone else's files, so nothing here may take long or much memory
whatever the file holds: it is scanned once, every count is bounded, and a :class:`Budget` ends a read
that takes too long. A file over a bound gives no points, with the reason.
"""

from __future__ import annotations

import math
import re
import time
from itertools import islice
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy.interpolate import BSpline

ARC_STEP = 2 * math.pi / 64               # points along an arc: within 0.12 % of its radius
FACES = (b"ADVANCED_FACE", b"FACE_SURFACE")
PRODUCTS = (b"PRODUCT_DEFINITION", b"PRODUCT_DEFINITION_WITH_ASSOCIATED_DOCUMENTS")


def _sphere(steps: int = 24) -> np.ndarray:
    """Points of the unit sphere on its meridians, the six on the axes among them: within 1.7 % of the
    radius in every direction."""
    up, around = np.meshgrid(np.linspace(0, math.pi, steps // 2 + 1), np.arange(steps) * 2 * math.pi / steps)
    p = np.column_stack([(np.sin(up) * np.cos(around)).ravel(), (np.sin(up) * np.sin(around)).ravel(),
                         np.cos(up).ravel()])
    return np.unique(p.round(12), axis=0)


_SPHERE = _sphere()

# The bounds of one file. The largest model of KiCad 10's library has 9 MB, 0.2 million entities and 0.6
# million points, and is read in about a second.
MAX_ENTITIES = 2_000_000
MAX_STRINGS = 5_000_000
MAX_POINTS = 5_000_000
MAX_PLACEMENTS = 50_000                   # of its assembly's parts, over every level
MAX_DEPTH = 50                            # levels of its assembly
MAX_DEGREE = 32                           # of a spline: its evaluation goes with the square
MAX_SECONDS = 20.0

_HEAD = re.compile(rb"#(\d{1,12})\s*=")
_STOP = re.compile(rb"[;']|/\*")
_REF = re.compile(rb"#(\d{1,12})(?!\d)")
_NAME = re.compile(rb"\s*([A-Z0-9_]+)\s*\(")
_STRING = re.compile(rb"'[^']*'")
_COMMENT = re.compile(rb"('[^']*')|/\*.*?\*/", re.DOTALL)
_NUMBER = re.compile(rb"[-+]?(?:\d+\.?\d*|\.\d+)(?:[Ee][-+]?\d+)?")
_NUMBERS = re.compile(rb"\(([-+.,\sEe]*\d[-+.,\sEe\d]*)\)")        # a list of plain numbers
_DEGREE = re.compile(rb"\bB_SPLINE_CURVE(?:_WITH_KNOTS)?\s*\(\s*(?:''\s*,\s*)?(\d+)\s*,")
_INCH = re.compile(rb"CONVERSION_BASED_UNIT\s*\(\s*'INCH", re.IGNORECASE)
_METRE = re.compile(rb"SI_UNIT\s*\(\s*(\$|\.[A-Z]+\.)\s*,\s*\.METRE\.\s*\)")
_PREFIX_MM = {b"$": 1000.0, b".CENTI.": 10.0, b".MILLI.": 1.0, b".MICRO.": 1e-3}
_WITH_TRANSFORM = b"REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION"


class StepError(ValueError):
    """Why a STEP file gives no points."""


class Budget:
    """What reading one 3D model file may take. ``check`` is called now and then and may raise, to
    cancel the read."""

    def __init__(self, check: Optional[Callable[[], None]] = None):
        self.check = check
        self.start = self.asked = time.monotonic()
        self.n_points = self.n_places = 0

    def tick(self) -> None:
        """To call before every piece of work that a file can repeat."""
        now = time.monotonic()
        if now - self.start > MAX_SECONDS:
            raise StepError(f"reading it takes more than {MAX_SECONDS:g} s")
        if self.check is not None and now - self.asked > 0.1:
            self.asked = now
            self.check()

    def points(self, n: int) -> None:
        """``n`` more points are about to be made."""
        self.n_points += n
        if self.n_points > MAX_POINTS:
            raise StepError(f"it gives more than {MAX_POINTS:,} points")
        self.tick()

    def place(self) -> None:
        """One more placement of a part of an assembly."""
        self.n_places += 1
        if self.n_places > MAX_PLACEMENTS:
            raise StepError(f"its STEP assembly places parts more than {MAX_PLACEMENTS:,} times")
        self.tick()


class _File:
    def __init__(self, data: bytes, budget: Budget):
        self.budget = budget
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
        self.strings = 0
        at = 0
        while (head := _HEAD.search(data, at)) is not None:
            at = self.end(data, head.end())
            if len(self.text) >= MAX_ENTITIES:
                raise StepError(f"it has more than {MAX_ENTITIES:,} STEP entities")
            number = int(head.group(1))
            text = data[head.end():at]
            if b"/*" in text:
                text = _COMMENT.sub(lambda m: m.group(1) or b" ", text)
            text = _STRING.sub(b"''", text)                                    # names hold no data
            name = _NAME.match(text)
            self.text[number] = text
            self.by_name.setdefault(name.group(1) if name else b"", []).append(number)

    def end(self, data: bytes, at: int) -> int:
        """Where the entity whose text starts at ``at`` ends: its ``;`` outside strings and comments."""
        while True:
            self.budget.tick()
            stop = _STOP.search(data, at)
            if stop is not None and stop.group() == b";":
                return stop.start()
            self.strings += 1
            if self.strings > MAX_STRINGS:
                raise StepError(f"it has more than {MAX_STRINGS:,} strings")
            close = -1
            if stop is not None:
                mark = b"'" if stop.group() == b"'" else b"*/"
                close, at = data.find(mark, stop.end()), len(mark)
            if close < 0:                           # stop here: to try the next # would be quadratic
                raise StepError("it is cut short or damaged: a STEP entity in it does not end")
            at += close

    def name(self, number: int) -> bytes:
        m = _NAME.match(self.text.get(number, b""))
        return m.group(1) if m else b""

    def refs(self, number: int, most: Optional[int] = None) -> List[int]:
        """The entities one names, in order; the first ``most`` only (a damaged list can be very long)."""
        found = _REF.finditer(self.text.get(number, b""))
        return [int(m.group(1)) for m in islice(found, most)]

    def numbers(self, number: int) -> List[float]:
        """The plain numbers of an entity, its references left out."""
        body = _REF.sub(b"", self.text.get(number, b""))
        return [float(x) for x in _NUMBER.findall(body[body.find(b"("):])]

    def triple(self, number: int) -> np.ndarray:
        """A CARTESIAN_POINT's or a DIRECTION's three numbers."""
        self.budget.tick()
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
    def edge(self, number: int) -> np.ndarray:
        """(n, 3) points whose hull holds an EDGE_CURVE."""
        a, b, curve = self.refs(number, 3)
        ends = np.array([self.triple(self.refs(v, 1)[0]) for v in (a, b)])
        name, seen = self.name(curve), {curve}
        while name in (b"SURFACE_CURVE", b"SEAM_CURVE", b"INTERSECTION_CURVE", b"TRIMMED_CURVE"):
            curve = self.refs(curve, 1)[0]                  # the curve in space
            if curve in seen:
                raise StepError("a curve in it refers to itself")
            seen.add(curve)
            self.budget.tick()
            name = self.name(curve)
        more = None
        if name in (b"CIRCLE", b"ELLIPSE"):
            forward = b".F." not in self.text[number]
            more = self.arc(curve, *(ends if forward else ends[::-1]), closed=a == b)
        elif b"B_SPLINE_CURVE" in self.text.get(curve, b"") or name == b"BEZIER_CURVE":
            more = self.spline(curve)
        elif name == b"POLYLINE":
            more = self.triples(self.refs(curve))
        return ends if more is None or not len(more) else np.concatenate([ends, more])

    def triples(self, numbers: Sequence[int]) -> np.ndarray:
        self.budget.points(len(numbers))
        return np.array([self.triple(p) for p in numbers]).reshape(-1, 3)

    def arc(self, curve: int, start: np.ndarray, end: np.ndarray, closed: bool) -> np.ndarray:
        axes, origin = self.frame(self.refs(curve, 1)[0])
        radii = self.numbers(curve)
        rx, ry = radii[0], radii[-1]

        def angle(p):
            x, y, _ = axes.T @ (p - origin)
            return math.atan2(y / ry, x / rx)
        a0 = angle(start)
        turn = 2 * math.pi if closed else (angle(end) - a0) % (2 * math.pi)
        t = a0 + np.linspace(0.0, turn, max(2, math.ceil(turn / ARC_STEP) + 1))
        self.budget.points(len(t))
        return origin + np.outer(rx * np.cos(t), axes[:, 0]) + np.outer(ry * np.sin(t), axes[:, 1])

    def spline(self, curve: int) -> np.ndarray:
        """Points along a B-spline, weighted or not; its poles, whose hull holds it, when its knots
        cannot be read or do not fit them."""
        text = _REF.sub(b"", self.text[curve])
        poles = self.triples([p for p in self.refs(curve) if self.name(p) == b"CARTESIAN_POINT"])
        degree = _DEGREE.search(text)
        lists = [[float(x) for x in _NUMBER.findall(m)] for m in _NUMBERS.findall(text)]
        if degree is None or len(degree.group(1)) > 3 or len(lists) < 2 or len(lists[0]) != len(lists[1]):
            return poles
        k, times, weights = int(degree.group(1)), lists[0], lists[2] if len(lists) > 2 else [1.0] * len(poles)
        # The sum before the knots are repeated: a file may ask for any number of them.
        if (k > MAX_DEGREE or min(times) < 1 or sum(times) != len(poles) + k + 1
                or not all(n.is_integer() for n in times) or len(weights) != len(poles) or min(weights) <= 0):
            return poles
        knots = np.repeat(lists[1], np.array(times, dtype=int))
        w = np.array(weights)[:, None]
        n = max(65, 8 * len(poles))
        self.budget.points(n)
        out = BSpline(knots, np.hstack([poles * w, w]), k)(np.linspace(knots[k], knots[-k - 1], n))
        return out[:, :3] / out[:, 3:]

    def points(self, numbers: Sequence[int]) -> np.ndarray:
        """Of these entities, the edges' points and the whole spheres', else the polygons'."""
        out: List[np.ndarray] = []
        balls = b"SPHERICAL_SURFACE" in self.by_name
        for n in numbers:
            name = self.name(n)
            if name == b"EDGE_CURVE":
                self.budget.points(2)
                out.append(self.edge(n))
            elif balls and name in FACES:
                out += self.ball(n)
        if not out:
            out = [self.triples(self.refs(n)) for n in numbers if self.name(n) == b"POLY_LOOP"]
        return np.concatenate(out) if out else np.zeros((0, 3))

    def ball(self, face: int) -> List[np.ndarray]:
        """The points of a face that is a whole sphere: its bounds are vertices, no edges."""
        self.budget.tick()
        *bounds, surface = self.refs(face)
        if self.name(surface) != b"SPHERICAL_SURFACE":
            return []
        for b in bounds:
            self.budget.tick()
            if any(self.name(r) != b"VERTEX_LOOP" for r in self.refs(b, 1)):
                return []
        self.budget.points(len(_SPHERE))
        return [self.triple(self.refs(self.refs(surface, 1)[0], 1)[0]) + self.numbers(surface)[-1] * _SPHERE]

    # ------------------------------------------------------------------ assemblies
    def product_shapes(self) -> Dict[int, List[int]]:
        """Each PRODUCT_DEFINITION with the representations of its shape. One defined for something else
        (an aspect of the shape, a property) is nobody's body."""
        out: Dict[int, List[int]] = {}
        for n in self.by_name.get(b"SHAPE_DEFINITION_REPRESENTATION", []):
            self.budget.tick()
            shape, rep = self.refs(n, 2)
            if self.name(shape) == b"PRODUCT_DEFINITION_SHAPE":
                for r in self.refs(shape, 1):
                    if self.name(r) in PRODUCTS:
                        out.setdefault(r, []).append(rep)
        return out

    def uses(self) -> Dict[int, Tuple[int, int]]:
        """Each placement's relationship -> the products it is of: (the assembly, its component)."""
        out: Dict[int, Tuple[int, int]] = {}
        for n in self.by_name.get(b"CONTEXT_DEPENDENT_SHAPE_REPRESENTATION", []):
            self.budget.tick()
            relation, *shape = self.refs(n, 2)
            for use in self.refs(shape[0], 1) if shape else ():
                if self.name(use) == b"NEXT_ASSEMBLY_USAGE_OCCURRENCE" and len(self.refs(use, 2)) == 2:
                    out[relation] = tuple(self.refs(use, 2))
        return out

    def below(self, number: int) -> List[int]:
        """Every entity ``number`` leads to."""
        seen, todo = {number}, [number]
        while todo:
            self.budget.tick()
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
            a, b = self.refs(n, 2)
            same.setdefault(a, []).append(b)
            same.setdefault(b, []).append(a)

        groups: Dict[int, set] = {}

        def group(rep: int) -> set:
            if rep in groups:
                return groups[rep]
            seen, todo = {rep}, [rep]
            while todo:
                self.budget.tick()
                for r in same.get(todo.pop(), ()):
                    if r not in seen:
                        seen.add(r)
                        todo.append(r)
            groups.update(dict.fromkeys(seen, seen))
            return seen
        # Equal representations share one set: its id stands for them all.
        shapes = {p: {id(group(r)) for r in reps} for p, reps in self.product_shapes().items()}
        uses, bodies = self.uses(), set().union(*shapes.values())

        def is_of(rep: int, product: int) -> bool:
            return id(group(rep)) in shapes.get(product, ())
        for n, text in self.text.items():
            if _WITH_TRANSFORM not in text:
                continue
            self.budget.tick()
            child, parent, move = self.refs(n, 3)
            if self.name(move) != b"ITEM_DEFINED_TRANSFORMATION":
                return None
            here, there = self.refs(move, 2)
            # The two are listed in either order: the products say which is the part.
            whole, part = uses.get(n, (0, 0))
            known = is_of(child, part) and is_of(parent, whole)
            if not known and is_of(child, whole) and is_of(parent, part):
                child, parent, here, there, known = parent, child, there, here, True
            if here not in self.refs(child) and here in self.refs(parent):
                if known:
                    here, there = there, here
                else:
                    child, parent = parent, child
            bodies |= {id(group(child)), id(group(parent))}
            (r0, t0), (r1, t1) = self.frame(here), self.frame(there)
            turn = r1 @ r0.T
            parents.setdefault(child, []).append((parent, turn, t1 - turn @ t0))
        if not parents:
            return None

        def places(rep: int, above: frozenset, depth: int) -> List[tuple]:
            """Every (R, t) that puts ``rep`` in the whole."""
            if depth > MAX_DEPTH:
                raise StepError(f"its STEP assembly has more than {MAX_DEPTH} levels")
            self.budget.tick()
            mine = group(rep)
            if mine & above:
                raise StepError("its STEP assembly contains itself")
            out = []
            for m in mine:
                for parent, r, t in parents.get(m, ()):
                    for turn, shift in places(parent, above | mine, depth + 1):
                        self.budget.place()
                        out.append((turn @ r, turn @ t + shift))
            return out or [(np.eye(3), np.zeros(3))]
        out = []
        for name, numbers in self.by_name.items():
            # A CONTEXT_DEPENDENT_SHAPE_REPRESENTATION is a placement, not a shape.
            if not name.endswith(b"SHAPE_REPRESENTATION") or name.startswith(b"CONTEXT_DEPENDENT"):
                continue
            for rep in numbers if not shapes else [r for r in numbers if id(group(r)) in bodies]:
                points = self.points(self.below(rep))
                for turn, shift in places(rep, frozenset(), 0) if len(points) else ():
                    self.budget.points(len(points))
                    out.append(points @ turn.T + shift)
        return np.concatenate(out) if out else None


def step_points(data: bytes, budget: Optional[Budget] = None) -> Tuple[np.ndarray, str]:
    """((n, 3) points in mm whose hull holds the body, a note or ""). Raises :class:`StepError`
    (or another exception, for numbers it cannot read)."""
    f = _File(data, budget or Budget())
    try:
        points = f.placed_points() if _WITH_TRANSFORM in data else None
        note = ""
        if points is None:
            points = f.points([n for name in (b"EDGE_CURVE", b"POLY_LOOP", *FACES)
                               for n in f.by_name.get(name, [])])
            if _WITH_TRANSFORM in data or b"MAPPED_ITEM" in data:
                note = "the placements inside its STEP assembly are not applied"
    except (IndexError, KeyError, StopIteration, ZeroDivisionError):
        raise StepError("its STEP edges cannot be read") from None
    if not len(points):
        # Points of two coordinates are a surface's parameters, not positions.
        numbers = f.by_name.get(b"CARTESIAN_POINT", [])
        f.budget.points(len(numbers))
        rows = [f.numbers(n) for n in numbers]
        points = np.array([r for r in rows if len(r) == 3], dtype=float).reshape(-1, 3)
        note = "its STEP file has no edges: the box is that of all its points, construction points included"
    return points * f.unit, note
