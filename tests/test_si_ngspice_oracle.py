"""Task 0.5 gates: the circuit IR exported as a SPICE netlist (``spice_export.py``) and run in ngspice,
the independent oracle of the native transient engine (spec D1, D13).

Each gate builds ONE circuit, simulates it natively and in ngspice (the exported netlist, ngspice's
maximum internal step forced to the native h), and compares at every native sample (ngspice's own
points read linearly between them): max |native − ngspice| <= 1 % of the swing. The cases are the
other tasks' own circuits, imported from their test modules so they are the same circuits:

* the six lattice cases of task 0.1b (``test_si_tline.CASES``: ideal step behind Rs into a 50 ohm,
  1 ns line, h = Td/20, 11·Td); swing: the source step V1;
* two coupled lines of task 0.2: its analytic homogeneous coupler (the plan's 2-line gate: ideal step,
  every port in sqrt(Z_e·Z_o), h = Td/40; degenerate modes, so the exporter's own decomposition takes
  an arbitrary modal basis) and its FEM coupled microstrip (needs the rust mesher, as task 0.2's gate;
  50 ohm ports, 0.5 ns ramp), both with task 0.2's swing, the aggressor's launched swing (coordinator
  ruling 2026-12-02); and task 0.2's asymmetric inhomogeneous pair (``RECIP_CASES["pair"]``, 50 ohm,
  0.15 ns ramp, h = 6.1 ps not commensurate with either modal delay), whose swing is the aggressor
  near end's largest |v| in the native run (task 0.2 defines no launched swing for it);
* the synthetic IBIS driver of task 0.4b (``tests/data/ibis``) into each of its waveforms' fixtures at
  every corner, h = 1 ps (gate (a)'s); swing: the table's (first to last row), as gate (a).

The swing definitions are fixed before measuring. The tests skip, with the reason, where ``ngspice``
is not installed; the ngspice version is printed with the results. The security tests (names,
comments, the forbidden commands) do not need ngspice, except the one that runs an injection attempt.
"""

from __future__ import annotations

import dataclasses
import math
import os
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pytest
import test_si_build_group as grp
import test_si_ibis_driver as drv_cases
import test_si_mtl as mtl_cases
import test_si_tline as tline_cases
from si_ngspice import NGSPICE, needs_ngspice, ngspice_version, read_ascii_raw, run_ngspice
from si_refs import crosstalk
from si_refs import ibis_truth as it

from coppernicus.engine.si import solve as si_solve
from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.circuit import (
    MTL,
    Capacitor,
    Circuit,
    CoupledInductors,
    Pulse,
    Pwl,
    Resistor,
    Step,
    Subcircuit,
    TableConductance,
    VoltageSource,
    assemble,
)
from coppernicus.engine.si.ibis import index_ibis_file
from coppernicus.engine.si.ibis.driver import driver_model, waveform_fixture
from coppernicus.engine.si.spice_export import (
    JUMP_RISE_FRACTION,
    SpiceExportError,
    SpiceNetlist,
    export_spice,
    export_spice_items,
    netlist_problems,
    waveform_points,
)

GATE_SWING = 0.01                     # max |native - ngspice| <= 1 % of the swing, every sample
DRIVER_H = 1e-12                      # the 0.4b gate (a) step


@pytest.fixture(scope="module", autouse=True)
def _print_version():
    if NGSPICE is not None:
        print(f"\noracle: {ngspice_version()} ({NGSPICE})")


def compare(circuit_or_items, h, stop, probes, swing, nodes=()):
    """(max |native - ngspice| / swing over every native sample of ``probes``, worst probe, the
    netlist, the native result, the ngspice run)."""
    if isinstance(circuit_or_items, Circuit):
        circuit = circuit_or_items
        net = export_spice(circuit, step_s=h, stop_s=stop, step_points=True)
    else:
        circuit = assemble(nodes, circuit_or_items, probes)
        net = export_spice_items(nodes, circuit_or_items, probes, step_s=h, stop_s=stop, step_points=True)
    res = tr.simulate(circuit, step_s=h, stop_s=stop)
    raw = run_ngspice(net)
    worst, where = 0.0, None
    for p in probes:
        spice = np.interp(res.times_s, raw.times_s, raw.node_v(net, p))
        err = float(np.max(np.abs(res.node_voltages_v[p] - spice))) / swing
        if err > worst:
            worst, where = err, p
    return worst, where, net, res, raw


# ----------------------------------------------------------------------------- gate: 0.1b lattice

@needs_ngspice
@pytest.mark.parametrize("case, rs, rl", tline_cases.CASES, ids=[c[0] for c in tline_cases.CASES])
def test_gate_lattice_cases_native_vs_ngspice(case, rs, rl, si_row):
    circuit = tline_cases.line_circuit(rs, rl, Step(0.0, tline_cases.V1))
    worst, where, _, _, raw = compare(circuit, tline_cases.H, 11 * tline_cases.TD, circuit.probes,
                                      tline_cases.V1)
    print(f"\n{case}: max |native - ngspice| = {worst:.3e} of the swing (at {where}; {len(raw.times_s)} "
          "ngspice points)")
    si_row("0.5-lattice", worst, GATE_SWING, case=f"{case}, ideal step")
    assert worst <= GATE_SWING


# The ideal step cannot show a line delay off by a fraction of h in the matched and parallel-termination
# cases (M1 review C, M10: +0.1...0.5 h gave 3.5e-14 there): an ideal step is sampled at h, so a late
# arrival lands on the same sample. A ramped source closes it. The ramp time is chosen from that
# criterion, before measuring: a delay error dt moves a ramp of the launched wave by launched x dt /
# ramp; the smallest launched wave of the six cases is V1/2 (matched), and the smallest error the review
# probed is 0.1 h, so a ramp of 2 h moves it by 0.5 x 0.1 / 2 = 2.5 % of V1, 2.5 times the gate.
LATTICE_RAMP_S = 2 * tline_cases.H
DELAY_FAULT_OF_H = 0.1                # the smallest sub-step delay error of the review's probe


@needs_ngspice
@pytest.mark.parametrize("case, rs, rl", tline_cases.CASES, ids=[c[0] for c in tline_cases.CASES])
def test_gate_lattice_cases_ramped_source_native_vs_ngspice(case, rs, rl, si_row):
    """The six lattice cases with the source ramped over LATTICE_RAMP_S (comment above); same gate."""
    circuit = tline_cases.line_circuit(rs, rl, Step(0.0, tline_cases.V1, 0.0, LATTICE_RAMP_S))
    worst, where, _, _, _ = compare(circuit, tline_cases.H, 11 * tline_cases.TD, circuit.probes,
                                    tline_cases.V1)
    print(f"\n{case}, ramped source: max |native - ngspice| = {worst:.3e} of the swing (at {where})")
    si_row("0.5-lattice", worst, GATE_SWING, case=f"{case}, ramped source")
    assert worst <= GATE_SWING


@needs_ngspice
def test_ramped_lattice_sees_a_sub_step_delay_error():
    """The ramped cases can fail where the ideal step cannot: the native line's delay DELAY_FAULT_OF_H
    x h too long, the netlist's right, in the matched and parallel-termination cases."""
    errs = {}
    for case, rs, rl in (c for c in tline_cases.CASES if c[0] in ("matched", "parallel_termination")):
        for label, rise in (("ramp", LATTICE_RAMP_S), ("ideal step", 0.0)):
            wave = Step(0.0, tline_cases.V1, 0.0, rise)
            good = tline_cases.line_circuit(rs, rl, wave)
            td_late = tline_cases.TD + DELAY_FAULT_OF_H * tline_cases.H
            late = tline_cases.line_circuit(rs, rl, wave, td=td_late)
            native = tr.simulate(late, tline_cases.H, 11 * tline_cases.TD)
            net = export_spice(good, step_s=tline_cases.H, stop_s=11 * tline_cases.TD, step_points=True)
            raw = run_ngspice(net)
            errs[case, label] = max(float(np.max(np.abs(native.node_voltages_v[p] - np.interp(
                native.times_s, raw.times_s, raw.node_v(net, p))))) for p in good.probes) / tline_cases.V1
    shown = ", ".join(f"{c} {lab} {e:.3g}" for (c, lab), e in errs.items())
    print(f"\ndelay +0.1 h in the native line: {shown} (of the swing; gate {GATE_SWING:g})")
    assert all(e > GATE_SWING for (_, lab), e in errs.items() if lab == "ramp")


# ------------------------------------------------------------------------- gate: 0.2 coupled lines

MTL_PAIR_RISE_S = 0.15e-9             # task 0.2's reciprocity ramp


def mtl_case(ll, cc, length, rise, h, stop, swing=None):
    circuit = mtl_cases.pair_circuit(ll, cc, length, Step(0.0, mtl_cases.V_S, 0.0, rise), r_ohm=50.0)
    if swing is None:
        res = tr.simulate(circuit, step_s=h, stop_s=stop)
        swing = float(np.max(np.abs(res.node_voltages_v["n1"])))
    return compare(circuit, h, stop, circuit.probes, swing)


@needs_ngspice
def test_gate_analytic_coupler_native_vs_ngspice(si_row):
    """Task 0.2's analytic homogeneous coupler (C11 100 pF/m, Cm 20 pF/m, er 4.0, 0.1 m; L = mu0 eps0
    er C^-1), ideal 1 V step, every port in sqrt(Z_e·Z_o), h = Td/40, 10·Td; swing v_s/2."""
    z0 = crosstalk.symmetric_pair(mtl_cases.AN_L, mtl_cases.AN_C).z0_ohm
    circuit = mtl_cases.pair_circuit(mtl_cases.AN_L, mtl_cases.AN_C, mtl_cases.AN_LEN,
                                     Step(0.0, mtl_cases.V_S), r_ohm=z0)
    worst, where, net, _, _ = compare(circuit, mtl_cases.AN_H, 10 * mtl_cases.AN_TD, circuit.probes,
                                      mtl_cases.V_S / 2)
    print(f"\nanalytic coupler: max |native - ngspice| = {worst:.3e} of the swing (at {where})")
    assert any("modal decomposition" in a for a in net.assumptions)
    si_row("0.5-coupled", worst, GATE_SWING, case="analytic coupler")
    assert worst <= GATE_SWING


@needs_ngspice
def test_gate_asymmetric_pair_native_vs_ngspice(si_row):
    """Task 0.2's asymmetric, inhomogeneous pair (L11 != L22, C11 != C22), 70 mm, h = 6.1 ps (not a
    divisor of either modal delay), 0.15 ns ramp, every port in 50 ohm, 4 ns. Its difference is the
    two engines' history interpolation at a step not commensurate with the modal delays: at h/4 it is
    smaller (measured 4.6e-3 at h, 6.3e-4 at h/2, 4.9e-4 at h/4, 2.6e-4 at h/8: no floor, so no
    decomposition error); h/4 is asserted smaller, nothing tighter."""
    ll, cc = mtl_cases.RECIP_CASES["pair"]
    worst, where, _, _, _ = mtl_case(ll, cc, mtl_cases.RECIP_LEN, MTL_PAIR_RISE_S, mtl_cases.RECIP_H, 4e-9)
    finer, _, _, _, _ = mtl_case(ll, cc, mtl_cases.RECIP_LEN, MTL_PAIR_RISE_S, mtl_cases.RECIP_H / 4, 4e-9)
    print(f"\nasymmetric pair: max |native - ngspice| = {worst:.3e} of the swing (at {where}); at h/4 "
          f"{finer:.3e}")
    si_row("0.5-coupled", worst, GATE_SWING, case="asymmetric pair")
    assert worst <= GATE_SWING and finer < worst


@needs_ngspice
@mtl_cases.needs_rust
def test_gate_fem_coupled_microstrip_native_vs_ngspice(si_row):
    """Task 0.2's FEM coupled microstrip (w = s = 0.3 mm, h 0.2 mm, er 4.3, 50 mm, 0.5 ns ramp, 50 ohm
    everywhere) at its gate step, the smallest modal delay / 50; swing: task 0.2's launched swing."""
    ll, cc, _ = mtl_cases.fem_matrices()
    worst, where, _, _, _ = mtl_case(ll, cc, mtl_cases.FEM_LEN, mtl_cases.FEM_RISE, mtl_cases.fem_h0()[0],
                                     mtl_cases.FEM_STOP, swing=mtl_cases.fem_launched_swing_v())
    print(f"\nFEM coupled microstrip: max |native - ngspice| = {worst:.3e} of the swing (at {where})")
    si_row("0.5-coupled", worst, GATE_SWING, case="FEM coupled microstrip")
    assert worst <= GATE_SWING


# --------------------------------------------------------------- gate: coupled groups (0.7.0)
#
# Whole circuits of ``build_group``, exported and run in ngspice, at the step ``accept_transient`` takes for
# the victim's peak. Two gates: 1 % of the swing on every probe, and 5 % of the victim's own peak on the
# victim's probes (1 % of a swing can be all of a small noise).

GATE_VICTIM_PEAK = 0.05


def group_gate(built, victim, swing, stop):
    """Both gates on ``built`` (a ``BuiltGroup``): (worst over every probe / swing, worst at the victim / its
    peak, the peak in V)."""
    assert built.circuit is not None, built.issues
    victims = list(built.probes[victim].values())
    h0 = si_solve.start_step(built.circuit, built.rise_s).h0_s
    acc = si_solve.accept_transient(built.circuit, h0, stop, swing_v=swing, peak_probes=victims)
    assert acc.within_target and acc.peak_within_target
    net = export_spice(built.circuit, step_s=acc.step_s, stop_s=stop, step_points=True)
    raw = run_ngspice(net)
    t = acc.result.times_s
    keep = t <= stop
    err = {p: float(np.max(np.abs(v - np.interp(t, raw.times_s, raw.node_v(net, p)))[keep]))
           for p, v in acc.result.node_voltages_v.items()}
    worst, at_victim = max(err.values()) / swing, max(err[p] for p in victims) / acc.peak_v
    print(f"\ngroup: h {acc.step_s:.3g} s, max |native - ngspice| = {worst:.3e} of the swing, "
          f"{at_victim:.3e} of the victim's {acc.peak_v:.4g} V peak")
    return worst, at_victim, acc.peak_v


def assert_group_gate(built, victim, swing, stop):
    worst, at_victim, peak = group_gate(built, victim, swing, stop)
    assert peak > 5e-3 * swing                                # there is noise to compare
    assert worst <= GATE_SWING and at_victim <= GATE_VICTIM_PEAK


def three_unlike(r_per_m=grp.TINY_R, reverse_c=False):
    ms = [grp.member(grp.channel(n, [grp.pad(0.6), grp.line(45, z), grp.pad(0.4)], r_per_m=r_per_m),
                     drive=None if n == "B" else grp.EDGE, r_ohm=30.0, r_load=200.0)
          for n, z in (("A", 55.0), ("B", 50.0), ("C", 62.0))]
    c = ("C", 10, 40, True) if reverse_c else ("C", 10, 40)
    return ms, [(29, ("A", 5, 35), ("B", 8, 37), c)], [grp.UNLIKE_3]


@needs_ngspice
def test_gate_group_of_three_unlike_lines_native_vs_ngspice():
    """Three members, every self and mutual term different, one of them reversed, spans of unlike length."""
    ms, sections, lcs = three_unlike(reverse_c=True)
    assert_group_gate(grp.group(ms, sections, lcs), "B", grp.SWING, 2e-9)


@needs_ngspice
def test_gate_group_with_two_stretches_of_different_members_native_vs_ngspice():
    """The victim runs beside one aggressor, then beside the other, and past a lumped 0.05 mm piece."""
    ms, _, _ = three_unlike()
    a_b, b_c = (tuple(m[np.ix_(k, k)] for m in grp.UNLIKE_3) for k in ([0, 1], [1, 2]))
    built = grp.group(ms, [(15, ("A", 5, 20), ("B", 5, 20)), (12, ("B", 25, 37), ("C", 8, 20)),
                           (0.05, ("A", 30, 30.05), ("B", 40, 40.05))], [a_b, b_c, a_b])
    assert [s["how"] for s in built.sections] == ["line", "line", "lumped"]
    assert any(isinstance(e, CoupledInductors) for e in built.circuit.elements)
    assert_group_gate(built, "B", grp.SWING, 2e-9)


@needs_ngspice
def test_gate_group_with_dc_resistance_native_vs_ngspice():
    """40 ohm/m on every conductor: several R_dc subsections in the coupled section."""
    ms, sections, lcs = three_unlike(r_per_m=40.0)
    built = grp.group(ms, sections, lcs)
    assert sum(isinstance(e, MTL) for e in built.circuit.elements) > 1
    assert_group_gate(built, "B", grp.SWING, 2e-9)


@needs_ngspice
@pytest.mark.parametrize("state", ["low", "high"])
def test_gate_group_with_ibis_drivers_native_vs_ngspice(synthetic_model, state):
    """The synthetic IBIS driver on both lines: the aggressor's rises, the victim's holds its level; the
    receivers are small capacitors. One coupled section from pad to pad: ngspice sends every corner of the
    IBIS tables through every ideal line as a breakpoint, and with more lines in a row they multiply (a run of
    minutes); the gates above have the mixed circuits."""
    dm = driver_model(synthetic_model, "typ")
    t_r, _ = si_solve.ibis_rise_0_100_s(synthetic_model, ("typ",))
    swing = si_solve.ibis_swing_v(dm.buffer)
    ms = []
    hold = [(1e-6, "rising" if state == "low" else "falling")]        # its first edge long after the run
    for name, edges in (("A", [(0.0, "rising")]), ("B", hold)):
        inp = grp.channel(name, [grp.pad(), grp.line(70), grp.pad()], r_per_m=5.0)

        def drive(ref, node, edges=edges):
            return dm.element(ref, node, edges).subcircuit

        def receive(ref, node):
            return Subcircuit(ref, "test_receiver", (node,), (), (Capacitor(f"{ref}.c", node, "0", 3e-12),))
        ms.append(grp.G.GroupMember(name, inp, grp.B.ChannelEnds(
            grp.B.ChannelEnd(inp.driver_pin, drive), (grp.B.ChannelEnd(inp.receiver_pins[0], receive),),
            t_r)))
    built = grp.group(ms, [(70, ("A", 0, 70), ("B", 0, 70))], [grp.pair_matrices(0.25, 0.18)])
    assert_group_gate(built, "B", swing, 3e-9)


# ------------------------------------------------------------------- gate: 0.4b driver in fixtures

@pytest.fixture(scope="module")
def synthetic_model():
    return index_ibis_file(it.DATA_DIR / it.IBS_FILE_NAME).parse_model(it.MODEL_WAVEFORMS)


COL = {"typ": "v_typ_v", "min": "v_min_v", "max": "v_max_v"}


@needs_ngspice
@pytest.mark.parametrize("corner", it.CORNERS)
def test_gate_synthetic_driver_into_its_fixtures_native_vs_ngspice(synthetic_model, corner, si_row):
    """The 0.4b synthetic driver (its Subcircuit flattened by the exporter: TableConductances with the
    Ku/Kd PWLs as B sources) into each waveform's own fixture, one stimulus edge at t = 0."""
    model = driver_model(synthetic_model, corner)
    worst_all = 0.0
    for edge in it.EDGES:
        for j, w in enumerate(synthetic_model.rising_waveforms if edge == "rising"
                              else synthetic_model.falling_waveforms):
            driver = model.element("U1", "pad", [(0.0, edge)])
            stop = float(w.time_s[-1] - getattr(model, edge).table_t0_s)
            v = getattr(w, COL[corner])
            swing = abs(v[-1] - v[0])
            items = [driver.subcircuit, waveform_fixture("FX", "pad", w, corner)]
            worst, _, net, _, _ = compare(items, DRIVER_H, stop, ("pad",), swing, nodes=("pad",))
            assert any("U1 (ibis_driver)" in a for a in net.assumptions)       # flattened, notes carried
            print(f"\ndriver {corner} {edge} waveform {j + 1}: max |native - ngspice| = {worst:.3e} of the "
                  "swing")
            worst_all = max(worst_all, worst)
    si_row("0.5-driver", worst_all, GATE_SWING, case="synthetic driver into its fixtures, every corner")
    assert worst_all <= GATE_SWING


# ------------------------------------------------- gate: the driver with two edges, the first cut
#
# M1 review C, I1 and M10: every stimulus edge after the first is a k(t) value jump, written as a ramp;
# a one-edge driver exports none. The falling edge comes at half the rising edge's settle time, so the
# rising edge is cut there (Ku/Kd jump; the driver's warning says so). The step is the production start
# step (G0 rule B, ``solve.start_step`` with ``solve.ibis_rise_0_100_s``: t_r/20, no line here); the
# review's 17.26 ps (min corner) is the other reading, the [Ramp]'s 20-80 % time / 20, also exported
# below. Two models: the synthetic file's (5 ps rows) and the same data re-tabulated on the driver tests'
# invented non-uniform grids (``test_si_ibis_driver.retabulated``, first rows 2 and 3 ps), whose first
# extraction-grid step, 0.125 ps, made the export fail from h = 12.5 ps up before the fix. Load: 50 ohm
# to ground. Swing, fixed before measuring: the pad's own DC levels into that load at the rising and the
# falling edge's final Ku/Kd (``Buffer.dc_pad_voltage_v``), the swing the waveform can show.

R_LOAD_OHM = 50.0
RISE_2080_OF_0100 = 0.6               # solve.RAMP_20_80_OF_0_100: the review's 20-80 % reading of t_r


def two_edge_driver(model, corner):
    """(items, circuit, production start step h, stop, swing, driver) of the cut two-edge case."""
    dm = driver_model(model, corner)
    t_cut = 0.5 * dm.rising.settle_s
    driver = dm.element("U1", "pad", [(0.0, "rising"), (t_cut, "falling")])
    items = [driver.subcircuit, Resistor("RL", "pad", "0", R_LOAD_OHM)]
    circuit = assemble(("pad",), items, ("pad",))
    t_r, _ = si_solve.ibis_rise_0_100_s(model, (corner,))
    h = si_solve.start_step(circuit, t_r).h0_s
    stop = t_cut + dm.falling.settle_s + 1e-9
    b = dm.buffer
    levels = [b.dc_pad_voltage_v(float(sw.ku[-1]), float(sw.kd[-1]), R_LOAD_OHM, 0.0)
              for sw in (dm.rising, dm.falling)]
    return items, circuit, h, stop, abs(levels[0] - levels[1]), driver


def model_variant(model, variant, corner):
    return model if variant == "file" else drv_cases.retabulated(model, corner)


#: The k(t) jump at the cut must matter: at least 10 x the extraction's own Ku/Kd tolerance (task 0.4b
#: gate (b)(2), 2 % of full scale), fixed before measuring (measured 0.85-0.90 in Ku, 0.17-0.23 in Kd).
MIN_JUMP = 10 * drv_cases.GATE_B_KUKD


def the_jump(k):
    """(time, value before, value after) of a k(t) Pwl's one jump."""
    ts, ls = k.times_s, k.levels
    j = next(i for i in range(len(ts) - 1) if ts[i] == ts[i + 1])
    return ts[j], ls[j], ls[j + 1]


def jump_late(k, h):
    """``k`` with its jump taken ``h`` late (the value before it held until t + h): a mishandled jump."""
    t, before, _ = the_jump(k)
    late = t + h
    after = float(k.at(np.array([late]))[0])
    pts = ([p for p in zip(k.times_s, k.levels) if p[0] < t] + [(t, before), (late, before), (late, after)]
           + [p for p in zip(k.times_s, k.levels) if p[0] > late])
    return Pwl(tuple(p[0] for p in pts), tuple(p[1] for p in pts))


@pytest.mark.parametrize("corner", it.CORNERS)
def test_two_edge_driver_exports_at_the_start_step(synthetic_model, corner):
    """The non-uniform model's two-edge driver exports at the production start step and at the 20-80 %
    reading (both failed before the fix): each jump keeps the value before it at its time and ramps
    over min(JUMP_RISE_FRACTION x h, JUMP_GAP_FRACTION x the gap to the next point)."""
    model = drv_cases.retabulated(synthetic_model, corner)
    items, _, h_b, stop, _, driver = two_edge_driver(model, corner)
    assert any("cut by the next edge" in w for w in driver.subcircuit.warnings)
    for h in (h_b, RISE_2080_OF_0100 * h_b):
        net = export_spice_items(("pad",), items, ("pad",), step_s=h, stop_s=stop)
        assert netlist_problems(net.text) == []
        assert any("ramps of min(" in a for a in net.assumptions)
        from coppernicus.engine.si.spice_export import JUMP_GAP_FRACTION, _separate_jumps

        for k in (driver.switching.ku, driver.switching.kd):
            pts = waveform_points(k, stop)
            out = _separate_jumps(pts, JUMP_RISE_FRACTION * h, "k")
            jumps = [j for j in range(len(pts) - 1) if pts[j][0] == pts[j + 1][0]]
            assert len(jumps) == 1 and len(out) == len(pts)
            assert all(b[0] > a[0] for a, b in zip(out, out[1:]))
            for j, ((t0, v0), (t1, v1)) in enumerate(zip(pts, out)):
                if j - 1 in jumps:
                    gap = pts[j + 1][0] - t0 if j + 1 < len(pts) else math.inf
                    assert (t1, v1) == (t0 + min(JUMP_RISE_FRACTION * h, JUMP_GAP_FRACTION * gap), v0)
                else:
                    assert (t1, v1) == (t0, v0)                  # the value before the jump at its time


def test_jump_ramps_are_sized_from_the_gap_and_errors_name_the_cause():
    """A jump's ramp is min(the largest ramp, JUMP_GAP_FRACTION x the gap to the next point), the full
    largest ramp for a jump at the last point; decreasing times and three points at one time are
    refused with their own message (the old message called a ramp overtaking the next point
    "non-decreasing")."""
    from coppernicus.engine.si.spice_export import JUMP_GAP_FRACTION, _separate_jumps

    pts = [(0.0, 0.0), (1e-12, 0.0), (1e-12, 1.0), (1.1e-12, 1.0), (5e-12, 1.0), (5e-12, 0.0)]
    out = _separate_jumps(pts, 1e-12, "w")
    assert out[2] == (1e-12 + JUMP_GAP_FRACTION * (1.1e-12 - 1e-12), 1.0)
    assert out[5] == (5e-12 + 1e-12, 0.0)
    moved = (2, 5)
    assert [p for j, p in enumerate(out) if j not in moved] == [p for j, p in enumerate(pts)
                                                                if j not in moved]
    with pytest.raises(SpiceExportError, match="decrease"):
        _separate_jumps([(0.0, 0.0), (2e-12, 1.0), (1e-12, 1.0)], 1e-13, "w")
    with pytest.raises(SpiceExportError, match="three"):
        _separate_jumps([(0.0, 0.0), (1e-12, 0.0), (1e-12, 1.0), (1e-12, 2.0)], 1e-13, "w")
    with pytest.raises(SpiceExportError, match="closer than"):
        _separate_jumps([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (math.nextafter(1.0, 2.0), 1.0)], 1e-13, "w")


@needs_ngspice
@pytest.mark.parametrize("variant", ["file", "non_uniform"])
@pytest.mark.parametrize("corner", it.CORNERS)
def test_gate_two_edge_driver_native_vs_ngspice(synthetic_model, variant, corner, si_row):
    """The cut two-edge driver into 50 ohm at the production start step, native against ngspice: the
    same 1 % gate, of the swing fixed above."""
    model = model_variant(synthetic_model, variant, corner)
    items, circuit, h, stop, swing, driver = two_edge_driver(model, corner)
    assert any("cut by the next edge" in w for w in driver.subcircuit.warnings)
    assert len(driver.switching.ku.jumps_s(stop)) == 1 and len(driver.switching.kd.jumps_s(stop)) == 1
    jumps = [abs(a - b) for _, b, a in (the_jump(driver.switching.ku), the_jump(driver.switching.kd))]
    worst, _, _, _, raw = compare(items, h, stop, ("pad",), swing, nodes=("pad",))
    print(f"\ntwo-edge driver ({variant}, {corner}, h {h:.4g} s, Ku/Kd jump {jumps[0]:.3f}/{jumps[1]:.3f}): "
          f"max |native - ngspice| = {worst:.3e} of the swing {swing:.4g} V ({len(raw.times_s)} ngspice "
          "points)")
    assert max(jumps) >= MIN_JUMP
    si_row("0.5-driver", worst, GATE_SWING, case=f"two-edge driver, {variant}, every corner")
    assert worst <= GATE_SWING


# ---------------------------------------------------------------------------- the gates can fail

@needs_ngspice
def test_oracle_gates_can_fail(monkeypatch, synthetic_model, si_row):
    """Each gate's metric exceeds 1 % of the swing when the two sides differ by a plausible fault:
    the lattice case with the native line's Z0 10 % high; the asymmetric pair with the NATIVE modal
    decomposition broken (one modal impedance 10 % high, task 0.2's ``scale_z`` fault: the exporter
    decomposes the line itself, so ngspice does not share the fault); the driver with C_comp missing
    from the netlist only; the two-edge driver (file model, typ) with the netlist's Ku/Kd jump taken
    one step h late (a mishandled jump)."""
    si_row("0.5-can-fail", case="broken export or engine")
    rs, rl = 25.0, float("inf")
    wave = Step(0.0, tline_cases.V1)
    good = tline_cases.line_circuit(rs, rl, wave)
    native = tr.simulate(tline_cases.line_circuit(rs, rl, wave, z0=1.1 * tline_cases.Z0), tline_cases.H,
                         11 * tline_cases.TD)
    net = export_spice(good, step_s=tline_cases.H, stop_s=11 * tline_cases.TD, step_points=True)
    raw = run_ngspice(net)
    lattice_err = max(float(np.max(np.abs(native.node_voltages_v[p]
                                          - np.interp(native.times_s, raw.times_s, raw.node_v(net, p)))))
                      for p in good.probes) / tline_cases.V1

    ll, cc = mtl_cases.RECIP_CASES["pair"]
    with monkeypatch.context() as m:
        mtl_cases.broken(m, "scale_z")
        pair_err, _, _, _, _ = mtl_case(ll, cc, mtl_cases.RECIP_LEN, MTL_PAIR_RISE_S, mtl_cases.RECIP_H, 4e-9)

    model = driver_model(synthetic_model, "typ")
    w = synthetic_model.rising_waveforms[0]
    driver = model.element("U1", "pad", [(0.0, "rising")])
    fixture = waveform_fixture("FX", "pad", w, "typ")
    stop = float(w.time_s[-1] - model.rising.table_t0_s)
    native = tr.simulate(assemble(("pad",), [driver.subcircuit, fixture], ("pad",)), DRIVER_H, stop)
    no_c = dataclasses.replace(driver.subcircuit, elements=tuple(e for e in driver.subcircuit.elements
                                                                 if not isinstance(e, Capacitor)))
    net = export_spice_items(("pad",), [no_c, fixture], ("pad",), step_s=DRIVER_H, stop_s=stop,
                             step_points=True)
    raw = run_ngspice(net)
    swing = abs(w.v_typ_v[-1] - w.v_typ_v[0])
    spice = np.interp(native.times_s, raw.times_s, raw.node_v(net, "pad"))
    driver_err = float(np.max(np.abs(native.node_voltages_v["pad"] - spice))) / swing
    items, circuit, h, stop, swing, two = two_edge_driver(synthetic_model, "typ")
    late = dataclasses.replace(two.subcircuit, elements=tuple(
        dataclasses.replace(e, k=jump_late(e.k, h)) if e.name in ("U1.pullup", "U1.pulldown") else e
        for e in two.subcircuit.elements))
    native = tr.simulate(circuit, h, stop)
    net = export_spice_items(("pad",), [late, items[1]], ("pad",), step_s=h, stop_s=stop, step_points=True)
    raw = run_ngspice(net)
    spice = np.interp(native.times_s, raw.times_s, raw.node_v(net, "pad"))
    jump_err = float(np.max(np.abs(native.node_voltages_v["pad"] - spice))) / swing
    print(f"\ncan fail: lattice Z0 +10 % {lattice_err:.3g}, native modal Z +10 % {pair_err:.3g}, driver "
          f"without C_comp in the netlist {driver_err:.3g}, two-edge driver with the netlist's k(t) jump one "
          f"step late {jump_err:.3g} (of the swing; gate {GATE_SWING:g})")
    assert lattice_err > GATE_SWING and pair_err > GATE_SWING and driver_err > GATE_SWING
    assert jump_err > GATE_SWING


# --------------------------------------------------------------------------- security and syntax

HOSTILE = (".control", "a b\nshell rm -rf /", "*# echo INJECTED", "x;y$z{w}", "n\r\n.include /etc/passwd",
           "N1", "n1", "write_en")


def hostile_circuit():
    nodes = HOSTILE
    elements = [VoltageSource(".endc\nshell ls", HOSTILE[0], "0",
                              Pulse(0.0, 1.0, 1e-10, 0.0, 0.0, 2e-10, 1e-9))]
    elements += [Resistor(f"R{i}\n*# shell echo INJECTED", a, b, 50.0)
                 for i, (a, b) in enumerate(zip(nodes, nodes[1:] + ("0",)))]
    elements.append(TableConductance("*#tc", HOSTILE[2], "0", (-1.0, 0.0, 1.0), (-1e-3, 0.0, 3e-3),
                                     k=Pwl((0.0, 1e-10, 1e-10, 2e-10), (0.0, 0.0, 1.0, 1.0))))
    return Circuit(nodes=nodes, elements=elements, probes=nodes)


def test_exporter_rebuilds_every_name_and_never_writes_a_forbidden_command(si_row):
    """Node and element names, the title, assumptions and warnings full of SPICE syntax (".control",
    newlines followed by "shell" or ".include", "*#" comment-commands, ";", "$", braces) never reach
    the netlist's syntax: names are rebuilt from an index and [a-z0-9_], comment text stays on "* "
    lines of printable ASCII, and every line passes the grammar check."""
    si_row("0.5-exporter-safety", case="node names rebuilt, no forbidden command")
    net = export_spice(hostile_circuit(), step_s=1e-12, stop_s=1e-9,
                       title="t\n*# shell echo INJECTED\n.control",
                       assumptions=("a\n.include x", "b\r\n*#echo y"), warnings=("w\nshell z",))
    lines = net.text.splitlines()
    assert netlist_problems(net.text) == []
    assert len(set(net.node_names.values())) == len(HOSTILE)                     # N1 and n1 stay apart
    assert all(re.fullmatch(r"n[0-9]+_[a-z0-9_]*", n) for n in net.node_names.values())
    assert all(re.fullmatch(r"[A-Z][0-9]+_[a-z0-9_]*", n) for n in net.element_names.values())
    for line in lines:
        assert not line.startswith("*#")
        if line.startswith("*"):
            assert line == "*" or line.startswith("* ")
            continue
        low = line.lower()
        assert not low.startswith((".control", ".endc", ".include", ".inc", ".lib", "shell", ".param",
                                   ".func"))
        assert not any(ch in line for ch in ";${}`'\"\\\r")
    assert [ln.split()[0] for ln in lines if ln.startswith(".")] == [".tran", ".end"]
    assert sum(1 for ln in lines if ln.startswith("*") and "INJECTED" in ln.upper()) >= 1   # kept, as text


def test_grammar_check_rejects_the_forbidden_lines(si_row):
    """The line check itself can fail: each forbidden line is reported."""
    si_row("0.5-exporter-safety", case="grammar check")
    for bad in ("*# echo x", ".control", ".endc", ".include x.lib", ".lib x", "shell ls", "write out.raw",
                ".param a=1", "Rx a b 1 ; c", "R1 a b {p}", "*\techo", ".options filetype=ascii\nshell"):
        assert netlist_problems("* title\n" + bad + "\n.end\n"), bad
    assert netlist_problems("* title\nR1 n1_a 0 50\n.tran 1e-12 1e-09 0 1e-12\n.end\n") == []


def test_unknown_options_and_values_are_refused():
    c = Circuit(nodes=("a",), elements=(VoltageSource("V", "a", "0", 1.0), Resistor("R", "a", "0", 1.0)))
    with pytest.raises(SpiceExportError, match="option"):
        export_spice(c, step_s=1e-12, stop_s=1e-9, options={"filetype": 1.0})
    with pytest.raises(SpiceExportError):
        export_spice(c, step_s=0.0, stop_s=1e-9)
    net = export_spice(c, step_s=1e-12, stop_s=1e-9, options={"reltol": 1e-4})
    assert ".options reltol=0.0001" in net.text


def test_waveforms_become_pwl_points_with_jumps_as_short_ramps():
    """Step, Pulse (periodic, zero rise) and Pwl as PWL points from t = 0; a jump keeps the value
    before it at its time and ramps over JUMP_RISE_FRACTION x h."""
    assert waveform_points(Step(0.0, 2.0, 1e-9, 0.0), 5e-9) == [(0.0, 0.0), (1e-9, 0.0), (1e-9, 2.0)]
    assert waveform_points(Step(1.0, 3.0, -1e-9, 0.0), 5e-9) == [(0.0, 3.0)]
    assert waveform_points(Step(0.0, 1.0, -1e-9, 2e-9), 5e-9) == [(0.0, 0.5), (1e-9, 1.0)]
    pts = waveform_points(Pulse(0.0, 1.0, 0.0, 0.0, 1e-10, 2e-10, 1e-9), 2.5e-9)
    assert pts[:4] == [(0.0, 0.0), (0.0, 1.0), (2e-10, 1.0), (3e-10, 0.0)]
    assert sum(1 for t, _ in pts if t >= 2.5e-9) == 0 and len(pts) == 12              # 3 pulses
    h = 1e-12
    net = export_spice(Circuit(nodes=("a",), elements=(VoltageSource("V", "a", "0", Step(0.0, 1.0)),
                                                       Resistor("R", "a", "0", 1.0))), step_s=h, stop_s=1e-9)
    assert f"PWL(0 0 {format(JUMP_RISE_FRACTION * h, '.17g')} 1)" in net.text


def test_subcircuits_are_flattened_with_their_notes():
    sub = Subcircuit("U9", "test_device", ("a",), ("U9.x",),
                     (Resistor("U9.r1", "a", "U9.x", 10.0), Capacitor("U9.c1", "U9.x", "0", 1e-12)),
                     ("assumed this",), ("warned that",))
    net = export_spice_items(("a",), [VoltageSource("V", "a", "0", 1.0), sub], ("a",), step_s=1e-12,
                             stop_s=1e-9)
    assert set(net.element_names) == {"V", "U9.r1", "U9.c1"} and "U9.x" in net.node_names
    assert "U9 (test_device): assumed this" in net.assumptions
    assert "U9 (test_device): warned that" in net.warnings
    assert "* Warnings:" in net.text


def test_multiconductor_line_is_written_with_controlled_sources_and_one_line_per_mode():
    ll, cc = mtl_cases.RECIP_CASES["three"]
    c = Circuit(nodes=("a", "b", "c", "d", "e", "f"),
                elements=(VoltageSource("V", "a", "0", 1.0),
                          MTL("M", ("a", "b", "c"), ("d", "e", "f"), ll, cc, 0.1),
                          *[Resistor(f"R{n}", n, "0", 50.0) for n in "bcdef"]))
    lines = export_spice(c, step_s=1e-12, stop_s=1e-9).text.splitlines()
    assert sum(ln.startswith("T") for ln in lines) == 3
    assert sum(ln.startswith("E") for ln in lines) == 18 and sum(ln.startswith("F") for ln in lines) == 18


@needs_ngspice
def test_injection_attempt_does_not_run_in_ngspice(si_row):
    """The hostile circuit runs in ngspice: the "*# echo INJECTED" texts in its names and title stay
    comments (ngspice runs a "*#" line as a command: measured), so INJECTED never appears in the log."""
    si_row("0.5-exporter-safety", case="injection attempt")
    net = export_spice(hostile_circuit(), step_s=1e-12, stop_s=1e-9, title="*# echo INJECTED")
    raw = run_ngspice(net)
    assert not any(line.strip().lower() == "injected" for line in raw.log.splitlines())
    assert len(raw.times_s) > 10
    # the check can fail: the same comment written raw (bypassing the exporter and the runner's guard)
    with tempfile.TemporaryDirectory() as tmp:
        raw_text = "* t\n*# echo INJECTED\nR1 a 0 1\nV1 a 0 1\n.tran 1e-12 1e-11\n.end\n"
        (Path(tmp) / "c.cir").write_text(raw_text)
        log = subprocess.run([NGSPICE, "-b", "-n", "c.cir"], cwd=tmp, capture_output=True, text=True,
                             timeout=60).stdout
    assert any(line.strip().lower() == "injected" for line in log.splitlines())


def test_raw_reader_refuses_a_binary_or_unordered_file(tmp_path):
    p = tmp_path / "x.raw"
    p.write_text("Title: t\nFlags: real\nNo. Variables: 2\nNo. Points: 2\nVariables:\n\t0\ttime\ttime\n"
                 "\t1\tv(a)\tvoltage\nValues:\n1\t0\n\t1\n0\t1\n\t2\n", encoding="ascii")
    with pytest.raises(ValueError, match="order"):
        read_ascii_raw(p)
    p.write_text("Title: t\nFlags: real\nBinary:\n", encoding="ascii")
    with pytest.raises(ValueError, match="Values"):
        read_ascii_raw(p)


def test_runner_refuses_an_unsafe_netlist():
    """The runner checks the grammar again before anything runs (no ngspice needed to see it refuse)."""
    bad = SpiceNetlist("* t\n*# shell echo x\n.end\n", {}, {}, 1e-12, 1e-9)
    with pytest.raises(ValueError, match="unsafe"):
        run_ngspice(bad)


# ------------------------------------------------------------------- the runner's environment (M1)

HOSTILE_ENV = {"PATH": "/p", "HOME": "/h", "TMPDIR": "/t", "TMP": "/t2", "TEMP": "/t3", "LANG": "C",
               "LC_ALL": "C", "LC_NUMERIC": "C", "SYSTEMROOT": "C:\\Windows", "SPICE_SCRIPTS": "/evil",
               "SPICE_LIB_DIR": "/evil", "SPICE_ASCIIRAWFILE": "0", "NGSPICE_INPUT_DIR": "/evil",
               "NGSPICE_MEAS_PRECISION": "9", "PYTHONPATH": "/x", "LD_PRELOAD": "/x.so",
               "DYLD_INSERT_LIBRARIES": "/x.dylib", "SPICE_EDITOR": "rm"}
ENV_KEPT = {"PATH": "/p", "HOME": "/h", "TMPDIR": "/t", "TMP": "/t2", "TEMP": "/t3", "LANG": "C",
            "LC_ALL": "C", "LC_NUMERIC": "C"}


def one_resistor():
    return Circuit(nodes=("a",), elements=(VoltageSource("V", "a", "0", 1.0), Resistor("R", "a", "0", 1.0)))


def test_runner_environment_is_an_allowlist():
    """ngspice gets PATH, HOME, the temporary folders, LANG and LC_*, SYSTEMROOT on Windows only, and
    SPICE_ASCIIRAWFILE=1 (the runner's own): never SPICE_SCRIPTS, SPICE_LIB_DIR or any other variable,
    which could point ngspice at another spinit (``-n`` does not stop it)."""
    from si_ngspice import ngspice_env

    assert ngspice_env(HOSTILE_ENV, windows=False) == {**ENV_KEPT, "SPICE_ASCIIRAWFILE": "1"}
    assert ngspice_env(HOSTILE_ENV, windows=True) == {**ENV_KEPT, "SYSTEMROOT": "C:\\Windows",
                                                      "SPICE_ASCIIRAWFILE": "1"}


@needs_ngspice
def test_runner_does_not_let_an_inherited_spice_scripts_run(monkeypatch, tmp_path):
    """The review's probe (M1): a spinit in a folder named by SPICE_SCRIPTS runs even with ``-n``; the
    runner does not pass the variable, so it never runs there. The check can fail: the same netlist
    run with the inherited environment does run it."""
    (tmp_path / "spinit").write_text("* spinit\necho SPINIT_RAN\n", encoding="ascii")
    monkeypatch.setenv("SPICE_SCRIPTS", str(tmp_path))
    net = export_spice(one_resistor(), step_s=1e-12, stop_s=1e-11)
    raw = run_ngspice(net)
    assert "SPINIT_RAN" not in raw.log and len(raw.times_s) > 2
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "c.cir").write_text(net.text, encoding="ascii")
        log = subprocess.run([NGSPICE, "-b", "-n", "-r", "o.raw", "c.cir"], cwd=tmp, capture_output=True,
                             text=True, timeout=60, env=dict(os.environ))
    assert "SPINIT_RAN" in log.stdout + log.stderr


def test_ngspice_is_there_when_required():
    """CI sets COPPERNICUS_REQUIRE_NGSPICE=1 where it installs ngspice (the ubuntu leg): the oracle
    gates skip when the executable is missing, so a missing ngspice must fail this test instead of
    passing as skips (as COPPERNICUS_REQUIRE_RUST does for the rust mesher)."""
    if os.environ.get("COPPERNICUS_REQUIRE_NGSPICE") != "1":
        pytest.skip("COPPERNICUS_REQUIRE_NGSPICE is not 1")
    assert NGSPICE is not None, "COPPERNICUS_REQUIRE_NGSPICE=1 but ngspice is not on PATH"
    assert re.fullmatch(r"ngspice-[0-9]+.*", ngspice_version()), ngspice_version()


def test_netlist_header_says_how_to_run_it():
    """M5: the netlist has no .print or .plot (the grammar allows neither), so a plain ``ngspice -b``
    runs nothing; the header names the command that does (batch with a raw file, or interactive)."""
    net = export_spice(one_resistor(), step_s=1e-12, stop_s=1e-11)
    head = [ln for ln in net.text.splitlines() if ln.startswith("*")]
    assert any(ln.startswith("* Run: ngspice -b -r ") for ln in head)
    assert any("interactive" in ln and "run" in ln for ln in head)
    assert netlist_problems(net.text) == []
