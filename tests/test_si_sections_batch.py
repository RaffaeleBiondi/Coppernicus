"""SI sections, performance pass: the batched cut evaluation, the shared copper and walks, and the
batched cuts of the path cutter give the same sections, cuts and keys as the cut-by-cut walk.

The reference is the walk as it was: :func:`sections._evaluate` called once per cut, in the walk's
order (``sections._BATCHED = False``). The batched walk evaluates the same cuts, at the same
positions, with the same floating-point operations on the same operands (only how many cuts one
NumPy call computes changes), so the comparison here is EXACT: ``==`` on every position, interval
end, cut, section, region, issue, assumption and warning, and on every key, with no tolerance.
(Global constraint 9 asks for tolerances; the brief allows exact values when stated, and exact is
what "identical" means here: the criterion is bit-identity, so exact ``==`` meets constraint 9.
The one difference ``==`` cannot see: an interval end that is exactly zero may come out as -0.0
where the reference has 0.0 or the reverse, both being 0 to ``==``, to the keys, which quantize,
and to every later comparison.)

The boards: every board of Task 1.4's invariants (``ALL`` in test_si_sections.py: straight, via,
layer change, stub and T branches, series part, arcs with a tight arc, no reference, trap, width
step, neighbour, plane edge across an arc), the reference-plane holes and split planes of Task
1.6b, the rotated neighbour with a via beside the line (tangent round ends and discs), floating
copper, a stackup whose layers have different default windows, and a dense board made here (a
pour around the line with a long outline, a plane with rows of clearance holes, neighbours
parallel, diverging and crossing, vias of other nets), each walked both ways at the default
window and at 1, 2, 4 and 8 times it (the windows the extractor's growth asks for).
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import replace

import numpy as np
import pytest
import shapely
from shapely.geometry import LineString, Point, box

from coppernicus.engine import synthetic as syn
from coppernicus.engine.si import extract
from coppernicus.engine.si import sections as sec
from coppernicus.engine.si.stackup import (
    DEFAULTS,
    Dielectric,
    Material,
    SiStackup,
    SubLayer,
    default_window_mm,
)
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.synthetic import IN1, IN2, B, F, SyntheticBoard

REFS = ("GND",)


# ---------------------------------------------------------------------- boards

def _stackup_materials(thicknesses):
    names = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
    src = "synthetic SI stackup (test)"
    er = Material(syn.AC_ER, "board", src, DEFAULTS["fr4_epsilon_r"].typical_range)
    tand = Material(0.02, "board", src, DEFAULTS["fr4_loss_tangent"].typical_range)
    return SiStackup(tuple(Dielectric(f"dielectric {i}", (names[i - 1], names[i]),
                                      (SubLayer(t, "FR4", er, tand),)) for i, t in enumerate(thicknesses, 1)))


UNEQUAL = (0.1, 0.2, 0.3)       # F.Cu, In2.Cu and B.Cu lines get 3, 6 and 9 mm default windows


def unequal_layer_change_board():
    """:func:`syn.layer_change_board`'s line on a stackup whose dielectrics differ (``UNEQUAL``):
    its F.Cu and B.Cu pieces have different default windows (3 and 9 mm)."""
    g = syn.LayerChange
    b = SyntheticBoard("unequal_layer_change", syn.four_layer_stackup(copper=(syn.OZ1,) * 4, diel=UNEQUAL))
    syn._ends(b, g.NET, (0.0, 0.0), (g.X1, 0.0), receiver_layer=B)
    b.track(g.NET, F, g.W, (0.0, 0.0), (g.X_VIA, 0.0))
    b.typed_via(g.NET, g.X_VIA, 0.0, g.LAYERS, "through", g.DRILL, g.VIA)
    b.track(g.NET, B, g.W, (g.X_VIA, 0.0), (g.X1, 0.0))
    for layer in (IN1, IN2):
        syn._si_plane(b, layer, g.PLANE, holes=[(g.X_VIA, 0.0)])
    b.typed_via(g.GND, *g.STITCH, g.LAYERS, "through", g.DRILL, g.VIA)
    b.track("AGG", F, 0.2, (5.0, 1.0), (15.0, 2.5))
    return b.snapshot()


def floating_board():
    b = SyntheticBoard("floating", syn.si_stackup())
    syn._ends(b, "SIG", (0.0, 0.0), (20.0, 0.0))
    b.track("SIG", F, 0.35, (0.0, 0.0), (20.0, 0.0))
    b.zone("", F, box(5.0, 1.0, 15.0, 2.0))
    b.zone("GND", IN1, box(-5.0, -5.0, 25.0, 5.0))
    return b.snapshot()


def rotated_neighbour_board(theta=0.3):
    """The neighbour board turned by ``theta`` about the origin, with an AGG through via 1.5 mm
    beside the line at x = 20 and its clearance hole in the plane (tangent discs and round ends
    off the frame's axes)."""
    from shapely import affinity
    g = syn.Neighbour
    c, s = math.cos(theta), math.sin(theta)

    def r(x, y):
        return (c * x - s * y, s * x + c * y)
    b = SyntheticBoard("rotated", syn.si_stackup())
    for ref, x in (("U1", g.X0), ("U2", g.X1)):
        b.pad(ref, "1", g.NET, affinity.rotate(box(x - 0.3, -0.3, x + 0.3, 0.3), theta, origin=(0, 0),
                                               use_radians=True))
    b.track(g.NET, F, g.W, r(g.X0, 0.0), r(g.X1, 0.0))
    b.track(g.NET_AGG, F, g.W, r(g.X_AGG[0], g.Y_AGG), r(g.X_AGG[1], g.Y_AGG))
    b.typed_via("AGG", *r(20.0, 1.5), syn.SiLine.LAYERS, "through")
    plane = box(*g.PLANE).difference(Point(20.0, 1.5).buffer(0.5, quad_segs=16))
    b.zone("GND", IN1, affinity.rotate(plane, theta, origin=(0, 0), use_radians=True))
    return b.snapshot()


def dense_board(n_nb=6, seed=1):
    """A line (straight, quarter arc, straight; F.Cu, 0.2 mm) in dense copper: a GND pour on F.Cu
    around the line and its neighbours (one polygon, a long outline: the outlines' STRtree), a GND
    plane on In1.Cu with rows of 64-gon clearance holes beside and under the line, a whole plane on
    In2.Cu, and per neighbour net a track parallel to the first straight (slightly diverging for
    some), a via past its end, a track along the second straight and a B.Cu track crossing under
    the line."""
    rnd = random.Random(seed)
    b = SyntheticBoard("dense", syn.si_stackup())
    w, s, r = 0.2, 12.0, 4.0
    h = r * math.sqrt(0.5)
    syn._ends(b, "SIG", (0.0, 0.0), (s + r, r + s))
    b.track("SIG", F, w, (0.0, 0.0), (s, 0.0))
    b.arc("SIG", F, w, (s, 0.0), (s + h, r - h), (s + r, r))
    b.track("SIG", F, w, (s + r, r), (s + r, r + s))
    keep = [LineString([(0, 0), (s, 0)]).buffer(0.5), LineString([(s + r, r), (s + r, r + s)]).buffer(0.5),
            Point(s, r).buffer(r + 0.5).difference(Point(s, r).buffer(r - 0.5))]
    for k in range(n_nb):
        net = f"N{k}"
        y = (0.45 + 0.35 * k) * (1 if k % 2 else -1)
        x0, x1 = rnd.uniform(-1.0, 4.0), rnd.uniform(6.0, 11.0)
        y1 = y + rnd.uniform(-0.2, 0.2) * (k % 3)
        b.track(net, F, 0.15, (x0, y), (x1, y1))
        keep.append(LineString([(x0, y), (x1, y1)]).buffer(0.3))
        b.via(net, x1 + 0.4, y1, 0.2, 0.45)
        keep.append(Point(x1 + 0.4, y1).buffer(0.5))
        xx = s + r + (0.5 + 0.4 * k) * (1 if k % 2 else -1)
        ya, yb = rnd.uniform(r, r + 4.0), rnd.uniform(r + 6.0, r + s)
        b.track(net, F, 0.15, (xx, ya), (xx + 0.1 * (k % 2), yb))
        keep.append(LineString([(xx, ya), (xx + 0.1 * (k % 2), yb)]).buffer(0.3))
        b.track(net, B, 0.15, (rnd.uniform(0.0, 11.0), -4.0), (rnd.uniform(0.0, 11.0), 4.0))
    holes = [Point(x, y).buffer(0.35, quad_segs=16) for x in [0.8 * i for i in range(1, 15)]
             for y in (-1.6, 1.6)]
    holes += [Point(x, y).buffer(0.35, quad_segs=16) for y in [r + 0.8 * i for i in range(1, 15)]
              for x in (s + r - 1.6, s + r + 1.6)]
    holes += [Point(3.0 + 2.0 * i, 0.0).buffer(0.3, quad_segs=16) for i in range(4)]
    b.zone("GND", IN1, box(-5, -8, 25, 25).difference(shapely.union_all(holes)))
    b.zone("GND", IN2, box(-5, -8, 25, 25))
    b.zone("GND", F, box(-5, -8, 25, 25).difference(shapely.union_all(keep).buffer(0.2, quad_segs=16)))
    return b.snapshot()


U = (("U1", "1"), ("U2", "1"))
BOARDS = [
    ("microstrip", syn.microstrip_board, "SIG", U, REFS, None),
    ("stripline", syn.stripline_board, "SIG", U, REFS, None),
    ("layer_change", syn.layer_change_board, "SIG", U, REFS, None),
    ("stub", syn.stub_board, "SIG", U, REFS, None),
    ("t_branch_u2", syn.t_branch_board, "SIG", U, REFS, None),
    ("t_branch_u3", syn.t_branch_board, "SIG", (("U1", "1"), ("U3", "1")), REFS, None),
    ("series_r", syn.series_r_board, "SIG_A", (("U1", "1"), ("R1", "1")), REFS, None),
    ("arcs", syn.arcs_board, "SIG", U, REFS, None),
    ("no_reference", syn.no_reference_board, "SIG", U, REFS, None),
    ("trap", lambda: syn.trap_board("through"), "SIG", U, (), None),
    ("width_step", syn.width_step_board, "SIG", U, REFS, None),
    ("neighbour", syn.neighbour_board, "SIG", U, REFS, None),
    ("arc_edge", syn.arc_edge_board, "SIG", U, REFS, None),
    ("slot_closed", syn.slot_board, "SIG", U, REFS, None),
    ("slot_offset_stitched", lambda: syn.slot_board(syn.Slot.OFFSET, stitches=True), "SIG", U, REFS, None),
    ("slot_notch", lambda: syn.slot_board(syn.Slot.NOTCH), "SIG", U, REFS, None),
    ("slot_split", lambda: syn.slot_board(syn.Slot.SPLIT), "SIG", U, REFS, None),
    ("split_nets", syn.split_nets_board, "SIG", U, ("GND", "+3V3"), None),
    ("rotated_via", rotated_neighbour_board, "SIG", U, REFS, None),
    ("floating", floating_board, "SIG", U, REFS, None),
    ("unequal_windows", unequal_layer_change_board, "SIG", U, REFS, UNEQUAL),
    ("dense", dense_board, "SIG", U, REFS, None),
]
FACTORS = (None, 1.0, 2.0, 4.0, 8.0)        # None: the default window; f: f x the first piece's default


def _setup(make, net, ends, thick):
    board = make()
    g = net_graph(board, net)
    na = g.pad_nodes(*ends[0])[0].id
    nb = g.pad_nodes(*ends[1])[0].id
    materials = syn.si_materials() if thick is None else _stackup_materials(thick)
    return board, g, na, nb, materials


def _window(board, path, factor):
    if factor is None:
        return None
    first = next(st.edge for st in path.steps if st.edge.kind in ("track", "arc"))
    return factor * default_window_mm(board, first.layer_id)


def _same(a: sec.ChannelSections, b: sec.ChannelSections):
    """Exact equality of two results (module docstring), field by field for a readable failure."""
    assert len(a.sections) == len(b.sections)
    for x, y in zip(a.sections, b.sections):
        assert x == y, (x.index, x.start_mm, x.end_mm)
        assert x.keys == y.keys
    assert a.regions == b.regions
    assert a.issues == b.issues
    assert a.assumptions == b.assumptions
    assert a.warnings == b.warnings
    assert a.window_mm == b.window_mm and a.reference_nets == b.reference_nets
    assert a == b


@pytest.fixture
def scalar(monkeypatch):
    """Run the walk cut by cut (the reference) inside the ``with`` block."""
    class _Ctx:
        def __enter__(self):
            monkeypatch.setattr(sec, "_BATCHED", False)

        def __exit__(self, *exc):
            monkeypatch.setattr(sec, "_BATCHED", True)
    return _Ctx()


# ---------------------------------------------------------------------- the walk

@pytest.mark.parametrize("name, make, net, ends, refs, thick", BOARDS, ids=[b[0] for b in BOARDS])
def test_batched_walk_is_identical_to_the_cut_by_cut_walk(name, make, net, ends, refs, thick, scalar):
    """Every board, both directions, the default window and 1, 2, 4, 8 x it: the sections (bounds,
    pieces, boundaries, uniform flag, the three cuts and their keys, references), regions, issues,
    assumptions and warnings are equal, exactly (module docstring)."""
    assert sec._BATCHED
    board, g, na, nb, materials = _setup(make, net, ends, thick)
    for a, b in ((na, nb), (nb, na)):
        path = g.path(a, b)
        for factor in FACTORS:
            w = _window(board, path, factor)
            new = sec.channel_sections(board, g, path, refs, materials, window_mm=w)
            with scalar:
                old = sec.channel_sections(board, g, path, refs, materials, window_mm=w)
            _same(new, old)


def test_the_comparison_covers_long_outlines_arc_frames_one_sided_limits_and_many_cuts():
    """The boards above exercise what the batched kernel does differently per case: an outline of
    more than _TREE_MIN_SEGS segments searched with its STRtree, arc frames, one-sided limits
    (non-uniform sections), a walk of many cuts and the bisection branch (arc_edge at 2 x)."""
    board, g, na, nb, materials = _setup(dense_board, "SIG", U, None)
    cs = sec.channel_sections(board, g, g.path(na, nb), REFS, materials)
    assert sum(1 for s in cs.sections if not s.uniform) >= 20
    assert any(p.kind == "arc" for s in cs.sections for p in s.pieces)
    cutter = sec.PathCutter(board, g, g.path(na, nb), REFS, materials)
    shapes = cutter._piece(0, None)[3]
    assert max(len(sh.segs) for sh in shapes) > sec._TREE_MIN_SEGS
    assert len(cs.sections) >= 50
    # and a structure change no candidate catches, located by bisection (its cuts taken one by one)
    board, g, na, nb, materials = _setup(syn.arc_edge_board, "SIG", U, None)
    path = g.path(na, nb)
    cs = sec.channel_sections(board, g, path, REFS, materials, window_mm=_window(board, path, 2.0))
    assert any("found by bisection" in w for w in cs.warnings)


# ---------------------------------------------------------------------- the kernel

def _samples(L, rnd, n=60):
    ss = sorted({0.0, L, *(rnd.uniform(0.0, L) for _ in range(n))})
    out = []
    for s in ss:
        out.append((s, None))
        step = min(sec.EVENT_TOL_MM, L / 4)
        if s + step <= L:
            out.append((s, s + step))
        if s - step >= 0:
            out.append((s, s - step))
    return out


@pytest.mark.parametrize("name, make, net, ends, refs, thick",
                         [b for b in BOARDS if b[0] in ("arcs", "arc_edge", "rotated_via", "slot_closed",
                                                        "unequal_windows", "dense", "floating",
                                                        "split_nets")],
                         ids=lambda x: x if isinstance(x, str) else "")
def test_evaluate_many_is_identical_to_evaluate(name, make, net, ends, refs, thick):
    """The batched kernel against the cut-by-cut one, on every piece of the path, at random
    positions, the piece's ends and, at each, both one-sided limits; with and without the shapes'
    STRtree; at the default window and 4 x it; with the signatures it computes alongside (the walk's
    crits) against _signature. Exact (module docstring)."""
    board, g, na, nb, materials = _setup(make, net, ends, thick)
    rnd = random.Random(7)
    cutter = sec.PathCutter(board, g, g.path(na, nb), refs, materials)
    for factor in (None, 4.0):
        w = _window(board, cutter._path, factor)
        for k, (e, _, _) in enumerate(cutter._pieces):
            frame, lo, hi, shapes, tree = cutter._piece(k, w)
            reqs = _samples(e.length_mm, rnd)
            for t in (tree, None):
                many = sec._evaluate_many(frame, [s for s, _ in reqs], [x for _, x in reqs], shapes, lo, hi,
                                          t)
                one = [sec._evaluate(frame, s, shapes, lo, hi, t, toward=x) for s, x in reqs]
                assert many == one
                assert [list(d) for d in many] == [list(d) for d in one]     # same key order too
                w2 = e.width_mm / 2
                crits = sorted({lo, -w2, 0.0, w2, hi})
                again, sigs = sec._evaluate_many(frame, [s for s, _ in reqs], [x for _, x in reqs], shapes,
                                                 lo, hi, t, crits)
                assert again == one
                assert sigs == [sec._signature(d, crits) for d in one]


def test_evaluate_many_of_nothing():
    board, g, na, nb, materials = _setup(syn.microstrip_board, "SIG", U, None)
    cutter = sec.PathCutter(board, g, g.path(na, nb), REFS, materials)
    frame, lo, hi, shapes, tree = cutter._piece(0, None)
    assert sec._evaluate_many(frame, [], [], shapes, lo, hi, tree) == []
    assert sec._evaluate_many(frame, [1.0, 2.0], [None, 2.5], [], lo, hi, None) == [{}, {}]
    assert sec._evaluate_many(frame, [1.0], [None], [], lo, hi, None, [lo, 0.0, hi]) == ([{}], [()])


# ---------------------------------------------------------------------- the path cutter

@pytest.mark.parametrize("name, make, net, ends, refs, thick",
                         [b for b in BOARDS if b[0] in ("arcs", "layer_change", "unequal_windows", "dense",
                                                        "rotated_via")],
                         ids=lambda x: x if isinstance(x, str) else "")
def test_cutter_cuts_are_the_cut_by_cut_cuts(name, make, net, ends, refs, thick):
    """PathCutter.cuts (batched, kept) gives, request by request, the cut a fresh cutter's cut
    makes one at a time: same cut, same key; at joints with toward on either side; at the
    default window and 2 x it."""
    board, g, na, nb, materials = _setup(make, net, ends, thick)
    path = g.path(na, nb)
    batched = sec.PathCutter(board, g, path, refs, materials)
    single = sec.PathCutter(board, g, path, refs, materials)
    rnd = random.Random(3)
    L = path.track_length_mm
    joints = [off for _, _, off in batched._pieces[1:]]
    for factor in (None, 2.0):
        w = _window(board, path, factor)
        reqs = [(x, w, None) for x in sorted(rnd.uniform(0.0, L) for _ in range(40))]
        reqs += [(x, w, x + 0.5) for x in joints] + [(x, w, x - 0.5) for x in joints]
        reqs += [(0.0, w, 1.0), (L, w, L - 1.0), (L / 3, w, L / 3)]
        got = batched.cuts(reqs)
        want = [single.cut(p, wi, toward_mm=t) for p, wi, t in reqs]
        assert got == want
        assert [c.key for c in got] == [c.key for c in want]
        assert batched.cuts(reqs[:5]) == got[:5]                  # kept: asked again
        assert all(batched.cut(p, wi, toward_mm=t) is c for (p, wi, t), c in zip(reqs, got))


@pytest.mark.parametrize("name, make, net, ends, refs, thick",
                         [b for b in BOARDS if b[0] in ("arcs", "t_branch_u3", "layer_change", "dense")],
                         ids=lambda x: x if isinstance(x, str) else "")
def test_sections_over_keeps_every_section_overlapping_the_span(name, make, net, ends, refs, thick):
    """PathCutter.sections_over(w, a, b), in walk order, holds every section of sections(w) that
    overlaps [a, b] by more than EVENT_TOL_MM (what _pieces keeps of them), the same objects."""
    board, g, na, nb, materials = _setup(make, net, ends, thick)
    path = g.path(na, nb)
    cutter = sec.PathCutter(board, g, path, refs, materials)
    rnd = random.Random(5)
    L = path.track_length_mm
    for factor in (None, 2.0):
        w = _window(board, path, factor)
        secs = cutter.sections(w).sections
        spans = [sorted((rnd.uniform(0.0, L), rnd.uniform(0.0, L))) for _ in range(30)]
        spans += [(t.start_mm, t.end_mm) for t in secs] + [(0.0, L), (L / 2, L / 2)]
        for a, b in spans:
            want = [t for t in secs if min(b, t.end_mm) - max(a, t.start_mm) > sec.EVENT_TOL_MM]
            got = cutter.sections_over(w, a, b)
            mine = [t for t in got if min(b, t.end_mm) - max(a, t.start_mm) > sec.EVENT_TOL_MM]
            assert len(mine) == len(want) and all(x is y for x, y in zip(mine, want))
            assert len(got) <= len(want) + 2


class _Foreign(Exception):
    """An exception that is not an input error: a signal handler's, a caller's own."""


def test_a_foreign_exception_in_a_batch_is_not_taken_for_an_input_error(monkeypatch):
    """The batches fall back to one cut at a time only on the input errors one cut at a time raises
    (ValueError, RuntimeError): another exception raised inside a batch (e.g. a time limit's, raised
    from a SIGALRM handler) leaves the walk and PathCutter.cuts at once, as it left the original."""
    board, g, na, nb, materials = _setup(syn.neighbour_board, "SIG", U, None)
    path = g.path(na, nb)
    cutter = sec.PathCutter(board, g, path, REFS, materials)

    def boom(*a, **k):
        raise _Foreign("stop")
    monkeypatch.setattr(sec, "_evaluate_many", boom)
    with pytest.raises(_Foreign):
        sec.channel_sections(board, g, path, REFS, materials)
    with pytest.raises(_Foreign):
        cutter.cuts([(1.0, None, None), (2.0, None, None)])


def test_cutter_cuts_raise_the_error_of_the_first_failing_request(scalar):
    """A batch with failing requests raises what taking them one at a time, in order, raises: here
    the too-narrow window of the second request, not the off-track position of the third (which a
    batch locating every request first would meet first); the cuts before it are kept."""
    board, g, na, nb, materials = _setup(syn.layer_change_board, "SIG", U, None)
    path = g.path(na, nb)
    reqs = [(1.0, None, None), (2.0, 0.01, None), (-50.0, None, None)]
    errors = []
    for batched in (True, False):
        cutter = sec.PathCutter(board, g, path, REFS, materials)
        if batched:
            with pytest.raises(sec.SectionsError) as err:
                cutter.cuts(reqs)
            assert (1.0, None, None) in cutter._cuts
        else:
            with scalar, pytest.raises(sec.SectionsError) as err:
                cutter.cuts(reqs)
        errors.append(str(err.value))
    assert errors[0] == errors[1]
    assert "must be wider than half the track" in errors[0]


@pytest.mark.parametrize("name, make, net, ends, refs, thick",
                         [b for b in BOARDS if b[0] in ("arcs", "layer_change", "unequal_windows", "dense")],
                         ids=lambda x: x if isinstance(x, str) else "")
def test_cutter_sections_are_channel_sections_at_each_window(name, make, net, ends, refs, thick):
    """PathCutter.sections(w) (its copper shared with its cuts, its walk shared between windows that
    give every piece the same window) is channel_sections at w, exactly, assumptions included."""
    board, g, na, nb, materials = _setup(make, net, ends, thick)
    path = g.path(na, nb)
    cutter = sec.PathCutter(board, g, path, refs, materials)
    for factor in FACTORS:
        w = _window(board, path, factor)
        _same(cutter.sections(w), sec.channel_sections(board, g, path, refs, materials, window_mm=w))
    assert cutter.sections(None) is cutter.default


def test_a_window_equal_to_every_piece_s_default_shares_the_default_walk():
    """On si_stackup() every layer's default window is 6 mm: sections(6.0) reuses the default walk
    (the same Section objects), only its window assumption says "given"; on a stackup whose layers'
    defaults differ (3 and 9 mm) the 3 mm walk is its own."""
    board, g, na, nb, materials = _setup(syn.layer_change_board, "SIG", U, None)
    cutter = sec.PathCutter(board, g, g.path(na, nb), REFS, materials)
    given = cutter.sections(6.0)
    assert given.sections is cutter.default.sections
    assert given.assumptions != cutter.default.assumptions
    assert any("6 mm each side (given)" in a for a in given.assumptions)
    board, g, na, nb, materials = _setup(unequal_layer_change_board, "SIG", U, UNEQUAL)
    cutter = sec.PathCutter(board, g, g.path(na, nb), REFS, materials)
    assert cutter.default.window_mm == {"F.Cu": 3.0, "B.Cu": 9.0}
    assert cutter.sections(3.0).sections is not cutter.default.sections
    assert np.isclose(cutter.sections(3.0).window_mm["B.Cu"], 3.0)


@pytest.mark.parametrize("window", [0.0, -1.0, float("nan")])
def test_an_invalid_window_is_refused_not_shared(window):
    """sections() refuses a window that is not > 0 as channel_sections does, also where the shared
    walks' key (each piece's window) would match: a path of no pieces has the key () at any window."""
    board, g, na, nb, materials = _setup(syn.microstrip_board, "SIG", U, None)
    cutter = sec.PathCutter(board, g, g.path(na, nb), REFS, materials)
    with pytest.raises(sec.SectionsError, match="window_mm must be > 0"):
        cutter.sections(window)
    cutter._pieces, cutter._walks = [], {(): cutter.default}        # as on a path of no pieces
    with pytest.raises(sec.SectionsError, match="window_mm must be > 0"):
        cutter.sections(window)


# ---------------------------------------------------------------------- the extraction

def _untimed(d: dict) -> str:
    return json.dumps({k: v for k, v in d.items() if k != "solve_s"}, sort_keys=True)


def _doc(ch) -> dict:
    """An extraction's document (its summary, as the report takes it) without its times (the
    channel's timing_s, each cut's solve_s), with every segment's cut keys, every cut's extraction,
    the issues, assumptions, warnings and counts."""
    d = ch.summary()
    d.pop("timing_s")
    d["cut_keys"] = [s.cut_keys for s in ch.segments]
    d["windows"] = [(s.window_mm, s.default_window_mm, s.window_reasons, s.depth) for s in ch.segments]
    d["cuts"] = {k: _untimed(v.to_json()) for k, v in ch.cuts.items()}
    d["assumptions"], d["warnings"] = ch.assumptions, ch.warnings
    return d


@pytest.mark.parametrize("make, window", [(syn.neighbour_board, 0.7), (syn.neighbour_board, 0.5),
                                          (syn.arc_edge_board, None), (rotated_neighbour_board, None)],
                         ids=["neighbour_cut_by_window", "neighbour_coupling_beyond", "arc_edge",
                              "rotated_via"])
def test_extraction_documents_are_identical(make, window, scalar, tmp_path):
    """extract_channel with the batched walk and the batched window-growth cuts against the cut-by-cut
    reference, each with its own fresh cache: the same document (segments, windows and why they grew,
    Z, delay, Kb, error texts, cut keys, every cut's extraction, issues, assumptions, warnings, cache
    counts), exactly. The boards grow the window (a neighbour cut by it; a neighbour coupling beyond
    it) and subdivide non-uniform sections (a plane edge across an arc; tangent round ends and discs)."""
    from coppernicus.engine import meshing
    from coppernicus.engine.si import extract as X
    if "rust" not in meshing.available():
        pytest.skip("the rust mesher (coppermesh) is not built")
    board = make()
    g = net_graph(board, "SIG")
    path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)

    def run(folder):
        return X.extract_channel(board, g, path, REFS, syn.si_materials(), window_mm=window,
                                 cache=X.ExtractionCache(tmp_path / folder))
    new = run("batched")
    with scalar:
        old = run("reference")
    assert _doc(new) == _doc(old)


@pytest.mark.parametrize("make, window", [(syn.neighbour_board, 0.7), (syn.arc_edge_board, None)],
                         ids=["neighbour_cut_by_window", "arc_edge"])
def test_an_extraction_given_the_estimate_s_cutter_is_identical(make, window, tmp_path):
    """extract_channel(cutter=) with the PathCutter an estimate walked (its sections at the window
    already kept) against one walking its own, each with a fresh cache: the same document, exactly,
    and the default walk not repeated. A cutter of other inputs is refused."""
    from coppernicus.engine import meshing
    from coppernicus.engine.si import extract as X
    if "rust" not in meshing.available():
        pytest.skip("the rust mesher (coppermesh) is not built")
    board = make()
    g = net_graph(board, "SIG")
    path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)
    stackup = syn.si_materials()
    walks = []
    real = sec._channel_sections

    def counted(*a, **k):
        walks.append(1)
        return real(*a, **k)

    def run(folder, cutter=None):
        walks.clear()
        got = X.extract_channel(board, g, path, REFS, stackup, window_mm=window, cutter=cutter,
                                cache=X.ExtractionCache(tmp_path / folder))
        return got, len(walks)
    sec._channel_sections = counted
    try:
        own, n_own = run("own")
        walks.clear()
        cutter = sec.PathCutter(board, g, path, REFS, stackup)
        cutter.sections(window)                                    # as the service's estimate does
        n_estimate = len(walks)
        given, n_given = run("given", cutter)
    finally:
        sec._channel_sections = real
    assert _doc(given) == _doc(own)
    assert n_estimate >= 1 and n_estimate + n_given == n_own            # the estimate's walks not repeated
    with pytest.raises(ValueError, match="cutter"):
        X.extract_channel(board, g, path, list(REFS), stackup, window_mm=window, cutter=cutter,
                          cache=X.ExtractionCache(tmp_path / "other"))


@pytest.mark.parametrize("make, window", [(syn.neighbour_board, 0.7), (syn.neighbour_board, 0.5),
                                          (syn.arc_edge_board, None), (rotated_neighbour_board, None)],
                         ids=["neighbour_cut_by_window", "neighbour_coupling_beyond", "arc_edge",
                              "rotated_via"])
def test_a_window_settled_below_the_cap_does_not_depend_on_the_cap(make, window, tmp_path):
    """Owner ruling 2026-12-04 (the cap bounds the walks): where every section's window settles below
    the default cap, a larger cap gives the same document, exactly (bar the settings assumption that
    names the cap), and nothing is capped. A guard: the pre-cap code passes it too; the evidence that
    these documents are those of the pre-cap code is the one-off comparison in the task report."""
    from coppernicus.engine import meshing
    from coppernicus.engine.si import extract as X
    if "rust" not in meshing.available():
        pytest.skip("the rust mesher (coppermesh) is not built")
    board = make()
    g = net_graph(board, "SIG")
    path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)

    def run(factor):
        ch = X.extract_channel(board, g, path, REFS, syn.si_materials(), window_mm=window,
                               settings=X.ExtractorSettings(max_window_factor=factor),
                               cache=X.ExtractionCache(tmp_path / f"f{factor:g}"))
        assert ch.counts["window_capped_sections"] == 0
        d = _doc(ch)
        d["assumptions"] = [a for a in d["assumptions"] if not a.startswith("settings: ")]
        return d
    assert run(X.DEFAULT_MAX_WINDOW_FACTOR) == run(4 * X.DEFAULT_MAX_WINDOW_FACTOR)     # exact: bit-identity


@pytest.mark.parametrize("window", [None, 3.0])
def test_the_walk_does_not_depend_on_its_blocks(monkeypatch, window):
    """The walk holds the cuts of a block of stretches at a time (memory): the sections, their cuts and the
    notes are the same whatever the block, to the last bit of every coordinate (repr of the floats)."""
    board = dense_board()
    g = net_graph(board, "SIG")
    path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)

    def walk(block):
        monkeypatch.setattr(sec, "_WALK_BLOCK", block)
        return repr(sec.channel_sections(board, g, path, REFS, syn.si_materials(), window_mm=window))
    whole = walk(10 ** 9)
    assert len(whole) > 10 ** 5
    assert walk(1) == whole and walk(7) == whole and walk(1000) == whole


def test_equal_copper_of_a_paths_cuts_is_one_object(monkeypatch):
    """A cutter's walks and cuts share their equal copper objects (dense copper: the main process reached
    several GiB of repeated ones); a cut taken again in blocks is the walk's, exactly."""
    monkeypatch.setattr(sec, "_CUTS_BLOCK", 5)
    board = dense_board()
    g = net_graph(board, "SIG")
    path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)
    cutter = sec.PathCutter(board, g, path, REFS, syn.si_materials())
    default, wide = cutter.default.sections, cutter.sections(3.0).sections
    wanted = [(0.5 * (s.start_mm + s.end_mm), None, None) for s in default[:60]]
    again = cutter.cuts(wanted)
    assert len(again) > 5
    cuts = [c for s in (*default, *wide) for c in (s.cut, s.cut_start, s.cut_end)] + again
    copper = [c for cut in cuts for c in cut.copper]
    objects, distinct = len({id(c) for c in copper}), len(set(copper))
    assert objects <= 1.01 * distinct and distinct < 0.5 * len(copper)       # 0.0 ends are not shared
    fresh = sec.PathCutter(board, g, path, REFS, syn.si_materials())
    assert [repr(fresh.cut(*w)) for w in wanted] == [repr(c) for c in again]


# ---------------------------------------------------------------------- a cutter over some spans of its path

def _spans_of(L, rnd, n, longest):
    """``n`` spans of [0, L] in order, apart, each up to ``longest`` mm."""
    at = sorted(rnd.uniform(0.0, L) for _ in range(n))
    return [(a, min(a + rnd.uniform(0.001, longest), b)) for a, b in zip(at, at[1:] + [L]) if b - a > 0.002]


@pytest.mark.parametrize("name, make, net, ends, refs, thick", BOARDS, ids=[b[0] for b in BOARDS])
def test_a_cutter_over_some_spans_gives_the_whole_walk_s_pieces_there(name, make, net, ends, refs, thick):
    """PathCutter.over(spans): at 2 and 4 x the default window, the pieces of each span (what the window
    growth takes of a walk: bounds, uniform flag, the three cuts and their keys) are those of the whole
    path's walk, exactly; long spans, many short ones, single default sections, across joints."""
    board, g, na, nb, materials = _setup(make, net, ends, thick)
    path = g.path(na, nb)
    whole = sec.PathCutter(board, g, path, refs, materials)
    L, rnd = path.track_length_mm, random.Random(7)
    base = [(s.start_mm, s.end_mm) for s in whole.default.sections]
    sets = [_spans_of(L, rnd, 3, L / 3), _spans_of(L, rnd, 50, 0.05), base[::2], base[1::3], [(0.0, L)]]
    compared = 0
    for spans in sets:
        cutter = whole.over(spans)
        for factor in (2.0, 4.0):
            w = _window(board, path, factor)
            for a, b in spans:
                inner = [(a, b)] + [(max(a, x), min(b, y)) for x, y in base if min(b, y) - max(a, x) > 1e-6]
                for p, q in inner:
                    want = got = None
                    try:
                        want = extract._pieces(whole, w, p, q)
                    except RuntimeError:                # the span meets a pad's, via's or branch's copper
                        with pytest.raises(RuntimeError):
                            extract._pieces(cutter, w, p, q)
                        continue
                    got = extract._pieces(cutter, w, p, q)
                    assert got == want, (a, b, p, q)
                    compared += 1
                    assert [c.key for x in got for c in (x.cut_start, x.cut, x.cut_end)] == [
                        c.key for x in want for c in (x.cut_start, x.cut, x.cut_end)]
        assert set(cutter._sections) <= {None, *whole._sections}        # no whole walk of its own
    assert compared >= 2 * len(base)


def test_a_cutter_over_a_short_span_takes_few_cuts(monkeypatch):
    """The walk over a span costs its own cuts, not the path's; outside its spans the cutter walks the path
    (never a wrong answer)."""
    board, g, na, nb, materials = _setup(dense_board, "SIG", U, None)
    path = g.path(na, nb)
    cutter = sec.PathCutter(board, g, path, REFS, materials)
    w, taken, many = _window(board, path, 2.0), [0], sec._evaluate_many

    def counted(frame, ss, *args, **kw):
        taken[0] += len(ss)
        return many(frame, ss, *args, **kw)
    monkeypatch.setattr(sec, "_evaluate_many", counted)
    s = cutter.default.sections[len(cutter.default.sections) // 2]
    part = cutter.over([(s.start_mm, s.end_mm)])
    part.sections_over(w, s.start_mm, s.end_mm)
    few, taken[0] = taken[0], 0
    outside = part.sections_over(w, 0.0, path.track_length_mm)
    assert 0 < 10 * few < taken[0]
    whole = sec.PathCutter(board, g, path, REFS, materials)
    assert outside == whole.sections_over(w, 0.0, path.track_length_mm)


def test_a_cut_s_key_is_taken_when_asked(monkeypatch):
    board, g, na, nb, materials = _setup(dense_board, "SIG", U, None)
    cutter = sec.PathCutter(board, g, g.path(na, nb), REFS, materials)
    c = cutter.cut(1.0, 5.0)
    assert "key" not in vars(c) and len(c.key) == 64 and vars(c)["key"] == c.key == replace(c).key
