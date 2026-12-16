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
