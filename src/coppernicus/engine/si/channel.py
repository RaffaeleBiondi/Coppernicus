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
    pin on a channel net is, by the other pin's net: another net that KiPI's ``classify_nets`` (the
    seed: a name heuristic) calls a signal: a SERIES part, and the walk goes on into that net; a net
    it calls ground or power: a SHUNT part (a termination, a pull-up), listed and not walked into;
    no net: an open part; the same net: a shorted part (both listed as warnings, not walked into).
    A 2-pin part of another kind bridging two signal nets (a diode, a jumper) stops the channel at
    its pin (an info issue). Every other pin on a channel net (ICs, connectors, test points, the
    stopping parts) is an ENDPOINT: the board gives no pin directions, so each is a candidate
    driver or receiver.
    Values (D7). Only the footprint's Value field is read, by KiPI's public ``parse_resistance``,
    ``parse_capacitance`` and ``parse_inductance``, and only when the unit is written (the pattern
    of ``engine/kicad_fields.value_farads``): a resistance with a multiplier letter, R, Ω or ohm
    ("33R", "4k7", "22 Ω", "R10"); a capacitance with a prefix or F ("10p", "100nF", "4n7"); an
    inductance with a prefix or H ("10nH", "2u2"), not the R of a power inductor's code ("2R2" is
    µH only by convention). A bare number ("33", "0.1") leaves the unit to a guess. A ferrite bead
    is taken as the inductance its Value gives (a declared approximation: a bead is resistive near
    and above its rated frequency); its usual Value, an impedance at one frequency
    ("600R@100MHz"), is not a part value. An unparseable Value of a series or shunt part is an
    ERROR that blocks the channel and names the part; the walk still goes through it, so the rest
    of the channel is shown.
    Driver and receivers (D15: one driver per channel in 0.6). From a pin: that pin is the
    proposed driver and every other endpoint a proposed receiver. From a net: every endpoint is a
    candidate driver; more than one is an AMBIGUITY listing them (nothing is chosen), and the
    receivers wait for the choice. Neither is ever confirmed by the proposal.
    Parallel paths. Series parts that close a cycle of nets (two in parallel between the same
    nets, or a ring) are an ambiguity naming them. Each net's loops (the cycles of its graph) are
    classified per biconnected block of the graph (the maximal pieces in which every two edges lie
    on a common cycle; found by depth-first search, Hopcroft and Tarjan, "Algorithm 447: efficient
    algorithms for graph manipulation", Comm. ACM 16(6), 1973), which does not depend on the order
    the copper is drawn in: REDUNDANT COPPER (info, not an ambiguity) when the block lies on one
    copper layer (track and arc pieces and contacts, no via or pad barrel) and encloses no hole:
    the block's copper (each piece at half its width, and the copper of the pads and vias on it) leaves no
    hole, not covered by the net's other copper on that layer, at least 2 x the contact tolerance
    across (1 µm eroded away leaves nothing). That is copper on copper: collinear tracks lying on
    each other, a hairpin whose arms overlap. Otherwise a GENUINE loop: two distinct routes (a
    hole between them, or routes on two layers), an ambiguity. A block of pads and vias only
    (barrels and contacts, no track or arc) is redundant copper too when its barrels' copper, seen
    from above, is one piece (each barrel lies in another's copper: two vias drilled on one spot, a
    via inside a plated pad) and its copper leaves no such hole on any of its layers; barrels
    apart (two vias joined by a pad on each side) are two routes. Copper outlines: pieces and vias
    are buffered as polygons circumscribing their exact round ends and arcs, so they hold the
    exact copper (over by 0.12 % of the half width, plus under 2e-5 of an arc's radius); a pad is
    its polygon with holes filled.
    Reference nets (A9). Per copper layer of the stackup, top to bottom: the nets ``classify_nets``
    calls ground or power with zone copper on that layer (the planes), the channel's own nets
    excluded; a seed only, never used before the user confirms it. Zones of nets it calls signals
    are listed in an info issue, not proposed. Which plane lies under which part of the line is
    for the sections (task 1.4).
    Topology issues of each channel net are passed on, the net named: as warnings, except
    ``zero_length`` (info), ``loop`` (classified above) and ``islands``: an ERROR when no one
    piece of the net's copper holds all its pins (the channel is broken), else a warning (copper
    joined to no pin, or a pin with copper in two pieces, e.g. an unplated pad's other side).
"""

from __future__ import annotations

import math
import re
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple, Union

import shapely
from kipi.core.geometry.copper import poly_to_shapely
from kipi.core.model.board import BoardSnapshot, Footprint, Pad
from kipi.core.model.nets import classify_nets
from kipi.core.model.parts import parse_inductance, parse_resistance
from shapely.geometry import LineString, Point, Polygon

from coppernicus.engine.board import Board, EngineError
from coppernicus.engine.kicad_fields import value_farads
from coppernicus.engine.si.topology import (
    BARREL_KINDS,
    CONTACT,
    ISLANDS,
    LOOP,
    PAD,
    TOLERANCE_MM,
    TRACK_KINDS,
    VIA,
    ZERO_LENGTH,
    Edge,
    NetGraph,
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

# Part kinds and roles
RESISTOR, CAPACITOR, INDUCTOR, FERRITE_BEAD = "resistor", "capacitor", "inductor", "ferrite_bead"
SERIES, SHUNT = "series", "shunt"
_OPEN, _SHORTED = "open", "shorted"                 # listed as issues, not parts of the proposal
_ROLE_WORDS = {SERIES: "a series part", SHUNT: "a shunt part", _OPEN: "a part with one pin on no net",
               _SHORTED: "a part shorted by the copper"}
GROUND, POWER = "ground", "power"                   # classify_nets' classes of reference nets

_KIND_OF_REF = ((re.compile(r"^FB\d"), FERRITE_BEAD), (re.compile(r"^R\d"), RESISTOR),
                (re.compile(r"^C\d"), CAPACITOR), (re.compile(r"^L\d"), INDUCTOR))

# The unit written, where KiPI's own patterns end a value (kipi/core/model/parts.py): a resistance's
# multiplier letter or R (RKM "4k7", "33R", "R10"), Ω or ohm; an inductance's prefix or H (not R).
_RES_UNIT = re.compile(r"^\s*\d*\.?\d*\s*(?:[RrEmuµkKMG]\d*\s*(?:Ω|(?i:ohms?)|R)?|Ω|(?i:ohms?))"
                       r"(?=$|[\s,;/_(])")
_IND_UNIT = re.compile(r"^\s*\d*\.?\d*\s*(?:[pnuµμm]\d*\s*[Hh]?|[Hh])(?=$|[\s,;/_(])")

_EXAMPLES = {RESISTOR: "'33R', '33 Ω', '4k7'", CAPACITOR: "'10p', '100nF', '4n7'",
             INDUCTOR: "'10nH', '2u2'; '2R2' leaves the unit to a convention",
             FERRITE_BEAD: "'1uH'; a bead is taken as an inductance in 0.6, and an impedance at "
                           "one frequency ('600R@100MHz') is not a part value"}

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
    role: str                       # "series" | "shunt"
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
    confirmed: bool = False         # never True in a proposal (A9)


@dataclass(frozen=True)
class LayerReferences:
    """The reference nets proposed on one copper layer: those with zone copper (a plane) there."""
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
    graphs: Tuple[NetGraph, ...] = field(default=())     # each net's graph, as ``nets``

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
    "Series or shunt by the seed: a 2-pin R, C, L or FB whose other pin is on a net KiPI's "
    "classify_nets (a name heuristic) calls a signal is a series part and the channel goes on into "
    "that net; on a net it calls ground or power, a shunt part, listed and not walked into. Every "
    "other pin on a channel net is an endpoint, a candidate driver or receiver: the board gives no "
    "pin directions.",
    "Values (D7): only the footprint's Value is read (KiPI's parse_resistance, parse_capacitance, "
    "parse_inductance), and only with its unit written: a resistance with a multiplier letter, R, Ω "
    "or ohm; a capacitance with a prefix or F; an inductance with a prefix or H (not the R of "
    "'2R2'). A ferrite bead is taken as the inductance its Value gives (an approximation: a bead "
    "is resistive near and above its rated frequency). Any other Value blocks the channel.",
    "Driver (D15): one per channel. From a pin, that pin is proposed; from a net, every endpoint is "
    "a candidate and none is chosen. Driver, receivers, part values and reference nets are all "
    "unconfirmed until the user confirms them.",
    "Loops, per biconnected block of a net's graph: redundant copper (not an ambiguity) when the "
    "block lies on one copper layer and its copper (pieces at half their width, pads' and vias' "
    f"copper, outlines circumscribing the exact copper) leaves no hole at least {2 * TOLERANCE_MM:g} "
    "mm across that the net's other copper on that layer does not cover; otherwise a parallel path "
    "(two distinct routes, or routes on two layers), an ambiguity. A block of pads and vias only "
    "(no track) is redundant copper too when its barrels' copper, seen from above, is one piece "
    "(two vias on one spot, a via in a plated pad) and it leaves no such hole on any layer. Series "
    "parts closing a cycle of nets are a parallel path too.",
    "Reference nets (A9): per copper layer, the nets classify_nets calls ground or power with zone "
    "copper there, the channel's own nets excluded; a seed for the user to confirm. Zones of nets it "
    "calls signals are listed, not proposed. Coplanar or plane copper under each part of the line "
    "is found by the sections, not here.",
    "Topology issues of each channel net (engine/si/topology) are passed on with the net named: as "
    "warnings, except zero_length (info), loop (replaced by the classification above) and islands: "
    "an error when no one piece of the net's copper holds all its pins (the channel is broken), "
    "else a warning.",
)


def propose_channel(board: Union[Board, BoardSnapshot], net: Optional[str] = None,
                    driver: Optional[str] = None) -> ChannelProposal:
    """The channel of ``net``, or of the net of the driver pin ``driver`` ("REF.PIN", e.g. "U3.F8"),
    through its 2-pin series parts (rules: module docstring). Raises :class:`ChannelError` for a
    net or pin the board does not have, for both or neither given, and for a driver pin that is a
    series or shunt part's; everything else the user must see is an issue of the proposal."""
    snap = board.snapshot if isinstance(board, Board) else board
    if (net is None) == (driver is None):
        raise ChannelError("Give a net or a driver pin (REF.PIN), not both")
    return _Proposer(snap).propose(net, driver)


# ---------------------------------------------------------------------- the walk

def _natural(text: str) -> tuple:
    """A sort key that orders R2 before R10."""
    return tuple(int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text))


def _kind_of(ref: str) -> Optional[str]:
    return next((kind for pattern, kind in _KIND_OF_REF if pattern.match(ref)), None)


def parse_value(kind: str, text: str) -> Optional[float]:
    """The value of a part of ``kind`` from its Value ``text`` (ohm, farad or henry), only when the
    unit is written; None otherwise."""
    if kind == RESISTOR:
        ohms = parse_resistance(text)
        return ohms if ohms is not None and _RES_UNIT.match(text) else None
    if kind == CAPACITOR:
        return value_farads(text)
    henries = parse_inductance(text)
    return henries if henries is not None and _IND_UNIT.match(text) else None


class _Proposer:
    def __init__(self, snap: BoardSnapshot):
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

    def _issue(self, kind, severity, message, net="", items=(), layer_id=None, xy=None):
        self.issues.append(ChannelIssue(kind, severity, message, net, tuple(items), layer_id,
                                        None if xy is None else float(xy[0]),
                                        None if xy is None else float(xy[1])))

    def propose(self, net: Optional[str], driver: Optional[str]) -> ChannelProposal:
        snap = self.snap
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
        if self.classes.get(start, "signal") != "signal":
            self._issue(START_NOT_SIGNAL, WARNING, f"{start} is a {self.classes[start]} net by the seed "
                        "(classify_nets, a name heuristic): proposed as a channel all the same", start)

        nets, series, shunt, endpoints, part_pins = self._walk(start)
        self._value_issues(series + shunt)
        self._part_cycles(nets, series)

        if driver is not None:
            ref, _, pin = driver.partition(".")
            if (ref, pin) in part_pins:
                raise ChannelError(f"{driver} is a pin of {ref}, {part_pins[(ref, pin)]}: the driver is "
                                   "a pin of the part that drives the channel")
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
        references = self._references(set(nets))
        order = {s: k for k, s in enumerate(SEVERITIES)}
        issues = tuple(sorted(self.issues, key=lambda i: order[i.severity]))
        return ChannelProposal(driver if driver is not None else start, tuple(nets), tuple(series),
                               tuple(shunt), endpoints, drv, candidates, receivers, references, issues,
                               ASSUMPTIONS, graphs)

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
                    if other and other[0] and self.classes.get(other[0], "signal") == "signal":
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
        if self.classes.get(other, "signal") in (GROUND, POWER):
            return SHUNT
        return SERIES

    def _part(self, ref, kind, role, fp, pins, nets) -> Part:
        text = fp.value if fp is not None else ""
        value = parse_value(kind, text)
        fields = {RESISTOR: "resistance_ohm", CAPACITOR: "capacitance_f"}.get(kind, "inductance_h")
        return Part(ref, kind, role, text, pins, nets, **{fields: value})

    def _value_issues(self, parts: Sequence[Part]):
        for part in parts:
            if part.resistance_ohm is None and part.capacitance_f is None and part.inductance_h is None:
                what = {RESISTOR: "a resistance", CAPACITOR: "a capacitance"}.get(part.kind, "an inductance")
                kind = part.kind.replace("_", " ")
                self._issue(UNPARSEABLE_VALUE, ERROR, f"{part.ref} ({part.role} {kind} on {part.nets[0]}): "
                            f"its Value {part.from_value!r} is not {what} with its unit written (e.g. "
                            f"{_EXAMPLES[part.kind]}): the channel is blocked until it is (D7)",
                            part.nets[0], [part.ref])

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
                    message = (f"The pins of {g.net} are in {len(pieces)} pieces of copper not joined to "
                               "each other: " + " | ".join("[" + ", ".join(p) + "]" for p in pieces)
                               + ": the channel is broken there")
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

        redundant: List[Tuple[Optional[int], List[Edge]]] = []
        for block in _blocks(g):
            items = list(dict.fromkeys(e.item for e in block))
            first = block[0]
            layers = {e.layer_id for e in block if e.kind in TRACK_KINDS}
            layers |= {g.nodes[e.a].layer_id for e in block if e.kind == CONTACT}
            barrels = any(e.kind in BARREL_KINDS for e in block)
            tracks = any(e.kind in TRACK_KINDS for e in block)
            if barrels and not tracks and self._stacked(g, block, copper_on):
                redundant.append((None, block))                 # pads and vias on one another
                continue
            if not barrels and len(layers) == 1:
                lid = next(iter(layers))
                if not self._encloses_hole(g, block, lid, copper_on(lid)):
                    redundant.append((lid, block))
                    continue
                where = f"on {layer_name[lid]}"
            else:
                on = {g.nodes[n].layer_id for e in block for n in (e.a, e.b)}
                where = "across " + ", ".join(c.name for c in copper if c.id in on)
            self._issue(PARALLEL_PATH, AMBIGUITY, f"On {g.net}, {', '.join(items)} close a loop {where}: two "
                        "distinct routes in parallel. Say which route the channel takes (or remove one)",
                        g.net, items, first.layer_id, first.start_mm)
        groups: List[Tuple[Optional[int], List[Edge], set]] = []
        for lid, block in redundant:
            nodes = {n for e in block for n in (e.a, e.b)}
            joined = [k for k, (glid, _, gnodes) in enumerate(groups) if glid == lid and gnodes & nodes]
            for k in reversed(joined):
                _, edges, gnodes = groups.pop(k)
                block, nodes = edges + block, gnodes | nodes
            groups.append((lid, block, nodes))
        for lid, block, nodes in groups:
            block = sorted(block, key=lambda e: e.id)
            items = list(dict.fromkeys(e.item for e in block))
            if lid is None:
                on = {g.nodes[n].layer_id for n in nodes}
                what = (f"the pads and vias {', '.join(items)} across "
                        + ", ".join(c.name for c in copper if c.id in on)
                        + " close a loop through barrels lying in one another's copper (e.g. two vias "
                        "drilled on one spot, a via inside a plated pad)")
            else:
                what = (f"{', '.join(items)} on {layer_name[lid]} close a loop that encloses no hole in "
                        "the copper (e.g. tracks lying on each other after re-routing)")
            self._issue(REDUNDANT_COPPER, INFO, f"On {g.net}, {what}: copper on copper, redundant copper, "
                        "one conductor; not an ambiguity", g.net, items, lid, block[0].start_mm)

    def _stacked(self, g: NetGraph, block: Sequence[Edge], copper_on) -> bool:
        """Whether a block of pads and vias only (barrels and contacts, no track) is copper on
        copper: its barrels' copper, seen from above, is one piece (each barrel lies in another's
        copper; the loop between them is at most that copper's size by the board's thickness), and
        on none of its layers does its copper leave a hole."""
        outlines = []
        for e in block:
            if e.kind in BARREL_KINDS:
                outlines += [c for n in (e.a, e.b) if (c := self._node_copper(g, n)) is not None]
        if shapely.union_all(outlines).geom_type != "Polygon":
            return False
        lids = {g.nodes[n].layer_id for e in block for n in (e.a, e.b)}
        return not any(self._encloses_hole(g, block, lid, copper_on(lid)) for lid in sorted(lids))

    def _encloses_hole(self, g: NetGraph, block: Sequence[Edge], lid: int, net_copper) -> bool:
        """Whether the block's copper on layer ``lid`` leaves a hole the net's copper there does not
        cover, at least 2 x the tolerance across."""
        parts = [_piece_copper(e) for e in block if e.kind in TRACK_KINDS and e.layer_id == lid]
        nodes = {n for e in block for n in (e.a, e.b) if g.nodes[n].layer_id == lid}
        parts += [c for n in sorted(nodes) if (c := self._node_copper(g, n)) is not None]
        copper = shapely.union_all(parts)
        filled = shapely.union_all([Polygon(p.exterior) for p in _polygons(copper)])
        holes = filled.difference(copper).difference(net_copper)
        return not holes.buffer(-TOLERANCE_MM).is_empty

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
    def _references(self, channel: set) -> Tuple[LayerReferences, ...]:
        planes: Dict[int, Dict[str, str]] = {}
        others: Dict[int, set] = {}
        for z in self.snap.zones:
            if not z.net or z.net in channel:
                continue
            kind = self.classes.get(z.net, "signal")
            for lid, polys in z.filled.items():
                if not polys:
                    continue
                if kind in (GROUND, POWER):
                    planes.setdefault(lid, {})[z.net] = kind
                else:
                    others.setdefault(lid, set()).add(z.net)
        copper = sorted(self.snap.stackup.copper, key=lambda c: c.index)
        if others:
            where = "; ".join(f"{', '.join(sorted(others[c.id]))} on {c.name}"
                              for c in copper if c.id in others)
            self._issue(ZONE_NOT_PROPOSED, INFO, "Zones of nets the seed (classify_nets) calls signals are "
                        f"not proposed as reference nets: {where}. Confirm them as references if they are",
                        items=sorted({n for s in others.values() for n in s}))
        out = []
        for c in copper:
            nets = planes.get(c.id, {})
            refs = sorted(nets.items(), key=lambda kv: (kv[1] != GROUND, _natural(kv[0])))
            out.append(LayerReferences(c.name, c.id, tuple(ReferenceNet(n, k) for n, k in refs)))
        return tuple(out)


# ---------------------------------------------------------------------- geometry

def _polygons(geom) -> List[Polygon]:
    return [g for g in getattr(geom, "geoms", [geom]) if g.geom_type == "Polygon" and not g.is_empty]


def _piece_copper(e: Edge):
    """A track or arc piece's copper: its centre-line buffered by half its width, the outline
    circumscribing the exact round ends and arc (an arc in chords of at most _ARC_STEP_RAD, its
    chords' sagitta added to the distance)."""
    half = e.width_mm / 2.0
    if e.center_mm is None:
        if math.dist(e.start_mm, e.end_mm) <= TOLERANCE_MM:
            return Point(e.start_mm).buffer(half * _CIRCUMSCRIBE, quad_segs=_QUAD_SEGS)
        return LineString([e.start_mm, e.end_mm]).buffer(half * _CIRCUMSCRIBE, quad_segs=_QUAD_SEGS)
    (cx, cy), r = e.center_mm, e.radius_mm
    a0 = math.atan2(e.start_mm[1] - cy, e.start_mm[0] - cx)
    steps = max(1, math.ceil(abs(e.sweep_rad) / _ARC_STEP_RAD))
    angles = (a0 + e.sweep_rad * k / steps for k in range(1, steps))
    points: List[XY] = [e.start_mm, *((cx + r * math.cos(a), cy + r * math.sin(a)) for a in angles), e.end_mm]
    sagitta = r * (1.0 - math.cos(abs(e.sweep_rad) / steps / 2.0))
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
