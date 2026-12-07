"""SI Task 1.4: a channel path cut into sections at geometry events, one cut (0.3a input) each.

Every expected count, position and length below is derived by hand from the synthetic boards'
class constants (engine/synthetic.py), never from this module's output:
- a square SMD pad of side PAD centred on the track's end holds the track's cut (its slice, the
  track's own width across the centre-line) for PAD/2 along a perpendicular track;
- a via's disc of diameter VIA holds it for VIA/2;
- a branch's other track (width W, perpendicular) holds it for W/2;
- the planes' clearance holes are KiPI/shapely 64-gons (vertices at angles k·π/32 from the
  hole's centre, checked below), so where a hole's outline crosses a line y = h is the chord of
  that 64-gon (:func:`gon_x`).
The default coupling window is 30 x the height of the dielectric next to the signal's layer:
30 x 0.2 = 6 mm on si_stackup().
"""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest
from shapely.geometry import Point, box

from coppernicus.engine import synthetic as syn
from coppernicus.engine.board import EngineError
from coppernicus.engine.si import sections as sec
from coppernicus.engine.si import stackup
from coppernicus.engine.si.stackup import Material, SiStackup, SolderMask
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.synthetic import IN1, F, SyntheticBoard

TOL = 1e-9
REFS = ("GND",)
H = 0.2                     # si_stackup(): every dielectric
WINDOW = 30 * H             # the default coupling window on it
F_CU, IN2_CU, B_CU = "F.Cu", "In2.Cu", "B.Cu"


def gon_x(r: float, h: float, n: int = 64) -> float:
    """The x offset (from the centre) of the right-hand outline of a regular n-gon of circumradius
    r with a vertex at angle 0, at height |y| = h (0 <= h <= r)."""
    step = 2 * math.pi / n
    for k in range(n // 4):
        y0, y1 = r * math.sin(k * step), r * math.sin((k + 1) * step)
        if y0 <= h <= y1:
            x0, x1 = r * math.cos(k * step), r * math.cos((k + 1) * step)
            return x0 + (x1 - x0) * (h - y0) / (y1 - y0)
    raise ValueError(h)


def channel(board, a, b, net="SIG", refs=REFS, window_mm=None, materials=None, reverse=False):
    """The sections of ``net`` from pad ``a`` (ref, pin) to ``b`` (a pad, or a node id)."""
    g = net_graph(board, net)
    na = g.pad_nodes(*a)[0].id
    nb = b if isinstance(b, int) else g.pad_nodes(*b)[0].id
    if reverse:
        na, nb = nb, na
    return sec.channel_sections(board, g, g.path(na, nb), refs,
                                materials if materials is not None else syn.si_materials(),
                                window_mm=window_mm)


def spans(cs):
    return [(round(s.start_mm, 9), round(s.end_mm, 9), s.layer, s.uniform, s.no_reference)
            for s in cs.sections]


def check(cs, expected):
    """``expected``: (start, end, layer, uniform, no_reference) per section, in path order."""
    assert len(cs.sections) == len(expected), spans(cs)
    for s, (a, b, layer, uniform, noref) in zip(cs.sections, expected):
        assert abs(s.start_mm - a) <= TOL and abs(s.end_mm - b) <= TOL, (spans(cs), a, b)
        assert abs(s.length_mm - (b - a)) <= TOL
        assert (s.layer, s.uniform, s.no_reference) == (layer, uniform, noref), spans(cs)


def regions(cs):
    return [(r.kinds, round(r.start_mm, 9), round(r.end_mm, 9)) for r in cs.regions]


def check_regions(cs, expected):
    """``expected``: (kinds, start, end) per pad/via/branch region, in path order."""
    assert len(cs.regions) == len(expected), regions(cs)
    for r, (kinds, a, b) in zip(cs.regions, expected):
        assert r.kinds == kinds, regions(cs)
        assert abs(r.start_mm - a) <= TOL and abs(r.end_mm - b) <= TOL, regions(cs)
        assert abs(r.length_mm - (b - a)) <= TOL


def conserved(cs):
    """Sections and regions tile the path's track length."""
    total = math.fsum([s.length_mm for s in cs.sections] + [r.length_mm for r in cs.regions])
    assert abs(total - cs.path.track_length_mm) <= TOL
    assert abs(cs.line_length_mm + cs.region_length_mm - cs.path.track_length_mm) <= TOL
    pieces = sorted([(s.start_mm, s.end_mm) for s in cs.sections]
                    + [(r.start_mm, r.end_mm) for r in cs.regions])
    assert abs(pieces[0][0]) <= TOL and abs(pieces[-1][1] - cs.path.track_length_mm) <= TOL
    for (_, b), (a, _) in zip(pieces, pieces[1:]):
        assert abs(a - b) <= TOL


# ---------------------------------------------------------------------- the stackup's 64-gons

def test_the_planes_clearance_holes_are_64_gons_with_a_vertex_at_angle_0():
    """The premise of :func:`gon_x`: _si_plane cuts each hole as shapely's buffer(quad_segs=16)."""
    snap = syn.stripline_board()
    ring = snap.zones[0].filled[IN1][0].holes[0]
    x0, y0 = syn.Stripline.X_VIA[0], 0.0
    r = syn.SiLine.ANTIPAD / 2
    assert len(ring) == 64
    for x, y in ring:
        k = math.atan2(y - y0, x - x0) / (math.pi / 32)
        assert abs(k - round(k)) < 1e-9 and abs(math.hypot(x - x0, y - y0) - r) < 1e-12


# ---------------------------------------------------------------------- gates: the 1.2 boards

def test_microstrip_is_one_section_between_its_two_pads(si_row):
    si_row("1.4-sections", case="microstrip")
    g = syn.Microstrip
    cs = channel(syn.microstrip_board(), ("U1", "1"), ("U2", "1"))
    p = g.PAD / 2
    check(cs, [(g.X0 + p, g.X1 - p, F_CU, True, False)])
    check_regions(cs, [(("pad",), 0, p), (("pad",), g.X1 - p, g.X1)])
    conserved(cs)
    cut = cs.sections[0].cut
    assert cut.window_mm == (-WINDOW, WINDOW)
    # the plane under it, clipped to the window: y in [-5, 5]
    assert [(c.role, c.net, c.layer) for c in cut.copper] == [("reference", "GND", "In1.Cu")]
    assert abs(cut.copper[0].u0_mm - g.PLANE[1]) <= TOL and abs(cut.copper[0].u1_mm - g.PLANE[3]) <= TOL
    assert abs(cut.signal.u0_mm + g.W / 2) <= TOL and abs(cut.signal.u1_mm - g.W / 2) <= TOL


def test_stripline_sections_end_at_the_vias_and_at_the_clearance_holes(si_row):
    si_row("1.4-sections", case="stripline")
    g = syn.Stripline
    cs = channel(syn.stripline_board(), ("U1", "1"), ("U2", "1"))
    (p0, p1), (v0, v1) = g.X_PAD, g.X_VIA
    pad, via, hole = g.PAD / 2, g.VIA / 2, g.ANTIPAD / 2
    xf, xi = gon_x(hole, g.W / 2), gon_x(hole, g.W_INNER / 2)
    check(cs, [
        (p0 + pad, v0 - hole, F_CU, True, False),          # over the planes
        (v0 - hole, v0 - xf, F_CU, False, False),          # the hole under the track's copper
        (v0 - xf, v0 - via, F_CU, False, False),           # the hole wider than the track
        (v0 + via, v0 + xi, IN2_CU, False, False),
        (v0 + xi, v0 + hole, IN2_CU, False, False),
        (v0 + hole, v1 - hole, IN2_CU, True, False),       # the stripline
        (v1 - hole, v1 - xi, IN2_CU, False, False),
        (v1 - xi, v1 - via, IN2_CU, False, False),
        (v1 + via, v1 + xf, F_CU, False, False),
        (v1 + xf, v1 + hole, F_CU, False, False),
        (v1 + hole, p1 - pad, F_CU, True, False),
    ])
    check_regions(cs, [(("pad",), 0, pad), (("via",), v0 - via, v0 + via),
                       (("via",), v1 - via, v1 + via), (("pad",), p1 - pad, p1)])
    conserved(cs)
    # the two F.Cu leads over the planes are the same cut
    assert cs.sections[0].key == cs.sections[-1].key != cs.sections[5].key


def test_layer_change_sections_change_layer_at_the_via(si_row):
    si_row("1.4-sections", case="layer change")
    g = syn.LayerChange
    cs = channel(syn.layer_change_board(), ("U1", "1"), ("U2", "1"))
    pad, via, hole = g.PAD / 2, g.VIA / 2, g.ANTIPAD / 2
    xf = gon_x(hole, g.W / 2)
    x = g.X_VIA
    check(cs, [
        (pad, x - hole, F_CU, True, False),
        (x - hole, x - xf, F_CU, False, False),
        (x - xf, x - via, F_CU, False, False),
        (x + via, x + xf, B_CU, False, False),
        (x + xf, x + hole, B_CU, False, False),
        (x + hole, g.X1 - pad, B_CU, True, False),
    ])
    check_regions(cs, [(("pad",), 0, pad), (("via",), x - via, x + via), (("pad",), g.X1 - pad, g.X1)])
    conserved(cs)
    first, last = cs.sections[0].cut, cs.sections[-1].cut
    assert [(c.net, c.layer) for c in first.copper] == [("GND", "In1.Cu"), ("GND", "In2.Cu")]
    assert first.signal.layer == F_CU and last.signal.layer == B_CU


def test_stub_branch_ends_the_line_where_the_stub_s_copper_leaves_its_slice():
    g = syn.Stub
    board = syn.stub_board()
    pad, w = g.PAD / 2, g.W / 2
    cs = channel(board, ("U1", "1"), ("U2", "1"))
    check(cs, [(pad, g.X_STUB - w, F_CU, True, False), (g.X_STUB + w, g.X1 - pad, F_CU, True, False)])
    check_regions(cs, [(("pad",), 0, pad), (("branch",), g.X_STUB - w, g.X_STUB + w),
                       (("pad",), g.X1 - pad, g.X1)])
    conserved(cs)
    assert cs.sections[0].key == cs.sections[1].key
    # to the stub's open end
    graph = net_graph(board, "SIG")
    end = next(n.id for n in graph.nodes if n.xy_mm == (g.X_STUB, g.Y_END))
    cs = channel(board, ("U1", "1"), end)
    check(cs, [(pad, g.X_STUB - w, F_CU, True, False),
               (g.X_STUB + w, g.X_STUB + g.Y_END, F_CU, True, False)])
    check_regions(cs, [(("pad",), 0, pad), (("branch",), g.X_STUB - w, g.X_STUB + w)])
    assert cs.sections[-1].end.kind == "open_end"
    conserved(cs)


def test_t_branch_sections():
    g = syn.TBranch
    board = syn.t_branch_board()
    pad, w = g.PAD / 2, g.W / 2
    jx = g.JUNCTION[0]
    up = g.CORNERS[0][1] - g.JUNCTION[1]               # 10
    run2 = g.U2[0] - g.CORNERS[0][0]                   # 20
    cs = channel(board, ("U1", "1"), ("U2", "1"))
    check(cs, [(pad, jx - w, F_CU, True, False), (jx + w, jx + up, F_CU, True, False),
               (jx + up, jx + up + run2 - pad, F_CU, True, False)])
    check_regions(cs, [(("pad",), 0, pad), (("branch",), jx - w, jx + w),
                       (("pad",), jx + up + run2 - pad, jx + up + run2)])
    conserved(cs)
    # the plane's edge y = 15 lies 5 mm from the last run, inside the 6 mm window: another cut
    assert cs.sections[0].key == cs.sections[1].key != cs.sections[2].key
    assert cs.sections[1].end.kind == "joint"
    down = g.JUNCTION[1] - g.CORNERS[1][1]             # 5
    run3 = g.U3[0] - g.CORNERS[1][0]                   # 10
    cs = channel(board, ("U1", "1"), ("U3", "1"))
    check(cs, [(pad, jx - w, F_CU, True, False), (jx + w, jx + down, F_CU, True, False),
               (jx + down, jx + down + run3 - pad, F_CU, True, False)])
    conserved(cs)


def test_series_r_each_net_is_its_own_channel():
    g = syn.SeriesR
    board = syn.series_r_board()
    pad, rp = g.PAD / 2, g.R_PAD / 2
    a, b = g.NETS
    cs = channel(board, ("U1", "1"), ("R1", "1"), net=a)
    check(cs, [(pad, g.R_X[0] - rp, F_CU, True, False)])
    check_regions(cs, [(("pad",), 0, pad), (("pad",), g.R_X[0] - rp, g.R_X[0])])
    conserved(cs)
    cs = channel(board, ("R1", "2"), ("U2", "1"), net=b)
    run = g.X1 - g.R_X[1]
    check(cs, [(rp, run - pad, F_CU, True, False)])
    conserved(cs)


def test_arcs_count_by_exact_length_and_join_the_straights_with_the_same_cut():
    """A 2 mm window keeps the plane's edges (5 mm away) out of every cut along the S-bend, so
    the three straights and two arcs have one cut: one section, 3S + πR - PAD long."""
    g = syn.Arcs
    cs = channel(syn.arcs_board(), ("U1", "1"), ("U2", "1"), window_mm=2.0)
    pad = g.PAD / 2
    check(cs, [(pad, g.LENGTH - pad, F_CU, True, False)])
    sect = cs.sections[0]
    assert [p.kind for p in sect.pieces] == ["track", "arc", "track", "arc", "track"]
    arcs = [p for p in sect.pieces if p.kind == "arc"]
    for p in arcs:
        assert abs((p.end_mm - p.start_mm) - math.pi * g.R / 2) <= TOL
    conserved(cs)
    assert not [i for i in cs.issues if i.kind == sec.TIGHT_ARC]


def test_arcs_at_the_default_window():
    """6 mm window, R = 5: on each arc the inner side stops at the arc's centre (tight_arc), so
    arcs and straights have different cuts. The first arc's centre (S, R) is R - PLANE[1] = 10 mm
    from the plane's edge y = PLANE[1]; its outer window (radius R + 6) meets that edge from angle
    acos(10 / 11) on: a varying cut from the arc's start up to there. The second arc (centre
    (S + 2R, S + R)) mirrors it against y = PLANE[3], PLANE[3] - (S + R) = 10 mm away, near its
    end. The straights see the plane's edges parallel (constant cuts)."""
    g = syn.Arcs
    cs = channel(syn.arcs_board(), ("U1", "1"), ("U2", "1"))
    s, R, pad = g.STRAIGHT, g.R, g.PAD / 2
    q = math.pi * R / 2
    a1 = R * math.acos((R - g.PLANE[1]) / (R + WINDOW))
    a2 = R * math.acos((g.PLANE[3] - (s + R)) / (R + WINDOW))
    check(cs, [(pad, s, F_CU, True, False), (s, s + a1, F_CU, False, False),
               (s + a1, s + q, F_CU, True, False), (s + q, 2 * s + q, F_CU, True, False),
               (2 * s + q, 2 * s + 2 * q - a2, F_CU, True, False),
               (2 * s + 2 * q - a2, 2 * s + 2 * q, F_CU, False, False),
               (2 * s + 2 * q, 3 * s + 2 * q - pad, F_CU, True, False)])
    assert [x.end.kind for x in cs.sections[:-1]] == ["joint", "cut", "joint", "joint", "cut", "joint"]
    for arc in {p.edge for x in cs.sections for p in x.pieces if p.kind == "arc"}:
        total = math.fsum(p.end_mm - p.start_mm for x in cs.sections for p in x.pieces if p.edge == arc)
        assert abs(total - q) <= TOL
    tight = [i for i in cs.issues if i.kind == sec.TIGHT_ARC]
    assert len(tight) == 2
    conserved(cs)
    for x in cs.sections:
        if any(p.kind == "arc" for p in x.pieces):
            lo, hi = x.cut.window_mm
            assert abs(min(-lo, hi) - R) <= TOL     # 1.2's circumcentre radius: 5 - 1e-15


def test_no_reference_section_is_marked(si_row):
    si_row("1.4-sections", case="no reference marked")
    g = syn.NoReference
    cs = channel(syn.no_reference_board(), ("U1", "1"), ("U2", "1"))
    pad = g.PAD / 2
    check(cs, [(pad, g.GAP[0], F_CU, True, False), (g.GAP[0], g.GAP[1], F_CU, True, True),
               (g.GAP[1], g.X1 - pad, F_CU, True, False)])
    conserved(cs)
    mid = cs.sections[1]
    assert mid.cut.copper == () and mid.cut.no_reference
    assert [i.section for i in cs.issues if i.kind == sec.NO_REFERENCE] == [1]
    assert cs.sections[0].key == cs.sections[2].key != mid.key


def test_trap_through_via_without_planes_has_no_reference_anywhere():
    g = syn.Trap
    cs = channel(syn.trap_board("through"), ("U1", "1"), ("U2", "1"), refs=())
    pad, via = g.PAD / 2, g.VIA / 2
    check(cs, [(pad, g.X_MEET - via, F_CU, True, True), (g.X_MEET + via, g.X1 - pad, B_CU, True, True)])
    check_regions(cs, [(("pad",), 0, pad), (("via",), g.X_MEET - via, g.X_MEET + via),
                       (("pad",), g.X1 - pad, g.X1)])
    assert [i.section for i in cs.issues if i.kind == sec.NO_REFERENCE] == [0, 1]
    conserved(cs)


# ---------------------------------------------------------------------- gates: events 1.2 lacks

def test_width_step_ends_a_section_at_the_joint():
    g = syn.WidthStep
    cs = channel(syn.width_step_board(), ("U1", "1"), ("U2", "1"))
    pad = g.PAD / 2
    check(cs, [(pad, g.X_STEP, F_CU, True, False), (g.X_STEP, g.X1 - pad, F_CU, True, False)])
    assert [s.width_mm for s in cs.sections] == [g.W, g.W_NARROW]
    assert cs.sections[0].key != cs.sections[1].key
    assert cs.sections[0].end.kind == "joint" and "width" in cs.sections[0].end.detail
    conserved(cs)


def test_neighbour_copper_starting_and_ending_mid_run_makes_sections():
    """The other net's track: its round cap enters the window W/2 before its centre-line end, its
    straight copper (a constant cut) starts at that end."""
    g = syn.Neighbour
    cs = channel(syn.neighbour_board(), ("U1", "1"), ("U2", "1"))
    pad, r = g.PAD / 2, g.W / 2
    a, b = g.X_AGG
    check(cs, [(pad, a - r, F_CU, True, False), (a - r, a, F_CU, False, False),
               (a, b, F_CU, True, False), (b, b + r, F_CU, False, False),
               (b + r, g.X1 - pad, F_CU, True, False)])
    conserved(cs)
    plain, cap, coupled = cs.sections[0], cs.sections[1], cs.sections[2]
    assert plain.key == cs.sections[4].key != coupled.key
    assert cap.start.kind == "cut" and cap.start.nets == (g.NET_AGG,)
    agg = [c for c in coupled.cut.copper if c.net == g.NET_AGG]
    assert [(c.role, c.layer) for c in agg] == [("neighbour", F_CU)]
    assert abs(agg[0].u0_mm - (g.Y_AGG - r)) <= TOL and abs(agg[0].u1_mm - (g.Y_AGG + r)) <= TOL


def test_plane_edge_crossing_an_arc_makes_exact_events():
    """Along the arc (centre (S, R), from (S, 0)), a point at angle φ from the start and distance ρ
    from the centre is at y = R - ρ cos φ. The plane's edge y = Y_EDGE crosses the track's copper
    edges, centre-line and the window's outer edge (ρ = R ∓ W/2, R, R + window) at cos φ =
    (R - Y_EDGE)/ρ; its far edge y = PLANE[1] leaves the window at cos φ = (R - PLANE[1])/(R + window).
    Past the last crossing the cut has no copper, as on the straight after the arc: one section."""
    g = syn.ArcEdge
    cs = channel(syn.arc_edge_board(), ("U1", "1"), ("U2", "1"))
    pad, R, w, s = g.PAD / 2, g.R, g.W / 2, g.S
    phis = [math.acos((R - g.PLANE[1]) / (R + WINDOW)), math.acos((R - g.Y_EDGE) / (R - w)),
            math.acos((R - g.Y_EDGE) / R), math.acos((R - g.Y_EDGE) / (R + w)),
            math.acos((R - g.Y_EDGE) / (R + WINDOW))]
    at = [s] + [s + R * p for p in phis]
    end = s + R * math.pi / 2 + s
    check(cs, [(pad, s, F_CU, True, False)]
          + [(x0, x1, F_CU, False, False) for x0, x1 in zip(at, at[1:])]
          + [(at[-1], end - pad, F_CU, True, True)])
    assert abs(phis[2] - math.pi / 3) < 1e-15
    assert [p.kind for p in cs.sections[-1].pieces] == ["arc", "track"]
    assert cs.sections[0].end.kind == "joint"
    conserved(cs)


# ---------------------------------------------------------------------- invariants

ALL = [
    (syn.microstrip_board, "SIG", ("U1", "1"), ("U2", "1"), None, REFS),
    (syn.stripline_board, "SIG", ("U1", "1"), ("U2", "1"), None, REFS),
    (syn.layer_change_board, "SIG", ("U1", "1"), ("U2", "1"), None, REFS),
    (syn.stub_board, "SIG", ("U1", "1"), ("U2", "1"), None, REFS),
    (syn.t_branch_board, "SIG", ("U1", "1"), ("U2", "1"), None, REFS),
    (syn.t_branch_board, "SIG", ("U1", "1"), ("U3", "1"), None, REFS),
    (syn.series_r_board, "SIG_A", ("U1", "1"), ("R1", "1"), None, REFS),
    (syn.arcs_board, "SIG", ("U1", "1"), ("U2", "1"), 2.0, REFS),
    (syn.arcs_board, "SIG", ("U1", "1"), ("U2", "1"), None, REFS),
    (syn.no_reference_board, "SIG", ("U1", "1"), ("U2", "1"), None, REFS),
    (lambda: syn.trap_board("through"), "SIG", ("U1", "1"), ("U2", "1"), None, ()),
    (syn.width_step_board, "SIG", ("U1", "1"), ("U2", "1"), None, REFS),
    (syn.neighbour_board, "SIG", ("U1", "1"), ("U2", "1"), None, REFS),
    (syn.arc_edge_board, "SIG", ("U1", "1"), ("U2", "1"), None, REFS),
]


@pytest.mark.parametrize("make, net, a, b, window, refs", ALL)
def test_sections_and_regions_tile_the_path_and_reverse_with_the_same_keys(make, net, a, b, window, refs):
    board = make()
    fwd = channel(board, a, b, net=net, refs=refs, window_mm=window)
    rev = channel(board, a, b, net=net, refs=refs, window_mm=window, reverse=True)
    conserved(fwd)
    conserved(rev)
    total = fwd.path.track_length_mm
    assert len(fwd.sections) == len(rev.sections)
    for s, r in zip(fwd.sections, reversed(rev.sections)):
        assert abs(s.start_mm - (total - r.end_mm)) <= TOL and abs(s.end_mm - (total - r.start_mm)) <= TOL
        assert (s.layer, s.uniform, s.no_reference, s.width_mm) == (r.layer, r.uniform, r.no_reference,
                                                                     r.width_mm)
        assert s.key == r.key
    assert [x.kinds for x in fwd.regions] == [x.kinds for x in reversed(rev.regions)]


@pytest.mark.parametrize("make, net, a, b, window, refs", ALL)
def test_every_cut_is_valid_0_3a_input(make, net, a, b, window, refs):
    """Without solving: the conversion builds a CrossSection (0.3a validates it on solve)."""
    cs = channel(make(), a, b, net=net, refs=refs, window_mm=window)
    for key, cut in cs.cuts.items():
        xs = cut.cross_section()
        assert xs.conductors[0].role == "signal" and xs.conductors[0].net == net
        assert key == cut.key
    assert set(cs.cuts) == {k for s in cs.sections for k in s.keys}


@pytest.mark.parametrize("make, net, a, b, window, refs", ALL)
def test_every_distinct_cut_solves(make, net, a, b, window, refs):
    """0.3a validates on solve: every distinct cut (uniform or not) of every gate board."""
    _needs_rust()
    from coppernicus.engine.si import xsection
    cs = channel(make(), a, b, net=net, refs=refs, window_mm=window)
    for cut in cs.cuts.values():
        res = xsection.solve(cut.cross_section())
        assert res.names[0] == "signal" and res.c_f_per_m[0, 0] > 0


# ---------------------------------------------------------------------- cuts and keys

def test_the_cut_s_dielectric_bands_come_from_the_si_stackup():
    cs = channel(syn.microstrip_board(), ("U1", "1"), ("U2", "1"),
                 materials=syn.si_materials(loss_tangent=0.015))
    bands = cs.sections[0].cut.dielectrics
    cu = {c.name: c for c in syn.si_stackup().copper}

    def mid(n):
        return cu[n].z_bottom_mm + cu[n].thickness_mm / 2
    expect = [(cu["B.Cu"].z_bottom_mm + cu["B.Cu"].thickness_mm, mid("In2.Cu")),
              (mid("In2.Cu"), mid("In1.Cu")), (mid("In1.Cu"), cu["F.Cu"].z_bottom_mm)]
    got = [z for b in bands for z in (b.z0_mm, b.z1_mm)]
    assert got == pytest.approx([z for pair in expect for z in pair], abs=1e-12)
    assert {(b.epsilon_r, b.loss_tangent) for b in bands} == {(syn.AC_ER, 0.015)}
    other = channel(syn.microstrip_board(), ("U1", "1"), ("U2", "1"))
    assert other.sections[0].key != cs.sections[0].key        # the materials are in the key


def test_the_solder_mask_is_carried_in_the_cut_and_its_key():
    full = syn.si_materials()
    er = Material(3.8, "board", "test", (3.3, 4.0))
    masked = SiStackup(full.dielectrics, mask_top=SolderMask("F.Mask", 0.02, er))
    plain = channel(syn.microstrip_board(), ("U1", "1"), ("U2", "1")).sections[0].cut
    cut = channel(syn.microstrip_board(), ("U1", "1"), ("U2", "1"), materials=masked).sections[0].cut
    assert cut.masks == (sec.CutMask("F.Mask", 0.02, 3.8),) and plain.masks == ()
    assert cut.dielectrics == plain.dielectrics and cut.key != plain.key


def test_the_key_holds_each_mask_s_epsilon_r_and_thickness_even_without_a_thickness():
    """Step D review V-M1: the key describes the cut's materials exactly, so a mask whose thickness
    is None (the file gives none) or 0 still puts its εr and that thickness in the key: a mask-εr
    variant on such a mask is a key of its own, never the base cut's (the variant warns it changes
    nothing physically). Two cuts with the same masks share a key, in either order."""
    plain = channel(syn.microstrip_board(), ("U1", "1"), ("U2", "1")).sections[0].cut

    def with_masks(*masks):
        return sec.Cut(plain.signal, plain.copper, plain.dielectrics, plain.window_mm, masks)
    keys = {}
    for t in (None, 0.0, 0.02):
        for er in (3.3, 3.8, 4.0):
            keys[(t, er)] = with_masks(sec.CutMask("F.Mask", t, er)).key
    assert len(set(keys.values())) == len(keys)                 # every (thickness, εr) its own key
    assert plain.key not in keys.values()                       # and none the unmasked cut's
    assert with_masks(sec.CutMask("F.Mask", None, 3.3)).key == keys[(None, 3.3)]
    top, bottom = sec.CutMask("F.Mask", None, 3.3), sec.CutMask("B.Mask", None, 3.8)
    assert with_masks(top, bottom).key == with_masks(bottom, top).key
    assert with_masks(top, bottom).key != with_masks(top, replace(bottom, epsilon_r=4.0)).key
    canon = with_masks(top).canonical()
    assert ("F.Mask", None, 3.3) in canon[-1]                   # the mask's own entry, εr included
    # the reported case, through the real path: a board stackup whose masks have no thickness, and
    # the same with a solder-mask εr override (a mask-εr variant): different keys on every section
    full = syn.si_materials()
    er = Material(3.8, "board", "test", (3.3, 4.0))
    bare = SiStackup(full.dielectrics, mask_top=SolderMask("F.Mask", None, er),
                     mask_bottom=SolderMask("B.Mask", None, er))
    varied = stackup.apply_overrides(bare, stackup.MaterialOverrides(solder_mask_epsilon_r=4.0))
    base = channel(syn.microstrip_board(), ("U1", "1"), ("U2", "1"), materials=bare)
    other = channel(syn.microstrip_board(), ("U1", "1"), ("U2", "1"), materials=varied)
    assert [s.cut.masks[0].thickness_mm for s in base.sections] == [None] * len(base.sections)
    assert len(base.sections) == len(other.sections)
    assert all(a.key != b.key for a, b in zip(base.sections, other.sections))


def test_identical_cuts_share_one_key_and_the_key_ignores_the_walk_s_direction():
    cs = channel(syn.no_reference_board(), ("U1", "1"), ("U2", "1"))
    first, last = cs.sections[0], cs.sections[2]
    assert first.cut.canonical() == last.cut.canonical()
    assert len(cs.cuts) == 2
    mirrored = sec.Cut(first.cut.signal, tuple(c.mirrored() for c in first.cut.copper),
                       first.cut.dielectrics, (-first.cut.window_mm[1], -first.cut.window_mm[0]),
                       first.cut.masks)
    assert mirrored.key == first.key
    # a different width is a different key
    other = channel(syn.width_step_board(), ("U1", "1"), ("U2", "1"))
    assert other.sections[0].key == first.key != other.sections[1].key


def test_the_key_is_quantized_to_the_noding_grid():
    cut = channel(syn.microstrip_board(), ("U1", "1"), ("U2", "1")).sections[0].cut
    plane = cut.copper[0]
    nudged = sec.Cut(cut.signal, (sec.CutCopper(plane.role, plane.net, plane.layer,
                                                plane.u0_mm + 3e-8, plane.u1_mm, plane.z0_mm,
                                                plane.z1_mm),), cut.dielectrics, cut.window_mm, cut.masks)
    assert nudged.key == cut.key
    moved = sec.Cut(cut.signal, (sec.CutCopper(plane.role, plane.net, plane.layer,
                                               plane.u0_mm + 2e-6, plane.u1_mm, plane.z0_mm,
                                               plane.z1_mm),), cut.dielectrics, cut.window_mm, cut.masks)
    assert moved.key != cut.key


def test_cross_section_conductors_roles_and_box():
    cs = channel(syn.neighbour_board(), ("U1", "1"), ("U2", "1"))
    xs = cs.sections[2].cut.cross_section()
    assert [(c.role, c.net) for c in xs.conductors] == [("signal", "SIG"), ("signal", "AGG"),
                                                       ("reference", "GND")]
    lo, hi = cs.sections[2].cut.window_mm
    assert (xs.box.x0_mm, xs.box.x1_mm) == (lo, hi)
    zs = [z for c in cs.sections[2].cut.all_copper() for z in (c.z0_mm, c.z1_mm)]
    zs += [z for b in cs.sections[2].cut.dielectrics for z in (b.z0_mm, b.z1_mm)]
    # the box's own formula (a min or max and a half width): 1e-12 relative (rounding only, every OS)
    assert xs.box.z0_mm == pytest.approx(min(zs) - (hi - lo) / 2, rel=1e-12, abs=0.0)
    assert xs.box.z1_mm == pytest.approx(max(zs) + (hi - lo) / 2, rel=1e-12, abs=0.0)


def _needs_rust():
    from coppernicus.engine import meshing
    if "rust" not in meshing.available():
        pytest.skip("the rust mesher (coppermesh) is not built")


@pytest.mark.parametrize("make", [syn.microstrip_board, syn.neighbour_board, syn.no_reference_board,
                                  syn.stripline_board])
def test_distinct_uniform_cuts_solve(make):
    _needs_rust()
    from coppernicus.engine.si import xsection
    cs = channel(make(), ("U1", "1"), ("U2", "1"))
    done = set()
    for s in cs.sections:
        if s.uniform and s.key not in done:
            done.add(s.key)
            res = xsection.solve(s.cut.cross_section())
            assert res.names[0] == "signal" and res.c_f_per_m[0, 0] > 0


# ---------------------------------------------------------------------- copper over pads

def _plane(b, rect=(-5.0, -15.0, 5.0, 15.0)):
    b.zone("GND", IN1, box(*rect))


def test_a_track_over_a_long_pad_belongs_to_the_pad_over_the_pad_s_length():
    """A 1 x 8 mm pad lengthwise under a track that passes over it (topology joins it at the pad's
    centre): the pad holds the track's slice for the pad's whole 8 mm."""
    b = SyntheticBoard("long_pad", syn.si_stackup())
    b.square_pad("U1", "1", "SIG", 0.0, -10.0, 0.6)
    b.square_pad("U2", "1", "SIG", 0.0, 10.0, 0.6)
    b.pad("P1", "1", "SIG", box(-0.5, -4.0, 0.5, 4.0))
    b.track("SIG", F, 0.35, (0.0, -10.0), (0.0, 10.0))
    _plane(b)
    cs = channel(b.snapshot(), ("U1", "1"), ("U2", "1"))
    check(cs, [(0.3, 6.0, F_CU, True, False), (14.0, 19.7, F_CU, True, False)])
    check_regions(cs, [(("pad",), 0, 0.3), (("pad",), 6.0, 14.0), (("pad",), 19.7, 20.0)])
    conserved(cs)
    # ending at the pad's centre and leaving lengthwise: 4 mm of it
    b = SyntheticBoard("long_pad_end", syn.si_stackup())
    b.pad("P1", "1", "SIG", box(-0.5, -4.0, 0.5, 4.0))
    b.square_pad("U2", "1", "SIG", 0.0, 10.0, 0.6)
    b.track("SIG", F, 0.35, (0.0, 0.0), (0.0, 10.0))
    _plane(b)
    cs = channel(b.snapshot(), ("P1", "1"), ("U2", "1"))
    check(cs, [(4.0, 9.7, F_CU, True, False)])
    check_regions(cs, [(("pad",), 0, 4.0), (("pad",), 9.7, 10.0)])


def test_pad_and_via_closer_than_their_copper_leave_no_line_between_them():
    """A via 0.6 mm from a 0.6 mm pad, its F.Cu pad 0.4 mm (clear of the SMD pad: no contact in the
    topology), its B.Cu pad 0.8 mm: through every layer the via's copper meets the F.Cu lead's
    slice from x = 0.6 - 0.4, before the SMD pad's ends at 0.3. One region holds both; the B.Cu
    line starts where the B.Cu pad leaves its slice, x = 0.6 + 0.4."""
    b = SyntheticBoard("pad_via", syn.si_stackup())
    b.square_pad("U1", "1", "SIG", 0.0, 0.0, 0.6)
    b.track("SIG", F, 0.35, (0.0, 0.0), (0.6, 0.0))
    b.typed_via("SIG", 0.6, 0.0, syn.SiLine.LAYERS, "through", pad_mm={F: 0.4, syn.B: 0.8})
    b.track("SIG", syn.B, 0.35, (0.6, 0.0), (10.0, 0.0))
    b.square_pad("U2", "1", "SIG", 10.0, 0.0, 0.6, layers=(syn.B,))
    _plane(b, (-5.0, -5.0, 15.0, 5.0))
    cs = channel(b.snapshot(), ("U1", "1"), ("U2", "1"))
    check(cs, [(1.0, 9.7, B_CU, True, False)])
    check_regions(cs, [(("pad", "via"), 0, 1.0), (("pad",), 9.7, 10.0)])
    conserved(cs)


# ---------------------------------------------------------------------- the window's edge

def _straight(name, extra):
    b = SyntheticBoard(name, syn.si_stackup())
    syn._ends(b, "SIG", (0.0, 0.0), (20.0, 0.0))
    b.track("SIG", F, 0.35, (0.0, 0.0), (20.0, 0.0))
    b.zone("GND", IN1, box(-5.0, -10.0, 25.0, 10.0))
    extra(b)
    return b.snapshot()


def test_neighbour_copper_cut_by_the_window_s_edge_is_listed_and_not_solver_input():
    """A neighbour track straddling the window's edge (y = 6) and an unconfirmed plane wider than
    the window: both cut at the window; 0.3a needs signal conductors strictly inside its box."""
    board = _straight("straddle", lambda b: b.track("AGG", F, 0.35, (-2.0, WINDOW), (22.0, WINDOW)))
    cs = channel(board, ("U1", "1"), ("U2", "1"))
    check(cs, [(0.3, 19.7, F_CU, True, False)])
    cut = cs.sections[0].cut
    assert [(c.net, c.u0_mm, c.u1_mm) for c in cut.clipped() if c.net == "AGG"] == [
        ("AGG", pytest.approx(WINDOW - 0.175, abs=TOL), WINDOW)]
    assert [(i.kind, i.section, i.items) for i in cs.issues if i.kind == sec.WINDOW_EDGE] == [
        (sec.WINDOW_EDGE, 0, ("AGG",))]
    with pytest.raises(ValueError, match="window's edge"):
        cut.cross_section()
    board = _straight("power", lambda b: b.zone("+3V3", syn.IN2, box(-5.0, -10.0, 25.0, 10.0)))
    cs = channel(board, ("U1", "1"), ("U2", "1"))
    assert [i.items for i in cs.issues if i.kind == sec.WINDOW_EDGE] == [("+3V3",)]
    with pytest.raises(ValueError, match="window's edge"):
        cs.sections[0].cut.cross_section()
    # confirmed as a reference, the plane is clipped to the box like the GND plane: solver input
    cs = channel(board, ("U1", "1"), ("U2", "1"), refs=("GND", "+3V3"))
    assert not [i for i in cs.issues if i.kind == sec.WINDOW_EDGE]
    xs = cs.sections[0].cut.cross_section()
    assert [c.name for c in xs.conductors] == ["signal", "reference:+3V3", "reference:GND"]


# ---------------------------------------------------------------------- copper joined by overlap

def test_collinear_overlap_is_redundant_copper_not_a_region():
    """Two collinear tracks overlapping from x = 10 to 12 (1.2 joins them by overlap, a loop of
    copper on copper): the overlapped copper is the line itself, one section pad to pad."""
    b = SyntheticBoard("overlap", syn.si_stackup())
    syn._ends(b, "SIG", (0.0, 0.0), (20.0, 0.0))
    b.track("SIG", F, 0.35, (0.0, 0.0), (12.0, 0.0))
    b.track("SIG", F, 0.35, (10.0, 0.0), (20.0, 0.0))
    b.zone("GND", IN1, box(-5.0, -10.0, 25.0, 10.0))
    cs = channel(b.snapshot(), ("U1", "1"), ("U2", "1"))
    check(cs, [(0.3, 19.7, F_CU, True, False)])
    check_regions(cs, [(("pad",), 0, 0.3), (("pad",), 19.7, 20.0)])
    conserved(cs)
    red = [i for i in cs.issues if i.kind == sec.REDUNDANT_COPPER]
    assert len(red) == 1 and red[0].items == ("track#1",)
    assert not [i for i in cs.issues if i.kind == sec.SELF_COUPLING]


def test_a_track_end_overlapping_the_line_s_side_is_a_branch():
    """A track whose end lies on the line's copper, off its centre-line (1.2 joins it by overlap):
    joined copper, a branch W/2 each side of the junction, not a cut."""
    b = SyntheticBoard("overlap_t", syn.si_stackup())
    syn._ends(b, "SIG", (0.0, 0.0), (20.0, 0.0))
    b.track("SIG", F, 0.35, (0.0, 0.0), (20.0, 0.0))
    b.track("SIG", F, 0.35, (10.0, 0.1), (10.0, 5.0))
    b.zone("GND", IN1, box(-5.0, -10.0, 25.0, 10.0))
    cs = channel(b.snapshot(), ("U1", "1"), ("U2", "1"))
    check(cs, [(0.3, 9.825, F_CU, True, False), (10.175, 19.7, F_CU, True, False)])
    check_regions(cs, [(("pad",), 0, 0.3), (("branch",), 9.825, 10.175), (("pad",), 19.7, 20.0)])
    conserved(cs)
    assert not [i for i in cs.issues if i.kind == sec.REDUNDANT_COPPER]


# ---------------------------------------------------------------------- issues

def test_same_net_copper_in_the_window_is_listed_not_cut():
    """U1 -> U3 of the T branch: its last run (y = -5) has the U1 run and the U2 branch (same net,
    not on its ends) within 6 mm: listed, never put in the cut."""
    cs = channel(syn.t_branch_board(), ("U1", "1"), ("U3", "1"))
    issues = [i for i in cs.issues if i.kind == sec.SELF_COUPLING]
    assert [i.section for i in issues] == [2]
    assert all(c.net != "SIG" for s in cs.sections for c in s.cut.copper)


def test_floating_copper_is_in_the_cut_and_listed_and_not_yet_0_3a_input():
    b = SyntheticBoard("floating", syn.si_stackup())
    syn._ends(b, "SIG", (0.0, 0.0), (20.0, 0.0))
    b.track("SIG", F, 0.35, (0.0, 0.0), (20.0, 0.0))
    b.zone("", F, box(5.0, 1.0, 15.0, 2.0))
    _plane(b, (-5.0, -5.0, 25.0, 5.0))
    cs = channel(b.snapshot(), ("U1", "1"), ("U2", "1"))
    assert len(cs.sections) == 3
    mid = cs.sections[1]
    assert abs(mid.start_mm - 5.0) <= TOL and abs(mid.end_mm - 15.0) <= TOL
    assert [c.role for c in mid.cut.copper if c.layer == F_CU] == ["floating"]
    assert [i.section for i in cs.issues if i.kind == sec.FLOATING] == [1]
    with pytest.raises(ValueError, match="floating"):
        mid.cut.cross_section()


def test_other_net_copper_touching_the_line_is_listed():
    b = SyntheticBoard("touch", syn.si_stackup())
    syn._ends(b, "SIG", (0.0, 0.0), (20.0, 0.0))
    b.track("SIG", F, 0.35, (0.0, 0.0), (20.0, 0.0))
    b.track("AGG", F, 0.35, (5.0, 0.3), (15.0, 0.3))
    _plane(b, (-5.0, -5.0, 25.0, 5.0))
    cs = channel(b.snapshot(), ("U1", "1"), ("U2", "1"))
    touched = [i for i in cs.issues if i.kind == sec.TOUCHING]
    assert touched and all("AGG" in i.items for i in touched)


# ---------------------------------------------------------------------- input errors

def test_reference_nets_must_be_board_nets_other_than_the_line_s():
    board = syn.microstrip_board()
    with pytest.raises(sec.SectionsError, match="NOPE"):
        channel(board, ("U1", "1"), ("U2", "1"), refs=("NOPE",))
    with pytest.raises(sec.SectionsError, match="SIG"):
        channel(board, ("U1", "1"), ("U2", "1"), refs=("GND", "SIG"))


def test_the_default_window_is_30_h_of_the_nearest_dielectric():
    """Task 1.3 moved it to stackup.py (shared by 1.3 and 1.4); sections uses that one."""
    board = syn.microstrip_board()
    assert sec.default_window_mm is stackup.default_window_mm
    assert all(stackup.default_window_mm(board, layer) == WINDOW for layer in syn.SiLine.LAYERS)
    with pytest.raises(EngineError, match="not in the board"):
        stackup.default_window_mm(board, 99)
    cs = channel(board, ("U1", "1"), ("U2", "1"))
    assert cs.window_mm == {"F.Cu": WINDOW}


def test_window_must_be_wider_than_the_track():
    with pytest.raises(sec.SectionsError, match="window"):
        channel(syn.microstrip_board(), ("U1", "1"), ("U2", "1"), window_mm=0.1)


def test_an_arc_not_wider_in_radius_than_half_its_width_is_an_error():
    b = SyntheticBoard("tiny_arc", syn.si_stackup())
    syn._ends(b, "SIG", (-5.0, 0.0), (5.2, 0.0))
    b.track("SIG", F, 0.35, (-5.0, 0.0), (0.0, 0.0))
    b.arc("SIG", F, 0.35, (0.0, 0.0), (0.1, 0.1), (0.2, 0.0))
    b.track("SIG", F, 0.35, (0.2, 0.0), (5.2, 0.0))
    with pytest.raises(sec.SectionsError, match="arc radius"):
        channel(b.snapshot(), ("U1", "1"), ("U2", "1"), refs=())


def test_a_missing_dielectric_is_an_error():
    full = syn.si_materials()
    partial = SiStackup(full.dielectrics[:2])
    with pytest.raises(sec.SectionsError, match="In2.Cu.*B.Cu"):
        channel(syn.microstrip_board(), ("U1", "1"), ("U2", "1"), materials=partial)
    with pytest.raises(sec.SectionsError, match="stackup"):
        channel(syn.microstrip_board(), ("U1", "1"), ("U2", "1"), materials=SiStackup.empty())


def test_a_path_of_another_net_s_graph_is_an_error():
    board = syn.series_r_board()
    ga, gb = net_graph(board, "SIG_A"), net_graph(board, "SIG_B")
    path = gb.path(gb.pad_nodes("R1", "2")[0].id, gb.pad_nodes("U2", "1")[0].id)
    with pytest.raises(sec.SectionsError, match="path"):
        sec.channel_sections(board, ga, path, REFS, syn.si_materials())


def test_assumptions_and_stackup_notes_are_returned():
    cs = channel(syn.microstrip_board(), ("U1", "1"), ("U2", "1"))
    text = " ".join(cs.assumptions)
    for needle in ("window", "slice", "midpoint", "mirror", "mask", "mid-plane", "both ends", "1.6b",
                   "clearance hole", "shorter than 0.01 mm"):
        assert needle in text
    assert any("copper resistivity" in a for a in cs.assumptions)      # SiStackup's own


# ---------------------------------------------------------------------- coordinator rulings (1.4)

@pytest.mark.parametrize("make, net, a, b, window, refs", ALL)
def test_regions_name_their_items_and_with_the_sections_add_up_to_the_path(make, net, a, b, window, refs):
    """Ruling 1: the stretches the line does not cover are returned as regions, with the pad's,
    via's or branch's item and the region's length along the path; sections + regions = path."""
    board = make()
    graph = net_graph(board, net)
    cs = channel(board, a, b, net=net, refs=refs, window_mm=window)
    total = math.fsum([x.length_mm for x in cs.sections] + [r.length_mm for r in cs.regions])
    assert abs(total - cs.path.track_length_mm) <= TOL
    for r in cs.regions:
        assert r.node_items, r
        for n, items in zip(r.nodes, r.node_items):
            node = graph.nodes[n]
            assert items
            if node.kind in ("pad", "via"):
                assert items == (node.item,)


def test_region_items_on_the_stripline_and_the_stub():
    cs = channel(syn.stripline_board(), ("U1", "1"), ("U2", "1"))
    # the path crosses each via F.Cu -> In1.Cu -> In2.Cu: three of its nodes
    assert [(r.kinds, r.node_items) for r in cs.regions] == [
        (("pad",), (("u1_1",),)), (("via",), (("v0",),) * 3), (("via",), (("v1",),) * 3),
        (("pad",), (("u2_1",),))]
    board = syn.stub_board()
    graph = net_graph(board, "SIG")
    cs = channel(board, ("U1", "1"), ("U2", "1"))
    stub = [e.item for e in graph.edges if e.kind == "track" and e.id not in
            {st.edge.id for st in cs.path.steps}]
    assert cs.regions[1].kinds == ("branch",) and cs.regions[1].node_items == (tuple(stub),)


def test_non_uniform_sections_carry_cuts_at_both_ends_and_the_middle():
    """Ruling 2a. The neighbour's round cap: the cut at the cap's start (the limit, the cap of zero
    width) is the plain line's, at its end the coupled one's; the middle is neither."""
    cs = channel(syn.neighbour_board(), ("U1", "1"), ("U2", "1"))
    plain, cap, coupled, cap2, plain2 = cs.sections
    assert not cap.uniform and not cap2.uniform
    assert cap.cut_start.key == plain.key and cap.cut_end.key == coupled.key
    assert cap2.cut_start.key == coupled.key and cap2.cut_end.key == plain2.key
    assert cap.cut.key not in (plain.key, coupled.key)
    assert cap.keys == (cap.cut_start.key, cap.cut.key, cap.cut_end.key)
    for x in (plain, coupled, plain2):
        assert x.cut_start is x.cut is x.cut_end
    assert {k for x in cs.sections for k in x.keys} == set(cs.cuts)
    # the stripline's hole sections: continuous across their events, plain at the hole's tip
    cs = channel(syn.stripline_board(), ("U1", "1"), ("U2", "1"))
    x = cs.sections
    assert x[1].cut_start.key == x[0].key and x[1].cut_end.key == x[2].cut_start.key
    assert x[9].cut_end.key == x[10].key and x[8].cut_end.key == x[9].cut_start.key


def test_sections_shorter_than_10_um_are_counted_not_merged():
    """Ruling 2c: the stripline's two 6.26 µm sections stay, counted in the assumptions."""
    g = syn.Stripline
    cs = channel(syn.stripline_board(), ("U1", "1"), ("U2", "1"))
    short = cs.short_sections()
    xi = gon_x(g.ANTIPAD / 2, g.W_INNER / 2)
    assert [x.index for x in short] == [4, 6]
    assert abs(math.fsum(x.length_mm for x in short) - 2 * (g.ANTIPAD / 2 - xi)) <= TOL
    text = " ".join(cs.assumptions)
    assert "2 sections shorter than 0.01 mm" in text and f"{2 * (g.ANTIPAD / 2 - xi):.6f} mm" in text


def _coplanar_gnd(b):
    """A GND track on F.Cu 1 mm beside the line, and a +3V3 plane on In2.Cu."""
    b.track("GND", F, 0.35, (-2.0, 1.0), (22.0, 1.0))
    b.zone("+3V3", syn.IN2, box(-5.0, -10.0, 25.0, 10.0))


def test_reference_nets_per_layer():
    """Ruling 6: {layer: [nets]} as Task 1.3 proposes them, by name or id; a flat list applies to
    every layer."""
    board = _straight("per_layer", _coplanar_gnd)

    def roles(cs):
        return sorted({(c.net, c.layer, c.role) for c in cs.sections[0].cut.copper})
    flat = channel(board, ("U1", "1"), ("U2", "1"), refs=("GND", "+3V3"))
    assert roles(flat) == [("+3V3", "In2.Cu", "reference"), ("GND", "F.Cu", "reference"),
                           ("GND", "In1.Cu", "reference")]
    # fix round 1, I2: a net confirmed on any layer is reference wherever its copper lies (one
    # net, one conductor): GND on F.Cu is reference too, though listed on In1.Cu only
    per = channel(board, ("U1", "1"), ("U2", "1"), refs={"In1.Cu": ["GND"], "In2.Cu": ["+3V3"]})
    assert roles(per) == roles(flat)
    by_id = channel(board, ("U1", "1"), ("U2", "1"), refs={IN1: ["GND"], syn.IN2: ["+3V3"]})
    assert by_id.sections[0].key == per.sections[0].key == flat.sections[0].key
    assert per.reference_nets["In1.Cu"] == ("GND",) and per.reference_nets["F.Cu"] == ()
    assert flat.reference_nets["F.Cu"] == ("GND", "+3V3")
    xs = per.sections[0].cut.cross_section()
    assert [c.name for c in xs.conductors] == ["signal", "reference:+3V3", "reference:GND"]
    # the per-layer list decides the verdict: +3V3 confirmed on B.Cu only is reference copper (0 V)
    # on In2.Cu, but no listed layer's reference lies in the cut: "no reference"; GND, confirmed
    # nowhere, is a neighbour
    only_b = channel(board, ("U1", "1"), ("U2", "1"), refs={"B.Cu": ["+3V3"]})
    x = only_b.sections[0]
    assert roles(only_b) == [("+3V3", "In2.Cu", "reference"), ("GND", "F.Cu", "neighbour"),
                             ("GND", "In1.Cu", "neighbour")]
    assert x.no_reference and not x.cut.no_reference
    assert [i.section for i in only_b.issues if i.kind == sec.NO_REFERENCE] == [0]
    assert not per.sections[0].no_reference
    with pytest.raises(sec.SectionsError, match="Nope.Cu"):
        channel(board, ("U1", "1"), ("U2", "1"), refs={"Nope.Cu": ["GND"]})
    with pytest.raises(sec.SectionsError, match="NOPE"):
        channel(board, ("U1", "1"), ("U2", "1"), refs={"In1.Cu": ["NOPE"]})


def test_a_stub_folded_back_along_the_line_through_its_junction_is_listed():
    """Ruling 7: a stub from the junction J = (20, 0) back to (12, 1) (one piece, tan φ = 1/8)
    runs inside the line's window behind J. Its copper meets the line's slice back to where its
    lower edge, u = (20 - s) tan φ - (W/2) / cos φ, reaches u = W/2: a branch region from
    20 - (W/2)(1 + 1/cos φ)/tan φ; beyond it, in section 0's window, it is self-coupling."""
    b = SyntheticBoard("folded", syn.si_stackup())
    syn._ends(b, "SIG", (0.0, 0.0), (40.0, 0.0))
    b.track("SIG", F, 0.35, (0.0, 0.0), (20.0, 0.0))
    b.track("SIG", F, 0.35, (20.0, 0.0), (40.0, 0.0))
    b.track("SIG", F, 0.35, (20.0, 0.0), (12.0, 1.0))
    b.zone("GND", IN1, box(-5.0, -10.0, 45.0, 10.0))
    cs = channel(b.snapshot(), ("U1", "1"), ("U2", "1"))
    tan, cos = 1 / 8, 8 / math.sqrt(65)
    start = 20 - 0.175 * (1 + 1 / cos) / tan
    check(cs, [(0.3, start, F_CU, True, False), (20.175, 39.7, F_CU, True, False)])
    check_regions(cs, [(("pad",), 0, 0.3), (("branch",), start, 20.175), (("pad",), 39.7, 40.0)])
    issues = [i for i in cs.issues if i.kind == sec.SELF_COUPLING]
    assert [(i.section, i.items) for i in issues] == [(0, ("track#2",))]
    # the T branch's arms leave its junction square-on or forward: none listed (as before)
    cs = channel(syn.t_branch_board(), ("U1", "1"), ("U2", "1"))
    assert not [i for i in cs.issues if i.kind == sec.SELF_COUPLING]


# ---------------------------------------------------------------------- fix round 1 (review I1, I2)

def _rot(theta):
    c, s_ = math.cos(theta), math.sin(theta)

    def f(x, y):
        return (c * x - s_ * y, s_ * x + c * y)
    return f


def _rotated_neighbour(theta, via=False):
    """The neighbour board rotated about the origin by theta (the review's probe P2); with
    ``via``, also an AGG through via 1.5 mm beside the line at x = 20, the plane with a 1.0 mm
    clearance hole around it."""
    from shapely import affinity
    r = _rot(theta)
    g = syn.Neighbour
    b = SyntheticBoard(f"rot_{theta:.3f}", syn.si_stackup())
    for ref, x in (("U1", g.X0), ("U2", g.X1)):
        b.pad(ref, "1", g.NET, affinity.rotate(box(x - 0.3, -0.3, x + 0.3, 0.3), theta, origin=(0, 0),
                                               use_radians=True))
    b.track(g.NET, F, g.W, r(g.X0, 0.0), r(g.X1, 0.0))
    plane = box(*g.PLANE)
    b.track(g.NET_AGG, F, g.W, r(g.X_AGG[0], g.Y_AGG), r(g.X_AGG[1], g.Y_AGG))
    if via:
        b.typed_via("AGG", *r(20.0, 1.5), syn.SiLine.LAYERS, "through")
        plane = plane.difference(Point(20.0, 1.5).buffer(0.5, quad_segs=16))
    b.zone("GND", IN1, affinity.rotate(plane, theta, origin=(0, 0), use_radians=True))
    return b.snapshot()


ANGLES = [0.0, 0.3, math.radians(17), math.pi / 4, 1.0]


def _no_slivers_and_solves(cs):
    for cut in cs.cuts.values():
        assert all(c.u1_mm - c.u0_mm >= sec.MIN_CHORD_MM for c in cut.copper), cut
    for a, b in zip(cs.sections, cs.sections[1:]):
        if a.end.kind == "cut":              # continuous events here (no outline along a cut)
            assert a.cut_end.key == b.cut_start.key, (a.index, b.index)
    from coppernicus.engine import meshing
    from coppernicus.engine.si import xsection
    if "rust" in meshing.available():        # the geometry above is checked without it
        for cut in cs.cuts.values():
            xsection.solve(cut.cross_section())


@pytest.mark.parametrize("theta", ANGLES)
def test_rotated_neighbour_end_cuts_have_no_tangent_slivers(theta):
    """Review I1 / probe P2: at the neighbour's round ends the cut is tangent to a circle; the
    limit has no copper there, whatever the rounding: the cap's start cut is the plain line's,
    its end cut the coupled one's; three keys in all; every cut solves."""
    g = syn.Neighbour
    cs = channel(_rotated_neighbour(theta), ("U1", "1"), ("U2", "1"))
    pad, r = g.PAD / 2, g.W / 2
    a, b = g.X_AGG
    check(cs, [(pad, a - r, F_CU, True, False), (a - r, a, F_CU, False, False),
               (a, b, F_CU, True, False), (b, b + r, F_CU, False, False),
               (b + r, g.X1 - pad, F_CU, True, False)])
    plain, cap, coupled, cap2, plain2 = cs.sections
    assert cap.cut_start.key == plain.key and cap.cut_end.key == coupled.key
    assert cap2.cut_start.key == coupled.key and cap2.cut_end.key == plain2.key
    assert len(cs.cuts) == 3
    _no_slivers_and_solves(cs)


@pytest.mark.parametrize("theta", ANGLES)
def test_other_net_via_beside_the_line_end_cuts_have_no_slivers_and_all_solve(theta):
    """Review I1 / probe P2: the rotated neighbour board and an AGG through via 1.5 mm beside the
    line at x = 20, its pads and barrel tangent to the cut at x = 20 ± 0.3 and 20 ± 0.15. The
    sections tile the line (pads to pads); every start, middle and end cut solves; consecutive
    cuts agree at every event."""
    cs = channel(_rotated_neighbour(theta, via=True), ("U1", "1"), ("U2", "1"))
    conserved(cs)
    starts = sorted(round(x.start_mm, 6) for x in cs.sections)
    for e in (20 - 0.3, 20 - 0.15, 20 + 0.15, 20 + 0.3):
        assert round(e, 6) in starts
    g = syn.Neighbour
    assert sum(x.length_mm for x in cs.sections) == pytest.approx(g.X1 - g.X0 - g.PAD, abs=TOL)
    _no_slivers_and_solves(cs)
    assert any("shorter than 0.001 mm" in a for a in cs.assumptions)


def test_a_gnd_via_with_gnd_listed_on_inner_layers_is_all_reference():
    """Review I2 / probe P1: GND planes on In1 and In2, a GND through via 1.5 mm beside the line,
    refs {In1: [GND], In2: [GND]}: its pads on every layer and its barrel are reference:GND (one
    net, one conductor), and every cut solves."""
    b = SyntheticBoard("gnd_via", syn.si_stackup())
    syn._ends(b, "SIG", (0.0, 0.0), (20.0, 0.0))
    b.track("SIG", F, 0.35, (0.0, 0.0), (20.0, 0.0))
    b.zone("GND", IN1, box(-5.0, -10.0, 25.0, 10.0))
    b.zone("GND", syn.IN2, box(-5.0, -10.0, 25.0, 10.0))
    b.typed_via("GND", 10.0, 1.5, syn.SiLine.LAYERS, "through")
    cs = channel(b.snapshot(), ("U1", "1"), ("U2", "1"), refs={"In1.Cu": ["GND"], "In2.Cu": ["GND"]})
    for cut in cs.cuts.values():
        assert {c.role for c in cut.copper} == {"reference"}
        assert [c.name for c in cut.cross_section().conductors] == ["signal", "reference:GND"]
    assert {c.layer for cut in cs.cuts.values() for c in cut.copper} == {"F.Cu", "In1.Cu", "In2.Cu",
                                                                          "B.Cu", ""}
    assert not [x for x in cs.sections if x.no_reference]
    _no_slivers_and_solves(cs)


def test_fix_round_1_assumptions():
    text = " ".join(channel(syn.arcs_board(), ("U1", "1"), ("U2", "1"), window_mm=2.0).assumptions)
    for needle in ("0 copper chords shorter than 0.001 mm", "any layer", "track-to-arc joint",
                   "not a section boundary"):
        assert needle in text


def test_a_disc_s_one_sided_limit_is_decided_on_the_probe_line():
    """Review I1: a cut line just inside a disc's edge (a chord of ~3e-6 mm, above the merge
    tolerance) has the chord in the limit from the inside and none from the outside."""
    disc = sec._DiscShape("AGG", F_CU, 0.0, 0.035, "v", (0.0, 0.0), 1.0)
    d = np.array([1.0, 0.0])

    def at(y):
        return np.array([0.0, y])
    y = 1.0 - 1e-12
    (a, b), = disc.chords(at(y), d, -2.0, 2.0)
    assert 1e-6 < b - a < 1e-5 and a == -b
    assert disc.chords(at(y), d, -2.0, 2.0, probe=(at(1.0 - 1e-9), d)) == [(a, b)]
    assert disc.chords(at(y), d, -2.0, 2.0, probe=(at(1.0 + 1e-9), d)) == []
