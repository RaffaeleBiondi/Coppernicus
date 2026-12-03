"""Task 2.3 gates: stimuli (step, pulse, clock, sequence, pwl, prbs) as an edge list and a Pwl.

Every gate is exact by construction or an identity, so the tolerance is 1e-9 relative (global
constraint 9: exact-by-construction identities):

* PRBS: period 2^n - 1; ones per period 2^(n-1) (non-inverted) or 2^(n-1) - 1 (inverted); the same seed
  gives the same sequence; another seed gives a cyclic shift of it (maximal-length LFSR property).
* Edge times are delay + k x UI (computed, never accumulated).
* The Pwl crosses 10 % and 90 % of swing exactly edge_10_90_s apart (the 0-100 % ramp is
  edge_10_90_s / 0.8 and a linear ramp spends 80 % of its time between 10 % and 90 %).
* Clock high time (between the 50 % crossings, equal ramps) = duty x period.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from coppernicus.engine.si import stimulus as st
from coppernicus.engine.si.circuit import Pwl

REL = 1e-9
TR = 0.2e-9   # edge_10_90_s used throughout


def _cross(pwl: Pwl, level: float, rising: bool = True) -> float:
    """First time the Pwl crosses ``level`` in the stated direction (linear interpolation)."""
    ts, ls = pwl.times_s, pwl.levels
    for k in range(len(ts) - 1):
        a, b = ls[k], ls[k + 1]
        if ts[k + 1] > ts[k] and ((a < level <= b) if rising else (a > level >= b)):
            return ts[k] + (level - a) / (b - a) * (ts[k + 1] - ts[k])
    raise AssertionError("no crossing")


# ------------------------------------------------------------------------------------------- PRBS

@pytest.mark.parametrize("order", [7, 9, 15])
@pytest.mark.parametrize("inverted", [False, True])
def test_prbs_period_and_ones(order, inverted):
    n = 2 ** order - 1
    bits = st.prbs_bits(order, seed=1, count=2 * n, inverted=inverted)
    assert bits[:n] == bits[n:]                              # period divides 2^n - 1
    for p in range(1, n):                                    # no shorter period: every proper divisor
        if n % p == 0:
            assert bits[p:p + n] != bits[:n]
    ones = sum(bits[:n])
    assert ones == (2 ** (order - 1) - 1 if inverted else 2 ** (order - 1))


@pytest.mark.parametrize("order", [7, 9, 15])
def test_prbs_maximal_length_every_state_once(order):
    """Over one period the n-bit windows are all the non-zero n-bit words exactly once."""
    n = 2 ** order - 1
    bits = st.prbs_bits(order, seed=1, count=n + order - 1, inverted=False)
    words = {tuple(bits[i:i + order]) for i in range(n)}
    assert len(words) == n and tuple([0] * order) not in words


@pytest.mark.parametrize("order", [7, 9, 15])
def test_prbs_same_seed_identical_other_seed_cyclic_shift(order):
    n = 2 ** order - 1
    a = st.prbs_bits(order, seed=1, count=n)
    assert st.prbs_bits(order, seed=1, count=n) == a
    for seed in (2, 0x55 % n + 1, n):
        b = st.prbs_bits(order, seed=seed, count=n)
        assert b != a
        doubled = a + a
        assert any(doubled[s:s + n] == b for s in range(n))   # a rotation of the same sequence


def test_prbs_seed_zero_and_out_of_range_refused():
    for bad in (0, 2 ** 7, -1, 1.5):
        with pytest.raises(st.StimulusError):
            st.prbs_bits(7, seed=bad, count=10)
    with pytest.raises(st.StimulusError, match="order"):
        st.prbs_bits(8, seed=1, count=10)


def test_prbs_polarity_defaults_and_stated():
    for order, inv in ((7, False), (9, False), (15, True)):
        s = st.prbs(order=order, seed=1, bits=20, ui_s=1e-9, edge_10_90_s=TR)
        assert s.inverted is inv
        assert s.polarity_text and ("non-inverted" in s.polarity_text) == (not inv)
    s = st.prbs(order=15, seed=1, bits=20, ui_s=1e-9, edge_10_90_s=TR, inverted=False)
    assert s.inverted is False


def test_prbs_polynomials_recorded():
    assert st.PRBS_POLYNOMIALS == {7: (7, 6), 9: (9, 5), 15: (15, 14)}


# --------------------------------------------------------------------------------------- edge times

def test_sequence_edge_times_are_delay_plus_k_ui():
    ui, delay = 0.37e-9, 1.3e-9
    bits = (0, 1, 1, 0, 1, 0, 0, 1)
    s = st.sequence(bits=bits, ui_s=ui, edge_10_90_s=0.1e-9, delay_s=delay)
    want = [(delay + k * ui, "rising" if bits[k] else "falling") for k in range(1, len(bits))
            if bits[k] != bits[k - 1]]
    assert len(s.edges) == len(want)
    for (t, d), (tw, dw) in zip(s.edges, want):
        assert d == dw and t == pytest.approx(tw, rel=REL, abs=0)


def test_prbs_edge_times_no_drift_over_many_bits():
    ui = 0.1e-9 / 3
    s = st.prbs(order=9, seed=7, bits=500, ui_s=ui, edge_10_90_s=0.02e-9, delay_s=2e-9)
    for t, _ in s.edges:
        k = round((t - 2e-9) / ui)
        assert t == pytest.approx(2e-9 + k * ui, rel=REL, abs=0)


def test_edges_alternate_and_start_from_first_bit_level():
    s = st.sequence(bits=(1, 0, 0, 1), ui_s=1e-9, edge_10_90_s=TR)
    assert [d for _, d in s.edges] == ["falling", "rising"]
    assert s.initial_level == 1
    assert s.pwl.levels[0] == 1.0


# ---------------------------------------------------------------------------------- ramps and Pwl

def test_pwl_crosses_10_and_90_exactly_edge_10_90_apart():
    for build in (
        lambda: st.step(edge_10_90_s=TR, stop_s=5e-9, t0_s=1e-9),
        lambda: st.clock(frequency_hz=1e8, duty=0.4, periods=3, edge_10_90_s=TR),
        lambda: st.sequence(bits=(0, 1, 0, 1), ui_s=1e-9, edge_10_90_s=TR),
    ):
        s = build()
        assert s.ramp_s == pytest.approx(TR / 0.8, rel=REL)
        t10, t90 = _cross(s.pwl, 0.1), _cross(s.pwl, 0.9)
        assert t90 - t10 == pytest.approx(TR, rel=REL)
        # a falling edge too
    s = st.sequence(bits=(1, 0), ui_s=2e-9, edge_10_90_s=TR)
    assert _cross(s.pwl, 0.1, rising=False) - _cross(s.pwl, 0.9, rising=False) == pytest.approx(TR, rel=REL)


def test_pwl_levels_are_fractions_of_swing_and_start_at_edge_time():
    s = st.step(edge_10_90_s=TR, stop_s=5e-9, t0_s=1e-9)
    assert s.edges == ((1e-9, "rising"),)
    assert min(s.pwl.levels) == 0.0 and max(s.pwl.levels) == 1.0
    assert s.pwl.at(np.array([1e-9]))[0] == 0.0                    # ramp starts at the edge time
    assert s.pwl.at(np.array([1e-9 + TR / 0.8]))[0] == pytest.approx(1.0, rel=REL)
    assert s.stop_s == 5e-9


def test_clock_high_time_is_duty_times_period():
    f, duty = 2.5e7, 0.3
    s = st.clock(frequency_hz=f, duty=duty, periods=4, edge_10_90_s=TR, delay_s=3e-9)
    T = 1 / f
    for k in range(4):
        rise = [t for t, d in s.edges if d == "rising"][k]
        fall = [t for t, d in s.edges if d == "falling"][k]
        assert fall - rise == pytest.approx(duty * T, rel=REL)
        assert rise == pytest.approx(3e-9 + k * T, rel=REL)
    # 50 % crossings of the Pwl (equal ramps): high time = duty x period
    up, dn = _cross(s.pwl, 0.5), _cross(s.pwl, 0.5, rising=False)
    assert dn - up == pytest.approx(duty * T, rel=REL)
    assert s.stop_s == pytest.approx(3e-9 + 3 * T + duty * T + T, rel=REL)       # one period after last edge


def test_pulse_edges_and_default_stop():
    s = st.pulse(width_s=2e-9, edge_10_90_s=TR, delay_s=1e-9)
    assert [d for _, d in s.edges] == ["rising", "falling"]
    assert [t for t, _ in s.edges] == pytest.approx([1e-9, 3e-9], rel=REL)
    assert s.stop_s == pytest.approx(3e-9 + 2e-9, rel=REL)
    assert any("pulse" in a and "stop" in a for a in s.assumptions)
    assert st.pulse(width_s=2e-9, edge_10_90_s=TR, stop_s=9e-9).stop_s == 9e-9


def test_sequence_stop_defaults():
    s = st.sequence(bits=(0, 1, 0, 0, 0), ui_s=1e-9, edge_10_90_s=TR)
    assert s.stop_s == pytest.approx(5e-9, rel=REL)               # not before the last bit ends
    s2 = st.sequence(bits=(0, 1, 0), ui_s=1e-9, edge_10_90_s=TR, stop_s=7e-9)
    assert s2.stop_s == 7e-9
    s3 = st.sequence(bits=(0, 1), ui_s=1e-9, edge_10_90_s=TR)
    assert s3.stop_s == pytest.approx(2e-9, rel=REL)               # last edge + one UI


def test_step_and_pwl_require_stop():
    with pytest.raises(st.StimulusError, match="stop_s"):
        st.build_stimulus({"kind": "step", "edge_10_90_s": TR})
    with pytest.raises(st.StimulusError, match="stop_s"):
        st.build_stimulus({"kind": "pwl", "times_s": [0, 1e-9, 2e-9], "values": [0, 1, 1]})


def test_stop_before_last_ramp_end_refused():
    with pytest.raises(st.StimulusError, match="stop_s"):
        st.step(edge_10_90_s=TR, stop_s=1e-9, t0_s=1e-9)


# ----------------------------------------------------------------------------------- refusals

def test_ideal_step_refused():
    for tr in (0.0, -1e-9, float("nan"), float("inf")):
        with pytest.raises(st.StimulusError, match="edge_10_90_s"):
            st.step(edge_10_90_s=tr, stop_s=1e-9)


def test_overlapping_ramps_refused():
    # ramp = 0.25 ns; UI 0.2 ns: ramps overlap
    with pytest.raises(st.StimulusError, match="overlap"):
        st.sequence(bits=(0, 1, 0), ui_s=0.2e-9, edge_10_90_s=0.2e-9)
    with pytest.raises(st.StimulusError, match="overlap"):
        st.pulse(width_s=0.1e-9, edge_10_90_s=0.2e-9)
    with pytest.raises(st.StimulusError, match="overlap"):
        st.clock(frequency_hz=1e9, duty=0.1, periods=2, edge_10_90_s=0.2e-9)
    # exactly one ramp apart is allowed (the triangle)
    st.sequence(bits=(0, 1, 0), ui_s=TR / 0.8, edge_10_90_s=TR)


def test_bad_parameters_refused():
    bad = [
        {"kind": "clock", "frequency_hz": 1e8, "duty": 0.0, "periods": 2},
        {"kind": "clock", "frequency_hz": 1e8, "duty": 1.0, "periods": 2},
        {"kind": "clock", "frequency_hz": -1, "duty": 0.5, "periods": 2},
        {"kind": "clock", "frequency_hz": 1e8, "duty": 0.5, "periods": 0},
        {"kind": "clock", "frequency_hz": 1e8, "duty": 0.5, "periods": 2, "delay_s": -1e-9},
        {"kind": "sequence", "bits": [0, 2], "ui_s": 1e-9},
        {"kind": "sequence", "bits": [0, 0, 0], "ui_s": 1e-9},        # no edge at all
        {"kind": "sequence", "bits": [1], "ui_s": 1e-9},
        {"kind": "sequence", "bits": [0, 1], "ui_s": 0},
        {"kind": "prbs", "order": 7, "seed": 0, "bits": 8, "ui_s": 1e-9},
        {"kind": "nonsense"},
        {"kind": "clock", "frequency_hz": 1e8, "duty": 0.5, "periods": 2, "bogus": 1},
        {"kind": "step", "stop_s": 1e-9, "t0_s": -1.0},
    ]
    for spec in bad:
        spec = {"edge_10_90_s": TR, **spec}
        with pytest.raises(st.StimulusError):
            st.build_stimulus(spec)


def test_edge_count_bounded():
    with pytest.raises(st.StimulusError, match="edges"):
        st.clock(frequency_hz=1e6, duty=0.5, periods=st.MAX_EDGES, edge_10_90_s=TR)


# ------------------------------------------------------------------------------------------ pwl

def test_pwl_kind_edges_and_values():
    s = st.pwl(times_s=(0.0, 1e-9, 1.5e-9, 4e-9, 4.5e-9), values=(0.0, 0.0, 1.0, 1.0, 0.0),
               stop_s=8e-9)
    assert s.edges == ((1e-9, "rising"), (4e-9, "falling"))
    assert s.edge_10_90_s is None or s.edge_10_90_s > 0
    assert s.pwl.levels[0] == 0.0
    assert s.stop_s == 8e-9


def test_pwl_kind_unrepresentable_as_edges_has_none():
    s = st.pwl(times_s=(0.0, 1e-9, 2e-9), values=(0.0, 0.5, 0.0), stop_s=3e-9)
    assert s.edges is None
    assert any("edge list" in w for w in s.warnings)


def test_pwl_kind_refusals():
    with pytest.raises(st.StimulusError, match="jump|ideal"):
        st.pwl(times_s=(0.0, 1e-9, 1e-9, 2e-9), values=(0.0, 0.0, 1.0, 1.0), stop_s=3e-9)
    with pytest.raises(st.StimulusError, match="fraction|0 and 1"):
        st.pwl(times_s=(0.0, 1e-9), values=(0.0, 1.5), stop_s=3e-9)
    with pytest.raises(st.StimulusError):
        st.pwl(times_s=(0.0, 1e-9, 0.5e-9), values=(0.0, 1.0, 0.0), stop_s=3e-9)
    with pytest.raises(st.StimulusError, match="stop_s"):
        st.pwl(times_s=(0.0, 1e-9), values=(0.0, 1.0), stop_s=0.5e-9)


# ------------------------------------------------------------------------------- spec dispatch

def test_build_stimulus_from_project_key():
    s = st.build_stimulus({"kind": "clock", "frequency_hz": 2.5e7, "duty": 0.5, "periods": 3,
                           "edge_10_90_s": 1e-9})
    assert s.kind == "clock" and len(s.edges) == 6
    p = st.build_stimulus({"kind": "prbs", "order": 7, "seed": 5, "bits": 30, "ui_s": 4e-9,
                           "edge_10_90_s": 1e-9})
    assert p.kind == "prbs" and p.bits is not None and len(p.bits) == 30
    assert p.assumptions and p.stop_s > 0
    assert math.isfinite(p.pwl.times_s[-1])
