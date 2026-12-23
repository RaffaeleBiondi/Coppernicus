# SPDX-License-Identifier: GPL-3.0-or-later
"""Measurements of a quiet line and of a differential pair, on written waveforms."""
import numpy as np
import pytest

from coppernicus.engine.si import measure as m


def pwl(points, h=1e-12, stop=None):
    """A piecewise-linear waveform through ``points`` [(t, v)], sampled every ``h``."""
    tp, vp = zip(*points)
    n = int(round((stop if stop is not None else tp[-1]) / h))
    t = np.arange(n + 1) * h
    return t, np.interp(t, tp, vp)


def test_quiet_pulses_above_and_below_the_level():
    t, v = pwl([(0, 1.0), (100e-12, 1.0), (150e-12, 1.31), (200e-12, 1.0), (300e-12, 1.0),
                (340e-12, 0.88), (380e-12, 1.0), (1000e-12, 1.0)])
    q = m.measure_quiet(t, v, level_v=1.0)
    assert q.peak_above_v == pytest.approx(0.31, abs=1e-12)
    assert q.t_above_s == pytest.approx(150e-12, abs=1e-12)
    assert q.peak_below_v == pytest.approx(0.12, abs=1e-12)
    assert q.t_below_s == pytest.approx(340e-12, abs=1e-12)
    assert q.end_offset_v == pytest.approx(0.0, abs=1e-12)
    assert q.ended is True
    assert q.level_v == 1.0 and q.band_v == pytest.approx(0.05 * 0.31)


def test_quiet_without_an_excursion_gives_no_time():
    t, v = pwl([(0, 0.0), (10e-12, 0.0), (20e-12, 0.2), (30e-12, 0.0), (100e-12, 0.0)])
    q = m.measure_quiet(t, v, level_v=0.0)
    assert q.peak_below_v == 0.0 and q.t_below_s is None
    flat = m.measure_quiet(t, np.full(t.shape, 3.3), level_v=3.3)
    assert (flat.peak_above_v, flat.t_above_s, flat.ended) == (0.0, None, True)


def test_quiet_noise_not_ended_at_the_window_s_end_is_flagged():
    t, v = pwl([(0, 0.0), (500e-12, 0.0), (1000e-12, 0.2)])
    q = m.measure_quiet(t, v, level_v=0.0)
    assert q.ended is False
    assert q.end_offset_v == pytest.approx(0.2, abs=1e-12)


def test_quiet_ringing_that_only_passes_the_level_at_the_last_sample_has_not_ended():
    t, v = pwl([(0, 0.0), (900e-12, 0.2), (950e-12, -0.2), (1000e-12, 0.0)])
    assert m.measure_quiet(t, v, level_v=0.0).ended is False


def pair(shift_s=0.0, edges=("rising",), h=1e-12):
    """P ramps 0.5 -> 1.5 V; N its complement, ``shift_s`` later. One or two edges."""
    t = np.arange(int(round(2000e-12 / h)) + 1) * h
    if len(edges) == 1:
        tp, vp = [0.0, 200e-12, 300e-12], [0.5, 0.5, 1.5]
        windows = (m.Edge("rising", 200e-12, t[-1]),)
    else:
        tp, vp = [0.0, 200e-12, 300e-12, 1000e-12, 1100e-12], [0.5, 0.5, 1.5, 1.5, 0.5]
        windows = (m.Edge("rising", 200e-12, 1000e-12), m.Edge("falling", 1000e-12, t[-1]))
    p = np.interp(t, tp, vp)
    n = 2.0 - np.interp(t - shift_s, tp, vp)
    return t, p, n, windows


def test_ideal_pair_has_a_constant_common_mode_and_no_skew():
    t, p, n, edges = pair(edges=("rising", "falling"))
    r = m.measure_pair(t, p, n, edges)
    assert np.ptp(r.v_cm) <= 1e-12 and r.cm_peak_to_peak_v <= 1e-12
    assert np.allclose(r.v_diff, p - n)
    assert r.v_diff_high_v == pytest.approx(1.0, abs=1e-12)
    assert r.v_diff_low_v == pytest.approx(-1.0, abs=1e-12)
    assert r.skew_s == pytest.approx(0.0, abs=1e-15)
    assert r.skew_reliable is True and r.skew_reason == ""
    assert [e.direction for e in r.diff_edges] == ["rising", "falling"]
    assert r.diff_edges[0].t_50_s == pytest.approx(250e-12, abs=1e-14)


@pytest.mark.parametrize("edges", [("rising",), ("rising", "falling")])
def test_a_7_ps_shift_is_a_7_ps_skew(edges):
    t, p, n, windows = pair(shift_s=7e-12, edges=edges)
    r = m.measure_pair(t, p, n, windows)
    assert r.skew_s == pytest.approx(7e-12, abs=0.01e-12)
    assert r.skew_n_minus_p_s == pytest.approx(7e-12, abs=0.01e-12)
    assert r.skew_reliable is True
    # 7 ps of a 1 V ramp in 100 ps is 0.07 V between p and n: the common mode moves half of it, up on
    # a rising edge and down on a falling one
    assert r.cm_peak_to_peak_v == pytest.approx(0.035 * len(edges), abs=1e-12)
    swapped = m.measure_pair(t, n, p, tuple(m.Edge("falling" if e.direction == "rising" else "rising",
                                                   e.t_start_s, e.t_end_s) for e in windows))
    assert swapped.skew_s == pytest.approx(r.skew_s, abs=1e-15)
    assert swapped.skew_n_minus_p_s == pytest.approx(-r.skew_n_minus_p_s, abs=1e-15)
    assert np.allclose(swapped.v_diff, -r.v_diff)


def test_a_double_crossing_is_not_reliable():
    t, p, n, edges = pair()
    n = np.interp(t, [0.0, 200e-12, 260e-12, 280e-12, 340e-12], [1.5, 1.5, 0.9, 1.1, 0.5])
    r = m.measure_pair(t, p, n, edges)
    assert r.skew_reliable is False
    assert "n crosses 50 %" in r.skew_reason and "more than once" in r.skew_reason


def test_a_member_not_settled_gives_no_reliable_skew_and_no_levels():
    t, p, n, _ = pair()
    r = m.measure_pair(t, p, n, (m.Edge("rising", 200e-12, 290e-12),))
    assert r.skew_reliable is False and "not settled" in r.skew_reason
    assert r.v_diff_high_v is None and r.v_diff_low_v is None


def test_a_member_that_does_not_move_gives_no_skew():
    t, p, n, edges = pair()
    r = m.measure_pair(t, p, np.full(t.shape, 1.0), edges)
    assert r.skew_s is None and r.skew_reliable is False and r.skew_reason


def test_a_pair_needs_an_edge():
    t, p, n, _ = pair()
    with pytest.raises(ValueError):
        m.measure_pair(t, p, n, ())
