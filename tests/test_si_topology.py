"""Layer-aware SI topology (engine/si/topology.py) on the synthetic SI boards (engine/synthetic.py).

Gates (task 1.2): each synthetic board gives the expected graph (node and edge counts, path lengths
exact to 1e-9 mm for straight and arc geometry) and its full issue list; the coincident-XY trap is
NOT connected. Expected lengths are the boards' closed forms, written out here.
"""

import dataclasses
import math

import pytest
from shapely.geometry import Polygon, box

from coppernicus.engine.si import topology
from coppernicus.engine.si.topology import (
    ARC,
    COINCIDENT_XY,
    DANGLING_END,
    ISLANDS,
    LOOP,
    OVERLAP,
    UNPLATED_PAD,
    ZERO_LENGTH,
    ZONE,
    NetGraph,
    TopologyError,
    net_graph,
)
from coppernicus.engine.synthetic import (
    IN1,
    IN2,
    Arcs,
    B,
    F,
    LayerChange,
    Microstrip,
    NoReference,
    SeriesR,
    SiLine,
    Stripline,
    Stub,
    SyntheticBoard,
    TBranch,
    Trap,
    arcs_board,
    layer_change_board,
    microstrip_board,
    no_reference_board,
    series_r_board,
    si_stackup,
    stripline_board,
    stub_board,
    t_branch_board,
    trap_board,
)

GATE_MM = 1e-9          # path lengths: exact by construction (absolute, mm)


def kinds(g: NetGraph):
    return sorted(i.kind for i in g.issues)


def pad(g: NetGraph, ref: str, pin: str = "1") -> int:
    nodes = g.pad_nodes(ref, pin)
    assert nodes, f"no pad node {ref}.{pin}"
    return nodes[0].id


def node_at(g: NetGraph, x: float, y: float, layer: int):
    hits = [n for n in g.nodes if n.layer_id == layer and math.hypot(n.x_mm - x, n.y_mm - y) <= 1e-9]
    assert len(hits) == 1, hits
    return hits[0]


def z_mid(stackup, layer):
    return stackup.layer(layer).z_mid_mm


def assert_plain(value):
    """Plain data only: no KiPI objects leave the graph."""
    if dataclasses.is_dataclass(value):
        for f in dataclasses.fields(value):
            assert_plain(getattr(value, f.name))
    elif isinstance(value, (tuple, list)):
        for v in value:
            assert_plain(v)
    else:
        assert value is None or isinstance(value, (int, float, str, bool)), type(value)


# ---------------------------------------------------------------------- gate boards

def test_microstrip_line(si_row):
    g = net_graph(microstrip_board(), Microstrip.NET)
    assert (len(g.nodes), len(g.edges)) == (2, 1)
    assert g.issues == ()
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    si_row("1.2-length", abs(p.track_length_mm - (Microstrip.X1 - Microstrip.X0)), GATE_MM, case="microstrip")
    assert abs(p.track_length_mm - (Microstrip.X1 - Microstrip.X0)) <= GATE_MM
    assert p.barrel_length_mm == 0.0
    assert p.unique
    assert g.edges[0].kind == "track" and g.edges[0].width_mm == SiLine.W and g.edges[0].layer_id == F


def test_stripline_line(si_row):
    si_row("1.2-graph", case="stripline")
    snap = stripline_board()
    g = net_graph(snap, Stripline.NET)
    # two pads + a through via on each of the four layers, twice; 3 tracks + 2 x 3 barrel pieces
    assert (len(g.nodes), len(g.edges)) == (10, 9)
    assert g.issues == ()
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    lead = Stripline.X_VIA[0] - Stripline.X_PAD[0]
    assert abs(p.track_length_mm - (2 * lead + (Stripline.X_VIA[1] - Stripline.X_VIA[0]))) <= GATE_MM
    st = snap.stackup
    assert abs(p.barrel_length_mm - 2 * (z_mid(st, F) - z_mid(st, IN2))) <= GATE_MM
    assert [s.edge.kind for s in p.steps] == ["track", "via", "via", "track", "via", "via", "track"]
    inner = [s.edge for s in p.steps if s.edge.kind == "track" and s.edge.layer_id == IN2]
    assert len(inner) == 1 and inner[0].width_mm == SiLine.W_INNER
    # the via stubs (In2 -> B) are barrel ends, not dangling track ends
    for x in Stripline.X_VIA:
        stub = node_at(g, x, 0.0, B)
        assert stub.kind == "via" and g.degree(stub.id) == 1


def test_layer_change_through_a_via(si_row):
    si_row("1.2-graph", case="layer change through a via")
    snap = layer_change_board()
    g = net_graph(snap, LayerChange.NET)
    assert (len(g.nodes), len(g.edges)) == (6, 5)
    assert g.issues == ()
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert abs(p.track_length_mm - LayerChange.X1) <= GATE_MM
    st = snap.stackup
    assert abs(p.barrel_length_mm - (z_mid(st, F) - z_mid(st, B))) <= GATE_MM
    assert [g.nodes[n].layer_id for n in p.nodes] == [F, F, IN1, IN2, B, B]
    # the GND stitching via is another net: not in this graph
    assert not any((n.x_mm, n.y_mm) == LayerChange.STITCH for n in g.nodes)


def test_stub(si_row):
    si_row("1.2-graph", case="stub")
    g = net_graph(stub_board(), Stub.NET)
    # pads U1, U2; the stub lands on the main track's interior (split there); its open end
    assert (len(g.nodes), len(g.edges)) == (4, 3)
    assert kinds(g) == [DANGLING_END]
    end = g.issues[0]
    assert (end.x_mm, end.y_mm, end.layer_id) == (Stub.X_STUB, Stub.Y_END, F)
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert abs(p.track_length_mm - (Stub.X1 - Stub.X0)) <= GATE_MM
    tee = node_at(g, Stub.X_STUB, 0.0, F)
    assert tee.kind == "point" and g.degree(tee.id) == 3
    to_end = g.path(pad(g, "U1"), node_at(g, Stub.X_STUB, Stub.Y_END, F).id)
    assert abs(to_end.track_length_mm - (Stub.X_STUB - Stub.X0 + abs(Stub.Y_END))) <= GATE_MM


def test_t_branch_to_two_receivers(si_row):
    si_row("1.2-graph", case="T branch")
    g = net_graph(t_branch_board(), TBranch.NET)
    assert (len(g.nodes), len(g.edges)) == (6, 5)
    assert g.issues == ()
    jx, jy = TBranch.JUNCTION
    assert g.degree(node_at(g, jx, jy, F).id) == 3
    u1, u2, u3 = pad(g, "U1"), pad(g, "U2"), pad(g, "U3")
    assert abs(g.path(u1, u2).track_length_mm - 50.0) <= GATE_MM       # 20 + 10 + 20
    assert abs(g.path(u1, u3).track_length_mm - 35.0) <= GATE_MM       # 20 + 5 + 10
    assert abs(g.path(u2, u3).track_length_mm - 45.0) <= GATE_MM       # 30 + 15
    assert g.path(u1, u2).unique and g.path(u1, u3).unique


def test_series_resistor_between_two_nets(si_row):
    si_row("1.2-graph", case="series resistor")
    snap = series_r_board()
    a, b = SeriesR.NETS
    ga, gb = net_graph(snap, a), net_graph(snap, b)
    for g in (ga, gb):
        assert (len(g.nodes), len(g.edges)) == (2, 1)
        assert g.issues == ()
    pa = ga.path(pad(ga, "U1"), pad(ga, "R1", "1"))
    pb = gb.path(pad(gb, "R1", "2"), pad(gb, "U2"))
    assert abs(pa.track_length_mm - SeriesR.R_X[0]) <= GATE_MM
    assert abs(pb.track_length_mm - (SeriesR.X1 - SeriesR.R_X[1])) <= GATE_MM
    r1 = ga.pad_nodes("R1", "1")[0]
    assert (r1.ref, r1.pin, r1.kind) == ("R1", "1", "pad")
    assert gb.pad_nodes("R1", "2")[0].item != r1.item
    assert {f.value for f in snap.footprints if f.reference == "R1"} == {SeriesR.VALUE}


def test_arc_segments_exact_length(si_row):
    g = net_graph(arcs_board(), Arcs.NET)
    assert (len(g.nodes), len(g.edges)) == (6, 5)
    assert g.issues == ()
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    expected = 3 * Arcs.STRAIGHT + 2 * (math.pi / 2) * Arcs.R          # 30 + 5 pi
    si_row("1.2-length", abs(p.track_length_mm - expected), GATE_MM, case="straight + arcs (S-bend)")
    assert abs(p.track_length_mm - expected) <= GATE_MM
    arcs = [e for e in g.edges if e.kind == "arc"]
    assert len(arcs) == 2
    for e in arcs:
        assert abs(e.radius_mm - Arcs.R) <= GATE_MM
        assert abs(abs(e.sweep_rad) - math.pi / 2) <= 1e-9
        assert abs(e.length_mm - math.pi / 2 * Arcs.R) <= GATE_MM
    # the two quarter arcs turn opposite ways (an S-bend)
    assert arcs[0].sweep_rad * arcs[1].sweep_rad < 0


def test_section_with_no_reference_plane(si_row):
    si_row("1.2-issues", case="no reference plane")
    snap = no_reference_board()
    g = net_graph(snap, NoReference.NET)
    assert (len(g.nodes), len(g.edges)) == (2, 1)
    assert g.issues == ()
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert abs(p.track_length_mm - (NoReference.X1 - NoReference.X0)) <= GATE_MM
    # no copper of any other net over the gap, on any layer
    x0, x1 = NoReference.GAP
    gap = box(x0, -100, x1, 100)
    for z in snap.zones:
        for polys in z.filled.values():
            for q in polys:
                assert not box(*_bounds(q.outline)).intersection(gap).area > 0


def _bounds(ring):
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def test_trap_same_xy_different_layers_is_not_connected(si_row):
    si_row("1.2-trap", case="same xy, different layers")
    g = net_graph(trap_board(), Trap.NET)
    u1, u2 = pad(g, "U1"), pad(g, "U2")
    assert not g.connected(u1, u2)
    with pytest.raises(TopologyError):
        g.path(u1, u2)
    assert (len(g.nodes), len(g.edges)) == (4, 2)
    assert kinds(g) == sorted([COINCIDENT_XY, DANGLING_END, DANGLING_END, ISLANDS])
    trap = next(i for i in g.issues if i.kind == COINCIDENT_XY)
    assert (trap.x_mm, trap.y_mm) == (Trap.X_MEET, 0.0)
    assert "NOT connected" in trap.message
    assert len(g.components()) == 2


def test_trap_blind_via_that_does_not_reach_is_not_connected(si_row):
    si_row("1.2-trap", case="blind via that does not reach")
    g = net_graph(trap_board(via="blind"), Trap.NET)
    assert not g.connected(pad(g, "U1"), pad(g, "U2"))
    # pads U1, U2; the blind via on F.Cu and In1.Cu; the B.Cu track end under it
    assert (len(g.nodes), len(g.edges)) == (5, 3)
    assert kinds(g) == sorted([COINCIDENT_XY, DANGLING_END, ISLANDS])
    dangling = next(i for i in g.issues if i.kind == DANGLING_END)
    assert dangling.layer_id == B


def test_trap_through_via_connects(si_row):
    si_row("1.2-trap", case="through via connects (control)")
    snap = trap_board(via="through")
    g = net_graph(snap, Trap.NET)
    assert (len(g.nodes), len(g.edges)) == (6, 5)
    assert g.issues == ()
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert abs(p.track_length_mm - Trap.X1) <= GATE_MM
    assert abs(p.barrel_length_mm - (z_mid(snap.stackup, F) - z_mid(snap.stackup, B))) <= GATE_MM


# ---------------------------------------------------------------------- vias and pads

def _board():
    return SyntheticBoard("t", si_stackup())


def test_micro_buried_blind_vias_join_only_their_layers():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (10, 0))
    b.typed_via("N", 10.0, 0.0, (F, IN1), "micro", drill=0.1, dia=0.25)
    b.track("N", IN1, 0.2, (10, 0), (20, 0))
    b.typed_via("N", 20.0, 0.0, (IN1, IN2), "buried")
    b.track("N", IN2, 0.2, (20, 0), (30, 0))
    b.typed_via("N", 30.0, 0.0, (IN2, B), "blind")
    b.track("N", B, 0.2, (30, 0), (40, 0))
    b.square_pad("U2", "1", "N", 40.0, 0.0, 0.6, layers=(B,))
    snap = b.snapshot()
    g = net_graph(snap, "N")
    assert (len(g.nodes), len(g.edges)) == (8, 7)
    assert g.issues == ()
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert abs(p.track_length_mm - 40.0) <= GATE_MM
    assert abs(p.barrel_length_mm - (z_mid(snap.stackup, F) - z_mid(snap.stackup, B))) <= GATE_MM
    assert sorted(n.layer_id for n in g.nodes if n.kind == "via" and n.x_mm == 20.0) == [IN1, IN2]


def test_track_end_inside_via_ring_and_on_a_layer_without_pad():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (9.8, 0))                 # ends 0.2 mm from the via centre
    b.typed_via("N", 10.0, 0.0, (F, IN1, IN2, B), "through", drill=0.3, dia=0.6,
                pad_mm={F: 0.6, B: 0.6})                     # inner pads removed: the barrel only
    b.track("N", IN2, 0.2, (10.1, 0), (20, 0))             # inside the drill (r 0.15): joined
    b.track("N", IN1, 0.2, (10.3, 0), (20, 5))             # outside the drill: not joined
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6, layers=(IN2,))
    g = net_graph(b.snapshot(), "N")
    assert g.connected(pad(g, "U1"), pad(g, "U2"))
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert abs(p.track_length_mm - (9.8 + 9.9)) <= GATE_MM
    assert kinds(g) == sorted([DANGLING_END, DANGLING_END, ISLANDS])


def test_plated_pad_joins_the_layers_of_its_shapes():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (10, 0))
    b.square_pad("J1", "1", "N", 10.0, 0.0, 1.6, layers=(F, B), drill=1.0)
    b.track("N", B, 0.2, (10, 0), (20, 0))
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6, layers=(B,))
    snap = b.snapshot()
    g = net_graph(snap, "N")
    assert (len(g.nodes), len(g.edges)) == (4, 3)
    assert g.issues == ()
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert [s.edge.kind for s in p.steps] == ["track", "pad", "track"]
    assert abs(p.barrel_length_mm - (z_mid(snap.stackup, F) - z_mid(snap.stackup, B))) <= GATE_MM


@pytest.mark.parametrize("pad_type", ["npth", "unknown"])
def test_a_pad_that_is_not_plated_does_not_join_its_layers(pad_type):
    """Coordinator ruling: only a plated ("pth") pad has a barrel. A pad of another type with
    copper on several layers gets a node per layer, NOT joined, and one issue naming it."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (10, 0))
    b.square_pad("J1", "1", "N", 10.0, 0.0, 1.6, layers=(F, B), drill=1.0)
    b.pads[-1].pad_type = pad_type
    b.track("N", B, 0.2, (10, 0), (20, 0))
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6, layers=(B,))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([UNPLATED_PAD, ISLANDS])            # once: no coincident_xy as well
    issue = next(i for i in g.issues if i.kind == UNPLATED_PAD)
    assert "J1.1" in issue.message and pad_type in issue.message and issue.items == ("j1_1",)
    assert (len(g.nodes), len(g.edges)) == (4, 2)
    assert not g.connected(pad(g, "U1"), pad(g, "U2"))
    assert [n.layer_id for n in g.pad_nodes("J1")] == [F, B]


def test_a_plated_pad_on_four_layers_joins_a_track_on_an_inner_layer():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (10, 0))
    b.square_pad("J1", "1", "N", 10.0, 0.0, 1.6, layers=(F, IN1, IN2, B), drill=1.0)
    b.track("N", IN2, 0.2, (10, 0), (20, 0))
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6, layers=(IN2,))
    snap = b.snapshot()
    g = net_graph(snap, "N")
    assert g.issues == ()
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert [s.edge.kind for s in p.steps] == ["track", "pad", "pad", "track"]
    assert abs(p.barrel_length_mm - (z_mid(snap.stackup, F) - z_mid(snap.stackup, IN2))) <= GATE_MM
    assert abs(p.track_length_mm - 20.0) <= GATE_MM


def test_stacked_vias_join_on_their_shared_layer():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (10, 0))
    b.typed_via("N", 10.0, 0.0, (F, IN1), "micro", drill=0.1, dia=0.25)
    b.typed_via("N", 10.0, 0.0, (IN1, IN2), "buried", drill=0.2, dia=0.45)
    b.track("N", IN2, 0.2, (10, 0), (20, 0))
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6, layers=(IN2,))
    snap = b.snapshot()
    g = net_graph(snap, "N")
    assert g.issues == ()
    assert (len(g.nodes), len(g.edges)) == (6, 5)
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert [s.edge.kind for s in p.steps] == ["track", "via", "contact", "via", "track"]
    assert abs(p.barrel_length_mm - (z_mid(snap.stackup, F) - z_mid(snap.stackup, IN2))) <= GATE_MM


def test_via_in_pad_joins_the_pad():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.typed_via("N", 0.0, 0.0, (F, IN1, IN2, B), "through", drill=0.2, dia=0.4)
    b.track("N", B, 0.2, (0, 0), (20, 0))
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6, layers=(B,))
    g = net_graph(b.snapshot(), "N")
    assert g.issues == ()
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert [s.edge.kind for s in p.steps] == ["contact", "via", "via", "via", "track"]
    assert abs(p.track_length_mm - 20.0) <= GATE_MM


# ---------------------------------------------------------------------- contacts and issues

def test_an_item_on_a_layer_the_stackup_does_not_list_is_an_error():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", 99, 0.2, (0, 0), (10, 0))
    with pytest.raises(TopologyError, match="layer 99"):
        net_graph(b.snapshot(), "N")


def test_noding_grid_tolerance():
    def graph(gap):
        b = _board()
        b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
        b.track("N", F, 0.2, (0, 0), (10, 0))
        b.track("N", F, 0.2, (10 + gap, 0), (20, 0))
        b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6)
        return net_graph(b.snapshot(), "N")

    near = graph(0.5e-6)
    assert near.tolerance_mm == 1e-6
    assert (len(near.nodes), len(near.edges)) == (3, 2) and near.issues == ()
    # 2e-6 mm apart: not one point, but the end lies in the other track's round end, inside its
    # copper: joined at the nearest point of its centre-line (its end), declared with the distance
    far = graph(2e-6)
    assert (len(far.nodes), len(far.edges)) == (3, 2) and far.issues == ()
    assert any("distance_mm = 2e-06" in a for a in far.assumptions)
    p = far.path(pad(far, "U1"), pad(far, "U2"))
    assert abs(p.track_length_mm - (20.0 - 2e-6)) <= GATE_MM


def test_t_onto_an_arc_interior_splits_it_exactly():
    r = 5.0
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    s = math.sqrt(0.5)
    b.arc("N", F, 0.2, (0.0, 0.0), (r - r * s, r * s), (r, r))      # centre (r, 0)... quarter arc
    b.square_pad("U2", "1", "N", r, r, 0.6)
    tap = (r - r * s, r * s)
    b.track("N", F, 0.2, tap, (tap[0] - 5.0, tap[1] + 5.0))
    b.square_pad("U3", "1", "N", tap[0] - 5.0, tap[1] + 5.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert g.issues == ()
    arcs = [e for e in g.edges if e.kind == "arc"]
    assert len(arcs) == 2
    for e in arcs:
        assert abs(e.length_mm - math.pi / 4 * r) <= GATE_MM
    assert abs(g.path(pad(g, "U1"), pad(g, "U2")).track_length_mm - math.pi / 2 * r) <= GATE_MM


def test_t_onto_the_bulge_of_a_semicircle():
    """The tap lies outside the box of the arc's end points: found on the arc all the same."""
    r = 5.0
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.arc("N", F, 0.2, (0.0, 0.0), (r, -r), (2 * r, 0.0))
    b.square_pad("U2", "1", "N", 2 * r, 0.0, 0.6)
    b.track("N", F, 0.2, (r, -r), (r, -2 * r))
    b.square_pad("U3", "1", "N", r, -2 * r, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert g.issues == ()
    assert (len(g.nodes), len(g.edges)) == (4, 3)
    assert abs(g.path(pad(g, "U1"), pad(g, "U3")).track_length_mm - (math.pi / 2 * r + r)) <= GATE_MM
    assert abs(g.path(pad(g, "U1"), pad(g, "U2")).track_length_mm - math.pi * r) <= GATE_MM


def test_crossing_tracks_are_joined_at_the_crossing():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (20, 0))
    b.square_pad("U3", "1", "N", 10.0, -5.0, 0.6)
    b.square_pad("U4", "1", "N", 10.0, 5.0, 0.6)
    b.track("N", F, 0.2, (10, -5), (10, 5))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]                       # connected by copper; unusual routing
    cross = g.issues[0]
    assert (cross.x_mm, cross.y_mm) == pytest.approx((10.0, 0.0), abs=1e-9)
    assert len(cross.items) == 2 and cross.distance_mm == 0.0
    assert (len(g.nodes), len(g.edges)) == (5, 4)
    assert g.degree(node_at(g, 10.0, 0.0, F).id) == 4
    assert abs(g.path(pad(g, "U1"), pad(g, "U3")).track_length_mm - 15.0) <= GATE_MM
    assert abs(g.path(pad(g, "U1"), pad(g, "U2")).track_length_mm - 20.0) <= GATE_MM


def test_three_tracks_through_one_point_make_one_junction():
    b = _board()
    ends = (((-5, 0), (5, 0)), ((0, -5), (0, 5)), ((-5, -5), (5, 5)))
    for k, (s, e) in enumerate(ends):
        b.square_pad(f"A{k}", "1", "N", *s, 0.6)
        b.square_pad(f"B{k}", "1", "N", *e, 0.6)
        b.track("N", F, 0.2, s, e)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP] * 3                   # one per pair, all joined at one node
    assert (len(g.nodes), len(g.edges)) == (7, 6)
    assert abs(g.path(pad(g, "A0"), pad(g, "B2")).track_length_mm - (5 + 5 * math.sqrt(2))) <= GATE_MM


def test_track_crossing_an_arc_joins_at_the_exact_crossing():
    """Arc r 5 about the origin from 0 to 90 degrees, crossed by the straight x = 3: the true
    crossing is (3, 4), not where the arc's polyline is hit."""
    b = _board()
    q = 5.0 / math.sqrt(2.0)
    b.square_pad("A1", "1", "N", 5.0, 0.0, 0.6)
    b.square_pad("A2", "1", "N", 0.0, 5.0, 0.6)
    b.arc("N", F, 0.2, (5.0, 0.0), (q, q), (0.0, 5.0))
    b.square_pad("T1", "1", "N", 3.0, 2.0, 0.6)
    b.square_pad("T2", "1", "N", 3.0, 7.0, 0.6)
    b.track("N", F, 0.2, (3, 2), (3, 7))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    cross = g.issues[0]
    assert abs(cross.x_mm - 3.0) <= GATE_MM and abs(cross.y_mm - 4.0) <= GATE_MM
    theta = math.atan2(4.0, 3.0)
    arcs = sorted(e.length_mm for e in g.edges if e.kind == "arc")
    want = sorted((5.0 * theta, 5.0 * (math.pi / 2 - theta)))
    assert len(arcs) == 2 and all(abs(x - y) <= GATE_MM for x, y in zip(arcs, want))
    assert abs(g.path(pad(g, "A1"), pad(g, "T1")).track_length_mm - (5.0 * theta + 2.0)) <= GATE_MM
    assert abs(g.path(pad(g, "A2"), pad(g, "T2")).track_length_mm
               - (5.0 * (math.pi / 2 - theta) + 3.0)) <= GATE_MM


def test_two_arcs_crossing_join_at_the_exact_crossing():
    """Circles r 5 about (0, 0) and (6, 0) meet at (3, 4) and (3, -4); the two arcs pass only
    (3, 4)."""
    b = _board()
    q = 5.0 / math.sqrt(2.0)
    b.square_pad("A1", "1", "N", 5.0, 0.0, 0.6)
    b.square_pad("A2", "1", "N", 0.0, 5.0, 0.6)
    b.arc("N", F, 0.2, (5.0, 0.0), (q, q), (0.0, 5.0))                 # 0 to 90 degrees
    b.square_pad("B1", "1", "N", 6.0, 5.0, 0.6)
    b.square_pad("B2", "1", "N", 1.0, 0.0, 0.6)
    b.arc("N", F, 0.2, (6.0, 5.0), (6.0 - q, q), (1.0, 0.0))           # 90 to 180 about (6, 0)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    cross = g.issues[0]
    assert abs(cross.x_mm - 3.0) <= GATE_MM and abs(cross.y_mm - 4.0) <= GATE_MM
    ta = math.atan2(4.0, 3.0)
    tb = math.atan2(4.0, -3.0) - math.pi / 2
    want = sorted((5.0 * ta, 5.0 * (math.pi / 2 - ta), 5.0 * tb, 5.0 * (math.pi / 2 - tb)))
    got = sorted(e.length_mm for e in g.edges)
    assert len(got) == 4 and all(abs(x - y) <= GATE_MM for x, y in zip(got, want))
    assert abs(g.path(pad(g, "A1"), pad(g, "B1")).track_length_mm - 5.0 * (ta + tb)) <= GATE_MM


def test_a_track_crossing_an_arc_twice_is_joined_at_both_crossings():
    """A semicircle r 5 about the origin crossed by y = 3 at (-4, 3) and (4, 3)."""
    b = _board()
    b.square_pad("A1", "1", "N", 5.0, 0.0, 0.6)
    b.square_pad("A2", "1", "N", -5.0, 0.0, 0.6)
    b.arc("N", F, 0.2, (5.0, 0.0), (0.0, 5.0), (-5.0, 0.0))
    b.square_pad("T1", "1", "N", -7.0, 3.0, 0.6)
    b.square_pad("T2", "1", "N", 7.0, 3.0, 0.6)
    b.track("N", F, 0.2, (-7, 3), (7, 3))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([OVERLAP, OVERLAP, LOOP])
    at = sorted((i.x_mm, i.y_mm) for i in g.issues if i.kind == OVERLAP)
    assert all(abs(u - v) <= GATE_MM for p, q in zip(at, ((-4.0, 3.0), (4.0, 3.0))) for u, v in zip(p, q))
    theta = math.atan2(3.0, 4.0)
    arcs = sorted(e.length_mm for e in g.edges if e.kind == "arc")
    want = sorted((5.0 * theta, 5.0 * theta, 5.0 * (math.pi - 2.0 * theta)))
    assert len(arcs) == 3 and all(abs(x - y) <= GATE_MM for x, y in zip(arcs, want))
    lines = sorted(e.length_mm for e in g.edges if e.kind == "track")
    assert len(lines) == 3 and all(abs(x - y) <= GATE_MM for x, y in zip(lines, (3.0, 3.0, 8.0)))


def test_end_inside_an_arcs_copper_joins_at_its_radial_projection():
    """An end 0.1 mm outside an r 5 arc (0.35 mm wide) at 30 degrees: the arc is split at 30
    degrees, by angle, so its pieces keep exact lengths."""
    b = _board()
    q = 5.0 / math.sqrt(2.0)
    c, s_ = math.cos(math.pi / 6), math.sin(math.pi / 6)
    b.square_pad("A1", "1", "N", 5.0, 0.0, 0.6)
    b.square_pad("A2", "1", "N", 0.0, 5.0, 0.6)
    b.arc("N", F, 0.35, (5.0, 0.0), (q, q), (0.0, 5.0))
    b.track("N", F, 0.2, (5.1 * c, 5.1 * s_), (8.0 * c, 8.0 * s_))
    b.square_pad("U3", "1", "N", 8.0 * c, 8.0 * s_, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert g.issues == ()
    assert any("distance_mm = 0.1:" in a for a in g.assumptions)
    arcs = sorted(e.length_mm for e in g.edges if e.kind == "arc")
    assert len(arcs) == 2
    assert abs(arcs[0] - 5.0 * math.pi / 6) <= GATE_MM and abs(arcs[1] - 5.0 * math.pi / 3) <= GATE_MM
    assert abs(g.path(pad(g, "A1"), pad(g, "U3")).track_length_mm - (5.0 * math.pi / 6 + 2.9)) <= GATE_MM


def test_every_end_inside_the_other_tracks_copper_is_joined():
    """A and B overlap end to end along 1 mm, 0.1 mm apart: A's end lies in B's copper and B's
    start in A's. Both are joined (ruling (a) is per end), so neither is left dangling; the two
    joins make the shared stretch a loop."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.35, (0, 0), (10, 0))
    b.track("N", F, 0.35, (9, 0.1), (20, 0.1))
    b.square_pad("U2", "1", "N", 20.0, 0.1, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [LOOP]
    assert sum("distance_mm = 0.1:" in a for a in g.assumptions) == 2
    assert (len(g.nodes), len(g.edges)) == (4, 4)
    assert abs(g.path(pad(g, "U1"), pad(g, "U2")).track_length_mm - 20.0) <= GATE_MM


def test_end_inside_the_copper_of_a_track_it_shares_a_node_with_is_joined():
    """Review R-A: B leaves U1 with A and ends 5 mm out, 0.05 mm off A's centre-line, inside A's
    copper. Ruling (a) is per end: that end is joined, not left "touching nothing"."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.square_pad("U2", "1", "N", 10.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (10, 0))
    b.track("N", F, 0.2, (0, 0), (5, 0.05))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [LOOP]
    assert any("distance_mm = 0.05:" in a for a in g.assumptions)
    assert (len(g.nodes), len(g.edges)) == (3, 3)
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert abs(p.track_length_mm - 10.0) <= GATE_MM and not p.unique


def test_arc_and_straight_from_one_pad_crossing_again_are_joined_there():
    """Review R-B: a semicircle from U1 to U2 about (5, 0) and a straight from U1 to U3 cross
    again at x = 10/1.01, y = -x/10. Joined there: an overlap and the loop it closes."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.square_pad("U2", "1", "N", 10.0, 0.0, 0.6)
    b.arc("N", F, 0.2, (0.0, 0.0), (5.0, -5.0), (10.0, 0.0))
    b.square_pad("U3", "1", "N", 12.0, -1.2, 0.6)
    b.track("N", F, 0.2, (0, 0), (12, -1.2))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([OVERLAP, LOOP])
    x = 10.0 / 1.01
    y = -x / 10.0
    over = next(i for i in g.issues if i.kind == OVERLAP)
    assert abs(over.x_mm - x) <= GATE_MM and abs(over.y_mm - y) <= GATE_MM
    to_u2 = 5.0 * math.atan2(-y, x - 5.0)
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert abs(p.track_length_mm - (math.hypot(x, y) + to_u2)) <= GATE_MM and not p.unique
    p = g.path(pad(g, "U3"), pad(g, "U2"))
    assert abs(p.track_length_mm - (math.hypot(12.0, 1.2) - math.hypot(x, y) + to_u2)) <= GATE_MM
    assert p.unique


def test_narrow_track_grazing_its_pad_crosses_a_wide_one_and_is_joined():
    """Re-review S3: a 6 x 1 mm pad; A (0.9 mm) leaves it at right angles, B (0.1 mm) leaves it at
    5 degrees along its long edge and crosses A's centre-line 0.24 mm beyond the edge, after
    1.7 mm of copper free of both. Measured along B from where its copper leaves the pad, the
    loop is far longer than the reach (0.5 mm): joined."""
    b = _board()
    k = math.tan(math.radians(5.0))
    b.pad("U1", "1", "N", box(-3.0, -0.5, 3.0, 0.5))
    b.track("N", F, 0.9, (0, 0), (0, 10))
    b.square_pad("U2", "1", "N", 0.0, 10.0, 0.6)
    b.track("N", F, 0.1, (-2.9, 0.74 - 2.9 * k), (5.0, 0.74 + 5.0 * k))
    b.square_pad("U3", "1", "N", 5.0, 0.74 + 5.0 * k, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([LOOP, OVERLAP])
    over = next(i for i in g.issues if i.kind == OVERLAP)
    assert abs(over.x_mm) <= GATE_MM and abs(over.y_mm - 0.74) <= GATE_MM
    p = g.path(pad(g, "U3"), pad(g, "U2"))
    assert abs(p.track_length_mm - (5.0 / math.cos(math.radians(5.0)) + 9.26)) <= GATE_MM


def test_arc_coming_back_to_its_own_pad_is_joined_to_it():
    """Re-review S4: a 340 degree arc (r 1, w 0.2) about (0, 1) leaves a 0.6 mm pad at the origin
    and ends 0.042 mm from that pad's copper; a 0.06 mm track goes on to U2. The arc's end
    copper touches the pad: the arc is a loop on the pad, and U1-U2 is the track alone."""
    b = _board()
    end = math.radians(250.0)
    e = (math.cos(end), 1.0 + math.sin(end))
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.arc("N", F, 0.2, (0.0, 0.0), (math.cos(math.radians(80.0)), 1.0 + math.sin(math.radians(80.0))), e)
    b.track("N", F, 0.06, e, (-10.0, e[1]))
    b.square_pad("U2", "1", "N", -10.0, e[1], 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([LOOP, OVERLAP])
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert [s.edge.kind for s in p.steps] == ["track"]
    assert abs(p.track_length_mm - (10.0 + math.cos(end))) <= GATE_MM
    arc = next(e for e in g.edges if e.kind == "arc")
    assert arc.a == arc.b == pad(g, "U1")                         # a loop on the pad
    assert abs(arc.length_mm - math.radians(340.0)) <= GATE_MM


def test_arc_passing_back_over_its_own_long_pad_is_split_there():
    """An r 3 arc about the origin leaves a 1 x 8 mm pad (centre (0, 0.5)) at (0, -3), sweeps 270
    degrees and passes over that pad again at (0, 3), the point nearest its centre. The piece
    between is a loop on the pad (a second cut at the same pad is kept), and U1-U2 runs from
    (0, 3) only."""
    b = _board()
    b.pad("U1", "1", "N", box(-0.5, -3.5, 0.5, 4.5))
    q = 3.0 / math.sqrt(2.0)
    b.arc("N", F, 0.2, (0.0, -3.0), (q, q), (-3.0, 0.0))
    b.track("N", F, 0.2, (-3, 0), (-10, 0))
    b.square_pad("U2", "1", "N", -10.0, 0.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([LOOP, OVERLAP])
    over = next(i for i in g.issues if i.kind == OVERLAP)
    assert abs(over.x_mm) <= GATE_MM and abs(over.y_mm - 3.0) <= GATE_MM
    arcs = sorted((e.length_mm, e.a == e.b) for e in g.edges if e.kind == "arc")
    assert len(arcs) == 2
    assert abs(arcs[0][0] - 1.5 * math.pi) <= GATE_MM and not arcs[0][1]     # (0, 3) to (-3, 0)
    assert abs(arcs[1][0] - 3.0 * math.pi) <= GATE_MM and arcs[1][1]         # the loop on the pad
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert abs(p.track_length_mm - (1.5 * math.pi + 7.0)) <= GATE_MM


def test_a_big_pad_does_not_widen_the_reach():
    """A track leaves a 1 x 8 mm pad and comes back over it after 2.8 mm of copper off it (3.4 mm
    of loop walked from its last cut): a real loop. The pad's size must not count in the reach
    (its copper is its node), or a pad that long would hide loops of up to 4 mm."""
    b = _board()
    b.pad("U1", "1", "N", box(-0.5, -4.0, 0.5, 4.0))
    b.track("N", F, 0.2, (0, 3), (1.5, 3))
    b.track("N", F, 0.2, (1.5, 3), (1.5, 2))
    b.track("N", F, 0.2, (1.5, 2), (-3, 2))
    b.square_pad("U2", "1", "N", -3.0, 2.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([LOOP, OVERLAP])
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert abs(p.track_length_mm - 3.0) <= GATE_MM                # from (0, 2) over the pad


# Re-review 2 probes. Expected values are fc91a3a's outputs (N1, N2) and closed forms (N3).

def _long_pad_with_m(b, mw=0.3):
    b.pad("U1", "1", "N", box(-0.5, -4.0, 0.5, 4.0))
    b.track("N", F, mw, (0.55, -10.0), (0.55, 10.0))
    b.square_pad("U2", "1", "N", 0.55, -10.0, 0.6)
    b.square_pad("U3", "1", "N", 0.55, 10.0, 0.6)


@pytest.mark.parametrize("stubs", [((0.45, 3.0),), ((0.45, 3.0), (0.45, -3.0))])
def test_joins_in_one_contact_stretch_of_a_track_over_a_pad_are_one_cut(stubs):
    """P1a/P1b: M runs lengthwise over a 1 x 8 pad; stubs end in the pad and in M's copper. All
    of M's joins to the pad lie in one stretch of its contact with the pad: one cut, no loop,
    and M's own path stays its full 20 mm."""
    b = _board()
    _long_pad_with_m(b)
    for n, (x, y) in enumerate(stubs):
        b.track("N", F, 0.1, (x, y), (6.0, y))
        b.square_pad(f"S{n}", "1", "N", 6.0, y, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    assert not any(e.a == e.b for e in g.edges)
    assert abs(g.path(pad(g, "U2"), pad(g, "U3")).track_length_mm - 20.0) <= GATE_MM


def test_a_stub_from_the_pad_centre_crossing_a_track_over_the_pad_is_no_loop():
    """P1c: the stub's cuts at the pad (its start and the crossing with M) lie in one stretch of
    its contact with the pad: one cut."""
    b = _board()
    _long_pad_with_m(b)
    b.track("N", F, 0.1, (0.0, 0.0), (6.0, 0.0))
    b.square_pad("S0", "1", "N", 6.0, 0.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP, OVERLAP]
    assert abs(g.path(pad(g, "U2"), pad(g, "U3")).track_length_mm - 20.0) <= GATE_MM


def test_a_track_across_a_pad_with_a_stub_ending_in_both_is_one_cut():
    """P1d: M crosses the 1 x 8 pad's width at y = 2; a stub ends at (0.3, 2.05), in the pad and in
    M's copper."""
    b = _board()
    b.pad("U1", "1", "N", box(-0.5, -4.0, 0.5, 4.0))
    b.track("N", F, 0.2, (-5.0, 2.0), (5.0, 2.0))
    b.square_pad("U2", "1", "N", -5.0, 2.0, 0.6)
    b.square_pad("U3", "1", "N", 5.0, 2.0, 0.6)
    b.track("N", F, 0.1, (0.3, 2.05), (3.0, 6.0))
    b.square_pad("S0", "1", "N", 3.0, 6.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    assert abs(g.path(pad(g, "U2"), pad(g, "U3")).track_length_mm - 10.0) <= GATE_MM


@pytest.mark.parametrize("second, length", [((5.0, 5.55), 0.55 + 5.0 * math.sqrt(2.0)), ((0.0, 10.0), 10.0)])
def test_a_bend_within_half_a_width_of_its_pad_is_not_a_loop(second, length):
    """P4a/P4b: a track leaves a 1 mm pad and bends 0.05 mm outside its edge (inside w/2): the
    walk back to the pad runs from where the first segment's copper leaves it, i.e. 0 mm."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 1.0)
    b.track("N", F, 0.2, (0.0, 0.0), (0.0, 0.55))
    b.track("N", F, 0.2, (0.0, 0.55), second)
    b.square_pad("U2", "1", "N", *second, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert g.issues == ()
    assert abs(g.path(pad(g, "U1"), pad(g, "U2")).track_length_mm - length) <= GATE_MM


def test_a_bend_within_half_a_width_of_a_via_ring_is_not_a_loop():
    """P4v: the same bend 0.05 mm outside a 0.6 mm via's ring."""
    b = _board()
    b.via("N", 0.0, 0.0)
    b.track("N", B, 0.2, (0.0, 0.0), (0.0, -5.0))
    b.square_pad("U1", "1", "N", 0.0, -5.0, 0.6, layers=(B,))
    b.track("N", F, 0.2, (0.0, 0.0), (0.0, 0.35))
    b.track("N", F, 0.2, (0.0, 0.35), (5.0, 5.35))
    b.square_pad("U2", "1", "N", 5.0, 5.35, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert g.issues == ()
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert abs(p.track_length_mm - (5.0 + 0.35 + 5.0 * math.sqrt(2.0))) <= GATE_MM


def test_a_via_ring_touching_its_pad_with_a_track_between_is_not_a_loop():
    """P5: a via's ring overlaps a 1 mm pad; a 0.7 mm track joins their centres. The walk between
    them runs from copper edge to copper edge: 0 mm, so no contact is added."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 1.0)
    b.via("N", 0.7, 0.0)
    b.track("N", F, 0.2, (0.0, 0.0), (0.7, 0.0))
    b.track("N", B, 0.2, (0.7, 0.0), (10.0, 0.0))
    b.square_pad("U2", "1", "N", 10.0, 0.0, 0.6, layers=(B,))
    g = net_graph(b.snapshot(), "N")
    assert g.issues == ()
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert abs(p.track_length_mm - 10.0) <= GATE_MM and p.unique


def test_a_junction_at_a_contact_stretch_end_is_exact():
    """J2 (N3): a track grazes the corner (0.5, 4) of a 1 x 8 pad, 0.12/sqrt2 mm from it; the
    junction is the contact stretch's end nearer the pad centre, h = sqrt(0.1^2 - 2 * 0.06^2)
    past the corner's foot."""
    b = _board()
    b.pad("U1", "1", "N", box(-0.5, -4.0, 0.5, 4.0))
    b.track("N", F, 0.2, (0.0, 4.62), (5.0, -0.38))
    b.square_pad("U2", "1", "N", 0.0, 4.62, 0.6)
    b.square_pad("U3", "1", "N", 5.0, -0.38, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    h = math.sqrt(0.1 ** 2 - 2 * 0.06 ** 2)
    r2 = math.sqrt(2.0)
    assert abs(g.path(pad(g, "U1"), pad(g, "U3")).track_length_mm - (4.44 * r2 - h)) <= GATE_MM
    assert abs(g.path(pad(g, "U1"), pad(g, "U2")).track_length_mm - (0.56 * r2 + h)) <= GATE_MM


def test_an_arc_junction_at_a_contact_stretch_end_is_exact():
    """J3 (N3): the long-pad arc test with the pad shifted to centre (0.2, 0.5): its projection
    on the arc lies outside the contact stretch, so the junction is the stretch end at
    acos(0.8/3)."""
    b = _board()
    b.pad("U1", "1", "N", box(-0.3, -3.5, 0.7, 4.5))
    q = 3.0 / math.sqrt(2.0)
    b.arc("N", F, 0.2, (0.0, -3.0), (q, q), (-3.0, 0.0))
    b.track("N", F, 0.2, (-3, 0), (-10, 0))
    b.square_pad("U2", "1", "N", -10.0, 0.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([LOOP, OVERLAP])
    th = math.acos(0.8 / 3.0)
    assert abs(g.path(pad(g, "U1"), pad(g, "U2")).track_length_mm - (3.0 * (math.pi - th) + 7.0)) <= GATE_MM
    loop = next(e for e in g.edges if e.a == e.b)
    assert abs(loop.length_mm - 3.0 * (th + math.pi / 2.0)) <= GATE_MM


# Re-review 3 probes. Expected values are fc91a3a's outputs (Q1, Q3b) and closed forms.

def _corner_graze(b, c=4.62):
    """J2's board: a 0.2 mm track at 45 deg past the corner (0.5, 4) of a 1 x 8 pad."""
    b.pad("U1", "1", "N", box(-0.5, -4.0, 0.5, 4.0))
    b.track("N", F, 0.2, (0.0, c), (5.0, c - 5.0))
    b.square_pad("U2", "1", "N", 0.0, c, 0.6)
    b.square_pad("U3", "1", "N", 5.0, c - 5.0, 0.6)


@pytest.mark.parametrize("stub_end", [(0.49, 3.99), (0.5, 3.98)])
def test_a_join_beside_a_stretch_end_junction_at_a_pad_corner_is_the_same_cut(stub_end):
    """Q1a/Q1b: J2 plus a stub ending in the pad and in the track's copper, mid-way along the
    track's contact stretch at the pad corner. The junction is that stretch's end: both joins are
    one cut (the junction, nearest the pad centre), no loop, the track keeps its 5 sqrt2 mm."""
    b = _board()
    _corner_graze(b)
    b.track("N", F, 0.1, stub_end, (-3.0, stub_end[1]))
    b.square_pad("S0", "1", "N", -3.0, stub_end[1], 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    assert not any(e.a == e.b for e in g.edges)
    r2, h = math.sqrt(2.0), math.sqrt(0.1 ** 2 - 2 * 0.06 ** 2)
    assert abs(g.path(pad(g, "U2"), pad(g, "U3")).track_length_mm - 5.0 * r2) <= GATE_MM
    assert abs(g.path(pad(g, "U1"), pad(g, "U3")).track_length_mm - (4.44 * r2 - h)) <= GATE_MM
    assert abs(g.path(pad(g, "U2"), pad(g, "U1")).track_length_mm - (0.56 * r2 + h)) <= GATE_MM


def _arc_under_a_long_pad(b):
    """A 120 deg arc (r 3, w 0.2) whose apex runs under a long pad (bottom edge y = 2.95, on the
    arc's convex side); the pad centre (2.75, 3.225) projects outside the contact stretch, whose
    end nearer it is at asin(0.95)."""
    def pt(deg):
        return (3.0 * math.cos(math.radians(deg)), 3.0 * math.sin(math.radians(deg)))

    b.pad("U1", "1", "N", box(-0.5, 2.95, 6.0, 3.5))
    b.arc("N", F, 0.2, pt(30), pt(90), pt(150))
    b.square_pad("U2", "1", "N", *pt(30), 0.6)
    b.square_pad("U3", "1", "N", *pt(150), 0.6)
    return pt


def test_a_join_beside_a_stretch_end_junction_on_an_arc_is_the_same_cut():
    """Q3b: a stub leaves the arc at 95 deg, ending in the pad and in the arc's copper, in the
    stretch whose end at asin(0.95) is the junction: one cut, no loop, the arc keeps its 2 pi mm."""
    b = _board()
    pt = _arc_under_a_long_pad(b)
    e = pt(95)
    b.track("N", F, 0.1, e, (e[0], 6.0))
    b.square_pad("S0", "1", "N", e[0], 6.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    assert not any(e.a == e.b for e in g.edges)
    assert abs(g.path(pad(g, "U2"), pad(g, "U3")).track_length_mm - 2.0 * math.pi) <= GATE_MM
    u2_u1 = 3.0 * (math.asin(0.95) - math.pi / 6.0)
    assert abs(g.path(pad(g, "U2"), pad(g, "U1")).track_length_mm - u2_u1) <= GATE_MM


@pytest.mark.parametrize("y_stub", [-3.0, 3.0, -0.0005, 5e-7])
@pytest.mark.parametrize("reverse", [False, True])
def test_the_cut_kept_in_a_contact_stretch_does_not_depend_on_the_drawing_direction(y_stub, reverse):
    """Q4 (M1): P1a with its stub at y = -3 or 3 and M drawn either way. The cut kept is M's
    junction with the pad, (0.55, 0): the same paths whichever way M is drawn, and the overlap
    issue names the point the edges are cut at. A stub 0.0005 mm from the junction is as near the
    pad centre to 2e-7 mm and still does not take its place; one 5e-7 mm from it (inside the
    tolerance) is the same cut, and the issue names whichever of the two points the edges keep."""
    b = _board()
    b.pad("U1", "1", "N", box(-0.5, -4.0, 0.5, 4.0))
    ends = ((0.55, -10.0), (0.55, 10.0))
    b.track("N", F, 0.3, *(ends[::-1] if reverse else ends))
    b.square_pad("U2", "1", "N", 0.55, -10.0, 0.6)
    b.square_pad("U3", "1", "N", 0.55, 10.0, 0.6)
    b.track("N", F, 0.1, (0.45, y_stub), (6.0, y_stub))
    b.square_pad("S0", "1", "N", 6.0, y_stub, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    assert not any(e.a == e.b for e in g.edges)
    gate = 1e-6 if abs(y_stub) <= 1e-6 else GATE_MM
    for a, z, length in (("U2", "U1", 10.0), ("U1", "U3", 10.0), ("U2", "U3", 20.0)):
        tolerance = GATE_MM if (a, z) == ("U2", "U3") else gate
        assert abs(g.path(pad(g, a), pad(g, z)).track_length_mm - length) <= tolerance
    (issue,) = g.issues
    merged = abs(y_stub) <= 1e-6                # the stub's cut and the junction: one cut
    assert math.hypot(issue.x_mm - 0.55, issue.y_mm) <= (1e-6 if merged else 1e-12)
    assert abs(issue.distance_mm - 0.55) <= GATE_MM
    cut_points = [p for e in g.edges if e.width_mm == 0.3 for p in (e.start_mm, e.end_mm)]
    assert any(math.dist(p, (issue.x_mm, issue.y_mm)) <= 1e-12 for p in cut_points)


@pytest.mark.parametrize("reverse", [False, True])
def test_a_junction_with_both_stretch_ends_as_near_the_centre_is_the_same_either_way(reverse):
    """H3 (M1): a 300 deg arc (r 3 about (0, 0.5)) passes over a 1 x 8 pad twice. Its first
    contact stretch ends at x = 0.6 and x = -0.6, as near the pad centre as each other: the
    junction is the one with the smaller (x, y), whichever way the arc is drawn. The second is
    the centre's projection, (0, -2.5)."""
    def pt(deg):
        return (3.0 * math.cos(math.radians(deg)), 0.5 + 3.0 * math.sin(math.radians(deg)))

    b = _board()
    b.pad("U1", "1", "N", box(-0.5, -4.0, 0.5, 4.0))
    b.arc("N", F, 0.2, *((pt(300), pt(150), pt(0)) if reverse else (pt(0), pt(150), pt(300))))
    b.square_pad("U2", "1", "N", *pt(0), 0.6)
    b.square_pad("U3", "1", "N", *pt(300), 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([LOOP, OVERLAP, OVERLAP])
    first = math.pi - math.acos(0.2)                     # the stretch end at x = -0.6
    assert abs(g.path(pad(g, "U2"), pad(g, "U1")).track_length_mm - 3.0 * first) <= GATE_MM
    assert abs(g.path(pad(g, "U2"), pad(g, "U3")).track_length_mm - 3.0 * (first + math.pi / 6.0)) <= GATE_MM
    loop = next(e for e in g.edges if e.a == e.b)
    assert abs(loop.length_mm - 3.0 * (1.5 * math.pi - first)) <= GATE_MM


@pytest.mark.parametrize("graze", [1e-3, 1e-5])
def test_a_junction_at_the_end_of_a_very_short_contact_stretch_is_exact(graze):
    """M2: J2's track moved so that it reaches only ``graze`` mm into the band half its width from
    the pad corner: the contact stretch is 2 h long, h = sqrt(0.1^2 - (0.1 - graze)^2) (2.8e-3 mm
    at 1e-5), and the junction is still its end nearer the pad centre, to 1e-9 mm."""
    c = 4.5 + (0.1 - graze) * math.sqrt(2.0)
    b = _board()
    _corner_graze(b, c)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    foot = (0.5 + (c - 4.5) / 2.0) * math.sqrt(2.0)
    h = math.sqrt(0.1 ** 2 - (0.1 - graze) ** 2)
    assert abs(g.path(pad(g, "U2"), pad(g, "U1")).track_length_mm - (foot + h)) <= GATE_MM


def test_contact_stretch_ends_are_exact_and_hold_every_cut_made_on_them():
    """One geometry for junctions and for merging: the ends of a track's contact stretches lie
    half its width from the pad's or via's copper (the distance the junction is placed by), and
    on these three boards every cut at a pad or via lies in one of those stretches, with no
    slack. (Not so in general: a cut made by another track whose copper touches the pad may lie
    outside them, see the same-contact tests below.)"""
    def via_graze(b):
        b.via("N", 0.0, 0.0)
        b.track("N", F, 0.2, (-5.0, 0.37), (5.0, 0.39))
        b.square_pad("U2", "1", "N", -5.0, 0.37, 0.6)
        b.arc("N", F, 0.2, (-0.38, -2.0), (0.38, 0.0), (-0.38, 2.0))

    def arc_and_stub(b):
        pt = _arc_under_a_long_pad(b)
        b.track("N", F, 0.1, pt(95), (pt(95)[0], 6.0))

    checked = 0
    for build in (_corner_graze, arc_and_stub, via_graze):
        b = _board()
        build(b)
        builder = topology._Builder(b.snapshot(), "N")
        builder.build()
        for i, cuts in builder.track_cuts.items():
            geom, width = builder.track_geom[i]
            for t, n in cuts:
                if builder.nodes[n].kind == topology.POINT:
                    continue
                stretches = builder._stretches(i, n)
                assert any(s0 <= t <= s1 for s0, s1 in stretches), (build.__name__, i, t, stretches)
                for s in (v for st in stretches for v in st if 0.0 < v < 1.0):
                    assert abs(builder._copper_distance(n, geom.at(s)) - width / 2.0) <= 1e-12
                    checked += 1
    assert checked >= 6


def _track_past_a_long_pad(b, width, angle_deg, offset, s_ends, reverse=False):
    """M: a track of ``width`` at ``angle_deg`` from the long right edge (x = 0.5) of a 1 x 8 pad,
    its centre-line ``offset`` mm off that edge at y = -3 (s = 0), drawn from s_ends[0] to
    s_ends[1] mm along it (up and to the left), pads U2 and U3 at its ends. Returns at(s)."""
    a = math.radians(angle_deg)

    def at(s):
        return (0.5 + offset - s * math.sin(a), -3.0 + s * math.cos(a))

    b.pad("U1", "1", "N", box(-0.5, -4.0, 0.5, 4.0))
    ends = (at(s_ends[0]), at(s_ends[1]))
    b.track("N", F, width, *(ends[::-1] if reverse else ends))
    b.square_pad("U2", "1", "N", *ends[0], 0.6)
    b.square_pad("U3", "1", "N", *ends[1], 0.6)
    return at


def _stub(b, width, end):
    b.track("N", F, width, end, (6.0, end[1]))
    b.square_pad("S0", "1", "N", 6.0, end[1], 0.6)


@pytest.mark.parametrize("reverse", [False, True])
def test_a_wide_stub_meeting_a_track_just_before_its_pad_is_the_same_contact(reverse):
    """O1 (re-review 4, cap2): M (w 0.15, 30 deg to the pad's edge) runs over the pad from s = 0
    (its centre-line half its width off the edge) to s = 2.3; a 0.3 mm stub ends on M's
    centre-line at s = -0.05, 0.1 mm off the pad: its round end touches the pad, M's copper there
    does not yet. The stub's cut on M is 0.05 mm of walk from M's contact stretch, within the
    reach (0.225 mm): one contact, one cut (M's junction, the stretch end at s = 2.3, nearest the
    pad centre), no loop, and M keeps its 7 mm whichever way it is drawn."""
    b = _board()
    at = _track_past_a_long_pad(b, 0.15, 30.0, 0.075, (-3.0, 4.0), reverse)
    _stub(b, 0.3, at(-0.05))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP, OVERLAP]
    assert not any(e.a == e.b for e in g.edges)
    for a, z, length in (("U2", "U3", 7.0), ("U2", "U1", 5.3), ("U1", "U3", 1.7),
                         ("S0", "U1", 6.0 - at(-0.05)[0])):
        p = g.path(pad(g, a), pad(g, z))
        assert p.unique
        assert abs(p.track_length_mm - length) <= GATE_MM


@pytest.mark.parametrize("s_foot", [-0.06, -0.02, 0.02])
@pytest.mark.parametrize("reverse", [False, True])
def test_a_stub_ending_in_a_track_s_copper_beside_its_pad_is_the_same_contact(s_foot, reverse):
    """O1 (cap): M (w 0.2, 30 deg, its stretch over the pad from s = 0 to 2.4) and a 0.15 mm stub
    ending 0.08 mm off M's centre-line, towards the pad: its round end touches the pad and its foot
    on M is at ``s_foot``, before or in M's contact stretch. One contact either way: no loop, M
    keeps its 7 mm, and its junction (the stretch end at s = 2.4) is the cut."""
    b = _board()
    at = _track_past_a_long_pad(b, 0.2, 30.0, 0.1, (-3.0, 4.0), reverse)
    a = math.radians(30.0)
    q = at(s_foot)
    _stub(b, 0.15, (q[0] - 0.08 * math.cos(a), q[1] - 0.08 * math.sin(a)))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP, OVERLAP]
    assert not any(e.a == e.b for e in g.edges)
    for a, z, length in (("U2", "U3", 7.0), ("U2", "U1", 5.4), ("U1", "U3", 1.6)):
        assert abs(g.path(pad(g, a), pad(g, z)).track_length_mm - length) <= GATE_MM


@pytest.mark.parametrize("reverse", [False, True])
def test_a_stub_end_touching_pad_and_track_only_within_the_tolerance_is_the_same_contact(reverse):
    """O1 (tol): M (w 0.2) at 1e-3 rad to the pad's edge; a stub end 6.5e-7 mm off the pad and
    0.1 + 0.9e-6 mm off M's centre-line, in both only by the 1e-6 mm tolerance, its foot on M
    1.5e-3 mm before M's exact contact stretch. Still one contact: no loop, M keeps its length."""
    alpha, delta = 1e-3, 1.5e-3
    norm = math.hypot(alpha, 1.0)

    def x(y):
        return 0.6 - (y + 3.0) * alpha

    q = (x(-3.0 - delta), -3.0 - delta)
    e = (q[0] - (0.1 + 0.9e-6) / norm, q[1] - (0.1 + 0.9e-6) * alpha / norm)
    b = _board()
    b.pad("U1", "1", "N", box(-0.5, -4.0, 0.5, 4.0))
    ends = ((x(-10.0), -10.0), (x(10.0), 10.0))
    b.track("N", F, 0.2, *(ends[::-1] if reverse else ends))
    b.square_pad("U2", "1", "N", *ends[0], 0.6)
    b.square_pad("U3", "1", "N", *ends[1], 0.6)
    _stub(b, 0.1, e)
    g = net_graph(b.snapshot(), "N")
    assert not any(e.a == e.b for e in g.edges)
    assert LOOP not in kinds(g)
    assert abs(g.path(pad(g, "U2"), pad(g, "U3")).track_length_mm - 20.0 * norm) <= GATE_MM


@pytest.mark.parametrize("reverse", [False, True])
def test_a_corner_of_two_tracks_just_before_the_pad_is_the_same_contact(reverse):
    """O1, the cut being M's own end: cap2 with M starting where the stub ends, at s = -0.05 (a
    corner 0.1 mm off the pad). The wide stub's round end touches the pad there, so the corner is
    the pad's node; M's contact stretch starts 0.05 mm on: the same contact, M's own end its one
    cut there, no loop."""
    b = _board()
    at = _track_past_a_long_pad(b, 0.15, 30.0, 0.075, (-0.05, 4.0), reverse)
    b.track("N", F, 0.3, at(-0.05), (6.0, at(-0.05)[1]))
    b.square_pad("S0", "1", "N", 6.0, at(-0.05)[1], 0.6)
    g = net_graph(b.snapshot(), "N")
    assert LOOP not in kinds(g)
    assert not any(e.a == e.b for e in g.edges)
    assert abs(g.path(pad(g, "U1"), pad(g, "U3")).track_length_mm - 4.05) <= GATE_MM


@pytest.mark.parametrize("x_stub", [0.0, 0.05])
@pytest.mark.parametrize("reverse", [False, True])
def test_a_stub_between_two_contact_stretches_makes_them_one_contact(x_stub, reverse):
    """O1, two stretches: M (w 0.1) runs 0.04 mm off the edge of a pad with a 0.3 mm notch in
    that edge, so its contact has two stretches 0.24 mm apart; a 0.6 mm stub ends on M over the
    notch, its round end touching the pad on both sides: its cut is within the reach (0.35 mm) of
    both stretches, all one contact. One cut, the junction nearest the pad centre (its
    projection, in the second stretch), no loops, whichever way M is drawn; both overlap issues
    of M name that cut."""
    notched = Polygon([(-2, 0), (-0.15, 0), (-0.15, -0.5), (0.15, -0.5), (0.15, 0), (3, 0), (3, -1),
                       (-2, -1)])
    b = _board()
    b.pad("U1", "1", "N", notched)
    ends = ((-5.0, 0.04), (5.0, 0.04))
    b.track("N", F, 0.1, *(ends[::-1] if reverse else ends))
    b.square_pad("U2", "1", "N", -5.0, 0.04, 0.6)
    b.square_pad("U3", "1", "N", 5.0, 0.04, 0.6)
    b.track("N", F, 0.6, (x_stub, 0.04), (x_stub, 6.0))
    b.square_pad("S0", "1", "N", x_stub, 6.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP, OVERLAP, OVERLAP]
    assert not any(e.a == e.b for e in g.edges)
    cx = notched.centroid.x
    for a, z, length in (("U2", "U3", 10.0), ("U2", "U1", 5.0 + cx), ("S0", "U1", 5.96)):
        p = g.path(pad(g, a), pad(g, z))
        assert p.unique
        assert abs(p.track_length_mm - length) <= GATE_MM
    over_m = [i for i in g.issues if abs(i.y_mm - 0.04) <= 1e-12 and abs(i.x_mm - cx) <= GATE_MM]
    assert len(over_m) == 2


@pytest.mark.parametrize("reverse", [False, True])
def test_a_stub_meeting_a_track_further_than_the_reach_before_its_pad_keeps_the_loop(reverse):
    """O1's control: M (w 0.15) at asin(0.1) to the pad's edge, the 0.3 mm stub ending on its
    centre-line 0.14 mm off the pad (its round end still touches it), 0.65 mm of walk before M's
    contact stretch: more than the reach (0.225 mm), so that is a second contact and M's piece
    from the stub to its junction (the pad centre's projection) is a loop on the pad."""
    angle = math.degrees(math.asin(0.1))
    b = _board()
    at = _track_past_a_long_pad(b, 0.15, angle, 0.075, (-3.0, 9.0), reverse)
    _stub(b, 0.3, at(-0.65))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([LOOP, OVERLAP, OVERLAP])
    (loop,) = [e for e in g.edges if e.a == e.b]
    s_junction = 0.575 * 0.1 + 3.0 * math.cos(math.radians(angle))
    assert abs(loop.length_mm - (0.65 + s_junction)) <= GATE_MM
    assert g.nodes[loop.a].ref == "U1"


def _arc_by_a_pad_corner(gap, along, reverse=False):
    """I1's board (re-review 4): an arc (r 10 about the origin, 30 to 150 deg, w 0.2) and a pad
    ``along`` x 0.5 mm on its concave side, one corner on the radius through the middle of the
    chord nearest 100 deg of the polygon drawn for the arc, ``gap`` mm short of the arc's exact
    copper (negative: inside it), its long edge running 30 deg inward from the tangent. Returns
    the board, the corner's angle and the sagitta of the chords."""
    def pt(deg, r=10.0):
        return (r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg)))

    def arc(b):
        b.arc("N", F, 0.2, *((pt(150), pt(90), pt(30)) if reverse else (pt(30), pt(90), pt(150))))

    probe = _board()
    arc(probe)
    builder = topology._Builder(probe.snapshot(), "N")
    builder.build()
    chord = list(builder.track_geom[0][0].line().coords)
    mids = [((x0 + x1) / 2.0, (y0 + y1) / 2.0) for (x0, y0), (x1, y1) in zip(chord, chord[1:])]
    m = min(mids, key=lambda p: abs(math.degrees(math.atan2(p[1], p[0])) - 100.0))
    phi, sagitta = math.atan2(m[1], m[0]), 10.0 - math.hypot(*m)
    rc = 10.0 - 0.1 - gap
    c = (rc * math.cos(phi), rc * math.sin(phi))
    tang, inward = (-math.sin(phi), math.cos(phi)), (-math.cos(phi), -math.sin(phi))
    k, s = math.cos(math.radians(30.0)), math.sin(math.radians(30.0))
    u = (k * tang[0] + s * inward[0], k * tang[1] + s * inward[1])
    v = (k * inward[0] - s * tang[0], k * inward[1] - s * tang[1])
    b = _board()
    b.pad("U1", "1", "N", Polygon([c, (c[0] + along * u[0], c[1] + along * u[1]),
                                   (c[0] + along * u[0] + 0.5 * v[0], c[1] + along * u[1] + 0.5 * v[1]),
                                   (c[0] + 0.5 * v[0], c[1] + 0.5 * v[1])]))
    arc(b)
    b.square_pad("U2", "1", "N", *pt(30), 0.6)
    b.square_pad("U3", "1", "N", *pt(150), 0.6)
    return b, phi, sagitta


@pytest.mark.parametrize("along", [2.0, 4.0, 8.0])
@pytest.mark.parametrize("reverse", [False, True])
def test_arc_polygon_over_a_pad_its_exact_copper_does_not_touch_is_not_joined(along, reverse):
    """I1 (re-review 4): the polygon drawn for the arc (chords) reaches past its exact copper on
    the concave side by up to the chords' sagitta; a pad corner half a sagitta short of the exact
    copper overlaps the polygon only. Contact is decided by the exact geometry: no join (not at
    the pad centre's projection, 0.8 to 4.1 mm from there), and a near_miss issue naming both."""
    _, _, sagitta = _arc_by_a_pad_corner(0.0, along)
    b, _, _ = _arc_by_a_pad_corner(sagitta / 2.0, along, reverse)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([ISLANDS, topology.NEAR_MISS])
    assert topology.NEAR_MISS in topology.ISSUE_KINDS
    issue = next(i for i in g.issues if i.kind == topology.NEAR_MISS)
    arc = next(e for e in g.edges if e.kind == "arc")
    assert set(issue.items) == {arc.item, g.nodes[pad(g, "U1")].item}
    assert "NOT joined" in issue.message
    assert not g.connected(pad(g, "U2"), pad(g, "U1"))
    with pytest.raises(TopologyError):
        g.path(pad(g, "U2"), pad(g, "U1"))
    assert (len(g.nodes), len(g.edges)) == (3, 1)
    assert abs(g.path(pad(g, "U2"), pad(g, "U3")).track_length_mm - 20.0 * math.pi / 3.0) <= GATE_MM
    assert any(a.startswith("Track over a pad or via:") and "near_miss" in a for a in g.assumptions)


@pytest.mark.parametrize("reverse", [False, True])
def test_arc_whose_exact_copper_reaches_a_pad_corner_is_joined_at_the_graze(reverse):
    """I1's control: the same corner 2 um inside the arc's exact copper: joined there, on the
    contact stretch round the corner (sqrt(0.1^2 - 0.098^2) = 0.02 mm either side of it)."""
    b, phi, _ = _arc_by_a_pad_corner(-0.002, 4.0, reverse)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    graze = 10.0 * (phi - math.radians(30.0))
    half = math.sqrt(0.1 ** 2 - 0.098 ** 2)
    assert abs(g.path(pad(g, "U2"), pad(g, "U1")).track_length_mm - graze) <= half * 10.0 / 9.902 + 1e-6
    assert abs(g.path(pad(g, "U2"), pad(g, "U3")).track_length_mm - 20.0 * math.pi / 3.0) <= GATE_MM


# ---------------------------------------------------------------------- exact arc contact (task 1.2x)
# An arc is drawn as a polygon of chords (64 per full circle), which reaches past the arc on its
# inner side and falls short of it on its outer side by up to the chords' sagitta. Contact is
# decided on the exact copper (re-review 5, X1 and X2): each probe below sits at a chord middle,
# where the drawn polygon is furthest off, and again slid to where it is not (a chord vertex, or
# rotated by half a chord): the joins and lengths must not move.

def _deg(deg: float, r: float):
    return (r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg)))


def _arc_angles(r: float, a0: float, a1: float):
    """The angles (deg) of the vertices of the polygon the engine draws for an arc of radius r
    about the origin from a0 to a1 through the middle (no kipi import: the engine's own line)."""
    probe = _board()
    probe.arc("N", F, 0.2, _deg(a0, r), _deg(0.5 * (a0 + a1), r), _deg(a1, r))
    builder = topology._Builder(probe.snapshot(), "N")
    builder.build()
    return [math.degrees(math.atan2(y, x)) for x, y in builder.track_geom[0][0].line().coords]


def _r10_arc(b, reverse=False):
    """r 10 about the origin, 30 to 150 deg, w 0.2; U2 at 30 deg, U3 at 150 deg."""
    ends = (_deg(30, 10.0), _deg(90, 10.0), _deg(150, 10.0))
    b.arc("N", F, 0.2, *(ends[::-1] if reverse else ends))
    b.square_pad("U2", "1", "N", *_deg(30, 10.0), 0.6)
    b.square_pad("U3", "1", "N", *_deg(150, 10.0), 0.6)


@pytest.mark.parametrize("at", ["chord middle", "chord vertex"])
@pytest.mark.parametrize("reverse", [False, True])
def test_a_track_inside_an_arcs_bow_whose_exact_copper_does_not_touch_it_is_not_joined(at, reverse):
    """X1 (1): a 0.2 mm track tangent to the circle of radius 10 - 0.2057 inside an r 10 arc's
    bow, its middle on the radius through a chord middle (or vertex) nearest 90 deg. Its exact
    copper is 10 - sqrt((10 - 0.2057)^2 + 0.1^2) - 0.2 = 5.19e-3 mm clear of the arc's: NOT
    joined (HEAD joined it at the chords' closest points, "0.205199 mm apart"). Where the chords'
    polygon overlaps it (chord middle) the difference is a near_miss naming both tracks."""
    angles = _arc_angles(10.0, 30.0, 150.0)
    middles = [0.5 * (p + q) for p, q in zip(angles, angles[1:])]
    phi = min(middles if at == "chord middle" else angles, key=lambda a: abs(a - 90.0))
    rc = 10.0 - 0.2057
    c, t = _deg(phi, rc), _deg(phi + 90.0, 1.0)
    b = _board()
    _r10_arc(b, reverse)
    b.track("N", F, 0.2, (c[0] - 0.1 * t[0], c[1] - 0.1 * t[1]), (c[0] + 0.1 * t[0], c[1] + 0.1 * t[1]))
    g = net_graph(b.snapshot(), "N")
    want = [DANGLING_END, DANGLING_END, ISLANDS] + ([topology.NEAR_MISS] if at == "chord middle" else [])
    assert kinds(g) == sorted(want)
    assert (len(g.nodes), len(g.edges)) == (4, 2)
    track = next(e for e in g.edges if e.kind == "track")
    assert not g.connected(pad(g, "U2"), track.a)
    p = g.path(pad(g, "U2"), pad(g, "U3"))
    assert abs(p.track_length_mm - 20.0 * math.pi / 3.0) <= GATE_MM and p.unique
    if at == "chord middle":
        miss = next(i for i in g.issues if i.kind == topology.NEAR_MISS)
        arc = next(e for e in g.edges if e.kind == "arc")
        assert set(miss.items) == {arc.item, track.item}
        assert "NOT joined" in miss.message


@pytest.mark.parametrize("rotate", [0.0, 0.5])
@pytest.mark.parametrize("reverse_arc", [False, True])
@pytest.mark.parametrize("reverse_track", [False, True])
def test_a_track_whose_round_end_overlaps_an_arc_is_joined_there(rotate, reverse_arc, reverse_track):
    """X1 (2): an r 60 arc (60 to 120 deg, w 0.2) and a 0.2 mm track inside its bow from P1, 0.195
    mm in from the arc's centre-line on the radius through the sixth chord vertex (rotate 0.5:
    half a chord further, a chord middle), to P2, 0.237 mm in, half a chord further on. Only P1's
    round end touches the arc's exact copper (0.195 < 0.2; P2's is 0.037 mm clear). Joined at the
    closest points, P1 and the arc's point on its radius (HEAD joined at P2, 2.85 mm away, and
    called P1 a dangling end that "touches nothing"); P2 is the dangling end."""
    angles = _arc_angles(60.0, 60.0, 120.0)
    step = angles[1] - angles[0]
    a1 = angles[5] + rotate * step
    p1, p2 = _deg(a1, 60.0 - 0.195), _deg(a1 + 0.5 * step, 60.0 - 0.237)
    b = _board()
    ends = (_deg(60, 60.0), _deg(90, 60.0), _deg(120, 60.0))
    b.arc("N", F, 0.2, *(ends[::-1] if reverse_arc else ends))
    b.square_pad("U2", "1", "N", *_deg(60, 60.0), 0.6)
    b.square_pad("U3", "1", "N", *_deg(120, 60.0), 0.6)
    b.track("N", F, 0.2, *((p2, p1) if reverse_track else (p1, p2)))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([DANGLING_END, OVERLAP])
    dangling = next(i for i in g.issues if i.kind == DANGLING_END)
    assert math.hypot(dangling.x_mm - p2[0], dangling.y_mm - p2[1]) <= GATE_MM
    over = next(i for i in g.issues if i.kind == OVERLAP)
    assert abs(over.distance_mm - 0.195) <= GATE_MM
    on_arc = _deg(a1, 60.0)
    assert math.hypot(over.x_mm - on_arc[0], over.y_mm - on_arc[1]) <= GATE_MM
    assert (len(g.nodes), len(g.edges)) == (4, 3)
    n1, n2 = node_at(g, *p1, F), node_at(g, *p2, F)
    assert g.degree(n1.id) == 3
    leg = math.dist(p1, p2)
    p = g.path(pad(g, "U2"), pad(g, "U3"))
    assert abs(p.track_length_mm - 20.0 * math.pi) <= GATE_MM and p.unique
    to_u2 = g.path(pad(g, "U2"), n2.id).track_length_mm
    to_u3 = g.path(pad(g, "U3"), n2.id).track_length_mm
    assert abs(to_u2 - (60.0 * math.radians(a1 - 60.0) + leg)) <= GATE_MM
    assert abs(to_u3 - (60.0 * math.radians(120.0 - a1) + leg)) <= GATE_MM


def _outer_corner_phi(at: str) -> float:
    """The angle (deg) of the chord middle (or vertex) nearest 100 deg of the r 10 arc's polygon."""
    angles = _arc_angles(10.0, 30.0, 150.0)
    middles = [0.5 * (p + q) for p, q in zip(angles, angles[1:])]
    return min(middles if at == "chord middle" else angles, key=lambda a: abs(a - 100.0))


@pytest.mark.parametrize("at", ["chord middle", "chord vertex"])
@pytest.mark.parametrize("reverse", [False, True])
def test_an_arc_whose_exact_copper_reaches_a_pad_corner_on_its_outer_side_is_joined(at, reverse):
    """X2: the mirror of I1 on the arc's outer side. A 4 x 0.5 mm pad, one corner 2 um inside the
    r 10 arc's exact copper (radius 10.1 - 0.002) on the radius through a chord middle (where the
    chords' polygon falls short by its sagitta, 11 um: HEAD saw no overlap, so islands) or a
    vertex; its long edge runs 30 deg outward from the tangent. The arc's contact stretch is
    where it is within 0.1 of the corner: phi +- delta, cos delta = (10^2 + rc^2 - 0.1^2) /
    (2 10 rc); the junction is the end nearer the pad's centre (phi + delta)."""
    phi = math.radians(_outer_corner_phi(at))
    rc = 10.0 + 0.1 - 0.002
    c = (rc * math.cos(phi), rc * math.sin(phi))
    tang, out = (-math.sin(phi), math.cos(phi)), (math.cos(phi), math.sin(phi))
    k, s = math.cos(math.radians(30.0)), math.sin(math.radians(30.0))
    u = (k * tang[0] + s * out[0], k * tang[1] + s * out[1])
    v = (k * out[0] - s * tang[0], k * out[1] - s * tang[1])
    b = _board()
    b.pad("U1", "1", "N", Polygon([c, (c[0] + 4.0 * u[0], c[1] + 4.0 * u[1]),
                                   (c[0] + 4.0 * u[0] + 0.5 * v[0], c[1] + 4.0 * u[1] + 0.5 * v[1]),
                                   (c[0] + 0.5 * v[0], c[1] + 0.5 * v[1])]))
    _r10_arc(b, reverse)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    delta = math.acos((100.0 + rc * rc - 0.01) / (20.0 * rc))
    assert abs(g.path(pad(g, "U2"), pad(g, "U1")).track_length_mm
               - 10.0 * (phi + delta - math.pi / 6.0)) <= GATE_MM
    assert abs(g.path(pad(g, "U1"), pad(g, "U3")).track_length_mm
               - 10.0 * (5.0 * math.pi / 6.0 - phi - delta)) <= GATE_MM
    assert abs(g.path(pad(g, "U2"), pad(g, "U3")).track_length_mm - 20.0 * math.pi / 3.0) <= GATE_MM


@pytest.mark.parametrize("at", ["chord middle", "chord vertex"])
@pytest.mark.parametrize("reverse", [False, True])
def test_a_track_whose_round_end_reaches_an_arcs_outer_side_is_joined(at, reverse):
    """X2 for two tracks: a radial 0.2 mm track from radius 10.198 (its round end 2 um into the
    r 10 arc's exact copper, through a chord middle or vertex near 100 deg) out to U4 at radius
    12. Joined at the closest points, its end and the arc's point on that radius: U2-U4 =
    10 (phi - 30 deg) + 1.802."""
    phi = _outer_corner_phi(at)
    b = _board()
    _r10_arc(b, reverse)
    end = _deg(phi, 10.198)
    b.track("N", F, 0.2, end, _deg(phi, 12.0))
    b.square_pad("U4", "1", "N", *_deg(phi, 12.0), 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    over = g.issues[0]
    assert abs(over.distance_mm - 0.198) <= GATE_MM
    assert g.degree(node_at(g, *end, F).id) == 3
    assert abs(g.path(pad(g, "U2"), pad(g, "U4")).track_length_mm
               - (10.0 * math.radians(phi - 30.0) + 1.802)) <= GATE_MM
    assert abs(g.path(pad(g, "U3"), pad(g, "U4")).track_length_mm
               - (10.0 * math.radians(150.0 - phi) + 1.802)) <= GATE_MM


@pytest.mark.parametrize("at", ["chord middle", "chord vertex"])
@pytest.mark.parametrize("reverse", [False, True])
def test_a_track_crossing_an_arc_between_two_chord_vertices_is_joined_at_both_crossings(at, reverse):
    """A straight track at distance rc from the r 10 arc's centre, perpendicular to the radius
    through a chord middle near 100 deg, with rc between the chords' inradius and 10 (rc = 10 -
    sagitta / 2): it crosses the arc twice, at phi +- alpha (cos alpha = rc / 10), and never
    crosses the chords (HEAD: one join at the chords' closest points, no loop). Slid to a vertex,
    the chords cross it too. Both crossings are joined (each alone only joins the two tracks), and
    the loop between them is listed."""
    angles = _arc_angles(10.0, 30.0, 150.0)
    middles = [0.5 * (p + q) for p, q in zip(angles, angles[1:])]
    sagitta = 10.0 * (1.0 - math.cos(math.radians(0.5 * (angles[1] - angles[0]))))
    phi = min(middles if at == "chord middle" else angles, key=lambda a: abs(a - 100.0))
    rc = 10.0 - 0.5 * sagitta
    alpha = math.degrees(math.acos(rc / 10.0))
    h = math.sqrt(100.0 - rc * rc)
    c, t = _deg(phi, rc), _deg(phi + 90.0, 1.0)
    e4, e5 = (c[0] - 4.0 * t[0], c[1] - 4.0 * t[1]), (c[0] + 4.0 * t[0], c[1] + 4.0 * t[1])
    b = _board()
    _r10_arc(b, reverse)
    b.track("N", F, 0.2, e4, e5)
    b.square_pad("U4", "1", "N", *e4, 0.6)
    b.square_pad("U5", "1", "N", *e5, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([LOOP, OVERLAP, OVERLAP])
    at_ = sorted((i.x_mm, i.y_mm) for i in g.issues if i.kind == OVERLAP)
    want = sorted((_deg(phi - alpha, 10.0), _deg(phi + alpha, 10.0)))
    assert all(math.dist(p, q) <= GATE_MM for p, q in zip(at_, want))
    assert all(i.distance_mm <= GATE_MM for i in g.issues if i.kind == OVERLAP)
    p = g.path(pad(g, "U4"), pad(g, "U5"))
    assert abs(p.track_length_mm - 8.0) <= GATE_MM and not p.unique
    assert abs(g.path(pad(g, "U2"), pad(g, "U4")).track_length_mm
               - (10.0 * math.radians(phi - alpha - 30.0) + 4.0 - h)) <= GATE_MM
    assert abs(g.path(pad(g, "U3"), pad(g, "U5")).track_length_mm
               - (10.0 * math.radians(150.0 - phi - alpha) + 4.0 - h)) <= GATE_MM


@pytest.mark.parametrize("side", ["outer", "inner"])
@pytest.mark.parametrize("at", ["chord middle", "chord vertex"])
@pytest.mark.parametrize("reverse", [False, True])
def test_two_arcs_are_joined_only_where_their_exact_copper_overlaps(side, at, reverse):
    """Arc against arc: an r 5 arc (w 0.2, 40 deg, U4 and U5 at its ends) whose middle faces the
    r 10 arc on the radius through a chord middle (or vertex) nearest 90 deg. Outer: from outside,
    its centre 10 + 5 + 0.2 - 2e-3 from the origin, so their exact copper overlaps by 2e-3 mm,
    which the drawn polygons, both short of their arcs there, miss at a chord middle: joined on
    the line through the two centres, centre-lines 0.198 mm apart. Inner: inside the bow, centre
    10 - 0.2 - 2e-3 - 5 from the origin, 2e-3 mm clear: NOT joined, a near_miss where the r 10
    arc's chords reach past it (chord middle)."""
    angles = _arc_angles(10.0, 30.0, 150.0)
    middles = [0.5 * (p + q) for p, q in zip(angles, angles[1:])]
    phi = min(middles if at == "chord middle" else angles, key=lambda a: abs(a - 90.0))
    gap = 2e-3
    if side == "outer":
        d, face = 10.0 + 5.0 + 0.2 - gap, phi + 180.0
    else:
        d, face = 10.0 - 0.2 - gap - 5.0, phi
    cb = _deg(phi, d)

    def on_b(a):
        return (cb[0] + 5.0 * math.cos(math.radians(a)), cb[1] + 5.0 * math.sin(math.radians(a)))
    ends = (on_b(face - 20.0), on_b(face), on_b(face + 20.0))
    b = _board()
    _r10_arc(b, reverse)
    b.arc("N", F, 0.2, *(ends[::-1] if reverse else ends))
    b.square_pad("U4", "1", "N", *ends[0], 0.3)
    b.square_pad("U5", "1", "N", *ends[2], 0.3)
    g = net_graph(b.snapshot(), "N")
    p = g.path(pad(g, "U2"), pad(g, "U3"))
    assert abs(p.track_length_mm - 20.0 * math.pi / 3.0) <= GATE_MM and p.unique
    if side == "outer":
        assert kinds(g) == [OVERLAP]
        over = g.issues[0]
        assert abs(over.distance_mm - (0.2 - gap)) <= GATE_MM
        assert math.dist((over.x_mm, over.y_mm), _deg(phi, 10.0)) <= GATE_MM
        assert (len(g.nodes), len(g.edges)) == (5, 4)
        leg = 5.0 * math.radians(20.0)
        near_u2 = min(("U4", "U5"), key=lambda ref: math.dist(g.nodes[pad(g, ref)].xy_mm, _deg(30, 10.0)))
        far_u2 = "U5" if near_u2 == "U4" else "U4"
        assert abs(g.path(pad(g, "U2"), pad(g, near_u2)).track_length_mm
                   - (10.0 * math.radians(phi - 30.0) + leg)) <= GATE_MM
        assert abs(g.path(pad(g, "U3"), pad(g, far_u2)).track_length_mm
                   - (10.0 * math.radians(150.0 - phi) + leg)) <= GATE_MM
    else:
        assert kinds(g) == sorted([ISLANDS] + ([topology.NEAR_MISS] if at == "chord middle" else []))
        assert (len(g.nodes), len(g.edges)) == (4, 2)
        assert not g.connected(pad(g, "U2"), pad(g, "U4"))
        if at == "chord middle":
            miss = next(i for i in g.issues if i.kind == topology.NEAR_MISS)
            assert set(miss.items) == {e.item for e in g.edges if e.kind == "arc"}
            assert "0.002 mm apart" in miss.message and "NOT joined" in miss.message


# A track end whose round end lies inside a contact that is joined elsewhere (at the contact's
# closest points, or at a crossing) touches that copper: it is part of the joint, not a
# dangling_end (coordinator ruling on task 1.2x, for straight tracks and arcs alike). The tracks'
# own far ends touch nothing and stay dangling: the control in each graph.

def _dangling_at(g: NetGraph):
    return sorted((round(i.x_mm, 9), round(i.y_mm, 9)) for i in g.issues if i.kind == DANGLING_END)


@pytest.mark.parametrize("how", ["parallel", "tilted", "crossing"])
@pytest.mark.parametrize("reverse", [False, True])
def test_track_ends_inside_a_straight_contact_joined_elsewhere_are_not_dangling(how, reverse):
    """A 0.1 mm track from (-5, 0) to (5, 0), its ends touching nothing, and a short 0.1 mm track
    over it (reach 0.1): parallel 0.08 mm off (joined mid-way, both ends' copper 0.02 mm deep in
    the long track's), tilted from 0.09 to 0.07 mm off (joined at its nearer end; the farther end
    0.01 mm deep), or crossing it from 0.09 below to 0.09 above (joined at the crossing; both
    ends 0.01 mm deep). Only the long track's two ends are dangling; the lengths are the
    centre-line lengths, unchanged."""
    a, z = {"parallel": ((-0.3, 0.08), (0.3, 0.08)), "tilted": ((-0.3, 0.09), (0.3, 0.07)),
            "crossing": ((-1.0, -0.09), (1.0, 0.09))}[how]
    b = _board()
    b.track("N", F, 0.1, (-5.0, 0.0), (5.0, 0.0))
    b.track("N", F, 0.1, *((z, a) if reverse else (a, z)))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([DANGLING_END, DANGLING_END, OVERLAP])
    assert _dangling_at(g) == [(-5.0, 0.0), (5.0, 0.0)]
    left = node_at(g, -5.0, 0.0, F).id
    if how == "parallel":
        want = {a: 5.3, z: 5.3}
    elif how == "tilted":
        want = {a: 5.3 + math.dist(a, z), z: 5.3}
    else:
        want = {a: 5.0 + math.dist(a, (0.0, 0.0)), z: 5.0 + math.dist(z, (0.0, 0.0))}
    for end, length in want.items():
        assert abs(g.path(left, node_at(g, *end, F).id).track_length_mm - length) <= GATE_MM


@pytest.mark.parametrize("piece", ["straight", "arc"])
@pytest.mark.parametrize("reverse_arc", [False, True])
@pytest.mark.parametrize("reverse_piece", [False, True])
def test_track_ends_inside_an_arc_contact_joined_elsewhere_are_not_dangling(
        piece, reverse_arc, reverse_piece):
    """The r 10 arc (30 to 150 deg, w 0.2, its ends touching nothing) and a short 0.2 mm piece in
    its bow (reach 0.2). A straight tangent to the circle of radius 9.85 at 90 deg, 0.3 mm each
    way: its middle is the farthest from the arc, its ends the nearest (0.1454 mm off the arc's
    centre-line, 0.0546 mm deep in its copper), so it is joined at one end (of the tie, the arc
    point with the smaller x) and its other end lies inside that contact. Or an arc of radius
    9.85 from 85 to 95 deg: joined mid-way at 90 deg, both ends 0.05 mm deep. Only the r 10 arc's
    ends are dangling; the lengths are the centre-line lengths, unchanged."""
    b = _board()
    ends = (_deg(30, 10.0), _deg(90, 10.0), _deg(150, 10.0))
    b.arc("N", F, 0.2, *(ends[::-1] if reverse_arc else ends))
    if piece == "straight":
        a, z = (0.3, 9.85), (-0.3, 9.85)
        b.track("N", F, 0.2, *((z, a) if reverse_piece else (a, z)))
    else:
        a, z = _deg(85, 9.85), _deg(95, 9.85)
        b.arc("N", F, 0.2, *((z, _deg(90, 9.85), a) if reverse_piece else (a, _deg(90, 9.85), z)))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([DANGLING_END, DANGLING_END, OVERLAP])
    want = sorted((round(x, 9), round(y, 9)) for x, y in (_deg(30, 10.0), _deg(150, 10.0)))
    assert _dangling_at(g) == want
    over = next(i for i in g.issues if i.kind == OVERLAP)
    start = node_at(g, *_deg(30, 10.0), F).id
    if piece == "straight":
        theta = math.degrees(math.atan2(z[1], z[0]))          # the joined end, (-0.3, 9.85)
        assert abs(over.distance_mm - (10.0 - math.hypot(*z))) <= GATE_MM
        assert math.dist((over.x_mm, over.y_mm), _deg(theta, 10.0)) <= GATE_MM
        want = {z: 10.0 * math.radians(theta - 30.0), a: 10.0 * math.radians(theta - 30.0) + 0.6}
    else:
        assert abs(over.distance_mm - 0.15) <= GATE_MM
        leg = 9.85 * math.radians(5.0)
        want = {a: 10.0 * math.radians(60.0) + leg, z: 10.0 * math.radians(60.0) + leg}
    for end, length in want.items():
        assert abs(g.path(start, node_at(g, *end, F).id).track_length_mm - length) <= GATE_MM


@pytest.mark.parametrize("piece", ["straight", "arc"])
def test_track_ends_clear_of_other_copper_are_dangling(piece):
    """Controls: the short pieces of the two tests above moved clear of the long track's or the
    arc's copper (0.15 and 0.1 mm clear): all four ends touch nothing and are dangling."""
    b = _board()
    if piece == "straight":
        b.track("N", F, 0.1, (-5.0, 0.0), (5.0, 0.0))
        b.track("N", F, 0.1, (-0.3, 0.25), (0.3, 0.25))
    else:
        b.arc("N", F, 0.2, _deg(30, 10.0), _deg(90, 10.0), _deg(150, 10.0))
        b.arc("N", F, 0.2, _deg(85, 9.7), _deg(90, 9.7), _deg(95, 9.7))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([DANGLING_END] * 4 + [ISLANDS])
    assert (len(g.nodes), len(g.edges)) == (4, 2)


@pytest.mark.parametrize("reverse", [False, True])
def test_two_straight_tracks_whose_round_ends_overlap_only_exactly_are_joined(reverse):
    """Straight tracks' round ends are drawn as 64-gons too (short of the circle by up to
    0.1 (1 - cos(pi/64)) = 1.2e-4 mm here): two 0.2 mm tracks whose ends are 0.2 - 5e-5 mm apart
    in a direction pi/64 off their axis, the middle of a cap chord, overlap by 5e-5 mm in exact
    copper while their drawn polygons are 1.9e-4 mm apart (HEAD: two dangling ends, islands).
    Joined at their ends: U1-U2 = 20."""
    gap, a = 0.2 - 5e-5, math.pi / 64.0
    p = (gap * math.cos(a), gap * math.sin(a))
    q = (p[0] + 10.0, p[1])
    b = _board()
    b.square_pad("U1", "1", "N", -10.0, 0.0, 0.6)
    b.square_pad("U2", "1", "N", *q, 0.6)
    b.track("N", F, 0.2, *(((0.0, 0.0), (-10.0, 0.0)) if reverse else ((-10.0, 0.0), (0.0, 0.0))))
    b.track("N", F, 0.2, *((q, p) if reverse else (p, q)))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    assert abs(g.issues[0].distance_mm - gap) <= GATE_MM
    assert (len(g.nodes), len(g.edges)) == (3, 2)
    assert abs(g.path(pad(g, "U1"), pad(g, "U2")).track_length_mm - 20.0) <= GATE_MM


def test_a_via_ring_overlapping_a_pad_corner_only_exactly_is_joined():
    """A via's ring is drawn as a 64-gon (short of its circle by up to 0.3 (1 - cos(pi/64)) =
    3.6e-4 mm here): a pad corner 2e-5 mm inside the r 0.3 ring, in a direction pi/64 off the
    gon's vertices, overlaps the exact ring only (HEAD: islands). Joined by a contact: U1-U2 is
    the via's barrel and the 5 mm B.Cu track."""
    a = math.pi + math.pi / 64.0
    d = 0.3 - 2e-5
    corner = (d * math.cos(a), d * math.sin(a))
    out, side = (math.cos(a), math.sin(a)), (-math.sin(a), math.cos(a))
    b = _board()
    far = (corner[0] + 0.5 * (out[0] + side[0]), corner[1] + 0.5 * (out[1] + side[1]))
    b.pad("U1", "1", "N", Polygon([corner, (corner[0] + 0.5 * out[0], corner[1] + 0.5 * out[1]), far,
                                   (corner[0] + 0.5 * side[0], corner[1] + 0.5 * side[1])]))
    b.via("N", 0.0, 0.0, 0.3, 0.6)
    b.track("N", B, 0.2, (0.0, 0.0), (5.0, 0.0))
    b.square_pad("U2", "1", "N", 5.0, 0.0, 0.6, layers=(B,))
    snap = b.snapshot()
    g = net_graph(snap, "N")
    assert kinds(g) == [OVERLAP]
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert abs(p.track_length_mm - 5.0) <= GATE_MM
    assert abs(p.barrel_length_mm - (z_mid(snap.stackup, F) - z_mid(snap.stackup, B))) <= GATE_MM


@pytest.mark.parametrize("ys", [(-1.0, 1.0), (-1.0, 2.0), (2.0, -1.0)])
@pytest.mark.parametrize("reverse", [False, True])
def test_cuts_in_a_contact_stretch_with_no_junction_keep_the_one_nearest_the_centre(ys, reverse):
    """Step 3 of the kept-cut order (re-review 4, r3): M (w 0.3) runs up beside the 1 x 8 pad and
    ends free at (0.55, 3), where a short track takes it into the pad: M's own join over the pad
    is corner copper (left out), so its contact stretch has no junction. Two stubs end in the pad
    and in M's copper: one cut, the one nearest the pad centre ((0.55, -1); at y = -1 and 1 as
    near as each other, the smaller (x, y)), whichever way M is drawn: U2-U1 = 9 mm. One stub
    join alone closes the loop through U1 and the short track (on the graph before any copper
    join, M's piece beside U1 is walked in full: copper beside a pad it does not end on), so the
    loop is listed."""
    b = _board()
    b.pad("U1", "1", "N", box(-0.5, -4.0, 0.5, 4.0))
    ends = ((0.55, -10.0), (0.55, 3.0))
    b.track("N", F, 0.3, *(ends[::-1] if reverse else ends))
    b.square_pad("U2", "1", "N", 0.55, -10.0, 0.6)
    b.track("N", F, 0.2, (0.55, 3.0), (0.0, 3.0))
    for k, y in enumerate(ys):
        b.track("N", F, 0.1, (0.45, y), (6.0, y))
        b.square_pad(f"S{k}", "1", "N", 6.0, y, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [LOOP]
    assert abs(g.path(pad(g, "U2"), pad(g, "U1")).track_length_mm - 9.0) <= GATE_MM
    for k in range(2):
        assert abs(g.path(pad(g, f"S{k}"), pad(g, "U2")).track_length_mm - 14.55) <= GATE_MM
    assert any(a.startswith("Corner copper:") and "judged alone" in a for a in g.assumptions)


def test_acute_fan_out_from_one_pad_is_not_an_overlap():
    """Two 0.2 mm tracks leave U1 10 degrees apart: their copper overlaps for about 1.15 mm, all
    of it the fan-out's own copper at the pad. No join, no issue."""
    b = _board()
    a = math.radians(10.0)
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (10, 0))
    b.square_pad("U2", "1", "N", 10.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (10 * math.cos(a), 10 * math.sin(a)))
    b.square_pad("U3", "1", "N", 10 * math.cos(a), 10 * math.sin(a), 0.6)
    g = net_graph(b.snapshot(), "N")
    assert g.issues == ()
    assert (len(g.nodes), len(g.edges)) == (3, 2)


def test_t_whose_end_overshoots_the_centre_line_is_one_contact():
    """The branch's end passes 0.01 mm beyond the host's centre-line: the end is joined at its
    projection, and the crossing right next to it is that same contact, not a second one."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (20, 0))
    b.square_pad("U3", "1", "N", 10.0, 5.0, 0.6)
    b.track("N", F, 0.2, (10, 5), (10, -0.01))
    g = net_graph(b.snapshot(), "N")
    assert g.issues == ()
    assert sum("distance_mm = 0.01:" in a for a in g.assumptions) == 1
    assert (len(g.nodes), len(g.edges)) == (4, 3)
    assert abs(g.path(pad(g, "U1"), pad(g, "U3")).track_length_mm - 15.01) <= GATE_MM


def test_a_free_end_inside_copper_near_a_junction_is_joined_not_dangling():
    """A 0.09 mm leftover hangs off a T junction and ends inside the host's copper (only), so
    close that the loop a join closes (0.17 mm) is shorter than the reach (0.275 mm). Its end
    touches copper, so it is joined (ruling (a)) rather than called dangling; the tiny loop is
    listed."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6)
    b.track("N", F, 0.35, (0, 0), (20, 0))
    b.track("N", F, 0.1, (10, 0), (10, 5))
    b.square_pad("U3", "1", "N", 10.0, 5.0, 0.6)
    b.track("N", F, 0.2, (10, 0), (10.08, -0.04))
    g = net_graph(b.snapshot(), "N")
    assert DANGLING_END not in kinds(g)
    assert kinds(g) == [LOOP]
    assert any("distance_mm = 0.04:" in a for a in g.assumptions)
    assert abs(g.path(pad(g, "U1"), pad(g, "U2")).track_length_mm - 20.0) <= GATE_MM


def test_parallel_overlapping_tracks_join_mid_way_along_what_they_share():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (20, 0))
    b.square_pad("U3", "1", "N", 5.0, 0.15, 0.1)
    b.square_pad("U4", "1", "N", 15.0, 0.15, 0.1)
    b.track("N", F, 0.2, (5, 0.15), (15, 0.15))        # 0.15 mm over: the copper overlaps 0.05 mm
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    over = g.issues[0]
    assert (over.x_mm, over.y_mm) == (10.0, 0.0)
    assert over.distance_mm == pytest.approx(0.15, abs=1e-9)
    assert (len(g.nodes), len(g.edges)) == (5, 4)
    assert abs(g.path(pad(g, "U1"), pad(g, "U3")).track_length_mm - 15.0) <= GATE_MM


def test_short_chamfer_at_a_corner_is_not_an_overlap():
    """The two legs' copper overlaps round a 0.14 mm chamfer of 0.35 mm tracks: that is the
    corner's own copper, already joined through the chamfer, not a second contact."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.35, (0, 0), (10, 0))
    b.track("N", F, 0.35, (10, 0), (10.1, 0.1))
    b.track("N", F, 0.35, (10.1, 0.1), (10.1, 10))
    b.square_pad("U2", "1", "N", 10.1, 10.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert g.issues == ()
    assert (len(g.nodes), len(g.edges)) == (4, 3)
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert p.unique
    assert abs(p.track_length_mm - (10.0 + math.hypot(0.1, 0.1) + 9.9)) <= GATE_MM
    # the rules that leave it out are returned as data, with their numbers (GC4)
    assert any(a.startswith("Corner copper:") and "half the two tracks' widths" in a for a in g.assumptions)
    assert any(a.startswith("Same contact:") and "within the tolerance" in a
               and "two straight tracks' contact is one part" in a for a in g.assumptions)
    assert any(a.startswith("Track over a pad or via:") and "up to the length of its contact region" in a
               and "beside or over that copper" in a and "else its junction there" in a
               and "near_miss" in a for a in g.assumptions)
    # contact is exact (task 1.2x): the drawn polygons only screen, and the limits that remain are
    # stated; the polygon limits that are gone are no longer stated
    assert any(a.startswith("Same-net copper overlapping") and "decided on the exact copper" in a
               for a in g.assumptions)
    assert any(a.startswith("Exact and drawn copper:") and "only screens the pairs" in a and "near_miss" in a
               for a in g.assumptions)
    assert any(a.startswith("Exact tangency is decided by rounding") for a in g.assumptions)
    assert any(a.startswith("A pad's copper is KiPI's polygon") for a in g.assumptions)
    assert any("nearly a full circle" in a for a in g.assumptions)
    gone = ("1 % of the reach", "falls short of it on its outer side", 'dangling_end that "touches nothing"',
            "Two tracks' closest points are found")
    assert not any(old in a for old in gone for a in g.assumptions)
    assert not any("no length is counted" in a for a in g.assumptions)


def test_tight_hairpin_arms_that_overlap_are_joined_into_a_loop():
    """A U-turn 0.3 mm across with 0.35 mm tracks: the arms' copper overlaps all along them, far
    beyond the U-turn: a real short of the hairpin, joined and listed. The U-turn becomes a loop
    hanging off the join; the path to U2 does not go round it, so it stays unique."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.35, (0, 0), (5, 0))
    b.track("N", F, 0.35, (5, 0), (5, 0.3))
    b.track("N", F, 0.35, (5, 0.3), (2, 0.3))
    b.square_pad("U2", "1", "N", 2.0, 0.3, 0.1)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == sorted([LOOP, OVERLAP])
    over = next(i for i in g.issues if i.kind == OVERLAP)
    assert (over.x_mm, over.y_mm) == (3.5, 0.0)
    loop = next(i for i in g.issues if i.kind == LOOP)
    assert len(loop.items) == 1
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert p.unique and len(p.steps) == 2
    assert abs(p.track_length_mm - 5.0) <= GATE_MM                      # 3.5 + 1.5 through the join
    on_path = {s.edge.id for s in p.steps}
    cyc = sorted(e.length_mm for e in g.edges if e.id not in on_path)       # the U-turn's loop
    assert len(cyc) == 3 and all(abs(x - y) <= GATE_MM for x, y in zip(cyc, (0.3, 1.5, 1.5)))


def test_track_over_a_pad_is_joined_to_it():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6)
    b.square_pad("TP1", "1", "N", 10.0, 0.0, 1.0)
    b.track("N", F, 0.2, (0, 0), (20, 0))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    assert (len(g.nodes), len(g.edges)) == (3, 2)
    p = g.path(pad(g, "U1"), pad(g, "TP1"))
    assert abs(p.track_length_mm - 10.0) <= GATE_MM
    assert abs(g.path(pad(g, "U1"), pad(g, "U2")).track_length_mm - 20.0) <= GATE_MM


def test_overlapping_pads_are_joined_by_a_contact():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 1.0)
    b.square_pad("U2", "1", "N", 0.8, 0.0, 1.0)
    b.track("N", F, 0.2, (0.8, 0), (10, 0))
    b.square_pad("U3", "1", "N", 10.0, 0.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    p = g.path(pad(g, "U1"), pad(g, "U3"))
    assert [s.edge.kind for s in p.steps] == ["contact", "track"]
    assert abs(p.track_length_mm - 9.2) <= GATE_MM


def test_a_contacts_index_points_at_node_bs_item_by_its_kind():
    """Edge.index of a contact is node b's item: a via indexes the board's vias, a pad its pads."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 1.0)
    b.square_pad("U2", "1", "N", 0.8, 0.0, 1.0)                     # pad-pad contact
    b.typed_via("N", 0.8, 0.0, (F, B), "through", drill=0.2, dia=0.4)  # via in pad U2
    b.track("N", B, 0.2, (0.8, 0), (10, 0))
    b.square_pad("U3", "1", "N", 10.0, 0.0, 0.6, layers=(B,))
    snap = b.snapshot()
    g = net_graph(snap, "N")
    contacts = [e for e in g.edges if e.kind == "contact"]
    assert sorted(g.nodes[e.b].kind for e in contacts) == ["pad", "via"]
    for e in contacts:
        items = snap.vias if g.nodes[e.b].kind == "via" else snap.pads
        assert items[e.index].id == g.nodes[e.b].item == e.item


def test_end_inside_track_copper_off_its_centre_line_is_joined_at_its_projection():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6)
    b.track("N", F, 0.35, (0, 0), (20, 0))
    b.track("N", F, 0.2, (10, 0.1), (10, 5))                # 0.1 mm off, inside the 0.35 copper
    b.square_pad("U3", "1", "N", 10.0, 5.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert g.issues == ()
    assert any("distance_mm = 0.1:" in a for a in g.assumptions)
    assert (len(g.nodes), len(g.edges)) == (4, 3)
    main = sorted(e.length_mm for e in g.edges if e.width_mm == 0.35)
    assert all(abs(x - 10.0) <= GATE_MM for x in main)
    split = [e for e in g.edges if e.width_mm == 0.35 and e.start_mm == (0.0, 0.0)][0]
    assert split.end_mm == (10.0, 0.0)                       # the host piece ends on its centre-line
    assert abs(g.path(pad(g, "U1"), pad(g, "U3")).track_length_mm - 14.9) <= GATE_MM


def test_zone_on_the_net_is_listed():
    snap = microstrip_board()
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (20, 0))
    b.zone("N", IN2, box(0, -2, 20, 2))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [ZONE]
    assert g.issues[0].layer_id == IN2
    assert net_graph(snap, Microstrip.GND).issues[0].kind == ZONE          # the plane's own net


def test_loop_is_listed_and_the_path_is_not_unique():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (10, 0))
    b.track("N", F, 0.2, (10, 0), (20, 0))
    b.track("N", F, 0.2, (10, 0), (10, 5))
    b.track("N", F, 0.2, (10, 5), (20, 5))
    b.track("N", F, 0.2, (20, 5), (20, 0))
    b.track("N", F, 0.2, (20, 0), (30, 0))
    b.square_pad("U2", "1", "N", 30.0, 0.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [LOOP]
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert not p.unique
    assert abs(p.track_length_mm - 30.0) <= GATE_MM                      # the shorter way
    # a branch off the loop still has a unique path to its own end
    assert g.path(pad(g, "U1"), node_at(g, 10.0, 0.0, F).id).unique


def test_track_inside_a_pad_is_part_of_the_pad_not_a_loop():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 1.5)
    b.track("N", F, 0.2, (10, 0), (0.5, 0))               # ends inside the pad, at a vertex
    b.track("N", F, 0.2, (0.5, 0), (0, 0))                # from that vertex to the pad centre
    b.square_pad("U2", "1", "N", 10.0, 0.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert g.issues == ()
    assert (len(g.nodes), len(g.edges)) == (2, 1)
    assert abs(g.path(pad(g, "U1"), pad(g, "U2")).track_length_mm - 9.5) <= GATE_MM
    assert any("inside the copper of pad U1.1" in a for a in g.assumptions)


def test_assumptions_are_listed_once_when_copper_joins_rebuild_the_graph():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 1.5)
    b.track("N", F, 0.2, (0.5, 0), (0, 0))                # inside the pad
    b.track("N", F, 0.2, (0, 0), (20, 0))
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6)
    b.square_pad("U3", "1", "N", 10.0, -5.0, 0.6)
    b.square_pad("U4", "1", "N", 10.0, 5.0, 0.6)
    b.track("N", F, 0.2, (10, -5), (10, 5))               # crosses: a copper join
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [OVERLAP]
    assert sum("inside the copper of pad U1.1" in a for a in g.assumptions) == 1
    assert len(set(g.assumptions)) == len(g.assumptions)


def test_track_leaving_and_reentering_a_pad_is_a_loop():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 1.5)
    b.arc("N", F, 0.2, (0.5, 0.0), (0.0, 2.0), (-0.5, 0.0))     # both ends in the pad, bulging out
    b.track("N", F, 0.2, (0, 0), (10, 0))
    b.square_pad("U2", "1", "N", 10.0, 0.0, 0.6)
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [LOOP]
    assert g.path(pad(g, "U1"), pad(g, "U2")).unique             # a self-loop is never on a path


def test_small_arc_far_from_the_origin_keeps_its_length():
    r, s = 0.05, math.sqrt(0.5)
    for ox, oy in ((200.0, 150.0), (431.7, 288.3)):
        b = _board()
        b.square_pad("U1", "1", "N", ox, oy, 0.02)
        b.arc("N", F, 0.01, (ox, oy), (ox + r * s, oy + r - r * s), (ox + r, oy + r))
        b.square_pad("U2", "1", "N", ox + r, oy + r, 0.02)
        g = net_graph(b.snapshot(), "N")
        arc = g.edges[0]
        assert abs(arc.radius_mm - r) <= GATE_MM
        assert abs(arc.length_mm - math.pi / 2 * r) <= GATE_MM


def test_zero_length_track_is_listed():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (20, 0))
    b.track("N", F, 0.2, (5, 3), (5, 3))
    g = net_graph(b.snapshot(), "N")
    assert kinds(g) == [ZERO_LENGTH]
    assert (len(g.nodes), len(g.edges)) == (2, 1)


def test_unknown_net_raises():
    with pytest.raises(TopologyError):
        net_graph(microstrip_board(), "NO_SUCH_NET")


def test_graph_is_plain_data_with_assumptions():
    g = net_graph(arcs_board(), Arcs.NET)
    assert_plain(g.nodes)
    assert_plain(g.edges)
    assert_plain(g.issues)
    assert g.assumptions and all(isinstance(a, str) for a in g.assumptions)
    assert any("1e-06 mm" in a for a in g.assumptions)
    p = g.path(pad(g, "U1"), pad(g, "U2"))
    assert_plain(p)
    # edges keep the tracks' own end points and the arcs' exact parameters
    first = p.steps[0].edge
    assert first.start_mm == (0.0, 0.0) and first.end_mm == (Arcs.STRAIGHT, 0.0)
    arc = next(s.edge for s in p.steps if s.edge.kind == "arc")
    assert arc.center_mm == pytest.approx((Arcs.STRAIGHT, Arcs.R), abs=1e-9)


# ---------------------------------------------------------------------- M1 review A, M8: the contact band

TOL = topology.TOLERANCE_MM


def _band_via_via(b, depth):
    b.square_pad("U1", "1", "N", -5.0, 0.0, 0.6)
    b.track("N", F, 0.2, (-5.0, 0.0), (0.0, 0.0))
    b.via("N", 0.0, 0.0)                                  # dia 0.6: radius 0.3
    b.via("N", 0.6 - depth, 0.0)                          # its disc overlaps the first's by ``depth``
    return lambda g: (pad(g, "U1"), node_at(g, 0.6 - depth, 0.0, F).id)


def _band_via_pad(b, depth):
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)           # its edge at x = 0.3
    b.via("N", 0.6 - depth, 0.0)                          # radius 0.3: into the pad by ``depth``
    return lambda g: (pad(g, "U1"), node_at(g, 0.6 - depth, 0.0, F).id)


def _band_track_pad(b, depth):
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0.4 - depth, 0.0), (5.0, 0.0))  # its round end (radius 0.1) into U1 by ``depth``
    b.square_pad("U2", "1", "N", 5.0, 0.0, 0.6)
    return lambda g: (pad(g, "U1"), pad(g, "U2"))


def _band_arc_track(b, depth):
    b.square_pad("U1", "1", "N", -5.0, 0.0, 0.6)
    b.track("N", F, 0.2, (-5.0, 0.0), (5.0, 0.0))
    h = 0.2 - depth                                       # the semicircle's lowest point (r 1, width 0.2)
    b.arc("N", F, 0.2, (-1.0, h + 1.0), (0.0, h), (1.0, h + 1.0))
    b.square_pad("U3", "1", "N", -1.0, h + 1.0, 0.3)
    return lambda g: (pad(g, "U1"), pad(g, "U3"))


def _band_pad_pad(b, depth):
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.square_pad("U3", "1", "N", 0.6 - depth, 0.0, 0.6)   # an overlap of depth × 0.6 mm²
    return lambda g: (pad(g, "U1"), pad(g, "U3"))


#: The 1.2x ruling (OPTION 2): a contact needs an exact overlap deeper than the tolerance, so exact tangency
#: and half the tolerance only touch; two pads (and two straight tracks) overlap by drawn area instead, so
#: any area above the tolerance squared joins them (half the tolerance × 0.6 mm is 3e-7 mm² > 1e-12 mm²).
BAND_KINDS = {"via-via": (_band_via_via, (False, False, True)),
              "via-pad": (_band_via_pad, (False, False, True)),
              "track-pad": (_band_track_pad, (False, False, True)),
              "arc-track": (_band_arc_track, (False, False, True)),
              "pad-pad": (_band_pad_pad, (False, True, True))}


@pytest.mark.parametrize("kind", sorted(BAND_KINDS))
@pytest.mark.parametrize("at", [0, 1, 2], ids=["tangent", "half the tolerance", "twice the tolerance"])
def test_the_contact_band_per_kind(kind, at):
    """M1 review A, M8: the join decision at depth 0, 0.5 × and 2 × the 1e-6 mm tolerance, per kind."""
    build, expected = BAND_KINDS[kind]
    b = _board()
    ends = build(b, (0.0, 0.5 * TOL, 2.0 * TOL)[at])
    g = net_graph(b.snapshot(), "N")
    assert g.connected(*ends(g)) is expected[at]


# ---------------------------------------------------------------------- the parts between P and N (0.7.0)

def _pair_board(extra=()):
    """Two F.Cu lines 1 mm apart, U3 to U4, with ``extra``: (ref, value, ((pin, net, x, y), ...))."""
    b = SyntheticBoard("si_pair", si_stackup())
    for pin, net, y in (("1", "CLK_P", 0.5), ("2", "CLK_N", -0.5)):
        b.square_pad("U3", pin, net, 0.0, y, 0.5, value="DRIVER")
        b.square_pad("U4", pin, net, 40.0, y, 0.5, value="RECEIVER")
        b.track(net, F, 0.2, (0.0, y), (40.0, y))
    for ref, value, pads in extra:
        for pin, net, x, y in pads:
            b.square_pad(ref, pin, net, x, y, 0.3, value=value)
    return b.snapshot()


def test_a_part_between_two_nets_is_found_with_its_value_and_pins_p_first():
    """R9's pin 1 is on N: the pins come back with P's first, as the nets do."""
    b = _pair_board([("R9", "100R", (("1", "CLK_N", 38.0, -0.5), ("2", "CLK_P", 38.0, 0.5)))])
    assert topology.parts_across(b, ["CLK_P"], ["CLK_N"])[0] == topology.AcrossPart(
        "R9", "100R", ("R9.2", "R9.1"), ("CLK_P", "CLK_N"))
    swapped = topology.parts_across(b, ["CLK_N"], ["CLK_P"])[0]
    assert swapped.pins == ("R9.1", "R9.2") and swapped.nets == ("CLK_N", "CLK_P")


def test_only_two_pin_parts_with_one_pin_on_each_side_are_across():
    """Not a part to ground, a part on one net, one with a pin on no net, nor one with a third pin. U3 and U4
    have only two pins here, so they are found: the caller knows they are the pair's ends."""
    b = _pair_board([
        ("R1", "50R", (("1", "CLK_P", 30.0, 0.5), ("2", "GND", 30.0, 2.0))),
        ("R2", "0R", (("1", "CLK_P", 20.0, 0.5), ("2", "CLK_P", 21.0, 0.5))),
        ("R3", "1k", (("1", "CLK_N", 25.0, -0.5), ("2", "", 25.0, -2.0))),
        ("L1", "choke", (("1", "CLK_P", 10.0, 0.5), ("2", "CLK_N", 10.0, -0.5), ("3", "GND", 11.0, 3.0))),
        ("R10", "", (("1", "CLK_P", 36.0, 0.5), ("2", "CLK_N", 36.0, -0.5))),
        ("C9", "1p", (("1", "CLK_P", 35.0, 0.5), ("2", "CLK_N", 35.0, -0.5)))])
    assert [p.ref for p in topology.parts_across(b, ["CLK_P"], ["CLK_N"])] == ["C9", "R10", "U3", "U4"]


def test_a_part_of_more_than_two_pins_on_both_sides_is_named_with_those_pins():
    b = _pair_board([
        ("RN1", "4x100R", (("1", "CLK_P", 30.0, 0.5), ("2", "", 31.0, 3.0), ("8", "CLK_N", 30.0, -0.5))),
        ("U5", "", (("1", "CLK_P", 20.0, 0.5), ("2", "GND", 20.0, 3.0), ("3", "GND", 21.0, 3.0))),
        ("R9", "100R", (("1", "CLK_P", 35.0, 0.5), ("2", "CLK_N", 35.0, -0.5)))])
    assert topology.arrays_across(b, ["CLK_P"], ["CLK_N"]) == {"RN1": ("RN1.1", "RN1.8")}


def test_a_side_may_be_several_nets_but_never_a_shared_one():
    b = _pair_board([("R9", "100R", (("1", "CLK_P2", 38.0, 0.5), ("2", "CLK_N", 38.0, -0.5)))])
    (part,) = [p for p in topology.parts_across(b, ["CLK_P", "CLK_P2"], ["CLK_N"]) if p.ref == "R9"]
    assert part.nets == ("CLK_P2", "CLK_N")
    with pytest.raises(TopologyError, match="CLK_N"):
        topology.parts_across(b, ["CLK_P", "CLK_N"], ["CLK_N"])


# ---- a full circle: an arc that ends where it starts ------------------------------------------------------


def _circle_board(halves, inline):
    """SIG along y = 0 with a 4 mm circle: hanging at (10, 0), or in the line, from (10, 0) to (14, 0).
    Drawn as one arc, or as its two ``halves``."""
    b = _board()
    b.square_pad("U1", "1", "SIG", 0.0, 0.0, 0.6, (F,))
    b.square_pad("U2", "1", "SIG", 30.0, 0.0, 0.6, (F,))
    a, m, c, d = (((10.0, 0.0), (14.0, 0.0), (12.0, -2.0), (12.0, 2.0)) if inline else
                  ((10.0, 0.0), (10.0, 4.0), (12.0, 2.0), (8.0, 2.0)))
    b.track("SIG", F, 0.2, (0.0, 0.0), a)
    b.arc("SIG", F, 0.2, a, *((c, m) if halves else (m, a)))
    b.track("SIG", F, 0.2, m if inline else a, (30.0, 0.0))
    if halves:
        b.arc("SIG", F, 0.2, m, d, a)
    return b.snapshot()


@pytest.mark.parametrize("inline", [False, True])
def test_a_circle_on_the_line_is_two_half_arcs(inline):
    g, want = (net_graph(_circle_board(halves, inline), "SIG") for halves in (False, True))
    arcs = [e for e in g.edges if e.kind == ARC]
    assert [e.length_mm for e in arcs] == pytest.approx([2 * math.pi] * 2)
    for a, b in zip(arcs, (e for e in want.edges if e.kind == ARC)):
        assert (a.a, a.b, a.index) == (b.a, b.b, b.index)
        assert a.center_mm == pytest.approx(b.center_mm) and abs(a.sweep_rad) == pytest.approx(math.pi)
    assert kinds(g) == kinds(want) and topology.LOOP in kinds(g) and topology.ZERO_LENGTH not in kinds(g)
    path, other = (x.path(pad(x, "U1"), pad(x, "U2")) for x in (g, want))
    assert path.unique is other.unique is not inline
    assert path.track_length_mm == pytest.approx(other.track_length_mm)


def test_only_a_circle_changes_the_boards_tracks():
    b = _board()
    b.track("A", F, 0.2, (0.0, 0.0), (0.0, 0.0))
    b.arc("A", F, 0.2, (0.0, 0.0), (0.0, 0.0), (0.0, 0.0))
    b.arc("A", F, 0.2, (0.0, 0.0), (2.0, 2.0), (4.0, 0.0))
    b.arc("A", F, 0.2, (0.0, 0.0), (4.0, 0.0), (0.0, 0.001))            # nearly closed: three points give it
    snap = b.snapshot()
    assert topology.board_tracks(snap) is snap.tracks
    before = list(snap.tracks)
    b.arc("A", F, 0.2, (0.0, 0.0), (3.0, 4.0), (0.0, 0.0))
    b.track("B", F, 0.2, (9.0, 0.0), (9.0, 5.0))
    snap = b.snapshot()
    got = topology.board_tracks(snap)
    assert got[:4] == before and got[5] == snap.tracks[5] and len(got) == 7 and len(snap.tracks) == 6
    for t in (got[4], got[6]):
        assert math.dist(t.mid, (1.5, 2.0)) == pytest.approx(2.5)
        assert math.dist(t.mid, t.start) == pytest.approx(math.dist(t.mid, t.end))
    assert math.dist(got[4].mid, got[6].mid) == pytest.approx(5.0)
