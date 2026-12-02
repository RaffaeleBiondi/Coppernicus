"""Task 0.1c gates: nonlinear table conductances and the Newton–Raphson iteration of the native
transient engine.

References, independent of the engine's Newton code:

* gate 1 (2-point table): the same circuit with a linear :class:`Resistor`, solved by the linear path
  of task 0.1a (no Newton);
* gate 2 (time-scaled table): the time-varying divider. A DC source Vs behind R = 100 Ω into the
  table k(t)·V/100 Ω, i.e. a resistance R_t = 100 Ω/k(t): v = Vs·R_t/(R + R_t) = Vs/(1 + k(t)). No
  reactive element, so it holds exactly at every solve;
* gate 3 (clamp): the far end of an open line seen from that end is the source 2·v_inc behind Z0
  (v_inc the launched wave) until the far end's own reflection returns to it, at 3·Td. With only
  the clamp there (memoryless), the far end on (Td, 3·Td) is the root of
  (2·v_inc − v)/Z0 = I_table(v − V_rail), solved here by bisection on ``np.interp`` of the table
  with the same linear extrapolation. Later arrivals have a smaller Thevenin voltage (the source
  reflection coefficient (25 − 50)/(25 + 50) is negative and the clamp's reflection is positive),
  so that root bounds the far end: the overshoot is clamped. Then h against h/2;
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
def test_gate_two_point_table_reproduces_the_resistor(span, ref):
    v_pts = TWO_POINT[span]
    table = TableConductance("RL", "f", ref, v_pts, tuple(v / 100.0 for v in v_pts))
    got = tr.simulate(loaded_line(table, ref), step_s=G1_H, stop_s=6 * TD)
    ref_run = tr.simulate(loaded_line(Resistor("RL", "f", ref, 100.0), ref), step_s=G1_H, stop_s=6 * TD)
    assert any("1 jump(s) fall inside the last sub-step" in a for a in got.assumptions)
    errors = {p: relative_error(got.node_voltages_v[p], ref_run.node_voltages_v[p]) for p in ("n1", "f")}
    print(f"\n2-point table ({span}, reference {ref!r}) vs 100 Ω resistor: max relative error {errors}; "
          f"Newton iterations {got.newton_iterations} (max {got.newton_max_iterations} per solve), "
          f"factorizations {got.n_factorizations} (resistor run {ref_run.n_factorizations})")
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

def test_gate_time_scaled_table_is_the_time_varying_divider():
    k = Pwl((0.2e-9, 1.2e-9), (0.0, 1.0))                          # a ramp 0 → 1
    c = Circuit(nodes=["s", "m"], probes=["m"], elements=[
        VoltageSource("VS", "s", "0", Dc(2.0)), Resistor("R1", "s", "m", 100.0),
        TableConductance("G1", "m", "0", (-1.0, 1.0), (-0.01, 0.01), k=k)])
    res = tr.simulate(c, step_s=7e-12, stop_s=2e-9)
    exact = 2.0 / (1.0 + k.at(res.times_s))
    err = relative_error(res.node_voltages_v["m"], exact)
    print(f"\ntime-scaled table k(t)·V/100 Ω (k ramp 0 → 1) vs Vs/(1 + k): max relative error {err:.3g}")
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


def clamp_circuit(extra=()):
    return Circuit(nodes=["s", "n1", "f", "rail"], probes=["n1", "f"], elements=[
        VoltageSource("VS", "s", "0", Step(0.0, VS_V)), Resistor("RS", "s", "n1", RS_OHM),
        TLine("T1", "n1", "f", Z0, TD), VoltageSource("VR", "rail", "0", Dc(RAIL_V)),
        TableConductance("DCLAMP", "f", "rail", DIODE_V, DIODE_I), *extra])


@pytest.mark.parametrize("h, stop", [
    pytest.param(CLAMP_H, 10 * TD, id="h-50ps-commensurate"),
    pytest.param(37e-12, 270 * 37e-12, id="h-37ps-non-commensurate")])
def test_gate_clamp_at_the_far_end_of_an_open_line(h, stop):
    """The brief's clamp gate at h and h/2. With h dividing Td (50 ps) the far end is memoryless and
    both runs sample the same algebraic values, so h vs h/2 agree to rounding; with Td/h = 27.03
    (37 ps, stop a multiple of h so the h/2 run holds every h sample) the arrivals are interpolated
    between solves, which the 1 % criterion then actually measures. In both, the plateau samples
    (more than h/2 from the arrival instants) equal the independent root."""
    runs = {step: tr.simulate(clamp_circuit(), step_s=step, stop_s=stop) for step in (h, h / 2)}
    coarse, fine = runs[h], runs[h / 2]
    plateau = first_plateau_v()
    far = coarse.node_voltages_v["f"]
    t = coarse.times_s
    on_plateau = (t > TD + h / 2) & (t < 3 * TD - h / 2)
    plateau_err = relative_error(far[on_plateau], np.full(on_plateau.sum(), plateau))
    diffs, swings = {}, {}
    assert len(fine.times_s) == 2 * len(coarse.times_s) - 1
    assert np.allclose(fine.times_s[::2], coarse.times_s, rtol=1e-12, atol=0.0)
    for p in ("n1", "f"):
        v_h, v_h2 = coarse.node_voltages_v[p], fine.node_voltages_v[p]
        diffs[p] = float(np.max(np.abs(v_h - v_h2[::2])))
        swings[p] = float(v_h.max() - v_h.min())
    print(f"\nclamp gate, h = {h:g} s: far-end first plateau {far[on_plateau][0]:.12g} V vs independent "
          f"root {plateau:.12g} V (rel {plateau_err:.3g}); far max {far.max():.6g} V "
          f"(unclamped {2 * V_INC:.6g} V); "
          f"h vs h/2 max diff {diffs} V, swings {swings} V, as % of swing "
          f"{ {p: 100 * diffs[p] / swings[p] for p in diffs} }; Newton iterations "
          f"{coarse.newton_iterations}/{fine.newton_iterations} (max per solve "
          f"{coarse.newton_max_iterations}/{fine.newton_max_iterations}), factorizations "
          f"{coarse.n_factorizations}/{fine.n_factorizations}")
    for res in runs.values():                                      # converged at every solve
        assert res.newton_max_iterations < tr.NEWTON_MAX_ITERATIONS
    assert plateau_err <= 1e-9
    assert far.max() <= plateau * (1 + 1e-9) and fine.node_voltages_v["f"].max() <= plateau * (1 + 1e-9)
    assert far.min() >= -1e-9
    for p in diffs:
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

def test_gate_newton_that_cannot_converge_raises_with_time_and_node():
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
    """A value jump of k(t) (two PWL points at one time) is a device jump: listed in the run's jumps
    and BE-damped; the divider follows k on both sides of it."""
    t_j = 0.5e-9
    k = Pwl((t_j, t_j), (1.0, 3.0))
    c = Circuit(nodes=["s", "m"], probes=["m"], elements=[
        VoltageSource("VS", "s", "0", Dc(2.0)), Resistor("R1", "s", "m", 100.0),
        TableConductance("G1", "m", "0", (-1.0, 1.0), (-0.01, 0.01), k=k)])
    res = tr.simulate(c, step_s=10e-12, stop_s=1e-9)
    assert res.jumps_s == pytest.approx((t_j,)) and res.be_intervals == 1
    assert relative_error(res.node_voltages_v["m"], 2.0 / (1.0 + k.at(res.times_s))) <= 1e-9
    assert any("k(t)" in a and "jump" in a for a in res.assumptions)


def test_extrapolation_is_declared_and_its_use_warned():
    table = TableConductance("RL", "f", "0", (-0.05, 0.05), (-0.0005, 0.0005))
    res = tr.simulate(loaded_line(table, "0"), step_s=G1_H, stop_s=3 * TD)
    assert any("extrapolated linearly" in a for a in res.assumptions)
    warned = [w for w in res.warnings if "'RL'" in w]
    assert warned and "outside its table" in warned[0]
    inside = TableConductance("RL", "f", "0", (-10.0, 10.0), (-0.1, 0.1))
    assert not any("outside its table" in w for w in
                   tr.simulate(loaded_line(inside, "0"), step_s=G1_H, stop_s=3 * TD).warnings)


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
