"""The board's temperature over time: what a transient takes and what it gives, as plain data
(no engine import, as :mod:`coppernicus.results`). The solve is
:func:`coppernicus.engine.thermal_transient.solve_thermal_transient`.

Units: seconds, watts, °C (rises and temperatures), J/K, millimetres (KiCad's board coordinates).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from coppernicus.results import TemperatureMap

if TYPE_CHECKING:                       # project.py may import this module
    from coppernicus.project import Load

#: Volumetric heat capacities, J/(mm³·K). Copper: 8.96 g/cm³ × 0.385 J/(g·K).
COPPER_J_MM3_K = 3.45e-3
#: Typical FR-4 (about 1.9 g/cm³ × 1.05 J/(g·K)). UNVERIFIED.
LAMINATE_J_MM3_K = 2.0e-3
#: A part's body, over the whole box of its 3D model. UNVERIFIED.
PART_J_MM3_K = 1.8e-3

#: Where a part's heat capacity comes from (:attr:`PartBody.source`).
FROM_MODEL, FROM_USER, NO_CAPACITY = "3d_model", "user", "none"

#: Times closer than this share of a step are the same instant (floating-point edges).
TIME_EPS = 1e-6
#: An energy balance off by more than this share of the energy that moved is warned of: the
#: scheme's own balance is exact, so only a bad factorization gives it.
ENERGY_TOLERANCE = 1e-6
#: A state that heats the board for fewer steps than this has its peak averaged away, in the run at
#: dt/2 nearly as much: the dt/2 check does not show it.
MIN_STATE_STEPS = 2.0
#: A limit passes only with this many times the time-step error added. The error is an estimate: over the
#: timelines searched for the worst case the peak missed was up to 1.6 times it (docs/engine-mapping.md).
ERROR_MARGIN = 2.0


# ---------------------------------------------------------------------- what it takes

@dataclass
class ThermalState:
    """One load state: the loads of some rails, by rail net, in the shape of the project's own
    loads. A rail named here has these loads and no others (its project loads are replaced); a
    rail not named keeps the project's loads. ``dissipation_w``, the watts a part dissipates by
    itself, follows the same rule part by part: a part named here has this value (0: none), one not
    named keeps the project's ``thermal: dissipation_w``. ``{}``: the project as it is."""
    loads: Dict[str, List["Load"]] = field(default_factory=dict)
    dissipation_w: Dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class TimelineStep:
    """``state`` (a name in :attr:`ThermalTransientRequest.states`) from ``t0_s`` to ``t1_s``;
    None: nothing powered, no heat (the board cools)."""
    t0_s: float
    t1_s: float
    state: Optional[str]


@dataclass(frozen=True)
class HeatProbe:
    """A point whose temperature is kept at every step: the grid cell holding (x, y) on copper
    layer ``layer`` (its name; empty: the top one)."""
    name: str
    x_mm: float
    y_mm: float
    layer: str = ""


@dataclass(frozen=True)
class PartHeatOverride:
    """The user's heat capacity of one part, exactly one of: ``j_per_k``, the whole part (it
    needs no 3D model; 0: none); ``j_mm3_k``, the volumetric heat used on its 3D model's box
    instead of :data:`PART_J_MM3_K`."""
    j_per_k: Optional[float] = None
    j_mm3_k: Optional[float] = None


@dataclass
class ThermalTransientRequest:
    """What to solve. The board model (ambient, airflow, grid, regulator_heat, load_heat) and the
    parts' own dissipation come from the project's ``thermal`` options; its ``iterations`` and limits
    are not used."""
    states: Dict[str, ThermalState]
    # Name -> its steps, from 0 s, in order, without gaps or overlaps. Several timelines
    # (profiles to compare) share the DC solves, the heat capacity and the factorizations.
    timelines: Dict[str, List[TimelineStep]]
    dt_s: float                              # time step; shortened to fit the span a whole number of times
    # Instants whose temperature maps are kept, each at the nearest step (0: the start), for
    # every timeline that reaches them. None: the end of each timeline step.
    save_at_s: Optional[Sequence[float]] = None
    all_layers: bool = False                 # maps of every copper layer, not only the outer two
    probes: Sequence[HeatProbe] = ()
    start_c: Optional[float] = None          # the whole board at t = 0; None: the ambient
    part_heat: Dict[str, PartHeatOverride] = field(default_factory=dict)     # by reference
    # The dt/2 check runs from 0 s to here (None: the whole span; 0: no check). It takes two
    # solves per step and a second factorization.
    check_until_s: Optional[float] = None
    # 3D path variables (KICAD9_3DMODEL_DIR...), before the project's, the environment's and KiCad's.
    model_variables: Dict[str, str] = field(default_factory=dict)


@dataclass
class ThermalTransientOptions(ThermalTransientRequest):
    """The project file's ``thermal: transient:`` block: a request, and the user's limits. A limit
    not set judges nothing (there is no default one)."""
    max_board_c: Optional[float] = None      # on the hottest cell of any layer
    max_part_c: Dict[str, float] = field(default_factory=dict)   # by reference: the board under it


def _finite(value, what: str, low: Optional[float] = None, above: bool = False) -> float:
    ok = isinstance(value, (int, float, np.number)) and not isinstance(value, bool) and math.isfinite(value)
    if not ok or (low is not None and (value < low or (above and value == low))):
        rule = "" if low is None else f" {'above' if above else 'at least'} {low:g}"
        raise ValueError(f"{what} must be a number{rule}, not {value!r}")
    return float(value)


def _check_timeline(name: str, steps: Sequence[TimelineStep], states) -> float:
    """A timeline's span (s), after its checks."""
    if not steps:
        raise ValueError(f"timeline {name!r} has no steps")
    at = 0.0
    for s in steps:
        t0, t1 = _finite(s.t0_s, f"timeline {name!r}: t0"), _finite(s.t1_s, f"timeline {name!r}: t1")
        if s.state is not None and s.state not in states:
            raise ValueError(f"timeline {name!r} names state {s.state!r}, which is not defined (states: "
                             f"{', '.join(states) or 'none'})")
        if not math.isclose(t0, at, rel_tol=1e-9, abs_tol=1e-9):
            raise ValueError(f"timeline {name!r} has a step from {t0:g} s where {at:g} s is expected: the "
                             "steps start at 0 s and follow each other without gaps or overlaps (a step "
                             "without a state is one with nothing powered)")
        if t1 <= t0:
            raise ValueError(f"timeline {name!r} has a step from {t0:g} to {t1:g} s: it must end after it "
                             "starts")
        at = t1
    return at


def check_request(request: ThermalTransientRequest) -> Dict[str, float]:
    """Each timeline's span (s). Raises ValueError for a request that no board could run; what
    depends on the project's rails or on the board is the engine's to check."""
    if not request.timelines:
        raise ValueError("no timeline")
    dt = _finite(request.dt_s, "the time step", 0.0, above=True)
    spans = {name: _check_timeline(name, steps, request.states) for name, steps in request.timelines.items()}
    longest = max(spans.values())
    for t in request.save_at_s or ():
        if _finite(t, "a saved instant", 0.0) > longest + TIME_EPS * dt:
            raise ValueError(f"a map is asked for at {t:g} s, after every timeline's end ({longest:g} s)")
    if request.check_until_s is not None:
        _finite(request.check_until_s, "the end of the dt/2 check", 0.0)
    if request.start_c is not None:
        _finite(request.start_c, "the start temperature")
    for name, state in request.states.items():
        for ref, w in state.dissipation_w.items():
            _finite(w, f"state {name}: dissipation_w {ref}", 0.0)
    for p in request.probes:
        _finite(p.x_mm, f"probe {p.name}: x")
        _finite(p.y_mm, f"probe {p.name}: y")
    for ref, o in request.part_heat.items():
        if (o.j_per_k is None) == (o.j_mm3_k is None):
            raise ValueError(f"part {ref}: give its heat capacity in J/K or its volumetric heat in "
                             "J/(mm³·K), one of the two")
        _finite(o.j_per_k if o.j_mm3_k is None else o.j_mm3_k, f"part {ref}: its heat capacity", 0.0)
    return spans


def round_down(x: float) -> float:
    """``x`` to three digits, never above it: a time step to suggest."""
    if not x > 0:
        return 0.0
    mag = 10.0 ** (math.floor(math.log10(x)) - 2)
    return float(f"{math.floor(x / mag * (1 + 1e-12)) * mag:.3g}")


# ---------------------------------------------------------------------- what it gives

@dataclass(frozen=True)
class TransientEstimate:
    """The cost, before anything is solved."""
    unknowns: int                            # grid cells inside the board × copper layers
    cell_mm: float
    layers: int
    steps: Dict[str, int]                    # timeline -> time steps
    check_steps: Dict[str, int]              # timeline -> half steps of the dt/2 check
    dc_solves: int                           # power-tree solves, one per state used
    factorizations: int                      # held in memory together (2 with the check)
    factor_bytes: float                      # all of them, with the grid
    step_bytes: float                        # the matrix and the vectors of a step
    saved_bytes: float                       # the curves and maps of every timeline
    total_bytes: float
    machine_bytes: Optional[float]           # this machine's memory; None when it can't be read
    risk: bool                               # total_bytes is over machine_bytes
    text: str                                # one paragraph for the user


@dataclass
class PartBody:
    """A part on the board and the heat capacity its body adds, spread evenly over the outer
    layer's cells under it, on its side."""
    name: str                                # its reference; "R1 (2)" for a repeated one
    ref: str
    side: str                                # "top" or "bottom"
    x_mm: float                              # centre of its area
    y_mm: float
    area_mm2: float                          # the area its heat capacity and curves are read over
    area_from: str                           # "courtyard", or "pads" (the hull of its pads)
    j_per_k: float = 0.0
    source: str = NO_CAPACITY                # FROM_MODEL, FROM_USER or NO_CAPACITY
    fitted: bool = True                      # False: marked DNP, no heat capacity unless the user gives it
    reason: str = ""                         # why it adds no heat capacity
    model: str = ""                          # file name(s) of its 3D model
    box_mm: Optional[Tuple[float, float, float]] = None    # x, y, z size, in the footprint's frame
    volume_mm3: Optional[float] = None       # the box's
    notes: List[str] = field(default_factory=list)


@dataclass
class HeatCapacity:
    """The board's heat capacity, J/K, by where it comes from."""
    copper_j_per_k: float
    laminate_j_per_k: float
    parts_j_per_k: float
    area_mm2: float                          # the grid cells inside the board
    thickness_mm: float                      # the board's, copper included
    # The laminate total's check: area × thickness × LAMINATE_J_MM3_K, a little more than
    # laminate_j_per_k (which leaves out the copper's thickness).
    laminate_check_j_per_k: float

    @property
    def total_j_per_k(self) -> float:
        return self.copper_j_per_k + self.laminate_j_per_k + self.parts_j_per_k


@dataclass
class StateHeat:
    """One state's DC solve: the heat it puts into the board, constant while the state lasts."""
    name: str
    heat_w: float
    # copper, vias, DC connections, VRM conversion, loads, part dissipation
    heat_by_kind_w: Dict[str, float]
    converged: bool
    warnings: List[str] = field(default_factory=list)
    # Loads with no copper path to their source, or to ground, and the current left out: their heat is
    # missing, so the temperatures are too low.
    not_reached: List[str] = field(default_factory=list)
    # Part reference -> the watts the user entered for it in this state (the project's, or the
    # state's own): in heat_w, as "part dissipation".
    dissipation_w: Dict[str, float] = field(default_factory=dict)


@dataclass
class ProbeCurve:
    probe: HeatProbe                         # ``layer`` filled in
    t_c: np.ndarray                          # (n + 1,) °C


@dataclass
class PartCurve:
    """The board's temperature under a part (its outer layer's cells), not the part's own."""
    name: str                                # PartBody.name
    max_c: np.ndarray                        # (n + 1,) °C
    mean_c: np.ndarray
    error_c: Optional[float] = None          # TimeStepCheck.error_c of these cells alone; None: not checked
    between_c: float = 0.0                   # as ThermalRun.between_c, of max_c


@dataclass
class SavedMaps:
    requested_s: float
    t_s: float                               # the step it was taken at
    maps: List[TemperatureMap]               # top to bottom


@dataclass
class TimeStepCheck:
    """The run against the same run at dt/2: an estimate of its accuracy, not a bound. It fails no limit; a
    limit passes only with :data:`ERROR_MARGIN` times the error added. It does not see the peak of a state
    too short for the step (:meth:`ThermalTransientResult.short_states`), and may miss one with a step longer
    than the board's time scale (:meth:`ThermalTransientResult.step_too_long`)."""
    until_s: float                           # compared from 0 s to here
    whole_span: bool
    difference_c: float                      # largest |T(dt) − T(dt/2)|, any cell, layer and step
    t_s: float                               # where it was
    x_mm: float
    y_mm: float
    layer: str
    # The largest difference at each step compared, from step 1: mostly the largest right after a
    # change of state, at a hot spot, and much smaller later.
    by_step_c: np.ndarray

    @property
    def error_c(self) -> float:
        """The dt run's own error at its worst, estimated as twice the difference: the method is first
        order, so the run at dt/2 has about half the error."""
        return 2.0 * self.difference_c


@dataclass
class EnergyBalance:
    """J over the span; ``residual_j`` = heat − stored − to the ambient (round-off)."""
    heat_j: float
    stored_j: float
    to_ambient_j: float

    @property
    def residual_j(self) -> float:
        return self.heat_j - self.stored_j - self.to_ambient_j

    @property
    def moved_j(self) -> float:
        return max(abs(self.heat_j), abs(self.stored_j), abs(self.to_ambient_j))

    @property
    def balanced(self) -> bool:
        """False: the linear solves are not accurate, the run is not to be used."""
        return abs(self.residual_j) <= ENERGY_TOLERANCE * self.moved_j


@dataclass
class ThermalRun:
    """One timeline. Every curve has one value per entry of ``times_s`` (the start, then the end
    of each step)."""
    name: str
    timeline: List[TimelineStep]
    dt_s: float                              # the step used
    times_s: np.ndarray                      # (n + 1,)
    heat_w: np.ndarray                       # (n + 1,) the step's mean heat; [0]: 0
    board_max_c: np.ndarray                  # (n + 1,) the hottest cell, any layer
    probes: List[ProbeCurve]
    parts: List[PartCurve]                   # in the order of ThermalTransientResult.parts
    saved: List[SavedMaps]
    check: Optional[TimeStepCheck]           # None: check_until_s was 0
    energy: EnergyBalance
    # How far above board_max_c's largest value the hottest cell may have been inside a step: from the dt/2
    # run, which is hotter there; twice the difference is added to this run's straight line. A verdict's
    # time-step error is check.error_c + between_c.
    between_c: float = 0.0

    def part(self, name: str) -> Optional[PartCurve]:
        return next((p for p in self.parts if p.name == name), None)


@dataclass
class ThermalTransientResult:
    ambient_c: float
    start_c: float
    airflow_m_s: float
    h_w_m2k: float                           # convection per face
    grid_mm: float
    grid_nx: int
    grid_ny: int
    grid_cells: int                          # inside the board
    layers: List[str]                        # copper layers, top to bottom
    states: Dict[str, StateHeat]             # those a timeline uses
    capacity: HeatCapacity
    parts: List[PartBody]
    # Total heat capacity / total conductance to the ambient, s: the time scale of the whole
    # board. Uncalibrated: it rests on the estimated capacities and convection.
    lumped_tau_s: float
    runs: Dict[str, ThermalRun]
    estimate: TransientEstimate
    warnings: List[str] = field(default_factory=list)
    assumptions: List[str] = field(default_factory=list)
    stats: Dict[str, Any] = field(default_factory=dict)      # seconds: parts_s, dc_s, model_s, transient_s

    def short_states(self, run: ThermalRun) -> Dict[str, float]:
        """The states that heat the board in ``run`` for less than :data:`MIN_STATE_STEPS` time steps at a
        stretch, each with its shortest stretch (s)."""
        out: Dict[str, float] = {}
        k = 0
        while k < len(run.timeline):
            state, start = run.timeline[k].state, run.timeline[k].t0_s
            while k + 1 < len(run.timeline) and run.timeline[k + 1].state == state:
                k += 1
            lasts = run.timeline[k].t1_s - start
            if (state is not None and self.states[state].heat_w
                    and lasts < MIN_STATE_STEPS * run.dt_s * (1 - TIME_EPS)):
                out[state] = min(lasts, out.get(state, lasts))
            k += 1
        return out

    def dissipation_j(self, run: ThermalRun) -> float:
        """The energy of the parts' own entered dissipation over ``run``, in its ``energy.heat_j``."""
        return sum((s.t1_s - s.t0_s) * sum(self.states[s.state].dissipation_w.values())
                   for s in run.timeline if s.state is not None)

    def step_too_long(self, run: ThermalRun) -> bool:
        """The step is longer than the board's time scale: a start that decays and a new rise can then
        cancel at every instant the dt/2 check compares."""
        return run.dt_s > self.lumped_tau_s * (1 + TIME_EPS) and bool(run.heat_w.any())

    def parts_without_capacity(self) -> List[PartBody]:
        return [p for p in self.parts if p.source == NO_CAPACITY]
