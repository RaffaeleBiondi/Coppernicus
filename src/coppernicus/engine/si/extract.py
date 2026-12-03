"""Per-section line constants of a channel, with error control (SI Task 1.5).

Physics. Each section of a channel (Task 1.4) is a uniform quasi-TEM line described by its 2-D cut:
the Maxwell capacitance C (dielectrics), C0 (vacuum), L = μ0ε0·C0⁻¹ and C_tanδ per metre of the line
and of the neighbour nets in its coupling window (Task 0.3a), extrapolated over three mesh levels with
an error estimate (Task 0.3b). The line's own impedance and delay with the neighbours present are
taken from its self terms: Z = √(L00/C00), τ = √(L00·C00) (C00 with the neighbours at 0 V, L00 with
them carrying no current: the values a quiet line sees to first order in the coupling; the matrices
are the full model). Near-end coupling of a neighbour j into the line, in the oracle's weak-coupling
convention (tests/si_refs/crosstalk.py: Kb = ¼(Lm/L + Cm/C)): Kb_j = ¼(|C_0j|/C_00 + |C0_0j|/C0_00),
for two conductors exactly ¼(L_0j/L_jj + C_0j/C_00).

The cut as a cross-section (:func:`cut_cross_section`):
- trapezoidal etch: every layer chord's narrow side is k·T narrower than its base (W_top = W − k·T,
  T the copper thickness, k = ``etch_top_width_reduction_mm_per_mm``; LordOfTheOhms' default rule is
  k = 0.7, tests/si_refs/lordoftheohms_cases.py), half on each side; a side clipped at the window
  stays vertical (its copper continues beyond); the insets are capped at half the chord's width (a
  sliver keeps half its width on top). The base (wide side) is on the dielectric: the bottom of
  top-layer copper, the top of bottom-layer copper; inner layers: ``etch_inner_base`` or
  ``etch_base_by_layer`` (the stackup does not say which side is the core). Barrels are not etched.
  The etch is applied along the cut: copper whose outline crosses the cut obliquely (pad and arc
  ends, plane edges at an angle) is etched as if its outline ran along the line. Default k = 0: the
  rectangle, declared.
- conformal solder mask: :class:`~coppernicus.engine.si.xsection.ConformalCoat` on the board's top
  ("F…" mask) or bottom ("B…") surface, thickness and εr from the cut (Task 1.1's stackup), loss
  tangent 0 (none is given); every copper on the surface is coated, pads included (the board's mask
  openings are not read); a mask with no thickness is not modelled (a warning).
- floating copper (net-less): one charge-neutral conductor per connected island (Task 0.3a's
  "floating" role, spec A2).
- neighbour or floating copper cut by the window's edge cannot lie inside the box: it is held at 0 V
  (a reference named "held:…") and reported; the window is first grown to bring it inside.
- box: the window across; up and down the copper and bands plus half the window's width.

Coupling window (spec A9, :func:`extract_channel`). Each section starts at its layer's default window
(Task 1.3: 30 × the nearest dielectric height) or the caller's, and is doubled, up to
``max_window_factor`` × that, while one of these holds anywhere along it: neighbour or floating copper
is cut by the window's edge; the doubled cut brings reference copper to a side wall where the cut at
the window has none (otherwise a reference that reaches no side wall is judged by Task 0.3b's decay
test, "weak reference"; coordinator ruling 2026-12-03); copper of another net (or floating) lies in
the doubled window beyond the window and its near-end coupling into the line is at or above
``kb_limit`` (1e-3). That coupling is probed by one solve of the doubled cut on the coarsest mesh level
(4h), the copper beyond the window a conductor of the matrix (refined like the line), every other
copper at 0 V: Kb_n of the formula above (floating copper beyond is probed as if it were a net: a
conservative proxy for a charge-neutral island). The window used, why it grew, and the largest Kb
beyond it (the next neighbour) are reported per segment; a reason left at the maximum window is an
issue.

Non-uniform sections (Task 1.4 gives their cuts at both ends and the middle). A piece's constants are
its middle cut's; its variation e_var = max over its two ends of |Z_end − Z_mid|/Z_mid and
|τ_end − τ_mid|/τ_mid (a bound on the deviation along the piece when Z and τ vary monotonically
between the cuts; a bump between them is not seen) is added to the middle cut's error estimate. A
piece is split at its middle while e_var exceeds ``variation_share`` × the target (half: the rest is
left for the cut's own estimate), down to ``max_subdivision_depth`` halvings and pieces of at least
``min_segment_mm`` (2 × that to split); a piece left above it is reported (not within the target).

Error display: an estimate that is not reliable is not a bound and is shown as "no reliable
estimate", never bare; a reliable one carries its validation scope (Task 0.3b: ≥ 0.648 × the true
error over the reliable results of 9 LordOfTheOhms cuts, the truth being the same box's
discretisation; masks, trapezoids, floating copper and multi-conductor cuts lie outside those cuts).

Cache. Every cut's extraction is stored by a SHA-256 key of: this module's version, Coppernicus's
version, the mesher and its version, Task 1.4's cut key (quantized geometry, roles, nets other than
the line's, materials, masks) and the extractor settings that change the solve (etch, mesh, error
control); in memory and as JSON in the user cache dir (``COPPERNICUS_CACHE_DIR`` redirects it); a
corrupt or unreadable entry is a miss. The line's net label is not in the key: a hit carries the
current one.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import shapely
from kipi.core.model.board import BoardSnapshot
from scipy.constants import epsilon_0, mu_0

import coppernicus
from coppernicus.engine.board import Board
from coppernicus.engine.meshing import session as mesher_session
from coppernicus.engine.si.loss import SkinFactor, skin_factor
from coppernicus.engine.si.sections import (
    EVENT_TOL_MM,
    GRID_MM,
    ROLE_FLOATING,
    ROLE_NEIGHBOUR,
    ChannelSections,
    Cut,
    CutCopper,
    PathCutter,
    ReferenceNets,
    Region,
    Section,
    SectionIssue,
)
from coppernicus.engine.si.stackup import SiStackup
from coppernicus.engine.si.topology import NetGraph
from coppernicus.engine.si.topology import Path as NetPath
from coppernicus.engine.si.xsection import (
    MESHER,
    ROLE_REFERENCE,
    ROLE_SIGNAL,
    TOUCH_MM,
    Conductor,
    ConformalCoat,
    CrossSection,
    DomainBox,
    MeshSettings,
    PolygonShape,
    resolved,
    solve,
)
from coppernicus.engine.si.xsection_accuracy import (
    VALIDATED_ESTIMATE_FACTOR,
    ErrorControl,
    PairModes,
)
from coppernicus.engine.si.xsection_accuracy import extract as extract_section

#: Bumped whenever this module's results change for the same inputs (it is in every cache key).
EXTRACTOR_VERSION = "si-extract-1"
#: The near-end coupling below which copper beyond the window is negligible (spec A9).
DEFAULT_KB_LIMIT = 1e-3
#: The window grows by doubling up to this factor × its default.
DEFAULT_MAX_WINDOW_FACTOR = 4.0
WINDOW_GROWTH = 2.0
#: Non-uniform pieces: at most this many halvings, pieces of at least this length (mm).
DEFAULT_MAX_SUBDIVISION_DEPTH = 3
DEFAULT_MIN_SEGMENT_MM = 0.05
#: The share of the error target left to a piece's variation along it.
DEFAULT_VARIATION_SHARE = 0.5
#: LordOfTheOhms' default etch rule (W_top = W − 0.7·T), for callers that want it.
LOO_ETCH_TOP_WIDTH_REDUCTION = 0.7
#: The narrow side keeps at least this fraction of a chord's width.
MIN_TOP_WIDTH_FRACTION = 0.5
#: The probe of copper beyond the window is solved on this level (the coarsest of 3: 4h).
PROBE_REFINEMENT = 0.25
CACHE_ENV = "COPPERNICUS_CACHE_DIR"
CACHE_SUBDIR = "si-xsection"
CACHE_FORMAT = 1
NO_RELIABLE_ESTIMATE = "no reliable estimate"
LINE = "signal"
BASES = ("bottom", "top")

# Issue kinds (in addition to Task 1.4's, passed through)
WINDOW_CAP = "window_cap"
COUPLING_BEYOND_WINDOW = "coupling_beyond_window"
SUBDIVISION_LIMIT = "subdivision_limit"
WINDOW_FAILED = "window_check_failed"
NOT_EXTRACTED = "not_extracted"
NO_REFERENCE = "no_reference"
WEAK_REFERENCE = "weak_reference"

ASSUMPTIONS = (
    "line constants per section from its 2-D cut (quasi-TEM, Task 0.3a), extrapolated over 3 mesh levels "
    "with an error estimate (Task 0.3b); the line's Z = √(L00/C00) and delay √(L00·C00) with the "
    "neighbours present (C00 with them at 0 V, L00 with them carrying no current); the matrices are the "
    "full model",
    "near-end coupling of a neighbour j into the line Kb_j = ¼(|C_0j|/C_00 + |C0_0j|/C0_00) (the oracle's "
    "weak-coupling convention, tests/si_refs/crosstalk.py)",
    "coupling window (spec A9): the layer's default (30 × the nearest dielectric height) or the caller's, "
    "doubled up to the maximum factor while neighbour or floating copper is cut by its edge, while the "
    "doubled cut brings reference copper to a side wall where the window has none, or while copper beyond "
    "the window couples Kb ≥ the limit into the line (probed by one 4h-level solve of the doubled cut, "
    "the copper beyond a conductor of the matrix, the rest at 0 V; floating copper probed as if a net, a "
    "conservative proxy); a reference that reaches "
    "no side wall otherwise is judged by Task 0.3b's decay test (weak reference) (coordinator ruling "
    "2026-12-03); copper beyond twice the window is not probed (at the default window, 30 × h, that is "
    "beyond 60 × h; with a caller's window under about 15 × h a neighbour coupling ≥ the limit just beyond "
    "twice the window can be missed)",
    "non-uniform sections: a piece's constants are its middle cut's; its variation (the largest relative "
    "change of Z or delay from the middle cut to either end cut: a bound when they vary monotonically "
    "between the cuts) is added to the middle cut's estimate; split at the middle while the variation "
    "exceeds the variation share of the target, within the depth and length limits",
    "neighbour or floating copper cut by the window's edge at the maximum window is held at 0 V (a "
    "reference) in the cut and reported with its coupling",
    "error estimate: shown only when reliable (Task 0.3b); otherwise 'no reliable estimate' (not a bound)",
    f"validated: a reliable estimate was ≥ {VALIDATED_ESTIMATE_FACTOR:g} × the true error over the reliable "
    "results of 9 LordOfTheOhms cuts (single and coupled microstrips and striplines, rectangular, no mask), "
    "the truth being the same box's discretisation (Task 0.3b); masks, trapezoids, floating copper and "
    "cuts with neighbours lie outside that validation",
    "cache: by the cut's key (Task 1.4: quantized geometry, roles, nets, materials, masks), the extractor "
    "settings, this module's and Coppernicus's versions and the mesher's; in memory and in the user cache "
    "dir",
)


# ---- settings -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ExtractorSettings:
    """Options of the extractor (the module docstring gives each rule).

    ``etch_top_width_reduction_mm_per_mm``: k of W_top = W − k·T (0: rectangles; LordOfTheOhms' rule
    0.7); ``etch_inner_base``: the wide side of inner-layer copper ("bottom" or "top"), per layer name
    in ``etch_base_by_layer``; ``mesh``: the finest mesh level (Task 0.3b adds 2h and 4h);
    ``control``: Task 0.3b's error control; ``kb_limit``: spec A9's coupling limit;
    ``max_window_factor``: the window's growth cap (× its default); ``max_subdivision_depth``,
    ``min_segment_mm``, ``variation_share``: the subdivision of non-uniform sections."""
    etch_top_width_reduction_mm_per_mm: float = 0.0
    etch_inner_base: str = "bottom"
    etch_base_by_layer: Tuple[Tuple[str, str], ...] = ()
    mesh: MeshSettings = field(default_factory=MeshSettings)
    control: ErrorControl = field(default_factory=ErrorControl)
    kb_limit: float = DEFAULT_KB_LIMIT
    max_window_factor: float = DEFAULT_MAX_WINDOW_FACTOR
    max_subdivision_depth: int = DEFAULT_MAX_SUBDIVISION_DEPTH
    min_segment_mm: float = DEFAULT_MIN_SEGMENT_MM
    variation_share: float = DEFAULT_VARIATION_SHARE

    def __post_init__(self):
        object.__setattr__(self, "etch_base_by_layer", tuple(tuple(p) for p in self.etch_base_by_layer))
        k = self.etch_top_width_reduction_mm_per_mm
        if not (math.isfinite(k) and k >= 0):
            raise ValueError(f"etch_top_width_reduction_mm_per_mm must be >= 0, not {k!r}")
        for layer, base in ((None, self.etch_inner_base), *self.etch_base_by_layer):
            if base not in BASES:
                raise ValueError(f"etch base{'' if layer is None else ' of ' + str(layer)} must be one of "
                                 f"{BASES}, not {base!r}")
        if not (math.isfinite(self.kb_limit) and 0 < self.kb_limit < 1):
            raise ValueError(f"kb_limit must be in (0, 1), not {self.kb_limit!r}")
        if not (math.isfinite(self.max_window_factor) and self.max_window_factor >= 1):
            raise ValueError(f"max_window_factor must be >= 1, not {self.max_window_factor!r}")
        if not (isinstance(self.max_subdivision_depth, int) and self.max_subdivision_depth >= 0):
            raise ValueError(f"max_subdivision_depth must be an int >= 0, not {self.max_subdivision_depth!r}")
        if not (math.isfinite(self.min_segment_mm) and self.min_segment_mm > 0):
            raise ValueError(f"min_segment_mm must be > 0, not {self.min_segment_mm!r}")
        if not (math.isfinite(self.variation_share) and 0 < self.variation_share <= 1):
            raise ValueError(f"variation_share must be in (0, 1], not {self.variation_share!r}")

    def base_of(self, layer: str) -> str:
        return dict(self.etch_base_by_layer).get(layer, self.etch_inner_base)

    def solve_key(self) -> tuple:
        """What of the settings changes a cut's extraction (in its cache key)."""
        k = _f(self.etch_top_width_reduction_mm_per_mm)
        etch = (k, self.etch_inner_base, tuple(sorted(self.etch_base_by_layer))) if k > 0 else (0.0,)
        m, c = self.mesh, self.control
        mesh = tuple(None if v is None else _f(float(v)) for v in
                     (m.h_near_mm, m.grading, m.h_far_mm, m.min_angle_deg, m.max_steiner_points))
        return (etch, mesh, (_f(c.target_error_pct), c.levels, _f(c.declared_order)))


def _f(x: float) -> float:
    return float(f"{x:.12g}")


# ---- the cut as a cross-section -------------------------------------------------------------------------


@dataclass(frozen=True)
class BuiltSection:
    """A cut as Task 0.3a's input (:func:`cut_cross_section`): the cross-section; the conductors held at
    0 V because the window cuts them (``held``) and the floating ones; the assumptions and warnings."""
    section: CrossSection
    held: Tuple[str, ...]
    floating: Tuple[str, ...]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]


def _surfaces(cut: Cut) -> Tuple[float, float]:
    """The board's bottom and top dielectric surfaces (z, mm)."""
    if not cut.dielectrics:
        raise ValueError("the cut has no dielectric bands: the board's surfaces are unknown")
    return min(b.z0_mm for b in cut.dielectrics), max(b.z1_mm for b in cut.dielectrics)


def _etched(c: CutCopper, cut: Cut, settings: ExtractorSettings, bottom: float, top: float) -> PolygonShape:
    k = settings.etch_top_width_reduction_mm_per_mm
    if k == 0 or not c.layer:
        return c.rectangle()
    lo, hi = cut.window_mm
    free_lo, free_hi = c.u0_mm > lo + GRID_MM, c.u1_mm < hi - GRID_MM
    if not (free_lo or free_hi):
        return c.rectangle()
    width = c.u1_mm - c.u0_mm
    inset = min(0.5 * k * (c.z1_mm - c.z0_mm), (1.0 - MIN_TOP_WIDTH_FRACTION) * width / (free_lo + free_hi))
    if c.z0_mm >= top - GRID_MM:
        base = "bottom"
    elif c.z1_mm <= bottom + GRID_MM:
        base = "top"
    else:
        base = settings.base_of(c.layer)
    return PolygonShape.trapezoid(c.u0_mm, c.u1_mm, c.z0_mm, c.z1_mm, inset_left_mm=inset if free_lo else 0.0,
                                  inset_right_mm=inset if free_hi else 0.0, base=base)


def _islands(rects: Sequence[CutCopper]) -> List[List[int]]:
    """Indices of ``rects`` grouped by connected copper (rectangles within the touch distance)."""
    group = list(range(len(rects)))

    def find(i):
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    boxes = [shapely.box(r.u0_mm, r.z0_mm, r.u1_mm, r.z1_mm) for r in rects]
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            if shapely.distance(boxes[i], boxes[j]) <= TOUCH_MM:
                group[find(i)] = find(j)
    out: Dict[int, List[int]] = {}
    for i in range(len(rects)):
        out.setdefault(find(i), []).append(i)
    return sorted(out.values(), key=lambda g: min(rects[i].u0_mm for i in g))


def _coats(cut: Cut, bottom: float, top: float) -> Tuple[List[ConformalCoat], List[str], List[str]]:
    coats, notes, warnings = [], [], []
    for m in cut.masks:
        side = {"F": "top", "B": "bottom"}.get(m.layer[:1].upper())
        if side is None:
            raise ValueError(f"solder mask {m.layer!r}: its side is not known (expected an F… or B… layer)")
        if m.thickness_mm is None or not m.thickness_mm > 0:
            warnings.append(f"solder mask {m.layer}: the board file gives no thickness: not modelled (air "
                            "over that surface)")
            continue
        coats.append(ConformalCoat(top if side == "top" else bottom, side, m.thickness_mm, m.epsilon_r, 0.0,
                                   m.layer))
        notes.append(f"solder mask {m.layer}: conformal, {m.thickness_mm:g} mm, εr {m.epsilon_r:g}, loss "
                     "tangent 0 (none given); every copper on the surface coated, pads included (mask "
                     "openings not read)")
    return coats, notes, warnings


def cut_cross_section(cut: Cut, settings: Optional[ExtractorSettings] = None, *,
                      beyond: Optional[Tuple[float, float]] = None) -> BuiltSection:
    """The cut as a cross-section (the module docstring gives each rule): the line first ("signal"),
    each neighbour net a signal conductor ("neighbour:NET"), each reference net a reference
    ("reference:NET"), each floating island a floating conductor ("floating:K"), copper the window cuts
    held at 0 V ("held:NET", "held:floating K"); etched per ``settings``; the solder masks as conformal
    coats. With ``beyond`` (a window (lo, hi) inside the cut's: the probe of spec A9), per net the
    non-reference copper entirely outside ``beyond`` is "beyond:NET" (a signal conductor, or a reference
    when the cut's window cuts it), every other copper a 0 V reference "other:NET"."""
    settings = ExtractorSettings() if settings is None else settings
    bottom, top = _surfaces(cut)
    shapes = {id(c): _etched(c, cut, settings, bottom, top) for c in cut.all_copper()}
    clipped = {id(c) for c in cut.clipped()}
    conductors = [Conductor(LINE, ROLE_SIGNAL, (shapes[id(cut.signal)],), cut.signal.net)]
    held: List[str] = []
    floating: List[str] = []
    notes: List[str] = []
    if beyond is not None:
        groups: Dict[str, List[CutCopper]] = {}
        by_net: Dict[Tuple[str, str], List[CutCopper]] = {}
        for c in cut.copper:
            by_net.setdefault((c.role, c.net), []).append(c)
        for (role, net), rects in by_net.items():
            name = net if net else "floating"
            for island in _islands(rects):          # an island is beyond only when all of it is
                mine = [rects[i] for i in island]
                far = role != ROLE_REFERENCE and all(c.u0_mm >= beyond[1] - GRID_MM or c.u1_mm <= beyond[0]
                                                     + GRID_MM for c in mine)
                groups.setdefault(f"{'beyond' if far else 'other'}:{name}", []).extend(mine)
        for name in sorted(groups):
            # copper beyond the window, inside the cut's: a signal conductor (the mesh refines at its
            # edges, its coupling is its matrix element); the rest 0 V references
            inside = name.startswith("beyond:") and not any(id(c) in clipped for c in groups[name])
            conductors.append(Conductor(name, ROLE_SIGNAL if inside else ROLE_REFERENCE,
                                        tuple(shapes[id(c)] for c in groups[name]),
                                        groups[name][0].net or None))
    else:
        for role in (ROLE_NEIGHBOUR, ROLE_REFERENCE):
            for net in sorted({c.net for c in cut.copper if c.role == role}):
                mine = [c for c in cut.copper if c.role == role and c.net == net]
                if role == ROLE_NEIGHBOUR and any(id(c) in clipped for c in mine):
                    name, r = f"held:{net}", ROLE_REFERENCE
                    held.append(name)
                else:
                    name, r = (f"neighbour:{net}", ROLE_SIGNAL) if role == ROLE_NEIGHBOUR else \
                        (f"reference:{net}", ROLE_REFERENCE)
                conductors.append(Conductor(name, r, tuple(shapes[id(c)] for c in mine), net))
        loose = [c for c in cut.copper if c.role == ROLE_FLOATING]
        for k, island in enumerate(_islands(loose), start=1):
            mine = [loose[i] for i in island]
            if any(id(c) in clipped for c in mine):
                name, r = f"held:floating {k}", ROLE_REFERENCE
                held.append(name)
            else:
                name, r = f"floating:{k}", ROLE_FLOATING
                floating.append(name)
            conductors.append(Conductor(name, r, tuple(shapes[id(c)] for c in mine), None))
    coats, coat_notes, warnings = _coats(cut, bottom, top)
    notes += coat_notes
    k = settings.etch_top_width_reduction_mm_per_mm
    if k == 0:
        notes.append("etch: rectangular copper (no etch model; the default)")
    else:
        notes.append(f"etch: trapezoids, W_top = W − {k:g}·T, half on each side not cut by the window, the "
                     f"narrow side at least {MIN_TOP_WIDTH_FRACTION:g} × the chord; the wide side on the "
                     f"dielectric for outer layers, inner layers {settings.etch_inner_base}"
                     + "".join(f", {lay} {b}" for lay, b in settings.etch_base_by_layer)
                     + "; along the cut (oblique outlines etched as if parallel); barrels not etched")
    if held:
        warnings.append(f"{', '.join(held)}: copper cut by the coupling window's edge, held at 0 V (a "
                        "reference) in the cut")
    if floating:
        notes.append(f"{len(floating)} floating copper island(s): charge-neutral conductors (spec A2)")
    lo, hi = cut.window_mm
    zs = [z for c in cut.all_copper() for z in (c.z0_mm, c.z1_mm)]
    zs += [z for b in cut.dielectrics for z in (b.z0_mm, b.z1_mm)]
    margin = 0.5 * (hi - lo)
    box = DomainBox(lo, hi, min(zs) - margin, max(zs) + margin)
    notes.append("box: the coupling window across; the copper and bands plus half the window's width up and "
                 "down (0 V walls)")
    return BuiltSection(CrossSection(tuple(conductors), cut.dielectrics, box, tuple(coats)), tuple(held),
                        tuple(floating), tuple(notes), tuple(warnings))


# ---- cache ----------------------------------------------------------------------------------------------


def default_cache_dir() -> Path:
    """``COPPERNICUS_CACHE_DIR`` when set, else the per-OS user cache dir (macOS ~/Library/Caches,
    Windows %LOCALAPPDATA%, else $XDG_CACHE_HOME or ~/.cache), then Coppernicus's folder; the SI
    extractions live in its ``si-xsection`` folder."""
    env = os.environ.get(CACHE_ENV)
    if env:
        return Path(env).expanduser()
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Caches" / "Coppernicus"
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local") / "Coppernicus" / "Cache"
    return Path(os.environ.get("XDG_CACHE_HOME") or home / ".cache") / "coppernicus"


class ExtractionCache:
    """Cut extractions by key, in memory and/or as JSON files under ``directory`` (None: the default
    cache dir, resolved now). ``stats``: memory hits, disk hits, misses, writes, write errors."""

    def __init__(self, directory: Union[str, Path, None] = None, *, memory: bool = True, disk: bool = True):
        self.directory = (Path(directory) if directory is not None else default_cache_dir()) / CACHE_SUBDIR
        self.memory, self.disk = memory, disk
        self._items: Dict[str, dict] = {}
        self.stats = {"memory_hits": 0, "disk_hits": 0, "misses": 0, "writes": 0, "write_errors": 0}

    def _path(self, key: str) -> Path:
        return self.directory / key[:2] / f"{key}.json"

    def get(self, key: str) -> Optional[dict]:
        if self.memory and key in self._items:
            self.stats["memory_hits"] += 1
            return self._items[key]
        if self.disk:
            try:
                with open(self._path(key), encoding="utf-8") as f:
                    doc = json.load(f)
                if doc.get("format") == CACHE_FORMAT and doc.get("key") == key and isinstance(doc.get("data"),
                                                                                              dict):
                    if self.memory:
                        self._items[key] = doc["data"]
                    self.stats["disk_hits"] += 1
                    return doc["data"]
            except (OSError, ValueError):
                pass
        self.stats["misses"] += 1
        return None

    def put(self, key: str, data: dict) -> Optional[str]:
        """Store ``data``; returns why the disk copy was not written, or None."""
        if self.memory:
            self._items[key] = data
        if not self.disk:
            return None
        path = self._path(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump({"format": CACHE_FORMAT, "key": key, "data": data}, f, allow_nan=True)
                os.replace(tmp, path)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        except OSError as e:
            self.stats["write_errors"] += 1
            return f"the extraction cache could not be written ({e})"
        self.stats["writes"] += 1
        return None

    def clear_memory(self) -> None:
        self._items.clear()


_DEFAULT_CACHES: Dict[Path, ExtractionCache] = {}


def default_cache() -> ExtractionCache:
    """The shared cache at :func:`default_cache_dir` (one per directory: an env change takes effect)."""
    d = default_cache_dir()
    if d not in _DEFAULT_CACHES:
        _DEFAULT_CACHES[d] = ExtractionCache(d)
    return _DEFAULT_CACHES[d]


def cache_key(cut: Cut, settings: Optional[ExtractorSettings] = None, kind: str = "extraction") -> str:
    """The cache key of ``cut``'s extraction (module docstring "Cache")."""
    settings = ExtractorSettings() if settings is None else settings
    payload = (kind, EXTRACTOR_VERSION, coppernicus.__version__, MESHER, mesher_session.version(MESHER),
               cut.key, settings.solve_key())
    return hashlib.sha256(repr(payload).encode()).hexdigest()


# ---- one cut --------------------------------------------------------------------------------------------


def _frozen(a) -> np.ndarray:
    a = np.array(a, dtype=float)
    a.setflags(write=False)
    return a


@dataclass(frozen=True, eq=False)
class CutExtraction:
    """One cut's extraction (:func:`extract_cut`). Matrices (SI per metre, conductors in ``names``
    order: the line "signal" first, then "neighbour:NET") extrapolated with Task 0.3b's error control.
    ``z_line_ohm`` / ``delay_s_per_m`` / ``eps_eff_line``: the line's self terms (module docstring),
    None when the line has no reference; ``z0_ohm``: the line alone (no neighbour); ``pair``: the line
    and one symmetric neighbour (even/odd modes); ``kb``: (name, Kb) of every other conductor (the
    neighbours and the held copper); ``estimate_pct``: Task 0.3b's estimate, a bound only when
    ``estimate_reliable`` (use :attr:`error_estimate_pct` / :attr:`error_text`); ``skin``: the line's
    skin-effect factor from the same vacuum solves (:class:`coppernicus.engine.si.loss.SkinFactor`, an
    additive field for the loss estimate, Task 2.8; None when the copper has no surface charge density,
    zero-thickness copper); ``from_cache``: this result came from the cache."""
    cut_key: str
    cache_key: str
    names: Tuple[str, ...]
    nets: Tuple[Optional[str], ...]
    c_f_per_m: np.ndarray
    c0_f_per_m: np.ndarray
    l_h_per_m: np.ndarray
    c_tand_f_per_m: np.ndarray
    z_line_ohm: Optional[float]
    delay_s_per_m: Optional[float]
    eps_eff_line: Optional[float]
    z0_ohm: Optional[float]
    pair: Optional[PairModes]
    kb: Tuple[Tuple[str, float], ...]
    held: Tuple[str, ...]
    floating: Tuple[str, ...]
    estimate_pct: float
    estimate_reliable: bool
    discretisation_error_pct: float
    truncation_error_pct: float
    target_error_pct: float
    within_target: bool
    no_reference: bool
    weak_reference: bool
    box_mm: Tuple[float, float, float, float]
    mesh_nodes: Tuple[int, ...]
    solve_s: float
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]
    skin: Optional[SkinFactor] = None
    from_cache: bool = False

    @property
    def error_estimate_pct(self) -> Optional[float]:
        """The estimate when reliable, else None (an unreliable estimate is not a bound)."""
        return self.estimate_pct if self.estimate_reliable else None

    @property
    def error_text(self) -> str:
        return _error_text(self.estimate_pct, self.estimate_reliable)

    @property
    def max_kb(self) -> Tuple[Optional[str], float]:
        return max(self.kb, key=lambda p: p[1]) if self.kb else (None, 0.0)

    def to_json(self) -> dict:
        d = {k: getattr(self, k) for k in self.__dataclass_fields__ if k != "from_cache"}
        for k in ("c_f_per_m", "c0_f_per_m", "l_h_per_m", "c_tand_f_per_m"):
            d[k] = d[k].tolist()
        d["pair"] = None if self.pair is None else {k: getattr(self.pair, k) for k in
                                                     self.pair.__dataclass_fields__}
        d["skin"] = None if self.skin is None else self.skin.to_json()
        return json.loads(json.dumps(d))

    @classmethod
    def from_json(cls, d: dict, *, line_net: Optional[str] = None,
                  from_cache: bool = True) -> "CutExtraction":
        d = dict(d)
        for k in ("c_f_per_m", "c0_f_per_m", "l_h_per_m", "c_tand_f_per_m"):
            d[k] = _frozen(d[k])
        for k in ("names", "held", "floating", "assumptions", "warnings", "mesh_nodes", "box_mm"):
            d[k] = tuple(d[k])
        d["nets"] = tuple(d["nets"])
        if line_net is not None:
            d["nets"] = (line_net,) + d["nets"][1:]
        d["kb"] = tuple((str(n), float(v)) for n, v in d["kb"])
        d["pair"] = None if d["pair"] is None else PairModes(**d["pair"])
        # no "skin" key: an older layout (KeyError: the callers solve again)
        d["skin"] = None if d["skin"] is None else SkinFactor.from_json(d["skin"])
        return cls(**d, from_cache=from_cache)


def _error_text(estimate: Optional[float], reliable: bool) -> str:
    if not reliable or estimate is None:
        return NO_RELIABLE_ESTIMATE
    return (f"{estimate:.2g} % estimated (validated ≥ {VALIDATED_ESTIMATE_FACTOR:g} × the true error on 9 "
            "LordOfTheOhms cuts, same-box discretisation; see the assumptions)")


def _line_terms(c: np.ndarray, c0: np.ndarray) -> Tuple[float, float, float]:
    ell = mu_0 * epsilon_0 * np.linalg.inv(c0)
    return math.sqrt(ell[0, 0] / c[0, 0]), math.sqrt(ell[0, 0] * c[0, 0]), c[0, 0] / c0[0, 0]


def _kb(c: np.ndarray, c0: np.ndarray, j: int) -> float:
    return 0.25 * (abs(c[0, j]) / c[0, 0] + abs(c0[0, j]) / c0[0, 0])


def extract_cut(cut: Cut, settings: Optional[ExtractorSettings] = None, *,
                cache: Optional[ExtractionCache] = None) -> CutExtraction:
    """The line constants of ``cut`` with error control (module docstring), from ``cache`` (None: the
    default cache) when stored. Raises as Task 0.3a's solve does (ValueError on ambiguous geometry,
    CrossSectionMeshError when the mesher fails, RuntimeError when a check fails)."""
    settings = ExtractorSettings() if settings is None else settings
    cache = default_cache() if cache is None else cache
    key = cache_key(cut, settings)
    stored = cache.get(key)
    if stored is not None:
        try:
            return CutExtraction.from_json(stored, line_net=cut.signal.net)
        except (KeyError, TypeError, ValueError):
            pass                                            # an entry of another layout: solve again
    return _solve_cut(cut, settings, cache, key)


def _solve_cut(cut: Cut, settings: ExtractorSettings, cache: ExtractionCache, key: str) -> CutExtraction:
    """:func:`extract_cut` past the cache lookup: solve, store."""
    t0 = time.perf_counter()
    built = cut_cross_section(cut, settings)
    ex = extract_section(built.section, settings.mesh, settings.control)
    finest = ex.levels[-1]
    c, c0 = np.asarray(ex.c_f_per_m), np.asarray(ex.c0_f_per_m)
    no_ref = LINE in ex.no_reference
    z_line = delay = eps_line = None
    if not no_ref:
        z_line, delay, eps_line = _line_terms(c, c0)
    kb = [(n, _kb(c, c0, j)) for j, n in enumerate(ex.names) if j > 0]
    refs = list(finest.reference_names)
    to_ref, to_ref0 = finest.c_to_reference_f_per_m, finest.c0_to_reference_f_per_m
    c_fin, c0_fin = finest.c_f_per_m[0, 0], finest.c0_f_per_m[0, 0]
    for name in built.held:
        j = refs.index(name)
        kb.append((name, 0.25 * (to_ref[0, j] / c_fin + to_ref0[0, j] / c0_fin)))
    warnings = list(built.warnings) + list(ex.warnings)
    try:
        skin = skin_factor(built.section, ex)
    except ValueError:                                      # zero-thickness copper: no surface density
        skin = None
    result = CutExtraction(
        cut_key=cut.key, cache_key=key, names=ex.names, nets=ex.nets,
        c_f_per_m=ex.c_f_per_m, c0_f_per_m=ex.c0_f_per_m, l_h_per_m=ex.l_h_per_m,
        c_tand_f_per_m=ex.c_tand_f_per_m, z_line_ohm=z_line, delay_s_per_m=delay, eps_eff_line=eps_line,
        z0_ohm=ex.z0_ohm, pair=ex.pair, kb=tuple(kb), held=built.held, floating=built.floating,
        estimate_pct=float(ex.error_estimate_pct), estimate_reliable=bool(ex.estimate_reliable),
        discretisation_error_pct=float(ex.discretisation_error_pct),
        truncation_error_pct=float(ex.truncation_error_pct), target_error_pct=float(ex.target_error_pct),
        within_target=bool(ex.within_target), no_reference=no_ref,
        weak_reference=bool(ex.domain.weak_reference),
        box_mm=(built.section.box.x0_mm, built.section.box.x1_mm, built.section.box.z0_mm,
                built.section.box.z1_mm),
        mesh_nodes=tuple(int(r.mesh.nodes) for r in ex.levels), solve_s=time.perf_counter() - t0,
        assumptions=ASSUMPTIONS + built.assumptions + tuple(ex.assumptions), warnings=tuple(warnings),
        skin=skin)
    problem = cache.put(key, result.to_json())
    if problem:
        result = replace(result, warnings=result.warnings + (problem,))
    return result


def probe_beyond(cut: Cut, window_mm: Tuple[float, float], settings: Optional[ExtractorSettings] = None, *,
                 cache: Optional[ExtractionCache] = None,
                 counts: Optional[Dict[str, int]] = None) -> Dict[str, float]:
    """Spec A9's probe: the near-end coupling into the line of each net's copper (and of floating
    copper) in ``cut`` lying entirely outside ``window_mm``, by one solve on the coarsest mesh level,
    every copper but the line at 0 V (module docstring). Empty when there is no such copper."""
    settings = ExtractorSettings() if settings is None else settings
    lo, hi = window_mm
    if not any(c.u0_mm >= hi - GRID_MM or c.u1_mm <= lo + GRID_MM for c in cut.copper
               if c.role in (ROLE_NEIGHBOUR, ROLE_FLOATING)):
        return {}
    cache = default_cache() if cache is None else cache
    key = cache_key(cut, settings, kind=f"probe {_f(lo)} {_f(hi)}")
    stored = cache.get(key)
    if stored is not None and isinstance(stored.get("kb"), dict):
        return {str(k): float(v) for k, v in stored["kb"].items()}
    if counts is not None:
        counts["probes"] = counts.get("probes", 0) + 1
    built = cut_cross_section(cut, settings, beyond=(lo, hi))
    sec = built.section
    r = solve(sec, resolved(sec, settings.mesh).refined(PROBE_REFINEMENT))
    c, c0 = r.c_f_per_m, r.c0_f_per_m
    out = {}
    for j, name in enumerate(r.names):
        if name.startswith("beyond:"):
            out[name.split(":", 1)[1]] = _kb(c, c0, j)
    for j, name in enumerate(r.reference_names):
        if name.startswith("beyond:"):                       # cut by the doubled window: held at 0 V
            out[name.split(":", 1)[1]] = 0.25 * (r.c_to_reference_f_per_m[0, j] / c[0, 0]
                                                 + r.c0_to_reference_f_per_m[0, j] / c0[0, 0])
    cache.put(key, {"kb": out})
    return out


# ---- a channel ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ExtractIssue:
    kind: str
    message: str
    segment: Optional[int] = None
    section: Optional[int] = None


@dataclass(frozen=True, eq=False)
class LineSegment:
    """A stretch of line with one set of constants: a section of Task 1.4 at its grown window, or a
    piece of it (window growth re-sections it; a non-uniform piece may be split). Positions along the
    path's track length (mm). ``extraction``: its middle cut's (None: not extracted, see the issues);
    ``variation_pct``: of a non-uniform piece (module docstring), None for a uniform one;
    ``window_mm``: the coupling window used (each side), ``default_window_mm`` where it started,
    ``window_reasons``: why it grew; ``next_neighbour`` / ``next_kb``: the copper beyond the window with
    the largest near-end coupling into the line (spec A9; None: none within twice the window);
    ``blocking``: why it is not within the target whatever the estimate."""
    index: int
    section: int
    start_mm: float
    end_mm: float
    layer: str
    layer_id: int
    width_mm: float
    uniform: bool
    depth: int
    window_mm: float
    default_window_mm: float
    window_reasons: Tuple[str, ...]
    cut_keys: Tuple[str, str, str]
    extraction: Optional[CutExtraction]
    variation_pct: Optional[float]
    next_neighbour: Optional[str]
    next_kb: Optional[float]
    blocking: Tuple[str, ...] = ()

    @property
    def length_mm(self) -> float:
        return self.end_mm - self.start_mm

    @property
    def estimate_pct(self) -> Optional[float]:
        if self.extraction is None:
            return None
        return self.extraction.estimate_pct + (self.variation_pct or 0.0)

    @property
    def estimate_reliable(self) -> bool:
        return self.extraction is not None and self.extraction.estimate_reliable

    @property
    def error_estimate_pct(self) -> Optional[float]:
        return self.estimate_pct if self.estimate_reliable else None

    @property
    def error_text(self) -> str:
        text = _error_text(self.estimate_pct, self.estimate_reliable)
        if self.variation_pct is not None and self.estimate_reliable:
            text += (f"; includes the {self.variation_pct:.2g} % variation along the segment (a bound when Z "
                     "and delay vary monotonically; outside that validation)")
        return text

    @property
    def within_target(self) -> bool:
        e = self.error_estimate_pct
        return (e is not None and not self.blocking
                and e <= self.extraction.target_error_pct)        # type: ignore[union-attr]


@dataclass(frozen=True, eq=False)
class ChannelExtraction:
    """The line constants of one path (:func:`extract_channel`): its segments in path order, the
    regions (Task 1.4's, for Task 1.6), every distinct cut's extraction by cut key, the issues (Task
    1.4's and the extractor's), the assumptions and warnings (data, global constraint 4), times and
    cache counts."""
    net: str
    sections: ChannelSections
    segments: Tuple[LineSegment, ...]
    regions: Tuple[Region, ...]
    cuts: Dict[str, CutExtraction]
    issues: Tuple[Union[SectionIssue, ExtractIssue], ...]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]
    timing_s: Dict[str, float]
    counts: Dict[str, int]
    settings: ExtractorSettings

    @property
    def within_target(self) -> bool:
        return all(s.within_target for s in self.segments)

    def summary(self) -> dict:
        """Plain data for a report: per segment its span, layer, window, Z, delay, error text, Kb."""
        out = []
        for s in self.segments:
            e = s.extraction
            out.append({
                "index": s.index, "start_mm": s.start_mm, "end_mm": s.end_mm, "layer": s.layer,
                "window_mm": s.window_mm, "window_reasons": list(s.window_reasons),
                "z_ohm": None if e is None else e.z_line_ohm,
                "delay_ps_per_mm": None if e is None or e.delay_s_per_m is None else e.delay_s_per_m * 1e9,
                "error": s.error_text, "within_target": s.within_target,
                "next_neighbour": s.next_neighbour, "next_kb": s.next_kb,
                "kb": {} if e is None else dict(e.kb), "blocking": list(s.blocking)})
        return {"net": self.net, "segments": out, "issues": [(i.kind, i.message) for i in self.issues],
                "within_target": self.within_target, "timing_s": dict(self.timing_s),
                "counts": dict(self.counts)}


@dataclass
class _Piece:
    start_mm: float
    end_mm: float
    uniform: bool
    cut_start: Cut
    cut: Cut
    cut_end: Cut
    depth: int = 0
    variation_pct: Optional[float] = None

    def samples(self) -> List[Tuple[float, Optional[float]]]:
        """(position, toward) of the cuts that describe it."""
        mid = 0.5 * (self.start_mm + self.end_mm)
        if self.uniform:
            return [(mid, None)]
        return [(self.start_mm, self.end_mm), (mid, None), (self.end_mm, self.start_mm)]


def _pieces(cutter: PathCutter, window: Optional[float], a: float, b: float) -> List[_Piece]:
    """The sections at ``window`` over [a, b] (path positions), cut at a and b."""
    out = []
    for t in cutter.sections(window).sections:
        lo, hi = max(a, t.start_mm), min(b, t.end_mm)
        if hi - lo <= EVENT_TOL_MM:
            continue
        if t.uniform:
            out.append(_Piece(lo, hi, True, t.cut, t.cut, t.cut))
            continue
        whole_lo, whole_hi = abs(lo - t.start_mm) <= EVENT_TOL_MM, abs(hi - t.end_mm) <= EVENT_TOL_MM
        cs = t.cut_start if whole_lo else cutter.cut(lo, window, toward_mm=hi)
        ce = t.cut_end if whole_hi else cutter.cut(hi, window, toward_mm=lo)
        cm = t.cut if (whole_lo and whole_hi) else cutter.cut(0.5 * (lo + hi), window)
        out.append(_Piece(lo, hi, False, cs, cm, ce))
    covered = math.fsum(p.end_mm - p.start_mm for p in out)
    if abs(covered - (b - a)) > 1e-6:
        raise RuntimeError(f"the sections at a {window} mm window cover {covered:.9g} mm of the "
                           f"{b - a:.9g} mm span {a:.9g}..{b:.9g} mm")
    return out


def _reaches_side_wall(cut: Cut) -> bool:
    lo, hi = cut.window_mm
    return any(c.role == ROLE_REFERENCE and (c.u0_mm <= lo + GRID_MM or c.u1_mm >= hi - GRID_MM)
               for c in cut.copper)


@dataclass
class _Window:
    window: float
    pieces: List[_Piece]
    reasons: List[str]
    left: List[str]                       # reasons still holding at the final window
    clipped: List[str]
    beyond_kb: Dict[str, float]           # at the final window
    reference_beyond: bool
    failed: Optional[str] = None


def _grow(cutter: PathCutter, s: Section, w0: float, settings: ExtractorSettings,
          cache: ExtractionCache, counts: Dict[str, int]) -> _Window:
    w, reasons = w0, []
    cap = settings.max_window_factor * w0 * (1 + 1e-12)
    while True:
        pieces = _pieces(cutter, w, s.start_mm, s.end_mm)
        w2 = WINDOW_GROWTH * w
        pieces2 = _pieces(cutter, w2, s.start_mm, s.end_mm)
        samples = sorted({p_ for p in pieces + pieces2 for p_ in p.samples()},
                         key=lambda x: (x[0], -1 if x[1] is None else x[1]))
        clipped, beyond, ref_beyond = set(), {}, False
        for pos, toward in samples:
            cut_w = cutter.cut(pos, w, toward_mm=toward)
            cut_2 = cutter.cut(pos, w2, toward_mm=toward)
            clipped |= {c.net or "floating copper" for c in cut_w.clipped()
                        if c.role in (ROLE_NEIGHBOUR, ROLE_FLOATING)}
            if not _reaches_side_wall(cut_w) and _reaches_side_wall(cut_2):
                ref_beyond = True
            if clipped:
                continue
            for net, kb in probe_beyond(cut_2, cut_w.window_mm, settings, cache=cache, counts=counts).items():
                beyond[net] = max(beyond.get(net, 0.0), kb)
        now = []
        if clipped:
            now.append(f"copper of {', '.join(sorted(clipped))} cut by the {w:g} mm window's edge")
        if ref_beyond:
            now.append(f"reference copper reaches a side wall of the {w2:g} mm window, none of the {w:g} mm "
                       "one")
        strong = {n: k for n, k in beyond.items() if k >= settings.kb_limit}
        if strong and not clipped:
            now.append("copper beyond the window couples into the line: "
                       + ", ".join(f"{n} Kb {k:.3g}" for n, k in sorted(strong.items()))
                       + f" ≥ {settings.kb_limit:g}")
        if not now or w2 > cap:
            return _Window(w, pieces, reasons, now, sorted(clipped), beyond, ref_beyond)
        reasons += [f"{r}: grown to {w2:g} mm" for r in now]
        w = w2


def _variation(ends: Sequence[CutExtraction], mid: CutExtraction) -> Optional[float]:
    if any(e.z_line_ohm is None for e in (*ends, mid)):
        return None
    out = 0.0
    for e in ends:
        out = max(out, abs(e.z_line_ohm / mid.z_line_ohm - 1.0),                      # type: ignore[operator]
                  abs(e.delay_s_per_m / mid.delay_s_per_m - 1.0))                    # type: ignore[operator]
    return 100.0 * out


def _extract_worker(cut: Cut, settings: ExtractorSettings) -> dict:
    """A pool worker's extraction (no cache: the caller stores it)."""
    return extract_cut(cut, settings, cache=ExtractionCache(memory=False, disk=False)).to_json()


class _Batch:
    """Every distinct cut of a channel extracted once, through the cache; uncached cuts in a process pool
    when ``workers`` > 1 (declared in the assumptions)."""

    def __init__(self, settings: ExtractorSettings, cache: ExtractionCache, workers: int):
        self.settings, self.cache, self.workers = settings, cache, workers
        self.done: Dict[str, CutExtraction] = {}
        self.failed: Dict[str, str] = {}
        self.solves = 0

    def get(self, cut: Cut) -> Optional[CutExtraction]:
        return self.done.get(cut.key)

    def run(self, cuts: Sequence[Cut]) -> None:
        todo: Dict[str, Cut] = {}
        for cut in cuts:
            if cut.key in self.done or cut.key in self.failed or cut.key in todo:
                continue
            todo[cut.key] = cut
        if not todo:
            return
        pending: List[Cut] = []
        for cut in todo.values():
            stored = self.cache.get(cache_key(cut, self.settings))
            if stored is not None:
                try:
                    self.done[cut.key] = CutExtraction.from_json(stored, line_net=cut.signal.net)
                    continue
                except (KeyError, TypeError, ValueError):
                    pass
            pending.append(cut)
        if self.workers > 1 and len(pending) > 1:
            import multiprocessing
            from concurrent.futures import ProcessPoolExecutor

            ctx = multiprocessing.get_context("spawn")
            with ProcessPoolExecutor(max_workers=min(self.workers, len(pending)), mp_context=ctx) as pool:
                futures = {cut.key: pool.submit(_extract_worker, cut, self.settings) for cut in pending}
                for cut in pending:
                    try:
                        data = futures[cut.key].result()
                    except (ValueError, RuntimeError) as err:
                        self.failed[cut.key] = str(err)
                        continue
                    e = CutExtraction.from_json(data, line_net=cut.signal.net, from_cache=False)
                    problem = self.cache.put(e.cache_key, data)
                    if problem:
                        e = replace(e, warnings=e.warnings + (problem,))
                    self.done[cut.key] = e
                    self.solves += 1
            return
        for cut in pending:
            try:
                e = _solve_cut(cut, self.settings, self.cache, cache_key(cut, self.settings))
            except (ValueError, RuntimeError) as err:
                self.failed[cut.key] = str(err)
                continue
            self.done[cut.key] = e
            self.solves += 1


def extract_channel(board: Union[Board, BoardSnapshot], graph: NetGraph, path: NetPath,
                    reference_nets: ReferenceNets, stackup: SiStackup, *, window_mm: Optional[float] = None,
                    settings: Optional[ExtractorSettings] = None, cache: Optional[ExtractionCache] = None,
                    workers: int = 1) -> ChannelExtraction:
    """The line constants of ``path`` (its sections by Task 1.4, inputs as :func:`channel_sections`):
    per section the coupling window grown per spec A9, non-uniform pieces split to the error target,
    every distinct cut extracted once with error control, through ``cache`` (None: the default cache);
    ``workers`` > 1 extracts the uncached cuts in that many processes (the results are the same). See
    the module docstring for every rule."""
    t0 = time.perf_counter()
    settings = ExtractorSettings() if settings is None else settings
    if not (isinstance(workers, int) and workers >= 1):
        raise ValueError(f"workers must be an int >= 1, not {workers!r}")
    cache = default_cache() if cache is None else cache
    before = dict(cache.stats)
    cutter = PathCutter(board, graph, path, reference_nets, stackup)
    base = cutter.sections(window_mm)
    t_sections = time.perf_counter()
    counts = {"probes": 0}
    target = settings.control.target_error_pct
    limit = settings.variation_share * target
    issues: List[Union[SectionIssue, ExtractIssue]] = []
    # Task 1.4's "window_edge" and "floating" issues say its cut is not yet solver input: here the
    # window grows (what is left is a window_cap issue) and floating copper is charge-neutral
    resolved_kinds = {"window_edge", "floating"}
    issues += [i for i in base.issues if i.kind not in resolved_kinds]

    # A: the window of each section (spec A9), its pieces there
    grown: List[Tuple[Section, float, _Window, List[str]]] = []
    for s in base.sections:
        w0 = window_mm if window_mm is not None else cutter.layer_window_mm(s.layer_id)
        blocking = []
        try:
            g = _grow(cutter, s, w0, settings, cache, counts)
        except (ValueError, RuntimeError) as err:            # e.g. a probe the solver refuses
            g = _Window(w0, [_Piece(s.start_mm, s.end_mm, s.uniform, s.cut_start, s.cut, s.cut_end)], [], [],
                        [], {}, False, str(err))
            issues.append(ExtractIssue(WINDOW_FAILED, f"section {s.index}: the coupling window could not be "
                                       f"checked ({err}); extracted at {w0:g} mm, spec A9 not confirmed",
                                       section=s.index))
            blocking.append("coupling window not checked")
        for r in g.left:
            beyond = r.startswith("copper beyond")
            issues.append(ExtractIssue(COUPLING_BEYOND_WINDOW if beyond else WINDOW_CAP,
                                       f"section {s.index} at the maximum window {g.window:g} mm "
                                       f"({settings.max_window_factor:g} × {w0:g} mm): {r}", section=s.index))
            if beyond:
                blocking.append(r)
        grown.append((s, w0, g, blocking))
    t_grow = time.perf_counter()

    # B: every cut of every piece; C: split non-uniform pieces while they vary too much
    batch = _Batch(settings, cache, workers)
    batch.run([c for _, _, g, _ in grown for p in g.pieces for c in (p.cut_start, p.cut, p.cut_end)])
    final: List[List[_Piece]] = [list(g.pieces) for _, _, g, _ in grown]
    limited: Dict[int, List[_Piece]] = {}
    while True:
        new_cuts, changed = [], False
        for k, ((s, _, g, _), pieces) in enumerate(zip(grown, final)):
            out = []
            for p in pieces:
                if p.uniform or p.variation_pct is not None:
                    out.append(p)
                    continue
                ends, mid = [batch.get(p.cut_start), batch.get(p.cut_end)], batch.get(p.cut)
                if mid is None or any(e is None for e in ends):
                    out.append(p)
                    continue
                v = _variation(ends, mid)                    # type: ignore[arg-type]
                half = 0.5 * (p.end_mm - p.start_mm)
                if v is None or v <= limit:
                    p.variation_pct = v
                    out.append(p)
                elif p.depth >= settings.max_subdivision_depth or half < settings.min_segment_mm:
                    p.variation_pct = v
                    limited.setdefault(s.index, []).append(p)
                    out.append(p)
                else:
                    m = p.start_mm + half
                    q1 = cutter.cut(p.start_mm + 0.5 * half, g.window)
                    q3 = cutter.cut(m + 0.5 * half, g.window)
                    a = _Piece(p.start_mm, m, False, p.cut_start, q1, p.cut, p.depth + 1)
                    b = _Piece(m, p.end_mm, False, p.cut, q3, p.cut_end, p.depth + 1)
                    out += [a, b]
                    new_cuts += [a.cut, b.cut]
                    changed = True
            final[k] = out
        if not changed:
            break
        batch.run(new_cuts)
    for sec_index, pieces in sorted(limited.items()):
        worst = max(p.variation_pct for p in pieces)        # type: ignore[type-var]
        issues.append(ExtractIssue(SUBDIVISION_LIMIT, f"section {sec_index}: the line varies by up to "
                                   f"{worst:.3g} % along {len(pieces)} piece(s) of {_spans(pieces)} at the "
                                   f"subdivision limit ({settings.max_subdivision_depth} halvings, pieces of "
                                   f"{settings.min_segment_mm:g} mm), above {limit:g} %: added to their "
                                   "estimates", section=sec_index))

    # D: the segments
    segments: List[LineSegment] = []
    for (s, w0, g, blocking), pieces in zip(grown, final):
        nxt = max(g.beyond_kb.items(), key=lambda kv: kv[1]) if g.beyond_kb else (None, None)
        for p in pieces:
            e = batch.get(p.cut)
            block = list(blocking)
            n = len(segments)
            where = f"segment {n} ({p.start_mm:.6g}..{p.end_mm:.6g} mm)"
            if e is None:
                msg = batch.failed.get(p.cut.key, "not extracted")
                issues.append(ExtractIssue(NOT_EXTRACTED, f"{where}: {msg}", segment=n, section=s.index))
                block.append(f"not extracted: {msg}")
            else:
                block += [f"{h} held at 0 V couples Kb {kb:.3g} ≥ {settings.kb_limit:g}" for h, kb in e.kb
                          if h in e.held and kb >= settings.kb_limit]
                if e.no_reference:
                    block.append("no reference")
                    issues.append(ExtractIssue(NO_REFERENCE, f"{where}: the line has no reference in its "
                                               "cut: no Z", segment=n, section=s.index))
                elif e.weak_reference:
                    issues.append(ExtractIssue(WEAK_REFERENCE, f"{where}: weak reference (the box changes "
                                               "decay slowly: the impedance depends on copper outside the "
                                               "window): no reliable estimate", segment=n, section=s.index))
            segments.append(LineSegment(
                index=n, section=s.index, start_mm=p.start_mm, end_mm=p.end_mm, layer=s.layer,
                layer_id=s.layer_id, width_mm=s.width_mm, uniform=p.uniform, depth=p.depth,
                window_mm=g.window, default_window_mm=w0, window_reasons=tuple(g.reasons),
                cut_keys=(p.cut_start.key, p.cut.key, p.cut_end.key), extraction=e,
                variation_pct=p.variation_pct, next_neighbour=nxt[0], next_kb=nxt[1],
                blocking=tuple(dict.fromkeys(block))))
    t_end = time.perf_counter()
    after = cache.stats
    counts.update({k: after[k] - before.get(k, 0) for k in after})
    counts["solves"] = batch.solves
    counts["distinct_cuts"] = len(batch.done) + len(batch.failed)
    extracted = batch.done
    warnings = list(dict.fromkeys(list(base.warnings) + [w for e in extracted.values() for w in e.warnings]))
    assumptions = list(dict.fromkeys(list(base.assumptions) + list(ASSUMPTIONS)
                                     + [a for e in extracted.values() for a in e.assumptions]))
    assumptions.append(f"settings: coupling limit {settings.kb_limit:g}, window up to "
                       f"{settings.max_window_factor:g} × its default, subdivision up to "
                       f"{settings.max_subdivision_depth} halvings and {settings.min_segment_mm:g} mm "
                       f"pieces, variation share {settings.variation_share:g} of the {target:g} % target")
    if workers > 1:
        assumptions.append(f"parallel: uncached cuts extracted in up to {workers} processes (same results)")
    return ChannelExtraction(
        net=base.net, sections=base, segments=tuple(segments), regions=base.regions, cuts=dict(extracted),
        issues=tuple(issues), assumptions=tuple(assumptions), warnings=tuple(warnings),
        timing_s={"sections_s": t_sections - t0, "window_s": t_grow - t_sections, "extract_s": t_end - t_grow,
                  "total_s": t_end - t0},
        counts=counts, settings=settings)


def _spans(pieces: Sequence[_Piece]) -> str:
    return ", ".join(f"{p.start_mm:.6g}..{p.end_mm:.6g} mm" for p in pieces)
