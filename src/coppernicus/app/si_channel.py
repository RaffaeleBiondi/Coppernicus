"""The Channel page of the Signal integrity group (0.6.x Task 2.3, spec D10): the extraction's verdict line
and cards, the Z0 profile, the sections and the cross-section of the cut each was solved with, and a small
board map of the channel (owner decision 2026-12-16).

**The run.** Extract lines first runs the service's ``si_extract_estimate`` and shows its text, then extracts
every channel at the controller's level (:class:`~coppernicus.app.si_level.SiLevelChoice`, made here and
placed by the window in the SI setup's foot above the verbs: one box for both SI pages). While it runs, the
service's progress line (with its time left) and its percent are shown above the estimate, which stays; Cancel
stops it at the service's next check, and the previous result stays as it was.

**The page** shows the channel's entry of the extraction document as it is (``SiHeldResult.extract_doc``;
after a solve or a sweep, that run's own extraction): its verdict (the badge from the controller, the same as
the navigator's: "not judged" at most at the super quick level), four cards, the Z0 profile of a route
(``signal_integrity.draw_z_profile`` in the theme), the sections table (each value formatted as ``si_text``
formats it), the cross-section of the cut the selected section's numbers came from (``SiHeld.cuts``,
``signal_integrity.draw_cut``; a failed cut gives its reason instead), the discontinuities and the material
ranges, and the assumptions and warnings. At the accuracy target (0.6.x Task 3.2, the level "target") the
sections are the rise-time cells: the target's mode line and the channel's target line (its edge, cells and
waveform term, or the fallback when it has no edge time) head the page, the table reads "stated error" and
gives each cell's pieces and calibration, and the profile shades each cell's ± stated error. What the
channel's entry does not carry (the super quick disclaimer, the extraction mode, the run's assumptions and
warnings) is the run's whole document, as the controller holds it (``SiHeldResult.run_doc``,
:meth:`SiChannelPage.run_document`). Nothing is recomputed: the app's numbers are the CLI's.

**The map** (:class:`~coppernicus.app.si_map.ChannelMap`, made when the page first shows a board or a
result) highlights the channel's sections and the one selected; with "Pick driver" a click on a pad of the
channel's nets picks the driver (a pad of another net is refused, as "Pick on board" does): the setup
panel's ``set_driver(pin)`` takes it when the panel has one, and :attr:`SiChannelPage.driver_picked` says
it; while a new channel is shown in the SI setup, its nets are the ones picked from. A stale result's copper
path is drawn dashed and dimmed while the same board is open (an edit, the level); after a board change it is
not drawn (it may be another board's). The map says which.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from coppernicus import signal_integrity as SI
from coppernicus.app import theme
from coppernicus.app.si_level import SiLevelChoice
from coppernicus.app.verdict import BADGE_ROLE, BADGE_WORDS, BadgeDelegate, CardData, VerdictHeader, badge
from coppernicus.engine import EngineError

NOT_SOLVED = "Not solved"
CANCELLED = "Cancelled: the previous result is kept as it was."
MAP_HEIGHT = 160                    # px: the small map, at least
MAP_STALE = "Stale (the setup or the level changed since): the copper is drawn dashed. Extract lines again."
MAP_BOARD_STALE = ("Stale (the board changed since: opened again, reloaded or another project): its copper "
                   "is not drawn. Extract lines again.")
Key = Tuple[int, int]
#: A section's verdict as the table reads it (the document's ``verdict``).
VERDICT_TEXT = {SI.PASS: "PASS", SI.FAIL: "FAIL", SI.NOT_JUDGED: "not judged", SI.SHORT: "short stretch",
                SI.ELECTRICALLY_SHORT: "electrically short"}


# ---------------------------------------------------------------------- the document, as the page shows it

def sections(doc: dict) -> List[Tuple[dict, dict]]:
    """(leg, section) of a channel's extraction entry, in the document's order."""
    return [(leg, s) for leg in doc.get("legs", []) for s in leg.get("segments", [])]


def _num(x: Optional[float], fmt: str) -> str:
    return "–" if x is None else format(x, fmt)


def z_cell(s: dict) -> str:
    """Z0 and its estimate, as ``si_text`` and the section's verdict write them."""
    z, est = s.get("z_ohm"), s.get("estimate_pct")
    if z is None:
        return "–"
    if est is None or not s.get("estimate_reliable", True):
        return f"{z:.4g} Ω (no reliable estimate)"
    return f"{z:.4g} Ω ± {est:.3g} %"


def estimate_cell(s: dict) -> str:
    est = s.get("estimate_pct")
    if est is None:
        return "–"
    return f"{est:.3g}" + ("" if s.get("estimate_reliable", True) else " (not reliable)")


def flags(s: dict) -> List[str]:
    """A section's flags: its level, electrically short, no reference, window capped, then what blocks it
    (a failed cut's "not extracted: ..." among them), each as the document says it."""
    out = [name for key, name in (("quick", "quick"), ("super_quick", "super quick"),
                                  ("electrically_short", "electrically short"),
                                  ("no_reference", "no reference")) if s.get(key)]
    if any(str(r).startswith("capped at") for r in s.get("window_reasons", [])):
        out.append("window capped")
    return out + [str(b) for b in s.get("blocking", [])]


def failed_reason(s: dict) -> Optional[str]:
    """A section whose cut was not extracted: its reason (the document's blocking text), else None."""
    return next((str(b) for b in s.get("blocking", []) if str(b).startswith("not extracted")), None)


def cell_text(s: dict) -> str:
    """An accuracy target's cell (the section's ``cell``): its pieces, its delay over t_r and how it was
    calibrated, as the document gives them ("" for a section that is no cell)."""
    c = s.get("cell")
    if not c:
        return ""
    parts = [f"{c.get('pieces_count')} piece(s)"]
    if c.get("delay_over_t_r") is not None:
        parts.append(f"{c['delay_over_t_r']:.2g} t_r")
    if c.get("calibration"):
        parts.append(f"calibrated {c['calibration']}")
    return ", ".join(parts)


def section_row(leg: dict, s: dict) -> List[str]:
    """The table's cells of one section (:attr:`SiChannelPage.COLUMNS`)."""
    delay = s.get("delay_s_per_m")
    verdict = VERDICT_TEXT.get(s.get("verdict"), str(s.get("verdict")))
    return [f"{leg['index']} {leg.get('net', '')}".strip(),
            f"{s['start_mm']:.4g}..{s['end_mm']:.4g}", str(s.get("layer", "")),
            _num(s.get("width_mm"), ".3g"),
            z_cell(s), "–" if delay is None else f"{delay * 1e9:.4g}", _num(s.get("eps_eff"), ".4g"),
            estimate_cell(s), f"{verdict}: {s.get('verdict_reason', '')}", cell_text(s), "; ".join(flags(s))]


def is_target(run_doc: dict) -> bool:
    """A run at the accuracy target (its ``extraction_mode.mode``)."""
    return (run_doc.get("extraction_mode") or {}).get("mode") == "target"


def target_text(doc: dict, run_doc: dict) -> Tuple[str, bool]:
    """At the accuracy target: the mode line and the channel's target line (``si_text``'s own: the edge, the
    cells and the waveform term, or the fallback when the channel has no edge time); whether it is the
    fallback. ("", False) for another level."""
    if not is_target(run_doc):
        return "", False
    lines = SI.mode_lines(run_doc) + SI.target_lines(doc, indent="")
    return "\n".join(lines), bool((doc.get("target") or {}).get("fallback"))


def cell_bands(ch, route) -> List[Tuple[float, float, float, float]]:
    """The profile's shading at the accuracy target: (start mm, end mm, low Ω, high Ω) of each cell along
    ``route`` with a reliable stated error, its Z0 ± that error (the band the section's verdict uses); [] when
    the extraction has no cell."""
    out = []
    for k, idx in enumerate(route.legs):
        off = route.offsets_mm[k]
        for s in ch.legs[idx].segments:
            if s.cell is None or s.z_ohm is None or s.estimate_pct is None or not s.estimate_reliable:
                continue
            lo, hi = SI.z0_band(s.z_ohm, s.estimate_pct)
            out.append((off + s.start_mm, off + s.end_mm, lo, hi))
    return out


def is_super_quick(doc: dict, run_doc: dict) -> bool:
    return bool(run_doc.get("super_quick")) or any(s.get("super_quick") for _, s in sections(doc))


def overwrite_ok(parent, folder, names: Sequence[str]) -> bool:
    """Before an export into ``folder``: none of ``names`` is there yet, or the user lets them be replaced."""
    there = [n for n in dict.fromkeys(names) if (Path(folder) / n).exists()]
    if not there:
        return True
    shown = ", ".join(there[:6]) + (f" and {len(there) - 6} more" if len(there) > 6 else "")
    answer = QMessageBox.question(parent, "Replace the files?",
                                  f"{len(there)} file(s) of the same name are in the folder already: "
                                  f"{shown}. Replace them?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
    return answer == QMessageBox.Yes


def _limits_text(z0: dict) -> str:
    lo, hi = z0.get("z0_min_ohm"), z0.get("z0_max_ohm")
    return SI._limits_text(lo, hi) if lo is not None or hi is not None else ""


def _place(leg: dict, s: dict) -> str:
    return f"leg {leg['index']} {leg.get('net', '')}, {s['start_mm']:.4g}..{s['end_mm']:.4g} mm"


def worst_section(doc: dict) -> Optional[Tuple[dict, dict]]:
    """The section that decides the channel most: a failed one furthest outside its limit, else the first
    not judged against a limit, else the passed one nearest a limit (None without limits or a section
    judged). Only the document's own band ends and limits are compared."""
    z0 = doc.get("z0_limits", {})
    lo, hi = z0.get("z0_min_ohm"), z0.get("z0_max_ohm")
    if lo is None and hi is None:
        return None
    secs = sections(doc)

    def outside(s):
        return max((lo - s["z_high_ohm"]) if lo is not None else float("-inf"),
                   (s["z_low_ohm"] - hi) if hi is not None else float("-inf"))
    failed = [x for x in secs if x[1].get("verdict") == SI.FAIL and x[1].get("z_low_ohm") is not None]
    if failed:
        return max(failed, key=lambda x: outside(x[1]))
    held = [x for x in secs if x[1].get("verdict") == SI.NOT_JUDGED]
    if held:
        return held[0]
    passed = [x for x in secs if x[1].get("verdict") == SI.PASS and x[1].get("z_low_ohm") is not None]
    return max(passed, key=lambda x: outside(x[1])) if passed else None


def channel_cards(doc: dict, run_doc: dict) -> List[CardData]:
    """The Channel page's cards: the Z0 range against the limits, the worst section, the accuracy (the
    extraction mode and the sections within the target) and the sections not judged."""
    secs = sections(doc)
    sq = is_super_quick(doc, run_doc)
    zs = [s["z_ohm"] for _, s in secs if s.get("z_ohm") is not None]
    limits = _limits_text(doc.get("z0_limits", {}))
    if zs:
        lo, hi = min(zs), max(zs)
        value = f"{lo:.4g} Ω" if f"{lo:.4g}" == f"{hi:.4g}" else f"{lo:.4g}–{hi:.4g} Ω"
    else:
        value = "–"
    cards = [CardData("Z0 range", value, f"limits {limits}" if limits else
                      "no Z0 limits set (z0_min_ohm, z0_max_ohm)")]
    worst = None if sq else worst_section(doc)
    if sq:
        cards.append(CardData("Worst section", "none judged", SI.SUPER_QUICK_REASON))
    elif worst is None:
        cards.append(CardData("Worst section", "none judged", SI.NO_LIMIT_NOTE if not limits else
                              "no section judged"))
    else:
        leg, s = worst
        state = {SI.FAIL: "fail", SI.NOT_JUDGED: "attention"}.get(s.get("verdict"), "")
        cards.append(CardData("Worst section", _place(leg, s), s.get("verdict_reason", ""), state))
    mode = SI.mode_lines(run_doc)
    target = (run_doc.get("extraction_mode") or {}).get("target_pct")
    within = sum(1 for _, s in secs if s.get("within_target"))
    cells = is_target(run_doc) and any(s.get("cell") for _, s in secs)
    acc = (f"{within} of {len(secs)} {'cells ' if cells else ''}within the target"
           if target is not None and not sq else "no target")
    cards.append(CardData("Accuracy", acc, mode[0] if mode else doc.get("accuracy", {}).get("text", "")))
    held = [s for _, s in secs if s.get("verdict") == SI.NOT_JUDGED]
    reasons = list(dict.fromkeys(s.get("verdict_reason", "") for s in held))
    detail = reasons[0] if len(reasons) == 1 else ("each one's reason in the table" if held else "")
    cards.append(CardData("Not judged", f"{len(held)} of {len(secs)} {'cells' if cells else 'sections'}",
                          detail,
                          "attention" if held and not sq and limits else ""))
    return cards


def detail_lines(doc: dict) -> List[str]:
    """Below the table: the discontinuities (as ``si_text`` writes them) and the material ranges (each one's
    own line), when the document has them."""
    lines: List[str] = []
    discs = [(leg, d) for leg in doc.get("legs", []) for d in leg.get("discontinuities", [])]
    if discs:
        lines.append("Discontinuities:")
        lines += [f"  leg {leg['index']} {leg.get('net', '')}: "
                  f"{d['kind']} {d['start_mm']:.4g}..{d['end_mm']:.4g} mm" for leg, d in discs]
    ranges = doc.get("material_ranges") or []
    if ranges:
        lines.append("Material ranges:")
        lines += [f"  {r['text']}" for r in ranges]
    return lines


def mask_note(masks) -> str:
    """The cut's solder masks as text; a mask without a given εr says so instead of a number."""
    def eps(m):
        e = m.get("epsilon_r")
        return "εr not given" if e is None else f"εr {e:.3g}"
    return "; ".join(f"solder mask {m['layer']} {m['thickness_mm']:.3g} mm, {eps(m)}" for m in masks)


def legend_beside(figure, ax, loc: str, ncols: int = 1) -> None:
    """``ax``'s legend moved out of the plot, to ``loc`` of ``figure``: inside, it covers the
    line or a label (the shared drawing puts it there, for the PNG)."""
    handles, labels = ax.get_legend_handles_labels()
    if ax.get_legend() is not None:
        ax.get_legend().remove()
    if handles:
        figure.legend(handles, labels, loc=loc, ncols=ncols, fontsize=7)


class SiChannelPage(QWidget):
    """See the module docstring. ``driver_picked(pin)``: a pad of the channel picked on the map ("U1.1")."""

    COLUMNS = ("Leg", "Span (mm)", "Layer", "Width (mm)", "Z0 ± estimate", "Delay (ps/mm)", "εeff",
               "Estimate (%)", "Verdict", "Cell", "Flags")
    #: The headers that read otherwise at the accuracy target (its sections are cells, each with a stated
    #: error).
    TARGET_HEADERS = {"Z0 ± estimate": "Z0 ± stated error", "Estimate (%)": "Stated error (%)"}
    driver_picked = Signal(str)

    def __init__(self, window):
        super().__init__(window)
        self._win = window
        self._name = ""
        self._doc: Optional[dict] = None             # the entry the table, the plots and the map show
        self._held = None
        self._keys: List[Key] = []
        self._pending: Optional[int] = None          # the generation of an estimate whose extraction follows
        self._running = False                        # an Extract lines of this page in flight
        self._cancel_asked = False
        self._ended = False                          # this page's last run has ended
        self._estimates: Dict[str, str] = {}
        self.map = None                              # the ChannelMap, made when first needed
        self.cell_bands: list = []                   # the profile's cells' ± stated error (cell_bands)
        self._map_board = None                       # the board the map last showed

        self.disclaimer = QLabel()                   # the super quick disclaimer, heading the page
        self.disclaimer.setWordWrap(True)
        self.disclaimer.setTextFormat(Qt.PlainText)
        self.disclaimer.setProperty("role", "warning")
        self.disclaimer.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.disclaimer.hide()
        self.summary = QLabel(NOT_SOLVED)
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.PlainText)     # the document's words as they are
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.verdict = VerdictHeader(self.summary)
        self.channels_line = QLabel()                # every channel's verdict, with more than one
        self.channels_line.setWordWrap(True)
        self.channels_line.setProperty("role", "muted")
        self.channels_line.setContentsMargins(6, 0, 6, 0)
        self.channels_line.hide()
        self.target_label = QLabel()                 # the accuracy target's mode line and the channel's
        self.target_label.setWordWrap(True)
        self.target_label.setTextFormat(Qt.PlainText)
        self.target_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.target_label.setContentsMargins(6, 0, 6, 0)
        self.target_label.hide()

        # the run: its progress line, percent and Cancel, the estimate under them
        self.level_choice = SiLevelChoice(window.si)
        self.progress_label = QLabel()
        self.progress_label.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setMaximumWidth(160)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel)
        self.progress_row = QWidget()
        pr = QHBoxLayout(self.progress_row)
        pr.setContentsMargins(6, 0, 6, 0)
        pr.addWidget(self.progress_label, 1)
        pr.addWidget(self.bar)
        pr.addWidget(self.cancel_button)
        self.progress_row.hide()
        self.estimate_label = QLabel()
        self.estimate_label.setWordWrap(True)
        self.estimate_label.setProperty("role", "muted")
        self.estimate_label.setContentsMargins(6, 0, 6, 0)
        self.estimate_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.estimate_label.hide()

        # the map (small) and the Z0 profile
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure
        self.map_slot = QWidget()
        ml = QVBoxLayout(self.map_slot)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(2)
        self.map_stale = QLabel(MAP_STALE)
        self.map_stale.setWordWrap(True)
        self.map_stale.setProperty("role", "muted")
        self.map_stale.hide()
        self.pick_button = QToolButton()
        self.pick_button.setText("Pick driver")
        self.pick_button.setCheckable(True)
        self.pick_button.setToolTip("Click a pad of the channel's nets on the map to make it the driver")
        self.pick_button.toggled.connect(self._pick_toggled)
        self.map_note = QLabel()
        self.map_note.setWordWrap(True)
        self.map_note.setProperty("role", "muted")
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(self.pick_button)
        bar.addWidget(self.map_note, 1)
        ml.addLayout(bar)
        ml.addWidget(self.map_stale)
        self.map_slot.setMinimumWidth(240)
        self.map_slot.hide()
        self.route_box = QComboBox()
        self.route_box.setToolTip("The route the Z0 profile follows, driver → receiver")
        self.route_box.currentIndexChanged.connect(lambda *_: self._draw_profile())
        self.profile_figure = Figure(figsize=(6, 2.4), facecolor=theme.color("panel"), layout="constrained")
        self.profile_canvas = FigureCanvasQTAgg(self.profile_figure)
        self.profile_canvas.setMinimumSize(200, 140)
        profile = QWidget()
        pl = QVBoxLayout(profile)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.addWidget(self.route_box)
        pl.addWidget(self.profile_canvas, 1)
        top = QSplitter(Qt.Horizontal)
        top.addWidget(self.map_slot)
        top.addWidget(profile)
        top.setStretchFactor(0, 1)
        top.setStretchFactor(1, 2)
        top.setChildrenCollapsible(False)

        # the sections, the details under them, and the cross-section of the selected one
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(list(self.COLUMNS))
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        head = self.table.horizontalHeader()     # widths fit each result, then they are the user's
        head.setSectionResizeMode(QHeaderView.Interactive)
        head.setStretchLastSection(True)
        head.moveSection(self.COLUMNS.index("Z0 ± estimate"), 1)    # beside the leg: always in view
        self.table.setItemDelegateForColumn(self.COLUMNS.index("Verdict"), BadgeDelegate(self.table))
        self.table.itemSelectionChanged.connect(self._row_selected)
        self.details = QPlainTextEdit(readOnly=True)
        self.details.setMaximumHeight(90)
        self.details.setPlaceholderText("The discontinuities and the material ranges")
        self.assumptions_button = QToolButton()
        self.assumptions_button.setText("Assumptions (0)")
        self.assumptions_button.setCheckable(True)
        self.assumptions_button.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.notes = QPlainTextEdit(readOnly=True)
        self.notes.setMinimumHeight(60)
        self.notes.hide()
        self.assumptions_button.toggled.connect(self.notes.setVisible)
        self.export_button = QPushButton("Export…")
        self.export_button.setToolTip("Copy the run's own files (summary JSON, CSV, Z0 PNG) to a folder")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export_dialog)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.addWidget(self.assumptions_button)
        foot.addStretch(1)
        foot.addWidget(self.export_button)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.table, 1)
        ll.addWidget(self.details)
        ll.addLayout(foot)
        ll.addWidget(self.notes)
        self.cut_figure = Figure(figsize=(3.6, 2.6), facecolor=theme.color("panel"), layout="constrained")
        self.cut_canvas = FigureCanvasQTAgg(self.cut_figure)
        self.cut_canvas.setMinimumSize(180, 140)
        self.cut_note = QLabel("Select a section to see the cut it was solved with")
        self.cut_note.setWordWrap(True)
        self.cut_note.setProperty("role", "muted")
        self.cut_note.setTextInteractionFlags(Qt.TextSelectableByMouse)
        cut = QWidget()
        cl = QVBoxLayout(cut)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addWidget(self.cut_canvas, 1)
        cl.addWidget(self.cut_note)
        bottom = QSplitter(Qt.Horizontal)
        bottom.addWidget(left)
        bottom.addWidget(cut)
        bottom.setStretchFactor(0, 3)
        bottom.setStretchFactor(1, 2)
        bottom.setChildrenCollapsible(False)
        self.body = QSplitter(Qt.Vertical)
        self.body.addWidget(top)
        self.body.addWidget(bottom)
        self.body.setStretchFactor(0, 2)
        self.body.setStretchFactor(1, 3)
        self.body.setChildrenCollapsible(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self.disclaimer)
        layout.addWidget(self.verdict)
        layout.addWidget(self.channels_line)
        layout.addWidget(self.target_label)
        layout.addWidget(self.progress_row)
        layout.addWidget(self.estimate_label)
        layout.addWidget(self.body, 1)

        si = window.si
        for signal in (si.extraction_changed, si.solve_changed, si.sweep_changed):
            signal.connect(self._changed)
        si.failed.connect(self._failed)
        si.cancelled.connect(self._cancelled)
        si.progress.connect(self._progress)
        si.estimate.connect(self._estimate)
        si.busy_changed.connect(self._busy)
        theme.signals.changed.connect(lambda *_: self._redraw())   # the plots follow the theme

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.map is None and self._win.board is not None:
            self.show_channel(self._current())       # the map, now that the page shows

    def set_channels_line(self, text: str) -> None:
        """Every channel's verdict (the window's, with the navigator's badges); hidden when ""."""
        self.channels_line.setText(text)
        self.channels_line.setVisible(bool(text))

    # ------------------------------------------------------------------ the run
    def running(self) -> bool:
        """An Extract lines of this page is in flight (its estimate, or the extraction after it)."""
        return self._running or self._pending is not None

    def extract(self) -> None:
        """Extract lines (the setup's foot, the toolbar): the estimate, then every channel at the
        controller's level."""
        si = self._win.si
        self.level_choice.sync()
        if si.busy():
            return
        worker = si.extract_estimate(None)
        if worker is None:
            return
        self._pending = si.generation
        self._running, self._ended, self._cancel_asked = True, False, False
        self._estimates = {}
        self._show_progress("Estimating the extraction…", -1)
        worker.succeeded.connect(lambda _doc, gen=si.generation: self._estimated(gen))

    def _estimated(self, generation: int) -> None:
        """The estimate is in (the controller has shown it): now the extraction, unless cancelled since."""
        si = self._win.si
        go = self._pending == generation and si.generation == generation
        self._pending = None
        if not go:
            return
        if si.extract(None) is None:
            self._running = False

    def cancel(self) -> None:
        """Stop the run at the service's next check; the result stays as it was."""
        ours = self.running()
        self._pending = None
        self._win.si.cancel()
        if ours:
            self._cancel_asked = True
            if not self._win.si.busy():              # between the estimate and the extraction
                self._end_run()

    def _end_run(self) -> None:
        """This page's run ended: the progress row goes, or says it was cancelled."""
        self._running = False
        self._ended = True
        if self._cancel_asked:
            self._cancel_asked = False
            self._show_cancelled()
        else:
            self.progress_row.hide()

    def _show_progress(self, text: str, pct: int) -> None:
        self.progress_label.setText(text)
        self.bar.setVisible(True)
        if pct >= 0:
            self.bar.setValue(pct)
        self.cancel_button.setVisible(True)
        self.progress_row.show()

    def _show_cancelled(self) -> None:
        self.progress_label.setText(CANCELLED)
        self.bar.hide()
        self.cancel_button.hide()
        self.progress_row.show()

    def _progress(self, text: str, pct: int) -> None:
        if self._running:
            self._show_progress(text, pct)

    def _estimate(self, channel: str, estimate) -> None:
        if not self.running():
            return
        error = estimate.get("error") if isinstance(estimate, dict) else None
        text = error.get("message", "") if isinstance(error, dict) else (estimate or {}).get("text", "")
        self._estimates[channel] = text
        shown = " | ".join(f"{c}: {t}" for c, t in self._estimates.items())
        self.estimate_label.setText(f"Estimate: {shown}")
        self.estimate_label.show()

    def _busy(self, busy: bool) -> None:
        if busy:
            return
        if self._pending is not None and self._pending == self._win.si.generation:
            return                                   # the estimate's end: its extraction follows
        self._pending = None                         # (another board dropped the run: nothing follows)
        if self._running:
            self._end_run()

    def _failed(self, job: str, error) -> None:
        if job not in ("extract", "extract_estimate"):
            return
        self._pending, self._running, self._cancel_asked = None, False, False
        self.progress_row.hide()
        self.summary.setText(str(error))                 # a service error's with its hint

    def _cancelled(self, job: str) -> None:
        """A run stopped at a cancel (this page's Cancel, or another's while the extraction ran)."""
        if job in ("extract", "extract_estimate") and (self.running() or self._ended):
            self._pending, self._running, self._cancel_asked = None, False, False
            self._show_cancelled()

    # ------------------------------------------------------------------ the result
    def _current(self) -> str:
        if self._name:
            return self._name
        panel = getattr(self._win, "si_panel", None)
        return panel.current_channel() if panel is not None else ""

    def _changed(self, name: str) -> None:
        if name == self._current():
            self.show_channel(name)

    def show_channel(self, name: str) -> None:
        """Show ``name``'s extraction: its verdict and cards, profile, sections, cut and map ("Not solved"
        when it has none)."""
        self._name = name
        self.level_choice.sync()
        si = self._win.si
        r = si.result(name) if name else None
        doc = r.extract_doc if r is not None else None
        if not doc or doc.get("error"):
            error = (doc or {}).get("error")
            self.summary.setText(f"{name}: {error['message']}" if error else NOT_SOLVED)
            self.verdict.show_verdict(None, [])
            self.disclaimer.hide()
            self.target_label.hide()
            self._clear()
            self._show_map(None)
            return
        run_doc = self.run_document()
        lines = SI.disclaimer_lines(run_doc)
        self.disclaimer.setText("\n".join(lines))
        self.disclaimer.setVisible(bool(lines))
        text, fallback = target_text(doc, run_doc)
        self.target_label.setText(text)
        self.target_label.setProperty("role", "warning" if fallback else "muted")
        self.target_label.style().unpolish(self.target_label)
        self.target_label.style().polish(self.target_label)
        self.target_label.setVisible(bool(text))
        verdict, stale = si.verdicts(name)["channel"]
        self.summary.setText(f"{name}: {doc.get('verdict_note', '')}")
        self.verdict.show_verdict(verdict, channel_cards(doc, run_doc), stale)
        if doc is not self._doc or r.held is not self._held:
            self._fill(name, r, doc, run_doc)
        self._show_map(r)

    def run_document(self) -> dict:
        """The whole document of the run the shown extraction comes from (an extraction's, a solve's or a
        sweep's: the controller's ``run_doc``); {} when there is none."""
        r = self._win.si.result(self._current()) if self._current() else None
        return (r.run_doc or {}) if r is not None and r.extract_doc else {}

    def _clear(self) -> None:
        self._doc, self._held, self._keys = None, None, []
        self.table.setRowCount(0)
        self.route_box.blockSignals(True)
        self.route_box.clear()
        self.route_box.blockSignals(False)
        self.profile_figure.clear()
        self.profile_canvas.draw_idle()
        self._draw_cut(None)
        self.details.clear()
        self.notes.clear()
        self.assumptions_button.setText("Assumptions (0)")
        self.export_button.setEnabled(False)

    def _fill(self, name: str, r, doc: dict, run_doc: dict) -> None:
        """The table, the profile, the details and the notes of a new result (the row and route chosen
        are kept when the new result has them)."""
        chosen, route = self.selected_section(), self.route_box.currentText()
        self._doc, self._held = doc, r.held
        secs = sections(doc)
        self._keys = [(leg["index"], s["index"]) for leg, s in secs]
        target = is_target(run_doc)
        self.table.setHorizontalHeaderLabels([self.TARGET_HEADERS.get(h, h) if target else h
                                              for h in self.COLUMNS])
        self.table.setColumnHidden(self.COLUMNS.index("Cell"), not any(s.get("cell") for _, s in secs))
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setRowCount(len(secs))
        verdict_col = self.COLUMNS.index("Verdict")
        for row, (leg, s) in enumerate(secs):
            for col, text in enumerate(section_row(leg, s)):
                item = QTableWidgetItem(text)
                item.setToolTip(str(s.get("error_text", "")))
                if col == 0:
                    item.setData(Qt.UserRole, (leg["index"], s["index"]))
                if col == verdict_col and s.get("verdict") in BADGE_WORDS:
                    item.setData(BADGE_ROLE, badge(s["verdict"]))
                self.table.setItem(row, col, item)
        self.table.resizeColumnsToContents()
        self.table.blockSignals(False)
        self.route_box.blockSignals(True)
        self.route_box.clear()
        ch = r.held.extractions.get(name)
        for i, rt in enumerate(ch.routes if ch is not None else []):
            self.route_box.addItem(SI.route_name(rt), i)
        if route and self.route_box.findText(route) >= 0:
            self.route_box.setCurrentIndex(self.route_box.findText(route))
        self.route_box.blockSignals(False)
        self._draw_profile()
        self.details.setPlainText("\n".join(detail_lines(doc)))
        assumptions = list(run_doc.get("assumptions") or doc.get("assumptions", []))
        warnings = list(run_doc.get("warnings") or doc.get("warnings", []))
        self.assumptions_button.setText(f"Assumptions ({len(assumptions)})")
        self.notes.setPlainText("\n".join([*(f"warning: {w}" for w in warnings), *assumptions]))
        self.export_button.setEnabled(True)
        if chosen in self._keys:
            self.table.selectRow(self._keys.index(chosen))
        else:
            self._draw_cut(None)

    def section_keys(self) -> List[Key]:
        """The table's rows as (leg, section index), in order."""
        return [tuple(self.table.item(row, 0).data(Qt.UserRole)) for row in range(self.table.rowCount())]

    def selected_section(self) -> Optional[Tuple[int, int]]:
        """The section chosen in the table, (leg, segment index); None when none."""
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        return tuple(item.data(Qt.UserRole)) if item is not None else None

    def _row_selected(self) -> None:
        key = self.selected_section()
        self._draw_cut(key)
        if self.map is not None:
            self.map.mark_section(key)

    def _redraw(self) -> None:
        if self._doc is not None:
            self._draw_profile()
            self._draw_cut(self.selected_section())

    def _draw_profile(self) -> None:
        self.profile_figure.clear()
        self.cell_bands = []
        r = self._win.si.result(self._current()) if self._current() else None
        ch = r.held.extractions.get(self._current()) if r is not None else None
        i = self.route_box.currentData()
        if ch is not None and i is not None and 0 <= int(i) < len(ch.routes):
            with theme.plotting():                    # on screen in the theme; the PNG on disk stays light
                ax = self.profile_figure.add_subplot(1, 1, 1)
                SI.draw_z_profile(ax, ch, ch.routes[int(i)])
                self.cell_bands = cell_bands(ch, ch.routes[int(i)])
                for lo_mm, hi_mm, lo, hi in self.cell_bands:
                    ax.fill_between([lo_mm, hi_mm], [lo, lo], [hi, hi], color=theme.color("accent"),
                                    alpha=0.18, lw=0)
                if self.cell_bands:
                    ax.set_title(f"{ax.get_title()} (rise-time cells, ± stated error)", fontsize=9)
                # the limits named in the legend, not on the plot: their words met a part's
                for text in [t for t in ax.texts if t.get_text().startswith("z0_")]:
                    ax.plot([], [], "--", color=text.get_color(), lw=0.9, label=text.get_text())
                    text.remove()
                legend_beside(self.profile_figure, ax, "outside right upper")
            theme.restyle_figure(self.profile_figure)
        self.profile_canvas.draw_idle()

    def _draw_cut(self, key: Optional[Key]) -> None:
        """The cross-section of the cut section ``key`` was solved with; a failed cut's reason instead."""
        self.cut_figure.clear()
        note = "Select a section to see the cut it was solved with"
        if key is not None and self._doc is not None:
            key = tuple(key)
            seg = next((s for leg, s in sections(self._doc) if (leg["index"], s["index"]) == key), None)
            cuts = self._held.cuts.get(self._current(), {}) if self._held is not None else {}
            cut = cuts.get(key)
            reason = failed_reason(seg) if seg is not None else None
            if reason is not None:
                note = reason
            elif cut is None:
                note = "No cut is held for this section"
            else:
                with theme.plotting():
                    ax = self.cut_figure.add_subplot(1, 1, 1)
                    SI.draw_cut(ax, cut)
                    legend_beside(self.cut_figure, ax, "outside lower center", ncols=2)
                theme.restyle_figure(self.cut_figure)
                masks = mask_note(cut.get("masks", []))
                lo, hi = cut["window_mm"]
                note = f"Window {lo:.4g}..{hi:.4g} mm" + (f"; {masks}" if masks else "")
        self.cut_note.setText(note)
        self.cut_canvas.draw_idle()

    # ------------------------------------------------------------------ the map
    def _make_map(self):
        if self.map is None:
            from coppernicus.app.si_map import ChannelMap
            self.map = ChannelMap(self.map_slot)
            self.map.setMinimumHeight(MAP_HEIGHT)
            self.map_slot.layout().insertWidget(0, self.map)
            self.map.pad_picked.connect(self.pick_driver_at)
        return self.map

    def _channel_nets(self) -> List[str]:
        """The nets a picked driver must be on: the new channel's while the SI setup shows one (the driver
        is set on it), else the shown channel's extraction's, else its project entry's (else its name);
        [] when none is known."""
        panel = getattr(self._win, "si_panel", None)
        if panel is not None and panel.draft() is not None:
            return [n for n in panel.draft_nets() if n]
        doc = self._doc or {}
        if doc.get("nets"):
            return [n for n in doc["nets"] if n]
        name = self._current()
        entry = next((c for c in self._win.project.si.channels if c.name == name), None)
        nets = list(entry.nets) if entry is not None and entry.nets else [name]
        return [n for n in nets if n]

    def _pad_outlines(self) -> list:
        """While picking: the pads of the channel's nets, on the board's outer layers."""
        board = self._win.board
        if board is None or not self.pick_button.isChecked():
            return []
        ids = []
        for net in self._channel_nets():
            try:
                ids += [p.id for part in board.parts_on_net(net) for p in board.pads(net, part.ref)]
            except (EngineError, KeyError, ValueError):
                continue
        if not ids:
            return []
        return [("candidate", board.pad_rings(ids, lid)) for lid in sorted(board.outer_layer_ids())]

    def _show_map(self, r) -> None:
        """The board, the channel's sections and the selected one: a stale result's dashed and dimmed while
        the same board is open, none after a board change (its copper may be another board's)."""
        board = self._win.board
        if board is None or (self.map is None and r is None and not self.isVisible()):
            self.map_slot.hide()                     # no VTK view until the page shows or has a result
            return
        view = self._make_map()
        self.map_slot.show()
        stale = r is not None and r.stale
        other_board = r is not None and self._win.si.board_stale(self._current())
        polylines = {}
        if r is not None and not other_board and self._doc is not None:
            from coppernicus.app.si_map import section_polylines
            polylines = section_polylines(r.held.walks.get(self._current(), {}), self._doc.get("legs", []))
        fresh = self._map_board is not board
        self._map_board = board
        view.show_channel(board.outline(), polylines, self.selected_section(), self._pad_outlines(),
                          fit=fresh, stale=stale)
        self.map_stale.setText(MAP_BOARD_STALE if other_board else MAP_STALE)
        self.map_stale.setVisible(stale)

    def _pick_toggled(self, on: bool) -> None:
        if self._win.board is None:
            return
        view = self._make_map()
        view.set_click_mode("pick" if on else None)
        self.map_note.setText("Click a pad of the channel's nets: it becomes the driver" if on else "")
        r = self._win.si.result(self._current()) if self._current() else None
        self._show_map(r)

    def pick_driver_at(self, x: float, y: float) -> str:
        """The driver from the pad at board point (x, y) mm, if it is on the channel's nets; returns the
        message (also on the status bar)."""
        board = self._win.board
        if board is None or not self.pick_button.isChecked():
            return ""
        hit = board.pad_at(x, y)
        nets = self._channel_nets()
        if not nets:
            msg = "Choose the channel's net first (a channel in the SI setup, or New channel from a net)"
        elif hit is None:
            msg = f"No pad at ({x:.2f}, {y:.2f}) mm"
        elif not hit.net or hit.net not in nets:
            msg = f"{hit.ref or 'pad'}.{hit.pin} is on {hit.net or 'no net'}, not on {' / '.join(nets)}"
        elif not hit.ref:
            msg = f"The pad at ({x:.2f}, {y:.2f}) mm belongs to no part"
        else:
            pin = f"{hit.ref}.{hit.pin}"
            setter = getattr(getattr(self._win, "si_panel", None), "set_driver", None)
            if callable(setter):
                setter(pin)
            self.driver_picked.emit(pin)
            msg = f"Driver: {pin} (confirm it in the SI setup)"
            self.pick_button.setChecked(False)
        self.map_note.setText(msg)
        self._win.statusBar().showMessage(msg)
        return msg

    # ------------------------------------------------------------------ export
    def export_sources(self) -> List[Path]:
        """The shown extraction's own files (its run's summary JSON, CSV and Z0 PNG), those on disk."""
        r = self._win.si.result(self._current()) if self._current() else None
        if r is None or not r.extract_doc:
            return []
        doc, run_doc = r.extract_doc, self.run_document()
        names: Sequence[Any] = [run_doc.get("summary_file"), doc.get("csv_file"), doc.get("png_file")]
        if r.solve_doc is not None and r.solve_doc.get("extraction") is doc:
            names = list(names) + [r.solve_doc.get("z0_png")]
        return [Path(n) for n in dict.fromkeys(n for n in names if n) if Path(n).is_file()]

    def export_files(self, folder) -> List[Path]:
        """Copy :meth:`export_sources` into ``folder``, as they are; returns the copies."""
        folder = Path(folder)
        return [Path(shutil.copy2(src, folder / src.name)) for src in self.export_sources()]

    def export_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Export the channel's files to")
        if not folder or not overwrite_ok(self, folder, [p.name for p in self.export_sources()]):
            return
        try:
            copied = self.export_files(folder)
        except OSError as e:
            self._win.statusBar().showMessage(f"Export failed: {e}")
            return
        self._win.statusBar().showMessage(f"Exported {len(copied)} file(s) to {folder}: "
                                          + ", ".join(p.name for p in copied))
