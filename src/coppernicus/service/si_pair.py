"""SI service, differential pairs (0.7.0): :func:`solve_pair`, the ``si_pair`` document of the CLI (``si
pair``), the MCP server and the app, over :mod:`coppernicus.service.si`.

A pair is two channels the user confirmed as P and N (``si: pairs:``). One run, per pair:

1. The checks, before anything is solved: the pair and every part across it confirmed (found on the board
   by ``topology.parts_across``, proposed, never used unconfirmed, never left out silently); the two
   channels' own checks (``si.load_channels``); receivers that can be matched; two drivers with the same
   levels and the same corners.
2. Each line extracted alone, as ``si solve`` does: its sections, vias and pads, its length and delay.
3. The coupled sections, their two-conductor matrices and the pair's impedances (``si_group.couple``); where
   a line runs uncoupled, Zdiff and Zcm from the two lines' own Z0 (:func:`apart_sections`).
4. Unless ``extract_only``: per corner one circuit of both lines (``si_group.build``), P driven by
   its channel's stimulus and N by its complement (``si.drive_ends``), an accepted transient, and at each
   receiver the difference, the common mode and the skew (``engine.si.measure.measure_pair``).

The verdicts, text and files are :mod:`coppernicus.pair_results`. A blocked pair blocks only itself. Levels:
full, quick and super quick; the accuracy target is refused (:func:`coupled_settings`).

The coupled lines, the circuit and its transient are the step shared with the crosstalk service,
:mod:`coppernicus.service.si_group`.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import math
import time
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple, Union

import numpy as np

import coppernicus
from coppernicus import pair_results as PR
from coppernicus import signal_integrity as SI
from coppernicus.engine import Cancelled, EngineError
from coppernicus.engine.meshing import session as meshing
from coppernicus.engine.si import channel as CH
from coppernicus.engine.si import xsection
from coppernicus.engine.si.extract import EXTRACTOR_VERSION, ExtractorSettings, default_cache
from coppernicus.engine.si.topology import TRACK_KINDS, AcrossPart, arrays_across, parts_across
from coppernicus.maps import safe_file_name
from coppernicus.project import Project, ProjectWarning, SiChannel, SiPair, propose_pairs
from coppernicus.results import SiChannelResult, SiCornerWaves, SiRoute
from coppernicus.service import convert as C
from coppernicus.service import errors as E
from coppernicus.service import si as S
from coppernicus.service import si_group as G
from coppernicus.service.errors import ServiceError
from coppernicus.service.session import Session
from coppernicus.signal_integrity import SHORT_STRETCH_MM

HINTS = {
    E.SI_NOT_CONFIRMED: ("check it against the schematic, then set confirmed: true in the project file (si: "
                         "pairs: the pair, across_parts: each part between P and N; si: channels: the "
                         "channels' own entries); nothing unconfirmed is used"),
    E.SI_VALUE_CHANGED: ("check the part's value against its Value now on the board, then set from_value to "
                         "that Value, the value to use, and confirmed: true"),
    E.SI_CHANNEL_INVALID: ("fix the pair in the project file: p and n two channels with matching receivers "
                           "and drivers of the same levels and corners, across_parts only 2-pin R, C or L "
                           "between the two lines"),
}
CAPACITOR_HINT = ("run it with --extract-only (extract_only): Zdiff, Zcm, the lengths and the difference in "
                  "delay need no waveforms")
#: A piece of line no longer than this is a rounding (mm).
ROUNDING_MM = 1e-6
#: So many stretches at bends are listed with their place and length; the rest are counted.
MAX_BENDS = 8
#: Two drivers' levels closer than this fraction of the swing are the same (a file's rounding).
LEVEL_TOL = 1e-3
RUN_NOTE = ("The run: the window is the longer of the two channels' own (their stimulus or their settling "
            "allowance); the time step starts at the smaller of a twentieth of the shortest edge and the "
            "shortest line delay and is halved until the voltages change by at most "
            "si.options.waveform_error_pct_of_swing of the swing; later corners reuse it.")


# ---------------------------------------------------------------------- pure pieces

def matched_receivers(p: SiChannel, n: SiChannel) -> List[Tuple[str, str]]:
    """The receiver pins of P and N that belong together, P's first: on the same part, in the order listed
    there; one receiver each needs no part in common. Raises :class:`~coppernicus.service.si.ChannelBlocked`
    when a receiver has no partner."""
    p_pins, n_pins = [r.pin for r in p.receivers], [r.pin for r in n.receivers]
    if len(p_pins) == len(n_pins) == 1:
        return [(p_pins[0], n_pins[0])]
    left = list(n_pins)
    pairs = []
    for pin in p_pins:
        mate = next((x for x in left if x.partition(".")[0] == pin.partition(".")[0]), None)
        if mate is not None:
            left.remove(mate)
            pairs.append((pin, mate))
    if len(pairs) != len(p_pins) or left:
        raise S.ChannelBlocked(E.SI_CHANNEL_INVALID, f"the receivers of {p.name} ({', '.join(p_pins)}) and "
                               f"{n.name} ({', '.join(n_pins)}) cannot be matched: each receiver of P needs "
                               "one of N on the same part")
    return pairs


def route_line(ext: SiChannelResult, route: SiRoute) -> Tuple[float, Optional[float]]:
    """The track length (mm) and the delay (s) of a route: each segment's own delay, and the track over a
    pad, via or branch at its nearest segment's delay per metre; None when a stretch has no known delay."""
    length, delay = 0.0, 0.0
    known = True
    for i in route.legs:
        leg = next(x for x in ext.legs if x.index == i)
        length += leg.track_length_mm
        rated = [s for s in leg.segments if s.delay_s_per_m is not None]
        stretches = [(s.start_mm, s.end_mm, s.delay_s_per_m) for s in leg.segments]
        for r in leg.regions:
            a, b = r["start_mm"], r["end_mm"]
            near = min(rated, key=lambda s: max(s.start_mm - b, a - s.end_mm, 0.0), default=None)
            stretches.append((a, b, None if near is None else near.delay_s_per_m))
        for a, b, d in stretches:
            if b - a <= S.EPS_MM:
                continue
            known = known and d is not None
            delay += 0.0 if d is None else (b - a) * 1e-3 * d
        known = known and (bool(stretches) or leg.track_length_mm <= S.EPS_MM)
    return length, delay if known else None


#: Leg index -> its stretches beside the pair's other line: (start mm, end mm, share); :func:`delay_error_s`.
Spans = Mapping[int, Sequence[Tuple[float, float, float]]]


def delay_error_s(ext: SiChannelResult, route: SiRoute, coupled: Spans) -> Tuple[Optional[float], str]:
    """The extraction's error on the delay of ``route``'s single-line pieces (s): each one's delay times its
    stated error, added. ``coupled``: leg index -> (start mm, end mm, share) of the stretches that run beside
    the pair's other line with the same delay, ``share`` the part of each that does; the rest of it, and all
    that lies outside, counts. The track over a pad, via or branch takes its nearest segment's delay and
    error. (None, why) when a piece that counts has no known delay or no reliable error."""
    total = 0.0
    for i in route.legs:
        leg = next(x for x in ext.legs if x.index == i)
        pieces = [(s.start_mm, s.end_mm, s) for s in leg.segments]
        for r in leg.regions:
            a, b = r["start_mm"], r["end_mm"]
            pieces.append((a, b, min(leg.segments, key=lambda s: max(s.start_mm - b, a - s.end_mm, 0.0),
                                     default=None)))
        if not pieces and leg.track_length_mm > ROUNDING_MM:
            return None, f"{ext.name}: a stretch of track has no extraction"
        for a, b, seg in pieces:
            alone = b - a - sum(share * max(0.0, min(b, hi) - max(a, lo))
                                for lo, hi, share in coupled.get(i, ()))
            if alone <= ROUNDING_MM:
                continue
            if seg is None or seg.delay_s_per_m is None or seg.estimate_pct is None \
                    or not seg.estimate_reliable:
                return None, (f"{ext.name}, {a:.4g} to {b:.4g} mm of leg {i}, alone there: no reliable error "
                              "on its delay")
            total += alone * 1e-3 * seg.delay_s_per_m * abs(seg.estimate_pct) / 100.0
    return total, ""


def _on_legs(line: G.Line, plan: S.ChannelPlan) -> List[Tuple[int, float, float, float]]:
    """Where a line's track lies on the plan's legs: (leg index, start mm, end mm on the line, what to add for
    the leg's own mm), piece by piece. Without branches a line is a leg; a path of the built circuit can hold
    several. A stub that is on no route is on no leg."""
    def track(path) -> Dict[int, Tuple[float, float]]:
        out, at = {}, 0.0
        for step in path.steps:
            if step.edge.kind in TRACK_KINDS:
                out[step.edge.id] = (at, at + step.edge.length_mm)
                at += step.edge.length_mm
        return out
    mine, out = track(line.path), []
    for leg in plan.legs:
        if leg.net == line.graph.net:
            theirs = track(leg.path)
            out += [(leg.index, a, b, theirs[e][0] - a) for e, (a, b) in mine.items() if e in theirs]
    return out


def _coupled_spans(geometry, name: str, plan: S.ChannelPlan, lines: Sequence[G.Line],
                   take: Sequence[bool]) -> Dict[int, List[Tuple[float, float, float]]]:
    """:func:`delay_error_s`'s ``coupled`` for the member ``name``: its spans of the sections ``take`` says,
    on its legs; a span longer than the coupled length keeps the rest as a single line."""
    on = {x.index: _on_legs(x, plan) for x in lines}
    out: Dict[int, List[Tuple[float, float, float]]] = {}
    for s, wanted in zip(geometry.sections, take):
        for x in s.spans:
            if not wanted or x.member != name or x.end_mm <= x.start_mm:
                continue
            share = min(1.0, s.length_mm / (x.end_mm - x.start_mm))
            for leg, a, b, shift in on[x.path]:
                lo, hi = max(a, x.start_mm), min(b, x.end_mm)
                if hi > lo:
                    out.setdefault(leg, []).append((lo + shift, hi + shift, share))
    return out


# ---------------------------------------------------------------------- where a line runs alone

@dataclass(frozen=True)
class ApartLine:
    """P or N on its way to one receiver, for :func:`apart_sections`: its nets, its extraction, the route and
    ``spans``, its coupled stretches by leg (:data:`Spans`)."""
    name: str
    nets: Sequence[str]
    ext: SiChannelResult
    route: SiRoute
    spans: Spans


class _Piece(NamedTuple):
    """A piece of a route, in mm from the driver: its extracted segment (None: none), the region it lies
    over ("": none), and the share of it that is coupled."""
    start_mm: float
    end_mm: float
    segment: Any
    region: str
    share: float


def _line_pieces(line: ApartLine) -> List[_Piece]:
    """The route cut wherever its segment, its region or its coupling changes."""
    out: List[_Piece] = []
    at = 0.0
    for i in line.route.legs:
        leg = next(x for x in line.ext.legs if x.index == i)
        spans = line.spans.get(i, ())
        tiles = [(s.start_mm, s.end_mm, s, "") for s in leg.segments]
        tiles += [(r["start_mm"], r["end_mm"], None, ", ".join(r["kinds"]) or "pad") for r in leg.regions]
        ends = [x for a, b, *_ in (*tiles, *spans) for x in (a, b)]
        cuts = _distinct([0.0, *(x for x in ends if 0.0 < x < leg.track_length_mm), leg.track_length_mm])
        for a, b in zip(cuts, cuts[1:]):
            mid = 0.5 * (a + b)
            _, _, segment, region = next((t for t in tiles if t[0] <= mid <= t[1]), (0.0, 0.0, None, ""))
            share = min(1.0, math.fsum(s for lo, hi, s in spans if lo <= mid <= hi))
            out.append(_Piece(at + a, at + b, segment, region, share))
        at += leg.track_length_mm
    return out


def _distinct(values: Sequence[float]) -> List[float]:
    """Sorted, without those within a rounding of the one before; the last one is kept."""
    out: List[float] = []
    for x in sorted(values):
        if out and x - out[-1] <= ROUNDING_MM:
            continue
        out.append(x)
    return out


def _z0_ends(line: ApartLine, other: ApartLine, seg) -> Tuple[Optional[Tuple[float, float]], List[str], str]:
    """The least and the greatest Z0 ``line`` can have on ``seg``, what blocks it and why its error is no
    bound. The line was extracted with the other one held at 0 V: moving, that one changes the line's L by at
    most kL and its C by at most kC of themselves, kL + kC = 4 Kb, so Z0 by at most 1 / sqrt(1 - 4 Kb)."""
    who = f"{line.name}: "
    if seg is None or seg.z_ohm is None:
        why = "; ".join(seg.blocking) if seg is not None and seg.blocking else "not extracted"
        return None, [f"{who}no Z0 ({why})"], ""
    blocking = [who + x for x in seg.blocking]
    if not seg.estimate_reliable or seg.estimate_pct is None:
        return None, blocking, f"{who}no reliable error on its Z0"
    if seg.electrically_short:
        return None, blocking, f"{who}an electrically short piece, its variation is not measured"
    near = [kb for name, kb in seg.kb.items() if name.split(":", 1)[-1] in other.nets]
    k = 4.0 * max(near, default=seg.next_kb or 0.0)
    if k >= 1.0:
        return None, blocking, f"{who}the coupling to the other line is too strong for a bound"
    off, moved = abs(seg.estimate_pct) / 100.0, 1.0 / math.sqrt(1.0 - k)
    return (seg.z_ohm * (1.0 - off) / moved, seg.z_ohm * (1.0 + off) * moved), blocking, ""


def _apart_values(p: ApartLine, n: ApartLine, a, b) -> Dict[str, Any]:
    """Zdiff and Zcm of P on its segment ``a`` and N on ``b``, with their errors: Z0(P) + Z0(N) and the two in
    parallel."""
    (at_p, block_p, why_p), (at_n, block_n, why_n) = _z0_ends(p, n, a), _z0_ends(n, p, b)
    out: Dict[str, Any] = {"blocking": block_p + block_n,
                           "error_reason": "; ".join(x for x in (why_p, why_n) if x),
                           "z0_p_ohm": getattr(a, "z_ohm", None), "z0_n_ohm": getattr(b, "z_ohm", None)}
    zp, zn = out["z0_p_ohm"], out["z0_n_ohm"]
    if zp is None or zn is None:
        return out
    for key, of in (("zdiff", lambda x, y: x + y), ("zcm", lambda x, y: x * y / (x + y))):
        value = out[f"{key}_ohm"] = of(zp, zn)
        if at_p is not None and at_n is not None:
            out[f"{key}_error_ohm"] = max(value - of(at_p[0], at_n[0]), of(at_p[1], at_n[1]) - value)
    return dict(out, error_reliable=at_p is not None and at_n is not None)


def apart_sections(p: ApartLine, n: ApartLine, receiver: str = "") -> List[PR.PairApart]:
    """Every stretch of P or N that is in no coupled length, both lines at the same distance from their
    drivers. Listed only: track over a pad, via or branch on either line, and what a span is longer by than
    its section's coupled length: it lies beside the other line, in a section that is judged, wherever that
    line's own length ends (:func:`differing_stretches` checks its copper). Where one line has ended, what
    the other has in no coupled section has no Zdiff."""
    lines = (p, n)
    pieces = [_line_pieces(x) for x in lines]
    cuts = _distinct([x for side in pieces for q in side for x in (q.start_mm, q.end_mm)])
    rows: List[Tuple[str, PR.PairApart]] = []                      # (what stretch it belongs to, the row)
    for a, b in zip(cuts, cuts[1:]):
        mid = 0.5 * (a + b)
        here = [next((q for q in side if q.start_mm <= mid <= q.end_mm), None) for side in pieces]
        alone = [0.0 if q is None else (1.0 - q.share) * (b - a) for q in here]
        if max(alone) <= ROUNDING_MM:
            continue
        there = [q for q in here if q is not None]
        row = PR.PairApart(a, b, *alone, b - a, receiver)
        kind = "line"
        regions = list(dict.fromkeys(q.region for q in there if q.region))
        if regions:
            kind = "listed"
            row.listed = f"over the lines' own copper ({', '.join(regions)}): no line impedance"
        elif all(q.share > 0.0 for q in there):          # also where the other line has ended
            kind = "listed"
            row.listed = PR.INSIDE
        else:
            segments = [None if q is None else q.segment for q in here]
            seen = [s for s in segments if s is not None]
            row.layer = " / ".join(dict.fromkeys(s.layer for s in seen))
            row.width_p_mm, row.width_n_mm = (None if s is None else s.width_mm for s in segments)
            if len(there) == 2:
                for key, value in _apart_values(p, n, *segments).items():
                    setattr(row, key, value)
            else:
                kind = "end"
        rows.append((kind, row))
    _runs(rows, lines)
    return [row for _, row in rows]


#: Two Z0 of one line closer than this (relative) are the same copper: the noise of two meshes.
SAME_Z0 = 2e-3


def _parallel(x: float, y: float) -> float:
    return x * y / (x + y)


def differing_stretches(line: ApartLine, section_z0_ohm: float, section) -> List[PR.PairDiffering]:
    """Where the line's own Z0 (extracted alone) along its spans in one coupled section, ``line.spans``, is
    not the one the section's matrices give it. Zdiff there: the section's, with this line's half moved by the
    difference; Zcm: two lines of twice the section's in parallel, one of them moved as much. The errors add
    the section's and the line's extraction."""
    out: List[PR.PairDiffering] = []
    at = 0.0
    for i in line.route.legs:
        leg = next(x for x in line.ext.legs if x.index == i)
        for lo, hi, _ in sorted(line.spans.get(i, ())):
            for seg in leg.segments:
                a, b = max(lo, seg.start_mm), min(hi, seg.end_mm)
                if b - a <= ROUNDING_MM:
                    continue
                row = PR.PairDiffering(line.name, at + a, at + b, seg.z_ohm, section_z0_ohm)
                if seg.z_ohm is None or seg.estimate_pct is None or not seg.estimate_reliable:
                    row.error_reason = f"{line.name}: no reliable Z0 of its own there"
                else:
                    moved = seg.z_ohm - section_z0_ohm
                    if abs(moved) <= SAME_Z0 * section_z0_ohm:
                        continue
                    off = abs(seg.estimate_pct) / 100.0 * seg.z_ohm
                    even = 2.0 * section.zcm_ohm
                    row.zdiff_ohm = section.zdiff_ohm + moved
                    row.zdiff_error_ohm = section.zdiff_error_ohm + off
                    row.zcm_ohm = _parallel(even, even + moved)
                    row.zcm_error_ohm = section.zcm_error_ohm + max(
                        abs(_parallel(even, even + moved + x) - row.zcm_ohm) for x in (-off, off))
                    row.error_reliable = True
                out.append(row)
        at += leg.track_length_mm
    return out


def _runs(rows: Sequence[Tuple[str, PR.PairApart]], lines: Sequence[ApartLine]) -> None:
    """Each row's ``run_mm``, the length of the touching rows of its kind: a stretch cut into pieces is as
    long as it is. A line's end without a partner is named, unless the whole of it is a short stretch."""
    k = 0
    while k < len(rows):
        last = k
        while last + 1 < len(rows) and rows[last + 1][0] == rows[k][0] \
                and rows[last + 1][1].start_mm - rows[last][1].end_mm <= ROUNDING_MM:
            last += 1
        run = rows[last][1].end_mm - rows[k][1].start_mm
        for kind, row in rows[k:last + 1]:
            row.run_mm = run
            if kind == "end" and run >= SHORT_STRETCH_MM:
                longer, other = lines if row.uncoupled_p_mm > 0.0 else lines[::-1]
                row.blocking = [f"{run:.4g} mm of {longer.name} have no partner: {other.name} is shorter and "
                                "ends before them"]
        k = last + 1


def skew_error_s(t_s, v_p_v, v_n_v, edges, error_v: float) -> Optional[float]:
    """What a voltage error of ``error_v`` on each waveform moves the time between their 50 % crossings by, at
    most: the error over each slope at its first 50 % crossing, the two added, the worst edge. None when a
    line has no such crossing in an edge's window, or there is no edge."""
    t = np.asarray(t_s, dtype=float)
    worst = None
    for e in edges:
        inside = (t >= e.t_start_s) & (t <= e.t_end_s)
        total = 0.0
        for wave in (v_p_v, v_n_v):
            x, v = t[inside], np.asarray(wave, dtype=float)[inside]
            if len(x) < 2:
                return None
            above = v >= 0.5 * (v[0] + v[-1])
            at = np.flatnonzero(above[1:] != above[:-1])
            if not len(at):
                return None
            slope = abs(v[at[0] + 1] - v[at[0]]) / (x[at[0] + 1] - x[at[0]])
            total += abs(error_v) / slope
        worst = max(worst or 0.0, total)
    return worst


def coupled_settings(project: Project, quick: bool = False, super_quick: bool = False,
                     target_pct: Optional[float] = None) -> ExtractorSettings:
    """The extractor's settings of a run of coupled lines; the accuracy target, asked for or the project's, is
    refused: it is defined on single lines only."""
    target = S.run_target(project, quick, super_quick, target_pct)
    if target is not None:
        whose = "asked for" if target_pct is not None else "set in si.options.target_pct"
        raise ServiceError(E.INVALID_INPUT, f"the {target:g} % accuracy target ({whose}) is not available "
                           "for coupled lines", "run the quick level (--quick; quick: true in the MCP tool), "
                           "or take si.options.target_pct off the project for the full level")
    return S.project_settings(project, quick, super_quick, target_pct)


# ---------------------------------------------------------------------- the parts across the pair

_VALUES = {CH.RESISTOR: ("resistance_ohm", "R"), CH.CAPACITOR: ("capacitance_f", "C"),
           CH.INDUCTOR: ("inductance_h", "L")}


@dataclass(frozen=True)
class AcrossUse:
    """A confirmed part across the pair: as found on the board, its kind and the value used."""
    part: AcrossPart
    kind: str
    value: float

    def doc(self) -> Dict[str, Any]:
        return {"ref": self.part.ref, "resistance_ohm": None, _VALUES[self.kind][0]: self.value,
                "pins": list(self.part.pins), "from_value": self.part.value}

    def inputs(self):
        """The part for ``build_group``'s ``across_parts``: its pins on P and on N."""
        from coppernicus.engine.si.build import PartInputs
        return PartInputs(self.part.ref, self.kind, "across", _VALUES[self.kind][1], self.value,
                          self.part.pins, self.part.nets)


def propose_across(board, nets_p: Sequence[str], nets_n: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """The ``across_parts`` entries of the R, C and L between the two lines, none confirmed: ``{ref:
    {from_value, confirmed: False, and the value its Value gives, when it can be read}}``."""
    out = {}
    for part in parts_across(board, nets_p, nets_n):
        kind = CH._kind_of(part.ref)
        if kind not in _VALUES:
            continue
        value = CH.parse_value(kind, part.value)
        out[part.ref] = {**({} if value is None else {_VALUES[kind][0]: value}), "from_value": part.value,
                         "confirmed": False}
    return out


def member_nets(board, ch: SiChannel) -> List[str]:
    """The channel's own nets: those it lists, else its driver's net and the nets its ``series_parts`` lead to
    (never through a part across the pair, which the channel's walk would take for a series part)."""
    if ch.nets:
        return list(ch.nets)
    if ch.driver is None:
        return []
    on: Dict[str, Dict[str, str]] = {}                                     # ref -> pin -> net
    for pad in board.snapshot.pads:
        if pad.net and pad.number:
            on.setdefault(pad.footprint, {})[pad.number] = pad.net
    ref, _, pin = ch.driver.pin.partition(".")
    start = on.get(ref, {}).get(pin)
    nets = [] if start is None else [start]
    for net in nets:                                                       # grows as it is walked
        for part in ch.series_parts:
            ends = set(on.get(part, {}).values())
            if net in ends:
                nets += sorted(ends - set(nets))
    return nets


def _ends(p: SiChannel, n: SiChannel) -> Set[str]:
    """The parts the two channels start and end at, or are watched on."""
    return {pin.partition(".")[0] for ch in (p, n) if ch.driver is not None
            for pin in (ch.driver.pin, *(r.pin for r in ch.receivers), *ch.observe)}


def _unknown_parts(board, p: SiChannel, n: SiChannel) -> List[str]:
    """An open point for each part on both lines that is not modelled and not one of their ends: a 2-pin one
    that is no R, C or L (a diode), or one of more than two pins."""
    ends, nets = _ends(p, n), (member_nets(board, p), member_nets(board, n))
    out = [f"{x.ref} (Value {x.value or '-'}) joins {x.nets[0]} and {x.nets[1]} but is not an R, C or L: it "
           "is not modelled" for x in parts_across(board, *nets)
           if x.ref not in ends and CH._kind_of(x.ref) not in _VALUES]
    return out + [f"{ref} has pins on both lines ({', '.join(pins)}) and is not one of their ends: what "
                  "joins them inside it is not modelled"
                  for ref, pins in arrays_across(board, *nets).items() if ref not in ends]


def _across(board, pair: SiPair, p: SiChannel, n: SiChannel, bad, notes: List[str]) -> List[AcrossUse]:
    """The confirmed parts across the pair; ``bad(code, text)`` for each that is found and not entered, not
    confirmed, entered and not there, or without a usable value."""
    nets_p, nets_n = member_nets(board, p), member_nets(board, n)
    shared = sorted(set(nets_p) & set(nets_n))
    if shared:
        bad(E.SI_CHANNEL_INVALID, f"{p.name} and {n.name} share net(s) {', '.join(shared)}: a pair is two "
            "lines with no net in common")
        return []
    proposed = propose_across(board, nets_p, nets_n)
    found = {x.ref: x for x in parts_across(board, nets_p, nets_n) if x.ref in proposed}
    used = []
    for ref, part in found.items():
        entry = pair.across_parts.get(ref)
        what = f"{ref} (Value {part.value or '-'}) between {part.nets[0]} and {part.nets[1]}"
        kind = CH._kind_of(ref)
        key = _VALUES[kind][0]
        if entry is None:
            value = proposed[ref].get(key)
            bad(E.SI_NOT_CONFIRMED, f"{what} has no entry in across_parts; proposed: {ref}: {{{key}: "
                f"{'<value>' if value is None else f'{value:g}'}, from_value: \"{part.value}\", confirmed: "
                "true}, once you have checked it")
            continue
        if not entry.confirmed:
            bad(E.SI_NOT_CONFIRMED, f"{what} is not confirmed")
            continue
        if S._value_changed(entry.from_value, part.value):
            bad(E.SI_VALUE_CHANGED, f"{ref}'s Value on the board is now {part.value.strip() or '(empty)'}; "
                f"it was confirmed from {entry.from_value.strip()}")
            continue
        value = getattr(entry, key)
        if value is None or not math.isfinite(value) or value < 0.0 or value == 0.0:
            why = "0 shorts the pair or is no part" if value == 0.0 else f"give {key}"
            bad(E.SI_CHANNEL_INVALID, f"{what} has no usable value in across_parts: {why}")
            continue
        if part.value.strip() and not (entry.from_value or "").strip():
            notes.append(f"{ref} was confirmed with no from_value: its Value on the board, "
                            f"{part.value.strip()}, is not recorded as confirmed")
        used.append(AcrossUse(part, kind, float(value)))
    for ref in pair.across_parts:
        if ref not in found:
            bad(E.SI_CHANNEL_INVALID, f"{ref} of across_parts is not a 2-pin R, C or L between the nets of "
                f"{p.name} ({', '.join(nets_p)}) and {n.name} ({', '.join(nets_n)})")
    return used


# ---------------------------------------------------------------------- the checks

def _drive_problem(p: SiChannel, n: SiChannel) -> str:
    """Why the two drivers cannot drive one pair, from the project alone ("" when nothing is seen yet)."""
    c_p, c_n = S._channel_corners(p), S._channel_corners(n)
    if c_p != c_n:
        return (f"{p.name} runs at the corners {', '.join(c_p)} and {n.name} at {', '.join(c_n)}: a pair "
                "needs the same corners on both")
    a, b = p.driver, n.driver
    if a.simple is not None and b.simple is not None and not a.model and not b.model:
        return _level_problem(p.name, n.name, (a.simple.v_low_v, a.simple.v_high_v),
                              (b.simple.v_low_v, b.simple.v_high_v), "")
    return ""


def _level_problem(p: str, n: str, a: Tuple[float, float], b: Tuple[float, float], corner: str) -> str:
    swing = max(abs(a[1] - a[0]), abs(b[1] - b[0]))
    if max(abs(a[0] - b[0]), abs(a[1] - b[1])) <= LEVEL_TOL * swing:
        return ""
    return (f"the drivers have different levels{f' at the {corner} corner' if corner else ''}: {p} "
            f"{a[0]:g} to {a[1]:g} V, {n} {b[0]:g} to {b[1]:g} V")


@dataclass
class _Member:
    """P or N as the run goes: its plan, then its extraction (and, for a solve, its prepared channel)."""
    channel: SiChannel
    plan: S.ChannelPlan
    extraction: Optional[SiChannelResult] = None
    prepared: Optional[S.PreparedChannel] = None
    estimate: Dict[str, Any] = field(default_factory=dict)


@dataclass
class _Work:
    """One pair as the run goes."""
    pair: SiPair
    p: _Member
    n: _Member
    receivers: List[Tuple[str, str]]
    across: List[AcrossUse]
    lines: Dict[str, List[G.Line]] = field(default_factory=dict)           # member -> its coupled lines
    coupled: Optional[G.Coupled] = None
    sections: List[PR.PairSection] = field(default_factory=list)
    apart: List[PR.PairApart] = field(default_factory=list)
    turn_delay_s: float = 0.0                          # to the skew, by the coupling at bends in no section
    built: Dict[str, Any] = field(default_factory=dict)                    # corner -> BuiltGroup
    window_stop_s: float = 0.0
    estimate: Dict[str, Any] = field(default_factory=dict)
    corners: List[PR.PairCorner] = field(default_factory=list)
    waves: List[SiCornerWaves] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    open_points: List[str] = field(default_factory=list)                   # not modelled, seen by the checks

    @property
    def members(self) -> Tuple[_Member, _Member]:
        return self.p, self.n

    def launch_s(self, corner: str) -> Tuple[float, float]:
        """How much later than the stimulus P and N launch at ``corner`` (their IBIS file's [Diff Pin])."""
        return S.pair_launch_delays(self.p.prepared, self.n.prepared, corner)[:2]

    def drives(self, corner: str) -> List[G.Member]:
        """The circuit's members: N was prepared with P's stimulus and its own edge, and gets it inverted."""
        return [G.Member(m.prepared, drive, late) for m, drive, late in
                zip(self.members, ("own", "inverted"), self.launch_s(corner))]

    @property
    def probes(self) -> List[Tuple[str, str]]:
        """The pins drawn and written, P's first: the two drivers' pads, then each receiver."""
        return [(self.p.plan.driver, self.n.plan.driver), *self.receivers]


def plan_pair(board, project: Project, pair: SiPair, extract_only: bool) -> _Work:
    """Every check of one pair before anything is solved; raises PairBlocked with all its problems."""
    p, n = project.si.channel(pair.p), project.si.channel(pair.n)
    problems: List[Tuple[str, str]] = []
    hint = ""
    notes: List[str] = []

    def bad(code: str, text: str) -> None:
        problems.append((code, text))
    if not pair.confirmed:
        bad(E.SI_NOT_CONFIRMED, f"{pair.p} and {pair.n} are not confirmed as a pair")
    across = _across(board, pair, p, n, bad, notes)
    receivers: List[Tuple[str, str]] = []
    if p.receivers and n.receivers:
        try:
            receivers = matched_receivers(p, n)
        except S.ChannelBlocked as b:
            bad(b.code, b.text)
    if not extract_only:                   # what the build would refuse only after the extractions
        for ch in (p, dataclasses.replace(n, stimulus=p.stimulus)):
            for end in ([] if ch.driver is None else [ch.driver]) + list(ch.receivers):
                if not end.confirmed:
                    bad(E.SI_NOT_CONFIRMED, f"channel {ch.name}: its end {end.pin} is not confirmed")
            why = S._cannot_simulate(ch, project)
            if why:
                bad(E.SI_CHANNEL_INVALID, f"channel {ch.name}: cannot be simulated: {'; '.join(why)}")
        capacitors = [f"{ref} ({ch.name})" for ch in (p, n) for ref, part in ch.series_parts.items()
                      if part.capacitance_f is not None]
        if capacitors:
            hint = CAPACITOR_HINT
            bad(E.SI_CHANNEL_INVALID, f"{', '.join(capacitors)}: a series part with a capacitor's value: "
                                      "waveforms through it are not simulated in 0.7")
        differs = _drive_problem(p, n) if p.driver is not None and n.driver is not None else ""
        if differs:
            bad(E.SI_CHANNEL_INVALID, differs)
    plans: Dict[str, S.ChannelPlan] = {}
    for ch in (p, n):
        try:
            plans[ch.name], found = _plan_member(board, project, ch, across)
        except EngineError as e:
            found = [(E.SI_CHANNEL_BLOCKED, str(e))]
        problems += [(code, f"channel {ch.name}: {text}") for code, text in found]
    if problems:
        raise PairBlocked(problems, hint)
    if not extract_only and p.stimulus is not None and n.stimulus not in (None, p.stimulus):
        notes.append(f"{n.name}'s own stimulus is not used: N gets the complement of {p.name}'s")
    unknown = _unknown_parts(board, p, n)
    return _Work(pair, _Member(p, plans[p.name]), _Member(n, plans[n.name]), receivers, across,
                 warnings=notes + unknown, open_points=unknown)


class PairBlocked(Exception):
    """Every problem ``(code, text)`` that stops a pair before it is solved; ``hint``: one of its own, before
    the codes'."""

    def __init__(self, problems: Sequence[Tuple[str, str]], hint: str = ""):
        super().__init__("; ".join(t for _, t in problems))
        self.problems, self.hint = list(problems), hint


def _blocked(name: str, problems: Sequence[Tuple[str, str]], hint: str = "") -> Dict[str, Any]:
    codes = [c for c in S.PRIORITY if c in {c for c, _ in problems}]
    general = [] if hint and len(problems) == 1 else [HINTS.get(c, S.HINTS[c]) for c in codes]
    return {"name": name, "code": codes[0], "message": f"not solved: {'; '.join(t for _, t in problems)}",
            "hint": " Also: ".join([hint] * bool(hint) + general)}


def pair_error(e: PairBlocked) -> Tuple[str, str, str]:
    """The (code, text, hint) of a pair that cannot be used."""
    b = _blocked("", e.problems, e.hint)
    return b["code"], str(e), b["hint"]


def _none_left(name: str, blocked: Sequence[Dict[str, Any]]) -> ServiceError:
    """The one error when no pair asked for is left."""
    first = min(blocked, key=lambda b: S.PRIORITY.index(b["code"]))
    text = " ".join(f"{b['message'] if b['code'] in S.OWN_TEXT else b['name'] + ': ' + b['message']}."
                    for b in blocked)
    return ServiceError(first["code"], f"{name}: SI pair(s) not solved. {text}",
                        " Also: ".join(dict.fromkeys(b["hint"] for b in blocked)))


def _chosen(name: str, board, project: Project, asked: Union[str, Sequence[str], None]) -> List[SiPair]:
    """The pairs asked for (None: every one), in order."""
    pairs = project.si.pairs
    if not pairs:
        likely = ", ".join(f"{p} / {n}" for p, n in propose_pairs(board.nets())[:5])
        raise ServiceError(E.INVALID_INPUT, f"{name}: no differential pair in the project (si: pairs:)",
                           "add {name, p, n, confirmed: true} under si: pairs:, p and n two channels of si: "
                           "channels:" + (f"; nets that look like pairs by their names: {likely}" if likely
                                          else ""))
    names = [asked] if isinstance(asked, str) else list(dict.fromkeys(asked)) if asked else None
    if names is None:
        return list(pairs)
    unknown = [x for x in names if project.si.pair(x) is None]
    if unknown:
        raise ServiceError(E.INVALID_INPUT, f"{name}: no SI pair named {', '.join(unknown)}",
                           f"the project's pairs: {', '.join(p.name for p in pairs)}")
    return [project.si.pair(x) for x in names]                             # type: ignore[misc]


# ---------------------------------------------------------------------- the engine, one call each

def _plan_member(board, project: Project, ch: SiChannel, across: Sequence[AcrossUse]
                 ) -> Tuple[S.ChannelPlan, List[Tuple[str, str]]]:
    """P's or N's plan and what blocks it; the confirmed parts ``across`` are not walked through."""
    return S._plan(board, ch, project.si.options.window_mm, [a.part.ref for a in across])


def _extract_member(board, project: Project, m: _Member, stackup, settings, cache, workers, progress,
                    cancelled, said, held) -> None:
    """P or N alone, extracted with no edge time (an extract-only run)."""
    window, plan = project.si.options.window_mm, m.plan
    m.estimate = S.extraction_estimate(board, plan, stackup, settings, window, cache, workers,
                                       cancelled=cancelled)
    if said is not None:
        said(plan.name, {"channel": plan.name, "stage": "extraction", "extraction": dict(m.estimate),
                         "text": f"{plan.name}: extraction {m.estimate['text']}"})
    m.extraction = S._extract(board, plan, stackup, settings, window, cache, m.estimate["workers"],
                              m.estimate, progress, cancelled, held=held)


def _prepare_member(board, project: Project, m: _Member, stackup, settings, cache, workers, progress,
                    cancelled, said, held) -> None:
    """P or N alone, extracted with its driver's edge, its ends assembled at every corner."""
    m.prepared = S.prepare_channel(board, project, m.plan, stackup, settings, project.si.options.window_mm,
                                   cache, workers, progress, cancelled, said, hooks=S.RunHooks(held=held))
    m.extraction, m.estimate = m.prepared.extraction, m.prepared.estimate


def _impedances(matrices):
    from coppernicus.engine.si.coupled import pair_impedances
    return pair_impedances(matrices)


def _measure(t_s, v_p_v, v_n_v, edges):
    from coppernicus.engine.si.measure import measure_pair
    return measure_pair(t_s, v_p_v, v_n_v, edges)


# ---------------------------------------------------------------------- the sections

def _line_offsets(m: _Member, lines: Sequence[G.Line]) -> Dict[int, float]:
    """Line number -> the track from the channel's driver to its start (mm), along the routes; a stub's from
    where it leaves its parent."""
    legs: Dict[int, float] = {}
    for route in m.plan.routes:
        for i, at in zip(route.legs, route.offsets_mm):
            legs.setdefault(i, float(at))
    built = {} if m.prepared is None else {p.index: p for p in m.prepared.extracted[2].paths}

    def start(line: G.Line) -> float:
        on = next((x for x in _on_legs(line, m.plan) if x[0] in legs), None)
        if on is not None:
            return legs[on[0]] + on[3]
        p = built.get(line.index)
        if p is None or p.parent is None:
            return 0.0
        q = built[p.parent]
        before = q.path.steps[:q.path.nodes.index(p.attach_node)] if p.attach_node in q.path.nodes else ()
        return start(G.Line(q.index, q.graph, q.path)) + sum(
            x.edge.length_mm for x in before if x.edge.kind in TRACK_KINDS)
    return {x.index: start(x) for x in lines}


def _walks(m: _Member, lines: Sequence[G.Line]) -> Dict[int, List[Dict[str, Any]]]:
    """A member's copper on the board by line (the ``path`` of the document's ``profile``), as
    ``si.walk_doc`` gives it but with ``from_mm`` / ``to_mm`` counted from the channel's driver, as the
    profile's ``start_mm`` / ``end_mm``."""
    at = _line_offsets(m, lines)
    return {x.index: [dict(step, from_mm=step["from_mm"] + at[x.index], to_mm=step["to_mm"] + at[x.index])
                      for step in S.walk_doc(x.graph, x.path)] for x in lines}


def _pair_sections(geometry, impedances: Sequence[Any], p: str, n: str, offsets: Mapping[int, float],
                   offsets_n: Mapping[int, float]) -> List[PR.PairSection]:
    """Each coupled section for the document: its place along P and N from their drivers, its copper (the
    middle cut's), its impedances. ``p``, ``n``: the members' names; ``offsets``, ``offsets_n``: their
    lines' (:func:`_line_offsets`)."""
    out = []
    for s, z in zip(geometry.sections, impedances):
        span, on_n = (next(x for x in s.spans if x.member == name) for name in (p, n))
        at, at_n = offsets[span.path], offsets_n[on_n.path]
        copper = {x.net: x for x in s.cut.all_copper()}                # a member's line is one piece there
        a, b = copper[s.net_of[p]], copper[s.net_of[n]]
        out.append(PR.PairSection(
            index=s.index, start_mm=at + span.start_mm, end_mm=at + span.end_mm, length_mm=float(s.length_mm),
            layer=" / ".join(dict.fromkeys((a.layer, b.layer))), width_p_mm=a.u1_mm - a.u0_mm,
            width_n_mm=b.u1_mm - b.u0_mm,
            gap_mm=s.gap_mm(p, n) if a.layer == b.layer else None,
            zodd_ohm=z.zodd, zeven_ohm=z.zeven, zdiff_ohm=z.zdiff, zcm_ohm=z.zcm,
            zdiff_error_ohm=z.zdiff_error, zcm_error_ohm=z.zcm_error,
            error_reliable=bool(z.error_reliable), symmetric=bool(z.symmetric),
            blocking=_not_modelled(s), path=span.path, error_reason=z.reason,
            start_n_mm=at_n + on_n.start_mm, end_n_mm=at_n + on_n.end_mm, path_n=on_n.path))
    return out


def _not_modelled(section) -> List[str]:
    """Why a coupled section is not judged whatever its error: no return path under it, or other copper
    between P and N (held at 0 V, it hides most of their coupling, which its own signal would pass on)."""
    out = ["no copper of a confirmed reference net under the pair"] if section.no_reference else []
    return out + [f"copper of {x.net} lies between P and N over {x.length_mm:.4g} mm: only held at 0 V, not "
                  "modelled as a line" for x in section.between]


@dataclass(frozen=True)
class _Z:
    """A section's impedances with its matrices' word on their errors."""
    zodd: float
    zeven: float
    zdiff: float
    zcm: float
    zdiff_error: float
    zcm_error: float
    symmetric: bool
    error_reliable: bool
    reason: str = ""


def _couple(ctx: G.Context, w: _Work, said) -> None:
    """The pair's coupled sections, their matrices and impedances, into ``w``: on the paths of the circuit
    when there is one to build, else on the plans' legs."""
    name, p, n = w.pair.name, w.p.plan.name, w.n.plan.name
    w.lines = {m.plan.name: G.planned_lines(m.plan) if m.prepared is None else G.built_lines(m.prepared)
               for m in w.members}
    w.estimate = {"pair": name, "channels": [dict(m.estimate) for m in w.members], "text": name}
    if not all(w.lines.values()):
        raise S.ChannelBlocked(E.SI_CHANNEL_BLOCKED, "a line of the pair has no track")
    w.coupled = G.couple(ctx, name, {m.plan.name: (m.plan, w.lines[m.plan.name]) for m in w.members})
    ctx.forget()
    sections = w.coupled.geometry.sections
    cuts = len({c.key for s in sections for c in (s.cut_start, s.cut, s.cut_end) if c is not None})
    text = f"{len(sections)} coupled section(s), {cuts} two-conductor cut(s)"
    w.estimate.update(coupled={"sections": len(sections), "cuts": cuts, "text": text}, text=f"{name}: {text}")
    if said is not None:
        said(name, {**w.estimate, "stage": "coupled"})
    w.sections = _pair_sections(
        w.coupled.geometry, [_Z(*_impedances(m), error_reliable=bool(m.error_reliable), reason=m.reason)
                             for m in w.coupled.matrices], p, n,
        _line_offsets(w.p, w.lines[p]), _line_offsets(w.n, w.lines[n]))
    w.apart = _apart(w)
    _folded(ctx, w)
    _check_sections(w)
    _add_turns(w)
    w.warnings += w.coupled.doubts
    if not sections:
        w.warnings.append("P and N run side by side nowhere: they are simulated as two single lines")


def _apart(w: _Work) -> List[PR.PairApart]:
    """The stretches where P or N runs alone on the way to each receiver; what two receivers share is given
    once, with the first."""
    every = [True] * len(w.coupled.geometry.sections)
    spans = [_coupled_spans(w.coupled.geometry, m.plan.name, m.plan, w.lines[m.plan.name], every)
             for m in w.members]
    ways = w.receivers or [tuple(m.extraction.routes[0].receiver for m in w.members)]
    out: List[PR.PairApart] = []
    given: List[Tuple[List[int], List[int]]] = []
    for pins in ways:
        routes = [next(r for r in m.extraction.routes if r.receiver == pin)
                  for m, pin in zip(w.members, pins)]
        rows = apart_sections(*(ApartLine(m.plan.name, list(m.plan.nets), m.extraction, r, s)
                                for m, r, s in zip(w.members, routes, spans)), pins[0])
        shared = 0.0                       # both lines the same legs up to here on an earlier way
        for before in given:
            shared = max(shared, min(_same_mm(m.extraction, r.legs, legs)
                                     for m, r, legs in zip(w.members, routes, before)))
        given.append((routes[0].legs, routes[1].legs))
        out += [x for x in rows if x.end_mm > shared + ROUNDING_MM]
    return out


def _folded(ctx: G.Context, w: _Work) -> None:
    """Into each coupled section, the short changed stretches folded into it (``CoupledSection.lumps``), with
    their own cuts, which :func:`si_group.couple` has solved: in the section's value they are an error over
    its whole length."""
    from coppernicus.engine.si.coupled import section_matrices
    lumps = [(row, s, x) for row, s in zip(w.sections, w.coupled.geometry.sections) for x in s.lumps]
    if not lumps:
        return
    alone = [dataclasses.replace(s, cut=x.cut, cut_start=x.cut_start, cut_end=x.cut_end, lumps=(),
                                 far_changes=x.far_changes, lumped_mm=0.0) for _, s, x in lumps]
    offsets = _line_offsets(w.p, w.lines[w.p.plan.name])
    for (row, s, x), m in zip(lumps, section_matrices(alone, ctx.settings, cache=ctx.cache,
                                                      workers=ctx.workers, cancelled=ctx.cancelled)):
        z = _Z(*_impedances(m), error_reliable=bool(m.error_reliable), reason=m.reason)
        at = offsets[next(q for q in s.spans if q.member == w.p.plan.name).path]
        reason = z.reason if z.symmetric else PR.UNSYMMETRIC_REASON
        row.differing += [PR.PairDiffering(
            "", at + a, at + b, zdiff_ohm=z.zdiff, zcm_ohm=z.zcm, zdiff_error_ohm=z.zdiff_error,
            zcm_error_ohm=z.zcm_error, error_reliable=z.error_reliable and z.symmetric, error_reason=reason)
            for a, b in x.at]


def _check_sections(w: _Work) -> None:
    """Into each coupled section, where along it a line's own Z0 is not the section's."""
    found = w.coupled.geometry
    for k, (section, matrices) in enumerate(zip(w.sections, w.coupled.matrices)):
        if section.zdiff_ohm is None or not section.error_reliable:
            continue                                                       # not judged anyway
        only = [i == k for i in range(len(found.sections))]
        for j, m in enumerate(w.members):
            z0 = math.sqrt(matrices.l_h_per_m[j, j] / matrices.c_f_per_m[j, j])
            spans = _coupled_spans(found, m.plan.name, m.plan, w.lines[m.plan.name], only)
            for route in m.extraction.routes:
                line = ApartLine(m.plan.name, list(m.plan.nets), m.extraction, route, spans)
                section.differing += [x for x in differing_stretches(line, z0, section)
                                      if x not in section.differing]


def _add_turns(w: _Work) -> None:
    """The coupling at bends that no section holds (``turns``): the most it can add to the skew, both lines
    at the worst (``turn_delay_s``), and an open point with the places. What is bounded is its total over the
    bend, not Zdiff at one spot of it: no error of a row can state that."""
    from coppernicus.engine.si.coupled import turn_kb
    geometry, (p, n) = w.coupled.geometry, (m.plan.name for m in w.members)
    if not geometry.turns:
        return
    for t in geometry.turns:
        ways = [turn_kb(t, w.coupled.matrices, a, b) for a, b in ((p, n), (n, p))]
        kb, slow = max(k for k, _ in ways), max(s for _, s in ways)
        w.turn_delay_s += 4.0 * kb * slow * t.length_mm * 1e-3
    at = _line_offsets(w.p, w.lines[p])
    bends: List[List[float]] = []                       # where touching stretches of P make one
    for a, b in sorted((at[x.path] + x.start_mm, at[x.path] + x.end_mm)
                       for t in geometry.turns for x in t.at if x.member == p):
        if bends and a <= bends[-1][1] + ROUNDING_MM:
            bends[-1][1] = max(bends[-1][1], b)
        else:
            bends.append([a, b])
    listed = ", ".join(f"{a:.2f} to {b:.2f} mm ({b - a:.2f} mm long)" for a, b in bends[:MAX_BENDS])
    more = f" and {len(bends) - MAX_BENDS} more" if len(bends) > MAX_BENDS else ""
    text = (f"{PR.BENDS}: {len(bends)} stretch(es) of {p}, at {listed}{more}: track of {n} that is steep to "
            f"them or passes them twice couples and is in no section, so Zdiff at the bend is not known; at "
            f"most {w.turn_delay_s * 1e12:.2g} ps of the skew, in its error")
    w.open_points.append(text)
    w.warnings.append(text)


def _same_mm(ext: SiChannelResult, legs: Sequence[int], before: Sequence[int]) -> float:
    """The track two routes of a line share from the driver on (mm)."""
    total = 0.0
    for i, j in zip(legs, before):
        if i != j:
            break
        total += next(x for x in ext.legs if x.index == i).track_length_mm
    return total


# ---------------------------------------------------------------------- the transient

def check_levels(p: S.PreparedChannel, n: S.PreparedChannel) -> None:
    """The two assembled drivers' levels at every corner (an IBIS driver's are known only now); raises
    :class:`~coppernicus.service.si.ChannelBlocked` when they differ."""
    for c in p.corners:
        a, b = G.view(p, c), G.view(n, c)
        why = _level_problem(p.plan.name, n.plan.name, (a.v_low_v, a.v_high_v),
                             (b.v_low_v, b.v_high_v), c)
        if why:
            raise S.ChannelBlocked(E.SI_CHANNEL_INVALID, why)


def _build_corners(ctx: G.Context, w: _Work, said) -> None:
    """Every corner's circuit, the window and the transient's estimate, into ``w``."""
    p, n = w.p.prepared, w.n.prepared
    for c in p.order or p.corners:
        built = G.build(ctx, w.coupled, w.drives(c), c, across_parts=[a.inputs() for a in w.across])
        S.ecl_pair_levels(built, p, n, c)
        w.built[c] = built
        w.warnings += S.pair_launch_delays(p, n, c)[2]
        w.warnings += [x for x in built.warnings if not x.startswith("coupled geometry: ")]     # the doubts
    w.warnings = list(dict.fromkeys(w.warnings))
    first = next(iter(w.built))
    w.window_stop_s = max(G.window_s(w.drives(c)) for c in w.built)
    t = G.transient_estimate(w.built[first], G.start_step_s(ctx, w.built[first], w.drives(first), first),
                             w.window_stop_s, len(w.built))
    w.estimate = {**w.estimate, "transient": t, "text": f"{w.estimate['text']}; {t['text']}"}
    if said is not None:
        said(w.pair.name, {**w.estimate, "stage": "transient", "text": f"{w.pair.name}: {t['text']}"})


def _first_arrival_s(w: _Work, m: _Member, pin: str) -> float:
    """When the first wave can reach ``pin``: the line's own delay, less what each coupled stretch gains at
    the speed of its fastest mode (on a microstrip the odd mode, which the pair's drive launches, is faster
    than a line alone)."""
    arrival = m.prepared.arrival_s.get(pin, 0.0)
    ext, name, found = m.extraction, m.plan.name, w.coupled.geometry
    route = next(r for r in ext.routes if r.receiver == pin)
    for k, matrices in enumerate(w.coupled.matrices):
        fastest = math.sqrt(min(np.linalg.eigvals(matrices.l_h_per_m @ matrices.c_f_per_m).real))
        spans = _coupled_spans(found, name, m.plan, w.lines[name],
                               [i == k for i in range(len(found.sections))])
        for i in route.legs:
            segments = [s for s in next(x for x in ext.legs if x.index == i).segments
                        if s.delay_s_per_m is not None]
            for a, b, share in spans.get(i, ()) if segments else ():
                near = min(segments, key=lambda s: max(s.start_mm - 0.5 * (a + b), 0.5 * (a + b) - s.end_mm))
                arrival -= share * (b - a) * 1e-3 * max(0.0, near.delay_s_per_m - fastest)
    return max(0.0, arrival)


def _receivers_at(w: _Work, corner: str, times, volts: Mapping[str, Any], error_v: float, step_s: float
                  ) -> List[PR.PairReceiver]:
    """The pair measured at each receiver; ``error_v``: on each voltage (the step's and the joined short
    sections'). The windows start one time step before the earlier of the two lines' first arrivals: the
    levels before an edge are read there, and between two steps a wave is a straight line."""
    from coppernicus.engine.si.measure import edge_windows
    edges = G.view(w.p.prepared, corner).stimulus.edges                    # prepare_channel wants some
    symmetric = [s.symmetric for s in w.sections]
    spans = [_coupled_spans(w.coupled.geometry, m.plan.name, m.plan, w.lines[m.plan.name], symmetric)
             for m in w.members]
    out = []
    for a, b in w.receivers:
        arrival = max(0.0, min(_first_arrival_s(w, m, pin) for m, pin in zip(w.members, (a, b))) - step_s)
        windows = edge_windows([t for t, _ in edges], [d for _, d in edges], float(times[-1]),
                               delay_s=arrival)
        crossing_s = skew_error_s(times, volts[a], volts[b], windows, error_v)
        lines = [delay_error_s(m.extraction, next(r for r in m.extraction.routes if r.receiver == pin), at)
                 for m, pin, at in zip(w.members, (a, b), spans)]
        why = "; ".join(text for _, text in lines if text)
        lines_s = None if why else lines[0][0] + lines[1][0] + w.turn_delay_s
        error_s = None if crossing_s is None or lines_s is None else crossing_s + lines_s
        m = _measure(times, volts[a], volts[b], windows)
        out.append(PR.PairReceiver(a, b, m.v_diff_high_v, m.v_diff_low_v, m.cm_peak_to_peak_v, m.skew_s,
                                   m.skew_n_minus_p_s, error_s, bool(m.skew_reliable), m.skew_reason,
                                   crossing_s, lines_s, why))
    return out


def _run_corners(ctx: G.Context, w: _Work, confirm_large: bool) -> None:
    """The accepted transient of every corner (later ones reuse the first's step), measured, into ``w``."""
    first = None
    done: Dict[str, Tuple[PR.PairCorner, SiCornerWaves]] = {}
    for corner, built in w.built.items():
        what = f"{w.pair.name}: transient, corner {corner}"
        ctx.say(what)
        members = w.drives(corner)
        acc = G.run(ctx, what, built, members, corner, stop_s=w.window_stop_s, first=first,
                    steps=w.estimate["transient"]["steps"], confirm_large=confirm_large)
        first = first or acc
        joined_v = G.merge_error_v(built, members, corner)
        volts: Dict[str, Any] = {}
        for m, pins in zip(w.members, zip(*w.probes)):
            volts.update(G.waves(built, acc, m.plan.name, pins))
        times = acc.result.times_s
        done[corner] = (
            PR.PairCorner(corner, acc.step_s, acc.error_v,
                          _receivers_at(w, corner, times, volts, acc.error_v + joined_v, acc.step_s),
                          bool(acc.within_target), list(acc.warnings) + list(acc.result.warnings), joined_v,
                          w.launch_s(corner)),
            SiCornerWaves(corner, acc.step_s, times, volts))
    declared = [c for c in w.p.prepared.corners if c in done]
    w.corners, w.waves = [done[c][0] for c in declared], [done[c][1] for c in declared]


# ---------------------------------------------------------------------- the run

def with_ps_stimulus(project: Project, pair: SiPair) -> Project:
    """The project with N's stimulus replaced by P's, for preparing N alone (its window, its edges' times);
    the pair's circuit then drives N with the complement."""
    p = project.si.channel(pair.p)
    channels = [dataclasses.replace(c, stimulus=p.stimulus) if c.name == pair.n else c
                for c in project.si.channels]
    out = copy.copy(project)
    out.si = dataclasses.replace(project.si, channels=channels)
    return out


def _coupled_on(w: _Work, m: _Member, route: SiRoute) -> float:
    """The coupled length on ``route`` (mm)."""
    geometry, name = w.coupled.geometry, m.plan.name
    spans = _coupled_spans(geometry, name, m.plan, w.lines[name], [True] * len(geometry.sections))
    return math.fsum(share * (b - a) for i in route.legs for a, b, share in spans.get(i, ()))


def _result(w: _Work, project: Project, super_quick: bool) -> PR.PairResult:
    """The pair for the document: lengths and delays along the route to the first receiver."""
    members = []
    for m in w.members:
        route = m.extraction.routes[0]
        length, delay = route_line(m.extraction, route)
        members.append(PR.PairMember(m.plan.name, list(m.plan.nets), m.plan.driver, list(m.plan.receivers),
                                     length, delay, _coupled_on(w, m, route)))
    own = [f"{m.plan.name}: {x}" for m in w.members
           for x in (S.channel_warnings(m.prepared) if m.prepared is not None else m.extraction.warnings)]
    notes = list(w.coupled.geometry.assumptions) + [a for b in w.built.values() for a in b.assumptions]
    return PR.PairResult(w.pair.name, members[0], members[1], w.sections, dataclasses.asdict(w.pair.limits),
                         [a.doc() for a in w.across], w.corners, super_quick, notes, w.warnings + own,
                         open_points=list(dict.fromkeys([*w.open_points, *w.coupled.doubts])), apart=w.apart)


def _not_solved(name: str, e: BaseException) -> Dict[str, Any]:
    """The entry of a pair that is blocked or failed with ``e``; an error that is not this pair's alone (no
    mesher, cancelled, a service error other than a run too large) is raised."""
    if isinstance(e, PairBlocked):
        return _blocked(name, e.problems, e.hint)
    if isinstance(e, S._IbisProblem):                                      # its own hint, maybe not judged
        return S._blocked_of(name, e)
    if isinstance(e, S.ChannelBlocked):
        return _blocked(name, [(e.code, e.text)])
    if isinstance(e, meshing.MesherUnavailable):
        raise ServiceError(E.MESHER_UNAVAILABLE, e.message, e.hint) from None
    if isinstance(e, Cancelled):
        raise ServiceError(E.CANCELLED, f"SI pair {name} cancelled") from None
    if isinstance(e, ServiceError):
        if e.code != E.SOLVE_TOO_LARGE:
            raise e
        return {"name": name, "code": e.code, "message": e.message, "hint": e.hint}
    return S._failed(name, e)


def _prepare_pair(ctx: G.Context, pr: SiPair, extract_only: bool, said, held) -> _Work:
    """One pair checked, its lines extracted and coupled and, unless ``extract_only``, its circuits built."""
    w = plan_pair(ctx.board, ctx.project, pr, extract_only)
    project = ctx.project if extract_only else with_ps_stimulus(ctx.project, pr)
    step = _extract_member if extract_only else _prepare_member
    for m in w.members:
        S.check_cancel(ctx.cancelled, f"SI pair {pr.name}")
        try:
            step(ctx.board, project, m, ctx.stackup, ctx.settings, ctx.cache, ctx.workers, ctx.progress,
                 ctx.cancelled, said, held)
        except S.ChannelBlocked as b:
            b.text = f"channel {m.plan.name}: {b.text}"
            raise
    if not extract_only:
        check_levels(w.p.prepared, w.n.prepared)
    _couple(ctx, w, said)
    if not extract_only:
        _build_corners(ctx, w, said)
    return w


def solve_pair(project, pair: Union[str, Sequence[str], None] = None, *, extract_only: bool = False,
               confirm_large: bool = False, quick: bool = False, super_quick: bool = False,
               workers: Optional[int] = None, progress: S.Progress = None, cancelled: S.Cancel = None,
               out_dir=None, said: S.Said = None, session: Optional[Session] = None,
               held: Optional[S.SiHeld] = None, target_pct: Optional[float] = None) -> Dict[str, Any]:
    """The project's differential pairs (``pair``: a name, several, or None for every one), as ``coppernicus
    si pair --json`` prints it (module docstring; the shape: ``pair_results.pair_summary``). ``extract_only``:
    the impedances, lengths and delays, no transient. Written into ``out_dir`` (default: this session's
    folder): ``<project>_si_pair.json`` and per pair ``<project>_<pair>_si_pair_zdiff.png`` and, solved,
    ``..._waves.csv`` and ``..._waves.png``. The other options are ``si.solve_si``'s; an accuracy target is
    refused (:func:`coupled_settings`). ``held`` receives P's and N's extractions and copper paths
    (:func:`_walks`) by channel name and the pair's waves by its own."""
    t0 = time.perf_counter()
    session = session or Session()
    with warnings.catch_warnings():        # the loader's go into the document
        warnings.simplefilter("ignore", ProjectWarning)
        path, proj, _, entry = session._open_project(project)
    path = path if path is not None else entry.path
    board = entry.board
    settings = coupled_settings(proj, quick, super_quick, target_pct)
    pairs = _chosen(path.name, board, proj, pair)
    stackup = S.project_stackup(board, proj, path.name)
    n_workers, _ = S.resolve_workers(workers)
    cache = default_cache()
    ctx = G.Context(board, proj, stackup, settings, cache, n_workers, progress, cancelled)
    blocked: List[Dict[str, Any]] = []
    ready: List[_Work] = []

    def guarded(pr, run) -> bool:
        """``run()``; False when the pair is blocked or fails (listed), the others go on."""
        try:
            run()
            return True
        except (Cancelled, EngineError, ValueError, RuntimeError, PairBlocked, S.ChannelBlocked,
                ServiceError) as e:
            blocked.append(_not_solved(pr.name, e))
            return False

    folder: Optional[Path] = None
    with session.solving():
        for pr in pairs:
            S.check_cancel(cancelled, f"SI pair {pr.name}")
            guarded(pr, lambda pr=pr: ready.append(_prepare_pair(ctx, pr, extract_only, said, held)))
        if not ready and not S._all_held(blocked):
            raise _none_left(path.name, blocked)
        big = [w for w in ready if "transient" in w.estimate and S.too_large(w.estimate)]
        if big and not confirm_large:
            raise ServiceError(E.SOLVE_TOO_LARGE, f"{path.name}: SI pair {big[0].estimate['text']}",
                               S.TOO_LARGE_HINT)
        folder = S.out_folder(Path(out_dir) if out_dir else session.out_dir() / "si")
        solved = ready if extract_only else [
            w for w in ready
            if guarded(w.pair, lambda w=w: _run_corners(ctx, w, confirm_large))]
    if not solved and not S._all_held(blocked):
        raise _none_left(path.name, blocked)
    if held is not None:
        _hold(held, solved, folder)
    doc = _document(path, proj, solved, blocked, [p.name for p in pairs], folder, stackup, super_quick)
    doc["estimate"] = {"pairs": [w.estimate for w in ready]}
    doc["stats"] = {"total_s": time.perf_counter() - t0, "pairs": len(solved)}
    S.stamp_level(doc, proj, quick, super_quick, sections=doc["pairs"],
                  target_pct=target_pct if target_pct == S.FULL_LEVEL_PCT else None)
    doc = meshing.stamp(doc, xsection.MESHER)
    summary = folder / f"{safe_file_name(path.stem)}_si_pair.json"
    doc["summary_file"] = summary.resolve().as_posix()
    text = json.dumps(C.jsonable(doc), indent=1, ensure_ascii=False, allow_nan=False)
    try:
        summary.write_text(text, encoding="utf-8")
    except OSError as e:
        raise S.write_error(folder, e) from None
    return json.loads(text)


def export_pair_spice(project, pair: str, path=None, *, corner: Optional[str] = None,
                      confirm_large: bool = False, out_dir=None, workers: Optional[int] = None,
                      progress: S.Progress = None, cancelled: S.Cancel = None,
                      session: Optional[Session] = None, target_pct: Optional[float] = None
                      ) -> Dict[str, Any]:
    """The ngspice netlist of a pair at one corner, as ``coppernicus si export --pair NAME --spice PATH``
    prints it (called by ``si.si_export_spice``): the circuit of :func:`solve_pair` at the project's own
    level, solved at every corner and written at the accepted step. The arguments, the file and the keys of
    the result are ``si_export_spice``'s, with ``pair`` in place of ``channel``."""
    from coppernicus.engine.si.spice_export import SpiceExportError, export_spice
    t0 = time.perf_counter()
    session = session or Session()
    if path is not None:                                                   # before any work
        S._check_spice_suffix(path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ProjectWarning)
        path_p, proj, _, entry = session._open_project(project)
    path_p = path_p if path_p is not None else entry.path
    settings = coupled_settings(proj, target_pct=target_pct)
    (pr,) = _chosen(path_p.name, entry.board, proj, pair)
    ch = proj.si.channel(pr.p)
    corners = S._channel_corners(ch)
    corner = corner or ("typ" if S.uses_ibis(ch) else S.NOMINAL)
    if corner not in corners:
        raise ServiceError(E.INVALID_INPUT, f"{path_p.name}: pair {pr.name} has no corner {corner!r} (its "
                           f"corners: {', '.join(corners)})", f"give one of {', '.join(corners)} (--corner)")
    stackup = S.project_stackup(entry.board, proj, path_p.name)
    ctx = G.Context(entry.board, proj, stackup, settings, default_cache(), S.resolve_workers(workers)[0],
                    progress, cancelled)
    stem = safe_file_name(path_p.stem)
    bases, _ = S.file_bases(stem, [p.name for p in proj.si.pairs], set())
    out = S._spice_path(path, Path(out_dir) if out_dir else session.out_dir() / "si", stem,
                        f"{bases[pr.name]}_pair", corner)
    with session.solving():
        try:
            w = _prepare_pair(ctx, pr, False, None, None)
            if S.too_large(w.estimate) and not confirm_large:
                raise ServiceError(E.SOLVE_TOO_LARGE, f"{path_p.name}: SI pair {w.estimate['text']}",
                                   S.TOO_LARGE_HINT)
            _run_corners(ctx, w, confirm_large)
        except (Cancelled, EngineError, ValueError, RuntimeError, PairBlocked, S.ChannelBlocked) as e:
            raise _none_left(path_p.name, [_not_solved(pr.name, e)]) from None
    built, run = w.built[corner], next(c for c in w.corners if c.corner == corner)
    swing = G.swing_v(w.drives(corner), corner)
    said = [f"pair {pr.name}, corner {corner}, of {path_p.name}: P is {w.p.plan.name}, N is "
            f"{w.n.plan.name} with the stimulus inverted; written at the accepted step "
            f"{run.step_s:.6g} s (the native run's timestep error {run.step_error_v:.3g} V, "
            f"{100.0 * run.step_error_v / swing:.3g} % of the swing) to the window's end "
            f"{w.window_stop_s:.6g} s",
            *PR.ASSUMPTIONS, RUN_NOTE, *built.assumptions, *stackup.assumptions,
            *(a for m in w.members for a in m.extraction.assumptions)]
    warned = [*proj.load_warnings, *(f"stackup: {x}" for x in stackup.warnings), *S.pi_copper_warning(proj),
              *w.warnings, *run.warnings]
    try:
        net = export_spice(built.circuit, step_s=run.step_s, stop_s=w.window_stop_s,
                           title=S._ascii(f"pair {pr.name}, corner {corner} ({path_p.name})"),
                           assumptions=list(dict.fromkeys(map(S._ascii, said))),
                           warnings=list(dict.fromkeys(map(S._ascii, warned))))
    except SpiceExportError as e:
        raise ServiceError(E.SOLVE_FAILED, f"{path_p.name}: pair {pr.name} cannot be exported: {e}",
                           S.HINTS[E.SOLVE_FAILED]) from None
    try:
        out.write_bytes(net.text.encode("ascii"))
    except OSError as e:
        raise S.write_error(out.parent, e) from None
    doc = {"kind": "si_export", "project": path_p.name, "pair": pr.name, "corner": corner,
           "netlist_file": out.resolve().as_posix(), "size_bytes": len(net.text.encode("ascii")),
           "step_s": net.step_s, "stop_s": net.stop_s,
           "probes": {pin: f"v({net.node_names[built.probes[m.plan.name][pin]]})"
                      for m, pins in zip(w.members, zip(*w.probes)) for pin in pins},
           "accuracy": {"timestep_err_v": run.step_error_v,
                        "timestep_err_pct_of_swing": 100.0 * run.step_error_v / swing,
                        "within_target": run.step_error_within_target, "merge_err_v": run.merge_error_v},
           "assumptions": list(net.assumptions), "warnings": list(net.warnings),
           "versions": {"coppernicus": coppernicus.__version__, "extractor": EXTRACTOR_VERSION},
           "stats": {"total_s": time.perf_counter() - t0}}
    return json.loads(json.dumps(C.jsonable(doc), ensure_ascii=False, allow_nan=False))


def _hold(held: S.SiHeld, solved: Sequence[_Work], folder: Path) -> None:
    for w in solved:
        for m in w.members:
            held.extractions[m.plan.name] = m.extraction
            held.walks[m.plan.name] = _walks(m, w.lines[m.plan.name])
        if w.waves:
            held.waves[w.pair.name] = list(w.waves)
    held.keep_only([x for w in solved for x in (w.pair.name, w.p.plan.name, w.n.plan.name)])
    held.out_dir = folder


def _document(path: Path, project: Project, solved: Sequence[_Work], blocked: Sequence[Dict[str, Any]],
              names: Sequence[str], folder: Path, stackup, super_quick: bool) -> Dict[str, Any]:
    """The solved pairs' files, and the document of them and the blocked ones."""
    stem = safe_file_name(path.stem)
    bases, _ = S.file_bases(stem, [p.name for p in project.si.pairs], set())
    docs = []
    try:
        for w in solved:
            base = folder / f"{stem}_{bases[w.pair.name]}_si_pair"
            files = {}
            if w.waves:
                files["waveform_csv"] = PR.write_pair_wave_csv(
                    w.waves, w.probes, base.with_name(base.name + "_waves.csv"),
                    disclaimer=SI.SUPER_QUICK_DISCLAIMER if super_quick else None)
                files["waveform_png"] = PR.write_pair_wave_png(
                    w.waves, w.probes, base.with_name(base.name + "_waves.png"),
                    title=f"{w.pair.name}: waveforms")
            result = _result(w, project, super_quick)
            files["zdiff_png"] = PR.write_zdiff_png(PR.pair_doc(result),
                                                    base.with_name(base.name + "_zdiff.png"))
            docs.append(PR.pair_doc(result, {k: Path(v).resolve().as_posix() for k, v in files.items()}))
    except OSError as e:
        raise S.write_error(folder, e) from None
    return PR.pair_summary(
        docs, blocked, names, project=path.name if project.path is not None else "",
        board=project.board_path().name,
        assumptions=[*PR.ASSUMPTIONS, *([RUN_NOTE] if any(w.corners for w in solved) else []),
                     *stackup.assumptions,
                     *(a for w in solved for m in w.members for a in m.extraction.assumptions)],
        warnings=[f"{path.name}: {x}" for x in project.load_warnings]
        + [f"stackup: {x}" for x in stackup.warnings] + S.pi_copper_warning(project),
        versions={"coppernicus": coppernicus.__version__, "extractor": EXTRACTOR_VERSION})
