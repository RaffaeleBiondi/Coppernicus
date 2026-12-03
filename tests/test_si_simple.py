"""Task 2.4 gates: the simplified driver (Thevenin source behind r_out, C_comp at the pad) and the
simplified receiver (C_in, a threshold preset or user thresholds), on hand-built circuits (engine
level, no board path).

* Open load, c_comp 0: the pad is the source, so the pad waveform equals the stimulus Pwl scaled to
  the swing: 1e-9 of the swing (exact-by-construction identity, global constraint 9).
* Matched lossless line (Z0 = termination): the incident plateau is swing x Z0 / (Z0 + r_out), a
  voltage divider; 1e-9 relative (lattice identity).
* Ramp into r_out and C_comp: the analytic response of a first-order RC to a linear ramp
  (v = a (t - tau (1 - exp(-t/tau))) during the ramp, then an exponential toward the final level);
  <= 1 % of the swing at the accepted step (spec A3: 1 % of swing for the transient), step h = ramp/100.
* Presets equal the KiPI ``LOGIC_LEVELS`` entries at the matching supply (exact).
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from kipi.noise.model import LOGIC_LEVELS

from coppernicus.engine.si import stimulus as st
from coppernicus.engine.si.circuit import Capacitor, Resistor, Subcircuit, TLine, assemble
from coppernicus.engine.si.ibis import simple as sm
from coppernicus.engine.si.transient import simulate

TR = 0.4e-9
VH = 3.3


def _stim_step(t0=1e-9, stop=30e-9):
    return st.step(edge_10_90_s=TR, stop_s=stop, t0_s=t0)


def _driver(stim, **kw):
    kw = {"r_out_ohm": 25.0, "v_high_v": VH, "edge_10_90_s": TR, **kw}
    return sm.simple_driver("U1", "pad", stimulus=stim, **kw)


def test_open_load_pad_equals_pwl():
    stim = st.clock(frequency_hz=1e8, duty=0.4, periods=3, edge_10_90_s=TR)
    drv = _driver(stim, v_low_v=0.2)
    circuit = assemble(["pad"], [drv], ["pad"])
    h = 0.05e-9
    res = simulate(circuit, h, stim.stop_s)
    want = 0.2 + (VH - 0.2) * stim.pwl.at(res.times_s)
    err = np.max(np.abs(res.node_voltages_v["pad"] - want))
    assert err <= 1e-9 * (VH - 0.2)


def test_matched_line_incident_plateau():
    stim = _stim_step(t0=0.5e-9, stop=12e-9)
    z0, rout = 50.0, 17.0
    drv = _driver(stim, r_out_ohm=rout)
    circuit = assemble(["pad", "far"], [
        drv, TLine("T1", "pad", "far", z0, 2e-9), Resistor("Rt", "far", "0", z0)], ["pad", "far"])
    res = simulate(circuit, 0.05e-9, stim.stop_s)
    t = res.times_s
    plateau = VH * z0 / (z0 + rout)
    sel = t > 0.5e-9 + stim.ramp_s + 0.2e-9
    assert np.max(np.abs(res.node_voltages_v["pad"][sel] - plateau)) <= 1e-9 * plateau
    far = res.node_voltages_v["far"]
    assert abs(far[-1] - plateau) <= 1e-9 * plateau        # matched: no reflection


def _ramp_rc(t, a, tau, T, v1):
    """Voltage on C after a linear ramp of slope a over T (RC, zero initial state), then held at v1."""
    during = a * (t - tau * (1.0 - np.exp(-t / tau)))
    vT = a * (T - tau * (1.0 - math.exp(-T / tau)))
    after = v1 + (vT - v1) * np.exp(-(t - T) / tau)
    return np.where(t <= T, during, after)


@pytest.mark.parametrize("c_comp_f", [2e-12, 10e-12])
def test_ramp_into_rc_matches_analytic(c_comp_f):
    t0 = 1e-9
    stim = _stim_step(t0=t0, stop=40e-9)
    rout = 50.0
    drv = _driver(stim, r_out_ohm=rout, c_comp_f=c_comp_f)
    circuit = assemble(["pad"], [drv], ["pad"])
    T = stim.ramp_s
    h = T / 100
    res = simulate(circuit, h, stim.stop_s)
    tau = rout * c_comp_f
    a = VH / T
    want = _ramp_rc(np.maximum(res.times_s - t0, 0.0), a, tau, T, VH)
    assert np.max(np.abs(res.node_voltages_v["pad"] - want)) <= 0.01 * VH


def test_driver_subcircuit_shape():
    stim = _stim_step()
    d = _driver(stim, c_comp_f=3e-12)
    assert isinstance(d, Subcircuit)
    assert d.kind == "simple_driver" and d.ports == ("pad",)
    names = [e.name for e in d.elements]
    assert len(set(names)) == len(names) and all(n.startswith("U1.") for n in names)
    assert all(n.startswith("U1.") for n in d.nodes)
    assert any("approximation: linear driver" in a for a in d.assumptions)
    assert any("one output resistance" in a for a in d.assumptions)
    assert any(isinstance(e, Capacitor) for e in d.elements)
    no_c = _driver(stim)
    assert not any(isinstance(e, Capacitor) for e in no_c.elements)


def test_driver_levels_scale_pwl():
    stim = _stim_step()
    d = _driver(stim, v_low_v=0.5)
    src = next(e for e in d.elements if e.name == "U1.vsrc")
    assert min(src.wave.levels) == 0.5 and max(src.wave.levels) == pytest.approx(VH, rel=1e-12)
    assert src.wave.times_s == stim.pwl.times_s


def test_driver_refusals():
    stim = _stim_step()
    for kw in ({"r_out_ohm": 0.0}, {"r_out_ohm": -1.0}, {"r_out_ohm": float("nan")},
               {"c_comp_f": -1e-12}, {"v_high_v": 0.0}, {"v_low_v": 4.0},
               {"edge_10_90_s": 0.0}):
        with pytest.raises(sm.SimpleModelError):
            _driver(stim, **kw)
    with pytest.raises(sm.SimpleModelError, match="edge_10_90_s"):      # disagrees with the stimulus
        _driver(stim, edge_10_90_s=TR * 2)
    with pytest.raises(sm.SimpleModelError, match="stimulus"):
        sm.simple_driver("U1", "pad", r_out_ohm=25.0, v_high_v=3.3, edge_10_90_s=TR, stimulus=None)


def test_driver_pwl_stimulus_without_uniform_edge_skips_check():
    stim = st.pwl(times_s=(0, 1e-9, 2e-9), values=(0, 0.5, 1.0), stop_s=5e-9)
    d = _driver(stim)
    assert any("edge_10_90_s" in a and "not checked" in a for a in d.assumptions)


# ------------------------------------------------------------------------------------- receiver

PRESETS = {"jesd8_lvcmos33": 3.3, "jesd8_25": 2.5, "jesd8_18": 1.8, "jesd8_15": 1.5, "jesd8_12": 1.2,
           "cmos5": 5.0}


@pytest.mark.parametrize("preset,supply", sorted(PRESETS.items()))
def test_presets_equal_logic_levels(preset, supply):
    r = sm.simple_receiver("U2", "pad", c_in_f=3e-12, thresholds=preset)
    vil, vih, vol, voh = LOGIC_LEVELS[supply]
    th = r.thresholds
    assert (th.vinl_v, th.vinh_v) == (vil, vih)
    assert (th.vol_v, th.voh_v) == (vol, voh)
    assert th.supply_v == supply and th.preset == preset
    assert "KiPI" in th.source and ("JESD8" in th.source or preset == "cmos5")


def test_preset_table_and_citations_cover_known_presets():
    assert set(sm.THRESHOLD_PRESETS) == set(PRESETS)


def test_unknown_preset_is_an_error_no_fallback():
    for bad in ("jesd8_33", "jesd8_lvcmos18", "", "CMOS5", "lvttl"):
        with pytest.raises(sm.SimpleModelError, match="preset"):
            sm.simple_receiver("U2", "pad", c_in_f=3e-12, thresholds=bad)


def test_user_thresholds():
    r = sm.simple_receiver("U2", "pad", c_in_f=3e-12, thresholds={"vinl_v": 0.9, "vinh_v": 2.1})
    th = r.thresholds
    assert (th.vinl_v, th.vinh_v, th.source, th.preset) == (0.9, 2.1, "user", None)
    assert th.vol_v is None and th.voh_v is None
    for bad in ({"vinl_v": 2.0, "vinh_v": 1.0}, {"vinl_v": 1.0}, {"vinl_v": 1.0, "vinh_v": 2.0, "x": 1},
                {"vinl_v": float("nan"), "vinh_v": 2.0}, {"vinl_v": -0.1, "vinh_v": 2.0}):
        with pytest.raises(sm.SimpleModelError):
            sm.simple_receiver("U2", "pad", c_in_f=3e-12, thresholds=bad)
    with pytest.raises(sm.SimpleModelError):
        sm.simple_receiver("U2", "pad", c_in_f=3e-12, thresholds=None)


def test_receiver_subcircuit_shape_and_load():
    r = sm.simple_receiver("U2", "pad", c_in_f=3e-12, thresholds="jesd8_lvcmos33")
    sc = r.subcircuit
    assert sc.kind == "simple_receiver" and sc.ports == ("pad",)
    assert [type(e) for e in sc.elements] == [Capacitor]
    assert sc.elements[0].c_f == 3e-12 and sc.elements[0].name == "U2.cin"
    assert any("approximation: linear receiver" in a for a in sc.assumptions)
    with pytest.raises(sm.SimpleModelError):
        sm.simple_receiver("U2", "pad", c_in_f=-1e-12, thresholds="cmos5")
    zero = sm.simple_receiver("U2", "pad", c_in_f=0.0, thresholds="cmos5")
    assert zero.subcircuit.elements == ()


def test_driver_receiver_assemble_and_rc_load():
    stim = _stim_step(stop=40e-9)
    drv = _driver(stim, r_out_ohm=50.0)
    rx = sm.simple_receiver("U2", "pad", c_in_f=5e-12, thresholds="jesd8_lvcmos33")
    circuit = assemble(["pad"], [drv, rx.subcircuit], ["pad"])
    res = simulate(circuit, stim.ramp_s / 100, stim.stop_s)
    assert res.node_voltages_v["pad"][-1] == pytest.approx(VH, rel=1e-6)
