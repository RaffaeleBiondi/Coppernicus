"""The Channel page of the Signal integrity group (0.6.x, spec D10): the extraction's verdict line and
cards, the Z0 profile, the sections and the cross-section of the cut solved, and a small board map of
the channel (owner decision 2026-12-16).

Task 2.1 gives the frame: "Not solved" until a result, the latest error as it came, the place of the map
(:attr:`SiChannelPage.map_slot`, empty) and the run (:meth:`SiChannelPage.extract`); Task 2.3 fills it.
"""

from __future__ import annotations

import html
from typing import Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from coppernicus.app.verdict import VerdictHeader

NOT_SOLVED = "Not solved"


class SiChannelPage(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self._win = window
        self._name = ""
        self.summary = QLabel(NOT_SOLVED)
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.verdict = VerdictHeader(self.summary)
        self.map_slot = QWidget()               # the small board map of the channel (Task 2.3)
        QVBoxLayout(self.map_slot).setContentsMargins(0, 0, 0, 0)
        self.map_slot.hide()
        self.body = QWidget()                    # the Z0 profile, the sections and the cut (Task 2.3)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self.verdict)
        layout.addWidget(self.map_slot)
        layout.addWidget(self.body, 1)
        si = window.si
        si.extraction_changed.connect(lambda name: name == self._name and self.show_channel(name))
        si.failed.connect(self._failed)

    def show_channel(self, name: str) -> None:
        """Show ``name``'s extraction (its verdict, or "Not solved")."""
        self._name = name
        r = self._win.si.result(name) if name else None
        doc = r.extract_doc if r is not None else None
        if not doc:
            self.summary.setText(NOT_SOLVED)
            return
        error = doc.get("error")
        self.summary.setText(html.escape(f"{name}: {error['message']}" if error else
                                         f"{name}: {doc.get('verdict_note', '')}"))

    def selected_section(self) -> Optional[Tuple[int, int]]:
        """The section chosen in the table, (leg, segment index); None when none."""
        return None

    def extract(self) -> None:
        """Extract lines (the setup's foot, the toolbar): every channel, at the controller's level."""
        self._win.si.extract(None)

    def _failed(self, job: str, error) -> None:
        if job in ("extract", "extract_estimate"):
            self.summary.setText(html.escape(getattr(error, "message", None) or str(error)))
