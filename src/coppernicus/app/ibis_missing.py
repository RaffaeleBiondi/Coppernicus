"""The question a run leaves when the project names an IBIS file that is not in the user's library:
**Import a file…** or **Cancel**. It blocks nothing (shown as the IBIS library window is) and closes when
another run starts, another board opens or the files are there.

Import goes through the Models tab's import (``SiSetupPanel.import_ibis_file``, the service's
``import_ibis``). The project names a file by its name and sha256: another file is said to be another one
and the project is never changed. No run starts by itself.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from coppernicus import ibis_library as LIB
from coppernicus.app.ibis_window import IBIS_FILTER
from coppernicus.project import IbisFileRef, IbisLibraryError, Project


def files_of(project: Project, job: str, channels: Optional[Sequence[str]] = None) -> List[IbisFileRef]:
    """The library files a run ``job`` of ``channels`` (None: every one) reads: the drivers' for an
    extraction (its edge time), the receivers' too for a solve or a sweep."""
    names = []
    for ch in project.si.channels:
        if channels is None or ch.name in channels:
            ends = [ch.driver] + ([] if job.startswith("extract") else list(ch.receivers))
            names += [e.model for e in ends if e is not None and e.model]
    models = [m for m in map(project.si.model, dict.fromkeys(names)) if m is not None]
    refs = [r for m in models for r in (m.ibis, m.package_pkg) if r is not None]
    return list({(r.library, r.sha256): r for r in refs}.values())


def absent(project: Project, refs: Sequence[IbisFileRef]) -> List[IbisFileRef]:
    """Those of ``refs`` not in the library ([] when its folder is refused: importing is not the remedy)."""
    try:
        folder = LIB.library_folder(project_dir=Path(project.path).parent if project.path else None).path
        return [r for r in refs if not LIB.ibis_library_file(folder, r).is_file()]
    except (IbisLibraryError, OSError):
        return []


def _names(refs: Sequence[IbisFileRef]) -> str:
    return ", ".join(dict.fromkeys(r.library for r in refs))


def not_the_file(files: Sequence[Dict[str, Any]], missing: Sequence[IbisFileRef]) -> str:
    """What was imported (``import_ibis``'s ``files``) against the files the project still misses."""
    name = files[0]["name"]
    for f in files:
        for r in missing:
            if f["sha256"] == r.sha256:
                return (f"{f['name']} is the project's {r.library} under another name: rename your copy to "
                        f"{r.library} and import it again. The project is unchanged.")
            if f["name"] == r.library:
                return (f"This {r.library} is another version of the file the project names (its sha256 is "
                        "not the project's). It is in your library now; the project is unchanged.")
    return (f"{name} is in your library now, but the project names {_names(missing)}. The project is "
            "unchanged.")


class MissingIbisDialog(QDialog):
    """``refs``: the files a run did not find in the library."""

    def __init__(self, panel, window, refs: Sequence[IbisFileRef]):
        super().__init__(window)
        self._panel, self._win, self._refs = panel, window, list(refs)
        self.setWindowTitle("IBIS file not in your library")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        self.text = QLabel("")
        self.message = QLabel("")
        for label in (self.text, self.message):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(label)
        self.message.hide()
        row = QHBoxLayout()
        row.addStretch(1)
        self.import_button = QPushButton("Import a file…")
        self.import_button.clicked.connect(self._import)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        row.addWidget(self.import_button)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self._name_files()

    def _name_files(self) -> None:
        self.text.setText(f"The project names {_names(self._refs)}, not in your IBIS library. Import your "
                          "copy, then start the run again.")

    def _say(self, text: str) -> None:
        self.message.setText(text)
        self.message.show()

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import an IBIS file", "", IBIS_FILTER)
        if not path:
            return
        before = list(self._refs)
        doc = self._panel.import_ibis_file(path)         # library_changed() below hears it
        if doc is None:
            self._say(self._panel.status.text())
        elif self._refs == before:
            self._say(not_the_file(doc["files"], self._refs))
        elif self._refs:
            self._say(f"Imported. Still missing: {_names(self._refs)}.")

    def library_changed(self) -> None:
        """The library changed (this import, or another way): only the files still missing are asked for."""
        found, self._refs = self._refs, absent(self._win.project, self._refs)
        if self._refs:
            self._name_files()
            return
        self.accept()
        self._win.statusBar().showMessage(f"{_names(found)}: in your IBIS library now. Start the run again.")
