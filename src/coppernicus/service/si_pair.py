"""SI service, differential pairs (0.7.0): :func:`solve_pair`, the ``si_pair`` document of the CLI (``si
pair``), the MCP server and the app, over :mod:`coppernicus.service.si`.

A pair is two channels the user confirmed as P and N (``si: pairs:``). One run, per pair:

1. The checks, before anything is solved: the pair and every part across it confirmed (found on the board
   by ``topology.parts_across``, proposed, never used unconfirmed, never left out silently); the two
   channels' own checks (``si.load_channels``); receivers that can be matched; two drivers with the same
   levels and the same corners.
2. Each line extracted alone, as ``si solve`` does: its sections, vias and pads, its length and delay.
3. The coupled sections (``engine.si.coupled``), their two-conductor matrices and the pair's impedances.
4. Unless ``extract_only``: per corner one circuit of both lines (``engine.si.build_group``), P driven by
   its channel's stimulus and N by its complement (``si.drive_ends``), an accepted transient, and at each
   receiver the difference, the common mode and the skew (``engine.si.measure.measure_pair``).

The verdicts, text and files are :mod:`coppernicus.pair_results`. A blocked pair blocks only itself. Levels:
full, quick and super quick; the accuracy target is refused (:func:`coupled_settings`).

Every call into the coupled engine is one small function of the "engine" part below, so the flow is tested
without it.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import math
import time
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

import numpy as np

import coppernicus
from coppernicus import pair_results as PR
from coppernicus import signal_integrity as SI
from coppernicus.engine import Cancelled, EngineError
from coppernicus.engine.meshing import session as meshing
from coppernicus.engine.si import channel as CH
from coppernicus.engine.si import xsection
from coppernicus.engine.si.extract import EXTRACTOR_VERSION, ExtractorSettings, default_cache
from coppernicus.engine.si.sections import PathCutter
from coppernicus.engine.si.topology import AcrossPart, parts_across
from coppernicus.maps import safe_file_name
from coppernicus.project import Project, ProjectWarning, SiChannel, SiPair, propose_pairs
from coppernicus.results import SiChannelResult, SiCornerWaves, SiRoute
from coppernicus.service import convert as C
from coppernicus.service import errors as E
from coppernicus.service import si as S
from coppernicus.service.errors import ServiceError
from coppernicus.service.session import Session

HINTS = {
    E.SI_NOT_CONFIRMED: ("check it against the schematic, then set confirmed: true in the project file (si: "
                         "pairs: the pair, across_parts: each part between P and N; si: channels: the "
                         "channels' own entries); nothing unconfirmed is used"),
    E.SI_VALUE_CHANGED: ("check the part's value against its Value now on the board, then set from_value to "
                         "that Value, the value to use, and confirmed: true"),
    E.SI_CHANNEL_INVALID: ("fix the pair in the project file: p and n two channels with matching receivers "
                           "and drivers of the same levels and corners, across_parts only 2-pin R, C or L "
                           "between the two lines"),
}
#: A piece of line no longer than this is a rounding (mm).
ROUNDING_MM = 1e-6
#: Two drivers' levels closer than this fraction of the swing are the same (a file's rounding).
LEVEL_TOL = 1e-3
RUN_NOTE = ("The run: the window is the longer of the two channels' own (their stimulus or their settling "
            "allowance); the time step starts at the smaller of a twentieth of the shortest edge and the "
            "shortest line delay and is halved until the voltages change by at most "
            "si.options.waveform_error_pct_of_swing of the swing; later corners reuse it.")


# ---------------------------------------------------------------------- pure pieces

def matched_receivers(p: SiChannel, n: SiChannel) -> List[Tuple[str, str]]:
    """The receiver pins of P and N that belong together, P's first: on the same part, in the order listed
    there; one receiver each needs no part in common. Raises :class:`~coppernicus.service.si.ChannelBlocked`
    when a receiver has no partner."""
    p_pins, n_pins = [r.pin for r in p.receivers], [r.pin for r in n.receivers]
    if len(p_pins) == len(n_pins) == 1:
        return [(p_pins[0], n_pins[0])]
    left = list(n_pins)
    pairs = []
    for pin in p_pins:
        mate = next((x for x in left if x.partition(".")[0] == pin.partition(".")[0]), None)
        if mate is not None:
            left.remove(mate)
            pairs.append((pin, mate))
    if len(pairs) != len(p_pins) or left:
        raise S.ChannelBlocked(E.SI_CHANNEL_INVALID, f"the receivers of {p.name} ({', '.join(p_pins)}) and "
                               f"{n.name} ({', '.join(n_pins)}) cannot be matched: each receiver of P needs "
                               "one of N on the same part")
    return pairs


def route_line(ext: SiChannelResult, route: SiRoute) -> Tuple[float, Optional[float]]:
    """The track length (mm) and the delay (s) of a route: each segment's own delay, and the track over a
    pad, via or branch at its nearest segment's delay per metre; None when a stretch has no known delay."""
    length, delay = 0.0, 0.0
    known = True
    for i in route.legs:
        leg = next(x for x in ext.legs if x.index == i)
        length += leg.track_length_mm
        rated = [s for s in leg.segments if s.delay_s_per_m is not None]
        stretches = [(s.start_mm, s.end_mm, s.delay_s_per_m) for s in leg.segments]
        for r in leg.regions:
            a, b = r["start_mm"], r["end_mm"]
            near = min(rated, key=lambda s: max(s.start_mm - b, a - s.end_mm, 0.0), default=None)
            stretches.append((a, b, None if near is None else near.delay_s_per_m))
        for a, b, d in stretches:
            if b - a <= S.EPS_MM:
                continue
            known = known and d is not None
            delay += 0.0 if d is None else (b - a) * 1e-3 * d
        known = known and (bool(stretches) or leg.track_length_mm <= S.EPS_MM)
    return length, delay if known else None


#: Leg index -> its stretches beside the pair's other line: (start mm, end mm, share); :func:`delay_error_s`.
Spans = Mapping[int, Sequence[Tuple[float, float, float]]]


def delay_error_s(ext: SiChannelResult, route: SiRoute, coupled: Spans) -> Tuple[Optional[float], str]:
    """The extraction's error on the delay of ``route``'s single-line pieces (s): each one's delay times its
    stated error, added. ``coupled``: leg index -> (start mm, end mm, share) of the stretches that run beside
    the pair's other line with the same delay, ``share`` the part of each that does; the rest of it, and all
    that lies outside, counts. The track over a pad, via or branch takes its nearest segment's delay and
    error. (None, why) when a piece that counts has no known delay or no reliable error."""
    total = 0.0
    for i in route.legs:
        leg = next(x for x in ext.legs if x.index == i)
        pieces = [(s.start_mm, s.end_mm, s) for s in leg.segments]
        for r in leg.regions:
            a, b = r["start_mm"], r["end_mm"]
            pieces.append((a, b, min(leg.segments, key=lambda s: max(s.start_mm - b, a - s.end_mm, 0.0),
                                     default=None)))
        if not pieces and leg.track_length_mm > ROUNDING_MM:
            return None, f"{ext.name}: a stretch of track has no extraction"
        for a, b, seg in pieces:
            alone = b - a - sum(share * max(0.0, min(b, hi) - max(a, lo))
                                for lo, hi, share in coupled.get(i, ()))
            if alone <= ROUNDING_MM:
                continue
            if seg is None or seg.delay_s_per_m is None or seg.estimate_pct is None \
                    or not seg.estimate_reliable:
                return None, (f"{ext.name}, {a:.4g} to {b:.4g} mm of leg {i}, alone there: no reliable error "
                              "on its delay")
            total += alone * 1e-3 * seg.delay_s_per_m * abs(seg.estimate_pct) / 100.0
    return total, ""


def _coupled_spans(geometry, plan: S.ChannelPlan, symmetric: Sequence[bool]
                   ) -> Dict[int, List[Tuple[float, float, float]]]:
    """:func:`delay_error_s`'s ``coupled`` for the line of ``plan``: its spans of the symmetric sections (P
    and N have the same delay there); a span longer than the coupled length keeps the rest as a single
    line."""
    legs = _track_legs(plan)
    out: Dict[int, List[Tuple[float, float, float]]] = {}
    for s, equal in zip(geometry.sections, symmetric):
        for x in s.spans:
            if equal and x.member == plan.name and x.end_mm > x.start_mm:
                share = min(1.0, s.length_mm / (x.end_mm - x.start_mm))
                out.setdefault(legs[x.path].index, []).append((x.start_mm, x.end_mm, share))
    return out


def skew_error_s(t_s, v_p_v, v_n_v, edges, error_v: float) -> Optional[float]:
    """What a voltage error of ``error_v`` on each waveform moves the time between their 50 % crossings by, at
    most: the error over each slope at its first 50 % crossing, the two added, the worst edge. None when a
    line has no such crossing in an edge's window, or there is no edge."""
    t = np.asarray(t_s, dtype=float)
    worst = None
    for e in edges:
        inside = (t >= e.t_start_s) & (t <= e.t_end_s)
        total = 0.0
        for wave in (v_p_v, v_n_v):
            x, v = t[inside], np.asarray(wave, dtype=float)[inside]
            if len(x) < 2:
                return None
            above = v >= 0.5 * (v[0] + v[-1])
            at = np.flatnonzero(above[1:] != above[:-1])
            if not len(at):
                return None
            slope = abs(v[at[0] + 1] - v[at[0]]) / (x[at[0] + 1] - x[at[0]])
            total += abs(error_v) / slope
        worst = max(worst or 0.0, total)
    return worst


def coupled_settings(project: Project, quick: bool = False, super_quick: bool = False,
                     target_pct: Optional[float] = None) -> ExtractorSettings:
    """The extractor's settings of a run of coupled lines; the accuracy target, asked for or the project's, is
    refused: it is defined on single lines only."""
    target = S.run_target(project, quick, super_quick, target_pct)
    if target is not None:
        whose = "asked for" if target_pct is not None else "set in si.options.target_pct"
        raise ServiceError(E.INVALID_INPUT, f"the {target:g} % accuracy target ({whose}) is not available "
                           "for coupled lines", "run the quick level (--quick; quick: true in the MCP tool), "
                           "or take si.options.target_pct off the project for the full level")
    return S.project_settings(project, quick, super_quick, target_pct)


# ---------------------------------------------------------------------- the parts across the pair

_VALUES = {CH.RESISTOR: ("resistance_ohm", "R"), CH.CAPACITOR: ("capacitance_f", "C"),
           CH.INDUCTOR: ("inductance_h", "L")}


@dataclass(frozen=True)
class AcrossUse:
    """A confirmed part across the pair: as found on the board, its kind and the value used."""
    part: AcrossPart
    kind: str
    value: float

    def doc(self) -> Dict[str, Any]:
        return {"ref": self.part.ref, "resistance_ohm": None, _VALUES[self.kind][0]: self.value,
                "pins": list(self.part.pins), "from_value": self.part.value}

    def inputs(self):
        """The part for ``build_group``'s ``across_parts``: its pins on P and on N."""
        from coppernicus.engine.si.build import PartInputs
        return PartInputs(self.part.ref, self.kind, "across", _VALUES[self.kind][1], self.value,
                          self.part.pins, self.part.nets)


def propose_across(board, nets_p: Sequence[str], nets_n: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """The ``across_parts`` entries of the R, C and L between the two lines, none confirmed: ``{ref:
    {from_value, confirmed: False, and the value its Value gives, when it can be read}}``."""
    out = {}
    for part in parts_across(board, nets_p, nets_n):
        kind = CH._kind_of(part.ref)
        if kind not in _VALUES:
            continue
        value = CH.parse_value(kind, part.value)
        out[part.ref] = {**({} if value is None else {_VALUES[kind][0]: value}), "from_value": part.value,
                         "confirmed": False}
    return out


def member_nets(board, ch: SiChannel) -> List[str]:
    """The channel's own nets: those it lists, else its driver's net and the nets its ``series_parts`` lead to
    (never through a part across the pair, which the channel's walk would take for a series part)."""
    if ch.nets:
        return list(ch.nets)
    if ch.driver is None:
        return []
    on: Dict[str, Dict[str, str]] = {}                                     # ref -> pin -> net
    for pad in board.snapshot.pads:
        if pad.net and pad.number:
            on.setdefault(pad.footprint, {})[pad.number] = pad.net
    ref, _, pin = ch.driver.pin.partition(".")
    start = on.get(ref, {}).get(pin)
    nets = [] if start is None else [start]
    for net in nets:                                                       # grows as it is walked
        for part in ch.series_parts:
            ends = set(on.get(part, {}).values())
            if net in ends:
                nets += sorted(ends - set(nets))
    return nets


def _across(board, pair: SiPair, p: SiChannel, n: SiChannel, bad, notes: List[str]) -> List[AcrossUse]:
    """The confirmed parts across the pair; ``bad(code, text)`` for each that is found and not entered, not
    confirmed, entered and not there, or without a usable value."""
    nets_p, nets_n = member_nets(board, p), member_nets(board, n)
    shared = sorted(set(nets_p) & set(nets_n))
    if shared:
        bad(E.SI_CHANNEL_INVALID, f"{p.name} and {n.name} share net(s) {', '.join(shared)}: a pair is two "
            "lines with no net in common")
        return []
    ends = {pin.partition(".")[0] for ch in (p, n) if ch.driver is not None
            for pin in (ch.driver.pin, *(r.pin for r in ch.receivers), *ch.observe)}
    proposed = propose_across(board, nets_p, nets_n)
    found, used = {}, []
    for part in parts_across(board, nets_p, nets_n):
        if part.ref in proposed:
            found[part.ref] = part
        elif part.ref not in ends:
            notes.append(f"{part.ref} (Value {part.value or '-'}) joins {part.nets[0]} and {part.nets[1]} "
                            "but is not an R, C or L: it is not modelled")
    for ref, part in found.items():
        entry = pair.across_parts.get(ref)
        what = f"{ref} (Value {part.value or '-'}) between {part.nets[0]} and {part.nets[1]}"
        kind = CH._kind_of(ref)
        key = _VALUES[kind][0]
        if entry is None:
            value = proposed[ref].get(key)
            bad(E.SI_NOT_CONFIRMED, f"{what} has no entry in across_parts; proposed: {ref}: {{{key}: "
                f"{'<value>' if value is None else f'{value:g}'}, from_value: \"{part.value}\", confirmed: "
                "true}, once you have checked it")
            continue
        if not entry.confirmed:
            bad(E.SI_NOT_CONFIRMED, f"{what} is not confirmed")
            continue
        if S._value_changed(entry.from_value, part.value):
            bad(E.SI_VALUE_CHANGED, f"{ref}'s Value on the board is now {part.value.strip() or '(empty)'}; "
                f"it was confirmed from {entry.from_value.strip()}")
            continue
        value = getattr(entry, key)
        if value is None or not math.isfinite(value) or value < 0.0 or value == 0.0:
            why = "0 shorts the pair or is no part" if value == 0.0 else f"give {key}"
            bad(E.SI_CHANNEL_INVALID, f"{what} has no usable value in across_parts: {why}")
            continue
        if part.value.strip() and not (entry.from_value or "").strip():
            notes.append(f"{ref} was confirmed with no from_value: its Value on the board, "
                            f"{part.value.strip()}, is not recorded as confirmed")
        used.append(AcrossUse(part, kind, float(value)))
    for ref in pair.across_parts:
        if ref not in found:
            bad(E.SI_CHANNEL_INVALID, f"{ref} of across_parts is not a 2-pin R, C or L between the nets of "
                f"{p.name} ({', '.join(nets_p)}) and {n.name} ({', '.join(nets_n)})")
    return used


# ---------------------------------------------------------------------- the checks

def _drive_problem(p: SiChannel, n: SiChannel) -> str:
    """Why the two drivers cannot drive one pair, from the project alone ("" when nothing is seen yet)."""
    c_p, c_n = S._channel_corners(p), S._channel_corners(n)
    if c_p != c_n:
        return (f"{p.name} runs at the corners {', '.join(c_p)} and {n.name} at {', '.join(c_n)}: a pair "
                "needs the same corners on both")
    a, b = p.driver, n.driver
    if a.simple is not None and b.simple is not None and not a.model and not b.model:
        return _level_problem(p.name, n.name, (a.simple.v_low_v, a.simple.v_high_v),
                              (b.simple.v_low_v, b.simple.v_high_v), "")
    return ""


def _level_problem(p: str, n: str, a: Tuple[float, float], b: Tuple[float, float], corner: str) -> str:
    swing = max(abs(a[1] - a[0]), abs(b[1] - b[0]))
    if max(abs(a[0] - b[0]), abs(a[1] - b[1])) <= LEVEL_TOL * swing:
        return ""
    return (f"the drivers have different levels{f' at the {corner} corner' if corner else ''}: {p} "
            f"{a[0]:g} to {a[1]:g} V, {n} {b[0]:g} to {b[1]:g} V")


@dataclass
class _Member:
    """P or N as the run goes: its plan, then its extraction (and, for a solve, its prepared channel)."""
    channel: SiChannel
    plan: S.ChannelPlan
    extraction: Optional[SiChannelResult] = None
    prepared: Optional[S.PreparedChannel] = None
    estimate: Dict[str, Any] = field(default_factory=dict)


@dataclass
class _Work:
    """One pair as the run goes."""
    pair: SiPair
    p: _Member
    n: _Member
    receivers: List[Tuple[str, str]]
    across: List[AcrossUse]
    geometry: Any = None
    matrices: List[Any] = field(default_factory=list)
    sections: List[PR.PairSection] = field(default_factory=list)
    built: Dict[str, Any] = field(default_factory=dict)                    # corner -> BuiltGroup
    window_stop_s: float = 0.0
    estimate: Dict[str, Any] = field(default_factory=dict)
    corners: List[PR.PairCorner] = field(default_factory=list)
    waves: List[SiCornerWaves] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def members(self) -> Tuple[_Member, _Member]:
        return self.p, self.n

    @property
    def probes(self) -> List[Tuple[str, str]]:
        """The pins drawn and written, P's first: the two drivers' pads, then each receiver."""
        return [(self.p.plan.driver, self.n.plan.driver), *self.receivers]


def _plan_pair(board, project: Project, pair: SiPair, extract_only: bool) -> _Work:
    """Every check of one pair before anything is solved; raises PairBlocked with all its problems."""
    p, n = project.si.channel(pair.p), project.si.channel(pair.n)
    problems: List[Tuple[str, str]] = []
    notes: List[str] = []

    def bad(code: str, text: str) -> None:
        problems.append((code, text))
    if not pair.confirmed:
        bad(E.SI_NOT_CONFIRMED, f"{pair.p} and {pair.n} are not confirmed as a pair")
    across = _across(board, pair, p, n, bad, notes)
    receivers: List[Tuple[str, str]] = []
    if p.receivers and n.receivers:
        try:
            receivers = matched_receivers(p, n)
        except S.ChannelBlocked as b:
            bad(b.code, b.text)
    if not extract_only:                   # what the build would refuse only after the extractions
        for ch in (p, dataclasses.replace(n, stimulus=p.stimulus)):
            for end in ([] if ch.driver is None else [ch.driver]) + list(ch.receivers):
                if not end.confirmed:
                    bad(E.SI_NOT_CONFIRMED, f"channel {ch.name}: its end {end.pin} is not confirmed")
            why = S._cannot_simulate(ch, project)
            if why:
                bad(E.SI_CHANNEL_INVALID, f"channel {ch.name}: cannot be simulated: {'; '.join(why)}")
        differs = _drive_problem(p, n) if p.driver is not None and n.driver is not None else ""
        if differs:
            bad(E.SI_CHANNEL_INVALID, differs)
    plans: Dict[str, S.ChannelPlan] = {}
    for ch in (p, n):
        try:
            plans[ch.name], found = _plan_member(board, project, ch, across)
        except EngineError as e:
            found = [(E.SI_CHANNEL_BLOCKED, str(e))]
        problems += [(code, f"channel {ch.name}: {text}") for code, text in found]
    if problems:
        raise PairBlocked(problems)
    if not extract_only and p.stimulus is not None and n.stimulus not in (None, p.stimulus):
        notes.append(f"{n.name}'s own stimulus is not used: N gets the complement of {p.name}'s")
    return _Work(pair, _Member(p, plans[p.name]), _Member(n, plans[n.name]), receivers, across,
                 warnings=notes)


class PairBlocked(Exception):
    """Every problem ``(code, text)`` that stops a pair before it is solved."""

    def __init__(self, problems: Sequence[Tuple[str, str]]):
        super().__init__("; ".join(t for _, t in problems))
        self.problems = list(problems)


def _blocked(name: str, problems: Sequence[Tuple[str, str]]) -> Dict[str, Any]:
    codes = [c for c in S.PRIORITY if c in {c for c, _ in problems}]
    return {"name": name, "code": codes[0], "message": f"not solved: {'; '.join(t for _, t in problems)}",
            "hint": " Also: ".join(HINTS.get(c, S.HINTS[c]) for c in codes)}


def _none_left(name: str, blocked: Sequence[Dict[str, Any]]) -> ServiceError:
    """The one error when no pair asked for is left."""
    first = min(blocked, key=lambda b: S.PRIORITY.index(b["code"]))
    text = " ".join(f"{b['message'] if b['code'] in S.OWN_TEXT else b['name'] + ': ' + b['message']}."
                    for b in blocked)
    return ServiceError(first["code"], f"{name}: SI pair(s) not solved. {text}",
                        " Also: ".join(dict.fromkeys(b["hint"] for b in blocked)))


def _chosen(name: str, board, project: Project, asked: Union[str, Sequence[str], None]) -> List[SiPair]:
    """The pairs asked for (None: every one), in order."""
    pairs = project.si.pairs
    if not pairs:
        likely = ", ".join(f"{p} / {n}" for p, n in propose_pairs(board.nets())[:5])
        raise ServiceError(E.INVALID_INPUT, f"{name}: no differential pair in the project (si: pairs:)",
                           "add {name, p, n, confirmed: true} under si: pairs:, p and n two channels of si: "
                           "channels:" + (f"; nets that look like pairs by their names: {likely}" if likely
                                          else ""))
    names = [asked] if isinstance(asked, str) else list(dict.fromkeys(asked)) if asked else None
    if names is None:
        return list(pairs)
    unknown = [x for x in names if project.si.pair(x) is None]
    if unknown:
        raise ServiceError(E.INVALID_INPUT, f"{name}: no SI pair named {', '.join(unknown)}",
                           f"the project's pairs: {', '.join(p.name for p in pairs)}")
    return [project.si.pair(x) for x in names]                             # type: ignore[misc]


# ---------------------------------------------------------------------- the engine, one call each

def _plan_member(board, project: Project, ch: SiChannel, across: Sequence[AcrossUse]
                 ) -> Tuple[S.ChannelPlan, List[Tuple[str, str]]]:
    """P's or N's plan and what blocks it; the confirmed parts ``across`` are not walked through."""
    return S._plan(board, ch, project.si.options.window_mm, [a.part.ref for a in across])


def _extract_member(board, project: Project, m: _Member, stackup, settings, cache, workers, progress,
                    cancelled, said, held) -> None:
    """P or N alone, extracted with no edge time (an extract-only run)."""
    window, plan = project.si.options.window_mm, m.plan
    m.estimate = S.extraction_estimate(board, plan, stackup, settings, window, cache, workers,
                                       cancelled=cancelled)
    if said is not None:
        said(plan.name, {"channel": plan.name, "stage": "extraction", "extraction": dict(m.estimate),
                         "text": f"{plan.name}: extraction {m.estimate['text']}"})
    m.extraction = S._extract(board, plan, stackup, settings, window, cache, m.estimate["workers"],
                              m.estimate, progress, cancelled, held=held)


def _prepare_member(board, project: Project, m: _Member, stackup, settings, cache, workers, progress,
                    cancelled, said, held) -> None:
    """P or N alone, extracted with its driver's edge, its ends assembled at every corner."""
    m.prepared = S.prepare_channel(board, project, m.plan, stackup, settings, project.si.options.window_mm,
                                   cache, workers, progress, cancelled, said, hooks=S.RunHooks(held=held))
    m.extraction, m.estimate = m.prepared.extraction, m.prepared.estimate


def _geometry(board, project: Project, w: _Work, stackup, cancelled):
    from coppernicus.engine.si.coupled import coupled_geometry
    cutters = {m.plan.name: [PathCutter(board, leg.graph, leg.path, m.plan.references, stackup, cancelled)
                             for leg in _track_legs(m.plan)] for m in w.members}
    return coupled_geometry(cutters, window_mm=project.si.options.window_mm, cancelled=cancelled)


def _matrices(sections, settings, cache, workers, progress, cancelled) -> List[Any]:
    from coppernicus.engine.si.coupled import section_matrices
    return section_matrices(sections, settings, cache=cache, workers=workers, progress=progress,
                            cancelled=cancelled)


def _impedances(matrices):
    from coppernicus.engine.si.coupled import pair_impedances
    return pair_impedances(matrices)


def _build(project: Project, w: _Work, corner: str):
    """The circuit of both lines at ``corner``, P's stimulus on P and its complement on N."""
    from coppernicus.engine.si.build_group import GroupMember, build_group
    p, n = w.p.prepared, w.n.prepared          # N was prepared with P's stimulus and its own edge
    members = [GroupMember(w.p.plan.name, p.extracted[2], S.drive_ends(p, corner, "own")[0]),
               GroupMember(w.n.plan.name, n.extracted[2], S.drive_ends(n, corner, "inverted")[0])]
    return build_group(members, w.geometry, w.matrices, across_parts=[a.inputs() for a in w.across],
                       copper_temp_c=project.si_copper_temp_c()[0], eps=p.waveform_error_pct_of_swing / 100.0)


def _measure(t_s, v_p_v, v_n_v, edges):
    from coppernicus.engine.si.measure import measure_pair
    return measure_pair(t_s, v_p_v, v_n_v, edges)


# ---------------------------------------------------------------------- the sections

def _track_legs(plan: S.ChannelPlan) -> List[Any]:
    """The legs with a track, in order: what a member's ``path`` numbers count."""
    return [leg for leg in plan.legs if leg.path.track_length_mm > S.EPS_MM]


def _path_offsets(plan: S.ChannelPlan) -> List[float]:
    """Per path (:func:`_track_legs`), the track from the channel's driver to its start (mm)."""
    offset: Dict[int, float] = {}
    for route in plan.routes:
        for i, at in zip(route.legs, route.offsets_mm):
            offset.setdefault(i, float(at))
    return [offset.get(leg.index, 0.0) for leg in _track_legs(plan)]


def _walks(plan: S.ChannelPlan) -> Dict[int, List[Dict[str, Any]]]:
    """A member's copper on the board by path (the ``path`` of the document's ``profile``), as
    ``si.walk_doc`` gives it but with ``from_mm`` / ``to_mm`` counted from the channel's driver, as the
    profile's ``start_mm`` / ``end_mm``."""
    out = {}
    for k, (leg, at) in enumerate(zip(_track_legs(plan), _path_offsets(plan))):
        out[k] = [dict(step, from_mm=step["from_mm"] + at, to_mm=step["to_mm"] + at)
                  for step in S.walk_doc(leg.graph, leg.path)]
    return out


def _pair_sections(geometry, impedances: Sequence[Any], p: S.ChannelPlan, n: S.ChannelPlan
                   ) -> List[PR.PairSection]:
    """Each coupled section for the document: its place along P from the driver, its copper (the middle
    cut's), its impedances."""
    offsets = _path_offsets(p)
    out = []
    for s, z in zip(geometry.sections, impedances):
        span = next(x for x in s.spans if x.member == p.name)
        at = offsets[span.path]
        copper = {x.net: x for x in s.cut.all_copper()}                # a member's line is one piece there
        a, b = copper[s.net_of[p.name]], copper[s.net_of[n.name]]
        out.append(PR.PairSection(
            index=s.index, start_mm=at + span.start_mm, end_mm=at + span.end_mm, length_mm=float(s.length_mm),
            layer=" / ".join(dict.fromkeys((a.layer, b.layer))), width_p_mm=a.u1_mm - a.u0_mm,
            width_n_mm=b.u1_mm - b.u0_mm,
            gap_mm=s.gap_mm(p.name, n.name) if a.layer == b.layer else None,
            zodd_ohm=z.zodd, zeven_ohm=z.zeven, zdiff_ohm=z.zdiff, zcm_ohm=z.zcm,
            zdiff_error_ohm=z.zdiff_error, zcm_error_ohm=z.zcm_error,
            error_reliable=bool(z.error_reliable), symmetric=bool(z.symmetric),
            blocking=["no copper of a confirmed reference net under the pair"] if s.no_reference else [],
            path=span.path))
    return out


@dataclass(frozen=True)
class _Z:
    """A section's impedances with its matrices' word on their errors."""
    zodd: float
    zeven: float
    zdiff: float
    zcm: float
    zdiff_error: float
    zcm_error: float
    symmetric: bool
    error_reliable: bool


def _couple(board, project: Project, w: _Work, stackup, settings, cache, workers, progress, cancelled, said
            ) -> None:
    """The pair's coupled sections, their matrices and impedances, into ``w``."""
    name = w.pair.name
    if progress is not None:
        progress(f"{name}: where the two lines run side by side")
    w.geometry = _geometry(board, project, w, stackup, cancelled)
    sections = w.geometry.sections
    cuts = len({c.key for s in sections for c in (s.cut_start, s.cut, s.cut_end) if c is not None})
    seconds = cuts * S.SECONDS_PER_CUT
    text = (f"{len(sections)} coupled section(s), at most {cuts} two-conductor cut(s) to solve, about "
            f"{seconds:.0f} s in one process")
    w.estimate = {"pair": name, "channels": [dict(m.estimate) for m in w.members],
                  "coupled": {"sections": len(sections), "cuts": cuts, "time_s": seconds, "text": text},
                  "text": f"{name}: {text}"}
    if said is not None:
        said(name, {**w.estimate, "stage": "coupled"})
    if sections:
        w.matrices = _matrices(sections, settings, cache, workers, S._batch_lines(progress, name), cancelled)
    w.sections = _pair_sections(
        w.geometry, [_Z(*_impedances(m), error_reliable=bool(m.error_reliable)) for m in w.matrices],
        w.p.plan, w.n.plan)
    w.warnings += [*w.geometry.issues, *w.geometry.warnings]
    if not sections:
        w.warnings.append("P and N run side by side nowhere: they are simulated as two single lines")


# ---------------------------------------------------------------------- the transient

def _view(r: S.PreparedChannel, corner: str) -> S.PreparedChannel:
    return r.views.get(corner, r)


def _swing(w: _Work, corner: str) -> float:
    v = _view(w.p.prepared, corner)
    return v.v_high_v - v.v_low_v


def _check_drives(w: _Work) -> None:
    """The two assembled drivers' levels at every corner (an IBIS driver's are known only now)."""
    p, n = w.p.prepared, w.n.prepared
    for c in p.corners:
        a, b = _view(p, c), _view(n, c)
        why = _level_problem(w.p.plan.name, w.n.plan.name, (a.v_low_v, a.v_high_v),
                             (b.v_low_v, b.v_high_v), c)
        if why:
            raise S.ChannelBlocked(E.SI_CHANNEL_INVALID, why)


def _start_step_s(project: Project, w: _Work, corner: str) -> float:
    from coppernicus.engine.si import solve as so
    t_r = min(_view(m.prepared, corner).t_r_s for m in w.members)
    return so.start_step(w.built[corner].circuit, t_r, project.si.options.timestep_factor).h0_s


def _transient_estimate(circuit, h0_s: float, stop_s: float, corner_count: int) -> Dict[str, Any]:
    """The first pair's steps, memory and time and the later corners' steps, as ``si solve`` counts them."""
    from coppernicus.engine.si import solve as so
    per_step = S.SECONDS_PER_STEP + S.SECONDS_PER_STEP_PER_ELEMENT * len(circuit.elements)
    run = so.first_pair_estimate(circuit, h0_s, stop_s)
    later = (corner_count - 1) * int(math.ceil(stop_s / h0_s - 1e-9))
    machine = S.machine_memory_bytes()
    return {"start_step_s": h0_s, "stop_s": stop_s, "steps": run.steps, "max_steps": so.DEFAULT_MAX_STEPS,
            "exceeds_steps": run.steps > so.DEFAULT_MAX_STEPS, "steps_later_corners": later,
            "memory_bytes": run.memory_bytes, "machine_memory_bytes": machine,
            "exceeds_memory": machine is not None and run.memory_bytes > machine,
            "time_s": (run.steps + later) * per_step, "time_per_step_s": per_step,
            "corner_count": corner_count}


def _build_corners(project: Project, w: _Work, said) -> None:
    """Every corner's circuit, the window and the transient's estimate, into ``w``."""
    p, n = w.p.prepared, w.n.prepared
    for c in p.order or p.corners:
        built = _build(project, w, c)
        if built.circuit is None:
            raise S.ChannelBlocked(E.SI_CHANNEL_BLOCKED,
                                   "cannot be built: " + "; ".join(i.message for i in built.issues))
        w.built[c] = built
        w.warnings += built.warnings
    w.warnings = list(dict.fromkeys(w.warnings))
    first = next(iter(w.built))
    w.window_stop_s = max(p.window_stop_s, n.window_stop_s)
    t = _transient_estimate(w.built[first].circuit, _start_step_s(project, w, first), w.window_stop_s,
                            len(w.built))
    text = (f"transient: {t['steps']} grid steps for the first pair of runs and {t['steps_later_corners']} "
            f"for later corners, against a run budget of {t['max_steps']}"
            + (": over it" if t["exceeds_steps"] else "") + f", about {t['memory_bytes'] / 2 ** 20:.3g} MB"
            + (": it could exceed this machine's memory" if t["exceeds_memory"] else "")
            + f"; about {t['time_s']:.3g} s (halvings add more)")
    w.estimate = {**w.estimate, "transient": t, "text": f"{w.estimate['text']}; {text}"}
    if said is not None:
        said(w.pair.name, {**w.estimate, "stage": "transient", "text": f"{w.pair.name}: {text}"})


def _receivers_at(w: _Work, corner: str, times, volts: Mapping[str, Any], error_v: float
                  ) -> List[PR.PairReceiver]:
    """The pair measured at each receiver. The windows start at the earlier of the two lines' arrivals."""
    from coppernicus.engine.si.measure import edge_windows
    p, n = w.p.prepared, w.n.prepared
    edges = _view(p, corner).stimulus.edges                                # prepare_channel wants some
    symmetric = [s.symmetric for s in w.sections]
    spans = [_coupled_spans(w.geometry, m.plan, symmetric) for m in w.members]
    out = []
    for a, b in w.receivers:
        arrival = min(p.arrival_s.get(a, 0.0), n.arrival_s.get(b, 0.0))
        windows = edge_windows([t for t, _ in edges], [d for _, d in edges], float(times[-1]),
                               delay_s=arrival)
        step_s = skew_error_s(times, volts[a], volts[b], windows, error_v)
        lines = [delay_error_s(m.extraction, next(r for r in m.extraction.routes if r.receiver == pin), at)
                 for m, pin, at in zip(w.members, (a, b), spans)]
        why = "; ".join(text for _, text in lines if text)
        lines_s = None if why else lines[0][0] + lines[1][0]
        error_s = None if step_s is None or lines_s is None else step_s + lines_s
        m = _measure(times, volts[a], volts[b], windows)
        out.append(PR.PairReceiver(a, b, m.v_diff_high_v, m.v_diff_low_v, m.cm_peak_to_peak_v, m.skew_s,
                                   m.skew_n_minus_p_s, error_s, bool(m.skew_reliable), m.skew_reason,
                                   step_s, lines_s, why))
    return out


def _run_corners(project: Project, w: _Work, confirm_large: bool, progress, cancelled) -> None:
    """The accepted transient of every corner (later ones reuse the first's step), measured, into ``w``."""
    from coppernicus.engine.si import solve as so
    name, order = w.pair.name, list(w.built)
    steps = int(w.estimate["transient"]["steps"])
    budget = (so.RunBudget(max_steps=max(so.DEFAULT_MAX_STEPS, steps), max_memory_bytes=2 ** 62)
              if confirm_large else so.RunBudget(max_steps=so.DEFAULT_MAX_STEPS, max_memory_bytes=None))
    first = None
    done: Dict[str, Tuple[PR.PairCorner, SiCornerWaves]] = {}
    for corner in order:
        what = f"{name}: transient, corner {corner}"
        if progress is not None:
            progress(what)
        built, h0 = w.built[corner], _start_step_s(project, w, corner)
        kw = dict(swing_v=_swing(w, corner),
                  waveform_error_pct_of_swing=w.p.prepared.waveform_error_pct_of_swing,
                  budget=budget, cancel=cancelled, progress=S._percent(progress, what))
        try:
            if first is None:
                acc = first = so.accept_transient(built.circuit, h0, w.window_stop_s, **kw)
            else:
                acc = so.reuse_transient(built.circuit, first, h0, w.window_stop_s, **kw)
        except so.BudgetExceeded as e:
            raise ServiceError(E.SOLVE_TOO_LARGE, f"{name}, corner {corner}: {e}",
                               S.TOO_LARGE_CONFIRMED_HINT if confirm_large else S.TOO_LARGE_HINT) from None
        times, nodes = acc.result.times_s, acc.result.node_voltages_v
        volts = {pin: nodes[built.probes[m.plan.name][pin]]
                 for pins in w.probes for m, pin in zip(w.members, pins)}
        done[corner] = (
            PR.PairCorner(corner, acc.step_s, acc.error_v,
                          _receivers_at(w, corner, times, volts, acc.error_v),
                          bool(acc.within_target), list(acc.warnings) + list(acc.result.warnings)),
            SiCornerWaves(corner, acc.step_s, times, volts))
    declared = [c for c in w.p.prepared.corners if c in done]
    w.corners, w.waves = [done[c][0] for c in declared], [done[c][1] for c in declared]


# ---------------------------------------------------------------------- the run

def _with_ps_stimulus(project: Project, pair: SiPair) -> Project:
    """The project with N's stimulus replaced by P's, for preparing N alone (its window, its edges' times);
    the pair's circuit then drives N with the complement."""
    p = project.si.channel(pair.p)
    channels = [dataclasses.replace(c, stimulus=p.stimulus) if c.name == pair.n else c
                for c in project.si.channels]
    out = copy.copy(project)
    out.si = dataclasses.replace(project.si, channels=channels)
    return out


def _result(w: _Work, project: Project, super_quick: bool) -> PR.PairResult:
    """The pair for the document: lengths and delays along the route to the first receiver."""
    members = []
    for m in w.members:
        route = m.extraction.routes[0]
        length, delay = route_line(m.extraction, route)
        members.append(PR.PairMember(m.plan.name, list(m.plan.nets), m.plan.driver, list(m.plan.receivers),
                                     length, delay))
    own = [f"{m.plan.name}: {x}" for m in w.members
           for x in (S.channel_warnings(m.prepared) if m.prepared is not None else m.extraction.warnings)]
    notes = list(w.geometry.assumptions) + [a for b in w.built.values() for a in b.assumptions]
    return PR.PairResult(w.pair.name, members[0], members[1], w.sections, dataclasses.asdict(w.pair.limits),
                         [a.doc() for a in w.across], w.corners, super_quick, notes, w.warnings + own,
                         open_points=[*w.geometry.issues, *w.geometry.warnings])


def solve_pair(project, pair: Union[str, Sequence[str], None] = None, *, extract_only: bool = False,
               confirm_large: bool = False, quick: bool = False, super_quick: bool = False,
               workers: Optional[int] = None, progress: S.Progress = None, cancelled: S.Cancel = None,
               out_dir=None, said: S.Said = None, session: Optional[Session] = None,
               held: Optional[S.SiHeld] = None, target_pct: Optional[float] = None) -> Dict[str, Any]:
    """The project's differential pairs (``pair``: a name, several, or None for every one), as ``coppernicus
    si pair --json`` prints it (module docstring; the shape: ``pair_results.pair_summary``). ``extract_only``:
    the impedances, lengths and delays, no transient. Written into ``out_dir`` (default: this session's
    folder): ``<project>_si_pair.json`` and per pair ``<project>_<pair>_si_pair_zdiff.png`` and, solved,
    ``..._waves.csv`` and ``..._waves.png``. The other options are ``si.solve_si``'s; an accuracy target is
    refused (:func:`coupled_settings`). ``held`` receives P's and N's extractions and copper paths
    (:func:`_walks`) by channel name and the pair's waves by its own."""
    t0 = time.perf_counter()
    session = session or Session()
    with warnings.catch_warnings():        # the loader's go into the document
        warnings.simplefilter("ignore", ProjectWarning)
        path, proj, _, entry = session._open_project(project)
    path = path if path is not None else entry.path
    board = entry.board
    settings = coupled_settings(proj, quick, super_quick, target_pct)
    pairs = _chosen(path.name, board, proj, pair)
    stackup = S.project_stackup(board, proj, path.name)
    n_workers, _ = S.resolve_workers(workers)
    cache = default_cache()
    blocked: List[Dict[str, Any]] = []
    ready: List[_Work] = []

    def guarded(pr: SiPair, run) -> bool:
        """``run()``; False when the pair is blocked or fails (listed), the others go on."""
        try:
            run()
            return True
        except PairBlocked as b:
            blocked.append(_blocked(pr.name, b.problems))
        except S._IbisProblem as b:                                        # its own hint, maybe not judged
            blocked.append(S._blocked_of(pr.name, b))
        except S.ChannelBlocked as b:
            blocked.append(_blocked(pr.name, [(b.code, b.text)]))
        except meshing.MesherUnavailable as e:
            raise ServiceError(E.MESHER_UNAVAILABLE, e.message, e.hint) from None
        except Cancelled:
            raise ServiceError(E.CANCELLED, f"SI pair {pr.name} cancelled") from None
        except ServiceError as e:
            if e.code != E.SOLVE_TOO_LARGE:
                raise
            blocked.append({"name": pr.name, "code": e.code, "message": e.message, "hint": e.hint})
        except (EngineError, ValueError, RuntimeError) as e:
            blocked.append(S._failed(pr.name, e))
        return False

    def prepare(pr: SiPair) -> None:
        w = _plan_pair(board, proj, pr, extract_only)
        member_project = proj if extract_only else _with_ps_stimulus(proj, pr)
        for m in w.members:
            S.check_cancel(cancelled, f"SI pair {pr.name}")
            step = _extract_member if extract_only else _prepare_member
            try:
                step(board, member_project, m, stackup, settings, cache, n_workers, progress, cancelled, said,
                     held)
            except S.ChannelBlocked as b:
                b.text = f"channel {m.plan.name}: {b.text}"
                raise
        if not extract_only:
            _check_drives(w)
        _couple(board, proj, w, stackup, settings, cache, n_workers, progress, cancelled, said)
        if not extract_only:
            _build_corners(proj, w, said)
        ready.append(w)

    folder: Optional[Path] = None
    with session.solving():
        for pr in pairs:
            S.check_cancel(cancelled, f"SI pair {pr.name}")
            guarded(pr, lambda pr=pr: prepare(pr))
        if not ready and not S._all_held(blocked):
            raise _none_left(path.name, blocked)
        big = [w for w in ready if "transient" in w.estimate and S.too_large(w.estimate)]
        if big and not confirm_large:
            raise ServiceError(E.SOLVE_TOO_LARGE, f"{path.name}: SI pair {big[0].estimate['text']}",
                               S.TOO_LARGE_HINT)
        folder = S.out_folder(Path(out_dir) if out_dir else session.out_dir() / "si")
        solved = ready if extract_only else [
            w for w in ready
            if guarded(w.pair, lambda w=w: _run_corners(proj, w, confirm_large, progress, cancelled))]
    if not solved and not S._all_held(blocked):
        raise _none_left(path.name, blocked)
    if held is not None:
        _hold(held, solved, folder)
    doc = _document(path, proj, solved, blocked, [p.name for p in pairs], folder, stackup, super_quick)
    doc["estimate"] = {"pairs": [w.estimate for w in ready]}
    doc["stats"] = {"total_s": time.perf_counter() - t0, "pairs": len(solved)}
    S.stamp_level(doc, proj, quick, super_quick, sections=doc["pairs"],
                  target_pct=target_pct if target_pct == S.FULL_LEVEL_PCT else None)
    doc = meshing.stamp(doc, xsection.MESHER)
    summary = folder / f"{safe_file_name(path.stem)}_si_pair.json"
    doc["summary_file"] = summary.resolve().as_posix()
    text = json.dumps(C.jsonable(doc), indent=1, ensure_ascii=False, allow_nan=False)
    try:
        summary.write_text(text, encoding="utf-8")
    except OSError as e:
        raise S.write_error(folder, e) from None
    return json.loads(text)


def _hold(held: S.SiHeld, solved: Sequence[_Work], folder: Path) -> None:
    for w in solved:
        for m in w.members:
            held.extractions[m.plan.name] = m.extraction
            held.walks[m.plan.name] = _walks(m.plan)
        if w.waves:
            held.waves[w.pair.name] = list(w.waves)
    held.keep_only([x for w in solved for x in (w.pair.name, w.p.plan.name, w.n.plan.name)])
    held.out_dir = folder


def _document(path: Path, project: Project, solved: Sequence[_Work], blocked: Sequence[Dict[str, Any]],
              names: Sequence[str], folder: Path, stackup, super_quick: bool) -> Dict[str, Any]:
    """The solved pairs' files, and the document of them and the blocked ones."""
    stem = safe_file_name(path.stem)
    bases, _ = S.file_bases(stem, [p.name for p in project.si.pairs], set())
    docs = []
    try:
        for w in solved:
            base = folder / f"{stem}_{bases[w.pair.name]}_si_pair"
            files = {}
            if w.waves:
                files["waveform_csv"] = PR.write_pair_wave_csv(
                    w.waves, w.probes, base.with_name(base.name + "_waves.csv"),
                    disclaimer=SI.SUPER_QUICK_DISCLAIMER if super_quick else None)
                files["waveform_png"] = PR.write_pair_wave_png(
                    w.waves, w.probes, base.with_name(base.name + "_waves.png"),
                    title=f"{w.pair.name}: waveforms")
            result = _result(w, project, super_quick)
            files["zdiff_png"] = PR.write_zdiff_png(PR.pair_doc(result),
                                                    base.with_name(base.name + "_zdiff.png"))
            docs.append(PR.pair_doc(result, {k: Path(v).resolve().as_posix() for k, v in files.items()}))
    except OSError as e:
        raise S.write_error(folder, e) from None
    return PR.pair_summary(
        docs, blocked, names, project=path.name if project.path is not None else "",
        board=project.board_path().name,
        assumptions=[*PR.ASSUMPTIONS, *([RUN_NOTE] if any(w.corners for w in solved) else []),
                     *stackup.assumptions,
                     *(a for w in solved for m in w.members for a in m.extraction.assumptions)],
        warnings=[f"{path.name}: {x}" for x in project.load_warnings]
        + [f"stackup: {x}" for x in stackup.warnings] + S.pi_copper_warning(project),
        versions={"coppernicus": coppernicus.__version__, "extractor": EXTRACTOR_VERSION})
