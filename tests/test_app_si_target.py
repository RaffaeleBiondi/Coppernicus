"""The accuracy target in the app (0.6.x Task 3.2's ``--target 5``), offscreen: the level box's "Target 5 %
(rise-time cells)" passes the target to the service as the command line does; every other level runs as
chosen even when the project sets ``si.options.target_pct`` (which the service takes for a run that asks no
level); a project with the key preselects the target when it opens; the level is in each result's
fingerprint; the Channel page shows the cells (span, Z0 ± stated error, calibration, verdict and reason), the
mode line, the channel's target line or its fallback, and the map marks the selected cell. The page's
verdicts and numbers are the CLI's (``si extract --target 5 --json``, ``si solve --target 5 --json``).
Synthetic examples; settings, cache and IBIS library in temp folders."""

import json
import os

import pytest
import yaml
from cli_run import run_py

pytest.importorskip("PySide6")

from test_app_si_channel import WAIT  # noqa: E402
from test_app_si_numbers import differences, normal  # noqa: E402
from test_app_window import run_in_window  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
EXAMPLES = os.path.join(ROOT, "examples", "si")
RELAXED = os.path.join(EXAMPLES, "si-relaxed.coppernicus.yml")
IBS = os.path.join(EXAMPLES, "synthetic_io33.ibs")


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("COPPERNICUS_SETTINGS_DIR", str(tmp_path / "settings"))
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path / "ibis"))


def _keyed(tmp_path, source=RELAXED, name="keyed") -> str:
    """A copy of an example project that sets ``si.options.target_pct: 5`` (its board by absolute path)."""
    data = yaml.safe_load(open(source, encoding="utf-8"))
    data["board"] = os.path.abspath(os.path.join(os.path.dirname(source), data["board"]))
    data["si"].setdefault("options", {})["target_pct"] = 5
    path = tmp_path / f"{name}.coppernicus.yml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return str(path)


def _cli(verb, project, out, *flags):
    run = run_py(["-m", "coppernicus", "si", verb, project, "--json", "--out", str(out), *flags], timeout=900)
    assert run.returncode in (0, 1, 3), run.stderr[-2000:]    # 1: a limit failed, 3: an item not judged
    return json.loads(run.stdout)


def test_each_level_is_passed_as_chosen_and_the_level_marks_stale():
    """The "target" level passes target_pct 5 (not quick, not super quick), the others none; a target result
    is current right after its run, stale at another level and current again back at the target."""
    run_in_window(f'''
        from coppernicus.app import si_worker
        from coppernicus.app.si_level import LEVEL_TEXT
        si_worker.SiWorker.start = lambda self, *a: None      # the runs are driven by hand below
        window.open_project({RELAXED!r})
        si, choice = window.si, window.si_channel.level_choice
        assert [choice.box.itemText(i) for i in range(choice.box.count())] == [
            "Super quick (indicative, no verdict)", "Quick", "Full", "Target 5 % (rise-time cells)"]
        assert LEVEL_TEXT["target"] in [choice.box.itemText(i) for i in range(choice.box.count())]
        want = {{"super_quick": (False, True, None), "quick": (True, False, None),
                "full": (False, False, 0), "target": (False, False, 5.0)}}
        for level, (quick, super_quick, target) in want.items():
            for verb in ("extract_estimate", "extract", "solve", "sweep"):
                worker = (si.sweep("CLK", level=level) if verb == "sweep" else getattr(si, verb)(None, level))
                kw = worker.kwargs
                assert (kw["quick"], kw["super_quick"], kw["target_pct"]) == (quick, super_quick, target), \\
                    (level, verb, kw)
                worker.cancelled.emit()
                assert not si.busy()
        choice.box.setCurrentIndex(choice.box.findData("target"))
        assert si.level() == "target"
        si.extract(["CLK"])
        si.worker.succeeded.emit({{"kind": "x", "verdict": "pass",
                                  "channels": [{{"name": "CLK", "verdict": "pass"}}]}})
        r = si.result("CLK")
        assert r.level == "target" and not r.stale                 # current right after its run
        for other in ("full", "quick", "super_quick"):
            si.set_level(other)
            assert si.result("CLK").stale, other                   # another level: not this result's
        si.set_level("target")
        assert not si.result("CLK").stale
    ''')


def test_full_with_the_project_key_runs_full_and_the_key_preselects_the_target(tmp_path):
    """The bug of the target build: with ``si.options.target_pct`` in the project, a run that asks no level
    runs the target, so the app's Full ran it. Every level is explicit now: Full asks for the full level as
    ``--full`` does (target_pct 0; the run copy keeps the key, as the user's project) and its result is
    current; the project preselects the target when it opens (the tooltip says why), not kept in the app's
    settings; a reload keeps the level chosen; another project goes back to the level kept."""
    keyed = _keyed(tmp_path)
    run_in_window(f'''
        from coppernicus.app import si_worker
        from coppernicus.app import settings as app_settings
        si_worker.SiWorker.start = lambda self, *a: None
        si, choice = window.si, window.si_channel.level_choice
        assert si.level() == "quick" and app_settings().value("si/level") is None
        window.open_project({keyed!r})
        assert si.level() == "target" and choice.level() == "target"            # preselected
        assert "si.options.target_pct: 5" in choice.box.toolTip()
        assert app_settings().value("si/level") is None                         # not kept
        choice.box.setCurrentIndex(choice.box.findData("full"))
        assert si.level() == "full" and app_settings().value("si/level") == "full"
        for verb in ("extract_estimate", "extract"):
            worker = getattr(si, verb)(["CLK"])
            run = worker.kwargs["project"]
            assert run.si.options.target_pct == 5 and worker.kwargs["target_pct"] == 0, verb   # --full
            assert window.project.si.options.target_pct == 5                    # the user's project keeps it
            if verb == "extract":
                worker.succeeded.emit({{"kind": "x", "verdict": "pass",
                                       "channels": [{{"name": "CLK", "verdict": "pass"}}]}})
            else:
                worker.cancelled.emit()
        r = si.result("CLK")
        assert r.level == "full" and not r.stale                                # current: not the target's
        window.reload_board()
        assert si.level() == "full"                                             # a reload keeps the choice
        window.open_project({RELAXED!r})
        assert si.level() == "full" and "target_pct" not in choice.box.toolTip()
        window.open_project({keyed!r})
        assert si.level() == "target"                                           # preselected again
        window.open_project({RELAXED!r})
        assert si.level() == "full"                                             # back to the level kept
    ''')


def test_full_with_the_project_key_equals_the_cli_full(tmp_path):
    """The same, run for real: the app's Full on a project with the key gives the CLI's ``si extract --full``
    of the same project (mode "full", no cell), current; the app's Target gives the CLI's ``si extract`` of
    the keyed project (no flag: the key's target)."""
    keyed = _keyed(tmp_path)
    full = _cli("extract", keyed, tmp_path / "cli-full", "--full")
    target = _cli("extract", keyed, tmp_path / "cli-keyed")
    assert target["extraction_mode"]["mode"] == "target" and full["extraction_mode"]["mode"] == "full"
    out = tmp_path / "app.json"
    run_in_window(WAIT + f'''
        import json
        window.open_project({keyed!r})
        assert window.si.level() == "target"
        got = {{}}
        for level in ("full", "target"):
            extract(level)
            r = window.si.result("CLK")
            assert r.level == level and not r.stale, level
            got[level] = {{"entry": r.extract_doc, "mode": page.run_document()["extraction_mode"]["mode"],
                          "target_shown": not page.target_label.isHidden()}}
        json.dump(got, open({str(out)!r}, "w"), default=str)
    ''')
    app = json.loads(out.read_text())
    assert app["full"]["mode"] == "full" and not app["full"]["target_shown"]
    assert all(s.get("cell") is None for leg in app["full"]["entry"]["legs"] for s in leg["segments"])
    assert app["target"]["mode"] == "target" and app["target"]["target_shown"]
    for level, cli in (("full", full), ("target", target)):
        diff = differences(normal(app[level]["entry"], tmp_path), normal(cli["channels"][0], tmp_path))
        assert not diff, f"{level}: " + "; ".join(sorted(diff)[:12])


@pytest.mark.parametrize("project", ["si-relaxed", "si-tight", "si-ibis"])
def test_channel_and_waveforms_pages_at_the_target_equal_the_cli(project, tmp_path):
    """Acceptance: at the target the Channel page's badge is the CLI's ``si extract --target 5`` verdict, each
    row is a cell of the CLI's document (span, Z0 ± stated error, verdict and reason, calibration), the mode
    line and the channel's target line are shown, the profile shades the cells' stated errors and the map
    marks the cell selected; after Solve SI the Waveforms page's badge is ``si solve --target 5``'s and its
    summary gives the target line. Each result is current right after its run."""
    if project == "si-ibis":
        from coppernicus.service import ibis
        ibis.import_ibis(IBS)                       # the temporary library (the fixture's)
    path = os.path.join(EXAMPLES, f"{project}.coppernicus.yml")
    cli_x = _cli("extract", path, tmp_path / "cli-extract", "--target", "5")
    cli_s = _cli("solve", path, tmp_path / "cli-solve", "--target", "5")
    assert cli_x["extraction_mode"]["mode"] == "target"
    docs = tmp_path / "cli.json"
    docs.write_text(json.dumps({"extract": cli_x, "solve": cli_s}), encoding="utf-8")
    run_in_window(WAIT + f'''
        import json
        from coppernicus import signal_integrity as SI
        from coppernicus.app.si_channel import cell_text, sections, z_cell, VERDICT_TEXT
        from coppernicus.app.verdict import BADGE_WORDS
        cli = json.load(open({str(docs)!r}, encoding="utf-8"))
        window.open_project({path!r})
        app.processEvents()
        window.si_channel.show()                    # the map is made when the page shows
        extract("target")
        ch = cli["extract"]["channels"][0]
        name = ch["name"]
        r = window.si.result(name)
        assert r.level == "target" and not r.stale
        assert page.verdict.badge.text() == BADGE_WORDS[ch["verdict"]], page.verdict.badge.text()
        col = {{h: i for i, h in enumerate(page.COLUMNS)}}
        headers = [page.table.horizontalHeaderItem(i).text() for i in range(len(page.COLUMNS))]
        assert "Z0 ± stated error" in headers and "Stated error (%)" in headers
        assert not page.table.isColumnHidden(col["Cell"])
        secs = sections(ch)
        assert page.section_keys() == [(leg["index"], s["index"]) for leg, s in secs]
        for row, (leg, s) in enumerate(secs):
            cell = lambda h: page.table.item(row, col[h]).text()
            assert s["cell"] is not None and cell("Cell") == cell_text(s)
            assert s["cell"]["calibration"] in cell("Cell")
            assert cell("Span (mm)") == f"{{s['start_mm']:.4g}}..{{s['end_mm']:.4g}}"
            assert cell("Z0 ± estimate") == z_cell(s)                   # Z0 ± the cell's stated error
            assert cell("Verdict") == f"{{VERDICT_TEXT[s['verdict']]}}: {{s['verdict_reason']}}"
            assert page.table.item(row, 0).toolTip() == s["error_text"]
        text = page.target_label.text()
        assert not page.target_label.isHidden() and cli["extract"]["extraction_mode"]["text"] in text
        assert SI.target_lines(ch, indent="")[0] in text
        cards = {{c.key: c for c in page.verdict.shown_cards()}}
        within = sum(1 for _, s in secs if s["within_target"])
        assert cards["Accuracy"].value == f"{{within}} of {{len(secs)}} cells within the target"
        assert cards["Accuracy"].detail == SI.mode_lines(cli["extract"])[0]
        reliable = [s for _, s in secs if s.get("estimate_reliable") and s.get("estimate_pct") is not None]
        assert page.cell_bands and len(page.cell_bands) <= len(reliable)
        for row, key in enumerate(page.section_keys()):                   # the map marks the cell selected
            page.table.selectRow(row)
            app.processEvents()
            assert page.map.selected == key, (row, key, page.map.selected)
        window.solve_si()
        wait_idle()
        sv = cli["solve"]["channels"][0]
        r = window.si.result(name)
        assert r.level == "target" and not r.stale
        waves = window.si_waves
        waves.show_channel(name)
        assert waves.verdict.badge.text() == BADGE_WORDS[sv["verdict"]], waves.verdict.badge.text()
        assert SI.target_lines(sv["extraction"], indent="")[0] in waves.summary.text().replace("&#x27;", "'")
        assert page.verdict.badge.text() == BADGE_WORDS[sv["extraction"]["verdict"]]
    ''')


def test_a_channel_without_an_edge_says_the_target_fell_back(tmp_path):
    """D3 in the app: a channel with no edge time runs the quick level at the target and says so; the page
    shows the fallback note (as a warning), and its sections are no cells."""
    run_in_window(WAIT + f'''
        from coppernicus.service import si as service
        service.channel_edge_s = lambda *a, **k: (None, "no edge here")
        window.open_project({RELAXED!r})
        app.processEvents()
        extract("target")
        r = window.si.result("CLK")
        doc, run_doc = r.extract_doc, page.run_document()
        assert run_doc["extraction_mode"]["mode"] == "target" and doc["target"]["fallback"]
        assert not r.stale
        assert not page.target_label.isHidden() and doc["target"]["fallback"] in page.target_label.text()
        assert page.target_label.property("role") == "warning"
        assert page.table.isColumnHidden(page.COLUMNS.index("Cell")) and not page.cell_bands
        page.assumptions_button.setChecked(True)
        assert doc["target"]["fallback"] in page.notes.toPlainText()
    ''')


def test_a_missing_ibis_file_stops_the_target_run_with_the_ways_out(tmp_path, tmp_path_factory, monkeypatch):
    """Extract lines at the target, the driver's model file not in the library: nothing is extracted, the page
    names the file, the import command and the level Quick; no quick result stands in for it."""
    from test_si_target import _missing_ibis_project
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path_factory.mktemp("ibis") / "library"))
    project = _missing_ibis_project(tmp_path)
    run_in_window(WAIT + f'''
        window.open_project({str(project)!r})
        app.processEvents()
        extract("target")
        text = page.summary.text()
        for words in ("nothing was extracted", "x.ibs", "coppernicus si ibis import x.ibs", "level Quick"):
            assert words in text, text
        assert window.si.result("IO") is None or window.si.result("IO").extract_doc is None
        assert not page.running() and page.progress_row.isHidden()
    ''')
