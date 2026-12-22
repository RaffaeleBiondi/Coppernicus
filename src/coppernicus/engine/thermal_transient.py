"""The board's temperature over time: C·dT/dt + G·T = P(t) on the grid of the board temperature
(:mod:`coppernicus.engine.thermal`).

* **G** is KiPI's own heat model, the matrix ``solve --thermal`` factorizes
  (:func:`coppernicus.engine.thermal.thermal_matrix`).
* **C**: the copper of each cell (all of it or none, read at the cell's centre, as KiPI reads it for
  G), the laminate (half of each dielectric to the copper layer on each side) and the parts' bodies
  (:mod:`coppernicus.engine.part_bodies`: the box of the footprint's 3D model, or the user's number).
* **P(t)**: one power-tree solve per load state gives its heat, placed as the board temperature
  places it. The heat stays the same while the state lasts: the copper is solved once, at
  ``settings.copper_temp_c``.
* **Time**: implicit Euler, one factorization of G + C/dt for the run and one substitution per step.
  A step across a change of state takes the mean heat of the step, so no energy is lost. The same run
  at dt/2, side by side, gives the largest difference at any cell and step.

Only curves (probes, parts, the hottest cell) are kept at every step; whole maps only at the saved
instants.
"""

from __future__ import annotations

import dataclasses
import math
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import scipy.sparse as sp
import shapely
from kipi.core.mesh.mesher import MeshError
from kipi.core.progress import Canceled
from kipi.core.solver import direct
from kipi.dc.pi.tree import solve_tree
from kipi.dc.solver import SolveError
from kipi.dc.solver.setup import REF_TEMP_C
from kipi.dc.thermal.model import board_geometry

from coppernicus.engine import superlu_order, thermal
from coppernicus.engine.ac import total_memory_bytes
from coppernicus.engine.board import Board, EngineError, with_board_warnings
from coppernicus.engine.part_bodies import part_bodies
from coppernicus.engine.pisetup import to_pisetup
from coppernicus.engine.solve import Cancelled
from coppernicus.engine.thermal import ThermalMatrix, thermal_matrix, thermal_settings, thermal_size
from coppernicus.engine.tree import (
    check_grounds,
    explain_tree_error,
    kipi_tree_warnings,
    loads_not_reached,
    outer_converged,
)
from coppernicus.project import Project
from coppernicus.results import TemperatureMap
from coppernicus.temperature import dissipation_text
from coppernicus.thermal_transient import (
    COPPER_J_MM3_K,
    FROM_MODEL,
    FROM_USER,
    LAMINATE_J_MM3_K,
    MIN_STATE_STEPS,
    NO_CAPACITY,
    PART_J_MM3_K,
    TIME_EPS,
    EnergyBalance,
    HeatCapacity,
    HeatProbe,
    PartBody,
    PartCurve,
    PartHeatOverride,
    ProbeCurve,
    SavedMaps,
    StateHeat,
    ThermalRun,
    ThermalTransientRequest,
    ThermalTransientResult,
    TimelineStep,
    TimeStepCheck,
    TransientEstimate,
    check_request,
    round_down,
)

# The laminate total against its check (the board's thickness less its copper): a larger
# difference is warned of.
LAMINATE_TOLERANCE = 0.05


class TransientTooLarge(EngineError):
    """The estimate is over this machine's memory and the run was not confirmed: nothing was
    solved. ``estimate`` says what it needs."""

    def __init__(self, estimate: TransientEstimate):
        super().__init__(estimate.text)
        self.estimate = estimate


# ---------------------------------------------------------------------- the request

def _check_request(project: Project, request: ThermalTransientRequest) -> Dict[str, float]:
    """Each timeline's span (s). Raises :class:`EngineError` for a request that cannot run."""
    try:
        spans = check_request(request)
    except ValueError as e:
        raise EngineError(f"Thermal transient: {e}") from None
    nets = {r.net for r in project.rails}
    for name, state in request.states.items():
        unknown = [net for net in state.loads if net not in nets]
        if unknown:
            raise EngineError(f"Thermal transient: state {name!r} sets the loads of {', '.join(unknown)}, "
                              f"not a rail of the project (rails: {', '.join(sorted(nets)) or 'none'})")
    return spans


def check_parts(board: Board, refs: Sequence[str], what: str) -> None:
    """Raises :class:`EngineError` when a reference in ``refs`` (the project's ``what``) is not on the
    board, before anything is solved."""
    unknown = sorted(set(refs) - {f.reference for f in board.snapshot.footprints})
    if unknown:
        raise EngineError(f"Thermal transient: {what} names {', '.join(unknown)}, not on the board")


def _step_count(span: float, dt: float) -> int:
    return max(1, math.ceil(span / dt - TIME_EPS))


def _check_count(span: float, steps: int, until: Optional[float]) -> int:
    """How many of the run's steps the dt/2 check covers."""
    return steps if until is None else min(steps, math.ceil(until / (span / steps) - TIME_EPS))


def _save_steps(request: ThermalTransientRequest, timeline: Sequence[TimelineStep], span: float,
                steps: int) -> List[Tuple[float, int]]:
    """(requested instant, step) of each map of this timeline."""
    wanted = [s.t1_s for s in timeline] if request.save_at_s is None else sorted(set(request.save_at_s))
    dt = span / steps
    return [(float(t), min(steps, int(round(t / dt)))) for t in wanted if t <= span + TIME_EPS * dt]


# ---------------------------------------------------------------------- the estimate

# A step's factorization in SuperLU's symmetric order against the board temperature's fit, which was
# measured with KiPI's order: 0.29 to 0.55 on square boards of 2 to 12 layers and 25,000 to 400,000
# unknowns (macOS arm64). This stays above all of them.
SYMMETRIC_MEMORY = 0.75


def thermal_transient_estimate(board: Board, project: Project,
                               request: ThermalTransientRequest) -> TransientEstimate:
    """What the transient would cost, without solving anything. Raises :class:`EngineError` for a
    request that cannot run (a gap in a timeline, an unknown state...)."""
    spans = _check_request(project, request)
    size = thermal_size(board, project.thermal)
    n, nl = size.unknowns, size.layers
    steps = {name: _step_count(span, request.dt_s) for name, span in spans.items()}
    checks = {name: 2 * _check_count(spans[name], steps[name], request.check_until_s) for name in spans}
    factorizations = 2 if any(checks.values()) else 1
    factor = factorizations * thermal.thermal_ram_estimate(n, nl, None).bytes
    symmetric = superlu_order.active("thermal")
    order = f" × {SYMMETRIC_MEMORY:g}, for SuperLU's symmetric order" if symmetric else ""
    if symmetric:
        factor *= SYMMETRIC_MEMORY
    # The matrix (at most 7 values of 12 bytes a row) three times over while G + C/dt is made, and
    # about eight vectors, with one heat vector per state.
    used = {s.state for steps_ in request.timelines.values() for s in steps_ if s.state is not None}
    step_bytes = n * (3 * 7 * 12 + 8 * (8 + len(used)))
    kept = nl if request.all_layers else min(nl, 2)
    parts = len(board.snapshot.footprints)
    saved = 0.0
    for name, timeline in request.timelines.items():
        maps = len(_save_steps(request, timeline, spans[name], steps[name]))
        saved += maps * kept * size.nx * size.ny * 4
        saved += (steps[name] + 1) * (8 * (3 + len(request.probes)) + 4 * 2 * parts)
    total = factor + step_bytes + saved
    machine = total_memory_bytes()
    risk = bool(machine and total > machine)
    substitutions = sum(steps.values()) + sum(checks.values())
    amount = thermal._size_text
    text = (f"Temperature over time: {size.nx} × {size.ny} cells of {size.cell_mm:.3g} mm, {size.cells:,} "
            f"inside the board, × {nl} copper layers: {n:,} unknowns; {sum(steps.values()):,} time steps in "
            f"{len(steps)} timeline{'s' if len(steps) != 1 else ''} and {sum(checks.values()):,} half steps "
            f"to check them ({substitutions:,} substitutions), after {len(used)} power-tree "
            f"solve{'s' if len(used) != 1 else ''}. About {amount(total)} of memory: {amount(factor)} for "
            f"the grid and {factorizations} factorization{'s' if factorizations != 1 else ''} (from the "
            f"board temperature's fit{order}), "
            f"{amount(step_bytes)} for the matrix and the vectors, "
            f"{amount(saved)} for the saved curves and maps; the power tree's own meshes and factors come "
            "before it.")
    entered = {name: _state_dissipation(project, request, name) for name in request.states if name in used}
    if any(entered.values()):
        text += f" Part dissipation entered (dissipation_w): {_dissipation_by_state(entered)}."
    if risk:
        text += (f" That is more than this machine's {amount(machine)}, so it could swap: a coarser grid "
                 "(grid_mm) lowers the factorizations, a longer step or fewer saved instants the saved "
                 "data, no dt/2 check one factorization.")
    elif machine:
        text += f" This machine has {amount(machine)}."
    return TransientEstimate(
        unknowns=n, cell_mm=size.cell_mm, layers=nl, steps=steps, check_steps=checks, dc_solves=len(used),
        factorizations=factorizations, factor_bytes=factor, step_bytes=float(step_bytes),
        saved_bytes=float(saved), total_bytes=float(total),
        machine_bytes=float(machine) if machine else None, risk=risk, text=text)


# ---------------------------------------------------------------------- the heat of each state

def _state_dissipation(project: Project, request: ThermalTransientRequest, name: str) -> Dict[str, float]:
    """The parts' own watts in a state: the project's, those the state names replaced."""
    return {**project.thermal.dissipation_w, **request.states[name].dissipation_w}


def _check_dissipation(board: Board, project: Project, request: ThermalTransientRequest) -> None:
    thermal.check_dissipation(board, {
        "thermal: dissipation_w": project.thermal.dissipation_w,
        **{f"thermal: transient: state {name}: dissipation_w": state.dissipation_w
           for name, state in request.states.items()}})


def _dissipation_by_state(entered: Dict[str, Dict[str, float]]) -> str:
    return "; ".join(f"state {name} {dissipation_text(watts)}" for name, watts in entered.items() if watts)


def _state_project(project: Project, loads: Dict[str, list]) -> Project:
    return dataclasses.replace(project, rails=[
        dataclasses.replace(r, loads=list(loads[r.net])) if r.net in loads else r for r in project.rails])


def _solve_states(board: Board, project: Project, request: ThermalTransientRequest, names: Sequence[str],
                  progress) -> Dict[str, tuple]:
    """State -> (its :class:`StateHeat`, the heat's points, watts and copper layers), from one
    power-tree solve each."""
    ts = thermal_settings(project.thermal)
    temperature = None
    if project.settings.copper_temp_c != REF_TEMP_C:
        t_c = float(project.settings.copper_temp_c)
        temperature = lambda xy: np.full(len(np.atleast_2d(xy)), t_c)   # noqa: E731
    meshes: dict = {}                      # the copper is the same in every state
    factors: dict = {}
    out = {}
    for k, name in enumerate(names, start=1):
        progress.check_cancel()
        progress.info(f"Power tree of state {name} ({k}/{len(names)})")
        mine = _state_project(project, request.states[name].loads)
        entered = _state_dissipation(project, request, name)
        try:
            check_grounds(mine)
            setup = to_pisetup(board, mine)
            tree = solve_tree(board.snapshot, setup, progress, temperature=temperature,
                              mesh_cache=meshes, factor_cache=factors)
        except SolveError as e:
            raise EngineError(f"State {name}: {explain_tree_error(board, mine, e)}") from e
        except (MeshError, EngineError) as e:
            raise EngineError(f"State {name}: {e}") from e
        xy, watts, layers, kinds = thermal._heat(tree, board.snapshot, setup, ts,
                                                 project.thermal.regulator_heat,
                                                 project.thermal.output_part_heat_pct, entered)
        warnings = [f"State {name}: {w}" for w in kipi_tree_warnings(tree)]
        bad = [label for label, g in tree.groups.items() if not g.converged]
        if bad:
            warnings.append(f"State {name}: {', '.join(bad)} did not converge: its heat is the last "
                            "iteration's")
        lost = loads_not_reached(setup, tree)
        if lost:
            warnings.append(f"State {name}: no copper path reaches {', '.join(lost)}, so their heat is "
                            "missing and the temperatures are too low.")
        warnings += [f"State {name}: {w}" for w in thermal.dissipation_warnings(
            tree, board.snapshot, setup, ts, entered)]
        heat = StateHeat(name, float(np.sum(watts)), {str(kind): float(w) for kind, w in kinds.items()},
                         not bad and outer_converged(tree), warnings, lost, entered)
        out[name] = (heat, xy, watts, layers)
        progress.info(f"  {heat.heat_w:.4g} W into the board")
    return out


# ---------------------------------------------------------------------- the heat capacity

def _board_capacity(board: Board, m: ThermalMatrix) -> Tuple[np.ndarray, HeatCapacity]:
    """(J/K per layer and grid cell, the totals) of the copper and the laminate."""
    model, stack = m.model, board.snapshot.stackup
    nl, cell = m.layers, float(model.d) ** 2
    X, Y = np.meshgrid(model.x, model.y)
    copper = np.zeros((nl,) + model.inside.shape)
    for li, cu in enumerate(stack.copper):
        shape = thermal.layer_copper(board.snapshot, cu.id)
        if shape is not None:
            copper[li] = shapely.contains_xy(shape, X, Y) * (cell * cu.thickness_mm * COPPER_J_MM3_K)
    copper[:, ~model.inside] = 0.0

    # The laminate's thickness each copper layer stands for: half of each dielectric it touches (all
    # of one with copper on one side only); a gap's thickness no dielectric gives, half to each side.
    index = {cu.id: i for i, cu in enumerate(stack.copper)}
    share, seen = np.zeros(nl), np.zeros(max(nl - 1, 0))
    for d in stack.dielectrics:
        i, j = index.get(d.above_layer), index.get(d.below_layer)
        if i is not None and j is not None:
            share[i] += d.thickness_mm / 2
            share[j] += d.thickness_mm / 2
            if j == i + 1:
                seen[i] += d.thickness_mm
        elif i is not None or j is not None:
            share[i if i is not None else j] += d.thickness_mm
            gap = i if i is not None else j - 1
            if 0 <= gap < nl - 1:
                seen[gap] += d.thickness_mm
        else:
            share += d.thickness_mm / nl
    for i in range(nl - 1):
        rest = max(stack.copper[i].z_bottom_mm - stack.copper[i + 1].z_top_mm - seen[i], 0.0)
        share[i] += rest / 2
        share[i + 1] += rest / 2
    laminate = share[:, None, None] * (model.inside * (cell * LAMINATE_J_MM3_K))
    area = float(np.count_nonzero(model.inside)) * cell
    thickness = float(stack.board_thickness_mm)
    return copper + laminate, HeatCapacity(
        copper_j_per_k=float(copper.sum()), laminate_j_per_k=float(laminate.sum()), parts_j_per_k=0.0,
        area_mm2=area, thickness_mm=thickness, laminate_check_j_per_k=area * thickness * LAMINATE_J_MM3_K)


class _Cells:
    """The grid cells under a shape, as numbers of the matrix's cells."""

    def __init__(self, model):
        self.model = model
        self.number = -np.ones(model.inside.shape, dtype=np.int64)
        self.number[model.inside] = np.arange(int(np.count_nonzero(model.inside)))
        i, j = np.nonzero(model.inside)
        self.xy = np.column_stack([model.x[j], model.y[i]])

    def under(self, area) -> np.ndarray:
        """The cells inside the board whose centre is in ``area``; the nearest one to its
        centre when it holds none (a part smaller than a cell)."""
        x0, y0, x1, y1 = area.bounds
        js = np.flatnonzero((self.model.x >= x0) & (self.model.x <= x1))
        rows = np.flatnonzero((self.model.y >= y0) & (self.model.y <= y1))
        if len(js) and len(rows):
            X, Y = np.meshgrid(self.model.x[js], self.model.y[rows])
            found = self.number[np.ix_(rows, js)][shapely.contains_xy(area, X, Y)]
            found = found[found >= 0]
            if len(found):
                return found
        c = area.centroid
        return np.array([int(np.argmin(np.hypot(self.xy[:, 0] - c.x, self.xy[:, 1] - c.y)))])

    def at(self, x: float, y: float) -> int:
        """The cell holding a point; -1 outside the board."""
        m = self.model
        j, i = (int(math.floor((v - o[0]) / m.d + 0.5)) for v, o in ((x, m.x), (y, m.y)))
        return int(self.number[i, j]) if 0 <= i < len(m.y) and 0 <= j < len(m.x) else -1


def _parts(board: Board, request: ThermalTransientRequest, found: Sequence[Tuple[PartBody, object]],
           m: ThermalMatrix, cells: _Cells,
           capacity: np.ndarray) -> Tuple[List[PartBody], List[np.ndarray], List[str]]:
    """(the parts on the board, the unknowns under each, warnings), from :func:`part_bodies`'
    ``found``; each part's heat capacity is added to ``capacity`` (a vector). A part wholly outside the
    board is left out."""
    outline = board_geometry(board.snapshot)
    unknown = sorted(set(request.part_heat) - {b.ref for b, _ in found})
    if unknown:
        raise EngineError(f"Thermal transient: a heat capacity is given for {', '.join(unknown)}, not a "
                          "part of this board")
    parts, nodes, off, unused = [], [], [], []
    for body, area in found:
        if not area.intersects(outline):
            off.append(body.name)
            continue
        given = request.part_heat.get(body.ref, PartHeatOverride()) if body.ref else PartHeatOverride()
        if given.j_per_k is not None:
            body.j_per_k, body.source = float(given.j_per_k), FROM_USER
        elif body.volume_mm3 is not None and (body.fitted or given.j_mm3_k is not None):
            body.j_per_k = body.volume_mm3 * (PART_J_MM3_K if given.j_mm3_k is None else float(given.j_mm3_k))
            body.source = FROM_MODEL
        elif given.j_mm3_k is not None:
            unused.append(body.name)
        if body.source != NO_CAPACITY:
            body.reason = ""
        under = cells.under(area) * m.layers + (m.layers - 1 if body.side == "bottom" else 0)
        capacity[under] += body.j_per_k / len(under)
        parts.append(body)
        nodes.append(under)
    warnings = []
    if off:
        warnings.append(f"{len(off)} part(s) outside the board's outline are left out: {', '.join(off)}.")
    if unused:
        warnings.append(f"The volumetric heat given for {', '.join(unused)} is not used: no usable 3D "
                        "model gives a volume. Give the heat capacity in J/K instead.")
    return parts, nodes, warnings


def _part_warnings(parts: Sequence[PartBody]) -> List[str]:
    out = []
    bare = [p for p in parts if p.source not in (FROM_MODEL, FROM_USER)]
    if bare:
        why: Dict[str, List[str]] = {}
        for p in bare:
            why.setdefault(p.reason, []).append(p.name)
        out.append(f"{len(bare)} of {len(parts)} parts add no heat capacity (no usable 3D model, "
                   f"or not fitted); together they cover {sum(p.area_mm2 for p in bare):.4g} mm² "
                   "(courtyards, or pads where there is none). The board heats and cools "
                   "faster in the solve than with those that are fitted. Why: "
                   + "; ".join(f"{reason}: {', '.join(names)}" for reason, names in why.items()) + ".")
    noted = [f"{p.name}: {'; '.join(dict.fromkeys(p.notes))}" for p in parts
             if p.notes and p.source == FROM_MODEL]
    if noted:
        out.append("3D boxes to check, since a part's heat capacity follows its box: "
                   + ". ".join(noted) + ".")
    return out


# ---------------------------------------------------------------------- the integrator

def _step_heat(timeline: Sequence[TimelineStep], span: float, steps: int, heat: Dict[str, np.ndarray],
               n: int) -> Callable[[int], np.ndarray]:
    """k -> the mean heat (W per unknown) of step k of ``steps``, from (k)·dt to (k + 1)·dt."""
    dt = span / steps
    starts = np.array([s.t0_s for s in timeline])
    ends = np.array([s.t1_s for s in timeline])
    none = np.zeros(n)
    vectors = [none if s.state is None else heat[s.state] for s in timeline]

    def of(k: int) -> np.ndarray:
        a, b = k * dt, (k + 1) * dt
        share = np.clip(np.minimum(ends, b) - np.maximum(starts, a), 0.0, None) / dt
        share[share < TIME_EPS] = 0.0
        on = np.flatnonzero(share)
        if len(on) == 1:
            return vectors[on[0]]
        return sum(share[i] * vectors[i] for i in on) / share.sum()
    return of


class _Under:
    """Mean and largest value under each part, from a vector of the unknowns."""

    def __init__(self, nodes: Sequence[np.ndarray]):
        self.nodes = np.concatenate(nodes) if nodes else np.zeros(0, dtype=np.int64)
        self.count = np.array([len(x) for x in nodes], dtype=np.int64)
        self.start = np.cumsum(self.count) - self.count

    def __call__(self, u: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        if not len(self.count):
            return np.zeros(0), np.zeros(0)
        v = u[self.nodes]
        return np.maximum.reduceat(v, self.start), np.add.reduceat(v, self.start) / self.count


class _Solver:
    """The board ready to run: G, C, the heat of each state, what is read at every step."""

    def __init__(self, board: Board, request: ThermalTransientRequest, m: ThermalMatrix,
                 capacity: np.ndarray, heat: Dict[str, np.ndarray], parts: Sequence[PartBody],
                 under: Sequence[np.ndarray], probes: Sequence[Tuple[HeatProbe, int]], ambient_c: float,
                 start_c: float, progress):
        self.board, self.request, self.m, self.capacity, self.heat = board, request, m, capacity, heat
        self.parts, self.under, self.probes = parts, _Under(under), probes
        self.ambient, self.start_c, self.progress = ambient_c, start_c, progress
        self.factors: Dict[str, Callable] = {}

    def factor(self, dt: float, keep: Sequence[str]) -> Callable:
        """G + C/dt factorized; those of steps not in ``keep`` are freed first."""
        key = f"{dt:.12g}"
        for old in set(self.factors) - set(keep) - {key}:
            del self.factors[old]
        if key not in self.factors:
            self.progress.check_cancel()
            self.progress.info(f"Factorizing the thermal step of {dt:.4g} s ({len(self.capacity):,} "
                               "unknowns)")
            with superlu_order.thermal_model():
                self.factors[key] = direct.factorize(
                    sp.csc_matrix(self.m.g + sp.diags(self.capacity / dt)), self.progress.warn)
        return self.factors[key]

    def maps(self, u: np.ndarray) -> List[TemperatureMap]:
        model, layers = self.m.model, self.board.snapshot.stackup.copper
        grid = self.ambient + self.m.grid(u)
        kept = range(len(layers)) if self.request.all_layers else sorted({0, len(layers) - 1})
        return [TemperatureMap(int(layers[k].id), layers[k].name, np.array(model.x, dtype=float),
                               np.array(model.y, dtype=float), grid[k].astype(np.float32)) for k in kept]

    def run(self, name: str, timeline: Sequence[TimelineStep], span: float) -> ThermalRun:
        steps = _step_count(span, self.request.dt_s)
        dt, n = span / steps, len(self.capacity)
        checked = _check_count(span, steps, self.request.check_until_s)
        keys = [f"{dt:.12g}", f"{dt / 2:.12g}"]
        solve, storage = self.factor(dt, keys), self.capacity / dt
        heat_of = _step_heat(timeline, span, steps, self.heat, n)
        if checked:
            half_solve, half_storage = self.factor(dt / 2, keys), self.capacity / (dt / 2)
            half_heat_of = _step_heat(timeline, span, 2 * steps, self.heat, n)
        saves: Dict[int, List[float]] = {}
        for t, k in _save_steps(self.request, timeline, span, steps):
            saves.setdefault(k, []).append(t)

        u = np.full(n, self.start_c - self.ambient)
        half = u.copy()
        nodes = np.array([node for _, node in self.probes], dtype=np.int64)
        heat_w, hottest = np.zeros(steps + 1), np.zeros(steps + 1)
        probe_c = np.zeros((steps + 1, len(nodes)))
        part_max = np.zeros((steps + 1, len(self.parts)), dtype=np.float32)
        part_mean = np.zeros_like(part_max)
        saved: List[SavedMaps] = []
        gaps, worst, worst_node = np.zeros(checked), -1.0, 0
        board_high, part_high = -np.inf, np.full(len(self.parts), -np.inf)
        part_gap = np.zeros(len(self.parts))
        to_ambient = 0.0

        def keep(k: int) -> None:
            hottest[k] = self.ambient + u.max()
            probe_c[k] = self.ambient + u[nodes]
            top, mean = self.under(u)
            part_max[k], part_mean[k] = self.ambient + top, self.ambient + mean
            for t in saves.get(k, ()):
                saved.append(SavedMaps(t, k * dt, self.maps(u)))
        keep(0)
        begun = said = time.perf_counter()
        for k in range(steps):
            self.progress.check_cancel()
            q, before = heat_of(k), u
            u = solve(storage * u + q + self.m.b_fixed)
            heat_w[k + 1] = q.sum()
            to_ambient += dt * float(self.m.g_ambient @ u)
            keep(k + 1)
            if k < checked:
                # Where the half run is hotter, this one with twice the difference added, at mid-step too
                # (there from the straight line between its two ends): a peak inside a step shows only so.
                for i, line in ((2 * k, (before + u) / 2), (2 * k + 1, u)):
                    half = half_solve(half_storage * half + half_heat_of(i) + self.m.b_fixed)
                    high = np.maximum(line, 2.0 * half - line)
                    board_high = max(board_high, float(high.max()))
                    part_high = np.maximum(part_high, self.under(high)[0])
                gap = np.abs(u - half)
                node = int(np.argmax(gap))
                gaps[k] = gap[node]
                part_gap = np.maximum(part_gap, self.under(gap)[0])
                if gap[node] > worst:
                    worst, worst_node = gap[node], node
            now = time.perf_counter()
            if now - said > 5.0:
                said = now
                self.progress.info(f"Timeline {name}: {(k + 1) * dt:.4g} of {span:.4g} s, about "
                                   f"{(now - begun) / (k + 1) * (steps - k - 1):.0f} s left")
        check = None
        if checked:
            cell, layer = divmod(worst_node, self.m.layers)
            i, j = (int(v[cell]) for v in np.nonzero(self.m.model.inside))
            check = TimeStepCheck(
                until_s=checked * dt, whole_span=checked == steps, difference_c=float(worst),
                t_s=(int(gaps.argmax()) + 1) * dt, x_mm=float(self.m.model.x[j]),
                y_mm=float(self.m.model.y[i]), layer=self.board.snapshot.stackup.copper[layer].name,
                by_step_c=gaps)
        stored = float(self.capacity @ (u - (self.start_c - self.ambient)))
        return ThermalRun(
            name=name, timeline=list(timeline), dt_s=dt, times_s=np.arange(steps + 1) * dt, heat_w=heat_w,
            board_max_c=hottest,
            probes=[ProbeCurve(p, probe_c[:, i].copy()) for i, (p, _) in enumerate(self.probes)],
            parts=[PartCurve(b.name, part_max[:, i], part_mean[:, i],
                             2.0 * float(part_gap[i]) if checked else None,
                             max(0.0, self.ambient + float(part_high[i]) - float(part_max[:, i].max())))
                   for i, b in enumerate(self.parts)],
            saved=saved, check=check, energy=EnergyBalance(float(heat_w.sum() * dt), stored, to_ambient),
            between_c=max(0.0, self.ambient + board_high - float(hottest.max())))


def _probe_nodes(board: Board, request: ThermalTransientRequest,
                 cells: _Cells) -> List[Tuple[HeatProbe, int]]:
    names = [c.name for c in board.snapshot.stackup.copper]
    out = []
    for p in request.probes:
        layer = p.layer or names[0]
        if layer not in names:
            raise EngineError(f"Thermal probe {p.name}: no copper layer {layer} on this board (copper "
                              f"layers: {', '.join(names)})")
        cell = cells.at(float(p.x_mm), float(p.y_mm))
        if cell < 0:
            raise EngineError(f"Thermal probe {p.name}: ({p.x_mm:g}, {p.y_mm:g}) mm is outside the board")
        out.append((dataclasses.replace(p, layer=layer), cell * len(names) + names.index(layer)))
    return out


# ---------------------------------------------------------------------- the solve

def _short_warnings(result: ThermalTransientResult) -> List[str]:
    return [f"Timeline {name}: state {state} lasts {lasts:g} s, less than {MIN_STATE_STEPS:g} time steps of "
            f"{run.dt_s:g} s: the step averages its heat, so its peak is too low and the time-step error "
            f"does not cover it. Use a dt_s of {round_down(lasts / MIN_STATE_STEPS):g} s or less."
            for name, run in result.runs.items() for state, lasts in result.short_states(run).items()
            ] + [f"Timeline {name}: its time step, {run.dt_s:g} s, is longer than the time scale of the "
                 f"whole board, {result.lumped_tau_s:.3g} s: the time-step error may be much larger than "
                 f"stated. Use a dt_s of {round_down(result.lumped_tau_s):g} s or less."
                 for name, run in result.runs.items() if result.step_too_long(run)]


def _assumptions(project: Project, request: ThermalTransientRequest, m: ThermalMatrix, c: HeatCapacity,
                 parts: Sequence[PartBody], h_w_m2k: float, start_c: float, tau: float,
                 notes: List[str], states: Dict[str, StateHeat]) -> List[str]:
    o = project.thermal
    entered = _dissipation_by_state({name: s.dissipation_w for name, s in states.items()})
    by_model = sum(p.source == FROM_MODEL for p in parts)
    by_user = sum(p.source == FROM_USER for p in parts)
    where = ("spread over every copper pad of its own part" if o.regulator_heat == "part_pads"
             else "at its output pins")
    loads = ("each load's power at its pins" if o.load_heat else
             "not the loads' own power (load_heat: false)")
    return [
        f"Board temperature over time: ambient {o.ambient_c:g} °C, the whole board at {start_c:g} °C at 0 s, "
        f"airflow {o.airflow_m_s:g} m/s: convection h = {h_w_m2k:g} W/m²K on each face, the same at any "
        "temperature. The conductances are the board temperature's own (KiPI's heat model).",
        "Heat: one power-tree solve per state gives its losses, which stay the same while the state lasts: "
        f"the copper is solved at copper_temp_c ({project.settings.copper_temp_c:g} °C), not at the "
        f"temperature it reaches. Copper, via and link losses, each regulator's conversion loss {where}, "
        f"{loads}. A step without a state has no heat.",
        *thermal.dissipation_lines(entered),
        f"Heat capacity {c.total_j_per_k:.4g} J/K: copper {c.copper_j_per_k:.4g} ({COPPER_J_MM3_K:g} "
        "J/(mm³·K), on cells whose centre is in copper; via barrels not counted), laminate "
        f"{c.laminate_j_per_k:.4g} ({LAMINATE_J_MM3_K:g} J/(mm³·K), typical FR-4, UNVERIFIED; half of each "
        f"dielectric to the copper layer on each side), parts {c.parts_j_per_k:.4g}. Check: area × thickness "
        f"× {LAMINATE_J_MM3_K:g} = {c.laminate_check_j_per_k:.4g} J/K, the copper's thickness included.",
        f"Parts: {by_model} from their 3D model's box × {PART_J_MM3_K:g} J/(mm³·K) (one value for every "
        f"part, UNVERIFIED, unless set per part), {by_user} set by the user, "
        f"{len(parts) - by_model - by_user} without; each spread over the outer layer's cells under its "
        "courtyard (its pads' hull without one). A part's body has the temperature of the board under it: "
        "its curve is the board's there, not a case or junction temperature.",
        *thermal.laminate_lines(m.model.dielectrics),
        f"Time: implicit Euler, a step of at most {request.dt_s:g} s. Time scale of the whole board (heat "
        f"capacity / conductance to the ambient): {tau:.4g} s. It follows the estimated heat capacities and "
        "convection and is not calibrated against a measurement.",
        "Not modelled: heat sinks, enclosures, screws, standoffs and edge clamps (convection only); part "
        "packages and junction temperatures; the solder mask's and silkscreen's heat capacity.",
        *notes,
    ]


def solve_thermal_transient(board: Board, project: Project, request: ThermalTransientRequest, *,
                            confirm_large: bool = False,
                            progress: Optional[Callable[[str], None]] = None,
                            cancelled: Callable[[], bool] = lambda: False) -> ThermalTransientResult:
    """Every timeline of ``request`` on ``project`` (its KiCad fields already merged, as for
    ``solve_project_tree``).

    Raises :class:`TransientTooLarge` when the estimate is over this machine's memory and
    ``confirm_large`` is not set, :class:`EngineError` for what the user can fix, and
    :class:`coppernicus.engine.Cancelled` when ``cancelled()`` turns true."""
    estimate = thermal_transient_estimate(board, project, request)
    _check_dissipation(board, project, request)
    if estimate.risk and not confirm_large:
        raise TransientTooLarge(estimate)
    for problem in (thermal.heat_seam_problem(), thermal.matrix_seam_problem()):
        if problem:
            raise EngineError("Board temperature over time: it is built from KiPI's own functions, and here "
                              f"it cannot be: {problem}")
    try:
        return _solve(board, project, request, estimate, thermal._ThermalProgress(progress, cancelled))
    except Canceled as e:
        raise Cancelled("solve cancelled") from e


def _solve(board: Board, project: Project, request: ThermalTransientRequest, estimate: TransientEstimate,
           progress) -> ThermalTransientResult:
    check_grounds(project)
    thickness = dict(project.settings.copper_thickness_mm or {})
    board = board.with_copper_thickness(thickness) if thickness else board
    base = to_pisetup(board, project)
    notes = thermal.check_heat_shares(base, project.thermal)
    ts = thermal_settings(project.thermal)
    ambient = float(ts.ambient_c)
    start_c = ambient if request.start_c is None else float(request.start_c)

    # The parts first: their models are files that may be slow or bad, and the solves are long.
    t = time.perf_counter()
    with progress.timed("Reading the parts and their 3D models"):
        found = part_bodies(board, request.model_variables, check=progress.check_cancel)
    t0 = time.perf_counter()
    used = [n for n in request.states if any(s.state == n for t in request.timelines.values() for s in t)]
    states = _solve_states(board, project, request, used, progress)
    t1 = time.perf_counter()
    with progress.timed("Building the board thermal model"):
        m = thermal_matrix(board.snapshot, ts, progress, base.settings.conductor_by_layer,
                           base.settings.via_rules)
    heat = {}
    for name, (_, xy, watts, layers) in states.items():
        grid = m.model.empty_heat()
        m.model.deposit(grid, xy, watts, layers)
        heat[name] = m.vector(grid)
    cells = _Cells(m.model)
    probes = _probe_nodes(board, request, cells)
    grid_c, total = _board_capacity(board, m)
    capacity = m.vector(grid_c)
    parts, under, part_notes = _parts(board, request, found, m, cells, capacity)
    total.parts_j_per_k = float(sum(p.j_per_k for p in parts))
    tau = float(capacity.sum() / m.g_ambient.sum())
    t2 = time.perf_counter()

    solver = _Solver(board, request, m, capacity, heat, parts, under, probes, ambient, start_c, progress)
    runs = {}
    for name, timeline in request.timelines.items():
        progress.info(f"Timeline {name}")
        runs[name] = solver.run(name, timeline, timeline[-1].t1_s)
    t3 = time.perf_counter()

    warnings = [w for h, *_ in states.values() for w in h.warnings] + part_notes + _part_warnings(parts)
    copper_mm = sum(cu.thickness_mm for cu in board.snapshot.stackup.copper)
    expected = total.area_mm2 * (total.thickness_mm - copper_mm) * LAMINATE_J_MM3_K
    if abs(total.laminate_j_per_k - expected) > LAMINATE_TOLERANCE * expected:
        warnings.append(f"The laminate's heat capacity ({total.laminate_j_per_k:.4g} J/K) is not that of "
                        f"the board's thickness ({expected:.4g} J/K for {total.thickness_mm:.4g} mm less its "
                        "copper): check the stackup's dielectrics.")
    for run in runs.values():
        e = run.energy
        if not e.balanced:
            warnings.append(f"Timeline {run.name}: its energy does not balance ({e.residual_j:.3g} J "
                            f"of {e.moved_j:.3g} J): the linear solves are not accurate, "
                            "do not use this result.")
    h = float(ts.h_w_mm2_k() * 1e6)
    result = ThermalTransientResult(
        ambient_c=ambient, start_c=start_c, airflow_m_s=float(ts.airflow_m_s), h_w_m2k=h,
        grid_mm=float(m.model.d), grid_nx=len(m.model.x), grid_ny=len(m.model.y),
        grid_cells=int(np.count_nonzero(m.model.inside)),
        layers=[c.name for c in board.snapshot.stackup.copper],
        states={name: h_ for name, (h_, *_) in states.items()}, capacity=total, parts=parts, lumped_tau_s=tau,
        runs=runs, estimate=estimate,
        assumptions=_assumptions(project, request, m, total, parts, h, start_c, tau, notes,
                                 {name: s for name, (s, *_) in states.items()}),
        stats={"parts_s": t0 - t, "dc_s": t1 - t0, "model_s": t2 - t1, "transient_s": t3 - t2})
    result.warnings = with_board_warnings(board, _short_warnings(result) + warnings)
    return result
