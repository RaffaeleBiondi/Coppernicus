"""The Waveforms page of the Signal integrity group (0.6.x Task 2.4, spec D8, D9, D10), offscreen: Solve SI
with its estimates, the verdict line and cards, the waveforms per probe with their hover readout, the
measurements, every verdict with its source, the items not judged with their reason and what would judge
them, the "Solve anyway?" question of a refused solve, the sweeps and Export. The page's verdict is the
CLI's at the same level. Synthetic examples only; settings, cache and IBIS library in temp folders."""

import json
import os

import pytest

pytest.importorskip("PySide6")

from cli_run import run_py
from test_app_window import run_in_window  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
EXAMPLES = os.path.join(ROOT, "examples", "si")
RELAXED = os.path.join(EXAMPLES, "si-relaxed.coppernicus.yml")
TIGHT = os.path.join(EXAMPLES, "si-tight.coppernicus.yml")
LINE = os.path.join(EXAMPLES, "si-line.coppernicus.yml")
IBIS = os.path.join(EXAMPLES, "si-ibis.coppernicus.yml")
IBS = os.path.join(EXAMPLES, "synthetic_io33.ibs")

# Run the controller's worker to its end (offscreen, in the child process), and read the page's texts.
HELPERS = '''
        import time as _time
        from PySide6.QtWidgets import QLabel, QTableWidget

        def wait_idle(timeout=170.0):
            end = _time.monotonic() + timeout
            app.processEvents()
            while window.si.busy():
                app.processEvents()
                _time.sleep(0.02)
                assert _time.monotonic() < end, "the SI run did not end"
            app.processEvents()

        def cells(table):
            return [[(table.item(r, c).text() if table.item(r, c) else "")
                     for c in range(table.columnCount())] for r in range(table.rowCount())]

        def headers(table):
            return [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())]

        def column(table, name):
            k = headers(table).index(name)
            return [row[k] for row in cells(table)]

        def page_texts(page):
            out = [label.text() for label in page.findChildren(QLabel) if not label.isHidden()]
            for table in page.findChildren(QTableWidget):
                out += [x for row in cells(table) for x in row]
            return out

        page = window.si_waves
'''


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    """The app's settings, the extraction cache and the IBIS library in temp folders (the child process
    inherits them): never the user's."""
    monkeypatch.setenv("COPPERNICUS_SETTINGS_DIR", str(tmp_path / "settings"))
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path / "ibis"))


BADGE = {"pass": "PASS", "fail": "FAIL", "not_judged": "not judged"}     # app.verdict.BADGE_WORDS


def _cli_solve(project: str, level: str, out) -> tuple:
    """``coppernicus si solve --json`` at ``level``: (exit code, document)."""
    flag = {"quick": ["--quick"], "super_quick": ["--super-quick"], "full": []}[level]
    run = run_py(["-m", "coppernicus", "si", "solve", project, "--json", "--out",
                          str(out), *flag], timeout=600)        # the CLI writes UTF-8 (cli._utf8_output)
    return run.returncode, json.loads(run.stdout)


def test_solve_relaxed_pass_and_tight_fail(tmp_path):
    """The page's badge is the CLI's verdict at the same level: si-relaxed passes (exit 0), si-tight fails
    (exit 1). The estimates come first; Export copies the run's files and its HTML report."""
    expected = {}
    for name, path in (("relaxed", RELAXED), ("tight", TIGHT), ("line", LINE)):
        code, doc = _cli_solve(path, "quick", tmp_path / f"cli-{name}")
        expected[name] = (code, doc["verdict"])
    assert expected["relaxed"] == (0, "pass") and expected["tight"] == (1, "fail"), expected
    words = {name: BADGE[verdict] for name, (_, verdict) in expected.items()}
    out = tmp_path / "export"
    run_in_window(HELPERS + f'''
        from pathlib import Path
        heard = []
        window.si.estimate.connect(lambda ch, est: heard.append(("estimate", est.get("stage"))))
        window.si.solve_changed.connect(lambda ch: heard.append(("solved", ch)))
        badges = {{}}
        for name, path in (("relaxed", {RELAXED!r}), ("tight", {TIGHT!r}), ("line", {LINE!r})):
            window.open_project(path)
            window.si.set_level("quick")
            window.solve_si()
            wait_idle()
            assert window.results_tabs.currentWidget() is page
            badges[name] = page.verdict.badge.text()
            if name == "relaxed":
                stages = [h[1] for h in heard if h[0] == "estimate"]
                assert stages[:2] == ["extraction", "transient"], heard
                assert heard.index(("solved", "CLK")) > 1, heard
                shown = page.estimate_label.text()
                assert "extraction" in shown and "transient" in shown, shown
                files = page.export_to(Path({str(out)!r}))
                names = sorted(f.name for f in files)
                assert all((Path({str(out)!r}) / n).is_file() for n in names), names
                suffixes = [n.rsplit("_", 1)[-1] for n in names]
                for end in ("solve.json", "waves.csv", "waves.png", "z0.png", "report.html"):
                    assert end in suffixes, names
        assert badges == {words!r}, badges
        assert badges["relaxed"] == "PASS" and badges["tight"] == "FAIL"
    ''')


def test_measurements_equal_the_document():
    run_in_window(HELPERS + f'''
        from coppernicus.report import SI_MEASURE_KEYS
        window.open_project({RELAXED!r})
        window.si.set_level("quick")
        window.solve_si()
        wait_idle()
        doc = window.si.result("CLK").solve_doc
        rows = cells(page.measure_table)
        want = []
        for corner, c in doc["corners"].items():
            for pin, probe in c["probes"].items():
                for k, m in enumerate(probe["edges"]):
                    want.append([corner, pin, probe["role"], f"{{k}} ({{m['edge']['direction']}})",
                                 "yes" if m.get("arrived", True) else "no",
                                 "yes" if m.get("settled") else "no",
                                 *["–" if m.get(key) is None else format(m[key] * scale, ".4g")
                                   for key, _, scale, _ in SI_MEASURE_KEYS]])
        assert rows == want, (rows[:2], want[:2])
        assert headers(page.measure_table)[6:] == [f"{{label}} ({{unit}})"
                                                   for _, label, _, unit in SI_MEASURE_KEYS]
        # one panel per probe, the corners overlaid
        axes = page.plot.figure.axes
        assert len(axes) == len(doc["probes"]) == 2, len(axes)
        # the hover readout: the nearest sample of the curve under the pointer, named as the HTML names it
        waves = window.si.result("CLK").held.waves["CLK"]
        ax = axes[-1]
        pin = doc["probes"][-1]
        k = len(waves[0].times_s) // 3
        t_ns, v = waves[0].times_s[k] * 1e9, waves[0].voltages_v[pin][k]
        x, y = ax.transData.transform((t_ns, v))
        text = page.plot.readout_at(x, y)
        role = doc["corners"]["nominal"]["probes"][pin]["role"]
        assert text.startswith(f"nominal, {{pin}} ({{role}}): t = "), text
        assert text.endswith(" V") and " ns, V = " in text, text
        from coppernicus.app.si_plot import fmt_num
        assert f"V = {{fmt_num(v, 5)}} V" in text or abs(float(text.split("V = ")[1][:-2]) - v) < 0.05, text
        # a pointer event shows it beside the pointer and under the plot
        from matplotlib.backend_bases import MouseEvent
        event = MouseEvent("motion_notify_event", page.plot.canvas, x, y)
        page.plot.canvas.callbacks.process("motion_notify_event", event)
        page.plot.flush_hover()
        at = page.plot.readout_at(event.x, event.y)          # a pointer is at whole pixels
        assert at.startswith(f"nominal, {{pin}} ({{role}}): t = "), at
        assert page.plot.readout.text() == at, (page.plot.readout.text(), at)
        assert page.plot.hover_label.text() == at and page.plot.hover_label.isVisibleTo(page.plot.canvas)
        leave = MouseEvent("motion_notify_event", page.plot.canvas, 1, 1)    # outside the panels
        page.plot.canvas.callbacks.process("motion_notify_event", leave)
        page.plot.flush_hover()
        assert page.plot.readout.text().startswith("Point at a curve")
        assert not page.plot.hover_label.isVisibleTo(page.plot.canvas)
    ''')


def test_every_verdict_shows_its_source():
    run_in_window(HELPERS + f'''
        window.open_project({RELAXED!r})
        window.si.set_level("quick")
        window.solve_si()
        wait_idle()
        doc = window.si.result("CLK").solve_doc
        rows = cells(page.verdict_table)
        h = headers(page.verdict_table)
        assert h == ["Corner", "Probe", "Edge", "Item", "Value", "Limit", "Verdict", "Source", "Reason"], h
        judged = [r for r in rows if r[6] in ("PASS", "FAIL")]
        assert judged and all(r[7] for r in judged), [r for r in judged if not r[7]]
        sources = {{r[7] for r in judged}}
        assert any(s.startswith("preset jesd8_lvcmos33") for s in sources), sources
        assert "your limit (limits.overshoot_v)" in sources and "your limit (limits.delay_max_s)" in sources
        n = sum(1 for c in doc["corners"].values() for v in c["verdicts"]
                if (v["probe"], v["edge_index"], v["item"], v["limit_kind"]) not in
                {{(x["probe"], x["edge_index"], x["item"], x["limit_kind"]) for x in c["ranked"]}})
        assert len(rows) == n, (len(rows), n)
    ''')


def test_not_judged_items_show_reason_and_what_would_judge_it():
    """si-line with its receiver's thresholds cleared (in memory, before the solve): the items that need
    thresholds are not judged; each shows its reason and what would judge it; the badge is "not judged"."""
    run_in_window(HELPERS + f'''
        from coppernicus.si_verdicts import NO_THRESHOLDS_REASON
        window.open_project({LINE!r})
        window.project.si.channels[0].receivers[0].thresholds = None
        window.si.set_level("quick")
        window.solve_si()
        wait_idle()
        doc = window.si.result("LINE").solve_doc
        assert doc["verdict"] == "not_judged" and doc["not_judged"], doc["verdict"]
        assert page.verdict.badge.text() == "not judged"
        rows = cells(page.not_judged_table)
        h = headers(page.not_judged_table)
        assert h == ["Check", "Corner", "Where", "Item", "Reason", "What would judge it"], h
        assert len(rows) == len(doc["not_judged"]), (len(rows), len(doc["not_judged"]))
        assert [r[4] for r in rows] == [x["reason"] for x in doc["not_judged"]]
        assert all(r[5] for r in rows), rows
        no_thr = [r for r in rows if r[4].startswith(NO_THRESHOLDS_REASON)]
        assert no_thr and all("thresholds" in r[5] for r in no_thr), no_thr
        assert not [r for r in cells(page.verdict_table) if r[6] == "PASS" and not r[7]]
    ''')


def test_too_large_asks_and_confirms():
    """A stand-in controller refuses the first solve with solve_too_large: the page asks "Solve anyway?"
    with the estimate's own text; Yes solves again with confirm_large; No does not."""
    run_in_window(HELPERS + f'''
        from PySide6.QtWidgets import QMessageBox
        from coppernicus.service.errors import ServiceError, SOLVE_TOO_LARGE
        window.open_project({RELAXED!r})
        si = window.si
        calls, asked, answer = [], [], [QMessageBox.Yes]
        estimate = "CLK: transient: 9000000 grid steps against a run budget of 4000000 steps"

        over = {{"exceeds_memory": False, "exceeds_steps": True}}
        fits = "OTHER: transient: 1000 grid steps, within the run budget"
        refused_again = [False]

        def solve(channels=None, level=None, confirm_large=False):
            calls.append(confirm_large)
            if not confirm_large or refused_again[0]:
                si.estimate.emit("CLK", {{"channel": "CLK", "stage": "transient", "text": estimate,
                                         "transient": over}})
                si.estimate.emit("OTHER", {{"channel": "OTHER", "stage": "transient", "text": fits,
                                           "transient": {{"exceeds_memory": False, "exceeds_steps": False}}}})
                si.failed.emit("solve", ServiceError(SOLVE_TOO_LARGE, "si.kicad_pcb: SI solve of " + estimate,
                                                     "pass confirm_large"))
            return None
        si.solve = solve
        si.worker = type("W", (), {{"job": "solve"}})()        # the stand-in's run, for the page's filters
        QMessageBox.warning = staticmethod(lambda parent, title, text, *a, **k:
                                           asked.append(text) or answer[0])
        page.solve()
        app.processEvents()
        assert calls == [False, True], calls
        assert len(asked) == 1 and estimate in asked[0] and "Solve anyway?" in asked[0], asked
        assert fits not in asked[0], asked                   # the channel over the budget, not the last said
        # a confirmed run refused again (over the budget it lifted, while it ran): said, never asked again
        calls.clear(); asked.clear(); refused_again[0] = True
        page.solve()
        app.processEvents()
        assert calls == [False, True] and len(asked) == 1, (calls, asked)
        assert page.summary.text().startswith("Not solved"), page.summary.text()
        refused_again[0] = False
        calls.clear(); asked.clear(); answer[0] = QMessageBox.No
        page.solve()
        app.processEvents()
        assert calls == [False] and len(asked) == 1, (calls, asked)
        assert "Not solved" in page.summary.text(), page.summary.text()
        si.worker = None
    ''')


def test_cancel_keeps_the_shown_result():
    """Cancel stops the run at the service's next check: the page keeps the result it showed, says the run
    was cancelled, and its Cancel and percent bar go away."""
    run_in_window(HELPERS + f'''
        window.open_project({RELAXED!r})
        window.si.set_level("super_quick")
        window.solve_si()
        wait_idle()
        before = window.si.result("CLK").solve_doc
        assert page.verdict.badge.text() == "not judged"
        window.si.set_level("quick")
        window.solve_si()
        assert page.cancel_button.isVisibleTo(page) and page.progress_bar.isVisibleTo(page)
        page.cancel_button.click()
        wait_idle()
        r = window.si.result("CLK")
        assert r.solve_doc is before and r.level == "super_quick"
        assert page.progress_text.text().startswith("Cancelled"), page.progress_text.text()
        assert not page.cancel_button.isVisibleTo(page) and not page.progress_bar.isVisibleTo(page)
        assert page.verdict.badge.text() == "not judged"
    ''')


def test_sweep_overlay_and_comparison():
    """si-relaxed with a series resistor sweep set in memory: Run sweep is enabled only once the channel
    defines a kind; the overlay draws the nominal and each run; the comparison table is the document's."""
    run_in_window(HELPERS + f'''
        from coppernicus.signal_integrity import sweep_comparison
        window.open_project({RELAXED!r})
        window.si.set_level("quick")
        page.show_channel("CLK")
        assert not page.sweep_button.isEnabled()
        window.project.si.channels[0].sweep.series_r_ohm = {{"R1": [22.0, 47.0]}}
        window.si_panel.setup_changed.emit()
        page.show_channel("CLK")
        assert page.sweep_button.isEnabled() and list(page.kind_checks) == ["series_r_ohm"]
        page.run_sweep()
        wait_idle()
        r = window.si.result("CLK")
        doc = r.sweep_doc
        assert doc and doc["kinds"] == ["series_r_ohm"], doc and doc.get("error")
        labels = [run["label"] for run in doc["runs"]]
        assert labels == ["nominal", "R1 = 22 ohm", "R1 = 47 ohm"], labels
        assert [page.overlay_kind.itemText(i) for i in range(page.overlay_kind.count())] == ["series_r_ohm"]
        for ax in page.sweep_plot.figure.axes:
            shown = [line.get_label() for line in ax.get_lines() if not line.get_label().startswith("_")]
            assert shown == labels, shown
        rows = cells(page.comparison_table)
        assert len(rows) == len(doc["comparison"]) == len(sweep_comparison(doc["runs"])) > 0
        assert column(page.comparison_table, "Run") == [x["run"] for x in doc["comparison"]]
        assert "Not run:" not in page.sweep_note.text() and not doc["skipped_runs"]
        # the solve page itself shows the sweep's reference run until a solve
        assert page.verdict.badge.text() == "PASS"
        files = page.export_to(window.si.folder / "export-test")
        assert any(f.name.endswith("_si_sweep.csv") for f in files), [f.name for f in files]
        assert any(f.name.endswith("_report.html") for f in files), [f.name for f in files]
    ''')


def test_sweep_cancelled_after_a_run_keeps_it_and_lists_the_runs_not_run():
    """A sweep cancelled after its first run (a stand-in worker; the document as the service writes one):
    the finished run is kept and overlaid alone, the cancel and the run not run are said with their
    reason, the cancelled run is listed with its error, and the badge is not PASS."""
    run_in_window(HELPERS + f'''
        from coppernicus.app import si_worker
        from coppernicus.results import SiCornerWaves
        si_worker.SiWorker.start = lambda self, *a: None
        window.open_project({RELAXED!r})
        window.project.si.channels[0].sweep.series_r_ohm = {{"R1": [22.0, 47.0]}}
        si = window.si
        page.show_channel("CLK")
        si.sweep("CLK", ["series_r_ohm"], "quick")
        worker = si.worker
        t = [k * 1e-10 for k in range(50)]
        waves = SiCornerWaves("nominal", 1e-10, t, {{"U1.1": [3.3 * (k > 5) for k in range(50)],
                                                     "U2.1": [3.3 * (k > 8) for k in range(50)]}})
        held = worker.kwargs["held"]
        held.sweep_runs["CLK"] = [("nominal", [waves])]
        held.waves["CLK"] = [waves]
        held.thresholds["CLK"] = {{"U2.1": {{"VIH": 2.0, "VIL": 0.8}}}}
        held.levels["CLK"] = (0.0, 3.3)
        probes = {{"U1.1": {{"role": "driver", "edges": []}}, "U2.1": {{"role": "receiver", "edges": []}}}}
        nominal = {{"name": "CLK", "verdict": "pass", "z0_verdict": "pass", "waveform_verdict": "pass",
                    "failed": [], "not_judged": [], "stimulus": {{"kind": "step"}},
                    "corners": {{"nominal": {{"probes": probes, "verdicts": [], "ranked": [], "delays": [],
                                               "accuracy": {{"timestep_err_v": 0.01,
                                                             "timestep_err_pct_of_swing": 0.3,
                                                             "target_pct_of_swing": 1.0,
                                                             "within_target": True,
                                                             "extraction_err_pct": 1.0}}}}}}}}
        stopped = "CLK, R1 = 22 ohm: not solved: the sweep was cancelled after 1 of 2 run(s)"
        text = ("cancelled after 1 of 2 run(s): the finished runs are kept and written; each run not "
                "solved is a cancelled error")
        doc = {{"kind": "si_sweep", "channel": "CLK", "verdict": "error", "verdict_note": "Error: 1 run",
                "kinds": ["series_r_ohm"], "failed": [], "not_judged": [], "comparison": [],
                "errors": [{{"run": "R1 = 22 ohm", "code": "cancelled", "message": stopped, "hint": ""}}],
                "runs": [{{"label": "nominal", "kind": "nominal", "verdict": "pass", "channel": nominal}},
                         {{"label": "R1 = 22 ohm", "kind": "series_r_ohm", "verdict": "error",
                           "error": {{"code": "cancelled", "message": stopped, "hint": ""}}}}],
                "skipped_runs": [{{"label": "R1 = 47 ohm", "kind": "series_r_ohm", "value": {{}},
                                   "reason": "the same value as another run"}}],
                "cancelled": {{"finished_count": 1, "run_count": 2, "text": text}},
                "files": {{}}, "rule_d": {{"text": ""}}}}
        worker.succeeded.emit(doc)
        app.processEvents()
        note = page.sweep_note.text()
        assert f"Cancelled: {{text}}." in note, note
        assert "Not run: R1 = 47 ohm: the same value as another run" in note, note
        for ax in page.sweep_plot.figure.axes:
            assert [l.get_label() for l in ax.get_lines() if not l.get_label().startswith("_")] == ["nominal"]
        rows = cells(page.deciding_table)
        assert rows == [["R1 = 22 ohm", "", "run", "cancelled", "ERROR", stopped]], rows
        assert page.verdict.badge.text() != "PASS"
        si.worker = None
    ''')


def test_super_quick_has_no_pass_or_fail(tmp_path):
    code, doc = _cli_solve(RELAXED, "super_quick", tmp_path / "cli")
    assert (code, doc["verdict"]) == (3, "not_judged"), (code, doc["verdict"])
    run_in_window(HELPERS + f'''
        window.open_project({RELAXED!r})
        window.si.set_level("super_quick")
        window.solve_si()
        wait_idle()
        r = window.si.result("CLK")
        assert r.level == "super_quick"
        assert page.verdict.badge.text() == "not judged"
        assert page.disclaimer.isVisible() or not page.disclaimer.isHidden()
        assert page.disclaimer.text().startswith("Super quick level"), page.disclaimer.text()
        texts = page_texts(page)
        bad = [t for t in texts if "PASS" in t or "FAIL" in t or t.strip().lower() in ("pass", "fail")]
        assert not bad, bad
        assert all(c.state != "fail" for c in page.verdict.shown_cards())
        window.refresh_badges()
        assert window.navigator.badge_of(page)[1] == "not judged"
    ''')


def test_ibis_channel_with_library_solves_three_corners(tmp_path):
    """si-ibis after importing the synthetic IBIS file into the temporary library: three corners, each
    overlaid or chosen alone; every IBIS verdict names its file, model and keyword; the badge is the CLI's
    verdict."""
    from coppernicus.service import ibis
    ibis.import_ibis(IBS)                                # the temporary library (the fixture's)
    code, doc = _cli_solve(IBIS, "quick", tmp_path / "cli")
    word = BADGE[doc["verdict"]]
    run_in_window(HELPERS + f'''
        window.open_project({IBIS!r})
        window.si.set_level("quick")
        window.solve_si()
        wait_idle()
        doc = window.si.result("CLK").solve_doc
        assert "error" not in doc, doc.get("error")
        assert list(doc["corners"]) == ["typ", "min", "max"], list(doc["corners"])
        box = page.corner_box
        assert [box.itemText(i) for i in range(box.count())] == ["All corners", "typ", "min", "max"]
        for ax in page.plot.figure.axes:
            assert [l.get_label() for l in ax.get_lines() if not l.get_label().startswith("_")] == \\
                ["typ", "min", "max"]
        box.setCurrentIndex(2)
        app.processEvents()
        for ax in page.plot.figure.axes:
            assert [l.get_label() for l in ax.get_lines() if not l.get_label().startswith("_")] == ["min"]
        sources = {{r[7] for r in cells(page.verdict_table) if r[6] in ("PASS", "FAIL")}}
        ibis_sources = [s for s in sources if s.startswith("IBIS synthetic_io33.ibs, model ")]
        assert any("[Model Spec]" in s for s in ibis_sources), sources
        assert page.verdict.badge.text() == {word!r}
        accuracy = [c for c in page.verdict.shown_cards() if c.key.startswith("Accuracy")]
        assert accuracy and all(corner in accuracy[0].detail for corner in ("typ", "min", "max")), accuracy
    ''')


def test_hover_reads_the_nearest_sample():
    """The pure readout, as the HTML report's plots read a curve: the nearest real sample in pixels, named by
    its curve, probe and role, time in ns and voltage to five digits."""
    import numpy as np

    from coppernicus.app.si_plot import fmt_num, nearest_sample, readout_text
    t = np.array([0.0, 1.0, 2.0, 3.0])
    a = (t, np.array([0.0, 1.0, 2.0, 3.0]))
    b = (t, np.array([3.0, 3.0, 3.0, 3.0]))
    hit = nearest_sample([a, b], 1.1, 2.9, 100.0, 100.0)
    assert hit == (1, 1)                    # b's sample at t = 1 is 14 px away, a's nearest 127 px
    assert nearest_sample([a, b], 2.0, 2.0, 100.0, 1.0) == (0, 2)
    assert nearest_sample([], 0.0, 0.0, 1.0, 1.0) is None
    assert readout_text("typ", "U2.1", "receiver", 1.5e-9, 3.123456) == \
        "typ, U2.1 (receiver): t = 1.5 ns, V = 3.1235 V"
    assert readout_text("R1 = 22 ohm", "U1.1", "", 12.34567e-9, -0.000012) == \
        "R1 = 22 ohm, U1.1: t = 12.35 ns, V = -1.2000e-5 V"
    assert [fmt_num(x) for x in (None, 0.0, 1234.5, 0.00012345, 2e6, float("nan"))] == \
        ["–", "0", "1235", "0.0001234", "2.000e+6", "–"]  # as node prints fmtNum


def test_the_accuracy_card_is_marked_when_the_cells_waveform_term_is_above_the_budget():
    """Step 3 review M8: at the accuracy target, a corner whose time step error plus the cells' waveform
    term is above the waveform budget (within_budget False) marks the Accuracy card for attention, as a time
    step above its target does; within the budget it stays plain. Reported, never a fail."""
    from coppernicus.app.si_waves import waves_cards

    def corner(within_budget):
        return {"accuracy": {"timestep_err_v": 0.001, "timestep_err_pct_of_swing": 0.03,
                             "target_pct_of_swing": 1.0, "within_target": True, "extraction_err_pct": 2.0,
                             "segmentation_err_pct_of_swing": 0.9, "waveform_budget_pct_of_swing": 1.0,
                             "within_budget": within_budget}}
    for within, state, word in ((False, "attention", "ABOVE"), (True, "", "within")):
        card = next(c for c in waves_cards({"corners": {"typ": corner(within)}}) if c.key == "Accuracy")
        assert card.state == state and f"{word} the 1 % budget" in card.detail, card


def test_what_would_judge_follows_the_reasons():
    from coppernicus.app.si_waves import what_would_judge
    from coppernicus.si_verdicts import NO_THRESHOLDS_REASON, NOT_ARRIVED_REASON, NOT_SETTLED_REASON
    from coppernicus.signal_integrity import SUPER_QUICK_REASON
    assert "thresholds" in what_would_judge({"reason": NO_THRESHOLDS_REASON})
    assert "window" in what_would_judge({"reason": NOT_SETTLED_REASON + "; band 0.1 V"})
    assert "window" in what_would_judge({"reason": NOT_ARRIVED_REASON})
    assert "quick" in what_would_judge({"reason": SUPER_QUICK_REASON})
    ranked = "no limit set (limits.overshoot_v): ranked, not judged"
    assert "limits.overshoot_v" in what_would_judge({"reason": ranked})
    assert what_would_judge({"reason": "something new"}) == ""


# Stand-in runs (no solver): a channel entry and its waveforms, as the service's documents hold them.
STAND_IN = '''
        from coppernicus.app import si_worker
        from coppernicus.results import SiCornerWaves
        si_worker.SiWorker.start = lambda self, *a: None
        T = [k * 1e-10 for k in range(50)]

        def waves(delay):
            return SiCornerWaves("nominal", 1e-10, T, {"U1.1": [3.3 * (k > 5) for k in range(50)],
                                                       "U2.1": [3.3 * (k > delay) for k in range(50)]})

        def entry(delay_s):
            probes = {"U1.1": {"role": "driver", "edges": []}, "U2.1": {"role": "receiver", "edges": []}}
            corner = {"probes": probes, "verdicts": [], "ranked": [],
                      "delays": [{"receiver": "U2.1", "edge_index": 0, "delay_50_s": delay_s}],
                      "accuracy": {"timestep_err_v": 0.01, "timestep_err_pct_of_swing": 0.3,
                                   "target_pct_of_swing": 1.0, "within_target": True,
                                   "extraction_err_pct": 1.0}}
            return {"name": "CLK", "verdict": "pass", "z0_verdict": "pass", "waveform_verdict": "pass",
                    "failed": [], "not_judged": [], "stimulus": {"kind": "step"},
                    "corners": {"nominal": corner}}

        def sweep_doc(nominal):
            return {"kind": "si_sweep", "channel": "CLK", "verdict": "pass", "verdict_note": "",
                    "kinds": ["series_r_ohm"], "failed": [], "not_judged": [], "comparison": [], "errors": [],
                    "skipped_runs": [], "files": {}, "rule_d": {"text": ""},
                    "runs": [{"label": "nominal", "kind": "nominal", "verdict": "pass", "channel": nominal}]}

        def hold(worker, w):
            held = worker.kwargs["held"]
            held.waves["CLK"] = [w]
            held.thresholds["CLK"] = {"U2.1": {"VIH": 2.0, "VIL": 0.8}}
            held.levels["CLK"] = (0.0, 3.3)
            if worker.job == "sweep":
                held.sweep_runs["CLK"] = [("nominal", [w])]
'''


def test_a_sweep_after_a_solve_keeps_the_page_on_one_run():
    """A sweep of the same setup after a solve holds its own reference waves: the page's plot and tables
    stay the solve's (one run, named), the sweep is in its tab; an extraction of another setup then
    replaces the whole result, and the page says not solved."""
    run_in_window(HELPERS + STAND_IN + f'''
        from coppernicus.app.si_channel import NOT_SOLVED
        window.open_project({RELAXED!r})
        window.project.si.channels[0].sweep.series_r_ohm = {{"R1": [22.0]}}
        si = window.si
        si.set_level("quick")
        page.show_channel("CLK")
        si.solve(["CLK"], "quick")
        solved = waves(8)
        hold(si.worker, solved)
        si.worker.succeeded.emit({{"kind": "si_solve", "verdict": "pass", "channels": [entry(1e-11)]}})
        assert page.plot._last[1] == [solved] and column(page.delay_table, "50 % (ps)") == ["10"]
        si.sweep("CLK", ["series_r_ohm"], "quick")
        swept = waves(20)
        hold(si.worker, swept)
        si.worker.succeeded.emit(sweep_doc(entry(5e-11)))
        r = si.result("CLK")
        assert r.sweep_doc is not None and r.solve_doc is not None and not r.stale
        assert r.held.waves["CLK"] == [swept]                    # the sweep's, held over the solve's
        assert page.plot._last[1] == [solved], "the plot left the solve's run"
        assert column(page.delay_table, "50 % (ps)") == ["10"]  # the tables: the same run
        assert "Shown: the Solve SI run" in page.summary.text(), page.summary.text()
        assert page.sweep_plot.figure.axes                        # the sweep, in its own tab
        # an extraction of another setup: the solve and the sweep go, on this page too
        window.project.si.channels[0].limits.z0_max_ohm = 61.0
        si.extract(["CLK"], "quick")
        si.worker.succeeded.emit({{"kind": "si_extraction", "verdict": "pass",
                                  "channels": [{{"name": "CLK", "verdict": "pass"}}]}})
        assert si.result("CLK").solve_doc is None
        assert page.summary.text() == NOT_SOLVED and not page.plot.figure.axes
    ''')


def test_the_sweep_reference_run_is_named_and_an_error_is_rich_text():
    run_in_window(HELPERS + STAND_IN + f'''
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QTextDocument
        window.open_project({RELAXED!r})
        window.project.si.channels[0].sweep.series_r_ohm = {{"R1": [22.0]}}
        si = window.si
        si.set_level("quick")
        page.show_channel("CLK")
        si.sweep("CLK", ["series_r_ohm"], "quick")
        swept = waves(20)
        hold(si.worker, swept)
        si.worker.succeeded.emit(sweep_doc(entry(5e-11)))
        assert page.plot._last[1] == [swept] and column(page.delay_table, "50 % (ps)") == ["50"]
        shown = QTextDocument()
        shown.setHtml(page.summary.text())
        assert "Shown: the sweep's reference run (nominal)" in shown.toPlainText(), shown.toPlainText()
        # an error's text (escaped) is read as rich text: quotes and ampersands show as they are
        error = {{"code": "si_ibis_not_in_library", "message": "U1's model & file",
                 "hint": "import the model's file"}}
        si.solve(["CLK"], "quick")
        si.worker.succeeded.emit({{"kind": "si_solve", "verdict": "not_judged",
                                  "channels": [{{"name": "CLK", "verdict": "not_judged", "error": error}}]}})
        assert page.summary.textFormat() == Qt.RichText
        shown = QTextDocument()
        shown.setHtml(page.summary.text())
        assert shown.toPlainText() == "CLK: U1's model & file (import the model's file)", shown.toPlainText()
    ''')


def test_export_asks_before_replacing_files_of_the_same_name(tmp_path):
    src, dest = tmp_path / "run", tmp_path / "out"
    src.mkdir()
    dest.mkdir()
    (src / "a_si_solve.json").write_text("new", encoding="utf-8")
    (src / "b.png").write_text("new", encoding="utf-8")
    run_in_window(HELPERS + f'''
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        src, dest = Path({str(src)!r}), Path({str(dest)!r})
        files = [src / "a_si_solve.json", src / "b.png"]
        asked, answer = [], [QMessageBox.No]
        QMessageBox.question = staticmethod(lambda parent, title, text, *a, **k:
                                            asked.append(text) or answer[0])
        QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: str(dest))
        channel = window.si_channel
        page.export_files = lambda: list(files)
        channel.export_sources = lambda: list(files)
        for dialog in (page._export_dialog, channel.export_dialog):
            for f in dest.iterdir():
                f.unlink()
            asked.clear()
            dialog()                                          # nothing there yet: copied, nothing asked
            assert not asked and sorted(f.name for f in dest.iterdir()) == ["a_si_solve.json", "b.png"]
            (dest / "b.png").write_text("old", encoding="utf-8")
            answer[0] = QMessageBox.No
            dialog()                                          # one there: asked; No keeps it
            assert len(asked) == 1 and "b.png" in asked[0] and "a_si_solve.json" in asked[0]
            assert (dest / "b.png").read_text(encoding="utf-8") == "old"
            answer[0] = QMessageBox.Yes
            dialog()
            assert (dest / "b.png").read_text(encoding="utf-8") == "new"
    ''')
