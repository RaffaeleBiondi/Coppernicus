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
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pytest
import test_si_mtl as mtl_cases
import test_si_tline as tline_cases
from si_ngspice import NGSPICE, needs_ngspice, ngspice_version, read_ascii_raw, run_ngspice
from si_refs import crosstalk
from si_refs import ibis_truth as it

from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.circuit import (
    MTL,
    Capacitor,
    Circuit,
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
def test_gate_lattice_cases_native_vs_ngspice(case, rs, rl):
    circuit = tline_cases.line_circuit(rs, rl, Step(0.0, tline_cases.V1))
    worst, where, _, _, raw = compare(circuit, tline_cases.H, 11 * tline_cases.TD, circuit.probes,
                                      tline_cases.V1)
    print(f"\n{case}: max |native - ngspice| = {worst:.3e} of the swing (at {where}; {len(raw.times_s)} "
          "ngspice points)")
    assert worst <= GATE_SWING


# ------------------------------------------------------------------------- gate: 0.2 coupled lines

MTL_PAIR_RISE_S = 0.15e-9             # task 0.2's reciprocity ramp


def mtl_case(ll, cc, length, rise, h, stop, swing=None):
    circuit = mtl_cases.pair_circuit(ll, cc, length, Step(0.0, mtl_cases.V_S, 0.0, rise), r_ohm=50.0)
    if swing is None:
        res = tr.simulate(circuit, step_s=h, stop_s=stop)
        swing = float(np.max(np.abs(res.node_voltages_v["n1"])))
    return compare(circuit, h, stop, circuit.probes, swing)


@needs_ngspice
def test_gate_analytic_coupler_native_vs_ngspice():
    """Task 0.2's analytic homogeneous coupler (C11 100 pF/m, Cm 20 pF/m, er 4.0, 0.1 m; L = mu0 eps0
    er C^-1), ideal 1 V step, every port in sqrt(Z_e·Z_o), h = Td/40, 10·Td; swing v_s/2."""
    z0 = crosstalk.symmetric_pair(mtl_cases.AN_L, mtl_cases.AN_C).z0_ohm
    circuit = mtl_cases.pair_circuit(mtl_cases.AN_L, mtl_cases.AN_C, mtl_cases.AN_LEN,
                                     Step(0.0, mtl_cases.V_S), r_ohm=z0)
    worst, where, net, _, _ = compare(circuit, mtl_cases.AN_H, 10 * mtl_cases.AN_TD, circuit.probes,
                                      mtl_cases.V_S / 2)
    print(f"\nanalytic coupler: max |native - ngspice| = {worst:.3e} of the swing (at {where})")
    assert any("modal decomposition" in a for a in net.assumptions)
    assert worst <= GATE_SWING


@needs_ngspice
def test_gate_asymmetric_pair_native_vs_ngspice():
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
    assert worst <= GATE_SWING and finer < worst


@needs_ngspice
@mtl_cases.needs_rust
def test_gate_fem_coupled_microstrip_native_vs_ngspice():
    """Task 0.2's FEM coupled microstrip (w = s = 0.3 mm, h 0.2 mm, er 4.3, 50 mm, 0.5 ns ramp, 50 ohm
    everywhere) at its gate step, the smallest modal delay / 50; swing: task 0.2's launched swing."""
    ll, cc, _ = mtl_cases.fem_matrices()
    worst, where, _, _, _ = mtl_case(ll, cc, mtl_cases.FEM_LEN, mtl_cases.FEM_RISE, mtl_cases.fem_h0()[0],
                                     mtl_cases.FEM_STOP, swing=mtl_cases.fem_launched_swing_v())
    print(f"\nFEM coupled microstrip: max |native - ngspice| = {worst:.3e} of the swing (at {where})")
    assert worst <= GATE_SWING


# ------------------------------------------------------------------- gate: 0.4b driver in fixtures

@pytest.fixture(scope="module")
def synthetic_model():
    return index_ibis_file(it.DATA_DIR / it.IBS_FILE_NAME).parse_model(it.MODEL_WAVEFORMS)


COL = {"typ": "v_typ_v", "min": "v_min_v", "max": "v_max_v"}


@needs_ngspice
@pytest.mark.parametrize("corner", it.CORNERS)
def test_gate_synthetic_driver_into_its_fixtures_native_vs_ngspice(synthetic_model, corner):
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
    assert worst_all <= GATE_SWING


# ---------------------------------------------------------------------------- the gates can fail

@needs_ngspice
def test_oracle_gates_can_fail(monkeypatch, synthetic_model):
    """Each gate's metric exceeds 1 % of the swing when the two sides differ by a plausible fault:
    the lattice case with the native line's Z0 10 % high; the asymmetric pair with the NATIVE modal
    decomposition broken (one modal impedance 10 % high, task 0.2's ``scale_z`` fault: the exporter
    decomposes the line itself, so ngspice does not share the fault); the driver with C_comp missing
    from the netlist only."""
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
    print(f"\ncan fail: lattice Z0 +10 % {lattice_err:.3g}, native modal Z +10 % {pair_err:.3g}, driver "
          f"without C_comp in the netlist {driver_err:.3g} (of the swing; gate {GATE_SWING:g})")
    assert lattice_err > GATE_SWING and pair_err > GATE_SWING and driver_err > GATE_SWING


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


def test_exporter_rebuilds_every_name_and_never_writes_a_forbidden_command():
    """Node and element names, the title, assumptions and warnings full of SPICE syntax (".control",
    newlines followed by "shell" or ".include", "*#" comment-commands, ";", "$", braces) never reach
    the netlist's syntax: names are rebuilt from an index and [a-z0-9_], comment text stays on "* "
    lines of printable ASCII, and every line passes the grammar check."""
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


def test_grammar_check_rejects_the_forbidden_lines():
    """The line check itself can fail: each forbidden line is reported."""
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
def test_injection_attempt_does_not_run_in_ngspice():
    """The hostile circuit runs in ngspice: the "*# echo INJECTED" texts in its names and title stay
    comments (ngspice runs a "*#" line as a command: measured), so INJECTED never appears in the log."""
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
