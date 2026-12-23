"""The circuit of a group of coupled channels (0.7.0): every member's own line, vias, pads, parts and ends as
in ``build.py``, with the coupled stretches as N-conductor lines (``circuit.MTL``).

Cutting. Each member's line segments are cut at its spans of the coupled sections. A stretch inside a span
is a conductor of that section and nothing else; every other stretch, region and part is built by
``build.py``'s own builder. So no track is counted twice. The track over a pad, via or T region beside a
coupled stretch is not coupled: it stays a single line of its own at the member's Z and delay per metre (in
``build.py`` it lengthens the segment beside it). A member whose span is longer than the coupled length keeps
the rest as a single line, half at each end of the coupled piece, so its delay and the skew are kept.

Chains. Sections with the same members, on the same paths, that meet end to end for every member (with no slot
between them) form a chain; its pieces, in the first member's direction, are the units below.

Short coupled sections (fastest modal delay below t_r/20, t_r the shortest edge of the group: every member
carries the others' edges). Shortest first, a short unit is joined to a neighbour of its chain: the L and C
matrices per metre become the length-weighted mean over the joined length, so the sums of L x length and
C x length, mutual terms included, do not change. From a neighbour longer than needed only a slice is taken
(the joined unit is then t_r/20 long): the mean over a long neighbour would spread the coupling in time.

Bound of a joined unit. Its pieces reflect G_i 2 tau_i/t_r each, to first order, for as long as the ramp is
over them, G_i = (Zi - Zu)(Zi + Zu)^-1 with the characteristic impedance matrices of the piece and of the unit
(the matrix form of ``build.py``'s |G| 2 tau/t_r). Around their mean these nearly cancel: with S_k the sum of
the first k, the error is S_k while the ramp's front crosses the unit, S_n (second order) while the ramp is
over all of it, S_n - S_k while its tail does. So the bound is 2 e + r, e the largest ||S_k|| and r = ||S_n||
(||.|| the largest row sum), and must stay within eps/2, else the unit is not joined.

No coupled section is dropped. One that cannot be joined becomes, when tau/t_r <= eps/2 (tau its slowest modal
delay), a lumped section: C/2 at each end (to 0 V and between the conductors) and coupled inductors with the
whole L matrix. (At the corners of an ideal ramp such a piece rings for about its own delay: within the bound,
but it can be a visible share of that piece's own small noise; a smooth edge does not show it.) Else it stays
a line, and rule B's step follows it. Short single pieces beside a coupled stretch follow the same rule as a
C/2-L-C/2 pi (``build.lumped_lc_bound``); other single pieces follow ``build.py``'s.

Budget. For each member, the bounds inside any window of t_r (in delay from its driver) add up to at most
eps/2, coupled and single pieces together: every r and every lumped piece's bound in the window, and once 2 e
of the worst unit (a ramp has one front and one tail). The coupled ones are settled first (the largest
contributor stays a line until they fit), then each member's own short sections take what is left.

Resistance. Each conductor has its member's R_dc over its span, in series, in N equal parts, one before each
of N equal pieces of the line; N is ``build.n_subsections`` of the conductor that needs the most.

Matrices follow ``coupled.py``'s convention; between coupled and single stretches the self terms differ at
second order in the coupling."""

from __future__ import annotations

import copy
import heapq
import math
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from coppernicus.engine.si import mtl as _mtl
from coppernicus.engine.si.build import (
    ASSUMPTIONS,
    COUNTED_TWICE,
    COUPLED,
    INVALID_CIRCUIT,
    LINE,
    LUMPED_LC,
    MERGE_SHARE,
    MERGED,
    NETS,
    NO_LINE_MODEL,
    NOT_REACHED,
    POSITION_TOL_MM,
    RISE_STEPS,
    ZERO_SHUNT,
    BuildError,
    BuildIssue,
    ChannelEnds,
    ChannelInputs,
    LumpedModel,
    PartInputs,
    PathInputs,
    SectionModel,
    _Builder,
    _Line,
    _texts,
    lumped_lc_bound,
    n_subsections,
)
from coppernicus.engine.si.circuit import (
    GROUND,
    MTL,
    Capacitor,
    Circuit,
    CircuitError,
    CoupledInductors,
    Inductor,
    Resistor,
    Subcircuit,
    TLine,
    assemble,
    mtl_matrix_problems,
)
from coppernicus.engine.si.coupled import CoupledGeometry, CoupledSection, GroupMatrices, MemberSpan
from coppernicus.engine.si.discontinuities import KIND_SLOT

#: How a coupled section was modelled (``BuiltGroup.sections``): build.LINE, build.MERGED or this
LUMPED = "lumped"

GROUP_ASSUMPTIONS = (
    "Coupled sections: lossless N-conductor lines (modal decomposition) of the section's L and C, with each "
    "member's R_dc over its span as series resistors, one before each of N equal pieces.",
    "Track over pads, vias and T junctions is not coupled; beside a coupled section it is a single line of "
    "its own. A member longer than the coupled length keeps the rest as a single line, half at each end.",
    "No coupling between vias, pads, parts, packages, or at crossings.",
)


@dataclass(frozen=True, eq=False)
class GroupMember:
    """One channel of the group: its extracted inputs and its driver and receivers."""
    name: str
    inputs: ChannelInputs
    ends: ChannelEnds


@dataclass(frozen=True, eq=False)
class BuiltGroup:
    """``circuit`` None when an issue blocks it. ``probes``: member -> pin -> node (the driver's pad, each
    receiver's die, each observe pin's pad). ``sections``: how each coupled section was modelled: its
    ``index``, ``members``, ``length_mm``, ``how`` ("line", "merged": joined with others of its chain,
    "lumped"), ``units`` (the coupled pieces it is in: each its ``name``, ``length_mm``, the ``share`` of this
    section in it, its fastest modal ``delay_s``, ``n_subsections`` and ``bound_pct_of_swing``).

    ``ball_nodes`` and ``pin_nodes``: member -> receiver pin (every pin) -> its pad node;
    ``member_sections`` and ``lumped``: member -> ``build.py``'s own records; ``rise_s``: the group's edge
    (its members' shortest); ``shortest_line_delay_s`` / ``limiting_line``: the shortest line or modal delay
    (what rule B's start step sees); ``merge_bound_pct_of_swing``: the largest sum of bounds inside a
    window of t_r, over the members."""
    circuit: Optional[Circuit]
    probes: Dict[str, Dict[str, str]]
    sections: Tuple[Dict[str, Any], ...] = ()
    issues: Tuple[BuildIssue, ...] = ()
    assumptions: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()
    ball_nodes: Dict[str, Dict[str, str]] = field(default_factory=dict)
    pin_nodes: Dict[str, Dict[str, str]] = field(default_factory=dict)
    member_sections: Dict[str, Tuple[SectionModel, ...]] = field(default_factory=dict)
    lumped: Dict[str, Tuple[LumpedModel, ...]] = field(default_factory=dict)
    rise_s: Optional[float] = None
    shortest_line_delay_s: Optional[float] = None
    limiting_line: Optional[str] = None
    merge_bound_pct_of_swing: float = 0.0

    @property
    def blocked(self) -> bool:
        return self.circuit is None


# ------------------------------------------------------------------------------------------ the sections


@dataclass(eq=False)
class _Section:
    """A coupled section, its matrices in the order of ``names`` (the group's); per member, once laid out: its
    R_dc over its span (``r``) and its remainder as (L (H), C (F)) (``rest``), zero for none."""
    index: int
    names: Tuple[str, ...]
    spans: Dict[str, MemberSpan]
    length_m: float
    l_per_m: np.ndarray
    c_per_m: np.ndarray
    modes: Any = None                                   # mtl.ModalDecomposition over the section's length
    r: Dict[str, float] = field(default_factory=dict)
    rest: Dict[str, Tuple[float, float]] = field(default_factory=dict)


def _row_sum(m: np.ndarray) -> float:
    return float(np.max(np.sum(np.abs(m), axis=1)))


@dataclass(eq=False)
class _Unit:
    """A piece of a chain built as one element: ``atoms`` = (section, share of its length taken), in the
    first member's direction."""
    atoms: List[Tuple[_Section, float]]
    how: str = LINE
    settled: bool = False
    bound: Optional[float] = None
    edge: float = 0.0
    rest: float = 0.0
    worst: Optional[_Section] = None
    name: str = ""
    n: int = 1

    def __post_init__(self):
        self.length_m = math.fsum(s.length_m * f for s, f in self.atoms)
        if len(self.atoms) == 1:
            s = self.atoms[0][0]
            self.l_per_m, self.c_per_m = s.l_per_m, s.c_per_m
        else:
            self.l_per_m = sum(s.l_per_m * (s.length_m * f) for s, f in self.atoms) / self.length_m
            self.c_per_m = sum(s.c_per_m * (s.length_m * f) for s, f in self.atoms) / self.length_m
        self.modes = _mtl.modal_decomposition(self.l_per_m, self.c_per_m, self.length_m)
        self.tau_min = float(np.min(self.modes.delay_s))
        self.tau_max = float(np.max(self.modes.delay_s))

    def judge(self, rise_s: float) -> None:
        """``edge`` (2 e), ``rest`` (r) and their sum ``bound`` (module docstring) of a joined unit, and
        ``worst``, the piece that reflects the most."""
        if len(self.atoms) == 1:
            return
        zu = self.modes.z_c_ohm
        total = np.zeros_like(zu)
        front, largest = 0.0, -1.0
        for s, f in self.atoms:
            zp = s.modes.z_c_ohm
            tau = float(np.max(s.modes.delay_s)) * f
            g = np.linalg.solve((zp + zu).T, (zp - zu).T).T * (2.0 * tau / rise_s)
            total = total + g
            front = max(front, _row_sum(total))
            if _row_sum(g) > largest:
                largest, self.worst = _row_sum(g), s
        self.edge, self.rest = 2.0 * front, _row_sum(total)
        self.bound = self.edge + self.rest

    def lumpable(self) -> bool:
        """Every capacitance of the lumped section is >= 0 (a mutual term of the wrong sign, a mesh's noise,
        has no capacitor: such a section stays a line)."""
        off = self.c_per_m - np.diag(np.diag(self.c_per_m))
        return bool(np.all(off <= 0.0) and np.all(np.sum(self.c_per_m, axis=1) >= 0.0))


def _slice(u: _Unit, share: float, from_start: bool) -> Tuple[List, List]:
    """The atoms of ``share`` of the unit's length taken from its start (or end), and of the rest, both in
    the unit's order."""
    left = share * u.length_m
    taken, rest = [], []
    for s, f in (u.atoms if from_start else u.atoms[::-1]):
        have = s.length_m * f
        if left >= have:
            taken.append((s, f))
        elif left > 0.0:
            part = left / s.length_m
            taken.append((s, part))
            rest.append((s, f - part))
        else:
            rest.append((s, f))
        left -= have
    return (taken, rest) if from_start else (taken[::-1], rest[::-1])


def _joined(atoms: Sequence[Tuple[_Section, float]]) -> List[Tuple[_Section, float]]:
    """``atoms`` with neighbouring shares of one section added up."""
    out: List[Tuple[_Section, float]] = []
    for s, f in atoms:
        if out and out[-1][0] is s:
            out[-1] = (s, out[-1][1] + f)
        else:
            out.append((s, f))
    return out


def _units(chain: Sequence[_Section], rise: Optional[float], eps: float, pinned: Set[tuple],
           known: Dict[tuple, _Unit]) -> List[_Unit]:
    """The units of a chain (module docstring, "Short coupled sections"); a section in ``pinned`` is a
    line of its own, neither joined nor lumped. ``known``: the units already worked out, by their atoms (the
    budget asks again with one more pin: nearly all are the same)."""
    def unit(atoms: List[Tuple[_Section, float]]) -> _Unit:
        key = tuple((s.index, f) for s, f in atoms)
        if key not in known:
            known[key] = _Unit(atoms)
            if rise is not None:
                known[key].judge(rise)
        return copy.copy(known[key])

    units: List[Optional[_Unit]] = [unit([(s, 1.0)]) for s in chain]
    held = set()
    for k, s in enumerate(chain):
        if ("s", s.index) in pinned:
            units[k].settled = True
            held.add(k)
    if rise is None:
        return units
    short, half = rise / RISE_STEPS, MERGE_SHARE * eps
    # A unit keeps its place in the list; two joined into one leave a place empty (None).
    n_units = len(units)
    before, after = list(range(-1, n_units - 1)), list(range(1, n_units + 1))
    todo = [(u.tau_min, k, 0) for k, u in enumerate(units) if not u.settled and u.tau_min < short]
    heapq.heapify(todo)
    puts = [0] * n_units                                   # how often each place was given another unit

    def put(k: int, u: Optional[_Unit]) -> None:
        units[k] = u
        puts[k] += 1
        if u is not None and u.tau_min < short:
            heapq.heappush(todo, (u.tau_min, k, puts[k]))
    while todo:
        _, k, which = heapq.heappop(todo)
        if puts[k] != which:                               # joined to another one since
            continue
        u = units[k]
        options = []
        for j in (before[k], after[k]):
            if not 0 <= j < n_units or j in held or units[j].how != LINE:
                continue
            n = units[j]
            taken, rest = n.atoms, []
            if n.tau_min >= 2.1 * short - u.tau_min:       # long: only the slice that makes u long enough
                share = (short - u.tau_min) / n.tau_min * 1.05
                taken, rest = _slice(n, share, from_start=j > k)
            new = unit(_joined(list(taken) + u.atoms if j < k else u.atoms + list(taken)))
            left = unit(rest) if rest else None
            options.append((max(new.bound, left.bound or 0.0) if left else new.bound, j, new, left))
        best = min(options, key=lambda o: (o[0], o[1]), default=None)
        if best is not None and best[0] <= half:
            _, j, new, left = best
            put(j, left)
            if left is None:
                if before[j] >= 0:
                    after[before[j]] = after[j]
                if after[j] < n_units:
                    before[after[j]] = before[j]
            put(k, new)
            continue
        u.settled = True
        u.bound = None if best is None else best[0]
        if lumped_lc_bound(u.tau_max, rise) <= half and u.lumpable():
            u.how, u.bound = LUMPED, lumped_lc_bound(u.tau_max, rise)
    return [u for u in units if u is not None]


# ------------------------------------------------------------------------------------------ one member


@dataclass(eq=False)
class _Chain:
    index: int
    sections: List[_Section]                            # in the first member's direction
    units: List[_Unit] = field(default_factory=list)
    ports: List[Dict[str, Tuple[str, str]]] = field(default_factory=list)   # per unit: member -> near, far


class _MemberBuilder(_Builder):
    """``build.py``'s builder of one member, its coupled stretches left to the group's chains."""

    def __init__(self, member: GroupMember, sections: Sequence[_Section], across: Set[str], temp_c: float,
                 eps: float, rise: Optional[float]):
        self.name = member.name
        inputs = member.inputs
        inputs = replace(inputs, series_parts=tuple(p for p in inputs.series_parts if p.ref not in across),
                         shunt_parts=tuple(p for p in inputs.shunt_parts if p.ref not in across))
        self.spans = [(s, s.spans[member.name]) for s in sections if member.name in s.spans]
        self.coupled_at: Dict[Tuple[int, int], int] = {}      # (path, new segment) -> section index
        cut_issues: List[BuildIssue] = []
        paths = tuple(self._cut_path(P, cut_issues) for P in inputs.paths)
        super().__init__(replace(inputs, paths=paths), member.ends, temp_c, eps)
        self.rise = rise
        self.owner = f"{member.name}:"
        self.issues.extend(cut_issues)
        self.chain_of: Dict[int, _Chain] = {}                 # section index -> its chain
        self.rests: Dict[Tuple[int, int], Tuple[float, float, str]] = {}   # (chain, boundary) -> L, C, how
        self._placed: Dict[int, Tuple[str, str]] = {}         # chain -> its two nodes, in walk order
        self._at: Optional[Dict[int, List[Tuple[int, _Line]]]] = None        # pieces_of, by section

    def _cut_path(self, P: PathInputs, issues: List[BuildIssue]) -> PathInputs:
        """``P`` with its segments cut at its coupled spans."""
        spans = sorted(((sp.start_mm, sp.end_mm, s.index) for s, sp in self.spans if sp.path == P.index))
        if not spans:
            return P
        for (_, a, i), (b, _, j) in zip(spans, spans[1:]):
            if b < a - POSITION_TOL_MM:
                issues.append(BuildIssue(COUNTED_TWICE, f"net {P.net}, path {P.index}: coupled sections "
                                         f"{i} and {j} overlap ({b:.4f} to {a:.4f} mm)", ()))
                return P
        segments = []
        covered = dict.fromkeys((i for _, _, i in spans), 0.0)
        for s in P.extraction.segments:
            at = [s.start_mm]
            for edge in sorted(x for a, b, _ in spans for x in (a, b)):
                if at[-1] + POSITION_TOL_MM < edge < s.end_mm - POSITION_TOL_MM:
                    at.append(edge)
            at.append(s.end_mm)
            for a, b in zip(at, at[1:]):
                mid = 0.5 * (a + b)
                inside = next((i for x, y, i in spans if x < mid < y), None)
                if inside is not None:
                    self.coupled_at[(P.index, len(segments))] = inside
                    covered[inside] += b - a
                segments.append(s if (a, b) == (s.start_mm, s.end_mm) else replace(s, start_mm=a, end_mm=b))
        for a, b, i in spans:
            if abs(covered[i] - (b - a)) > 4 * POSITION_TOL_MM:
                issues.append(BuildIssue(
                    NO_LINE_MODEL, f"net {P.net}, path {P.index}: coupled section {i} "
                    f"({a:.4f} to {b:.4f} mm) has only {covered[i]:.4f} mm on the path's line segments (the "
                    "rest is over a pad, via or T region, or past its end)", ()))
        return replace(P, extraction=replace(P.extraction, segments=tuple(segments)))

    def _pieces(self, P: PathInputs) -> List[_Line]:
        """``build.py``'s pieces, the coupled ones marked; region track given to a coupled piece becomes a
        single piece of its own again (its C is already off the pad's or via's)."""
        lines = super()._pieces(P)
        if not any(key[0] == P.index for key in self.coupled_at):
            return lines
        regions = P.extraction.sections.regions
        runs = -min([0] + [m.index for m in lines])
        extra: List[_Line] = []
        for m in lines:
            m.coupled = self.coupled_at.get((P.index, m.index))
            if m.coupled is None:
                continue
            a, b = m.span
            s = m.seg
            for mm, at_start in ((s.start_mm - a, True), (b - s.end_mm, False)):
                if m.region_mm <= 0.0 or mm <= POSITION_TOL_MM:
                    continue
                x = s.start_mm if at_start else s.end_mm
                ri = next(i for i, r in enumerate(regions)
                          if abs((r.end_mm if at_start else r.start_mm) - x) <= POSITION_TOL_MM)
                x = min(x, regions[ri].end_mm if at_start else regions[ri].start_mm)     # emitted between
                runs += 1
                run = _Line(None, -runs, m.z0, 0.0, 0.0, m.dpm, m.layer, [x, x], region=ri, at_mm=x,
                            beside=True)
                run.give(mm, at_start=at_start)
                extra.append(run)
            m.tau0 -= m.region_tau
            m.region_mm = m.region_tau = 0.0
            m.span = [s.start_mm, s.end_mm]
        edges = [x for m in lines if m.coupled is not None for x in m.span]
        for m in lines:
            if m.coupled is None and m.seg is not None:
                m.beside = any(abs(x - e) <= POSITION_TOL_MM for x in m.span for e in edges)
        out = sorted(lines + extra, key=lambda m: (m.span[0], m.index))
        self.plines[P.index] = out
        return out

    def pieces_of(self, index: int) -> List[Tuple[int, _Line]]:
        """The pieces in coupled section ``index``, each with its path (after the layout)."""
        if self._at is None:
            self._at = {}
            for p, lines in self.plines.items():
                for m in lines:
                    if m.coupled is not None:
                        self._at.setdefault(m.coupled, []).append((p, m))
        return self._at.get(index, [])

    def coord(self, index: int) -> float:
        """The delay from this member's driver to the middle of coupled section ``index`` (s)."""
        cs = [m.coord for _, m in self.pieces_of(index)]
        return 0.5 * (min(cs) + max(cs)) if cs else 0.0

    def _coupled(self, P: PathInputs, m: _Line, cur: str, tag: str, base: dict) -> str:
        """The walk reaches a coupled piece: the first time in a chain, place the member's conductor through
        the whole of it (its units' ports and the single pieces between them)."""
        chain = self.chain_of[m.coupled]
        if chain.index not in self._placed:
            forward = not chain.sections[0].spans[self.name].reversed
            count = len(chain.units)
            start = cur
            for step in range(count + 1):
                boundary = step if forward else count - step
                cur = self._rest(chain, boundary, cur, tag, P.index)
                if step < count:
                    unit = boundary if forward else boundary - 1
                    out = self.fresh(f"{tag}.n")
                    chain.ports[unit][self.name] = (cur, out) if forward else (out, cur)
                    cur = out
            self._placed[chain.index] = (start, cur)
        nodes = self._placed[chain.index]
        self.sections.append(SectionModel(**base, how=COUPLED, into=m.coupled, line_delay_s=m.tau,
                                          line_r_dc_ohm=m.r, nodes=nodes))
        return nodes[1]

    def _rest(self, chain: _Chain, boundary: int, cur: str, tag: str, path: int) -> str:
        """The single piece at a boundary of the chain's units (the members' spans differ in length)."""
        l_h, c_f, how = self.rests.get((chain.index, boundary), (0.0, 0.0, ""))
        if not how:
            return cur
        prefix = f"{tag}.x{chain.index}.{boundary}"
        z0, tau = math.sqrt(l_h / c_f), math.sqrt(l_h * c_f)
        if how == LINE:
            end = self.fresh(f"{tag}.n")
            self.elements.append(TLine(f"line:{prefix}", cur, end, z0, tau))
            names: Tuple[str, ...] = (f"line:{prefix}",)
        else:
            end, names = self._lc(prefix, cur, tag, l_h, c_f)
        self.lumped.append(LumpedModel(
            "line_rest", f"beside coupled sections {chain.sections[0].index} to {chain.sections[-1].index}",
            path, names, (cur, end), {"l_h": l_h, "c_f": c_f, "delay_s": tau, "z0_ohm": z0}))
        return end


# ------------------------------------------------------------------------------------------ the group

#: Stands for a coupled piece in a member's window budget, which never picks it (the group settled it)
_SETTLED = SimpleNamespace(short=True)


class _Group:
    def __init__(self, members: Sequence[GroupMember], sections: Sequence[_Section],
                 across: Sequence[PartInputs], temp_c: float, eps: float):
        rises = [m.ends.rise_s for m in members if m.ends.rise_s is not None]
        self.rise = min(rises) if rises else None
        self.eps, self.sections, self.across = eps, list(sections), tuple(across)
        refs = {p.ref for p in across}
        self.builders = [_MemberBuilder(m, sections, refs, temp_c, eps, self.rise) for m in members]
        self.by_name = {b.name: b for b in self.builders}
        self.issues: List[BuildIssue] = []
        self.warnings: List[str] = []
        self.elements: List[object] = []
        self.nodes: List[str] = []
        self.chains: List[_Chain] = []

    def blocked(self) -> bool:
        return bool(self.issues) or any(b.issues for b in self.builders)

    # -------------------------------------------------------------- layout
    def layout(self) -> None:
        for b in self.builders:
            b.layout()
        for s in self.sections:
            for name in s.names:
                lines = [m for _, m in self.by_name[name].pieces_of(s.index)]
                sp = s.spans[name]
                span = sp.end_mm - sp.start_mm
                extra = span - 1e3 * s.length_m
                share = extra / span if extra > POSITION_TOL_MM else 0.0
                s.r[name] = math.fsum(m.r0 for m in lines)
                s.rest[name] = (share * math.fsum(m.z0 * m.tau0 for m in lines),
                                share * math.fsum(m.tau0 / m.z0 for m in lines))
        self._make_chains()

    def _follows(self, a: _Section, b: _Section) -> bool:
        """``b`` starts where ``a`` ends, for every member, in the first member's direction."""
        if a.names != b.names:
            return False
        for name in a.names:
            p, q = a.spans[name], b.spans[name]
            if p.path != q.path or p.reversed != q.reversed:
                return False
            first, second = (q, p) if p.reversed else (p, q)       # in this member's walk
            if abs(first.end_mm - second.start_mm) > POSITION_TOL_MM:
                return False
            path = next(P for P in self.by_name[name].inputs.paths if P.index == p.path)
            if any(d.kind == KIND_SLOT and first.start_mm + POSITION_TOL_MM < d.start_mm
                   <= second.start_mm + POSITION_TOL_MM for d in path.discontinuities.discontinuities):
                return False                                       # a slot's L goes between them
        return True

    def _make_chains(self) -> None:
        after = {}
        for a in self.sections:
            b = next((x for x in self.sections if x is not a and self._follows(a, x)), None)
            if b is not None:
                after[a.index] = b
        heads = [s for s in self.sections if s.index not in {b.index for b in after.values()}]
        for s in heads:
            run = [s]
            while run[-1].index in after:
                run.append(after[run[-1].index])
            chain = _Chain(len(self.chains), run)
            self.chains.append(chain)
            for x in run:
                for name in x.names:
                    self.by_name[name].chain_of[x.index] = chain

    # -------------------------------------------------------------- decisions
    def _rests(self, chain: _Chain, pinned: Set[tuple]) -> Dict[str, List[Tuple[float, float, str, tuple]]]:
        """Per member, the single piece at each boundary of the chain's units: half of each neighbour's
        remainder: (L, C, how, its budget key)."""
        out = {}
        for name in chain.sections[0].names:
            halves = []
            for u in chain.units:
                halves.append(tuple(0.5 * math.fsum(s.rest[name][q] * f for s, f in u.atoms) for q in (0, 1)))
            row = []
            for k in range(len(halves) + 1):
                sides = halves[max(k - 1, 0):k + 1]
                l_h, c_f = (math.fsum(x[q] for x in sides) for q in (0, 1))
                left = chain.units[k - 1].atoms[-1][0].index if k > 0 else -1
                right = chain.units[k].atoms[0][0].index if k < len(halves) else -1
                key = ("r", name, chain.index, left, right)
                if l_h <= 0.0:
                    row.append((0.0, 0.0, "", key))
                    continue
                lump = (self.rise is not None and key not in pinned
                        and lumped_lc_bound(math.sqrt(l_h * c_f), self.rise) <= MERGE_SHARE * self.eps)
                row.append((l_h, c_f, LUMPED_LC if lump else LINE, key))
            out[name] = row
        return out

    def decide(self) -> None:
        """The units of every chain, then the window budget over the coupled pieces, member by member; then
        each member's own short sections with what is left of it."""
        pinned: Set[tuple] = set()
        half = MERGE_SHARE * self.eps
        home = {("s", s.index): chain for chain in self.chains for s in chain.sections}
        known: Dict[tuple, _Unit] = {}
        points: Dict[str, List[tuple]] = {b.name: [] for b in self.builders}
        edge = {b.name: (0.0, ()) for b in self.builders}             # the worst 2 e of its units, that piece
        windows: Dict[str, Tuple[float, float]] = {}
        found: Dict[int, Tuple[Dict[str, List[tuple]], Dict[str, tuple]]] = {}         # by chain
        again = self.chains                                           # those the last pin can change
        while True:
            for chain in again:
                chain.units = _units(chain.sections, self.rise, self.eps, pinned, known)
                chain.ports = [{} for _ in chain.units]
                found[chain.index] = self._bounds(chain, pinned)
            if self.rise is None:
                break
            for b in self.builders:
                if b.name in windows and not any(b.name in chain.sections[0].names for chain in again):
                    continue
                points[b.name] = sorted((p for pts, _ in found.values() for p in pts.get(b.name, ())
                                         if p[1] > 0.0), key=lambda p: p[0])
                edge[b.name] = max([(0.0, ())] + [e[b.name] for _, e in found.values() if b.name in e],
                                   key=lambda e: e[0])
                windows[b.name] = b._window(points[b.name])
            worst: Tuple[float, float, List[tuple], str] = (0.0, 0.0, [], "")
            for b in self.builders:
                total, lo = windows[b.name]
                if total + edge[b.name][0] > worst[0]:
                    worst = (total + edge[b.name][0], lo, points[b.name], b.name)
            if worst[0] <= half * (1 + 1e-12):
                break
            _, lo, pts, name = worst
            inside = [(p[1], str(p[2]), p[2]) for p in pts if lo <= p[0] <= lo + self.rise]
            pin = max(inside + [(edge[name][0], str(edge[name][1]), edge[name][1])])[2]
            pinned.add(pin)
            again = [home[pin] if pin[0] == "s" else self.chains[pin[2]]]
        for b in self.builders:
            if self.rise is not None:
                b.reserve = edge[b.name][0]
                for at, v, _, s in points[b.name]:
                    p, m = b.pieces_of(s.index)[0]
                    b.fixed.append((at, v, (p, m.index), _SETTLED))
            b._decide()

    def _bounds(self, chain: _Chain, pinned: Set[tuple]) -> Tuple[Dict[str, List[tuple]], Dict[str, tuple]]:
        """Member -> the bounds of the chain's units and of the single pieces between them (each its delay
        from the driver, the bound, its budget key and a section there), and its worst 2 e with that piece."""
        points: Dict[str, List[tuple]] = {name: [] for name in chain.sections[0].names}
        edge: Dict[str, tuple] = {name: (0.0, ()) for name in points}
        if self.rise is not None:
            for u in chain.units:
                joined = u.how == LINE
                if joined and len(u.atoms) == 1:
                    continue
                s = u.worst if joined else u.atoms[0][0]
                for name in points:
                    points[name].append((self.by_name[name].coord(s.index), u.rest if joined else u.bound,
                                         ("s", s.index), s))
                    edge[name] = max(edge[name], (u.edge, ("s", s.index)), key=lambda e: e[0])
        at = {x.index: x for x in chain.sections}
        for name, row in self._rests(chain, pinned).items():
            b = self.by_name[name]
            for k, (l_h, c_f, how, key) in enumerate(row):
                b.rests[(chain.index, k)] = (l_h, c_f, how)
                if how == LUMPED_LC:
                    s = chain.sections[0] if key[3] < 0 else at[key[3]]
                    points[name].append((b.coord(s.index),
                                         lumped_lc_bound(math.sqrt(l_h * c_f), self.rise), key, s))
        return points, edge

    # -------------------------------------------------------------- the coupled elements
    def emit(self) -> None:
        for chain in self.chains:
            for k, u in enumerate(chain.units):
                u.name = f"x{chain.index}.{k}"
                self._unit(u, chain.sections[0].names, chain.ports[k])

    def _unit(self, u: _Unit, names: Tuple[str, ...], ports: Dict[str, Tuple[str, str]]) -> None:
        r = [math.fsum(s.r[name] * f for s, f in u.atoms) for name in names]
        cur = [ports[name][0] for name in names]
        far = [ports[name][1] for name in names]
        if u.how == LINE:
            z = [math.sqrt(u.l_per_m[i, i] / u.c_per_m[i, i]) for i in range(len(names))]
            u.n = max(n_subsections(x / (2.0 * z0), self.eps) for x, z0 in zip(r, z))
            if self.rise is not None:
                short = self.rise / RISE_STEPS
                cap = max(1, int(math.floor(u.tau_min / short * (1 + 1e-12)))) if u.tau_min >= short else 1
                if u.n > cap:
                    self.warnings.append(
                        f"coupled piece {u.name} ({', '.join(names)}): {u.n} R_dc subsections are needed for "
                        f"the waveform target but its delay {u.tau_min:.3g} s allows {cap} pieces of at "
                        f"least t_r/{RISE_STEPS:g}")
                    u.n = cap
        for i in range(u.n):
            last = i == u.n - 1
            tag = f"{u.name}.{i}"
            mid = []
            for name, node, ohm in zip(names, cur, r):
                if ohm > 0.0:
                    self.nodes.append(f"{tag}.r.{name}")
                    self.elements.append(Resistor(f"rdc:{tag}.{name}", node, f"{tag}.r.{name}", ohm / u.n))
                    node = f"{tag}.r.{name}"
                mid.append(node)
            if last:
                end = far
            else:
                end = [f"{tag}.n.{name}" for name in names]
                self.nodes += end
            if u.how == LUMPED:
                self._lumped(u, tag, names, mid, end)
            else:
                self.elements.append(MTL(f"mtl:{tag}", tuple(mid), tuple(end), u.l_per_m, u.c_per_m,
                                         u.length_m / u.n))
            cur = end

    def _lumped(self, u: _Unit, tag: str, names, near: Sequence[str], far: Sequence[str]) -> None:
        """C/2 - L - C/2 with the whole matrices x length."""
        half = 0.5 * u.length_m * u.c_per_m
        for side, nodes in (("a", near), ("b", far)):
            for i, a in enumerate(names):
                own = math.fsum(half[i])
                if own > 0.0:
                    self.elements.append(Capacitor(f"ccpl:{tag}.{side}.{a}", nodes[i], GROUND, own))
                for j in range(i + 1, len(names)):
                    if half[i, j] < 0.0:
                        self.elements.append(Capacitor(f"ccpl:{tag}.{side}.{a}.{names[j]}", nodes[i],
                                                       nodes[j], -half[i, j]))
        self.elements.append(CoupledInductors(f"lcpl:{tag}", tuple(near), tuple(far), u.l_per_m * u.length_m))

    def across_parts(self) -> None:
        """The parts between two members (a termination across a pair), at their pads."""
        pins = {pin: node for b in self.builders for pin, node in b.pin_nodes.items()}
        for p in self.across:
            a, b = (pins.get(x) for x in p.pins)
            if a is None or b is None:
                missing = [x for x in p.pins if x not in pins]
                self.issues.append(BuildIssue(NOT_REACHED, f"part {p.ref} across the members: pad "
                                              f"{', '.join(missing)} is not on the circuit", (p.ref,)))
                continue
            if p.element == "R" and p.value == 0.0:
                self.issues.append(BuildIssue(ZERO_SHUNT, f"part {p.ref} is 0 ohm: it shorts {p.nets[0]} to "
                                              f"{p.nets[1]}", (p.ref,)))
                continue
            cls = {"R": Resistor, "L": Inductor, "C": Capacitor}[p.element]
            self.elements.append(cls(f"part:{p.ref}", a, b, p.value))

    def summary(self) -> Tuple[Dict[str, Any], ...]:
        """``BuiltGroup.sections``: per coupled section, the units it is in."""
        rows = {s.index: {"index": s.index, "members": list(s.names), "length_mm": 1e3 * s.length_m,
                          "how": LINE, "units": []} for s in self.sections}
        for chain in self.chains:
            for u in chain.units:
                for s, f in u.atoms:
                    row = rows[s.index]
                    row["units"].append({
                        "name": u.name, "length_mm": 1e3 * u.length_m, "share": f, "delay_s": u.tau_min,
                        "n_subsections": u.n if u.how == LINE else 0,
                        "bound_pct_of_swing": None if u.bound is None else 100.0 * u.bound})
                    if u.how == LUMPED:
                        row["how"] = LUMPED
                    elif len(u.atoms) > 1 and row["how"] == LINE:
                        row["how"] = MERGED
        return tuple(rows[s.index] for s in self.sections)


def _sections(members: Sequence[GroupMember], geometry: CoupledGeometry,
              matrices: Sequence[GroupMatrices]) -> Tuple[List[_Section], List[BuildIssue]]:
    """The geometry's sections, checked, each with its members (spans and matrices) in the group's order and
    its direction that of the first of them, so the matrices of two sections can be added."""
    known = {m.name: {P.index for P in m.inputs.paths} for m in members}
    if len(matrices) != len(geometry.sections):
        raise BuildError(f"{len(geometry.sections)} coupled sections but {len(matrices)} matrices")
    out: List[_Section] = []
    issues: List[BuildIssue] = []
    for sec, m in zip(geometry.sections, matrices):
        out += _section(sec, m, known, issues)
    if len({s.index for s in out}) != len(out):
        raise BuildError("two coupled sections have the same index")
    return out, issues


def _section(sec: CoupledSection, m: GroupMatrices, known, issues: List[BuildIssue]) -> List[_Section]:
    names = tuple(sp.member for sp in sec.spans)
    where = f"coupled section {sec.index} ({', '.join(names)})"
    if len(set(names)) != len(names) or set(names) != set(m.members) or len(m.members) != len(names):
        raise BuildError(f"{where}: its matrices are of {', '.join(m.members)}")
    for sp in sec.spans:
        if sp.member not in known or sp.path not in known[sp.member]:
            raise BuildError(f"{where}: {sp.member} path {sp.path} is not in the group")
        if not sp.end_mm - sp.start_mm >= sec.length_mm - POSITION_TOL_MM > 0.0:
            raise BuildError(f"{where}: the span of {sp.member} ({sp.start_mm:g} to {sp.end_mm:g} mm) is "
                             f"shorter than the coupled length {sec.length_mm:g} mm")
    names = tuple(n for n in known if n in names)
    spans = {sp.member: sp for sp in sec.spans}
    if spans[names[0]].reversed:                          # a uniform section reads the same from either end
        spans = {n: sp._replace(reversed=not sp.reversed) for n, sp in spans.items()}
    order = [m.members.index(n) for n in names]
    ll, cc = (np.asarray(x, dtype=float)[np.ix_(order, order)] for x in (m.l_h_per_m, m.c_f_per_m))
    problems = mtl_matrix_problems(ll, cc, len(names))
    if problems:
        issues.append(BuildIssue(INVALID_CIRCUIT, f"{where}: {'; '.join(problems)}", names))
        return []
    ll, cc = 0.5 * (ll + ll.T), 0.5 * (cc + cc.T)
    length_m = 1e-3 * sec.length_mm
    return [_Section(sec.index, names, spans, length_m, ll, cc,
                     _mtl.modal_decomposition(ll, cc, length_m))]


def _check_members(members: Sequence[GroupMember]) -> List[BuildIssue]:
    names = [m.name for m in members]
    if not members or len(set(names)) != len(names):
        raise BuildError(f"a group needs members with different names, not {names!r}")
    issues: List[BuildIssue] = []
    owner: Dict[str, str] = {}
    for m in members:
        for net in dict.fromkeys(P.net for P in m.inputs.paths):
            if owner.setdefault(net, m.name) != m.name:
                issues.append(BuildIssue(NETS, f"net {net} is in {owner[net]} and in {m.name}: the same "
                                         "copper cannot be two members of a group", (net,)))
    return issues


def build_group(members: Sequence[GroupMember], geometry: CoupledGeometry, matrices: Sequence[GroupMatrices],
                *, across_parts: Sequence[PartInputs] = (), copper_temp_c: float = 20.0,
                eps: float = 0.01) -> BuiltGroup:
    """One circuit of ``members`` with the coupled sections of ``geometry`` (``matrices``: one per section, in
    its order) as N-conductor lines (module docstring). ``across_parts``: parts between two members, their
    ``pins`` one on each (a member's own part of the same ref is left out: it is this one).
    ``copper_temp_c``: for R_dc; ``eps``: the waveform target, a fraction of the swing. Problems of the
    channels are issues of the result (``circuit`` None), named by member; :class:`BuildError` for arguments
    that do not belong together."""
    if not (isinstance(eps, (int, float)) and math.isfinite(eps) and 0 < eps < 1):
        raise BuildError(f"eps must be a fraction of the swing above 0 and below 1, not {eps!r}")
    if not (isinstance(copper_temp_c, (int, float)) and math.isfinite(copper_temp_c)):
        raise BuildError(f"copper_temp_c must be a finite temperature, not {copper_temp_c!r}")
    members = tuple(members)
    issues = _check_members(members)
    for m in members:
        rise = m.ends.rise_s
        if rise is not None and not (isinstance(rise, (int, float)) and math.isfinite(rise) and rise > 0):
            raise BuildError(f"{m.name}: ends.rise_s must be a 0-100 % ramp time (> 0 s) or None, "
                             f"not {rise!r}")
        issues += [BuildIssue(i.kind, f"{m.name}: {i.message}", i.items) for i in m.inputs.issues]
    notes = tuple(f"coupled geometry: {t}" for t in tuple(geometry.issues) + tuple(geometry.warnings))
    if issues:
        return BuiltGroup(None, {}, issues=tuple(issues), warnings=notes)
    sections, issues = _sections(members, geometry, matrices)

    g = _Group(members, sections, across_parts, float(copper_temp_c), float(eps))
    g.issues += issues
    probes: Dict[str, Dict[str, str]] = {}
    balls: Dict[str, Dict[str, str]] = {}
    subs: Dict[str, List[Subcircuit]] = {b.name: [] for b in g.builders}
    if not g.blocked():
        g.layout()
    if not g.blocked():
        g.decide()
        for b in g.builders:
            probes[b.name], balls[b.name], subs[b.name] = b.emit()
            b._check_pairs()
    if not g.blocked():
        g.emit()
        g.across_parts()
    circuit = None
    items = [e for b in g.builders for e in b.elements] + g.elements
    if not g.blocked():
        nodes = [n for b in g.builders for n in b.nodes] + g.nodes
        read = [n for d in (probes, balls) for m in d.values() for n in m.values()]
        try:
            circuit = assemble(nodes, items + [s for b in g.builders for s in subs[b.name]],
                               tuple(dict.fromkeys(read)))
        except CircuitError as err:
            g.issues.append(BuildIssue(INVALID_CIRCUIT, f"the built circuit is invalid: {err}", ()))

    issues = g.issues + [BuildIssue(i.kind, f"{b.name}: {i.message}", i.items) for b in g.builders
                         for i in b.issues]
    assumptions = list(ASSUMPTIONS) + list(GROUP_ASSUMPTIONS) + list(geometry.assumptions)
    warnings = list(notes) + g.warnings
    for b in g.builders:
        said, warned = _texts(b, 100.0 * eps, subs[b.name])
        assumptions += [f"{b.name}: {t}" for t in said if t not in ASSUMPTIONS]
        warnings += [f"{b.name}: {t}" for t in warned]
    if g.rise is not None:
        joined = sum(len(u.atoms) > 1 for c in g.chains for u in c.units)
        lumped = sum(u.how == LUMPED for c in g.chains for u in c.units)
        assumptions.append(
            f"coupled sections: {len(sections)} in {len(g.chains)} chain(s); t_r = {g.rise:.4g} s, the "
            f"group's shortest edge, for every member; sections shorter than t_r/{RISE_STEPS:g} joined by "
            f"the length-weighted mean of L and C (their totals kept) in {joined} piece(s), {lumped} lumped "
            f"(C/2-L-C/2 with the mutual terms), none dropped; bounds within {100 * MERGE_SHARE * eps:g} % "
            "of the swing in any window of t_r")
    lines = [(e.delay_s, e.name) for e in items if isinstance(e, TLine)]
    lines += [(u.tau_min / u.n, f"mtl:{u.name}.0") for c in g.chains for u in c.units if u.how == LINE]
    shortest = min(lines, default=(None, None))
    return BuiltGroup(
        circuit, probes, g.summary() if circuit is not None else (), tuple(issues),
        tuple(dict.fromkeys(assumptions)), tuple(dict.fromkeys(warnings)), balls,
        {b.name: dict(b.pin_nodes) for b in g.builders}, {b.name: tuple(b.sections) for b in g.builders},
        {b.name: tuple(b.lumped) for b in g.builders}, g.rise, shortest[0], shortest[1],
        100.0 * max(b.worst_window + b.reserve for b in g.builders))


__all__ = ["BuiltGroup", "GROUP_ASSUMPTIONS", "GroupMember", "LUMPED", "build_group"]
