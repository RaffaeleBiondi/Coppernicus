"""SI service, several channels in one circuit (0.7.0): the step the crosstalk (``si_crosstalk``) and the
differential pair (``si_pair``) services share, over :mod:`coppernicus.service.si`.

1. :func:`couple`: where the members' own lines run side by side (``engine.si.coupled``) and the matrices of
   every such section. Its ``doubts`` say, in words, what may hide coupling or make an error no bound: with
   one of them nothing passes.
2. :func:`build`: one circuit of all the members at a corner, each with its own drive
   (``service.si.drive_ends``).
3. :func:`transient_estimate`, then :func:`run`: an accepted transient, a later one at the first one's step.
   :func:`waves` reads a member's pins from it.

A member's paths are :class:`Line`: ``engine.si.build_group`` takes the matrices of a section to the path of
the builder's own inputs that has the span's number, so a group that is built must be coupled on
:func:`built_lines`; :func:`build` refuses any other. A coupling that is only looked at (no circuit) can use
:func:`planned_lines`. On a line without branches the two are the same paths with the same numbers.

Nothing here judges. The engine's errors pass through; a group that cannot be built raises
``service.si.ChannelBlocked``, a run over its budget ``ServiceError`` ``solve_too_large``."""

from __future__ import annotations

import dataclasses
import math
import weakref
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from coppernicus.engine.si.sections import PathCutter
from coppernicus.engine.si.walk_store import WalkStore
from coppernicus.project import Project
from coppernicus.service import errors as E
from coppernicus.service import si as S
from coppernicus.service.errors import ServiceError


@dataclass(frozen=True)
class Context:
    """What the engine's calls take: the board, the project and the run's options."""
    board: Any
    project: Project
    stackup: Any
    settings: Any
    cache: Any
    workers: int
    progress: S.Progress = None
    cancelled: S.Cancel = None
    #: the walks of the lines looked at, by line and reference nets (:meth:`cutter`)
    walks: Dict[tuple, PathCutter] = field(default_factory=dict, compare=False, repr=False)
    #: the last search for lines side by side: what it was asked, and its geometry (:meth:`searched`)
    last_search: List[tuple] = field(default_factory=list, compare=False, repr=False)

    @cached_property
    def store(self) -> Optional[WalkStore]:
        """The walks of earlier runs, beside the extraction cache: this run's own store (it takes the board's
        content once)."""
        return WalkStore.beside(self.cache)

    def cutter(self, graph: Any, path: Any, references: Any) -> PathCutter:
        """The walk of a line, made once: finding what lies between the lines, coupling them and extracting
        them take the same one. :meth:`forget` frees them."""
        key = self._key(graph, path, references)
        if key not in self.walks:
            self.walks[key] = PathCutter(self.board, graph, path, references, self.stackup,
                                         cancelled=self.cancelled, store=self.store)
        return self.walks[key]

    def take(self, graph: Any, path: Any, references: Any) -> PathCutter:
        """:meth:`cutter`, no longer kept here."""
        out = self.cutter(graph, path, references)
        del self.walks[self._key(graph, path, references)]
        return out

    @staticmethod
    def _key(graph: Any, path: Any, references: Any) -> tuple:
        return id(graph), id(path), repr(references)

    def forget(self) -> None:
        self.walks.clear()
        self.last_search.clear()

    def searched(self, cutters: Mapping[str, Sequence[PathCutter]]) -> Any:
        """``engine.si.coupled.coupled_geometry`` of the members' walks. The last one is kept, as found: the
        search for the lines in between and the coupling ask the same. Only for the same walks (the objects:
        a walk stands for its board, stackup, path and reference nets), in the same order, at the same
        window."""
        from coppernicus.engine.si.coupled import coupled_geometry
        asked = self.window_mm, tuple((n, tuple(map(weakref.ref, cs))) for n, cs in cutters.items())
        if not (self.last_search and self.last_search[0][0] == asked):
            self.last_search[:] = [(asked, coupled_geometry(cutters, window_mm=self.window_mm,
                                                            cancelled=self.cancelled))]
        return self.last_search[0][1]

    @property
    def window_mm(self) -> Optional[float]:
        return self.project.si.options.window_mm

    def say(self, text: str) -> None:
        if self.progress is not None:
            self.progress(text)


class Line(NamedTuple):
    """One path of a member: its number (``MemberSpan.path``), its net's graph and the path on it."""
    index: int
    graph: Any
    path: Any


class Member(NamedTuple):
    """One channel of a circuit: prepared, and what its driver does (``service.si.DRIVES``)."""
    channel: S.PreparedChannel
    drive: str = "own"
    delay_s: float = 0.0

    @property
    def name(self) -> str:
        return self.channel.plan.name


@dataclass(frozen=True, eq=False)
class Coupled:
    """The coupled sections of a group and their matrices, one each. ``geometry``: the engine's, a span's
    ``path`` being its :class:`Line`'s number. ``doubts``: what may hide coupling (every issue and warning of
    the geometry) and the sections whose errors are no bound; none may be left out of a verdict."""
    geometry: Any
    matrices: Tuple[Any, ...]
    doubts: Tuple[str, ...] = ()


# ---------------------------------------------------------------------------- the lines

def built_lines(r: S.PreparedChannel) -> List[Line]:
    """The paths the circuit is built from (the channel's inputs: its main paths and their arms)."""
    return [Line(p.index, p.graph, p.path) for p in r.extracted[2].paths
            if p.path.track_length_mm > S.EPS_MM]


def with_built_legs(ctx: Context, plan: S.ChannelPlan) -> S.ChannelPlan:
    """The plan with the paths the circuit is built from as its legs, each with its own number: known from the
    walks alone, before anything is extracted (:func:`leg_lines`). ``routes`` go: they number the plan's own
    legs. Raises ``service.si.ChannelBlocked`` when no circuit can be built from the channel."""
    from coppernicus.engine.si import build as B
    from coppernicus.engine.si.extract import extract_channel

    def own(graph: Any, path: Any) -> Tuple[Any, Any]:         # the plan's own leg, whose walk may be there
        return next(((leg.graph, leg.path) for leg in plan.legs if leg.net == graph.net and leg.path == path
                     and all(leg.graph.nodes[n] == graph.nodes[n] for n in path.nodes)), (graph, path))

    def walked(graph: Any, path: Any) -> Any:
        graph, path = own(graph, path)
        return extract_channel(ctx.board, graph, path, plan.references, ctx.stackup, window_mm=ctx.window_mm,
                               settings=ctx.settings, cache=ctx.cache, cancelled=ctx.cancelled, stretches=(),
                               cutter=ctx.cutter(graph, path, plan.references))
    inputs = B.channel_inputs(ctx.board, ctx.project.si.channel(plan.name), ctx.stackup,
                              settings=ctx.settings, cache=ctx.cache, window_mm=ctx.window_mm,
                              cancelled=ctx.cancelled,
                              across_parts=[p.ref for p in plan.across_parts], extract=walked)
    if inputs.blocked:
        raise S.ChannelBlocked(E.SI_CHANNEL_BLOCKED,
                               "cannot be built: " + "; ".join(i.message for i in inputs.issues))
    return dataclasses.replace(plan, routes=[],
                               legs=[S.leg_of(p.index, *own(p.graph, p.path)) for p in inputs.paths])


def leg_lines(plan: S.ChannelPlan) -> List[Line]:
    """The legs with a track, each with its leg's number (:func:`with_built_legs`)."""
    return [Line(leg.index, leg.graph, leg.path) for leg in plan.legs if leg.path.track_length_mm > S.EPS_MM]


def prepare(ctx: Context, plan: S.ChannelPlan, coupled: Coupled, project: Optional[Project] = None
            ) -> S.PreparedChannel:
    """``service.si.prepare_channel`` of a member coupled on ``plan``'s legs (:func:`with_built_legs`): only
    what no coupled section holds is extracted. Its walks are given up. ``project``: with the channel's
    stimulus of the run (None: the context's)."""
    from coppernicus.engine.si.group_lines import covered_of
    covered = {leg.index: covered_of(coupled.geometry, coupled.matrices, plan.name, leg.index)
               for leg in plan.legs}
    cutters = {x.index: ctx.take(x.graph, x.path, plan.references) for x in leg_lines(plan)}
    return S.prepare_channel(ctx.board, project or ctx.project, plan, ctx.stackup, ctx.settings,
                             ctx.window_mm, ctx.cache, ctx.workers, ctx.progress, ctx.cancelled,
                             lambda _, e: ctx.say(e["text"]) if e["stage"] == "extraction" else None,
                             hooks=S.RunHooks(cutters=cutters, covered=covered))


def planned_lines(plan: S.ChannelPlan) -> List[Line]:
    """The legs with a track, numbered in order: for a coupling that is not built into a circuit."""
    legs = [leg for leg in plan.legs if leg.path.track_length_mm > S.EPS_MM]
    return [Line(k, leg.graph, leg.path) for k, leg in enumerate(legs)]


def side_by_side(ctx: Context, members: Mapping[str, Tuple[S.ChannelPlan, Sequence[Line]]]) -> Any:
    """Where the first member's lines run beside the others' (``engine.si.coupled.CoupledGeometry``, a span's
    ``path`` being its line's number); nothing is solved. ``members``: channel -> its plan (the reference
    nets) and its lines."""
    cutters = {n: [ctx.cutter(x.graph, x.path, plan.references) for x in lines]
               for n, (plan, lines) in members.items()}
    return _numbered(ctx.searched(cutters),
                     {n: [x.index for x in lines] for n, (_, lines) in members.items()})


def couple(ctx: Context, name: str, members: Mapping[str, Tuple[S.ChannelPlan, Sequence[Line]]],
           victims: Sequence[str] = ()) -> Coupled:
    """:func:`side_by_side`, and the matrices of each section, at the settings' level through the cache.
    ``name``: the group's, for the progress; ``victims``: the lines whose neighbours the caller counts with
    :func:`lines_between` (none: the first)."""
    from coppernicus.engine.si.coupled import section_matrices
    first = next(iter(members))
    ctx.say(f"{name}: where the lines run side by side")
    geometry = side_by_side(ctx, members)
    matrices = section_matrices(geometry.sections, ctx.settings, cache=ctx.cache, workers=ctx.workers,
                                progress=S.batch_lines(ctx.progress, f"{name}: coupled lines"),
                                cancelled=ctx.cancelled)
    return Coupled(geometry, tuple(matrices), _doubts(victims or [first], geometry, matrices))


def lines_between(geometry: Any, first: str, other: str) -> Tuple[str, ...]:
    """The nets between two members in any of their sections: held at 0 V in the cuts, they hide most of the
    coupling. One can be a member's elsewhere, not coupled there."""
    return tuple(dict.fromkeys(b.net for s in geometry.sections for b in s.between
                               if {first, other} == set(b.members)))


def _numbered(g: Any, numbers: Mapping[str, Sequence[int]]) -> Any:
    """The geometry with each span's place in the lists given to it replaced by its line's own number."""
    if all(list(n) == list(range(len(n))) for n in numbers.values()):
        return g
    sections = tuple(dataclasses.replace(s, spans=tuple(
        x._replace(path=numbers[x.member][x.path]) for x in s.spans)) for s in g.sections)
    lengths = []
    for m, mine in zip(g.members, g.track_lengths_mm):
        at = dict(zip(numbers[m], mine))
        lengths.append(tuple(at.get(k, 0.0) for k in range(max(at, default=-1) + 1)))
    turns = tuple(t._replace(at=tuple(x._replace(path=numbers[x.member][x.path]) for x in t.at))
                  for t in g.turns)
    return dataclasses.replace(g, sections=sections, track_lengths_mm=tuple(lengths), turns=turns)


def _doubts(victims: Sequence[str], geometry: Any, matrices: Sequence[Any]) -> Tuple[str, ...]:
    """What may be missing or wrong in the coupling. Not a net between one of ``victims`` and another member:
    that member then counts with its whole estimate (:func:`lines_between`)."""
    counted = tuple(f"net {b.net} lies between {' and '.join(b.members)} over "
                    for s in geometry.sections for b in s.between
                    if len(set(victims) & set(b.members)) == 1)
    out = [f"coupling that may be missing: {t}" for t in (*geometry.issues, *geometry.warnings)
           if not t.startswith(counted)]
    unsure = [(s, m) for s, m in zip(geometry.sections, matrices) if m.error_reliable is not True]
    if unsure:
        open_, why = [s for s, _ in unsure], dict.fromkeys(m.reason for _, m in unsure if m.reason)
        beside = dict.fromkeys(x.member for s in open_ for x in s.spans if x.member not in victims)
        mm = math.fsum(s.length_mm for s in open_)
        out.append(f"the coupling's error is not a bound on {len(open_)} of {len(geometry.sections)} coupled "
                   f"section(s), {mm:.4g} mm beside {', '.join(beside) or ' and '.join(victims)}"
                   + (f" ({'; '.join(why)})" if why else ""))
    return tuple(out)


# ---------------------------------------------------------------------------- the circuit

def _check_paths(geometry: Any, members: Sequence[Member]) -> None:
    """Every span on a path of its member's circuit: the number, the net and the length."""
    paths = {m.name: {p.index: p for p in m.channel.extracted[2].paths} for m in members}
    if tuple(paths) != tuple(geometry.members):
        raise RuntimeError(f"the lines of {', '.join(geometry.members)} were coupled, not those of "
                           f"{', '.join(paths)}")
    for s in geometry.sections:
        for x in s.spans:
            p = paths[x.member].get(x.path)
            net = s.net_of.get(x.member)
            if p is None or p.net != net or x.end_mm > p.path.track_length_mm + 1e-6:
                raise RuntimeError(f"coupled section {s.index}: {x.member}, path {x.path} (net {net}, "
                                   f"{x.start_mm:.4f} to {x.end_mm:.4f} mm) is not a path of its circuit")


def build(ctx: Context, coupled: Coupled, members: Sequence[Member], corner: str, *,
          across_parts: Sequence[Any] = ()) -> Any:
    """The circuit (``engine.si.build_group.BuiltGroup``) of the members at ``corner``, in the order they were
    coupled. Its waveform budget is the smallest of the members'. ``across_parts``: as ``build_group``'s."""
    from coppernicus.engine.si.build_group import GroupMember, build_group
    _check_paths(coupled.geometry, members)
    built = build_group(
        [GroupMember(m.name, m.channel.extracted[2],
                     S.drive_ends(m.channel, corner, m.drive, delay_s=m.delay_s)[0]) for m in members],
        coupled.geometry, coupled.matrices, across_parts=across_parts,
        copper_temp_c=ctx.project.si_copper_temp_c()[0], eps=error_pct(members) / 100.0)
    if built.circuit is None:
        raise S.ChannelBlocked(E.SI_CHANNEL_BLOCKED,
                               "cannot be built: " + "; ".join(i.message for i in built.issues))
    return built


def view(r: S.PreparedChannel, corner: str) -> S.PreparedChannel:
    """The channel at ``corner`` (``service.si.at_corner``)."""
    return S.at_corner(r, corner)


def error_pct(members: Sequence[Member]) -> float:
    return min(m.channel.waveform_error_pct_of_swing for m in members)


def swing_v(members: Sequence[Member], corner: str) -> float:
    """The largest swing of the members that switch, else of any."""
    moving = [m for m in members if m.drive not in ("low", "high")] or members
    return max(v.v_high_v - v.v_low_v for v in (view(m.channel, corner) for m in moving))


def merge_error_v(built: Any, members: Sequence[Member], corner: str) -> float:
    """What joining and lumping short coupled sections can change a voltage by (V): the builder's bound, a
    share of the swing, at the largest swing that switches. The step's error does not hold it."""
    return built.merge_bound_pct_of_swing / 100.0 * swing_v(members, corner)


# ---------------------------------------------------------------------------- the transient

def start_step_s(ctx: Context, built: Any, members: Sequence[Member], corner: str) -> float:
    from coppernicus.engine.si import solve as so
    edge = min(view(m.channel, corner).t_r_s for m in members)
    return so.start_step(built.circuit, edge, ctx.project.si.options.timestep_factor).h0_s


def window_s(members: Sequence[Member]) -> float:
    """The run's length: the longest of the members' own windows, after the latest start."""
    return max(m.channel.window_stop_s for m in members) + max(m.delay_s for m in members)


def transient_estimate(built: Any, h0_s: float, stop_s: float, runs: int) -> Dict[str, Any]:
    """The cost of ``runs`` transients (the first a pair, the later ones at its step), keys as ``si
    solve``'s, with ``text``. Halvings add more."""
    from coppernicus.engine.si import solve as so
    per_step = S.SECONDS_PER_STEP + S.SECONDS_PER_STEP_PER_ELEMENT * len(built.circuit.elements)
    run_ = so.first_pair_estimate(built.circuit, h0_s, stop_s)
    later = (runs - 1) * int(math.ceil(stop_s / h0_s - 1e-9))
    machine = S.machine_memory_bytes()
    out = {"start_step_s": h0_s, "stop_s": stop_s, "steps": run_.steps, "max_steps": so.DEFAULT_MAX_STEPS,
           "exceeds_steps": run_.steps > so.DEFAULT_MAX_STEPS, "steps_later_runs": later,
           "memory_bytes": run_.memory_bytes, "machine_memory_bytes": machine,
           "exceeds_memory": machine is not None and run_.memory_bytes > machine,
           "time_s": (run_.steps + later) * per_step, "time_per_step_s": per_step, "run_count": runs}
    out["text"] = (f"transient: {run_.steps} grid steps for the first pair of runs and {later} for the "
                   f"{runs - 1} later run(s), against a run budget of {so.DEFAULT_MAX_STEPS}"
                   + (": over it" if out["exceeds_steps"] else "")
                   + f", about {run_.memory_bytes / 2 ** 20:.3g} MB"
                   + (": it could exceed this machine's memory" if out["exceeds_memory"] else "")
                   + f"; about {out['time_s']:.3g} s (halvings add more)")
    return out


def run(ctx: Context, name: str, built: Any, members: Sequence[Member], corner: str, *, stop_s: float,
        first: Any = None, steps: int = 0, confirm_large: bool = False,
        quiet_probes: Optional[Sequence[str]] = None) -> Any:
    """The accepted transient (``engine.si.solve.AcceptedTransient``), at the step of ``first`` when there is
    one. ``name``: of the run, for the progress and the errors; ``steps``: the estimate's, which
    ``confirm_large`` makes the budget. ``quiet_probes``: the nodes of a held line, whose peak the step is
    then judged against; a reused step's error there grows with the run's own peak over the first run's."""
    from coppernicus.engine.si import solve as so
    budget = (so.RunBudget(max_steps=max(so.DEFAULT_MAX_STEPS, int(steps)), max_memory_bytes=2 ** 62)
              if confirm_large else so.RunBudget(max_steps=so.DEFAULT_MAX_STEPS, max_memory_bytes=None))
    kw = dict(swing_v=swing_v(members, corner), waveform_error_pct_of_swing=error_pct(members), budget=budget,
              cancel=ctx.cancelled, progress=S.percent(ctx.progress, name), peak_probes=quiet_probes)
    h0 = start_step_s(ctx, built, members, corner)
    try:
        if first is None:
            return so.accept_transient(built.circuit, h0, stop_s, **kw)
        out = so.reuse_transient(built.circuit, first, h0, stop_s, **kw)
    except so.BudgetExceeded as e:
        raise ServiceError(E.SOLVE_TOO_LARGE, f"{name}: {e}",
                           S.TOO_LARGE_CONFIRMED_HINT if confirm_large else S.TOO_LARGE_HINT) from None
    if out.reused and out.peak_error_v is not None and first.peak_v and out.peak_v > first.peak_v:
        out = dataclasses.replace(out, peak_error_v=max(
            out.peak_error_v, first.peak_error_v * out.peak_v / first.peak_v))
    return out


def waves(built: Any, accepted: Any, member: str, pins: Sequence[str]) -> Dict[str, Any]:
    """The voltages of a member's pins (its driver's pad, a receiver's die) in an accepted run, by pin."""
    nodes = accepted.result.node_voltages_v
    return {pin: nodes[built.probes[member][pin]] for pin in pins}


__all__ = ["Context", "Coupled", "Line", "Member", "build", "built_lines", "couple", "error_pct",
           "leg_lines", "lines_between",
           "merge_error_v", "planned_lines", "prepare", "run", "side_by_side", "start_step_s", "swing_v",
           "transient_estimate", "view",
           "waves", "window_s", "with_built_legs"]
