"""The HTML page of the board's thermal transient (``report.write_thermal_transient_report``): what it
says and holds, against the engine's result on a small synthetic board; its script's pure functions in
node. Synthetic boards only."""

import copy
import dataclasses
import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from test_part_bodies import model, rect, write_parts_board, write_wrl
from test_report_theme import assert_themed

from coppernicus import report
from coppernicus.engine import Board
from coppernicus.engine.thermal_transient import solve_thermal_transient
from coppernicus.project import Load, Project, Rail, Source, ThermalOptions
from coppernicus.report import decode, write_thermal_transient_report
from coppernicus.thermal_transient import HeatProbe, ThermalState, ThermalTransientRequest, TimelineStep

ASSETS = Path(report.__file__).parent / "report_assets"
COLD, WARM = "cold <start>", "warm start"


def solve(folder, **kw):
    body = write_wrl(folder / "body.wrl", (4, 3, 2)).as_posix()
    parts = [(ref, x, y, 0, side,
              rect(-2.5, -2, 2.5, 2, "B.CrtYd" if side == "bottom" else "F.CrtYd") + shape)
             for ref, x, y, side, shape in (("J1", 5, 15, "top", ""), ("U1", 50, 15, "top", model(body)),
                                            ("U2", 30, 8, "bottom", model(body)))]
    path = write_parts_board(folder / "parts.kicad_pcb", parts)
    text = path.read_text(encoding="utf-8").rstrip()[:-1]
    track = '(segment (start 3.5 15) (end 48.5 15) (width 1) (layer "F.Cu") (net 1) (uuid "s1"))'
    path.write_text(text + track + ")", encoding="utf-8")
    board = Board.open(path)
    project = Project(rails=[Rail("VCC", sources=[Source("J1", 5.0, ["1"])], loads=[Load("U1", 3.0, ["1"])])],
                      thermal=ThermalOptions(ambient_c=20.0, grid_mm=1.0))
    steps = {COLD: [TimelineStep(0, 20, "boot"), TimelineStep(20, 40, "idle"), TimelineStep(40, 60, None)],
             WARM: [TimelineStep(0, 30, "idle")]}
    request = ThermalTransientRequest(**{
        "states": {"boot": ThermalState({"VCC": [Load("U1", 9.0, ["1"])]}), "idle": ThermalState()},
        "timelines": steps, "dt_s": 0.5, "save_at_s": [0, 10, 10.1, 20, 30, 60],
        "probes": [HeatProbe("mid", 30.5, 15.5), HeatProbe("below", 30.5, 15.5, "B.Cu")],
        "check_until_s": 50, **kw})
    return board, solve_thermal_transient(board, project, request)


@pytest.fixture(scope="module")
def solved(tmp_path_factory):
    return solve(tmp_path_factory.mktemp("thermal-page"))


def write(solved, path, doc=None, **kw):
    board, result = solved
    return write_thermal_transient_report(result, doc or {}, path, project="demo", board_name="parts",
                                          outline=board.outline(), **kw).read_text(encoding="utf-8")


def page_data(text):
    return json.loads(re.search(r'id="tt-data">(.*?)</script>', text, re.S).group(1))


def values(text, shape, scale):
    q = decode(text, shape).astype(float)
    return np.where(q > 0, scale["lo"] + (q - 1) * scale["step"], np.nan)


@pytest.fixture(scope="module")
def page(solved, tmp_path_factory):
    return write(solved, tmp_path_factory.mktemp("page") / "sub" / "t.html")


def test_the_page_is_one_offline_file_in_the_pages_theme(page):
    assert_themed(page)
    assert not re.search(r"\b(src|href)\s*=", page) and "@import" not in page and "url(" not in page.replace(
        "url(#${id})", "")
    assert "<h1>Coppernicus thermal transient: demo</h1>" in page and "board parts" in page
    assert COLD not in page and "cold &lt;start&gt;" in page           # escaped, in the data too


def test_the_curves_are_the_engines(solved, page):
    _, result = solved
    d = page_data(page)
    assert [t["name"] for t in d["targets"]][:3] == ["Board maximum", "mid", "below"]
    names = [t["name"] for t in d["targets"] if t["kind"] == "part"]
    peaks = {p.name: max(r.part(p.name).max_c.max() for r in result.runs.values()) for p in result.parts}
    assert names == sorted(peaks, key=lambda n: -peaks[n])
    assert {t["name"]: t["layer"] for t in d["targets"] if t["kind"] == "part"} == {
        "J1": "F.Cu", "U1": "F.Cu", "U2": "B.Cu"}
    for r in d["runs"]:
        run = result.runs[r["name"]]
        got = values(r["curves"], (d["rows"], len(r["t"])), d["scale"])
        expected = [run.board_max_c, *(p.t_c for p in run.probes), *(run.part(n).max_c for n in names),
                    *(run.part(n).mean_c for n in names)]
        assert r["t"] == pytest.approx(run.times_s) and len(got) == len(expected)
        for row, curve, stats in zip(got, expected, r["stats"]):
            assert row == pytest.approx(curve, abs=d["scale"]["step"] / 2 + 1e-9)
            k = int(np.argmax(curve))
            assert stats == pytest.approx([curve[k], run.times_s[k], curve[-1]], abs=1e-12)
        assert [(s["t0"], s["t1"], s["state"]) for s in r["steps"]] == [
            (s.t0_s, s.t1_s, s.state) for s in run.timeline]


def test_the_time_step_error_is_beside_the_results(solved, page):
    _, result = solved
    d = page_data(page)
    for r in d["runs"]:
        check = result.runs[r["name"]].check
        error = values(r["error"], (1, len(r["t"])), d["error_scale"])[0]
        n = len(check.by_step_c)
        assert error[1:n + 1] == pytest.approx(2 * check.by_step_c, abs=d["error_scale"]["step"])
        assert np.isnan(error[0]) and np.isnan(error[n + 1:]).all()
    box = page[page.index('<div class="tt-error">'):page.index('id="tt-legend"')]
    cold, warm = result.runs[COLD].check, result.runs[WARM].check
    assert f"cold &lt;start&gt;: about {cold.error_c:.2g} °C at its worst, at {cold.t_s:g} s" in box
    assert "compared only up to 50 s, not checked after" in box
    assert f"warm start: about {warm.error_c:.2g} °C" in box and "compared over the whole span" in box
    assert "never a verdict" in box


def test_a_run_without_the_check_says_so(tmp_path):
    text = write(solve(tmp_path, check_until_s=0), tmp_path / "t.html")
    assert "warm start: not checked (time step 0.5 s)." in text
    assert all(r["error"] is None for r in page_data(text)["runs"])


def test_the_maps_are_the_saved_ones_on_one_scale(solved, page):
    _, result = solved
    d = page_data(page)
    every = [m.t_c for run in result.runs.values() for s in run.saved for m in s.maps]
    assert d["map_range"] == pytest.approx([np.nanmin(every), np.nanmax(every)])
    assert [s["t"] for s in d["runs"][0]["saved"]] == [0, 10, 20, 30, 60]      # 10.1 s falls on 10 s
    assert [s["t"] for s in d["runs"][1]["saved"]] == [0, 10, 20, 30]
    g = d["grid"]
    assert g["merged"] == 1 and len(d["cmap"]) == 256
    for r in d["runs"]:
        for s in r["saved"]:
            saved = next(x for x in result.runs[r["name"]].saved if x.t_s == s["t"])
            assert [m["layer"] for m in s["maps"]] == ["F.Cu", "B.Cu"]
            for got, m in zip(s["maps"], saved.maps):
                t = values(got["t"], (g["ny"], g["nx"]), d["scale"])
                assert np.array_equal(np.isnan(t), np.isnan(m.t_c))
                assert np.nanmax(np.abs(t - m.t_c)) <= d["scale"]["step"] / 2 + 1e-5
                assert got["hot"] == pytest.approx(m.hottest())
                assert g["x0"] + g["cell"] / 2 == pytest.approx(m.x_mm[0])


def test_the_maps_stay_under_their_share_of_the_page(solved, tmp_path, monkeypatch):
    whole = sum(len(m["t"]) for r in page_data(write(solved, tmp_path / "a.html"))["runs"]
                for s in r["saved"] for m in s["maps"])
    monkeypatch.setattr(report, "THERMAL_MAP_MB", whole / 3e6)
    text = write(solved, tmp_path / "b.html")
    d = page_data(text)
    k = d["grid"]["merged"]
    assert k > 1 and f"a cell of the maps is {k} × {k} cells of the solve" in text
    assert sum(len(m["t"]) for r in d["runs"] for s in r["saved"] for m in s["maps"]) <= whole / 3
    m = solved[1].runs[COLD].saved[-1].maps[0]
    t = values(d["runs"][0]["saved"][-1]["maps"][0]["t"], (d["grid"]["ny"], d["grid"]["nx"]), d["scale"])
    assert np.nanmax(t) == pytest.approx(m.peak_c, abs=d["scale"]["step"])      # the hot spot is kept
    assert t[0, 0] == pytest.approx(np.nanmax(m.t_c[:k, :k]), abs=d["scale"]["step"])


def test_a_long_run_is_thinned_within_a_stated_error():
    """20001 samples with a fast rise at each of 50 changes of state, down to 1000."""
    t = np.linspace(0, 1000, 20001)
    phase = t % 20
    rows = np.array([20 + 30 * np.where(phase < 10, 1 - np.exp(-phase), np.exp(-(phase - 10))), 20 + t / 100])
    keep, off = report._thermal_thin(t, rows, [777], 1000)
    assert len(keep) <= 1000 and {0, 777, 20000} <= set(keep.tolist()) and (np.diff(keep) > 0).all()
    real = max(np.abs(r - np.interp(t, t[keep], r[keep])).max() for r in rows)
    assert off == pytest.approx(real) and off < 0.5
    assert report._thermal_thin(t[:900], rows[:, :900], [], 1000)[1] == 0.0


def test_a_thinned_page_says_how_far_its_lines_pass(solved, tmp_path, monkeypatch):
    monkeypatch.setattr(report, "THERMAL_CURVE_SAMPLES", 40)
    text = write(solved, tmp_path / "t.html")
    d = page_data(text)
    assert d["runs"][0]["samples"] == 121 and len(d["runs"][0]["t"]) <= 40
    assert "of every sample left out" in text
    for r in d["runs"]:                                            # each highest value keeps its sample
        assert all(any(abs(t - at) < 1e-6 for t in r["t"]) for _, at, _ in r["stats"])


VERDICTS = [
    {"timeline": COLD, "target": "U1", "limit_c": 21.0, "max_c": 22.5, "error_c": 0.25,
     "first_exceeded_s": 4.5, "status": "fail", "source": "the project's limit on <U1>"},
    {"timeline": WARM, "target": "board", "limit_c": 90.0, "max_c": 21.0, "first_exceeded_s": None,
     "status": "pass", "source": "thermal.max_temp_c"}]


def test_verdicts_come_from_the_document_alone(solved, tmp_path, page):
    assert "Not judged: no temperature limit was set." in page and "<h3>Limits</h3>" not in page
    assert page_data(page)["limits"] == []
    text = write(solved, tmp_path / "t.html", {"verdicts": VERDICTS})
    assert '<p class="verdict fail">FAIL: 1 of 2 limit(s) exceeded.</p>' in text
    table = text[text.index("<h3>Limits</h3>"):text.index('<div class="tt-error">')]
    assert "<td class=fail>FAIL</td><td>the project&#x27;s limit on &lt;U1&gt;</td>" in table
    assert "<td class=num>22.50</td><td class=num>0.25</td><td class=num>4.5</td>" in table
    assert "<td>Board maximum</td>" in table
    assert page_data(text)["limits"][0] == {"timeline": COLD, "target": "U1", "limit_c": 21.0}


def test_a_part_with_a_limit_always_has_its_curve_shown(solved, tmp_path, monkeypatch):
    monkeypatch.setattr(report, "THERMAL_MAX_PARTS", 1)
    d = page_data(write(solved, tmp_path / "a.html"))
    assert [t["name"] for t in d["targets"][3:]] == ["J1"]
    verdict = {**VERDICTS[0], "target": "U2"}
    text = write(solved, tmp_path / "b.html", {"verdicts": [verdict]})
    d = page_data(text)
    assert [t["name"] for t in d["targets"][3:]] == ["J1", "U2"] and 4 in d["first"]
    assert "Only 2 of 3 parts have a curve here" in text


FAILED, PASSED = VERDICTS
UNJUDGED = {"timeline": WARM, "target": "U2", "limit_c": 80.0,
            "source": "thermal.transient.limits.max_part_c.U2",
            "reason": "the power tree of state <idle> did not converge"}


@pytest.mark.parametrize("verdicts, not_judged, headline", [
    ([PASSED], [], '<p class="verdict pass">PASS: 1 limit(s) kept.</p>'),
    ([PASSED], [UNJUDGED], '<p class="verdict ">Not judged: 1 of 2 limit(s); 1 kept.</p>'),
    ([], [UNJUDGED, {**UNJUDGED, "target": "board"}],
     '<p class="verdict ">Not judged: 2 of 2 limit(s); 0 kept.</p>'),
    ([FAILED], [UNJUDGED], '<p class="verdict fail">FAIL: 1 of 2 limit(s) exceeded. 1 not judged.</p>'),
], ids=["pass", "pass and not judged", "all not judged", "fail and not judged"])
def test_a_limit_not_judged_is_never_a_pass(solved, tmp_path, verdicts, not_judged, headline):
    text = write(solved, tmp_path / "t.html", {"verdicts": verdicts, "not_judged": not_judged})
    assert headline in text and "no temperature limit was set" not in text
    assert ("PASS:" in text) is (headline.count("PASS") == 1)
    reason = "<td class=muted>not judged: the power tree of state &lt;idle&gt; did not converge</td>"
    assert text.count(reason) == len(not_judged)
    if not_judged:                                         # its limit is drawn and its curve shown
        d = page_data(text)
        shown = [d["targets"][k]["name"] for k in d["first"]]
        assert "U2" in shown and {"timeline": WARM, "target": "U2", "limit_c": 80.0} in d["limits"]


def test_a_part_without_a_curve_does_not_stop_the_page(solved, tmp_path):
    board, result = solved
    bare = copy.copy(result)
    bare.runs = {n: dataclasses.replace(r, parts=[p for p in r.parts if p.name != "J1"])
                 for n, r in result.runs.items()}
    d = page_data(write((board, bare), tmp_path / "t.html"))
    names = [t["name"] for t in d["targets"] if t["kind"] == "part"]
    assert names == ["U1", "U2"]
    r = d["runs"][0]
    row = [t["name"] for t in d["targets"]].index("U2")
    got = values(r["curves"], (d["rows"], len(r["t"])), d["scale"])[row]
    assert got == pytest.approx(result.runs[COLD].part("U2").max_c, abs=d["scale"]["step"])


def test_the_tables_warnings_assumptions_and_heat_capacity(solved, tmp_path, page):
    _, result = solved
    run = result.runs[COLD]
    for name, curve in (("Board maximum", run.board_max_c), ("U1", run.part("U1").max_c)):
        k = int(np.argmax(curve))
        numbers = "".join(f"<td class=num>{x}</td>" for x in (
            f"{curve[k]:.2f}", f"{run.times_s[k]:g}", f"{curve[-1]:.2f}"))
        assert re.search(rf"<td>{name}</td><td>[^<]*</td><td>cold &lt;start&gt;</td>{numbers}", page)
    assert f"<td>Total</td><td class=num>{result.capacity.total_j_per_k:.4g}</td>" in page
    assert "Parts (2 with a heat capacity, 1 without)" in page
    assert result.warnings and result.assumptions
    for x in (*result.warnings, *result.assumptions):                  # the result's, without the document's
        assert f"<li>{report._si_esc(x)}</li>" in page
    text = write(solved, tmp_path / "t.html", {"warnings": ["only <this>"], "assumptions": []})
    assert "<h3>Warnings</h3><ul><li>only &lt;this&gt;</li></ul>" in text
    assert report._si_esc(result.assumptions[0]) not in text


def test_one_timeline_without_maps_has_no_slider_and_no_comparison(tmp_path):
    text = write(solve(tmp_path, timelines={"one": [TimelineStep(0, 5, "idle")]}, save_at_s=[], probes=()),
                 tmp_path / "t.html")
    assert "No map was saved." in text and page_data(text)["grid"] is None
    assert "Timelines compared" not in text and 'id="tt-run"' not in text


@pytest.mark.parametrize("span, step", [(60.0, 0.005), (0.0, 0.001), (20.0, 0.001), (900.0, 0.05)])
def test_the_storage_step_is_a_round_number(span, step):
    assert report._thermal_step(span) == pytest.approx(step) and span / step < 65534


# ---------------------------------------------------------------------- the script, in node

NODE = r"""
const fs = require("fs"), vm = require("vm");
const [plots, thermal, page] = process.argv.slice(2);
vm.runInThisContext(fs.readFileSync(plots, "utf8"));
vm.runInThisContext(fs.readFileSync(thermal, "utf8"));
const T = globalThis.CoppernicusThermal;
const D = JSON.parse(/id="tt-data">([\s\S]*?)<\/script>/.exec(fs.readFileSync(page, "utf8"))[1]);
(async () => {
  const out = {}, r = D.runs[0], n = r.t.length;
  const codes = T.undelta(await T.inflate(r.curves), D.rows, n);
  out.board = T.rowValues(codes, 0, n, D.scale);
  out.last = T.rowValues(codes, D.rows - 1, n, D.scale);
  const m = r.saved[2].maps[0], map = T.undelta(await T.inflate(m.t), D.grid.ny, D.grid.nx);
  out.hot = T.valueOf(map[T.cellAt(D.grid, m.hot[0], m.hot[1])], D.scale);
  const G = D.grid;
  out.off = [T.cellAt(G, G.x0 - 0.1, G.y0 + 1), T.cellAt(G, G.x0 + 1, G.y0 + 1e6)];
  try { T.undelta(new Uint8Array(3), 2, 2); } catch (e) { out.short = e.message; }
  out.states = [0, 20, 20.5, 60, 99].map((t) => T.stepAt(r.steps, t).state);
  out.bands = T.stateBands(r.steps, 10, 60, 1).map((b) => [b.t0, b.t1, b.name, b.off]);
  const many = [];
  for (let k = 0; k < 200000; k++) many.push({ t0: k, t1: k + 1, state: k % 2 ? "a" : "b" });
  const merged = T.stateBands(many, 0, 200000, 500);
  out.merged = [merged.length, merged[0].name, merged[0].t0, merged[merged.length - 1].t1];
  const long = { label: "long", t: [], v: [] };
  for (let k = 0; k < 300000; k++) { long.t.push(k); long.v.push(30); }
  const short = { label: "short", t: [0, 1, 2], v: [20, null, 22] };
  const near = (x, y) => {
    const h = T.nearestSeries([short, long], x, y, 10, 10);
    return h && [h.series.label, h.index];
  };
  out.near = [near(2.2, 22), near(1, 20), near(9, 22), near(250000.4, 22)];
  out.view = [[long.t, 100, 200], [[], 0, 1], [[0, 1, 2], -5, 9]].map((a) => T.samplesInView(...a));
  const V = [{ timeline: "A", target: "board", limit_c: 60 }, { timeline: "B", target: "board", limit_c: 60 },
    { timeline: "B", target: "U1", limit_c: 85 }, { timeline: "B", target: "U1", limit_c: null }];
  const U1 = { kind: "part", name: "U1 (2)", ref: "U1" };
  out.limits = [[{ kind: "board" }, ["A", "B"]], [U1, ["A"]], [U1, ["B"]],
    [{ kind: "probe", name: "board" }, ["A"]]].map((a) => T.limitsOn(V, ...a));
  out.rows = [[60, 85, 105, -5, -9, 300], [50], []].map((v) => T.limitRows(v, 0, 84));
  out.text = [T.degrees(45.236), T.degrees(null), T.seconds(12.5)];
  console.log(JSON.stringify(out));
})();
"""


@pytest.fixture(scope="module")
def node_out(page, tmp_path_factory):
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    folder = tmp_path_factory.mktemp("node")
    (folder / "run.js").write_text(NODE, encoding="utf-8")
    (folder / "page.html").write_text(page, encoding="utf-8")
    run = subprocess.run(["node", str(folder / "run.js"), str(ASSETS / "si_plots.js"),
                          str(ASSETS / "thermal_transient.js"), str(folder / "page.html")],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_the_script_reads_the_pages_curves_and_maps(solved, page, node_out):
    run, half = solved[1].runs[COLD], page_data(page)["scale"]["step"] / 2 + 1e-9
    last = page_data(page)["targets"][-1]["name"]
    assert node_out["board"] == pytest.approx(run.board_max_c, abs=half)
    assert node_out["last"] == pytest.approx(run.part(last).mean_c, abs=half)
    assert node_out["hot"] == pytest.approx(run.saved[3].maps[0].peak_c, abs=half + 1e-5)
    assert node_out["off"] == [-1, -1] and node_out["short"] == "3 bytes of data, not 8"


def test_the_script_names_the_states_and_bounds_their_number(node_out):
    assert node_out["states"] == ["boot", "boot", "idle", None, None]
    assert node_out["bands"] == [[10, 20, "boot", False], [20, 40, "idle", False], [40, 60, "no heat", True]]
    assert node_out["merged"] == [400, "several states", 0, 200000]


def test_the_script_finds_the_curve_under_the_pointer_and_its_limits(node_out):
    assert node_out["near"] == [["short", 2], ["long", 1], ["long", 9], ["long", 250000]]
    assert node_out["view"] == [[99, 201], [0, -1], [0, 2]]
    assert node_out["limits"] == [[60], [], [85], []]
    # Three limits above the plot, two below: each on its own line.
    assert node_out["rows"] == [[0, 2, 1, 1, 0, 0], [0], []]
    assert node_out["text"] == ["45.24 °C", "–", "12.5 s"]
