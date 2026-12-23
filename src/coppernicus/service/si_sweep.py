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
walked, looked up or solved again, and each such run's ``counts`` says so (``extraction_from: nominal``;
``reused_cuts``, the nominal's distinct cuts; ``solves`` and ``cut_hits`` 0: Step E review W M5). A
buffer with another edge is extracted again at its own t_r (the extractor's electrically-short rule
takes it), through the cache: its ``counts`` are its own. A buffer whose [Model] is the nominal's own,
or one already run (a selector's entry also named), adds no run: the document lists it in
``skipped_runs`` with the reason (review W M1).
A stackup variant is extracted on its own board, stackup and settings through the content-addressed
cache (a cut's key is its content: cuts a variant does not change are shared with the nominal and the
other variants); its ``counts`` are its own (``engine.si.variants`` "Cache": ``solves``,
``cut_hits``, ``distinct_cuts`` and the cache's counters), so a second sweep of the same variants solves
nothing (E4 M4).

Rule D (A3, G0). The step accepted at the first corner of the first run is reused by every later run and
corner, one run each (``solve.reuse_transient``); a run whose own start step is smaller than the accepted
step, or whose ringing check fires, repeats the acceptance and says so in its warnings. A reused run's
timestep error is the first run's estimate at that step, or the run's own line-interpolation bound when
larger (``solve.reuse_transient``): the document states it (``rule_d``).

The estimate (Step E review W I1) comes in two parts, each said before what it costs. (1) Before any
extraction: every extracting run's extraction (the nominal and each stackup variant, on its own board, stackup
and settings: ``service.si.extraction_estimate``, its walks and cache look-ups, the walks then reused by that
run's extraction; the other runs reuse the nominal's), summed: at most that many cuts to solve (cuts shared by
runs are counted in each). (2) Once the runs are built, before any transient: per run its first pair, later
corners, memory and time, and the totals, expected (rule D: each later run at the first run's start step, its
own first pair when its start step is smaller) and worst case (every run repeats its acceptance; halvings add
more to both). Each run is gated as ``si solve`` gates a channel, as soon as it is built (the nominal first):
its first pair beyond the run budget's steps, or its memory beyond this machine's, is ``solve_too_large``
unless ``confirm_large``; the totals are reported, never gated. When the first run's acceptance halves its
step, a revised expected total is said and documented (``estimate.revised``). ``cancelled()`` is asked before
and inside each extraction, between the runs and inside each (``solve_si``'s points): a cancel before the
first run is solved is the call's ``cancelled`` error; after it, the finished runs are kept and written, each
run not solved is a ``cancelled`` error and the sweep's verdict is ``error`` (review W M9: a multi-run call
never loses finished runs). A run that fails (cannot be built, over the run budget while it runs, an engine
error) is that run's error; the finished runs are kept and written, and the sweep's verdict is ``error``. """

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
    "and loss estimate as they are (A3: no cut walked, looked up or solved again; counts.reused_cuts = the "
    "nominal's distinct cuts, solves and cut_hits 0). A series R run replaces the part's value in the "
    "built circuit; a C load run adds a capacitor from each receiver's pad to ground, on top of the "
    "receiver model's own input capacitance.",
    "Stackup variants: each is extracted on the variant's board model, SI stackup and extractor settings "
    "(engine.si.variants: thicknesses re-stack the board model and rebuild the legs' graphs; the etch is "
    "the variant's extractor setting), through the content-addressed cache (identical cuts shared with the "
    "nominal and the other variants); its counts are its own.",
    "Rule D (A3, G0): the step accepted at the first corner of the first run is reused by every later run "
    "and corner, one run each; a run whose own start step is smaller, or whose ringing check fires, repeats "
    "the acceptance (its corner says reused: false and its warnings say why). A reused run's timestep error "
    "is the first run's estimate at that step, or the run's own line-interpolation bound when larger.",
    "The sweep's estimate: before any extraction, the extracting runs' cuts to solve (the nominal and each "
    "stackup variant; at most: cuts shared by runs counted in each); once built, before any transient, the "
    "transient's grid steps expected (rule D: later runs at the first run's start step) and worst case "
    "(every run repeats its acceptance; halvings add more). Each run is gated as si solve gates a channel "
    "(its first pair against the run budget, its memory against this machine's), as soon as it is built: "
    "over either needs confirm_large. The totals are reported, never gated.",
    "Buffers: a buffer whose [Model] is the nominal's own, or one already run, adds no run (skipped_runs "
    "says why).",
)


@dataclass(frozen=True)
class SweepRun:
    """One run of a sweep: its ``kind`` (:data:`NOMINAL_RUN` or one of :data:`KINDS`), ``label`` (unique in
    the sweep), ``value`` (the swept value, a unit in each key; {} for the nominal) and ``changes`` (in
    words). How it differs from the nominal: ``variant``, re-extract on the variant's board, stackup and
    settings; else the run is offered the nominal's extraction (taken when its shortest edge is the
    nominal's) and ``edit_channel(SiChannel)`` (the project's channel entry, e.g. another buffer),
    ``edit_inputs(ChannelInputs)`` / ``edit_built(BuiltChannel)`` (each corner's) change the channel before
    and after the build (``service.si.prepare_channel``)."""
    kind: str
    label: str
    value: Dict[str, Any]
    changes: Tuple[str, ...]
    variant: Optional[V.StackupVariant] = None
    edit_inputs: Optional[Callable[[Any], Any]] = None
    edit_built: Optional[Callable[[Any], Any]] = None
    edit_channel: Optional[Callable[[SiChannel], SiChannel]] = None
    skip: Optional[str] = None              # why the run is not run (review W M1: a buffer already run)


@dataclass
class _Done:
    """A run as it goes: prepared (``ready``) or failed (``error``), then solved (``docs``, ``entries``,
    ``waves``)."""
    run: SweepRun
    counts: Dict[str, int]
    ready: Optional[S.PreparedChannel] = None
    reused: bool = False                   # it took the nominal run's extraction as it is
    error: Optional[Dict[str, str]] = None
    warnings: List[str] = field(default_factory=list)
    docs: Optional[Dict[str, Any]] = None
    entries: Optional[Dict[str, Any]] = None
    waves: List[SiCornerWaves] = field(default_factory=list)
    skipped: Optional[str] = None          # not run, and why (review W M1)


# ---------------------------------------------------------------------- the runs of each kind

def _with_r(ref: str, r_ohm: float) -> Callable[[Any], Any]:
    """The channel inputs with series part ``ref``'s value ``r_ohm`` (a resistor's; raises ChannelBlocked when
    the built channel does not carry it as one)."""
    def edit(inputs):
        hit = [p for p in inputs.series_parts if p.ref == ref]
        if not hit or hit[0].element != "R":
            raise S.ChannelBlocked(E.SI_CHANNEL_INVALID,
                                   f"{ref} is not a series resistor of the built channel")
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
    """A project stackup variant as the engine's: its material overrides (``service.si.material_overrides``,
    as ``si.materials``' are built: only the dielectrics that set a material), its dielectric thicknesses
    (new totals), copper thicknesses by layer and copper etch (the variant's extractor setting; Step D fix V
    carry)."""
    m = v.materials
    return V.StackupVariant(
        v.name,
        materials=S.material_overrides(m, only_set=True),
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
        files = S.ibis_files(project, [model])
    except S.ChannelBlocked:
        return {}
    return {name: [e.model_name for e in sel.entries]
            for name, sel in files[model].index.model_selectors.items()}


def _buffer_runs(project: Project, ch: SiChannel) -> List[SweepRun]:
    """One run per [Model] (review W M1: a model named and also an entry of a named selector runs once;
    the later one is listed as skipped, with the run that covers it). The nominal's own [Model] adds no
    run: skipped here when the driver's ``buffer:`` names it, else (a selector the driver names) once the
    nominal is built (:func:`_prepare_runs`)."""
    d = ch.driver
    selectors = _selectors(project, d.model)
    first: Dict[str, SweepRun] = {}
    out: List[SweepRun] = []
    for name in ch.sweep.buffers:
        entries = selectors.get(name)
        for model in entries or [name]:
            label = f"buffer {model}" + (f" ({name})" if entries else "")
            via = f", an entry of [Model Selector] {name}," if entries else ""
            value = {"buffer": model, **({"model_selector": name} if entries else {})}
            if model == d.buffer:
                out.append(SweepRun(BUFFERS, label, value, (), skip=f"{NOMINAL_OWN} ([Model] {model}): "
                                    "the nominal run"))
                continue
            if model in first:
                if first[model].label != label:
                    out.append(SweepRun(BUFFERS, label, value, (), skip=f"[Model] {model} is run once, as "
                                        f"{first[model].label}"))
                continue
            first[model] = SweepRun(
                BUFFERS, label, value,
                (f"driver buffer {model}{via} in place of {d.buffer} (si model {d.model}): its tables, "
                 "levels and edge at each corner; the extraction is the nominal run's when its shortest "
                 "edge is the nominal's, else its own at its edge (through the cache)",),
                edit_channel=_with_buffer(model))
            out.append(first[model])
    return out


#: The runs each kind adds to the nominal.
_RUNS: Dict[str, Callable[[Project, SiChannel], List[SweepRun]]] = {
    CORNERS: _corner_runs, SERIES_R: _series_r_runs, BUFFERS: _buffer_runs, C_LOAD: _c_load_runs,
    STACKUP: _variant_runs}


def defined_kinds(project: Project, ch: SiChannel) -> List[str]:
    """The sweep kinds the project defines for ``ch``, in :data:`ALL_KINDS`'s order (what ``sweep=True``
    runs)."""
    s = ch.sweep
    have = {CORNERS: s.corners is not None or S.uses_ibis(ch), SERIES_R: bool(s.series_r_ohm),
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
    defined = defined_kinds(project, ch)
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
               "D9)" if CORNERS in missing and not S.uses_ibis(ch) else "")
        raise ServiceError(E.INVALID_INPUT,
                           f"{name}: channel {ch.name} defines no {', '.join(missing)} sweep{why}", how)
    return [k for k in ALL_KINDS if k in wanted]


def _variant_plan(plan: S.ChannelPlan, prepared: V.PreparedVariant) -> S.ChannelPlan:
    """The channel's plan on a variant board (``engine.si.variants.prepare_variant``'s legs: for a thickness,
    each leg's graph rebuilt on it and its path re-expressed); else the nominal plan."""
    if not prepared.variant.geometry:
        return plan
    return dataclasses.replace(plan, legs=[dataclasses.replace(leg, graph=g, path=q)
                                           for leg, (g, q) in zip(plan.legs, prepared.legs)])


# ---------------------------------------------------------------------- the sweep

def _error(code: str, message: str, hint: str) -> Dict[str, str]:
    return {"code": code, "message": message, "hint": hint}


NOMINAL_OWN = "the nominal's own buffer"
VARIANT_HINT = ("fix the stackup variant in the project (si.stackup_variants): name copper layers and "
                "dielectrics as KiCad does (a dielectric by the two copper layers it lies between, upper "
                "first), thicknesses in mm")


def _variant_inputs(board, stackup, settings, plan: S.ChannelPlan, variant: V.StackupVariant):
    """The variant prepared (``engine.si.variants.prepare_variant``: its board model, SI stackup, extractor
    settings, legs and warnings) and the channel's plan on it (raises EngineError or ValueError for a
    variant the board cannot take)."""
    prepared = V.prepare_variant(board, stackup, settings, [(leg.graph, leg.path) for leg in plan.legs],
                                 variant)
    return prepared, _variant_plan(plan, prepared)


def _plan_extractions(runs: Sequence[SweepRun], board, plan: S.ChannelPlan, stackup, settings, window_mm,
                      cache, workers: int, cancelled, path: Path, kinds: Sequence[str]
                      ) -> Tuple[Dict[str, Any], Dict[int, Any], Dict[int, Dict[int, Any]]]:
    """Part (1) of the estimate (module docstring; Step E review W I1), before any extraction: each
    extracting run's extraction estimate (the nominal and each stackup variant:
    ``service.si.extraction_estimate`` on its own board, plan, stackup and settings, i.e. its walks and
    cache look-ups) and their sum. Returns (the estimate, {run index: the variant's inputs, or the exception
    it raised}, {run index: the estimate's PathCutter per leg index}) for :func:`_prepare_runs`, whose
    extraction reuses those walks (each leg walked once per run: Step E fix W ruling 2). The nominal's
    estimate failing in the engine is the call's error; a variant's is that run's (its preparation says it
    again)."""
    rows: List[Dict[str, Any]] = []
    variants: Dict[int, Any] = {}
    walks: Dict[int, Dict[int, Any]] = {}
    budget = S.memory_budget()                                  # one reading for all the runs
    loss_seen: set = set()                      # the loss estimates' layer situations: shared by the runs
    for k, run in enumerate(runs):
        if run.skip:
            continue
        row: Dict[str, Any] = {"run": run.label, "kind": run.kind}
        if run.kind != NOMINAL_RUN and run.variant is None:      # reused; a buffer with another edge: cache
            rows.append(dict(row, extraction_from=NOMINAL_RUN if run.kind != BUFFERS else "nominal_or_cache"))
            continue
        b, p, st, se = board, plan, stackup, settings
        if run.variant is not None:
            try:
                prepared, p = variants[k] = _variant_inputs(board, stackup, settings, plan, run.variant)
            except (EngineError, ValueError) as e:
                variants[k] = e
                rows.append(dict(row, error=E.INVALID_PROJECT))
                continue
            b, st, se = prepared.board, prepared.stackup, prepared.settings
        try:
            est = S.extraction_estimate(b, p, st, se, window_mm, cache, workers, cancelled=cancelled,
                                        cutters=walks.setdefault(k, {}), loss_seen=loss_seen, budget=budget)
        except Cancelled:
            raise ServiceError(E.CANCELLED, f"SI sweep of {plan.name} cancelled") from None
        except (EngineError, ValueError, RuntimeError) as e:
            if run.kind == NOMINAL_RUN:
                raise ServiceError(E.SOLVE_FAILED, f"{path.name}: SI sweep of {plan.name}: the nominal "
                                   f"channel: {e}", S.HINTS[E.SOLVE_FAILED]) from None
            rows.append(dict(row, error=E.SOLVE_FAILED))
            continue
        rows.append(dict(row, **{key: est[key] for key in ("distinct_cuts", "cached_cuts", "cuts_to_solve",
                                                             "relevance_to_solve_count", "loss_solves_count",
                                                             "loss_quick_solves_count",
                                                             "time_s", "workers",
                                                             "workers_why", "workers_warning",
                                                             "worker_memory_bytes", "memory_budget_bytes",
                                                             "memory_budget_limited_by")}))
        if est["total_to_solve_max_count"] is not None:      # an accuracy target: its calibration and range
            rows[-1].update({key: est[key] for key in ("calibration_4h_to_solve_count",
                                                       "calibration_reps_to_solve_count",
                                                       "window_growth_to_solve_count",
                                                       "total_to_solve_count", "total_to_solve_max_count",
                                                       "time_max_s")})
    own = [r for r in rows if "cuts_to_solve" in r]
    todo = sum(r["cuts_to_solve"] for r in own)
    rel = sum(r["relevance_to_solve_count"] for r in own)
    skins, quick = (sum(r[k] for r in own) for k in ("loss_solves_count", "loss_quick_solves_count"))
    seconds = math.fsum(r["time_s"] for r in own)
    each = ", ".join(f"{r['run']} {r['cuts_to_solve']}" for r in own)
    reuse = len([r for r in rows if r.get("extraction_from")])
    ranged = [r for r in own if "total_to_solve_max_count" in r]
    target = {} if not ranged else {key: sum(r[key] for r in ranged) for key in
                                    ("calibration_4h_to_solve_count", "calibration_reps_to_solve_count",
                                     "window_growth_to_solve_count", "total_to_solve_count",
                                     "total_to_solve_max_count")}
    if ranged:
        target["time_max_s"] = math.fsum(r["time_max_s"] for r in ranged)
    text = (f"{plan.name}: sweep of {len(rows)} run(s) ({', '.join(kinds)} around the nominal), its "
            f"extractions before any run: {'' if ranged else 'at most '}{todo} cut(s) to solve ({each}; cuts "
            f"shared by runs are counted in each"
            + ("" if ranged else "; window growth and subdivision can add cuts") + ")"
            + (f" and {rel} relevance-distance cut(s) (section merging)" if rel else "")
            + (f" and {skins} skin factor(s) for the loss estimates, {quick} more on the 4h mesh"
               if skins or quick else "")
            + (f"; the cells' calibration: about {target['calibration_4h_to_solve_count']} 4h solve(s) and "
               f"{target['calibration_reps_to_solve_count']} quick representative(s); about "
               f"{target['total_to_solve_count']} solve(s) in all, at most "
               f"{target['total_to_solve_max_count']}, about {seconds:.0f} s and at most "
               f"{target['time_max_s']:.0f} s in one process; {budget.text}" if ranged
               else f", about {seconds:.0f} s in one process; {budget.text}")
            + "".join(f"; {w} worker(s) used: {why}" + (f"; warning: {warn}" if warn else "")
                      for w, why, warn in dict.fromkeys((r["workers"], r["workers_why"], r["workers_warning"])
                                                        for r in own))
            + (f"; {reuse} run(s) reuse the nominal's extraction (a buffer with another edge "
               "through the cache)" if reuse else ""))
    total = {"cuts_to_solve": todo, "relevance_to_solve_count": rel, "loss_solves_count": skins,
             "loss_quick_solves_count": quick, "time_s": seconds, **target}
    return ({"runs": rows, "total": total, "text": text}, variants, walks)


def _prepare_runs(runs: Sequence[SweepRun], board, proj: Project, plan: S.ChannelPlan, stackup, settings,
                  window_mm, cache, workers: int, progress, cancelled, path: Path, variants: Dict[int, Any],
                  confirm_large: bool, walks: Optional[Dict[int, Dict[int, Any]]] = None,
                  held: Optional[S.SiHeld] = None) -> List[_Done]:
    """Every run prepared (extracted or reusing the nominal's, built, sized), each gated as soon as it is
    built (as ``si solve`` gates a channel: ``service.si.too_large``; Step E review W I1), the nominal
    first; the nominal's failure is the call's, another run's is that run's error.
    ``service.si.prepare_channel`` hears no ``said`` (each run's hooks: ``service.si.RunHooks``, with the
    walks of its estimate, ``walks``): part (1) of the sweep's estimate said its extractions, part (2) says
    the transients (review W M2). ``held`` (0.6.x Task 2.1): receives the nominal run's solved cuts and
    walks."""
    keys = V.count_keys(cache)
    done: List[_Done] = []
    nominal: Optional[S.PreparedChannel] = None
    ch = proj.si.channel(plan.name)
    for k, run in enumerate(runs):
        d = _Done(run, {**{key: 0 for key in keys}, "reused_cuts": 0}, skipped=run.skip)
        if run.skip:
            done.append(d)
            continue
        if (run.kind == BUFFERS and nominal is not None and nominal.ibis is not None
                and run.value.get("buffer") == nominal.ibis["driver"].get("buffer")):
            d.skipped = f"{NOMINAL_OWN} ([Model] {run.value['buffer']}): the nominal run"
            done.append(d)
            continue
        S.check_cancel(cancelled, f"SI sweep of {plan.name}")
        if progress is not None:
            progress(f"{plan.name}: sweep, preparing {run.label} ({k + 1}/{len(runs)})")
        raw: List[Any] = []
        try:
            walked = (walks or {}).pop(k, None)             # the estimate's walks (one walk per leg)
            if run.kind == NOMINAL_RUN:
                d.ready = nominal = S.prepare_channel(board, proj, plan, stackup, settings, window_mm, cache,
                                                      workers, progress, cancelled, None,
                                                      hooks=S.RunHooks(raw=raw, cutters=walked, held=held))
            elif run.variant is not None:
                inputs = variants.get(k)
                if inputs is None:
                    try:
                        inputs = _variant_inputs(board, stackup, settings, plan, run.variant)
                    except (EngineError, ValueError) as e:
                        inputs = e
                if isinstance(inputs, Exception):
                    d.error = _error(E.INVALID_PROJECT, f"{plan.name}, {run.label}: {inputs}", VARIANT_HINT)
                    done.append(d)
                    continue
                prepared, plan_v = inputs
                d.ready = S.prepare_channel(prepared.board, proj, plan_v, prepared.stackup, prepared.settings,
                                            window_mm, cache, workers, progress, cancelled, None,
                                            hooks=S.RunHooks(raw=raw, cutters=walked))
                d.warnings = ([f"stackup: {w}" for w in prepared.stackup_warnings]
                              + list(prepared.mask_warnings))
            else:
                proj_r = proj if run.edit_channel is None else _with_channel(proj, run.edit_channel(ch))
                d.ready = S.prepare_channel(board, proj_r, plan, stackup, settings, window_mm, cache, workers,
                                            progress, cancelled, None,
                                            hooks=S.RunHooks(reuse=nominal, edit_inputs=run.edit_inputs,
                                                             edit_built=run.edit_built, raw=raw))
        except S.ChannelBlocked as b:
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
            if S.too_large(d.ready.estimate) and not confirm_large:      # as si solve, per run (I1)
                later = len([r for r in runs[k + 1:] if not r.skip])
                raise ServiceError(E.SOLVE_TOO_LARGE, f"{path.name}: SI sweep of {plan.name}, run "
                                   f"{run.label} (checked once built, before any transient"
                                   + (f"; the {later} later run(s) not prepared" if later else "")
                                   + f"): {d.ready.estimate['text']}", S.TOO_LARGE_HINT)
            d.reused = (nominal is not None and d.ready is not nominal
                        and d.ready.extracted is nominal.extracted)
            if d.reused:                                                    # review W M5: no look-up made
                cuts = done[0].counts.get("distinct_cuts", 0)
                d.counts.update(distinct_cuts=cuts, reused_cuts=cuts)
            else:
                d.counts = {**V.extraction_counts(raw, keys), "reused_cuts": 0}
        done.append(d)
    return done


def _transient_estimate(done: Sequence[_Done], name: str, kinds: Sequence[str]) -> Dict[str, Any]:
    """Part (2) of the sweep's estimate (module docstring): per run its first pair, later corners, memory
    and time, expected (rule D) and worst case (every run repeats its acceptance), and the totals; which
    runs are over a run's budget (each was gated as it was built; listed here once confirm_large let it
    through)."""
    from coppernicus.engine.si import solve as so
    first = done[0].ready
    h_first = first.start.h0_s
    rows = []
    for k, d in enumerate(done):
        if d.ready is None:
            rows.append({"run": d.run.label, "kind": d.run.kind, "memory_bytes": 0,
                         "expected": {"steps": 0, "time_s": 0.0}, "worst_case": {"steps": 0, "time_s": 0.0},
                         "error": d.error["code"]})
            continue
        t = d.ready.estimate["transient"]
        repeats = k == 0 or d.ready.start.h0_s < h_first
        worst = int(t["steps"]) + int(t["steps_later_corners"])
        steps = worst if repeats else int(t["corner_count"]) * int(math.ceil(t["stop_s"] / h_first - 1e-9))
        per = t["time_per_step_s"]
        rows.append({"run": d.run.label, "kind": d.run.kind, "start_step_s": d.ready.start.h0_s,
                     "stop_s": t["stop_s"], "corner_count": int(t["corner_count"]),
                     "first_pair_step_count": int(t["steps"]), "repeats_acceptance": repeats,
                     "expected": {"steps": steps, "time_s": steps * per},
                     "worst_case": {"steps": worst, "time_s": worst * per},
                     "memory_bytes": int(t["memory_bytes"]), "time_per_step_s": per,
                     "exceeds_steps": bool(t["exceeds_steps"]), "exceeds_memory": bool(t["exceeds_memory"]),
                     "extraction": dict(d.ready.estimate["extraction"])})
    max_steps = so.DEFAULT_MAX_STEPS
    machine = S.machine_memory_bytes()
    total = {key: {"steps": sum(r[key]["steps"] for r in rows),
                   "time_s": math.fsum(r[key]["time_s"] for r in rows)} for key in ("expected", "worst_case")}
    memory = max(r["memory_bytes"] for r in rows)
    over = [r["run"] for r in rows if r.get("exceeds_steps") or r.get("exceeds_memory")]
    text = (f"{name}: sweep of {len(rows)} run(s) ({', '.join(kinds)} around the nominal), its transients: "
            f"expected {total['expected']['steps']} grid steps in all (rule D: the later runs at the first "
            f"run's start step, one run per corner), worst case {total['worst_case']['steps']} (every run "
            "repeats its acceptance; halvings add more to both); each run's first pair against the run "
            f"budget of {max_steps} steps and its memory against this machine's"
            + (f" ({machine / 2 ** 30:.3g} GB)" if machine else "")
            + (f": over it in {', '.join(over)} (confirm_large)" if over else ": every run within them")
            + f"; at most {memory / 2 ** 20:.3g} MB in one run; about {total['expected']['time_s']:.3g} s "
            f"expected, {total['worst_case']['time_s']:.3g} s worst case (a measured per-step figure, not a "
            "bound)")
    return {"runs": rows, "total": {**total, "memory_bytes": memory, "machine_memory_bytes": machine,
                                    "max_steps": max_steps, "runs_over_budget": over},
            "text": text}


def _revised(estimate: Dict[str, Any], done: Sequence[_Done], accepted,
             name: str) -> Optional[Dict[str, Any]]:
    """The expected total again once the first run's acceptance halved its step (I1), None when it did
    not: the first run's acceptance as run (``accepted.estimate.steps``) and its later corners at the
    accepted step, the later runs that reuse it at the accepted step (each corner one run), a run that
    repeats its acceptance at its own first figure (halvings add more)."""
    rows = estimate["runs"]
    h = accepted.step_s
    if not h < done[0].ready.start.h0_s * (1.0 - 1e-9):
        return None
    steps, seconds = 0, 0.0
    for k, r in enumerate(rows):
        if "error" in r:
            continue
        at_h = int(math.ceil(r["stop_s"] / h - 1e-9))
        n = (int(accepted.estimate.steps) + (r["corner_count"] - 1) * at_h if k == 0
             else r["expected"]["steps"] if r["repeats_acceptance"] else r["corner_count"] * at_h)
        steps += n
        seconds += n * r["time_per_step_s"]
    text = (f"{name}: the first run's acceptance halved the step {accepted.halvings} time(s), to {h:.4g} s: "
            f"the later runs reuse it, expected {steps} grid steps in all now (was "
            f"{estimate['total']['expected']['steps']}), about {seconds:.3g} s (a measured per-step figure, "
            "not a bound)")
    return {"accepted_step_s": h, "halvings": int(accepted.halvings),
            "expected": {"steps": steps, "time_s": seconds}, "text": text}


CANCEL_HINT = "run the sweep again to solve them (the finished runs' extractions are in the cache)"


def _solve_runs(done: Sequence[_Done], confirm_large: bool, progress, cancelled, name: str, revise=None):
    """Each prepared run's transient, between them a cancel check (rule D: the first acceptance reused);
    a run over the budget while it runs or failing in the engine is its error. A cancel before the first
    run is solved is the call's ``cancelled`` error; after it (review W M9) each run not solved becomes a
    ``cancelled`` error and the finished runs are kept. ``revise(accepted)`` hears the first acceptance.
    Returns the acceptance, the run it came from and how many runs had finished at a cancel (else None)."""
    accepted, accepted_in = None, None
    stopped = None
    todo = [d for d in done if d.ready is not None]
    for k, d in enumerate(done, 1):
        if d.ready is None:
            continue
        try:
            S.check_cancel(cancelled, f"SI sweep of {name}")
            if progress is not None:
                progress(f"{name}: sweep run {k} of {len(done)} ({d.run.label})")
            d.docs, d.entries, d.waves = S.run_corners(d.ready, confirm_large, progress, cancelled,
                                                       reuse=accepted)
        except ServiceError as e:
            if e.code == E.CANCELLED:
                stopped = k
                break
            if e.code != E.SOLVE_TOO_LARGE:
                raise
            d.error = _error(e.code, e.message, e.hint)
        except Cancelled:
            stopped = k
            break
        except (EngineError, ValueError, RuntimeError) as e:
            d.error = _error(E.SOLVE_FAILED, f"{name}, {d.run.label}: {e}", S.HINTS[E.SOLVE_FAILED])
        else:
            if accepted is None:
                accepted, accepted_in = d.ready.accepted, d.run.label
                if revise is not None:
                    revise(accepted)
    if stopped is None:
        return accepted, accepted_in, None
    finished = [d for d in todo if d.docs is not None]
    if not finished:
        raise ServiceError(E.CANCELLED, f"SI sweep of {name} cancelled")
    for d in todo:
        if d.docs is None and d.error is None:
            d.docs, d.entries, d.waves = None, None, []
            d.error = _error(E.CANCELLED, f"{name}, {d.run.label}: not solved: the sweep was cancelled after "
                             f"{len(finished)} of its {len(todo)} run(s)", CANCEL_HINT)
    return accepted, accepted_in, (len(finished), len(todo))


def _labelled(d: _Done) -> List[SiCornerWaves]:
    """The run's waves, each labelled by the run (and its corner when it has several)."""
    return SI.sweep_labelled(d.run.label, d.waves)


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
             session: Optional[Session] = None, quick: bool = False,
             super_quick: bool = False, held: Optional[S.SiHeld] = None,
             target_pct: Optional[float] = None) -> Dict[str, Any]:
    """The sweep of one SI channel (``channel``: its name, needed when the project has several), as
    ``coppernicus si sweep --json`` prints it (module docstring): ``sweep`` True (every kind the project
    defines for the channel) or the kinds to run (:data:`ALL_KINDS`). Written into ``out_dir`` (default:
    this session's folder): ``<project>_<channel>_si_sweep.json`` (the document), ``..._si_sweep.csv``
    (the comparison: per run, corner, probe and edge), ``..._si_sweep_waves.csv`` (every run's waveforms),
    one overlay PNG per kind (``..._si_sweep_<kind>.png``: the nominal and that kind's runs) and the Z0
    PNGs (the nominal's, and each stackup variant's). ``said(channel, estimate)`` hears the sweep's
    estimate (module docstring): its extractions before any (``stage`` "sweep_extraction"), its transients
    once the runs are built (``stage`` "sweep"), and a revised total when the first run's acceptance halved
    its step (``stage`` "sweep_revised"); ``progress(text)`` each run and stage. ``quick``: the quick level,
    as ``solve_si``'s (Task sectmerge); ``super_quick``: the super quick level, as ``solve_si``'s (owner
    ruling 2026-12-07). ``project``: a project file or a :class:`~coppernicus.project.Project` held in
    memory, as ``solve_si``'s; ``held`` (0.6.x Task 2.1): a :class:`~coppernicus.service.si.SiHeld` that
    receives the nominal run's extraction, solved cuts, waves, threshold lines and levels (the first
    finished run's when the nominal did not finish) and every finished run's (label, waves). ``target_pct``:
    the accuracy target, as ``solve_si``'s (0.6.x Task 3.2)."""
    t0 = time.perf_counter()
    S.check_level(quick, super_quick, target_pct)
    session = session or Session()
    names_in = [channel] if isinstance(channel, str) else (list(channel) if channel else None)
    path, proj, board, names, plans, _, load_warn = S.load_channels(project, names_in, session, one=True,
                                                             verb="sweep")      # before any plan (M7)
    (plan,) = plans
    ch = proj.si.channel(plan.name)
    kinds = _kinds(sweep, proj, ch, path.name)
    proj = _sweep_corners(proj, ch)                 # every run at the sweep's corners (Q1 a)
    ch = proj.si.channel(plan.name)
    runs = [SweepRun(NOMINAL_RUN, NOMINAL_RUN, {}, ("the nominal channel: the project's values",))]
    for kind in kinds:
        runs += _RUNS[kind](proj, ch)
    stackup = S.project_stackup(board, proj, path.name)
    settings = S.project_settings(proj, quick, super_quick, target_pct)
    n, _ = S.resolve_workers(workers)
    folder = S.out_folder(Path(out_dir) if out_dir else session.out_dir() / "si")
    cache = default_cache()
    window_mm = proj.si.options.window_mm
    with session.solving():
        extraction, variants, walks = _plan_extractions(runs, board, plan, stackup, settings, window_mm,
                                                        cache, n, cancelled, path, kinds)
        if said is not None:                        # before any extraction (review W I1)
            said(plan.name, {"channel": plan.name, "stage": "sweep_extraction", "extraction": extraction,
                             "text": extraction["text"]})
        done = _prepare_runs(runs, board, proj, plan, stackup, settings, window_mm, cache, n, progress,
                             cancelled, path, variants, confirm_large, walks, held)
        walks.clear()                               # any walk not taken (a skipped or failed run)
        skipped = [d for d in done if d.skipped]
        done = [d for d in done if not d.skipped]
        estimate = dict(_transient_estimate(done, plan.name, kinds), extraction=extraction, revised=None)
        if said is not None:                        # once built, before any transient
            said(plan.name, dict(estimate, channel=plan.name, stage="sweep"))

        def revise(accepted):
            estimate["revised"] = _revised(estimate, done, accepted, plan.name)
            if said is not None and estimate["revised"] is not None:
                said(plan.name, dict(estimate["revised"], channel=plan.name, stage="sweep_revised"))
        accepted, accepted_in, cancel = _solve_runs(done, confirm_large, progress, cancelled, plan.name,
                                                    revise)
    finished = [d for d in done if d.docs is not None]
    if not finished:
        raise ServiceError(done[0].error["code"], f"{path.name}: SI sweep of {plan.name}: no run solved. "
                           + " ".join(f"{d.run.label}: {d.error['message']}." for d in done),
                           done[0].error["hint"])
    doc = _document(path, proj, plan, kinds, done, accepted, accepted_in, estimate, stackup, folder,
                    load_warn, t0, skipped=skipped, cancel=cancel, quick=quick, super_quick=super_quick,
                    target_pct=target_pct)
    if held is not None:
        _hold(held, plan.name, done, finished, folder)
    return doc


def _hold(held: S.SiHeld, name: str, done: Sequence[_Done], finished: Sequence[_Done], folder: Path) -> None:
    """What the app keeps of the sweep (0.6.x Task 2.1): the reference run's (the nominal, else the first
    finished, as the overlay PNGs take it) extraction, waves, threshold lines and levels, and each finished
    run's (label, waves). Its cuts are the nominal's (another run's are not held): when the reference is
    another run with its own extraction (the nominal's transient failed), no cut is held, as none gave its
    numbers (review M1); the walks stay (the copper path is the same board's in every run)."""
    ref = done[0] if done[0].docs is not None else finished[0]
    if ref is not done[0] and not ref.reused:
        held.cuts.pop(name, None)
    held.extractions[name] = ref.ready.extraction
    held.waves[name] = list(ref.waves)
    held.thresholds[name] = S.threshold_lines(ref.ready)
    held.levels[name] = (ref.ready.v_low_v, ref.ready.v_high_v)
    held.sweep_runs[name] = [(d.run.label, list(d.waves)) for d in finished]
    held.keep_only([name])
    held.out_dir = folder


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
              stackup, folder: Path, load_warn: List[str], t0: float, *, skipped: Sequence[_Done] = (),
              cancel: Optional[Tuple[int, int]] = None, quick: bool = False, super_quick: bool = False,
              target_pct: Optional[float] = None) -> Dict[str, Any]:
    """Write the sweep's files and its document (module docstring): ``skipped`` the runs not run (review
    W M1), ``cancel`` (finished, of) when the sweep was cancelled after a finished run (review W M9);
    ``quick``: flag the quick level; ``super_quick``: the super quick level (flags, disclaimer, each CSV's
    first row); ``target_pct``: the accuracy target asked for (its mode line)."""
    stem = safe_file_name(path.stem)
    bases, name_warn = S.file_bases(stem, [c.name for c in proj.si.channels], {plan.name})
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
        SI.write_sweep_wave_csv([(d.run.label, d.waves) for d in finished], files["waveform_csv"],
                                disclaimer=SI.SUPER_QUICK_DISCLAIMER if super_quick else None)
        for kind, png in files["overlay_png"].items():
            shown = [d for d in finished if d.run.kind in (NOMINAL_RUN, kind)]
            SI.write_wave_png([w for d in shown for w in _labelled(d)], S.threshold_lines(ref.ready), png,
                              title=f"{plan.name}: sweep of {kind}", v_low_v=ref.ready.v_low_v,
                              v_high_v=ref.ready.v_high_v)
        for k, d in enumerate(done):
            if d.ready is not None and not d.reused:
                z0_png[d.run.label] = SI.write_png(d.ready.extraction, base.with_name(
                    f"{base.name}_z0.png" if k == 0 else f"{base.name}_z0_run{k}.png"))
    except OSError as e:
        raise S.write_error(folder, e) from None
    nominal_warn = S.channel_warnings(nominal.ready) if nominal.ready is not None else []
    warnings = load_warn + [f"stackup: {w}" for w in stackup.warnings] + S.pi_copper_warning(proj)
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
            own += [w for w in S.channel_warnings(d.ready) if w not in nominal_warn]
            assumptions += d.ready.assumptions + list(d.ready.extraction.assumptions)
        warnings += [f"{plan.name}, {d.run.label}: {w}" for w in own]
        if d.docs is None:
            doc.update(verdict=SI.ERROR, error=dict(d.error), warnings=own)
        else:
            z0 = z0_png.get(d.run.label) or z0_png.get(NOMINAL_RUN) or next(iter(z0_png.values()))
            png = files["overlay_png"].get(d.run.kind) or next(iter(files["overlay_png"].values()))
            chdoc = SI.solve_channel_doc(S.channel_document(d.ready, d.docs, files["waveform_csv"], png, z0),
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
    cancelled = None
    if cancel is not None:
        cancelled = {"finished_count": cancel[0], "run_count": cancel[1],
                     "text": f"cancelled after {cancel[0]} of {cancel[1]} run(s): the finished runs are kept "
                             "and written; each run not solved is a cancelled error"}
        note = f"{cancelled['text'].capitalize()}. {note}"
    rows = SI.sweep_comparison(run_docs)
    try:
        SI.write_sweep_csv(rows, files["comparison_csv"],
                           disclaimer=SI.SUPER_QUICK_DISCLAIMER if super_quick else None)
    except OSError as e:
        raise S.write_error(folder, e) from None
    rule_d = {"accepted_step_s": accepted.step_s, "accepted_in": accepted_in, "halvings": accepted.halvings,
              "text": (f"Rule D (A3): the step accepted at the first corner of the first run solved "
                       f"({accepted_in}), h = {accepted.step_s:.4g} s, is reused by every later run and "
                       "corner, one run each; a reused run's timestep error is the first run's estimate at "
                       "that step, or the run's own line-interpolation bound when larger (a run that needed "
                       "a smaller start step, or whose ringing check fired, repeated the acceptance: its "
                       "corner says reused: false and its warnings say why).")}
    doc = {"kind": "si_sweep", "project": path.name if proj.path is not None else "",
           "board": proj.board_path().name, "channel": plan.name,
           "verdict": verdict, "verdict_note": note,
           "failed": [x for r in run_docs for x in r.get("failed", [])],
           "not_judged": [x for r in run_docs for x in r.get("not_judged", [])], "errors": errors,
           "kinds": list(kinds), "runs": run_docs, "comparison": rows, "rule_d": rule_d,
           "skipped_runs": [{"label": d.run.label, "kind": d.run.kind, "value": dict(d.run.value),
                             "reason": d.skipped} for d in skipped],
           "cancelled": cancelled,
           "files": {"comparison_csv": files["comparison_csv"].resolve().as_posix(),
                     "waveform_csv": files["waveform_csv"].resolve().as_posix(),
                     "overlay_png": {k: p.resolve().as_posix() for k, p in files["overlay_png"].items()},
                     "z0_png": {k: p.resolve().as_posix() for k, p in z0_png.items()}},
           "assumptions": list(dict.fromkeys(assumptions)), "warnings": list(dict.fromkeys(warnings)),
           "versions": {"coppernicus": coppernicus.__version__, "extractor": EXTRACTOR_VERSION},
           "estimate": estimate, "stats": {"total_s": time.perf_counter() - t0, "runs": len(done)},
           }
    S.stamp_level(doc, proj, quick, super_quick, sections=doc, target_pct=target_pct)   # the level
    doc = meshing.stamp(doc, xsection.MESHER)
    summary_path = base.with_name(base.name + ".json")
    doc["summary_file"] = summary_path.resolve().as_posix()
    text = json.dumps(C.jsonable(doc), indent=1, ensure_ascii=False, allow_nan=False)
    try:
        summary_path.write_text(text, encoding="utf-8")
    except OSError as e:
        raise S.write_error(folder, e) from None
    return json.loads(text)
