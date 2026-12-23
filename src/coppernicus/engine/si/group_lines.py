"""The single lines of a group (0.7.0): what the coupled sections leave to extract, and the whole line again.

A member's path is a chain of line sections (``engine.si.sections``) with regions (pads, vias, branches)
between them. Where a coupled section holds a stretch of it, that section's matrices give its line constants
too: their own terms are the member's L and C with the others at 0 V. So a member is extracted
(:func:`~coppernicus.engine.si.extract.extract_channel` with ``stretches``) only on
:func:`stretches_outside`, and :func:`with_covered` puts the covered stretches back between the extracted
ones. Nothing may be left out: :func:`with_covered` raises unless the two add up to the length of the path's
sections."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any, List, NamedTuple, Sequence, Tuple

import numpy as np

from coppernicus.engine.si.build import POSITION_TOL_MM
from coppernicus.engine.si.coupled import GroupMatrices, coupling
from coppernicus.engine.si.extract import LINE, ChannelExtraction, CutExtraction, LineSegment
from coppernicus.engine.si.sections import EVENT_TOL_MM, Section

C0_M_PER_S = 299792458.0
MU0_EPS0 = 1.0 / C0_M_PER_S ** 2


class Covered(NamedTuple):
    """The stretch of a path (start, end, mm) that a coupled section holds: its matrices, which of their
    members the path is (``member``), each member's net (in their order) and the section's cut key."""
    start_mm: float
    end_mm: float
    matrices: GroupMatrices
    member: str
    nets: Tuple[str, ...]
    cut_key: str


def covered_of(geometry: Any, matrices: Sequence[GroupMatrices], member: str, path: int) -> List[Covered]:
    """The stretches of ``member``'s path ``path`` in the coupled sections of ``geometry``, in path order. A
    section with no copper of a confirmed reference in its cut, or only too far from the member, holds none:
    its matrices depend on the solver's box, so the line is extracted there alone and refused as a single line
    is."""
    out = []
    for s, m in zip(geometry.sections, matrices, strict=True):
        if s.no_reference or member in m.no_reference:
            continue
        nets = tuple(s.net_of[n] for n in m.members)
        out += [Covered(x.start_mm, x.end_mm, m, member, nets, s.cut.key) for x in s.spans
                if (x.member, x.path) == (member, path)]
    return sorted(out, key=lambda c: (c.start_mm, c.end_mm))


def stretches_outside(length_mm: float, covered: Sequence[Covered]) -> List[Tuple[float, float]]:
    """The stretches of a path of ``length_mm`` that ``covered`` (in path order) leaves, those within
    the builder's tolerance (POSITION_TOL_MM) not among them."""
    out, at = [], 0.0
    for c in covered:
        if c.start_mm - at > POSITION_TOL_MM:
            out.append((at, c.start_mm))
        at = max(at, c.end_mm)
    if length_mm - at > POSITION_TOL_MM:
        out.append((at, length_mm))
    return out


def with_covered(ext: ChannelExtraction, covered: Sequence[Covered]) -> ChannelExtraction:
    """``ext`` (the extraction of :func:`stretches_outside`) with a segment for every part of a section that a
    coupled section holds, its constants and their errors from the matrices, in path order. The extracted
    stretches with no reliable error are counted in a warning. Raises RuntimeError when a piece of a section
    is in neither, or in two."""
    unsure = [s.length_mm for s in ext.segments if not s.estimate_reliable]
    if unsure:
        said = (f"{len(unsure)} stretch(es), {math.fsum(unsure):.4g} mm in all, with no reliable error on "
                "their line constants")
        ext = replace(ext, warnings=(*ext.warnings, said))
    if not covered:
        return ext
    segments = list(ext.segments)
    sections = ext.sections.sections
    k = 0
    for c in covered:
        got = None
        while k and sections[k - 1].end_mm > c.start_mm:              # spans may share a section
            k -= 1
        while k < len(sections) and sections[k].start_mm < c.end_mm:
            s = sections[k]
            k += 1
            a, b = max(c.start_mm, s.start_mm), min(c.end_mm, s.end_mm)
            if b - a <= 0.0:
                continue
            last = segments[-1] if got is not None else None
            if last is not None and a - last.end_mm <= EVENT_TOL_MM and (
                    last.layer, last.width_mm) == (s.layer, s.width_mm):
                segments[-1] = replace(last, end_mm=b, uniform=last.uniform and s.uniform,
                                       spans_sections=(*last.spans_sections, s.index))
                continue
            got = _constants(c, ext.settings) if got is None else got
            segments.append(_segment(s, a, b, c, got))
    segments.sort(key=lambda x: (x.start_mm, x.end_mm))
    _check(ext, segments)
    return replace(ext, segments=tuple(replace(x, index=i) for i, x in enumerate(segments)))


def _segment(s: Section, a: float, b: float, c: Covered, got: CutExtraction) -> LineSegment:
    window = max(abs(u) for u in s.cut.window_mm)
    return LineSegment(
        index=0, section=s.index, start_mm=a, end_mm=b, layer=s.layer, layer_id=s.layer_id,
        width_mm=s.width_mm, uniform=s.uniform, depth=0, window_mm=window, default_window_mm=window,
        window_reasons=(), cut_keys=(c.cut_key,) * 3, extraction=got, variation_pct=None,
        next_neighbour=None, next_kb=None, spans_sections=(s.index,))


def _constants(c: Covered, settings: Any) -> CutExtraction:
    """The member's line constants in its section's matrices, as an extraction with itself first. The error of
    Z = sqrt(L / C) and of the delay sqrt(L C): half the sum of L's and C's own (relative). The dielectric
    loss and the skin factor are not in the matrices.

    These are not the single line's Z0 and delay. Here the other members, and the neighbours that are not
    simulated, are held at 0 V; alone, the line sees them open. The two differ by more than the stated error
    (1.5 to 1.8 % on two synthetic boards). They only feed the group's circuit and its estimate: never show
    them as the line's Z0."""
    m = c.matrices
    k = m.members.index(c.member)
    order = [k, *(i for i in range(len(m.members)) if i != k)]
    pick = np.ix_(order, order)
    l_, c_ = m.l_h_per_m[pick], m.c_f_per_m[pick]
    l0, c0 = float(l_[0, 0]), float(c_[0, 0])
    pct = 50.0 * (float(m.l_error_h_per_m[k, k]) / l0 + float(m.c_error_f_per_m[k, k]) / c0)
    delay = math.sqrt(l0 * c0)
    names = (LINE, *(f"neighbour:{c.nets[i]}" for i in order[1:]))
    target = float(settings.control.target_error_pct)
    return CutExtraction(
        cut_key=c.cut_key, cache_key="", names=names, nets=tuple(c.nets[i] for i in order), c_f_per_m=c_,
        c0_f_per_m=MU0_EPS0 * np.linalg.inv(l_), l_h_per_m=l_, c_tand_f_per_m=np.full_like(c_, math.nan),
        z_line_ohm=math.sqrt(l0 / c0), delay_s_per_m=delay, eps_eff_line=(delay * C0_M_PER_S) ** 2,
        z0_ohm=None, pair=None,
        kb=tuple((names[j], abs(coupling(m, c.member, m.members[i]).kb)) for j, i in enumerate(order) if j),
        held=(), floating=(), estimate_pct=pct, estimate_reliable=m.error_reliable is True,
        discretisation_error_pct=pct, truncation_error_pct=0.0, target_error_pct=target,
        within_target=m.error_reliable is True and pct <= target, no_reference=False, weak_reference=False,
        box_mm=(0.0, 0.0, 0.0, 0.0), mesh_nodes=(), solve_s=0.0,
        assumptions=("line constants: the own terms of its coupled section's matrices",),
        warnings=(m.reason,) if m.reason else (), skin_reason="a coupled section's matrices hold none",
        quick=m.level == "quick", super_quick=m.level == "super_quick", from_cache=True)


def _check(ext: ChannelExtraction, segments: Sequence[LineSegment]) -> None:
    """The segments (in path order) hold every section of the path once."""
    at = 0
    for s in ext.sections.sections:
        x = s.start_mm
        while at < len(segments) and segments[at].start_mm < s.end_mm - POSITION_TOL_MM:
            g = segments[at]
            if abs(max(g.start_mm, s.start_mm) - x) > 2 * POSITION_TOL_MM:
                break
            x = min(g.end_mm, s.end_mm)
            if g.end_mm > s.end_mm + POSITION_TOL_MM:                  # goes on in the next section
                break
            at += 1
        if abs(s.end_mm - x) > 2 * POSITION_TOL_MM:
            raise RuntimeError(f"net {ext.net}: the line from {x:.6f} to {s.end_mm:.6f} mm is in no coupled "
                               "section and was not extracted, or it is in two")
    if at < len(segments):
        raise RuntimeError(f"net {ext.net}: a line segment at {segments[at].start_mm:.6f} mm is on no "
                           "section of its path, or on a stretch another one holds")
