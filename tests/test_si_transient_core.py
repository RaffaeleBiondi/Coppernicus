"""Task 0.1a gates: circuit IR and the fixed-step nodal engine (linear lumped elements).

Analytic references, written inline (coordinator ruling: the shared oracle package tests/si_refs is
written in parallel by its own task):

* RC charge, ideal step V at t = 0 into an uncharged C through R:
  v_C(t) = V (1 − e^(−t/RC)). Nilsson & Riedel, *Electric Circuits*, ch. 7 (step response of RC
  circuits).
* RC driven by a linear ramp 0 → V over T_r (input u = a·t, a = V/T_r, then V), uncharged C:
  v' = (u − v)/τ, τ = RC. For t <= T_r: particular solution a(t − τ), homogeneous C·e^(−t/τ),
  v(0) = 0 gives v(t) = a (t − τ + τ e^(−t/τ)). For t >= T_r, by superposition of the ramp and the
  ramp delayed by T_r with opposite sign: v(t) = V − (V τ/T_r)(e^(T_r/τ) − 1) e^(−t/τ).
* Series RLC, ideal step V at t = 0, v_C(0) = 0, i(0) = 0, underdamped (α < ω0):
  v_C(t) = V [1 − e^(−αt) (cos ω_d t + (α/ω_d) sin ω_d t)], α = R/(2L), ω0² = 1/(LC),
  ω_d = √(ω0² − α²). Ibid., ch. 8 (step response of a series RLC circuit). Derivation: v_C'' +
  (R/L) v_C' + v_C/(LC) = V/(LC) with v_C(0) = 0 and v_C'(0) = i(0)/C = 0 gives
  v_C = V + e^(−αt)(A cos ω_d t + B sin ω_d t), A = −V, B = αA/ω_d.

Sign convention of the recorded source currents (SPICE): positive = into the source's + terminal,
through the source to its − terminal; a source delivering power has a negative current.
"""

import math

import numpy as np
import pytest

from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.circuit import (
    Capacitor,
    Circuit,
    CircuitError,
    CurrentSource,
    Dc,
    Inductor,
    Pulse,
    Pwl,
    Resistor,
    Step,
    VoltageSource,
)
from coppernicus.engine.solve import Cancelled

EXACT = 1e-9        # GC9: exact-by-construction identities (the same arithmetic, a stored or parsed
                    # value, a sum of exact inputs): 1e-9 relative, no absolute floor


def observed_orders(errors):
    """log2 of successive error ratios for runs whose step halves each time."""
    return [math.log2(errors[i] / errors[i + 1]) for i in range(len(errors) - 1)]


# ---------------------------------------------------------------------------------------- RC gate

RC_R, RC_C, RC_V = 50.0, 10e-12, 3.3
RC_TAU = RC_R * RC_C


def rc_circuit():
    return Circuit(
        nodes=["in", "out"],
        elements=[
            VoltageSource("V1", "in", "0", Step(0.0, RC_V, t0_s=0.0, rise_s=0.0)),
            Resistor("R1", "in", "out", RC_R),
            Capacitor("C1", "out", "0", RC_C),
        ],
        probes=["out"],
    )


def rc_max_error(h):
    res = tr.simulate(rc_circuit(), step_s=h, stop_s=5 * RC_TAU)
    exact = RC_V * (1.0 - np.exp(-res.times_s / RC_TAU))
    return float(np.max(np.abs(res.node_voltages_v["out"] - exact)))


def test_gate_rc_charge_accuracy_and_order(si_row):
    errors = [rc_max_error(RC_TAU / (100 * 2 ** k)) for k in range(4)]
    print(f"\nRC max abs error at h = RC/100, /200, /400, /800: {errors}; "
          f"orders {observed_orders(errors)}")
    si_row("0.1a-rc-error", errors[0], 1e-4 * RC_V, case="h = RC/100")
    assert errors[0] <= 1e-4 * RC_V
    for order in observed_orders(errors):
        si_row("0.1a-rc-order", abs(order - 2.0), 0.2, case="three halvings")
        assert abs(order - 2.0) <= 0.2


# ------------------------------------------------------------------------------- series RLC gate

RLC_R, RLC_L, RLC_C, RLC_V = 10.0, 10e-9, 10e-12, 1.0


def rlc_exact(t):
    alpha = RLC_R / (2 * RLC_L)
    wd = math.sqrt(1.0 / (RLC_L * RLC_C) - alpha ** 2)
    return RLC_V * (1.0 - np.exp(-alpha * t) * (np.cos(wd * t) + alpha / wd * np.sin(wd * t)))


def rlc_max_error(h):
    c = Circuit(
        nodes=["in", "a", "out"],
        elements=[
            VoltageSource("V1", "in", "0", Step(0.0, RLC_V)),
            Resistor("R1", "in", "a", RLC_R),
            Inductor("L1", "a", "out", RLC_L),
            Capacitor("C1", "out", "0", RLC_C),
        ],
        probes=["out"],
    )
    res = tr.simulate(c, step_s=h, stop_s=5e-9)
    return float(np.max(np.abs(res.node_voltages_v["out"] - rlc_exact(res.times_s))))


def test_gate_series_rlc_underdamped(si_row):
    alpha = RLC_R / (2 * RLC_L)
    assert alpha ** 2 < 1.0 / (RLC_L * RLC_C)            # underdamped, as the gate states
    steps = [1e-12 / 2 ** k for k in range(4)]            # 1, 0.5, 0.25, 0.125 ps
    errors = [rlc_max_error(h) for h in steps]
    print(f"\nRLC max abs error at h = 1, 0.5, 0.25, 0.125 ps: {errors}; "
          f"orders {observed_orders(errors)}")
    si_row("0.1a-rlc-error", errors[0], 1e-4, case="h = 1 ps")
    assert errors[0] <= 1e-4
    for order in observed_orders(errors):
        si_row("0.1a-rlc-order", abs(order - 2.0), 0.2, case="three halvings")
        assert abs(order - 2.0) <= 0.2


# ---------------------------------------------------------------------------------- LC energy gate

def test_gate_lc_free_oscillation_energy(si_row):
    lv, cv = 10e-9, 10e-12
    period = 2 * math.pi * math.sqrt(lv * cv)
    c = Circuit(
        nodes=["top", "m"],
        elements=[
            Capacitor("C1", "top", "0", cv, v0_v=1.0),
            Inductor("L1", "top", "m", lv, i0_a=0.0),
            VoltageSource("VA", "m", "0", Dc(0.0)),       # ammeter: its current is L1's
        ],
        probes=["top"],
    )
    res = tr.simulate(c, step_s=period / 100, stop_s=100 * period)
    assert res.be_intervals == 0                          # no source: no discontinuity, no BE
    v, i = res.node_voltages_v["top"], res.source_currents_a["VA"]
    energy = 0.5 * cv * v ** 2 + 0.5 * lv * i ** 2
    e0 = 0.5 * cv * 1.0 ** 2
    print(f"\nLC energy after 100 periods: relative deviation {energy[-1] / e0 - 1:.3e} "
          f"(largest over the run {np.max(np.abs(energy / e0 - 1)):.3e}); t_end/T = "
          f"{res.times_s[-1] / period:.4f}")
    assert res.times_s[-1] >= 100 * period * (1 - 1e-12)
    si_row("0.1a-lc-energy", abs(energy[-1] / e0 - 1.0), 1e-9, case="after 100 periods")
    assert abs(energy[-1] / e0 - 1.0) <= 1e-9


# ------------------------------------------------------------------- passive network, sources off

def test_gate_passive_rlc_energy_never_increases(si_row):
    c1, c2, l1, l2 = 5e-12, 2e-12, 8e-9, 4e-9
    t_off = 1.2e-9                                         # end of the source's fall to 0 V
    c = Circuit(
        nodes=["s", "a", "b1", "b", "c", "d"],
        elements=[
            VoltageSource("V1", "s", "0", Step(1.0, 0.0, t0_s=1.0e-9, rise_s=0.2e-9)),
            Resistor("R1", "s", "a", 50.0),
            Capacitor("C1", "a", "0", c1),
            Inductor("L1", "a", "b1", l1),
            VoltageSource("VA1", "b1", "b", Dc(0.0)),      # ammeter for L1
            Resistor("R2", "b", "c", 20.0),
            Capacitor("C2", "c", "0", c2),
            Inductor("L2", "c", "d", l2),
            VoltageSource("VA2", "d", "0", Dc(0.0)),       # ammeter for L2
            Resistor("R3", "c", "0", 1000.0),
        ],
        probes=["a", "c"],
    )
    res = tr.simulate(c, step_s=10e-12, stop_s=20e-9)
    va, vc = res.node_voltages_v["a"], res.node_voltages_v["c"]
    i1, i2 = res.source_currents_a["VA1"], res.source_currents_a["VA2"]
    energy = 0.5 * c1 * va ** 2 + 0.5 * c2 * vc ** 2 + 0.5 * l1 * i1 ** 2 + 0.5 * l2 * i2 ** 2
    off = np.nonzero(res.times_s >= t_off)[0]
    e = energy[off]
    growth = np.max(e[1:] / e[:-1] - 1.0)
    print(f"\npassive RLC after the sources are off: largest step-to-step relative energy change "
          f"{growth:.3e}; energy {e[0]:.4e} J -> {e[-1]:.4e} J")
    assert energy[0] > 0 and e[-1] < 1e-3 * e[0]           # stored energy present, then dissipated
    si_row("0.1a-passive", growth, 1e-12, case="sources off")
    assert np.all(e[1:] <= e[:-1] * (1.0 + 1e-12))


# --------------------------------------------------------------------------------- stiff step gate

STIFF_R, STIFF_C, STIFF_V, STIFF_H = 1e-3, 10e-12, 1.0, 1e-12      # h/τ = 100


def stiff_capacitor_current(be_substeps):
    c = Circuit(
        nodes=["in", "c"],
        elements=[
            VoltageSource("V1", "in", "0", Step(0.0, STIFF_V)),
            Resistor("R1", "in", "c", STIFF_R),
            Capacitor("C1", "c", "0", STIFF_C),
        ],
        probes=["c"],
    )
    res = tr.simulate(c, step_s=STIFF_H, stop_s=300 * STIFF_H, be_substeps=be_substeps)
    return -res.source_currents_a["V1"]                    # series loop: i_C = −i_V1


def sign_alternations(i, floor):
    """Consecutive samples of opposite sign, both above ``floor`` in magnitude."""
    big = np.abs(i) > floor
    return int(np.sum((i[:-1] * i[1:] < 0) & big[:-1] & big[1:]))


def test_gate_stiff_step_no_ringing_after_be(si_row):
    """Ideal 1 V step through 1 mΩ into 10 pF (τ = 10 fs) at h = 1 ps. The BE sub-steps cover the
    first interval (0, h]; from t = h on the capacitor current must not alternate in sign.
    Trapezoidal multiplies any residual of this mode by (2 − h/τ)/(2 + h/τ) = −0.96 per step, so
    "no alternation" is counted above a stated roundoff floor: 1e-12 of the step's scale V/R."""
    floor = 1e-12 * STIFF_V / STIFF_R
    i_c = stiff_capacitor_current(tr.BE_SUBSTEPS)
    post = i_c[1:]                                         # samples at t ≥ h, after the BE steps
    print(f"\nstiff step: largest |i_C| after the BE steps = {np.max(np.abs(post)):.3e} A "
          f"= {np.max(np.abs(post)) / (STIFF_V / STIFF_R):.3e} V/R (h = {STIFF_H:g} s)")
    si_row("0.1a-stiff", sign_alternations(post, floor), 0, case="1 mohm into 10 pF, h/tau 100")
    assert sign_alternations(post, floor) == 0
    assert np.max(np.abs(post)) <= floor                  # what the count rests on: damped below it


def test_stiff_step_negative_control_rings_without_be():
    """The same circuit with the BE stage disabled rings: the gate's measure detects it."""
    i_c = stiff_capacitor_current(0)
    count = sign_alternations(i_c[1:], 1e-12 * STIFF_V / STIFF_R)
    print(f"\nstiff step without BE: {count} sign alternations in 299 sample pairs")
    assert count >= 100


# ---------------------------------------------------------------------- build validation (gate)

def test_unknown_node_names_the_element():
    with pytest.raises(CircuitError, match="'R1'.*unknown node 'x'"):
        Circuit(nodes=["a"], elements=[Resistor("R1", "a", "x", 1.0), Resistor("R2", "a", "0", 1.0)])


def test_floating_node_through_capacitor_raises():
    with pytest.raises(CircuitError, match="node 'b' has no DC path to ground.*C1"):
        Circuit(nodes=["a", "b"], elements=[
            Resistor("R1", "a", "0", 1.0), Capacitor("C1", "a", "b", 1e-12)])


def test_node_held_only_by_current_source_is_floating():
    with pytest.raises(CircuitError, match="node 'a' has no DC path to ground.*I1"):
        Circuit(nodes=["a"], elements=[
            CurrentSource("I1", "0", "a", Dc(1e-3)), Capacitor("C1", "a", "0", 1e-12)])


def test_dc_paths_through_r_l_and_voltage_sources_are_accepted():
    Circuit(nodes=["a", "b", "c"], elements=[
        VoltageSource("V1", "a", "0", Dc(1.0)), Inductor("L1", "a", "b", 1e-9),
        Resistor("R1", "b", "c", 1.0), Resistor("R2", "c", "0", 1.0)])


@pytest.mark.parametrize("element, field", [
    (Resistor("R1", "a", "0", 0.0), "r_ohm"),
    (Resistor("R1", "a", "0", -5.0), "r_ohm"),
    (Resistor("R1", "a", "0", math.nan), "r_ohm"),
    (Capacitor("R1", "a", "0", 0.0), "c_f"),
    (Capacitor("R1", "a", "0", -1e-12), "c_f"),
    (Inductor("R1", "a", "0", 0.0), "l_h"),
    (Inductor("R1", "a", "0", -1e-9), "l_h"),
])
def test_non_positive_values_raise_with_the_element_named(element, field, si_row):
    si_row("0.1a-build-errors", case="non-positive values")
    others = [Resistor("Rg", "a", "0", 1.0)]
    with pytest.raises(CircuitError, match=f"'R1'.*{field}"):
        Circuit(nodes=["a"], elements=[element] + others)


class FourTerminal:
    """Test-only IR element with four terminals (no device: it is only validated)."""

    def __init__(self, name, terms):
        self.name, self.terms = name, terms

    def terminals(self):
        return self.terms

    def dc_edges(self):
        return ()

    def problems(self):
        return []


def test_other_build_errors(si_row):
    si_row("0.1a-build-errors", case="other build errors")
    with pytest.raises(CircuitError, match="'R1' is used twice"):
        Circuit(nodes=["a"], elements=[Resistor("R1", "a", "0", 1.0), Resistor("R1", "a", "0", 2.0)])
    with pytest.raises(CircuitError, match="probe 'zz'"):
        Circuit(nodes=["a"], elements=[Resistor("R1", "a", "0", 1.0)], probes=["zz"])
    with pytest.raises(CircuitError, match="'R1'.*both terminals"):
        Circuit(nodes=["a"], elements=[Resistor("R1", "a", "a", 1.0), Resistor("R2", "a", "0", 1.0)])
    with pytest.raises(CircuitError, match="'V1'.*rise_s"):
        Circuit(nodes=["a"], elements=[VoltageSource("V1", "a", "0", Step(0, 1, rise_s=-1e-12))])
    with pytest.raises(CircuitError, match="'V1'.*non-decreasing"):
        Circuit(nodes=["a"], elements=[VoltageSource("V1", "a", "0", Pwl((0, 2e-9, 1e-9), (0, 1, 2)))])
    with pytest.raises(CircuitError, match="'V1'.*period_s"):
        Circuit(nodes=["a"], elements=[
            VoltageSource("V1", "a", "0", Pulse(0, 1, 0, 1e-9, 1e-9, 1e-9, period_s=2e-9))])
    with pytest.raises(CircuitError, match="'R1'.*r_ohm"):          # a numeric string is not a value
        Circuit(nodes=["a"], elements=[Resistor("R1", "a", "0", "50")])
    # an ideal step (rise 0) is valid
    Circuit(nodes=["a"], elements=[VoltageSource("V1", "a", "0", Step(0, 1, rise_s=0.0))])
    # an element with more than two terminals may tie several to one node (an MTL's ends to ground)
    Circuit(nodes=["a", "b"], elements=[Resistor("R1", "a", "0", 1.0), Resistor("R2", "b", "0", 1.0),
                                        FourTerminal("X1", ("a", "0", "b", "0"))])


# -------------------------------------------------------------- initial operating point checks

def test_inductor_across_voltage_source_is_a_dc_loop():
    c = Circuit(nodes=["a"], elements=[VoltageSource("V1", "a", "0", Dc(1.0)),
                                      Inductor("L1", "a", "0", 1e-9)])
    with pytest.raises(CircuitError, match="loop.*(L1.*V1|V1.*L1)"):
        tr.simulate(c, step_s=1e-12, stop_s=1e-11)


def test_precharged_capacitor_across_inductor_without_initial_current():
    c = Circuit(nodes=["a"], elements=[Capacitor("C1", "a", "0", 1e-12, v0_v=1.0),
                                      Inductor("L1", "a", "0", 1e-9)])
    with pytest.raises(CircuitError, match="loop.*(C1.*L1|L1.*C1)"):
        tr.simulate(c, step_s=1e-12, stop_s=1e-11)


def test_node_held_by_inductor_with_initial_current_only():
    c = Circuit(nodes=["a"], elements=[CurrentSource("I1", "0", "a", Dc(1e-3)),
                                      Inductor("L1", "a", "0", 1e-9, i0_a=1e-3),
                                      Capacitor("C1", "a", "0", 1e-12)])
    with pytest.raises(CircuitError, match="node 'a'.*undetermined"):
        tr.simulate(c, step_s=1e-12, stop_s=1e-11)


def test_initial_condition_rc_discharge_starts_trapezoidal():
    """A capacitor precharged to 1 V discharging through R: no source, so no BE step; the
    trapezoidal start from the consistent initial state is second order from t = 0."""
    c = Circuit(nodes=["a"], elements=[Capacitor("C1", "a", "0", RC_C, v0_v=1.0),
                                      Resistor("R1", "a", "0", RC_R)], probes=["a"])
    res = tr.simulate(c, step_s=RC_TAU / 100, stop_s=5 * RC_TAU)
    assert res.be_intervals == 0
    err = np.max(np.abs(res.node_voltages_v["a"] - np.exp(-res.times_s / RC_TAU)))
    assert err <= 1e-5
    assert any("C1" in a for a in res.assumptions)
    assert any("initial conditions given" in w for w in res.warnings)


def test_initial_conditions_exciting_a_stiff_mode_are_declared():
    """Declared limitation of the BE policy: a start from initial conditions is not damped, so a
    stiff mode they excite rings (10 pF at 1 V through 1 mΩ, h = 1 ps: −0.961 per step). The
    result says so in its warnings."""
    c = Circuit(nodes=["a"], elements=[Capacitor("C1", "a", "0", STIFF_C, v0_v=1.0),
                                      Resistor("R1", "a", "0", STIFF_R)], probes=["a"])
    res = tr.simulate(c, step_s=STIFF_H, stop_s=20 * STIFF_H)
    v = res.node_voltages_v["a"]
    print(f"\nIC-started stiff mode: step-to-step ratio {v[1] / v[0]:.4f}")
    assert res.be_intervals == 0
    assert any("initial conditions given" in w and "alternates" in w for w in res.warnings)


# ------------------------------------------------------ slope changes: no BE, still second order

def test_finite_rise_pwl_gets_no_be_and_rc_ramp_response_is_second_order():
    """RC driven by a PWL ramp 0 → V over T_r = 0.1·RC (slope changes only, no value jump): no BE
    sub-step anywhere, and the max error against the analytic ramp response halves twice per
    halving of h (order 2 ± 0.2, as the RC gate)."""
    t_r = 0.1 * RC_TAU
    c = Circuit(nodes=["in", "out"], elements=[
        VoltageSource("V1", "in", "0", Pwl((0.0, t_r), (0.0, RC_V))),
        Resistor("R1", "in", "out", RC_R), Capacitor("C1", "out", "0", RC_C)], probes=["out"])

    def exact(t):
        a = RC_V / t_r
        ramp = a * (t - RC_TAU + RC_TAU * np.exp(-t / RC_TAU))
        after = RC_V - RC_V * RC_TAU / t_r * (np.exp(t_r / RC_TAU) - 1.0) * np.exp(-t / RC_TAU)
        return np.where(t <= t_r, ramp, after)

    errors = []
    for k in range(4):
        res = tr.simulate(c, step_s=RC_TAU / (100 * 2 ** k), stop_s=5 * RC_TAU)
        assert res.be_intervals == 0 and res.jumps_s == ()
        errors.append(float(np.max(np.abs(res.node_voltages_v["out"] - exact(res.times_s)))))
    print(f"\nRC ramp (T_r = 0.1 RC) max abs error at h = RC/100 … /800: {errors}; "
          f"orders {observed_orders(errors)}")
    for order in observed_orders(errors):
        assert abs(order - 2.0) <= 0.2


def test_ramp_with_corners_between_grid_points_stays_second_order():
    """The same RC under a ramp whose two corners fall between grid points at every h (start
    0.0123·RC, length 0.1·RC·(1 + 1/π)): the corner steps have O(h²) local errors, so the run is
    second order with a constant that depends on where the corners fall: over three halvings the
    order is 2 ± 0.2 and max error / h² stays within a factor 2 (successive orders vary)."""
    t_s, t_r = 0.0123 * RC_TAU, 0.1 * RC_TAU * (1 + 1 / math.pi)
    c = Circuit(nodes=["in", "out"], elements=[
        VoltageSource("V1", "in", "0", Pwl((t_s, t_s + t_r), (0.0, RC_V))),
        Resistor("R1", "in", "out", RC_R), Capacitor("C1", "out", "0", RC_C)], probes=["out"])

    def ramp(x):                                          # response to a·x·H(x), a = V/T_r (above)
        return np.where(x > 0, RC_V / t_r * (x - RC_TAU + RC_TAU * np.exp(-x / RC_TAU)), 0.0)

    errors, steps = [], [RC_TAU / (100 * 2 ** k) for k in range(4)]
    for h in steps:
        res = tr.simulate(c, step_s=h, stop_s=5 * RC_TAU)
        assert res.be_intervals == 0
        exact = ramp(res.times_s - t_s) - ramp(res.times_s - t_s - t_r)
        errors.append(float(np.max(np.abs(res.node_voltages_v["out"] - exact))))
    overall = math.log2(errors[0] / errors[-1]) / 3
    scaled = [e / h ** 2 for e, h in zip(errors, steps)]
    print(f"\nRC ramp, corners off the grid: max abs error {errors}; orders "
          f"{observed_orders(errors)}, overall {overall:.3f}")
    assert abs(overall - 2.0) <= 0.2
    assert max(scaled) / min(scaled) <= 2.0


def test_pwl_value_jump_is_left_continuous():
    w = Pwl((0.0, 1e-9, 1e-9, 2e-9), (0.0, 1.0, 3.0, 3.0))
    np.testing.assert_allclose(w.at(np.array([0.5e-9, 1e-9, 1.25e-9, 5e-9])), [0.5, 1.0, 3.0, 3.0],
                               rtol=1e-9)
    assert w.jumps_s(5e-9) == [1e-9]
    with pytest.raises(CircuitError, match="'V1'.*three points"):
        Circuit(nodes=["a"], elements=[
            VoltageSource("V1", "a", "0", Pwl((0, 1e-9, 1e-9, 1e-9), (0, 1, 2, 3)))])


# ------------------------------------------- where a jump is taken: float rounding, off the grid

def step_response(t, t0):
    """RC response to an ideal step RC_V at t0 (the RC gate's closed form, shifted)."""
    return np.where(t > t0, RC_V * (1.0 - np.exp(-(t - t0) / RC_TAU)), 0.0)


def rc_driven(wave, h, stop):
    c = Circuit(nodes=["in", "out"], elements=[
        VoltageSource("V1", "in", "0", wave), Resistor("R1", "in", "out", RC_R),
        Capacitor("C1", "out", "0", RC_C)], probes=["out"])
    return tr.simulate(c, step_s=h, stop_s=stop)


def test_pulse_edges_listed_as_jumps_are_where_its_values_switch():
    for delay, width, period in [(1e-9, 1e-9, 3e-9), (0.1e-9, 0.3e-9, 0.7e-9), (0.0, 0.2e-9, 0.4e-9)]:
        p = Pulse(0.0, 1.0, delay, 0.0, 0.0, width, period)
        for t_j in p.jumps_s(40e-9):
            before, after = p.at(np.array([t_j, np.nextafter(t_j, np.inf)]))
            assert {before, after} == {0.0, 1.0}


def test_decimal_periodic_ideal_pulse_is_second_order():
    """RC under an ideal pulse train at decimal times (delay 0.1 ns, width 0.3 ns, period 0.7 ns):
    every edge is a jump the engine takes at a grid time, sampled before the jump there whatever
    the float rounding. Exact response: the sum of the step responses of the edges."""
    pulse = Pulse(0.0, RC_V, 0.1e-9, 0.0, 0.0, 0.3e-9, 0.7e-9)

    def exact(t):
        v = np.zeros_like(t)
        for k in range(6):
            v += step_response(t, 0.1e-9 + k * 0.7e-9) - step_response(t, 0.4e-9 + k * 0.7e-9)
        return v

    errors = []
    for h in [1e-12 / 2 ** k for k in range(4)]:
        res = rc_driven(pulse, h, 3e-9)
        errors.append(float(np.max(np.abs(res.node_voltages_v["out"] - exact(res.times_s)))))
    print(f"\ndecimal periodic pulse: max abs error {errors}; orders {observed_orders(errors)}")
    for order in observed_orders(errors):
        assert abs(order - 2.0) <= 0.2


def test_step_rounding_just_below_a_grid_time_is_taken_there():
    """Step at 0.35 ns with h = 0.1 ps: 3500·h exceeds 0.35e-9 by one ulp. The jump is taken at
    that grid time (the value before it is sampled there), so the run equals the step at t = 0
    shifted by 3500 steps."""
    h, t0 = 0.1e-12, 0.35e-9
    assert 3500 * h > t0                                  # the case the test is about
    shifted = rc_driven(Step(0.0, RC_V, t0_s=t0), h, t0 + 5 * RC_TAU)
    at_zero = rc_driven(Step(0.0, RC_V, t0_s=0.0), h, 5 * RC_TAU)
    e_shifted = np.max(np.abs(shifted.node_voltages_v["out"] - step_response(shifted.times_s, t0)))
    e_zero = np.max(np.abs(at_zero.node_voltages_v["out"] - step_response(at_zero.times_s, 0.0)))
    print(f"\nstep at 0.35 ns, h = 0.1 ps: max error {e_shifted:.4e} V (step at 0: {e_zero:.4e} V)")
    assert e_shifted <= e_zero * (1 + 1e-6)
    # in a resistive circuit the sample at that grid time is the value before the jump
    c = Circuit(nodes=["a"], elements=[VoltageSource("V1", "a", "0", Step(0.25, 1.0, t0_s=t0)),
                                      Resistor("R1", "a", "0", 10.0)], probes=["a"])
    v = tr.simulate(c, step_s=h, stop_s=3502 * h).node_voltages_v["a"]
    assert v[3500] == pytest.approx(0.25, rel=1e-9, abs=0.0) and v[3501] == pytest.approx(1.0, rel=1e-9,
                                                                                          abs=0.0)


def rc_with_input(wave, h, stop):
    c = Circuit(nodes=["in", "out"], elements=[
        VoltageSource("V1", "in", "0", wave), Resistor("R1", "in", "out", RC_R),
        Capacitor("C1", "out", "0", RC_C)], probes=["in", "out"])
    return tr.simulate(c, step_s=h, stop_s=stop)


@pytest.mark.parametrize("offset", [0.35, 4 / 16, 31 / 32])
def test_gate_style_rc_step_off_the_grid_is_second_order(offset):
    """The RC gate's circuit (50 Ω, 10 pF, ideal step to 3.3 V) with the step at t0 = (31 + offset)·h0,
    h0 = RC/100: 0.35 (inside a sub-step at every h), 4/16 (on a sub-step time: taken there) and
    31/32 (inside the LAST sub-step before a grid time at h0, so the mean sub-step's solve is a
    recorded sample). Capacitor node: max error <= 1e-4·3.3 V at h0, order 2 ± 0.2 per halving,
    0.9–1.1× the on-grid run's error. Source node: the ideal step at every sample (the recorded
    sample after a last-sub-step jump carries the end-value correction)."""
    h0 = RC_TAU / 100
    t0 = (31 + offset) * h0
    off, on, at_input = [], [], []
    for k in range(4):
        h = h0 / 2 ** k
        res = rc_with_input(Step(0.0, RC_V, t0_s=t0), h, t0 + 5 * RC_TAU)
        off.append(float(np.max(np.abs(res.node_voltages_v["out"] - step_response(res.times_s, t0)))))
        ideal = np.where(res.times_s > t0, RC_V, 0.0)
        at_input.append(float(np.max(np.abs(res.node_voltages_v["in"] - ideal))))
        ref = rc_driven(Step(0.0, RC_V, t0_s=0.0), h, 5 * RC_TAU)
        on.append(float(np.max(np.abs(ref.node_voltages_v["out"] - step_response(ref.times_s, 0.0)))))
    ratios = [a / b for a, b in zip(off, on)]
    print(f"\nRC step off the grid (offset {offset:.5f}·h0): max abs error {off}; orders "
          f"{observed_orders(off)}; / on-grid error {[round(r, 3) for r in ratios]}; source node "
          f"{max(at_input):.2e} V")
    assert off[0] <= 1e-4 * RC_V
    for order in observed_orders(off):
        assert abs(order - 2.0) <= 0.2
    assert all(0.9 <= r <= 1.1 for r in ratios)
    assert max(at_input) <= 1e-12 * RC_V


def test_sample_after_a_jump_in_the_last_sub_step_shows_the_new_level():
    """Divider 1 Ω / 1 Ω, ideal 0 → 1 V step at (10 + 31/32)·h: the last sub-step before 11·h is
    split at the jump, so the sample at 11·h is an ordinary solve at the new level, not the
    sub-step's mean (0.5 V)."""
    h = 1e-12
    c = Circuit(nodes=["a", "b"], elements=[
        VoltageSource("V1", "a", "0", Step(0.0, 1.0, t0_s=(10 + 31 / 32) * h)),
        Resistor("R1", "a", "b", 1.0), Resistor("R2", "b", "0", 1.0)], probes=["a", "b"])
    res = tr.simulate(c, step_s=h, stop_s=13 * h)
    assert np.allclose(res.node_voltages_v["a"][10:13], [0.0, 1.0, 1.0], rtol=0, atol=1e-12)
    assert np.allclose(res.node_voltages_v["b"][10:13], [0.0, 0.5, 0.5], rtol=0, atol=1e-12)
    assert np.allclose(res.source_currents_a["V1"][10:13], [0.0, -0.5, -0.5], rtol=0, atol=1e-12)
    assert any("1 jump(s) fall inside the last sub-step" in a for a in res.assumptions)


def test_current_source_report_matches_the_values_the_solves_used():
    """Step at 0.35 ns with h = 0.1 ps (3500·h is 1 ulp past it): the solve at sample 3500 uses the
    value before the jump, and so does the reported source current."""
    h = 0.1e-12
    c = Circuit(nodes=["a"], elements=[CurrentSource("I1", "0", "a", Step(0.0, 1.0, t0_s=0.35e-9)),
                                      Resistor("R1", "a", "0", 2.0)], probes=["a"])
    res = tr.simulate(c, step_s=h, stop_s=3502 * h)
    assert np.allclose(res.node_voltages_v["a"][3500:3502], [0.0, 2.0], rtol=1e-9, atol=1e-9 * 2.0)
    assert list(res.source_currents_a["I1"][3500:3502]) == [0.0, 1.0]     # waveform values, not solved


def two_section_ladder(tau, wave):
    """in -R- n1 -R- n2, a capacitor to ground at each node; R = 1 Ω, C = τ."""
    return Circuit(nodes=["in", "n1", "n2"], elements=[
        VoltageSource("V1", "in", "0", wave), Resistor("R1", "in", "n1", 1.0),
        Capacitor("C1", "n1", "0", tau), Resistor("R2", "n1", "n2", 1.0),
        Capacitor("C2", "n2", "0", tau)], probes=["n2"])


def critically_damped_rlc(omega_h, h, wave):
    """Series R-L-C, R = 2·sqrt(L/C) (critically damped: monotone step response), ω = omega_h/h."""
    w, l_h = omega_h / h, 1e-9
    c_f = 1.0 / (w * w * l_h)
    return Circuit(nodes=["in", "a", "c"], elements=[
        VoltageSource("V1", "in", "0", wave), Resistor("R1", "in", "a", 2.0 * math.sqrt(l_h / c_f)),
        Inductor("L1", "a", "c", l_h), Capacitor("C1", "c", "0", c_f)], probes=["c"])


@pytest.mark.parametrize("build", [
    pytest.param(lambda h, w: two_section_ladder(h / 2, w), id="ladder-tau-h/2"),
    pytest.param(lambda h, w: two_section_ladder(h, w), id="ladder-tau-h"),
    pytest.param(lambda h, w: two_section_ladder(10 * h, w), id="ladder-tau-10h"),
    pytest.param(lambda h, w: critically_damped_rlc(0.1, h, w), id="rlc-wh-0.1"),
    pytest.param(lambda h, w: critically_damped_rlc(0.8, h, w), id="rlc-wh-0.8")])
def test_no_recorded_sample_leaves_the_levels_after_a_jump_in_the_last_sub_step(build):
    """A node behind two reactive elements (far node of a 2-section RC ladder; the capacitor of a
    critically damped R-L-C) has a monotone exact step response. With the jump inside the last
    sub-step before a grid time (where the recorded sample is the jump's own solve), rising 0 → 1 V
    and falling 1 → 0 V, every recorded sample stays within [0, 1] V: the split sub-step adds no
    undershoot or overshoot."""
    h = 1e-12
    for f in (15.05 / 16, 15.5 / 16, 15.95 / 16):
        for before, after in ((0.0, 1.0), (1.0, 0.0)):
            res = tr.simulate(build(h, Step(before, after, t0_s=(50 + f) * h)), step_s=h, stop_s=400 * h)
            assert any("1 jump(s) fall inside the last sub-step" in a for a in res.assumptions)
            v = next(iter(res.node_voltages_v.values()))
            assert v.min() >= -1e-9 and v.max() <= 1.0 + 1e-9, (f, before, v.min(), v.max())


def test_split_piece_cache_bounds_memory_without_changing_results(monkeypatch):
    """An ideal pulse with all 80 edges inside the last sub-step before a grid time, at one offset:
    with a 1-matrix piece cache every piece is factorized when its solve comes (2 per split), with
    a large one identical lengths share; the waveforms are the same either way."""
    h = 1e-12
    pulse = Pulse(0.0, 1.0, (5 + 15.5 / 16) * h, 0.0, 0.0, 20 * h, 40 * h)
    runs = {}
    for size in (1, 1000):
        monkeypatch.setattr(tr, "PIECE_CACHE", size)
        runs[size] = rc_driven(pulse, h, 1600 * h)
    small, large = runs[1], runs[1000]
    assert any("80 jump(s) fall inside the last sub-step" in a for a in small.assumptions)
    assert small.n_factorizations == 4 + 2 * 80           # operating point, trap h, BE and trap h/16
    assert large.n_factorizations < small.n_factorizations
    assert np.allclose(small.node_voltages_v["out"], large.node_voltages_v["out"], rtol=1e-9, atol=1e-12)


def test_jump_rounding_just_below_t0_keeps_its_edge():
    """A step at t0 = −1e-25 s (a computed delay that rounds below 0) is taken at t = 0: the run
    equals the step at t = 0 and is not warned as a source changing before t = 0."""
    early = rc_driven(Step(0.0, RC_V, t0_s=-1e-25), 5e-12, 1e-10)
    at_zero = rc_driven(Step(0.0, RC_V, t0_s=0.0), 5e-12, 1e-10)
    assert np.allclose(early.node_voltages_v["out"], at_zero.node_voltages_v["out"], rtol=1e-9,
                       atol=1e-9 * RC_V)
    assert early.node_voltages_v["out"][0] == pytest.approx(0.0, abs=1e-9 * RC_V)
    assert early.jumps_s == (0.0,)                        # listed where it was taken
    assert not any("changes before t = 0" in w for w in early.warnings)
    assert any("before t = 0 taken at t = 0" in a for a in early.assumptions)


@pytest.mark.parametrize("offset", [0.35, 31 / 32])
def test_stiff_step_off_the_grid_is_damped_too(offset):
    """The stiff gate's circuit with the step off the grid at (50 + offset)·h: the 16 BE sub-steps
    start at the sub-step holding the jump; from the second grid sample after it no sign
    alternation above the gate's floor, and nothing above it."""
    h = STIFF_H
    c = Circuit(nodes=["in", "out"], elements=[
        VoltageSource("V1", "in", "0", Step(0.0, STIFF_V, t0_s=(50 + offset) * h)),
        Resistor("R1", "in", "out", STIFF_R), Capacitor("C1", "out", "0", STIFF_C)], probes=["out"])
    res = tr.simulate(c, step_s=h, stop_s=400 * h)
    post = res.source_currents_a["V1"][53:]
    floor = 1e-12 * STIFF_V / STIFF_R
    assert sign_alternations(post, floor) == 0
    assert np.max(np.abs(post)) <= floor


def test_source_changing_before_t0_is_warned():
    c = Circuit(nodes=["a"], elements=[
        VoltageSource("V1", "a", "0", Step(0.0, 1.0, t0_s=-1e-9, rise_s=2e-9)),
        Resistor("R1", "a", "0", 10.0)], probes=["a"])
    res = tr.simulate(c, step_s=1e-12, stop_s=1e-11)
    assert any("'V1' changes before t = 0" in w for w in res.warnings)
    assert not any("changes before" in w for w in tr.simulate(rc_circuit(), 5e-12, 1e-10).warnings)


# ------------------------------------------------------------------------ engine mechanics

def test_lu_factored_once_per_matrix_and_be_schedule():
    res = tr.simulate(rc_circuit(), step_s=RC_TAU / 100, stop_s=5 * RC_TAU)
    assert res.n_factorizations == 3                      # operating point, trapezoidal, BE
    assert res.be_intervals == 1                          # the step at t = 0, on the grid
    assert res.n_solves == 499 + tr.BE_SUBSTEPS
    assert res.jumps_s == (0.0,)
    # an ideal step between grid points: BE over its interval and the next one
    c = Circuit(nodes=["in", "out"], elements=[
        VoltageSource("V1", "in", "0", Step(0.0, 1.0, t0_s=2.5e-12)),
        Resistor("R1", "in", "out", 50.0), Capacitor("C1", "out", "0", 1e-12)])
    assert tr.simulate(c, step_s=1e-12, stop_s=1e-11).be_intervals == 2


def test_ideal_step_is_left_continuous_and_dc_point_uses_the_value_before_the_jump():
    h = 2.0 ** -40                                        # binary-exact grid: t0 = 3h exactly
    c = Circuit(nodes=["a"], elements=[VoltageSource("V1", "a", "0", Step(0.25, 1.0, t0_s=3 * h)),
                                      Resistor("R1", "a", "0", 10.0)], probes=["a"])
    res = tr.simulate(c, step_s=h, stop_s=6 * h)
    np.testing.assert_allclose(res.node_voltages_v["a"], [0.25, 0.25, 0.25, 0.25, 1, 1, 1], rtol=1e-9)


def test_waveforms_through_a_resistive_divider():
    pulse = Pulse(0.0, 2.0, delay_s=1e-9, rise_s=0.5e-9, fall_s=0.25e-9, width_s=1e-9, period_s=4e-9)
    pwl = Pwl((0.5e-9, 1.5e-9, 3e-9), (0.0, 1.0, -0.5))
    c = Circuit(nodes=["p", "q", "pm", "qm"], elements=[
        VoltageSource("VP", "p", "0", pulse), Resistor("R1", "p", "pm", 100.0),
        Resistor("R2", "pm", "0", 300.0),
        VoltageSource("VQ", "q", "0", pwl), Resistor("R3", "q", "qm", 100.0),
        Resistor("R4", "qm", "0", 100.0)], probes=["pm", "qm", "p"])
    res = tr.simulate(c, step_s=50e-12, stop_s=10e-9)
    t = res.times_s
    np.testing.assert_allclose(res.node_voltages_v["pm"], 0.75 * pulse.at(t), rtol=1e-9, atol=1e-9 * 2.0)
    np.testing.assert_allclose(res.node_voltages_v["qm"], 0.5 * pwl.at(t), rtol=1e-9, atol=1e-9)
    # the waveform definitions themselves (SPICE PULSE / PWL semantics)
    probe = np.array([0.0, 1.0e-9, 1.25e-9, 1.5e-9, 2.5e-9, 2.625e-9, 2.75e-9, 5.25e-9, 9e-9])
    np.testing.assert_allclose(pulse.at(probe), [0, 0, 1, 2, 2, 1, 0, 1, 0], rtol=1e-9, atol=1e-9)
    np.testing.assert_allclose(pwl.at(np.array([0.0, 1e-9, 2.25e-9, 5e-9])),
                               [0, 0.5, 0.25, -0.5], rtol=1e-9, atol=1e-9)
    assert pulse.jumps_s(9e-9) == [] and pwl.jumps_s(9e-9) == []      # finite edges: no value jump
    ideal = Pulse(0.0, 2.0, delay_s=1e-9, rise_s=0.0, fall_s=0.0, width_s=1e-9, period_s=4e-9)
    assert ideal.jumps_s(9e-9) == pytest.approx([1e-9, 2e-9, 5e-9, 6e-9], rel=EXACT, abs=0.0)
    # source current of the pulse source: −v/(R1 + R2), SPICE sign
    np.testing.assert_allclose(res.source_currents_a["VP"], -pulse.at(t) / 400.0, rtol=1e-9,
                               atol=1e-9 * 2.0 / 400.0)


def test_current_source_and_source_current_signs():
    c = Circuit(nodes=["a", "b"], elements=[
        CurrentSource("I1", "0", "a", Dc(2e-3)), Resistor("R1", "a", "0", 100.0),
        VoltageSource("V1", "b", "0", Dc(1.0)), Resistor("R2", "b", "0", 100.0)], probes=["a", "0"])
    res = tr.simulate(c, step_s=1e-12, stop_s=3e-12)
    np.testing.assert_allclose(res.node_voltages_v["a"], 0.2, rtol=1e-9)    # 2 mA into a, 100 Ω
    np.testing.assert_allclose(res.node_voltages_v["0"], 0.0)
    np.testing.assert_allclose(res.source_currents_a["I1"], 2e-3)
    np.testing.assert_allclose(res.source_currents_a["V1"], -1e-2, rtol=1e-9)   # delivers 10 mA


def test_cancel_and_progress_hooks():
    seen = []
    tr.simulate(rc_circuit(), step_s=RC_TAU / 100, stop_s=5 * RC_TAU,
                progress=seen.append, check_every_steps=50)
    assert seen[-1] == 1.0 and seen == sorted(seen) and len(seen) >= 10
    with pytest.raises(Cancelled):
        tr.simulate(rc_circuit(), step_s=RC_TAU / 100, stop_s=5 * RC_TAU,
                    cancel=lambda: True, check_every_steps=10)


def test_bad_run_parameters():
    with pytest.raises(ValueError, match="step_s"):
        tr.simulate(rc_circuit(), step_s=0.0, stop_s=1e-9)
    with pytest.raises(ValueError, match="be_substeps"):
        tr.simulate(rc_circuit(), step_s=1e-12, stop_s=1e-9, be_substeps=-1)


# ---------------------------------------------- the element interface: a device plugged in from here

class DelayedCopy:
    """Test-only IR element: injects gain·v(src)(t − delay) into ``dst`` (a delayed VCCS): a
    history-based element like the MoC line of task 0.1b, evaluated at arbitrary times."""

    def __init__(self, name, src, dst, delay_s, gm_siemens):
        self.name, self.src, self.dst, self.delay_s, self.gm_siemens = name, src, dst, delay_s, gm_siemens

    def terminals(self):
        return (self.src, self.dst)

    def dc_edges(self):
        return ()

    def problems(self):
        return []


class DelayedCopyDevice(tr.Device):
    has_step_hooks = True

    last = None

    def bind(self, node_index, first_branch):
        DelayedCopyDevice.last = self
        (e,) = self.elements
        self.e, self.src, self.dst = e, int(node_index([e.src])[0]), int(node_index([e.dst])[0])
        self.t, self.v, self.rhs_times = [], [], []

    def stamp_dc(self, a, b):
        a.add(self.dst, self.src, -self.e.gm_siemens)         # a VCCS at DC (no delay in steady state)

    def history(self, t_s):
        return float(np.interp(t_s, self.t, self.v))      # held at its first value for t < 0

    def rhs(self, b, t_s, kind):
        self.rhs_times.append(t_s)
        b[self.dst] += self.e.gm_siemens * self.history(t_s - self.e.delay_s)

    def commit(self, x, t_s, on_grid):
        self.t.append(t_s)
        self.v.append(float(x[self.src]))


def test_a_device_plugs_in_through_the_registry_and_reads_history_at_arbitrary_times(monkeypatch):
    monkeypatch.setitem(tr._DEVICES, DelayedCopy, DelayedCopyDevice)     # registered for this test only
    monkeypatch.setattr(DelayedCopyDevice, "last", None)
    src = Pwl((0.2e-9, 1.2e-9, 1.2e-9, 1.7e-9), (0.0, 1.0, 0.3, 0.8))   # a value jump at 1.2 ns
    delay = 0.333e-9                                      # not a multiple of h
    c = Circuit(nodes=["s", "d"], elements=[
        VoltageSource("V1", "s", "0", src), DelayedCopy("X1", "s", "d", delay, 1.0),
        Resistor("RL", "d", "0", 1.0)], probes=["s", "d"])
    res = tr.simulate(c, step_s=10e-12, stop_s=3e-9)
    t = res.times_s
    np.testing.assert_allclose(res.node_voltages_v["d"], src.at(t - delay), rtol=1e-9, atol=1e-9)
    assert res.be_intervals >= 1                          # the PWL's jump: BE sub-steps ran
    called = np.array(DelayedCopyDevice.last.rhs_times) / 10e-12
    assert np.any(np.abs(called - np.round(called)) > 1e-3)   # history read between grid points


# ----------------------------------------------------------- Step C fix wave E-M7: the CSR kernel

def test_the_private_csr_kernel_is_checked_once_and_any_failure_falls_back():
    """E-M7: SciPy's private CSR kernel (called without the operator's dispatch, task 2.2) is used
    only when a probe on a 1x1 CSR at import gives what ``a @ x`` gives; any exception (a changed
    signature in a later SciPy: TypeError) or a wrong result falls back to ``a @ x``, the same
    arithmetic."""
    import scipy.sparse as sp

    from coppernicus.engine.si import transient as trn

    def changed(*args):
        raise TypeError("csr_matvec() takes 8 arguments (7 given)")

    def wrong(n_row, n_col, indptr, indices, data, x, y):
        y[:] = 0.5 * data[0] * x[0]

    assert trn._checked_kernel(changed) is None
    assert trn._checked_kernel(wrong) is None
    assert trn._checked_kernel(None) is None
    if trn._csr_matvec is not None:                       # this SciPy's kernel passed its probe
        assert trn._checked_kernel(trn._csr_matvec) is trn._csr_matvec
    a = sp.csr_matrix(np.array([[2.0, 0.0], [1.0, 3.0]]))
    x = np.array([1.5, -0.25])
    assert np.array_equal(trn._matvec(a, x), a @ x)
