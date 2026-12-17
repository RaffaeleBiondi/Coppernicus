"""The extraction level of the SI runs (0.6.x Task 2.3, the levels of ``docs/signal-integrity.md``): one small
widget, :class:`SiLevelChoice`, in the SI setup's foot above its verbs (Extract lines, Solve SI). Its value is
the controller's level (``SiController.level`` / ``set_level``): Quick the first time, then the last choice,
kept in the app's settings by the controller. The accuracy target (0.6.x Task 3.2, ``--target 5``) is one of
the levels: "Target 5 % (rise-time cells)". A project that sets ``si.options.target_pct`` preselects it when
it opens, and the box's tooltip says so.
"""

from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QWidget

from coppernicus.app.si_controller import LEVELS, TARGET_PCT

#: Each level as the choice reads (the controller's names: the documents' ``extraction_mode.mode``).
LEVEL_TEXT = {"super_quick": "Super quick (indicative, no verdict)", "quick": "Quick", "full": "Full",
              "target": f"Target {TARGET_PCT:g} % (rise-time cells)"}
LEVEL_TIP = ("The extraction level of Extract lines and Solve SI. Super quick: two coarse solves per cut at "
             "a fixed window, indicative values only, no verdict. Quick: two coarse solves per cut and a "
             "pessimistic estimate per section, judged against si.options.quick_error_pct. Full: the error "
             f"control and its target. Target {TARGET_PCT:g} %: the accuracy target (--target "
             f"{TARGET_PCT:g}): rise-time cells of at most a tenth of the channel's edge (a single piece may "
             f"be longer), each with a stated error, judged within {TARGET_PCT:g} %; a channel without an "
             "edge time runs the quick level and says so. A result of another level is shown stale.")


class SiLevelChoice(QWidget):
    """The level box; ``si``: the window's :class:`~coppernicus.app.si_controller.SiController`."""

    def __init__(self, si, parent=None):
        super().__init__(parent)
        self._si = si
        self.label = QLabel("Level")
        self.box = QComboBox()
        for level in LEVELS:
            self.box.addItem(LEVEL_TEXT[level], level)
        self.box.setToolTip(LEVEL_TIP)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 4)
        self.row.addWidget(self.label)
        self.row.addWidget(self.box, 1)
        self.sync()
        self.box.currentIndexChanged.connect(self._chosen)
        si.level_changed.connect(lambda *_: self.sync())

    def level(self) -> str:
        return str(self.box.currentData())

    def sync(self) -> None:
        """Show the controller's level (it may have been set elsewhere, or preselected by the project) and,
        in the tooltip, why the project preselects the target."""
        i = self.box.findData(self._si.level())
        if i >= 0 and i != self.box.currentIndex():
            self.box.blockSignals(True)
            self.box.setCurrentIndex(i)
            self.box.blockSignals(False)
        reason = self._si.level_reason()
        self.box.setToolTip(f"{reason}\n\n{LEVEL_TIP}" if reason else LEVEL_TIP)

    def _chosen(self, index: int) -> None:
        self._si.set_level(str(self.box.itemData(index)))
