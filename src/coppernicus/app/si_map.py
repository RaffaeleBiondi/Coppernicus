"""The small board map of the Channel page (0.6.x Task 2.3, owner decision 2026-12-16): the app's board view
(:class:`~coppernicus.app.board_view.BoardView`) at a small size, with only the channel's highlighting added.

Each section of the extraction is drawn where it lies on the board: its leg's copper path (the run's
``SiHeld.walks``: each step's end points in board mm and its span along the track, ``from_mm`` / ``to_mm``)
clipped to the section's ``[start_mm, end_mm]`` (:func:`section_polylines`, the distance the sections count).
An arc is followed through its point halfway, never drawn as its chord. The section chosen in the table is
drawn over it (:meth:`ChannelMap.mark_section`). A stale result's sections are drawn dashed and dimmed
(:func:`dashes`: the dashes are cut in the geometry, so they show whatever the renderer).
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from coppernicus.app.board_view import BoardView, _polyline_mesh

Key = Tuple[int, int]
CHANNEL_COLOR, SELECTED_COLOR = "#ff7f0e", "#0b62d6"
ARC_POINTS = 24                    # points along a whole arc step (fewer for a part of it)
EPS_MM = 1e-9
DASH_SHARE = 1 / 80                # a stale section's dash: this share of the drawn sections' extent
STALE_OPACITY = 0.45


def _arc(start, mid, end) -> Optional[Tuple[np.ndarray, float, float, float]]:
    """The circle through an arc's start, halfway and end points: (centre, radius, start angle, signed
    sweep); None when the three points are in a line."""
    (ax, ay), (bx, by), (cx, cy) = start, mid, end
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    centre = np.array([ux, uy])
    t0 = math.atan2(ay - uy, ax - ux)
    to_mid = (math.atan2(by - uy, bx - ux) - t0) % (2 * math.pi)
    to_end = (math.atan2(cy - uy, cx - ux) - t0) % (2 * math.pi)
    sweep = to_end if to_mid < to_end else to_end - 2 * math.pi
    return centre, float(math.hypot(ax - ux, ay - uy)), t0, sweep


def _piece(step: dict, f0: float, f1: float) -> np.ndarray:
    """The part of a track or arc step between the fractions ``f0`` and ``f1`` of its length."""
    p, q = np.asarray(step["start_xy_mm"], float), np.asarray(step["end_xy_mm"], float)
    circle = _arc(p, step["mid_xy_mm"], q) if step.get("mid_xy_mm") is not None else None
    if circle is None:
        return np.vstack([p + f0 * (q - p), p + f1 * (q - p)])
    centre, radius, t0, sweep = circle
    n = max(2, int(math.ceil(ARC_POINTS * (f1 - f0))) + 1)
    angles = t0 + sweep * np.linspace(f0, f1, n)
    return np.column_stack([centre[0] + radius * np.cos(angles), centre[1] + radius * np.sin(angles)])


def clip_walk(walk: Sequence[dict], start_mm: float, end_mm: float) -> np.ndarray:
    """The board points (mm, KiCad frame) of a leg's copper path between ``start_mm`` and ``end_mm`` of track
    from its start (an empty array when none of it is there)."""
    parts: List[np.ndarray] = []
    for step in walk:
        a, b = float(step.get("from_mm", 0.0)), float(step.get("to_mm", 0.0))
        if b - a <= EPS_MM or b <= start_mm + EPS_MM or a >= end_mm - EPS_MM:
            continue                              # a via, pad or contact (no length), or outside
        f0, f1 = (max(start_mm, a) - a) / (b - a), (min(end_mm, b) - a) / (b - a)
        piece = _piece(step, f0, f1)
        if parts and np.allclose(parts[-1][-1], piece[0]):
            piece = piece[1:]
        parts.append(piece)
    return np.vstack(parts) if parts else np.zeros((0, 2))


def section_polylines(walks: Dict[int, Sequence[dict]], legs: Sequence[dict]) -> Dict[Key, np.ndarray]:
    """Each section of an extraction document's ``legs`` -> its polyline on the board, keyed (leg index,
    section index); a section whose leg has no walk, or that covers no track, is left out."""
    out: Dict[Key, np.ndarray] = {}
    for leg in legs:
        walk = walks.get(leg["index"])
        if not walk:
            continue
        for s in leg["segments"]:
            pts = clip_walk(walk, float(s["start_mm"]), float(s["end_mm"]))
            if len(pts) >= 2:
                out[(leg["index"], s["index"])] = pts
    return out


def dashes(pts, dash: float, gap: float) -> List[np.ndarray]:
    """A polyline cut into dashes ``dash`` long with ``gap`` between them (mm, along the line); the whole
    line when it is shorter than a dash."""
    pts = np.asarray(pts, float)
    if len(pts) < 2 or dash <= 0:
        return [pts]
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
    total = float(s[-1])
    if total <= dash:
        return [pts]

    def at(d: float) -> np.ndarray:
        return np.array([[np.interp(d, s, pts[:, 0]), np.interp(d, s, pts[:, 1])]])
    out, a = [], 0.0
    while a < total - EPS_MM:
        b = min(a + dash, total)
        out.append(np.vstack([at(a), pts[(s > a) & (s < b)], at(b)]))
        a += dash + gap
    return out


class ChannelMap(BoardView):
    """A small board view that draws the channel's sections over the board (``highlighted``: the sections
    drawn, by key, whole) and the section chosen (``selected``); ``stale``: drawn dashed and dimmed."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.highlighted: Dict[Key, np.ndarray] = {}
        self.selected: Optional[Key] = None
        self.stale = False

    def show_channel(self, outline, sections: Dict[Key, np.ndarray], selected: Optional[Key] = None,
                     pad_outlines=(), fit: bool = False, stale: bool = False) -> None:
        """The board's outline, ``pad_outlines`` (role, rings) and the ``sections`` highlighted (``stale``:
        a stale result's, dashed and dimmed)."""
        self.show_board(outline, fit=fit, pad_outlines=pad_outlines)
        self.highlighted, self.stale = dict(sections), bool(stale)
        mesh = _polyline_mesh(self._lines(list(self.highlighted.values())), 0.04, closed=False)
        if mesh is not None:
            self.plotter.add_mesh(mesh, color=CHANNEL_COLOR, line_width=2.0 if self.stale else 3.0,
                                  opacity=STALE_OPACITY if self.stale else 1.0, name="channel")
        self.mark_section(selected)

    def _lines(self, lines: List[np.ndarray]) -> List[np.ndarray]:
        """``lines`` as drawn: cut into dashes when stale."""
        if not self.stale or not self.highlighted:
            return lines
        pts = np.vstack(list(self.highlighted.values()))
        dash = max(float(np.hypot(*(pts.max(axis=0) - pts.min(axis=0)))) * DASH_SHARE, 1e-3)
        return [d for line in lines for d in dashes(line, dash, dash)]

    def mark_section(self, key: Optional[Key]) -> None:
        """Draw the section ``key`` over the others (None: none)."""
        self.selected = key if key in self.highlighted else None
        if self.selected is None:
            self.plotter.remove_actor("selected", render=False)
        else:
            mesh = _polyline_mesh(self._lines([self.highlighted[self.selected]]), 0.05, closed=False)
            self.plotter.add_mesh(mesh, color=SELECTED_COLOR, line_width=4.0 if self.stale else 6.0,
                                  opacity=STALE_OPACITY if self.stale else 1.0, name="selected")
        self.plotter.render()
