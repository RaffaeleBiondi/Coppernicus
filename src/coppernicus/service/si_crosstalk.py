"""Crosstalk (0.7.0): the noise the neighbours of a held line put on it, over :mod:`coppernicus.service.si`.

A group of the project (``si: crosstalk:``) names a victim channel and its aggressors, a list or ``auto``.
Per group:

1. The members. The victim, and a listed aggressor, must be confirmed (driver, receivers, parts, reference
   nets) and have models: otherwise the group is blocked, naming what is missing. With ``auto`` a channel
   that is not confirmed is never simulated: its nets are ranked as nets without a channel, with the reason.
2. The ranking of every neighbour (:mod:`coppernicus.engine.si.crosstalk`). ``find_only`` stops here.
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

import dataclasses
import json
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
from coppernicus.engine.si.crosstalk import AggressorRanking
from coppernicus.engine.si.extract import EXTRACTOR_VERSION, default_cache
from coppernicus.maps import safe_file_name, safe_name
from coppernicus.project import Project, SiChannel
from coppernicus.results import SiCornerWaves
from coppernicus.service import convert as C
from coppernicus.service import errors as E
from coppernicus.service import si as S
from coppernicus.service.errors import ServiceError
from coppernicus.service.session import Session

AUTO = "auto"
RISE, FALL = "rise", "fall"
RISING, FALLING, FIXED = "rising", "falling", "fixed"      # a run's aggressor_edge

TARGET_HINT = ("run with quick (its error is pessimistic, judged), the full level (target 0) or super quick "
               "(indicative, no verdict)")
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
    ``fixed``: the project's list, None for ``auto``; ``why_not``: net -> why its channel cannot be used."""
    config: Any                                # project.SiCrosstalk
    victim: S.ChannelPlan
    usable: Dict[str, S.ChannelPlan]
    fixed: Optional[Tuple[Move, ...]] = None
    why_not: Dict[str, str] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.config.name


@dataclass
class PreparedGroup:
    """A group's coupled circuits, before its transients. ``thresholds``: corner -> receiver -> its
    ``si_verdicts.Thresholds`` or None; ``transient``: the estimate, keys as ``si solve``'s; ``engine``: what
    :func:`_solve_run` needs."""
    thresholds: Dict[str, Dict[str, Any]]
    transient: Dict[str, Any]
    levels_v: Tuple[float, float]              # the victim driver's low and high
    sections: List[Dict[str, Any]] = field(default_factory=list)
    assumptions: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    engine: Any = None


@dataclass
class RunResult:
    """One transient at its accepted step: the victim's waveforms by pin and the level each was held at before
    any aggressor moved. ``accepted``: what a later run needs to reuse the step (rule D)."""
    step_s: float
    step_error_v: float
    times_s: Any
    voltages_v: Dict[str, Any]
    levels_v: Dict[str, float]
    warnings: List[str] = field(default_factory=list)
    accepted: Any = None


@dataclass
class _Group:
    """A group as it goes: planned, ranked, prepared, solved."""
    plan: GroupPlan
    ranking: Optional[AggressorRanking] = None
    chosen: List[str] = field(default_factory=list)
    specs: List[RunSpec] = field(default_factory=list)
    prepared: Optional[PreparedGroup] = None
    estimate: Dict[str, Any] = field(default_factory=dict)
    runs: List[Dict[str, Any]] = field(default_factory=list)
    waves: List[SiCornerWaves] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class Context:
    """What every engine call takes: the board, the project and the run's options."""
    board: Any
    project: Project
    stackup: Any
    settings: Any
    cache: Any
    workers: int
    progress: S.Progress = None
    cancelled: S.Cancel = None

    @property
    def window_mm(self) -> Optional[float]:
        return self.project.si.options.window_mm


# ---------------------------------------------------------------------------- the engine's side

def _extraction_estimate(ctx: Context, plan: GroupPlan) -> Dict[str, Any]:
    """What ranking and extracting the group costs (keys as ``service.si.extraction_estimate``'s)."""
    raise NotImplementedError("0.7.0 Task 8, part B: Tasks 1 and 7")


def _rank(ctx: Context, plan: GroupPlan) -> AggressorRanking:
    """Every neighbour of the victim, strongest first; ``simulated``: at most ``max_aggressors`` of
    ``plan.usable``, or the project's list."""
    raise NotImplementedError("0.7.0 Task 8, part B: Task 7")


def _prepare(ctx: Context, plan: GroupPlan, chosen: Sequence[str], specs: Sequence[RunSpec]
             ) -> PreparedGroup:
    """The victim and the chosen aggressors extracted and built into one circuit per corner; raises
    ``service.si.ChannelBlocked`` for a group that cannot be built."""
    raise NotImplementedError("0.7.0 Task 8, part B: Tasks 1 and 6")


def _solve_run(ctx: Context, prepared: PreparedGroup, spec: RunSpec, first: Optional[RunResult],
               confirm_large: bool) -> RunResult:
    """One transient, at the step ``first`` accepted when there is one."""
    raise NotImplementedError("0.7.0 Task 8, part B: Task 6")


def _measure(times_s, voltages_v, level_v: float) -> Any:
    """The noise around ``level_v`` (``engine.si.measure.QuietNoise``)."""
    raise NotImplementedError("0.7.0 Task 8, part B: Task 4")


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
    known = [g.name for g in getattr(project.si, "crosstalk", ())]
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


def _unusable(project: Project, name: str, plans: Mapping[str, S.ChannelPlan],
              blocked: Mapping[str, Mapping[str, Any]]) -> Optional[Tuple[str, str, str]]:
    """Why a channel cannot be a member, as (code, text, hint), or None."""
    if name in blocked:
        b = blocked[name]
        return b["code"], b["message"], b["hint"]
    ch = project.si.channel(name)
    if ch is None or name not in plans:
        return E.SI_CHANNEL_INVALID, "there is no such channel", S.HINTS[E.SI_CHANNEL_INVALID]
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


def plan_group(project: Project, config: Any, plans: Mapping[str, S.ChannelPlan],
               blocked: Mapping[str, Mapping[str, Any]]) -> GroupPlan:
    """The members of a group (module docstring, 1); raises :class:`GroupBlocked`, naming the member."""
    def member(role: str, name: str) -> S.ChannelPlan:
        if any(p.name == name for p in getattr(project.si, "pairs", ())):
            raise GroupBlocked(E.SI_CHANNEL_INVALID, f"{role} {name} is a differential pair: crosstalk with "
                               "a pair is not solved yet", "name a channel")
        why = _unusable(project, name, plans, blocked)
        if why is not None:
            raise GroupBlocked(why[0], f"{role} {name}: {why[1]}", why[2])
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
    taken: Dict[str, str] = {}
    for ch in project.si.channels:
        if ch.name == config.victim:
            continue
        nets = plans[ch.name].nets if ch.name in plans else list(ch.nets)
        why = _unusable(project, ch.name, plans, blocked)
        if why is not None:
            for n in nets:
                out.why_not.setdefault(n, f"channel {ch.name}: {why[1]}")
            out.warnings.append(f"channel {ch.name} cannot be an aggressor: {why[1]}")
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
    _choose(g)
    return g


def _prepared(ctx: Context, g: _Group, said: S.Said) -> _Group:
    corners = group_corners(ctx.project, [g.plan.victim.name, *g.chosen])
    g.specs = run_list(corners, g.plan.config.victim_states, g.chosen, g.plan.fixed)
    if not g.specs:                                    # nothing to simulate: said by the document
        return g
    if ctx.progress is not None:
        ctx.progress(f"{g.plan.name}: building the circuit of the victim and {', '.join(g.chosen)}")
    g.prepared = _prepare(ctx, g.plan, g.chosen, g.specs)
    g.estimate = dict(g.estimate, transient=g.prepared.transient, run_count=len(g.specs))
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
            "step_error_v": r.step_error_v, "ends": ends}


def _solved(ctx: Context, g: _Group, confirm_large: bool) -> _Group:
    """Every run of the group, or none: a group with a run missing is not judged on the others."""
    first: Optional[RunResult] = None
    for k, spec in enumerate(g.specs):
        S.check_cancel(ctx.cancelled, f"SI crosstalk of {g.plan.name}")
        if ctx.progress is not None:
            ctx.progress(f"{g.plan.name}: transient {k + 1} of {len(g.specs)} ({spec.label})")
        r = _solve_run(ctx, g.prepared, spec, first, confirm_large)
        first = first or r
        g.runs.append(_run_doc(g.plan, spec, r))
        pins = [g.plan.victim.driver, *g.plan.victim.receivers]
        g.waves.append(SiCornerWaves(spec.label, r.step_s, r.times_s, {p: r.voltages_v[p] for p in pins}))
        g.warnings += [f"{spec.label}: {w}" for w in r.warnings]
    return g


# ---------------------------------------------------------------------------- the calls

def _open(project, group, session: Session, quick: bool, super_quick: bool, target_pct: Optional[float]):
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
        plan = _attempt(n, blocked, lambda n=n: plan_group(proj, configs[n], by_name, by_lost))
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
    lines and driver levels, by group name. The other options as ``service.si.solve_si``'s; ``target_pct``
    only takes 0, the full level whatever the project sets."""
    t0 = time.perf_counter()
    session = session or Session()
    path, proj, board, names, plans, blocked, load_warn = _open(project, group, session, quick, super_quick,
                                                               target_pct)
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
        groups = each([_Group(p) for p in plans], lambda g: _ranked(ctx, _estimated(ctx, g, said)))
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
        for g, d in zip(groups, docs):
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


def _file_names(names: Sequence[str]) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Each group's part of its file names, over all the project's groups (so a run of one names them as a run
    of all does), and a warning for each one renamed because another group's is the same."""
    bases, _ = S.file_bases("", names, set())
    return bases, {n: f"group {n}: its files are named {b}, as another group's name gives the same file name"
                   for n, b in bases.items() if b != safe_name(n)}


def _group_document(g: _Group, csv_path: Path, super_quick: bool, find_only: bool) -> Dict[str, Any]:
    """The group's document, its waveform files written."""
    plan, cfg, ranking = g.plan, g.plan.config, g.ranking
    aggressors = []
    for i in ranking.items:
        why = plan.why_not.get(i.net) if i.state == X.NO_CHANNEL else None
        aggressors.append(X.aggressor_doc(i, cfg.max_aggressors, f"not simulated: {why}" if why else ""))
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
        super_quick=super_quick, find_only=find_only, assumptions=assumptions,
        warnings=[*plan.warnings, *plan.victim.warnings, *ranking.warnings,
                  *([] if g.prepared is None else g.prepared.warnings), *g.warnings])
    if g.waves:
        X.write_crosstalk_wave_csv(g.runs, g.waves, csv_path,
                                   SI.SUPER_QUICK_DISCLAIMER if super_quick else None)
        png = X.write_crosstalk_png(g.runs, g.waves, doc["thresholds"], csv_path.with_suffix(".png"),
                                    title=plan.name)
        doc.update(waveform_csv=csv_path.resolve().as_posix(), waveform_png=png.resolve().as_posix())
    return doc
