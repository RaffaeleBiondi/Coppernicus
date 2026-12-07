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
def test_prbs_period_and_ones(order, inverted, si_row):
    n = 2 ** order - 1
    bits = st.prbs_bits(order, seed=1, count=2 * n, inverted=inverted)
    assert bits[:n] == bits[n:]                              # period divides 2^n - 1
    for p in range(1, n):                                    # no shorter period: every proper divisor
        if n % p == 0:
            assert bits[p:p + n] != bits[:n]
    ones = sum(bits[:n])
    si_row("2.3-prbs-period", case=f"PRBS{order} {'inverted' if inverted else 'non-inverted'}")
    assert ones == (2 ** (order - 1) - 1 if inverted else 2 ** (order - 1))


@pytest.mark.parametrize("order", [7, 9, 15])
def test_prbs_maximal_length_every_state_once(order):
    """Over one period the n-bit windows are all the non-zero n-bit words exactly once."""
    n = 2 ** order - 1
    bits = st.prbs_bits(order, seed=1, count=n + order - 1, inverted=False)
    words = {tuple(bits[i:i + order]) for i in range(n)}
    assert len(words) == n and tuple([0] * order) not in words


@pytest.mark.parametrize("order", [7, 9, 15])
def test_prbs_same_seed_identical_other_seed_cyclic_shift(order, si_row):
    n = 2 ** order - 1
    a = st.prbs_bits(order, seed=1, count=n)
    si_row("2.3-prbs-seed", case=f"PRBS{order}")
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


def test_prbs_citation_says_which_orders_are_verified():
    """PRBS9 and PRBS15 are verified against O.150 §5.1 / §5.3 (Task 6.7, X7); PRBS7 has no O.150 clause."""
    def cite(order):
        notes = st.prbs(order=order, seed=1, bits=20, ui_s=1e-9, edge_10_90_s=TR).assumptions
        (c,) = [a for a in notes if "O.150" in a]
        return c
    for order, clause in ((9, "§5.1"), (15, "§5.3")):
        c = cite(order)
        assert "UNVERIFIED" not in c and "verified" in c and clause in c and f"PRBS{order}" in c, c
    c = cite(7)
    assert "UNVERIFIED" in c and "no 127-bit sequence" in c, c


# --------------------------------------------------------------------------------------- edge times

def test_sequence_edge_times_are_delay_plus_k_ui(si_row):
    ui, delay = 0.37e-9, 1.3e-9
    bits = (0, 1, 1, 0, 1, 0, 0, 1)
    s = st.sequence(bits=bits, ui_s=ui, edge_10_90_s=0.1e-9, delay_s=delay)
    want = [(delay + k * ui, "rising" if bits[k] else "falling") for k in range(1, len(bits))
            if bits[k] != bits[k - 1]]
    assert len(s.edges) == len(want)
    for (t, d), (tw, dw) in zip(s.edges, want):
        si_row("2.3-edge-times", abs(t - tw) / abs(tw), REL, case="sequence")
        assert d == dw and t == pytest.approx(tw, rel=REL, abs=0)


def test_prbs_edge_times_no_drift_over_many_bits(si_row):
    ui = 0.1e-9 / 3
    s = st.prbs(order=9, seed=7, bits=500, ui_s=ui, edge_10_90_s=0.02e-9, delay_s=2e-9)
    for t, _ in s.edges:
        k = round((t - 2e-9) / ui)
        si_row("2.3-edge-times", abs(t - (2e-9 + k * ui)) / (2e-9 + k * ui), REL, case="PRBS9 500 bits")
        assert t == pytest.approx(2e-9 + k * ui, rel=REL, abs=0)


def test_edges_alternate_and_start_from_first_bit_level():
    s = st.sequence(bits=(1, 0, 0, 1), ui_s=1e-9, edge_10_90_s=TR)
    assert [d for _, d in s.edges] == ["falling", "rising"]
    assert s.initial_level == 1
    assert s.pwl.levels[0] == 1.0


def test_the_initial_level_names_its_unit():
    """Step C fix wave E-M11 (GC3): the level at t = 0 is named as a fraction of the swing, the old name
    kept as an alias reading the same field (a pwl starting at 0.25 of the swing, a sequence at 1)."""
    p = st.pwl(times_s=(0.0, 1e-9, 2e-9), values=(0.25, 0.25, 1.0), stop_s=3e-9)
    assert p.initial_level_fraction_of_swing == pytest.approx(0.25, rel=REL, abs=0.0)
    q = st.sequence(bits=(1, 0), ui_s=1e-9, edge_10_90_s=TR)
    assert q.initial_level_fraction_of_swing == pytest.approx(1.0, rel=REL, abs=0.0)
    for s in (p, q):
        assert s.initial_level == pytest.approx(s.initial_level_fraction_of_swing, rel=REL, abs=0.0)


# ---------------------------------------------------------------------------------- ramps and Pwl

def test_pwl_crosses_10_and_90_exactly_edge_10_90_apart(si_row):
    for build in (
        lambda: st.step(edge_10_90_s=TR, stop_s=5e-9, t0_s=1e-9),
        lambda: st.clock(frequency_hz=1e8, duty=0.4, periods=3, edge_10_90_s=TR),
        lambda: st.sequence(bits=(0, 1, 0, 1), ui_s=1e-9, edge_10_90_s=TR),
    ):
        s = build()
        assert s.ramp_s == pytest.approx(TR / 0.8, rel=REL, abs=0.0)
        t10, t90 = _cross(s.pwl, 0.1), _cross(s.pwl, 0.9)
        si_row("2.3-pwl-10-90", abs((t90 - t10) - TR) / TR, REL, case="step, clock, sequence")
        assert t90 - t10 == pytest.approx(TR, rel=REL, abs=0.0)
        # a falling edge too
    s = st.sequence(bits=(1, 0), ui_s=2e-9, edge_10_90_s=TR)
    assert _cross(s.pwl, 0.1, rising=False) - _cross(s.pwl, 0.9, rising=False) == pytest.approx(TR, rel=REL,
                                                                                                abs=0.0)


def test_pwl_levels_are_fractions_of_swing_and_start_at_edge_time():
    s = st.step(edge_10_90_s=TR, stop_s=5e-9, t0_s=1e-9)
    assert s.edges == ((1e-9, "rising"),)
    assert min(s.pwl.levels) == 0.0 and max(s.pwl.levels) == 1.0
    assert s.pwl.at(np.array([1e-9]))[0] == 0.0                    # ramp starts at the edge time
    assert s.pwl.at(np.array([1e-9 + TR / 0.8]))[0] == pytest.approx(1.0, rel=REL, abs=0.0)
    assert s.stop_s == 5e-9


def test_clock_high_time_is_duty_times_period(si_row):
    f, duty = 2.5e7, 0.3
    s = st.clock(frequency_hz=f, duty=duty, periods=4, edge_10_90_s=TR, delay_s=3e-9)
    T = 1 / f
    for k in range(4):
        rise = [t for t, d in s.edges if d == "rising"][k]
        fall = [t for t, d in s.edges if d == "falling"][k]
        assert fall - rise == pytest.approx(duty * T, rel=REL, abs=0.0)
        assert rise == pytest.approx(3e-9 + k * T, rel=REL, abs=0.0)
    # 50 % crossings of the Pwl (equal ramps): high time = duty x period
    up, dn = _cross(s.pwl, 0.5), _cross(s.pwl, 0.5, rising=False)
    si_row("2.3-clock-duty", abs((dn - up) - duty * T) / (duty * T), REL, case="duty 0.3, 50 % crossings")
    assert dn - up == pytest.approx(duty * T, rel=REL, abs=0.0)
    assert s.stop_s == pytest.approx(3e-9 + 3 * T + duty * T + T, rel=REL,
                                     abs=0.0)       # one period after last edge


def test_pulse_edges_and_default_stop():
    s = st.pulse(width_s=2e-9, edge_10_90_s=TR, delay_s=1e-9)
    assert [d for _, d in s.edges] == ["rising", "falling"]
    assert [t for t, _ in s.edges] == pytest.approx([1e-9, 3e-9], rel=REL, abs=0.0)
    assert s.stop_s == pytest.approx(3e-9 + 2e-9, rel=REL, abs=0.0)
    assert any("pulse" in a and "stop" in a for a in s.assumptions)
    assert st.pulse(width_s=2e-9, edge_10_90_s=TR, stop_s=9e-9).stop_s == 9e-9


def test_sequence_stop_defaults():
    s = st.sequence(bits=(0, 1, 0, 0, 0), ui_s=1e-9, edge_10_90_s=TR)
    assert s.stop_s == pytest.approx(5e-9, rel=REL, abs=0.0)               # not before the last bit ends
    s2 = st.sequence(bits=(0, 1, 0), ui_s=1e-9, edge_10_90_s=TR, stop_s=7e-9)
    assert s2.stop_s == 7e-9
    s3 = st.sequence(bits=(0, 1), ui_s=1e-9, edge_10_90_s=TR)
    assert s3.stop_s == pytest.approx(2e-9, rel=REL, abs=0.0)               # last edge + one UI


def test_step_and_pwl_require_stop():
    with pytest.raises(st.StimulusError, match="stop_s"):
        st.build_stimulus({"kind": "step"}, edge_10_90_s=TR)
    with pytest.raises(st.StimulusError, match="stop_s"):
        st.build_stimulus({"kind": "pwl", "times_s": [0, 1e-9, 2e-9], "values_fraction": [0, 1, 1]})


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
        {"kind": "step", "stop_s": 1e-9, "delay_s": -1.0},
    ]
    for spec in bad:
        with pytest.raises(st.StimulusError):
            st.build_stimulus(spec, edge_10_90_s=TR)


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
    """The project's own form (Task P keys, the A4 example): no edge key in it, the driver's edge given
    beside it; the defaults (duty 0.5, seed 1) as the project documents them, stated."""
    s = st.build_stimulus({"kind": "clock", "frequency_hz": 2.5e7, "duty": 0.5, "periods": 3},
                          edge_10_90_s=1e-9)
    assert s.kind == "clock" and len(s.edges) == 6
    p = st.build_stimulus({"kind": "prbs", "order": 7, "seed": 5, "bits": 30, "ui_s": 4e-9},
                          edge_10_90_s=1e-9)
    assert p.kind == "prbs" and p.bits is not None and len(p.bits) == 30 and p.seed == 5
    assert p.assumptions and p.stop_s > 0
    assert math.isfinite(p.pwl.times_s[-1])
    d = st.build_stimulus({"kind": "prbs", "order": 7, "bits": 30, "ui_s": 4e-9}, edge_10_90_s=1e-9)
    assert d.seed == 1 and any("seed" in a and "default" in a for a in d.assumptions)
    c = st.build_stimulus({"kind": "clock", "frequency_hz": 2.5e7, "periods": 3}, edge_10_90_s=1e-9)
    assert any("duty" in a and "default" in a for a in c.assumptions)


# ------------------------------------------------------------- one schema (Step C fix wave, E-I1/V-I1)

PROJECT_KINDS = {      # each kind as the project file writes it (Task P keys)
    "step": {"kind": "step", "delay_s": 0.5e-9, "stop_s": 5e-9},
    "pulse": {"kind": "pulse", "width_s": 2e-9, "delay_s": 1e-9},
    "clock": {"kind": "clock", "frequency_hz": 2.5e7, "duty": 0.5, "periods": 3},
    "sequence": {"kind": "sequence", "bits": "0110", "ui_s": 1e-9, "delay_s": 0.3e-9},
    "pwl": {"kind": "pwl", "times_s": [0.0, 1e-9, 1.4e-9, 3e-9], "values_fraction": [0.0, 0.0, 1.0, 1.0],
            "stop_s": 4e-9},
    "prbs": {"kind": "prbs", "order": 7, "bits": 30, "ui_s": 4e-9},
}


@pytest.mark.parametrize("kind", list(PROJECT_KINDS))
def test_every_project_kind_loads_saves_loads_and_builds(kind, tmp_path):
    """E-I1 gate: every kind goes from the project file (load, save, load) to a Stimulus, built from
    the loaded SiStimulus and from the saved mapping alike; the keys mean what the project says
    (delay_s the first edge, values_fraction the levels, bits a 0/1 string)."""
    import yaml

    from coppernicus.project import Project
    path = tmp_path / "p.coppernicus.yml"
    path.write_text(yaml.safe_dump({"board": "b.kicad_pcb", "rails": [],
                                    "si": {"channels": [{"name": "C", "stimulus": PROJECT_KINDS[kind]}]}},
                                   sort_keys=False))
    first = Project.load(path)
    first.save()
    again = Project.load(path)
    assert again.si == first.si
    loaded = again.si.channels[0].stimulus
    saved = yaml.safe_load(path.read_text())["si"]["channels"][0]["stimulus"]
    a = st.build_stimulus(loaded, edge_10_90_s=TR)
    b = st.build_stimulus(saved, edge_10_90_s=TR)
    assert a.kind == b.kind == kind and a.edges == b.edges and a.pwl == b.pwl and a.stop_s == b.stop_s
    spec = PROJECT_KINDS[kind]
    if kind in ("step", "pulse"):
        assert a.edges[0][0] == pytest.approx(spec["delay_s"], rel=REL, abs=0.0)
    if kind == "sequence":
        assert a.bits == (0, 1, 1, 0) and a.edges[0][0] == pytest.approx(0.3e-9 + 1e-9, rel=REL, abs=0.0)
    if kind == "pwl":
        assert a.pwl.levels[:4] == tuple(spec["values_fraction"])


def test_build_stimulus_takes_only_the_project_keys():
    """The engine's old keyword names are not a second schema: an edge, ``t0_s`` or ``values`` in the
    mapping are unknown keys, named."""
    for spec, key in (({"kind": "step", "stop_s": 5e-9, "edge_10_90_s": TR}, "edge_10_90_s"),
                      ({"kind": "step", "stop_s": 5e-9, "t0_s": 1e-9}, "t0_s"),
                      ({"kind": "pwl", "times_s": [0, 1e-9], "values": [0, 1], "stop_s": 2e-9}, "values")):
        with pytest.raises(st.StimulusError, match=key):
            st.build_stimulus(spec, edge_10_90_s=TR)


def test_an_edge_kind_takes_the_drivers_edge():
    """A simple driver's edge is its edge_10_90_s; an IBIS driver's comes from its model as a 0-100 %
    ramp (``extract.ramp_time_0_100_s``): either is given, never both, and an edge kind needs one; a pwl
    carries its own ramps."""
    spec = {"kind": "step", "stop_s": 5e-9}
    with pytest.raises(st.StimulusError, match="edge"):
        st.build_stimulus(spec)
    with pytest.raises(st.StimulusError, match="not both"):
        st.build_stimulus(spec, edge_10_90_s=TR, ramp_0_100_s=TR / 0.8)
    ramp = 0.3837e-9
    s = st.build_stimulus(spec, ramp_0_100_s=ramp)
    assert s.ramp_s == pytest.approx(ramp, rel=REL, abs=0.0)
    assert s.edge_10_90_s == pytest.approx(0.8 * ramp, rel=REL, abs=0.0)
    assert any("0-100 %" in a and "driver" in a for a in s.assumptions)
    p = st.build_stimulus(PROJECT_KINDS["pwl"])
    assert p.kind == "pwl" and p.edge_10_90_s is None


def test_build_refuses_an_invalid_programmatic_stimulus():
    """An SiStimulus built in code goes through the same validator as the file: a field of another kind
    away from its default (the file could not hold it) and a value the load refuses are errors."""
    from coppernicus.project import SiStimulus
    with pytest.raises(st.StimulusError, match="width_s"):
        st.build_stimulus(SiStimulus("step", stop_s=5e-9, width_s=1e-9), edge_10_90_s=TR)
    with pytest.raises(st.StimulusError, match="ui_s"):
        st.build_stimulus(SiStimulus("sequence", bits="01", ui_s=-1e-9), edge_10_90_s=TR)


# ------------------------------------------------------------------------- pwl rise time (E-I2)

def test_pwl_rise_time_is_its_shortest_level_change():
    """E-I2: a pwl's t_r (its ``ramp_s``, 0-100 %) is its shortest segment that changes level (a flat
    segment is no edge); 1e-9 relative (an identity of its points)."""
    s = st.pwl(times_s=(0.0, 1e-9, 1.2e-9, 3e-9, 3.05e-9, 4e-9), values=(0.0, 0.0, 1.0, 1.0, 0.5, 0.5),
               stop_s=5e-9)
    assert s.ramp_s == pytest.approx(0.05e-9, rel=REL, abs=0.0)
    assert s.edge_10_90_s is None                         # no single edge: the simple driver's check skips
    assert any("shortest" in a and "0-100 %" in a for a in s.assumptions)
    fast = st.pwl(times_s=[0.0, 1e-9, 1e-9 + 1e-15, 3e-9], values=[0.0, 0.0, 1.0, 1.0], stop_s=4e-9)
    assert fast.ramp_s == pytest.approx(1e-15, rel=1e-6, abs=0.0)   # the review's probe: honest, not hidden


def test_a_zero_time_pwl_change_is_refused_with_a_hint():
    with pytest.raises(st.StimulusError, match="rise time"):
        st.pwl(times_s=(0.0, 1e-9, 1e-9, 2e-9), values=(0.0, 0.0, 1.0, 1.0), stop_s=3e-9)
    with pytest.raises(st.StimulusError, match="rise time"):
        st.build_stimulus({"kind": "pwl", "times_s": [0.0, 1e-9, 1e-9], "values_fraction": [0.0, 0.0, 1.0],
                           "stop_s": 3e-9})
