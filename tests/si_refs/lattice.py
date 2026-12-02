"""Exact time-domain responses used as truth by the transient-engine tests: a lossless line
between resistive terminations (lattice / bounce diagram), and the RC, series-RLC and LC circuits.

Lossless line (``line_voltage_v``). A line of characteristic impedance Z0 (ohm) and one-way
delay Td (s), driven at its near end by a source EMF v_s(t) behind Rs (ohm) and terminated at its
far end in RL (ohm; ``math.inf`` = open, 0 = short). With
    alpha = Z0 / (Rs + Z0)              (launch divider),
    Gs = (Rs - Z0)/(Rs + Z0),  GL = (RL - Z0)/(RL + Z0)   (reflection coefficients),
the voltage at the point a fraction x of the way down the line (x = 0 near end, 1 far end,
tau = x Td) is the superposition of delayed, reflected copies of the launched wave:
    v(x, t) = V_dc0 + alpha * sum_{n >= 0} (Gs GL)^n [a(t - 2 n Td - tau) + GL a(t - 2 n Td - 2 Td + tau)],
where a(t) = v_s(t) - v_s(-inf) is the source change and V_dc0 the initial DC state. Only terms
with a non-negative argument are non-zero, so the sum is finite at any time t: the result is
exact (to rounding) at every t, for a step or for a finite linear ramp alike. At x = 0 this is
v(0, t) = alpha [a(t) + (1 + Gs) sum_{n>=1} GL^n Gs^(n-1) a(t - 2 n Td)], at x = 1
v(Td-end) = alpha (1 + GL) sum_{n>=0} (Gs GL)^n a(t - (2 n + 1) Td).
Sources: the reflection-diagram (lattice) solution of the lossless telegrapher's equations,
e.g. C. R. Paul, "Analysis of Multiconductor Transmission Lines", 2nd ed. (Wiley-IEEE 2008),
ch. 4 (time-domain solution of two-conductor lines, the reflection diagram); H. W. Johnson,
M. Graham, "High-Speed Digital Design" (1993), ch. 4. Neither book was re-read for this file
and no equation number is claimed: the formula is derived here (forward wave at the source
f = a + Gs g, backward wave g(t) = GL f(t - 2Td)) and verified by the tests against an
independent frequency-domain solution (the line's ABCD matrix, Laplace-transformed).

Assumptions: lossless, dispersionless TEM line; ideal resistive terminations; the line is in its
DC steady state with the source at its initial value before the first source change.

Source waveform (``Ramp``): v0 before t0; a linear 0-100 % ramp from v0 to v1 over
[t0, t0 + rise_s]; v1 afterwards. rise_s = 0 is an ideal step, right-continuous (the value at
t = t0 is v1).

Lumped circuits (``rc_step_v``, ``series_rlc_step``, ``lc_free_oscillation``): closed-form
solutions of the linear ODEs of first- and second-order circuits (any circuit-analysis text,
e.g. C. K. Alexander, M. N. O. Sadiku, "Fundamentals of Electric Circuits", chs. 7-8; not
re-read, no equation number claimed); verified by the tests against SciPy's ODE integrator at
tight tolerance.
Units: s, V, A, ohm, H, F.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Ramp:
    """Source EMF (V) versus time (s): ``v0_v`` before ``t0_s``, a linear 0-100 % ramp to ``v1_v``
    over ``rise_s`` seconds, then ``v1_v``. ``rise_s`` = 0 is an ideal (right-continuous) step."""

    v0_v: float = 0.0
    v1_v: float = 1.0
    t0_s: float = 0.0
    rise_s: float = 0.0

    def __post_init__(self):
        if not (math.isfinite(self.rise_s) and self.rise_s >= 0.0):
            raise ValueError(f"rise_s must be >= 0, got {self.rise_s!r}")

    def change(self, t_s) -> np.ndarray:
        """v(t) - v0 (V): zero before t0, the ramp, then v1 - v0."""
        t = np.asarray(t_s, dtype=float) - self.t0_s
        dv = self.v1_v - self.v0_v
        if self.rise_s == 0.0:
            return np.where(t >= 0.0, dv, 0.0)
        return dv * np.clip(t / self.rise_s, 0.0, 1.0)

    def __call__(self, t_s) -> np.ndarray:
        """The EMF v(t) (V)."""
        return self.v0_v + self.change(t_s)


def step(v1_v: float, t0_s: float = 0.0, v0_v: float = 0.0) -> Ramp:
    """An ideal step from v0_v to v1_v at t0_s (V, s)."""
    return Ramp(v0_v=v0_v, v1_v=v1_v, t0_s=t0_s, rise_s=0.0)


def reflection_coefficient(r_ohm: float, z0_ohm: float) -> float:
    """(R - Z0)/(R + Z0); R = math.inf gives +1 (open), R = 0 gives -1 (short)."""
    if not z0_ohm > 0:
        raise ValueError("z0_ohm must be > 0")
    if not r_ohm >= 0:
        raise ValueError("termination resistance must be >= 0")
    if math.isinf(r_ohm):
        return 1.0
    return (r_ohm - z0_ohm) / (r_ohm + z0_ohm)


def launch_factor(rs_ohm: float, z0_ohm: float) -> float:
    """alpha = Z0 / (Rs + Z0): the fraction of the source change launched onto the line."""
    if math.isinf(rs_ohm):
        raise ValueError("an infinite source resistance launches nothing")
    return z0_ohm / (rs_ohm + z0_ohm)


def dc_divider(rs_ohm: float, rl_ohm: float) -> float:
    """RL / (Rs + RL): the DC fraction of the source EMF across the load (1 for an open load)."""
    if math.isinf(rl_ohm):
        return 1.0
    if rs_ohm + rl_ohm == 0:
        raise ValueError("Rs = RL = 0 short-circuits an ideal source")
    return rl_ohm / (rs_ohm + rl_ohm)


def line_voltage_v(t_s, *, z0_ohm: float, delay_s: float, rs_ohm: float, rl_ohm: float, source: Ramp,
                   position: float = 1.0) -> np.ndarray:
    """Exact voltage (V) of a lossless line at times ``t_s`` (s, scalar or array), at the point a
    fraction ``position`` of the way from the source end (0) to the load end (1).

    z0_ohm: characteristic impedance; delay_s: one-way delay Td > 0; rs_ohm >= 0: source
    resistance; rl_ohm >= 0 or math.inf: load. The line starts in its DC steady state with the
    source at ``source.v0_v``. Formula and sources: module docstring.
    """
    if not delay_s > 0:
        raise ValueError("delay_s must be > 0")
    if not 0.0 <= position <= 1.0:
        raise ValueError("position must be in [0, 1]")
    if rs_ohm + rl_ohm == 0:
        raise ValueError("Rs = RL = 0 short-circuits an ideal source")
    t = np.asarray(t_s, dtype=float)
    alpha = launch_factor(rs_ohm, z0_ohm)
    gs, gl = reflection_coefficient(rs_ohm, z0_ohm), reflection_coefficient(rl_ohm, z0_ohm)
    tau = position * delay_s
    v = np.full(t.shape, source.v0_v * dc_divider(rs_ohm, rl_ohm), dtype=float)
    t_last = float(np.max(t)) - source.t0_s if t.size else -1.0
    n = 0
    weight = 1.0
    while 2 * n * delay_s + tau <= t_last:              # later terms are zero at every t asked
        v = v + alpha * weight * (source.change(t - 2 * n * delay_s - tau)
                                  + gl * source.change(t - 2 * n * delay_s - 2 * delay_s + tau))
        n += 1
        weight *= gs * gl
    return v


def line_final_value_v(*, rs_ohm: float, rl_ohm: float, source: Ramp) -> float:
    """The DC value the line settles to (V) when |Gs GL| < 1: v1 RL / (Rs + RL)."""
    return source.v1_v * dc_divider(rs_ohm, rl_ohm)


# ------------------------------------------------------------------------- lumped circuits


def rc_step_v(t_s, *, r_ohm: float, c_f: float, v_step_v: float, t0_s: float = 0.0,
              v_initial_v: float = 0.0) -> np.ndarray:
    """Capacitor voltage (V) of a series RC driven by an ideal step to ``v_step_v`` at ``t0_s``:
    v_C = v_step + (v_initial - v_step) exp(-(t - t0)/RC) for t >= t0, v_initial before.
    Solution of RC dv/dt + v = V (exact)."""
    if not (r_ohm > 0 and c_f > 0):
        raise ValueError("r_ohm and c_f must be > 0")
    t = np.asarray(t_s, dtype=float) - t0_s
    tau = r_ohm * c_f
    return np.where(t >= 0.0, v_step_v + (v_initial_v - v_step_v) * np.exp(-np.maximum(t, 0.0) / tau),
                    v_initial_v)


@dataclass(frozen=True)
class SeriesRlcStep:
    """Series-RLC step response: capacitor voltage (V) and loop current (A, positive charging C)
    at the requested times, and the damping regime."""

    v_c_v: np.ndarray
    i_a: np.ndarray
    regime: str          # "underdamped", "critical" or "overdamped"


def series_rlc_step(t_s, *, r_ohm: float, l_h: float, c_f: float, v_step_v: float,
                    t0_s: float = 0.0) -> SeriesRlcStep:
    """Ideal step of ``v_step_v`` (V) at ``t0_s`` (s) applied to R, L and C in series, from rest
    (v_C = 0, i = 0). alpha = R/(2L), omega0 = 1/sqrt(LC).
    Underdamped (alpha < omega0), omega_d = sqrt(omega0^2 - alpha^2):
        v_C = V [1 - e^(-alpha t) (cos omega_d t + (alpha/omega_d) sin omega_d t)],
        i = V / (omega_d L) e^(-alpha t) sin omega_d t.
    Critical (alpha = omega0, to 1e-12 relative): v_C = V [1 - e^(-alpha t)(1 + alpha t)],
        i = V t e^(-alpha t) / L.
    Overdamped: s1,2 = -alpha +- sqrt(alpha^2 - omega0^2),
        v_C = V [1 - (s2 e^(s1 t) - s1 e^(s2 t)) / (s2 - s1)],  i = V (e^(s1 t) - e^(s2 t)) / (L (s1 - s2)).
    Exact solutions of L di/dt + R i + v_C = V, C dv_C/dt = i.
    """
    if not (r_ohm >= 0 and l_h > 0 and c_f > 0):
        raise ValueError("need r_ohm >= 0, l_h > 0, c_f > 0")
    t = np.maximum(np.asarray(t_s, dtype=float) - t0_s, 0.0)
    started = (np.asarray(t_s, dtype=float) - t0_s) >= 0.0
    a = r_ohm / (2.0 * l_h)
    w0 = 1.0 / math.sqrt(l_h * c_f)
    V = v_step_v
    if abs(a - w0) <= 1e-12 * w0:
        regime = "critical"
        e = np.exp(-a * t)
        v = V * (1.0 - e * (1.0 + a * t))
        i = V * t * e / l_h
    elif a < w0:
        regime = "underdamped"
        wd = math.sqrt(w0 * w0 - a * a)
        e = np.exp(-a * t)
        v = V * (1.0 - e * (np.cos(wd * t) + (a / wd) * np.sin(wd * t)))
        i = V / (wd * l_h) * e * np.sin(wd * t)
    else:
        regime = "overdamped"
        root = math.sqrt(a * a - w0 * w0)
        s1, s2 = -a + root, -a - root
        v = V * (1.0 - (s2 * np.exp(s1 * t) - s1 * np.exp(s2 * t)) / (s2 - s1))
        i = V * (np.exp(s1 * t) - np.exp(s2 * t)) / (l_h * (s1 - s2))
    return SeriesRlcStep(v_c_v=np.where(started, v, 0.0), i_a=np.where(started, i, 0.0), regime=regime)


@dataclass(frozen=True)
class LcOscillation:
    """Lossless LC free oscillation: capacitor voltage (V), inductor current (A, leaving the
    capacitor's positive plate through the inductor, i = -C dv_C/dt) and the constant total
    energy (J)."""

    v_c_v: np.ndarray
    i_l_a: np.ndarray
    energy_j: float


def lc_free_oscillation(t_s, *, l_h: float, c_f: float, v_c0_v: float, i_l0_a: float = 0.0) -> LcOscillation:
    """L and C in a loop, capacitor precharged to ``v_c0_v`` (V), inductor current ``i_l0_a`` (A) at
    t = 0: v_C = v0 cos(w t) - (i0/(w C)) sin(w t), i = i0 cos(w t) + w C v0 sin(w t), w = 1/sqrt(LC);
    energy C v0^2/2 + L i0^2/2 (exact; conserved)."""
    if not (l_h > 0 and c_f > 0):
        raise ValueError("l_h and c_f must be > 0")
    t = np.asarray(t_s, dtype=float)
    w = 1.0 / math.sqrt(l_h * c_f)
    v = v_c0_v * np.cos(w * t) - i_l0_a / (w * c_f) * np.sin(w * t)
    i = i_l0_a * np.cos(w * t) + w * c_f * v_c0_v * np.sin(w * t)
    return LcOscillation(v_c_v=v, i_l_a=i, energy_j=0.5 * c_f * v_c0_v ** 2 + 0.5 * l_h * i_l0_a ** 2)
