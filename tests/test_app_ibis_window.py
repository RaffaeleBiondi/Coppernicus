"""The IBIS library window (0.6.x Task 2.2, spec D12, D15), offscreen: the folder and where it comes from,
the files with their intact flag, an import (a refused file with its message, nothing written), and
inspect's keyword table, each keyword used or ignored with its reason. The window shows nothing of a
file beyond what inspect returns. Synthetic files only; settings and library in temporary folders."""

import os

import pytest

pytest.importorskip("PySide6")

from test_app_window import run_in_window  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
IBS = os.path.join(ROOT, "examples", "si", "synthetic_io33.ibs")


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("COPPERNICUS_SETTINGS_DIR", str(tmp_path / "settings"))
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path / "ibis"))


def test_ibis_window_lists_imports_and_inspects(tmp_path):
    bad = tmp_path / "broken.ibs"
    bad.write_text("not an ibis file\n", encoding="utf-8")
    run_in_window(f'''
        from coppernicus.app.ibis_window import IbisWindow
        from coppernicus.service.ibis import ibis_inspect
        heard = []
        win = IbisWindow(window)
        win.library_changed.connect(lambda: heard.append(1))
        assert win.folder_label.text() == {str(tmp_path / "ibis")!r}
        assert "environment" in win.source_label.text()
        assert win.files.rowCount() == 0
        # a refused file: its message, nothing written
        assert win.import_file({str(bad)!r}) is None
        assert "broken.ibs" in win.message.text() and win.files.rowCount() == 0 and not heard
        # the synthetic file and the .pkg it names
        doc = win.import_file({IBS!r})
        assert doc is not None and heard
        names = [win.files.item(r, 0).text() for r in range(win.files.rowCount())]
        assert names == ["synthetic_io33.ibs", "synthetic_io33.pkg"], names
        col = win.COLUMNS.index("Intact")
        assert [win.files.item(r, col).text() for r in range(win.files.rowCount())] == ["yes", "yes"]
        assert "imported" in win.message.text()
        # inspect: inspect's keyword table, as the service gives it
        win.files.selectRow(0)
        win.inspect_selected()
        expected = ibis_inspect("synthetic_io33.ibs", library_only=True)
        rows = [tuple(win.keywords.item(r, c).text() for c in (0, 2, 3))
                for r in range(win.keywords.rowCount())]
        want = ([(k["keyword"], "used", k["reason"]) for k in expected["keywords_used"]]
                + [(k["keyword"], "ignored: " + k["category"], k["reason"])
                   for k in expected["keywords_ignored"]])
        assert rows == want, (rows, want)
        # a changed copy: not intact
        import pathlib
        stored = next(pathlib.Path({str(tmp_path / "ibis")!r}).glob("*/synthetic_io33.ibs"))
        stored.write_bytes(stored.read_bytes() + b"\\n")
        win.refresh()
        assert win.files.item(0, col).text() == "no: changed since it was imported"
        # the folder changes only through the setting (the environment wins here, and says so)
        win.set_folder({str(tmp_path / "other")!r})
        assert win.folder_label.text() == {str(tmp_path / "ibis")!r}
        assert "COPPERNICUS_IBIS_LIBRARY" in win.message.text()
    ''')


# ---------------------------------------------------------------------- a run stopped by a missing file

def _project(tmp_path):
    """A project whose driver names the synthetic .ibs, which is not in the library (empty)."""
    import hashlib

    from test_si_target import _missing_ibis_project
    folder = tmp_path / "project"
    folder.mkdir()
    with open(IBS, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    return str(_missing_ibis_project(folder, file="synthetic_io33.ibs", sha256=sha))


ASKED = '''
        from PySide6.QtWidgets import QPushButton
        from coppernicus.app import ibis_missing

        def dialog():
            d = window.si_panel.missing_dialog
            return d if d is not None and d.isVisible() else None
'''


def test_a_run_stopped_by_a_missing_ibis_file_offers_the_import(tmp_path):
    """Extract lines at the target: a dialog that blocks nothing names the file and offers Import a file… and
    Cancel. A file that is not the one the project names is said so, the project unchanged; the right one
    closes the dialog, and no run starts by itself."""
    import shutil

    from test_app_si_channel import WAIT
    other = tmp_path / "other"
    other.mkdir()
    for name in ("synthetic_io33.ibs", "synthetic_io33.pkg"):
        shutil.copy(os.path.join(os.path.dirname(IBS), name), other / name)
    shutil.copy(IBS, other / "renamed.ibs")
    with open(other / "synthetic_io33.ibs", "a", encoding="utf-8") as f:
        f.write("| another version\n")
    bad = other / "broken.ibs"
    bad.write_text("not an ibis file\n", encoding="utf-8")
    run_in_window(WAIT + ASKED + f'''
        window.open_project({_project(tmp_path)!r})
        app.processEvents()
        assert dialog() is None
        extract("target")
        d = dialog()
        assert d is not None and not d.isModal() and "synthetic_io33.ibs" in d.text.text()
        assert [b.text() for b in d.findChildren(QPushButton)] == ["Import a file…", "Cancel"]
        before = window.project.to_dict()
        picked = []
        ibis_missing.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (picked[-1], ""))
        for path, words in (({str(bad)!r}, "Not imported"),
                            ({str(other / "synthetic_io33.ibs")!r}, "another version"),
                            ({str(other / "renamed.ibs")!r}, "another name")):
            picked.append(path)
            d.import_button.click()
            assert dialog() is d and words in d.message.text(), d.message.text()
            assert window.project.to_dict() == before and not window.dirty
        picked.append({IBS!r})
        d.import_button.click()
        app.processEvents()
        assert dialog() is None and "again" in window.statusBar().currentMessage()
        assert not window.si.busy() and window.project.to_dict() == before
    ''')


def test_solve_si_offers_the_import_too_and_cancel_changes_nothing(tmp_path):
    from test_app_si_channel import WAIT
    run_in_window(WAIT + ASKED + f'''
        window.open_project({_project(tmp_path)!r})
        app.processEvents()
        window.si.set_level("quick")
        window.solve_si()
        wait_idle()
        d = dialog()
        assert d is not None and "synthetic_io33.ibs" in d.text.text()
        d.cancel_button.click()
        assert dialog() is None and not window.si.busy()
        window.solve_si()                                  # asked again, one dialog
        wait_idle()
        assert dialog() is not None and dialog() is not d
        window.si.board_changed()                          # another board: the question is gone
        assert dialog() is None
    ''')


def test_a_changed_file_stops_the_target_run_with_its_reason_and_no_import_question(tmp_path):
    from test_app_si_channel import WAIT
    project = _project(tmp_path)
    run_in_window(WAIT + ASKED + f'''
        import pathlib
        from coppernicus.service.ibis import import_ibis
        import_ibis({IBS!r})
        stored = next(pathlib.Path({str(tmp_path / "ibis")!r}).glob("*/synthetic_io33.ibs"))
        stored.write_text(stored.read_text(encoding="utf-8") + "| changed", encoding="utf-8")
        window.open_project({project!r})
        app.processEvents()
        extract("target")
        text = page.summary.text()
        for words in ("nothing was extracted", "has changed since it was imported", "level Quick"):
            assert words in text, text
        assert dialog() is None
    ''')
