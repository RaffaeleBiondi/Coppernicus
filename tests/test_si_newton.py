"""Task 0.1c gates: nonlinear table conductances and the Newton–Raphson iteration of the native
transient engine.

References, independent of the engine's Newton code:

* gate 1 (2-point table): the same circuit with a linear :class:`Resistor`, solved by the linear path
  of task 0.1a (no Newton);
* gate 2 (time-scaled table): the time-varying divider. A DC source Vs behind R = 100 Ω into the
  table k(t)·V/100 Ω, i.e. a resistance R_t = 100 Ω/k(t): v = Vs·R_t/(R + R_t) = Vs/(1 + k(t)). No
  reactive element, so it holds exactly at every solve;
* gate 3 (clamp; coordinator ruling of fix round 1 on which h binds it): the far end of an open
  line seen from that end is the source 2·v_inc behind Z0 (v_inc the launched wave) until the far
  end's own reflection returns to it, at 3·Td. With only the clamp there (memoryless), the far
  end on (Td, 3·Td) is the root of (2·v_inc − v)/Z0 = I_table(v − V_rail), solved here by brentq
  on ``np.interp`` of the table with the same linear extrapolation: the rail plus the table's drop
  at the current the line drives into it. Later arrivals have a smaller Thevenin voltage (the
  source reflection coefficient (25 − 50)/(25 + 50) is negative and the clamp's reflection is
  positive), so that root bounds the far end: the overshoot is clamped. With both ends memoryless
  the whole run has an exact continuous-time solution, the lossless line's bounce recursion
  (:func:`exact_clamp_line`, the table's root found per segment, checked against brentq; and
  :func:`exact_clamp_waves`, every wave composed as a piecewise-linear function of time: the time
  composition is independent of the recursion's, the table root is the same function). Every
  sample of the 100 ps edge's runs is checked against it within the analytic bound of what the
  line's linear interpolation of its history adds (:func:`interpolation_bounds`: the waves' slope
  changes, the fractional delay θ, propagated through the ends; 0 at h | Td). Binding: the 100 ps
  edge at h = 5 ps (t_r/20, h | Td) and 4.7 ps (non-commensurate), each against h/2; the ideal
  step at 50 ps;
* gate 4 (cannot converge): a V-shaped table |V|·1 S + 10 mA under a current source that falls to
  0 A: no root exists, and Newton's iterates cycle between ±10 mV.
"""

import math
import subprocess
import sys

import numpy as np
import pytest
from scipy.optimize import brentq

from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.circuit import (
    Capacitor,
    Circuit,
    CircuitError,
    CurrentSource,
    Dc,
    Pwl,
    Resistor,
    Step,
    TableConductance,
    TLine,
    VoltageSource,
)

EXACT = 1e-9        # GC9: exact-by-construction identities (the same arithmetic, a stored or parsed
                    # value, a sum of exact inputs): 1e-9 relative, no absolute floor

TD = 1e-9
Z0 = 50.0
ZERO_FLOOR_V = 1e-12             # relative errors are taken over max(|reference|, this floor)


def relative_error(got, ref):
    got, ref = np.asarray(got, dtype=float), np.asarray(ref, dtype=float)
    return float(np.max(np.abs(got - ref) / np.maximum(np.abs(ref), ZERO_FLOOR_V)))


# ------------------------------------------------------------- gate 1: a 2-point table is a resistor

G1_H = 50e-12


def loaded_line(load, ref):
    """Ideal 0 → 3.3 V step inside the last sub-step before a grid time (a split sub-step, BE
    sub-steps) behind 25 Ω into a 50 Ω / 1 ns line; at the far end 1 pF to ground and ``load``
    between the far end and ``ref`` (ground, or "vdd" held at 1.2 V by a source)."""
    elements = [VoltageSource("VS", "s", "0", Step(0.0, 3.3, t0_s=(5 + 15.5 / 16) * G1_H)),
                Resistor("RS", "s", "n1", 25.0), TLine("T1", "n1", "f", Z0, TD),
                Capacitor("CF", "f", "0", 1e-12), load]
    nodes = ["s", "n1", "f"]
    if ref == "vdd":
        elements.append(VoltageSource("VDD", "vdd", "0", Dc(1.2)))
        nodes.append("vdd")
    return Circuit(nodes=nodes, elements=elements, probes=["n1", "f"])


TWO_POINT = {"inside": (-10.0, 10.0), "extrapolated": (-0.05, 0.05)}


@pytest.mark.parametrize("ref", ["0", "vdd"])
@pytest.mark.parametrize("span", sorted(TWO_POINT))
def test_gate_two_point_table_reproduces_the_resistor(span, ref, si_row):
    v_pts = TWO_POINT[span]
    table = TableConductance("RL", "f", ref, v_pts, tuple(v / 100.0 for v in v_pts))
    got = tr.simulate(loaded_line(table, ref), step_s=G1_H, stop_s=6 * TD)
    ref_run = tr.simulate(loaded_line(Resistor("RL", "f", ref, 100.0), ref), step_s=G1_H, stop_s=6 * TD)
    assert any("1 jump(s) fall inside the last sub-step" in a for a in got.assumptions)
    errors = {p: relative_error(got.node_voltages_v[p], ref_run.node_voltages_v[p]) for p in ("n1", "f")}
    print(f"\n2-point table ({span}, reference {ref!r}) vs 100 Ω resistor: max relative error {errors}; "
          f"Newton iterations {got.newton_iterations} (max {got.newton_max_iterations} per solve), "
          f"factorizations {got.n_factorizations} (resistor run {ref_run.n_factorizations})")
    si_row("0.1c-two-point", max(errors.values()), 1e-12, case="every span and reference")
    assert max(errors.values()) <= 1e-12


def test_two_point_table_factorizes_once_per_step_kind_like_the_resistor():
    """LU reused while the Jacobian is unchanged: a 2-point table has one slope, so its run
    factorizes exactly as often as the linear run (operating point, each step kind, each split
    piece), however many Newton iterations it takes."""
    table = TableConductance("RL", "f", "0", (-10.0, 10.0), (-0.1, 0.1))
    got = tr.simulate(loaded_line(table, "0"), step_s=G1_H, stop_s=6 * TD)
    lin = tr.simulate(loaded_line(Resistor("RL", "f", "0", 100.0), "0"), step_s=G1_H, stop_s=6 * TD)
    assert got.n_factorizations == lin.n_factorizations
    assert got.newton_iterations > got.n_solves                     # Newton did iterate
    assert lin.newton_iterations == 0 and lin.newton_max_iterations == 0


# --------------------------------------------------- gate 2: time-scaled table, time-varying divider

def test_gate_time_scaled_table_is_the_time_varying_divider(si_row):
    k = Pwl((0.2e-9, 1.2e-9), (0.0, 1.0))                          # a ramp 0 → 1
    c = Circuit(nodes=["s", "m"], probes=["m"], elements=[
        VoltageSource("VS", "s", "0", Dc(2.0)), Resistor("R1", "s", "m", 100.0),
        TableConductance("G1", "m", "0", (-1.0, 1.0), (-0.01, 0.01), k=k)])
    res = tr.simulate(c, step_s=7e-12, stop_s=2e-9)
    exact = 2.0 / (1.0 + k.at(res.times_s))
    err = relative_error(res.node_voltages_v["m"], exact)
    print(f"\ntime-scaled table k(t)·V/100 Ω (k ramp 0 → 1) vs Vs/(1 + k): max relative error {err:.3g}")
    si_row("0.1c-time-scaled", err, 1e-9, case="k ramp 0 to 1")
    assert err <= 1e-9


# -------------------------------------------------------- gate 3: clamp at the far end of an open line

RAIL_V, VS_V, RS_OHM = 3.3, 5.0, 25.0
IS_A, VT_V = 1e-14, 0.025852                    # diode-like exponential: Is·(exp(V/Vt) − 1)
DIODE_V = tuple(np.linspace(-1.0, 1.0, 50).tolist())
DIODE_I = tuple((IS_A * np.expm1(np.array(DIODE_V) / VT_V)).tolist())
CLAMP_H = TD / 20                               # 50 ps, and h/2 = 25 ps: both divide Td
V_INC = VS_V * Z0 / (RS_OHM + Z0)               # launched wave, 3.333 V


def table_current(v):
    """The diode table with linear extrapolation (end segments' slopes), via np.interp."""
    v = np.atleast_1d(np.asarray(v, dtype=float))
    vp, ip = np.array(DIODE_V), np.array(DIODE_I)
    out = np.interp(v, vp, ip)
    lo, hi = v < vp[0], v > vp[-1]
    out[lo] = ip[0] + (v[lo] - vp[0]) * (ip[1] - ip[0]) / (vp[1] - vp[0])
    out[hi] = ip[-1] + (v[hi] - vp[-1]) * (ip[-1] - ip[-2]) / (vp[-1] - vp[-2])
    return out


def first_plateau_v():
    """Far end on (Td, 3·Td): root of (2·v_inc − v)/Z0 = I_table(v − V_rail)."""
    return brentq(lambda v: (2 * V_INC - v) / Z0 - table_current(v - RAIL_V)[0], RAIL_V, 2 * V_INC,
                  xtol=1e-15, rtol=4 * np.finfo(float).eps)


def clamp_circuit(extra=(), source=None):
    return Circuit(nodes=["s", "n1", "f", "rail"], probes=["n1", "f"], elements=[
        VoltageSource("VS", "s", "0", source or Step(0.0, VS_V)), Resistor("RS", "s", "n1", RS_OHM),
        TLine("T1", "n1", "f", Z0, TD), VoltageSource("VR", "rail", "0", Dc(RAIL_V)),
        TableConductance("DCLAMP", "f", "rail", DIODE_V, DIODE_I), *extra])


def clamp_root_v(thevenin_v):
    """Far end with the clamp for the line's Thevenin source ``thevenin_v`` (= 2·incident wave)
    behind Z0: the root of (Vth − v)/Z0 = I_table(v − V_rail), exact on the PWL table. g(v) =
    I_table(v − V_rail) + (v − Vth)/Z0 increases, so the root lies in the segment where g changes
    sign (an end segment, extended, outside the table); there g is linear. g < 0 at a table point
    v_k + V_rail exactly when c_k = i_k + (v_k + V_rail)/Z0 < Vth/Z0, c increasing."""
    vth = np.atleast_1d(np.asarray(thevenin_v, dtype=float))
    vp, ip = np.array(DIODE_V), np.array(DIODE_I)
    below = np.searchsorted(ip + (RAIL_V + vp) / Z0, vth / Z0, side="left")
    j = np.clip(below - 1, 0, len(vp) - 2)
    slope = (ip[j + 1] - ip[j]) / (vp[j + 1] - vp[j])
    return (vth / Z0 - ip[j] + slope * (RAIL_V + vp[j])) / (slope + 1 / Z0)


def exact_clamp_line(t_s, source):
    """Near- and far-end voltages of the clamp circuit at the times ``t_s``, continuous time: the
    lossless line's method of characteristics with memoryless ends. Forward wave launched at the
    near end f(t) = v1(t) − r(t), r(t) the wave arriving from the far end, r(t) = b(t − Td); the far
    end sees e(t) = f(t − Td), sits at clamp_root_v(2e) and reflects b = v_f − e; the near end
    v1 = (Vs/Rs + 2r/Z0)/(1/Rs + 1/Z0). At rest (0 V) before t = 0, the clamp's leakage there
    (about 1e-14 A) neglected."""

    def forward(t):
        r = reflected(t - TD)
        return near(t, r) - r

    def reflected(t):
        out = np.zeros_like(t)
        live = t > 0
        if live.any():
            e = forward(t[live] - TD)
            out[live] = clamp_root_v(2 * e) - e
        return out

    def near(t, r):
        return (source.at(t) / RS_OHM + 2 * r / Z0) / (1 / RS_OHM + 1 / Z0)

    t = np.asarray(t_s, dtype=float)
    far = np.zeros_like(t)
    live = t > 0
    far[live] = clamp_root_v(2 * forward(t[live] - TD))
    return near(t, reflected(t - TD)), far


def test_exact_clamp_line_reproduces_the_brentq_plateau():
    """The oracle's per-segment root against brentq at the first plateau, and its first plateau
    against :func:`first_plateau_v` (Td < t < 3·Td of an ideal step)."""
    plateau = first_plateau_v()
    assert abs(clamp_root_v(2 * V_INC)[0] - plateau) <= 1e-12 * plateau
    _, far = exact_clamp_line(np.array([1.5 * TD, 2.5 * TD]), Step(0.0, VS_V))
    assert np.all(np.abs(far - plateau) <= 1e-12 * plateau)


def clamp_runs(h, stop, source):
    runs = {step: tr.simulate(clamp_circuit(source=source), step_s=step, stop_s=stop) for step in (h, h / 2)}
    coarse, fine = runs[h], runs[h / 2]
    assert len(fine.times_s) == 2 * len(coarse.times_s) - 1          # every h sample is an h/2 sample
    assert np.allclose(fine.times_s[::2], coarse.times_s, rtol=1e-12, atol=0.0)
    for res in runs.values():                                          # converged at every solve
        assert res.newton_max_iterations < tr.NEWTON_MAX_ITERATIONS
    diffs, swings = {}, {}
    for p in ("n1", "f"):
        v_h, v_h2 = coarse.node_voltages_v[p], fine.node_voltages_v[p]
        diffs[p] = float(np.max(np.abs(v_h - v_h2[::2])))
        swings[p] = float(v_h.max() - v_h.min())
    return coarse, fine, diffs, swings


EDGE_S = 100e-12
# the incident wave e at which the far end sits exactly on a table point: clamp_root_v(2e) = V_rail + v_k
CLAMP_E_BREAKS = Z0 * (np.array(DIODE_I) + (RAIL_V + np.array(DIODE_V)) / Z0) / 2


def reflected_wave_v(e):
    """b(e) = v_f − e, the wave the clamp end reflects for the incident wave e: piecewise linear
    in e, its breakpoints CLAMP_E_BREAKS, its slope s − 1 with s = 2/(1 + g·Z0) in (0, 2]."""
    return clamp_root_v(2 * np.asarray(e, dtype=float)) - e


def _pwl_restrict(t, v, end_s):
    keep = t < end_s
    return np.append(t[keep], end_s), np.append(v[keep], np.interp(end_s, t, v))


def _pwl_shift(t, v, delay_s, end_s):
    """w(t − delay) on [0, end]: the value at the first point holds before it (the rest state)."""
    return _pwl_restrict(np.concatenate([[0.0], t + delay_s]), np.concatenate([[v[0]], v]), end_s)


def _pwl_reflect(t, v):
    """b(e(t)) for a piecewise-linear e(t), exactly: e's points plus every time e crosses a
    breakpoint of b(e), where b∘e is linear between consecutive points."""
    times = [t]
    for i in range(len(t) - 1):
        lo, hi = sorted((v[i], v[i + 1]))
        ks = CLAMP_E_BREAKS[(CLAMP_E_BREAKS > lo) & (CLAMP_E_BREAKS < hi)]
        if ks.size:
            times.append(t[i] + (ks - v[i]) / (v[i + 1] - v[i]) * (t[i + 1] - t[i]))
    tt = np.unique(np.concatenate(times))
    return tt, reflected_wave_v(np.interp(tt, t, v))


def exact_clamp_waves(source, end_s):
    """The clamp circuit's exact waves as piecewise-linear functions of time (points, values) on
    [0, end]: the source is piecewise linear, the clamp's b(e) is piecewise linear and both ends
    are memoryless, so every wave is piecewise linear and is built by composing them bounce by
    bounce (each pass makes the forward wave exact over 2·Td more). Returns the forward wave f at
    the near end, e(t) = f(t − Td), the reflected b(t) = b(e(t)) and r(t) = b(t − Td); the near
    end is (2/3)·(Vs + r) and the far end e + b (Rs = 25 Ω, Z0 = 50 Ω: f = (2/3)·Vs − r/3)."""
    corners = (source.t0_s, source.t0_s + source.rise_s)          # a Step with a linear edge
    ts = np.unique(np.concatenate([[0.0, end_s], [t for t in corners if 0.0 < t < end_s]]))
    vs = source.at(ts)
    rest_b = float(reflected_wave_v(np.array([0.0]))[0])
    f = (ts, 2 / 3 * vs - rest_b / 3)
    for _ in range(math.ceil(end_s / (2 * TD)) + 1):
        e = _pwl_shift(*f, TD, end_s)
        b = _pwl_reflect(*e)
        r = _pwl_shift(*b, TD, end_s)
        tt = np.unique(np.concatenate([ts, r[0]]))
        f = (tt, 2 / 3 * np.interp(tt, ts, vs) - np.interp(tt, *r) / 3)
    return {"f": f, "e": e, "b": b, "r": r, "vs": (ts, vs)}


def _corners(t, v):
    """The corners of a piecewise-linear wave: their times and |Δslope| (V/s)."""
    slope = np.diff(v) / np.diff(t)
    return t[1:-1], np.abs(np.diff(slope))


def _local_bound(corner_t, corner_d, t_a, t_b, q):
    """Linear interpolation of a piecewise-linear w between t_a and t_b, read at q: the error is
    Σ Δslope_c·G(q, c) over the corners c in (t_a, t_b), G the interpolation's Green's function,
    (c − t_a)(t_b − q)/(t_b − t_a) for c <= q and (q − t_a)(t_b − c)/(t_b − t_a) for c > q (>= 0,
    largest at c = q: θ(1 − θ)·h, θ the fractional position). Bounded by Σ |Δslope_c|·G."""
    out = np.zeros(len(q))
    first = np.searchsorted(corner_t, t_a, side="right")
    last = np.searchsorted(corner_t, t_b, side="left")
    for k in np.flatnonzero(last > first):
        c, d = corner_t[first[k]:last[k]], corner_d[first[k]:last[k]]
        span = t_b[k] - t_a[k]
        g = np.where(c <= q[k], (c - t_a[k]) * (t_b[k] - q[k]), (q[k] - t_a[k]) * (t_b[k] - c)) / span
        out[k] = float(np.sum(d * g))
    return out


def interpolation_bounds(times_s, waves):
    """Per recorded sample, the analytic bound of |run − exact| at the near and far ends, for a
    run whose solves are its grid times (no jumps: no sub-steps), the line reading its history
    at q = t − Td between the samples around it with the later one's weight θ (as ``tline.py``).

    Far end at t_k: the line gives ê = (1 − θ)·f̂(t_a) + θ·f̂(t_b) (f̂ the run's forward-wave
    samples), so |ê − e(t_k)| <= ε_e = L_f + (1 − θ)·ε_f(t_a) + θ·ε_f(t_b), L_f the local bound
    of :func:`_local_bound` from f's corners and θ (the slope changes of the edge as it is
    reflected and transmitted, and the fractional delay). The table is monotone (g >= 0 on every
    segment, asserted), so the far end clamp_root_v(2ê) is monotone in ê: its error is at most the
    larger of |root(2(e ± ε_e)) − root(2e)|. The reflected wave b = root(2e) − e has slope s − 1
    with s = 2/(1 + g·Z0) in (0, 2], |s − 1| <= 1, so ε_b = ε_e. Near end: r̂ from b̂ the same
    way, ε_r = L_b + (1 − θ)·ε_b(t_a) + θ·ε_b(t_b); v1 = (2/3)·(Vs + r̂) and f̂ = (2/3)·Vs − r̂/3
    (Vs sampled exactly), so ε_v1 = (2/3)·ε_r and ε_f = ε_r/3. Samples before the first arrival
    read the rest state on both sides (no error). Returns {"n1": ε_v1, "f": far-end bound}."""
    assert np.all(np.diff(DIODE_I) >= 0.0) and np.all(np.diff(DIODE_V) > 0.0)
    t = np.asarray(times_s, dtype=float)
    n = len(t)
    q = t - TD
    lo = np.clip(np.searchsorted(t, q, side="right") - 1, 0, n - 1)
    hi = np.minimum(lo + 1, n - 1)
    span = t[hi] - t[lo]
    theta = np.clip(np.divide(q - t[lo], span, out=np.zeros(n), where=span > 0), 0.0, 1.0)
    q_eff = t[lo] + theta * span                       # where the line actually reads
    local_f = _local_bound(*_corners(*waves["f"]), t[lo], t[hi], q_eff)
    local_b = _local_bound(*_corners(*waves["b"]), t[lo], t[hi], q_eff)
    e_exact = np.interp(t, *waves["e"])
    eps_f, eps_b = np.zeros(n), np.zeros(n)
    far, near = np.zeros(n), np.zeros(n)
    for k in range(n):
        a, z, th = lo[k], hi[k], theta[k]
        eps_e = local_f[k] + (1 - th) * eps_f[a] + th * eps_f[z]
        e = e_exact[k]
        root = clamp_root_v(np.array([2 * (e - eps_e), 2 * e, 2 * (e + eps_e)]))
        far[k] = max(root[2] - root[1], root[1] - root[0])
        eps_b[k] = eps_e
        eps_r = local_b[k] + (1 - th) * eps_b[a] + th * eps_b[z]
        near[k] = 2 / 3 * eps_r
        eps_f[k] = eps_r / 3
    return {"n1": near, "f": far}


def test_exact_clamp_waves_agree_with_the_bounce_recursion():
    """The two exact solutions of the clamp circuit agree: their composition in time is built
    independently (piecewise-linear functions here, the pointwise bounce recursion of
    :func:`exact_clamp_line`); the table root, clamp_root_v, is shared (checked against brentq by
    :func:`test_exact_clamp_line_reproduces_the_brentq_plateau`)."""
    source = Step(0.0, VS_V, rise_s=EDGE_S)
    w = exact_clamp_waves(source, 10 * TD)
    t = np.linspace(0.0, 10 * TD, 20001)
    near, far = exact_clamp_line(t, source)
    assert np.max(np.abs((2 / 3) * (source.at(t) + np.interp(t, *w["r"])) - near)) <= 1e-9
    assert np.max(np.abs(np.interp(t, *w["e"]) + np.interp(t, *w["b"]) - far)) <= 1e-9


@pytest.mark.parametrize("h, n_steps", [
    pytest.param(EDGE_S / 20, 2000, id="h-5ps-t_r-over-20"),
    pytest.param(4.7e-12, 2128, id="h-4.7ps-non-commensurate")])
def test_gate_clamp_at_the_far_end_of_an_open_line(h, n_steps, si_row):
    """The binding clamp gate: 0 → 5 V with a 100 ps linear edge, at h and h/2 (stop a multiple of
    h, so the h/2 run holds every h sample, about 10·Td). Converges at every solve; the far end
    never exceeds the first plateau (the rail plus the table's drop at the line's current, the
    independent root); h vs h/2 within 1 % of the swing at every common sample, at both ends;
    and (fix round 2, coordinator ruling) every near- and far-end sample of both runs within the
    analytic linear-interpolation bound of the exact solution (:func:`interpolation_bounds`; 1e-9 V
    added for the Newton update tolerance NEWTON_UPDATE_TOL_V), which is the range check, per
    sample. At h = 5 ps (h | Td, every corner of the waves on a sample time) the bound is 0 up to
    rounding: every sample equals the exact solution. At 4.7 ps it is what the line's linear
    interpolation may add, and nothing else may: a wrong weight (hold, nearest sample, θ²) or a
    Newton stopped early exceeds it by tens of mV (task-0.1c report, fix round 2)."""
    source = Step(0.0, VS_V, rise_s=EDGE_S)
    coarse, fine, diffs, swings = clamp_runs(h, n_steps * h, source)
    plateau = first_plateau_v()
    waves = exact_clamp_waves(source, n_steps * h)
    report = {}
    for name, res in (("h", coarse), ("h/2", fine)):
        assert res.n_solves == len(res.times_s) - 1                    # grid solves only, no jumps
        t = res.times_s
        exact = {"n1": (2 / 3) * (source.at(t) + np.interp(t, *waves["r"])),
                 "f": np.interp(t, *waves["e"]) + np.interp(t, *waves["b"])}
        bound = interpolation_bounds(t, waves)
        for p in exact:
            err = np.abs(res.node_voltages_v[p] - exact[p])
            worst = int(np.argmax(err - bound[p]))
            report[(name, p)] = (float(err.max()), float(bound[p].max()), float(err[worst] - bound[p][worst]))
            assert np.all(err <= bound[p] + 1e-9), (name, p, t[worst], err[worst], bound[p][worst])
        assert res.node_voltages_v["f"].max() <= plateau * (1 + 1e-9)
    pct = {p: 100 * diffs[p] / swings[p] for p in diffs}
    print(f"\nclamp gate, 100 ps edge, h = {h:g} s: h vs h/2 max diff {diffs} V, as % of swing "
          f"{pct}; far max {coarse.node_voltages_v['f'].max():.12g} V "
          f"(bound: first plateau {plateau:.12g} V); per run and end (max |run − exact|, max bound, "
          f"max of |run − exact| − bound) V: {report}; Newton iterations {coarse.newton_iterations}/"
          f"{fine.newton_iterations} (max per solve {coarse.newton_max_iterations}/"
          f"{fine.newton_max_iterations}), factorizations {coarse.n_factorizations}/{fine.n_factorizations}")
    for p in diffs:
        si_row("0.1c-clamp-h-half", diffs[p], 0.01 * swings[p], case=f"100 ps edge, h {h * 1e12:g} ps")
        assert diffs[p] <= 0.01 * swings[p]


def test_gate_clamp_ideal_step_at_a_commensurate_h(si_row):
    """The ideal 0 → 5 V step at h = 50 ps (h | Td; coordinator ruling: an ideal step through a line
    is checked at a commensurate h only, see the declared arrival artefact in ``transient.py``,
    "Nonlinear devices"). The plateau samples (more than h/2 from the arrivals) equal the
    independent root, every sample equals the exact solution's left limit (the run takes a jump's
    left limit at its instant; the oracle is evaluated 1e-18 s before each sample: far above the
    rounding of its chained time subtractions, about 1e-24 s at 10 ns, far below the step),
    the far end stays at or below the plateau, and h vs h/2 agree within 1 % of the swing."""
    source = Step(0.0, VS_V)
    coarse, fine, diffs, swings = clamp_runs(CLAMP_H, 10 * TD, source)
    plateau = first_plateau_v()
    far, t = coarse.node_voltages_v["f"], coarse.times_s
    on_plateau = (t > TD + CLAMP_H / 2) & (t < 3 * TD - CLAMP_H / 2)
    plateau_err = relative_error(far[on_plateau], np.full(on_plateau.sum(), plateau))
    exact = dict(zip(("n1", "f"), exact_clamp_line(t - 1e-18, source)))
    off = max(float(np.max(np.abs(coarse.node_voltages_v[p] - exact[p]))) for p in exact)
    print(f"\nclamp gate, ideal step, h = {CLAMP_H:g} s: far-end first plateau "
          f"{far[on_plateau][0]:.12g} V vs "
          f"independent root {plateau:.12g} V (rel {plateau_err:.3g}); every sample vs the exact solution "
          f"{off:.3g} V; h vs h/2 max diff {diffs} V; Newton iterations {coarse.newton_iterations} (max per "
          f"solve {coarse.newton_max_iterations}), factorizations {coarse.n_factorizations}")
    si_row("0.1c-clamp-plateau", plateau_err, 1e-9, case="ideal step, h 50 ps")
    assert plateau_err <= 1e-9
    si_row("0.1c-clamp-exact", off, 1e-9, case="ideal step, h 50 ps")
    assert off <= 1e-9
    assert far.max() <= plateau * (1 + 1e-9) and fine.node_voltages_v["f"].max() <= plateau * (1 + 1e-9)
    assert far.min() >= -1e-9
    for p in diffs:
        si_row("0.1c-clamp-h-half", diffs[p], 0.01 * swings[p], case="ideal step, h 50 ps")
        assert diffs[p] <= 0.01 * swings[p]


def test_declared_clamp_behind_a_capacitor_alternates_undamped():
    """Declared limitation (transient.py, "Nonlinear devices"; coordinator ruling: no damping in
    0.1c): the clamp gate with 1 pF from the far end to ground. The conducting clamp and the
    capacitor are a very stiff mode (τ = C/(g_diode + 1/Z0) ≈ 0.22 ps, h/τ ≈ 230 at h = 50 ps) and
    the ideal step arrives through the line without BE damping, so the far end alternates around
    the plateau (measured: 34 sign changes above 1 mV, at most 3.4 mV above the exact plateau,
    0.08 % of the swing). Pinned loosely: it alternates, and stays within 0.5 % of the swing above
    the plateau."""
    res = tr.simulate(clamp_circuit((Capacitor("CC", "f", "0", 1e-12),)), step_s=CLAMP_H, stop_s=10 * TD)
    far, t = res.node_voltages_v["f"], res.times_s
    plateau = first_plateau_v()
    dev = far[(t > TD + 0.2e-9) & (t < 3 * TD - CLAMP_H / 2)] - plateau
    signs = np.sign(dev[np.abs(dev) > 1e-3])
    alternations = int(np.sum(signs[1:] != signs[:-1]))
    excess = far.max() - plateau
    swing = far.max() - far.min()
    print(f"\nclamp behind 1 pF at h = {CLAMP_H:g} s: {alternations} sign changes above 1 mV, far end "
          f"{1e3 * excess:.3g} mV above the plateau ({100 * excess / swing:.3g} % of swing)")
    assert alternations >= 10
    assert excess <= 0.005 * swing


# ---------------------------------------------------------- gate 4: a Newton that cannot converge

def test_gate_newton_that_cannot_converge_raises_with_time_and_node(si_row):
    si_row("0.1c-no-converge", case="V-shaped table, no root")
    h = 1e-12
    c = Circuit(nodes=["n"], probes=["n"], elements=[
        CurrentSource("I1", "0", "n", Step(0.5, 0.0, t0_s=5 * h, rise_s=h)),   # 0.5 A, 0 A from 6h
        TableConductance("GV", "n", "0", (-1.0, 0.0, 1.0), (1.01, 0.01, 1.01))])
    with pytest.raises(tr.ConvergenceError) as info:
        tr.simulate(c, step_s=h, stop_s=20 * h)
    msg = str(info.value)
    print(f"\nnon-convergence: {msg}")
    assert isinstance(info.value, CircuitError)
    assert "t = 6e-12 s" in msg
    assert "'n'" in msg and "'GV'" in msg
    assert f"{tr.NEWTON_MAX_ITERATIONS} iterations" in msg


@pytest.mark.parametrize("source_v, converges", [(99.0, True), (101.0, False)])
def test_newton_travel_per_solve_is_capped_and_the_error_names_the_cap(source_v, converges):
    """Fix round 2 (re-review minor 2): each iteration moves a nonlinear element's voltage by at
    most NEWTON_VOLTAGE_LIMIT_V and a solve has NEWTON_MAX_ITERATIONS, so an element whose voltage
    must travel more than their product (50 V) in one solve cannot converge, even a linear table.
    A 2-point table equal to 100 Ω behind 100 Ω, operating point from 0 V: 99 V puts 49.5 V on it
    (converges, the last of the 100 iterations the full step), 101 V puts 50.5 V (raises, and the
    error names the cap instead of the table's shape)."""
    c = Circuit(nodes=["s", "m"], probes=["m"], elements=[
        VoltageSource("VS", "s", "0", Dc(source_v)), Resistor("R1", "s", "m", 100.0),
        TableConductance("G", "m", "0", (-1.0, 1.0), (-0.01, 0.01))])
    if converges:
        res = tr.simulate(c, step_s=1e-12, stop_s=2e-12)
        assert float(np.max(np.abs(res.node_voltages_v["m"] - source_v / 2))) <= 1e-9 * source_v
        return
    with pytest.raises(tr.ConvergenceError) as info:
        tr.simulate(c, step_s=1e-12, stop_s=2e-12)
    msg = str(info.value)
    travel = tr.NEWTON_MAX_ITERATIONS * tr.NEWTON_VOLTAGE_LIMIT_V
    assert f"{travel:g} V" in msg and "voltage limit" in msg, msg


# ------------------------------------------- fix round 1: no Newton cycle on a monotone table

IBIS_PD_V = (-5.0, -0.7, 0.0, 0.5, 0.7, 10.0)       # steep clamp below 0, 10 Ω triode, flat saturation
IBIS_PD_I = (-3.0, -0.002, 0.0, 0.05, 0.055, 0.055 + 9.3e-3)


SAT_V = (-5.0, -0.1, 0.1, 5.0)                     # 0.1 S for |V| < 0.1 V, flat ±10 mA beyond: monotone,
SAT_I = (-0.01, -0.01, 0.01, 0.01)                 # passive (I·V >= 0), one root in any resistive circuit


def sat_current(v):
    return float(np.interp(v, SAT_V, SAT_I))


def sat_root(thevenin_v, r_ohm):
    """The table's voltage behind a Thevenin source: root of (Vth − V)/R = I(V), by brentq."""
    return brentq(lambda v: (thevenin_v - v) / r_ohm - sat_current(v), -5.0, 5.0, xtol=1e-15,
                  rtol=4 * np.finfo(float).eps)


@pytest.mark.parametrize("limit_v", [tr.NEWTON_VOLTAGE_LIMIT_V, 1e9], ids=["limit-on", "limit-off"])
@pytest.mark.parametrize("r_ohm, v_hi, v_lo", [(100.0, 1.25, 0.0), (30.0, 0.55, 0.0), (100.0, 1.25, 0.05)])
def test_newton_converges_on_a_monotone_saturating_table_behind_a_resistor(monkeypatch, limit_v, r_ohm,
                                                                          v_hi, v_lo):
    """Fix round 1 (review Important 3): from the flat part of the table (the operating point at
    v_hi), plain Newton sends the iterate across the steep middle to the other flat part and back,
    and the 0.5 V voltage limit only shortens that 2-cycle; both raised before backtracking was
    added. The divider is memoryless, so every sample equals the independently solved root."""
    monkeypatch.setattr(tr, "NEWTON_VOLTAGE_LIMIT_V", limit_v)
    h = 1e-12
    c = Circuit(nodes=["s", "m"], probes=["m"], elements=[
        VoltageSource("VS", "s", "0", Step(v_hi, v_lo, t0_s=5 * h)), Resistor("R1", "s", "m", r_ohm),
        TableConductance("G", "m", "0", SAT_V, SAT_I)])
    res = tr.simulate(c, step_s=h, stop_s=20 * h)
    v, t = res.node_voltages_v["m"], res.times_s
    ref = np.where(t <= 5 * h * (1 + 1e-12), sat_root(v_hi, r_ohm), sat_root(v_lo, r_ohm))
    print(f"\nsaturating table, {r_ohm:g} Ω, {v_hi:g} → {v_lo:g} V, limit {limit_v:g} V: v {v[0]:.6g} → "
          f"{v[-1]:.6g} V (roots {ref[0]:.6g} / {ref[-1]:.6g}); Newton max {res.newton_max_iterations} per "
          f"solve, {res.newton_iterations} in all")
    assert float(np.max(np.abs(v - ref))) <= 1e-9 * max(abs(v_hi), 1.0)
    assert res.newton_max_iterations < tr.NEWTON_MAX_ITERATIONS


@pytest.mark.parametrize("r_ohm", [1e3, 1e4, 1e5])
def test_newton_converges_behind_large_resistors_with_the_voltage_limit(r_ohm):
    """The divider of the test above with the source scaled to keep the start on the flat part
    (v_hi = 0.25 V + R·10 mA): plain Newton's step across the table is about R·20 mA, 2 kV at
    100 kΩ. With the 0.5 V limit the backtracking needs one halving; without it, 100 kΩ needs more
    than the bounded halvings and raises (declared in ``transient.py``, "Voltage-step limiting")."""
    h = 1e-12
    v_hi = 0.25 + r_ohm * 0.01
    c = Circuit(nodes=["s", "m"], probes=["m"], elements=[
        VoltageSource("VS", "s", "0", Step(v_hi, 0.0, t0_s=5 * h)), Resistor("R1", "s", "m", r_ohm),
        TableConductance("G", "m", "0", SAT_V, SAT_I)])
    res = tr.simulate(c, step_s=h, stop_s=20 * h)
    v, t = res.node_voltages_v["m"], res.times_s
    ref = np.where(t <= 5 * h * (1 + 1e-12), sat_root(v_hi, r_ohm), sat_root(0.0, r_ohm))
    print(f"\nsaturating table behind {r_ohm:g} Ω, {v_hi:g} → 0 V: Newton max {res.newton_max_iterations} "
          f"per solve")
    assert float(np.max(np.abs(v - ref))) <= 1e-9
    assert res.newton_max_iterations < tr.NEWTON_MAX_ITERATIONS


def test_newton_from_a_table_point_toward_its_lower_slope():
    """The operating point sits exactly on a table point, (0 V, 0 A) of the IBIS-like pulldown, where
    the Jacobian takes the slope above (0.1 S); the source then steps to −1 V, so the solve heads
    to the side below, whose slope differs (2.9 mS, then 0.70 S beyond −0.7 V). Converges to the
    brentq root."""
    h = 1e-12
    c = Circuit(nodes=["s", "m"], probes=["m"], elements=[
        VoltageSource("VS", "s", "0", Step(0.0, -1.0, t0_s=5 * h)), Resistor("R1", "s", "m", Z0),
        TableConductance("PD", "m", "0", IBIS_PD_V, IBIS_PD_I)])
    res = tr.simulate(c, step_s=h, stop_s=20 * h)
    root = brentq(lambda v: (-1.0 - v) / Z0 - float(np.interp(v, IBIS_PD_V, IBIS_PD_I)), -5.0, 0.0,
                  xtol=1e-15, rtol=4 * np.finfo(float).eps)
    v = res.node_voltages_v["m"]
    print(f"\nfrom the (0, 0) table point to {root:.6g} V: Newton max {res.newton_max_iterations} per solve")
    assert v[0] == pytest.approx(0.0, abs=1e-12)
    assert abs(v[-1] - root) <= 1e-9 and res.newton_max_iterations < tr.NEWTON_MAX_ITERATIONS


def line_end_samples(v_before, v_after, c_f, h, n_arrival, n):
    """Far end of the line-end case at the grid samples, solved without the engine: before the
    arrival the DC state (capacitor current 0); from the sample after it the line is the source
    E2 = w1(t − Td) = v_after behind Z0 (matched source: w1 = Vs at every near-end solve, and the
    far end's queries land on them as h divides Td), and each trapezoidal step of the far node
    is the root, by brentq, of (E2 − v')/Z0 = I(v') + (2C/h)·(v' − v) − i_C, i_C the capacitor's
    current at the previous sample (the trapezoidal companion), the root unique as both sides are
    monotone in v'."""
    out = np.empty(n)
    v, i_c = sat_root(v_before, Z0), 0.0
    out[:n_arrival + 1] = v
    g_c = 2 * c_f / h
    for k in range(n_arrival + 1, n):
        v_new = brentq(lambda u, hist=g_c * v + i_c: (v_after - u) / Z0 - sat_current(u) - (g_c * u - hist),
                       -5.0, 5.0, xtol=1e-15, rtol=4 * np.finfo(float).eps)
        i_c = g_c * (v_new - v) - i_c
        v = v_new
        out[k] = v
    return out


@pytest.mark.parametrize("limit_v", [tr.NEWTON_VOLTAGE_LIMIT_V, 1e9], ids=["limit-on", "limit-off"])
@pytest.mark.parametrize("c_pf", [0.0, 0.1])
@pytest.mark.parametrize("h", [10e-12, 50e-12])
@pytest.mark.parametrize("v_lo", [0.0, 0.05])
def test_newton_converges_on_a_monotone_saturating_table_at_a_line_end(monkeypatch, limit_v, c_pf, h, v_lo):
    """The same table at the far end of a 50 Ω line from a matched 50 Ω source stepping 0.75 V →
    v_lo at 0.1 ns, 0 or 0.1 pF at the far end. The arrival at 1.1 ns is not BE-damped (declared),
    so with 0.1 pF the far end alternates in the trapezoidal rule's stiff mode (τ = 0.83 ps on the
    steep middle) while it decays. Raised before backtracking. Every sample equals the far node's
    own trapezoidal recursion solved by brentq (:func:`line_end_samples`), which never runs the
    engine's Newton."""
    monkeypatch.setattr(tr, "NEWTON_VOLTAGE_LIMIT_V", limit_v)
    t0 = 0.1e-9
    el = [VoltageSource("VS", "s", "0", Step(0.75, v_lo, t0_s=t0)), Resistor("RS", "s", "n1", Z0),
          TLine("T1", "n1", "f", Z0, TD), TableConductance("G", "f", "0", SAT_V, SAT_I)]
    if c_pf:
        el.append(Capacitor("CF", "f", "0", c_pf * 1e-12))
    res = tr.simulate(Circuit(nodes=["s", "n1", "f"], probes=["f"], elements=el), step_s=h, stop_s=4e-9)
    v = res.node_voltages_v["f"]
    ref = line_end_samples(0.75, v_lo, c_pf * 1e-12, h, round((t0 + TD) / h), len(v))
    dev = float(np.max(np.abs(v - ref)))
    print(f"\nsaturating table at a line end, {c_pf:g} pF, h {h:g} s, 0.75 → {v_lo:g} V, "
          f"limit {limit_v:g} V: "
          f"far end {v[0]:.6g} → {v[-1]:.6g} V (root {sat_root(v_lo, Z0):.6g} V), max deviation from the "
          f"recursion {dev:.3g} V; Newton max {res.newton_max_iterations} per solve")
    assert dev <= 1e-9
    assert res.newton_max_iterations < tr.NEWTON_MAX_ITERATIONS


@pytest.mark.parametrize("h", [5e-12, 37e-12])
@pytest.mark.parametrize("c_pf", [0.0, 0.1, 1.0])
def test_ibis_like_pulldowns_at_a_line_end_still_converge(h, c_pf):
    """The review's 24 IBIS-like probes (3 C_comp × 4 far-end steps × 2 h): a pulldown table with a
    steep clamp below 0 V, a 10 Ω triode region and a flat saturation, at the end of a 50 Ω line
    hit by ideal steps. They converged before backtracking was added and must still."""
    for v0, v1 in ((5.0, 0.0), (5.0, 1.5), (0.0, 5.0), (3.3, 0.8)):
        el = [VoltageSource("VS", "s", "0", Step(v0, v1, t0_s=0.1e-9)), Resistor("RS", "s", "n1", Z0),
              TLine("T1", "n1", "pad", Z0, TD), TableConductance("PD", "pad", "0", IBIS_PD_V, IBIS_PD_I)]
        if c_pf:
            el.append(Capacitor("CC", "pad", "0", c_pf * 1e-12))
        circuit = Circuit(nodes=["s", "n1", "pad"], probes=["pad"], elements=el)
        res = tr.simulate(circuit, step_s=h, stop_s=6e-9)
        print(f"\nIBIS-like pulldown, C_comp {c_pf:g} pF, {v0:g} → {v1:g} V, h {h:g} s: Newton max "
              f"{res.newton_max_iterations} per solve, {res.newton_iterations} in all")
        assert res.newton_max_iterations < tr.NEWTON_MAX_ITERATIONS


# ------------------------------------------------------------------------------- engine mechanics

class Spy:
    """Test-only IR element on one node: counts the step hooks the engine calls."""

    def __init__(self, name, node):
        self.name, self.node = name, node

    def terminals(self):
        return (self.node,)

    def dc_edges(self):
        return ()

    def problems(self):
        return []


class SpyDevice(tr.Device):
    has_step_hooks = True
    last = None

    def bind(self, node_index, first_branch):
        SpyDevice.last = self
        self.rhs_times, self.commit_times = [], []

    def rhs(self, b, t_s, kind):
        self.rhs_times.append(t_s)

    def commit(self, x, t_s, on_grid):
        self.commit_times.append(t_s)


def test_each_hooked_device_gets_one_rhs_and_one_commit_per_accepted_solve(monkeypatch):
    monkeypatch.setitem(tr._DEVICES, Spy, SpyDevice)
    monkeypatch.setattr(SpyDevice, "last", None)
    base = clamp_circuit()
    c = Circuit(nodes=base.nodes, probes=base.probes, elements=[*base.elements, Spy("SPY", "f")])
    res = tr.simulate(c, step_s=CLAMP_H, stop_s=4 * TD)
    spy = SpyDevice.last
    assert res.newton_max_iterations >= 3 and res.newton_iterations > res.n_solves + 1
    assert len(spy.rhs_times) == res.n_solves
    assert len(spy.commit_times) == res.n_solves + 1               # the operating point included
    assert spy.commit_times[0] == 0.0 and spy.commit_times[1:] == spy.rhs_times


def test_linear_circuit_takes_the_linear_path():
    c = Circuit(nodes=["in", "out"], probes=["out"], elements=[
        VoltageSource("V1", "in", "0", Step(0.0, 1.0)), Resistor("R1", "in", "out", 50.0),
        Capacitor("C1", "out", "0", 10e-12)])
    res = tr.simulate(c, step_s=5e-12, stop_s=1e-9)
    assert res.newton_iterations == 0 and res.n_factorizations == 3
    assert not any("Newton" in a for a in res.assumptions)


def test_clamp_at_a_node_through_sub_steps_and_split_pieces():
    """Newton at the BE sub-steps and the split pieces of a jump in the last sub-step: an ideal
    0 → 5 V step behind 50 Ω into 10 pF clamped to the 3.3 V rail. The node never exceeds the rail
    plus the table's drop at the largest possible clamp current (5 V − 3.3 V)/50 Ω, and runs at h
    and h/2 agree within 1 % of the swing."""
    h = 10e-12

    def run(step):
        c = Circuit(nodes=["s", "f", "rail"], probes=["f"], elements=[
            VoltageSource("VS", "s", "0", Step(0.0, VS_V, t0_s=(5 + 15.5 / 16) * h)),
            Resistor("RS", "s", "f", 50.0), Capacitor("CF", "f", "0", 10e-12),
            VoltageSource("VR", "rail", "0", Dc(RAIL_V)),
            TableConductance("DCLAMP", "f", "rail", DIODE_V, DIODE_I)])
        return tr.simulate(c, step_s=step, stop_s=3e-9)

    coarse, fine = run(h), run(h / 2)
    assert any("1 jump(s) fall inside the last sub-step" in a for a in coarse.assumptions)
    i_max = (VS_V - RAIL_V) / 50.0
    v_max = RAIL_V + brentq(lambda v: table_current(v)[0] - i_max, 0.0, 1.0, xtol=1e-15)
    v = coarse.node_voltages_v["f"]
    diff = float(np.max(np.abs(v - fine.node_voltages_v["f"][::2])))
    print(f"\nclamped RC: max {v.max():.6g} V (bound {v_max:.6g} V), final {v[-1]:.6g} V, h vs h/2 "
          f"{diff:.3g} V ({100 * diff / (v.max() - v.min()):.3g} % of swing), Newton max "
          f"{coarse.newton_max_iterations} per solve")
    assert v.max() <= v_max * (1 + 1e-9) and v.min() >= -1e-9
    assert diff <= 0.01 * (v.max() - v.min())


def test_jump_of_k_is_listed_and_damped():
    """A value jump of k(t) (two PWL points at one time) is listed in the run's jumps like a
    source's and BE-damped; the divider follows k on both sides of it."""
    t_j = 0.5e-9
    k = Pwl((t_j, t_j), (1.0, 3.0))
    c = Circuit(nodes=["s", "m"], probes=["m"], elements=[
        VoltageSource("VS", "s", "0", Dc(2.0)), Resistor("R1", "s", "m", 100.0),
        TableConductance("G1", "m", "0", (-1.0, 1.0), (-0.01, 0.01), k=k)])
    res = tr.simulate(c, step_s=10e-12, stop_s=1e-9)
    assert res.jumps_s == pytest.approx((t_j,), rel=EXACT, abs=0.0) and res.be_intervals == 1
    assert relative_error(res.node_voltages_v["m"], 2.0 / (1.0 + k.at(res.times_s))) <= 1e-9
    assert any("k(t)" in a and "jump" in a for a in res.assumptions)


RC_R_OHM, RC_C_F, RC_VS_V = 100.0, 2e-12, 1.0


def k_jump_rc(t_j, h, n_after=6):
    """1 V behind 100 Ω into 2 pF and the table k(t)·V/100 Ω, k: 1 → 3 at ``t_j``."""
    c = Circuit(nodes=["s", "m"], probes=["m"], elements=[
        VoltageSource("VS", "s", "0", Dc(RC_VS_V)), Resistor("R1", "s", "m", RC_R_OHM),
        Capacitor("C1", "m", "0", RC_C_F),
        TableConductance("G1", "m", "0", (-1.0, 1.0), (-0.01, 0.01), k=Pwl((t_j, t_j), (1.0, 3.0)))])
    k_grid = max(round(t_j / h), 0)
    return tr.simulate(c, step_s=h, stop_s=(k_grid + n_after) * h), k_grid


def rc_jump_samples(h, k_grid, n):
    """The engine's documented scheme for a jump taken at the grid time k_grid·h, solved in closed
    form (no waveform evaluated): the sample at k_grid·h has k before the jump (v = 0.5 V, the
    steady state of k = 1); the next interval is 16 BE sub-steps of h/16, each multiplying the
    distance to the new steady state v∞ = 0.25 V by 1/(1 + (h/16)/τ), τ = C/(1/R + 3/100 Ω);
    trapezoidal steps of h follow, each a factor (2 − h/τ)/(2 + h/τ) (the BE sub-steps leave the
    capacitor current consistent with KCL, so the trapezoidal recursion starts clean)."""
    g = 1 / RC_R_OHM + 3.0 / 100.0
    v_inf, tau = RC_VS_V / RC_R_OHM / g, RC_C_F / g
    v0 = RC_VS_V / (1 + 1.0)
    out = np.full(n, v0)
    j = np.arange(n) - k_grid
    after = j >= 1
    be = (1 / (1 + h / 16 / tau)) ** 16
    trap = (2 - h / tau) / (2 + h / tau)
    out[after] = v_inf + (v0 - v_inf) * be * trap ** (j[after] - 1)
    return out


@pytest.mark.parametrize("h", [25e-12, 50e-12, 100e-12])
def test_k_jump_at_a_decimal_time_is_taken_at_its_grid_time_whatever_the_rounding(h):
    """Fix round 1 (review Important 1): k jumps at t_j = n·0.1 ns as typed (n = 0 … 100), each on a
    grid time k·h but a fifth of them an ulp below k·h as floats. The engine's guarantee for a
    snapped jump (the solve at k·h samples the value before it) must hold for k as for a source:
    the RC node follows the closed-form recursion of the scheme with the jump at k·h, which never
    evaluates k (before the fix, 0.7e-9 at 50 ps was 83 mV off at 14·h)."""
    worst, below = 0.0, 0
    for n in range(0, 101):
        t_j = float(f"{n}e-10")
        res, k_grid = k_jump_rc(t_j, h)
        below += t_j < k_grid * h
        v = res.node_voltages_v["m"]
        err = float(np.max(np.abs(v - rc_jump_samples(h, k_grid, len(v)))))
        worst = max(worst, err)
        assert err <= 1e-12, (t_j, err)
    print(f"\nk jump at n·0.1 ns, h = {h:g} s: {below} of 101 lie below their grid time; max deviation "
          f"from the closed form {worst:.3g} V (swing 0.25 V)")
    assert below > 0                                     # the rounding case is actually exercised


@pytest.mark.parametrize("t_j", [0.0, -1e-22, -0.5 * tr.GRID_TOL * 50e-12])
def test_k_jump_at_or_just_below_zero_leaves_the_operating_point_before_it(t_j):
    """A k jump at t = 0, or within the snapping tolerance below it, is taken at t = 0: the operating
    point uses k before the jump (v = 0.5 V, not the 0.25 V of k = 3) and the BE sub-steps of the
    first interval follow."""
    h = 50e-12
    res, k_grid = k_jump_rc(t_j, h)
    v = res.node_voltages_v["m"]
    assert k_grid == 0 and res.jumps_s == (0.0,) and res.be_intervals == 1
    assert abs(v[0] - 0.5) <= 1e-12
    assert float(np.max(np.abs(v - rc_jump_samples(h, 0, len(v))))) <= 1e-12


@pytest.mark.parametrize("first", [0.0, -1e-22])
def test_k_is_sampled_exactly_like_a_current_source(first):
    """A flat table (I = 10 mA at every V) scaled by k(t) is the current source 10 mA·k(t). Its k
    jumps fall: at or just below t = 0, an ulp below a grid time (0.7e-9 at h = 50 ps), inside a
    sub-step that does not end on a grid time (its mean), inside the last sub-step before a grid
    time (split), with ramps between. Driving an RC node, the table and the current source must
    give the same run to rounding: one jump policy for both."""
    h = 50e-12
    t_mid = 20 * h + 0.3 * h / 16                       # inside the first sub-step of an interval
    t_last = 30 * h + 15.5 / 16 * h                     # inside the last sub-step before 31·h
    times = (first, first, 0.7e-9, 0.7e-9, t_mid, t_mid, t_last, t_last, 2.5e-9)
    k_levels = (1.0, 2.0, 2.5, 0.5, 1.0, 3.0, 3.0, 1.5, 2.0)

    def run(load):
        c = Circuit(nodes=["s", "m"], probes=["m"], elements=[
            VoltageSource("VS", "s", "0", Dc(RC_VS_V)), Resistor("R1", "s", "m", RC_R_OHM),
            Capacitor("C1", "m", "0", RC_C_F), load])
        return tr.simulate(c, step_s=h, stop_s=3e-9)

    table = run(TableConductance("GK", "m", "0", (-10.0, 10.0), (0.01, 0.01), k=Pwl(times, k_levels)))
    source = run(CurrentSource("IK", "m", "0", Pwl(times, tuple(0.01 * k for k in k_levels))))
    v_t, v_s = table.node_voltages_v["m"], source.node_voltages_v["m"]
    diff = float(np.max(np.abs(v_t - v_s)))
    print(f"\nflat table × k(t) vs current source 10 mA·k(t), first jump at {first:g} s: max diff "
          f"{diff:.3g} V over a swing of {v_s.max() - v_s.min():.3g} V; jumps {table.jumps_s}")
    assert table.jumps_s == source.jumps_s and table.be_intervals == source.be_intervals
    assert table.n_solves == source.n_solves
    assert any("1 jump(s) fall inside the last sub-step" in a for a in table.assumptions)
    assert diff <= 1e-12


def test_extrapolation_is_declared_and_its_use_warned():
    table = TableConductance("RL", "f", "0", (-0.05, 0.05), (-0.0005, 0.0005))
    res = tr.simulate(loaded_line(table, "0"), step_s=G1_H, stop_s=3 * TD)
    assert any("extrapolated linearly" in a for a in res.assumptions)
    warned = [w for w in res.warnings if "'RL'" in w]
    assert warned and "outside its table" in warned[0]
    inside = TableConductance("RL", "f", "0", (-10.0, 10.0), (-0.1, 0.1))
    assert not any("outside its table" in w for w in
                   tr.simulate(loaded_line(inside, "0"), step_s=G1_H, stop_s=3 * TD).warnings)


def pulsed_line(load):
    """``loaded_line`` driven by two 0 -> 3.3 V -> 0 pulses (100 ps ramps), so the far end leaves a
    +-0.5 V table and comes back to it, twice."""
    pulse = Pwl((1e-9, 1.1e-9, 2.5e-9, 2.6e-9, 6e-9, 6.1e-9, 7.5e-9, 7.6e-9),
                (0.0, 3.3, 3.3, 0.0, 0.0, 3.3, 3.3, 0.0))
    return Circuit(nodes=["s", "n1", "f"], probes=["n1", "f"], elements=[
        VoltageSource("VS", "s", "0", pulse), Resistor("RS", "s", "n1", 25.0), TLine("T1", "n1", "f", Z0, TD),
        Capacitor("CF", "f", "0", 1e-12), load])


@pytest.mark.parametrize("pulse", [False, True], ids=["step", "pulse"])
def test_extrapolation_stretches_are_the_solves_outside_the_table(pulse):
    """Step E fix I1: the result lists, per table used outside its points, each stretch of solves
    outside. Reference: the same circuit with the 100 Ohm resistor the 2-point table equals (gate 1,
    within 1e-12 relative): at every grid sample whose |v| is more than 1e-9 V from the table's end
    (1e-9 V is far above the two runs' 1e-12 relative difference, so no sample near the edge is
    misjudged), the sample lies in a stretch exactly when |v| is beyond the end. The range matches the
    warning."""
    end_v, stop_s = (0.5, 12 * TD) if pulse else (0.05, 6 * TD)

    def circuit(load):
        return pulsed_line(load) if pulse else loaded_line(load, "0")
    res = tr.simulate(circuit(TableConductance("RL", "f", "0", (-end_v, end_v), (-end_v / 100, end_v / 100))),
                      step_s=G1_H, stop_s=stop_s)
    ref = tr.simulate(circuit(Resistor("RL", "f", "0", 100.0)), step_s=G1_H,
                      stop_s=stop_s).node_voltages_v["f"]
    (x,) = res.table_extrapolation
    assert (x.element, x.table_first_v, x.table_last_v, x.spans_capped) == ("RL", -end_v, end_v, False)
    v = res.node_voltages_v["f"]
    assert x.v_min_v <= float(v.min()) and x.v_max_v >= float(v.max())
    assert any(f"{x.v_max_v:.6g}" in w for w in res.warnings if "'RL'" in w)
    clear = np.abs(np.abs(ref) - end_v) > 1e-9
    tol = 1e-3 * G1_H                       # far below the h/16 sub-step spacing: no other solve is reached
    within = np.array([any(a - tol <= t <= b + tol for a, b in x.spans_s) for t in res.times_s])
    assert np.array_equal(within[clear], (np.abs(ref) > end_v)[clear])
    assert all(a <= b for a, b in x.spans_s)
    assert all(b < c for (_, b), (c, _) in zip(x.spans_s, x.spans_s[1:]))
    if pulse:
        assert len(x.spans_s) >= 2 and x.spans_s[-1][1] < res.end_s      # it left and came back, twice
    else:
        assert len(x.spans_s) == 1 and x.spans_s[0][1] == pytest.approx(res.end_s, rel=EXACT, abs=0.0)
    inside = tr.simulate(loaded_line(TableConductance("RL", "f", "0", (-10.0, 10.0), (-0.1, 0.1)), "0"),
                         step_s=G1_H, stop_s=3 * TD)
    assert inside.table_extrapolation == ()


def test_extrapolation_stretches_beyond_the_cap_widen_the_last(monkeypatch):
    """Past MAX_EXTRAPOLATION_SPANS the last stretch widens to cover every later one (wider, never
    narrower, than the solves outside), and the record says so."""
    table = TableConductance("RL", "f", "0", (-0.5, 0.5), (-0.005, 0.005))
    (full,) = tr.simulate(pulsed_line(table), step_s=G1_H, stop_s=12 * TD).table_extrapolation
    monkeypatch.setattr(tr, "MAX_EXTRAPOLATION_SPANS", 1)
    (capped,) = tr.simulate(pulsed_line(table), step_s=G1_H, stop_s=12 * TD).table_extrapolation
    assert len(full.spans_s) >= 2 and not full.spans_capped
    assert capped.spans_capped and capped.spans_s == ((full.spans_s[0][0], full.spans_s[-1][1]),)


def test_singular_jacobian_names_the_time_and_the_elements():
    """A node held only by a table whose k(t) is 0 has no conductance at all: the operating point's
    Jacobian is singular, reported with the time and the element (no silent GMIN)."""
    c = Circuit(nodes=["n"], probes=["n"], elements=[
        CurrentSource("I1", "0", "n", Dc(1e-3)),
        TableConductance("G0", "n", "0", (-1.0, 1.0), (-0.01, 0.01), k=Dc(0.0))])
    with pytest.raises(CircuitError, match="singular") as info:
        tr.simulate(c, step_s=1e-12, stop_s=1e-11)
    assert "t = 0 s" in str(info.value) and "'G0'" in str(info.value)


@pytest.mark.parametrize("kwargs, field", [
    (dict(v_points_v=(0.0,), i_points_a=(0.0,)), "at least 2 points"),
    (dict(v_points_v=(0.0, 1.0, 2.0), i_points_a=(0.0, 1.0)), "as many"),
    (dict(v_points_v=(0.0, 0.0), i_points_a=(0.0, 1.0)), "strictly increasing"),
    (dict(v_points_v=(1.0, 0.0), i_points_a=(0.0, 1.0)), "strictly increasing"),
    (dict(v_points_v=(0.0, math.inf), i_points_a=(0.0, 1.0)), "finite"),
    (dict(v_points_v=(0.0, 1.0), i_points_a=(0.0, math.nan)), "finite"),
    (dict(v_points_v=(0.0, 1.0), i_points_a=(0.0, 1.0), k=Pwl((1.0, 0.0), (0.0, 1.0))), "non-decreasing"),
])
def test_invalid_tables_raise_with_the_element_named(kwargs, field):
    with pytest.raises(CircuitError, match=field) as info:
        Circuit(nodes=["n"], elements=[Resistor("R1", "n", "0", 1.0),
                                       TableConductance("GT", "n", "0", **kwargs)])
    assert "'GT'" in str(info.value)


def test_table_is_a_dc_path_and_a_conductance_at_the_operating_point():
    """A node held only by a table is not floating (the table is a conductance between its
    terminals) and its operating point is the table's root."""
    c = Circuit(nodes=["n"], probes=["n"], elements=[
        CurrentSource("I1", "0", "n", Dc(0.02)), TableConductance("GT", "n", "0", (0.0, 1.0, 2.0),
                                                                   (0.0, 0.01, 0.03))])
    res = tr.simulate(c, step_s=1e-12, stop_s=3e-12)
    np.testing.assert_allclose(res.node_voltages_v["n"], 1.5, rtol=1e-9)


@pytest.mark.parametrize("first", ["transient", "tline"])
def test_tline_is_registered_without_importing_tline(first):
    """``simulate`` finds the TLine device whichever engine module is imported first, without the
    caller importing ``tline`` (a fresh interpreter: this test session has imported it already)."""
    code = (
        f"import coppernicus.engine.si.{first}\n"
        "from coppernicus.engine.si import transient as tr\n"
        "from coppernicus.engine.si.circuit import Circuit, Resistor, Step, TLine, VoltageSource\n"
        "c = Circuit(nodes=['s', 'n1', 'n2'], probes=['n2'], elements=[\n"
        "    VoltageSource('VS', 's', '0', Step(0.0, 1.0)), Resistor('RS', 's', 'n1', 50.0),\n"
        "    TLine('T1', 'n1', 'n2', 50.0, 1e-9), Resistor('RL', 'n2', '0', 50.0)])\n"
        "res = tr.simulate(c, step_s=1e-10, stop_s=3e-9)\n"
        "print(round(float(res.node_voltages_v['n2'][-1]), 9))\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "0.5"
