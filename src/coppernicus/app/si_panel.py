"""The SI setup (0.6.x, spec D7, D8, D9, D10): the right-hand panel of the Signal integrity pages, its tabs
Channel, Models, Stimulus, Sweep and Limits.

Task 2.1 gives the frame (the tabs, empty, and the calls the window and the pages use); Task 2.2 fills
the tabs: propose, confirm each item, models and the IBIS library, stimulus, limits and sweeps.
"""

from __future__ import annotations

from typing import List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QTabWidget, QVBoxLayout, QWidget

TABS = ("Channel", "Models", "Stimulus", "Sweep", "Limits")


class SiSetupPanel(QWidget):
    """The SI setup, handed to the window's setup panel (:meth:`take_setup`). ``channel_changed(name)``:
    another channel is chosen; ``setup_changed()``: the project's SI setup was edited (the controller
    re-reads each result's stale mark)."""

    channel_changed = Signal(str)
    setup_changed = Signal()

    def __init__(self, window):
        super().__init__(window)
        self._win = window
        self._channel = ""
        self.setup_area = QWidget()
        layout = QVBoxLayout(self.setup_area)
        layout.setContentsMargins(4, 4, 4, 4)
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        for name in TABS:
            page = QWidget()
            pl = QVBoxLayout(page)
            empty = QLabel("")
            empty.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            pl.addWidget(empty)
            self.tabs.addTab(page, name)
        layout.addWidget(self.tabs, 1)
        self.setup_changed.connect(window.si.setup_changed)

    def take_setup(self) -> QWidget:
        """The editor, handed to the window's setup panel (layout C)."""
        self.setup_area.setParent(None)
        return self.setup_area

    def channel_names(self) -> List[str]:
        return [c.name for c in self._win.project.si.channels]

    def current_channel(self) -> str:
        """The channel the pages show: the one chosen, else the project's first ("" when it has none)."""
        names = self.channel_names()
        return self._channel if self._channel in names else (names[0] if names else "")

    def board_changed(self) -> None:
        """A board or project was opened: the channel shown is the project's first again."""
        self._channel = ""
        self.channel_changed.emit(self.current_channel())
