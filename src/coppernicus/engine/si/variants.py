"""Material sensitivity (spec D6, SI Task 4.1) and stackup variants (spec D9 stackup kind, SI Task 4.2).

Material ranges (:func:`material_ranges`, D6). A value the board does not give is a cited default
(:data:`coppernicus.engine.si.stackup.DEFAULTS`, source "default"), each with a typical range. Its effect
is estimated, not guessed: each cited default that a section's cut carries is varied ALONE to the low and
to the high end of its range, everything else fixed (the nominal segments of the channel's extraction,
their coupling windows and their cuts: the same geometry, hence the same mesh; the other materials at
their values), and the cut is extracted again (Task 1.5's extractor, through the cache). A default that
several dielectric bands (or both solder masks) carry is ONE assumption ("FR-4 εr unknown over its
range"), so it is varied in all of them together, one range per cited default (Step D review V, ruling
I3): varied band by band, each line would show only that band's share. Per section the line's Z0 =
√(L00/C00) and delay at the value and at both ends; per channel "assumed X = v (default): Z0 −a/+b % over
lo-hi", a and b the largest fall and rise over the sections (computed from the extremes, whatever the
direction), and the delay range, the largest fall and rise of a leg's line delay (the sum of its
sections' delays; the pads', vias' and branches' regions are not lines). Not a worst case: several
defaults varied together can add.

- εr of a dielectric (sublayer) and of a solder mask: Z0 and delay, as above. A mask without thickness
  is not modelled by the extractor (air over that surface), so its εr has no range (Task 1.1's stackup
  warns about it).
- Loss tangent: the potentials, hence C, C0, L, Z0 and the delay, do not depend on tanδ (the extraction
  says so to round-off; the range shows Z0 −0/+0 %); only C_tand moves, which feeds only Task 2.8's
  dielectric-loss estimate: α_d = ω_k·C_tand,00·Z0/2 (``loss.loss_estimate``). The range is the change
  of the channel's Σ α_d·l, whose ratio does not depend on the knee f_k (α_d ∝ C_tand,00·Z0 at one
  f_k); with an edge time ``t_r_s`` each section's α_d at f_k is given too.
- Copper resistivity ρ20 and its temperature coefficient α: R_dc and conductor loss move (ruling I2);
  Z0 and the delay do not, so no extraction. R_dc = ρ(T)/A, ρ(T) = ρ20 (1 + α (T − 20 degC)) (spec A2),
  per section at the value and at both ends; and, with an edge time ``t_r_s``, Task 2.8's conductor-loss
  estimate α_c = (R' − R_dc)/(2 Z0) at f_k (``loss.loss_estimate`` with the section's own extraction and
  skin factor S reused: R' = R_s·S, R_s = √(ω_k μ0 ρ(T)/2), so R' ∝ √ρ when skin-limited); the range is
  the change of the channel's Σ α_c·l. Without an edge time, or where R' is not estimated, the conductor
  loss is not ranged (None, never 0; the text says why). At 20 degC α moves nothing.

Stackup variants (:func:`stackup_variant`, :func:`variant_board`, :func:`extract_variants`, D9). A
:class:`StackupVariant` is a named set of changes: the project's material overrides
(:class:`~coppernicus.engine.si.stackup.MaterialOverrides`: dielectric εr and tanδ, mask εr, copper ρ
and α), dielectric thicknesses (by the two copper layers a dielectric lies between, upper first) and
copper thicknesses (by layer name), and the etch of the tracks (k of W_top = W − k·T: the extractor's
setting for that variant, :class:`~coppernicus.engine.si.extract.ExtractorSettings`; it changes every
cut's cross-section and its solve key, not the board). Materials and dielectric thicknesses change the SI
stackup
(:func:`stackup_variant`: values marked source "project" with the variant's name as citation; a
dielectric of several sublayers keeps their proportions). Thicknesses also change the GEOMETRY: a cut's
z comes from the board's copper positions, so a thickness changed only in the SI stackup would be
scaled back to the board's (Task 1.4 says so in a warning) and move nothing. :func:`variant_board`
re-stacks the board model with KiPI's public ``restack`` (as ``Board.with_copper_thickness`` does): every
z, hence every cut, follows. :func:`apply_variant` gives both, and :func:`extract_variants` extracts a
channel's legs per variant: the default coupling windows follow the new dielectric heights (30 × h,
Task 1.3), and for a thickness variant the net graphs are rebuilt on the variant board (a barrel's
length is the distance of its copper mid-planes) and each leg's path re-expressed on them, edge by edge.
The board file is never written. The variant's board is handed on as an engine
:class:`~coppernicus.engine.board.Board` with no path (:func:`apply_variant`,
:attr:`VariantExtraction.board`: no kipi type leaves the engine, GC8), so ``board_si_stackup`` never reads
the nominal file for it; the variant's SI stackup is :func:`stackup_variant`'s, never the file's.

Cache (spec A3, "per-variant caches"). A cut's cache key holds its quantized geometry and its materials
(Task 1.4's cut key) with the extractor's settings and versions (Task 1.5), so every variant and every
range end has its own keys wherever it changes something, and identical cuts are shared across
variants: the key is the content, never a variant's name. Hits and misses are reported per variant
(:attr:`VariantExtraction.counts`) and per range end (:attr:`MaterialRange.counts`), always with the same
keys (:func:`count_keys`): ``solves`` (solver runs), ``cut_hits`` (distinct cuts read from the cache that
no leg of this run solved: reuse across runs, never one leg reading another's fresh solve),
``distinct_cuts`` (a cut shared by several legs counted once), ``probes`` / ``probes_parallel`` (A9), and
the cache's own counters over the run (every look-up, leg reuse and A9 probes included, in
``memory_hits``, ``disk_hits`` and ``misses``). A second run of the same variants solves nothing: its cut
hits are its distinct cuts.

The 2h level (section merging, the default; :data:`RANGE_LEVEL_ASSUMPTION`): each range end is solved on
the extraction's own 2h mesh and taken as its ratio to the nominal cut's 2h solve, applied to the nominal
extraction; the nominal cuts' 2h solves are counted apart (``counts["nominal"]``), a nominal cut not solved
at 2h leaves its section unranged (said as such), and every default's 2h solves share one pool, which asks
``cancelled()``. :func:`range_solves` counts, from cache keys only, what that costs (an estimate's).

Variants (:func:`prepare_variant`, :func:`extract_variants`): a variant applied to the board and the SI
stackup, with its extractor settings and the channel's legs on its board, then extracted;
:func:`extraction_counts` gives one run's counts. The sweep (``service.si_sweep``) prepares its variant
runs through :func:`prepare_variant` too (Step E review W I3).
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Dict, List, Mapping, Optional, Sequence, Tuple, Union

from kipi.core.model.board import BoardSnapshot, CopperLayer
from kipi.core.model.stackup import restack, stack_order

from coppernicus.engine.board import Board, EngineError
from coppernicus.engine.si import extract as _extract
from coppernicus.engine.si.extract import (
    DEFAULT_WAVEFORM_ERROR_PCT_OF_SWING,
    ChannelExtraction,
    CutExtraction,
    ExtractionCache,
    ExtractorSettings,
    LineSegment,
    cut_cross_section,
    default_cache,
    extract_channel,
    extract_cuts,
)
from coppernicus.engine.si.loss import loss_estimate, r_dc_ohm_per_m
from coppernicus.engine.si.sections import Cut, ReferenceNets
from coppernicus.engine.si.stackup import Dielectric, Material, MaterialOverrides, SiStackup, apply_overrides
from coppernicus.engine.si.topology import BARREL_KINDS, TRACK_KINDS, NetGraph, Step, net_graph
from coppernicus.engine.si.topology import Path as NetPath

DEFAULT = "default"
#: What a range moves (:attr:`MaterialRange.affects`).
Z0_DELAY, LOSS, R_DC = "z0_delay", "loss", "r_dc"
#: Below this (%) a change prints as 0 in a range's text: round-off (1e-8 relative), not a dependence.
TEXT_ZERO_PCT = 1e-6

ASSUMPTIONS = (
    "material ranges (spec D6): each cited default (a value with source 'default') that a section's cut "
    "carries is varied alone to the low and to the high end of its typical range, in every dielectric band "
    "or solder mask that carries it together (one assumption, one range), everything else fixed (the "
    "nominal segments, their coupling windows and cuts, hence the same mesh; the other materials at their "
    "values) and the cut extracted again; −a/+b is the largest fall and rise of Z0 over the sections, the "
    "delay's of a leg's line delay over the legs; not a worst case (several defaults varied together can "
    "add)",
    "the typical ranges are engineering judgement around the cited data: UNVERIFIED (D17)",
    "loss tangent: C, L, Z0 and the delay do not depend on it; its range is the change of the channel's "
    "Σ α_d·l, α_d = ω_k C_tand Z0 / 2 (Task 2.8; the ratio does not depend on f_k), with α_d at f_k when an "
    "edge time is given",
    "copper resistivity and temperature coefficient: R_dc and conductor loss move, Z0 and the delay do not "
    "(not re-extracted): R_dc = ρ(T)/A, ρ(T) = ρ20 (1 + α (T − 20 degC)), and with an edge time Task 2.8's "
    "conductor-loss estimate α_c = (R' − R_dc)/(2 Z0) at f_k, R' = R_s·S, R_s = √(ω_k μ0 ρ(T)/2) ∝ √ρ (the "
    "section's own extraction and skin factor S reused); its range is the change of the channel's Σ α_c·l",
    "a solder mask without thickness is not modelled by the extractor, so its εr has no range",
)
#: Task sectmerge: the level of a range's ends (and its added assumption). Each end's change is the ratio
#: of the varied cut's line constants to the nominal cut's on the 2h mesh (the full extraction's own 2h
#: level, no extrapolation; ``extract.coarse_lines``), applied to the nominal full extraction: a range is a
#: ratio, and its discretisation error largely cancels between the two cuts of one mesh. Measured on the
#: synthetic boards (the masked strip of test_si_variants.py, microstrip, stripline, neighbour): the ends
#: differ from the full level's by at most 0.0007 % of the nominal Z0 and delay, on ranges up to 6.7 %;
#: α_d's by under 1e-5 % (test_si_sectmerge.py gates 0.005 %).
RANGE_LEVEL_ASSUMPTION = (
    "material ranges at the 2h level (Task sectmerge): each end's Z0, delay and C_tand change is the ratio "
    "of the varied cut to the nominal cut on the extraction's own 2h mesh (no extrapolation), applied to "
    "the nominal extraction; one solve per distinct cut and end, plus the nominal cut's")
#: The quick level's ranges (owner ruling 2026-12-07): the same ratios on the 4h mesh
#: (:data:`RANGE_4H_TOLERANCE_PCT`). How far the quick level's range ends (4h) may lie from the 2h level's, in
#: % of the nominal Z0 and delay (α_d: of the nominal's): declared at 0.05 %. Measured on 8 synthetic boards
#: (the masked strip of test_si_variants.py; the microstrip, stripline, neighbour, arcs, layer change, width
#: step and dense boards with their dielectrics' εr and loss tangent marked cited defaults and a 20 µm top
#: mask), 1 968 range ends on ranges up to 8.8 %: the 4h ends lay within 0.018 % of the 2h ends (α_d:
#: identical to 1e-5 %). test_si_sectmerge.py gates two of them.
RANGE_4H_TOLERANCE_PCT = 0.05
RANGE_LEVEL_ASSUMPTION_QUICK = (
    "material ranges at the 4h level (the quick level): each end's Z0, delay and C_tand change is the ratio "
    "of the varied cut to the nominal cut on the extraction's own 4h mesh (no extrapolation), applied to the "
    "nominal quick extraction; on the synthetic boards the ends agreed with the 2h level's within "
    "RANGE_4H_TOLERANCE_PCT of the nominal Z0 and delay")


def range_level(settings: ExtractorSettings) -> str:
    """The coarse level of the ranges' ends: "4h" on the quick level, "2h" otherwise."""
    return "4h" if settings.quick or settings.target_pct is not None else "2h"


def range_level_assumption(settings: ExtractorSettings) -> str:
    """The assumption of the ranges' level (:func:`range_level`)."""
    return (RANGE_LEVEL_ASSUMPTION_QUICK if settings.quick or settings.target_pct is not None
            else RANGE_LEVEL_ASSUMPTION)


# ====================================================================== stackup variants (Task 4.2)


@dataclass(frozen=True)
class StackupVariant:
    """A named stackup variant (module docstring): ``materials``, the project's overrides (the same as
    ``si.materials``); ``dielectric_thickness_mm``: ((upper copper, lower copper), mm) pairs, the
    dielectric's new total thickness (its sublayers keep their proportions); ``copper_thickness_mm``:
    (copper layer name, mm) pairs. A mapping is accepted for either thickness and kept as pairs.
    ``etch_top_width_reduction_mm_per_mm``: the variant's etch, k of W_top = W − k·T (the extractor's
    setting, :class:`~coppernicus.engine.si.extract.ExtractorSettings`; it replaces the run's own for this
    variant), None: the run's own. No change at all is the nominal case. Checked when applied
    (:func:`stackup_variant`, :func:`variant_board`, :func:`variant_settings`), not here."""
    name: str
    materials: MaterialOverrides = field(default_factory=MaterialOverrides)
    dielectric_thickness_mm: Tuple[Tuple[Tuple[str, str], float], ...] = ()
    copper_thickness_mm: Tuple[Tuple[str, float], ...] = ()
    etch_top_width_reduction_mm_per_mm: Optional[float] = None

    def __post_init__(self):
        for name in ("dielectric_thickness_mm", "copper_thickness_mm"):
            raw = getattr(self, name)
            pairs = raw.items() if isinstance(raw, Mapping) else raw
            object.__setattr__(self, name, tuple(
                ((tuple(k) if name == "dielectric_thickness_mm" else k), v) for k, v in pairs))

    @property
    def geometry(self) -> bool:
        """The variant changes a thickness: the board is re-stacked and its cuts move."""
        return bool(self.dielectric_thickness_mm or self.copper_thickness_mm)

    @property
    def citation(self) -> str:
        return f"stackup variant {self.name!r}"


def _thickness(mm, what: str) -> float:
    if not (isinstance(mm, (int, float)) and not isinstance(mm, bool) and math.isfinite(mm) and mm > 0):
        raise EngineError(f"{what}: {mm!r} must be a positive thickness in mm")
    return float(mm)


def _have(pairs: Sequence[Tuple[str, str]]) -> str:
    return ", ".join(f"{a}..{b}" for a, b in pairs) or "none"


def stackup_variant(stackup: SiStackup, variant: StackupVariant) -> SiStackup:
    """``stackup`` with ``variant``'s materials (``apply_overrides``, source "project", the variant named
    as citation; a value outside its typical range is a warning) and dielectric thicknesses (the new
    total; the sublayers scaled in proportion, a single one set to it). Copper thickness is not part of
    the SI stackup: it is the board's (:func:`variant_board`). Raises :class:`EngineError` for a dielectric
    or a mask the stackup does not have, a value not positive, or a dielectric with no thickness to scale."""
    out = apply_overrides(stackup, variant.materials, citation=variant.citation)
    if not variant.dielectric_thickness_mm:
        return out
    dielectrics: List[Dielectric] = list(out.dielectrics)
    for between, mm in variant.dielectric_thickness_mm:
        what = f"{variant.citation}: the thickness of the dielectric between {between[0]} and {between[1]}"
        mm = _thickness(mm, what)
        idx = [i for i, d in enumerate(dielectrics) if d.between == tuple(between)]
        if not idx:
            raise EngineError(f"{variant.citation} names the dielectric between {between[0]} and "
                              f"{between[1]}, which the board does not have (it has: "
                              f"{_have([d.between for d in dielectrics])})")
        subs = [s for i in idx for s in dielectrics[i].sublayers]
        total = math.fsum(s.thickness_mm for s in subs)
        if not total > 0:
            raise EngineError(f"{what}: the board gives that dielectric no thickness to scale")
        k = mm / total
        for i in idx:
            d = dielectrics[i]
            dielectrics[i] = replace(d, sublayers=tuple(
                replace(s, thickness_mm=mm if len(subs) == 1 else s.thickness_mm * k) for s in d.sublayers))
    return replace(out, dielectrics=tuple(dielectrics))


def variant_board(board: Union[Board, BoardSnapshot], variant: StackupVariant) -> BoardSnapshot:
    """The board model with ``variant``'s thicknesses: the copper layers named, and each dielectric named
    (KiPI's dielectric layers between those two copper layers, scaled in proportion to the new total),
    re-stacked from the bottom by KiPI's ``restack`` so every z follows (the coatings move nothing). The
    board itself (and its file) is unchanged; a variant with no thickness gives the board's own model.
    Raises :class:`EngineError` for a layer or a dielectric the board does not have, a thickness not
    positive, or a stackup KiPI made up (the file gives none: nothing to vary)."""
    snap = board.snapshot if isinstance(board, Board) else board
    if not variant.geometry:
        return snap
    st = snap.stackup
    if not st.from_board:
        raise EngineError(f"{variant.citation}: the board file gives no stackup (KiPI made one up): no "
                          "thickness to vary")
    names = {c.id: c.name for c in st.copper}
    copper: Dict[str, float] = {}
    for layer, mm in variant.copper_thickness_mm:
        if layer not in names.values():
            raise EngineError(f"{variant.citation} names copper layer {layer}, which the board does not "
                              f"have (copper layers: {', '.join(c.name for c in st.copper)})")
        copper[layer] = _thickness(mm, f"{variant.citation}: the thickness of {layer}")
    pairs = [(names.get(d.above_layer), names.get(d.below_layer)) for d in st.dielectrics]
    scale: Dict[Tuple[str, str], Tuple[float, float, int]] = {}
    for between, mm in variant.dielectric_thickness_mm:
        what = f"{variant.citation}: the thickness of the dielectric between {between[0]} and {between[1]}"
        mm = _thickness(mm, what)
        mine = [d for d, p in zip(st.dielectrics, pairs) if p == tuple(between)]
        if not mine:
            raise EngineError(f"{variant.citation} names the dielectric between {between[0]} and "
                              f"{between[1]}, which the board does not have (it has: "
                              f"{_have([p for p in pairs if None not in p])})")
        total = math.fsum(d.thickness_mm for d in mine)
        if not total > 0:
            raise EngineError(f"{what}: the board gives that dielectric no thickness to scale")
        scale[tuple(between)] = (mm, total, len(mine))
    new_mm: List[float] = []
    for e in stack_order(st):
        if isinstance(e, CopperLayer):
            new_mm.append(copper.get(e.name, e.thickness_mm))
            continue
        hit = scale.get((names.get(e.above_layer), names.get(e.below_layer)))
        if hit is None:
            new_mm.append(e.thickness_mm)
        else:
            mm, total, n = hit
            new_mm.append(mm if n == 1 else e.thickness_mm * (mm / total))
    return replace(snap, stackup=restack(st, new_mm, edited=True))


def _engine_board(board: Union[Board, BoardSnapshot], snap: BoardSnapshot) -> Board:
    """``snap`` (a variant's board model) as an engine Board with no path (GC8: no kipi type leaves the
    engine; no path, so the nominal file is never read for it), the nominal board's warnings and file
    thicknesses kept."""
    if isinstance(board, Board):
        return Board(snap, None, board.warnings, file_thickness_mm=board.file_thickness_mm)
    return Board(snap, None)


def apply_variant(board: Union[Board, BoardSnapshot], stackup: SiStackup,
                  variant: StackupVariant) -> Tuple[Board, SiStackup]:
    """The variant's board and SI stackup together (:func:`variant_board`, :func:`stackup_variant`), so that
    half a variant is never applied: pass both to the extraction, the discontinuities and the builder (with
    :func:`variant_settings`). The board is an engine :class:`~coppernicus.engine.board.Board` with no path
    (module docstring), for a variant that changes no thickness too."""
    return _engine_board(board, variant_board(board, variant)), stackup_variant(stackup, variant)


def variant_settings(settings: Optional[ExtractorSettings], variant: StackupVariant) -> ExtractorSettings:
    """The extractor settings of ``variant``: ``settings`` (None: the defaults) with the variant's etch when
    it gives one. Raises ValueError for an etch the settings refuse (negative or not finite)."""
    settings = ExtractorSettings() if settings is None else settings
    k = variant.etch_top_width_reduction_mm_per_mm
    return settings if k is None else replace(settings, etch_top_width_reduction_mm_per_mm=float(k))


def variant_path(path: NetPath, graph: NetGraph) -> NetPath:
    """``path`` (a path of the nominal board's graph) re-expressed on ``graph``, the same net's graph rebuilt
    on a variant board: the same edges by id, whose track pieces must be equal and whose barrels may differ
    only in length (a thickness variant moves the copper mid-planes); the barrel length re-summed. Raises
    :class:`EngineError` when the graphs differ otherwise."""
    steps: List[Step] = []
    for st in path.steps:
        e = st.edge
        n = graph.edges[e.id] if 0 <= e.id < len(graph.edges) else None
        same = n is not None and (n == e if e.kind in TRACK_KINDS else replace(n, length_mm=e.length_mm) == e)
        if not same:
            raise EngineError(f"net {graph.net}: the variant board's graph differs from the nominal one at "
                              f"edge {e.id} ({e.item}): a thickness change must not change the routing")
        steps.append(Step(n, st.forward))
    return NetPath(path.nodes, tuple(steps),
                   math.fsum(s.edge.length_mm for s in steps if s.edge.kind in TRACK_KINDS),
                   math.fsum(s.edge.length_mm for s in steps if s.edge.kind in BARREL_KINDS), path.unique)


#: What each material change reaches (:func:`describe`, review V-M1).
_REACHES = {
    "epsilon_r": "Z0 and the delay",
    "loss tangent": "reaches only Task 2.8's dielectric-loss estimate (the transient, Z0 and the delay do "
                    "not depend on it)",
    "mask": "Z0 and the delay of the lines under a mask with a thickness (a mask without one is not "
            "modelled: no effect there)",
    "rho": "R_dc and the conductor-loss estimate move (R_dc in the transient, Task 2.8's α_c with R' ∝ √ρ); "
           "Z0 and the delay do not",
    "alpha": "ρ(T) at the run's copper temperature, so R_dc and the conductor-loss estimate move (nothing at "
             "20 degC); Z0 and the delay do not",
}


def describe(variant: StackupVariant) -> Tuple[str, ...]:
    """One line per change of ``variant`` with what it reaches and, for a thickness change, what follows
    from it."""
    out: List[str] = []
    m = variant.materials
    for d in m.dielectrics:
        for what, v in (("epsilon_r", d.epsilon_r), ("loss tangent", d.loss_tangent)):
            if v is not None:
                out.append(f"{variant.citation}: {what} of the dielectric between {d.between[0]} and "
                           f"{d.between[1]} = {v:g} (all its sublayers): {_REACHES[what]}")
    for what, v, reach in (("solder mask epsilon_r (both sides)", m.solder_mask_epsilon_r, "mask"),
                           ("copper resistivity at 20 degC", m.copper_resistivity_ohm_m, "rho"),
                           ("copper temperature coefficient", m.copper_tempco_per_k, "alpha")):
        if v is not None:
            out.append(f"{variant.citation}: {what} = {v:g}: {_REACHES[reach]}")
    if variant.etch_top_width_reduction_mm_per_mm is not None:
        k = variant.etch_top_width_reduction_mm_per_mm
        out.append(f"{variant.citation}: etch k = {k:g} mm/mm (W_top = W − k·T, the extractor's setting for "
                   "this variant): every cut's cross-section, hence Z0, the delay and the losses")
    for between, mm in variant.dielectric_thickness_mm:
        out.append(f"{variant.citation}: the dielectric between {between[0]} and {between[1]} {mm:g} mm "
                   "thick (its sublayers in proportion)")
    for layer, mm in variant.copper_thickness_mm:
        out.append(f"{variant.citation}: {layer} copper {mm:g} mm thick")
    if variant.geometry:
        out.append(f"{variant.citation}: the board model re-stacked (every z follows; the board file is not "
                   "written), the default coupling windows follow the new dielectric heights and the net "
                   "graphs are rebuilt on it (barrel lengths follow)")
    if not out:
        out.append(f"{variant.citation}: no change (the nominal stackup)")
    return tuple(out)


@dataclass(frozen=True, eq=False)
class VariantLeg:
    """One leg of a channel under a variant: its graph and path on the variant board and its extraction."""
    graph: NetGraph
    path: NetPath
    extraction: ChannelExtraction


@dataclass(frozen=True, eq=False)
class VariantExtraction:
    """A channel's legs extracted under one variant (:func:`extract_variants`): the variant's board (an
    engine Board with no path), SI stackup and extractor settings (what the discontinuities, the builder
    and the loss estimate take for that variant), the legs, the counts over the legs (module docstring
    "Cache": a cut two legs share counted once, a leg reading another's fresh solve not a hit), the
    variant's description and its new warnings (a value outside its typical range; a mask εr where no
    mask is modelled)."""
    variant: StackupVariant
    board: Board
    stackup: SiStackup
    settings: ExtractorSettings
    legs: Tuple[VariantLeg, ...]
    counts: Dict[str, int]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]


#: The counts every variant and range end reports, besides the cache's own counters (module docstring).
_OWN_COUNTS = ("solves", "cut_hits", "distinct_cuts", "probes", "probes_parallel")


def count_keys(cache: ExtractionCache) -> Tuple[str, ...]:
    """The keys of every count this module reports for ``cache``: :data:`_OWN_COUNTS` and the cache's own
    counters (``ExtractionCache.stats``)."""
    return (*_OWN_COUNTS, *(k for k in cache.stats if k not in _OWN_COUNTS))


def _counts(raw: Mapping[str, int], keys: Sequence[str]) -> Dict[str, int]:
    return {k: int(raw.get(k, 0)) for k in keys}


def _no_counts(keys: Sequence[str]) -> Dict[str, Dict[str, int]]:
    """A range's counts when nothing is extracted (its own dicts, the same keys): per end and for the
    nominal cuts' 2h solves."""
    return {"low": _counts({}, keys), "high": _counts({}, keys), "nominal": _counts({}, keys)}


def extraction_counts(exts: Sequence[ChannelExtraction], keys: Sequence[str]) -> Dict[str, int]:
    """The counts of one run's legs (module docstring "Cache"; a variant's, or a sweep run's, ``keys`` from
    :func:`count_keys`): the solver runs and the cache's
    counters summed; ``distinct_cuts`` the union of the legs' cut keys (a cut that failed in a leg counted
    once by its key when it is a segment's own, else once per leg: its key is not kept); ``cut_hits`` the
    distinct cuts read from the cache that no leg of this run solved."""
    total: Counter = Counter()
    for e in exts:
        total.update(e.counts)
    done: Dict[str, bool] = {}                      # key -> solved in this run
    failed: set = set()
    other_failed = 0
    for e in exts:
        for k, c in e.cuts.items():
            done[k] = done.get(k, False) or not c.from_cache
        mine = {s.cut_keys[1] for s in e.segments if s.extraction is None and s.cut_keys[1] not in e.cuts}
        failed |= mine
        other_failed += max(0, int(e.counts.get("distinct_cuts", 0)) - len(e.cuts) - len(mine))
    failed -= set(done)
    out = _counts(total, keys)
    out.update(cut_hits=sum(1 for solved in done.values() if not solved),
               distinct_cuts=len(done) + len(failed) + other_failed)
    return out


def _mask_warnings(stackup: SiStackup, variant: StackupVariant) -> List[str]:
    """Review V-M1: a variant's mask εr on masks the board gives no thickness changes nothing there."""
    eps = variant.materials.solder_mask_epsilon_r
    masks = [m for m in (stackup.mask_top, stackup.mask_bottom) if m is not None]
    bare = [m.layer for m in masks if not (m.thickness_mm is not None and m.thickness_mm > 0)]
    if eps is None or not bare:
        return []
    where = " and ".join(bare)
    if len(bare) == len(masks):
        return [f"{variant.citation}: solder mask epsilon_r = {eps:g} changes nothing: the board gives "
                f"{where} no thickness, so the extractor models no mask (air over those surfaces)"]
    return [f"{variant.citation}: solder mask epsilon_r = {eps:g} has no effect on {where}: the board gives "
            "it no thickness, so the extractor does not model it"]


def extract_variants(board: Union[Board, BoardSnapshot], legs: Sequence[Tuple[NetGraph, NetPath]],
                     reference_nets: ReferenceNets, stackup: SiStackup, variants: Sequence[StackupVariant], *,
                     window_mm: Optional[float] = None, settings: Optional[ExtractorSettings] = None,
                     cache: Optional[ExtractionCache] = None, workers: int = 1, t_r_s: Optional[float] = None,
                     waveform_error_pct_of_swing: float = DEFAULT_WAVEFORM_ERROR_PCT_OF_SWING
                     ) -> Tuple[VariantExtraction, ...]:
    """Each variant of ``variants`` (names unique) prepared (:func:`prepare_variant`: applied to ``board`` and
    ``stackup`` by :func:`apply_variant`) and the channel's ``legs`` ((graph, path) of the nominal board, as
    ``extract_channel`` takes them) extracted under it, in order, through one ``cache`` (None: the default). A
    thickness variant rebuilds each leg's graph on its board and re-expresses the path on it
    (:func:`variant_path`); an etch variant extracts with its own settings (:func:`variant_settings`).
    ``window_mm``: None follows each variant's own default window (30 × h); the other arguments are
    ``extract_channel``'s. The nominal case is the caller's own extraction (or a variant with no change).
    Raises ValueError for repeated names or an etch the settings refuse, :class:`EngineError` as
    :func:`apply_variant`, and what ``extract_channel`` raises."""
    names = [v.name for v in variants]
    twice = sorted(n for n in set(names) if names.count(n) > 1)
    if twice:
        raise ValueError(f"stackup variant names must be unique: {', '.join(twice)}")
    cache = default_cache() if cache is None else cache
    keys = count_keys(cache)
    out: List[VariantExtraction] = []
    for v in variants:
        pv = prepare_variant(board, stackup, settings, legs, v)
        got: List[VariantLeg] = []
        for g, p in pv.legs:
            ext = extract_channel(pv.board, g, p, reference_nets, pv.stackup, window_mm=window_mm,
                                  settings=pv.settings, cache=cache, workers=workers, t_r_s=t_r_s,
                                  waveform_error_pct_of_swing=waveform_error_pct_of_swing)
            got.append(VariantLeg(g, p, ext))
        out.append(VariantExtraction(v, pv.board, pv.stackup, pv.settings, tuple(got),
                                     extraction_counts([leg.extraction for leg in got], keys), describe(v),
                                     tuple(dict.fromkeys(pv.stackup_warnings + pv.mask_warnings))))
    return tuple(out)


@dataclass(frozen=True, eq=False)
class PreparedVariant:
    """A variant applied to a channel before its extraction (:func:`prepare_variant`): its board (an engine
    Board with no path), SI stackup and extractor settings, the legs ((graph, path) on its board, the
    nominal's objects when the variant changes no geometry), the stackup warnings the nominal does not have
    and the mask notes (:func:`_mask_warnings`)."""
    variant: StackupVariant
    board: Board
    stackup: SiStackup
    settings: ExtractorSettings
    legs: Tuple[Tuple[NetGraph, NetPath], ...]
    stackup_warnings: Tuple[str, ...]
    mask_warnings: Tuple[str, ...]


def prepare_variant(board: Union[Board, BoardSnapshot], stackup: SiStackup,
                    settings: Optional[ExtractorSettings], legs: Sequence[Tuple[NetGraph, NetPath]],
                    variant: StackupVariant) -> PreparedVariant:
    """``variant`` applied to ``board`` and ``stackup`` (:func:`apply_variant`) with its extractor settings
    (:func:`variant_settings`) and the channel's ``legs`` ((graph, path) of the nominal board) on its
    board: a thickness variant rebuilds each net's graph on it once and re-expresses each path
    (:func:`variant_path`). What :func:`extract_variants` and the sweep (``service.si_sweep``) both extract
    a variant from (Step E review W I3). Raises ValueError for an etch the settings refuse and
    :class:`EngineError` as :func:`apply_variant`."""
    board_v, stack_v = apply_variant(board, stackup, variant)
    settings_v = variant_settings(settings, variant)
    graphs: Dict[str, NetGraph] = {}
    out: List[Tuple[NetGraph, NetPath]] = []
    for graph, path in legs:
        g, p = graph, path
        if variant.geometry:
            g = graphs.get(graph.net)
            if g is None:
                g = graphs[graph.net] = net_graph(board_v, graph.net)
            p = variant_path(path, g)
        out.append((g, p))
    new = tuple(w for w in stack_v.warnings if w not in stackup.warnings)
    return PreparedVariant(variant, board_v, stack_v, settings_v, tuple(out), new,
                           tuple(_mask_warnings(stack_v, variant)))


# ====================================================================== material ranges (Task 4.1)


@dataclass(frozen=True)
class SectionRange:
    """One section (a segment of a leg's extraction) at a default's value and at both ends of its range:
    Z0 (the line's √(L00/C00)) and the segment's delay (s; τ per metre × its length); for a loss tangent
    C_tand,00 (F/m) and, with an edge time, α_d at f_k (Np/m); for the copper R_dc (ohm/m) and, with an
    edge time and R' estimated, Task 2.8's α_c at f_k (Np/m). The fields a range does not move hold the
    value's (Z0, delay of a copper range: not re-extracted) or None."""
    leg: int
    segment: int
    start_mm: float
    end_mm: float
    layer: str
    z_ohm: float
    z_low_end_ohm: float
    z_high_end_ohm: float
    delay_s: float
    delay_low_end_s: float
    delay_high_end_s: float
    c_tand_f_per_m: Optional[float] = None
    c_tand_low_end_f_per_m: Optional[float] = None
    c_tand_high_end_f_per_m: Optional[float] = None
    alpha_d_np_per_m: Optional[float] = None
    alpha_d_low_end_np_per_m: Optional[float] = None
    alpha_d_high_end_np_per_m: Optional[float] = None
    r_dc_ohm_per_m: Optional[float] = None
    r_dc_low_end_ohm_per_m: Optional[float] = None
    r_dc_high_end_ohm_per_m: Optional[float] = None
    alpha_c_np_per_m: Optional[float] = None
    alpha_c_low_end_np_per_m: Optional[float] = None
    alpha_c_high_end_np_per_m: Optional[float] = None

    @property
    def z_pct(self) -> Tuple[float, float]:
        """(fall, rise) of Z0 over the range, %, both >= 0."""
        return _spread([x / self.z_ohm - 1.0 for x in (self.z_low_end_ohm, self.z_high_end_ohm)])

    @property
    def delay_pct(self) -> Tuple[float, float]:
        """(fall, rise) of the segment's delay over the range, %, both >= 0."""
        return _spread([x / self.delay_s - 1.0 for x in (self.delay_low_end_s, self.delay_high_end_s)]
                       if self.delay_s > 0 else [])


@dataclass(frozen=True)
class MaterialRange:
    """The effect of one cited default over its typical range (module docstring). ``key`` names it for
    :func:`cut_with`: "epsilon_r:<bands>", "loss_tangent:<bands>" or "solder_mask_epsilon_r:<mask
    layers>", the bands or masks that carry it (``targets``, in the stackup's order) joined by
    :data:`TARGET_SEP` (a band is a dielectric's name, " sublayer i" added when it has several); or
    "copper_resistivity_ohm_m" / "copper_tempco_per_k". ``what`` in words; ``value``, ``source``,
    ``citation`` and the range ``low``..``high`` as the stackup has them; ``affects``: :data:`Z0_DELAY`,
    :data:`LOSS` or :data:`R_DC`. The percentages are a fall (minus) and a rise (plus), both >= 0, from the
    value: Z0 over the sections, the delay over the legs' line delays (``leg_delays_s``: leg, at the value,
    at the low end, at the high end, s), the dielectric loss (Σ α_d·l), R_dc and the conductor loss (Σ
    α_c·l) over the channel; None where the range does not apply or was not estimated. ``sections``: per
    section; ``not_ranged``: the sections left out and why (for the copper also those whose conductor loss
    is not estimated); ``counts``: per end ("low", "high"), the extraction's counts, the same keys for
    every range (module docstring "Cache"); ``text``: the one line for a report ("assumed X = v (default,
    range UNVERIFIED): Z0 −a/+b % over lo-hi, ...")."""
    key: str
    what: str
    value: float
    source: str
    citation: str
    low: float
    high: float
    affects: str
    z_minus_pct: Optional[float]
    z_plus_pct: Optional[float]
    delay_minus_pct: Optional[float]
    delay_plus_pct: Optional[float]
    loss_minus_pct: Optional[float] = None
    loss_plus_pct: Optional[float] = None
    r_dc_minus_pct: Optional[float] = None
    r_dc_plus_pct: Optional[float] = None
    conductor_loss_minus_pct: Optional[float] = None
    conductor_loss_plus_pct: Optional[float] = None
    targets: Tuple[str, ...] = ()
    sections: Tuple[SectionRange, ...] = ()
    leg_delays_s: Tuple[Tuple[int, float, float, float], ...] = ()
    not_ranged: Tuple[str, ...] = ()
    counts: Dict[str, Dict[str, int]] = field(default_factory=dict)
    text: str = ""

    @property
    def section_texts(self) -> Tuple[str, ...]:
        """One line per section: "assumed X = v (default, range UNVERIFIED): leg i segment j (a..b mm,
        layer): Z0 -a/+b %, delay -c/+d %" over this range (``text`` is the channel's; D17's label on
        every line, review V-M6)."""
        out = []
        for s in self.sections:
            (za, zb), (da, db) = s.z_pct, s.delay_pct
            out.append(f"assumed {self.what} = {self.value:g} ({_label(self.source, self.targets)}): leg "
                       f"{s.leg} segment "
                       f"{s.segment} ({s.start_mm:.6g}..{s.end_mm:.6g} mm, {s.layer}): "
                       f"Z0 -{_pct(za)}/+{_pct(zb)} % over "
                       f"{self.low:g}-{self.high:g}, delay -{_pct(da)}/+{_pct(db)} %")
        return tuple(out)


@dataclass(frozen=True)
class _Default:
    key: str
    what: str
    material: Material
    kind: str                       # "epsilon_r" | "loss_tangent" | "solder_mask_epsilon_r" | "rho" | "alpha"
    targets: Tuple[str, ...] = ()   # the bands' names or the masks' layers that carry it


_BAND_KINDS = ("epsilon_r", "loss_tangent")
_MASK = "solder_mask_epsilon_r"
#: Joins the bands or masks of one range's key (KiCad's dielectric and mask names never hold it).
TARGET_SEP = " + "


def _label(source: str, targets: Sequence[str]) -> str:
    """The label of a range's lines (D17): "default, range UNVERIFIED", and "varied together" when the
    default is carried by several bands or masks (ruling V-I3)."""
    return f"{source}, range UNVERIFIED" + (", varied together" if len(targets) > 1 else "")


def _words(items: Sequence[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def band_name(dielectric: Dielectric, sublayer: int) -> str:
    """The name the cuts give the band of ``dielectric``'s ``sublayer`` (from 1): its name, with " sublayer
    i" when it has several (the rule of Task 1.4's bands, ``sections.dielectric_bands``)."""
    return dielectric.name + (f" sublayer {sublayer}" if len(dielectric.sublayers) > 1 else "")


def _defaults(stackup: SiStackup) -> List[_Default]:
    """One entry per cited default the stackup's bands, masks and copper carry (ruling V-I3: the bands or
    masks carrying the same default Material, of the same kind, are one entry), in the stackup's order. A
    mask without thickness is left out: the extractor does not model it, so its εr has no range (and a
    range never names it as varied)."""
    groups: Dict[Tuple[str, Material], List[Tuple[str, str]]] = {}     # (kind, default) -> [(target, where)]
    for d in stackup.dielectrics:
        for i, s in enumerate(d.sublayers, start=1):
            where = f"{d.name} ({d.between[0]} to {d.between[1]})" + (
                f" sublayer {i}" if len(d.sublayers) > 1 else "")
            for kind, m in (("epsilon_r", s.epsilon_r), ("loss_tangent", s.loss_tangent)):
                if m.source == DEFAULT:
                    groups.setdefault((kind, m), []).append((band_name(d, i), where))
    for mask in (stackup.mask_top, stackup.mask_bottom):       # a mask without thickness: not modelled
        if mask is not None and mask.epsilon_r.source == DEFAULT and (mask.thickness_mm or 0.0) > 0:
            groups.setdefault((_MASK, mask.epsilon_r), []).append((mask.layer, mask.layer))
    words = {"epsilon_r": "epsilon_r", "loss_tangent": "loss tangent", _MASK: "solder mask epsilon_r"}
    out: List[_Default] = []
    for (kind, m), items in groups.items():
        targets = tuple(t for t, _ in items)
        out.append(_Default(f"{kind}:{TARGET_SEP.join(targets)}",
                            f"{words[kind]} of {_words([w for _, w in items])}", m, kind, targets))
    if stackup.copper_resistivity_ohm_m.source == DEFAULT:
        out.append(_Default("copper_resistivity_ohm_m", "copper resistivity at 20 degC (ohm m)",
                            stackup.copper_resistivity_ohm_m, "rho"))
    if stackup.copper_tempco_per_k.source == DEFAULT:
        out.append(_Default("copper_tempco_per_k", "copper temperature coefficient (1/K)",
                            stackup.copper_tempco_per_k, "alpha"))
    return out


def _parse(key: str) -> Tuple[str, Tuple[str, ...]]:
    kind, sep, target = key.partition(":")
    targets = tuple(target.split(TARGET_SEP)) if target else ()
    if not sep or kind not in (*_BAND_KINDS, _MASK) or not targets or not all(targets):
        raise ValueError(f"not a cut material key: {key!r} (epsilon_r:<bands>, loss_tangent:<bands> or "
                         f"solder_mask_epsilon_r:<mask layers>, several joined by {TARGET_SEP!r})")
    return kind, targets


def _uses(cut: Cut, kind: str, targets: Sequence[str]) -> bool:
    if kind in _BAND_KINDS:
        return any(b.name in targets for b in cut.dielectrics)
    return any(m.layer in targets and m.thickness_mm is not None and m.thickness_mm > 0 for m in cut.masks)


def cut_with(cut: Cut, key: str, value: float) -> Cut:
    """``cut`` with one material set to ``value`` (``key`` as :attr:`MaterialRange.key`): the εr or tanδ of
    the bands it names, or the εr of the masks it names (those of them the cut has); everything else the
    same (a new cut, hence a new key when the value differs). Raises ValueError for a key that names no
    band or mask of the cut."""
    kind, targets = _parse(key)
    if kind in _BAND_KINDS:
        if not any(b.name in targets for b in cut.dielectrics):
            raise ValueError(f"the cut has no dielectric band {_words(list(targets))!r}")
        bands = tuple(replace(b, **{kind: float(value)}) if b.name in targets else b for b in cut.dielectrics)
        return Cut(cut.signal, cut.copper, bands, cut.window_mm, cut.masks)
    if not any(m.layer in targets for m in cut.masks):
        raise ValueError(f"the cut has no solder mask {_words(list(targets))!r}")
    masks = tuple(replace(m, epsilon_r=float(value)) if m.layer in targets else m for m in cut.masks)
    return Cut(cut.signal, cut.copper, cut.dielectrics, cut.window_mm, masks)


def _pct(x: float) -> str:
    return "0" if abs(x) < TEXT_ZERO_PCT else f"{x:.2g}"


def _spread(changes: Sequence[float]) -> Tuple[float, float]:
    """(fall, rise) in % from relative changes, each >= 0 (from the extremes, whatever the direction)."""
    lowest, highest = min([0.0, *changes]), max([0.0, *changes])
    return -100.0 * lowest + 0.0, 100.0 * highest + 0.0


def _seg_label(leg: int, s: LineSegment) -> str:
    return f"leg {leg} segment {s.index} ({s.start_mm:.6g}..{s.end_mm:.6g} mm)"


def _leg_delays(rows: Sequence[SectionRange]) -> Tuple[Tuple[int, float, float, float], ...]:
    out = []
    for leg in sorted({r.leg for r in rows}):
        mine = [r for r in rows if r.leg == leg]
        out.append((leg, math.fsum(r.delay_s for r in mine), math.fsum(r.delay_low_end_s for r in mine),
                    math.fsum(r.delay_high_end_s for r in mine)))
    return tuple(out)


def _text(d: _Default, affects: str, z: Tuple[float, float], delay: Tuple[float, float],
          extra: str = "") -> str:
    """The range's line: "assumed X = v (default, range UNVERIFIED): Z0 -a/+b % over lo-hi, delay -c/+d %",
    or for a loss tangent or the copper, after Z0, what it moves (``extra``: "dielectric loss -a/+b %
    (Σ α_d·l)", "R_dc and conductor loss move: R_dc -a/+b % at 20 degC, conductor loss ...")."""
    m = d.material
    lo, hi = m.typical_range
    text = (f"assumed {d.what} = {m.value:g} ({_label(m.source, d.targets)}): "
            f"Z0 -{_pct(z[0])}/+{_pct(z[1])} % over {lo:g}-{hi:g}")
    if affects == Z0_DELAY or not extra:
        return text + f", delay -{_pct(delay[0])}/+{_pct(delay[1])} %"
    why = ("Z0 and delay do not depend on it" if affects == LOSS else
           "not re-extracted: Z0 and delay do not depend on it")
    return text + f" ({why}); {extra}"


def material_ranges(extractions: Union[ChannelExtraction, Sequence[ChannelExtraction]], stackup: SiStackup,
                    *, temp_c: float, t_r_s: Optional[float] = None,
                    settings: Optional[ExtractorSettings] = None, cache: Optional[ExtractionCache] = None,
                    workers: int = 1, cancelled=None, progress=None) -> List[MaterialRange]:
    """The range of every default of ``stackup`` (source "default") that the sections of ``extractions``
    use (a channel's legs, in order, or one leg), each varied alone to the ends of its typical range on the
    nominal cuts (module docstring), in the stackup's order (dielectrics, masks, copper). ``stackup``: the
    SI stackup the legs were extracted with (the project's overrides applied). ``temp_c``: the copper's
    temperature (degC) for R_dc; ``t_r_s``: the edge's 0-100 % ramp (s), for α_d at f_k (None: the loss
    range as a ratio only); ``settings``: the legs' own by default (they must agree); ``cache``: None, the
    default cache; ``workers``: processes for the uncached cuts. A segment without a Z (not extracted, no
    reference) is left out and listed in each range's ``not_ranged``; a default that only such segments
    use is still listed, with no percentage (None, never 0) and a "not ranged" text saying why. ``t_r_s``
    also gives the copper ranges their conductor loss (None: not estimated, said in the text). Raises
    ValueError for no leg, legs of different settings without ``settings``, a non-finite ``temp_c`` or a
    non-positive ``t_r_s``. The 2h solves of every default share one pool (``workers``) and ask
    ``cancelled()`` (optional) before each job and result (the engine's Cancelled). ``progress`` (optional,
    ``extract.JobProgress``) hears the count of each batch of solves, named after its default and end."""
    legs = (extractions,) if isinstance(extractions, ChannelExtraction) else tuple(extractions)
    if not legs:
        raise ValueError("no channel extraction to take the ranges of")
    if settings is None:
        settings = legs[0].settings
        if any(leg.settings != settings for leg in legs):
            raise ValueError("the legs were extracted with different settings: pass the settings to use")
    if not (isinstance(temp_c, (int, float)) and math.isfinite(temp_c)):
        raise ValueError(f"temp_c must be a finite temperature in degC, not {temp_c!r}")
    if t_r_s is not None and not (math.isfinite(t_r_s) and t_r_s > 0):
        raise ValueError(f"t_r_s must be a positive time in seconds, not {t_r_s!r}")
    cache = default_cache() if cache is None else cache
    keys = count_keys(cache)
    segs: List[Tuple[int, LineSegment]] = []
    no_z: List[Tuple[int, LineSegment]] = []       # a cut kept but no Z: the default is used, not ranged
    skipped: List[str] = []
    for li, leg in enumerate(legs):
        for s in leg.segments:
            e = s.extraction
            why = ("its cut is not kept (a segment built by hand)" if s.cut is None else
                   "not extracted" if e is None else "no reference in its cut: no Z" if e.z_line_ohm is None
                   else None)
            if why is None:
                segs.append((li, s))
            else:
                skipped.append(f"{_seg_label(li, s)}: {why}")
                if s.cut is not None:
                    no_z.append((li, s))
    out: List[MaterialRange] = []
    runner = _extract._Runner(workers, cancelled, progress) if _extract._SECTMERGE else None   # one pool
    try:
        for d in _defaults(stackup):
            if d.kind in ("rho", "alpha"):
                if segs or no_z:
                    out.append(_copper_range(d, stackup, segs, skipped, temp_c, t_r_s, settings,
                                             _no_counts(keys)))
                continue
            used = [(li, s) for li, s in segs if _uses(s.cut, d.kind, d.targets)]   # type: ignore[arg-type]
            if used:
                out.append(_cut_range(d, stackup, used, skipped, temp_c, t_r_s, settings, cache, workers,
                                      keys, runner, progress))
            elif any(_uses(s.cut, d.kind, d.targets) for _, s in no_z):            # type: ignore[arg-type]
                out.append(_unranged(d, LOSS if d.kind == "loss_tangent" else Z0_DELAY, skipped,
                                     _no_counts(keys)))
    finally:
        if runner is not None:
            runner.close()
    return out


def range_solves(cuts: Sequence[Cut], stackup: SiStackup, settings: ExtractorSettings,
                 cache: ExtractionCache) -> Dict[str, int]:
    """What :func:`material_ranges` would solve for ``cuts`` (an estimate's: the distinct cuts at the starting
    window, before window growth, merging and the no-reference check; W I2 of the Step E review), counted
    from cache keys only: per cited default of a dielectric band or a solder mask (copper ρ and α are not
    re-extracted), the 2h solves of each cut that carries it at both ends of its range, and each such cut's
    nominal 2h solve (once), less those in ``cache``. ``{"ranged_defaults_count", "range_solves_count"
    (to solve), "range_cached_count"}``. Without section merging (the full level): 0 nominal solves."""
    coarse = _extract._SECTMERGE
    distinct = list({c.key: c for c in cuts}.values())
    keys: set = set()
    n = 0
    level = range_level(settings)
    for d in _defaults(stackup):
        if d.kind in ("rho", "alpha"):
            continue
        used = [c for c in distinct if _uses(c, d.kind, d.targets)]
        n += bool(used)
        lo, hi = d.material.typical_range
        for c in used:
            if coarse:
                keys.add(_extract.cache_key(c, settings, kind=level))
            for v in (lo, hi):
                v_cut = cut_with(c, d.key, v)
                keys.add(_extract.cache_key(v_cut, settings, kind=level) if coarse
                         else _extract.cache_key(v_cut, settings))
    cached = sum(1 for k in keys if cache.get(k) is not None)
    return {"ranged_defaults_count": n, "range_solves_count": len(keys) - cached,
            "range_cached_count": cached}


def _unranged(d: _Default, affects: str, left: Sequence[str], counts: Dict[str, Dict[str, int]]
              ) -> MaterialRange:
    """A default that sections use but none could be ranged (no Z, or not extracted at an end): no
    percentage (None, never 0) and a text that says why."""
    m = d.material
    lo, hi = m.typical_range
    why = "; ".join(left[:3]) + (f" (and {len(left) - 3} more)" if len(left) > 3 else "")
    return MaterialRange(
        key=d.key, what=d.what, value=m.value, source=m.source, citation=m.citation, low=lo, high=hi,
        affects=affects, z_minus_pct=None, z_plus_pct=None, delay_minus_pct=None, delay_plus_pct=None,
        targets=d.targets, not_ranged=tuple(left), counts=counts,
        text=(f"assumed {d.what} = {m.value:g} ({_label(m.source, d.targets)}): not ranged over "
              f"{lo:g}-{hi:g} ({why or 'no section'})"))


def _cut_range(d: _Default, stackup: SiStackup, used: Sequence[Tuple[int, LineSegment]],
               skipped: Sequence[str], temp_c: float, t_r_s: Optional[float], settings: ExtractorSettings,
               cache: ExtractionCache, workers: int, keys: Sequence[str], runner=None,
               progress=None) -> MaterialRange:
    """A default's range on its bands or masks (all of them together): the used cuts extracted again at
    both ends (module docstring); at the 2h level (section merging) through ``runner`` (the caller's pool,
    closed by the caller; None: one of its own), the nominal cuts' 2h solves counted apart ("nominal").
    ``progress``: as :func:`material_ranges`'s (the caller's runner carries its own)."""
    lo, hi = d.material.typical_range
    ends: Dict[str, Tuple[Dict[str, Cut], Dict[str, object], Dict[str, int]]] = {}
    nominal: Dict[str, Optional[Tuple[float, float, float]]] = {}
    nominal_counts = _counts({}, keys)
    coarse = _extract._SECTMERGE
    level = range_level(settings)
    own = runner is None and coarse
    if own:
        runner = _extract._Runner(workers, progress=progress)
    try:
        if coarse:
            before, solved = dict(cache.stats), {}                 # type: ignore[var-annotated]
            nominal = _extract.coarse_lines([s.cut for _, s in used], settings, cache, runner,  # type: ignore
                                            solved, stage=f"{d.what}, nominal", level=level)
            after = cache.stats
            raw = {k: after[k] - before.get(k, 0) for k in after}
            distinct = {s.cut.key for _, s in used}                                 # type: ignore[union-attr]
            raw.update(solves=solved.get("coarse_solves", 0), distinct_cuts=len(distinct),
                       cut_hits=len(distinct) - solved.get("coarse_solves", 0)
                       - solved.get("coarse_failures", 0))
            nominal_counts = _counts(raw, keys)
        for end, v in (("low", lo), ("high", hi)):
            varied: Dict[str, Cut] = {}
            for _, s in used:
                varied.setdefault(s.cut.key, cut_with(s.cut, d.key, v))           # type: ignore[union-attr]
            if not coarse:
                batch = extract_cuts(list(varied.values()), settings, cache=cache, workers=workers,
                                     progress=progress, stage=f"{d.what}, {end} end")
                ends[end] = (varied, batch.extractions, _counts(batch.counts, keys))
                continue
            before, solved = dict(cache.stats), {}                 # type: ignore[var-annotated]
            got = _extract.coarse_lines(list(varied.values()), settings, cache, runner, solved,
                                        stage=f"{d.what}, {end} end", level=level)
            after = cache.stats
            raw = {k: after[k] - before.get(k, 0) for k in after}
            distinct = {c.key for c in varied.values()}
            raw.update(solves=solved.get("coarse_solves", 0), distinct_cuts=len(distinct),
                       cut_hits=len(distinct) - solved.get("coarse_solves", 0)
                       - solved.get("coarse_failures", 0))
            ends[end] = (varied, got, _counts(raw, keys))         # type: ignore[assignment]
    finally:
        if own:
            runner.close()                                         # type: ignore[union-attr]
    loss = d.kind == "loss_tangent"
    affects = LOSS if loss else Z0_DELAY
    rows: List[SectionRange] = []
    left = list(skipped)

    def alpha(cut: Cut, e: CutExtraction) -> float:
        section = cut_cross_section(cut, settings).section
        return loss_estimate(section, stackup, t_r_s=t_r_s, temp_c=temp_c, extraction=e).alpha_d_np_per_m

    for li, s in used:
        e = s.extraction
        got = {}
        for end, (varied, done, _) in ends.items():
            cut = varied[s.cut.key]                                            # type: ignore[union-attr]
            got[end] = (cut, done.get(cut.key))                                # type: ignore[attr-defined]
        if coarse:
            nom = nominal.get(s.cut.key)                                       # type: ignore[union-attr]
            if nom is None:                     # review M12: the nominal's own coarse solve, not an end's
                left.append(f"{_seg_label(li, s)}: its nominal cut was not solved at {level} (the range's "
                            "ends are ratios to it)")
                continue
            bad = [end for end, (_, x) in got.items() if x is None]
        else:
            bad = [end for end, (_, x) in got.items() if x is None or x.z_line_ohm is None]   # type: ignore
        if bad:
            left.append(f"{_seg_label(li, s)}: not extracted at the {' and '.join(bad)} end")
            continue
        (cut_lo, x_lo), (cut_hi, x_hi) = got["low"], got["high"]
        ct = float(e.c_tand_f_per_m[0, 0])
        if coarse:
            vals = {end: _coarse_end(e, nom, x) for end, (_, x) in got.items()}       # type: ignore[arg-type]
        else:
            vals = {end: (x.z_line_ohm, x.delay_s_per_m, float(x.c_tand_f_per_m[0, 0]))  # type: ignore
                    for end, (_, x) in got.items()}
        (z_lo, d_lo, ct_lo), (z_hi, d_hi, ct_hi) = vals["low"], vals["high"]
        m = s.length_mm * 1e-3
        row = dict(leg=li, segment=s.index, start_mm=s.start_mm, end_mm=s.end_mm, layer=s.layer,
                   z_ohm=e.z_line_ohm, z_low_end_ohm=z_lo, z_high_end_ohm=z_hi,
                   delay_s=e.delay_s_per_m * m, delay_low_end_s=d_lo * m, delay_high_end_s=d_hi * m)
        if loss:
            row.update(c_tand_f_per_m=ct, c_tand_low_end_f_per_m=ct_lo, c_tand_high_end_f_per_m=ct_hi)
            if t_r_s is not None:
                try:
                    a = alpha(s.cut, e)                                        # type: ignore[arg-type]
                    if coarse:          # α_d = ω C_tand Z0 / 2: the nominal's, scaled by each end's ratios
                        a_lo = a * (ct_lo / ct) * (z_lo / e.z_line_ohm) if ct > 0 else math.nan
                        a_hi = a * (ct_hi / ct) * (z_hi / e.z_line_ohm) if ct > 0 else math.nan
                    else:
                        a_lo, a_hi = alpha(cut_lo, x_lo), alpha(cut_hi, x_hi)  # type: ignore[arg-type]
                    if not (math.isfinite(a_lo) and math.isfinite(a_hi)):
                        raise ValueError("no dielectric loss in the nominal cut to scale")
                    row.update(alpha_d_np_per_m=a, alpha_d_low_end_np_per_m=a_lo,
                               alpha_d_high_end_np_per_m=a_hi)
                except (ValueError, RuntimeError) as err:
                    left.append(f"{_seg_label(li, s)}: no α_d at f_k ({err})")
        rows.append(SectionRange(**row))
    counts = {**{end: c for end, (_, _, c) in ends.items()}, "nominal": nominal_counts}
    if not rows:
        return _unranged(d, affects, left, counts)
    z = _spread([x / r.z_ohm - 1.0 for r in rows for x in (r.z_low_end_ohm, r.z_high_end_ohm)])
    legs = _leg_delays(rows)
    delay = _spread([x / t - 1.0 for _, t, a, b in legs for x in (a, b) if t > 0])
    extra = ""
    loss_spread: Tuple[Optional[float], Optional[float]] = (None, None)
    if loss:
        # Σ α_d·l ∝ Σ C_tand,00·Z0·l at one f_k: the ratio needs no f_k
        def total(c: str, z_attr: str) -> float:
            return math.fsum(getattr(r, c) * getattr(r, z_attr) * (r.end_mm - r.start_mm) for r in rows)
        base = total("c_tand_f_per_m", "z_ohm")
        lo_t = total("c_tand_low_end_f_per_m", "z_low_end_ohm")
        hi_t = total("c_tand_high_end_f_per_m", "z_high_end_ohm")
        loss_spread = _spread([lo_t / base - 1.0, hi_t / base - 1.0]) if base > 0 else (None, None)
        a, b = loss_spread if base > 0 else (0.0, 0.0)
        extra = f"dielectric loss -{_pct(a)}/+{_pct(b)} % (Σ α_d·l)"
    m_ = d.material
    return MaterialRange(
        key=d.key, what=d.what, value=m_.value, source=m_.source, citation=m_.citation, low=lo, high=hi,
        affects=affects, z_minus_pct=z[0], z_plus_pct=z[1], delay_minus_pct=delay[0], delay_plus_pct=delay[1],
        loss_minus_pct=loss_spread[0], loss_plus_pct=loss_spread[1], targets=d.targets, sections=tuple(rows),
        leg_delays_s=legs, not_ranged=tuple(left), counts=counts, text=_text(d, affects, z, delay, extra))


def _coarse_end(e: CutExtraction, nominal: Tuple[float, float, float], end: Tuple[float, float, float]
                ) -> Tuple[float, float, float]:
    """A range end's (Z, delay, C_tand[0, 0]) on the 2h level (:data:`RANGE_LEVEL_ASSUMPTION`): the nominal
    extraction's, times the end's ratio to the nominal cut on the same mesh (C_tand: the end's own 2h
    value where the nominal cut has none)."""
    ct = float(e.c_tand_f_per_m[0, 0])
    return (e.z_line_ohm * end[0] / nominal[0], e.delay_s_per_m * end[1] / nominal[1],   # type: ignore
            ct * end[2] / nominal[2] if nominal[2] > 0 else end[2])


def _copper_range(d: _Default, stackup: SiStackup, segs: Sequence[Tuple[int, LineSegment]],
                  skipped: Sequence[str], temp_c: float, t_r_s: Optional[float], settings: ExtractorSettings,
                  zero: Dict[str, Dict[str, int]]) -> MaterialRange:
    """ρ20's or α's range (ruling V-I2: R_dc and conductor loss move): R_dc = ρ(T)/A per section at the value
    and at both ends and, with ``t_r_s``, Task 2.8's α_c at f_k (``loss_estimate`` with the stackup at each
    end and the section's own extraction and skin factor: R' ∝ √ρ); no extraction."""
    lo, hi = d.material.typical_range
    attr = "copper_resistivity_ohm_m" if d.kind == "rho" else "copper_tempco_per_k"
    stacks = [replace(stackup, **{attr: replace(d.material, value=float(x))})
              for x in (d.material.value, lo, hi)]
    rhos = [s.copper_resistivity_at(temp_c) for s in stacks]
    rows: List[SectionRange] = []
    left = list(skipped)
    why_not: List[str] = []                 # why the conductor loss is not estimated, per section
    for li, s in segs:
        e = s.extraction
        # RuntimeError is defensive: a mesher panic is one, and these calls reuse the
        # extraction's stored skin and mesh nothing today.
        try:
            section = cut_cross_section(s.cut, settings).section                 # type: ignore[arg-type]
            r_dc = [r_dc_ohm_per_m(section, r) for r in rhos]
        except (ValueError, RuntimeError) as err:
            left.append(f"{_seg_label(li, s)}: no R_dc ({err})")
            continue
        a_c: List[Optional[float]] = [None, None, None]
        if t_r_s is not None:
            try:
                est = [loss_estimate(section, st, t_r_s=t_r_s, temp_c=temp_c, extraction=e) for st in stacks]
            except (ValueError, RuntimeError) as err:
                why_not.append(f"{_seg_label(li, s)}: no conductor loss at f_k ({err})")
            else:
                if all(x.r_ac_estimated for x in est):
                    a_c = [x.alpha_c_np_per_m for x in est]
                else:
                    reason = next(x.r_ac_reason for x in est if not x.r_ac_estimated)
                    why_not.append(f"{_seg_label(li, s)}: conductor loss above DC not estimated ({reason})")
        t = e.delay_s_per_m * s.length_mm * 1e-3
        rows.append(SectionRange(li, s.index, s.start_mm, s.end_mm, s.layer, e.z_line_ohm, e.z_line_ohm,
                                 e.z_line_ohm, t, t, t, r_dc_ohm_per_m=r_dc[0],
                                 r_dc_low_end_ohm_per_m=r_dc[1], r_dc_high_end_ohm_per_m=r_dc[2],
                                 alpha_c_np_per_m=a_c[0], alpha_c_low_end_np_per_m=a_c[1],
                                 alpha_c_high_end_np_per_m=a_c[2]))
    if not rows:
        return _unranged(d, R_DC, left, zero)

    def total(attr: str, mine: Sequence[SectionRange]) -> float:
        return math.fsum(getattr(r, attr) * (r.end_mm - r.start_mm) for r in mine)
    base, lo_t, hi_t = (total(a, rows) for a in ("r_dc_ohm_per_m", "r_dc_low_end_ohm_per_m",
                                                  "r_dc_high_end_ohm_per_m"))
    r_dc = _spread([lo_t / base - 1.0, hi_t / base - 1.0]) if base > 0 else (0.0, 0.0)
    lossy = [r for r in rows if r.alpha_c_np_per_m is not None]
    c_base = total("alpha_c_np_per_m", lossy) if lossy else 0.0
    conductor: Tuple[Optional[float], Optional[float]] = (None, None)
    if t_r_s is None:
        c_text = "conductor loss not estimated (no edge time; Task 2.8's estimate, R' ∝ √ρ when skin-limited)"
    elif c_base > 0:
        conductor = _spread([total("alpha_c_low_end_np_per_m", lossy) / c_base - 1.0,
                             total("alpha_c_high_end_np_per_m", lossy) / c_base - 1.0])
        c_text = (f"conductor loss -{_pct(conductor[0])}/+{_pct(conductor[1])} % (Σ α_c·l at f_k, Task 2.8: "
                  "α_c = (R' − R_dc)/(2 Z0), R' ∝ √ρ)")
    else:
        c_text = "conductor loss not estimated (" + ("; ".join(why_not[:3]) or "α_c is 0 at the value") + ")"
    left += why_not
    m_ = d.material
    return MaterialRange(
        key=d.key, what=d.what, value=m_.value, source=m_.source, citation=m_.citation, low=lo, high=hi,
        affects=R_DC, z_minus_pct=0.0, z_plus_pct=0.0, delay_minus_pct=0.0, delay_plus_pct=0.0,
        r_dc_minus_pct=r_dc[0], r_dc_plus_pct=r_dc[1], conductor_loss_minus_pct=conductor[0],
        conductor_loss_plus_pct=conductor[1], targets=d.targets, sections=tuple(rows),
        leg_delays_s=_leg_delays(rows), not_ranged=tuple(left), counts=zero,
        text=_text(d, R_DC, (0.0, 0.0), (0.0, 0.0),
                   f"R_dc and conductor loss move: R_dc -{_pct(r_dc[0])}/+{_pct(r_dc[1])} % at {temp_c:g} "
                   f"degC, {c_text}"))
