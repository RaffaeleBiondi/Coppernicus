"""The SPICE export of an SI channel (Task 2.7, spec D13, A7): ``si_export_spice`` in the service,
``coppernicus si export --spice PATH`` and the MCP tool ``si_export_spice`` write the built circuit of a
channel and corner at the accepted step, the header carrying the version and the assumptions, never
``.control``, ``shell`` or ``.include``, never an absolute path. The gate (skipped without ngspice;
COPPERNICUS_REQUIRE_NGSPICE=1 makes a missing ngspice fail instead, the ubuntu CI leg): on the example
channels, the exported netlist run in ngspice with its maximum step forced to the native step h agrees
with the native waveform within 1 % of the swing at every native sample. Only the examples' synthetic
channels are exported."""

from __future__ import annotations

import csv
import json
import os
import time
from pathlib import Path

import numpy as np
import pytest
from si_ngspice import NGSPICE, run_ngspice
from test_si_cli import _cli

from coppernicus.engine.si.spice_export import SpiceNetlist, netlist_problems
from coppernicus.service import ServiceError
from coppernicus.service import si as service

ROOT = Path(__file__).resolve().parents[1]
SI_EXAMPLES = ROOT / "examples" / "si"
EXAMPLES = [("si-relaxed", "CLK"), ("si-line", "LINE")]
GATE_SWING = 0.01                     # max |native - ngspice| <= 1 % of the swing, every native sample


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))


def _native(doc_channel, corner="nominal"):
    """(times, {pin: volts}) of one corner from ``si solve``'s waveform CSV."""
    rows = [r for r in csv.DictReader(open(doc_channel["waveform_csv"], encoding="utf-8"))
            if r["corner"] == corner]
    t = np.array([float(r["time_s"]) for r in rows])
    return t, {p: np.array([float(r[f"{p}_v"]) for r in rows]) for p in doc_channel["probes"]}


@pytest.mark.parametrize("name,channel", EXAMPLES)
def test_the_export_is_the_channel_at_its_accepted_step_with_a_safe_header(tmp_path, name, channel, si_row):
    """The netlist of the example channel: the grammar check of 0.5 passes on builder output (element
    lines, .tran, .end only; no .control, shell or .include), the .tran step is the corner's accepted
    step and the stop the solve's window, the header names the version, the channel and the
    assumptions, and no absolute path is written; each probe's netlist vector is returned."""
    si_row("2.7-safety", case="the example channels")
    path = SI_EXAMPLES / f"{name}.coppernicus.yml"
    doc = service.si_export_spice(path, channel, tmp_path / "net" / "c.cir")
    solved = service.solve_si(path, channel, out_dir=tmp_path / "solve")
    (ch,) = solved["channels"]
    text = Path(doc["netlist_file"]).read_text(encoding="ascii")
    assert netlist_problems(text) == []
    low = text.lower()
    assert ".control" not in low and "shell" not in low and ".include" not in low and ".lib" not in low
    assert doc["step_s"] == ch["corners"]["nominal"]["step_s"]
    assert doc["stop_s"] == ch["stimulus"]["window_stop_s"]
    tran = [ln for ln in text.splitlines() if ln.startswith(".tran ")]
    assert len(tran) == 1 and float(tran[0].split()[1]) == pytest.approx(doc["step_s"], rel=1e-12, abs=0.0)
    head = [ln for ln in text.splitlines() if ln.startswith("*")]
    assert head[0].startswith("* Coppernicus ") and any(f"channel {channel}" in ln for ln in head)
    assert any("Assumptions" in ln for ln in head) and len(head) > 10
    assert any("accepted step" in a for a in doc["assumptions"])
    assert all(ln.isascii() for ln in text.splitlines())
    assert str(tmp_path) not in text and str(ROOT) not in text and "/Users/" not in text
    assert set(doc["probes"]) == set(ch["probes"])
    for vector in doc["probes"].values():
        assert vector.startswith("v(") and vector[2:-1] in text
    assert doc["size_bytes"] == len(text.encode("ascii")) and doc["kind"] == "si_export"
    assert doc["corner"] == "nominal" and doc["project"] == path.name


def test_export_refusals(tmp_path):
    path = SI_EXAMPLES / "si-relaxed.coppernicus.yml"
    for bad in ("c.kicad_pcb", "p.coppernicus.yml", "c"):
        with pytest.raises(ServiceError) as e:
            service.si_export_spice(path, "CLK", tmp_path / bad)
        assert e.value.code == "invalid_input" and ".cir" in e.value.hint
    with pytest.raises(ServiceError) as e:
        service.si_export_spice(path, "CLK", tmp_path / "c.cir", corner="max")
    assert e.value.code == "invalid_input" and "nominal" in e.value.message
    with pytest.raises(ServiceError) as e:
        service.si_export_spice(path, "NOPE", tmp_path / "c.cir")
    assert "NOPE" in e.value.message


def test_si_export_cli_and_a_default_path(tmp_path, capsys):
    path = SI_EXAMPLES / "si-line.coppernicus.yml"
    rc, out = _cli(["si", "export", str(path), "--spice", str(tmp_path / "line.cir"), "--json"], capsys)
    doc = json.loads(out)
    assert rc == 0 and Path(doc["netlist_file"]) == (tmp_path / "line.cir").resolve()
    assert doc["channel"] == "LINE"                               # the project's one channel
    rc, out = _cli(["si", "export", str(path), "--spice", str(tmp_path / "line.cir")], capsys)
    assert rc == 0 and "Netlist:" in out and "v(" in out
    rc, out = _cli(["si", "export", str(path), "--spice", str(tmp_path / "x.txt"), "--json"], capsys)
    assert rc == 2 and json.loads(out)["error"]["code"] == "invalid_input"
    doc = service.si_export_spice(path, out_dir=tmp_path / "default")
    assert Path(doc["netlist_file"]).parent == (tmp_path / "default").resolve()
    assert Path(doc["netlist_file"]).suffix == ".cir"


def test_the_export_carries_what_the_solve_reports_once_each(tmp_path):
    """Review S M6 and the queued de-duplication: the netlist's header and the export document carry
    the solve's assumptions (window rule, references, legs, ...) and its warnings (the pads' closed forms
    outside their validity range bear on the exported circuit), in ASCII, each once; a channel input's
    "net X, path N: words" is not repeated beside the extraction's "leg M (X): words"."""
    path = SI_EXAMPLES / "si-relaxed.coppernicus.yml"
    doc = service.si_export_spice(path, "CLK", tmp_path / "c.cir")
    solved = service.solve_si(path, "CLK", out_dir=tmp_path / "solve")
    ascii_ = service._ascii
    for a in solved["assumptions"]:
        assert ascii_(a) in doc["assumptions"], a[:60]
    for w in solved["warnings"]:
        assert ascii_(w.removeprefix("CLK: ")) in doc["warnings"], w[:60]
    for out in (doc["assumptions"], doc["warnings"], solved["warnings"], solved["assumptions"]):
        assert len(out) == len(set(out))
    pads = [w for w in solved["warnings"] if "radius_over_height" in w]
    assert len(pads) == 4 and all(": leg " in w for w in pads)          # 4 pads, each said once
    text = Path(doc["netlist_file"]).read_text(encoding="ascii")
    assert "radius_over_height" in text and "?" not in text          # every sign spelled in ASCII


def test_a_duplicate_key_project_exports_each_warning_once(tmp_path):
    """The queued de-duplication, the review's probe: a project with a duplicate top-level key gave
    repeated warning lines in the export's document and header."""
    import yaml
    path = SI_EXAMPLES / "si-line.coppernicus.yml"
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    data["board"] = str((SI_EXAMPLES / "si.kicad_pcb").resolve())
    dup = tmp_path / "dup.coppernicus.yml"
    dup.write_text(yaml.safe_dump(data, sort_keys=False) + "rails: []\n", encoding="utf-8")
    doc = service.si_export_spice(dup, None, tmp_path / "d.cir")
    assert any("key rails is given twice" in w for w in doc["warnings"]), doc["warnings"]
    assert len(doc["warnings"]) == len(set(doc["warnings"]))
    head = [ln for ln in Path(doc["netlist_file"]).read_text(encoding="ascii").splitlines()
            if ln.startswith("* ") and "given twice" in ln]
    assert len(head) == len(set(head)) >= 1


def test_the_export_checks_its_path_and_channel_before_any_work(tmp_path, monkeypatch):
    """Review S M7 and M8: ``.net`` (KiCad's netlist) is no netlist name here; a bad path or an unnamed
    channel of a multi-channel project is refused before the project's channels are planned or
    extracted."""
    planned = []
    real = service._plan
    monkeypatch.setattr(service, "_plan", lambda *a, **k: planned.append(1) or real(*a, **k))
    assert ".net" not in service.SPICE_SUFFIXES
    path = SI_EXAMPLES / "si-relaxed.coppernicus.yml"
    for bad in ("board.net", "c.kicad_pcb"):
        with pytest.raises(ServiceError) as e:
            service.si_export_spice(path, "CLK", tmp_path / bad)
        assert e.value.code == "invalid_input" and ".net" not in e.value.hint
    two = tmp_path / "two.coppernicus.yml"
    import yaml
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["board"] = str((SI_EXAMPLES / "si.kicad_pcb").resolve())
    data["si"]["channels"].append(dict(data["si"]["channels"][0], name="CLK2"))
    two.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    with pytest.raises(ServiceError) as e:
        service.si_export_spice(two, None, tmp_path / "c.cir")
    assert e.value.code == "invalid_input" and "CLK2" in e.value.message
    assert planned == []


def test_ngspice_is_there_when_required():
    """The ubuntu CI leg sets COPPERNICUS_REQUIRE_NGSPICE=1: there the gate below must run, never skip."""
    if os.environ.get("COPPERNICUS_REQUIRE_NGSPICE") != "1":
        pytest.skip("COPPERNICUS_REQUIRE_NGSPICE is not 1")
    assert NGSPICE is not None, "COPPERNICUS_REQUIRE_NGSPICE=1 but ngspice is not on PATH"


@pytest.mark.skipif(NGSPICE is None, reason="ngspice is not installed (dev/CI oracle, spec D13)")
@pytest.mark.parametrize("name,channel", EXAMPLES)
def test_gate_the_exported_example_channels_run_in_ngspice_as_natively(tmp_path, name, channel, si_row):
    """Gate (brief 2.7, E4 M2 "ngspice oracle job green"): ngspice on the exported example channel, its
    maximum internal step the native step h (the .tran line), agrees with the native waveform within
    1 % of the swing at every native sample of every probe. The export's size and ngspice's time are
    printed (recorded in the task report)."""
    path = SI_EXAMPLES / f"{name}.coppernicus.yml"
    doc = service.si_export_spice(path, channel, tmp_path / "c.cir")
    solved = service.solve_si(path, channel, out_dir=tmp_path / "solve")
    (ch,) = solved["channels"]
    t, native = _native(ch)
    assert t[1] - t[0] == pytest.approx(doc["step_s"], rel=1e-9, abs=0.0)
    text = Path(doc["netlist_file"]).read_text(encoding="ascii")
    names = {pin: vector[2:-1] for pin, vector in doc["probes"].items()}
    net = SpiceNetlist(text, names, {}, doc["step_s"], doc["stop_s"])
    t0 = time.perf_counter()
    raw = run_ngspice(net)
    seconds = time.perf_counter() - t0
    swing = ch["model"]["driver"]["v_high_v"] - ch["model"]["driver"]["v_low_v"]
    worst = 0.0
    for pin in ch["probes"]:
        spice = np.interp(t, raw.times_s, raw.vectors[f"v({names[pin]})"])
        worst = max(worst, float(np.max(np.abs(native[pin] - spice))) / swing)
    print(f"\nexport {name}/{channel}: {doc['size_bytes']} bytes, ngspice {seconds:.2f} s, worst "
          f"{100 * worst:.4f} % of the swing (gate {100 * GATE_SWING:g} %), h {doc['step_s']:.4g} s")
    si_row("2.7-ngspice", worst, GATE_SWING, case=f"{name} {channel}")
    assert worst <= GATE_SWING
