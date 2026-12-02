"""Native fixed-step transient engine for signal-integrity circuits (spec D1; A1 ``transient.py``).

Method
------
Modified nodal analysis (Ho, Ruehli & Brennan, "The modified nodal approach to network analysis",
IEEE Trans. Circuits Syst. CAS-22(6), 1975). The unknowns ``x`` are the voltages of the non-ground
nodes, then the branch currents the elements ask for (here: voltage sources, inductors and
capacitors, one each). Reactive elements are replaced by the companion models of the integration
rule (Dommel, "Digital computer solution of electromagnetic transients in single- and multiphase
networks", IEEE Trans. PAS-88(4), 1969), so every step solves one linear system

    A_k · x(t + dt) = H_k · x(t) + B · s(t + dt) + r(t + dt)

``k`` is the step kind (trapezoidal at the step h, or backward Euler at h/m); ``A_k`` and ``H_k``
are constant sparse matrices stamped once per kind; ``B · s`` are the known time functions
(source waveforms, sampled at the solve times); ``r`` is what history-based elements add per step
(empty for lumped R, L, C). Each ``A_k`` is LU-factorized once (SciPy SuperLU, partial pivoting:
MNA matrices are indefinite) and reused for every step of that kind.

Companion branch equations, v = v(a) − v(b), i the branch current a → b:

* capacitor C, trapezoidal: i(t+h) − (2C/h) v(t+h) = −(2C/h) v(t) − i(t);
  backward Euler at dt: i(t+dt) − (C/dt) v(t+dt) = −(C/dt) v(t);
* inductor L, trapezoidal: v(t+h) − (2L/h) i(t+h) = −v(t) − (2L/h) i(t);
  backward Euler at dt: v(t+dt) − (L/dt) i(t+dt) = −(L/dt) i(t).

The trapezoidal rule is second order and A-stable; on a linear circuit it equals the implicit
midpoint rule, which conserves the stored energy of a lossless LC network exactly and never
increases that of a passive one (quadratic invariants: Hairer, Lubich & Wanner, *Geometric
Numerical Integration*, 2nd ed., ch. IV). It is not L-stable: a mode of time constant τ with
h/τ > 2 is multiplied by (2 − h/τ)/(2 + h/τ) < 0 each step, so a discontinuity leaves a residual
that alternates in sign ("trapezoidal ringing").

Backward-Euler policy (a declared numerical choice; coordinator ruling 2026-12-02)
-------------------------------------------------------------------------------
BE damps at value discontinuities only, as SPICE resets its integration order at breakpoints and
EMTP's critical damping adjustment takes BE half steps after switchings (Marti & Lin, IEEE Trans.
Power Systems 4(2), 1989):

* A jump is a time where a source's VALUE is discontinuous: an ideal step or pulse edge (zero
  rise or fall time), a PWL with two points at one time (each waveform lists its own; devices may
  add theirs). The interval (t_k, t_k+1] with t_k <= t_j < t_k+1 is integrated by
  :data:`BE_SUBSTEPS` = 16 backward-Euler sub-steps of h/16 instead of one trapezoidal step; when
  t_j is not on the grid (more than 1e-9·h after t_k) the next interval is too, so a jump near an
  interval's end still gets 16 damping sub-steps.
* Slope changes (ramp corners, every PWL point, finite-rise edges) are NOT damped: the trapezoidal
  rule integrates through them (coordinator ruling 2026-12-02), at the grid times (no step is moved
  onto a corner, which would need another factorized matrix). A corner between grid points makes
  that step's local error O(h²) instead of O(h³); with a fixed number of corners the run stays
  second order, and a dense table (an IBIS waveform) costs no extra solves and keeps the
  trapezoidal rule's accuracy. Limitation: in a stiff path (h/τ > 2) the jump in slope leaves an
  undamped alternation of the size of the change in the stiff branch's current, decaying by
  |(2 − h/τ)/(2 + h/τ)| per step: a 1 V ramp over 100 ps through 1 mΩ into 10 pF at h = 1 ps
  (C·Δ(dv/dt) = 0.1 A) shows ±0.09 A after its end corner, decaying ×0.96 per step.
* t = 0 gets BE only when a source jumps there. Otherwise the run starts trapezoidal from the
  initial operating point, which is a consistent state: it gives every capacitor's current and
  every inductor's voltage, the history the trapezoidal rule needs. Limitation: initial conditions (``v0_v``,
  ``i0_a``) can put energy in a mode that is not at rest; such a start gets no BE damping (BE
  would dissipate a lossless network's energy), so a mode with h/τ > 2 excited by them alternates
  in sign as it decays (1 V on 10 pF through 1 mΩ at h = 1 ps: factor −0.961 per step). The
  result warns whenever initial conditions are given.
* Why 16 sub-steps of h/16 (scalar checks of these recurrences): the local BE error over the interval
  is h²/(2·16)·|v''|, a sixteenth of one BE step of h, so a fixed number of BE intervals keeps the
  run second order; a stiff mode with h/τ = 100 is damped by (1 + 100/16)^-16 = 1.7e-14 before
  trapezoidal resumes (one BE step of h: 1e-2; two of h/2: 3.8e-4). Limitation: for
  2 < h/τ < ~30 the residual left after the sub-steps still alternates while it decays by
  |(2 − h/τ)/(2 + h/τ)| per step; a smaller h removes it.
* Costs: a second constant matrix (BE at h/16), factorized once when the first BE interval comes;
  16 solves per BE interval. ``be_substeps=0`` disables BE (pure trapezoidal; for verification).

Initial state
-------------
The DC operating point at t = 0: capacitors open, inductors short, every source at its t = 0
value (a waveform is left-continuous at a jump: the value before a jump at t = 0). An element's
initial condition, when given, is used as is (UIC-like): a capacitor with ``v0_v`` is a voltage
source v0_v, an inductor with ``i0_a`` a current source i0_a. The same solve gives the capacitor
currents and inductor voltages at t = 0 (consistent trapezoidal history). Before factorizing,
two checks name the elements at fault: a loop of branches that fix a voltage at DC (voltage
sources, inductors without ``i0_a``, capacitors with ``v0_v``) and a node held only by
current-defining branches (current sources, capacitors without ``v0_v``, inductors with
``i0_a``). A node with no DC path to ground is rejected earlier, by the IR (``circuit.py``);
AC-coupling capacitors are handled in M2.

Time grid
---------
Outputs at t_k = k·h (computed as k·h, never accumulated), k = 0 … N with
N = ceil(stop_s/h − 1e-9); a stop that is not a multiple of h is rounded up, with a warning.
BE sub-steps fall between grid points (t_k + j·h/16) and are not recorded.

Element interface (how later element types plug in without touching the step loop)
---------------------------------------------------------------------------------
IR element types (``circuit.py``) carry no stamping. Each is mapped, through :func:`register_device`,
to a :class:`Device`: ONE object per element type holding every instance of that type in arrays,
so per-step work is vectorised per type and never one Python call per element. A device:

* ``n_branches``: the extra unknowns it needs (allocated contiguously; ``bind`` gets the first);
* ``bind(node_index, first_branch)``: receives the unknown indices (ground → −1, which the
  :class:`Triplets` builder drops);
* ``stamp(kind, a, hist)``: the constant parts for a step kind (``kind.method`` "trap" | "be",
  ``kind.dt_s``): ``a`` the left matrix, ``hist`` the history matrix applied to the previous
  solution. Called once per kind; e.g. a Branin line (0.1b) stamps its 1/Z0 conductances, a modal
  MTL (0.2) its characteristic-admittance matrix, the same for both kinds;
* ``stamp_dc(a, b)``: the operating-point equations (a lossless line is a short at DC; a nonlinear
  table its DC form);
* ``excitations()``: known time functions entering the right-hand side (rows, coefficients,
  waveform), sampled by the engine at every solve time; ``jumps_s(stop_s)``: extra times where a
  value the device imposes jumps (none for a continuous time-scaled IBIS table k(t));
* ``rhs(b, t_s, kind)`` and ``commit(x, t_s, on_grid)`` for history that is not a linear map of the
  previous solution (``has_step_hooks = True``): ``rhs`` adds the step's history terms for the solve
  at ``t_s``, which is a grid time or a BE sub-step time BETWEEN grid points; ``commit`` follows every
  solve, the operating point included (t = 0, ``on_grid`` True), sub-steps with ``on_grid`` False.
  A delayed-history element (Branin MoC line, modal MTL) therefore records samples with their
  times in ``commit`` and evaluates its history at the arbitrary time ``t_s − delay`` in ``rhs`` by
  interpolation (its delay must be >= h so that time is never later than the last committed
  sample); ``rhs`` must not change state, ``commit`` alone does (a Newton loop calls ``rhs`` once
  and the solver repeatedly before one ``commit``);
* ``dc_paths()``: its DC branches for the operating-point checks; ``recorded_currents()`` /
  ``imposed_currents()``: currents to report as source currents; ``initial_conditions()``: the
  initial conditions it uses as given (for the assumptions and the warning above);
  ``assumptions()``: anything else it assumed, returned with the result.

Nonlinear devices (task 0.1c) add one hook, ``linearize(x, t_s, kind, jac, rhs)`` (Jacobian and
residual of their current at the iterate ``x``), and the step loop gains a Newton iteration that
runs only when such a device is present; linear circuits keep the single factorization per kind.

Speed: per step one sparse product with ``H_k``, one with ``B`` and one LU solve; no Python work
per element. Correctness first: no further optimisation in this task.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import splu

from coppernicus.engine.si.circuit import (
    GROUND,
    Capacitor,
    Circuit,
    CircuitError,
    CurrentSource,
    Inductor,
    Resistor,
    VoltageSource,
    Waveform,
)
from coppernicus.engine.solve import Cancelled

BE_SUBSTEPS = 16          # backward-Euler sub-steps of h/16 per BE interval (module docstring)
GRID_TOL = 1e-9           # a jump within GRID_TOL·h after a grid time is on the grid


@dataclass(frozen=True)
class StepKind:
    """The integration of one solve: ``method`` "trap" (trapezoidal) or "be" (backward Euler) over
    ``dt_s``."""

    method: str
    dt_s: float


@dataclass(frozen=True)
class Excitation:
    """A known time function entering the right-hand side: ``b[rows] += coeffs · wave(t)``."""

    rows: np.ndarray
    coeffs: np.ndarray
    wave: Waveform


@dataclass(frozen=True)
class DcPath:
    """A DC branch of ``element`` between nodes ``a`` and ``b`` (names) at the operating point:
    ``fixes_voltage`` True for a branch that fixes v(a) − v(b) (voltage source, short, capacitor
    with an initial voltage), False for a conductance."""

    element: str
    a: str
    b: str
    fixes_voltage: bool


class Triplets:
    """Accumulates sparse matrix entries; entries on a ground index (−1) are dropped."""

    def __init__(self) -> None:
        self._r: List[np.ndarray] = []
        self._c: List[np.ndarray] = []
        self._v: List[np.ndarray] = []

    def add(self, rows, cols, vals) -> None:
        r, c, v = np.broadcast_arrays(np.asarray(rows, dtype=np.int64), np.asarray(cols, dtype=np.int64),
                                      np.asarray(vals, dtype=float))
        self._r.append(r.ravel())
        self._c.append(c.ravel())
        self._v.append(v.ravel())

    def matrix(self, n: int) -> sp.csr_matrix:
        if not self._r:
            return sp.csr_matrix((n, n))
        r, c, v = (np.concatenate(x) for x in (self._r, self._c, self._v))
        keep = (r >= 0) & (c >= 0)
        return sp.coo_matrix((v[keep], (r[keep], c[keep])), shape=(n, n)).tocsr()


class Device:
    """Engine side of one IR element type: every instance of the type, in arrays. See the module
    docstring ("Element interface") for the contract; the defaults do nothing."""

    n_branches: int = 0
    has_step_hooks: bool = False

    def __init__(self, elements: Sequence[object]) -> None:
        self.elements = list(elements)

    def bind(self, node_index: Callable[[Sequence[str]], np.ndarray], first_branch: int) -> None:
        pass

    def stamp(self, kind: StepKind, a: Triplets, hist: Triplets) -> None:
        pass

    def stamp_dc(self, a: Triplets, b: np.ndarray) -> None:
        pass

    def excitations(self) -> List[Excitation]:
        return []

    def jumps_s(self, stop_s: float) -> List[float]:
        return []

    def dc_paths(self) -> List[DcPath]:
        return []

    def recorded_currents(self) -> Dict[str, int]:
        return {}

    def imposed_currents(self) -> Dict[str, Waveform]:
        return {}

    def initial_conditions(self) -> List[str]:
        return []

    def assumptions(self) -> List[str]:
        return []

    def rhs(self, b: np.ndarray, t_s: float, kind: StepKind) -> None:
        pass

    def commit(self, x: np.ndarray, t_s: float, on_grid: bool) -> None:
        pass


class _TwoTerminal(Device):
    """Shared set-up: node indices ``a``/``b`` (or ``p``/``n``) and one branch per element if
    ``n_branches`` is set to the count by the subclass."""

    def _nodes(self, node_index, first: str, second: str) -> None:
        self.ia = node_index([getattr(e, first) for e in self.elements])
        self.ib = node_index([getattr(e, second) for e in self.elements])
        self.names = [e.name for e in self.elements]

    def _kcl(self, a: Triplets) -> None:
        a.add(self.ia, self.k, 1.0)
        a.add(self.ib, self.k, -1.0)


class ResistorDevice(_TwoTerminal):
    def bind(self, node_index, first_branch):
        self._nodes(node_index, "a", "b")
        self.g = np.array([1.0 / e.r_ohm for e in self.elements])

    def stamp(self, kind, a, hist):
        self.stamp_dc(a, None)

    def stamp_dc(self, a, b):
        a.add(self.ia, self.ia, self.g)
        a.add(self.ib, self.ib, self.g)
        a.add(self.ia, self.ib, -self.g)
        a.add(self.ib, self.ia, -self.g)

    def dc_paths(self):
        return [DcPath(e.name, e.a, e.b, False) for e in self.elements]


class CapacitorDevice(_TwoTerminal):
    def __init__(self, elements):
        super().__init__(elements)
        self.n_branches = len(self.elements)

    def bind(self, node_index, first_branch):
        self._nodes(node_index, "a", "b")
        self.k = first_branch + np.arange(self.n_branches)
        self.c = np.array([e.c_f for e in self.elements])
        self.ic = np.array([e.v0_v is not None for e in self.elements])
        self.v0 = np.array([e.v0_v if e.v0_v is not None else 0.0 for e in self.elements])

    def stamp(self, kind, a, hist):
        g = (2.0 if kind.method == "trap" else 1.0) * self.c / kind.dt_s
        self._kcl(a)
        a.add(self.k, self.ia, -g)
        a.add(self.k, self.ib, g)
        a.add(self.k, self.k, 1.0)
        hist.add(self.k, self.ia, -g)
        hist.add(self.k, self.ib, g)
        if kind.method == "trap":
            hist.add(self.k, self.k, -1.0)

    def stamp_dc(self, a, b):
        self._kcl(a)
        ic, k = self.ic, self.k
        a.add(k[ic], self.ia[ic], 1.0)            # v(a) − v(b) = v0_v
        a.add(k[ic], self.ib[ic], -1.0)
        b[k[ic]] += self.v0[ic]
        a.add(k[~ic], k[~ic], 1.0)                # open: i = 0

    def dc_paths(self):
        return [DcPath(e.name, e.a, e.b, True) for e in self.elements if e.v0_v is not None]

    def initial_conditions(self):
        return [f"{e.name} {e.v0_v:g} V" for e in self.elements if e.v0_v is not None]


class InductorDevice(_TwoTerminal):
    def __init__(self, elements):
        super().__init__(elements)
        self.n_branches = len(self.elements)

    def bind(self, node_index, first_branch):
        self._nodes(node_index, "a", "b")
        self.k = first_branch + np.arange(self.n_branches)
        self.l_h = np.array([e.l_h for e in self.elements])
        self.ic = np.array([e.i0_a is not None for e in self.elements])
        self.i0 = np.array([e.i0_a if e.i0_a is not None else 0.0 for e in self.elements])

    def stamp(self, kind, a, hist):
        r = (2.0 if kind.method == "trap" else 1.0) * self.l_h / kind.dt_s
        self._kcl(a)
        a.add(self.k, self.ia, 1.0)
        a.add(self.k, self.ib, -1.0)
        a.add(self.k, self.k, -r)
        hist.add(self.k, self.k, -r)
        if kind.method == "trap":
            hist.add(self.k, self.ia, -1.0)
            hist.add(self.k, self.ib, 1.0)

    def stamp_dc(self, a, b):
        self._kcl(a)
        ic, k = self.ic, self.k
        a.add(k[ic], k[ic], 1.0)                  # i = i0_a
        b[k[ic]] += self.i0[ic]
        a.add(k[~ic], self.ia[~ic], 1.0)          # short: v(a) − v(b) = 0
        a.add(k[~ic], self.ib[~ic], -1.0)

    def dc_paths(self):
        return [DcPath(e.name, e.a, e.b, True) for e in self.elements if e.i0_a is None]

    def initial_conditions(self):
        return [f"{e.name} {e.i0_a:g} A" for e in self.elements if e.i0_a is not None]


class VoltageSourceDevice(_TwoTerminal):
    def __init__(self, elements):
        super().__init__(elements)
        self.n_branches = len(self.elements)

    def bind(self, node_index, first_branch):
        self._nodes(node_index, "p", "n")
        self.k = first_branch + np.arange(self.n_branches)

    def stamp(self, kind, a, hist):
        self.stamp_dc(a, None)

    def stamp_dc(self, a, b):
        self._kcl(a)
        a.add(self.k, self.ia, 1.0)
        a.add(self.k, self.ib, -1.0)

    def excitations(self):
        return [Excitation(np.array([k]), np.array([1.0]), e.wave) for k, e in zip(self.k, self.elements)]

    def dc_paths(self):
        return [DcPath(e.name, e.p, e.n, True) for e in self.elements]

    def recorded_currents(self):
        return {e.name: int(k) for k, e in zip(self.k, self.elements)}


class CurrentSourceDevice(_TwoTerminal):
    def bind(self, node_index, first_branch):
        self._nodes(node_index, "p", "n")

    def excitations(self):
        # current p → n through the source: it leaves node p and enters node n
        return [Excitation(np.array([p, n]), np.array([-1.0, 1.0]), e.wave)
                for p, n, e in zip(self.ia, self.ib, self.elements)]

    def imposed_currents(self):
        return {e.name: e.wave for e in self.elements}


_DEVICES: Dict[type, type] = {
    Resistor: ResistorDevice,
    Capacitor: CapacitorDevice,
    Inductor: InductorDevice,
    VoltageSource: VoltageSourceDevice,
    CurrentSource: CurrentSourceDevice,
}


def register_device(element_type: type, device_class: type) -> None:
    """Map an IR element type to the :class:`Device` subclass that simulates it (done by the
    module that defines the device, e.g. ``tline.py`` for ``TLine``)."""
    _DEVICES[element_type] = device_class


@dataclass
class TransientResult:
    """Waveforms on the grid ``times_s`` (k·h): ``node_voltages_v`` per probe, ``source_currents_a``
    per source (SPICE sign: positive into the + terminal through the source; a current source's is
    its waveform). Run facts: ``step_s`` h, ``end_s`` the last time, ``be_substeps``,
    ``be_intervals`` (intervals integrated by BE), ``jumps_s`` (the value jumps in the run),
    ``n_factorizations`` (LU factorizations, the operating point included), ``n_solves`` (time-step
    solves); ``assumptions`` and ``warnings`` as data."""

    times_s: np.ndarray
    node_voltages_v: Dict[str, np.ndarray]
    source_currents_a: Dict[str, np.ndarray]
    step_s: float
    end_s: float
    be_substeps: int
    be_intervals: int
    jumps_s: Tuple[float, ...]
    n_factorizations: int
    n_solves: int
    assumptions: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def simulate(circuit: Circuit, step_s: float, stop_s: float, *, be_substeps: int = BE_SUBSTEPS,
             cancel: Optional[Callable[[], bool]] = None,
             progress: Optional[Callable[[float], None]] = None,
             check_every_steps: int = 1000) -> TransientResult:
    """Transient of ``circuit`` from t = 0 to ``stop_s`` at the fixed step ``step_s`` (both in s).

    ``be_substeps``: backward-Euler sub-steps per BE interval (default :data:`BE_SUBSTEPS`; 0 =
    pure trapezoidal, for verification). Every ``check_every_steps`` grid steps ``cancel()`` is
    called (True raises :class:`coppernicus.engine.solve.Cancelled`) and ``progress(fraction)``
    gets the fraction of steps done (1.0 at the end). Raises :class:`CircuitError` naming the
    element when the initial operating point cannot be solved."""
    h, stop = float(step_s), float(stop_s)
    if not (math.isfinite(h) and h > 0):
        raise ValueError(f"step_s must be a finite value > 0, got {step_s!r}")
    if not (math.isfinite(stop) and stop >= h):
        raise ValueError(f"stop_s must be finite and >= step_s, got {stop_s!r}")
    if int(be_substeps) != be_substeps or be_substeps < 0:
        raise ValueError(f"be_substeps must be an integer >= 0, got {be_substeps!r}")
    if int(check_every_steps) != check_every_steps or check_every_steps < 1:
        raise ValueError(f"check_every_steps must be an integer >= 1, got {check_every_steps!r}")
    m = int(be_substeps)
    n_steps = int(math.ceil(stop / h - 1e-9))
    end = n_steps * h

    devices, n = _compile(circuit)
    excitations = [x for d in devices for x in d.excitations()]
    b_src = _excitation_matrix(excitations, n)

    # ---- value jumps and the step schedule
    found = {t for x in excitations for t in x.wave.jumps_s(end)}
    found |= {t for d in devices for t in d.jumps_s(end) if 0.0 <= t < end}
    jumps = tuple(sorted(found))
    be = _be_intervals(jumps, h, n_steps) if m > 0 else np.zeros(n_steps, dtype=bool)
    counts = np.where(be, m, 1)
    interval = np.repeat(np.arange(n_steps), counts)
    j = np.arange(int(counts.sum())) - np.repeat(np.cumsum(counts) - counts, counts)
    frac = np.where(np.repeat(be, counts), (j + 1) / max(m, 1), 1.0)
    solve_times = (interval + frac) * h                    # BE sub-steps, then (k + 1)·h exactly
    s_all = np.stack([x.wave.at(solve_times) for x in excitations], axis=1) if excitations else None

    # ---- initial operating point
    _check_operating_point(circuit, devices)
    a_dc, b_dc = Triplets(), np.zeros(n)
    for d in devices:
        d.stamp_dc(a_dc, b_dc)
    if excitations:
        b_dc += b_src @ np.array([float(x.wave.at(np.array([0.0]))[0]) for x in excitations])
    x = _factor(a_dc.matrix(n), "the initial operating point").solve(b_dc)
    n_fact = 1
    hooked = [d for d in devices if d.has_step_hooks]
    for d in hooked:
        d.commit(x, 0.0, True)

    # ---- step matrices, each factorized once
    def system(kind: StepKind):
        a, hist = Triplets(), Triplets()
        for d in devices:
            d.stamp(kind, a, hist)
        return _factor(a.matrix(n), f"the {kind.method} step matrix"), hist.matrix(n)

    trap = StepKind("trap", h)
    lu_tr, h_tr = system(trap)
    n_fact += 1
    be_kind = StepKind("be", h / m) if m > 0 else None
    lu_be = h_be = None
    if be.any():
        lu_be, h_be = system(be_kind)
        n_fact += 1

    # ---- recorded quantities
    probes = [p for p in circuit.probes]
    node_pos = {name: i for i, name in enumerate(circuit.nodes)}
    rec_names: List[Tuple[str, str]] = []
    rec_idx: List[int] = []
    for p in dict.fromkeys(probes):
        if p != GROUND:
            rec_names.append(("v", p))
            rec_idx.append(node_pos[p])
    for d in devices:
        for name, k in d.recorded_currents().items():
            rec_names.append(("i", name))
            rec_idx.append(k)
    rec_idx_arr = np.array(rec_idx, dtype=np.int64)
    rec = np.empty((len(rec_idx), n_steps + 1))
    rec[:, 0] = x[rec_idx_arr]

    # ---- the step loop
    p = 0
    for k in range(n_steps):
        if be[k]:
            lu, hist, kind, sub = lu_be, h_be, be_kind, m
        else:
            lu, hist, kind, sub = lu_tr, h_tr, trap, 1
        for jj in range(sub):
            t = solve_times[p]
            b = hist @ x
            if s_all is not None:
                b += b_src @ s_all[p]
            for d in hooked:
                d.rhs(b, t, kind)
            x = lu.solve(b)
            for d in hooked:
                d.commit(x, t, jj == sub - 1)
            p += 1
        rec[:, k + 1] = x[rec_idx_arr]
        if (k + 1) % check_every_steps == 0:
            if cancel is not None and cancel():
                raise Cancelled(f"transient cancelled at t = {(k + 1) * h:.6g} s")
            if progress is not None:
                progress((k + 1) / n_steps)
    if progress is not None and n_steps % check_every_steps != 0:
        progress(1.0)

    # ---- result
    times = np.arange(n_steps + 1) * h
    volts = {p: (np.zeros(n_steps + 1) if p == GROUND else None) for p in probes}
    currents: Dict[str, np.ndarray] = {}
    for row, (what, name) in enumerate(rec_names):
        if what == "v":
            volts[name] = rec[row]
        else:
            currents[name] = rec[row]
    for d in devices:
        for name, wave in d.imposed_currents().items():
            currents[name] = wave.at(times)
    n_be = int(be.sum())
    assumptions = [
        "initial state: the DC operating point at t = 0 (capacitors open, inductors short, every "
        "source at its t = 0 value; at a jump the value before it)",
        f"integration: trapezoidal at the fixed step h = {h:.6g} s; backward-Euler damping by "
        f"{m} sub-steps of h/{m} over each interval containing a source value jump (and the next "
        f"one when the jump is off the grid): {n_be} interval(s); slope changes (ramp corners, PWL "
        f"points) are integrated by the trapezoidal rule, undamped, at the grid times" if m > 0 else
        f"integration: trapezoidal at the fixed step h = {h:.6g} s, backward-Euler damping off",
        "source waveforms sampled at the solve times; ideal jumps are left-continuous",
    ]
    given = [ic for d in devices for ic in d.initial_conditions()]
    if given:
        assumptions.append(f"initial conditions used as given: {', '.join(given)}")
    for d in devices:
        assumptions.extend(d.assumptions())
    warnings = []
    if given:
        warnings.append("initial conditions given: the start is not damped by backward Euler, so a "
                        "mode with h/τ > 2 they excite alternates in sign as it decays (trapezoidal "
                        "ringing); a smaller h, or a start from the operating point, avoids it")
    if end > stop * (1 + 1e-12):
        warnings.append(f"stop_s {stop:.6g} s is not a multiple of h: the run ends at {end:.6g} s")
    if m == 0:
        warnings.append("backward-Euler damping disabled (be_substeps = 0): trapezoidal ringing "
                        "after discontinuities is not damped")
    return TransientResult(
        times_s=times, node_voltages_v=volts, source_currents_a=currents, step_s=h, end_s=end,
        be_substeps=m, be_intervals=n_be, jumps_s=jumps, n_factorizations=n_fact,
        n_solves=p, assumptions=assumptions, warnings=warnings)


# ---------------------------------------------------------------------------------------- helpers

def _compile(circuit: Circuit) -> Tuple[List[Device], int]:
    """One device per element type (in first-appearance order), bound to the unknown layout:
    nodes in declaration order, then each device's branches."""
    groups: Dict[type, List[object]] = {}
    for e in circuit.elements:
        groups.setdefault(type(e), []).append(e)
    node_pos = {name: i for i, name in enumerate(circuit.nodes)}
    node_pos[GROUND] = -1

    def node_index(names: Sequence[str]) -> np.ndarray:
        return np.array([node_pos[nm] for nm in names], dtype=np.int64)

    devices: List[Device] = []
    nxt = len(circuit.nodes)
    for etype, elements in groups.items():
        cls = _DEVICES.get(etype)
        if cls is None:
            raise CircuitError(f"no transient device is registered for {etype.__name__} (element "
                               f"{elements[0].name!r}): import the module that registers it")
        d = cls(elements)
        d.bind(node_index, nxt)
        nxt += d.n_branches
        devices.append(d)
    if nxt == 0:
        raise CircuitError("the circuit has no unknowns (no node other than ground)")
    return devices, nxt


def _excitation_matrix(excitations: List[Excitation], n: int) -> sp.csr_matrix:
    rows, cols, vals = [], [], []
    for j, x in enumerate(excitations):
        keep = x.rows >= 0
        rows.append(x.rows[keep])
        cols.append(np.full(int(keep.sum()), j))
        vals.append(x.coeffs[keep])
    if not excitations:
        return sp.csr_matrix((n, 0))
    return sp.coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                         shape=(n, len(excitations))).tocsr()


def _be_intervals(jumps: Sequence[float], h: float, n_steps: int) -> np.ndarray:
    """Intervals k (t_k, t_k+1] integrated by BE: the one with t_k <= t_b < t_k+1 for each jump,
    and the next one when t_b is more than GRID_TOL·h after t_k. Grid times are k·h exactly as the
    sources are sampled, so the interval that sees a jump is the one marked."""
    be = np.zeros(n_steps, dtype=bool)
    for tb in jumps:
        if not 0.0 <= tb < n_steps * h:
            continue
        k = int(math.floor(tb / h))
        while k > 0 and k * h > tb:
            k -= 1
        while (k + 1) * h <= tb:
            k += 1
        if k >= n_steps:
            continue
        be[k] = True
        if tb - k * h > GRID_TOL * h and k + 1 < n_steps:
            be[k + 1] = True
    return be


def _factor(a: sp.csr_matrix, what: str):
    try:
        return splu(a.tocsc())
    except RuntimeError as exc:                           # SuperLU: "Factor is exactly singular"
        raise CircuitError(f"{what} is singular ({exc}): check for loops of voltage sources and "
                           f"for nodes held only by current sources") from exc


def _check_operating_point(circuit: Circuit, devices: Sequence[Device]) -> None:
    """Name the elements that make the operating point unsolvable (module docstring)."""
    paths = [pth for d in devices for pth in d.dc_paths()]
    parent: Dict[str, str] = {nm: nm for nm in circuit.nodes}
    parent[GROUND] = GROUND

    def find(nm: str) -> str:
        while parent[nm] != nm:
            parent[nm] = parent[parent[nm]]
            nm = parent[nm]
        return nm

    members: Dict[str, List[str]] = defaultdict(list)     # voltage-fixing elements per component
    for pth in paths:
        if not pth.fixes_voltage:
            continue
        ra, rb = find(pth.a), find(pth.b)
        if ra == rb:
            loop = members[ra] + [pth.element]
            raise CircuitError(
                f"the initial operating point is singular: {pth.element!r} closes a loop of branches "
                f"that fix a voltage at DC ({', '.join(loop)}): voltage sources, inductors without "
                f"an initial current (shorts at DC) and capacitors with an initial voltage; give "
                f"an inductor an initial current i0_a, or remove a capacitor's v0_v")
        parent[ra] = rb
        members[rb].extend(members.pop(ra, []) + [pth.element])
    for pth in paths:
        if not pth.fixes_voltage:
            parent[find(pth.a)] = find(pth.b)
    ground = find(GROUND)
    attached: Dict[str, List[str]] = defaultdict(list)
    for e in circuit.elements:
        for t in dict.fromkeys(e.terminals()):
            attached[t].append(e.name)
    for nm in circuit.nodes:
        if find(nm) != ground:
            raise CircuitError(
                f"the initial operating point leaves node {nm!r} undetermined: no resistor, voltage "
                f"source, inductor without an initial current or capacitor with an initial voltage "
                f"connects it to ground (attached: {', '.join(attached[nm])})")
