"""Task 0.1b gates: the lossless transmission line (Branin's method of characteristics) in the native
transient engine.

Every expected value comes from the reference oracles of task 0.R1 (``tests/si_refs/lattice.py``):
``line_voltage_v`` (the exact lattice / bounce-diagram response of a lossless line between resistive
terminations, at any time, for an ideal step or a linear ramp), ``line_final_value_v`` and
``dc_divider`` (the DC state), and ``rc_step_v`` (the far end of a matched-source line into a
capacitor, which is the RC charge of the doubled incident wave through Z0: the line seen from its far
end is a source 2·v_incident behind Z0, and a matched source absorbs every reflection).

Continuity at an ideal step: the engine's waveforms are LEFT-continuous at a jump (at the jump time
the value before it, ``circuit.py``), the oracle's ``Ramp`` with ``rise_s = 0`` is RIGHT-continuous.
A recorded sample at the very instant a jump arrives (t = 2n·Td at the near end, (2n+1)·Td at the
far end, for a step at t = 0) therefore differs by the jump by convention; the comparisons that
cover whole waveforms leave those instants out, and say so.
"""

import math

import numpy as np
import pytest
from si_refs import lattice

from coppernicus.engine.si import tline  # noqa: F401  (registers the TLine device with the engine)
from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.circuit import (
    Capacitor,
    Circuit,
    CircuitError,
    Dc,
    Pwl,
    Resistor,
    Step,
    TLine,
    VoltageSource,
)

Z0, TD, V1 = 50.0, 1e-9, 3.3
H = TD / 20                       # the gates' step for the lattice cases
ZERO_FLOOR_V = 1e-12              # absolute floor where the oracle is exactly 0 V (rounding only)

# (case, Rs, RL): the brief's six lattice cases (RL math.inf = open end, 0 = short)
CASES = [
    ("matched", 50.0, 50.0),
    ("rs25_open", 25.0, math.inf),
    ("rs25_short", 25.0, 0.0),
    ("series_termination_open", 50.0, math.inf),
    ("parallel_termination", 10.0, 50.0),
    ("rs10_rl100", 10.0, 100.0),
]


def observed_orders(errors):
    """log2 of successive error ratios for runs whose step halves each time."""
    return [math.log2(errors[i] / errors[i + 1]) for i in range(len(errors) - 1)]


def line_circuit(rs, rl, wave, *, sections=1, z0=Z0, td=TD, extra=(), extra_nodes=()):
    """Source ``wave`` behind ``rs`` into a line of ``sections`` equal sections (total delay ``td``)
    ending in ``rl`` (math.inf: open; 0: the far end is ground). Probes: near end "n1", far end
    "n2" (none when it is ground)."""
    far = "0" if rl == 0 else "n2"
    joints = [f"j{i}" for i in range(1, sections)]
    ends = ["n1"] + joints + [far]
    elements = [VoltageSource("VS", "s", "0", wave), Resistor("RS", "s", "n1", rs)]
    elements += [TLine(f"T{i}", a, b, z0, td / sections) for i, (a, b) in enumerate(zip(ends, ends[1:]))]
    if far != "0" and not math.isinf(rl):
        elements.append(Resistor("RL", far, "0", rl))
    elements += list(extra)
    nodes = ["s", "n1"] + joints + ([far] if far != "0" else []) + list(extra_nodes)
    probes = ["n1"] + ([far] if far != "0" else [])
    return Circuit(nodes=nodes, elements=elements, probes=probes)


def oracle(t, rs, rl, source, position, td=TD):
    return lattice.line_voltage_v(t, z0_ohm=Z0, delay_s=td, rs_ohm=rs, rl_ohm=rl, source=source,
                                  position=position)


def relative_errors(got, expected):
    """|got − expected| / |expected|; where the oracle is exactly 0 V, the error over the 1e-12 V
    rounding floor instead (so a zero reference is checked absolutely, never skipped)."""
    got, expected = np.asarray(got, dtype=float), np.asarray(expected, dtype=float)
    scale = np.where(expected == 0.0, ZERO_FLOOR_V / 1e-6, np.abs(expected))
    return np.abs(got - expected) / scale


def ends_of(rl):
    """(probe, oracle position) pairs that carry a voltage: the far end into a short is ground."""
    return [("n1", 0.0)] + ([] if rl == 0 else [("n2", 1.0)])


# ------------------------------------------------------------------------- gate: lattice plateaus

@pytest.mark.parametrize("case, rs, rl", CASES, ids=[c[0] for c in CASES])
def test_gate_lattice_plateaus(case, rs, rl):
    """GATE: Z0 50 Ω, Td 1 ns, ideal step 0 → 3.3 V at t = 0 (BE start), h = Td/20: every plateau
    value at its mid-plateau time within 1e-6 relative of the lattice oracle. Plateaus change at
    2n·Td at the near end and (2n+1)·Td at the far end, so their middles are (2n+1)·Td and
    (2n+2)·Td; every plateau of an 11·Td run is checked, at both ends (near end only into a short,
    whose far end is ground)."""
    stop = 11 * TD
    res = tr.simulate(line_circuit(rs, rl, Step(0.0, V1)), step_s=H, stop_s=stop)
    assert res.be_intervals >= 1 and res.jumps_s == (0.0,)             # BE start at the ideal step
    worst = 0.0
    for probe, pos in ends_of(rl):
        first = 1 if pos == 0.0 else 2
        mids = np.arange(first, 12, 2) * TD
        mids = mids[mids <= stop * (1 + 1e-12)]
        k = np.rint(mids / H).astype(int)
        np.testing.assert_allclose(res.times_s[k], mids, rtol=1e-12)
        expected = oracle(mids, rs, rl, lattice.step(V1), pos)
        rel = relative_errors(res.node_voltages_v[probe][k], expected)
        worst = max(worst, float(rel.max()))
        assert np.all(rel <= 1e-6), (probe, mids[rel > 1e-6], rel.max())
    print(f"\n{case}: worst plateau error {worst:.3g} relative")


# --------------------------------------------------------------------- gate: non-commensurate delay

NONCOM_STEPS_NS = [0.037, 0.0185, 0.00925, 0.004625]
NONCOM_RS, NONCOM_RL, NONCOM_RISE = 10.0, 100.0, 0.3e-9


def noncommensurate_max_error(h, stop=10 * TD):
    """Max |error| over both ends and every recorded sample, ramp 0 → 3.3 V over 0.3 ns from t = 0,
    Rs 10 Ω, RL 100 Ω (both ends reflect, so the history is interpolated at both ports over five
    round trips), vs the oracle's exact piecewise-linear response."""
    wave = Step(0.0, V1, t0_s=0.0, rise_s=NONCOM_RISE)
    res = tr.simulate(line_circuit(NONCOM_RS, NONCOM_RL, wave), step_s=h, stop_s=stop)
    source = lattice.Ramp(0.0, V1, 0.0, NONCOM_RISE)
    return max(float(np.max(np.abs(res.node_voltages_v[p] - oracle(res.times_s, NONCOM_RS, NONCOM_RL,
                                                                     source, pos))))
               for p, pos in ends_of(NONCOM_RL))


def test_gate_noncommensurate_delay_converges_first_order():
    """GATE: Td 1 ns, source ramp 0.3 ns, h ∈ {0.037, 0.0185, 0.00925, 0.004625} ns: the max error
    vs the oracle's exact piecewise-linear response decreases with observed order ≥ 1 (each
    successive halving)."""
    errors = [noncommensurate_max_error(h_ns * 1e-9) for h_ns in NONCOM_STEPS_NS]
    orders = observed_orders(errors)
    print(f"\nnon-commensurate max abs error (V) at h = {NONCOM_STEPS_NS} ns: {errors}; orders {orders}; "
          f"Td mod h = {[TD % (h_ns * 1e-9) for h_ns in NONCOM_STEPS_NS]} s")
    for order in orders:
        assert order >= 1.0


# ------------------------------------------------------------------------ gate: 10 equal sections

@pytest.mark.parametrize("case, rs, rl", CASES, ids=[c[0] for c in CASES])
def test_gate_ten_sections_give_the_single_line_waveform(case, rs, rl):
    """GATE: the line split into 10 equal sections (Td/10 each = 2·h, commensurate) gives the
    single-line waveform within 1e-6 relative: against the oracle at every recorded sample except
    the arrival instants of the ideal step (left- vs right-continuous, module docstring), and, as an
    extra check, against the single-line run at every sample."""
    stop = 11 * TD
    ten = tr.simulate(line_circuit(rs, rl, Step(0.0, V1), sections=10), step_s=H, stop_s=stop)
    one = tr.simulate(line_circuit(rs, rl, Step(0.0, V1)), step_s=H, stop_s=stop)
    t = ten.times_s
    worst = 0.0
    for probe, pos in ends_of(rl):
        arrivals = np.arange(0 if pos == 0.0 else 1, 12, 2) * TD
        keep = np.min(np.abs(t[:, None] - arrivals[None, :]), axis=1) > 0.5 * H
        rel = relative_errors(ten.node_voltages_v[probe][keep],
                              oracle(t[keep], rs, rl, lattice.step(V1), pos))
        worst = max(worst, float(rel.max()))
        assert np.all(rel <= 1e-6), (probe, t[keep][rel > 1e-6], rel.max())
        both = relative_errors(ten.node_voltages_v[probe], one.node_voltages_v[probe])
        assert np.all(both <= 1e-6), (probe, both.max())
    print(f"\n{case}: 10 sections vs oracle, worst {worst:.3g} relative")


# --------------------------------------------------------------------------- gate: long run to DC

@pytest.mark.parametrize("case, rs, rl", [CASES[4], CASES[5], CASES[1]], ids=[CASES[4][0], CASES[5][0],
                                                                              CASES[1][0]])
def test_gate_long_run_settles_to_the_dc_divider(case, rs, rl):
    """GATE: a 200·Td run with resistive terminations settles to the DC divider value within 1e-9
    (relative), at both ends, over its last 2·Td (settled, not passing through)."""
    stop = 200 * TD
    res = tr.simulate(line_circuit(rs, rl, Step(0.0, V1)), step_s=H, stop_s=stop)
    final = lattice.line_final_value_v(rs_ohm=rs, rl_ohm=rl, source=lattice.step(V1))
    assert final == pytest.approx(V1 * lattice.dc_divider(rs, rl), rel=1e-15)
    tail = res.times_s >= stop - 2 * TD
    worst = 0.0
    for probe, _ in ends_of(rl):
        rel = np.abs(res.node_voltages_v[probe][tail] - final) / abs(final)
        worst = max(worst, float(rel.max()))
        assert np.all(rel <= 1e-9), (probe, rel.max())
    print(f"\n{case}: 200 Td, last 2 Td within {worst:.3g} of the DC divider {final:.6g} V")


# ------------------------------------------------------------------------------- non-gate checks

def test_delay_shorter_than_the_step_raises_naming_the_line():
    c = line_circuit(25.0, math.inf, Step(0.0, V1), td=0.9 * H)
    with pytest.raises(ValueError, match=r"step h = 5e-11 s: 'T0' \(delay_s 4\.5e-11 s\)"):
        tr.simulate(c, step_s=H, stop_s=10 * H)


def test_delay_equal_to_the_step_runs_exactly():
    """delay_s = h is allowed (t − delay is then the previous solve): plateaus as the oracle."""
    td = H
    res = tr.simulate(line_circuit(10.0, 100.0, Step(0.0, V1), td=td), step_s=H, stop_s=11 * td)
    for probe, pos in ends_of(100.0):
        mids = np.arange(1 if pos == 0.0 else 2, 12, 2) * td
        k = np.rint(mids / H).astype(int)
        rel = relative_errors(res.node_voltages_v[probe][k], oracle(mids, 10.0, 100.0, lattice.step(V1), pos,
                                                                    td=td))
        assert np.all(rel <= 1e-6)


@pytest.mark.parametrize("field, kwargs", [
    ("z0_ohm", dict(z0_ohm=0.0, delay_s=TD)),
    ("z0_ohm", dict(z0_ohm=-50.0, delay_s=TD)),
    ("delay_s", dict(z0_ohm=Z0, delay_s=0.0)),
    ("delay_s", dict(z0_ohm=Z0, delay_s=float("nan"))),
])
def test_invalid_line_values_raise_with_the_line_named(field, kwargs):
    with pytest.raises(CircuitError, match=rf"'T1'.*{field}"):
        Circuit(nodes=["a"], elements=[Resistor("R1", "a", "0", 50.0), TLine("T1", "a", "0", **kwargs)])


def test_line_with_both_ends_on_one_node_is_refused():
    with pytest.raises(CircuitError, match="'T1'.*both terminals"):
        Circuit(nodes=["a"], elements=[Resistor("R1", "a", "0", 50.0), TLine("T1", "a", "a", Z0, TD)])


def test_line_is_a_dc_path_and_a_short_at_the_operating_point():
    """A node reached only through a line has a DC path (the line's conductor); at DC the line is a
    short, so a constant source settles nothing: both ends sit at the divider for the whole run."""
    c = line_circuit(10.0, 40.0, Dc(1.0))
    res = tr.simulate(c, step_s=H, stop_s=5 * TD)
    expected = 1.0 * lattice.dc_divider(10.0, 40.0)
    for probe in ("n1", "n2"):
        np.testing.assert_allclose(res.node_voltages_v[probe], expected, rtol=1e-9)


def test_line_across_a_voltage_source_is_a_dc_loop_named():
    c = Circuit(nodes=["a"], elements=[VoltageSource("V1", "a", "0", Dc(1.0)), TLine("T1", "a", "0", Z0, TD)])
    with pytest.raises(CircuitError, match="T1"):
        tr.simulate(c, step_s=H, stop_s=10 * H)


def test_history_is_interpolated_correctly_at_non_uniform_solve_times():
    """Delay not a multiple of h (Td = 1 ns, h = 37 ps) and a second, separate source whose ideal
    jumps make the engine solve between grid times: inside a sub-step (mean-sampled), in the last
    sub-step before a grid time (split at the jump), on the grid, and one Td + h/4 after the first
    (so the far end reads a history interval that was itself sub-stepped). The line's source is a
    linear ramp from t = 0 (its other corner after the run) with a matched source (Rs = Z0, so the
    wave launched at the near end is the source's own, unaffected by what returns), RL 100 Ω.
    Linear interpolation of a linear history is exact, so every far-end sample equals the oracle to
    rounding; the near end too, except within 2·h of 2·Td, where the reflected wave's corner (at Td,
    between solve times) is interpolated (first order, declared)."""
    h, rs, rl, rise = 37e-12, Z0, 100.0, 20e-9
    t_a = 11.3 * h
    jumps = sorted([t_a, 38 * h + 15.5 / 16 * h, t_a + TD + 0.25 * h, 60 * h])
    levels = [0.0]
    times = [0.0]
    for i, tj in enumerate(jumps):
        times += [tj, tj]
        levels += [levels[-1], float((i + 1) % 2)]
    trigger = VoltageSource("VT", "x", "0", Pwl(tuple(times), tuple(levels)))
    c = line_circuit(rs, rl, Step(0.0, V1, 0.0, rise), extra=[trigger, Resistor("RX", "x", "0", 1.0)],
                     extra_nodes=["x"])
    stop = 5 * TD
    res = tr.simulate(c, step_s=h, stop_s=stop)
    assert res.be_intervals >= 5 and any("split" in a for a in res.assumptions)
    assert res.n_solves > len(res.times_s) + 4 * 15            # solves between grid times happened
    source = lattice.Ramp(0.0, V1, 0.0, rise)
    t = res.times_s
    far = oracle(t, rs, rl, source, 1.0)
    np.testing.assert_allclose(res.node_voltages_v["n2"], far, rtol=1e-9, atol=1e-12)
    near_ok = np.abs(t - 2 * TD) > 2 * h
    np.testing.assert_allclose(res.node_voltages_v["n1"][near_ok], oracle(t, rs, rl, source, 0.0)[near_ok],
                               rtol=1e-9, atol=1e-12)


def test_history_ring_buffer_wraps_and_grows():
    """A long run (ring buffer wraps many times) with bursts of sub-steps (16 solves per h, more
    samples within one delay than the grid alone gives, so the buffer grows): the result equals the
    oracle at mid-plateau times."""
    period = 7.31 * H
    times, levels = [0.0], [0.0]
    for i in range(1, 40):                                    # ideal edges on a trigger source
        times += [i * period, i * period]
        levels += [levels[-1], float(i % 2)]
    trigger = VoltageSource("VT", "x", "0", Pwl(tuple(times), tuple(levels)))
    c = line_circuit(10.0, 100.0, Step(0.0, V1), extra=[trigger, Resistor("RX", "x", "0", 1.0)],
                     extra_nodes=["x"])
    res = tr.simulate(c, step_s=H, stop_s=60 * TD)
    assert res.be_intervals >= 39
    for probe, pos in ends_of(100.0):
        mids = np.arange(1 if pos == 0.0 else 2, 60, 2) * TD
        k = np.rint(mids / H).astype(int)
        rel = relative_errors(res.node_voltages_v[probe][k], oracle(mids, 10.0, 100.0, lattice.step(V1), pos))
        assert np.all(rel <= 1e-9), rel.max()


def test_history_buffer_interpolates_non_collinear_samples_like_np_interp():
    """The ring buffer alone, fed non-uniform times (steps of 0.05, bursts of 16 at 0.05/16, pieces
    of 1e-9) and non-collinear values, with a window that forces growth and many wraps: every query
    allowed after an append (from t − window to t) interpolates as np.interp on the full record."""
    window = 1.0
    hist = tline._History(width=2, capacity=3)
    gaps = []
    for i in range(400):
        gaps += [0.05 / 16] * 16 if i % 37 == 5 else ([3e-3, 1e-9, 0.05 - 3e-3 - 1e-9] if i % 11 == 3
                                                       else [0.05])
    times = np.concatenate([[0.0], np.cumsum(gaps)])
    values = np.stack([np.sin(3.1 * times) + times ** 2, np.cos(1.7 * times) * np.exp(-0.1 * times)], axis=1)
    heads, caps = [], []
    for i, (t, w) in enumerate(zip(times, values)):
        hist.append(float(t), w, float(t) - window)
        heads.append(hist.head)
        caps.append(hist.cap)
        q = np.array([t - window, t - 0.7 * window, t - 0.33 * window, t - 0.01 * window, t])
        lo, hi, f = hist.brackets(q, 0.0)
        kept = hist.values()
        for col in (0, 1):
            got = (1.0 - f) * kept[lo, col] + f * kept[hi, col]
            np.testing.assert_allclose(got, np.interp(q, times[:i + 1], values[:i + 1, col]),
                                       rtol=1e-12, atol=1e-14)
    assert caps[-1] > 3 and sum(1 for a, b in zip(heads, heads[1:]) if b < a) >= 10   # grew, wrapped


@pytest.mark.parametrize("case, rs, rl", [CASES[1], CASES[5]], ids=[CASES[1][0], CASES[5][0]])
def test_sections_of_unequal_delays_give_the_single_line_waveform(case, rs, rl):
    """Two sections of 6·h and 14·h (one Td in total): each line reads its history at its own
    t − delay and the buffer keeps the longest delay's window; against the oracle of the whole line
    at every sample except the step's arrival instants (as the 10-section gate), 1e-6 relative."""
    elements = [VoltageSource("VS", "s", "0", Step(0.0, V1)), Resistor("RS", "s", "n1", rs),
                TLine("TA", "n1", "j", Z0, 6 * H), TLine("TB", "j", "n2", Z0, 14 * H)]
    if not math.isinf(rl):
        elements.append(Resistor("RL", "n2", "0", rl))
    res = tr.simulate(Circuit(nodes=["s", "n1", "j", "n2"], elements=elements, probes=["n1", "n2"]),
                      step_s=H, stop_s=11 * TD)
    t = res.times_s
    for probe, pos in ends_of(rl):
        arrivals = np.arange(0 if pos == 0.0 else 1, 12, 2) * TD
        keep = np.min(np.abs(t[:, None] - arrivals[None, :]), axis=1) > 0.5 * H
        expected = oracle(t[keep], rs, rl, lattice.step(V1), pos)
        rel = relative_errors(res.node_voltages_v[probe][keep], expected)
        assert np.all(rel <= 1e-6), (probe, rel.max())


def test_assumptions_declare_the_line_method_and_the_undamped_arrivals():
    res = tr.simulate(line_circuit(10.0, 100.0, Step(0.0, V1), td=TD * 1.01), step_s=H, stop_s=5 * TD)
    text = " ".join(res.assumptions)
    assert "method of characteristics" in text
    assert "T0" in text and "not a multiple of h" in text
    assert "backward-Euler" in text and "trapezoidal" in text


# ---------------------------------------------- declared limitation: a jump arriving through a line

CAP_F = 0.1e-12                    # far-end capacitor: τ = Z0·C = 5 ps, h/τ = 10 at h = Td/20


def far_end_capacitor_run(c_f, h=H, stop=4 * TD):
    c = Circuit(nodes=["s", "n1", "n2"], probes=["n2"], elements=[
        VoltageSource("VS", "s", "0", Step(0.0, V1)), Resistor("RS", "s", "n1", Z0),
        TLine("T0", "n1", "n2", Z0, TD), Capacitor("CL", "n2", "0", c_f)])
    return tr.simulate(c, step_s=h, stop_s=stop)


def test_declared_step_through_a_line_into_a_capacitor_rings_undamped():
    """Declared limitation (TLine docstring): lines do not propagate jump times, so an ideal step
    that arrives through a line at a stiff capacitive load is integrated by the trapezoidal rule
    without backward-Euler damping. Rs = Z0, far end C: the far end is the RC charge of the doubled
    incident wave E through Z0, r = h/τ, τ = Z0·C. With E stepping 0 → V between two grid solves the
    trapezoidal recurrence v' = [(2 − r)·v + r·(E + E')]/(2 + r) gives r·V/(2 + r), then
    V + V·(2r − 4)/(2 + r)², then deviations from V multiplied by (2 − r)/(2 + r) per step. At
    h = Td/20 and 0.1 pF (r = 10): overshoot 1/9 = 11.1 % of the step, ratio −2/3. The same
    capacitor stepped directly through Z0 is BE-damped: only the residual that transient.py declares
    for 2 < h/τ < ~30 (measured 0.028 %)."""
    res = far_end_capacitor_run(CAP_F)
    r = H / (Z0 * CAP_F)
    final = lattice.line_final_value_v(rs_ohm=Z0, rl_ohm=math.inf, source=lattice.step(V1))
    v = res.node_voltages_v["n2"]
    overshoot = (v.max() - final) / final
    exact = lattice.rc_step_v(res.times_s, r_ohm=Z0, c_f=CAP_F, v_step_v=final, t0_s=TD)
    after = res.times_s > TD + 1.5 * H                     # from Td + 2h: the exact charge is done
    dev = v[after] - exact[after]
    ratios = dev[1:6] / dev[:5]
    direct = tr.simulate(Circuit(nodes=["s", "n2"], probes=["n2"], elements=[
        VoltageSource("VS", "s", "0", Step(0.0, V1, t0_s=TD)), Resistor("RS", "s", "n2", Z0),
        Capacitor("CL", "n2", "0", CAP_F)]), step_s=H, stop_s=4 * TD)
    direct_overshoot = (direct.node_voltages_v["n2"].max() - final) / final
    print(f"\nstep through a line into {CAP_F:g} F at h = Td/20 (h/τ = {r:g}): overshoot {overshoot:.4%}, "
          f"successive deviation ratios {ratios}; stepped directly (BE): {direct_overshoot:.4%}")
    assert overshoot == pytest.approx((2 * r - 4) / (2 + r) ** 2, rel=1e-6)
    np.testing.assert_allclose(ratios, (2 - r) / (2 + r), rtol=1e-6)
    assert direct_overshoot < 1e-3
