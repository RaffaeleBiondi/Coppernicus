"""Task 9b (0.7.0): IBIS models of ECL type as drivers and receivers, and [Diff Pin].

The driver is checked against a synthetic emitter follower known in closed form (``si_refs/ecl_truth.py``;
its IBIS text is generated there, every number invented):

* own load: each V-T table given back by the driver in the table's own fixture, within gate (a) of the CMOS
  models (``test_si_ibis_driver.GATE_A_SWING``), at every corner and edge;
* other loads: against the device itself. The gate, 1 % of the swing, holds because the device is what the
  driver assumes, a follower with a stiff base: it checks the method, not how close a real part is to it;
* the same circuit in ngspice, within the oracle's gate;
* the production path (``si solve``): the bias of the output described by the channel's shunt parts, and a
  channel without one refused, never solved to a plausible waveform.
"""

from __future__ import annotations

import csv
import dataclasses
import hashlib
from types import SimpleNamespace

import numpy as np
import pytest
from scipy.optimize import fsolve
from shapely.geometry import box
from si_ngspice import needs_ngspice, run_ngspice
from si_refs import ecl_truth as et
from test_si_ibis_driver import GATE_A_SWING, gate_a_error, run

from coppernicus.engine import synthetic as S
from coppernicus.engine.si import segmentation, solve, stimulus
from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.circuit import (
    Capacitor,
    CircuitError,
    Resistor,
    Subcircuit,
    TLine,
    VoltageSource,
    assemble,
)
from coppernicus.engine.si.ibis import driver as D
from coppernicus.engine.si.ibis import ecl as ECL
from coppernicus.engine.si.ibis import index_ibis_text, parse_ibis_text
from coppernicus.engine.si.spice_export import export_spice
from coppernicus.ibis_library import ENV_LIBRARY
from coppernicus.project import Project
from coppernicus.service import ServiceError, Session
from coppernicus.service import ibis as service_ibis
from coppernicus.service import si as service

OTHER_LOAD_SWING = 0.01             # against the device in a load the file does not hold
NGSPICE_SWING = 5e-3                # the oracle's own gate (test_si_ngspice_oracle.GATE_SWING)
TERM = {c: et.VCC_V[c] - 2.0 for c in et.CORNERS}


def model_of(**kw):
    return index_ibis_text(et.ibis_text(**kw).encode(), "invented_ecl.ibs").parse_model(et.MODEL)


@pytest.fixture(scope="module")
def ecl():
    return model_of()


def load(r_ohm: float, v_load_v: float, node: str = "pad") -> Subcircuit:
    if v_load_v == 0.0:
        return Subcircuit("L", "load", (node,), (), (Resistor("L.r", node, "0", r_ohm),))
    return Subcircuit("L", "load", (node,), ("L.v",),
                      (VoltageSource("L.V", "L.v", "0", v_load_v), Resistor("L.r", node, "L.v", r_ohm)))


# --------------------------------------------------------------------------------- the tables

def test_both_tables_refer_to_the_supply(ecl):
    """IBIS 8.0 section 6.1: Vtable = Vcc - Voutput for [Pullup] and [Pulldown] of an ECL model."""
    for c in et.CORNERS:
        b = D.resolve_buffer(ecl, c)
        assert b.ecl and b.pulldown_ref_v == b.pullup_ref_v == et.VCC_V[c] and not b.warnings
        v = np.linspace(et.VCC_V[c] - 2.1, et.VCC_V[c] - 0.6, 40)
        i = b.table_currents_a(v)
        for key, level in (("pullup", 1.0), ("pulldown", 0.0)):
            want = -et.follower_a(et.base_v(c, level) - v, c)
            assert np.abs(i[key] - want).max() < 2e-4             # the 20 mV rows' chords
        assert b.ecl_shift_v == pytest.approx(et.BASE_SWING_V[c], abs=1e-3)


def test_the_distance_between_the_tables_of_a_weak_output(ecl):
    """An output that never reaches 20 mA still has its two tables told apart."""
    b = D.resolve_buffer(ecl, "typ")
    v, i = b.pullup_v_a
    weak = (v, np.maximum(i, -8e-3)), (b.pulldown_v_a[0], np.maximum(b.pulldown_v_a[1], -8e-3))
    assert D._ecl_shift_v(*weak) == pytest.approx(b.ecl_shift_v, abs=2e-3)
    assert D._ecl_shift_v((v, 0.0 * i), weak[1]) == 0.0


def test_a_pulldown_reference_at_ground_is_not_used_and_said(ecl):
    m = dataclasses.replace(ecl, pulldown_reference_v=dataclasses.replace(
        ecl.pulldown_reference_v, typ=0.0, min=0.0, max=0.0))
    b = D.resolve_buffer(m, "typ")
    assert b.pulldown_ref_v == 4.0 and any("[Pulldown Reference] 0 V is not used" in w for w in b.warnings)
    assert D.resolve_buffer(model_of(pulldown_reference=False), "typ").warnings == ()


def test_a_pulldown_table_written_against_ground_is_refused():
    with pytest.raises(D.IbisDriverError, match="both relative to Vcc"):
        D.driver_model(model_of(pulldown_vs_ground=True), "typ")


def test_the_ramp_load_is_vcc_less_2_v_for_both_edges(ecl):
    b = D.resolve_buffer(ecl, "min")
    assert b.ramp_load_v("rising") == b.ramp_load_v("falling") == pytest.approx(1.7)
    for edge in D.EDGES:
        (src,) = [e for e in D.ramp_load("L", "pad", b, edge, 50.0).elements if isinstance(e, VoltageSource)]
        assert src.wave.level == pytest.approx(1.7)


# --------------------------------------------------------------------------------- the driver

@pytest.mark.parametrize("waveforms", [1, 2])
@pytest.mark.parametrize("corner", et.CORNERS)
def test_the_driver_gives_its_own_waveforms_back(corner, waveforms):
    m = model_of(waveforms=waveforms)
    for edge in D.EDGES:
        drv = D.ibis_driver("U1", "pad", m, corner, [(0.0, edge)])
        assert drv.reduced_accuracy and "emitter follower" in drv.reduced_accuracy_reasons[0]
        sw = getattr(drv.model, edge)
        assert sw.method == "follower" and sw.waveforms_used == waveforms
        assert sw.ramp_check is None or sw.ramp_check.consistent
        for w in (m.rising_waveforms if edge == "rising" else m.falling_waveforms):
            assert gate_a_error(drv, w, corner, 1e-12) <= GATE_A_SWING


@pytest.mark.parametrize("r_ohm, v_load", [(37.5, None), (100.0, None), (150.0, 0.0), (82.0, 1.6)])
@pytest.mark.parametrize("corner", et.CORNERS)
def test_the_driver_follows_the_device_into_other_loads(ecl, corner, r_ohm, v_load):
    v = TERM[corner] if v_load is None else v_load
    for edge in D.EDGES:
        drv = D.ibis_driver("U1", "pad", ecl, corner, [(0.0, edge)])
        res = run([drv.subcircuit, load(r_ohm, v)], 0.5e-12, 1e-9)
        want = et.waveform_v(res.times_s, corner, edge, r_ohm, v)
        err = np.abs(res.node_voltages_v["pad"] - want).max()
        assert err <= OTHER_LOAD_SWING * et.swing_v(corner, r_ohm, v)


def test_a_ramp_only_model_has_the_ramps_20_to_80_time():
    m = model_of(waveforms=0)
    drv = D.ibis_driver("U1", "pad", m, "typ", [(0.0, "rising")])
    assert drv.model.rising.method == "ramp" and "[Ramp] only" in drv.reduced_accuracy_reasons[0]
    res = run([drv.subcircuit, load(50.0, TERM["typ"])], 0.5e-12, 1e-9)
    v = res.node_voltages_v["pad"]
    f = (v - v[0]) / (v[-1] - v[0])
    t20, t80 = (res.times_s[int(np.argmax(f >= x))] for x in (0.2, 0.8))
    assert t80 - t20 == pytest.approx(m.ramp.dv_dt_r.typ.dt_s, rel=0.03)
    assert v[-1] - v[0] == pytest.approx(et.swing_v("typ"), rel=2e-3)


def test_swing_and_segmentation_see_an_ecl_output(ecl):
    """Its references are one voltage: the swing is that of its own test load, and the accuracy target's
    linear stand-in is not left out."""
    b = D.resolve_buffer(ecl, "typ")
    assert solve.ibis_swing_v(b) == pytest.approx(et.swing_v("typ"), rel=2e-3)
    drv = D.ibis_driver("U1", "pad", ecl, "typ", [(0.0, "rising")])
    c = assemble(("pad",), [drv.subcircuit, load(50.0, 2.0)], ("pad",))
    stand_ins = segmentation._driver_conductances(c, {})
    assert {node for node, _ in stand_ins} == {"pad"}
    g = [g for _, g in stand_ins]
    assert max(g) == pytest.approx(1.0 / et.RE_OHM["typ"], rel=0.05) and 0.0 < min(g) < max(g)


@needs_ngspice
def test_ngspice_gives_the_same_waveform(ecl):
    """Both edges through a package and a line into 50 ohm to the termination voltage."""
    pkg = D.LumpedPackage(0.05, 0.5e-9, 0.1e-12, "test")
    drv = D.ibis_driver("U1", "pad", ecl, "typ", [(0.1e-9, "rising"), (1.1e-9, "falling")], package=pkg)
    c = assemble(("pad", "far"), [drv.subcircuit, TLine("T", "pad", "far", 55.0, 150e-12),
                                  Capacitor("C", "far", "0", 0.5e-12), load(50.0, 2.0, "far")],
                 ("pad", "far"))
    h, stop = 0.5e-12, 2.2e-9
    res = tr.simulate(c, step_s=h, stop_s=stop)
    net = export_spice(c, step_s=h, stop_s=stop, step_points=True)
    raw = run_ngspice(net)
    for p in ("pad", "far"):
        spice = np.interp(res.times_s, raw.times_s, raw.node_v(net, p))
        assert np.abs(res.node_voltages_v[p] - spice).max() <= NGSPICE_SWING * et.swing_v("typ")


# --------------------------------------------------------------------------------- the bias

def bias_of(ecl, items, corner="typ"):
    model = D.driver_model(ecl, corner)
    c = assemble(("pad",), [model.element("U1", "pad", [(0.0, "rising")]).subcircuit, *items], ("pad",))
    return ECL.ecl_bias(c, "U1", "pad", model)


@pytest.mark.parametrize("r_ohm, v_load", [(50.0, 2.0), (150.0, 0.0)])
def test_the_bias_levels_are_the_devices_own(ecl, r_ohm, v_load):
    b = bias_of(ecl, [load(r_ohm, v_load)])
    assert b.v_open_v == pytest.approx(v_load, abs=1e-9)
    assert b.v_low_v == pytest.approx(et.dc_v("typ", 0.0, r_ohm, v_load), abs=2e-3)
    assert b.v_high_v == pytest.approx(et.dc_v("typ", 1.0, r_ohm, v_load), abs=2e-3)
    assert b.i_high_a > b.i_low_a > 0.0


def test_no_dc_path_is_refused_and_a_capacitor_is_not_one(ecl):
    with pytest.raises(ECL.EclBiasError, match="nothing on the line pulls its pin down"):
        bias_of(ecl, [Capacitor("C", "pad", "0", 1e-12)])


@pytest.mark.parametrize("v_load", [4.0, 3.2])
def test_a_load_that_only_pulls_up_is_refused(ecl, v_load):
    with pytest.raises(ECL.EclBiasError, match="does not pull its pin low enough"):
        bias_of(ecl, [load(50.0, v_load)])


def test_operating_point_of_a_linear_circuit():
    c = assemble(("pad",), [load(50.0, 2.0), Resistor("R", "pad", "0", 50.0)], ("pad",))
    assert tr.operating_point(c)["pad"] == pytest.approx(1.0, abs=1e-12)
    with pytest.raises(CircuitError):
        tr.operating_point(assemble(("pad",), [Capacitor("C", "pad", "0", 1e-12)], ("pad",)))


# --------------------------------------------------------------------------------- [Diff Pin]

def component(rows):
    f = parse_ibis_text(et.ibis_text(diff_rows=rows), "invented_ecl.ibs")
    return f.components[0], [d for d in f.diagnostics if d.code == "ibis_bad_diff_pin_row"]


def test_diff_pin_columns():
    """Section 5: NA delays are 0, tdelay_max NA the typ value; four columns have typ only."""
    comp, bad = component(["1 2 150mV -30ps -40ps NA", "3 4 NA 20ps"])
    a, b = comp.diff_pins
    assert not bad and (a.pin, a.inv_pin, a.vdiff_v) == ("1", "2", pytest.approx(0.15))
    assert [a.tdelay_s(c) for c in et.CORNERS] == pytest.approx([-30e-12, -40e-12, -30e-12], abs=1e-21)
    assert [b.tdelay_s(c) for c in ("typ", "max")] == pytest.approx([20e-12, 20e-12], rel=1e-9, abs=1e-21)
    assert comp.diff_pin("2") is a and comp.diff_pin("3") is b and comp.diff_pin("9") is None
    (na,) = component(["1 2 NA NA NA NA"])[0].diff_pins
    assert [na.tdelay_s(c) for c in et.CORNERS] == [0.0, 0.0, 0.0]


@pytest.mark.parametrize("row, why", [("1 2 NA", "3 columns"), ("1 2 NA x NA NA", "x"),
                                      ("1 9 NA NA", "[Pin]"),
                                      ("1 1 NA NA", "[Pin]"), ("2 3 NA NA", "already")])
def test_a_bad_diff_pin_row_is_a_warning_and_left_out(row, why):
    comp, (d,) = component([row] if why != "already" else ["1 2 NA NA", row])
    assert d.severity == "warning" and why in d.message
    assert len(comp.diff_pins) == (1 if why == "already" else 0)


# --------------------------------------------------------------------------------- production

NET, GND, VTT, VCC = S.Microstrip.NET, S.Microstrip.GND, "VTT", "VCC"


@pytest.fixture(scope="module", autouse=True)
def library(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(ENV_LIBRARY, str(tmp_path_factory.mktemp("library")))
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))
        folder = tmp_path_factory.mktemp("source")
        shas = {}
        for name, text in (("invented_ecl.ibs", et.ibis_text(diff_rows=("1 2 NA 25ps 20ps 30ps",))),
                           ("invented_io.ibs", et.ibis_text(model_type="I/O_ECL",
                                                            thresholds="Vinl = 2.5\nVinh = 2.8"))):
            (folder / name).write_text(text, encoding="ascii", newline="\n")
            service_ibis.import_ibis(folder / name)
            shas[name] = hashlib.sha256((folder / name).read_bytes()).hexdigest()
        yield {"folder": folder, "shas": shas}


def project(tmp_path, library, parts, *, file="invented_ecl.ibs", rx=("4", "eclin"), corners=("typ",)):
    """U1.1 -> 40 mm -> U2, with ``parts`` {ref: (ohm, other net, rail_v or None)} on the line."""
    g = S.Microstrip
    b = S.SyntheticBoard("si_ecl", S.si_stackup())
    b.square_pad("U1", "1", NET, g.X0, 0.0, g.PAD, value="CLOCK")
    b.square_pad("U2", rx[0], NET, g.X1, 0.0, g.PAD, value="RECEIVER")
    b.track(NET, S.F, g.W, (g.X0, 0.0), (g.X1, 0.0))
    b.zone(GND, S.IN1, box(*g.PLANE))
    shunt, layers = {}, ["In1.Cu"]
    for k, (ref, (ohm, other, rail)) in enumerate(parts.items()):
        x = 34.0 + 2.5 * k
        b.square_pad(ref, "1", NET, x, 0.0, g.PAD, value=f"{ohm:g}")
        b.square_pad(ref, "2", other, x, 1.5, g.PAD, value=f"{ohm:g}")
        if other == GND:
            layers = ["F.Cu", "In1.Cu"]
        else:                                          # copper of its own: the channel stops at a rail
            b.zone(other, S.F, box(x - 1.0, 1.2, x + 1.0, 2.5))
        shunt[ref] = {"resistance_ohm": ohm, "from_value": f"{ohm:g}", "confirmed": True,
                      **({} if rail is None else {"rail_v": rail})}
    S.save_snapshot(b.snapshot(), tmp_path / "board.kipi.json")
    ch = {"name": "CLK", "reference_nets": {x: [{"net": GND, "confirmed": True}] for x in layers},
          "driver": {"pin": "U1.1", "confirmed": True, "model": "m", "buffer": et.MODEL,
                     "corners": list(corners)},
          "receivers": [{"pin": f"U2.{rx[0]}", "confirmed": True, "model": "m", "buffer": rx[1]}],
          "stimulus": {"kind": "step", "delay_s": 0.1e-9, "stop_s": 6e-9}}
    if shunt:
        ch["shunt_parts"] = shunt
    data = {"board": "board.kipi.json", "si": {"channels": [ch], "models": [
        {"name": "m", "component": et.COMPONENT,
         "ibis": {"library": file, "sha256": library["shas"][file]}}]}}
    path = tmp_path / "p.coppernicus.yml"
    Project.from_dict(data, path).save(path)
    return path


def solved(path, **level):
    """The only channel's document, with the run's warnings and assumptions as "said"."""
    doc = service.solve_si(path, out_dir=path.parent / "out", **(level or {"super_quick": True}))
    (ch,) = doc["channels"]
    return {**ch, "said": str((doc["assumptions"], doc["warnings"], ch))}


def ends_v(doc, pin, corner):
    """The first voltage of ``pin`` and the mean of its last 2 ns (the line rings a little)."""
    with open(doc["waveform_csv"], encoding="utf-8") as f:
        data = [x for x in f if not x.startswith(("#", '"#'))]
    rows = [r for r in csv.DictReader(data) if r["corner"] == corner]
    t, v = (np.array([float(r[k]) for r in rows]) for k in ("time_s", f"{pin}_v"))
    return float(v[0]), float(v[t > t[-1] - 2e-9].mean())


BIASES = {"to_the_termination_voltage": ({"R1": (50.0, VTT, 2.0)}, 50.0, 2.0),
          "to_ground": ({"R1": (150.0, GND, None)}, 150.0, 0.0),
          "thevenin": ({"R1": (100.0, VCC, 4.0), "R2": (100.0, GND, None)}, 50.0, 2.0)}


@pytest.mark.parametrize("name", BIASES)
def test_the_shunt_parts_of_the_project_file_describe_the_bias(tmp_path, library, name):
    parts, r, v = BIASES[name]
    doc = solved(project(tmp_path, library, parts))
    want = [et.dc_v("typ", level, r, v) for level in (0.0, 1.0)]
    assert ends_v(doc, "U1.1", "typ") == pytest.approx(want, abs=0.01)
    drv = doc["model"]["driver"]
    levels = drv["corners"]["typ"]
    assert [levels["v_low_v"], levels["v_high_v"]] == pytest.approx(want, abs=3e-3)
    assert drv["diff_pin"] == {"pin": "1", "other_pin": "2", "non_inverting": True, "tdelay_s": {
        "typ": pytest.approx(25e-12, abs=1e-21), "min": pytest.approx(20e-12, abs=1e-21),
        "max": pytest.approx(30e-12, abs=1e-21)}}
    assert "ECL driver: its [Pullup] and [Pulldown] both refer to its supply" in doc["said"]


def test_every_corner_has_its_own_levels_and_a_fixed_rail_is_said(tmp_path, library):
    doc = solved(project(tmp_path, library, {"R1": (50.0, VTT, 1.7)}, corners=et.CORNERS))
    for c in et.CORNERS:
        want = [et.dc_v(c, level, 50.0, 1.7) for level in (0.0, 1.0)]
        assert ends_v(doc, "U1.1", c) == pytest.approx(want, abs=0.012)
    assert "VTT stays at 1.7 V" in doc["said"]


@pytest.mark.parametrize("parts", [{}, {"R1": (50.0, VCC, 4.0)}], ids=["none", "pull_up_only"])
def test_a_channel_that_does_not_bias_the_output_is_not_solved(tmp_path, library, parts):
    path = project(tmp_path, library, parts)
    with pytest.raises(ServiceError) as e:
        solved(path)
    assert e.value.code == "si_channel_blocked" and "ECL output" in str(e.value)
    assert "shunt_parts" in e.value.hint and "rail_v" in e.value.hint
    assert not list((tmp_path / "out").glob("*.csv"))


@pytest.mark.parametrize("file, rx", [("invented_ecl.ibs", ("4", "eclin")),
                                      ("invented_io.ibs", ("3", et.MODEL))],
                         ids=["Input_ECL", "I/O_ECL"])
def test_an_ecl_receiver_is_judged_by_its_vinl_and_vinh(tmp_path, library, file, rx):
    doc = solved(project(tmp_path, library, {"R1": (50.0, VTT, 2.0)}, file=file, rx=rx), quick=True)
    (r,) = doc["model"]["receivers"]
    th = r["corners"]["typ"]["thresholds"]
    assert (th["vinl_v"], th["vinh_v"]) == (2.5, 2.8) and "v_low_v" not in r["corners"]["typ"]
    judged = {v["item"]: v for v in doc["corners"]["typ"]["verdicts"] if v["limit"] is not None}
    assert {"levels_reached_v", "vil_crossings", "vih_crossings"} <= set(judged)
    assert judged["levels_reached_v"]["verdict"] == "pass"
    assert "[Model] Vinh" in judged["levels_reached_v"]["source"]["text"]


def test_drive_ends_hold_and_invert_an_ecl_driver(tmp_path, library):
    path = project(tmp_path, library, {"R1": (50.0, VTT, 2.0)})
    _, proj, board, _, (plan,), _, _ = service.load_channels(path, ["CLK"], Session())
    r = service.prepare_channel(board, proj, plan, service.project_stackup(board, proj, "p"),
                                service.project_settings(proj, super_quick=True), None,
                                service.default_cache(), 1, None, None)
    low, high = (et.dc_v("typ", x, 50.0, 2.0) for x in (0.0, 1.0))
    start = {}
    for drive, want in (("low", (low, low)), ("high", (high, high)), ("own", (low, high)),
                        ("inverted", (high, low))):
        ends, stim = service.drive_ends(r, "typ", drive, delay_s=30e-12)
        res = run([ends.driver.model("D", "pad"), load(50.0, 2.0)], 1e-12, 1.5e-9)
        v = res.node_voltages_v["pad"]
        assert (v[0], v[-1]) == pytest.approx(want, abs=5e-3)
        start[drive] = stim.edges[0][0] if stim.edges else None
    assert start["own"] == start["inverted"] == pytest.approx(0.13e-9, rel=1e-6, abs=0.0)


# --------------------------------------------------------------------- a pair's launch delay

def prepared(pin, ibis_pin, other, first, tdelay):
    return SimpleNamespace(
        ibis={"driver": {"diff_pin": {"pin": ibis_pin, "other_pin": other, "non_inverting": first,
                                      "tdelay_s": {"typ": tdelay}}}},
        channel=SimpleNamespace(driver=SimpleNamespace(pin=pin)))


def test_pair_launch_delays_follow_diff_pin():
    """tdelay is the non-inverting pin's delay after the inverting one, whichever of the two is P."""
    a, b = prepared("U1.1", "1", "2", True, 25e-12), prepared("U1.2", "2", "1", False, 25e-12)
    assert service.pair_launch_delays(a, b, "typ") == (25e-12, 0.0, [])
    p, n, (note,) = service.pair_launch_delays(b, a, "typ")
    assert (p, n) == (0.0, 25e-12) and "inverting pin" in note
    early = [prepared("U1.1", "1", "2", True, -5e-12), prepared("U1.2", "2", "1", False, -5e-12)]
    assert service.pair_launch_delays(*early, "typ")[:2] == (0.0, 5e-12)
    other = prepared("U1.3", "3", "4", True, 25e-12)
    p, n, (note,) = service.pair_launch_delays(a, other, "typ")
    assert (p, n) == (0.0, 0.0) and "not the two pins" in note
    simple = SimpleNamespace(ibis=None, channel=a.channel)
    assert service.pair_launch_delays(simple, simple, "typ") == (0.0, 0.0, [])


def test_delayed_moves_edges_and_points():
    s = stimulus.step(edge_10_90_s=1e-10, t0_s=1e-10, stop_s=2e-9)
    d = stimulus.delayed(s, 5e-11)
    assert [t for t, _ in d.edges] == pytest.approx([t + 5e-11 for t, _ in s.edges], abs=1e-21)
    t = np.linspace(0.0, 1.5e-9, 200)
    assert d.pwl.at(t + 5e-11) == pytest.approx(s.pwl.at(t), abs=1e-9)
    assert stimulus.delayed(s, 0.0) is s
    with pytest.raises(stimulus.StimulusError):
        stimulus.delayed(s, -1e-12)


def test_inspect_uses_the_ecl_models_and_lists_the_pairs(library):
    doc = service_ibis.ibis_inspect(library["folder"] / "invented_ecl.ibs")
    models = {m["name"]: m for m in doc["models"]}
    assert not any(m["unsupported"] or m["error"] for m in models.values())
    reasons = models[et.MODEL]["corners"]["typ"]["reduced_accuracy_reasons"]
    assert reasons and all("emitter follower" in r for r in reasons)
    used = [k["keyword"].lower() for k in doc["keywords_used"]]
    assert any("diff pin" in k for k in used)
    (comp,) = doc["components"]
    (pair,) = comp["diff_pins"]
    assert (pair["pin"], pair["inv_pin"], pair["tdelay_typ_s"]) == (
        "1", "2", pytest.approx(25e-12, abs=1e-21))


# --------------------------------------------------------------------- two ECL outputs as a pair

def pair_project(tmp_path, library, pull_ohm, *, across=False, file="invented_ecl.ibs", swapped=False,
                 pitch=0.7):
    """U1.1 and U1.2 -> 40 mm side by side -> U2.4 and U3.4, each line with ``pull_ohm`` to ground;
    ``across``: R9, 100 ohm, between them."""
    g, layers = S.Microstrip, ["F.Cu", "In1.Cu"]
    b = S.SyntheticBoard("si_ecl_pair", S.si_stackup())
    channels = []
    for k, (net, y) in enumerate((("A", 0.0), ("B", pitch)), start=1):
        b.square_pad("U1", str(k), net, g.X0, y, 0.3, value="CLOCK")
        b.square_pad(f"U{k + 1}", "4", net, g.X1, y, 0.3, value="RECEIVER")
        b.track(net, S.F, 0.2, (g.X0, y), (g.X1, y))
        b.square_pad(f"R{k}", "1", net, 34.0, y, 0.3, value=f"{pull_ohm:g}")
        b.square_pad(f"R{k}", "2", GND, 34.0, y + (2 * k - 3) * 1.5, 0.3, value=f"{pull_ohm:g}")
        if across:
            b.square_pad("R9", str(k), net, 37.0, y, 0.3, value="100")
        channels.append({
            "name": net, "nets": [net],
            "reference_nets": {x: [{"net": GND, "confirmed": True}] for x in layers},
            "driver": {"pin": f"U1.{k}", "confirmed": True, "model": "m", "buffer": et.MODEL,
                       "corners": ["typ"]},
            "receivers": [{"pin": f"U{k + 1}.4", "confirmed": True, "simple": {"c_in_f": 0.0}}],
            "shunt_parts": {f"R{k}": {"resistance_ohm": pull_ohm, "from_value": f"{pull_ohm:g}",
                                      "confirmed": True}},
            "stimulus": {"kind": "step", "delay_s": 0.1e-9, "stop_s": 6e-9}})
    b.zone(GND, S.IN1, box(*g.PLANE))
    S.save_snapshot(b.snapshot(), tmp_path / "board.kipi.json")
    r9 = {"R9": {"resistance_ohm": 100.0, "from_value": "100", "confirmed": True}} if across else {}
    p, n = ("B", "A") if swapped else ("A", "B")
    path = tmp_path / "p.coppernicus.yml"
    Project.from_dict({"board": "board.kipi.json", "si": {
        "channels": channels,
        "pairs": [{"name": "CK", "p": p, "n": n, "confirmed": True, "across_parts": r9}],
        "models": [{"name": "m", "component": et.COMPONENT,
                    "ibis": {"library": file, "sha256": library["shas"][file]}}]}}, path).save(path)
    return path


def solved_pair(path, **kw):
    from coppernicus.service.si_pair import solve_pair
    held = service.SiHeld()
    doc = solve_pair(path, out_dir=path.parent / "out", quick=True, workers=1, held=held, **kw)
    return doc["pairs"][0], held


def pair_levels_v(pull_ohm, across_ohm):
    """(low, high) of the two followers, one low, one high, each on ``pull_ohm``, joined by the resistor."""
    def excess(v):                                                 # what the two nodes lack (A)
        joined = (v[1] - v[0]) / across_ohm
        return [float(et.follower_a(et.base_v("typ", x) - v[k], "typ")) - v[k] / pull_ohm + s * joined
                for k, x, s in ((0, 0.0, 1.0), (1, 1.0, -1.0))]
    start = [et.dc_v("typ", x, pull_ohm, 0.0) for x in (0.0, 1.0)]
    return fsolve(excess, start, xtol=1e-12)


@pytest.mark.parametrize("swapped", [False, True])
def test_an_ecl_pair_launches_as_its_diff_pin_says(tmp_path, library, swapped):
    """Pin 1 starts 25 ps after pin 2. The same buffer in a file without that delay gives the skew of the
    buffer alone; the two differ by the 25 ps, whichever pin is P. The lines are 2.5 mm apart: nearer ones
    pull each other's edges together, and less of the delay arrives (18 ps at 0.5 mm, 23 ps at 1 mm)."""
    skew = {}
    for file in ("invented_ecl.ibs", "invented_io.ibs"):
        folder = tmp_path / file
        folder.mkdir()
        pair, _ = solved_pair(pair_project(folder, library, 150.0, file=file, swapped=swapped, pitch=2.5))
        c = pair["corners"]["typ"]
        skew[file] = c["receivers"][0]["skew_n_minus_p_s"], c["launch_delay_p_s"], c["launch_delay_n_s"]
    late, none = skew.values()
    assert late[1:] == pytest.approx((0.0, 25e-12) if swapped else (25e-12, 0.0), rel=1e-9, abs=1e-21)
    assert none[1:] == (0.0, 0.0)
    assert late[0] - none[0] == pytest.approx(25e-12 if swapped else -25e-12, abs=1e-12)


def test_the_levels_of_an_ecl_pair_are_those_with_the_part_across(tmp_path, library):
    path = pair_project(tmp_path, library, 150.0, across=True)
    pair, held = solved_pair(path)
    low, high = pair_levels_v(150.0, 100.0)
    alone = [et.dc_v("typ", x, 150.0, 0.0) for x in (0.0, 1.0)]
    assert low > alone[0] + 0.02                                         # the high side lifts the low one
    (wave,) = held.waves["CK"]
    assert [wave.voltages_v[x][0] for x in ("U1.1", "U1.2")] == pytest.approx([low, high], abs=3e-3)
    assert [wave.voltages_v[x][-1] for x in ("U1.1", "U1.2")] == pytest.approx([high, low], abs=0.01)


def test_an_ecl_output_cut_off_by_its_pairs_part_is_refused(tmp_path, library):
    """600 ohm to ground bias each line alone; with 100 ohm across, the high output alone feeds both."""
    (tmp_path / "alone").mkdir()
    pair, _ = solved_pair(pair_project(tmp_path / "alone", library, 600.0))
    assert pair["corners"]["typ"]["receivers"]
    path = pair_project(tmp_path, library, 600.0, across=True)
    with pytest.raises(ServiceError, match="is cut off when it is low and the pair's other") as e:
        solved_pair(path)
    assert e.value.code == "si_channel_blocked"
    pair, _ = solved_pair(path, extract_only=True)
    assert pair["profile"][0]["zdiff_ohm"] > 0.0


def test_a_listed_pairs_lines_keep_their_diff_pin_delay_as_aggressors():
    from types import SimpleNamespace

    from coppernicus.service import si_crosstalk as SC

    def line(pin, other, first):
        return SimpleNamespace(
            channel=SimpleNamespace(driver=SimpleNamespace(pin=f"U1.{pin}")),
            ibis={"driver": {"diff_pin": {"pin": pin, "other_pin": other, "non_inverting": first,
                                          "tdelay_s": {"typ": 25e-12}}}})
    lines = {"V": SimpleNamespace(ibis=None), "A": line("1", "2", True), "B": line("2", "1", False)}
    spec = SC.RunSpec("typ", "low", "fixed", (SC.Move("A", "rise", 1e-10), SC.Move("B", "fall", 1e-10)))
    delays = [[m.delay_s for m in SC._Circuits(lines, None, 0.0, ("V",), (), pairs).members(spec)]
              for pairs in ((("A", "B"),), ())]
    assert delays[0] == pytest.approx([0.0, 1.25e-10, 1e-10], rel=1e-9, abs=1e-21)
    assert delays[1] == [0.0, 1e-10, 1e-10]
