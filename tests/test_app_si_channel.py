"""The Channel page of the Signal integrity group (0.6.x Task 2.3, spec D10), offscreen: Extract lines runs
the estimate, then the extraction (progress, Cancel); the page shows the extraction's verdict and cards, the
Z0 profile, the sections table (the document's own values, as ``si_text`` formats them), the cross-section of
the cut each section was solved with, and a small board map with the channel highlighted, where a pad of the
channel picks the driver. Synthetic examples and boards only."""

import os

import pytest

pytest.importorskip("PySide6")

from test_app_window import run_in_window  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
RELAXED = os.path.join(ROOT, "examples", "si", "si-relaxed.coppernicus.yml")
TIGHT = os.path.join(ROOT, "examples", "si", "si-tight.coppernicus.yml")

# Run Extract lines to its end: the estimate, then the extraction (offscreen, in the child process).
WAIT = '''
        import time as _time
        page = window.si_channel

        def wait_idle(timeout=150.0):
            end = _time.monotonic() + timeout
            while window.si.busy() or page.running():
                app.processEvents()
                _time.sleep(0.02)
                assert _time.monotonic() < end, "the SI run did not end"
            app.processEvents()

        def extract(level):
            window.si.set_level(level)
            window.extract_lines()
            wait_idle()
'''


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    """The app's settings, the extraction cache and the IBIS library in temp folders (the child process
    inherits them): never the user's."""
    monkeypatch.setenv("COPPERNICUS_SETTINGS_DIR", str(tmp_path / "settings"))
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path / "ibis"))


def test_extract_shows_estimate_then_results():
    run_in_window(WAIT + f'''
        window.open_project({RELAXED!r})
        app.processEvents()
        seen = []
        window.si.estimate.connect(lambda ch, est: seen.append(("estimate", ch)))
        window.si.progress.connect(lambda text, pct: seen.append(
            ("progress", text, page.progress_label.text(), page.estimate_label.text())))
        window.si.extraction_changed.connect(lambda name: seen.append(("result", name,
                                                                        page.estimate_label.text())))
        # the level choice: in the SI setup's foot, above the verbs, its value the controller's
        choice = page.level_choice
        assert window.setup_dock.isAncestorOf(choice)
        assert [choice.box.itemText(i) for i in range(choice.box.count())] == [
            "Super quick (indicative, no verdict)", "Quick", "Full", "Target 5 % (rise-time cells)"]
        assert choice.level() == window.si.level() == "quick"            # the first time: Quick
        choice.box.setCurrentIndex(2)
        assert window.si.level() == "full"
        extract("quick")
        assert choice.level() == "quick"
        assert seen and seen[0] == ("estimate", "CLK"), seen[:3]
        results = [x for x in seen if x[0] == "result"]
        assert len(results) == 1 and "distinct cut(s)" in results[0][2], results
        progress = [x for x in seen if x[0] == "progress"]
        assert progress, seen
        for _, text, shown, estimate in progress:                     # the service's line, the estimate kept
            assert shown == text and "distinct cut(s)" in estimate
        r = window.si.result("CLK")
        doc = r.extract_doc
        keys = [(leg["index"], s["index"]) for leg in doc["legs"] for s in leg["segments"]]
        assert page.section_keys() == keys and page.table.rowCount() == len(keys)
        assert page.route_box.count() == len(doc["routes"])
        assert [page.route_box.itemText(i) for i in range(page.route_box.count())] == [
            x["name"] for x in doc["routes"]]
        assert page.profile_figure.axes and page.profile_figure.axes[0].lines
        assert page.verdict.badge.text() == "PASS"
        assert not page.progress_row.isVisible()
        # below the table: the discontinuities and the material ranges, as the document gives them
        details = page.details.toPlainText()
        for leg in doc["legs"]:
            for d in leg["discontinuities"]:
                assert f"{{d['kind']}} {{d['start_mm']:.4g}}..{{d['end_mm']:.4g}} mm" in details
        assert doc["material_ranges"]
        for m in doc["material_ranges"]:
            assert m["text"] in details
        run_doc = page.run_document()
        n = len(run_doc["assumptions"])
        assert n and page.assumptions_button.text() == f"Assumptions ({{n}})"
        assert page.notes.isHidden()
        page.assumptions_button.setChecked(True)
        assert not page.notes.isHidden()
        text = page.notes.toPlainText()
        assert all(a in text for a in run_doc["assumptions"]) and all(w in text for w in run_doc["warnings"])
        # the small map: the channel's sections highlighted, nothing else
        assert set(page.map.highlighted) == set(keys)
        assert page.map.plotter.actors["channel"].GetMapper().GetInput().GetNumberOfLines() == len(keys)
        # the last choice is kept for the next start
        from coppernicus.app import settings as app_settings
        assert app_settings().value("si/level") == "quick"
    ''')


def test_table_values_equal_the_document():
    run_in_window(WAIT + f'''
        from coppernicus import signal_integrity as SI
        window.open_project({RELAXED!r})
        app.processEvents()
        extract("quick")
        doc = window.si.result("CLK").extract_doc
        lines = "\\n".join(SI.si_text(page.run_document()))
        segs = [(leg, s) for leg in doc["legs"] for s in leg["segments"]]
        assert len(segs) == page.table.rowCount()
        col = {{h: i for i, h in enumerate(page.COLUMNS)}}
        for row, (leg, s) in enumerate(segs):
            cell = lambda name: page.table.item(row, col[name]).text()
            z, d, est = s["z_ohm"], s["delay_s_per_m"], s["estimate_pct"]
            # si_text's own line for the section holds the same numbers, formatted the same way
            assert (f"{{s['start_mm']:.4g}}..{{s['end_mm']:.4g}} mm {{s['layer']}} {{s['width_mm']:.3g}} mm: "
                    f"Z {{z:.4g}} Ω, delay {{d * 1e9:.4g}} ps/mm") in lines
            assert cell("Leg").startswith(str(leg["index"]))
            assert cell("Span (mm)") == f"{{s['start_mm']:.4g}}..{{s['end_mm']:.4g}}"
            assert cell("Layer") == s["layer"] and cell("Width (mm)") == f"{{s['width_mm']:.3g}}"
            assert cell("Z0 ± estimate") == f"{{z:.4g}} Ω ± {{est:.3g}} %"
            assert cell("Delay (ps/mm)") == f"{{d * 1e9:.4g}}"
            assert cell("εeff") == f"{{s['eps_eff']:.4g}}"
            assert cell("Estimate (%)") == f"{{est:.3g}}"
            assert s["verdict_reason"] in cell("Verdict")
            assert "quick" in cell("Flags").split("; ")
            assert page.table.item(row, 0).toolTip() == s["error_text"]
    ''')


def test_super_quick_disclaimer_and_no_pass():
    run_in_window(WAIT + f'''
        from coppernicus import signal_integrity as SI
        from coppernicus.app.verdict import BADGE_ROLE
        window.open_project({RELAXED!r})
        app.processEvents()
        extract("super_quick")
        doc = window.si.result("CLK").extract_doc
        assert SI.disclaimer_lines(page.run_document()) == [SI.SUPER_QUICK_DISCLAIMER]
        assert not page.disclaimer.isHidden() and page.disclaimer.text() == SI.SUPER_QUICK_DISCLAIMER
        assert page.disclaimer.property("role") == "warning"       # the theme's warning style
        assert page.verdict.badge.text() == "not judged"
        assert all(c.state not in ("fail", "pass") for c in page.verdict.shown_cards())
        assert not any("PASS" in c.value or "FAIL" in c.value for c in page.verdict.shown_cards())
        col = page.COLUMNS.index("Verdict")
        for row in range(page.table.rowCount()):
            item = page.table.item(row, col)
            assert "PASS" not in item.text() and "FAIL" not in item.text()
            assert (item.data(BADGE_ROLE) or ("nj",))[0] == "nj"
            assert "super quick" in page.table.item(row, page.COLUMNS.index("Flags")).text()
        window.refresh_badges()
        assert window.navigator.badge_of(window.si_channel)[1] == "not judged"
        # a quick run of the same channel: the disclaimer goes, the verdict comes back
        extract("quick")
        assert page.disclaimer.isHidden() and page.verdict.badge.text() == "PASS"
    ''')


def test_cross_section_drawn_for_selected_row():
    run_in_window(WAIT + f'''
        window.open_project({RELAXED!r})
        app.processEvents()
        extract("quick")
        r = window.si.result("CLK")
        keys = page.section_keys()
        assert page.selected_section() is None
        for row, key in enumerate(keys):
            page.table.selectRow(row)
            app.processEvents()
            assert page.selected_section() == key
            cut = r.held.cuts["CLK"][key]
            ax = page.cut_figure.axes[0]
            assert len(ax.patches) == len(cut["copper"]) + len(cut["dielectrics"])
            assert "cross-section" in ax.get_title()
            assert page.map.selected == key
            assert "selected" in page.map.plotter.actors
        assert not page.cut_note.text().startswith("not extracted")
    ''')


def test_failed_cut_section_is_not_judged_with_reason(tmp_path):
    """Task 1.2's failed cut: a panic of the rust mesher on one cut leaves its section not extracted; the
    page shows it not judged with the reason, and its cross-section view says why instead of a drawing."""
    from coppernicus.engine import meshing
    if "rust" not in meshing.available():
        pytest.skip("the rust mesher (coppermesh) is not built")
    from coppernicus.engine import synthetic as syn
    from coppernicus.project import Project
    board = tmp_path / "board.kipi.json"
    syn.save_snapshot(syn.layer_change_board(), board)
    ch = {"name": "CLK", "reference_nets": [{"net": "GND", "confirmed": True}],
          "driver": {"pin": "U1.1", "confirmed": True}, "receivers": [{"pin": "U2.1", "confirmed": True}],
          "limits": {"z0_min_ohm": 45.0, "z0_max_ohm": 55.0}}
    path = tmp_path / "p.coppernicus.yml"
    Project.from_dict({"board": board.name, "si": {"channels": [ch]}}, path).save(path)
    run_in_window(WAIT + f'''
        import os, sys, types
        from coppernicus.service import si as si_service
        from coppernicus.engine.si import extract as X
        si_service.default_workers = lambda: (1, "one process (test)")     # the stand-in is this process's
        window.open_project({str(path)!r})
        app.processEvents()
        extract("quick")
        r = window.si.result("CLK")
        assert r.extract_doc["verdict"] == "pass", r.extract_doc["verdict"]
        keys = page.section_keys()
        assert len(keys) > 2
        victim = r.held.cuts["CLK"][keys[2]]["key"]

        class PanicException(BaseException):
            pass
        PanicException.__module__ = "pyo3_runtime"
        import coppermesh
        real, current = coppermesh, {{"key": None}}
        build = X.cut_cross_section

        def tracked(cut, *a, **k):
            current["key"] = cut.key
            return build(cut, *a, **k)
        X.cut_cross_section = tracked

        class Mesher:
            def __init__(self, *a):
                self.core = real.Mesher(*a)

            def refine(self, *a, **k):
                if current["key"] == victim:
                    raise PanicException("boom")
                return self.core.refine(*a, **k)

            def __getattr__(self, name):
                return getattr(self.core, name)
        stand = types.ModuleType("coppermesh")
        stand.Mesher = Mesher
        sys.modules["coppermesh"] = stand
        os.environ["COPPERNICUS_CACHE_DIR"] = {str(tmp_path / "fresh")!r}
        extract("quick")
        doc = window.si.result("CLK").extract_doc
        bad = [(leg["index"], s["index"]) for leg in doc["legs"] for s in leg["segments"]
               if s["z_ohm"] is None]
        assert bad, doc
        assert page.verdict.badge.text() == "not judged"
        col = {{h: i for i, h in enumerate(page.COLUMNS)}}
        for key in bad:
            row = page.section_keys().index(key)
            verdict = page.table.item(row, col["Verdict"]).text()
            flags = page.table.item(row, col["Flags"]).text()
            assert verdict.startswith("not judged") and "not extracted: the rust mesher stopped" in verdict
            assert "not extracted: the rust mesher stopped" in flags
            page.table.selectRow(row)
            app.processEvents()
            assert page.cut_note.text().startswith("not extracted: the rust mesher stopped")
            assert not page.cut_figure.axes or not page.cut_figure.axes[0].patches
    ''')


def test_cancel_keeps_previous_result(tmp_path):
    run_in_window(WAIT + f'''
        import os
        window.open_project({RELAXED!r})
        app.processEvents()
        extract("quick")
        before = window.si.result("CLK").extract_doc
        rows = page.section_keys()
        heard = []
        window.si.extraction_changed.connect(heard.append)
        # Cancel while the estimate runs: no extraction starts
        os.environ["COPPERNICUS_CACHE_DIR"] = {str(tmp_path / "cold1")!r}
        window.si.set_level("full")
        heard.clear()
        window.extract_lines()
        page.cancel()
        wait_idle()
        assert window.si.result("CLK").extract_doc is before
        assert [h for h in heard if h == "CLK" and window.si.result("CLK").extract_doc is not before] == []
        assert "Cancelled" in page.progress_label.text() and not page.progress_row.isHidden()
        assert page.section_keys() == rows
        # Cancel on the extraction's first progress line, from a cold cache: stopped, the result as it was
        os.environ["COPPERNICUS_CACHE_DIR"] = {str(tmp_path / "cold2")!r}
        lines = []

        def first(text, pct):
            lines.append(text)
            if len(lines) == 1:
                page.cancel()
        window.si.progress.connect(first)
        window.extract_lines()
        wait_idle()
        assert lines, "no progress line"
        assert window.si.result("CLK").extract_doc is before
        assert "Cancelled" in page.progress_label.text()
        assert page.section_keys() == rows
        assert window.si.result("CLK").stale            # the level now differs from the result's
    ''')


def test_tight_z0_shows_fail_badge():
    run_in_window(WAIT + f'''
        window.open_project({TIGHT!r})
        app.processEvents()
        extract("quick")
        assert window.si.result("CLK").extract_doc["verdict"] == "fail"
        assert page.verdict.badge.text() == "FAIL"
        cards = {{c.key: c for c in page.verdict.shown_cards()}}
        assert cards["Worst section"].state == "fail"
        col = page.COLUMNS.index("Verdict")
        assert any(page.table.item(r, col).text().startswith("FAIL") for r in range(page.table.rowCount()))
    ''')


@pytest.mark.parametrize("project", [RELAXED, TIGHT], ids=["relaxed", "tight"])
def test_badge_equals_the_cli_verdict(project, tmp_path):
    """Acceptance: at each level the page's badge is the CLI's ``si extract --json`` verdict (super quick:
    not judged)."""
    run_in_window(WAIT + f'''
        import contextlib, io, json
        from coppernicus import cli
        from coppernicus.app.verdict import BADGE_WORDS
        window.open_project({project!r})
        app.processEvents()
        flags = {{"super_quick": ["--super-quick"], "quick": ["--quick"], "full": []}}
        for level, extra in flags.items():
            extract(level)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                out_dir = {str(tmp_path)!r} + "/" + level
                cli.main(["si", "extract", {project!r}, "--json", "--out", out_dir] + extra)
            verdict = json.loads(out.getvalue())["channels"][0]["verdict"]
            assert page.verdict.badge.text() == BADGE_WORDS[verdict], (level, verdict)
    ''')


def test_driver_pick_on_the_map():
    run_in_window(WAIT + f'''
        window.open_project({RELAXED!r})
        app.processEvents()
        extract("quick")
        board = window.board
        nets = set(window.si.result("CLK").extract_doc["nets"])
        got, heard = [], []
        page.driver_picked.connect(heard.append)
        window.si_panel.set_driver = got.append                 # the setup panel's hook (Task 2.2)
        page.pick_button.setChecked(True)
        assert page.map.click_mode == "pick"
        u1 = board.pad_at(0.0, 0.0)
        assert u1 is not None and u1.net in nets
        msg = page.pick_driver_at(*u1.position)
        assert got == [f"{{u1.ref}}.{{u1.pin}}"] and heard == got, (msg, got, heard)
        assert not page.pick_button.isChecked() and page.map.click_mode is None
        # a pad of another net is refused, as "Pick on board" does
        other = next(n for n in board.nets() if n not in nets and board.parts_on_net(n))
        part = board.parts_on_net(other)[0]
        pad = board.pads(other, part.ref)[0]
        page.pick_button.setChecked(True)
        msg = page.pick_driver_at(*pad.position)
        assert "not on" in msg and got == [f"{{u1.ref}}.{{u1.pin}}"], msg
        assert page.pick_driver_at(-500.0, -500.0).startswith("No pad at")
        # without the setup panel's hook: the signal alone
        del window.si_panel.set_driver
        page.pick_button.setChecked(True)
        page.pick_driver_at(*u1.position)
        assert heard == [f"{{u1.ref}}.{{u1.pin}}"] * 2 and len(got) == 1
    ''')


def test_stale_map_after_another_board_and_export(tmp_path):
    """While the same board is open a stale result's channel stays drawn, dashed and dimmed (an edit); after
    another board is opened it is not drawn (it may be another board's)."""
    run_in_window(WAIT + f'''
        import filecmp
        from pathlib import Path
        from coppernicus.app.si_channel import MAP_BOARD_STALE, MAP_STALE
        window.open_project({RELAXED!r})
        app.processEvents()
        extract("quick")
        r = window.si.result("CLK")
        # Export: the run's own files, copied as they are
        out = Path({str(tmp_path / "export")!r})
        out.mkdir()
        copied = page.export_files(out)
        names = sorted(p.name for p in copied)
        assert any(n.endswith("_si_summary.json") for n in names), names
        assert any(n.endswith("_si.csv") for n in names) and any(n.endswith("_si_z0.png") for n in names)
        for p in copied:
            src = next(f for f in r.files if f.name == p.name)
            assert filecmp.cmp(src, p, shallow=False)
        assert page.map.highlighted
        keys = set(page.map.highlighted)
        lines = lambda: page.map.plotter.actors["channel"].GetMapper().GetInput().GetNumberOfLines()
        assert lines() == len(keys) and not page.map.stale and page.map_stale.isHidden()
        # an edit on the same board: stale, the channel still drawn, dashed and dimmed
        limits = window.project.si.channels[0].limits
        limits.z0_max_ohm = (limits.z0_max_ohm or 55.0) + 7.0
        window.si_panel.setup_changed.emit()
        app.processEvents()
        assert window.si.result("CLK").stale and not window.si.board_stale("CLK")
        assert set(page.map.highlighted) == keys and page.map.stale and lines() > len(keys)
        actor = page.map.plotter.actors["channel"]
        assert actor.GetProperty().GetOpacity() < 1.0
        assert not page.map_stale.isHidden() and page.map_stale.text() == MAP_STALE
        # another board (the same project reopened): the result is stale, its walks are not drawn
        window.open_project({RELAXED!r})
        app.processEvents()
        page.show_channel("CLK")
        assert window.si.result("CLK").stale and window.si.board_stale("CLK")
        assert page.map.highlighted == {{}} and "channel" not in page.map.plotter.actors
        assert not page.map_stale.isHidden() and page.map_stale.text() == MAP_BOARD_STALE
        assert page.verdict.badge.property("stale") == "true"
    ''')


def test_page_after_a_solve():
    """After Solve SI the page shows the solve's own extraction (the driver's edge time; no material ranges,
    no CSV of its own): its run document is the solve's summary, and Export copies that summary and the Z0
    PNG. Before any result and with the page never shown, no map view is made."""
    run_in_window(WAIT + f'''
        from coppernicus import signal_integrity as SI
        window.open_project({RELAXED!r})
        app.processEvents()
        assert page.map is None                          # no VTK view for a page never shown, no result
        window.si.set_level("super_quick")
        window.si.solve(None)
        wait_idle()
        r = window.si.result("CLK")
        assert r.solve_doc is not None and r.extract_doc is r.solve_doc["extraction"]
        doc = r.extract_doc
        keys = [(leg["index"], s["index"]) for leg in doc["legs"] for s in leg["segments"]]
        assert page.section_keys() == keys and keys
        run_doc = page.run_document()
        assert run_doc and run_doc["summary_file"].endswith("_si_solve.json")
        assert not page.disclaimer.isHidden() and page.disclaimer.text() == SI.SUPER_QUICK_DISCLAIMER
        assert page.verdict.badge.text() == "not judged"
        assert "Material ranges:" not in page.details.toPlainText()
        assert page.assumptions_button.text() == f"Assumptions ({{len(run_doc['assumptions'])}})"
        assert set(page.map.highlighted) == set(keys)
        import tempfile
        from pathlib import Path
        names = sorted(p.name for p in page.export_files(Path(tempfile.mkdtemp())))
        assert any(n.endswith("_si_solve.json") for n in names), names
        assert any(n.endswith("_si_z0.png") for n in names) and not any(n.endswith(".csv") for n in names)
    ''')


def test_clip_walk_follows_arcs_and_joins_sections():
    """The map's geometry (no Qt): a quarter-circle arc step clipped to its first half ends at its mid
    point and is a quarter of the circumference long; two sections that meet on the board meet in the
    clipped polylines too; vias (no length) are skipped."""
    import math

    import numpy as np

    from coppernicus.app.si_map import clip_walk, section_polylines
    r = 2.0
    quarter = math.pi * r / 2
    mid = (r * math.cos(math.pi / 4), r * math.sin(math.pi / 4))
    walk = [{"kind": "track", "start_xy_mm": [-3.0, 0.0], "end_xy_mm": [r, 0.0], "from_mm": 0.0,
             "to_mm": 3.0 + r},
            {"kind": "via", "start_xy_mm": [r, 0.0], "end_xy_mm": [r, 0.0], "from_mm": 3.0 + r,
             "to_mm": 3.0 + r},
            {"kind": "arc", "start_xy_mm": [r, 0.0], "mid_xy_mm": list(mid), "end_xy_mm": [0.0, r],
             "from_mm": 3.0 + r, "to_mm": 3.0 + r + quarter}]
    a = 3.0 + r
    half = clip_walk(walk, a, a + quarter / 2)
    assert np.allclose(half[-1], mid, atol=1e-9)
    length = float(np.sum(np.hypot(*np.diff(half, axis=0).T)))
    assert abs(length - quarter / 2) < 0.01 * quarter
    assert np.allclose(np.hypot(half[:, 0], half[:, 1]), r)       # on the circle, not the chord
    legs = [{"index": 0, "segments": [{"index": 0, "start_mm": 1.0, "end_mm": a + 0.5},
                                      {"index": 1, "start_mm": a + 0.5, "end_mm": a + quarter}]}]
    lines = section_polylines({0: walk}, legs)
    assert set(lines) == {(0, 0), (0, 1)}
    assert np.allclose(lines[(0, 0)][0], [-2.0, 0.0]) and np.allclose(lines[(0, 0)][-1], lines[(0, 1)][0])
    assert np.allclose(lines[(0, 1)][-1], [0.0, r])


def test_driver_pick_checks_the_new_channels_nets():
    """With a new channel (not in the project yet) shown in the SI setup, a map pick sets its driver: a pad
    of the project channel's net is refused, a pad of the new channel's net is taken. With no channel at
    all nothing is accepted (an unconnected pad's empty net never matches)."""
    run_in_window(WAIT + f'''
        import dataclasses
        window.open_project({RELAXED!r})
        app.processEvents()
        board, panel = window.board, window.si_panel
        assert not window.project.si.channels[0].nets               # the project channel's net: its name
        clk = board.pads("CLK", board.parts_on_net("CLK")[0].ref)[0]
        other = next(n for n in board.nets() if n not in ("CLK", "CLK_DRV", "GND") and board.parts_on_net(n))
        part = board.parts_on_net(other)[0]
        pad = board.pads(other, part.ref)[0]
        got = []
        panel.set_driver = got.append
        panel._draft = dataclasses.replace(window.project.si.channels[0], name="NEW", nets=[other])
        panel._proposal = {{"start": other, "nets": [other]}}
        assert panel.draft_nets() == [other]
        page.pick_button.setChecked(True)
        msg = page.pick_driver_at(*clk.position)
        assert "not on" in msg and other in msg and got == [], msg
        hit = board.pad_at(*pad.position)
        assert hit is not None and hit.net == other, hit
        msg = page.pick_driver_at(*pad.position)
        assert got == [f"{{hit.ref}}.{{hit.pin}}"], (msg, got)
        # no channel and no new one: nothing to pick from
        panel._draft, panel._proposal = None, None
        window.project.si.channels.clear()
        page._name, page._doc = "", None
        page.pick_button.setChecked(True)
        msg = page.pick_driver_at(*clk.position)
        assert msg.startswith("Choose the channel's net first") and len(got) == 1, msg
    ''')


def test_nothing_on_the_si_pages_is_cut_or_covered():
    """At the smallest window and a large one: every card line in full, the Z0 column in view (the
    columns still the user's to resize), and no legend over a plot's data or label over a label."""
    run_in_window(WAIT + f'''
        window.open_project({RELAXED!r})
        window.show()
        app.processEvents()

        def settle():
            for _ in range(20):
                app.processEvents()

        def cut_labels(header):
            found = []
            for card in header.cards:
                for label in (card.key, card.value, card.detail):
                    if card.isHidden() or label.isHidden():
                        continue
                    hint = label.sizeHint()
                    need = label.heightForWidth(label.width()) if label.wordWrap() else hint.height()
                    if label.height() < need or (not label.wordWrap() and label.width() < hint.width()):
                        found.append((label.text(), label.width(), label.height(), need))
            return found

        def covered(figure):
            figure.canvas.draw()
            renderer = figure.canvas.get_renderer()
            ax = figure.axes[0]
            plot = ax.get_window_extent(renderer)
            legends = figure.legends + ([ax.get_legend()] if ax.get_legend() else [])
            assert legends, "no legend"
            found = [("legend", "plot") for l in legends if l.get_window_extent(renderer).overlaps(plot)]
            texts = [(t.get_text(), t.get_window_extent(renderer)) for t in ax.texts]
            found += [(a, b) for i, (a, box) in enumerate(texts) for b, other in texts[i + 1:]
                      if box.overlaps(other)]
            return found

        extract("quick")
        page = window.si_channel
        page.table.selectRow(0)
        head = page.table.horizontalHeader()
        col = page.COLUMNS.index("Z0 ± estimate")
        for size in ((1280, 800), (1600, 1000)):
            window.resize(*size)
            settle()
            assert not cut_labels(page.verdict), (size, cut_labels(page.verdict))
            left = head.sectionViewportPosition(col)
            assert 0 <= left and left + head.sectionSize(col) <= page.table.viewport().width(), (
                size, left, head.sectionSize(col), page.table.viewport().width())
            assert head.sectionSize(col) >= page.table.sizeHintForColumn(col), "the Z0 text is cut"
            assert head.sectionResizeMode(col) == head.ResizeMode.Interactive
            assert not covered(page.profile_figure), (size, covered(page.profile_figure))
            assert not covered(page.cut_figure), (size, covered(page.cut_figure))
        window.solve_si()
        wait_idle()
        for size in ((1280, 800), (1600, 1000)):
            window.resize(*size)
            settle()
            waves = window.si_waves.verdict
            assert waves.shown_cards() and not cut_labels(waves), (size, cut_labels(waves))
    ''')
