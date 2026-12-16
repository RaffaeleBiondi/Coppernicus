"""The Waveforms page of the Signal integrity group (0.6.x, spec D10): the solve's verdict line and
cards, the waveforms per probe with the thresholds, the measurements and the sweeps. No board map.

Task 2.1 gives the frame: "Not solved" until a result, the latest error as it came and the run
(:meth:`SiWavesPage.solve`); Task 2.4 fills it.
"""

from __future__ import annotations

import html

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from coppernicus.app.si_channel import NOT_SOLVED
from coppernicus.app.verdict import VerdictHeader


class SiWavesPage(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self._win = window
        self._name = ""
        self.summary = QLabel(NOT_SOLVED)
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.verdict = VerdictHeader(self.summary)
        self.body = QWidget()                    # the waveforms, measurements and sweeps (Task 2.4)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self.verdict)
        layout.addWidget(self.body, 1)
        si = window.si
        for signal in (si.solve_changed, si.sweep_changed):
            signal.connect(lambda name: name == self._name and self.show_channel(name))
        si.failed.connect(self._failed)

    def show_channel(self, name: str) -> None:
        """Show ``name``'s solve (its verdict, or "Not solved")."""
        self._name = name
        r = self._win.si.result(name) if name else None
        doc = (r.solve_doc or r.sweep_doc) if r is not None else None
        if not doc:
            self.summary.setText(NOT_SOLVED)
            return
        error = doc.get("error")
        self.summary.setText(html.escape(f"{name}: {error['message']}" if error else
                                         f"{name}: {doc.get('verdict_note', '')}"))

    def solve(self) -> None:
        """Solve SI (the setup panel's foot and the toolbar): every channel, at the controller's level."""
        self._win.si.solve(None)

    def _failed(self, job: str, error) -> None:
        if job in ("solve", "sweep"):
            self.summary.setText(html.escape(getattr(error, "message", None) or str(error)))
