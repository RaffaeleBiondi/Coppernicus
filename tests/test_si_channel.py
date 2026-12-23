"""SI channel proposal (engine/si/channel.py) on synthetic boards (engine/synthetic.py).

Gates (task 1.3): a series R between two nets is proposed as a series part with its Value parsed;
an unparseable Value is a blocking error naming the part; an ambiguous parallel path is an issue;
nothing is marked confirmed by the proposal. Also the coordinator's rulings: degenerate loops
(copper on copper) are redundant copper, not an ambiguity; several candidate drivers are an
ambiguity listing them, nothing chosen; reference nets are seeded per layer, unconfirmed.
"""

import dataclasses
import math

import pytest
from shapely.geometry import box

from coppernicus.engine.board import Board
from coppernicus.engine.si import channel
from coppernicus.engine.si.channel import (
    AMBIGUITY,
    ERROR,
    INFO,
    WARNING,
    ChannelError,
    ChannelProposal,
    propose_channel,
)
from coppernicus.engine.si.topology import COINCIDENT_XY, ISLANDS, LOOP, OVERLAP
from coppernicus.engine.synthetic import (
    IN1,
    IN2,
    OZ1,
    B,
    F,
    SeriesR,
    SiLine,
    SyntheticBoard,
    TBranch,
    four_layer_stackup,
    layer_change_board,
    microstrip_board,
    series_r_board,
    si_stackup,
    stub_board,
    t_branch_board,
    trap_board,
)

REL = 1e-9              # parsed values: exact up to float rounding (GC9's floor)


def kinds(p: ChannelProposal, severity=None):
    return sorted(i.kind for i in p.issues if severity is None or i.severity == severity)


def names(pins):
    return [f"{q.ref}.{q.pin}" for q in pins]


def confirmed_flags(value):
    """Every ``confirmed`` field anywhere in the proposal (dataclasses.asdict, walked)."""
    out = []
    if isinstance(value, dict):
        for k, v in value.items():
            if k == "confirmed":
                out.append(v)
            else:
                out += confirmed_flags(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            out += confirmed_flags(v)
    return out


def assert_plain(value):
    """Plain data only: no KiPI objects leave the proposal."""
    if dataclasses.is_dataclass(value):
        assert type(value).__module__.startswith("coppernicus."), type(value)
        for f in dataclasses.fields(value):
            assert_plain(getattr(value, f.name))
    elif isinstance(value, dict):
        for k, v in value.items():
            assert_plain(k)
            assert_plain(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            assert_plain(v)
    else:
        assert value is None or isinstance(value, (str, int, float, bool)), type(value)


def _board():
    return SyntheticBoard("t", si_stackup())


def _plane(b, layer=IN1, net="GND", rect=(-5.0, -5.0, 45.0, 10.0)):
    b.zone(net, layer, box(*rect))


def _series_board(ref="R1", value="33R", lib_id="Resistor_SMD:R_0402_1005Metric"):
    """SeriesR's geometry with any 2-pin part: SIG_A U1.1 (0, 0) -> ref.1 (19.5, 0); SIG_B ref.2
    (20.5, 0) -> U2.1 (40, 0); GND plane on In1.Cu."""
    g, b = SeriesR, _board()
    a, c = g.NETS
    b.square_pad("U1", "1", a, 0.0, 0.0, g.PAD, value="IC")
    for pin, net, x in (("1", a, g.R_X[0]), ("2", c, g.R_X[1])):
        b.square_pad(ref, pin, net, x, 0.0, g.R_PAD, value=value, lib_id=lib_id)
    b.square_pad("U2", "1", c, g.X1, 0.0, g.PAD, value="IC")
    b.track(a, F, g.W, (0.0, 0.0), (g.R_X[0], 0.0))
    b.track(c, F, g.W, (g.R_X[1], 0.0), (g.X1, 0.0))
    _plane(b)
    return b


# ---------------------------------------------------------------------- gate: series R between nets

def test_series_resistor_between_two_nets_is_a_series_part(si_row):
    si_row("1.3-series-r", case="series R between nets")
    p = propose_channel(series_r_board(), net="SIG_A")
    assert p.nets == SeriesR.NETS
    assert len(p.series_parts) == 1 and p.shunt_parts == ()
    r = p.series_parts[0]
    assert (r.ref, r.kind, r.role, r.from_value) == ("R1", "resistor", "series", SeriesR.VALUE)
    assert r.resistance_ohm == pytest.approx(33.0, rel=REL, abs=0.0)
    assert (r.capacitance_f, r.inductance_h) == (None, None)
    assert r.pins == ("1", "2") and r.nets == SeriesR.NETS
    assert r.confirmed is False
    # the parts' pins are not endpoints: the channel's pins are U1.1 and U2.1
    assert names(p.endpoints) == ["U1.1", "U2.1"]
    assert [q.net for q in p.endpoints] == list(SeriesR.NETS)
    assert not p.blocked
    # the graph of each net, for the later tasks
    assert [g.net for g in p.graphs] == list(SeriesR.NETS)
    assert_plain(p)


def test_series_part_from_the_other_net_and_from_a_driver_pin():
    p = propose_channel(series_r_board(), net="SIG_B")
    assert p.nets == ("SIG_B", "SIG_A")
    assert [r.ref for r in p.series_parts] == ["R1"]
    q = propose_channel(series_r_board(), driver="U1.1")
    assert q.nets == SeriesR.NETS and q.start == "U1.1"
    assert names([q.driver]) == ["U1.1"] and names(q.receivers) == ["U2.1"]
    assert names(q.driver_candidates) == ["U1.1"]
    assert not q.ambiguous and not q.blocked
    assert q.driver.confirmed is False and all(r.confirmed is False for r in q.receivers)


@pytest.mark.parametrize("ref, value, field, want", [
    ("R1", "33R", "resistance_ohm", 33.0),
    ("R1", "0R", "resistance_ohm", 0.0),
    ("R1", "4k7", "resistance_ohm", 4700.0),
    ("R1", "22 Ω", "resistance_ohm", 22.0),
    ("R1", "10 ohm 1%", "resistance_ohm", 10.0),
    ("R1", "R10", "resistance_ohm", 0.1),
    ("R1", "2R2", "resistance_ohm", 2.2),     # ruling 2: R as the decimal mark is a written unit
    ("C1", "10p", "capacitance_f", 10e-12),
    ("C1", "100nF 50V", "capacitance_f", 100e-9),
    ("C1", "4n7", "capacitance_f", 4.7e-9),
    ("L1", "10nH", "inductance_h", 10e-9),
    ("L1", "2u2", "inductance_h", 2.2e-6),
])
def test_a_value_with_its_unit_written_is_parsed(ref, value, field, want):
    p = propose_channel(_series_board(ref, value).snapshot(), driver="U1.1")
    part = p.series_parts[0]
    assert part.ref == ref and part.from_value == value
    assert getattr(part, field) == pytest.approx(want, rel=REL, abs=0.0)
    others = {"resistance_ohm", "capacitance_f", "inductance_h"} - {field}
    assert all(getattr(part, f) is None for f in others)
    assert not p.blocked and part.confirmed is False


# ---------------------------------------------------------------------- gate: unparseable Value

@pytest.mark.parametrize("ref, value, example", [
    ("R1", "33", "33R"),        # a bare number: the unit is not written (D7, owner)
    ("R1", "0", "0R"),
    ("R1", "", "33R"),
    ("R1", "DNP", "33R"),
    ("C1", "0.1", "100n"),      # KiPI reads it as uF: a guess
    ("C1", "100", "100n"),
    ("C1", "2R2", "100n"),      # ruling 2: R as a decimal mark counts only on a resistor
    ("L1", "2R2", "10nH"),      # RKM code: uH only by convention
    ("L1", "10", "10nH"),
])
def test_an_unparseable_value_blocks_the_channel_naming_the_part(ref, value, example, si_row):
    si_row("1.3-unparseable", case="blocking, the part named")
    p = propose_channel(_series_board(ref, value).snapshot(), driver="U1.1")
    errors = [i for i in p.issues if i.severity == ERROR]
    assert [i.kind for i in errors] == [channel.UNPARSEABLE_VALUE]
    assert errors[0].items == (ref,)
    assert ref in errors[0].message and repr(value) in errors[0].message
    # ruling 2: the message says how to fix it
    assert "write the unit" in errors[0].message and example in errors[0].message
    assert "or enter the value in the channel's series_parts" in errors[0].message     # ruling 2.5
    assert p.blocked
    # the rest of the channel is still proposed: the walk went through the part
    assert p.nets == SeriesR.NETS
    part = p.series_parts[0]
    assert part.ref == ref and part.from_value == value
    assert (part.resistance_ohm, part.capacitance_f, part.inductance_h) == (None, None, None)


@pytest.mark.parametrize("value", ["600R@100MHz", "120 Ω @ 100 MHz", "120R", "1uH", ""])
def test_a_ferrite_bead_is_a_series_part_whose_value_the_user_enters(value):
    """Ruling 1: a bead's Value is an impedance at one frequency, never an inductance (or any
    lumped value): the bead is a series part, blocking until the user enters its value."""
    p = propose_channel(_series_board("FB1", value).snapshot(), driver="U1.1")
    errors = [i for i in p.issues if i.severity == ERROR]
    assert [(i.kind, i.items) for i in errors] == [(channel.BEAD_VALUE, ("FB1",))]
    msg = errors[0].message
    assert "impedance at" in msg and "not a lumped value" in msg and "enter" in msg
    assert "the channel's series_parts" in msg and "si.channels" in msg       # ruling 2.5
    assert p.blocked and p.nets == SeriesR.NETS
    part = p.series_parts[0]
    assert (part.ref, part.kind, part.role, part.from_value) == ("FB1", "ferrite_bead", "series", value)
    assert (part.resistance_ohm, part.capacitance_f, part.inductance_h) == (None, None, None)
    assert channel.parse_value(channel.FERRITE_BEAD, value) is None


def test_two_unparseable_values_are_both_named():
    b = _series_board("R1", "33")
    b.square_pad("U2", "2", "SIG_C", 40.0, 2.0, 0.6)
    b.square_pad("C9", "1", "SIG_B", 30.0, 2.0, 0.5, value="0.1")
    b.square_pad("C9", "2", "SIG_C", 31.0, 2.0, 0.5, value="0.1")
    b.track("SIG_B", F, 0.35, (30.0, 0.0), (30.0, 2.0))
    b.track("SIG_C", F, 0.35, (31.0, 2.0), (40.0, 2.0))
    p = propose_channel(b.snapshot(), driver="U1.1")
    errors = [i for i in p.issues if i.severity == ERROR]
    assert sorted(i.items for i in errors) == [("C9",), ("R1",)]
    assert p.nets == ("SIG_A", "SIG_B", "SIG_C")


# ---------------------------------------------------------------------- gate: parallel paths

def test_two_series_parts_in_parallel_are_an_ambiguous_parallel_path(si_row):
    si_row("1.3-parallel", case="two series parts in parallel")
    b = _series_board("R1", "33R")
    b.square_pad("R2", "1", "SIG_A", 19.5, 2.0, 0.5, value="33R")
    b.square_pad("R2", "2", "SIG_B", 20.5, 2.0, 0.5, value="33R")
    b.track("SIG_A", F, 0.35, (19.5, 0.0), (19.5, 2.0))
    b.track("SIG_B", F, 0.35, (20.5, 2.0), (20.5, 0.0))
    p = propose_channel(b.snapshot(), driver="U1.1")
    par = [i for i in p.issues if i.kind == channel.PARALLEL_PATH]
    assert len(par) == 1 and par[0].severity == AMBIGUITY
    assert sorted(par[0].items) == ["R1", "R2"]
    assert "R1" in par[0].message and "R2" in par[0].message
    assert p.ambiguous and not p.blocked
    assert [r.ref for r in p.series_parts] == ["R1", "R2"]


def test_a_fan_out_through_two_series_parts_is_not_a_parallel_path():
    """SIG_A drives R1 to SIG_B and R2 to SIG_C: a tree of nets, no cycle, no ambiguity."""
    b = _series_board("R1", "33R")
    b.square_pad("R2", "1", "SIG_A", 19.5, 3.0, 0.5, value="33R")
    b.square_pad("R2", "2", "SIG_C", 20.5, 3.0, 0.5, value="33R")
    b.square_pad("U3", "1", "SIG_C", 40.0, 3.0, 0.6)
    b.track("SIG_A", F, 0.35, (19.5, 0.0), (19.5, 3.0))
    b.track("SIG_C", F, 0.35, (20.5, 3.0), (40.0, 3.0))
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert p.nets == ("SIG_A", "SIG_B", "SIG_C")
    assert channel.PARALLEL_PATH not in kinds(p)
    assert names(p.receivers) == ["U2.1", "U3.1"]
    assert not p.ambiguous


def _two_pads(b, net="N", x1=20.0):
    b.square_pad("U1", "1", net, 0.0, 0.0, 0.6)
    b.square_pad("U2", "1", net, x1, 0.0, 0.6)
    _plane(b)


def test_a_genuine_loop_is_an_ambiguous_parallel_path(si_row):
    """Two distinct routes from U1 to U2 (along y = 0 and round by y = 5): a hole between them."""
    si_row("1.3-parallel", case="a genuine loop")
    b = _board()
    _two_pads(b)
    b.track("N", F, 0.2, (0, 0), (20, 0))
    b.track("N", F, 0.2, (0, 0), (0, 5))
    b.track("N", F, 0.2, (0, 5), (20, 5))
    b.track("N", F, 0.2, (20, 5), (20, 0))
    p = propose_channel(b.snapshot(), driver="U1.1")
    par = [i for i in p.issues if i.kind == channel.PARALLEL_PATH]
    assert len(par) == 1 and par[0].severity == AMBIGUITY and par[0].net == "N"
    assert sorted(par[0].items) == ["track#0", "track#1", "track#2", "track#3"]
    assert LOOP not in kinds(p)                       # topology's loop issue is classified, not passed on
    assert p.ambiguous


def _route_on_two_layers(gap):
    """U1.1 -> (5, 0) on F.Cu; through vias at x = 5 and 15; between them a track on F.Cu along
    y = 0 and one on B.Cu along y = ``gap`` (with its legs to the vias); (15, 0) -> U2.1 on F.Cu."""
    b = _board()
    _two_pads(b)
    b.track("N", F, 0.2, (0, 0), (5, 0))
    for x in (5.0, 15.0):
        b.typed_via("N", x, 0.0, SiLine.LAYERS, "through")
    b.track("N", F, 0.2, (5, 0), (15, 0))
    if gap:
        b.track("N", B, 0.2, (5, 0), (5, gap))
        b.track("N", B, 0.2, (15, gap), (15, 0))
    b.track("N", B, 0.2, (5, gap), (15, gap))
    b.track("N", F, 0.2, (15, 0), (20, 0))
    return b.snapshot()


def test_two_vias_joined_by_separate_tracks_on_f_and_b_with_a_gap_are_a_parallel_path():
    """Amended ruling 6 (ii): F.Cu and B.Cu each carry track copper of the loop outside the joining
    vias' copper (2 mm apart seen from above): two distinct routes, an ambiguity."""
    p = propose_channel(_route_on_two_layers(2.0), driver="U1.1")
    par = [i for i in p.issues if i.kind == channel.PARALLEL_PATH]
    assert len(par) == 1 and par[0].severity == AMBIGUITY
    assert {"v0", "v1", "track#1", "track#2", "track#3", "track#4"} <= set(par[0].items)
    assert "across" in par[0].message and p.ambiguous
    assert channel.REDUNDANT_COPPER not in kinds(p)


@pytest.mark.parametrize("gap", [0.0, 0.1])
def test_a_route_duplicated_on_f_and_b_is_a_parallel_path(gap):
    """Amended ruling 6 (ii): F.Cu and B.Cu each carry track copper of the loop outside the
    joining vias' copper (the same line on two layers, or 0.1 mm apart): two routed lines in
    parallel, though they lie on one another seen from above."""
    p = propose_channel(_route_on_two_layers(gap), driver="U1.1")
    par = [i for i in p.issues if i.kind == channel.PARALLEL_PATH]
    assert len(par) == 1 and par[0].severity == AMBIGUITY and {"v0", "v1", "track#1"} <= set(par[0].items)
    assert "across" in par[0].message and p.ambiguous
    assert channel.REDUNDANT_COPPER not in kinds(p)


def test_vias_in_one_pad_joined_by_one_track_on_the_other_side_are_redundant_copper():
    """Amended ruling 6: only B.Cu carries routed copper of the loop outside the joining vias
    (one layer, not two), and no layer leaves a hole (F.Cu: the pad covers it; B.Cu: one track)."""
    b = _board()
    b.pad("U1", "1", "N", box(8.0, -0.5, 12.0, 0.5))
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6)
    _plane(b)
    for x in (9.0, 11.0):
        b.typed_via("N", x, 0.0, SiLine.LAYERS, "through")
    b.track("N", B, 0.2, (9.0, 0.0), (11.0, 0.0))
    b.track("N", F, 0.2, (12.0, 0.0), (20.0, 0.0))
    p = propose_channel(b.snapshot(), driver="U1.1")
    red = [i for i in p.issues if i.kind == channel.REDUNDANT_COPPER]
    assert len(red) == 1 and {"v0", "v1", "track#0"} <= set(red[0].items)
    assert channel.PARALLEL_PATH not in kinds(p) and not p.ambiguous


@pytest.mark.parametrize("first, second", [
    (((0, 0), (12, 0)), ((8, 0), (20, 0))),          # partly on each other
    (((0, 0), (12, 0)), ((20, 0), (8, 0))),          # the same, drawn the other way
    (((0, 0), (20, 0)), ((0, 0), (20, 0))),          # a duplicate
])
def test_collinear_overlapping_tracks_are_redundant_copper_not_an_ambiguity(first, second):
    """Re-routing leftovers: a second track lying on the first (partly or wholly). The loop the
    graph gets encloses no hole in the copper: redundant copper (info), not a parallel path."""
    b = _board()
    _two_pads(b)
    b.track("N", F, 0.2, *first)
    b.track("N", F, 0.2, *second)
    p = propose_channel(b.snapshot(), driver="U1.1")
    red = [i for i in p.issues if i.kind == channel.REDUNDANT_COPPER]
    # one issue for the leftover, though the join where the tracks' shared stretch is joined
    # cuts it into two blocks of the graph
    assert len(red) == 1 and red[0].severity == INFO and red[0].items == ("track#0", "track#1")
    assert red[0].net == "N" and red[0].layer_id == F
    assert channel.PARALLEL_PATH not in kinds(p)
    assert LOOP not in kinds(p)
    assert OVERLAP in kinds(p, WARNING)               # topology's overlap issue is passed on
    assert not p.ambiguous and not p.blocked
    assert names([p.driver]) == ["U1.1"] and names(p.receivers) == ["U2.1"]


def test_overlapping_parallel_offset_tracks_are_redundant_copper():
    """Two 0.2 mm tracks 0.15 mm apart overlap all along: the loop the joins close is copper on
    copper (no hole), though its centre-lines enclose a thin strip."""
    b = _board()
    _two_pads(b)
    b.track("N", F, 0.2, (0, 0), (20, 0))
    b.track("N", F, 0.2, (0, 0), (0, 0.15))
    b.track("N", F, 0.2, (0, 0.15), (20, 0.15))
    b.track("N", F, 0.2, (20, 0.15), (20, 0))
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert channel.REDUNDANT_COPPER in kinds(p, INFO)
    assert channel.PARALLEL_PATH not in kinds(p)
    assert not p.ambiguous


def test_a_hairpin_whose_arms_overlap_is_redundant_copper():
    """test_si_topology's hairpin: the U-turn's arms overlap all along, the loop the overlap join
    closes holds no hole: one blob of copper, not two routes."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.35, (0, 0), (5, 0))
    b.track("N", F, 0.35, (5, 0), (5, 0.3))
    b.track("N", F, 0.35, (5, 0.3), (2, 0.3))
    b.square_pad("U2", "1", "N", 2.0, 0.3, 0.1)
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert channel.REDUNDANT_COPPER in kinds(p, INFO)
    assert channel.PARALLEL_PATH not in kinds(p)


def test_a_wide_hairpin_is_a_genuine_loop():
    """The same hairpin 1 mm across: the arms do not touch; the U-turn joined back by a cross
    track leaves a hole: a genuine loop."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.35, (0, 0), (5, 0))
    b.track("N", F, 0.35, (5, 0), (5, 1))
    b.track("N", F, 0.35, (5, 1), (2, 1))
    b.track("N", F, 0.35, (2, 1), (2, 0))
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert channel.PARALLEL_PATH in kinds(p, AMBIGUITY)
    assert channel.REDUNDANT_COPPER not in kinds(p)


def _long_pad_and_arc(b, mid_x, width):
    """U1, a 1 x 8 mm pad, and an arc that leaves it at (0, -3) and comes back at (0, 3) through
    (mid_x, 0): both its ends in the pad, so the graph has a self-loop on U1's node."""
    b.pad("U1", "1", "N", box(-0.5, -4.0, 0.5, 4.0))
    b.arc("N", F, width, (0.0, -3.0), (mid_x, 0.0), (0.0, 3.0))
    b.track("N", F, 0.2, (0.0, 0.0), (-10.0, 0.0))             # the lead to U2 leaves the other way
    b.square_pad("U2", "1", "N", -10.0, 0.0, 0.6)


def test_a_track_leaving_its_pad_and_coming_back_round_a_hole_is_a_parallel_path():
    b = _board()
    _long_pad_and_arc(b, 3.0, 0.2)
    p = propose_channel(b.snapshot(), driver="U1.1")
    g = p.graphs[0]
    assert any(e.a == e.b for e in g.edges)                     # the self-loop
    par = [i for i in p.issues if i.kind == channel.PARALLEL_PATH]
    assert len(par) == 1 and par[0].items == ("track#0",)
    assert channel.REDUNDANT_COPPER not in kinds(p)


def test_a_track_hugging_its_pad_out_and_back_is_redundant_copper():
    """Re-review 5's N1 shape: a track whose two ends are in one pad and whose copper never leaves
    that pad's copper by a gap (here its centre-line bulges 0.1 mm out of a pad edge it overlaps by
    its half width): a self-loop in the graph, copper on copper here."""
    b = _board()
    _long_pad_and_arc(b, 0.6, 0.3)
    p = propose_channel(b.snapshot(), driver="U1.1")
    g = p.graphs[0]
    assert any(e.a == e.b for e in g.edges)
    assert channel.REDUNDANT_COPPER in kinds(p, INFO)
    assert channel.PARALLEL_PATH not in kinds(p)


def _via_pair_board(dx):
    """U1.1 on F.Cu at (0, 0) -> track to (10, 0); two through vias at x = 10 and 10 + dx; track on
    B.Cu from (10, 0) to U2.1 on B.Cu at (20, 0)."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6, layers=(B,))
    _plane(b)
    b.track("N", F, 0.2, (0, 0), (10, 0))
    for x in (10.0, 10.0 + dx):
        b.typed_via("N", x, 0.0, SiLine.LAYERS, "through")
    b.track("N", B, 0.2, (10, 0), (20, 0))
    return b.snapshot()


@pytest.mark.parametrize("dx", [0.0, 0.05, 0.3])
def test_two_vias_drilled_on_one_spot_are_redundant_copper(dx):
    """Pads and vias only (no track) closing a loop through barrels that lie in one another's
    copper (0.6 mm vias up to 0.3 mm apart): copper on copper, not two routes."""
    p = propose_channel(_via_pair_board(dx), driver="U1.1")
    red = [i for i in p.issues if i.kind == channel.REDUNDANT_COPPER]
    assert len(red) == 1 and red[0].severity == INFO and red[0].items == ("v0", "v1")
    assert channel.PARALLEL_PATH not in kinds(p) and not p.ambiguous


def test_a_via_inside_a_plated_pad_is_redundant_copper():
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 1.5, layers=SiLine.LAYERS, drill=0.8)
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6)
    _plane(b)
    b.typed_via("N", 0.4, 0.0, SiLine.LAYERS, "through")
    b.track("N", F, 0.2, (0, 0), (20, 0))
    p = propose_channel(b.snapshot(), driver="U2.1")
    red = [i for i in p.issues if i.kind == channel.REDUNDANT_COPPER]
    assert len(red) == 1 and set(red[0].items) == {"u1_1", "v0"}
    assert not p.ambiguous


def test_two_vias_inside_one_pad_on_f_and_one_pad_on_b_are_redundant_copper():
    """Ruling 6's example: the barrels 2 mm apart, but no layer leaves a hole (the pads cover the
    loop on F.Cu and B.Cu, two separate via rings on the inner layers enclose nothing) and no
    track carries copper outside the vias: redundant copper."""
    b = _board()
    b.pad("U1", "1", "N", box(8.0, -0.5, 12.0, 0.5))
    b.pad("U2", "1", "N", box(8.0, -0.5, 12.0, 0.5), layers=(B,))
    _plane(b)
    for x in (9.0, 11.0):
        b.typed_via("N", x, 0.0, SiLine.LAYERS, "through")
    p = propose_channel(b.snapshot(), driver="U1.1")
    red = [i for i in p.issues if i.kind == channel.REDUNDANT_COPPER]
    assert len(red) == 1 and {"v0", "v1"} <= set(red[0].items) and red[0].layer_id is None
    assert channel.PARALLEL_PATH not in kinds(p) and not p.ambiguous


def test_two_routes_on_one_layer_over_a_pad_on_another_are_a_parallel_path():
    """Two F.Cu routes from via to via with a 2 mm gap between them, both vias inside one B.Cu pad:
    seen from above the pad covers the gap, but on F.Cu the loop encloses it and F.Cu's copper
    does not fill it, so the routes are two distinct routes on F.Cu (a hole on one layer counts)."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.pad("U2", "1", "N", box(4.0, -1.0, 16.0, 3.0), layers=(B,))
    _plane(b)
    b.track("N", F, 0.2, (0, 0), (5, 0))
    for x in (5.0, 15.0):
        b.typed_via("N", x, 0.0, SiLine.LAYERS, "through")
    b.track("N", F, 0.2, (5, 0), (15, 0))
    b.track("N", F, 0.2, (5, 0), (5, 2))
    b.track("N", F, 0.2, (5, 2), (15, 2))
    b.track("N", F, 0.2, (15, 2), (15, 0))
    p = propose_channel(b.snapshot(), driver="U1.1")
    par = [i for i in p.issues if i.kind == channel.PARALLEL_PATH]
    assert len(par) == 1 and par[0].severity == AMBIGUITY
    assert {"track#1", "track#2", "track#3", "track#4"} <= set(par[0].items)
    assert channel.REDUNDANT_COPPER not in kinds(p) and p.ambiguous


# A 0.2 mm track's outline edge lies at half its width / cos(pi/64) from its centre-line (the
# circumscription the module states), so two tracks d apart leave a slit d - 2 * _EDGE_MM wide.
_EDGE_MM = 0.1 / math.cos(math.pi / 64)


def _slit_loop(b, hole_um):
    """On F.Cu: tracks (5, 0)-(15, 0) and (5, d)-(15, d), joined at both ends, with d leaving a
    slit ``hole_um`` µm wide between the two long tracks' outlines."""
    d = 2 * _EDGE_MM + hole_um * 1e-3
    b.track("N", F, 0.2, (5, 0), (15, 0))
    b.track("N", F, 0.2, (5, 0), (5, d))
    b.track("N", F, 0.2, (5, d), (15, d))
    b.track("N", F, 0.2, (15, d), (15, 0))


@pytest.mark.parametrize("hole_um, genuine", [(1.9, False), (2.1, True)])
def test_the_hole_threshold_is_2_um_on_one_layer(hole_um, genuine):
    """I2: LOOP_MIN_HOLE_MM = 2 µm. A slit 1.9 µm wide is copper on copper; 2.1 µm, two routes."""
    assert channel.LOOP_MIN_HOLE_MM == 2e-3
    b = _board()
    _two_pads(b)
    b.track("N", F, 0.2, (0, 0), (5, 0))
    _slit_loop(b, hole_um)
    b.track("N", F, 0.2, (15, 0), (20, 0))
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert (channel.PARALLEL_PATH in kinds(p)) is genuine
    assert (channel.REDUNDANT_COPPER in kinds(p)) is not genuine


@pytest.mark.parametrize("hole_um, genuine", [(1.9, False), (2.1, True)])
def test_the_hole_threshold_is_2_um_across_layers(hole_um, genuine):
    """I2, in a loop joining layers: the F.Cu slit loop between two through vias that both sit in
    one B.Cu pad (only F.Cu carries routed copper, so rule (ii) does not apply; rule (i) decides)."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.pad("U2", "1", "N", box(4.0, -1.0, 16.0, 1.0), layers=(B,))
    _plane(b)
    b.track("N", F, 0.2, (0, 0), (5, 0))
    for x in (5.0, 15.0):
        b.typed_via("N", x, 0.0, SiLine.LAYERS, "through")
    _slit_loop(b, hole_um)
    p = propose_channel(b.snapshot(), driver="U1.1")
    issue = channel.PARALLEL_PATH if genuine else channel.REDUNDANT_COPPER
    found = [i for i in p.issues if i.kind == issue]
    assert len(found) == 1 and "across" in found[0].message and {"v0", "v1"} <= set(found[0].items)
    assert (channel.REDUNDANT_COPPER in kinds(p)) is not genuine


@pytest.mark.parametrize("gap_um, genuine", [(1.9, False), (2.1, True)])
def test_the_routed_copper_threshold_is_2_um_too(gap_um, genuine):
    """I2, rule (ii): U1.1 and U2.1 are plated pads (all four layers) ``gap_um`` µm apart along x,
    joined by a straight B.Cu track across the gap and by an F.Cu detour above them. No layer
    leaves a hole (the detour's inside opens through the gap), F.Cu carries routed copper outside
    the pads, and B.Cu only the gap's strip, ``gap_um`` wide: two routed layers only from 2 µm."""
    g = gap_um * 1e-3
    b = _board()
    b.pad("U1", "1", "N", box(-1.0, -0.5, 5.0, 0.5), layers=SiLine.LAYERS, drill=0.3)
    b.pad("U2", "1", "N", box(5.0 + g, -0.5, 11.0, 0.5), layers=SiLine.LAYERS, drill=0.3)
    b.track("N", B, 0.2, (4, 0), (6, 0))
    b.track("N", F, 0.2, (4, 0), (4, 3))
    b.track("N", F, 0.2, (4, 3), (6, 3))
    b.track("N", F, 0.2, (6, 3), (6, 0))
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert ISLANDS not in kinds(p)
    assert (channel.PARALLEL_PATH in kinds(p)) is genuine
    assert (channel.REDUNDANT_COPPER in kinds(p)) is not genuine


def test_the_hole_threshold_is_printed_alike_in_the_docstring_and_the_assumption():
    shown = f"{channel.LOOP_MIN_HOLE_MM * 1e3:g} µm"
    assert shown == "2 µm"
    assert shown in channel.__doc__ and shown in " ".join(channel.ASSUMPTIONS)


# ---------------------------------------------------------------------- gate: nothing confirmed

@pytest.mark.parametrize("make, start, count", [
    (series_r_board, {"driver": "U1.1"}, 7),     # R1, 2 endpoints, driver, candidate, receiver, GND
    (series_r_board, {"net": "SIG_A"}, 6),       # R1, 2 endpoints, 2 candidates, GND
    (t_branch_board, {"driver": "U1.1"}, 8),     # 3 endpoints, driver, candidate, 2 receivers, GND
])
def test_nothing_is_marked_confirmed_by_the_proposal(make, start, count, si_row):
    """Every confirmable field the proposal holds is walked (the count proves the walk sees
    them all), and every one is False."""
    si_row("1.3-not-confirmed", case="every synthetic board")
    p = propose_channel(make(), **start)
    flags = confirmed_flags(dataclasses.asdict(p))
    assert len(flags) == count
    assert all(f is False for f in flags)


def test_the_flags_the_gate_walks_exist():
    """The walk above sees every confirmable field: series and shunt parts, pins, reference nets."""
    for cls in (channel.Part, channel.Pin, channel.ReferenceNet):
        f = {x.name: x for x in dataclasses.fields(cls)}
        assert "confirmed" in f and f["confirmed"].default is False


# ---------------------------------------------------------------------- drivers and receivers (D15)

def test_several_candidate_drivers_are_an_ambiguity_and_none_is_chosen():
    p = propose_channel(microstrip_board(), net="SIG")
    assert p.driver is None and p.receivers == ()
    assert names(p.driver_candidates) == ["U1.1", "U2.1"]
    drivers = [i for i in p.issues if i.kind == channel.DRIVERS]
    assert len(drivers) == 1 and drivers[0].severity == AMBIGUITY
    assert drivers[0].items == ("U1.1", "U2.1")
    assert p.ambiguous and not p.blocked


def test_the_given_driver_pin_is_proposed_and_every_other_endpoint_is_a_receiver():
    p = propose_channel(t_branch_board(), driver="U1.1")
    assert names([p.driver]) == ["U1.1"]
    assert names(p.receivers) == ["U2.1", "U3.1"]
    assert channel.DRIVERS not in kinds(p)
    assert not p.ambiguous and not p.blocked
    assert p.nets == (TBranch.NET,)


def test_a_driver_with_no_receiver_is_a_warning():
    p = propose_channel(stub_board(), driver="U1.1")
    assert names(p.receivers) == ["U2.1"]
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (10, 0))
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert p.receivers == () and channel.NO_RECEIVER in kinds(p, WARNING)


# ---------------------------------------------------------------------- shunt parts and stops

def test_a_termination_to_ground_is_a_shunt_part_and_the_walk_stops_there():
    b = _series_board()
    b.square_pad("R2", "1", "SIG_B", 40.0, 1.5, 0.5, value="50R")
    b.square_pad("R2", "2", "GND", 40.0, 2.5, 0.5, value="50R")
    b.track("SIG_B", F, 0.35, (40.0, 0.0), (40.0, 1.5))
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert p.nets == SeriesR.NETS                      # GND is not walked into
    assert [r.ref for r in p.series_parts] == ["R1"]
    assert len(p.shunt_parts) == 1
    t = p.shunt_parts[0]
    assert (t.ref, t.role, t.nets) == ("R2", "shunt", ("SIG_B", "GND"))
    assert t.resistance_ohm == pytest.approx(50.0, rel=REL, abs=0.0) and t.confirmed is False
    assert names(p.receivers) == ["U2.1"]
    assert any("classify_nets" in a for a in p.assumptions)
    # ruling 4: the stop is an info issue naming the net and the reason
    stop = [i for i in p.issues if i.kind == channel.NOT_CROSSED]
    assert len(stop) == 1 and stop[0].severity == INFO and stop[0].items == ("GND", "R2")
    assert "GND" in stop[0].message and "ground" in stop[0].message


def _pull_up_board(rail_pads, zone=None, rail="AVDD"):
    """The AVDD probe: _series_board, plus a pull-up R5 (10k) from SIG_B to ``rail``, a net the
    seed (classify_nets) calls a signal. The rail holds ``rail_pads`` pads in a row on y = 3 (R5.2,
    C7.1 to GND, R6.1 on to SIG_X and U4.1, then U3's pins), joined by one track; ``zone``: a
    zone of the rail on that layer."""
    b = _series_board()
    b.square_pad("R5", "1", "SIG_B", 30.0, 2.0, 0.5, value="10k")
    b.square_pad("R5", "2", rail, 30.0, 3.0, 0.5, value="10k")
    b.track("SIG_B", F, 0.35, (30.0, 0.0), (30.0, 2.0))
    rest = [("C7", "1", "100n"), ("R6", "1", "10k")] + [("U3", str(k), "IC") for k in range(1, 20)]
    for k, (ref, pin, value) in enumerate(rest[:rail_pads - 1], start=1):
        b.square_pad(ref, pin, rail, 30.0 + k, 3.0, 0.5, value=value)
    b.square_pad("C7", "2", "GND", 31.0, 4.0, 0.5, value="100n")
    b.square_pad("R6", "2", "SIG_X", 32.0, 4.0, 0.5, value="10k")
    b.square_pad("U4", "1", "SIG_X", 32.0, 8.0, 0.6)
    b.track("SIG_X", F, 0.35, (32.0, 4.0), (32.0, 8.0))
    b.track(rail, F, 0.35, (30.0, 3.0), (30.0 + rail_pads - 1, 3.0))
    if zone is not None:
        b.zone(rail, zone, box(29.0, 2.6, 30.0 + rail_pads, 3.4))
    return b.snapshot()


@pytest.mark.parametrize("rail, rail_pads, zone, reason", [
    ("NET_K", 9, None, "9 pads, more than 8"),        # (d) more than 8 pads
    ("NET_K", 2, F, "it carries zone copper"),        # (b) zone copper (2 pads: still a signal by the seed)
    ("AVDD", 4, None, "not crossed: name looks like a supply"),   # (e) the original probe
])
def test_a_rail_reached_through_a_part_is_not_crossed(rail, rail_pads, zone, reason):
    """Rulings 4 and 2.3 on the AVDD probe: the seed calls the rail a signal, but it looks like a
    rail; R5 is a shunt part (a pull-up) and the walk does not enter it (nor R6 beyond it)."""
    snap = _pull_up_board(rail_pads, zone, rail)
    assert channel.classify_nets(snap)[rail] == "signal"
    p = propose_channel(snap, driver="U1.1")
    assert p.nets == SeriesR.NETS
    assert [r.ref for r in p.series_parts] == ["R1"]
    assert [(r.ref, r.role, r.nets) for r in p.shunt_parts] == [("R5", "shunt", ("SIG_B", rail))]
    assert p.shunt_parts[0].resistance_ohm == pytest.approx(10e3, rel=REL, abs=0.0)
    assert names(p.receivers) == ["U2.1"]
    stop = [i for i in p.issues if i.kind == channel.NOT_CROSSED]
    assert len(stop) == 1 and stop[0].severity == INFO and stop[0].items == (rail, "R5")
    msg = stop[0].message
    assert rail in msg and "looks like a rail" in msg and reason in msg
    assert "add it to the channel's nets" in msg            # ruling 2.5: where the user does it
    assert channel.CHAIN not in kinds(p)


def test_a_rail_with_eight_pads_and_no_zone_is_crossed_and_the_chain_is_flagged():
    """The threshold is more than 8 pads: with 8 (no zone, no supply name, no ground/power seed)
    NET_K is walked into, and R6 on to SIG_X: a chain of 4 nets, an info issue (ruling 2.3)."""
    p = propose_channel(_pull_up_board(8, rail="NET_K"), driver="U1.1")
    assert p.nets == ("SIG_A", "SIG_B", "NET_K", "SIG_X")
    assert [r.ref for r in p.series_parts] == ["R1", "R5", "R6"]
    assert all(r.confirmed is False for r in p.series_parts)
    assert not any("NET_K" in i.items for i in p.issues if i.kind == channel.NOT_CROSSED)
    chain = [i for i in p.issues if i.kind == channel.CHAIN]
    assert len(chain) == 1 and chain[0].severity == INFO
    assert "chain of 4 nets: confirm each crossing" in chain[0].message.lower()
    assert chain[0].items == ("SIG_A", "SIG_B", "NET_K", "SIG_X")


def test_three_nets_are_not_a_chain():
    b = _series_board("R1", "33R")
    b.square_pad("U2", "2", "SIG_C", 40.0, 2.0, 0.6)
    b.square_pad("R9", "1", "SIG_B", 30.0, 2.0, 0.5, value="22R")
    b.square_pad("R9", "2", "SIG_C", 31.0, 2.0, 0.5, value="22R")
    b.track("SIG_B", F, 0.35, (30.0, 0.0), (30.0, 2.0))
    b.track("SIG_C", F, 0.35, (31.0, 2.0), (40.0, 2.0))
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert p.nets == ("SIG_A", "SIG_B", "SIG_C") and channel.CHAIN not in kinds(p)


@pytest.mark.parametrize("name", [
    "AVDD", "DVDD_1V8", "VCCIO", "VDD", "vdd", "VCC", "VEE", "VSS", "VIO", "VBAT", "VREF", "VIN",
    "PVDD", "VDDQ", "VCC_3V3", "+3V3", "3V3", "+5V", "1V8", "-12V", "+3.3V", "3V3_A", "/power/AVDD",
])
def test_names_that_look_like_a_supply(name):
    assert channel.looks_like_supply(name)


@pytest.mark.parametrize("name", [
    "SIG_A", "SDA", "CLK", "DATA0", "LED_VDD", "ADC_VIN", "VSYNC", "nRESET", "TX_P", "NET_K", "V3",
    "Net-(R1-Pad2)", "",
])
def test_names_that_do_not_look_like_a_supply(name):
    assert not channel.looks_like_supply(name)


def test_a_part_back_into_a_net_already_walked_is_never_stopped():
    """The stop rule is for crossing into new nets: R2 back into SIG_A (the start, here with 10
    pads) is in parallel with R1, not a shunt part, and SIG_A is not reported as not crossed."""
    b = _series_board("R1", "33R")
    b.square_pad("R2", "1", "SIG_A", 19.5, 2.0, 0.5, value="33R")
    b.square_pad("R2", "2", "SIG_B", 20.5, 2.0, 0.5, value="33R")
    b.track("SIG_A", F, 0.35, (19.5, 0.0), (19.5, 2.0))
    b.track("SIG_B", F, 0.35, (20.5, 2.0), (20.5, 0.0))
    for k in range(1, 8):
        b.square_pad("U1", str(k + 1), "SIG_A", 2.0 * k, 0.0, 0.3)
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert [r.ref for r in p.series_parts] == ["R1", "R2"] and p.shunt_parts == ()
    assert channel.NOT_CROSSED not in kinds(p)
    par = [i for i in p.issues if i.kind == channel.PARALLEL_PATH]
    assert len(par) == 1 and sorted(par[0].items) == ["R1", "R2"]


def test_the_stop_rule_is_stated_in_the_assumptions():
    text = " ".join(channel.ASSUMPTIONS)
    assert "more than 8 pads" in text and "zone copper" in text
    assert "pin type" in text and "power_in" in text          # rule (c): not in KiPI's board model
    assert channel.SUPPLY_NAME.pattern in text                # rule (e): the regex, stated
    assert "$teardrop" in text and "attr teardrop" in text    # ruling 2.4


def test_a_shunt_part_with_an_unparseable_value_blocks_too():
    b = _series_board()
    b.square_pad("C5", "1", "SIG_B", 40.0, 1.5, 0.5, value="NC")
    b.square_pad("C5", "2", "GND", 40.0, 2.5, 0.5, value="NC")
    b.track("SIG_B", F, 0.35, (40.0, 0.0), (40.0, 1.5))
    p = propose_channel(b.snapshot(), driver="U1.1")
    errors = [i for i in p.issues if i.severity == ERROR]
    assert [(i.kind, i.items) for i in errors] == [(channel.UNPARSEABLE_VALUE, ("C5",))]
    assert "shunt" in errors[0].message and "or enter the value" in errors[0].message
    assert "si.channels" in errors[0].message
    assert p.blocked


def test_a_two_pin_part_that_is_not_r_c_l_or_fb_stops_the_channel_at_its_pin():
    b = _series_board("D1", "BAT54")
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert p.nets == ("SIG_A",) and p.series_parts == ()
    assert names(p.receivers) == ["D1.1"]
    stop = [i for i in p.issues if i.kind == channel.STOPS_AT_PART]
    assert len(stop) == 1 and stop[0].severity == INFO and stop[0].items == ("D1",)


def test_an_r_with_one_pin_on_no_net_and_one_shorted_are_listed_not_followed():
    b = _board()
    _two_pads(b)
    b.track("N", F, 0.2, (0, 0), (20, 0))
    b.square_pad("R3", "1", "N", 10.0, 1.0, 0.5, value="10k")
    b.square_pad("R3", "2", "", 10.0, 2.0, 0.5, value="10k")
    b.square_pad("R4", "1", "N", 12.0, 0.0, 0.5, value="0R")
    b.square_pad("R4", "2", "N", 13.0, 0.0, 0.5, value="0R")
    b.track("N", F, 0.2, (10, 0), (10, 1))
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert p.nets == ("N",) and p.series_parts == () and p.shunt_parts == ()
    assert names(p.receivers) == ["U2.1"]
    assert {(i.kind, i.items) for i in p.issues if i.kind in (channel.OPEN_PART, channel.SHORTED_PART)} \
        == {(channel.OPEN_PART, ("R3",)), (channel.SHORTED_PART, ("R4",))}


# ---------------------------------------------------------------------- topology issues

def test_the_trap_is_a_broken_channel_that_blocks():
    p = propose_channel(trap_board(), driver="U1.1")
    assert COINCIDENT_XY in kinds(p, WARNING)
    broken = [i for i in p.issues if i.kind == ISLANDS]
    assert len(broken) == 1 and broken[0].severity == ERROR
    assert "U1.1" in broken[0].message and "U2.1" in broken[0].message
    assert broken[0].items == ("U1.1", "U2.1")
    assert p.blocked
    ok = propose_channel(trap_board("through"), driver="U1.1")
    assert not ok.blocked and ISLANDS not in kinds(ok)


def test_copper_not_joined_to_any_pin_is_a_warning_only():
    b = _board()
    _two_pads(b)
    b.track("N", F, 0.2, (0, 0), (20, 0))
    b.track("N", F, 0.2, (5, 3), (10, 3))              # a floating leftover, no pad
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert ISLANDS in kinds(p, WARNING) and not p.blocked


def test_pins_joined_only_by_their_zone_block_and_the_message_names_the_zone():
    """M1: U1.1 and U2.1 are joined by a zone of N alone. 0.6 does not model zone copper, so the
    channel stays blocked, but the board is not open: the message says so and names the zone."""
    b = _board()
    _two_pads(b)
    b.zone("N", F, box(-0.5, -0.5, 20.5, 0.5))
    b.zones[-1].name = "N_POUR"
    p = propose_channel(b.snapshot(), driver="U1.1")
    broken = [i for i in p.issues if i.kind == ISLANDS]
    assert len(broken) == 1 and broken[0].severity == ERROR and p.blocked
    msg = broken[0].message
    assert "(N_POUR on F.Cu)" in msg and "not modelled in 0.6" in msg and "tracks, pads or vias" in msg
    assert "broken" not in msg
    # unnamed zones are told by their layers
    b = _board()
    _two_pads(b)
    for layer in (F, B):
        b.zone("N", layer, box(-0.5, -0.5, 20.5, 0.5))
    (broken,) = [i for i in propose_channel(b.snapshot(), driver="U1.1").issues if i.kind == ISLANDS]
    assert "(on F.Cu, on B.Cu)" in broken.message


def test_a_start_net_that_looks_like_a_rail_is_a_warning():
    """M4: the start-net warning uses the whole stop rule, not only the seed."""
    p = propose_channel(_pull_up_board(4), net="AVDD")
    warn = [i for i in p.issues if i.kind == channel.START_NOT_SIGNAL]
    assert len(warn) == 1 and warn[0].severity == WARNING
    assert "name looks like a supply" in warn[0].message


def test_an_engine_board_is_accepted():
    """M11: propose_channel takes an engine Board as well as a snapshot."""
    p = propose_channel(Board(series_r_board()), driver="U1.1")
    assert p.nets == SeriesR.NETS and [r.ref for r in p.series_parts] == ["R1"]


def test_a_pin_with_an_unplated_side_left_alone_does_not_block():
    """U1.1 has copper on F.Cu and B.Cu, not plated: its B.Cu side is a piece of its own, but one
    piece holds every pin (U1.1 and U2.1), so the channel is not broken."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6, layers=(F, B), drill=0.3)
    b.pads[-1].pad_type = "npth"
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6)
    _plane(b)
    b.track("N", F, 0.2, (0, 0), (20, 0))
    p = propose_channel(b.snapshot(), driver="U1.1")
    assert ISLANDS in kinds(p, WARNING) and not p.blocked


def test_an_unplated_pad_between_two_layers_breaks_the_channel():
    """Topology's unplated-pad board: J1.1 does not join F.Cu to B.Cu, so U1.1 and U2.1 are apart."""
    b = _board()
    b.square_pad("U1", "1", "N", 0.0, 0.0, 0.6)
    b.track("N", F, 0.2, (0, 0), (10, 0))
    b.square_pad("J1", "1", "N", 10.0, 0.0, 1.6, layers=(F, B), drill=1.0)
    b.pads[-1].pad_type = "npth"
    b.track("N", B, 0.2, (10, 0), (20, 0))
    b.square_pad("U2", "1", "N", 20.0, 0.0, 0.6, layers=(B,))
    p = propose_channel(b.snapshot(), driver="U1.1")
    broken = [i for i in p.issues if i.kind == ISLANDS]
    assert len(broken) == 1 and broken[0].severity == ERROR and p.blocked
    assert set(broken[0].items) == {"U1.1", "J1.1", "U2.1"}


# ---------------------------------------------------------------------- reference nets (A9)

def test_reference_nets_are_seeded_per_layer_and_unconfirmed():
    """layer_change: GND planes on In1.Cu and In2.Cu under the whole channel (40 mm of
    centre-lines), and a GND stitching via 1.5 mm beside the layer change: its pads put GND within
    the default window (30 x 0.2 = 6 mm) of the channel on F.Cu and B.Cu too, over
    |x - 20| <= sqrt(6.3^2 - 1.5^2) (12.24 mm in all)."""
    p = propose_channel(layer_change_board(), driver="U1.1")
    by_layer = {r.layer: [(n.net, n.kind) for n in r.nets] for r in p.references}
    assert list(by_layer) == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert all(v == [("GND", "ground")] for v in by_layer.values())
    overlap = {r.layer: r.nets[0].overlap_length_mm for r in p.references}
    assert overlap["In1.Cu"] == pytest.approx(40.0, rel=1e-9, abs=0.0) == overlap["In2.Cu"]
    assert 12.2 < overlap["F.Cu"] < 2 * (6.3 ** 2 - 1.5 ** 2) ** 0.5 and overlap["B.Cu"] == overlap["F.Cu"]
    assert [r.layer_id for r in p.references] == [F, IN1, IN2, B]
    assert all(n.confirmed is False for r in p.references for n in r.nets)
    assert p.reference_nets == ("GND",)
    assert channel.NO_REFERENCE not in kinds(p)
    assert p.reference_window_mm == 6.0                # fix round 1 (I1): 30 x h_near, as task 1.4


def test_the_default_window_is_the_widest_over_the_channel_layers():
    """I1: the default is the largest default_window_mm (engine/si/stackup) over the layers the
    channel's copper is on. F.Cu | 0.1 | In1.Cu | 0.3 | In2.Cu | 0.3 | B.Cu: a channel on F.Cu only
    gets 30 x 0.1 = 3 mm; one through a through via (copper on every layer) 30 x 0.3 = 9 mm."""
    stack = four_layer_stackup(copper=(OZ1,) * 4, diel=(0.1, 0.3, 0.3))
    on_f = dataclasses.replace(series_r_board(), stackup=stack)
    assert propose_channel(on_f, driver="U1.1").reference_window_mm == 3.0
    through = dataclasses.replace(layer_change_board(), stackup=stack)
    assert propose_channel(through, driver="U1.1").reference_window_mm == 9.0
    assert propose_channel(through, driver="U1.1", window_mm=2.5).reference_window_mm == 2.5
    text = " ".join(channel.ASSUMPTIONS)
    assert "default_window_mm" in text and "largest" in text and "never fewer" in text


def test_without_a_dielectric_next_to_the_channel_the_window_must_be_given():
    """A board with F.Cu alone has no h_near: no default window, so the user gives one."""
    snap = series_r_board()
    alone = [c for c in snap.stackup.copper if c.id == F]
    one = dataclasses.replace(snap, stackup=dataclasses.replace(snap.stackup, copper=alone))
    with pytest.raises(ChannelError, match="give window_mm"):
        propose_channel(one, driver="U1.1")
    assert propose_channel(one, driver="U1.1", window_mm=2.0).reference_window_mm == 2.0


def test_reference_nets_are_only_those_within_the_window_of_the_channel():
    """Ruling 5: per layer, only ground/power copper within window_mm (default 6 mm here) of the
    channel's copper in plan view. The channel: centre-lines y = 0, x 0..19.5 and 20.5..40 (39 mm)."""
    b = _series_board()                                     # GND plane on In1.Cu, under it all
    b.zone("GND", IN2, box(-5.0, 7.0, 45.0, 12.0))          # 7 mm from the centre-line: 6.825 from copper
    b.zone("+3V3", B, box(-5.0, 2.0, 45.0, 10.0))           # 2 mm: within
    p = propose_channel(b.snapshot(), driver="U1.1")
    by_layer = {r.layer: [n.net for n in r.nets] for r in p.references}
    assert by_layer == {"F.Cu": [], "In1.Cu": ["GND"], "In2.Cu": [], "B.Cu": ["+3V3"]}
    (b_ref,) = [r for r in p.references if r.layer == "B.Cu"][0].nets
    assert b_ref.overlap_length_mm == pytest.approx(39.0, rel=1e-9, abs=0.0)
    assert b_ref.kind == "power" and b_ref.confirmed is False
    # ruling 5: a layer with no candidate is an info entry
    none = [i for i in p.issues if i.kind == channel.NO_REFERENCE]
    assert [(i.severity, i.layer_id) for i in none] == [(INFO, F), (INFO, IN2)]
    narrow = propose_channel(b.snapshot(), driver="U1.1", window_mm=1.0)
    assert {r.layer: [n.net for n in r.nets] for r in narrow.references}["B.Cu"] == []
    assert narrow.reference_window_mm == 1.0


def test_reference_nets_are_ordered_by_overlapping_length():
    """+3V3 (zone x -5..26) lies within 3 mm of 19.5 + 8.5 = 28 mm of the centre-lines, GND (zone
    x 30..45) of x 27..40 = 13 mm: +3V3 first, though GND is ground."""
    b = _series_board()
    b.zone("+3V3", IN2, box(-5.0, -5.0, 26.0, 5.0))
    b.zone("GND", IN2, box(30.0, -5.0, 45.0, 5.0))
    p = propose_channel(b.snapshot(), driver="U1.1", window_mm=3.0)
    refs = [r for r in p.references if r.layer == "In2.Cu"][0].nets
    assert [n.net for n in refs] == ["+3V3", "GND"]
    assert [n.overlap_length_mm for n in refs] == [pytest.approx(28.0, rel=1e-9, abs=0.0),
                                                   pytest.approx(13.0, rel=1e-9, abs=0.0)]


def test_ground_copper_beside_the_line_on_its_layer_is_a_candidate():
    """Ruling 5: zones and other copper. A GND track 1 mm beside the line on F.Cu."""
    b = _series_board()
    b.track("GND", F, 0.2, (0.0, 1.0), (10.0, 1.0))
    p = propose_channel(b.snapshot(), driver="U1.1", window_mm=3.0)
    f_refs = [r for r in p.references if r.layer == "F.Cu"][0].nets
    assert [n.net for n in f_refs] == ["GND"] and 12.0 < f_refs[0].overlap_length_mm < 13.5
    assert F not in [i.layer_id for i in p.issues if i.kind == channel.NO_REFERENCE]


def test_power_planes_are_proposed_and_signal_zones_are_listed_not_proposed():
    b = _series_board()
    _plane(b, IN2, "+3V3")
    _plane(b, B, "SHIELD")
    p = propose_channel(b.snapshot(), driver="U1.1")
    by_layer = {r.layer: [(n.net, n.kind) for n in r.nets] for r in p.references}
    assert by_layer["In1.Cu"] == [("GND", "ground")]
    assert by_layer["In2.Cu"] == [("+3V3", "power")]
    assert by_layer["B.Cu"] == []
    info = [i for i in p.issues if i.kind == channel.ZONE_NOT_PROPOSED]
    assert len(info) == 1 and info[0].severity == INFO and "SHIELD" in info[0].message


# ---------------------------------------------------------------------- teardrops (ruling 2.4)

def test_teardrop_zones_are_left_out_everywhere():
    """KiCad writes teardrops as zones named $teardrop...$. SIG_B has 4 pads and a teardrop at U2.1,
    so KiPI's classify_nets seeds it as power from the raw board; the proposal seeds from the board
    without teardrops: SIG_B is crossed, and a +3V3 teardrop beside the line is no reference."""
    b = _series_board()
    for k in (2, 3):
        b.square_pad("U2", str(k), "SIG_B", 40.0, -2.0 * k, 0.6)
    b.zone("SIG_B", F, box(39.0, -0.4, 39.8, 0.4))
    b.zones[-1].name = "$teardrop_padvia$"
    b.zone("+3V3", B, box(10.0, 1.0, 12.0, 2.0))
    b.zones[-1].name = "$teardrop_track$"
    snap = b.snapshot()
    assert channel.classify_nets(snap)["SIG_B"] == "power"        # the raw seed is fooled
    p = propose_channel(snap, driver="U1.1")
    assert p.nets == SeriesR.NETS and [r.ref for r in p.series_parts] == ["R1"]
    assert channel.NOT_CROSSED not in kinds(p) and channel.ZONE_NOT_PROPOSED not in kinds(p)
    assert {r.layer: [n.net for n in r.nets] for r in p.references}["B.Cu"] == []
    assert channel.START_NOT_SIGNAL not in kinds(propose_channel(snap, net="SIG_B"))


# ---------------------------------------------------------------------- input errors

@pytest.mark.parametrize("kw, words", [
    ({}, "net or a driver"),
    ({"net": "SIG_A", "driver": "U1.1"}, "net or a driver"),
    ({"net": "NOPE"}, "NOPE"),
    ({"driver": "U9.1"}, "U9.1"),
    ({"driver": "U1"}, "REF.PIN"),
    ({"driver": "U1.1", "window_mm": 0.0}, "reference window"),
    ({"driver": "U1.1", "window_mm": -1.0}, "reference window"),
    ({"driver": "R1.1"}, "pick the pin of the device that drives the channel, not a pin of R1"),
])
def test_bad_input_is_an_error(kw, words):
    with pytest.raises(ChannelError, match=words):
        propose_channel(series_r_board(), **kw)


# ---------------------------------------------------------------------- Step C fix wave (part S)

def _line_over(line_layer, planes, pour_gap_mm=None, width=0.35):
    """U1.1 (0, 0) -> a SIG track on ``line_layer`` -> U2.1 (40, 0), the pads on that layer; ``planes``:
    {layer id: net} of planes under the whole line; ``pour_gap_mm``: a SHLD pour on the line's layer
    beside it, that far from the track's edge."""
    b = SyntheticBoard("line_over", si_stackup())
    b.square_pad("U1", "1", "SIG", 0, 0, 0.6, layers=(line_layer,), value="DRIVER")
    b.square_pad("U2", "1", "SIG", 40, 0, 0.6, layers=(line_layer,), value="RECEIVER")
    b.track("SIG", line_layer, width, (0, 0), (40, 0))
    for layer, net in planes.items():
        b.zone(net, layer, box(-5, -5, 45, 5))
    if pour_gap_mm is not None:
        y = width / 2 + pour_gap_mm
        b.zone("SHLD", line_layer, box(-5, y, 45, y + 3))
    return b.snapshot()


COVERS = [  # (line layer, planes, pour gap) -> covers {(layer, net, line layer): mm}
    (F, {IN1: "SHLD", IN2: "GND"}, None, {("In1.Cu", "SHLD", "F.Cu"): 40.0}),
    (IN2, {IN1: "SHLD", B: "GND"}, None,
     {("In1.Cu", "SHLD", "In2.Cu"): 40.0, ("B.Cu", "GND", "In2.Cu"): 40.0}),
    (IN2, {IN1: "GND", B: "VCC"}, None,
     {("In1.Cu", "GND", "In2.Cu"): 40.0, ("B.Cu", "VCC", "In2.Cu"): 40.0}),
    (F, {IN1: "GND", IN2: "SHLD"}, None, {("In1.Cu", "GND", "F.Cu"): 40.0}),      # In2.Cu: not next to F.Cu
    (F, {IN1: "GND", B: "SHLD"}, None, {("In1.Cu", "GND", "F.Cu"): 40.0}),
    (F, {IN1: "GND"}, 0.3, {("In1.Cu", "GND", "F.Cu"): 40.0}),                     # coplanar: never
]


@pytest.mark.parametrize("line,planes,gap,expected", COVERS)
def test_the_proposal_measures_other_copper_under_the_line_on_the_next_copper_layers(line, planes, gap,
                                                                                      expected):
    """FS-1: ``covers`` gives, per copper layer next to a layer the channel's tracks are on (stackup
    order: In2.Cu's next layers are In1.Cu and B.Cu), the length of those tracks' centre-lines over each
    other net's copper there, seen from above; the line's own layer and layers further away (behind
    these planes, which cover the whole line) are not in it. The proposal's references and overlaps
    are unchanged."""
    prop = propose_channel(_line_over(line, planes, gap), driver="U1.1")
    got = {(a, n, lay): mm for a, n, lay, mm in prop.covers}
    assert got.keys() == expected.keys()
    for k, mm in expected.items():
        assert got[k] == pytest.approx(mm, rel=1e-9, abs=0.0)
    assert {(lay, n) for lay, n, _ in prop.overlaps} >= {(a, n) for a, n, _ in got}


GAP = (15.0, 25.0)          # x span of the gap cut across the line in the plane next to it (mm)


def _line_over_gap(near_net, far_layer, far_net):
    """U1.1 (0, 0) -> a SIG track on F.Cu -> U2.1 (40, 0); In1.Cu: a ``near_net`` plane under the line
    with a gap across it at x in :data:`GAP`; ``far_layer``: a ``far_net`` plane under the whole line."""
    b = SyntheticBoard("line_over_gap", si_stackup())
    b.square_pad("U1", "1", "SIG", 0, 0, 0.6, value="DRIVER")
    b.square_pad("U2", "1", "SIG", 40, 0, 0.6, value="RECEIVER")
    b.track("SIG", F, 0.35, (0, 0), (40, 0))
    b.zone(near_net, IN1, box(-5, -5, 45, 5).difference(box(GAP[0], -5, GAP[1], 5)))
    b.zone(far_net, far_layer, box(-5, -5, 45, 5))
    return b.snapshot()


@pytest.mark.parametrize("far_layer", [IN2, B], ids=["In2.Cu", "B.Cu"])
def test_copper_beyond_a_gap_in_the_next_layer_covers_the_line_there(far_layer):
    """FS-1 gap (Step D coordinator note): on each side of the line's layer, the copper under each stretch
    of the line is that of the FIRST copper layer in stackup order with copper under it: a gap in the
    In1.Cu plane exposes the far plane under that stretch (a plane on In2.Cu or B.Cu acts as the
    reference there), while the rest of the line, shielded by In1.Cu, is not over it."""
    name = {IN2: "In2.Cu", B: "B.Cu"}[far_layer]
    prop = propose_channel(_line_over_gap("GND", far_layer, "SHLD"), driver="U1.1")
    got = {(a, n, lay): mm for a, n, lay, mm in prop.covers}
    gap = GAP[1] - GAP[0]
    assert got.keys() == {("In1.Cu", "GND", "F.Cu"), (name, "SHLD", "F.Cu")}
    assert got[("In1.Cu", "GND", "F.Cu")] == pytest.approx(40.0 - gap, rel=1e-9, abs=0.0)
    where = dict(zip(((a, n, lay) for a, n, lay, _ in prop.covers), prop.cover_lines, strict=True))
    assert [sorted(p) for p in where[(name, "SHLD", "F.Cu")]] == [[(GAP[0], 0.0), (GAP[1], 0.0)]]
    assert len(where[("In1.Cu", "GND", "F.Cu")]) == 2
    assert got[(name, "SHLD", "F.Cu")] == pytest.approx(gap, rel=1e-9, abs=0.0)


def test_copper_on_a_nearer_layer_shields_every_layer_beyond_it():
    """FS-1 gap: In1.Cu holds GND under the first part of the line and SHLD under the rest; In2.Cu's
    plane lies under the whole line but is under no stretch In1.Cu does not cover: not in covers."""
    b = SyntheticBoard("line_shielded", si_stackup())
    b.square_pad("U1", "1", "SIG", 0, 0, 0.6, value="DRIVER")
    b.square_pad("U2", "1", "SIG", 40, 0, 0.6, value="RECEIVER")
    b.track("SIG", F, 0.35, (0, 0), (40, 0))
    b.zone("GND", IN1, box(-5, -5, 20, 5))
    b.zone("SHLD", IN1, box(20.5, -5, 45, 5))
    b.zone("VCC", IN2, box(-5, -5, 45, 5))
    got = {(a, n, lay): mm for a, n, lay, mm in propose_channel(b.snapshot(), driver="U1.1").covers}
    assert got.keys() == {("In1.Cu", "GND", "F.Cu"), ("In1.Cu", "SHLD", "F.Cu"), ("In2.Cu", "VCC", "F.Cu")}
    assert got[("In1.Cu", "GND", "F.Cu")] == pytest.approx(20.0, rel=1e-9, abs=0.0)
    assert got[("In1.Cu", "SHLD", "F.Cu")] == pytest.approx(19.5, rel=1e-9, abs=0.0)
    assert got[("In2.Cu", "VCC", "F.Cu")] == pytest.approx(0.5, rel=1e-9, abs=0.0)     # the 0.5 mm split only
