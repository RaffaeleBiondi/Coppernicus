"""The channel circuit builder: a confirmed SI channel as a circuit of the native engine (SI Task 2.1).

Two steps. :func:`channel_inputs` walks the channel's copper and extracts it (board level, slow, cached):
per net, from the driver's pad (or a series part's pin), the main path to the first receiver
(``NetGraph.path``), then every arm Task 1.6b finds at a T node, a pad or a via, each arm extracted as
its own path from the node it leaves (Tasks 1.4 / 1.5 / 1.6b on that path), recursively; each series
part leads into the next net; given the driver's edge (``t_r_s``) the extraction flags the electrically
short pieces (ruling 5). :func:`build_channel` turns those inputs into a :class:`Circuit` (circuit level,
fast, pure): without an edge every section is a line; with the edge t_r the short-section rule and the
merge budget below decide from t_r and the waveform target alone. It chooses no step: h0 has one owner,
Task 2.2's ``start_step``, which applies rule B to the built circuit. The driver and receivers arrive as
Subcircuit factories (IBIS, Task 0.4b; simple models, Task 2.4), so the builder is model-agnostic.

Physics and method (spec A2, D5 revised)
    Lines. Each line segment (Task 1.5: one set of constants) is a lossless, dispersionless line of
    its extracted impedance Z = √(L00/C00) and delay τ = √(L00·C00) × length, referenced to the
    ideal 0 V (``TLine``, Branin's method of characteristics), with its DC resistance
    R_dc = ρ(T)/A × length (A the signal conductor's area in the segment's cut as extracted, the
    etched shape of Task 1.5; ρ(T) the stackup's copper resistivity at the copper temperature) as N
    lumped series resistors R_dc/N, one before each of N equal line pieces of delay τ/N, with
        N = max(1, ⌈x/ε⌉, ⌈x²/(2ε)⌉),  x = R_dc/(2Z),  ε = waveform_error_pct_of_swing/100.
    Derivation: a series R_k between two Z lines (or between a Z line and a matched lumped end)
    transmits 2Z/(2Z + R_k) = 1/(1 + R_k/(2Z)) of an incident wave and reflects R_k/(2Z + R_k) ≈ x/N;
    N of them transmit (1 + x/N)^−N, whose logarithm is −x + x²/(2N) − x³/(3N²) + …, so the front
    differs from the distributed line's e^−x (the RLC line's wave front decays as e^{−Rℓ/(2Z)}) by
    about x²/(2N) relative, and each reflection is about x/N; both are kept ≤ ε. G = 0 (D5 revised:
    a constant G is a DC shunt that does not exist); internal inductance, the return path's resistance
    and frequency-dependent losses are neglected (A2; Task 2.8 estimates what that leaves out).
    Order of operations (ruling 1, shared with Task 2.2, G0 rule B): this builder decides from t_r (the
    0-100 % ramp time) and ε alone, never from a step, so nothing here is circular; Task 2.2's
    ``start_step`` then takes h0 = min(t_r/20, shortest line delay) × timestep_factor on the built
    circuit (``shortest_line_delay_s``; lumped parasitics, however small their time constants, do not
    set it) and halves from there on the same circuit. The builder reports the shortest line and its
    name (ruling 2) but not tau_min, the circuit's smallest time constant: ``start_step`` computes it
    (its linearized matrices, nonlinear tables at their steepest slope), and under rule B it sets
    nothing. Given t_r, a line of delay τ ≥ t_r/20 is cut into at most ⌊20τ/t_r⌋ R_dc pieces and a
    shorter one into one (a warning when the criterion above asks for more), so the subsections never
    set the start step below t_r/20 or the line's own delay.
    Centre line (ruling 0). Task 1.4's regions (track over a pad's, via's or branch's copper) cut the
    path's track length out of the line sections; the track over a region is given back to the line
    segments beside it, split at the region's node (a region holding several nodes is one circuit node:
    the track between its first and last node goes half to each side): its delay at that segment's own
    L' and C' (its delay per metre; same impedance, so no merge bound), no R_dc (over the pad's or
    junction's copper, wider than the track: DC stays the track between region edges). Its capacitance
    is counted once: C' × that length comes off the C of the pad whose node it is next to (floored at
    0; next to a T node there is no lumped C to take it from, and the three lines meeting at a T overlap
    over the junction, as the nominal centre-to-centre model does). A via region follows the same rule
    (Step C fix wave, queued item): the track over the via's pad on each side keeps its delay, at its
    adjacent segment's delay per metre, and its C' × length comes off that side's end C of the via's π
    (C/2 each; the side by the track's layer: the entry layer's to the entry end, the exit layer's to
    the exit end, any other layer's to the nearer end in the stackup), floored at 0; the barrel stays
    in the π (its L untouched). A via with no π (no model, or passed on one layer: its stub only) keeps
    the delay and has no C to take the track's from, as at a T (said). Where no segment touches the
    region on that side (two regions abut), the run of region track between their nodes is a line of its
    own at the nearest segment's Z and delay per metre (then judged as any line with no neighbour).
    Short sections (delay τ_s < t_r/20, the t_r term of rule B, so a longer line never sets the start
    step below it; ruling Q13 (a)), shortest first, τ_s with its region track: MERGED into a
    neighbouring line segment of its path that meets it end to end (no region between them, so a merge
    never moves a lumped model along the line; its delay and R_dc added to the neighbour's, its
    impedance step neglected) when |Γ| × 2τ_s/t_r ≤ ε/2, Γ = (Z_s − Z_n)/(Z_s + Z_n), into the
    neighbour of the smaller bound (the peak first-order reflection of a 0-100 % ramp of time t_r from a
    uniform piece of delay τ_s, valid for 2τ_s < t_r, true since τ_s < t_r/20; half the error budget
    is left to the timestep). A short section that already holds merged pieces is judged with all of
    them, each against the new neighbour's Z (their first-order reflections add). Every piece Task 1.5
    flagged electrically short (2τ/t_r ≤ ε/2, so |Γ| ≤ 1 bounds it within ε/2) passes this test.
    Otherwise it stays a line: such a section has τ_s > ε t_r/(4|Γ|) ≥ ε t_r/4, so as the circuit's
    shortest line it never sets rule B's start step below ε t_r/4 (× timestep_factor). A short section
    with no line segment touching it (Coppernicus's extension, declared): the only line of an open stub
    is a lumped C = τ_s/Z_s at its root (the via-stub rule below); otherwise it is DROPPED (its two ends
    joined through its R_dc as a lumped resistor, its delay and impedance neglected) when
    (2|Γ| + 1)τ_s/t_r ≤ 3τ_s/t_r ≤ ε/2 with |Γ| ≤ 1 (the reflection bound plus the lost delay τ_s/t_r),
    i.e. τ_s ≤ ε t_r/6, else kept (the start step ≥ ε t_r/6). Why not a lumped π: a C/2-L-C/2 π of
    delay τ_s between Z ends has both natural modes at 1/|λ| = τ_s/2, so honouring them would force
    h ≤ τ_s/4 (worse than keeping the line, h = τ_s), and leaving them out of the start step risks the
    trapezoidal alternation measured in M0.
    Merge budget (ruling 3): first-order reflections of pieces close together arrive together, so the
    merge bounds (each merged piece's |Γ| 2τ/t_r against the line it ends up in; a dropped line's
    3τ/t_r, which covers the pieces in it) inside any window of t_r, in delay from the driver along the
    tree (arms from the delay at their T, the next net from its series part's pin), must add up to
    ≤ ε/2. While a window passes it, the largest contributor there is kept as a line and the rule rerun
    from scratch (an electrically short piece is never the one kept: its impedance is one cut's
    estimate). Lines kept this way are not under the ε t_r/4 floor: they are the price of the budget,
    reported (``kept_by_budget``) and seen by the start step.
    Discontinuities (Task 1.6b's models at its regions): a pad is a C to 0 V (less the track's C' above);
    a via its π C/2-L-C/2 between the region's entry and exit nodes (each C less the track's C' on its
    side, above); a via stub an open line, or a lumped C = τ/Z when its delay is below t_r/20 (with the
    knee frequency of a 0-100 % ramp t_r, f_k = 0.35/t_10_90 = 0.35/(0.8 t_r), θ = 2π f_k τ =
    2π·0.35·τ/(0.8 t_r) < 2π·0.35/(0.8·20) ≈ 0.137 rad, inside Task 1.6a's MAX_ELECTRICAL_LENGTH_RAD =
    π/5); a slot a series L at the gap; a T node a node (no junction C).
    Plane splits, notches, reference changes and copper with no junction have no model in
    0.6: warnings, the references joined as one ideal 0 V (spec 1.3 item 5).
    Parts. Confirmed series R and L in line between their pads (0 Ω: the pads joined); a series C (a
    DC block) is refused in 0.6 (Q12: the transient's DC point would have a floating node). A shunt R,
    L or C to a confirmed reference net goes to 0 V, to any other net to an ideal rail at its
    ``rail_v`` (Task P, ``SiChannel.shunt_rail_v``), else the build is blocked. Unconfirmed values,
    references, driver or receivers block the build (D7), named.
    Tree. Rings (an arm that comes back to the path or to itself) are refused (not single-line SI in
    0.6), and so is a branch that leaves a via's barrel past the layers the path traverses (Task 1.6b
    leaves that stub without a model). Paths are edge-disjoint by construction; the builder checks
    that every track piece of each channel net is in exactly one path (redundant copper aside), so
    no copper is counted twice or left out, and that no two lines join the same pair of nodes.
    Probes: the driver's pad; every receiver at its die node (IBIS thresholds apply at the die), its
    ball (pad) node recorded too; every observe pin's pad.

Sources: spec A2 (lines in the time domain, discontinuities), A3, D5 revised, D7; plan Task 2.1,
ruling Q13 (a) and the fix-round rulings 0-5 (centre line, h0's owner, tau_min, merge budget, floors,
t_r to the extraction); Task 1.6a for the models' validity; the series-R transmission is the lattice
algebra of ``tests/si_refs/lattice.py`` (Paul, Analysis of MTL, 2nd ed., ch. 4; not re-read, no
equation number claimed).
"""

from __future__ import annotations

import math
import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from coppernicus.engine.board import Board
from coppernicus.engine.si.channel import (
    BEAD_VALUE,
    CAPACITOR,
    ERROR,
    FERRITE_BEAD,
    INDUCTOR,
    PARALLEL_PATH,
    RESISTOR,
    UNPARSEABLE_VALUE,
    ChannelProposal,
    Part,
    across_note,
    propose_channel,
)
from coppernicus.engine.si.circuit import (
    GROUND,
    Capacitor,
    Circuit,
    CircuitError,
    Dc,
    Inductor,
    Resistor,
    Subcircuit,
    TLine,
    VoltageSource,
    assemble,
)
from coppernicus.engine.si.discontinuities import (
    KIND_BRANCH,
    KIND_COPPER,
    KIND_NOTCH,
    KIND_PAD,
    KIND_PLANE_SPLIT,
    KIND_REFERENCE_CHANGE,
    KIND_SLOT,
    KIND_VIA,
    KIND_VIA_STUB,
    BranchArm,
    ChannelDiscontinuities,
    Discontinuity,
    PadCapacitance,
    SlotInductance,
    ViaModel,
    ViaStub,
    channel_discontinuities,
)
from coppernicus.engine.si.extract import (
    ChannelExtraction,
    ExtractionCache,
    ExtractorSettings,
    LineSegment,
    cut_cross_section,
    extract_channel,
)
from coppernicus.engine.si.loss import r_dc_ohm_per_m
from coppernicus.engine.si.sections import REDUNDANT_COPPER, Cancel, Region, check_cancelled
from coppernicus.engine.si.stackup import SiStackup
from coppernicus.engine.si.topology import PAD, POINT, TRACK_KINDS, NetGraph
from coppernicus.engine.si.topology import Path as NetPath
from coppernicus.engine.si.xsection import CrossSection

# How a line segment was modelled
LINE, MERGED, DROPPED, LUMPED_C = "line", "merged", "dropped", "lumped_c"
HOWS = (LINE, MERGED, DROPPED, LUMPED_C)
# ... and, in a coupled group only (``build_group.py``): a conductor of a coupled section; a short piece
# beside one, as a C/2-L-C/2 pi that keeps its delay
COUPLED, LUMPED_LC = "coupled", "lumped_lc"

# Issue kinds (every issue blocks the build: no circuit)
UNCONFIRMED = "unconfirmed"
NO_DRIVER = "no_driver"
NO_VALUE = "no_value"
SERIES_CAPACITOR = "series_capacitor"
SHUNT_NEEDS_RAIL = "shunt_needs_rail_v"
ZERO_SHUNT = "zero_ohm_shunt"
RAIL_CONFLICT = "rail_conflict"
LOOP_ARM = "loop_arm"
BRANCH_ON_STUB = "branch_on_stub"
NOT_REACHED = "not_reached"
UNMODELLED_COPPER = "unmodelled_copper"
COUNTED_TWICE = "counted_twice"
NO_LINE_MODEL = "no_line_model"
TOPOLOGY = "topology"
NETS = "nets"
END_MODEL = "end_model"
INVALID_CIRCUIT = "invalid_circuit"
ISSUE_KINDS = (UNCONFIRMED, NO_DRIVER, NO_VALUE, SERIES_CAPACITOR, SHUNT_NEEDS_RAIL, ZERO_SHUNT,
               RAIL_CONFLICT, LOOP_ARM, BRANCH_ON_STUB, NOT_REACHED, UNMODELLED_COPPER, COUNTED_TWICE,
               NO_LINE_MODEL, TOPOLOGY, NETS, END_MODEL, INVALID_CIRCUIT)

#: Positions along a path closer than this (mm) are the same point (Task 1.4 tiles to 1 nm)
POSITION_TOL_MM = 1e-6
#: The fraction of the waveform error budget a short section may take (the rest is the timestep's)
MERGE_SHARE = 0.5
#: Knee frequency of an edge: f_k = KNEE / t_10_90 (spec A2, D5), the 10-90 % time; with the 0-100 % ramp
#: t_r this builder takes, t_10_90 = 0.8 t_r, so f_k = KNEE / (0.8 t_r) (Step C fix wave E-M10)
KNEE = 0.35
#: A line is short when its delay is below t_r / RISE_STEPS: rule B's t_r term (G0), so a line at least
#: that long never sets Task 2.2's start step below it
RISE_STEPS = 20.0
#: A linear edge's 10-90 % time per unit of its 0-100 % ramp
EDGE_10_90_OF_RAMP = 0.8

_PIECE_SUFFIX = re.compile(r" \(piece \d+\)$")

EndFactory = Callable[[str, str], Subcircuit]


def extraction_key(graph: NetGraph, path: NetPath, settings: Optional[ExtractorSettings], window_mm,
                   t_r_s: Optional[float], waveform_error_pct_of_swing: float, reference_nets=None,
                   stackup: Optional[SiStackup] = None) -> tuple:
    """The key under which :func:`channel_inputs`' ``extractions`` holds a path's extraction: the net, the
    path itself (its nodes' and steps' values) and every input of :func:`extract_channel` that changes its
    result (the settings, the window, the edge, the budget, the reference nets and the stackup). A caller
    that extracted the same path with the same inputs (the service's first pass) gives it here, so the build
    does not extract it again. The stackup is keyed by identity (the same object), so such a mapping is
    meant for one call: never keep it across stackup variants or boards."""
    refs = (tuple(sorted((k, tuple(v)) for k, v in reference_nets.items()))
            if isinstance(reference_nets, dict) else
            None if reference_nets is None else tuple(reference_nets))
    return (graph.net, path, tuple(graph.nodes[n] for n in path.nodes),
            ExtractorSettings() if settings is None else settings, window_mm,
            None if t_r_s is None else float(t_r_s), float(waveform_error_pct_of_swing), refs,
            None if stackup is None else id(stackup))

ASSUMPTIONS = (
    "Lines: each line segment is a lossless TLine (Branin's method of characteristics) of its extracted "
    "Z = sqrt(L00/C00) and delay sqrt(L00*C00) x length, referenced to the ideal 0 V; its DC resistance "
    "R_dc = rho(T)/A x length (A: the signal conductor's area in its cut as extracted, the etched shape) as "
    "N lumped series resistors R_dc/N, one before each of N equal line pieces, N = max(1, ceil(x/eps), "
    "ceil(x^2/(2 eps))), x = R_dc/(2Z), eps the waveform target: the front within x^2/(2N) of the "
    "distributed line's exp(-x), each reflection about x/N.",
    "G = 0 in the transient (D5 revised): dielectric loss is not simulated (Task 2.8 estimates it).",
    "Internal inductance, the return path's resistance and frequency-dependent conductor loss are neglected "
    "(spec A2).",
    "Track over a pad's, via's or branch's copper (Task 1.4's regions) is given its delay at the adjacent "
    "line segment's L' and C', split at the region's node (the centre line is conserved), with no R_dc; "
    "C' x that length comes off the pad's C, or off the via pi's end C on that side (counted once, floored "
    "at 0; the barrel's L untouched); next to a T node, or a via with no pi, there is no C to take it from. "
    "A T node has no junction capacitance (as bends, spec A2).",
    "Plane splits, notches, reference changes and copper with no junction have no model in 0.6: the line's "
    "references are one ideal 0 V (each is a warning naming it).",
    "Parts: series R and L, shunt R, L and C are ideal lumped elements at their pads; a shunt part to a "
    "confirmed reference net goes to 0 V, to another net to an ideal rail at its rail_v; a 0 ohm series "
    "part joins its two pads.",
    "Driver and receivers are the given models, joined at their pads; a receiver is probed at its die node "
    "(its Subcircuit's '<name>.die', else its pad) and its pad (ball) node is recorded.",
)


class BuildError(ValueError):
    """Arguments the builder cannot use (not a channel problem: those are issues)."""


@dataclass(frozen=True)
class BuildIssue:
    """A reason the channel cannot be built (every issue blocks it): ``kind`` (one of
    :data:`ISSUE_KINDS`), the message, the parts, pins, arms or items it names."""
    kind: str
    message: str
    items: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ChannelEnd:
    """A driver or receiver: its pin "REF.PIN" and its model, a factory ``model(name, pad_node)`` that
    returns a :class:`Subcircuit` whose one port is ``pad_node`` (IBIS: ``ibis_driver(name, pad_node,
    ...).subcircuit``); its die node is ``f"{name}.die"`` when the Subcircuit has one (Task 0.4b's
    package chain), else the pad."""
    pin: str
    model: EndFactory


@dataclass(frozen=True)
class ChannelEnds:
    """The channel's driver and receivers, and ``rise_s``: the driver's 0-100 % ramp time t_r (s;
    ``extract.ramp_time_0_100_s`` converts a 20-80 % or 10-90 % time), which the short-section rule and
    the merge budget use; None: every section a line."""
    driver: ChannelEnd
    receivers: Tuple[ChannelEnd, ...] = ()
    rise_s: Optional[float] = None

    def __post_init__(self):
        object.__setattr__(self, "receivers", tuple(self.receivers))


@dataclass(frozen=True)
class PartInputs:
    """A confirmed part on the channel: ``kind`` ("resistor", "inductor", "capacitor", "ferrite_bead"),
    ``role`` ("series" | "shunt"); the value used, ``element`` ("R", "L" or "C") and ``value`` (ohm, H or
    F); a series part's ``pins`` (near, far) as "REF.PIN", near on the net walked first; a shunt part's
    ``pins`` (channel side, other side), the other side's ``other_net``, and the rail it goes to:
    ``rail_v`` None means 0 V (a confirmed reference net)."""
    ref: str
    kind: str
    role: str
    element: str
    value: float
    pins: Tuple[str, str]
    nets: Tuple[str, str]
    other_net: str = ""
    rail_v: Optional[float] = None


@dataclass(frozen=True, eq=False)
class PathInputs:
    """One extracted path of the channel's tree: its net and graph, the path, its extraction (Task 1.5)
    and discontinuities (Task 1.6b), the cross-section of each Task 1.4 section (for R_dc); where it
    hangs: ``parent`` (index of the path it leaves, None for a net's main path) at graph node
    ``attach_node``, or ``entry_pin`` (the driver's pin or a series part's pin a net's main path starts
    at); ``skip_region``: the region at its start that belongs to its parent (its models are the
    parent's); ``open_end``: it ends at a track end with nothing there."""
    index: int
    net: str
    graph: NetGraph
    path: NetPath
    extraction: ChannelExtraction
    discontinuities: ChannelDiscontinuities
    cross_sections: Tuple[Optional[CrossSection], ...]
    parent: Optional[int] = None
    attach_node: Optional[int] = None
    entry_pin: Optional[str] = None
    skip_region: Optional[int] = None
    open_end: bool = False


@dataclass(frozen=True, eq=False)
class ChannelInputs:
    """What :func:`build_channel` needs, from :func:`channel_inputs`: the channel's pins, its extracted
    paths (parents before their arms; each net's main path before the nets its series parts lead to),
    the confirmed parts, the reference nets, the copper layers top to bottom, the stackup (copper
    resistivity), the issues (any blocks the build), assumptions and warnings; the edge ``t_r_s`` (0-100 %
    ramp, s; None: none given) and budget the extraction judged electrically short pieces with."""
    name: str
    driver_pin: str
    receiver_pins: Tuple[str, ...]
    observe_pins: Tuple[str, ...]
    paths: Tuple[PathInputs, ...]
    series_parts: Tuple[PartInputs, ...]
    shunt_parts: Tuple[PartInputs, ...]
    reference_nets: Tuple[str, ...]
    layer_order: Tuple[str, ...]
    stackup: SiStackup
    issues: Tuple[BuildIssue, ...] = ()
    assumptions: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()
    t_r_s: Optional[float] = None
    waveform_error_pct_of_swing: float = 1.0

    @property
    def blocked(self) -> bool:
        return bool(self.issues)


@dataclass(frozen=True)
class SectionModel:
    """How one line segment was modelled: its path and segment index (negative: a run of region track
    with no segment beside it, ``region`` the region it starts from), net, span (mm, the segment's own),
    layer, its own ``z0_ohm``, ``delay_s`` and ``r_dc_ohm``; ``region_track_mm`` and ``region_delay_s``:
    the track over pad and T regions given to it (delay at its own L' and C', no R_dc); ``how`` (line,
    merged, dropped, lumped_c), ``into`` (the segment index a merged one ended up in),
    ``bound_pct_of_swing`` (a short section's reflection bound, the merge or drop criterion's left side,
    x 100); ``budget_pct_of_swing``: what it adds to the merge budget (a merged one's |Γ| 2τ/t_r against
    the line it ended up in, τ its own delay with its region track; a dropped one's 3τ/t_r; for one
    ``kept_by_budget``, its bound when the window budget kept it), ``delay_from_driver_s``: its middle's
    delay from the driver along the tree; ``electrically_short``: Task 1.5's flag; a line's
    ``n_subsections`` and the delay and R_dc it was built with (its own plus those merged into it), its
    ``elements`` and end ``nodes``."""
    path: int
    segment: int
    net: str
    start_mm: float
    end_mm: float
    layer: str
    z0_ohm: float
    delay_s: float
    r_dc_ohm: float
    how: str
    into: Optional[int] = None
    bound_pct_of_swing: Optional[float] = None
    n_subsections: int = 0
    line_delay_s: float = 0.0
    line_r_dc_ohm: float = 0.0
    elements: Tuple[str, ...] = ()
    nodes: Tuple[str, str] = ("", "")
    region_track_mm: float = 0.0
    region_delay_s: float = 0.0
    region: Optional[int] = None
    budget_pct_of_swing: Optional[float] = None
    delay_from_driver_s: float = 0.0
    kept_by_budget: bool = False
    electrically_short: bool = False


@dataclass(frozen=True)
class LumpedModel:
    """A lumped element the builder placed: ``kind`` ("pad", "via", "via_stub", "slot", "part", "rail",
    "line_c"), the board item, its path (None for parts), its ``elements`` (names in the circuit), the
    ``nodes`` it joins and its ``values`` (unit in each key; a pad's ``c_f`` is Task 1.6b's ``c_model_f``
    less ``c_track_f``, the line's C' over the ``track_mm`` of track on it, floored at 0)."""
    kind: str
    item: str
    path: Optional[int]
    elements: Tuple[str, ...]
    nodes: Tuple[str, ...]
    values: Dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True, eq=False)
class BuiltChannel:
    """The channel as a circuit (:func:`build_channel`). ``circuit`` None when an issue blocks it.
    ``probes``: pin -> node (the driver's pad, each receiver's die, each observe pin's pad);
    ``ball_nodes``: receiver pin -> its pad node; ``pin_nodes``: every pin on the circuit -> its pad
    node; ``sections``: per line segment how it was modelled; ``lumped``: the lumped elements placed;
    ``shortest_line_delay_s`` / ``limiting_line``: the shortest TLine in the circuit (what rule B's start
    step sees; no step is chosen here: Task 2.2's ``start_step`` owns h0); ``rise_s`` and
    ``eps_fraction_of_swing`` (ε, the waveform target / 100; alias ``eps``) used;
    ``merge_bound_pct_of_swing``: the largest sum of merge bounds inside a window of t_r (at most half
    the budget, ruling 3); ``subcircuits``: the ends' Subcircuits; ``tau_min``: not computed here (Task
    2.2's ``start_step`` reports it from this circuit; under rule B it does not set h0)."""
    circuit: Optional[Circuit]
    probes: Dict[str, str]
    ball_nodes: Dict[str, str]
    pin_nodes: Dict[str, str]
    sections: Tuple[SectionModel, ...]
    lumped: Tuple[LumpedModel, ...]
    shortest_line_delay_s: Optional[float]
    limiting_line: Optional[str]
    rise_s: Optional[float]
    eps_fraction_of_swing: float
    merge_bound_pct_of_swing: float
    subcircuits: Tuple[Subcircuit, ...]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]
    issues: Tuple[BuildIssue, ...]

    @property
    def blocked(self) -> bool:
        return self.circuit is None

    @property
    def eps(self) -> float:
        """The waveform target as a fraction of the swing: :attr:`eps_fraction_of_swing` (the name before
        Step C's fix wave)."""
        return self.eps_fraction_of_swing


# ---------------------------------------------------------------------------------------------- helpers


def n_subsections(x: float, eps: float) -> int:
    """The number of lumped R_dc subsections of a line with x = R_dc/(2Z) for the waveform target eps
    (a fraction of the swing): max(1, ceil(x/eps), ceil(x²/(2 eps))) (module docstring)."""
    if not (math.isfinite(x) and x >= 0.0 and math.isfinite(eps) and eps > 0.0):
        raise BuildError(f"x must be >= 0 and eps > 0, not {x!r}, {eps!r}")
    return max(1, math.ceil(x / eps), math.ceil(x * x / (2.0 * eps)))


def lossy_line(prefix: str, a: str, b: str, *, z0_ohm: float, delay_s: float, r_ohm: float,
               n: int) -> Tuple[List[str], List[object]]:
    """A line of impedance ``z0_ohm``, delay ``delay_s`` and DC resistance ``r_ohm`` from node ``a`` to node
    ``b`` as ``n`` pieces, each a resistor ``r_ohm/n`` followed by a TLine of delay ``delay_s/n``
    (module docstring): (the new internal nodes, the elements), all named after ``prefix``. ``r_ohm`` 0:
    the pieces are TLines only."""
    if not (isinstance(n, int) and n >= 1):
        raise BuildError(f"n must be an int >= 1, not {n!r}")
    nodes: List[str] = []
    elements: List[object] = []
    cur = a
    for i in range(n):
        mid = f"{prefix}.r{i}" if r_ohm > 0.0 else cur
        end = b if i == n - 1 else f"{prefix}.n{i}"
        if r_ohm > 0.0:
            nodes.append(mid)
        if end != b:
            nodes.append(end)
        if r_ohm > 0.0:
            elements.append(Resistor(f"rdc:{prefix}.{i}", cur, mid, r_ohm / n))
        elements.append(TLine(f"line:{prefix}.{i}", mid, end, z0_ohm, delay_s / n))
        cur = end
    return nodes, elements


def reflection_bound(z_s: float, z_n: float, tau_s: float, rise_s: float) -> float:
    """|Γ| × 2τ_s/t_r, Γ = (Z_s − Z_n)/(Z_s + Z_n): the peak first-order reflection (a fraction of the
    swing) of a 0-100 % ramp of time t_r from a uniform piece of delay τ_s and impedance Z_s in a line
    of impedance Z_n (valid for 2τ_s < t_r)."""
    return abs((z_s - z_n) / (z_s + z_n)) * 2.0 * tau_s / rise_s


def lumped_lc_bound(tau_s: float, rise_s: float) -> float:
    """The error (a fraction of the swing) of a C/2-L-C/2 pi in place of a line of delay ``tau_s`` for a
    0-100 % ramp of ``rise_s``: tau/t_r. Measured against the exact line with ends of 0.1 to 5 times its Z
    and an open far end, tau = t_r/20 and t_r/100: at most 0.6 tau/t_r (0.08 with matched ends)."""
    return tau_s / rise_s


def die_node(sub: Subcircuit) -> str:
    """The die node of an end's Subcircuit: ``f"{name}.die"`` when it has one, else its port."""
    die = f"{sub.name}.die"
    return die if die in sub.nodes else sub.ports[0]


def _split_pin(pin: str) -> Tuple[str, str]:
    ref, _, num = pin.partition(".")
    return ref, num


def _item(name: str) -> str:
    return _PIECE_SUFFIX.sub("", name)


# ------------------------------------------------------------------------------------------ the walk


class _Walker:
    def __init__(self, snap, channel, stackup: SiStackup, proposal: ChannelProposal, refs, flat_refs,
                 terminals: Dict[str, str], receivers: Sequence[str], series: Sequence[PartInputs],
                 settings, cache, window_mm, workers, f_max_hz, t_r_s, target_pct, cancelled: Cancel = None,
                 extractions: Optional[Mapping[tuple, ChannelExtraction]] = None,
                 extract: Optional[Callable[[NetGraph, NetPath], ChannelExtraction]] = None):
        self.snap, self.channel, self.stackup, self.proposal = snap, channel, stackup, proposal
        self.extract = extract                # instead of the extractor (channel_inputs)
        self.extractions = extractions or {}  # already extracted paths (extraction_key): not extracted again
        self.cancelled = cancelled            # asked before each net, path and section, and in extractions
        self.t_r_s, self.target_pct = t_r_s, target_pct
        self.refs, self.flat_refs = refs, flat_refs
        self.terminals = terminals            # pin -> net
        self.receivers = tuple(receivers)
        self.series = series
        self.settings = settings if settings is not None else ExtractorSettings()
        self.cache, self.window_mm, self.workers, self.f_max = cache, window_mm, workers, f_max_hz
        self.graphs = {g.net: g for g in proposal.graphs}
        self.paths: List[PathInputs] = []
        self.issues: List[BuildIssue] = []
        self.warnings: List[str] = []
        self.assumptions: List[str] = []
        self.built_edges: Dict[str, Dict[int, int]] = {}      # net -> edge id -> path index
        self.redundant: Dict[str, set] = {}

    def issue(self, kind: str, message: str, items=()) -> None:
        self.issues.append(BuildIssue(kind, message, tuple(items)))

    # -------------------------------------------------------------- nets
    def walk(self, driver_pin: str):
        driver_net = self.terminals[driver_pin]
        queue: List[Tuple[str, str, Optional[str]]] = [(driver_net, driver_pin, None)]
        visited: set = set()
        while queue:
            net, entry_pin, via_ref = queue.pop(0)
            check_cancelled(self.cancelled, "SI channel inputs")
            if net in visited:
                self.issue(TOPOLOGY, f"net {net} is reached twice through series parts (a "
                           "ring of nets): not single-line SI in 0.6", (net,))
                continue
            visited.add(net)
            self._walk_net(net, entry_pin)
            for p in self.series:
                if p.ref == via_ref:
                    continue
                for k in (0, 1):
                    if p.nets[k] == net:
                        queue.append((p.nets[1 - k], p.pins[1 - k], p.ref))
        for net in visited:
            self._coverage(net)

    def _pin_nodes(self, g: NetGraph, pin: str) -> List[int]:
        ref, num = _split_pin(pin)
        return [n.id for n in g.pad_nodes(ref, num)]

    def _walk_net(self, net: str, entry_pin: str):
        g = self.graphs.get(net)
        if g is None:
            self.issue(TOPOLOGY, f"net {net} has no graph in the channel proposal", (net,))
            return
        self.built_edges.setdefault(net, {})
        entries = self._pin_nodes(g, entry_pin)
        if not entries:
            self.issue(NOT_REACHED, f"pin {entry_pin} has no pad on net {net}", (entry_pin,))
            return
        mine = [p for p, n in self.terminals.items() if n == net and p != entry_pin]
        order = ([p for p in mine if p in self.receivers]
                 + [p for p in mine if any(p in s.pins for s in self.series)]
                 + [p for p in mine if p not in self.receivers and not any(p in s.pins for s in self.series)])
        best = None
        for group in (order[:sum(p in self.receivers for p in mine)], order):
            for pin in group:
                for e in entries:
                    for t in self._pin_nodes(g, pin):
                        if t != e and g.connected(e, t):
                            p = g.path(e, t)
                            length = p.track_length_mm + p.barrel_length_mm
                            if best is None or length < best[0]:
                                best = (length, p)
            if best is not None:
                break
        if best is None:
            far = self._farthest(g, entries[0], set())
            if far is None or far == entries[0]:
                self.warnings.append(f"net {net}: no copper beyond the pad of {entry_pin}: nothing to "
                                     "extract (its pad capacitance is not modelled)")
                return
            best = (0.0, g.path(entries[0], far))
        self._add_path(net, g, best[1], entry_pin=entry_pin)

    # -------------------------------------------------------------- paths
    def _add_path(self, net: str, g: NetGraph, path: NetPath, *, entry_pin: Optional[str] = None,
                  parent: Optional[int] = None, attach: Optional[int] = None) -> None:
        built = self.built_edges[net]
        twice = sorted({built[s.edge.id] for s in path.steps if s.edge.id in built})
        if twice:
            items = tuple(dict.fromkeys(s.edge.item for s in path.steps if s.edge.id in built))
            self.issue(COUNTED_TWICE, f"net {net}: copper {', '.join(items)} would be built "
                       f"twice (already in path {twice[0]})", items)
            return
        check_cancelled(self.cancelled, "SI channel inputs")
        index = len(self.paths)
        for s in path.steps:
            built[s.edge.id] = index
        ex = self.extractions.get(extraction_key(g, path, self.settings, self.window_mm, self.t_r_s,
                                                 self.target_pct, self.refs, self.stackup))
        if ex is None and self.extract is not None:
            ex = self.extract(g, path)
        if ex is None:
            ex = extract_channel(self.snap, g, path, self.refs, self.stackup, window_mm=self.window_mm,
                                 settings=self.settings, cache=self.cache, workers=self.workers,
                                 t_r_s=self.t_r_s, waveform_error_pct_of_swing=self.target_pct,
                                 cancelled=self.cancelled)
        disc = channel_discontinuities(self.snap, g, ex.sections, self.stackup, f_max_hz=self.f_max)
        self.redundant.setdefault(net, set()).update(
            _item(it) for i in ex.issues if i.kind == REDUNDANT_COPPER for it in getattr(i, "items", ()))
        xs: List[Optional[CrossSection]] = []
        for s in ex.sections.sections:
            check_cancelled(self.cancelled, "SI channel inputs")      # outside the try: a RuntimeError
            try:
                xs.append(cut_cross_section(s.cut, ex.settings).section)
            except (ValueError, RuntimeError) as err:
                xs.append(None)
                self.warnings.append(f"net {net}, section {s.index}: no cross-section for R_dc ({err})")
        skip = None
        if parent is not None:
            start = path.nodes[0]
            skip = next((ri for ri, r in enumerate(ex.sections.regions) if start in r.nodes), None)
        end = g.nodes[path.nodes[-1]]
        open_end = end.kind == POINT and g.degree(end.id) == 1
        self.paths.append(PathInputs(index, net, g, path, ex, disc, tuple(xs), parent, attach, entry_pin,
                                     skip, open_end))
        for d in disc.discontinuities:
            if d.kind != KIND_BRANCH or (skip is not None and d.region == skip):
                continue
            via = next((v for v in disc.discontinuities if v.kind == KIND_VIA and v.region == d.region), None)
            for arm in d.arms:
                self._arm(index, net, g, path, arm, via)

    def _arm(self, index: int, net: str, g: NetGraph, path: NetPath, arm: BranchArm,
             via: Optional[Discontinuity]):
        where = f"arm {', '.join(arm.items)} of net {net} (from {g.nodes[arm.node].layer} at " \
                f"({g.nodes[arm.node].x_mm:g}, {g.nodes[arm.node].y_mm:g}) mm)"
        if arm.end in ("path", "loop"):
            self.issue(LOOP_ARM, f"{where} comes back to {'the path' if arm.end == 'path' else 'itself'}"
                       ": a ring is not single-line SI in 0.6", arm.items)
            return
        if via is not None and via.layers:
            k = [self._k(lay) for lay in via.layers]
            ka = self._k(arm.layer)
            if None not in k and ka is not None and not min(k) <= ka <= max(k):
                self.issue(BRANCH_ON_STUB, f"{where} leaves via {', '.join(via.items)} past the "
                           "layers the path traverses (through the barrel's stub): not "
                           "modelled in 0.6", arm.items + via.items)
                return
        if arm.end in ("pad", "open_end"):
            target = arm.end_node
        else:
            reach = g.path(arm.node, arm.end_node)
            blocked = set(path.nodes) | set(reach.nodes[:-1])
            target = self._farthest(g, arm.end_node, blocked, prefer_pins=True)
            if target is None:
                target = arm.end_node
        sub = g.path(arm.node, target)
        first = sub.steps[0].edge.item if sub.steps else None
        if first is None or (first not in arm.items and _item(first) not in arm.items):
            self.issue(COUNTED_TWICE, f"{where}: the path to its end does not run along it "
                       "(a loop in the copper)", arm.items)
            return
        self._add_path(net, g, sub, parent=index, attach=arm.node)

    def _k(self, layer: str) -> Optional[int]:
        names = [c.name for c in self.snap.stackup.copper]
        return names.index(layer) if layer in names else None

    def _farthest(self, g: NetGraph, start: int, blocked: set, prefer_pins: bool = False) -> Optional[int]:
        """The node beyond ``start`` (not through ``blocked``) a path should go to: a receiver's pad, else
        another channel pin's pad, else any pad, else a track end, else the farthest node (with
        ``prefer_pins`` False: the farthest node)."""
        dist = {start: 0.0}
        order = [start]
        for u in order:
            for e in g.incident(u):
                v = e.b if e.a == u else e.a
                if v in blocked or v in dist:
                    continue
                dist[v] = dist[u] + e.length_mm
                order.append(v)
        if not prefer_pins:
            return max(dist, key=lambda n: (dist[n], -n)) if dist else None
        pins = {}
        for n in dist:
            node = g.nodes[n]
            if node.kind == PAD:
                pins[n] = f"{node.ref}.{node.pin}"

        def rank(n: int):
            node = g.nodes[n]
            if n in pins and pins[n] in self.receivers:
                c = 0
            elif n in pins and pins[n] in self.terminals:
                c = 1
            elif n in pins:
                c = 2
            elif node.kind == POINT and g.degree(n) == 1:
                c = 3
            else:
                c = 4
            return (c, dist[n] if c < 3 else -dist[n], n)
        return min(dist, key=rank)

    def _coverage(self, net: str):
        g = self.graphs[net]
        built = self.built_edges.get(net, {})
        if not built:
            return
        comp = None
        any_edge = g.edges[next(iter(built))]
        for c in g.components():
            if any_edge.a in c:
                comp = set(c)
        missing = [e for e in g.edges if e.kind in TRACK_KINDS and e.a in comp and e.id not in built
                   and _item(e.item) not in self.redundant.get(net, set())]
        if missing:
            items = tuple(dict.fromkeys(e.item for e in missing))
            self.issue(UNMODELLED_COPPER, f"net {net}: copper {', '.join(items)} is joined to "
                       "the channel but on no path built (not modelled)", items)


def _value(part: Part, v) -> Tuple[Optional[str], Optional[float], Optional[str]]:
    """(element, value, problem) of a confirmed part value by the part's kind."""
    choices = {RESISTOR: (("R", v.resistance_ohm),), INDUCTOR: (("L", v.inductance_h),),
               CAPACITOR: (("C", v.capacitance_f),),
               FERRITE_BEAD: (("L", v.inductance_h), ("R", v.resistance_ohm), ("C", v.capacitance_f))}
    given = [(el, x) for el, x in choices.get(part.kind, ()) if x is not None]
    if not given:
        return None, None, f"{part.role} part {part.ref} ({part.kind}) has no value entered (D7)"
    if len(given) > 1:
        return None, None, f"{part.role} part {part.ref} ({part.kind}) has more than one value entered"
    el, x = given[0]
    if not (isinstance(x, (int, float)) and math.isfinite(x) and x >= 0):
        return None, None, f"{part.role} part {part.ref}: value {x!r} must be finite and >= 0"
    if x == 0 and el != "R":
        return None, None, f"{part.role} part {part.ref}: a 0 {'H' if el == 'L' else 'F'} value is not a part"
    return el, float(x), None


def channel_inputs(board, channel, stackup: SiStackup, *, proposal: Optional[ChannelProposal] = None,
                   observe: Optional[Sequence[str]] = None, settings: Optional[ExtractorSettings] = None,
                   cache: Optional[ExtractionCache] = None, window_mm: Optional[float] = None,
                   workers: int = 1, f_max_hz: Optional[float] = None, t_r_s: Optional[float] = None,
                   waveform_error_pct_of_swing: float = 1.0, cancelled: Cancel = None,
                   extractions: Optional[Mapping[tuple, ChannelExtraction]] = None,
                   across_parts: Sequence[str] = (),
                   extract: Optional[Callable[[NetGraph, NetPath], ChannelExtraction]] = None
                   ) -> ChannelInputs:
    """The inputs of :func:`build_channel` for the confirmed channel ``channel`` (a
    ``coppernicus.project.SiChannel``) on ``board``: its configuration checked (D7: anything unconfirmed,
    a part without a value, a series C, a shunt to a net that is not a confirmed reference without
    ``rail_v`` blocks it, before any extraction), then its copper walked and extracted (module docstring:
    "Tree"). ``proposal``: the channel proposal walked from the driver's pin (None: proposed here);
    ``observe``: extra pins to probe (None: the channel's ``observe``, if it has one); ``settings``,
    ``cache``, ``window_mm``, ``workers``: the extractor's; ``f_max_hz``: Task 1.6b's. ``t_r_s``: the
    driver's 0-100 % ramp time (s; ``extract.ramp_time_0_100_s`` converts a 20-80 % or 10-90 % time) and
    ``waveform_error_pct_of_swing`` the budget, passed to the extraction (ruling 5): it flags the
    electrically short pieces, which :func:`build_channel` merges; give :func:`build_channel` the same
    edge and budget. Channel problems are issues of the result, never exceptions; :class:`BuildError` for
    an unusable ``t_r_s`` or budget. ``cancelled()`` (optional, the extraction's cooperative cancel) is
    asked before each net and path of the walk, before each section's cross-section and inside each
    path's extraction (:func:`~coppernicus.engine.si.extract.extract_channel`): True raises the engine's
    ``Cancelled``, never an issue. ``extractions`` (optional): paths already extracted with these very inputs,
    by :func:`extraction_key` (the service's own pass, 0.6.x Task 3.2): such a path is taken as it is (the
    same object, so the same numbers), any other path is extracted here. ``across_parts`` (references):
    ``propose_channel``'s, for the proposal made here: such a part is no part of these inputs, its pin on
    this line is walked to (``build_group`` puts the part there), an assumption names it. ``extract``: called
    for a path that is not in ``extractions`` instead of the extractor (a group's first look at its paths,
    which only walks them: such inputs name the paths, they cannot be built)."""
    if t_r_s is not None and not (isinstance(t_r_s, (int, float)) and math.isfinite(t_r_s) and t_r_s > 0):
        raise BuildError(f"t_r_s must be a positive time in seconds, not {t_r_s!r}")
    target = waveform_error_pct_of_swing
    if not (isinstance(target, (int, float)) and math.isfinite(target) and 0 < target < 100):
        raise BuildError(f"waveform_error_pct_of_swing must be above 0 and below 100, not {target!r}")
    snap = board.snapshot if isinstance(board, Board) else board
    issues: List[BuildIssue] = []
    warnings: List[str] = []

    def flag(kind: str, message: str, items=()) -> None:
        issues.append(BuildIssue(kind, message, tuple(items)))
    layers = tuple(c.name for c in snap.stackup.copper)
    refs = channel.confirmed_reference_nets()
    flat = tuple(sorted({n for v in refs.values() for n in v})) if isinstance(refs, dict) else tuple(refs)
    receivers = tuple(r.pin for r in channel.receivers)
    observe = tuple(observe if observe is not None else (getattr(channel, "observe", None) or ()))
    name = getattr(channel, "name", "")

    def result(paths=(), series=(), shunt=(), extra_assumptions=(), driver=""):
        return ChannelInputs(name, driver, receivers, observe, tuple(paths), tuple(series), tuple(shunt),
                             flat, layers, stackup, tuple(issues), tuple(extra_assumptions), tuple(warnings),
                             None if t_r_s is None else float(t_r_s), float(target))

    for what in channel.unconfirmed():
        words = what.split()                   # "series part R1", "reference net GND on F.Cu", ...
        item = words[2] if what.startswith("reference net") else words[-1]
        flag(UNCONFIRMED, f"{what} is not confirmed (D7: nothing unconfirmed is used)",
             (item,))
    if channel.driver is None:
        flag(NO_DRIVER, "the channel has no driver", ())
        return result()
    driver = channel.driver.pin
    if proposal is None:
        proposal = propose_channel(snap, driver=driver, window_mm=window_mm, across_parts=across_parts)
    nets = proposal.nets
    if channel.nets and set(channel.nets) != set(proposal.nets):
        flag(NETS, f"the channel lists nets {', '.join(channel.nets)}, the walk from {driver} "
             f"gives {', '.join(proposal.nets)}: nets added or removed by hand are not "
             "built in 0.6", tuple(channel.nets))
    for i in proposal.issues:
        if i.kind == PARALLEL_PATH:
            flag(LOOP_ARM, f"{i.message}: a ring is not single-line SI in 0.6", i.items)
        elif i.severity == ERROR and i.kind not in (UNPARSEABLE_VALUE, BEAD_VALUE):
            flag(TOPOLOGY, i.message, i.items)
        elif i.severity == "warning":
            warnings.append(f"channel: {i.message}")

    series: List[PartInputs] = []
    shunt: List[PartInputs] = []
    for p in proposal.series_parts:
        if not (p.nets[0] in nets and p.nets[1] in nets):
            continue
        v = channel.series_parts.get(p.ref)
        if v is None:
            flag(NO_VALUE, f"series part {p.ref} has no entry in the channel's series parts "
                 "(D7: enter and confirm its value)", (p.ref,))
            continue
        el, x, why = _value(p, v)
        if why:
            flag(NO_VALUE, why, (p.ref,))
            continue
        if el == "C":
            flag(SERIES_CAPACITOR, f"series part {p.ref} is a capacitor (a DC block): refused in "
                 "0.6 (Q12: the transient's DC operating point would have a floating node)",
                 (p.ref,))
            continue
        order = (0, 1) if nets.index(p.nets[0]) <= nets.index(p.nets[1]) else (1, 0)
        pins = tuple(f"{p.ref}.{p.pins[k]}" for k in order)
        series.append(PartInputs(p.ref, p.kind, "series", el, x, pins, tuple(p.nets[k] for k in order)))
    rails: Dict[str, float] = {}
    for p in proposal.shunt_parts:
        if p.nets[0] not in nets:
            continue
        v = channel.shunt_parts.get(p.ref)
        if v is None:
            flag(NO_VALUE, f"shunt part {p.ref} has no entry in the channel's shunt parts "
                 "(D7: enter and confirm its value)", (p.ref,))
            continue
        el, x, why = _value(p, v)
        if why:
            flag(NO_VALUE, why, (p.ref,))
            continue
        if el == "R" and x == 0:
            flag(ZERO_SHUNT, f"shunt part {p.ref} is 0 ohm: it shorts the channel to "
                 f"{p.nets[1]}", (p.ref,))
            continue
        other = p.nets[1]
        try:                                   # Task P: 0 V for a confirmed reference, else rail_v
            volts = channel.shunt_rail_v(p.ref, other)
        except ValueError as err:              # project.ProjectError, with its hint
            flag(SHUNT_NEEDS_RAIL, str(err), (p.ref,))
            continue
        rail_v = None
        if other not in flat:
            if not (isinstance(volts, (int, float)) and math.isfinite(volts)):
                flag(SHUNT_NEEDS_RAIL, f"shunt part {p.ref}: rail_v {volts!r} is not a "
                     "finite voltage", (p.ref,))
                continue
            rail_v = float(volts)
            if other in rails and rails[other] != rail_v:
                flag(RAIL_CONFLICT, f"shunt part {p.ref}: rail {other} is given "
                     f"{rails[other]:g} V and {rail_v:g} V", (p.ref,))
                continue
            rails[other] = rail_v
        pins = (f"{p.ref}.{p.pins[0]}", f"{p.ref}.{p.pins[1]}")
        shunt.append(PartInputs(p.ref, p.kind, "shunt", el, x, pins, tuple(p.nets), other, rail_v))
    known = {p.ref for p in proposal.series_parts + proposal.shunt_parts}
    for ref in list(channel.series_parts) + list(channel.shunt_parts):
        if ref not in known:
            warnings.append(f"part {ref} is in the channel but not on the walk from {driver}: not used")

    terminals: Dict[str, str] = {}
    pin_net = {f"{n.ref}.{n.pin}": g.net for g in proposal.graphs for n in g.nodes if n.kind == PAD and n.ref}
    for pin in (driver,) + receivers + observe:
        if pin not in pin_net:
            flag(NOT_REACHED, f"pin {pin} is not a pin on the channel's nets", (pin,))
        else:
            terminals[pin] = pin_net[pin]
    for p in series + shunt:
        for k, pin in enumerate(p.pins):
            if p.role == "series" or k == 0:
                terminals[pin] = p.nets[k]
    for p in proposal.across_parts:
        terminals[f"{p.ref}.{p.pins[0]}"] = p.nets[0]
    if issues:
        return result(series=series, shunt=shunt, driver=driver)

    check_cancelled(cancelled, "SI channel inputs")
    walker = _Walker(snap, channel, stackup, proposal, refs, flat, terminals, receivers, series, settings,
                     cache, window_mm, workers, f_max_hz, t_r_s, float(target), cancelled, extractions,
                     extract)
    walker.walk(driver)
    issues.extend(walker.issues)
    warnings.extend(walker.warnings)
    reached = {(p.net, n) for p in walker.paths for n in p.path.nodes}
    for pin, net in terminals.items():
        g = walker.graphs.get(net)
        nodes = walker._pin_nodes(g, pin) if g is not None else []
        if not any((net, n) in reached for n in nodes) and not any(
                p.entry_pin == pin for p in walker.paths):
            flag(NOT_REACHED, f"pin {pin} on net {net} is on no path of the channel walk",
                 (pin,))
    return result(walker.paths, series, shunt,
                  [*walker.assumptions, *(across_note(p) for p in proposal.across_parts)], driver)


# --------------------------------------------------------------------------------------- the circuit


def _node_positions(path: NetPath) -> Dict[int, float]:
    """Each node of ``path`` -> its position along the path's track length (mm), as Task 1.4 counts it."""
    pos = {path.nodes[0]: 0.0}
    off = 0.0
    for st, n in zip(path.steps, path.nodes[1:]):
        if st.edge.kind in TRACK_KINDS:
            off += st.edge.length_mm
        pos.setdefault(n, off)
    return pos


@dataclass(eq=False)
class _Line:
    seg: Optional[LineSegment]          # None: a run of region track with no line segment beside it
    index: int                          # its segment's index in the extraction (negative: a run)
    z0: float
    tau0: float                         # its own delay, the region track given to it included
    r0: float
    dpm: float                          # delay per metre (its segment's, or for a run the nearest one's)
    layer: str
    span: List[float]                   # [start, end] along the path (mm), its region track included
    short: bool = False                 # electrically short (Task 1.5, given t_r)
    region_mm: float = 0.0
    region_tau: float = 0.0
    region: Optional[int] = None        # a run: the region it starts from
    at_mm: Optional[float] = None       # a run: the region boundary it is emitted at
    coord: float = 0.0                  # delay from the driver along the tree to its middle (s)
    tau: float = 0.0                    # the decision state below (``reset``)
    r: float = 0.0
    how: str = LINE
    into: Optional["_Line"] = None
    bound: Optional[float] = None
    group: List[Tuple[float, float]] = field(default_factory=list)     # (Z, delay) of every piece in it
    merged: List["_Line"] = field(default_factory=list)                # the lines merged into it
    coupled: Optional[int] = None       # a coupled group's section it is a conductor of (build_group.py)
    beside: bool = False                # ... or a single piece that touches such a stretch

    def reset(self) -> None:
        self.tau, self.r, self.how, self.into, self.bound = self.tau0, self.r0, LINE, None, None
        if self.coupled is not None:
            self.how = COUPLED
        self.group, self.merged = [(self.z0, self.tau0)], []

    @property
    def c_per_m(self) -> float:
        return self.dpm / self.z0

    def give(self, mm: float, at_start: bool) -> None:
        """Add ``mm`` of region track at this line's start (or end): its delay at this line's own L'
        and C' (delay per metre), no R_dc."""
        tau = self.dpm * mm * 1e-3
        self.tau0 += tau
        self.region_tau += tau
        self.region_mm += mm
        if at_start:
            self.span[0] -= mm
        else:
            self.span[1] += mm

    def bound_into(self, z_n: float, rise_s: float) -> float:
        """The reflection bound of this line's pieces (itself and those merged into it) in a line of
        impedance ``z_n``: the sum of each piece's |Γ| × 2τ/t_r (first order: the reflections of
        adjacent short pieces add, each at most its own peak)."""
        return math.fsum(reflection_bound(z, z_n, tau, rise_s) for z, tau in self.group)

    def final(self) -> "_Line":
        m = self
        while m.into is not None:
            m = m.into
        return m


def _touch(a: _Line, b: _Line) -> bool:
    """Two line segments of one path meet end to end (no region between them): a short one merges
    only into such a neighbour, so no lumped model moves along the line. A run of region track
    touches nothing (regions are on both its sides)."""
    if a.seg is None or b.seg is None:
        return False
    return (abs(_end_mm(a) - _start_mm(b)) <= POSITION_TOL_MM          # a merged line's span grows by
            or abs(_end_mm(b) - _start_mm(a)) <= POSITION_TOL_MM)       # the pieces merged into it


def _start_mm(m: _Line) -> float:
    return min([m.seg.start_mm] + [x.seg.start_mm for x in m.merged if x.seg is not None])


def _end_mm(m: _Line) -> float:
    return max([m.seg.end_mm] + [x.seg.end_mm for x in m.merged if x.seg is not None])


class _Builder:
    def __init__(self, inputs: ChannelInputs, ends: ChannelEnds, temp_c: float, eps: float,
                 merge_share: float = MERGE_SHARE):
        self.inputs, self.ends, self.eps, self.merge_share = inputs, ends, eps, merge_share
        self.rise = ends.rise_s
        self.rho = inputs.stackup.copper_resistivity_at(temp_c)
        self.temp_c = temp_c
        self.nodes: List[str] = []
        self.elements: List[object] = []
        self.lumped: List[LumpedModel] = []
        self.sections: List[SectionModel] = []
        self.issues: List[BuildIssue] = []
        self.warnings: List[str] = []
        self.assumptions: List[str] = []
        self.pin_nodes: Dict[str, str] = {}
        self.plines: Dict[int, List[_Line]] = {}
        self.pos: Dict[int, Dict[int, float]] = {}
        self.start_coord: Dict[int, float] = {}
        self.pad_cut: Dict[str, float] = {}             # pad items -> C' x the track over it (F)
        self.pad_mm: Dict[str, float] = {}              # pad items -> that track's length (mm)
        self.via_cut: Dict[Tuple[str, str], float] = {}  # (via items, track layer) -> C' x the track (F)
        self.via_cut_mm: Dict[Tuple[str, str], float] = {}
        self._vias: List[Tuple[int, int, str, str, str, str]] = []   # (element index, lumped index,
        #                                                   via items, entry, exit layer, net)
        self.region_given_mm = 0.0
        self.via_mm = 0.0
        self.pinned: Dict[Tuple[int, int], float] = {}  # kept as lines by the window budget -> bound
        self.contrib: Dict[Tuple[int, int], float] = {}
        self.worst_window = 0.0
        self.total_bound = 0.0
        self._pads: List[Tuple[int, int, str]] = []     # (element index, lumped index, pad items)
        self._count = 0
        self.owner = ""                                 # a group's member: its name, in part and rail names
        self.fixed: List[Tuple[float, float, Tuple[int, int], _Line]] = []   # a group's own merge bounds
        self.reserve = 0.0                              # ... and what they take of every window's budget

    def issue(self, kind: str, message: str, items=()) -> None:
        self.issues.append(BuildIssue(kind, message, tuple(items)))

    def node(self, name: str) -> str:
        self.nodes.append(name)
        return name

    def fresh(self, prefix: str) -> str:
        self._count += 1
        return self.node(f"{prefix}.{self._count}")

    # -------------------------------------------------------------- per path: the line pieces
    def _pieces(self, P: PathInputs) -> List[_Line]:
        """The path's line segments, each with the track over the pad and T regions beside it (split at
        each region's node), and the runs of region track with no segment beside them; in path order."""
        ex = P.extraction
        lines: List[_Line] = []
        for k, s in enumerate(ex.segments):
            e = s.extraction
            if e is None or e.z_line_ohm is None or e.delay_s_per_m is None:
                why = "not extracted" if e is None else "no reference: no line impedance"
                self.issue(NO_LINE_MODEL, f"net {P.net}, segment {s.index} ({s.start_mm:.3f} to "
                           f"{s.end_mm:.3f} mm along path {P.index}): {why}", ())
                continue
            xs = P.cross_sections[s.section] if s.section < len(P.cross_sections) else None
            if xs is None:
                self.issue(NO_LINE_MODEL, f"net {P.net}, segment {s.index}: no cross-section for "
                           "its DC resistance", ())
                continue
            length_m = s.length_mm * 1e-3
            lines.append(_Line(s, k, float(e.z_line_ohm), e.delay_s_per_m * length_m,
                               r_dc_ohm_per_m(xs, self.rho) * length_m, e.delay_s_per_m, s.layer,
                               [s.start_mm, s.end_mm], short=bool(s.electrically_short)))
        pos = _node_positions(P.path)
        self.pos[P.index] = pos
        tol = POSITION_TOL_MM
        orphans: List[Tuple[float, float, int, bool, set, str]] = []  # (boundary, mm, region, past its node,
        #                                       the items and the layer of the node it is next to)
        for ri, reg in enumerate(ex.sections.regions):
            if KIND_VIA in reg.kinds and P.skip_region != ri:
                self.via_mm += reg.length_mm
            # the region's nodes in path order (ties by their order in the region): position, items, layer
            at = sorted(((min(max(pos[n], reg.start_mm), reg.end_mm), k), set(items), P.graph.nodes[n].layer)
                        for k, (n, items) in enumerate(zip(reg.nodes, reg.node_items)) if n in pos)
            if at:
                ((a, _), first, lay_a), ((b, _), last, lay_b) = at[0], at[-1]
            else:
                a = b = 0.5 * (reg.start_mm + reg.end_mm)
                first = last = set()
                lay_a = lay_b = ""
            inner = 0.5 * (b - a)
            sides = ((a - reg.start_mm + inner, reg.start_mm, False, first, lay_a),
                     (reg.end_mm - b + inner, reg.end_mm, True, last, lay_b))
            for mm, boundary, past, near, lay in sides:
                if mm <= tol:
                    continue
                m = next((x for x in lines
                          if abs((x.seg.start_mm if past else x.seg.end_mm) - boundary) <= tol), None)
                if m is None:
                    orphans.append((boundary, mm, ri, past, near, lay))
                    continue
                m.give(mm, at_start=past)
                self._cut(P, ri, near, m.c_per_m * mm * 1e-3, mm, m.layer)
        orphans.sort(key=lambda o: (o[0], not o[3]))          # at a boundary: the part ending there first
        runs: List[_Line] = []
        i = 0
        while i < len(orphans):
            x, mm, ri, past, _, _ = orphans[i]
            parts = [orphans[i]]
            if past and i + 1 < len(orphans) and not orphans[i + 1][3] and abs(orphans[i + 1][0] - x) <= tol:
                parts.append(orphans[i + 1])
                i += 1
            i += 1
            total = math.fsum(p[1] for p in parts)
            if not lines:
                self.warnings.append(f"net {P.net}, path {P.index}: {total:.4g} mm of track over regions at "
                                     f"{x:.4f} mm and no line segment on the path: no delay given to it")
                continue
            ref = min(lines, key=lambda m: (max(m.seg.start_mm - x, x - m.seg.end_mm, 0.0), m.index))
            run = _Line(None, -1 - len(runs), ref.z0, 0.0, 0.0, ref.dpm, ref.layer, [x, x], region=ri,
                        at_mm=x)
            for _, p_mm, p_ri, p_past, p_near, p_lay in parts:
                run.give(p_mm, at_start=p_past)
                self._cut(P, p_ri, p_near, run.c_per_m * p_mm * 1e-3, p_mm, p_lay)
            self.assumptions.append(
                f"net {P.net}, path {P.index}: {total:.4g} mm of track over regions at {x:.4f} mm has no "
                f"line segment beside it: a line of its own, at segment {ref.index}'s Z ({ref.z0:.4g} ohm) "
                "and delay per metre, no R_dc")
            runs.append(run)
        out = sorted(lines + runs, key=lambda m: (m.span[0], m.index))
        self.plines[P.index] = out
        return out

    def _cut(self, P: PathInputs, ri: int, near: set, c_f: float, mm: float, layer: str = "") -> None:
        """A line now holds ``mm`` of track over region ``ri`` on ``layer``, next to the region node whose
        items are ``near``, and its capacitance ``c_f``: take it off that node's pad C (count it once;
        shared in proportion to their C if it holds several pads), or, next to a via's node, off the end C
        of the via's pi on that layer's side (a via with no pi, its stub only: no C, said) (:meth:`_pad_cuts`
        applies both, for every path that reaches the region: an arm's track over its parent's via counts
        too); next to a T node, there is no C to take it from."""
        self.region_given_mm += mm
        pads = [d for d in P.discontinuities.discontinuities
                if d.region == ri and d.kind == KIND_PAD and isinstance(d.model, PadCapacitance)
                and set(d.items) & near]
        if KIND_VIA in P.extraction.sections.regions[ri].kinds:
            vias = [d for d in P.discontinuities.discontinuities
                    if d.region == ri and d.kind in (KIND_VIA, KIND_VIA_STUB) and set(d.items) & near]
            keys = list(dict.fromkeys(", ".join(d.items) for d in vias))
            if keys and not pads:          # the via's node (a via in a pad: the pad's C takes it, below)
                for key in keys:           # a via with no pi (its stub only) keeps it unclaimed: said
                    share = 1.0 / len(keys)
                    self.via_cut[(key, layer)] = self.via_cut.get((key, layer), 0.0) + c_f * share
                    self.via_cut_mm[(key, layer)] = self.via_cut_mm.get((key, layer), 0.0) + mm * share
                return
        total = math.fsum(d.model.c_f for d in pads)
        for d in pads:
            share = d.model.c_f / total if total > 0 else 1.0 / len(pads)
            key = ", ".join(d.items)
            self.pad_cut[key] = self.pad_cut.get(key, 0.0) + c_f * share
            self.pad_mm[key] = self.pad_mm.get(key, 0.0) + mm * share

    def _coords(self, P: PathInputs, start: float) -> None:
        self.start_coord[P.index] = start
        c = start
        for m in self.plines[P.index]:
            m.coord = c + 0.5 * m.tau0
            c += m.tau0

    def _node_coord(self, index: int, mm: float) -> float:
        """The delay from the driver along the tree to the point ``mm`` of path ``index`` (s)."""
        return self.start_coord[index] + math.fsum(m.tau0 for m in self.plines[index]
                                                   if m.span[1] <= mm + POSITION_TOL_MM)

    # -------------------------------------------------------------- the short-section decisions
    def _decide_path(self, P: PathInputs, pinned) -> None:
        lines = self.plines.get(P.index, [])
        for m in lines:
            m.reset()
        if self.rise is None:
            return
        t_r, half, short = self.rise, self.merge_share * self.eps, self.rise / RISE_STEPS
        for m in sorted(lines, key=lambda m: (m.tau0, m.index)):
            if m.how != LINE or m.tau >= short or (P.index, m.index) in pinned:
                continue
            alive = [x for x in lines if x.how == LINE]
            i = alive.index(m)
            nbrs = [alive[j] for j in (i - 1, i + 1) if 0 <= j < len(alive) and _touch(alive[j], m)]
            if nbrs:
                best = min(nbrs, key=lambda n: (m.bound_into(n.z0, t_r), n.index))
                m.bound = m.bound_into(best.z0, t_r)
                if m.bound <= half:
                    best.tau += m.tau
                    best.r += m.r
                    best.group += m.group
                    best.merged += [m] + m.merged
                    m.how, m.into = MERGED, best
            elif m.beside:                     # a coupled group only: no single line to merge into
                m.bound = lumped_lc_bound(m.tau, t_r)
                if m.bound <= half:
                    m.how = LUMPED_LC
            elif P.open_end and len(alive) == 1 and not any(x.how == COUPLED for x in lines):
                m.how, m.bound = LUMPED_C, None
            else:
                m.bound = 3.0 * m.tau / t_r
                if m.bound <= half:
                    m.how = DROPPED

    def _contributions(self) -> List[Tuple[float, float, Tuple[int, int], _Line]]:
        """Every merge bound (a merged piece's |Γ| 2τ/t_r against the line it ends up in; a dropped line's
        3τ/t_r, which covers the pieces in it) with its delay from the driver, in that order; in a
        group, with the bounds of its coupled sections (``fixed``)."""
        pts = list(self.fixed)
        for P in self.inputs.paths:
            for L in self.plines.get(P.index, ()):
                if L.how == LINE:
                    pts += [(x.coord, reflection_bound(x.z0, L.z0, x.tau0, self.rise), (P.index, x.index), x)
                            for x in L.merged]
                elif L.how in (DROPPED, LUMPED_LC):
                    pts.append((L.coord, L.bound, (P.index, L.index), L))
        return sorted(pts, key=lambda p: (p[0], p[2]))

    def _window(self, pts) -> Tuple[float, float]:
        """The largest sum of bounds inside a window of t_r (in delay from the driver), and its start.
        ``pts``: in the order of that delay."""
        best, lo = 0.0, 0.0
        at, bounds = [p[0] for p in pts], [p[1] for p in pts]
        for c0 in at:
            tot = math.fsum(bounds[bisect_left(at, c0):bisect_right(at, c0 + self.rise)])
            if tot > best:
                best, lo = tot, c0
        return best, lo

    def _decide(self) -> None:
        """The short-section rule on every path, then the window budget (ruling 3): while the bounds
        inside some window of t_r add up to more than eps/2, the largest contributor there (never an
        electrically short piece: its Z is one cut's estimate) is kept as a line and the rule rerun."""
        while True:
            for P in self.inputs.paths:
                self._decide_path(P, self.pinned)
            if self.rise is None:
                return
            pts = self._contributions()
            self.worst_window, lo = self._window(pts)
            self.contrib = {key: v for _, v, key, _ in pts}
            self.total_bound = math.fsum(v for _, v, _, _ in pts)
            half = self.merge_share * self.eps - self.reserve
            if self.worst_window <= half * (1 + 1e-12):
                return
            cands = [p for p in pts if lo <= p[0] <= lo + self.rise and not p[3].short]
            if not cands:
                self.warnings.append(
                    "the merge bounds of electrically short pieces add up to "
                    f"{100 * self.worst_window:.3g} % of the swing within {self.rise:.3g} s of delay (from "
                    f"{lo:.3g} s), above half the waveform target ({100 * half:.3g} %); they stay merged "
                    "(their impedance is one cut's estimate)")
                return
            _, v, key, _ = max(cands, key=lambda p: (p[1], -p[2][0], -p[2][1]))
            self.pinned[key] = v

    # -------------------------------------------------------------- per path: emit
    def path(self, P: PathInputs, start: str, gmaps: Dict[int, Dict[int, str]]):
        ex, disc = P.extraction, P.discontinuities
        lines = self.plines.get(P.index, [])
        by_seg = {m.index: m for m in lines if m.seg is not None}
        runs = [m for m in lines if m.seg is None]
        gmap: Dict[int, str] = {P.path.nodes[0]: start}
        gmaps[P.index] = gmap
        regions = ex.sections.regions
        items: List[Tuple[float, int, str, int]] = [(r.start_mm, 0, "region", i)
                                                    for i, r in enumerate(regions)]
        items += [(s.start_mm, 1, "line", k) for k, s in enumerate(ex.segments)]
        items += [(m.at_mm, -1, "run", j) for j, m in enumerate(runs)]
        items.sort()
        slots = sorted((d for d in disc.discontinuities if d.kind == KIND_SLOT), key=lambda d: d.start_mm)
        cur, pos = start, 0.0
        tag = f"{P.net}/{P.index}"
        for at, _, kind, i in items:
            if abs(at - pos) > POSITION_TOL_MM:
                self.issue(NO_LINE_MODEL, f"net {P.net}, path {P.index}: the sections and regions "
                           f"do not tile the path at {pos:.6f} mm (next starts at {at:.6f} mm)",
                           ())
            while slots and slots[0].start_mm <= at + POSITION_TOL_MM:
                cur = self._slot(P, slots.pop(0), cur, tag, at)
            if kind == "region":
                cur = self._region(P, i, regions[i], cur, gmap, tag)
                pos = regions[i].end_mm
            elif kind == "run":
                cur = self._line(P, runs[i], cur, tag)
            else:
                s = ex.segments[i]
                m = by_seg.get(i)
                if m is not None:
                    cur = self._line(P, m, cur, tag)
                pos = s.end_mm
        for d in slots:
            cur = self._slot(P, d, cur, tag, pos)
        gmap.setdefault(P.path.nodes[-1], cur)
        for d in disc.discontinuities:
            unplaced = d.kind == KIND_REFERENCE_CHANGE and d.region is None
            if d.kind in (KIND_NOTCH, KIND_PLANE_SPLIT) or unplaced:
                what = d.kind.replace("_", " ")
                self.warnings.append(f"net {P.net}, path {P.index}: {what} at {d.start_mm:.3f} to "
                                     f"{d.end_mm:.3f} mm: no model in 0.6 (the references joined as one "
                                     "ideal 0 V)")

    def _line(self, P: PathInputs, m: _Line, cur: str, tag: str) -> str:
        key = (P.index, m.index)
        if m.seg is not None:
            s = m.seg
            start, end = s.start_mm, s.end_mm
            own = s.extraction.delay_s_per_m * s.length_mm * 1e-3
            what = f"segment {m.index} ({start:.4f} to {end:.4f} mm"
        else:
            start, end = m.span
            own = 0.0
            what = f"region track ({start:.4f} to {end:.4f} mm"
        budget = self.pinned.get(key, self.contrib.get(key))
        base = dict(path=P.index, segment=m.index, net=P.net, start_mm=start, end_mm=end, layer=m.layer,
                    z0_ohm=m.z0, delay_s=own, r_dc_ohm=m.r0,
                    bound_pct_of_swing=None if m.bound is None else 100.0 * m.bound,
                    region_track_mm=m.region_mm, region_delay_s=m.region_tau, region=m.region,
                    budget_pct_of_swing=None if budget is None else 100.0 * budget,
                    delay_from_driver_s=m.coord, kept_by_budget=key in self.pinned,
                    electrically_short=m.short)
        prefix = f"{tag}.{m.index}" if m.index >= 0 else f"{tag}.t{-m.index}"
        short = None if self.rise is None else self.rise / RISE_STEPS
        if m.how == MERGED:
            self.assumptions.append(
                f"net {P.net}, {what}, delay {m.tau0:.3g} s < t_r/{RISE_STEPS:g} = {short:.3g} s) merged "
                f"into segment {m.into.index}"
                + (f" (and with it into segment {m.final().index})" if m.final() is not m.into else "")
                + f": its delay and R_dc added there, its impedance step ({m.z0:.4g} ohm against "
                f"{m.into.z0:.4g} ohm) neglected; reflection bound {100 * m.bound:.3g} % of the swing")
            self.sections.append(SectionModel(**base, how=MERGED, into=m.final().index, nodes=(cur, cur)))
            return cur
        if m.how == DROPPED:
            els: Tuple[str, ...] = ()
            end_node = cur
            if m.r > 0.0:
                end_node = self.fresh(f"{tag}.n")
                el = Resistor(f"rdc:{prefix}", cur, end_node, m.r)
                self.elements.append(el)
                els = (el.name,)
            self.assumptions.append(
                f"net {P.net}, {what}, delay {m.tau:.3g} s < t_r/{RISE_STEPS:g} = {short:.3g} s, no line "
                f"beside it to merge into) dropped: its ends joined through its R_dc {m.r:.3g} ohm, its "
                "delay and impedance neglected; bound (2|G| + 1) tau/t_r <= 3 tau/t_r = "
                f"{100 * m.bound:.3g} % of the swing")
            self.sections.append(SectionModel(**base, how=DROPPED, line_delay_s=m.tau, line_r_dc_ohm=m.r,
                                              elements=els, nodes=(cur, end_node)))
            return end_node
        if m.how == COUPLED:
            return self._coupled(P, m, cur, tag, base)
        if m.how == LUMPED_LC:
            l_h, c_f = (math.fsum(tau * z for z, tau in m.group), math.fsum(tau / z for z, tau in m.group))
            end_node, els = self._lc(f"{prefix}", cur, tag, l_h, c_f, m.r)
            self.lumped.append(LumpedModel("line_lc", what + ")", P.index, els, (cur, end_node),
                                           {"l_h": l_h, "c_f": c_f, "delay_s": m.tau}))
            self.sections.append(SectionModel(**base, how=LUMPED_LC, line_delay_s=m.tau, line_r_dc_ohm=m.r,
                                              elements=els, nodes=(cur, end_node)))
            return end_node
        if m.how == LUMPED_C:
            c = math.fsum(tau / z for z, tau in m.group)
            el = Capacitor(f"cline:{prefix}", cur, GROUND, c)
            self.elements.append(el)
            self.assumptions.append(
                f"net {P.net}, {what}): the only line of an open stub, delay {m.tau:.3g} s < "
                f"t_r/{RISE_STEPS:g}: a lumped C = sum of tau/Z = {c:.4g} F at its root (theta = 2 pi 0.35 "
                f"tau/(0.8 t_r) = {2 * math.pi * KNEE * m.tau / (EDGE_10_90_OF_RAMP * self.rise):.3g} rad)")
            self.lumped.append(LumpedModel("line_c", f"segment {m.index}", P.index, (el.name,), (cur,),
                                           {"c_f": c, "delay_s": m.tau, "z0_ohm": m.z0}))
            self.sections.append(SectionModel(**base, how=LUMPED_C, line_delay_s=m.tau, elements=(el.name,),
                                              nodes=(cur, cur)))
            return cur
        n = n_subsections(m.r / (2.0 * m.z0), self.eps)
        if short is not None:
            cap = max(1, int(math.floor(m.tau / short * (1 + 1e-12)))) if m.tau >= short else 1
            if n > cap:
                self.warnings.append(
                    f"net {P.net}, {what}): {n} R_dc subsections are needed for the waveform target but its "
                    f"delay {m.tau:.3g} s allows {cap} pieces of at least t_r/{RISE_STEPS:g}: x/N = "
                    f"{m.r / (2 * m.z0) / cap:.3g}, x^2/(2N) = {(m.r / (2 * m.z0)) ** 2 / (2 * cap):.3g}")
                n = cap
        end_node = self.fresh(f"{tag}.n")
        nodes, elements = lossy_line(prefix, cur, end_node, z0_ohm=m.z0, delay_s=m.tau, r_ohm=m.r, n=n)
        for x in nodes:
            self.node(x)
        self.elements.extend(elements)
        if key in self.pinned:
            self.assumptions.append(
                f"net {P.net}, {what}, delay {m.tau0:.3g} s): kept as a line by the window budget (its merge "
                f"bound {100 * self.pinned[key]:.3g} % of the swing was the largest inside a window of t_r "
                f"whose bounds passed {100 * self.merge_share * self.eps:.3g} %)")
        elif m.bound is not None:
            self.assumptions.append(
                f"net {P.net}, {what}): delay {m.tau:.3g} s < t_r/{RISE_STEPS:g} kept as a line (reflection "
                f"bound {100 * m.bound:.3g} % of the swing > {100 * self.merge_share * self.eps:.3g} %): one "
                "of the circuit's short lines (rule B's start step sees it)")
        if m.short:
            self.warnings.append(f"net {P.net}, {what}): electrically short (one cut, its variation not "
                                 "measured) but kept as a line: its impedance is that cut's estimate")
        self.sections.append(SectionModel(**base, how=LINE, n_subsections=n, line_delay_s=m.tau,
                                          line_r_dc_ohm=m.r, elements=tuple(e.name for e in elements),
                                          nodes=(cur, end_node)))
        return end_node

    def _coupled(self, P: PathInputs, m: _Line, cur: str, tag: str, base: dict) -> str:
        """A conductor of a coupled section: a group's builder places it (``build_group.py``)."""
        raise NotImplementedError("a coupled stretch outside a group")

    def _lc(self, prefix: str, cur: str, tag: str, l_h: float, c_f: float,
            r_ohm: float = 0.0) -> Tuple[str, Tuple[str, ...]]:
        """A short piece as its R_dc and a C/2-L-C/2 pi from ``cur``: (its end node, the elements' names)."""
        els: List[object] = []
        if r_ohm > 0.0:
            mid = self.fresh(f"{tag}.n")
            els.append(Resistor(f"rdc:{prefix}", cur, mid, r_ohm))
            cur = mid
        end = self.fresh(f"{tag}.n")
        els += [Capacitor(f"cline:{prefix}.a", cur, GROUND, 0.5 * c_f),
                Inductor(f"lline:{prefix}", cur, end, l_h),
                Capacitor(f"cline:{prefix}.b", end, GROUND, 0.5 * c_f)]
        self.elements.extend(els)
        return end, tuple(e.name for e in els)

    def _slot(self, P: PathInputs, d: Discontinuity, cur: str, tag: str, at: float) -> str:
        m = d.model
        if not isinstance(m, SlotInductance):
            self.warnings.append(f"net {P.net}, path {P.index}: slot at {d.start_mm:.3f} mm: no model "
                                 "(its inductance is not counted)")
            return cur
        if m.l_h <= 0.0:
            return cur
        if abs(at - d.start_mm) > POSITION_TOL_MM:
            self.warnings.append(f"net {P.net}, path {P.index}: slot L placed at {at:.4f} mm, the next "
                                 f"section boundary after the gap's start at {d.start_mm:.4f} mm")
        end = self.fresh(f"{tag}.slot")
        name = f"lslot:{tag}.{len(self.lumped)}"
        self.elements.append(Inductor(name, cur, end, m.l_h))
        self.lumped.append(LumpedModel("slot", ", ".join(d.items) or f"slot at {d.start_mm:.3f} mm", P.index,
                                       (name,), (cur, end),
                                       {"l_h": m.l_h, "slot_length_mm": m.slot_length_mm}))
        return end

    def _region(self, P: PathInputs, ri: int, region: Region, cur: str, gmap: Dict[int, str],
                tag: str) -> str:
        g, disc = P.graph, P.discontinuities
        mine = [d for d in disc.discontinuities if d.region == ri]
        skip = P.skip_region == ri
        via = next((d for d in mine if d.kind == KIND_VIA), None)
        left = right = cur
        entry = exit_ = None
        if via is not None and not skip:
            entry, exit_ = via.layers[0], via.layers[-1]
            if isinstance(via.model, ViaModel):
                right = self.fresh(f"{tag}.via")
                vm = via.model
                item = ", ".join(via.items)
                names = (f"cvia:{tag}:{item}.a", f"lvia:{tag}:{item}", f"cvia:{tag}:{item}.b")
                self._vias.append((len(self.elements), len(self.lumped), item, entry, exit_, P.net))
                self.elements += [Capacitor(names[0], left, GROUND, vm.c_end_f),
                                  Inductor(names[1], left, right, vm.l_h),
                                  Capacitor(names[2], right, GROUND, vm.c_end_f)]
                self.lumped.append(LumpedModel("via", item, P.index, names, (left, right),
                                               {"l_h": vm.l_h, "c_f": vm.c_f, "c_end_f": vm.c_end_f,
                                                "length_mm": vm.length_mm}))

        def side(layer: str, copper: bool = True) -> str:
            """The pi node of copper on ``layer``; ``copper`` False: a node with no copper of its own there
            (the barrel's own node on an inner layer): mapped the same way, without the warning."""
            if entry is None or left == right:
                return left
            if layer == entry:
                return left
            if layer == exit_:
                return right
            order = self.inputs.layer_order
            if layer in order and entry in order and exit_ in order:
                k, ka, kb = order.index(layer), order.index(entry), order.index(exit_)
                if copper:
                    self.warnings.append(f"net {P.net}, path {P.index}: copper on {layer} joined at the "
                                         f"{entry if abs(k - ka) <= abs(k - kb) else exit_} end of via "
                                         f"{', '.join(via.items)}'s pi model (it has two nodes)")
                return left if abs(k - ka) <= abs(k - kb) else right
            return left

        for n in region.nodes:
            node = g.nodes[n]
            own = node.kind == PAD or any(e.kind != "via" for e in g.incident(n))   # not only barrels
            gmap.setdefault(n, side(node.layer, own))
            if node.kind == PAD and node.ref:
                self.pin_nodes.setdefault(f"{node.ref}.{node.pin}", side(node.layer))
        if skip:
            return right
        for d in mine:
            if d.kind == KIND_PAD:
                if isinstance(d.model, PadCapacitance):
                    at = side(d.layers[0])
                    key = ", ".join(d.items)
                    name = f"cpad:{tag}:{key}"
                    self._pads.append((len(self.elements), len(self.lumped), key))
                    self.elements.append(Capacitor(name, at, GROUND, d.model.c_f))
                    self.lumped.append(LumpedModel("pad", key, P.index, (name,), (at,), {"c_f": d.model.c_f}))
                else:
                    self.warnings.append(f"net {P.net}, path {P.index}: pad {', '.join(d.items)}: no model "
                                         "(its capacitance is not counted)")
            elif d.kind == KIND_VIA_STUB:
                if not isinstance(d.model, ViaStub):
                    continue                                   # its warning is the discontinuity's
                at = side(d.layers[0])
                st = d.model
                key = f"{tag}:{', '.join(d.items)}.{d.layers[-1]}"
                if self.rise is not None and st.delay_s < self.rise / RISE_STEPS:
                    name = f"cstub:{key}"
                    self.elements.append(Capacitor(name, at, GROUND, st.c_f))
                    self.lumped.append(LumpedModel("via_stub", ", ".join(d.items), P.index, (name,), (at,),
                                                   {"c_f": st.c_f, "delay_s": st.delay_s,
                                                    "z0_ohm": st.z0_ohm}))
                    self.assumptions.append(f"net {P.net}: via {', '.join(d.items)} stub to {d.layers[-1]} "
                                            f"(delay {st.delay_s:.3g} s < t_r/{RISE_STEPS:g}): a lumped "
                                            f"C = tau/Z = {st.c_f:.4g} F")
                else:
                    end = self.fresh(f"{tag}.stub")
                    name = f"stub:{key}"
                    self.elements.append(TLine(name, at, end, st.z0_ohm, st.delay_s))
                    self.lumped.append(LumpedModel("via_stub", ", ".join(d.items), P.index, (name,),
                                                   (at, end), {"z0_ohm": st.z0_ohm, "delay_s": st.delay_s}))
            elif d.kind == KIND_VIA and not isinstance(d.model, ViaModel):
                self.warnings.append(f"net {P.net}, path {P.index}: via {', '.join(d.items)}: no model, its "
                                     "two ends joined (its L and C are not counted)")
            elif d.kind in (KIND_REFERENCE_CHANGE, KIND_PLANE_SPLIT, KIND_NOTCH):
                self.warnings.append(f"net {P.net}, path {P.index}: {d.kind.replace('_', ' ')} at "
                                     f"{', '.join(d.items) or f'{d.start_mm:.3f} mm'}: no model in 0.6 (the "
                                     "references joined as one ideal 0 V)")
            elif d.kind == KIND_COPPER:
                pass                                           # its warning is the discontinuity's
        return right

    def _via_side(self, layer: str, entry: str, exit_: str) -> str:
        """The end of a via's pi ("a": entry, "b": exit) that track on ``layer`` joins: its own layer's,
        else the nearer in the stackup (as :meth:`_region` joins copper to the pi)."""
        if layer == entry:
            return "a"
        if layer == exit_:
            return "b"
        order = self.inputs.layer_order
        if layer in order and entry in order and exit_ in order:
            k, ka, kb = order.index(layer), order.index(entry), order.index(exit_)
            return "a" if abs(k - ka) <= abs(k - kb) else "b"
        return "a"

    def _pad_cuts(self) -> None:
        """Each pad's C, and each end C of a via's pi, less the line's C' over the track on it (from every
        path that reaches it), floored at 0 (a C at 0 has no element)."""
        drop = set()
        claimed = set()
        for ei, li, key, entry, exit_, net in self._vias:
            lm = self.lumped[li]
            cut = {"a": 0.0, "b": 0.0}
            mm = {"a": 0.0, "b": 0.0}
            for (k, layer), c in self.via_cut.items():
                if k == key:
                    side = self._via_side(layer, entry, exit_)
                    cut[side] += c
                    mm[side] += self.via_cut_mm[(k, layer)]
                    claimed.add((k, layer))
            values = dict(lm.values)
            kept = list(lm.elements)
            for side, idx in (("a", ei), ("b", ei + 2)):
                cap = self.elements[idx]
                c = max(0.0, cap.c_f - cut[side])
                values.update({f"c_end_{side}_f": c, f"c_track_{side}_f": cut[side],
                               f"track_{side}_mm": mm[side]})
                if c > 0.0:
                    self.elements[idx] = Capacitor(cap.name, cap.a, cap.b, c)
                else:
                    drop.add(idx)
                    kept.remove(cap.name)
                    self.warnings.append(f"net {net}: via {key}: the track over its "
                                         f"{entry if side == 'a' else exit_} side holds {cut[side]:.4g} F "
                                         f"(C' x {mm[side]:.4g} mm), at least its end C {cap.c_f:.4g} F: "
                                         "that C floored at 0")
            self.lumped[li] = LumpedModel(lm.kind, lm.item, lm.path, tuple(kept), lm.nodes, values)
        for (key, layer), c in sorted(self.via_cut.items()):
            if (key, layer) not in claimed:
                self.assumptions.append(
                    f"via {key}: {self.via_cut_mm[(key, layer)]:.4g} mm of track over it on {layer} keeps "
                    "its delay; it has no pi (no model, or passed on one layer: its stub only), so its C' x "
                    f"that length ({c:.4g} F) is taken from no lumped C (as at a T)")
        for ei, li, key in self._pads:
            cap = self.elements[ei]
            cut, mm = self.pad_cut.get(key, 0.0), self.pad_mm.get(key, 0.0)
            c = max(0.0, cap.c_f - cut)
            lm = self.lumped[li]
            values = {"c_f": c, "c_model_f": cap.c_f, "c_track_f": cut, "track_mm": mm}
            if c > 0.0:
                self.elements[ei] = Capacitor(cap.name, cap.a, cap.b, c)
                self.lumped[li] = LumpedModel(lm.kind, lm.item, lm.path, lm.elements, lm.nodes, values)
            else:
                drop.add(ei)
                self.lumped[li] = LumpedModel(lm.kind, lm.item, lm.path, (), lm.nodes, values)
                self.warnings.append(f"pad {key}: the track over it holds {cut:.4g} F (C' x {mm:.4g} mm), at "
                                     f"least its C {cap.c_f:.4g} F: its C floored at 0")
        if drop:
            self.elements = [e for k, e in enumerate(self.elements) if k not in drop]

    # -------------------------------------------------------------- the whole channel
    def run(self) -> Tuple[Optional[Circuit], Dict[str, str], Dict[str, str], List[Subcircuit]]:
        self.layout()
        self._decide()
        probes, balls, subs = self.emit()
        self._check_pairs()
        if self.issues:
            return None, probes, balls, subs
        try:
            circuit = assemble(self.nodes, self.elements + subs,
                               tuple(dict.fromkeys(list(probes.values()) + list(balls.values()))))
        except CircuitError as err:
            self.issue(INVALID_CIRCUIT, f"the built circuit is invalid: {err}", ())
            return None, probes, balls, subs
        return circuit, probes, balls, subs

    def layout(self) -> None:
        """Every path's line pieces and their delays from the driver (before any merge decision)."""
        inp = self.inputs
        series_far = {p.pins[1]: p for p in inp.series_parts}
        pin_coord: Dict[str, float] = {}
        for P in inp.paths:                    # the line pieces and their delays from the driver
            self._pieces(P)
            start = 0.0
            if P.parent is not None and P.attach_node in self.pos.get(P.parent, {}):
                start = self._node_coord(P.parent, self.pos[P.parent][P.attach_node])
            elif P.entry_pin in series_far:
                start = pin_coord.get(series_far[P.entry_pin].pins[0], 0.0)
            self._coords(P, start)
            for reg in P.extraction.sections.regions:
                for n in reg.nodes:
                    node = P.graph.nodes[n]
                    if node.kind == PAD and node.ref and n in self.pos[P.index]:
                        pin_coord.setdefault(f"{node.ref}.{node.pin}",
                                             self._node_coord(P.index, self.pos[P.index][n]))

    def emit(self) -> Tuple[Dict[str, str], Dict[str, str], List[Subcircuit]]:
        """The nodes and elements of the decided pieces, regions, parts and ends: (probes: pin -> node,
        receiver pin -> its pad node, the ends' Subcircuits)."""
        inp = self.inputs
        series_far = {p.pins[1]: p for p in inp.series_parts}
        gmaps: Dict[int, Dict[int, str]] = {}
        for P in inp.paths:
            if P.parent is not None:
                start = gmaps.get(P.parent, {}).get(P.attach_node)
                if start is None:
                    self.issue(NOT_REACHED, f"net {P.net}, path {P.index}: the node its arm "
                               f"leaves from is not on path {P.parent}'s circuit", ())
                    continue
            elif (P.entry_pin in series_far and series_far[P.entry_pin].element == "R"
                  and series_far[P.entry_pin].value == 0.0
                  and series_far[P.entry_pin].pins[0] in self.pin_nodes):
                start = self.pin_nodes[series_far[P.entry_pin].pins[0]]           # a 0 ohm part: one node
            else:
                start = self.node(P.entry_pin)
            if P.entry_pin is not None:
                self.pin_nodes.setdefault(P.entry_pin, start)
            self.path(P, start, gmaps)
        self._pad_cuts()
        for p in inp.series_parts:
            a, b = (self.pin_nodes.get(x) for x in p.pins)
            if a is None or b is None:
                self.issue(NOT_REACHED, f"series part {p.ref}: its pads are not both on the "
                           "circuit", (p.ref,))
                continue
            if a == b:
                self.lumped.append(LumpedModel("part", p.ref, None, (), (a,), {"r_ohm": 0.0}))
                continue
            name = f"part:{self.owner}{p.ref}"
            el = Resistor(name, a, b, p.value) if p.element == "R" else Inductor(name, a, b, p.value)
            self.elements.append(el)
            self.lumped.append(LumpedModel("part", p.ref, None, (name,), (a, b),
                                           {"r_ohm" if p.element == "R" else "l_h": p.value}))
        rails: Dict[str, str] = {}
        for p in inp.shunt_parts:
            a = self.pin_nodes.get(p.pins[0])
            if a is None:
                self.issue(NOT_REACHED, f"shunt part {p.ref}: its pad {p.pins[0]} is not on the "
                           "circuit", (p.ref,))
                continue
            b = GROUND
            if p.rail_v is not None:
                if p.other_net not in rails:
                    rails[p.other_net] = self.node(f"rail:{self.owner}{p.other_net}")
                    src = VoltageSource(f"vrail:{self.owner}{p.other_net}", rails[p.other_net], GROUND,
                                        Dc(p.rail_v))
                    self.elements.append(src)
                    self.lumped.append(LumpedModel("rail", p.other_net, None, (src.name,),
                                                   (rails[p.other_net],), {"rail_v": p.rail_v}))
                b = rails[p.other_net]
            name = f"part:{self.owner}{p.ref}"
            cls = {"R": Resistor, "L": Inductor, "C": Capacitor}[p.element]
            self.elements.append(cls(name, a, b, p.value))
            key = {"R": "r_ohm", "L": "l_h", "C": "c_f"}[p.element]
            self.lumped.append(LumpedModel("part", p.ref, None, (name,), (a, b), {key: p.value}))
        probes: Dict[str, str] = {}
        balls: Dict[str, str] = {}
        subs: List[Subcircuit] = []
        drv = self.pin_nodes.get(inp.driver_pin)
        if self.ends.driver.pin != inp.driver_pin:
            self.issue(END_MODEL, f"the driver model is for {self.ends.driver.pin}, the channel's "
                       f"driver is {inp.driver_pin}", (self.ends.driver.pin,))
        elif drv is None:
            self.issue(NOT_REACHED, f"driver {inp.driver_pin} is not on the circuit",
                       (inp.driver_pin,))
        else:
            sub = self._end(self.ends.driver, f"drv.{inp.driver_pin}", drv)
            if sub is not None:
                subs.append(sub)
                probes[inp.driver_pin] = drv
        models = {e.pin: e for e in self.ends.receivers}
        for pin in inp.receiver_pins:
            node = self.pin_nodes.get(pin)
            if pin not in models:
                self.issue(END_MODEL, f"receiver {pin} has no model", (pin,))
            elif node is None:
                self.issue(NOT_REACHED, f"receiver {pin} is not on the circuit", (pin,))
            else:
                sub = self._end(models[pin], f"rx.{pin}", node)
                if sub is not None:
                    subs.append(sub)
                    probes[pin] = die_node(sub)
                    balls[pin] = node
        for pin in models:
            if pin not in inp.receiver_pins:
                self.issue(END_MODEL, f"a receiver model is given for {pin}, which is not a "
                           "receiver of the channel", (pin,))
        for pin in inp.observe_pins:
            node = self.pin_nodes.get(pin)
            if node is None:
                self.issue(NOT_REACHED, f"observe pin {pin} is not on the circuit", (pin,))
            else:
                probes.setdefault(pin, node)
        return probes, balls, subs

    def _end(self, end: ChannelEnd, name: str, node: str) -> Optional[Subcircuit]:
        try:
            sub = end.model(name, node)
        except (ValueError, RuntimeError) as err:
            self.issue(END_MODEL, f"{end.pin}: its model could not be built ({err})", (end.pin,))
            return None
        if not isinstance(sub, Subcircuit) or tuple(sub.ports) != (node,):
            self.issue(END_MODEL, f"{end.pin}: its model must be a Subcircuit with the one port "
                       f"{node!r}", (end.pin,))
            return None
        return sub

    def _check_pairs(self):
        seen: Dict[frozenset, str] = {}
        for e in self.elements:
            if isinstance(e, TLine):
                key = frozenset((e.p1, e.p2))
                if key in seen:
                    self.issue(COUNTED_TWICE, f"lines {seen[key]} and {e.name} join the same "
                               "nodes (the engine refuses two lines between one node pair)",
                               (seen[key], e.name))
                seen[key] = e.name


def build_channel(inputs: ChannelInputs, *, ends: ChannelEnds, copper_temp_c: float = 20.0,
                  waveform_error_pct_of_swing: float = 1.0, merge: bool = True) -> BuiltChannel:
    """The channel ``inputs`` (:func:`channel_inputs`) as a circuit with the driver and receivers of
    ``ends``. ``ends.rise_s`` (the driver's 0-100 % ramp time t_r) None: every section a line; given:
    the short-section rule and the window budget (module docstring), decided from t_r and the budget
    alone. No step is chosen here: Task 2.2's ``start_step`` applies rule B to the returned circuit
    (``shortest_line_delay_s`` is what it sees). ``copper_temp_c``: the copper temperature for R_dc
    (°C); ``waveform_error_pct_of_swing``: the waveform target (A3), ε = it / 100. ``merge`` False: no
    short section is dropped or merged into a neighbour of another Z, so each keeps its own Z0 (to compare
    circuits whose sections differ: a merge would drop the difference). Channel problems are issues of the
    result (``circuit`` None), never exceptions; :class:`BuildError` for unusable
    arguments."""
    target = waveform_error_pct_of_swing
    if not (isinstance(target, (int, float)) and math.isfinite(target) and 0 < target < 100):
        raise BuildError("waveform_error_pct_of_swing must be above 0 and below 100 (as channel_inputs "
                         f"takes it), not {waveform_error_pct_of_swing!r}")
    if not (isinstance(copper_temp_c, (int, float)) and math.isfinite(copper_temp_c)):
        raise BuildError(f"copper_temp_c must be a finite temperature, not {copper_temp_c!r}")
    rise = ends.rise_s
    if rise is not None and not (isinstance(rise, (int, float)) and math.isfinite(rise) and rise > 0):
        raise BuildError(f"ends.rise_s must be the driver's 0-100 % ramp time (> 0 s) or None, not {rise!r}")
    eps = waveform_error_pct_of_swing / 100.0
    if inputs.blocked:
        return BuiltChannel(None, {}, {}, {}, (), (), None, None, rise, eps, 0.0, (),
                            tuple(inputs.assumptions), tuple(inputs.warnings), tuple(inputs.issues))
    b = _Builder(inputs, ends, float(copper_temp_c), eps, MERGE_SHARE if merge else 0.0)
    circuit, probes, balls, subs = b.run()
    lines = [e for e in b.elements if isinstance(e, TLine)]
    shortest = min(lines, key=lambda e: (e.delay_s, e.name)) if lines else None
    assumptions, warnings = _texts(b, target, subs)
    return BuiltChannel(circuit, probes, balls, dict(b.pin_nodes), tuple(b.sections), tuple(b.lumped),
                        None if shortest is None else shortest.delay_s,
                        None if shortest is None else shortest.name, rise, eps, 100.0 * b.worst_window,
                        tuple(subs), assumptions, warnings, tuple(b.issues))


def _texts(b: _Builder, target: float, subs: Sequence[Subcircuit]) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """(the assumptions, the warnings) of the channel ``b`` built, for the waveform target ``target`` (% of
    the swing): its inputs', its own, its extraction's and its ends' (``subs``)."""
    inputs, rise, eps = b.inputs, b.rise, b.eps
    warnings = list(inputs.warnings) + list(b.warnings)
    if inputs.t_r_s is not None and rise is not None and rise < inputs.t_r_s * (1 - 1e-12):
        warnings.append(f"the edge t_r = {rise:.4g} s is faster than the {inputs.t_r_s:.4g} s the extraction "
                        "judged electrically short pieces with: some may not be short at this edge")
    if inputs.t_r_s is not None and target < inputs.waveform_error_pct_of_swing * (1 - 1e-12):
        warnings.append(f"the waveform target {target:g} % is tighter than the "
                        f"{inputs.waveform_error_pct_of_swing:g} % the extraction judged electrically short "
                        "pieces with")
    seen = set()
    extra: List[str] = []
    for P in inputs.paths:
        for text in list(P.extraction.assumptions) + list(P.discontinuities.assumptions):
            if text not in seen:
                seen.add(text)
                extra.append(text)
        for w in list(P.extraction.warnings) + list(P.discontinuities.warnings):
            warnings.append(f"net {P.net}, path {P.index}: {w}")
    own = list(ASSUMPTIONS) + [
        f"R_dc at {b.temp_c:g} degC: rho = {b.rho:.6g} ohm m (the stackup's resistivity and temperature "
        "coefficient)",
        f"track over pad, via, T and other regions: {b.region_given_mm:.4g} mm in all, given its delay at "
        "the adjacent line's L' and C' (split at each region's node: the centre line is conserved), no R_dc; "
        "each pad's C, and each via pi's end C on that track's side, less that track's C'",
        f"track over via regions: {b.via_mm:.4g} mm of it (the via pi keeps its barrel: L and C/2 at each "
        "end, each end less the track's C' on its side)"]
    if rise is not None:
        own.append(f"short sections (delay < t_r/{RISE_STEPS:g} = {rise / RISE_STEPS:.4g} s; t_r = "
                   f"{rise:.4g} s, the 0-100 % ramp; eps {eps:g}): merged when |G| x 2 tau/t_r <= eps/2 "
                   "(ruling Q13 (a)), else kept as lines; with no line beside it to merge into, an open "
                   "stub's only line is a lumped C = tau/Z and another is dropped when 3 tau/t_r <= eps/2; "
                   "via stubs shorter than t_r/20 are lumped C = tau/Z")
        own.append("merge budget: the merge bounds inside any window of t_r (in delay from the driver "
                   f"along the tree) add up to <= eps/2 (ruling 3): {len(b.pinned)} line(s) kept by it; the "
                   f"largest window sum is {100 * b.worst_window:.3g} % of the swing "
                   f"({100 * b.total_bound:.3g} % over the whole channel)")
    for s in subs:
        own += [f"{s.name} ({s.kind}): {a}" for a in s.assumptions]
        warnings += [f"{s.name} ({s.kind}): {w}" for w in s.warnings]
    return (tuple(dict.fromkeys(own + list(inputs.assumptions) + b.assumptions + extra)),
            tuple(dict.fromkeys(warnings)))


__all__ = [
    "ASSUMPTIONS", "BuildError", "BuildIssue", "BuiltChannel", "ChannelEnd", "ChannelEnds", "ChannelInputs",
    "DROPPED", "HOWS", "ISSUE_KINDS", "LINE", "LUMPED_C", "LumpedModel", "MERGED", "PartInputs", "PathInputs",
    "RISE_STEPS", "SectionModel", "build_channel", "channel_inputs", "die_node", "lossy_line",
    "n_subsections", "reflection_bound",
]

