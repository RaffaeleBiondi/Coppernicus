"""Task 0.4b gates: the IBIS driver (Ku/Kd switching coefficients) and receiver as elements of the
native transient engine.

Truth: ``tests/si_refs/ibis_truth.py`` (task 0.R2, read-only) and the files generated from it,
``tests/data/ibis/synthetic_io33.ibs`` / ``.pkg``. The driver under test is built from the PARSED file
only (task 0.4a's parser); the truth's closed forms are used only to judge it.

* Gate (a), consistency (true by construction, it checks the code): each V-T waveform of the
  synthetic file, simulated into its own fixture, is reproduced within 1 % of its swing at every
  table time.
* Gate (b), non-circular: (1) simulated into the [Ramp] test load (IBIS 8.0 section 9, 3) b: R_load
  to GND for the rising edge, to POWER for the falling edge), the 20-80 % dV/dt matches the file's
  [Ramp] within the sampling tolerance of :func:`ramp_tolerance`; (2) the recovered Ku/Kd match
  Ku_true/Kd_true within 2 % of full scale (full scale = 1). Part (1) is nearly circular on this
  file: its [Ramp] loads equal one waveform fixture of each edge at every corner (50 ohm to 0 V for
  the rising edge, 50 ohm to the corner's Vcc for the falling one), so a mistake made the same way
  in the extraction and in the simulation (e.g. the wrong C_comp column) passes it; part (2) and
  the static pad-current check catch those (see the mutation tests and the report).
* Gate (c), private (skips without ``COPPERNICUS_PRIVATE_IBIS``): every LVCMOS33 model of the user's
  files passes (a) and (b)(1), or is "file inconsistent" (plan amendment 2026-12-02): its own
  waveform into the [Ramp] load disagrees with its [Ramp] beyond the tolerance, measured from the
  tables alone, it still passes (a) and the driver warns; counts pass / file inconsistent / fail
  only are printed, fail must be 0.
* Gate (c) through the production path (Task 3.3, private, same skip): the same models' driver built by
  the IBIS production path's seam (``service.si._ibis_end``: the pad assembled from its component,
  Task 3.2, then ``driver_model``) from the file's bytes indexed in memory (never imported into a
  library, never copied), passes the same gates (a) and (b)(1); counts only, fail must be 0.
* Gate (d), C_comp under trapezoidal integration: the waveform at h and h/2 differs by <= 1 % of
  the swing; the integrator shows no sustained step-to-step sign alternation of the C_comp current
  after the backward-Euler steps, and what alternates with the extracted Ku/Kd (the forcing's) moves
  C_comp by <= 1 % of the swing (the criterion and its derivation: the gate (d) section comment).
"""

from __future__ import annotations

import dataclasses
import math
import os
import time
from pathlib import Path

import numpy as np
import pytest
from si_refs import ibis_truth as it

from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.circuit import (
    Capacitor,
    Circuit,
    CircuitError,
    Pwl,
    Resistor,
    Subcircuit,
    TableConductance,
    VoltageSource,
    assemble,
)
from coppernicus.engine.si.ibis import driver as driver_module
from coppernicus.engine.si.ibis import index_ibis_file
from coppernicus.engine.si.ibis.driver import (
    DriverModel,
    EdgeSwitching,
    IbisDriverError,
    driver_model,
    find_package_model,
    ibis_driver,
    ibis_receiver,
    package_for_pin,
    ramp_load,
    resolve_buffer,
    v_fixture_for,
    waveform_fixture,
)
from coppernicus.engine.si.ibis.model import Corners, IVTable, Waveform

EXACT = 1e-9        # GC9: exact-by-construction identities (the same arithmetic, a stored or parsed
                    # value, a sum of exact inputs): 1e-9 relative, no absolute floor

IBS = it.DATA_DIR / it.IBS_FILE_NAME
PKG = it.DATA_DIR / it.PKG_FILE_NAME
TRUTH = it.MODELS[it.MODEL_WAVEFORMS]
COL = {"typ": "v_typ_v", "min": "v_min_v", "max": "v_max_v"}

GATE_A_SWING = 0.01        # gate (a): 1 % of the waveform's swing
GATE_B_KUKD = 0.02         # gate (b)(2): 2 % of full scale
GATE_D_SWING = 0.01        # gate (d): h vs h/2 within 1 % of the swing


@pytest.fixture(scope="module")
def index():
    return index_ibis_file(IBS)


@pytest.fixture(scope="module")
def drv(index):
    return index.parse_model(it.MODEL_WAVEFORMS)


@pytest.fixture(scope="module")
def ramp_only(index):
    return index.parse_model(it.MODEL_RAMP_ONLY)


def waveforms_of(model, edge):
    return model.rising_waveforms if edge == "rising" else model.falling_waveforms


def run(items, h, stop, probes=("pad",), nodes=("pad",), be_substeps=tr.BE_SUBSTEPS):
    return tr.simulate(assemble(nodes, items, probes), h, stop, be_substeps=be_substeps)


# --------------------------------------------------------------------------------------- gate (a)

@pytest.mark.parametrize("fixture", [0, 1])
@pytest.mark.parametrize("edge", it.EDGES)
@pytest.mark.parametrize("corner", it.CORNERS)
def test_gate_a_each_waveform_reproduced_into_its_own_fixture(drv, corner, edge, fixture, si_row):
    """The driver (one stimulus edge at t = 0) into the fixture of one of its own waveform tables
    (R_fixture to V_fixture of that corner) reproduces the table at every table time within 1 % of
    the table's swing (h = 1 ps, a fifth of the table step; the run is 3 ns, the table's length). The
    table's first time is the stimulus (section 6.1), so table time t is compared at t - t0."""
    w = waveforms_of(drv, edge)[fixture]
    driver = ibis_driver("U1", "pad", drv, corner, [(0.0, edge)])
    assert not driver.reduced_accuracy
    err = gate_a_error(driver, w, corner, 1e-12)
    print(f"\ngate (a) {corner} {edge} fixture {fixture}: max |sim - table| = {err:.3e} of swing")
    si_row("0.4b-a", err, GATE_A_SWING, case=f"{corner}, both edges and fixtures")
    assert err <= GATE_A_SWING


def gate_a_error(driver, w, corner, h):
    """Gate (a)'s error: the driver (one stimulus edge at t = 0) into the waveform's own fixture, at
    every row of the table with data at ``corner`` (table time t at t - t0 from the stimulus; the
    simulation read linearly between its steps where a row falls between them), as a fraction of the
    table's swing (first to last row)."""
    t_rel = w.time_s - getattr(driver.model, w.edge).table_t0_s
    res = run([driver.subcircuit, waveform_fixture("FX", "pad", w, corner)], h, t_rel[-1])
    v_table = getattr(w, COL[corner])
    rows = ~np.isnan(v_table)                            # NA rows of a min/max column
    v_sim = np.interp(t_rel[rows], res.times_s, res.node_voltages_v["pad"])
    swing = abs(v_table[rows][-1] - v_table[rows][0])
    return float(np.abs(v_sim - v_table[rows]).max() / swing)


# --------------------------------------------------------------------------------------- gate (b)

def ramp_tolerance(dt_sample_s: float, t2080_s: float) -> float:
    """Relative tolerance of the [Ramp] check, fixed before measuring.

    The driver is extracted from waveform tables sampled at their own time points. The file
    determines the edge only at its samples (between them the driver interpolates, a choice of the
    tool, not data): a crossing of the 20 % or 80 % level is resolved to the sampling interval that
    brackets it. ``dt_sample_s`` is the longest of those bracketing intervals (:func:`bracketing_step_s`:
    over the edge's tables, at the simulated 20 % and 80 % crossings; 5 ps on the synthetic file,
    whose tables are uniform). Allowing each of the two crossing times half that interval,
    |dt20|, |dt80| <= dt_sample/2, the 20-80 % time T = t80 - t20 is resolved within +-dt_sample,
    so the rate dV/dt = 0.6 * swing / T within

        tol = dt_sample / T,

    with T the file's [Ramp] time (the denominator of its dV/dt). Synthetic file: dt_sample = 5 ps,
    T = 158.8 ... 396.0 ps, tol = 3.1 % ... 1.3 %. (The linear-interpolation error alone is second
    order, about (dt_sample/T)^2 = 1e-3 or less; the measured error is printed against both.)"""
    return dt_sample_s / t2080_s


def table_ramp_rate(w, corner):
    """20-80 % dV/dt of a waveform table itself (levels: its first and last rows)."""
    v = getattr(w, COL[corner])
    rows = ~np.isnan(v)
    t, v = w.time_s[rows], v[rows]
    up = v[-1] > v[0]
    t20 = crossing_time(t, v, v[0] + 0.2 * (v[-1] - v[0]), up)
    t80 = crossing_time(t, v, v[0] + 0.8 * (v[-1] - v[0]), up)
    return 0.6 * abs(v[-1] - v[0]) / (t80 - t20)


def bracketing_step_s(model, edge, corner, driver, crossings_s):
    """The longest table interval, over the edge's tables (rows with data at ``corner``), that holds
    one of the simulated crossing times ``crossings_s`` (s from the stimulus; a table time t is
    t - table_t0_s from it)."""
    t0 = getattr(driver.model, edge).table_t0_s
    longest = 0.0
    for w in waveforms_of(model, edge):
        rows = ~np.isnan(getattr(w, COL[corner]))
        t_rel = w.time_s[rows] - t0
        for tc in crossings_s:
            k = int(np.clip(np.searchsorted(t_rel, tc), 1, len(t_rel) - 1))
            longest = max(longest, float(t_rel[k] - t_rel[k - 1]))
    return longest


def crossing_time(t, v, level, rising):
    """First time the samples cross ``level`` (linear interpolation; the edge is monotone)."""
    s = (v - level) if rising else (level - v)
    k = int(np.argmax(s >= 0.0))
    assert k > 0
    return t[k - 1] + (t[k] - t[k - 1]) * (-s[k - 1]) / (s[k] - s[k - 1])


def simulated_ramp(model, corner, edge, h=1e-12, stop=4e-9, driver=None, **kw):
    """(dV/dt simulated into the [Ramp] load, the file's dV/dt, the file's 20-80 % time, the
    driver, the simulated (t20, t80) in s). ``driver``: the element to simulate (Task 3.3's production
    path gives its own); None: ``ibis_driver`` of ``model`` with ``kw``."""
    driver = driver if driver is not None else ibis_driver("U1", "pad", model, corner, [(0.0, edge)], **kw)
    r_load = model.ramp.r_load_ohm if model.ramp.r_load_ohm is not None else 50.0
    res = run([driver.subcircuit, ramp_load("RL", "pad", driver.model.buffer, edge, r_load)], h, stop)
    v = res.node_voltages_v["pad"]
    vi, vf = v[0], v[-1]
    rising = vf > vi
    t20 = crossing_time(res.times_s, v, vi + 0.2 * (vf - vi), rising)
    t80 = crossing_time(res.times_s, v, vi + 0.8 * (vf - vi), rising)
    rate = getattr(model.ramp.dv_dt_r if edge == "rising" else model.ramp.dv_dt_f, corner)
    return 0.6 * abs(vf - vi) / (t80 - t20), rate.dv_v / rate.dt_s, rate.dt_s, driver, (t20, t80)


@pytest.mark.parametrize("edge", it.EDGES)
@pytest.mark.parametrize("corner", it.CORNERS)
def test_gate_b_ramp_rate_into_the_ramp_load(drv, corner, edge, si_row):
    """Gate (b)(1): 20-80 % dV/dt simulated into the [Ramp] load against the file's [Ramp], within
    :func:`ramp_tolerance` (h = 1 ps, 4 ns run; the levels are the run's first and last samples)."""
    sim, file_rate, t2080, driver, crossings = simulated_ramp(drv, corner, edge)
    dt_sample = bracketing_step_s(drv, edge, corner, driver, crossings)
    assert dt_sample == pytest.approx(5e-12, rel=1e-6, abs=0.0)          # the synthetic tables are uniform
    tol = ramp_tolerance(dt_sample, t2080)
    err = abs(sim - file_rate) / file_rate
    print(f"\ngate (b)(1) {corner} {edge}: dV/dt {sim:.6e} vs [Ramp] {file_rate:.6e} V/s, "
          f"rel err {err:.2e}, tol {tol:.2e}, (dt/T)^2 {tol * tol:.2e}")
    si_row("0.4b-b-ramp", err, tol, case=f"{corner}, both edges")
    assert err <= tol


@pytest.mark.parametrize("edge", it.EDGES)
@pytest.mark.parametrize("corner", it.CORNERS)
def test_gate_b_ku_kd_match_the_truth(drv, corner, edge, si_row):
    """Gate (b)(2): the recovered Ku(t)/Kd(t) at the table times against Ku_true/Kd_true, within 2 %
    of full scale (1). The C_comp column is the section 9 pairing (largest with slow/weak), chosen
    by the driver itself."""
    model = driver_model(drv, corner)
    sw = model.rising if edge == "rising" else model.falling
    assert sw.method == "two_waveforms" and sw.waveforms_used == 2
    err = max(np.abs(sw.ku - TRUTH.ku(sw.times_s, edge, corner)).max(),
              np.abs(sw.kd - TRUTH.kd(sw.times_s, edge, corner)).max())
    print(f"\ngate (b)(2) {corner} {edge}: max |K - K_true| = {err:.3e}; 2x2 condition <= "
          f"{sw.condition_max:.3g}")
    si_row("0.4b-b-kukd", err, GATE_B_KUKD, case=f"{corner}, both edges")
    assert err <= GATE_B_KUKD


@pytest.mark.parametrize("corner", ["min", "max"])
def test_gate_b_catches_the_same_named_c_comp_column_and_says_what_misses_it(drv, corner, si_row):
    """Mutation: pairing the C_comp column of the corner's NAME (min column with the slow corner)
    instead of section 9's conservative pairing. Gate (b)(2) catches it (Ku/Kd off by more than
    2 %); gate (a) and gate (b)(1) do not (the wrong C_comp is used consistently, and the [Ramp]
    loads are waveform fixtures here)."""
    si_row("0.4b-can-fail", case="gate (b) with the same-named C_comp column")
    model = driver_model(drv, corner, c_comp_column=corner)
    worst = 0.0
    for edge in it.EDGES:
        sw = model.rising if edge == "rising" else model.falling
        worst = max(worst, np.abs(sw.ku - TRUTH.ku(sw.times_s, edge, corner)).max(),
                    np.abs(sw.kd - TRUTH.kd(sw.times_s, edge, corner)).max())
    assert worst > GATE_B_KUKD
    sim, file_rate, t2080, _, _ = simulated_ramp(drv, corner, "falling", c_comp_column=corner)
    assert abs(sim - file_rate) / file_rate <= ramp_tolerance(5e-12, t2080)


def test_gate_b_catches_swapped_ku_kd(drv, monkeypatch, si_row):
    """Mutation: the extraction returns Ku and Kd swapped (applied inside the driver, so the element
    the engine simulates carries it). Gate (b)(2) and gate (a) catch it."""
    si_row("0.4b-can-fail", case="gate (b) with Ku and Kd swapped")
    real = driver_module.extract_switching

    def swapped(model, buffer, edge):
        sw = real(model, buffer, edge)
        return dataclasses.replace(sw, ku=sw.kd, kd=sw.ku)

    monkeypatch.setattr(driver_module, "extract_switching", swapped)
    model = driver_model(drv, "typ")
    b2 = max(np.abs(model.rising.ku - TRUTH.ku(model.rising.times_s, "rising", "typ")).max(),
             np.abs(model.rising.kd - TRUTH.kd(model.rising.times_s, "rising", "typ")).max())
    a = gate_a_error(model.element("U1", "pad", [(0.0, "rising")]), drv.rising_waveforms[0], "typ", 1e-12)
    print(f"\nswapped Ku/Kd: gate (b)(2) {b2:.3g}, gate (a) {a:.3g}")
    assert b2 > GATE_B_KUKD and a > GATE_A_SWING


def with_ramp_rate(model, edge, corner, factor):
    """The model with the [Ramp] dV/dt of one edge and corner multiplied by ``factor`` (its dV)."""
    key = "dv_dt_r" if edge == "rising" else "dv_dt_f"
    corners = getattr(model.ramp, key)
    rate = getattr(corners, corner)
    corners = dataclasses.replace(corners, **{corner: dataclasses.replace(rate, dv_v=rate.dv_v * factor)})
    return dataclasses.replace(model, ramp=dataclasses.replace(model.ramp, **{key: corners}))


@pytest.mark.parametrize("edge", it.EDGES)
@pytest.mark.parametrize("corner", it.CORNERS)
def test_file_ramp_consistent_with_its_own_waveform(drv, corner, edge):
    """Gate (c)'s file check, on the synthetic file: its [Ramp] agrees with its own waveform into the
    [Ramp] load (from the tables alone, ``ramp_consistency``) far inside the tolerance, and the
    driver says so in its assumptions, with no inconsistency warning."""
    model = driver_model(drv, corner)
    check = getattr(model, edge).ramp_check
    assert check is not None and check.consistent
    assert check.waveform == (1 if edge == "rising" else 2)   # 50 ohm to 0 V / to the corner's Vcc
    w = waveforms_of(drv, edge)[check.waveform - 1]
    assert check.table_rate_v_per_s == pytest.approx(table_ramp_rate(w, corner), rel=1e-12,
                                                     abs=0.0)  # own reading
    rate = getattr(drv.ramp.dv_dt_r if edge == "rising" else drv.ramp.dv_dt_f, corner)
    assert check.tolerance == pytest.approx(ramp_tolerance(5e-12, rate.dt_s), rel=1e-12,
                                            abs=0.0)  # uniform 5 ps rows
    print(f"\n[Ramp] vs table {corner} {edge}: relative difference {check.relative_difference:.2e}, "
          f"tolerance {check.tolerance:.2e}")
    assert check.relative_difference <= 0.1 * check.tolerance
    assert any("[Ramp] consistent" in a for a in model.assumptions)
    assert not any("inconsistent" in w for w in model.warnings)


@pytest.mark.parametrize("edge", it.EDGES)
def test_file_ramp_inconsistent_with_its_own_waveform_is_flagged(drv, edge):
    """A synthetic file whose [Ramp] (typ, one edge) is deliberately inconsistent with its own
    waveform into the [Ramp] load: the [Ramp] rate scaled to put the difference at twice the
    tolerance is flagged, a warning on the driver model and on the element says so, and the model
    still passes gate (a) (the driver follows the waveforms, which did not change); scaled to half the
    tolerance it is not flagged, so the boundary is the derived tolerance itself. The other edge is
    untouched and stays consistent."""
    base = getattr(driver_model(drv, "typ"), edge).ramp_check
    other = "falling" if edge == "rising" else "rising"
    for k, flagged in ((2.0, True), (0.5, False)):
        bad = with_ramp_rate(drv, edge, "typ", 1.0 + k * base.tolerance)
        model = driver_model(bad, "typ")
        check = getattr(model, edge).ramp_check
        assert check.consistent is not flagged
        assert getattr(model, other).ramp_check.consistent
        inconsistent = [w for w in model.warnings if "the file is inconsistent" in w]
        assert len(inconsistent) == int(flagged)
        if flagged:
            assert f"{edge} edge" in inconsistent[0] and "[Ramp]" in inconsistent[0]
            driver = model.element("U1", "pad", [(0.0, edge)])
            assert any("the file is inconsistent" in w for w in driver.subcircuit.warnings)
            for w in waveforms_of(bad, edge):
                assert gate_a_error(driver, w, "typ", 1e-12) <= GATE_A_SWING


@pytest.mark.parametrize("corner", it.CORNERS)
def test_static_pad_current_counts_each_clamp_once(drv, corner):
    """The IBIS rule (8.0 section 6.1, [Pulldown]... "Other Notes"): [Pullup]/[Pulldown] are the
    enabled buffer minus the 3-stated one, the clamps are always present, so the pad current is
    Ku*I_pu(Vcc - V) + Kd*I_pd(V) + I_pc(Vcc - V) + I_gc(V) with each clamp counted once. The expected
    value composes the truth's printed tables (``iv_table``, not the parser's) by that rule, inside and
    outside the rails (where the clamps conduct), driving low and high: the check that catches a clamp
    left out, counted twice or subtracted again, a sign or a reference wrong. This file's waveforms keep
    the pad between the rails, where the clamps carry picoamperes, so gates (a)/(b) cannot see it.

    Why the printed tables and not the closed form: between the table points the driver interpolates
    linearly (the engine's table conductance does), and the printed pull-down's 0.5 V spacing below
    -0.5 V alone puts the interpolation 2.6e-3 of the largest current away from the closed form at
    -1.2 V; that is the file's sampling, not the composition this test is about. Beyond a table's span
    the driver extrapolates the end segment; every argument here is inside its table's span except the
    clamps' far ends, whose end segments are flat (asserted), so ``np.interp``'s hold is the same."""
    buf = resolve_buffer(drv, corner)
    vcc = it.VCC_V[corner]
    tables = {k: TRUTH.iv_table(k, corner) for k in it.IV_KINDS}
    for k in ("gnd clamp", "power clamp"):
        vt, cur = tables[k]
        assert cur[-1] == cur[-2] and cur[0] != cur[1]       # flat high end: hold = extrapolation there

    def table(kind, x):
        vt, cur = tables[kind]
        assert kind in ("gnd clamp", "power clamp") or (x.min() >= vt[0] and x.max() <= vt[-1])
        return np.interp(x, vt, cur)

    v = np.array([-1.2, -0.8, -0.3, 0.0, 0.7, 1.65, vcc - 0.4, vcc, vcc + 0.3, vcc + 0.8, vcc + 1.2])
    assert (v >= -3.5).all() and (vcc - v >= -3.5).all()    # the clamps' low ends are not extrapolated
    for ku, kd in ((0.0, 1.0), (1.0, 0.0), (0.0, 0.0), (0.3, 0.6)):
        got = buf.pad_current_a(v, ku, kd)
        want = (ku * table("pullup", vcc - v) + kd * table("pulldown", v) + table("power clamp", vcc - v)
                + table("gnd clamp", v))
        scale = np.abs(want).max()
        assert np.abs(got - want).max() <= 1e-9 * scale, (ku, kd)
    clamps_only = buf.pad_current_a(np.array([-1.2, vcc + 1.2]), 0.0, 0.0)
    assert abs(clamps_only[0]) > 0.05 and abs(clamps_only[1]) > 0.05     # the clamps are in


def printed_pad_current_a(corner, v, ku, kd):
    """Ku*I_pu(Vcc - V) + Kd*I_pd(V) + I_pc(Vcc - V) + I_gc(V) from the truth's printed tables
    (``iv_table``; ``np.interp``: the clamps' far ends are flat, see the static test)."""
    vcc = it.VCC_V[corner]

    def table(kind, x):
        return np.interp(x, *TRUTH.iv_table(kind, corner))

    return (ku * table("pullup", vcc - v) + kd * table("pulldown", v) + table("power clamp", vcc - v)
            + table("gnd clamp", v))


@pytest.mark.parametrize("corner", it.CORNERS)
def test_element_dc_pad_current_counts_each_clamp_once(drv, corner):
    """The same rule on the ELEMENT the engine simulates (the subcircuit, not the buffer's own
    formula): an ideal source at the pad, the engine's operating point at t = 0, the current into the
    pin. Driving low (before a rising edge), driving high (before a falling edge) and the receiver;
    catches a clamp left out or doubled, a pull-up or clamp with the wrong sign or reference in the
    elements themselves."""
    vcc = it.VCC_V[corner]
    v_pts = (-1.2, -0.3, 0.7, 1.65, vcc + 0.3, vcc + 1.2)
    cases = []
    for edge in it.EDGES:
        d = ibis_driver("U1", "pad", drv, corner, [(1e-6, edge)])
        sw = getattr(d.model, edge)
        cases.append((d.subcircuit, float(sw.ku[0]), float(sw.kd[0])))
    cases.append((ibis_receiver("U1", "pad", drv, corner).subcircuit, 0.0, 0.0))
    for sub, ku, kd in cases:
        got, want = [], []
        for v in v_pts:
            circuit = assemble(["pad"], [sub, VoltageSource("Vp", "pad", "0", v)], ["pad"])
            res = tr.simulate(circuit, 1e-12, 2e-12)
            got.append(-res.source_currents_a["Vp"][0])     # SPICE sign: into + through the source
            want.append(printed_pad_current_a(corner, v, ku, kd))
        got, want = np.array(got), np.array(want)
        assert np.abs(got - want).max() <= 1e-6 * np.abs(want).max(), (sub.kind, ku, kd)


#: Fixtures that drive the pad past both rails, so the clamps carry a material share of the current
#: (5.9 % to 35 % of the largest fixture current). With -2.0 V / 5.5 V instead the share is 20-54 %
#: and the worst |K - K_true| 1.8e-2 (the steeper clamp region between the 5 ps samples): reported.
OUT_OF_RAIL_FIXTURES = ((50.0, -1.5), (50.0, 5.0))


def truth_tables_waveform(edge, corner, r_ohm, v_fix_v, t_s, h_s=0.5e-12):
    """The pad voltage at ``t_s`` into R to V_fix, simulated by the engine from the TRUTH's printed
    I-V tables (``iv_table``, the IBIS rule: Ku_true*I_pu + Kd_true*I_pd + I_pc + I_gc, each clamp
    once) and C_comp, with k(t) = Ku_true/Kd_true sampled every h: independent of driver.py, and
    consistent with the tables a driver reads (no closed-form-versus-table sampling error)."""
    vcc = it.VCC_V[corner]
    tk = np.arange(0.0, t_s[-1] + h_s, h_s)
    tab = {k: TRUTH.iv_table(k, corner) for k in it.IV_KINDS}

    def tc(name, a, b, kind, sign, k=None):
        return TableConductance(name, a, b, tuple(tab[kind][0]), tuple(sign * tab[kind][1]), k=k)

    items = [VoltageSource("Vcc", "vcc", "0", vcc), VoltageSource("Vf", "vf", "0", v_fix_v),
             Resistor("Rf", "pad", "vf", r_ohm), Capacitor("Cc", "pad", "0", TRUTH.c_comp_f(corner)),
             tc("pu", "vcc", "pad", "pullup", -1.0, Pwl(tuple(tk), tuple(TRUTH.ku(tk, edge, corner)))),
             tc("pd", "pad", "0", "pulldown", 1.0, Pwl(tuple(tk), tuple(TRUTH.kd(tk, edge, corner)))),
             tc("pc", "vcc", "pad", "power clamp", -1.0), tc("gc", "pad", "0", "gnd clamp", 1.0)]
    res = tr.simulate(assemble(["pad", "vcc", "vf"], items, ["pad"]), h_s, float(t_s[-1]))
    return np.interp(t_s, res.times_s, res.node_voltages_v["pad"])


@pytest.fixture(scope="module")
def out_of_rail(drv):
    """DRV12 with its waveforms replaced by two per edge into :data:`OUT_OF_RAIL_FIXTURES`."""
    tables = {}
    for edge in it.EDGES:
        t = waveforms_of(drv, edge)[0].time_s
        tables[edge] = []
        for r, v_fix in OUT_OF_RAIL_FIXTURES:
            v = {c: truth_tables_waveform(edge, c, r, v_fix, t) for c in it.CORNERS}
            tables[edge].append(Waveform(edge, t, v["typ"], v["min"], v["max"], r_fixture_ohm=r,
                                         v_fixture_v=v_fix))
    return dataclasses.replace(drv, rising_waveforms=tables["rising"], falling_waveforms=tables["falling"])


@pytest.mark.parametrize("corner", it.CORNERS)
def test_clamps_subtracted_in_the_extraction_when_they_conduct(out_of_rail, corner):
    """The clamp currents leave the KCL of the extraction (tables minus clamps, IBIS 8.0 section 6.1)
    when they matter: two waveforms per edge into fixtures past both rails (the clamps carry at least
    5 % of the largest fixture current), Ku/Kd recovered within gate (b)(2)'s 2 % of Ku_true/Kd_true.
    The synthetic file's own waveforms stay between the rails, where the clamps carry picoamperes, so
    a missing subtraction is invisible there (the report's mutation matrix)."""
    model = driver_model(out_of_rail, corner)
    for edge in it.EDGES:
        sw = getattr(model, edge)
        share = 0.0
        for w in waveforms_of(out_of_rail, edge):
            v = getattr(w, COL[corner])
            cur = model.buffer.table_currents_a(v)
            fixture_a = (w.v_fixture_v - v) / w.r_fixture_ohm
            share = max(share, np.abs(cur["power_clamp"] + cur["gnd_clamp"]).max() / np.abs(fixture_a).max())
        err = max(np.abs(sw.ku - TRUTH.ku(sw.times_s, edge, corner)).max(),
                  np.abs(sw.kd - TRUTH.kd(sw.times_s, edge, corner)).max())
        print(f"\nclamps conducting {corner} {edge}: clamp share {share:.3f}, max |K - K_true| = {err:.3e}")
        assert share >= 0.05
        assert err <= GATE_B_KUKD


# --------------------------------------------------------------------------------------- gate (c)

def test_gate_c_private_lvcmos33_models():
    """Every LVCMOS33 model (name contains LVCMOS33, any case) of the user's vendor files passes gate
    (a) at every corner and waveform and gate (b)(1) at every corner and edge (no truth Ku/Kd exists
    for them), or is counted "file inconsistent" (plan amendment 2026-12-02): at some corner and edge
    the file's own waveform into the [Ramp] load disagrees with its [Ramp] beyond the tolerance, from
    the tables alone, no simulation, by this test's own reading (:func:`own_ramp_reading`) AND the
    driver's (``ramp_consistency``; a disagreement between the two is a failure); such a model must
    still pass (a) everywhere and (b)(1) wherever its file is consistent, and its driver must carry the
    warning. Anything else is a failure. Confidential: only the counts pass / file inconsistent / fail
    (and the partial counts) are printed or asserted; any exception is counted as a failure without
    its message (it could quote the file)."""
    if not os.environ.get("COPPERNICUS_PRIVATE_IBIS"):
        pytest.skip("COPPERNICUS_PRIVATE_IBIS is not set")
    counts = _private_counts(os.environ["COPPERNICUS_PRIVATE_IBIS"])     # counts only in this frame
    print(f"\ngate (c): {counts['models']} LVCMOS33 models: {counts['pass']} pass, "
          f"{counts['file_inconsistent']} file inconsistent, {counts['fail']} fail; gate (a) "
          f"{counts['a_pass']} passed, {counts['a_fail']} failed; gate (b)(1) {counts['b_pass']} passed, "
          f"{counts['b_fail']} failed, {counts['b_file_inconsistent']} not judged (the file disagrees with "
          f"itself there, by the test's own reading and the driver's), {counts['b_disagree']} where the two "
          f"readings disagree (failures); {counts['errors']} errors; {counts['reduced']} reduced-accuracy "
          f"drivers; {counts['unsupported']} LVCMOS33 models the parser lists unsupported (counted as "
          "failures)")
    assert counts["models"] > 0
    assert counts["fail"] == 0


def _private_counts(folder: str) -> dict:
    """Gate (c) over the folder: the counts dict only leaves (file paths and model names stay in this
    frame, which has returned before the test asserts, so ``pytest -l`` cannot print them)."""
    counts = {"models": 0, "pass": 0, "file_inconsistent": 0, "fail": 0, "a_pass": 0, "a_fail": 0,
              "b_pass": 0, "b_fail": 0, "b_file_inconsistent": 0, "b_disagree": 0, "errors": 0, "reduced": 0,
              "unsupported": 0}
    for path in sorted(Path(folder).rglob("*")):
        if path.suffix.lower() != ".ibs":
            continue
        try:
            index = index_ibis_file(path)
            refs = [(n, ref) for n, ref in index.models.items() if "LVCMOS33" in n.upper()]
            names = [n for n, ref in refs if not ref.unsupported_reasons]
            counts["unsupported"] += len(refs) - len(names)
            counts["fail"] += len(refs) - len(names)
        except Exception:                                           # noqa: BLE001 (confidential)
            counts["errors"] += 1
            counts["fail"] += 1
            continue
        for name in names:
            counts["models"] += 1
            try:
                verdict = _private_model_gates(index.parse_model(name), counts)
            except Exception:                                       # noqa: BLE001 (confidential)
                counts["errors"] += 1
                verdict = "fail"
            counts[verdict] += 1
    return counts


def own_ramp_reading(model, edge, corner, power_v):
    """Gate (c)'s file check read by the test itself (review I2: the driver's ``ramp_check`` must not
    decide alone which edges skip (b)(1)): the first table of ``edge`` into the [Ramp] load (R_load,
    default 50 ohm, to 0 V rising / to ``power_v`` falling; no C/L fixture, no *_dut), its 20-80 % rate
    by :func:`table_ramp_rate`, the tolerance :func:`ramp_tolerance` with dt the longest row interval
    holding that table's 20 % or 80 % crossing over the edge's tables with data at ``corner`` (this
    test's own row search) and T the [Ramp]'s 20-80 % time. (relative difference, tolerance), or None
    when the corner's [Ramp] entry is NA or no table has that fixture."""
    rate = getattr(model.ramp.dv_dt_r if edge == "rising" else model.ramp.dv_dt_f, corner)
    if rate is None:
        return None
    r_load = 50.0 if model.ramp.r_load_ohm is None else model.ramp.r_load_ohm
    v_load = 0.0 if edge == "rising" else power_v
    for w in waveforms_of(model, edge):
        if (w.c_fixture_f or w.l_fixture_h or w.r_dut_ohm or w.l_dut_h or w.c_dut_f
                or not math.isclose(w.r_fixture_ohm, r_load, rel_tol=1e-9)
                or not math.isclose(v_fixture_for(w, corner), v_load, abs_tol=1e-9)
                or np.count_nonzero(~np.isnan(getattr(w, COL[corner]))) < 2):
            continue
        v = getattr(w, COL[corner])
        rows = ~np.isnan(v)
        t, v = w.time_s[rows], v[rows]
        up = v[-1] > v[0]
        crossings = [crossing_time(t, v, v[0] + f * (v[-1] - v[0]), up) for f in (0.2, 0.8)]
        dt = 0.0
        for other in waveforms_of(model, edge):
            to = other.time_s[~np.isnan(getattr(other, COL[corner]))]
            for tc in crossings:
                k = int(np.clip(np.searchsorted(to, tc), 1, len(to) - 1))
                dt = max(dt, float(to[k] - to[k - 1]))
        file_rate = rate.dv_v / rate.dt_s
        return abs(table_ramp_rate(w, corner) - file_rate) / file_rate, ramp_tolerance(dt, rate.dt_s)
    return None


def _private_model_gates(model, counts, driver_of=None) -> str:
    """"pass", "file_inconsistent" or "fail" for one model (counts updated; nothing else leaves).
    ``driver_of(corner, edge)``: the driver element under test (Task 3.3: the production path's); None:
    ``ibis_driver`` of ``model``."""
    a_ok, b_ok, inconsistent = True, True, False
    for corner in it.CORNERS:
        for edge in it.EDGES:
            driver = (ibis_driver("U1", "pad", model, corner, [(0.0, edge)]) if driver_of is None
                      else driver_of(corner, edge))
            counts["reduced"] += driver.reduced_accuracy
            for w in waveforms_of(model, edge):
                if np.isnan(getattr(w, COL[corner])).all():
                    continue
                ok = gate_a_error(driver, w, corner, float(np.diff(w.time_s).min()) / 5.0) <= GATE_A_SWING
                counts["a_pass" if ok else "a_fail"] += 1
                a_ok &= ok
            if model.ramp is None or not waveforms_of(model, edge):
                continue                                     # no [Ramp], or the [Ramp] is the data
            check = getattr(driver.model, edge).ramp_check
            own = own_ramp_reading(model, edge, corner, driver.model.buffer.power_v)
            own_bad = own is not None and own[0] > own[1]
            driver_bad = check is not None and not check.consistent
            if (own is None) != (check is None) or own_bad != driver_bad:
                counts["b_disagree"] += 1                    # the driver's verdict is not the test's
                b_ok = False
                continue
            if own_bad:
                inconsistent = True
                counts["b_file_inconsistent"] += 1
                warned = any("the file is inconsistent" in x for x in driver.subcircuit.warnings)
                b_ok &= warned                               # the user must be told
                continue
            h = min(float(np.diff(w.time_s).min()) for w in waveforms_of(model, edge)) / 5.0
            stop = max(float(w.time_s[-1]) for w in waveforms_of(model, edge)) * 1.3
            sim, file_rate, t2080, drv_b, crossings = simulated_ramp(
                model, corner, edge, h=h, stop=stop, driver=None if driver_of is None else driver)
            tol = ramp_tolerance(bracketing_step_s(model, edge, corner, drv_b, crossings), t2080)
            ok = abs(sim - file_rate) / file_rate <= tol
            counts["b_pass" if ok else "b_fail"] += 1
            b_ok &= ok
    if not (a_ok and b_ok):
        return "fail"
    return "file_inconsistent" if inconsistent else "pass"


def test_gate_c_private_lvcmos33_models_through_the_production_path():
    """Task 3.3 gate 4: every LVCMOS33 model of the user's vendor files passes the 0.4b PoC gates
    (a) and (b)(1) (or is "file inconsistent", as gate (c) rules) with the driver the IBIS production
    path builds: the file's bytes indexed in memory, as the service parses the bytes the library
    verified (the files are never imported into a library or copied), the model's pad assembled from
    its component by the service's seam ``_ibis_end`` (Task 3.2's assembly, then ``driver_model``) at
    each corner. The pad: a [Pin] row naming the model (directly or through a [Model Selector]), else
    the component's first buffer row, the model named as the project's buffer. Confidential: counts
    only; an exception (or an assembly that blocks) is a failure without its message."""
    if not os.environ.get("COPPERNICUS_PRIVATE_IBIS"):
        pytest.skip("COPPERNICUS_PRIVATE_IBIS is not set")
    counts = _private_production_counts(os.environ["COPPERNICUS_PRIVATE_IBIS"])   # counts only here
    print(f"\nproduction path: {counts['models']} LVCMOS33 models: {counts['pass']} pass, "
          f"{counts['file_inconsistent']} file inconsistent, {counts['fail']} fail; gate (a) "
          f"{counts['a_pass']} passed, {counts['a_fail']} failed; gate (b)(1) {counts['b_pass']} passed, "
          f"{counts['b_fail']} failed, {counts['b_file_inconsistent']} not judged (file inconsistent), "
          f"{counts['b_disagree']} where the two readings disagree (failures); {counts['blocked']} blocked "
          f"by the assembly; {counts['errors']} errors; {counts['reduced']} reduced-accuracy drivers; "
          f"{counts['unsupported']} unsupported (failures)")
    assert counts["models"] > 0
    assert counts["fail"] == 0


def _production_pad(index, name: str):
    """(component, pad) whose [Pin] row names model ``name`` (directly or through a selector), else the
    first component's first buffer row; None when the file has none."""
    from coppernicus.engine.si.ibis.assembly import NOT_BUFFERS
    sels = {s: [e.model_name for e in sel.entries] for s, sel in index.model_selectors.items()}
    for comp in index.components:
        for row in comp.pins:
            if row.model_name == name or name in sels.get(row.model_name, ()):
                return comp.name, row.pin_name
    for comp in index.components:
        for row in comp.pins:
            if row.model_name.upper() not in NOT_BUFFERS:
                return comp.name, row.pin_name
    return None


def _private_production_counts(folder: str) -> dict:
    """The production-path gate over the folder: as :func:`_private_counts` (names and paths stay in
    this frame), each model's driver from ``service.si._ibis_end``."""
    import types

    from coppernicus.engine.si.ibis import index_ibis_text
    from coppernicus.engine.si.ibis.assembly import AssemblyCache
    from coppernicus.service import si as service
    counts = {"models": 0, "pass": 0, "file_inconsistent": 0, "fail": 0, "a_pass": 0, "a_fail": 0,
              "b_pass": 0, "b_fail": 0, "b_file_inconsistent": 0, "b_disagree": 0, "errors": 0, "reduced": 0,
              "unsupported": 0, "blocked": 0}
    for path in sorted(Path(folder).rglob("*")):
        if path.suffix.lower() != ".ibs":
            continue
        try:
            index = index_ibis_text(path.read_bytes(), path.name)      # in memory, never stored
            refs = [(n, ref) for n, ref in index.models.items() if "LVCMOS33" in n.upper()]
            names = [n for n, ref in refs if not ref.unsupported_reasons]
            counts["unsupported"] += len(refs) - len(names)
            counts["fail"] += len(refs) - len(names)
        except Exception:                                           # noqa: BLE001 (confidential)
            counts["errors"] += 1
            counts["fail"] += 1
            continue
        for name in names:
            counts["models"] += 1
            try:
                comp, pad = _production_pad(index, name)
                entry = types.SimpleNamespace(component=comp, package_model="")   # the si.models entry's
                files = service._IbisFiles("private", entry, index, (), AssemblyCache())
                ends = {c: service._ibis_end(files, f"U1.{pad}", name, c, role="driver") for c in it.CORNERS}
            except service._IbisProblem:
                counts["blocked"] += 1
                counts["fail"] += 1
                continue
            except Exception:                                       # noqa: BLE001 (confidential)
                counts["errors"] += 1
                counts["fail"] += 1
                continue
            try:
                verdict = _private_model_gates(
                    ends["typ"].assembled.model, counts,
                    driver_of=lambda c, e, ends=ends: ends[c].driver.element("U1", "pad", [(0.0, e)]))
            except Exception:                                       # noqa: BLE001 (confidential)
                counts["errors"] += 1
                verdict = "fail"
            counts[verdict] += 1
    return counts


# --------------------------------------------------------------------------------------- gate (d)
#
# The criterion, derived (coordinator ruling: no floor chosen after measuring). What alternates was
# measured first (task report, "Gate (d)"): with the Ku/Kd extracted from the file, the step-to-step
# change of the C_comp current flips sign in runs of up to 12 steps, at a voltage effect below 5e-4
# of the swing. In the same circuit (tables, C_comp, load, step, BE steps) driven by the truth's
# smooth Ku_true/Kd_true, no run is longer than one flip, even at 1e-4 of the solver's resolution.
# Smoothing the I-V tables (PCHIP, 10 and 100 points per segment) or adding to the Ku/Kd grid the
# times at which V(t) crosses an I-V table point does not remove them. So they are neither the
# trapezoidal rule's ringing nor the kinks of the I-V tables (the hypothesis, not confirmed): they
# are in the forcing, which the engine samples at a step not commensurate with its pattern. Where in
# the forcing: in the [Ramp]-only path, the linear interpolation between its Ku/Kd points (the runs
# vanish with 20000 points instead of RAMP_POINTS); in the waveform path, the extracted values
# themselves (the truth's Ku/Kd sampled on the extraction's own grid give no run longer than one
# flip), i.e. the interpolation of the tabulated rows the extraction starts from. The gate therefore
# checks the integrator and the extracted driver apart:
#
# 1. h vs h/2: the waveforms differ by <= GATE_D_SWING of the swing (unchanged);
# 2. the integrator: the gate's circuit driven by the truth's Ku/Kd (composed by the driver's own
#    DriverModel.switching) has no run of more than MAX_FLIP_RUN consecutive flips after the BE
#    steps, a flip counted only above the solver's current resolution (current_resolution_a); the
#    cut-edge case carries the jump and its BE steps at every corner (asserted), the [Ramp]-only
#    case at min only (with the truth's Ku/Kd its first edge settles before the second at typ/max);
# 3. the extracted driver: every burst of flips (same resolution) has a voltage effect a*h/C_comp
#    <= GATE_D_SWING of the swing (the h vs h/2 criterion), a its alternating amplitude.

#: Sustained alternation: more than this many consecutive flips (the coordinator ruling's bound). An
#: isolated disturbance (one sample off its neighbours, or a step and one overshoot back) flips the
#: sign of the step-to-step change at most twice in a row; the trapezoidal rule's own response to a
#: mode with h/tau > 2 is multiplied by (2 - h/tau)/(2 + h/tau) < 0 at every step, so it flips at every
#: step for as long as it stays above the resolution.
MAX_FLIP_RUN = 4
#: Sampling step of the truth's Ku/Kd in check 2 (s): their PWL interpolation error ~ k''*dt^2/8 is
#: then below 1e-7 of full scale (smooth_step's k'' <= 6/duration^2, durations >= 0.1 ns).
TRUTH_K_STEP_S = 0.05e-12


def current_resolution_a(c_f: float, h_s: float) -> float:
    """The smallest step-to-step change of the C_comp current the solver resolves (A). The
    trapezoidal companion carries i_n = (2C/h)(v_n - v_(n-1)) - i_(n-1); the solver fixes each node
    voltage within its Newton update tolerance (transient.NEWTON_UPDATE_TOL_V), so two voltages each
    off by it move i_n by up to (2C/h)*2*tol. A change smaller than that has no meaningful sign. From
    the engine's constants and the step only, nothing measured."""
    return (2.0 * c_f / h_s) * 2.0 * tr.NEWTON_UPDATE_TOL_V


def flip_bursts(i: np.ndarray, keep: np.ndarray, resolution_a: float) -> list:
    """Bursts of step-to-step sign flips of a sampled current, within each contiguous run of the
    kept samples (``keep``; never across a removed stretch, whose ends would fake one), as
    (consecutive flips, largest alternating amplitude in A). A flip at sample n: d[n-1] = i[n] -
    i[n-1] and d[n] = i[n+1] - i[n] have opposite signs and both exceed ``resolution_a``; the
    alternating amplitude there is |d[n] - d[n-1]|/4 (a*(-1)^n has the second difference 4a)."""
    out = []
    kept = np.flatnonzero(keep)
    for seg in np.split(kept, np.flatnonzero(np.diff(kept) > 1) + 1):
        if len(seg) < 3:
            continue
        d = np.diff(i[seg])
        flip = (d[:-1] * d[1:] < 0) & (np.abs(d[:-1]) > resolution_a) & (np.abs(d[1:]) > resolution_a)
        amp = np.abs(np.diff(d)) / 4.0
        n, a = 0, 0.0
        for k, f in enumerate(flip):
            if f:
                n, a = n + 1, max(a, float(amp[k]))
            elif n:
                out.append((n, a))
                n, a = 0, 0.0
        if n:
            out.append((n, a))
    return out


def truth_switching(name: str, buffer, edges):
    """Ku_true/Kd_true of a stimulus, composed by the driver's own DriverModel.switching (the same
    edge timing, holding and cutting as the extracted ones), sampled every TRUTH_K_STEP_S."""
    truth = it.MODELS[name]
    t = np.arange(0.0, 4e-9, TRUTH_K_STEP_S)
    corner = buffer.corner
    per_edge = {e: EdgeSwitching(e, t, np.asarray(truth.ku(t, e, corner)), np.asarray(truth.kd(t, e, corner)),
                                 "truth", 0, None, truth.switching_end_s(e, corner), None)
                for e in it.EDGES}
    return DriverModel(buffer, per_edge["rising"], per_edge["falling"]).switching(edges)


def gate_d_run(model, corner, edges, h, stop, switching=None):
    """The driver into its rising-edge [Ramp] load (R_load to 0 V), C_comp's reference behind a 0 V
    source (an ammeter, test only: the C_comp current is that source's current); ``switching``
    (a SwitchingWaveforms) replaces the pull-up's and pull-down's k(t) when given."""
    driver = ibis_driver("U1", "pad", model, corner, edges)
    elements = []
    for e in driver.subcircuit.elements:
        if e.name == "U1.c_comp":
            assert e.b == "0"
            e = dataclasses.replace(e, b="meter")
        if switching is not None and e.name in ("U1.pullup", "U1.pulldown"):
            e = dataclasses.replace(e, k=switching.ku if e.name == "U1.pullup" else switching.kd)
        elements.append(e)
    sub = dataclasses.replace(driver.subcircuit, nodes=driver.subcircuit.nodes + ("meter",),
                              elements=tuple(elements) + (VoltageSource("Vmeter", "meter", "0", 0.0),))
    r_load = model.ramp.r_load_ohm if model.ramp.r_load_ohm is not None else 50.0
    res = run([sub, ramp_load("RL", "pad", driver.model.buffer, "rising", r_load)], h, stop)
    return res, res.node_voltages_v["pad"], -res.source_currents_a["Vmeter"], driver


def after_be(res, h):
    """Mask of the recorded samples outside the backward-Euler damping after each jump (a jump's
    BE sub-steps span at most the two grid intervals after it)."""
    keep = np.ones(res.times_s.shape, dtype=bool)
    for tj in res.jumps_s:
        keep &= ~((res.times_s >= tj - 1e-9 * h) & (res.times_s <= tj + 2.0 * h * (1 + 1e-9)))
    return keep


def a3_step(model, corner):
    """Spec A3's start step min(t_r/20, tau_min/2): t_r the [Ramp] 20-80 % time (the faster edge),
    tau_min from the linear reactive elements only (coordinator ruling), here C_comp with R_load."""
    t_r = min(getattr(model.ramp.dv_dt_r, corner).dt_s, getattr(model.ramp.dv_dt_f, corner).dt_s)
    c = resolve_buffer(model, corner).c_comp.total_f
    r_load = model.ramp.r_load_ohm if model.ramp.r_load_ohm is not None else 50.0
    return min(t_r / 20.0, c * r_load / 2.0)


GATE_D_CASES = {
    # DRV12: a rising edge cut by a falling one before it settles (a Ku/Kd value jump, so BE steps)
    "two_waveforms_cut_edge": (it.MODEL_WAVEFORMS, ((0.1e-9, "rising"), (0.8e-9, "falling"))),
    # DRV8 ([Ramp] only): k(t) jumps at the ramp's corners
    "ramp_only": (it.MODEL_RAMP_ONLY, ((0.1e-9, "rising"), (2.6e-9, "falling"))),
}


def gate_d_measures(model, name, corner, edges, h, n):
    """The three checks' numbers at step h (and h/2): (|v_h - v_h/2| / swing, longest run with the
    truth's Ku/Kd, longest run and largest burst voltage effect / swing with the extracted ones, the run at h,
    (jumps, BE intervals) of the truth-driven runs at h and h/2)."""
    res_h, v_h, i_h, driver = gate_d_run(model, corner, edges, h, n * h)
    res_2, v_2, i_2, _ = gate_d_run(model, corner, edges, h / 2.0, n * h)
    swing = v_h.max() - v_h.min()
    diff = float(np.abs(v_2[::2] - v_h).max() / swing)
    c = driver.model.buffer.c_comp.total_f
    sw_true = truth_switching(name, driver.model.buffer, edges)
    truth_run, run, effect, truth_be = 0, 0, 0.0, []
    for res, i, step in ((res_h, i_h, h), (res_2, i_2, h / 2.0)):
        res_t, _, i_t, _ = gate_d_run(model, corner, edges, step, n * h, switching=sw_true)
        truth_be.append((len(res_t.jumps_s), res_t.be_intervals))
        truth_run = max([truth_run] + [k for k, _ in flip_bursts(i_t, after_be(res_t, step),
                                                                  current_resolution_a(c, step))])
        bursts = flip_bursts(i, after_be(res, step), current_resolution_a(c, step))
        run = max([run] + [k for k, _ in bursts])
        effect = max([effect] + [a * step / c / swing for _, a in bursts])
    return diff, truth_run, run, effect, res_h, truth_be


@pytest.mark.parametrize("corner", it.CORNERS)
@pytest.mark.parametrize("case", sorted(GATE_D_CASES))
def test_gate_d_c_comp_under_trapezoidal_integration(index, case, corner, si_row):
    """Gate (d) at spec A3's start step h (:func:`a3_step`) and h/2 (stop a multiple of h, so the
    h/2 run holds every h sample), the three checks of the section comment: (1) |v_h - v_h/2| <= 1 %
    of the swing at every common sample; (2) with the truth's Ku/Kd, no run of more than
    MAX_FLIP_RUN flips of the C_comp current after the BE steps; (3) with the extracted Ku/Kd, every
    burst's voltage effect a*h/C_comp <= 1 % of the swing (its longest run is printed: the forcing's,
    not the integrator's). There are jumps in the run, so BE steps were taken."""
    name, edges = GATE_D_CASES[case]
    model = index.parse_model(name)
    h = a3_step(model, corner)
    n = int(math.ceil(5e-9 / h))
    diff, truth_run, run, effect, res_h, truth_be = gate_d_measures(model, name, corner, edges, h, n)
    print(f"\ngate (d) {case} {corner}: h = {h:.4g} s, |v_h - v_h/2| = {diff:.3e} of swing; truth Ku/Kd: "
          f"longest run {truth_run} flips, (jumps, BE intervals) at h, h/2 {truth_be}; extracted Ku/Kd: "
          f"longest run {run}, largest burst effect {effect:.2e} of swing; jumps {len(res_h.jumps_s)}")
    assert len(res_h.jumps_s) > 0 and res_h.be_intervals > 0
    if case == "two_waveforms_cut_edge" or corner == "min":
        assert all(jumps > 0 and be > 0 for jumps, be in truth_be)
    si_row("0.4b-d-h-half", diff, GATE_D_SWING, case=f"{case}, every corner")
    assert diff <= GATE_D_SWING
    si_row("0.4b-d-flips", truth_run, MAX_FLIP_RUN, case=f"{case}, every corner")
    assert truth_run <= MAX_FLIP_RUN
    si_row("0.4b-d-burst", effect, GATE_D_SWING, case=f"{case}, every corner")
    assert effect <= GATE_D_SWING


def test_gate_d_detects_trapezoidal_ringing(index, si_row):
    """Mutation: the cut-edge run at h = 3*C_comp*R_load (h/tau >= 3 > 2 since tau <= C_comp*R_load:
    the trapezoidal rule's ringing range, each step multiplying the mode by (2 - h/tau)/(2 + h/tau)
    <= -0.2): each of the three checks fails, so none of them passes by construction. It shows the
    step-size failure; it does not isolate the BE sub-steps (at this step the numbers are the same
    with them on or off)."""
    si_row("0.4b-can-fail", case="gate (d) at h = 3 C_comp R_load")
    name, edges = GATE_D_CASES["two_waveforms_cut_edge"]
    model = index.parse_model(name)
    h = 3.0 * resolve_buffer(model, "typ").c_comp.total_f * 50.0
    n = int(math.ceil(5e-9 / h))
    diff, truth_run, run, effect, _, _ = gate_d_measures(model, name, "typ", edges, h, n)
    print(f"\ngate (d) mutation, h = 3 C_comp R_load: |v_h - v_h/2| = {diff:.3e} of swing, truth Ku/Kd "
          f"longest run {truth_run}, extracted burst effect {effect:.2e} of swing")
    assert diff > GATE_D_SWING
    assert truth_run > MAX_FLIP_RUN
    assert effect > GATE_D_SWING


def test_flip_bursts_on_known_series():
    t = np.arange(200)
    keep = np.ones(t.shape, dtype=bool)
    smooth = np.sin(2 * np.pi * t / 400.0)          # half a period: its one extremum is one flip
    assert [k for k, _ in flip_bursts(smooth, keep, 1e-9)] == [1]
    ringing = smooth + 0.05 * (-0.9) ** t           # its steps beat the sine's for ~17 samples
    bursts = flip_bursts(ringing, keep, 1e-9)
    assert bursts[0][0] > MAX_FLIP_RUN and [k for k, _ in bursts[1:]] == [1]   # then the extremum
    assert bursts[0][1] == pytest.approx(0.05 * 3.61 / 4.0, rel=1e-3,
                                         abs=0.0)   # (-0.9)^t: second difference 3.61
    tiny = 1.0 + 1e-12 * (-0.9) ** t                # alternating, but below the resolution
    assert flip_bursts(tiny, keep, 1e-9) == []
    spike = np.zeros(20)
    spike[10] = 1.0                                 # one sample off: one flip
    assert flip_bursts(spike, np.ones(20, dtype=bool), 1e-9) == [(1, 0.5)]
    spike[11] = -0.3                                # and one overshoot back: two
    assert [k for k, _ in flip_bursts(spike, np.ones(20, dtype=bool), 1e-9)] == [2]
    # a removed stretch is not bridged: up, (removed: down), up ... would fake a flip
    saw = np.concatenate([np.linspace(0, 1, 50), np.linspace(1, 0, 4)[1:-1], np.linspace(0, 1, 50)])
    keep_saw = np.ones(saw.shape, dtype=bool)
    keep_saw[48:54] = False
    assert flip_bursts(saw, keep_saw, 1e-9) == []
    assert [k for k, _ in flip_bursts(saw, np.ones(saw.shape, dtype=bool), 1e-9)] == [1, 1]  # its corners


# -------------------------------------------------------------------------- extraction resolution

def geometric_grid_s(first_step_s: float, ratio: float, t_end_s: float = 3e-9) -> np.ndarray:
    """0, then steps growing by ``ratio`` from ``first_step_s``, up to ``t_end_s``."""
    out, t, step = [0.0], 0.0, first_step_s
    while t < t_end_s:
        t = min(t + step, t_end_s)
        out.append(t)
        step *= ratio
    return np.array(out)


#: The two waveforms of an edge re-tabulated on different non-uniform grids, invented for this study:
#: first steps 2 and 3 ps, growing by the ratios 1.035 and 1.025, up to 3 ns (117 and 133 rows).
NON_UNIFORM_GRIDS = (geometric_grid_s(2e-12, 1.035), geometric_grid_s(3e-12, 1.025))


def retabulated(model, corner):
    """The model with each waveform's ``corner`` column re-tabulated on its NON_UNIFORM_GRIDS grid,
    the values from the truth's own integration (``ModelTruth.trajectory``, independent of the
    engine) into the waveform's fixture; the other columns NaN (not used)."""
    edges = {}
    for edge in it.EDGES:
        tables = []
        for j, w in enumerate(waveforms_of(model, edge)):
            t = NON_UNIFORM_GRIDS[j]
            traj = TRUTH.trajectory(edge, corner, w.r_fixture_ohm, v_fixture_for(w, corner), t[-1])
            cols = {col: np.full(t.shape, np.nan) for col in COL.values()}
            cols[COL[corner]] = np.asarray(traj(t), dtype=float)
            tables.append(dataclasses.replace(w, time_s=t, **cols))
        edges[edge] = tables
    return dataclasses.replace(model, rising_waveforms=edges["rising"], falling_waveforms=edges["falling"])


def linear_waveform_on_grid(grid, t, v):
    """The alternative to PCHIP: V(t) linear between the rows, dV/dt the row interval's slope (so
    C_comp*dV/dt is a staircase), held outside the span."""
    inside = (grid >= t[0]) & (grid <= t[-1])
    seg = np.clip(np.searchsorted(t, grid, side="right") - 1, 0, len(t) - 2)
    return np.interp(grid, t, v), np.where(inside, (v[seg + 1] - v[seg]) / (t[seg + 1] - t[seg]), 0.0)


def test_extraction_convergence_on_non_uniform_tables(drv, monkeypatch):
    """The extraction's resolution (PCHIP V(t), EXTRACTION_SUBSTEPS), studied on public data: the
    synthetic DRV12 at typ with its waveforms re-tabulated from the truth on NON_UNIFORM_GRIDS. Gate
    (a) (h = the smallest row step / 5) and gate (b)(2) for:

    * V(t) linear between rows (at EXTRACTION_SUBSTEPS): C_comp*dV/dt is a staircase over intervals up
      to 101 ps, and the recovered Ku/Kd miss the truth by more than gate (b)(2) allows, at any
      substep count (measured 3.2e-2 for 1 ... 32): the reason for PCHIP;
    * PCHIP at 1, 4, EXTRACTION_SUBSTEPS, 2 x EXTRACTION_SUBSTEPS substeps: gate (a)'s error falls at
      every refinement (measured 1.7e-3, 1.1e-4, 7.5e-6, 2.5e-6 of the swing, about second order) and
      both gates pass at EXTRACTION_SUBSTEPS, which is in the converged range (doubling it changes
      gate (a) by 5e-6 of the swing) at no measurable run-time cost."""
    model = retabulated(drv, "typ")
    h = min(float(np.diff(g).min()) for g in NON_UNIFORM_GRIDS) / 5.0

    def errors(with_a: bool):
        dm = driver_model(model, "typ")
        b2 = max(max(np.abs(sw.ku - TRUTH.ku(sw.times_s, sw.edge, "typ")).max(),
                     np.abs(sw.kd - TRUTH.kd(sw.times_s, sw.edge, "typ")).max())
                 for sw in (dm.rising, dm.falling))
        if not with_a:
            return None, b2
        a = max(gate_a_error(dm.element("U1", "pad", [(0.0, edge)]), w, "typ", h)
                for edge in it.EDGES for w in waveforms_of(model, edge))
        return a, b2

    with monkeypatch.context() as m:
        m.setattr(driver_module, "_waveform_on_grid", linear_waveform_on_grid)
        _, b2_linear = errors(False)
    study = {}
    for factor in (1, 4, driver_module.EXTRACTION_SUBSTEPS, 2 * driver_module.EXTRACTION_SUBSTEPS):
        with monkeypatch.context() as m:
            m.setattr(driver_module, "EXTRACTION_SUBSTEPS", factor)
            study[factor] = errors(True)
    print(f"\nextraction study (non-uniform tables, typ): linear V(t): (b)(2) {b2_linear:.2e}; PCHIP "
          + ", ".join(f"x{f}: (a) {a:.2e} (b)(2) {b:.2e}" for f, (a, b) in study.items()))
    assert b2_linear > GATE_B_KUKD
    a_errors = [a for a, _ in study.values()]
    assert all(x > y for x, y in zip(a_errors, a_errors[1:]))
    a_chosen, b_chosen = study[driver_module.EXTRACTION_SUBSTEPS]
    assert a_chosen <= GATE_A_SWING and b_chosen <= GATE_B_KUKD


def hostile_model(model, n_tables=99, rows=1000):
    """The model with ``n_tables`` rising waveforms of ``rows`` rows each on unshared random times (a
    file the parser accepts: within MAX_WAVEFORM_ROWS, MAX_WAVEFORMS_PER_MODEL, MAX_FILE_ROWS), the
    values the first rising table's, interpolated."""
    w0 = model.rising_waveforms[0]
    rng = np.random.default_rng(7)
    tables = []
    for _ in range(n_tables):
        t = np.unique(np.concatenate([[0.0], rng.uniform(0.0, w0.time_s[-1], rows - 1)]))
        v = np.interp(t, w0.time_s, w0.v_typ_v)
        tables.append(dataclasses.replace(w0, time_s=t, v_typ_v=v, v_min_v=v, v_max_v=v))
    return dataclasses.replace(model, rising_waveforms=tables)


def test_hostile_file_is_refused_before_the_extraction_allocates(drv, monkeypatch):
    """Spec A7 (review I1): 99 tables of 1000 rows on unshared times (1.6M grid points x 99 waveforms,
    arrays of GB) are refused with an IbisDriverError that names the budget and gives a hint, before
    any table is put on the grid (the per-table step is replaced by one that fails the test), and
    quickly (the bound is a smoke bound, a refusal takes milliseconds)."""
    hostile = hostile_model(drv)

    def must_not_run(*args):
        raise AssertionError("the extraction allocated before the budget check")

    monkeypatch.setattr(driver_module, "_waveform_on_grid", must_not_run)
    start = time.perf_counter()
    with pytest.raises(IbisDriverError, match="MAX_EXTRACTION_POINTS") as err:
        driver_model(hostile, "typ")
    elapsed_s = time.perf_counter() - start
    print(f"\nhostile file refused in {elapsed_s * 1e3:.1f} ms")
    assert "hint" in str(err.value) and "rising edge" in str(err.value)
    assert elapsed_s < 5.0


def test_extraction_budget_is_grid_points_times_waveforms(drv, monkeypatch):
    """The budget compares grid points x waveforms used: the synthetic file's two-table edge runs at a
    budget equal to that product and is refused one below it."""
    sw = driver_model(drv, "typ").rising
    product = len(sw.times_s) * sw.waveforms_used
    monkeypatch.setattr(driver_module, "MAX_EXTRACTION_POINTS", product)
    driver_model(drv, "typ")
    monkeypatch.setattr(driver_module, "MAX_EXTRACTION_POINTS", product - 1)
    with pytest.raises(IbisDriverError, match="budget"):
        driver_model(drv, "typ")


def test_tables_of_one_edge_starting_at_different_times_warn(drv):
    """Section 6.1's "the first line in each waveform table should be assumed to be the reference
    point in time" read for the edge (the earliest first time) or per table: with the edge's second
    table shifted by 10 ps the driver keeps the offsets and says so (review minor, GC4)."""
    w = drv.rising_waveforms[1]
    shifted = dataclasses.replace(drv, rising_waveforms=[drv.rising_waveforms[0],
                                                         dataclasses.replace(w, time_s=w.time_s + 10e-12)])
    model = driver_model(shifted, "typ")
    assert any("start at different times" in x and "rising" in x for x in model.warnings)
    assert not any("start at different times" in x for x in driver_model(drv, "typ").warnings)


# --------------------------------------------------------------------------- reduced accuracy

def test_one_waveform_edge_is_flagged_and_reproduces_its_waveform(drv):
    """One waveform for an edge: Ku and Kd from one KCL equation with Kd = 1 - Ku (rising) assumed;
    flagged reduced_accuracy with the reason; the waveform itself is still reproduced."""
    one = dataclasses.replace(drv, rising_waveforms=drv.rising_waveforms[:1])
    model = driver_model(one, "typ")
    assert model.rising.method == "one_waveform" and model.falling.method == "two_waveforms"
    assert model.reduced_accuracy
    assert any("one waveform" in r and "rising" in r for r in model.reduced_accuracy_reasons)
    np.testing.assert_allclose(model.rising.ku + model.rising.kd, 1.0, rtol=0, atol=1e-12)
    driver = model.element("U1", "pad", [(0.0, "rising")])
    assert driver.reduced_accuracy and any("reduced accuracy" in w for w in driver.subcircuit.warnings)
    w = one.rising_waveforms[0]
    res = run([driver.subcircuit, waveform_fixture("FX", "pad", w, "typ")], 1e-12, w.time_s[-1])
    v_sim = np.interp(w.time_s, res.times_s, res.node_voltages_v["pad"])
    assert np.abs(v_sim - w.v_typ_v).max() <= GATE_A_SWING * abs(w.v_typ_v[-1] - w.v_typ_v[0])


@pytest.mark.parametrize("corner", it.CORNERS)
def test_ramp_only_model_is_flagged_and_reproduces_its_ramp(ramp_only, corner):
    """[Ramp] only (SYN_LVC33_DRV8): the pad waveform into the [Ramp] load is taken as a linear
    ramp between the DC levels at the [Ramp] slope, Ku/Kd from one KCL equation with Kd = 1 - Ku;
    flagged reduced_accuracy; into its [Ramp] load it reproduces the [Ramp] rate (by construction)."""
    model = driver_model(ramp_only, corner)
    assert model.reduced_accuracy and model.rising.method == "ramp" and model.falling.method == "ramp"
    assert all("[Ramp] only" in r for r in model.reduced_accuracy_reasons)
    for edge in it.EDGES:
        sim, file_rate, t2080, _, _ = simulated_ramp(ramp_only, corner, edge, h=1e-12, stop=4e-9)
        assert abs(sim - file_rate) / file_rate <= 2e-3, (edge, sim, file_rate)


def test_three_waveforms_use_least_squares(drv):
    """More than two waveforms per edge: Ku/Kd by least squares over all of them (IBIS gives no
    rule). A third rising waveform generated by the truth into 50 ohm to 1.65 V gives Ku/Kd still
    within the gate's 2 %."""
    t = drv.rising_waveforms[0].time_s
    v = {c: TRUTH.pad_voltage_v(t, "rising", c, 50.0, 1.65) for c in it.CORNERS}
    third = Waveform("rising", t, v["typ"], v["min"], v["max"], r_fixture_ohm=50.0, v_fixture_v=1.65)
    three = dataclasses.replace(drv, rising_waveforms=drv.rising_waveforms + [third])
    for corner in it.CORNERS:
        sw = driver_model(three, corner).rising
        assert sw.method == "least_squares" and sw.waveforms_used == 3
        err = max(np.abs(sw.ku - TRUTH.ku(sw.times_s, "rising", corner)).max(),
                  np.abs(sw.kd - TRUTH.kd(sw.times_s, "rising", corner)).max())
        assert err <= GATE_B_KUKD


def test_fixture_with_inductance_and_capacitance_round_trip(drv):
    """C_fixture and L_fixture (IBIS 8.0 section 6.1, Figure 18: L_fixture in series from the DUT
    pin, C_fixture to ground after it, then R_fixture to V_fixture). Waveforms are generated by the
    engine from the typ driver into such fixtures; extracting Ku/Kd back from them gives the
    original Ku/Kd within 1 %."""
    original = driver_model(drv, "typ").rising
    driver = ibis_driver("U1", "pad", drv, "typ", [(0.0, "rising")])
    t = drv.rising_waveforms[0].time_s
    made = []
    for v_fix in (0.0, 3.3):
        base = Waveform("rising", t, t, t, t, r_fixture_ohm=50.0, v_fixture_v=v_fix,
                        c_fixture_f=3e-12, l_fixture_h=2e-9)
        res = run([driver.subcircuit, waveform_fixture("FX", "pad", base, "typ")], 0.25e-12, t[-1])
        v = np.interp(t, res.times_s, res.node_voltages_v["pad"])
        made.append(dataclasses.replace(base, v_typ_v=v, v_min_v=v, v_max_v=v))
    lc = dataclasses.replace(drv, rising_waveforms=made)
    sw = driver_model(lc, "typ").rising
    assert np.abs(np.interp(original.times_s, sw.times_s, sw.ku) - original.ku).max() <= 0.01
    assert np.abs(np.interp(original.times_s, sw.times_s, sw.kd) - original.kd).max() <= 0.01


# ------------------------------------------------------------------------------------- C_comp

def test_c_comp_section_9_pairing_and_column_override(drv):
    for corner, want in (("typ", 2.0e-12), ("min", 2.4e-12), ("max", 1.6e-12)):
        cc = resolve_buffer(drv, corner).c_comp
        assert cc.total_f == pytest.approx(want, rel=1e-12, abs=0.0) and cc.source == "C_comp"
        assert "section 9" in cc.reason
    cc = resolve_buffer(drv, "min", c_comp_column="min").c_comp
    assert cc.total_f == pytest.approx(1.6e-12, rel=1e-12, abs=0.0) and "caller" in cc.reason


def test_c_comp_pieces_are_used_never_together_with_c_comp(drv):
    """C_comp_* present (with or without C_comp): the pieces are used, each between the pad and its
    structure's reference (IBIS 8.0 section 6.1), C_comp is not; the reason is stated."""
    pieces = dict(c_comp_pullup_f=Corners(0.5e-12, 0.4e-12, 0.6e-12),
                  c_comp_pulldown_f=Corners(0.7e-12, 0.6e-12, 0.8e-12),
                  c_comp_gnd_clamp_f=Corners(0.3e-12, 0.2e-12, 0.4e-12))
    both = dataclasses.replace(drv, **pieces)
    cc = resolve_buffer(both, "min").c_comp
    assert cc.source == "C_comp_*" and cc.total_f == pytest.approx(0.6e-12 + 0.8e-12 + 0.4e-12, rel=1e-12,
                                                                   abs=0.0)
    assert "C_comp" in cc.reason and "not used" in cc.reason
    sub = ibis_driver("U1", "pad", both, "typ", [(0.0, "rising")]).subcircuit
    caps = {e.name: e for e in sub.elements if isinstance(e, Capacitor)}
    assert set(caps) == {"U1.c_comp_pullup", "U1.c_comp_pulldown", "U1.c_comp_gnd_clamp"}
    assert caps["U1.c_comp_pullup"].b == "U1.vpu" and caps["U1.c_comp_pulldown"].b == "0"
    only = dataclasses.replace(both, c_comp_f=None)
    assert resolve_buffer(only, "typ").c_comp.total_f == pytest.approx(1.5e-12, rel=1e-12, abs=0.0)
    with pytest.raises(IbisDriverError, match="C_comp"):
        resolve_buffer(dataclasses.replace(drv, c_comp_f=None), "typ")


# ------------------------------------------------------------------------------------ package

@pytest.fixture(scope="module")
def component(index):
    return index.components[0]


@pytest.fixture(scope="module")
def pkg_model():
    return find_package_model(it.PACKAGE_MODEL_NAME, [index_ibis_file(IBS), index_ibis_file(PKG)])


def test_package_precedence_package_model_then_pin_then_package(component, pkg_model):
    """IBIS 8.0 section 7.2: [Package Model] > [Pin] R/L/C > [Package]; the .pkg's diagonal is used
    with a warning that its mutual terms are ignored."""
    assert pkg_model is not None
    mats = it.pkg_matrices()
    k = it.PKG_PIN_ORDER.index("A1")
    p = package_for_pin(component, "A1", "typ", package_models=[pkg_model])
    want = (mats["r_ohm"][k, k], mats["l_h"][k, k], mats["c_f"][k, k])
    assert (p.r_ohm, p.l_h, p.c_f) == pytest.approx(want, rel=1e-12, abs=0.0)
    assert it.PACKAGE_MODEL_NAME in p.source
    assert any("mutual" in w for w in p.warnings)
    q = package_for_pin(component, "A1", "typ")                    # the .pkg not supplied
    assert (q.r_ohm, q.l_h, q.c_f) == pytest.approx((0.180, 3.20e-9, 0.55e-12), rel=1e-12, abs=0.0)
    assert any(it.PACKAGE_MODEL_NAME in w for w in q.warnings)
    a3 = package_for_pin(component, "A3", "max")                   # [Pin] L only, R and C from [Package]
    assert (a3.r_ohm, a3.l_h, a3.c_f) == pytest.approx((0.150, 2.85e-9, 0.40e-12), rel=1e-12, abs=0.0)
    assert a3.columns == (("R", "min"), ("C", "min"))
    a2 = package_for_pin(component, "A2", "min")
    assert (a2.r_ohm, a2.l_h, a2.c_f) == pytest.approx((0.250, 3.50e-9, 0.60e-12), rel=1e-12, abs=0.0)
    assert a2.columns == (("R", "max"), ("L", "max"), ("C", "max"))
    assert p.columns == () and q.columns == ()                     # nothing from [Package]
    with pytest.raises(IbisDriverError, match="Z9"):
        package_for_pin(component, "Z9", "typ")


def test_package_columns_pair_by_magnitude_as_c_comp(component):
    """Coordinator's ruling (Step D review I, M4): [Package] R/L/C paired by magnitude as C_comp
    (IBIS 8.0 section 9): the larger of min/max at the min (slow/weak) corner, the smaller at max, typ at
    typ; stated in the assumptions. ``package_corner`` names one column instead (the caller's choice),
    and an NA there is the typ value with a warning naming that column. Exact (copied values)."""
    a2 = package_for_pin(component, "A2", "min")
    assert any("by magnitude" in a and "larger of min/max at the min (slow/weak) corner" in a
               for a in a2.assumptions)
    assert not [a for a in a2.assumptions if "follows the corner's name" in a]
    chosen = package_for_pin(component, "A2", "min", package_corner="min")
    assert (chosen.r_ohm, chosen.l_h, chosen.c_f) == pytest.approx((0.150, 2.50e-9, 0.40e-12), rel=1e-12,
                                                                   abs=0.0)
    assert chosen.columns == (("R", "min"), ("L", "min"), ("C", "min"))
    assert any("chosen by the caller" in a for a in chosen.assumptions)
    na = dataclasses.replace(component, package=dataclasses.replace(
        component.package, r_pkg_ohm=Corners(0.2, None, None)))
    got = package_for_pin(na, "A2", "max", package_corner="max")
    assert got.r_ohm == pytest.approx(0.2, rel=1e-12, abs=0.0) and got.columns[0] == ("R", "typ")
    assert any("R_pkg" in w and "NA in the max column" in w for w in got.warnings)
    paired = package_for_pin(na, "A2", "max")
    assert paired.r_ohm == pytest.approx(0.2, rel=1e-12, abs=0.0) and paired.columns[0] == ("R", "typ")
    assert any("R_pkg" in w and "NA in its min or max column" in w and "max corner" in w
               for w in paired.warnings)


def test_package_model_fallback_names_who_named_it(component):
    """Review I I3: the [Pin]/[Package] fallback warning says who named the [Package Model] that was not
    supplied: the component (default) or the caller's ``named_by``."""
    q = package_for_pin(component, "A1", "typ")
    assert any(f"named by component {component.name!r}" in w and "not supplied" in w for w in q.warnings)
    r = package_for_pin(component, "A1", "typ", named_by="the project")
    assert any("named by the project" in w and "not supplied" in w for w in r.warnings)


def test_package_in_the_driver_subcircuit(drv, component, pkg_model):
    """Die - L_pkg - R_pkg - pin, C_pkg from the pin to ground (the order of IBIS 8.0 Figure 18's
    R/L/C_dut, which section 6.1 calls analogous to R_pkg/L_pkg/C_pkg); C_comp at the die."""
    p = package_for_pin(component, "A1", "typ", package_models=[pkg_model])
    sub = ibis_driver("U1", "pin", drv, "typ", [(0.0, "rising")], package=p).subcircuit
    el = {e.name: e for e in sub.elements}
    assert (el["U1.l_pkg"].a, el["U1.l_pkg"].b) == ("U1.die", "U1.pkg_mid")
    assert (el["U1.r_pkg"].a, el["U1.r_pkg"].b) == ("U1.pkg_mid", "pin")
    assert (el["U1.c_pkg"].a, el["U1.c_pkg"].b) == ("pin", "0")
    assert el["U1.c_comp"].a == "U1.die" and el["U1.pulldown"].a == "U1.die"
    assert sub.ports == ("pin",)
    circuit = assemble(["pin"], [sub, Resistor("RL", "pin", "0", 50.0)], ["pin", "U1.die"])
    res = tr.simulate(circuit, 2e-12, 3e-9)
    v_pin, v_die = res.node_voltages_v["pin"][-1], res.node_voltages_v["U1.die"][-1]
    # settled (3 ns): the load current crosses R_pkg (L_pkg and C_pkg carry nothing at DC)
    assert v_die - v_pin == pytest.approx(v_pin / 50.0 * p.r_ohm, rel=1e-3, abs=0.0)


# -------------------------------------------------------------------------------- stimulus

def test_stimulus_edges_chain_and_cut(drv):
    model = driver_model(drv, "typ")
    sw = model.switching([(0.5e-9, "rising"), (5e-9, "falling")])
    assert sw.ku.at(np.array([0.0]))[0] == pytest.approx(model.rising.ku[0], rel=EXACT,
                                                         abs=0.0)     # low before
    assert sw.kd.at(np.array([4.9e-9]))[0] == pytest.approx(model.rising.kd[-1], rel=EXACT, abs=0.0)
    assert sw.ku.at(np.array([20e-9]))[0] == pytest.approx(model.falling.ku[-1], rel=EXACT, abs=0.0)
    assert not any("before it settled" in w for w in sw.warnings)
    cut = model.switching([(0.0, "rising"), (0.6e-9, "falling")])
    assert any("before it settled" in w for w in cut.warnings)
    assert 0.6e-9 in cut.ku.jumps_s(1.0) or 0.6e-9 in cut.kd.jumps_s(1.0)
    for bad in ([], [(0.0, "rising"), (1e-9, "rising")], [(1e-9, "rising"), (0.5e-9, "falling")],
                [(-1e-9, "rising")], [(0.0, "up")]):
        with pytest.raises(IbisDriverError):
            model.switching(bad)


# ------------------------------------------------------------------------------- receiver

@pytest.mark.parametrize("corner", it.CORNERS)
def test_receiver_is_clamps_and_c_comp(drv, corner):
    """Receiver: clamps + C_comp only (pull-up and pull-down off). Its static current against the
    truth's clamps at Ku = Kd = 0, and its charging current into C_comp."""
    rx = ibis_receiver("U2", "pad", drv, corner)
    kinds = sorted(type(e).__name__ for e in rx.subcircuit.elements)
    assert kinds == ["Capacitor", "TableConductance", "TableConductance", "VoltageSource"]
    vcc = it.VCC_V[corner]
    for v_dc in (-0.9, 0.0, 1.65, vcc + 0.9):
        circuit = assemble(["pad", "src"], [rx.subcircuit, VoltageSource("V", "src", "0", v_dc),
                                            Resistor("R", "src", "pad", 1.0)], ["pad"])
        res = tr.simulate(circuit, 1e-12, 2e-12)
        v_pad = res.node_voltages_v["pad"][-1]
        i_into = (v_dc - v_pad) / 1.0
        assert i_into == pytest.approx(TRUTH.pad_current_a(v_pad, 0.0, 0.0, corner), rel=2e-3, abs=1e-9)


# ------------------------------------------------------------------------------- refusals

def test_refusals_name_the_problem(drv, index):
    bad_iv = IVTable(np.array([0.0, 1.0, 0.5]), np.zeros(3), np.zeros(3), np.zeros(3))
    with pytest.raises(IbisDriverError, match=r"\[Pulldown\].*increasing"):
        resolve_buffer(dataclasses.replace(drv, pulldown=bad_iv), "typ")
    dut = dataclasses.replace(drv.rising_waveforms[0], c_dut_f=1e-12)
    with pytest.raises(IbisDriverError, match="C_dut"):
        driver_model(dataclasses.replace(drv, rising_waveforms=[dut, drv.rising_waveforms[1]]), "typ")
    with pytest.raises(IbisDriverError, match="Add Submodel"):
        driver_model(dataclasses.replace(drv, unsupported=["uses [Add Submodel]"]), "typ")
    with pytest.raises(IbisDriverError, match="Open_drain"):
        driver_model(dataclasses.replace(drv, model_type="Open_drain"), "typ")
    with pytest.raises(IbisDriverError, match="corner"):
        driver_model(drv, "fast")
    no_ramp = dataclasses.replace(index.parse_model(it.MODEL_RAMP_ONLY), ramp=None)
    with pytest.raises(IbisDriverError, match="no waveform and no \\[Ramp\\]"):
        driver_model(no_ramp, "typ")


def test_fixture_voltage_per_corner(drv):
    """V_fixture_min/max where given (falling to VCC), V_fixture otherwise (rising to VCC: 3.3 V at
    every corner, above the min corner's 3.135 V supply)."""
    rise_vcc, fall_vcc = drv.rising_waveforms[1], drv.falling_waveforms[1]
    assert [v_fixture_for(rise_vcc, c) for c in it.CORNERS] == [3.3, 3.3, 3.3]
    assert [v_fixture_for(fall_vcc, c) for c in it.CORNERS] == pytest.approx([3.3, 3.135, 3.465], rel=1e-12,
                                                                             abs=0.0)


# ------------------------------------------------------------------------------- IR pieces

def test_subcircuit_assemble_and_names(drv):
    driver = ibis_driver("U1", "pad", drv, "typ", [(0.0, "rising")])
    sub = driver.subcircuit
    assert isinstance(sub, Subcircuit) and sub.kind == "ibis_driver" and sub.ports == ("pad",)
    names = {e.name for e in sub.elements}
    assert {"U1.pullup", "U1.pulldown", "U1.power_clamp", "U1.gnd_clamp", "U1.c_comp", "U1.Vpu"} <= names
    pu = next(e for e in sub.elements if e.name == "U1.pullup")
    assert isinstance(pu, TableConductance) and (pu.a, pu.b) == ("U1.vpu", "pad")
    assert pu.k is driver.switching.ku
    assert any("Ku" in a for a in sub.assumptions)
    with pytest.raises(CircuitError):
        assemble([], [sub])                                          # the port must be declared
    circuit = assemble(["pad"], [sub, Resistor("R", "pad", "0", 50.0)], ["pad"])
    assert isinstance(circuit, Circuit) and "U1.vpu" in circuit.nodes


def test_assemble_checks_each_subcircuits_ports_and_terminals():
    """M1 review C, M8: a Subcircuit's ports must be among the given nodes (or ground), never another
    Subcircuit's internal node, and each of its elements may touch only its ports, its own nodes and
    ground (both passed silently before: the Circuit only knew the nodes existed). A port no element
    uses is allowed: a receiver with no input capacitance has no element (``simple_receiver``)."""
    ok = Subcircuit("X", "t", ("a",), ("X.n",), (Resistor("X.r", "a", "X.n", 1.0),
                                                 Resistor("X.g", "X.n", "0", 1.0)))
    load = Resistor("R", "a", "0", 1.0)
    assemble(["a"], [ok, load])
    on_internal = Subcircuit("Y", "t", ("X.n",), (), (Resistor("Y.r", "X.n", "0", 1.0),))
    with pytest.raises(CircuitError, match="port 'X.n'"):
        assemble(["a"], [ok, on_internal, load])
    undeclared = Subcircuit("Z", "t", ("a",), (), (Resistor("Z.r", "a", "b", 1.0),))
    with pytest.raises(CircuitError, match="'Z.r'.*'b'"):
        assemble(["a", "b"], [undeclared, load])
    to_ground = Subcircuit("G", "t", ("a", "0"), (), (Resistor("G.r", "a", "0", 1.0),))
    unused_port = Subcircuit("E", "t", ("a",), (), ())
    assert len(assemble(["a"], [to_ground, unused_port, load]).elements) == 2


def test_buffer_and_c_comp_fields_carry_their_units(drv):
    """GC3 (M1 review C, M9; open since the 0.4b review): every dimensional field of Buffer and CComp
    carries its unit; the I-V tables are (table voltages in V, currents into the pin in A)."""
    unitless = {"model_name", "model_type", "corner", "c_comp", "assumptions", "warnings", "source", "reason"}
    for cls in (driver_module.Buffer, driver_module.CComp):
        for f in dataclasses.fields(cls):
            ok = f.name in unitless or f.name.endswith(("_v", "_a", "_f", "_v_a"))
            assert ok, f"{cls.__name__}.{f.name}"
    buf = resolve_buffer(drv, "typ")
    v, i = buf.pulldown_v_a
    assert v.tolist() == drv.pulldown.voltage_v.tolist() and i.tolist() == drv.pulldown.current_typ_a.tolist()
    assert sum(c for _, c in buf.c_comp.pieces_f) == buf.c_comp.total_f
