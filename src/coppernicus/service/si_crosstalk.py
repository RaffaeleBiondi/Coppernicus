"""Crosstalk (0.7.0): the noise the neighbours of a held line put on it, over :mod:`coppernicus.service.si`.

A group of the project (``si: crosstalk:``) names a victim channel and its aggressors, a list or ``auto``.
Per group:

1. The members. The victim, and a listed aggressor, must be confirmed (driver, receivers, parts, reference
   nets) and have models: otherwise the group is blocked, naming what is missing. With ``auto`` a channel
   that is not confirmed is never simulated: its nets are ranked as nets without a channel, with the reason.
2. The ranking of every neighbour (:mod:`coppernicus.engine.si.crosstalk`). ``find_only`` stops here.
   A line between the victim and an aggressor joins the circuit too (:func:`_add_between`), at most
   :data:`MAX_MEMBERS` lines in all; an aggressor still behind a line that is not in it counts with its whole
   estimate as an error.
3. The runs (:func:`run_list`): every IBIS corner, the same one for all members, x the victim held low and
   high x the chosen aggressors all rising and all falling, starting together; or exactly the directions and
   delays the project lists.
4. The coupled circuit of each corner and its estimate. Over this machine's memory or the run budget's steps
   the call is refused before any transient (``solve_too_large``) unless ``confirm_large``.
5. The transients, measured at the victim's ends and judged (:mod:`coppernicus.crosstalk_results`).

A blocked or failed group never loses the others. A cancel is the call's error and writes no file: the files
are written once every group is done. The 5 % accuracy target is refused: its error is stated for a single
line's impedance, not for a coupling.

The engine is reached only through the functions under "the engine's side" (they return plain dataclasses of
this module), so everything else is tested without it.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

import coppernicus
from coppernicus import crosstalk_results as X
from coppernicus import signal_integrity as SI
from coppernicus.engine import Cancelled, EngineError
from coppernicus.engine.meshing import session as meshing
from coppernicus.engine.si import xsection
from coppernicus.engine.si.coupled import coupling
from coppernicus.engine.si.crosstalk import (
    AggressorRanking,
    Drive,
    Stretch,
    coupled_lengths,
    fext_peak_v,
    next_peak_v,
    outside_sections,
    rank_aggressors,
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
from coppernicus.service.errors import ServiceError
from coppernicus.service.session import Session

AUTO = "auto"
RISE, FALL = "rise", "fall"
RISING, FALLING, FIXED = "rising", "falling", "fixed"      # a run's aggressor_edge

#: The lines in one circuit, the victim included: at most 7 aggressors, and lines between them.
MAX_MEMBERS = 8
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


# ---------------------------------------------------------------------------- the plan of a group

@dataclass(frozen=True)
class Move:
    """What one aggressor does in a run: its ``direction`` ("rise" or "fall") and when it starts."""
    channel: str
    direction: str
    delay_s: float = 0.0


@dataclass(frozen=True)
class RunSpec:
    """One transient: the members' ``corner``, the level the victim is held at ("low", "high") and what each
    aggressor does. ``aggressor_edge``: "rising", "falling", or "fixed" (the project's list)."""
    corner: str
    victim_state: str
    aggressor_edge: str
    moves: Tuple[Move, ...]

    @property
    def label(self) -> str:
        return f"{self.corner}, victim {self.victim_state}, aggressors {self.aggressor_edge}"


@dataclass
class GroupPlan:
    """A group ready to be ranked. ``usable``: the channels that may be simulated as aggressors, by name;
    ``fixed``: the project's list, None for ``auto``; ``why_not``: net -> why its channel cannot be used;
    ``no_circuit``: net -> why the channel that drives it cannot be simulated at all: next to the victim, it
    holds a pass back."""
    config: Any                                # project.SiCrosstalk
    victim: S.ChannelPlan
    usable: Dict[str, S.ChannelPlan]
    fixed: Optional[Tuple[Move, ...]] = None
    why_not: Dict[str, str] = field(default_factory=dict)
    no_circuit: Dict[str, str] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    largest_swing_v: Optional[float] = None    # of every net that may switch, set by the ranking

    @property
    def name(self) -> str:
        return self.config.name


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
    ``held``: the lines in the circuit that do not; ``added``: line -> the aggressors it runs before."""
    plan: GroupPlan
    ranking: Optional[AggressorRanking] = None
    chosen: List[str] = field(default_factory=list)
    held: List[str] = field(default_factory=list)
    added: Dict[str, List[str]] = field(default_factory=dict)
    specs: List[RunSpec] = field(default_factory=list)
    prepared: Optional[PreparedGroup] = None
    estimate: Dict[str, Any] = field(default_factory=dict)
    stripline: Optional[bool] = None           # the victim has a track on an inner layer
    runs: List[Dict[str, Any]] = field(default_factory=list)
    waves: List[SiCornerWaves] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------- the engine's side

Context = G.Context


@dataclass
class _Circuits:
    """What the runs of a group share: the prepared channels in the order they were coupled, the coupling, the
    window, the estimate's steps and the circuits already built (by run)."""
    channels: Dict[str, S.PreparedChannel]
    coupled: G.Coupled
    stop_s: float
    steps: int = 0
    built: Dict[RunSpec, Any] = field(default_factory=dict)

    def members(self, spec: RunSpec) -> List[G.Member]:
        """What every channel does in ``spec``: the first is the victim; one without a move is held low."""
        moves = {m.channel: m for m in spec.moves}
        out = []
        for k, (name, r) in enumerate(self.channels.items()):
            m = moves.get(name)
            drive = spec.victim_state if k == 0 else m.direction if m is not None else "low"
            out.append(G.Member(r, drive, 0.0 if m is None else m.delay_s))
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
    known = [plan.victim, *(plan.usable[m.channel] for m in plan.fixed or ())]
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


def _rank_legs(plan: GroupPlan) -> List[Any]:
    """The victim's legs the ranking takes, in its order."""
    return [leg for leg in plan.victim.legs if leg.path.track_length_mm > S.EPS_MM]


def _rank(ctx: Context, plan: GroupPlan) -> AggressorRanking:
    """Every neighbour of the victim, strongest first; ``simulated``: at most ``max_aggressors`` of
    ``plan.usable``, or the project's list. With ``auto`` a channel whose driver cannot be read (its IBIS
    file) leaves ``usable`` and is ranked as a net without a channel. A section's ``path``: a leg."""
    def drive(name: str) -> Drive:
        try:
            swing_v, rise_s, source = S.channel_drive(ctx.board, ctx.project, ctx.project.si.channel(name))
        except S.ChannelBlocked as b:
            b.text = f"channel {name}: {b.text}"
            raise
        return Drive(swing_v, rise_s, source, False)
    victim = drive(plan.victim.name)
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
    legs = _rank_legs(plan)
    if not legs:
        raise S.ChannelBlocked(E.SI_CHANNEL_BLOCKED, f"channel {plan.victim.name} has no track to rank along")
    at = {leg.index: k for k, leg in enumerate(legs)}
    other = plan.config.other_nets
    others = (None if other is None or not other.confirmed
              else Drive(other.swing_v, other.edge_10_90_s / 0.8, "other_nets of the group", False))
    plan.largest_swing_v = max(d.swing_v for d in (others or victim, *drives.values()))
    ranking = rank_aggressors(
        [ctx.cutter(leg.graph, leg.path, plan.victim.references).over(()) for leg in legs], victim,
        channels={n: name for name, p in plan.usable.items() for n in p.nets}, drives=drives,
        other_nets=others,
        quiet_nets=plan.config.quiet_nets, max_aggressors=min(plan.config.max_aggressors, MAX_MEMBERS - 1),
        victim_nets=plan.victim.nets,
        routes=[r for r in ([at[i] for i in x.legs if i in at] for x in plan.victim.routes) if r],
        settings=ctx.settings, window_mm=ctx.window_mm, cache=ctx.cache, workers=ctx.workers,
        progress=S.batch_lines(ctx.progress, plan.name), cancelled=ctx.cancelled)
    ranking = dataclasses.replace(ranking, items=tuple(dataclasses.replace(i, sections=tuple(
        x if x.path is None else x._replace(path=legs[x.path].index) for x in i.sections))
        for i in ranking.items))
    return ranking if plan.fixed is None else _restated(ranking, listed)


def _between(ctx: Context, plan: GroupPlan, names: Sequence[str]) -> Dict[str, Tuple[str, ...]]:
    """Aggressor -> the nets between it and the victim that are not in ``names``' circuit, on the planned
    lines; nothing is solved."""
    plans = {plan.victim.name: plan.victim, **{n: plan.usable[n] for n in names}}
    geometry = G.side_by_side(ctx, {n: (p, G.planned_lines(p)) for n, p in plans.items()})
    found = {n: G.lines_between(geometry, plan.victim.name, n) for n in names}
    return {n: nets for n, nets in found.items() if nets}


def _coupling_errors(coupled: G.Coupled, victim: str, drives: Mapping[str, Drive]
                     ) -> Dict[str, Tuple[Optional[float], Optional[float], bool]]:
    """Net of a member -> the errors of its near-end and far-end noise (V, matched ends) from its coupled
    sections' Kb and Kf errors, and whether they are bounds. The victim's paths add up."""
    lines: Dict[Tuple[str, str], Dict[int, List[Stretch]]] = {}
    sure: Dict[Tuple[str, str], bool] = {}
    for s, m in zip(coupled.geometry.sections, coupled.matrices):
        spans, nets = {x.member: x for x in s.spans}, s.net_of
        if victim not in spans:
            continue
        v = spans[victim]
        for name in spans:
            if name == victim:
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


def _pads_vias(plan: GroupPlan, ranking: AggressorRanking, engine: _Circuits
               ) -> Tuple[Optional[float], Optional[float]]:
    """(the noise at an open receiver of what no coupled section holds: at pads and vias, at steep tracks and
    over the victim's branches; that of what the sections hold), in V, by the ranking's estimates. A coupled
    stretch on a line that is on none of the ranking's legs counts as not held: more, never less. (None, None)
    when the ranking cannot say: then nothing passes."""
    if ranking.trace is None:
        return None, None
    legs = _rank_legs(plan)
    at = {x.index: _place(x, legs) for x in G.built_lines(engine.channels[plan.victim.name])}
    held = {net: [(at[i][0], at[i][1] + a, at[i][1] + b) for i, a, b in mine if at.get(i) is not None]
            for net, mine in coupled_lengths(engine.coupled.geometry).items()}
    out = outside_sections(ranking, {a.net: held.get(a.net, []) for a in ranking.items
                                     if a.state == X.SIMULATED})
    return out.open_end_v, out.inside_v


def _prepare(ctx: Context, plan: GroupPlan, chosen: Sequence[str], held: Sequence[str],
             specs: Sequence[RunSpec], drives: Mapping[str, Drive]) -> PreparedGroup:
    """The victim, the chosen aggressors and the lines held between them extracted, coupled and built into one
    circuit per run (the first one now, for the estimate); raises ``service.si.ChannelBlocked`` for a group
    that cannot be built. ``drives``: each member's, for the coupling's error."""
    project, victim = _with_steps(ctx.project), plan.victim.name

    def each(step: Callable[[str], Any]) -> Dict[str, Any]:
        out = {}
        for name in (victim, *chosen, *held):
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
    ctx.say(f"{plan.name}: walking {', '.join((victim, *chosen, *held))}")
    plans = each(lambda n: G.with_built_legs(ctx, plan.victim if n == victim else plan.usable[n]))
    coupled = G.couple(ctx, plan.name, {n: (p, G.leg_lines(p)) for n, p in plans.items()})
    channels: Dict[str, S.PreparedChannel] = each(extracted)
    ctx.forget()
    doubts, hidden = list(coupled.doubts), {}
    for name in chosen:
        nets = G.lines_between(coupled.geometry, victim, name)
        if nets:                                   # a member's net too: it is not coupled where it is between
            hidden[name] = nets
    doubts += [f"channel {n}: the parts across it and its pair's other line are not in the circuit"
               for n, r in channels.items() if r.plan.across_parts]
    corners = list(dict.fromkeys(s.corner for s in specs))
    corners.sort(key=lambda c: min(G.view(r, c).t_r_s for r in channels.values()))      # stable
    order = sorted(specs, key=lambda s: corners.index(s.corner))
    engine = _Circuits(channels, coupled, 0.0)
    engine.stop_s = max(G.window_s(engine.members(s)) for s in specs)
    members = engine.members(order[0])
    built = engine.built[order[0]] = G.build(ctx, coupled, members, corners[0])
    transient = G.transient_estimate(built, G.start_step_s(ctx, built, members, corners[0]), engine.stop_s,
                                     len(specs))
    engine.steps = transient["steps"]
    first = G.view(channels[victim], corners[0])
    return PreparedGroup(
        thresholds={c: dict(G.view(channels[victim], c).thresholds) for c in corners}, transient=transient,
        levels_v=(first.v_low_v, first.v_high_v), order=order, hidden=hidden, doubts=doubts,
        coupling_errors=_coupling_errors(coupled, victim, drives),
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
    x: _Circuits = prepared.engine
    return x.built.get(spec) or G.build(ctx, x.coupled, x.members(spec), spec.corner)


def _solve_run(ctx: Context, prepared: PreparedGroup, spec: RunSpec, first: Optional[RunResult],
               confirm_large: bool) -> RunResult:
    """One transient, at the step ``first`` accepted when there is one; its step is judged on the victim's
    receivers. While the noise at one of them has not ended, it is solved again over a window twice as long,
    :data:`MAX_DOUBLINGS` times at most and only within the default run budget, whatever was confirmed: the
    confirmed estimate is the first window's. The later runs keep the longer window."""
    x: _Circuits = prepared.engine
    members, built = x.members(spec), _circuit(ctx, prepared, spec)
    victim = members[0].channel.plan

    def solved(stop_s: float, confirmed: bool) -> Tuple[Any, Dict[str, Any], Dict[str, float], bool]:
        acc = G.run(ctx, spec.label, built, members, spec.corner, stop_s=stop_s,
                    first=None if first is None else first.accepted, steps=x.steps, confirm_large=confirmed,
                    quiet_probes=[built.probes[victim.name][p] for p in victim.receivers])
        v = G.waves(built, acc, victim.name, [victim.driver, *victim.receivers])
        levels = {p: float(w[0]) for p, w in v.items()}
        return acc, v, levels, all(_measure(acc.result.times_s, v[p], levels[p]).ended
                                   for p in victim.receivers)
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
    def left(items) -> float:
        return math.fsum(i.peak_v + i.error_v for i in items if i.state in (X.LEFT_OUT, X.NO_CHANNEL))
    items = tuple(dataclasses.replace(i, state=X.SIMULATED if i.channel in simulated else X.LEFT_OUT)
                  if i.state in (X.SIMULATED, X.LEFT_OUT) else i for i in ranking.items)
    beyond = max(0.0, ranking.left_out_total_v - left(ranking.items))
    return dataclasses.replace(ranking, items=items, left_out_total_v=left(items) + beyond)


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
                           "add one: a name, its victim (a channel) and aggressors: auto")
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


def _capacitors(plan: S.ChannelPlan) -> str:
    """Why a line cannot be solved for a capacitor in series with it, or nothing."""
    refs = [p.ref for p in plan.parts if p.capacitance_f is not None]
    return f"series capacitor {', '.join(refs)}: such a line is not simulated yet" if refs else ""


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


def plan_group(project: Project, config: Any, plans: Mapping[str, S.ChannelPlan],
               blocked: Mapping[str, Mapping[str, Any]], find_only: bool = False) -> GroupPlan:
    """The members of a group (module docstring, 1); raises :class:`GroupBlocked`, naming the member.
    ``find_only``: a victim or listed aggressor that cannot be simulated is let through."""
    def member(role: str, name: str) -> S.ChannelPlan:
        if project.si.pair(name) is not None:
            raise GroupBlocked(E.SI_CHANNEL_INVALID, f"{role} {name} is a differential pair: crosstalk with "
                               "a pair is not solved yet", "name a channel")
        why = _unusable(project, name, blocked)
        if why is not None:
            raise GroupBlocked(why[0], f"{role} {name}: {why[1]}", why[2])
        cannot = _capacitors(plans[name])
        if cannot and not find_only:
            raise GroupBlocked(E.SI_CHANNEL_BLOCKED, f"{role} {name}: {cannot}", CAPACITOR_HINT)
        return plans[name]
    victim = member("victim", config.victim)
    own = set(victim.nets)
    _refuse_quiet(config, "victim", victim)
    fixed = None
    if config.aggressors != AUTO:
        fixed = tuple(Move(a.channel, a.direction, float(a.delay_s)) for a in config.aggressors)
        for m in fixed:
            listed = member("aggressor", m.channel)
            _refuse_quiet(config, "aggressor", listed)
            shared = sorted(own & set(listed.nets))
            if shared:
                raise GroupBlocked(E.SI_CHANNEL_INVALID, f"aggressor {m.channel}: its net {shared[0]} is the "
                                   "victim's own", "list only other lines")
    out = GroupPlan(config, victim, {}, fixed)
    named = {m.channel for m in fixed or ()}
    taken: Dict[str, str] = {}
    for ch in project.si.channels:
        if ch.name == config.victim:
            continue
        nets = plans[ch.name].nets if ch.name in plans else list(ch.nets)
        why = _unusable(project, ch.name, blocked)
        if why is not None:
            for n in nets:
                out.why_not.setdefault(n, f"channel {ch.name}: {why[1]}")
            out.warnings.append(f"channel {ch.name} cannot be an aggressor: {why[1]}")
        elif ch.name not in named and _capacitors(plans[ch.name]):
            text = f"channel {ch.name}: {_capacitors(plans[ch.name])}"
            for n in nets:
                out.why_not.setdefault(n, text)
                out.no_circuit.setdefault(n, text)
            out.warnings.append(f"{text}, not an aggressor")
        elif own & set(nets):
            out.warnings.append(f"channel {ch.name} shares net {sorted(own & set(nets))[0]} with the victim: "
                                "not an aggressor")
        elif any(n in taken for n in nets):
            n = next(n for n in nets if n in taken)
            out.warnings.append(f"channels {taken[n]} and {ch.name} both hold net {n}: only {taken[n]} is "
                                "used")
        else:
            out.usable[ch.name] = plans[ch.name]
            taken.update(dict.fromkeys(nets, ch.name))
    if fixed is not None and len(fixed) > MAX_MEMBERS - 1:
        raise GroupBlocked(E.SI_CHANNEL_INVALID, f"{len(fixed)} aggressors: at most {MAX_MEMBERS - 1} are "
                           "simulated together", "list fewer, or make two groups")
    if fixed is None and config.max_aggressors > MAX_MEMBERS - 1:
        out.warnings.append(f"max_aggressors {config.max_aggressors}: at most {MAX_MEMBERS - 1} are "
                            "simulated together; the others are left out")
    if fixed is not None:
        lost = [m.channel for m in fixed if m.channel not in out.usable]
        if lost:
            raise GroupBlocked(E.SI_CHANNEL_INVALID, f"aggressor {lost[0]}: another channel holds one of its "
                               "nets", "keep one channel per net")
    if config.other_nets is not None and not config.other_nets.confirmed:
        out.warnings.append("other_nets is not confirmed, so it is not used: the drive of the nets without a "
                            "channel is assumed")
    return out


def group_corners(project: Project, names: Sequence[str]) -> List[str]:
    """The corners a group runs at: every corner a member with an IBIS end runs at, in IBIS order; a group of
    simple models runs one, nominal."""
    asked = set()
    for ch in (project.si.channel(n) for n in names):
        if S.uses_ibis(ch):
            asked |= set(ch.driver.corners) if ch.driver.model else set(S.IBIS_CORNERS)
    return [c for c in S.IBIS_CORNERS if c in asked] or [S.NOMINAL]


def run_list(corners: Sequence[str], states: Sequence[str], chosen: Sequence[str],
             fixed: Optional[Sequence[Move]] = None) -> List[RunSpec]:
    """The transients of a group (module docstring, 3); none without an aggressor."""
    if not chosen:
        return []
    if fixed is None:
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
    ``auto``; declared quiet, or not in the project's list, they are held."""
    channel_of = {n: name for name, p in g.plan.usable.items() for n in p.nets}
    quiet = set(g.plan.config.quiet_nets)
    while g.chosen:
        inside = [*g.chosen, *g.held]
        new: Dict[str, List[str]] = {}
        for aggressor, nets in _between(ctx, g.plan, inside).items():
            for name in (channel_of.get(n) for n in nets):
                if aggressor in g.chosen and name is not None and name not in inside:
                    new.setdefault(name, []).append(aggressor)
        room = MAX_MEMBERS - 1 - len(inside)
        if not new or room <= 0:
            break
        for name in list(new)[:room]:
            still = g.plan.fixed is not None or quiet & set(g.plan.usable[name].nets)
            (g.held if still else g.chosen).append(name)
            g.added[name] = new[name]
    g.ranking = _restated(g.ranking, set(g.chosen))


def _estimated(ctx: Context, g: _Group, said: S.Said) -> _Group:
    g.estimate = {"group": g.plan.name, "extraction": _extraction_estimate(ctx, g.plan)}
    if said is not None:
        said(g.plan.name, dict(g.estimate, stage="extraction",
                               text=f"{g.plan.name}: extraction {g.estimate['extraction']['text']}"))
    return g


def _ranked(ctx: Context, g: _Group) -> _Group:
    if ctx.progress is not None:
        ctx.progress(f"{g.plan.name}: ranking the neighbours")
    g.ranking = _rank(ctx, g.plan)
    outer = {ctx.board.layer_name(i) for i in ctx.board.outer_layer_ids()}
    g.stripline = any(st["to_mm"] > st["from_mm"] and not set(st["layers"]) <= outer
                      for leg in g.plan.victim.legs for st in S.walk_doc(leg.graph, leg.path))
    _choose(g)
    return g


def _prepared(ctx: Context, g: _Group, said: S.Said, corner: Optional[str] = None,
              one: bool = False) -> _Group:
    """``one``: only the runs at ``corner`` (None: typ, or nominal without an IBIS end)."""
    if g.chosen:
        _add_between(ctx, g)
    corners = group_corners(ctx.project, [g.plan.victim.name, *g.chosen, *g.held])
    if one:
        corner = corner or ("typ" if "typ" in corners else corners[0])
        if corner not in corners:
            raise ServiceError(E.INVALID_INPUT, f"group {g.plan.name} has no corner {corner!r}",
                               f"give one of {', '.join(corners)}")
        corners = [corner]
    g.specs = run_list(corners, g.plan.config.victim_states, g.chosen, g.plan.fixed)
    if not g.specs:                                    # nothing to simulate: said by the document
        return g
    if ctx.progress is not None:
        ctx.progress(f"{g.plan.name}: building the circuit of the victim and {', '.join(g.chosen)}")
    drives = {i.channel: i.drive for i in g.ranking.items if i.channel is not None}
    g.prepared = _prepare(ctx, g.plan, g.chosen, g.held, g.specs, drives)
    if g.prepared.engine is not None:
        g.prepared.pads_vias_v, g.prepared.inside_v = _pads_vias(g.plan, g.ranking, g.prepared.engine)
    g.estimate = dict(g.estimate, transient=g.prepared.transient, run_count=len(g.specs),
                      extraction=g.prepared.extraction or g.estimate["extraction"])
    if said is not None:
        said(g.plan.name, dict(g.estimate, stage="transient",
                               text=f"{g.plan.name}: {g.prepared.transient['text']}"))
    return g


def _run_doc(plan: GroupPlan, spec: RunSpec, r: RunResult) -> Dict[str, Any]:
    """A run as the document gives it, its noise measured at the victim's ends."""
    ends = []
    for pin in [plan.victim.driver, *plan.victim.receivers]:
        n = _measure(r.times_s, r.voltages_v[pin], r.levels_v[pin])
        ends.append({"probe": pin, "end": "near" if pin == plan.victim.driver else "far",
                     "level_v": r.levels_v[pin], "peak_above_v": n.peak_above_v, "t_above_s": n.t_above_s,
                     "peak_below_v": n.peak_below_v, "t_below_s": n.t_below_s,
                     "end_offset_v": n.end_offset_v, "ended": n.ended})
    return {"corner": spec.corner, "victim_state": spec.victim_state, "aggressor_edge": spec.aggressor_edge,
            "label": spec.label, "moves": [dataclasses.asdict(m) for m in spec.moves], "step_s": r.step_s,
            "step_error_v": r.step_error_v, "merge_error_v": r.merge_error_v, "ends": ends}


def _solved(ctx: Context, g: _Group, confirm_large: bool) -> _Group:
    """Every run of the group, or none: a group with a run missing is not judged on the others."""
    if g.prepared is None:                             # no aggressor to simulate
        return g
    first: Optional[RunResult] = None
    done: Dict[RunSpec, Tuple[Dict[str, Any], SiCornerWaves]] = {}
    for k, spec in enumerate(g.prepared.order or g.specs):
        S.check_cancel(ctx.cancelled, f"SI crosstalk of {g.plan.name}")
        if ctx.progress is not None:
            ctx.progress(f"{g.plan.name}: transient {k + 1} of {len(g.specs)} ({spec.label})")
        r = _solve_run(ctx, g.prepared, spec, first, confirm_large)
        first = first or r
        pins = [g.plan.victim.driver, *g.plan.victim.receivers]
        done[spec] = _run_doc(g.plan, spec, r), SiCornerWaves(spec.label, r.step_s, r.times_s,
                                                              {p: r.voltages_v[p] for p in pins})
        g.warnings += [f"{spec.label}: {w}" for w in r.warnings]
    for spec in g.specs:                               # in the run list's order, whatever was solved first
        g.runs.append(done[spec][0])
        g.waves.append(done[spec][1])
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
        plan = _attempt(n, blocked, lambda n=n: plan_group(proj, configs[n], by_name, by_lost, find_only))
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
                return _ranked(ctx, _estimated(ctx, g, said))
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
            held.walks[g.plan.name] = _walks(g.plan.victim)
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
             *ASSUMPTIONS, *ctx.stackup.assumptions, *g.ranking.assumptions, *g.prepared.assumptions]
    warnings = [*load_warn, *(f"stackup: {w}" for w in ctx.stackup.warnings), *S.pi_copper_warning(proj),
                *g.plan.warnings, *g.prepared.doubts, *g.prepared.warnings, *g.warnings]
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
        "kind": "si_export", "project": file.name, "group": group, "channel": g.plan.victim.name,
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
    key = "peak_above_v" if run["victim_state"] == X.LOW else "peak_below_v"
    return max(e[key] for e in run["ends"] if e["end"] == "far")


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
    out = list(g.prepared.doubts)
    if g.ranking.unsure:
        out.append(f"the ranking of the neighbours: {g.ranking.unsure}")
    bare = [leg for leg in g.plan.victim.legs if leg.path.track_length_mm <= S.EPS_MM]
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


def report_walk(walks: Mapping[int, Sequence[Mapping[str, Any]]]) -> List[Mapping[str, Any]]:
    """The first route of ``SiHeld.walks[group]`` as one list, for ``report.write_si_crosstalk_report``."""
    out: List[Mapping[str, Any]] = []
    for steps in walks.values():
        if steps and (not out or abs(steps[0]["from_mm"] - out[-1]["to_mm"]) <= 1e-6):
            out += steps
    return out


def _group_document(g: _Group, csv_path: Path, super_quick: bool, find_only: bool) -> Dict[str, Any]:
    """The group's document, its waveform files written."""
    plan, cfg, ranking = g.plan, g.plan.config, g.ranking
    aggressors = [_aggressor_doc(g, i) for i in ranking.items]
    doubts = _group_doubts(g)
    thresholds = {} if g.prepared is None else g.prepared.thresholds
    assumptions = list(ranking.assumptions)
    if g.specs:
        corners = list(dict.fromkeys(s.corner for s in g.specs))
        states = " and ".join(dict.fromkeys(s.victim_state for s in g.specs))
        assumptions += [
            f"runs: corner {', '.join(corners)}, the same for every member; the victim held {states}",
            "The aggressors start together at their drivers; other delays can be worse." if plan.fixed is None
            else "The aggressors switch only as the project lists them; other directions and delays can be "
                 "worse.", *g.prepared.assumptions]
    doc = X.group_doc(
        name=plan.name, victim={"name": plan.victim.name, "kind": "channel", "nets": list(plan.victim.nets),
                                "driver": plan.victim.driver, "receivers": list(plan.victim.receivers)},
        aggressors=aggressors, max_aggressors=cfg.max_aggressors, left_out_total_v=ranking.left_out_total_v,
        unseen_bound_v=ranking.unseen_bound_v, runs=g.runs, thresholds=thresholds,
        sections=[] if g.prepared is None else g.prepared.sections, limit_v=cfg.limits.noise_peak_v,
        stripline=g.stripline, largest_swing_v=plan.largest_swing_v,
        pads_vias_v=None if g.prepared is None else g.prepared.pads_vias_v,
        inside_v=None if g.prepared is None else g.prepared.inside_v,
        super_quick=super_quick, find_only=find_only, assumptions=assumptions, doubts=doubts,
        added_lines=[{"channel": n, "nets": list(plan.usable[n].nets), "switches": n in g.chosen,
                      "beside": list(beside)} for n, beside in g.added.items()],
        warnings=[*plan.warnings, *plan.victim.warnings, *ranking.warnings,
                  *([] if g.prepared is None else g.prepared.warnings), *g.warnings])
    if g.waves:
        X.write_crosstalk_wave_csv(g.runs, g.waves, csv_path,
                                   SI.SUPER_QUICK_DISCLAIMER if super_quick else None)
        png = X.write_crosstalk_png(g.runs, g.waves, doc["thresholds"], csv_path.with_suffix(".png"),
                                    title=plan.name)
        doc.update(waveform_csv=csv_path.resolve().as_posix(), waveform_png=png.resolve().as_posix())
    return doc
