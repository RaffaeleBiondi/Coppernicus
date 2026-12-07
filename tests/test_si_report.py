"""The ``si solve`` HTML report (Task 2.6, ``report.write_si_report``): one offline page that references
only its own PNGs (the solve's waveform and Z0 plots, inside the page) and holds every verdict with its
source, the accuracy line of each corner, the measurement table, the assumptions and the warnings.
Structure test, as ``tests/test_report.py``. Synthetic board only."""

from __future__ import annotations

import base64
import html
import re
from pathlib import Path

import pytest
from test_si_service import _example_line_copy, _line_channel, _project, _solve

from coppernicus.report import write_si_report
from coppernicus.service import si as service
from coppernicus.signal_integrity import solve_text, write_solve_csv

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "si"


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))


@pytest.fixture(scope="module")
def solved(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("report")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache-report")))
        doc = _solve(_project(tmp, [_line_channel(limits={"overshoot_v": 2.0, "delay_max_s": 50e-12})]))
    return tmp, doc


def test_the_report_is_one_offline_page_with_only_its_own_pngs(solved, si_row):
    si_row("2.6-report", case="one offline page, only its own PNGs")
    tmp, doc = solved
    path = write_si_report(doc, tmp / "html" / "si.html", project="p.coppernicus.yml",
                           board_name="board.kipi.json")
    text = path.read_text(encoding="utf-8")
    assert "http://" not in text and "https://" not in text and "href=" not in text
    srcs = re.findall(r'\bsrc\s*=\s*"([^"]*)"', text)
    pngs = {base64.b64encode(Path(p).read_bytes()).decode("ascii")
            for ch in doc["channels"] for p in (ch["waveform_png"], ch["z0_png"])}
    assert srcs and len(srcs) == len(pngs)
    for s in srcs:
        assert s.startswith("data:image/png;base64,") and s.split(",", 1)[1] in pngs
    assert str(tmp) not in text and "/Users/" not in text and "\\\\" not in text


def test_the_report_holds_every_verdict_with_its_source_and_the_accuracy_line(solved, si_row):
    si_row("2.6-report", case="every verdict with its source, the accuracy line")
    tmp, doc = solved
    text = html.unescape(write_si_report(doc, tmp / "v.html").read_text(encoding="utf-8"))
    (ch,) = doc["channels"]
    corner = ch["corners"]["nominal"]
    merely_ranked = {(v["probe"], v["edge_index"], v["item"]) for v in corner["ranked"]}
    for v in corner["verdicts"]:
        if (v["probe"], v["edge_index"], v["item"]) in merely_ranked:
            continue                                      # in the measurement table (review S I1)
        row = re.search(rf"<tr data-item=\"{re.escape(v['item'])}\" data-edge=\"{v['edge_index']}\" "
                        rf"data-probe=\"{re.escape(v['probe'])}\"[^>]*>(.*?)</tr>", text, re.S)
        assert row, v["item"]
        assert v["verdict"].upper().replace("_", " ") in row.group(1)
        if v["source"]:
            assert v["source"]["text"] in row.group(1)
    acc = corner["accuracy"]
    assert re.search(r"Accuracy \(nominal\): time step [0-9.]+ ps; timestep error [0-9.]+ mV", text)
    assert f"{acc['timestep_err_pct_of_swing']:.3g} % of the swing" in text
    assert "delay_50_s" in text and "FAIL" in text and f"Verdict: {doc['verdict']}" in text
    for a in doc["assumptions"][:3]:
        assert a in text
    for w in doc["warnings"]:
        assert w in text


def test_the_report_has_a_measurement_table_per_probe_and_edge(solved):
    tmp, doc = solved
    text = write_si_report(doc, tmp / "m.html").read_text(encoding="utf-8")
    (ch,) = doc["channels"]
    for pin, probe in ch["corners"]["nominal"]["probes"].items():
        for k, _ in enumerate(probe["edges"]):
            assert f'data-measure="nominal:{pin}:{k}"' in text


def _three_outputs(doc, folder):
    """The solve document's HTML page, its text report and its ``--csv`` rows (header first)."""
    import csv
    page = html.unescape(write_si_report(doc, folder / "r.html").read_text(encoding="utf-8"))
    text = "\n".join(solve_text(doc))
    with open(write_solve_csv(doc, folder / "r.csv"), encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    return page, text, rows


@pytest.fixture(scope="module")
def tight_doc(tmp_path_factory):
    """The examples' si-tight project (exit 1): its Z0 sections fail against z0_min_ohm 50.5."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache-tight")))
        return service.solve_si(EXAMPLES / "si-tight.coppernicus.yml",
                                out_dir=tmp_path_factory.mktemp("tight"))


def test_every_listed_verdict_is_in_the_html_text_and_csv_z0_included(tight_doc, tmp_path):
    """Review S I1 (si-tight; the review's probe: Z0 49.7 ohm below z0_min_ohm 50.5 was in no output): the
    document's failed and not judged entries decide the verdict; each one, Z0 sections and waveform
    entries alike, is in all three outputs with its value, limit, source and reason, read straight from
    the document's lists (the numbers are the document's own: the example board's Z0 may move)."""
    doc = tight_doc
    listed = doc["failed"] + doc["not_judged"]
    z0 = [x for x in listed if x["check"] == "z0"]
    assert z0 and all(x["source"]["key"].startswith("limits.z0_") for x in z0)          # M9
    page, text, rows = _three_outputs(doc, tmp_path)
    for x in z0:
        for out in (page, text):
            assert f"{x['z_ohm']:.4g}" in out and f"{x['limit_ohm']:.4g}" in out and x["reason"] in out
        assert x["source"]["text"] in page and "below z0_min_ohm 50.5" in x["reason"]
    z0_rows = [r for r in rows if r["check"] == "z0"]
    assert len(z0_rows) == len(z0)
    for x, r in zip(z0, z0_rows):
        assert r["item"] == "z0_ohm" and r["probe"] == x["item"] and float(r["value"]) == x["z_ohm"]
        assert float(r["limit"]) == x["limit_ohm"] == 50.5 and r["limit_kind"] == "min"
        assert r["source"] == x["source"]["text"] and r["verdict"] == x["verdict"]
        assert r["reason"] == x["reason"]
    waveform = [x for x in listed if x["check"] == "waveform"]
    assert waveform
    for x in waveform:
        assert re.search(rf'<tr data-item="{re.escape(x["item"])}" data-edge="{x["edge_index"]}" '
                         rf'data-probe="{re.escape(x["probe"])}"', page), x["item"]
        assert re.search(rf"{x['verdict'].upper()} +{re.escape(x['probe'])} edge {x['edge_index']} "
                         rf"{re.escape(x['item'])}:", text), x["item"]
        assert any(r["check"] == "waveform" and r["item"] == x["item"] and r["probe"] == x["probe"]
                   and r["edge_index"] == str(x["edge_index"]) and r["verdict"] == x["verdict"]
                   for r in rows), x["item"]


def test_a_channel_without_thresholds_says_why_it_is_not_judged_in_every_output(tmp_path):
    """Review S I1 (si-line without thresholds and limits, exit 3): the 5 entries not judged for want of
    input thresholds are in the HTML, the text and the CSV with their reason, so a reader can tell
    why the run exited 3."""
    path = _example_line_copy(tmp_path, receivers=[{"pin": "U4.1", "simple": {"c_in_f": 0.0},
                                                    "confirmed": True}], limits={})
    doc = service.solve_si(path, out_dir=tmp_path / "out")
    assert doc["verdict"] == "not_judged" and not doc["failed"]
    held = doc["not_judged"]
    assert {x["item"] for x in held} == {"vil_crossings", "vih_crossings", "noise_margin_v",
                                         "ringback_margin_v", "delay_threshold_s"}
    page, text, rows = _three_outputs(doc, tmp_path)
    reason = held[0]["reason"]
    assert reason.startswith("no input thresholds") and all(x["reason"] == reason for x in held)
    for x in held:
        assert re.search(rf'<tr data-item="{re.escape(x["item"])}" data-edge="{x["edge_index"]}"', page)
        assert re.search(rf"NOT_JUDGED +{re.escape(x['probe'])} edge {x['edge_index']} {x['item']}:", text)
        assert any(r["item"] == x["item"] and r["verdict"] == "not_judged" and r["reason"] == reason
                   for r in rows)
    assert reason in page and reason in text
