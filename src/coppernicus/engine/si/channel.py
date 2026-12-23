"""The SI channel proposal: from a signal net, or a driver pin, the channel shown for the user to confirm.

What it is
    A channel is the copper a driver's edge travels on: one net, or several nets joined in series
    by 2-pin R, C, L or FB parts (a series termination, an AC-coupling capacitor). Coppernicus
    PROPOSES it (design spec D10: "pick a signal net or click the driver pad; Coppernicus proposes
    the channel through series parts, Values to confirm, ambiguities listed"); the user confirms it
    before any extraction. Nothing in a proposal is confirmed: every part value, pin and reference
    net carries ``confirmed = False`` (spec D7, D15, A9 "Reference copper"). Each net's copper is
    the layer-aware graph of :mod:`.topology`.

Rules (each also returned in ``assumptions``)
    Parts. A footprint is an R, C, L or FB by its reference (``R<n>``, ``C<n>``, ``L<n>``,
    ``FB<n>``: KiCad's convention, as KiPI's ``is_capacitor_ref``/``is_inductor_ref`` read it), and
    2-pin when its numbered pads carry exactly two pin numbers, each on one net. Such a part with a
    pin on a channel net is, by the other pin's net: no net: an open part; the same net: a shorted
    part (both listed as warnings, not walked into); a net that looks like a RAIL: a SHUNT part (a
    termination, a pull-up, a decoupling part), listed, and the net is NOT CROSSED (an info issue
    naming it and why); any other net: a SERIES part, and the walk goes on into that net. A net
    looks like a rail (coordinator's stop rule) when KiPI's ``classify_nets`` (the seed, a name
    heuristic) calls it ground or power, when its name looks like a supply (:data:`SUPPLY_NAME`),
    when it carries zone copper, or when it holds more than 8 pads. A pad's pin type (power_in /
    power_out) would be one more sign, but KiPI's board model does not carry pin types. A channel
    of more than 3 nets is an info issue (confirm each crossing). A 2-pin part of another kind
    bridging two nets that are not rails (a diode, a jumper) stops the channel at its pin (an info
    issue). Every other pin on a channel net (ICs, connectors, test points, the stopping parts) is
    an ENDPOINT: the board gives no pin directions, so each is a candidate driver or receiver.
    Teardrops. KiCad writes teardrops as zones (name ``$teardrop...$``, attr teardrop); KiPI's
    zone carries no attributes, so they are told by the name and left out of everything here:
    the seed is computed on the board without them (a signal with teardrops is not seeded as
    power), and they count for neither the stop rule, nor the reference nets, nor the loops.
    Values (D7). Only the footprint's Value field is read, by KiPI's public ``parse_resistance``,
    ``parse_capacitance`` and ``parse_inductance``, and only when the unit is written (the pattern
    of ``engine/kicad_fields.value_farads``): a resistance with a multiplier letter, R, Ω or ohm
    ("33R", "4k7", "22 Ω", "R10", "2R2": R as the decimal mark); a capacitance with a prefix or F
    ("10p", "100nF", "4n7"); an inductance with a prefix or H ("10nH", "2u2"), not the R of a power
    inductor's code ("2R2" is µH only by convention). A bare number ("33", "0", "0.1") leaves the
    unit to a guess. Any other Value of a series or shunt part is an ERROR that blocks the channel,
    names the part and its role and says how to fix it (write the unit, or enter the value in the
    channel's series_parts, the project's si.channels). A ferrite bead's Value is an impedance at
    one frequency ("600R@100MHz"), not a lumped value: it is never parsed, and a bead on the
    channel is an ERROR until the user enters the value to use there.
    The walk goes on through a blocked part, so the rest of the channel is shown.
    Driver and receivers (D15: one driver per channel in 0.6). From a pin: that pin is the
    proposed driver and every other endpoint a proposed receiver. From a net: every endpoint is a
    candidate driver; more than one is an AMBIGUITY listing them (nothing is chosen), and the
    receivers wait for the choice. Neither is ever confirmed by the proposal.
    Parallel paths. Series parts that close a cycle of nets (two in parallel between the same
    nets, or a ring) are an ambiguity naming them. Each net's loops (the cycles of its graph) are
    classified per biconnected block of the graph (the maximal pieces in which every two edges lie
    on a common cycle; found by depth-first search, Hopcroft and Tarjan, "Algorithm 447: efficient
    algorithms for graph manipulation", Comm. ACM 16(6), 1973), which does not depend on the order
    the copper is drawn in. A block is a GENUINE loop, two distinct routes and an ambiguity
    (coordinator's amended ruling), when (i) its copper on one layer alone (each track or arc
    piece at half its width, and the copper of the pads and vias on it there) leaves a hole that
    the net's graph copper (tracks, pads, vias; not zones) on that layer does not fill, at least
    2 µm across (:data:`LOOP_MIN_HOLE_MM`: 1 µm eroded away from each side leaves nothing), or
    (ii) it joins layers through vias or plated pads and two or more layers each carry its track
    or arc copper outside the copper of those joining items, at least 2 µm across too (routed
    lines in parallel, e.g. a route duplicated on F.Cu and B.Cu). Otherwise it is
    REDUNDANT COPPER (info, not an ambiguity), copper on copper: collinear tracks lying on each
    other, a hairpin whose arms overlap, two vias drilled on one spot or inside one pad on each
    side. Copper outlines: pieces and vias are buffered as polygons circumscribing their
    exact round ends and arcs, so they hold the exact copper (over by 0.12 % of the half width,
    plus under 2e-5 of an arc's radius); a pad is its polygon with holes filled.
    Reference nets (A9). Per copper layer of the stackup, top to bottom: the nets
    ``classify_nets`` calls ground or power whose copper on that layer (filled zones, tracks,
    pads, vias) lies within ``window_mm`` of the channel's copper seen from above, the
    channel's own nets excluded, ordered by overlapping length (the length of the channel's
    centre-lines within ``window_mm`` of that copper); a seed only, never used before the user
    confirms it. A layer with none is an info issue. Zones of nets the seed calls signals within
    the window are listed in an info issue, not proposed. The default ``window_mm`` is the largest
    :func:`~coppernicus.engine.si.stackup.default_window_mm` (30 x h_near, the sections' coupling
    window, task 1.4) over the layers the channel's copper is on: the widest window proposes more
    candidates, never fewer. Which copper lies under which part of the line is for the sections.
    Copper under the line (:attr:`ChannelProposal.covers`, for the caller's checks; owner ruling
    FS-1 of the Step C fix wave, completed by the Step D coordinator's note): from each copper layer
    the channel's tracks are on, on each side (above, below) in the stackup's order, the length of
    those tracks' centre-lines lying over each other net's copper on the FIRST copper layer that
    has copper under that stretch, seen from above (more than ``TOLERANCE_MM``, the topology's
    contact band): the layers are walked outward and a stretch covered on a nearer layer is
    shielded from the layers beyond it (a gap in the next layer's plane exposes the copper behind
    it). Such copper acts as a reference for that stretch (the extraction holds every conductor not
    the line's at 0 V). The copper measured (and shielding) is the reference search's: every other
    net's filled zones, and the tracks, pads and vias of the ground/power nets and of
    ``measure_nets``; another signal net's tracks and pads are not (a crossing signal is a
    neighbour, its coupling crosstalk). Copper on the line's own layer (coplanar) and copper behind
    a nearer layer's copper are not in it. The line's pads and vias are not the line.
    Topology issues of each channel net are passed on, the net named: as warnings, except
    ``zero_length`` (info), ``loop`` (classified above) and ``islands``: an ERROR when no one
    piece of the net's copper holds all its pins (the channel is broken), else a warning (copper
    joined to no pin, or a pin with copper in two pieces, e.g. an unplated pad's other side).
"""

from __future__ import annotations

import math
import re
from collections import Counter, deque
from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional, Sequence, Tuple, Union

import shapely
from kipi.core.geometry.arcs import arc_points
from kipi.core.geometry.copper import poly_to_shapely
from kipi.core.model.board import BoardSnapshot, Footprint, Pad
from kipi.core.model.nets import classify_nets
from kipi.core.model.parts import parse_inductance, parse_resistance
from shapely.geometry import LineString, Point, Polygon

from coppernicus.engine.board import Board, EngineError
from coppernicus.engine.kicad_fields import value_farads
from coppernicus.engine.si.stackup import DEFAULT_WINDOW_H_FACTOR, default_window_mm
from coppernicus.engine.si.topology import (
    BARREL_KINDS,
    ISLANDS,
    LOOP,
    PAD,
    TOLERANCE_MM,
    TRACK_KINDS,
    VIA,
    ZERO_LENGTH,
    Edge,
    NetGraph,
    board_tracks,
    net_graph,
)

# Severities: an error blocks the channel; an ambiguity is the user's to resolve; the rest inform.
ERROR, AMBIGUITY, WARNING, INFO = "error", "ambiguity", "warning", "info"
SEVERITIES = (ERROR, AMBIGUITY, WARNING, INFO)

# Issue kinds of the proposal (the topology's own kinds are passed on with theirs)
UNPARSEABLE_VALUE = "unparseable_value"
PARALLEL_PATH = "parallel_path"
REDUNDANT_COPPER = "redundant_copper"
DRIVERS = "drivers"
NO_RECEIVER = "no_receiver"
OPEN_PART = "open_part"
SHORTED_PART = "shorted_part"
STOPS_AT_PART = "stops_at_part"
DUPLICATE_REFERENCE = "duplicate_reference"
ZONE_NOT_PROPOSED = "zone_not_proposed"
START_NOT_SIGNAL = "start_not_signal"
BEAD_VALUE = "bead_value"                  # a ferrite bead: its value is the user's to enter
NOT_CROSSED = "not_crossed"                # a net that looks like a rail, not walked into
NO_REFERENCE = "no_reference"              # a layer with no reference net within the window
CHAIN = "chain"                            # a channel through more than CHAIN_NETS nets

RAIL_PAD_LIMIT = 8                         # a net with more pads than this looks like a rail
CHAIN_NETS = 3                             # more nets than this: confirm each crossing (info)
# A name that looks like a supply (stop rule e), case-insensitive, on the name's last /-segment:
# VCC, VDD, VEE, VSS, VIO, VBAT, VREF, VIN with an optional A/D/P (and sign) before and any
# suffix after (AVDD, DVDD_1V8, VCCIO); or a voltage (+3V3, 3V3, +5V, 1V8, -12V, +3.3V, 3V3_A).
SUPPLY_NAME = re.compile(r"^(?:[+\-]?[ADP]?V(?:CC|DD|EE|SS|IO|BAT|REF|IN)\w*"
                         r"|[+\-]?\d+(?:[.,]\d+)?V\d*(?:[_.\-]\w*)?)$", re.IGNORECASE)
LOOP_MIN_HOLE_MM = 2e-3                    # a loop's hole (or routed sliver) this wide or more counts

# Part kinds and roles
RESISTOR, CAPACITOR, INDUCTOR, FERRITE_BEAD = "resistor", "capacitor", "inductor", "ferrite_bead"
SERIES, SHUNT, ACROSS = "series", "shunt", "across"
_OPEN, _SHORTED = "open", "shorted"                 # listed as issues, not parts of the proposal
_ROLE_WORDS = {SERIES: "a series part", SHUNT: "a shunt part", ACROSS: "a part across the pair",
               _OPEN: "a part with one pin on no net",
               _SHORTED: "a part shorted by the copper"}
GROUND, POWER = "ground", "power"                   # classify_nets' classes of reference nets

_KIND_OF_REF = ((re.compile(r"^FB\d"), FERRITE_BEAD), (re.compile(r"^R\d"), RESISTOR),
                (re.compile(r"^C\d"), CAPACITOR), (re.compile(r"^L\d"), INDUCTOR))

# The unit written, where KiPI's own patterns end a value (kipi/core/model/parts.py): a resistance's
# multiplier letter or R (RKM "4k7", "33R", "R10"), Ω or ohm; an inductance's prefix or H (not R).
_RES_UNIT = re.compile(r"^\s*\d*\.?\d*\s*(?:[RrEmuµkKMG]\d*\s*(?:Ω|(?i:ohms?)|R)?|Ω|(?i:ohms?))"
                       r"(?=$|[\s,;/_(])")
_IND_UNIT = re.compile(r"^\s*\d*\.?\d*\s*(?:[pnuµμm]\d*\s*[Hh]?|[Hh])(?=$|[\s,;/_(])")

_EXAMPLES = {RESISTOR: "0R / 33R / 4k7 / 22 Ω", CAPACITOR: "100n / 10pF / 4n7",
             INDUCTOR: "10nH / 2u2 / 2.2uH; '2R2' leaves the unit to a convention"}
_TEARDROP = "$teardrop"                     # KiCad writes teardrops as zones named $teardrop...$

# Outlines circumscribing the exact copper: round ends and vias as 4 * _QUAD_SEGS-gons whose sides
# touch the exact circle, arcs in chords of at most _ARC_STEP_RAD (their sagitta added).
_QUAD_SEGS = 16
_CIRCUMSCRIBE = 1.0 / math.cos(math.pi / (4 * _QUAD_SEGS))
_ARC_STEP_RAD = math.pi / 256

XY = Tuple[float, float]


class ChannelError(EngineError):
    """A channel that cannot be proposed from what was given: no such net or pin, both or neither."""


@dataclass(frozen=True)
class Pin:
    """A pin on the channel: an endpoint, the driver, a candidate driver or a receiver."""
    ref: str
    pin: str
    net: str
    x_mm: float
    y_mm: float
    confirmed: bool = False         # never True in a proposal: the user confirms

    @property
    def name(self) -> str:
        return f"{self.ref}.{self.pin}"


@dataclass(frozen=True)
class Part:
    """A 2-pin R, C, L or FB on the channel: in series between two nets, or shunt to a reference."""
    ref: str
    kind: str                       # "resistor" | "capacitor" | "inductor" | "ferrite_bead"
    role: str                       # "series" | "shunt" | "across" (to a pair's other line)
    from_value: str                 # the footprint's Value, as on the board
    pins: Tuple[str, str]           # its two pin numbers
    nets: Tuple[str, str]           # their nets, in that order (a shunt: the channel's first)
    resistance_ohm: Optional[float] = None      # the one its kind reads; None when unparseable
    capacitance_f: Optional[float] = None
    inductance_h: Optional[float] = None
    confirmed: bool = False         # never True in a proposal (D7: shown, then confirmed)


@dataclass(frozen=True)
class ReferenceNet:
    net: str
    kind: str                       # the seed's class (classify_nets): "ground" | "power"
    overlap_length_mm: float        # the channel's centre-lines within the window of its copper
    confirmed: bool = False         # never True in a proposal (A9)


@dataclass(frozen=True)
class LayerReferences:
    """The reference nets proposed on one copper layer: ground/power copper there within the
    window of the channel's copper, seen from above; the longest overlap first."""
    layer: str
    layer_id: int
    nets: Tuple[ReferenceNet, ...]


@dataclass(frozen=True)
class ChannelIssue:
    kind: str
    severity: str                   # "error" (blocks) | "ambiguity" | "warning" | "info"
    message: str
    net: str = ""                   # the channel net it is on, if one
    items: Tuple[str, ...] = ()     # the parts, pins, tracks, vias or pads it names
    layer_id: Optional[int] = None
    x_mm: Optional[float] = None
    y_mm: Optional[float] = None


@dataclass
class ChannelProposal:
    """The channel proposed from ``start`` (a net, or the driver pin "REF.PIN"). Plain data."""
    start: str
    nets: Tuple[str, ...]                       # from the start's net, in the order walked
    series_parts: Tuple[Part, ...]
    shunt_parts: Tuple[Part, ...]
    endpoints: Tuple[Pin, ...]                  # every pin on the channel that is not a part's
    driver: Optional[Pin]                       # the given pin, or the only candidate; else None
    driver_candidates: Tuple[Pin, ...]
    receivers: Tuple[Pin, ...]                  # the endpoints but the driver (none until it is known)
    references: Tuple[LayerReferences, ...]     # per copper layer, top to bottom
    issues: Tuple[ChannelIssue, ...]            # errors first, then ambiguities, warnings, info
    assumptions: Tuple[str, ...]
    reference_window_mm: float                           # the window the references were found in
    graphs: Tuple[NetGraph, ...] = field(default=())     # each net's graph, as ``nets``
    # (layer name, net, overlap_length_mm) of every other net's copper within the window, whatever
    # the seed calls the net: every net's zones, and the tracks, pads and vias of the ground/power
    # nets and of ``propose_channel``'s ``measure_nets`` (0 mm: copper in the window, but within
    # window_mm of none of the channel's track centre-lines). For the caller's checks; the
    # proposal's ``references`` stay the ground/power seed.
    overlaps: Tuple[Tuple[str, str, float], ...] = ()
    # (layer name, net, line layer name, covered_length_mm): the length of the channel's track
    # centre-lines on ``line layer`` lying over that net's copper on ``layer``, the first copper layer
    # above or below it with copper under that stretch, seen from above (module docstring, "Copper
    # under the line"); the same copper as ``overlaps``. For the caller's checks.
    covers: Tuple[Tuple[str, str, str, float], ...] = ()
    # per entry of ``covers``: where, as the points of each stretch of centre-line (mm, seen from above)
    cover_lines: Tuple[Tuple[Tuple[XY, ...], ...], ...] = field(default=(), repr=False, compare=False)
    # the parts of ``propose_channel``'s ``across_parts`` on the channel's nets (role "across"), the channel's
    # pin and net first
    across_parts: Tuple[Part, ...] = ()

    @property
    def blocked(self) -> bool:
        """An error blocks the channel until it is fixed (an unparseable Value, broken copper)."""
        return any(i.severity == ERROR for i in self.issues)

    @property
    def ambiguous(self) -> bool:
        """The user has to resolve something (several candidate drivers, a parallel path)."""
        return any(i.severity == AMBIGUITY for i in self.issues)

    @property
    def reference_nets(self) -> Tuple[str, ...]:
        """Every net proposed as a reference, on any layer, sorted."""
        return tuple(sorted({n.net for r in self.references for n in r.nets}))


ASSUMPTIONS = (
    "Parts: an R, C, L or FB is told by its reference (R<n>, C<n>, L<n>, FB<n>); it is 2-pin when "
    "its numbered pads carry exactly two pin numbers, each on one net.",
    "Series or shunt (coordinator's stop rule): a 2-pin R, C, L or FB is never crossed into a net "
    "that looks like a rail: one KiPI's classify_nets (a name heuristic) calls ground or power, one "
    f"whose name looks like a supply ({SUPPLY_NAME.pattern}, case-insensitive, on the name's last "
    f"/-segment), one carrying zone copper, or one holding more than {RAIL_PAD_LIMIT} pads; that "
    "part is a shunt part and the net is not crossed (an info issue). A pad's pin type (power_in / "
    "power_out) would be one more sign, but KiPI's board model carries no pin types. Into any other "
    "net the part is a series part and the channel goes on; a channel of more than "
    f"{CHAIN_NETS} nets is an info issue (confirm each crossing). Every other pin on a channel net "
    "is an endpoint, a candidate driver or receiver: the board gives no pin directions. A 2-pin "
    "part of another kind (not R, C, L or FB) between two nets that are not rails stops the "
    "channel at its pin (an info issue).",
    "Teardrops, as written by KiCad (name $teardrop…$ / attr teardrop), are left out of everything "
    "here: the seed (classify_nets) is computed on the board without them, and they count for "
    "neither the stop rule, nor the reference nets, nor the loops. KiPI's zones carry no "
    "attributes, so they are told by the name.",
    "Values (D7): only the footprint's Value is read (KiPI's parse_resistance, parse_capacitance, "
    "parse_inductance), and only with its unit written: a resistance with a multiplier letter, R "
    "(also as the decimal mark, '2R2'), Ω or ohm; a capacitance with a prefix or F; an inductance "
    "with a prefix or H (not the R of '2R2'). Any other Value of a series or shunt part blocks the "
    "channel until its unit is written or its value entered (in the channel's series_parts, the "
    "project's si.channels). A ferrite bead's Value is an impedance at one frequency, not a lumped "
    "value: never parsed; a bead blocks the channel until the user enters the value to use.",
    "Driver (D15): one per channel. From a pin, that pin is proposed; from a net, every endpoint is "
    "a candidate and none is chosen. Driver, receivers, part values and reference nets are all "
    "unconfirmed until the user confirms them.",
    "Loops, per biconnected block of a net's graph (coordinator's amended ruling): a parallel path "
    "(two distinct routes, an ambiguity) when (i) the block's copper on one layer alone (pieces at "
    "half their width, pads' and vias' copper, outlines circumscribing the exact copper) leaves a "
    f"hole at least {LOOP_MIN_HOLE_MM * 1e3:g} µm across that the net's graph copper (tracks, pads, "
    "vias; not zones) on that layer does not fill, or (ii) it joins layers through vias or plated "
    "pads and two or more layers each carry its track or arc copper outside the copper of those "
    f"joining items, at least {LOOP_MIN_HOLE_MM * 1e3:g} µm across (e.g. a route duplicated on "
    "F.Cu and B.Cu); otherwise redundant copper (copper on copper, not an ambiguity). Series parts "
    "closing a cycle of nets are a parallel path too.",
    "Reference nets (A9): per copper layer, the nets classify_nets calls ground or power whose "
    "copper there (filled zones, tracks, pads, vias; a zone saved unfilled has no copper here) "
    "lies within window_mm of the channel's copper seen from above, the channel's own nets "
    "excluded, ordered by the length of the channel's centre-lines within window_mm of that "
    "copper; a seed for the user to confirm. window_mm defaults to the largest default_window_mm "
    f"(engine/si/stackup: {DEFAULT_WINDOW_H_FACTOR} x h_near, the sections' coupling window) over "
    "the layers the channel's copper is on: the widest window proposes more candidates, never "
    "fewer. A layer with none is an info issue. Zones of nets the seed calls signals within the "
    "window are listed, not proposed.",
    "Topology issues of each channel net (engine/si/topology) are passed on with the net named: as "
    "warnings, except zero_length (info), loop (replaced by the classification above) and islands: "
    "an error when no one piece of the net's copper holds all its pins (the channel is broken; or, "
    "for a net with zone copper, its pins are joined only by its zone, which 0.6 does not model), "
    "else a warning. Zone copper counts only filled (stop rule (b) too).",
)


def propose_channel(board: Union[Board, BoardSnapshot], net: Optional[str] = None,
                    driver: Optional[str] = None,
                    window_mm: Optional[float] = None, *,
                    measure_nets: Sequence[str] = (),
                    across_parts: Sequence[str] = ()) -> ChannelProposal:
    """The channel of ``net``, or of the net of the driver pin ``driver`` ("REF.PIN", e.g. "U3.F8"),
    through its 2-pin series parts (rules: module docstring); reference nets within ``window_mm``
    of its copper. ``measure_nets``: nets whose tracks, pads and vias are measured in
    :attr:`ChannelProposal.overlaps` too, whatever the seed calls them (the nets a channel's
    ``reference_nets`` names); proposed or not, nothing else changes. ``across_parts``: references of
    parts between the two lines of a differential pair, confirmed by the user: neither crossed nor a
    part of the channel, listed in :attr:`ChannelProposal.across_parts` and the assumptions. Raises
    :class:`ChannelError` for a net or pin the board does not have, for both or neither given, for a
    window that is not positive, and for a driver pin that is a series or shunt part's; everything
    else the user must see is an issue of the proposal."""
    snap = board.snapshot if isinstance(board, Board) else board
    if (net is None) == (driver is None):
        raise ChannelError("Give a net or a driver pin (REF.PIN), not both")
    if window_mm is not None and not window_mm > 0.0:
        raise ChannelError(f"The reference window must be more than 0 mm, not {window_mm!r}")
    return _Proposer(snap).propose(net, driver, None if window_mm is None else float(window_mm),
                                   tuple(measure_nets), frozenset(across_parts))


def across_note(part: Part) -> str:
    """The assumption a part across a pair adds to each of its two lines."""
    return (f"{part.ref} joins {part.nets[0]} and {part.nets[1]}, the two lines of a differential pair: not "
            "walked through, not part of this line alone")


def footprint_pins(board: Union[Board, BoardSnapshot], ref: str) -> Tuple[str, ...]:
    """Every pad number of part ``ref`` (its footprint's pads and any pad naming it, with or without a
    net), each once, in natural order; () for a part the board does not have. Plain strings: what the
    IBIS assembly checks a component's [Pin] layout against (Task 3.3, spec A12)."""
    snap = board.snapshot if isinstance(board, Board) else board
    ids = {i for fp in snap.footprints if fp.reference == ref for i in fp.pad_ids}
    numbers = {p.number for p in snap.pads if p.number and (p.id in ids or p.footprint == ref)}
    return tuple(sorted(numbers, key=_natural))


# ---------------------------------------------------------------------- the walk

def _natural(text: str) -> tuple:
    """A sort key that orders R2 before R10."""
    return tuple(int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text))


def _kind_of(ref: str) -> Optional[str]:
    return next((kind for pattern, kind in _KIND_OF_REF if pattern.match(ref)), None)


def looks_like_supply(name: str) -> bool:
    """Whether a net's name looks like a supply (:data:`SUPPLY_NAME`, on its last /-segment)."""
    return bool(name) and SUPPLY_NAME.match(name.rsplit("/", 1)[-1]) is not None


def parse_value(kind: str, text: str) -> Optional[float]:
    """The value of a part of ``kind`` from its Value ``text`` (ohm, farad or henry), only when the
    unit is written; None otherwise, and always for a ferrite bead (its Value is an impedance at
    one frequency, not a lumped value)."""
    if kind == RESISTOR:
        ohms = parse_resistance(text)
        return ohms if ohms is not None and _RES_UNIT.match(text) else None
    if kind == CAPACITOR:
        return value_farads(text)
    if kind == INDUCTOR:
        henries = parse_inductance(text)
        return henries if henries is not None and _IND_UNIT.match(text) else None
    return None


class _Proposer:
    def __init__(self, snap: BoardSnapshot):
        # teardrops are left out of everything here, the seed included (KiCad writes them as zones)
        if any(_is_teardrop(z) for z in snap.zones):
            snap = replace(snap, zones=[z for z in snap.zones if not _is_teardrop(z)])
        self.snap = snap
        self.classes = classify_nets(snap)
        self.issues: List[ChannelIssue] = []
        # each footprint with its pads; pads no footprint lists are grouped by their reference
        self.owner: Dict[str, int] = {}
        self.groups: List[Tuple[str, Optional[Footprint], List[Pad]]] = []
        self.pad_by_id = pad_by_id = {p.id: p for p in snap.pads}
        self.via_by_item = {v.id or f"via#{k}": v for k, v in enumerate(snap.vias)}   # as topology names them
        for fp in snap.footprints:
            pads = [pad_by_id[i] for i in fp.pad_ids if i in pad_by_id]
            for p in pads:
                self.owner.setdefault(p.id, len(self.groups))
            self.groups.append((fp.reference, fp, pads))
        orphans: Dict[str, int] = {}
        for p in snap.pads:
            if p.id not in self.owner:
                k = orphans.setdefault(p.footprint, len(self.groups))
                if k == len(self.groups):
                    self.groups.append((p.footprint, None, []))
                self.groups[k][2].append(p)
                self.owner[p.id] = k
        self.ref_count: Dict[str, int] = {}
        for ref, fp, _ in self.groups:
            if fp is not None:
                self.ref_count[ref] = self.ref_count.get(ref, 0) + 1
        # the stop rule's signs of a rail besides the seed's class
        self.pad_count = Counter(p.net for p in snap.pads if p.net)
        self.zone_nets = {z.net for z in snap.zones if z.net and any(z.filled.values())}
        # each filled zone by its name (when it has one) and the copper layers it is filled on
        layer_name = {c.id: c.name for c in sorted(snap.stackup.copper, key=lambda c: c.index)}
        self.zone_names: Dict[str, List[str]] = {}
        for z in snap.zones:
            on = [n for lid, n in layer_name.items() if z.filled.get(lid)]
            if z.net in self.zone_nets and on:
                label = (f"{z.name} " if z.name else "") + "on " + ", ".join(on)
                names = self.zone_names.setdefault(z.net, [])
                if label not in names:
                    names.append(label)
        self.stops: Dict[str, Tuple[str, List[str], List[str]]] = {}    # net -> (from, reasons, refs)

    def _issue(self, kind, severity, message, net="", items=(), layer_id=None, xy=None):
        self.issues.append(ChannelIssue(kind, severity, message, net, tuple(items), layer_id,
                                        None if xy is None else float(xy[0]),
                                        None if xy is None else float(xy[1])))

    def propose(self, net: Optional[str], driver: Optional[str],
                window_mm: Optional[float], measure_nets: Tuple[str, ...] = (),
                across: frozenset = frozenset()) -> ChannelProposal:
        snap = self.snap
        self.across_refs, self.across = across, []
        if driver is not None:
            ref, dot, pin = driver.partition(".")
            pads = [p for p in snap.pads if p.footprint == ref and p.number == pin] if dot else []
            if not dot or not ref or not pin:
                raise ChannelError(f"Driver pin {driver!r}: write it REF.PIN, e.g. U3.F8")
            if not pads:
                raise ChannelError(f"No pin {driver} on this board")
            on = sorted({p.net for p in pads if p.net})
            if not on:
                raise ChannelError(f"Pin {driver} is on no net")
            if len(on) > 1:
                raise ChannelError(f"Pin {driver} has pads on several nets ({', '.join(on)})")
            start = on[0]
        else:
            if net not in snap.net_names():
                raise ChannelError(f"No net named {net!r} on this board")
            start = net
        reasons = self._rail_reasons(start)
        if reasons:
            self._issue(START_NOT_SIGNAL, WARNING, f"{start} looks like a rail ({'; '.join(reasons)}): "
                        "proposed as a channel all the same", start)

        nets, series, shunt, endpoints, part_pins = self._walk(start)
        self._stop_issues()
        if len(nets) > CHAIN_NETS:
            hops = "; ".join(f"{r.ref}: {r.nets[0]} to {r.nets[1]}" for r in series)
            self._issue(CHAIN, INFO, f"Chain of {len(nets)} nets: confirm each crossing ({hops})",
                        start, nets)
        self._value_issues(series + shunt)
        self._part_cycles(nets, series)

        if driver is not None:
            ref, _, pin = driver.partition(".")
            if (ref, pin) in part_pins:
                raise ChannelError(f"{driver} is a pin of {ref}, {part_pins[(ref, pin)]}: pick the pin of "
                                   f"the device that drives the channel, not a pin of {ref}")
            chosen = next((q for q in endpoints if (q.ref, q.pin, q.net) == (ref, pin, start)), None)
            if chosen is None:
                raise ChannelError(f"{driver} is not a pin the channel of {start} can be driven from")
            candidates: Tuple[Pin, ...] = (chosen,)
        else:
            candidates = endpoints
        drv = candidates[0] if len(candidates) == 1 else None
        if not candidates:
            self._issue(DRIVERS, ERROR, f"No pin on the channel of {start} can drive it: its only pins "
                        "are those of its R, C, L or FB parts", start)
        elif drv is None:
            self._issue(DRIVERS, AMBIGUITY, f"{len(candidates)} pins could drive the channel (the board "
                        f"gives no pin directions): {', '.join(q.name for q in candidates)}. Pick the "
                        "driver: one per channel in 0.6 (D15)", start, [q.name for q in candidates])
        receivers = tuple(q for q in endpoints if q != drv) if drv is not None else ()
        if drv is not None and not receivers:
            self._issue(NO_RECEIVER, WARNING, f"The channel driven by {drv.name} has no other pin: no "
                        "receiver", drv.net, [drv.name])

        graphs = tuple(net_graph(snap, n) for n in nets)
        for g in graphs:
            self._topology(g)
            self._loops(g)
        if window_mm is None:
            window_mm = self._default_window(graphs)
        references, overlaps, covers, cover_lines = self._references(graphs, window_mm, measure_nets)
        order = {s: k for k, s in enumerate(SEVERITIES)}
        issues = tuple(sorted(self.issues, key=lambda i: order[i.severity]))
        return ChannelProposal(driver if driver is not None else start, tuple(nets), tuple(series),
                               tuple(shunt), endpoints, drv, candidates, receivers, references, issues,
                               ASSUMPTIONS + tuple(across_note(p) for p in self.across), window_mm, graphs,
                               overlaps, covers, cover_lines, tuple(self.across))

    def _walk(self, start: str):
        """Breadth-first from ``start`` through the series parts. Returns the nets in order, the
        series and shunt parts, the endpoints, and {(ref, pin): what part it is} for the pins of
        parts that are not endpoints."""
        nets, queue = [start], deque([start])
        seen_groups: set = set()
        series: List[Part] = []
        shunt: List[Part] = []
        endpoints: Dict[Tuple[str, str, str], Pin] = {}
        part_pins: Dict[Tuple[str, str], str] = {}
        dup_named: set = set()
        while queue:
            n = queue.popleft()
            touching = sorted({self.owner[p.id] for p in self.snap.pads if p.net == n},
                              key=lambda k: (_natural(self.groups[k][0]), k))
            for k in touching:
                ref, fp, pads = self.groups[k]
                if fp is not None and self.ref_count.get(ref, 0) > 1 and ref not in dup_named:
                    dup_named.add(ref)
                    self._issue(DUPLICATE_REFERENCE, ERROR, f"{self.ref_count[ref]} footprints are {ref!r}: "
                                "give each part its own reference (the channel names parts by it)", n, [ref])
                pins: Dict[str, set] = {}
                for p in pads:
                    if p.number:
                        pins.setdefault(p.number, set()).add(p.net)
                two_pin = len(pins) == 2 and all(len(s) == 1 for s in pins.values()) \
                    and any(n in s for s in pins.values())
                kind = _kind_of(ref)
                if two_pin and kind is not None:
                    if k in seen_groups:
                        continue
                    seen_groups.add(k)
                    (pa, (na,)), (pb, (nb,)) = sorted(pins.items(), key=lambda kv: _natural(kv[0]))
                    if na != n:                                  # the channel's pin first
                        (pa, na), (pb, nb) = (pb, nb), (pa, na)
                    if ref in self.across_refs and nb and nb != n:
                        for q in pins:
                            part_pins[(ref, q)] = _ROLE_WORDS[ACROSS]
                        self.across.append(self._part(ref, kind, ACROSS, fp, (pa, pb), (na, nb)))
                        continue
                    role = self._role(n, ref, kind, nb)
                    for q in pins:
                        part_pins[(ref, q)] = _ROLE_WORDS[role]
                    if role == SERIES:
                        series.append(self._part(ref, kind, SERIES, fp, (pa, pb), (na, nb)))
                        if nb not in nets:
                            nets.append(nb)
                            queue.append(nb)
                    elif role == SHUNT:
                        shunt.append(self._part(ref, kind, SHUNT, fp, (pa, pb), (na, nb)))
                    continue
                if two_pin and k not in seen_groups:
                    other = [next(iter(s)) for s in pins.values() if next(iter(s)) != n]
                    if other and other[0] and not self._rail_reasons(other[0]):
                        seen_groups.add(k)
                        self._issue(STOPS_AT_PART, INFO, f"{ref} joins {n} and {other[0]} but is not an R, "
                                    f"C, L or FB: the channel stops at its pin on {n}", n, [ref])
                for p in pads:
                    if p.net == n and p.number:
                        x, y = float(p.position[0]), float(p.position[1])
                        endpoints.setdefault((ref, p.number, n), Pin(ref, p.number, n, x, y))
        order = {n: i for i, n in enumerate(nets)}
        pins = tuple(sorted(endpoints.values(),
                            key=lambda q: (order[q.net], _natural(q.ref), _natural(q.pin))))
        return nets, series, shunt, pins, part_pins

    def _role(self, n: str, ref: str, kind: str, other: str) -> str:
        """Series, shunt, or (listed, not walked into) open or shorted."""
        if other == n:
            self._issue(SHORTED_PART, WARNING, f"Both pins of {ref} are on {n}: shorted by the copper, not "
                        "a series part", n, [ref])
            return _SHORTED
        if not other:
            self._issue(OPEN_PART, WARNING, f"{ref} has one pin on {n} and the other on no net: not "
                        "followed (its pad is part of the channel's copper)", n, [ref])
            return _OPEN
        reasons = self._rail_reasons(other)
        if reasons:
            self.stops.setdefault(other, (n, reasons, []))[2].append(ref)
            return SHUNT
        return SERIES

    def _rail_reasons(self, net: str) -> List[str]:
        """Why ``net`` looks like a rail (the stop rule); empty when it does not."""
        reasons = []
        kind = self.classes.get(net, "signal")
        if kind in (GROUND, POWER):
            reasons.append(f"the seed (classify_nets) calls it {kind}")
        if looks_like_supply(net):
            reasons.append("name looks like a supply")
        if net in self.zone_nets:
            reasons.append("it carries zone copper")
        if self.pad_count[net] > RAIL_PAD_LIMIT:
            reasons.append(f"{self.pad_count[net]} pads, more than {RAIL_PAD_LIMIT}")
        return reasons

    def _stop_issues(self):
        for net, (came_from, reasons, refs) in self.stops.items():
            refs = sorted(refs, key=_natural)
            parts = f"{', '.join(refs)} {'is a shunt part' if len(refs) == 1 else 'are shunt parts'}"
            self._issue(NOT_CROSSED, INFO, f"{net} not crossed: {'; '.join(reasons)}: it looks like a rail; "
                        f"{parts} of the channel. If it is a signal, add it to the channel's nets (the "
                        "project's si.channels)", came_from, [net, *refs])

    def _part(self, ref, kind, role, fp, pins, nets) -> Part:
        text = fp.value if fp is not None else ""
        name = {RESISTOR: "resistance_ohm", CAPACITOR: "capacitance_f", INDUCTOR: "inductance_h"}.get(kind)
        return Part(ref, kind, role, text, pins, nets, **({name: parse_value(kind, text)} if name else {}))

    def _value_issues(self, parts: Sequence[Part]):
        for part in parts:
            if part.resistance_ohm is not None or part.capacitance_f is not None \
                    or part.inductance_h is not None:
                continue
            kind = part.kind.replace("_", " ")
            where = f"{part.ref} ({part.role} {kind} on {part.nets[0]})"
            there = ("in the channel's series_parts (the project's si.channels)" if part.role == SERIES
                     else "in the project's si.channels for this channel")
            if part.kind == FERRITE_BEAD:
                self._issue(BEAD_VALUE, ERROR, f"{where}: a bead's Value ({part.from_value!r}) is an "
                            "impedance at one frequency, not a lumped value: enter the value the channel "
                            f"should use {there}; the channel is blocked until it is entered", part.nets[0],
                            [part.ref])
                continue
            what = {RESISTOR: "a resistance", CAPACITOR: "a capacitance"}.get(part.kind, "an inductance")
            self._issue(UNPARSEABLE_VALUE, ERROR, f"{where}: its Value {part.from_value!r} is not {what} "
                        f"with its unit written: write the unit (e.g. {_EXAMPLES[part.kind]}) or enter "
                        f"the value {there}; the channel is blocked until then (D7)", part.nets[0],
                        [part.ref])

    def _part_cycles(self, nets: Sequence[str], series: Sequence[Part]):
        """Series parts that close a cycle of nets: parallel paths through the parts."""
        parent = {n: n for n in nets}

        def find(n):
            while parent[n] != n:
                parent[n] = parent[parent[n]]
                n = parent[n]
            return n
        tree: Dict[str, List[Tuple[str, str]]] = {n: [] for n in nets}       # net -> (net, ref)
        for part in sorted(series, key=lambda q: _natural(q.ref)):
            a, b = part.nets
            if find(a) != find(b):
                parent[find(a)] = find(b)
                tree[a].append((b, part.ref))
                tree[b].append((a, part.ref))
                continue
            path = self._tree_path(tree, a, b)
            refs = path + [part.ref]
            self._issue(PARALLEL_PATH, AMBIGUITY, f"{part.ref} joins {a} and {b}, which "
                        f"{' and '.join(path)} already join{'s' if len(path) == 1 else ''}: two paths in "
                        "parallel through the parts. Say which one the channel takes (or remove one)",
                        a, refs)

    @staticmethod
    def _tree_path(tree, a: str, b: str) -> List[str]:
        prev: Dict[str, Tuple[str, str]] = {a: ("", "")}
        queue = deque([a])
        while queue:
            u = queue.popleft()
            for v, ref in tree[u]:
                if v not in prev:
                    prev[v] = (u, ref)
                    queue.append(v)
        out = []
        while b != a:
            b, ref = prev[b]
            out.append(ref)
        return sorted(out, key=_natural)

    # ------------------------------------------------------------------ topology and loops
    def _topology(self, g: NetGraph):
        for i in g.issues:
            if i.kind == LOOP:
                continue                                        # classified by _loops
            severity = INFO if i.kind == ZERO_LENGTH else WARNING
            message, items = i.message, i.items
            if i.kind == ISLANDS:
                pieces = []
                for piece in g.components():
                    pins = sorted({f"{g.nodes[n].ref}.{g.nodes[n].pin}" for n in piece
                                   if g.nodes[n].kind == PAD}, key=_natural)
                    if pins:
                        pieces.append(pins)
                every = {q for p in pieces for q in p}
                # broken when no one piece holds every pin (a pin may also have a node elsewhere,
                # e.g. an unplated pad's other layer, without the channel being broken)
                if not any(set(p) == every for p in pieces):
                    severity = ERROR
                    where = " | ".join("[" + ", ".join(p) + "]" for p in pieces)
                    zones = self.zone_names.get(g.net)
                    if zones:
                        message = (f"The pins of {g.net} are in {len(pieces)} pieces not joined by tracks, "
                                   f"pads or vias: {where}. Its zone copper ({', '.join(zones)}), not "
                                   "modelled in 0.6, may join them: the channel is blocked until tracks, "
                                   "pads or vias do")
                    else:
                        message = (f"The pins of {g.net} are in {len(pieces)} pieces of copper not joined "
                                   f"to each other: {where}: the channel is broken there")
                    items = tuple(dict.fromkeys(q for p in pieces for q in p))
            xy = None if i.x_mm is None else (i.x_mm, i.y_mm)
            self._issue(i.kind, severity, message, g.net, items, i.layer_id, xy)

    def _loops(self, g: NetGraph):
        """Each biconnected block of the graph with a cycle: redundant copper or a parallel path.
        Redundant blocks that share a node (one leftover cut by a join into several blocks) are
        one issue."""
        copper = sorted(self.snap.stackup.copper, key=lambda c: c.index)
        layer_name = {c.id: c.name for c in copper}
        net_copper: Dict[int, object] = {}

        def copper_on(lid: int):
            if lid not in net_copper:
                net_copper[lid] = self._net_copper(g, lid)
            return net_copper[lid]

        def where(used: set) -> str:
            if len(used) == 1:
                return f"on {layer_name[next(iter(used))]}"
            return "across " + ", ".join(c.name for c in copper if c.id in used)

        redundant: List[Tuple[set, List[Edge]]] = []
        for block in _blocks(g):
            items = list(dict.fromkeys(e.item for e in block))
            first = block[0]
            used = {e.layer_id for e in block if e.kind in TRACK_KINDS}
            used |= {g.nodes[n].layer_id for e in block for n in (e.a, e.b)}
            if not self._genuine(g, block, used, copper_on):
                redundant.append((used, block))
                continue
            self._issue(PARALLEL_PATH, AMBIGUITY, f"On {g.net}, {', '.join(items)} close a loop "
                        f"{where(used)}: two distinct routes in parallel (a hole between them on a layer, "
                        "or routed lines on two layers). Say which route the channel takes (or remove "
                        "one)", g.net, items, first.layer_id, first.start_mm)
        groups: List[Tuple[set, List[Edge], set]] = []
        for used, block in redundant:
            nodes = {n for e in block for n in (e.a, e.b)}
            joined = [k for k, (_, _, gnodes) in enumerate(groups) if gnodes & nodes]
            for k in reversed(joined):
                gused, edges, gnodes = groups.pop(k)
                used, block, nodes = gused | used, edges + block, gnodes | nodes
            groups.append((used, block, nodes))
        for used, block, _ in groups:
            block = sorted(block, key=lambda e: e.id)
            items = list(dict.fromkeys(e.item for e in block))
            lid = next(iter(used)) if len(used) == 1 else None
            self._issue(REDUNDANT_COPPER, INFO, f"On {g.net}, {', '.join(items)} {where(used)} close a "
                        "loop that leaves no hole on any of its layers and no routed lines in parallel on "
                        "two layers (e.g. tracks lying on each other after re-routing, two vias on one "
                        "spot or in one pad): copper on copper, redundant copper, one conductor; not an "
                        "ambiguity", g.net, items, lid, block[0].start_mm)

    def _genuine(self, g: NetGraph, block: Sequence[Edge], used: set, copper_on) -> bool:
        """Whether a block is two distinct routes (the coordinator's amended ruling): (i) its copper
        on one layer alone leaves a hole that the net's copper on that layer does not fill, or (ii)
        it joins layers through vias or plated pads and two or more layers each carry its track or
        arc copper outside the copper of those joining items (routed lines in parallel)."""
        if any(self._encloses_hole(g, block, lid, copper_on(lid)) for lid in sorted(used)):
            return True
        joining = {n for e in block if e.kind in BARREL_KINDS for n in (e.a, e.b)}
        return bool(joining) and self._routed_layers(g, block, joining) >= 2

    def _encloses_hole(self, g: NetGraph, block: Sequence[Edge], lid: int, net_copper) -> bool:
        """Whether the block's copper on layer ``lid`` leaves a hole, at least 2 x the tolerance
        across, that the net's copper there does not fill."""
        parts = [_piece_copper(e) for e in block if e.kind in TRACK_KINDS and e.layer_id == lid]
        nodes = {n for e in block for n in (e.a, e.b) if g.nodes[n].layer_id == lid}
        parts += [c for n in sorted(nodes) if (c := self._node_copper(g, n)) is not None]
        copper = shapely.union_all(parts)
        filled = shapely.union_all([Polygon(p.exterior) for p in _polygons(copper)])
        holes = filled.difference(copper).difference(net_copper)
        return _wide_enough(holes)

    def _routed_layers(self, g: NetGraph, block: Sequence[Edge], joining: set) -> int:
        """How many layers carry the block's track or arc copper outside the copper of its joining
        items (the nodes of its barrels) on that layer, at least 2 x the tolerance across."""
        count = 0
        for lid in sorted({e.layer_id for e in block if e.kind in TRACK_KINDS}):
            pieces = shapely.union_all([_piece_copper(e) for e in block
                                        if e.kind in TRACK_KINDS and e.layer_id == lid])
            cover = [c for n in sorted(joining)
                     if g.nodes[n].layer_id == lid and (c := self._node_copper(g, n)) is not None]
            outside = pieces.difference(shapely.union_all(cover)) if cover else pieces
            count += _wide_enough(outside)
        return count

    def _net_copper(self, g: NetGraph, lid: int):
        parts = [_piece_copper(e) for e in g.edges if e.kind in TRACK_KINDS and e.layer_id == lid]
        parts += [c for n in g.nodes if n.layer_id == lid and (c := self._node_copper(g, n.id)) is not None]
        return shapely.union_all(parts)

    def _node_copper(self, g: NetGraph, n: int):
        """A pad's copper on its node's layer (holes filled), or a via's (circumscribed); None for a
        point."""
        node = g.nodes[n]
        if node.kind == PAD:
            geoms = [poly_to_shapely(q) for q in self.pad_by_id[node.item].shapes.get(node.layer_id, [])]
            polys = [Polygon(p.exterior) for geom in geoms if geom is not None for p in _polygons(geom)]
            return shapely.union_all(polys) if polys else None
        if node.kind == VIA:
            v = self.via_by_item[node.item]
            r = max(v.pad_diameter(node.layer_id), v.drill_mm) / 2.0
            return Point(node.xy_mm).buffer(r * _CIRCUMSCRIBE, quad_segs=_QUAD_SEGS)
        return None

    # ------------------------------------------------------------------ reference nets
    def _default_window(self, graphs: Sequence[NetGraph]) -> float:
        """The largest default_window_mm (engine/si/stackup) over the layers the channel's copper
        is on: the widest window proposes more candidates, never fewer."""
        layers = {node.layer_id for g in graphs for node in g.nodes}
        layers |= {e.layer_id for g in graphs for e in g.edges if e.kind in TRACK_KINDS}
        windows = []
        for lid in sorted(layers):
            try:
                windows.append(default_window_mm(self.snap, lid))
            except EngineError:
                continue                                   # no dielectric next to it: no window
        if not windows:
            raise ChannelError("No dielectric next to any layer of the channel: give window_mm")
        return max(windows)

    def _references(self, graphs: Sequence[NetGraph], window_mm: float, measure_nets: Tuple[str, ...] = ()
                    ) -> Tuple[Tuple[LayerReferences, ...], Tuple[Tuple[str, str, float], ...],
                               Tuple[Tuple[str, str, str, float], ...],
                               Tuple[Tuple[Tuple[XY, ...], ...], ...]]:
        """Per copper layer, the ground/power nets whose copper there lies within ``window_mm`` of
        the channel's copper seen from above, the longest overlap first; the overlap of every net's
        copper found there (:attr:`ChannelProposal.overlaps`); and that copper under the line on the
        first copper layer on each side with copper under each stretch (:attr:`ChannelProposal.covers`),
        with where (:attr:`ChannelProposal.cover_lines`)."""
        channel = {g.net for g in graphs}
        pieces, lines = [], []
        lines_on: Dict[int, List[LineString]] = {}      # the track centre-lines per copper layer
        for g in graphs:
            for e in g.edges:
                if e.kind in TRACK_KINDS:
                    pieces.append(_piece_copper(e))
                    points, _ = _centreline(e)
                    if math.dist(points[0], points[-1]) > TOLERANCE_MM or len(points) > 2:
                        lines.append(LineString(points))
                        lines_on.setdefault(e.layer_id, []).append(lines[-1])
            pieces += [c for node in g.nodes if (c := self._node_copper(g, node.id)) is not None]
        copper = sorted(self.snap.stackup.copper, key=lambda c: c.index)
        near: Dict[Tuple[int, str], list] = {}
        zoned: set = set()                              # (layer, net) pairs with zone copper among them
        if pieces:
            window = shapely.union_all(pieces).buffer(window_mm, quad_segs=_QUAD_SEGS)
            shapely.prepare(window)
            for lid, net, geom, zone in self._other_copper(channel, window.bounds, measure_nets):
                if window.intersects(geom):
                    near.setdefault((lid, net), []).append(geom)
                    if zone:
                        zoned.add((lid, net))
        centre = shapely.union_all(lines) if lines else None
        planes: Dict[int, List[ReferenceNet]] = {}
        others: Dict[int, set] = {}
        name_of = {c.id: c.name for c in copper}
        overlaps: List[Tuple[str, str, float]] = []
        stack = [c.id for c in copper]                  # top to bottom: the next layers by position
        centre_on = {lid: shapely.union_all(ls) for lid, ls in lines_on.items()}
        measured: Dict[int, List[Tuple[str, object]]] = {}  # per layer, each net's measured copper
        for (lid, net), geoms in near.items():
            ref = shapely.union_all(geoms).intersection(window)
            overlap = 0.0
            if centre is not None and not ref.is_empty:
                overlap = float(centre.intersection(ref.buffer(window_mm, quad_segs=_QUAD_SEGS)).length)
            if lid in name_of:
                overlaps.append((name_of[lid], net, overlap))
                if not ref.is_empty:
                    measured.setdefault(lid, []).append((net, ref))
            kind = self.classes.get(net, "signal")
            if kind not in (GROUND, POWER):
                if (lid, net) in zoned:                   # the info issue names signal zones only (not
                    others.setdefault(lid, set()).add(net)   # a measured net's tracks, pads and vias)
                continue
            planes.setdefault(lid, []).append(ReferenceNet(net, kind, overlap))
        if others:
            where = "; ".join(f"{', '.join(sorted(others[c.id], key=_natural))} on {c.name}"
                              for c in copper if c.id in others)
            self._issue(ZONE_NOT_PROPOSED, INFO, "Zones of nets the seed (classify_nets) calls signals lie "
                        f"within {window_mm:g} mm of the channel: {where}. They are not proposed as "
                        "reference nets: confirm them as references if they are",
                        items=sorted({n for s in others.values() for n in s}, key=_natural))
        out = []
        for c in copper:
            refs = sorted(planes.get(c.id, []),
                          key=lambda r: (-r.overlap_length_mm, r.kind != GROUND, _natural(r.net)))
            if not refs:
                self._issue(NO_REFERENCE, INFO, f"No ground or power copper within {window_mm:g} mm of the "
                            f"channel's copper (seen from above) on {c.name}: no reference net proposed "
                            "there", layer_id=c.id)
            out.append(LayerReferences(c.name, c.id, tuple(refs)))
        covers = self._covers(stack, name_of, centre_on, measured)
        rank = {c.name: k for k, c in enumerate(copper)}
        overlaps.sort(key=lambda t: (rank[t[0]], _natural(t[1])))
        covers.sort(key=lambda t: (rank[t[0]], _natural(t[1]), rank[t[2]]))
        return (tuple(out), tuple(overlaps), tuple(t[:4] for t in covers),
                tuple(_stretches(t[4]) for t in covers))

    @staticmethod
    def _covers(stack: Sequence[int], name_of: Dict[int, str], centre_on: Dict[int, object],
                measured: Dict[int, List[Tuple[str, object]]]
                ) -> List[Tuple[str, str, str, float, object]]:
        """(layer, net, line layer, mm, where) of the copper under the line (:attr:`ChannelProposal.covers`):
        from each layer the channel's tracks are on, on each side in the stackup's order, the copper
        layers are walked outward; on each, every net's measured copper under the stretches of
        centre-line still uncovered is measured, and that layer's copper then shields those stretches
        from the layers further away (FS-1, the Step D coordinator's note: the FIRST copper layer with
        copper under a stretch, not only the next layer)."""
        out: List[Tuple[str, str, str, float, object]] = []
        for line_id, line in centre_on.items():
            k = stack.index(line_id)
            for step in (-1, 1):
                left = line
                j = k + step
                while 0 <= j < len(stack) and not left.is_empty:
                    here = measured.get(stack[j], [])
                    for net, ref in here:
                        over = left.intersection(ref)
                        if over.length > TOLERANCE_MM:
                            out.append((name_of[stack[j]], net, name_of[line_id], float(over.length), over))
                    if here:
                        left = left.difference(shapely.union_all([ref for _, ref in here]))
                    j += step
        return out

    def _other_copper(self, channel: set, bounds, measure_nets: Tuple[str, ...] = ()):
        """(layer, net, copper, from a zone) of every other net's zone, and of every ground/power
        net's (and every ``measure_nets`` net's) track, pad and via, whose box meets ``bounds``
        (other signal nets: zones only)."""
        x0, y0, x1, y1 = bounds

        def meets(b) -> bool:
            return b[0] <= x1 and b[2] >= x0 and b[1] <= y1 and b[3] >= y0

        reference = {n for n, k in self.classes.items() if k in (GROUND, POWER)} | set(measure_nets)
        reference -= channel
        for z in self.snap.zones:
            if not z.net or z.net in channel:
                continue
            for lid, polys in z.filled.items():
                for q in polys:
                    geom = poly_to_shapely(q)
                    if geom is not None and not geom.is_empty and meets(geom.bounds):
                        yield lid, z.net, geom, True
        for t in board_tracks(self.snap):
            if t.net in reference:
                points = [t.start, *arc_points(t.start, t.mid, t.end)] if t.is_arc else [t.start, t.end]
                xs, ys = [q[0] for q in points], [q[1] for q in points]
                h = t.width_mm / 2.0
                if meets((min(xs) - h, min(ys) - h, max(xs) + h, max(ys) + h)):
                    yield t.layer, t.net, LineString(points).buffer(h, quad_segs=_QUAD_SEGS), False
        for p in self.snap.pads:
            if p.net in reference:
                for lid, polys in p.shapes.items():
                    for q in polys:
                        geom = poly_to_shapely(q)
                        if geom is not None and not geom.is_empty and meets(geom.bounds):
                            yield lid, p.net, geom, False
        for v in self.snap.vias:
            if v.net in reference:
                for lid in v.layers:
                    r = v.pad_diameter(lid) / 2.0
                    x, y = v.position
                    if r > 0.0 and meets((x - r, y - r, x + r, y + r)):
                        yield lid, v.net, Point(v.position).buffer(r, quad_segs=_QUAD_SEGS), False


# ---------------------------------------------------------------------- geometry

def _stretches(lines) -> Tuple[Tuple[XY, ...], ...]:
    """The lines of a geometry, joined where they meet end to end, as points."""
    parts = [g for g in shapely.get_parts(lines) if g.geom_type == "LineString" and g.length > TOLERANCE_MM]
    joined = shapely.line_merge(shapely.union_all(parts)) if parts else None
    return tuple(tuple(map(tuple, g.coords)) for g in shapely.get_parts(joined)) if parts else ()


def _polygons(geom) -> List[Polygon]:
    return [g for g in getattr(geom, "geoms", [geom]) if g.geom_type == "Polygon" and not g.is_empty]


def _wide_enough(geom) -> bool:
    """Whether ``geom`` (holes, or routed copper outside the joining items) is at least
    LOOP_MIN_HOLE_MM across somewhere: half of it eroded from each side leaves something."""
    return not geom.buffer(-LOOP_MIN_HOLE_MM / 2.0).is_empty


def _is_teardrop(z) -> bool:
    return (z.name or "").startswith(_TEARDROP)


def _centreline(e: Edge) -> Tuple[List[XY], float]:
    """A track or arc piece's centre-line as points (an arc in chords of at most _ARC_STEP_RAD) and
    the chords' sagitta (0 for a straight piece)."""
    if e.center_mm is None:
        return [e.start_mm, e.end_mm], 0.0
    (cx, cy), r = e.center_mm, e.radius_mm
    a0 = math.atan2(e.start_mm[1] - cy, e.start_mm[0] - cx)
    steps = max(1, math.ceil(abs(e.sweep_rad) / _ARC_STEP_RAD))
    angles = (a0 + e.sweep_rad * k / steps for k in range(1, steps))
    points: List[XY] = [e.start_mm, *((cx + r * math.cos(a), cy + r * math.sin(a)) for a in angles), e.end_mm]
    return points, r * (1.0 - math.cos(abs(e.sweep_rad) / steps / 2.0))


def _piece_copper(e: Edge):
    """A track or arc piece's copper: its centre-line buffered by half its width, the outline
    circumscribing the exact round ends and arc (its chords' sagitta added to the distance)."""
    half = e.width_mm / 2.0
    points, sagitta = _centreline(e)
    if len(points) == 2 and math.dist(points[0], points[1]) <= TOLERANCE_MM:
        return Point(points[0]).buffer(half * _CIRCUMSCRIBE, quad_segs=_QUAD_SEGS)
    return LineString(points).buffer(half * _CIRCUMSCRIBE + sagitta, quad_segs=_QUAD_SEGS)


def _blocks(g: NetGraph) -> List[List[Edge]]:
    """The biconnected blocks of the graph that hold a cycle (two or more edges, or a self-loop),
    each as its edges (Tarjan's algorithm, iterative; parallel edges and self-loops included)."""
    disc = [-1] * len(g.nodes)
    low = [0] * len(g.nodes)
    clock = 0
    blocks: List[List[Edge]] = []
    edge_stack: List[Edge] = []
    for root in range(len(g.nodes)):
        if disc[root] >= 0:
            continue
        disc[root] = low[root] = clock
        clock += 1
        stack = [(root, -1, iter(g.incident(root)))]
        while stack:
            u, came_by, it = stack[-1]
            descended = False
            for e in it:
                if e.id == came_by:
                    continue
                if e.a == e.b:                               # a self-loop: a block of its own
                    blocks.append([e])
                    continue
                v = e.b if e.a == u else e.a
                if disc[v] < 0:
                    edge_stack.append(e)
                    disc[v] = low[v] = clock
                    clock += 1
                    stack.append((v, e.id, iter(g.incident(v))))
                    descended = True
                    break
                if disc[v] < disc[u]:                        # back to an ancestor (or a parallel edge)
                    edge_stack.append(e)
                    low[u] = min(low[u], disc[v])
            if descended:
                continue
            stack.pop()
            if stack:
                p = stack[-1][0]
                low[p] = min(low[p], low[u])
                if low[u] >= disc[p]:                        # p separates u's block
                    block: List[Edge] = []
                    while True:
                        e = edge_stack.pop()
                        block.append(e)
                        if e.id == came_by:
                            break
                    if len(block) > 1:
                        blocks.append(sorted(block, key=lambda x: x.id))
    return blocks
