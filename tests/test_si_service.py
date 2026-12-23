"""SI service, Task 2.6: ``solve_si`` (extract -> discontinuities -> loss estimate -> build -> accepted
transient per corner -> measurements -> verdicts), its document, its estimate and ``confirm_large``, the
stop-time rule, the closed-form gate (E4 M2: "measurements match the synthetic known answers"), the
project-load warnings, and ``write_project``'s ``si`` block. Synthetic boards only."""

from __future__ import annotations

import csv
import json
import math
import warnings
from pathlib import Path

import numpy as np
import pytest
import yaml
from test_si_cli import UNIT_SUFFIXES, UNITLESS

from coppernicus.engine import synthetic as S
from coppernicus.engine.synthetic import Microstrip
from coppernicus.project import Project, ProjectWarning
from coppernicus.service import ServiceError, Session
from coppernicus.service import si as service
from coppernicus.service.convert import SIG_DIGITS

EXACT = 1e-9        # GC9: exact-by-construction identities (the same arithmetic, a stored or parsed
                    # value, a sum of exact inputs): 1e-9 relative, no absolute floor

SWING_V = 3.3
EDGE_10_90_S = 100e-12          # the closed-form channel's driver edge (0-100 % ramp 125 ps)
T0_S = 0.1e-9                   # its step's start
R_OUT_OHM = 20.0                # below Z0: the driver pad crosses 50 % of the swing inside its ramp
DOC = 1e-6                      # documents round numbers to 7 significant digits


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    """Every default extraction cache in a temp dir: never the user's cache dir."""
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))


def _line_channel(name="LINE", *, thresholds="jesd8_lvcmos33", limits=None, stimulus=None, driver=None,
                  receiver=None, series=None, driver_pin="U1.1", receiver_pin="U2.1"):
    """The closed-form channel: a simple Thevenin driver (R_OUT_OHM, SWING_V, EDGE_10_90_S) into one
    uniform line, an open receiver (no input capacitance) with ``thresholds``."""
    rx = {"pin": receiver_pin, "confirmed": True, "simple": {"c_in_f": 0.0}}
    if thresholds is not None:
        rx["thresholds"] = thresholds
    ch = {"name": name, "reference_nets": {"In1.Cu": [{"net": "GND", "confirmed": True}]},
          "driver": driver or {"pin": driver_pin, "confirmed": True,
                               "simple": {"r_out_ohm": R_OUT_OHM, "v_high_v": SWING_V,
                                          "edge_10_90_s": EDGE_10_90_S}},
          "receivers": [receiver or rx],
          "stimulus": stimulus or {"kind": "step", "delay_s": T0_S, "stop_s": 3e-9}}
    if limits is not None:
        ch["limits"] = limits
    if series is not None:
        ch["series_parts"] = series
    return ch


def _project(tmp_path, channels, *, board=S.microstrip_board, name="p", extra=None):
    path_board = tmp_path / "board.kipi.json"
    if not path_board.exists():
        S.save_snapshot(board(), path_board)
    data = {"board": path_board.name, "si": {"channels": channels}, **(extra or {})}
    path = tmp_path / f"{name}.coppernicus.yml"
    Project.from_dict(data, path).save(path)
    return path


def _solve(path, **kw):
    kw.setdefault("out_dir", Path(path).parent / "out")
    return service.solve_si(path, **kw)


def _waves(doc_channel, corner="nominal"):
    """{pin: (t_s, v_v)} of one corner from the channel's waveform CSV."""
    rows = list(csv.DictReader(open(doc_channel["waveform_csv"], encoding="utf-8")))
    rows = [r for r in rows if r["corner"] == corner]
    t = np.array([float(r["time_s"]) for r in rows])
    return {pin: (t, np.array([float(r[f"{pin}_v"]) for r in rows])) for pin in doc_channel["probes"]}


@pytest.fixture(scope="module")
def line_doc(tmp_path_factory):
    """One solve of the closed-form channel with limits that pass (shared by the document tests)."""
    tmp = tmp_path_factory.mktemp("line")
    limits = {"overshoot_v": 2.0, "delay_max_s": 1e-9}
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache-line")))
        return _solve(_project(tmp, [_line_channel(limits=limits)]))


# ---------------------------------------------------------------------- the document

def test_the_solve_document_has_its_parts_with_a_unit_in_every_key(line_doc):
    """A5: kind, verdict, failed, not_judged, channels (each: its extraction, the built model, the
    stimulus and window, per corner step, accuracy, probes and verdicts), assumptions, warnings,
    mesher, versions, estimate, the files; JSON-serialisable with a unit in every number's key."""
    doc = line_doc
    assert doc["kind"] == "si_solve"
    for key in ("verdict", "verdict_note", "failed", "not_judged", "channels", "assumptions", "warnings",
                "mesher", "versions", "estimate", "summary_file", "stats"):
        assert key in doc, key
    assert doc["versions"]["coppernicus"] and doc["versions"]["extractor"]
    (ch,) = doc["channels"]
    assert ch["name"] == "LINE" and list(ch["corners"]) == ["nominal"]
    corner = ch["corners"]["nominal"]
    for key in ("step_s", "start_step_s", "halvings", "accuracy", "probes", "verdicts", "verdict"):
        assert key in corner, key
    acc = corner["accuracy"]
    for key in ("extraction_err_pct", "timestep_err_v", "timestep_err_pct_of_swing", "within_target",
                "target_pct_of_swing"):
        assert key in acc, key
    assert set(corner["probes"]) == {"U1.1", "U2.1"}
    assert corner["probes"]["U2.1"]["role"] == "receiver" and corner["probes"]["U1.1"]["role"] == "driver"
    for v in corner["verdicts"]:
        assert {"item", "value", "limit", "source", "verdict", "probe", "edge_index"} <= set(v)
    assert ch["extraction"]["routes"] and ch["model"]["sections"] and ch["model"]["lines"]
    assert ch["stimulus"]["kind"] == "step" and ch["stimulus"]["window_stop_s"] >= 3e-9
    assert Path(ch["waveform_csv"]).is_file() and Path(ch["waveform_png"]).is_file()
    assert Path(ch["z0_png"]).is_file() and Path(doc["summary_file"]).is_file()
    assert json.loads(Path(doc["summary_file"]).read_text(encoding="utf-8")) == doc
    assert _unit_problems({k: v for k, v in doc.items() if k != "mesher"}) == []


# Verdict entries carry ``value`` and ``limit`` with the unit in the item's name (si_verdicts); counts and
# indices have none; a mapping under a key with a unit (a measurement's ``level_v``) holds that unit.
SOLVE_UNITLESS = UNITLESS | {"value", "limit", "edge_index", "halvings", "path", "segment", "into", "region",
                             "n_subsections", "steps", "runs", "be_substeps", "n_factorizations", "n_solves",
                             "newton_iterations", "newton_max_iterations", "not_estimated", "unreliable",
                             "circuit_elements", "corner_count", "max_steps", "steps_later_corners"}


def _unit_problems(doc, path="$", parent=""):
    bad = []
    if isinstance(doc, dict):
        for k, v in doc.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                if not (str(k).endswith(UNIT_SUFFIXES) or k in SOLVE_UNITLESS
                        or parent.endswith(UNIT_SUFFIXES) or parent in ("counts", "kb")):
                    bad.append(f"{path}.{k}")
            bad += _unit_problems(v, f"{path}.{k}", str(k))
    elif isinstance(doc, list):
        for i, v in enumerate(doc):
            bad += _unit_problems(v, f"{path}[{i}]", parent)
    return bad


def test_the_waveforms_stay_out_of_the_document(line_doc):
    """The waveforms are in the CSV; the document carries measurements and file names only."""
    text = json.dumps(line_doc)
    assert len(text) < 400_000
    assert "times_s" not in text and "node_voltages_v" not in text


def test_every_corner_reports_its_timestep_error(line_doc, si_row):
    """E4 M2 "h/2 error reported": each corner gives the h vs h/2 estimate, in V and in % of the swing,
    and whether it is within the target (si.options.waveform_error_pct_of_swing, 1 % by default)."""
    si_row("2.6-timestep-reported", case="every corner of the closed-form channel")
    for ch in line_doc["channels"]:
        for corner in ch["corners"].values():
            acc = corner["accuracy"]
            assert acc["timestep_err_v"] >= 0.0 and math.isfinite(acc["timestep_err_v"])
            assert acc["timestep_err_pct_of_swing"] == pytest.approx(100 * acc["timestep_err_v"] / SWING_V,
                                                                     rel=1e-6, abs=0.0)
            assert acc["target_pct_of_swing"] == 1.0
            assert acc["within_target"] is (acc["timestep_err_pct_of_swing"] <= 1.0)
            assert acc["extraction_err_pct"] is not None


def test_limits_that_hold_pass_and_the_verdict_cites_the_sources(line_doc):
    """D8: the user's limits judge overshoot and delay ("user", limits: key), the JESD8 preset the levels
    ("preset", its citation); everything judged passes, so the channel and the run pass."""
    (ch,) = line_doc["channels"]
    judged = [v for v in ch["corners"]["nominal"]["verdicts"] if v["verdict"] != "not_judged"]
    assert judged and all(v["verdict"] == "pass" for v in judged)
    kinds = {v["source"]["kind"] for v in judged}
    assert {"user", "preset"} <= kinds
    assert line_doc["verdict"] == "pass" and ch["verdict"] == "pass" and line_doc["not_judged"] == []


def test_the_estimate_is_returned_with_time_and_memory(line_doc):
    """Q11 (a): the estimate (time and memory) is always in the document: the extraction's cuts and
    seconds, the transient's steps and memory against this machine's."""
    (est,) = line_doc["estimate"]["channels"]
    assert est["channel"] == "LINE"
    assert est["extraction"]["distinct_cuts"] >= 1 and est["extraction"]["time_s"] >= 0.0
    tr = est["transient"]
    assert tr["steps"] > 0 and tr["memory_bytes"] > 0 and tr["exceeds_memory"] is False
    assert tr["machine_memory_bytes"] is None or tr["machine_memory_bytes"] > tr["memory_bytes"]
    assert tr["exceeds_steps"] is False and tr["max_steps"] >= tr["steps"]            # review S I2
    assert tr["time_s"] == pytest.approx(tr["steps"] * tr["time_per_step_s"], rel=1e-9,
                                         abs=0.0)   # M3 (one corner)
    assert est["text"]


# ---------------------------------------------------------------------- E4 M2: closed form

def _crossing(t, v, level, t_from):
    """The first rising crossing of ``level`` after ``t_from`` (linear interpolation), with the 2.5
    crossing bound (h^2/8) max|v''| / |v'| from the samples around it."""
    k = int(np.argmax((t[1:] >= t_from) & (v[:-1] < level) & (v[1:] >= level)))
    tc = t[k] + (level - v[k]) * (t[k + 1] - t[k]) / (v[k + 1] - v[k])
    h = t[1] - t[0]
    seg = v[max(k - 2, 0):k + 4]
    v2 = np.max(np.abs(np.diff(seg, 2))) / h ** 2 if seg.size > 2 else 0.0
    slope = (v[k + 1] - v[k]) / h
    return tc, (h * h / 8.0) * v2 / abs(slope), slope


EXAMPLE_LINE = Path(__file__).resolve().parents[1] / "examples" / "si" / "si-line.coppernicus.yml"


@pytest.fixture(scope="module")
def example_line_doc(tmp_path_factory):
    """The examples' closed-form channel LINE (examples/si/si-line.coppernicus.yml), solved."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache-example")))
        return service.solve_si(EXAMPLE_LINE, out_dir=tmp_path_factory.mktemp("example-line"))


LONG_LINE_MM, LONG_LINE_W_MM = 300.0, 0.075      # review S M11: R_dc ~2 ohm, so 2 R_dc subsections


def _long_line_board():
    """U1.1 (0, 0) -> U2.1 (LONG_LINE_MM, 0): one straight, narrow F.Cu track over a GND plane on In1.Cu
    (the synthetic microstrip's stackup and pads), long and narrow enough that its R_dc matters."""
    from shapely.geometry import box
    b, g = S.SyntheticBoard("si_long_line", S.si_stackup()), S.SiLine
    b.square_pad("U1", "1", g.NET, 0.0, 0.0, g.PAD, value="DRIVER")
    b.square_pad("U2", "1", g.NET, LONG_LINE_MM, 0.0, g.PAD, layers=(S.F,), value="RECEIVER")
    b.track(g.NET, S.F, LONG_LINE_W_MM, (0.0, 0.0), (LONG_LINE_MM, 0.0))
    b.zone(g.GND, S.IN1, box(-5.0, -5.0, LONG_LINE_MM + 5.0, 5.0))
    return b.snapshot()


@pytest.fixture(scope="module")
def long_line_doc(tmp_path_factory):
    """The closed-form channel on the long, narrow line (_long_line_board), solved."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache-long")))
        return _solve(_project(tmp_path_factory.mktemp("long"), [_line_channel()], board=_long_line_board))


@pytest.mark.parametrize("which", ["microstrip", "example", "long"])
def test_the_closed_form_channel_matches_its_known_answer(request, which, si_row):
    """E4 M2 gate (brief 2.6): a simple driver, one uniform line, an open receiver. From the built
    circuit's own elements (the document's model: the line's Z0, delay, R_dc and subsections, the pads'
    lumped C): the driver pad's incident plateau swing (Z0 + r)/(R + r + Z0), the receiver's first plateau
    2 swing Z0/(R + r + Z0) (1 + r/(2 Z0))^-(N-1) (r = R_dc/N: the lattice of N R-then-TLine pieces, the
    brief's swing Z0/(Z0 + R) (1 + x/N)^-N doubled to within x/N), and the 50 % pad-to-pad delay T + (f_r
    - f_d) t_r of the linear ramp, within the 2.5 bounds plus the corner's reported timestep error, the
    pads' C time constants added to the crossing tolerance. On the synthetic microstrip, on the
    examples' channel LINE (si-line: U3.1 -> 40 mm of F.Cu -> U4.1, the same driver) and on a long,
    narrow line where R_dc matters (review S M11: N = 2 subsections; there the R_dc effect and the
    (N-1) factor's alone are each at least twice the plateau's tolerance, so ignoring or doubling R_dc
    fails the gate). Each plateau ends before the first R_dc piece's reflection reaches it: at the pad
    2 t_line/N after the edge, at the receiver t_line + 2 t_line/N (N = 1: 2 and 3 t_line)."""
    doc = request.getfixturevalue({"microstrip": "line_doc", "example": "example_line_doc",
                                   "long": "long_line_doc"}[which])
    (ch,) = doc["channels"]
    model = ch["model"]
    drv_pin, (rx_pin,) = model["driver"]["pin"], [x["pin"] for x in model["receivers"]]
    (sec,) = [s for s in model["sections"] if s["how"] == "line"]
    z, n, r_dc = sec["z0_ohm"], sec["n_subsections"], sec["line_r_dc_ohm"]
    r_k = r_dc / n
    t_line = math.fsum(x["delay_s"] for x in model["lines"])
    assert t_line == pytest.approx(sec["line_delay_s"], rel=DOC, abs=0.0)
    drv = model["driver"]
    assert drv["r_out_ohm"] == R_OUT_OHM and drv["v_high_v"] - drv["v_low_v"] == SWING_V
    t_r = drv["edge_10_90_s"] / 0.8
    assert 2 * t_line > 3 * t_r                                      # a plateau, not a lumped line
    c_pad = {m["nodes"][0]: m["values"]["c_f"] for m in model["lumped"] if m["kind"] == "pad"}
    corner = ch["corners"]["nominal"]
    err_v = corner["accuracy"]["timestep_err_v"]
    waves = _waves(ch)
    t, v_drv = waves[drv_pin]
    _, v_rx = waves[rx_pin]
    h = corner["step_s"]
    assert t[1] - t[0] == pytest.approx(h, rel=1e-9, abs=0.0)

    v_pad = SWING_V * (z + r_k) / (R_OUT_OHM + r_k + z)
    v_far = 2 * SWING_V * z / (R_OUT_OHM + r_k + z) * (1 + r_k / (2 * z)) ** -(n - 1)
    brief = 2 * SWING_V * z / (z + R_OUT_OHM) * (1 + r_dc / (2 * z) / n) ** -n
    assert abs(brief - v_far) <= SWING_V * r_dc / (2 * z) / n * 2            # the brief's form, to x/N

    def plateau(v, t_a, t_b):
        sel = (t >= t_a) & (t <= t_b)
        bound = np.max(np.abs(np.diff(v[sel], 2))) / 8.0
        return v[sel], bound
    tau = 10 * max(c_pad.values()) * z                                # the pads' C settled (e^-10)
    drv_v, drv_b = plateau(v_drv, T0_S + t_r + tau, T0_S + 2 * t_line / n - tau)
    rx_v, rx_b = plateau(v_rx, T0_S + t_line + t_r + tau, T0_S + t_line + 2 * t_line / n - tau)
    assert drv_v.size > 10 and rx_v.size > 10
    if which == "long":                  # the gate can fail on R_dc here (criterion: docstring)
        tol_v = err_v + rx_b
        lossless = 2 * SWING_V * z / (R_OUT_OHM + z)
        one_piece = 2 * SWING_V * z / (R_OUT_OHM + r_k + z)          # the (N-1) factor left out
        assert n == 2 and lossless - v_far >= 2 * tol_v and one_piece - v_far >= 2 * tol_v, (
            lossless - v_far, one_piece - v_far, tol_v)
    si_row("2.6-known-plateau", np.max(np.abs(drv_v - v_pad)), err_v + drv_b + 1e-9 * SWING_V,
           case=f"{which}, driver pad")
    assert np.max(np.abs(drv_v - v_pad)) <= err_v + drv_b + 1e-9 * SWING_V, (drv_v.min(), drv_v.max(), v_pad)
    si_row("2.6-known-plateau", np.max(np.abs(rx_v - v_far)), err_v + rx_b + 1e-9 * SWING_V,
           case=f"{which}, receiver")
    assert np.max(np.abs(rx_v - v_far)) <= err_v + rx_b + 1e-9 * SWING_V, (rx_v.min(), rx_v.max(), v_far)

    half = SWING_V / 2
    f_d, f_r = half / v_pad, half / v_far
    expected = t_line + (f_r - f_d) * t_r
    t_d, b_d, s_d = _crossing(t, v_drv, half, T0_S)
    t_x, b_x, s_x = _crossing(t, v_rx, half, T0_S + t_line)
    (d,) = [m for m in corner["delays"] if m["receiver"] == rx_pin]
    assert d["delay_50_s"] == pytest.approx(t_x - t_d, rel=DOC, abs=0.0)
    r_drv = R_OUT_OHM * (z + r_k) / (R_OUT_OHM + z + r_k)
    drv_node = model["probes"][drv_pin]                            # the pads' C by circuit node
    tau_pads = (r_drv * c_pad.get(drv_node, 0.0)
                + z * sum(c for node, c in c_pad.items() if node != drv_node))
    tol = b_d + b_x + err_v / abs(s_d) + err_v / abs(s_x) + tau_pads
    si_row("2.6-known-delay", abs(d["delay_50_s"] - expected), tol, case=which)
    assert abs(d["delay_50_s"] - expected) <= tol, (d["delay_50_s"], expected, tol)
    print(f"\nclosed form ({which}): plateau rx {rx_v.mean():.6g} V vs {v_far:.6g} V (brief {brief:.6g}), "
          f"pad {drv_v.mean():.6g} vs {v_pad:.6g} V, err_v {err_v:.3g} V; delay {d['delay_50_s']:.6g} s vs "
          f"{expected:.6g} s (tol {tol:.3g} s); h {h:.4g} s")


# ---------------------------------------------------------------------- the window

def test_the_window_runs_past_the_last_edge_by_the_settling_allowance(tmp_path):
    """Stop-time rule (Step D note): stop >= the last edge's ramp end + SETTLE_ROUND_TRIPS round trips of
    the channel's total line delay (at least that many 0-100 % ramps); a shorter stimulus stop_s is
    extended, with a warning stating the rule."""
    stim = {"kind": "step", "delay_s": T0_S, "stop_s": 0.4e-9}
    doc = _solve(_project(tmp_path, [_line_channel(stimulus=stim)]))
    (ch,) = doc["channels"]
    st = ch["stimulus"]
    t_line = math.fsum(x["delay_s"] for x in ch["model"]["lines"])
    t_r = EDGE_10_90_S / 0.8
    allowance = service.SETTLE_ROUND_TRIPS * max(2 * t_line, t_r)
    assert st["stop_s"] == pytest.approx(0.4e-9, rel=EXACT, abs=0.0)
    assert st["settling_allowance_s"] == pytest.approx(allowance, rel=DOC, abs=0.0)
    assert st["window_stop_s"] == pytest.approx(T0_S + t_r + allowance, rel=DOC, abs=0.0)
    assert any("extended" in w and "stop_s" in w for w in doc["warnings"])
    assert any("round trips" in a for a in doc["assumptions"])


# ---------------------------------------------------------------------- verdicts and refusals

def test_a_channel_without_any_threshold_or_limit_is_not_judged(tmp_path):
    """D8: no thresholds and no limits: nothing is judged; the measurements are ranked."""
    doc = _solve(_project(tmp_path, [_line_channel(thresholds=None)]))
    (ch,) = doc["channels"]
    assert ch["verdict"] == "not_judged" and doc["verdict"] == "not_judged"
    corner = ch["corners"]["nominal"]
    assert corner["ranked"] and all(v["verdict"] == "not_judged" for v in corner["verdicts"])


def test_a_limit_exceeded_fails_with_its_source(tmp_path):
    doc = _solve(_project(tmp_path, [_line_channel(limits={"delay_max_s": 50e-12})]))
    assert doc["verdict"] == "fail"
    (f,) = [x for x in doc["failed"] if x["item"] == "delay_50_s"]
    assert f["corner"] == "nominal" and f["channel"] == "LINE" and f["limit"] == 50e-12
    assert f["source"]["kind"] == "user" and "delay_max_s" in f["source"]["text"]


def _example_line_copy(tmp_path, **changes) -> Path:
    """The examples' si-line project (LINE: U3.1 -> 40 mm of F.Cu -> U4.1) beside a copy of its board,
    its channel's keys replaced by ``changes``."""
    import shutil
    shutil.copy(EXAMPLE_LINE.parent / "si.kicad_pcb", tmp_path / "si.kicad_pcb")
    data = yaml.safe_load(EXAMPLE_LINE.read_text(encoding="utf-8"))
    data["si"]["channels"][0].update(changes)
    path = tmp_path / "line.coppernicus.yml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


DOC_REL = 0.5 * 10.0 ** (1 - SIG_DIGITS)     # a document float's rounding bound, relative to itself


def test_receiver_windows_start_at_the_edges_arrival(tmp_path):
    """Review S I3 (ruling: each probe's windows are anchored at the edge's arrival there). The
    review's case: the examples' LINE (40 mm, a 50 % pad-to-pad delay of about 200 ps) driven by a clock
    of 130 ps half-period, 4 periods, delay_max_s 1e-10 s. With the windows at the stimulus' edge times
    the receiver's window k held edge k-2's response, and delay_50_s PASSED on edges 2..7 with values
    down to -59.2 ps. Anchored at the arrival (the edge time plus the built channel's line delay to the
    receiver), every delay is that edge's own: none is negative and none passes 1e-10 s (the line alone
    delays the edge by more). The receiver's window shift is the model's line delay (one route: the sum
    of its lines); the driver's pad is not shifted. Tolerance (GC9): the document writes every float
    rounded once to SIG_DIGITS (7) significant digits, within DOC_REL = 5e-7 of itself, so documented
    values agree to the sum of their rounding bounds (DOC_REL x each magnitude; a sum of rounded
    positive delays is within DOC_REL x the sum). The arithmetic behind them is exact to ~1e-16."""
    half = 130e-12
    path = _example_line_copy(tmp_path, stimulus={"kind": "clock", "frequency_hz": 1 / (2 * half),
                                                  "periods": 4, "delay_s": 1e-10},
                              limits={"delay_max_s": 1e-10})
    doc = _solve(path)
    (ch,) = doc["channels"]
    corner = ch["corners"]["nominal"]
    line_s = math.fsum(x["delay_s"] for x in ch["model"]["lines"])
    assert corner["probes"]["U3.1"]["arrival_delay_s"] == 0.0
    arrival = corner["probes"]["U4.1"]["arrival_delay_s"]
    assert arrival == pytest.approx(line_s, rel=0.0, abs=DOC_REL * (arrival + line_s))
    edges = [e["t_s"] for e in ch["stimulus"]["edges"]]
    for k, m in enumerate(corner["probes"]["U4.1"]["edges"]):
        t0 = m["edge"]["t_start_s"]
        assert t0 == pytest.approx(edges[k] + line_s, rel=0.0, abs=DOC_REL * (t0 + edges[k] + line_s))
    delays = [v for v in corner["verdicts"] if v["item"] == "delay_50_s"]
    assert len(delays) == 8
    assert not [v for v in delays if v["verdict"] == "pass"], delays
    assert all(v["value"] is None or v["value"] > 0 for v in delays), [v["value"] for v in delays]
    assert doc["verdict"] == "fail"


def test_a_value_changed_since_confirmation_blocks_the_solve(tmp_path):
    """D7 (Step D note): the solve goes through the service loader, which blocks a confirmed series part
    whose board Value changed since (si_value_changed, both Values named)."""
    series = {"R1": {"resistance_ohm": 47.0, "from_value": "47R", "confirmed": True}}
    path = _project(tmp_path, [_line_channel(series=series)], board=S.series_r_board)
    with pytest.raises(ServiceError) as e:
        _solve(path)
    assert e.value.code == "si_value_changed" and "33R" in e.value.message and "47R" in e.value.message


@pytest.mark.parametrize("change,words", [
    ({"stimulus": None}, "no stimulus"),
    ({"driver": {"pin": "U1.1", "confirmed": True}}, "no driver model"),
    ({"receiver": {"pin": "U2.1", "confirmed": True}}, "no receiver model"),
])
def test_a_channel_that_cannot_be_simulated_blocks_only_itself(tmp_path, change, words):
    ok = _line_channel("OK")
    bad = _line_channel("BAD", **{k: v for k, v in change.items() if v is not None})
    if "stimulus" in change:
        bad.pop("stimulus")
    doc = _solve(_project(tmp_path, [ok, bad]))
    assert doc["verdict"] == "error"
    by_name = {c["name"]: c for c in doc["channels"]}
    assert by_name["OK"]["verdict"] in ("pass", "not_judged", "fail") and "error" not in by_name["OK"]
    err = by_name["BAD"]["error"]
    assert err["code"] == "si_channel_invalid" and words in err["message"] and err["hint"]


def test_an_ibis_driver_whose_file_is_not_in_the_library_is_not_judged(tmp_path):
    """Task 3.3 (the IBIS production path, tests/test_si_ibis_production.py): a channel whose IBIS model
    file is not in the library is not judged (exit 3), its hint naming the import, nothing extracted."""
    drv = {"pin": "U1.1", "confirmed": True, "model": "io", "buffer": "OUT"}
    path = tmp_path / "board.kipi.json"
    S.save_snapshot(S.microstrip_board(), path)
    model = {"name": "io", "ibis": {"library": "x.ibs", "sha256": "0" * 64}}
    data = {"board": path.name, "si": {"channels": [_line_channel(driver=drv)], "models": [model]}}
    proj = tmp_path / "p.coppernicus.yml"
    proj.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    doc = _solve(proj)
    (ch,) = doc["channels"]
    assert doc["verdict"] == ch["verdict"] == "not_judged"
    assert ch["error"]["code"] == "si_ibis_not_in_library" and "x.ibs" in ch["error"]["message"]
    assert "coppernicus si ibis import" in ch["error"]["hint"]


def test_a_sweep_runs_the_project_s_kinds(tmp_path):
    """Task 3.6 (tests/test_si_sweep.py): solve_si(sweep=...) is the sweep's document; its values come from
    the project (a mapping of values is refused: name the kinds)."""
    ch = _line_channel()
    path = _project(tmp_path, [dict(ch, sweep={"c_load_f": [1e-12]})])
    with pytest.raises(ServiceError) as e:
        _solve(path, sweep={"series_r_ohm": {"R1": [22.0]}})
    assert e.value.code == "invalid_input" and "sweep" in e.value.message
    assert _solve(path, sweep=True)["kind"] == "si_sweep"


def test_an_unknown_channel_is_an_error(tmp_path):
    path = _project(tmp_path, [_line_channel()])
    with pytest.raises(ServiceError) as e:
        _solve(path, channel="NOPE")
    assert e.value.code in ("invalid_input", "si_channel_invalid") and "NOPE" in e.value.message


def test_cancelling_stops_the_solve(tmp_path):
    path = _project(tmp_path, [_line_channel()])
    with pytest.raises(ServiceError) as e:
        _solve(path, cancelled=lambda: True)
    assert e.value.code == "cancelled"


# ---------------------------------------------------------------------- estimate and confirm_large

def test_a_transient_beyond_the_machine_memory_needs_confirm_large(tmp_path, monkeypatch):
    """Q11 (a): memory beyond the machine's -> solve_too_large with the estimate text, unless
    confirm_large (then it runs)."""
    monkeypatch.setattr(service, "machine_memory_bytes", lambda: 1000)
    path = _project(tmp_path, [_line_channel()])
    with pytest.raises(ServiceError) as e:
        _solve(path)
    assert e.value.code == "solve_too_large" and "LINE" in e.value.message
    assert "confirm_large" in e.value.hint
    doc = _solve(path, confirm_large=True)
    (est,) = doc["estimate"]["channels"]
    assert est["transient"]["exceeds_memory"] is True and doc["channels"][0]["corners"]


def test_steps_beyond_the_run_budget_are_estimated_and_lifted_by_confirm_large(tmp_path, monkeypatch):
    """Review S I2: the estimate counts the first pair's steps against the run budget (exceeds_steps); over
    it the solve is refused before anything runs (solve_too_large, a hint that names confirm_large), and
    confirm_large lifts the step budget so the same channel solves (the review's probe: a long stimulus
    passed the memory gate, then failed in the engine with a hint that confirm_large could not cure). The
    budget is made small here (1000 steps) instead of the stimulus long: same rule, a fast test."""
    from coppernicus.engine.si import solve as so
    monkeypatch.setattr(so, "DEFAULT_MAX_STEPS", 1000)
    path = _project(tmp_path, [_line_channel()])
    with pytest.raises(ServiceError) as e:
        _solve(path)
    assert e.value.code == "solve_too_large" and "run budget of 1000 steps: over it" in e.value.message
    assert "confirm_large" in e.value.hint
    doc = _solve(path, confirm_large=True)
    (est,) = doc["estimate"]["channels"]
    assert est["transient"]["exceeds_steps"] is True and est["transient"]["max_steps"] == 1000
    assert doc["channels"][0]["corners"]["nominal"]["verdicts"]


def test_a_channel_over_the_budget_while_it_runs_loses_no_other_channel(tmp_path, monkeypatch):
    """Review S I2 and M1: without confirm_large each pair may use the engine's half of this machine's
    memory; a channel whose first pair is over it (past the estimate's gate at the whole machine) is that
    channel's error, solve_too_large with a hint that helps, and the channel already solved is kept and
    written (exit 2 through the error verdict)."""
    from coppernicus.engine import ac
    short = _line_channel("SHORT")
    long_stim = {"kind": "clock", "frequency_hz": 1e8, "periods": 40, "delay_s": T0_S}
    path = _project(tmp_path, [short, _line_channel("LONG", stimulus=long_stim)])
    sized = {c["channel"]: c["transient"]["memory_bytes"] for c in _solve(path)["estimate"]["channels"]}
    assert sized["LONG"] > 2 * sized["SHORT"]
    half = (sized["SHORT"] + sized["LONG"]) // 2                   # between the two first pairs
    monkeypatch.setattr(ac, "total_memory_bytes", lambda: 2 * half)
    monkeypatch.setattr(service, "machine_memory_bytes", lambda: 10 ** 15)
    doc = _solve(path, out_dir=tmp_path / "budget")
    by_name = {c["name"]: c for c in doc["channels"]}
    assert doc["verdict"] == "error" and "corners" in by_name["SHORT"]
    assert Path(by_name["SHORT"]["waveform_csv"]).is_file()
    err = by_name["LONG"]["error"]
    assert err["code"] == "solve_too_large" and "run budget" in err["message"]
    assert "confirm_large" in err["hint"]


def test_every_channel_over_the_budget_while_it_runs_is_one_solve_too_large(tmp_path, monkeypatch):
    """Review S I2: when the only channel goes over the run budget while it runs, the one error is
    solve_too_large (not a StopIteration from the codes' priority) with the hint that helps."""
    from coppernicus.engine import ac
    monkeypatch.setattr(ac, "total_memory_bytes", lambda: 2000)
    monkeypatch.setattr(service, "machine_memory_bytes", lambda: 10 ** 15)
    with pytest.raises(ServiceError) as e:
        _solve(_project(tmp_path, [_line_channel()]))
    assert e.value.code == "solve_too_large" and "LINE" in e.value.message and "run budget" in e.value.message
    assert "confirm_large" in e.value.hint


def test_said_hears_the_extraction_estimate_before_the_extraction(tmp_path):
    """Review S M2 and M3: the extraction's estimate is heard before any leg is extracted and the
    transient's (with its time, a measured per-step figure) once the circuit is built; the transient's
    progress comes as whole percents (M4)."""
    events = []
    doc = _solve(_project(tmp_path, [_line_channel()]),
                 said=lambda name, est: events.append(("said", est["stage"], est)),
                 progress=lambda text: events.append(("progress", text, None)))
    stages = [e[1] for e in events if e[0] == "said"]
    assert stages == ["extraction", "transient"]
    first_leg = next(i for i, e in enumerate(events) if e[0] == "progress" and ": leg " in e[1])
    assert events.index(next(e for e in events if e[1] == "extraction")) < first_leg
    tr = next(e[2] for e in events if e[1] == "transient")["transient"]
    assert tr["time_s"] > 0 and tr["time_per_step_s"] > 0
    assert doc["estimate"]["channels"][0]["transient"]["time_s"] == pytest.approx(tr["time_s"], rel=EXACT,
                                                                                  abs=0.0)
    percents = [e[1] for e in events if e[0] == "progress" and e[1].endswith(" %")]
    assert percents and percents[-1].endswith(": 100 %") and len(percents) <= 2 * 101


def test_cancelling_inside_the_transient_stops_the_solve(tmp_path):
    """Review S M13: a cancel asked once the transient has started is heard there (cancelled)."""
    started = []

    def progress(text):
        if "transient" in text:
            started.append(text)
    with pytest.raises(ServiceError) as e:
        _solve(_project(tmp_path, [_line_channel()]), progress=progress, cancelled=lambda: bool(started))
    assert e.value.code == "cancelled" and started


def test_si_extract_takes_the_session_solve_lock(tmp_path):
    """Review S M13: si_extract (an MCP tool) holds the session's solve lock, as solve_si and the PDN
    solves do, so two calls never share the extraction cache at once."""
    session = Session(out_dir=tmp_path / "out")
    held = []

    class Lock:
        def __enter__(self):
            held.append(True)

        def __exit__(self, *exc):
            return False
    session._solve_lock = Lock()
    service.si_extract(_project(tmp_path, [_line_channel()]), session=session, workers=1)
    assert held


def test_the_pi_copper_thickness_warning_reaches_the_solve(tmp_path):
    """Review S M5: si_solve warns, as si_extract does, that settings.copper_thickness_mm (a PI what-if)
    is not applied to SI."""
    path = _project(tmp_path, [_line_channel()], extra={"settings": {"copper_thickness_mm": {"F.Cu": 0.07}}})
    doc = _solve(path)
    assert any("copper_thickness_mm" in w and "not applied to SI" in w for w in doc["warnings"])


# ---------------------------------------------------------------------- project-load warnings

def test_project_load_warnings_reach_the_document_not_stderr(tmp_path):
    """Step D note: Project.load's Python warnings (two copper temperatures here) are captured into the
    document's warnings; none is issued to the caller."""
    path = _project(tmp_path, [_line_channel()], extra={"settings": {"copper_temp_c": 20.0}})
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["si"]["options"] = {"copper_temp_c": 45.0}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        doc = _solve(path)
        ext = service.si_extract(path, out_dir=tmp_path / "ext", workers=1)
    assert not [w for w in caught if issubclass(w.category, ProjectWarning)]
    for d in (doc, ext):
        assert any("copper_temp_c" in w and "differs" in w for w in d["warnings"]), d["warnings"]


# ---------------------------------------------------------------------- write_project and si:

def test_write_project_accepts_and_keeps_the_si_block(tmp_path):
    """Brief 2.6: write_project accepts ``si`` (the whole block, checked by the loader) and keeps it
    through a later edit that does not give it."""
    board = tmp_path / "board.kipi.json"
    S.save_snapshot(S.microstrip_board(), board)
    session = Session(out_dir=tmp_path / "out")
    path = tmp_path / "w.coppernicus.yml"
    si = {"channels": [_line_channel()]}
    session.write_project(path, board, si=si)
    assert Project.load(path).si.channels[0].name == "LINE"
    session.write_project(path, settings={"copper_temp_c": 25.0}, overwrite=True)
    project = Project.load(path)
    assert project.si.channels[0].driver.simple.r_out_ohm == R_OUT_OHM
    assert project.settings.copper_temp_c == 25.0


def test_a_save_never_names_its_temporary_file(tmp_path):
    """Step D note: write_project checks the file through a temporary copy; neither its warnings nor
    its errors name that copy."""
    board = tmp_path / "board.kipi.json"
    S.save_snapshot(S.microstrip_board(), board)
    session = Session(out_dir=tmp_path / "out")
    path = tmp_path / "w.coppernicus.yml"
    si = {"channels": [_line_channel()], "options": {"copper_temp_c": 45.0}}
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        out = session.write_project(path, board, si=si, settings={"copper_temp_c": 20.0})
    texts = [str(w.message) for w in caught] + list(out["warnings"])
    assert not any(".tmp" in x for x in texts), texts
    assert not [w for w in caught if issubclass(w.category, ProjectWarning)]
    assert any("copper_temp_c" in w for w in out["warnings"])
    bad = {"channels": [{**_line_channel(), "stimulus": {"kind": "step"}}]}       # step needs stop_s
    with pytest.raises(ServiceError) as e:
        session.write_project(path, board, si=bad, overwrite=True)
    assert e.value.code == "invalid_project" and ".tmp" not in e.value.message


def test_the_closed_form_board_is_the_microstrip():
    """The closed-form channel runs on the synthetic microstrip (U1.1 -> 40 mm F.Cu -> U2.1)."""
    assert Microstrip.X1 - Microstrip.X0 == 40.0


# ---------------------------------------------------------------------- cancel inside a leg; walk reuse

def _leg_started(events):
    """A progress callback recording when a leg's extraction starts (``"<channel>: leg N on ..."``)."""
    def progress(text):
        if ": leg " in text:
            events.append(text)
    return progress


@pytest.mark.parametrize("verb", ["si_extract", "solve_si"])
def test_a_cancel_during_a_leg_s_extraction_is_cancelled_not_a_blocked_channel(tmp_path, monkeypatch, verb):
    """A cancel once a leg's extraction has started is heard inside it (the engine raises Cancelled
    within one walk or cut batch) and is the call's E.CANCELLED: never that channel's failure, and the
    leg's extraction does not run to its end (its discontinuities are never looked for)."""
    started, failed, ended = [], [], []
    real_failed, real_disc = service._failed, service.channel_discontinuities
    monkeypatch.setattr(service, "_failed", lambda *a: (failed.append(a), real_failed(*a))[1])
    monkeypatch.setattr(service, "channel_discontinuities", lambda *a, **k: (ended.append(1),
                                                                             real_disc(*a, **k))[1])
    path = _project(tmp_path, [_line_channel()])
    run = getattr(service, verb)
    with pytest.raises(ServiceError) as e:
        run(path, out_dir=tmp_path / "out", workers=1, progress=_leg_started(started),
            cancelled=lambda: bool(started))
    assert e.value.code == "cancelled" and started
    assert not failed and not ended


def test_a_cancel_while_the_circuit_is_built_is_cancelled_and_stops_the_channel_inputs(tmp_path, monkeypatch):
    """Step E fix wave (sectperf carry): the cancel reaches build.channel_inputs (its walk re-extracts the
    channel's paths through the cache). A cancel asked once the service says "building the circuit" is
    the call's E.CANCELLED, never a blocked or failed channel, and channel_inputs extracts no path after
    it (before, it ran to its end and the check after it said cancelled)."""
    from coppernicus.engine.si import build as B
    building, after, failed = [], [], []
    real_extract, real_failed = B.extract_channel, service._failed
    monkeypatch.setattr(B, "extract_channel", lambda *a, **k: (after.append(1), real_extract(*a, **k))[1])
    monkeypatch.setattr(service, "_failed", lambda *a: (failed.append(a), real_failed(*a))[1])

    def progress(text):
        if "building the circuit" in text:
            building.append(text)
    with pytest.raises(ServiceError) as e:
        _solve(_project(tmp_path, [_line_channel()]), workers=1, progress=progress,
               cancelled=lambda: bool(building))
    assert e.value.code == "cancelled" and building
    assert after == [] and not failed


def test_the_extraction_reuses_the_estimate_s_walk_with_the_same_document(tmp_path, monkeypatch):
    """One PathCutter per leg, built by the estimate and handed to the extraction: one walk fewer per
    leg, and the document is the same, bit for bit (bar the times), as with a walk of its own."""
    from coppernicus.engine.si import sections as sec
    walks = []
    real_walk = sec._channel_sections
    monkeypatch.setattr(sec, "_channel_sections", lambda *a, **k: (walks.append(1), real_walk(*a, **k))[1])
    path = _project(tmp_path, [_line_channel()])

    def run(tag):
        monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / f"cache-{tag}"))      # each one cold
        walks.clear()
        doc = service.si_extract(path, out_dir=tmp_path / "out", workers=1)
        doc["stats"].pop("total_s")
        for ch in doc["channels"]:
            ch.pop("timing_s")
        return doc, len(walks)

    shared, n_shared = run("shared")
    real_extract = service._extract
    monkeypatch.setattr(service, "_extract", lambda *a, **k: real_extract(*a, **{**k, "cutters": None}))
    own, n_own = run("own")
    # exact: the claim is bit-identity (constraint 9's tolerance does not apply to it)
    assert shared == own
    assert n_shared == n_own - shared["stats"]["legs"] and n_shared >= 1


# ---------------------------------------------------------------------- the coupling window's cap

def _capped_project(tmp_path):
    """The neighbour board's line from a 0.5 mm window, capped at 2 ×: AGG beyond 0.5 mm couples, so
    the window doubles to 1 mm and stops there (si.options.max_window_factor)."""
    data = {"channels": [_line_channel()], "options": {"window_mm": 0.5, "max_window_factor": 2}}
    return _project(tmp_path, [], board=S.neighbour_board, extra={"si": data})


def _cap_warnings(warnings):
    return [w for w in warnings if "reached the coupling-window cap" in w]


def test_a_capped_window_is_one_warning_per_channel_with_its_count_and_never_a_fail(tmp_path):
    """Owner ruling 2026-12-04: sections whose window stops at the cap are counted per channel in the
    extraction document and said once per channel (the window reached, that copper beyond it is not
    checked, how to raise the cap); they block nothing, in si_extract and in solve_si."""
    path = _capped_project(tmp_path)
    doc = service.si_extract(path, out_dir=tmp_path / "out", workers=1)
    (ch,) = doc["channels"]
    n = ch["counts"]["window_capped_sections"]
    assert n >= 1 and doc["stats"]["window_capped_sections"] == n
    (w,) = _cap_warnings(ch["warnings"])
    assert w.startswith(f"{n} section(s)") and "coupling of copper beyond 1 mm on F.Cu not checked" in w
    assert "max_window_factor = 2" in w and "raise si.options.max_window_factor" in w
    assert len(_cap_warnings(doc["warnings"])) == 1
    assert not any(s["blocking"] for leg in ch["legs"] for s in leg["segments"])
    solved = _solve(path, workers=1)
    assert solved["verdict"] != "fail" and not solved.get("blocked")
    (sch,) = solved["channels"]
    assert len(_cap_warnings(sch["extraction"]["warnings"])) == 1
    assert len(_cap_warnings(solved["warnings"])) == 1             # the build's re-read adds no second one


@pytest.mark.parametrize("board, said", [(S.no_reference_board, 1), (S.microstrip_board, 0)])
def test_a_plane_further_than_the_window_is_one_warning_per_channel(tmp_path, board, said):
    path = _project(tmp_path, [_line_channel()], board=board)
    (ch,) = service.si_extract(path, out_dir=tmp_path / "out", workers=1, super_quick=True)["channels"]
    found = [w for w in ch["warnings"] if "coupling window: over 10.000 mm the line faces no plane" in w]
    assert len(found) == said and all(w.startswith("leg 0 (SIG), super quick level") for w in found)


def test_the_cap_reaches_the_extraction_settings(tmp_path):
    path = _capped_project(tmp_path)
    doc = service.si_extract(path, out_dir=tmp_path / "out", workers=1)
    assert doc["settings"]["max_window_factor"] == 2.0
