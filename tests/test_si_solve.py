"""Gates of task 2.2, the transient in production (``engine/si/solve.py``): the start step under rule
B, tau_min, the acceptance by halving with an honest error estimate (the interpolation bound and the
third run), the ringing scan, the run budget, rule D's reuse, cancel and progress, and the
reference-waveform gate (rule B's safety evidence).

Synthetic circuits only. The exact oracles are ``tests/si_refs/lattice.py`` (lossless line with
resistive ends, RC and series RLC steps) and 0.1c's clamp-at-an-open-line solution
(``tests/test_si_newton.py``); the IBIS driver is the synthetic file's.
"""

from __future__ import annotations

import math
import time
from pathlib import Path

import numpy as np
import pytest
import test_si_newton as clamp
from si_refs import lattice

from coppernicus.engine.si import solve as so
from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.circuit import (
    Capacitor,
    Circuit,
    CurrentSource,
    Inductor,
    Resistor,
    Step,
    TableConductance,
    TLine,
    VoltageSource,
    assemble,
)
from coppernicus.engine.si.discontinuities import MAX_ELECTRICAL_LENGTH_RAD, via_model, via_stub
from coppernicus.engine.si.ibis import index_ibis_file
from coppernicus.engine.si.ibis.driver import ibis_driver, ibis_receiver, resolve_buffer
from coppernicus.engine.solve import Cancelled

EXACT = 1e-9        # GC9: exact-by-construction identities (the same arithmetic, a stored or parsed
                    # value, a sum of exact inputs): 1e-9 relative, no absolute floor

IBS = Path(__file__).parent / "data" / "ibis" / "synthetic_io33.ibs"
IBIS_MODEL = "SYN_LVC33_DRV12"
TARGET_PCT = 1.0                 # A3: the accepted waveform within 1 % of the swing
HONEST = 0.5                     # 0.3b precedent: the estimate at least half the true error
REF_CONVERGED_PCT = 0.1          # the reference's own h_ref vs h_ref/2 difference
REF_GATE_PCT = 0.99              # accepted vs reference: 1 % minus the reference's 0.1 %

# ------------------------------------------------------------------------------- oracles

Z0 = 50.0
TD = 0.7731e-9                   # not a multiple of any step tried (h0 = 10 ps and its halvings)
T0 = 0.1137e-9                   # the edge's corners off every grid
RISE = 0.2e-9                    # 0-100 % (a linear edge: 10-90 % / 0.8)
LINE_STOP = 8e-9

LATTICE = {                      # Rs, RL (inf: open; 0: the far end grounded)
    "matched": (50.0, 50.0),
    "open": (25.0, math.inf),
    "short": (25.0, 0.0),
    "series": (50.0, math.inf),
}


def lattice_circuit(rs, rl):
    far = "0" if rl == 0.0 else "f"
    elements = [VoltageSource("VS", "s", "0", Step(0.0, 1.0, t0_s=T0, rise_s=RISE)),
                Resistor("RS", "s", "n", rs), TLine("T1", "n", far, Z0, TD)]
    if 0.0 < rl < math.inf:
        elements.append(Resistor("RL", "f", "0", rl))
    nodes = ["s", "n"] + ([] if far == "0" else ["f"])
    return Circuit(nodes=nodes, elements=elements, probes=[p for p in ("n", "f") if p in nodes])


def lattice_exact(rs, rl, t, probe):
    return lattice.line_voltage_v(t, z0_ohm=Z0, delay_s=TD, rs_ohm=rs, rl_ohm=rl,
                                  source=lattice.Ramp(0.0, 1.0, T0, RISE),
                                  position=0.0 if probe == "n" else 1.0)


RC_R, RC_C = 50.0, 2e-12         # tau = 100 ps
STEP_T0 = 0.1037e-9


def rc_circuit():
    return Circuit(nodes=["s", "n"], probes=["n"], elements=[
        VoltageSource("VS", "s", "0", Step(0.0, 1.0, t0_s=STEP_T0)), Resistor("R", "s", "n", RC_R),
        Capacitor("C", "n", "0", RC_C)])


def rlc(zeta, l_h=5e-9, c_f=1e-12):
    r = 2 * zeta * math.sqrt(l_h / c_f)
    circuit = Circuit(nodes=["s", "a", "n"], probes=["n"], elements=[
        VoltageSource("VS", "s", "0", Step(0.0, 1.0, t0_s=STEP_T0)), Resistor("R", "s", "a", r),
        Inductor("L", "a", "n", l_h), Capacitor("C", "n", "0", c_f)])
    return circuit, r, l_h, c_f, 2 * math.pi * math.sqrt(l_h * c_f)


def true_error_v(res, exact):
    """max over the probes and samples of |run − exact|; ``exact(t, probe)``."""
    return max(float(np.max(np.abs(res.node_voltages_v[p] - exact(res.times_s, p))))
               for p in res.node_voltages_v)


def oracle_cases():
    """{name: (circuit, start step, stop, swing, exact(t, probe))}: the lattice line cases from rule
    B's start step, the RC and the series RLC (zeta 0.3) from a coarse start (tau/2, period/8) so the
    halving does the work. Every ideal step and edge corner is off the grid."""
    out = {}
    for name, (rs, rl) in LATTICE.items():
        c = lattice_circuit(rs, rl)
        out[f"line-{name}"] = (c, so.start_step(c, RISE).h0_s, LINE_STOP, 1.0,
                               lambda t, p, rs=rs, rl=rl: lattice_exact(rs, rl, t, p))
    out["rc"] = (rc_circuit(), RC_R * RC_C / 2, 1e-9, 1.0,
                 lambda t, p: lattice.rc_step_v(t, r_ohm=RC_R, c_f=RC_C, v_step_v=1.0, t0_s=STEP_T0))
    c, r, l_h, c_f, period = rlc(0.3)
    out["rlc-zeta-0.3"] = (c, period / 8, 4e-9, 1.0,
                           lambda t, p: lattice.series_rlc_step(t, r_ohm=r, l_h=l_h, c_f=c_f, v_step_v=1.0,
                                                                t0_s=STEP_T0).v_c_v)
    return out


ORACLES = oracle_cases()


@pytest.fixture(scope="module")
def accepted_oracles():
    out = {}
    for name, (c, h0, stop, swing, exact) in ORACLES.items():
        acc = so.accept_transient(c, h0, stop, swing_v=swing)
        out[name] = (acc, true_error_v(acc.result, exact), swing)
    return out


# ------------------------------------------------------------------------- accuracy, honesty

@pytest.mark.parametrize("name", list(ORACLES))
def test_gate_accuracy_accepted_waveform_within_one_percent_of_swing(accepted_oracles, name, si_row):
    """A3: on exact oracles with non-commensurate delays and edge corners off the grid, the accepted
    waveform's true max error is within 1 % of the swing."""
    acc, true, swing = accepted_oracles[name]
    print(f"\n{name}: h0 -> h {acc.step_s:.4g} s after {acc.halvings} halving(s); true error "
          f"{100 * true / swing:.4f} % of swing, estimate {acc.error_pct_of_swing:.4f} % (difference "
          f"{acc.difference_v:.3g} V, interpolation bound {acc.interpolation_bound_v:.3g} V, third run "
          f"{acc.third_run}); {acc.estimate}")
    assert acc.within_target
    si_row("2.2-accuracy", 100 * true / swing, TARGET_PCT, case=name)
    assert 100 * true / swing <= TARGET_PCT


@pytest.mark.parametrize("name", list(ORACLES))
def test_gate_honest_estimate_on_the_oracles(accepted_oracles, name, si_row):
    """The reported estimate is at least half the true error (0.3b precedent)."""
    acc, true, swing = accepted_oracles[name]
    print(f"\n{name}: estimate {acc.error_v:.4g} V, true {true:.4g} V, ratio "
          f"{acc.error_v / true if true else math.inf:.3g}")
    si_row("2.2-honest", acc.error_v, HONEST * true, rule="ge", case=name)
    assert acc.error_v >= HONEST * true


@pytest.mark.parametrize("h", [pytest.param(4.7e-12, id="h-4.7ps-same-delayed-sample"),
                               pytest.param(5e-12, id="h-5ps-every-delay-a-multiple")])
def test_gate_honest_estimate_on_the_0p1c_blind_case(h, si_row):
    """0.1c's blind case: the clamp at the far end of an open line, 0 → 5 V with a 100 ps edge. At
    4.7 ps the h and h/2 runs read the same delayed sample (213·4.7 ps = 426·2.35 ps) and agree
    better than they are right; the interpolation bound must carry the estimate. At 5 ps every delay
    is a multiple of h and h/2: the third run is made (h·15/16, no delay a multiple) and the estimate
    covers the true error (0 here: every corner on a sample)."""
    source = Step(0.0, clamp.VS_V, rise_s=clamp.EDGE_S)
    stop = round(10 * clamp.TD / h) * h
    acc = so.accept_transient(clamp.clamp_circuit(source=source), h, stop, swing_v=clamp.VS_V)
    waves = clamp.exact_clamp_waves(source, float(acc.result.times_s[-1]))

    def exact(t, p):
        if p == "n1":
            return (2 / 3) * (source.at(t) + np.interp(t, *waves["r"]))
        return np.interp(t, *waves["e"]) + np.interp(t, *waves["b"])

    true = true_error_v(acc.result, exact)
    print(f"\nblind case h = {h:g} s: accepted h {acc.step_s:g} s, true {true * 1e3:.3f} mV, estimate "
          f"{acc.error_v * 1e3:.3f} mV (h vs h/2 {acc.difference_v * 1e3:.3f} mV, interpolation bound "
          f"{acc.interpolation_bound_v * 1e3:.3f} mV, third run {acc.third_run})")
    si_row("2.2-honest", acc.error_v, HONEST * true, rule="ge", case=f"0.1c blind case h {h * 1e12:g} ps")
    assert acc.error_v >= HONEST * true
    if h == 5e-12:
        assert acc.third_run is not None and acc.third_run.k == 1
        assert not any(tr_mult(d, acc.third_run.step_s) for d in (clamp.TD,))
        assert any("third run" in a for a in acc.assumptions)
    else:
        assert acc.third_run is None
        assert acc.interpolation_bound_v > acc.difference_v      # the bound, not h vs h/2, carries it


def tr_mult(delay_s, step_s):
    from coppernicus.engine.si.tline import multiple_of
    return multiple_of(delay_s, step_s)


def test_interpolation_bound_is_zero_when_every_query_is_on_a_sample():
    """A matched line whose delay is a multiple of h: every history query lands on a sample (to
    rounding), so the bound is 0 and the h and h/2 runs agree; the third run is then made. The bound
    is compared with 0.0 exactly: it is a sentinel, the value ``interpolation_bound`` assigns when no
    query falls inside an interval (never computed arithmetic), so equality is its definition (GC9,
    Step C fix wave E-M9)."""
    c = Circuit(nodes=["s", "a", "b"], probes=["a", "b"], elements=[
        VoltageSource("V", "s", "0", Step(0.0, 1.0, t0_s=0.1e-9, rise_s=0.2e-9)),
        Resistor("RS", "s", "a", 50.0),
        TLine("T", "a", "b", 50.0, 0.7e-9), Resistor("RL", "b", "0", 50.0)])
    acc = so.accept_transient(c, 10e-12, 3e-9, swing_v=1.0)
    assert acc.interpolation_bound_v == 0.0
    assert acc.third_run is not None
    assert acc.third_run.step_s == pytest.approx(10e-12 * 15 / 16, rel=1e-12, abs=0.0)
    assert acc.within_target and acc.halvings == 0


# ------------------------------------------------------------------------------------ tau_min

def test_gate_tau_min_rc_exact(si_row):
    tc = so.time_constants(rc_circuit())
    assert tc.method == "dense" and tc.states == 1
    si_row("2.2-tau-min", abs(tc.tau_min_s - RC_R * RC_C) / (RC_R * RC_C), 1e-9, case="RC")
    assert tc.tau_min_s == pytest.approx(RC_R * RC_C, rel=1e-9, abs=0.0)


def test_gate_tau_min_conductance_into_c_exact(si_row):
    """A linear table conductance g into C (a current source drives it): tau = C/g, the table at its
    slope, exactly."""
    g, c_f = 0.02, 1e-12
    c = Circuit(nodes=["n"], probes=["n"], elements=[
        CurrentSource("I", "0", "n", Step(0.0, 1e-3)), TableConductance("G", "n", "0", (-1.0, 1.0), (-g, g)),
        Capacitor("C", "n", "0", c_f)])
    si_row("2.2-tau-min", abs(so.time_constants(c).tau_min_s - c_f / g) / (c_f / g), 1e-9,
           case="table conductance into C")
    assert so.time_constants(c).tau_min_s == pytest.approx(c_f / g, rel=1e-9, abs=0.0)


def test_tau_min_takes_a_table_at_its_largest_slope_inside_the_rails_and_excludes_clamps():
    """A clamp-like table that is off inside the rails (0 V across it there) adds nothing; a table
    whose steepest segment lies inside the rails counts with that slope times its largest k; IBIS
    clamps are excluded by name (declared)."""
    c_f = 1e-12
    clamp_v, clamp_i = (-1.0, 0.0, 0.5, 1.0), (-0.0, 0.0, 0.0, 1.0)   # conducts above 0.5 V only
    base = [VoltageSource("VR", "r", "0", Step(0.0, 0.0)), Resistor("R", "r", "n", 100.0),
            Capacitor("C", "n", "0", c_f)]
    no_table = Circuit(nodes=["r", "n"], probes=["n"], elements=base)
    tau_r = so.time_constants(no_table).tau_min_s
    assert tau_r == pytest.approx(100.0 * c_f, rel=1e-9, abs=0.0)
    # rails [0, 0] V: the table across n-0 sees V in [0, 0], slope 0 there
    off = Circuit(nodes=["r", "n"], probes=["n"], elements=base + [
        TableConductance("D", "n", "0", clamp_v, clamp_i)])
    assert so.time_constants(off).tau_min_s == pytest.approx(tau_r, rel=1e-9, abs=0.0)
    # a 1 V source raises the rails to [0, 1] V: the steep segment (2 S) counts, times k max 0.5
    k = Step(0.0, 0.5, t0_s=1e-10)
    on = Circuit(nodes=["r", "n"], probes=["n"], elements=[
        VoltageSource("VR", "r", "0", Step(0.0, 1.0)), Resistor("R", "r", "n", 100.0),
        Capacitor("C", "n", "0", c_f),
        TableConductance("D", "n", "0", clamp_v, clamp_i, k=k)])
    assert so.time_constants(on).tau_min_s == pytest.approx(c_f / (0.01 + 2.0 * 0.5), rel=1e-9, abs=0.0)
    named = Circuit(nodes=["r", "n"], probes=["n"], elements=[
        VoltageSource("VR", "r", "0", Step(0.0, 1.0)), Resistor("R", "r", "n", 100.0),
        Capacitor("C", "n", "0", c_f),
        TableConductance("U1.power_clamp", "n", "0", clamp_v, clamp_i)])
    tc = so.time_constants(named)
    assert tc.tau_min_s == pytest.approx(tau_r, rel=1e-9, abs=0.0)
    assert any("clamps excluded" in a and "U1.power_clamp" in a for a in tc.assumptions)


def test_tau_min_lines_are_their_z0_and_a_source_held_capacitor_has_no_time_constant():
    c = Circuit(nodes=["s", "a", "b"], probes=["b"], elements=[
        VoltageSource("V", "s", "0", Step(0.0, 1.0)), Capacitor("CS", "s", "0", 1e-12),
        Resistor("RS", "s", "a", 50.0), TLine("T", "a", "b", 50.0, 1e-9), Capacitor("CL", "b", "0", 0.2e-12)])
    tc = so.time_constants(c)
    assert tc.tau_min_s == pytest.approx(50.0 * 0.2e-12, rel=1e-9, abs=0.0)
    assert any("held by voltage sources" in a for a in tc.assumptions)


def ladder(sections):
    nodes = ["in"]
    elements = [VoltageSource("V", "in", "0", Step(0.0, 1.0)), Resistor("RS", "in", "a0", 25.0)]
    nodes.append("a0")
    prev = "a0"
    for k in range(sections):
        b, a = f"b{k}", f"a{k + 1}"
        nodes += [b, a]
        elements += [Inductor(f"L{k}", prev, b, 1e-9 * (1 + 0.1 * (k % 7))), Resistor(f"R{k}", b, a, 0.5),
                     Capacitor(f"C{k}", a, "0", 0.4e-12 * (1 + 0.05 * (k % 5)))]
        prev = a
    elements.append(Resistor("RT", prev, "0", 50.0))
    return Circuit(nodes=nodes, elements=elements, probes=[prev])


def test_tau_min_sparse_path_agrees_with_dense():
    """The ARPACK path (forced) against the dense eigenvalues on a 600-odd-unknown RLC ladder."""
    c = ladder(150)
    dense = so.time_constants(c, dense_max_unknowns=10_000)
    sparse = so.time_constants(c, dense_max_unknowns=0)
    assert dense.method == "dense" and sparse.method == "sparse"
    assert sparse.tau_min_s == pytest.approx(dense.tau_min_s, rel=1e-8, abs=0.0)


def test_tau_min_sparse_path_on_a_5000_unknown_ladder():
    """Risk item of the brief: the sparse path on a 5000-unknown ladder, timing recorded (printed),
    not asserted."""
    c = ladder(1250)                                   # 2 + 3 per section, 2 source branches... about 5000
    t0 = time.perf_counter()
    tc = so.time_constants(c)
    dt = time.perf_counter() - t0
    print(f"\nsparse tau_min: {tc.unknowns} unknowns, {tc.states} states, tau_min {tc.tau_min_s:.6g} s, "
          f"{dt:.3f} s ({tc.method})")
    assert tc.method == "sparse" and tc.unknowns >= 5000
    assert 0.0 < tc.tau_min_s < math.inf


# ---------------------------------------------------------------------------------- ringing

def test_gate_ringing_flagged_at_h_over_tau_6(si_row):
    """M0's risk: a ramp through a line into a small C (tau = Z0·C = 10 ps, the tau_min), run at
    h = 6·tau: the trapezoidal rule's alternation is flagged at the far end."""
    si_row("2.2-ringing", case="h/tau = 6 flagged")
    c = Circuit(nodes=["s", "a", "b"], probes=["a", "b"], elements=[
        VoltageSource("V", "s", "0", Step(0.0, 1.0, t0_s=0.1e-9, rise_s=0.5e-9)),
        Resistor("RS", "s", "a", 50.0),
        TLine("T", "a", "b", 50.0, 1e-9), Capacitor("CL", "b", "0", 0.2e-12)])
    tau = so.time_constants(c).tau_min_s
    assert tau == pytest.approx(10e-12, rel=1e-9, abs=0.0)
    ring = so.ringing_scan(tr.simulate(c, step_s=6 * tau, stop_s=4e-9))
    print(f"\nh/tau = 6: {ring}")
    assert ring is not None and ring.node == "b" and ring.flips > so.MAX_FLIP_RUN
    assert so.ringing_scan(tr.simulate(c, step_s=tau, stop_s=4e-9)) is None


def test_gate_physical_ring_not_flagged(si_row):
    """A physical damped ring (series RLC, zeta = 0.1) at the accepted h is not ringing."""
    si_row("2.2-ringing", case="physical ring (zeta 0.1) not flagged")
    c, r, l_h, c_f, period = rlc(0.1)
    acc = so.accept_transient(c, period / 10, 6e-9, swing_v=1.0)
    true = true_error_v(acc.result, lambda t, p: lattice.series_rlc_step(
        t, r_ohm=r, l_h=l_h, c_f=c_f, v_step_v=1.0, t0_s=STEP_T0).v_c_v)
    print(f"\nRLC zeta 0.1: h {acc.step_s:.4g} s ({period / acc.step_s:.1f} per period), "
          f"true {100 * true:.3f} %, "
          f"estimate {acc.error_pct_of_swing:.3f} %")
    assert acc.ringing is None and so.ringing_scan(acc.result) is None
    assert not any("ringing" in w for w in acc.warnings)


def stiff_rc(t0_s):
    """A stiff RC (tau = 0.1 ps) behind a 0.2 ns ramp starting at ``t0_s``: run at h = 5-10 ps (h/tau
    50-100) the trapezoidal rule alternates; the alternation's size depends on where the ramp's
    corners fall on the grid (measured: t0 0.1013 ns, 1.85 mV at 10 ps and 1.90 mV at 5 ps; t0 0.1037
    ns, 4.78 mV at 10 ps and 0.22 mV at 5 ps)."""
    return Circuit(nodes=["s", "n"], probes=["n"], elements=[
        VoltageSource("V", "s", "0", Step(0.0, 1.0, t0_s=t0_s, rise_s=0.2e-9)),
        Resistor("R", "s", "n", 50.0),
        Capacitor("C", "n", "0", 0.1e-12 / 50.0)])


def test_ringing_found_in_an_accepted_run_halves_once_more_then_warns():
    """A stiff RC (tau = 0.1 ps) behind a ramp: within target at h0 but alternating (h/tau = 100)
    above the floor (0.1 of the 1 % target: 1 mV of the 1 V swing); one more halving, still
    alternating above it: the warning names the node and the time. (Step C fix wave E-M1: the ramp
    starts at 0.1013 ns, where the alternation stays above the floor after the halving.)"""
    c = stiff_rc(0.1013e-9)
    acc = so.accept_transient(c, 10e-12, 1e-9, swing_v=1.0)
    assert acc.within_target
    assert acc.halvings == 1 and acc.step_s == pytest.approx(5e-12, rel=1e-12, abs=0.0)
    assert acc.ringing is not None and acc.ringing.node == "n"
    assert any("one more halving" in a for a in acc.assumptions)
    warn = [w for w in acc.warnings if w.startswith("ringing")]
    assert warn and "'n'" in warn[0] and "still there after one more halving" in warn[0]
    assert acc.ringing.amplitude_v >= acc.ringing_floor_v == pytest.approx(1e-3, rel=1e-9, abs=0.0)


def test_ringing_below_the_floor_is_reported_not_halved():
    """Step C fix wave (queued item, E-M1): an alternation below 0.1 of the error target (1 mV of the
    1 V swing at 1 %) never costs a halving: at h0 = 5 ps the stiff RC alternates by 0.22 mV, so
    the step is accepted as it is; the alternation is reported (``ringing``, an assumption), not
    warned."""
    acc = so.accept_transient(stiff_rc(0.1037e-9), 5e-12, 1e-9, swing_v=1.0)
    assert acc.within_target and acc.halvings == 0
    assert acc.ringing is not None and acc.ringing.amplitude_v < acc.ringing_floor_v
    assert acc.ringing_floor_v == pytest.approx(0.1 * TARGET_PCT / 100 * 1.0, rel=1e-9, abs=0.0)
    assert any("below the floor" in a for a in acc.assumptions)
    assert not any("ringing" in w for w in acc.warnings)
    assert not any("one more halving" in a for a in acc.assumptions)


def test_rule_d_reports_a_ring_below_the_floor_without_repeating():
    """E-M1: the floor reaches rule D too: a reused run alternating below it stays a single run at the
    reused step (no full acceptance), its alternation reported."""
    first = so.accept_transient(rc_circuit(), 5e-12, 1e-9, swing_v=1.0)
    assert first.step_s == pytest.approx(5e-12, rel=1e-12, abs=0.0)
    again = so.reuse_transient(stiff_rc(0.1037e-9), first, 20e-12, 1e-9, swing_v=1.0)
    assert again.reused and len(again.runs) == 1
    assert again.ringing is not None and again.ringing.amplitude_v < again.ringing_floor_v
    assert any("below the floor" in a for a in again.assumptions)
    assert not any("ringing" in w for w in again.warnings)


# ----------------------------------------------------------------------------------- budget

def test_gate_budget_allowing_one_pair_is_not_a_silent_accept(si_row):
    """The RC from h0 = 2·tau (well outside 1 %), with a budget of exactly one pair: within_target
    False and the warning with the measured estimate."""
    si_row("2.2-budget", case="one pair allowed")
    c, h0 = rc_circuit(), 2 * RC_R * RC_C
    pair = so.first_pair_estimate(c, h0, 1e-9)
    acc = so.accept_transient(c, h0, 1e-9, swing_v=1.0, budget=so.RunBudget(max_steps=pair.steps))
    print(f"\nbudget of one pair ({pair.steps} steps): {acc.warnings}")
    assert not acc.within_target and acc.halvings == 0
    assert acc.error_pct_of_swing > TARGET_PCT
    assert any("waveform error target not reached" in w and f"{acc.error_v:.4g}" in w for w in acc.warnings)
    with pytest.raises(so.BudgetExceeded):
        so.accept_transient(c, h0, 1e-9, swing_v=1.0, budget=so.RunBudget(max_steps=pair.steps - 1))


def test_estimate_run_counts_the_grid_steps_and_bounds_memory():
    c = lattice_circuit(25.0, math.inf)
    est = so.estimate_run(c, 10e-12, LINE_STOP)
    res = tr.simulate(c, step_s=10e-12, stop_s=LINE_STOP, record_line_waves=True)
    assert est.steps == len(res.times_s) - 1
    held = (sum(v.nbytes for v in res.node_voltages_v.values()) + res.times_s.nbytes
            + res.line_waves.memory_bytes)
    assert est.memory_bytes >= held


# ------------------------------------------------------------------------------- start step

def pad_between_lines(td2_s):
    return Circuit(nodes=["s", "a", "p", "b"], probes=["a", "p", "b"], elements=[
        VoltageSource("V", "s", "0", Step(0.0, 1.0, t0_s=0.05e-9, rise_s=0.1e-9)),
        Resistor("RS", "s", "a", Z0),
        TLine("T1", "a", "p", Z0, 0.31e-9), Capacitor("CPAD", "p", "0", 0.2e-12),
        TLine("T2", "p", "b", Z0, td2_s),
        Resistor("RL", "b", "0", Z0)])


@pytest.mark.parametrize("td2_s, limit", [(0.47e-9, "rise time"), (3.7e-12, "line 'T2'")])
def test_gate_start_step_pad_c_between_lines_does_not_lower_h0(td2_s, limit, si_row):
    """Rule B: a pad C between two Z0 lines, tau = (Z0/2)·C = 5 ps below t_r/10 = 10 ps, does not
    lower h0 = min(t_r/20, shortest line delay); the limiting element is named; tau_min reported."""
    t_r = 0.1e-9
    st = so.start_step(pad_between_lines(td2_s), t_r)
    si_row("2.2-start-step", abs(st.h0_s - min(t_r / 20, td2_s)) / min(t_r / 20, td2_s), 1e-9,
           case=f"pad C between lines, limited by the {limit}")
    assert st.h0_s == pytest.approx(min(t_r / 20, td2_s), rel=1e-9, abs=0.0)
    assert limit in st.limiting
    assert st.tau_min_s == pytest.approx(Z0 / 2 * 0.2e-12, rel=1e-9, abs=0.0)
    assert st.tau_min_s < t_r / 10
    half = so.start_step(pad_between_lines(td2_s), t_r, factor=0.5)
    assert half.h0_s == pytest.approx(st.h0_s / 2, rel=1e-12, abs=0.0)


def test_start_step_without_a_line_is_t_r_over_20(si_row):
    st = so.start_step(rc_circuit(), 0.3e-9)
    si_row("2.2-start-step", abs(st.h0_s - 0.3e-9 / 20) / (0.3e-9 / 20), 1e-12, case="no line")
    assert st.h0_s == pytest.approx(0.3e-9 / 20, rel=1e-12, abs=0.0)
    assert "rise time" in st.limiting
    assert st.tau_min_s == pytest.approx(RC_R * RC_C, rel=1e-9, abs=0.0)
    with pytest.raises(ValueError):
        so.start_step(rc_circuit(), 0.3e-9, factor=1.5)


def test_ibis_rise_time_from_the_v_t_tables_when_ramp_lacks_the_corner():
    """Without [Ramp], t_r comes from the V-T tables' 20-80 % crossings (each table's own first to
    last value), per edge its full-swing table (Step C fix wave E-M2), the faster edge, / 0.6;
    declared with the table's edge and line."""
    import dataclasses
    model = index_ibis_file(IBS).parse_model(IBIS_MODEL)
    no_ramp = dataclasses.replace(model, ramp=None)
    t_r, note = so.ibis_rise_0_100_s(no_ramp, ("typ",))
    assert "V-T table typ" in note and "/ 0.6" in note
    times = []
    for tables, low in ((model.rising_waveforms, True), (model.falling_waveforms, False)):
        w = next(w for w in tables if (w.v_fixture_v == 0.0) == low)   # rising into 0 V, falling into 3.3 V
        t, v = np.asarray(w.time_s), np.asarray(w.v_typ_v)
        lo, hi = v[0] + 0.2 * (v[-1] - v[0]), v[0] + 0.8 * (v[-1] - v[0])
        sign = 1.0 if v[-1] > v[0] else -1.0                         # the first crossings, linear between
        k20, k80 = int(np.argmax(sign * v >= sign * lo)), int(np.argmax(sign * v >= sign * hi))
        t20 = np.interp(lo, sorted([v[k20 - 1], v[k20]]), [t[k20 - 1], t[k20]][:: int(sign)])
        t80 = np.interp(hi, sorted([v[k80 - 1], v[k80]]), [t[k80 - 1], t[k80]][:: int(sign)])
        times.append(t80 - t20)
    assert t_r == pytest.approx(min(times) / 0.6, rel=1e-12, abs=0.0)
    ramp_t_r, _ = so.ibis_rise_0_100_s(model, ("typ",))
    print(f"\nV-T t_r {t_r:.4g} s against [Ramp] t_r {ramp_t_r:.4g} s")


def test_coupled_line_channel_through_start_step_and_acceptance():
    """An MTL (two coupled lines) reaches the solve's line paths: its modal delays in line_delays and
    the start step, its modal waves in the interpolation bound, no capacitor (tau_min inf)."""
    from coppernicus.engine.si.circuit import MTL, Pwl
    l_m = ((420e-9, 70e-9), (70e-9, 310e-9))
    c_m = ((95e-12, -14e-12), (-14e-12, 125e-12))
    c = Circuit(nodes=["s", "n1", "n2", "f1", "f2"], probes=["n1", "n2", "f1", "f2"], elements=[
        VoltageSource("VS", "s", "0", Pwl((0.05e-9, 0.25e-9), (0.0, 1.0))), Resistor("RS", "s", "n1", 50.0),
        Resistor("RN2", "n2", "0", 50.0), MTL("M1", ("n1", "n2"), ("f1", "f2"), l_m, c_m, 0.07),
        Resistor("RF1", "f1", "0", 50.0), Resistor("RF2", "f2", "0", 50.0)])
    delays = so.line_delays(c)
    assert len(delays) == 2 and all("mode" in name for name, _ in delays)
    st = so.start_step(c, 0.2e-9)
    assert st.h0_s == pytest.approx(min(0.2e-9 / 20, min(d for _, d in delays)), rel=1e-12, abs=0.0)
    assert st.tau_min_s == math.inf             # a sentinel (no capacitor or inductor), not arithmetic
    acc = so.accept_transient(c, st.h0_s, 4e-9, swing_v=1.0)
    assert acc.within_target
    assert acc.result.line_waves is not None and acc.result.line_waves.waves_v.shape[1] == 4
    assert acc.interpolation_bound_v > 0.0
    print(f"\nMTL: h0 {st.h0_s:.4g} s, estimate {acc.error_pct_of_swing:.4f} % (bound "
          f"{acc.interpolation_bound_v:.3g} V, difference {acc.difference_v:.3g} V)")


def test_ibis_rise_time_defaults_to_every_corner():
    """E-M2 ruling (D9): without corners named, every corner is used (the fastest, max, sets t_r)."""
    model = index_ibis_file(IBS).parse_model(IBIS_MODEL)
    assert so.ibis_rise_0_100_s(model) == so.ibis_rise_0_100_s(model, ("typ", "min", "max"))
    assert so.ibis_rise_0_100_s(model)[0] < so.ibis_rise_0_100_s(model, ("typ",))[0]


def test_ibis_v_t_fallback_takes_the_full_swing_table():
    """E-M2: where [Ramp] lacks a corner, each edge's t_r comes from its full-swing V-T table (rising
    into the fixture at the pull-down reference, 0 V here; falling into the one at the pull-up
    reference, the 3.3 V supply), the quantity [Ramp] gives (the review's probe: rising typ 2.634e-10
    s, equal to [Ramp] dV/dt_r), not from a partial-swing table of the other fixture; the table's
    line is named."""
    import dataclasses
    model = index_ibis_file(IBS).parse_model(IBIS_MODEL)
    no_ramp = dataclasses.replace(model, ramp=None)
    for corner in ("typ", "min", "max"):
        per_edge = []
        for tables, low in ((model.rising_waveforms, True), (model.falling_waveforms, False)):
            full = next(w for w in tables if (w.v_fixture_v == 0.0) == low)       # the full-swing fixture
            per_edge.append((so._crossing_20_80_s(np.asarray(full.time_s, dtype=float),
                                                 np.asarray(getattr(full, f"v_{corner}_v"), dtype=float)),
                             full.line))
        dt, line = min(per_edge)
        t_r, note = so.ibis_rise_0_100_s(no_ramp, (corner,))
        assert t_r == pytest.approx(dt / 0.6, rel=1e-12, abs=0.0)
        assert f"line {line}" in note and "full-swing" in note
    rising_full = next(w for w in model.rising_waveforms if w.v_fixture_v == 0.0)
    falling_full = next(w for w in model.falling_waveforms if w.v_fixture_v > 0.0)
    _, note_r = so.ibis_rise_0_100_s(dataclasses.replace(no_ramp, falling_waveforms=()), ("typ",))
    _, note_f = so.ibis_rise_0_100_s(dataclasses.replace(no_ramp, rising_waveforms=()), ("typ",))
    assert f"line {rising_full.line}" in note_r and f"line {falling_full.line}" in note_f


def test_rise_times_and_swing():
    assert so.rise_0_100_s(0.16e-9) == pytest.approx(0.2e-9, rel=1e-12, abs=0.0)
    model = index_ibis_file(IBS).parse_model(IBIS_MODEL)
    t_r, note = so.ibis_rise_0_100_s(model, ("typ",))
    fastest = min(model.ramp.dv_dt_r.typ.dt_s, model.ramp.dv_dt_f.typ.dt_s)
    assert t_r == pytest.approx(fastest / 0.6, rel=1e-12, abs=0.0) and "/ 0.6" in note
    t_all, _ = so.ibis_rise_0_100_s(model, ("typ", "min", "max"))
    fastest_max = min(model.ramp.dv_dt_r.max.dt_s, model.ramp.dv_dt_f.max.dt_s)
    assert t_all == pytest.approx(fastest_max / 0.6, rel=1e-12, abs=0.0)
    buf = resolve_buffer(model, "typ")
    assert so.ibis_swing_v(buf) == pytest.approx(buf.pullup_ref_v - buf.pulldown_ref_v, rel=EXACT, abs=0.0)


# ------------------------------------------------------------------- rule D, cancel, progress

def test_rule_d_reuses_the_accepted_step_for_a_slower_corner_and_repeats_for_a_faster():
    model = index_ibis_file(IBS).parse_model(IBIS_MODEL)

    def channel(corner):
        drv = ibis_driver("U1", "pad", model, corner, [(0.1e-9, "rising")]).subcircuit
        return assemble(["pad", "rx"], [drv, TLine("T1", "pad", "rx", Z0, 0.6137e-9),
                                        ibis_receiver("U2", "rx", model, corner).subcircuit], ["pad", "rx"])

    def h0(corner):
        return so.start_step(channel(corner), so.ibis_rise_0_100_s(model, (corner,))[0]).h0_s

    swing = {k: so.ibis_swing_v(resolve_buffer(model, k)) for k in ("typ", "min", "max")}
    first = so.accept_transient(channel("typ"), h0("typ"), 4e-9, swing_v=swing["typ"])
    slow = so.reuse_transient(channel("min"), first, h0("min"), 4e-9, swing_v=swing["min"])
    assert h0("min") > first.step_s
    assert slow.reused and slow.step_s == first.step_s and len(slow.runs) == 1 and slow.halvings == 0
    assert any("first corner's" in a for a in slow.assumptions)
    assert slow.error_v >= first.error_v
    fast = so.reuse_transient(channel("max"), first, h0("max"), 4e-9, swing_v=swing["max"])
    assert h0("max") < first.step_s
    assert not fast.reused and len(fast.runs) >= 2
    assert any("rule D" in w and "full acceptance was repeated" in w for w in fast.warnings)


def test_rule_d_repeats_the_acceptance_when_the_reused_run_rings():
    """The reused run alternates above the floor (4.78 mV at 10 ps against 1 mV): the full acceptance
    is repeated."""
    first = so.accept_transient(rc_circuit(), 10e-12, 1e-9, swing_v=1.0)
    again = so.reuse_transient(stiff_rc(0.1037e-9), first, 20e-12, 1e-9, swing_v=1.0)
    assert not again.reused
    assert any("ringing scan fired at the reused step" in w for w in again.warnings)


def test_rule_d_reused_run_outside_the_target_says_so():
    """A reused run whose own swing is smaller (the first corner's error is then a larger share of it)
    is not a silent accept: within_target False and the warning."""
    c = lattice_circuit(25.0, math.inf)
    first = so.accept_transient(c, 10e-12, LINE_STOP, swing_v=1.0)
    assert first.within_target and first.error_pct_of_swing > 0.5
    again = so.reuse_transient(c, first, 10e-12, LINE_STOP, swing_v=0.5)
    assert again.reused and not again.within_target
    assert any(w.startswith("waveform error target not reached") for w in again.warnings)


def test_recording_line_waves_does_not_change_the_waveforms():
    """Production runs record the line waves (for the interpolation bound): every waveform is
    identical, bit for bit, with and without the recording (a line case and the IBIS channel)."""
    for circuit, h in ((lattice_circuit(25.0, math.inf), 10e-12), (channel_ibis()[0], 19e-12)):
        off = tr.simulate(circuit, step_s=h, stop_s=3e-9)
        on = tr.simulate(circuit, step_s=h, stop_s=3e-9, record_line_waves=True)
        assert off.line_waves is None and on.line_waves is not None
        for p in off.node_voltages_v:
            assert np.array_equal(off.node_voltages_v[p], on.node_voltages_v[p])
        for name in off.source_currents_a:
            assert np.array_equal(off.source_currents_a[name], on.source_currents_a[name])


def test_cancel_and_progress():
    c = lattice_circuit(25.0, math.inf)
    seen = []
    acc = so.accept_transient(c, 10e-12, LINE_STOP, swing_v=1.0, progress=seen.append)
    assert seen and seen[-1] == 1.0 and all(b >= a for a, b in zip(seen, seen[1:]))
    assert acc.estimate.steps == sum(r.steps for r in acc.runs)
    calls = []

    def cancel():                                      # asked before each run and every 1000 grid steps
        calls.append(1)
        return len(calls) > 1

    # h0 = 5 ps: 1600 grid steps in the first run, so the second call comes from inside simulate
    with pytest.raises(Cancelled, match="transient cancelled at t ="):
        so.accept_transient(c, 5e-12, LINE_STOP, swing_v=1.0, cancel=cancel)
    assert len(calls) == 2
    calls.clear()
    with pytest.raises(Cancelled, match="between runs"):  # 800 steps: the second call is the runner's
        so.accept_transient(c, 10e-12, LINE_STOP, swing_v=1.0, cancel=cancel)


def test_inputs_are_checked():
    with pytest.raises(ValueError):
        so.accept_transient(rc_circuit(), 0.0, 1e-9, swing_v=1.0)
    with pytest.raises(ValueError):
        so.accept_transient(rc_circuit(), 1e-11, 1e-9, swing_v=0.0)
    with pytest.raises(ValueError):
        so.rise_0_100_s(-1.0)


# --------------------------------------------------------------------- reference waveforms

EDGE_10_90 = 0.16e-9             # the simple drivers' edge (0-100 % 0.2 ns)
F_KNEE_HZ = 0.5 / EDGE_10_90     # the knee frequency for the via's lambda/10 check


def simple_source(rs=30.0):
    return [VoltageSource("VS", "s", "0", Step(0.0, 1.0, t0_s=T0, rise_s=so.rise_0_100_s(EDGE_10_90))),
            Resistor("RS", "s", "n", rs)]


def channel_plain():
    return Circuit(nodes=["s", "n", "f"], probes=["n", "f"], elements=simple_source() + [
        Capacitor("CN", "n", "0", 1e-12), TLine("T1", "n", "f", Z0, 0.8371e-9),
        Capacitor("CF", "f", "0", 2e-12),
        Resistor("RF", "f", "0", 1e6)])


def via_pi(name, a, b, length_mm, barrel_mm=0.3, pad_mm=0.55, antipad_mm=0.9):
    v = via_model(length_mm, barrel_mm, pad_mm, antipad_mm, 4.2, f_max_hz=F_KNEE_HZ)
    assert all(lim.ok for lim in v.limits if lim.name == "electrical_length_rad")
    theta = 2 * math.pi * F_KNEE_HZ * v.delay_s
    assert theta <= MAX_ELECTRICAL_LENGTH_RAD
    return [Capacitor(f"{name}.c1", a, "0", v.c_end_f), Inductor(f"{name}.l", a, b, v.l_h),
            Capacitor(f"{name}.c2", b, "0", v.c_end_f)]


def channel_pad_via():
    return Circuit(nodes=["s", "n", "p", "q", "f"], probes=["n", "p", "q", "f"],
                   elements=simple_source(Z0) + [
        TLine("T1", "n", "p", Z0, 0.4129e-9), Capacitor("CPAD", "p", "0", 0.4e-12),
        *via_pi("V1", "p", "q", 1.0),
        TLine("T2", "q", "f", Z0, 0.5313e-9), Capacitor("CF", "f", "0", 1.5e-12)])


def channel_long_via(stub):
    elements = simple_source(Z0) + [TLine("T1", "n", "p", Z0, 0.3917e-9), *via_pi("V1", "p", "q", 2.4),
                                    TLine("T2", "q", "f", Z0, 0.6211e-9), Capacitor("CF", "f", "0", 1.5e-12)]
    nodes = ["s", "n", "p", "q", "f"]
    if stub:
        s = via_stub(0.8, 0.3, 0.9, 4.2)
        elements.append(TLine("STUB", "q", "st", s.z0_ohm, s.delay_s))
        nodes.append("st")
    return Circuit(nodes=nodes, probes=["n", "q", "f"], elements=elements)


def channel_branched():
    return Circuit(nodes=["s", "n", "j", "f1", "f2"], probes=["n", "j", "f1", "f2"],
                   elements=simple_source(20.0) + [
        TLine("T0", "n", "j", Z0, 0.3571e-9), TLine("T1", "j", "f1", 60.0, 0.4423e-9),
        TLine("T2", "j", "f2", 45.0, 0.6961e-9), Capacitor("C1", "f1", "0", 1.2e-12),
        Capacitor("C2", "f2", "0", 2.2e-12), Resistor("R2", "f2", "0", 120.0)])


def channel_series_r():
    return Circuit(nodes=["s", "d", "n", "f"], probes=["n", "f"], elements=[
        VoltageSource("VS", "s", "0", Step(0.0, 1.0, t0_s=T0, rise_s=so.rise_0_100_s(EDGE_10_90))),
        Resistor("RDRV", "s", "d", 15.0), Capacitor("CDRV", "d", "0", 1.5e-12),
        Resistor("RSER", "d", "n", 33.0),
        TLine("T1", "n", "f", Z0, 0.9137e-9), Capacitor("CF", "f", "0", 2e-12)])


def channel_ibis(corner="typ", parasitic=None):
    """The synthetic IBIS driver into a line and the synthetic receiver; ``parasitic``: None, ("via",
    length_mm) (a short via pi between the driver's pad and the line) or ("pad", c_f) (a pad C between
    two halves of the line)."""
    model = index_ibis_file(IBS).parse_model(IBIS_MODEL)
    drv = ibis_driver("U1", "pad", model, corner, [(T0, "rising")]).subcircuit
    rx = ibis_receiver("U2", "rx", model, corner).subcircuit
    if parasitic is None:
        items, nodes = [drv, TLine("T1", "pad", "rx", Z0, 0.6137e-9), rx], ["pad", "rx"]
    elif parasitic[0] == "via":
        items = [drv, *via_pi("V1", "pad", "q", parasitic[1], 0.2, 0.45, 0.7),
                 TLine("T1", "q", "rx", Z0, 0.6137e-9), rx]
        nodes = ["pad", "q", "rx"]
    else:
        items = [drv, TLine("T1", "pad", "p", Z0, 0.2911e-9), Capacitor("CPAD", "p", "0", parasitic[1]),
                 TLine("T2", "p", "rx", Z0, 0.3473e-9), rx]
        nodes = ["pad", "p", "rx"]
    c = assemble(nodes, items, nodes)
    return c, so.ibis_rise_0_100_s(model, (corner,))[0], so.ibis_swing_v(resolve_buffer(model, corner))


def channel_fast_pad(c_pad_f):
    """A pad C between two Z0 lines (its tau = (Z0/2) C), the far end a receiver C."""
    return Circuit(nodes=["s", "n", "p", "f"], probes=["n", "p", "f"], elements=simple_source(Z0) + [
        TLine("T1", "n", "p", Z0, 0.4129e-9), Capacitor("CPAD", "p", "0", c_pad_f),
        TLine("T2", "p", "f", Z0, 0.5313e-9), Capacitor("CF", "f", "0", 1.5e-12)])


def channel_short_via(length_mm):
    """A short traversed via (its pi model's LC sets tau_min) between two Z0 lines; the via's h/d is
    below [7.9]'s limit here (the model's own warning), which does not matter to the solve."""
    return Circuit(nodes=["s", "n", "p", "q", "f"], probes=["n", "p", "q", "f"],
                   elements=simple_source(Z0) + [
        TLine("T1", "n", "p", Z0, 0.4129e-9), *via_pi("V1", "p", "q", length_mm, 0.2, 0.45, 0.7),
        TLine("T2", "q", "f", Z0, 0.5313e-9), Capacitor("CF", "f", "0", 1.5e-12)])


def channel_strong_driver():
    """A strong driver (5 ohm) with a small output pad C (tau = (5 || 50) x 0.2 pF, about 0.9 ps)."""
    return Circuit(nodes=["s", "n", "f"], probes=["n", "f"], elements=simple_source(5.0) + [
        Capacitor("CPAD", "n", "0", 0.2e-12), TLine("T1", "n", "f", Z0, 0.8137e-9),
        Capacitor("CF", "f", "0", 2e-12)])


def reference_channels():
    """Channels named by what they hold; the ``h0/tau`` ones put rule B's h0 at about 3, 6 and 10 (or
    more) times the circuit's tau_min, the regime of M0's trapezoidal ringing (2 < h/tau < ~30)."""
    simple = so.rise_0_100_s(EDGE_10_90)
    pad_c = {3: 0.1333e-12, 6: 0.0667e-12, 10: 0.04e-12}                     # tau = (Z0/2) C, h0 = 10 ps
    via_mm = {3: 0.4, 5: 0.25, 10: 0.15}
    out = {"plain-line": lambda: (channel_plain(), simple, 1.0),
           "pad-c-via-pi": lambda: (channel_pad_via(), simple, 1.0),
           "long-via": lambda: (channel_long_via(False), simple, 1.0),
           "long-via-with-stub": lambda: (channel_long_via(True), simple, 1.0),
           "branched": lambda: (channel_branched(), simple, 1.0),
           "series-r-driver": lambda: (channel_series_r(), simple, 1.0),
           "ibis-driver": lambda: channel_ibis()}
    for ratio, c_f in pad_c.items():
        out[f"pad-c-h0/tau-{ratio}"] = lambda c_f=c_f: (channel_fast_pad(c_f), simple, 1.0)
    for ratio, mm in via_mm.items():
        out[f"short-via-h0/tau-{ratio}"] = lambda mm=mm: (channel_short_via(mm), simple, 1.0)
    out["strong-driver-pad-c"] = lambda: (channel_strong_driver(), simple, 1.0)
    out["ibis-via-0.4mm"] = lambda: channel_ibis("typ", ("via", 0.4))
    out["ibis-via-0.15mm"] = lambda: channel_ibis("typ", ("via", 0.15))
    out["ibis-max-pad-c"] = lambda: channel_ibis("max", ("pad", 0.04e-12))
    return out


REFERENCE_CHANNELS = reference_channels()
REFERENCE_STOP = 4e-9
REFERENCE_TABLE = {}


@pytest.mark.parametrize("name", list(REFERENCE_CHANNELS))
def test_gate_reference_waveform(name, si_row):
    """Rule B's safety evidence: the accepted waveform (from rule B's h0) against a fine-step reference
    of the same circuit. h_ref = the accepted h / 2^k, the first at or below min(h0/16, tau_min/8)
    (a power of two, so the reference holds every accepted sample; at most the brief's h_ref). The
    reference's own h_ref vs h_ref/2 difference is within 0.1 % of the swing (reported), and the
    accepted waveform is within 0.99 % of the swing of it over every probe and every sample. Step C
    fix wave E-M4: the reference is finer than the accepted run (k >= 1, never the run itself), and
    the estimate is honest, at least HONEST (0.5, 0.3b's precedent) of the gap less the reference's
    own convergence (the part of the gap the reference may carry)."""
    circuit, t_r, swing = REFERENCE_CHANNELS[name]()
    st = so.start_step(circuit, t_r)
    stop = math.ceil(REFERENCE_STOP / st.h0_s - 1e-9) * st.h0_s
    acc = so.accept_transient(circuit, st.h0_s, stop, swing_v=swing)
    bound_ref = min(st.h0_s / 16, st.tau_min_s / 8)
    k = math.ceil(math.log2(acc.step_s / bound_ref) - 1e-12)
    assert k >= 1, f"the reference would be the run itself (h {acc.step_s:.4g} s, bound {bound_ref:.4g} s)"
    h_ref = acc.step_s / 2 ** k
    ref = tr.simulate(circuit, step_s=h_ref, stop_s=stop)
    ref2 = tr.simulate(circuit, step_s=h_ref / 2, stop_s=stop)
    ref_diff = max(float(np.max(np.abs(ref.node_voltages_v[p] - ref2.node_voltages_v[p][::2])))
                   for p in ref.node_voltages_v)
    gap = max(float(np.max(np.abs(acc.result.node_voltages_v[p] - ref.node_voltages_v[p][:: 2 ** k])))
              for p in ref.node_voltages_v)
    row = {"h0_s": st.h0_s, "limiting": st.limiting, "tau_min_s": st.tau_min_s, "h_s": acc.step_s,
           "halvings": acc.halvings, "estimate_pct": acc.error_pct_of_swing, "h_ref_s": h_ref,
           "ref_convergence_pct": 100 * ref_diff / swing, "accepted_vs_ref_pct": 100 * gap / swing,
           "ringing": acc.ringing, "ring_warning": [w for w in acc.warnings if w.startswith("ringing")]}
    REFERENCE_TABLE[name] = row
    print(f"\nreference {name}: h0 {st.h0_s:.4g} s ({st.limiting}), tau_min {st.tau_min_s:.4g} s, h0/tau_min "
          f"{st.h0_s / st.tau_min_s:.3g}; accepted h {acc.step_s:.4g} s after {acc.halvings} halving(s), "
          f"estimate "
          f"{acc.error_pct_of_swing:.4f} %; h_ref {h_ref:.4g} s; reference h_ref vs h_ref/2 "
          f"{row['ref_convergence_pct']:.4f} %; accepted vs reference {row['accepted_vs_ref_pct']:.4f} % "
          f"of swing; ringing {acc.ringing}; assumptions on ringing "
          f"{[a for a in acc.assumptions if a.startswith('ringing')]}; warnings {row['ring_warning']}")
    assert acc.within_target
    assert row["ref_convergence_pct"] <= REF_CONVERGED_PCT
    si_row("2.2-reference", row["accepted_vs_ref_pct"], REF_GATE_PCT, case=name)
    assert row["accepted_vs_ref_pct"] <= REF_GATE_PCT
    assert acc.error_v >= HONEST * (gap - ref_diff), (acc.error_v, gap, ref_diff)


# ------------------------------------------------------ Step C fix wave: shared t_r (E-I2), E-M8

def test_shortest_rise_is_the_channels_t_r():
    """E-I2 ruling: the t_r for the merge decisions and the start step is the SHORTEST declared edge
    among the stimulus and the drivers (conservative), stated with every edge it was taken from."""
    t_r, note = so.shortest_rise_0_100_s({"stimulus (pwl)": 0.05e-9, "driver U1 (simple)": 0.25e-9,
                                          "driver U7 (IBIS, max)": None})
    assert t_r == pytest.approx(0.05e-9, rel=1e-12, abs=0.0)
    assert "shortest" in note and "stimulus (pwl)" in note and "driver U1 (simple)" in note
    for bad in ({}, {"a": None}, {"a": 0.0}, {"a": -1e-12}, {"a": float("nan")}):
        with pytest.raises(ValueError):
            so.shortest_rise_0_100_s(bad)


def test_an_uncomputable_tau_min_does_not_block_the_solve(monkeypatch):
    """E-M8: tau_min is reported, never used for the step (rule B): when it cannot be computed
    (ARPACK, or G + sigma C singular for every shift), start_step, the acceptance and rule D go on
    with tau_min = nan and a warning; the text does not claim there is no capacitor."""
    def broken(circuit, **kw):
        raise tr.CircuitError("tau_min: ARPACK did not converge (forced by the test)")
    monkeypatch.setattr(so, "time_constants", broken)
    c = rc_circuit()
    st = so.start_step(c, 0.3e-9)
    assert st.h0_s == pytest.approx(0.3e-9 / 20, rel=1e-12, abs=0.0) and math.isnan(st.tau_min_s)
    acc = so.accept_transient(c, 10e-12, 1e-9, swing_v=1.0)
    assert math.isnan(acc.tau_min_s) and acc.within_target
    assert any("tau_min could not be computed" in w and "ARPACK" in w for w in acc.warnings)
    assert not any("no capacitor or inductor" in a for a in acc.assumptions)
    again = so.reuse_transient(c, acc, 10e-12, 1e-9, swing_v=1.0)
    assert again.reused and math.isnan(again.tau_min_s)
    assert any("tau_min could not be computed" in w for w in again.warnings)
    assert not any("no capacitor or inductor" in a for a in again.assumptions)
