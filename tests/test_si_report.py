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
from test_si_service import _line_channel, _project, _solve

from coppernicus.report import write_si_report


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


def test_the_report_is_one_offline_page_with_only_its_own_pngs(solved):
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


def test_the_report_holds_every_verdict_with_its_source_and_the_accuracy_line(solved):
    tmp, doc = solved
    text = html.unescape(write_si_report(doc, tmp / "v.html").read_text(encoding="utf-8"))
    (ch,) = doc["channels"]
    corner = ch["corners"]["nominal"]
    for v in corner["verdicts"]:
        if v["verdict"] == "not_judged" and v["limit"] is None:
            continue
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
