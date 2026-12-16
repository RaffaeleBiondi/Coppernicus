"""The Waveforms page's plots (0.6.x Task 2.4): a channel's waveforms, one panel per probe, drawn by the
shared :func:`coppernicus.signal_integrity.draw_waves` (a sweep's overlay by ``draw_sweep_waves``) in the
app's theme, with a hover readout. Point at a curve for the time and voltage of its nearest sample, named
by its curve (the corner, or the sweep run), probe and role: the readout of the HTML report's interactive
plots (``report_assets/si_plots.js``: :func:`fmt_num`, :func:`nearest_sample` and :func:`readout_text`
are its ``fmtNum``, ``nearestSample`` and readout text, the time in ns as the panels' axis), shown beside
the pointer as the board view's hover label is, and under the plots. Nothing is interpolated: the
readout is a sample the solve gave.
"""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from coppernicus.app import theme

HINT = "Point at a curve for the time and voltage of its nearest sample."
HOVER_MS = 40                         # at most one readout per 40 ms while the pointer moves (as the map's)
PANEL_PX = 210                        # the height of one probe's panel


def fmt_num(v: Optional[float], digits: int = 4) -> str:
    """A number as the HTML report's plots write it (``fmtNum``): ``digits`` significant digits, no
    exponent between 1e-4 and 1e6, "–" when there is none. A tie rounds away from zero, as JavaScript's
    ``toPrecision`` and ``toExponential`` do (Python's own format rounds it to even)."""
    if v is None or not math.isfinite(v):
        return "–"
    if v == 0:
        return "0"
    d = Decimal(v)
    r = d.quantize(Decimal(1).scaleb(d.adjusted() - digits + 1), rounding=ROUND_HALF_UP)
    if abs(v) >= 1e6 or abs(v) < 1e-4:
        e = r.adjusted()
        return f"{r.scaleb(-e):.{digits - 1}f}e{'+' if e >= 0 else '-'}{abs(e)}"
    text = repr(float(r))
    return text[:-2] if text.endswith(".0") else text


def readout_text(label: str, pin: str, role: str, t_s: float, v: float) -> str:
    """The readout of one sample: "typ, U2.1 (receiver): t = 1.5 ns, V = 3.1235 V"."""
    return f"{label}, {pin}{f' ({role})' if role else ''}: t = {fmt_num(t_s * 1e9)} ns, V = {fmt_num(v, 5)} V"


def nearest_sample(curves: Sequence[Tuple[np.ndarray, np.ndarray]], xd: float, yd: float, sx: float,
                   sy: float) -> Optional[Tuple[int, int]]:
    """The sample nearest to the pointer (``xd``, ``yd`` in data units; ``sx``, ``sy`` pixels per data unit)
    over ``curves`` (times ascending, values): (curve, sample index), or None. As ``nearestSample``: the
    samples on either side of the nearest time, compared by their distance in pixels."""
    best, best_d = None, math.inf
    for k, (t, v) in enumerate(curves):
        n = len(t)
        if not n:
            continue
        i0 = int(np.searchsorted(t, xd))
        i0 = min(max(i0, 0), n - 1)
        if i0 > 0 and abs(t[i0 - 1] - xd) <= abs(t[i0] - xd):
            i0 -= 1
        for i in range(max(0, i0 - 1), min(n - 1, i0 + 1) + 1):
            if not (math.isfinite(t[i]) and math.isfinite(v[i])):
                continue
            d = math.hypot((t[i] - xd) * sx, (v[i] - yd) * sy)
            if d < best_d:
                best, best_d = (k, i), d
    return best


class _Dot(QWidget):
    """The marker of the sample read (a ring, drawn over the canvas: the figure is never redrawn for it)."""

    SIZE = 9

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFixedSize(self.SIZE, self.SIZE)

    def paintEvent(self, _event):
        from PySide6.QtGui import QColor, QPainter, QPen
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(theme.color("fg")), 1.5))
        p.drawEllipse(1, 1, self.SIZE - 3, self.SIZE - 3)


class WavePlot(QWidget):
    """One figure of waveforms (:meth:`show_waves`, :meth:`show_sweep`) with its hover readout: beside the
    pointer (:attr:`hover_label`, the board view's label) and under the plots (:attr:`readout`).
    :meth:`readout_at` gives the readout at a point of the canvas in matplotlib's display pixels."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure

        from coppernicus.app.board_view import HoverLabel
        self.figure = Figure(figsize=(6, 3), facecolor=theme.color("panel"), layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.canvas.setMinimumHeight(PANEL_PX)
        self.readout = QLabel(HINT)
        self.readout.setProperty("role", "muted")
        self.readout.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.hover_label = HoverLabel(self.canvas)
        self.hover_label.hide()
        self.dot = _Dot(self.canvas)
        self.dot.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.readout)
        # per panel: (axes, probe, its role, the curves' labels, their (t ns, V) arrays)
        self._panels: List[Tuple[object, str, str, List[str], List[Tuple[np.ndarray, np.ndarray]]]] = []
        self._pending: Optional[Tuple[float, float, Optional[QPoint]]] = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(HOVER_MS)
        self._timer.timeout.connect(self.flush_hover)
        self.canvas.mpl_connect("motion_notify_event", self._moved)
        self.canvas.mpl_connect("figure_leave_event", lambda _e: self._hide())
        self._last = None                              # the last drawing, redrawn in a new theme
        theme.signals.changed.connect(self._restyle)

    # ------------------------------------------------------------------ drawing
    def clear(self) -> None:
        self.figure.clear()
        self._panels = []
        self._last = None
        self._hide()
        self.canvas.draw_idle()

    def show_waves(self, waves, thresholds: Dict[str, Dict[str, float]], *, title: str = "",
                   levels: Tuple[Optional[float], Optional[float]] = (None, None),
                   roles: Optional[Dict[str, str]] = None) -> None:
        """``waves`` (:class:`~coppernicus.engine.si.solve.SiCornerWaves`, the corners shown) drawn by
        ``draw_waves``: one panel per probe, the receiver's thresholds dashed, the driver's levels dotted."""
        from coppernicus.signal_integrity import draw_waves
        self._draw(lambda fig: draw_waves(fig, waves, thresholds, title=title, v_low_v=levels[0],
                                          v_high_v=levels[1]), waves, roles)

    def show_sweep(self, runs, thresholds: Dict[str, Dict[str, float]], *, kind: str, channel: str = "",
                   levels: Tuple[Optional[float], Optional[float]] = (None, None),
                   roles: Optional[Dict[str, str]] = None) -> None:
        """A sweep's overlay of ``kind`` (``runs``: the (label, waves) shown) drawn by ``draw_sweep_waves``,
        each curve named by its run (and its corner when the run has several)."""
        from coppernicus.signal_integrity import draw_sweep_waves, sweep_labelled
        shown = [w for label, waves in runs for w in sweep_labelled(label, waves)]
        self._draw(lambda fig: draw_sweep_waves(fig, runs, thresholds, kind=kind, channel=channel,
                                                v_low_v=levels[0], v_high_v=levels[1]), shown, roles)

    def _restyle(self, *_):
        self.figure.set_facecolor(theme.color("panel"))
        if self._last is not None:
            self._draw(*self._last)
        else:
            self.canvas.draw_idle()

    def _draw(self, draw, waves, roles) -> None:
        self._last = (draw, waves, roles)
        self.figure.clear()
        self._hide()
        pins = list(waves[0].voltages_v) if waves else []
        with theme.plotting():
            draw(self.figure)
        theme.restyle_figure(self.figure)
        self.canvas.setMinimumHeight(PANEL_PX * max(1, len(pins)))
        labels = [w.corner for w in waves]
        times = [np.asarray(w.times_s, dtype=float) * 1e9 for w in waves]
        self._panels = [(ax, pin, (roles or {}).get(pin, ""), labels,
                         [(t, np.asarray(w.voltages_v[pin], dtype=float)) for t, w in zip(times, waves)])
                        for ax, pin in zip(self.figure.axes, pins)]
        self.canvas.draw_idle()

    # ------------------------------------------------------------------ hover
    def _hit(self, x: float, y: float):
        for ax, pin, role, labels, curves in self._panels:
            if not ax.bbox.contains(x, y):
                continue
            (x0, x1), (y0, y1) = ax.get_xlim(), ax.get_ylim()
            if x1 == x0 or y1 == y0:
                return None
            xd, yd = ax.transData.inverted().transform((x, y))
            hit = nearest_sample(curves, xd, yd, ax.bbox.width / (x1 - x0), ax.bbox.height / (y1 - y0))
            if hit is None:
                return None
            k, i = hit
            t_ns, v = float(curves[k][0][i]), float(curves[k][1][i])
            return ax, t_ns, v, readout_text(labels[k], pin, role, t_ns * 1e-9, v)
        return None

    def readout_at(self, x: float, y: float) -> str:
        """The readout at (``x``, ``y``), the canvas's display pixels as matplotlib counts them (y up); ""
        outside the panels."""
        hit = self._hit(x, y)
        return hit[3] if hit else ""

    def _moved(self, event) -> None:
        if event.x is None or event.y is None:
            return
        gui = getattr(event, "guiEvent", None)
        pos = gui.position().toPoint() if gui is not None and hasattr(gui, "position") else None
        self._pending = (float(event.x), float(event.y), pos)
        if not self._timer.isActive():
            self._timer.start()

    def flush_hover(self) -> None:
        """Show the readout of the pointer's last position (the timer's tick)."""
        self._timer.stop()
        if self._pending is None:
            return
        x, y, pos = self._pending
        self._pending = None
        hit = self._hit(x, y)
        if hit is None:
            self._hide()
            return
        ax, t_ns, v, text = hit
        from coppernicus.app.hover import HoverReadout, label_position
        lead = f"{fmt_num(v, 5)} V"
        self.hover_label.set_readout(HoverReadout(lead, text.split(": t = ")[0], text, (),
                                                  f"t = {fmt_num(t_ns)} ns"))
        self.readout.setText(text)
        ratio = self.canvas.devicePixelRatioF() or 1.0
        height = self.canvas.height()
        if pos is None:
            pos = QPoint(int(x / ratio), int(height - y / ratio))
        corner = label_position((pos.x(), pos.y()), (self.hover_label.width(), self.hover_label.height()),
                                (self.canvas.width(), height))
        self.hover_label.move(*corner)
        self.hover_label.show()
        self.hover_label.raise_()
        sx, sy = ax.transData.transform((t_ns, v))
        half = _Dot.SIZE // 2
        self.dot.move(int(sx / ratio) - half, int(height - sy / ratio) - half)
        self.dot.show()
        self.dot.raise_()

    def _hide(self) -> None:
        self._timer.stop()
        self._pending = None
        self.hover_label.hide()
        self.dot.hide()
        self.readout.setText(HINT)

