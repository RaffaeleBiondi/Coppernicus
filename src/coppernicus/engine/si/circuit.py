"""Backend-neutral circuit IR for the signal-integrity transient (spec D1; A1 ``circuit.py``).

A :class:`Circuit` is a list of named nodes (``"0"`` is ground; it always exists and need not be
listed), a list of named elements and the nodes to record (probes). Everything here is a plain
dataclass that knows nothing about how a circuit is solved: the native engine
(:mod:`coppernicus.engine.si.transient`) and the SPICE exporter of a later task read the same IR,
which keeps the choice of backend reversible (D1).

Elements in this module: :class:`Resistor`, :class:`Capacitor`, :class:`Inductor`,
:class:`CoupledInductors` (n inductors with one inductance matrix), :class:`VoltageSource`,
:class:`CurrentSource`, :class:`TLine` (a lossless line referenced to ground, simulated by ``tline.py``),
:class:`MTL` (a lossless multiconductor line over ground, simulated by modal decomposition in ``mtl.py``),
:class:`TableConductance` (a piecewise-linear I(V) table, optionally scaled by k(t), linearly
extrapolated outside its points; solved by Newton–Raphson in ``transient.py``).
Sign conventions are SPICE's: an element's current
flows from its first terminal through the element to its second one (``a`` → ``b``, or ``p`` → ``n``
for sources); a voltage source fixes v(p) − v(n); a current source drives its current from ``p``
through the source to ``n``, i.e. into node ``n``. Optional initial conditions (``v0_v`` of a
capacitor = v(a) − v(b) at t = 0, ``i0_a`` of an inductor, a → b) are used as given by the engine
(UIC-like); without them the engine starts from the DC operating point at t = 0.

Source waveforms (:class:`Dc`, :class:`Step`, :class:`Pulse`, :class:`Pwl`) follow the PULSE and PWL
definitions of SPICE's independent sources (ngspice User's Manual, "Independent Sources for Voltage
or Current"), with one stated choice for ideal (zero-time) jumps: a waveform is LEFT-continuous at
a jump, i.e. at the jump time it still has the value before the jump (a :class:`Step` with
``rise_s = 0`` has the value ``level0`` at ``t0_s`` and ``level1`` after it). The engine's operating
point at t = 0 therefore sees the value before a jump at t = 0. Waveform levels are in the unit of
the source that uses them (V for :class:`VoltageSource`, A for :class:`CurrentSource`; their names
carry no unit because the shape is shared, a recorded exception to the units-in-names rule);
times are in s. Each waveform gives its values at given times (``at``) and its value jumps
(``jumps_s``: ideal steps and edges, a PWL's two points at one time), where the engine damps with
backward-Euler steps; slope changes (ramp corners, PWL points) are not jumps.

Element protocol (how later tasks add element types, e.g. ``TLine`` in 0.1b): an element is any
object with ``name`` (unique in the circuit), ``terminals()`` (node names), ``dc_edges()`` (node
pairs joined by a DC path through the element: a resistor, an inductor, a voltage source, a lossless
line's conductor (each conductor of an MTL), a table conductance; none for a capacitor or an ideal
current source, both open at DC) and
``problems()`` (a list of value errors, empty when valid). The engine maps each element type to its
own implementation through a registry (see ``transient.py``); nothing here stamps matrices.

Validation on build (:class:`Circuit.__post_init__`): unknown nodes, elements with both terminals on
one node, non-positive or non-finite values, invalid waveforms, duplicate names, unknown probes,
and nodes with no DC path to ground through resistors, inductors, voltage sources, lines or
table conductances raise one
:class:`CircuitError` naming every offending element or node. An ideal current source is not a DC
path (infinite internal resistance): a node held only by current sources and capacitors has no
DC solution.
"""

from __future__ import annotations

import math
import numbers
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple, Union

import numpy as np

GROUND = "0"


class CircuitError(ValueError):
    """An invalid circuit, or one the engine cannot start: the message names the element or node."""


def _finite(x) -> bool:
    """A finite real number (int, float or a NumPy scalar); not a bool, not a numeric string."""
    return isinstance(x, numbers.Real) and not isinstance(x, bool) and math.isfinite(x)


def _positive(value, field: str) -> List[str]:
    if not _finite(value) or float(value) <= 0.0:
        return [f"{field} must be a finite value > 0, got {value!r}"]
    return []


def _nonnegative(value, field: str) -> List[str]:
    if not _finite(value) or float(value) < 0.0:
        return [f"{field} must be a finite value >= 0, got {value!r}"]
    return []


def _finite_field(value, field: str) -> List[str]:
    return [] if _finite(value) else [f"{field} must be finite, got {value!r}"]


# ------------------------------------------------------------------------------------- waveforms
#
# Levels (``level``, ``level0``/``level1``, ``level1``/``level2``, ``levels``) are in the unit of the
# source that uses the waveform: V for a VoltageSource, A for a CurrentSource. Their names carry no
# unit because one shape serves both (a recorded exception to the units-in-names rule).

@dataclass(frozen=True)
class Dc:
    """A constant ``level`` (V for a voltage source, A for a current source)."""

    level: float

    def at(self, t_s) -> np.ndarray:
        return np.full(np.shape(t_s), float(self.level))

    def jumps_s(self, stop_s: float, start_s: float = 0.0) -> List[float]:
        return []

    def problems(self) -> List[str]:
        return _finite_field(self.level, "level")


@dataclass(frozen=True)
class Step:
    """``level0`` until ``t0_s``, then a linear ramp to ``level1`` over ``rise_s`` (the 0–100 % rise
    time), then ``level1``. ``rise_s = 0`` is an ideal step, a value jump, left-continuous (the value
    at ``t0_s`` is ``level0``). Levels in V for a voltage source, A for a current source."""

    level0: float
    level1: float
    t0_s: float = 0.0
    rise_s: float = 0.0

    def at(self, t_s) -> np.ndarray:
        t = np.asarray(t_s, dtype=float)
        out = np.full(t.shape, float(self.level0))
        if self.rise_s > 0.0:
            ramp = (t > self.t0_s) & (t < self.t0_s + self.rise_s)
            out[ramp] = self.level0 + (self.level1 - self.level0) * (t[ramp] - self.t0_s) / self.rise_s
            out[t >= self.t0_s + self.rise_s] = self.level1
        else:
            out[t > self.t0_s] = self.level1
        return out

    def jumps_s(self, stop_s: float, start_s: float = 0.0) -> List[float]:
        jump = self.rise_s == 0.0 and self.level0 != self.level1
        return _in_run([self.t0_s] if jump else [], stop_s, start_s)

    def problems(self) -> List[str]:
        return (_finite_field(self.level0, "level0") + _finite_field(self.level1, "level1")
                + _finite_field(self.t0_s, "t0_s") + _nonnegative(self.rise_s, "rise_s"))


@dataclass(frozen=True)
class Pulse:
    """SPICE PULSE: ``level1`` until ``delay_s``; then per period a linear rise to ``level2`` over
    ``rise_s``, ``level2`` for ``width_s``, a linear fall to ``level1`` over ``fall_s``, ``level1``
    until the period ends. ``period_s`` None = a single pulse. A zero rise or fall time is a value
    jump, left-continuous. Levels in V for a voltage source, A for a current source."""

    level1: float
    level2: float
    delay_s: float
    rise_s: float
    fall_s: float
    width_s: float
    period_s: Optional[float] = None

    def _start(self, k: np.ndarray) -> np.ndarray:
        """Start time of period ``k`` (a float array of whole numbers)."""
        if self.period_s is None:
            return np.full(np.shape(k), float(self.delay_s))
        return self.delay_s + self.period_s * k

    def _edges(self, starts: np.ndarray):
        """The four edge times of the pulses starting at ``starts``: the ONE float computation that
        :meth:`at` and :meth:`jumps_s` share, so a listed jump is exactly where :meth:`at` switches."""
        r, w, f = self.rise_s, self.width_s, self.fall_s
        return starts, starts + r, starts + (r + w), starts + (r + w + f)

    def at(self, t_s) -> np.ndarray:
        t = np.asarray(t_s, dtype=float)
        flat = t.ravel()
        if self.period_s is None:
            k = np.zeros(flat.shape)
        else:                                      # the period holding t: start(k) < t <= start(k+1)
            k = np.floor((flat - self.delay_s) / self.period_s)
            k = np.where(flat <= self._start(k), k - 1, k)
            k = np.where(flat > self._start(k + 1), k + 1, k)
        e0, e1, e2, e3 = self._edges(self._start(k))
        lo, hi = float(self.level1), float(self.level2)
        out = np.full(flat.shape, lo)
        on = (k >= 0) & (flat > e0)
        if self.rise_s > 0:
            m = on & (flat < e1)
            out[m] = lo + (hi - lo) * (flat[m] - e0[m]) / self.rise_s
        out[on & (flat >= e1) & (flat <= e2)] = hi
        if self.fall_s > 0:
            m = on & (flat > e2) & (flat < e3)
            out[m] = hi + (lo - hi) * (flat[m] - e2[m]) / self.fall_s
        return out.reshape(t.shape)

    def jumps_s(self, stop_s: float, start_s: float = 0.0) -> List[float]:
        if self.level1 == self.level2 or (self.rise_s > 0 and self.fall_s > 0):
            return []
        if self.period_s is None:
            k = np.zeros(1)
        else:
            k = np.arange(max(0, int(math.ceil((stop_s - self.delay_s) / self.period_s)) + 1), dtype=float)
        e0, _, e2, _ = self._edges(self._start(k))
        times = (e0.tolist() if self.rise_s == 0 else []) + (e2.tolist() if self.fall_s == 0 else [])
        return _in_run(times, stop_s, start_s)

    def problems(self) -> List[str]:
        out = (_finite_field(self.level1, "level1") + _finite_field(self.level2, "level2")
               + _finite_field(self.delay_s, "delay_s") + _nonnegative(self.rise_s, "rise_s")
               + _nonnegative(self.fall_s, "fall_s") + _nonnegative(self.width_s, "width_s"))
        if self.period_s is not None:
            out += _positive(self.period_s, "period_s")
            if not out and self.period_s < self.rise_s + self.width_s + self.fall_s:
                out.append(f"period_s {self.period_s!r} is shorter than rise_s + width_s + fall_s")
        return out


@dataclass(frozen=True)
class Pwl:
    """Piecewise-linear through (``times_s[k]``, ``levels[k]``): ``levels[0]`` before the first
    point, ``levels[-1]`` after the last. Times non-decreasing; two points at the same time are a
    value jump, left-continuous (the first of the two holds at that time); three are refused.
    Levels in V for a voltage source, A for a current source."""

    times_s: Tuple[float, ...]
    levels: Tuple[float, ...]

    def __post_init__(self):
        object.__setattr__(self, "times_s", tuple(self.times_s))
        object.__setattr__(self, "levels", tuple(self.levels))

    def at(self, t_s) -> np.ndarray:
        t = np.asarray(t_s, dtype=float)
        flat = t.ravel()
        ts, ls = np.array(self.times_s, dtype=float), np.array(self.levels, dtype=float)
        idx = np.searchsorted(ts, flat, side="left")       # first point at or after t
        out = np.empty(flat.shape)
        lo, hi = idx == 0, idx == len(ts)
        out[lo], out[hi] = ls[0], ls[-1]
        mid = ~(lo | hi)
        i = idx[mid]                                        # ts[i-1] < t <= ts[i], so ts[i-1] < ts[i]
        out[mid] = ls[i - 1] + (ls[i] - ls[i - 1]) * (flat[mid] - ts[i - 1]) / (ts[i] - ts[i - 1])
        return out.reshape(t.shape)

    def jumps_s(self, stop_s: float, start_s: float = 0.0) -> List[float]:
        ts, ls = self.times_s, self.levels
        return _in_run([ts[k] for k in range(len(ts) - 1) if ts[k] == ts[k + 1] and ls[k] != ls[k + 1]],
                       stop_s, start_s)

    def problems(self) -> List[str]:
        ts, ls = self.times_s, self.levels
        if len(ts) != len(ls) or len(ts) < 2:
            return [f"needs at least 2 points and as many levels as times (got {len(ts)} times, "
                    f"{len(ls)} levels)"]
        if not all(_finite(x) for x in ts + ls):
            return ["times_s and levels must be finite"]
        if any(b < a for a, b in zip(ts, ts[1:])):
            return ["times_s must be non-decreasing"]
        if any(a == c for a, c in zip(ts, ts[2:])):
            return ["times_s has three points at the same time (a jump takes exactly two)"]
        return []


Waveform = Union[Dc, Step, Pulse, Pwl]


def _in_run(times: Iterable[float], stop_s: float, start_s: float = 0.0) -> List[float]:
    """The times in [start_s, stop_s), sorted, without repeats (``start_s`` slightly below 0 lets the
    engine take a jump that rounds just below t = 0 at t = 0)."""
    return sorted({float(t) for t in times if start_s <= t < stop_s})


def _as_waveform(wave) -> Waveform:
    if isinstance(wave, (Dc, Step, Pulse, Pwl)):
        return wave
    if isinstance(wave, (int, float)) and not isinstance(wave, bool):
        return Dc(float(wave))
    raise TypeError(f"a source waveform must be Dc, Step, Pulse, Pwl or a number, got {wave!r}")


# -------------------------------------------------------------------------------------- elements

@dataclass(frozen=True)
class Resistor:
    name: str
    a: str
    b: str
    r_ohm: float

    def terminals(self) -> Tuple[str, ...]:
        return (self.a, self.b)

    def dc_edges(self) -> Tuple[Tuple[str, str], ...]:
        return ((self.a, self.b),)

    def problems(self) -> List[str]:
        return _positive(self.r_ohm, "r_ohm")


@dataclass(frozen=True)
class Capacitor:
    """``v0_v``: initial voltage v(a) − v(b) at t = 0, used as given; None = from the DC point."""

    name: str
    a: str
    b: str
    c_f: float
    v0_v: Optional[float] = None

    def terminals(self) -> Tuple[str, ...]:
        return (self.a, self.b)

    def dc_edges(self) -> Tuple[Tuple[str, str], ...]:
        return ()

    def problems(self) -> List[str]:
        out = _positive(self.c_f, "c_f")
        if self.v0_v is not None:
            out += _finite_field(self.v0_v, "v0_v")
        return out


@dataclass(frozen=True)
class Inductor:
    """``i0_a``: initial current a → b at t = 0, used as given; None = from the DC point."""

    name: str
    a: str
    b: str
    l_h: float
    i0_a: Optional[float] = None

    def terminals(self) -> Tuple[str, ...]:
        return (self.a, self.b)

    def dc_edges(self) -> Tuple[Tuple[str, str], ...]:
        return ((self.a, self.b),)

    def problems(self) -> List[str]:
        out = _positive(self.l_h, "l_h")
        if self.i0_a is not None:
            out += _finite_field(self.i0_a, "i0_a")
        return out


@dataclass(frozen=True)
class CoupledInductors:
    """n inductors with mutual inductance: branch k runs from ``near_nodes[k]`` to ``far_nodes[k]`` and
    v(near k) - v(far k) = sum over j of ``l_h``[k][j] di_j/dt, i_j flowing near to far. ``l_h`` (H): the
    n x n matrix, symmetric within :data:`MTL_SYMMETRY_REL_TOL` (used as (M + M^T)/2) and positive
    definite. Starts from the DC point, where each branch is a short."""

    name: str
    near_nodes: Tuple[str, ...]
    far_nodes: Tuple[str, ...]
    l_h: Tuple[Tuple[float, ...], ...]

    def __post_init__(self):
        object.__setattr__(self, "near_nodes", tuple(self.near_nodes))
        object.__setattr__(self, "far_nodes", tuple(self.far_nodes))
        a = _square_matrix(self.l_h)
        if a is not None:                     # otherwise kept as given: problems() reports it
            object.__setattr__(self, "l_h", tuple(tuple(float(x) for x in row) for row in a))

    def terminals(self) -> Tuple[str, ...]:
        return self.near_nodes + self.far_nodes

    def dc_edges(self) -> Tuple[Tuple[str, str], ...]:
        return tuple(zip(self.near_nodes, self.far_nodes))

    def problems(self) -> List[str]:
        n = len(self.near_nodes)
        if n == 0 or len(self.far_nodes) != n:
            return [f"needs one near and one far node per branch (at least one), got {n} near nodes and "
                    f"{len(self.far_nodes)} far nodes"]
        out = [f"branch {k + 1} has both ends on node {a!r}"
               for k, (a, b) in enumerate(zip(self.near_nodes, self.far_nodes)) if a == b and n > 1]
        a = _square_matrix(self.l_h)
        if a is None or a.shape != (n, n) or not np.all(np.isfinite(a)):
            return out + [f"l_h must be a finite {n} x {n} matrix"]
        if float(np.max(np.abs(a - a.T))) > MTL_SYMMETRY_REL_TOL * float(np.max(np.abs(a))):
            out.append("l_h is not symmetric")
        elif np.linalg.eigvalsh(0.5 * (a + a.T))[0] <= 0.0:
            out.append("l_h is not positive definite")
        return out


@dataclass(frozen=True)
class VoltageSource:
    """v(p) − v(n) = wave(t): the waveform's levels are in V. A number is a :class:`Dc` level."""

    name: str
    p: str
    n: str
    wave: Waveform

    def __post_init__(self):
        object.__setattr__(self, "wave", _as_waveform(self.wave))

    def terminals(self) -> Tuple[str, ...]:
        return (self.p, self.n)

    def dc_edges(self) -> Tuple[Tuple[str, str], ...]:
        return ((self.p, self.n),)

    def problems(self) -> List[str]:
        return self.wave.problems()


@dataclass(frozen=True)
class CurrentSource:
    """The current wave(t), flowing from ``p`` through the source to ``n`` (into node ``n``): the
    waveform's levels are in A. A number is a :class:`Dc` level."""

    name: str
    p: str
    n: str
    wave: Waveform

    def __post_init__(self):
        object.__setattr__(self, "wave", _as_waveform(self.wave))

    def terminals(self) -> Tuple[str, ...]:
        return (self.p, self.n)

    def dc_edges(self) -> Tuple[Tuple[str, str], ...]:
        return ()

    def problems(self) -> List[str]:
        return self.wave.problems()


@dataclass(frozen=True)
class TLine:
    """A lossless, dispersionless two-conductor transmission line between ``p1`` and ``p2``, its
    reference conductor being ground (node ``"0"``): characteristic impedance ``z0_ohm`` (Ω) and
    one-way delay ``delay_s`` (s), both finite and > 0. Either end may be ground (a line shorted at
    that end). At DC the line is its signal conductor, a short between ``p1`` and ``p2`` (no shunt
    path to ground: the line is lossless with no conductance G), so it is a DC path for the
    floating-node check. Simulated by Branin's method of characteristics in
    :mod:`coppernicus.engine.si.tline` (registered with the engine when ``transient`` is imported),
    which needs ``delay_s`` >= the step h; the IR builder (``build.py``) merges or drops short sections
    and the start step is at most the shortest line kept (rule B)."""

    name: str
    p1: str
    p2: str
    z0_ohm: float
    delay_s: float

    def terminals(self) -> Tuple[str, ...]:
        return (self.p1, self.p2)

    def dc_edges(self) -> Tuple[Tuple[str, str], ...]:
        return ((self.p1, self.p2),)

    def problems(self) -> List[str]:
        return _positive(self.z0_ohm, "z0_ohm") + _positive(self.delay_s, "delay_s")


#: An MTL's L and C are used as (M + Mᵀ)/2 when |M − Mᵀ| <= this × their largest entry, refused above
MTL_SYMMETRY_REL_TOL = 1e-9


def _square_matrix(value) -> Optional[np.ndarray]:
    """``value`` as a float array, or None when it is not a rectangular array of real numbers."""
    try:
        a = np.array(value, dtype=float)
    except (TypeError, ValueError):
        return None
    return a if a.ndim == 2 else None


def mtl_matrix_problems(l_h_per_m, c_f_per_m, n: int) -> List[str]:
    """What is wrong with the per-unit-length matrices of an n-conductor line (empty when valid): each
    n × n, finite and symmetric within :data:`MTL_SYMMETRY_REL_TOL` of its largest entry; C positive
    definite; L positive definite, which is what makes every modal velocity real and positive (the
    squared inverse velocities are the eigenvalues of L·C, those of the symmetric C^½·L·C^½, which by
    Sylvester's law of inertia has as many eigenvalues <= 0 as L). Shared by :class:`MTL` and the
    modal decomposition of ``mtl.py``."""
    out: List[str] = []
    mats = {}
    for field_name, value in (("l_h_per_m", l_h_per_m), ("c_f_per_m", c_f_per_m)):
        a = _square_matrix(value)
        if a is None or a.shape != (n, n):
            shape = "not a matrix of numbers" if a is None else f"shape {a.shape}"
            out.append(f"{field_name} must be {n} x {n} (one row and column per conductor), got {shape}")
            continue
        if not np.all(np.isfinite(a)):
            out.append(f"{field_name} must be finite")
            continue
        scale = float(np.max(np.abs(a)))
        asym = float(np.max(np.abs(a - a.T)))
        if asym > MTL_SYMMETRY_REL_TOL * scale:
            out.append(f"{field_name} is not symmetric: max |M - M^T| is {asym / scale:.3g} of its largest "
                       f"entry (more than {MTL_SYMMETRY_REL_TOL:g}); symmetrise it before use, e.g. "
                       f"(M + M^T)/2, and say so")
            continue
        mats[field_name] = 0.5 * (a + a.T)
    if "c_f_per_m" in mats:
        w = np.linalg.eigvalsh(mats["c_f_per_m"])
        if w[0] <= 0.0:
            out.append(f"c_f_per_m is not positive definite (smallest eigenvalue {w[0]:.6g} F/m)")
        elif "l_h_per_m" in mats:
            wl = np.linalg.eigvalsh(mats["l_h_per_m"])
            if wl[0] <= 0.0:
                out.append(f"l_h_per_m is not positive definite (smallest eigenvalue {wl[0]:.6g} H/m), so "
                           f"not every modal velocity is real and positive (L·C has {int(np.sum(wl <= 0))} "
                           f"eigenvalue(s) <= 0)")
    return out


@dataclass(frozen=True)
class MTL:
    """A lossless, dispersionless multiconductor transmission line of n signal conductors over a
    reference conductor, ground (node ``"0"``): conductor k runs from ``near_nodes[k]`` to
    ``far_nodes[k]`` (either end may be ground). ``l_h_per_m`` and ``c_f_per_m`` are its n × n
    per-unit-length inductance (H/m) and Maxwell capacitance (F/m) matrices, ``length_m`` its length
    (m). Matrices are stored as tuples of rows (any n × n array is accepted) and must be symmetric
    within :data:`MTL_SYMMETRY_REL_TOL` (used as (M + Mᵀ)/2: a FEM extraction must be symmetrised by
    its caller), with C and L positive definite (every modal velocity real and positive); see
    :func:`mtl_matrix_problems`. At DC each conductor is a short between its two ends (no shunt path:
    lossless, no G), a DC path for the floating-node check. Simulated by modal decomposition and one
    Branin method of characteristics per mode in :mod:`coppernicus.engine.si.mtl` (registered with the
    engine when ``transient`` is imported), which needs every modal delay >= the step h. n = 1 is a
    :class:`TLine` with Z0 = √(L/C) and delay length·√(L·C)."""

    name: str
    near_nodes: Tuple[str, ...]
    far_nodes: Tuple[str, ...]
    l_h_per_m: Tuple[Tuple[float, ...], ...]
    c_f_per_m: Tuple[Tuple[float, ...], ...]
    length_m: float

    def __post_init__(self):
        for field_name in ("near_nodes", "far_nodes"):
            value = getattr(self, field_name)
            if isinstance(value, str):
                raise TypeError(f"MTL {self.name!r}: {field_name} must be a sequence of node names, one per "
                                f"conductor, got the string {value!r}")
            object.__setattr__(self, field_name, tuple(value))
        for field_name in ("l_h_per_m", "c_f_per_m"):
            a = _square_matrix(getattr(self, field_name))
            if a is not None:                 # otherwise kept as given: problems() reports it
                object.__setattr__(self, field_name, tuple(tuple(float(x) for x in row) for row in a))

    def terminals(self) -> Tuple[str, ...]:
        return self.near_nodes + self.far_nodes

    def dc_edges(self) -> Tuple[Tuple[str, str], ...]:
        return tuple(zip(self.near_nodes, self.far_nodes))

    def problems(self) -> List[str]:
        n = len(self.near_nodes)
        out: List[str] = []
        if n == 0 or len(self.far_nodes) != n:
            out.append(f"needs one near and one far node per conductor (at least one), got {n} near nodes "
                       f"and {len(self.far_nodes)} far nodes")
        if n > 1:                             # one conductor: the circuit's two-terminal check reports it
            out += [f"conductor {k + 1} has both ends on node {a!r}"
                    for k, (a, b) in enumerate(zip(self.near_nodes, self.far_nodes)) if a == b]
        if n > 0:
            out += mtl_matrix_problems(self.l_h_per_m, self.c_f_per_m, n)
        return out + _positive(self.length_m, "length_m")


@dataclass(frozen=True)
class TableConductance:
    """A nonlinear conductance given by a table: the current from ``a`` through the element to ``b``
    is ``k(t) · I(V)`` with V = v(a) − v(b), ``b`` being the reference node (ground, or any node: a
    supply rail for an IBIS pull-up or power clamp).

    ``I`` is piecewise linear through the points (``v_points_v[j]``, ``i_points_a[j]``) (V, A; at
    least 2 points, voltages strictly increasing, all finite) and EXTRAPOLATED LINEARLY outside them
    with the slopes of the two end segments (a declared approximation, listed in every result that
    uses a table and warned per element when a solution actually leaves its table). ``k`` is an
    optional dimensionless time scale k(t) (None = 1), any waveform, a :class:`Pwl` in practice (the
    Ku(t)/Kd(t) of an IBIS driver, task 0.4b), sampled by the engine exactly like a source
    waveform: a value jump of k (two PWL points at one time) is placed, sampled and damped by
    backward Euler as a source's jump is.

    IBIS tables (currents positive INTO the component) map as: [Pulldown] / [GND Clamp] (V = Vpin −
    Vgnd): ``TableConductance(name, pin, gnd_ref, V, I)``; [Pullup] / [POWER Clamp] (Vcc-relative, V
    = Vcc − Vpin): ``TableConductance(name, vcc_ref, pin, V, −I)`` (the current from Vcc to the pin
    is minus the current into the pin).

    At DC the element is a conductance between its terminals, so it is a DC path for the
    floating-node check; where its slope is zero at the solution (or k = 0) it conducts nothing
    there, and a node held by nothing else gives a singular matrix, reported by the engine with the
    time. Simulated by Newton–Raphson in :mod:`coppernicus.engine.si.transient`."""

    name: str
    a: str
    b: str
    v_points_v: Tuple[float, ...]
    i_points_a: Tuple[float, ...]
    k: Optional[Waveform] = None

    def __post_init__(self):
        object.__setattr__(self, "v_points_v", tuple(self.v_points_v))
        object.__setattr__(self, "i_points_a", tuple(self.i_points_a))
        if self.k is not None:
            object.__setattr__(self, "k", _as_waveform(self.k))

    def terminals(self) -> Tuple[str, ...]:
        return (self.a, self.b)

    def dc_edges(self) -> Tuple[Tuple[str, str], ...]:
        return ((self.a, self.b),)

    def problems(self) -> List[str]:
        vs, cs = self.v_points_v, self.i_points_a
        out: List[str] = []
        if len(vs) != len(cs) or len(vs) < 2:
            out.append(f"the table needs at least 2 points and as many currents as voltages (got "
                       f"{len(vs)} voltages, {len(cs)} currents)")
        elif not all(_finite(x) for x in vs + cs):
            out.append("v_points_v and i_points_a must be finite")
        elif any(b <= a for a, b in zip(vs, vs[1:])):
            out.append("v_points_v must be strictly increasing")
        if self.k is not None:
            out += [f"k: {p}" for p in self.k.problems()]
        return out


# --------------------------------------------------------------------------------------- circuit

@dataclass(frozen=True)
class Circuit:
    """Named ``nodes`` (ground ``"0"`` implicit), ``elements`` and the ``probes`` (node names) whose
    voltages a solve records. Validated on construction (see the module docstring)."""

    nodes: Tuple[str, ...]
    elements: Tuple[object, ...]
    probes: Tuple[str, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "nodes", tuple(n for n in self.nodes if n != GROUND))
        object.__setattr__(self, "elements", tuple(self.elements))
        object.__setattr__(self, "probes", tuple(self.probes))
        problems = _validate(self)
        if problems:
            raise CircuitError("invalid circuit: " + "; ".join(problems))


def _validate(c: Circuit) -> List[str]:
    problems: List[str] = []
    seen = set()
    for n in c.nodes:
        if not isinstance(n, str) or not n:
            problems.append(f"node name {n!r} must be a non-empty string")
        elif n in seen:
            problems.append(f"node {n!r} is declared twice")
        seen.add(n)
    known = set(c.nodes) | {GROUND}
    names = set()
    structural = False
    for e in c.elements:
        name = getattr(e, "name", None)
        if not isinstance(name, str) or not name:
            problems.append(f"element {e!r} has no name")
            structural = True
            continue
        if name in names:
            problems.append(f"element name {name!r} is used twice")
        names.add(name)
        terms = tuple(e.terminals())
        for t in terms:
            if t not in known:
                problems.append(f"element {name!r} refers to unknown node {t!r}")
                structural = True
        if len(terms) == 2 and terms[0] == terms[1]:   # wider elements check their own (problems())
            problems.append(f"element {name!r} has both terminals on node {terms[0]!r}")
        problems.extend(f"element {name!r}: {p}" for p in e.problems())
    for p in c.probes:
        if p not in known:
            problems.append(f"probe {p!r} is not a node of the circuit")
    if not structural:
        problems.extend(_floating_nodes(c))
    return problems


def _floating_nodes(c: Circuit) -> List[str]:
    parent = {n: n for n in c.nodes}
    parent[GROUND] = GROUND

    def find(n: str) -> str:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    attached = defaultdict(list)
    for e in c.elements:
        for t in dict.fromkeys(e.terminals()):
            attached[t].append(e.name)
        for a, b in e.dc_edges():
            parent[find(a)] = find(b)
    ground = find(GROUND)
    return [f"node {n!r} has no DC path to ground through resistors, inductors, voltage sources, "
            f"lines or table conductances (capacitors and current sources are open at DC); attached: "
            f"{', '.join(attached[n]) or 'nothing'}"
            for n in c.nodes if find(n) != ground]


# ------------------------------------------------------------------------------------ subcircuits
#
# Added by task 0.4b (IBIS driver and receiver). A device that is a network of the elements above
# (an IBIS buffer: its I-V tables as TableConductances, C_comp, rails, package R/L/C) is a
# Subcircuit: a named group of primitive elements with its own internal nodes. The engine and the
# SPICE exporter keep seeing only primitive elements: :func:`assemble` splices each Subcircuit's
# nodes and elements into the Circuit it builds, so nothing in the validation or the engine changes.

@dataclass(frozen=True)
class Subcircuit:
    """A named group of IR elements standing for one device (``kind``, e.g. ``"ibis_driver"``):
    ``ports`` are the outside nodes it connects to (never created by it), ``nodes`` its own internal
    nodes (named after it, e.g. ``"U1.die"``), ``elements`` its primitive elements (named after it,
    e.g. ``"U1.pullup"``). ``assumptions`` and ``warnings`` (text) are what its builder assumed or
    found, returned as data for the caller to report with the run (the engine does not see them).
    The builder of a Subcircuit is responsible for unique names; :class:`Circuit` validation catches
    any clash when it is assembled."""

    name: str
    kind: str
    ports: Tuple[str, ...]
    nodes: Tuple[str, ...]
    elements: Tuple[object, ...]
    assumptions: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()

    def __post_init__(self):
        for f in ("ports", "nodes", "elements", "assumptions", "warnings"):
            object.__setattr__(self, f, tuple(getattr(self, f)))


def assemble(nodes: Iterable[str], items: Iterable[object], probes: Iterable[str] = ()) -> Circuit:
    """Build a validated :class:`Circuit` from node names and ``items``, each an IR element or a
    :class:`Subcircuit`, whose internal nodes are appended to ``nodes`` and whose elements take its
    place in the element list (in its own order). A Subcircuit's ports must be among ``nodes`` (or
    ground), never another Subcircuit's internal node, and each of its elements may touch only its
    ports, its own nodes and ground; :class:`CircuitError` names the Subcircuit, the element and the
    node otherwise. A port no element uses is allowed (a receiver without input capacitance has no
    element). Probes may name internal nodes."""
    all_nodes = list(nodes)
    outer = set(all_nodes) | {GROUND}
    elements: List[object] = []
    problems: List[str] = []
    for item in items:
        if isinstance(item, Subcircuit):
            problems += [f"subcircuit {item.name!r}: port {p!r} is not one of the given nodes or ground"
                         for p in item.ports if p not in outer]
            own = set(item.ports) | set(item.nodes) | {GROUND}
            for e in item.elements:
                terminals = e.terminals() if hasattr(e, "terminals") else ()
                problems += [f"subcircuit {item.name!r}: element {getattr(e, 'name', e)!r} touches node "
                             f"{t!r}, which is not its port, its own node or ground"
                             for t in terminals if t not in own]
            all_nodes.extend(item.nodes)
            elements.extend(item.elements)
        else:
            elements.append(item)
    if problems:
        raise CircuitError("invalid circuit: " + "; ".join(problems))
    return Circuit(tuple(all_nodes), tuple(elements), tuple(probes))
