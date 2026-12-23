"""The transient in production: the start step, the acceptance of a step by halving with an honest
error estimate, the ringing check, and the reuse of an accepted step across corners and sweeps
(task 2.2; spec A3, D1, A1; G0 decision B+D of 2026-12-03).

Units: s, V, A, ohm, F, H; the error target in % of the swing.

Start step (rule B, :func:`start_step`)
    h0 = min(t_r/20, shortest line delay) x ``timestep_factor`` (<= 1); without a line, t_r/20.
    t_r is the 0-100 % edge: a simple driver's (10-90 %) / 0.8 (:func:`rise_0_100_s`), an IBIS
    driver's fastest used corner's 20-80 % time ([Ramp], or, where [Ramp] lacks the corner, each
    edge's full-swing V-T table, rising into the pull-down reference and falling into the pull-up
    one: the quantity [Ramp] gives) / 0.6 (:func:`ibis_rise_0_100_s`;
    every corner unless fewer are named, D9), both linear-edge equivalents, declared. A channel's
    t_r is the SHORTEST declared edge among its stimulus (a pwl's shortest level change) and its
    drivers, conservative and stated (:func:`shortest_rise_0_100_s`, Step C ruling E-I2). The
    line delay bound is the engine's own (Branin's method needs delay >= h). Lumped parasitics,
    however small their time constants, no longer lower h0 (G0: the old rule min(t_r/20,
    tau_min/2, ...) passed every accuracy gate and failed only the speed gate); the circuit's
    smallest time constant tau_min is still computed and reported, and what it guarded, the
    trapezoidal rule's ringing of fast modes (its amplification (2 - h/tau)/(2 + h/tau) < 0 for
    h/tau > 2, M0: up to 12.5 % of swing at h/tau = 6), is covered by the ringing scan, the
    halving and the reference-waveform gate of the tests.

Time constants (:func:`time_constants`)
    The circuit linearized as C x' + G x = 0 (``transient.linearized_matrices``): every line is
    its Z0 to ground at each port (its own Branin companion, the delay not seen: a lower bound on
    the local time constants), each nonlinear table a conductance equal to its largest slope
    inside the rails times the largest k(t) of its waveform, clamps excluded. The rails are the
    voltage sources' levels with 0 V: a node held to ground by a DC voltage source sits at its
    level, any other node anywhere between the lowest and the highest; a table's V = v(a) - v(b)
    then spans a range and the slope taken is the largest |slope| of the segments inside it (a
    clamp, off inside the rails, gives ~0 there; the IBIS clamps, elements named
    ``<instance>.power_clamp`` / ``<instance>.gnd_clamp``, are excluded by name too: their
    on-state time constant is sub-ps and its trapezoidal alternation was measured <= 0.3 % of
    swing in M0). The natural frequencies s solve (sC + G) v = 0. C has nonzero rows only for the
    m capacitor and inductor states, C = E S (E selects those rows), so with M = S (G + sigma C)^-1
    E (m x m) every finite s is s = sigma - 1/mu, mu an eigenvalue of M; mu = 0 belongs to a
    constrained state (an infinite s: a capacitor whose voltage is held by sources, removed first
    when both its terminals are held to ground through voltage sources, and below 1e3 eps of the
    largest |mu| otherwise). sigma = 0 unless G is singular. tau_min = min 1/|s| over the finite
    nonzero s. Dense (``scipy.linalg.eigvals`` of M) up to :data:`DENSE_EIG_MAX_UNKNOWNS`
    unknowns, above it ARPACK on the operator M^-1 (shift-invert at 0), applied by one sparse
    solve of the bordered system [[G + sigma C, -E], [S, 0]]. tau_min is reported, never used for
    the step: when it cannot be computed (ARPACK, or G + sigma C singular for every shift) the
    start step, the acceptance and rule D go on with tau_min = nan and a warning (E-M8).

Acceptance by halving (:func:`accept_transient`)
    The run at h and the run at h/2 of the same circuit are compared at the common samples (every
    sample of the h run: the end is rounded up to a multiple of the start step, so every halved
    run holds them) over every probe; h is accepted when the estimate is within
    ``waveform_error_pct_of_swing`` (default 1 %, A3) of the swing (the caller's: a simple
    driver's v_high - v_low, an IBIS driver's pull-up minus pull-down reference,
    :func:`ibis_swing_v`). The result is the run at the accepted h; its error estimate is the
    maximum of the h vs h/2 difference and the lines' interpolation bound (below).

Blind spot (0.1c)
    h and h/2 can read the same delayed samples and agree while both are wrong. Two guards:
    (1) the interpolation bound of the accepted run, from its recorded line waves
    (``simulate(record_line_waves=True)``): a line reads its far end's wave at t - Td by linear
    interpolation between the samples around it, whose remainder is at most dt^2 |w''| / 8 (the
    linear interpolation error, dt the interval); |w''| dt^2 is taken as the larger second
    difference of the two pairs of intervals next to the query (on a uniform grid |Delta^2 w|; on
    sub-steps the second divided difference times 2), with no added factor; a query on a sample
    (within ``tline.QUERY_TOL`` of the interval) reads it exactly (0). (2) When every line delay
    is a multiple of h (``tline.multiple_of``), a third run is made at the first h' = h (1 - k/16),
    k = 1, 2, ..., 15, for which no delay is a multiple (a construction, not a tolerance),
    compared with the h and h/2 runs at their common instants (every (16 - k)/gcd(16 - k, 16)
    samples of the h run: interpolating one run onto another's grid would add up to |slope
    change| dt/4 at a corner, as large as the target), and the largest pairwise difference enters
    the estimate.

Ringing (:func:`ringing_scan`)
    The rule of task 0.4b, gate (d): a flip at a sample is a sign change of the step-to-step
    difference with both differences above the solver's resolution of a node voltage (twice
    ``transient.NEWTON_UPDATE_TOL_V``); more than MAX_FLIP_RUN = 4 consecutive flips is sustained
    alternation (an isolated disturbance flips at most twice in a row; the trapezoidal response of
    a mode with h/tau > 2 flips at every step). Detected in the accepted run with an amplitude at
    or above the floor, :data:`RINGING_FLOOR_SHARE` (0.1) of the error target (0.1 x
    ``waveform_error_pct_of_swing`` % of the swing, Step C queued ruling): one more halving; still
    detected then (or at the budget): a warning naming the node and the time. Below the floor
    (an alternation a tenth of what the estimate may already carry) it is reported (``ringing``,
    an assumption) and never costs a halving; the same floor holds in rule D's reused run.

Peak of a victim (``peak_probes``, 0.7.0)
    A step error of 1 % of the swing can be as large as the noise on a quiet line. With
    ``peak_probes`` (a victim's nodes) the acceptance also takes the largest |v(t) - v(0)| over them
    (the noise peak; the victim is at rest at t = 0) and the step's error there: the largest of the
    h vs h/2 difference at those probes, the third run's there, and the lines' interpolation bound
    (over every line: an aggressor's wave enters the victim through the coupled modes). While that
    error is above both :data:`PEAK_ERROR_SHARE` (5 %) of the peak and :data:`PEAK_ERROR_FLOOR_V`
    (1 mV), the step halves again, within the run budget and as long as two halvings still take a
    tenth off it. The error is reported in V (``peak_error_v``), to be added to the noise;
    ``peak_within_target`` False says the halving stopped before. Without ``peak_probes`` nothing
    changes.

Budget (:class:`RunBudget`)
    A pair (with its third run) is run only when its grid steps and its memory, estimated before
    it runs (:func:`estimate_run`: recorded waveforms, sampled sources and line waves, the
    session's estimate-before-solve pattern), fit the budget; otherwise the acceptance stops at
    the last pair and says "waveform error target not reached" with the measured estimate. Never
    a silent accept.

Reuse (rule D, :func:`reuse_transient`)
    A later corner or sweep point runs once at min(accepted h, its own start h); a point whose own
    start h is below the accepted h, or whose ringing scan fires, repeats the full acceptance
    (declared in its warnings); a reused run's error is the first corner's (stated in its
    assumptions), with its own interpolation bound included.

Sources (none re-read for this file, no equation number claimed): the trapezoidal rule's
amplification factor and stability, e.g. U. M. Ascher, L. R. Petzold, *Computer Methods for
Ordinary Differential Equations and Differential-Algebraic Equations* (SIAM 1998), ch. 3; the
linear-interpolation remainder f''(xi)(x - a)(x - b)/2, at most (b - a)^2 max|f''| / 8, e.g. R. L.
Burden, J. D. Faires, *Numerical Analysis*, ch. 3; generalized eigenvalues of a descriptor system,
e.g. G. H. Golub, C. F. Van Loan, *Matrix Computations*, ch. 7 (the QZ setting); the measured
facts (M0's ringing amplitude, 0.1c's blind case, 0.4b's flip rule) are the task reports'.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, replace
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np
import scipy.linalg as sla
import scipy.sparse as sp
from scipy.sparse.linalg import ArpackError, ArpackNoConvergence, LinearOperator, eigs, splu

from coppernicus.engine.si import mtl as _mtl
from coppernicus.engine.si import tline
from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.circuit import (
    GROUND,
    MTL,
    Circuit,
    Dc,
    Pulse,
    Pwl,
    Step,
    TableConductance,
    TLine,
    VoltageSource,
)
from coppernicus.engine.solve import Cancelled

RISE_FRACTION = 20                     # rule B: h0 <= t_r / 20
RINGING_FLOOR_SHARE = 0.1              # queued ruling: an alternation below 0.1 of the error target is
                                       # reported, never halved
EDGE_10_90_OF_0_100 = 0.8              # a linear edge's 10-90 % time is 0.8 of its 0-100 % time
RAMP_20_80_OF_0_100 = 0.6              # ... and its 20-80 % time 0.6 of it
WAVEFORM_ERROR_PCT_OF_SWING = 1.0      # A3's default target
MAX_FLIP_RUN = 4                       # task 0.4b gate (d): more consecutive flips = sustained
THIRD_RUN_DIVISIONS = 16               # the third run's h' = h (1 - k/16)
DENSE_EIG_MAX_UNKNOWNS = 2000          # dense eigenvalues up to this many unknowns, ARPACK above
ARPACK_EIGENVALUES = 6                 # the largest |s| asked of ARPACK (several: clustered at a band edge)
ARPACK_NCV = 40                        # Arnoldi vectors (a 5000-unknown ladder: 0.7 s, 3e-10 off dense)
ARPACK_TOL = 1e-10                     # relative accuracy of the eigenvalues
ARPACK_MAXITER = 20000
EIG_ZERO_REL = 1e3 * np.finfo(float).eps   # |mu| below this times the largest: a constrained state
SHIFTS_PER_S = (0.0, 1e10, 1e11, 1e12)     # sigma tried in turn while G + sigma C is singular
PEAK_ERROR_SHARE = 0.05                # a victim's step error: at most this share of its noise peak ...
PEAK_ERROR_FLOOR_V = 1e-3              # ... or this much (V), whichever is larger
PEAK_MIN_GAIN = 0.9                    # two halvings must bring the victim's error below this share of it
DEFAULT_MAX_STEPS = 4_000_000          # a run budget (policy, not physics): grid steps of one pair
DEFAULT_MEMORY_BYTES = 8 * 2 ** 30     # where this machine's memory cannot be read
IBIS_CLAMP_SUFFIXES = (".power_clamp", ".gnd_clamp")


class BudgetExceeded(ValueError):
    """Even the first pair of runs exceeds the run budget: nothing was run. ``estimate`` is the
    pair's (:class:`RunEstimate`)."""

    def __init__(self, message: str, estimate: "RunEstimate"):
        super().__init__(message)
        self.estimate = estimate


# ------------------------------------------------------------------------------------- data

class StartStep(NamedTuple):
    """Rule B's start step ``h0_s``, the circuit's smallest time constant ``tau_min_s``
    (reported, not used for h0) and ``limiting``: what sets h0 (the rise time, or a line)."""

    h0_s: float
    tau_min_s: float
    limiting: str


@dataclass(frozen=True)
class TimeConstants:
    """The circuit's smallest time constant ``tau_min_s`` (inf without a dynamic state), how it was
    computed (``method`` "dense" or "sparse", ``unknowns`` n, ``states`` m) and what was assumed."""

    tau_min_s: float
    method: str
    unknowns: int
    states: int
    assumptions: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()


@dataclass(frozen=True)
class Ringing:
    """Sustained alternation found by :func:`ringing_scan`: at ``node``, starting at ``time_s``,
    ``flips`` consecutive sign flips of the step-to-step difference, alternating amplitude
    ``amplitude_v`` (a·(-1)^n has the second difference 4a)."""

    node: str
    time_s: float
    flips: int
    amplitude_v: float


@dataclass(frozen=True)
class RunEstimate:
    """The cost of one or more runs: grid ``steps``, ``memory_bytes`` (the recorded waveforms,
    sampled sources and line waves, :func:`estimate_run`) and ``seconds`` (None when not known)."""

    steps: int
    memory_bytes: int
    seconds: Optional[float] = None

    def __add__(self, other: "RunEstimate") -> "RunEstimate":
        secs = None if self.seconds is None or other.seconds is None else self.seconds + other.seconds
        return RunEstimate(self.steps + other.steps, self.memory_bytes + other.memory_bytes, secs)


@dataclass(frozen=True)
class RunBudget:
    """What one pair of runs (with its third run, when needed) may cost: ``max_steps`` grid steps
    (a policy default, :data:`DEFAULT_MAX_STEPS`) and ``max_memory_bytes`` (None: half of this
    machine's memory, :data:`DEFAULT_MEMORY_BYTES` where it cannot be read)."""

    max_steps: int = DEFAULT_MAX_STEPS
    max_memory_bytes: Optional[int] = None

    def memory_limit_bytes(self) -> int:
        if self.max_memory_bytes is not None:
            return int(self.max_memory_bytes)
        from coppernicus.engine.ac import total_memory_bytes
        total = total_memory_bytes()
        return DEFAULT_MEMORY_BYTES if total is None else total // 2

    def allows(self, est: RunEstimate) -> bool:
        return est.steps <= self.max_steps and est.memory_bytes <= self.memory_limit_bytes()


@dataclass(frozen=True)
class ThirdRun:
    """The blind-spot run: at ``step_s`` = h (1 - k/16), its largest difference ``difference_v``
    from the h and h/2 runs at their common instants (every ``common_every_s`` with the h run)."""

    step_s: float
    k: int
    difference_v: float
    common_every_s: float


@dataclass(frozen=True)
class RunRecord:
    """One run of an acceptance: its step, grid steps and wall time."""

    step_s: float
    steps: int
    seconds: float


@dataclass(frozen=True)
class AcceptedTransient:
    """An accepted transient. ``result``: the run at the accepted ``step_s`` (its own assumptions
    and warnings are the engine's). ``error_v``: the estimate (max of the h vs h/2 difference
    ``difference_v``, the lines' ``interpolation_bound_v`` and, when made, the ``third_run``'s
    difference), ``error_pct_of_swing`` of ``swing_v``; ``within_target`` against
    ``target_pct_of_swing``; ``halvings`` from the start step; ``ringing`` found in the accepted
    run (None: none). ``estimate``: what the acceptance cost, ``steps`` (every run's grid steps)
    and ``seconds`` (their wall time) as run, ``memory_bytes`` the largest pair's estimate.
    ``tau_min_s`` the circuit's smallest time constant; ``runs`` each run made; ``reused`` True
    for a single run at a reused step (rule D, :func:`reuse_transient`: the error is then the
    first corner's). ``assumptions`` and ``warnings`` of the acceptance, as data."""

    result: tr.TransientResult
    step_s: float
    error_v: float
    error_pct_of_swing: float
    within_target: bool
    halvings: int
    interpolation_bound_v: float
    third_run: Optional[ThirdRun]
    ringing: Optional[Ringing]
    estimate: RunEstimate
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]
    difference_v: float = math.nan
    tau_min_s: float = math.nan
    swing_v: float = math.nan
    target_pct_of_swing: float = WAVEFORM_ERROR_PCT_OF_SWING
    runs: Tuple[RunRecord, ...] = ()
    reused: bool = False
    # the ringing floor, V: an alternation below it is reported, never halved (RINGING_FLOOR_SHARE)
    ringing_floor_v: float = math.nan
    # the victim's noise peak (V) and its node, and the step's error there (V); None: no peak_probes
    peak_v: Optional[float] = None
    peak_probe: Optional[str] = None
    peak_error_v: Optional[float] = None
    peak_within_target: Optional[bool] = None


# ------------------------------------------------------------------------- edges and swings

def rise_0_100_s(edge_10_90_s: float) -> float:
    """A simple driver's 0-100 % edge from its 10-90 % time: (10-90 %) / 0.8, exact for a linear
    edge (declared for any other)."""
    t = float(edge_10_90_s)
    if not (math.isfinite(t) and t > 0):
        raise ValueError(f"edge_10_90_s must be finite and > 0, got {edge_10_90_s!r}")
    return t / EDGE_10_90_OF_0_100


def ibis_rise_0_100_s(model, corners: Sequence[str] = ("typ", "min", "max")) -> Tuple[float, str]:
    """An IBIS driver's 0-100 % edge for the start step: the fastest 20-80 % time over the used
    ``corners`` (default every corner, D9; Step C ruling E-M2) and both edges, from [Ramp] (dV/dt_r,
    dV/dt_f: dt is the 20-80 % time), or, for a corner [Ramp] lacks, from that edge's full-swing
    V-T table: the rising table whose fixture voltage is nearest the pull-down reference
    ([Pulldown Reference], else 0 V), the falling one nearest the pull-up reference ([Pullup
    Reference], else [Voltage Range]), the quantity [Ramp] gives (Step C review E-M2: on the
    synthetic file the rising typ table into 0 V equals [Ramp] dV/dt_r); its 20-80 % crossings of its
    own first to last value. Where no reference is known, every table of the edge is taken and the
    fastest kept (conservative, said). Divided by 0.6 (a linear edge's 20-80 % share). Returns
    (t_r_s, the note to declare)."""
    found: List[Tuple[float, str]] = []
    for corner in corners:
        if corner not in ("typ", "min", "max"):
            raise ValueError(f"corner must be typ, min or max, got {corner!r}")
        for edge in ("r", "f"):
            ramp = None if model.ramp is None else getattr(getattr(model.ramp, f"dv_dt_{edge}"), corner)
            if ramp is not None and ramp.dt_s > 0:
                found.append((float(ramp.dt_s), f"[Ramp] dV/dt_{edge} {corner}"))
                continue
            found += _full_swing_tables(model, edge, corner)
    if not found:
        raise ValueError(f"model {getattr(model, 'name', '?')!r}: no [Ramp] or V-T table gives a 20-80 % "
                         f"time for corner(s) {', '.join(corners)}")
    dt, where = min(found)
    t_r = dt / RAMP_20_80_OF_0_100
    return t_r, (f"rise time t_r = {t_r:.6g} s: the fastest 20-80 % time of the used corner(s) "
                 f"({dt:.6g} s, {where}) / 0.6, the 0-100 % time of a linear edge")


def _corner(c, corner: str) -> Optional[float]:
    """A ``Corners`` value at ``corner`` (NA: typ), None when absent."""
    if c is None:
        return None
    v = getattr(c, corner)
    return float(v) if v is not None else (None if c.typ is None else float(c.typ))


def _full_swing_tables(model, edge: str, corner: str) -> List[Tuple[float, str]]:
    """(20-80 % time, note) of ``edge``'s ("r" | "f") full-swing V-T table at ``corner``: the table
    whose fixture voltage is nearest the pull-down reference (rising) or the pull-up reference
    (falling), or, of an ECL model, Vcc - 2 V for both (its [Ramp] load, IBIS 8.0 section 9, 3) b); every
    table of the edge when the reference is not known (said)."""
    from coppernicus.engine.si.ibis.driver import ECL_TYPES, ECL_VTERM_DROP_V
    tables = model.rising_waveforms if edge == "r" else model.falling_waveforms
    ecl = str(getattr(model, "model_type", "")).lower() in ECL_TYPES
    if edge == "r" and not ecl:
        ref = _corner(getattr(model, "pulldown_reference_v", None), corner)
        ref = 0.0 if ref is None else ref
        what = "pull-down reference"
    else:
        ref = _corner(getattr(model, "pullup_reference_v", None), corner)
        ref = _corner(getattr(model, "voltage_range_v", None), corner) if ref is None else ref
        what = "pull-up reference"
        if ecl:
            ref, what = None if ref is None else ref - ECL_VTERM_DROP_V, "termination voltage Vcc - 2 V"
    timed = []
    for w in tables:
        dt = _crossing_20_80_s(np.asarray(w.time_s, dtype=float),
                               np.asarray(getattr(w, f"v_{corner}_v"), dtype=float))
        if dt is None:
            continue
        fixture = getattr(w, f"v_fixture_{corner}_v", None) if corner != "typ" else None
        fixture = w.v_fixture_v if fixture is None else fixture
        timed.append((dt, w, fixture))
    if not timed:
        return []
    if ref is None or any(f is None for _, _, f in timed):
        return [(dt, f"{w.edge} V-T table {corner} (line {w.line}; no {what} or fixture voltage known, so "
                     "every table of the edge was taken, the fastest kept: conservative)")
                for dt, w, _ in timed]
    dt, w, fixture = min(timed, key=lambda x: (abs(x[2] - ref), x[0]))
    return [(dt, f"{w.edge} V-T table {corner} (line {w.line}, the full-swing table: fixture {fixture:g} V "
                 f"at the {what} {ref:g} V, the quantity [Ramp] gives)")]


def shortest_rise_0_100_s(edges) -> Tuple[float, str]:
    """A channel's t_r (0-100 %) for the builder's merge decisions and the start step: the SHORTEST
    of the declared edges (Step C ruling E-I2, conservative): ``edges`` maps a name (the stimulus,
    each driver) to its 0-100 % edge in s, None for one that declares none (skipped). Returns
    (t_r_s, the note naming which edge set it and every edge considered). Raises ValueError when no
    edge is given or one is not finite and > 0."""
    given = []
    for name, value in dict(edges).items():
        if value is None:
            continue
        t = float(value)
        if not (math.isfinite(t) and t > 0):
            raise ValueError(f"the edge of {name} must be finite and > 0 s, got {value!r}")
        given.append((t, str(name)))
    if not given:
        raise ValueError("no edge given: the stimulus or a driver must declare its 0-100 % edge")
    t_r, name = min(given)
    listed = ", ".join(f"{n} {t:.6g} s" for t, n in given)
    return t_r, (f"t_r = {t_r:.6g} s (0-100 %): the shortest declared edge, {name}'s, among {listed} "
                 "(conservative: the step and merge rules follow the fastest edge)")


def _crossing_20_80_s(t: np.ndarray, v: np.ndarray) -> Optional[float]:
    if len(t) < 2 or not np.all(np.isfinite(v)) or v[-1] == v[0]:
        return None
    rising = v[-1] > v[0]
    times = []
    for frac in (0.2, 0.8):
        level = v[0] + frac * (v[-1] - v[0])
        above = (v >= level) if rising else (v <= level)
        k = int(np.argmax(above))
        if not above[k] or k == 0:
            return None
        times.append(t[k - 1] + (level - v[k - 1]) * (t[k] - t[k - 1]) / (v[k] - v[k - 1]))
    dt = times[1] - times[0]
    return dt if dt > 0 else None


def ibis_swing_v(buffer) -> float:
    """An IBIS driver's nominal swing at its corner: the pull-up reference minus the pull-down
    reference (a ``driver.Buffer``), declared; an ECL output's (both references are its supply): between
    its two levels in 50 ohm to Vcc - 2 V, the load its type is measured in."""
    if buffer.ecl:
        from coppernicus.engine.si.ibis.driver import ecl_test_levels
        levels = ecl_test_levels(buffer)
        return levels.v_high_v - levels.v_low_v
    return float(buffer.pullup_ref_v) - float(buffer.pulldown_ref_v)


# ------------------------------------------------------------------------------- start step

def line_delays(circuit: Circuit) -> List[Tuple[str, float]]:
    """Every line delay of the circuit, named: each TLine's, and each MTL's modal delays."""
    out: List[Tuple[str, float]] = []
    for e in circuit.elements:
        if isinstance(e, TLine):
            out.append((f"line {e.name!r}", float(e.delay_s)))
        elif isinstance(e, MTL):
            d = _mtl.modal_decomposition(e.l_h_per_m, e.c_f_per_m, e.length_m)
            out += [(f"line {e.name!r} mode {k + 1}", float(x)) for k, x in enumerate(d.delay_s)]
    return out


def arrival_delays(circuit: Circuit, from_node: str) -> Dict[str, float]:
    """The earliest a change at ``from_node`` can reach each node of ``circuit`` (s; Step D review S
    I3: a probe's measurement window starts at the edge's arrival there). The shortest path in line
    delay (Dijkstra): a TLine's ends are its delay apart, an MTL's near and far ends its fastest
    modal delay apart (its near ends joined at 0 among themselves, and so its far ends: coupling at an
    end is immediate), any other element's terminals 0 apart (a lumped element's own delay is not
    counted, so this is a lower bound on the arrival: the lossless lines carry nothing faster); never
    through ground (node "0"). A node not reached from ``from_node`` is left out."""
    import heapq
    adj: Dict[str, List[Tuple[str, float]]] = {}

    def join(a: str, b: str, d: float) -> None:
        if a != GROUND and b != GROUND and a != b:
            adj.setdefault(a, []).append((b, d))
            adj.setdefault(b, []).append((a, d))
    for e in circuit.elements:
        if isinstance(e, TLine):
            join(e.p1, e.p2, float(e.delay_s))
        elif isinstance(e, MTL):
            fastest = float(min(_mtl.modal_decomposition(e.l_h_per_m, e.c_f_per_m, e.length_m).delay_s))
            for ends in (e.near_nodes, e.far_nodes):
                for a in ends[1:]:
                    join(ends[0], a, 0.0)
            for a, b in zip(e.near_nodes, e.far_nodes):
                join(a, b, fastest)
        else:
            terms = [t for t in getattr(e, "terminals", lambda: ())() if t != GROUND]
            for a in terms[1:]:
                join(terms[0], a, 0.0)
    best: Dict[str, float] = {from_node: 0.0}
    heap = [(0.0, from_node)]
    while heap:
        d, n = heapq.heappop(heap)
        if d > best.get(n, math.inf):
            continue
        for m, w in adj.get(n, ()):
            if d + w < best.get(m, math.inf):
                best[m] = d + w
                heapq.heappush(heap, (d + w, m))
    return best


def start_step(circuit: Circuit, t_r_s: float, factor: float = 1.0) -> StartStep:
    """Rule B (module docstring): h0 = min(t_r/20, shortest line delay) x ``factor`` (0 < factor
    <= 1, the project's ``timestep_factor``), t_r/20 x factor without a line; ``limiting`` names
    the rise time or the line; ``tau_min_s`` from :func:`time_constants`, reported only."""
    t_r = float(t_r_s)
    if not (math.isfinite(t_r) and t_r > 0):
        raise ValueError(f"t_r_s must be finite and > 0, got {t_r_s!r}")
    f = float(factor)
    if not (math.isfinite(f) and 0 < f <= 1):
        raise ValueError(f"factor (timestep_factor) must be in (0, 1], got {factor!r}")
    h0, limiting = t_r / RISE_FRACTION, f"the rise time (t_r/{RISE_FRACTION} = {t_r / RISE_FRACTION:.6g} s)"
    delays = line_delays(circuit)
    if delays:
        name, d = min(delays, key=lambda x: x[1])
        if d < h0:
            h0, limiting = d, f"{name} (delay {d:.6g} s, the shortest)"
    return StartStep(h0 * f, _time_constants_or_nan(circuit).tau_min_s, limiting)


# --------------------------------------------------------------------------- time constants

_TAU_CACHE: Dict[int, Tuple[Circuit, TimeConstants]] = {}


def time_constants(circuit: Circuit, *, dense_max_unknowns: int = DENSE_EIG_MAX_UNKNOWNS) -> TimeConstants:
    """tau_min of ``circuit`` (module docstring, "Time constants"). The last few results are
    kept by circuit identity."""
    hit = _TAU_CACHE.get(id(circuit))
    if hit is not None and hit[0] is circuit and dense_max_unknowns == DENSE_EIG_MAX_UNKNOWNS:
        return hit[1]
    stand_in, notes = _linear_stand_in(circuit)
    g, c, unknowns = tr.linearized_matrices(stand_in, at_v=np.zeros(len(stand_in.nodes)))
    n = g.shape[0]
    c = c.tocsr()
    states = np.flatnonzero(np.diff(c.indptr) > 0)
    held = _source_held_nodes(circuit)
    node_count = len(circuit.nodes)
    constrained = []
    for r in states:
        cols = c.indices[c.indptr[r]:c.indptr[r + 1]]
        if cols.size and np.all(cols < node_count) and all(circuit.nodes[j] in held for j in cols):
            constrained.append(unknowns[r])
    keep = np.array([unknowns[r] not in constrained for r in states], dtype=bool)
    states = states[keep] if states.size else states
    m = len(states)
    assumptions = list(notes) + [
        "tau_min: the smallest 1/|s| over the natural frequencies s of the circuit linearized as above, "
        "lines as their Z0 at each port (their delay not seen: a lower bound on the local time "
        "constants), sources off; for the report and the ringing and reference checks only (rule B: "
        "it does not set the start step)"]
    warnings: List[str] = []
    if constrained:
        assumptions.append(f"capacitor state(s) held by voltage sources at both ends left out (no "
                           f"dynamics): {', '.join(constrained[:10])}")
    if m == 0:
        out = TimeConstants(math.inf, "none", n, 0, tuple(assumptions + ["no capacitor or inductor: no time "
                                                                          "constant"]), ())
        _remember(circuit, out, dense_max_unknowns)
        return out
    s_mat = c[states, :]
    e_mat = sp.csr_matrix((np.ones(m), (states, np.arange(m))), shape=(n, m))
    method = "dense" if n <= dense_max_unknowns else "sparse"
    last_error = None
    for sigma in SHIFTS_PER_S:
        a = (g + sigma * c).tocsc() if sigma else g.tocsc()
        try:
            if method == "dense":
                lu = splu(a)
                x = lu.solve(e_mat.toarray())
                mu = sla.eigvals(s_mat @ x)
            else:
                mu, partial = _largest_inverse_eigs(a, e_mat, s_mat, m)
                if partial:
                    warnings.append(partial)
        except RuntimeError as exc:          # SuperLU: singular
            last_error = exc
            continue
        break
    else:
        raise tr.CircuitError(f"tau_min: G + sigma C is singular for every shift tried ({last_error}); the "
                              "circuit linearized for its time constants has no unique solution")
    if method == "dense":
        big = float(np.max(np.abs(mu))) if mu.size else 0.0
        mu = mu[np.abs(mu) > EIG_ZERO_REL * big]
        if mu.size < m:
            warnings.append(f"{m - mu.size} state(s) with no finite time constant (constrained, or exactly "
                            "on the shift): left out of tau_min")
        s = sigma - 1.0 / mu
    else:
        s = sigma - mu                        # mu here: eigenvalues of M^-1, 1/mu_M = sigma - s
    s = s[np.abs(s) > 0]
    tau = 1.0 / float(np.max(np.abs(s))) if s.size else math.inf

    if sigma:
        assumptions.append(f"G singular (a node held only by capacitors or zero-slope tables): the "
                           f"eigenvalues taken at the shift sigma = {sigma:g} 1/s")
    assumptions.append(f"tau_min = {tau:.6g} s ({method} eigenvalues: {n} unknowns, {m} states)")
    out = TimeConstants(tau, method, n, m, tuple(assumptions), tuple(warnings))
    _remember(circuit, out, dense_max_unknowns)
    return out


def _time_constants_or_nan(circuit: Circuit) -> TimeConstants:
    """:func:`time_constants`, or tau_min = nan with a warning when it cannot be computed (E-M8):
    tau_min is reported, never used for the step, so its failure blocks nothing."""
    try:
        return time_constants(circuit)
    except (tr.CircuitError, ArpackError, np.linalg.LinAlgError) as exc:
        return TimeConstants(math.nan, "failed", 0, 0, (), (
            f"tau_min could not be computed ({exc}); reported as nan, it does not set the step (rule B): "
            "the h vs h/2 acceptance stands",))


def _tau_note(tau: float, h: float) -> str:
    if math.isnan(tau):
        return "tau_min: not computed (see the warnings); it does not set the step (rule B)"
    if math.isfinite(tau) and tau > 0:
        return f"tau_min = {tau:.6g} s (h/tau_min = {h / tau:.3g}): reported, not used for the step (rule B)"
    return "tau_min: no time constant (no capacitor or inductor)"


def _remember(circuit: Circuit, out: TimeConstants, dense_max_unknowns: int) -> None:
    if dense_max_unknowns != DENSE_EIG_MAX_UNKNOWNS:      # only the default method is kept
        return
    if len(_TAU_CACHE) >= 8:
        _TAU_CACHE.pop(next(iter(_TAU_CACHE)))
    _TAU_CACHE[id(circuit)] = (circuit, out)


def _largest_inverse_eigs(a: sp.csc_matrix, e_mat: sp.csr_matrix, s_mat: sp.csr_matrix,
                          m: int) -> Tuple[np.ndarray, str]:
    """The few largest eigenvalues of M^-1, M = S A^-1 E, by ARPACK: M^-1 y is z of the bordered
    system [[A, -E], [S, 0]] [x; z] = [0; y] (x = A^-1 E z, S x = y). Returns them with a warning
    text ("" when ARPACK converged on all)."""
    n = a.shape[0]
    k = sp.bmat([[a, -e_mat], [s_mat, None]], format="csc")
    lu = splu(k)
    rhs = np.zeros(n + m)

    def apply(y):
        rhs[:n] = 0.0
        rhs[n:] = np.real(y) if not np.iscomplexobj(y) else y.real
        out = lu.solve(rhs)[n:]
        if np.iscomplexobj(y):
            rhs[n:] = y.imag
            out = out + 1j * lu.solve(rhs)[n:]
        return out

    op = LinearOperator((m, m), matvec=apply, dtype=float)
    if m <= 3:                                 # ARPACK needs k < m - 1: small enough for dense
        dense = np.column_stack([apply(np.eye(m)[:, j]) for j in range(m)])
        return np.linalg.eigvals(dense), ""
    k_eigs = min(ARPACK_EIGENVALUES, m - 2)
    ncv = min(m, max(2 * k_eigs + 1, ARPACK_NCV))
    try:
        v0 = np.random.default_rng(0).standard_normal(m)     # fixed start: the same run every time
        return eigs(op, k=k_eigs, which="LM", ncv=ncv, tol=ARPACK_TOL, maxiter=ARPACK_MAXITER, v0=v0,
                    return_eigenvectors=False), ""
    except ArpackNoConvergence as exc:
        if len(exc.eigenvalues):
            return np.asarray(exc.eigenvalues), (
                f"tau_min: ARPACK converged on {len(exc.eigenvalues)} of {k_eigs} eigenvalues only ({exc}); "
                "the largest natural frequency may be missed, so tau_min may be too large")
        raise tr.CircuitError(f"tau_min: ARPACK did not converge on the largest natural frequency of this "
                              f"{n}-unknown circuit ({exc})") from exc


def _source_held_nodes(circuit: Circuit) -> set:
    """Nodes tied to ground through voltage sources only (their voltage is a source's)."""
    parent = {nm: nm for nm in circuit.nodes}
    parent[GROUND] = GROUND

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for e in circuit.elements:
        if isinstance(e, VoltageSource):
            parent[find(e.p)] = find(e.n)
    root = find(GROUND)
    return {nm for nm in circuit.nodes if find(nm) == root}


def _wave_range(wave) -> Tuple[float, float]:
    """The lowest and highest value a source waveform takes."""
    if isinstance(wave, Dc):
        vals = [wave.level]
    elif isinstance(wave, Step):
        vals = [wave.level0, wave.level1]
    elif isinstance(wave, Pulse):
        vals = [wave.level1, wave.level2]
    elif isinstance(wave, Pwl):
        vals = list(wave.levels)
    else:
        raise tr.CircuitError(f"unknown source waveform {type(wave).__name__}")
    return float(min(vals)), float(max(vals))


def _linear_stand_in(circuit: Circuit) -> Tuple[Circuit, List[str]]:
    """The circuit with each table replaced by a linear two-point table of its largest slope inside
    the rails times its largest k (module docstring); IBIS clamps get slope 0."""
    tables = [e for e in circuit.elements if isinstance(e, TableConductance)]
    if not tables:
        return circuit, []
    levels = [0.0]
    fixed: Dict[str, float] = {GROUND: 0.0}
    for e in circuit.elements:
        if isinstance(e, VoltageSource):
            lo, hi = _wave_range(e.wave)
            levels += [lo, hi]
            if isinstance(e.wave, Dc):
                if e.n == GROUND:
                    fixed[e.p] = float(e.wave.level)
                elif e.p == GROUND:
                    fixed[e.n] = -float(e.wave.level)
    v_lo, v_hi = min(levels), max(levels)

    def node_range(nm):
        return (fixed[nm], fixed[nm]) if nm in fixed else (v_lo, v_hi)

    elements, clamps, used = [], [], []
    for e in circuit.elements:
        if not isinstance(e, TableConductance):
            elements.append(e)
            continue
        if e.name.endswith(IBIS_CLAMP_SUFFIXES):
            slope = 0.0
            clamps.append(e.name)
        else:
            (a_lo, a_hi), (b_lo, b_hi) = node_range(e.a), node_range(e.b)
            slope = _max_slope_in(np.asarray(e.v_points_v), np.asarray(e.i_points_a), a_lo - b_hi,
                                  a_hi - b_lo)
            if e.k is not None:
                k_lo, k_hi = _wave_range(e.k)
                slope *= max(abs(k_lo), abs(k_hi))
            used.append(f"{e.name} {slope:.4g} S")
        elements.append(TableConductance(e.name, e.a, e.b, (-1.0, 1.0), (-slope, slope)))
    notes = [f"tau_min: each table conductance at its largest |slope| for V = v(a) - v(b) inside the rails "
             f"[{v_lo:g}, {v_hi:g}] V (a node held by a DC source at its level) times the largest |k(t)|: "
             + (", ".join(used[:10]) + (f" and {len(used) - 10} more" if len(used) > 10 else "") if used
                else "none")]
    if clamps:
        notes.append(f"tau_min: clamps excluded ({', '.join(clamps[:10])}"
                     f"{f' and {len(clamps) - 10} more' if len(clamps) > 10 else ''}): their on-state time "
                     f"constant is sub-ps and its trapezoidal alternation was measured <= 0.3 % of swing "
                     f"(M0)")
    return Circuit(circuit.nodes, tuple(elements), circuit.probes), notes


def _max_slope_in(vp: np.ndarray, ip: np.ndarray, lo: float, hi: float) -> float:
    """The largest |slope| of the table's segments (the end ones extended) over V in [lo, hi]; a
    single V takes the segment above it, as the engine does at a table point."""
    slopes = np.diff(ip) / np.diff(vp)
    seg_lo = np.concatenate([[-np.inf], vp[1:-1]])
    seg_hi = np.concatenate([vp[1:-1], [np.inf]])
    if hi <= lo:
        j = int(np.searchsorted(vp[1:-1], lo, side="right"))
        return float(abs(slopes[j]))
    inside = (seg_hi > lo) & (seg_lo < hi)
    return float(np.max(np.abs(slopes[inside]))) if inside.any() else 0.0


# ------------------------------------------------------------------ ringing and line bound

def ringing_scan(result: tr.TransientResult, *, resolution_v: Optional[float] = None) -> Optional[Ringing]:
    """Sustained alternation in the probes' waveforms (module docstring, "Ringing"): the largest
    of the runs of more than MAX_FLIP_RUN consecutive flips, or None."""
    res = 2.0 * tr.NEWTON_UPDATE_TOL_V if resolution_v is None else float(resolution_v)
    worst: Optional[Ringing] = None
    for node, v in result.node_voltages_v.items():
        if node == GROUND or len(v) < 3:
            continue
        d = np.diff(np.asarray(v, dtype=float))
        flip = (d[:-1] * d[1:] < 0) & (np.abs(d[:-1]) > res) & (np.abs(d[1:]) > res)
        if not flip.any():
            continue
        amp = np.abs(np.diff(d)) / 4.0
        edges = np.diff(np.concatenate([[0], flip.astype(np.int8), [0]]))
        starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
        for a, b in zip(starts, ends):
            if b - a > MAX_FLIP_RUN:
                found = Ringing(node, float(result.times_s[a + 1]), int(b - a), float(amp[a:b].max()))
                if worst is None or found.amplitude_v > worst.amplitude_v:
                    worst = found
    return worst


def interpolation_bound(waves: Optional[tr.LineWaves]) -> Tuple[float, str, float]:
    """The lines' linear-interpolation bound of a run (module docstring, "Blind spot" (1)): the
    largest dt^2 |w''| / 8 over every wave column and every solve's query at t - delay, with the
    column and the solve time where it occurs ((0, "", nan) without lines)."""
    if waves is None or waves.waves_v.shape[1] == 0 or len(waves.times_s) < 3:
        return 0.0, "", math.nan
    t = waves.times_s
    n = len(t)
    dt = np.diff(t)
    span2 = np.concatenate([[dt[0]], dt]) + np.concatenate([dt, [np.nan]])   # t[i+1] − t[i−1]
    queries = t[1:]
    best = (0.0, "", math.nan)
    for col in range(waves.waves_v.shape[1]):
        w = waves.waves_v[:, col]
        slope = np.diff(w) / dt
        left = np.concatenate([[0.0], slope])        # the rest state holds before t = 0
        right = np.concatenate([slope, [np.nan]])    # nothing after the last sample
        w2 = 2.0 * (right - left) / span2
        q = queries - waves.delays_s[col]
        lo = np.clip(np.searchsorted(t, q, side="right") - 1, 0, n - 1)
        hi = np.minimum(lo + 1, n - 1)
        span = t[hi] - t[lo]
        frac = np.divide(q - t[lo], span, out=np.zeros(q.shape), where=span > 0.0)
        # a query on a sample (within QUERY_TOL of the interval, as tline.multiple_of) reads it exactly
        inside = (frac > tline.QUERY_TOL) & (frac < 1.0 - tline.QUERY_TOL) & (span > 0.0)
        w2max = np.fmax(np.abs(w2[lo]), np.abs(w2[hi]))
        bound = np.where(inside, span * span / 8.0 * np.nan_to_num(w2max), 0.0)
        k = int(np.argmax(bound))
        if bound[k] > best[0]:
            best = (float(bound[k]), waves.columns[col], float(queries[k]))
    return best


# --------------------------------------------------------------------------------- estimates

def estimate_run(circuit: Circuit, step_s: float, stop_s: float, *, record_line_waves: bool = True,
                 seconds_per_step: Optional[float] = None) -> RunEstimate:
    """What one run will cost before it runs: its grid steps and memory (the recorded waveforms
    and times, the sampled sources and solve plan, the line waves when recorded, the line
    histories), and seconds when a measured ``seconds_per_step`` is given."""
    h, stop = float(step_s), float(stop_s)
    steps = int(math.ceil(stop / h - 1e-9))
    jumps = 0
    n_exc = 0
    for e in circuit.elements:
        wave = getattr(e, "wave", None) if not isinstance(e, TableConductance) else e.k
        if wave is not None:
            n_exc += 1
            jumps += len(wave.jumps_s(steps * h, 0.0))
    solves = steps + 2 * tr.BE_SUBSTEPS * jumps            # sub-steps of at most two intervals per jump
    probes = len({p for p in circuit.probes if p != GROUND})
    recorded = probes + sum(1 for e in circuit.elements if isinstance(e, VoltageSource))
    cols = 0
    hist = 0
    for e in circuit.elements:
        if isinstance(e, (TLine, MTL)):
            n_c = 1 if isinstance(e, TLine) else len(e.near_nodes)
            cols += 2 * n_c
    delays = [d for _, d in line_delays(circuit)]
    if delays:
        hist = 2 * (int(math.ceil(max(delays) / h)) + 3) * cols * 8
    mem = 8 * (recorded + 1) * (steps + 1) + solves * (8 + 8 + 1 + 8 * n_exc) + hist
    if record_line_waves:
        mem += 8 * (solves + 1) * (cols + 1)
    secs = None if seconds_per_step is None else steps * float(seconds_per_step)
    return RunEstimate(steps, int(mem), secs)


def first_pair_estimate(circuit: Circuit, start_step_s: float, stop_s: float) -> RunEstimate:
    """The first pair's cost (h0 and h0/2, and the third run when every line delay is a multiple of
    h0), for an estimate before solving (the caller's confirm_large)."""
    h = float(start_step_s)
    stop = _rounded_stop(h, stop_s)
    est = estimate_run(circuit, h, stop) + estimate_run(circuit, h / 2, stop)
    delays = [d for _, d in line_delays(circuit)]
    third = _third_step(h, delays) if delays and all(tline.multiple_of(d, h) for d in delays) else None
    if third is not None:
        est = est + estimate_run(circuit, third[1], stop)
    return est


# -------------------------------------------------------------------------------- acceptance

def accept_transient(circuit: Circuit, start_step_s: float, stop_s: float, *, swing_v: float,
                     waveform_error_pct_of_swing: float = WAVEFORM_ERROR_PCT_OF_SWING,
                     budget: Optional[RunBudget] = None, be_substeps: int = tr.BE_SUBSTEPS,
                     cancel: Optional[Callable[[], bool]] = None,
                     progress: Optional[Callable[[float], None]] = None,
                     peak_probes: Optional[Sequence[str]] = None) -> AcceptedTransient:
    """The transient of ``circuit`` at a step accepted by halving from ``start_step_s`` (module
    docstring): runs to ``stop_s`` rounded up to a multiple of the start step. ``swing_v`` the
    driver's nominal swing; ``budget`` (default :class:`RunBudget`) caps each pair; ``cancel`` and
    ``progress`` go to every run (``progress`` gets a non-decreasing fraction of the work known so
    far, 1.0 at the end). ``peak_probes``: a quiet victim's nodes (among the circuit's probes), whose
    noise peak the step is judged against too. Raises :class:`BudgetExceeded` when even the first
    pair exceeds the budget, ``Cancelled`` when cancelled, and what ``transient.simulate`` raises."""
    h0, swing, pct = _check(start_step_s, stop_s, swing_v, waveform_error_pct_of_swing)
    peaks = _peak_probes(circuit, peak_probes)
    runner = _Runner(circuit, _rounded_stop(h0, stop_s), be_substeps, cancel, progress)
    out = _accept(runner, h0, swing, pct, budget or RunBudget(), first=None, peaks=peaks)
    runner.finish()
    return out


def reuse_transient(circuit: Circuit, accepted: AcceptedTransient, start_step_s: float, stop_s: float, *,
                    swing_v: float, waveform_error_pct_of_swing: float = WAVEFORM_ERROR_PCT_OF_SWING,
                    budget: Optional[RunBudget] = None, be_substeps: int = tr.BE_SUBSTEPS,
                    cancel: Optional[Callable[[], bool]] = None,
                    progress: Optional[Callable[[float], None]] = None,
                    peak_probes: Optional[Sequence[str]] = None) -> AcceptedTransient:
    """Rule D (module docstring): a later corner or sweep point of the run that gave ``accepted``
    (its first corner's acceptance), with its own start step ``start_step_s``: one run at
    min(accepted step, own start step), or the full acceptance when its own start step is below
    the accepted step or its ringing scan fires (declared in its warnings). ``peak_probes``: as for
    :func:`accept_transient`; ``accepted`` must have had them. A reused run's error at the victim is the
    first corner's with its own interpolation bound, judged against its own peak and never halved."""
    h_own, swing, pct = _check(start_step_s, stop_s, swing_v, waveform_error_pct_of_swing)
    peaks = _peak_probes(circuit, peak_probes)
    if peaks and accepted.peak_error_v is None:
        raise ValueError("peak_probes: the accepted run was not judged against a victim's peak")
    budget = budget or RunBudget()
    h_acc = float(accepted.step_s)
    if h_own < h_acc:
        out = accept_transient(circuit, h_own, stop_s, swing_v=swing, waveform_error_pct_of_swing=pct,
                               budget=budget, be_substeps=be_substeps, cancel=cancel, progress=progress,
                               peak_probes=peak_probes)
        return replace(out, warnings=out.warnings + (
            f"rule D: this run's own start step {h_own:.6g} s is below the first corner's accepted step "
            f"{h_acc:.6g} s, so the full acceptance was repeated for it (its error is its own)",))
    runner = _Runner(circuit, _rounded_stop(h_acc, stop_s), be_substeps, cancel, progress)
    est = estimate_run(circuit, h_acc, runner.stop)
    if not budget.allows(est):
        raise BudgetExceeded(f"the run at the accepted step {h_acc:.6g} s exceeds the run budget "
                             f"({est.steps} steps, {est.memory_bytes} bytes)", est)
    res = runner.run(h_acc)
    ring = ringing_scan(res)
    floor_v = RINGING_FLOOR_SHARE * pct / 100.0 * swing
    if ring is not None and ring.amplitude_v >= floor_v:
        out = _accept(runner, h_acc, swing, pct, budget, first=res, peaks=peaks)
        runner.finish()
        return replace(out, warnings=out.warnings + (
            f"rule D: the ringing scan fired at the reused step {h_acc:.6g} s ({ring.node!r} at "
            f"{ring.time_s:.6g} s, {ring.flips} flips), so the full acceptance was repeated for this run",))
    runner.finish()
    bound_v, bound_col, bound_t = interpolation_bound(res.line_waves)
    error_v = max(float(accepted.error_v), bound_v)
    taus = _time_constants_or_nan(circuit)
    tau = taus.tau_min_s
    assumptions = (
        f"rule D: the step {h_acc:.6g} s accepted at the first corner reused (one run, no halving); the "
        f"error is the first corner's estimate ({accepted.error_v:.4g} V, "
        f"{accepted.error_pct_of_swing:.3g} % "
        f"of its swing) with this run's own line-interpolation bound ({bound_v:.4g} V) included",
        _tau_note(tau, h_acc))
    if ring is not None:
        assumptions += (_below_floor_note(ring, floor_v, pct, h_acc),)
    pct_own = 100.0 * error_v / swing
    within = accepted.within_target and pct_own <= pct
    warnings: Tuple[str, ...] = tuple(taus.warnings)
    if not accepted.within_target:
        warnings += (f"waveform error target not reached at the first corner "
                     f"({accepted.error_pct_of_swing:.3g} % "
                     f"of swing against {accepted.target_pct_of_swing:g} %): this reused run carries it",)
    elif not within:
        warnings += (f"waveform error target not reached: this run's estimate {error_v:.4g} V (the first "
                     f"corner's error with this run's line-interpolation bound) is {pct_own:.3g} % of this "
                     f"run's {swing:g} V swing, target {pct:g} %",)
    peak_fields: dict = {}
    if peaks:
        peak = _peak(res, peaks)
        peak_error = max(float(accepted.peak_error_v), bound_v)
        ok = peak_error <= _peak_limit_v(peak[0])
        peak_fields = dict(peak_v=peak[0], peak_probe=peak[1], peak_error_v=peak_error, peak_within_target=ok)
        assumptions += (_peak_note(peak, peak_error, h_acc),)
        if not ok:
            warnings += (_peak_warning(peak, peak_error, h_acc, "a reused run is not halved"),)
    return AcceptedTransient(
        **peak_fields,
        result=res, step_s=h_acc, error_v=error_v, error_pct_of_swing=pct_own,
        within_target=within, halvings=0,
        interpolation_bound_v=bound_v, third_run=None, ringing=ring,
        estimate=RunEstimate(runner.steps_done, est.memory_bytes, runner.seconds), assumptions=assumptions,
        warnings=warnings, difference_v=float(accepted.difference_v), tau_min_s=tau,
        swing_v=swing, target_pct_of_swing=pct, runs=tuple(runner.records), reused=True,
        ringing_floor_v=floor_v)


def _below_floor_note(ring: Ringing, floor_v: float, pct: float, h: float) -> str:
    return (f"ringing below the floor: alternation at {ring.node!r} from {ring.time_s:.6g} s ({ring.flips} "
            f"flips, amplitude {ring.amplitude_v:.3g} V) in the run at h = {h:.6g} s, below the floor "
            f"{floor_v:.3g} V (0.1 of the {pct:g} % target): reported, no halving")


def _check(start_step_s, stop_s, swing_v, pct) -> Tuple[float, float, float]:
    h = float(start_step_s)
    if not (math.isfinite(h) and h > 0):
        raise ValueError(f"start_step_s must be finite and > 0, got {start_step_s!r}")
    stop = float(stop_s)
    if not (math.isfinite(stop) and stop >= h):
        raise ValueError(f"stop_s must be finite and >= the start step, got {stop_s!r}")
    swing = float(swing_v)
    if not (math.isfinite(swing) and swing > 0):
        raise ValueError(f"swing_v must be finite and > 0, got {swing_v!r}")
    p = float(pct)
    if not (math.isfinite(p) and p > 0):
        raise ValueError(f"waveform_error_pct_of_swing must be finite and > 0, got {pct!r}")
    return h, swing, p


def _rounded_stop(h: float, stop_s: float) -> float:
    return int(math.ceil(float(stop_s) / h - 1e-9)) * h


def _third_step(h: float, delays: Sequence[float]) -> Optional[Tuple[int, float]]:
    for k in range(1, THIRD_RUN_DIVISIONS):
        hp = h * (1.0 - k / THIRD_RUN_DIVISIONS)
        if not any(tline.multiple_of(d, hp) for d in delays):
            return k, hp
    return None


class _Runner:
    """The runs of one acceptance: the same circuit and end, cancel and progress shared, each run
    recorded (step, grid steps, seconds)."""

    def __init__(self, circuit, stop_s, be_substeps, cancel, progress):
        self.circuit, self.stop = circuit, float(stop_s)
        self.be_substeps, self.cancel, self.progress = be_substeps, cancel, progress
        self.records: List[RunRecord] = []
        self.steps_done = 0
        self.seconds = 0.0
        self._shown = 0.0

    def steps(self, h: float) -> int:
        return int(math.ceil(self.stop / h - 1e-9))

    def run(self, h: float, pending_steps: int = 0) -> tr.TransientResult:
        if self.cancel is not None and self.cancel():
            raise Cancelled("transient cancelled between runs")
        n = self.steps(h)
        total = self.steps_done + n + pending_steps
        done = self.steps_done

        def report(f: float) -> None:
            self._shown = max(self._shown, min(1.0, (done + f * n) / total))
            self.progress(self._shown)

        t0 = time.perf_counter()
        res = tr.simulate(self.circuit, step_s=h, stop_s=self.stop, be_substeps=self.be_substeps,
                          cancel=self.cancel, progress=report if self.progress is not None else None,
                          record_line_waves=True)
        dt = time.perf_counter() - t0
        self.records.append(RunRecord(h, len(res.times_s) - 1, dt))
        self.steps_done += len(res.times_s) - 1
        self.seconds += dt
        return res

    def finish(self) -> None:
        if self.progress is not None:
            self._shown = 1.0
            self.progress(1.0)


def _peak_probes(circuit: Circuit, probes: Optional[Sequence[str]]) -> Tuple[str, ...]:
    if probes is None:
        return ()
    out = (probes,) if isinstance(probes, str) else tuple(probes)
    missing = [p for p in out if p not in circuit.probes]
    if not out or missing:
        raise ValueError(f"peak_probes must name probes of the circuit, got {probes!r}")
    return out


def _peak(res: tr.TransientResult, probes: Sequence[str]) -> Tuple[float, str, float]:
    """The largest |v(t) − v(0)| over ``probes``, with its probe and time."""
    best = (-1.0, "", math.nan)
    for p in probes:
        d = np.abs(res.node_voltages_v[p] - res.node_voltages_v[p][0])
        k = int(np.argmax(d))
        if d[k] > best[0]:
            best = (float(d[k]), p, float(res.times_s[k]))
    return best


def _peak_limit_v(peak_v: float) -> float:
    return max(PEAK_ERROR_SHARE * peak_v, PEAK_ERROR_FLOOR_V)


def _peak_note(peak, error_v: float, h: float) -> str:
    return (f"victim's peak: {peak[0]:.4g} V from rest at {peak[1]!r} (t = {peak[2]:.6g} s); the step's "
            f"error there at h = {h:.6g} s is {error_v:.4g} V (the larger of the runs' differences "
            f"at the victim's probes and the lines' interpolation bound), to be added to the noise")


def _peak_warning(peak, error_v: float, h: float, why: str) -> str:
    return (f"step error against the victim's peak not reached: {error_v:.4g} V at h = {h:.6g} s, above "
            f"{100 * PEAK_ERROR_SHARE:g} % of the {peak[0]:.4g} V peak and {PEAK_ERROR_FLOOR_V:g} V ({why})")


def _difference(a: tr.TransientResult, b: tr.TransientResult, every_a: int, every_b: int,
                probes: Sequence[str] = ()) -> Tuple[float, str, float]:
    """The largest |a − b| over every probe (or ``probes``) at the common instants: a's samples every
    ``every_a`` and b's every ``every_b`` (the same times), with the probe and time."""
    n = min((len(a.times_s) - 1) // every_a, (len(b.times_s) - 1) // every_b) + 1
    best = (0.0, "", math.nan)
    for p, va in a.node_voltages_v.items():
        if probes and p not in probes:
            continue
        d = np.abs(va[: n * every_a: every_a][:n] - b.node_voltages_v[p][: n * every_b: every_b][:n])
        if d.size:
            k = int(np.argmax(d))
            if d[k] > best[0]:
                best = (float(d[k]), p, float(a.times_s[k * every_a]))
    return best


def _accept(runner: _Runner, h0: float, swing: float, pct: float, budget: RunBudget,
            first: Optional[tr.TransientResult], peaks: Tuple[str, ...] = ()) -> AcceptedTransient:
    circuit = runner.circuit
    taus = _time_constants_or_nan(circuit)
    delays = [d for _, d in line_delays(circuit)]
    target_v = pct / 100.0 * swing
    floor_v = RINGING_FLOOR_SHARE * target_v

    def blind(h: float) -> bool:
        return bool(delays) and all(tline.multiple_of(d, h) for d in delays)

    def pair_estimate(h: float) -> RunEstimate:
        est = estimate_run(circuit, h, runner.stop) + estimate_run(circuit, h / 2, runner.stop)
        third = _third_step(h, delays) if blind(h) else None
        if third is not None:
            est = est + estimate_run(circuit, third[1], runner.stop)
        return est

    h = h0
    est = pair_estimate(h)
    if not budget.allows(est):
        raise BudgetExceeded(f"the first pair of runs (h = {h:.6g} s and h/2) exceeds the run budget: "
                             f"{est.steps} steps (budget {budget.max_steps}), {est.memory_bytes} bytes "
                             f"(budget {budget.memory_limit_bytes()})", est)
    peak_mem = est.memory_bytes
    coarse = first if first is not None else runner.run(h, pending_steps=runner.steps(h / 2))
    halvings = 0
    ring_extra = False
    peak: Tuple[float, str, float] = (math.nan, "", math.nan)
    peak_errors: List[float] = []              # the victim's step error at each step inside the target
    warnings: List[str] = list(taus.warnings)
    assumptions: List[str] = []
    while True:
        fine = runner.run(h / 2)
        diff_v, diff_p, diff_t = _difference(coarse, fine, 1, 2)
        bound_v, bound_col, bound_t = interpolation_bound(coarse.line_waves)
        estimate_v = max(diff_v, bound_v)
        third = None
        if peaks:
            peak = _peak(fine, peaks)
            peak_error = max(_difference(coarse, fine, 1, 2, peaks)[0], bound_v)
        if estimate_v <= target_v and blind(h):
            kh = _third_step(h, delays)
            if kh is None:
                warnings.append(f"every line delay is a multiple of h = {h:.6g} s and of every h (1 - k/16), "
                                f"k = 1..15: no third run could avoid it (blind-spot check not made)")
            else:
                k, hp = kh
                m_ = THIRD_RUN_DIVISIONS - k
                g16, g8 = math.gcd(m_, THIRD_RUN_DIVISIONS), math.gcd(m_, THIRD_RUN_DIVISIONS // 2)
                extra = runner.run(hp)
                d_h = _difference(coarse, extra, m_ // g16, THIRD_RUN_DIVISIONS // g16)
                d_h2 = _difference(fine, extra, m_ // g8, (THIRD_RUN_DIVISIONS // 2) // g8)
                d3 = max(d_h[0], d_h2[0])
                third = ThirdRun(hp, k, d3, (m_ // g16) * h)
                if peaks:
                    peak_error = max(
                        peak_error,
                        _difference(coarse, extra, m_ // g16, THIRD_RUN_DIVISIONS // g16, peaks)[0],
                        _difference(fine, extra, m_ // g8, (THIRD_RUN_DIVISIONS // 2) // g8, peaks)[0])
                estimate_v = max(estimate_v, d3)
        if estimate_v <= target_v:
            ring = ringing_scan(coarse)
            nxt = pair_estimate(h / 2)
            if ring is not None and ring.amplitude_v >= floor_v and not ring_extra and budget.allows(nxt):
                ring_extra = True
                assumptions.append(f"ringing found at h = {h:.6g} s ({ring.node!r} at {ring.time_s:.6g} s, "
                                   f"{ring.flips} flips, {ring.amplitude_v:.3g} V): one more halving")
                peak_mem = max(peak_mem, nxt.memory_bytes)
                coarse, h, halvings = fine, h / 2, halvings + 1
                continue
            if peaks:
                peak_errors.append(peak_error)
                if peak_error > _peak_limit_v(peak[0]):
                    if len(peak_errors) > 2 and peak_error > PEAK_MIN_GAIN * peak_errors[-3]:
                        warnings.append(_peak_warning(peak, peak_error, h, "two halvings took less than a "
                                                      "tenth off it"))
                    elif not budget.allows(nxt):
                        warnings.append(_peak_warning(peak, peak_error, h, "the next pair would exceed the "
                                                      f"run budget: {nxt.steps} steps"))
                    else:
                        peak_mem = max(peak_mem, nxt.memory_bytes)
                        coarse, h, halvings = fine, h / 2, halvings + 1
                        continue
            within = True
            break
        nxt = pair_estimate(h / 2)
        if not budget.allows(nxt):
            within = False
            ring = ringing_scan(coarse)
            warnings.append(
                f"waveform error target not reached: the estimate at the last step h = {h:.6g} s is "
                f"{estimate_v:.4g} V ({100 * estimate_v / swing:.3g} % of the {swing:g} V swing, target "
                f"{pct:g} %); "
                f"the next pair (h/2, h/4) would exceed the run budget ({nxt.steps} steps, "
                f"{nxt.memory_bytes} bytes)")
            break
        peak_mem = max(peak_mem, nxt.memory_bytes)
        coarse, h, halvings = fine, h / 2, halvings + 1
    if ring is not None and ring.amplitude_v < floor_v:
        assumptions.append(_below_floor_note(ring, floor_v, pct, h))
    elif ring is not None:
        warnings.append(f"ringing: sustained alternation at {ring.node!r} from {ring.time_s:.6g} s "
                        f"({ring.flips} consecutive sign flips of the step-to-step change, amplitude "
                        f"{ring.amplitude_v:.3g} V) in the accepted run at h = {h:.6g} s"
                        + (", still there after one more halving" if ring_extra else
                           ", no budget for another halving" if within else ""))
    tau = taus.tau_min_s
    assumptions = [
        f"timestep: start h0 = {h0:.6g} s, accepted h = {h:.6g} s after {halvings} halving(s); the h and h/2 "
        f"runs compared at every sample of the h run over every probe (run end {runner.stop:.6g} s, the "
        f"requested end rounded up to a multiple of h0)",
        f"error estimate {estimate_v:.4g} V = {100 * estimate_v / swing:.3g} % of the {swing:g} V swing "
        f"(target {pct:g} %): the larger of the h vs h/2 difference ({diff_v:.4g} V, at {diff_p!r} "
        f"t = {diff_t:.6g} s) and "
        f"the lines' linear-interpolation bound dt^2 |w''| / 8 from the recorded waves ({bound_v:.4g} V"
        + (f", {bound_col} at t = {bound_t:.6g} s" if bound_col else "") + ")"
        + (f" and the third run's difference ({third.difference_v:.4g} V)" if third is not None else ""),
        _tau_note(tau, h),
    ] + assumptions
    if third is not None:
        assumptions.append(
            f"blind spot: every line delay is a multiple of h, so a third run at h' = h (1 - {third.k}/16) = "
            f"{third.step_s:.6g} s (no delay a multiple of it) was compared with the h and h/2 runs at their "
            f"common instants (every {third.common_every_s:.6g} s with the h run): largest difference "
            f"{third.difference_v:.4g} V")
    assumptions += list(taus.assumptions)
    peak_fields: dict = {}
    if peaks:
        peak = _peak(coarse, peaks)
        assumptions.append(_peak_note(peak, peak_error, h))
        peak_fields = dict(peak_v=peak[0], peak_probe=peak[1], peak_error_v=peak_error,
                           peak_within_target=peak_error <= _peak_limit_v(peak[0]))
    return AcceptedTransient(
        **peak_fields,
        result=coarse, step_s=h, error_v=estimate_v, error_pct_of_swing=100.0 * estimate_v / swing,
        within_target=within, halvings=halvings, interpolation_bound_v=bound_v, third_run=third, ringing=ring,
        estimate=RunEstimate(runner.steps_done, peak_mem, runner.seconds), assumptions=tuple(assumptions),
        warnings=tuple(warnings), difference_v=diff_v, tau_min_s=tau, swing_v=swing, target_pct_of_swing=pct,
        runs=tuple(runner.records), reused=False, ringing_floor_v=floor_v)


__all__ = [
    "AcceptedTransient", "BudgetExceeded", "Ringing", "RunBudget", "RunEstimate", "RunRecord", "StartStep",
    "ThirdRun", "TimeConstants", "accept_transient", "arrival_delays", "estimate_run",
    "first_pair_estimate",
    "ibis_rise_0_100_s", "ibis_swing_v", "interpolation_bound", "line_delays", "reuse_transient",
    "ringing_scan", "rise_0_100_s", "shortest_rise_0_100_s", "start_step", "time_constants",
]

