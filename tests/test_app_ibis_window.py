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
