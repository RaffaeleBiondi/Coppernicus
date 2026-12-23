"""An interactive, offline HTML report of solved rails: one self-contained file, no network.

Every rail and copper layer can be shown as voltage drop, voltage or current density, with
zoom, pan and a hover readout. The page also has toggles for sources, loads and
current-crowding spots, the problems table (click to zoom), a worst-values summary per rail,
and the assumptions and warnings.

**How the field gets into the file.** A large board's mesh (millions of triangles) is too big
to embed as-is. Each layer is therefore sampled on a regular grid of square *cells*. At each
cell centre the voltage is interpolated in the full-resolution triangle that holds it, and
|J| is that triangle's value. Both are quantised to 16 bits, delta-coded along rows, and
compressed with zlib. The page inflates them with the browser's own ``DecompressionStream``.
The hover readout shows the values at the centre of the cell under the pointer and says so,
with the cell size and the quantisation step; it never interpolates between cells. Summary
numbers (drops, losses, problems) come from the full-resolution result, not from the cells.

Entry points:

- :func:`write_report` takes all results at once, as the GUI's "Export report" will.
- :class:`ReportBuilder` adds rails one at a time and keeps only their compressed cells, so a
  multi-rail CLI solve need not hold every result in memory.
"""

from __future__ import annotations

import base64
import html
import json
import math
import re
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

import numpy as np

from coppernicus import __version__
from coppernicus.problems import ATTENTION, Problem, density_check, find_problems
from coppernicus.project import Limits, Project
from coppernicus.results import LayerField, RailResult, degenerate_triangles
from coppernicus.temperature import dissipation_text
from coppernicus.thermal_transient import ERROR_MARGIN

J_CLIP_PERCENTILE = 99.5          # colour-scale top for |J|, as in the maps and the app
V_CODES = 65533                    # voltage levels: 0 = no copper, 1 = copper with no source
J_CODES = 65534                    # |J| levels: 0 = no copper
DEFAULT_BUDGET_MB = 27.0           # whole file, aimed at
MAX_FILE_MB = 30.0                 # the ceiling the owner set; write_report resamples above it
MIN_CELL_MM = 0.005
MAX_CELL_MM = 1.0
MESH_OVERSAMPLING = 6.0            # cells per median mesh edge, at most
CELL_CHUNK = 1 << 21               # (cell, triangle) tests or cells handled at once: bounds memory


# ---------------------------------------------------------------------- sampling on a grid

@dataclass
class Grid:
    """Cells of side ``cell`` mm; cell (i, j) has its centre at
    (x0 + (i + 0.5)·cell, y0 + (j + 0.5)·cell); ``nx`` columns, ``ny`` rows (y down)."""
    x0: float
    y0: float
    cell: float
    nx: int
    ny: int

    def centres_x(self) -> np.ndarray:
        return self.x0 + (np.arange(self.nx) + 0.5) * self.cell

    def centres_y(self) -> np.ndarray:
        return self.y0 + (np.arange(self.ny) + 0.5) * self.cell


def grid_for(bbox: Sequence[float], cell: float) -> Grid:
    """The grid of ``cell`` mm covering ``bbox`` = (x_min, y_min, x_max, y_max)."""
    x0, y0, x1, y1 = (float(v) for v in bbox)
    nx = max(1, int(math.ceil((x1 - x0) / cell)))
    ny = max(1, int(math.ceil((y1 - y0) / cell)))
    return Grid(x0, y0, cell, nx, ny)


def cell_triangles(points: np.ndarray, tris: np.ndarray, grid: Grid) -> np.ndarray:
    """For every cell of ``grid`` (shape (ny, nx)), the index of a triangle that contains the
    cell's centre, or -1. Exact point-in-triangle tests: each triangle is tested against the
    cell centres inside its bounding box. Triangles are grouped by the shape of that box (in
    cells), and each group is swept over its offsets in blocks of rows, vectorised over the
    rows, the offsets and the group (in that order, so a centre on a shared edge goes to the
    same triangle as one offset at a time)."""
    out = np.full(grid.ny * grid.nx, -1, dtype=np.int64)
    if len(tris) == 0:
        return out.reshape(grid.ny, grid.nx)
    p = points[tris]                                          # (M, 3, 2)
    lo, hi = p.min(axis=1), p.max(axis=1)
    # Cell-centre index ranges inside each triangle's box.
    i0 = np.maximum(np.ceil((lo[:, 0] - grid.x0) / grid.cell - 0.5), 0).astype(np.int64)
    i1 = np.minimum(np.floor((hi[:, 0] - grid.x0) / grid.cell - 0.5), grid.nx - 1).astype(np.int64)
    j0 = np.maximum(np.ceil((lo[:, 1] - grid.y0) / grid.cell - 0.5), 0).astype(np.int64)
    j1 = np.minimum(np.floor((hi[:, 1] - grid.y0) / grid.cell - 0.5), grid.ny - 1).astype(np.int64)
    w, h = i1 - i0 + 1, j1 - j0 + 1
    # Barycentric maps: (l0, l1) = inv([[x0-x2, x1-x2], [y0-y2, y1-y2]]) @ (q - p2).
    a, b = p[:, 0, 0] - p[:, 2, 0], p[:, 1, 0] - p[:, 2, 0]
    c, d = p[:, 0, 1] - p[:, 2, 1], p[:, 1, 1] - p[:, 2, 1]
    det = a * d - b * c
    keep = np.flatnonzero((w > 0) & (h > 0) & (np.abs(det) > 1e-18))
    if not keep.size:
        return out.reshape(grid.ny, grid.nx)
    inv = 1.0 / det[keep]
    coef = np.column_stack([d[keep] * inv, -b[keep] * inv, -c[keep] * inv, a[keep] * inv])
    # Offsets of the first cell centre from p2, per triangle.
    ox = grid.x0 + (i0[keep] + 0.5) * grid.cell - p[keep, 2, 0]
    oy = grid.y0 + (j0[keep] + 0.5) * grid.cell - p[keep, 2, 1]
    wk, hk, i0k, j0k = w[keep], h[keep], i0[keep], j0[keep]
    shape_key = wk * (grid.ny + 1) + hk
    order = np.argsort(shape_key, kind="stable")
    bounds = np.flatnonzero(np.diff(shape_key[order])) + 1
    tol = 1e-9
    for g in np.split(order, bounds):
        gw, gh = int(wk[g[0]]), int(hk[g[0]])
        A, B, C, D = coef[g, 0], coef[g, 1], coef[g, 2], coef[g, 3]
        gx, gy, gi, gj, tri_ids = ox[g], oy[g], i0k[g], j0k[g], keep[g]
        di = np.arange(gw)
        qx = gx + di[:, None] * grid.cell                       # (gw, n)
        ax, cx = A * qx, C * qx
        rows = max(1, CELL_CHUNK // (gw * len(g)))
        for dj0 in range(0, gh, rows):
            dj = np.arange(dj0, min(dj0 + rows, gh))
            qy = gy + dj[:, None] * grid.cell                   # (r, n)
            l0 = ax + (B * qy)[:, None, :]                      # (r, gw, n)
            l1 = cx + (D * qy)[:, None, :]
            inside = (l0 >= -tol) & (l1 >= -tol) & (l0 + l1 <= 1.0 + tol)
            cell = ((gj + dj[:, None]) * grid.nx + gi)[:, None, :] + di[:, None]
            out[cell[inside]] = np.broadcast_to(tri_ids, inside.shape)[inside]
    return out.reshape(grid.ny, grid.nx)


def sample_layer(layer: LayerField, grid: Grid) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Voltage and |J| at every cell centre, from the full-resolution layer: V interpolated in
    the triangle holding the centre, |J| that triangle's (constant) value. Returns
    (copper mask, V, J), each (ny, nx); V is NaN on copper with no path to a source."""
    tri = cell_triangles(layer.points, layer.tris, grid)
    mask = tri >= 0
    v = np.full(tri.shape, np.nan)
    j = np.zeros(tri.shape)
    k = tri[mask]
    if k.size:
        cy, cx = np.nonzero(mask)
        vk = np.empty(k.size)
        for s in range(0, k.size, CELL_CHUNK):
            ks, xs, ys = k[s:s + CELL_CHUNK], cx[s:s + CELL_CHUNK], cy[s:s + CELL_CHUNK]
            p = layer.points[layer.tris[ks]]
            qx = grid.x0 + (xs + 0.5) * grid.cell - p[:, 2, 0]
            qy = grid.y0 + (ys + 0.5) * grid.cell - p[:, 2, 1]
            a, b = p[:, 0, 0] - p[:, 2, 0], p[:, 1, 0] - p[:, 2, 0]
            c, d = p[:, 0, 1] - p[:, 2, 1], p[:, 1, 1] - p[:, 2, 1]
            inv = 1.0 / (a * d - b * c)
            l0 = (d * qx - b * qy) * inv
            l1 = (a * qy - c * qx) * inv
            nodes = layer.voltage[layer.tris[ks]]
            vk[s:s + CELL_CHUNK] = l0 * nodes[:, 0] + l1 * nodes[:, 1] + (1.0 - l0 - l1) * nodes[:, 2]
        v[mask] = vk
        jk = layer.current_density[k]
        j[mask] = np.where(np.isfinite(jk), jk, 0.0)
    return mask, v, j


# ---------------------------------------------------------------------- encoding

# Level 4: 3.9× faster than 6 on the examples and a large synthetic board, pages up to 11 % larger.
ZLIB_LEVEL = 4

def quantise_v(mask: np.ndarray, v: np.ndarray, v_lo: float, v_hi: float) -> np.ndarray:
    """uint16 codes: 0 no copper, 1 copper with no source, 2.. the voltage over [v_lo, v_hi]."""
    span = max(v_hi - v_lo, 1e-15)
    q = np.zeros(v.shape, dtype=np.uint16)
    live = mask & np.isfinite(v)
    q[mask & ~live] = 1
    q[live] = 2 + np.clip(np.rint((v[live] - v_lo) / span * (V_CODES - 1)), 0, V_CODES - 1).astype(np.uint16)
    return q


def quantise_j(mask: np.ndarray, j: np.ndarray, j_hi: float) -> np.ndarray:
    """uint16 codes: 0 no copper, 1.. |J| over [0, j_hi]."""
    span = max(j_hi, 1e-15)
    q = np.zeros(j.shape, dtype=np.uint16)
    q[mask] = 1 + np.clip(np.rint(j[mask] / span * (J_CODES - 1)), 0, J_CODES - 1).astype(np.uint16)
    return q


def encode(q: np.ndarray) -> str:
    """uint16 (ny, nx) → base64 of zlib(high bytes ‖ low bytes) of the row-wise differences
    (mod 2¹⁶). The page undoes it with a running sum along each row."""
    d = np.diff(q.astype(np.int64), axis=1, prepend=0).astype(np.uint16)
    payload = (d >> 8).astype(np.uint8).tobytes() + (d & 0xFF).astype(np.uint8).tobytes()
    return base64.b64encode(zlib.compress(payload, ZLIB_LEVEL)).decode("ascii")


def decode(text: str, shape: Tuple[int, int]) -> np.ndarray:
    """Inverse of :func:`encode` (used by the tests to check the page's data)."""
    raw = np.frombuffer(zlib.decompress(base64.b64decode(text)), dtype=np.uint8)
    n = shape[0] * shape[1]
    d = (raw[:n].astype(np.uint16) << 8) | raw[n:].astype(np.uint16)
    return (np.cumsum(d.reshape(shape).astype(np.int64), axis=1) % 65536).astype(np.uint16)


# ---------------------------------------------------------------------- the report

BYTES_PER_CELL = 1.3        # base64 bytes per cell, V and |J| together (measured: 1.0–1.5)
MAX_CELLS_PER_LAYER = 12_000_000     # keeps one decoded layer at about 50 MB in the browser
MAX_SIDE = 8192                      # canvas side limit, with margin


@dataclass
class RailReport:
    """One rail to put in a report: the result, the limits it is judged against, and
    optionally its problems (found here when not given) and a label (default: the net)."""
    result: RailResult
    limits: Limits = field(default_factory=Limits)
    problems: Optional[List[Problem]] = None
    label: str = ""
    notes: Sequence[str] = ()
    # The names of its estimated draws (regulator inputs and links a project rail feeds);
    # None: told by the engine's name suffix ", estimated)".
    estimated: Optional[Sequence[str]] = None
    # Its verdict as already judged (a power-tree group: the tree's own), instead of judging
    # ``problems`` against ``limits`` here.
    judged: Optional[Mapping[str, Any]] = None
    # A power-tree group's loads as the tree judged them (:func:`tree_group_loads`): the
    # loads table and the worst card show these instead of the copper drop of the rail.
    tree_loads: Optional[Sequence[Mapping[str, Any]]] = None
    # A power tree shown from another 0 V (S2; the tree document's ``reference`` block when
    # the user gave one): the voltage map and its readout move by its offset_v, the drop map
    # stays in the solve's frame. None: the solve's own 0 V.
    reference: Optional[Mapping[str, Any]] = None


def _median_edge_mm(result: RailResult) -> float:
    areas = np.concatenate([lf.tri_area for lf in result.layers]) if result.layers else np.zeros(0)
    areas = areas[areas > 0]
    return math.sqrt(4.0 / math.sqrt(3.0) * float(np.median(areas))) if areas.size else 0.1


def _bbox(layer: LayerField) -> Tuple[float, float, float, float]:
    lo, hi = layer.points.min(axis=0), layer.points.max(axis=0)
    return float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1])


def _cmap(name: str) -> List[int]:
    from matplotlib import colormaps
    rgb = (colormaps[name](np.linspace(0.0, 1.0, 256))[:, :3] * 255).round().astype(int)
    return [int(r) << 16 | int(g) << 8 | int(b) for r, g, b in rgb]


class ReportBuilder:
    """Collects rails for one report. :meth:`add_rail` samples the rail's layers at once and
    keeps only the compressed cells, so the full result can be dropped right after.

    The cell size is chosen per rail so that the whole file stays near ``budget_mb``: each
    rail gets its share of the cell budget by its number of layers (``expected_layers`` is
    the total over all rails, when known in advance). It is never finer than a sixth of the
    rail's median mesh edge (finer cells would add size, not information) nor than 5 µm."""

    def __init__(self, *, title: str = "", board_name: str = "",
                 outline: Sequence[np.ndarray] = (), project: str = "",
                 settings: Optional[Mapping[str, Any]] = None,
                 budget_mb: float = DEFAULT_BUDGET_MB, expected_layers: Optional[int] = None,
                 top: int = 10, cell_scale: float = 1.0):
        self.title = title or "Coppernicus report"
        self.board_name = board_name
        self.outline = [np.asarray(r, dtype=float) for r in outline]
        self.project = project
        self.settings = dict(settings or {})
        self.budget_mb = float(budget_mb)
        self.expected_layers = expected_layers
        self.top = max(1, int(top))           # hotspots and vias ranked per rail
        self.tree: Optional[Dict[str, Any]] = None   # a power-tree solve: its verdict and tables
        self.cell_scale = max(float(cell_scale), 1.0)   # > 1 coarsens every cell (a resample)
        self.rails: List[Dict[str, Any]] = []
        self.blocks: Dict[str, str] = {}
        self.cells_used = 0
        self.bytes_used = 0
        self.layers_added = 0
        self.seconds = 0.0

    # ------------------------------------------------------------------ rails
    def _cell_for(self, result: RailResult) -> float:
        # Bytes per cell: the estimate until a rail is in, then what the cells really took.
        per_cell = self.bytes_used / self.cells_used if self.cells_used else BYTES_PER_CELL
        budget = self.budget_mb * 1e6
        bytes_left = max(0.92 * budget - self.bytes_used, 0.08 * budget)
        expected = max(self.expected_layers or 0, self.layers_added + len(result.layers))
        left_layers = max(expected - self.layers_added, len(result.layers))
        share = bytes_left / max(per_cell, 0.3) * len(result.layers) / left_layers
        area = sum((b[2] - b[0]) * (b[3] - b[1]) for b in map(_bbox, result.layers))
        cell = math.sqrt(area / max(share, 1.0))
        cell = max(cell, _median_edge_mm(result) / MESH_OVERSAMPLING, MIN_CELL_MM)
        for lf in result.layers:                     # per-layer limits for the browser
            x0, y0, x1, y1 = _bbox(lf)
            cell = max(cell, math.sqrt((x1 - x0) * (y1 - y0) / MAX_CELLS_PER_LAYER),
                       (x1 - x0) / MAX_SIDE, (y1 - y0) / MAX_SIDE)
        return min(cell * self.cell_scale, MAX_CELL_MM)

    def add_rail(self, result: RailResult, limits: Optional[Limits] = None,
                 problems: Optional[List[Problem]] = None, label: str = "",
                 notes: Sequence[str] = (), estimated: Optional[Sequence[str]] = None,
                 judged: Optional[Mapping[str, Any]] = None,
                 tree_loads: Optional[Sequence[Mapping[str, Any]]] = None,
                 reference: Optional[Mapping[str, Any]] = None) -> None:
        """Sample and add one solved rail. ``limits`` are the user's (judged only against
        them); ``problems`` default to :func:`find_problems` with those limits. ``estimated``
        names the loads that are estimated draws; without it, the engine's name suffix
        ", estimated)" tells them (results from the app, which has no list). ``reference``: a
        power tree's reference the user gave (S2), moving the voltage map's frame."""
        from coppernicus.service.convert import RAIL_CAVEATS, problem_dict, verdict
        t0 = time.perf_counter()
        limits = limits or Limits()
        problems = problems if problems is not None else find_problems(result, limits, top=self.top)
        index = len(self.rails)
        cell = self._cell_for(result)
        finite = [lf.voltage[np.isfinite(lf.voltage)] for lf in result.layers]
        finite = [v for v in finite if v.size]
        v_lo = float(min(v.min() for v in finite)) if finite else result.v_ref
        v_hi = float(max(v.max() for v in finite)) if finite else result.v_ref
        layers = []
        for li, lf in enumerate(result.layers):
            x0, y0, x1, y1 = _bbox(lf)
            grid = grid_for((x0 - cell / 2, y0 - cell / 2, x1 + cell / 2, y1 + cell / 2), cell)
            mask, v, j = sample_layer(lf, grid)
            # Degenerate triangles (an edge under 1 nm) set neither the quantisation top nor
            # the colour scale: their |J| is an artefact (results.exclude_degenerate).
            jd = lf.current_density[np.isfinite(lf.current_density) & lf.resolved()]
            j_hi = float(jd.max()) if jd.size else 1.0
            j_scale = float(np.percentile(jd, J_CLIP_PERCENTILE)) if jd.size else 1.0
            vid, jid = f"r{index}l{li}v", f"r{index}l{li}j"
            self.blocks[vid] = encode(quantise_v(mask, v, v_lo, v_hi))
            self.blocks[jid] = encode(quantise_j(mask, j, j_hi))
            self.cells_used += grid.nx * grid.ny
            self.bytes_used += len(self.blocks[vid]) + len(self.blocks[jid])
            lv = lf.voltage[np.isfinite(lf.voltage)]
            layers.append({
                "name": lf.name, "power_w": lf.power, "copper_area_mm2": float(lf.tri_area.sum()),
                "max_drop_mv": float(result.shown_drop_at(lv).max()) * 1e3 if lv.size else None,
                "j_scale_a_mm2": max(j_scale, 1e-12), "j_hi_a_mm2": j_hi,
                "j_point_max_a_mm2": j_hi, "triangles": int(len(lf.tris)),
                # The label above the |J| colour scale: the peak and the layer's verdict.
                "j_check": density_check(result, lf, problems, limits).as_dict(),
                "grid": {"x0": grid.x0, "y0": grid.y0, "nx": grid.nx, "ny": grid.ny},
                "v": vid, "j": jid,
            })
        self.layers_added += len(result.layers)
        est = (set(estimated) if estimated is not None else
               {t.name for t in result.loads if t.name.endswith(", estimated)")})
        loads = [{"name": t.name, "ref": t.ref, "pins": len(t.pad_ids), "current_a": t.current,
                  "estimated": t.name in est,
                  "v_min_v": t.v_min, "v_worst_v": result.worst_v(t),   # toward 0 V on a negative rail
                  "drop_mv": result.drop(t) * 1e3, "drop_pct": result.drop_pct(t),
                  "exceeds": (None if limits.max_drop_pct is None
                              or not math.isfinite(result.drop_pct(t))
                              else bool(result.drop_pct(t) > limits.max_drop_pct)),
                  "pads": [list(p) for p in t.positions[:200]]} for t in result.loads]
        if tree_loads is not None:          # a tree group: the loads as the tree judged them
            terms = {t.name: t for t in result.loads}
            loads = []
            for row in tree_loads:
                t = terms.get(row["name"])
                loads.append({**row, "ref": t.ref if t else row["name"].split(" ")[0],
                              "pins": len(t.pad_ids) if t else 0, "estimated": False,
                              "v_min_v": t.v_min if t else None,
                              "pads": [list(p) for p in t.positions[:200]] if t else []})
        sources = [{"name": t.name, "ref": t.ref, "pins": len(t.pad_ids), "current_a": t.current,
                    "v_v": t.v_max, "pads": [list(p) for p in t.positions[:200]]} for t in result.sources]

        def size(d):
            x = d.get("drop_mv")
            return x if x is not None and math.isfinite(x) else -math.inf
        worst_load = max(loads, key=size, default=None)
        # The strongest spot, failed, attention or ranked: a spot is listed once, so the one
        # above the current-density default may only be there as an attention item.
        hot = [p for p in problems if p.kind == "hotspot"]
        top_hot = max(hot, key=lambda p: p.value, default=None)
        top_via = max(result.vias, key=lambda v: v.current, default=None)
        busiest = max(result.layers, key=lambda lf: lf.power, default=None)
        judged = dict(judged) if judged is not None else verdict(problems, limits, result)
        judged["attention"] = sum(p.severity == ATTENTION for p in problems)
        judged["verdict_text"] = verdict_text(judged)
        shift = -1 if result.is_shift() else 1      # the drop as the app shows it (shown_drop_at)
        degenerate = degenerate_triangles(result)
        worst_mv = shift * result.max_drop * 1e3
        worst_keys = ("name", "drop_mv", "drop_pct") + (("nominal_v",) if tree_loads is not None else ())
        # S2: shown from another 0 V, the voltage keys move by its offset (the codes decode to
        # V − offset_v); v_offset_v gives back the solve's frame, where the % and the words are
        # decided. The drop (v_ref_v − V) does not move.
        off = float(reference.get("offset_v") or 0.0) if reference and reference.get("given") else 0.0
        frame = ({"v_offset_v": off, "reference": reference.get("label", "")} if reference
                 and reference.get("given") else {})
        self.rails.append({
            "net": result.net, "label": label or result.net, "nets": list(result.nets),
            "tree": tree_loads is not None,
            "v_ref_v": result.v_ref - off, "v_lo_v": v_lo - off, "v_hi_v": v_hi - off, **frame,
            # The drop as the app shows it (RailResult.shown_drop_at): drop = drop_sign · (v_ref
            # − V), toward 0 V on a negative rail, a rise above 0 V on a ground, and on a ground
            # below 0 V (a shift) its depth below 0 V. drop_word names it: drop, rise or shift.
            "drop_sign": int(result.sign) * shift, "drop_unit": result.shown_drop_unit(),
            "drop_word": result.drop_word(),
            "drop_max_mv": max(float(result.shown_drop_at([v_lo, v_hi]).max()), 0.0) * 1e3, "cell_mm": cell,
            **judged,
            "worst": {
                "load": worst_load and {k: worst_load.get(k) for k in worst_keys},
                "max_drop_mv": worst_mv,
                "max_drop_pct": worst_mv / 10.0 / abs(result.v_ref) if result.v_ref else None,
                "power_loss_w": result.power_loss,
                "busiest_layer": busiest.name if busiest else None,
                "hotspot": top_hot and {"mean_j_a_mm2": top_hot.data.get("mean_j_a_mm2", top_hot.value),
                                        "peak_j_a_mm2": top_hot.data.get("peak_j_a_mm2"),
                                        "area_mm2": top_hot.data.get("area_mm2"),
                                        "elements": top_hot.data.get("elements"), "layer": top_hot.layer,
                                        "x_mm": top_hot.x, "y_mm": top_hot.y},
                "via": top_via and {"current_a": top_via.current, "x_mm": top_via.position[0],
                                    "y_mm": top_via.position[1], "drill_mm": top_via.drill_mm},
                "j_point_max_a_mm2": result.j_max,
            },
            "loss_breakdown_w": result.loss_breakdown(),
            "loads": loads, "sources": sources,
            "problems": [{**problem_dict(p), "kind_label": kind_label(p)} for p in problems],
            "layers": layers,
            "busiest": busiest.name if busiest else None,
            # A tree group is solved with its ground return: the caveats of a rail solved
            # alone do not apply to it.
            "assumptions": [*result.assumptions, *(RAIL_CAVEATS if tree_loads is None else ()),
                            f"Maps are sampled on {cell:.4g} mm cells. The readout gives the values at "
                            "the centre of the cell under the pointer, from the full-resolution "
                            "solution; summary numbers and problems use the full mesh."],
            "warnings": list(result.warnings),
            # Degenerate triangles left out of every maximum |J| (only when there are some)
            **({"degenerate_triangles": degenerate} if degenerate else {}),
            # A tree group's nets: each one's range, entry, drop or rise and losses, as the tree
            # document has them (shown, never judged), and how parallel links were attributed
            **(_net_split_keys(result) if tree_loads is not None else {}),
            "notes": list(notes),
            "stats": {"triangles": int(result.stats.get("triangles", 0)),
                      "unknowns": int(result.stats.get("unknowns", 0)),
                      "solve_s": result.stats.get("seconds")},
        })
        self.seconds += time.perf_counter() - t0

    # ------------------------------------------------------------------ output
    def meta(self) -> Dict[str, Any]:
        """Everything but the cells, as plain JSON data. Floats keep full precision: the
        quantisation references (v_lo_v, v_hi_v, j_hi_a_mm2) must decode to the stored step."""
        return _plain({
            "title": self.title, "board": self.board_name, "project": self.project,
            "generated": time.strftime("%Y-%m-%d %H:%M"), "version": __version__,
            "settings": _shown_settings(self.settings),
            "outline": [np.round(r, 4).tolist() for r in self.outline],
            "codes": {"v": V_CODES, "j": J_CODES},
            "cmaps": {"viridis": _cmap("viridis"), "magma": _cmap("magma")},
            "rails": self.rails,
            **({"tree": self.tree} if self.tree else {}),
        })

    def html(self) -> str:
        meta = json.dumps(self.meta(), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        # "<" only occurs inside JSON strings; as < no text can end or confuse the script
        # block ("</script>", "<!--"), and JSON.parse reads it back unchanged.
        meta = meta.replace("<", "\\u003c")
        blocks = "\n".join(f'<script type="application/octet-stream" id="{k}">{v}</script>'
                           for k, v in self.blocks.items())
        values = {"TITLE": html.escape(self.title), "STYLE": _asset("report.css"),
                  "THEME": _asset("theme.js"), "TOGGLE": THEME_TOGGLE,
                  "SCRIPT": _asset("report.js"), "META": meta, "BLOCKS": blocks}
        # One pass over the template: inserted text (net names, data) is never scanned again.
        return re.sub(r"__(TITLE|STYLE|THEME|TOGGLE|SCRIPT|META|BLOCKS)__", lambda m: values[m.group(1)],
                      _asset("report.html"))

    def write(self, path, text: Optional[str] = None) -> Path:
        """Write the report (creating folders) and return its path."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.html() if text is None else text, encoding="utf-8")
        return path

    def size_warning(self, path) -> Optional[str]:
        """A warning when the written file is above the ~30 MB ceiling (the cell size was
        estimated before all rails were in), else None."""
        size = Path(path).stat().st_size
        if size <= MAX_FILE_MB * 1e6:
            return None
        return (f"The HTML report is {size / 1e6:.1f} MB, above the {MAX_FILE_MB:g} MB aimed at: it may "
                "open slowly. Report fewer rails at a time (--rail), or write it with write_report, "
                "which resamples to fit.")


ResultLike = Union[RailResult, RailReport]


def write_report(results: Iterable[ResultLike], project: Optional[Project], path, *,
                 outline: Sequence[np.ndarray] = (), board_name: str = "", title: str = "",
                 budget_mb: float = DEFAULT_BUDGET_MB) -> Path:
    """Write one offline HTML report for solved rails and return its path.

    ``results`` are :class:`RailResult` objects (their limits are looked up in ``project``
    by net) or :class:`RailReport` items (which carry their own limits, problems and label).
    ``outline`` is the board outline (``Board.outline()``); ``board_name`` names the board.
    """
    items = [r if isinstance(r, RailReport) else RailReport(
        r, (project.rail(r.net).limits if project is not None and project.rail(r.net) else Limits()))
        for r in results]
    settings = dict(vars(project.settings)) if project is not None else {}
    name = (Path(project.path).name if project is not None and project.path else "")
    builder, text = build_report(items, title=title or f"Coppernicus report: {name or board_name or 'rails'}",
                                 board_name=board_name, outline=outline, project=name,
                                 settings=settings, budget_mb=budget_mb)
    return builder.write(path, text)


def build_report(items: Sequence[RailReport], *, title: str = "", board_name: str = "",
                 outline: Sequence[np.ndarray] = (), project: str = "",
                 settings: Optional[Mapping[str, Any]] = None,
                 budget_mb: float = DEFAULT_BUDGET_MB,
                 tree: Optional[Mapping[str, Any]] = None) -> Tuple[ReportBuilder, str]:
    """Build a report of all ``items`` and its HTML. When the first estimate of the cell size
    makes the page larger than ``MAX_FILE_MB``, the cells are coarsened and the page rebuilt,
    up to three times (coarser cells compress less well, so one step can fall short)."""
    def build(scale: float) -> ReportBuilder:
        b = ReportBuilder(title=title, board_name=board_name, outline=outline, project=project,
                          settings=settings, budget_mb=budget_mb, cell_scale=scale,
                          expected_layers=sum(len(i.result.layers) for i in items))
        for item in items:
            b.add_rail(item.result, item.limits, item.problems, item.label, item.notes,
                       item.estimated, item.judged, item.tree_loads, item.reference)
        b.tree = tree
        return b

    scale, seconds = 1.0, 0.0
    builder = build(scale)
    text = builder.html()
    for _ in range(3):
        size = len(text.encode("utf-8"))
        if size <= MAX_FILE_MB * 1e6:
            break
        seconds += builder.seconds
        scale *= 1.05 * math.sqrt(size / (0.9 * MAX_FILE_MB * 1e6))     # cells ~ 1 / side²
        builder = build(scale)
        text = builder.html()
    builder.seconds += seconds
    return builder, text


def write_tree_report(tree, doc: Mapping[str, Any], path, *, outline: Sequence[np.ndarray] = (),
                      board_name: str = "", project: str = "", title: str = "", top: int = 10,
                      settings: Optional[Mapping[str, Any]] = None,
                      budget_mb: float = DEFAULT_BUDGET_MB) -> Path:
    """The report of a power-tree solve: every group (its maps, its problems and the tree's
    own verdict for it, from ``doc``, the :func:`coppernicus.power_tree.tree_summary` of
    ``tree``), with the tree's verdict and its VRM, load and link tables."""
    from coppernicus.power_tree import group_limits
    from coppernicus.problems import find_tree_problems
    groups = {g["group"]: g for g in doc.get("groups", [])}
    # S2: a reference the user gave moves the voltage map and its readout (the document's
    # values, and the tables, stay in the solve's frame); said in each group's notes.
    reference = doc.get("reference") if (doc.get("reference") or {}).get("given") else None
    notes = ([f"The voltage map and its readout are shown from 0 V at {reference['label']} "
              f"({reference['offset_v'] * 1e3:+.3f} mV in the solve's frame); the drop or rise map, "
              "the tables and every verdict stay from the solve's 0 V."] if reference else [])
    items = []
    for key, res in tree.groups.items():
        g = groups.get(key, {})
        judged = {"verdict": g.get("verdict", "not_judged"), "limits": g.get("limits") or {},
                  "failed": g.get("failed", 0), "not_judged": g.get("not_judged") or [],
                  "verdict_note": g.get("verdict_note", "")}
        items.append(RailReport(res, group_limits(tree, key)[0], find_tree_problems(tree, key, top=top),
                                label=f"{key} ({res.kind} group)", notes=notes, judged=judged,
                                tree_loads=tree_group_loads(tree, key), reference=reference))
    meta = {k: doc.get(k) for k in ("verdict", "verdict_note", "not_judged", "vrms", "loads", "links",
                                    "warnings")}         # the tree's own warnings, the board's first
    if reference:                       # where the voltage maps are shown from (S2)
        meta["reference"] = dict(reference)
    if getattr(tree, "thermal", None) is not None and doc.get("thermal"):
        # The board temperature: its summary, and each copper layer's map inside the page.
        meta["thermal"] = {**doc["thermal"], "maps": thermal_map_images(tree.thermal, outline)}
    builder, text = build_report(items, title=title or f"Coppernicus power tree: {project or board_name}",
                                 board_name=board_name, outline=outline, project=project,
                                 settings=settings, budget_mb=budget_mb, tree=meta)
    return builder.write(path, text)


def tree_group_loads(tree, key: str) -> List[Dict[str, Any]]:
    """The loads of tree group ``key`` as the tree judged them: each load and each regulator
    input the group feeds ("U2 (input)"), with the voltage across its supply (input) and ground
    pins, its drop from its nominal voltage and the tree's verdict (``exceeds``: None when not
    judged; ``status`` says why when it could not be)."""
    from coppernicus.power_tree import segment_keys

    def mv(v):
        return None if v is None else v * 1e3
    # segments: the drop part by part (the split column; shown, never judged)
    rows = [{"name": ld.name, "current_a": ld.current_a, "nominal_v": ld.nominal_v,
             "v_across_v": ld.v_across_v, "v_worst_v": ld.v_worst_v, "drop_mv": mv(ld.drop_v),
             "drop_pct": ld.drop_pct, "exceeds": None if ld.passed is None else not ld.passed,
             "status": ld.status, **segment_keys(getattr(ld, "segments", ()))}
            for ld in tree.loads if ld.group == key]
    rows += [{"name": f"{v.name} (input)", "current_a": v.i_in_a, "nominal_v": v.input_nominal_v,
              "v_across_v": v.v_in_worst_v, "v_worst_v": v.v_in_worst_v, "drop_mv": mv(v.input_drop_v),
              "drop_pct": v.input_drop_pct,
              "exceeds": None if v.input_passed is None else not v.input_passed,
              "status": v.input_status, **segment_keys(getattr(v, "segments", ()))}
             for v in tree.vrms if v.input_net and v.input_group == key]
    return rows


def _net_split_keys(result: RailResult) -> Dict[str, Any]:
    """A tree group's ``net_split`` rows (:func:`coppernicus.power_tree.net_split_rows`) and its
    ``split_note`` when it has one, for the page."""
    from coppernicus.power_tree import net_split_rows
    note = getattr(result, "split_note", "")
    return {"net_split": net_split_rows(result), **({"split_note": note} if note else {})}


def thermal_map_images(temp, outline: Sequence[np.ndarray] = (), dpi: int = 110) -> List[Dict[str, str]]:
    """The board temperature's map of each copper layer (:func:`coppernicus.temperature.write_png`,
    every layer on one scale from the ambient to the peak) as a PNG data URI, for the page."""
    import tempfile

    from coppernicus.temperature import write_png
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        for m in temp.maps:
            png = Path(tmp) / "layer.png"
            write_png(temp, m.layer_name, png, outline, dpi=dpi)
            out.append({"layer": m.layer_name,
                        "png": "data:image/png;base64," + base64.b64encode(png.read_bytes()).decode("ascii")})
    return out


# The button in every page's header that switches the theme (report_assets/theme.js); it names
# the theme it switches to, and the pages open dark.
THEME_TOGGLE = ('<button id="theme-toggle" type="button" aria-label="Switch to the light theme" '
                'title="Switch to the light theme">\u2600 Light</button>')

# The ac, noise and tolerance pages: report.css's palette, dark unless data-theme="light".
AC_PAGE_CSS = "\n".join([
    ":root { color-scheme: dark; --bg: #16191c; --fg: #e6e9ec; --muted: #9aa5b0; --line: #2c3238;",
    "  --panel: #1e2226; --fail: #ef6b6b; --warn: #d9a545; }",
    ':root[data-theme="light"] { color-scheme: light; --bg: #ffffff; --fg: #1d2125; --muted: #5f6b76;',
    "  --line: #d9dee3; --panel: #f5f7f9; --fail: #c62828; --warn: #9a6700; }",
    "body { font: 14px/1.45 system-ui, sans-serif; margin: 0 auto; max-width: 1100px; padding: 16px;",
    "  color: var(--fg); background: var(--bg); }",
    "header { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }",
    "#theme-toggle { flex: none; font: inherit; font-size: 12.5px; padding: 3px 9px; cursor: pointer;",
    "  border: 1px solid var(--line); border-radius: 6px; background: var(--panel); color: var(--fg); }",
    "h1 { font-size: 20px; } h2 { font-size: 16px; margin-top: 28px; }",
    ".muted { color: var(--muted); font-weight: normal; } .verdict { font-weight: 600; }",
    "/* The plots are PNGs on white, as written to --out: shown on a light panel in both themes. */",
    "img { box-sizing: border-box; width: 100%; max-width: 900px; height: auto; display: block;",
    "  margin: 8px 0; background: #fff; padding: 6px; border: 1px solid var(--line); border-radius: 8px; }",
    # A plot follows the page's theme: in dark its light PNG (the file on disk, unchanged) is shown
    # inverted with its hues turned back, so the panel goes dark and red stays red. Maps keep
    # their colour scales in both themes.
    ':root[data-theme="dark"] img.plot { filter: invert(0.88) hue-rotate(180deg); }',
    "table { border-collapse: collapse; width: 100%; margin: 8px 0; }",
    "th, td { border-bottom: 1px solid var(--line); padding: 4px 8px; text-align: left; }",
    "th.num, td.num { text-align: right; font-variant-numeric: tabular-nums; }",
])


def _page_top(head: str, where: str, css: str) -> List[str]:
    """The start of an ac, noise or tolerance page, down to its header: dark by default, the
    theme script in the head (a kept choice applies before the page is drawn) and the theme
    button beside the title."""
    return ["<!doctype html>", '<html lang="en" data-theme="dark"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{html.escape(head)}</title>", f"<style>{css}</style>",
            f"<script>{_asset('theme.js')}</script></head><body>",
            f"<header><div><h1>{html.escape(head)}</h1><p class=muted>{html.escape(where)}</p></div>"
            f"{THEME_TOGGLE}</header>"]


def write_ac_report(doc: Mapping[str, Any], path, *, project: str = "", board_name: str = "",
                    title: str = "") -> Path:
    """One offline HTML page of an AC impedance document (``coppernicus ac``'s summary): the
    verdict, and per rail its |Z|(f) plot (the PNG the solve wrote, kept inside the page), its
    probes with their worst |Z| against their targets, the assumptions and the warnings."""
    from coppernicus.impedance import hz_text, ohm_text

    def esc(x) -> str:
        return html.escape(str(x if x is not None else "–"))

    def judged(passed) -> str:
        return "FAIL" if passed is False else "pass" if passed else "not judged"
    parts = []
    for r in doc.get("rails", []):
        png = Path(r.get("png_file") or "")
        data = base64.b64encode(png.read_bytes()).decode("ascii") if png.is_file() else ""
        img = (f'<img class="plot" src="data:image/png;base64,{data}" alt="|Z|(f) of {esc(r["rail"])}">'
               if data else "")
        rows = "".join(
            f"<tr><td>{esc(p['name'])}</td><td>{esc(p['net'])}</td>"
            f"<td class=num>{esc(ohm_text(p.get('worst_z_ohm')))}</td>"
            f"<td class=num>{esc(hz_text(p.get('worst_hz')))}</td>"
            f"<td class=num>{esc(ohm_text(p.get('target_ohm')))}</td>"
            f"<td>{esc(judged(p.get('passed')))}</td></tr>" for p in r.get("probes", []))
        notes = "".join(f"<li>{esc(a)}</li>" for a in r.get("assumptions", []))
        warns = "".join(f"<li>{esc(w)}</li>" for w in r.get("warnings", []))
        parts += [f"<section><h2>Rail {esc(r['rail'])} <span class=muted>(ground {esc(r.get('ground'))}, "
                  f"source {esc(r.get('source'))})</span></h2>", img,
                  "<table><thead><tr><th>Probe</th><th>Net</th><th class=num>Worst |Z|</th>"
                  "<th class=num>At</th><th class=num>Target</th><th>Verdict</th></tr></thead>",
                  f"<tbody>{rows}</tbody></table>",
                  f"<details><summary>Assumptions</summary><ul>{notes}</ul></details>",
                  f"<h3>Warnings</h3><ul>{warns}</ul>" if warns else "", "</section>"]
    head = title or f"Coppernicus impedance: {project or board_name}"
    where = " · ".join(x for x in (f"Project {project}" if project else "",
                                   f"board {board_name}" if board_name else "") if x)
    page = "\n".join([
        *_page_top(head, where, AC_PAGE_CSS),
        f"<p class=verdict>Verdict: {esc(doc.get('verdict'))}. {esc(doc.get('verdict_note', ''))}</p>",
        *parts,
        f"<p class=muted>Generated by Coppernicus {esc(__version__)}. Board files were only read. This "
        "page works offline: everything it shows is inside this file. Verdicts only against the "
        "probes' own targets.</p>", "</body></html>", ""])
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out


NOISE_PAGE_CSS = AC_PAGE_CSS + "\n" + "\n".join([
    "figure { margin: 12px 0; } figcaption { color: var(--muted); font-size: 13px; }",
    ".scroll { overflow-x: auto; } td.fail { color: var(--fail); font-weight: 600; }",
    "td.num { white-space: nowrap; }",
])


def _mv_text(x) -> str:
    """A voltage given in mV, in mV below 1 V and in V above (as ``coppernicus noise``)."""
    if x is None:
        return "–"
    return f"{x / 1e3:.4g} V" if abs(x) >= 999.95 else f"{x:.4g} mV"


def _noise_image_label(png: str) -> str:
    stem = Path(png).stem
    if stem.endswith("_h_field"):
        return "H field 5 mm above the top copper, strongest harmonic (an indicator, never judged)"
    if stem.endswith("_e_field"):
        return "E field 5 mm above the top copper, strongest harmonic (an indicator, never judged)"
    return "Waveforms: switch node, inductor current, ripple and each victim's receiver voltage"


def write_noise_report(doc: Mapping[str, Any], path, *, project: str = "", board_name: str = "",
                       title: str = "") -> Path:
    """One offline HTML page of a ``noise`` document (``coppernicus noise``'s summary): the
    verdict, and per aggressor its waveforms and field-map PNGs (the files the solve wrote, kept
    inside the page), the ripple (never judged), the victims with their peak, margin, verdict
    and reason, the stand-ins, the assumptions and the warnings."""
    from coppernicus.coupled_noise import margin_words, victim_verdict_words
    from coppernicus.impedance import hz_text

    def esc(x) -> str:
        return html.escape(str(x if x is not None else "–"))

    def num(x, fmt: str = ".4g", scale: float = 1.0) -> str:
        return "–" if x is None else format(x * scale, fmt)
    parts = []
    for a in doc.get("aggressors", []):
        name = a.get("aggressor")
        figures = []
        for png in a.get("png_files", []):
            p = Path(png or "")
            if not p.is_file():
                continue
            label = _noise_image_label(png)
            data = base64.b64encode(p.read_bytes()).decode("ascii")
            kind = "map" if Path(png).stem.endswith(("_h_field", "_e_field")) else "plot"
            figures.append(f'<figure><img class="{kind}" src="data:image/png;base64,{data}" '
                           f'alt="{esc(label)} of '
                           f'{esc(name)}"><figcaption>{esc(label)}</figcaption></figure>')
        point = ", ".join([
            f"{num(a.get('vin_v'), 'g')} V → {num(a.get('vout_v'), 'g')} V", f"{num(a.get('iout_a'))} A",
            f"duty {num(a.get('duty'))}", hz_text(a.get("fsw_hz")),
            f"edges {num(a.get('rise_s'), 'g', 1e9)} / {num(a.get('fall_s'), 'g', 1e9)} ns"])
        loops = "".join(
            f"<li>phase {esc(h.get('phase'))}: hot loop {esc(num(h.get('loop_l_h'), '.3g', 1e9))} nH, "
            f"switch node {esc(num(h.get('c_sw_f'), '.4g', 1e12))} pF; "
            + (f"rings at {esc(hz_text(h.get('f_ring_hz')))}, ζ {esc(num(h.get('zeta'), '.3g'))}"
               if h.get("f_ring_hz") else "no ringing") + "</li>" for h in a.get("hot_loops", []))
        ripple = "".join(
            f"<tr><td>{esc(r.get('name'))}</td><td>{esc(r.get('where'))}</td>"
            f"<td>{esc(r.get('net'))} − {esc(r.get('ground_net'))}</td>"
            f"<td class=num>{esc(_mv_text(r.get('pp_20mhz_mv')))}</td>"
            f"<td class=num>{esc(_mv_text(r.get('below_20mhz_mv')))} / "
            f"{esc(_mv_text(r.get('above_20mhz_mv')))}</td>"
            f"<td class=num>{esc(_mv_text(r.get('pp_mv')))}</td>"
            f"<td class=num>{esc(_mv_text(r.get('rms_mv')))}</td></tr>" for r in a.get("ripple", []))
        rows = []
        for v in a.get("victims", []):
            verdict, reason = victim_verdict_words(v, a.get("failed", []))
            rows.append(f"<tr><td>{esc(v.get('name'))}</td><td>{esc(v.get('net'))}</td>"
                        f"<td class=num>{esc(_mv_text(v.get('peak_mv')))}</td>"
                        f"<td>{esc(v.get('dominant') or '–')}</td>"
                        f"<td class=num>{esc(margin_words(v.get('margin_mv')))}</td>"
                        f"<td class=num>{esc(num(v.get('ratio'), '.3g', 100.0))}</td>"
                        f"<td{' class=fail' if verdict == 'FAIL' else ''}>{esc(verdict)}</td>"
                        f"<td>{esc(reason)}</td></tr>")
        stand_ins = list(a.get("stand_ins", []))
        stand_ins += [f"{v.get('name')}: {s}" for v in a.get("victims", []) for s in v.get("stand_ins", [])
                      if s not in a.get("stand_ins", [])]
        stand = ("<ul>" + "".join(f"<li>{esc(s)}</li>" for s in stand_ins) + "</ul>" if stand_ins else
                 "<p>None: no KiPI default stands in for a value.</p>")
        e = a.get("emi") or {}
        radiated = ""
        if e.get("radiated_dbuv_m") is not None:
            limit = (f"CISPR 32 class B {num(e.get('cispr32_b_dbuv_m'), '.0f')} dBµV/m for scale"
                     if e.get("cispr32_b_dbuv_m") is not None else "below the 30 MHz band")
            radiated = (f"<p>Radiated estimate at {esc(num(e.get('distance_m'), 'g'))} m: "
                        f"{esc(num(e.get('radiated_dbuv_m'), '.1f'))} dBµV/m at "
                        f"{esc(hz_text(e.get('radiated_hz')))} ({esc(limit)}; never judged).</p>")
        notes = "".join(f"<li>{esc(x)}</li>" for x in a.get("assumptions", []))
        warns = "".join(f"<li>{esc(w)}</li>" for w in a.get("warnings", []))
        parts += [f"<section><h2>Aggressor {esc(name)} <span class=muted>(source {esc(a.get('vrm'))}, "
                  f"{esc(a.get('topology'))})</span></h2>", f"<p>{esc(point)}</p>",
                  f"<ul>{loops}</ul>" if loops else "",
                  f"<p class=verdict>Victims: {esc(a.get('verdict') or 'partial')}. "
                  f"{esc(a.get('verdict_note', ''))}</p>", *figures,
                  "<h3>Ripple (never judged)</h3><div class=scroll><table><thead><tr><th>Ripple</th>"
                  "<th>Where</th><th>Between</th><th class=num>p-p, 20 MHz</th>"
                  "<th class=num>Below / above, 20 MHz</th><th class=num>p-p, full band</th>"
                  f"<th class=num>RMS</th></tr></thead><tbody>{ripple}</tbody></table></div>",
                  "<h3>Victims</h3><div class=scroll><table><thead><tr><th>Victim</th><th>Net</th>"
                  "<th class=num>Peak</th><th>Mostly</th><th class=num>Margin</th>"
                  "<th class=num>% of margin</th><th>Verdict</th><th>Reason</th></tr></thead>"
                  f"<tbody>{''.join(rows)}</tbody></table></div>",
                  "<h3>Stand-ins</h3><p class=muted>KiPI defaults standing in for a value: while one "
                  "is in play, a victim with a margin is not judged, whatever its peak.</p>", stand,
                  radiated, f"<details><summary>Assumptions</summary><ul>{notes}</ul></details>",
                  f"<h3>Warnings</h3><ul>{warns}</ul>" if warns else "", "</section>"]
    head = title or f"Coppernicus ripple and noise: {project or board_name}"
    where = " · ".join(x for x in (f"Project {project}" if project else "",
                                   f"board {board_name}" if board_name else "") if x)
    top_warns = "".join(f"<li>{esc(w)}</li>" for w in doc.get("warnings", []))
    page = "\n".join([
        *_page_top(head, where, NOISE_PAGE_CSS),
        f"<p class=verdict>Verdict: {esc(doc.get('verdict'))}. {esc(doc.get('verdict_note', ''))}</p>",
        f"<h3>Warnings</h3><ul>{top_warns}</ul>" if top_warns else "",
        *parts,
        f"<p class=muted>Generated by Coppernicus {esc(__version__)}. Board files were only read. This "
        "page works offline: everything it shows is inside this file. Verdicts only against the "
        "victims' noise margins; the ripple, the near field and the radiated estimate are never "
        "judged.</p>", "</body></html>", ""])
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out


SI_MEASURE_KEYS = (  # (measurement key, column, scale, unit) of the si solve table, per probe and edge
    ("v_max_v", "highest", 1.0, "V"), ("v_min_v", "lowest", 1.0, "V"),
    ("overshoot_v", "overshoot", 1.0, "V"), ("undershoot_v", "undershoot", 1.0, "V"),
    ("rise_time_s", "rise", 1e12, "ps"), ("fall_time_s", "fall", 1e12, "ps"),
    ("t_50_s", "50 % at", 1e9, "ns"), ("settling_time_s", "settling", 1e12, "ps"),
    ("ringback_margin_v", "ringback margin", 1.0, "V"),
    ("noise_margin_high_v", "noise margin high", 1.0, "V"),
    ("noise_margin_low_v", "noise margin low", 1.0, "V"),
)


def _si_esc(x) -> str:
    return html.escape(str(x if x is not None else "–"))


def _si_num(x, fmt: str = ".4g", scale: float = 1.0) -> str:
    return "–" if x is None else format(x * scale, fmt)


#: The most samples one waveform curve keeps in the page (the size bound); a longer curve is decimated.
SI_PLOT_MAX_SAMPLES = 4000


def _si_finite(x):
    """A number for the page's JSON, or None for a value JSON cannot hold (NaN, infinity)."""
    return x if isinstance(x, (int, float)) and math.isfinite(x) else None


def _si_json(obj) -> str:
    """``obj`` as JSON that is safe inside a ``<script>`` element (no ``<`` and no non-ASCII character)."""
    return json.dumps(obj, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")


SiWaves = Dict[Tuple[str, str], Tuple[np.ndarray, Dict[str, np.ndarray]]]


def _si_read_waves(path, cache: Dict[str, Any]) -> SiWaves:
    """The waveform CSV a solve or a sweep wrote, as {(run, corner): (times_s, {pin: volts})} (run "" for a
    solve's file); a missing or unreadable file is {}. The lines of a disclaimer (``# ...``) are skipped."""
    key = str(path or "")
    if key in cache:
        return cache[key]
    out: SiWaves = {}
    cache[key] = out
    if not key or not Path(key).is_file():
        return out
    import csv
    try:
        with open(key, newline="", encoding="utf-8") as fh:
            rows = [r for r in csv.reader(fh) if r and not r[0].startswith("#")]
        head, rows = rows[0], rows[1:]
        c_run, c_corner, c_t = (head.index("run") if "run" in head else None), head.index("corner"), \
            head.index("time_s")
        pins = {k: h[:-2] for k, h in enumerate(head) if h.endswith("_v")}
        groups: Dict[Tuple[str, str], List[List[str]]] = {}
        for r in rows:
            groups.setdefault((r[c_run] if c_run is not None else "", r[c_corner]), []).append(r)
        for k, g in groups.items():
            out[k] = (np.array([float(r[c_t]) for r in g]),
                      {pin: np.array([float(r[i]) for r in g]) for i, pin in pins.items()})
    except (OSError, ValueError, IndexError):
        out.clear()
    return out


#: The turning points a decimated curve keeps: every peak and dip the curve leaves by more than this share of
#: its probe's swing (%); raised step by step (``SI_PLOT_TURN_STEPS``) when the turns alone would take more
#: than half the bound, and dropped (only the stretches' lowest and highest) when even the last is too many.
SI_PLOT_TURN_STEPS = (1.0, 2.0, 5.0, 10.0, 20.0, 50.0)


def _si_turns(v: np.ndarray, h: float) -> List[int]:
    """The indices of ``v``'s turning points that the curve leaves by more than ``h`` (volts) before it
    turns back: each peak it falls more than ``h`` below, each dip it rises more than ``h`` above (and the
    last extreme it reached); a flat one by both its ends. Samples that are not finite are passed over."""
    fin = np.flatnonzero(np.isfinite(v))
    if len(fin) < 2:
        return []
    w = v[fin]
    d = np.diff(w)
    # between two consecutive candidates the curve is monotonic, so its extremes are among them
    cand = np.flatnonzero((d[:-1] * d[1:] <= 0) & ((d[:-1] != 0) | (d[1:] != 0))) + 1
    seq = [0, *cand.tolist(), len(w) - 1]
    turns: List[int] = []
    trend, hi, lo, ext = 0, 0, 0, 0
    for i in seq[1:]:
        x = w[i]
        if trend == 0:                       # no direction yet: wait for a move of more than h
            if x > w[hi]:
                hi = i
            if x < w[lo]:
                lo = i
            if w[hi] - w[lo] > h:
                turns.append(lo if lo < hi else hi)
                trend, ext = (1, hi) if lo < hi else (-1, lo)
        elif trend > 0:                      # rising: ext is the highest so far
            if x > w[ext]:
                ext = i
            elif w[ext] - x > h:
                turns.append(ext)
                trend, ext = -1, i
        else:                                # falling: ext is the lowest so far
            if x < w[ext]:
                ext = i
            elif x - w[ext] > h:
                turns.append(ext)
                trend, ext = 1, i
    if trend != 0:
        turns.append(ext)
    out = set()
    for i in turns:                          # a flat peak or dip: both its ends (the edges leave from them)
        a = b = i
        while a > 0 and w[a - 1] == w[i]:
            a -= 1
        while b < len(w) - 1 and w[b + 1] == w[i]:
            b += 1
        out.update((a, b))
    return sorted(int(fin[i]) for i in out)


def _si_keep(volts: Mapping[str, np.ndarray], limit: int) -> Tuple[np.ndarray, Optional[float]]:
    """The samples a curve keeps, and the share of the swing (%) its turning points were kept above (None:
    every sample kept, or too many turns: the stretches only). All the samples up to ``limit``; above it the
    first and the last, every turning point of every probe the curve leaves by more than that share of the
    probe's swing (:func:`_si_turns`; 1 %, raised while those alone would take more than half of ``limit``),
    and, of each stretch of equal length, the lowest and the highest sample of every probe (so each
    probe's lowest and highest sample stays). At most ``limit`` samples."""
    n = len(next(iter(volts.values()))) if volts else 0
    if n <= limit:
        return np.arange(n), None
    turns: set = set()
    pct: Optional[float] = None
    for step in SI_PLOT_TURN_STEPS:
        found: set = set()
        for v in volts.values():
            fin = v[np.isfinite(v)]
            swing = float(fin.max() - fin.min()) if len(fin) else 0.0
            if swing > 0:
                found.update(_si_turns(v, swing * step / 100.0))
        if len(found) <= limit // 2:
            turns, pct = found, step
            break
    buckets = max(1, (limit - 2 - len(turns)) // (2 * len(volts)))
    keep = {0, n - 1} | turns
    for b in range(buckets):
        lo, hi = b * n // buckets, (b + 1) * n // buckets
        for v in volts.values():
            seg = v[lo:hi]
            if len(seg) and np.isfinite(seg).any():
                keep.update((lo + int(np.nanargmin(seg)), lo + int(np.nanargmax(seg))))
    return np.array(sorted(keep)), pct


def _si_curve(label: str, run: str, corner: str, times: np.ndarray, volts: Mapping[str, np.ndarray],
              pins: Sequence[str]) -> Dict[str, Any]:
    cols = {p: volts[p] for p in pins if p in volts}
    idx, pct = _si_keep(cols, SI_PLOT_MAX_SAMPLES)
    return {"label": label, "run": run, "corner": corner, "samples": len(times), "shown": len(idx),
            "turn_pct": pct, "t": [_si_finite(float(x)) for x in times[idx]],
            "v": {p: [_si_finite(float(x)) for x in c[idx]] for p, c in cols.items()}}


def _si_probe_specs(ch: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Per probe: its role, the thresholds (VIL, VIH) each corner's edges were measured against, and the
    driver's levels of each corner (an IBIS driver's are per corner, under ``model.driver.corners``; a simple
    driver's the same at every corner), each with the corners it holds for, as the waveform PNG drew them."""
    corners = ch.get("corners", {})
    drv = (ch.get("model") or {}).get("driver") or {}
    per = drv.get("corners") or {}
    lv: Dict[Tuple[str, float], List[str]] = {}
    for corner in corners or [""]:
        src = per.get(corner) or {}
        for name, key in (("driver low", "v_low_v"), ("driver high", "v_high_v")):
            v = _si_finite(src.get(key))
            v = _si_finite(drv.get(key)) if v is None else v
            if v is not None:
                lv.setdefault((name, v), [])
                if corner and corner not in lv[(name, v)]:
                    lv[(name, v)].append(corner)
    levels = [{"name": name, "v": v, "corners": cs} for (name, v), cs in lv.items()]
    specs = []
    for pin in ch.get("probes", []):
        found: Dict[Tuple[str, float], List[str]] = {}
        role = None
        for corner, c in corners.items():
            probe = (c.get("probes") or {}).get(pin) or {}
            role = role or probe.get("role")
            for edge in probe.get("edges", []):
                for name, key in (("VIL", "vinl_v"), ("VIH", "vinh_v")):
                    v = _si_finite(edge.get(key))
                    if v is not None and corner not in found.setdefault((name, v), []):
                        found[(name, v)].append(corner)
        specs.append({"pin": pin, "role": role or "", "corners": list(corners),
                      "thresholds": [{"name": n, "v": v, "corners": cs}
                                     for (n, v), cs in sorted(found.items())],
                      "levels": levels})
    return specs


def _si_decimation_note(curves: Sequence[Mapping[str, Any]]) -> str:
    """What the page says of the decimation (:func:`_si_keep`), from what each cut curve kept."""
    cut = [c for c in curves if c["shown"] < c["samples"]]
    if not cut:
        return "Every sample of every curve is shown."
    most = max(c["samples"] for c in cut)
    head = (f"{len(cut)} of {len(curves)} curve(s) have more than {SI_PLOT_MAX_SAMPLES} samples (up to "
            f"{most}); each is shown with at most {SI_PLOT_MAX_SAMPLES}: its first and last sample, ")
    pcts = [c.get("turn_pct") for c in cut]
    turns = (f"every peak and dip it leaves by more than {max(p for p in pcts if p is not None):g} % of the "
             "probe's swing, " if any(p is not None for p in pcts) else "")
    many = sum(p is None for p in pcts)
    many = (f" {many} curve(s) turn too often for that: they keep only the lowest and highest sample of "
            "each stretch, so a peak and a dip inside one stretch may merge." if many else "")
    return (head + turns + "and the lowest and highest sample of every probe in each stretch of equal "
            f"length.{many} The tables and the CSV hold every value.")


def _si_plot(kind: str, data: Mapping[str, Any], title: str, caption: str, note: str = "") -> str:
    """A figure the page's script draws from ``data`` (the document's own numbers, as JSON in the page)."""
    return (f'<figure class="siplot" data-kind="{kind}"><div class="siplot-title">{_si_esc(title)}</div>'
            '<div class="siplot-body"></div>'
            '<noscript><p class=muted>The plot needs JavaScript; the tables below hold the numbers.</p>'
            f"</noscript><figcaption>{_si_esc(caption)}{(' ' + _si_esc(note)) if note else ''}</figcaption>"
            f'<script type="application/json" class="si-plot-data">{_si_json(data)}</script></figure>')


def _si_waves_figure(ch: Mapping[str, Any], title: str, series: Sequence[Tuple[str, str, str]],
                     cache: Dict[str, Any], caption: str) -> str:
    """The waveform plot of a channel: one panel per probe, one curve per entry of ``series`` ((label, run,
    corner)); the thresholds drawn and named; nothing (a note) when the CSV the solve wrote is not there."""
    waves = _si_read_waves(ch.get("waveform_csv"), cache)
    pins = list(ch.get("probes", []))
    curves = [_si_curve(label, run, corner, *waves[(run, corner)], pins)
              for label, run, corner in series if (run, corner) in waves]
    if not curves:
        gone = Path(ch.get("waveform_csv") or "").name
        return (f"<p class=muted>No waveform plot: the waveform file ({_si_esc(gone)}) "
                "was not found next to the document.</p>")
    data = {"probes": _si_probe_specs(ch), "curves": curves}
    return _si_plot("waves", data, title, caption, _si_decimation_note(curves))


def _si_z0_data(ch: Mapping[str, Any]) -> Dict[str, Any]:
    """The Z0 profile of every route as the document holds it: per section its place along the route, Z0, the
    band of its estimate, its accuracy class and verdict; the discontinuities and the Z0 limits."""
    ext = ch.get("extraction") or {}
    legs = {leg["index"]: leg for leg in ext.get("legs", [])}
    keys = ("start_mm", "end_mm", "layer", "width_mm", "z_ohm", "z_low_ohm", "z_high_ohm", "estimate_pct",
            "estimate_reliable", "accuracy", "accuracy_reason", "verdict", "verdict_reason", "no_reference")
    routes = []
    for r in ext.get("routes", []):
        sections = []
        for k, idx in enumerate(r["legs"]):
            off, leg = r["offsets_mm"][k], legs.get(idx, {})
            for s in leg.get("segments", []):
                d = {key: _si_finite(s[key]) if isinstance(s.get(key), float) else s.get(key) for key in keys}
                d.update(start_mm=off + s["start_mm"], end_mm=off + s["end_mm"], leg=idx, net=leg.get("net"))
                sections.append(d)
        routes.append({"name": r["name"], "length_mm": r["length_mm"], "sections": sections,
                       "markers": [{"kind": m["kind"], "start_mm": m["start_mm"], "end_mm": m["end_mm"],
                                    "items": m["items"]} for m in r.get("markers", [])]})
    lim = ext.get("z0_limits") or {}
    return {"routes": routes,
            "limits": [{"name": k, "v": v} for k, v in sorted(lim.items()) if v is not None]}


def _si_z0_figure(ch: Mapping[str, Any]) -> str:
    data = _si_z0_data(ch)
    if not data["routes"]:
        return ""
    return _si_plot("z0", data, "Z0 profile along each route",
                    "Z0 profile along each route (si extract's): a step per section, its estimate as a band, "
                    "dashed where the section is not within the extraction target, the Z0 limits dashed red.")


def _si_table(head: str, columns: Sequence[str], rows: Sequence[str], note: str = "") -> str:
    ths = "".join(f"<th{' class=num' if c.endswith(')') else ''}>{_si_esc(c)}</th>" for c in columns)
    return (f"<h3>{_si_esc(head)}</h3>" + (f"<p class=muted>{_si_esc(note)}</p>" if note else "")
            + f"<div class=scroll><table><thead><tr>{ths}</tr></thead><tbody>{''.join(rows)}"
            "</tbody></table></div>")


def _si_mode_line(doc: Mapping[str, Any]) -> str:
    """The extraction's mode and target in use (owner ruling 2026-12-05), or "" for a document without."""
    mode = doc.get("extraction_mode") or {}
    return f"<p class=accuracy>Extraction: {_si_esc(mode['text'])}</p>" if mode.get("text") else ""




def _si_page_top(head: str, where: str, doc: Mapping[str, Any]) -> List[str]:
    """:func:`_page_top` of an SI page; a super quick document's disclaimer (owner ruling 2026-12-07) is the
    first thing in its body, before the header."""
    top = _page_top(head, where, NOISE_PAGE_CSS + "\n" + _asset("si_plots.css"))
    if doc.get("disclaimer"):
        top.insert(len(top) - 1, f"<p class=fail>{_si_esc(doc['disclaimer'])}</p>")
    return top


def _si_accuracy_line(corner: str, c: Mapping[str, Any]) -> str:
    a, n = c.get("accuracy", {}), _si_num
    within = "within" if a.get("within_target") else "above: reported, never a fail"
    return (f"<p class=accuracy>Accuracy ({_si_esc(corner)}): time step "
            f"{n(c.get('step_s'), '.4g', 1e12)} ps; timestep error "
            f"{n(a.get('timestep_err_v'), '.3g', 1e3)} mV = "
            f"{n(a.get('timestep_err_pct_of_swing'), '.3g')} % of the swing (target "
            f"{n(a.get('target_pct_of_swing'), 'g')} %, {within}); extraction error "
            f"{n(a.get('extraction_err_pct'), '.3g')} %</p>")


def _si_measure_rows(corner: str, c: Mapping[str, Any]) -> List[str]:
    rows = []
    for pin, probe in c.get("probes", {}).items():
        for k, m in enumerate(probe.get("edges", [])):
            cells = "".join(f"<td class=num>{_si_esc(_si_num(m.get(key), '.4g', scale))}</td>"
                            for key, _, scale, _ in SI_MEASURE_KEYS)
            direction = (m.get("edge") or {}).get("direction")
            rows.append(f'<tr data-measure="{_si_esc(corner)}:{_si_esc(pin)}:{k}"><td>{_si_esc(pin)}</td>'
                        f"<td>{_si_esc(probe.get('role'))}</td><td>{k} ({_si_esc(direction)})</td>"
                        f"<td>{'yes' if m.get('arrived', True) else 'no'}</td>"
                        f"<td>{'yes' if m.get('settled') else 'no'}</td>{cells}</tr>")
    return rows


def _si_delay_rows(c: Mapping[str, Any]) -> List[str]:
    def ps(x) -> str:
        return f"<td class=num>{_si_esc(_si_num(x, '.4g', 1e12))}</td>"
    return [f"<tr><td>{_si_esc(d.get('receiver'))}</td><td>{_si_esc(d.get('edge_index'))}</td>"
            f"{ps(d.get('delay_50_s'))}{ps(d.get('delay_threshold_first_s'))}"
            f"{ps(d.get('delay_threshold_last_s'))}</tr>" for d in c.get("delays", [])]


def _si_verdict_rows(c: Mapping[str, Any]) -> List[str]:
    from coppernicus.signal_integrity import ranked_key, ranked_keys
    rows = []
    skip = ranked_keys(dict(c))
    for v in c.get("verdicts", []):
        if ranked_key(v) in skip:
            continue                                     # merely ranked: the measurement table holds it
        verdict = str(v.get("verdict")).upper().replace("_", " ")
        src = (v.get("source") or {}).get("text", "")
        e = _si_esc
        rows.append(f'<tr data-item="{e(v.get("item"))}" data-edge="{e(v.get("edge_index"))}" '
                    f'data-probe="{e(v.get("probe"))}"><td>{e(v.get("probe"))}</td>'
                    f"<td>{e(v.get('edge_index'))}</td><td>{e(v.get('item'))}</td>"
                    f"<td class=num>{e(_si_num(v.get('value')))}</td>"
                    f"<td class=num>{e(_si_num(v.get('limit')))}</td>"
                    f"<td{' class=fail' if verdict == 'FAIL' else ''}>{e(verdict)}</td>"
                    f"<td>{e(src)}</td><td>{e(v.get('reason') or '')}</td></tr>")
    return rows


def _si_z0_rows(ch: Mapping[str, Any]) -> List[str]:
    """The Z0 sections that decide the channel's verdict (failed or not judged; Step D review S I1)."""
    from coppernicus.signal_integrity import z0_entries
    e, rows = _si_esc, []
    for x in z0_entries(dict(ch)):
        verdict = str(x.get("verdict")).upper().replace("_", " ")
        rows.append(f'<tr data-check="z0" data-item="{e(x.get("item"))}"><td>{e(x.get("item"))}</td>'
                    f"<td class=num>{e(_si_num(x.get('z_ohm')))}</td>"
                    f"<td class=num>{e(_si_num(x.get('limit_ohm')))}</td>"
                    f"<td{' class=fail' if verdict == 'FAIL' else ''}>{e(verdict)}</td>"
                    f"<td>{e((x.get('source') or {}).get('text', ''))}</td>"
                    f"<td>{e(x.get('reason') or '')}</td></tr>")
    return rows


def _si_channel_html(ch: Mapping[str, Any], *, run: str = "", cache: Optional[Dict[str, Any]] = None,
                     z0_plot: bool = True) -> List[str]:
    """One channel's section. ``run``: the sweep run whose rows of the shared waveform file are this
    channel's ("" for a solve's own file); ``z0_plot`` False for a run that reused the nominal's
    extraction."""
    cache = {} if cache is None else cache
    e, n, name = _si_esc, _si_num, ch.get("name")
    if "error" in ch:
        err = ch["error"]
        what = "Not judged" if ch.get("verdict") == "not_judged" else "Error"   # Task 3.3: a model not there
        return [f"<section><h2>Channel {e(name)}: not solved</h2>",
                f"<p class=verdict>{what} ({e(err.get('code'))}): {e(err.get('message'))}</p>",
                f"<p class=muted>{e(err.get('hint'))}</p></section>"]
    st = ch.get("stimulus", {})
    out = [f"<section><h2>Channel {e(name)} <span class=muted>({e(st.get('kind'))} stimulus, t_r "
           f"{n(st.get('t_r_s'), '.4g', 1e12)} ps, window {n(st.get('window_stop_s'), '.4g', 1e9)} ns)"
           "</span></h2>",
           f"<p class=verdict>Verdict: {e(ch.get('verdict'))} (Z0 {e(ch.get('z0_verdict'))}, waveforms "
           f"{e(ch.get('waveform_verdict'))}). {e(ch.get('verdict_note'))}</p>",
           _si_waves_figure(ch, f"Waveforms of {name}", [(c, run, c) for c in ch.get("corners", {})], cache,
                            "Waveforms per probe, corners overlaid; the receiver's thresholds dashed, the "
                            "driver's levels dotted."),
           _si_z0_figure(ch) if z0_plot else ""]
    z0_rows = _si_z0_rows(ch)
    if z0_rows:
        out.append(_si_table("Z0 sections that decide the verdict", ["Section", "Z0 (Ω)", "Limit (Ω)",
                                                                      "Verdict", "Source", "Reason"],
                             z0_rows, note="Each section failed or not judged against the channel's Z0 "
                                           "limits (si extract's rule); the passing ones are in the Z0 "
                                           "profile."))
    measure_cols = ["Probe", "Role", "Edge", "Arrived", "Settled",
                    *[f"{label} ({unit})" for _, label, _, unit in SI_MEASURE_KEYS]]
    for corner, c in ch.get("corners", {}).items():
        out += [_si_accuracy_line(corner, c),
                _si_table(f"Measurements ({corner})", measure_cols, _si_measure_rows(corner, c)),
                _si_table("Delays, pad to pad", ["Receiver", "Edge", "50 % (ps)",
                                                 "to the threshold, first (ps)", "last (ps)"],
                          _si_delay_rows(c)),
                _si_table(f"Verdicts ({corner})", ["Probe", "Edge", "Item", "Value (–)", "Limit (–)",
                                                   "Verdict", "Source", "Reason"], _si_verdict_rows(c),
                          note="Every item judged, or not judged for a stated reason (no thresholds, not "
                               "arrived, ...); the items nothing judges (no limit) are ranked in the "
                               "measurements. The unit is in each item's name.")]
    loss = ch.get("loss") or {}
    if loss.get("estimated"):
        warn = ": WARNING" if loss.get("warn") else ""
        out.append(f"<p>Unmodelled loss at {e(n(loss.get('f_k_hz'), '.3g', 1e-9))} GHz: "
                   f"{e(n(loss.get('lost_pct'), '.3g'))} % of the edge (up to "
                   f"{e(n(loss.get('lost_upper_pct'), '.3g'))} %; accuracy warning above "
                   f"{e(n(loss.get('threshold_pct'), 'g'))} %{warn}).</p>")
    return out + ["</section>"]


def write_si_report(doc: Mapping[str, Any], path, *, project: str = "", board_name: str = "",
                    title: str = "") -> Path:
    """One offline HTML page of an ``si solve`` document (Task 2.6): the run's verdict, and per
    channel its waveform plot (every probe, corners overlaid, the thresholds drawn) and its Z0 profile
    (the PNGs the solve wrote, kept inside the page), the accuracy line of each corner, the
    measurements per probe and edge, the delays, every verdict with its limit and source, the
    unmodelled loss, the assumptions and the warnings. No Qt, no link out of the page."""
    e = _si_esc
    cache: Dict[str, Any] = {}
    parts = [x for ch in doc.get("channels", []) for x in _si_channel_html(ch, cache=cache)]
    head = title or f"Coppernicus signal integrity: {project or board_name}"
    where = " · ".join(x for x in (f"Project {project}" if project else "",
                                   f"board {board_name}" if board_name else "") if x)
    warns = "".join(f"<li>{e(w)}</li>" for w in doc.get("warnings", []))
    notes = "".join(f"<li>{e(a)}</li>" for a in doc.get("assumptions", []))
    page = "\n".join([
        *_si_page_top(head, where, doc),
        f"<p class=verdict>Verdict: {e(doc.get('verdict'))}. {e(doc.get('verdict_note', ''))}</p>",
        _si_mode_line(doc),
        f"<h3>Warnings</h3><ul>{warns}</ul>" if warns else "",
        *parts,
        f"<details open><summary>Assumptions</summary><ul>{notes}</ul></details>",
        f"<p class=muted>Generated by Coppernicus {e(__version__)}. Board files were only read. This page "
        "works offline: everything it shows is inside this file. Verdicts only against manufacturer data, a "
        "JESD8 preset the user chose, or the user's thresholds and limits (D8).</p>",
        f"<script>{_asset('si_plots.js')}</script>", "</body></html>", ""])
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out


#: The sweep's comparison table: (key of the comparison row, column, scale, unit), per run and receiver edge.
SI_SWEEP_KEYS = (("delay_50_s", "delay 50 %", 1e12, "ps"), ("overshoot_v", "overshoot", 1.0, "V"),
                 ("undershoot_v", "undershoot", 1.0, "V"), ("rise_time_s", "rise", 1e12, "ps"),
                 ("fall_time_s", "fall", 1e12, "ps"), ("settling_time_s", "settling", 1e12, "ps"),
                 ("ringback_margin_v", "ringback margin", 1.0, "V"),
                 ("timestep_err_pct_of_swing", "timestep error", 1.0, "% of swing"))


def _si_overlay(doc: Mapping[str, Any], kind: str, cache: Dict[str, Any]) -> str:
    """The overlay of one swept kind: the nominal run and each run of that kind, per probe, every corner."""
    runs = [r for r in doc.get("runs", []) if "channel" in r and (r.get("kind") in (kind, "nominal"))]
    base = next((r["channel"] for r in runs if r.get("kind") == "nominal"), None) or (
        runs[0]["channel"] if runs else None)
    if base is None:
        return ""
    series = []
    for r in runs:                       # named as signal_integrity.sweep_labelled names them (PNG, app)
        corners = list(r["channel"].get("corners", {}))
        for corner in corners:
            label = f"{r['label']} {corner}" if len(corners) > 1 else r["label"]
            series.append((label, r["label"], corner))
    return _si_waves_figure(base, f"Overlay of the {kind} sweep", series, cache,
                            "Overlay of the sweep (the nominal and each run, per probe); the nominal run's "
                            "receiver thresholds dashed and driver levels dotted.")


def write_si_sweep_report(doc: Mapping[str, Any], path, *, project: str = "", board_name: str = "",
                          title: str = "") -> Path:
    """One offline HTML page of an ``si sweep`` document (Task 3.6, D9): the sweep's verdict, its estimate
    and rule D's statement, every error, failed and not judged item with its run (Step D review S I1: every
    item that decides the exit), the comparison table (per run and receiver edge: the delay, levels, rise
    and fall, settling, ringback, the accuracy and the run's verdict), the overlays (one per kind: the
    nominal and that kind's runs), then each run's own section as ``si solve``'s page shows a channel, the
    assumptions and the warnings. No Qt, no link out of the page."""
    e, n = _si_esc, _si_num
    head = title or f"Coppernicus SI sweep: {doc.get('channel')} ({project or board_name})"
    where = " · ".join(x for x in (f"Project {project}" if project else "",
                                   f"board {board_name}" if board_name else "",
                                   f"channel {doc.get('channel')}") if x)
    deciding = []
    for x in doc.get("errors", []):
        deciding.append(f"<tr><td>{e(x.get('run'))}</td><td>run</td><td>{e(x.get('code'))}</td>"
                        f"<td class=fail>ERROR</td><td>{e(x.get('message'))}</td></tr>")
    from coppernicus.signal_integrity import sweep_where
    for tag, items in (("FAIL", doc.get("failed", [])), ("NOT JUDGED", doc.get("not_judged", []))):
        for x in items:
            item = " ".join(str(v) for v in (x.get("probe"), x.get("item")) if v)
            where = sweep_where(x)                         # corner, edge (Step E review W M3)
            item = f"{item} ({where})" if where else item
            deciding.append(f"<tr><td>{e(x.get('run'))}</td><td>{e(x.get('check'))}</td><td>{e(item)}</td>"
                            f"<td{' class=fail' if tag == 'FAIL' else ''}>{tag}</td>"
                            f"<td>{e(x.get('reason') or '')}</td></tr>")
    rows = []
    for r in doc.get("comparison", []):
        if r.get("role") != "receiver":
            continue
        cells = "".join(f"<td class=num>{e(n(r.get(key), '.4g', scale))}</td>"
                        for key, _, scale, _ in SI_SWEEP_KEYS)
        verdict = str(r.get("verdict")).upper().replace("_", " ")
        rows.append(f'<tr data-run="{e(r.get("run"))}"><td>{e(r.get("run"))}</td>'
                    f"<td>{e(r.get('corner'))}</td><td>{e(r.get('probe'))}</td>"
                    f"<td>{e(r.get('edge_index'))} ({e(r.get('direction'))})</td>"
                    f"{cells}<td{' class=fail' if verdict == 'FAIL' else ''}>{e(verdict)}</td></tr>")
    columns = ["Run", "Corner", "Receiver", "Edge",
               *[f"{label} ({unit})" for _, label, _, unit in SI_SWEEP_KEYS], "Run verdict"]
    cache: Dict[str, Any] = {}
    figures = [_si_overlay(doc, kind, cache) for kind in doc.get("kinds", [])]
    runs = []
    for r in doc.get("runs", []):
        changes = "".join(f"<li>{e(c)}</li>" for c in r.get("changes", []))
        counts = r.get("counts", {})
        inner = (_si_channel_html(r["channel"], run=r.get("label") or "", cache=cache,
                                  z0_plot=not r.get("extraction_from")) if "channel" in r
                 else _si_channel_html({"name": r.get("label"), "error": r.get("error", {})}))
        cuts = (f"the nominal's extraction reused ({e(counts.get('reused_cuts', 0))} cut(s), none looked up)"
                if r.get("extraction_from") else f"cuts solved {e(counts.get('solves', 0))}, cache hits "
                f"{e(counts.get('cut_hits', 0))}")                  # Step E review W M5
        runs.append(f"<details><summary>Run {e(r.get('label'))}: {e(r.get('verdict'))} — {cuts}</summary>"
                    f"<ul>{changes}</ul>{''.join(inner)}</details>")
    warns = "".join(f"<li>{e(w)}</li>" for w in doc.get("warnings", []))
    notes = "".join(f"<li>{e(a)}</li>" for a in doc.get("assumptions", []))
    est = doc.get("estimate", {})
    said = [x for x in ((est.get("extraction") or {}).get("text"), est.get("text"),
                        (est.get("revised") or {}).get("text")) if x]          # Step E review W I1
    skipped = "".join(f"<li>{e(x.get('label'))}: {e(x.get('reason'))}</li>"
                      for x in doc.get("skipped_runs", []))
    page = "\n".join([
        *_si_page_top(head, where, doc),
        f"<p class=verdict>Verdict: {e(doc.get('verdict'))}. {e(doc.get('verdict_note', ''))}</p>",
        _si_mode_line(doc),
        (f"<p class=fail>Cancelled: {e(doc['cancelled'].get('text'))}.</p>" if doc.get("cancelled") else ""),
        f"<p>Sweep of {e(', '.join(doc.get('kinds', [])))}, one kind at a time around the nominal (D9).</p>",
        *(f"<p>Estimate: {e(x)}</p>" for x in said),
        f"<p>Not run:</p><ul>{skipped}</ul>" if skipped else "",
        f"<p class=accuracy>{e((doc.get('rule_d') or {}).get('text', ''))}</p>",
        _si_table("Items that decide the verdict", ["Run", "Check", "Item", "Verdict", "Reason"], deciding,
                  note="Every run's error, failed and not judged item; the passing items are in each run's "
                       "section.") if deciding else "",
        f"<h3>Warnings</h3><ul>{warns}</ul>" if warns else "",
        _si_table("Comparison", columns, rows,
                  note="Per run, corner and receiver edge (si solve's measurements; the unit in each "
                       "column)."),
        *figures,
        "<h2>Runs</h2>", *runs,
        f"<details><summary>Assumptions</summary><ul>{notes}</ul></details>",
        f"<p class=muted>Generated by Coppernicus {e(__version__)}. Board files were only read. This page "
        "works offline: everything it shows is inside this file. Verdicts only against manufacturer data, a "
        "JESD8 preset the user chose, or the user's thresholds and limits (D8).</p>",
        f"<script>{_asset('si_plots.js')}</script>", "</body></html>", ""])
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out


# ------------------------------------------------------------------ crosstalk and differential pairs (0.7.0)

#: An aggressor's state as the ranking says it, and the word of each verdict (anything else reads as not
#: judged: nothing unknown may look like a pass).
SI_XT_STATES = {"simulated": "Simulated", "left_out": "Left out", "no_channel": "Not simulated",
                "quiet": "Quiet"}
SI_VERDICTS = {"pass": ("pass", "✓ PASS"), "fail": ("fail", "✕ FAIL")}
#: The parts of a victim's noise (the document's ``noise`` keys): label, and the bar segment's class.
SI_XT_NOISE = (("simulated_v", "Simulated peak", "n-sim"), ("coupling_error_v", "Coupling error", "n-cerr"),
               ("merge_error_v", "Joined sections", "n-merr"), ("step_error_v", "Time-step error", "n-serr"),
               ("hidden_v", "Hidden by a line left out (estimate)", "n-hid"),
               ("left_out_v", "Left out (estimate)", "n-left"),
               ("elsewhere_v", "Brought from elsewhere (estimate)", "n-else"),
               ("chains_v", "Passed on from line to line (estimate)", "n-chain"),
               ("pads_vias_v", "At pads and vias (estimate)", "n-pads"),
               ("unseen_v", "Unseen copper (bound)", "n-unseen"))
#: Categorical colours of si_plots.css (--s0 ... --s7): an aggressor past them is drawn muted.
SI_COLORS = 8

SiLabelled = Mapping[str, Sequence[Tuple[str, Any]]]      # group or pair name: [(run label, SiCornerWaves)]


def _si_badge(verdict) -> str:
    cls, word = SI_VERDICTS.get(str(verdict), ("nj", "? NOT JUDGED"))
    return f'<span class="vb {cls}">{word}</span>'


def _si_verdict_box(what: str, verdict, lines: Sequence[str], why: Sequence[str] = ()) -> str:
    """The badge, then why it is not a pass (``why``, one item each), then ``lines``."""
    cls = SI_VERDICTS.get(str(verdict), ("nj", ""))[0]
    inner = "".join(f"<p>{_si_esc(x)}</p>" for x in lines if x)
    if why:
        head = "Why it fails:" if verdict == "fail" else "Why it is not judged:"
        inner = (f'<p class="whyhead">{head}</p><ul class="why">'
                 + "".join(f"<li>{_si_esc(x)}</li>" for x in why) + "</ul>" + inner)
    return f'<div class="verdictbox {cls}"><p>{_si_badge(verdict)} {_si_esc(what)}</p>{inner}</div>'


def _si_cells(values: Sequence[Any], numeric: Sequence[int] = ()) -> str:
    return "".join(f"<td{' class=num' if k in numeric else ''}>{_si_esc(v)}</td>"
                   for k, v in enumerate(values))


def _si_swatch(k: int) -> str:
    colour = f"var(--s{k})" if k < SI_COLORS else "var(--muted)"
    return f'<span class="sw" style="background:{colour}"></span>'


def _si_reasons(verdicts: Sequence[Mapping[str, Any]], overall) -> List[str]:
    """Why a pair is not a pass: each distinct reason, of the fails alone when it fails."""
    out = []
    for v in verdicts:
        reason = v.get("reason")
        if not reason or v.get("verdict") == "pass" or (overall == "fail" and v.get("verdict") != "fail"):
            continue
        band = " (the limit lies inside the error band)" if " straddles " in f" {reason} " else ""
        out.append(f"{v.get('item')}: {reason}{band}")
    return list(dict.fromkeys(out))


def _si_xt_why(g: Mapping[str, Any]) -> List[str]:
    """Why a group is not a pass, in a few lines: the fails' reasons, or what blocks a pass (the group's
    doubts, parts not known, a limit inside the error band, and whatever else the verdicts say). The full
    reasons stay in the verdict table."""
    verdicts = g.get("verdicts") or []
    if g.get("verdict") == "pass":
        return []
    if g.get("verdict") == "fail":
        return list(dict.fromkeys(f"{v.get('item')} at {v.get('probe')}: {v.get('reason')}"
                                  for v in verdicts if v.get("verdict") == "fail" and v.get("reason")))
    doubts = [str(x) for x in g.get("doubts") or []]
    noise = g.get("noise") or {}
    out = list(doubts)
    out += [f"not known: {label.lower()}, so the total is not known" for key, label, _ in SI_XT_NOISE
            if key in noise and noise[key] is None]
    band: Dict[Tuple[Any, Any], Mapping[str, Any]] = {}
    for v in verdicts:
        reason = str(v.get("reason") or "")
        if v.get("verdict") == "pass" or not reason:
            continue
        if reason.startswith("straddles"):
            key = (v.get("item"), v.get("probe"))
            if (v.get("value_with_errors") or 0) >= (band.get(key, {}).get("value_with_errors") or 0):
                band[key] = v
            continue
        for d in doubts:
            reason = reason.replace(d, "")
        out += [x.strip() for x in reason.split("; ") if x.strip()]
    out += [f"the limit lies inside the error band: {item} at {probe} is {_si_num(v.get('value'))} V "
            f"simulated and {_si_num(v.get('value_with_errors'))} V with everything added, limit "
            f"{_si_num(v.get('limit'))} V" for (item, probe), v in band.items()]
    return list(dict.fromkeys(out))


def _si_ecl_line(*texts: Sequence[str]) -> str:
    """A visible line when an ECL driver is in the result: its edge is a model of ours."""
    said = [a for t in texts for a in t or [] if "ECL output" in a or a.startswith("ECL driver")]
    if not said:
        return ""
    return f"<p class=warnline>Reduced accuracy. {_si_esc(said[0])}</p>"


def _si_named_waves(waves: Sequence[Tuple[str, Any]], pins: Sequence[str]) -> List[Dict[str, Any]]:
    return [_si_curve(label, label, w.corner, np.asarray(w.times_s, dtype=float),
                      {p: np.asarray(v, dtype=float) for p, v in w.voltages_v.items()}, pins)
            for label, w in waves]


def _si_xt_waves(g: Mapping[str, Any], waves: Sequence[Tuple[str, Any]]) -> str:
    """The victim's waveforms: a panel per probe, a curve per run, the receivers' thresholds and the held
    levels."""
    if not waves:
        return "<p class=muted>No waveform plot: no waveforms were given to this page.</p>"
    pins = list(dict.fromkeys(p for _, w in waves for p in w.voltages_v))
    ends, levels = {}, {}
    for run in g.get("runs") or []:
        for end in run.get("ends", []):
            ends[end.get("probe")] = end.get("end")
            v = _si_finite(end.get("level_v"))
            if v is not None:
                levels.setdefault(end.get("probe"), {})[v] = f"held {run.get('victim_state')}"
    probes = []
    for pin in pins:
        th = (g.get("thresholds") or {}).get(pin) or {}
        probes.append({
            "pin": pin, "role": f"{ends[pin]} end" if ends.get(pin) else "", "corners": [],
            "thresholds": [{"name": name, "v": th[key], "corners": []}
                           for name, key in (("VIL", "vinl_v"), ("VIH", "vinh_v"))
                           if _si_finite(th.get(key)) is not None],
            "levels": [{"name": name, "v": v, "corners": []}
                       for v, name in sorted(levels.get(pin, {}).items())]})
    curves = _si_named_waves(waves, pins)
    caption = ("The victim at each of its ends, one curve per run; the receiver's thresholds dashed, the "
               "held level dotted.")
    return _si_plot("waves", {"probes": probes, "curves": curves}, f"Noise on {g.get('name')}, every run",
                    caption, _si_decimation_note(curves))


def _si_xt_limits(g: Mapping[str, Any], run: Mapping[str, Any], probe, level) -> List[Tuple[float, str]]:
    """The limits on the noise's own axis, for the worst run's probe: the room from the held level to the
    receiver's threshold (``held_level_v``'s limit is a voltage, not a noise) and the user's noise_peak_v."""
    out: Dict[str, Tuple[float, str]] = {}
    low = run.get("victim_state") == "low"
    held = [v for v in g.get("verdicts") or [] if v.get("item") == "held_level_v"
            and v.get("probe") == probe and v.get("victim_state") == run.get("victim_state")]
    held.sort(key=lambda v: v.get("corner") != run.get("corner"))              # this corner's first
    threshold = _si_finite(held[0].get("limit")) if held else None
    if threshold is None:
        own = (g.get("thresholds") or {}).get(probe) or {}
        threshold = _si_finite(own.get("vinl_v" if low else "vinh_v"))
    if threshold is not None and _si_finite(level) is not None:
        room = threshold - level if low else level - threshold
        out["held"] = (room, f"room to {'VIL' if low else 'VIH'} {_si_num(room)} V")
    for v in g.get("verdicts") or []:
        lim = _si_finite(v.get("limit"))
        if v.get("item") == "noise_peak_v" and lim is not None:
            out["peak"] = (lim, f"noise_peak_v limit {_si_num(lim)} V")
    return list(out.values())


def _si_xt_noise(g: Mapping[str, Any]) -> str:
    """The noise of the worst run split into its parts, as one bar against the limits and as a table."""
    noise = g.get("noise")
    if not noise:
        return ""
    worst, runs = g.get("worst") or {}, g.get("runs") or []
    run = runs[worst["run"]] if 0 <= (worst.get("run") if worst.get("run") is not None else -1) < len(runs) \
        else {}
    level = {e.get("probe"): e.get("level_v") for e in run.get("ends", [])}.get(worst.get("probe"))
    marked = _si_xt_limits(g, run, worst.get("probe"), level)
    total = _si_finite(noise.get("total_v")) or 0.0
    top = max([total, *(v for v, _ in marked), 1e-12]) * 1.08
    bar = "".join(
        f'<span class="{cls}" style="width:{100 * (noise.get(key) or 0) / top:.3f}%" '
        f'title="{_si_esc(label)}: {_si_num(noise.get(key))} V"></span>'
        for key, label, cls in SI_XT_NOISE if (noise.get(key) or 0) > 0)
    marks = "".join(f'<i class="lim" style="left:{100 * max(v, 0.0) / top:.3f}%" title="{_si_esc(t)}"></i>'
                    for v, t in marked)
    said = "; ".join(f"dashed: {t}" for _, t in marked) or \
        "no threshold or limit is known for this run: see the verdict table"
    def volts(key):
        return "not known" if noise.get(key) is None else f"{_si_num(noise.get(key))} V"

    zero = [(key, label) for key, label, _ in SI_XT_NOISE
            if key != "simulated_v" and key in noise and noise[key] is not None and abs(noise[key]) < 1e-9]
    folded = {key for key, _ in zero}
    rows = [f'<tr data-noise="{key}"><td><span class="sw {cls}"></span>{_si_esc(label)}</td>'
            f"<td class=num>{_si_esc(volts(key))}</td></tr>"
            for key, label, cls in SI_XT_NOISE if key in noise and key not in folded]
    if zero:
        rows.append(f'<tr data-noise-zero="{" ".join(k for k, _ in zero)}"><td class=muted>Zero here: '
                    f"{_si_esc(', '.join(label for _, label in zero))}</td><td class=num>0 V</td></tr>")
    rows.append('<tr data-noise="total_v" class="total"><td>Total that is judged</td>'
                f"<td class=num>{_si_esc(volts('total_v'))}</td></tr>")
    note = (f"Worst run: {run.get('label', '–')}, at {worst.get('probe', '–')}. The waveforms show the "
            f"simulated part only, {volts('simulated_v')}. The other parts are what the simulation may be "
            f"missing: added, they give the {volts('total_v')} that is judged.")
    hidden = [f"{h.get('net')} behind {', '.join(h.get('hidden_by') or [])} ({_si_num(h.get('noise_v'))} V)"
              for h in g.get("hidden_aggressors") or []]
    return (_si_table("How sure: the noise of the worst run", ["Part", "Noise (V)"], rows, note=note)
            + (f'<p class="muted small">Hidden by a line left out: {_si_esc("; ".join(hidden))}.</p>'
               if hidden else "")
            + f'<div class="noisebar">{bar}{marks}</div><p class="muted small">0 to {_si_num(top)} V; '
              f"{_si_esc(said)}.</p>")


def _si_xt_ranking(g: Mapping[str, Any]) -> str:
    items = g.get("aggressors") or []
    if not items:
        return "<h3>Who disturbs it</h3><p class=muted>No neighbour was found.</p>"
    top = max([a.get("peak_v") or 0 for a in items] + [1e-12])
    e, n = _si_esc, _si_num
    rows = []
    for k, a in enumerate(items):
        state = SI_XT_STATES.get(a.get("state"), str(a.get("state")))
        main = max(a.get("sections") or [], key=lambda s: max(abs(s["next_v"]), abs(s["fext_v"])),
                   default=None)
        where = (f"{n(main['start_mm'])} to {n(main['end_mm'])} mm, {main['layer']}, gap "
                 f"{n(main['gap_mm'])} mm" if main else "–")
        drive = (f"{n(a.get('swing_v'))} V, {n(a.get('rise_s'), '.4g', 1e12)} ps; {a.get('drive_source')}")
        assumed = ' <span class="vb nj">assumed</span>' if a.get("drive_assumed") else ""
        reliable = "" if a.get("error_reliable", True) else " (not reliable)"
        bar = f'<div class="peakbar" style="width:{100 * (a.get("peak_v") or 0) / top:.1f}%"></div>'
        rows.append(
            f'<tr data-net="{e(a.get("net"))}" data-state="{e(a.get("state"))}">'
            f"<td>{_si_swatch(k)}{e(a.get('net'))}</td>"
            f"<td>{e(state)}<div class='muted small'>{e(a.get('reason') or '')}</div></td>"
            f"<td class=num>{e(n(a.get('peak_v')))}{bar}</td>"
            f"<td class=num>{e(n(a.get('next_v')))}</td><td class=num>{e(n(a.get('fext_v')))}</td>"
            f"<td class=num>{e(n(a.get('error_v')))}{reliable}</td>"
            f"<td class=num>{e(n(a.get('coupled_length_mm')))}</td>"
            f"<td>{e(where)}</td><td>{e(drive)}{assumed}</td></tr>")
    return _si_table("Who disturbs it", ["Net", "State", "Estimate (V)", "Near end (V)", "Far end (V)",
                                         "Error (V)", "Coupled (mm)", "Main stretch", "Drive"], rows,
                     note="Strongest first, each net alone by the weak-coupling estimate (a ranking, not the "
                          f"simulated noise); at most {g.get('max_aggressors')} are simulated.")


def _si_walk_line(walk: Sequence[Mapping[str, Any]]) -> List[Tuple[float, float, float]]:
    """A walk (service/si.py walk_doc) as points (position along the victim, x, y), mm; arcs sampled."""
    out: List[Tuple[float, float, float]] = []
    for st in walk:
        if "start_xy_mm" not in st or not st["to_mm"] > st["from_mm"]:
            continue
        p, q, m = st["start_xy_mm"], st["end_xy_mm"], st.get("mid_xy_mm")
        pts = [p, q]
        if m is not None:
            (ax, ay), (bx, by), (cx, cy) = p, m, q
            d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
            if abs(d) > 1e-9:
                sq = [ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy]
                ox = (sq[0] * (by - cy) + sq[1] * (cy - ay) + sq[2] * (ay - by)) / d
                oy = (sq[0] * (cx - bx) + sq[1] * (ax - cx) + sq[2] * (bx - ax)) / d
                r = math.hypot(ax - ox, ay - oy)
                a0, am, a1 = (math.atan2(y - oy, x - ox) for x, y in (p, m, q))
                sweep = (a1 - a0) % math.tau
                if (am - a0) % math.tau > sweep:
                    sweep -= math.tau
                pts = [(ox + r * math.cos(a0 + sweep * k / 16), oy + r * math.sin(a0 + sweep * k / 16))
                       for k in range(17)]
        for k, (x, y) in enumerate(pts):
            out.append((st["from_mm"] + (st["to_mm"] - st["from_mm"]) * k / (len(pts) - 1), x, y))
    return out


def _si_between(line: Sequence[Tuple[float, float, float]], a: float, b: float) -> List[Tuple[float, float]]:
    """The points of the walk's line from position ``a`` to ``b``."""
    out: List[Tuple[float, float]] = []
    for (s0, x0, y0), (s1, x1, y1) in zip(line, line[1:]):
        lo, hi = max(a, s0), min(b, s1)
        if hi <= lo or s1 <= s0:
            continue
        for s in (lo, hi):
            t = (s - s0) / (s1 - s0)
            pt = (x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
            if not out or math.dist(out[-1], pt) > 1e-9:
                out.append(pt)
    return out


def _si_stretches(items: Sequence[Mapping[str, Any]]) -> List[Tuple[float, float, List[Tuple[int, Any]]]]:
    """The victim cut at every section end: (from, to, [(aggressor index, its section), strongest first]),
    for the pieces some net that can switch runs beside (a quiet net is not responsible for anything)."""
    found = [(k, s) for k, a in enumerate(items) if a.get("state") != "quiet" for s in a.get("sections", [])]
    ends = sorted({s[key] for _, s in found for key in ("start_mm", "end_mm")})
    out = []
    for a, b in zip(ends, ends[1:]):
        over = [(k, s) for k, s in found if s["start_mm"] <= a and s["end_mm"] >= b]
        if not over:
            continue
        over.sort(key=lambda ks: -max(abs(ks[1]["next_v"]), abs(ks[1]["fext_v"])))
        if out and out[-1][1] == a and [k for k, _ in out[-1][2]] == [k for k, _ in over]:
            out[-1] = (out[-1][0], b, out[-1][2])
        else:
            out.append((a, b, over))
    return out


def _si_xt_drawing(g: Mapping[str, Any], walk: Optional[Sequence[Mapping[str, Any]]]) -> str:
    """Where on the victim the noise comes from: the victim's path on the board with each stretch in the
    colour of its strongest neighbour, or (no walk) a strip along its length with a lane per neighbour."""
    items, e, n = g.get("aggressors") or [], _si_esc, _si_num
    paths = {st["path"] for st in walk or [] if "path" in st}
    if paths:                                  # a branched victim: only the paths that are drawn
        items = [{**a, "sections": [s for s in a.get("sections", []) if s.get("path") in (None, *paths)]}
                 for a in items]
    stretches = _si_stretches(items)
    if not stretches:
        return ""

    def colour(k: int) -> str:
        return f"var(--s{k})" if k < SI_COLORS else "var(--muted)"

    def mark(a: float, b: float, k: int, tip: str, shape: str) -> str:
        return (f'<g class="stretch" data-from="{n(a)}" data-to="{n(b)}" data-net="{e(items[k].get("net"))}">'
                f"<title>{e(tip)}</title>{shape}</g>")

    line = _si_walk_line(walk or [])
    body: List[str] = []
    if line:
        xs, ys = [p[1] for p in line], [p[2] for p in line]
        w, pad = 800.0, 48.0
        span_x, span_y = max(max(xs) - min(xs), 1e-3), max(max(ys) - min(ys), 1e-3)
        scale = min((w - 2 * pad) / span_x, 420.0 / span_y)
        h = max(span_y * scale + 2 * pad, 140.0)
        ox = (w - span_x * scale) / 2 - min(xs) * scale
        oy = (h - span_y * scale) / 2 - min(ys) * scale

        def path(pts) -> str:
            return "M" + "L".join(f"{ox + x * scale:.1f},{oy + y * scale:.1f}" for x, y in pts)

        for a, b, over in stretches:
            pts = _si_between(line, a, b)
            if len(pts) < 2:
                continue
            tip = f"{n(a)} to {n(b)} mm: " + "; ".join(
                f"{items[k].get('net')} (near {n(s['next_v'])} V, far {n(s['fext_v'])} V, gap "
                f"{n(s['gap_mm'])} mm, {s['layer']})" for k, s in over)
            k = over[0][0]
            mid = _si_between(line, (a + b) / 2, b)[0]
            names = " + ".join(str(items[j].get("net")) for j, _ in over[:3])
            body.append(mark(a, b, k, tip,
                             f'<path class="mark-path" d="{path(pts)}" style="stroke:{colour(k)}"/>'
                             f'<text x="{ox + mid[0] * scale + 10:.1f}" y="{oy + mid[1] * scale - 9:.1f}">'
                             f"{e(names)}{' …' if len(over) > 3 else ''}</text>"))
        body.append(f'<path class="victim" d="{path([(x, y) for _, x, y in line])}"/>')
        for (s, x, y), word in ((line[0], "start"), (line[-1], "end")):
            body.append(f'<circle class="end" cx="{ox + x * scale:.1f}" cy="{oy + y * scale:.1f}" r="4"/>'
                        f'<text x="{ox + x * scale:.1f}" y="{oy + y * scale + 18:.1f}" text-anchor="middle">'
                        f"{word} {n(s)} mm</text>")
        bar_mm = max((t for t in (0.5, 1, 2, 5, 10, 20, 50, 100) if t * scale <= 160), default=0.5)
        body.append(f'<path class="scalebar" d="M12,{h - 12:.1f}h{bar_mm * scale:.1f}"/>'
                    f'<text x="12" y="{h - 18:.1f}">{bar_mm:g} mm</text>')
        kind, caption = "walk", ("The victim's track on the board (seen from the top), each stretch in the "
                                 "colour of its strongest neighbour. Point at a stretch for its values.")
        if stretches[-1][1] > line[-1][0] + 1e-6:
            caption += f" The path given ends at {n(line[-1][0])} mm: stretches beyond it are not drawn."
    else:
        w, left, lane = 800.0, 150.0, 22.0
        lanes = sorted({k for _, _, over in stretches for k, _ in over})
        length = max(b for _, b, _ in stretches)
        scale, h = (w - left - 30) / max(length, 1e-3), lane * len(lanes) + 34
        for row_k, k in enumerate(lanes):
            y = 6 + lane * row_k
            body.append(f'<text x="{left - 8}" y="{y + 13:g}" text-anchor="end">'
                        f'{e(items[k].get("net"))}</text>'
                        f'<line class="lane" x1="{left}" x2="{w - 30}" y1="{y + 9:g}" y2="{y + 9:g}"/>')
            for s in items[k].get("sections", []):
                x0, x1 = left + s["start_mm"] * scale, left + s["end_mm"] * scale
                tip = (f"{items[k].get('net')}: {n(s['start_mm'])} to {n(s['end_mm'])} mm, near "
                       f"{n(s['next_v'])} V, far {n(s['fext_v'])} V, gap {n(s['gap_mm'])} mm, {s['layer']}")
                rect = (f'<rect x="{x0:.1f}" y="{y + 2:g}" width="{max(x1 - x0, 2):.1f}" height="14" rx="3" '
                        f'style="fill:{colour(k)}"/>')
                body.append(mark(s["start_mm"], s["end_mm"], k, tip, rect))
        for t in (0.0, length / 2, length):
            body.append(f'<text x="{left + t * scale:.1f}" y="{h - 8:g}" text-anchor="middle">'
                        f"{n(t, '.3g')} mm</text>")
        kind, caption = "strip", ("Distance along the victim from its start to the last coupled stretch, one "
                                  "lane per neighbour that can switch.")
    return (f'<figure class="board"><svg data-drawing="{kind}" viewBox="0 0 {w:g} {h:.0f}" role="img" '
            f'aria-label="stretches of {e(g.get("name"))} with coupled neighbours">{"".join(body)}</svg>'
            f"<figcaption>{e(caption)}</figcaption></figure>")


def _si_xt_where(g: Mapping[str, Any], walk) -> str:
    n = _si_num
    rows = []
    for a in g.get("aggressors") or []:
        for k, s in enumerate(a.get("sections", [])):
            cells = [a.get("net"), n(s["start_mm"]), n(s["end_mm"]), s["layer"], n(s["gap_mm"]), n(s["kb"]),
                     n(s["kf_s_per_m"], ".4g", 1e12), n(s["next_v"]), n(s["fext_v"])]
            rows.append(f'<tr data-section="{_si_esc(a.get("net"))}:{k}">'
                        f"{_si_cells(cells, (1, 2, 4, 5, 6, 7, 8))}</tr>")
    if not rows:
        return ""
    return ("<h3>Where on the board</h3>" + _si_xt_drawing(g, walk)
            + "<details><summary>Every coupled stretch, with its coefficients</summary>"
            + _si_table("Coupled stretches", ["Net", "From (mm)", "To (mm)", "Layer", "Gap (mm)", "Kb (–)",
                                              "Kf (ps/m)", "Near end (V)", "Far end (V)"], rows)
            + "</details>")


def _si_xt_verdict_rows(g: Mapping[str, Any]) -> List[str]:
    from coppernicus.crosstalk_results import SIGNALS
    rows = []
    for v in g.get("verdicts") or []:
        what = SIGNALS.get(v.get("signal"))
        cells = [v.get("probe"), f"{v.get('item')}, {what}" if what else v.get("item"),
                 f"{v.get('corner')}, {v.get('victim_state')}, {v.get('aggressor_edge')}",
                 _si_num(v.get("value")), _si_num(v.get("value_with_errors")),
                 f"{v.get('limit_kind') or ''} {_si_num(v.get('limit'))}"]
        rows.append(f'<tr data-item="{_si_esc(v.get("item"))}">{_si_cells(cells, (3, 4, 5))}'
                    f"<td>{_si_badge(v.get('verdict'))}</td>"
                    + _si_cells([(v.get("source") or {}).get("text", ""), v.get("reason") or ""]) + "</tr>")
    return rows


def _si_xt_run_rows(g: Mapping[str, Any]) -> List[str]:
    n, rows = _si_num, []
    for k, r in enumerate(g.get("runs") or []):
        for end in r.get("ends", []):
            cells = [r.get("label"), end.get("probe"), end.get("end"), n(end.get("level_v")),
                     n(end.get("peak_above_v")), n(end.get("t_above_s"), ".4g", 1e12),
                     n(end.get("peak_below_v")), n(end.get("t_below_s"), ".4g", 1e12),
                     n(end.get("end_offset_v")), "yes" if end.get("ended") else "NO: not over",
                     n(r.get("step_s"), ".4g", 1e12), n(r.get("step_error_v"))]
            rows.append(f'<tr data-run="{k}:{_si_esc(end.get("probe"))}">'
                        f"{_si_cells(cells, (3, 4, 5, 6, 7, 8, 10, 11))}</tr>")
    return rows


def _si_list(head: str, items: Sequence[Any]) -> str:
    """A list under its head; a long one is folded, with its count."""
    inner = "".join(f"<li>{_si_esc(x)}</li>" for x in items)
    if not inner:
        return ""
    if len(items) > 8 or sum(len(str(x)) for x in items) > 1500:
        return f"<details><summary>{head} ({len(items)})</summary><ul>{inner}</ul></details>"
    return f"<h3>{head}</h3><ul>{inner}</ul>"


def _si_xt_group(g: Mapping[str, Any], waves: Sequence[Tuple[str, Any]], walk) -> List[str]:
    e, victim = _si_esc, g.get("victim") or {}
    out = [f"<section><h2>{e(g.get('name'))}: noise on {e(victim.get('kind'))} {e(victim.get('name'))} "
           f"<span class=muted>(driver {e(victim.get('driver'))}, receivers "
           f"{e(', '.join(victim.get('receivers') or []))})</span></h2>"]
    if "error" in g:
        err = g["error"]
        return out + [_si_verdict_box("not solved", "not_judged",
                                      [f"{err.get('code')}: {err.get('message')}", err.get("hint")]),
                      "</section>"]
    noise, worst, runs = g.get("noise"), g.get("worst") or {}, g.get("runs") or []
    lines = []
    if noise and worst.get("probe"):
        total = noise.get("total_v")
        lines.append(f"Worst noise at {worst.get('probe')}: {_si_num(noise.get('simulated_v'))} V simulated; "
                     + ("the total is not known." if total is None else
                        f"{_si_num(total)} V with every error and left-out neighbour."))
    if not runs:
        lines.append("No transient was run: the neighbours below are estimates only.")
    lines.append(g.get("verdict_note"))
    out.append(_si_verdict_box(str(g.get("name")), g.get("verdict"), lines, _si_xt_why(g)))
    out.append(_si_ecl_line(g.get("assumptions")))
    if len(waves) == len(runs) and len({label for label, _ in waves}) < len(waves):
        waves = [(r.get("label"), w) for r, (_, w) in zip(runs, waves)]     # one curve name per run
    rows = _si_xt_verdict_rows(g)
    if rows:
        columns = ["Probe", "Item", "Corner, victim, aggressors", "Value (V)", "With errors (V)", "Limit (V)",
                   "Verdict", "Source", "Reason"]
        out.append(_si_table("Verdicts", columns, rows))
    out += [_si_xt_ranking(g), _si_xt_where(g, walk), _si_xt_noise(g)]
    if g.get("runs"):
        out += ["<h3>Waveforms</h3>", _si_xt_waves(g, waves),
                _si_table("Runs", ["Run", "Probe", "End", "Held (V)", "Peak above (V)", "at (ps)",
                                   "Peak below (V)", "at (ps)", "Left at the end (V)", "Noise over",
                                   "Step (ps)", "Step error (V)"], _si_xt_run_rows(g))]
    return out + [_si_list("Warnings", g.get("warnings") or []),
                  _si_list("Assumptions of this group", g.get("assumptions") or []), "</section>"]


def _si_coupled_page(doc: Mapping[str, Any], path, head: str, where: str, body: Sequence[str],
                     why: Sequence[str] = ()) -> Path:
    """The frame the crosstalk and the pair page share: verdict, mode, warnings, ``body``, assumptions."""
    counts = [f"{len(doc.get(key) or [])} item(s) {word}"
              for key, word in (("failed", "failed"), ("not_judged", "not judged")) if doc.get(key)]
    page = "\n".join([
        *_si_page_top(head, where, doc),
        _si_verdict_box("overall", doc.get("verdict"), [", ".join(counts), doc.get("verdict_note")], why),
        _si_mode_line(doc),
        _si_list("Warnings", doc.get("warnings") or []),
        *body,
        _si_list("Assumptions", doc.get("assumptions") or []),
        f"<p class=muted>Generated by Coppernicus {_si_esc(__version__)}. Board files were only read. This "
        "page works offline: everything it shows is inside this file. Verdicts only against manufacturer "
        "data, a JESD8 preset the user chose, or the user's thresholds and limits; not judged is never a "
        "pass.</p>",
        f"<script>{_asset('si_plots.js')}</script>", "</body></html>", ""])
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out


def _si_overall_why(doc: Mapping[str, Any], named: Sequence[Tuple[Any, Any, Sequence[str]]]) -> List[str]:
    """For the page's first lines: each group or pair that keeps it from a pass, with its first reason."""
    out = []
    for name, verdict, why in named:
        if verdict == "pass" or (doc.get("verdict") == "fail" and verdict != "fail"):
            continue
        more = f" (and {len(why) - 1} more below)" if len(why) > 1 else ""
        out.append(f"{name}: {why[0]}{more}" if why else f"{name}: see below")
    return out


def _si_where(doc: Mapping[str, Any], project: str, board_name: str) -> str:
    project, board_name = project or doc.get("project") or "", board_name or doc.get("board") or ""
    return " · ".join(x for x in (f"Project {project}" if project else "",
                                  f"board {board_name}" if board_name else "") if x)


def write_si_crosstalk_report(doc: Mapping[str, Any], path, *, waves: Optional[SiLabelled] = None,
                              walks: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
                              project: str = "", board_name: str = "", title: str = "") -> Path:
    """One offline HTML page of an ``si crosstalk`` document: per group whether it holds, who disturbs the
    victim, where on the board and how sure the number is, then the waveforms, runs and assumptions.
    ``waves``: per group name, (run label, SiCornerWaves) of the victim's probes (none: no plot).
    ``walks``: per group name, the victim's path as ``service/si.py walk_doc`` gives it, its positions the
    sections' ``start_mm`` / ``end_mm`` (none: a strip along the victim instead of the board drawing). Steps
    with a ``path``: only the sections of those paths are drawn."""
    head = title or f"Coppernicus crosstalk: {project or doc.get('project') or board_name}"
    body = [x for g in doc.get("groups", [])
            for x in _si_xt_group(g, (waves or {}).get(g.get("name"), []), (walks or {}).get(g.get("name")))]
    why = _si_overall_why(doc, [(g.get("name"), g.get("verdict"),
                                 [g["error"].get("message")] if "error" in g else _si_xt_why(g))
                                for g in doc.get("groups", [])])
    return _si_coupled_page(doc, path, head, _si_where(doc, project, board_name), body, why)


def _si_pair_z(pair: Mapping[str, Any], key: str, name: str) -> str:
    """The profile of Zdiff (``key`` "zdiff") or Zcm ("zcm") along the pair, with its limits."""
    limits = pair.get("limits") or {}
    named = [{"name": k, "v": limits[k]} for k in (f"{key}_min_ohm", f"{key}_max_ohm")
             if _si_finite(limits.get(k)) is not None]
    sections = []
    for s in pair.get("profile") or []:
        z, err = _si_finite(s.get(f"{key}_ohm")), _si_finite(s.get(f"{key}_error_ohm"))
        judged = [v.get("verdict") for v in pair.get("verdicts") or []
                  if v.get("item") == f"{key}_ohm" and v.get("section") == s.get("index")]
        sections.append({
            "start_mm": s.get("start_mm"), "end_mm": s.get("end_mm"), "layer": s.get("layer"),
            "width_mm": s.get("width_p_mm"), "z_ohm": z, "z_error_ohm": err,
            "z_low_ohm": None if z is None or err is None else z - err,
            "z_high_ohm": None if z is None or err is None else z + err,
            "estimate_reliable": s.get("error_reliable"), "gap_mm": s.get("gap_mm"),
            "dashed": not (s.get("error_reliable") and s.get("coupled")),
            "verdict": judged[0] if judged else "unjudged", "verdict_reason": ""})
    if not sections:
        return ""
    length = max(s["end_mm"] for s in sections)
    data = {"quantity": name, "xlabel": "distance along the pair (mm)", "limits": named,
            "routes": [{"name": f"{name} of {pair.get('name')}", "length_mm": length, "sections": sections,
                        "markers": []}]}
    caption = (f"{name} per section with its error as a band, dashed where the error is not reliable or the "
               "lines are not coupled" + ("; the limits dashed red." if named else "; no limit set."))
    return _si_plot("z0", data, f"{name} along the line", caption)


def _si_pair_waves(pair: Mapping[str, Any], waves: Sequence[Tuple[str, Any]]) -> str:
    """P and N, their difference and their common mode at each receiver, one curve per run."""
    if not waves:
        return "<p class=muted>No waveform plot: no waveforms were given to this page.</p>"
    receivers = list(dict.fromkeys((r.get("probe_p"), r.get("probe_n"))
                                   for c in (pair.get("corners") or {}).values()
                                   for r in c.get("receivers", [])))
    probes, curves = [], []
    for p, q in receivers:
        panels = [(f"{p} / {q}", f"P ({p}) and N ({q})"), (f"{p} − {q}", "difference, P − N"),
                  (f"({p} + {q}) / 2", "common mode")]
        probes += [{"pin": pin, "title": text, "role": "", "corners": [], "thresholds": [], "levels": []}
                   for pin, text in panels]
        for label, w in waves:
            if p not in w.voltages_v or q not in w.voltages_v:
                continue
            t = np.asarray(w.times_s, dtype=float)
            vp, vn = (np.asarray(w.voltages_v[x], dtype=float) for x in (p, q))
            for who, pin, v in (("P", panels[0][0], vp), ("N", panels[0][0], vn),
                                ("difference", panels[1][0], vp - vn),
                                ("common mode", panels[2][0], (vp + vn) / 2)):
                curves.append(_si_curve(f"{who}, {label}", label, w.corner, t, {pin: v}, [pin]))
    if not curves:
        return "<p class=muted>No waveform plot: the waveforms given hold no receiver of this pair.</p>"
    return _si_plot("waves", {"probes": probes, "curves": curves}, f"Waveforms of {pair.get('name')}",
                    "Per receiver: P and N, their difference and their common mode.",
                    _si_decimation_note(curves))


def _si_skew(value, error) -> str:
    """A skew with its error, in ps."""
    if value is None:
        return "–"
    if error is None:
        return f"{_si_num(value, '.4g', 1e12)} ps (error not known)"
    return f"{_si_num(value, '.4g', 1e12)} ± {_si_num(error, '.3g', 1e12)} ps"


def _si_skew_errors(pair: Mapping[str, Any]) -> str:
    """Each receiver's skew with its error, the error's two parts (the time step's and the lines') and, when
    the error is not reliable, why: the skew is then not judged."""
    rows = []
    for corner, c in (pair.get("corners") or {}).items():
        for r in c.get("receivers", []):
            why = [] if r.get("skew_reliable") else [f"not measured reliably: {r.get('skew_reason') or ''}"]
            if r.get("skew_error_reason"):
                why.append(f"error not reliable: {r['skew_error_reason']}")
            note = f"Not judged; {'; '.join(why)}" if why else ""
            parts = [_si_num(r.get(k), ".3g", 1e12) for k in ("skew_step_error_s", "skew_line_error_s")]
            cells = [corner, r.get("probe_p"), r.get("probe_n"),
                     _si_skew(r.get("skew_s"), r.get("skew_error_s")), *parts, note]
            rows.append(f'<tr data-skewerr="{_si_esc(corner)}:{_si_esc(r.get("probe_p"))}">'
                        f"{_si_cells(cells, (3, 4, 5))}</tr>")
    if not rows:
        return ""
    columns = ["Corner", "P", "N", "Skew (± error)", "Of the time step (ps)", "Of the lines (ps)", "Note"]
    return _si_table("Skew and its error", columns, rows)


def _si_pair_html(pair: Mapping[str, Any], waves: Sequence[Tuple[str, Any]],
                  said: Sequence[str] = ()) -> List[str]:
    """``said``: the document's assumptions, for the ones this pair's numbers need beside them."""
    e, n = _si_esc, _si_num
    out = [f"<section><h2>Pair {e(pair.get('name'))}</h2>"]
    if "error" in pair:
        err = pair["error"]
        return out + [_si_verdict_box("not solved", "not_judged",
                                      [f"{err.get('code')}: {err.get('message')}", err.get("hint")]),
                      "</section>"]
    corners, verdicts = pair.get("corners") or {}, pair.get("verdicts") or []
    lines = ["" if corners else "No transient was run: impedances and lengths only.",
             pair.get("verdict_note")]
    why = [] if pair.get("verdict") == "pass" else _si_reasons(verdicts, pair.get("verdict"))
    out.append(_si_verdict_box(str(pair.get("name")), pair.get("verdict"), lines, why))
    out.append(_si_ecl_line(pair.get("assumptions"), said))
    if pair.get("technical_trial") and corners:
        out.append("<p class=warnline>The waveforms are a technical trial: the drivers are not the real "
                   "differential driver.</p>")
    rows = []
    for v in verdicts:
        lim, item = v.get("limit"), v.get("item")
        value, error = n(v.get("value")), n(v.get("value_error"))
        at = v.get("section")
        if at is not None and not v.get("coupled", True):
            at = f"{at} (uncoupled)"
        if item == "skew_s":                                    # seconds in the document, ps on the page
            at = " ".join(x for x in (v.get("corner"), v.get("probe_p")) if x) or None
            lim = f"{v.get('limit_kind') or ''} {n(lim, '.4g', 1e12)} ps"
            value = _si_skew(v.get("value"), v.get("value_error"))
            error = "–" if v.get("value_error") is None else f"{n(v.get('value_error'), '.3g', 1e12)} ps"
        else:
            lim = (" to ".join(n(x) for x in lim) if isinstance(lim, (list, tuple))
                   else f"{v.get('limit_kind') or ''} {n(lim)}")
        rows.append(f'<tr data-item="{e(item)}">'
                    + _si_cells([item, at, value, error, lim], (2, 3, 4))
                    + f"<td>{_si_badge(v.get('verdict'))}</td>"
                    + _si_cells([(v.get("source") or {}).get("text", ""), v.get("reason") or ""]) + "</tr>")
    if rows:
        columns = ["Item", "Section or receiver", "Value", "Error (±)", "Limit", "Verdict", "Source",
                   "Reason"]
        out.append(_si_table("Verdicts", columns, rows,
                             note="The unit is in each item's name; the skew is shown in ps."))
    out += [_si_pair_z(pair, "zdiff", "Zdiff"), _si_pair_z(pair, "zcm", "Zcm")]
    rows = []
    for s in pair.get("profile") or []:
        cells = [s.get("index"), n(s.get("start_mm")), n(s.get("end_mm")), n(s.get("length_mm")),
                 s.get("layer"), "yes" if s.get("coupled") else "no", n(s.get("width_p_mm")),
                 n(s.get("width_n_mm")),
                 n(s.get("gap_mm")), n(s.get("zodd_ohm")), n(s.get("zeven_ohm")), n(s.get("zdiff_ohm")),
                 n(s.get("zdiff_error_ohm")), n(s.get("zcm_ohm")), n(s.get("zcm_error_ohm")),
                 "–" if s.get("note") else "yes" if s.get("error_reliable") else "NOT reliable",
                 "–" if not s.get("coupled") else "yes" if s.get("symmetric") else "no: approximation"]
        if s.get("note"):
            cells[5] = (f"no: {n(s.get('uncoupled_p_mm'))} mm of P, {n(s.get('uncoupled_n_mm'))} mm of N, "
                        f"{s['note']}")
        elif not s.get("coupled") and s.get("uncoupled_p_mm") is not None:
            cells[5] = (f"no: {n(s['uncoupled_p_mm'])} mm of P (Z0 {n(s.get('z0_p_ohm'))} Ω), "
                        f"{n(s.get('uncoupled_n_mm'))} mm of N (Z0 {n(s.get('z0_n_ohm'))} Ω)")
        rows.append(f'<tr data-section="{e(s.get("index"))}">'
                    f"{_si_cells(cells, (1, 2, 3, 6, 7, 8, 9, 10, 11, 12, 13, 14))}"
                    f"<td>{_si_badge(s['verdict']) if s.get('verdict') else '–'}</td></tr>")
    table = _si_table("Sections", ["Section", "From (mm)", "To (mm)", "Length (mm)", "Layer", "Coupled",
                                      "Width P (mm)", "Width N (mm)", "Gap (mm)", "Zodd (Ω)", "Zeven (Ω)",
                                      "Zdiff (Ω)", "Zdiff ± (Ω)", "Zcm (Ω)", "Zcm ± (Ω)", "Errors reliable",
                                      "Symmetric", "Verdict"], rows)
    out.append(f"<div class=wide>{table}</div>")
    limits = pair.get("limits") or {}
    skew_max = limits.get("skew_max_s")
    out.append(f"<h3>Skew and lengths</h3><p>Coupled {n(pair.get('coupled_length_mm'))} mm. Length "
               f"difference {n(pair.get('length_difference_mm'))} mm, delay difference "
               f"{n(pair.get('delay_difference_s'), '.4g', 1e12)} ps. Skew limit: "
               + (f"{n(skew_max, '.4g', 1e12)} ps.</p>" if skew_max is not None
                  else "none set, so skew is not judged.</p>"))
    if corners:
        out += [f"<p class=muted>{e(a)}</p>" for a in said if "rise and fall" in a][:1]
    else:
        why_not = [v.get("reason") for v in verdicts if v.get("item") == "skew_s" and v.get("reason")][:1]
        out.append(f"<p class=warnline>Skew not judged: {e(why_not[0])}</p>" if why_not else
                   "<p class=muted>The delay difference is that of the two lines, each alone.</p>")
    out.append(_si_skew_errors(pair))
    rows = []
    for side in ("p", "n"):
        m = pair.get(side) or {}
        cells = [side.upper(), m.get("channel"), ", ".join(m.get("nets") or []), m.get("driver"),
                 ", ".join(m.get("receivers") or []), n(m.get("length_mm")),
                 n(pair.get(f"uncoupled_length_{side}_mm")), n(m.get("delay_s"), ".4g", 1e12)]
        rows.append(f'<tr data-member="{side}">{_si_cells(cells, (5, 6, 7))}</tr>')
    out.append(_si_table("Members", ["Line", "Channel", "Nets", "Driver", "Receivers", "Length (mm)",
                                     "Uncoupled (mm)", "Delay (ps)"], rows))
    rows = []
    for corner, c in corners.items():
        for r in c.get("receivers", []):
            cells = [corner, r.get("probe_p"), r.get("probe_n"), n(r.get("v_diff_high_v")),
                     n(r.get("v_diff_low_v")), n(r.get("cm_peak_to_peak_v")),
                     _si_skew(r.get("skew_s"), r.get("skew_error_s")),
                     "yes" if r.get("skew_reliable") else f"NOT reliable: {r.get('skew_reason') or ''}",
                     n(c.get("step_s"), ".4g", 1e12), n(c.get("step_error_v"))]
            rows.append(f'<tr data-skew="{e(corner)}:{e(r.get("probe_p"))}">'
                        f"{_si_cells(cells, (3, 4, 5, 6, 8, 9))}</tr>")
    if rows:
        out.append(_si_table("Measured at the receivers", [
            "Corner", "P", "N", "Difference high (V)", "low (V)", "Common mode p-p (V)", "Skew (± error)",
            "Skew reliable", "Step (ps)", "Step error (V)"], rows))
    if corners:
        out += ["<h3>Waveforms</h3>", _si_pair_waves(pair, waves)]
    parts = [f"{x.get('ref')}: {n(x.get('resistance_ohm'))} Ω between {' and '.join(x.get('pins') or [])}"
             for x in pair.get("across_parts") or []]
    return out + [_si_list("Parts across P and N", parts), _si_list("Warnings", pair.get("warnings") or []),
                  _si_list("Assumptions of this pair", pair.get("assumptions") or []), "</section>"]


def write_si_pair_report(doc: Mapping[str, Any], path, *, waves: Optional[SiLabelled] = None,
                         project: str = "", board_name: str = "", title: str = "") -> Path:
    """One offline HTML page of an ``si pair`` document: per pair the verdict with its limits, Zdiff and Zcm
    along the line, the sections, lengths and skew, and the waveforms. ``waves``: per pair name,
    (run label, SiCornerWaves) holding the receivers of P and N (none: no plot); the difference and the
    common mode are computed here from them."""
    head = title or f"Coppernicus differential pairs: {project or doc.get('project') or board_name}"
    body = [x for p in doc.get("pairs", [])
            for x in _si_pair_html(p, (waves or {}).get(p.get("name"), []), doc.get("assumptions") or [])]
    why = _si_overall_why(doc, [(p.get("name"), p.get("verdict"),
                                 [p["error"].get("message")] if "error" in p else
                                 _si_reasons(p.get("verdicts") or [], p.get("verdict")))
                                for p in doc.get("pairs", [])])
    return _si_coupled_page(doc, path, head, _si_where(doc, project, board_name), body, why)


TOLERANCE_PAGE_CSS = NOISE_PAGE_CSS + "\n" + "td.missing { color: var(--warn); font-style: italic; }"


def write_tolerance_report(doc: Mapping[str, Any], path, *, project: str = "", board_name: str = "",
                           title: str = "") -> Path:
    """One offline HTML page of a ``tolerance`` document (``coppernicus tolerance``'s summary):
    the verdict, every failed and not-judged entry (those with no load row too: a misspelt key,
    a tolerance lost to a KiCad-fields rail), the warnings, and per load its four parts (mV
    below / above nominal, where each came from; a missing one says so, with its least value
    and what to do, never as 0), KiPI's transient estimate (shown, never judged) and the three
    checks (tolerance, total, allowed, margin, verdict, reason); then the assumptions and each
    solve's estimate."""
    from coppernicus.tolerance import CHECK_NAMES, PART_NAMES, PARTS

    def esc(x) -> str:
        return html.escape(str(x if x is not None else "–"))

    def side(x) -> str:
        return "–" if x is None else f"{x:.4g}"

    def pair(below, above) -> str:
        return f"{side(below)} / {side(above)} mV"
    failed = list(doc.get("failed", []))
    entries = "".join(
        f"<tr><td>{esc(e.get('item'))}</td><td>{esc(e.get('net'))}</td><td>{esc(e.get('limit'))}</td>"
        f"<td{' class=fail' if tag == 'FAIL' else ''}>{tag}</td><td>{esc(e.get('reason'))}</td></tr>"
        for tag, items in (("FAIL", failed), ("not judged", doc.get("not_judged", []))) for e in items)
    parts = []
    for ld in doc.get("loads", []):
        nominal = "no nominal" if ld.get("nominal_v") is None else f"nominal {ld['nominal_v']:g} V"
        via = f" from {ld['source']}" if ld.get("source") else ""
        probe = f", probe {ld['probe']}" if ld.get("probe") else ""
        verdict = {"pass": "PASS", "fail": "FAIL", "not_judged": "NOT JUDGED"}.get(
            ld.get("verdict"), "No tolerance set: the parts are shown, not judged")
        rows = []
        for kind in PARTS:
            p = (ld.get("parts") or {}).get(kind)
            if p is None:                 # missing, never 0: its least value where known, and why
                f = (ld.get("floors") or {}).get(kind)
                least = f"; at least {pair(f['below_mv'], f['above_mv'])} ({f['source']})" if f else ""
                rows.append(f"<tr><td>{esc(PART_NAMES[kind])}</td><td colspan=2 class=missing>"
                            f"{esc('missing' + least)}</td><td>–</td>"
                            f"<td>{esc((ld.get('hints') or {}).get(kind, ''))}</td></tr>")
            else:
                rows.append(f"<tr><td>{esc(PART_NAMES[kind])}</td>"
                            f"<td class=num>{esc(side(p['below_mv']))}</td>"
                            f"<td class=num>{esc(side(p['above_mv']))}</td><td>{esc(p.get('source'))}</td>"
                            f"<td>{esc(p.get('detail') or '')}</td></tr>")
        checks = []
        for kind, c in (ld.get("checks") or {}).items():
            if not c.get("limit"):
                continue
            passed = c.get("passed")
            tag = "FAIL" if passed is False else "PASS" if passed else "not judged"
            if passed is False:           # a failed check's words are in the document's failed list
                key = (ld.get("load"), ld.get("net"), c["limit"])
                reason = next((e.get("reason") for e in failed
                               if (e.get("item"), e.get("net"), e.get("limit")) == key), c.get("reason"))
            elif passed:
                reason = "within it on both sides, every part known"
            else:
                reason = c.get("reason")
            total = pair(c.get("below_mv"), c.get("above_mv"))
            allowed = pair(c.get("allowed_below_mv"), c.get("allowed_above_mv"))
            margin = pair(c.get("margin_below_mv"), c.get("margin_above_mv"))
            if not c.get("complete"):     # its sum is a least value, so its margin a most
                total += f" (at least: {', '.join(c.get('missing') or [])} missing)"
                margin += " (at most)" if c.get("margin_below_mv") is not None else ""
            checks.append(f"<tr><td>{esc(CHECK_NAMES.get(kind, kind))}</td><td>{esc(c['limit'])}</td>"
                          f"<td class=num>{esc(total)}</td><td class=num>{esc(allowed)}</td>"
                          f"<td class=num>{esc(margin)}</td><td{' class=fail' if tag == 'FAIL' else ''}>"
                          f"{tag}</td><td>{esc(reason)}</td></tr>")
        e = ld.get("transient_estimate")
        estimate = (f"<p>KiPI's transient estimate at {esc(ld.get('probe'))} (shown, never judged): "
                    f"{esc(pair(e.get('below_mv'), e.get('above_mv')))} below / above nominal, "
                    f"{esc(pair(e.get('below_20mhz_mv'), e.get('above_20mhz_mv')))} through 20 MHz.</p>"
                    if e else "")
        stand = ("<p>KiPI stand-ins behind an aggressor's ripple (its value not used): "
                 + esc("; ".join(ld["stand_ins"])) + "</p>" if ld.get("stand_ins") else "")
        parts += [f"<section><h2>Load {esc(ld.get('load'))} on {esc(ld.get('net'))} <span class=muted>"
                  f"({esc(nominal + via + probe)})</span></h2>", f"<p class=verdict>{esc(verdict)}</p>",
                  "<h3>Parts</h3><div class=scroll><table><thead><tr><th>Part</th>"
                  "<th class=num>Below nominal (mV)</th><th class=num>Above nominal (mV)</th><th>From</th>"
                  f"<th>Detail, or what to do</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>",
                  estimate, stand,
                  ("<h3>Checks</h3><div class=scroll><table><thead><tr><th>Check</th><th>Tolerance</th>"
                   "<th class=num>Total below / above</th><th class=num>Allowed below / above</th>"
                   "<th class=num>Margin below / above</th><th>Verdict</th><th>Reason</th></tr></thead>"
                   f"<tbody>{''.join(checks)}</tbody></table></div>") if checks else "", "</section>"]
    head = title or f"Coppernicus tolerance stack-up: {project or board_name}"
    where = " · ".join(x for x in (f"Project {project}" if project else "",
                                   f"board {board_name}" if board_name else "") if x)
    warns = "".join(f"<li>{esc(w)}</li>" for w in doc.get("warnings", []))
    notes = "".join(f"<li>{esc(a)}</li>" for a in doc.get("assumptions", []))
    costs = "".join(f"<li>{esc(e.get('solve'))}: {esc(e.get('text'))}</li>" for e in doc.get("estimates", []))
    page = "\n".join([
        *_page_top(head, where, TOLERANCE_PAGE_CSS),
        f"<p class=verdict>Verdict: {esc(doc.get('verdict'))}. {esc(doc.get('verdict_note', ''))}</p>",
        ("<h3>Failed and not judged</h3><div class=scroll><table><thead><tr><th>Load</th><th>Net</th>"
         "<th>Tolerance</th><th>Verdict</th><th>Reason</th></tr></thead>"
         f"<tbody>{entries}</tbody></table></div>") if entries else "",
        f"<h3>Warnings</h3><ul>{warns}</ul>" if warns else "",
        *parts,
        f"<details><summary>Assumptions</summary><ul>{notes}</ul></details>",
        f"<details><summary>Each solve's cost, estimated before it ran</summary><ul>{costs}</ul></details>"
        if costs else "",
        f"<p class=muted>Generated by Coppernicus {esc(__version__)}. Board files were only read. This "
        "page works offline: everything it shows is inside this file. Verdicts only against the "
        "tolerances set in the project file, a check judged only when every part is known (a missing "
        "part is never 0); KiPI's transient estimate is shown, never judged.</p>", "</body></html>", ""])
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out


# ---------------------------------------------------------------------- the thermal transient

THERMAL_CURVE_SAMPLES = 4000          # samples a timeline keeps in the page, at most...
THERMAL_CURVE_VALUES = 4_000_000      # ...and values over all curves and timelines (at least 400 samples)
THERMAL_MAX_PARTS = 300               # parts with a curve in the page: the hottest
THERMAL_MAP_MB = 16.0                 # the maps' share of the page; above it their cells are merged
THERMAL_FIRST = 8                     # curves shown when the page opens, about


def _thermal_step(span_c: float) -> float:
    """The storage step of the temperatures: 1, 2 or 5 times a power of ten, at least 0.001 °C and
    a 20000th of the span (so the codes fit in 16 bits)."""
    least = max(span_c / 20000.0, 1e-3)
    mag = 10.0 ** math.floor(math.log10(least))
    return next(k * mag for k in (1.0, 2.0, 5.0, 10.0) if k * mag >= least * (1 - 1e-9))


def _thermal_codes(t_c: np.ndarray, lo: float, step: float) -> np.ndarray:
    """uint16 codes: 0 no value (NaN), 1.. the temperature from ``lo`` in ``step``."""
    q = np.zeros(t_c.shape, dtype=np.uint16)
    live = np.isfinite(t_c)
    q[live] = 1 + np.clip(np.rint((t_c[live].astype(float) - lo) / step), 0, 65534).astype(np.uint16)
    return q


def _thermal_thin(times: np.ndarray, rows: np.ndarray, must: Iterable[int],
                  limit: int, enough: float = 0.0) -> Tuple[np.ndarray, float]:
    """The samples a timeline keeps, and how far (°C) the straight lines between them pass from any
    sample left out, over every row. All of them up to ``limit``; above it the first, the last,
    ``must`` and an even spread, then, in rounds until the lines pass within ``enough``, the sample
    furthest from the line in each stretch."""
    n = len(times)
    if n <= limit:
        return np.arange(n), 0.0
    keep = np.union1d(np.linspace(0, n - 1, max(2, limit // 10)).astype(int), np.fromiter(must, dtype=int))

    def errors() -> np.ndarray:
        worst = np.zeros(n)
        for row in rows:
            np.maximum(worst, np.abs(row - np.interp(times, times[keep], row[keep])), out=worst)
        return worst
    worst = errors()
    while len(keep) < limit and worst.max() > enough:
        tops = [a + 1 + int(np.argmax(worst[a + 1:b])) for a, b in zip(keep[:-1], keep[1:]) if b - a > 1]
        tops = sorted((k for k in tops if worst[k] > 0), key=lambda k: -worst[k])
        # Half of the room a round: the next one sees what these leave.
        keep = np.union1d(keep, tops[:max(1, (limit - len(keep)) // 2)])
        worst = errors()
    return keep, float(worst.max())


def _thermal_coarse(t_c: np.ndarray, k: int) -> np.ndarray:
    """Blocks of ``k`` × ``k`` cells as one, at the hottest of them (a hot spot is never lost)."""
    if k == 1:
        return t_c
    ny, nx = (-(-n // k) for n in t_c.shape)
    full = np.full((ny * k, nx * k), np.nan, dtype=t_c.dtype)
    full[:t_c.shape[0], :t_c.shape[1]] = t_c
    return np.fmax.reduce(np.fmax.reduce(full.reshape(ny, k, nx, k), axis=3), axis=1)


def _thermal_targets(result, judged: Iterable[str] = ()) -> Tuple[List[Dict[str, Any]], List[int]]:
    """What the page has a curve of: the board, every probe, and the hottest parts (hottest first, at
    most :data:`THERMAL_MAX_PARTS`, and any other with a limit: ``judged``, names or references) with
    their index in ``result.parts``."""
    curves = [{p.name: p.max_c for p in run.parts} for run in result.runs.values()]
    peaks = {i: max(float(np.nanmax(c[p.name])) for c in curves) for i, p in enumerate(result.parts)
             if all(p.name in c for c in curves)}
    judged = set(judged)
    limited = [bool(judged & {p.name, p.ref}) for p in result.parts]
    order = sorted(peaks, key=lambda i: -peaks[i])
    order = [i for k, i in enumerate(order) if k < THERMAL_MAX_PARTS or limited[i]]
    probes = next(iter(result.runs.values())).probes if result.runs else []
    targets: List[Dict[str, Any]] = [{"kind": "board", "name": "Board maximum", "mean_row": None}]
    targets += [{"kind": "probe", "name": c.probe.name, "layer": c.probe.layer, "x": c.probe.x_mm,
                 "y": c.probe.y_mm, "mean_row": None} for c in probes]
    first = len(targets) + len(order)
    for k, i in enumerate(order):
        p = result.parts[i]
        targets.append({"kind": "part", "name": p.name, "ref": p.ref, "x": p.x_mm, "y": p.y_mm,
                        "layer": result.layers[-1 if p.side == "bottom" else 0], "peak_c": peaks[i],
                        "limited": limited[i], "mean_row": first + k})
    return targets, order


def _thermal_maps(result, lo: float, step: float) -> Tuple[Dict[str, List[Dict[str, Any]]], int]:
    """Each timeline's saved instants with their maps encoded, and the cells merged per side (1: the
    solve's own grid) to keep them all under :data:`THERMAL_MAP_MB`."""
    k = 1
    while True:
        saved: Dict[str, List[Dict[str, Any]]] = {}
        size = 0
        for name, run in result.runs.items():
            instants = {s.t_s: s for s in run.saved}           # two requests may fall on one step
            saved[name] = []
            for t_s, s in sorted(instants.items()):
                maps = [{"layer": m.layer_name, "hot": m.hottest(),
                         "t": encode(_thermal_codes(_thermal_coarse(m.t_c, k), lo, step))} for m in s.maps]
                size += sum(len(m["t"]) for m in maps)
                saved[name].append({"t": t_s, "peak_c": max(m["hot"][2] for m in maps), "maps": maps})
        if size <= THERMAL_MAP_MB * 1e6:
            return saved, k
        k = max(k + 1, math.ceil(k * math.sqrt(size / (THERMAL_MAP_MB * 1e6))))


def _thermal_data(result, doc: Mapping[str, Any], outline: Sequence[np.ndarray]) -> Dict[str, Any]:
    """What the page's script draws from. ``runs[].stats`` (highest, its time, end) are the full
    curves' own; the curves and maps are stored in steps of ``scale.step``."""
    limits = [*(doc.get("verdicts") or []), *(doc.get("not_judged") or [])]
    targets, order = _thermal_targets(result, [str(v.get("target")) for v in limits])
    maps = [m for run in result.runs.values() for s in run.saved for m in s.maps]
    map_range = [min(float(np.nanmin(m.t_c)) for m in maps), max(m.peak_c for m in maps)] if maps else None
    tables = {}
    for name, run in result.runs.items():
        parts = [run.part(result.parts[i].name) for i in order]
        tables[name] = np.array([run.board_max_c, *(c.t_c for c in run.probes), *(p.max_c for p in parts),
                                 *(p.mean_c for p in parts)], dtype=float)
    ends = [(float(np.nanmin(t)), float(np.nanmax(t))) for t in tables.values()]
    ends += [map_range] if maps else []
    lo = math.floor(min(e[0] for e in ends))
    step = _thermal_step(max(e[1] for e in ends) - lo)
    errors = [run.check.by_step_c for run in result.runs.values() if run.check and len(run.check.by_step_c)]
    error_step = _thermal_step(2.0 * max((float(np.max(e)) for e in errors), default=0.0))
    rows = len(targets) + len(order)                        # the parts' means come last
    limit = min(THERMAL_CURVE_SAMPLES, max(400, THERMAL_CURVE_VALUES // (rows * len(tables))))
    saved, merged = _thermal_maps(result, lo, step)
    runs = []
    for name, run in result.runs.items():
        t, table = run.times_s, tables[name]
        peaks = np.nanargmax(table, axis=1)
        changes = np.rint(np.array([s.t1_s for s in run.timeline]) / run.dt_s).astype(int)
        changes = np.clip(changes, 0, len(t) - 1)
        must = {*peaks.tolist(), *(changes.tolist() if len(changes) <= limit // 4 else [])}
        keep, off = _thermal_thin(t, table, must, limit, step / 2)
        error = np.full(len(t), np.nan)
        if run.check:                                       # by step 1, as error_c: twice the difference
            by = np.asarray(run.check.by_step_c, dtype=float)[:len(t) - 1]
            error[1:1 + len(by)] = 2.0 * by
        runs.append({
            "name": name, "samples": len(t), "off_c": off, "t": [float(f"{x:.9g}") for x in t[keep]],
            "steps": [{"t0": s.t0_s, "t1": s.t1_s, "state": s.state} for s in run.timeline],
            "curves": encode(_thermal_codes(table[:, keep], lo, step)),
            "error": encode(_thermal_codes(error[None, keep], 0.0, error_step)) if run.check else None,
            "stats": [[row[k], t[k], row[-1]] for row, k in zip(table, peaks)], "saved": saved[name]})
    probes = sum(t["kind"] == "probe" for t in targets)
    parts_first = max(3, THERMAL_FIRST - 1 - min(probes, 4))
    first = [0, *range(1, 1 + min(probes, 4)),
             *range(1 + probes, min(len(targets), 1 + probes + parts_first))]
    first += [k for k, t in enumerate(targets) if t.get("limited") and k not in first][:THERMAL_FIRST]
    grid = None
    if maps:
        cell = maps[0].cell_mm or result.grid_mm
        ny, nx = _thermal_coarse(maps[0].t_c, merged).shape
        grid = {"x0": float(maps[0].x_mm[0]) - cell / 2, "y0": float(maps[0].y_mm[0]) - cell / 2,
                "cell": cell * merged, "nx": nx, "ny": ny, "merged": merged}
    return _plain({
        "targets": targets, "rows": rows, "first": first, "runs": runs, "scale": {"lo": lo, "step": step},
        "error_scale": {"lo": 0.0, "step": error_step}, "map_range": map_range, "grid": grid,
        "range": [min(float(np.nanmin(t)) for t in tables.values()),
                  max(float(np.nanmax(t)) for t in tables.values())],
        "outline": [np.round(np.asarray(r, dtype=float), 3).tolist() for r in outline] if maps else [],
        "cmap": _cmap("inferno") if maps else [],
        "limits": [{k: v.get(k) for k in ("timeline", "target", "limit_c")} for v in limits]})


def _thermal_verdict(verdicts: Sequence[Mapping[str, Any]],
                     not_judged: Sequence[Mapping[str, Any]] = ()) -> Tuple[str, str]:
    """The run's verdict in words, from the document's verdicts and the limits it could not judge, and
    its class. A fail wins; else one limit not judged makes the run not judged, never a pass."""
    total = len(verdicts) + len(not_judged)
    if not total:
        return "Not judged: no temperature limit was set.", ""
    failed = sum(v.get("status") == "fail" for v in verdicts)
    passed = sum(v.get("status") == "pass" for v in verdicts)
    rest = total - failed - passed
    also = f" {rest} not judged." if rest else ""
    if failed:
        return f"FAIL: {failed} of {total} limit(s) exceeded.{also}", "fail"
    if rest:
        return f"Not judged: {rest} of {total} limit(s); {passed} kept.", ""
    return f"PASS: {passed} limit(s) kept.", "pass"


def _thermal_verdict_row(v: Mapping[str, Any]) -> str:
    e, n, status = _si_esc, _si_num, v.get("status")
    word, cls = {"fail": ("FAIL", "fail"), "pass": ("pass", "pass")}.get(
        status, (str(status or "not judged").replace("_", " "), "muted"))
    if v.get("reason"):
        word = f"{word}: {v['reason']}"
    target = "Board maximum" if v.get("target") == "board" else v.get("target")
    return (f"<tr><td>{e(v.get('timeline'))}</td><td>{e(target)}</td>"
            f"<td class=num>{e(n(v.get('limit_c'), 'g'))}</td>"
            f"<td class=num>{e(n(v.get('max_c'), '.2f'))}</td>"
            f"<td class=num>{e(n(v.get('error_c'), '.3g'))}</td>"
            f"<td class=num>{e(n(v.get('first_exceeded_s'), 'g'))}</td>"
            f"<td class={cls}>{e(word)}</td><td>{e(v.get('source'))}</td></tr>")


def _thermal_error_lines(result) -> List[str]:
    """Each timeline's time-step error (its dt/2 check): how much, when, where, up to when, and the states
    too short for it."""
    from coppernicus.thermal_transient_doc import short_states_text
    out = []
    for name, run in result.runs.items():
        c, left_out = run.check, short_states_text(result.short_states(run))
        left_out = f" {left_out[0].upper()}{left_out[1:]}." if left_out else ""
        if c is None:
            out.append(f"{name}: not checked (time step {run.dt_s:g} s).{left_out}")
            continue
        until = ("compared over the whole span" if c.whole_span else
                 f"compared only up to {c.until_s:g} s, not checked after")
        out.append(f"{name}: about {c.error_c:.2g} °C at its worst, at {c.t_s:g} s, "
                   f"({c.x_mm:.1f}, {c.y_mm:.1f}) mm on {c.layer} (time step {run.dt_s:g} s, {until})."
                   f"{left_out}")
    return out


def _thermal_result_rows(result, data: Mapping[str, Any], targets: Iterable[int]) -> List[str]:
    e, rows = _si_esc, []
    for k in targets:
        t = data["targets"][k]
        where = {"board": "hottest cell, any layer", "probe": f"probe on {t.get('layer')}",
                 "part": f"board under the part, {t.get('layer')}"}[t["kind"]]
        for r in data["runs"]:
            top, at, end = r["stats"][k]
            check = result.runs[r["name"]].check
            rows.append(f"<tr><td>{e(t['name'])}</td><td>{e(where)}</td><td>{e(r['name'])}</td>"
                        f"<td class=num>{top:.2f}</td><td class=num>{at:g}</td><td class=num>{end:.2f}</td>"
                        f"<td class=num>{e(f'{check.error_c:.2g}' if check else 'not checked')}</td></tr>")
    return rows


def _thermal_storage_note(data: Mapping[str, Any]) -> str:
    """How the page holds the curves and the maps, for its reader."""
    out = [f"Curves and maps are stored in steps of {data['scale']['step']:g} °C; the tables come from the "
           "solve's own numbers."]
    cut = [r for r in data["runs"] if len(r["t"]) < r["samples"]]
    if cut:
        off = max(max(r["off_c"] for r in cut), 1e-3)
        out.append(f"{len(cut)} timeline(s) have more samples than the page keeps (up to "
                   f"{max(r['samples'] for r in cut)}, {max(len(r['t']) for r in cut)} kept): the lines "
                   f"drawn pass within {off:.2g} °C of every sample left out.")
    if data["grid"] and data["grid"]["merged"] > 1:
        k = data["grid"]["merged"]
        out.append(f"To bound the page's size, a cell of the maps is {k} × {k} cells of the solve and shows "
                   "the hottest of them.")
    return " ".join(out)


_THERMAL_COLUMNS = ("Where", "Read as", "Timeline", "Highest (°C)", "At (s)", "At the end (°C)",
                    "Time-step error, worst (°C)")


def _thermal_plots_html(result, data: Mapping[str, Any]) -> List[str]:
    """The curves, the maps with their slider and the comparison: what the script fills in."""
    parts = sum(t["kind"] == "part" for t in data["targets"])
    out = ['<p id="tt-status" hidden></p>',
           "<noscript><p class=muted>The curves and the maps need JavaScript; the tables hold the "
           "numbers.</p></noscript>", "<section><h2>Temperature over time</h2>",
           "<p class=muted>One plot per timeline, on one temperature scale; the strip along the time axis "
           "names the load state. A click on a plot shows the saved map nearest to that time.</p>",
           '<div class="siplot-bar" id="tt-legend" role="group" aria-label="Curves shown"></div>']
    if parts:
        more = (f" Only {parts} of {len(result.parts)} parts have a curve here: the hottest."
                if parts < len(result.parts) else "")
        out += [f'<details class="tt-parts"><summary>Choose among {parts} part(s)</summary>',
                "<p class=muted>The board's temperature under each part, hottest first, not the part's "
                f"own.{more}</p>",
                '<div class="siplot-bar"><label>Find <input type="search" id="tt-find"></label>'
                '<label>Curve <select id="tt-mean"><option value="max">hottest cell under the part</option>'
                '<option value="mean">mean under the part</option></select></label></div>',
                '<div class="tt-list" id="tt-list"></div></details>']
    out += ['<figure class="siplot" id="tt-curves"></figure></section>']
    if data["grid"]:
        lo, hi = data["map_range"]
        ends = "".join(f"<span>{lo + (hi - lo) * k / 4:.1f}</span>" for k in range(5))
        out += ["<section><h2>Board temperature at the saved instants</h2>",
                '<div class="siplot-bar"><label>Timeline <select id="tt-run"></select></label>'
                '<input type="range" id="tt-slider" min="0" max="0" step="1" value="0" '
                'aria-label="Saved instant"><span id="tt-time"></span></div>',
                '<div class="tt-maps" id="tt-maps"></div>',
                f'<div class="tt-scale"><div class="ramp" id="tt-ramp"></div><div class="ends">{ends}</div>'
                "°C, one scale for every saved map of every timeline</div>",
                '<p class="siplot-read" id="tt-map-read"></p>',
                "<p class=muted>Seen from the top. Circles: the probes and parts whose curves are shown. The "
                "board may have been hotter between the saved instants: the curves say when.</p></section>"]
    else:
        out += ["<p class=muted>No map was saved.</p>"]
    if len(data["runs"]) > 1:
        out += ["<section><h2>Timelines compared</h2>",
                '<div class="siplot-bar"><label>Where <select id="tt-target"></select></label></div>',
                '<div class="siplot-bar" id="tt-runs" role="group" aria-label="Timelines shown"></div>',
                '<figure class="siplot" id="tt-compare"></figure>',
                '<div class=scroll><table><caption class=muted id="tt-compared"></caption><thead><tr>'
                "<th>Timeline</th><th class=num>Highest</th><th class=num>At</th>"
                '<th class=num>At the end</th></tr></thead>'
                '<tbody id="tt-compare-rows"></tbody></table></div></section>']
    return out


def write_thermal_transient_report(result, doc: Mapping[str, Any], path, *, project: str = "",
                                   board_name: str = "", outline: Sequence[np.ndarray] = ()) -> Path:
    """One offline HTML page of a board's thermal transient: ``result`` (a
    :class:`coppernicus.thermal_transient.ThermalTransientResult`) and ``doc``, its document. The curves
    of every timeline with their load states, the saved maps under a time slider, one target compared
    across the timelines, the time-step error, the heat capacities, the assumptions and the warnings.
    Verdicts are ``doc["verdicts"]`` alone (each: timeline, target, limit_c, max_c, error_c,
    first_exceeded_s, status, source), with the limits of ``doc["not_judged"]`` (timeline, target, limit_c,
    max_c, error_c, reason, source), which are never a pass; ``doc["warnings"]`` and
    ``doc["assumptions"]`` default to the result's."""
    e = _si_esc
    data = _thermal_data(result, doc, outline)
    verdicts = doc.get("verdicts") or []
    not_judged = doc.get("not_judged") or []
    words, cls = _thermal_verdict(verdicts, not_judged)
    judged = [_thermal_verdict_row(v) for v in (*verdicts, *not_judged)]
    errors = "".join(f"<p>{e(x)}</p>" for x in _thermal_error_lines(result))
    head_rows = [k for k, t in enumerate(data["targets"]) if t["kind"] != "part"]
    part_rows = [k for k, t in enumerate(data["targets"]) if t["kind"] == "part"]
    top_rows = [k for i, k in enumerate(part_rows) if i < THERMAL_FIRST or data["targets"][k]["limited"]]
    more = [k for k in part_rows if k not in top_rows]
    c = result.capacity
    without = len(result.parts_without_capacity())
    capacity = [("Copper", c.copper_j_per_k), ("Laminate", c.laminate_j_per_k),
                (f"Parts ({len(result.parts) - without} with a heat capacity, {without} without)",
                 c.parts_j_per_k),
                ("Total", c.total_j_per_k)]
    entered = any(s.dissipation_w for s in result.states.values())    # the parts' own watts: a column more
    states = [f"<tr><td>{e(s.name)}</td><td class=num>{s.heat_w:.4g}</td><td>"
              f"{e(', '.join(f'{k} {w:.3g}' for k, w in s.heat_by_kind_w.items() if w))}</td>"
              + (f"<td>{e(dissipation_text(s.dissipation_w) or 'none')}</td>" if entered else "")
              + f"<td>{'yes' if s.converged else 'NO'}</td></tr>" for s in result.states.values()]
    energy = [f"<tr><td>{e(n)}</td>" + "".join(f"<td class=num>{x:.4g}</td>" for x in (
        r.energy.heat_j, *([result.dissipation_j(r)] if entered else []), r.energy.stored_j,
        r.energy.to_ambient_j)) + "</tr>" for n, r in result.runs.items()]

    def items(key: str) -> str:
        found = doc.get(key)
        return "".join(f"<li>{e(x)}</li>" for x in (getattr(result, key) if found is None else found))
    warns, notes = items("warnings"), items("assumptions")
    head = f"Coppernicus thermal transient: {project or board_name}"
    where = " · ".join(x for x in (f"Project {project}" if project else "",
                                   f"board {board_name}" if board_name else "") if x)
    page = "\n".join([
        *_page_top(head, where, "\n".join([NOISE_PAGE_CSS, _asset("si_plots.css"),
                                           _asset("thermal_transient.css")])),
        f'<p class="verdict {cls}">{e(words)}</p>',
        _si_table("Limits", ("Timeline", "Where", "Limit (°C)", "Highest (°C)",
                             "Estimated time-step error there (°C)", "First exceeded (s)",
                             "Verdict", "Limit from"), judged,
                  f"Pass: the highest temperature is within the limit, with {ERROR_MARGIN:g} times the "
                  "estimated time-step error there added.")
        if judged else "",
        '<div class="tt-error"><b>Estimated time-step error of the results below</b>', errors,
        "<p class=muted>An estimate of the accuracy, never a verdict: from the same run at half the time "
        f"step. A limit passes only with {ERROR_MARGIN:g} times the error at its place added. It covers the "
        "time step only, not the heat capacities, the convection or the grid.</p></div>",
        f"<h3>Warnings</h3><ul>{warns}</ul>" if warns else "",
        *_thermal_plots_html(result, data),
        "<section><h2>Highest and final temperatures</h2>",
        _si_table("Board, probes and the hottest parts", _THERMAL_COLUMNS,
                  _thermal_result_rows(result, data, head_rows + top_rows),
                  "The time-step error is the timeline's worst, anywhere on the board and at any time."),
        f"<details><summary>{len(more)} more part(s)</summary>"
        + _si_table("Other parts", _THERMAL_COLUMNS, _thermal_result_rows(result, data, more))
        + "</details>" if more else "", "</section>",
        "<section><h2>Heat</h2>",
        _si_table("Heat capacity", ("Of", "Heat capacity (J/K)"),
                  [f"<tr><td>{e(n)}</td><td class=num>{v:.4g}</td></tr>" for n, v in capacity]),
        f"<p>Ambient {result.ambient_c:g} °C, start {result.start_c:g} °C, convection "
        f"{result.h_w_m2k:.3g} W/(m²·K) per face (air at {result.airflow_m_s:g} m/s). Time scale of the "
        "whole board (total heat capacity over total conductance to the ambient): "
        f"{result.lumped_tau_s:.3g} s, not calibrated.</p>",
        _si_table("Load states", (
            "State", "Heat (W)", "From, W", *(["Part dissipation, entered"] if entered else []), "Converged"),
                  states),
        _si_table("Energy over each timeline",
                  ("Timeline", "Heat in (J)", *(["Of which part dissipation (J)"] if entered else []),
                   "Stored (J)", "To the ambient (J)"), energy),
        "</section>",
        f"<details open><summary>Assumptions</summary><ul>{notes}</ul></details>",
        f"<p class=muted>{e(_thermal_storage_note(data))}</p>",
        f"<p class=muted>Generated by Coppernicus {e(__version__)}. Board files were only read. This page "
        "works offline: everything it shows is inside this file. Verdicts only against the temperature "
        "limits the user set.</p>",
        f'<script type="application/json" id="tt-data">{_si_json(data)}</script>',
        f"<script>{_asset('si_plots.js')}</script>", f"<script>{_asset('thermal_transient.js')}</script>",
        "</body></html>", ""])
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out


def kind_label(p: Problem) -> str:
    """The word for a problem's kind on the page, from its own title: a ground's "rise" is a
    "ground shift" when its title says so (a ground below 0 V)."""
    if p.kind == "rise":
        return "ground shift" if "shift" in p.title.lower() else "ground rise"
    return {"return": "ground return"}.get(p.kind, p.kind)


def verdict_text(judged: Mapping[str, Any]) -> str:
    """The verdict in words, for the page: the limits that were set, a failure, and every
    item a set limit could not judge (both when a rail fails and has such items); then the
    count of attention items, which is no part of the verdict."""
    n = judged.get("attention") or 0
    note = (f" {n} attention item{'' if n == 1 else 's'}: current crowding above Coppernicus's "
            "current-density default, not a verdict." if n else "")
    return _verdict_words(judged) + note


def _verdict_words(judged: Mapping[str, Any]) -> str:
    lim = judged.get("limits") or {}
    words = {"max_drop_pct": "load drop ≤ {:.3g} % of the source voltage",
             "max_current_density_a_mm2": "current-crowding mean |J| ≤ {:.4g} A/mm²",
             "max_via_current_a": "current per via ≤ {:.4g} A",
             "max_ground_rise_mv": "ground rise ≤ {:.4g} mV above 0 V"}
    parts = "; ".join(words[k].format(v) for k, v in lim.items() if k in words)
    unjudged = judged.get("not_judged") or []
    items = "; ".join(f"{u['item']} ({u['limit']}): {u['reason']}" for u in unjudged)
    failed = judged.get("failed", 0)
    if judged.get("verdict") == "fail":
        text = (f"Fails against the limits you set: {parts}. {failed} problem"
                f"{'' if failed == 1 else 's'} over a limit.")
        return f"{text} Not judged: {items}." if unjudged else text
    if judged.get("verdict") == "pass":
        return f"Within the limits you set: {parts}. Limits you did not set are not checked."
    if unjudged:
        return f"Not judged against the limits you set ({parts}): {items}."
    return "Not judged: no limits were set, so the problems below are ranked, not judged."


def _shown_settings(settings: Mapping[str, Any]) -> Dict[str, Any]:
    """The settings as the page lists them, one line each: a mapping (copper_thickness_mm)
    as "B.Cu 0.07 mm, ...", left out when empty; a mesher not chosen as the mesher this process
    meshes with (the default it installed, the app's included; Triangle where nothing is
    installed), as the summaries record it, whoever wrote the page (the CLI or the app)."""
    from coppernicus.engine.ac import solve_mesher
    out = {}
    for key, value in settings.items():
        if key == "mesher" and value is None:
            value = solve_mesher()
        if isinstance(value, Mapping):
            if not value:
                continue
            value = ", ".join(f"{name} {float(mm):g} mm" for name, mm in sorted(value.items()))
        out[key] = value
    return out


def _plain(obj: Any) -> Any:
    """``obj`` as JSON data: numpy scalars and arrays made plain, NaN and inf made ``None``,
    tuples made lists. Unlike the service's JSON, floats are not rounded."""
    if isinstance(obj, dict):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return _plain(obj.tolist())
    if isinstance(obj, (bool, np.bool_)):
        return bool(obj)
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        return float(obj) if math.isfinite(obj) else None
    if isinstance(obj, Path):
        return obj.as_posix()
    return obj


def _asset(name: str) -> str:
    """The page's template, stylesheet or script, shipped next to this module."""
    from importlib.resources import files
    return files("coppernicus").joinpath("report_assets", name).read_text(encoding="utf-8")
