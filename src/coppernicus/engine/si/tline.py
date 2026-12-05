"""Lossless transmission line in the native transient engine: Branin's method of characteristics
(spec A2 "Lines in time domain"; task 0.1b).

Physics
-------
A lossless, dispersionless two-conductor (TEM) line of characteristic impedance Z0 and one-way delay
Td, its reference conductor being ground. With v_k the voltage and i_k the current INTO the line at
port k (k = 1 at ``p1``, 2 at ``p2``), the d'Alembert solution of the lossless telegrapher's
equations carries the quantity w = v + Z0·i leaving one port unchanged to the other port, Td later.
Branin's characteristic equations, exact for every Td and every waveform:

    v1(t) − Z0·i1(t) = w2(t − Td),      v2(t) − Z0·i2(t) = w1(t − Td),      w_k = v_k + Z0·i_k.

Each port is a resistance Z0 in series with a source equal to the other port's w one delay
earlier; the line itself is not discretised in time. Sources: F. H. Branin, "Transient analysis
of lossless transmission lines", Proc. IEEE 55(11), 1967; C. R. Paul, *Analysis of Multiconductor
Transmission Lines*, 2nd ed. (Wiley-IEEE 2008), ch. 8 "Time-Domain Analysis of Two-Conductor
Lines" (chapter number and title checked against a bookseller's copy of the publisher's contents
listing), sec. 8.1 "The Solution for Lossless Lines" (section number and title from a search-result
snippet of the contents, not a fetched page: UNVERIFIED), and the number of the
method-of-characteristics subsection inside it is UNVERIFIED and not claimed. Neither book was
re-read for this module and no equation number is claimed: the equations follow from the
d'Alembert solution, and the tests check them against the lattice oracle
(``tests/si_refs/lattice.py``).

Method (in the MNA of ``transient.py``)
---------------------------------------
* Two branch unknowns per line, i1 and i2 (the port currents into the line), leaving nodes p1 and
  p2 in their KCL rows. Every step kind (trapezoidal or backward Euler, any dt: nothing here is
  integrated) stamps the same rows v_k − Z0·i_k = E_k, and ``rhs`` puts E1(t) = w2(t − Td) and
  E2(t) = w1(t − Td) in the right-hand side.
* The operating point stamps the line's DC form, its conductor as a short: v1 − v2 = 0 and
  i1 + i2 = 0 (i1 is then the conductor's current p1 → p2). Either end may be ground.
* ``commit`` records w_k = v_k + Z0·i_k after every solve, the operating point at t = 0 included.
  Before t = 0 the line is in that DC state, so a query before 0 gets the t = 0 value.

History: one buffer per device (every line commits at the same solve times), keyed by solve TIME,
not by index, because the engine's solves are not uniform: grid times k·h, 16 sub-steps of h/16
after a source jump, the pieces of a split sub-step. It is a ring buffer whose samples are each
written twice (at slot p and p + capacity), so the live window is always one contiguous,
time-sorted slice for ``searchsorted``. When it is full, the samples before the last one at or
before t − max delay are dropped (no later query reaches them); its capacity doubles only when
every held sample is still needed (more solves within one delay than the grid alone gives).

Delayed value: E_k(t) is the linear interpolation of w at t − Td between the two committed
samples around it. Td >= h is checked before the run (``ValueError`` naming the line otherwise):
every solve is at most h after the previous one, so t − Td is never later than the last committed
sample and nothing is extrapolated. Float rounding can put k·h − Td an ulp past the last sample
when Td is a multiple of h: that is clamped to the last sample; a query later than it by more than
1e-9·h (+ 4 ulp) is an internal error, never a silent extrapolation.

Accuracy (declared)
-------------------
* A delay that is a multiple of h reads its history at solve times: the line adds no error to a
  run on the grid (the lattice gates agree with the oracle to rounding).
* Otherwise the interpolation is exact on linear stretches of w, second order on smooth ones, and
  FIRST order at a slope corner of w (a ramp's ends through a resistive network): with the corner
  at c and the query q between samples t_a < t_b, the error is Δslope·(c − t_a)·(t_b − q)/(t_b − t_a)
  when c <= q (Δslope·(q − t_a)·(t_b − c)/(t_b − t_a) when c > q), at most Δslope·(t_b − t_a)/4.
  At a recorded sample t_k the query is t_k − Td, a distance δ = Td mod h before a grid time, so
  the error is about Δslope·δ·(c − t_a)/h: it shrinks with h only as δ does. Halving h leaves δ
  unchanged while δ < h/2 (Td = N·h + δ = 2N·(h/2) + δ), so on such a sequence the error at a
  corner GROWS until h < 2δ. The error is first order as a BOUND, error <= K·h, with K the
  analytic sum of D·h/4 per corner per traversal carried by the reflection and transmission
  coefficients (derivation in ``tests/test_si_tline.py``, the amended non-commensurate gate).
  Measured: Td 1 ns, ramp 0 → 3.3 V over 0.3 ns from t = 0, Rs 10 Ω, RL 100 Ω, K = 1.68e9 V/s at
  the near end and 1.23e10 V/s at the far end. At h = 37, 18.5, 9.25, 4.625 ps (δ = 1 ps at all
  four) the max error was 1.32, 2.64, 5.29, 5.99 mV: it grows as h halves (orders −1.00, −1.00,
  −0.18), yet stays <= 0.105·K·h. At h = 1 and 0.25 ps (commensurate) only rounding is left.
  At 0.07 ps the error was 0.070 mV, 0.134·K·h at the near end (the largest fraction of K).
  Successive orders are erratic, set by δ/h and by where each corner falls in its interval, both
  of which change with h.
* An ideal edge leaves the line's port as the step between the solve at its jump (value before)
  and the next solve (value after), so it arrives as a ramp over that span, shifted by Td: a
  recorded sample inside the span shows a value between the two levels. Its error is of the order
  of the swing and set by where the sample falls in that span, not by h: at a non-commensurate h
  it does not shrink as h does (the max-norm error of an ideal step's arrival samples stays O(swing)).
  Behind a linear load the sample stays between the levels; behind a nonlinear one it can leave
  both: a clamp that the smeared arrival leaves below its knee reflects as an open end for that
  sample, and the near end then shows a single sample up to 0.72 V (18 % of the swing) above its
  upper level (task 0.1c's clamp gate with an ideal step, measured at h = 14.5 ps; 0.40 V at
  2.9 ps; ``transient.py``, "Nonlinear devices"). Resolved edges (t_r/20, the clamp gate) leave no
  sample outside the exact solution's range.

Limitation (declared; coordinator ruling 2026-12-02): lines do not propagate jump times. The engine
damps a source's value jump with backward-Euler sub-steps where it happens (``transient.py``), but
its arrival through a line, at t_j + n·Td, is integrated by the trapezoidal rule. Into a capacitive
or stiff load (h/τ > 2) it rings. Measured: ideal 0 → 3.3 V step at t = 0, Rs = Z0 = 50 Ω,
Td = 1 ns, far end 0.1 pF to ground (τ = Z0·C = 5 ps), h = Td/20 = 50 ps (h/τ = 10): the far end
overshoots 3.3 V by 11.1 % and alternates around it, ×(2 − h/τ)/(2 + h/τ) = −2/3 per step; the
same capacitor stepped directly through 50 Ω (BE-damped) overshoots by 0.028 %, the residual
``transient.py`` declares. For an arrival on a grid time the trapezoidal recurrence gives an
overshoot of (2r − 4)/(2 + r)² of the step, r = h/τ > 2: at most 12.5 %, at r = 6 (the engine:
12.24 % at r = 5, 11.11 % at r = 10, 7.44 % at r = 20). Resistive loads are unaffected (no state
to ring), nonlinear ones too as far as ringing goes (a clamp table alone: task 0.1c's clamp gate,
no alternation), though an ideal arrival at a non-commensurate h can put a single sample outside
the levels there (Accuracy, above). Task
0.1c keeps such arrivals undamped (coordinator ruling; its measurement into a clamp in parallel
with a capacitor is in ``transient.py``, "Nonlinear devices"); h <= τ_min/2 (spec A3, task 2.2)
avoids it.

Scope: one signal conductor over ground; coupled lines are the modal MTL of task 0.2 (``mtl.py``,
which keeps its modal waves in this module's :class:`History`); losses
(R_dc as series subsections) are the IR builder's (spec A2). A line shorter than h is refused
here; the IR builder (``build.py``) merges or drops short sections and the start step is at most
the shortest line kept (rule B), so a built channel never gives one.

Registration: this module registers :class:`TLineDevice` for ``TLine`` when imported, and
``transient.py`` imports it at its end, so ``simulate`` handles lines without the caller importing
this module (either import order works: each module is complete when the other needs it).
"""

from __future__ import annotations

import math
from typing import List, Tuple

import numpy as np

from coppernicus.engine.si.circuit import TLine
from coppernicus.engine.si.transient import DcPath, Device, register_device

QUERY_TOL = 1e-9          # a history query later than the last sample by > QUERY_TOL·h (+ 4 ulp) is an error


class History:
    """Time-keyed ring buffer of the waves of every line of a device (module docstring): ``width``
    values per sample, an initial ``capacity`` in samples (doubled when needed). Public: the modal
    lines of ``mtl.py`` (task 0.2) keep their modal waves in it too."""

    def __init__(self, width: int, capacity: int) -> None:
        self.cap = max(int(capacity), 2)
        self.t = np.empty(2 * self.cap)
        self.w = np.empty((2 * self.cap, width))
        self.head = 0
        self.count = 0

    def times(self) -> np.ndarray:
        return self.t[self.head:self.head + self.count]

    def values(self) -> np.ndarray:
        return self.w[self.head:self.head + self.count]

    def append(self, t_s: float, w: np.ndarray, keep_from_s: float) -> None:
        """Add the sample (t_s, w); when full, first drop the samples before the last one at or
        before ``keep_from_s`` (the earliest time a later query can ask for), or grow."""
        if self.count == self.cap:
            drop = int(np.searchsorted(self.times(), keep_from_s, side="right")) - 1
            if drop > 0:
                self.head = (self.head + drop) % self.cap
                self.count -= drop
            else:
                self._grow()
        p = (self.head + self.count) % self.cap
        self.t[p] = self.t[p + self.cap] = t_s
        self.w[p] = self.w[p + self.cap] = w
        self.count += 1

    def _grow(self) -> None:
        t, w = self.times().copy(), self.values().copy()
        n = self.count
        self.cap *= 2
        self.t = np.empty(2 * self.cap)
        self.w = np.empty((2 * self.cap, w.shape[1]))
        self.t[:n] = self.t[self.cap:self.cap + n] = t
        self.w[:n] = self.w[self.cap:self.cap + n] = w
        self.head = 0

    def brackets(self, q: np.ndarray, late_tol_s: float) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """For each query time ``q[j]``: the indices (into :meth:`values`) of the samples around it
        and the weight of the later one, for linear interpolation. Before the first sample (t = 0,
        the DC state) the first value holds; up to ``late_tol_s`` after the last one the last holds."""
        ts = self.times()
        n = self.count
        # (task 2.2: fewer NumPy calls, the same values) "any q above" is "the largest q above"; the
        # former clips are maxima: searchsorted(side="right") − 1 is at most n − 1, and a fraction is
        # at most 1 (ts[lo] <= q < ts[hi] when span > 0, and rounding is monotonic), below 0 only for
        # a query before the first sample (then 0, as the clip gave)
        if q.max(initial=-np.inf) > ts[-1] + late_tol_s:
            raise RuntimeError(f"internal error: a line's history was asked for t = {q.max():.17g} s, "
                               f"after its last sample at {ts[-1]:.17g} s (delay < step?)")
        if ts[0] > 0.0 and q.min(initial=np.inf) < ts[0]:
            raise RuntimeError(f"internal error: a line's history was asked for t = {q.min():.17g} s, "
                               f"before its oldest sample kept at {ts[0]:.17g} s")
        lo = ts.searchsorted(q, side="right")
        lo -= 1
        np.maximum(lo, 0, out=lo)
        hi = lo + 1
        np.minimum(hi, n - 1, out=hi)
        t_lo = ts[lo]
        span = ts[hi] - t_lo
        if span.all():                                      # every span > 0 (times increase): no guard
            frac = q - t_lo
            frac /= span
        else:
            frac = np.divide(q - t_lo, span, out=np.zeros(q.shape), where=span > 0.0)
        return lo, hi, np.maximum(frac, 0.0, out=frac)

    def interpolate(self, q: np.ndarray, cols: np.ndarray, late_tol_s: float) -> np.ndarray:
        """The value of column ``cols[j]`` at time ``q[j]``, for every j: linear interpolation between
        the two samples around ``q[j]`` (:meth:`brackets`, whose checks apply)."""
        lo, hi, f = self.brackets(q, late_tol_s)
        w = self.values()
        return (1.0 - f) * w[lo, cols] + f * w[hi, cols]


def multiple_of(delay_s: float, step_s: float) -> bool:
    """Whether a delay is a whole multiple of the step h (within 1e-9 relative): its history is then
    read at solve times (no interpolation error, module docstring)."""
    r = delay_s / step_s
    return abs(r - round(r)) <= 1e-9 * max(1.0, r)


class TLineDevice(Device):
    """Every :class:`~coppernicus.engine.si.circuit.TLine` of a circuit, in arrays (module
    docstring). Unknowns: two branch currents per line, i1 (into the line at p1) then i2."""

    has_step_hooks = True

    def __init__(self, elements):
        super().__init__(elements)
        self.n_branches = 2 * len(self.elements)

    def bind(self, node_index, first_branch):
        n = len(self.elements)
        self.i1 = node_index([e.p1 for e in self.elements])
        self.i2 = node_index([e.p2 for e in self.elements])
        self.k1 = first_branch + np.arange(n)
        self.k2 = first_branch + n + np.arange(n)
        self.k = np.concatenate([self.k1, self.k2])
        self.z0 = np.array([float(e.z0_ohm) for e in self.elements])
        self.td = np.array([float(e.delay_s) for e in self.elements])
        self.w1_cols, self.w2_cols = np.arange(n), n + np.arange(n)
        self.h = None
        self.history = None
        # per-step arrays built once (task 2.2): the queries of both ports, the wave columns they
        # read, the port voltages' unknowns (ground read as unknown 0, then set to 0 V)
        self._td2 = np.concatenate([self.td, self.td])
        self._cols2 = np.concatenate([self.w2_cols, self.w1_cols])
        ports = np.concatenate([self.i1, self.i2])
        self._v_idx = np.where(ports >= 0, ports, 0)
        self._v_gnd = np.flatnonzero(ports < 0)
        self._z02 = np.concatenate([self.z0, self.z0])
        self._td_max = float(self.td.max()) if n else 0.0

    def prepare(self, step_s):
        short = [f"{e.name!r} (delay_s {e.delay_s:.6g} s)" for e in self.elements if e.delay_s < step_s]
        if short:
            raise ValueError(
                f"transmission line(s) shorter than the step h = {step_s:.6g} s: {', '.join(short)}; "
                f"Branin's method of characteristics needs delay_s >= h (its history at t - delay must "
                f"be a solve already made): use a smaller h (the IR builder's start step is at most the "
                f"shortest line it keeps: rule B)")
        self.h = float(step_s)
        self.history = History(2 * len(self.elements), int(np.ceil(self.td.max() / step_s)) + 3)

    def _kcl(self, a):
        a.add(self.i1, self.k1, 1.0)          # i1 leaves node p1 into the line, i2 leaves p2
        a.add(self.i2, self.k2, 1.0)

    def stamp(self, kind, a, hist):
        self._kcl(a)
        a.add(self.k1, self.i1, 1.0)          # v1 − Z0·i1 = E1 (right-hand side, rhs)
        a.add(self.k1, self.k1, -self.z0)
        a.add(self.k2, self.i2, 1.0)          # v2 − Z0·i2 = E2
        a.add(self.k2, self.k2, -self.z0)

    def stamp_dc(self, a, b):
        self._kcl(a)
        a.add(self.k1, self.i1, 1.0)          # v1 − v2 = 0: the conductor is a short at DC
        a.add(self.k1, self.i2, -1.0)
        a.add(self.k2, self.k1, 1.0)          # i1 + i2 = 0: what enters at p1 leaves at p2
        a.add(self.k2, self.k2, 1.0)

    def dc_paths(self):
        return [DcPath(e.name, e.p1, e.p2, True) for e in self.elements]

    def branch_names(self):
        return [f"i1({e.name})" for e in self.elements] + [f"i2({e.name})" for e in self.elements]

    def wave_columns(self):
        """w1 (at p1) of every line, then w2 (at p2): the other port reads each Td later."""
        names = ([f"{e.name} at {e.p1}" for e in self.elements]
                 + [f"{e.name} at {e.p2}" for e in self.elements])
        return names, self._td2

    def last_wave(self):
        return self.history.values()[-1]

    def rhs(self, b, t_s, kind):
        tol = QUERY_TOL * self.h + 4.0 * math.ulp(abs(t_s))    # math.ulp is np.spacing for t >= 0
        # E1(t) = w2(t − Td) into the rows k1, E2(t) = w1(t − Td) into k2 (k = k1 then k2)
        b[self.k] += self.history.interpolate(t_s - self._td2, self._cols2, tol)

    def commit(self, x, t_s, on_grid):
        v = x[self._v_idx]                                  # v1 then v2; ground (−1) is 0 V
        if self._v_gnd.size:
            v[self._v_gnd] = 0.0
        v += self._z02 * x[self.k]                          # w = v + Z0·i, per port
        self.history.append(t_s, v, t_s - self._td_max)

    def assumptions(self) -> List[str]:
        names = [e.name for e in self.elements]
        shown = ", ".join(names[:10]) + (f" and {len(names) - 10} more" if len(names) > 10 else "")
        out = [f"lossless transmission lines by Branin's method of characteristics ({len(names)}: "
               f"{shown}): each referenced to ground, a short at DC, starting from the DC state; the "
               f"wave v + Z0·i of each port is linearly interpolated at t - delay between solve times"]
        off = [e.name for e in self.elements if not multiple_of(e.delay_s, self.h)]
        if off:
            out.append(f"line delay not a multiple of h ({', '.join(off[:10])}"
                       f"{f' and {len(off) - 10} more' if len(off) > 10 else ''}): the interpolation "
                       f"is first order at a slope corner of the wave, its error set by delay mod h "
                       f"(tline.py)")
        out.append("lines do not propagate jump times: a source's value jump arriving through a line is "
                   "integrated by the trapezoidal rule without backward-Euler damping (into a capacitive "
                   "or stiff load, h/τ > 2, it rings; tline.py)")
        return out


register_device(TLine, TLineDevice)
