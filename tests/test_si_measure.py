"""Waveform measurements (Task 2.5, spec D8, A1 ``measure.py``) on closed-form waveforms.

Gates (owner-approved; each test docstring gives its justification):

* crossing time error <= (h^2/8) max|v''| / |v'(t_c)|: the linear-interpolation remainder
  |v - p| <= (h^2/8) max|v''| over the sample interval, divided by the slope at the crossing;
* sampled peak error <= max|v''| h^2 / 8: the nearest sample lies within h/2 of the true peak,
  v(t*) - v(t* + d) = -v''(xi) d^2 / 2 with |d| <= h/2;
* RC step: 10-90 % rise = RC ln 9 and the settling time into a band b = RC ln(swing / b), each
  within the crossing bound (the rise: the sum of its two crossings' bounds);
* series RLC step: overshoot = exp(-zeta pi / sqrt(1 - zeta^2)) of the step within the peak bound;
* matched lossless line: pad-to-pad delay = line delay within the crossing bound (the 50 %
  crossings lie inside a linear ramp, where v'' = 0: an exact identity, 1e-9 relative).

``max|v''|`` and ``v'`` come from the closed forms (never from the samples); a step instant lies
on a sample, so no kink falls inside an interpolated interval. Truth: ``tests/si_refs/lattice.py``
(read-only oracle).
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from si_refs import lattice

from coppernicus.engine.si import measure
from coppernicus.engine.si.measure import (
    FALLING,
    RISING,
    Crossing,
    Edge,
    crossings,
    edge_windows,
    measure_edge,
    pad_to_pad_delay,
)

REL = 1e-9          # exact-by-construction identities (global constraint 9)


def _interval_max(f, a: float, b: float, n: int = 2001) -> float:
    """max |f| over [a, b] from the closed form, on a dense grid (f is analytic and smooth there)."""
    return float(np.max(np.abs(f(np.linspace(a, b, n)))))


def _crossing_bound(t: np.ndarray, t_c: float, d1, d2) -> float:
    """(h^2/8) max|v''| / |v'(t_c)| over the sample interval [t_k, t_k+1] holding t_c."""
    k = int(np.searchsorted(t, t_c)) - 1
    h = t[k + 1] - t[k]
    return h * h / 8.0 * _interval_max(d2, t[k], t[k + 1]) / abs(float(d1(t_c)))


def _pwl(t: np.ndarray, points) -> np.ndarray:
    """A piecewise-linear waveform through (time s, value V) points, held flat outside them."""
    tp, vp = zip(*points)
    return np.interp(t, np.asarray(tp, float), np.asarray(vp, float))


# ---------------------------------------------------------------------------- crossings

def test_crossings_listed_with_direction_by_linear_interpolation():
    """Every crossing is listed, in time order, with its direction; on a piecewise-linear
    waveform with breakpoints on the samples the interpolation is exact (1e-9 relative). A sample
    exactly at the level counts as at-or-above it (declared): touching from below and leaving is
    one crossing up and one down."""
    t = np.arange(0, 11) * 1e-9
    v = np.array([0.0, 1.0, 2.0, 1.0, 0.0, 0.5, 1.5, 1.5, 0.5, 1.0, 0.0])
    got = crossings(t, v, 0.75)
    want = [(0.75e-9, RISING), (3.25e-9, FALLING), (5.25e-9, RISING), (7.75e-9, FALLING),
            (8.5e-9, RISING), (9.25e-9, FALLING)]
    assert [c.direction for c in got] == [d for _, d in want]
    for c, (tc, _) in zip(got, want):
        assert c.time_s == pytest.approx(tc, rel=REL, abs=0.0)
    touching = crossings(t, np.array([0, 0.5, 1, 0.5, 0, 0, 0, 0, 0, 0, 0.0]), 1.0)
    assert [c.direction for c in touching] == [RISING, FALLING]
    assert [c.time_s for c in touching] == pytest.approx([2e-9, 2e-9], rel=REL, abs=0.0)
    windowed = crossings(t, v, 0.75, t_from_s=3e-9, t_to_s=8e-9)
    assert [c.time_s for c in windowed] == pytest.approx([3.25e-9, 5.25e-9, 7.75e-9], rel=REL, abs=0.0)
    assert isinstance(got[0], Crossing)


@pytest.mark.parametrize("h_s", [20e-12, 5e-12])
def test_gate_crossing_time_error_bound(h_s, si_row):
    """Gate: on closed-form waveforms sampled at h, each crossing time lies within
    (h^2/8) max|v''| / |v'| of the true one (the linear-interpolation remainder over the sample
    interval divided by the slope). Waveforms: a 1 V tanh edge (time constant 120 ps) and a
    0.4 GHz sine of amplitude 1 V, both at off-grid offsets, at nine levels each."""
    t = np.arange(0, 4000) * h_s
    t = t[t <= 8e-9]
    tau, t0 = 120e-12, 2.0137e-9
    v = 0.5 * (1 + np.tanh((t - t0) / tau))
    d1 = lambda x: 0.5 / tau / np.cosh((x - t0) / tau) ** 2                        # noqa: E731
    d2 = lambda x: -np.tanh((x - t0) / tau) / tau ** 2 / np.cosh((x - t0) / tau) ** 2  # noqa: E731
    for level in np.linspace(0.1, 0.9, 9):
        got = crossings(t, v, level)
        true = t0 + tau * math.atanh(2 * level - 1)
        assert len(got) == 1 and got[0].direction == RISING
        si_row("2.5-crossing", abs(got[0].time_s - true), _crossing_bound(t, true, d1, d2),
               case=f"h {h_s * 1e12:g} ps")
        assert abs(got[0].time_s - true) <= _crossing_bound(t, true, d1, d2)
    w, phase = 2 * math.pi * 0.4e9, 0.3711
    vs = np.sin(w * t + phase)
    s1 = lambda x: w * np.cos(w * x + phase)                                       # noqa: E731
    s2 = lambda x: -w * w * np.sin(w * x + phase)                                  # noqa: E731
    for level in np.linspace(-0.8, 0.8, 9):
        got = crossings(t, vs, level)
        first_up = (math.asin(level) - phase) / w
        while first_up < t[0]:
            first_up += 2 * math.pi / w
        ups = [c for c in got if c.direction == RISING]
        si_row("2.5-crossing", abs(ups[0].time_s - first_up), _crossing_bound(t, first_up, s1, s2),
               case=f"h {h_s * 1e12:g} ps")
        assert abs(ups[0].time_s - first_up) <= _crossing_bound(t, first_up, s1, s2)


# ---------------------------------------------------------------------------- peaks

@pytest.mark.parametrize("h_s", [10e-12, 3e-12])
def test_gate_sampled_peak_error_bound(h_s, si_row):
    """Gate: the sampled peak (v_max_v, v_min_v) lies within max|v''| h^2/8 of the true one, the
    nearest sample being within h/2 of the true peak. A Gaussian pulse of 1.7 V peak (sigma 80 ps)
    centred off the grid, and its negative for the minimum."""
    t = np.arange(0, 3000) * h_s
    t = t[t <= 4e-9]
    a, sig, tp = 1.7, 80e-12, 1.23457e-9
    v = a * np.exp(-0.5 * ((t - tp) / sig) ** 2)
    m2 = a / sig ** 2               # max |v''| of a Gaussian (at its centre)
    edge = Edge(RISING, 0.0, float(t[-1]))
    m = measure_edge(t, v, edge, v_low_v=0.0, v_high_v=1.0)
    si_row("2.5-peak", a - m.v_max_v, m2 * h_s ** 2 / 8, case=f"h {h_s * 1e12:g} ps")
    assert 0.0 <= a - m.v_max_v <= m2 * h_s ** 2 / 8
    assert abs(m.t_max_s - tp) <= h_s / 2
    neg = measure_edge(t, -v, Edge(FALLING, 0.0, float(t[-1])), v_low_v=-1.0, v_high_v=0.0)
    assert 0.0 <= neg.v_min_v + a <= m2 * h_s ** 2 / 8


# ---------------------------------------------------------------------------- RC step

RC_R, RC_C, RC_V = 50.0, 10e-12, 3.3
TAU = RC_R * RC_C


def _rc(h_s: float, length_tau: float = 20.0):
    t = np.arange(0, int(round((length_tau + 2) * TAU / h_s)) + 1) * h_s
    t0 = 80 * h_s                                  # the step on a sample
    v = lattice.rc_step_v(t, r_ohm=RC_R, c_f=RC_C, v_step_v=RC_V, t0_s=t0)
    d1 = lambda x: RC_V / TAU * np.exp(-(x - t0) / TAU)                          # noqa: E731
    d2 = lambda x: -RC_V / TAU ** 2 * np.exp(-(x - t0) / TAU)                    # noqa: E731
    return t, v, t0, d1, d2


@pytest.mark.parametrize("h_s", [TAU / 40, TAU / 160])
def test_gate_rc_rise_time(h_s, si_row):
    """Gate: the 10-90 % rise of an RC step is RC ln 9 within the crossing bound: asserted against
    the SMALLER of the two crossings' bounds ((h^2/8) max|v''| / |v'| each, from the closed form),
    the stricter reading (the sum of both is the rigorous bound of a difference of two crossings);
    the levels are named and stated."""
    t, v, t0, d1, d2 = _rc(h_s)
    m = measure_edge(t, v, Edge(RISING, t0, float(t[-1])), v_low_v=0.0, v_high_v=RC_V)
    t10, t90 = t0 + TAU * math.log(1 / 0.9), t0 + TAU * math.log(10.0)
    bound = min(_crossing_bound(t, t10, d1, d2), _crossing_bound(t, t90, d1, d2))
    si_row("2.5-rc-rise", abs(m.rise_time_s - TAU * math.log(9.0)), bound, case=f"h RC/{TAU / h_s:.0f}")
    assert abs(m.rise_time_s - TAU * math.log(9.0)) <= bound
    assert m.fall_time_s is None
    assert m.level_low_v == pytest.approx(0.1 * RC_V, rel=REL, abs=0.0)
    assert m.level_high_v == pytest.approx(0.9 * RC_V, rel=REL, abs=0.0)
    assert m.levels_name == "10-90 % of the stated swing (0 V to 3.3 V)"
    t50 = t0 + TAU * math.log(2.0)
    assert m.t_50_s == pytest.approx(t50, abs=_crossing_bound(t, t50, d1, d2))


@pytest.mark.parametrize("band_v", [0.165, 0.033])
def test_gate_rc_settling_time(band_v, si_row):
    """Gate: the settling time into the band b (the user's settling_band_v, a half-width) is
    RC ln(swing / b) within the crossing bound. The settled level is the window's last sample, 21.5 RC
    after the step: it differs from the asymptote by V e^-21.5 = 1.5e-9 V, which moves the band
    crossing by tau (V/b) e^-21.5 <= 4.6e-8 tau (b = 0.033 V), two orders below the bound
    (h^2/8)/tau = 4.9e-6 tau at h = RC/160 (computed, not added to the tolerance)."""
    h = TAU / 160
    t, v, t0, d1, d2 = _rc(h)
    m = measure_edge(t, v, Edge(RISING, t0, float(t[-1])), v_low_v=0.0, v_high_v=RC_V, settle_band_v=band_v)
    true = TAU * math.log(RC_V / band_v)
    assert m.settled and m.settle_band_v == band_v and m.settle_band_from == "settling_band_v (user)"
    si_row("2.5-rc-settling", abs(m.settling_time_s - true), _crossing_bound(t, t0 + true, d1, d2),
           case=f"band {band_v:g} V")
    assert abs(m.settling_time_s - true) <= _crossing_bound(t, t0 + true, d1, d2)
    assert m.settled_level_v == pytest.approx(RC_V, abs=1e-8)


def test_rc_default_band_is_five_percent_of_the_stated_swing_and_declared():
    """Without the user's band the settling is reported against 5 % of the stated swing
    (declared, with where it comes from): RC ln 20 within the crossing bound."""
    h = TAU / 160
    t, v, t0, d1, d2 = _rc(h)
    m = measure_edge(t, v, Edge(RISING, t0, float(t[-1])), v_low_v=0.0, v_high_v=RC_V)
    assert m.settle_band_v == pytest.approx(0.05 * RC_V, rel=REL, abs=0.0)
    assert m.settle_band_from == "default: 5 % of the stated swing"
    true = TAU * math.log(20.0)
    assert abs(m.settling_time_s - true) <= _crossing_bound(t, t0 + true, d1, d2)
    assert any("5 % of the stated swing" in a for a in m.assumptions)


def test_rc_fall_time_on_a_falling_edge():
    """A discharging RC: the fall time between 90 % and 10 % of the swing is RC ln 9 within the
    smaller of the two crossings' bounds, reported as fall_time_s; rise_time_s is None."""
    h = TAU / 160
    t = np.arange(0, int(22 * TAU / h) + 1) * h
    t0 = 80 * h
    v = lattice.rc_step_v(t, r_ohm=RC_R, c_f=RC_C, v_step_v=0.0, t0_s=t0, v_initial_v=RC_V)
    d1 = lambda x: -RC_V / TAU * np.exp(-(x - t0) / TAU)                         # noqa: E731
    d2 = lambda x: RC_V / TAU ** 2 * np.exp(-(x - t0) / TAU)                     # noqa: E731
    m = measure_edge(t, v, Edge(FALLING, t0, float(t[-1])), v_low_v=0.0, v_high_v=RC_V)
    t90, t10 = t0 + TAU * math.log(1 / 0.9), t0 + TAU * math.log(10.0)
    assert m.rise_time_s is None
    assert abs(m.fall_time_s - TAU * math.log(9.0)) <= min(_crossing_bound(t, t90, d1, d2),
                                                           _crossing_bound(t, t10, d1, d2))


def test_not_settled_by_the_window_end_has_no_settled_level():
    """An RC step cut 2 RC after the step: inside the 5 % band around its last value for only
    0.31 RC after 1.69 RC to get there, so "not settled" (the rule: in the band at least as long as
    it took to enter it). No settled level, settling time, relative overshoot, reached level or
    noise margin; nothing extrapolated; the notes say why."""
    h = TAU / 80
    t, v, t0, _, _ = _rc(h, length_tau=2.0)
    t = t[t <= t0 + 2 * TAU + 1e-18]
    v = v[: len(t)]
    m = measure_edge(t, v, Edge(RISING, t0, float(t[-1])), v_low_v=0.0, v_high_v=RC_V, vinl_v=0.8, vinh_v=2.0)
    assert m.settled is False
    assert m.settled_level_v is None and m.settling_time_s is None
    assert m.overshoot_settled_v is None and m.v_high_reached_v is None and m.noise_margin_high_v is None
    assert any(n.startswith("not settled") for n in m.notes)
    assert m.v_max_v == pytest.approx(float(v[-1]), rel=REL,
                                      abs=0.0)      # the levels reached are still measured


# ---------------------------------------------------------------------------- series RLC

@pytest.mark.parametrize("zeta", [0.1, 0.3, 0.5, 0.7])
def test_gate_series_rlc_overshoot(zeta, si_row):
    """Gate: a series RLC step (L 10 nH, C 1 pF, R = 2 zeta sqrt(L/C)) overshoots its step V by
    V exp(-zeta pi / sqrt(1 - zeta^2)); the measured overshoot (volts above the stated v_high = V)
    is within the peak bound max|v''| h^2/8, max|v''| from the closed form over the samples
    around the true peak. h = 3.7 ps (170 samples per ringing period at zeta 0.1), the step off
    any multiple of the peak time."""
    l_h, c_f, vstep = 10e-9, 1e-12, 1.0
    r = 2 * zeta * math.sqrt(l_h / c_f)
    a, w0 = r / (2 * l_h), 1 / math.sqrt(l_h * c_f)
    wd = math.sqrt(w0 * w0 - a * a)
    h = 3.7e-12
    t0 = 37 * h
    t = np.arange(0, int((t0 + 12 / a) / h) + 1) * h
    v = lattice.series_rlc_step(t, r_ohm=r, l_h=l_h, c_f=c_f, v_step_v=vstep, t0_s=t0).v_c_v
    tp = t0 + math.pi / wd
    m = measure_edge(t, v, Edge(RISING, t0, float(t[-1])), v_low_v=0.0, v_high_v=vstep)

    def d2(x):
        s = np.maximum(x - t0, 0.0)                    # v'' = i'/C
        return vstep / (l_h * c_f) * np.exp(-a * s) * (np.cos(wd * s) - a / wd * np.sin(wd * s))

    bound = _interval_max(d2, tp - h, tp + h) * h * h / 8
    want = vstep * math.exp(-zeta * math.pi / math.sqrt(1 - zeta * zeta))
    si_row("2.5-rlc-overshoot", abs(m.overshoot_v - want), bound, case=f"zeta {zeta:g}")
    assert abs(m.overshoot_v - want) <= bound
    assert m.settled and m.overshoot_settled_v == pytest.approx(m.v_max_v - m.settled_level_v, rel=REL,
                                                                abs=0.0)


# ---------------------------------------------------------------------------- matched line delay

def test_gate_matched_lossless_line_pad_to_pad_delay(si_row):
    """Gate: an ideal source (Rs = 0) into a lossless 50 ohm line of delay 1 ns ending in 50 ohm:
    the far end is the source delayed by the line delay (lattice identity). With a 200 ps linear
    ramp the 50 % crossings lie inside the ramp (v'' = 0), so the crossing bound is 0 and the
    pad-to-pad delay equals the line delay to 1e-9 relative. The delay to the receiver threshold
    (VIH 2.0 V of a 3.3 V swing) is td + (2.0/3.3 - 1/2) x 200 ps, likewise exact."""
    td, rise, vs = 1e-9, 200e-12, 3.3
    src = lattice.Ramp(v0_v=0.0, v1_v=vs, t0_s=0.5031e-9, rise_s=rise)
    t = np.arange(0, 401) * 10e-12
    line = dict(z0_ohm=50.0, delay_s=td, rs_ohm=0.0, rl_ohm=50.0, source=src)
    near = lattice.line_voltage_v(t, position=0.0, **line)
    far = lattice.line_voltage_v(t, position=1.0, **line)
    d = pad_to_pad_delay(t, near, far, Edge(RISING, 0.0, float(t[-1])), v_low_v=0.0, v_high_v=vs,
                         vinl_v=0.8, vinh_v=2.0)
    si_row("2.5-delay", abs(d.delay_50_s - td) / td, REL, case="50 % crossings")
    assert d.delay_50_s == pytest.approx(td, rel=REL, abs=0.0)
    want = td + (2.0 / vs - 0.5) * rise
    assert d.threshold_name == "VIH" and d.threshold_v == 2.0
    assert d.delay_threshold_first_s == pytest.approx(want, rel=REL, abs=0.0)
    assert d.delay_threshold_last_s == pytest.approx(want, rel=REL, abs=0.0)
    nothr = pad_to_pad_delay(t, near, far, Edge(RISING, 0.0, float(t[-1])), v_low_v=0.0, v_high_v=vs)
    assert nothr.threshold_name is None and nothr.delay_threshold_first_s is None
    assert nothr.delay_50_s == pytest.approx(td, rel=REL, abs=0.0)


def test_delay_falling_edge_uses_vil_and_a_receiver_that_never_crosses_gives_none():
    """Falling edge: the threshold is VIL; a receiver that never reaches its 50 % level has no
    delay (None) and a note, never a guessed number."""
    t = np.arange(0, 301) * 10e-12
    drv = _pwl(t, [(0.5e-9, 3.3), (0.7e-9, 0.0)])
    rcv = _pwl(t, [(1.5e-9, 3.3), (1.7e-9, 0.0)])
    d = pad_to_pad_delay(t, drv, rcv, Edge(FALLING, 0.0, float(t[-1])), v_low_v=0.0, v_high_v=3.3,
                         vinl_v=0.8, vinh_v=2.0)
    assert d.delay_50_s == pytest.approx(1e-9, rel=REL, abs=0.0)
    assert d.threshold_name == "VIL"
    assert d.delay_threshold_first_s == pytest.approx(1e-9 + (1 - 0.8 / 3.3 - 0.5) * 0.2e-9, rel=REL, abs=0.0)
    stuck = pad_to_pad_delay(t, drv, np.full_like(t, 3.3), Edge(FALLING, 0.0, float(t[-1])), v_low_v=0.0,
                             v_high_v=3.3)
    assert stuck.delay_50_s is None and stuck.notes


# ---------------------------------------------------------------------------- ringback, levels

T1 = np.arange(0, 5001) * 1e-12                   # 1 ps samples, 0 .. 5 ns
RING = [(1.0e-9, 0.0), (1.2e-9, 3.6), (1.35e-9, 2.6), (1.5e-9, 3.4), (1.65e-9, 3.25), (1.8e-9, 3.3)]


def test_rising_edge_overshoot_ringback_settling_and_noise_margin():
    """Known answers on a piecewise-linear rising edge with breakpoints on the samples: peak 3.6 V
    at 1.2 ns, ringback to 2.6 V at 1.35 ns, settling into the 5 % band (0.165 V) when it rises
    through 3.135 V at 1.35 + 0.535/0.8 x 0.15 ns, settled at 3.3 V. Overshoot 0.3 V above
    v_high and above the settled level; ringback margin 2.6 - VIH = 0.6 V; noise margin
    3.3 - 2.0 = 1.3 V; VIH crossed once; the dip below the 90 % level (2.97 V) crosses it three
    times, which is flagged."""
    v = _pwl(T1, RING)
    m = measure_edge(T1, v, Edge(RISING, 1e-9, 5e-9), v_low_v=0.0, v_high_v=3.3, vinl_v=0.8, vinh_v=2.0)
    assert m.v_max_v == pytest.approx(3.6, rel=REL, abs=0.0) and m.t_max_s == pytest.approx(1.2e-9, rel=REL,
                                                                                            abs=0.0)
    assert m.overshoot_v == pytest.approx(0.3, rel=REL, abs=0.0)
    assert m.undershoot_v == pytest.approx(0.0, abs=1e-12)
    assert m.settled and m.settled_level_v == pytest.approx(3.3, rel=REL, abs=0.0)
    assert m.overshoot_settled_v == pytest.approx(0.3, rel=REL, abs=0.0) and m.undershoot_settled_v is None
    assert m.settling_time_s == pytest.approx(0.35e-9 + 0.535 / 0.8 * 0.15e-9, rel=1e-9, abs=0.0)
    assert m.ringback_state == "found"
    assert m.ringback_v == pytest.approx(2.6, rel=REL, abs=0.0)
    assert m.t_ringback_s == pytest.approx(1.35e-9, rel=REL, abs=0.0)
    assert m.ringback_margin_v == pytest.approx(0.6, rel=REL, abs=0.0)
    assert m.v_high_reached_v == pytest.approx(3.3, rel=REL, abs=0.0) and m.v_low_reached_v is None
    assert m.noise_margin_high_v == pytest.approx(1.3, rel=1e-9, abs=0.0) and m.noise_margin_low_v is None
    assert len(m.crossings["VIH"]) == 1 and m.multiple_crossings == ("90 %",)
    assert [c.direction for c in m.crossings["90 %"]] == [RISING, FALLING, RISING]
    assert m.level_v["VIH"] == 2.0 and m.level_v["50 %"] == pytest.approx(1.65, rel=REL, abs=0.0)


def test_falling_edge_mirrors_ringback_and_noise_margin():
    """The mirror image (v -> 3.3 - v): undershoot 0.3 V below v_low, ringback to 0.7 V, ringback
    margin VIL - 0.7 = 0.6 V, settled at 0 V, low noise margin VIL - 0 = 1.3 V (VIL 1.3 V)."""
    v = 3.3 - _pwl(T1, RING)
    m = measure_edge(T1, v, Edge(FALLING, 1e-9, 5e-9), v_low_v=0.0, v_high_v=3.3, vinl_v=1.3, vinh_v=2.5)
    assert m.v_min_v == pytest.approx(-0.3, rel=REL, abs=0.0)
    assert m.undershoot_v == pytest.approx(0.3, rel=REL, abs=0.0)
    assert m.undershoot_settled_v == pytest.approx(0.3, rel=REL, abs=0.0) and m.overshoot_settled_v is None
    assert m.ringback_state == "found" and m.ringback_v == pytest.approx(0.7, rel=REL, abs=0.0)
    assert m.ringback_margin_v == pytest.approx(0.6, rel=REL, abs=0.0)
    assert m.v_low_reached_v == pytest.approx(0.0, abs=1e-12)
    assert m.noise_margin_low_v == pytest.approx(1.3, rel=1e-9, abs=0.0) and m.noise_margin_high_v is None


def test_multiple_crossings_are_flagged_and_listed():
    """Ringing back through VIH (to 1.8 V) gives three VIH crossings (up, down, up), every one
    listed with its time; the level is flagged in multiple_crossings; the ringback margin is
    1.8 - 2.0 = -0.2 V. No hysteresis (declared)."""
    pts = [(1.0e-9, 0.0), (1.2e-9, 3.6), (1.35e-9, 1.8), (1.5e-9, 3.4), (1.65e-9, 3.25), (1.8e-9, 3.3)]
    v = _pwl(T1, pts)
    m = measure_edge(T1, v, Edge(RISING, 1e-9, 5e-9), v_low_v=0.0, v_high_v=3.3, vinl_v=0.8, vinh_v=2.0)
    assert [c.direction for c in m.crossings["VIH"]] == [RISING, FALLING, RISING]
    want = [1.0e-9 + 2.0 / 3.6 * 0.2e-9, 1.2e-9 + 1.6 / 1.8 * 0.15e-9, 1.35e-9 + 0.2 / 1.6 * 0.15e-9]
    assert [c.time_s for c in m.crossings["VIH"]] == pytest.approx(want, rel=1e-9, abs=0.0)
    assert "VIH" in m.multiple_crossings and "VIL" not in m.multiple_crossings
    assert m.ringback_margin_v == pytest.approx(-0.2, rel=REL, abs=0.0)
    assert any("no hysteresis" in a for a in m.assumptions)


def test_monotonic_edge_has_no_ringback_and_no_thresholds_measure_none():
    """An RC rise has no peak after VIH: ringback state "monotonic", no value. Without thresholds,
    ringback and noise margins are "not_measured" / None with a note."""
    t, v, t0, _, _ = _rc(TAU / 40)
    m = measure_edge(t, v, Edge(RISING, t0, float(t[-1])), v_low_v=0.0, v_high_v=RC_V, vinl_v=0.8, vinh_v=2.0)
    assert m.ringback_state == "monotonic" and m.ringback_v is None and m.ringback_margin_v is None
    bare = measure_edge(t, v, Edge(RISING, t0, float(t[-1])), v_low_v=0.0, v_high_v=RC_V)
    assert bare.ringback_state == "not_measured" and bare.noise_margin_high_v is None
    assert "VIH" not in bare.crossings and bare.vinh_v is None
    assert any("no input thresholds" in n for n in bare.notes)


def test_stated_absolute_levels_are_named():
    """Rise time between stated absolute levels (VIL to VIH here): on the linear ramp it is exact;
    the levels are named in volts."""
    v = _pwl(T1, [(1e-9, 0.0), (1.33e-9, 3.3)])
    m = measure_edge(T1, v, Edge(RISING, 0.5e-9, 5e-9), v_low_v=0.0, v_high_v=3.3, levels_v=(0.8, 2.0))
    assert m.rise_time_s == pytest.approx(1.2 / 3.3 * 0.33e-9, rel=1e-9, abs=0.0)
    assert m.levels_name == "from 0.8 V to 2 V (stated)"
    assert "0.8 V" in m.crossings and "2 V" in m.crossings


def test_limit_levels_are_crossed_and_listed_by_name():
    """Extra named levels (the model's S_overshoot limits) get their crossings listed like the
    others; a name that clashes with a built-in level is refused."""
    v = _pwl(T1, RING)
    m = measure_edge(T1, v, Edge(RISING, 1e-9, 5e-9), v_low_v=0.0, v_high_v=3.3,
                     limit_levels_v={"S_overshoot_high": 3.5})
    assert m.level_v["S_overshoot_high"] == 3.5
    want = [1.0e-9 + 3.5 / 3.6 * 0.2e-9, 1.2e-9 + 0.1 / 1.0 * 0.15e-9]
    assert [c.time_s for c in m.crossings["S_overshoot_high"]] == pytest.approx(want, rel=REL, abs=0.0)
    with pytest.raises(ValueError):
        measure_edge(T1, v, Edge(RISING, 1e-9, 5e-9), v_low_v=0.0, v_high_v=3.3, limit_levels_v={"50 %": 1.0})


# ---------------------------------------------------------------------------- windows, validation

def test_edge_windows_split_a_run_at_each_edge():
    """Each edge's window runs from its start to the next edge's start; the last to the stop time."""
    got = edge_windows([1e-9, 3e-9, 5e-9], [RISING, FALLING, RISING], 7e-9)
    assert got == (Edge(RISING, 1e-9, 3e-9), Edge(FALLING, 3e-9, 5e-9), Edge(RISING, 5e-9, 7e-9))
    with pytest.raises(ValueError):
        edge_windows([1e-9, 1e-9], [RISING, FALLING], 7e-9)
    with pytest.raises(ValueError):
        edge_windows([1e-9], ["up"], 7e-9)


@pytest.mark.parametrize("case", ["not_increasing", "lengths", "nan", "few", "levels", "swing", "direction",
                                  "band", "pct"])
def test_bad_input_is_refused(case):
    """Malformed input raises ValueError with a clear message, never a silent number."""
    t = np.arange(0, 11) * 1e-9
    v = np.linspace(0, 1, 11)
    e = Edge(RISING, 0.0, 10e-9)
    kw = dict(v_low_v=0.0, v_high_v=1.0)
    with pytest.raises(ValueError):
        if case == "not_increasing":
            measure_edge(t[::-1], v, e, **kw)
        elif case == "lengths":
            measure_edge(t, v[:-1], e, **kw)
        elif case == "nan":
            measure_edge(t, np.where(t > 5e-9, np.nan, v), e, **kw)
        elif case == "few":
            measure_edge(t, v, Edge(RISING, 3.2e-9, 3.8e-9), **kw)
        elif case == "levels":
            measure_edge(t, v, e, levels_v=(0.9, 0.1), **kw)
        elif case == "swing":
            measure_edge(t, v, e, v_low_v=1.0, v_high_v=1.0)
        elif case == "direction":
            measure_edge(t, v, Edge("up", 0.0, 10e-9), **kw)
        elif case == "band":
            measure_edge(t, v, e, settle_band_v=0.0, **kw)
        elif case == "pct":
            measure_edge(t, v, e, levels_pct=(10.0, 110.0), **kw)


def test_assumptions_are_returned_as_data():
    """Every approximation of the module is in the result's assumptions (no silent physics)."""
    t, v, t0, _, _ = _rc(TAU / 40)
    m = measure_edge(t, v, Edge(RISING, t0, float(t[-1])), v_low_v=0.0, v_high_v=RC_V)
    text = " ".join(m.assumptions)
    for words in ("linear interpolation", "h^2/8", "as long as it took", "first crossings"):
        assert words in text
    assert set(measure.ASSUMPTIONS) <= set(m.assumptions)


# ---------------------------------------------------------------------------- Step C fix wave (part V)

def test_an_edge_that_has_not_arrived_is_not_settled_and_says_so():
    """Review V-C1 (ruling C1): a probe whose edge arrives after its window's end (a step at 0, the
    receiver's flight delay 1.3 ns, the run stopped at 1 ns) holds only the old level. It used to count
    as settled (settling time 0). Arrival: the window's end value lies more than the settling band beyond
    its start value and the level the edge leaves, in the edge's direction; here it has not moved, so the
    edge has not arrived: not settled, no settled level, settling time or noise margin, and a note says
    why. Nor has it in a window holding only an earlier edge, or an earlier overshoot decaying back to
    the old level; a probe that settles at 40 % of the swing (a divider) has arrived."""
    t = np.linspace(0.0, 1e-9, 1001)
    v = 3.3 * np.clip((t - 1.3e-9) / 0.1e-9, 0.0, 1.0)                 # flat at 0 V inside the run
    m = measure_edge(t, v, Edge(RISING, 0.0, 1e-9), v_low_v=0.0, v_high_v=3.3, vinl_v=0.8, vinh_v=2.0)
    assert m.arrived is False and m.settled is False
    assert m.settled_level_v is None and m.settling_time_s is None and m.noise_margin_high_v is None
    assert any(n.startswith("not arrived") for n in m.notes)
    # a window that holds only the previous edge (opposite direction) has not arrived either
    t2 = np.arange(0, 3001) * 1e-12
    falls = 3.3 - 3.3 * np.clip((t2 - 1.3e-9) / 0.1e-9, 0.0, 1.0)      # the earlier falling edge, late
    m2 = measure_edge(t2, falls, Edge(RISING, 1e-9, 3e-9), v_low_v=0.0, v_high_v=3.3, vinl_v=0.8, vinh_v=2.0)
    assert m2.arrived is False and m2.v_max_v == pytest.approx(3.3, rel=REL, abs=0.0)
    decay = _pwl(T1, [(1.0e-9, 4.0), (2.0e-9, 3.3)])                    # an overshoot decaying to 3.3 V
    assert measure_edge(T1, decay, Edge(FALLING, 1e-9, 5e-9), v_low_v=0.0, v_high_v=3.3).arrived is False
    # an edge that arrives inside its window has arrived, also one that settles part-way
    ok = measure_edge(T1, _pwl(T1, RING), Edge(RISING, 1e-9, 5e-9), v_low_v=0.0, v_high_v=3.3)
    assert ok.arrived is True and ok.settled is True
    part = measure_edge(T1, _pwl(T1, [(1.0e-9, 0.0), (1.2e-9, 1.32)]), Edge(RISING, 1e-9, 5e-9), v_low_v=0.0,
                        v_high_v=3.3)
    assert part.arrived is True and part.settled is True


def test_a_window_is_half_open_except_at_the_end_of_the_run():
    """Review V-M7: windows are [t_start, t_end): a sample or a crossing exactly on the boundary
    between two windows belongs to the later one only (a VIH crossing at a driver edge time is never
    counted twice); the run's last sample stays in the last window. Times are small integers, so the
    crossing at t = 5 is exact (v goes 1 -> 2 V there, VIH 2 V)."""
    t = np.arange(0, 11) * 1.0
    v = np.array([0.0, 0.0, 0.0, 0.0, 1.0, 2.0, 3.0, 3.0, 3.0, 3.0, 3.0])
    first, second = edge_windows([0.0, 5.0], [RISING, FALLING], 10.0)
    a = measure_edge(t, v, first, v_low_v=0.0, v_high_v=3.0, vinl_v=0.5, vinh_v=2.0)
    b = measure_edge(t, v, second, v_low_v=0.0, v_high_v=3.0, vinl_v=0.5, vinh_v=2.0)
    assert [c.time_s for c in a.crossings["VIH"]] == []
    assert [c.time_s for c in b.crossings["VIH"]] == [5.0]
    assert a.v_max_v == 1.0 and b.v_max_v == 3.0                       # the sample at t = 5 is the second's
    assert (b.v_min_v, b.t_min_s) == (2.0, 5.0)
    peak_last = measure_edge(t, np.append(v[:-1], 3.5), Edge(RISING, 5.0, 10.0), v_low_v=0.0, v_high_v=3.0)
    assert (peak_last.v_max_v, peak_last.t_max_s) == (3.5, 10.0)      # the run's last sample is kept
    d = pad_to_pad_delay(t, v, v, first, v_low_v=0.0, v_high_v=3.0, vinl_v=0.5, vinh_v=2.0)
    assert d.t_threshold_first_s is None


def test_a_rise_time_that_cannot_be_measured_says_why():
    """Review V-M6: the end level crossed (in the edge's direction) before the start level gives no rise
    time, with a note (the class contract: None, the reason in notes)."""
    v = _pwl(T1, [(1.0e-9, 1.5), (1.2e-9, 3.2), (1.4e-9, 0.1), (1.6e-9, 3.3)])
    m = measure_edge(T1, v, Edge(RISING, 0.5e-9, 5e-9), v_low_v=0.0, v_high_v=3.3)
    assert m.rise_time_s is None
    assert any("90 %" in n and "before" in n and "no rise time" in n for n in m.notes)


@pytest.mark.parametrize("levels", [(0.0, 90.0), (10.0, 100.0), (0.0, 100.0)])
def test_levels_at_0_or_100_percent_are_refused(levels):
    """Review V-M6: a waveform sitting exactly at the 0 % (or 100 %) level counts as at or above it and so
    never crosses it: an ideal 0-100 % edge would never give a rise time. Such levels are refused."""
    v = _pwl(T1, [(1.0e-9, 0.0), (1.2e-9, 3.3)])
    with pytest.raises(ValueError, match="0 < low < high < 100"):
        measure_edge(T1, v, Edge(RISING, 0.5e-9, 5e-9), v_low_v=0.0, v_high_v=3.3, levels_pct=levels)
