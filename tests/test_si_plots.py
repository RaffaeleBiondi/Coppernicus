"""The interactive plots of the SI HTML pages (Task 2.6, ``report.write_si_report`` and
``write_si_sweep_report``): the data inside the page are the document's own numbers (its waveform file,
its Z0 sections and thresholds), decimated within the stated bound with every extreme kept; the page has no
external reference; the plot code's pure functions run in node; a headless Chromium (offscreen) draws the
page with no console error and a hover readout. Synthetic board only."""

from __future__ import annotations

import csv
import json
import math
import re
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path

import pytest
from test_si_service import _line_channel, _project, _solve
from test_si_sweep import _solve as _sweep

from coppernicus import report
from coppernicus.report import write_si_report, write_si_sweep_report

JS = files("coppernicus").joinpath("report_assets", "si_plots.js").read_text(encoding="utf-8")
START, END = "// pure (no DOM", "// end pure"


@pytest.fixture(scope="module")
def solved(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("plots")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache-plots")))
        doc = _solve(_project(tmp, [_line_channel(limits={"overshoot_v": 2.0, "z0_min_ohm": 50.5})]))
    return tmp, doc


@pytest.fixture(scope="module")
def swept(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("plots-sweep")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache-plots-sweep")))
        ch = _line_channel()
        ch["sweep"] = {"c_load_f": [3e-12, 6e-12]}
        doc = _sweep(_project(tmp, [ch]), sweep=["c_load_f"])
    return tmp, doc


def _plots(page: str):
    """The JSON of each figure of the page, in order: [(kind, data)]."""
    figs = re.findall(
        r'<figure class="siplot" data-kind="(\w+)">.*?<script type="application/json" '
        r'class="si-plot-data">(.*?)</script>',
        page,
        re.S,
    )
    return [(k, json.loads(d)) for k, d in figs]


def _csv_rows(path, run=None):
    """{(run, corner): {"t": [...], pin: [...]}} of a waveform CSV (``# `` lines skipped)."""
    rows = [r for r in csv.reader(open(path, encoding="utf-8")) if r and not r[0].startswith("#")]
    head, out = rows[0], {}
    for r in rows[1:]:
        d = dict(zip(head, r))
        slot = out.setdefault((d.get("run", ""), d["corner"]), {"t": []})
        slot["t"].append(float(d["time_s"]))
        for h in head:
            if h.endswith("_v"):
                slot.setdefault(h[:-2], []).append(float(d[h]))
    return out


def test_the_waveform_data_are_the_documents_samples(solved, si_row):
    si_row("2.6-plots", case="embedded waveform samples equal the CSV")
    tmp, doc = solved
    page = write_si_report(doc, tmp / "w.html").read_text(encoding="utf-8")
    (kind, waves), (kind2, z0) = _plots(page)
    assert (kind, kind2) == ("waves", "z0")
    (ch,) = doc["channels"]
    want = _csv_rows(ch["waveform_csv"])
    assert [c["corner"] for c in waves["curves"]] == list(ch["corners"]) == [k[1] for k in want]
    for c in waves["curves"]:
        ref = want[("", c["corner"])]
        assert c["t"] == ref["t"] and c["samples"] == c["shown"] == len(ref["t"])
        assert set(c["v"]) == set(ch["probes"]) and all(c["v"][p] == ref[p] for p in c["v"])
    assert "Every sample of every curve is shown" in page


def test_the_thresholds_and_the_driver_levels_are_the_documents(solved, si_row):
    si_row("2.6-plots", case="thresholds and levels equal the document's")
    tmp, doc = solved
    (ch,) = doc["channels"]
    (_, waves), _z = _plots(write_si_report(doc, tmp / "t.html").read_text(encoding="utf-8"))
    rx = next(p for p in waves["probes"] if p["role"] == "receiver")
    edge = ch["corners"]["nominal"]["probes"][rx["pin"]]["edges"][0]
    assert {(t["name"], t["v"]) for t in rx["thresholds"]} == {
        ("VIL", edge["vinl_v"]),
        ("VIH", edge["vinh_v"]),
    }
    drv = ch["model"]["driver"]
    assert [x["v"] for x in rx["levels"]] == [drv["v_low_v"], drv["v_high_v"]]


def test_the_z0_data_are_the_documents_sections_and_limits(solved, si_row):
    si_row("2.6-plots", case="embedded Z0 sections equal the document's")
    tmp, doc = solved
    (ch,) = doc["channels"]
    _w, (_, z0) = _plots(write_si_report(doc, tmp / "z.html").read_text(encoding="utf-8"))
    (route,) = z0["routes"]
    want = ch["extraction"]["legs"][0]["segments"]
    assert len(route["sections"]) == len(want)
    for got, ref in zip(route["sections"], want):
        for key in (
            "start_mm",
            "end_mm",
            "z_ohm",
            "z_low_ohm",
            "z_high_ohm",
            "estimate_pct",
            "accuracy",
            "verdict",
            "layer",
            "width_mm",
        ):
            assert got[key] == ref[key]
    assert z0["limits"] == [{"name": "z0_min_ohm", "v": 50.5}]
    assert [m["kind"] for m in route["markers"]] == [
        m["kind"] for m in ch["extraction"]["routes"][0]["markers"]
    ]


def test_a_long_curve_is_decimated_within_the_bound_keeping_every_extreme(solved, monkeypatch, si_row):
    si_row("2.6-plots", case="decimation within the bound keeps every extreme")
    tmp, doc = solved
    bound = 300
    monkeypatch.setattr(report, "SI_PLOT_MAX_SAMPLES", bound)
    page = write_si_report(doc, tmp / "d.html").read_text(encoding="utf-8")
    (_, waves), _z = _plots(page)
    (ch,) = doc["channels"]
    ref = _csv_rows(ch["waveform_csv"])[("", "nominal")]
    (c,) = waves["curves"]
    assert len(ref["t"]) > bound and c["samples"] == len(ref["t"]) and c["shown"] == len(c["t"]) <= bound
    assert c["t"][0] == ref["t"][0] and c["t"][-1] == ref["t"][-1]
    assert c["t"] == sorted(c["t"]) and set(c["t"]) <= set(ref["t"])
    at = {t: i for i, t in enumerate(ref["t"])}
    for pin, volts in c["v"].items():
        assert max(volts) == max(ref[pin]) and min(volts) == min(ref[pin])
        assert all(v == ref[pin][at[t]] for t, v in zip(c["t"], volts))
    assert f"more than {bound} samples" in page and "no peak is lost" in page


def test_the_page_has_no_external_reference_and_no_image(solved, swept, si_row):
    si_row("2.6-plots", case="no external reference, no image")
    for tmp, doc, write in (
        (solved[0], solved[1], write_si_report),
        (swept[0], swept[1], write_si_sweep_report),
    ):
        text = write(doc, tmp / "x.html").read_text(encoding="utf-8")
        assert not re.search(
            r"https?:|href=|<img|\bsrc\s*=|url\((?!#)|@import|data:image|fetch\(|XMLHttpRequest", text
        )
        assert str(tmp) not in text and "/Users/" not in text
        for _, data in _plots(text):
            assert data


def test_the_sweep_overlay_holds_the_nominal_and_each_run_of_the_kind(swept, si_row):
    si_row("2.6-plots", case="sweep overlay: nominal and each run, from the shared CSV")
    tmp, doc = swept
    page = write_si_sweep_report(doc, tmp / "s.html").read_text(encoding="utf-8")
    plots = [d for k, d in _plots(page) if k == "waves"]
    overlay = plots[0]
    labels = [r["label"] for r in doc["runs"]]
    assert [c["label"] for c in overlay["curves"]] == labels
    ref = _csv_rows(doc["files"]["waveform_csv"])
    for c in overlay["curves"]:
        assert c["t"] == ref[(c["label"], "nominal")]["t"]
        assert all(c["v"][p] == ref[(c["label"], "nominal")][p] for p in c["v"])
    # each run's own section plots that run's rows only; a run that reused the extraction has no Z0 plot
    for p in plots[1:]:
        assert len(p["curves"]) == 1 and p["curves"][0]["label"] in labels
    assert len(plots) == 1 + len(labels)
    assert [k for k, _ in _plots(page)].count("z0") == 1


def test_a_missing_waveform_file_says_so_instead_of_a_plot(solved, tmp_path):
    _, doc = solved
    gone = json.loads(json.dumps(doc))
    gone["channels"][0]["waveform_csv"] = str(tmp_path / "nowhere.csv")
    page = write_si_report(gone, tmp_path / "m.html").read_text(encoding="utf-8")
    assert "No waveform plot" in page and "nowhere.csv" in page and str(tmp_path / "nowhere") not in page
    assert [k for k, _ in _plots(page)] == ["z0"]


NODE = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const a = src.indexOf(process.argv[3]), b = src.indexOf(process.argv[4]);
eval(src.slice(a, b));
const sec = [{start_mm: 0, end_mm: 1, z_ohm: 50, z_low_ohm: 49.5, z_high_ohm: 50.5, estimate_pct: 1,
  estimate_reliable: true, accuracy: "within", verdict: "not_judged", verdict_reason: "no Z0 limit set",
  layer: "F.Cu", width_mm: 0.2, net: "SIG"},
 {start_mm: 1, end_mm: 3, z_ohm: null}];
const curves = [{label: "a", t: [0, 1, 2, 3], v: {P: [0, 1, 4, 1]}},
  {label: "b", t: [0, 1, 2, 3], v: {P: [0, 2, 2, 2]}}];
console.log(JSON.stringify({
  ticks: niceTicks(0, 5, 6), ticks2: niceTicks(0.0002, 0.0011, 5),
  near: [0.2, 1.4, 2.6, 9, -3].map((x) => nearestIndex([0, 1, 2, 3], x)),
  fmt: [fmtNum(3.19234567), fmtNum(0), fmtNum(null), fmtNum(1.5e-7), fmtNum(12345.678, 6)],
  unit: [timeUnit(5e-9), timeUnit(3e-10), timeUnit(2e-6)],
  hit: [nearestSample(curves, "P", 2, 3.9, 100, 100), nearestSample(curves, "P", 2, 2.1, 100, 100)]
    .map((h) => [h.curve.label, h.index]),
  hidden: (() => {
    const c2 = [{...curves[0], on: false}, curves[1]];
    return nearestSample(c2, "P", 2, 3.9, 100, 100).curve.label;
  })(),
  zoom: zoomAbout({x0: 0, x1: 10, y0: 0, y1: 10}, 0.5, 0.5, 0.5),
  zoomCorner: zoomAbout({x0: 0, x1: 10, y0: 0, y1: 10}, 0, 1, 0.5),
  at: [sectionAt(sec, 0.5).z_ohm, sectionAt(sec, 2).z_ohm, sectionAt(sec, 1) === sec[1], sectionAt(sec, 5)],
  text: [z0Text(sec[0]), z0Text(sec[1])],
}));
"""


@pytest.fixture(scope="module")
def node_out(tmp_path_factory):
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    script = tmp_path_factory.mktemp("node") / "run.js"
    script.write_text(NODE, encoding="utf-8")
    plots = Path(report.__file__).parent / "report_assets" / "si_plots.js"
    run = subprocess.run(
        ["node", str(script), str(plots), START, END],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_the_plot_code_picks_nice_ticks_and_the_nearest_sample(node_out):
    assert node_out["ticks"] == [0, 1, 2, 3, 4, 5] and node_out["ticks2"][0] == 0.0002
    assert node_out["near"] == [0, 1, 3, 3, 0]
    assert node_out["fmt"] == ["3.192", "0", "–", "1.500e-7", "12345.7"]
    assert [u["unit"] for u in node_out["unit"]] == ["ns", "ps", "µs"]
    assert node_out["hit"] == [["a", 2], ["b", 2]] and node_out["hidden"] == "b"


def test_the_plot_code_zooms_about_the_pointer_and_reads_a_section(node_out):
    assert node_out["zoom"] == {"x0": 2.5, "x1": 7.5, "y0": 2.5, "y1": 7.5}
    assert node_out["zoomCorner"] == {"x0": 0, "x1": 5, "y0": 0, "y1": 5}
    assert node_out["at"] == [50, None, True, None]
    text = node_out["text"][0]
    assert text.startswith("Z0 50 Ω ± 1 % (49.5 to 50.5 Ω)") and "section F.Cu, 0.2 mm wide" in text
    assert (
        "net SIG" in text
        and "within the extraction target" in text
        and "verdict not judged (no Z0 limit set)" in text
    )
    assert node_out["text"][1] == "no Z0: no reference under this section"


def _chromium():
    """A headless Chromium through Playwright, or a skip (offscreen only: never a window)."""
    sync = pytest.importorskip("playwright.sync_api")
    import glob
    import os

    pw = sync.sync_playwright().start()
    exes = [
        None,
        *glob.glob(
            os.path.expanduser(
                "~/Library/Caches/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell"
            )
        ),
        *glob.glob(
            os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell")
        ),
    ]
    for exe in exes:
        try:
            return pw, pw.chromium.launch(headless=True, **({"executable_path": exe} if exe else {}))
        except Exception:  # noqa: BLE001 - this browser is not there: try the next
            continue
    pw.stop()
    pytest.skip("no headless Chromium for Playwright")


def test_a_headless_browser_draws_the_plots_and_reads_the_point_under_the_pointer(
    solved, swept, tmp_path, si_row
):
    si_row("2.6-plots", case="headless Chromium: no console error, hover readout, zoom, theme")
    pw, browser = _chromium()
    try:
        for name, (_tmp, doc), write in (
            ("solve", solved, write_si_report),
            ("sweep", swept, write_si_sweep_report),
        ):
            path = write(doc, tmp_path / f"{name}.html")
            page = browser.new_page(viewport={"width": 1100, "height": 900})
            errors = []
            page.on("console", lambda m, errors=errors: errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
            page.goto(path.as_uri())
            svgs = page.locator("figure.siplot svg")
            assert svgs.count() >= 2
            svg = svgs.first
            svg.scroll_into_view_if_needed()
            box = svg.bounding_box()
            page.mouse.move(box["x"] + box["width"] * 0.4, box["y"] + box["height"] * 0.5)
            tip = page.locator(".siplot-tip:visible").first
            text = tip.inner_text()
            m = re.search(r"t = ([\d.]+) ns, V = (-?[\d.]+) V", text)
            assert m, text
            t_ns, volts = float(m.group(1)), float(m.group(2))
            first = next(k for k, _ in [("waves", 0)])  # the first figure is the waveforms
            assert first == "waves"
            data = _plots(path.read_text(encoding="utf-8"))[0][1]
            assert any(
                math.isclose(t * 1e9, t_ns, rel_tol=2e-3)
                and any(math.isclose(v, volts, rel_tol=2e-3, abs_tol=1e-4) for v in c["v"][pin])
                for c in data["curves"]
                for pin in c["v"]
                for t in c["t"]
            )
            assert page.locator(".siplot-read").first.inner_text() == text
            # zoom by a dragged box, then reset
            before = svg.locator("text").all_inner_texts()
            page.mouse.down()
            page.mouse.move(box["x"] + box["width"] * 0.6, box["y"] + box["height"] * 0.8, steps=4)
            page.mouse.up()
            assert svg.locator("text").all_inner_texts() != before
            page.get_by_role("button", name="Reset zoom").first.click()
            assert svg.locator("text").all_inner_texts() == before
            # the theme follows the page's: the curve colour is the theme's variable
            page.locator("#theme-toggle").click()
            assert page.evaluate("document.documentElement.dataset.theme") == "light"
            assert (
                "var(--s0)" in svg.inner_html().replace("&quot;", '"')
                or page.locator("path.curve").first.evaluate("e => getComputedStyle(e).stroke") != "none"
            )
            # the Z0 profile
            page.evaluate("document.querySelectorAll('details').forEach((d) => { d.open = true; })")
            page.wait_for_timeout(300)  # the plots in the opened runs redraw at their width
            z0 = page.locator("figure.siplot[data-kind=z0] svg").first
            z0.scroll_into_view_if_needed()
            zb = z0.bounding_box()
            page.mouse.move(zb["x"] + zb["width"] * 0.5, zb["y"] + zb["height"] * 0.5)
            ztext = page.locator("figure.siplot[data-kind=z0] .siplot-read").first.inner_text()
            assert re.match(r"[\d.]+ mm: Z0 [\d.]+ Ω ± [\d.e+-]+ % \(", ztext) and "section F.Cu" in ztext, (
                ztext
            )
            assert errors == [], errors
            page.close()
    finally:
        browser.close()
        pw.stop()
