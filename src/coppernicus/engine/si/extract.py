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
(Task 1.3: 30 × the nearest dielectric height) or the caller's, and is doubled, while its doubled
window stays within ``max_window_factor`` × that (the cap), while one of these holds anywhere along it
(each checked with the doubled window's cuts): neighbour or floating copper
is cut by the window's edge; the doubled cut brings reference copper to a side wall where the cut at
the window has none (otherwise a reference that reaches no side wall is judged by Task 0.3b's decay
test, "weak reference"; coordinator ruling 2026-12-03); copper of another net (or floating) lies in
the doubled window beyond the window and its near-end coupling into the line is at or above
``kb_limit`` (1e-3). That coupling is probed by one solve of the doubled cut on the coarsest mesh level
(4h), the copper beyond the window a conductor of the matrix (refined like the line), the other nets'
copper at 0 V (the Maxwell matrix's definition), floating islands inside the window charge-neutral as
in the extraction (one the doubled window cuts held at 0 V, as there): Kb_n of the formula above
(floating copper beyond is probed as if it were a net: a conservative proxy for a charge-neutral
island). The window used, why it grew, and the largest Kb beyond it (the next neighbour) are reported
per segment. The cap (owner ruling 2026-12-04) is a run-time bound, not a physical one: each doubling
walks the whole path at a wider window, and on a real board the walk at 4 × took 21-47 s against
86-604 s at 8 × (the default, :data:`DEFAULT_MAX_WINDOW_FACTOR`, is the largest window whose walk that
measurement kept under a minute). No window beyond the cap is walked or probed: a section whose window
reaches the cap (it grew because a reason held below it; or the cap is its starting window, below 2 ×)
stops there: the reason that needs no doubled cut (copper cut by the window's edge, from the cuts at
the window) is evaluated and, holding, is a ``window_cap`` issue as before; the coupling of copper
beyond the cap and reference copper reaching beyond it are not checked (``next_neighbour`` None, never
a Kb of 0). It is flagged (``window_capped``, the reason "capped at ...") and counted
(``counts["window_capped_sections"]``); the not-checked coupling blocks nothing by itself.

Non-uniform sections (Task 1.4 gives their cuts at both ends and the middle). A piece's constants are
its middle cut's; its variation e_var = max over its two ends of |Z_end − Z_mid|/Z_mid and
|τ_end − τ_mid|/τ_mid (a bound on the deviation along the piece when Z and τ vary monotonically
between the cuts; a bump between them is not seen) is added to the middle cut's error estimate. A
piece is split at its middle while e_var exceeds ``variation_share`` × the target (half: the rest is
left for the cut's own estimate), down to ``max_subdivision_depth`` halvings and pieces of at least
``min_segment_mm`` (2 × that to split); a piece left above it is reported (not within the target).
A variation that cannot be measured (the middle cut has a Z, an end cut failed to extract or has no
reference: the reference ends along the piece) is unknown, never 0 (M1 review A ruling): the piece is
split once more when the depth and length limits allow it, a half then measurable goes on by the rule
above, and a piece still unknown is blocked (not within the target, no reliable estimate) with a
``variation_unmeasured`` issue naming its section and why. A piece whose middle cut failed or has no
reference is blocked as such (``not_extracted``, ``no_reference``) and not split.

Blocking: a segment is never within the target while something blocks it (``LineSegment.blocking``):
not extracted, no reference in its cut, copper held at 0 V coupling at or above the limit, coupling
beyond the largest window, an unchecked window, an unmeasured variation, or a section that Task 1.4
finds without a confirmed reference on its layer (the solver may still refer the line to copper of a
net not confirmed there: a Z, but not the user's reference).

Error display: an estimate that is not reliable is not a bound and is shown as "no reliable
estimate", never bare; a reliable one carries its validation scope
(:data:`~coppernicus.engine.si.xsection_accuracy.VALIDATED_ESTIMATE_FACTOR`, the S1 rerun of the Step F
review: the line-scoped estimate ≥ 0.626 × the true error over the reliable results of 966 coarse
extractions of 9 LordOfTheOhms cuts, unmasked rectangles and trapezoids, single and coupled, the truth
being the same box's discretisation; masks, floating copper and cuts with more than one neighbour lie
outside those cuts).

Cache. Every cut's extraction is stored by a SHA-256 key of: this module's version, Coppernicus's
version, the mesher and its version, Task 1.4's cut key (quantized geometry, roles, nets other than
the line's, materials, masks) and the extractor settings that change the solve (etch, mesh, error
control); in memory and as JSON in the user cache dir (``COPPERNICUS_CACHE_DIR`` redirects it); a
corrupt or unreadable entry, or one of the wrong shape or types, is a miss. The line's net label is not
in the key: a hit carries the current one. The cut key is shared by a cut and its mirror image (a path
and its reverse), so every cut is solved in the orientation its key stands for (``Cut.oriented``:
:func:`cut_cross_section` mirrors it, with a probe's window, when the key is the mirror's form; a
probe's key holds its window in that orientation): the mesh is not mirror-invariant, and a result
must not depend on which image a cache or a batch met first. Stored entries (``box_mm``, the
floating islands' numbers) are in the key's orientation. Both copies are bounded by bytes of the
entries' JSON: the disk copy by :data:`CACHE_MAX_BYTES` (past it, it drops the entries least recently
written or read, down to :data:`CACHE_PRUNE_FRACTION` of the bound), the memory copy by
:data:`CACHE_MEMORY_MAX_BYTES`, a quarter of that (it drops the least recently stored or read entry
until it is within its bound: an LRU; its Python objects take about 2.2 x their JSON, so about 140 MiB
when full).

Electrically short pieces (``t_r_s`` given, Q13 of the SI plan's part 2). A non-uniform piece of
Task 1.4 whose delay τ (its middle cut's delay per metre × its length) gives 2τ/t_r ≤ ε/2 (ε the
waveform error budget as a fraction of the swing) reflects at most ε/2 of the swing whatever its
impedance (the peak first-order reflection |Γ|·2τ/t_r of a linear ramp of 0-100 % time t_r, with
|Γ| ≤ 1): its impedance does not need the extraction target. A maximal run of adjacent such pieces
must also meet the bound as a whole, with the sum of their delays (their reflections can add
coherently: the worst case); otherwise its pieces are subdivided as without ``t_r_s`` (an issue says
so). A short piece is extracted at its middle cut only, not subdivided, and flagged
(``electrically_short``) with that cut's estimate; its variation along it is not measured, so it is
never within the target. Task 2.1 merges such pieces into a neighbour. ``t_r_s`` is the 0-100 % ramp
time: a measured 20-80 % or 10-90 % time converts with :func:`ramp_time_0_100_s`. Without ``t_r_s``
nothing changes.

Accuracy target (0.6.x Task 3.2, ``ExtractorSettings.target_pct``, 5 % only). After the walk and the
relevance distance (at 0.1 %), every piece gets an 8h profile (its start, middle and end cuts; Simpson on
L and C where it is not uniform; split while it varies by more than 1 %). Neighbouring pieces on the same
layer, width, window and references are joined into cells that close when their delay would pass
``SEGMENTATION_FRACTION`` × t_r, or their averaging bound Σ|ln(Z_i/Z̄)|·τ_i/t_r would pass β =
``CELL_BETA_SHARE`` × the waveform budget; a cell never splits a piece (so a single long piece may be
longer than that). Each section's window is decided for the whole section, as at the full level, at the cuts
of all its pieces (no path walk at 2x / 4x); a cell whose pieces' sections settle at different windows is
split there. Where copper beyond the starting window may change the line's Z (a window narrower than its
layer's default, or a cut whose reference reaches no side wall), the section takes the quick level's walk
instead, which sees where that copper starts and ends. A cell's value is its pieces' L and C
summed, calibrated by quick solves of its representatives (every piece up to ``CELL_REPS``; else the
lowest, median and highest by profile Z, and the lowest and highest 4h / 8h ratio where these are others);
a short cell takes the calibration of its situation instead, but only where its cuts are like the
situation's own (``SITUATION_LEVEL``);
with a stated error (``CellInfo``): their quick estimate + the ratios' spread + the 8h noise + the pieces'
variation + the relevance threshold. A Z0 limit judges the cell's average ± that error; its pieces'
extremes are shown, never judged. A cell is split around a piece whose representative has no reliable
estimate, and a piece without a profile at a grown window is a cell of its own. The channel's waveform term
2·B (B: the two largest cell terms, each its ε·τ/t_r plus its pieces' own (variation/2)·τ_i/t_r) is in
``ChannelExtraction.target``: one passage of one edge. What the driver, the loads and the branches send back
is not known here: :mod:`coppernicus.engine.si.segmentation` computes it on the built channel. Without
``t_r_s`` no cell is cut: the quick level runs, judged against the target, and says so
(:func:`target_fallback_text`; never a default edge).
"""

from __future__ import annotations

import hashlib
import json
import math
import multiprocessing
import multiprocessing.context
import os
import re
import stat
import sys
import tempfile
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple, Union

import numpy as np
import shapely
from kipi.core.model.board import BoardSnapshot
from scipy.constants import epsilon_0, mu_0

import coppernicus
from coppernicus.engine.board import Board
from coppernicus.engine.meshing import session as mesher_session
from coppernicus.engine.si.coupling_error import BOX_SHARE_LIMIT
from coppernicus.engine.si.loss import (
    SkinFactor,
    SkinNotApplicable,
    quick_skin_factor_of_section,
    skin_factor,
    skin_factor_of_section,
)
from coppernicus.engine.si.memory_budget import memory_budget
from coppernicus.engine.si.sections import (
    EVENT_TOL_MM,
    GRID_MM,
    ROLE_FLOATING,
    ROLE_NEIGHBOUR,
    Boundary,
    Cancel,
    ChannelSections,
    Cut,
    CutCopper,
    PathCutter,
    ReferenceNets,
    Region,
    Section,
    SectionIssue,
    Spans,
    check_cancelled,
    line_heights,
)
from coppernicus.engine.si.skin_situations import vacuum_cut
from coppernicus.engine.si.solve_memory import cut_bytes, skin_bytes
from coppernicus.engine.si.stackup import DEFAULT_WINDOW_H_FACTOR, SiStackup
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
    CrossSectionMeshError,
    DomainBox,
    MeshSettings,
    PolygonShape,
    resolved,
    solve,
)
from coppernicus.engine.si.xsection_accuracy import (
    HELD_PREFIX,
    LEVEL_RATIO,
    VALIDATED_ESTIMATE_FACTOR,
    ErrorControl,
    PairModes,
)
from coppernicus.engine.si.xsection_accuracy import extract as extract_section
from coppernicus.engine.solve import Cancelled

#: Bumped whenever this module's results change for the same inputs (it is in every cache key).
#: si-extract-4 (Task sectmerge): the line's Z, delay, εeff and estimate are line-scoped
#: (:data:`_LINE_SCOPED`), the stored extraction gains ``matrix_estimate_pct`` /
#: ``matrix_estimate_reliable``, and a cut the mesher refuses is solved once more on the 1 nm grid; new
#: entry kinds "d_rel" and "2h". si-extract-5 (fix wave FX-E): a line-scoped cut's warnings are the line's
#: own (the matrices' estimate said as information), its assumptions state the line-scoped rule, the weak-
#: reference wording, a quick cut keeps its 4h solve's warnings. si-extract-6 (FX-E, Step F review S1): the
#: stored assumptions carry the validated estimate factor of the line-scoped rerun (0.626, was 0.648).
EXTRACTOR_VERSION = "si-extract-6"
#: The near-end coupling below which copper beyond the window is negligible (spec A9).
DEFAULT_KB_LIMIT = 1e-3
#: The window grows by doubling up to this factor × its default (the cap: no wider window is walked).
#: A run-time bound, not a physical one: the largest window whose walk a real-board measurement kept
#: under a minute (21-47 s per walk at 4 ×, against 86-604 s at 8 ×; module docstring).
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
#: The section-merging path (internal): when False, the extraction takes the path as it was before it
#: (every probe of a growth round solved, no pruning, merging or held far copper), kept for the
#: equivalence gates (tests/test_si_sectmerge.py). Not an option.
_SECTMERGE = True
#: The line-scoped estimate (internal, Task sectmerge (b)): a cut's line Z, delay, εeff and estimate from
#: the line's own extrapolation (:class:`~coppernicus.engine.si.xsection_accuracy.LineExtrapolation`: the
#: line's own measured orders, so that other conductors' convergence does not set the order applied to the
#: line's); False: from the matrices, as before (kept for the equivalence gates). One conductor: the same
#: numbers either way. The matrices' own estimate stays in ``matrix_estimate_pct`` (information, not judged).
_LINE_SCOPED = True
#: The relevance threshold (%, section merging): the spread of the line's Z and delay between the two
#: extremes of copper beyond a lateral distance d from its edge (every copper layer of the situation's cuts
#: filled with 0 V copper beyond d: the most capacitance; every plane cut at d: the least). Capacitance is
#: monotone in grounded copper and floating or matrix copper lies between absent and grounded, so copper
#: beyond d_rel, whatever it is, moves Z by at most this (delay is not bounded this way: the gates check it).
#: 1/5 of the 0.1 % merge tolerance; at the noise floor of two full extractions (0.01-0.03 %), hence the grid
#: check.
D_REL_THRESHOLD_PCT = 0.02
#: The distances from the line's edge at which the spread is solved, × h (the layer's default window /
#: DEFAULT_WINDOW_H_FACTOR: the smallest dielectric gap next to the layer). Measured d_rel on the synthetic
#: boards: about 12 h (microstrip) and 3 h (stripline).
D_REL_GRID_H = (2.0, 3.0, 5.0, 8.0, 12.0, 16.0, 20.0)
#: The net names of the d_rel cuts (the line and the 0 V copper): constant, so that one layer situation's
#: cuts share their cache entries across nets and channels.
D_REL_LINE_NET = "line (d_rel)"
D_REL_ZERO_NET = "0 V (d_rel)"
#: The merge tolerance (%, section merging): adjacent pieces whose Z and delay per unit length agree
#: within it share one full extraction. 1/5 of the 0.5 % extraction target (the owner's, 2026-12-04); the
#: project option ``si.options.merge_tolerance_pct`` replaces it.
MERGE_TOL_PCT = 0.1
#: The 2h level's noise (%): two cuts that differ only far from the line (or mirror images) differ at 2h
#: by up to this beyond their converged difference. Measured on the synthetic dense board (366 pairs, the
#: largest 0.052 %), rounded up so that it covers its own evidence (Step F review M2; it was 0.05). The merge
#: band is MERGE_TOL − D_REL_THRESHOLD − this (0.02 % at the default 0.1 % tolerance).
COARSE_NOISE_PCT = 0.06
#: The level the merge compares (the full extraction's 2h level: the finest × 2).
COARSE_REFINEMENT = 0.5
#: The coarse levels a merge or a material range may compare, by name: the refinement of the finest mesh.
COARSE_LEVELS = {"2h": 0.5, "4h": 0.25, "8h": 0.125}
#: The 4h level's noise (%), measured as COARSE_NOISE_PCT was: the same 366 mirror pairs of the synthetic
#: dense board (tests/test_si_sections_batch.py's dense_board, every asymmetric cut at the default window
#: solved in both orientations), each solved on the 4h mesh: |ΔZ| median 0.025 %, p90 0.058 %, the largest
#: 0.130 % (delay at most 0.038 %; the same run gave 0.052 % at 2h, as before), rounded up so that it covers
#: its own evidence. The quick level's merge band is QUICK_MERGE_TOL_PCT − D_REL_THRESHOLD_PCT − this.
COARSE_4H_NOISE_PCT = 0.15
#: The quick level's merge tolerance (%, owner ruling 2026-12-07): 1/5 of the quick level's default 5 %
#: target, as the full level's 0.1 % is 1/5 of its 0.5 %. A constant, not an option: quick's extraction never
#: depends on ``quick_error_pct`` (nor on ``merge_tolerance_pct``, the full level's).
QUICK_MERGE_TOL_PCT = 1.0
#: The quick level's subdivision limit (%, owner ruling 2026-12-07): a non-uniform piece is split while its
#: variation exceeds this. A constant (not tied to ``quick_error_pct``: the extraction does not depend on the
#: judgement's target); the full level's limit stays ``variation_share`` × ``extraction_error_pct``.
QUICK_VARIATION_LIMIT_PCT = 1.0
#: The quantum (mm) of the copper positions compared by pruning (0.1 µm: a shift below it moves Z by far
#: less than D_REL_THRESHOLD).
NEAR_QUANTUM_MM = 1e-4
#: The section boundaries a join or merge may cross (no discontinuity: not a pad, via, branch, copper
#: region or open end).
JOINABLE = ("joint", "cut")
#: The far hold (Task sectmerge; a departure from spec A2, stated in the per-channel warning): in the final
#: cuts of a section whose coupling window grew to one of these multiples of its default (its window class,
#: the nearest octave), a neighbour net or a floating island all of whose copper in the cut lies beyond the
#: relevance distance d_rel of the line, none of it cut by the window, is held at 0 V whole (a reference)
#: instead of being a matrix conductor (:func:`held_far`; a net with copper on both sides of d_rel is never
#: split, Step F review C1): far fewer right-hand sides and a mesh graded beyond d_rel. Its coupling Kb is
#: still reported. The classes are the ones whose held vs unheld line constants met |ΔZ|, |Δdelay| ≤
#: HOLD_BOUND_PCT, and ΔZ within the measured same-mesh scatter (+0.0053 %), on every sampled cut whose
#: unheld base was solved, with the line's own extrapolation order (rechecked with the whole-net hold); a
#: class not sampled (a wider window, with a raised cap) is not held. (): no hold.
HOLD_WINDOW_FACTORS: Tuple[float, ...] = (4.0,)
#: The net prefix of held far copper (its conductor is "reference:far:NET").
FAR_PREFIX = "far:"
#: The far hold's bound on the line's Z and delay (%): the criterion it was accepted on.
HOLD_BOUND_PCT = 0.05


def hold_text() -> str:
    """The far hold's assumption (its departure from spec A2 and its bound)."""
    return ("far hold (Task sectmerge; a departure from spec A2, where every other net's copper in the "
            "coupling window is a matrix conductor): in the final cuts of a section whose window grew to "
            f"{hold_factors_text()} × its default (the window classes it was accepted on; a wider window, "
            "with a raised cap, is not held), other-net copper (a neighbour net or a floating island, held "
            "whole or not at all: every rectangle of it in the cut) lying wholly beyond the relevance "
            "distance d_rel of the line and not cut by the window is held at 0 V (a reference "
            "\"reference:far:NET\"); its coupling Kb is still reported. Bound: the line's capacitances "
            "with a whole conductor at 0 V instead of free lie between the copper absent and at 0 V, "
            "and d_rel bounds that: filling or emptying 0 V copper beyond it changes Z and delay by at most "
            f"{D_REL_THRESHOLD_PCT:g} %; with the mesh noise, {HOLD_BOUND_PCT:g} % (the criterion the hold "
            "was accepted on, per window class, with the line's own extrapolation order), added to the "
            "estimate of every segment with a held cut (start, middle or end)")


#: The quick level (opt-in ``ExtractorSettings.quick``): per cut, solves on the 4h and 2h meshes of the full
#: extraction's sequence, the 2h values as they come (no Richardson extrapolation, no box check, no skin
#: factor). Its per-cut estimate: the 4h → 2h change of the line's Z and delay × QUICK_FACTOR, the error left
#: at 2h when the convergence is monotone with an order of at least the extraction's floor (0.5):
#: |v_2h − v_full| = |v_4h − v_2h| / (2^p − 1) ≤ |v_4h − v_2h| / (√2 − 1). Coordinator ruling 2026-12-05
#: (it replaces a constant bound).
QUICK_FACTOR = 1.0 / (2.0 ** 0.5 - 1.0)
#: The quick level's own target (owner ruling 2026-12-05; ``ExtractorSettings.quick_error_pct``, the project's
#: ``si.options.quick_error_pct``): half the usual ±10 % controlled-impedance fabrication tolerance, for
#: exploring and comparing variants, not for sign-off near a limit (the full level, 0.5 %, is the reference
#: there). At most QUICK_TARGET_MAX_PCT: a target above that tolerance says nothing about the line. A
#: judgement only: never in a cache key, and quick's extraction (its subdivision included) never depends on
#: it.
QUICK_TARGET_PCT = 5.0
QUICK_TARGET_MAX_PCT = 10.0
#: The text of a quick cut's estimate and of its warning.
QUICK_TEXT = ("quick level: solves on the 4h and 2h meshes, the 2h values as they come (no extrapolation, no "
              f"box check, no skin factor); each cut's estimate is its 4h → 2h change × {QUICK_FACTOR:.3g} = "
              "1/(2^0.5 − 1) (the error left at 2h when the convergence is monotone with an order of at "
              "least the extraction's floor 0.5)")
#: What backs the quick estimate (ruling 2026-12-05), for the warning: synthetic and run-time statements only.
QUICK_EVIDENCE = ("each section's own estimate is its bound: it covered the full extraction's value on "
                  "every cut of the synthetic test boards and of the Task 0.3 reference cases, and on every "
                  "cut of a private sample (checked privately); it is pessimistic, about 5 to 6 × the "
                  "actual error (median)")
#: The super quick level (opt-in ``ExtractorSettings.super_quick``, owner ruling 2026-12-07): per cut, solves
#: on the 8h and 4h meshes of the full extraction's sequence, the 4h values as they come; each cut's estimate
#: the 8h → 4h change × QUICK_FACTOR (the same rule one level coarser); one fixed window per layer (the
#: default: the window d_rel was measured in), no growth, no coupling probe, no far hold; d_rel at
#: SUPER_QUICK_D_REL_THRESHOLD_PCT (the same full-accuracy relevance solves, read from the cache when another
#: level ran them); the merge on the 8h mesh (SUPER_QUICK_MERGE_TOL_PCT, COARSE_8H_NOISE_PCT); at most
#: SUPER_QUICK_MAX_SUBDIVISION_DEPTH halving; no material ranges. No verdict: every value is indicative
#: (signal_integrity.SUPER_QUICK_DISCLAIMER).
SUPER_QUICK_TEXT = ("super quick level: solves on the 8h and 4h meshes at a fixed window, the 4h values as "
                    f"they come (no extrapolation, no box check, no skin factor); each cut's estimate is its "
                    f"8h → 4h change × {QUICK_FACTOR:.3g}; indicative only, no verdict")
#: The super quick level's relevance threshold (%): copper beyond d_rel moves Z by at most this (the full and
#: quick levels' is D_REL_THRESHOLD_PCT, 0.02 %).
SUPER_QUICK_D_REL_THRESHOLD_PCT = 1.0
#: The 8h level's noise (%), measured as COARSE_NOISE_PCT was (the same 366 mirror pairs of the synthetic
#: dense board on the 8h mesh): |ΔZ| median 0.18 %, p90 0.46 %, the largest 0.886 % (delay at most 0.30 %),
#: rounded up so that it covers its own evidence.
COARSE_8H_NOISE_PCT = 1.0
#: The super quick level's merge tolerance (%): the band is 3 − 1 (SUPER_QUICK_D_REL_THRESHOLD_PCT) − 1
#: (COARSE_8H_NOISE_PCT) = 1 % (a 2 % tolerance would leave no band).
SUPER_QUICK_MERGE_TOL_PCT = 3.0
#: The super quick level's subdivision: at most this many halvings, while a piece varies by more than this
#: (%).
SUPER_QUICK_MAX_SUBDIVISION_DEPTH = 1
SUPER_QUICK_VARIATION_LIMIT_PCT = 2.0
#: The issue of a super quick section whose fixed window cuts copper of another net within d_rel (held at 0 V
#: in the cut; the full and quick levels grow the window instead).
SUPER_QUICK_WINDOW = "super_quick_window"
#: The issue (one per path) of a line that faces a plane further away than the next copper layer, where the
#: level looked for copper beside it less than 30 heights over that plane away, or that faces no plane.
FAR_PLANE_WINDOW = "far_plane_window"
#: What such a line's level left out, measured on synthetic microstrips with the plane 2 to 6 gaps away: the
#: super quick level (the starting window only), a level with the probe on (up to the doubled window), the
#: accuracy target and the quick level with the probe off (the starting window, d_rel known).
FAR_PLANE_MISSED = {"super quick": "a Kb of 0.006 at 5 heights", "probed": "a Kb of 0.0017 at 11 heights",
                    "target": "a Kb of 0.0023 at 10 heights", "not probed": "a Kb of 0.0013 at 14 heights"}
#: The accuracy target (owner decisions 2026-12-16, 0.6.x Task 3.2; ``ExtractorSettings.target_pct``, the
#: project's ``si.options.target_pct``): the stated error bound (%) of each cell's Z0 and delay. First
#: version: 5 % only (the 2 and 1 % targets need a finer profile and full-accuracy representatives: not
#: built).
TARGETS_PCT = (5.0,)
#: Rise-time cells (module docstring "Accuracy target"): a cell closes when its delay would pass this
#: fraction of the edge's 0-100 % ramp t_r ...
SEGMENTATION_FRACTION = 0.1
#: ... or when its averaging bound Σ|ln(Z_i/Z̄)|·τ_i / t_r would pass this share of the waveform budget
#: (β = budget / 8: 0.125 % of the swing at the default 1 %).
CELL_BETA_SHARE = 0.125
#: The target's profile: every distinct cut of every piece on this coarse level (the 8h mesh) and its noise
#: allowance (COARSE_8H_NOISE_PCT, measured on the synthetic dense board's mirror pairs).
TARGET_PROFILE_LEVEL = "8h"
#: The target's relevance threshold (%): pruning within d_rel at this spread (added to every cell's error).
TARGET_D_REL_THRESHOLD_PCT = 0.1
#: The target's subdivision on the profile: a non-uniform piece is split while its variation (8h, ends
#: against the middle) exceeds this (%), within ``max_subdivision_depth`` and ``min_segment_mm``.
TARGET_VARIATION_LIMIT_PCT = 1.0
#: The representatives of a cell: its lowest, median and highest piece by profile Z (a cell of at most this
#: many pieces has every piece's middle cut solved instead), each on the quick level; and its pieces of
#: lowest and highest 4h / 8h ratio of Z0 where these are outside the three's by more than
#: :data:`REP_RATIO_PCT` (one 4h solve per piece, a fifth of a quick one).
CELL_REPS = 3
#: See :data:`CELL_REPS`: pieces of one Z0 can have copper of different shapes near them (a narrow track
#: close by, a pour further away), on which the 8h mesh errs differently; the 4h mesh shows it. On 650 000
#: cells of 4 to 10 pieces drawn at random from the cuts of :data:`SITUATION_LEVEL`, the three by Z0 alone
#: stated down to 0.57 of the measured error, the extremes of the 8h delay added down to 0.84, those of this
#: ratio never less than it (smallest 1.36).
REP_RATIO_PCT = 0.1
#: A short cell takes its situation's calibration (the mean quick / 8h ratio of at least CELL_REPS
#: representatives on its layer, width, window and references) only when each of its pieces is like them: its
#: 8h Z0 within theirs, and its 4h / 8h ratio of Z0 (one 4h solve, a fifth of a quick one) within theirs too.
#: The 8h mesh's error follows the copper near the line (6 % beside 0.05 mm gaps, 2 % on the bare line),
#: which the situation does not name. Measured on 1907 synthetic cuts in 26 situations (gaps of 0.05 to
#: 1.3 mm on one and both sides, ground and signal, plane edges, holes, no plane, striplines), every pool of
#: representatives drawn at random against every other cut: with both tests no stated error fell below the
#: measured one (smallest ratio 1.19), with Z0 alone some did (down to 0.54), with Z0 and the 8h delay a few
#: (0.76), with the ratio alone a few (0.76), with none many (0.31).
SITUATION_LEVEL = "4h"
#: Why a cell whose representative's quick solve has no reliable estimate is not judged, whatever its
#: length (a blocking reason: a piece under the short-stretch length is not judged either; owner ruling
#: 2026-12-17).
NO_RELIABLE_REP = "no reliable estimate (its representative's quick solve)"
#: Why a section in a tight arc is not judged when its cut's edge at the arc's centre, a 0 V wall in the
#: solve, takes more than BOX_SHARE_LIMIT of the line's charge (the coupled sections' rule).
NEAR_ARC_CENTRE = ("tight arc: its cut stops at the arc's centre, close to the line; the solve takes that "
                   f"edge as grounded copper, it holds more than {BOX_SHARE_LIMIT:.0%} of the line's charge, "
                   "so Z0 comes out too low and its error is not reliable")
#: Why a section in a tight arc is not judged when its cut's edge at the arc's centre hides the plane the line
#: faces on the board: the cut alone has no reference, so another cut's constants are used
#: (:func:`_as_straight`).
AS_STRAIGHT = ("tight arc: its cut stops at the arc's centre and shows too little of the plane under or over "
               "the line; Z0 and delay are those of a straight track over the same plane, and how far the "
               "bend moves them is not known")
#: The reasons of the sections in a tight arc whose Z0 and delay have no known error.
ARC_REASONS = (NEAR_ARC_CENTRE, AS_STRAIGHT)
#: The rule in words (the assumptions).
TARGET_TEXT = ("accuracy target: the line is cut into cells of at most a tenth of the edge's 0-100 % ramp "
               "t_r of delay (a single piece may be longer), each closed earlier when its averaging bound "
               "would pass an eighth of the waveform budget; each cell's Z0 and delay are its pieces' L and "
               "C summed (an 8h profile of every piece) calibrated by quick solves of up to three "
               "representative cuts, with a stated error (the representatives' own estimate + their "
               "calibration spread + the 8h noise + the pieces' variation + the relevance threshold)")
CACHE_ENV = "COPPERNICUS_CACHE_DIR"
CACHE_SUBDIR = "si-xsection"
CACHE_FORMAT = 1
NO_RELIABLE_ESTIMATE = "no reliable estimate"
LINE = "signal"
BASES = ("bottom", "top")

# Issue kinds (in addition to Task 1.4's, passed through)
WINDOW_CAP = "window_cap"
#: No longer raised since the cap bounds the walks (copper beyond the cap is not checked): kept for callers.
COUPLING_BEYOND_WINDOW = "coupling_beyond_window"
SUBDIVISION_LIMIT = "subdivision_limit"
WINDOW_FAILED = "window_check_failed"
NOT_EXTRACTED = "not_extracted"
NO_REFERENCE = "no_reference"
WEAK_REFERENCE = "weak_reference"
ELECTRICALLY_SHORT = "electrically_short"
SHORT_RUN_OVER_BOUND = "short_run_over_bound"
VARIATION_UNMEASURED = "variation_unmeasured"
SNAPPED_RETRY = "snapped_retry"
#: The warning of a cut solved on its second try (section merging): the mesher refused it, so its copper
#: was put on the mesher's own 1 nm grid (GRID_MM) and solved again, a shift below 0.5 nm.
SNAPPED_TEXT = "copper put on the mesher's 1 nm grid after the mesher refused the cut"
#: The mesh checks that count as the mesher refusing a cut (xsection.py: the mesher's own status is a
#: CrossSectionMeshError; these are its output checks): only these get the snapped retry (Step F review M7),
#: any other failure is raised at once. The retry is applied to the cut extractions (full and quick); a
#: refused probe blocks its segment as "coupling window not checked" (an issue with the error), a refused 2h
#: solve leaves its piece unmerged (counted, a warning) and a refused d_rel solve leaves its situation without
#: a d_rel (nothing pruned or held there; in the document).
MESH_REFUSALS = ("the mesh covers the copper of", "mesh boundary node(s) on no conductor",
                 "zero-area triangle(s) in the cross-section mesh")


def _mesher_refused(err: BaseException) -> bool:
    """Whether ``err`` is the mesher refusing a cut (:data:`MESH_REFUSALS`), not another failure."""
    return isinstance(err, CrossSectionMeshError) or (
        isinstance(err, RuntimeError) and any(m in str(err) for m in MESH_REFUSALS))

#: The disk cache's bound (bytes of the entries' JSON). It only saves time, so it must not grow without
#: limit in the user's cache dir: an entry is about 8 kB of JSON (7.7-8.4 kB measured on the synthetic
#: boards' cuts), so 256 MiB holds about 32 000 cuts, hundreds of channels (a dense net is 80-100 cuts).
CACHE_MAX_BYTES = 256 * 2 ** 20
#: The memory copy's bound (bytes of the entries' JSON): a quarter of the disk's (owner ruling FA-3 of the
#: Step C fix wave), about 8 000 cuts. Its Python objects take about 2.2 × their JSON (2.16-2.24 measured
#: with tracemalloc on the synthetic neighbour board's cuts, M1 fix wave A): about 140 MiB of heap when
#: full, in a long-lived process (the MCP server, the GUI).
CACHE_MEMORY_MAX_BYTES = CACHE_MAX_BYTES // 4
#: Past the bound, entries are dropped down to this fraction of it (not one per write).
CACHE_PRUNE_FRACTION = 0.8
#: The waveform error budget (% of the swing) of the electrically-short rule, the project's default
#: (spec options ``waveform_error_pct_of_swing``).
DEFAULT_WAVEFORM_ERROR_PCT_OF_SWING = 1.0
#: A linear ramp's 20-80 % and 10-90 % times as fractions of its 0-100 % time.
RAMP_FRACTIONS = {"20-80": 0.6, "10-90": 0.8, "0-100": 1.0}
_CACHE_DIR_NAME = re.compile(r"[0-9a-f]{2}")
_CACHE_FILE_NAME = re.compile(r"[0-9a-f]{64}\.json")

#: The line-scoped rule (Task sectmerge (b), :data:`_LINE_SCOPED`), stated with every cut it applies to.
LINE_SCOPED_TEXT = (
    "line-scoped estimate (Task sectmerge): the line's Z = √(L00/C00), delay √(L00·C00) and εeff, and the "
    "estimate judged against the target, come from the line's own extrapolation: C[0,0], 1/(C0⁻¹)[0,0] (its "
    "vacuum capacitance with the other conductors uncharged: L[0,0] = μ0ε0 over it) and C0[0,0], each by "
    "Richardson with its own measured order, and the box check on the same scalars; the matrices (every "
    "conductor: the couplings Kb and the coupled model) keep their own extrapolation, one order per matrix, "
    "and their estimate is information (matrix_estimate_pct), not judged; one conductor: the same numbers")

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
    "the copper beyond a conductor of the matrix, the other nets' copper at 0 V, floating islands inside "
    "the window charge-neutral as in the extraction; floating copper beyond probed as if a net, a "
    "conservative proxy); a reference that reaches "
    "no side wall otherwise is judged by Task 0.3b's decay test (weak reference) (coordinator ruling "
    "2026-12-03); copper beyond twice the window is not probed (at the default window, 30 × h, that is "
    "beyond 60 × h; with a caller's window under about 15 × h a neighbour coupling ≥ the limit just beyond "
    "twice the window can be missed)",
    "non-uniform sections: a piece's constants are its middle cut's; its variation (the largest relative "
    "change of Z or delay from the middle cut to either end cut: a bound when they vary monotonically "
    "between the cuts) is added to the middle cut's estimate; split at the middle while the variation "
    "exceeds the variation share of the target, within the depth and length limits; a variation that "
    "cannot be measured (an end cut not extracted or without a reference while the middle cut has one) is "
    "unknown, never 0: split once more within those limits, a piece still unknown not within the target "
    "and without a reliable estimate (an issue)",
    "neighbour or floating copper cut by the window's edge at the maximum window is held at 0 V (a "
    "reference) in the cut and reported with its coupling",
    "error estimate: shown only when reliable (Task 0.3b); otherwise 'no reliable estimate' (not a bound)",
    f"validated: a reliable estimate was ≥ {VALIDATED_ESTIMATE_FACTOR:g} × the true error over the reliable "
    "results of 966 coarse extractions of 9 LordOfTheOhms cuts (single and coupled microstrips and "
    "striplines, rectangular and trapezoidal, no mask), the truth being the same box's discretisation, for "
    "the line-scoped estimate (the judged one; the matrices' too); masks, floating copper and cuts with "
    "more than one neighbour lie outside that validation",
    "cache: by the cut's key (Task 1.4: quantized geometry, roles, nets, materials, masks), the extractor "
    "settings, this module's and Coppernicus's versions and the mesher's; in memory and in the user cache "
    "dir, each copy bounded by the entries' JSON size (the disk copy by CACHE_MAX_BYTES, the memory copy "
    "by a quarter of it, about 2.2 × that in heap)",
)


# ---- settings -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ExtractorSettings:
    """Options of the extractor (the module docstring gives each rule).

    ``etch_top_width_reduction_mm_per_mm``: k of W_top = W − k·T (0: rectangles; LordOfTheOhms' rule
    0.7); ``etch_inner_base``: the wide side of inner-layer copper ("bottom" or "top"), per layer name
    in ``etch_base_by_layer``; ``mesh``: the finest mesh level (Task 0.3b adds 2h and 4h);
    ``control``: Task 0.3b's error control; ``kb_limit``: spec A9's coupling limit;
    ``max_window_factor``: the window's growth cap (× its default; no wider window is walked: a run-time
    bound, :data:`DEFAULT_MAX_WINDOW_FACTOR`); ``max_subdivision_depth``,
    ``min_segment_mm``, ``variation_share``: the subdivision of non-uniform sections;
    ``merge_tolerance_pct``: the section merge's tolerance (:data:`MERGE_TOL_PCT`); ``quick``: the quick
    level (:data:`QUICK_FACTOR`: 4h and 2h solves per cut, stored apart from full-accuracy results);
    ``quick_error_pct``: the quick level's target (:data:`QUICK_TARGET_PCT`; a judgement only, not in
    :meth:`solve_key`: quick's subdivision limit is :data:`QUICK_VARIATION_LIMIT_PCT`); ``super_quick``: the
    super quick level (:data:`SUPER_QUICK_TEXT`: 8h and 4h solves per cut at a fixed window, no verdict;
    stored apart from the other levels' results; not with ``quick``); ``target_pct``: the accuracy target
    (:data:`TARGETS_PCT`; module docstring "Accuracy target": rise-time cells on an 8h profile with quick
    representatives; not with ``quick`` or ``super_quick``; a judgement and a segmentation, not in
    :meth:`solve_key`: its solves are the 8h and quick entries every level shares)."""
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
    merge_tolerance_pct: float = MERGE_TOL_PCT
    quick: bool = False
    quick_error_pct: float = QUICK_TARGET_PCT
    super_quick: bool = False
    target_pct: Optional[float] = None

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
        if not (math.isfinite(self.merge_tolerance_pct) and self.merge_tolerance_pct >= 0):
            raise ValueError(f"merge_tolerance_pct must be >= 0, not {self.merge_tolerance_pct!r}")
        if not isinstance(self.quick, bool):
            raise ValueError(f"quick must be True or False, not {self.quick!r}")
        if not isinstance(self.super_quick, bool):
            raise ValueError(f"super_quick must be True or False, not {self.super_quick!r}")
        if self.quick and self.super_quick:
            raise ValueError("quick and super quick are two levels: choose one")
        t = self.target_pct
        if t is not None:
            if isinstance(t, bool) or not isinstance(t, (int, float)) or float(t) not in TARGETS_PCT:
                raise ValueError(f"target_pct must be one of {', '.join(f'{x:g}' for x in TARGETS_PCT)} "
                                 f"(%), not {t!r}")
            if self.quick or self.super_quick:
                raise ValueError("the accuracy target is its own level: not with quick or super quick")
        q = self.quick_error_pct
        if isinstance(q, bool) or not (isinstance(q, (int, float)) and math.isfinite(q)
                                       and 0 < q <= QUICK_TARGET_MAX_PCT):
            raise ValueError(f"quick_error_pct must be in (0, {QUICK_TARGET_MAX_PCT:g}], not {q!r}")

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


def full_level_settings(settings: ExtractorSettings) -> ExtractorSettings:
    """``settings`` at the full level (error control, skin factor): the same etch, mesh, control and options,
    no quick or super quick flag (cache entries of kind "extraction", shared with every full run)."""
    return replace(settings, quick=False, super_quick=False, target_pct=None)


def target_rep_settings(settings: ExtractorSettings) -> ExtractorSettings:
    """The quick level of ``settings`` for an accuracy target's representative cuts (cache kind "quick",
    shared with quick runs), judged against the target."""
    return replace(settings, quick=True, super_quick=False, target_pct=None,
                   quick_error_pct=float(settings.target_pct) if settings.target_pct is not None
                   else settings.quick_error_pct)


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
    held at 0 V ("held:NET", "held:floating K": :data:`HELD_PREFIX`); etched per ``settings``; the solder
    masks as conformal coats. With ``beyond`` (a window (lo, hi) inside the cut's: the probe of spec A9),
    per net the non-reference copper entirely outside ``beyond`` is "beyond:NET" (a signal conductor, or a
    reference when the cut's window cuts it), each floating island not entirely outside it a floating
    conductor "floating:K" as in the extraction ("held:floating K" at 0 V when the cut's window cuts it),
    every other copper a 0 V reference "other:NET". The cut is built in the orientation its key stands
    for (:meth:`~coppernicus.engine.si.sections.Cut.oriented`; ``beyond`` mirrored with it), so that
    both images of a key give one section (module docstring "Cache")."""
    settings = ExtractorSettings() if settings is None else settings
    if cut.key_is_mirror:            # the key's orientation: the mesh is not mirror-invariant
        cut = cut.mirror()
        if beyond is not None:
            beyond = (-beyond[1], -beyond[0])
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
        loose_in: List[List[CutCopper]] = []         # floating islands not beyond: charge-neutral (M4)
        for c in cut.copper:
            by_net.setdefault((c.role, c.net), []).append(c)
        for (role, net), rects in by_net.items():
            name = net if net else "floating"
            for island in _islands(rects):          # an island is beyond only when all of it is
                mine = [rects[i] for i in island]
                far = role != ROLE_REFERENCE and all(c.u0_mm >= beyond[1] - GRID_MM or c.u1_mm <= beyond[0]
                                                     + GRID_MM for c in mine)
                if role == ROLE_FLOATING and not far:
                    loose_in.append(mine)
                    continue
                groups.setdefault(f"{'beyond' if far else 'other'}:{name}", []).extend(mine)
        for name in sorted(groups):
            # copper beyond the window, inside the cut's: a signal conductor (the mesh refines at its
            # edges, its coupling is its matrix element); the other nets' copper 0 V references
            inside = name.startswith("beyond:") and not any(id(c) in clipped for c in groups[name])
            conductors.append(Conductor(name, ROLE_SIGNAL if inside else ROLE_REFERENCE,
                                        tuple(shapes[id(c)] for c in groups[name]),
                                        groups[name][0].net or None))
        for k, mine in enumerate(sorted(loose_in, key=lambda m: min(c.u0_mm for c in m)), start=1):
            # floating copper inside the window: charge-neutral, as the extraction has it (a grounded
            # island would shield the copper beyond it); cut by the cut's window: held at 0 V, as there
            if any(id(c) in clipped for c in mine):
                name, r = f"{HELD_PREFIX}floating {k}", ROLE_REFERENCE
                held.append(name)
            else:
                name, r = f"floating:{k}", ROLE_FLOATING
                floating.append(name)
            conductors.append(Conductor(name, r, tuple(shapes[id(c)] for c in mine), None))
    else:
        for role in (ROLE_NEIGHBOUR, ROLE_REFERENCE):
            for net in sorted({c.net for c in cut.copper if c.role == role}):
                mine = [c for c in cut.copper if c.role == role and c.net == net]
                if role == ROLE_NEIGHBOUR and any(id(c) in clipped for c in mine):
                    name, r = f"{HELD_PREFIX}{net}", ROLE_REFERENCE
                    held.append(name)
                else:
                    name, r = (f"neighbour:{net}", ROLE_SIGNAL) if role == ROLE_NEIGHBOUR else \
                        (f"reference:{net}", ROLE_REFERENCE)
                conductors.append(Conductor(name, r, tuple(shapes[id(c)] for c in mine), net))
        loose = [c for c in cut.copper if c.role == ROLE_FLOATING]
        for k, island in enumerate(_islands(loose), start=1):
            mine = [loose[i] for i in island]
            if any(id(c) in clipped for c in mine):
                name, r = f"{HELD_PREFIX}floating {k}", ROLE_REFERENCE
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
    cache dir, resolved now). ``stats``: memory hits, disk hits, misses, writes, write errors, evictions
    (disk files deleted), memory evictions. Bounds, in bytes of the entries' JSON (None: none), each
    lifted on its own: ``max_bytes`` the disk copy's (default :data:`CACHE_MAX_BYTES`; past it the entries
    least recently written or read are dropped), ``memory_max_bytes`` the memory copy's (default
    :data:`CACHE_MEMORY_MAX_BYTES` = CACHE_MAX_BYTES / 4; past it the least recently stored or read). The
    memory copy's Python objects take about 2.2 × their JSON (measured), so its heap is about 2.2 ×
    ``memory_max_bytes`` when full (about 140 MiB by default). :attr:`memory_bytes` is the memory copy's
    size in JSON bytes."""

    def __init__(self, directory: Union[str, Path, None] = None, *, memory: bool = True, disk: bool = True,
                 max_bytes: Optional[int] = CACHE_MAX_BYTES,
                 memory_max_bytes: Optional[int] = CACHE_MEMORY_MAX_BYTES):
        self.directory = (Path(directory) if directory is not None else default_cache_dir()) / CACHE_SUBDIR
        self.memory, self.disk = memory, disk
        for name, bound in (("max_bytes", max_bytes), ("memory_max_bytes", memory_max_bytes)):
            if bound is not None and not (isinstance(bound, int) and bound > 0):
                raise ValueError(f"{name} must be a positive int or None, not {bound!r}")
        self.max_bytes = max_bytes
        self.memory_max_bytes = memory_max_bytes
        self._disk_bytes: Optional[int] = None        # the entries' size, scanned on the first write
        self._items: "OrderedDict[str, Tuple[dict, int]]" = OrderedDict()   # key -> (data, JSON bytes)
        self._memory_bytes = 0
        self.stats = {"memory_hits": 0, "disk_hits": 0, "misses": 0, "writes": 0, "write_errors": 0,
                      "evictions": 0, "memory_evictions": 0}

    @property
    def memory_bytes(self) -> int:
        """The memory copy's size: the sum of its entries' JSON bytes (as the disk copy stores them)."""
        return self._memory_bytes

    def _path(self, key: str) -> Path:
        return self.directory / key[:2] / f"{key}.json"

    def _remember(self, key: str, data: dict, size: int) -> None:
        """Hold ``data`` (``size`` bytes of JSON) in memory as the most recent entry, then drop the least
        recently stored or read ones while the copy exceeds :attr:`memory_max_bytes` (the one just stored
        stays)."""
        old = self._items.pop(key, None)
        if old is not None:
            self._memory_bytes -= old[1]
        self._items[key] = (data, size)
        self._memory_bytes += size
        if self.memory_max_bytes is None:
            return
        while self._memory_bytes > self.memory_max_bytes and len(self._items) > 1:
            _, (_, gone) = self._items.popitem(last=False)
            self._memory_bytes -= gone
            self.stats["memory_evictions"] += 1

    def get(self, key: str) -> Optional[dict]:
        if self.memory:
            hit = self._items.get(key)
            if hit is not None:
                self._items.move_to_end(key)                 # read: recent (the bound drops the oldest)
                self.stats["memory_hits"] += 1
                return hit[0]
        if self.disk:
            path = self._path(key)
            try:
                with open(path, encoding="utf-8") as f:
                    text = f.read()
                doc = json.loads(text)
                if (isinstance(doc, dict) and doc.get("format") == CACHE_FORMAT and doc.get("key") == key
                        and isinstance(doc.get("data"), dict)):
                    if self.memory:
                        self._remember(key, doc["data"], len(text.encode("utf-8")))
                    self.stats["disk_hits"] += 1
                    try:
                        os.utime(path)                     # read: recent (the bound drops the oldest first)
                    except OSError:
                        pass
                    return doc["data"]
            except (OSError, ValueError):
                pass
        self.stats["misses"] += 1
        return None

    def put(self, key: str, data: dict) -> Optional[str]:
        """Store ``data``; returns why the disk copy was not written, or None."""
        text = json.dumps({"format": CACHE_FORMAT, "key": key, "data": data}, allow_nan=True)
        if self.memory:
            self._remember(key, data, len(text.encode("utf-8")))
        if not self.disk:
            return None
        path = self._path(key)
        try:
            try:
                old = path.stat().st_size
            except FileNotFoundError:
                old = 0
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(text)
                os.replace(tmp, path)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            new = path.stat().st_size
        except OSError as e:
            self.stats["write_errors"] += 1
            return f"the extraction cache could not be written ({e})"
        self.stats["writes"] += 1
        if self.max_bytes is not None:
            if self._disk_bytes is None:
                self._disk_bytes = sum(size for _, size, _ in self._entries())
            else:
                self._disk_bytes += new - old
            if self._disk_bytes > self.max_bytes:
                self._prune(path)
        return None

    def _entries(self) -> List[Tuple[float, int, Path]]:
        """(mtime, size, path) of every entry in this cache's own layout (``<2 hex>/<64 hex>.json``);
        nothing else in the directory is ever counted or deleted."""
        out: List[Tuple[float, int, Path]] = []
        try:
            folders = [d for d in os.scandir(self.directory)
                       if _CACHE_DIR_NAME.fullmatch(d.name) and d.is_dir(follow_symlinks=False)]
        except OSError:
            return out
        for d in folders:
            try:
                files = list(os.scandir(d.path))
            except OSError:
                continue
            for f in files:
                if not (_CACHE_FILE_NAME.fullmatch(f.name) and f.name.startswith(d.name)):
                    continue
                try:
                    st = f.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    out.append((st.st_mtime, st.st_size, Path(f.path)))
        return out

    def _prune(self, keep: Path) -> None:
        """Drop the entries least recently written or read (a disk hit refreshes the mtime) until they
        take at most :data:`CACHE_PRUNE_FRACTION` × the bound; ``keep`` (just written) stays. Other
        processes may share the directory: it is rescanned here and files already gone are skipped."""
        entries = sorted(self._entries(), key=lambda t: (t[0], t[2].name))
        total = sum(size for _, size, _ in entries)
        goal = CACHE_PRUNE_FRACTION * self.max_bytes          # type: ignore[operator]
        for _, size, path in entries:
            if total <= goal:
                break
            if path == keep:
                continue
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                continue
            else:
                self.stats["evictions"] += 1
            total -= size
        self._disk_bytes = total

    def clear_memory(self) -> None:
        self._items.clear()
        self._memory_bytes = 0


_DEFAULT_CACHES: Dict[Path, ExtractionCache] = {}


def default_cache() -> ExtractionCache:
    """The shared cache at :func:`default_cache_dir` (one per directory: an env change takes effect)."""
    d = default_cache_dir()
    if d not in _DEFAULT_CACHES:
        _DEFAULT_CACHES[d] = ExtractionCache(d)
    return _DEFAULT_CACHES[d]


def cache_key(cut: Cut, settings: Optional[ExtractorSettings] = None, kind: str = "extraction") -> str:
    """The cache key of ``cut``'s extraction (module docstring "Cache"). Every kind carries the whole
    :meth:`ExtractorSettings.solve_key`, the error control included, although the "2h", "quick" and "d_rel"
    entries' numbers do not depend on the target or the levels: over-inclusive, so a changed setting re-solves
    them, never serves a wrong entry (Step F review M9: left as it is, safe)."""
    settings = ExtractorSettings() if settings is None else settings
    if settings.target_pct is not None and kind == "extraction":   # a target's own cuts are its quick reps
        kind = "quick"
    elif settings.quick and kind == "extraction":     # never served from or into the full-accuracy entries
        kind = "quick"
    elif settings.super_quick and kind == "extraction":   # nor the super quick ones (from or into another)
        kind = "super_quick"
    payload = (kind, EXTRACTOR_VERSION, coppernicus.__version__, MESHER, mesher_session.version(MESHER),
               cut.key, settings.solve_key())
    return hashlib.sha256(repr(payload).encode()).hexdigest()


# ---- one cut --------------------------------------------------------------------------------------------


def _frozen(a) -> np.ndarray:
    a = np.array(a, dtype=float)
    a.setflags(write=False)
    return a


def _real(x) -> bool:
    """A JSON number (int or float, not a bool)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _expect(ok: bool, what: str) -> None:
    if not ok:
        raise TypeError(f"a stored extraction of another shape: {what}")


# The stored fields' types (a stored entry of other types is a miss, module docstring "Cache").
_NUMBER_FIELDS = ("estimate_pct", "discretisation_error_pct", "truncation_error_pct", "target_error_pct",
                  "solve_s")
_OPTIONAL_NUMBER_FIELDS = ("z_line_ohm", "delay_s_per_m", "eps_eff_line", "z0_ohm")
_FLAG_FIELDS = ("estimate_reliable", "within_target", "no_reference", "weak_reference")
_TEXT_FIELDS = ("cut_key", "cache_key")
_TEXTS_FIELDS = ("names", "held", "floating", "assumptions", "warnings")
_MATRIX_FIELDS = ("c_f_per_m", "c0_f_per_m", "l_h_per_m", "c_tand_f_per_m")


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
    additive field for the loss estimate, Task 2.8; None when it could not be computed, e.g. zero-thickness
    copper has no surface charge density: a warning says why, the line constants are unaffected);
    ``skin_reason``: why ``skin`` is None (None when it is not; an unexpected failure, anything but
    :class:`~coppernicus.engine.si.loss.SkinNotApplicable`, is not stored: a later run solves the cut
    again; M1 fix-wave FA-2); ``z_4h_ohm``: a quick cut's line Z on its 4h mesh (None: another level, or
    stored before 0.6.2); ``box_share``: of a cut that stops at a tight arc's centre, the largest share of
    the line's charge, with the dielectrics or in vacuum, on the cut's edges (:attr:`near_wall`: above
    BOX_SHARE_LIMIT, the estimate is then not reliable; None: another cut); ``from_cache``: this result came
    from the cache."""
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
    skin_reason: Optional[str] = None
    matrix_estimate_pct: Optional[float] = None
    matrix_estimate_reliable: Optional[bool] = None
    quick: bool = False
    super_quick: bool = False
    z_4h_ohm: Optional[float] = None
    box_share: Optional[float] = None
    from_cache: bool = False

    @property
    def near_wall(self) -> bool:
        return _over_limit(self.box_share)

    @property
    def error_estimate_pct(self) -> Optional[float]:
        """The estimate when reliable, else None (an unreliable estimate is not a bound)."""
        return self.estimate_pct if self.estimate_reliable else None

    @property
    def error_text(self) -> str:
        return _error_text(self.estimate_pct, self.estimate_reliable, _level_of(self))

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
        """The extraction of :meth:`to_json`'s dict. Raises KeyError, TypeError or ValueError for a dict of
        another layout, of other types, or with matrices not of the conductors' size (a cache miss)."""
        d = dict(d)
        for k in _TEXT_FIELDS:
            _expect(isinstance(d[k], str), k)
        for k in _TEXTS_FIELDS:
            _expect(isinstance(d[k], (list, tuple)) and all(isinstance(x, str) for x in d[k]), k)
        for k in _NUMBER_FIELDS:
            _expect(_real(d[k]), k)
        for k in _OPTIONAL_NUMBER_FIELDS:
            _expect(d[k] is None or _real(d[k]), k)
        for k in _FLAG_FIELDS:
            _expect(isinstance(d[k], bool), k)
        _expect(isinstance(d["nets"], (list, tuple)) and len(d["nets"]) == len(d["names"])
                and all(n is None or isinstance(n, str) for n in d["nets"]), "nets")
        _expect(isinstance(d["mesh_nodes"], (list, tuple)) and all(
            isinstance(n, int) and not isinstance(n, bool) for n in d["mesh_nodes"]), "mesh_nodes")
        _expect(isinstance(d["box_mm"], (list, tuple)) and len(d["box_mm"]) == 4
                and all(_real(x) for x in d["box_mm"]), "box_mm")
        n = len(d["names"])
        for k in _MATRIX_FIELDS:
            d[k] = _frozen(d[k])
            if d[k].shape != (n, n):
                raise ValueError(f"a stored extraction of another shape: {k} is {d[k].shape}, not ({n}, {n})")
        for k in ("names", "held", "floating", "assumptions", "warnings", "mesh_nodes", "box_mm"):
            d[k] = tuple(d[k])
        d["nets"] = tuple(d["nets"])
        if line_net is not None:
            d["nets"] = (line_net,) + d["nets"][1:]
        _expect(isinstance(d["kb"], (list, tuple)) and all(
            isinstance(p, (list, tuple)) and len(p) == 2 and isinstance(p[0], str) and _real(p[1])
            for p in d["kb"]), "kb")
        d["kb"] = tuple((n, float(v)) for n, v in d["kb"])
        d["pair"] = None if d["pair"] is None else PairModes(**d["pair"])
        # no "skin" key: an older layout (KeyError: the callers solve again); no "skin_reason" key with
        # no skin factor: an older layout that may hold an unexpected failure (solved again too)
        if d["skin"] is None and "skin_reason" not in d:
            raise KeyError("skin_reason")
        d.setdefault("skin_reason", None)
        _expect(d["skin_reason"] is None or isinstance(d["skin_reason"], str), "skin_reason")
        d.setdefault("matrix_estimate_pct", None)
        d.setdefault("matrix_estimate_reliable", None)
        d.setdefault("z_4h_ohm", None)
        _expect(d["z_4h_ohm"] is None or _real(d["z_4h_ohm"]), "z_4h_ohm")
        d.setdefault("box_share", None)
        _expect(d["box_share"] is None or _real(d["box_share"]), "box_share")
        if d["box_share"] is None and _one_sided(d["box_mm"][:2]):
            raise KeyError("box_share")             # stored before 0.7: what its near edge takes is not known
        d.setdefault("quick", False)
        _expect(isinstance(d["quick"], bool), "quick")
        d.setdefault("super_quick", False)
        _expect(isinstance(d["super_quick"], bool), "super_quick")
        _expect(d["matrix_estimate_pct"] is None or _real(d["matrix_estimate_pct"]), "matrix_estimate_pct")
        _expect(d["matrix_estimate_reliable"] is None or isinstance(d["matrix_estimate_reliable"], bool),
                "matrix_estimate_reliable")
        d["skin"] = None if d["skin"] is None else SkinFactor.from_json(d["skin"])
        return cls(**d, from_cache=from_cache)


def _one_sided(window_mm: Sequence[float]) -> bool:
    """Whether a cut reaches less far on one side of the line: it stops at a tight arc's centre."""
    lo, hi = window_mm
    return abs(lo + hi) > GRID_MM


def _box_share(r, cut: Cut) -> Optional[float]:
    """The largest share of the line's charge on the cut's edges in its solve ``r``, with the dielectrics or
    in vacuum (as ``coupling_error.matrix_errors`` takes it); None for a cut that reaches as far on each
    side."""
    if not _one_sided(cut.window_mm):
        return None
    return max(float(np.asarray(q)[0, -1] / np.asarray(c)[0, 0]) for q, c in (
        (r.c_to_reference_f_per_m, r.c_f_per_m), (r.c0_to_reference_f_per_m, r.c0_f_per_m)))


def _over_limit(share: Optional[float]) -> bool:
    return share is not None and share > BOX_SHARE_LIMIT


def _near_wall(coarse: Optional[tuple]) -> bool:
    """Whether a coarse solve (:func:`coarse_lines`) has more of the line's charge on the cut's edges than
    BOX_SHARE_LIMIT."""
    return coarse is not None and len(coarse) > 3 and _over_limit(coarse[3])


def _level_of(e: Optional["CutExtraction"]) -> str:
    """The level a cut was extracted at: "quick", "super_quick" or "full" (None: "full")."""
    return "full" if e is None else "quick" if e.quick else "super_quick" if e.super_quick else "full"


def _error_text(estimate: Optional[float], reliable: bool, level: str = "full") -> str:
    """The estimate as text: the full level's validated estimate, or the quick and super quick levels' own
    rule (owner ruling 2026-12-07: the full level's validation does not apply to them)."""
    if not reliable or estimate is None:
        return NO_RELIABLE_ESTIMATE
    if level == "quick":
        return (f"{estimate:.2g} % estimated (the quick level's 4h → 2h change × {QUICK_FACTOR:.3g}: "
                "pessimistic; see the quick warning)")
    if level == "super_quick":
        return (f"{estimate:.2g} % estimated (the super quick level's 8h → 4h change × {QUICK_FACTOR:.3g}: "
                "indicative only)")
    return (f"{estimate:.2g} % estimated (validated ≥ {VALIDATED_ESTIMATE_FACTOR:g} × the true error on 9 "
            "LordOfTheOhms cuts, same-box discretisation, line-scoped; see the assumptions)")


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
            return _judged(CutExtraction.from_json(stored, line_net=cut.signal.net), settings)
        except (KeyError, TypeError, ValueError, AttributeError):
            pass                                            # an entry of another layout: solve again
    return _solve_cut(cut, settings, cache, key)


def _judged(e: CutExtraction, settings: ExtractorSettings) -> CutExtraction:
    """``e`` judged against ``settings``' own target: a quick cut's target is ``quick_error_pct``, which is
    not in its cache key (a judgement), so a stored one is judged again; a super quick cut is never within a
    target; any other cut as it is."""
    if e.super_quick:
        return replace(e, within_target=False)
    if not e.quick:
        return e
    target = float(settings.quick_error_pct)
    return replace(e, target_error_pct=target,
                   within_target=bool(e.estimate_reliable and e.estimate_pct <= target))


def _cut_result(cut: Cut, settings: ExtractorSettings, key: str) -> Tuple[CutExtraction, bool]:
    """One cut solved (no cache), and whether the result may be stored (not when its skin factor failed
    unexpectedly: anything but SkinNotApplicable; M1 fix-wave FA-2). With an accuracy target, a cut of its own
    is a representative: the quick level (:func:`target_rep_settings`, the key's kind)."""
    if settings.target_pct is not None:
        settings = target_rep_settings(settings)
    if settings.quick:
        return _quick_result(cut, settings, key), True
    if settings.super_quick:
        return _quick_result(cut, settings, key, super_quick=True), True
    t0 = time.perf_counter()
    retried: Optional[str] = None
    try:
        built = cut_cross_section(cut, settings)
        ex = extract_section(built.section, settings.mesh, settings.control)
    except RuntimeError as first:
        if not (_SECTMERGE and _mesher_refused(first)):
            raise
        try:                            # once: the copper on the PSLG's own grid (its outlines then exact)
            built = cut_cross_section(_snapped(cut.oriented()), settings)
            ex = extract_section(built.section, settings.mesh, settings.control)
        except (ValueError, RuntimeError):
            raise first from None
        retried = str(first)
    finest = ex.levels[-1]
    c, c0 = np.asarray(ex.c_f_per_m), np.asarray(ex.c0_f_per_m)
    no_ref = LINE in ex.no_reference
    z_line = delay = eps_line = None
    line = ex.line if (_LINE_SCOPED and not no_ref and ex.names and ex.names[0] == LINE) else None
    if line is not None:                # the line's own orders (sectmerge (b)); one conductor: the same
        z_line, delay, eps_line = line.z_ohm, line.delay_s_per_m, line.eps_eff
    elif not no_ref:
        z_line, delay, eps_line = _line_terms(c, c0)
    kb = [(n, _kb(c, c0, j)) for j, n in enumerate(ex.names) if j > 0]
    refs = list(finest.reference_names)
    to_ref, to_ref0 = finest.c_to_reference_f_per_m, finest.c0_to_reference_f_per_m
    c_fin, c0_fin = finest.c_f_per_m[0, 0], finest.c0_f_per_m[0, 0]
    for name in built.held + tuple(n for n in refs if n.startswith(f"reference:{FAR_PREFIX}")):
        j = refs.index(name)
        kb.append((name, 0.25 * (to_ref[0, j] / c_fin + to_ref0[0, j] / c0_fin)))
    if line is None:
        warnings = list(built.warnings) + list(ex.warnings)
    else:                               # the judged estimate is the line's: its own warnings (review I1)
        matrix = set(ex.matrix_warnings)
        warnings = list(built.warnings) + [w for w in ex.warnings if w not in matrix] + list(line.warnings)
        if matrix:
            warnings.append(_matrix_info(ex))
    if retried is not None:
        warnings.append(f"{SNAPPED_TEXT} ({retried}): solved on the second try, a shift below half a "
                        "nanometre")
    skin_reason: Optional[str] = None
    store = True
    try:
        skin = skin_factor(built.section, ex)
    except SkinNotApplicable as err:    # a property of the section: stored with its reason
        skin, skin_reason = None, str(err)
        warnings.append(f"skin-effect factor not computed ({skin_reason}): no conductor-loss estimate from "
                        "this cut (its line constants are unaffected)")
    except Exception as err:            # the loss estimate's own step (Task 2.8): it never costs the Z
        skin, skin_reason, store = None, f"{type(err).__name__}: {err}", False
        warnings.append(f"skin-effect factor not computed ({skin_reason}): no conductor-loss estimate from "
                        "this cut (its line constants are unaffected); an unexpected failure, so the "
                        "extraction is not stored: a later run solves the cut again")
    walls = _box_share(finest, cut)
    reliable = bool((ex if line is None else line).estimate_reliable) and not _over_limit(walls)
    result = CutExtraction(
        cut_key=cut.key, cache_key=key, names=ex.names, nets=ex.nets,
        c_f_per_m=ex.c_f_per_m, c0_f_per_m=ex.c0_f_per_m, l_h_per_m=ex.l_h_per_m,
        c_tand_f_per_m=ex.c_tand_f_per_m, z_line_ohm=z_line, delay_s_per_m=delay, eps_eff_line=eps_line,
        z0_ohm=ex.z0_ohm, pair=ex.pair, kb=tuple(kb), held=built.held, floating=built.floating,
        estimate_pct=float(ex.error_estimate_pct if line is None else line.error_estimate_pct),
        estimate_reliable=reliable,
        discretisation_error_pct=float(ex.discretisation_error_pct if line is None
                                       else line.discretisation_error_pct),
        truncation_error_pct=float(ex.truncation_error_pct if line is None else line.truncation_error_pct),
        target_error_pct=float(ex.target_error_pct),
        within_target=reliable and bool(ex.within_target if line is None else
                                        line.error_estimate_pct <= ex.target_error_pct),
        no_reference=no_ref,
        weak_reference=bool(ex.domain.weak_reference if line is None else line.weak_reference),
        matrix_estimate_pct=None if line is None else float(ex.error_estimate_pct),
        matrix_estimate_reliable=None if line is None else bool(ex.estimate_reliable),
        box_mm=(built.section.box.x0_mm, built.section.box.x1_mm, built.section.box.z0_mm,
                built.section.box.z1_mm),
        mesh_nodes=tuple(int(r.mesh.nodes) for r in ex.levels), solve_s=time.perf_counter() - t0,
        assumptions=ASSUMPTIONS + built.assumptions + tuple(ex.assumptions)
        + ((LINE_SCOPED_TEXT,) if line is not None else ()), warnings=tuple(warnings),
        skin=skin, skin_reason=skin_reason, box_share=walls)
    return result, store


def _matrix_info(ex) -> str:
    """The matrices' own estimate as information (Step F review I1: the line's own is the one judged): its
    value, whether reliable, and its own order and weak-reference notes (never "not within the target")."""
    notes = [w for w in ex.matrix_warnings
             if not w.startswith(("no reliable error estimate", "estimated error"))]
    return (f"matrix estimate (information, not judged: the line's own estimate is the one judged, see the "
            f"assumptions): {ex.error_estimate_pct:.3g} % over every mode of the cut's {len(ex.names)} "
            f"conductors, {'reliable' if ex.estimate_reliable else 'not reliable'}"
            + ("".join(f"; matrix {w}" for w in notes)))


def _quick_result(cut: Cut, settings: ExtractorSettings, key: str,
                  super_quick: bool = False) -> CutExtraction:
    """One cut on the quick level (:data:`QUICK_FACTOR`): solves on the 4h and 2h meshes, the 2h matrices
    as they come (no extrapolation), no box check, no skin factor; the estimate the 4h → 2h change of the
    line's Z and delay × QUICK_FACTOR (the discretisation part); a line with more than half its charge on the
    box at 2h has no reference (Task 0.3's rule on one level). ``super_quick``: the super quick level
    (:data:`SUPER_QUICK_TEXT`), the same one level coarser (8h and 4h, the 4h matrices), never within a target
    (no verdict)."""
    from coppernicus.engine.si.xsection_accuracy import ASYMMETRY_WARN, NO_REFERENCE_BOX_SHARE, pair_modes
    t0 = time.perf_counter()
    retried: Optional[str] = None

    fine = COARSE_LEVELS["4h" if super_quick else "2h"]

    def one(c: Cut):
        b = cut_cross_section(c, settings)
        s = resolved(b.section, settings.mesh)
        return b, solve(b.section, s.refined(fine)), solve(b.section, s.refined(fine / LEVEL_RATIO))
    try:
        built, r, r4 = one(cut)
    except RuntimeError as first:
        if not _mesher_refused(first):
            raise
        try:
            built, r, r4 = one(_snapped(cut.oriented()))
        except (ValueError, RuntimeError):
            raise first from None
        retried = str(first)
    c, c0 = np.asarray(r.c_f_per_m, dtype=float), np.asarray(r.c0_f_per_m, dtype=float)
    to_ref = np.asarray(r.c_to_reference_f_per_m, dtype=float)
    share = to_ref[:, -1] / to_ref.sum(axis=1)
    names = tuple(r.names)
    no_refs = {n for n, sh in zip(names, share) if sh > NO_REFERENCE_BOX_SHARE}
    no_ref = LINE in no_refs
    z2, d2, _ = _line_terms(c, c0)
    z4, d4, _ = _line_terms(np.asarray(r4.c_f_per_m, dtype=float), np.asarray(r4.c0_f_per_m, dtype=float))
    est = QUICK_FACTOR * 100.0 * max(abs(z2 / z4 - 1.0), abs(d2 / d4 - 1.0))
    z_line = delay = eps_line = z0 = None
    pair = None
    if not no_ref:
        z_line, delay, eps_line = _line_terms(c, c0)
        if len(names) == 1:
            z0 = z_line
        elif len(names) == 2 and not no_refs:
            try:
                pair = pair_modes(c, c0, max_asymmetry_rel=max(est / 100.0, ASYMMETRY_WARN))
            except ValueError:
                pair = None
    kb = [(n, _kb(c, c0, j)) for j, n in enumerate(names) if j > 0]
    refs = list(r.reference_names)
    to_ref0 = r.c0_to_reference_f_per_m
    for name in built.held + tuple(n for n in refs if n.startswith(f"reference:{FAR_PREFIX}")):
        j = refs.index(name)
        kb.append((name, 0.25 * (to_ref[0, j] / c[0, 0] + to_ref0[0, j] / c0[0, 0])))
    warnings = list(built.warnings) + list(dict.fromkeys(list(r4.warnings) + list(r.warnings)))
    if retried is not None:
        warnings.append(f"{SNAPPED_TEXT} ({retried}): solved on the second try, a shift below half a "
                        "nanometre")
    target = float(settings.quick_error_pct)      # the quick level's own target: a judgement (_judged)
    walls = _box_share(r, cut)
    reliable = not no_refs and not _over_limit(walls)
    within = reliable and est <= target and not super_quick      # a super quick cut: no target, never within
    text, flag = (SUPER_QUICK_TEXT, "super_quick") if super_quick else (QUICK_TEXT, "quick")
    return CutExtraction(
        cut_key=cut.key, cache_key=key, names=names, nets=tuple(r.nets),
        c_f_per_m=_frozen(c), c0_f_per_m=_frozen(c0), l_h_per_m=_frozen(r.l_h_per_m),
        c_tand_f_per_m=_frozen(r.c_tand_f_per_m), z_line_ohm=z_line, delay_s_per_m=delay,
        eps_eff_line=eps_line, z0_ohm=z0, pair=pair, kb=tuple(kb), held=built.held, floating=built.floating,
        estimate_pct=est, estimate_reliable=reliable,
        discretisation_error_pct=est, truncation_error_pct=0.0, target_error_pct=target,
        within_target=within,
        no_reference=no_ref, weak_reference=False,
        box_mm=(built.section.box.x0_mm, built.section.box.x1_mm, built.section.box.z0_mm,
                built.section.box.z1_mm),
        mesh_nodes=(int(r4.mesh.nodes), int(r.mesh.nodes)), solve_s=time.perf_counter() - t0,
        assumptions=ASSUMPTIONS + built.assumptions + tuple(r.assumptions) + (text,),
        warnings=tuple(warnings), skin=None, skin_reason=f"{flag} level: no skin factor",
        quick=not super_quick, super_quick=super_quick,
        z_4h_ohm=None if super_quick or no_ref else float(z4), box_share=walls)


def _snapped(cut: Cut) -> Cut:
    """``cut`` with every copper coordinate rounded to the mesher's grid (GRID_MM)."""
    def q(c: CutCopper) -> CutCopper:
        r = lambda x: round(x / GRID_MM) * GRID_MM          # noqa: E731
        return replace(c, u0_mm=r(c.u0_mm), u1_mm=r(c.u1_mm), z0_mm=r(c.z0_mm), z1_mm=r(c.z1_mm))
    return Cut(q(cut.signal), tuple(q(c) for c in cut.copper), cut.dielectrics, cut.window_mm, cut.masks)


def _solve_cut(cut: Cut, settings: ExtractorSettings, cache: ExtractionCache, key: str) -> CutExtraction:
    """:func:`extract_cut` past the cache lookup: solve (:func:`_cut_result`), store unless its skin factor
    failed unexpectedly."""
    result, store = _cut_result(cut, settings, key)
    problem = cache.put(key, result.to_json()) if store else None
    if problem:
        result = replace(result, warnings=result.warnings + (problem,))
    return result


def probe_beyond(cut: Cut, window_mm: Tuple[float, float], settings: Optional[ExtractorSettings] = None, *,
                 cache: Optional[ExtractionCache] = None,
                 counts: Optional[Dict[str, int]] = None) -> Dict[str, float]:
    """Spec A9's probe: the near-end coupling into the line of each net's copper (and of floating
    copper) in ``cut`` lying entirely outside ``window_mm``, by one solve on the coarsest mesh level,
    the other nets' copper at 0 V, floating islands inside the window charge-neutral (module docstring).
    Empty when there is no such copper."""
    settings = ExtractorSettings() if settings is None else settings
    if not _has_beyond(cut, window_mm):
        return {}
    cache = default_cache() if cache is None else cache
    key = _probe_key(cut, window_mm, settings)
    stored = _stored_kb(cache.get(key))
    if stored is not None:
        return stored
    if counts is not None:
        counts["probes"] = counts.get("probes", 0) + 1
    out = _probe_job(cut, window_mm, settings)
    cache.put(key, {"kb": out})
    return out


def _stored_kb(stored: Optional[dict]) -> Optional[Dict[str, float]]:
    """A stored probe's couplings, or None when the entry is not one (a miss): a dict of net name to a
    number in [0, 1) (Kb is a quarter of a sum of two capacitance ratios each below 1)."""
    kb = stored.get("kb") if isinstance(stored, dict) else None
    if not isinstance(kb, dict):
        return None
    out: Dict[str, float] = {}
    for net, v in kb.items():
        if not (isinstance(net, str) and _real(v) and 0.0 <= v < 1.0):
            return None
        out[net] = float(v)
    return out


def _has_beyond(cut: Cut, window_mm: Tuple[float, float]) -> bool:
    lo, hi = window_mm
    return any(c.u0_mm >= hi - GRID_MM or c.u1_mm <= lo + GRID_MM for c in cut.copper
               if c.role in (ROLE_NEIGHBOUR, ROLE_FLOATING))


def _probe_key(cut: Cut, window_mm: Tuple[float, float], settings: ExtractorSettings) -> str:
    """The probe's cache key: the window in the orientation the cut's key stands for (the probe is
    solved there: :func:`cut_cross_section`), so that a cut's probe and its mirror's mirrored probe are
    one key, and the mirror's probe at the same (asymmetric) window another."""
    lo, hi = window_mm
    if cut.key_is_mirror:
        lo, hi = -hi, -lo
    return cache_key(cut, settings, kind=f"probe {_f(lo)} {_f(hi)}")


def _probe_job(cut: Cut, window_mm: Tuple[float, float], settings: ExtractorSettings) -> Dict[str, float]:
    """The probe's solve (:func:`probe_beyond`, no cache): also a pool worker's job."""
    lo, hi = window_mm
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
    return out


def _probe_all(tasks: Sequence[Tuple[Cut, Tuple[float, float]]], settings: ExtractorSettings,
               cache: ExtractionCache, counts: Dict[str, int], runner: "_Runner",
               stage: str = "coupling window probes"
               ) -> List[Tuple[Optional[Dict[str, float]], Optional[Exception]]]:
    """:func:`probe_beyond` of every (doubled cut, window) of ``tasks``, in order, as (result, error):
    cached probes read, every other one solved once (through ``runner``: the pool when there is one)
    and stored as soon as it is solved; the batch counted to ``runner.progress`` as ``stage``."""
    out: List[Tuple[Optional[Dict[str, float]], Optional[Exception]]] = [({}, None) for _ in tasks]
    todo: Dict[str, Tuple[Cut, Tuple[float, float], List[int]]] = {}
    hits: set = set()
    for i, (cut, window) in enumerate(tasks):
        if not _has_beyond(cut, window):
            continue
        key = _probe_key(cut, window, settings)
        if key in todo:
            todo[key][2].append(i)
            continue
        stored = _stored_kb(cache.get(key))
        if stored is not None:
            out[i] = (stored, None)
            hits.add(key)
            continue
        todo[key] = (cut, window, [i])
    jobs = [(cut, window, settings) for cut, window, _ in todo.values()]
    keys = list(todo)
    tick = runner.counter(stage, "probes", len(hits) + len(jobs), len(hits))

    def finished(i: int, found, err) -> None:           # stored as it finishes: a stop keeps it
        if err is None:
            cache.put(keys[i], {"kb": found})
        if tick is not None:
            tick()
    results, pooled = runner.map(_probe_job, jobs, finished)
    counts["probes"] = counts.get("probes", 0) + len(jobs)
    if pooled:
        counts["probes_parallel"] = counts.get("probes_parallel", 0) + len(jobs)
    for (_, _, where), (found, err) in zip(todo.values(), results):
        for i in where:
            out[i] = (found, err)
    return out


# ---- a channel ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ExtractIssue:
    kind: str
    message: str
    segment: Optional[int] = None
    section: Optional[int] = None


@dataclass(frozen=True)
class CellInfo:
    """A cell of the accuracy target (module docstring "Accuracy target"): the edge it was cut for (``t_r_s``,
    0-100 %), the fraction and the bound β it was closed by, its ``pieces`` (the profile's, after pruning
    and subdivision), its delay over t_r, ``eps_pct`` (its pieces' delay-weighted mean |ln(Z_i/Z̄)| on the
    profile, × 100) and ``waveform_term_pct_of_swing`` (ε·τ/t_r × 100: what averaging it may move the
    waveform by, to first order, plus ``piece_term_pct_of_swing``: each piece's own
    (variation/2)·τ_i/t_r × 100, the same bound inside a piece the profile takes as one value); its value
    before calibration (``z_profile_ohm``, ``delay_profile_s_per_m``) and the calibration (``ratio_z``,
    ``ratio_delay``: the representatives' quick / 8h, mean); the stated error's parts (%): ``rep_pct``
    (the largest of the representatives' own quick estimates), ``calibration_pct`` (their ratios' spread),
    ``noise_pct`` (the 8h noise; 0 when every piece is its own representative), ``variation_pct`` (the
    pieces' length-weighted variation along them), ``relevance_pct`` (the relevance threshold); ``reps``:
    the representative pieces' (start_mm, end_mm); ``extremes``: the lowest and highest piece by profile Z
    inside the cell as (z_ohm, start_mm, end_mm), information, never judged (D4)."""
    t_r_s: float
    fraction: float
    beta_pct: float
    pieces: int
    tau_over_t_r: float
    eps_pct: float
    waveform_term_pct_of_swing: float
    z_profile_ohm: Optional[float]
    delay_profile_s_per_m: Optional[float]
    ratio_z: Optional[float]
    ratio_delay: Optional[float]
    rep_pct: Optional[float]
    calibration_pct: float
    noise_pct: float
    variation_pct: Optional[float]
    relevance_pct: float
    reps: Tuple[Tuple[float, float], ...]
    extremes: Tuple[Tuple[float, float, float], ...] = ()
    calibration: str = ""
    piece_term_pct_of_swing: float = 0.0

    def to_dict(self) -> dict:
        """The cell in a document (the unit in each key's name)."""
        return {"t_r_s": self.t_r_s, "max_delay_fraction_of_t_r": self.fraction,
                "beta_pct_of_swing": self.beta_pct, "pieces_count": self.pieces,
                "delay_over_t_r": self.tau_over_t_r, "eps_pct": self.eps_pct,
                "waveform_term_pct_of_swing": self.waveform_term_pct_of_swing,
                "piece_variation_term_pct_of_swing": self.piece_term_pct_of_swing,
                "z_profile_ohm": self.z_profile_ohm, "delay_profile_s_per_m": self.delay_profile_s_per_m,
                "calibration_ratio_z": self.ratio_z, "calibration_ratio_delay": self.ratio_delay,
                "error_parts": {"representatives_pct": self.rep_pct, "calibration_pct": self.calibration_pct,
                                "noise_8h_pct": self.noise_pct, "variation_pct": self.variation_pct,
                                "relevance_pct": self.relevance_pct},
                "representatives_mm": [list(r) for r in self.reps], "calibration": self.calibration,
                "extremes_not_judged": [{"z_ohm": z, "start_mm": a, "end_mm": b}
                                        for z, a, b in self.extremes]}


@dataclass(frozen=True, eq=False)
class LineSegment:
    """A stretch of line with one set of constants: a section of Task 1.4 at its grown window, or a
    piece of it (window growth re-sections it; a non-uniform piece may be split). Positions along the
    path's track length (mm). ``extraction``: its middle cut's (None: not extracted, see the issues);
    ``variation_pct``: of a non-uniform piece (module docstring), None for a uniform one;
    ``window_mm``: the coupling window used (each side), ``default_window_mm`` where it started,
    ``window_reasons``: why it grew (and, at the cap, that it stopped there); ``window_capped``: its window
    stopped at the cap (``max_window_factor``) with spec A9 not confirmed, copper beyond it not checked;
    ``next_neighbour`` / ``next_kb``: the copper beyond the window with the largest near-end coupling into
    the line (spec A9; None: none within twice the window, or not checked: see ``beyond_probed``);
    ``beyond_probed``: the coupling of the copper beyond the final window was probed (False: not checked, so
    ``next_neighbour`` None does not mean nothing is there: a capped or failed window, a quick section that
    probes nothing (:func:`quick_skips_probes`), a super quick section; a joined or merged segment: every
    section it spans);
    ``blocking``: why it is not within the target whatever the estimate. With an edge time
    (:func:`extract_channel`'s ``t_r_s``): ``reflection_bound_pct_of_swing``, 100 · 2τ/t_r of a
    non-uniform piece (τ its delay: |Γ| ≤ 1 bounds its reflection by this), and
    ``electrically_short``: that bound is within half the waveform budget, so the piece took one cut
    at its middle and no subdivision (module docstring); never within the target.
    ``variation_unmeasured``: why the variation along a non-uniform piece could not be measured (an end
    cut not extracted, or without a reference while the middle cut has one; module docstring), None
    otherwise: unknown, never 0, so no reliable estimate and never within the target (it also blocks).
    ``cut``: the middle cut itself (key ``cut_keys[1]``), for a re-extraction of the same cut with other
    materials (Task 4.1's ranges, :mod:`coppernicus.engine.si.variants`); None only for a segment built
    by hand. Section merging: ``members`` the pieces it stands for, ``spans_sections`` the sections a
    joined or merged segment spans (() its own), and the bounds added to its estimate (None: none):
    ``merge_bound_pct`` (merged at 2h: its members' 2h spread about its cut + COARSE_NOISE_PCT +
    D_REL_THRESHOLD_PCT), ``relevance_bound_pct`` (pruned: D_REL_THRESHOLD_PCT), ``hold_bound_pct`` (far
    copper held in any of its cuts: HOLD_BOUND_PCT). ``loss_cuts``: a cell's own cuts for its loss estimate:
    its representatives', or its pieces' when it is calibrated by its situation (``cut`` is then another
    place's)."""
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
    electrically_short: bool = False
    reflection_bound_pct_of_swing: Optional[float] = None
    variation_unmeasured: Optional[str] = None
    cut: Optional[Cut] = field(default=None, repr=False)
    window_capped: bool = False
    members: int = 1
    spans_sections: Tuple[int, ...] = ()
    merge_bound_pct: Optional[float] = None
    relevance_bound_pct: Optional[float] = None
    hold_bound_pct: Optional[float] = None
    beyond_probed: bool = True
    cell: Optional[CellInfo] = None
    loss_cuts: Tuple[Cut, ...] = field(default=(), repr=False)

    @property
    def length_mm(self) -> float:
        return self.end_mm - self.start_mm

    @property
    def estimate_pct(self) -> Optional[float]:
        if self.extraction is None:
            return None
        e = self.extraction.estimate_pct + (self.variation_pct or 0.0)
        if self.merge_bound_pct is not None:
            e += self.merge_bound_pct
        if self.relevance_bound_pct is not None:
            e += self.relevance_bound_pct
        if self.hold_bound_pct is not None:
            e += self.hold_bound_pct
        return e

    @property
    def estimate_reliable(self) -> bool:
        """The middle cut's estimate is reliable and the variation along the piece is known."""
        return (self.extraction is not None and self.extraction.estimate_reliable
                and self.variation_unmeasured is None)

    @property
    def error_estimate_pct(self) -> Optional[float]:
        return self.estimate_pct if self.estimate_reliable else None

    @property
    def error_text(self) -> str:
        if self.cell is not None:
            return _cell_text(self)
        level = _level_of(self.extraction)
        coarse = {"quick": "4h", "super_quick": "8h"}.get(level, "2h")
        text = _error_text(self.estimate_pct, self.estimate_reliable, level)
        if self.variation_pct is not None and self.estimate_reliable:
            text += (f"; includes the {self.variation_pct:.2g} % variation along the segment (a bound when Z "
                     "and delay vary monotonically; outside that validation)")
        if self.electrically_short:
            text += (f"; electrically short (its reflection at most {self.reflection_bound_pct_of_swing:.2g} "
                     "% of the swing whatever its impedance): one cut at its middle, its variation along it "
                     "not measured")
        if self.variation_unmeasured is not None:
            text += f"; its variation along it not measured ({self.variation_unmeasured}): unknown, not 0"
        if self.merge_bound_pct is not None:
            text += (f"; includes {self.merge_bound_pct:.2g} % for the {self.members} pieces merged into it "
                     f"(their {coarse} spread about its cut, the {coarse} noise and the relevance threshold)")
        elif self.relevance_bound_pct is not None:
            text += (f"; includes {self.relevance_bound_pct:.2g} % for copper beyond the relevance distance "
                     "(its cut stands for cuts that differ only there)")
        if self.hold_bound_pct is not None:
            text += (f"; includes {self.hold_bound_pct:.2g} % for far copper held at 0 V in its cuts (the "
                     "far hold's bound, a departure from spec A2: see the assumptions)")
        return text

    @property
    def within_target(self) -> bool:
        e = self.error_estimate_pct
        return (e is not None and not self.blocking and not self.electrically_short
                and not self.extraction.super_quick                     # type: ignore[union-attr]
                and e <= self.extraction.target_error_pct)        # type: ignore[union-attr]


def _cell_text(seg: "LineSegment") -> str:
    """A cell's error in words: the stated bound and its parts, or why it has none."""
    c = seg.cell
    assert c is not None
    if not seg.estimate_reliable:
        head = NO_RELIABLE_ESTIMATE
    else:
        head = f"±{seg.estimate_pct:.2g} % (accuracy target cell, stated bound)"
    parts = [f"representatives' quick estimate {c.rep_pct:.2g} %" if c.rep_pct is not None else
             "representatives not extracted",
             f"calibrated by {c.calibration}" if c.calibration else "",
             f"calibration spread {c.calibration_pct:.2g} %", f"8h noise {c.noise_pct:.2g} %",
             (f"variation {c.variation_pct:.2g} %" if c.variation_pct is not None
              else "variation not measured"),
             f"relevance {c.relevance_pct:.2g} %"]
    text = (f"{head}; a cell of {c.pieces} piece(s), {c.tau_over_t_r:.2g} t_r of delay (cells close at "
            f"{c.fraction:g} t_r, never inside a piece; t_r {c.t_r_s * 1e12:.4g} ps): "
            + ", ".join(x for x in parts if x))
    if c.extremes:
        text += ("; its pieces' extremes on the 8h profile (shown, not judged): "
                 + ", ".join(f"{z:.4g} Ω at {a:.4g}..{b:.4g} mm" for z, a, b in c.extremes))
    return text


@dataclass(frozen=True, eq=False)
class ChannelExtraction:
    """The line constants of one path (:func:`extract_channel`): its segments in path order, the
    regions (Task 1.4's, for Task 1.6), every distinct cut's extraction by cut key, the issues (Task
    1.4's and the extractor's), the assumptions and warnings (data, global constraint 4), times and
    cache counts; ``relevance``: the relevance distance of each layer situation (section merging; review M4:
    its d_rel, the spreads solved and any failure)."""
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
    relevance: Tuple[Relevance, ...] = ()
    target: Optional[dict] = None

    @property
    def within_target(self) -> bool:
        return all(s.within_target for s in self.segments)

    def accuracy(self) -> dict:
        """The line's length by accuracy (Task 1.8's length-weighted summary), mm and % of the length:
        within the target, electrically short (one cut, its reflection bounded; never within the target),
        and the rest (not within the target)."""
        total = math.fsum(s.length_mm for s in self.segments)
        within = math.fsum(s.length_mm for s in self.segments if s.within_target)
        short = math.fsum(s.length_mm for s in self.segments if s.electrically_short)
        rest = math.fsum(s.length_mm for s in self.segments if not (s.within_target or s.electrically_short))

        def pct(x: float) -> float:
            return 100.0 * x / total if total > 0 else 0.0

        return {"length_mm": total, "within_target_mm": within, "electrically_short_mm": short,
                "not_within_target_mm": rest, "within_target_pct": pct(within),
                "electrically_short_pct": pct(short), "not_within_target_pct": pct(rest)}

    def summary(self) -> dict:
        """Plain data for a report: per segment its span, layer, window, Z, delay, error text, Kb."""
        out = []
        for s in self.segments:
            e = s.extraction
            out.append({
                "index": s.index, "start_mm": s.start_mm, "end_mm": s.end_mm, "layer": s.layer,
                "window_mm": s.window_mm, "window_reasons": list(s.window_reasons),
                "window_capped": s.window_capped, "z_ohm": None if e is None else e.z_line_ohm,
                "delay_ps_per_mm": None if e is None or e.delay_s_per_m is None else e.delay_s_per_m * 1e9,
                "error": s.error_text, "within_target": s.within_target,
                "next_neighbour": s.next_neighbour, "next_kb": s.next_kb, "beyond_probed": s.beyond_probed,
                "kb": {} if e is None else dict(e.kb), "blocking": list(s.blocking),
                "electrically_short": s.electrically_short,
                "reflection_bound_pct_of_swing": s.reflection_bound_pct_of_swing})
        return {"net": self.net, "segments": out, "issues": [(i.kind, i.message) for i in self.issues],
                "within_target": self.within_target, "timing_s": dict(self.timing_s),
                "counts": dict(self.counts), "accuracy": self.accuracy()}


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
    electrically_short: bool = False
    unknown_split: bool = False                 # a half of a piece split because its variation was unknown
    unmeasured: Optional[str] = None            # why its variation is still unknown (final)
    sections: Tuple[int, ...] = ()              # the grown sections it spans (joined or merged; () its own)
    pruned: bool = False                        # stands for cuts that differ only beyond d_rel
    members: int = 1                            # pieces merged into it (section merging)
    merge_spread_pct: Optional[float] = None    # its members' cuts against its cut at 2h (merged)
    as_straight: bool = False                   # a tight arc with the cuts of a straight track (_straighten)

    def samples(self) -> List[Tuple[float, Optional[float]]]:
        """(position, toward) of the cuts that describe it."""
        mid = 0.5 * (self.start_mm + self.end_mm)
        if self.uniform:
            return [(mid, None)]
        return [(self.start_mm, self.end_mm), (mid, None), (self.end_mm, self.start_mm)]


def _as_straight(cut: Cut) -> Cut:
    """The cut of a straight track over the copper ``cut`` shows on its wider side: that side and the mirror
    image of its reference copper, as far on each side of the line. Copper of another net goes on past the
    line only where it is under or over the line itself; beside it, it is there once."""
    if cut.window_mm[1] > -cut.window_mm[0]:
        cut = cut.mirror()                      # the wider side at u < 0
    lo, copper = cut.window_mm[0], []
    for c in cut.copper:
        if c.u1_mm >= 0.0 > c.u0_mm:
            copper.append(replace(c, u1_mm=-c.u0_mm))
        elif c.u0_mm < 0.0:
            copper += [c, c.mirrored()] if c.role == ROLE_REFERENCE else [c]
    return Cut(cut.signal, tuple(copper), cut.dielectrics, (lo, -lo), cut.masks)


def _straighten(pieces: Sequence[_Piece], batch: "_Batch", cutter: PathCutter) -> None:
    """Give the pieces of ``pieces`` in a tight arc with an extracted cut that has no reference, though the
    line faces a plane of a confirmed reference net on the board all along them (``LineHeight.arc_mm``: only
    the cut's edge at the arc's centre hides it), the cuts of a straight track (:func:`_as_straight`),
    extracted here, in place. They are not judged (:data:`AS_STRAIGHT`). Any other piece without a reference
    stays as it is, and so is refused."""
    sides = ("cut_start", "cut", "cut_end")

    def bare(c: Cut) -> bool:
        e = batch.get(c)
        return e is not None and e.no_reference
    those = []
    for p in pieces:
        narrow = [(p, x, getattr(p, x)) for x in sides if _one_sided(getattr(p, x).window_mm)]
        if narrow and (p.as_straight or any(bare(c) for *_, c in narrow)):
            those.append((p, narrow))
    if not those:
        return
    heights = line_heights(cutter, (cutter.net,))

    def faced(p: _Piece) -> bool:
        over = [h for h in heights if min(h.end_mm, p.end_mm) - max(h.start_mm, p.start_mm) > EVENT_TOL_MM]
        return bool(over) and all(h.arc_mm is not None for h in over)
    swaps = [(*x, _as_straight(x[2])) for p, narrow in those if faced(p) for x in narrow]
    batch.run([c for *_, c in swaps], "cut extractions, tight arcs taken as straight")
    for p, side, old, new in swaps:
        setattr(p, side, new)
        p.as_straight = True
        batch.replaced.add(old.key)


def _not_judged(e: Optional[CutExtraction]) -> Optional[CutExtraction]:
    """``e`` of a piece with a straight track's cuts: its value stays, its error is no bound."""
    if e is None:
        return None
    return replace(e, estimate_reliable=False, within_target=False,
                   matrix_estimate_reliable=None if e.matrix_estimate_reliable is None else False)


def _pieces(cutter: PathCutter, window: Optional[float], a: float, b: float) -> List[_Piece]:
    """The sections at ``window`` over [a, b] (path positions), cut at a and b."""
    out = []
    for t in cutter.sections_over(window, a, b):        # those that may overlap [a, b], in order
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


#: The end of a section's part where a stretch to extract ends (:func:`sections_within`): nothing joins there.
STRETCH_END = "stretch_end"


def sections_within(cutter: PathCutter, window_mm: Optional[float], stretches: Spans) -> Tuple[Section, ...]:
    """The path's sections at ``window_mm``, cut to ``stretches`` (path spans, mm, in order and apart): each
    part a section with its own cuts, length and its section's index. A part that ends at a stretch's end
    says so (:data:`STRETCH_END`), so that no piece is joined over what lies between two stretches."""
    out: List[Section] = []
    last = -math.inf
    for a, b in stretches:
        if not (last <= a < b):
            raise ValueError(f"the stretches must be in order and apart: {a:g}..{b:g} mm after {last:g} mm")
        last = b
        for t in cutter.sections_over(window_mm, a, b):
            lo, hi = max(a, t.start_mm), min(b, t.end_mm)
            if hi - lo <= EVENT_TOL_MM:
                continue
            if lo == t.start_mm and hi == t.end_mm:
                out.append(t)
                continue
            at_lo, at_hi = lo - t.start_mm > EVENT_TOL_MM, t.end_mm - hi > EVENT_TOL_MM
            cs, cm, ce = t.cut_start, t.cut, t.cut_end
            if not t.uniform and (at_lo or at_hi):
                cs = cutter.cut(lo, window_mm, toward_mm=hi) if at_lo else cs
                ce = cutter.cut(hi, window_mm, toward_mm=lo) if at_hi else ce
                cm = cutter.cut(0.5 * (lo + hi), window_mm)
            pieces, at = [], t.start_mm
            for p in t.pieces:
                x, y = max(lo - at, 0.0), min(hi - at, p.end_mm - p.start_mm)
                if y > x:
                    pieces.append(replace(p, start_mm=p.start_mm + x, end_mm=p.start_mm + y))
                at += p.end_mm - p.start_mm
            out.append(replace(
                t, start_mm=lo, end_mm=hi, pieces=tuple(pieces), cut_start=cs, cut=cm, cut_end=ce,
                start=Boundary(STRETCH_END, lo) if at_lo else t.start,
                end=Boundary(STRETCH_END, hi) if at_hi else t.end,
                references=t.references if cm is t.cut else cutter.references(cm)))
    for i in range(len(out) - 1):               # stretches that end on a section's end
        if out[i + 1].start_mm - out[i].end_mm > EVENT_TOL_MM and out[i].end.kind in JOINABLE:
            out[i] = replace(out[i], end=Boundary(STRETCH_END, out[i].end_mm))
    return tuple(out)


def _reaches_side_wall(cut: Cut) -> bool:
    lo, hi = cut.window_mm
    return any(c.role == ROLE_REFERENCE and (c.u0_mm <= lo + GRID_MM or c.u1_mm >= hi - GRID_MM)
               for c in cut.copper)


@dataclass(frozen=True)
class Relevance:
    """The relevance distance of one layer situation (:func:`situation_key`): ``d_rel_mm`` from the line's
    edge (None: not found on the grid, ``why`` says so; nothing is pruned, held or kept from growing
    there), ``h_mm`` the layer's h, ``spreads`` the (d / h, |ΔZ| %, |Δτ| %) solved between the extremes
    (None: a cut not extracted), ``layer`` the line's layer, ``failures`` the d_rel solves that failed (the
    grid point and the error; review M4)."""
    h_mm: float
    d_rel_mm: Optional[float]
    spreads: Tuple[Tuple[float, Optional[float], Optional[float]], ...]
    why: str = ""
    layer: str = ""
    failures: Tuple[str, ...] = ()

    @property
    def d_rel_h(self) -> Optional[float]:
        return None if self.d_rel_mm is None else self.d_rel_mm / self.h_mm


def _slabs(cut: Cut) -> List[CutCopper]:
    """The reference copper on copper layers that spans the line's width (its planes in the cut)."""
    s = cut.signal
    return [c for c in cut.copper if c.role == ROLE_REFERENCE and c.layer
            and c.u0_mm <= s.u0_mm + GRID_MM and c.u1_mm >= s.u1_mm - GRID_MM]


def situation_key(cut: Cut) -> tuple:
    """The layer situation of a cut, for d_rel: the line's layer, its z and width, the facing z of the
    nearest plane below and above it (None: none), every plane spanning the line (z and layer), and the
    cut's dielectric bands and solder masks: everything :func:`_d_rel_cuts` builds from, but the copper
    layers it fills (their union over the situation's sections, :func:`_situation_layers`), so that one
    situation's d_rel cuts do not depend on which of its sections comes first (Step F review M3)."""
    s = cut.signal
    slabs = _slabs(cut)
    below = max((c.z1_mm for c in slabs if c.z1_mm <= s.z0_mm + GRID_MM), default=None)
    above = min((c.z0_mm for c in slabs if c.z0_mm >= s.z1_mm - GRID_MM), default=None)
    r = lambda x: None if x is None else round(x, 6)          # noqa: E731
    planes = tuple(sorted({(r(c.z0_mm), r(c.z1_mm), c.layer) for c in slabs}))
    return (s.layer, r(s.z0_mm), r(s.z1_mm), r(s.u1_mm - s.u0_mm), r(below), r(above), planes,
            cut.dielectrics, cut.masks)


def _copper_layers(cut: Cut) -> set:
    """The copper layers (z0, z1, layer) of ``cut``: its line's and every layer with copper in it."""
    s = cut.signal
    return {(c.z0_mm, c.z1_mm, c.layer) for c in cut.copper if c.layer} | {(s.z0_mm, s.z1_mm, s.layer)}


def _situation_layers(sections: Sequence[Section]) -> Dict[tuple, set]:
    """Per layer situation, the union of the copper layers over its sections' start, middle and end cuts
    (review M3: the fill of d_rel's "most capacitance" extreme covers every copper layer any of them has,
    whatever the order of the sections: the conservative side, filling more never lowers the spread)."""
    out: Dict[tuple, set] = {}
    for sec in sections:
        k = situation_key(sec.cut)
        for c in (sec.cut_start, sec.cut, sec.cut_end):
            out.setdefault(k, set()).update(_copper_layers(c))
    return out


def lateral_gap_mm(c: CutCopper, cut: Cut) -> float:
    """How far ``c`` lies across from the line's edge (0: over or under it)."""
    s = cut.signal
    return max(c.u0_mm - s.u1_mm, s.u0_mm - c.u1_mm, 0.0)


def _owners(cut: Cut) -> Dict[tuple, List[CutCopper]]:
    """``cut``'s other copper by owner: a neighbour or reference net by (role, net), floating copper by
    connected island (:func:`_islands`): the conductors the extraction builds (a net, an island)."""
    group: Dict[int, int] = {}
    loose = [c for c in cut.copper if c.role == ROLE_FLOATING]
    for g, island in enumerate(_islands(loose)):
        for i in island:
            group[id(loose[i])] = g
    owners: Dict[tuple, List[CutCopper]] = {}
    for c in cut.copper:
        owner = (c.role, c.net) if c.role != ROLE_FLOATING else ("island", group[id(c)])
        owners.setdefault(owner, []).append(c)
    return owners


def held_far(cut: Cut, d_rel_mm: float) -> Tuple[Cut, int]:
    """``cut`` with other-net copper (a neighbour net or a floating island) lying wholly beyond ``d_rel_mm``
    of the line held at 0 V (role reference, net FAR_PREFIX + its net), and how many rectangles; ``cut``
    itself when none. A net or island is held whole or not at all (Step F review C1): only when every one of
    its rectangles in the cut lies beyond d_rel and none is cut by the window (a net the window cuts is held
    at 0 V whole by the extraction already, "held:NET"). Holding only its far part would leave its near part
    a free conductor of its own: no longer one equipotential, so not bounded by d_rel (measured up to 1.5 %
    on Z)."""
    clipped = {id(c) for c in cut.clipped()}
    hold = set()
    for (role, _), rects in _owners(cut).items():
        if role in (ROLE_NEIGHBOUR, "island") and all(
                id(c) not in clipped and lateral_gap_mm(c, cut) > d_rel_mm for c in rects):
            hold |= {id(c) for c in rects}
    if not hold:
        return cut, 0
    cop = tuple(replace(c, role=ROLE_REFERENCE, net=FAR_PREFIX + (c.net or "floating copper"))
                if id(c) in hold else c for c in cut.copper)
    return Cut(cut.signal, cop, cut.dielectrics, cut.window_mm, cut.masks), len(hold)


def _is_held(cut: Cut) -> bool:
    """Whether ``cut`` holds far copper (:func:`held_far`)."""
    return any(c.role == ROLE_REFERENCE and c.net and c.net.startswith(FAR_PREFIX) for c in cut.copper)


def _hold_piece(p: "_Piece", d_rel_mm: float, window_mm: float) -> None:
    """The far hold on a final piece's cuts whose window is ``window_mm`` either side (in place)."""
    for attr in ("cut_start", "cut", "cut_end"):
        c0 = getattr(p, attr)
        if abs(0.5 * (c0.window_mm[1] - c0.window_mm[0]) - window_mm) > GRID_MM:
            continue
        setattr(p, attr, held_far(c0, d_rel_mm)[0])


def _hold_counts(final: Sequence[Sequence["_Piece"]]) -> Tuple[int, int]:
    """(the final pieces with far copper held in any of their cuts, start, middle or end; the sections they
    lie in): Step F review I3, counted once the subdivision is done."""
    pieces = sections = 0
    for mine in final:
        held = [p for p in mine if any(_is_held(c) for c in (p.cut_start, p.cut, p.cut_end))]
        pieces += len(held)
        sections += bool(held)
    return pieces, sections


def hold_factors_text() -> str:
    """The held window classes as text ("4", "no")."""
    return " or ".join(f"{f:g}" for f in HOLD_WINDOW_FACTORS) or "no"


def _held_sections(grown, relevance: Dict[tuple, Relevance]) -> Dict[int, float]:
    """The grown sections the far hold applies to (their window class in HOLD_WINDOW_FACTORS), with their
    d_rel (mm)."""
    out: Dict[int, float] = {}
    for k, (s, w0, g, _) in enumerate(grown):
        r = relevance.get(situation_key(s.cut))
        if r is None or r.d_rel_mm is None or w0 <= 0.0:
            continue
        if any(abs(math.log2(g.window / w0) - math.log2(f)) < 0.5 for f in HOLD_WINDOW_FACTORS):
            out[k] = r.d_rel_mm
    return out


def _d_rel_cuts(rep: Cut, w0: float, h: float, layers: Optional[set] = None) -> List[Tuple[float, Cut, Cut]]:
    """The two extremes at each grid distance d (D_REL_GRID_H) that fits the default window ``w0``: the
    line of ``rep``, its planes across the whole window, the bands and masks of ``rep``; "fill" adds 0 V
    copper beyond d on every copper layer of ``layers`` ((z0, z1, layer); None: those of ``rep``) not a
    plane's (both sides), "empty" cuts every plane at d."""
    s = rep.signal
    w = s.u1_mm - s.u0_mm
    lo, hi = -w0, w0
    sig = CutCopper(ROLE_SIGNAL, D_REL_LINE_NET, s.layer, -0.5 * w, 0.5 * w, s.z0_mm, s.z1_mm)
    by_z = {}
    for c in _slabs(rep):
        by_z.setdefault((c.z0_mm, c.z1_mm), CutCopper(ROLE_REFERENCE, D_REL_ZERO_NET, c.layer, lo, hi,
                                                       c.z0_mm, c.z1_mm))
    planes = tuple(by_z[k] for k in sorted(by_z))
    layers = sorted(_copper_layers(rep) if layers is None else layers)
    out = []
    for d in D_REL_GRID_H:
        u, ul = sig.u1_mm + d * h, sig.u0_mm - d * h
        if u + w >= hi - GRID_MM:
            break
        fill = planes + tuple(CutCopper(ROLE_REFERENCE, D_REL_ZERO_NET, lay, a, b, z0, z1)
                              for z0, z1, lay in layers if (z0, z1) not in by_z
                              for a, b in ((lo, ul), (u, hi)))
        empty = tuple(CutCopper(ROLE_REFERENCE, D_REL_ZERO_NET, p.layer, ul, u, p.z0_mm, p.z1_mm)
                      for p in planes)
        out.append((d, Cut(sig, fill, rep.dielectrics, (lo, hi), rep.masks),
                    Cut(sig, empty, rep.dielectrics, (lo, hi), rep.masks)))
    return out


def relevance_threshold_pct(settings: ExtractorSettings) -> float:
    """The relevance threshold of ``settings``' level: SUPER_QUICK_D_REL_THRESHOLD_PCT on the super quick
    level, TARGET_D_REL_THRESHOLD_PCT with an accuracy target, else D_REL_THRESHOLD_PCT."""
    if settings.target_pct is not None:
        return TARGET_D_REL_THRESHOLD_PCT
    return SUPER_QUICK_D_REL_THRESHOLD_PCT if settings.super_quick else D_REL_THRESHOLD_PCT


def _d_rel_h(spreads: Sequence[Tuple[float, float]], threshold_pct: float = D_REL_THRESHOLD_PCT
             ) -> Optional[float]:
    """d_rel / h from the (d / h, spread %) of the grid in order (inf: unknown): the first grid point whose
    spread and the next one's are within ``threshold_pct`` (D_REL_THRESHOLD_PCT; the grid check: a single
    point at the noise floor does not decide); the decay between it and the point before (above the threshold)
    interpolated log-linearly to the threshold. None: no such point."""
    t = threshold_pct
    for i in range(len(spreads) - 1):
        d, x = spreads[i]
        if x <= t and spreads[i + 1][1] <= t:
            if i == 0:
                return d
            d0, x0 = spreads[i - 1]
            if not math.isfinite(x0) or x <= 0.0:
                return d
            return d0 + (d - d0) * math.log(x0 / t) / math.log(x0 / x)
    return None


def _d_rel_job(cut: Cut, settings: ExtractorSettings) -> Tuple[float, float]:
    """A d_rel cut's line Z (Ω) and delay (s/m), with full accuracy (3 levels, box; no skin): also a pool
    worker's job."""
    ex = extract_section(cut_cross_section(cut, settings).section, settings.mesh, settings.control)
    if _LINE_SCOPED and ex.line is not None:          # the line's own orders, as the extraction's values
        return float(ex.line.z_ohm), float(ex.line.delay_s_per_m)
    z, d, _ = _line_terms(np.asarray(ex.c_f_per_m), np.asarray(ex.c0_f_per_m))
    return float(z), float(d)


def _stored_line(stored: Optional[dict]) -> Optional[Tuple[float, float]]:
    """A stored d_rel cut's (Z, delay), or None when the entry is not one (a miss)."""
    z = stored.get("z_line_ohm") if isinstance(stored, dict) else None
    d = stored.get("delay_s_per_m") if isinstance(stored, dict) else None
    if not (_real(z) and _real(d) and z > 0 and d > 0):
        return None
    return float(z), float(d)


def _relevance_plan(cutter: PathCutter, sections: Sequence[Section], check=None,
                    among: Optional[Sequence[Section]] = None
                    ) -> Dict[tuple, Tuple[float, Cut, List[Tuple[float, Cut, Cut]]]]:
    """Per layer situation of ``sections``: its h, its first section's cut and its d_rel cuts
    (:func:`_d_rel_cuts`, filled over :func:`_situation_layers`; none where no plane spans the line).
    ``check()`` per section. ``among``: only the situations of these sections, each as it is on all of
    ``sections`` (the same cuts, hence the same cache keys)."""
    wanted = None if among is None else {situation_key(s.cut) for s in among}
    union = _situation_layers(sections)
    reps: Dict[tuple, Tuple[float, Cut, List[Tuple[float, Cut, Cut]]]] = {}
    for s in sections:
        if check is not None:
            check()
        k = situation_key(s.cut)
        if k in reps or (wanted is not None and k not in wanted):
            continue
        w0 = cutter.layer_window_mm(s.layer_id)
        h = w0 / DEFAULT_WINDOW_H_FACTOR
        reps[k] = (h, s.cut, _d_rel_cuts(s.cut, w0, h, union[k]) if _slabs(s.cut) else [])
    return reps


def relevance_cut_keys(cutter: PathCutter, sections: Sequence[Section], settings: ExtractorSettings,
                       among: Optional[Sequence[Section]] = None) -> set:
    """The cache keys (kind "d_rel") of every d_rel cut that :func:`extract_channel` solves for ``sections``
    (the sections at the starting window: an estimate's count; W I2 of the Step E review); ``among``: for
    those of them it extracts (:func:`_relevance_plan`)."""
    plan = _relevance_plan(cutter, sections, among=among)
    return {cache_key(c, settings, kind="d_rel") for _, _, grid in plan.values()
            for _, f, e in grid for c in (f, e)}


def _relevance(cutter: PathCutter, sections: Sequence[Section], settings: ExtractorSettings,
               cache: ExtractionCache, runner: "_Runner", counts: Dict[str, int],
               notes: Optional[List[str]] = None, among: Optional[Sequence[Section]] = None
               ) -> Dict[tuple, Relevance]:
    """d_rel of every layer situation of ``sections`` (of those of ``among``, when given:
    :func:`_relevance_plan`; :class:`Relevance`): its cuts' line Z and delay
    with full accuracy (:func:`_d_rel_job`) through ``cache`` (kind "d_rel"), the uncached ones in a pool
    of its own when ``runner`` has several workers (closed here: the channel's own pool starts as it did
    without), counted apart (``d_rel_solves``, ``d_rel_failures``, ``d_rel_situations``, and the cache's
    counters over them prefixed ``d_rel_``: review M12). A failed solve is in its situation's
    ``Relevance.failures`` (its error) and in ``notes``, as a cache write problem is (never dropped)."""
    before = dict(cache.stats)
    reps = _relevance_plan(cutter, sections, runner.check, among)
    got: Dict[str, Optional[Tuple[float, float]]] = {}
    todo: Dict[str, Cut] = {}
    for _, _, grid in reps.values():
        for _, f, e in grid:
            for c in (f, e):
                key = cache_key(c, settings, kind="d_rel")
                if key in got or key in todo:
                    continue
                stored = _stored_line(cache.get(key))
                if stored is not None:
                    got[key] = stored
                else:
                    todo[key] = c
    keys = list(todo)
    problems: Dict[int, Optional[str]] = {}
    own = _Runner(runner.workers, runner.cancelled, runner.progress)
    tick = own.counter("relevance distance solves", "cuts", len(got) + len(todo), len(got))

    def finished(i: int, zd, err) -> None:              # stored as it finishes: a stop keeps it
        if err is None:
            problems[i] = cache.put(keys[i], {"z_line_ohm": zd[0], "delay_s_per_m": zd[1]})
        if tick is not None:
            tick()
    try:
        results, _ = own.map(_d_rel_job, [(c, settings) for c in todo.values()], finished)
    finally:
        own.close()
    errors: Dict[str, str] = {}
    for i, (key, (zd, err)) in enumerate(zip(todo, results)):
        got[key] = None if err is not None else zd                  # type: ignore[assignment]
        if err is None:
            problem = problems[i]
            if problem and notes is not None:
                notes.append(f"relevance distance: {problem}")
        else:
            errors[key] = str(err)
    after = cache.stats
    counts.update({f"d_rel_{k}": after[k] - before.get(k, 0) for k in after})
    counts["d_rel_solves"] = len(todo) - len(errors)
    counts["d_rel_failures"] = len(errors)
    counts["d_rel_situations"] = len(reps)
    out = {}
    for k, (h, rep, grid) in reps.items():
        rows, spreads, failures = [], [], []
        for d, f, e in grid:
            kf, ke = cache_key(f, settings, kind="d_rel"), cache_key(e, settings, kind="d_rel")
            a, b = got[kf], got[ke]
            if a is None or b is None:
                failures += [f"{d:g} h: {errors[x]}" for x in (kf, ke) if x in errors]
                rows.append((d, None, None))
                spreads.append((d, math.inf))
                continue
            dz, dt = 100.0 * abs(b[0] / a[0] - 1.0), 100.0 * abs(b[1] / a[1] - 1.0)
            rows.append((d, dz, dt))
            spreads.append((d, max(dz, dt)))
        threshold = relevance_threshold_pct(settings)
        dh = _d_rel_h(spreads, threshold)
        why = "" if dh is not None else "no plane spans the line" if not grid else (
            f"the spread is not within {threshold:g} % at two grid points in a row up to "
            f"{grid[-1][0]:g} h" + (f" ({len(failures)} d_rel solve(s) failed)" if failures else ""))
        out[k] = Relevance(h, None if dh is None else dh * h, tuple(rows), why, rep.signal.layer,
                           tuple(failures))
        if failures and notes is not None:
            notes.append(f"relevance distance on {rep.signal.layer}: {len(failures)} solve(s) failed ("
                         + "; ".join(failures[:3]) + "): nothing pruned or held where it is not found")
    return out


def _near_clipped(cut: Cut, d_rel_mm: Optional[float]) -> List[str]:
    """The nets (and "floating copper") cut by the window's edge that count for spec A9's growth: all of
    them without d_rel; with it, those of which some copper lies within d_rel of the line's edge (a net or
    floating island cut by the edge is held at 0 V whole, so its near copper must not be)."""
    clipped = [c for c in cut.clipped() if c.role in (ROLE_NEIGHBOUR, ROLE_FLOATING)]
    if d_rel_mm is None or not clipped:
        return sorted({c.net or "floating copper" for c in clipped})
    near = set()
    nets = {c.net for c in clipped if c.role == ROLE_NEIGHBOUR}
    for net in nets:
        if any(lateral_gap_mm(c, cut) <= d_rel_mm for c in cut.copper
               if c.role == ROLE_NEIGHBOUR and c.net == net):
            near.add(net)
    loose = [c for c in cut.copper if c.role == ROLE_FLOATING]
    cut_ids = {id(c) for c in clipped}
    for island in _islands(loose):
        mine = [loose[i] for i in island]
        if any(id(c) in cut_ids for c in mine) and any(lateral_gap_mm(c, cut) <= d_rel_mm for c in mine):
            near.add("floating copper")
    return sorted(near)


@dataclass
class _Window:
    window: float
    pieces: List[_Piece]
    reasons: List[str]
    left: List[str]                       # reasons known to hold at the final window (at the cap)
    clipped: List[str]                    # cut by the final window's edge
    beyond_kb: Dict[str, float]           # at the final window ({} at the cap: not checked)
    reference_beyond: bool
    failed: Optional[str] = None
    capped: bool = False                  # stopped at the cap, spec A9 not confirmed there
    probed: bool = True                   # coupling beyond the final window probed (not: quick with d_rel)


_WALK, _CUTS, _PROBES = "walk", "cuts", "probes"           # what a _grow generator asks for


def _grow(cutter: PathCutter, s: Section, w0: float, settings: ExtractorSettings,
          d_rel_mm: Optional[float] = None, probe: bool = True):
    """Spec A9's window of section ``s`` (module docstring), as a generator: each round it first yields
    (_WALK, the doubled window), to be sent None once the driver may have walked it over every section that
    asks for it (:meth:`PathCutter.walk_ahead`), and
    (_CUTS, the cuts it will take: (position, window, toward) each), to be sent None once the
    driver may have evaluated them together with other sections' (the cutter keeps them); then, when
    it needs probes, (_PROBES, the probes: the doubled cut and the window, per sample cut in order, up
    to the first copper cut by the window's edge), to be sent their results (each net's Kb) in the
    same order; it returns the :class:`_Window`. A window whose doubled window would pass the cap is
    final, its doubled window never walked (module docstring: a capped section). With ``d_rel_mm``
    (section merging), copper cut by the window's edge counts only when its net or floating island has
    copper within d_rel of the line (:func:`_near_clipped`). ``probe`` False (the quick level where d_rel is
    known and the section starts at a window at least its layer's default, the window d_rel was measured in;
    owner ruling 2026-12-07): no probe is solved, the window grows for the two geometric reasons only and the
    copper beyond it is not checked (its effect on the line's Z is within the d_rel bound, since such a
    window reaches beyond d_rel; its coupling Kb is not known). A narrower starting window (a smaller
    ``si.options.window_mm``) is probed as at the full level: copper wholly between it and d_rel would
    otherwise be neither cut by its edge nor checked."""
    w, reasons = w0, []
    cap = settings.max_window_factor * w0 * (1 + 1e-12)
    while True:
        w2 = WINDOW_GROWTH * w
        if w2 > cap:                        # the cap: spec A9 is not checked here (no wider walk)
            pieces = _pieces(cutter, w, s.start_mm, s.end_mm)
            samples = sorted({p_ for p in pieces for p_ in p.samples()},
                             key=lambda x: (x[0], -1 if x[1] is None else x[1]))
            wanted = [(pos, w, toward) for pos, toward in samples]
            yield _CUTS, wanted
            clipped = {n for cut in cutter.cuts(wanted) for n in _near_clipped(cut, d_rel_mm)}
            left = [f"copper of {', '.join(sorted(clipped))} cut by the {w:g} mm window's edge"] \
                if clipped else []                  # today's text, the one reason that needs no doubled cut
            reasons.append(f"capped at {w:g} mm ({settings.max_window_factor:g} × {w0:g} mm, the "
                           "max_window_factor cap): coupling of copper beyond it not checked")
            return _Window(w, pieces, reasons, left, sorted(clipped), {}, False, capped=True)
        yield _WALK, w2
        pieces = _pieces(cutter, w, s.start_mm, s.end_mm)
        pieces2 = _pieces(cutter, w2, s.start_mm, s.end_mm)
        samples = sorted({p_ for p in pieces + pieces2 for p_ in p.samples()},
                         key=lambda x: (x[0], -1 if x[1] is None else x[1]))
        clipped, beyond, ref_beyond, probes = set(), {}, False, []
        wanted = [(pos, win, toward) for pos, toward in samples for win in (w, w2)]
        yield _CUTS, wanted                 # every sample's cut at both windows, in the order taken
        both = cutter.cuts(wanted)
        for i in range(len(samples)):
            cut_w, cut_2 = both[2 * i], both[2 * i + 1]
            clipped |= set(_near_clipped(cut_w, d_rel_mm))
            if not _reaches_side_wall(cut_w) and _reaches_side_wall(cut_2):
                ref_beyond = True
            if clipped:
                continue
            probes.append((cut_2, cut_w.window_mm))
        if (clipped and _SECTMERGE) or not probe:   # the round grows anyway, or quick with d_rel: no probe
            probes = []
        found = (yield _PROBES, probes) if probes else []
        for kb_by_net in found:
            for net, kb in kb_by_net.items():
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
        if not now:
            return _Window(w, pieces, reasons, [], sorted(clipped), beyond, ref_beyond, probed=probe)
        reasons += [f"{r}: grown to {w2:g} mm" for r in now]
        w = w2


def quick_skips_probes(settings: ExtractorSettings, d_rel_mm: Optional[float], window_mm: float,
                       default_window_mm: float) -> bool:
    """Whether a section probes no coupling beyond its window (owner ruling 2026-12-07): on the quick level,
    with a known d_rel, and a starting window ``window_mm`` at least the layer's ``default_window_mm`` (the
    window d_rel is measured in, so copper beyond the window lies beyond d_rel). Else it is probed as at the
    full level."""
    return (settings.quick and d_rel_mm is not None
            and window_mm >= default_window_mm * (1.0 - 1e-9))


def _grow_all(cutter: PathCutter, sections: Sequence[Section], window_mm: Optional[float],
              settings: ExtractorSettings, cache: ExtractionCache, counts: Dict[str, int],
              runner: "_Runner", relevance: Optional[Dict[tuple, Relevance]] = None,
              ) -> List[Tuple[Section, float, Optional[_Window], Optional[Exception]]]:
    """:func:`_grow` for every section, in rounds: the cuts every section will take are evaluated
    together first (:meth:`PathCutter.cuts`, one batch per piece and window: the same cuts as one at a
    time), then the probes every section needs in a round are solved together (:func:`_probe_all`, in
    the pool when there is one), and each section takes its own. Per section: (section, default
    window, its window or None, the error that stopped it or None)."""
    rows: List[list] = []
    live: Dict[int, Tuple[object, tuple]] = {}                # section index -> (generator, what it asked)

    def advance(k: int, gen, sent) -> None:
        try:
            asked = next(gen) if sent is None else gen.send(sent)
        except StopIteration as stop:
            rows[k][2] = stop.value
        except Cancelled:
            raise                       # the caller's, not this section's error
        except (ValueError, RuntimeError) as err:
            rows[k][3] = err
        else:
            live[k] = (gen, asked)

    for k, s in enumerate(sections):
        w0 = window_mm if window_mm is not None else cutter.layer_window_mm(s.layer_id)
        rows.append([s, w0, None, None])
        rel = relevance.get(situation_key(s.cut)) if relevance else None
        d_rel = None if rel is None else rel.d_rel_mm
        probe = not quick_skips_probes(settings, d_rel, w0, cutter.layer_window_mm(s.layer_id))
        advance(k, _grow(cutter, s, w0, settings, d_rel, probe=probe), None)
    rounds = 0
    while live:
        runner.check()
        waiting = [k for k in sorted(live) if live[k][1][0] == _WALK]
        if waiting:
            for w in dict.fromkeys(live[k][1][1] for k in waiting):
                try:
                    cutter.walk_ahead(w, [(sections[k].start_mm, sections[k].end_mm) for k in waiting
                                          if live[k][1][1] == w])
                except Cancelled:
                    raise
                except (ValueError, RuntimeError):
                    pass            # each section walks its own next: an error stops only its own
            for k in waiting:
                advance(k, live.pop(k)[0], None)
            continue
        waiting = [k for k in sorted(live) if live[k][1][0] == _CUTS]
        if waiting:
            try:
                cutter.cuts([c for k in waiting for c in live[k][1][1]])
            except Cancelled:
                raise
            except (ValueError, RuntimeError):
                pass                # each section takes its cuts itself next: an error stops only its own
            for k in waiting:
                advance(k, live.pop(k)[0], None)
            continue
        order = sorted(live)
        rounds += 1
        results = iter(_probe_all([t for k in order for t in live[k][1][1]], settings, cache, counts, runner,
                                  f"coupling window probes, round {rounds}"))
        for k in order:
            gen, (_, asked) = live.pop(k)
            mine = [next(results) for _ in asked]
            err = next((e for _, e in mine if e is not None), None)
            if err is not None:                         # e.g. a probe the solver refuses
                gen.close()                             # type: ignore[attr-defined]
                rows[k][3] = err
                continue
            advance(k, gen, [found for found, _ in mine])
    return [tuple(r) for r in rows]                     # type: ignore[misc]


def _fixed_windows(cutter: PathCutter, sections: Sequence[Section], window_mm: Optional[float],
                   relevance: Dict[tuple, Relevance], runner: "_Runner",
                   issues: List[Union[SectionIssue, ExtractIssue]]
                   ) -> List[Tuple[Section, float, Optional[_Window], Optional[Exception]]]:
    """The super quick level's windows: each section at its starting window (the layer's default or
    ``window_mm``), no growth and no probe (no walk beyond the base one: the section's own cuts). Copper of
    another net or a floating island that the window's edge cuts within d_rel of the line (without d_rel:
    anywhere) is held at 0 V in the cut, as at any window; here it is a :data:`SUPER_QUICK_WINDOW` issue
    (``left``), the full and quick levels growing the window instead. As
    :func:`_grow_all`'s rows."""
    rows: List[Tuple[Section, float, Optional[_Window], Optional[Exception]]] = []
    for s in sections:
        runner.check()
        w0 = window_mm if window_mm is not None else cutter.layer_window_mm(s.layer_id)
        rel = relevance.get(situation_key(s.cut))
        d_rel = None if rel is None else rel.d_rel_mm
        clipped = sorted({n for c in (s.cut_start, s.cut, s.cut_end) for n in _near_clipped(c, d_rel)})
        left = [f"copper of {', '.join(clipped)} cut by the {w0:g} mm window's edge"] if clipped else []
        if left:
            issues.append(ExtractIssue(SUPER_QUICK_WINDOW, f"section {s.index} at the super quick level's "
                                       f"fixed window: {left[0]}, held at 0 V in its cuts (the full and "
                                       "quick levels grow the window)", section=s.index))
        piece = _Piece(s.start_mm, s.end_mm, s.uniform, s.cut_start, s.cut, s.cut_end)
        rows.append((s, w0, _Window(w0, [piece], ["super quick level: the starting window, fixed (no "
                                                  "growth, no coupling probe)"], left, clipped, {}, False,
                                    probed=False),
                     None))
    return rows


def _far_plane_issue(cutter: PathCutter, segments: Sequence["LineSegment"], settings: ExtractorSettings
                     ) -> List[ExtractIssue]:
    """The :data:`FAR_PLANE_WINDOW` issue of a path's final ``segments``, if any: the length where the plane
    is too far for how far the level looked (the window; twice it where the coupling beyond was probed), and
    where there is none. A stretch over a via's clearance hole is left out
    (:class:`~coppernicus.engine.si.sections.ViaRim`)."""
    far = none = height = 0.0
    looked, kinds = math.inf, set()
    heights = [h for h in line_heights(cutter, (cutter.net,)) if not h.bare_rim]
    level = ("super quick" if settings.super_quick else "target" if settings.target_pct is not None
             else "quick" if settings.quick else "full")
    for g in segments:
        next_layer = cutter.layer_window_mm(g.layer_id) * (1.0 + 1e-3)
        seen = g.window_mm * (2.0 if g.beyond_probed else 1.0)
        for h in heights:
            length = min(g.end_mm, h.end_mm) - max(g.start_mm, h.start_mm)
            height_mm = h.height_mm if h.arc_mm is None else h.arc_mm
            need = DEFAULT_WINDOW_H_FACTOR * height_mm
            if length <= 0.0:
                continue
            if not h.found:
                none += length
            elif need > next_layer and need > seen * (1.0 + 1e-3):
                far, height = far + length, max(height, height_mm)
                looked = min(looked, seen / height_mm)
                kinds.add("probed" if g.beyond_probed else
                          level if level in FAR_PLANE_MISSED else "not probed")
    parts = []
    if far:
        parts.append(f"over {far:.3f} mm the plane the line faces is up to {height:.3g} mm away, further "
                     "than the next copper layer, and copper beside the line was looked for only up to "
                     f"{looked:.3g} times that distance, not {DEFAULT_WINDOW_H_FACTOR:g} (missed on "
                     f"synthetic lines: {', '.join(FAR_PLANE_MISSED[k] for k in sorted(kinds))}); a "
                     f"window_mm of {DEFAULT_WINDOW_H_FACTOR * height:.3g} looks that far")
    if none:
        parts.append(f"over {none:.3f} mm the line faces no plane: how far copper beside it couples is not "
                     "known")
    if not parts:
        return []
    name = "accuracy target" if level == "target" else level
    return [ExtractIssue(FAR_PLANE_WINDOW, f"{name} level, coupling window: " + "; ".join(parts))]


def _near_signature(cut: Cut, d_rel_mm: float) -> tuple:
    """What of ``cut`` matters within d_rel (section merging): the line, the bands and masks, and the copper
    within d_rel of the line's edge, clipped to that band and quantized (NEAR_QUANTUM_MM), each with whether
    its net or floating island is cut by the window's edge (held at 0 V whole); a net or island that also has
    copper beyond d_rel enters whole (its far part sets its potential in L: never split)."""
    s = cut.signal
    lo, hi = s.u0_mm - d_rel_mm, s.u1_mm + d_rel_mm
    q = lambda x: round(x / NEAR_QUANTUM_MM)                    # noqa: E731
    cut_ids = {id(c) for c in cut.clipped()}
    items = []
    for owner, rects in _owners(cut).items():
        near = [c for c in rects if lateral_gap_mm(c, cut) <= d_rel_mm]
        if not near:
            continue
        whole = owner[0] in (ROLE_NEIGHBOUR, "island") and len(near) < len(rects)
        held = owner[0] in (ROLE_NEIGHBOUR, "island") and any(id(c) in cut_ids for c in rects)
        for c in (rects if whole else near):
            u0, u1 = (c.u0_mm, c.u1_mm) if whole else (max(c.u0_mm, lo), min(c.u1_mm, hi))
            items.append((c.role, c.net, c.layer, q(u0), q(u1), q(c.z0_mm), q(c.z1_mm), held, whole))
    return (s.layer, s.net, q(s.u0_mm), q(s.u1_mm), q(s.z0_mm), q(s.z1_mm), q(d_rel_mm), tuple(sorted(items)),
            cut.dielectrics, cut.masks)


def _joinable(grown, k_end: int, k: int) -> bool:
    """Whether a piece of grown section ``k`` may follow one ending in grown section ``k_end`` in a join or
    merge: the same section, or the next one across a joint or cut boundary."""
    return k == k_end or (k == k_end + 1 and grown[k_end][0].end.kind in JOINABLE)


def _prune(grown, final: List[List[_Piece]], relevance: Dict[tuple, Relevance], counts: Dict[str, int],
           runner: "_Runner") -> None:
    """Strict pruning (section merging), in place: a piece whose cuts agree within d_rel
    (:func:`_near_signature`) is uniform there, one cut at its middle; adjacent such pieces with one
    signature, one window, one set of reference nets (Task 1.4's per-section verdict: a joined piece takes
    its first section's) and no discontinuity between them are joined, the middle cut of the member at the
    joined span's middle standing for all (``pruned``: they differ only beyond d_rel). A section with a
    blocking reason, a failed window or no d_rel is left as it is."""
    flat: List[Tuple[int, _Piece, Optional[tuple]]] = []
    for k, ((s, _, g, blocking), pieces) in enumerate(zip(grown, final)):
        rel = relevance.get(situation_key(s.cut))
        d = None if rel is None or blocking or g.failed is not None else rel.d_rel_mm
        for p in pieces:
            runner.check()
            sig = None
            if d is not None:
                sigs = [_near_signature(p.cut, d)] if p.uniform else \
                    [_near_signature(c, d) for c in (p.cut_start, p.cut, p.cut_end)]
                sig = sigs[0] if all(x == sigs[0] for x in sigs) else None
            flat.append((k, p, sig))
    counts["pieces_before_pruning"] = len(flat)
    runs: List[List[Tuple[int, _Piece, Optional[tuple]]]] = []
    for k, p, sig in flat:
        if runs and sig is not None:
            k0, p0, sig0 = runs[-1][-1]
            if (sig0 == sig and grown[k0][2].window == grown[k][2].window and _joinable(grown, k0, k)
                    and grown[k0][0].references == grown[k][0].references):     # review M5
                runs[-1].append((k, p, sig))
                continue
        runs.append([(k, p, sig)])
    out: List[List[_Piece]] = [[] for _ in final]
    made_uniform = joined = 0
    for run in runs:
        k, p, sig = run[0]
        if sig is None or (len(run) == 1 and p.uniform):
            out[k].append(p)
            continue
        a, b = p.start_mm, run[-1][1].end_mm
        mid = 0.5 * (a + b)
        rep = next(q.cut for _, q, _ in run if q.start_mm <= mid <= q.end_mm)
        if len(run) == 1:
            made_uniform += 1
        else:
            joined += len(run)
        out[k].append(_Piece(a, b, True, rep, rep, rep, depth=p.depth, pruned=True, members=len(run),
                             sections=tuple(dict.fromkeys(kk for kk, _, _ in run)) if len(run) > 1 else ()))
    final[:] = out
    counts["pieces_after_pruning"] = sum(len(x) for x in final)
    counts["pieces_uniform_within_d_rel"] = made_uniform
    counts["pieces_joined"] = joined


def _coarse_job(cut: Cut, settings: ExtractorSettings, level: str = "2h"
                ) -> Tuple[float, float, float, Optional[float]]:
    """A cut's line Z (Ω), delay (s/m), C_tanδ[0, 0] (F/m) and the share of its charge on the cut's edges
    (:func:`_box_share`) on a coarse ``level`` of the full extraction's own sequence (:data:`COARSE_LEVELS`;
    "2h": COARSE_REFINEMENT), no extrapolation: also a pool worker's job."""
    sec = cut_cross_section(cut, settings).section
    r = solve(sec, resolved(sec, settings.mesh).refined(COARSE_LEVELS[level]))
    z, d, _ = _line_terms(np.asarray(r.c_f_per_m), np.asarray(r.c0_f_per_m))
    return float(z), float(d), float(np.asarray(r.c_tand_f_per_m)[0, 0]), _box_share(r, cut)


def _stored_coarse(stored: Optional[dict], cut: Cut) -> Optional[Tuple[float, float, float, Optional[float]]]:
    """A stored 2h entry's (Z, delay, C_tanδ[0, 0], the edges' share of the charge) for ``cut``, or None when
    the entry is not one (a miss). An entry from before 0.7 has no share: a miss for a one-sided cut."""
    line = _stored_line(stored)
    ct = stored.get("c_tand_f_per_m") if line is not None else None        # type: ignore[union-attr]
    if line is None or not (_real(ct) and ct >= 0):
        return None
    share = stored.get("box_share")                                         # type: ignore[union-attr]
    if not _real(share):
        return None if _one_sided(cut.window_mm) else (line[0], line[1], float(ct), None)
    return line[0], line[1], float(ct), float(share)


def coarse_lines(cuts: Sequence[Cut], settings: ExtractorSettings, cache: ExtractionCache, runner: "_Runner",
                 counts: Dict[str, int], notes: Optional[List[str]] = None, stage: str = "2h solves",
                 level: str = "2h") -> Dict[str, Optional[Tuple[float, float, float]]]:
    """:func:`_coarse_job` of every distinct cut on ``level`` ("2h", "4h": :data:`COARSE_LEVELS`), by cut
    key, through ``cache`` (the level's name is the entry's kind: the same entry for a cut and its mirror,
    solved in the key's orientation, and for every run that asks that level: its numbers do not depend on the
    run's level), each stored as soon as it is solved; None: not solved. ``counts`` ``coarse_solves`` grows by
    the cuts solved, ``coarse_failures`` by those that failed; ``notes`` (optional) receives each failure and
    each cache write problem (review M12: never dropped). The batch is counted to ``runner.progress`` as
    ``stage``."""
    if level not in COARSE_LEVELS:
        raise ValueError(f"level must be one of {', '.join(COARSE_LEVELS)}, not {level!r}")
    got: Dict[str, Optional[Tuple[float, float, float]]] = {}
    todo: Dict[str, Tuple[str, Cut]] = {}
    for c in cuts:
        if c.key in got or c.key in todo:
            continue
        key = cache_key(c, settings, kind=level)
        stored = _stored_coarse(cache.get(key), c)
        if stored is not None:
            got[c.key] = stored
        else:
            todo[c.key] = (key, c)
    keys = [key for key, _ in todo.values()]
    problems: Dict[int, Optional[str]] = {}
    tick = runner.counter(stage, "cuts", len(got) + len(todo), len(got))

    def finished(i: int, zd, err) -> None:              # stored as it finishes: a stop keeps it
        if err is None:
            problems[i] = cache.put(keys[i], {"z_line_ohm": zd[0], "delay_s_per_m": zd[1],
                                              "c_tand_f_per_m": zd[2], "box_share": zd[3]})
        if tick is not None:
            tick()
    results, _ = runner.map(_coarse_job, [(c, settings, level) for _, c in todo.values()], finished)
    failed = 0
    for i, (ck, (zd, err)) in enumerate(zip(todo, results)):
        got[ck] = None if err is not None else zd                     # type: ignore[assignment]
        if err is None:
            problem = problems[i]
            if problem and notes is not None:
                notes.append(f"{level} solve: {problem}")
        else:
            failed += 1
            if notes is not None:
                notes.append(f"a {level} solve failed ({err}): its cut is not merged or ranged")
    counts["coarse_solves"] = counts.get("coarse_solves", 0) + len(todo) - failed
    counts["coarse_failures"] = counts.get("coarse_failures", 0) + failed
    return got


def _spread_pct(values: Sequence[Tuple[float, float]]) -> float:
    """The largest (max − min) / min of Z and of delay over ``values``, in %."""
    zs, ds = [v[0] for v in values], [v[1] for v in values]
    return 100.0 * max(max(zs) / min(zs) - 1.0, max(ds) / min(ds) - 1.0)


def merge_band_pct(tolerance_pct: float, noise_pct: float = COARSE_NOISE_PCT,
                   relevance_pct: float = D_REL_THRESHOLD_PCT) -> float:
    """The band the members of a merge group must fit at the merge's level: the tolerance less the relevance
    threshold and the level's noise (the full level: D_REL_THRESHOLD_PCT and COARSE_NOISE_PCT at 2h; ≤ 0:
    nothing merges)."""
    return tolerance_pct - relevance_pct - noise_pct


class MergeRules(NamedTuple):
    """What a level's section merge compares (:func:`merge_rules`): the coarse ``level`` ("2h", "4h"), the
    ``tolerance_pct``, that level's ``noise_pct`` and the relevance threshold ``relevance_pct``; ``band_pct``
    the band the members must fit (:func:`merge_band_pct`)."""
    level: str
    tolerance_pct: float
    noise_pct: float
    relevance_pct: float

    @property
    def band_pct(self) -> float:
        return merge_band_pct(self.tolerance_pct, self.noise_pct, self.relevance_pct)


def merge_rules(settings: ExtractorSettings) -> MergeRules:
    """The section merge of ``settings``' level: the full level at 2h with ``merge_tolerance_pct`` and
    COARSE_NOISE_PCT; the quick level at 4h with QUICK_MERGE_TOL_PCT and COARSE_4H_NOISE_PCT (owner ruling
    2026-12-07); both with D_REL_THRESHOLD_PCT; the super quick level at 8h with SUPER_QUICK_MERGE_TOL_PCT,
    COARSE_8H_NOISE_PCT and SUPER_QUICK_D_REL_THRESHOLD_PCT."""
    if settings.quick:
        return MergeRules("4h", QUICK_MERGE_TOL_PCT, COARSE_4H_NOISE_PCT, D_REL_THRESHOLD_PCT)
    if settings.super_quick:
        return MergeRules("8h", SUPER_QUICK_MERGE_TOL_PCT, COARSE_8H_NOISE_PCT,
                          SUPER_QUICK_D_REL_THRESHOLD_PCT)
    return MergeRules("2h", settings.merge_tolerance_pct, COARSE_NOISE_PCT, D_REL_THRESHOLD_PCT)


def variation_limit_pct(settings: ExtractorSettings) -> float:
    """The variation along a non-uniform piece above which it is split: ``variation_share`` × the extraction
    target on the full level, QUICK_VARIATION_LIMIT_PCT on the quick level (a constant: the extraction does
    not depend on ``quick_error_pct``), SUPER_QUICK_VARIATION_LIMIT_PCT on the super quick level."""
    if settings.quick:
        return QUICK_VARIATION_LIMIT_PCT
    if settings.super_quick:
        return SUPER_QUICK_VARIATION_LIMIT_PCT
    return settings.variation_share * settings.control.target_error_pct


def subdivision_depth(settings: ExtractorSettings) -> int:
    """The most halvings of a non-uniform piece: ``max_subdivision_depth``, at most
    SUPER_QUICK_MAX_SUBDIVISION_DEPTH on the super quick level."""
    if settings.super_quick:
        return min(settings.max_subdivision_depth, SUPER_QUICK_MAX_SUBDIVISION_DEPTH)
    return settings.max_subdivision_depth


def _merge(grown, final: List[List[_Piece]], settings: ExtractorSettings, cache: ExtractionCache,
           runner: "_Runner", counts: Dict[str, int], notes: Optional[List[str]] = None) -> None:
    """Section merging at the level's coarse mesh (:func:`merge_rules`: 2h on the full level, 4h on the
    quick one), in place: maximal runs of adjacent pieces on one layer, of one line width (a merged segment
    takes its first section's width, hence its R_dc, for its whole length: review M6), with one window and one
    set of reference nets, no discontinuity between them and no blocking reason, whose every cut's coarse Z
    and delay fit the band together, become one uniform piece: its cut the member cut nearest the group's
    median coarse Z (one extraction at the run's level), its length the members' sum. A piece the walls block
    (:func:`_near_wall`) joins only its like: it is not judged, the rest of the line is. Only pieces with a
    candidate neighbour are solved on the coarse mesh."""
    rules = merge_rules(settings)
    band = rules.band_pct
    flat = [(k, p) for k, pieces in enumerate(final) for p in pieces]
    counts["merge_groups"] = counts["pieces_merged"] = 0

    def last_section(k: int, p: _Piece) -> int:
        return p.sections[-1] if p.sections else k

    def ok(k: int) -> bool:
        return not grown[k][3] and grown[k][2].failed is None

    def fits(a, b) -> bool:
        (ka, pa), (kb, pb) = a, b
        sa, sb = grown[ka][0], grown[kb][0]
        return (ok(ka) and ok(kb) and sa.layer_id == sb.layer_id
                and abs(sa.width_mm - sb.width_mm) <= NEAR_QUANTUM_MM          # one R_dc (review M6)
                and grown[ka][2].window == grown[kb][2].window
                and sa.references == sb.references and _joinable(grown, last_section(ka, pa), kb)
                and abs(pa.end_mm - pb.start_mm) <= 1e-6)

    if band <= 0.0 or len(flat) < 2:
        counts["pieces_after_merging"] = len(flat)
        return
    cand = [i for i in range(len(flat)) if (i > 0 and fits(flat[i - 1], flat[i]))
            or (i + 1 < len(flat) and fits(flat[i], flat[i + 1]))]
    cuts_of = lambda p: [p.cut] if p.uniform else [p.cut_start, p.cut, p.cut_end]      # noqa: E731
    coarse = coarse_lines([c for i in cand for c in cuts_of(flat[i][1])], settings, cache, runner, counts,
                          notes, f"section merging, {rules.level} solves", rules.level)
    cand_set = set(cand)
    groups: List[List[int]] = []
    vals: List[List[Tuple[float, float]]] = []
    walled = [any(_near_wall(coarse.get(c.key)) for c in cuts_of(p)) for _, p in flat]
    for i, (_, p) in enumerate(flat):
        runner.check()
        v = [coarse.get(c.key) for c in cuts_of(p)] if i in cand_set else [None]
        mine = None if any(x is None for x in v) or _spread_pct(v) > band else v      # type: ignore[arg-type]
        if mine is not None and groups and vals[-1] and walled[groups[-1][-1]] == walled[i] \
                and fits(flat[groups[-1][-1]], flat[i]) \
                and _spread_pct(vals[-1] + mine) <= band:
            groups[-1].append(i)
            vals[-1] += mine
            continue
        groups.append([i])
        vals.append(list(mine) if mine is not None else [])
    out: List[List[_Piece]] = [[] for _ in final]
    for g, v in zip(groups, vals):
        k, p = flat[g[0]]
        if len(g) == 1:
            out[k].append(p)
            continue
        members = [flat[i][1] for i in g]
        zmed = sorted(x[0] for x in v)[len(v) // 2]
        rep = min((c for m in members for c in cuts_of(m)),
                  key=lambda c: abs(coarse[c.key][0] - zmed))                              # type: ignore
        zr, dr = coarse[rep.key][:2]                                                               # type: ignore
        spread = 100.0 * max(max(abs(x[0] / zr - 1.0), abs(x[1] / dr - 1.0)) for x in v)
        secs = tuple(dict.fromkeys(kk for i in g for kk in (flat[i][1].sections or (flat[i][0],))))
        out[k].append(_Piece(p.start_mm, members[-1].end_mm, True, rep, rep, rep, sections=secs,
                             pruned=any(m.pruned for m in members), members=sum(m.members for m in members),
                             merge_spread_pct=spread))
        counts["merge_groups"] += 1
        counts["pieces_merged"] += len(g)
    final[:] = out
    counts["pieces_after_merging"] = sum(len(x) for x in final)


def ramp_time_0_100_s(measured_s: float, levels: str = "20-80") -> float:
    """The 0-100 % ramp time (s) that :func:`extract_channel`'s ``t_r_s`` takes, from an edge time measured
    between ``levels`` ("20-80", the IBIS [Ramp] dt; "10-90"; "0-100"), for a linear ramp: the 20-80 %
    time is 0.6 and the 10-90 % time 0.8 of the 0-100 % time."""
    if levels not in RAMP_FRACTIONS:
        raise ValueError(f"levels must be one of {', '.join(RAMP_FRACTIONS)}, not {levels!r}")
    if not (math.isfinite(measured_s) and measured_s > 0):
        raise ValueError(f"measured_s must be a positive time in seconds, not {measured_s!r}")
    return measured_s / RAMP_FRACTIONS[levels]


def _short_runs(pieces: Sequence[Tuple[int, _Piece]]) -> List[List[Tuple[int, _Piece]]]:
    """Maximal runs of adjacent (touching along the track) electrically short pieces, from (section
    index, piece) in path order."""
    runs: List[List[Tuple[int, _Piece]]] = []
    cur: List[Tuple[int, _Piece]] = []
    for k, p in pieces:
        if p.electrically_short and cur and abs(p.start_mm - cur[-1][1].end_mm) <= GRID_MM:
            cur.append((k, p))
            continue
        if cur:
            runs.append(cur)
        cur = [(k, p)] if p.electrically_short else []
    return runs + ([cur] if cur else [])


def _reflection_bound(length_mm: float, e: Optional[CutExtraction], t_r_s: float) -> Optional[float]:
    """2τ/t_r of a piece, τ its middle cut's delay per metre × its length (|Γ| ≤ 1 bounds its reflection,
    as a fraction of the swing, by this); None when the cut has no delay (no reference)."""
    if e is None or e.delay_s_per_m is None:
        return None
    return 2.0 * length_mm * 1e-3 * e.delay_s_per_m / t_r_s


def _variation(ends: Sequence[CutExtraction], mid: CutExtraction) -> Optional[float]:
    if any(e.z_line_ohm is None for e in (*ends, mid)):
        return None
    out = 0.0
    for e in ends:
        out = max(out, abs(e.z_line_ohm / mid.z_line_ohm - 1.0),                      # type: ignore[operator]
                  abs(e.delay_s_per_m / mid.delay_s_per_m - 1.0))                    # type: ignore[operator]
    return 100.0 * out


def _unmeasured(p: _Piece, batch: "_Batch") -> Optional[str]:
    """Why the variation along ``p`` (its middle cut extracted, with a Z) cannot be measured: an end cut
    not extracted, or without a reference (the reference ends along the piece); None when it can."""
    why = []
    for cut, at in ((p.cut_start, p.start_mm), (p.cut_end, p.end_mm)):
        e = batch.get(cut)
        if e is None:
            failed = batch.failed.get(cut.key, "not extracted")
            why.append(f"the end cut at {at:.6g} mm was not extracted ({failed})")
        elif e.z_line_ohm is None:
            why.append(f"the end cut at {at:.6g} mm has no reference (the reference ends along the piece)")
    return "; ".join(why) or None


def _extract_worker(cut: Cut, settings: ExtractorSettings) -> Tuple[dict, bool]:
    """A pool worker's extraction and whether it may be stored (no cache: the caller stores it)."""
    result, store = _cut_result(cut, settings, cache_key(cut, settings))
    return result.to_json(), store


def _peak_rss_bytes() -> Optional[int]:
    """This process's peak resident memory so far (bytes; a high-water mark), None where it can't be read:
    ``resource`` (macOS: bytes; Linux: kB), else Windows' peak working set (:func:`_windows_peak_bytes`)."""
    try:
        import resource
    except ImportError:                 # Windows: psapi's peak working set
        return _windows_peak_bytes()
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak if sys.platform == "darwin" else peak * 1024)       # Linux: kB


def _windows_peak_bytes(load=None) -> Optional[int]:
    """Windows: this process's peak working set (bytes; ``PeakWorkingSetSize`` of psapi's
    GetProcessMemoryInfo, through ctypes: no new dependency), None when it can't be read (not Windows, the
    call fails, or a non-positive value). ``load(name)``: the DLL loader (``ctypes.WinDLL``; a stand-in in
    the tests)."""
    try:
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):           # PROCESS_MEMORY_COUNTERS
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        *((name, ctypes.c_size_t) for name in (
                            "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                            "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage"))]
        load = load if load is not None else ctypes.WinDLL         # AttributeError off Windows: None
        kernel32, psapi = load("kernel32"), load("psapi")
        current = kernel32.GetCurrentProcess
        current.argtypes, current.restype = [], wintypes.HANDLE      # a 64-bit pseudo handle
        info = psapi.GetProcessMemoryInfo
        info.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        info.restype = wintypes.BOOL
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        if not info(current(), ctypes.byref(counters), counters.cb):
            return None
        peak = int(counters.PeakWorkingSetSize)
    except Exception:                   # any failure: unknown, never a guess (the class is not weighed)
        return None
    return peak if peak > 0 else None


def _weighed(fn, *job):
    """A pool job's result and its worker's peak resident memory so far (bytes, or None): every pool job runs
    through it, so that the runner knows how high its workers' marks are (:class:`_Runner`)."""
    return fn(*job), _peak_rss_bytes()


def finest_refinement(settings: ExtractorSettings) -> float:
    """The finest mesh a cut's own extraction solves at ``settings``' level, as a refinement of its mesh
    settings (:func:`_cut_result`: 1 on the full level; the quick level, and a target's representatives, 2h;
    the super quick level 4h)."""
    if settings.super_quick:
        return COARSE_LEVELS["4h"]
    return COARSE_LEVELS["2h"] if settings.quick or settings.target_pct is not None else 1.0


def _job_bytes(fn, job: tuple) -> float:
    """The peak memory an admitted job is expected to take (bytes), from its cut and its finest mesh
    (:mod:`coppernicus.engine.si.solve_memory`)."""
    cut, settings = job[0], job[1]
    if fn is _coarse_job:
        return cut_bytes(cut, settings.mesh, COARSE_LEVELS[job[2] if len(job) > 2 else "2h"])
    if fn is _skin_job:
        return skin_bytes(cut, settings.mesh)
    if fn is _quick_skin_job:
        return skin_bytes(cut, settings.mesh, COARSE_LEVELS["4h"])
    return cut_bytes(cut, settings.mesh, finest_refinement(settings))


def _admission_class(fn, job: tuple, expected: float) -> Tuple[str, int]:
    """A job's admission class: its function (with a coarse job's level other than 2h) and its ``expected``
    memory (bytes, :func:`_job_bytes`) by octave."""
    name = fn.__name__ if len(job) < 3 or job[2] == "2h" else f"{fn.__name__} {job[2]}"
    return name, int(round(math.log2(max(expected, 1.0))))


class BatchProgress(NamedTuple):
    """One batch's count, for a progress callback (:data:`JobProgress`): ``done`` jobs of ``total`` (None:
    not known), the ``from_cache`` ones read from the cache included; ``stage`` says what the batch solves and
    ``unit`` what it counts ("cuts", "probes"), in plain words. A batch's first report has ``done ==
    from_cache`` (nothing solved yet; a batch read whole from the cache has only this one); then one per job
    finished, a failed one included, in the order the jobs finish; the last has ``done == total``."""
    stage: str
    unit: str
    done: int
    total: Optional[int]
    from_cache: int


#: A progress callback: hears every :class:`BatchProgress` of an extraction's batches (None: no cost). Called
#: in the calling process, between jobs: it should return quickly.
JobProgress = Optional[Callable[[BatchProgress], None]]


class _Runner:
    """The jobs of one channel extraction: in a process pool (spawn) when ``workers`` > 1, started for
    the first batch of more than one job and reused for every later one, closed at the end; else in
    this process. Results in job order, each with its ValueError or RuntimeError (None: it ran).
    ``cancelled()`` (optional) is asked before each job run here and before each pool result taken;
    True raises :class:`~coppernicus.engine.solve.Cancelled` (the pool's jobs not started are
    dropped). The pool's results are taken as they finish: ``map``'s ``on_result`` hears each one then (the
    callers store it in the cache at once, so a stop mid-batch keeps every job finished), and ``progress``
    (optional, :data:`JobProgress`) the batches' counts (:meth:`counter`).

    Memory admission (Task sectmerge; the cut extractions and the 2h solves, :data:`_ADMITTED`): the jobs
    run in the order of the memory each is expected to take (:func:`_job_bytes`: from its cut's copper and
    window and its mesh level), lightest first, in classes of one octave of it (:func:`_admission_class`). A
    class's weight is measured here, at run time: the largest peak resident memory a worker reports after one
    of its jobs (a high-water mark of the worker, so never below the job's own). The first job of a class not
    yet weighed runs alone; then the jobs of a weighed class run at once while their summed weights (each the
    larger of its class's and its own expected memory: a class's later jobs are its heavier ones) fit in the
    solves' part of the memory budget read at the batch's start
    (:func:`~coppernicus.engine.si.memory_budget.memory_budget`; at least one at a time, at most
    ``workers``). A worker's peak is read with ``resource`` (macOS, Linux) or psapi's peak working set
    (Windows, :func:`_windows_peak_bytes`); where it can't be read, no class is ever weighed, so its jobs run
    one at a time (the conservative side: never more jobs than measured memory allows). Where no memory figure
    can be read, there is no budget: the weighed classes run up to ``workers`` at once. The results do not
    depend on the order.

    Fresh workers (owner ruling 2026-12-07): a worker's high-water mark never falls, so a light job run after
    a heavy one in the same worker reports the heavy job's peak, and its class would weigh as much and run
    alone for the rest of the extraction. Every pool job therefore reports its worker's peak (the probes'
    too), and an admitted batch starts on fresh workers (the pool is shut down, idle between batches, and a
    new one spawned: :attr:`restarts` counts it) when some worker of the pool already reported a peak above
    the weight of the batch's lightest class, or above nothing when that class is not weighed yet. Within a
    batch the classes run lightest first, so a job reports at most its own peak or that of a lighter-or-equal
    class run before it in its worker: still an upper bound of its own (never less memory than measured is
    admitted), and no longer a heavier class's from an earlier batch. The weights stay the largest
    measurement per class, across the extraction's batches."""

    def __init__(self, workers: int, cancelled: Cancel = None, progress: JobProgress = None):
        self.workers = workers
        self.cancelled = cancelled
        self.progress = progress
        self._pool = None
        self.weights: Dict[Tuple[str, int], int] = {}       # measured, by admission class (bytes)
        self._pool_peak: Optional[int] = None               # the largest peak a worker of the pool reported
        self.restarts = 0                                   # admitted batches started on fresh workers

    def check(self) -> None:
        """Raise :class:`~coppernicus.engine.solve.Cancelled` when ``cancelled()`` says True."""
        check_cancelled(self.cancelled, "SI extraction")

    def pooled(self, n_jobs: int) -> bool:
        """Whether a batch of ``n_jobs`` runs in the pool."""
        return self.workers > 1 and n_jobs > 0 and (self._pool is not None or n_jobs > 1)

    def counter(self, stage: str, unit: str, total: int, from_cache: int) -> Optional[Callable[[], None]]:
        """A batch of ``total`` jobs (``from_cache`` of them read from the cache, ``unit`` what they are)
        reported to ``progress`` now (:class:`BatchProgress`); the call returned reports one more job
        finished. None without ``progress`` or without jobs."""
        report = self.progress
        if report is None or total <= 0:
            return None
        done = [from_cache]
        report(BatchProgress(stage, unit, from_cache, total, from_cache))

        def tick() -> None:
            done[0] += 1
            report(BatchProgress(stage, unit, done[0], total, from_cache))
        return tick

    def map(self, fn, jobs: Sequence[tuple], on_result: Optional[Callable[[int, object, Optional[Exception]],
                                                                         None]] = None
            ) -> Tuple[List[Tuple[object, Optional[Exception]]], bool]:
        """(results in job order, whether they ran in the pool). ``on_result(i, result, error)`` (optional)
        hears job ``i`` as soon as it finishes (in the pool, in the order the jobs finish), before ``map``
        returns."""
        if not self.pooled(len(jobs)):
            out = []
            for i, job in enumerate(jobs):
                self.check()
                try:
                    out.append((fn(*job), None))
                except (ValueError, RuntimeError) as err:
                    out.append((None, err))
                if on_result is not None:
                    on_result(i, *out[-1])
            return out, False
        if self._pool is None:
            self._pool = _new_pool(self.workers)
        if _SECTMERGE and fn in _ADMITTED:
            return self._admitted(fn, jobs, on_result), True
        from concurrent.futures import as_completed

        futures = [self._pool.submit(_weighed, fn, *job) for job in jobs]     # each reports its worker's peak
        where = {f: i for i, f in enumerate(futures)}
        out: List[Tuple[object, Optional[Exception]]] = [(None, None)] * len(jobs)
        try:
            for f in as_completed(futures):
                self.check()
                i = where[f]
                try:
                    result, peak = f.result()
                except (ValueError, RuntimeError) as err:
                    out[i] = (None, err)
                else:
                    out[i] = (result, None)
                    self._saw(peak)
                if on_result is not None:
                    on_result(i, *out[i])
        except BaseException:           # a cancel, or an error out of on_result: drop the jobs not started
            for f in futures:
                f.cancel()
            raise
        return out, True

    def _admitted(self, fn, jobs: Sequence[tuple], on_result=None
                  ) -> List[Tuple[object, Optional[Exception]]]:
        """The pool's jobs under the memory admission (class docstring); ``on_result`` as :meth:`map`'s."""
        from concurrent.futures import FIRST_COMPLETED, wait

        expected = [_job_bytes(fn, job) for job in jobs]
        cls = [_admission_class(fn, job, x) for job, x in zip(jobs, expected)]
        order = sorted(range(len(jobs)), key=lambda i: (cls[i][1], expected[i], i))
        if order and self._stale(cls[order[0]]):
            self._restart()
        budget = memory_budget().solves_bytes
        out: List[Tuple[object, Optional[Exception]]] = [(None, None)] * len(jobs)
        running: Dict[object, int] = {}

        def weight(i: int) -> float:
            return max(self.weights[cls[i]], expected[i])

        def admit(i: int) -> bool:
            if len(running) >= self.workers:
                return False
            if not running:
                return True
            if any(cls[k] not in self.weights for k in (i, *running.values())):
                return False            # a class not yet weighed runs alone
            return budget is None or sum(weight(k) for k in (i, *running.values())) <= budget
        try:
            while order or running:
                self.check()
                if order and admit(order[0]):
                    i = order.pop(0)
                    running[self._pool.submit(_weighed, fn, *jobs[i])] = i
                    continue
                done, _ = wait(list(running), return_when=FIRST_COMPLETED)
                for f in done:
                    i = running.pop(f)
                    try:
                        result, peak = f.result()
                    except (ValueError, RuntimeError) as err:
                        out[i] = (None, err)
                    else:
                        out[i] = (result, None)
                        if peak is not None:
                            self.weights[cls[i]] = max(self.weights.get(cls[i], 0), peak)
                        self._saw(peak)
                    if on_result is not None:
                        on_result(i, *out[i])
        except BaseException:           # a cancel, or an error out of on_result: drop the jobs not started
            for f in running:
                f.cancel()
            raise
        return out

    def _saw(self, peak: Optional[int]) -> None:
        """A worker of the pool reported ``peak`` (bytes; None: it can't be read)."""
        if peak is not None:
            self._pool_peak = peak if self._pool_peak is None else max(self._pool_peak, peak)

    def _stale(self, lightest: Tuple[str, int]) -> bool:
        """Whether an admitted batch whose lightest class is ``lightest`` must start on fresh workers (class
        docstring): a worker reported a peak above that class's weight, or any peak when it is not weighed."""
        if self._pool_peak is None:
            return False
        return lightest not in self.weights or self._pool_peak > self.weights[lightest]

    def _restart(self) -> None:
        """The pool shut down (idle between batches) and a new one started: fresh workers."""
        if self._pool is not None:
            self._pool.shutdown()
        self._pool = _new_pool(self.workers)
        self._pool_peak = None
        self.restarts += 1

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown()
            self._pool = None
        self._pool_peak = None


#: macOS keeps a process's freed large blocks for reuse, still counted as its memory: a cut's solve then peaks
#: at about twice what it uses (2.3 GiB against 1.0 on a synthetic cut of 450,000 nodes and 51 signal
#: conductors, 1.4 against 0.9 on one of 430,000 nodes and 3; the same time, the same bits). libmalloc reads
#: this variable when a process starts; another system ignores it.
_LARGE_CACHE_ENV = "MallocLargeCache"


class _LeanProcess(multiprocessing.context.SpawnProcess):
    """A spawned pool worker started with macOS's cache of freed large blocks off (:data:`_LARGE_CACHE_ENV`),
    unless the user's environment already sets it."""

    def start(self) -> None:
        if _LARGE_CACHE_ENV in os.environ:
            return super().start()
        os.environ[_LARGE_CACHE_ENV] = "0"          # inherited by the new process, then taken back
        try:
            super().start()
        finally:
            os.environ.pop(_LARGE_CACHE_ENV, None)


class _LeanContext(multiprocessing.context.SpawnContext):
    Process = _LeanProcess


def _new_pool(workers: int):
    """A pool of ``workers`` spawned processes (the runner's; a test stands in its own)."""
    from concurrent.futures import ProcessPoolExecutor

    context = _LeanContext() if sys.platform == "darwin" else multiprocessing.get_context("spawn")
    return ProcessPoolExecutor(max_workers=workers, mp_context=context)


def _skin_job(cut: Cut, settings: ExtractorSettings) -> dict:
    """A cut's skin factor from its vacuum field alone (``loss.skin_factor_of_section``) as its cache entry:
    ``skin`` (None: it does not apply to the cut, ``skin_reason`` says why). Also a pool worker's job."""
    skin, why = _skin_solve(skin_factor_of_section, cut, settings)
    return {"skin": None if skin is None else skin.to_json(), "skin_reason": why}


def _quick_skin_job(cut: Cut, settings: ExtractorSettings) -> dict:
    """A cut's S and inductance on the 4h mesh (``loss.quick_skin_factor_of_section``) as its cache entry:
    ``quick_skin`` [1/m, H/m] (None and ``skin_reason`` as :func:`_skin_job`'s). Also a pool worker's job."""
    got, why = _skin_solve(quick_skin_factor_of_section, cut, settings)
    return {"quick_skin": None if got is None else list(got), "skin_reason": why}


def _skin_solve(solve, cut: Cut, settings: ExtractorSettings) -> tuple:
    """(``solve`` of the cut's section, None), or (None, why) where the skin factor does not apply to it."""
    def one(c: Cut):
        return solve(cut_cross_section(c, settings).section, settings.mesh, settings.control)
    try:
        try:
            return one(cut), None
        except RuntimeError as first:
            if not _mesher_refused(first):
                raise
            try:                        # once: the copper on the PSLG's own grid, as a cut's extraction
                return one(_snapped(cut.oriented())), None
            except (ValueError, RuntimeError):
                raise first from None
    except SkinNotApplicable as err:    # a property of the section: stored with its reason
        return None, str(err)


#: The matrices of a coupled group's cut (0.7.0, :mod:`coppernicus.engine.si.coupled`) are entries of their
#: own kinds, one per level, that keep what every mesh level gave: the rule for their errors
#: (:mod:`~coppernicus.engine.si.coupling_error`) can change without a new solve. Mesh refinements per level,
#: coarsest first.
COUPLED_LEVELS = {"full": (COARSE_LEVELS["4h"], COARSE_LEVELS["2h"], 1.0),
                  "quick": (COARSE_LEVELS["4h"], COARSE_LEVELS["2h"]),
                  "super_quick": (COARSE_LEVELS["8h"], COARSE_LEVELS["4h"])}
#: The layout of a coupled entry, in its cache kind: entries of another one are not read.
COUPLED_FORMAT = 2


def coupled_level(settings: ExtractorSettings) -> str:
    """The level a coupled cut is solved at: "full", "quick" (also with an accuracy target, whose own cuts
    are quick ones) or "super_quick"."""
    return ("super_quick" if settings.super_quick else
            "quick" if settings.quick or settings.target_pct is not None else "full")


def coupled_kind(settings: ExtractorSettings) -> str:
    """The cache kind of a coupled cut at ``settings``' level (:func:`cache_key`)."""
    level = coupled_level(settings)
    return f"coupled{COUPLED_FORMAT} {level}"


def coupled_entry(section: CrossSection, settings: ExtractorSettings) -> dict:
    """``section``'s solves at ``settings``' level as a cache entry (JSON types; F/m; ``names``: the signal
    conductors in matrix order): ``levels``, one per mesh level, coarsest first, with its ``refinement``, C
    and C0 as solved, ``c_box`` and ``c0_box`` (each conductor's capacitance to the domain box), its nodes and
    the mesh size where the field is; ``no_reference``: the conductors with no reference but the box;
    ``warnings``; ``solve_s``."""
    from coppernicus.engine.si.xsection_accuracy import NO_REFERENCE_BOX_SHARE
    t0 = time.perf_counter()
    level = coupled_level(settings)
    refinements = COUPLED_LEVELS[level]
    s = resolved(section, settings.mesh)
    results = [solve(section, s.refined(f)) for f in refinements]
    to_ref = np.asarray(results[-1].c_to_reference_f_per_m, dtype=float)
    share = to_ref[:, -1] / to_ref.sum(axis=1)
    return {"coupled_format": COUPLED_FORMAT, "level": level, "names": list(results[-1].names),
            "levels": [{"refinement": f, "c": np.asarray(r.c_f_per_m).tolist(),
                        "c0": np.asarray(r.c0_f_per_m).tolist(),
                        "c_box": np.asarray(r.c_to_reference_f_per_m)[:, -1].tolist(),
                        "c0_box": np.asarray(r.c0_to_reference_f_per_m)[:, -1].tolist(),
                        "nodes": int(r.mesh.nodes), "field_edge_mm": float(r.mesh.field_edge_mm)}
                       for f, r in zip(refinements, results)],
            "no_reference": [n for n, x in zip(results[-1].names, share) if x > NO_REFERENCE_BOX_SHARE],
            "warnings": list(dict.fromkeys(w for r in results for w in r.warnings)),
            "solve_s": time.perf_counter() - t0}


def _coupled_job(cut: Cut, settings: ExtractorSettings) -> dict:
    """A coupled cut's entry (:func:`coupled_entry`). Also a pool worker's job."""
    built = cut_cross_section(cut, settings)
    entry = coupled_entry(built.section, settings)
    entry["warnings"] = list(built.warnings) + entry["warnings"]
    return entry


def _stored_coupled(stored: Optional[dict]) -> Optional[Tuple[dict, None]]:
    """(the entry, None), or None when ``stored`` is not a coupled entry of this layout (a miss)."""
    if not isinstance(stored, dict) or stored.get("coupled_format") != COUPLED_FORMAT:
        return None
    try:
        names = stored["names"]
        n, levels = len(names), stored["levels"]
        ok = (stored["level"] in COUPLED_LEVELS and all(isinstance(n, str) for n in names)
              and [x["refinement"] for x in levels] == list(COUPLED_LEVELS[stored["level"]])
              and all(np.shape(np.asarray(x[k], dtype=float)) == shape for x in levels
                      for k, shape in (("c", (n, n)), ("c0", (n, n)), ("c_box", (n,)), ("c0_box", (n,))))
              and all(float(x["field_edge_mm"]) > 0 for x in levels)
              and isinstance(stored["no_reference"], list) and isinstance(stored["warnings"], list))
    except (KeyError, TypeError, ValueError):
        return None
    return (stored, None) if ok else None


def coupled_entries(cuts: Sequence[Cut], settings: Optional[ExtractorSettings] = None, *,
                    cache: Optional[ExtractionCache] = None, workers: int = 1, progress: JobProgress = None,
                    stage: str = "coupled cuts", cancelled: Cancel = None
                    ) -> Dict[str, Tuple[Optional[dict], Optional[str]]]:
    """The entry (:func:`coupled_entry`) of every distinct cut of ``cuts`` at ``settings``' level by cut key,
    as (entry, None) or (None, why it failed): through ``cache``, the missing ones in ``workers`` processes
    when there are several, each stored as soon as it is solved. The cuts are a coupled group's: their
    neighbours are its members, every other copper 0 V (:mod:`coppernicus.engine.si.coupled`)."""
    settings = ExtractorSettings() if settings is None else settings
    return _entry_batch(_coupled_job, coupled_kind(settings), _stored_coupled, list(cuts), settings, cache,
                        workers, progress, stage, cancelled)


#: The pool jobs under the memory admission (:class:`_Runner`).
_ADMITTED = (_extract_worker, _coarse_job, _skin_job, _quick_skin_job, _coupled_job)


class _Batch:
    """Every distinct cut of a channel extracted once, through the cache; uncached cuts through
    ``runner`` (a process pool when ``workers`` > 1, declared in the assumptions), each stored as soon as
    it is solved, its batch counted to ``runner.progress``."""

    def __init__(self, settings: ExtractorSettings, cache: ExtractionCache, runner: _Runner):
        self.settings, self.cache, self.runner = settings, cache, runner
        self.done: Dict[str, CutExtraction] = {}
        self.failed: Dict[str, str] = {}
        self.solves = 0
        self.hits = 0                   # cuts read from the cache (A9 probes are not counted here)
        self.replaced: set = set()      # keys of cuts a piece no longer uses (_straighten)

    def used(self, pieces: Iterable["_Piece"]) -> Dict[str, CutExtraction]:
        """The extractions by key, without those of replaced cuts that none of ``pieces`` still has."""
        if not self.replaced:
            return self.done
        kept = {c.key for p in pieces for c in (p.cut_start, p.cut, p.cut_end)}
        return {k: e for k, e in self.done.items() if k not in self.replaced or k in kept}

    def get(self, cut: Cut) -> Optional[CutExtraction]:
        return self.done.get(cut.key)

    def run(self, cuts: Sequence[Cut], stage: str = "cut extractions") -> None:
        """Extract every cut of ``cuts`` not yet done or failed (``stage``: the batch's name in its
        progress reports)."""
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
                    self.done[cut.key] = _judged(CutExtraction.from_json(stored, line_net=cut.signal.net),
                                                 self.settings)
                    self.hits += 1
                    continue
                except (KeyError, TypeError, ValueError, AttributeError):
                    pass
            pending.append(cut)
        tick = self.runner.counter(stage, "cuts", len(todo), len(todo) - len(pending))
        if self.runner.pooled(len(pending)):
            made: Dict[int, CutExtraction] = {}

            def finished(i: int, out, err) -> None:     # stored as it finishes: a stop keeps it
                if err is None:
                    data, store = out
                    e = CutExtraction.from_json(data, line_net=pending[i].signal.net, from_cache=False)
                    problem = self.cache.put(e.cache_key, data) if store else None
                    made[i] = replace(e, warnings=e.warnings + (problem,)) if problem else e
                if tick is not None:
                    tick()
            results, _ = self.runner.map(_extract_worker, [(cut, self.settings) for cut in pending], finished)
            for i, (cut, (_, err)) in enumerate(zip(pending, results)):
                if err is not None:
                    self.failed[cut.key] = str(err)
                    continue
                self.done[cut.key] = made[i]
                self.solves += 1
            return
        for cut in pending:
            self.runner.check()
            try:
                e = _solve_cut(cut, self.settings, self.cache, cache_key(cut, self.settings))
            except (ValueError, RuntimeError) as err:
                self.failed[cut.key] = str(err)
            else:
                self.done[cut.key] = e
                self.solves += 1
            if tick is not None:
                tick()


@dataclass(frozen=True, eq=False)
class CutBatch:
    """The extractions of a set of cuts (:func:`extract_cuts`): by cut key the extracted ones and why the
    others failed; ``counts``: ``solves`` (cuts solved here), ``cut_hits`` (cuts read from the cache),
    ``distinct_cuts`` (distinct keys asked), and the cache's own counters over the call (``memory_hits``,
    ``disk_hits``, ``misses``, ``writes``, ...)."""
    extractions: Dict[str, CutExtraction]
    failed: Dict[str, str]
    counts: Dict[str, int]


def extract_cuts(cuts: Sequence[Cut], settings: Optional[ExtractorSettings] = None, *,
                 cache: Optional[ExtractionCache] = None, workers: int = 1, progress: JobProgress = None,
                 stage: str = "cut extractions") -> CutBatch:
    """Every distinct cut of ``cuts`` extracted once (:func:`extract_cut`'s rules), through ``cache`` (None:
    the default cache), the uncached ones in ``workers`` processes when there are several (the same results,
    bit for bit), each stored as soon as it is solved. A cut the solver refuses (ValueError, RuntimeError) is
    listed in ``failed`` with the reason, the others go on. ``progress`` (optional, :data:`JobProgress`)
    hears the batch's count, named ``stage``. Used to re-extract a channel's own cuts with other materials
    (Task 4.1)."""
    if not (isinstance(workers, int) and workers >= 1):
        raise ValueError(f"workers must be an int >= 1, not {workers!r}")
    settings = ExtractorSettings() if settings is None else settings
    cache = default_cache() if cache is None else cache
    before = dict(cache.stats)
    runner = _Runner(workers, progress=progress)
    try:
        batch = _Batch(settings, cache, runner)
        batch.run(list(cuts), stage)
    finally:
        runner.close()
    after = cache.stats
    counts = {k: after[k] - before.get(k, 0) for k in after}
    counts.update(solves=batch.solves, cut_hits=batch.hits, distinct_cuts=len(batch.done) + len(batch.failed))
    return CutBatch(dict(batch.done), dict(batch.failed), counts)


def _stored_skin(stored: Optional[dict]) -> Optional[Tuple[Optional[SkinFactor], Optional[str]]]:
    """A stored skin entry's (factor, why it is missing), or None when the entry is not one (a miss)."""
    if not isinstance(stored, dict) or "skin" not in stored:
        return None
    reason = stored.get("skin_reason")
    if stored["skin"] is None:
        return (None, reason) if isinstance(reason, str) else None
    try:
        return SkinFactor.from_json(stored["skin"]), None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _stored_quick_skin(stored: Optional[dict]) -> Optional[Tuple[Optional[Tuple[float, float]],
                                                                 Optional[str]]]:
    """As :func:`_stored_skin`, of a 4h entry: ((S, inductance), why it is missing), or None (a miss)."""
    if not isinstance(stored, dict) or "quick_skin" not in stored:
        return None
    got, reason = stored["quick_skin"], stored.get("skin_reason")
    if got is None:
        return (None, reason) if isinstance(reason, str) else None
    if not (isinstance(got, (list, tuple)) and len(got) == 2 and all(_real(x) and x > 0 for x in got)):
        return None
    return (float(got[0]), float(got[1])), None


def skin_factors(cuts: Sequence[Cut], settings: Optional[ExtractorSettings] = None, *,
                 cache: Optional[ExtractionCache] = None, workers: int = 1, progress: JobProgress = None,
                 stage: str = "skin factors", cancelled: Cancel = None
                 ) -> Dict[str, Tuple[Optional[SkinFactor], Optional[str]]]:
    """The skin factor of every distinct cut of ``cuts`` by cut key, as (factor, None) or (None, why it is
    missing), from vacuum solves alone (:func:`_skin_job`: no Z, no extraction): an accuracy target's cells,
    whose quick-level extractions carry none. S does not depend on the dielectrics, so each is solved, and
    stored, without them (:func:`~coppernicus.engine.si.skin_situations.vacuum_cut`): a sweep over their
    values solves it once. Through ``cache`` (kind "skin": the same entry whatever the run's level), the
    uncached ones in ``workers`` processes when there are several, each stored as soon as it is solved. A cut
    that fails is not stored (a later run solves it again); when a process dies (the system took its
    memory), the cuts left have failed. ``cancelled()`` (optional) is asked as :class:`_Runner` does: the ones
    solved by then are kept."""
    return _skin_batch(_skin_job, "skin", _stored_skin, cuts, settings, cache, workers, progress, stage,
                       cancelled)


def quick_skin_factors(cuts: Sequence[Cut], settings: Optional[ExtractorSettings] = None, *,
                       cache: Optional[ExtractionCache] = None, workers: int = 1,
                       progress: JobProgress = None, stage: str = "skin factors, 4h mesh",
                       cancelled: Cancel = None
                       ) -> Dict[str, Tuple[Optional[Tuple[float, float]], Optional[str]]]:
    """:func:`skin_factors` on the 4h mesh alone (:func:`_quick_skin_job`, kind "skin 4h"): by cut key ((S in
    1/m, the line's inductance in H/m), None) or (None, why)."""
    return _skin_batch(_quick_skin_job, "skin 4h", _stored_quick_skin, cuts, settings, cache, workers,
                       progress, stage, cancelled)


def _skin_batch(job, kind: str, read, cuts: Sequence[Cut], settings: Optional[ExtractorSettings],
                cache: Optional[ExtractionCache], workers: int, progress: JobProgress, stage: str,
                cancelled: Cancel) -> dict:
    """:func:`skin_factors` for ``job``, its entries' ``kind`` and their reader."""
    settings = full_level_settings(ExtractorSettings() if settings is None else settings)
    asked = {c.key: vacuum_cut(c) for c in cuts}
    got = _entry_batch(job, kind, read, asked.values(), settings, cache, workers, progress, stage, cancelled)
    return {k: got[c.key] for k, c in asked.items()}


def _entry_batch(job, kind: str, read, cuts, settings: ExtractorSettings, cache: Optional[ExtractionCache],
                 workers: int, progress: JobProgress, stage: str, cancelled: Cancel) -> dict:
    """Every distinct cut of ``cuts`` through ``cache`` as an entry of ``kind``, the missing ones solved by
    ``job(cut, settings)`` (in ``workers`` processes when there are several), each stored as soon as it is
    solved: by cut key ``read`` of its entry, or (None, why) for one that failed (not stored)."""
    from concurrent.futures.process import BrokenProcessPool
    if not (isinstance(workers, int) and workers >= 1):
        raise ValueError(f"workers must be an int >= 1, not {workers!r}")
    cache = default_cache() if cache is None else cache
    got: Dict[str, tuple] = {}
    todo: Dict[str, Tuple[str, Cut]] = {}
    for c in cuts:
        if c.key in got or c.key in todo:
            continue
        key = cache_key(c, settings, kind=kind)
        stored = read(cache.get(key))
        if stored is not None:
            got[c.key] = stored
        else:
            todo[c.key] = (key, c)
    names, keys = list(todo), [key for key, _ in todo.values()]
    runner = _Runner(workers, cancelled, progress)
    tick = runner.counter(stage, "cuts", len(got) + len(todo), len(got))

    def finished(i: int, entry, err) -> None:           # stored as it finishes: a stop keeps it
        if err is None:
            cache.put(keys[i], entry)                   # a write problem only costs a later run its time
        got[names[i]] = read(entry) if err is None else (None, f"its solve failed: {err}")
        if tick is not None:
            tick()
    try:
        runner.map(job, [(c, settings) for _, c in todo.values()], finished)
    except BrokenProcessPool as err:
        for k in names:
            got.setdefault(k, (None, f"its solve failed: a solver process died ({err})"))
    finally:
        runner.close()
    return got


def skin_stored(cut: Cut, settings: ExtractorSettings, cache: ExtractionCache) -> Tuple[bool, bool]:
    """Whether ``cut``'s 4h value and its skin factor are in ``cache`` (:func:`quick_skin_factors` and
    :func:`skin_factors` would solve nothing for it)."""
    c, full = vacuum_cut(cut), full_level_settings(settings)
    return (_stored_quick_skin(cache.get(cache_key(c, full, kind="skin 4h"))) is not None,
            _stored_skin(cache.get(cache_key(c, full, kind="skin"))) is not None)


def extract_channel(board: Union[Board, BoardSnapshot], graph: NetGraph, path: NetPath,
                    reference_nets: ReferenceNets, stackup: SiStackup, *, window_mm: Optional[float] = None,
                    settings: Optional[ExtractorSettings] = None, cache: Optional[ExtractionCache] = None,
                    workers: int = 1, t_r_s: Optional[float] = None,
                    waveform_error_pct_of_swing: float = DEFAULT_WAVEFORM_ERROR_PCT_OF_SWING,
                    cancelled: Cancel = None, cutter: Optional[PathCutter] = None,
                    progress: JobProgress = None, stretches: Optional[Spans] = None) -> ChannelExtraction:
    """The line constants of ``path`` (its sections by Task 1.4, inputs as :func:`channel_sections`):
    per section the coupling window grown per spec A9, non-uniform pieces split to the error target,
    every distinct cut extracted once with error control, through ``cache`` (None: the default cache);
    ``workers`` > 1 extracts the uncached cuts and solves the coupling probes in that many processes
    (the results are the same, bit for bit). ``t_r_s``: the edge's 0-100 % ramp time (s; convert a
    measured 20-80 % or 10-90 % time with :func:`ramp_time_0_100_s`); given, electrically short pieces
    take one cut and no subdivision (module docstring), ``waveform_error_pct_of_swing`` being the budget
    ε (% of the swing). ``cancelled()`` (optional) is asked inside every section walk (before each
    piece and cut batch), before each window-growth round and cut batch, before each cut solved in
    this process and before each result taken from the pool: True raises
    :class:`~coppernicus.engine.solve.Cancelled` there (within one walk or one cut batch). ``cutter``
    (optional): a :class:`~coppernicus.engine.si.sections.PathCutter` of these very board, graph, path,
    reference nets and stackup (the same objects), e.g. the one an estimate walked: its walks and cuts
    are reused (the results are the same, bit for bit); its walks ask its own ``cancelled``. ``progress``
    (optional, :data:`JobProgress`) hears the count of every batch of solves (the relevance distance's, each
    window-growth round's probes, the 2h solves, the cut extractions and each subdivision round's), each
    solve stored in ``cache`` as soon as it finishes. ``stretches`` (optional; path spans, mm, in order and
    apart): only the line there is extracted, its window growth and probes included, by the same rules and
    through the same cache entries; the segments tile the sections' parts in the stretches, ``sections`` stays
    the whole path's, and the relevance distance is each layer situation's on the whole path. See the module
    docstring for every rule."""
    if cutter is not None and not cutter.made_from(board, graph, path, reference_nets, stackup):
        raise ValueError("cutter is a PathCutter of another board, net graph, path, reference nets or "
                         "stackup: give the one made from these (the same objects)")
    if not (isinstance(workers, int) and workers >= 1):
        raise ValueError(f"workers must be an int >= 1, not {workers!r}")
    if t_r_s is not None and not (math.isfinite(t_r_s) and t_r_s > 0):
        raise ValueError(f"t_r_s must be a positive time in seconds, not {t_r_s!r}")
    if not (math.isfinite(waveform_error_pct_of_swing) and 0 < waveform_error_pct_of_swing < 100):
        raise ValueError("waveform_error_pct_of_swing must be a percentage above 0 and below 100, not "
                         f"{waveform_error_pct_of_swing!r}")
    runner = _Runner(workers, cancelled, progress)
    try:
        return _extract_channel(board, graph, path, reference_nets, stackup, window_mm, settings, cache,
                                runner, t_r_s, waveform_error_pct_of_swing, cutter, stretches)
    finally:
        runner.close()


def _extract_channel(board: Union[Board, BoardSnapshot], graph: NetGraph, path: NetPath,
                     reference_nets: ReferenceNets, stackup: SiStackup, window_mm: Optional[float],
                     settings: Optional[ExtractorSettings], cache: Optional[ExtractionCache], runner: _Runner,
                     t_r_s: Optional[float], waveform_error_pct_of_swing: float,
                     cutter: Optional[PathCutter] = None, stretches: Optional[Spans] = None
                     ) -> ChannelExtraction:
    """:func:`extract_channel` past its argument checks."""
    t0 = time.perf_counter()
    workers = runner.workers
    settings = ExtractorSettings() if settings is None else settings
    fallback: Optional[str] = None
    if settings.target_pct is not None and t_r_s is None:     # D3: no edge, no cells: the quick level
        fallback = target_fallback_text(settings.target_pct)
        settings = target_fallback_settings(settings)
    cache = default_cache() if cache is None else cache
    before = dict(cache.stats)
    if cutter is None:
        cutter = PathCutter(board, graph, path, reference_nets, stackup, cancelled=runner.cancelled)
    base = whole = cutter.sections(window_mm)
    if stretches is not None:       # the parts of the sections there, wider windows walked there alone
        base = replace(whole, sections=sections_within(cutter, window_mm, stretches))
        cutter = cutter.over(stretches)
    t_sections = time.perf_counter()
    counts = {"probes": 0, "probes_parallel": 0}
    target = settings.control.target_error_pct
    limit = variation_limit_pct(settings)
    issues: List[Union[SectionIssue, ExtractIssue]] = []
    # Task 1.4's "window_edge" and "floating" issues say its cut is not yet solver input: here the
    # window grows (what is left is a window_cap issue) and floating copper is charge-neutral
    resolved_kinds = {"window_edge", "floating"}
    issues += [i for i in base.issues if i.kind not in resolved_kinds]

    # 0: d_rel per layer situation (section merging; its cuts' cache traffic counted apart, d_rel_solves)
    notes: List[str] = []                    # d_rel and 2h failures and cache write problems (review M12)
    relevance = (_relevance(cutter, whole.sections, settings, cache, runner, counts, notes,
                            None if stretches is None else base.sections) if _SECTMERGE else {})
    before = dict(cache.stats)
    t_rel = time.perf_counter()
    if settings.target_pct is not None:                       # the accuracy target: rise-time cells
        cells = _extract_cells(cutter, base, relevance, settings, cache, runner, t_r_s,   # type: ignore
                               waveform_error_pct_of_swing, window_mm, issues, notes, counts,
                               (t0, t_sections, t_rel), before)
        return cells if base is whole else replace(cells, sections=whole)

    # A: the window of each section (spec A9), its pieces there; the super quick level: the starting window,
    # fixed
    grown: List[Tuple[Section, float, _Window, List[str]]] = []
    windows = (_fixed_windows(cutter, base.sections, window_mm, relevance, runner, issues)
               if settings.super_quick
               else _grow_all(cutter, base.sections, window_mm, settings, cache, counts, runner, relevance))
    for s, w0, g, err in windows:
        blocking = []
        if g is None:                                        # e.g. a probe the solver refuses
            g = _Window(w0, [_Piece(s.start_mm, s.end_mm, s.uniform, s.cut_start, s.cut, s.cut_end)], [], [],
                        [], {}, False, str(err))
            issues.append(ExtractIssue(WINDOW_FAILED, f"section {s.index}: the coupling window could not be "
                                       f"checked ({err}); extracted at {w0:g} mm, spec A9 not confirmed",
                                       section=s.index))
            blocking.append("coupling window not checked")
        for r in ([] if settings.super_quick else g.left):     # at the cap, a reason known to hold there (no
            # doubled cut); a super quick window's are its SUPER_QUICK_WINDOW issue
            issues.append(ExtractIssue(WINDOW_CAP, f"section {s.index} at the maximum window {g.window:g} mm "
                                       f"({settings.max_window_factor:g} × {w0:g} mm): {r}", section=s.index))
        if settings.super_quick and g.left:      # a fixed window cutting near copper (_fixed_windows' issue)
            blocking.append(f"super quick level: {'; '.join(g.left)} (held at 0 V; the full and quick levels "
                            "grow the window)")
        grown.append((s, w0, g, blocking))
    counts["window_capped_sections"] = sum(1 for _, _, g, _ in grown if g.capped)
    counts["sections_not_probed"] = sum(1 for _, _, g, _ in grown if not g.probed and not g.capped)
    t_grow = time.perf_counter()

    # P, M (section merging): strict pruning within d_rel, then merging at 2h
    final: List[List[_Piece]] = [list(g.pieces) for _, _, g, _ in grown]
    if _SECTMERGE:
        _prune(grown, final, relevance, counts, runner)
        _merge(grown, final, settings, cache, runner, counts, notes)
    # H (section merging): the far hold on the final cuts of the held window classes (never on _grow's cuts;
    # the pieces of final[k] all have section k's window: pruning and merging join one window only)
    hold = _held_sections(grown, relevance) if _SECTMERGE and not settings.super_quick else {}
    for k, d_rel_mm in hold.items():
        runner.check()
        for p in final[k]:
            _hold_piece(p, d_rel_mm, grown[k][2].window)
    t_merge = time.perf_counter()

    # B: every cut of every piece; C: split non-uniform pieces while they vary too much
    batch = _Batch(settings, cache, runner)
    if t_r_s is None:
        batch.run([c for pieces in final for p in pieces for c in (p.cut_start, p.cut, p.cut_end)])
    else:                    # electrically short pieces: the middle cuts first; the ends of the others
        short_limit = 0.5 * waveform_error_pct_of_swing / 100.0
        batch.run([p.cut for pieces in final for p in pieces], "cut extractions, middle cuts")
        _straighten([p for pieces in final for p in pieces], batch, cutter)
        for pieces in final:
            for p in pieces:
                if not p.uniform:
                    bound = _reflection_bound(p.end_mm - p.start_mm, batch.get(p.cut), t_r_s)
                    p.electrically_short = bound is not None and bound <= short_limit
        # a run of adjacent short pieces must meet the bound as a whole (coherent reflections, worst case)
        for run in _short_runs([(s.index, p) for (s, _, _, _), pieces in zip(grown, final) for p in pieces]):
            total = math.fsum(_reflection_bound(p.end_mm - p.start_mm, batch.get(p.cut), t_r_s)  # type: ignore
                              for _, p in run)
            if total > short_limit:
                for _, p in run:
                    p.electrically_short = False
                sections = sorted({k for k, _ in run})
                issues.append(ExtractIssue(
                    SHORT_RUN_OVER_BOUND, f"section(s) {', '.join(map(str, sections))}: {len(run)} adjacent "
                    f"pieces of {_spans([p for _, p in run])}, each electrically short alone, reflect up to "
                    f"{100 * total:.2g} % of the swing together (2Στ/t_r, coherent, |Γ| ≤ 1), above half the "
                    f"{waveform_error_pct_of_swing:g} % budget: subdivided as without an edge time",
                    section=sections[0]))
        batch.run([c for pieces in final for p in pieces if not (p.uniform or p.electrically_short)
                   for c in (p.cut_start, p.cut_end)], "cut extractions, end cuts")
    _straighten([p for pieces in final for p in pieces], batch, cutter)
    limited: Dict[int, List[_Piece]] = {}
    rounds = 0
    depth = subdivision_depth(settings)
    while True:
        new_cuts, changed = [], False
        for k, ((s, _, g, _), pieces) in enumerate(zip(grown, final)):
            out = []
            for p in pieces:
                if p.uniform or p.variation_pct is not None or p.electrically_short or p.unmeasured:
                    out.append(p)
                    continue
                mid = batch.get(p.cut)
                if mid is None or mid.z_line_ohm is None:    # not extracted, no reference: blocked as such
                    out.append(p)
                    continue
                half = 0.5 * (p.end_mm - p.start_mm)
                room = p.depth < depth and half >= settings.min_segment_mm
                why = _unmeasured(p, batch)
                if why is not None:                          # unknown, never 0 (M1 review A ruling)
                    if room and not p.unknown_split:         # split once more
                        a, b = _halves(p, cutter, g.window, unknown=True)
                        for x in (a, b) if k in hold else ():
                            _hold_piece(x, hold[k], g.window)
                        out += [a, b]
                        new_cuts += [a.cut, b.cut]
                        changed = True
                    else:
                        p.unmeasured = why
                        out.append(p)
                    continue
                v = _variation([batch.get(p.cut_start), batch.get(p.cut_end)], mid)   # type: ignore[list-item]
                if v is None or v <= limit:
                    p.variation_pct = v
                    out.append(p)
                elif not room:
                    p.variation_pct = v
                    limited.setdefault(s.index, []).append(p)
                    out.append(p)
                else:
                    a, b = _halves(p, cutter, g.window)
                    for x in (a, b) if k in hold else ():
                        _hold_piece(x, hold[k], g.window)
                    out += [a, b]
                    new_cuts += [a.cut, b.cut]
                    changed = True
            final[k] = out
        if not changed:
            break
        rounds += 1
        batch.run(new_cuts, f"cut extractions, subdivision round {rounds}")
        _straighten([p for pieces in final for p in pieces], batch, cutter)
    if _SECTMERGE:                  # every cut of every final piece, the halves included (Step F review I3)
        counts["pieces_held_far"], counts["sections_held_far"] = _hold_counts(final)
    for sec_index, pieces in sorted(limited.items()):
        worst = max(p.variation_pct for p in pieces)        # type: ignore[type-var]
        issues.append(ExtractIssue(SUBDIVISION_LIMIT, f"section {sec_index}: the line varies by up to "
                                   f"{worst:.3g} % along {len(pieces)} piece(s) of {_spans(pieces)} at the "
                                   f"subdivision limit ({depth} halvings, pieces of "
                                   f"{settings.min_segment_mm:g} mm), above {limit:g} %: added to their "
                                   "estimates", section=sec_index))
    for (s, _, _, _), pieces in zip(grown, final):
        short = [p for p in pieces if p.electrically_short]
        if short:
            worst = max(_reflection_bound(p.end_mm - p.start_mm, batch.get(p.cut), t_r_s)  # type: ignore
                        for p in short)
            issues.append(ExtractIssue(ELECTRICALLY_SHORT, f"section {s.index}: {len(short)} piece(s) of "
                                       f"{_spans(short)} electrically short (reflection at most "
                                       f"{100 * worst:.2g} % of the swing, 2τ/t_r with |Γ| ≤ 1, within half "
                                       f"the {waveform_error_pct_of_swing:g} % budget): one cut each at its "
                                       "middle, not subdivided, its variation not measured (Task 2.1 merges "
                                       "such pieces into a neighbour)", section=s.index))

    # D: the segments
    rules = merge_rules(settings)
    segments: List[LineSegment] = []
    for (s, w0, g, blocking), pieces in zip(grown, final):
        nxt0 = max(g.beyond_kb.items(), key=lambda kv: kv[1]) if g.beyond_kb else (None, None)
        for p in pieces:
            nxt = nxt0
            spanned = [grown[kk][2] for kk in p.sections] or [g]
            probed = all(w.probed and not w.capped and w.failed is None for w in spanned)
            if p.sections:                       # joined or merged: the largest over the sections it spans
                kbs: Dict[str, float] = {}
                for kk in p.sections:
                    for net, kb in grown[kk][2].beyond_kb.items():
                        kbs[net] = max(kbs.get(net, 0.0), kb)
                nxt = max(kbs.items(), key=lambda kv: kv[1]) if kbs else (None, None)
            e = batch.get(p.cut)
            block = list(blocking)
            n = len(segments)
            where = f"segment {n} ({p.start_mm:.6g}..{p.end_mm:.6g} mm)"
            if p.as_straight:
                e = _not_judged(e)
                block.append(AS_STRAIGHT)
            for c in () if p.as_straight else (p.cut, p.cut_start, p.cut_end):
                got = batch.get(c)
                if got is not None and got.near_wall and not got.no_reference:
                    block.append(NEAR_ARC_CENTRE)
                    break
            if e is None:
                msg = batch.failed.get(p.cut.key, "not extracted")
                issues.append(ExtractIssue(NOT_EXTRACTED, f"{where}: {msg}", segment=n, section=s.index))
                block.append(f"not extracted: {msg}")
            else:
                block += [f"{h} held at 0 V couples Kb {kb:.3g} ≥ {settings.kb_limit:g}" for h, kb in e.kb
                          if h in e.held and kb >= settings.kb_limit]
                if any(w.startswith(SNAPPED_TEXT) for w in e.warnings):
                    issues.append(ExtractIssue(
                        SNAPPED_RETRY, f"{where}: the mesher refused its cut; solved again with its copper "
                        "on the mesher's 1 nm grid (a shift below half a nanometre)", segment=n,
                        section=s.index))
                if e.no_reference:
                    block.append("no reference")
                    issues.append(ExtractIssue(NO_REFERENCE, f"{where}: the line has no reference in its "
                                               "cut: no Z", segment=n, section=s.index))
                elif e.weak_reference:
                    issues.append(ExtractIssue(WEAK_REFERENCE, f"{where}: weak reference (the box changes "
                                               "decay slowly: the impedance depends on copper outside the "
                                               "window): no reliable estimate", segment=n, section=s.index))
            if s.no_reference and not (e is not None and e.no_reference):
                # Task 1.4's per-layer verdict (its issue is passed through): the solver may refer the line
                # to copper of a net not confirmed on its layer (a cut with no reference at all says so above)
                block.append("no confirmed reference (no copper of a net confirmed as a reference on its "
                             "layer in the section's cut, Task 1.4)")
            if p.unmeasured:
                block.append(f"variation along it not measured: {p.unmeasured}")
                how = ("after one more halving" if p.unknown_split else
                       f"at the subdivision limit ({depth} halvings, pieces of "
                       f"{settings.min_segment_mm:g} mm)")
                issues.append(ExtractIssue(VARIATION_UNMEASURED, f"section {s.index}, {where}: the line's "
                                           f"variation along it is not measured ({p.unmeasured}) {how}: "
                                           "unknown, not 0, so no reliable estimate (not within the target)",
                                           segment=n, section=s.index))
            bound = None
            if t_r_s is not None and not p.uniform:
                b = _reflection_bound(p.end_mm - p.start_mm, e, t_r_s)
                bound = None if b is None else 100.0 * b
            segments.append(LineSegment(
                index=n, section=s.index, start_mm=p.start_mm, end_mm=p.end_mm, layer=s.layer,
                layer_id=s.layer_id, width_mm=s.width_mm, uniform=p.uniform, depth=p.depth,
                window_mm=g.window, default_window_mm=w0, window_reasons=tuple(g.reasons),
                cut_keys=(p.cut_start.key, p.cut.key, p.cut_end.key), extraction=e,
                variation_pct=p.variation_pct, next_neighbour=nxt[0], next_kb=nxt[1],
                blocking=tuple(dict.fromkeys(block)), electrically_short=p.electrically_short,
                reflection_bound_pct_of_swing=bound, variation_unmeasured=p.unmeasured, cut=p.cut,
                window_capped=g.capped, members=p.members,
                spans_sections=tuple(grown[kk][0].index for kk in p.sections),
                merge_bound_pct=None if p.merge_spread_pct is None else
                p.merge_spread_pct + rules.noise_pct + rules.relevance_pct,
                relevance_bound_pct=rules.relevance_pct if p.pruned and p.merge_spread_pct is None else None,
                hold_bound_pct=HOLD_BOUND_PCT if any(_is_held(c) for c in (p.cut_start, p.cut, p.cut_end))
                else None, beyond_probed=probed))
    t_end = time.perf_counter()
    after = cache.stats
    counts.update({k: after[k] - before.get(k, 0) for k in after})
    counts["solves"] = batch.solves
    counts["cut_hits"] = batch.hits
    counts["distinct_cuts"] = len(batch.done) + len(batch.failed)
    extracted = batch.used(p for pieces in final for p in pieces)
    warnings = list(dict.fromkeys(list(base.warnings) + [w for e in extracted.values() for w in e.warnings]
                                  + notes))
    assumptions = list(dict.fromkeys(list(base.assumptions) + list(ASSUMPTIONS)
                                     + [a for e in extracted.values() for a in e.assumptions]))
    assumptions.append(f"settings: coupling limit {settings.kb_limit:g}, window up to "
                       f"{settings.max_window_factor:g} × its default (the cap: no wider window walked, a "
                       "run-time bound: the largest window whose walk a real-board measurement kept under a "
                       "minute, 21-47 s at 4 × against 86-604 s at 8 ×), subdivision up to "
                       f"{depth} halvings and {settings.min_segment_mm:g} mm "
                       "pieces, " + (f"variation limit {limit:g} % (the "
                                     f"{'quick' if settings.quick else 'super_quick'} level's, a constant)"
                                     if settings.quick or settings.super_quick
                                     else f"variation share {settings.variation_share:g} of the {target:g} % "
                                     "target"))
    if settings.super_quick:
        assumptions.append(f"{SUPER_QUICK_TEXT}; one fixed window per layer (its default or the caller's), "
                           f"no growth and no coupling probe; d_rel at {SUPER_QUICK_D_REL_THRESHOLD_PCT:g} % "
                           "(pruned pieces carry it); the merge on the 8h mesh (tolerance "
                           f"{SUPER_QUICK_MERGE_TOL_PCT:g} %, noise {COARSE_8H_NOISE_PCT:g} %); at most "
                           f"{SUPER_QUICK_MAX_SUBDIVISION_DEPTH} halving above "
                           f"{SUPER_QUICK_VARIATION_LIMIT_PCT:g} % variation; no far hold")
    if counts.get("sections_held_far"):
        assumptions.append(hold_text())
    if workers > 1:
        assumptions.append(f"parallel: uncached cuts extracted and coupling probes solved in up to {workers} "
                           "processes (same results); the cut extractions and 2h solves under the memory "
                           "admission (lightest expected memory first: a class runs one job at a time until "
                           "a worker's peak memory for it is measured, and always where it can't be read)")
    if t_r_s is not None:
        assumptions.append(
            f"electrically short pieces (Q13's merge bound): edge t_r = {t_r_s * 1e12:g} ps (its 0-100 % "
            "ramp time; a measured 20-80 % or 10-90 % time converts with ramp_time_0_100_s), "
            f"ε = {waveform_error_pct_of_swing:g} % of the swing; a non-uniform piece of Task 1.4 whose "
            "delay τ (its middle cut's delay per metre × its length) gives 2τ/t_r ≤ ε/2 reflects at most ε/2 "
            "of the swing whatever its impedance (|Γ| ≤ 1): one cut at its middle, no subdivision, its "
            "estimate the cut's and its variation along it not measured (not within the target); a maximal "
            "run of adjacent short pieces must meet the bound with the sum of their delays too (coherent "
            "reflections, worst case), else its pieces are subdivided as without an edge time; Task 2.1 "
            "merges short pieces into a neighbour")
    if fallback is not None:
        warnings.append(fallback)
        assumptions.append(fallback)
    issues += _far_plane_issue(cutter, segments, settings)
    return ChannelExtraction(
        net=base.net, sections=whole, segments=tuple(segments), regions=base.regions, cuts=dict(extracted),
        issues=tuple(issues), assumptions=tuple(assumptions), warnings=tuple(warnings),
        timing_s={"sections_s": t_sections - t0, "d_rel_s": t_rel - t_sections, "window_s": t_grow - t_rel,
                  "merge_s": t_merge - t_grow, "extract_s": t_end - t_merge,
                  "total_s": t_end - t0},
        counts=counts, settings=settings, relevance=tuple(relevance.values()),
        target=None if fallback is None else {"target_pct": settings.quick_error_pct, "t_r_s": None,
                                              "fallback": fallback})


def _halves(p: _Piece, cutter: PathCutter, window: float, unknown: bool = False) -> Tuple[_Piece, _Piece]:
    """``p`` split at its middle: two pieces one level deeper, each with a new middle cut, ``p``'s middle
    cut their shared end (``unknown``: split because ``p``'s variation was unknown)."""
    half = 0.5 * (p.end_mm - p.start_mm)
    m = p.start_mm + half
    q1 = cutter.cut(p.start_mm + 0.5 * half, window)
    q3 = cutter.cut(m + 0.5 * half, window)
    return (_Piece(p.start_mm, m, False, p.cut_start, q1, p.cut, p.depth + 1, unknown_split=unknown,
                   as_straight=p.as_straight),
            _Piece(m, p.end_mm, False, p.cut, q3, p.cut_end, p.depth + 1, unknown_split=unknown,
                   as_straight=p.as_straight))


def _spans(pieces: Sequence[_Piece]) -> str:
    return ", ".join(f"{p.start_mm:.6g}..{p.end_mm:.6g} mm" for p in pieces)


# ---- the accuracy target: rise-time cells -----------------------------------------------------------------


def target_fallback_settings(settings: ExtractorSettings) -> ExtractorSettings:
    """The settings a run with an accuracy target and no edge time extracts with: the quick level, judged
    against the target (owner decision D3)."""
    return replace(settings, target_pct=None, quick=True, quick_error_pct=float(settings.target_pct))  # type: ignore


def target_fallback_text(target_pct: float) -> str:
    """What a run with an accuracy target and no edge time does instead (owner decision D3)."""
    return (f"accuracy target {target_pct:g} %: no edge time (the driver's IBIS ramp, a simple driver's "
            "edge or a stimulus that states one), so no rise-time cells: the quick level ran instead "
            f"(today's pipeline, every section judged against {target_pct:g} %); no edge was assumed")


class TargetGrowth(NamedTuple):
    """What the accuracy target may solve for a leg's sections beyond their cuts at the default window
    (:func:`target_growth`; an estimate's counts, no solve made).

    Expected: ``profile_cuts`` and ``middle_cuts`` are each section's (8h profile; 4h and quick solves), at
    the window it starts at, or, where its reference reaches a side wall only of a wider window (that
    growth is certain), at that one, its pieces cut there; ``grown_cuts``: those of the profile's cuts that
    a section got by growing. Upper: ``max_profile_count``, ``max_middle_count`` (each a 4h and a quick
    solve at most) and ``max_probe_count``, with every window grown to the cap and every non-uniform piece
    split to the depth limit."""
    profile_cuts: Tuple[Cut, ...]
    middle_cuts: Tuple[Cut, ...]
    grown_cuts: Tuple[Cut, ...]
    max_profile_count: int
    max_middle_count: int
    max_probe_count: int


def target_growth(cutter: PathCutter, sections: Sequence[Section], window_mm: Optional[float],
                  settings: ExtractorSettings) -> TargetGrowth:
    """:class:`TargetGrowth` of ``sections`` (the walk at the default window). The wider windows are walked,
    as the run would when it grows them; a walk that fails leaves that window out."""
    def split_counts(pieces: Sequence[_Piece]) -> Tuple[int, int]:
        cuts = mids = 0
        for p in pieces:
            d = 0
            while (not p.uniform and d < settings.max_subdivision_depth
                   and 0.5 * (p.end_mm - p.start_mm) / 2 ** d >= settings.min_segment_mm):
                d += 1
            cuts += 1 if p.uniform else 2 ** (d + 1) + 1
            mids += 2 ** d
        return cuts, mids

    profile: List[Cut] = []
    middle: List[Cut] = []
    grown: List[Cut] = []
    max_profile = max_middle = max_probe = 0
    for s in sections:
        default = cutter.layer_window_mm(s.layer_id)
        w0 = window_mm if window_mm is not None else default
        piece = _Piece(s.start_mm, s.end_mm, s.uniform, s.cut_start, s.cut, s.cut_end)
        # as _extract_cells' open_window: these sections grow before the profile, by the quick level's walk
        walked = not s.no_reference and (
            w0 < default * (1.0 - 1e-9)
            or not all(_reaches_side_wall(c) for c in (s.cut_start, s.cut, s.cut_end)))
        at = {w0: [piece]}
        w = w0
        while WINDOW_GROWTH * w <= settings.max_window_factor * w0 * (1 + 1e-12):
            w *= WINDOW_GROWTH
            if walked:
                try:
                    at[w] = _pieces(cutter, w, s.start_mm, s.end_mm)
                except Cancelled:
                    raise
                except (ValueError, RuntimeError):
                    break
        expected = w0
        if walked:
            for w in sorted(at)[1:]:
                pairs = [(cutter.cut(pos, expected, toward), cutter.cut(pos, w, toward))
                         for p in at[expected] + at[w] for pos, toward in p.samples()]
                if not any(not _reaches_side_wall(a) and _reaches_side_wall(b) for a, b in pairs):
                    break
                expected = w
        own = [c for p in at[expected] for c in ([p.cut] if p.uniform else [p.cut_start, p.cut, p.cut_end])]
        profile += own
        middle += [p.cut for p in at[expected]]
        if expected != w0:
            grown += own
        counts = [split_counts(pieces) for pieces in at.values()]
        cuts, mids = max(c for c, _ in counts), max(m for _, m in counts)
        max_middle += mids
        if walked:                          # profiled once, at its final window; probed at each round
            max_profile += cuts
            windows = sorted(at)
            max_probe += sum(len({x for p in at[a] + at[b] for x in p.samples()})
                             for a, b in zip(windows, windows[1:]))
        else:                               # profiled at its window, again at a grown one; two rounds
            max_profile += 2 * cuts
            max_probe += 2 * mids
    return TargetGrowth(tuple(profile), tuple(middle), tuple(grown), max_profile, max_middle, max_probe)


def _cell_values(pieces: Sequence[Tuple[float, float, float]]) -> Tuple[float, float]:
    """(Z̄, delay per metre) of pieces (length mm, Z, delay per metre): L and C summed."""
    ls = math.fsum(z * d * n for n, z, d in pieces)
    cs = math.fsum(d / z * n for n, z, d in pieces)
    length = math.fsum(n for n, _, _ in pieces)
    return math.sqrt(ls / cs), math.sqrt(ls * cs) / length


def _eps_tau(pieces: Sequence[Tuple[float, float, float]], z_bar: float) -> float:
    """Σ |ln(Z_i / Z̄)| · τ_i (s) of pieces (length mm, Z, delay per metre)."""
    return math.fsum(abs(math.log(z / z_bar)) * d * n * 1e-3 for n, z, d in pieces)


def _profile_value(p: _Piece, coarse) -> Optional[Tuple[float, float]]:
    """A piece's profile (Z, delay per metre): its middle cut's, or for a non-uniform piece with all three
    cuts solved its L and C Simpson-weighted (1, 4, 1)/6 over its ends and middle; None: not solved."""
    mid = coarse.get(p.cut.key)
    if mid is None:
        return None
    if p.uniform:
        return mid[0], mid[1]
    ends = coarse.get(p.cut_start.key), coarse.get(p.cut_end.key)
    if ends[0] is None or ends[1] is None:
        return mid[0], mid[1]
    v = (ends[0], mid, ends[1])
    w = (1.0, 4.0, 1.0)
    ls = sum(wi * x[0] * x[1] for wi, x in zip(w, v)) / 6.0
    cs = sum(wi * x[1] / x[0] for wi, x in zip(w, v)) / 6.0
    return math.sqrt(ls / cs), math.sqrt(ls * cs)


def _recut(p: _Piece, cutter: PathCutter, window: float) -> _Piece:
    """``p`` with its cuts taken at ``window`` at the same positions (no walk: single cuts)."""
    if p.uniform:
        c = cutter.cut(0.5 * (p.start_mm + p.end_mm), window)
        return replace(p, cut_start=c, cut=c, cut_end=c)
    return replace(p, cut_start=cutter.cut(p.start_mm, window, toward_mm=p.end_mm),
                   cut=cutter.cut(0.5 * (p.start_mm + p.end_mm), window),
                   cut_end=cutter.cut(p.end_mm, window, toward_mm=p.start_mm))


def _runs(members: Sequence[int], alone: Callable[[int], bool]) -> List[List[int]]:
    """``members`` cut into runs: each member for which ``alone`` holds is a run of its own, the members
    between them runs of consecutive members."""
    runs: List[List[int]] = []
    cur: List[int] = []
    for i in members:
        if alone(i):
            if cur:
                runs.append(cur)
            runs.append([i])
            cur = []
        else:
            cur.append(i)
    if cur:
        runs.append(cur)
    return runs


def _extract_cells(cutter: PathCutter, base: ChannelSections, relevance: Dict[tuple, Relevance],
                   settings: ExtractorSettings, cache: ExtractionCache, runner: "_Runner", t_r_s: float,
                   pct: float, window_mm: Optional[float], issues: list, notes: List[str],
                   counts: Dict[str, int], times: Tuple[float, float, float], before: dict
                   ) -> ChannelExtraction:
    """:func:`extract_channel` with an accuracy target (module docstring "Accuracy target"), past the walk
    and the relevance distance."""
    t0, t_sections, t_rel = times
    target = float(settings.target_pct)                                       # type: ignore[arg-type]
    reps_settings = target_rep_settings(settings)
    frac, beta = SEGMENTATION_FRACTION, CELL_BETA_SHARE * pct / 100.0
    lim_tau = frac * t_r_s
    d_rel_pct = TARGET_D_REL_THRESHOLD_PCT

    # A: every section at its starting window (its growth is decided below, at its pieces' cuts), except where
    # copper beyond that window may change the line's Z: a window narrower than its layer's default, or a cut
    # whose reference reaches no side wall. Those grow here by the quick level's walk (:func:`_grow`), which
    # sees where the copper beyond the window starts and ends; their pieces are cut at their final window.
    def open_window(s: Section, w0: float) -> bool:
        return not s.no_reference and (
            w0 < cutter.layer_window_mm(s.layer_id) * (1.0 - 1e-9)
            or not all(_reaches_side_wall(c) for c in (s.cut_start, s.cut, s.cut_end)))
    grown = []
    for s in base.sections:
        w0 = window_mm if window_mm is not None else cutter.layer_window_mm(s.layer_id)
        piece = _Piece(s.start_mm, s.end_mm, s.uniform, s.cut_start, s.cut, s.cut_end)
        grown.append((s, w0, _Window(w0, [piece], [], [], [], {}, False, probed=False), []))
    settled: set = set()                          # the sections whose window is final here
    walked = [k for k, (s, w0, _, _) in enumerate(grown) if open_window(s, w0)]
    for k, (s, w0, g, err) in zip(walked, _grow_all(cutter, [grown[k][0] for k in walked], window_mm,
                                                    reps_settings, cache, counts, runner, relevance)):
        if g is None:                             # e.g. a cut or a probe that fails: at its starting window
            grown[k][2].failed = str(err)
        else:
            grown[k] = (s, w0, g, [])
            settled.add(k)
    final: List[List[_Piece]] = [list(g.pieces) for _, _, g, _ in grown]
    _prune(grown, final, relevance, counts, runner)
    flat: List[Tuple[int, _Piece]] = [(k, p) for k, pieces in enumerate(final) for p in pieces]

    # P: the 8h profile of every distinct cut of every piece; non-uniform pieces split on it
    coarse: Dict[str, Optional[Tuple[float, float, float]]] = {}

    def cuts_of(p: _Piece) -> List[Cut]:
        return [p.cut] if p.uniform else [p.cut_start, p.cut, p.cut_end]

    def profile(pieces: Sequence[_Piece], stage: str) -> None:
        need = [c for p in pieces for c in cuts_of(p) if c.key not in coarse]
        if need:
            coarse.update(coarse_lines(need, settings, cache, runner, counts, notes, stage,
                                       TARGET_PROFILE_LEVEL))
    depth = settings.max_subdivision_depth
    rounds = 0
    while True:
        profile([p for _, p in flat], "accuracy target, 8h profile" + (f", round {rounds}" if rounds else ""))
        out: List[Tuple[int, _Piece]] = []
        changed = False
        for k, p in flat:
            runner.check()
            if p.uniform or p.variation_pct is not None or p.unmeasured:
                out.append((k, p))
                continue
            mid = coarse.get(p.cut.key)
            if mid is None:                       # no profile: its variation is unknown, not 0
                p.unmeasured = "its middle cut's 8h solve failed"
                out.append((k, p))
                continue
            room = p.depth < depth and 0.5 * (p.end_mm - p.start_mm) >= settings.min_segment_mm
            ends = coarse.get(p.cut_start.key), coarse.get(p.cut_end.key)
            if ends[0] is None or ends[1] is None:
                if room and not p.unknown_split:
                    out += [(k, h) for h in _halves(p, cutter, grown[k][2].window, unknown=True)]
                    changed = True
                else:
                    p.unmeasured = "an end cut's 8h solve failed"
                    out.append((k, p))
                continue
            v = 100.0 * max(abs(e[i] / mid[i] - 1.0) for e in ends for i in (0, 1))
            if v > TARGET_VARIATION_LIMIT_PCT and room:
                out += [(k, h) for h in _halves(p, cutter, grown[k][2].window)]
                changed = True
            else:
                p.variation_pct = v
                out.append((k, p))
        flat = out
        if not changed:
            break
        rounds += 1
    for _, p in flat:
        if p.uniform and p.variation_pct is None:
            p.variation_pct = 0.0
    values = [_profile_value(p, coarse) for _, p in flat]

    # C: the cells (consecutive pieces of one layer, width, window, reference set, no discontinuity between
    # them, nothing blocking; closed at frac·t_r of delay or when the averaging bound would pass β)
    def blocked(k: int) -> bool:
        s, _, g, b = grown[k]
        return bool(b) or g.failed is not None or s.no_reference

    def last_section(k: int, p: _Piece) -> int:
        return p.sections[-1] if p.sections else k

    def fits(i: int, j: int) -> bool:
        (ka, pa), (kb, pb) = flat[i], flat[j]
        sa, sb = grown[ka][0], grown[kb][0]
        return (sa.layer_id == sb.layer_id and abs(sa.width_mm - sb.width_mm) <= NEAR_QUANTUM_MM
                and grown[ka][2].window == grown[kb][2].window and sa.references == sb.references
                and _joinable(grown, last_section(ka, pa), kb) and abs(pa.end_mm - pb.start_mm) <= 1e-6)

    def tri(i: int) -> Tuple[float, float, float]:
        p = flat[i][1]
        z, d = values[i]                                                       # type: ignore[misc]
        return p.end_mm - p.start_mm, z, d
    cells: List[List[int]] = []
    for i, (k, p) in enumerate(flat):
        runner.check()
        alone = values[i] is None or blocked(k) or p.unmeasured is not None
        if cells and not alone:
            cur = cells[-1]
            j = cur[-1]
            if (values[j] is not None and not blocked(flat[j][0]) and flat[j][1].unmeasured is None
                    and fits(j, i)):
                trial = [tri(x) for x in cur + [i]]
                z_bar, d_bar = _cell_values(trial)
                tau = d_bar * math.fsum(n for n, _, _ in trial) * 1e-3
                if tau <= lim_tau and _eps_tau(trial, z_bar) / t_r_s <= beta:
                    cur.append(i)
                    continue
        cells.append([i])
    t_merge = time.perf_counter()

    # W: each section's window (spec A9 at every cut of its pieces: no path walk), decided for the whole
    # section as at the full level: copper near one of its ends grows all its cells. A cell whose pieces'
    # sections settle at different windows is split there; the grown cells' pieces are re-cut, re-profiled
    four: Dict[str, Optional[Tuple[float, float, float]]] = {}      # the 4h solves of the cells' pieces

    def ratio_4h(i: int) -> Optional[float]:
        """Piece ``i``'s 4h / 8h ratio of Z0 at its middle cut (None: one of the two is missing)."""
        key = flat[i][1].cut.key
        a, b = four.get(key), coarse.get(key)
        return None if a is None or b is None else a[0] / b[0]

    def walled(i: int) -> bool:
        return any(_near_wall(coarse.get(c.key)) for c in cuts_of(flat[i][1]))

    def reps_of(members: List[int]) -> List[int]:
        """The cell's representatives; a piece the walls block is always one, so that it is found not reliable
        and taken out of the cell (:func:`split_bad`)."""
        chosen = most_of(members)
        return chosen + [i for i in members if walled(i) and i not in chosen]

    def most_of(members: List[int]) -> List[int]:
        if len(members) <= CELL_REPS or any(values[i] is None for i in members):
            return list(members)
        srt = sorted(members, key=lambda i: (values[i][0], i))                 # type: ignore[index]
        out = list(dict.fromkeys([srt[0], srt[len(srt) // 2], srt[-1]]))
        ratio = {i: r for i in members for r in [ratio_4h(i)] if r is not None}
        if len(ratio) < len(members):            # before the 4h solves, or one failed: that piece is solved
            return list(dict.fromkeys(out + [i for i in members if flat[i][1].cut.key in four
                                             and i not in ratio]))
        own, by_r = [ratio[i] for i in out], sorted(members, key=lambda i: (ratio[i], i))
        if ratio[by_r[0]] < min(own) * (1.0 - REP_RATIO_PCT / 100.0):
            out.append(by_r[0])
        if ratio[by_r[-1]] > max(own) * (1.0 + REP_RATIO_PCT / 100.0):
            out.append(by_r[-1])
        return out
    probe_rounds = [0]

    def sections_of(i: int) -> Tuple[int, ...]:
        k, p = flat[i]
        return p.sections or (k,)

    units: List[Tuple[int, List[int]]] = []         # (cell, its consecutive pieces from one section)
    for c, members in enumerate(cells):
        for i in members:
            if units and units[-1][0] == c and flat[units[-1][1][-1]][0] == flat[i][0]:
                units[-1][1].append(i)
            else:
                units.append((c, [i]))

    def not_checked(st: dict, err) -> dict:
        """The state of pieces whose window could not be checked: at their starting window, blocked."""
        return {**st, "w": st["w0"], "reasons": [], "left": [], "beyond": {}, "capped": False,
                "failed": str(err)}

    def grow() -> Tuple[Dict[int, dict], Dict[int, dict]]:
        """Spec A9 for each section from its starting window: the final window state of each (none for a
        blocked section: it keeps its window), and of each unit one of whose own cuts or probes failed: that
        unit alone stays at its starting window, not checked."""
        done: Dict[int, dict] = {}
        lost: Dict[int, dict] = {}
        growing: Dict[int, dict] = {}
        cap_of: Dict[int, float] = {}
        mine: Dict[int, List[int]] = {}               # section -> the units with a piece in it
        samples: Dict[Tuple[int, int], list] = {}     # (section, unit) -> its cuts' (position, toward)
        for u, (_, members) in enumerate(units):
            for k in dict.fromkeys(k for i in members for k in sections_of(i)):
                mine.setdefault(k, []).append(u)
        for k, us in mine.items():
            s, w0, g, _ = grown[k]
            if blocked(k):
                continue
            rel = relevance.get(situation_key(s.cut))
            d_rel = None if rel is None else rel.d_rel_mm
            st = {"w": g.window, "w0": w0, "d_rel": d_rel, "probe": d_rel is None, "reasons": list(g.reasons),
                  "left": list(g.left), "beyond": dict(g.beyond_kb), "capped": g.capped, "probed": g.probed,
                  "failed": None}
            if k in settled:                                   # walked in A
                done[k] = st
                continue
            st["probed"] = st["probe"]
            growing[k] = st
            cap_of[k] = settings.max_window_factor * w0 * (1 + 1e-12)
            own = _Piece(s.start_mm, s.end_mm, s.uniform, s.cut_start, s.cut, s.cut_end).samples()
            for u in us:
                lo, hi = flat[units[u][1][0]][1].start_mm, flat[units[u][1][-1]][1].end_mm
                samples[k, u] = list(dict.fromkeys(
                    [x for i in units[u][1] if k in sections_of(i) for x in flat[i][1].samples()]
                    + [x for x in own if lo - 1e-9 <= x[0] <= hi + 1e-9]))

        def together(wanted: list) -> None:
            """The cuts evaluated in one batch (the cutter keeps them); one that fails is met again below."""
            try:
                cutter.cuts(wanted)
            except Cancelled:
                raise
            except (ValueError, RuntimeError):
                pass

        def lose(k: int, u: int, err) -> None:
            lost.setdefault(u, not_checked(growing[k], err))
        while growing:
            runner.check()
            live = [(k, u) for k in growing for u in mine[k] if u not in lost]
            together([(pos, growing[k]["w"], toward) for k, u in live for pos, toward in samples[k, u]])
            clipped: Dict[int, set] = {k: set() for k in growing}
            opened: Dict[Tuple[int, int], list] = {}      # the cuts whose reference reaches no side wall
            for k, u in live:
                w = growing[k]["w"]
                try:
                    taken = [(x, cutter.cut(x[0], w, x[1])) for x in samples[k, u]]
                    clipped[k].update(n for _, cut in taken for n in _near_clipped(cut, growing[k]["d_rel"]))
                except Cancelled:
                    raise
                except (ValueError, RuntimeError) as err:
                    lose(k, u, err)
                    continue
                opened[k, u] = [x for x, cut in taken if not _reaches_side_wall(cut)]
            live = [(k, u) for k, u in live if u not in lost and 2 * growing[k]["w"] <= cap_of[k]]
            mids = {(k, u): [0.5 * (flat[i][1].start_mm + flat[i][1].end_mm) for i in reps_of(units[u][1])]
                    if growing[k]["probe"] and not clipped[k] else [] for k, u in live}
            together([(pos, 2 * growing[k]["w"], toward) for k, u in live
                      for pos, toward in opened[k, u] + [(m, None) for m in mids[k, u]]])
            ref_beyond = {k: False for k in growing}
            probes: List[Tuple[int, int, Cut, Tuple[float, float]]] = []
            for k, u in live:
                w = growing[k]["w"]
                try:
                    if any(_reaches_side_wall(cutter.cut(pos, 2 * w, side)) for pos, side in opened[k, u]):
                        ref_beyond[k] = True
                    probes += [(k, u, cutter.cut(m, 2 * w), cutter.cut(m, w).window_mm) for m in mids[k, u]]
                except Cancelled:
                    raise
                except (ValueError, RuntimeError) as err:
                    lose(k, u, err)
            if probes:
                probe_rounds[0] += 1
                found = _probe_all([(b, win) for _, _, b, win in probes], settings, cache, counts, runner,
                                   f"accuracy target, coupling window probes, round {probe_rounds[0]}")
                for (k, u, _, _), (kb, err) in zip(probes, found):
                    if err is not None:
                        lose(k, u, err)
                        continue
                    beyond = growing[k]["beyond"]
                    for net, v in (kb or {}).items():
                        beyond[net] = max(beyond.get(net, 0.0), v)
            for k in list(growing):
                st, w = growing[k], growing[k]["w"]
                if all(u in lost for u in mine[k]):
                    done[k] = growing.pop(k)
                    continue
                cut_by = f"copper of {', '.join(sorted(clipped[k]))} cut by the {w:g} mm window's edge"
                if 2 * w > cap_of[k]:                 # the cap: what needs no doubled cut is evaluated
                    if clipped[k]:
                        st["left"] = [cut_by]
                    st["reasons"].append(f"capped at {w:g} mm ({settings.max_window_factor:g} × "
                                         f"{st['w0']:g} mm, the max_window_factor cap): coupling of copper "
                                         "beyond it not checked")
                    st["capped"], st["beyond"] = True, {}
                    done[k] = growing.pop(k)
                    continue
                now = [cut_by] if clipped[k] else []
                if ref_beyond[k]:
                    now.append(f"reference copper reaches a side wall of the {2 * w:g} mm window, none of "
                               f"the {w:g} mm one")
                strong = {n: v for n, v in st["beyond"].items() if v >= settings.kb_limit}
                if strong and not clipped[k]:
                    now.append("copper beyond the window couples into the line: "
                               + ", ".join(f"{n} Kb {v:.3g}" for n, v in sorted(strong.items()))
                               + f" ≥ {settings.kb_limit:g}")
                if not now:
                    done[k] = growing.pop(k)
                    continue
                st["reasons"] += [f"{r}: grown to {2 * w:g} mm" for r in now]
                st["w"], st["beyond"] = 2 * w, {}
        return done, lost

    def joined(states: List[Optional[dict]]) -> Optional[dict]:
        """One window state for runs that settled at the same window."""
        if states[0] is None:
            return None
        if len(states) == 1:
            return states[0]
        beyond: Dict[str, float] = {}
        for st in states:
            for net, v in st["beyond"].items():                                 # type: ignore[union-attr]
                beyond[net] = max(beyond.get(net, 0.0), v)
        return {"w": states[0]["w"], "w0": states[0]["w0"], "d_rel": states[0]["d_rel"],
                "probe": any(st["probe"] for st in states),                     # type: ignore[index]
                "reasons": list(dict.fromkeys(r for st in states for r in st["reasons"])),  # type: ignore
                "left": list(dict.fromkeys(r for st in states for r in st["left"])),        # type: ignore
                "beyond": beyond, "capped": any(st["capped"] for st in states),             # type: ignore
                "probed": all(st["probed"] for st in states),                               # type: ignore
                "failed": next((st["failed"] for st in states if st["failed"] is not None), None)}  # type: ignore

    section_st, unit_lost = grow()

    def unit_state(u: int) -> Optional[dict]:
        """A unit's window state: its section's (the widest, where a piece joins several sections)."""
        if u in unit_lost:
            return unit_lost[u]
        members = units[u][1]
        if flat[members[0]][0] not in section_st:
            return None
        states = [section_st[k] for k in dict.fromkeys(k for i in members for k in sections_of(i))
                  if k in section_st]
        w = max(st["w"] for st in states)
        return joined([st for st in states if st["w"] == w])
    cut_cells: List[List[int]] = []
    cst: List[Optional[dict]] = []                   # each cell's window state from here on
    parts: List[Tuple[int, List[int], List[Optional[dict]], tuple]] = []
    for u, (c, members) in enumerate(units):
        st = unit_state(u)
        key = (c,) if st is None else (c, st["w"], st["failed"] is None)
        if parts and parts[-1][3] == key:
            parts[-1][1].extend(members)
            parts[-1][2].append(st)
        else:
            parts.append((c, list(members), [st], key))
    for _, members, states, _ in parts:
        cut_cells.append(members)
        cst.append(joined(states))
    counts["cells_split_by_window"] = len(cut_cells) - len(cells)
    cells = cut_cells
    counts["cells_grown"] = sum(1 for st in cst if st is not None and st["w"] != st["w0"])
    grown_cells = [c for c, st in enumerate(cst)       # to re-cut: the walked sections' pieces are already
                   if st is not None and st["w"] != grown[flat[cells[c][0]][0]][2].window]
    for c in grown_cells:
        w = cst[c]["w"]                                                          # type: ignore[index]
        try:
            cut = [(flat[i][0], _recut(flat[i][1], cutter, w)) for i in cells[c]]
        except Cancelled:
            raise
        except (ValueError, RuntimeError) as err:          # this cell only: its cuts stay as they are
            cst[c] = {**not_checked(cst[c], err),                                # type: ignore[arg-type]
                      "w": grown[flat[cells[c][0]][0]][2].window}
            continue
        for i, piece in zip(cells[c], cut):
            flat[i] = piece
    if grown_cells:
        profile([flat[i][1] for c in grown_cells for i in cells[c]],
                "accuracy target, 8h profile, grown cells")
        for c in grown_cells:
            for i in cells[c]:
                values[i] = _profile_value(flat[i][1], coarse)
                p = flat[i][1]
                if p.uniform:
                    continue
                if values[i] is None:
                    p.unmeasured = "its middle cut's 8h solve failed at the grown window"
                    continue
                mid = coarse.get(p.cut.key)
                ends = coarse.get(p.cut_start.key), coarse.get(p.cut_end.key)
                if ends[0] is not None and ends[1] is not None:
                    p.variation_pct = 100.0 * max(abs(e[j] / mid[j] - 1.0)             # type: ignore[index]
                                                  for e in ends for j in (0, 1))
                else:
                    p.unmeasured = "an end cut's 8h solve failed at the grown window"
        # a piece without a profile or a measured variation at its grown window is a cell of its own, as in C
        cut_cells, n_cst = [], []
        for c, members in enumerate(cells):
            out = _runs(members, lambda i: values[i] is None or flat[i][1].unmeasured is not None)
            cut_cells += out
            n_cst += [cst[c]] * len(out)
        counts["cells_split_unprofiled"] = len(cut_cells) - len(cells)
        cells, cst = cut_cells, n_cst
    t_grow = time.perf_counter()
    def solve_4h(pieces: List[int], stage: str) -> None:
        todo = [flat[i][1].cut for i in pieces if flat[i][1].cut.key not in four]
        if todo:
            four.update(coarse_lines(todo, settings, cache, runner, counts, notes, stage, SITUATION_LEVEL))
    solve_4h([i for m in cells if len(m) > CELL_REPS and all(values[i] is not None for i in m) for i in m],
             "accuracy target, 4h solves of long cells")
    reps = [reps_of(m) for m in cells]

    def situation(c: int) -> tuple:
        k = flat[cells[c][0]][0]
        s = grown[k][0]
        w = cst[c]["w"] if cst[c] is not None else grown[k][2].window
        return s.layer_id, round(s.width_mm / NEAR_QUANTUM_MM), w, s.references

    def by_situation(c: int) -> bool:
        """A short cell that may take its situation's calibration instead of solving its pieces: every piece
        profiled and measured, nothing blocking, and no copper cut by its window's edge (nothing held at
        0 V, whose coupling only a solve at its own cut could judge), nor a tight arc's edge near the line."""
        members = cells[c]
        return (len(members) <= CELL_REPS and all(values[i] is not None for i in members)
                and not any(blocked(flat[i][0]) or flat[i][1].unmeasured or walled(i) for i in members)
                and (cst[c] is None or cst[c]["failed"] is None)
                and not any(x.role in (ROLE_NEIGHBOUR, ROLE_FLOATING)
                            for i in members for x in flat[i][1].cut.clipped()))

    # R: the representatives on the quick level (the pool, the cache's "quick" entries); short cells that
    # may be calibrated by their situation wait
    batch = _Batch(reps_settings, cache, runner)
    pending = {c for c in range(len(cells)) if by_situation(c)}
    by_sit: Dict[int, tuple] = {}
    batch.run([flat[i][1].cut for c in range(len(cells)) if c not in pending for i in reps[c]],
              "accuracy target, representative cuts")

    def bad(i: int) -> bool:
        e = batch.get(flat[i][1].cut)
        return e is None or not e.estimate_reliable
    split_rounds = [0]

    def split_bad() -> None:
        """S: each solved cell split around each representative without a reliable estimate (or whose solve
        failed): that piece alone stays not judged, the rest of the cell takes representatives of its own
        (owner decision 2026-12-16), until nothing changes. Waiting cells are left as they are."""
        nonlocal cells, reps, cst, pending, by_sit
        while True:
            runner.check()
            n_cells, n_reps, n_cst, n_pending, n_sit, todo = [], [], [], set(), {}, []
            for c, members in enumerate(cells):
                if c in pending or len(members) <= 1 or not any(bad(i) for i in reps[c]):
                    if c in pending:
                        n_pending.add(len(n_cells))
                    if c in by_sit:
                        n_sit[len(n_cells)] = by_sit[c]
                    n_cells.append(members)
                    n_reps.append(reps[c])
                    n_cst.append(cst[c])
                    continue
                for r in _runs(members, lambda i, own=set(reps[c]): i in own and bad(i)):
                    n_cells.append(r)
                    n_reps.append(reps_of(r))
                    n_cst.append(cst[c])
                    todo += [flat[i][1].cut for i in n_reps[-1]]
            if len(n_cells) == len(cells):
                return
            split_rounds[0] += 1
            counts["cells_split"] = counts.get("cells_split", 0) + len(n_cells) - len(cells)
            cells, reps, cst, pending, by_sit = n_cells, n_reps, n_cst, n_pending, n_sit
            batch.run(todo, f"accuracy target, representative cuts after splitting, round {split_rounds[0]}")
    split_bad()

    # T: the situations' calibration (layer, width, window, references): the quick / 8h ratios of every
    # reliable representative solved in it
    pool: Dict[tuple, List[Tuple[float, float, float, int]]] = {}
    for c, members in enumerate(cells):
        if c in pending or any(blocked(flat[i][0]) for i in members):
            continue
        for i in reps[c]:
            e, mid = batch.get(flat[i][1].cut), coarse.get(flat[i][1].cut.key)
            if e is None or mid is None or not e.estimate_reliable or e.z_line_ohm is None:
                continue
            pool.setdefault(situation(c), []).append((e.z_line_ohm / mid[0], e.delay_s_per_m / mid[1],
                                                      float(e.estimate_pct), i))

    def mid_8h(i: int) -> float:
        return coarse[flat[i][1].cut.key][0]                                   # type: ignore[index]

    def within(x: float, those: Sequence[float]) -> bool:
        return min(those) * (1.0 - 1e-9) <= x <= max(those) * (1.0 + 1e-9)

    alone: List[int] = []                    # the cells solved piece by piece after all
    like = []                                # those of a Z0 within their situation's (SITUATION_LEVEL)
    for c in sorted(pending):
        rows = pool.get(situation(c), [])    # too few in its situation, or none like it: solved
        near = len(rows) >= CELL_REPS and all(within(mid_8h(i), [mid_8h(r[3]) for r in rows])
                                              for i in cells[c])
        (like if near else alone).append(c)
    counts["cells_unlike_situation"] = sum(len(pool.get(situation(c), [])) >= CELL_REPS for c in alone)
    solve_4h([i for c in like for i in cells[c]], "accuracy target, 4h solves of short cells")
    for c in like:
        rows = pool[situation(c)]
        known = [batch.get(flat[r[3]][1].cut).z_4h_ohm / mid_8h(r[3]) for r in rows       # type: ignore
                 if batch.get(flat[r[3]][1].cut).z_4h_ohm is not None]                    # type: ignore
        own = [ratio_4h(i) for i in cells[c]]
        if len(known) < CELL_REPS or any(x is None or not within(x, known) for x in own):
            counts["cells_unlike_situation"] += 1
            alone.append(c)
            continue
        rz, rd = [r[0] for r in rows], [r[1] for r in rows]
        kz, kd = math.fsum(rz) / len(rz), math.fsum(rd) / len(rd)
        spread = 100.0 * max((max(rz) - min(rz)) / kz, (max(rd) - min(rd)) / kd)
        mid_z = _cell_values([tri(i) for i in cells[c]])[0]
        template = min(rows, key=lambda r: abs(values[r[3]][0] - mid_z))[3]          # type: ignore[index]
        by_sit[c] = (kz, kd, spread, max(r[2] for r in rows), template, len(rows))
    if alone:
        batch.run([flat[i][1].cut for c in sorted(alone) for i in reps[c]],
                  "accuracy target, representative cuts of short cells")
        pending = set(by_sit)                # the short cells solved piece by piece are split like the rest
        split_bad()
    counts["cells_by_situation"] = len(by_sit)

    # tight arcs whose cuts hide the plane: a straight track's cuts, profiled and solved like the rest
    _straighten([p for _, p in flat], batch, cutter)
    straight = [i for i, (_, p) in enumerate(flat) if p.as_straight]
    if straight:
        profile([flat[i][1] for i in straight], "accuracy target, 8h profile, tight arcs taken as straight")
        batch.run([flat[i][1].cut for i in straight], "accuracy target, tight arcs taken as straight")
        for i in straight:
            values[i] = _profile_value(flat[i][1], coarse)

    # every cell's waveform term on the profile (a blocked cell's too: the bound covers them all): its
    # averaging term ε·τ/t_r, plus each piece's own (variation / 2)·τ_i/t_r, the same bound inside a piece
    # taken as one value (its variation measured on the 8h profile; a piece whose variation is unknown is not
    # judged and adds nothing)
    terms: List[float] = []
    piece_terms: List[float] = []
    for members in cells:
        trio = [tri(i) for i in members if values[i] is not None]
        own = math.fsum(0.5e-2 * (flat[i][1].variation_pct or 0.0) * tri(i)[0] * tri(i)[2] * 1e-3
                        for i in members if values[i] is not None) / t_r_s
        terms.append((_eps_tau(trio, _cell_values(trio)[0]) / t_r_s if len(trio) > 1 else 0.0) + own)
        piece_terms.append(own)

    # D: one segment per cell
    segments: List[LineSegment] = []
    for c, members in enumerate(cells):
        k0 = flat[members[0]][0]
        s, w0, g, blocking = grown[k0]
        st = cst[c]
        w = st["w"] if st is not None else g.window
        block = list(blocking)
        failed = g.failed if st is None else st["failed"]
        if failed is not None:
            block.append("coupling window not checked")
            issue = ExtractIssue(WINDOW_FAILED, f"section {s.index}: the coupling window could not be "
                                 f"checked ({failed}); extracted at {w:g} mm, spec A9 not confirmed",
                                 section=s.index)
            if issue not in issues:                   # once for a section cut into several cells
                issues.append(issue)
        for r in ([] if st is None else st["left"]):
            issue = ExtractIssue(WINDOW_CAP, f"section {s.index} at the maximum window {w:g} mm "
                                 f"({settings.max_window_factor:g} × {w0:g} mm): {r}", section=s.index)
            if issue not in issues:
                issues.append(issue)
        pieces = [flat[i][1] for i in members]
        n = len(segments)
        start, end = pieces[0].start_mm, pieces[-1].end_mm
        where = f"segment {n} ({start:.6g}..{end:.6g} mm)"
        sit = by_sit.get(c)
        rep_ix = [] if sit is not None else reps[c]
        exts = {i: (_not_judged if flat[i][1].as_straight else lambda e: e)(batch.get(flat[i][1].cut))
                for i in rep_ix}
        for i, e in exts.items():
            if e is None:
                msg = batch.failed.get(flat[i][1].cut.key, "not extracted")
                issues.append(ExtractIssue(NOT_EXTRACTED, f"{where}: {msg}", segment=n, section=s.index))
                block.append(f"not extracted: {msg}")
            elif e.no_reference:
                block.append("no reference")
                issues.append(ExtractIssue(NO_REFERENCE, f"{where}: the line has no reference in its cut: "
                                           "no Z", segment=n, section=s.index))
            else:
                if flat[i][1].as_straight:
                    block.append(AS_STRAIGHT)
                elif e.near_wall:
                    block.append(NEAR_ARC_CENTRE)
                elif not e.estimate_reliable:        # owner ruling 2026-12-17: whatever its length
                    block.append(NO_RELIABLE_REP)
                block += [f"{h} held at 0 V couples Kb {kb:.3g} ≥ {settings.kb_limit:g}" for h, kb in e.kb
                          if h in e.held and kb >= settings.kb_limit]
        if any(grown[flat[i][0]][0].no_reference for i in members) and "no reference" not in block:
            block.append("no confirmed reference (no copper of a net confirmed as a reference on its layer "
                         "in the section's cut, Task 1.4)")
        unmeasured = next((p.unmeasured for p in pieces if p.unmeasured), None)
        if unmeasured:
            block.append(f"variation along it not measured: {unmeasured}")
            issues.append(ExtractIssue(VARIATION_UNMEASURED, f"section {s.index}, {where}: the line's "
                                       f"variation along it is not measured ({unmeasured}): unknown, not 0, "
                                       "so no reliable estimate (not within the target)", segment=n,
                                       section=s.index))
        good = [i for i in rep_ix if exts[i] is not None and exts[i].z_line_ohm is not None]  # type: ignore
        lengths = [p.end_mm - p.start_mm for p in pieces]
        length = math.fsum(lengths)
        ext = None
        info = None
        if sit is not None:                  # calibrated by its situation (owner decision 2026-12-16, (a))
            kz, kd, spread, rep_pct, tmpl, n_pool = sit
            prof = [values[i] for i in members]
            trio = [(n_mm, v[0], v[1]) for n_mm, v in zip(lengths, prof)]           # type: ignore[index]
            z_prof, d_prof = _cell_values(trio)
            z, d = z_prof * kz, d_prof * kd
            var = (None if unmeasured else
                   math.fsum((p.variation_pct or 0.0) * n_mm for p, n_mm in zip(pieces, lengths)) / length)
            noise = COARSE_8H_NOISE_PCT
            e_cell = rep_pct + spread + noise + (var or 0.0) + d_rel_pct
            reliable = var is not None
            term = terms[c]
            ext_prof = [(v[0], p.start_mm, p.end_mm) for v, p in zip(prof, pieces)]   # type: ignore[index]
            lo, hi = min(ext_prof), max(ext_prof)
            info = CellInfo(
                t_r_s=t_r_s, fraction=frac, beta_pct=100.0 * beta, pieces=len(members),
                tau_over_t_r=d * length * 1e-3 / t_r_s,
                eps_pct=(100.0 * (term - piece_terms[c]) * t_r_s / (d * length * 1e-3) if d > 0 and length > 0
                         else 0.0),
                waveform_term_pct_of_swing=100.0 * term, piece_term_pct_of_swing=100.0 * piece_terms[c],
                z_profile_ohm=z_prof, delay_profile_s_per_m=d_prof,
                ratio_z=kz, ratio_delay=kd, rep_pct=rep_pct, calibration_pct=spread, noise_pct=noise,
                variation_pct=var, relevance_pct=d_rel_pct, reps=(),
                extremes=((lo, hi) if lo != hi else (lo,)) if len(ext_prof) > 1 else (),
                calibration=f"its situation's ({n_pool} representatives on this layer, width, window and "
                            "references); its cut, Kb and loss estimate are another place's: the "
                            f"representative at {flat[tmpl][1].start_mm:.6g}..{flat[tmpl][1].end_mm:.6g} mm, "
                            "nearest in Z (nothing solved at its own cuts, so a neighbour inside its own "
                            "window is not in its Kb)")
            base_e = batch.get(flat[tmpl][1].cut)
            ext = replace(base_e, z_line_ohm=z, delay_s_per_m=d, eps_eff_line=(d * 299792458.0) ** 2,  # type: ignore
                          estimate_pct=e_cell, estimate_reliable=reliable, target_error_pct=target,
                          within_target=bool(reliable and e_cell <= target), kb=(), held=(),
                          discretisation_error_pct=e_cell)
        elif good and len(good) == len(rep_ix):
            med = sorted(good, key=lambda i: (exts[i].z_line_ohm, i))[len(good) // 2]   # type: ignore
            prof = [values[i] for i in members]
            small = set(members) <= set(rep_ix)       # every piece its own representative
            term = terms[c]
            if small:                        # every piece its own representative: each calibrated alone
                cal = []
                for i, n_mm in zip(members, lengths):
                    e = exts[i]
                    v, mid = values[i], coarse.get(flat[i][1].cut.key)
                    if v is None or mid is None:
                        cal.append((n_mm, e.z_line_ohm, e.delay_s_per_m))           # type: ignore[union-attr]
                    else:
                        cal.append((n_mm, v[0] * e.z_line_ohm / mid[0],             # type: ignore[union-attr]
                                    v[1] * e.delay_s_per_m / mid[1]))               # type: ignore[union-attr]
                z, d = _cell_values(cal)
                kz = kd = None
                spread, noise = 0.0, 0.0
                z_prof = d_prof = None
            else:
                trio = [(n_mm, v[0], v[1]) for n_mm, v in zip(lengths, prof)]       # type: ignore[index]
                z_prof, d_prof = _cell_values(trio)
                rz = [exts[i].z_line_ohm / coarse[flat[i][1].cut.key][0] for i in rep_ix]       # type: ignore
                rd = [exts[i].delay_s_per_m / coarse[flat[i][1].cut.key][1] for i in rep_ix]    # type: ignore
                kz, kd = math.fsum(rz) / len(rz), math.fsum(rd) / len(rd)
                z, d = z_prof * kz, d_prof * kd
                spread = 100.0 * max((max(rz) - min(rz)) / kz, (max(rd) - min(rd)) / kd)
                noise = COARSE_8H_NOISE_PCT
            var = (None if unmeasured else
                   math.fsum((p.variation_pct or 0.0) * n_mm for p, n_mm in zip(pieces, lengths)) / length)
            rep_pct = max(exts[i].estimate_pct for i in rep_ix)                    # type: ignore[union-attr]
            reliable = all(exts[i].estimate_reliable for i in rep_ix) and var is not None  # type: ignore
            e_cell = rep_pct + spread + noise + (var or 0.0) + d_rel_pct
            ext_prof = [(v[0], p.start_mm, p.end_mm) for v, p in zip(prof, pieces) if v is not None]
            extremes = ()
            if len(ext_prof) > 1:
                lo, hi = min(ext_prof), max(ext_prof)
                extremes = (lo, hi) if lo != hi else (lo,)
            info = CellInfo(
                t_r_s=t_r_s, fraction=frac, beta_pct=100.0 * beta, pieces=len(members),
                tau_over_t_r=d * length * 1e-3 / t_r_s,
                eps_pct=(100.0 * (term - piece_terms[c]) * t_r_s / (d * length * 1e-3) if d > 0 and length > 0
                         else 0.0),
                waveform_term_pct_of_swing=100.0 * term, piece_term_pct_of_swing=100.0 * piece_terms[c],
                z_profile_ohm=z_prof, delay_profile_s_per_m=d_prof,
                ratio_z=kz, ratio_delay=kd, rep_pct=rep_pct, calibration_pct=spread, noise_pct=noise,
                variation_pct=var, relevance_pct=d_rel_pct,
                reps=tuple((flat[i][1].start_mm, flat[i][1].end_mm) for i in rep_ix), extremes=extremes,
                calibration=("each piece by its own quick solve" if small else
                             "the quick solves of its lowest, median and highest pieces (by Z0, "
                             "and by 4h / 8h ratio where these are others)"))
            base_e = exts[med]
            kbs: Dict[str, float] = {}
            for i in rep_ix:
                for name, v in exts[i].kb:                                         # type: ignore[union-attr]
                    kbs[name] = max(kbs.get(name, 0.0), v)
            ext = replace(base_e, z_line_ohm=z, delay_s_per_m=d, eps_eff_line=(d * 299792458.0) ** 2,  # type: ignore
                          estimate_pct=e_cell, estimate_reliable=reliable, target_error_pct=target,
                          within_target=bool(reliable and e_cell <= target),
                          kb=tuple(sorted(kbs.items())), discretisation_error_pct=e_cell)
        elif good:
            ext = None
        if ext is None and len(rep_ix) == 1 and exts[rep_ix[0]] is not None:
            ext = exts[rep_ix[0]]                    # no reference or not profiled: the piece as it is
        beyond = {} if st is None else st["beyond"]
        nxt = max(beyond.items(), key=lambda kv: kv[1]) if beyond else (None, None)
        capped = bool(st and st["capped"])
        probed = bool(st and st["probed"] and not st["capped"] and st["failed"] is None)
        sections = tuple(dict.fromkeys(kk for i in members for kk in (flat[i][1].sections or (flat[i][0],))))
        segments.append(LineSegment(
            index=n, section=s.index, start_mm=start, end_mm=end, layer=s.layer, layer_id=s.layer_id,
            width_mm=s.width_mm, uniform=len(pieces) == 1 and pieces[0].uniform,
            depth=max(p.depth for p in pieces), window_mm=w, default_window_mm=w0,
            window_reasons=tuple(() if st is None else st["reasons"]),
            cut_keys=(pieces[0].cut_start.key,
                      flat[(rep_ix or members)[len(rep_ix or members) // 2]][1].cut.key,
                      pieces[-1].cut_end.key),
            extraction=ext, variation_pct=None, next_neighbour=nxt[0], next_kb=nxt[1],
            blocking=tuple(dict.fromkeys(block)), variation_unmeasured=unmeasured,
            cut=None if ext is None else (flat[sit[4]][1].cut if sit is not None else next(
                (flat[i][1].cut for i in rep_ix if exts[i] is not None and exts[i].cut_key == ext.cut_key),
                flat[rep_ix[0]][1].cut)),
            window_capped=capped, members=sum(p.members for p in pieces),
            spans_sections=tuple(grown[kk][0].index for kk in sections) if len(sections) > 1 else (),
            beyond_probed=probed, cell=info,
            loss_cuts=tuple(flat[i][1].cut for i in (rep_ix or members))))
    t_end = time.perf_counter()
    top = sorted(terms, reverse=True)[:2]
    bound = 2.0 * 100.0 * math.fsum(top)
    after = cache.stats
    counts.update({key: after[key] - before.get(key, 0) for key in after})
    counts["solves"] = batch.solves
    counts["cut_hits"] = batch.hits
    counts["distinct_cuts"] = len(batch.done) + len(batch.failed)
    counts["cells"] = len(cells)
    counts["cell_pieces"] = len(flat)
    counts["window_capped_sections"] = sum(1 for st in section_st.values() if st["capped"])
    counts["sections_not_probed"] = sum(1 for st in section_st.values()
                                        if not st["probed"] and not st["capped"])
    extracted = batch.used(p for _, p in flat)
    warnings = list(dict.fromkeys(list(base.warnings) + [w for e in extracted.values() for w in e.warnings]
                                  + notes))
    assumptions = list(dict.fromkeys(list(base.assumptions) + list(ASSUMPTIONS)
                                     + [a for e in extracted.values() for a in e.assumptions]))
    assumptions.append(
        f"{TARGET_TEXT}: target {target:g} %, t_r = {t_r_s * 1e12:.6g} ps (0-100 %), cells of at most "
        f"{frac:g} t_r, β = {100.0 * beta:.3g} % of the swing ({CELL_BETA_SHARE:g} × the "
        f"{pct:g} % budget); the profile on the 8h mesh (noise {COARSE_8H_NOISE_PCT:g} %), non-uniform "
        f"pieces split while they vary by more than {TARGET_VARIATION_LIMIT_PCT:g} % (up to {depth} "
        f"halvings, pieces of {settings.min_segment_mm:g} mm); d_rel at {d_rel_pct:g} %; each cell's window "
        "decided per section, at the cuts of all its pieces (spec A9's reasons, as at the full level; the "
        "quick level's path walk where copper beyond the starting window may change the line's Z; a cell "
        f"split where its sections settle at different windows), up to {settings.max_window_factor:g} × its "
        "default; no far hold; a Z0 limit "
        "judges each cell's average ± its stated error, its pieces' extremes are shown, not judged; the "
        "waveform term 2·B (B: the two largest cell terms, each its ε·τ/t_r plus its pieces' own "
        "(variation/2)·τ_i/t_r) counts one passage of one edge, not what the source, the loads and the "
        "branches send back: si solve computes that on the built channel and states the larger of the two")
    timing = {"sections_s": t_sections - t0, "d_rel_s": t_rel - t_sections, "window_s": t_grow - t_merge,
              "merge_s": t_merge - t_rel, "extract_s": t_end - t_grow, "total_s": t_end - t0}
    tgt = {"target_pct": target, "t_r_s": t_r_s, "fraction": frac, "beta_pct_of_swing": 100.0 * beta,
           "cells": len(cells), "pieces": len(flat), "waveform_bound_pct_of_swing": bound,
           "cell_terms_pct_of_swing": [100.0 * t for t in terms], "fallback": None,
           # the profile itself (engine data, not for documents): (cell, start_mm, end_mm, Z, delay per metre)
           # and each of its pieces' variation (%, None: not measured)
           "profile": tuple((c, flat[i][1].start_mm, flat[i][1].end_mm, values[i][0], values[i][1])
                            for c, members in enumerate(cells) for i in members if values[i] is not None),
           "profile_variation_pct": tuple(flat[i][1].variation_pct for members in cells for i in members
                                          if values[i] is not None)}
    issues += _far_plane_issue(cutter, segments, settings)
    return ChannelExtraction(
        net=base.net, sections=base, segments=tuple(segments), regions=base.regions, cuts=dict(extracted),
        issues=tuple(issues), assumptions=tuple(assumptions), warnings=tuple(warnings), timing_s=timing,
        counts=counts, settings=settings, relevance=tuple(relevance.values()), target=tgt)
