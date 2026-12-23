"""Crosstalk (0.7.0): the noise the neighbours of a held line put on it, over :mod:`coppernicus.service.si`.

A group of the project (``si: crosstalk:``) names a victim, a channel or a differential pair, and its
aggressors, a list or ``auto``.
Per group:

1. The members. The victim, and a listed aggressor, must be confirmed (driver, receivers, parts, reference
   nets), have models and be such that a circuit can be built: otherwise the group is blocked before
   anything is solved, naming all that is missing (:func:`_checked`). With ``auto`` a channel
   that is not confirmed is never simulated: its nets are ranked as nets without a channel, with the reason.
2. The ranking of every neighbour (:mod:`coppernicus.engine.si.crosstalk`). ``find_only`` stops here.
   A line between the victim and an aggressor joins the circuit too (:func:`_add_between`), at most
   :data:`MAX_MEMBERS` lines in all; an aggressor still behind a line that is not in it counts with its whole
   estimate as an error.
   A net that several channels hold counts with the strongest of them and cannot pass, unless the list names
   one (:func:`_one_per_net`).
3. The runs (:func:`run_list`): every IBIS corner the members have in common (none: refused; one that a member
   lacks: no pass), the same one for all members, x the victim held low and
   high x the chosen aggressors all rising and all falling, starting together; or exactly the directions and
   delays the project lists. For a pair as the victim, every combination of directions instead: aggressors
   that move apart can add on the difference.
4. The coupled circuit of each corner and its estimate. Over this machine's memory or the run budget's steps
   the call is refused before any transient (``solve_too_large``) unless ``confirm_large``.
5. The transients, measured at the victim's ends and judged (:mod:`coppernicus.crosstalk_results`).

A pair as the victim is two lines of one circuit, held one low and one high, with the parts across it. Each is
ranked for itself and the two rankings are added up (:func:`_added_up`); the noise is measured on both and on
their difference. A pair in the list of aggressors is two lines that move in opposite directions. ``auto``
knows no pairs: it takes each line for itself.

A blocked or failed group never loses the others. A cancel is the call's error and writes no file: the files
are written once every group is done. The 5 % accuracy target is refused: its error is stated for a single
line's impedance, not for a coupling.

The engine is reached only through the functions under "the engine's side" (they return plain dataclasses of
this module), so everything else is tested without it.
"""

from __future__ import annotations

import copy
import dataclasses
import itertools
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Collection, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

import coppernicus
from coppernicus import crosstalk_results as X
from coppernicus import signal_integrity as SI
from coppernicus.engine import Cancelled, EngineError
from coppernicus.engine.meshing import session as meshing
from coppernicus.engine.si import xsection
from coppernicus.engine.si.coupled import (
    coupling,
    nets_within_reach,
    only_via_holes,
    track_over,
    within_reach,
)
from coppernicus.engine.si.crosstalk import (
    AggressorRanking,
    Drive,
    Stretch,
    coupled_lengths,
    fext_peak_v,
    next_peak_v,
    outside_sections,
    rank_aggressors,
    turns_open_end_v,
)
from coppernicus.engine.si.discontinuities import (
    KIND_NOTCH,
    KIND_PLANE_SPLIT,
    KIND_REFERENCE_CHANGE,
    KIND_SLOT,
    channel_discontinuities,
)
from coppernicus.engine.si.extract import EXTRACTOR_VERSION, default_cache
from coppernicus.engine.si.measure import measure_quiet
from coppernicus.engine.si.topology import TRACK_KINDS
from coppernicus.maps import safe_file_name, safe_name
from coppernicus.project import Project, SiChannel, SiStimulus
from coppernicus.results import SiCornerWaves
from coppernicus.service import convert as C
from coppernicus.service import errors as E
from coppernicus.service import si as S
from coppernicus.service import si_group as G
from coppernicus.service import si_pair as SP
from coppernicus.service.errors import ServiceError
from coppernicus.service.session import Session

AUTO = "auto"
RISE, FALL = "rise", "fall"
RISING, FALLING, FIXED = "rising", "falling", "fixed"      # a run's aggressor_edge

#: The lines in one circuit, the victim included: at most 7 aggressors, and lines between them.
MAX_MEMBERS = 8
#: The aggressors that switch beside a pair with ``auto``: every combination of their directions is a run.
MAX_SIGNED = 4
#: The stop of the single edge an IBIS channel is prepared with (longer than any edge judged here); its window
#: adds the line's own times.
STEP_STOP_S = 5e-9

#: How often the window of a run is doubled while the noise at a receiver has not ended (the author's choice).
MAX_DOUBLINGS = 2

TARGET_HINT = ("run with quick (its error is pessimistic, judged), the full level (target 0) or super quick "
               "(indicative, no verdict)")
CAPACITOR_HINT = "find_only (--find-only) still ranks the neighbours of such a line"
CONFIRM_HINT = ("check each entry against the schematic, then set confirmed: true on it in the project file "
                "(si: channels:); nothing unconfirmed is simulated")

ASSUMPTIONS = (
    "crosstalk: coupled lines are solved together (quasi-TEM, lossless but for the copper's DC resistance); "
    "vias and packages do not couple to each other",
    "every member of a group runs at the same IBIS corner; a member with a simple driver or receiver runs "
    "its nominal model in every corner",
    "the victim's driver holds its level with its own model",
)
PAIR_ASSUMPTIONS = (
    "the victim is a pair: low is P low and N high, high the reverse, each held by its own driver; the "
    "user's limits.noise_peak_v judges the noise on P, on N and on their difference, each row naming "
    "which: a limit meant for the difference alone is applied to each line too",
    "a neighbour's estimate is the sum of its noise on P and on N, whichever sign each has: the most it can "
    "put on their difference",
)


# ---------------------------------------------------------------------------- the plan of a group

@dataclass(frozen=True)
class Move:
    """What one aggressor does in a run: its ``direction`` ("rise" or "fall"; "low" or "high" when it is held
    still) and when it starts."""
    channel: str
    direction: str
    delay_s: float = 0.0


@dataclass(frozen=True)
class RunSpec:
    """One transient: the members' ``corner``, the level the victim is held at ("low", "high") and what each
    aggressor does. ``aggressor_edge``: "rising", "falling", "fixed" (the project's list), or for a pair's
    aggressors that do not all move the same way each one's: "A rising, B falling"."""
    corner: str
    victim_state: str
    aggressor_edge: str
    moves: Tuple[Move, ...]

    @property
    def label(self) -> str:
        return f"{self.corner}, victim {self.victim_state}, aggressors {self.aggressor_edge}"


@dataclass(frozen=True)
class Probe:
    """Where the victim's noise is measured: a pin, or for a pair also the difference of two (``pins``: P's
    and N's). ``signal``: "p", "n" or "difference"; "" for a single line."""
    name: str
    end: str                                   # "near" (the driver) or "far" (a receiver)
    pins: Tuple[str, ...]
    signal: str = ""

    def held(self, state: str) -> str:
        """The state it is held in when the victim is held ``state``: N of a pair in the opposite one."""
        return state if self.signal != X.N else X.HIGH if state == X.LOW else X.LOW

    def of(self, volts: Mapping[str, Any]) -> Any:
        """Its waveform or level, from those of the pins."""
        return volts[self.pins[0]] if len(self.pins) == 1 else volts[self.pins[0]] - volts[self.pins[1]]


@dataclass(frozen=True)
class PairPlan:
    """A differential pair in a group's circuit: its two channels' plans, its receivers' pins (P's, N's) and
    the parts across it (``service.si_pair.AcrossUse``)."""
    name: str
    p: S.ChannelPlan
    n: S.ChannelPlan
    receivers: Tuple[Tuple[str, str], ...]
    across: Tuple[Any, ...] = ()
    warnings: Tuple[str, ...] = ()

    @property
    def names(self) -> Tuple[str, str]:
        return self.p.name, self.n.name


@dataclass
class GroupPlan:
    """A group ready to be ranked. ``usable``: the channels that may be simulated as aggressors, by name;
    ``fixed``: the project's list, None for ``auto``; ``why_not``: net -> why its channel cannot be used;
    ``no_circuit``: net -> why the channel that drives it cannot be simulated at all: next to the victim, it
    holds a pass back. ``rivals``: a usable channel -> the others that hold one of its nets; ``contested``:
    net -> the channels that hold it when the project does not say which one drives it (it holds a pass back);
    ``assumptions``: the choices the project made between them. ``pair``: the victim when it is a pair
    (``victim`` is then its P); ``pairs``: the listed aggressors that are pairs."""
    config: Any                                # project.SiCrosstalk
    victim: S.ChannelPlan
    usable: Dict[str, S.ChannelPlan]
    fixed: Optional[Tuple[Move, ...]] = None
    why_not: Dict[str, str] = field(default_factory=dict)
    no_circuit: Dict[str, str] = field(default_factory=dict)
    rivals: Dict[str, Tuple[str, ...]] = field(default_factory=dict)
    contested: Dict[str, Tuple[str, ...]] = field(default_factory=dict)
    assumptions: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    largest_swing_v: Optional[float] = None    # of every net that may switch, set by the ranking
    pair: Optional[PairPlan] = None
    pairs: List[PairPlan] = field(default_factory=list)
    apart: List[Any] = field(default_factory=list)      # the user's pairs whose lines auto moves one by one

    @property
    def name(self) -> str:
        return self.config.name

    @property
    def lines(self) -> List[S.ChannelPlan]:
        """The victim's lines: one, or a pair's P and N."""
        return [self.victim] if self.pair is None else [self.pair.p, self.pair.n]

    @property
    def probes(self) -> List[Probe]:
        """Where the noise is measured, the driver's end first."""
        if self.pair is None:
            return [Probe(self.victim.driver, "near", (self.victim.driver,)),
                    *(Probe(p, "far", (p,)) for p in self.victim.receivers)]
        ends = [(self.pair.p.driver, self.pair.n.driver), *self.pair.receivers]
        return [x for k, (p, n) in enumerate(ends) for end in ["far" if k else "near"] for x in (
            Probe(p, end, (p,), X.P), Probe(n, end, (n,), X.N), Probe(f"{p} - {n}", end, (p, n),
                                                                     X.DIFFERENCE))]

    @property
    def judged(self) -> List[str]:
        """The probes a verdict is given on: those at the receivers."""
        return [p.name for p in self.probes if p.end == "far"]

    @property
    def room(self) -> int:
        """The lines a circuit has room for beside the victim's."""
        return MAX_MEMBERS - len(self.lines)


@dataclass
class PreparedGroup:
    """A group's coupled circuits, before its transients. ``thresholds``: corner -> receiver -> its
    ``si_verdicts.Thresholds`` or None; ``transient``: the estimate, keys as ``si solve``'s; ``engine``: what
    :func:`_solve_run` needs. ``hidden``: aggressor -> the nets between it and the victim, at 0 V there;
    ``doubts``: what may be missing from the circuit; ``coupling_errors``: net -> the errors of its near-end
    and far-end noise from its coupled sections and whether they are bounds (None: the ranking's stand);
    ``pads_vias_v`` and ``inside_v``: :func:`_pads_vias`'s; ``extraction``: as :func:`_extraction_estimate`,
    of every line in the circuit, outside the coupled sections."""
    thresholds: Dict[str, Dict[str, Any]]
    transient: Dict[str, Any]
    levels_v: Tuple[float, float]              # the victim driver's low and high
    sections: List[Dict[str, Any]] = field(default_factory=list)
    assumptions: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    engine: Any = None
    order: List[RunSpec] = field(default_factory=list)         # as solved: the shortest edge first (rule D)
    hidden: Dict[str, Tuple[str, ...]] = field(default_factory=dict)
    doubts: List[str] = field(default_factory=list)
    coupling_errors: Optional[Dict[str, Tuple[float, float, bool]]] = None
    pads_vias_v: Optional[float] = None
    inside_v: Optional[float] = None
    extraction: Optional[Dict[str, Any]] = None    # what was left to extract, counted before it was


@dataclass
class RunResult:
    """One transient at its accepted step: the victim's waveforms by pin and the level each was held at before
    any aggressor moved. ``accepted``: what a later run needs to reuse the step (rule D)."""
    step_s: float
    step_error_v: Optional[float]
    times_s: Any
    voltages_v: Dict[str, Any]
    levels_v: Dict[str, float]
    warnings: List[str] = field(default_factory=list)
    accepted: Any = None
    merge_error_v: Optional[float] = None


@dataclass
class _Group:
    """A group as it goes: planned, ranked, prepared, solved. ``chosen``: the aggressors that switch;
    ``held``: the lines in the circuit that do not; ``added``: line -> the aggressors it runs before;
    ``by_line``: the ranking of each of the victim's lines (``ranking``: a pair's two added up)."""
    plan: GroupPlan
    ranking: Optional[AggressorRanking] = None
    by_line: List[AggressorRanking] = field(default_factory=list)
    chosen: List[str] = field(default_factory=list)
    held: List[str] = field(default_factory=list)
    added: Dict[str, List[str]] = field(default_factory=dict)
    specs: List[RunSpec] = field(default_factory=list)
    prepared: Optional[PreparedGroup] = None
    estimate: Dict[str, Any] = field(default_factory=dict)
    stripline: Optional[bool] = None           # the victim has a track on an inner layer
    runs: List[Dict[str, Any]] = field(default_factory=list)
    waves: List[SiCornerWaves] = field(default_factory=list)
    first: Optional[RunResult] = None          # the run solved first: its step is the others'
    still: List[Dict[str, Any]] = field(default_factory=list)      # runs again, with a pair held still
    doubts: List[str] = field(default_factory=list)                # the corners not run
    warnings: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------- the engine's side

Context = G.Context


@dataclass
class _Circuits:
    """What the runs of a group share: the prepared channels in the order they were coupled, the coupling, the
    window, the estimate's steps and the circuits already built (by run). ``victims``: the lines held, a
    pair's second in the opposite state; ``across``: the parts across the pairs
    (``engine.si.build.PartInputs``)."""
    channels: Dict[str, S.PreparedChannel]
    coupled: G.Coupled
    stop_s: float
    victims: Tuple[str, ...] = ()
    across: Tuple[Any, ...] = ()
    pairs: Tuple[Tuple[str, str], ...] = ()    # each pair's P and N
    steps: int = 0
    built: Dict[RunSpec, Any] = field(default_factory=dict)

    def members(self, spec: RunSpec) -> List[G.Member]:
        """What every channel does in ``spec``; one that is no victim and has no move is held low."""
        moves = {m.channel: m for m in spec.moves}
        other = X.HIGH if spec.victim_state == X.LOW else X.LOW
        states = dict(zip(self.victims, (spec.victim_state, other)))
        late: Dict[str, float] = {}                    # an aggressor pair's own ([Diff Pin])
        for p, n in self.pairs:
            late.update(zip((p, n), S.pair_launch_delays(self.channels[p], self.channels[n], spec.corner)))
        out = []
        for name, r in self.channels.items():
            m = moves.get(name)
            drive = states.get(name) or (m.direction if m is not None else "low")
            out.append(G.Member(r, drive, 0.0 if m is None else m.delay_s + late.get(name, 0.0)))
        return out


def _with_steps(project: Project) -> Project:
    """The project with every channel's stimulus a single edge: a group's runs drive the lines themselves, so
    a channel needs no stimulus of its own and its window is no longer than an edge asks for."""
    def step(ch: SiChannel) -> SiStimulus:
        d = ch.driver
        rise_s = d.simple.edge_10_90_s / 0.8 if d is not None and d.simple is not None else STEP_STOP_S
        return SiStimulus("step", stop_s=2.0 * rise_s)
    out = copy.copy(project)
    out.si = dataclasses.replace(project.si, channels=[dataclasses.replace(c, stimulus=step(c))
                                                       for c in project.si.channels])
    return out


def _extraction_estimate(ctx: Context, plan: GroupPlan) -> Dict[str, Any]:
    """What extracting the lines known before the ranking costs (keys as
    ``service.si.extraction_estimate``'s): the victim's and the listed aggressors'."""
    known = [*plan.lines, *(plan.usable[m.channel] for m in plan.fixed or ())]
    each = [S.extraction_estimate(ctx.board, p, ctx.stackup, ctx.settings, ctx.window_mm, ctx.cache,
                                  ctx.workers, cancelled=ctx.cancelled,
                                  cutters={x.index: ctx.cutter(x.graph, x.path, p.references)
                                           for x in G.leg_lines(p)}) for p in known]
    more = "" if plan.fixed is not None else ", then each aggressor the ranking chooses"
    upper = "at most: only what no coupled section holds is extracted, known once the neighbours are ranked"
    return _in_all([p.name for p in known], each,
                   f"; {upper}; not counted: the ranking's cuts and the coupled sections{more}")


def _in_all(names: Sequence[str], each: Sequence[Mapping[str, Any]], more: str) -> Dict[str, Any]:
    """The channels' extraction estimates as the group's."""
    return {"channels": list(names), "to_solve_by_channel": [e["total_to_solve_count"] for e in each],
            "total_to_solve_count": sum(e["total_to_solve_count"] for e in each),
            "time_s": math.fsum(e["time_s"] for e in each), "workers": each[0]["workers"],
            "text": "; ".join(f"{n}: {e['text']}" for n, e in zip(names, each)) + more}


def _rank_legs(line: S.ChannelPlan) -> List[Any]:
    """The legs of a line of the victim's that the ranking takes, in its order."""
    return [leg for leg in line.legs if leg.path.track_length_mm > S.EPS_MM]


def _rank(ctx: Context, plan: GroupPlan) -> List[AggressorRanking]:
    """Every neighbour of each line of the victim, strongest first; ``simulated``: at most ``max_aggressors``
    of ``plan.usable``, or the project's list. With ``auto`` a channel whose driver cannot be read (its IBIS
    file) leaves ``usable`` and is ranked as a net without a channel. A section's ``path``: a leg."""
    def drive(name: str) -> Drive:
        try:
            swing_v, rise_s, source = S.channel_drive(ctx.board, ctx.project, ctx.project.si.channel(name))
        except S.ChannelBlocked as b:
            b.text = f"channel {name}: {b.text}"
            raise
        return Drive(swing_v, rise_s, source, False)
    victims = [drive(line.name) for line in plan.lines]
    listed = {m.channel for m in plan.fixed or ()}
    drives = {}
    for name, p in list(plan.usable.items()):
        try:
            drives[name] = drive(name)
        except S.ChannelBlocked as b:
            if name in listed:
                raise
            del plan.usable[name]
            plan.why_not.update(dict.fromkeys(p.nets, b.text))
            plan.warnings.append(f"channel {name} cannot be an aggressor: {b.text}")
    for name in set(drives) - listed:                  # of several channels of a net, the strongest of each
        found = [drives[name]]
        for rival in plan.rivals.get(name, ()):
            try:
                found.append(drive(rival))
            except S.ChannelBlocked:                   # no drive to read: the net is in doubt already
                pass
        if len(found) > 1:
            drives[name] = Drive(max(d.swing_v for d in found), min(d.rise_s for d in found), "the largest "
                                 f"swing and the shortest edge of: {'; '.join(d.source for d in found)}",
                                 False)
    bare = [line.name for line in plan.lines if not _rank_legs(line)]
    if bare:
        raise S.ChannelBlocked(E.SI_CHANNEL_BLOCKED, f"channel {bare[0]} has no track to rank along")
    other = plan.config.other_nets
    others = (None if other is None or not other.confirmed
              else Drive(other.swing_v, other.edge_10_90_s / 0.8, "other_nets of the group", False))
    plan.largest_swing_v = max(d.swing_v for d in (*([others] if others else victims),
                                                       *drives.values()))
    own = [n for line in plan.lines for n in line.nets]

    def ranked(line: S.ChannelPlan, victim: Drive) -> AggressorRanking:
        legs = _rank_legs(line)
        at = {leg.index: k for k, leg in enumerate(legs)}
        ranking = rank_aggressors(
            [ctx.cutter(leg.graph, leg.path, line.references).over(()) for leg in legs], victim,
            channels={n: name for name, p in plan.usable.items() for n in p.nets}, drives=drives,
            other_nets=others,
            quiet_nets=plan.config.quiet_nets, max_aggressors=_most(plan),
            victim_nets=own,
            routes=[r for r in ([at[i] for i in x.legs if i in at] for x in line.routes) if r],
            settings=ctx.settings, window_mm=ctx.window_mm, cache=ctx.cache, workers=ctx.workers,
            progress=S.batch_lines(ctx.progress, plan.name), cancelled=ctx.cancelled)
        ranking = dataclasses.replace(ranking, items=tuple(dataclasses.replace(i, sections=tuple(
            x if x.path is None else x._replace(path=legs[x.path].index) for x in i.sections))
            for i in ranking.items))
        return ranking if plan.fixed is None else _restated(ranking, listed)
    return [ranked(line, victim) for line, victim in zip(plan.lines, victims)]


def _between(ctx: Context, plan: GroupPlan, names: Sequence[str]) -> Dict[str, Tuple[str, ...]]:
    """Aggressor -> the nets between it and the victim that are not in ``names``' circuit, on the planned
    lines; nothing is solved."""
    plans = {**{line.name: line for line in plan.lines}, **{n: plan.usable[n] for n in names}}
    geometry = G.side_by_side(ctx, {n: (p, G.planned_lines(p)) for n, p in plans.items()})
    return _hidden(geometry, plan, names)


def _hidden(geometry: Any, plan: GroupPlan, names: Sequence[str]) -> Dict[str, Tuple[str, ...]]:
    """Of ``names``, each with the nets between it and a line of the victim. A member's net too: it is not
    coupled where it is between."""
    found = {n: tuple(dict.fromkeys(net for line in plan.lines
                                    for net in G.lines_between(geometry, line.name, n))) for n in names}
    return {n: nets for n, nets in found.items() if nets}


CouplingErrors = Dict[str, Tuple[Optional[float], Optional[float], bool]]


def _coupling_errors(coupled: G.Coupled, victims: Sequence[str], drives: Mapping[str, Drive]
                     ) -> CouplingErrors:
    """:func:`_line_errors` of the victim, or of a pair's two lines added up. A net coupled to one of the two
    only has no section error on the other: what it does there is outside the sections
    (:func:`_pads_vias`)."""
    each = [_line_errors(coupled, v, [x for x in victims if x != v], drives) for v in victims]

    def total(xs: Sequence[Optional[float]]) -> Optional[float]:
        return None if None in xs else math.fsum(xs)
    out = {}
    for net in dict.fromkeys(n for x in each for n in x):
        mine = [x[net] for x in each if net in x]
        out[net] = total([m[0] for m in mine]), total([m[1] for m in mine]), all(m[2] for m in mine)
    return out


def _line_errors(coupled: G.Coupled, victim: str, others: Sequence[str], drives: Mapping[str, Drive]
                 ) -> CouplingErrors:
    """Net of a member -> the errors of its near-end and far-end noise (V, matched ends) from its coupled
    sections' Kb and Kf errors, and whether they are bounds. The victim's paths add up. ``others``: the
    victim's other lines, no aggressors."""
    lines: Dict[Tuple[str, str], Dict[int, List[Stretch]]] = {}
    sure: Dict[Tuple[str, str], bool] = {}
    for s, m in zip(coupled.geometry.sections, coupled.matrices):
        spans, nets = {x.member: x for x in s.spans}, s.net_of
        if victim not in spans:
            continue
        v = spans[victim]
        for name in spans:
            if name == victim or name in others:
                continue
            c, key = coupling(m, victim, name), (name, nets[name])
            slow = min(c.speed_m_per_s, c.other_speed_m_per_s)
            lines.setdefault(key, {}).setdefault(v.path, []).append(
                Stretch(v.start_mm, v.end_mm, c.kb_error, c.kf_error_s_per_m, slow))
            sure[key] = sure.get(key, True) and m.error_reliable is True
    return {net: (math.fsum(next_peak_v(x, drives[name]) for x in paths.values()),
                  math.fsum(abs(fext_peak_v(x, drives[name])) for x in paths.values()), sure[name, net])
            if name in drives else (None, None, False) for (name, net), paths in lines.items()}


def _place(line: G.Line, legs: Sequence[Any]) -> Optional[Tuple[int, float]]:
    """The leg (its place in ``legs``) that holds a built line of the victim, and how far along the leg's
    track the line starts (mm); None when no leg holds it whole in the same direction."""
    nodes = tuple(line.path.nodes)
    for k, leg in enumerate(legs):
        whole = tuple(leg.path.nodes)
        for i in range(len(whole) - len(nodes) + 1) if leg.graph.net == line.graph.net else ():
            if whole[i:i + len(nodes)] == nodes:
                return k, math.fsum(st.edge.length_mm for st in leg.path.steps[:i]
                                    if st.edge.kind in TRACK_KINDS)
    return None


def _pads_vias(plan: GroupPlan, rankings: Sequence[AggressorRanking], simulated: Sequence[str],
               engine: _Circuits) -> Tuple[Optional[float], Optional[float]]:
    """(the noise at an open receiver of what no coupled section holds: at pads and vias, at steep tracks,
    at bends and over the victim's branches; that of what the sections hold), in V, by the ranking's
    estimates and, at bends, by the bound of ``turns_open_end_v``. A coupled stretch on a line that is on
    none of the ranking's legs counts as not held: more, never less. (None, None) when a ranking cannot say:
    then nothing passes. ``rankings``: one per line of the victim, whose parts add up; ``simulated``: the
    channels that switch in the circuit."""
    if any(r.trace is None for r in rankings):
        return None, None
    found = []
    for line, ranking in zip(plan.lines, rankings, strict=True):
        legs = _rank_legs(line)
        at = {x.index: _place(x, legs) for x in G.built_lines(engine.channels[line.name])}
        held = {net: [(at[i][0], at[i][1] + a, at[i][1] + b) for i, a, b in mine if at.get(i) is not None]
                for net, mine in coupled_lengths(engine.coupled.geometry, line.name).items()}
        found.append(outside_sections(ranking, {a.net: held.get(a.net, []) for a in ranking.items
                                                if a.channel in simulated}))
    turns = []
    for line, ranking in zip(plan.lines, rankings, strict=True):
        drives = {n: next((a.drive for a in ranking.items if a.channel == n), None) for n in simulated}
        turns.append(turns_open_end_v(engine.coupled.geometry, engine.coupled.matrices, line.name, drives))
    if None in turns:
        return None, None
    return math.fsum([*(x.open_end_v for x in found), *turns]), math.fsum(x.inside_v for x in found)


#: What breaks the return path under a line -> what a doubt calls it.
BROKEN = {KIND_PLANE_SPLIT: "plane split", KIND_SLOT: "slot in the plane", KIND_NOTCH: "notch in the plane",
          KIND_REFERENCE_CHANGE: "reference change without a stitching via"}


def _broken_returns(ctx: Context, plans: Mapping[str, S.ChannelPlan],
                    channels: Mapping[str, S.PreparedChannel], victims: Sequence[str],
                    quiet: Collection[str]) -> List[str]:
    """Where a member's reference plane is split or open under it, or changes with no stitching element found
    for the return, and another member runs within the group's coupling reach: both returns then share a way
    round, and that noise is in no estimate. Beside one of ``victims`` every net with a track there counts,
    simulated or not, but those declared ``quiet`` and the reference nets. The places are those of
    ``engine.si.discontinuities``, looked at again on the legs where the extraction found one; the clearance
    holes of vias (``engine.si.via_holes``) have their own rule."""
    legs = [(n, leg.index) for n, r in channels.items() for leg in r.extraction.legs
            if any(d.kind in BROKEN for d in leg.discontinuities)]
    if not legs:
        return []
    lines = {n: G.leg_lines(p) for n, p in plans.items()}
    cutters = {n: [ctx.cutter(x.graph, x.path, plans[n].references) for x in mine]
               for n, mine in lines.items()}
    inside = {net for p in plans.values() for net in p.nets}
    found = []
    for n, leg in legs:
        k = next(i for i, x in enumerate(lines[n]) if x.index == leg)
        again = channel_discontinuities(ctx.board, lines[n][k].graph, cutters[n][k].default, ctx.stackup,
                                        joined_holes=True)
        found += [(n, k, d) for d in again.discontinuities if d.kind in BROKEN
                  and (d.kind != KIND_REFERENCE_CHANGE or any(x.stitch is None for x in d.returns))]
    out = []
    for n, k, d in found:
        cutter, a, b = cutters[n][k], d.start_mm, d.end_mm
        if (_ends_in_a_hole(cutter, a, b) if d.kind == KIND_REFERENCE_CHANGE
                else only_via_holes(ctx.board.snapshot, cutter, a, b, d.layers[1])):
            continue
        beside = tuple(x for x in within_reach(cutters, n, k, a, b, window_mm=ctx.window_mm)
                       if not set(plans[x].nets) <= set(quiet))
        if n in victims:
            known = {*inside, *quiet, *(x for nets in cutter.reference_nets.values() for x in nets)}
            beside += tuple(x for x in nets_within_reach(ctx.board.snapshot, cutter, a, b,
                                                         window_mm=ctx.window_mm) if x not in known)
        if beside:
            lost = next((x for x in d.returns if x.stitch is None), None)
            planes = (" to ".join("no reference" if p is None else " on ".join(p)
                                  for p in (lost.from_ref, lost.to_ref)) if d.kind == KIND_REFERENCE_CHANGE
                      else " on ".join(d.returns[0].from_ref) if d.returns else d.layers[1])
            at = track_over(cutter, a, b)[0].centroid
            out.append(f"channel {n}, {lines[n][k].graph.net} from {a:.3f} to {b:.3f} mm, near ({at.x:.3f}, "
                       f"{at.y:.3f}) mm: {BROKEN[d.kind]} ({planes}) with {', '.join(beside)} beside: the "
                       "noise of a return path they share is in no estimate")
    return out


def _ends_in_a_hole(cutter: Any, start_mm: float, end_mm: float) -> bool:
    """Whether the reference changes at [``start_mm``, ``end_mm``] along a layer only because the path starts
    or ends over a via's clearance hole, which has its own rule (``sections.ViaRim``). Not where it goes on on
    another layer: its return must follow it there."""
    secs = cutter.default.sections
    before = [s for s in secs if s.end_mm <= start_mm + S.EPS_MM]
    after = [s for s in secs if s.start_mm >= end_mm - S.EPS_MM]
    if not before or not after or before[-1].layer != after[0].layer:
        return False

    def in_hole(side: Sequence[Any]) -> bool:              # the rest of the path, over one hole
        return all(s.layer == side[0].layer for s in side) and any(
            r.start_mm <= min(s.start_mm for s in side) + S.EPS_MM
            and r.end_mm >= max(s.end_mm for s in side) - S.EPS_MM for r in cutter.via_rims)
    return in_hole(before[::-1]) or in_hole(after)


def _prepare(ctx: Context, plan: GroupPlan, chosen: Sequence[str], held: Sequence[str],
             specs: Sequence[RunSpec], drives: Mapping[str, Drive]) -> PreparedGroup:
    """The victim, the chosen aggressors and the lines held between them extracted, coupled and built into one
    circuit per run (the first one now, for the estimate); raises ``service.si.ChannelBlocked`` for a group
    that cannot be built. ``drives``: each member's, for the coupling's error."""
    project, own = _with_steps(ctx.project), {line.name: line for line in plan.lines}
    names = (*own, *chosen, *held)

    def each(step: Callable[[str], Any]) -> Dict[str, Any]:
        out = {}
        for name in names:
            try:
                out[name] = step(name)
            except S.ChannelBlocked as b:
                b.text = f"channel {name}: {b.text}"
                raise
        return out

    def extracted(name: str) -> S.PreparedChannel:
        ctx.say(f"{plan.name}: extracting channel {name} outside the coupled sections")
        return G.prepare(ctx, plans[name], coupled, project)
    # The coupled sections first: their matrices give the lines' own constants there, so only the rest is
    # extracted line by line.
    ctx.say(f"{plan.name}: walking {', '.join(names)}")
    plans = each(lambda n: G.with_built_legs(ctx, own.get(n) or plan.usable[n]))
    coupled = G.couple(ctx, plan.name, {n: (p, G.leg_lines(p)) for n, p in plans.items()}, victims=list(own))
    channels: Dict[str, S.PreparedChannel] = each(extracted)
    broken = _broken_returns(ctx, plans, channels, list(own), plan.config.quiet_nets)
    ctx.forget()
    whole = [x for x in ([plan.pair] if plan.pair else []) + plan.pairs if set(x.names) <= set(channels)]
    for x in whole:
        SP.check_levels(*(channels[n] for n in x.names))
    doubts, hidden = [*coupled.doubts, *broken], _hidden(coupled.geometry, plan, chosen)
    with_mate = {n for x in whole for n in x.names}
    doubts += [f"channel {n}: the parts across it and its pair's other line are not in the circuit"
               for n, r in channels.items() if r.plan.across_parts and n not in with_mate]
    corners = list(dict.fromkeys(s.corner for s in specs))
    corners.sort(key=lambda c: min(G.view(r, c).t_r_s for r in channels.values()))      # stable
    order = sorted(specs, key=lambda s: corners.index(s.corner))
    engine = _Circuits(channels, coupled, 0.0, tuple(own),
                       tuple(a.inputs() for x in whole for a in x.across), tuple(x.names for x in whole))
    engine.stop_s = max(G.window_s(engine.members(s)) for s in specs)
    members = engine.members(order[0])
    built = engine.built[order[0]] = _built(ctx, engine, order[0])
    transient = G.transient_estimate(built, G.start_step_s(ctx, built, members, corners[0]), engine.stop_s,
                                     len(specs))
    engine.steps = transient["steps"]
    first = G.view(channels[plan.victim.name], corners[0])
    return PreparedGroup(
        thresholds={c: {} if plan.pair else dict(G.view(channels[plan.victim.name], c).thresholds)
                    for c in corners}, transient=transient,      # a pair's are differential: not read
        levels_v=(first.v_low_v, first.v_high_v), order=order, hidden=hidden, doubts=doubts,
        coupling_errors=_coupling_errors(coupled, list(own), drives),
        sections=[{"index": s.index, "length_mm": s.length_mm, "members": [x.member for x in s.spans],
                   "spans": [x._asdict() for x in s.spans], "how": d["how"]}
                  for s, d in zip(coupled.geometry.sections, built.sections, strict=True)],
        assumptions=[*coupled.geometry.assumptions, *built.assumptions,
                     *([f"{', '.join(held)}: in the circuit, held low by its own driver"] if held else [])],
        warnings=[*(f"{n}: {w}" for n, r in channels.items() for w in S.channel_warnings(r)),
                  *coupled.geometry.warnings, *built.warnings], engine=engine,
        extraction=_in_all(list(channels), [r.extracted[0] for r in channels.values()],
                           "; not counted: the ranking's cuts and the coupled sections"))


def _circuit(ctx: Context, prepared: PreparedGroup, spec: RunSpec) -> Any:
    """The circuit of a run (``engine.si.build_group.BuiltGroup``); only the first one is kept."""
    return prepared.engine.built.get(spec) or _built(ctx, prepared.engine, spec)


def _built(ctx: Context, x: _Circuits, spec: RunSpec) -> Any:
    out = G.build(ctx, x.coupled, x.members(spec), spec.corner, across_parts=x.across)
    for p, n in x.pairs:                               # with what is between the pair's lines
        S.ecl_pair_levels(out, x.channels[p], x.channels[n], spec.corner)
    return out


def _solve_run(ctx: Context, plan: GroupPlan, prepared: PreparedGroup, spec: RunSpec,
               first: Optional[RunResult], confirm_large: bool) -> RunResult:
    """One transient, at the step ``first`` accepted when there is one; its step is judged on the victim's
    receivers. While the noise at one of them has not ended, it is solved again over a window twice as long,
    :data:`MAX_DOUBLINGS` times at most and only within the default run budget, whatever was confirmed: the
    confirmed estimate is the first window's. The later runs keep the longer window."""
    x: _Circuits = prepared.engine
    members, built = x.members(spec), _circuit(ctx, prepared, spec)
    far = [p for p in plan.probes if p.end == "far"]

    def solved(stop_s: float, confirmed: bool) -> Tuple[Any, Dict[str, Any], Dict[str, float], bool]:
        acc = G.run(ctx, spec.label, built, members, spec.corner, stop_s=stop_s,
                    first=None if first is None else first.accepted, steps=x.steps, confirm_large=confirmed,
                    quiet_probes=[built.probes[line.name][p] for line in plan.lines for p in line.receivers])
        v = {pin: w for line in plan.lines
             for pin, w in G.waves(built, acc, line.name, [line.driver, *line.receivers]).items()}
        levels = {p: float(w[0]) for p, w in v.items()}
        return acc, v, levels, all(_measure(acc.result.times_s, p.of(v), p.of(levels)).ended for p in far)
    acc, v, levels, ended = solved(x.stop_s, confirm_large)
    warnings: List[str] = []
    for _ in range(MAX_DOUBLINGS):
        if ended:
            break
        try:
            acc, v, levels, ended = solved(2.0 * x.stop_s, False)
        except ServiceError as e:
            if e.code != E.SOLVE_TOO_LARGE:
                raise
            warnings.append(f"the noise at a receiver has not ended after {x.stop_s:.4g} s, and a window "
                            "twice as long is over the run budget")
            break
        x.stop_s *= 2.0
        warnings.append(f"window lengthened to {x.stop_s:.4g} s: the noise at a receiver had not ended")
    return RunResult(step_s=acc.step_s, step_error_v=acc.peak_error_v, times_s=acc.result.times_s,
                     voltages_v=v, levels_v=levels, warnings=[*acc.warnings, *warnings], accepted=acc,
                     merge_error_v=G.merge_error_v(built, members, spec.corner))


def _measure(times_s, voltages_v, level_v: float) -> Any:
    """The noise around ``level_v`` (``engine.si.measure.QuietNoise``)."""
    return measure_quiet(times_s, voltages_v, level_v=level_v)


def _restated(ranking: AggressorRanking, simulated) -> AggressorRanking:
    """The ranking with exactly the channels ``simulated`` in the simulation, and what is left out summed
    again; nets that are quiet or have no channel stay so."""
    items = tuple(dataclasses.replace(i, state=X.SIMULATED if i.channel in simulated else X.LEFT_OUT)
                  if i.state in (X.SIMULATED, X.LEFT_OUT) else i for i in ranking.items)
    beyond = max(0.0, ranking.left_out_total_v - _left_v(ranking.items))
    return dataclasses.replace(ranking, items=items, left_out_total_v=_left_v(items) + beyond)


def _most(plan: GroupPlan) -> int:
    """The aggressors that switch, with ``auto``: the project's count, within the circuit's room and, for a
    pair, :data:`MAX_SIGNED`."""
    return min(plan.config.max_aggressors, plan.room, *([MAX_SIGNED] if plan.pair else []))


def _added_up(plan: GroupPlan, rankings: Sequence[AggressorRanking]) -> AggressorRanking:
    """One ranking of the victim's neighbours from its lines': that of a single line, or for a pair each net
    once, its noise and errors the sums of their sizes on P and on N (the most it can put on either line or on
    their difference). The strongest are chosen by those sums. N's sections come after P's, their ``path``
    after P's legs. It has no ``trace``: each line keeps its own."""
    if len(rankings) == 1:
        return rankings[0]
    first_leg = _first_leg_of_n(plan)
    by_net: Dict[str, List[Any]] = {}
    for shift, r in zip((0, first_leg), rankings):
        for i in r.items:
            by_net.setdefault(i.net, []).append(dataclasses.replace(i, sections=tuple(
                x if x.path is None else x._replace(path=x.path + shift) for x in i.sections)))

    def total(mine: Sequence[Any], key: str) -> Optional[float]:
        got = [getattr(i, key) for i in mine]
        return None if None in got else math.fsum(map(abs, got))
    items = []
    for mine in by_net.values():
        away = [i.elsewhere_mm for i in mine]
        items.append(dataclasses.replace(
            mine[0], sections=tuple(x for i in mine for x in i.sections),
            coupled_length_mm=max(i.coupled_length_mm for i in mine),
            error_reliable=all(i.error_reliable is True for i in mine),
            elsewhere_mm=None if None in away else max(away),
            **{k: total(mine, k) for k in ("next_v", "fext_v", "peak_v", "error_v", "next_error_v",
                                           "fext_error_v", "through_v")}))
    items.sort(key=lambda i: (-i.peak_v, i.net))
    open_ = [i.channel for i in items if i.state in (X.SIMULATED, X.LEFT_OUT)]
    chosen = ({m.channel for m in plan.fixed} if plan.fixed is not None
              else set(list(dict.fromkeys(open_))[:_most(plan)]))
    beyond = math.fsum(max(0.0, r.left_out_total_v - _left_v(r.items)) for r in rankings)
    out = dataclasses.replace(
        rankings[0], items=tuple(items), left_out_total_v=_left_v(items) + beyond,
        unseen_bound_v=math.fsum(r.unseen_bound_v for r in rankings),
        unseen_assumed=any(r.unseen_assumed for r in rankings),
        unsure="; ".join(dict.fromkeys(r.unsure for r in rankings if r.unsure)), trace=None,
        **{k: _named([line.name for line in plan.lines], [getattr(r, k) for r in rankings])
           for k in ("assumptions", "warnings")})
    return _restated(out, chosen)


def _named(names: Sequence[str], texts: Sequence[Sequence[str]]) -> Tuple[str, ...]:
    """The texts of several lines in one list: one that all have once, the others with their line's name."""
    common = [t for t in texts[0] if all(t in x for x in texts)]
    return tuple([*common, *(f"{n}: {t}" for n, x in zip(names, texts) for t in x if t not in common)])


def _first_leg_of_n(plan: GroupPlan) -> int:
    """The number N's leg 0 has beside P's in the sections and walks of a pair."""
    return max(leg.index for leg in plan.victim.legs) + 1


def _left_v(items: Sequence[Any]) -> float:
    return math.fsum(i.peak_v + i.error_v for i in items if i.state in (X.LEFT_OUT, X.NO_CHANNEL))


# ---------------------------------------------------------------------------- options and members

def _refuse_target(project: Project, quick: bool, super_quick: bool, target_pct: Optional[float]) -> None:
    target = S.run_target(project, quick, super_quick, target_pct)
    if target is not None:
        asked = "" if target_pct is not None else " (si.options.target_pct in the project)"
        raise ServiceError(E.INVALID_INPUT, f"crosstalk does not run at the {target:g} % accuracy target"
                           f"{asked}: that error is stated for a line's impedance, not for a coupling",
                           TARGET_HINT)


def group_names(project: Project, group: Union[str, Sequence[str], None], where: str) -> List[str]:
    """The groups asked for (every one when None), in order; none in the project, or an unknown one, is an
    error."""
    known = [g.name for g in project.si.crosstalk]
    if not known:
        raise ServiceError(E.INVALID_INPUT, f"{where}: no crosstalk group in the project (si: crosstalk:)",
                           "add one: a name, its victim (a channel or a pair) and aggressors: auto")
    names = [group] if isinstance(group, str) else list(dict.fromkeys(group)) if group else known
    unknown = [n for n in names if n not in known]
    if unknown:
        raise ServiceError(E.INVALID_INPUT, f"{where}: no crosstalk group named {', '.join(unknown)}",
                           f"the project's groups: {', '.join(known)}")
    return names


def _no_model(ch: SiChannel) -> List[str]:
    """The ends of a channel that have no model."""
    d = ch.driver
    out = [f"driver {d.pin}"] if d is not None and not d.model and d.simple is None else []
    return out + [f"receiver {r.pin}" for r in ch.receivers if not r.model and r.c_in_f is None]


def _unusable(project: Project, name: str, blocked: Mapping[str, Mapping[str, Any]]
              ) -> Optional[Tuple[str, str, str]]:
    """Why a channel of the project cannot be a member, as (code, text, hint), or None."""
    if name in blocked:
        b = blocked[name]
        return b["code"], b["message"], b["hint"]
    ch = project.si.channel(name)
    open_items = ch.unconfirmed()
    if open_items:
        return E.SI_NOT_CONFIRMED, f"not confirmed: {', '.join(open_items)}", CONFIRM_HINT
    bare = _no_model(ch)
    if bare:
        return (E.SI_CHANNEL_INVALID, f"no model for {', '.join(bare)}",
                "give each an IBIS model and buffer, or a simple model")
    return None


class GroupBlocked(Exception):
    """A group that is not solved: its ``code``, text and ``hint``."""

    def __init__(self, code: str, text: str, hint: str):
        super().__init__(text)
        self.code, self.text, self.hint = code, text, hint


def _refuse_quiet(config: Any, role: str, plan: S.ChannelPlan) -> None:
    """A net declared quiet on a line that is simulated, by the nets its walk found on the board."""
    clash = [n for n in plan.nets if n in set(config.quiet_nets)]
    if clash:
        raise GroupBlocked(E.SI_CHANNEL_INVALID, f"{role} {plan.name}: its net {clash[0]} is in quiet_nets",
                           "take the net off quiet_nets, or do not simulate the line")


def _plan_pair(board, project: Project, role: str, name: str, find_only: bool) -> PairPlan:
    """A pair of the project as a member, checked as ``si pair`` checks it (service.si_pair); raises
    :class:`GroupBlocked`."""
    pair = project.si.pair(name)
    for n in (pair.p, pair.n):
        why = _unusable(project, n, {})
        if why is not None:
            raise GroupBlocked(why[0], f"{role} {name}: channel {n}: {why[1]}", why[2])
    try:
        w = SP.plan_pair(board, SP.with_ps_stimulus(_with_steps(project), pair), pair, find_only)
    except SP.PairBlocked as b:
        code, text, hint = SP.pair_error(b)
        raise GroupBlocked(code, f"{role} {name}: {text}",
                           CAPACITOR_HINT if b.hint == SP.CAPACITOR_HINT else hint) from None
    return PairPlan(name, w.p.plan, w.n.plan, tuple(w.receivers), tuple(w.across), tuple(w.warnings))


def plan_group(board, project: Project, config: Any, plans: Mapping[str, S.ChannelPlan],
               blocked: Mapping[str, Mapping[str, Any]], find_only: bool = False) -> GroupPlan:
    """The members of a group (module docstring, 1); raises :class:`GroupBlocked`, naming the member.
    ``find_only``: a victim or listed aggressor that cannot be simulated is let through."""
    def member(role: str, name: str) -> S.ChannelPlan:
        why = _unusable(project, name, blocked)
        if why is not None:
            raise GroupBlocked(why[0], f"{role} {name}: {why[1]}", why[2])
        cannot = S.series_capacitors(plans[name])
        if cannot and not find_only:
            raise GroupBlocked(E.SI_CHANNEL_BLOCKED, f"{role} {name}: {cannot}", CAPACITOR_HINT)
        return plans[name]
    pair = (_plan_pair(board, project, "victim", config.victim, find_only)
            if project.si.pair(config.victim) is not None else None)
    lines = [member("victim", config.victim)] if pair is None else [pair.p, pair.n]
    own = {n for line in lines for n in line.nets}
    for line in lines:
        _refuse_quiet(config, "victim", line)
    fixed, pairs = None, []
    of_pair: Dict[str, S.ChannelPlan] = {}             # a listed pair's lines, planned together
    if config.aggressors != AUTO:
        moves: List[Move] = []
        for a in config.aggressors:
            names = (a.channel,)
            if project.si.pair(a.channel) is not None:
                pairs.append(_plan_pair(board, project, "aggressor", a.channel, find_only))
                names = pairs[-1].names
                of_pair.update(zip(names, (pairs[-1].p, pairs[-1].n)))
            other = FALL if a.direction == RISE else RISE
            moves += [Move(n, d, float(a.delay_s)) for n, d in zip(names, (a.direction, other))]
        fixed = tuple(moves)
        for m in fixed:
            listed = of_pair.get(m.channel) or member("aggressor", m.channel)
            _refuse_quiet(config, "aggressor", listed)
            shared = sorted(own & set(listed.nets))
            if shared:
                raise GroupBlocked(E.SI_CHANNEL_INVALID, f"aggressor {m.channel}: its net {shared[0]} is the "
                                   "victim's own", "list only other lines")
    out = GroupPlan(config, lines[0], {}, fixed, pair=pair, pairs=pairs)
    out.warnings += [w for x in ([pair] if pair else []) + pairs for w in x.warnings]
    named = {m.channel for m in fixed or ()}
    ready: Dict[str, S.ChannelPlan] = {}
    holders: Dict[str, List[str]] = {}                 # net -> every channel but the victim's that holds it
    for ch in project.si.channels:
        if ch.name in {line.name for line in lines}:
            continue
        plan = of_pair.get(ch.name) or plans.get(ch.name)
        nets = plan.nets if plan is not None else list(ch.nets)
        for n in nets:
            holders.setdefault(n, []).append(ch.name)
        why = None if ch.name in of_pair else _unusable(project, ch.name, blocked)
        if why is not None:
            for n in nets:
                out.why_not.setdefault(n, f"channel {ch.name}: {why[1]}")
            out.warnings.append(f"channel {ch.name} cannot be an aggressor: {why[1]}")
        elif ch.name not in named and S.series_capacitors(plan):
            text = f"channel {ch.name}: {S.series_capacitors(plan)}"
            for n in nets:
                out.why_not.setdefault(n, text)
                out.no_circuit.setdefault(n, text)
            out.warnings.append(f"{text}, not an aggressor")
        elif own & set(nets):
            text = f"channel {ch.name} shares net {sorted(own & set(nets))[0]} with the victim"
            out.warnings.append(f"{text}: not an aggressor")
            for n in set(nets) - own:
                out.why_not.setdefault(n, text)
                out.no_circuit.setdefault(n, text)
        else:
            ready[ch.name] = plan
    out.warnings += [f"quiet_nets: {n} is not a net of the board: no net is held quiet by it"
                     for n in config.quiet_nets if n not in set(board.nets())]
    _one_per_net(board, project, out, ready, holders, own, named)
    if fixed is None:
        own_pairs = [x for x in project.si.pairs if {x.p, x.n} <= set(out.usable)]
        out.apart = [x for x in own_pairs if x.confirmed]
        out.warnings += [f"{x.p} and {x.n} are the pair {x.name}, but auto moves each line for itself, also "
                         "both the same way: name the pair in aggressors to move them as one"
                         for x in own_pairs]
    if fixed is not None and len(fixed) > out.room:
        raise GroupBlocked(E.SI_CHANNEL_INVALID, f"{len(fixed)} aggressors: at most {out.room} are "
                           "simulated together", "list fewer, or make two groups")
    if fixed is None and config.max_aggressors > _most(out):
        out.warnings.append(f"max_aggressors {config.max_aggressors}: at most {_most(out)} are "
                            "simulated together; the others are left out")
    if fixed is not None:
        if not find_only:
            _refuse_no_corner(config.name, project, [*(x.name for x in lines), *(m.channel for m in fixed)])
    if config.other_nets is not None and not config.other_nets.confirmed:
        out.warnings.append("other_nets is not confirmed, so it is not used: the drive of the nets without a "
                            "channel is assumed")
    return out


def _one_per_net(board, project: Project, out: GroupPlan, ready: Mapping[str, S.ChannelPlan],
                 holders: Mapping[str, Sequence[str]], own: Collection[str], named: Collection[str]) -> None:
    """``out.usable``: of the ``ready`` channels, one per net. The listed one (``named``) is the user's
    choice; else the strongest, whatever their order in the project, and the net is ``contested``: also when
    the other channel is not usable (not confirmed, no model), as it may be what drives the net."""
    def strength(name: str) -> Tuple[Any, ...]:
        if name in named:
            return (0,)
        if all(len(holders[n]) < 2 for n in ready[name].nets):
            return 1, name                             # alone: its drive is not needed here
        try:
            swing_v, rise_s, _ = S.channel_drive(board, project, project.si.channel(name))
        except S.ChannelBlocked:
            return 3, name
        return 2, -swing_v, rise_s, name
    taken: Dict[str, str] = {}
    for name in sorted(ready, key=strength):
        nets = ready[name].nets
        rival = next((n for n in nets if n in taken), None)
        if rival is None:
            taken.update(dict.fromkeys(nets, name))
            continue
        first = taken[rival]
        if name in named:
            raise GroupBlocked(E.SI_CHANNEL_INVALID,
                               f"aggressors {first} and {name} both hold net {rival}",
                               "list one channel per net")
        for n in nets:
            if n not in taken:
                out.why_not.setdefault(n, f"channel {name}: channel {first} holds net {rival} too")
                out.no_circuit.setdefault(n, f"net {n}: its channel {name} is not used, as channel {first} "
                                          f"holds net {rival} too")
    out.usable.update((name, plan) for name, plan in ready.items() if name in taken.values())
    for name, plan in out.usable.items():
        others = tuple(sorted({h for n in plan.nets for h in holders[n]} - {name}))
        if others:
            out.rivals[name] = others
    for net, names in holders.items():
        others = sorted(set(names) - set(named))
        if net in own:
            out.assumptions.append(f"net {net} of the victim is also held by {' and '.join(sorted(names))}, "
                                   "left out: the group names the victim's channel")
        elif len(names) > 1 and len(others) == len(names) - 1:
            out.assumptions.append(f"net {net} is also held by {' and '.join(others)}, left out: the group's "
                                   f"aggressors name {next(n for n in names if n in named)}")
        elif len(names) > 1:
            out.contested[net] = tuple(sorted(names))
            out.warnings.append(f"channels {' and '.join(sorted(names))} hold net {net}: "
                                + (f"{taken[net]} is used, with the largest swing and the shortest edge of "
                                   "them in the estimate" if net in taken else "none of them can be used"))


def _corners_of(project: Project, names: Iterable[str]) -> Dict[str, List[str]]:
    """The corners each channel with an IBIS end runs at, in IBIS order; one of simple models has none."""
    out = {}
    for n in names:
        ch = project.si.channel(n)
        if S.uses_ibis(ch):
            asked = ch.driver.corners if ch.driver.model else S.IBIS_CORNERS
            out[n] = [c for c in S.IBIS_CORNERS if c in asked]
    return out


def group_corners(project: Project, names: Sequence[str]) -> List[str]:
    """The corners a group runs at: those every member with an IBIS end has, in IBIS order ([]: none in
    common); a group of simple models runs one, nominal."""
    each = _corners_of(project, names)
    return [c for c in S.IBIS_CORNERS if all(c in cs for cs in each.values())] if each else [S.NOMINAL]


def _refuse_no_corner(group: str, project: Project, names: Sequence[str]) -> None:
    if not group_corners(project, names):
        each = _corners_of(project, names)
        raise GroupBlocked(E.SI_CHANNEL_INVALID, f"the members of group {group} have no common corner: "
                           + "; ".join(f"{n} {', '.join(cs)}" for n, cs in each.items()),
                           "give their drivers the same corners (driver: corners:)")


def _corner_doubts(project: Project, members: Sequence[str], estimated: Sequence[str]) -> List[str]:
    """What keeps a pass back when a member lacks a corner another one has: that corner is not run. So does a
    neighbour only ``estimated`` without a corner that is run: its drive there may be stronger."""
    each, run = _corners_of(project, members), group_corners(project, members)
    every = [c for c in S.IBIS_CORNERS if any(c in cs for cs in each.values())]
    out = [f"{n} has only the corner {', '.join(cs)}, another member also {', '.join(lacks)}: the group ran "
           f"only at {', '.join(run)} (give their drivers the same corners)"
           for n, cs in each.items() if (lacks := [c for c in every if c not in cs])]
    return out + [f"{n} is estimated only at the corner {', '.join(cs)}, while the group also ran at "
                  f"{', '.join(lacks)} (give their drivers the same corners)"
                  for n, cs in _corners_of(project, [n for n in estimated if n not in members]).items()
                  if (lacks := [c for c in run if c in S.IBIS_CORNERS and c not in cs])]


def run_list(corners: Sequence[str], states: Sequence[str], chosen: Sequence[str],
             fixed: Optional[Sequence[Move]] = None, every_sign: bool = False) -> List[RunSpec]:
    """The transients of a group (module docstring, 3); none without an aggressor. ``every_sign``: every
    combination of the aggressors' directions, all rising and all falling first."""
    if not chosen:
        return []
    if fixed is None and every_sign:
        turns = list(itertools.product((RISE, FALL), repeat=len(chosen)))
        turns = [turns[0], turns[-1], *turns[1:-1]]
        words = {RISE: RISING, FALL: FALLING}
        edges = [(words[t[0]] if len(set(t)) == 1 else ", ".join(f"{n} {words[d]}"
                                                                 for n, d in zip(chosen, t)),
                  tuple(map(Move, chosen, t))) for t in turns]
    elif fixed is None:
        edges = [(RISING, tuple(Move(n, RISE) for n in chosen)),
                 (FALLING, tuple(Move(n, FALL) for n in chosen))]
    else:
        edges = [(FIXED, tuple(m for m in fixed if m.channel in chosen))]
    return [RunSpec(c, s, edge, moves) for c in corners for s in states for edge, moves in edges]


def _choose(g: _Group) -> None:
    """The channels to simulate, from the ranking: only confirmed ones, and only the listed ones when the
    project lists them. One the ranking did not find beside the victim is left out, with a warning."""
    found = list(dict.fromkeys(i.channel for i in g.ranking.items if i.state == X.SIMULATED))
    allowed = set(g.plan.usable) if g.plan.fixed is None else {m.channel for m in g.plan.fixed}
    wrong = [str(n) for n in found if n not in allowed]
    if wrong:
        raise RuntimeError(f"the ranking chose {', '.join(wrong)}, which may not be simulated")
    if g.plan.fixed is not None:
        for x in g.plan.pairs:                         # a pair is one: with one line comes the other
            if set(x.names) & set(found):
                found += [n for n in x.names if n not in found]
        g.warnings += [f"aggressor {m.channel} does not run beside the victim: it is not simulated"
                       for m in g.plan.fixed if m.channel not in found]
    for n in found:                                    # auto: a line with only some of its nets quiet
        _refuse_quiet(g.plan.config, "aggressor", g.plan.usable[n])
    g.chosen = found


# ---------------------------------------------------------------------------- solving

def _attempt(name: str, blocked: List[Dict[str, Any]], fn: Callable[[], Any]) -> Any:
    """``fn()``, or None with the group's error added to ``blocked``; a cancel and a missing mesher are the
    call's errors."""
    try:
        return fn()
    except GroupBlocked as b:
        entry = {"code": b.code, "message": b.text, "hint": b.hint}
    except S.ChannelBlocked as b:                      # an IBIS file not in the library: not judged
        entry = {"code": b.code, "message": f"not solved: {b.text}",
                 "hint": getattr(b, "hint", "") or S.HINTS[b.code]}
        if b.code == E.SI_IBIS_NOT_IN_LIBRARY:
            entry["verdict"] = SI.NOT_JUDGED
    except meshing.MesherUnavailable as e:
        raise ServiceError(E.MESHER_UNAVAILABLE, e.message, e.hint) from None
    except Cancelled:
        raise ServiceError(E.CANCELLED, f"SI crosstalk of {name} cancelled") from None
    except ServiceError as e:
        if e.code != E.SOLVE_TOO_LARGE:
            raise
        entry = e.to_dict()
    except (EngineError, ValueError, RuntimeError) as e:
        entry = {"code": E.SOLVE_FAILED, "message": f"{name}: {e}", "hint": S.HINTS[E.SOLVE_FAILED]}
    blocked.append({"name": name, **entry})
    return None


def _add_between(ctx: Context, g: _Group) -> None:
    """The lines between the victim and an aggressor that have a usable channel join the circuit, up to
    :data:`MAX_MEMBERS`: at 0 V instead they would hide most of that aggressor. They switch as the others with
    ``auto``; declared quiet, not in the project's list, or more than :data:`MAX_SIGNED` beside a pair, they
    are held."""
    channel_of = {n: name for name, p in g.plan.usable.items() for n in p.nets}
    quiet = set(g.plan.config.quiet_nets)
    while g.chosen:
        inside = [*g.chosen, *g.held]
        new: Dict[str, List[str]] = {}
        for aggressor, nets in _between(ctx, g.plan, inside).items():
            for name in (channel_of.get(n) for n in nets):
                if aggressor in g.chosen and name is not None and name not in inside:
                    new.setdefault(name, []).append(aggressor)
        room = g.plan.room - len(inside)
        if not new or room <= 0:
            break
        for name in list(new)[:room]:
            still = (g.plan.fixed is not None or quiet & set(g.plan.usable[name].nets)
                     or (g.plan.pair is not None and len(g.chosen) >= MAX_SIGNED))
            (g.held if still else g.chosen).append(name)
            g.added[name] = new[name]
    g.ranking = _restated(g.ranking, set(g.chosen))


def _estimated(ctx: Context, g: _Group, said: S.Said) -> _Group:
    g.estimate = {"group": g.plan.name, "extraction": _extraction_estimate(ctx, g.plan)}
    if said is not None:
        said(g.plan.name, dict(g.estimate, stage="extraction",
                               text=f"{g.plan.name}: extraction {g.estimate['extraction']['text']}"))
    return g


def _build_problems(ctx: Context, plan: S.ChannelPlan) -> List[S.ChannelBlocked]:
    """What keeps a member's circuit from being built, known from the project and the board."""
    no = _unbuildable(ctx, plan)
    return [*S.ibis_problems(ctx.board, ctx.project, ctx.project.si.channel(plan.name)),
            *([no] if no is not None else [])]


def _unbuildable(ctx: Context, plan: S.ChannelPlan) -> Optional[S.ChannelBlocked]:
    return S.unbuildable(ctx.board, ctx.project, plan, ctx.stackup, ctx.settings, ctx.window_mm, ctx.cache,
                         ctx.cancelled)


def _checked(ctx: Context, g: _Group) -> _Group:
    """Refuse a group whose circuit cannot be built for its victim or a listed aggressor, before the search
    for its neighbours, with everything missing at once (raises ``service.si.ChannelBlocked``, as the build
    does). With ``auto`` another channel is only said: the ranking may leave it out."""
    plan = g.plan
    lines = {line.name: line for line in plan.lines}
    lines.update((m.channel, plan.usable[m.channel]) for m in plan.fixed or ())
    found = [(name, b) for name, line in lines.items() for b in _build_problems(ctx, line)]
    if found:
        texts: Dict[str, List[str]] = {}
        for name, b in found:
            texts.setdefault(name, []).append(b.text)
        out = S.ChannelBlocked(min((b.code for _, b in found), key=S.PRIORITY.index),
                               "; ".join(f"channel {name}: {'; '.join(dict.fromkeys(t))}"
                                         for name, t in texts.items()))
        out.hint = " Also: ".join(dict.fromkeys(getattr(b, "hint", "") or S.HINTS[b.code] for _, b in found))
        raise out
    for name, line in plan.usable.items() if plan.fixed is None else ():
        no = _unbuildable(ctx, line)
        if no is not None:
            plan.warnings.append(f"channel {name}: {no.text}: the group is refused if the ranking chooses it")
            ctx.say(f"{plan.config.name}: {plan.warnings[-1]}")
    return g


def _ranked(ctx: Context, g: _Group) -> _Group:
    if ctx.progress is not None:
        ctx.progress(f"{g.plan.name}: ranking the neighbours")
    g.by_line = _rank(ctx, g.plan)
    g.ranking = _added_up(g.plan, g.by_line)
    outer = {ctx.board.layer_name(i) for i in ctx.board.outer_layer_ids()}
    g.stripline = any(st["to_mm"] > st["from_mm"] and not set(st["layers"]) <= outer
                      for line in g.plan.lines for leg in line.legs for st in S.walk_doc(leg.graph, leg.path))
    _choose(g)
    return g


def _prepared(ctx: Context, g: _Group, said: S.Said, corner: Optional[str] = None,
              one: bool = False) -> _Group:
    """``one``: only the runs at ``corner`` (None: typ, or nominal without an IBIS end)."""
    if g.chosen:
        _add_between(ctx, g)
    members = [*(x.name for x in g.plan.lines), *g.chosen, *g.held]
    if g.chosen:
        _refuse_no_corner(g.plan.name, ctx.project, members)
        estimated = [i.channel for i in g.ranking.items if i.channel is not None and i.state != X.QUIET]
        g.doubts = _corner_doubts(ctx.project, members, estimated)
    corners = group_corners(ctx.project, members)
    if one:
        corner = corner or ("typ" if "typ" in corners else corners[0])
        if corner not in corners:
            raise ServiceError(E.INVALID_INPUT, f"group {g.plan.name} has no corner {corner!r}",
                               f"give one of {', '.join(corners)}")
        corners = [corner]
    g.specs = run_list(corners, g.plan.config.victim_states, g.chosen, g.plan.fixed,
                       every_sign=g.plan.pair is not None)
    if not g.specs:                                    # nothing to simulate: said by the document
        return g
    if ctx.progress is not None:
        ctx.progress(f"{g.plan.name}: building the circuit of the victim and {', '.join(g.chosen)}")
    drives = {i.channel: i.drive for i in g.ranking.items if i.channel is not None}
    g.prepared = _prepare(ctx, g.plan, g.chosen, g.held, g.specs, drives)
    if g.prepared.engine is not None:
        g.prepared.pads_vias_v, g.prepared.inside_v = _pads_vias(g.plan, g.by_line, g.chosen,
                                                                       g.prepared.engine)
    g.estimate = dict(g.estimate, transient=g.prepared.transient, run_count=len(g.specs),
                      extraction=g.prepared.extraction or g.estimate["extraction"])
    if said is not None:
        said(g.plan.name, dict(g.estimate, stage="transient",
                               text=f"{g.plan.name}: {g.prepared.transient['text']}"))
    return g


def _run_doc(plan: GroupPlan, spec: RunSpec, r: RunResult) -> Dict[str, Any]:
    """A run as the document gives it, its noise measured at the victim's ends."""
    ends = []
    for p in plan.probes:
        level_v = p.of(r.levels_v)
        n = _measure(r.times_s, p.of(r.voltages_v), level_v)
        ends.append({"probe": p.name, "end": p.end,
                     **({"signal": p.signal, "held": p.held(spec.victim_state)} if p.signal else {}),
                     "level_v": level_v, "peak_above_v": n.peak_above_v, "t_above_s": n.t_above_s,
                     "peak_below_v": n.peak_below_v, "t_below_s": n.t_below_s,
                     "end_offset_v": n.end_offset_v, "ended": n.ended})
    return {"corner": spec.corner, "victim_state": spec.victim_state, "aggressor_edge": spec.aggressor_edge,
            "label": spec.label, "moves": [dataclasses.asdict(m) for m in spec.moves], "step_s": r.step_s,
            "step_error_v": r.step_error_v, "merge_error_v": r.merge_error_v, "ends": ends}


def _solved(ctx: Context, g: _Group, confirm_large: bool) -> _Group:
    """Every run of the group, or none: a group with a run missing is not judged on the others."""
    if g.prepared is None:                             # no aggressor to simulate
        return g
    done: Dict[RunSpec, Tuple[Dict[str, Any], SiCornerWaves]] = {}
    for k, spec in enumerate(g.prepared.order or g.specs):
        S.check_cancel(ctx.cancelled, f"SI crosstalk of {g.plan.name}")
        if ctx.progress is not None:
            ctx.progress(f"{g.plan.name}: transient {k + 1} of {len(g.specs)} ({spec.label})")
        r = _solve_run(ctx, g.plan, g.prepared, spec, g.first, confirm_large)
        g.first = g.first or r
        done[spec] = _run_doc(g.plan, spec, r), SiCornerWaves(spec.label, r.step_s, r.times_s,
                                                              {p.name: p.of(r.voltages_v)
                                                               for p in g.plan.probes})
        g.warnings += [f"{spec.label}: {w}" for w in r.warnings]
    for spec in g.specs:                               # in the run list's order, whatever was solved first
        g.runs.append(done[spec][0])
        g.waves.append(done[spec][1])
    return g


def _with_pairs_still(ctx: Context, g: _Group, confirm_large: bool) -> _Group:
    """The runs whose fails need both lines of a user's pair to move the same way (with ``auto``) again, with
    these lines held, P low and N high: a fail that stays is another aggressor's. None in any other case, nor
    when no other aggressor moves."""
    repeats: Dict[RunSpec, List[int]] = {}
    found = {} if not g.runs else X.runs_to_repeat(_judged(g, False, False), g.prepared.thresholds,
                                                   g.plan.config.limits.noise_peak_v)
    for i, pairs in found.items():
        spec, level = g.specs[i], {}
        for x in pairs:
            level.update({x["p"]: X.LOW, x["n"]: X.HIGH})
        moving = [m for m in spec.moves if m.channel not in level]
        if moving:
            words = {RISE: RISING, FALL: FALLING}
            edge = ", ".join([*(f"{m.channel} {words[m.direction]}" for m in moving),
                              *(f"{x['name']} held still" for x in pairs)])
            moves = tuple(Move(m.channel, level.get(m.channel, m.direction), m.delay_s) for m in spec.moves)
            repeats.setdefault(RunSpec(spec.corner, spec.victim_state, edge, moves), []).append(i)
    for k, (spec, runs) in enumerate(repeats.items()):
        S.check_cancel(ctx.cancelled, f"SI crosstalk of {g.plan.name}")
        if ctx.progress is not None:
            ctx.progress(f"{g.plan.name}: a fail again without the pair, transient {k + 1} of {len(repeats)} "
                         f"({spec.label})")
        r = _solve_run(ctx, g.plan, g.prepared, spec, g.first, confirm_large)
        g.still.append({**_run_doc(g.plan, spec, r), "repeats": runs})
        g.warnings += [f"{spec.label}: {w}" for w in r.warnings]
    return g


# ---------------------------------------------------------------------------- the calls

def _open(project, group, session: Session, quick: bool, super_quick: bool, target_pct: Optional[float],
          find_only: bool = False):
    """The project, its board and the groups asked for, planned: (path, project, board, names, plans, blocked,
    warnings). Every channel is planned: a neighbour's channel gives its net's drive."""
    S.check_level(quick, super_quick, target_pct)
    path, proj, board, _, plans, lost, warnings = S.load_channels(project, None, session)
    _refuse_target(proj, quick, super_quick, target_pct)
    names = group_names(proj, group, path.name)
    by_name, by_lost = {p.name: p for p in plans}, {b["name"]: b for b in lost}
    ready: List[GroupPlan] = []
    blocked: List[Dict[str, Any]] = []
    configs = {g.name: g for g in proj.si.crosstalk}
    for n in names:
        plan = _attempt(n, blocked, lambda n=n: plan_group(board, proj, configs[n], by_name, by_lost,
                                                             find_only))
        if plan is not None:
            ready.append(plan)
    return path, proj, board, names, ready, blocked, warnings


def _context(proj: Project, board, where: str, quick: bool, super_quick: bool, target_pct, workers,
             progress=None, cancelled=None) -> Context:
    return Context(board, proj, S.project_stackup(board, proj, where),
                   S.project_settings(proj, quick, super_quick, target_pct), default_cache(),
                   S.resolve_workers(workers)[0], progress, cancelled)


def _raise_none_left(where: str, blocked: Sequence[Mapping[str, Any]]) -> None:
    """The error when no group is left, with each group's message; nothing when all are just not judged."""
    if all(b.get("verdict") == SI.NOT_JUDGED for b in blocked):
        return
    first = next(b for b in blocked if b.get("verdict") != SI.NOT_JUDGED)
    text = " ".join(f"{b['name']}: {b['message']}." for b in blocked)
    raise ServiceError(first["code"], f"{where}: crosstalk group(s) not solved. {text}",
                       " Also: ".join(dict.fromkeys(b["hint"] for b in blocked)))


def crosstalk_estimate(project, group: Union[str, Sequence[str], None] = None, *,
                       workers: Optional[int] = None, session: Optional[Session] = None, quick: bool = False,
                       super_quick: bool = False, target_pct: Optional[float] = None) -> Dict[str, Any]:
    """What ranking and extracting each group would cost, with the same checks as :func:`solve_crosstalk`; a
    blocked group is listed with its error. The transients are known only once a group is built: a solve gives
    their estimate before running any."""
    session = session or Session()
    path, proj, board, names, plans, blocked, _ = _open(project, group, session, quick, super_quick,
                                                        target_pct)
    out = []
    if plans:
        ctx = _context(proj, board, path.name, quick, super_quick, target_pct, workers)
        for p in plans:
            g = _attempt(p.name, blocked, lambda p=p: _estimated(ctx, _Group(p), None))
            ctx.forget()
            if g is not None:
                out.append(g.estimate)
    if not out:
        _raise_none_left(path.name, blocked)
    out += [{"group": b["name"], "error": SI.blocked_doc(b)["error"]} for b in blocked]
    out.sort(key=lambda e: names.index(e["group"]))
    n, policy = S.resolve_workers(workers)
    return C.jsonable({"kind": "si_crosstalk_estimate", "groups": out, "workers": n,
                       "workers_policy": policy})


def solve_crosstalk(project, group: Union[str, Sequence[str], None] = None, *, find_only: bool = False,
                    confirm_large: bool = False, quick: bool = False, super_quick: bool = False,
                    workers: Optional[int] = None, progress: S.Progress = None, cancelled: S.Cancel = None,
                    out_dir=None, said: S.Said = None, session: Optional[Session] = None,
                    held: Optional[S.SiHeld] = None, target_pct: Optional[float] = None) -> Dict[str, Any]:
    """The crosstalk of the project's groups (``group``: a name, several, or None for every one), as
    ``coppernicus si crosstalk --json`` prints it (module docstring; ``kind`` "si_crosstalk"). Written into
    ``out_dir`` (default: this session's folder): ``<project>_si_crosstalk.json`` and, per solved group,
    ``<project>_<group>_si_crosstalk_waves.csv`` and ``.png``. ``find_only``: rank the neighbours, simulate
    nothing. ``said(group, estimate)`` hears the extraction's estimate (``stage`` "extraction") and the
    transients' (``stage`` "transient"). ``held`` receives each solved group's waves (one per run), threshold
    lines and driver levels, by group name, and the victim's path on the board (``walks``, also each simulated
    line's by its channel's name). The other options as ``service.si.solve_si``'s; ``target_pct``
    only takes 0, the full level whatever the project sets."""
    t0 = time.perf_counter()
    session = session or Session()
    path, proj, board, names, plans, blocked, load_warn = _open(project, group, session, quick, super_quick,
                                                               target_pct, find_only)
    if not plans:
        _raise_none_left(path.name, blocked)
    ctx = _context(proj, board, path.name, quick, super_quick, target_pct, workers, progress, cancelled)
    folder = S.out_folder(Path(out_dir) if out_dir else session.out_dir() / "si")

    def each(groups: Sequence[_Group], step: Callable[[_Group], _Group]) -> List[_Group]:
        kept = []
        for g in groups:
            S.check_cancel(cancelled, f"SI crosstalk of {g.plan.name}")
            if _attempt(g.plan.name, blocked, lambda g=g: step(g)) is not None:
                kept.append(g)
        return kept
    with session.solving():
        def ranked(g: _Group) -> _Group:
            try:
                return _ranked(ctx, _estimated(ctx, g if find_only else _checked(ctx, g), said))
            finally:
                if len(plans) > 1:                     # not the walks of every group at once
                    ctx.forget()
        groups = each([_Group(p) for p in plans], ranked)
        if not find_only:
            groups = each(groups, lambda g: _prepared(ctx, g, said))
            big = [g for g in groups if g.prepared is not None and S.too_large(g.estimate)]
            if big and not confirm_large:
                raise ServiceError(E.SOLVE_TOO_LARGE, f"{path.name}: SI crosstalk of {big[0].plan.name}: "
                                   f"{big[0].prepared.transient['text']}", S.TOO_LARGE_HINT)
            groups = each(groups, lambda g: _solved(ctx, g, confirm_large))
            if not super_quick:                        # nothing fails at that level
                groups = each(groups, lambda g: _with_pairs_still(ctx, g, confirm_large))
        S.check_cancel(cancelled, "SI crosstalk")
    if not groups:
        _raise_none_left(path.name, blocked)
    stem = safe_file_name(path.stem)
    bases, file_warn = _file_names([g.name for g in proj.si.crosstalk])
    docs = []
    try:
        for g in groups:
            docs.append(_group_document(g, folder / f"{stem}_{bases[g.plan.name]}_si_crosstalk_waves.csv",
                                        super_quick, find_only))
    except OSError as e:
        raise S.write_error(folder, e) from None
    if held is not None:
        taken = {c.name for c in proj.si.crosstalk}
        for g, d in zip(groups, docs):
            held.walks[g.plan.name] = _victim_walks(g.plan)
            for n in (*g.chosen, *g.held):
                if n not in taken:                     # a group's name stands for its victim
                    held.walks.setdefault(n, _walks(g.plan.usable[n]))
            if g.prepared is not None:
                held.waves[g.plan.name] = list(g.waves)
                held.thresholds[g.plan.name] = {pin: {"VIL": t["vinl_v"], "VIH": t["vinh_v"]}
                                                for pin, t in d["thresholds"].items()}
                held.levels[g.plan.name] = g.prepared.levels_v
        held.out_dir = folder
    doc = X.crosstalk_document(
        docs, blocked, names, project=path.name if proj.path is not None else "",
        board=proj.board_path().name, find_only=find_only, assumptions=[*ASSUMPTIONS,
                                                                       *ctx.stackup.assumptions],
        warnings=[*load_warn, *(f"stackup: {w}" for w in ctx.stackup.warnings), *S.pi_copper_warning(proj),
                  *(file_warn[g.plan.name] for g in groups if g.plan.name in file_warn)],
        versions={"coppernicus": coppernicus.__version__, "extractor": EXTRACTOR_VERSION},
        estimate={"groups": [g.estimate for g in groups]},
        stats={"total_s": time.perf_counter() - t0, "groups_count": len(groups)})
    S.stamp_level(doc, proj, quick, super_quick, sections=doc["groups"], target_pct=target_pct)
    doc = meshing.stamp(doc, xsection.MESHER)
    summary = folder / f"{stem}_si_crosstalk.json"
    doc["summary_file"] = summary.resolve().as_posix()
    text = json.dumps(C.jsonable(doc), indent=1, ensure_ascii=False, allow_nan=False)
    try:
        summary.write_text(text, encoding="utf-8")
    except OSError as e:
        raise S.write_error(folder, e) from None
    return json.loads(text)


def export_group_spice(project, group: str, path=None, *, corner: Optional[str] = None,
                       confirm_large: bool = False, out_dir=None, workers: Optional[int] = None,
                       progress: S.Progress = None, cancelled: S.Cancel = None,
                       session: Optional[Session] = None, target_pct: Optional[float] = None
                       ) -> Dict[str, Any]:
    """The ngspice netlist of a group's coupled circuit, as ``service.si.si_export_spice`` with ``group``
    returns it: the group solved at ``corner`` (default: ``typ``, or ``nominal`` without an IBIS end) as
    :func:`solve_crosstalk` does, at the full level, then the run with the largest noise towards the threshold
    at a receiver written (``run``), at its accepted step."""
    from coppernicus.engine.si.spice_export import SpiceExportError, export_spice
    t0 = time.perf_counter()
    session = session or Session()
    if path is not None:
        S.check_spice_suffix(path)
    file, proj, board, _, plans, blocked, load_warn = _open(project, group, session, False, False, target_pct)
    if not plans:
        _raise_none_left(file.name, blocked)
    ctx = _context(proj, board, file.name, False, False, target_pct, workers, progress, cancelled)
    g = _Group(plans[0])

    def attempt(step: Callable[[], Any]) -> Any:
        S.check_cancel(cancelled, f"SI crosstalk of {group}")
        out = _attempt(group, blocked, step)
        if out is None:                                # a model that is not in the library is an error here
            b = blocked[-1]
            raise ServiceError(b["code"], f"{file.name}: {group}: {b['message']}", b["hint"])
        return out
    with session.solving():
        attempt(lambda: _checked(ctx, g))
        attempt(lambda: _ranked(ctx, g))
        attempt(lambda: _prepared(ctx, g, None, corner, one=True))
        if g.prepared is None:
            raise ServiceError(E.INVALID_INPUT, f"{file.name}: group {group}: {X.NOTHING_SIMULATED}",
                               "export one channel (channel)")
        if S.too_large(g.estimate) and not confirm_large:
            raise ServiceError(E.SOLVE_TOO_LARGE, f"{file.name}: SI crosstalk of {group}: "
                               f"{g.prepared.transient['text']}", S.TOO_LARGE_HINT)
        attempt(lambda: _solved(ctx, g, confirm_large))
        k = max(range(len(g.specs)), key=lambda i: _towards(g.runs[i]))
        spec, run, corner = g.specs[k], g.runs[k], g.specs[k].corner
        built = attempt(lambda: _circuit(ctx, g.prepared, spec))
    stop_s = g.prepared.engine.stop_s
    notes = [f"group {group}, {spec.label}, of {file.name}: the run with the largest noise at a receiver, "
             f"written at its accepted step {run['step_s']:.6g} s to the window's end {stop_s:.6g} s",
             *ASSUMPTIONS, *ctx.stackup.assumptions, *g.plan.assumptions,
             *g.ranking.assumptions, *g.prepared.assumptions]
    warnings = [*load_warn, *(f"stackup: {w}" for w in ctx.stackup.warnings), *S.pi_copper_warning(proj),
                *g.plan.warnings, *_group_doubts(g), *g.prepared.warnings, *g.warnings]
    try:
        net = export_spice(built.circuit, step_s=run["step_s"], stop_s=stop_s,
                           title=f"crosstalk group {group}, {spec.label} ({file.name})",
                           assumptions=list(dict.fromkeys(S.ascii_text(x) for x in notes)),
                           warnings=list(dict.fromkeys(S.ascii_text(x) for x in warnings)))
    except SpiceExportError as e:
        raise ServiceError(E.SOLVE_FAILED, f"{file.name}: group {group} cannot be exported: {e}",
                           S.HINTS[E.SOLVE_FAILED]) from None
    bases, _ = _file_names([c.name for c in proj.si.crosstalk])
    out = S.spice_path(path, Path(out_dir) if out_dir else session.out_dir() / "si",
                       safe_file_name(file.stem), f"{bases[group]}_crosstalk", corner)
    data = net.text.encode("ascii")
    try:
        out.write_bytes(data)
    except OSError as e:
        raise S.write_error(out.parent, e) from None
    swing_v = g.prepared.levels_v[1] - g.prepared.levels_v[0]
    return C.jsonable({
        "kind": "si_export", "project": file.name, "group": group, "channel": g.plan.config.victim,
        "corner": corner, "run": spec.label, "netlist_file": out.resolve().as_posix(),
        "size_bytes": len(data), "step_s": net.step_s, "stop_s": net.stop_s,
        "probes": {pin: f"v({net.node_names[node]})" for pins in built.probes.values()
                   for pin, node in pins.items()},
        "accuracy": {"timestep_err_v": run["step_error_v"],
                     "timestep_err_pct_of_swing": 100.0 * run["step_error_v"] / swing_v},
        "assumptions": list(net.assumptions), "warnings": list(net.warnings),
        "versions": {"coppernicus": coppernicus.__version__, "extractor": EXTRACTOR_VERSION},
        "stats": {"total_s": time.perf_counter() - t0}})


def _towards(run: Mapping[str, Any]) -> float:
    """A run's largest peak towards the threshold at a receiver (V)."""
    return max(X.towards_v(e, run) for e in run["ends"] if e["end"] == "far")


def _file_names(names: Sequence[str]) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Each group's part of its file names, over all the project's groups (so a run of one names them as a run
    of all does), and a warning for each one renamed because another group's is the same."""
    bases, _ = S.file_bases("", names, set())
    return bases, {n: f"group {n}: its files are named {b}, as another group's name gives the same file name"
                   for n, b in bases.items() if b != safe_name(n)}


def _aggressor_doc(g: _Group, item: Any) -> Dict[str, Any]:
    """A ranked net for the document: why it is not simulated, or what the simulation says of it."""
    p, reason, more = g.prepared, "", {}
    if item.state == X.NO_CHANNEL and item.net in g.plan.why_not:
        reason = f"not simulated: {g.plan.why_not[item.net]}"
    elif item.channel in g.held:
        reason = f"held in the simulation: it runs between the victim and {', '.join(g.added[item.channel])}"
        reason += "" if item.state == X.QUIET else "; its own noise is added as an estimate"
    elif item.state == X.LEFT_OUT and g.plan.fixed is not None:
        reason = "not simulated: not in the group's list"
    elif item.state == X.SIMULATED and p is not None:
        if item.channel in g.added:
            reason = f"added: it runs between the victim and {', '.join(g.added[item.channel])}"
        if p.hidden.get(item.channel):
            more["hidden_by"] = list(p.hidden[item.channel])
            reason = "; ".join(x for x in (reason, f"behind {', '.join(more['hidden_by'])}, which is not "
                                           "coupled there: its whole estimate counts as an error") if x)
        if p.coupling_errors is not None:
            near, far, sure = p.coupling_errors.get(item.net, (None, None, False))
            more.update(coupling_next_error_v=near, coupling_fext_error_v=far, coupling_error_reliable=sure)
    return {**X.aggressor_doc(item, g.plan.config.max_aggressors, reason), **more}


def _group_doubts(g: _Group) -> List[str]:
    """What the simulation may miss: any of it holds a pass back."""
    if g.prepared is None:
        return []
    out = [*g.prepared.doubts, *g.doubts]
    out += [f"net {i.net} is held by the channels {' and '.join(g.plan.contested[i.net])}: which of them "
            "drives it is not known (name one in the group's aggressors)" for i in g.ranking.items
            if i.net in g.plan.contested and (i.state != X.QUIET or i.channel in g.held)]
    if g.ranking.unsure:
        out.append(f"the ranking of the neighbours: {g.ranking.unsure}")
    bare = [leg for line in g.plan.lines for leg in line.legs if leg.path.track_length_mm <= S.EPS_MM]
    if bare:
        out.append(f"{len(bare)} leg(s) of the victim have no track: what couples to their pads and vias is "
                   "not known")
    out += dict.fromkeys(g.plan.no_circuit[i.net] for i in g.ranking.items
                         if i.net in g.plan.no_circuit and i.state != X.QUIET)
    if g.ranking.unseen_assumed:
        out.append("the bound on the copper not looked at rests on an assumed drive (confirm other_nets)")
    listed = {i.net for i in g.ranking.items}
    out += [f"{n}: in the simulation, but not found by the ranking"
            for n in g.prepared.coupling_errors or () if n not in listed]
    return out


def _walks(plan: S.ChannelPlan) -> Dict[int, List[Dict[str, Any]]]:
    """A channel's legs on the board (``service.si.walk_doc``) by leg index, each step with its ``path`` and
    placed along the first route that holds the leg: the distance the sections' ``start_mm`` count."""
    out: Dict[int, List[Dict[str, Any]]] = {}
    legs = {leg.index: leg for leg in plan.legs}
    for route in plan.routes:
        at = 0.0
        for i in route.legs:
            if i not in out:
                out[i] = [{**st, "path": i, "from_mm": st["from_mm"] + at, "to_mm": st["to_mm"] + at}
                          for st in S.walk_doc(legs[i].graph, legs[i].path)]
            at += legs[i].path.track_length_mm
    return out


def _victim_walks(plan: GroupPlan) -> Dict[int, List[Dict[str, Any]]]:
    """The victim's :func:`_walks`; a pair's N after its P, numbered as the sections' ``path``."""
    out = _walks(plan.victim)
    if plan.pair is not None:
        shift = _first_leg_of_n(plan)
        out.update({i + shift: [{**st, "path": i + shift} for st in steps]
                    for i, steps in _walks(plan.pair.n).items()})
    return out


def _victim_doc(plan: GroupPlan) -> Dict[str, Any]:
    """The victim: a channel; or a pair, with its two lines, the first of N's ``path`` numbers and the parts
    across it. A pair's ``driver`` and ``receivers`` are the probes, the lines' and their differences."""
    if plan.pair is None:
        v = plan.victim
        return {"name": v.name, "kind": "channel", "nets": list(v.nets), "driver": v.driver,
                "receivers": list(v.receivers)}
    x = plan.pair
    return {"name": x.name, "kind": "pair", "nets": [*x.p.nets, *x.n.nets],
            "driver": f"{x.p.driver} - {x.n.driver}", "receivers": plan.judged,
            "p": x.p.name, "n": x.n.name, "first_path_of_n": _first_leg_of_n(plan),
            "across_parts": [a.doc() for a in x.across]}


def report_walk(walks: Mapping[int, Sequence[Mapping[str, Any]]]) -> List[Mapping[str, Any]]:
    """The first route of ``SiHeld.walks[group]`` as one list, for ``report.write_si_crosstalk_report``."""
    out: List[Mapping[str, Any]] = []
    for steps in walks.values():
        if steps and (not out or abs(steps[0]["from_mm"] - out[-1]["to_mm"]) <= 1e-6):
            out += steps
    return out


def _judged(g: _Group, super_quick: bool, find_only: bool) -> Dict[str, Any]:
    """The group's document, without its files."""
    plan, cfg, ranking = g.plan, g.plan.config, g.ranking
    aggressors = [_aggressor_doc(g, i) for i in ranking.items]
    doubts = _group_doubts(g)
    thresholds = {} if g.prepared is None else g.prepared.thresholds
    assumptions = [*plan.assumptions, *ranking.assumptions]
    if g.specs:
        corners = list(dict.fromkeys(s.corner for s in g.specs))
        states = " and ".join(dict.fromkeys(s.victim_state for s in g.specs))
        assumptions += [
            f"runs: corner {', '.join(corners)}, the same for every member; the victim held {states}",
            *(PAIR_ASSUMPTIONS if plan.pair else []),
            "The aggressors start together at their drivers; other delays can be worse." if plan.fixed is None
            else "The aggressors switch only as the project lists them; other directions and delays can be "
                 "worse.", *g.prepared.assumptions]
    return X.group_doc(
        name=plan.name, victim=_victim_doc(plan),
        aggressors=aggressors, max_aggressors=cfg.max_aggressors, left_out_total_v=ranking.left_out_total_v,
        unseen_bound_v=ranking.unseen_bound_v, runs=g.runs, thresholds=thresholds,
        sections=[] if g.prepared is None else g.prepared.sections, limit_v=cfg.limits.noise_peak_v,
        stripline=g.stripline, largest_swing_v=plan.largest_swing_v,
        pads_vias_v=None if g.prepared is None else g.prepared.pads_vias_v,
        inside_v=None if g.prepared is None else g.prepared.inside_v,
        super_quick=super_quick, find_only=find_only, assumptions=assumptions, doubts=doubts,
        pairs_apart=[
            {"name": x.name, "p": x.p, "n": x.n} for x in plan.apart if {x.p, x.n} <= set(g.chosen)],
        runs_pair_still=g.still,
        added_lines=[{"channel": n, "nets": list(plan.usable[n].nets), "switches": n in g.chosen,
                      "beside": list(beside)} for n, beside in g.added.items()],
        warnings=[*plan.warnings, *(w for line in plan.lines for w in line.warnings), *ranking.warnings,
                  *([] if g.prepared is None else g.prepared.warnings), *g.warnings])


def _group_document(g: _Group, csv_path: Path, super_quick: bool, find_only: bool) -> Dict[str, Any]:
    """The group's document, its waveform files written."""
    doc = _judged(g, super_quick, find_only)
    if g.waves:
        X.write_crosstalk_wave_csv(g.runs, g.waves, csv_path,
                                   SI.SUPER_QUICK_DISCLAIMER if super_quick else None)
        png = X.write_crosstalk_png(g.runs, g.waves, doc["thresholds"], csv_path.with_suffix(".png"),
                                    title=g.plan.name)
        doc.update(waveform_csv=csv_path.resolve().as_posix(), waveform_png=png.resolve().as_posix())
    return doc
