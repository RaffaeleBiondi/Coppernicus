"""Material sensitivity (spec D6, SI Task 4.1) and stackup variants (spec D9 stackup kind, SI Task 4.2).

Material ranges (:func:`material_ranges`, D6). A value the board does not give is a cited default
(:data:`coppernicus.engine.si.stackup.DEFAULTS`, source "default"), each with a typical range. Its effect
is estimated, not guessed: each default that a section's cut carries is varied ALONE to the low and to
the high end of its range, everything else fixed (the nominal segments of the channel's extraction,
their coupling windows and their cuts: the same geometry, hence the same mesh; the other materials at
their values), and the cut is extracted again (Task 1.5's extractor, through the cache). Per section the
line's Z0 = √(L00/C00) and delay at the value and at both ends; per channel "assumed X = v (default):
Z0 −a/+b % over lo-hi", a and b the largest fall and rise over the sections (computed from the extremes,
whatever the direction), and the delay range, the largest fall and rise of a leg's line delay (the sum
of its sections' delays; the pads', vias' and branches' regions are not lines). Not a worst case:
several defaults varied together can add.

- εr of a dielectric (sublayer) and of a solder mask: Z0 and delay, as above. A mask without thickness
  is not modelled by the extractor (air over that surface), so its εr has no range (Task 1.1's stackup
  warns about it).
- Loss tangent: the potentials, hence C, C0, L, Z0 and the delay, do not depend on tanδ (the extraction
  says so to round-off; the range shows Z0 −0/+0 %); only C_tand moves, which feeds only Task 2.8's
  dielectric-loss estimate: α_d = ω_k·C_tand,00·Z0/2 (``loss.loss_estimate``). The range is the change
  of the channel's Σ α_d·l, whose ratio does not depend on the knee f_k (α_d ∝ C_tand,00·Z0 at one
  f_k); with an edge time ``t_r_s`` each section's α_d at f_k is given too.
- Copper resistivity ρ20 and its temperature coefficient α: only R_dc moves (spec A2: R_dc = ρ(T)/A,
  ρ(T) = ρ20 (1 + α (T − 20 degC))), so no extraction: R_dc per section at the value and at both ends
  (at 20 degC α moves nothing).

Stackup variants (:func:`stackup_variant`, :func:`variant_board`, :func:`extract_variants`, D9). A
:class:`StackupVariant` is a named set of changes: the project's material overrides
(:class:`~coppernicus.engine.si.stackup.MaterialOverrides`: dielectric εr and tanδ, mask εr, copper ρ
and α), dielectric thicknesses (by the two copper layers a dielectric lies between, upper first) and
copper thicknesses (by layer name). Materials and dielectric thicknesses change the SI stackup
(:func:`stackup_variant`: values marked source "project" with the variant's name as citation; a
dielectric of several sublayers keeps their proportions). Thicknesses also change the GEOMETRY: a cut's
z comes from the board's copper positions, so a thickness changed only in the SI stackup would be
scaled back to the board's (Task 1.4 says so in a warning) and move nothing. :func:`variant_board`
re-stacks the board model with KiPI's public ``restack`` (as ``Board.with_copper_thickness`` does): every
z, hence every cut, follows. :func:`apply_variant` gives both, and :func:`extract_variants` extracts a
channel's legs per variant: the default coupling windows follow the new dielectric heights (30 × h,
Task 1.3), and for a thickness variant the net graphs are rebuilt on the variant board (a barrel's
length is the distance of its copper mid-planes) and each leg's path re-expressed on them, edge by edge.
The board file is never written. Never take the SI stackup of a variant board from its file
(``board_si_stackup``): that reads the nominal values; the variant's is :func:`stackup_variant`'s.

Cache (spec A3, "per-variant caches"). A cut's cache key holds its quantized geometry and its materials
(Task 1.4's cut key) with the extractor's settings and versions (Task 1.5), so every variant and every
range end has its own keys wherever it changes something, and identical cuts are shared across
variants: the key is the content, never a variant's name. Hits and misses are reported per variant
(:attr:`VariantExtraction.counts`) and per range end (:attr:`MaterialRange.counts`): ``solves``,
``cut_hits`` (cuts read from the cache), ``distinct_cuts``, and the cache's own counters over the run
(A9 probe look-ups included in ``memory_hits``, ``disk_hits`` and ``misses``; the probes solved in
``probes``). A second run of the same variants solves nothing: its cut hits are its distinct cuts.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Dict, List, Mapping, Optional, Sequence, Tuple, Union

from kipi.core.model.board import BoardSnapshot, CopperLayer
from kipi.core.model.stackup import restack, stack_order

from coppernicus.engine.board import Board, EngineError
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
    "material ranges (spec D6): each value with source 'default' that a section's cut carries is varied "
    "alone to the low and to the high end of its typical range, everything else fixed (the nominal "
    "segments, their coupling windows and cuts, hence the same mesh; the other materials at their "
    "values) and the cut extracted again; −a/+b is the largest fall and rise of Z0 over the sections, the "
    "delay's of a leg's line delay over the legs; not a worst case (several defaults varied together can "
    "add)",
    "the typical ranges are engineering judgement around the cited data: UNVERIFIED (D17)",
    "loss tangent: C, L, Z0 and the delay do not depend on it; its range is the change of the channel's "
    "Σ α_d·l, α_d = ω_k C_tand Z0 / 2 (Task 2.8; the ratio does not depend on f_k), with α_d at f_k when an "
    "edge time is given",
    "copper resistivity and temperature coefficient: only R_dc moves (R_dc = ρ(T)/A, ρ(T) = ρ20 (1 + α (T "
    "− 20 degC))): not re-extracted",
    "a solder mask without thickness is not modelled by the extractor, so its εr has no range",
)


# ====================================================================== stackup variants (Task 4.2)


@dataclass(frozen=True)
class StackupVariant:
    """A named stackup variant (module docstring): ``materials``, the project's overrides (the same as
    ``si.materials``); ``dielectric_thickness_mm``: ((upper copper, lower copper), mm) pairs, the
    dielectric's new total thickness (its sublayers keep their proportions); ``copper_thickness_mm``:
    (copper layer name, mm) pairs. A mapping is accepted for either thickness and kept as pairs. No
    change at all is the nominal case. Checked when applied (:func:`stackup_variant`,
    :func:`variant_board`), not here."""
    name: str
    materials: MaterialOverrides = field(default_factory=MaterialOverrides)
    dielectric_thickness_mm: Tuple[Tuple[Tuple[str, str], float], ...] = ()
    copper_thickness_mm: Tuple[Tuple[str, float], ...] = ()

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


def apply_variant(board: Union[Board, BoardSnapshot], stackup: SiStackup,
                  variant: StackupVariant) -> Tuple[BoardSnapshot, SiStackup]:
    """The variant's board model and SI stackup together (:func:`variant_board`, :func:`stackup_variant`),
    so that half a variant is never applied: pass both to the extraction, the discontinuities and the
    builder."""
    return variant_board(board, variant), stackup_variant(stackup, variant)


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


def describe(variant: StackupVariant) -> Tuple[str, ...]:
    """One line per change of ``variant`` and, for a thickness change, what follows from it."""
    out: List[str] = []
    m = variant.materials
    for d in m.dielectrics:
        for what, v in (("epsilon_r", d.epsilon_r), ("loss tangent", d.loss_tangent)):
            if v is not None:
                out.append(f"{variant.citation}: {what} of the dielectric between {d.between[0]} and "
                           f"{d.between[1]} = {v:g} (all its sublayers)")
    for what, v in (("solder mask epsilon_r (both sides)", m.solder_mask_epsilon_r),
                    ("copper resistivity at 20 degC", m.copper_resistivity_ohm_m),
                    ("copper temperature coefficient", m.copper_tempco_per_k)):
        if v is not None:
            out.append(f"{variant.citation}: {what} = {v:g}")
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
    """A channel's legs extracted under one variant (:func:`extract_variants`): the variant board model and
    SI stackup (what the discontinuities and the builder take for that variant), the legs, the counts
    summed over the legs (module docstring "Cache"), the variant's description and its new warnings (a
    value outside its typical range)."""
    variant: StackupVariant
    board: BoardSnapshot
    stackup: SiStackup
    legs: Tuple[VariantLeg, ...]
    counts: Dict[str, int]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]


def extract_variants(board: Union[Board, BoardSnapshot], legs: Sequence[Tuple[NetGraph, NetPath]],
                     reference_nets: ReferenceNets, stackup: SiStackup, variants: Sequence[StackupVariant], *,
                     window_mm: Optional[float] = None, settings: Optional[ExtractorSettings] = None,
                     cache: Optional[ExtractionCache] = None, workers: int = 1, t_r_s: Optional[float] = None,
                     waveform_error_pct_of_swing: float = DEFAULT_WAVEFORM_ERROR_PCT_OF_SWING
                     ) -> Tuple[VariantExtraction, ...]:
    """Each variant of ``variants`` (names unique) applied to ``board`` and ``stackup``
    (:func:`apply_variant`) and the channel's ``legs`` ((graph, path) of the nominal board, as
    ``extract_channel`` takes them) extracted under it, in order, through one ``cache`` (None: the
    default). A thickness variant rebuilds each leg's graph on its board and re-expresses the path on it
    (:func:`variant_path`). ``window_mm``: None follows each variant's own default window (30 × h); the
    other arguments are ``extract_channel``'s. The nominal case is the caller's own extraction (or a
    variant with no change). Raises ValueError for repeated names, :class:`EngineError` as
    :func:`apply_variant`, and what ``extract_channel`` raises."""
    names = [v.name for v in variants]
    twice = sorted(n for n in set(names) if names.count(n) > 1)
    if twice:
        raise ValueError(f"stackup variant names must be unique: {', '.join(twice)}")
    cache = default_cache() if cache is None else cache
    out: List[VariantExtraction] = []
    for v in variants:
        board_v, stack_v = apply_variant(board, stackup, v)
        got: List[VariantLeg] = []
        counts: Counter = Counter()
        for graph, path in legs:
            g, p = graph, path
            if v.geometry:
                g = net_graph(board_v, graph.net)
                p = variant_path(path, g)
            ext = extract_channel(board_v, g, p, reference_nets, stack_v, window_mm=window_mm,
                                  settings=settings, cache=cache, workers=workers, t_r_s=t_r_s,
                                  waveform_error_pct_of_swing=waveform_error_pct_of_swing)
            counts.update(ext.counts)
            got.append(VariantLeg(g, p, ext))
        new = tuple(w for w in stack_v.warnings if w not in stackup.warnings)
        out.append(VariantExtraction(v, board_v, stack_v, tuple(got), dict(counts), describe(v), new))
    return tuple(out)


# ====================================================================== material ranges (Task 4.1)


@dataclass(frozen=True)
class SectionRange:
    """One section (a segment of a leg's extraction) at a default's value and at both ends of its range:
    Z0 (the line's √(L00/C00)) and the segment's delay (s; τ per metre × its length); for a loss tangent
    C_tand,00 (F/m) and, with an edge time, α_d at f_k (Np/m); for the copper R_dc (ohm/m). The fields a
    range does not move hold the value's (Z0, delay of a copper range: not re-extracted) or None."""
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
    """The effect of one default over its typical range (module docstring). ``key`` names it for
    :func:`cut_with` ("epsilon_r:<band>", "loss_tangent:<band>", "solder_mask_epsilon_r:<mask layer>", a
    band being a dielectric's name, " sublayer i" added when it has several) or "copper_resistivity_ohm_m"
    / "copper_tempco_per_k"; ``what`` in words; ``value``, ``source``, ``citation`` and the range
    ``low``..``high`` as the stackup has them; ``affects``: :data:`Z0_DELAY`, :data:`LOSS` or
    :data:`R_DC`. The percentages are a fall (minus) and a rise (plus), both >= 0, from the value: Z0 over
    the sections, the delay over the legs' line delays (``leg_delays_s``: leg, at the value, at the low
    end, at the high end, s), the dielectric loss (Σ α_d·l) and R_dc over the channel; None where the range
    does not apply. ``sections``: per section; ``not_ranged``: the sections left out and why; ``counts``:
    per end ("low", "high"), the extraction's counts (module docstring "Cache"); ``text``: the one line
    for a report ("assumed X = v (default, range UNVERIFIED): Z0 −a/+b % over lo-hi, ...")."""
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
    sections: Tuple[SectionRange, ...] = ()
    leg_delays_s: Tuple[Tuple[int, float, float, float], ...] = ()
    not_ranged: Tuple[str, ...] = ()
    counts: Dict[str, Dict[str, int]] = field(default_factory=dict)
    text: str = ""

    @property
    def section_texts(self) -> Tuple[str, ...]:
        """One line per section: "assumed X = v (default): leg i segment j (a..b mm, layer): Z0 -a/+b %,
        delay -c/+d %" over this range (``text`` is the channel's)."""
        out = []
        for s in self.sections:
            (za, zb), (da, db) = s.z_pct, s.delay_pct
            out.append(f"assumed {self.what} = {self.value:g} ({self.source}): leg {s.leg} segment "
                       f"{s.segment} ({s.start_mm:.6g}..{s.end_mm:.6g} mm, {s.layer}): "
                       f"Z0 -{_pct(za)}/+{_pct(zb)} % over "
                       f"{self.low:g}-{self.high:g}, delay -{_pct(da)}/+{_pct(db)} %")
        return tuple(out)


@dataclass(frozen=True)
class _Default:
    key: str
    what: str
    material: Material
    kind: str               # "epsilon_r" | "loss_tangent" | "solder_mask_epsilon_r" | "rho" | "alpha"
    target: str = ""        # the band's name or the mask's layer


_BAND_KINDS = ("epsilon_r", "loss_tangent")
_MASK = "solder_mask_epsilon_r"


def band_name(dielectric: Dielectric, sublayer: int) -> str:
    """The name the cuts give the band of ``dielectric``'s ``sublayer`` (from 1): its name, with " sublayer
    i" when it has several (the rule of Task 1.4's bands, ``sections.dielectric_bands``)."""
    return dielectric.name + (f" sublayer {sublayer}" if len(dielectric.sublayers) > 1 else "")


def _defaults(stackup: SiStackup) -> List[_Default]:
    out: List[_Default] = []
    for d in stackup.dielectrics:
        for i, s in enumerate(d.sublayers, start=1):
            name = band_name(d, i)
            where = f"{d.name} ({d.between[0]} to {d.between[1]})" + (
                f" sublayer {i}" if len(d.sublayers) > 1 else "")
            for kind, m, words in (("epsilon_r", s.epsilon_r, "epsilon_r"),
                                   ("loss_tangent", s.loss_tangent, "loss tangent")):
                if m.source == DEFAULT:
                    out.append(_Default(f"{kind}:{name}", f"{words} of {where}", m, kind, name))
    for mask in (stackup.mask_top, stackup.mask_bottom):
        if mask is not None and mask.epsilon_r.source == DEFAULT:
            out.append(_Default(f"{_MASK}:{mask.layer}", f"solder mask epsilon_r of {mask.layer}",
                                mask.epsilon_r, _MASK, mask.layer))
    if stackup.copper_resistivity_ohm_m.source == DEFAULT:
        out.append(_Default("copper_resistivity_ohm_m", "copper resistivity at 20 degC (ohm m)",
                            stackup.copper_resistivity_ohm_m, "rho"))
    if stackup.copper_tempco_per_k.source == DEFAULT:
        out.append(_Default("copper_tempco_per_k", "copper temperature coefficient (1/K)",
                            stackup.copper_tempco_per_k, "alpha"))
    return out


def _parse(key: str) -> Tuple[str, str]:
    kind, sep, target = key.partition(":")
    if not sep or kind not in (*_BAND_KINDS, _MASK) or not target:
        raise ValueError(f"not a cut material key: {key!r} (epsilon_r:<band>, loss_tangent:<band> or "
                         "solder_mask_epsilon_r:<mask layer>)")
    return kind, target


def _uses(cut: Cut, kind: str, target: str) -> bool:
    if kind in _BAND_KINDS:
        return any(b.name == target for b in cut.dielectrics)
    return any(m.layer == target and m.thickness_mm is not None and m.thickness_mm > 0 for m in cut.masks)


def cut_with(cut: Cut, key: str, value: float) -> Cut:
    """``cut`` with one material set to ``value`` (``key`` as :attr:`MaterialRange.key`): the band's εr or
    tanδ, or the mask's εr; everything else the same (a new cut, hence a new key when the value differs).
    Raises ValueError for a key that names no band or mask of the cut."""
    kind, target = _parse(key)
    if kind in _BAND_KINDS:
        if not any(b.name == target for b in cut.dielectrics):
            raise ValueError(f"the cut has no dielectric band {target!r}")
        bands = tuple(replace(b, **{kind: float(value)}) if b.name == target else b for b in cut.dielectrics)
        return Cut(cut.signal, cut.copper, bands, cut.window_mm, cut.masks)
    if not any(m.layer == target for m in cut.masks):
        raise ValueError(f"the cut has no solder mask {target!r}")
    masks = tuple(replace(m, epsilon_r=float(value)) if m.layer == target else m for m in cut.masks)
    return Cut(cut.signal, cut.copper, cut.dielectrics, cut.window_mm, masks)


def _pct(x: float) -> str:
    return "0" if abs(x) < TEXT_ZERO_PCT else f"{x:.2g}"


def _spread(changes: Sequence[float]) -> Tuple[float, float]:
    """(fall, rise) in % from relative changes, each >= 0 (from the extremes, whatever the direction)."""
    lowest, highest = min([0.0, *changes]), max([0.0, *changes])
    return -100.0 * lowest + 0.0, 100.0 * highest + 0.0


def _seg_label(leg: int, s: LineSegment) -> str:
    return f"leg {leg} segment {s.index} ({s.start_mm:.6g}..{s.end_mm:.6g} mm)"


def _zero_counts() -> Dict[str, int]:
    return {"solves": 0, "cut_hits": 0, "distinct_cuts": 0, "memory_hits": 0, "disk_hits": 0, "misses": 0}


def _leg_delays(rows: Sequence[SectionRange]) -> Tuple[Tuple[int, float, float, float], ...]:
    out = []
    for leg in sorted({r.leg for r in rows}):
        mine = [r for r in rows if r.leg == leg]
        out.append((leg, math.fsum(r.delay_s for r in mine), math.fsum(r.delay_low_end_s for r in mine),
                    math.fsum(r.delay_high_end_s for r in mine)))
    return tuple(out)


def _text(d: _Default, affects: str, z: Tuple[float, float], delay: Tuple[float, float],
          extra: Optional[Tuple[str, Tuple[float, float], str]] = None) -> str:
    """The range's line: "assumed X = v (default, range UNVERIFIED): Z0 -a/+b % over lo-hi, delay -c/+d %",
    or for a loss tangent or the copper, the quantity it moves after Z0 ("; R_dc -a/+b % at 20 degC")."""
    m = d.material
    lo, hi = m.typical_range
    text = (f"assumed {d.what} = {m.value:g} ({m.source}, range UNVERIFIED): "
            f"Z0 -{_pct(z[0])}/+{_pct(z[1])} % over {lo:g}-{hi:g}")
    if affects == Z0_DELAY or extra is None:
        return text + f", delay -{_pct(delay[0])}/+{_pct(delay[1])} %"
    why = ("Z0 and delay do not depend on it" if affects == LOSS else
           "not re-extracted: Z0 and delay do not depend on it")
    words, (a, b), suffix = extra
    return text + f" ({why}); {words} -{_pct(a)}/+{_pct(b)} %{suffix}"


def material_ranges(extractions: Union[ChannelExtraction, Sequence[ChannelExtraction]], stackup: SiStackup,
                    *, temp_c: float, t_r_s: Optional[float] = None,
                    settings: Optional[ExtractorSettings] = None, cache: Optional[ExtractionCache] = None,
                    workers: int = 1) -> List[MaterialRange]:
    """The range of every default of ``stackup`` (source "default") that the sections of ``extractions``
    use (a channel's legs, in order, or one leg), each varied alone to the ends of its typical range on the
    nominal cuts (module docstring), in the stackup's order (dielectrics, masks, copper). ``stackup``: the
    SI stackup the legs were extracted with (the project's overrides applied). ``temp_c``: the copper's
    temperature (degC) for R_dc; ``t_r_s``: the edge's 0-100 % ramp (s), for α_d at f_k (None: the loss
    range as a ratio only); ``settings``: the legs' own by default (they must agree); ``cache``: None, the
    default cache; ``workers``: processes for the uncached cuts. A segment without a Z (not extracted, no
    reference) is left out and listed in each range's ``not_ranged``; a default that only such segments
    use is still listed, with no percentage (None, never 0) and a "not ranged" text saying why. Raises
    ValueError for no leg, legs
    of different settings without ``settings``, a non-finite ``temp_c`` or a non-positive ``t_r_s``."""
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
    for d in _defaults(stackup):
        if d.kind in ("rho", "alpha"):
            if segs or no_z:
                out.append(_copper_range(d, stackup, segs, skipped, temp_c, settings))
            continue
        used = [(li, s) for li, s in segs if _uses(s.cut, d.kind, d.target)]   # type: ignore[arg-type]
        if used:
            out.append(_cut_range(d, stackup, used, skipped, temp_c, t_r_s, settings, cache, workers))
        elif any(_uses(s.cut, d.kind, d.target) for _, s in no_z):            # type: ignore[arg-type]
            out.append(_unranged(d, LOSS if d.kind == "loss_tangent" else Z0_DELAY, skipped,
                                 {"low": _zero_counts(), "high": _zero_counts()}))
    return out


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
        not_ranged=tuple(left), counts=counts,
        text=(f"assumed {d.what} = {m.value:g} ({m.source}, range UNVERIFIED): not ranged over {lo:g}-{hi:g} "
              f"({why or 'no section'})"))


def _cut_range(d: _Default, stackup: SiStackup, used: Sequence[Tuple[int, LineSegment]],
               skipped: Sequence[str], temp_c: float, t_r_s: Optional[float], settings: ExtractorSettings,
               cache: ExtractionCache, workers: int) -> MaterialRange:
    """A band's or a mask's range: the used cuts extracted again at both ends (module docstring)."""
    lo, hi = d.material.typical_range
    ends: Dict[str, Tuple[Dict[str, Cut], Dict[str, CutExtraction], Dict[str, int]]] = {}
    for end, v in (("low", lo), ("high", hi)):
        varied: Dict[str, Cut] = {}
        for _, s in used:
            varied.setdefault(s.cut.key, cut_with(s.cut, d.key, v))           # type: ignore[union-attr]
        batch = extract_cuts(list(varied.values()), settings, cache=cache, workers=workers)
        ends[end] = (varied, batch.extractions, dict(batch.counts))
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
            got[end] = (cut, done.get(cut.key))
        bad = [end for end, (_, x) in got.items() if x is None or x.z_line_ohm is None]
        if bad:
            left.append(f"{_seg_label(li, s)}: not extracted at the {' and '.join(bad)} end")
            continue
        (cut_lo, x_lo), (cut_hi, x_hi) = got["low"], got["high"]
        m = s.length_mm * 1e-3
        row = dict(leg=li, segment=s.index, start_mm=s.start_mm, end_mm=s.end_mm, layer=s.layer,
                   z_ohm=e.z_line_ohm, z_low_end_ohm=x_lo.z_line_ohm, z_high_end_ohm=x_hi.z_line_ohm,
                   delay_s=e.delay_s_per_m * m, delay_low_end_s=x_lo.delay_s_per_m * m,
                   delay_high_end_s=x_hi.delay_s_per_m * m)
        if loss:
            row.update(c_tand_f_per_m=float(e.c_tand_f_per_m[0, 0]),
                       c_tand_low_end_f_per_m=float(x_lo.c_tand_f_per_m[0, 0]),
                       c_tand_high_end_f_per_m=float(x_hi.c_tand_f_per_m[0, 0]))
            if t_r_s is not None:
                try:
                    row.update(alpha_d_np_per_m=alpha(s.cut, e),           # type: ignore[arg-type]
                               alpha_d_low_end_np_per_m=alpha(cut_lo, x_lo),
                               alpha_d_high_end_np_per_m=alpha(cut_hi, x_hi))
                except ValueError as err:
                    left.append(f"{_seg_label(li, s)}: no α_d at f_k ({err})")
        rows.append(SectionRange(**row))
    if not rows:
        return _unranged(d, affects, left, {end: c for end, (_, _, c) in ends.items()})
    z = _spread([x / r.z_ohm - 1.0 for r in rows for x in (r.z_low_end_ohm, r.z_high_end_ohm)])
    legs = _leg_delays(rows)
    delay = _spread([x / t - 1.0 for _, t, a, b in legs for x in (a, b) if t > 0])
    extra: Optional[Tuple[str, Tuple[float, float], str]] = None
    loss_spread: Tuple[Optional[float], Optional[float]] = (None, None)
    if loss:
        # Σ α_d·l ∝ Σ C_tand,00·Z0·l at one f_k: the ratio needs no f_k
        def total(c: str, z_attr: str) -> float:
            return math.fsum(getattr(r, c) * getattr(r, z_attr) * (r.end_mm - r.start_mm) for r in rows)
        base = total("c_tand_f_per_m", "z_ohm")
        lo_t = total("c_tand_low_end_f_per_m", "z_low_end_ohm")
        hi_t = total("c_tand_high_end_f_per_m", "z_high_end_ohm")
        loss_spread = _spread([lo_t / base - 1.0, hi_t / base - 1.0]) if base > 0 else (None, None)
        extra = ("dielectric loss", loss_spread if base > 0 else (0.0, 0.0), " (Σ α_d·l)")
    m_ = d.material
    return MaterialRange(
        key=d.key, what=d.what, value=m_.value, source=m_.source, citation=m_.citation, low=lo, high=hi,
        affects=affects, z_minus_pct=z[0], z_plus_pct=z[1], delay_minus_pct=delay[0], delay_plus_pct=delay[1],
        loss_minus_pct=loss_spread[0], loss_plus_pct=loss_spread[1], sections=tuple(rows), leg_delays_s=legs,
        not_ranged=tuple(left), counts={end: c for end, (_, _, c) in ends.items()},
        text=_text(d, affects, z, delay, extra))


def _copper_range(d: _Default, stackup: SiStackup, segs: Sequence[Tuple[int, LineSegment]],
                  skipped: Sequence[str], temp_c: float, settings: ExtractorSettings) -> MaterialRange:
    """ρ20's or α's range: R_dc = ρ(T)/A per section at the value and at both ends; no extraction."""
    lo, hi = d.material.typical_range
    attr = "copper_resistivity_ohm_m" if d.kind == "rho" else "copper_tempco_per_k"

    def rho(x: float) -> float:
        return replace(stackup, **{attr: replace(d.material, value=float(x))}).copper_resistivity_at(temp_c)

    r0, r_lo, r_hi = rho(d.material.value), rho(lo), rho(hi)
    rows: List[SectionRange] = []
    left = list(skipped)
    for li, s in segs:
        e = s.extraction
        try:
            section = cut_cross_section(s.cut, settings).section                 # type: ignore[arg-type]
            r_dc = [r_dc_ohm_per_m(section, r) for r in (r0, r_lo, r_hi)]
        except ValueError as err:
            left.append(f"{_seg_label(li, s)}: no R_dc ({err})")
            continue
        t = e.delay_s_per_m * s.length_mm * 1e-3
        rows.append(SectionRange(li, s.index, s.start_mm, s.end_mm, s.layer, e.z_line_ohm, e.z_line_ohm,
                                 e.z_line_ohm, t, t, t, r_dc_ohm_per_m=r_dc[0],
                                 r_dc_low_end_ohm_per_m=r_dc[1], r_dc_high_end_ohm_per_m=r_dc[2]))
    if not rows:
        return _unranged(d, R_DC, left, {"low": _zero_counts(), "high": _zero_counts()})

    def total(attr: str) -> float:
        return math.fsum(getattr(r, attr) * (r.end_mm - r.start_mm) for r in rows)
    base, lo_t, hi_t = (total(a) for a in ("r_dc_ohm_per_m", "r_dc_low_end_ohm_per_m",
                                          "r_dc_high_end_ohm_per_m"))
    r_dc = _spread([lo_t / base - 1.0, hi_t / base - 1.0]) if base > 0 else (0.0, 0.0)
    zero = (0.0, 0.0)
    m_ = d.material
    return MaterialRange(
        key=d.key, what=d.what, value=m_.value, source=m_.source, citation=m_.citation, low=lo, high=hi,
        affects=R_DC, z_minus_pct=0.0, z_plus_pct=0.0, delay_minus_pct=0.0, delay_plus_pct=0.0,
        r_dc_minus_pct=r_dc[0], r_dc_plus_pct=r_dc[1], sections=tuple(rows), leg_delays_s=_leg_delays(rows),
        not_ranged=tuple(left), counts={"low": _zero_counts(), "high": _zero_counts()},
        text=_text(d, R_DC, zero, zero, ("R_dc", r_dc, f" at {temp_c:g} degC")))
