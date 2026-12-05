"""SI sweeps (Task 3.6, spec D9; A3 "sweeps reuse the accepted h"; A5 ``solve_si(..., sweep=...)``, CLI
``si sweep``, MCP ``si_sweep``; E4 M3 and M4), over :mod:`coppernicus.service.si`.

A sweep runs ONE channel (``solve_si``'s path: extract, build, accepted transient, measurements, verdicts)
once per run: first the nominal channel (the project's values), then each kind asked for, one kind at a
time around the nominal (Q1 a: the kinds are not combined, so the runs grow linearly), each value of the
kind in the project's order. The values come from the project: the channel's ``sweep:`` and
``si.stackup_variants``. Kinds (:data:`KINDS`, the project's keys):

- ``corners`` (a channel with an IBIS end; its default kind, D9): every IBIS run is solved over its
  corners (Q1 a), so the kind adds no run of its own: it is the nominal compared across its corners (the
  rows and overlay per corner). The corners are the channel's sweep corners (``sweep: corners``) for every
  run of the sweep, else the driver's (Task 3.3: typ, min and max by default; a channel with only simple
  ends runs one corner, nominal, and has no corners kind).
- ``series_r_ohm``: per series resistor (a part of the channel's ``series_parts`` with ``resistance_ohm``),
  each value replaces the part's in the built circuit (the channel inputs' value; 0 ohm joins its pads).
- ``buffers`` (an IBIS driver; D9 drive/slew, spec: a list of model names): each named buffer replaces
  the driver's, resolved as the driver's ``buffer:`` key is (Task 3.2's ``assemble_pin``); a [Model
  Selector] of the driver's file named there runs each of its entries ("Model Selector alternatives or
  named", brief 3.6), each run naming the [Model] it used (label and value).
- ``c_load_f``: each value is a capacitor from every receiver's pad to ground, on top of the receiver
  model's own input capacitance (a value of 0 adds nothing; on an IBIS channel at every corner).
- ``stackup_variants``: each ``si.stackup_variants`` entry as the engine's
  :class:`~coppernicus.engine.si.variants.StackupVariant` (:func:`engine_variant`: its materials, the
  dielectric and copper thicknesses, the copper etch as the variant's extractor setting) applied together
  (``apply_variant``: the variant's board model and SI stackup; ``variant_settings``); for a thickness the
  legs' graphs are rebuilt on the variant board and each path re-expressed on them (``variant_path``).

Extraction (A3). The kinds that change no geometry (series R, C load; a buffer whose shortest edge is the
nominal's) take the nominal run's extraction, channel inputs and loss estimate as they are: no cut is
walked or solved again, and each such run's ``counts`` reports the nominal's distinct cuts as its
``cut_hits`` (``extraction_from: nominal``). A buffer with another edge is extracted again at its own
t_r (the extractor's electrically-short rule takes it), through the cache: its ``counts`` are its own.
A stackup variant is extracted on its own board, stackup and settings through the content-addressed
cache (a cut's key is its content: cuts a variant does not change are shared with the nominal and the
other variants); its ``counts`` are its own (``engine.si.variants`` "Cache": ``solves``,
``cut_hits``, ``distinct_cuts`` and the cache's counters), so a second sweep of the same variants solves
nothing (E4 M4).

Rule D (A3, G0). The step accepted at the first corner of the first run is reused by every later run and
corner, one run each (``solve.reuse_transient``); a run whose own start step is smaller than the accepted
step, or whose ringing check fires, repeats the acceptance and says so in its warnings. Every reused
run's timestep error is the first run's estimate at that step: the document states it (``rule_d``).

The estimate is the sum of the runs, made once every run is built and before any transient runs: the
first run's first pair (and its later corners at h0), each later run at the reused step (its own first
pair when its start step is smaller, so it repeats the acceptance), per run its memory and time. A run
over this machine's memory or the run budget's steps, or the sweep's steps in all over the run budget, is
``solve_too_large`` unless ``confirm_large`` (the sweep is the call: its total is what the user waits
for). ``cancelled()`` is asked between the runs and inside each (``solve_si``'s points): a cancel is the
call's ``cancelled`` error. A run that fails (cannot be built, over the run budget while it runs, an engine
error) is that run's error; the finished runs are kept and written, and the sweep's verdict is ``error``.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import coppernicus
from coppernicus import signal_integrity as SI
from coppernicus.engine import Cancelled, EngineError
from coppernicus.engine.meshing import session as meshing
from coppernicus.engine.si import variants as V
from coppernicus.engine.si import xsection
from coppernicus.engine.si.extract import EXTRACTOR_VERSION, default_cache
from coppernicus.engine.si.stackup import DielectricOverride, MaterialOverrides
from coppernicus.engine.si.topology import net_graph
from coppernicus.maps import safe_file_name
from coppernicus.project import Project, SiChannel, SiStackupVariant
from coppernicus.results import SiCornerWaves
from coppernicus.service import convert as C
from coppernicus.service import errors as E
from coppernicus.service import si as S
from coppernicus.service.errors import ServiceError
from coppernicus.service.session import Session

NOMINAL_RUN = "nominal"
CORNERS, SERIES_R, BUFFERS = "corners", "series_r_ohm", "buffers"
C_LOAD, STACKUP = "c_load_f", "stackup_variants"
#: Every sweep kind, in the order a sweep of every kind runs them: the channel's ``sweep:`` keys and the
#: stackup variants (each a runs function in :data:`_RUNS`).
ALL_KINDS = (CORNERS, SERIES_R, BUFFERS, C_LOAD, STACKUP)
KINDS = ALL_KINDS

SWEEP_ASSUMPTIONS = (
    "Sweeps (spec D9, Q1 a): one kind at a time around the nominal channel, each run changing one value of "
    "one kind (the project's values: the channel's sweep: and si.stackup_variants); kinds are not combined.",
    "Corners (D9, Q1 a): a channel with an IBIS end runs every sweep run over its corners (the channel's "
    "sweep corners, else the driver's: typ, min and max by default); the corners kind adds no run: it is the "
    "nominal compared across its corners. A channel with only simple ends runs one corner, nominal.",
    "Buffers (D9 drive/slew): each named buffer replaces the driver's, resolved as the driver's buffer: key "
    "is; a [Model Selector] named runs each of its entries, each run naming the [Model] it used. A buffer "
    "whose shortest edge differs from the nominal's is extracted again at its own edge (through the "
    "cache).",
    "Series R and C load change no geometry: their runs take the nominal run's extraction, channel inputs "
    "and loss estimate as they are (A3: no cut walked or solved again; counts.cut_hits = the nominal's "
    "distinct cuts). A series R run replaces the part's value in the built circuit; a C load run adds a "
    "capacitor from each receiver's pad to ground, on top of the receiver model's own input capacitance.",
    "Stackup variants: each is extracted on the variant's board model, SI stackup and extractor settings "
    "(engine.si.variants: thicknesses re-stack the board model and rebuild the legs' graphs; the etch is "
    "the variant's extractor setting), through the content-addressed cache (identical cuts shared with the "
    "nominal and the other variants); its counts are its own.",
    "Rule D (A3, G0): the step accepted at the first corner of the first run is reused by every later run "
    "and corner, one run each; a run whose own start step is smaller, or whose ringing check fires, repeats "
    "the acceptance (its corner says reused: false and its warnings say why). A reused run's timestep error "
    "is the first run's estimate at that step.",
    "The sweep's estimate is the sum of its runs (the first run's first pair, each later run at the reused "
    "step, or its own first pair when it repeats the acceptance); a run over this machine's memory or the "
    "run budget's steps, or the sum over the run budget's steps, needs confirm_large.",
)


@dataclass(frozen=True)
class SweepRun:
    """One run of a sweep: its ``kind`` (:data:`NOMINAL_RUN` or one of :data:`KINDS`), ``label`` (unique in
    the sweep), ``value`` (the swept value, a unit in each key; {} for the nominal) and ``changes`` (in
    words). How it differs from the nominal: ``variant``, re-extract on the variant's board, stackup and
    settings; else the run is offered the nominal's extraction (taken when its shortest edge is the
    nominal's) and ``edit_channel(SiChannel)`` (the project's channel entry, e.g. another buffer),
    ``edit_inputs(ChannelInputs)`` / ``edit_built(BuiltChannel)`` (each corner's) change the channel before
    and after the build (``service.si._prepare``)."""
    kind: str
    label: str
    value: Dict[str, Any]
    changes: Tuple[str, ...]
    variant: Optional[V.StackupVariant] = None
    edit_inputs: Optional[Callable[[Any], Any]] = None
    edit_built: Optional[Callable[[Any], Any]] = None
    edit_channel: Optional[Callable[[SiChannel], SiChannel]] = None


@dataclass
class _Done:
    """A run as it goes: prepared (``ready``) or failed (``error``), then solved (``docs``, ``entries``,
    ``waves``)."""
    run: SweepRun
    counts: Dict[str, int]
    ready: Optional[S._Ready] = None
    reused: bool = False                   # it took the nominal run's extraction as it is
    error: Optional[Dict[str, str]] = None
    warnings: List[str] = field(default_factory=list)
    docs: Optional[Dict[str, Any]] = None
    entries: Optional[Dict[str, Any]] = None
    waves: List[SiCornerWaves] = field(default_factory=list)


# ---------------------------------------------------------------------- the runs of each kind

def _with_r(ref: str, r_ohm: float) -> Callable[[Any], Any]:
    """The channel inputs with series part ``ref``'s value ``r_ohm`` (a resistor's; raises _Blocked when
    the built channel does not carry it as one)."""
    def edit(inputs):
        hit = [p for p in inputs.series_parts if p.ref == ref]
        if not hit or hit[0].element != "R":
            raise S._Blocked(E.SI_CHANNEL_INVALID, f"{ref} is not a series resistor of the built channel")
        parts = tuple(dataclasses.replace(p, value=r_ohm) if p.ref == ref else p for p in inputs.series_parts)
        return dataclasses.replace(inputs, series_parts=parts)
    return edit


def _with_c_load(c_f: float, pins: Sequence[str]) -> Callable[[Any], Any]:
    """The built channel with a capacitor ``c_f`` from each receiver's pad to ground (a lumped model of kind
    "c_load" each); 0 adds nothing."""
    def edit(built):
        from coppernicus.engine.si.build import LumpedModel
        from coppernicus.engine.si.circuit import GROUND, Capacitor, Circuit
        if c_f <= 0:
            return built
        caps, models = [], []
        for pin in pins:
            node, name = built.ball_nodes[pin], f"cload:{pin}"
            caps.append(Capacitor(name, node, GROUND, c_f))
            models.append(LumpedModel("c_load", pin, None, (name,), (node,), {"c_f": c_f}))
        c = built.circuit
        return dataclasses.replace(built, circuit=Circuit(c.nodes, tuple(c.elements) + tuple(caps), c.probes),
                                   lumped=tuple(built.lumped) + tuple(models))
    return edit


def _series_r_runs(project: Project, ch: SiChannel) -> List[SweepRun]:
    out = []
    for ref, values in ch.sweep.series_r_ohm.items():
        part = ch.series_parts.get(ref)
        if part is None or part.resistance_ohm is None:
            raise ServiceError(E.INVALID_INPUT, f"channel {ch.name}: sweep series_r_ohm: {ref} is not a "
                               f"series part of the channel with a resistance (its series parts: "
                               f"{', '.join(ch.series_parts) or 'none'})",
                               "name a series resistor of the channel (series_parts with resistance_ohm) in "
                               "sweep: series_r_ohm")
        for r in values:
            out.append(SweepRun(SERIES_R, f"{ref} = {r:g} ohm", {"ref": ref, "resistance_ohm": float(r)},
                                (f"series R {ref} = {r:g} ohm (nominal {part.resistance_ohm:g} ohm) in the "
                                 "built circuit; the extraction is the nominal run's",),
                                edit_inputs=_with_r(ref, float(r))))
    return out


def _c_load_runs(project: Project, ch: SiChannel) -> List[SweepRun]:
    pins = [r.pin for r in ch.receivers]
    return [SweepRun(C_LOAD, f"c_load = {c:g} F", {"c_load_f": float(c)},
                     (f"receiver C load {c:g} F from the pad of {', '.join(pins)} to ground, on top of the "
                      "receiver model's input capacitance; the extraction is the nominal run's",),
                     edit_built=_with_c_load(float(c), pins)) for c in ch.sweep.c_load_f]


def engine_variant(v: SiStackupVariant) -> V.StackupVariant:
    """A project stackup variant as the engine's: its material overrides (as ``service.si._stackup`` builds
    ``si.materials``'), its dielectric thicknesses (new totals), copper thicknesses by layer and copper
    etch (the variant's extractor setting; Step D fix V carry)."""
    m = v.materials
    return V.StackupVariant(
        v.name,
        materials=MaterialOverrides(
            dielectrics=tuple(DielectricOverride(tuple(d.between), d.epsilon_r, d.loss_tangent)
                              for d in m.dielectrics
                              if d.epsilon_r is not None or d.loss_tangent is not None),
            solder_mask_epsilon_r=m.solder_mask.epsilon_r,
            copper_resistivity_ohm_m=m.copper.resistivity_ohm_m, copper_tempco_per_k=m.copper.tempco_per_k),
        dielectric_thickness_mm=tuple((tuple(d.between), d.thickness_mm) for d in m.dielectrics
                                      if d.thickness_mm is not None),
        copper_thickness_mm=tuple(m.copper.thickness_mm.items()),
        etch_top_width_reduction_mm_per_mm=m.copper.etch_top_width_reduction_mm_per_mm)


def _variant_runs(project: Project, ch: SiChannel) -> List[SweepRun]:
    out = []
    for v in project.si.stackup_variants:
        ev = engine_variant(v)
        out.append(SweepRun(STACKUP, f"variant {v.name}", {"variant": v.name}, V.describe(ev), variant=ev))
    return out


def _corner_runs(project: Project, ch: SiChannel) -> List[SweepRun]:
    """None: every IBIS run is solved over its corners (Q1 a); the kind is the nominal across them."""
    return []


def _with_buffer(model: str) -> Callable[[SiChannel], SiChannel]:
    def edit(ch: SiChannel) -> SiChannel:
        return dataclasses.replace(ch, driver=dataclasses.replace(ch.driver, buffer=model))
    return edit


def _selectors(project: Project, model: str) -> Dict[str, List[str]]:
    """The [Model Selector]s of si model ``model``'s file: {name: its entries' [Model] names}; {} when the
    file cannot be read (the nominal run says why)."""
    try:
        files = S._ibis_files(project, [model])
    except S._Blocked:
        return {}
    return {name: [e.model_name for e in sel.entries]
            for name, sel in files[model].index.model_selectors.items()}


def _buffer_runs(project: Project, ch: SiChannel) -> List[SweepRun]:
    d = ch.driver
    selectors = _selectors(project, d.model)
    runs: Dict[str, SweepRun] = {}
    for name in ch.sweep.buffers:
        entries = selectors.get(name)
        for model in entries or [name]:
            label = f"buffer {model}" + (f" ({name})" if entries else "")
            via = f", an entry of [Model Selector] {name}," if entries else ""
            runs.setdefault(label, SweepRun(
                BUFFERS, label, {"buffer": model, **({"model_selector": name} if entries else {})},
                (f"driver buffer {model}{via} in place of {d.buffer} (si model {d.model}): its tables, "
                 "levels and edge at each corner; the extraction is the nominal run's when its shortest "
                 "edge is the nominal's, else its own at its edge (through the cache)",),
                edit_channel=_with_buffer(model)))
    return list(runs.values())


#: The runs each kind adds to the nominal.
_RUNS: Dict[str, Callable[[Project, SiChannel], List[SweepRun]]] = {
    CORNERS: _corner_runs, SERIES_R: _series_r_runs, BUFFERS: _buffer_runs, C_LOAD: _c_load_runs,
    STACKUP: _variant_runs}


def _defined(project: Project, ch: SiChannel) -> List[str]:
    s = ch.sweep
    have = {CORNERS: s.corners is not None or S._uses_ibis(ch), SERIES_R: bool(s.series_r_ohm),
            BUFFERS: bool(s.buffers), C_LOAD: bool(s.c_load_f), STACKUP: bool(project.si.stackup_variants)}
    return [k for k in ALL_KINDS if have[k]]


def _with_channel(project: Project, ch: SiChannel) -> Project:
    """``project`` with ``ch`` in place of its namesake (a shallow copy: the board, the models and every
    other entry are the project's own)."""
    out = copy.copy(project)
    out.si = dataclasses.replace(project.si, channels=[ch if c.name == ch.name else c
                                                       for c in project.si.channels])
    return out


def _sweep_corners(project: Project, ch: SiChannel) -> Project:
    """The project whose channel runs the sweep's corners (``sweep: corners``, an IBIS driver's: the
    project refuses them on a simple one) in every run; else as it is (the driver's)."""
    if ch.sweep.corners is None or not ch.driver.model:
        return project
    return _with_channel(project, dataclasses.replace(
        ch, driver=dataclasses.replace(ch.driver, corners=tuple(ch.sweep.corners))))


def _kinds(sweep, project: Project, ch: SiChannel, name: str) -> List[str]:
    """The kinds asked for, in :data:`ALL_KINDS`'s order: ``sweep`` True (every kind the project defines for
    the channel), a kind or a list of kinds."""
    how = (f"set the values in the project (the channel's sweep: {CORNERS}, {SERIES_R}, {BUFFERS}, "
           f"{C_LOAD}; si.stackup_variants) and name the kinds to run, or true for every kind the channel "
           f"defines ({CORNERS} by default for a channel with an IBIS end)")
    if sweep is True:
        wanted = None
    elif isinstance(sweep, str):
        wanted = [sweep]
    elif isinstance(sweep, (list, tuple)) and sweep and all(isinstance(k, str) for k in sweep):
        wanted = list(dict.fromkeys(sweep))
    else:
        raise ServiceError(E.INVALID_INPUT, f"sweep is true or the kinds to run ({', '.join(ALL_KINDS)}), "
                           f"not {sweep!r}", how)
    defined = _defined(project, ch)
    if wanted is None:
        if not defined:
            raise ServiceError(E.INVALID_INPUT, f"{name}: channel {ch.name} defines no sweep", how)
        wanted = defined
    unknown = [k for k in wanted if k not in ALL_KINDS]
    if unknown:
        raise ServiceError(E.INVALID_INPUT, f"no sweep kind {', '.join(unknown)} (the kinds: "
                           f"{', '.join(ALL_KINDS)})", how)
    missing = [k for k in wanted if k not in defined]
    if missing:
        why = (": its ends are simple models, solved at one corner, nominal (corners are an IBIS model's, "
               "D9)" if CORNERS in missing and not S._uses_ibis(ch) else "")
        raise ServiceError(E.INVALID_INPUT,
                           f"{name}: channel {ch.name} defines no {', '.join(missing)} sweep{why}", how)
    return [k for k in ALL_KINDS if k in wanted]


def _variant_plan(plan: S._Plan, board_v, variant: V.StackupVariant) -> S._Plan:
    """The channel's plan on a variant board: for a thickness, each leg's graph rebuilt on it and its path
    re-expressed (``variant_path``); else the nominal plan."""
    if not variant.geometry:
        return plan
    graphs: Dict[str, Any] = {}
    legs = []
    for leg in plan.legs:
        g = graphs.get(leg.net)
        if g is None:
            g = graphs[leg.net] = net_graph(board_v, leg.graph.net)
        legs.append(dataclasses.replace(leg, graph=g, path=V.variant_path(leg.path, g)))
    return dataclasses.replace(plan, legs=legs)


# ---------------------------------------------------------------------- the sweep

def _error(code: str, message: str, hint: str) -> Dict[str, str]:
    return {"code": code, "message": message, "hint": hint}


VARIANT_HINT = ("fix the stackup variant in the project (si.stackup_variants): name copper layers and "
                "dielectrics as KiCad does (a dielectric by the two copper layers it lies between, upper "
                "first), thicknesses in mm")


def _prepare_runs(runs: Sequence[SweepRun], board, proj: Project, plan: S._Plan, stackup, settings, window_mm,
                  cache, workers: int, progress, cancelled, said, path: Path) -> List[_Done]:
    """Every run prepared (extracted or reusing the nominal's, built, sized); the nominal's failure is the
    call's, another run's is that run's error."""
    keys = V.count_keys(cache)
    done: List[_Done] = []
    nominal: Optional[S._Ready] = None
    ch = proj.si.channel(plan.name)
    for k, run in enumerate(runs, 1):
        S._check_cancel(cancelled, f"SI sweep of {plan.name}")
        if progress is not None:
            progress(f"{plan.name}: sweep, preparing {run.label} ({k}/{len(runs)})")
        raw: List[Any] = []
        d = _Done(run, {key: 0 for key in keys})
        try:
            if run.kind == NOMINAL_RUN:
                d.ready = nominal = S._prepare(board, proj, plan, stackup, settings, window_mm, cache,
                                               workers, progress, cancelled, said, raw=raw)
            elif run.variant is not None:
                try:
                    board_v, stack_v = V.apply_variant(board, stackup, run.variant)
                    settings_v = V.variant_settings(settings, run.variant)
                    plan_v = _variant_plan(plan, board_v, run.variant)
                except (EngineError, ValueError) as e:
                    d.error = _error(E.INVALID_PROJECT, f"{plan.name}, {run.label}: {e}", VARIANT_HINT)
                    done.append(d)
                    continue
                d.ready = S._prepare(board_v, proj, plan_v, stack_v, settings_v, window_mm, cache, workers,
                                     progress, cancelled, said, raw=raw)
                d.warnings = ([f"stackup: {w}" for w in stack_v.warnings if w not in stackup.warnings]
                              + V._mask_warnings(stack_v, run.variant))
            else:
                proj_r = proj if run.edit_channel is None else _with_channel(proj, run.edit_channel(ch))
                d.ready = S._prepare(board, proj_r, plan, stackup, settings, window_mm, cache, workers,
                                     progress, cancelled, said, reuse=nominal, edit_inputs=run.edit_inputs,
                                     edit_built=run.edit_built, raw=raw)
        except S._Blocked as b:
            hint = getattr(b, "hint", "") or S.HINTS[b.code]        # an IBIS problem's own (Task 3.3)
            if run.kind == NOMINAL_RUN:
                held = ("; nothing is swept: the sweep is not judged"
                        if b.code == E.SI_IBIS_NOT_IN_LIBRARY else "")
                raise ServiceError(b.code, f"{path.name}: SI sweep of {plan.name}: the nominal channel "
                                   f"{b.text}{held}", hint) from None
            d.error = _error(b.code, f"{plan.name}, {run.label}: {b.text}", hint)
        except meshing.MesherUnavailable as e:
            raise ServiceError(E.MESHER_UNAVAILABLE, e.message, e.hint) from None
        except Cancelled:
            raise ServiceError(E.CANCELLED, f"SI sweep of {plan.name} cancelled") from None
        except (EngineError, ValueError, RuntimeError) as e:
            if run.kind == NOMINAL_RUN:
                raise ServiceError(E.SOLVE_FAILED, f"{path.name}: SI sweep of {plan.name}: the nominal "
                                   f"channel: {e}", S.HINTS[E.SOLVE_FAILED]) from None
            d.error = _error(E.SOLVE_FAILED, f"{plan.name}, {run.label}: {e}", S.HINTS[E.SOLVE_FAILED])
        if d.ready is not None:
            d.reused = (nominal is not None and d.ready is not nominal
                        and d.ready.extracted is nominal.extracted)
            if d.reused:
                cuts = done[0].counts.get("distinct_cuts", 0)
                d.counts.update(distinct_cuts=cuts, cut_hits=cuts)
            else:
                d.counts = V._legs_counts(raw, keys)
        done.append(d)
    return done


def _estimate(done: Sequence[_Done], name: str, kinds: Sequence[str]) -> Dict[str, Any]:
    """The sweep's estimate: per run its steps, memory and time (module docstring), and the sum."""
    from coppernicus.engine.si import solve as so
    first = done[0].ready
    h_first = first.start.h0_s
    rows = []
    for k, d in enumerate(done):
        if d.ready is None:
            rows.append({"run": d.run.label, "kind": d.run.kind, "steps": 0, "memory_bytes": 0, "time_s": 0.0,
                         "error": d.error["code"]})
            continue
        t = d.ready.estimate["transient"]
        repeats = k == 0 or d.ready.start.h0_s < h_first
        steps = (int(t["steps"]) + int(t["steps_later_corners"]) if repeats
                 else int(t["corner_count"]) * int(math.ceil(t["stop_s"] / h_first - 1e-9)))
        rows.append({"run": d.run.label, "kind": d.run.kind, "start_step_s": d.ready.start.h0_s,
                     "stop_s": t["stop_s"], "steps": steps, "repeats_acceptance": repeats,
                     "memory_bytes": int(t["memory_bytes"]), "time_s": steps * t["time_per_step_s"],
                     "exceeds_steps": bool(t["exceeds_steps"]), "exceeds_memory": bool(t["exceeds_memory"]),
                     "extraction": dict(d.ready.estimate["extraction"])})
    max_steps = so.DEFAULT_MAX_STEPS
    machine = S.machine_memory_bytes()
    steps = sum(r["steps"] for r in rows)
    memory = max(r["memory_bytes"] for r in rows)
    seconds = math.fsum(r["time_s"] for r in rows)
    over_steps = steps > max_steps or any(r.get("exceeds_steps") for r in rows)
    over_memory = any(r.get("exceeds_memory") for r in rows)
    to_solve = sum(r.get("extraction", {}).get("cuts_to_solve", 0) for r in rows)
    text = (f"{name}: sweep of {len(rows)} run(s) ({', '.join(kinds)} around the nominal): {steps} grid "
            f"steps in all against a run budget of {max_steps} steps" + (": over it" if over_steps else "")
            + f"; at most {memory / 2 ** 20:.3g} MB in one run"
            + (f" against this machine's {machine / 2 ** 30:.3g} GB" if machine else "")
            + (": it could exceed this machine's memory" if over_memory else "")
            + f"; about {seconds:.3g} s of transient (a measured per-step figure, not a bound; halvings add "
            f"more), after {to_solve} cut(s) to solve")
    return {"runs": rows, "total": {"steps": steps, "time_s": seconds, "memory_bytes": memory,
                                    "machine_memory_bytes": machine, "max_steps": max_steps,
                                    "exceeds_steps": over_steps, "exceeds_memory": over_memory},
            "text": text}


def _solve_runs(done: Sequence[_Done], confirm_large: bool, progress, cancelled, name: str):
    """Each prepared run's transient, between them a cancel check (rule D: the first acceptance reused);
    a run over the budget while it runs or failing in the engine is its error. Returns the acceptance and
    the run it came from."""
    accepted, accepted_in = None, None
    for k, d in enumerate(done, 1):
        S._check_cancel(cancelled, f"SI sweep of {name}")
        if d.ready is None:
            continue
        if progress is not None:
            progress(f"{name}: sweep run {k} of {len(done)} ({d.run.label})")
        try:
            d.docs, d.entries, d.waves = S._run(d.ready, confirm_large, progress, cancelled, reuse=accepted)
        except ServiceError as e:
            if e.code != E.SOLVE_TOO_LARGE:
                raise
            d.error = _error(e.code, e.message, e.hint)
        except Cancelled:
            raise ServiceError(E.CANCELLED, f"SI sweep of {name} cancelled") from None
        except (EngineError, ValueError, RuntimeError) as e:
            d.error = _error(E.SOLVE_FAILED, f"{name}, {d.run.label}: {e}", S.HINTS[E.SOLVE_FAILED])
        else:
            if accepted is None:
                accepted, accepted_in = d.ready.accepted, d.run.label
    return accepted, accepted_in


def _labelled(d: _Done) -> List[SiCornerWaves]:
    """The run's waves, each labelled by the run (and its corner when it has several)."""
    many = len(d.waves) > 1
    return [SiCornerWaves(f"{d.run.label} {w.corner}" if many else d.run.label, w.step_s, w.times_s,
                          w.voltages_v) for w in d.waves]


def _verdict(runs: Sequence[Dict[str, Any]], errors: Sequence[Dict[str, Any]]) -> Tuple[str, str]:
    """The sweep's verdict over its runs (as ``si solve``'s over its channels): error when a run failed,
    then fail, not judged with a limit, pass, nothing judged (exit 2, 1, 3, 0)."""
    finished = [r for r in runs if "error" not in r]
    if errors:
        labels = ", ".join(e["run"] for e in errors)
        return SI.ERROR, (f"Error: {len(errors)} run(s) not solved ({labels}): each one's entry gives its "
                          f"code and hint; the others ran. {SI.SOLVE_NOTE}")
    if any(r["failed"] for r in finished):
        return SI.FAIL, SI.SOLVE_NOTE
    if any(r["not_judged"] for r in finished):
        return SI.NOT_JUDGED, SI.SOLVE_NOTE
    if any(r["verdict"] == SI.PASS for r in finished):
        return SI.PASS, SI.SOLVE_NOTE
    return SI.NOT_JUDGED, "No limits or thresholds set: nothing is judged; the measurements are ranked."


def sweep_si(project, channel=None, sweep=True, *, confirm_large: bool = False, progress=None, cancelled=None,
             out_dir=None, workers: Optional[int] = None, said=None,
             session: Optional[Session] = None, quick: bool = False) -> Dict[str, Any]:
    """The sweep of one SI channel (``channel``: its name, needed when the project has several), as
    ``coppernicus si sweep --json`` prints it (module docstring): ``sweep`` True (every kind the project
    defines for the channel) or the kinds to run (:data:`ALL_KINDS`). Written into ``out_dir`` (default:
    this session's folder): ``<project>_<channel>_si_sweep.json`` (the document), ``..._si_sweep.csv``
    (the comparison: per run, corner, probe and edge), ``..._si_sweep_waves.csv`` (every run's waveforms),
    one overlay PNG per kind (``..._si_sweep_<kind>.png``: the nominal and that kind's runs) and the Z0
    PNGs (the nominal's, and each stackup variant's). ``said(channel, estimate)`` hears each run's
    estimates as ``solve_si``'s do and then the sweep's (``stage`` "sweep"); ``progress(text)`` each run
    and stage. ``quick``: the quick level, as ``solve_si``'s (Task sectmerge)."""
    t0 = time.perf_counter()
    session = session or Session()
    names_in = [channel] if isinstance(channel, str) else (list(channel) if channel else None)
    path, proj, board, names, plans, _, load_warn = S._load(project, names_in, session)
    if len(names) != 1:
        raise ServiceError(E.INVALID_INPUT, f"{path.name}: a sweep runs one channel; name it (its channels: "
                           f"{', '.join(names)})", "give channel (--channel NAME)")
    (plan,) = plans
    ch = proj.si.channel(plan.name)
    kinds = _kinds(sweep, proj, ch, path.name)
    proj = _sweep_corners(proj, ch)                 # every run at the sweep's corners (Q1 a)
    ch = proj.si.channel(plan.name)
    runs = [SweepRun(NOMINAL_RUN, NOMINAL_RUN, {}, ("the nominal channel: the project's values",))]
    for kind in kinds:
        runs += _RUNS[kind](proj, ch)
    stackup, settings = S._stackup(board, proj, path.name), S._settings(proj, quick)
    n, _ = S._workers(workers)
    folder = S._out_folder(Path(out_dir) if out_dir else session.out_dir() / "si")
    cache = default_cache()
    with session._solve_lock:
        done = _prepare_runs(runs, board, proj, plan, stackup, settings, proj.si.options.window_mm, cache, n,
                             progress, cancelled, said, path)
        estimate = _estimate(done, plan.name, kinds)
        if said is not None:
            said(plan.name, dict(estimate, channel=plan.name, stage="sweep"))
        total = estimate["total"]
        if (total["exceeds_steps"] or total["exceeds_memory"]) and not confirm_large:
            raise ServiceError(E.SOLVE_TOO_LARGE, f"{path.name}: SI {estimate['text']}", S.TOO_LARGE_HINT)
        accepted, accepted_in = _solve_runs(done, confirm_large, progress, cancelled, plan.name)
    finished = [d for d in done if d.docs is not None]
    if not finished:
        raise ServiceError(done[0].error["code"], f"{path.name}: SI sweep of {plan.name}: no run solved. "
                           + " ".join(f"{d.run.label}: {d.error['message']}." for d in done),
                           done[0].error["hint"])
    return _document(path, proj, plan, kinds, done, accepted, accepted_in, estimate, stackup, folder,
                     load_warn, t0, quick=quick)


def _own_extraction(chdoc: Dict[str, Any], d: _Done) -> None:
    """GC4: the run's own extraction facts in its channel document, whose extraction part is the nominal's
    when the run reuses it: the run's counts (one definition across the sweep, ``engine.si.variants``: the
    union of its legs' cuts) and, for a series R run, the resistance it ran with (``nominal_resistance_ohm``
    beside it: the board's or the project's)."""
    ext = chdoc.get("extraction")
    if not isinstance(ext, dict):
        return
    chdoc["extraction"] = ext = json.loads(json.dumps(ext))      # never shared with another run's
    ext["counts"] = dict(d.counts)
    if d.run.kind == SERIES_R:
        for part in ext.get("series_parts", []):
            if part.get("ref") == d.run.value.get("ref"):
                part.update(nominal_resistance_ohm=part.get("resistance_ohm"),
                            resistance_ohm=d.run.value["resistance_ohm"])


def _document(path: Path, proj: Project, plan, kinds, done: Sequence[_Done], accepted, accepted_in, estimate,
              stackup, folder: Path, load_warn: List[str], t0: float, quick: bool = False) -> Dict[str, Any]:
    """Write the sweep's files and its document (module docstring); ``quick``: flag the quick level."""
    stem = safe_file_name(path.stem)
    bases, name_warn = S._file_bases(stem, [c.name for c in proj.si.channels], {plan.name})
    base = folder / f"{stem}_{bases[plan.name]}_si_sweep"
    files = {"comparison_csv": base.with_name(base.name + ".csv"),
             "waveform_csv": base.with_name(base.name + "_waves.csv"),
             "overlay_png": {k: base.with_name(f"{base.name}_{k}.png") for k in kinds}}
    finished = [d for d in done if d.docs is not None]
    nominal = done[0]
    ref = nominal if nominal.docs is not None else finished[0]
    z0_png: Dict[str, Path] = {}
    run_docs: List[Dict[str, Any]] = []
    try:
        SI.write_sweep_wave_csv([(d.run.label, d.waves) for d in finished], files["waveform_csv"])
        for kind, png in files["overlay_png"].items():
            shown = [d for d in finished if d.run.kind in (NOMINAL_RUN, kind)]
            SI.write_wave_png([w for d in shown for w in _labelled(d)], S._threshold_lines(ref.ready), png,
                              title=f"{plan.name}: sweep of {kind}", v_low_v=ref.ready.v_low_v,
                              v_high_v=ref.ready.v_high_v)
        for k, d in enumerate(done):
            if d.ready is not None and not d.reused:
                z0_png[d.run.label] = SI.write_png(d.ready.extraction, base.with_name(
                    f"{base.name}_z0.png" if k == 0 else f"{base.name}_z0_run{k}.png"))
    except OSError as e:
        raise S._write_error(folder, e) from None
    nominal_warn = S._channel_warnings(nominal.ready) if nominal.ready is not None else []
    warnings = load_warn + [f"stackup: {w}" for w in stackup.warnings] + S._pi_copper_warning(proj)
    warnings += name_warn
    warnings += [f"{plan.name}: {w}" for w in nominal_warn]
    assumptions = list(SWEEP_ASSUMPTIONS) + list(S.SOLVE_ASSUMPTIONS) + list(S.ASSUMPTIONS)
    assumptions += list(stackup.assumptions)
    for d in done:
        doc: Dict[str, Any] = {"label": d.run.label, "kind": d.run.kind, "value": dict(d.run.value),
                               "changes": list(d.run.changes),
                               "extraction_from": NOMINAL_RUN if d.reused else None,
                               "counts": dict(d.counts)}
        own = list(d.warnings)
        if d.ready is not None:
            own += [w for w in S._channel_warnings(d.ready) if w not in nominal_warn]
            assumptions += d.ready.assumptions + list(d.ready.extraction.assumptions)
        warnings += [f"{plan.name}, {d.run.label}: {w}" for w in own]
        if d.docs is None:
            doc.update(verdict=SI.ERROR, error=dict(d.error), warnings=own)
        else:
            z0 = z0_png.get(d.run.label) or z0_png.get(NOMINAL_RUN) or next(iter(z0_png.values()))
            png = files["overlay_png"].get(d.run.kind) or next(iter(files["overlay_png"].values()))
            chdoc = SI._solve_channel(S._channel_solve_doc(d.ready, d.docs, files["waveform_csv"], png, z0),
                                      d.entries, d.ready.extraction)
            _own_extraction(chdoc, d)
            doc.update(verdict=chdoc["verdict"], z0_verdict=chdoc["z0_verdict"],
                       waveform_verdict=chdoc["waveform_verdict"],
                       failed=[{"run": d.run.label, **x} for x in chdoc["failed"]],
                       not_judged=[{"run": d.run.label, **x} for x in chdoc["not_judged"]],
                       warnings=own, channel=chdoc)
        run_docs.append(doc)
    errors = [{"run": r["label"], **r["error"]} for r in run_docs if "error" in r]
    verdict, note = _verdict(run_docs, errors)
    rows = SI.sweep_comparison(run_docs)
    try:
        SI.write_sweep_csv(rows, files["comparison_csv"])
    except OSError as e:
        raise S._write_error(folder, e) from None
    rule_d = {"accepted_step_s": accepted.step_s, "accepted_in": accepted_in, "halvings": accepted.halvings,
              "text": (f"Rule D (A3): the step accepted at the first corner of the first run solved "
                       f"({accepted_in}), h = {accepted.step_s:.4g} s, is reused by every later run and "
                       "corner, one run each; a reused run's timestep error is the first run's estimate at "
                       "that step (a run that needed a smaller start step, or whose ringing check fired, "
                       "repeated the acceptance: its corner says reused: false and its warnings say why).")}
    doc = {"kind": "si_sweep", "project": path.name, "board": proj.board_path().name, "channel": plan.name,
           "verdict": verdict, "verdict_note": note,
           "failed": [x for r in run_docs for x in r.get("failed", [])],
           "not_judged": [x for r in run_docs for x in r.get("not_judged", [])], "errors": errors,
           "kinds": list(kinds), "runs": run_docs, "comparison": rows, "rule_d": rule_d,
           "files": {"comparison_csv": files["comparison_csv"].resolve().as_posix(),
                     "waveform_csv": files["waveform_csv"].resolve().as_posix(),
                     "overlay_png": {k: p.resolve().as_posix() for k, p in files["overlay_png"].items()},
                     "z0_png": {k: p.resolve().as_posix() for k, p in z0_png.items()}},
           "assumptions": list(dict.fromkeys(assumptions)), "warnings": list(dict.fromkeys(warnings)),
           "versions": {"coppernicus": coppernicus.__version__, "extractor": EXTRACTOR_VERSION},
           "estimate": estimate, "stats": {"total_s": time.perf_counter() - t0, "runs": len(done)}}
    if quick:                                  # Task sectmerge: the quick level, flagged section by section
        doc["quick"] = True
        S._flag_quick(doc)
    doc = meshing.stamp(doc, xsection.MESHER)
    summary_path = base.with_name(base.name + ".json")
    doc["summary_file"] = summary_path.resolve().as_posix()
    text = json.dumps(C.jsonable(doc), indent=1, ensure_ascii=False, allow_nan=False)
    try:
        summary_path.write_text(text, encoding="utf-8")
    except OSError as e:
        raise S._write_error(folder, e) from None
    return json.loads(text)
