"""SI service (0.6, M1): the channel proposal and the line extraction as plain documents, the one
entry point of the CLI (``coppernicus si propose|extract``), the MCP server and the GUI (spec A1).

Functions, each taking an optional :class:`~coppernicus.service.session.Session` (boards opened
once and reused; a fresh one when None) and returning JSON-serialisable data with a unit in every
key name, or raising :class:`ServiceError` (``code``, ``message``, ``hint``):

* :func:`si_propose_channel`: Task 1.3's proposal from a net or a driver pin, with the
  ``si: channels:`` entry it suggests (nothing in it confirmed, validated as a project would load it);
* :func:`si_extract_estimate`: what an extraction would cost: per channel its legs, the distinct
  cuts at the default window and how many are cached already;
* :func:`si_extract`: Task 1.5's line constants and Task 1.6b's discontinuities of each channel,
  each section's Z0 judged against the channel's limits and the extraction's accuracy
  (:mod:`coppernicus.signal_integrity`), the summary JSON, a CSV and a Z profile PNG per channel.

Method (owner rulings of Task 1.8 and of its fix round):

* Nothing is classified silently: the reference nets are the channel's confirmed entries. Before
  anything is solved, every channel asked for is checked; a channel with a blocker is not extracted
  (it blocks only itself: its entry in the document gives its code, every blocker in the message,
  and the hint) and the others run; when every channel is blocked, one error names every blocker of
  every channel and nothing runs. Blockers: an unconfirmed reference net on a copper layer the
  channel uses (the proposal finds that net's copper there within the window of the channel's
  copper; the message names the layer; on a layer the channel does not use it is a warning), no
  confirmed reference at all, a series part on the channel whose value is not confirmed or not
  entered (``si_not_confirmed``); a pin, part, net or layer the channel cannot have
  (``si_channel_invalid``); the proposal's errors and ambiguities (broken copper, a duplicate
  reference, a parallel path: ``si_channel_blocked``; an unparseable or bead Value is settled by the
  confirmed value). Unconfirmed driver, receivers and shunt parts are warnings: the driver and
  receivers only say where the routes start and end, shunt parts are not used by the extraction.
* Verdicts: each section's Z0 with its estimate band against the channel's ``limits:
  {z0_min_ohm, z0_max_ohm}``; short stretches (under 0.1 mm, or flagged electrically short by the
  extractor) listed and never judged; an accuracy shortfall never a fail; without a Z0 limit nothing
  judged (:mod:`coppernicus.signal_integrity`).
* Edge time: ``si_extract``'s ``t_r_s`` reaches the extractor with ``si.options.
  waveform_error_pct_of_swing`` (its electrically-short rule); the CLI passes none in M1 (no edge is
  known before a driver model, M2).
* The channel's copper is cut into legs: per net, the shortest copper path from the pin it is
  entered by (the driver, or a series part's pin) to each pin it is left by (a receiver, or the
  next series part's pin), split where these paths part (a branch point) or where one ends inside
  another; each leg is extracted once (Task 1.5, its own sections, windows and cuts) and its
  discontinuities found (Task 1.6b). A route (driver to one receiver) is its legs end to end, a
  series part a zero-length marker between two (:mod:`coppernicus.signal_integrity`).
* The stackup is the board's (``engine.si.stackup.board_si_stackup``) with the project's
  ``si.materials`` overrides; the extraction target and window are ``si.options``'
  (``extraction_error_pct``; ``window_mm``, None: Task 1.5's per-layer default); the etch is
  ``si.materials.copper.etch`` (0: rectangles).
* Workers (ruling 2): 1 in the packaged app whatever is asked; else the caller's count (at most
  the CPU count), else :func:`default_workers` (the CPUs but one, at most :data:`MAX_WORKERS`); a
  channel with fewer than :data:`POOL_MIN_CUTS` cuts to solve is extracted in one process. The
  engine's default stays 1.
* A board without a stackup (no dielectric thickness and epsilon_r to cut with) is refused
  (``invalid_input``), whatever its format: nothing is guessed.
* The estimate counts the distinct cuts of each leg's sections at the default window (window
  growth and subdivision can add some) and those already in the extraction cache; its time is
  :data:`SECONDS_PER_CUT` per cut to solve, a figure measured on the synthetic boards of Tasks
  1.5 and 1.8 (one process), not a bound. Memory per cut is small (one 2D cross-section), so no
  extraction is refused as too large.
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

import coppernicus
from coppernicus import signal_integrity as SI
from coppernicus.engine import EngineError
from coppernicus.engine.meshing import session as meshing
from coppernicus.engine.si import channel as CH
from coppernicus.engine.si import xsection
from coppernicus.engine.si.discontinuities import channel_discontinuities
from coppernicus.engine.si.extract import (
    EXTRACTOR_VERSION,
    ExtractorSettings,
    cache_key,
    default_cache,
    extract_channel,
)
from coppernicus.engine.si.sections import channel_sections
from coppernicus.engine.si.stackup import (
    DielectricOverride,
    MaterialOverrides,
    SiStackup,
    apply_overrides,
    board_si_stackup,
)
from coppernicus.engine.si.topology import BARREL_KINDS, TRACK_KINDS, NetGraph, TopologyError, net_graph
from coppernicus.engine.si.topology import Path as NetPath
from coppernicus.engine.si.xsection_accuracy import ErrorControl
from coppernicus.maps import safe_file_name, safe_name
from coppernicus.project import Project, ProjectError, SiChannel
from coppernicus.results import (
    SiChannelResult,
    SiDiscontinuity,
    SiExtractionResult,
    SiLeg,
    SiProposal,
    SiRoute,
    SiSegment,
    SiSeriesPart,
)
from coppernicus.service import convert as C
from coppernicus.service import errors as E
from coppernicus.service.errors import ServiceError
from coppernicus.service.session import Session

Progress = Optional[Callable[[str], None]]
Cancel = Optional[Callable[[], bool]]
Said = Optional[Callable[[str, Dict[str, Any]], None]]

MAX_WORKERS = 6                 # Task 1.5 measured its pool with 6
POOL_MIN_CUTS = 8               # fewer cuts to solve: one process (a pool's start costs ~1 s)
SECONDS_PER_CUT = 0.25          # Tasks 1.5/1.8 synthetic boards, one process: 0.21 to 0.25 s per cut
EPS_MM = 1e-9
VALUE_ISSUES = ("unparseable_value", "bead_value")

HINTS = {
    E.SI_NOT_CONFIRMED: ("check each entry against `coppernicus si propose BOARD --driver REF.PIN`, then set "
                         "confirmed: true on it in the project file (si: channels: reference_nets, "
                         "series_parts); nothing unconfirmed is used"),
    E.SI_CHANNEL_INVALID: ("fix the channel in the project file: pins as REF.PIN on the channel's nets, "
                           "series_parts between two of its nets, reference nets and layers of the board"),
    E.SI_CHANNEL_BLOCKED: ("fix the board, or resolve the proposal's errors and ambiguities: `coppernicus si "
                           "propose BOARD --driver REF.PIN` lists them"),
}
PRIORITY = (E.SI_CHANNEL_INVALID, E.SI_CHANNEL_BLOCKED, E.SI_NOT_CONFIRMED)

ASSUMPTIONS = (
    "Reference nets: only the channel's confirmed entries (A9); a net confirmed on any layer is reference "
    "copper wherever it lies in a cut (Task 1.4); an unconfirmed entry on a layer the channel uses blocks "
    "the channel.",
    "Legs: per net the shortest copper path from the pin the channel enters it by to each pin it leaves "
    "it by, split at branch points; each leg is extracted once. A route is its legs end to end, a series "
    "part a zero-length marker between two (its length and parasitics are not in the line).",
    "Z0 verdict: each section's Z0 with its estimated extraction error, the band Z0 x (1 +- estimate/100), "
    "against the channel's z0_min_ohm / z0_max_ohm: inside passes, outside fails, across a limit or "
    "without a reliable estimate not judged. The estimate is not a guaranteed bound (validated at 0.648 x "
    "the true error or more on 9 LordOfTheOhms cuts, Task 0.3b); without a Z0 limit nothing is judged.",
    "Short stretches: a section under 0.1 mm (about 0.6 ps at an effective permittivity of about 3, "
    "electrically short for edges of 100 ps and slower) or flagged electrically short by the extractor is "
    "listed with its length and estimate and never judged.",
    "Accuracy: each section's estimate against si.options.extraction_error_pct, length-weighted (the "
    "extractor's accuracy() of each leg); reported, never a fail.",
)


def default_workers() -> Tuple[int, str]:
    """The extraction's process count when the caller gives none, and the policy that chose it."""
    from coppernicus import bootstrap_triangle
    if bootstrap_triangle.frozen():
        return 1, "1: the packaged app extracts in its own process (no process pool in a frozen app)"
    n = max(1, min(MAX_WORKERS, (os.cpu_count() or 1) - 1))
    return n, (f"{n}: the CPUs but one, at most {MAX_WORKERS}; a channel with fewer than {POOL_MIN_CUTS} "
               "cuts to solve is extracted in one process")


# ---------------------------------------------------------------------- the proposal

def _pin_doc(p: CH.Pin) -> Dict[str, Any]:
    return {"pin": p.name, "ref": p.ref, "net": p.net, "x_mm": p.x_mm, "y_mm": p.y_mm,
            "confirmed": p.confirmed}


def _part_doc(p: CH.Part) -> Dict[str, Any]:
    return {"ref": p.ref, "kind": p.kind, "role": p.role, "from_value": p.from_value, "pins": list(p.pins),
            "nets": list(p.nets), "resistance_ohm": p.resistance_ohm, "capacitance_f": p.capacitance_f,
            "inductance_h": p.inductance_h, "confirmed": p.confirmed}


def _layer_name(board, layer_id: Optional[int]) -> Optional[str]:
    if layer_id is None:
        return None
    try:
        return board.layer_name(layer_id)
    except (AttributeError, EngineError):
        return str(layer_id)


def _proposal(board, p: CH.ChannelProposal) -> SiProposal:
    return SiProposal(
        start=p.start, nets=list(p.nets), series_parts=[_part_doc(x) for x in p.series_parts],
        shunt_parts=[_part_doc(x) for x in p.shunt_parts], endpoints=[_pin_doc(x) for x in p.endpoints],
        driver=None if p.driver is None else _pin_doc(p.driver),
        driver_candidates=[_pin_doc(x) for x in p.driver_candidates],
        receivers=[_pin_doc(x) for x in p.receivers],
        references=[{"layer": r.layer, "nets": [{"net": n.net, "kind": n.kind,
                                                  "overlap_length_mm": n.overlap_length_mm,
                                                  "confirmed": n.confirmed} for n in r.nets]}
                    for r in p.references],
        issues=[{"kind": i.kind, "severity": i.severity, "message": i.message, "net": i.net,
                 "items": list(i.items), "layer": _layer_name(board, i.layer_id), "x_mm": i.x_mm,
                 "y_mm": i.y_mm} for i in p.issues],
        assumptions=list(p.assumptions), reference_window_mm=p.reference_window_mm,
        blocked=p.blocked, ambiguous=p.ambiguous)


def si_propose_channel(board, net: Optional[str] = None, driver: Optional[str] = None,
                       window_mm: Optional[float] = None, *,
                       session: Optional[Session] = None) -> Dict[str, Any]:
    """The channel of ``net``, or of the net of the driver pin ``driver`` ("REF.PIN"), on the board
    file ``board``: its nets, series and shunt parts with the values read from their Values, the
    driver (given, or the only candidate) and receivers, the reference candidates per copper layer
    within ``window_mm`` (None: the default window), the issues, and ``project_entry``: the
    ``si: channels:`` entry to paste, nothing confirmed. Read only."""
    session = session or Session()
    if (net is None) == (driver is None):
        raise ServiceError(E.INVALID_INPUT, "give a net or a driver pin (REF.PIN), not both and not neither",
                           "si propose BOARD --net NET, or --driver REF.PIN (e.g. U1.1)")
    entry = session._open_entry(board)
    b = entry.board
    if net is not None:
        session._check_net(b, str(net))
    try:
        p = CH.propose_channel(b, net=net, driver=driver, window_mm=window_mm)
    except CH.ChannelError as e:
        raise ServiceError(E.INVALID_INPUT, str(e), "the driver is a pin REF.PIN of a device on the "
                           "channel's net (e.g. U1.1; `coppernicus parts BOARD NET` lists them); the window "
                           "is in mm, more than 0") from None
    except EngineError as e:
        raise ServiceError(E.SOLVE_FAILED, f"{b.name}: {e}",
                           "the board's copper could not be walked") from None
    doc = SI.proposal_doc(_proposal(b, p), b.name)
    try:                                   # what we suggest must load as the user would paste it
        Project.from_dict({"board": b.name, "si": {"channels": [doc["project_entry"]]}})
    except ProjectError as e:
        raise ServiceError(E.INTERNAL_ERROR, f"the suggested project entry does not load: {e}",
                           "this is a bug in Coppernicus: please report it with the command you "
                           "ran") from None
    return json.loads(json.dumps(C.jsonable(doc), ensure_ascii=False, allow_nan=False))


# ---------------------------------------------------------------------- the plan of a channel

@dataclass
class _Leg:
    index: int
    net: str
    graph: NetGraph
    path: NetPath
    start: str
    end: str


@dataclass
class _Plan:
    name: str
    nets: List[str]
    driver: str
    receivers: List[str]
    parts: List[SiSeriesPart]
    references: Union[Tuple[str, ...], Dict[str, Tuple[str, ...]]]
    legs: List[_Leg] = field(default_factory=list)
    routes: List[SiRoute] = field(default_factory=list)
    issues: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    z0: Tuple[Optional[float], Optional[float]] = (None, None)


def _split_pin(text: str) -> Tuple[str, str]:
    ref, _, pin = text.partition(".")
    return ref, pin


def _sub(path: NetPath, i: int, j: int) -> NetPath:
    """Nodes i..j of ``path`` as a path of its own."""
    steps = path.steps[i:j]
    track = sum(s.edge.length_mm for s in steps if s.edge.kind in TRACK_KINDS)
    barrel = sum(s.edge.length_mm for s in steps if s.edge.kind in BARREL_KINDS)
    return NetPath(tuple(path.nodes[i:j + 1]), tuple(steps), track, barrel, path.unique)


def _node_text(g: NetGraph, node: int) -> str:
    n = g.nodes[node]
    if n.kind == "pad" and n.ref:
        return f"{n.ref}.{n.pin}"
    what = "via" if n.kind == "via" else "branch"
    return f"{what} at ({n.x_mm:.3f}, {n.y_mm:.3f}) mm on {n.layer}"


class _Blocked(Exception):
    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code, self.text = code, text


def _net_legs(g: NetGraph, entry: str, exits: Sequence[str]) -> Tuple[int, Dict[str, List[Tuple[int, ...]]],
                                                                     Dict[Tuple[int, ...], NetPath]]:
    """The legs of net ``g`` entered by pin ``entry`` and left by each of ``exits`` (module
    docstring): the root node, each exit's legs (keys: their node tuples) and the legs' paths."""
    e_nodes = g.pad_nodes(*_split_pin(entry))
    best = None
    for en in e_nodes:                     # the entry pad's layer that reaches the exits shortest
        total, chosen = 0.0, {}
        for x in exits:
            cands = []
            for xn in g.pad_nodes(*_split_pin(x)):
                try:
                    p = g.path(en.id, xn.id)
                except TopologyError:
                    continue
                cands.append((p.track_length_mm + p.barrel_length_mm, xn.id, p))
            if not cands:
                total = math.inf
                break
            c = min(cands, key=lambda t: (t[0], t[1]))
            total += c[0]
            chosen[x] = c[2]
        if total < math.inf and (best is None or total < best[0]):
            best = (total, en.id, chosen)
    if best is None:
        raise _Blocked(E.SI_CHANNEL_BLOCKED,
                       f"net {g.net}: {', '.join(exits)} not joined to {entry} by its copper")
    _, root, chosen = best
    seen, deg = set(), Counter()
    for p in chosen.values():
        for st in p.steps:
            if st.edge.id not in seen:
                seen.add(st.edge.id)
                deg[st.edge.a] += 1
                deg[st.edge.b] += 1
    nodes = {n for p in chosen.values() for n in p.nodes}
    if seen and len(seen) != len(nodes) - 1:
        raise _Blocked(E.SI_CHANNEL_BLOCKED, f"net {g.net}: the copper paths from {entry} to "
                       f"{', '.join(exits)} do not form a tree (a loop among equal paths)")
    splits = {root} | {p.nodes[-1] for p in chosen.values()} | {n for n, d in deg.items() if d >= 3}
    legs: Dict[Tuple[int, ...], NetPath] = {}
    per_exit: Dict[str, List[Tuple[int, ...]]] = {}
    for x, p in chosen.items():
        idx = [i for i, n in enumerate(p.nodes) if n in splits]
        keys = []
        for i, j in zip(idx, idx[1:]):
            key = tuple(p.nodes[i:j + 1])
            legs.setdefault(key, _sub(p, i, j))
            keys.append(key)
        per_exit[x] = keys
    return root, per_exit, legs


def _check_references(ch: SiChannel, layer_names: Sequence[str], board_nets: set,
                      bad: Callable[[str, str], None]):
    """The checks that need no proposal: layers of the board, a confirmed reference at all, the
    confirmed nets on the board. Returns the confirmed reference nets."""
    conf = ch.confirmed_reference_nets()
    if isinstance(conf, dict):
        for layer in conf:
            if layer not in layer_names:
                bad(E.SI_CHANNEL_INVALID, f"reference_nets names {layer}, not a copper layer of the board "
                    f"({', '.join(layer_names)})")
        every = {n for v in conf.values() for n in v}
    else:
        every = set(conf)
    if not every:
        bad(E.SI_NOT_CONFIRMED, "no confirmed reference net")
    for n in sorted(every - board_nets):
        bad(E.SI_CHANNEL_INVALID, f"reference net {n} is not on the board")
    return conf


def _check_reference_use(ch: SiChannel, prop: CH.ChannelProposal, bad: Callable[[str, str], None],
                         warnings: List[str]) -> None:
    """An unconfirmed reference net on a layer the channel uses blocks the channel, naming the
    layer; elsewhere it is a warning. A layer is used when the proposal finds that net's copper on it
    within the window of the channel's copper (``overlap_length_mm`` > 0). In the per-layer form a
    confirmed net is reference copper wherever it lies (Task 1.4), so a layer it is used on with no
    confirmed entry for it there blocks too: deleting an unconfirmed entry is no way around it."""
    overlap = {(r.layer, n.net): n.overlap_length_mm for r in prop.references for n in r.nets
               if n.overlap_length_mm > 0}
    unconf = ch.unconfirmed_reference_nets()
    if isinstance(unconf, dict):
        pairs = [(n, layer) for layer, nets in unconf.items() for n in nets]
    else:                                  # one list for every layer: each layer its copper is on
        pairs = []
        for n in unconf:
            pairs += [(n, lay) for lay in sorted(lay for lay, net in overlap if net == n)] or [(n, None)]
    for n, layer in pairs:
        used = overlap.get((layer, n))
        if used:
            bad(E.SI_NOT_CONFIRMED, f"reference net {n} on {layer} is not confirmed and the channel runs "
                f"within its window there ({used:.4g} mm of the channel's centre-lines): confirm it on "
                f"{layer} or take it off")
        elif layer is not None:
            warnings.append(f"reference net {n} on {layer} is not confirmed; not used: no copper of it on "
                            f"{layer} within the window of the channel's copper")
        else:
            warnings.append(f"reference net {n} is not confirmed; not used: no copper of it within the "
                            "window of the channel's copper on any layer")
    conf = ch.confirmed_reference_nets()
    if isinstance(conf, dict):
        every = {n for nets in conf.values() for n in nets}
        listed = set(pairs)
        for layer, n in sorted(overlap):
            if n in every and n not in conf.get(layer, ()) and (n, layer) not in listed:
                where = ", ".join(lay for lay, nets in conf.items() if n in nets)
                bad(E.SI_NOT_CONFIRMED, f"reference net {n} on {layer} is not entered for {layer}: the "
                    f"channel runs within its window there ({overlap[(layer, n)]:.4g} mm) and {n}, "
                    f"confirmed on {where}, is reference copper wherever it lies; add it confirmed under "
                    f"{layer}")


def _plan(board, ch: SiChannel, window_mm: Optional[float]) -> Tuple[Optional[_Plan], List[Tuple[str, str]]]:
    """The channel's legs and routes, or its blockers ``(code, text)`` (module docstring)."""
    problems: List[Tuple[str, str]] = []
    warnings: List[str] = []

    def bad(code: str, text: str) -> None:
        problems.append((code, text))
    layer_names = [lay.name for lay in board.layers()]
    board_nets = set(board.nets())
    refs = _check_references(ch, layer_names, board_nets, bad)
    if ch.driver is None or not ch.driver.pin:
        bad(E.SI_CHANNEL_INVALID, "no driver (driver: {pin: REF.PIN})")
    if not ch.receivers:
        bad(E.SI_CHANNEL_INVALID, "no receiver (receivers: [{pin: REF.PIN}])")
    if ch.driver is None or not ch.driver.pin:
        return None, problems
    try:
        prop = CH.propose_channel(board, driver=ch.driver.pin, window_mm=window_mm)
    except CH.ChannelError as e:
        bad(E.SI_CHANNEL_INVALID, f"driver {ch.driver.pin}: {e}")
        return None, problems
    _check_reference_use(ch, prop, bad, warnings)
    nets = list(ch.nets) or list(prop.nets)
    for n in nets:
        if n not in board_nets:
            bad(E.SI_CHANNEL_INVALID, f"net {n} is not on the board")
    if prop.nets[0] not in nets:
        bad(E.SI_CHANNEL_INVALID, f"the driver's net {prop.nets[0]} is not among the channel's nets")
    graphs = dict(zip(prop.nets, prop.graphs))
    for n in nets:
        if n not in graphs and n in board_nets:
            try:
                graphs[n] = net_graph(board, n)
            except TopologyError as e:
                bad(E.SI_CHANNEL_BLOCKED, f"net {n}: {e}")

    # parts: the walk's series parts on the channel's nets, and any entered that join two of them
    netset = set(nets)
    candidates = {p.ref: p for p in prop.series_parts + prop.shunt_parts
                  if set(p.nets) <= netset and p.nets[0] != p.nets[1]}
    for ref in ch.series_parts:
        if ref not in candidates:
            bad(E.SI_CHANNEL_INVALID, f"series part {ref} is not a 2-pin part between two of the "
                f"channel's nets ({', '.join(nets)})")
    on_channel = [p for p in prop.series_parts if set(p.nets) <= netset]
    on_channel += [candidates[r] for r in ch.series_parts
                   if r in candidates and candidates[r] not in on_channel]
    parts: List[SiSeriesPart] = []
    for p in on_channel:
        v = ch.series_parts.get(p.ref)
        if v is None:
            bad(E.SI_NOT_CONFIRMED, f"series part {p.ref} (Value {p.from_value or '-'}) is on the channel "
                "and has no entry in series_parts")
        elif not v.confirmed:
            bad(E.SI_NOT_CONFIRMED, f"series part {p.ref}'s value is not confirmed")
        else:
            parts.append(SiSeriesPart(p.ref, tuple(p.nets), tuple(p.pins), v.from_value or p.from_value,
                                      v.resistance_ohm, v.capacitance_f, v.inductance_h))
    issues: List[Dict[str, Any]] = []
    series_refs = {p.ref for p in on_channel}
    for i in prop.issues:
        issues.append({"kind": i.kind, "severity": i.severity, "message": i.message})
        if i.kind in VALUE_ISSUES:         # settled by the confirmed value (checked above for series parts)
            if not set(i.items) & series_refs:
                warnings.append(f"{i.message} (a shunt part: not used by the extraction)")
            continue
        if i.severity in (CH.ERROR, CH.AMBIGUITY):
            bad(E.SI_CHANNEL_BLOCKED, f"{i.kind}: {i.message}")
        elif i.severity == CH.WARNING:
            warnings.append(i.message)
    for ref, v in ch.shunt_parts.items():
        if not v.confirmed:
            warnings.append(f"shunt part {ref} is not confirmed (shunt parts are not used by the extraction)")
    if not ch.driver.confirmed:
        warnings.append(f"driver {ch.driver.pin} is not confirmed: the routes start there; confirm it "
                        "before a simulation")
    for r in ch.receivers:
        if not r.confirmed:
            warnings.append(f"receiver {r.pin} is not confirmed: a route ends there; confirm it before a "
                            "simulation")

    def net_of(pin: str) -> Optional[str]:
        ref, num = _split_pin(pin)
        return next((n for n in nets if n in graphs and graphs[n].pad_nodes(ref, num)), None)
    for r in ch.receivers:
        if net_of(r.pin) is None:
            bad(E.SI_CHANNEL_INVALID,
                f"receiver {r.pin} is not a pin on the channel's nets ({', '.join(nets)})")
    if problems:
        return None, problems
    plan = _Plan(ch.name, nets, ch.driver.pin, [r.pin for r in ch.receivers], parts, refs, issues=issues,
                 warnings=warnings, z0=ch.limits.z0())
    try:
        _routes(plan, graphs, prop.nets[0], net_of)
    except _Blocked as b:
        return None, [(b.code, b.text)]
    return plan, []


def _routes(plan: _Plan, graphs: Dict[str, NetGraph], driver_net: str, net_of) -> None:
    """Fill ``plan``'s legs and routes (module docstring)."""
    adj: Dict[str, List[Tuple[SiSeriesPart, str]]] = {n: [] for n in plan.nets}
    for p in plan.parts:
        a, b = p.nets
        adj[a].append((p, b))
        adj[b].append((p, a))
    prev: Dict[str, Optional[Tuple[SiSeriesPart, str]]] = {driver_net: None}
    order, queue = [driver_net], [driver_net]
    while queue:
        n = queue.pop(0)
        for p, m in adj[n]:
            if m not in prev:
                prev[m] = (p, n)
                order.append(m)
                queue.append(m)
    hops_of: Dict[str, List[Tuple[str, str, str, str]]] = {}     # receiver: (net, entry, exit, part to next)
    entries: Dict[str, str] = {driver_net: plan.driver}
    exits: Dict[str, List[str]] = {}
    for rx in plan.receivers:
        net = net_of(rx)
        if net not in prev:
            raise _Blocked(E.SI_CHANNEL_INVALID, f"receiver {rx} on {net} is not reached from the driver "
                           "through the confirmed series parts")
        chain = [net]
        while prev[chain[-1]] is not None:
            chain.append(prev[chain[-1]][1])
        chain.reverse()
        hops = []
        for k, n in enumerate(chain):
            if k + 1 < len(chain):
                part = prev[chain[k + 1]][0]
                out_pin = f"{part.ref}.{part.pins[part.nets.index(n)]}"
                in_pin = f"{part.ref}.{part.pins[part.nets.index(chain[k + 1])]}"
                if entries.setdefault(chain[k + 1], in_pin) != in_pin:
                    raise _Blocked(E.SI_CHANNEL_BLOCKED, f"net {chain[k + 1]} is entered by two parts")
                hops.append((n, entries[n], out_pin, part.ref))
            else:
                hops.append((n, entries[n], rx, ""))
        for n, _, x, _ in hops:
            if x not in exits.setdefault(n, []):
                exits[n].append(x)
        hops_of[rx] = hops
    leg_index: Dict[Tuple[str, Tuple[int, ...]], int] = {}
    per_exit_of: Dict[str, Dict[str, List[Tuple[int, ...]]]] = {}
    for n in order:
        if n not in exits:
            continue
        g = graphs[n]
        _, per_exit, paths = _net_legs(g, entries[n], exits[n])
        per_exit_of[n] = per_exit
        for x in exits[n]:
            for key in per_exit[x]:
                if (n, key) not in leg_index:
                    leg_index[(n, key)] = len(plan.legs)
                    plan.legs.append(_Leg(len(plan.legs), n, g, paths[key], _node_text(g, key[0]),
                                          _node_text(g, key[-1])))
    for rx in plan.receivers:
        legs: List[int] = []
        joints: List[str] = []
        part_before = ""
        for n, _, x, part in hops_of[rx]:
            mine = [leg_index[(n, key)] for key in per_exit_of[n][x]]
            if legs:
                joints.append(part_before)
            joints += [""] * (len(mine) - 1)
            legs += mine
            part_before = part
        offsets, at = [], 0.0
        for i in legs:
            offsets.append(at)
            at += plan.legs[i].path.track_length_mm
        plan.routes.append(SiRoute(plan.driver, rx, legs, offsets, joints, at))


# ---------------------------------------------------------------------- inputs of the extraction

def _settings(project: Project) -> ExtractorSettings:
    o, k = project.si.options, project.si.materials.copper.etch_top_width_reduction_mm_per_mm
    return ExtractorSettings(etch_top_width_reduction_mm_per_mm=float(k or 0.0),
                             control=ErrorControl(target_error_pct=float(o.extraction_error_pct)))


def _stackup(board, project: Project, name: str) -> SiStackup:
    try:
        stackup = board_si_stackup(board)
    except EngineError as e:
        raise ServiceError(E.BOARD_UNREADABLE, f"{board.name}: the stackup could not be read: {e}",
                           "check the board file in KiCad") from None
    if not stackup.dielectrics:
        raise ServiceError(E.INVALID_INPUT, f"{board.name} has no stackup: SI needs each dielectric's "
                           "thickness and epsilon_r", "set the board's stackup in KiCad (Board Setup, "
                           "Physical Stackup) and save the board; nothing is guessed")
    m = project.si.materials
    overrides = MaterialOverrides(
        dielectrics=tuple(DielectricOverride(tuple(d.between), d.epsilon_r, d.loss_tangent)
                          for d in m.dielectrics),
        solder_mask_epsilon_r=m.solder_mask.epsilon_r, copper_resistivity_ohm_m=m.copper.resistivity_ohm_m,
        copper_tempco_per_k=m.copper.tempco_per_k)
    try:
        return apply_overrides(stackup, overrides)
    except EngineError as e:
        raise ServiceError(E.INVALID_PROJECT, f"{name}: si.materials: {e}",
                           "name a dielectric by the two copper layers it lies between, upper first, as in "
                           "KiCad (e.g. [F.Cu, In1.Cu])") from None


def _blocked(name: str, problems: List[Tuple[str, str]]) -> Dict[str, Any]:
    """A channel that is not extracted: ``{name, code, message, hint}``, the code the first of
    :data:`PRIORITY` among its blockers, the hint covering each code present."""
    codes = {c for c, _ in problems}
    return {"name": name, "code": next(c for c in PRIORITY if c in codes),
            "message": f"not extracted: {'; '.join(t for _, t in problems)}",
            "hint": " Also: ".join(HINTS[c] for c in PRIORITY if c in codes)}


def _load(project_path, channels: Optional[Sequence[str]], session: Session):
    """The project, its board, the channels asked for (every one when None, in order), the plans
    of those that can be extracted and the blocked ones (:func:`_blocked`); when every channel is
    blocked, one ServiceError names every blocker of every channel."""
    path, project, _, entry = session._open_project(project_path)
    board = entry.board
    known = [c.name for c in project.si.channels]
    if not known:
        raise ServiceError(E.INVALID_INPUT, f"{path.name}: no SI channel in the project (si: channels:)",
                           "run `coppernicus si propose BOARD --driver REF.PIN`, paste its entry under si: "
                           "channels: and confirm it")
    names = list(dict.fromkeys(str(n) for n in channels)) if channels else known
    unknown = [n for n in names if n not in known]
    if unknown:
        raise ServiceError(E.INVALID_INPUT, f"{path.name}: no SI channel named {', '.join(unknown)}",
                           f"the project's channels: {', '.join(known)}")
    plans, blockers = [], []
    for n in names:
        try:
            plan, problems = _plan(board, project.si.channel(n), project.si.options.window_mm)
        except EngineError as e:
            plan, problems = None, [(E.SI_CHANNEL_BLOCKED, str(e))]
        if problems:
            blockers.append((n, problems))
        else:
            plans.append(plan)
    if blockers and not plans:
        codes = {c for _, ps in blockers for c, _ in ps}
        code = next(c for c in PRIORITY if c in codes)
        text = " ".join(f"{n}: {'; '.join(t for _, t in ps)}." for n, ps in blockers)
        hint = " Also: ".join(HINTS[c] for c in PRIORITY if c in codes)
        raise ServiceError(code, f"{path.name}: SI channel(s) not extracted (nothing was solved). {text}",
                           hint)
    return path, project, board, names, plans, [_blocked(n, ps) for n, ps in blockers]


def _estimate(board, plan: _Plan, stackup: SiStackup, settings: ExtractorSettings, window_mm, cache,
              max_workers: int) -> Dict[str, Any]:
    keys = set()
    for leg in plan.legs:
        if leg.path.track_length_mm <= EPS_MM:
            continue
        cs = channel_sections(board, leg.graph, leg.path, plan.references, stackup, window_mm=window_mm)
        keys |= {cache_key(c, settings) for c in cs.cuts.values()}
    cached = sum(1 for k in keys if cache.get(k) is not None)
    todo = len(keys) - cached
    workers = max_workers if todo >= POOL_MIN_CUTS else 1
    seconds = todo * SECONDS_PER_CUT
    text = (f"{len(plan.legs)} leg(s), {len(keys)} distinct cut(s) at the default window, {cached} cached: "
            f"{todo} to solve, about {seconds:.0f} s in one process ({workers} used; window growth and "
            "subdivision can add cuts)")
    return {"legs": len(plan.legs), "distinct_cuts": len(keys), "cached_cuts": cached, "cuts_to_solve": todo,
            "time_s": seconds, "workers": workers, "text": text}


def si_extract_estimate(project, channels: Optional[Sequence[str]] = None, *, workers: Optional[int] = None,
                        session: Optional[Session] = None) -> Dict[str, Any]:
    """What :func:`si_extract` would cost, channel by channel (module docstring "estimate"); the
    same checks first: a blocked channel is listed with its error ``{channel, error: {code, message,
    hint}}``, and when every channel is blocked it is the same error as :func:`si_extract`'s."""
    session = session or Session()
    path, proj, board, names, plans, blocked = _load(project, channels, session)
    stackup, settings = _stackup(board, proj, path.name), _settings(proj)
    n, policy = _workers(workers)
    try:
        out = [dict(_estimate(board, p, stackup, settings, proj.si.options.window_mm, default_cache(), n),
                    channel=p.name) for p in plans]
    except (EngineError, ValueError) as e:
        raise ServiceError(E.SOLVE_FAILED, f"{path.name}: {e}",
                           "check the channel's copper and stackup") from None
    out += [{"channel": b["name"], "error": SI.blocked_doc(b)["error"]} for b in blocked]
    rank = {name: i for i, name in enumerate(names)}
    out.sort(key=lambda e: rank[e["channel"]])
    return C.jsonable({"kind": "si_extract_estimate", "channels": out, "workers": n,
                       "workers_policy": policy})


def _workers(workers: Optional[int]) -> Tuple[int, str]:
    """The caller's count (at most the CPU count; 1 in the packaged app), else the default policy."""
    if workers is None:
        return default_workers()
    if not (isinstance(workers, int) and not isinstance(workers, bool) and workers >= 1):
        raise ServiceError(E.INVALID_INPUT, f"workers must be a whole number of at least 1, not {workers!r}",
                           "leave it out for the default policy")
    from coppernicus import bootstrap_triangle
    if bootstrap_triangle.frozen():
        return 1, f"1: the packaged app extracts in its own process ({workers} asked)"
    cpus = os.cpu_count() or 1
    if workers > cpus:
        return cpus, f"{cpus}: given by the caller ({workers}), at most the CPU count"
    return workers, f"{workers}: given by the caller"


# ---------------------------------------------------------------------- the extraction

def _f(x) -> Optional[float]:
    if x is None:
        return None
    x = float(x)
    return x if math.isfinite(x) else None


def _segment(s, settings: ExtractorSettings) -> SiSegment:
    e = s.extraction
    z = None if e is None else _f(e.z_line_ohm)
    limit = settings.variation_share * settings.control.target_error_pct
    return SiSegment(
        index=s.index, start_mm=float(s.start_mm), end_mm=float(s.end_mm), layer=s.layer,
        width_mm=float(s.width_mm), uniform=bool(s.uniform), depth=int(s.depth), z_ohm=z,
        delay_s_per_m=None if e is None else _f(e.delay_s_per_m),
        eps_eff=None if e is None else _f(e.eps_eff_line),
        c_f_per_m=None if z is None else _f(e.c_f_per_m[0][0]),
        l_h_per_m=None if z is None else _f(e.l_h_per_m[0][0]),
        estimate_pct=_f(s.estimate_pct), estimate_reliable=bool(s.estimate_reliable), error_text=s.error_text,
        variation_pct=_f(s.variation_pct), within_target=bool(s.within_target),
        at_subdivision_limit=(not s.uniform and s.variation_pct is not None and s.variation_pct > limit),
        window_mm=float(s.window_mm), default_window_mm=float(s.default_window_mm),
        window_reasons=list(s.window_reasons), next_neighbour=s.next_neighbour, next_kb=_f(s.next_kb),
        kb={} if e is None else {k: float(v) for k, v in e.kb}, no_reference=bool(e and e.no_reference),
        weak_reference=bool(e and e.weak_reference), from_cache=bool(e and e.from_cache),
        blocking=list(s.blocking), electrically_short=bool(s.electrically_short),
        reflection_bound_pct_of_swing=_f(s.reflection_bound_pct_of_swing))


def _model(m) -> Dict[str, Any]:
    if m is None:
        return {}
    out: Dict[str, Any] = {"model": type(m).__name__}
    for f in dataclasses.fields(m):
        if f.name in ("limits", "assumptions", "warnings"):
            continue
        v = getattr(m, f.name)
        out[f.name] = list(v) if isinstance(v, tuple) else v
    return out


def _plane(p) -> str:
    return "no reference" if p is None else f"{p[0]} on {p[1]}"


def _discontinuity(d) -> SiDiscontinuity:
    returns = [{"from": _plane(r.from_ref), "to": _plane(r.to_ref), "x_mm": r.x_mm, "y_mm": r.y_mm,
                "stitch": None if r.stitch is None else {"kind": r.stitch.kind, "item": r.stitch.item,
                                                         "x_mm": r.stitch.x_mm, "y_mm": r.stitch.y_mm,
                                                         "distance_mm": r.stitch.distance_mm},
                "search_radius_mm": r.search_radius_mm} for r in d.returns]
    arms = [{"node": a.node, "layer": a.layer, "items": list(a.items), "length_mm": a.length_mm, "end": a.end,
             "end_item": a.end_item, "end_node": a.end_node} for a in d.arms]
    return SiDiscontinuity(d.kind, float(d.start_mm), float(d.end_mm), list(d.layers), list(d.items),
                           _model(d.model), {k: float(v) for k, v in d.values.items()}, returns, arms,
                           list(d.warnings))


def _extract(board, plan: _Plan, stackup: SiStackup, settings: ExtractorSettings, window_mm, cache,
             workers: int, estimate: Dict[str, Any], progress: Progress, cancelled: Cancel, *,
             t_r_s: Optional[float] = None, waveform_error_pct_of_swing: float = 1.0) -> SiChannelResult:
    legs: List[SiLeg] = []
    assumptions: List[str] = []
    warnings = list(plan.warnings)
    timing: Dict[str, float] = {}
    counts: Counter = Counter()
    for leg in plan.legs:
        if cancelled is not None and cancelled():
            raise ServiceError(E.CANCELLED, f"SI extraction of {plan.name} cancelled")
        out = SiLeg(leg.index, leg.net, leg.start, leg.end, float(leg.path.track_length_mm),
                    float(leg.path.barrel_length_mm), bool(leg.path.unique))
        legs.append(out)
        if leg.path.track_length_mm <= EPS_MM:
            out.issues.append({"kind": "no_track", "message": "no track on this leg (barrels only): no line"})
            continue
        if progress is not None:
            progress(f"{plan.name}: leg {leg.index} on {leg.net}, {leg.start} → {leg.end} "
                     f"({leg.path.track_length_mm:.4g} mm)")
        ext = extract_channel(board, leg.graph, leg.path, plan.references, stackup, window_mm=window_mm,
                              settings=settings, cache=cache, workers=workers, t_r_s=t_r_s,
                              waveform_error_pct_of_swing=waveform_error_pct_of_swing)
        t0 = time.perf_counter()
        disc = channel_discontinuities(board, leg.graph, ext.sections, stackup)
        timing["discontinuities_s"] = timing.get("discontinuities_s", 0.0) + time.perf_counter() - t0
        for k, v in ext.timing_s.items():
            timing[k] = timing.get(k, 0.0) + v
        counts.update(ext.counts)
        out.segments = [_segment(s, settings) for s in ext.segments]
        out.accuracy = dict(ext.accuracy())
        for seg in out.segments:
            if seg.blocking and not (SI.is_short(seg) or seg.electrically_short):
                warnings.append(f"leg {leg.index} ({leg.net}) {seg.start_mm:.4g}..{seg.end_mm:.4g} mm: "
                                f"{'; '.join(seg.blocking)}: no Z0 judged there")
        out.regions = [{"kinds": list(r.kinds), "start_mm": float(r.start_mm), "end_mm": float(r.end_mm),
                        "items": list(r.items)} for r in ext.regions]
        out.discontinuities = [_discontinuity(d) for d in disc.discontinuities]
        out.issues = [{"kind": i.kind, "message": i.message} for i in ext.issues]
        assumptions += list(ext.assumptions) + list(disc.assumptions)
        assumptions += [a for d in disc.discontinuities for a in d.assumptions]
        warnings += [f"leg {leg.index} ({leg.net}): {w}" for w in list(ext.warnings) + list(disc.warnings)]
    return SiChannelResult(
        name=plan.name, nets=list(plan.nets), driver=plan.driver, receivers=list(plan.receivers),
        series_parts=list(plan.parts), reference_nets=plan.references, legs=legs, routes=list(plan.routes),
        issues=list(plan.issues), assumptions=list(dict.fromkeys(assumptions)),
        warnings=list(dict.fromkeys(warnings)), target_pct=settings.control.target_error_pct,
        short_stretch_mm=SI.SHORT_STRETCH_MM, estimate=estimate, timing_s=timing, counts=dict(counts),
        z0_min_ohm=plan.z0[0], z0_max_ohm=plan.z0[1])


def si_extract(project, channels: Optional[Sequence[str]] = None, *, out_dir=None,
               workers: Optional[int] = None, progress: Progress = None, cancelled: Cancel = None,
               said: Said = None, session: Optional[Session] = None,
               t_r_s: Optional[float] = None) -> Dict[str, Any]:
    """The line constants of the project's SI channels (every one, or ``channels``), as
    ``coppernicus si extract --json`` prints: ``<project>_si_summary.json`` with, per channel,
    ``<project>_<channel>_si.csv`` and ``<project>_<channel>_si_z0.png``, written into ``out_dir``
    (default: this session's folder, never next to the board). Every channel is checked before
    anything is solved; a blocked channel is not extracted and blocks only itself (module
    docstring). ``said(channel, estimate)`` hears each channel's cost before it is solved;
    ``progress(text)`` each leg; ``cancelled()`` is asked between legs. ``t_r_s``: the edge's 0-100 %
    time for the extractor's electrically-short rule (M2 gives the driver's; None in M1)."""
    t0 = time.perf_counter()
    session = session or Session()
    path, proj, board, names, plans, blocked = _load(project, channels, session)
    stackup, settings = _stackup(board, proj, path.name), _settings(proj)
    n, policy = _workers(workers)
    window_mm = proj.si.options.window_mm
    cache = default_cache()
    results: List[SiChannelResult] = []
    try:
        for plan in plans:
            est = _estimate(board, plan, stackup, settings, window_mm, cache, n)
            if said is not None:
                said(plan.name, est)
            results.append(_extract(board, plan, stackup, settings, window_mm, cache, est["workers"], est,
                                    progress, cancelled, t_r_s=t_r_s,
                                    waveform_error_pct_of_swing=proj.si.options.waveform_error_pct_of_swing))
    except meshing.MesherUnavailable as e:
        raise ServiceError(E.MESHER_UNAVAILABLE, e.message, e.hint) from None
    except (EngineError, ValueError, RuntimeError) as e:
        raise ServiceError(E.SOLVE_FAILED, f"{path.name}: {e}",
                           "check the channel's copper, stackup and reference nets") from None
    folder = Path(out_dir) if out_dir else session.out_dir() / "si"
    folder.mkdir(parents=True, exist_ok=True)
    stem = safe_file_name(path.stem)
    files: Dict[str, Tuple[str, str]] = {}
    for ch in results:
        base = f"{stem}_{safe_name(ch.name)}_si"          # the stem keeps its dots: no with_suffix
        files[ch.name] = (SI.write_csv(ch, folder / f"{base}.csv").resolve().as_posix(),
                          SI.write_png(ch, folder / f"{base}_z0.png").resolve().as_posix())
    stack_warn = [f"stackup: {w}" for w in stackup.warnings]
    result = SiExtractionResult(
        channels=results, target_pct=settings.control.target_error_pct,
        settings={"workers": n, "workers_policy": policy, "window_mm": window_mm,
                  "extraction_target_pct": settings.control.target_error_pct, "t_r_s": t_r_s,
                  "waveform_error_pct_of_swing": proj.si.options.waveform_error_pct_of_swing,
                  "etch_top_width_reduction_mm_per_mm": settings.etch_top_width_reduction_mm_per_mm,
                  "etch_inner_base": settings.etch_inner_base, "kb_limit": settings.kb_limit,
                  "max_window_factor": settings.max_window_factor,
                  "max_subdivision_depth": settings.max_subdivision_depth,
                  "min_segment_mm": settings.min_segment_mm, "variation_share": settings.variation_share},
        versions={"coppernicus": coppernicus.__version__, "extractor": EXTRACTOR_VERSION},
        assumptions=list(ASSUMPTIONS) + list(stackup.assumptions)
        + [a for ch in results for a in ch.assumptions],
        warnings=stack_warn + [f"{ch.name}: {w}" for ch in results for w in ch.warnings],
        stats={"total_s": time.perf_counter() - t0, "channels": len(results),
               "legs": sum(len(ch.legs) for ch in results),
               "segments": sum(len(leg.segments) for ch in results for leg in ch.legs),
               **{k: sum(ch.counts.get(k, 0) for ch in results)
                  for k in ("solves", "distinct_cuts", "probes", "memory_hits", "disk_hits", "misses",
                            "writes", "write_errors")}},
        blocked=blocked, requested=names)
    doc = meshing.stamp(SI.si_summary(result, files), xsection.MESHER)
    summary_path = folder / f"{stem}_si_summary.json"
    doc["summary_file"] = summary_path.resolve().as_posix()
    text = json.dumps(C.jsonable(doc), indent=1, ensure_ascii=False, allow_nan=False)
    summary_path.write_text(text, encoding="utf-8")
    return json.loads(text)
