"""The IBIS library window (0.6.x Task 2.2, spec D12, D15), opened from the SI setup's Models tab: the
user's IBIS library as :mod:`coppernicus.service.ibis` gives it, the same functions as ``coppernicus si
ibis library|list|import|inspect`` and the MCP tools.

- the folder and where it comes from (``library_info``); the folder changes only through the existing
  user setting (``set_library``); the environment variable, when set, wins and the window says so;
- the files with their ``intact`` flag (``list_ibis``: False when a file changed since it was imported,
  which a solve refuses);
- Import… (a file dialog, then ``import_ibis``; a refused file with the service's message and hint,
  nothing written);
- Inspect (``ibis_inspect`` of the file chosen): its keyword table, each keyword used or ignored with
  the reason. Vendor files are often confidential: the window never shows a file's text, only what
  inspect returns.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from coppernicus.service import ibis as IB
from coppernicus.service.errors import ServiceError

SOURCES = {"environment": "the environment variable COPPERNICUS_IBIS_LIBRARY",
           "setting": "your setting", "default": "the default folder"}
IBIS_FILTER = "IBIS files (*.ibs *.pkg *.IBS *.PKG)"


def error_text(e: ServiceError) -> str:
    """A service error as the window shows it: its message, then its hint."""
    return f"{e.message} ({e.hint})" if e.hint else e.message


def _intact_text(row: Dict[str, Any]) -> str:
    if row.get("error"):
        return f"cannot be read: {row['error']}"
    return {True: "yes", False: "no: changed since it was imported"}.get(row.get("intact"), "unknown")


def _size_text(n: Optional[int]) -> str:
    if n is None:
        return ""
    return f"{n / 1024:.1f} kB" if n >= 1024 else f"{n} B"


def _cell(text: str) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    return item


class IbisWindow(QDialog):
    """The library window. ``library_changed()``: a file was imported or the folder changed (the Models
    tab reads the library again)."""

    library_changed = Signal()
    COLUMNS = ("Name", "Kind", "Size", "Intact", "Components", "Models")
    KEYWORD_COLUMNS = ("Keyword", "Occurrences", "Used", "Reason")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("IBIS library")
        self.resize(820, 620)
        self._rows: List[Dict[str, Any]] = []
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.folder_label = QLabel("")
        self.folder_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.source_label = QLabel("")
        self.source_label.setProperty("role", "muted")
        self.source_label.setWordWrap(True)
        form.addRow("Folder", self.folder_label)
        form.addRow("", self.source_label)
        layout.addLayout(form)
        folder_row = QHBoxLayout()
        self.choose_button = QPushButton("Choose folder…")
        self.choose_button.setToolTip("Save another folder as your IBIS library (your setting)")
        self.choose_button.clicked.connect(self._choose_folder)
        self.default_button = QPushButton("Use the default folder")
        self.default_button.clicked.connect(lambda: self.set_folder(None))
        folder_row.addWidget(self.choose_button)
        folder_row.addWidget(self.default_button)
        folder_row.addStretch(1)
        layout.addLayout(folder_row)
        self.files = QTableWidget(0, len(self.COLUMNS))
        self.files.setHorizontalHeaderLabels(self.COLUMNS)
        self.files.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.files.setSelectionMode(QAbstractItemView.SingleSelection)
        self.files.verticalHeader().hide()
        self.files.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.files.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.files, 2)
        buttons = QHBoxLayout()
        self.import_button = QPushButton("Import…")
        self.import_button.setToolTip("Copy a .ibs (with the .pkg its [Package Model] names) or a .pkg file "
                                      "into the library, after it is read")
        self.import_button.clicked.connect(self._import_dialog)
        self.inspect_button = QPushButton("Inspect")
        self.inspect_button.setToolTip("What Coppernicus reads and uses of the file chosen")
        self.inspect_button.clicked.connect(self.inspect_selected)
        buttons.addWidget(self.import_button)
        buttons.addWidget(self.inspect_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.message)
        self.inspect_title = QLabel("")
        self.inspect_title.setProperty("role", "muted")
        layout.addWidget(self.inspect_title)
        self.keywords = QTableWidget(0, len(self.KEYWORD_COLUMNS))
        self.keywords.setHorizontalHeaderLabels(self.KEYWORD_COLUMNS)
        self.keywords.verticalHeader().hide()
        self.keywords.setWordWrap(True)
        self.keywords.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.keywords.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.keywords, 3)
        self.refresh()

    # ------------------------------------------------------------------ the library
    def refresh(self) -> None:
        """Read the folder and the files again (nothing is created)."""
        try:
            info = IB.library_info()
            listed = IB.list_ibis()
        except ServiceError as e:
            self.folder_label.setText("")
            self.source_label.setText("")
            self._fill([])
            self.message.setText(error_text(e))
            return
        self.folder_label.setText(info["library_folder"])
        status = "" if info["library_status"] == "ready" else f"; {info['library_status']}"
        source = SOURCES.get(info["library_source"], info["library_source"])
        self.source_label.setText(f"From {source}{status}")
        self._fill(listed["files"])
        if listed["warnings"]:
            self.message.setText("\n".join(listed["warnings"]))

    def _fill(self, rows: List[Dict[str, Any]]) -> None:
        self._rows = list(rows)
        self.files.setRowCount(len(rows))
        for r, row in enumerate(rows):
            values = (row["name"], row.get("kind", ""), _size_text(row.get("size_bytes")), _intact_text(row),
                      ", ".join(row.get("components", [])),
                      ", ".join(row.get("models", []) + row.get("package_models", [])))
            for c, text in enumerate(values):
                self.files.setItem(r, c, _cell(text))

    def set_folder(self, folder: Optional[str]) -> None:
        """Save ``folder`` as the library setting (None: the default again), through the service."""
        try:
            doc = IB.set_library(folder)
        except ServiceError as e:
            self.message.setText(error_text(e))
            return
        self.refresh()
        self.message.setText("\n".join(doc.get("warnings", [])) or f"IBIS library: {doc['library_folder']}")
        self.library_changed.emit()

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "IBIS library folder")
        if folder:
            self.set_folder(folder)

    # ------------------------------------------------------------------ import
    def import_file(self, path: str) -> Optional[Dict[str, Any]]:
        """Import the file at ``path`` (``import_ibis``); the result, or None when it is refused (its
        message shown, nothing written)."""
        try:
            doc = IB.import_ibis(path)
        except ServiceError as e:
            self.message.setText(f"Not imported: {error_text(e)}")
            return None
        self.refresh()
        lines = [f"{f['name']}: {f['status']}" for f in doc["files"]] + list(doc.get("warnings", []))
        self.message.setText("\n".join(lines))
        self.library_changed.emit()
        return doc

    def _import_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import an IBIS file", "", IBIS_FILTER)
        if path:
            self.import_file(path)

    # ------------------------------------------------------------------ inspect
    def inspect_selected(self) -> None:
        """Inspect the file chosen in the table (the first when none is)."""
        rows = self.files.selectionModel().selectedRows()
        r = rows[0].row() if rows else (0 if self._rows else -1)
        if r < 0:
            self.message.setText("Import a file first")
            return
        row = self._rows[r]
        try:
            doc = IB.ibis_inspect(row["name"], sha256=row["sha256"], library_only=True)
        except ServiceError as e:
            self.message.setText(error_text(e))
            return
        self.inspect_title.setText(f"{doc['file']}: what Coppernicus reads and uses (IBIS {doc['ibis_ver']})")
        rows_out = ([(k, "used") for k in doc["keywords_used"]]
                    + [(k, f"ignored: {k['category']}") for k in doc["keywords_ignored"]])
        self.keywords.setRowCount(len(rows_out))
        for i, (k, used) in enumerate(rows_out):
            for c, text in enumerate((k["keyword"], str(k["occurrences"]), used, k["reason"])):
                self.keywords.setItem(i, c, _cell(text))
        self.keywords.resizeRowsToContents()
        self.message.setText("\n".join(doc.get("warnings", [])))
