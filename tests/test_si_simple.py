"""Task 2.4 gates: the simplified driver (Thevenin source behind r_out, C_comp at the pad) and the
simplified receiver (C_in, a threshold preset or user thresholds), on hand-built circuits (engine
level, no board path).

* Open load, c_comp 0: the pad is the source, so the pad waveform equals the stimulus Pwl scaled to
  the swing: 1e-9 of the swing (exact-by-construction identity, global constraint 9).
* Matched lossless line (Z0 = termination): the incident plateau is swing x Z0 / (Z0 + r_out), a
  voltage divider; 1e-9 relative (lattice identity).
* Ramp into r_out and C_comp: the analytic response of a first-order RC to a linear ramp
  (v = a (t - tau (1 - exp(-t/tau))) during the ramp, then an exponential toward the final level);
  <= 1 % of the swing at the accepted step (spec A3: 1 % of swing for the transient): rule B's start
  step and the h vs h/2 acceptance (``solve``), as production runs it (Step C fix wave E-M3).
* Presets equal the KiPI ``LOGIC_LEVELS`` entries at the matching supply (exact).
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from kipi.noise.model import LOGIC_LEVELS

from coppernicus.engine.si import solve as so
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


def test_open_load_pad_equals_pwl(si_row):
    stim = st.clock(frequency_hz=1e8, duty=0.4, periods=3, edge_10_90_s=TR)
    drv = _driver(stim, v_low_v=0.2)
    circuit = assemble(["pad"], [drv], ["pad"])
    h = 0.05e-9
    res = simulate(circuit, h, stim.stop_s)
    want = 0.2 + (VH - 0.2) * stim.pwl.at(res.times_s)
    err = np.max(np.abs(res.node_voltages_v["pad"] - want))
    si_row("2.4-open-load", err, 1e-9 * (VH - 0.2), case="clock, c_comp 0")
    assert err <= 1e-9 * (VH - 0.2)


def test_matched_line_incident_plateau(si_row):
    stim = _stim_step(t0=0.5e-9, stop=12e-9)
    z0, rout = 50.0, 17.0
    drv = _driver(stim, r_out_ohm=rout)
    circuit = assemble(["pad", "far"], [
        drv, TLine("T1", "pad", "far", z0, 2e-9), Resistor("Rt", "far", "0", z0)], ["pad", "far"])
    res = simulate(circuit, 0.05e-9, stim.stop_s)
    t = res.times_s
    plateau = VH * z0 / (z0 + rout)
    sel = t > 0.5e-9 + stim.ramp_s + 0.2e-9
    si_row("2.4-matched-plateau", np.max(np.abs(res.node_voltages_v["pad"][sel] - plateau)), 1e-9 * plateau,
           case="Z0 50 ohm, r_out 17 ohm")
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
def test_ramp_into_rc_matches_analytic(c_comp_f, si_row):
    t0 = 1e-9
    stim = _stim_step(t0=t0, stop=40e-9)
    rout = 50.0
    drv = _driver(stim, r_out_ohm=rout, c_comp_f=c_comp_f)
    circuit = assemble(["pad"], [drv], ["pad"])
    T = stim.ramp_s
    start = so.start_step(circuit, T)                     # Step C fix wave E-M3: at the ACCEPTED step
    acc = so.accept_transient(circuit, start.h0_s, stim.stop_s, swing_v=VH)
    assert acc.within_target
    res = acc.result
    tau = rout * c_comp_f
    a = VH / T
    want = _ramp_rc(np.maximum(res.times_s - t0, 0.0), a, tau, T, VH)
    err = float(np.max(np.abs(res.node_voltages_v["pad"] - want)))
    print(f"\nRC ramp c_comp {c_comp_f:g} F: accepted h {acc.step_s:.4g} s, true error "
          f"{100 * err / VH:.4f} % of swing, estimate {acc.error_pct_of_swing:.4f} %")
    si_row("2.4-ramp-rc", err, 0.01 * VH, case=f"c_comp {c_comp_f * 1e12:g} pF")
    assert err <= 0.01 * VH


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
    assert min(src.wave.levels) == 0.5 and max(src.wave.levels) == pytest.approx(VH, rel=1e-12, abs=0.0)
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
def test_presets_equal_logic_levels(preset, supply, si_row):
    r = sm.simple_receiver("U2", "pad", c_in_f=3e-12, thresholds=preset)
    vil, vih, vol, voh = LOGIC_LEVELS[supply]
    si_row("2.4-presets", case=preset)
    th = r.thresholds
    assert (th.vinl_v, th.vinh_v) == (vil, vih)
    assert (th.vol_v, th.voh_v) == (vol, voh)
    assert th.supply_v == supply and th.preset == preset
    assert "KiPI" in th.source and ("JESD8" in th.source or preset == "cmos5")


def test_preset_table_and_citations_cover_known_presets():
    from coppernicus.project import SI_THRESHOLD_PRESETS
    assert set(sm.THRESHOLD_PRESETS) == set(PRESETS) == set(SI_THRESHOLD_PRESETS)   # one list, two places


def test_every_preset_citation_is_labelled_unverified():
    """Review S M12 (D17): the JESD8 document numbers are quoted from KiPI, not checked against the
    standards; each preset's citation, so each verdict's source text and the solve's threshold
    assumption, says UNVERIFIED."""
    for name, (_, cite) in sm.THRESHOLD_PRESETS.items():
        assert "UNVERIFIED" in cite, name
        th = sm.simple_receiver("U2", "pad", c_in_f=3e-12, thresholds=name).thresholds
        assert "UNVERIFIED" in th.source, name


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
                {"vinl_v": float("nan"), "vinh_v": 2.0}):
        with pytest.raises(sm.SimpleModelError):
            sm.simple_receiver("U2", "pad", c_in_f=3e-12, thresholds=bad)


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
    assert res.node_voltages_v["pad"][-1] == pytest.approx(VH, rel=1e-6, abs=0.0)


# ------------------------------------------------------- one threshold rule (Step C fix wave, I1)

IBS = Path(__file__).parent / "data" / "ibis" / "synthetic_io33.ibs"


def test_one_threshold_rule_with_the_project():
    """V-I1: the project's rule is the one rule: any finite levels with vinl_v below vinh_v (a
    negative level is a level, e.g. a split-supply family), as a preset, a mapping or the loaded
    SiThresholds; no thresholds is allowed (D8: the levels are then not judged)."""
    from coppernicus.project import Project, SiThresholds
    neg = sm.thresholds({"vinl_v": -0.1, "vinh_v": 2.0})
    assert (neg.vinl_v, neg.vinh_v, neg.source) == (-0.1, 2.0, "user")
    loaded = Project.from_dict({"board": "b.kicad_pcb", "si": {"channels": [{"name": "C", "receivers": [
        {"pin": "U1.1", "thresholds": {"vinl_v": -0.1, "vinh_v": 2.0}}]}]}})
    th = loaded.si.channels[0].receivers[0].thresholds
    assert sm.thresholds(th) == neg
    assert sm.thresholds(SiThresholds(preset="cmos5")) == sm.thresholds("cmos5")
    with pytest.raises(sm.SimpleModelError, match="preset"):
        sm.thresholds(SiThresholds(preset="cmos5", vinl_v=1.0, vinh_v=2.0))
    r = sm.simple_receiver("U2", "pad", c_in_f=3e-12, thresholds=None)
    assert r.thresholds is None and any("not judged" in a for a in r.subcircuit.assumptions)


def test_receiver_thresholds_resolve_for_an_ibis_receiver():
    """E-I1: the public resolver for a receiver's judging thresholds, an IBIS receiver included:
    the model's Vinl/Vinh cited from its file, replaced (and said) by thresholds the user entered;
    a simple receiver takes the entered ones; nothing entered and no model: None (not judged)."""
    from coppernicus.engine.si.ibis.parser import parse_ibis_file
    from coppernicus.project import SiThresholds
    ibis = parse_ibis_file(IBS)
    model = ibis.models["SYN_LVC33_DRV12"]
    th, notes = sm.receiver_thresholds(None, model=model, file=ibis.file, corner="typ")
    assert (th.vinl_v, th.vinh_v) == (0.8, 2.0) and th.vinh_source.kind == "ibis"
    user, notes = sm.receiver_thresholds(SiThresholds(vinl_v=0.7, vinh_v=1.9), model=model, file=ibis.file,
                                         corner="typ")
    assert (user.vinl_v, user.vinh_v) == (0.7, 1.9) and user.vinh_source.kind == "user"
    assert any("replace" in n for n in notes)
    preset, _ = sm.receiver_thresholds("jesd8_lvcmos33")
    vil, vih, _, _ = LOGIC_LEVELS[3.3]
    assert (preset.vinl_v, preset.vinh_v) == (vil, vih) and preset.vinh_source.kind == "preset"
    assert sm.receiver_thresholds(None) == (None, ())
    with pytest.raises(sm.SimpleModelError, match="file"):
        sm.receiver_thresholds(None, model=model)
