"""Task 3.3 gates: the IBIS production path of ``si solve`` (spec D8, D9, D12, D15, E4 M3).

A channel's driver and receivers name ``si.models`` entries; the service resolves them in the user's
IBIS library (``ibis_library.resolve_project_models``), parses exactly the bytes ``read_verified``
returns, assembles each pin (Task 3.2's ``assemble_pin``: buffer, package, thresholds) and builds Task
0.4b's ``ibis_driver`` / ``ibis_receiver`` into Task 2.1's builder, at the corners typ, min and max by
default (D9). The synthetic file (``tests/data/ibis``, from ``tests/si_refs/ibis_truth.py``) is
imported into a temporary library (``COPPERNICUS_IBIS_LIBRARY``), never the user's.

Gates (owner-approved, brief 3.3):

* Integration identity: the production waveform equals the direct 0.4b circuit of the same channel
  (the file parsed straight from ``tests/data``, ``ibis_driver`` / ``ibis_receiver`` with a package
  stated from the truth's [Package] values paired by magnitude, the same 2.1 builder, simulated at
  the document's step) within 1e-9 of the swing: the same circuit, so the same arithmetic (GC9's
  exact-by-construction tolerance).
* The synthetic model into its own fixture through the production path meets the approved 0.4b gate
  (a) (``test_si_ibis_driver.GATE_A_SWING`` with its ``gate_a_error``, cited, not restated), at the
  die: the waveform tables exclude the package (IBIS 8.0 section 6.1), so the driver model the
  production path builds drives the fixture without it, as in 0.4b.
* Edge-rate ordering across corners follows the truth's [Ramp] (ordering only).
* Private (``COPPERNICUS_PRIVATE_IBIS``): in ``test_si_ibis_driver.py`` (the 0.4b private file).
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from pathlib import Path

import numpy as np
import pytest
import yaml
from shapely.geometry import box
from si_refs import ibis_truth as it
from test_si_ibis_driver import GATE_A_SWING, gate_a_error

from coppernicus.engine import synthetic as S
from coppernicus.engine.si import build as B
from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.ibis import index_ibis_file
from coppernicus.engine.si.ibis.driver import LumpedPackage, ibis_driver, ibis_receiver
from coppernicus.engine.si.stimulus import build_stimulus
from coppernicus.ibis_library import ENV_LIBRARY
from coppernicus.project import Project
from coppernicus.service import ServiceError
from coppernicus.service import ibis as service_ibis
from coppernicus.service import si as service
from coppernicus.service.convert import SIG_DIGITS

EXACT = 1e-9        # GC9: exact-by-construction identities: 1e-9 relative (here of the swing)
# A computed value read back from the JSON document: it is rounded to SIG_DIGITS significant digits
# (service.convert), so it is within half a unit of the last digit, relative to itself (3.4 ruling 2).
DOC_REL = 0.5 * 10.0 ** (1 - SIG_DIGITS)

ROOT = Path(__file__).resolve().parents[1]
IBS_SRC = it.DATA_DIR / it.IBS_FILE_NAME
PKG_SRC = it.DATA_DIR / it.PKG_FILE_NAME
DRV12, DRV8, COMP = it.MODEL_WAVEFORMS, it.MODEL_RAMP_ONLY, it.COMPONENT_NAME
TRUTH = it.MODELS[DRV12]
PAD = "A2"                         # a [Pin] row without R/L/C: its package is [Package], paired per corner
T0_S = 0.1e-9                      # the step's edge
EXAMPLES = ROOT / "examples" / "si"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ------------------------------------------------------------------------------- set-up

@pytest.fixture(scope="module")
def library(tmp_path_factory):
    """A temporary IBIS library holding the synthetic .ibs and its .pkg (imported, as a user does)."""
    folder = tmp_path_factory.mktemp("ibis-production") / "library"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(ENV_LIBRARY, str(folder))
        doc = service_ibis.import_ibis(IBS_SRC)
        yield {"folder": folder, "doc": doc}


@pytest.fixture(autouse=True)
def _library_and_cache(library, tmp_path_factory, monkeypatch):
    monkeypatch.setenv(ENV_LIBRARY, str(library["folder"]))
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))


def ibis_board(pad: str = PAD):
    """The microstrip of the SI tests (U1 -> 40 mm of F.Cu over a GND plane on In1.Cu -> U2) with each
    end's pad numbered like a [Pin] row of the synthetic component."""
    g = S.Microstrip
    b = S.SyntheticBoard("si_ibis", S.si_stackup())
    b.square_pad("U1", pad, g.NET, g.X0, 0.0, g.PAD, value="DRIVER")
    b.square_pad("U2", pad, g.NET, g.X1, 0.0, g.PAD, value="RECEIVER")
    b.track(g.NET, S.F, g.W, (g.X0, 0.0), (g.X1, 0.0))
    b.zone(g.GND, S.IN1, box(*g.PLANE))
    return b.snapshot()


def model_entry(name: str = "io", *, package: bool = False, sha: str = "", package_model: str = "") -> dict:
    entry = {"name": name, "ibis": {"library": IBS_SRC.name, "sha256": sha or sha256(IBS_SRC)},
             "component": COMP}
    if package or package_model:
        entry["package"] = {"model": package_model or it.PACKAGE_MODEL_NAME}
        if package:
            entry["package"]["pkg"] = {"library": PKG_SRC.name, "sha256": sha256(PKG_SRC)}
    return entry


def io_channel(name: str = "IO", *, model: str = "io", driver_buffer: str = DRV12,
               receiver_buffer: str = DRV12, thresholds=None, limits=None, corners=None,
               stimulus=None, pad: str = PAD) -> dict:
    rx = {"pin": f"U2.{pad}", "confirmed": True, "model": model, "buffer": receiver_buffer}
    if thresholds is not None:
        rx["thresholds"] = thresholds
    drv = {"pin": f"U1.{pad}", "confirmed": True, "model": model, "buffer": driver_buffer}
    if corners is not None:
        drv["corners"] = list(corners)
    ch = {"name": name, "reference_nets": {"In1.Cu": [{"net": "GND", "confirmed": True}]},
          "driver": drv, "receivers": [rx],
          "stimulus": stimulus or {"kind": "step", "delay_s": T0_S, "stop_s": 3e-9}}
    if limits is not None:
        ch["limits"] = limits
    return ch


def simple_channel(name: str = "SIMPLE", pad: str = PAD) -> dict:
    return {"name": name, "reference_nets": {"In1.Cu": [{"net": "GND", "confirmed": True}]},
            "driver": {"pin": f"U1.{pad}", "confirmed": True,
                       "simple": {"r_out_ohm": 20.0, "v_high_v": 3.3, "edge_10_90_s": 100e-12}},
            "receivers": [{"pin": f"U2.{pad}", "confirmed": True, "simple": {"c_in_f": 0.0},
                           "thresholds": "jesd8_lvcmos33"}],
            "stimulus": {"kind": "step", "delay_s": T0_S, "stop_s": 3e-9},
            "limits": {"overshoot_v": 2.0, "delay_max_s": 1e-9}}


def write_project(folder: Path, channels, models=None, *, name: str = "p", pad: str = PAD) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    board = folder / "board.kipi.json"
    if not board.exists():
        S.save_snapshot(ibis_board(pad), board)
    data = {"board": board.name, "si": {"models": models if models is not None else [model_entry()],
                                        "channels": channels}}
    path = folder / f"{name}.coppernicus.yml"
    Project.from_dict(data, path).save(path)
    return path


def solve(path: Path, **kw) -> dict:
    kw.setdefault("out_dir", path.parent / "out")
    return service.solve_si(path, **kw)


def waves(channel_doc: dict, corner: str):
    """(t_s, {pin: v_v}) of one corner from the channel's waveform CSV (full precision)."""
    with open(channel_doc["waveform_csv"], encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["corner"] == corner]
    t = np.array([float(r["time_s"]) for r in rows])
    pins = [k[:-2] for k in rows[0] if k.endswith("_v")]
    return t, {p: np.array([float(r[f"{p}_v"]) for r in rows]) for p in pins}


@pytest.fixture(scope="module")
def solved(library, tmp_path_factory):
    """The channel IO (the synthetic DRV12 driving the microstrip into a DRV12 receiver) solved at its
    default corners, no package model named (the [Package] of the file, paired by magnitude)."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(ENV_LIBRARY, str(library["folder"]))
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))
        path = write_project(tmp_path_factory.mktemp("solved"), [io_channel(limits={"delay_max_s": 1e-9})])
        doc = solve(path)
        yield path, doc


def paired(quantity: str, corner: str) -> float:
    """The truth's [Package] value of ``quantity`` at ``corner`` paired by magnitude (Step D review I
    ruling: the min corner takes the larger column, the max corner the smaller, typ the typ)."""
    v = it.PACKAGE_RLC[quantity]
    big, small = max(v["min"], v["max"]), min(v["min"], v["max"])
    return {"typ": v["typ"], "min": big, "max": small}[corner]


def file_ramp_t_r(model, corner: str) -> float:
    """The parsed file's [Ramp] at ``corner``: the shorter 20-80 % time of the two edges / 0.6."""
    return min(getattr(getattr(model.ramp, f"dv_dt_{e}"), corner).dt_s for e in ("r", "f")) / 0.6


# --------------------------------------------------------------------------- the gates

@pytest.mark.parametrize("corner", it.CORNERS)
def test_gate_production_waveform_equals_the_direct_0_4b_circuit(solved, corner, si_row):
    """Integration identity (module docstring): the waves CSV of the production solve against the
    channel rebuilt from the 0.4b and 2.1 functions alone (the file read from tests/data, the package
    stated from the truth's [Package] paired by magnitude, the C_comp pairing the driver's own), simulated
    at the production's accepted step to the CSV's last time: max difference <= 1e-9 of the swing at the
    driver's pad and the receiver's die. The step is the CSV's first time step (its times are full
    precision, the first 0): the document's ``step_s`` is rounded to 7 significant digits (within DOC_REL
    of itself, checked), so simulating at it held only while the step had 7 digits (Step E fix wave W:
    the doc-float pass)."""
    path, doc = solved
    (ch,) = doc["channels"]
    assert ch["verdict"] != "error", ch.get("error")
    proj = Project.load(path)
    sch = proj.si.channel("IO")
    index = index_ibis_file(IBS_SRC)                      # not the library: the direct path
    model = index.parse_model(DRV12)
    t_r = min(file_ramp_t_r(model, c) for c in it.CORNERS)
    package = LumpedPackage(paired("r_pkg_ohm", corner), paired("l_pkg_h", corner), paired("c_pkg_f", corner),
                            "the truth's [Package] paired by magnitude")
    stim = build_stimulus(sch.stimulus, ramp_0_100_s=file_ramp_t_r(model, corner))
    board = service.Session()._open_project(path)[3].board
    stackup, settings = service.project_stackup(board, proj, path.name), service.project_settings(proj)
    pct = proj.si.options.waveform_error_pct_of_swing
    inputs = B.channel_inputs(board, sch, stackup, settings=settings, cache=service.default_cache(),
                              window_mm=proj.si.options.window_mm, workers=1, t_r_s=t_r,
                              waveform_error_pct_of_swing=pct)

    def drv(name, node):
        return ibis_driver(name, node, model, corner, stim.edges, package=package).subcircuit

    def rx(name, node):
        return ibis_receiver(name, node, model, corner, package=package).subcircuit
    ends = B.ChannelEnds(B.ChannelEnd(sch.driver.pin, drv), (B.ChannelEnd(sch.receivers[0].pin, rx),),
                         rise_s=t_r)
    built = B.build_channel(inputs, ends=ends, copper_temp_c=proj.si_copper_temp_c()[0],
                            waveform_error_pct_of_swing=pct)
    assert not built.blocked
    t, v = waves(ch, corner)
    assert t[0] == 0.0
    step = float(t[1])                                     # the production's own step, full precision
    doc_step = ch["corners"][corner]["step_s"]
    assert doc_step == pytest.approx(step, rel=0.0, abs=DOC_REL * step)      # the document's, rounded
    direct = tr.simulate(built.circuit, step_s=step, stop_s=float(t[-1]))
    assert len(direct.times_s) == len(t)
    swing = it.VCC_V[corner]
    worst = max(float(np.abs(direct.node_voltages_v[built.probes[pin]] - v[pin]).max())
                for pin in built.probes)
    print(f"\nidentity {corner}: max |production - direct| = {worst:.3e} V ({worst / swing:.3e} of the "
          "swing)")
    assert set(built.probes) == set(v)
    si_row("3.3-identity", worst, EXACT * swing, case=corner)
    assert worst <= EXACT * swing


@pytest.mark.parametrize("fixture", [0, 1])
@pytest.mark.parametrize("edge", it.EDGES)
@pytest.mark.parametrize("corner", it.CORNERS)
def test_gate_synthetic_driver_into_its_own_fixture_through_the_production_path(library, tmp_path, corner,
                                                                                 edge, fixture, si_row):
    """0.4b gate (a), cited (``test_si_ibis_driver``): the driver model the production path builds
    (library resolve, the verified bytes parsed, the pin assembled at the corner) reproduces each of its
    own waveform tables into the table's fixture within GATE_A_SWING of the table's swing (h = 1 ps), at
    the die (module docstring)."""
    path = write_project(tmp_path, [io_channel()])
    proj = Project.load(path)
    files = service.ibis_files(proj, ["io"], project_dir=path.parent)["io"]
    end = service._ibis_end(files, f"U1.{PAD}", DRV12, corner, role="driver")
    driver = end.driver.element("U1", "pad", [(0.0, edge)])
    model = end.assembled.model
    w = (model.rising_waveforms if edge == "rising" else model.falling_waveforms)[fixture]
    err = gate_a_error(driver, w, corner, 1e-12)
    print(f"\nproduction gate (a) {corner} {edge} fixture {fixture}: {err:.3e} of swing")
    si_row("3.3-gate-a", err, GATE_A_SWING, case=f"{corner}, both edges and fixtures")
    assert err <= GATE_A_SWING


def test_gate_edge_rate_ordering_across_corners_follows_the_truth_ramp(solved, si_row):
    """The corners' edges, fastest to slowest, in the order of the truth's [Ramp] 20-80 % times (ordering
    only): the production t_r of each corner and the 10-90 % rise time measured at the driver's pad."""
    si_row("3.3-corner-order", case="max, typ, min")
    _, doc = solved
    (ch,) = doc["channels"]
    truth = {c: min(TRUTH.ramp(e, c).dt_s for e in it.EDGES) for c in it.CORNERS}
    order = sorted(it.CORNERS, key=truth.get)
    drv = ch["model"]["driver"]
    t_r = {c: drv["corners"][c]["t_r_s"] for c in it.CORNERS}
    assert sorted(it.CORNERS, key=t_r.get) == order
    pin = drv["pin"]
    rise = {c: ch["corners"][c]["probes"][pin]["edges"][0]["rise_time_s"] for c in it.CORNERS}
    assert sorted(it.CORNERS, key=rise.get) == sorted(it.CORNERS, key=lambda c: TRUTH.ramp("rising", c).dt_s)
    assert order == ["max", "typ", "min"]


# ------------------------------------------------------------------- corners, pairing, rule D

def test_default_corners_pair_c_comp_and_package_by_magnitude(solved):
    """D9: typ, min, max by default. C_comp and [Package] paired by magnitude (spec sec. 9, Step D review
    I): the min (slow/weak) corner takes the larger column, the max (fast/strong) the smaller, typ the
    typ; against the truth's columns (exact: parsed values of 3-4 significant digits, unchanged by the
    document's 7-digit rounding; EXACT relative with no absolute floor, so a min/max swap at the pF scale
    fails: Step E fix M4)."""
    _, doc = solved
    (ch,) = doc["channels"]
    assert list(ch["corners"]) == list(it.CORNERS)
    for role in ("driver", "receiver"):
        end = ch["model"]["driver"] if role == "driver" else ch["model"]["receivers"][0]
        for c in it.CORNERS:
            e = end["corners"][c]
            assert e["c_comp_f"] == pytest.approx(TRUTH.c_comp_f(c), rel=EXACT, abs=0.0)
            assert e["package"]["r_ohm"] == pytest.approx(paired("r_pkg_ohm", c), rel=EXACT, abs=0.0)
            assert e["package"]["l_h"] == pytest.approx(paired("l_pkg_h", c), rel=EXACT, abs=0.0)
            assert e["package"]["c_f"] == pytest.approx(paired("c_pkg_f", c), rel=EXACT, abs=0.0)
    words = " ".join(doc["assumptions"])
    assert "by magnitude" in words and "C_comp" in words


def test_the_solve_labels_each_corners_own_element_notes(solved):
    """FX-I ruling 3: the solve document keeps every corner's element notes, each once, labelled with the
    corner(s) whose run it describes ("min corner: ..."), as the export labels its own corner's; a note
    every corner shares stays unlabelled. Exact: the C_comp values are the file's 3-4 digit columns."""
    _, doc = solved
    for c in it.CORNERS:
        mine = [a for a in doc["assumptions"] if "(ibis_" in a and f"c_comp {TRUTH.c_comp_f(c):g} F" in a]
        assert len(mine) == 2 and all(a.startswith(f"{c} corner: ") for a in mine), (c, mine)   # driver, rx
    c_notes = [a for a in doc["assumptions"] if "(ibis_" in a and "c_comp " in a]
    assert len(c_notes) == 2 * len(it.CORNERS)
    assert len(doc["assumptions"]) == len(set(doc["assumptions"]))
    label = re.compile(r"^(typ|min|max)(, (typ|min|max))* corners?: ")
    plain = {a for a in doc["assumptions"] if not label.match(a)}
    assert any("by magnitude" in a for a in plain)                 # shared by every corner: unlabelled
    assert not any(label.match(a) and a.startswith("typ, min, max") for a in doc["assumptions"])


def test_t_r_swing_and_rule_d_per_corner(solved):
    """Per corner: t_r = the file's [Ramp] shorter 20-80 % time / 0.6 (extract.ramp_time_0_100_s), the
    swing the corner's [Voltage Range] (the truth's Vcc); rule D: the step accepted once on the corner
    with the shortest edge (max) and reused at the others (stated). Tolerances: t_r is computed (a
    division), so the document's rounding bound DOC_REL; the swing is the file's 3-4 digit values
    (exact after the rounding), EXACT."""
    _, doc = solved
    (ch,) = doc["channels"]
    model = index_ibis_file(IBS_SRC).parse_model(DRV12)
    for c in it.CORNERS:
        e = ch["model"]["driver"]["corners"][c]
        assert e["t_r_s"] == pytest.approx(file_ramp_t_r(model, c), rel=DOC_REL, abs=0.0)   # computed
        assert e["v_high_v"] - e["v_low_v"] == pytest.approx(it.VCC_V[c], rel=EXACT, abs=0.0)
        assert e["swing_v"] == pytest.approx(it.VCC_V[c], rel=EXACT, abs=0.0)
    corners = ch["corners"]
    assert corners["max"]["reused"] is False and corners["typ"]["reused"] and corners["min"]["reused"]
    assert ch["stimulus"]["t_r_s"] == pytest.approx(file_ramp_t_r(model, "max"), rel=DOC_REL, abs=0.0)
    assert any("shortest edge" in a and "reused" in a for a in doc["assumptions"])
    assert not any("[Ramp] dV/dt" in w and " is NA " in w for w in doc["warnings"])   # fix M1: none NA


RAMP_F_LINE = "dV/dt_f   1.285502/229.641p       1.054183/345.161p       1.492541/158.763p"
RAMP_R_LINE = "dV/dt_r   1.185982/263.428p       0.946081/395.966p       1.403273/181.844p"


@pytest.mark.parametrize("edges", ["f", "rf"], ids=["one_edge", "both_edges"])
def test_a_ramp_edge_na_at_a_corner_is_warned_naming_the_corner_and_the_edge(edges, tmp_path, monkeypatch):
    """Step E fix M1 (review I M1): the synthetic file with SYN_LVC33_DRV12's [Ramp] dV/dt_f (and, in the
    second case, dV/dt_r too) NA in its min and max columns (a copy in a temporary library of its own;
    the .pkg beside it): the solve warns once per corner, naming the corner and the edge(s); typ, whose
    columns are there, is not named. Both NA: t_r at that corner comes from the full-swing V-T tables,
    as the warning says (the corner's t_r note names them) and the channel still solves."""
    src = tmp_path / "src"
    src.mkdir()
    text = IBS_SRC.read_bytes().decode("ascii")
    assert text.count(RAMP_F_LINE) == 1 and text.count(RAMP_R_LINE) == 1
    text = text.replace(RAMP_F_LINE, "dV/dt_f   1.285502/229.641p       NA  NA")
    if "r" in edges:
        text = text.replace(RAMP_R_LINE, "dV/dt_r   1.185982/263.428p       NA  NA")
    (src / IBS_SRC.name).write_bytes(text.encode("ascii"))
    (src / PKG_SRC.name).write_bytes(PKG_SRC.read_bytes())
    monkeypatch.setenv(ENV_LIBRARY, str(tmp_path / "library"))
    service_ibis.import_ibis(src / IBS_SRC.name)
    path = write_project(tmp_path / "p", [io_channel(corners=["typ", "min", "max"])],
                         [model_entry(sha=sha256(src / IBS_SRC.name))])
    doc = solve(path)
    (ch,) = doc["channels"]
    assert ch["verdict"] != "error", ch.get("error")
    key = "[Ramp] dV/dt_f is NA" if edges == "f" else "[Ramp] dV/dt_r and dV/dt_f are both NA"
    said = [w for w in doc["warnings"] if key in w]
    assert len(said) == 2, said
    for corner in ("min", "max"):
        assert sum(f"at the {corner} corner" in w for w in said) == 1, (corner, said)
    assert not any("at the typ corner" in w for w in said)
    assert all(f"driver U1.{PAD}" in w for w in said)
    if edges == "f":
        assert all("V-T tables are not consulted" in w for w in said)
    else:
        assert all("full-swing V-T tables" in w for w in said)
        notes = {c: ch["model"]["driver"]["corners"][c]["t_r_note"] for c in ("typ", "min", "max")}
        assert "[Ramp] dV/dt_f typ" in notes["typ"], notes
        for c in ("min", "max"):
            assert f"V-T table {c} " in notes[c] and "the full-swing table" in notes[c], notes


def test_thresholds_and_overshoot_cite_the_file(solved):
    """D8: the receiver's Vinh/Vinl come from its model ([Model Spec] overrides [Model]) and its
    [Model Spec] S_overshoot limits judge the peaks; each verdict cites file, model and keyword."""
    _, doc = solved
    (ch,) = doc["channels"]
    rx = ch["model"]["receivers"][0]["pin"]
    for c in it.CORNERS:
        entries = [v for v in ch["corners"][c]["verdicts"] if v["probe"] == rx]
        level = next(v for v in entries if v["item"] == "levels_reached_v")
        src = level["source"]
        assert (src["kind"], src["file"], src["model"]) == ("ibis", IBS_SRC.name, DRV12)
        assert src["keyword"] == "[Model Spec] Vinh"
        assert level["limit"] == pytest.approx(2.0, rel=EXACT, abs=0.0)
        peak = next(v for v in entries if v["item"] == "v_max_v")
        assert peak["source"]["keyword"] == "[Model Spec] S_overshoot_high"
        s_high = {"typ": 3.85, "min": 3.685, "max": 4.015}[c]       # the file's values (exact)
        assert peak["limit"] == pytest.approx(s_high, rel=EXACT, abs=0.0)


def test_receiver_without_vinh_vinl_is_not_judged_unless_the_user_sets_thresholds(tmp_path):
    """D8 refinement: DRV8 has no Vinl/Vinh: its levels are not judged (the 0.8/2.0 V default is not
    manufacturer data); a JESD8 preset the user sets judges them, citing the preset."""
    path = write_project(tmp_path / "a", [io_channel(receiver_buffer=DRV8, corners=["typ"])])
    (ch,) = solve(path)["channels"]
    level = next(v for v in ch["corners"]["typ"]["verdicts"] if v["item"] == "levels_reached_v")
    assert level["verdict"] == "not_judged" and "no input thresholds" in level["reason"]
    path = write_project(tmp_path / "b", [io_channel(receiver_buffer=DRV8, corners=["typ"],
                                                     thresholds="jesd8_lvcmos33")])
    (ch,) = solve(path)["channels"]
    level = next(v for v in ch["corners"]["typ"]["verdicts"] if v["item"] == "levels_reached_v")
    assert level["source"]["kind"] == "preset" and level["verdict"] in ("pass", "fail")


def test_simple_and_ibis_ends_together_run_the_ibis_corners(tmp_path):
    """The mixed-ends rule (stated): an IBIS receiver under a simple driver runs typ, min and max, the
    simple driver the same at each (one t_r, one swing) and the receiver's C_comp per corner; an IBIS
    driver into a simple receiver runs the driver's corners."""
    ch = io_channel(name="SIMPLE_DRV", limits={"delay_max_s": 1e-9})
    ch["driver"] = simple_channel()["driver"]
    path = write_project(tmp_path / "a", [ch])
    (doc,) = solve(path)["channels"]
    assert doc["verdict"] != "error", doc.get("error")
    assert list(doc["corners"]) == list(it.CORNERS)
    drv = doc["model"]["driver"]
    assert drv["kind"] == "simple" and len({drv["corners"][c]["t_r_s"] for c in it.CORNERS}) == 1
    rx = doc["model"]["receivers"][0]
    for c in it.CORNERS:
        assert rx["corners"][c]["c_comp_f"] == pytest.approx(TRUTH.c_comp_f(c), rel=EXACT, abs=0.0)
    ch = io_channel(name="SIMPLE_RX", corners=["typ", "max"], limits={"delay_max_s": 1e-9})
    ch["receivers"] = simple_channel()["receivers"]
    path = write_project(tmp_path / "b", [ch])
    (doc,) = solve(path)["channels"]
    assert doc["verdict"] != "error", doc.get("error")
    assert list(doc["corners"]) == ["typ", "max"] and doc["model"]["receivers"][0]["kind"] == "simple"
    assert doc["corners"]["max"]["reused"] is False and doc["corners"]["typ"]["reused"] is True


# ---------------------------------------------------------------- not judged and blocking issues

def test_a_model_not_in_the_library_is_not_judged_with_the_import_hint(tmp_path):
    """Brief/notes: an IBIS channel whose model is not in the library is not judged (exit 3), its hint
    naming `coppernicus si ibis import`; the other channels run."""
    models = [model_entry(sha="0" * 64)]
    path = write_project(tmp_path, [io_channel(), simple_channel()], models)
    doc = solve(path)
    by = {c["name"]: c for c in doc["channels"]}
    assert by["SIMPLE"]["verdict"] == "pass"
    io = by["IO"]
    assert io["verdict"] == "not_judged"
    assert io["error"]["code"] == "si_ibis_not_in_library"
    assert "coppernicus si ibis import" in io["error"]["hint"]
    assert doc["verdict"] == "not_judged"
    assert any(x.get("channel") == "IO" and x["check"] == "model" for x in doc["not_judged"])
    alone = write_project(tmp_path / "alone", [io_channel()], models)
    doc = solve(alone)                     # the only channel: a document, not an error
    assert doc["verdict"] == "not_judged" and doc["channels"][0]["verdict"] == "not_judged"


@pytest.mark.parametrize("only", [False, True], ids=["with_another_channel", "the_only_channel"])
def test_the_cli_exits_3_for_a_model_not_in_the_library(tmp_path, capsys, only):
    """The same through `coppernicus si solve` with --csv and --html: exit 3; the text says NOT JUDGED,
    the verdict table has the channel's row with check "model", the report says "Not judged"."""
    from coppernicus import cli
    channels = [io_channel()] if only else [io_channel(), simple_channel()]
    path = write_project(tmp_path, channels, [model_entry(sha="0" * 64)])
    rc = cli.main(["si", "solve", str(path), "--out", str(tmp_path / "out"), "--csv", str(tmp_path / "v.csv"),
                   "--html", str(tmp_path / "r.html")])
    text = capsys.readouterr().out
    assert rc == 3
    assert "NOT JUDGED IO (si_ibis_not_in_library)" in text and "coppernicus si ibis import" in text
    with open(tmp_path / "v.csv", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["channel"] == "IO"]
    assert [(r["check"], r["item"], r["verdict"]) for r in rows] == [("model", "si_ibis_not_in_library",
                                                                     "not_judged")]
    assert "Not judged (si_ibis_not_in_library)" in (tmp_path / "r.html").read_text(encoding="utf-8")


def test_export_of_a_model_not_in_the_library_exits_2_with_the_import_hint(tmp_path, capsys):
    """Step E fix M5 (ruling): on the same project `si solve` leaves the channel not judged (exit 3), while
    `si export` cannot write its netlist without the model: an error, exit 2, with the same hint naming
    `coppernicus si ibis import`; no netlist file is written."""
    from coppernicus import cli
    path = write_project(tmp_path, [io_channel()], [model_entry(sha="0" * 64)])
    rc_solve = cli.main(["si", "solve", str(path), "--out", str(tmp_path / "out")])
    solve_out = capsys.readouterr().out
    net = tmp_path / "n.cir"
    rc_export = cli.main(["si", "export", str(path), "--spice", str(net), "--json"])
    printed = capsys.readouterr()
    error = json.loads(printed.out)["error"]
    assert (rc_solve, rc_export) == (3, 2)
    assert "coppernicus si ibis import" in solve_out
    assert error["code"] == "si_ibis_not_in_library" and "coppernicus si ibis import" in error["hint"]
    assert printed.err.startswith("error: ") and not net.exists()


def test_an_unknown_package_model_blocks_the_channel_naming_the_model_entry(tmp_path):
    """Notes: a package model the project names that no file defines is a blocking issue (exit 2), the
    si.models entry named; the other channels run."""
    path = write_project(tmp_path, [io_channel(), simple_channel()], [model_entry(package_model="NOPE_PKG")])
    doc = solve(path)
    by = {c["name"]: c for c in doc["channels"]}
    assert by["SIMPLE"]["verdict"] == "pass"
    err = by["IO"]["error"]
    assert by["IO"]["verdict"] == "error" and doc["verdict"] == "error"
    assert "ibis_unknown_package_model" in err["message"] and "si model io" in err["message"]
    assert "NOPE_PKG" in err["message"] and err["hint"]
    # fix M7: the entry gives no .pkg, so the files define no package model: the hint says so, no candidate
    assert err["hint"].startswith("the files given define no package model at all: import the .pkg file "
                                  "that defines NOPE_PKG (coppernicus si ibis import)")


def test_a_driver_model_that_fails_to_build_blocks_naming_the_pin(tmp_path, monkeypatch):
    """Notes: a pin whose model can drive but whose driver model fails to build is blocking (the pin
    named); never a silent fallback to another model."""
    from coppernicus.engine.si.ibis import driver as D

    def broken(*a, **k):
        raise D.IbisDriverError("a singular KCL system (planted)")
    monkeypatch.setattr(D, "driver_model", broken)
    path = write_project(tmp_path, [io_channel(), simple_channel()])
    doc = solve(path)
    by = {c["name"]: c for c in doc["channels"]}
    assert by["SIMPLE"]["verdict"] == "pass"
    err = by["IO"]["error"]
    assert f"U1.{PAD}" in err["message"] and "planted" in err["message"]


def test_pin_and_driver_warnings_are_listed_once(solved):
    """Notes: one entry per distinct message per channel: each warning the assembly gives for the driver's
    or the receiver's pad at any corner (here at least the A12 package difference: the file's [Pin] lists
    more balls than the test part's one pad, the same words for both ends at every corner) ends exactly one
    of the channel's warnings."""
    from coppernicus.engine.si.ibis.assembly import AssemblyCache, assemble_pin
    _, doc = solved
    words = [w for w in doc["warnings"] if w.startswith("IO: ")]
    index, cache = index_ibis_file(IBS_SRC), AssemblyCache()
    engine = {w for c in it.CORNERS
              for w in assemble_pin(index, COMP, PAD, corner=c, model_name=DRV12, board_pins=(PAD,),
                                    cache=cache).all_warnings}
    assert any("package differs" in w for w in engine)
    for w in engine:
        assert sum(x.endswith(w) for x in words) == 1, w


# ------------------------------------------------------------------------------ the example

def test_the_example_copies_of_the_synthetic_files_equal_the_test_copies():
    """The example ships only our invented file: its copies are the tests' (sha256)."""
    for name in (it.IBS_FILE_NAME, it.PKG_FILE_NAME):
        assert sha256(EXAMPLES / name) == sha256(it.DATA_DIR / name), name


def test_the_ibis_example_solves_as_designed(library, tmp_path, capsys):
    """examples/si/si-ibis.coppernicus.yml: its synthetic driver and receiver at typ, min and max, after
    importing the example's copy into the (temporary) library; every corner within its waveform target,
    its verdict as designed (exit 0)."""
    from coppernicus import cli
    service_ibis.import_ibis(EXAMPLES / it.IBS_FILE_NAME)
    rc = cli.main(["si", "solve", str(EXAMPLES / "si-ibis.coppernicus.yml"), "--out", str(tmp_path),
                   "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert (rc, doc["verdict"]) == (0, "pass")
    (ch,) = doc["channels"]
    assert list(ch["corners"]) == list(it.CORNERS)
    assert all(c["accuracy"]["within_target"] for c in ch["corners"].values())
    assert not list(EXAMPLES.glob("*.png")) and not list(EXAMPLES.glob("*.csv"))


def test_the_ibis_example_max_corner_warnings_and_attention_reach_every_output(library, tmp_path, capsys):
    """Step E fix I1 (review I I1): at the example's max corner the clamps run outside their I-V tables
    (the review's evidence: 4 tables). Each corner's run warnings reach the top-level warnings exactly
    once, prefixed with the corner(s) that gave them, and the text, HTML and CSV of `si solve`. A measured
    peak at whose solve a table is extrapolated has an attention note; the verdicts stay as designed
    (exit 0, pass; no attention entry among failed or not judged).

    Independent check of the attention rule: the receiver's probe is its die (``rx.U2.1.die``) and its
    gnd clamp runs from the die to the 0 V rail, so that clamp's V is the probe's voltage. Every receiver
    peak above the gnd clamp table's last point (read from the run's own warning) is therefore a solve at
    which that table is extrapolated: it must carry an attention note naming the clamp. The typ and min
    corners leave no table, so they carry none."""
    import html as H

    from coppernicus import cli
    service_ibis.import_ibis(EXAMPLES / it.IBS_FILE_NAME)
    out, csv_path, html_path = tmp_path / "out", tmp_path / "v.csv", tmp_path / "r.html"
    rc = cli.main(["si", "solve", str(EXAMPLES / "si-ibis.coppernicus.yml"), "--out", str(out), "--csv",
                   str(csv_path), "--html", str(html_path)])
    text = capsys.readouterr().out
    (summary,) = out.glob("*_si_solve.json")
    doc = json.loads(summary.read_text(encoding="utf-8"))
    assert (rc, doc["verdict"]) == (0, "pass")
    (ch,) = doc["channels"]
    name = ch["name"]
    corners = ch["corners"]
    extrapolated = [w for w in corners["max"]["warnings"] if "outside its table" in w]
    assert len(extrapolated) == 4, extrapolated
    assert not any("outside its table" in w for c in ("typ", "min") for w in corners[c]["warnings"])
    for c, cd in corners.items():                      # once each, prefixed with the corner(s)
        for w in cd["warnings"]:
            lifted = [x for x in doc["warnings"] if x.endswith(f": {w}")]
            assert len(lifted) == 1, (c, w, lifted)
            prefix = lifted[0][len(f"{name}: "):-len(f": {w}")]
            assert c in prefix.split(", "), (c, lifted[0])
    page = html_path.read_text(encoding="utf-8")
    for w in (x for x in doc["warnings"] if "outside its table" in x or "attention:" in x):
        assert f"warning: {w}" in text and H.escape(w) in page, w
    gnd = next(w for w in extrapolated if "'rx.U2.1.gnd_clamp'" in w)
    table_last_v = float(gnd.split("outside its table [")[1].split("]")[0].split(",")[1])
    rx = ch["model"]["receivers"][0]
    assert rx["node"] == f"rx.{rx['pin']}.die"
    attention = corners["max"]["attention"]
    for k, m in enumerate(corners["max"]["probes"][rx["pin"]]["edges"]):
        if m["v_max_v"] > table_last_v:
            hit = [a for a in attention if (a["probe"], a["edge_index"], a["measurement"]) ==
                   (rx["pin"], k, "v_max_v")]
            assert len(hit) == 1 and "rx.U2.1.gnd_clamp" in hit[0]["tables"], (k, attention)
            assert hit[0]["t_s"] == m["t_max_s"] and "v_max_v" in hit[0]["verdict_items"]
    assert any(a["probe"] == rx["pin"] and a["measurement"] == "v_max_v" for a in attention)
    assert not corners["typ"]["attention"] and not corners["min"]["attention"]
    peak = next(v for v in corners["max"]["verdicts"] if v["probe"] == rx["pin"] and v["item"] == "v_max_v")
    assert peak["verdict"] == "pass"
    assert not any(x.get("check") == "attention" for x in doc["failed"] + doc["not_judged"])
    with open(csv_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    warned = [r["reason"] for r in rows if (r["check"], r["corner"]) == ("warning", "max")]
    assert all(w in warned for w in extrapolated)
    noted = [r for r in rows if (r["check"], r["corner"]) == ("attention", "max")]
    assert len(noted) == len(attention) and all(r["verdict"] == "" for r in noted)
    assert {(r["probe"], r["item"]) for r in noted} == {(a["probe"], a["measurement"]) for a in attention}
    # `si sweep` (the example's default kind, corners: the nominal run over typ, min and max) lifts the
    # same corner warnings and attention notes through the same path (_channel_warnings)
    from coppernicus.service import si_sweep
    swept = si_sweep.sweep_si(EXAMPLES / "si-ibis.coppernicus.yml", out_dir=tmp_path / "sweep")
    lifted = [w for w in doc["warnings"] if "outside its table" in w or "attention:" in w]
    assert len(lifted) == 4 + len(attention)
    assert all(swept["warnings"].count(w) == 1 for w in lifted), swept["warnings"]


def test_the_ibis_example_names_the_example_files_by_sha256():
    data = yaml.safe_load((EXAMPLES / "si-ibis.coppernicus.yml").read_text(encoding="utf-8"))
    (m,) = data["si"]["models"]
    assert m["ibis"] == {"library": it.IBS_FILE_NAME, "sha256": sha256(EXAMPLES / it.IBS_FILE_NAME)}


# ------------------------------------------------------------------------------ export

def netlist_c_comp(doc: dict) -> list:
    """The C_comp capacitors' values (F) of an exported netlist."""
    text = Path(doc["netlist_file"]).read_text(encoding="ascii")
    elements = [ln.split() for ln in text.splitlines() if ln[:1] not in ("", "*", ".")]
    c_comp = [float(x[3]) for x in elements if x[0].upper().startswith("C") and "c_comp" in x[0].lower()]
    assert c_comp, [x[0] for x in elements]
    return c_comp


def test_export_writes_the_named_ibis_corner(solved, tmp_path):
    """si export --corner min writes the min corner's circuit (its C_comp, the larger column); with no
    corner an IBIS channel exports typ (Step E fix M2), its C_comp the typ column. Tolerance 1e-6
    relative: the netlist writes values to 7 significant digits."""
    path, _ = solved
    doc = service.si_export_spice(path, "IO", tmp_path / "default.cir")
    assert doc["corner"] == "typ"
    assert all(math.isclose(c, TRUTH.c_comp_f("typ"), rel_tol=1e-6) for c in netlist_c_comp(doc))
    doc = service.si_export_spice(path, "IO", tmp_path / "min.cir", corner="min")
    assert doc["corner"] == "min"
    assert all(math.isclose(c, TRUTH.c_comp_f("min"), rel_tol=1e-6) for c in netlist_c_comp(doc))
    # Step E fix M3: the header (the document's assumptions, written there one per line) carries only the
    # min corner's C_comp and package notes, each naming the corner; no other corner's values.
    header = Path(doc["netlist_file"]).read_text(encoding="ascii")
    c_notes = [a for a in doc["assumptions"] if "(ibis_" in a and "c_comp " in a]
    pkg_notes = [a for a in doc["assumptions"] if "(ibis_" in a and "as lumped elements" in a]
    pkg = (f"R {paired('r_pkg_ohm', 'min'):g} ohm, L {paired('l_pkg_h', 'min'):g} H, "
           f"C {paired('c_pkg_f', 'min'):g} F")
    assert len(c_notes) == 2 and len(pkg_notes) == 2, (c_notes, pkg_notes)          # driver and receiver
    for a in c_notes + pkg_notes:
        assert a.startswith("min corner: ") and f"*   {a}" in header, a
    assert all(f"c_comp {TRUTH.c_comp_f('min'):g} F" in a for a in c_notes)
    assert all(pkg in a for a in pkg_notes)
    others = [f"c_comp {TRUTH.c_comp_f(c):g} F" for c in ("typ", "max")]
    assert not any(o in a for o in others for a in doc["assumptions"])


@pytest.mark.parametrize("corners, corner, words", [(None, "nominal", "no corner 'nominal'"),
                                                    (["min", "max"], None, "the default corner typ")],
                         ids=["simple_corner_on_ibis", "default_typ_not_listed"])
def test_export_checks_the_corner_before_the_library_and_the_extraction(tmp_path, monkeypatch, corners,
                                                                         corner, words):
    """Step E fix M2: the corner is checked from the project before any work. On a project whose model is
    not even in the library, a corner the channel does not have (nominal on an IBIS channel; the default
    typ when the driver lists only min and max) is invalid_input, never si_ibis_not_in_library, naming the
    channel's corners; neither the library nor the preparation (extraction, build) is reached (counted),
    and no netlist file is written."""
    from coppernicus import ibis_library as LIB
    calls = []
    monkeypatch.setattr(LIB, "read_verified", lambda *a, **k: calls.append("read_verified"))
    monkeypatch.setattr(LIB, "resolve_project_models", lambda *a, **k: calls.append("resolve"))
    monkeypatch.setattr(service, "prepare_channel", lambda *a, **k: calls.append("prepare"))
    path = write_project(tmp_path, [io_channel(corners=corners)], [model_entry(sha="0" * 64)])
    with pytest.raises(ServiceError) as e:
        service.si_export_spice(path, "IO", tmp_path / "n.cir", corner=corner)
    assert e.value.code == "invalid_input" and words in e.value.message, e.value.message
    listed = ", ".join(corners or it.CORNERS)
    assert listed in e.value.message and listed in e.value.hint
    assert calls == [] and not (tmp_path / "n.cir").exists()
