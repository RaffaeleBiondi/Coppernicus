"""The app's SI frame (0.6.x Task 2.1, spec A1, D10), offscreen: the navigator's "Signal integrity" group
and its two pages, the SI setup that follows them with its two verbs, their shortcuts, the Mesher box that
does not apply to SI, the service's errors reaching the controller as they are, the stale and generation
rules of a run's result, and a super quick result that is never PASS. Synthetic examples only."""

import os

import pytest

pytest.importorskip("PySide6")

from test_app_window import run_in_window  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
RELAXED = os.path.join(ROOT, "examples", "si", "si-relaxed.coppernicus.yml")
LINE = os.path.join(ROOT, "examples", "si", "si-line.coppernicus.yml")
BOARD = os.path.join(ROOT, "examples", "si", "si.kicad_pcb")

# Run the controller's worker to its end (offscreen, in the child process).
WAIT = '''
        import time as _time

        def wait_idle(timeout=300.0):
            end = _time.monotonic() + timeout
            while window.si.busy():
                app.processEvents()
                _time.sleep(0.02)
                assert _time.monotonic() < end, "the SI run did not end"
            app.processEvents()
'''


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    """The app's settings, the extraction cache and the IBIS library in temp folders (the child process
    inherits them): never the user's."""
    monkeypatch.setenv("COPPERNICUS_SETTINGS_DIR", str(tmp_path / "settings"))
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path / "ibis"))


def test_navigator_has_the_si_group_and_two_pages():
    run_in_window('''
        from coppernicus.app import shown_label
        nav, pages = window.navigator, window.results_tabs
        assert nav.groups()[-1] == "Signal integrity", nav.groups()
        group = nav._groups["Signal integrity"]
        assert [group.child(i).text(0) for i in range(group.childCount())] == ["Channel", "Waveforms"]
        assert not group.icon(0).isNull()
        labels = [shown_label(pages.tabText(i)) for i in range(pages.count())]
        assert labels[-2:] == ["Channel", "Waveforms"], labels
        nav.setCurrentItem(group)                                    # a group shows its first page
        assert pages.currentWidget() is window.si_channel
        # before anything is solved: both pages and the group say "not solved"
        window.refresh_badges()
        assert nav.badge_of(window.si_channel) == ("ns", "not solved")
        assert nav.badge_of(window.si_waves) == ("ns", "not solved")
        assert nav.group_badge("Signal integrity") == ("ns", "not solved")
        assert "Not solved" in window.si_channel.summary.text()
        assert "Not solved" in window.si_waves.summary.text()
    ''')


def test_si_setup_follows_the_pages():
    run_in_window(f'''
        from PySide6.QtWidgets import QTabWidget
        dock, pages = window.setup_dock, window.results_tabs
        window.show()
        window.open_project({RELAXED!r})
        app.processEvents()
        for page, button, text in ((window.si_channel, window.si_extract_button, "Extract lines"),
                                   (window.si_waves, window.si_solve_button, "Solve SI")):
            pages.setCurrentWidget(page)
            assert dock.current() == "si" and dock.title.text() == "SI setup"
            assert button.isVisible() and button.text().startswith(text), button.text()
            assert dock.stack.currentWidget().isAncestorOf(button)
            assert window.map_size() == "none" and not window.map_pane.isVisible()
            assert not window.mesher_box.isVisible()                 # SI always meshes with rust
            assert window.si_mesher_note.isVisible()
            assert window.si_mesher_note.text() == ("SI meshes with the rust mesher (the Mesher choice "
                                                    "applies to the PI analyses)")
        tabs = window.si_panel.tabs
        assert isinstance(tabs, QTabWidget) and dock.isAncestorOf(tabs)
        assert [tabs.tabText(i) for i in range(tabs.count())] == ["Channel", "Models", "Stimulus", "Sweep",
                                                                  "Limits"]
        assert window.si_panel.current_channel() == "CLK"
        pages.setCurrentWidget(window.problems)                       # back on a PI page: the box again
        assert window.mesher_box.isVisible() and not window.si_mesher_note.isVisible()
        assert window.map_size() == "full"
    ''')


def test_si_shortcuts_are_unique():
    run_in_window('''
        from PySide6.QtGui import QAction, QKeySequence, QShortcut
        acts = window.toolbar_actions
        assert acts["extract_lines"].text() == "Extract lines" and acts["solve_si"].text() == "Solve SI"
        bar = window.findChild(type(window.addToolBar("probe")), "Main")
        assert acts["extract_lines"] in bar.actions() and acts["solve_si"] in bar.actions()
        keys = [a.shortcut() for a in window.findChildren(QAction) if not a.shortcut().isEmpty()]
        keys += [s.key() for s in window.findChildren(QShortcut) if not s.key().isEmpty()]
        seen = {}
        for k in keys:
            text = k.toString(QKeySequence.PortableText)
            seen[text] = seen.get(text, 0) + 1
        twice = {k: n for k, n in seen.items() if n > 1}
        assert not twice, twice
        for key in ("extract_lines", "solve_si"):
            assert not acts[key].shortcut().isEmpty()
        rows = dict(window.shortcuts_rows())
        assert "Extract lines" in rows and "Solve SI" in rows
    ''')


def test_mesher_box_does_not_change_si(tmp_path):
    """The Mesher box (the PI analyses') changes no SI document: two super quick extractions, each from a
    cold cache of its own, with the box on two different meshers, give the same document."""
    run_in_window(WAIT + f'''
        import os
        from coppernicus.app import mesher as app_mesher
        from coppernicus.engine.si import memory_budget
        available = memory_budget.available_memory()            # the estimate says it: one reading for both
        memory_budget.available_memory = lambda: available
        window.open_project({LINE!r})
        docs, used = [], []
        for k, cache in enumerate(({str(tmp_path / "c1")!r}, {str(tmp_path / "c2")!r})):
            if k == 1:                                   # the other mesher in the box (the app's choice)
                app_mesher.save_choice("triangle" if used[0] != "triangle" else "rust")
                window.mesher_box.refresh()
            used.append(window.mesher_name())
            os.environ["COPPERNICUS_CACHE_DIR"] = cache
            heard = []
            window.si.extraction_changed.connect(heard.append)
            window.si.failed.connect(lambda job, e: heard.append(("failed", job, e)))
            window.si.extract(None, "super_quick")
            wait_idle()
            assert heard == ["LINE"], heard
            docs.append(window.si.result("LINE").extract_doc)
            window.si.extraction_changed.disconnect()
            window.si.failed.disconnect()
        assert used[0] != used[1], used                          # the box did change

        def stripped(d):
            if isinstance(d, dict):
                return {{k: stripped(v) for k, v in d.items()
                         if k not in ("csv_file", "png_file", "timing_s", "total_s")}}
            if isinstance(d, list):
                return [stripped(v) for v in d]
            return d
        assert stripped(docs[0]) == stripped(docs[1])
        assert docs[0]["verdict"] == "not_judged"               # super quick: never judged
    ''')


def test_service_error_reaches_failed_signal_with_code():
    run_in_window(WAIT + f'''
        window.open_board({BOARD!r})                            # a board, no SI channel in its project
        failed, busy = [], []
        window.si.failed.connect(lambda job, e: failed.append((job, e)))
        window.si.busy_changed.connect(busy.append)
        window.si.extract(None, "quick")
        wait_idle()
        (job, error), = failed
        assert job == "extract" and busy == [True, False]
        assert error.code == "invalid_input" and "no SI channel" in error.message
        assert "si propose" in error.hint                       # the service's own hint, as it is
        assert error.message in window.si_channel.summary.text()
    ''')


def test_stale_and_generation_rules():
    """A result from an older generation (the board reloaded, another project opened) is dropped; an edit
    of the channel entry marks the held result stale, and an edit made while the run was in flight too."""
    run_in_window(f'''
        from coppernicus.app import si_worker
        si_worker.SiWorker.start = lambda self, *a: None      # the runs are driven by hand below
        window.open_project({RELAXED!r})
        si = window.si

        def doc(tag):
            return {{"kind": "si_extraction", "verdict": "pass",
                    "channels": [{{"name": "CLK", "verdict": "pass", "tag": tag}}]}}

        si.extract(["CLK"], "quick")
        first = si.worker
        assert si.busy() and first.job == "extract" and first.kwargs["quick"] is True
        first.succeeded.emit(doc(1))
        assert not si.busy()
        r = si.result("CLK")
        assert r.extract_doc["tag"] == 1 and r.level == "quick" and not r.stale
        limits = window.project.si.channels[0].limits
        limits.z0_max_ohm = 60.0                                  # an edit: stale
        assert si.result("CLK").stale
        limits.z0_max_ohm = 55.0                                  # undone: current again
        assert not si.result("CLK").stale
        si.set_level("full")                                      # another level: not this result's
        assert si.result("CLK").stale and si.level() == "full"
        si.set_level("quick")
        assert not si.result("CLK").stale

        si.extract(["CLK"], "quick")                              # an edit while the run is in flight
        second = si.worker
        limits.z0_max_ohm = 60.0
        second.succeeded.emit(doc(2))
        r = si.result("CLK")
        assert r.extract_doc["tag"] == 2 and r.stale              # shown, with the stale mark
        limits.z0_max_ohm = 55.0                                  # undone: what the run ran with
        assert not si.result("CLK").stale

        si.extract(["CLK"], "quick")
        third = si.worker
        window.reload_board()                                     # a new generation
        assert not si.busy() and third.generation != si.generation
        third.succeeded.emit(doc(3))                              # from the old generation: dropped
        r = si.result("CLK")
        assert r.extract_doc["tag"] == 2 and r.stale              # the board changed: stale
        window.open_project({RELAXED!r})
        assert si.result("CLK").stale
    ''')


def test_super_quick_badge_is_never_pass():
    run_in_window(f'''
        from coppernicus.app import si_worker
        si_worker.SiWorker.start = lambda self, *a: None
        window.open_project({RELAXED!r})
        si, nav = window.si, window.navigator

        def finish(level, job, verdict):
            si.set_level(level)                                   # the result is at the level chosen
            getattr(si, job)(["CLK"], level)
            entry = {{"name": "CLK", "verdict": verdict}}
            si.worker.succeeded.emit({{"kind": "x", "verdict": verdict, "channels": [entry]}})
            window.refresh_badges()

        finish("quick", "extract", "pass")                        # sanity: a quick PASS is shown
        assert nav.badge_of(window.si_channel) == ("pass", "PASS")
        assert nav.group_badge("Signal integrity") == ("pass", "PASS")
        for verdict in ("pass", "fail"):
            finish("super_quick", "extract", verdict)
            finish("super_quick", "solve", verdict)
            for page in (window.si_channel, window.si_waves):
                assert nav.badge_of(page) == ("nj", "not judged"), (verdict, nav.badge_of(page))
            assert nav.group_badge("Signal integrity") == ("nj", "not judged")
    ''')


def test_real_runs_fill_the_result_on_the_gui_thread():
    """Each job through a real worker: the estimate, the extraction, the solve (its held waves, cuts and
    thresholds, its files on disk, the solve's own extraction as extract_doc) and the proposal; every
    result handled on the GUI thread. Without a board the verbs say to open one."""
    run_in_window(WAIT + f'''
        from pathlib import Path
        from PySide6 import QtCore
        si = window.si
        window.extract_lines()                                   # no board yet: says so, runs nothing
        assert not si.busy() and "Open a board" in window.statusBar().currentMessage()
        assert si.propose(driver="U3.1") is None
        window.open_project({LINE!r})
        on_gui = []
        handle = si._succeeded

        def checked(worker, doc):
            on_gui.append(QtCore.QThread.currentThread() is app.thread())
            handle(worker, doc)
        si._succeeded = checked
        heard = []
        for signal in ("estimate", "extraction_changed", "solve_changed", "proposed", "failed"):
            getattr(si, signal).connect(lambda *a, s=signal: heard.append((s, a)))
        si.extract_estimate(None, "super_quick")
        wait_idle()
        assert [h[0] for h in heard] == ["estimate"] and heard[0][1][0] == "LINE", heard
        assert "distinct cut" in heard[0][1][1]["text"]
        heard.clear()
        si.solve(["LINE"], "super_quick")
        wait_idle()
        assert ("solve_changed", ("LINE",)) in heard and not [h for h in heard if h[0] == "failed"], heard
        si.set_level("super_quick")
        r = si.result("LINE")
        assert not r.stale and r.level == "super_quick" and r.solve_doc["name"] == "LINE"
        assert r.extract_doc == r.solve_doc["extraction"]       # the solve's own extraction
        assert r.held.waves["LINE"] and r.held.cuts["LINE"] and r.held.thresholds["LINE"]
        assert r.files and all(Path(f).is_file() for f in r.files)
        assert {{Path(f).suffix for f in r.files}} == {{".csv", ".png", ".json"}}
        assert window.si_waves is not None and si.verdicts("LINE")["waveforms"][0] == "not_judged"
        heard.clear()
        si.propose(driver="U3.1")
        wait_idle()
        assert heard and heard[0][0] == "proposed", heard
        assert heard[0][1][0]["project_entry"]["driver"]["pin"] == "U3.1"
        assert on_gui and all(on_gui), on_gui
        folder = si.folder
        assert folder is not None and folder.is_dir()
        window.close()                                           # the results folder goes with the window
        assert not folder.exists()
    ''')


def test_an_entry_with_an_error_is_not_solved():
    """A channel the service could not run (its entry carries an error, e.g. an IBIS file not imported:
    verdict not_judged with the error) badges "not solved", never a verdict."""
    run_in_window(f'''
        from coppernicus.app import si_worker
        si_worker.SiWorker.start = lambda self, *a: None
        window.open_project({RELAXED!r})
        si = window.si
        si.solve(["CLK"], "quick")
        error = {{"code": "si_ibis_not_in_library", "message": "not in the library", "hint": "import it"}}
        si.worker.succeeded.emit({{"kind": "si_solve", "verdict": "not_judged",
                                  "channels": [{{"name": "CLK", "verdict": "not_judged", "error": error}}]}})
        window.refresh_badges()
        assert si.verdicts("CLK")["waveforms"] == (None, False)
        assert window.navigator.badge_of(window.si_waves) == ("ns", "not solved")
        assert "not in the library" in window.si_waves.summary.text()
    ''')


def test_copper_temperature_and_stackup_variants_mark_a_result_stale():
    """Both are inputs of a run (the copper's resistivity; a sweep's variants): editing either marks the
    held result stale, on the controller and on the page's badge; undone, it is current again."""
    run_in_window(f'''
        from coppernicus.app import si_worker
        from coppernicus.project import Project
        si_worker.SiWorker.start = lambda self, *a: None
        window.open_project({RELAXED!r})
        si, page = window.si, window.si_channel
        si.extract(["CLK"], "quick")
        si.worker.succeeded.emit({{"kind": "si_extraction", "verdict": "pass",
                                  "channels": [{{"name": "CLK", "verdict": "pass"}}]}})
        assert not si.result("CLK").stale and page.verdict.badge.property("stale") != "true"
        settings = window.project.settings
        before = settings.copper_temp_c
        settings.copper_temp_c = before + 40.0
        window._settings_edited()                                  # the window's settings edit
        assert si.result("CLK").stale and page.verdict.badge.property("stale") == "true"
        settings.copper_temp_c = before
        window._settings_edited()
        assert not si.result("CLK").stale and page.verdict.badge.property("stale") != "true"
        variants = Project.from_dict({{"si": {{"stackup_variants": [
            {{"name": "thin", "dielectrics": [{{"between": ["F.Cu", "In1.Cu"], "epsilon_r": 4.0}}]}}]}}}})
        window.project.si.stackup_variants = variants.si.stackup_variants
        window.si_panel.setup_changed.emit()
        assert si.result("CLK").stale and page.verdict.badge.property("stale") == "true"
        assert not si.board_stale("CLK")                           # an edit, not another board
        window.reload_board()
        assert si.board_stale("CLK")
    ''')


def test_the_level_box_is_one_and_in_the_si_setup_foot():
    run_in_window('''
        from coppernicus.app.si_level import SiLevelChoice
        dock = window.setup_dock
        boxes = window.findChildren(SiLevelChoice)
        assert len(boxes) == 1 and boxes[0] is window.si_channel.level_choice
        foot = window.si_extract_button.parentWidget()
        assert foot.objectName() == "setupFoot" and foot.layout().itemAt(0).widget() is boxes[0]
        assert foot.isAncestorOf(window.si_solve_button)               # the same foot for both SI pages
        for page in (window.si_channel, window.si_waves):
            window.results_tabs.setCurrentWidget(page)
            assert not boxes[0].isHidden() and dock.stack.currentWidget().isAncestorOf(boxes[0])
    ''')


def test_run_documents_are_held_with_the_result():
    """The run's whole document (its disclaimer, mode, assumptions, warnings) is held with the result: the
    extraction's run document follows the run its extraction came from; a solve keeps its own."""
    run_in_window(f'''
        from coppernicus.app import si_worker
        si_worker.SiWorker.start = lambda self, *a: None
        window.open_project({RELAXED!r})
        si, page = window.si, window.si_channel
        ext = {{"name": "CLK", "verdict": "pass", "legs": []}}
        extraction = {{"kind": "si_extraction", "verdict": "pass", "assumptions": ["a1"], "warnings": ["w1"],
                      "channels": [ext]}}
        si.extract(["CLK"], "quick")
        si.worker.succeeded.emit(extraction)
        r = si.result("CLK")
        assert r.run_doc is extraction and page.run_document() is extraction
        assert "a1" in page.notes.toPlainText() and "w1" in page.notes.toPlainText()
        own = {{"name": "CLK", "verdict": "pass", "legs": [], "own": True}}
        solve = {{"kind": "si_solve", "verdict": "pass", "assumptions": ["a2"], "warnings": [],
                 "channels": [{{"name": "CLK", "verdict": "pass", "extraction": own}}]}}
        si.solve(["CLK"], "quick")
        si.worker.succeeded.emit(solve)
        r = si.result("CLK")
        assert r.extract_doc is own and r.run_doc is solve and r.solve_run_doc is solve
        assert page.run_document() is solve and "a2" in page.notes.toPlainText()
        bare = {{"kind": "si_solve", "verdict": "pass", "channels": [{{"name": "CLK", "verdict": "pass"}}]}}
        si.solve(["CLK"], "quick")                                 # a solve with no extraction of its own
        si.worker.succeeded.emit(bare)
        r = si.result("CLK")
        assert r.extract_doc is own and r.run_doc is solve and r.solve_run_doc is bare
    ''')


def test_badges_take_every_channel_of_the_project():
    """Two channels, the shown one passes and the other fails: the pages' and the group's badges say FAIL
    whichever is shown, and each page names every channel's verdict."""
    run_in_window(f'''
        import dataclasses
        from coppernicus.app import si_worker
        si_worker.SiWorker.start = lambda self, *a: None
        window.open_project({RELAXED!r})
        si, nav = window.si, window.navigator
        ch = window.project.si.channels[0]
        window.project.si.channels.append(dataclasses.replace(ch, name="CLK_B"))
        si.extract(None, "quick")
        si.worker.succeeded.emit({{"kind": "si_extraction", "verdict": "fail", "channels": [
            {{"name": "CLK", "verdict": "pass"}}, {{"name": "CLK_B", "verdict": "fail"}}]}})
        for shown in ("CLK", "CLK_B"):
            window.si_panel.choose_channel(shown)
            window.refresh_badges()
            assert window.si_panel.current_channel() == shown
            assert nav.badge_of(window.si_channel) == ("fail", "FAIL"), shown
            assert nav.group_badge("Signal integrity") == ("fail", "FAIL"), shown
            line = window.si_channel.channels_line
            assert not line.isHidden() and line.text() == "2 channels: CLK PASS, CLK_B FAIL", line.text()
            assert window.si_waves.channels_line.text() == "2 channels: CLK not solved, CLK_B not solved"
        # a channel the project no longer lists leaves the badges
        window.project.si.channels.pop()
        window.refresh_badges()
        assert nav.badge_of(window.si_channel) == ("pass", "PASS")
        assert window.si_channel.channels_line.isHidden()
    ''')


def test_an_ibis_import_marks_a_not_in_library_result_stale():
    run_in_window(f'''
        from coppernicus.app import si_worker
        si_worker.SiWorker.start = lambda self, *a: None
        window.open_project({RELAXED!r})
        si = window.si
        si.solve(["CLK"], "quick")
        error = {{"code": "si_ibis_not_in_library", "message": "not in the library", "hint": "import it"}}
        si.worker.succeeded.emit({{"kind": "si_solve", "verdict": "not_judged",
                                  "channels": [{{"name": "CLK", "verdict": "not_judged", "error": error}}]}})
        assert not si.result("CLK").stale
        window.si_panel.library_changed()                          # an import, another library folder
        assert si.result("CLK").stale and not si.board_stale("CLK")
        si.solve(["CLK"], "quick")                                 # solved again: current
        si.worker.succeeded.emit({{"kind": "si_solve", "verdict": "pass",
                                  "channels": [{{"name": "CLK", "verdict": "pass"}}]}})
        assert not si.result("CLK").stale
        window.si_panel.library_changed()                          # no "not in the library": unchanged
        assert not si.result("CLK").stale
    ''')


def test_a_finished_worker_is_released():
    run_in_window(f'''
        import shiboken6
        from coppernicus.app import si_worker
        si_worker.SiWorker.start = lambda self, *a: None
        window.open_project({RELAXED!r})
        si = window.si
        si.extract(["CLK"], "quick")
        worker = si.worker
        worker.succeeded.emit({{"kind": "si_extraction", "verdict": "pass",
                               "channels": [{{"name": "CLK", "verdict": "pass"}}]}})
        worker.finished.emit()                                     # the thread ended, after its result
        assert worker.kwargs == {{}} and si.result("CLK").extract_doc["verdict"] == "pass"
        app.processEvents()
        app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        assert not shiboken6.isValid(worker)
    ''')


def test_closing_during_an_si_run_says_why_it_waits():
    run_in_window(f'''
        import time
        from coppernicus.app import si_worker
        si_worker.SiWorker.run = lambda self: time.sleep(0.5)     # a step that checks Cancel only after
        window.open_project({RELAXED!r})
        window.dirty = False
        said = []
        window.statusBar().messageChanged.connect(said.append)
        window.si.extract(["CLK"], "quick")
        assert window.si.running()
        window.close()
        assert "Finishing the SI run before closing…" in said, said
        assert not window.si.running()
    ''')
