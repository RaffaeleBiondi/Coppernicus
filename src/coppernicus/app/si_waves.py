"""The Waveforms page of the Signal integrity group (0.6.x Task 2.4, spec D8, D9, D10): Solve SI and its
results, and the sweeps. No board map.

- **Solve SI** (the SI setup's foot, the toolbar, :meth:`SiWavesPage.solve`): every channel at the
  controller's level. The service's estimates come first, as it says them (the extraction's, then the
  transient's), and stay under the progress line and the percent bar while it runs; Cancel stops at the
  service's next check. A solve the service refuses as too large (``solve_too_large``: over this machine's
  memory or the run budget) asks "Solve anyway?" with the estimate's own text, as the Impedance page does;
  Yes solves again with ``confirm_large``.
- **The page** shows the channel chosen in the SI setup, from one run (:func:`shown_run`: its solve, else
  its sweep's reference run; the run is named): its numbers, tables and waveforms all come from that run,
  even after a sweep of the same setup held its own reference waves. The badge (the controller's: never PASS
  or FAIL at the super quick level, whose disclaimer then heads the page), the verdict line and cards (the
  worst receiver item, the accuracy of each corner and of the extraction, the unmodelled loss, the Z0
  verdict), one panel per probe (``draw_waves``; the corners overlaid or one chosen) with a hover readout
  (:mod:`coppernicus.app.si_plot`), the measurements and delays per probe and corner, every verdict with its
  source (the IBIS file, model and keyword; the JESD8 preset; or "your limit"), and each item not judged
  with its reason and what would judge it.
- **Run sweep** (enabled when the channel defines a sweep kind) runs the chosen kinds: an overlay per kind
  (``draw_sweep_waves``), the comparison table (the document's ``sweep_comparison`` rows), the items that
  decide its verdict (with ``sweep_where``), the runs not run and why. A sweep cancelled after a finished
  run keeps the finished runs, as the service does (its document says so).
- **Export…** copies the run's own files from the controller's folder (the solve's JSON, waveform CSV and
  PNGs; the sweep's JSON, CSVs and PNGs) and the HTML report the command line's ``--html`` writes, made from
  the same document by the same function, under the same name.

Every number and word comes from the service's documents, formatted as the HTML report formats it.
"""

from __future__ import annotations

import html
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from coppernicus.app.si_channel import NOT_SOLVED, overwrite_ok
from coppernicus.app.si_plot import WavePlot
from coppernicus.app.verdict import CardData, VerdictHeader
from coppernicus.si_verdicts import NO_THRESHOLDS_REASON, NOT_ARRIVED_REASON, NOT_SETTLED_REASON
from coppernicus.signal_integrity import (
    SUPER_QUICK_DISCLAIMER,
    SUPER_QUICK_REASON,
    mode_lines,
    ranked_key,
    ranked_keys,
    sweep_where,
    target_lines,
    z0_entries,
)

JOBS = ("solve", "sweep")                 # the controller's jobs this page runs and follows
ALL_CORNERS = "All corners"
SOLVE_TOO_LARGE = "solve_too_large"       # coppernicus.service.errors.SOLVE_TOO_LARGE
#: The estimates said before a transient (si solve: per channel; si sweep: the whole sweep's, then revised).
TRANSIENT_STAGES = ("transient", "sweep", "sweep_revised")
ASK_TITLE = "This solve could exceed the memory"
ASK_TAIL = ("Solve anyway? It could make this computer swap or run for a long time; a slower edge or a "
            "shorter stimulus lowers it.")

MEASURE_COLUMNS = ("Corner", "Probe", "Role", "Edge", "Arrived", "Settled")
DELAY_COLUMNS = ("Corner", "Receiver", "Edge", "50 % (ps)", "to the threshold, first (ps)", "last (ps)")
VERDICT_COLUMNS = ("Corner", "Probe", "Edge", "Item", "Value", "Limit", "Verdict", "Source", "Reason")
NOT_JUDGED_COLUMNS = ("Check", "Corner", "Where", "Item", "Reason", "What would judge it")
DECIDING_COLUMNS = ("Run", "Where", "Check", "Item", "Verdict", "Reason")

_NO_LIMIT = re.compile(r"no limit set \((limits\.[A-Za-z0-9_]+)\)")


# ---------------------------------------------------------------------- pure (no window)

def num(x: Any, fmt: str = ".4g", scale: float = 1.0) -> str:
    """A value as the HTML report's tables write it: "–" when there is none."""
    return "–" if x is None else format(x * scale, fmt)


def verdict_word(v: Any) -> str:
    """A verdict as the HTML report's tables write it: PASS, FAIL, NOT JUDGED."""
    return str(v or "").upper().replace("_", " ")


def source_text(source: Optional[Dict[str, Any]]) -> str:
    """Where a limit or threshold comes from: the IBIS file, model and keyword (and column), the JESD8
    preset with its citation, as the document says them; a limit the user set is "your limit (its key)"."""
    if not source:
        return ""
    if source.get("kind") == "user":
        return f"your limit ({source.get('key', '')})"
    return str(source.get("text", ""))


def what_would_judge(entry: Dict[str, Any]) -> str:
    """What would judge an item not judged, from the service's own reason for it ("" when its reason is not
    one of them: the reason then says it alone)."""
    reason = str(entry.get("reason") or "")
    if reason.startswith(SUPER_QUICK_REASON):
        return "a run at the quick or the full level: the super quick level gives no verdict"
    if reason.startswith(NO_THRESHOLDS_REASON):
        return ("input thresholds for the receiver: its IBIS model's Vinh/Vinl, a JESD8 preset or your "
                "vinl_v/vinh_v")
    if NOT_ARRIVED_REASON in reason:
        return "a longer simulation window (the last edge), or the edges further apart"
    if NOT_SETTLED_REASON in reason or "no settled level" in reason:
        return "a longer simulation window (the stimulus' stop time), so that the edge settles"
    m = _NO_LIMIT.search(reason)
    if m:
        return f"a limit: {m.group(1)}"
    if "straddles z0_" in reason:
        return "a smaller extraction error (the full level, or a lower quick target)"
    if reason.startswith("no Z0 (no reference)"):
        return "a reference net under the section"
    if "no reliable estimate" in reason:
        return "a reliable extraction estimate (the full level)"
    return ""


def first_corner(ch: Dict[str, Any]) -> Dict[str, Any]:
    return next(iter((ch.get("corners") or {}).values()), {})


def probe_roles(ch: Dict[str, Any]) -> Dict[str, str]:
    """Each probe's role (driver, receiver, observed) in the channel's document."""
    return {pin: str(p.get("role", "")) for pin, p in (first_corner(ch).get("probes") or {}).items()}


def measure_rows(ch: Dict[str, Any]) -> List[List[str]]:
    """The measurements per corner, probe and edge, as the HTML report's table
    (``report.SI_MEASURE_KEYS``)."""
    from coppernicus.report import SI_MEASURE_KEYS
    rows = []
    for corner, c in (ch.get("corners") or {}).items():
        for pin, probe in (c.get("probes") or {}).items():
            for k, m in enumerate(probe.get("edges", [])):
                direction = (m.get("edge") or {}).get("direction")
                rows.append([corner, pin, str(probe.get("role", "")), f"{k} ({direction})",
                             "yes" if m.get("arrived", True) else "no", "yes" if m.get("settled") else "no",
                             *[num(m.get(key), ".4g", scale) for key, _, scale, _ in SI_MEASURE_KEYS]])
    return rows


def delay_rows(ch: Dict[str, Any]) -> List[List[str]]:
    return [[corner, str(d.get("receiver")), str(d.get("edge_index")), num(d.get("delay_50_s"), ".4g", 1e12),
             num(d.get("delay_threshold_first_s"), ".4g", 1e12),
             num(d.get("delay_threshold_last_s"), ".4g", 1e12)]
            for corner, c in (ch.get("corners") or {}).items() for d in c.get("delays", [])]


def verdict_rows(ch: Dict[str, Any]) -> List[List[str]]:
    """Every verdict entry: the Z0 sections that decide the verdict, then each corner's waveform items
    (the merely ranked ones are in the measurements, as in the HTML report), each with its source."""
    rows = [["", str(x.get("item")), "", "z0_ohm", num(x.get("z_ohm")), num(x.get("limit_ohm")),
             verdict_word(x.get("verdict")), source_text(x.get("source")), str(x.get("reason") or "")]
            for x in z0_entries(ch)]
    for corner, c in (ch.get("corners") or {}).items():
        skip = ranked_keys(c)
        for v in c.get("verdicts", []):
            if ranked_key(v) in skip:
                continue
            rows.append([corner, str(v.get("probe")), f"{v.get('edge_index')} ({v.get('edge')})",
                         str(v.get("item")), num(v.get("value")), num(v.get("limit")),
                         verdict_word(v.get("verdict")), source_text(v.get("source")),
                         str(v.get("reason") or "")])
    return rows


def not_judged_rows(ch: Dict[str, Any]) -> List[List[str]]:
    """Each item that holds the verdict back, with its reason and what would judge it; a channel the
    service could not solve (an IBIS file not in the library) with its message and hint."""
    if "error" in ch:
        e = ch["error"] or {}
        return [["model", "", "", str(e.get("code", "")), str(e.get("message", "")), str(e.get("hint", ""))]]
    rows = []
    for x in ch.get("not_judged", []):
        if x.get("check") == "z0":
            where, item = str(x.get("item")), "z0_ohm"
        else:
            where = f"{x.get('probe')} edge {x.get('edge_index')} ({x.get('edge')})"
            item = str(x.get("item"))
        rows.append([str(x.get("check", "")), str(x.get("corner", "")), where, item,
                     str(x.get("reason") or ""), what_would_judge(x)])
    return rows


def waves_cards(ch: Dict[str, Any]) -> List[CardData]:
    """The cards of a solved channel: the worst receiver item (a failed one, else one not judged; when
    every item is within its limit, how many were judged), the accuracy (each corner's timestep error and
    its share of the swing, the extraction error: reported, never a fail), the unmodelled loss when it is
    estimated, and the Z0 verdict."""
    cards: List[CardData] = []
    wave = [x for x in ch.get("failed", []) if x.get("check") == "waveform"]
    held = [x for x in ch.get("not_judged", []) if x.get("check") == "waveform"]
    if wave or held:
        x = (wave or held)[0]
        where = f"{x.get('probe')} edge {x.get('edge_index')} ({x.get('edge')}), corner {x.get('corner')}"
        if wave:
            detail = f"{where}: limit {num(x.get('limit'))}, {source_text(x.get('source'))}"
            cards.append(CardData("Worst receiver item", f"{x.get('item')} {num(x.get('value'))}", detail,
                                  "fail"))
        else:
            cards.append(CardData("Worst receiver item", f"{x.get('item')}: not judged",
                                  f"{where}: {x.get('reason') or ''}"))
    else:
        roles = probe_roles(ch)
        judged = [v for c in (ch.get("corners") or {}).values() for v in c.get("verdicts", [])
                  if v.get("verdict") == "pass" and roles.get(v.get("probe"), "receiver") == "receiver"]
        if judged:
            cards.append(CardData("Receiver items", f"{len(judged)} within their limits",
                                  "every item with a limit or threshold, at every corner"))
        else:
            cards.append(CardData("Receiver items", "none judged",
                                  "no limit or threshold set: the measurements are ranked"))
    corners = ch.get("corners") or {}
    if corners:
        acc = {name: c.get("accuracy") or {} for name, c in corners.items()}
        worst = max(acc.items(), key=lambda kv: (kv[1].get("timestep_err_pct_of_swing") is not None,
                                                 kv[1].get("timestep_err_pct_of_swing") or 0.0))
        a = worst[1]
        parts = [f"{name} {num(x.get('timestep_err_v'), '.3g', 1e3)} mV = "
                 f"{num(x.get('timestep_err_pct_of_swing'), '.3g')} %" for name, x in acc.items()]
        errs = [x["extraction_err_pct"] for x in acc.values() if x.get("extraction_err_pct") is not None]
        ext = max(errs) if errs else None                 # none: the super quick level gives no estimate
        above = [name for name, x in acc.items() if not x.get("within_target", True)]
        above_at = f", above at {', '.join(above)}" if above else ""
        over = [name for name, x in acc.items() if x.get("within_budget") is False]   # the target's cells
        detail = (f"timestep error {'; '.join(parts)} of the swing (target "
                  f"{num(a.get('target_pct_of_swing'), 'g')} %{above_at}); extraction error "
                  f"{num(ext, '.3g')} %")
        if "segmentation_err_pct_of_swing" in a:            # the accuracy target's cells (si_text's words)
            detail += (f"; cells' waveform term {num(a.get('segmentation_err_pct_of_swing'), '.3g')} % (with "
                       f"the step error, {'ABOVE' if over else 'within'} the "
                       f"{num(a.get('waveform_budget_pct_of_swing'), 'g')} % budget)")
        detail += ". Reported, never a fail"
        cards.append(CardData("Accuracy", f"{num(a.get('timestep_err_pct_of_swing'), '.3g')} % of the swing",
                              detail, "attention" if above or over else ""))
    loss = ch.get("loss") or {}
    if loss.get("estimated"):
        detail = (f"at {num(loss.get('f_k_hz'), '.3g', 1e-9)} GHz, up to "
                  f"{num(loss.get('lost_upper_pct'), '.3g')} % (accuracy warning above "
                  f"{num(loss.get('threshold_pct'), 'g')} %)")
        if loss.get("warn"):
            detail += ": WARNING, results optimistic; verdicts unchanged"
        cards.append(CardData("Unmodelled loss", f"{num(loss.get('lost_pct'), '.3g')} %", detail,
                              "attention" if loss.get("warn") else ""))
    z0 = ch.get("z0_verdict")
    if z0:
        n_fail = sum(1 for x in ch.get("failed", []) if x.get("check") == "z0")
        n_held = sum(1 for x in ch.get("not_judged", []) if x.get("check") == "z0")
        detail = ", ".join(t for t in (f"{n_fail} section(s) failed" if n_fail else "",
                                       f"{n_held} not judged" if n_held else "") if t)
        cards.append(CardData("Z0", str(z0).replace("_", " "),
                              detail or "the sections, as Extract lines judges them",
                              "fail" if z0 == "fail" else ""))
    return cards[:VerdictHeader.MAX_CARDS]


def summary_line(name: str, ch: Dict[str, Any]) -> str:
    """The verdict line: the channel's Z0 and waveform verdicts and its stimulus (as ``si solve``'s text)."""
    st = ch.get("stimulus") or {}
    z0, wf = (str(ch.get(k) or "").replace("_", " ") for k in ("z0_verdict", "waveform_verdict"))
    verdict = verdict_word(ch.get("verdict")).lower() or "solved"
    return (f"{name}: {verdict} (Z0 {z0}, waveforms {wf}); stimulus "
            f"{st.get('kind')}, t_r {num(st.get('t_r_s'), '.4g', 1e12)} ps, window "
            f"{num(st.get('window_stop_s'), '.4g', 1e9)} ns")


def reference_run(sweep: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A sweep's reference run: the nominal when it was solved, else the first solved run."""
    runs = [r for r in sweep.get("runs", []) if isinstance(r.get("channel"), dict)]
    return next((r for r in runs if r.get("kind") == "nominal"), runs[0] if runs else None)


def deciding_rows(sweep: Dict[str, Any]) -> List[List[str]]:
    """The items that decide a sweep's verdict: each run's error, failed and not judged item, where it is."""
    rows = [[str(x.get("run")), "", "run", str(x.get("code")), "ERROR", str(x.get("message"))]
            for x in sweep.get("errors", [])]
    for tag, items in (("FAIL", sweep.get("failed", [])), ("NOT JUDGED", sweep.get("not_judged", []))):
        for x in items:
            item = " ".join(str(v) for v in (x.get("probe"), x.get("item")) if v)
            rows.append([str(x.get("run")), sweep_where(x), str(x.get("check", "")), item, tag,
                         str(x.get("reason") or "")])
    return rows


def comparison_rows(sweep: Dict[str, Any]) -> List[List[str]]:
    """The sweep's comparison (its ``sweep_comparison`` rows), per run, corner, probe and edge."""
    from coppernicus.report import SI_SWEEP_KEYS
    return [[str(r.get("run")), str(r.get("kind")), str(r.get("corner")), str(r.get("probe")),
             str(r.get("role")), f"{r.get('edge_index')} ({r.get('direction')})",
             *[num(r.get(key), ".4g", scale) for key, _, scale, _ in SI_SWEEP_KEYS],
             verdict_word(r.get("verdict"))]
            for r in sweep.get("comparison", [])]


def comparison_columns() -> List[str]:
    from coppernicus.report import SI_SWEEP_KEYS
    return ["Run", "Kind", "Corner", "Probe", "Role", "Edge",
            *[f"{label} ({unit})" for _, label, _, unit in SI_SWEEP_KEYS], "Run verdict"]


def defined_kinds(project, channel: str) -> List[str]:
    """The sweep kinds the project defines for ``channel`` (the service's own rule), none when it has no
    such channel."""
    from coppernicus.service.si_sweep import _defined
    ch = next((c for c in project.si.channels if c.name == channel), None)
    if ch is None:
        return []
    try:
        return list(_defined(project, ch))
    except Exception:                                     # noqa: BLE001 - a half-edited channel: none
        return []


class ShownRun(NamedTuple):
    """The run the page shows: its name (``label``), the channel's entry (``main``), the run's whole
    document (``top``) and its waveforms (``waves``: :class:`~coppernicus.app.si_controller.SiRunWaves`,
    None when it drew none)."""
    label: str
    main: Dict[str, Any]
    top: Dict[str, Any]
    waves: Any


def shown_run(name: str, r) -> Optional[ShownRun]:
    """The run the page shows of a channel's result ``r``: its solve, else its sweep's reference run; each
    one's own entry, document and waveforms (never one run's numbers with another's waves). None when
    neither."""
    if r is None:
        return None
    if r.solve_doc is not None:
        return ShownRun("Solve SI", r.solve_doc, r.solve_run_doc or {}, r.run_waves.get("solve"))
    if r.sweep_doc is not None:
        ref = reference_run(r.sweep_doc)
        if ref is None:
            failed = r.sweep_doc.get("error") or {"message": r.sweep_doc.get("verdict_note", "")}
            return ShownRun("the sweep", {"name": name, "error": failed}, r.sweep_doc, None)
        return ShownRun(f"the sweep's reference run ({ref.get('label')})", ref["channel"], r.sweep_doc,
                        r.run_waves.get("sweep"))
    return None


def _over(estimate: Dict[str, Any]) -> bool:
    """An estimate said over this machine's memory or the run budget (si solve's per channel, si sweep's
    per run)."""
    t = estimate.get("transient") or {}
    total = estimate.get("total") or {}
    return bool(t.get("exceeds_memory") or t.get("exceeds_steps") or total.get("runs_over_budget"))


def _table(columns: Sequence[str]) -> QTableWidget:
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(list(columns))
    t.verticalHeader().setVisible(False)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)
    t.setWordWrap(False)
    t.setMinimumHeight(80)
    return t


def _fill(table: QTableWidget, rows: Sequence[Sequence[str]]) -> None:
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            item = QTableWidgetItem(str(text))
            item.setToolTip(str(text) if len(str(text)) > 40 else "")
            table.setItem(r, c, item)


def _muted(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setProperty("role", "muted")
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return label


def _scrolled(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidget(widget)
    area.setWidgetResizable(True)
    area.setFrameShape(QScrollArea.NoFrame)
    return area


# ---------------------------------------------------------------------- the page

class SiWavesPage(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self._win = window
        self._name = ""
        self._shown: Tuple[Any, ...] = ()               # the documents and held data drawn (by identity)
        self._estimates: List[Tuple[str, str, Dict[str, Any]]] = []   # (stage, text, estimate) said
        self._last: Optional[Tuple[str, Dict[str, Any], bool]] = None   # job, arguments, confirmed
        self._following = False                          # a run of this page is in flight
        self._kinds: List[str] = []

        self.disclaimer = QLabel()
        self.disclaimer.setWordWrap(True)
        self.disclaimer.setProperty("role", "warning")
        self.disclaimer.hide()
        self.summary = QLabel(NOT_SOLVED)
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.RichText)        # every text set is escaped HTML (lines: <br>)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.verdict = VerdictHeader(self.summary)
        self.channels_line = _muted()                   # every channel's verdict, with more than one
        self.channels_line.hide()
        # the run: its progress line, percent and Cancel, then the estimates said before it
        self.progress_text = _muted()
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(True)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setToolTip("Stop the run at the service's next check (the results stay as they "
                                      "were)")
        self.cancel_button.clicked.connect(self._cancel)
        self.estimate_label = _muted()
        run = QHBoxLayout()
        run.addWidget(self.progress_text, 1)
        run.addWidget(self.progress_bar)
        run.addWidget(self.cancel_button)
        self.progress_bar.hide()
        self.cancel_button.hide()
        # the controls: the corner shown, the sweep's kinds and its run, Export
        self.corner_box = QComboBox()
        self.corner_box.setToolTip("The corners overlaid, or one corner alone")
        self.corner_box.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.corner_box.currentIndexChanged.connect(lambda *_: self._draw_waves())
        self.kinds_row = QHBoxLayout()
        self.kinds_row.setContentsMargins(0, 0, 0, 0)
        self.kind_checks: Dict[str, QCheckBox] = {}
        self.sweep_button = QPushButton("Run sweep")
        self.sweep_button.setToolTip("Solve the channel once per sweep value of the kinds ticked, one kind "
                                     "at a time around the nominal (set the values in the SI setup's Sweep "
                                     "tab)")
        self.sweep_button.clicked.connect(self.run_sweep)
        self.sweep_button.setEnabled(False)
        self.export_button = QPushButton("Export…")
        self.export_button.setToolTip("Copy this run's files (JSON, CSV, PNG) and its HTML report to a "
                                      "folder")
        self.export_button.clicked.connect(self._export_dialog)
        self.export_button.setEnabled(False)
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Corner"))
        controls.addWidget(self.corner_box)
        controls.addStretch(1)
        kinds = QWidget()
        kinds.setLayout(self.kinds_row)
        controls.addWidget(kinds)
        controls.addWidget(self.sweep_button)
        controls.addWidget(self.export_button)

        # the results, one tab each
        self.plot = WavePlot()
        self.measure_table = _table(self._measure_columns())
        self.delay_table = _table(DELAY_COLUMNS)
        self.verdict_table = _table(VERDICT_COLUMNS)
        self.not_judged_table = _table(NOT_JUDGED_COLUMNS)
        self.sweep_note = _muted("No sweep run yet.")
        self.overlay_kind = QComboBox()
        self.overlay_kind.setToolTip("The kind whose runs are overlaid on the nominal")
        self.overlay_kind.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.overlay_kind.currentIndexChanged.connect(lambda *_: self._draw_sweep())
        self.sweep_plot = WavePlot()
        self.comparison_table = _table(comparison_columns())
        self.deciding_table = _table(DECIDING_COLUMNS)
        self.notes = QPlainTextEdit(readOnly=True)
        self.tabs = QTabWidget()
        self.tabs.addTab(_scrolled(self.plot), "Waveforms")
        measures = QWidget()
        ml = QVBoxLayout(measures)
        ml.addWidget(self.measure_table, 2)
        ml.addWidget(QLabel("Delays, pad to pad"))
        ml.addWidget(self.delay_table, 1)
        self.tabs.addTab(measures, "Measurements")
        verdicts = QWidget()
        vl = QVBoxLayout(verdicts)
        vl.addWidget(_muted("Every item judged, with the source of its limit or threshold; the items "
                            "nothing judges (no limit) are ranked in the measurements. The unit is in each "
                            "item's name."))
        vl.addWidget(self.verdict_table, 1)
        self.tabs.addTab(verdicts, "Verdicts")
        held = QWidget()
        hl = QVBoxLayout(held)
        hl.addWidget(_muted("Not judged is an answer, never a pass: each item that holds the verdict back, "
                            "why, and what would judge it."))
        hl.addWidget(self.not_judged_table, 1)
        self.tabs.addTab(held, "Not judged")
        sweep = QWidget()
        sl = QVBoxLayout(sweep)
        sl.addWidget(self.sweep_note)
        row = QHBoxLayout()
        row.addWidget(QLabel("Overlay of"))
        row.addWidget(self.overlay_kind)
        row.addStretch(1)
        sl.addLayout(row)
        sl.addWidget(self.sweep_plot, 3)
        sl.addWidget(QLabel("Comparison, per run, corner, probe and edge"))
        sl.addWidget(self.comparison_table, 2)
        sl.addWidget(QLabel("Items that decide the sweep's verdict"))
        sl.addWidget(self.deciding_table, 1)
        self.tabs.addTab(_scrolled(sweep), "Sweep")
        self.tabs.addTab(self.notes, "Notes")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self.disclaimer)
        layout.addWidget(self.verdict)
        layout.addWidget(self.channels_line)
        layout.addLayout(run)
        layout.addWidget(self.estimate_label)
        layout.addLayout(controls)
        layout.addWidget(self.tabs, 1)

        si = window.si
        for signal in (si.extraction_changed, si.solve_changed, si.sweep_changed):
            # an extraction of another setup replaces the whole result: its solve goes too
            signal.connect(lambda name: name == self._name and self.show_channel(name))
        si.failed.connect(self._failed)
        si.cancelled.connect(self._cancelled)
        si.progress.connect(self._progress)
        si.estimate.connect(self._estimate)
        si.busy_changed.connect(self._busy)
        panel = getattr(window, "si_panel", None)
        if panel is not None:
            panel.setup_changed.connect(lambda: self._update_kinds())

    @staticmethod
    def _measure_columns() -> List[str]:
        from coppernicus.report import SI_MEASURE_KEYS
        return [*MEASURE_COLUMNS, *[f"{label} ({unit})" for _, label, _, unit in SI_MEASURE_KEYS]]

    def set_channels_line(self, text: str) -> None:
        """Every channel's verdict (the window's, with the navigator's badges); hidden when ""."""
        self.channels_line.setText(text)
        self.channels_line.setVisible(bool(text))

    # ------------------------------------------------------------------ showing a result
    def show_channel(self, name: str) -> None:
        """Show ``name``'s solve (or, before one, its sweep's reference run): "Not solved" when neither."""
        self._name = name
        self._update_kinds()
        r = self._win.si.result(name) if name else None
        run = shown_run(name, r)
        if run is None:
            self._clear()
            return
        verdict, stale = self._win.si.verdicts(name)["waveforms"]
        error = run.main.get("error") if isinstance(run.main, dict) else None
        key = (r.solve_doc, r.sweep_doc, r.held, run.waves, r.run_waves.get("sweep"))
        if not (len(self._shown) == len(key) and all(a is b for a, b in zip(key, self._shown))):
            self._shown = key
            self._show_result(name, r, run)
        cards = [] if error else waves_cards(run.main)
        self.verdict.show_verdict(verdict, cards, stale)
        self.export_button.setEnabled(not error)

    def _clear(self) -> None:
        self._shown = ()
        self.summary.setText(NOT_SOLVED)
        self.verdict.show_verdict(None, [])
        self.disclaimer.hide()
        self.plot.clear()
        self.sweep_plot.clear()
        self.corner_box.blockSignals(True)
        self.corner_box.clear()
        self.corner_box.blockSignals(False)
        self.overlay_kind.blockSignals(True)
        self.overlay_kind.clear()
        self.overlay_kind.blockSignals(False)
        for table in (self.measure_table, self.delay_table, self.verdict_table, self.not_judged_table,
                      self.comparison_table, self.deciding_table):
            table.setRowCount(0)
        self._count_tabs()
        self.sweep_note.setText("No sweep run yet.")
        self.notes.setPlainText("")
        self.export_button.setEnabled(False)

    def _count_tabs(self) -> None:
        """The verdicts' and the items not judged's tabs say how many rows they hold."""
        for table, title in ((self.verdict_table, "Verdicts"), (self.not_judged_table, "Not judged")):
            index = self.tabs.indexOf(table.parentWidget())
            n = table.rowCount()
            self.tabs.setTabText(index, f"{title} ({n})" if self._shown else title)

    def _show_result(self, name: str, r, run: ShownRun) -> None:
        main, top = run.main, run.top
        super_quick = r.level == "super_quick" or bool(top.get("super_quick"))
        disclaimer = top.get("disclaimer") or (SUPER_QUICK_DISCLAIMER if super_quick else "")
        self.disclaimer.setText(disclaimer)
        self.disclaimer.setVisible(bool(disclaimer))
        error = main.get("error")
        if error:
            self.summary.setText(html.escape(f"{name}: {error.get('message', '')}"
                                             + (f" ({error['hint']})" if error.get("hint") else "")))
        else:
            lines = [summary_line(name, main)] + mode_lines(top) \
                + target_lines(main.get("extraction") or {}, indent="")     # the accuracy target's line
            if r.solve_doc is None:
                lines.append(f"Shown: {run.label} (Solve SI for the channel alone).")
            elif r.sweep_doc is not None:
                lines.append(f"Shown: the {run.label} run; the sweep is in its own tab.")
            self.summary.setText("<br>".join(html.escape(x) for x in lines))
        _fill(self.measure_table, [] if error else measure_rows(main))
        _fill(self.delay_table, [] if error else delay_rows(main))
        _fill(self.verdict_table, [] if error else verdict_rows(main))
        _fill(self.not_judged_table, not_judged_rows(main))
        self._count_tabs()
        waves = run.waves.waves if run.waves is not None else []
        corners = [w.corner for w in waves]
        self.corner_box.blockSignals(True)
        chosen = self.corner_box.currentText()
        self.corner_box.clear()
        self.corner_box.addItems([ALL_CORNERS, *corners] if len(corners) > 1 else corners)
        if chosen in corners:
            self.corner_box.setCurrentText(chosen)
        self.corner_box.blockSignals(False)
        self._draw_waves()
        self._show_sweep(name, r)
        notes = [f"warning: {w}" for w in top.get("warnings", [])] + list(top.get("assumptions", []))
        self.notes.setPlainText("\n".join(notes))

    def _draw_waves(self) -> None:
        r = self._win.si.result(self._name) if self._name else None
        run = shown_run(self._name, r)
        held = run.waves if run is not None else None
        waves = held.waves if held is not None else []
        if not waves:
            self.plot.clear()
            return
        chosen = self.corner_box.currentText()
        shown = [w for w in waves if w.corner == chosen] if chosen not in ("", ALL_CORNERS) else list(waves)
        self.plot.show_waves(shown or list(waves), held.thresholds, title=self._name, levels=held.levels,
                             roles=probe_roles(run.main))

    def _show_sweep(self, name: str, r) -> None:
        doc = r.sweep_doc
        self.overlay_kind.blockSignals(True)
        self.overlay_kind.clear()
        if doc is None:
            self.overlay_kind.blockSignals(False)
            self.sweep_plot.clear()
            _fill(self.comparison_table, [])
            _fill(self.deciding_table, [])
            self.sweep_note.setText("No sweep run yet.")
            return
        self.overlay_kind.addItems(list(doc.get("kinds", [])))
        self.overlay_kind.blockSignals(False)
        lines = [f"Sweep of {', '.join(doc.get('kinds', []))}, one kind at a time around the nominal: "
                 f"{verdict_word(doc.get('verdict')).lower()}. {doc.get('verdict_note', '')}"]
        if doc.get("cancelled"):
            lines.append(f"Cancelled: {doc['cancelled'].get('text')}.")
        lines += [f"Not run: {x.get('label')}: {x.get('reason')}" for x in doc.get("skipped_runs", [])]
        lines += [x for x in ((doc.get("rule_d") or {}).get("text", ""),) if x]
        self.sweep_note.setText("\n".join(lines))
        _fill(self.comparison_table, comparison_rows(doc))
        _fill(self.deciding_table, deciding_rows(doc))
        self._draw_sweep()

    def _draw_sweep(self) -> None:
        r = self._win.si.result(self._name) if self._name else None
        doc = r.sweep_doc if r is not None else None
        kind = self.overlay_kind.currentText()
        runs = r.held.sweep_runs.get(self._name, []) if r is not None else []
        if doc is None or not kind or not runs:
            self.sweep_plot.clear()
            return
        kind_of = {x.get("label"): x.get("kind") for x in doc.get("runs", [])}
        shown = [(label, waves) for label, waves in runs if kind_of.get(label) in ("nominal", kind)]
        ref = reference_run(doc)
        own = r.run_waves.get("sweep")                    # the sweep's own thresholds and levels
        self.sweep_plot.show_sweep(shown, own.thresholds if own else {}, kind=kind, channel=self._name,
                                   levels=own.levels if own else (None, None),
                                   roles=probe_roles(ref["channel"]) if ref else {})

    def _update_kinds(self) -> None:
        """The sweep kinds the shown channel defines, one tick box each (Run sweep needs one)."""
        kinds = defined_kinds(self._win.project, self._name) if self._name else []
        if kinds != self._kinds:
            ticked = {k for k, box in self.kind_checks.items() if box.isChecked()}
            for box in self.kind_checks.values():
                box.setParent(None)
                box.deleteLater()
            self.kind_checks = {}
            for kind in kinds:
                box = QCheckBox(kind)
                box.setChecked(kind in ticked or not self._kinds or kind not in self._kinds)
                box.toggled.connect(lambda *_: self._enable_sweep())
                self.kinds_row.addWidget(box)
                self.kind_checks[kind] = box
            self._kinds = kinds
        self._enable_sweep()

    def _enable_sweep(self) -> None:
        si = self._win.si
        ticked = any(box.isChecked() for box in self.kind_checks.values())
        self.sweep_button.setEnabled(bool(self._kinds) and ticked and not si.busy())

    # ------------------------------------------------------------------ runs
    def solve(self) -> None:
        """Solve SI (the setup panel's foot and the toolbar): every channel, at the controller's level."""
        self._run("solve", {"channels": None})

    def run_sweep(self) -> None:
        """Run the shown channel's sweep of the kinds ticked, at the controller's level."""
        kinds = [k for k, box in self.kind_checks.items() if box.isChecked()]
        if not self._name or not kinds:
            return
        self._run("sweep", {"channel": self._name, "kinds": kinds})

    def _run(self, job: str, args: Dict[str, Any], confirm_large: bool = False) -> None:
        si = self._win.si
        args = dict(args, level=args.get("level") or si.run_settings())
        self._last = (job, args, bool(confirm_large))
        self._estimates = []
        self.estimate_label.setText("")
        if job == "solve":
            si.solve(args["channels"], level=args["level"], confirm_large=confirm_large)
        else:
            si.sweep(args["channel"], kinds=args["kinds"], level=args["level"], confirm_large=confirm_large)

    def _cancel(self) -> None:
        self._win.si.cancel()
        self.progress_text.setText("Cancelling at the service's next check…")

    def _ours(self) -> bool:
        return getattr(self._win.si.worker, "job", None) in JOBS

    def _busy(self, busy: bool) -> None:
        if busy and self._ours():
            self._following = True
            self.progress_bar.setRange(0, 0)
            self.progress_bar.show()
            self.cancel_button.show()
            self.cancel_button.setEnabled(True)
            self.progress_text.setText("Solving…" if self._win.si.worker.job == "solve" else "Sweeping…")
        elif not busy and self._following:
            self._following = False
            self.progress_bar.hide()
            self.cancel_button.hide()
            self.progress_text.setText("")
        self._enable_sweep()

    def _progress(self, text: str, pct: int) -> None:
        if not (self._following or self._ours()):
            return
        self.progress_text.setText(text)
        if pct < 0:
            self.progress_bar.setRange(0, 0)
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(pct)

    def _estimate(self, channel: str, estimate) -> None:
        if not self._ours():
            return
        estimate = dict(estimate or {})
        text, stage = str(estimate.get("text") or ""), str(estimate.get("stage") or "")
        if not text or any((stage, text) == (s, t) for s, t, _ in self._estimates):
            return
        self._estimates.append((stage, text, estimate))
        self.estimate_label.setText("\n".join(f"Estimate: {t}" for _, t, _ in self._estimates))

    def _cancelled(self, job: str) -> None:
        if job in JOBS:
            self.progress_text.setText("Cancelled: the results are kept as they were.")

    def _failed(self, job: str, error) -> None:
        if job not in JOBS:
            return
        message = getattr(error, "message", None) or str(error)
        self.summary.setText(html.escape(message))
        if getattr(error, "code", None) != SOLVE_TOO_LARGE or self._last is None or self._last[0] != job:
            return
        if self._last[2]:              # already confirmed: over the budget it lifted to, while it ran
            hint = getattr(error, "hint", "")
            self.summary.setText(html.escape(f"Not solved: {message}" + (f" ({hint})" if hint else "")))
        else:
            self._ask_too_large(error)

    def _ask_too_large(self, error) -> None:
        """The service refused the run as too large: its estimate, then "Solve anyway?" (No by default);
        Yes runs it again with ``confirm_large`` (a board changed meanwhile: nothing)."""
        si = self._win.si
        over = [text for stage, text, est in self._estimates if stage in TRANSIENT_STAGES and _over(est)]
        estimate = "\n".join(over) if over else (getattr(error, "message", None) or str(error))
        job, args, _ = self._last
        generation = si.generation
        answer = QMessageBox.warning(self, ASK_TITLE, f"{estimate}\n\n{ASK_TAIL}",
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if si.generation != generation:
            return
        if answer == QMessageBox.Yes:
            self._run(job, args, confirm_large=True)
        else:
            self.summary.setText(html.escape(f"Not solved: {getattr(error, 'message', None) or error} "
                                             "(you chose not to solve it anyway)"))

    # ------------------------------------------------------------------ export
    def export_files(self) -> List[Path]:
        """The files of the shown result: the solve's (JSON, waveform CSV and PNG, Z0 PNG) and the sweep's
        (JSON, comparison and waveform CSVs, overlays, Z0 PNGs), each with the HTML report the command
        line's ``--html`` writes (made here, into the run's folder, from the same document)."""
        r = self._win.si.result(self._name) if self._name else None
        if r is None:
            return []
        files: List[Path] = []
        if r.solve_doc is not None and "error" not in r.solve_doc:
            top = r.solve_run_doc or {}
            summary = Path(top["summary_file"]) if top.get("summary_file") else None
            own = [r.solve_doc.get(k) for k in ("waveform_csv", "waveform_png", "z0_png")]
            files += [Path(p) for p in (summary, *own) if p]
            if summary is not None:
                from coppernicus.report import write_si_report
                report = summary.with_name(summary.name.replace("_si_solve.json", "_si_report.html"))
                if not report.is_file():
                    write_si_report(top, report, project=top.get("project", ""),
                                    board_name=top.get("board", ""))
                files.append(report)
        doc = r.sweep_doc
        if doc is not None and doc.get("summary_file"):
            f = doc.get("files") or {}
            summary = Path(doc["summary_file"])
            files += [summary] + [Path(p) for p in (f.get("comparison_csv"), f.get("waveform_csv")) if p]
            files += [Path(p) for p in (f.get("overlay_png") or {}).values()]
            files += [Path(p) for p in (f.get("z0_png") or {}).values()]
            from coppernicus.report import write_si_sweep_report
            report = summary.with_name(summary.stem + "_report.html")
            if not report.is_file():
                write_si_sweep_report(doc, report, project=doc.get("project", ""),
                                      board_name=doc.get("board", ""))
            files.append(report)
        return [p for p in dict.fromkeys(files) if p.is_file()]

    def export_to(self, folder: Path) -> List[Path]:
        """Copy :meth:`export_files` into ``folder`` (made when missing); the copies."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        out = []
        for src in self.export_files():
            dest = folder / src.name
            shutil.copy2(src, dest)
            out.append(dest)
        return out

    def _export_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Export the SI results to")
        if not folder or not overwrite_ok(self, folder, [p.name for p in self.export_files()]):
            return
        try:
            copied = self.export_to(Path(folder))
        except OSError as e:
            QMessageBox.warning(self, "Cannot export", f"Cannot copy the files: {e.strerror or e}")
            return
        self._win.statusBar().showMessage(f"Exported {len(copied)} file(s) to {folder}")
