"""SI service (0.6): the channel proposal, the line extraction, the solve, the sweep and the netlist
export as plain documents, the one entry point of the CLI (``coppernicus si propose|extract|solve|
sweep|export``), the MCP server and the GUI (spec A1).

Functions, each taking an optional :class:`~coppernicus.service.session.Session` (boards opened
once and reused; a fresh one when None) and returning JSON-serialisable data with a unit in every
key name, or raising :class:`ServiceError` (``code``, ``message``, ``hint``):

* :func:`si_propose_channel`: Task 1.3's proposal from a net or a driver pin, with the
  ``si: channels:`` entry it suggests (nothing in it confirmed, validated as a project would load it);
* :func:`si_extract_estimate`: what an extraction would cost: per channel its legs, the distinct
  cuts at the default window, the relevance distance's cuts and the material ranges' solves, and how
  many are cached already;
* :func:`si_extract`: Task 1.5's line constants and Task 1.6b's discontinuities of each channel,
  each section's Z0 judged against the channel's limits and the extraction's accuracy
  (:mod:`coppernicus.signal_integrity`), the summary JSON, a CSV and a Z profile PNG per channel.

For service modules only (``service.si_sweep``; Step E review W I3), not a public API: the channel flow
:func:`load_channels` (the checks and plans: :class:`ChannelPlan`, a blocker :class:`ChannelBlocked`),
:func:`extraction_estimate`, :func:`prepare_channel` (a :class:`PreparedChannel`, with a sweep run's
:class:`RunHooks`) and :func:`run_corners`; the documents :func:`channel_document`,
:func:`channel_warnings`, :func:`pi_copper_warning`, :func:`threshold_lines`, :func:`write_error`,
:func:`file_bases`, :func:`flag_quick`; the IBIS look-ups :func:`uses_ibis`, :func:`ibis_files`; the set-up
:func:`project_stackup`, :func:`material_overrides`, :func:`project_settings`, :func:`resolve_workers`,
:func:`out_folder`, :func:`check_cancel`, :func:`too_large`; and the session's ``solving()`` lock.

Method (owner rulings of Task 1.8 and of its fix round):

* Nothing is classified silently: the reference nets are the channel's confirmed entries. Before
  anything is solved, every channel asked for is checked; a channel with a blocker is not extracted
  (it blocks only itself: its entry in the document gives its code, every blocker in the message,
  and the hint) and the others run; when every channel is blocked, one error names every blocker of
  every channel and nothing runs. Blockers: an unconfirmed reference net on a copper layer the
  channel uses (the proposal measures the copper of every net ``reference_nets`` names, whatever
  its name, within the window of the channel's copper; the message names the layer; on a layer the
  channel does not use it is a warning), a net with no entry for a layer and confirmed on none whose
  copper there lies under a stretch of the line on the first copper layer on that side with copper
  under that stretch (it acts as a reference: owner ruling FS-1, completed in Step D; coplanar copper
  and copper behind a nearer layer's copper stay neighbours; the net and the layer named), no
  confirmed reference at all, a series part on the channel whose value is not confirmed or not
  entered (``si_not_confirmed``); a confirmed series
  part whose Value on the board is no longer the one it was confirmed from, ``from_value``
  (``si_value_changed``, both Values named; a shunt part's: a warning); a pin, part, net or layer
  the channel cannot have, a reference net (confirmed or not) the board does not have or that is
  one of the channel's own nets (``si_channel_invalid``); the proposal's errors and ambiguities
  (broken copper, a duplicate reference, a parallel path: ``si_channel_blocked``; an unparseable or
  bead Value is settled by the confirmed value). Unconfirmed driver, receivers and shunt parts are
  warnings: the driver and receivers only say where the routes start and end, shunt parts are not
  used by the extraction. An engine error while one channel is estimated or extracted is that
  channel's entry (``solve_failed``, the channel named) and the others run; when no channel is
  left, one error names each.
* Verdicts: each section's Z0 with its estimate band against the channel's ``limits:
  {z0_min_ohm, z0_max_ohm}``; short stretches (under 0.1 mm, or flagged electrically short by the
  extractor) listed and never judged, except one under 0.1 mm that something blocks (not judged with
  the reason); an accuracy shortfall never a fail; without a Z0 limit nothing judged
  (:mod:`coppernicus.signal_integrity`).
* Edge time: ``si_extract``'s ``t_r_s`` reaches the extractor with ``si.options.
  waveform_error_pct_of_swing`` (its electrically-short rule); the CLI's ``si extract`` passes none
  (no edge is known before a driver model); ``solve_si`` passes the driver's.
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
* Files: the output folder is created before anything is solved (a file of its name is an input
  error); a channel's CSV and PNG are named by its name as a file name, and a name equal to an
  earlier channel's of the project (case aside) takes the first free ``_2``, ``_3``... (a warning
  says so), the same in a run of some of the channels.
* ``settings.copper_thickness_mm`` (a PI what-if) is not applied to SI: a warning says so.
* Workers (ruling 2): 1 in the packaged app whatever is asked; else the caller's count (at most
  the CPU count), else :func:`default_workers` (the CPUs but one, at most :data:`MAX_WORKERS`),
  lowered channel by channel to the solves of its largest cut that the memory budget then holds
  (``engine.si.memory_budget``, :func:`workers_for_memory`); a caller's count is kept, with a warning
  when it is over that. A channel with fewer than :data:`POOL_MIN_CUTS` cuts to solve is extracted in one
  process. The engine's default stays 1.
* A board without a stackup (no dielectric thickness and epsilon_r to cut with) is refused
  (``invalid_input``), whatever its format: nothing is guessed.
* The estimate counts the distinct cuts of each leg's sections at the default window (window
  growth and subdivision can add some) and those already in the extraction cache; with section
  merging, the relevance distance's cuts too (``relevance_cut_count``, ``relevance_to_solve_count``);
  with the material ranges (si extract's D6, on by default), their 2h solves: each cut carrying a cited
  dielectric or mask default, at both ends of its range and at its nominal, less those cached
  (``range_solves_count``, ``range_cached_count``; Step E review W I2); before a solve or a sweep at an
  accuracy target, the skin factors of its loss estimate (``loss_quick_solves_count``: its cuts on the 4h
  mesh; ``loss_solves_count``: the first cuts of each of its ``loss_situation_count`` layer situations in
  full; :mod:`coppernicus.engine.si.skin_situations`); at an accuracy target, the cells' calibration as an
  upper estimate (``calibration_4h_to_solve_count``, ``calibration_reps_to_solve_count``:
  :func:`extraction_estimate`);
  ``total_to_solve_count`` is the sum. ``quick`` counts the quick level's cuts (cached apart). Its time is
  :data:`SECONDS_PER_CUT` per solve counted (a 2h solve takes less), a figure measured on the
  synthetic boards of Tasks 1.5 and 1.8 (one process), not a bound. ``worker_memory_bytes`` is the
  memory one solve of its largest cut to solve is expected to take at the default window
  (:mod:`coppernicus.engine.si.solve_memory`); a grown window's cuts take more, and the extractor's
  pool admits them by their own. No extraction is refused as too large.
"""

from __future__ import annotations

import dataclasses
import functools
import json
import math
import os
import re
import time
import warnings
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

import coppernicus
from coppernicus import signal_integrity as SI
from coppernicus.engine import Cancelled, EngineError
from coppernicus.engine.meshing import session as meshing
from coppernicus.engine.si import channel as CH
from coppernicus.engine.si import extract as engine_extract
from coppernicus.engine.si import xsection
from coppernicus.engine.si.discontinuities import channel_discontinuities
from coppernicus.engine.si.extract import (
    CELL_BETA_SHARE,
    CELL_REPS,
    D_REL_THRESHOLD_PCT,
    EXTRACTOR_VERSION,
    HOLD_BOUND_PCT,
    QUICK_EVIDENCE,
    QUICK_TARGET_PCT,
    SEGMENTATION_FRACTION,
    TARGETS_PCT,
    BatchProgress,
    ExtractorSettings,
    JobProgress,
    cache_key,
    default_cache,
    extract_channel,
    hold_factors_text,
    merge_rules,
    relevance_cut_keys,
    variation_limit_pct,
)
from coppernicus.engine.si.group_lines import stretches_outside, with_covered
from coppernicus.engine.si.memory_budget import MemoryBudget, memory_budget
from coppernicus.engine.si.sections import PathCutter
from coppernicus.engine.si.solve_memory import ONE_PROCESS_FACTOR, cut_bytes
from coppernicus.engine.si.stackup import (
    DielectricOverride,
    MaterialOverrides,
    SiStackup,
    apply_overrides,
    board_si_stackup,
)
from coppernicus.engine.si.topology import (
    BARREL_KINDS,
    TOLERANCE_MM,
    TRACK_KINDS,
    NetGraph,
    TopologyError,
    net_graph,
)
from coppernicus.engine.si.topology import Path as NetPath
from coppernicus.engine.si.via_holes import JOINED_HOLES, ViaHole, via_holes
from coppernicus.engine.si.xsection_accuracy import VALIDATED_ESTIMATE_FACTOR, ErrorControl
from coppernicus.maps import safe_file_name, safe_name
from coppernicus.project import Project, ProjectError, ProjectWarning, SiChannel, propose_pairs
from coppernicus.results import (
    SiChannelResult,
    SiCornerWaves,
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
PROGRESS_EVERY_S = 10.0         # an extraction batch's lines: at most one per this many seconds (and per %)
SKIN_SECONDS_PER_NODE = 1e-5    # a skin factor, per predicted node of its finest mesh (13,000 to 717,000)
SKIN_4H_SECONDS_PER_NODE = 2e-5
TIME_LEFT_MIN_JOBS = 10         # its time left: only after this many jobs solved in the batch
TIME_LEFT_MIN_S = 30.0          # and this many seconds into it
EPS_MM = 1e-9
VALUE_ISSUES = ("unparseable_value", "bead_value")
TOO_LARGE_HINT = ("pass confirm_large: true to solve it anyway (ask the user first), or a slower edge or a "
                  "shorter stimulus")
TOO_LARGE_CONFIRMED_HINT = ("a slower edge or a shorter stimulus (confirm_large already lifted the run "
                            "budget to the estimate that was confirmed)")

HINTS = {
    E.SI_NOT_CONFIRMED: ("check each entry against `coppernicus si propose BOARD --driver REF.PIN`, then set "
                         "confirmed: true on it in the project file (si: channels: reference_nets, "
                         "series_parts); nothing unconfirmed is used"),
    E.SI_CHANNEL_INVALID: ("fix the channel in the project file: pins as REF.PIN on the channel's nets, "
                           "series_parts between two of its nets, reference nets and layers of the board"),
    E.SI_CHANNEL_BLOCKED: ("fix the board, or resolve the proposal's errors and ambiguities: `coppernicus si "
                           "propose BOARD --driver REF.PIN` lists them"),
    E.SI_VALUE_CHANGED: ("confirm the part again (D7): check its value against the Value now on the board "
                         "(`coppernicus si propose BOARD --driver REF.PIN` reads it), then set from_value to "
                         "that Value, the value to use, and confirmed: true in series_parts"),
    E.SOLVE_FAILED: ("check the channel's copper, stackup and reference nets (`coppernicus si propose BOARD "
                     "--driver REF.PIN` shows them)"),
    E.SOLVE_TOO_LARGE: TOO_LARGE_HINT,
    E.SI_IBIS_INVALID: ("check the channel's si.models entry, its component and package model and the buffer "
                        "names against the file (`coppernicus si ibis inspect FILE` lists them), or choose "
                        "another buffer; nothing is replaced silently"),
    E.SI_IBIS_NOT_IN_LIBRARY: ("import the model's file into the IBIS library this solve uses (`coppernicus "
                               "si ibis import FILE.ibs`, its .pkg comes with it), then solve again"),
}
PRIORITY = (E.SI_CHANNEL_INVALID, E.SI_CHANNEL_BLOCKED, E.SI_NOT_CONFIRMED, E.SI_VALUE_CHANGED,
            E.SOLVE_FAILED, E.SOLVE_TOO_LARGE, E.SI_IBIS_INVALID, E.SI_IBIS_NOT_IN_LIBRARY)

ASSUMPTIONS = (
    "Reference nets: only the channel's confirmed entries (A9); a net confirmed on any layer is reference "
    "copper wherever it lies in a cut (Task 1.4); an unconfirmed entry on a layer the channel uses blocks "
    "the channel. A net with no entry for a layer (confirmed on none) blocks it too when its copper there "
    "lies under a stretch of the line on the first copper layer on that side (above or below, in the "
    "stackup's order) with copper under that stretch (the track's centre-line over it, seen from above, "
    f"more than {TOLERANCE_MM:g} mm): it acts as a reference (the extraction holds every conductor not "
    "the line's at 0 V); a gap in a nearer layer's copper exposes the copper behind it. "
    "Copper measured for this: every other net's filled zones, and the ground/power nets' tracks, pads "
    "and vias; another signal net's tracks and pads, copper on the line's own layer (coplanar) and copper "
    "behind a nearer layer's copper are neighbours.",
    "Legs: per net the shortest copper path from the pin the channel enters it by to each pin it leaves "
    "it by, split at branch points; each leg is extracted once. A route is its legs end to end, a series "
    "part a zero-length marker between two (its length and parasitics are not in the line).",
    "Z0 verdict: each section's Z0 with its estimated extraction error, the band Z0 x (1 +- estimate/100), "
    "against the channel's z0_min_ohm / z0_max_ohm: inside passes, outside fails, across a limit or "
    "without a reliable estimate not judged. The estimate is not a guaranteed bound (validated at "
    f"{VALIDATED_ESTIMATE_FACTOR:g} x the true error or more on 9 LordOfTheOhms cuts, the S1 rerun of the "
    "line-scoped estimate); without a Z0 limit nothing is judged.",
    "Short stretches: a section under 0.1 mm (about 0.6 ps at an effective permittivity of about 3, "
    "electrically short for edges of 100 ps and slower) or flagged electrically short by the extractor is "
    "listed with its length and estimate and never judged; but a section under 0.1 mm that something "
    "blocks (its variation not measured, no reference, ...) is not judged with the reason and holds its "
    "channel's verdict (never hidden as a short stretch).",
    "Accuracy: each section's estimate against si.options.extraction_error_pct, length-weighted (the "
    "extractor's accuracy() of each leg); reported, never a fail. Its headline extraction_err_pct is the "
    "largest estimate among the sections within or above the target only: short stretches (each listed "
    "with its own estimate) and sections without a reliable estimate are not in it.",
)


class WorkerCount(int):
    """A process count that knows whether the caller ``given`` it (:func:`resolve_workers`): a default one is
    lowered to what the memory holds, a given one is kept and warned about (:func:`workers_for_memory`; a
    plain int counts as given)."""
    given = True

    @classmethod
    def default(cls, n: int) -> "WorkerCount":
        out = cls(n)
        out.given = False
        return out


def default_workers() -> Tuple[int, str]:
    """The extraction's process count when the caller gives none, before the memory lowers it, and the policy
    that chose it."""
    from coppernicus import bootstrap_triangle
    if bootstrap_triangle.frozen():
        return 1, "1: the packaged app extracts in its own process (no process pool in a frozen app)"
    n = max(1, min(MAX_WORKERS, (os.cpu_count() or 1) - 1))
    return n, (f"{n}: the CPUs but one, at most {MAX_WORKERS}, fewer where the memory budget does not hold "
               f"that many solves of a channel's largest cut; a channel with fewer than {POOL_MIN_CUTS} cuts "
               "to solve is extracted in one process")


def workers_for_memory(asked: int, cuts_to_solve: int, solve_bytes: float,
                       budget: Optional[MemoryBudget] = None) -> Tuple[int, str, Optional[str]]:
    """(the processes a channel's extraction uses, why, a warning or None). ``asked``: the count of
    :func:`resolve_workers`; ``solve_bytes``: the memory one solve of the channel's largest cut to solve is
    expected to take; ``budget``: the memory the extraction may take (None: read now,
    ``engine.si.memory_budget``), of which the main process keeps a part. A default count is lowered to the
    solves that fit in the rest (at least one); a given count (:class:`WorkerCount`) is kept and warned about
    when it is over."""
    given = getattr(asked, "given", True)
    budget = memory_budget() if budget is None else budget
    room = math.inf if budget.solves_bytes is None else budget.solves_bytes
    each = f"the largest cut's solve takes about {solve_bytes / 2 ** 30:.2g} GB"
    one_more = (f" (up to {ONE_PROCESS_FACTOR:g} times that in one process)" if ONE_PROCESS_FACTOR > 1.0
                else "")
    fit = asked if solve_bytes <= 0 or room == math.inf else max(1, int(room // solve_bytes))
    n = int(asked)
    if cuts_to_solve < POOL_MIN_CUTS:
        n, why = 1, f"fewer than {POOL_MIN_CUTS} cuts to solve"
    elif n > fit and not given:
        n, why = fit, f"chosen from the memory: {each}; the CPUs would allow {int(asked)}"
    elif given:
        why = "given by the caller"
    elif n == 1:
        why = "this machine or the packaged app runs one"
    else:
        why = (f"the CPUs but one, at most {MAX_WORKERS}; {each}"
               + ("" if room == math.inf else ", which the memory budget holds"))
    warning = None
    if n > fit:
        warning = (f"{n} workers asked: {each}, and the {budget.text} holds {fit} at a time; the extractor "
                   f"runs the heavy cuts fewer at a time (leave the count out, or give at most {fit})")
    elif solve_bytes * (ONE_PROCESS_FACTOR if n == 1 else 1.0) > room:
        warning = (f"{each}{one_more}, and the {budget.text} does not hold it: the extraction may be slow "
                   "(memory swapped to disk)")
    return n, why, warning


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
    proposal = _proposal(b, p)
    missing = _no_stackup(b, window_mm, p.reference_window_mm)
    if missing is not None:                # after the errors, ambiguities and warnings, before the info
        at = next((k for k, i in enumerate(proposal.issues) if i["severity"] == CH.INFO),
                  len(proposal.issues))
        proposal.issues.insert(at, missing)
    doc = SI.proposal_doc(proposal, b.name)
    if found := _proposed_pair(b.nets(), doc["nets"], doc["project_entry"]["name"]):
        doc["pair"] = found
    try:                                   # what we suggest must load as the user would paste it
        Project.from_dict({"board": b.name, "si": {"channels": [doc["project_entry"]]}})
    except ProjectError as e:
        raise ServiceError(E.INTERNAL_ERROR, f"the suggested project entry does not load: {e}",
                           "this is a bug in Coppernicus: please report it with the command you "
                           "ran") from None
    return json.loads(json.dumps(C.jsonable(doc), ensure_ascii=False, allow_nan=False))


def _proposed_pair(board_nets: Sequence[str], channel_nets: Sequence[str],
                   channel: str) -> Optional[Dict[str, Any]]:
    """The differential pair that a net of the proposed channel looks to be half of, by its name
    (:func:`coppernicus.project.propose_pairs`): the other net and the ``si: pairs:`` entry to paste,
    ``confirmed`` false; None when no net does. ``p`` and ``n`` name channels: this side's is the
    proposed one, the other side's the one its own proposal names after its net."""
    pairs = propose_pairs(board_nets)
    for net in channel_nets:
        for p, n in pairs:
            if net in (p, n):
                other = n if net == p else p
                ends = {"p": channel, "n": other} if net == p else {"p": other, "n": channel}
                return {"other_net": other,
                        "entry": {"name": p[:-1].rstrip("_") or p, **ends, "confirmed": False}}
    return None


def _no_stackup(board, window_mm: Optional[float], used_mm: float) -> Optional[Dict[str, Any]]:
    """The proposal's warning for a board without a stackup (no dielectric thickness and
    epsilon_r: ``si extract`` refuses it, :func:`project_stackup`): KiPI's made-up thicknesses then set the
    default reference window; None for a board with one."""
    try:
        if board_si_stackup(board).dielectrics:
            return None
        why = "no stackup in the board file"
    except EngineError as e:
        why = f"the board's stackup could not be read ({e})"
    fix = "set the stackup in KiCad (Board Setup, Physical Stackup) and save the board"
    if window_mm is None:
        text = (f"{why}: the reference window ({used_mm:g} mm) comes from made-up thicknesses; give "
                f"--window-mm, or {fix}; si extract refuses this board until then")
    else:
        text = f"{why}: the reference window is the one given ({used_mm:g} mm); si extract refuses this " \
               f"board until you {fix}"
    return {"kind": "no_stackup", "severity": CH.WARNING, "message": text, "net": "", "items": [],
            "layer": None, "x_mm": None, "y_mm": None}


# ---------------------------------------------------------------------- the plan of a channel

@dataclass
class _Leg:
    index: int
    net: str
    graph: NetGraph
    path: NetPath
    start: str
    end: str


def leg_of(index: int, graph: NetGraph, path: NetPath) -> _Leg:
    return _Leg(index, graph.net, graph, path, _node_text(graph, path.nodes[0]),
                _node_text(graph, path.nodes[-1]))


@dataclass
class ChannelPlan:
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
    #: 0.7.0: the confirmed parts across the pair this channel is a line of (``propose_channel``'s)
    across_parts: List[CH.Part] = field(default_factory=list)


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


class ChannelBlocked(Exception):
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
        raise ChannelBlocked(E.SI_CHANNEL_BLOCKED,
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
        raise ChannelBlocked(E.SI_CHANNEL_BLOCKED, f"net {g.net}: the copper paths from {entry} to "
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


def _listed_nets(ch: SiChannel) -> List[str]:
    """Every net the channel's ``reference_nets`` names, confirmed or not, in the order written."""
    refs = ch.reference_nets
    entries = [r for v in refs.values() for r in v] if isinstance(refs, dict) else list(refs)
    return list(dict.fromkeys(r.net for r in entries))


def _check_references(ch: SiChannel, layer_names: Sequence[str], board_nets: set,
                      bad: Callable[[str, str], None]):
    """The checks that need no proposal: layers of the board, a confirmed reference at all, every
    net named (confirmed or not) on the board. Returns the confirmed reference nets."""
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
    for n in sorted(set(_listed_nets(ch)) - board_nets):
        bad(E.SI_CHANNEL_INVALID, f"reference net {n}{'' if n in every else ' (not confirmed)'} is not on "
            "the board")
    return conf


def _check_reference_use(ch: SiChannel, prop: CH.ChannelProposal, bad: Callable[[str, str], None],
                         warnings: List[str]) -> None:
    """An unconfirmed reference net on a layer the channel uses blocks the channel, naming the
    layer; elsewhere it is a warning. A layer is used when the proposal finds that net's copper on it
    within the window of the channel's copper (``overlap_length_mm`` > 0). The overlap is measured
    for every net ``reference_nets`` names, whatever its name (``propose_channel``'s
    ``measure_nets``; :attr:`~coppernicus.engine.si.channel.ChannelProposal.overlaps`), not only for
    the nets the seed calls ground or power. In the per-layer form a confirmed net is reference
    copper wherever it lies (Task 1.4), so a layer it is used on with no confirmed entry for it there
    blocks too: deleting an unconfirmed entry is no way around it."""
    measured = {(layer, net): mm for layer, net, mm in prop.overlaps}
    overlap = {k: mm for k, mm in measured.items() if mm > 0}
    unconf = ch.unconfirmed_reference_nets()
    if isinstance(unconf, dict):
        pairs = [(n, layer) for layer, nets in unconf.items() for n in nets]
    else:                                  # one list for every layer: each layer its copper is on
        pairs = []
        for n in unconf:
            pairs += [(n, lay) for lay in sorted(lay for lay, net in overlap if net == n)] or [(n, None)]

    def none_there(n: str, layer: Optional[str]) -> str:
        where = [lay for lay, net in measured if net == n and (layer is None or lay == layer)]
        if where:                          # copper in the window, along none of the centre-lines
            return (f"its copper on {', '.join(where)} lies within the window of the channel's copper but "
                    "within the window of none of its track centre-lines")
        return (f"no copper of it on {layer} within the window of the channel's copper" if layer is not None
                else "no copper of it within the window of the channel's copper on any layer")
    for n, layer in pairs:
        used = overlap.get((layer, n))
        if used:
            bad(E.SI_NOT_CONFIRMED, f"reference net {n} on {layer} is not confirmed and the channel runs "
                f"within its window there ({used:.4g} mm of the channel's centre-lines): confirm it on "
                f"{layer} or take it off")
        elif layer is not None:
            warnings.append(f"reference net {n} on {layer} is not confirmed; not used: "
                            f"{none_there(n, layer)}")
        else:
            warnings.append(f"reference net {n} is not confirmed; not used: {none_there(n, None)}")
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


def _through_a_via_hole(board, confirmed, layer: str, net: str, line_layer: str, points: Sequence[tuple]
                        ) -> Optional[ViaHole]:
    """The clearance hole of a via, or of a few grown together (``engine.si.via_holes``), in the plane of a
    net ``confirmed`` as a reference, but for which the stretch ``points`` of a line on ``line_layer`` would
    not face ``net`` on ``layer``; None: no such hole. The plane is on a layer in between, or on ``layer``
    itself around a via of ``net``."""
    stack = board.layers()
    names = [lay.name for lay in stack]
    a, b = names.index(line_layer), names.index(layer)
    for k in range(min(a, b), max(a, b) + 1):
        planes = confirmed.get(names[k], ()) if isinstance(confirmed, dict) else confirmed
        if k == a or not planes:
            continue
        hole = via_holes(board.snapshot).around(stack[k].id, planes, points)
        if hole is not None and (k != b or net in hole.nets):
            return hole
    return None


def _check_unlisted_references(ch: SiChannel, prop: CH.ChannelProposal, own: set,
                                bad: Callable[[str, str], None], board, warnings: List[str]) -> None:
    """A net with no entry in ``reference_nets`` for a layer (in the one-list form: not listed at
    all) and confirmed on no layer blocks the channel (``si_not_confirmed``, naming the net and the
    layer) when its copper there lies under a stretch of the channel's line on the first copper layer
    on that side with copper under that stretch (owner ruling FS-1 of the Step C fix wave, completed
    by the Step D coordinator's note): it acts as a reference for that stretch, as the extraction
    holds every conductor not the line's at 0 V, so it is classified by the user, never silently.
    Under the line: :attr:`~coppernicus.engine.si.channel.ChannelProposal.covers` (track centre-lines
    over that copper, seen from above, walking outward from the track's layer in the stackup's order,
    a stretch covered on a nearer layer shielded from the layers beyond). Copper on the line's own
    layer (coplanar) or behind a nearer layer's copper stays a neighbour. A net listed unconfirmed for
    that layer, or confirmed on any, is left to :func:`_check_reference_use` (one blocker per net).

    Not where the copper is only seen through a via's clearance hole in a confirmed plane
    (:func:`_through_a_via_hole`): the net is no reference there either, and one warning gives the places."""
    conf = ch.confirmed_reference_nets()
    confirmed = {n for v in conf.values() for n in v} if isinstance(conf, dict) else set(conf)
    unconf = ch.unconfirmed_reference_nets()
    under: Dict[Tuple[str, str], List[Tuple[str, float]]] = {}
    seen: Dict[Tuple[str, str], List[float]] = {}          # through a via's hole: the lengths
    joined = False                                         # one of them of holes grown together
    for (layer, net, line_layer, mm), places in zip(prop.covers, prop.cover_lines):
        entered = net in (unconf.get(layer, ()) if isinstance(unconf, dict) else unconf)
        if net in confirmed or entered or net in own:
            continue
        lengths = [math.fsum(map(math.dist, p, p[1:])) for p in places]
        holes = [_through_a_via_hole(board, conf, layer, net, line_layer, p) for p in places]
        if holes and None not in holes:
            joined = joined or any(len(x.items) > 1 for x in holes)
            seen.setdefault((layer, net), []).extend(lengths)
            continue
        under.setdefault((layer, net), []).append((line_layer, mm))
    for (layer, net), lines in under.items():
        where = " and ".join(f"{lay} ({mm:.4g} mm of its centre-line)" for lay, mm in lines)
        elsewhere = [lay for lay, nets in unconf.items() if net in nets] if isinstance(unconf, dict) else []
        listed = f" (listed unconfirmed under {', '.join(elsewhere)} only)" if elsewhere else ""
        bad(E.SI_NOT_CONFIRMED, f"net {net} on {layer} is not a reference net of the channel{listed}, but "
            f"its copper lies under the channel's line on {where} (the first copper layer with copper under "
            f"that stretch on its side): it acts as a reference there (the extraction would hold it at 0 V); "
            f"add it under reference_nets for {layer} and confirm it, or move its copper")
    if seen:
        names = ", ".join(f"{net} on {layer}" for layer, net in seen)
        every = [mm for mine in seen.values() for mm in mine]
        warnings.append(
            f"{len(every)} place(s) of the channel's line, {math.fsum(every):.3g} mm of its centre-line in "
            f"all, lie over the clearance hole of a via in a reference plane and see {names} through it: "
            "no confirmed plane there, and that copper is not taken as a reference. The line's sections "
            "there hold it at 0 V as any other copper; in a crosstalk or pair run the stretch is no coupled "
            "line, as at a via (for crosstalk its noise is in the estimate for the pads and vias)"
            + (f"; {JOINED_HOLES}" if joined else ""))


def _value_changed(confirmed_from: str, board_value: str) -> bool:
    """Whether a part confirmed from the Value ``confirmed_from`` (its ``from_value``) now has
    another Value on the board (D7: a confirmation of one Value is not one of another). The text
    is compared (a bead's Value never parses), spaces at the ends aside; an entry with no
    ``from_value`` recorded has nothing to compare (a warning, :func:`_plan`)."""
    a, b = (confirmed_from or "").strip(), (board_value or "").strip()
    return bool(a) and a != b


def _value_text(v) -> str:
    units = (("resistance_ohm", "ohm"), ("capacitance_f", "F"), ("inductance_h", "H"))
    return next((f"{k} {getattr(v, k):g}" for k, _ in units if getattr(v, k) is not None), "no value")


def _plan(board, ch: SiChannel, window_mm: Optional[float], across_parts: Sequence[str] = ()
          ) -> Tuple[Optional[ChannelPlan], List[Tuple[str, str]]]:
    """The channel's legs and routes, or its blockers ``(code, text)`` (module docstring). ``across_parts``
    (references): the parts between this line and a differential pair's other one, for a caller that has
    checked that the user confirmed them (``si_pair``): not crossed, kept in the plan, which
    :func:`prepare_channel` reads. Any other part to another line blocks as before."""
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
        prop = CH.propose_channel(board, driver=ch.driver.pin, window_mm=window_mm,
                                  measure_nets=[n for n in _listed_nets(ch) if n in board_nets],
                                  across_parts=across_parts)
    except CH.ChannelError as e:
        bad(E.SI_CHANNEL_INVALID, f"driver {ch.driver.pin}: {e}")
        return None, problems
    _check_reference_use(ch, prop, bad, warnings)
    nets = list(ch.nets) or list(prop.nets)
    for n in nets:
        if n not in board_nets:
            bad(E.SI_CHANNEL_INVALID, f"net {n} is not on the board")
    own = set(nets) | set(prop.nets)               # the listed nets and the walk's
    for n in _listed_nets(ch):
        if n in own:
            bad(E.SI_CHANNEL_INVALID, f"reference net {n} is one of the channel's own nets: a line is not "
                f"its own reference; take {n} off reference_nets")
    _check_unlisted_references(ch, prop, own, bad, board, warnings)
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
        elif _value_changed(v.from_value, p.from_value):
            bad(E.SI_VALUE_CHANGED, f"series part {p.ref}'s Value on the board is now "
                f"{p.from_value.strip() or '(empty)'}; it was confirmed from {v.from_value.strip()} "
                f"({_value_text(v)}): check its value and confirm it again")
        else:
            if not (v.from_value or "").strip() and (p.from_value or "").strip():
                warnings.append(f"series part {p.ref} was confirmed with no from_value: its Value on the "
                                f"board, {p.from_value.strip()}, is not recorded as confirmed (D7); check "
                                f"its value ({_value_text(v)}) and add from_value: {p.from_value.strip()}")
            parts.append(SiSeriesPart(p.ref, tuple(p.nets), tuple(p.pins), v.from_value,
                                      v.resistance_ohm, v.capacitance_f, v.inductance_h,
                                      board_value=p.from_value))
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
    on_board = {p.ref: p for p in prop.shunt_parts + prop.series_parts}
    for ref, v in ch.shunt_parts.items():
        if not v.confirmed:
            warnings.append(f"shunt part {ref} is not confirmed (shunt parts are not used by the extraction)")
        elif ref in on_board and _value_changed(v.from_value, on_board[ref].from_value):
            warnings.append(f"shunt part {ref}'s Value on the board is now "
                            f"{on_board[ref].from_value.strip() or '(empty)'}; it was confirmed from "
                            f"{v.from_value.strip()} ({_value_text(v)}): confirm it again before a "
                            "simulation (shunt parts are not used by the extraction)")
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
    plan = ChannelPlan(ch.name, nets, ch.driver.pin, [r.pin for r in ch.receivers], parts, refs,
                       issues=issues, warnings=warnings, z0=ch.limits.z0(),
                       across_parts=list(prop.across_parts))
    try:
        _routes(plan, graphs, prop.nets[0], net_of)
    except ChannelBlocked as b:
        return None, [(b.code, b.text)]
    return plan, []


def _routes(plan: ChannelPlan, graphs: Dict[str, NetGraph], driver_net: str, net_of) -> None:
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
            raise ChannelBlocked(E.SI_CHANNEL_INVALID, f"receiver {rx} on {net} is not reached from the "
                                 "driver through the confirmed series parts")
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
                    raise ChannelBlocked(E.SI_CHANNEL_BLOCKED, f"net {chain[k + 1]} is entered by two parts")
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

#: ``target_pct`` asking for the full level explicitly, whatever the project's ``si.options.target_pct``
#: (owner ruling 2026-12-17: the full level stays the reference, reachable from every surface; ``--full``)
FULL_LEVEL_PCT = 0


def check_level(quick: bool, super_quick: bool, target_pct: Optional[float] = None) -> None:
    """``quick`` and ``super_quick`` together, or either with an accuracy target ``target_pct`` (or with
    :data:`FULL_LEVEL_PCT`, the full level asked): a ServiceError (two levels); a target that is neither
    :data:`FULL_LEVEL_PCT` nor one of ``engine.si.extract.TARGETS_PCT``: a ServiceError."""
    if quick and super_quick:
        raise ServiceError(E.INVALID_INPUT, "quick and super quick are two extraction levels: choose one",
                           "run with quick (a pessimistic estimate per section, judged) or super quick "
                           "(indicative values, no verdict), not both")
    if target_pct is not None:
        if isinstance(target_pct, bool) or not isinstance(target_pct, (int, float)) \
                or (float(target_pct) not in TARGETS_PCT and float(target_pct) != FULL_LEVEL_PCT):
            raise ServiceError(E.INVALID_INPUT, f"accuracy target {target_pct!r} %: the target is one of "
                               f"{', '.join(f'{t:g}' for t in TARGETS_PCT)} % ({FULL_LEVEL_PCT}: the full "
                               "level, no target)",
                               f"give {TARGETS_PCT[0]:g} (the 2 and 1 % targets are not built yet), or "
                               f"{FULL_LEVEL_PCT} for the full level")
        if quick or super_quick:
            what = "the full level" if float(target_pct) == FULL_LEVEL_PCT else "the accuracy target"
            raise ServiceError(E.INVALID_INPUT, f"{what} is its own extraction level: not with "
                               f"{'quick' if quick else 'super quick'}",
                               "run with the target (rise-time cells, each judged), the full level, quick "
                               "or super quick: one of them")


def run_target(project: Project, quick: bool = False, super_quick: bool = False,
               target_pct: Optional[float] = None) -> Optional[float]:
    """The accuracy target a run takes (0.6.x Task 3.2): ``target_pct`` when given (None for
    :data:`FULL_LEVEL_PCT`: the full level asked, whatever the project sets), else the project's
    ``si.options.target_pct`` for a run that asks no level (neither quick nor super quick), else None."""
    check_level(quick, super_quick, target_pct)
    if target_pct is not None:
        return None if float(target_pct) == FULL_LEVEL_PCT else float(target_pct)
    if quick or super_quick:
        return None
    t = project.si.options.target_pct
    return None if t is None else float(t)


def project_settings(project: Project, quick: bool = False, super_quick: bool = False,
                     target_pct: Optional[float] = None) -> ExtractorSettings:
    """The extractor's settings from the project; ``quick``: the quick level (Task sectmerge, opt-in);
    ``super_quick``: the super quick level (owner ruling 2026-12-07, opt-in; not with ``quick``);
    ``target_pct``: the accuracy target (0.6.x Task 3.2, :func:`run_target`: the project's
    ``si.options.target_pct`` when no level is asked)."""
    target = run_target(project, quick, super_quick, target_pct)
    o, k = project.si.options, project.si.materials.copper.etch_top_width_reduction_mm_per_mm
    return ExtractorSettings(etch_top_width_reduction_mm_per_mm=float(k or 0.0), quick=bool(quick),
                             super_quick=bool(super_quick),
                             control=ErrorControl(target_error_pct=float(o.extraction_error_pct)),
                             max_window_factor=float(o.max_window_factor),
                             merge_tolerance_pct=float(o.merge_tolerance_pct),
                             quick_error_pct=float(o.quick_error_pct), target_pct=target)


def _target(settings: ExtractorSettings) -> Optional[float]:
    """The target the sections are judged against: the accuracy target's (``target_pct``) on a target run,
    the quick level's own (``quick_error_pct``) on a quick run, none on a super quick run (nothing is
    judged), else the extraction's (``control.target_error_pct``)."""
    if settings.super_quick:
        return None
    if settings.target_pct is not None:
        return float(settings.target_pct)
    return float(settings.quick_error_pct if settings.quick else settings.control.target_error_pct)


def target_mode_text(target_pct: float, pct: float) -> str:
    """The mode line of an accuracy-target run (0.6.x Task 3.2): the target and the cell rule."""
    return (f"target {target_pct:g} %: rise-time cells of at most {SEGMENTATION_FRACTION:g} t_r of delay "
            f"(a single piece may be longer), closed earlier when their averaging bound would pass "
            f"{CELL_BETA_SHARE * pct:.3g} % of the swing (t_r: the driver's edge or the stimulus'); each "
            "cell's Z0 judged as its average ± its stated error, its pieces' extremes shown, not judged; a "
            "channel without an edge time runs the "
            "quick level instead and says so")


def extraction_mode(project: Project, quick: bool = False, super_quick: bool = False,
                    target_pct: Optional[float] = None) -> Dict[str, Any]:
    """The extraction's mode and the target in use (owner ruling 2026-12-05): ``{mode, target_pct,
    target_default, target_key, text}``, in every document (``extraction_mode``) and its text and page; the
    super quick level (owner ruling 2026-12-07): no target (None) and no verdict; an accuracy target (0.6.x
    Task 3.2, :func:`run_target`): mode "target", the cell rule in the text and ``cell_rule``."""
    if super_quick:
        return {"mode": "super_quick", "target_pct": None, "target_default": None, "target_key": None,
                "text": "super quick: no target and no verdict, indicative values only (8h and 4h solves at "
                        "a fixed window)"}
    target = run_target(project, quick, super_quick, target_pct)
    if target is not None:
        pct = float(project.si.options.waveform_error_pct_of_swing)
        return {"mode": "target", "target_pct": target, "target_default": False,
                "target_key": "si.options.target_pct", "text": target_mode_text(target, pct),
                "cell_rule": {"max_delay_fraction_of_t_r": SEGMENTATION_FRACTION,
                              "beta_pct_of_swing": CELL_BETA_SHARE * pct}}
    settings = project_settings(project, quick, target_pct=target_pct)
    target = _target(settings)
    key = "quick_error_pct" if quick else "extraction_error_pct"
    default = target == (QUICK_TARGET_PCT if quick else getattr(type(project.si.options)(), key))
    text = (f"{'quick' if quick else 'full'}: target {target:g} % ({'default' if default else 'set'})"
            + (", per-section estimate, pessimistic" if quick else ""))
    return {"mode": "quick" if quick else "full", "target_pct": target, "target_default": default,
            "target_key": f"si.options.{key}", "text": text}


def material_overrides(materials, *, only_set: bool = False) -> MaterialOverrides:
    """``si.materials`` (or a stackup variant's ``materials``) as the engine's MaterialOverrides: each
    dielectric's epsilon_r and loss tangent, the mask's epsilon_r, the copper's resistivity and tempco (for
    service modules). ``only_set``: only the dielectrics that set epsilon_r or loss_tangent (a variant's
    entry may set only a thickness)."""
    m = materials
    return MaterialOverrides(
        dielectrics=tuple(DielectricOverride(tuple(d.between), d.epsilon_r, d.loss_tangent)
                          for d in m.dielectrics
                          if not only_set or d.epsilon_r is not None or d.loss_tangent is not None),
        solder_mask_epsilon_r=m.solder_mask.epsilon_r, copper_resistivity_ohm_m=m.copper.resistivity_ohm_m,
        copper_tempco_per_k=m.copper.tempco_per_k)


def project_stackup(board, project: Project, name: str) -> SiStackup:
    """The board's SI stackup with the project's ``si.materials`` overrides (for service modules); a
    board without one, or overrides it cannot take, is a ServiceError."""
    try:
        stackup = board_si_stackup(board)
    except EngineError as e:
        raise ServiceError(E.BOARD_UNREADABLE, f"{board.name}: the stackup could not be read: {e}",
                           "check the board file in KiCad") from None
    if not stackup.dielectrics:
        raise ServiceError(E.INVALID_INPUT, f"{board.name} has no stackup: SI needs each dielectric's "
                           "thickness and epsilon_r", "set the board's stackup in KiCad (Board Setup, "
                           "Physical Stackup) and save the board; nothing is guessed")
    overrides = material_overrides(project.si.materials)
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


def _failed(name: str, e: Exception) -> Dict[str, Any]:
    """A channel whose extraction (or estimate) failed in the engine: its error entry, as
    :func:`_blocked`'s (``solve_failed``, the channel named); the other channels run."""
    return {"name": name, "code": E.SOLVE_FAILED, "message": f"{name}: {e}", "hint": HINTS[E.SOLVE_FAILED]}


OWN_TEXT = (E.SOLVE_FAILED, E.SOLVE_TOO_LARGE)       # entries whose message names the channel already
OWN_HINT = (E.SOLVE_TOO_LARGE, E.SI_IBIS_INVALID, E.SI_IBIS_NOT_IN_LIBRARY)   # entries with their own hint


#: The hint of a channel that does not bias its ECL driver (:func:`_ecl_levels`).
ECL_BIAS_HINT = (
    "confirm the part that biases the line under the channel's shunt_parts: a resistor to a confirmed "
    "reference net goes to 0 V, one to another net needs its rail_v (the supply of a Thevenin pair, or the "
    "termination voltage). rail_v is the same at every corner: if it follows the driver's supply, run the "
    "typ corner only (driver: corners: [typ])")


def _none_left(path: Path, entries: Sequence[Dict[str, Any]], verb: str = "extracted") -> ServiceError:
    """The one error when no channel asked for is left (each blocked or failed): every entry's
    message, the code the first of :data:`PRIORITY` among them, the hint covering each code
    (``verb``: what the run does, "extracted" or "solved")."""
    codes = {b["code"] for b in entries}
    text = " ".join(f"{b['message'] if b['code'] in OWN_TEXT else b['name'] + ': ' + b['message']}."
                    for b in entries)
    own = {b["code"]: b["hint"] for b in entries if b["code"] in OWN_HINT}   # it says which limit or file
    blocked = [b["hint"] for b in entries if b["code"] == E.SI_CHANNEL_BLOCKED]
    if ECL_BIAS_HINT in blocked:           # an ECL driver without its bias: the board is not what to fix
        own[E.SI_CHANNEL_BLOCKED] = " Also: ".join(dict.fromkeys(
            h if h == ECL_BIAS_HINT else HINTS[E.SI_CHANNEL_BLOCKED] for h in blocked))
    return ServiceError(next(c for c in PRIORITY if c in codes),
                        f"{path.name}: SI channel(s) not {verb}. {text}",
                        " Also: ".join(own.get(c, HINTS[c]) for c in PRIORITY if c in codes))


def load_channels(project_path, channels: Optional[Sequence[str]], session: Session, *, one: bool = False,
          verb: str = "export", across_parts: Optional[Mapping[str, Sequence[str]]] = None):
    """The project, its board, the channels asked for (every one when None, in order), the plans
    of those that can be extracted, the blocked ones (:func:`_blocked`) and the project loader's
    warnings (Project.load's Python warnings are kept for the document, never issued: Step D); when
    every channel is blocked, one ServiceError names every blocker of every channel. ``one``: exactly
    one channel is wanted (``verb`` what it is wanted for, in the refusal); none named on a project of
    several is refused before any is planned. ``across_parts``: channel name -> :func:`_plan`'s."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ProjectWarning)
        path, project, _, entry = session._open_project(project_path)
    if path is None:                       # a project never saved (the app's, in memory): its messages and
        path = entry.path                  # file names take the board file's name and stem
    load_warnings = [f"{path.name}: {w}" for w in project.load_warnings]
    board = entry.board
    known = [c.name for c in project.si.channels]
    if not known:
        raise ServiceError(E.INVALID_INPUT, f"{path.name}: no SI channel in the project (si: channels:)",
                           "run `coppernicus si propose BOARD --driver REF.PIN`, paste its entry under si: "
                           "channels: and confirm it")
    names = list(dict.fromkeys(str(n) for n in channels)) if channels else known
    if one and len(names) != 1:
        raise ServiceError(E.INVALID_INPUT, f"{path.name}: name the channel to {verb} (its channels: "
                           f"{', '.join(known)})", "give channel (--channel NAME)")
    unknown = [n for n in names if n not in known]
    if unknown:
        raise ServiceError(E.INVALID_INPUT, f"{path.name}: no SI channel named {', '.join(unknown)}",
                           f"the project's channels: {', '.join(known)}")
    plans, blockers = [], []
    for n in names:
        try:
            plan, problems = _plan(board, project.si.channel(n), project.si.options.window_mm,
                                   (across_parts or {}).get(n, ()))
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
    return path, project, board, names, plans, [_blocked(n, ps) for n, ps in blockers], load_warnings


def extraction_estimate(board, plan: ChannelPlan, stackup: SiStackup, settings: ExtractorSettings, window_mm,
                        cache, max_workers: int, *, cancelled: Cancel = None,
                        cutters: Optional[Dict[int, PathCutter]] = None, material_ranges: bool = False,
                        no_edge: bool = False, loss_seen: Optional[set] = None,
                        budget: Optional[MemoryBudget] = None,
                        covered: Optional[Mapping[int, Sequence[Any]]] = None) -> Dict[str, Any]:
    """The channel's extraction estimate (module docstring "estimate"; for service modules). Each leg's
    sections at the window are walked by a PathCutter (``channel_sections`` there, the same result);
    ``cutters`` (optional): a leg's PathCutter already there is used as it is (no second walk: a PathCutter
    keeps its walks), a new one is put there by leg index, for the extraction to reuse and free.
    ``cancelled()`` is asked inside the walks (the engine's Cancelled). Besides the cuts: the relevance
    distance's cuts (section merging: full extractions, shared by every channel with that layer situation)
    and, with ``material_ranges`` (si extract's D6 ranges), the 2h solves of the ranges (Step E review W I2;
    ``engine.si.variants.range_solves``), each from cache keys only; ``total_to_solve_count`` is their sum.
    At an accuracy target also the cells' calibration (``calibration_4h_to_solve_count``,
    ``calibration_reps_to_solve_count``): the cells, and so their representatives, are known only from the 8h
    profile, so every piece's middle cut is counted once as a quick representative and, where a leg can have a
    cell of more than CELL_REPS pieces (more pieces than that, or a section that is not uniform), once on the
    4h mesh; and ``window_growth_to_solve_count``, the 8h cuts of sections whose window is certain to grow
    (``engine.si.extract.target_growth``). The counts and ``time_s`` are then the expected ones;
    ``total_to_solve_max_count`` and ``time_max_s`` are the upper ones, with every window grown to its cap and
    every non-uniform piece split to the limit, cached solves not taken off (None at the other levels).
    ``max_workers``: :func:`resolve_workers`' count, which :func:`workers_for_memory` keeps or lowers
    (``workers``, ``workers_why``, ``workers_warning``), from ``memory_budget_bytes`` (what set it:
    ``memory_budget_limited_by``); ``budget``: the one to use (None: read now).
    ``no_edge``: an accuracy-target run whose channel has no edge time, so it runs the quick level (D3): the
    quick level's cuts are counted and the text says so.
    ``loss_seen`` (a solve's or a sweep's; None: no loss estimate follows): at an accuracy target, the skin
    factors of its loss estimate are counted too; the layer situations already in the set are not (a sweep's
    runs share them), the channel's are added to it. ``covered`` (leg index -> the stretches a group's coupled
    sections hold, ``engine.si.group_lines.Covered``): only the rest of each leg is counted."""
    from coppernicus.engine.si.skin_situations import MAX_CUTS, expected_solves
    from coppernicus.engine.si.solve_memory import predicted_nodes, skin_bytes
    from coppernicus.engine.si.variants import range_level, range_solves
    fallback = settings.target_pct is not None and no_edge
    if fallback:
        settings = engine_extract.target_fallback_settings(settings)
    keys, rel_keys, cuts = {}, set(), {}                # keys: cache key -> its cut
    four, reps = {}, {}                                 # a target's calibration: cache key -> its cut
    growth, grown_cuts = [], {}
    outside: List[Tuple[int, float]] = []               # per leg: the stretches no coupled section holds, mm
    for leg in plan.legs:
        if leg.path.track_length_mm <= EPS_MM:
            continue
        cutter = None if cutters is None else cutters.get(leg.index)
        if cutter is None:
            cutter = PathCutter(board, leg.graph, leg.path, plan.references, stackup, cancelled=cancelled)
            if cutters is not None:
                cutters[leg.index] = cutter
        cs = cutter.sections(window_mm)
        among = None
        if covered is not None:
            spans = stretches_outside(leg.path.track_length_mm, covered.get(leg.index, ()))
            whole, among = cs.sections, engine_extract.sections_within(cutter, window_mm, spans)
            cs = dataclasses.replace(cs, sections=among)
            outside.append((len(spans), math.fsum(b - a for a, b in spans)))
        kind = "extraction" if settings.target_pct is None else "8h"     # a target: its 8h profile
        keys.update({cache_key(c, settings, kind=kind): c for c in cs.cuts.values()})
        cuts.update({c.key: c for c in cs.cuts.values()})
        if settings.target_pct is not None:
            g = engine_extract.target_growth(cutter, cs.sections, window_mm, settings)
            growth.append(g)
            grown_cuts.update({cache_key(c, settings, kind="8h"): c for c in g.grown_cuts})
            of_reps = engine_extract.target_rep_settings(settings)
            reps.update({cache_key(c, of_reps): c for c in g.middle_cuts})
            if len(g.middle_cuts) > CELL_REPS or not all(sec.uniform for sec in cs.sections):
                level = engine_extract.SITUATION_LEVEL
                four.update({cache_key(c, settings, kind=level): c for c in g.middle_cuts})
        if engine_extract._SECTMERGE:
            rel_keys |= relevance_cut_keys(cutter, cs.sections if among is None else whole, settings,
                                           among=among)
    missing = [c for k, c in keys.items() if cache.get(k) is None]
    cached, todo = len(keys) - len(missing), len(missing)
    rel_todo = sum(1 for k in rel_keys if cache.get(k) is None)
    ranges = (range_solves(list(cuts.values()), stackup, settings, cache) if material_ranges else
              {"ranged_defaults_count": 0, "range_solves_count": 0, "range_cached_count": 0})
    four_todo, reps_todo = (sum(1 for k in d if cache.get(k) is None) for d in (four, reps))
    grown = [c for k, c in grown_cuts.items() if k not in keys and cache.get(k) is None]
    situations, skins, quick_cuts, skin_cuts = 0, 0, [], []
    if loss_seen is not None and settings.target_pct is not None:
        situations, quick_cuts, skins, skin_cuts = expected_solves(
            list(cuts.values()), lambda c: engine_extract.skin_stored(c, settings, cache), loss_seen,
            (settings.etch_top_width_reduction_mm_per_mm, settings.etch_inner_base,
             settings.etch_base_by_layer))
    total = (todo + len(grown) + rel_todo + four_todo + reps_todo + ranges["range_solves_count"]
             + len(quick_cuts) + skins)
    most = None
    if settings.target_pct is not None:
        profiles, middles, probes = (sum(getattr(g, k) for g in growth) for k in
                                     ("max_profile_count", "max_middle_count", "max_probe_count"))
        # the material ranges: at most both ends and the nominal of each segment's cut
        range_most = max(ranges["range_solves_count"], 3 * middles) if ranges["ranged_defaults_count"] else 0
        most = max(total, profiles + 2 * middles + probes + rel_todo + range_most + len(quick_cuts) + skins)
    # A target's profile (8h) is light: its heavy solves are the cells' representatives (2h), any of the cuts.
    finest = engine_extract.finest_refinement(settings)
    heavy = (missing if settings.target_pct is None or not (missing or reps_todo)
             else list(cuts.values()) + grown)
    largest = max((cut_bytes(c, settings.mesh, finest) for c in heavy), default=0.0)
    budget = memory_budget() if budget is None else budget
    workers, why, memory_warning = workers_for_memory(max_workers, todo, largest, budget)
    seconds = (total - len(quick_cuts) - skins) * SECONDS_PER_CUT
    if skins:                                                       # each at its candidates' mean
        seconds += skins * SKIN_SECONDS_PER_NODE * (
            math.fsum(predicted_nodes(c, settings.mesh)[0] for c in skin_cuts) / len(skin_cuts))
    seconds += SKIN_4H_SECONDS_PER_NODE * math.fsum(
        predicted_nodes(c, settings.mesh, engine_extract.COARSE_LEVELS["4h"])[0] for c in quick_cuts)
    skin_largest = max((skin_bytes(c, settings.mesh) for c in skin_cuts), default=0.0)
    text = (f"{len(plan.legs)} leg(s), {len(keys)} distinct cut(s) at the default window, {cached} cached: "
            f"{todo} to solve")
    if covered is not None:
        text = (f"{sum(n for n, _ in outside)} stretch(es), {math.fsum(x for _, x in outside):.4g} mm, "
                "outside the coupled sections (theirs come from the coupled matrices): " + text)
    if fallback:
        text = ("accuracy target without an edge time, so the quick level: " + text)
    if settings.target_pct is not None:
        text = (f"{len(plan.legs)} leg(s), accuracy target: {len(keys)} distinct cut(s) at the default "
                "window "
                f"for the 8h profile, {cached} cached: {todo} to solve"
                + (f", {len(grown)} more where a window is certain to grow" if grown else "")
                + f"; then the cells' calibration: about {four_todo} 4h solve(s) and {reps_todo} quick "
                f"representative(s) (up to {CELL_REPS} per cell, more where the 4h / 8h ratios differ; the "
                "cells are known once the profile is)")
    if rel_keys:
        text += (f"; {len(rel_keys)} relevance-distance cut(s) (section merging: full extractions, shared by "
                 f"every channel with that layer situation), {rel_todo} to solve")
    if ranges["ranged_defaults_count"]:
        text += (f"; {ranges['range_solves_count']} {range_level(settings)} solve(s) for the material "
                 "ranges of "
                 f"{ranges['ranged_defaults_count']} cited default(s) (D6: each cut that carries one, at "
                 "both ends of its range and at its nominal, the nominal shared with the merge; merging "
                 f"lowers it), {ranges['range_cached_count']} cached")
    if situations:
        text += (f"; the loss estimate's skin factors: {len(quick_cuts)} cut(s) on the 4h mesh, then "
                 f"{skins} in full in {situations} layer situation(s), up to {skin_largest / 2 ** 30:.2g} GB "
                 "each, in no more processes than the memory holds "
                 f"(up to {MAX_CUTS} cuts per situation where the loss is close to the threshold)")
    seconds_most = None if most is None else seconds + (most - total) * SECONDS_PER_CUT
    if most is None:
        head, growing = (f": {total} solve(s) in all, about {seconds:.0f} s in one process",
                         "; window growth and subdivision can add cuts and their solves")
    else:
        head = (f": about {total} solve(s), at most {most}, about {seconds:.0f} s and at most "
                f"{seconds_most:.0f} s in one process")
        growing = ("; about: no non-uniform piece split; at most: every window grown to its cap, every "
                   "non-uniform piece split to the limit, nothing read from the cache")
    text += (head + f" (each counted at a full cut's {SECONDS_PER_CUT:g} s, a 2h solve takes less"
             f"{', a skin factor at its own mesh' if situations else ''}{growing}); {budget.text}; "
             f"{workers} worker(s) used: {why}")
    if memory_warning:
        text += f"; warning: {memory_warning}"
    return {"legs": len(plan.legs), "distinct_cuts": len(keys), "cached_cuts": cached, "cuts_to_solve": todo,
            "relevance_cut_count": len(rel_keys), "relevance_to_solve_count": rel_todo, **ranges,
            "calibration_4h_to_solve_count": four_todo, "calibration_reps_to_solve_count": reps_todo,
            "window_growth_to_solve_count": len(grown), "total_to_solve_max_count": most,
            "time_max_s": seconds_most,
            "loss_situation_count": situations, "loss_quick_solves_count": len(quick_cuts),
            "loss_solves_count": skins,
            "loss_worker_memory_bytes": int(skin_largest),
            "total_to_solve_count": total, "time_s": seconds, "workers": workers, "workers_why": why,
            "workers_warning": memory_warning, "worker_memory_bytes": int(largest),
            "memory_budget_bytes": budget.total_bytes, "memory_budget_limited_by": budget.limited_by,
            "text": text}


def si_extract_estimate(project, channels: Optional[Sequence[str]] = None, *, workers: Optional[int] = None,
                        session: Optional[Session] = None, quick: bool = False,
                        material_ranges: bool = True, super_quick: bool = False,
                        target_pct: Optional[float] = None) -> Dict[str, Any]:
    """What :func:`si_extract` would cost, channel by channel (module docstring "estimate"); the
    same checks first: a blocked channel, or one whose estimate fails in the engine, is listed with
    its error ``{channel, error: {code, message, hint}}``, and when no channel is left it is one
    error, as :func:`si_extract`'s. ``quick`` and ``material_ranges`` as :func:`si_extract`'s (a quick
    run's cuts are cached apart: Step F review M11); ``super_quick`` as :func:`si_extract`'s (no material
    ranges); ``target_pct`` as :func:`si_extract`'s."""
    session = session or Session()
    check_level(quick, super_quick, target_pct)
    material_ranges = material_ranges and not super_quick
    path, proj, board, names, plans, blocked, _ = load_channels(project, channels, session)
    stackup = project_stackup(board, proj, path.name)
    settings = project_settings(proj, quick, super_quick, target_pct)
    n, policy = resolve_workers(workers)
    edges = target_edges(board, proj, plans) if settings.target_pct is not None else {}
    out = []
    for p in plans:
        try:
            no_edge = p.name in edges and edges[p.name][0] is None
            out.append(dict(extraction_estimate(board, p, stackup, settings, proj.si.options.window_mm,
                                                default_cache(), n, material_ranges=material_ranges,
                                                no_edge=no_edge),
                            channel=p.name))
        except (EngineError, ValueError, RuntimeError) as e:
            blocked.append(_failed(p.name, e))
    if not out:
        raise _none_left(path, blocked)
    out += [{"channel": b["name"], "error": SI.blocked_doc(b)["error"]} for b in blocked]
    rank = {name: i for i, name in enumerate(names)}
    out.sort(key=lambda e: rank[e["channel"]])
    return C.jsonable({"kind": "si_extract_estimate", "channels": out, "workers": n,
                       "workers_policy": policy})


def resolve_workers(workers: Optional[int]) -> Tuple[int, str]:
    """The caller's count (at most the CPU count; 1 in the packaged app), else the default policy (the count
    a :class:`WorkerCount`, which says which)."""
    if workers is None:
        n, policy = default_workers()
        return WorkerCount.default(n), policy
    if not (isinstance(workers, int) and not isinstance(workers, bool) and workers >= 1):
        raise ServiceError(E.INVALID_INPUT, f"workers must be a whole number of at least 1, not {workers!r}",
                           "leave it out for the default policy")
    from coppernicus import bootstrap_triangle
    if bootstrap_triangle.frozen():
        return WorkerCount.default(1), f"1: the packaged app extracts in its own process ({workers} asked)"
    cpus = os.cpu_count() or 1
    if workers > cpus:
        return WorkerCount(cpus), f"{cpus}: given by the caller ({workers}), at most the CPU count"
    return WorkerCount(workers), f"{workers}: given by the caller"


# ---------------------------------------------------------------------- what the app holds (0.6.x Task 2.1)

@dataclass
class SiHeld:
    """What a run hands back besides its document, for the app's pages (0.6.x Task 2.1, spec A1): given
    as ``held=`` to :func:`si_extract`, :func:`solve_si` or ``si_sweep.sweep_si``, it is filled by the
    call; the returned document is the same with or without it. By channel name:

    * ``extractions``: the channel's extraction (a solve's, made with the driver's edge time; a sweep's
      nominal run's);
    * ``cuts``: by (leg index, segment index), the cut the extractor solved for that segment
      (:func:`cut_doc`; a merged or joined segment's is its representative cut, and says so), so the
      cross-section view draws the cut that gave the segment's numbers, with no other solve;
    * ``walks``: by leg index, the leg's copper path on the board (:func:`walk_doc`), for a map of the
      channel;
    * ``waves``: each corner's waveforms (a solve; a sweep's nominal run);
    * ``thresholds``: the receivers' threshold lines (:func:`threshold_lines`), and ``levels`` the driver's
      (low, high) levels in V, as the waveform PNG draws them;
    * ``sweep_runs``: a sweep's finished runs, (label, waves) each, the labels as the document's
      ``runs[].label``.

    ``out_dir``: the folder the run wrote into."""
    extractions: Dict[str, SiChannelResult] = field(default_factory=dict)
    cuts: Dict[str, Dict[Tuple[int, int], Dict[str, Any]]] = field(default_factory=dict)
    waves: Dict[str, List[SiCornerWaves]] = field(default_factory=dict)
    thresholds: Dict[str, Dict[str, Dict[str, float]]] = field(default_factory=dict)
    sweep_runs: Dict[str, List[Tuple[str, List[SiCornerWaves]]]] = field(default_factory=dict)
    out_dir: Optional[Path] = None
    walks: Dict[str, Dict[int, List[Dict[str, Any]]]] = field(default_factory=dict)
    levels: Dict[str, Tuple[float, float]] = field(default_factory=dict)

    def keep_only(self, names: Sequence[str]) -> None:
        """Drop what was held of a channel that did not finish (blocked or failed after its extraction)."""
        keep = set(names)
        for part in (self.extractions, self.cuts, self.walks, self.waves, self.thresholds, self.levels,
                     self.sweep_runs):
            for name in [n for n in part if n not in keep]:
                del part[name]


def cut_doc(seg) -> Optional[Dict[str, Any]]:
    """The cut an engine ``LineSegment`` was solved with (its ``cut``; None: a segment built by hand): the
    copper (the line first, role "signal"), u across the line from its centre-line and z up, in mm, the
    dielectric bands, the solder masks, the window (u_lo, u_hi), the cut's key, and ``representative``: the
    segment stands for several pieces (merged) or spans several sections (joined), and this cut is the
    one solved for all of them."""
    c = seg.cut
    if c is None:
        return None
    return {
        "copper": [{"role": x.role, "net": x.net, "layer": x.layer, "u0_mm": x.u0_mm, "u1_mm": x.u1_mm,
                    "z0_mm": x.z0_mm, "z1_mm": x.z1_mm} for x in c.all_copper()],
        "dielectrics": [{"name": b.name, "z0_mm": b.z0_mm, "z1_mm": b.z1_mm, "epsilon_r": b.epsilon_r,
                         "loss_tangent": b.loss_tangent} for b in c.dielectrics],
        "masks": [{"layer": m.layer, "thickness_mm": m.thickness_mm, "epsilon_r": m.epsilon_r}
                  for m in c.masks],
        "window_mm": [c.window_mm[0], c.window_mm[1]],
        "key": c.key,
        "representative": bool(seg.members > 1 or len(set(seg.spans_sections)) > 1),
    }


def walk_doc(graph: NetGraph, path: NetPath) -> List[Dict[str, Any]]:
    """A leg's copper path on the board, step by step from its start: each step's ``kind`` (track, arc,
    via, pad, contact), ``item``, layer(s), track width, end points in board mm (x right, y down; an arc
    also its point halfway) and ``from_mm`` / ``to_mm``, its span in mm of track from the leg's start (the
    distance the segments' ``start_mm`` / ``end_mm`` count; a barrel or contact spans none)."""
    out: List[Dict[str, Any]] = []
    at = 0.0
    for st in path.steps:
        e = st.edge
        a, b = (graph.nodes[e.a], graph.nodes[e.b]) if st.forward else (graph.nodes[e.b], graph.nodes[e.a])
        step: Dict[str, Any] = {"kind": e.kind, "item": e.item,
                                "layers": list(dict.fromkeys((a.layer, b.layer)))}
        if e.kind in TRACK_KINDS:
            p, q = (e.start_mm, e.end_mm) if st.forward else (e.end_mm, e.start_mm)
            step.update(width_mm=float(e.width_mm), start_xy_mm=[float(p[0]), float(p[1])],
                        end_xy_mm=[float(q[0]), float(q[1])], from_mm=at, to_mm=at + float(e.length_mm))
            if e.mid_mm is not None:
                step["mid_xy_mm"] = [float(e.mid_mm[0]), float(e.mid_mm[1])]
            at += float(e.length_mm)
        else:
            step.update(width_mm=0.0, start_xy_mm=[a.x_mm, a.y_mm], end_xy_mm=[b.x_mm, b.y_mm], from_mm=at,
                        to_mm=at)
        out.append(step)
    return out


def _hold_leg(held: Optional[SiHeld], name: str, leg: "_Leg", ext) -> None:
    """The leg's solved cuts and walk into ``held`` (None: nothing held)."""
    if held is None:
        return
    cuts = held.cuts.setdefault(name, {})
    for s in ext.segments:
        doc = cut_doc(s)
        if doc is not None:
            cuts[(leg.index, s.index)] = doc
    held.walks.setdefault(name, {})[leg.index] = walk_doc(leg.graph, leg.path)


# ---------------------------------------------------------------------- the extraction

def _f(x) -> Optional[float]:
    if x is None:
        return None
    x = float(x)
    return x if math.isfinite(x) else None


def _segment(s, settings: ExtractorSettings) -> SiSegment:
    """The engine's LineSegment as the document's SiSegment: C and L per metre the line's own, consistent
    with its Z and delay (C = delay / Z, L = delay · Z: review M10), the matrices' C[0,0], L[0,0] and their
    estimate as information."""
    e = s.extraction
    z = None if e is None else _f(e.z_line_ohm)
    d = None if z is None else _f(e.delay_s_per_m)
    limit = variation_limit_pct(settings)
    return SiSegment(
        index=s.index, start_mm=float(s.start_mm), end_mm=float(s.end_mm), layer=s.layer,
        width_mm=float(s.width_mm), uniform=bool(s.uniform), depth=int(s.depth), z_ohm=z,
        delay_s_per_m=None if e is None else _f(e.delay_s_per_m),
        eps_eff=None if e is None else _f(e.eps_eff_line),
        c_f_per_m=None if z is None or d is None else d / z,
        l_h_per_m=None if z is None or d is None else d * z,
        matrix_estimate_pct=None if e is None else _f(e.matrix_estimate_pct),
        matrix_estimate_reliable=None if e is None else e.matrix_estimate_reliable,
        matrix_c_f_per_m=None if z is None else _f(e.c_f_per_m[0][0]),
        matrix_l_h_per_m=None if z is None else _f(e.l_h_per_m[0][0]),
        estimate_pct=_f(s.estimate_pct), estimate_reliable=bool(s.estimate_reliable), error_text=s.error_text,
        variation_pct=_f(s.variation_pct), within_target=bool(s.within_target),
        at_subdivision_limit=(not s.uniform and s.variation_pct is not None and s.variation_pct > limit),
        window_mm=float(s.window_mm), default_window_mm=float(s.default_window_mm),
        window_reasons=list(s.window_reasons), next_neighbour=s.next_neighbour, next_kb=_f(s.next_kb),
        beyond_probed=bool(s.beyond_probed),
        kb={} if e is None else {k: float(v) for k, v in e.kb}, no_reference=bool(e and e.no_reference),
        weak_reference=bool(e and e.weak_reference), from_cache=bool(e and e.from_cache),
        blocking=list(s.blocking), electrically_short=bool(s.electrically_short),
        reflection_bound_pct_of_swing=_f(s.reflection_bound_pct_of_swing),
        cell=None if getattr(s, "cell", None) is None else s.cell.to_dict())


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


def _extract(board, plan: ChannelPlan, stackup: SiStackup, settings: ExtractorSettings, window_mm, cache,
             workers: int, estimate: Dict[str, Any], progress: Progress, cancelled: Cancel, *,
             t_r_s: Optional[float] = None, waveform_error_pct_of_swing: float = 1.0,
             cutters: Optional[Dict[int, PathCutter]] = None,
             raw: Optional[List[Any]] = None, held: Optional[SiHeld] = None,
             by_path: Optional[Dict[tuple, Any]] = None, t_r_note: str = "",
             covered: Optional[Mapping[int, Sequence[Any]]] = None) -> SiChannelResult:
    """The channel's extraction, leg by leg. ``cutters``: the estimate's PathCutter per leg index
    (:func:`extraction_estimate`), each taken out as its leg is extracted (its memory freed with the leg's);
    a leg without one walks its own. ``cancelled()`` is asked between legs and, by the engine,
    inside each leg's extraction (the engine's Cancelled). ``raw`` (Task 3.6, for the material ranges):
    receives each leg's engine extraction, in order. ``held`` (0.6.x Task 2.1): receives each leg's solved
    cuts and walk (:class:`SiHeld`). ``by_path`` (0.6.x Task 3.2): receives each leg's engine extraction by
    ``engine.si.build.extraction_key``, for the build to take instead of extracting the leg again. With an
    accuracy target, ``t_r_note`` says where ``t_r_s`` came from (the channel's ``target``). ``covered``:
    :func:`extraction_estimate`'s; the rest of each leg is extracted, and its segments and the covered ones
    (their constants from the coupled matrices) are the whole leg's."""
    legs: List[SiLeg] = []
    exts: List[Any] = []
    assumptions: List[str] = [CH.across_note(p) for p in plan.across_parts]
    warnings = list(plan.warnings) + [w for w in (estimate.get("workers_warning"),) if w]
    timing: Dict[str, float] = {}
    counts: Counter = Counter()
    capped: set = set()                    # (layer, window) of the sections at the window's cap
    far: List[str] = []                    # the legs whose plane is further than their window looks for
    batches = _batch_lines(progress, f"{plan.name}: extraction")
    ran = settings                         # what ran: a target without an edge runs the quick level (D3)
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
                              waveform_error_pct_of_swing=waveform_error_pct_of_swing, cancelled=cancelled,
                              cutter=None if cutters is None else cutters.pop(leg.index, None),
                              progress=batches,
                              stretches=None if covered is None else stretches_outside(
                                  leg.path.track_length_mm, covered.get(leg.index, ())))
        if covered is not None:
            ext = with_covered(ext, covered.get(leg.index, ()))
        exts.append(ext)
        if ext.target and ext.target.get("fallback"):
            ran = ext.settings
        if raw is not None:
            raw.append(ext)
        if by_path is not None:
            from coppernicus.engine.si.build import extraction_key
            by_path[extraction_key(leg.graph, leg.path, settings, window_mm, t_r_s,
                                   waveform_error_pct_of_swing, plan.references, stackup)] = ext
        _hold_leg(held, plan.name, leg, ext)
        t0 = time.perf_counter()
        disc = channel_discontinuities(board, leg.graph, ext.sections, stackup)
        timing["discontinuities_s"] = timing.get("discontinuities_s", 0.0) + time.perf_counter() - t0
        for k, v in ext.timing_s.items():
            timing[k] = timing.get(k, 0.0) + v
        counts.update(ext.counts)
        out.segments = [_segment(s, ext.settings) for s in ext.segments]
        out.accuracy = dict(ext.accuracy())
        unrel: Dict[str, list] = {}        # what blocks many a short section alike: one line for each reason
        for seg in out.segments:
            if len(seg.blocking) == 1 and seg.blocking[0] in (engine_extract.NO_RELIABLE_REP,
                                                              engine_extract.NEAR_ARC_CENTRE,
                                                              engine_extract.AS_STRAIGHT):
                unrel.setdefault(seg.blocking[0], []).append(seg)
            elif seg.blocking and not seg.electrically_short:        # a short one too (FA-1)
                warnings.append(f"leg {leg.index} ({leg.net}) {seg.start_mm:.4g}..{seg.end_mm:.4g} mm: "
                                f"{'; '.join(seg.blocking)}: no Z0 judged there")
        for why, those in unrel.items():
            warnings.append(f"leg {leg.index} ({leg.net}): {len(those)} "
                            f"{'cell(s)' if why == engine_extract.NO_RELIABLE_REP else 'section(s)'}, "
                            f"{sum(x.end_mm - x.start_mm for x in those):.4g} mm in all, "
                            f"{why}: no Z0 judged there, whatever their length "
                            "(each listed among the sections not judged)")
        out.regions = [{"kinds": list(r.kinds), "start_mm": float(r.start_mm), "end_mm": float(r.end_mm),
                        "items": list(r.items)} for r in ext.regions]
        out.discontinuities = [_discontinuity(d) for d in disc.discontinuities]
        out.issues = [{"kind": i.kind, "message": i.message} for i in ext.issues]
        far += [f"leg {leg.index} ({leg.net}), {i.message}" for i in ext.issues
                if i.kind == engine_extract.FAR_PLANE_WINDOW]
        out.relevance = [{"layer": r.layer, "h_mm": float(r.h_mm), "d_rel_mm": _f(r.d_rel_mm),
                          "d_rel_over_h": _f(r.d_rel_h), "why": r.why or None, "failures": list(r.failures)}
                         for r in ext.relevance]                     # review M4
        assumptions += list(ext.assumptions) + list(disc.assumptions)
        assumptions += [a for d in disc.discontinuities for a in d.assumptions]
        warnings += [f"leg {leg.index} ({leg.net}): {w}" for w in list(ext.warnings) + list(disc.warnings)]
        capped |= {(s.layer, float(s.window_mm)) for s in ext.segments if s.window_capped}
    if counts.get("window_capped_sections"):
        warnings.append(_cap_warning(counts["window_capped_sections"], capped, settings.max_window_factor))
    if far:
        warnings.append("; ".join(far))
    merged = _merge_warning(counts, ran) if ran.target_pct is None else ""     # a target: its cells
    if merged:
        warnings.append(merged)
    if ran.quick:
        warnings.append(_quick_warning(sum(len(leg.segments) for leg in legs), ran))
    target = (target_doc(settings, exts, t_r_s, t_r_note, waveform_error_pct_of_swing)
              if settings.target_pct is not None else None)
    if target is not None and target["fallback"]:          # what the quick level merged with (review M1)
        target["fallback_settings"] = {"quick_error_pct": ran.quick_error_pct, **_merge_settings(ran)}
    if target is not None and target["fallback"]:
        warnings.append(target["fallback"])
    return SiChannelResult(
        name=plan.name, nets=list(plan.nets), driver=plan.driver, receivers=list(plan.receivers),
        series_parts=list(plan.parts), reference_nets=plan.references, legs=legs, routes=list(plan.routes),
        issues=list(plan.issues), assumptions=list(dict.fromkeys(assumptions)),
        warnings=list(dict.fromkeys(warnings)), target_pct=_target(settings),
        short_stretch_mm=SI.SHORT_STRETCH_MM, estimate=estimate, timing_s=timing, counts=dict(counts),
        z0_min_ohm=plan.z0[0], z0_max_ohm=plan.z0[1], super_quick=settings.super_quick, target=target)


def waveform_bound_pct(extractions: Sequence[Any]) -> float:
    """The accuracy target's waveform term 2·B (% of the swing) over ``extractions`` (a channel's legs or
    built paths): B the sum of the two largest ε·τ/t_r over all their cells (0 without a target or a cell).
    One passage of one edge: what the source, the loads and the branches send back is counted once the
    channel is built (:func:`_cells_waveform`)."""
    terms = sorted((t for ext in extractions if getattr(ext, "target", None)
                    for t in ext.target.get("cell_terms_pct_of_swing", ())), reverse=True)
    return 2.0 * math.fsum(terms[:2])


def target_doc(settings: ExtractorSettings, exts: Sequence[Any], t_r_s: Optional[float], t_r_note: str,
               pct: float) -> Dict[str, Any]:
    """A channel's accuracy-target summary (0.6.x Task 3.2) from its legs' extractions: the target, the edge
    t_r and where it came from, the cell rule, the cells and pieces, the waveform term 2·B, or the fallback
    (no edge: the quick level ran, D3)."""
    fallback = next((e.target["fallback"] for e in exts if e.target and e.target.get("fallback")), None)
    cells = [e.target for e in exts if e.target and not e.target.get("fallback")]
    return {"target_pct": float(settings.target_pct), "t_r_s": None if fallback else t_r_s,
            "t_r_source": t_r_note or None,
            "max_delay_fraction_of_t_r": SEGMENTATION_FRACTION, "beta_pct_of_swing": CELL_BETA_SHARE * pct,
            "cells_count": sum(int(t.get("cells", 0)) for t in cells),
            "pieces_count": sum(int(t.get("pieces", 0)) for t in cells),
            "waveform_bound_pct_of_swing": None if fallback else waveform_bound_pct(exts),
            "fallback": fallback}


#: The section-merging counts the document reports (per channel in its counts, summed in the stats).
MERGE_COUNTS = ("d_rel_situations", "d_rel_solves", "pieces_before_pruning", "pieces_uniform_within_d_rel",
                "pieces_joined", "pieces_after_pruning", "coarse_solves", "merge_groups", "pieces_merged",
                "pieces_after_merging", "sections_held_far", "pieces_held_far", "d_rel_failures",
                "coarse_failures")


def _quick_warning(n_segments: int, settings: ExtractorSettings) -> str:
    """The channel's one warning for the quick level (Task sectmerge, opt-in; its target: owner ruling
    2026-12-05)."""
    from coppernicus.engine.si.extract import (
        COARSE_4H_NOISE_PCT,
        QUICK_MERGE_TOL_PCT,
        QUICK_TEXT,
        QUICK_VARIATION_LIMIT_PCT,
    )
    t = settings.quick_error_pct
    which = "the default" if t == QUICK_TARGET_PCT else f"set; default {QUICK_TARGET_PCT:g} %"
    merged = (f"the quick level also merges sections on the 4h mesh (tolerance "
              f"{QUICK_MERGE_TOL_PCT:g} %, its 4h noise allowance {COARSE_4H_NOISE_PCT:g} %, the bound "
              "added to each merged section's estimate), splits a non-uniform piece while it varies by "
              f"more than {QUICK_VARIATION_LIMIT_PCT:g} %, takes the material ranges on the 4h mesh, and "
              "probes no coupling beyond the window where the relevance distance d_rel is known and the "
              "section starts at a window at least its layer's default (the window d_rel is measured in; a "
              "narrower si.options.window_mm is probed as at the full level; the window still grows for "
              "copper its edge cuts within d_rel and for reference copper reaching a side wall): copper "
              f"beyond the window moves Z by at most the d_rel threshold {D_REL_THRESHOLD_PCT:g} %, its "
              "near-end coupling is not checked (beyond_probed false on such sections)")
    return (f"{QUICK_TEXT}: every one of the channel's {n_segments} sections (each flagged quick in the "
            f"document), each within the quick target {t:g} % ({which}, si.options.quick_error_pct: half the "
            "usual ±10 % fabrication tolerance, for exploring and comparing variants) when its own estimate "
            f"is at most that, else above it (reported, never a fail); {QUICK_EVIDENCE}; {merged}; where a "
            "result lies close to a limit, the full level (run without quick, its error control and its "
            f"{settings.control.target_error_pct:g} % target) is the reference; quick results are kept apart "
            "from full-accuracy ones in the cache")


def flag_quick(doc: Any, flag: str = "quick") -> None:
    """Mark every section entry of ``doc`` (a dict in a "segments" list with a "z_ohm") quick (or ``flag``:
    "super_quick"), in place."""
    if isinstance(doc, dict):
        for k, v in doc.items():
            if k == "segments" and isinstance(v, list):
                for seg in v:
                    if isinstance(seg, dict) and "z_ohm" in seg:
                        seg[flag] = True
            flag_quick(v, flag)
    elif isinstance(doc, list):
        for v in doc:
            flag_quick(v, flag)


def _flag_fallback(doc: Any) -> None:
    """Mark quick, in place, every section of each channel (any dict with a ``target`` whose ``fallback`` is
    set) that ran the quick level because an accuracy target had no edge time (D3)."""
    if isinstance(doc, dict):
        t = doc.get("target")
        if isinstance(t, dict) and t.get("fallback"):
            flag_quick(doc)
            return
        for v in doc.values():
            _flag_fallback(v)
    elif isinstance(doc, list):
        for v in doc:
            _flag_fallback(v)


def stamp_level(doc: Dict[str, Any], project: Project, quick: bool = False, super_quick: bool = False,
                sections: Any = None, target_pct: Optional[float] = None) -> None:
    """The extraction level in a document, in place: ``extraction_mode``; a quick run's ``quick`` flag on the
    document and every section (Task sectmerge); a super quick run's (owner ruling 2026-12-07) ``super_quick``
    flag on the document and every section, its ``disclaimer`` (``signal_integrity.SUPER_QUICK_DISCLAIMER``)
    and that disclaimer as its first warning. ``sections``: where the sections are (default:
    ``doc["channels"]``); ``target_pct``: an accuracy target asked for (:func:`run_target`)."""
    doc["extraction_mode"] = extraction_mode(project, quick, super_quick, target_pct)
    where = doc.get("channels") if sections is None else sections
    if quick:
        doc["quick"] = True
        flag_quick(where)
    _flag_fallback(where)
    if super_quick:
        doc["super_quick"] = True
        flag_quick(where, "super_quick")
        doc["disclaimer"] = SI.SUPER_QUICK_DISCLAIMER
        rest = [w for w in doc.get("warnings", []) if w != SI.SUPER_QUICK_DISCLAIMER]
        doc["warnings"] = [SI.SUPER_QUICK_DISCLAIMER] + rest


def _merge_warning(counts, settings: ExtractorSettings) -> str:
    """The channel's one warning for section merging (sectmerge): how many pieces were joined within the
    relevance distance or merged at 2h, the tolerance and band used, and that each such segment's estimate
    includes its bound; or why nothing merged. Empty when there is nothing to say."""
    rules = merge_rules(settings)
    tol, band, rel, noise, level = (rules.tolerance_pct, rules.band_pct, rules.relevance_pct, rules.noise_pct,
                                    rules.level)
    parts = []
    if band <= 0.0:
        parts.append(f"merge tolerance {tol:g} % is not above the relevance threshold {rel:g} % plus the "
                     f"{level} noise {noise:g} %: no section merged")
    elif counts.get("merge_groups"):
        parts.append(f"{counts['pieces_merged']} pieces merged into {counts['merge_groups']} group(s), one "
                     f"{_level_name(settings)} extraction each: their Z and delay per unit "
                     f"length agree within the band {band:.3g} % at the {level} level (tolerance {tol:g} % "
                     f"less the relevance threshold {rel:g} % and the {level} noise {noise:g} %)")
    if tol > 0.5 and not (settings.quick or settings.super_quick):
        parts.append(f"merge tolerance {tol:g} % is above 0.5 %: merged sections may exceed the extraction "
                     "target")
    joined, uniform = counts.get("pieces_joined", 0), counts.get("pieces_uniform_within_d_rel", 0)
    if joined + uniform:
        parts.append(f"{joined + uniform} pieces whose cuts differ only beyond the relevance distance "
                     f"(copper there moves Z by at most {rel:g} %) take one cut ({joined} joined, {uniform} "
                     "made uniform)")
    if counts.get("sections_held_far"):
        held = counts["sections_held_far"]
        parts.append(f"far copper held at 0 V in {counts.get('pieces_held_far', 0)} segment(s) of {held} "
                     f"section(s) whose coupling window grew to {hold_factors_text()} × its default (a "
                     "departure from spec A2: other nets and floating islands lying wholly beyond the "
                     f"relevance distance, each held whole; Z and delay within {HOLD_BOUND_PCT:g} %, added "
                     "to those segments' estimates; see the assumptions)")
    if not parts:
        return ""
    before, after = counts.get("pieces_before_pruning", 0), counts.get("pieces_after_merging", 0)
    total = f" ({before} pieces → {after})" if before else ""
    bound = "; each such segment's estimate includes its bound" if joined + uniform or counts.get(
        "merge_groups") or counts.get("sections_held_far") else ""
    return "section merging" + total + ": " + "; ".join(parts) + bound


def _level_name(settings: ExtractorSettings) -> str:
    """The extraction level's name: "quick", "super_quick" or "full"."""
    return "quick" if settings.quick else "super_quick" if settings.super_quick else "full"


def _merge_settings(settings: ExtractorSettings) -> Dict[str, Any]:
    """The section merge's settings in a document: the full level's tolerance (``merge_tolerance_pct``, the
    project's option) and, for the level that ran (:func:`engine.si.extract.merge_rules`), the band, the
    relevance threshold, the coarse level and its noise allowance (the quick level: 4h, its own tolerance)."""
    rules = merge_rules(settings)
    out = {"merge_tolerance_pct": settings.merge_tolerance_pct, "merge_band_pct": max(0.0, rules.band_pct),
           "d_rel_threshold_pct": rules.relevance_pct, "coarse_noise_pct": rules.noise_pct,
           "merge_level": rules.level}
    if settings.quick:
        out["quick_merge_tolerance_pct"] = rules.tolerance_pct
    if settings.super_quick:
        out["super_quick_merge_tolerance_pct"] = rules.tolerance_pct
    return out


def _cap_warning(n: int, capped: set, factor: float) -> str:
    """The channel's one warning for its sections whose coupling window stopped at the cap (owner ruling
    2026-12-04): how many, the window reached per layer, what is not checked, how to raise the cap."""
    by_layer: Dict[str, set] = {}
    for layer, w in capped:
        by_layer.setdefault(layer, set()).add(w)
    where = "; ".join(f"{', '.join(f'{w:g}' for w in sorted(ws))} mm on {layer}"
                      for layer, ws in sorted(by_layer.items()))
    return (f"{n} section(s) reached the coupling-window cap: coupling of copper beyond {where} not checked "
            f"(window cap max_window_factor = {factor:g} × the starting window, a run-time bound); raise "
            f"si.options.max_window_factor (e.g. to {2 * factor:g}) to check it, each doubling a wider and "
            "longer walk")


#: A material range's assumed value, ends and their key names (unit in the name; εr and tanδ have none),
#: by the range key's kind (``engine.si.variants.MaterialRange.key``).
_RANGE_VALUE = {"epsilon_r": ("epsilon_r", ""), "solder_mask_epsilon_r": ("epsilon_r", ""),
                "loss_tangent": ("loss_tangent", ""), "copper_resistivity_ohm_m": ("resistivity", "_ohm_m"),
                "copper_tempco_per_k": ("tempco", "_per_k")}


def _range_doc(r, level: str = "2h") -> Dict[str, Any]:
    """One material range (``engine.si.variants.MaterialRange``, Task 4.1) in the ``si extract`` document:
    its key, what, source and citation, what it moves, the assumed value and the range's ends (named by the
    quantity, the unit in the name), the falls and rises (%), what was not ranged, its line of text and the
    sections' lines (labelled UNVERIFIED, D17), and each end's extraction counts (the nominal cuts' under
    ``nominal_<level>``, the coarse level of the ends: "nominal_2h", the quick level's "nominal_4h")."""
    name, unit = _RANGE_VALUE[r.key.split(":", 1)[0]]
    pct = ("z", "delay", "loss", "r_dc", "conductor_loss")
    return {"key": r.key, "what": r.what, "source": r.source, "citation": r.citation, "affects": r.affects,
            "targets": list(r.targets), f"{name}{unit}": r.value, f"{name}_low{unit}": r.low,
            f"{name}_high{unit}": r.high,
            **{f"{q}_{side}_pct": getattr(r, f"{q}_{side}_pct") for q in pct for side in ("minus", "plus")},
            "not_ranged": list(r.not_ranged), "text": r.text, "section_texts": list(r.section_texts),
            "low_end": {"counts": dict(r.counts.get("low", {}))},
            "high_end": {"counts": dict(r.counts.get("high", {}))},
            f"nominal_{level}": {"counts": dict(r.counts.get("nominal", {}))}}


def _material_ranges(raw: Sequence[Any], stackup: SiStackup, project: Project, t_r_s: Optional[float],
                     settings: ExtractorSettings, cache, workers: int, name: str, cancelled: Cancel = None,
                     progress: Progress = None) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The channel's material ranges (Task 4.1, D6: ``engine.si.variants.material_ranges`` over its legs'
    extractions) as documents; one that fails in the engine is a warning, never the channel's error.
    ``progress(text)`` hears its batches (:func:`_batch_lines`)."""
    from coppernicus.engine.si.variants import material_ranges
    try:
        found = material_ranges(list(raw), stackup, temp_c=project.si_copper_temp_c()[0], t_r_s=t_r_s,
                                settings=settings, cache=cache, workers=workers, cancelled=cancelled,
                                progress=_batch_lines(progress, f"{name}: material ranges"))
    except Cancelled:
        raise
    except (EngineError, ValueError, RuntimeError) as e:
        return [], [f"{name}: the material ranges were not estimated: {e}"]
    from coppernicus.engine.si.variants import range_level
    return [_range_doc(r, range_level(settings)) for r in found], []


def channel_edge_s(board, project: Project, ch: SiChannel) -> Tuple[Optional[float], str]:
    """The channel's edge t_r (0-100 %, s) for an accuracy target's cells (0.6.x Task 3.2, D3), as
    :func:`solve_si` takes it: the shortest of the driver's edge (its IBIS [Ramp] over its corners, or a
    simple driver's ``edge_10_90_s``) and the stimulus' ramp; (None, why) when the channel gives none or it
    cannot be read (never a default edge). A driver's model file that is not in the IBIS library, or cannot
    be used, raises its :class:`_IbisProblem` (:func:`target_edges`)."""
    from coppernicus.engine.si import solve as so
    from coppernicus.engine.si.stimulus import StimulusError, build_stimulus
    d = ch.driver
    if d is None or (not d.model and d.simple is None):
        return None, "the channel's driver has no model (no edge)"
    try:
        if d.model:
            files = ibis_files(project, [d.model])
            ref, _ = _split_pin(d.pin)
            pins = CH.footprint_pins(board, ref)
            best = None
            for c in (list(d.corners) or list(IBIS_CORNERS)):
                e = _ibis_end(files[d.model], d.pin, d.buffer, c, role="driver", board_pins=pins)
                edge, _ = _ibis_ramp_0_100_s(e.assembled.model, c)
                stim = build_stimulus(ch.stimulus, ramp_0_100_s=edge) if ch.stimulus is not None else None
                t, note = so.shortest_rise_0_100_s({"stimulus": None if stim is None else stim.ramp_s,
                                                    d.pin: edge})
                if best is None or t < best[0]:
                    best = (t, f"{note} (IBIS {c} corner)")
            return best                                                     # type: ignore[return-value]
        edge = so.rise_0_100_s(d.simple.edge_10_90_s)
        stim = (build_stimulus(ch.stimulus, edge_10_90_s=d.simple.edge_10_90_s) if ch.stimulus is not None
                else None)
        return so.shortest_rise_0_100_s({"stimulus": None if stim is None else stim.ramp_s, d.pin: edge})
    except (ChannelBlocked, ServiceError, StimulusError, EngineError, ValueError) as e:
        if isinstance(e, _IbisProblem) and e.cause:              # the file's, not the project's choices
            raise
        text = getattr(e, "text", None) or getattr(e, "message", None) or str(e)
        return None, f"the driver's edge could not be read ({text})"


def channel_drive(board, project: Project, ch: SiChannel) -> Tuple[float, float, str]:
    """What the channel's driver launches at most (0.7.0, the ranking of the nets beside a victim): its
    largest swing (V) and its shortest 0-100 % edge (s) over its corners, and where they come from; its
    stimulus plays no part. Raises :class:`ChannelBlocked` (an IBIS file's :class:`_IbisProblem`) when the
    driver has no model or its model cannot be used."""
    from coppernicus.engine.si import solve as so
    d = ch.driver
    if d is None or (not d.model and d.simple is None):
        raise ChannelBlocked(E.SI_CHANNEL_INVALID, f"channel {ch.name}: its driver has no model")
    if not d.model:
        return (d.simple.v_high_v - d.simple.v_low_v, so.rise_0_100_s(d.simple.edge_10_90_s),
                f"channel {ch.name}: simple driver {d.pin}")
    files = ibis_files(project, [d.model])[d.model]
    pins = CH.footprint_pins(board, _split_pin(d.pin)[0])
    found = []
    for c in (list(d.corners) or list(IBIS_CORNERS)):
        end = _ibis_end(files, d.pin, d.buffer, c, role="driver", board_pins=pins)
        try:
            found.append((so.ibis_swing_v(end.buffer), _ibis_ramp_0_100_s(end.assembled.model, c)[0]))
        except ValueError as e:
            raise _IbisProblem(E.SI_IBIS_INVALID, f"si model {d.model}, driver {d.pin} at the {c} corner: "
                               f"{e}", "choose another buffer: its edge time cannot be read") from None
    return (max(v for v, _ in found), min(t for _, t in found),
            f"channel {ch.name}: IBIS model {d.model}, buffer {d.buffer}, the largest swing and the shortest "
            "edge of its corners")


def target_edges(board, project: Project,
                 plans: Sequence[ChannelPlan]) -> Dict[str, Tuple[Optional[float], str]]:
    """Each channel's :func:`channel_edge_s`, all read before anything is solved. A channel without an edge
    runs the quick level and says so, but a driver whose model file is not in the IBIS library, or cannot be
    used (changed, invalid, a library folder refused), stops the whole run here (owner decision 2026-12-22:
    no silent fallback), the files and the ways out named."""
    edges, problems = {}, {}
    for plan in plans:
        try:
            edges[plan.name] = channel_edge_s(board, project, project.si.channel(plan.name))
        except _IbisProblem as e:
            problems[plan.name] = e
    if problems:
        missing = [e for e in problems.values() if e.code == E.SI_IBIS_NOT_IN_LIBRARY]
        files = dict.fromkeys(f'"{e.file}"' if " " in e.file else e.file for e in missing)
        imports = " and ".join(f"`coppernicus si ibis import {f}`" for f in files)
        remedies = [f"import it: {imports}, with the path of your copy (a .ibs brings the .pkg its [Package "
                    "Model] names)"] if missing else []
        remedies += dict.fromkeys(e.hint for e in problems.values() if e not in missing and e.hint)
        raise ServiceError(
            E.SI_IBIS_NOT_IN_LIBRARY if missing else E.SI_IBIS_INVALID,
            "nothing was extracted: the accuracy target needs the driver's edge time, and "
            + "; ".join(f"channel {name}: {e.cause}" for name, e in problems.items()),
            "; ".join([*remedies, "or ask for the quick level, which needs no edge time: `--quick` "
                       "(quick: true in the MCP tool, the level Quick in the app)"]))
    return edges


def si_extract(project, channels: Optional[Sequence[str]] = None, *, out_dir=None,
               workers: Optional[int] = None, progress: Progress = None, cancelled: Cancel = None,
               said: Said = None, session: Optional[Session] = None,
               t_r_s: Optional[float] = None, material_ranges: bool = True,
               quick: bool = False, super_quick: bool = False,
               held: Optional[SiHeld] = None, target_pct: Optional[float] = None) -> Dict[str, Any]:
    """The line constants of the project's SI channels (every one, or ``channels``), as
    ``coppernicus si extract --json`` prints: ``<project>_si_summary.json`` with, per channel,
    ``<project>_<channel>_si.csv`` and ``<project>_<channel>_si_z0.png``, written into ``out_dir``
    (default: this session's folder, never next to the board), created before anything is solved.
    Every channel is checked before anything is solved; a blocked channel is not extracted and
    blocks only itself, and so does one whose extraction fails in the engine (module docstring).
    ``said(channel, estimate)`` hears each channel's cost before it is solved; ``progress(text)``
    each leg and, within it, each batch of solves with its count and a rough time left
    (:func:`_batch_lines`); ``cancelled()`` is asked between legs and inside each leg's walks, cut batches and
    solves (a cancel there is the call's ``cancelled`` error, never a blocked channel). ``t_r_s``: the
    edge's 0-100 % time for the extractor's electrically-short rule (None from the CLI; ``solve_si``
    uses the driver's). ``material_ranges`` (Task 3.6, carrying Task 4.1 into the document): each
    channel's ``material_ranges``, the effect of every cited default over its typical range (each
    re-extracting the cuts that carry it at both ends, through the cache: up to two more solves per such
    cut on a first run), with ``engine.si.variants.ASSUMPTIONS``. ``quick`` (opt-in, Task sectmerge): the
    quick level (``engine.si.extract.QUICK_FACTOR``: a 4h and a 2h solve per cut, no extrapolation, no box
    check, no skin factor, the estimate from the 4h -> 2h change), each section judged against
    ``si.options.quick_error_pct`` (a judgement, not in the cache key) and flagged ``quick``, one warning per
    channel, cached apart from full-accuracy results; ``extraction_mode`` gives the mode and target.
    ``super_quick`` (opt-in, owner ruling 2026-12-07; not with ``quick``): the super quick level
    (``engine.si.extract.SUPER_QUICK_TEXT``: 8h and 4h solves per cut at a fixed window), no material ranges,
    no verdict (every section not judged), every section flagged ``super_quick``, the disclaimer in the
    document, its first warning and each CSV. ``project``: a project file, or a :class:`Project` held in
    memory (the app's: used as it is; one never saved names its files from the board's stem). ``held``
    (0.6.x Task 2.1): a :class:`SiHeld` that receives the extractions and their solved cuts. ``target_pct``
    (0.6.x Task 3.2): the accuracy target (:func:`run_target`: the project's ``si.options.target_pct`` when no
    level is asked): each channel's edge t_r from its driver and stimulus (:func:`channel_edge_s`; ``t_r_s``
    overrides it), rise-time cells, each judged against the target; a channel without an edge runs the quick
    level and says so (``target.fallback``); a driver's model file that is not in the IBIS library is an
    error before anything is solved (:func:`target_edges`)."""
    t0 = time.perf_counter()
    session = session or Session()
    check_level(quick, super_quick, target_pct)
    material_ranges = material_ranges and not super_quick
    path, proj, board, names, plans, blocked, load_warn = load_channels(project, channels, session)
    stackup = project_stackup(board, proj, path.name)
    settings = project_settings(proj, quick, super_quick, target_pct)
    n, policy = resolve_workers(workers)
    window_mm = proj.si.options.window_mm
    folder = out_folder(Path(out_dir) if out_dir else session.out_dir() / "si")
    cache = default_cache()
    results: List[SiChannelResult] = []
    ranges: Dict[str, List[Dict[str, Any]]] = {}                 # Task 3.6: the 4.1 ranges, per channel
    range_warn: List[str] = []
    edges = target_edges(board, proj, plans) if settings.target_pct is not None and t_r_s is None else {}
    with session.solving():              # one solve at a time per session, as solve_si and the PDN solves
        for plan in plans:                 # an engine error is that channel's (it blocks only itself)
            check_cancel(cancelled, f"SI extraction of {plan.name}")
            try:
                cutters: Dict[int, PathCutter] = {}         # the estimate's walks, reused by the extraction
                edge, edge_note = t_r_s, "given (t_r_s)" if t_r_s is not None else ""
                if plan.name in edges:                                   # 0.6.x Task 3.2 (D3)
                    edge, edge_note = edges[plan.name]
                est = extraction_estimate(board, plan, stackup, settings, window_mm, cache, n,
                                          cancelled=cancelled, cutters=cutters,
                                          material_ranges=material_ranges, no_edge=edge is None)
                if said is not None:
                    said(plan.name, est)
                raw: List[Any] = []
                results.append(_extract(board, plan, stackup, settings, window_mm, cache, est["workers"], est,
                                        progress, cancelled, t_r_s=edge,
                                        waveform_error_pct_of_swing=proj.si.options.waveform_error_pct_of_swing,
                                        cutters=cutters, raw=raw, held=held, t_r_note=edge_note))
                if material_ranges and raw:
                    if progress is not None:
                        progress(f"{plan.name}: material ranges")
                    ranges[plan.name], notes = _material_ranges(raw, stackup, proj, edge, settings, cache,
                                                                est["workers"], plan.name, cancelled,
                                                                progress)
                    range_warn += notes
            except meshing.MesherUnavailable as e:
                raise ServiceError(E.MESHER_UNAVAILABLE, e.message, e.hint) from None
            except Cancelled:                  # a RuntimeError: the call's, never this channel's failure
                raise ServiceError(E.CANCELLED, f"SI extraction of {plan.name} cancelled") from None
            except (EngineError, ValueError, RuntimeError) as e:
                blocked.append(_failed(plan.name, e))
    if not results:
        raise _none_left(path, blocked)
    if held is not None:
        held.extractions.update({ch.name: ch for ch in results})
        held.keep_only([ch.name for ch in results])
        held.out_dir = folder
    stem = safe_file_name(path.stem)
    bases, name_warn = file_bases(stem, [c.name for c in proj.si.channels], {ch.name for ch in results})
    files: Dict[str, Tuple[str, str]] = {}
    try:
        for ch in results:
            base = f"{stem}_{bases[ch.name]}_si"          # the stem keeps its dots: no with_suffix
            files[ch.name] = (SI.write_csv(ch, folder / f"{base}.csv").resolve().as_posix(),
                              SI.write_png(ch, folder / f"{base}_z0.png").resolve().as_posix())
    except OSError as e:
        raise write_error(folder, e) from None
    stack_warn = load_warn + [f"stackup: {w}" for w in stackup.warnings] + pi_copper_warning(proj)
    stack_warn += name_warn
    result = SiExtractionResult(
        channels=results, target_pct=_target(settings),
        settings={"workers": n, "workers_policy": policy, "window_mm": window_mm,
                  "extraction_target_pct": settings.control.target_error_pct, "t_r_s": t_r_s,
                  "quick": settings.quick, "quick_error_pct": settings.quick_error_pct,
                  "super_quick": settings.super_quick,
                  "waveform_error_pct_of_swing": proj.si.options.waveform_error_pct_of_swing,
                  "etch_top_width_reduction_mm_per_mm": settings.etch_top_width_reduction_mm_per_mm,
                  "etch_inner_base": settings.etch_inner_base, "kb_limit": settings.kb_limit,
                  "max_window_factor": settings.max_window_factor,
                  "max_subdivision_depth": settings.max_subdivision_depth,
                  "min_segment_mm": settings.min_segment_mm, "variation_share": settings.variation_share,
                  **_merge_settings(settings),
                  **({} if settings.target_pct is None else {"target_pct": settings.target_pct})},
        versions={"coppernicus": coppernicus.__version__, "extractor": EXTRACTOR_VERSION},
        assumptions=list(ASSUMPTIONS) + list(stackup.assumptions)
        + [a for ch in results for a in ch.assumptions],
        warnings=stack_warn + [f"{ch.name}: {w}" for ch in results for w in ch.warnings],
        stats={"total_s": time.perf_counter() - t0, "channels": len(results),
               "legs": sum(len(ch.legs) for ch in results),
               "segments": sum(len(leg.segments) for ch in results for leg in ch.legs),
               **{k: sum(ch.counts.get(k, 0) for ch in results)
                  for k in ("solves", "distinct_cuts", "probes", "memory_hits", "disk_hits", "misses",
                            "writes", "write_errors", "window_capped_sections") + MERGE_COUNTS}},
        blocked=blocked, requested=names)
    doc = meshing.stamp(SI.si_summary(result, files), xsection.MESHER)
    stamp_level(doc, proj, quick, super_quick, target_pct=target_pct)   # the level, section by section
    if material_ranges:                    # Task 3.6: the 4.1 ranges (additive keys)
        from coppernicus.engine.si import extract as engine_extract
        from coppernicus.engine.si.variants import ASSUMPTIONS as RANGE_ASSUMPTIONS
        from coppernicus.engine.si.variants import range_level_assumption
        for c in doc["channels"]:
            if c["name"] in ranges:
                c["material_ranges"] = ranges[c["name"]]
        if any(ranges.values()):
            level = (range_level_assumption(settings),) if engine_extract._SECTMERGE else ()
            doc["assumptions"] += [a for a in RANGE_ASSUMPTIONS + level if a not in doc["assumptions"]]
        doc["warnings"] += [w for w in range_warn if w not in doc["warnings"]]
    summary_path = folder / f"{stem}_si_summary.json"
    doc["summary_file"] = summary_path.resolve().as_posix()
    text = json.dumps(C.jsonable(doc), indent=1, ensure_ascii=False, allow_nan=False)
    try:
        summary_path.write_text(text, encoding="utf-8")
    except OSError as e:
        raise write_error(folder, e) from None
    return json.loads(text)


def pi_copper_warning(proj: Project) -> List[str]:
    """``settings.copper_thickness_mm`` (a PI what-if) is not applied to SI: the warning, or none."""
    if not proj.settings.copper_thickness_mm:
        return []
    return ["settings.copper_thickness_mm (" + ", ".join(proj.settings.copper_thickness_mm) + ") is a PI "
            "what-if, not applied to SI: the extraction uses the board's own copper thicknesses (an SI "
            "stackup what-if is a stackup variant, si.stackup_variants: M4)"]


def check_cancel(cancelled: Cancel, what: str) -> None:
    if cancelled is not None and cancelled():
        raise ServiceError(E.CANCELLED, f"{what} cancelled")


def out_folder(folder: Path) -> Path:
    """The output folder, created (with its parents) before anything is solved; one that cannot be
    (a file of that name, no permission) is an input error."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ServiceError(E.INVALID_INPUT, f"the output folder {folder} cannot be used: "
                           f"{e.strerror or e} (nothing was solved)",
                           "give --out a folder (it is created when missing), not a file, where you can "
                           "write") from None
    return folder


def write_error(folder: Path, e: OSError) -> ServiceError:
    return ServiceError(E.INVALID_INPUT, f"could not write into the output folder {folder}: "
                        f"{e.strerror or e}", "check the folder (free space, permissions) or give another "
                        "--out")


def file_bases(stem: str, project_channels: Sequence[str],
                extracted: set) -> Tuple[Dict[str, str], List[str]]:
    """Each channel's part of its file names (``<stem>_<part>_si.csv``, ``..._si_z0.png``), derived
    over the project's channels in their order, so a run of some of them (``--channel``) names
    them as a run of all does: the channel's name as a file name (``maps.safe_name``), and where
    that equals an earlier channel's, compared without case (a case-insensitive file system holds
    one of them), the first free ``_2``, ``_3``... that is no other channel's name; plus a warning
    for each extracted channel so renamed."""
    natural = {n: safe_name(n) for n in project_channels}
    names_taken = {b.casefold() for b in natural.values()}
    holder: Dict[str, str] = {}
    bases: Dict[str, str] = {}
    notes: List[str] = []
    for n in project_channels:
        b = natural[n]
        if b.casefold() in holder:
            k = 2
            while f"{b}_{k}".casefold() in holder or f"{b}_{k}".casefold() in names_taken:
                k += 1
            if n in extracted:
                notes.append(f"{n}: its files are {stem}_{b}_{k}_si.csv and {stem}_{b}_{k}_si_z0.png: its "
                             f"name as a file name, {b}, is channel {holder[b.casefold()]}'s too")
            b = f"{b}_{k}"
        holder[b.casefold()] = n
        bases[n] = b
    return bases, notes


# ---------------------------------------------------------------------- the solve (Task 2.6)

SETTLE_ROUND_TRIPS = 10         # the window's settling allowance after the last edge (stop-time rule)
NOMINAL = "nominal"             # a simple model's one corner
# The transient's time estimate: seconds per grid step = SECONDS_PER_STEP + SECONDS_PER_STEP_PER_ELEMENT x
# the circuit's elements, measured on the author's machine (one process): the examples' channels (6 and 12
# elements, 16.3 to 16.7 us per step) and synthetic line ladders of 6 to 258 elements (16.1 to 31.2 us).
# A figure, not a bound: another machine, or nonlinear (IBIS) elements, differ.
SECONDS_PER_STEP = 16e-6
SECONDS_PER_STEP_PER_ELEMENT = 0.06e-6

SOLVE_ASSUMPTIONS = (
    f"Window (stop-time rule): the transient runs to the later of the stimulus' stop_s and the last edge's "
    f"ramp end plus a settling allowance of {SETTLE_ROUND_TRIPS} round trips of the channel's total line "
    "delay "
    "(the sum of the delays of its lines, a bound on any route's), at least "
    f"{SETTLE_ROUND_TRIPS} 0-100 % ramps; a shorter stop_s is extended, with a warning. Each edge is "
    "measured at each probe in its own window, anchored at the edge's arrival there (Step D review S I3): "
    "from the stimulus' edge time plus the probe's arrival_delay_s to the next edge's (the last one to the "
    "window's end). arrival_delay_s is the built circuit's shortest line delay from the driver's pad to the "
    "probe (TLine delays summed along the fastest path, lumped elements counted as 0: a lower bound on the "
    "arrival; 0 at the driver's pad); a delay pairs the driver's crossing in its window with the "
    "receiver's in the receiver's. An edge that has not arrived or not settled at a probe inside its "
    "window is not judged there (ruling C1).",
    "Edge time t_r: the shortest declared 0-100 % edge among the stimulus and the drivers (one stimulus "
    "schema): the extraction's electrically-short rule, the builder's merge decisions and the start step use "
    "it.",
    "Time step (G0: rule B and rule D): h0 = min(t_r/20, the shortest line delay) x "
    "si.options.timestep_factor, "
    "halved until the h vs h/2 difference is within si.options.waveform_error_pct_of_swing of the swing; a "
    "later corner reuses the accepted step. Each corner reports its estimate (timestep_err_v); a shortfall "
    "is "
    "reported, never a fail.",
    "Verdicts at the receivers only, against their thresholds and the channel's limits (D8); the driver's "
    "pad "
    "and the observe points are measured and shown, never judged. Delays are pad to pad (plan Q5 a), from "
    "the "
    "driver's pad to each receiver's.",
    "The channel's verdict: its Z0 sections judged as si extract judges them (limits z0_min_ohm / "
    "z0_max_ohm) "
    "together with the waveform verdicts of every corner: fail if one fails, else not judged if an item with "
    "a limit or threshold was not judged, else pass if one passed.",
    "Estimate and run budget (Q11 a, Step D review S I2): before a transient runs, its first pair's grid "
    "steps (stop time / start step for h0 and h0/2, and the blind-spot run when needed) and memory are "
    "estimated, "
    f"with its time at {SECONDS_PER_STEP * 1e6:g} us + {SECONDS_PER_STEP_PER_ELEMENT * 1e6:g} us per circuit "
    "element per step (measured on the author's machine; a figure, not a bound). Steps beyond the engine's "
    "run budget or memory beyond this machine's is solve_too_large unless confirm_large, which lifts the "
    "step budget to the confirmed first pair's steps (a later halving beyond it stops with 'waveform error "
    "target not reached', never silently) and the memory cap; without it each pair may use half of this "
    "machine's memory (the engine's default). A channel that exceeds the budget while it runs is that "
    "channel's error; the channels already solved are kept and written.",
    "Simple models: one corner, nominal. A channel with an IBIS end (si.models, resolved in the IBIS "
    "library): the driver's corners, typ, min and max by default (D9); its own assumptions are listed with "
    "it (Task 3.3).",
    "Unmodelled loss (Task 2.8): the conductor loss above DC and the dielectric loss at the stimulus knee "
    "are "
    "estimated per line segment from its extraction (or from its section's own extraction when the cut's is "
    "another section's); a segment whose estimate cannot be made is listed and the channel's accuracy "
    "warning "
    "is given (never a verdict change).",
    "Corner warnings (Step E fix I1): each corner's own run warnings (an I-V table used outside its points, "
    "a state left out of tau_min, ...) are in that corner's document and in the channel's warnings, once "
    "each, prefixed with the corner(s) that gave them. A measured peak (v_max_v at t_max_s, v_min_v at "
    "t_min_s: grid samples) at whose solve some table conductance's V lies outside its table (the run's "
    "recorded stretches of solves outside, within 1/1000 of the step) gets an attention note in the "
    "corner's attention list and warnings, naming the tables and the verdict items that read that peak; "
    "attention is never a verdict: those items keep theirs, on extrapolated data.",
)


def machine_memory_bytes() -> Optional[int]:
    """This machine's memory (``engine.ac.total_memory_bytes``; None where it cannot be read)."""
    from coppernicus.engine.ac import total_memory_bytes
    return total_memory_bytes()


@dataclass
class PreparedChannel:
    """One channel extracted and built, its window and estimate known, before its transient."""
    plan: ChannelPlan
    channel: SiChannel
    extraction: SiChannelResult
    built: Any
    stimulus: Any
    t_r_s: float
    t_r_note: str
    start: Any
    window_stop_s: float
    allowance_s: float
    line_delay_total_s: float
    corners: List[str]
    thresholds: Dict[str, Any]
    v_low_v: float
    v_high_v: float
    loss: Dict[str, Any]
    estimate: Dict[str, Any]
    waveform_error_pct_of_swing: float = 1.0
    assumptions: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    arrival_s: Dict[str, float] = field(default_factory=dict)
    overshoot: Dict[str, Any] = field(default_factory=dict)      # Task 3.3: receiver pin -> its S_overshoot
    views: Dict[str, "PreparedChannel"] = field(default_factory=dict)  # Task 3.3: corner -> that corner's own
    order: List[str] = field(default_factory=list)               # Task 3.3: the corners' run order (rule D)
    ibis: Optional[Dict[str, Any]] = None                        # Task 3.3: the ends' model document
    # Task 3.6 (sweeps): what a later sweep run of the same edge reuses (the extraction's estimate, the
    # extraction, the channel inputs, the loss estimate with its notes and warnings), and the first
    # corner's acceptance (rule D across runs).
    extracted: Any = None
    accepted: Any = None
    corner_warnings: Dict[str, List[str]] = field(default_factory=dict)   # Step E fix I1: set by run_corners
    # 0.6.x Task 3.2: an accuracy target's waveform term (% of the swing), charged to the waveform budget in
    # each corner's acceptance; None without a target. 2·B over the built paths' cells, until run_corners has
    # computed what the cells change on this corner's circuit (0.6.2, _cells_waveform)
    segmentation_pct_of_swing: Optional[float] = None
    line_pieces: Tuple[Any, ...] = ()       # 0.6.2: TLine -> the pieces its cell joins (built_pieces)
    # 0.7.0 (coupled groups, drive_ends): this corner's driver and receivers for any stimulus, and the
    # driver's own edge as build_stimulus takes it ({"edge_10_90_s": ...} or {"ramp_0_100_s": ...})
    ends_for: Optional[Callable[[Any], Any]] = field(default=None, repr=False, compare=False)
    edge: Dict[str, float] = field(default_factory=dict)
    ecl: Any = None                         # 0.7.0: this corner's DriverModel when it is of ECL type
    #: 0.7.0: this corner's channel built again with no section merged, first as it is, then with its tight
    #: arcs' Z0 and delay moved (_arc_builds); None: a line without such arcs
    arcs_moved: Optional[Callable[[], List[Any]]] = field(default=None, repr=False, compare=False)


def _segmentation_pct(settings: ExtractorSettings, inputs) -> Optional[float]:
    """The accuracy target's waveform term 2·B over every built path's cells (0.6.x Task 3.2), None without a
    target."""
    if settings.target_pct is None:
        return None
    return waveform_bound_pct([P.extraction for P in inputs.paths])


def _line_pieces(settings: ExtractorSettings, inputs, built) -> Tuple[Any, ...]:
    """The pieces each line of ``built`` stands for at an accuracy target, () without one."""
    from coppernicus.engine.si.segmentation import built_pieces
    if settings.target_pct is None:
        return ()
    return built_pieces(built.sections, [P.extraction.target for P in inputs.paths])


def _cells_waveform(v: PreparedChannel, cancelled: Cancel) -> Tuple[float, List[str]]:
    """The waveform term a target run states for one corner, in % of the swing: the larger of 2·B (one
    passage of one edge) and MARGIN times the change of its probes' voltages when each line that stands for
    a cell is replaced by the cell's pieces, on the corner's own circuit with its driver, loads, branches
    and stimulus (:mod:`coppernicus.engine.si.segmentation`); the whole swing, with a warning, when that
    change could not be computed (then nothing is within the budget)."""
    from coppernicus.engine.si import segmentation as sg
    bound = float(v.segmentation_pct_of_swing or 0.0)
    steps = sg.stimulus_steps(v.stimulus.pwl)
    if not steps or not any(any(way.values()) for way in v.line_pieces):
        return bound, []
    change = sg.cells_change(v.built.circuit, v.line_pieces, tuple(dict.fromkeys(v.built.probes.values())),
                             t_r_s=v.t_r_s, stop_s=max(v.window_stop_s - steps[0][0], v.t_r_s), steps=steps,
                             cancel=cancelled)
    if not math.isfinite(change):
        return 100.0, ["the accuracy target's waveform term could not be computed on this circuit: stated as "
                       "the whole swing, not within the budget"]
    return max(bound, 100.0 * sg.MARGIN * change), []


def _cannot_simulate(ch: SiChannel, project: Project) -> List[str]:
    """Why the channel cannot be simulated with the models it has (si_channel_invalid), each a text."""
    out = []
    if ch.stimulus is None:
        out.append("no stimulus (si: channels: stimulus: {kind: step, delay_s, stop_s}, or pulse, clock, "
                   "sequence, pwl, prbs)")
    d = ch.driver                          # an IBIS model (model + buffer) is resolved by _prepare_ibis
    if d is not None and not d.model and d.simple is None:
        out.append(f"driver {d.pin} has no driver model (driver: simple: "
                   "{r_out_ohm, v_high_v, edge_10_90_s})")
    for r in ch.receivers:
        if not r.model and r.c_in_f is None:
            out.append(f"receiver {r.pin} has no receiver model (simple: {{c_in_f}}, 0 for an open input)")
    return out


def _thresholds_of(ch: SiChannel) -> Tuple[Dict[str, Any], List[str]]:
    from coppernicus.engine.si.ibis.simple import receiver_thresholds
    out, notes = {}, []
    for r in ch.receivers:
        th, more = receiver_thresholds(r.thresholds)
        out[r.pin] = th
        notes += [f"receiver {r.pin}: {n}" for n in more]
    return out, notes


#: How the loss of an accuracy target's cells is estimated (an assumption of the result).
TARGET_LOSS_NOTE = ("accuracy target: each cell's loss is estimated with its own Z0 and delay and the skin "
                    "factor of its own cuts (its representatives', or its pieces'), solved in vacuum on the "
                    "4h mesh; its ratio to the full level's mesh levels is solved on a few cuts per layer "
                    "situation (the line's layer, width and planes), with an error that reaches the largest "
                    "among them; the copper's variation along the cell between its cuts is not in it")


#: How the loss of a group's line is estimated (an assumption of its extraction).
GROUP_LOSS_NOTE = ("a line of a group: its loss is estimated on one cut per layer and width, that of its "
                   "longest section there; what the copper beside the line changes along it is not in the "
                   "estimate")


def _own_constants(e: engine_extract.CutExtraction) -> engine_extract.CutExtraction:
    """A cell's extraction with the line's L, C and C_tand at the cell's own Z0 and delay: its matrices are
    its median representative's or, calibrated by its situation, another place's. C_tand / C stays. Its error
    is the target's when its own is smaller: the full level's own estimate of a section can be larger than a
    cell's, and where the full level warns the target must."""
    if e.z_line_ohm is None or e.delay_s_per_m is None:
        return e
    kl = e.z_line_ohm * e.delay_s_per_m / float(e.l_h_per_m[0, 0])
    kc = e.delay_s_per_m / e.z_line_ohm / float(e.c_f_per_m[0, 0])
    return dataclasses.replace(e, l_h_per_m=e.l_h_per_m * kl, c_f_per_m=e.c_f_per_m * kc,
                               c_tand_f_per_m=e.c_tand_f_per_m * kc,
                               estimate_pct=max(e.estimate_pct, e.target_error_pct))


def _loss(inputs, stackup: SiStackup, t_r_s: float, temp_c: float, settings: ExtractorSettings,
          pct: float, cache=None, workers: int = 1, progress: Progress = None, cancelled: Cancel = None,
          name: str = "", max_workers: Optional[int] = None, one_cut: bool = False
          ) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """Task 2.8's estimate of the loss the transient leaves out, over the channel's line segments: (its
    document, assumptions, warnings). A segment whose estimate cannot be made is listed with the reason
    (not_estimated) and the channel warns (conservative: never quiet). Each segment's estimate is made on its
    section's cross-section with the segment's own extraction; where that extraction is another section's cut
    (a merged segment), the section's cut extracted at full accuracy stands in, as before 0.6.x Task 3.2, but
    all of them in one batch through the extraction cache and its pool (``cache``, ``workers``: cached and in
    parallel, never one uncached solve after another), read with the matrices' own estimate (the numbers the
    in-place re-extraction gave). A cell of the accuracy target (its ``cell``) is estimated on its own cut's
    cross-section (its median representative's) with its own Z0 and delay and, where the copper is thick
    enough for one, the skin factor of its own cuts (``skin_situations``): solved on the 4h mesh, and in full
    on a few cuts per layer situation, more while the cells' error leaves the warning open
    (``extract.quick_skin_factors``, ``skin_factors``: cached and pooled in the same way). Their processes
    are chosen from their own cuts (:func:`workers_for_memory`), at most ``max_workers``, the count before
    the extraction's cuts lowered it to ``workers`` (None: ``workers``). ``progress`` hears their count under
    the channel's ``name``, ``cancelled`` stops them. ``one_cut`` (a line of a group, whose segments are
    many): one cut per layer and width, its longest section's at full accuracy, stands for every segment there
    (:data:`GROUP_LOSS_NOTE`)."""
    from coppernicus.engine.si import loss as LS
    from coppernicus.engine.si.extract import (
        cut_cross_section,
        extract_cuts,
        full_level_settings,
        quick_skin_factors,
        skin_factors,
    )
    from coppernicus.engine.si.skin_situations import SkinPlan, cell_factor
    from coppernicus.engine.si.solve_memory import skin_bytes
    from coppernicus.engine.si.xsection import ROLE_SIGNAL
    full = full_level_settings(settings)
    rows, wanted, skipped = [], {}, []
    cells, plan = 0, SkinPlan()
    of: Dict[int, Tuple[List[str], str]] = {}          # a cell's own cuts, and the one it takes S of
    try:
        delta_mm = 1e3 * LS.skin_depth_m(stackup.copper_resistivity_at(temp_c), LS.knee_frequency_hz(t_r_s))
    except ValueError:                                 # no estimate at all: each segment says why below
        delta_mm = None
    longest: Dict[Tuple[int, float], tuple] = {}       # one_cut: (layer, width) -> length, cut, section
    for P in inputs.paths if one_cut else ():
        for s, x in zip(P.extraction.sections.sections, P.cross_sections):
            key = (s.layer_id, s.width_mm)
            if x is not None and not s.no_reference and s.length_mm > longest.get(key, (0.0,))[0]:
                longest[key] = (s.length_mm, s.cut, x)
    for P in inputs.paths:
        for seg in P.extraction.segments:
            length = float(seg.end_mm - seg.start_mm)
            xs = P.cross_sections[seg.section] if seg.section < len(P.cross_sections) else None
            common = longest.get((seg.layer_id, seg.width_mm)) if one_cut else None
            xs = common[2] if common is not None else None if one_cut else xs
            where = f"net {P.net}, {seg.start_mm:.4g}..{seg.end_mm:.4g} mm"
            if xs is None or seg.extraction is None or seg.extraction.z_line_ohm is None:
                skipped.append(f"{where}: no cross-section or no extracted line constants (no reference)")
                continue
            own = None
            if common is not None:
                own = common[1]
            elif getattr(seg, "cell", None) is not None and seg.cut is not None:
                xs = cut_cross_section(seg.cut, full).section   # a cell: its own cut and extraction
                cells += 1
                if delta_mm is not None and LS.skin_limit(xs, delta_mm) is None:
                    mine = seg.loss_cuts or (seg.cut,)
                    for c in mine:
                        plan.add(c, length / len(mine), skin_bytes(c, full.mesh))
                    keys = [c.key for c in mine]
                    of[id(seg)] = keys, seg.cut.key if seg.cut.key in keys else keys[len(keys) // 2]
            elif tuple(seg.extraction.names) != tuple(c.name for c in xs.conductors if c.role == ROLE_SIGNAL):
                own = P.extraction.sections.sections[seg.section].cut      # another section's cut
            if own is not None:
                wanted[own.key] = own
            rows.append((seg, xs, own, length, where))
    batch = (extract_cuts(list(wanted.values()), full, cache=cache, workers=workers,
                          stage="loss estimate, full-accuracy cuts") if wanted else None)

    def estimated(skins) -> tuple:
        """The segments' estimates with the cells' ``skins``, their lengths, the segments without one."""
        estimates, lengths, failed = [], [], []
        for seg, xs, own, length, where in rows:
            try:
                e = seg.extraction if own is None else batch.extractions.get(own.key)  # type: ignore[union-attr]
                if e is None:
                    raise ValueError(batch.failed.get(own.key, "not extracted"))        # type: ignore[union-attr]
                if own is not None:
                    if e.matrix_estimate_pct is not None:  # the matrices' estimate, as a re-extraction gave
                        e = dataclasses.replace(e, estimate_pct=float(e.matrix_estimate_pct),
                                                estimate_reliable=bool(e.matrix_estimate_reliable))
                elif getattr(seg, "cell", None) is not None and seg.cut is not None:
                    e = _own_constants(e)
                    if id(seg) in of:
                        skin, why = cell_factor(*of[id(seg)], skins)
                        e = dataclasses.replace(e, skin=skin, skin_reason=why)
                estimates.append(LS.loss_estimate(xs, stackup, t_r_s=t_r_s, temp_c=temp_c, extraction=e))
                lengths.append(length)
            except (ValueError, RuntimeError, EngineError) as err:
                failed.append(f"{where}: {err}")
        return estimates, lengths, failed

    def solve(solver, todo, refinement: float, stage: str) -> dict:
        n, _, _ = workers_for_memory(WorkerCount.default(workers if max_workers is None else max_workers),
                                     len(todo), max(skin_bytes(c, full.mesh, refinement) for c in todo))
        return solver(todo, full, cache=cache, workers=n, stage=stage, cancelled=cancelled,
                      progress=_batch_lines(progress, f"{name}: loss estimate"))

    if plan.entries:
        plan.read(solve(quick_skin_factors, plan.cuts, engine_extract.COARSE_LEVELS["4h"],
                        "skin factors, 4h mesh"))
    solved: Dict[str, Any] = {}
    todo = plan.first()
    while todo:
        solved.update(solve(skin_factors, todo, 1.0, "skin factors"))
        todo = plan.more(solved)
        if todo:                                       # only while the warning depends on the other cuts
            ends = [estimated(plan.factors(solved, largest=k)) for k in (False, True)]
            low, high = (LS.channel_loss(e, m, waveform_error_pct_of_swing=pct) if e else None
                         for e, m, _ in ends)
            if skipped or ends[1][2] or low is None or high is None or low.warn == high.warn:
                break
    estimates, lengths, failed = estimated(plan.factors(solved))
    skipped += failed
    warnings = [f"loss not estimated on {s}: the unmodelled loss is not known there" for s in skipped]
    if not estimates:
        return ({"estimated": False, "not_estimated_segments": skipped, "warn": True},
                [], warnings + ["no line segment's loss could be estimated: the transient's accuracy against "
                                "the unmodelled loss is not known"])
    ch = LS.channel_loss(estimates, lengths, waveform_error_pct_of_swing=pct)
    doc = {"estimated": True, "f_k_hz": ch.f_k_hz, "length_mm": ch.length_mm, "lost_pct": ch.lost_pct,
           "lost_upper_pct": ch.lost_upper_pct, "conductor_lost_pct": ch.conductor_lost_pct,
           "dielectric_lost_pct": ch.dielectric_lost_pct, "threshold_pct": ch.threshold_pct,
           "warn": bool(ch.warn or skipped), "not_estimated_segments": skipped}
    if cells:
        doc["skin"] = {"cell_count": cells, "cut_count": len(plan.entries),
                       "situation_count": len(plan.situations), "solved_cut_count": len(solved)}
    notes = list(ch.assumptions) + (
        [f"{TARGET_LOSS_NOTE} ({cells} cell(s) here: {len(solved)} of {len(plan.entries)} cut(s) solved in "
         f"full, {len(plan.situations)} situation(s))"] if cells else [])
    if one_cut:
        notes.append(GROUP_LOSS_NOTE)
    return doc, notes, warnings + list(ch.warnings)


def _section_doc(s) -> Dict[str, Any]:
    return {"path": s.path, "segment": s.segment, "net": s.net, "start_mm": s.start_mm, "end_mm": s.end_mm,
            "layer": s.layer, "how": s.how, "z0_ohm": s.z0_ohm, "delay_s": s.delay_s, "r_dc_ohm": s.r_dc_ohm,
            "line_delay_s": s.line_delay_s, "line_r_dc_ohm": s.line_r_dc_ohm,
            "n_subsections": s.n_subsections,
            "region_track_mm": s.region_track_mm, "region_delay_s": s.region_delay_s, "into": s.into,
            "electrically_short": s.electrically_short, "elements": list(s.elements), "nodes": list(s.nodes)}


def _model_doc(r: PreparedChannel) -> Dict[str, Any]:
    """The built circuit's own elements (BuiltChannel): what the closed-form checks and a reader need."""
    from coppernicus.engine.si import solve as so
    if r.ibis is not None:                 # Task 3.3: the ends per corner
        return _ibis_model_doc(r)
    b, ch = r.built, r.channel
    d = ch.driver.simple
    return {
        "driver": {"pin": ch.driver.pin, "r_out_ohm": d.r_out_ohm, "v_high_v": d.v_high_v,
                   "v_low_v": d.v_low_v,
                   "edge_10_90_s": d.edge_10_90_s, "c_comp_f": d.c_comp_f},
        "receivers": [{"pin": x.pin, "c_in_f": x.c_in_f, "node": b.probes.get(x.pin)} for x in ch.receivers],
        "probes": dict(b.probes),
        "sections": [_section_doc(s) for s in b.sections],
        "lumped": [{"kind": m.kind, "item": m.item, "path": m.path, "elements": list(m.elements),
                    "nodes": list(m.nodes), "values": dict(m.values)} for m in b.lumped],
        "lines": [{"name": n, "delay_s": t} for n, t in so.line_delays(b.circuit)],
        "line_delay_total_s": r.line_delay_total_s,
        "shortest_line_delay_s": b.shortest_line_delay_s, "limiting_line": b.limiting_line,
        "merge_bound_pct_of_swing": b.merge_bound_pct_of_swing,
        "circuit_elements": len(b.circuit.elements),
    }


@dataclass
class RunHooks:
    """A sweep run's hooks for :func:`prepare_channel` (Task 3.6; Step E review W I3; for service modules):
    ``reuse``, an earlier run of the same board, stackup and settings whose extraction, channel inputs and
    loss estimate are taken as they are when its edge t_r is this run's (the extraction's electrically-short
    rule takes t_r), with no walk and no solve; ``edit_inputs(inputs)`` and ``edit_built(built)`` change the
    channel inputs before the build and the built channel after it; ``raw`` receives each leg's engine
    extraction (:func:`_extract`), for the sweep's hit counts; ``cutters``, the PathCutter per leg index of
    the run's extraction estimate made beforehand (:func:`extraction_estimate`), whose walks the estimate
    and the extraction then reuse (each leg walked once per run; the extraction frees each as it takes it)."""
    reuse: Optional[PreparedChannel] = None
    edit_inputs: Optional[Callable[[Any], Any]] = None
    edit_built: Optional[Callable[[Any], Any]] = None
    raw: Optional[List[Any]] = None
    cutters: Optional[Dict[int, PathCutter]] = None
    held: Optional[SiHeld] = None          # 0.6.x Task 2.1: receives the extraction's solved cuts and walks
    #: 0.7.0, a line of a group: leg index -> its stretches in the coupled sections
    #: (``engine.si.group_lines.Covered``); the plan's legs are the built paths, only the rest is extracted
    covered: Optional[Mapping[int, Sequence[Any]]] = None


class _Walked(Exception):
    """The first path of a channel is reached: nothing before the walk stops it."""


def capacitor_text(refs: Sequence[str]) -> str:
    """Why a line with the capacitors ``refs`` in series with it is not solved; nothing without one."""
    return f"series capacitor {', '.join(refs)}: such a line is not simulated yet" if refs else ""


def series_capacitors(plan: ChannelPlan) -> str:
    """:func:`capacitor_text` of the plan's line (for service modules)."""
    return capacitor_text([p.ref for p in plan.parts if p.capacitance_f is not None])


def unbuildable(board, project: Project, plan: ChannelPlan, stackup: SiStackup, settings: ExtractorSettings,
                window_mm, cache, cancelled: Cancel) -> Optional[ChannelBlocked]:
    """Why no circuit can be built from the channel, everything at once, as far as its entries and the parts
    and pins on its nets say; None: nothing found. Nothing is walked or solved (for service modules: said
    before an extraction, which can take long)."""
    from coppernicus.engine.si import build as B

    def stop(graph, path):
        raise _Walked
    try:
        inputs = B.channel_inputs(board, project.si.channel(plan.name), stackup, settings=settings,
                                  cache=cache, window_mm=window_mm, cancelled=cancelled,
                                  across_parts=[p.ref for p in plan.across_parts], extract=stop)
    except _Walked:
        return None
    if not inputs.blocked:
        return None
    open_items, capacitors = project.si.channel(plan.name).unconfirmed(), series_capacitors(plan)
    said = {B.UNCONFIRMED} if open_items else set()
    said |= {B.SERIES_CAPACITOR} if capacitors else set()
    rest = [i.message for i in inputs.issues if i.kind not in said]
    texts = [f"not confirmed: {', '.join(open_items)}"] if open_items else []
    texts += [capacitors] if capacitors else []
    texts += ["cannot be built: " + "; ".join(rest)] if rest else []
    return ChannelBlocked(E.SI_CHANNEL_BLOCKED, "; ".join(texts))


def prepare_channel(board, project: Project, plan: ChannelPlan, stackup: SiStackup,
                    settings: ExtractorSettings, window_mm, cache, workers: int, progress: Progress,
                    cancelled: Cancel, said: Said = None, *, hooks: Optional[RunHooks] = None
                    ) -> PreparedChannel:
    """Extract (the cache), check, build and size one channel (raises ChannelBlocked for a channel that
    cannot be simulated; for service modules). ``said`` hears the extraction's estimate before the
    extraction and the transient's once the circuit is built (each with ``stage`` and ``text``).
    ``hooks``: a sweep run's (:class:`RunHooks`; None: none)."""
    hooks = hooks or RunHooks()
    reuse, edit_inputs, edit_built, raw = hooks.reuse, hooks.edit_inputs, hooks.edit_built, hooks.raw
    from coppernicus.engine.si import build as B
    from coppernicus.engine.si import solve as so
    from coppernicus.engine.si.ibis.simple import SimpleModelError, simple_driver, simple_receiver
    from coppernicus.engine.si.stimulus import StimulusError, build_stimulus
    ch = project.si.channel(plan.name)
    why = _cannot_simulate(ch, project)
    if why:
        raise ChannelBlocked(E.SI_CHANNEL_INVALID, "cannot be simulated: " + "; ".join(why))
    if uses_ibis(ch):                     # Task 3.3: the IBIS production path
        return _prepare_ibis(board, project, plan, stackup, settings, window_mm, cache, workers, progress,
                             cancelled, said, hooks=hooks)              # Task 3.6's hooks
    opts = project.si.options
    d = ch.driver.simple
    try:
        stim = build_stimulus(ch.stimulus, edge_10_90_s=d.edge_10_90_s)
    except StimulusError as e:
        raise ChannelBlocked(E.SI_CHANNEL_INVALID, f"stimulus: {e}") from None
    if not stim.edges:
        raise ChannelBlocked(E.SI_CHANNEL_INVALID, "the stimulus has no edge list (a pwl that is not a "
                             "series of full-swing transitions): nothing to measure; use a step, pulse, "
                             "clock, sequence or prbs, or a pwl of full-swing transitions")
    t_r, t_r_note = so.shortest_rise_0_100_s({"stimulus": stim.ramp_s,
                                              ch.driver.pin: so.rise_0_100_s(d.edge_10_90_s)})
    pct = float(opts.waveform_error_pct_of_swing)
    what = f"SI solve of {plan.name}"
    check_cancel(cancelled, what)
    reused = reuse.extracted if reuse is not None and reuse.t_r_s == t_r else None    # Task 3.6
    if reused is not None:
        est, extraction, inputs = dict(reused[0], cuts_to_solve=0, time_s=0.0, reused=True), *reused[1:3]
    else:
        cutters = {} if hooks.cutters is None else hooks.cutters      # the walks, reused by the extraction
        no = unbuildable(board, project, plan, stackup, settings, window_mm, cache, cancelled)
        if no is not None:
            raise no
        est = extraction_estimate(board, plan, stackup, settings, window_mm, cache, workers,
                                  cancelled=cancelled, cutters=cutters, loss_seen=set(),
                                  covered=hooks.covered)
        if said is not None:                   # before the extraction runs (review S M2)
            said(plan.name, {"channel": plan.name, "stage": "extraction", "extraction": dict(est),
                             "text": f"{plan.name}: extraction {est['text']}"})
        by_path: Dict[tuple, Any] = {}       # the legs' extractions: the build takes them (no second pass)
        extraction = _extract(board, plan, stackup, settings, window_mm, cache, est["workers"], est, progress,
                              cancelled, t_r_s=t_r, waveform_error_pct_of_swing=pct, cutters=cutters, raw=raw,
                              held=hooks.held, by_path=by_path, t_r_note=t_r_note, covered=hooks.covered)
        check_cancel(cancelled, what)
        if progress is not None:
            progress(f"{plan.name}: building the circuit")
        inputs = B.channel_inputs(board, ch, stackup, settings=settings, cache=cache, window_mm=window_mm,
                                  workers=est["workers"], t_r_s=t_r, waveform_error_pct_of_swing=pct,
                                  cancelled=cancelled, extractions=by_path,
                                  across_parts=[p.ref for p in plan.across_parts])
        check_cancel(cancelled, what)
        if inputs.blocked:
            raise ChannelBlocked(E.SI_CHANNEL_BLOCKED,
                           "cannot be built: " + "; ".join(i.message for i in inputs.issues))
    temp_c, temp_from = project.si_copper_temp_c()
    if reused is not None:
        loss, loss_notes, loss_warn = reused[3:6]
    else:
        loss, loss_notes, loss_warn = _loss(inputs, stackup, t_r, temp_c, settings, pct, cache,
                                            est["workers"], progress, cancelled, plan.name, workers,
                                            one_cut=hooks.covered is not None)
    extracted = reused or (est, extraction, inputs, loss, loss_notes, loss_warn)
    if edit_inputs is not None:
        inputs = edit_inputs(inputs)

    def driver_of(s):
        def make(name, node):
            return simple_driver(name, node, r_out_ohm=d.r_out_ohm, v_high_v=d.v_high_v, v_low_v=d.v_low_v,
                                 edge_10_90_s=d.edge_10_90_s, c_comp_f=d.c_comp_f, stimulus=s)
        return make

    def receiver_of(r):
        def make(name, node):
            return simple_receiver(name, node, c_in_f=float(r.c_in_f), thresholds=r.thresholds).subcircuit
        return make

    def ends_for(s):
        return B.ChannelEnds(B.ChannelEnd(ch.driver.pin, driver_of(s)),
                             tuple(B.ChannelEnd(r.pin, receiver_of(r)) for r in ch.receivers), rise_s=t_r)

    def build(x, merge=True):
        b = B.build_channel(x, ends=ends_for(stim), copper_temp_c=temp_c, waveform_error_pct_of_swing=pct,
                            merge=merge)
        return b if b.blocked or edit_built is None else edit_built(b)             # Task 3.6
    try:
        built = build(inputs)
    except (SimpleModelError, B.BuildError) as e:
        raise ChannelBlocked(E.SI_CHANNEL_INVALID, f"cannot be built: {e}") from None
    if built.blocked:
        raise ChannelBlocked(E.SI_CHANNEL_BLOCKED,
                             "cannot be built: " + "; ".join(i.message for i in built.issues))
    thresholds, th_notes = _thresholds_of(ch)
    reach = so.arrival_delays(built.circuit, built.probes[ch.driver.pin])
    arrival = {pin: reach.get(node, 0.0) for pin, node in built.probes.items()}
    start = so.start_step(built.circuit, t_r, opts.timestep_factor)
    total = math.fsum(t for _, t in so.line_delays(built.circuit))
    allowance = SETTLE_ROUND_TRIPS * max(2.0 * total, t_r)
    last_end = stim.edges[-1][0] + stim.ramp_s
    window = max(stim.stop_s, last_end + allowance)
    warnings = []
    if window > stim.stop_s:
        warnings.append(f"the stimulus' stop_s {stim.stop_s:.4g} s is shorter than the last edge's ramp end "
                        f"({last_end:.4g} s) plus the settling allowance ({allowance:.4g} s, "
                        f"{SETTLE_ROUND_TRIPS} "
                        f"round trips of the channel's {total:.4g} s of line): the window is extended to "
                        f"{window:.4g} s")
    corners = [NOMINAL]
    per_step = SECONDS_PER_STEP + SECONDS_PER_STEP_PER_ELEMENT * len(built.circuit.elements)
    run = so.first_pair_estimate(built.circuit, start.h0_s, window)
    later = (len(corners) - 1) * int(math.ceil(window / start.h0_s - 1e-9))   # rule D: one run per corner
    machine = machine_memory_bytes()
    exceeds = machine is not None and run.memory_bytes > machine
    max_steps = so.DEFAULT_MAX_STEPS
    over_steps = run.steps > max_steps
    seconds = (run.steps + later) * per_step
    x_text = est["text"]
    t_text = (f"transient: {run.steps} grid steps for the first pair (h0 {start.h0_s:.4g} s and h0/2 to "
              f"{window:.4g} s; halvings add more) against a run budget of {max_steps} steps"
              + (": over it" if over_steps else "")
              + f", about {run.memory_bytes / 2 ** 20:.3g} MB"
              + (f" against this machine's {machine / 2 ** 30:.3g} GB" if machine else "")
              + (": it could exceed this machine's memory" if exceeds else "")
              + f"; about {seconds:.3g} s ({per_step * 1e6:.3g} us per step, a measured figure, not a bound; "
              f"halvings add more)")
    estimate = {"channel": plan.name, "extraction": dict(est),
                "transient": {"start_step_s": start.h0_s, "stop_s": window, "steps": run.steps,
                              "max_steps": max_steps, "exceeds_steps": over_steps,
                              "steps_later_corners": later, "memory_bytes": run.memory_bytes,
                              "machine_memory_bytes": machine, "exceeds_memory": exceeds, "time_s": seconds,
                              "time_per_step_s": per_step, "corner_count": len(corners)},
                "text": f"{plan.name}: extraction {x_text}; {t_text}"}
    if said is not None:                   # once the circuit is built, before its transient
        said(plan.name, dict(estimate, stage="transient", text=f"{plan.name}: {t_text}"))
    assumptions = [t_r_note, f"copper at {temp_c:g} degC "
                             f"({temp_from})", *stim.assumptions, *built.assumptions,
                   *loss_notes, *th_notes]
    warnings += [f"probe {pin}: not reached from the driver's pad through the circuit's elements: its "
                 "windows start at the stimulus' edge times" for pin, node in built.probes.items()
                 if node not in reach]
    warnings += list(stim.warnings) + list(inputs.warnings) + list(built.warnings) + loss_warn
    return PreparedChannel(plan, ch, extraction, built, stim, t_r, t_r_note, start, window, allowance, total,
                           corners, thresholds, d.v_low_v, d.v_high_v, loss, estimate, pct, assumptions,
                           warnings, arrival, extracted=extracted,
                           segmentation_pct_of_swing=_segmentation_pct(settings, inputs),
                           line_pieces=_line_pieces(settings, inputs, built), ends_for=ends_for,
                           edge={"edge_10_90_s": d.edge_10_90_s}, arcs_moved=_arc_builds(inputs, build))


#: What :func:`drive_ends` can make a channel's driver do.
DRIVES = ("own", "inverted", "low", "high", "rise", "fall")


def at_corner(r: PreparedChannel, corner: str) -> PreparedChannel:
    """The channel as prepared at ``corner``; one of simple ends has a single one, whatever is asked. A corner
    it was not prepared at is an error: its numbers would be another corner's."""
    if not r.views:
        return r
    if corner not in r.views:
        raise ValueError(f"channel {r.plan.name} was not prepared at the {corner} corner")
    return r.views[corner]


def drive_ends(r: PreparedChannel, corner: str, drive: str = "own", *, delay_s: float = 0.0
               ) -> Tuple[Any, Any]:
    """The driver and receivers of a prepared channel at ``corner`` (a channel of simple ends: its one
    corner, whatever is asked) with another drive, for a circuit of several channels (0.7.0):
    (``engine.si.build.ChannelEnds``, the ``Stimulus``). ``drive``: "own", the channel's stimulus;
    "inverted", its complement (a pair's N line, prepared with P's stimulus); "low" or "high", held by the
    driver's own model for the whole run (a victim); "rise" or "fall", one edge of the driver's own speed
    starting at ``delay_s`` (an aggressor). "own" and "inverted" start ``delay_s`` later too (the launch
    delay between a pair's two pins, :func:`pair_launch_delays`)."""
    from coppernicus.engine.si import stimulus as ST
    if drive not in DRIVES:
        raise ValueError(f"drive must be one of {', '.join(DRIVES)}, not {drive!r}")
    v = at_corner(r, corner)
    if drive in ("own", "inverted"):
        stim = ST.delayed(v.stimulus if drive == "own" else ST.complement(v.stimulus), delay_s)
    elif drive in ("low", "high"):
        stim = ST.hold(drive, v.window_stop_s)
    else:                                                  # the ramp ends inside the stimulus' own stop
        room = 2.0 * max(v.edge.values())
        stim = ST.build_stimulus({"kind": "step", "delay_s": float(delay_s),
                                  "stop_s": float(delay_s) + v.window_stop_s + room}, **v.edge)
        stim = stim if drive == "rise" else ST.complement(stim)
    return v.ends_for(stim), stim


def pair_launch_delays(p: PreparedChannel, n: PreparedChannel, corner: str) -> Tuple[float, float, List[str]]:
    """How much later than the stimulus the drivers of a pair's P and N launch at ``corner`` (s, one of them
    0), from the [Diff Pin] of their IBIS file, and what to tell the user. The file's delay is that of the
    non-inverting pin after the inverting one (IBIS 8.0 section 5); it is used whichever of the two P
    is on."""
    a, b = (r.ibis["driver"].get("diff_pin") if r.ibis else None for r in (p, n))
    if a is None and b is None:
        return 0.0, 0.0, []
    pins = [r.channel.driver.pin for r in (p, n)]
    if (a is None or b is None or a["other_pin"] != b["pin"] or b["other_pin"] != a["pin"]
            or _split_pin(pins[0])[0] != _split_pin(pins[1])[0]):
        return 0.0, 0.0, [f"{pins[0]} and {pins[1]} are not the two pins of one [Diff Pin] row of their IBIS "
                          "file: no launch delay between them is taken from it"]
    notes = [] if a["non_inverting"] else [
        f"[Diff Pin]: {pins[0]} (P) is the inverting pin of its pair and {pins[1]} (N) the non-inverting one"]
    late = a["tdelay_s"][corner] * (1.0 if a["non_inverting"] else -1.0)
    return max(late, 0.0), max(-late, 0.0), notes


#: A tight arc's Z0 and delay have no known error: how far they are moved to see what the waveforms make of
#: it (the Z0 of a cut that stops at the arc's centre is known to come out up to 22 % low).
ARC_Z0_MOVE, ARC_DELAY_MOVE = 0.35, 0.20
#: The change of a waveform (% of the swing) from which no item passes: the time step's default allowance.
ARC_LIMIT_PCT = 1.0
#: The computed change can be 1 % below the simulated one: a change this close to the limit is over it.
_ARC_NEAR = 0.98


def _is_arc(seg) -> bool:
    return any(why in engine_extract.ARC_REASONS for why in seg.blocking)


def _arc_builds(inputs, build: Callable[..., Any]) -> Optional[Callable[[], List[Any]]]:
    """What builds the channel of ``inputs`` again (``build``): first as it is, then with the Z0 and delay of
    all its tight arcs without a known error (``extract.ARC_REASONS``) moved together, each way and both;
    None without one. No section is merged into its neighbour there: a merged arc takes the neighbour's Z0,
    and its own error would not show."""
    if not any(_is_arc(s) for p in inputs.paths for s in p.extraction.segments):
        return None

    def moved(z0: float, delay: float):
        def segment(s):
            e = s.extraction
            if not _is_arc(s) or e is None or e.z_line_ohm is None:
                return s
            return dataclasses.replace(s, extraction=dataclasses.replace(
                e, z_line_ohm=e.z_line_ohm * (1.0 + z0), delay_s_per_m=e.delay_s_per_m * (1.0 + delay)))
        return dataclasses.replace(inputs, paths=tuple(dataclasses.replace(p, extraction=dataclasses.replace(
            p.extraction, segments=tuple(segment(s) for s in p.extraction.segments))) for p in inputs.paths))
    ways = [(z, d) for z in (-ARC_Z0_MOVE, 0.0, ARC_Z0_MOVE) for d in (-ARC_DELAY_MOVE, 0.0, ARC_DELAY_MOVE)
            if z or d]
    return lambda: [build(moved(*w), merge=False) for w in [(0.0, 0.0), *ways]]


def _arcs_change_pct(v: PreparedChannel, cancelled: Cancel) -> Optional[float]:
    """The largest change of this corner's probes (% of the swing) when its tight arcs' Z0 and delay move by
    ARC_Z0_MOVE and ARC_DELAY_MOVE, on its own circuit (``segmentation.circuits_change``); None without such
    arcs, NaN when it could not be computed."""
    from coppernicus.engine.si import build as B
    from coppernicus.engine.si import segmentation as sg
    if v.arcs_moved is None or v.extraction.super_quick:
        return None
    steps = sg.stimulus_steps(v.stimulus.pwl)
    if not steps:
        return 0.0
    pins = list(v.built.probes)
    try:
        built = v.arcs_moved()
    except (B.BuildError, ValueError):
        return math.nan
    if any(b.blocked or any(p not in b.probes for p in pins) for b in built):
        return math.nan
    (base, nodes), *others = [(b.circuit, [b.probes[p] for p in pins]) for b in built]
    return 100.0 * sg.circuits_change(base, nodes, others, t_r_s=v.t_r_s, steps=steps, cancel=cancelled,
                                      stop_s=max(v.window_stop_s - steps[0][0], v.t_r_s))


def _arcs_text(r: PreparedChannel, change_pct: Optional[float]) -> str:
    """Why no item passes beside the arcs' change; "" when it is small enough."""
    limit = min(ARC_LIMIT_PCT, r.waveform_error_pct_of_swing)
    if change_pct is None or change_pct < _ARC_NEAR * limit:           # NaN is not below it
        return ""
    arcs = [f"{s.start_mm:.4g} to {s.end_mm:.4g} mm of {leg.net}" for leg in r.extraction.legs
            for s in leg.segments if _is_arc(s)]
    where = "; ".join(arcs[:4]) + (f" and {len(arcs) - 4} more" if len(arcs) > 4 else "")
    by = (f"moves the waveform by up to {change_pct:.2g} % of the swing" if math.isfinite(change_pct) else
          "moves the waveform by an amount that could not be computed")
    return (f"Z0 and delay of the line's tight arcs have no known error ({where}): "
            f"{ARC_Z0_MOVE:.0%} of Z0 and {ARC_DELAY_MOVE:.0%} of delay there {by}; a pass needs less than "
            f"{limit:g} %")


def _measure_corner(r: PreparedChannel, acc, corner: str, arcs_pct: Optional[float] = None
                    ) -> Tuple[Dict[str, Any], List[Any]]:
    """One corner's measurements and verdicts (D8): every probe over every edge, the delays to each
    receiver, the verdict entries at the receivers. ``arcs_pct``: :func:`_arcs_change_pct`."""
    from coppernicus import si_verdicts as V
    from coppernicus.engine.si import measure as M
    res = acc.result
    t = res.times_s
    built, ch = r.built, r.channel
    limits = {k: v for k, v in dataclasses.asdict(ch.limits).items() if v is not None and k in V.LIMIT_KEYS}
    band = limits.get("settling_band_v")
    times, directions = [e[0] for e in r.stimulus.edges], [e[1] for e in r.stimulus.edges]
    windows = {pin: M.edge_windows(times, directions, float(t[-1]), delay_s=r.arrival_s.get(pin, 0.0))
               for pin in built.probes}                    # each anchored at the edge's arrival there (I3)
    receivers = [x.pin for x in ch.receivers]
    roles = {ch.driver.pin: "driver", **{p: "receiver" for p in receivers}}
    probes: Dict[str, Any] = {}
    measured: Dict[str, List[Any]] = {}
    for pin, node in built.probes.items():
        v = res.node_voltages_v[node]
        th = r.thresholds.get(pin) if roles.get(pin) == "receiver" else None
        ol = r.overshoot.get(pin) if roles.get(pin) == "receiver" else None    # Task 3.3: [Model Spec]
        ms = [M.measure_edge(t, v, e, v_low_v=r.v_low_v, v_high_v=r.v_high_v,
                             vinl_v=None if th is None else th.vinl_v,
                             vinh_v=None if th is None else th.vinh_v, settle_band_v=band,
                             limit_levels_v=V.overshoot_levels(ol) or None)
              for e in windows[pin]]
        measured[pin] = ms
        probes[pin] = {"node": node, "role": roles.get(pin, "observe"),
                       "arrival_delay_s": r.arrival_s.get(pin, 0.0),
                       "edges": [dataclasses.asdict(m) for m in ms]}
    entries: List[Any] = []
    delays = []
    v_drv = res.node_voltages_v[built.probes[ch.driver.pin]]
    for pin in receivers:
        th = r.thresholds.get(pin)
        v_rx = res.node_voltages_v[built.probes[pin]]
        for k, (e, m) in enumerate(zip(windows[ch.driver.pin], measured[pin])):
            entries += V.judge_edge(m, probe=pin, edge_index=k, thresholds=th, limits=limits,
                                    overshoot_limits=r.overshoot.get(pin))
            dm = M.pad_to_pad_delay(t, v_drv, v_rx, e, v_low_v=r.v_low_v, v_high_v=r.v_high_v,
                                    vinl_v=None if th is None else th.vinl_v,
                                    vinh_v=None if th is None else th.vinh_v, to_edge=m.edge)
            delays.append({"receiver": pin, "edge_index": k, **dataclasses.asdict(dm)})
            entries += V.judge_delay(dm, probe=pin, edge_index=k, thresholds=th, limits=limits, receiver=m)
    if r.extraction.super_quick:             # the super quick level: no verdict (owner ruling 2026-12-07)
        entries = SI.super_quick_entries(entries)
    arcs = _arcs_text(r, arcs_pct)
    if arcs:
        entries = V.without_passes(entries, arcs)
    block = SI.corner_verdicts(entries)
    attention = _peak_attention(res, acc.step_s, measured, entries)
    target = acc.target_pct_of_swing
    doc = {"step_s": acc.step_s, "start_step_s": r.start.h0_s, "start_step_limiting": r.start.limiting,
           "tau_min_s": r.start.tau_min_s, "halvings": acc.halvings, "reused": acc.reused,
           "accuracy": {"extraction_err_pct": SI.channel_accuracy(r.extraction).get("extraction_err_pct"),
                        "timestep_err_v": acc.error_v, "timestep_err_pct_of_swing": acc.error_pct_of_swing,
                        "within_target": bool(acc.within_target), "target_pct_of_swing": target,
                        "difference_v": acc.difference_v, "interpolation_bound_v": acc.interpolation_bound_v,
                        **({} if arcs_pct is None else {
                            "arcs_change_pct_of_swing": arcs_pct if math.isfinite(arcs_pct) else None}),
                        **_segmentation_doc(r, acc)},
           "probes": probes, "delays": delays, **block, "attention": attention,
           "assumptions": list(acc.assumptions),
           "warnings": list(acc.warnings) + list(res.warnings) + [a["note"] for a in attention],
           "run": {"steps": acc.estimate.steps, "memory_bytes": acc.estimate.memory_bytes,
                   "time_s": acc.estimate.seconds}}
    return doc, entries


def _segmentation_doc(r: PreparedChannel, acc) -> Dict[str, Any]:
    """A target run's corner accuracy (0.6.x Task 3.2): the cells' waveform term (:func:`_cells_waveform`),
    the budget the time step was accepted against (the waveform budget less the term, at least half the
    budget) and whether the step error plus the term stay within the waveform budget; {} without a target."""
    w = r.segmentation_pct_of_swing
    if w is None:
        return {}
    pct = r.waveform_error_pct_of_swing
    return {"segmentation_err_pct_of_swing": w, "waveform_budget_pct_of_swing": pct,
            "within_budget": bool(acc.within_target and acc.error_pct_of_swing + w <= pct * (1 + 1e-12))}


#: The verdict items that read each measured peak (si_verdicts.judge_edge): the S_overshoot entry, the
#: user's overshoot/undershoot, and the levels reached on the edge that ends at that peak.
_PEAK_ITEMS = {"v_max_v": ("v_max_v", "overshoot_v"), "v_min_v": ("v_min_v", "undershoot_v")}


def _peak_attention(res, step_s: float, measured: Dict[str, List[Any]], entries: Sequence[Any]
                    ) -> List[Dict[str, Any]]:
    """Step E fix I1: an attention note for each measured peak (v_max_v at t_max_s, v_min_v at t_min_s)
    at whose solve some table conductance's V lies outside its table (``res.table_extrapolation``, a
    tolerance of 1/1000 of the step around each stretch: far below the h/16 sub-step spacing, so it never
    reaches another solve). Never a verdict (SOLVE_ASSUMPTIONS)."""
    spans = [(x.element, x.spans_s) for x in getattr(res, "table_extrapolation", ())]
    if not spans:
        return []
    tol = 1e-3 * float(step_s)
    out = []
    for pin, ms in measured.items():
        for k, m in enumerate(ms):
            rising = m.direction == "rising"
            for item, value, t in (("v_max_v", m.v_max_v, m.t_max_s), ("v_min_v", m.v_min_v, m.t_min_s)):
                tables = [name for name, ss in spans if any(a - tol <= t <= b + tol for a, b in ss)]
                if not tables:
                    continue
                ends_here = rising == (item == "v_max_v")         # levels_reached reads this peak
                reads = set(_PEAK_ITEMS[item]) | ({"levels_reached_v"} if ends_here else set())
                items = list(dict.fromkeys(v.item for v in entries
                                           if v.probe == pin and v.edge_index == k and v.item in reads))
                out.append({
                    "severity": "attention", "probe": pin, "edge": m.direction, "edge_index": k,
                    "measurement": item, "value_v": value, "t_s": t, "tables": tables, "verdict_items": items,
                    "note": (f"attention: {pin} edge {k} ({m.direction}): the peak {item} {value:.4g} V at "
                             f"{t:.4g} s falls where table conductance(s) {', '.join(tables)} run outside "
                             "their I-V tables (the current there is extrapolated linearly, not data); "
                             + (f"the verdicts that read this peak ({', '.join(items)}) are unchanged and "
                                "rest on that extrapolation" if items else "no verdict reads this peak"))})
    return out


def _corner_warnings(r: "PreparedChannel", corners: Optional[Sequence[str]] = None) -> List[str]:
    """Step E fix I1: every corner's own run warnings (``r.corner_warnings``, set by :func:`run_corners`; only
    ``corners`` when given), each once, prefixed with the corner(s) that gave it ("typ, max: ...")."""
    at: Dict[str, List[str]] = {}
    for c, ws in r.corner_warnings.items():
        if corners is None or c in corners:
            for w in dict.fromkeys(ws):
                at.setdefault(w, []).append(c)
    return [f"{', '.join(cs)}: {w}" for w, cs in at.items()]


def _time_left_text(seconds: float) -> str:
    """A rough time left in plain words: to 10 s under a minute, to the minute under 90 minutes, else to a
    tenth of an hour."""
    if seconds < 55:
        return f"about {max(10, int(round(seconds / 10.0)) * 10)} s"
    if seconds < 5400:
        return f"about {max(1, int(round(seconds / 60.0)))} min"
    return f"about {seconds / 3600.0:.1f} h"


def _batch_lines(progress: Progress, prefix: str, *, clock: Callable[[], float] = time.monotonic,
                 every_s: float = PROGRESS_EVERY_S) -> JobProgress:
    """The engine's batch counts (:class:`~coppernicus.engine.si.extract.BatchProgress`) as ``progress``
    lines, e.g. ``CH1: extraction, cut extractions: 1,234 / 16,612 cuts (7 %, 3,000 from the cache), about
    25 min left``. A line when a batch starts (the only one of a batch read whole from the cache), at most
    one per whole percent and per ``every_s`` while it runs, and one when it ends. The time left, a rough
    estimate, is the time per job solved so far in the batch times the jobs left, shown once
    TIME_LEFT_MIN_JOBS were solved and TIME_LEFT_MIN_S went by. A batch whose total is not known gives its
    count without a percent. None without ``progress``."""
    if progress is None:
        return None
    state = {"start": 0.0, "last": 0.0, "pct": -1}

    def line(p: BatchProgress, now: float, pct: Optional[int]) -> None:
        text = f"{prefix}, {p.stage}: {p.done:,}"
        notes = ([] if pct is None else [f"{pct} %"]) + ([f"{p.from_cache:,} from the cache"] if p.from_cache
                                                         else [])
        text += f" / {p.total:,} {p.unit}" if p.total is not None else f" {p.unit}"
        if notes:
            text += f" ({', '.join(notes)})"
        solved, elapsed = p.done - p.from_cache, now - state["start"]
        if p.total is not None and p.done < p.total and solved >= TIME_LEFT_MIN_JOBS \
                and elapsed >= TIME_LEFT_MIN_S:
            text += f", {_time_left_text(elapsed / solved * (p.total - p.done))} left"
        state["last"], state["pct"] = now, -1 if pct is None else pct
        progress(text)

    def report(p: BatchProgress) -> None:
        now = clock()
        pct = None if not p.total else int(100 * p.done / p.total)
        if p.done == p.from_cache:                      # a batch starts
            state["start"] = now
            line(p, now, pct)
        elif p.total is not None and p.done >= p.total:  # it ends
            line(p, now, pct)
        elif now - state["last"] >= every_s and (pct is None or pct > state["pct"]):
            line(p, now, pct)
    return report


def _percent(progress: Progress, text: str) -> Optional[Callable[[float], None]]:
    """The engine's progress fraction as ``progress(text: N %)``, only when the whole percent grows (the
    engine reports every 1000 steps; over MCP each report is a notification)."""
    if progress is None:
        return None
    last = [-1]

    def report(fraction: float) -> None:
        n = int(100 * max(0.0, min(1.0, fraction)))
        if n > last[0]:
            last[0] = n
            progress(f"{text}: {n} %")
    return report


#: 0.7.0: the two for the services of several channels (``si_group``)
batch_lines, percent = _batch_lines, _percent


def run_corners(r: PreparedChannel, confirm_large: bool, progress: Progress, cancelled: Cancel, reuse=None):
    """The accepted transient of every corner (rule D: the later ones reuse the first's step), each
    measured and judged: ({corner: doc}, {corner: entries}, {corner: (times, {pin: volts})}). ``reuse``
    (Task 3.6): an earlier sweep run's first acceptance, reused by every corner here (rule D across runs);
    else the first corner's acceptance is kept in ``r.accepted``."""
    from coppernicus.engine import Cancelled
    from coppernicus.engine.si import solve as so
    pct = r.waveform_error_pct_of_swing
    said: Dict[str, List[str]] = {}
    if r.segmentation_pct_of_swing is not None:   # 0.6.x Task 3.2: the cells' waveform term, on each corner's
        if progress is not None:                  # own circuit (0.6.2); the largest charged to the budget
            progress(f"{r.plan.name}: what the accuracy target's cells change in the waveforms")
        worst = 0.0
        for corner in r.corners:
            v = r.views.get(corner, r)
            try:
                v.segmentation_pct_of_swing, said[corner] = _cells_waveform(v, cancelled)
            except Cancelled:
                raise ServiceError(E.CANCELLED, f"SI solve of {r.plan.name} cancelled") from None
            worst = max(worst, v.segmentation_pct_of_swing)
        pct = max(pct - worst, 0.5 * pct)
    tr_est = r.estimate["transient"]
    if confirm_large:                      # the confirmed estimate is the budget (review S I2)
        budget = so.RunBudget(max_steps=max(so.DEFAULT_MAX_STEPS, int(tr_est["steps"])),
                              max_memory_bytes=2 ** 62)
    else:                                  # the engine's own: half of this machine's memory (review S M1)
        budget = so.RunBudget(max_steps=so.DEFAULT_MAX_STEPS, max_memory_bytes=None)
    docs, entries, waves = {}, {}, {}
    first = reuse                          # Task 3.6: an earlier sweep run's acceptance (rule D)
    for corner in r.order or r.corners:    # Task 3.3: the shortest edge's corner first (rule D)
        v = r.views.get(corner, r)         # that corner's circuit, stimulus and levels (Task 3.3)
        swing = v.v_high_v - v.v_low_v
        if progress is not None:
            progress(f"{r.plan.name}: transient, corner {corner}")
        try:
            kw = dict(swing_v=swing, waveform_error_pct_of_swing=pct, budget=budget, cancel=cancelled,
                      progress=_percent(progress, f"{r.plan.name}: transient, corner {corner}"))
            if first is None:
                acc = so.accept_transient(v.built.circuit, v.start.h0_s, v.window_stop_s, **kw)
                first = r.accepted = acc
            else:
                acc = so.reuse_transient(v.built.circuit, first, v.start.h0_s, v.window_stop_s, **kw)
                if first is reuse and not acc.reused:      # Task 3.6: this run's own search (rule D), once:
                    first = acc                            # its later corners reuse its step
        except Cancelled:
            raise ServiceError(E.CANCELLED, f"SI solve of {r.plan.name} cancelled") from None
        except so.BudgetExceeded as e:
            raise ServiceError(E.SOLVE_TOO_LARGE, f"{r.plan.name}, corner {corner}: {e}",
                               TOO_LARGE_CONFIRMED_HINT if confirm_large else TOO_LARGE_HINT) from None
        try:
            arcs = _arcs_change_pct(v, cancelled)
        except Cancelled:
            raise ServiceError(E.CANCELLED, f"SI solve of {r.plan.name} cancelled") from None
        docs[corner], entries[corner] = _measure_corner(v, acc, corner, arcs)
        docs[corner]["warnings"] += said.get(corner, [])
        waves[corner] = SiCornerWaves(corner, acc.step_s, acc.result.times_s,
                                      {pin: acc.result.node_voltages_v[node]
                                       for pin, node in v.built.probes.items()})
    docs, entries = {c: docs[c] for c in r.corners}, {c: entries[c] for c in r.corners}   # declared order
    r.corner_warnings = {c: list(docs[c]["warnings"]) for c in r.corners}   # Step E fix I1: lifted
    return docs, entries, [waves[c] for c in r.corners]


def solve_si(project, channel: Union[str, Sequence[str], None] = None, sweep=None, *,
             confirm_large: bool = False, progress: Progress = None, cancelled: Cancel = None, out_dir=None,
             workers: Optional[int] = None, said: Said = None,
             session: Optional[Session] = None, quick: bool = False,
             super_quick: bool = False, held: Optional[SiHeld] = None,
             target_pct: Optional[float] = None) -> Dict[str, Any]:
    """The transient of the project's SI channels (``channel``: a name, several, or None for every
    one), as ``coppernicus si solve --json`` prints it (spec A5, Task 2.6): each channel extracted (the
    1.5 cache), its discontinuities and unmodelled loss estimated, built, and solved at an accepted step
    per corner (simple models: one corner, ``nominal``), every probe measured and the receivers judged
    (D8; :data:`SOLVE_ASSUMPTIONS`). Written into ``out_dir`` (default: this session's folder):
    ``<project>_si_solve.json`` and, per channel, ``<project>_<channel>_si_waves.csv`` (the waveforms),
    ``..._si_waves.png`` and ``..._si_z0.png``. Every channel is checked first; a blocked channel blocks
    only itself (its entry carries the error), and when none is left one error names each. Before any
    transient runs, each channel's estimate (the extraction's cuts and time, the transient's steps, memory
    and time) is made; memory beyond this machine's or steps beyond the run budget is ``solve_too_large``
    unless ``confirm_large`` (Q11 a: the estimate is always in the document; :data:`SOLVE_ASSUMPTIONS`). A
    channel that exceeds the budget while it runs is that channel's error, the others kept. ``sweep``
    (Task 3.6, :func:`coppernicus.service.si_sweep.sweep_si`): True or the kinds to run gives the sweep's
    document of one channel instead. ``said(channel, estimate)`` hears each channel's extraction estimate
    before its extraction (``stage`` "extraction") and its transient estimate once it is built (``stage``
    "transient"); ``progress(text)`` hears each stage and the transient's whole percents, ``cancelled()``
    is asked between the stages, between legs, inside each leg's extraction (its walks, cut batches and
    solves) and inside the runs: a cancel is the call's ``cancelled`` error, never a blocked channel.
    ``quick`` (opt-in, Task sectmerge): the quick level (``engine.si.extract.QUICK_FACTOR``: a 4h and a 2h
    solve per cut, no extrapolation, no box check, no skin factor), each section judged against
    ``si.options.quick_error_pct`` and flagged ``quick``, one warning per channel, cached apart from
    full-accuracy results; ``extraction_mode`` gives the mode and target. ``super_quick`` (opt-in, owner
    ruling 2026-12-07; not with ``quick``): the super quick level, as :func:`si_extract`'s; every waveform
    item with a limit or threshold not judged (``signal_integrity.super_quick_entries``), so the verdict is
    never a fail. ``project``: a project file or a :class:`Project` held in memory, as :func:`si_extract`'s;
    ``held`` (0.6.x Task 2.1): a :class:`SiHeld` that receives each solved channel's extraction, solved
    cuts, waves, threshold lines and levels (with ``sweep``: passed on to the sweep). ``target_pct`` (0.6.x
    Task 3.2): the accuracy target (:func:`run_target`), the cells cut for the channel's own edge t_r; the
    waveform term of its cells, computed on each corner's built circuit (at least 2·B), is charged to the
    waveform budget (each corner's ``accuracy``)."""
    t0 = time.perf_counter()
    check_level(quick, super_quick, target_pct)
    if sweep is not None:                  # Task 3.6: the sweeps of D9 (coppernicus.service.si_sweep)
        from coppernicus.service.si_sweep import sweep_si
        return sweep_si(project, channel, sweep, confirm_large=confirm_large, progress=progress,
                        cancelled=cancelled, out_dir=out_dir, workers=workers, said=said, session=session,
                        quick=quick, super_quick=super_quick, held=held, target_pct=target_pct)
    session = session or Session()
    names_in = [channel] if isinstance(channel, str) else (list(channel) if channel else None)
    path, proj, board, names, plans, blocked, load_warn = load_channels(project, names_in, session)
    stackup = project_stackup(board, proj, path.name)
    settings = project_settings(proj, quick, super_quick, target_pct)
    n, _ = resolve_workers(workers)
    window_mm = proj.si.options.window_mm
    folder = out_folder(Path(out_dir) if out_dir else session.out_dir() / "si")
    cache = default_cache()
    ready: List[PreparedChannel] = []
    with session.solving():
        for plan in plans:
            try:
                ready.append(prepare_channel(board, proj, plan, stackup, settings, window_mm, cache, n,
                                             progress, cancelled, said, hooks=RunHooks(held=held)))
            except ChannelBlocked as b:
                blocked.append(_blocked_of(plan.name, b))
            except meshing.MesherUnavailable as e:
                raise ServiceError(E.MESHER_UNAVAILABLE, e.message, e.hint) from None
            except Cancelled:                  # a RuntimeError: the call's, never this channel's failure
                raise ServiceError(E.CANCELLED, f"SI solve of {plan.name} cancelled") from None
            except (EngineError, ValueError, RuntimeError) as e:
                blocked.append(_failed(plan.name, e))
        if not ready and not _all_held(blocked):
            raise _none_left(path, blocked, "solved")
        big = [r for r in ready if too_large(r.estimate)]
        if big and not confirm_large:
            raise ServiceError(E.SOLVE_TOO_LARGE, f"{path.name}: SI solve of {big[0].estimate['text']}",
                               TOO_LARGE_HINT)
        solved = []
        for r in ready:                    # one channel's failure never loses the others (review S I2)
            check_cancel(cancelled, f"SI solve of {r.plan.name}")
            try:
                solved.append((r, *run_corners(r, confirm_large, progress, cancelled)))
            except ServiceError as e:
                if e.code != E.SOLVE_TOO_LARGE:
                    raise
                blocked.append({"name": r.plan.name, "code": e.code, "message": e.message, "hint": e.hint})
            except (EngineError, ValueError, RuntimeError) as e:
                blocked.append(_failed(r.plan.name, e))
    if not solved and not _all_held(blocked):
        raise _none_left(path, blocked, "solved")
    if held is not None:
        for r, _docs, _entries, waves in solved:
            held.extractions[r.plan.name] = r.extraction
            held.waves[r.plan.name] = list(waves)
            held.thresholds[r.plan.name] = threshold_lines(r)
            held.levels[r.plan.name] = (r.v_low_v, r.v_high_v)
        held.keep_only([r.plan.name for r, *_ in solved])
        held.out_dir = folder
    stem = safe_file_name(path.stem)
    bases, name_warn = file_bases(stem, [c.name for c in proj.si.channels],
                                   {r.plan.name for r, *_ in solved})
    channels = []
    try:
        for r, docs, entries, waves in solved:
            base = folder / f"{stem}_{bases[r.plan.name]}_si"
            csv_path = SI.write_wave_csv(waves, base.with_name(base.name + "_waves.csv"),
                                         disclaimer=SI.SUPER_QUICK_DISCLAIMER if super_quick else None)
            png = SI.write_wave_png(waves, threshold_lines(r), base.with_name(base.name + "_waves.png"),
                                    title=r.plan.name, v_low_v=r.v_low_v, v_high_v=r.v_high_v)
            z0 = SI.write_png(r.extraction, base.with_name(base.name + "_z0.png"))
            channels.append((channel_document(r, docs, csv_path, png, z0), entries, r.extraction))
    except OSError as e:
        raise write_error(folder, e) from None
    stack_warn = [f"stackup: {w}" for w in stackup.warnings] + pi_copper_warning(proj) + name_warn
    doc = SI.solve_summary(
        channels, [SI.blocked_doc(b) for b in blocked], names,
        assumptions=list(SOLVE_ASSUMPTIONS) + list(ASSUMPTIONS) + list(stackup.assumptions)
        + [a for r, *_ in solved for a in r.assumptions + r.extraction.assumptions],
        warnings=load_warn + stack_warn + [f"{r.plan.name}: {w}" for r, *_ in solved
                                           for w in channel_warnings(r)],
        versions={"coppernicus": coppernicus.__version__, "extractor": EXTRACTOR_VERSION},
        estimate={"channels": [r.estimate for r in ready]},
        stats={"total_s": time.perf_counter() - t0, "channels": len(solved)},
        project=path.name if proj.path is not None else "")
    doc["board"] = proj.board_path().name
    stamp_level(doc, proj, quick, super_quick, target_pct=target_pct)    # the level, section by section
    doc = meshing.stamp(doc, xsection.MESHER)
    summary_path = folder / f"{stem}_si_solve.json"
    doc["summary_file"] = summary_path.resolve().as_posix()
    text = json.dumps(C.jsonable(doc), indent=1, ensure_ascii=False, allow_nan=False)
    try:
        summary_path.write_text(text, encoding="utf-8")
    except OSError as e:
        raise write_error(folder, e) from None
    return json.loads(text)


_PATH_WARNING = re.compile(r"net (?P<net>.+?), path \d+: (?P<body>.*)", re.S)   # a channel input's
_LEG_WARNING = re.compile(r"leg \d+ \((?P<net>.+?)\): (?P<body>.*)", re.S)        # the extraction's


def channel_warnings(r: PreparedChannel, corners: Optional[Sequence[str]] = None) -> List[str]:
    """The channel's own warnings, then its extraction's, then its corners' run warnings once solved
    (:func:`_corner_warnings`, Step E fix I1; only ``corners`` when given), each once: a channel input's
    "net X, path N: words" is left out when the extraction says "leg M (X): words", the same net and words
    (the queued de-duplication: the pads' closed forms were said twice)."""
    said = {(m["net"], m["body"]) for w in r.extraction.warnings if (m := _LEG_WARNING.fullmatch(w))}
    own = [w for w in r.warnings if not ((m := _PATH_WARNING.fullmatch(w)) and (m["net"], m["body"]) in said)]
    return list(dict.fromkeys(own + list(r.extraction.warnings) + _corner_warnings(r, corners)))


def too_large(estimate: Dict[str, Any]) -> bool:
    """The estimate's transient exceeds this machine's memory or the run budget's steps (confirm_large)."""
    t = estimate["transient"]
    return bool(t["exceeds_memory"] or t["exceeds_steps"])


def threshold_lines(r: PreparedChannel) -> Dict[str, Dict[str, float]]:
    """Per receiver pin, its thresholds as named levels for the waveform plot."""
    return {pin: {"VIL": th.vinl_v, "VIH": th.vinh_v} for pin, th in r.thresholds.items() if th is not None}


def channel_document(r: PreparedChannel, docs: Dict[str, Any], csv_path: Path, png: Path,
                       z0: Path) -> Dict[str, Any]:
    st = r.stimulus
    return {
        "name": r.plan.name,
        "extraction": SI.channel_doc(r.extraction),
        "model": _model_doc(r),
        "stimulus": {"kind": st.kind, "edges": [{"t_s": t, "direction": d} for t, d in st.edges],
                     "ramp_s": st.ramp_s, "edge_10_90_s": st.edge_10_90_s, "stop_s": st.stop_s,
                     "settling_allowance_s": r.allowance_s, "window_stop_s": r.window_stop_s,
                     "t_r_s": r.t_r_s, "t_r_note": r.t_r_note},
        "loss": r.loss,
        "corners": docs,
        "probes": list(r.built.probes),
        "waveform_csv": csv_path.resolve().as_posix(), "waveform_png": png.resolve().as_posix(),
        "z0_png": z0.resolve().as_posix(),
    }


# --------------------------------------------------------------- the IBIS production path (Task 3.3)
#
# A channel whose driver or a receiver names an si.models entry (model + buffer) is prepared here
# (prepare_channel hands it over): each entry is resolved in the user's IBIS library (D15,
# ibis_library.resolve_project_models) and exactly the bytes read_verified checked are parsed; each end's
# pad is assembled at each corner (Task 3.2's assemble_pin: [Pin], buffer, package, thresholds, against
# every pad of the part's footprint) and built as Task 0.4b's driver element / ibis_receiver into Task
# 2.1's builder. Anything the file or the project's names do not give blocks the channel (si_ibis_invalid,
# never a silent fallback); a file not in the library leaves it not judged (si_ibis_not_in_library).

IBIS_CORNERS = ("typ", "min", "max")    # D9: an IBIS channel's corners when its driver lists none

IBIS_ASSUMPTIONS = (
    "IBIS models (Task 3.3): each si.models entry is resolved in the IBIS library (D15) and exactly the "
    "bytes checked against its sha256 are parsed; each end's pad is assembled from its component (Task "
    "3.2: its [Pin] row, buffer, package and thresholds, the [Pin] layout checked against every pad of the "
    "part's footprint) and built as Task 0.4b's driver or receiver element at each corner. A problem of the "
    "file or of the project's names blocks the channel (si_ibis_invalid; nothing is replaced silently); a "
    "file that is not in the library leaves it not judged (si_ibis_not_in_library).",
    "IBIS corners (D9, IBIS 8.0 section 9): typ, min and max unless the driver lists its own; min is "
    "slow/weak, max fast/strong. C_comp and the [Package] R, L, C are paired with the corner by magnitude: "
    "the min corner takes the larger of the min and max columns, the max corner the smaller, typ the typ "
    "column (each end's columns are in its model document); a [Pin] row's R/L/C or a package model, when "
    "given, replace [Package] (IBIS 8.0 [Package Model] > [Pin] > [Package]).",
    "IBIS edge time and swing per corner (Task 2.2): the driver's t_r is its [Ramp] shorter 20-80 % time of "
    "the two edges at the corner / 0.6 (extract.ramp_time_0_100_s; a corner without [Ramp] takes its "
    "full-swing V-T tables, solve.ibis_rise_0_100_s), the stimulus' edges 0-100 % ramps of that t_r, and the "
    "swing its pull-up minus pull-down reference at the corner. The extraction and the builder's merge "
    "decisions use the shortest t_r of the corners: one circuit topology for every corner.",
    "IBIS time step (rule D): the accepted step is found once, on the corner with the shortest edge (run "
    "first), and reused by the other corners, each with its own start step (a corner whose own start step "
    "is below the accepted step is accepted anew, said in its warnings).",
    "IBIS verdict sources (D8): a receiver's Vinh/Vinl ([Model Spec] over [Model]) and its [Model Spec] "
    "S_overshoot/D_overshoot limits at each corner come from its model, each verdict citing the file, the "
    "model and the keyword; without Vinh/Vinl the levels are not judged (the IBIS default 0.8/2.0 V is not "
    "manufacturer data) unless the receiver sets thresholds or a JESD8 preset, which replace the model's "
    "(noted).",
    "IBIS and simple ends together: a simple end is the same at every corner of the channel (an IBIS "
    "driver's corners, or typ, min and max under a simple driver); a channel of simple ends only runs the "
    "one corner nominal.",
)


#: Added for a channel whose driver is an ECL model.
ECL_ASSUMPTION = (
    "ECL driver: its [Pullup] and [Pulldown] both refer to its supply (IBIS 8.0 section 6.1), so its swing "
    "and its low and high levels are the two DC levels of its pin on this channel, held low and held high, "
    "with the channel's own termination; a channel that gives it no DC path to a lower voltage is not "
    "solved.")


class _IbisProblem(ChannelBlocked):
    """A channel the IBIS production path cannot solve: its code (si_ibis_invalid blocks it,
    si_ibis_not_in_library leaves it not judged), the text and the hint of the problem itself. ``cause``: the
    reason when the file itself is the problem (not in the library, changed, invalid, its folder refused),
    "" when it is the project's choice (a buffer, a component); ``file``: the name of a file not there."""

    def __init__(self, code: str, text: str, hint: str = "", *, file: str = "", cause: str = ""):
        super().__init__(code, text)
        self.hint, self.file, self.cause = hint, file, cause


@dataclass
class _IbisFiles:
    """An si.models entry resolved: the .ibs index (exactly the bytes the library verified, cited by
    its library name), the indexes of the .pkg it names, the warnings of the library folder; one
    AssemblyCache for its pins (a model parsed once)."""
    name: str
    model: Any                             # project.SiModel
    index: Any
    package_indexes: Tuple[Any, ...] = ()
    cache: Any = None
    warnings: Tuple[str, ...] = ()

    @property
    def file(self) -> str:
        return self.index.file


@dataclass
class _IbisEnd:
    """One end's IBIS model at one corner: the assembled pin (Task 3.2) and, for the driver, its driver
    model (Task 0.4b's ``driver_model``: the buffer and the Ku/Kd of both edges)."""
    pin: str
    role: str
    corner: str
    files: _IbisFiles
    assembled: Any
    driver: Any = None

    @property
    def buffer(self):
        return self.driver.buffer if self.driver is not None else self.assembled.buffer


def uses_ibis(ch: SiChannel) -> bool:
    return bool((ch.driver is not None and ch.driver.model) or any(r.model for r in ch.receivers))


def _channel_corners(ch: SiChannel) -> List[str]:
    """The corners a channel runs at, from the project alone (as :func:`prepare_channel` and
    :func:`_prepare_ibis` choose them): a channel of simple ends ``nominal``; with an IBIS end its IBIS
    driver's corners, or typ, min and max under a simple driver (Step E fix M2: checked before any work)."""
    if not uses_ibis(ch):
        return [NOMINAL]
    return list(ch.driver.corners) if ch.driver is not None and ch.driver.model else list(IBIS_CORNERS)


def _blocked_of(name: str, b: ChannelBlocked) -> Dict[str, Any]:
    """The entry of a channel ``b`` stops (:func:`_blocked`'s), an IBIS problem's with its own hint and,
    for a file not in the library, verdict not_judged (Task 3.3)."""
    if not isinstance(b, _IbisProblem):
        return _blocked(name, [(b.code, b.text)])
    entry = {"name": name, "code": b.code, "message": f"not solved: {b.text}",
             "hint": b.hint or HINTS[b.code]}
    if b.code == E.SI_IBIS_NOT_IN_LIBRARY:
        entry["verdict"] = SI.NOT_JUDGED
    return entry


def _all_held(entries: Sequence[Dict[str, Any]]) -> bool:
    """Every entry is a channel left not judged (no channel failed or was blocked): a document, not an
    error, even when no channel was solved."""
    return bool(entries) and all(b.get("verdict") == SI.NOT_JUDGED for b in entries)


def _library_problem(name: str, model, e, project_dir) -> _IbisProblem:
    """An IbisLibraryError of si model ``name`` as the channel's problem: a referenced file absent from
    the library (not there, or only with another sha256) leaves the channel not judged with the import
    hint; anything else (changed since it was imported, unreadable, a folder refused) blocks it."""
    from coppernicus import ibis_library as LIB
    from coppernicus.project import IbisLibraryError
    refs = [model.ibis] + ([model.package_pkg] if model.package_pkg is not None else [])
    try:
        folder = LIB.library_folder(project_dir=project_dir).path
        absent = [r for r in refs if not LIB.ibis_library_file(folder, r).is_file()]
    except (IbisLibraryError, OSError):
        absent = []
    if not absent:
        return _IbisProblem(E.SI_IBIS_INVALID, e.message, e.hint, cause=e.message)
    return _IbisProblem(E.SI_IBIS_NOT_IN_LIBRARY, f"{e.message}: the channel is not judged",
                        f"{e.hint}: `coppernicus si ibis import FILE` with the path of your copy of "
                        f"{absent[0].library} (a .ibs brings the .pkg its [Package Model] names), into the "
                        "library this solve uses (COPPERNICUS_IBIS_LIBRARY or `coppernicus si ibis library` "
                        "chooses it), then solve again", file=absent[0].library, cause=e.message)


def ibis_files(project: Project, names: Sequence[str], *, project_dir=None) -> Dict[str, _IbisFiles]:
    """The si.models entries ``names`` resolved in the user's IBIS library (module section above): raises
    :class:`_IbisProblem`."""
    from coppernicus import ibis_library as LIB
    from coppernicus.engine.si.ibis import IbisParseError, index_ibis_text
    from coppernicus.engine.si.ibis.assembly import AssemblyCache
    from coppernicus.project import IbisLibraryError
    if project_dir is None and project.path is not None:   # the folder checks of resolve and of a problem
        project_dir = Path(project.path).parent
    out: Dict[str, _IbisFiles] = {}
    for name in dict.fromkeys(names):
        m = project.si.model(name)
        refs = [m.ibis] + ([m.package_pkg] if m.package_pkg is not None else [])
        try:
            folder = LIB.resolve_project_models(project, [name], project_dir=project_dir).library
            data = [LIB.read_verified(ref, folder.path, owner=f"si model {name}") for ref in refs]
        except IbisLibraryError as e:
            raise _library_problem(name, m, e, project_dir) from None
        indexes = []
        for ref, d in zip(refs, data):
            try:
                indexes.append(index_ibis_text(d, ref.library))
            except IbisParseError as e:
                text = f"si model {name}: {ref.library} in the IBIS library is not a valid IBIS file: {e}"
                raise _IbisProblem(E.SI_IBIS_INVALID, text, "fix the file or ask its vendor for a valid one, "
                                   "then import it again", cause=text) from None
        out[name] = _IbisFiles(name, m, indexes[0], tuple(indexes[1:]), AssemblyCache(),
                               tuple(f"IBIS library: {w}" for w in folder.warnings))
    return out


def _ibis_end(files: _IbisFiles, pin: str, buffer: str, corner: str, *, role: str,
              board_pins=None) -> _IbisEnd:
    """Channel pin ``pin`` ("REF.PIN") of si model ``files`` with the project's ``buffer`` at ``corner``
    as ``role`` ("driver" or "receiver"): the pad assembled (Task 3.2; ``board_pins``: every pad of the
    part's footprint), the driver model built for a driver. Any assembly issue, a buffer that cannot take
    the role, or a driver model that fails to build blocks the channel (:class:`_IbisProblem`, the si.models
    entry, the pin and the corner named, each issue's candidates and hint kept)."""
    from coppernicus.engine.si.ibis import driver as D
    from coppernicus.engine.si.ibis.assembly import assemble_pin
    _, pad = _split_pin(pin)
    m = files.model
    ap = assemble_pin(files.index, m.component or None, pad, corner=corner, model_name=buffer or None,
                      package_model=m.package_model or None, package_indexes=files.package_indexes,
                      board_pins=board_pins, cache=files.cache)
    who = f"si model {files.name}, {role} {pin} at the {corner} corner"
    if ap.issues:
        text = "; ".join(f"{i.code}: {i.message}"
                         + (f" (candidates: {', '.join(i.candidates)})" if i.candidates else "")
                         for i in ap.issues)
        hint = " Also: ".join(dict.fromkeys(i.hint for i in ap.issues if i.hint))
        broken = any(i.code in ("ibis_model_error", "ibis_package_error") for i in ap.issues)
        text = f"{who}: {text}"
        raise _IbisProblem(E.SI_IBIS_INVALID, text, hint, cause=text if broken else "")
    if not (ap.can_drive if role == "driver" else ap.can_receive):
        raise _IbisProblem(E.SI_IBIS_INVALID, f"{who}: model {ap.model_name} of IBIS {files.file} "
                           f"(Model_type {ap.model.model_type}) cannot be a {role} in 0.6",
                           f"name a buffer that can be a {role} (Model_type "
                           f"{', '.join(D.DRIVER_TYPES if role == 'driver' else D.RECEIVER_TYPES)})")
    end = _IbisEnd(pin, role, corner, files, ap)
    if role == "driver":
        try:
            end.driver = D.driver_model(ap.model, corner)
        except D.IbisDriverError as e:
            raise _IbisProblem(E.SI_IBIS_INVALID, f"{who}: the driver model of {ap.model_name} cannot be "
                               f"built ({e}); it is never replaced by another model",
                               "choose another buffer, or check the file's tables for this corner") from None
    return end


def _ibis_ramp_0_100_s(model, corner: str) -> Tuple[float, str]:
    """An IBIS driver's 0-100 % edge at ``corner`` (Task 2.2): its [Ramp] shorter 20-80 % time of the
    two edges / 0.6 (``extract.ramp_time_0_100_s``); a corner without [Ramp] takes its full-swing V-T
    tables (``solve.ibis_rise_0_100_s``). (t_r_s, the note)."""
    from coppernicus.engine.si import solve as so
    from coppernicus.engine.si.extract import ramp_time_0_100_s
    found = []
    for edge in ("r", "f"):
        v = None if model.ramp is None else getattr(getattr(model.ramp, f"dv_dt_{edge}"), corner)
        if v is not None and v.dt_s > 0:
            found.append((float(v.dt_s), f"[Ramp] dV/dt_{edge} {corner}"))
    if not found:
        return so.ibis_rise_0_100_s(model, (corner,))
    dt, where = min(found)
    t_r = ramp_time_0_100_s(dt, "20-80")
    return t_r, f"{corner}: t_r = {t_r:.6g} s, the shorter 20-80 % time of [Ramp] ({dt:.6g} s, {where}) / 0.6"


def _ibis_ramp_na_warnings(model, corner: str, who: str) -> List[str]:
    """Step E fix M1 (review I M1): each [Ramp] edge that is NA (or not a positive time) at ``corner``,
    said, never silent: :func:`_ibis_ramp_0_100_s` then takes the other edge's [Ramp] alone, and that
    edge's V-T tables are not consulted (both NA: the full-swing V-T tables). ``who`` names the driver."""
    if model.ramp is None:
        return []                          # no [Ramp] at all: the t_r note names the V-T tables used
    missing = [e for e in ("r", "f")
               if (v := getattr(getattr(model.ramp, f"dv_dt_{e}"), corner)) is None or not v.dt_s > 0]
    if not missing:
        return []
    if len(missing) == 2:
        return [f"{who}: [Ramp] dV/dt_r and dV/dt_f are both NA at the {corner} corner: t_r there comes from "
                "the full-swing V-T tables (solve.ibis_rise_0_100_s)"]
    (e,) = missing
    other = "f" if e == "r" else "r"
    return [f"{who}: [Ramp] dV/dt_{e} is NA at the {corner} corner: t_r there is the [Ramp] "
            f"dV/dt_{other} edge alone; the dV/dt_{e} edge's V-T tables are not consulted, so a faster "
            f"dV/dt_{e} edge would not set t_r (the extraction's short rule, the merge decisions, the start "
            "step and the corner order read it)"]


def _ibis_end_warnings(built: Dict[str, Any], ends: Dict[str, Dict[str, _IbisEnd]]) -> Tuple[List[str], set]:
    """The ends' warnings once each (notes: one entry per distinct message per channel): each pin's
    assembly warnings and its element's (the builder's ``NAME (KIND): words``) over every corner, the ends
    saying the same words named together. Returns (the warnings, the builder's lines they replace)."""
    labels: Dict[str, List[str]] = {}
    said = set()
    for c, e in ends.items():
        for end in e.values():
            for w in end.assembled.all_warnings:
                labels.setdefault(w, []).append(f"{end.role} {end.pin}")
        for s in built[c].subcircuits:
            if s.kind not in ("ibis_driver", "ibis_receiver"):
                continue
            label = next((f"{x.role} {x.pin}" for x in e.values()
                          if s.name in (f"drv.{x.pin}", f"rx.{x.pin}")), s.name)
            for w in s.warnings:
                said.add(f"{s.name} ({s.kind}): {w}")
                labels.setdefault(w, []).append(label)
    return [f"{', '.join(dict.fromkeys(who))}: {w}" for w, who in labels.items()], said


def _ecl_levels(built, end: _IbisEnd) -> Tuple[float, float]:
    """An ECL driver's two levels at its pin on the built channel (``engine.si.ibis.ecl``); a channel that
    does not bias it is blocked: its waveform would come from the tables' leakage."""
    from coppernicus.engine.si.ibis.ecl import EclBiasError, ecl_bias
    try:
        b = ecl_bias(built.circuit, f"drv.{end.pin}", built.probes[end.pin], end.driver)
    except EclBiasError as e:
        raise _IbisProblem(E.SI_CHANNEL_BLOCKED, f"driver {end.pin} at the {end.corner} corner: {e}",
                           ECL_BIAS_HINT) from None
    return b.v_low_v, b.v_high_v


def ecl_pair_levels(built, p: PreparedChannel, n: PreparedChannel, corner: str) -> None:
    """Two ECL drivers in the circuit of their pair (``engine.si.build_group.BuiltGroup``): checked there,
    with what is between the lines, and their levels at ``corner`` set to those they have in it (each
    channel's own were found with the other line absent). Nothing for other drivers. Raises
    :class:`ChannelBlocked` when one is cut off."""
    from coppernicus.engine.si.ibis.ecl import EclBiasError, ecl_pair_bias
    views = [at_corner(r, corner) for r in (p, n)]
    if any(v.ecl is None for v in views):
        return
    lines = [(f"drv.{v.channel.driver.pin}", built.probes[v.plan.name][v.channel.driver.pin], v.ecl)
             for v in views]
    try:
        levels = ecl_pair_bias(built.circuit, lines)
    except EclBiasError as e:
        raise ChannelBlocked(E.SI_CHANNEL_BLOCKED, f"at the {corner} corner: {e}") from None
    for v, (low, high) in zip(views, levels):
        v.v_low_v, v.v_high_v = low, high


def _ecl_rail_warnings(shunt_parts, pin: str, buffers: Mapping[str, Any]) -> List[str]:
    """An ECL driver's levels follow its supply, which is another at each corner; a termination's
    ``rail_v`` is one number: said, with both."""
    rails = {p.other_net: p.rail_v for p in shunt_parts if p.rail_v and p.element == "R"}
    supply = {c: b.pullup_ref_v for c, b in buffers.items() if b.ecl}
    if not rails or len(set(supply.values())) < 2:
        return []
    return [f"driver {pin} (ECL): its supply is " + ", ".join(f"{v:g} V ({c})" for c, v in supply.items())
            + ", while " + ", ".join(f"{n} stays at {v:g} V" for n, v in rails.items())
            + " at every corner (rail_v): right only if that voltage does not follow the driver's supply"]


def _ibis_end_doc(end: _IbisEnd) -> Dict[str, Any]:
    """One end's model at its corner, for the document: C_comp and the package with the columns used,
    the levels, the pad's mapping; a receiver's thresholds and overshoot limits with their sources."""
    ap, buf = end.assembled, end.buffer
    pkg = ap.package
    doc = {"c_comp_f": buf.c_comp.total_f, "c_comp_source": buf.c_comp.source,
           "c_comp_reason": buf.c_comp.reason,
           "package": None if pkg is None else {"r_ohm": pkg.r_ohm, "l_h": pkg.l_h, "c_f": pkg.c_f,
                                                "source": pkg.source, "columns": dict(pkg.columns)},
           "package_model": ap.package_model or None, "pin_layout": ap.pin_layout,
           "pin_mapping": ap.pin_mapping}
    if not buf.ecl:                        # an ECL driver's levels are the channel's (_ecl_levels)
        doc.update(v_low_v=float(buf.pulldown_ref_v), v_high_v=float(buf.pullup_ref_v))
    if end.role == "driver":
        doc["reduced_accuracy_reasons"] = list(end.driver.reduced_accuracy_reasons)
    return doc


def _thresholds_doc(th) -> Optional[Dict[str, Any]]:
    if th is None:
        return None
    return {"vinl_v": th.vinl_v, "vinh_v": th.vinh_v, "vinl_source": th.vinl_source.to_dict(),
            "vinh_source": th.vinh_source.to_dict()}


def _overshoot_doc(ol) -> Optional[Dict[str, Any]]:
    if ol is None:
        return None
    out = {}
    for key, value, src in (("s_overshoot_high_v", ol.high_v, ol.high_source),
                            ("s_overshoot_low_v", ol.low_v, ol.low_source),
                            ("d_overshoot_high_v", ol.dynamic_high_v, ol.dynamic_high_source),
                            ("d_overshoot_low_v", ol.dynamic_low_v, ol.dynamic_low_source),
                            ("d_overshoot_time_s", ol.dynamic_time_s, ol.dynamic_time_source)):
        if value is not None:
            out[key] = {"value": value, "source": src.to_dict()}
    return out


def _ibis_ends(board, project: Project, ch: SiChannel, pins: Optional[Sequence[str]] = None
               ) -> Tuple[Dict[str, _IbisFiles], Dict[str, Dict[str, _IbisEnd]]]:
    """The models' files, and the channel's ends with an IBIS model (``pins``: of these only) assembled at
    every corner it runs at: corner -> pin -> end. Raises :class:`_IbisProblem`."""
    asked = [(x, role) for x, role in ((ch.driver, "driver"), *((r, "receiver") for r in ch.receivers))
             if x is not None and x.model and (pins is None or x.pin in pins)]
    files = ibis_files(project, [x.model for x, _ in asked])
    pads = {ref: CH.footprint_pins(board, ref) for ref in {_split_pin(x.pin)[0] for x, _ in asked}}
    return files, {c: {x.pin: _ibis_end(files[x.model], x.pin, x.buffer, c, role=role,
                                        board_pins=pads[_split_pin(x.pin)[0]]) for x, role in asked}
                   for c in _channel_corners(ch)}


def ibis_problems(board, project: Project, ch: SiChannel) -> List[ChannelBlocked]:
    """What :func:`_ibis_ends` finds wrong with each end of the channel, one entry an end; nothing is
    extracted (for service modules that say it before a long run)."""
    out: List[ChannelBlocked] = []
    for x in (ch.driver, *ch.receivers):
        if x is not None and x.model:
            try:
                _ibis_ends(board, project, ch, [x.pin])
            except ChannelBlocked as e:
                out.append(e)
    return out


def _prepare_ibis(board, project: Project, plan: ChannelPlan, stackup: SiStackup, settings: ExtractorSettings,
                  window_mm, cache, workers: int, progress: Progress, cancelled: Cancel,
                  said: Said = None, *, hooks: Optional[RunHooks] = None) -> PreparedChannel:
    """:func:`prepare_channel` for a channel with an IBIS end (module section above,
    :data:`IBIS_ASSUMPTIONS`): every model resolved and every end assembled at every corner before anything
    is extracted, then one extraction at the shortest t_r of the corners and one circuit per corner. Returns
    the PreparedChannel of the corner run first (the shortest edge) carrying every corner's own (``views``),
    the run order and the ends' document; raises ChannelBlocked / :class:`_IbisProblem`. ``hooks`` as
    :func:`prepare_channel`'s (the reuse when the shortest t_r is the earlier run's; ``edit_built`` on every
    corner's built channel)."""
    hooks = hooks or RunHooks()
    reuse, edit_inputs, edit_built, raw = hooks.reuse, hooks.edit_inputs, hooks.edit_built, hooks.raw
    from coppernicus.engine.si import build as B
    from coppernicus.engine.si import solve as so
    from coppernicus.engine.si.ibis.driver import IbisDriverError, ibis_receiver
    from coppernicus.engine.si.ibis.simple import (
        SimpleModelError,
        receiver_thresholds,
        simple_driver,
        simple_receiver,
    )
    from coppernicus.engine.si.stimulus import StimulusError, build_stimulus, driver_edges
    ch = project.si.channel(plan.name)
    opts = project.si.options
    d = ch.driver
    corners = _channel_corners(ch)
    files, ends = _ibis_ends(board, project, ch)     # every corner assembled before anything is extracted
    stims, t_r_c, notes, edges = {}, {}, {}, {}
    ramp_warn: List[str] = []              # Step E fix M1
    for c in corners:
        if d.model:
            ramp_warn += _ibis_ramp_na_warnings(ends[c][d.pin].assembled.model, c,
                                                f"si model {d.model}, driver {d.pin}")
            try:
                edge, notes[c] = _ibis_ramp_0_100_s(ends[c][d.pin].assembled.model, c)
            except ValueError as e:
                raise _IbisProblem(E.SI_IBIS_INVALID, f"si model {d.model}, driver {d.pin} at the {c} "
                                   f"corner: {e}",
                                   "choose another buffer: its edge time cannot be read") from None
            kw = {"ramp_0_100_s": edge}
        else:
            edge, kw = so.rise_0_100_s(d.simple.edge_10_90_s), {"edge_10_90_s": d.simple.edge_10_90_s}
            notes[c] = f"{c}: the simple driver's edge {edge:.6g} s (0-100 %)"
        try:
            stims[c] = build_stimulus(ch.stimulus, **kw)
        except StimulusError as e:
            raise ChannelBlocked(E.SI_CHANNEL_INVALID, f"stimulus: {e}") from None
        edges[c] = kw
        if not stims[c].edges:
            raise ChannelBlocked(E.SI_CHANNEL_INVALID, "the stimulus has no edge list (a pwl that is not a "
                           "series of full-swing transitions): nothing to measure; use a step, pulse, clock, "
                           "sequence or prbs, or a pwl of full-swing transitions")
        t_r_c[c], _ = so.shortest_rise_0_100_s({"stimulus": stims[c].ramp_s, d.pin: edge})
    order = sorted(corners, key=lambda c: t_r_c[c])        # stable: ties keep the declared order
    first = order[0]
    t_r = t_r_c[first]
    t_r_note = (f"rise time t_r per corner ({'; '.join(notes[c] for c in corners)}): the extraction, the "
                f"builder's merge decisions and the first run take the shortest, {t_r:.6g} s ({first})")
    pct = float(opts.waveform_error_pct_of_swing)
    what = f"SI solve of {plan.name}"
    check_cancel(cancelled, what)
    reused = reuse.extracted if reuse is not None and reuse.t_r_s == t_r else None    # Task 3.6
    by_path: Dict[tuple, Any] = {}           # the legs' extractions: the build takes them (no second pass)
    if reused is not None:
        est, extraction, inputs = dict(reused[0], cuts_to_solve=0, time_s=0.0, reused=True), *reused[1:3]
    else:
        cutters = {} if hooks.cutters is None else hooks.cutters
        no = unbuildable(board, project, plan, stackup, settings, window_mm, cache, cancelled)
        if no is not None:
            raise no
        est = extraction_estimate(board, plan, stackup, settings, window_mm, cache, workers,
                                  cancelled=cancelled, cutters=cutters, loss_seen=set(),
                                  covered=hooks.covered)
        if said is not None:
            said(plan.name, {"channel": plan.name, "stage": "extraction", "extraction": dict(est),
                             "text": f"{plan.name}: extraction {est['text']}"})
        extraction = _extract(board, plan, stackup, settings, window_mm, cache, est["workers"], est, progress,
                              cancelled, t_r_s=t_r, waveform_error_pct_of_swing=pct, cutters=cutters, raw=raw,
                              held=hooks.held, by_path=by_path, t_r_note=t_r_note, covered=hooks.covered)
    check_cancel(cancelled, what)
    if progress is not None:
        progress(f"{plan.name}: building the circuit (corners {', '.join(corners)})")
    if reused is None:
        inputs = B.channel_inputs(board, ch, stackup, settings=settings, cache=cache, window_mm=window_mm,
                                  workers=est["workers"], t_r_s=t_r, waveform_error_pct_of_swing=pct,
                                  cancelled=cancelled, extractions=by_path,
                                  across_parts=[p.ref for p in plan.across_parts])
        check_cancel(cancelled, what)
        if inputs.blocked:
            raise ChannelBlocked(E.SI_CHANNEL_BLOCKED,
                           "cannot be built: " + "; ".join(i.message for i in inputs.issues))
    temp_c, temp_from = project.si_copper_temp_c()
    if reused is not None:
        loss, loss_notes, loss_warn = reused[3:6]
    else:
        loss, loss_notes, loss_warn = _loss(inputs, stackup, t_r, temp_c, settings, pct, cache,
                                            est["workers"], progress, cancelled, plan.name, workers,
                                            one_cut=hooks.covered is not None)
    extracted = reused or (est, extraction, inputs, loss, loss_notes, loss_warn)
    if edit_inputs is not None:
        inputs = edit_inputs(inputs)

    def driver_of(c: str, stim):
        if d.model:
            e = ends[c][d.pin]
            return lambda name, node: e.driver.element(name, node, driver_edges(stim),
                                                       package=e.assembled.package).subcircuit
        s = d.simple
        return lambda name, node: simple_driver(name, node, r_out_ohm=s.r_out_ohm, v_high_v=s.v_high_v,
                                                v_low_v=s.v_low_v, edge_10_90_s=s.edge_10_90_s,
                                                c_comp_f=s.c_comp_f, stimulus=stim)

    def receiver_of(c: str, x):
        if x.model:
            e = ends[c][x.pin]
            return lambda name, node: ibis_receiver(name, node, e.assembled.model, c,
                                                    package=e.assembled.package).subcircuit
        return lambda name, node: simple_receiver(name, node, c_in_f=float(x.c_in_f),
                                                  thresholds=x.thresholds).subcircuit

    def ends_for(c: str):
        return lambda stim: B.ChannelEnds(B.ChannelEnd(d.pin, driver_of(c, stim)),
                                          tuple(B.ChannelEnd(x.pin, receiver_of(c, x)) for x in ch.receivers),
                                          rise_s=t_r)

    def build(c: str, x, merge=True):
        b = B.build_channel(x, ends=ends_for(c)(stims[c]), copper_temp_c=temp_c,
                            waveform_error_pct_of_swing=pct, merge=merge)
        return b if b.blocked or edit_built is None else edit_built(b)             # Task 3.6
    built, thresholds, th_notes, overshoot, levels, starts = {}, {}, [], {}, {}, {}
    th_by: Dict[str, List[str]] = {}      # Step E fix M3: each corner's threshold notes
    for c in order:
        try:
            built[c] = build(c, inputs)
        except IbisDriverError as e:
            raise _IbisProblem(E.SI_IBIS_INVALID, f"the {c} corner cannot be built: {e}",
                               HINTS[E.SI_IBIS_INVALID]) from None
        except (SimpleModelError, B.BuildError) as e:
            raise ChannelBlocked(E.SI_CHANNEL_INVALID, f"cannot be built: {e}") from None
        if built[c].blocked:
            raise ChannelBlocked(E.SI_CHANNEL_BLOCKED,
                           "cannot be built: " + "; ".join(i.message for i in built[c].issues))
        thresholds[c], overshoot[c] = {}, {}
        for x in ch.receivers:
            ap = ends[c][x.pin].assembled if x.model else None
            th, more = (receiver_thresholds(x.thresholds, model=ap.model, file=files[x.model].file, corner=c)
                        if ap is not None else receiver_thresholds(x.thresholds))
            thresholds[c][x.pin] = th
            th_by.setdefault(c, []).extend(f"receiver {x.pin} ({c}): {n}" for n in more)
            th_notes += [f"receiver {x.pin} ({c}): {n}" for n in more]
            if ap is not None and ap.overshoot is not None:
                overshoot[c][x.pin] = ap.overshoot
        buf = ends[c][d.pin].buffer if d.model else None
        if buf is not None and buf.ecl:
            levels[c] = _ecl_levels(built[c], ends[c][d.pin])
        else:
            levels[c] = ((float(buf.pulldown_ref_v), float(buf.pullup_ref_v)) if buf is not None
                         else (d.simple.v_low_v, d.simple.v_high_v))
        starts[c] = so.start_step(built[c].circuit, t_r_c[c], opts.timestep_factor)
    circuit = built[first].circuit
    total = math.fsum(t for _, t in so.line_delays(circuit))
    allowance = max(SETTLE_ROUND_TRIPS * max(2.0 * total, t_r_c[c]) for c in corners)
    stop_s = stims[first].stop_s
    last_end = max(stims[c].edges[-1][0] + stims[c].ramp_s for c in corners)
    window = max(max(stims[c].stop_s, stims[c].edges[-1][0] + stims[c].ramp_s
                     + SETTLE_ROUND_TRIPS * max(2.0 * total, t_r_c[c])) for c in corners)
    warnings: List[str] = []
    if window > stop_s:
        warnings.append(f"the stimulus' stop_s {stop_s:.4g} s is shorter than the last edge's ramp end "
                        f"({last_end:.4g} s, the slowest corner) plus the settling allowance "
                        f"({allowance:.4g} s, {SETTLE_ROUND_TRIPS} round trips of the channel's {total:.4g} "
                        f"s of line): the window is extended to {window:.4g} s")
    h0 = starts[first].h0_s
    per_step = SECONDS_PER_STEP + SECONDS_PER_STEP_PER_ELEMENT * len(circuit.elements)
    run = so.first_pair_estimate(circuit, h0, window)
    later = (len(corners) - 1) * int(math.ceil(window / h0 - 1e-9))   # rule D: one run per later corner
    machine = machine_memory_bytes()
    exceeds = machine is not None and run.memory_bytes > machine
    max_steps = so.DEFAULT_MAX_STEPS
    over_steps = run.steps > max_steps
    seconds = (run.steps + later) * per_step
    t_text = (f"transient: {run.steps} grid steps for the first pair (corner {first}, h0 {h0:.4g} s and h0/2 "
              f"to {window:.4g} s; halvings add more) and {later} for the {len(corners) - 1} later "
              "corner(s), "
              f"against a run budget of {max_steps} steps" + (": over it" if over_steps else "")
              + f", about {run.memory_bytes / 2 ** 20:.3g} MB"
              + (f" against this machine's {machine / 2 ** 30:.3g} GB" if machine else "")
              + (": it could exceed this machine's memory" if exceeds else "")
              + f"; about {seconds:.3g} s ({per_step * 1e6:.3g} us per step, a measured figure for simple "
              "models, not a bound: IBIS elements are nonlinear and slower; halvings add more)")
    estimate = {"channel": plan.name, "extraction": dict(est),
                "transient": {"start_step_s": h0, "stop_s": window, "steps": run.steps,
                              "max_steps": max_steps, "exceeds_steps": over_steps,
                              "steps_later_corners": later, "memory_bytes": run.memory_bytes,
                              "machine_memory_bytes": machine, "exceeds_memory": exceeds, "time_s": seconds,
                              "time_per_step_s": per_step, "corner_count": len(corners)},
                "text": f"{plan.name}: extraction {est['text']}; {t_text}"}
    if said is not None:
        said(plan.name, dict(estimate, stage="transient", text=f"{plan.name}: {t_text}"))
    end_warn, replaced = _ibis_end_warnings(built, ends)
    if d.model:
        warnings += _ecl_rail_warnings(inputs.shunt_parts, d.pin, {c: ends[c][d.pin].buffer for c in corners})
    ecl = d.model and ends[first][d.pin].buffer.ecl
    common = [*IBIS_ASSUMPTIONS, *([ECL_ASSUMPTION] if ecl else []), t_r_note,
              f"copper at {temp_c:g} degC ({temp_from})", *loss_notes]

    def own_notes(c: str) -> List[str]:
        """The corner's own stimulus, element (C_comp, package) and assembly notes."""
        return [*stims[c].assumptions, *built[c].assumptions,
                *(a for e in ends[c].values() for a in e.assembled.assumptions)]

    # FX-I ruling 3: the solve keeps every corner's own notes, each once, labelled with the corner(s) that
    # give it ("min corner: ", "typ, max corners: "); a note every corner gives stays unlabelled.
    at: Dict[str, List[str]] = {}
    for c in corners:
        for a in dict.fromkeys(own_notes(c)):
            at.setdefault(a, []).append(c)
    labelled = [a if len(cs) == len(corners) else f"{', '.join(cs)} corner{'s' if len(cs) > 1 else ''}: {a}"
                for a, cs in at.items()]
    assumptions = list(dict.fromkeys([*common, *th_notes, *labelled]))

    def corner_notes(c: str) -> List[str]:
        """Step E fix M3: the corner's own view: the channel's common notes, then that corner's stimulus,
        element (C_comp, package) and assembly notes, each naming the corner (the export's header)."""
        return list(dict.fromkeys([*common, *th_by.get(c, []), *(f"{c} corner: {a}" for a in own_notes(c))]))
    warnings += [w for f in files.values() for w in f.warnings] + end_warn + ramp_warn
    reach = so.arrival_delays(circuit, built[first].probes[d.pin])
    warnings += [f"probe {pin}: not reached from the driver's pad through the circuit's elements: its "
                 "windows start at the stimulus' edge times" for pin, node in built[first].probes.items()
                 if node not in reach]
    warnings += list(dict.fromkeys(w for c in order for w in list(stims[c].warnings) + list(built[c].warnings)
                                   if w not in replaced))
    warnings += list(inputs.warnings) + loss_warn
    warnings = list(dict.fromkeys(warnings))
    views = {}
    for c in order:
        arrival_reach = so.arrival_delays(built[c].circuit, built[c].probes[d.pin])
        arrival = {pin: arrival_reach.get(node, 0.0) for pin, node in built[c].probes.items()}
        views[c] = PreparedChannel(plan, ch, extraction, built[c], stims[c], t_r_c[c], notes[c], starts[c],
                                   window, allowance, total, corners, thresholds[c], levels[c][0],
                                   levels[c][1], loss, estimate, pct, corner_notes(c), warnings, arrival,
                                   overshoot=overshoot[c],
                                   segmentation_pct_of_swing=_segmentation_pct(settings, inputs),
                                   line_pieces=_line_pieces(settings, inputs, built[c]),
                                   ends_for=ends_for(c), edge=edges[c],
                                   ecl=ends[c][d.pin].driver if ecl else None,
                                   arcs_moved=_arc_builds(inputs, functools.partial(build, c)))
    doc = _ibis_ends_doc(ch, files, ends, corners, stims, t_r_c, notes, levels, thresholds, overshoot)
    return dataclasses.replace(views[first], t_r_s=t_r, t_r_note=t_r_note, views=views, order=order, ibis=doc,
                               extracted=extracted, assumptions=assumptions)     # every corner's: the solve's


def _diff_pin_doc(files: _IbisFiles, assembled) -> Dict[str, Any]:
    """{"diff_pin": ...} of a driver's pad that the file's [Diff Pin] names; {} for any other."""
    comp = next((c for c in files.index.components if c.name == assembled.component), None)
    row = comp.diff_pin(assembled.ibis_pin) if comp is not None and assembled.ibis_pin else None
    if row is None:
        return {}
    first = assembled.ibis_pin == row.pin
    return {"diff_pin": {"pin": assembled.ibis_pin, "other_pin": row.inv_pin if first else row.pin,
                         "non_inverting": first, "tdelay_s": {c: row.tdelay_s(c) for c in IBIS_CORNERS}}}


def _ibis_ends_doc(ch: SiChannel, files, ends, corners, stims, t_r_c, notes, levels, thresholds,
                   overshoot) -> Dict[str, Any]:
    """The ends of an IBIS channel per corner (the model document's driver and receivers)."""
    d = ch.driver

    def per_corner(c: str) -> Dict[str, Any]:
        lo, hi = levels[c]
        out = {"t_r_s": t_r_c[c], "t_r_note": notes[c], "ramp_s": stims[c].ramp_s,
               "edge_10_90_s": stims[c].edge_10_90_s, "v_low_v": lo, "v_high_v": hi, "swing_v": hi - lo}
        if d.model:
            out.update(_ibis_end_doc(ends[c][d.pin]))
        return out
    if d.model:
        ap = ends[corners[0]][d.pin].assembled
        driver = {"pin": d.pin, "kind": "ibis", "model": d.model, "file": files[d.model].file,
                  "component": ap.component, "buffer": ap.model_name, **_diff_pin_doc(files[d.model], ap)}
    else:
        s = d.simple
        driver = {"pin": d.pin, "kind": "simple", "r_out_ohm": s.r_out_ohm, "v_high_v": s.v_high_v,
                  "v_low_v": s.v_low_v, "edge_10_90_s": s.edge_10_90_s, "c_comp_f": s.c_comp_f}
    driver["corners"] = {c: per_corner(c) for c in corners}
    receivers = []
    for x in ch.receivers:
        if x.model:
            ap = ends[corners[0]][x.pin].assembled
            rx = {"pin": x.pin, "kind": "ibis", "model": x.model, "file": files[x.model].file,
                  "component": ap.component, "buffer": ap.model_name}
        else:
            rx = {"pin": x.pin, "kind": "simple", "c_in_f": x.c_in_f}
        rx["corners"] = {c: {**(_ibis_end_doc(ends[c][x.pin]) if x.model else {}),
                             "thresholds": _thresholds_doc(thresholds[c].get(x.pin)),
                             "overshoot": _overshoot_doc(overshoot[c].get(x.pin))} for c in corners}
        receivers.append(rx)
    return {"driver": driver, "receivers": receivers, "corners": list(corners)}


def _ibis_model_doc(r: PreparedChannel) -> Dict[str, Any]:
    """:func:`_model_doc` of an IBIS channel: its ends per corner (``r.ibis``), the receivers' nodes, and
    the circuit of the corner run first (every corner's has the same lines; its ends differ)."""
    from coppernicus.engine.si import solve as so
    b = r.built
    doc = dict(r.ibis)
    doc["receivers"] = [{**x, "node": b.probes.get(x["pin"])} for x in doc["receivers"]]
    doc.update({
        "run_order": list(r.order),
        "probes": dict(b.probes),
        "sections": [_section_doc(s) for s in b.sections],
        "lumped": [{"kind": m.kind, "item": m.item, "path": m.path, "elements": list(m.elements),
                    "nodes": list(m.nodes), "values": dict(m.values)} for m in b.lumped],
        "lines": [{"name": n, "delay_s": t} for n, t in so.line_delays(b.circuit)],
        "line_delay_total_s": r.line_delay_total_s,
        "shortest_line_delay_s": b.shortest_line_delay_s, "limiting_line": b.limiting_line,
        "merge_bound_pct_of_swing": b.merge_bound_pct_of_swing,
        "circuit_elements": len(b.circuit.elements),
        "circuit_element_count": {c: len(v.built.circuit.elements) for c, v in r.views.items()},  # per corner
    })
    return doc


# ------------------------------------------------------------- SPICE export (Task 2.7, spec D13, A7)

#: The file names a netlist may be written to (never a board, a project or anything else).
SPICE_SUFFIXES = (".cir", ".sp", ".spice")   # never .net, KiCad's netlist (Step D review S M7)
#: Non-ASCII signs of the assumptions, spelled in ASCII for the netlist's comments (the exporter
#: writes printable ASCII only and turns anything else into "?").
_ASCII = {"Ω": "ohm", "µ": "u", "μ": "u", "ε": "eps", "δ": "delta", "Δ": "Delta", "≤": "<=", "≥": ">=",
          "±": "+-", "×": "x", "–": "-", "—": "-", "−": "-", "°": "deg", "·": "*", "√": "sqrt", "²": "^2",
          "³": "^3", "⁻": "^-", "¹": "1", "½": "1/2", "¼": "1/4", "ᵀ": "^T", "α": "alpha", "ρ": "rho",
          "τ": "tau", "π": "pi", "σ": "sigma", "λ": "lambda", "η": "eta", "θ": "theta", "ω": "omega",
          "φ": "phi", "Φ": "Phi", "Γ": "Gamma", "Σ": "Sum", "∇": "grad", "→": "->", "≈": "~", "≪": "<<",
          "≫": ">>", "’": "'", "“": '"', "”": '"', "…": "..."}


def _ascii(text: str) -> str:
    return "".join(_ASCII.get(ch, ch) for ch in str(text))


def _check_spice_suffix(path) -> None:
    out = Path(path)
    if out.suffix.lower() not in SPICE_SUFFIXES:
        raise ServiceError(E.INVALID_INPUT, f"{out.name}: a netlist is written only to a file named "
                           f"{', '.join('*' + x for x in SPICE_SUFFIXES)}",
                           f"give a path ending in .cir (or {', '.join(SPICE_SUFFIXES[1:])})")


def _spice_path(path, folder_default: Path, stem: str, base: str, corner: str) -> Path:
    if path is None:
        return out_folder(folder_default) / f"{stem}_{base}_si_{safe_file_name(corner)}.cir"
    out = Path(path)
    _check_spice_suffix(out)
    out_folder(out.parent)
    return out


#: 0.7.0: for the services of several channels
check_spice_suffix, spice_path, ascii_text = _check_spice_suffix, _spice_path, _ascii


def si_export_spice(project, channel: Optional[str] = None, path=None, *, corner: Optional[str] = None,
                    confirm_large: bool = False, out_dir=None, workers: Optional[int] = None,
                    progress: Progress = None, cancelled: Cancel = None,
                    session: Optional[Session] = None, target_pct: Optional[float] = None,
                    group: Optional[str] = None, pair: Optional[str] = None) -> Dict[str, Any]:
    """The ngspice netlist of one SI channel and corner (Task 2.7, spec D13), as ``coppernicus si export
    --spice PATH --json`` prints it: the channel (``channel``; None when the project has one) checked,
    extracted, built and solved as :func:`solve_si` does, then its built circuit written at that
    corner's accepted step h by :func:`coppernicus.engine.si.spice_export.export_spice` (Subcircuits
    flattened; ``.tran h window 0 h``: the maximum internal step is h): only element lines, ``.tran``
    and ``.end`` (A7: never ``.control``, ``shell``, ``.include``), the header carrying Coppernicus's
    version, the channel, the corner and what the solve reports (its assumptions and warnings, each
    once; the per-corner element notes and run warnings of that corner only) in ASCII, never a path. The
    path, the channel and the corner are checked before any work (the library read, the extraction).
    ``corner``: one of the channel's corners; None (the default) is ``typ`` for a channel with an IBIS
    end and ``nominal`` for one of simple ends (Step E fix M2). A model not in the IBIS library is an
    error here (``si_ibis_not_in_library``, exit 2 at the CLI, the hint naming ``coppernicus si ibis
    import``), not a channel left not judged as in :func:`solve_si`: there is no netlist to write
    without it. ``path``: a ``.cir``, ``.sp`` or ``.spice`` file (replaced if it exists; never ``.net``),
    by default ``<project>_<channel>_si_<corner>.cir`` in ``out_dir`` (default: this session's folder).
    Returns {kind, project, channel, corner, netlist_file, size_bytes, step_s, stop_s, probes {pin: the
    netlist's vector, e.g. "v(n3_clk)"}, accuracy (the native run's), assumptions, warnings,
    versions, stats}. The native solve's estimate gates as in :func:`solve_si` (``confirm_large``).
    Coppernicus never runs the netlist (D1). ``target_pct``: the accuracy target (0.6.x Task 3.2,
    :func:`run_target`). ``group`` (0.7.0): a crosstalk group's circuit instead of a channel's
    (``service.si_crosstalk.export_group_spice``); ``pair``: a differential pair's
    (``service.si_pair.export_pair_spice``)."""
    from coppernicus.engine.si.spice_export import SpiceExportError, export_spice
    if sum(x is not None for x in (channel, group, pair)) > 1:
        raise ServiceError(E.INVALID_INPUT, "a netlist is of one channel, one crosstalk group or one pair",
                           "give one of channel, group and pair")
    if pair is not None:
        from coppernicus.service.si_pair import export_pair_spice
        return export_pair_spice(project, pair, path, corner=corner, confirm_large=confirm_large,
                                 out_dir=out_dir, workers=workers, progress=progress, cancelled=cancelled,
                                 session=session, target_pct=target_pct)
    if group is not None:
        from coppernicus.service.si_crosstalk import export_group_spice
        return export_group_spice(project, group, path, corner=corner, confirm_large=confirm_large,
                                  out_dir=out_dir, workers=workers, progress=progress, cancelled=cancelled,
                                  session=session, target_pct=target_pct)
    t0 = time.perf_counter()
    session = session or Session()
    if path is not None:                   # before any work (review S M8)
        _check_spice_suffix(path)
    path_p, proj, board, names, plans, blocked, load_warn = load_channels(
        project, [channel] if channel else None, session, one=True)
    if blocked:
        raise _none_left(path_p, blocked, "solved")
    (plan,) = plans
    ch = proj.si.channel(plan.name)
    corners = _channel_corners(ch)        # Step E fix M2: before the library read and the extraction
    default = corner is None
    if default:
        corner = "typ" if uses_ibis(ch) else NOMINAL
    if corner not in corners:
        said = f"the default corner {corner}" if default else f"no corner {corner!r}"
        raise ServiceError(E.INVALID_INPUT, f"{path_p.name}: channel {plan.name} has {said} (its corners: "
                           f"{', '.join(corners)})", f"give one of {', '.join(corners)} (--corner)")
    stackup = project_stackup(board, proj, path_p.name)
    settings = project_settings(proj, target_pct=target_pct)
    n, _ = resolve_workers(workers)
    stem = safe_file_name(path_p.stem)
    bases, _ = file_bases(stem, [c.name for c in proj.si.channels], {plan.name})
    out = _spice_path(path, Path(out_dir) if out_dir else session.out_dir() / "si", stem, bases[plan.name],
                      corner)
    with session.solving():
        try:
            r = prepare_channel(board, proj, plan, stackup, settings, proj.si.options.window_mm,
                                default_cache(), n, progress, cancelled)
        except ChannelBlocked as b:
            raise _none_left(path_p, [_blocked_of(plan.name, b)], "solved") from None
        except meshing.MesherUnavailable as e:
            raise ServiceError(E.MESHER_UNAVAILABLE, e.message, e.hint) from None
        except (EngineError, ValueError, RuntimeError) as e:
            raise _none_left(path_p, [_failed(plan.name, e)], "solved") from None
        if corner not in r.corners:
            raise ServiceError(E.INVALID_INPUT, f"{plan.name} has no corner {corner!r} (its corners: "
                               f"{', '.join(r.corners)})", f"give one of {', '.join(r.corners)}")
        if too_large(r.estimate) and not confirm_large:
            raise ServiceError(E.SOLVE_TOO_LARGE, f"{path_p.name}: SI solve of {r.estimate['text']}",
                               TOO_LARGE_HINT)
        try:
            docs, _, _ = run_corners(r, confirm_large, progress, cancelled)
        except (EngineError, ValueError, RuntimeError) as e:
            raise _none_left(path_p, [_failed(plan.name, e)], "solved") from None
    acc = docs[corner]["accuracy"]
    step = docs[corner]["step_s"]
    assumptions = [f"channel {plan.name}, corner {corner}, of {path_p.name}: written at the accepted step "
                   f"{step:.6g} s (the native run's timestep error {acc['timestep_err_v']:.3g} V, "
                   f"{acc['timestep_err_pct_of_swing']:.3g} % of the swing) to the window's end "
                   f"{r.window_stop_s:.6g} s"]
    assumptions += list(SOLVE_ASSUMPTIONS) + list(ASSUMPTIONS) + list(stackup.assumptions)   # S M6
    own = r.views.get(corner, r).assumptions       # Step E fix M3: that corner's element notes only
    assumptions = list(dict.fromkeys(_ascii(a) for a in assumptions + own + r.extraction.assumptions))
    stack_warn = [f"stackup: {w}" for w in stackup.warnings] + pi_copper_warning(proj)
    warnings = list(dict.fromkeys(_ascii(w) for w in load_warn + stack_warn + channel_warnings(r, [corner])))
    built = r.views.get(corner, r).built   # Task 3.3: the corner's own circuit
    try:
        net = export_spice(built.circuit, step_s=step, stop_s=r.window_stop_s,
                           title=f"channel {plan.name}, corner {corner} ({path_p.name})",
                           assumptions=assumptions, warnings=warnings)
    except SpiceExportError as e:
        raise ServiceError(E.SOLVE_FAILED, f"{path_p.name}: channel {plan.name} cannot be exported: {e}",
                           HINTS[E.SOLVE_FAILED]) from None
    try:
        out.write_bytes(net.text.encode("ascii"))
    except OSError as e:
        raise write_error(out.parent, e) from None
    doc = {"kind": "si_export", "project": path_p.name, "channel": plan.name, "corner": corner,
           "netlist_file": out.resolve().as_posix(), "size_bytes": len(net.text.encode("ascii")),
           "step_s": net.step_s, "stop_s": net.stop_s,
           "probes": {pin: f"v({net.node_names[node]})" for pin, node in built.probes.items()},
           "accuracy": acc, "assumptions": list(net.assumptions), "warnings": list(net.warnings),
           "versions": {"coppernicus": coppernicus.__version__, "extractor": EXTRACTOR_VERSION},
           "stats": {"total_s": time.perf_counter() - t0}}
    return json.loads(json.dumps(C.jsonable(doc), ensure_ascii=False, allow_nan=False))

