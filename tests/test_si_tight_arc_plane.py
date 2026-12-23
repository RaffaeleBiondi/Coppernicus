"""A line's plane under a tight arc, whose cut stops at the arc's centre: it is looked up on the board
(``engine.si.sections._faced_mm``), and nothing that is solved changes. Synthetic boards only."""

from __future__ import annotations

import math

import pytest
from shapely.geometry import Point, box

from coppernicus.engine import synthetic as SY
from coppernicus.engine.si import extract as X
from coppernicus.engine.si import sections as SEC
from coppernicus.engine.si.coupled import coupled_geometry
from coppernicus.engine.si.sections import PathCutter, line_heights
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.synthetic import IN1, IN2, B, F

R, WIDTH = 0.15, 0.13
PLANE = box(-10.0, -10.0, 30.0, 30.0)
#: The arc's centre, and the point past it that is 0.1 mm from the centre.
CX, CY = 10.0, R
_M = (CX + R * math.sin(math.pi / 4), CY - R * math.cos(math.pi / 4))
LINE = {"A": [(F, ((0.0, 0.0), (CX, 0.0), ((CX, 0.0), _M, (CX + R, CY)), (CX + R, 10.0)))]}


def routed(*holes, vias=(), net="GND"):
    """(board, graph, path) of the line over ``net``'s plane on In1.Cu without ``holes``."""
    def extra(b):
        solid = PLANE
        for h in holes:
            solid = solid.difference(h)
        b.zone(net, IN1, solid)
        for name, x, y in (("GND", 25.0, -5.0), *vias):                # GND is on every board
            b.via(name, x, y, layers=(F, IN1, IN2, B))
    snap = SY.lines_board("arc", LINE, planes=(), width={"A": WIDTH}, extra=extra)
    g = net_graph(snap, "A")
    return snap, g, g.path(*(g.pad_nodes(*pin)[0].id for pin in (("D1", "1"), ("R1", "1"))))


def cutter(*holes, **kw):
    """The line's cutter; GND is the only confirmed reference."""
    return PathCutter(*routed(*holes, **kw), ("GND",), SY.si_materials())


def arc(c):
    """The heights along the arc piece only."""
    (off, length), = [(o, e.length_mm) for e, _, o in c.track_pieces if e.kind == SEC.ARC]
    return [h for h in line_heights(c, ("A",)) if h.start_mm < off + length - 1e-6 and h.end_mm > off + 1e-6]


def test_a_solid_plane_under_a_tight_arc_is_found():
    c = cutter()
    assert any(i.kind == SEC.TIGHT_ARC for i in c.default.issues)
    straight = [h for h in line_heights(c, ("A",)) if h.arc_mm is None]
    mine = [h for h in arc(c) if h.arc_mm is not None]
    assert mine and all(h.found for h in line_heights(c, ("A",)))
    assert {h.arc_mm for h in mine} == {h.height_mm for h in straight}


#: Past the centre, within one height of the line: a slot, and the plane's end.
SLOT = box(CX - 1.5, CY + 0.02, CX - 0.03, CY + 0.06)
END = box(-20.0, CY + 0.02, CX - 0.03, 40.0)


@pytest.mark.parametrize("make", [
    lambda: cutter(SLOT), lambda: cutter(END),
    lambda: cutter(net="PWR"),                                           # a plane, but of no confirmed net
    lambda: cutter(PLANE),                                               # none at all
], ids=["slot", "plane_end", "not_confirmed", "none"])
def test_a_plane_that_is_not_whole_there_is_still_none(make):
    assert any(not h.found and h.rim is None for h in arc(make()))


def test_over_a_vias_hole_the_holes_own_rule_holds():
    """The hole of a via outside the bend reaches 0.05 mm past the arc's middle; past the centre the plane is
    whole. With a slot through the hole it is no via's hole."""
    at = (CX + 0.42, CY - 0.42)
    hole, vias = Point(at).buffer(0.5, quad_segs=32), [("V", *at)]
    mine = arc(cutter(hole, vias=vias))
    assert any(h.bare_rim and h.rim.nets == ("V",) for h in mine) and all(h.found or h.bare_rim for h in mine)
    slot = box(at[0], at[1] - 0.05, 25.0, at[1] + 0.05)
    assert any(not h.found and h.rim is None for h in arc(cutter(hole, slot, vias=vias)))


@pytest.mark.parametrize("holes", [(), (SLOT,), (END,)], ids=["whole", "slot", "end"])
def test_nothing_solved_changes(holes, monkeypatch, tmp_path):
    """The line extracted with and without the look at the board: every segment and every cut's values and key
    are the same; only the text on the missing plane goes, where the plane is whole."""
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path))

    def run():
        return X.extract_channel(*routed(*holes), ("GND",), SY.si_materials(),
                                 settings=X.ExtractorSettings(quick=True))
    new = run()
    monkeypatch.setattr(SEC, "_faced_mm", lambda *a, **k: None)
    old = run()
    assert new.segments and [x.cut.key for x in new.segments] == [x.cut.key for x in old.segments]
    assert {k: v.cache_key for k, v in new.cuts.items()} == {k: v.cache_key for k, v in old.cuts.items()}
    for a, b in zip(new.segments, old.segments, strict=True):
        assert (a.start_mm, a.end_mm, a.window_mm) == (b.start_mm, b.end_mm, b.window_mm)
        for name in ("c_f_per_m", "l_h_per_m", "estimate_pct", "z_line_ohm"):
            assert repr(getattr(a.extraction, name)) == repr(getattr(b.extraction, name))
    (was,) = [i.message for i in old.issues if i.kind == X.FAR_PLANE_WINDOW]
    now = [i.message for i in new.issues if i.kind == X.FAR_PLANE_WINDOW]
    assert "faces no plane" in was and now == ([was] if holes else [])
    assert [i for i in new.issues if i.kind != X.FAR_PLANE_WINDOW] == [
        i for i in old.issues if i.kind != X.FAR_PLANE_WINDOW]


def test_a_coupled_line_with_a_tight_arc_has_the_same_cuts(monkeypatch):
    """A neighbour round the outside of the bend, on the same centre: the sections' spans and cuts are the
    same, only their errors can be relied on."""
    out, mid = R + 0.4, (R + 0.4) * math.sin(math.pi / 4)
    near = {**LINE, "B": [(F, ((0.0, -0.4), (CX, -0.4), ((CX, -0.4), (CX + mid, CY - mid), (CX + out, CY)),
                               (CX + out, 10.0)))]}

    def found():
        snap = SY.lines_board("two", near, plane=(-10.0, -10.0, 30.0, 30.0), width={"A": WIDTH, "B": WIDTH})
        lines = {}
        for k, n in enumerate(near, start=1):
            g = net_graph(snap, n)
            ends = (g.pad_nodes(*pin)[0].id for pin in ((f"D{k}", "1"), (f"R{k}", "1")))
            lines[n] = [PathCutter(snap, g, g.path(*ends), ("GND",), SY.si_materials())]
        return coupled_geometry(lines)
    new = found()
    monkeypatch.setattr(SEC, "_faced_mm", lambda *a, **k: None)
    old = found()

    def cuts(x):
        return [(s.spans, s.length_mm, *(c and c.key for c in (s.cut_start, s.cut, s.cut_end)),
                 [(q.length_mm, q.cut.key) for q in s.lumps]) for s in x.sections]
    assert new.sections and cuts(new) == cuts(old)
    assert any(s.unsure for s in old.sections) and not any(s.unsure for s in new.sections)
    assert [t for t in old.issues if "faces no plane" not in t] == list(new.issues)
