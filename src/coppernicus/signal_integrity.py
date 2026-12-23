"""SI results (0.6): the channel proposal, the line extraction, the solve and the sweep as
documents, the judgement of each section's line impedance and of each receiver's waveforms, the
accuracy, text, CSV and the PNGs (no engine, no Qt).

What is judged (owner rulings of Task 1.8's fix round): each section's Z0 with its estimated
extraction error, against the channel's own ``limits: {z0_min_ohm, z0_max_ohm}``
(:func:`segment_verdict`). The band Z0 x (1 +- estimate/100) entirely inside the limits passes,
entirely outside fails; a band across a limit, an estimate that is not reliable, or a section that
something blocks (no reference, coupling beyond the largest window, ...) is not judged, with the
reason. The estimate is the extraction's own, not a guaranteed bound (validated at 0.626 x the true
error or more on 966 coarse extractions of 9 LordOfTheOhms cuts:
``engine.si.xsection_accuracy.VALIDATED_ESTIMATE_FACTOR``); the assumptions say so. Without a Z0
limit nothing is judged and the sections are only reported, as everywhere in Coppernicus
(verdicts only against the user's limits, spec D8).

Short stretches are never judged. A section under :data:`SHORT_STRETCH_MM` (``short``), or one
the extractor flags ``electrically_short`` (its own class: one cut at its middle, its reflection
bounded by 2 tau / t_r whatever its impedance; only when an edge time is given: si solve's driver
edge, or si extract's t_r_s), is listed
with its length and estimate and left out of the channel's verdict, whatever its estimate. 0.1 mm
of line at an effective permittivity of about 3 is a delay of about 0.6 ps (0.1 mm x sqrt(3) / c):
electrically short for edges of 100 ps and slower. But a section under 0.1 mm that something blocks
(its variation along it not measured, no reference, coupling beyond the largest window, ...) is
never hidden as a short stretch (owner ruling FA-1 of the Step C fix wave): it is ``no_estimate``
and not judged with the reason, so its channel cannot pass on its other sections. A short stretch
whose estimate is only unreliable, with nothing blocking it, stays a short stretch (owner ruling of
Task 1.8's fix round). The extractor's ``electrically_short`` flag is checked first, as before: its
bound holds whatever the impedance.

The extraction's accuracy (spec A9) is reported, never a verdict: an accuracy shortfall is never a
fail. Each segment falls in one class (:func:`segment_accuracy`): ``within`` (the extractor's own
within-target flag), ``electrically_short`` (never within the target), ``no_estimate`` (blocked,
short or not), ``short`` (under 0.1 mm, not within and not blocked), ``above`` (a reliable estimate
above ``si.options.extraction_error_pct``) or ``no_estimate`` (no reliable estimate). The
length-weighted summary is the extractor's ``ChannelExtraction.accuracy()`` of each leg (within
the target, electrically short, the rest), summed over the channel's legs, each counted once; the
classes split the rest. The regions (the line over its own pads, vias and branch points, modelled
as discontinuities) are given apart.

A channel fails when one of its sections fails, else is not judged when a section with a limit is
not judged (or limits are set and no section is long enough to judge), else passes when one
passed, else nothing is judged; the run likewise over its channels, and a blocked channel (not
extracted: its code and hint in its entry) makes the run an ``error``. The CLI maps error, fail,
not judged and pass to exit codes 2, 1, 3 and 0, in that precedence.

A route places the legs of the driver-to-receiver path end to end; a series part is a zero-length
marker between two legs (its own length and parasitics are not in the line); a branch point's
discontinuity, found at the end of the leg into it and at the start of each leg out, is one marker.

Solve verdicts (M2, Task 2.5, spec D8): :func:`corner_verdicts` and :func:`solve_verdict` put the
entries of ``coppernicus.si_verdicts`` (the rules; above the engine, like this module) into the
``si solve`` document: per corner every entry with its source, the ranked measurements and the
corner's verdict; over the corners the channel's verdict, the failed and the not judged entries.
"""

from __future__ import annotations

import csv
import dataclasses
import math
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import yaml

from coppernicus.figure_lock import writes_figure
from coppernicus.results import (
    SiChannelResult,
    SiCornerWaves,
    SiDiscontinuity,
    SiExtractionResult,
    SiLeg,
    SiProposal,
    SiRoute,
    SiSegment,
)
from coppernicus.si_verdicts import Source, Verdict, combine, held, ranked

# Accuracy classes (reported, never a verdict).
WITHIN, ELECTRICALLY_SHORT, SHORT, ABOVE, NO_ESTIMATE, SUPER_QUICK = (
    "within", "electrically_short", "short", "above", "no_estimate", "super_quick")
CLASSES = (WITHIN, ELECTRICALLY_SHORT, SHORT, ABOVE, NO_ESTIMATE, SUPER_QUICK)
#: The super quick level (owner ruling 2026-12-07): every section's and waveform item's verdict is not judged
#: with this reason, and every section's accuracy class is SUPER_QUICK (its estimate reported, never against a
#: target).
SUPER_QUICK_REASON = ("super quick level: indicative values only, no verdict (use --quick or the full level "
                      "to judge)")
#: The disclaimer of every super quick result (owner ruling 2026-12-07): printed by the CLI, the first warning
#: and the ``disclaimer`` key of every document, the first line of its text and HTML report and of each CSV it
#: writes.
SUPER_QUICK_DISCLAIMER = ("Super quick level: each cut is solved on two coarse meshes (8h, 4h) at a fixed "
                          "window; coupling beyond the window is not checked and material ranges are not "
                          "estimated. Values are indicative only: no verdict is given. Use --quick or the "
                          "full level for any decision.")
SUPER_QUICK_NOTE = ("Super quick level: nothing is judged; every section's Z0 and every waveform item are "
                    "indicative only (an item with a limit is listed as not judged).")
# Verdicts: a section's is one of these or SHORT / ELECTRICALLY_SHORT (listed, never judged); a
# run with a blocked channel is ERROR.
PASS, FAIL, NOT_JUDGED, ERROR = "pass", "fail", "not_judged", "error"
EXCLUDED = (SHORT, ELECTRICALLY_SHORT)
#: Below this length a section is a short stretch: listed, never judged (owner ruling of Task 1.8's
#: fix round), unless something blocks it (FA-1: then not judged with the reason). 0.1 mm at an
#: effective permittivity of about 3 is a delay of 0.1e-3 m x sqrt(3) / 299 792 458 m/s, about
#: 0.58 ps: electrically short for edges of 100 ps and slower (a stretch reflects at most
#: 2 tau / t_r of the swing whatever its impedance, about 1.2 % at 100 ps).
SHORT_STRETCH_MM = 0.1
TOUCH_MM = 1e-6                    # markers this close across a branch joint are one
RULE = ("Judged: each section's Z0 with its estimated extraction error (the band Z0 +- estimate) against "
        "the channel's limits z0_min_ohm / z0_max_ohm: inside passes, outside fails, across a limit or "
        "without a reliable estimate not judged; short stretches (under 0.1 mm, or electrically short) are "
        "listed, never judged, but a stretch under 0.1 mm that something blocks is not judged with the "
        "reason. The extraction's accuracy is reported, never a fail. No timing or waveform limit is judged "
        "by si extract.")
NO_LIMIT_NOTE = ("No Z0 limits set (limits: z0_min_ohm, z0_max_ohm): nothing is judged; the sections are "
                 "reported.")


def _f(x: Optional[float]) -> Optional[float]:
    """A finite float, else None (NaN and inf are not numbers in a document)."""
    if x is None:
        return None
    x = float(x)
    return x if math.isfinite(x) else None


def route_name(route: SiRoute) -> str:
    return f"{route.driver} → {route.receiver}"


# ---------------------------------------------------------------------- accuracy

def is_short(seg: SiSegment) -> bool:
    """Under :data:`SHORT_STRETCH_MM` (the extractor's ``electrically_short`` flag is apart)."""
    return seg.length_mm < SHORT_STRETCH_MM


def segment_accuracy(*, within_target: bool, blocking: Sequence[str], estimate_reliable: bool,
                     estimate_pct: Optional[float], target_pct: Optional[float], short: bool,
                     electrically_short: bool = False, super_quick: bool = False) -> Tuple[str, str]:
    """The accuracy class of one segment (module docstring) and why ("" when within the target).
    ``within_target`` is the extractor's flag (a reliable estimate at most the target, nothing
    blocking, not electrically short). Something blocking is checked before ``short`` (FA-1): a
    blocked piece is never hidden as a short stretch. ``super_quick``: a super quick section, never compared
    with a target (SUPER_QUICK, after what blocks it)."""
    if super_quick and not blocking:
        est = "no reliable estimate" if not estimate_reliable or estimate_pct is None else \
            f"estimate {estimate_pct:.3g} %"
        return SUPER_QUICK, f"super quick level ({est}): indicative only, never compared with a target"
    if electrically_short:
        return ELECTRICALLY_SHORT, ("electrically short (the extractor's flag): one cut at its middle, never "
                                    "within the target; listed, never judged")
    if within_target:
        return WITHIN, ""
    if blocking:
        return NO_ESTIMATE, "; ".join(blocking)
    if short:
        est = "no reliable estimate" if not estimate_reliable or estimate_pct is None else \
            f"estimate {estimate_pct:.3g} %"
        return SHORT, f"a short stretch (under {SHORT_STRETCH_MM:g} mm; {est}): listed, never judged"
    if not estimate_reliable or estimate_pct is None:
        return NO_ESTIMATE, "no reliable estimate of the extraction error (not a bound)"
    return ABOVE, f"estimate {estimate_pct:.3g} % above the {target_pct:g} % target (reported, not a fail)"


def classify(seg: SiSegment, ch: SiChannelResult) -> Tuple[str, str]:
    """:func:`segment_accuracy` of ``seg`` in ``ch``."""
    return segment_accuracy(within_target=seg.within_target, blocking=seg.blocking,
                            estimate_reliable=seg.estimate_reliable, estimate_pct=seg.estimate_pct,
                            target_pct=ch.target_pct, short=is_short(seg),
                            electrically_short=seg.electrically_short, super_quick=ch.super_quick)


def z0_band(z_ohm: float, estimate_pct: float) -> Tuple[float, float]:
    """The band Z0 x (1 -+ estimate/100), low and high, in ohms."""
    k = estimate_pct / 100.0
    return z_ohm * (1.0 - k), z_ohm * (1.0 + k)


def _limits_text(lo: Optional[float], hi: Optional[float]) -> str:
    if lo is not None and hi is not None:
        return f"{lo:g}..{hi:g} Ω"
    return f"≥ {lo:g} Ω" if lo is not None else f"≤ {hi:g} Ω"


def segment_verdict(*, short: bool, blocking: Sequence[str], estimate_reliable: bool,
                    estimate_pct: Optional[float], z_ohm: Optional[float], z0_min_ohm: Optional[float],
                    z0_max_ohm: Optional[float], electrically_short: bool = False
                    ) -> Tuple[str, str, Optional[str]]:
    """The Z0 verdict of one section (module docstring), why (always words) and the limit key it
    exceeds or straddles (None otherwise). A short section that something blocks is not judged with
    the reason, never a short stretch (FA-1)."""
    if electrically_short:
        return ELECTRICALLY_SHORT, "electrically short (the extractor's flag): listed, never judged", None
    if short and not blocking:
        return SHORT, f"a short stretch (under {SHORT_STRETCH_MM:g} mm): listed, never judged", None
    reliable = estimate_reliable and estimate_pct is not None and z_ohm is not None
    why = "; ".join(blocking) if blocking else (
        "no Z0 (no reference)" if z_ohm is None else
        "no reliable estimate of its extraction error (not a bound)" if not reliable else "")
    if z0_min_ohm is None and z0_max_ohm is None:
        return NOT_JUDGED, "no Z0 limit set" + (f" ({why})" if why else ""), None
    limits = _limits_text(z0_min_ohm, z0_max_ohm)
    if why:
        return NOT_JUDGED, f"{why}: Z0 not judged against {limits}", None
    lo, hi = z0_band(z_ohm, estimate_pct)                       # type: ignore[arg-type]
    band = f"Z0 {z_ohm:.4g} Ω ± {estimate_pct:.3g} % ({lo:.4g}..{hi:.4g} Ω)"
    if z0_min_ohm is not None and hi < z0_min_ohm:
        return FAIL, f"{band} below z0_min_ohm {z0_min_ohm:g} Ω", "z0_min_ohm"
    if z0_max_ohm is not None and lo > z0_max_ohm:
        return FAIL, f"{band} above z0_max_ohm {z0_max_ohm:g} Ω", "z0_max_ohm"
    if z0_min_ohm is not None and lo < z0_min_ohm:
        return NOT_JUDGED, f"{band} straddles z0_min_ohm {z0_min_ohm:g} Ω", "z0_min_ohm"
    if z0_max_ohm is not None and hi > z0_max_ohm:
        return NOT_JUDGED, f"{band} straddles z0_max_ohm {z0_max_ohm:g} Ω", "z0_max_ohm"
    return PASS, f"{band} within {limits}", None


def verdict_of(seg: SiSegment, ch: SiChannelResult) -> Tuple[str, str, Optional[str]]:
    """:func:`segment_verdict` of ``seg`` against ``ch``'s limits; a super quick channel's: not judged, every
    section (:data:`SUPER_QUICK_REASON`)."""
    if ch.super_quick:
        return NOT_JUDGED, SUPER_QUICK_REASON, None
    return segment_verdict(short=is_short(seg), electrically_short=seg.electrically_short,
                           blocking=seg.blocking, estimate_reliable=seg.estimate_reliable,
                           estimate_pct=seg.estimate_pct, z_ohm=seg.z_ohm, z0_min_ohm=ch.z0_min_ohm,
                           z0_max_ohm=ch.z0_max_ohm)


def has_limits(ch: SiChannelResult) -> bool:
    return ch.z0_min_ohm is not None or ch.z0_max_ohm is not None


def _place(ch: SiChannelResult, leg: SiLeg, seg: SiSegment) -> str:
    return f"{ch.name}: {leg.net} {seg.start_mm:.3f}..{seg.end_mm:.3f} mm of leg {leg.index}"


def _leg_accuracy(leg: SiLeg) -> Dict[str, float]:
    """The extractor's ``ChannelExtraction.accuracy()`` of the leg as the service gave it; for a leg
    built without one, the same sums over its segments."""
    if leg.accuracy:
        return leg.accuracy
    total = math.fsum(s.length_mm for s in leg.segments)
    within = math.fsum(s.length_mm for s in leg.segments if s.within_target)
    short = math.fsum(s.length_mm for s in leg.segments if s.electrically_short)
    return {"length_mm": total, "within_target_mm": within, "electrically_short_mm": short,
            "not_within_target_mm": math.fsum(s.length_mm for s in leg.segments
                                              if not (s.within_target or s.electrically_short))}


def channel_accuracy(ch: SiChannelResult) -> Dict[str, Any]:
    """The channel's length-weighted accuracy (module docstring): the extractor's split of each
    leg summed (within the target, electrically short, the rest) and the rest split by class (short,
    above, no estimate), the % within the target, the short stretches (every section left out of
    the verdict, each with its kind, length and estimate), the regions' length (apart) and the
    largest estimate among the segments within or above the target."""
    lengths = {c: 0.0 for c in CLASSES}
    short: List[Dict[str, Any]] = []
    judged: List[float] = []
    for leg in ch.legs:
        for seg in leg.segments:
            cls, _ = classify(seg, ch)
            lengths[cls] += seg.length_mm
            if cls in (WITHIN, ABOVE) and seg.estimate_pct is not None:
                judged.append(seg.estimate_pct)
            kind = verdict_of(seg, ch)[0]
            if kind in EXCLUDED:
                short.append({"kind": kind, "leg": leg.index, "net": leg.net, "start_mm": seg.start_mm,
                              "end_mm": seg.end_mm, "length_mm": seg.length_mm, "layer": seg.layer,
                              "z_ohm": _f(seg.z_ohm), "estimate_pct": _f(seg.estimate_pct),
                              "estimate_reliable": seg.estimate_reliable, "error_text": seg.error_text,
                              "reflection_bound_pct_of_swing": _f(seg.reflection_bound_pct_of_swing)})
    split = [_leg_accuracy(leg) for leg in ch.legs]
    line = math.fsum(a["length_mm"] for a in split)
    out: Dict[str, Any] = {
        "extraction_target_pct": ch.target_pct,
        "extraction_err_pct": max(judged) if judged else None,
        "line_length_mm": line,
        "within_target_length_mm": math.fsum(a["within_target_mm"] for a in split),
        "electrically_short_length_mm": math.fsum(a["electrically_short_mm"] for a in split),
        "not_within_target_length_mm": math.fsum(a["not_within_target_mm"] for a in split),
        "short_length_mm": lengths[SHORT],
        "above_target_length_mm": lengths[ABOVE],
        "no_estimate_length_mm": lengths[NO_ESTIMATE],
        "super_quick_length_mm": lengths[SUPER_QUICK],
        "region_length_mm": sum(r["end_mm"] - r["start_mm"] for leg in ch.legs for r in leg.regions),
        "short_stretch_mm": ch.short_stretch_mm,
        "short_stretches": short,
        "source": ("the extractor's ChannelExtraction.accuracy() of each leg, summed; the rest split by "
                   "class. extraction_err_pct is the largest estimate among the sections within or above the "
                   "target only: short stretches (each listed with its own estimate in short_stretches) and "
                   "sections without a reliable estimate are not in it"),
    }
    _percentages(out)
    out["text"] = _accuracy_text(out, len(short))
    return out


def _percentages(acc: Dict[str, Any]) -> None:
    line = acc["line_length_mm"]
    for key in ("within_target", "electrically_short", "not_within_target"):
        acc[f"{key}_pct"] = 100.0 * acc[f"{key}_length_mm"] / line if line > 0 else None


def _accuracy_text(acc: Dict[str, Any], n_short: int) -> str:
    pct, line, target = acc["within_target_pct"], acc["line_length_mm"], acc["extraction_target_pct"]
    if pct is None:
        return "no line extracted"
    if target is None:                      # the super quick level: no target
        parts = [f"super quick level: {line:.4g} mm of line, each section's estimate reported, never "
                 "compared with a target"]
    else:
        parts = [f"{pct:.4g} % of the channel length ({line:.4g} mm of line) within the {target:g} % target"]
    if acc["electrically_short_length_mm"] > 0:
        parts.append(f"{acc['electrically_short_length_mm']:.3g} mm electrically short")
    if acc["short_length_mm"] > 0:
        parts.append(f"{acc['short_length_mm']:.3g} mm in short stretches under {SHORT_STRETCH_MM:g} mm")
    if n_short:
        parts.append(f"{n_short} short stretch(es) listed, never judged")
    if acc["above_target_length_mm"] > 0:
        parts.append(f"{acc['above_target_length_mm']:.4g} mm above the target (reported, not a fail)")
    if acc["no_estimate_length_mm"] > 0:
        parts.append(f"{acc['no_estimate_length_mm']:.4g} mm without a reliable estimate")
    return "; ".join(parts)


# ---------------------------------------------------------------------- verdicts

def channel_verdict(ch: SiChannelResult) -> Tuple[str, str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The channel's Z0 verdict (module docstring), its note, the failed sections ``{item, channel,
    net, leg, start_mm, end_mm, layer, limit, limit_ohm, limit_kind, z_ohm, z_low_ohm, z_high_ohm,
    estimate_pct, source, verdict, reason}`` and the sections with a limit not judged ``{item, channel,
    net, leg, start_mm, end_mm, limit, limit_ohm, limit_kind, z_ohm, source, verdict, reason}``.
    ``limit`` is the limit's key name ("z0_min_ohm", None when no one limit is concerned), ``limit_ohm``
    its value; ``z_ohm`` is the section's Z0 (None when not extracted; no bare ``value``: the item is a
    place, so GC3 wants the unit in the key) and ``source`` the user's limit in the waveform entries'
    form (D8; Step D review S M9)."""
    failed: List[Dict[str, Any]] = []
    held: List[Dict[str, Any]] = []
    passed = 0
    limited = has_limits(ch)
    for leg in ch.legs:
        for seg in leg.segments:
            verdict, reason, key = verdict_of(seg, ch)
            where = {"item": _place(ch, leg, seg), "channel": ch.name, "net": leg.net, "leg": leg.index,
                     "start_mm": seg.start_mm, "end_mm": seg.end_mm}
            if verdict == FAIL:
                lo, hi = z0_band(seg.z_ohm, seg.estimate_pct)          # type: ignore[arg-type]
                failed.append({**where, "layer": seg.layer, **_z0_limit(ch, key), "z_ohm": seg.z_ohm,
                               "z_low_ohm": lo, "z_high_ohm": hi,
                               "estimate_pct": seg.estimate_pct, "verdict": FAIL, "reason": reason})
            elif verdict == NOT_JUDGED and limited:
                held.append({**where, **_z0_limit(ch, key), "z_ohm": seg.z_ohm, "verdict": NOT_JUDGED,
                             "reason": reason})
            elif verdict == PASS:
                passed += 1
    if limited and not (failed or held or passed) and not ch.super_quick:
        held.append({"item": f"{ch.name}: no section to judge", "channel": ch.name, "net": "", "leg": None,
                     "start_mm": None, "end_mm": None, **_z0_limit(ch, None), "z_ohm": None,
                     "verdict": NOT_JUDGED,
                     "reason": f"Z0 limits are set but no section of line is {SHORT_STRETCH_MM:g} mm or "
                               "longer (or none was extracted)"})
    if ch.super_quick:
        return NOT_JUDGED, SUPER_QUICK_NOTE, failed, held
    if failed:
        return FAIL, RULE, failed, held
    if held:
        return NOT_JUDGED, RULE, failed, held
    if passed:
        return PASS, RULE, failed, held
    return NOT_JUDGED, NO_LIMIT_NOTE, failed, held


def super_quick_entries(entries: Sequence[Verdict]) -> List[Verdict]:
    """A super quick channel's waveform entries (owner ruling 2026-12-07): every entry with a limit or a
    threshold not judged with :data:`SUPER_QUICK_REASON` (its value, limit and source kept; no outcome, not
    even in its reason: the super quick level gives no verdict); an informational one (no limit set) as it
    is."""
    out = []
    for v in entries:
        if v.ranked_only or v.limit is None:
            out.append(v)
            continue
        out.append(dataclasses.replace(v, verdict=NOT_JUDGED, reason=SUPER_QUICK_REASON))
    return out


def disclaimer_rows(doc_or_text) -> List[List[str]]:
    """The CSV rows that open a super quick result's file: one cell, "# " and the disclaimer; none
    otherwise."""
    text = doc_or_text.get("disclaimer") if isinstance(doc_or_text, dict) else doc_or_text
    return [[f"# {text}"]] if text else []


def _z0_limit(ch: SiChannelResult, key: Optional[str]) -> Dict[str, Any]:
    """A Z0 entry's limit: its key name, value (Ω), kind ("min"/"max") and source (the user's
    ``limits.<key>``; every limit set when no one limit is concerned, ``limit`` and ``limit_ohm`` None)."""
    keys = [key] if key else [k for k in ("z0_min_ohm", "z0_max_ohm") if getattr(ch, k) is not None]
    return {"limit": key, "limit_ohm": getattr(ch, key) if key else None,
            "limit_kind": {"z0_min_ohm": "min", "z0_max_ohm": "max"}.get(key or ""),
            "source": Source("user", key=", ".join(f"limits.{k}" for k in keys)).to_dict()}


def extraction_verdict(channels: Sequence[SiChannelResult], blocked: Sequence[Dict[str, Any]] = ()
                       ) -> Tuple[str, str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The run's verdict over ``channels`` and the ``blocked`` ones (error > fail > not judged >
    pass > nothing judged), its note, the failed sections and those with a limit not judged (as
    :func:`channel_verdict`). The CLI maps them to exit codes 2, 1, 3 and 0 (``cli._exit_for_si``)."""
    failed: List[Dict[str, Any]] = []
    held: List[Dict[str, Any]] = []
    verdicts = []
    for ch in channels:
        v, _, f, h = channel_verdict(ch)
        verdicts.append(v)
        failed += f
        held += h
    if blocked:
        names = ", ".join(b["name"] for b in blocked)
        return ERROR, (f"Error: {len(blocked)} channel(s) not extracted ({names}): each one's entry gives "
                       f"its code and hint; the others ran. {RULE}"), failed, held
    if failed:
        return FAIL, RULE, failed, held
    if held:
        return NOT_JUDGED, RULE, failed, held
    if PASS in verdicts:
        return PASS, RULE, failed, held
    return NOT_JUDGED, NO_LIMIT_NOTE, failed, held


def run_accuracy(channels: Sequence[SiChannelResult], target_pct: float) -> Dict[str, Any]:
    """The accuracy over every channel (``accuracy`` of the document): as :func:`channel_accuracy`,
    summed; ``timestep_err_v`` is None (si extract runs no transient; si solve gives each corner's)."""
    accs = [channel_accuracy(ch) for ch in channels]
    keys = ("line_length_mm", "within_target_length_mm", "electrically_short_length_mm",
            "not_within_target_length_mm", "short_length_mm", "above_target_length_mm",
            "no_estimate_length_mm", "super_quick_length_mm", "region_length_mm")
    out: Dict[str, Any] = {"extraction_target_pct": target_pct}
    errs = [a["extraction_err_pct"] for a in accs if a["extraction_err_pct"] is not None]
    out["extraction_err_pct"] = max(errs) if errs else None
    out["timestep_err_v"] = None
    for k in keys:
        out[k] = math.fsum(a[k] for a in accs)
    _percentages(out)
    out["text"] = _accuracy_text(out, sum(len(a["short_stretches"]) for a in accs))
    out["denominator"] = ("the line length of every channel, each leg once (the segments); the regions "
                          "over the channels' own pads, vias and branch points are apart (region_length_mm)")
    return out


# ---------------------------------------------------------------------- routes

def route_markers(ch: SiChannelResult, route: SiRoute) -> List[Dict[str, Any]]:
    """The discontinuities of ``route`` at their place from the driver, with a ``series_part``
    marker at each part between two legs; a branch point's two halves (end of one leg, start of the
    next) are one marker."""
    parts = {p.ref: p for p in ch.series_parts}
    out: List[Dict[str, Any]] = []
    for k, idx in enumerate(route.legs):
        leg, off = ch.legs[idx], route.offsets_mm[k]
        mine = sorted(leg.discontinuities, key=lambda d: (d.start_mm, d.end_mm))
        joint = route.joints[k - 1] if k > 0 else None
        if joint:
            p = parts.get(joint)
            out.append({"kind": "series_part", "start_mm": off, "end_mm": off, "legs": [idx],
                        "items": [joint], "layers": [], "from_value": p.from_value if p else "",
                        "resistance_ohm": p.resistance_ohm if p else None,
                        "capacitance_f": p.capacitance_f if p else None,
                        "inductance_h": p.inductance_h if p else None})
        for j, d in enumerate(mine):
            m = {"kind": d.kind, "start_mm": off + d.start_mm, "end_mm": off + d.end_mm, "legs": [idx],
                 "items": list(d.items), "layers": list(d.layers)}
            prev = out[-1] if out else None
            if (j == 0 and joint == "" and prev is not None and prev["kind"] == d.kind
                    and abs(prev["end_mm"] - m["start_mm"]) <= TOUCH_MM):
                prev["end_mm"] = m["end_mm"]
                prev["legs"] = prev["legs"] + [idx]
                prev["items"] = list(dict.fromkeys(prev["items"] + m["items"]))
                prev["layers"] = list(dict.fromkeys(prev["layers"] + m["layers"]))
                continue
            out.append(m)
    return out


def route_profile(ch: SiChannelResult, route: SiRoute) -> List[Dict[str, Any]]:
    """The route's line, segment by segment from the driver: ``{leg, net, start_mm, end_mm, z_ohm,
    accuracy, verdict}`` (z_ohm None: no reference)."""
    out = []
    for k, idx in enumerate(route.legs):
        leg, off = ch.legs[idx], route.offsets_mm[k]
        for s in leg.segments:
            out.append({"leg": idx, "net": leg.net, "start_mm": off + s.start_mm, "end_mm": off + s.end_mm,
                        "z_ohm": s.z_ohm, "accuracy": classify(s, ch)[0], "verdict": verdict_of(s, ch)[0]})
    return out


# ---------------------------------------------------------------------- the document

def _segment_doc(seg: SiSegment, ch: SiChannelResult) -> Dict[str, Any]:
    cls, reason = classify(seg, ch)
    verdict, why, _ = verdict_of(seg, ch)
    z, est = _f(seg.z_ohm), _f(seg.estimate_pct)
    lo, hi = z0_band(z, est) if z is not None and est is not None else (None, None)
    return {
        "index": seg.index, "start_mm": seg.start_mm, "end_mm": seg.end_mm, "length_mm": seg.length_mm,
        "layer": seg.layer, "width_mm": seg.width_mm, "uniform": seg.uniform, "depth": seg.depth,
        "z_ohm": _f(seg.z_ohm), "delay_s_per_m": _f(seg.delay_s_per_m), "eps_eff": _f(seg.eps_eff),
        "c_f_per_m": _f(seg.c_f_per_m), "l_h_per_m": _f(seg.l_h_per_m),
        "estimate_pct": _f(seg.estimate_pct), "estimate_reliable": seg.estimate_reliable,
        "error_text": seg.error_text, "variation_pct": _f(seg.variation_pct),
        "within_target": seg.within_target, "at_subdivision_limit": seg.at_subdivision_limit,
        "electrically_short": seg.electrically_short,
        "reflection_bound_pct_of_swing": _f(seg.reflection_bound_pct_of_swing),
        "accuracy": cls, "accuracy_reason": reason, "verdict": verdict, "verdict_reason": why,
        "z_low_ohm": lo, "z_high_ohm": hi,
        "window_mm": seg.window_mm, "default_window_mm": seg.default_window_mm,
        "window_reasons": list(seg.window_reasons), "next_neighbour": seg.next_neighbour,
        "next_kb": _f(seg.next_kb), "beyond_probed": seg.beyond_probed,
        "kb": {k: _f(v) for k, v in seg.kb.items()},
        "no_reference": seg.no_reference, "weak_reference": seg.weak_reference,
        "from_cache": seg.from_cache, "blocking": list(seg.blocking),
        # information, not judged (FX-E: Step F review I1, M10)
        "matrix_estimate_pct": _f(seg.matrix_estimate_pct),
        "matrix_estimate_reliable": seg.matrix_estimate_reliable,
        "matrix_c_f_per_m": _f(seg.matrix_c_f_per_m), "matrix_l_h_per_m": _f(seg.matrix_l_h_per_m),
        **({} if seg.cell is None else {"cell": dict(seg.cell)}),       # 0.6.x Task 3.2: an accuracy target's
    }


def _discontinuity_doc(d: SiDiscontinuity) -> Dict[str, Any]:
    return {"kind": d.kind, "start_mm": d.start_mm, "end_mm": d.end_mm, "length_mm": d.end_mm - d.start_mm,
            "layers": list(d.layers), "items": list(d.items), "model": dict(d.model),
            "values": {k: _f(v) for k, v in d.values.items()}, "returns": list(d.returns),
            "arms": list(d.arms), "warnings": list(d.warnings)}


def _leg_doc(leg: SiLeg, ch: SiChannelResult) -> Dict[str, Any]:
    return {"index": leg.index, "net": leg.net, "start": leg.start, "end": leg.end,
            "track_length_mm": leg.track_length_mm, "barrel_length_mm": leg.barrel_length_mm,
            "unique": leg.unique, "segments": [_segment_doc(s, ch) for s in leg.segments],
            "regions": [dict(r, length_mm=r["end_mm"] - r["start_mm"]) for r in leg.regions],
            "discontinuities": [_discontinuity_doc(d) for d in leg.discontinuities],
            "issues": list(leg.issues), "accuracy": dict(leg.accuracy),
            "relevance": [dict(r) for r in leg.relevance]}


def channel_doc(ch: SiChannelResult, files: Tuple[str, str] = ("", "")) -> Dict[str, Any]:
    """One channel of the document (``files``: its CSV and PNG)."""
    refs = ch.reference_nets
    verdict, note, _, _ = channel_verdict(ch)
    return {
        "name": ch.name, "verdict": verdict, "verdict_note": note,
        "z0_limits": {"z0_min_ohm": ch.z0_min_ohm, "z0_max_ohm": ch.z0_max_ohm},
        "nets": list(ch.nets), "driver": ch.driver, "receivers": list(ch.receivers),
        "series_parts": [{"ref": p.ref, "nets": list(p.nets), "pins": list(p.pins),
                          "from_value": p.from_value, "board_value": p.board_value,
                          "resistance_ohm": p.resistance_ohm,
                          "capacitance_f": p.capacitance_f, "inductance_h": p.inductance_h}
                         for p in ch.series_parts],
        "reference_nets": ({k: list(v) for k, v in refs.items()} if isinstance(refs, dict) else list(refs)),
        "accuracy": channel_accuracy(ch),
        "legs": [_leg_doc(leg, ch) for leg in ch.legs],
        "routes": [{"name": route_name(r), "driver": r.driver, "receiver": r.receiver, "legs": list(r.legs),
                    "offsets_mm": list(r.offsets_mm), "joints": list(r.joints), "length_mm": r.length_mm,
                    "markers": route_markers(ch, r)} for r in ch.routes],
        "issues": list(ch.issues), "assumptions": list(ch.assumptions), "warnings": list(ch.warnings),
        "estimate": dict(ch.estimate), "timing_s": dict(ch.timing_s), "counts": dict(ch.counts),
        "csv_file": files[0], "png_file": files[1],
        **({} if ch.target is None else {"target": dict(ch.target)}),     # 0.6.x Task 3.2
    }


def blocked_doc(b: Dict[str, Any]) -> Dict[str, Any]:
    """A channel that was not extracted: its name, verdict ``error`` (``not_judged`` when the entry says
    so: an IBIS model not in the library, Task 3.3) and the error (code, message, hint), as a rail that
    could not be solved is in a project solve."""
    return {"name": b["name"], "verdict": b.get("verdict", ERROR),
            "error": {"code": b["code"], "message": b["message"], "hint": b["hint"]}}


def _in_order(docs: List[Dict[str, Any]], order: Sequence[str], key: str) -> List[Dict[str, Any]]:
    rank = {n: i for i, n in enumerate(order)}
    return sorted(docs, key=lambda d: rank.get(d[key], len(rank)))


def si_summary(result: SiExtractionResult, files: Dict[str, Tuple[str, str]]) -> Dict[str, Any]:
    """The ``si extract`` document (before the service stamps the mesher and the summary file):
    kind, verdict and note, failed, not_judged, accuracy, channels (a blocked one as
    :func:`blocked_doc`, in the order asked for), assumptions, warnings, versions, settings,
    estimate, stats."""
    verdict, note, failed, not_judged = extraction_verdict(result.channels, result.blocked)
    channels = [channel_doc(ch, files.get(ch.name, ("", ""))) for ch in result.channels]
    channels += [blocked_doc(b) for b in result.blocked]
    estimate = [dict(ch.estimate, channel=ch.name) for ch in result.channels]
    estimate += [{"channel": b["name"], "error": blocked_doc(b)["error"]} for b in result.blocked]
    return {
        "kind": "si_extraction",
        "verdict": verdict, "verdict_note": note, "failed": failed, "not_judged": not_judged,
        "accuracy": run_accuracy(result.channels, result.target_pct),
        "channels": _in_order(channels, result.requested, "name"),
        "assumptions": list(dict.fromkeys(result.assumptions)),
        "warnings": list(dict.fromkeys(result.warnings)),
        "versions": dict(result.versions), "settings": dict(result.settings),
        "estimate": {"channels": _in_order(estimate, result.requested, "channel")},
        "stats": dict(result.stats),
    }


# ---------------------------------------------------------------------- solve verdicts (D8)

SOLVE_NOTE = ("Judged (D8): only against the receiver model's IBIS Vinh/Vinl and [Model Spec] overshoot "
              "limits, a JESD8 preset the user chose, or the user's thresholds and limits; every judged item "
              "cites its source. Without a limit an item is ranked and not judged.")


def corner_verdicts(entries: Sequence[Verdict]) -> Dict[str, Any]:
    """One corner's verdict block of the ``si solve`` document (rules: ``coppernicus.si_verdicts``):
    ``verdicts``, every entry as {item, probe, edge, edge_index, value, limit, limit_kind, source,
    verdict, reason} (the unit in the item's name); ``ranked``, the measurements nothing judges, worst
    first; ``verdict`` and ``verdict_note`` (fail > not_judged with a limit > pass > not_judged)."""
    verdict, note = combine(entries)
    return {"verdict": verdict, "verdict_note": note, "verdicts": [v.to_dict() for v in entries],
            "ranked": [v.to_dict() for v in ranked(entries)]}


def solve_verdict(corners: Dict[str, Sequence[Verdict]]) -> Tuple[str, str, List[Dict[str, Any]],
                                                                  List[Dict[str, Any]]]:
    """The channel's verdict over its corners (as :func:`extraction_verdict`): (verdict, note, failed,
    not_judged); each listed entry carries its ``corner``. ``not_judged``: the entries that hold the
    verdict back (``si_verdicts.held``): a limit or threshold set that could not judge (not settled, not
    arrived, nothing measured) or an item that needs thresholds the receiver does not have. An item with
    no limit set is informational, with or without a value (a monotonic edge's ringback with no
    ringback limit), and never listed (Step E review W I4): it stays in the corner's ``verdicts`` with
    its reason."""
    entries = [v for vs in corners.values() for v in vs]
    verdict, _ = combine(entries)
    failed: List[Dict[str, Any]] = []
    not_judged: List[Dict[str, Any]] = []
    for corner, vs in corners.items():
        holding = {id(v) for v in held(vs)}
        for v in vs:
            if v.verdict == FAIL:
                failed.append({"corner": corner, **v.to_dict()})
            elif id(v) in holding:
                not_judged.append({"corner": corner, **v.to_dict()})
    return verdict, SOLVE_NOTE, failed, not_judged


def solve_channel_doc(doc: Dict[str, Any], entries: Dict[str, Sequence[Verdict]], ext: SiChannelResult
                   ) -> Dict[str, Any]:
    """One solved channel's document with its verdict: its Z0 sections (as ``si extract`` judges them)
    with every corner's waveform verdicts (fail > not judged with a limit > pass > nothing judged);
    ``failed`` and ``not_judged`` carry the channel, and ``check``: "z0" or "waveform"."""
    name = doc["name"]
    z_verdict, z_note, z_failed, z_held = channel_verdict(ext)
    w_verdict, w_note, w_failed, w_held = solve_verdict(entries)
    failed = ([{"channel": name, "check": "z0", **x} for x in z_failed]
              + [{"channel": name, "check": "waveform", **x} for x in w_failed])
    held = ([{"channel": name, "check": "z0", **x} for x in z_held]
            + [{"channel": name, "check": "waveform", **x} for x in w_held])
    verdict = (FAIL if failed else NOT_JUDGED if held else PASS if PASS in (z_verdict, w_verdict)
               else NOT_JUDGED)
    return {**doc, "verdict": verdict, "verdict_note": f"{w_note} Z0: {z_note}", "z0_verdict": z_verdict,
            "waveform_verdict": w_verdict, "failed": failed, "not_judged": held}


def solve_summary(channels: Sequence[Tuple[Dict[str, Any], Dict[str, Sequence[Verdict]], SiChannelResult]],
                  blocked: Sequence[Dict[str, Any]], requested: Sequence[str], *, assumptions: Sequence[str],
                  warnings: Sequence[str], versions: Dict[str, Any], estimate: Dict[str, Any],
                  stats: Dict[str, Any], project: str = "") -> Dict[str, Any]:
    """The ``si solve`` document (before the service stamps the mesher and the summary file): kind,
    verdict (error when a channel was blocked, else as :func:`solve_channel_doc` over the channels) and
    note, failed, not_judged, channels (a blocked one as :func:`blocked_doc`, in the order asked for),
    assumptions, warnings, versions, estimate, stats. The CLI maps the verdict to exit codes 2, 1, 3, 0."""
    docs = [solve_channel_doc(doc, entries, ext) for doc, entries, ext in channels]
    failed = [x for d in docs for x in d["failed"]]
    held = [x for d in docs for x in d["not_judged"]]
    held += [{"channel": b["name"], "check": "model", "item": b["error"]["code"], "verdict": NOT_JUDGED,
              "reason": b["error"]["message"]} for b in blocked if b.get("verdict") == NOT_JUDGED]
    errors = [b for b in blocked if b.get("verdict", ERROR) == ERROR]     # a channel not judged is no error
    if errors:
        names = ", ".join(b["name"] for b in errors)
        verdict, note = ERROR, (f"Error: {len(errors)} channel(s) not solved ({names}): each one's entry "
                                "gives "
                                f"its code and hint; the others ran. {SOLVE_NOTE}")
    elif failed:
        verdict, note = FAIL, SOLVE_NOTE
    elif held:
        verdict, note = NOT_JUDGED, SOLVE_NOTE
    elif any(d["verdict"] == PASS for d in docs):
        verdict, note = PASS, SOLVE_NOTE
    else:
        verdict, note = NOT_JUDGED, ("No limits or thresholds set: nothing is judged; the measurements are "
                                     "ranked.")
    out = _in_order(docs + list(blocked), requested, "name")
    return {"kind": "si_solve", "project": project, "verdict": verdict, "verdict_note": note,
            "failed": failed, "not_judged": held, "channels": out,
            "assumptions": list(dict.fromkeys(assumptions)), "warnings": list(dict.fromkeys(warnings)),
            "versions": dict(versions), "estimate": dict(estimate), "stats": dict(stats)}


def ranked_keys(corner: Dict[str, Any]) -> set:
    """The (probe, edge_index, item, limit_kind) of a corner's merely ranked entries (no limit, a value):
    the only entries the verdict tables leave out (the measurements hold them; Step D review S I1)."""
    return {ranked_key(v) for v in corner.get("ranked", [])}


def ranked_key(v: Dict[str, Any]) -> Tuple[Any, ...]:
    """A verdict entry's identity among its corner's entries (as :func:`ranked_keys`)."""
    return (v.get("probe"), v.get("edge_index"), v.get("item"), v.get("limit_kind"))


def z0_entries(ch: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A solved channel's Z0 entries that decide its verdict: its failed, then its not judged."""
    return [x for x in list(ch.get("failed", [])) + list(ch.get("not_judged", [])) if x.get("check") == "z0"]


def _num(x: Any, fmt: str = ".4g", scale: float = 1.0, unit: str = "") -> str:
    if x is None:
        return "–"
    return f"{x * scale:{fmt}}" + (f" {unit}" if unit else "")


def mode_lines(doc: Dict[str, Any]) -> List[str]:
    """The extraction's mode and target in use (owner ruling 2026-12-05) as one line, or none for a document
    without them."""
    mode = doc.get("extraction_mode") or {}
    return [f"Extraction: {mode['text']}"] if mode.get("text") else []


def target_lines(ch: Dict[str, Any], indent: str = "  ") -> List[str]:
    """A channel's accuracy target (0.6.x Task 3.2) as one line: the edge, the cells and the waveform term,
    or the fallback (no edge: the quick level ran); none without a target."""
    t = ch.get("target")
    if not t:
        return []
    if t.get("fallback"):
        return [f"{indent}Accuracy target {t['target_pct']:g} %: {t['fallback']}"]
    return [f"{indent}Accuracy target {t['target_pct']:g} %: {t['cells_count']} cell(s) over "
            f"{t['pieces_count']} piece(s) for t_r {_num(t['t_r_s'], '.4g', 1e12)} ps"
            f"{' (' + t['t_r_source'] + ')' if t.get('t_r_source') else ''}; waveform term 2·B, "
            "one passage of the edge, "
            f"{_num(t['waveform_bound_pct_of_swing'], '.3g')} % of the swing"]


def disclaimer_lines(doc: Dict[str, Any]) -> List[str]:
    """A super quick document's disclaimer as the first line of its text report (owner ruling 2026-12-07), or
    none."""
    return [str(doc["disclaimer"])] if doc.get("disclaimer") else []


def solve_text(doc: Dict[str, Any]) -> List[str]:
    """The ``si solve`` report as lines of text."""
    lines = disclaimer_lines(doc) + [
        "SI solve: each channel's transient at an accepted time step, its measurements and their verdicts "
        "against the receivers' thresholds and the channel's limits (D8)."] + mode_lines(doc)
    for ch in doc["channels"]:
        if "error" in ch:
            e = ch["error"]
            label = "NOT JUDGED" if ch.get("verdict") == NOT_JUDGED else "BLOCKED"   # Task 3.3
            lines.append(f"{label} {ch['name']} ({e['code']}): {e['message']}")
            lines.append(f"  hint: {e['hint']}")
            continue
        st = ch["stimulus"]
        lines.append(f"Channel {ch['name']}: {ch['verdict'].upper()} (Z0 {ch['z0_verdict']}, waveforms "
                     f"{ch['waveform_verdict']}); stimulus {st['kind']}, t_r "
                     f"{_num(st['t_r_s'], '.4g', 1e12)} ps, "
                     f"window {_num(st['window_stop_s'], '.4g', 1e9)} ns")
        lines += target_lines(ch.get("extraction") or {})
        for name, c in ch["corners"].items():
            a = c["accuracy"]
            lines.append(f"  corner {name}: step {_num(c['step_s'], '.4g', 1e12)} ps ({c['halvings']} "
                         "halving(s)); "
                         f"timestep error {_num(a['timestep_err_v'], '.3g', 1e3)} mV = "
                         f"{_num(a['timestep_err_pct_of_swing'], '.3g')} % of the swing (target "
                         f"{_num(a['target_pct_of_swing'], 'g')} %: "
                         f"{'within' if a['within_target'] else 'ABOVE'}); "
                         f"extraction {_num(a['extraction_err_pct'], '.3g')} %"
                         + (f"; cells' waveform term {_num(a['segmentation_err_pct_of_swing'], '.3g')} % "
                            f"(with the step error, {'within' if a['within_budget'] else 'ABOVE'} the "
                            f"{_num(a['waveform_budget_pct_of_swing'], 'g')} % budget)"
                            if "segmentation_err_pct_of_swing" in a else ""))
            for d in c["delays"]:
                lines.append(f"    {d['receiver']} edge {d['edge_index']} ({d['edge']['direction']}): delay "
                             "50 % "
                             f"{_num(d['delay_50_s'], '.4g', 1e12)} ps, to the threshold "
                             f"{_num(d['delay_threshold_last_s'], '.4g', 1e12)} ps")
            skip = ranked_keys(c)
            for v in c["verdicts"]:
                if ranked_key(v) in skip:
                    continue
                src = (v.get("source") or {}).get("text", "")
                lines.append(f"    {v['verdict'].upper():10s} {v['probe']} edge {v['edge_index']} "
                             f"{v['item']}: "
                             f"{_num(v['value'])} (limit {_num(v['limit'])}{', ' + src if src else ''})"
                             + (f" — {v['reason']}" if v.get("reason") else ""))
        for x in z0_entries(ch):
            src = (x.get("source") or {}).get("text", "")
            lines.append(f"  {x['verdict'].upper():10s} Z0 {x['item']}: {_num(x.get('z_ohm'), unit='Ω')} "
                         f"(limit {_num(x.get('limit_ohm'), unit='Ω')}{', ' + src if src else ''}) — "
                         f"{x['reason']}")
        loss = ch.get("loss") or {}
        if loss.get("estimated"):
            lines.append(f"  unmodelled loss at {_num(loss['f_k_hz'], '.3g', 1e-9)} GHz: "
                         f"{_num(loss['lost_pct'], '.3g')} "
                         f"% (up to {_num(loss['lost_upper_pct'], '.3g')} %)"
                         + (" — WARNING" if loss["warn"] else ""))
        lines.append(f"  files: {ch['waveform_csv']}, {ch['waveform_png']}, {ch['z0_png']}")
    lines.append(f"Verdict: {doc['verdict']}. {doc['verdict_note']}")
    for w in doc.get("warnings", []):
        lines.append(f"warning: {w}")
    return lines


SOLVE_CSV_HEADER = ["channel", "check", "corner", "probe", "edge", "edge_index", "item", "value", "limit",
                    "limit_kind", "source", "verdict", "reason"]


def write_solve_csv(doc: Dict[str, Any], path) -> Path:
    """The ``si solve`` verdict table (``--csv``): one row per verdict entry of every channel, the unit
    in each item's name. ``check`` "z0": the Z0 sections that decide the verdict (failed or not judged,
    Step D review S I1), ``probe`` the section's place, ``item`` "z0_ohm", ``value`` its Z0 and ``limit``
    the limit's value; ``check`` "waveform": every entry of every corner, ranked ones included; then per
    corner (Step E fix I1) ``check`` "attention": each measured peak at which an I-V table was
    extrapolated (``item`` the measurement, ``value`` its V, ``reason`` the note; ``verdict`` empty:
    attention is never a verdict) and ``check`` "warning": each of the corner's other run warnings
    (``reason`` its text)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerows(disclaimer_rows(doc))
        w.writerow(SOLVE_CSV_HEADER)
        for ch in doc["channels"]:
            if "error" in ch and ch.get("verdict") == NOT_JUDGED:    # Task 3.3: its model is not there
                w.writerow([ch["name"], "model", "", "", "", "", ch["error"]["code"], "", "", "", "",
                            NOT_JUDGED, ch["error"]["message"]])
            for x in z0_entries(ch):
                w.writerow([ch["name"], "z0", "", x["item"], "", "", "z0_ohm", _cell(x.get("z_ohm")),
                            _cell(x.get("limit_ohm")), x.get("limit_kind") or "",
                            (x.get("source") or {}).get("text", ""), x["verdict"], x.get("reason") or ""])
            for corner, c in ch.get("corners", {}).items():
                for v in c["verdicts"]:
                    w.writerow([ch["name"], "waveform", corner, v["probe"], v["edge"], v["edge_index"],
                                v["item"],
                                _cell(v["value"]), _cell(v["limit"]), v["limit_kind"],
                                (v.get("source") or {}).get("text", ""), v["verdict"], v.get("reason") or ""])
            for corner, c in ch.get("corners", {}).items():        # Step E fix I1
                notes = set()
                for a in c.get("attention", []):
                    notes.add(a["note"])
                    w.writerow([ch["name"], "attention", corner, a["probe"], a["edge"], a["edge_index"],
                                a["measurement"], _cell(a["value_v"]), "", "", "", "", a["note"]])
                for text in c.get("warnings", []):
                    if text not in notes:
                        w.writerow([ch["name"], "warning", corner, "", "", "", "", "", "", "", "", "", text])
    return path


def write_wave_csv(waves: Sequence[SiCornerWaves], path, disclaimer: Optional[str] = None) -> Path:
    """A channel's waveforms: one row per sample of each corner (``corner, time_s``, then each probe's
    ``<pin>_v``), full precision; ``disclaimer`` (a super quick run's) the first row."""
    path = Path(path)
    pins = list(waves[0].voltages_v) if waves else []
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerows(disclaimer_rows(disclaimer))
        w.writerow(["corner", "time_s", *[f"{p}_v" for p in pins]])
        for c in waves:
            cols = [c.voltages_v[p] for p in pins]
            for k, t in enumerate(c.times_s):
                w.writerow([c.corner, repr(float(t)), *[repr(float(col[k])) for col in cols]])
    return path


def draw_waves(fig, waves: Sequence[SiCornerWaves], thresholds: Dict[str, Dict[str, float]], *,
               title: str = "", v_low_v: Optional[float] = None, v_high_v: Optional[float] = None) -> None:
    """A channel's waveforms into ``fig`` (a matplotlib Figure, drawn with the current rc: the app's
    ``theme.plotting()`` themes it): one panel per probe, every corner overlaid, the receiver's thresholds
    dashed and the driver's levels dotted (:func:`write_wave_png`'s PNG is this drawing)."""
    pins = list(waves[0].voltages_v) if waves else []
    n = max(1, len(pins))
    for i, pin in enumerate(pins):
        ax = fig.add_subplot(n, 1, i + 1)
        for c in waves:
            ax.plot([t * 1e9 for t in c.times_s], c.voltages_v[pin], lw=1.0, label=c.corner)
        for name, v in sorted(thresholds.get(pin, {}).items()):
            ax.axhline(v, ls="--", lw=0.8, color="#d62728")
            ax.annotate(name, (1.0, v), xycoords=("axes fraction", "data"), fontsize=7, color="#d62728",
                        ha="right", va="bottom")
        for v in (v_low_v, v_high_v):
            if v is not None:
                ax.axhline(v, ls=":", lw=0.8, color="#7f7f7f")
        ax.set_ylabel(f"{pin} (V)")
        ax.grid(True, lw=0.3)
        if i == 0:
            ax.set_title(f"{title}: waveforms per probe" if title else "waveforms per probe")
            ax.legend(fontsize=7, loc="lower right")
    if pins:
        fig.axes[-1].set_xlabel("time (ns)")


@writes_figure
def write_wave_png(waves: Sequence[SiCornerWaves], thresholds: Dict[str, Dict[str, float]], path, *,
                   title: str = "", v_low_v: Optional[float] = None, v_high_v: Optional[float] = None,
                   dpi: int = 110) -> Path:
    """A channel's waveforms as a PNG (headless): :func:`draw_waves` on a light figure."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    path = Path(path)
    n = max(1, len(waves[0].voltages_v) if waves else 0)
    fig = Figure(figsize=(8.0, 2.4 * n + 0.6), dpi=dpi)
    FigureCanvasAgg(fig)
    draw_waves(fig, waves, thresholds, title=title, v_low_v=v_low_v, v_high_v=v_high_v)
    fig.tight_layout()
    fig.savefig(path)
    return path


def sweep_labelled(label: str, waves: Sequence[SiCornerWaves]) -> List[SiCornerWaves]:
    """A sweep run's waves, each labelled by the run (and its corner when it has several), as the sweep's
    overlay PNGs show them."""
    many = len(waves) > 1
    return [SiCornerWaves(f"{label} {w.corner}" if many else label, w.step_s, w.times_s, w.voltages_v)
            for w in waves]


def draw_sweep_waves(fig, runs: Sequence[Tuple[str, Sequence[SiCornerWaves]]],
                     thresholds: Dict[str, Dict[str, float]], *, kind: str, channel: str = "",
                     v_low_v: Optional[float] = None, v_high_v: Optional[float] = None) -> None:
    """A sweep's overlay of one ``kind`` into ``fig``, as the sweep's ``..._si_sweep_<kind>.png`` draws it:
    ``runs`` the (label, waves) of the runs it shows (the nominal and that kind's, labels as the document's
    ``runs[].label``), each run's corners labelled by the run (:func:`sweep_labelled`), with the reference
    run's ``thresholds`` and driver levels (:func:`draw_waves`)."""
    shown = [w for label, waves in runs for w in sweep_labelled(label, waves)]
    title = f"{channel}: sweep of {kind}" if channel else f"sweep of {kind}"
    draw_waves(fig, shown, thresholds, title=title, v_low_v=v_low_v, v_high_v=v_high_v)


CUT_COLORS = {"signal": "#d62728", "reference": "#7f7f7f", "neighbour": "#1f77b4", "floating": "#bcbd22"}


def draw_cut(ax, cut: Dict[str, Any]) -> None:
    """A segment's cross-section (a ``service.si.cut_doc``) into ``ax``, drawn with the current rc: the
    dielectric bands across the window, shaded and named with their epsilon_r, then each copper rectangle
    coloured by its role (the line, reference, neighbour or floating copper; u across the line, z up, mm).
    The title says when the cut is a representative one (a merged or joined segment's). The solder masks
    (the doc's ``masks``) are not drawn: the app names them under the drawing."""
    from matplotlib.patches import Rectangle
    lo, hi = cut["window_mm"]
    zs = [z for c in cut["copper"] for z in (c["z0_mm"], c["z1_mm"])]
    for k, b in enumerate(cut["dielectrics"]):
        z0, z1 = b["z0_mm"], b["z1_mm"]
        ax.add_patch(Rectangle((lo, z0), hi - lo, z1 - z0, lw=0, alpha=0.12 + 0.06 * (k % 2),
                               color="#2ca02c"))
        er = b.get("epsilon_r")
        ax.annotate(f"{b['name'] or 'dielectric'}" + (f" εr {er:.3g}" if er is not None else ""),
                    (hi, (z0 + z1) / 2), fontsize=6, ha="right", va="center", color="#2ca02c",
                    parse_math=False)                  # a board's name may hold a "$" (no mathtext)
        zs += [b["z0_mm"], b["z1_mm"]]
    seen = set()
    for c in cut["copper"]:
        role = c["role"]
        ax.add_patch(Rectangle((c["u0_mm"], c["z0_mm"]), c["u1_mm"] - c["u0_mm"], c["z1_mm"] - c["z0_mm"],
                               color=CUT_COLORS.get(role, "#8c564b"), lw=0,
                               label=None if role in seen else role))
        seen.add(role)
    ax.set_xlim(lo, hi)
    if zs:
        pad = 0.05 * (max(zs) - min(zs) or 1.0)
        ax.set_ylim(min(zs) - pad, max(zs) + pad)
    ax.set_xlabel("across the line (mm)")
    ax.set_ylabel("z (mm)")
    title = "cross-section of the cut solved"
    if cut.get("representative"):
        title += " (representative: one cut for the merged or joined stretch)"
    ax.set_title(title, fontsize=8)
    if seen:
        ax.legend(fontsize=7, loc="upper right")


# ---------------------------------------------------------------------- sweeps (Task 3.6, D9)

#: The measurements the sweep's comparison gives per run, corner, probe and edge (a unit in each key).
SWEEP_MEASURE_KEYS = ("v_max_v", "v_min_v", "overshoot_v", "undershoot_v", "rise_time_s", "fall_time_s",
                      "t_50_s", "settling_time_s", "ringback_margin_v", "noise_margin_high_v",
                      "noise_margin_low_v")
SWEEP_CSV_HEADER = ["run", "kind", "corner", "probe", "role", "edge_index", "direction", *SWEEP_MEASURE_KEYS,
                    "delay_50_s", "step_s", "timestep_err_pct_of_swing", "extraction_err_pct", "verdict"]


def write_sweep_wave_csv(runs: Sequence[Tuple[str, Sequence[SiCornerWaves]]], path,
                         disclaimer: Optional[str] = None) -> Path:
    """A sweep's waveforms: one row per sample of each run's corners (``run, corner, time_s``, then each
    probe's ``<pin>_v``), full precision; ``runs``: (label, its corners' waves); ``disclaimer`` (a super quick
    sweep's) the first row."""
    path = Path(path)
    first = next((w for _, ws in runs for w in ws), None)
    pins = list(first.voltages_v) if first is not None else []
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerows(disclaimer_rows(disclaimer))
        w.writerow(["run", "corner", "time_s", *[f"{p}_v" for p in pins]])
        for label, waves in runs:
            for c in waves:
                cols = [c.voltages_v[p] for p in pins]
                for k, t in enumerate(c.times_s):
                    w.writerow([label, c.corner, repr(float(t)), *[repr(float(col[k])) for col in cols]])
    return path


def sweep_comparison(runs: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The sweep's comparison: per solved run, corner, probe and edge, the measurements
    (:data:`SWEEP_MEASURE_KEYS`), the pad-to-pad 50 % delay at a receiver, the corner's step and accuracy and
    the run's verdict (the keys of :data:`SWEEP_CSV_HEADER`)."""
    rows = []
    for r in runs:
        if "channel" not in r:
            continue
        for corner, c in r["channel"]["corners"].items():
            acc = c["accuracy"]
            delays = {(d["receiver"], d["edge_index"]): d.get("delay_50_s") for d in c["delays"]}
            for pin, probe in c["probes"].items():
                for k, m in enumerate(probe["edges"]):
                    rows.append({"run": r["label"], "kind": r["kind"], "corner": corner, "probe": pin,
                                 "role": probe["role"], "edge_index": k,
                                 "direction": (m.get("edge") or {}).get("direction"),
                                 **{key: m.get(key) for key in SWEEP_MEASURE_KEYS},
                                 "delay_50_s": delays.get((pin, k)), "step_s": c["step_s"],
                                 "timestep_err_pct_of_swing": acc["timestep_err_pct_of_swing"],
                                 "extraction_err_pct": acc["extraction_err_pct"], "verdict": r["verdict"]})
    return rows


def write_sweep_csv(rows: Sequence[Dict[str, Any]], path, disclaimer: Optional[str] = None) -> Path:
    """The sweep's comparison (:func:`sweep_comparison`) as CSV; ``disclaimer`` (a super quick sweep's) the
    first row."""
    path = Path(path)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerows(disclaimer_rows(disclaimer))
        w.writerow(SWEEP_CSV_HEADER)
        for r in rows:
            w.writerow([_cell(r.get(k)) for k in SWEEP_CSV_HEADER])
    return path


def write_sweep_verdict_csv(doc: Dict[str, Any], path) -> Path:
    """The sweep's verdict table (``si sweep --csv``): :data:`SOLVE_CSV_HEADER` after a ``run`` column, per
    solved run every row ``si solve --csv`` writes for its channel (the Z0 sections that decide the verdict,
    every waveform entry of every corner), and a row per failed run (``check`` "run", ``item`` "error",
    ``source`` its code, ``verdict`` "error", ``reason`` its message): every item that decides the exit."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerows(disclaimer_rows(doc))
        w.writerow(["run", *SOLVE_CSV_HEADER])
        for r in doc["runs"]:
            if "error" in r:
                e = r["error"]
                w.writerow([r["label"], doc.get("channel", ""), "run", "", "", "", "", "error", "", "", "",
                            e["code"], ERROR, e["message"]])
                continue
            ch = r["channel"]
            for x in z0_entries(ch):
                w.writerow([r["label"], ch["name"], "z0", "", x["item"], "", "", "z0_ohm",
                            _cell(x.get("z_ohm")), _cell(x.get("limit_ohm")), x.get("limit_kind") or "",
                            (x.get("source") or {}).get("text", ""), x["verdict"], x.get("reason") or ""])
            for corner, c in ch["corners"].items():
                for v in c["verdicts"]:
                    w.writerow([r["label"], ch["name"], "waveform", corner, v["probe"], v["edge"],
                                v["edge_index"], v["item"], _cell(v["value"]), _cell(v["limit"]),
                                v["limit_kind"], (v.get("source") or {}).get("text", ""), v["verdict"],
                                v.get("reason") or ""])
    return path


def sweep_where(x: Dict[str, Any]) -> str:
    """Where a sweep's deciding entry is (Step E review W M3): ``corner X, edge N (rising)`` from the
    entry's ``corner``, ``edge_index`` and ``edge`` when it has them (a waveform entry), else ""."""
    parts = []
    if x.get("corner"):
        parts.append(f"corner {x['corner']}")
    if x.get("edge_index") is not None:
        parts.append(f"edge {x['edge_index']}" + (f" ({x['edge']})" if x.get("edge") else ""))
    return ", ".join(parts)


def sweep_text(doc: Dict[str, Any]) -> List[str]:
    """The ``si sweep`` report as lines of text: rule D, the runs not run, per run its verdict, step and
    the receivers' key measurements (or its error), every item that decides the exit with its corner and
    edge, the verdict, the files. The estimate is said before the runs (the CLI prints each part as the
    service says it: Step E review W M2), not again here (as ``si solve``'s text)."""
    lines = disclaimer_lines(doc) + [
        f"SI sweep (D9) of channel {doc['channel']}: {', '.join(doc['kinds'])}, one kind at a time around "
        "the nominal.", doc["rule_d"]["text"]] + mode_lines(doc)
    if doc.get("cancelled"):
        lines.append(f"Cancelled: {doc['cancelled']['text']}.")
    for x in doc.get("skipped_runs", []):
        lines.append(f"  NOT RUN {x['label']}: {x['reason']}")
    for r in doc["runs"]:
        if "error" in r:
            e = r["error"]
            lines.append(f"  RUN {r['label']}: ERROR ({e['code']}): {e['message']}")
            lines.append(f"    hint: {e['hint']}")
            continue
        ch = r["channel"]
        cuts = (f"the nominal's extraction reused ({r['counts'].get('reused_cuts', 0)} cut(s), none looked "
                "up)" if r["extraction_from"] else f"cuts solved {r['counts'].get('solves', 0)}, cache hits "
                f"{r['counts'].get('cut_hits', 0)}")
        lines.append(f"  RUN {r['label']}: {r['verdict'].upper()} (Z0 {r['z0_verdict']}, waveforms "
                     f"{r['waveform_verdict']}); {cuts}")
        for name, c in ch["corners"].items():
            a = c["accuracy"]
            lines.append(f"    corner {name}: step {_num(c['step_s'], '.4g', 1e12)} ps"
                         f"{' (reused)' if c.get('reused') else ''}; timestep error "
                         f"{_num(a['timestep_err_pct_of_swing'], '.3g')} % of the swing")
            for d in c["delays"]:
                m = c["probes"][d["receiver"]]["edges"][d["edge_index"]]
                lines.append(f"      {d['receiver']} edge {d['edge_index']}: delay 50 % "
                             f"{_num(d['delay_50_s'], '.4g', 1e12)} ps, overshoot "
                             f"{_num(m.get('overshoot_v'), '.3g')} V, rise "
                             f"{_num(m.get('rise_time_s'), '.4g', 1e12)} ps")
    for tag, items in (("FAIL", doc["failed"]), ("NOT JUDGED", doc["not_judged"])):
        for x in items:
            where = sweep_where(x)
            lines.append(f"  {tag} {x['run']}{', ' + where if where else ''}: {x.get('check')} "
                         f"{x.get('probe', '')} {x['item']}: {x.get('reason') or ''}")
    lines.append(f"Verdict: {doc['verdict']}. {doc['verdict_note']}")
    f = doc["files"]
    lines.append(f"Files: {f['comparison_csv']}, {f['waveform_csv']}, "
                 + ", ".join(f["overlay_png"].values()))
    for w in doc.get("warnings", []):
        lines.append(f"warning: {w}")
    return lines


# ---------------------------------------------------------------------- text

def _z(z: Optional[float]) -> str:
    return "no Z (no reference)" if z is None else f"Z {z:.4g} Ω"


def _part_value(p: Dict[str, Any]) -> str:
    for key, unit in (("resistance_ohm", "Ω"), ("capacitance_f", "F"), ("inductance_h", "H")):
        if p.get(key) is not None:
            return f"{p[key]:g} {unit}"
    return "no value"


def _limits_line(z0: Dict[str, Any]) -> str:
    lo, hi = z0.get("z0_min_ohm"), z0.get("z0_max_ohm")
    if lo is None and hi is None:
        return "  Z0 limits: none (no Z0 limits: nothing is judged; set limits: z0_min_ohm / z0_max_ohm)"
    return f"  Z0 limits {_limits_text(lo, hi)}"


def _segment_tag(s: Dict[str, Any], limited: bool) -> str:
    acc = s["accuracy"] + (f": {s['accuracy_reason']}" if s["accuracy_reason"] else "")
    verdict = s["verdict"]
    label = ("short stretch" if verdict == SHORT else "electrically short" if verdict == ELECTRICALLY_SHORT
             else verdict if limited else "no limit")
    tail = f" — {s['verdict_reason']}" if limited and verdict in (FAIL, NOT_JUDGED) else ""
    return f"[{acc}; Z0 {label}]{tail}"


def si_text(doc: Dict[str, Any]) -> List[str]:
    """The ``si extract`` report as lines of text."""
    lines = disclaimer_lines(doc) + [
        "SI extraction: the channels' line constants, each section's Z0 against the channel's limits, and "
        "the accuracy of the extraction."] + mode_lines(doc)
    for ch in doc["channels"]:
        if "error" in ch:
            e = ch["error"]
            lines.append(f"BLOCKED {ch['name']} ({e['code']}): {e['message']}")
            lines.append(f"  hint: {e['hint']}")
            continue
        lines.append(f"Channel {ch['name']}: nets {', '.join(ch['nets'])}; driver {ch['driver']}; "
                     f"receivers {', '.join(ch['receivers'])}")
        lines.append(_limits_line(ch["z0_limits"]))
        lines += target_lines(ch)
        limited = any(v is not None for v in ch["z0_limits"].values())
        refs = ch["reference_nets"]
        if isinstance(refs, dict):
            lines.append("  Reference nets: " + "; ".join(f"{k}: {', '.join(v) or 'none'}"
                                                          for k, v in refs.items()))
        else:
            lines.append(f"  Reference nets: {', '.join(refs)} (every layer)")
        for p in ch["series_parts"]:
            board, conf = p.get("board_value", ""), p["from_value"]
            value = (f"Value {conf or '-'}" if not board or board == conf
                     else f"Value {board} on the board, confirmed from {conf or 'no from_value'}")
            lines.append(f"  Series part {p['ref']}: {_part_value(p)} ({value}), "
                         f"{p['nets'][0]}–{p['nets'][1]}")
        for r in ch["routes"]:
            hops = []
            for k, idx in enumerate(r["legs"]):
                leg = ch["legs"][idx]
                if k:
                    hops.append(r["joints"][k - 1] or "branch")
                hops.append(f"{leg['net']} {leg['track_length_mm']:.4g} mm")
            lines.append(f"  Route {r['name']}, {r['length_mm']:.4g} mm: " + " | ".join(hops))
        for leg in ch["legs"]:
            lines.append(f"    leg {leg['index']} {leg['net']}: {leg['start']} → {leg['end']}, "
                         f"{leg['track_length_mm']:.4g} mm")
            for s in leg["segments"]:
                delay = (f", delay {s['delay_s_per_m'] * 1e9:.4g} ps/mm"
                         if s["delay_s_per_m"] is not None else "")
                lines.append(f"      {s['start_mm']:.4g}..{s['end_mm']:.4g} mm {s['layer']} "
                             f"{s['width_mm']:.3g} mm: {_z(s['z_ohm'])}{delay}; {s['error_text']} "
                             f"{_segment_tag(s, limited)}")
            if leg["discontinuities"]:
                lines.append("      discontinuities: " + "; ".join(
                    f"{d['kind']} {d['start_mm']:.4g}..{d['end_mm']:.4g} mm" for d in leg["discontinuities"]))
        acc = ch["accuracy"]
        lines.append(f"  Accuracy: {acc['text']}")
        for s in acc["short_stretches"]:
            reliable = s["estimate_reliable"] and s["estimate_pct"] is not None
            est = f"estimate {s['estimate_pct']:.3g} %" if reliable else "no reliable estimate"
            kind = "short stretch" if s["kind"] == SHORT else "electrically short"
            lines.append(f"    {kind}: leg {s['leg']} {s['start_mm']:.4g}..{s['end_mm']:.4g} mm, "
                         f"{s['length_mm']:.3g} mm, {est} (listed, never judged)")
        for r in ch.get("material_ranges", []):                    # Task 3.6: the 4.1 ranges
            lines.append(f"  {r['text']}")
        lines.append(f"  Channel verdict: {ch['verdict']}")
    acc = doc["accuracy"]
    lines.append(f"Accuracy: {acc['text']}")
    for f in doc["failed"]:
        lines.append(f"  FAIL {f['item']}: {f['reason']}")
    for n in doc["not_judged"]:
        lines.append(f"  NOT JUDGED {n['item']}: {n['reason']}")
    lines.append(f"Verdict: {doc['verdict']} ({doc['verdict_note']})")
    s = doc.get("settings", {})
    if s:
        used = ", ".join(f"{e['channel']} {e.get('workers')}"
                         for e in doc.get("estimate", {}).get("channels", []) if "error" not in e)
        lines.append(f"Workers: up to {s.get('workers')} ({s.get('workers_policy', '')}); used: {used}")
    lines.append(f"Assumptions: {len(doc['assumptions'])} (in the summary)")
    for w in doc["warnings"]:
        lines.append(f"warning: {w}")
    return lines


# ---------------------------------------------------------------------- CSV and PNG

CSV_HEADER = ["route", "leg", "net", "kind", "start_mm", "end_mm", "length_mm", "layer", "width_mm", "z_ohm",
              "delay_s_per_m", "eps_eff", "estimate_pct", "estimate_reliable", "accuracy", "verdict", "items",
              "note"]


def _cell(x: Any) -> str:
    if x is None:
        return ""
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, float):
        return "" if not math.isfinite(x) else repr(x)
    return str(x)


def _row(**cells) -> List[Any]:
    """A CSV row from cells by header name (the others empty)."""
    return [cells.get(h) for h in CSV_HEADER]


def _marker_value(m: Dict[str, Any]) -> str:
    units = (("resistance_ohm", "Ω"), ("capacitance_f", "F"), ("inductance_h", "H"))
    value = next((f"{m[k]:g} {u}" for k, u in units if m.get(k) is not None), "")
    return " ".join(x for x in (value, m.get("from_value", "")) if x)


def write_csv(ch: SiChannelResult, path) -> Path:
    """One row per segment, region, discontinuity and series part of each route, at its place from
    the driver (:data:`CSV_HEADER`)."""
    path = Path(path)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerows(disclaimer_rows(SUPER_QUICK_DISCLAIMER if ch.super_quick else None))
        w.writerow(CSV_HEADER)
        for r in ch.routes:
            name = route_name(r)
            rows: List[Tuple[float, int, List[Any]]] = []
            for k, idx in enumerate(r.legs):
                leg, off = ch.legs[idx], r.offsets_mm[k]
                for s in leg.segments:
                    cls, reason = classify(s, ch)
                    verdict, why, _ = verdict_of(s, ch)
                    note = "; ".join(x for x in (reason, why if has_limits(ch) else "") if x) or s.error_text
                    rows.append((off + s.start_mm, 1, _row(
                        route=name, leg=idx, net=leg.net, kind="segment", start_mm=off + s.start_mm,
                        end_mm=off + s.end_mm, length_mm=s.length_mm, layer=s.layer, width_mm=s.width_mm,
                        z_ohm=_f(s.z_ohm), delay_s_per_m=_f(s.delay_s_per_m), eps_eff=_f(s.eps_eff),
                        estimate_pct=_f(s.estimate_pct), estimate_reliable=s.estimate_reliable, accuracy=cls,
                        verdict=verdict, note=note)))
                for g in leg.regions:
                    rows.append((off + g["start_mm"], 0, _row(
                        route=name, leg=idx, net=leg.net, kind="region", start_mm=off + g["start_mm"],
                        end_mm=off + g["end_mm"], length_mm=g["end_mm"] - g["start_mm"],
                        items=" ".join(g.get("items", [])), note="over " + ", ".join(g.get("kinds", [])))))
            for m in route_markers(ch, r):
                rows.append((m["start_mm"], 2, _row(
                    route=name, leg=" ".join(map(str, m["legs"])), kind=m["kind"], start_mm=m["start_mm"],
                    end_mm=m["end_mm"], length_mm=m["end_mm"] - m["start_mm"], layer=" ".join(m["layers"]),
                    items=" ".join(m["items"]), note=_marker_value(m))))
            for _, _, row in sorted(rows, key=lambda t: (t[0], t[1])):
                w.writerow([_cell(x) for x in row])
    return path


MARKER_COLORS = {"pad": "#9467bd", "via": "#d62728", "via_stub": "#ff7f0e", "branch": "#2ca02c",
                 "copper": "#8c564b", "slot": "#e377c2", "notch": "#7f7f7f", "plane_split": "#17becf",
                 "reference_change": "#bcbd22", "series_part": "#1f77b4"}


def draw_z_profile(ax, ch: SiChannelResult, route: SiRoute) -> None:
    """Z of the line along ``route`` (a step per segment; a gap where there is no reference), its
    discontinuities as shaded spans, a series part as a vertical line, each labelled, and the
    channel's Z0 limits as horizontal lines. A step is dashed when not within the extraction target,
    red when it fails its limits and orange when not judged against them."""
    prof = route_profile(ch, route)
    zs = [p["z_ohm"] for p in prof if p["z_ohm"] is not None]
    colors = {FAIL: "#d62728", NOT_JUDGED: "#ff7f0e"} if has_limits(ch) else {}
    for p in prof:
        if p["z_ohm"] is None:
            ax.axvspan(p["start_mm"], p["end_mm"], color="#d62728", alpha=0.12, lw=0)
            continue
        style = "-" if p["accuracy"] == WITHIN else "--"
        color = colors.get(p["verdict"], "#1f1f1f")
        ax.plot([p["start_mm"], p["end_mm"]], [p["z_ohm"]] * 2, style, color=color, lw=1.6)
    limits = [(k, v) for k, v in (("z0_min_ohm", ch.z0_min_ohm), ("z0_max_ohm", ch.z0_max_ohm))
              if v is not None]
    for key, value in limits:
        ax.axhline(value, color="#d62728", lw=0.9, ls="--")
        ax.annotate(f"{key} {value:g}", (0.0, value), textcoords="offset points", xytext=(2, 2), fontsize=7,
                    color="#d62728")
    zs = zs + [v for _, v in limits]
    top = max(zs) if zs else 1.0
    seen = set()
    for m in route_markers(ch, route):
        color = MARKER_COLORS.get(m["kind"], "#7f7f7f")
        label = m["kind"] if m["kind"] not in seen else None
        seen.add(m["kind"])
        if m["end_mm"] - m["start_mm"] > 0:
            ax.axvspan(m["start_mm"], m["end_mm"], color=color, alpha=0.35, lw=0, label=label)
        else:
            ax.axvline(m["start_mm"], color=color, lw=1.2, ls=":", label=label)
            ax.annotate(" ".join(m["items"]), (m["start_mm"], top), textcoords="offset points", xytext=(2, 4),
                        fontsize=7, color=color)
    ax.set_xlabel("distance from the driver (mm of track)")
    ax.set_ylabel("Z (Ω)")
    ax.set_title(f"{ch.name}: {route_name(route)}", fontsize=9)
    if zs:
        lo, hi = min(zs), max(zs)
        pad = max(1.0, 0.1 * (hi - lo))
        ax.set_ylim(lo - pad, hi + 2 * pad)
    ax.grid(True, alpha=0.3)
    if seen:
        ax.legend(fontsize=7, loc="lower right")


@writes_figure
def write_png(ch: SiChannelResult, path, dpi: int = 110) -> Path:
    """The Z profile of every route of ``ch`` (:func:`draw_z_profile`), one panel each, as a PNG
    (headless)."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    path = Path(path)
    n = max(1, len(ch.routes))
    fig = Figure(figsize=(8.0, 2.8 * n + 0.6), dpi=dpi)
    FigureCanvasAgg(fig)
    for i, r in enumerate(ch.routes):
        draw_z_profile(fig.add_subplot(n, 1, i + 1), ch, r)
    fig.tight_layout()
    fig.savefig(path)
    return path


# ---------------------------------------------------------------------- the proposal

def project_entry(p: SiProposal) -> Dict[str, Any]:
    """The ``si: channels:`` entry the proposal suggests, nothing confirmed (the user confirms,
    D7, A9): the start net as its name, the walk's nets left implicit, each part with the value read
    from its Value (none when unparseable: the user enters it), the reference candidates per copper
    layer, the driver and the receivers when known."""
    def part(d: Dict[str, Any]) -> Dict[str, Any]:
        out = {k: d[k] for k in ("resistance_ohm", "capacitance_f", "inductance_h") if d.get(k) is not None}
        if d.get("from_value"):
            out["from_value"] = d["from_value"]
        return out
    entry: Dict[str, Any] = {"name": p.nets[0] if p.nets else p.start}
    if p.series_parts:
        entry["series_parts"] = {d["ref"]: part(d) for d in p.series_parts}
    if p.shunt_parts:
        entry["shunt_parts"] = {d["ref"]: part(d) for d in p.shunt_parts}
    refs = {r["layer"]: [{"net": n["net"]} for n in r["nets"]] for r in p.references if r["nets"]}
    if refs:
        entry["reference_nets"] = refs
    if p.driver is not None:
        entry["driver"] = {"pin": p.driver["pin"]}
        if p.receivers:
            entry["receivers"] = [{"pin": r["pin"]} for r in p.receivers]
    return entry


def proposal_doc(p: SiProposal, board_name: str) -> Dict[str, Any]:
    """The ``si propose`` document: the proposal and its suggested ``project_entry``."""
    return {"kind": "si_proposal", "board": board_name, "start": p.start, "nets": list(p.nets),
            "driver": p.driver, "driver_candidates": list(p.driver_candidates),
            "receivers": list(p.receivers),
            "endpoints": list(p.endpoints), "series_parts": list(p.series_parts),
            "shunt_parts": list(p.shunt_parts), "references": list(p.references),
            "reference_window_mm": p.reference_window_mm, "issues": list(p.issues),
            "blocked": p.blocked, "ambiguous": p.ambiguous, "assumptions": list(p.assumptions),
            "project_entry": project_entry(p)}


def _pins(pins: Iterable[Dict[str, Any]]) -> str:
    return ", ".join(x["pin"] for x in pins) or "none"


def proposal_text(doc: Dict[str, Any]) -> List[str]:
    """The ``si propose`` report as lines of text, ending with the entry to paste."""
    lines = [f"Channel from {doc['start']} on {doc['board']}: nets {' → '.join(doc['nets'])}"]
    drv = doc["driver"]
    lines.append(f"  Driver: {drv['pin'] if drv else 'not known'}"
                 + ("" if drv else f" (candidates: {_pins(doc['driver_candidates'])})"))
    lines.append(f"  Receivers: {_pins(doc['receivers'])}")
    for role in ("series_parts", "shunt_parts"):
        for p in doc[role]:
            lines.append(f"  {role.split('_')[0].capitalize()} part {p['ref']} ({p['kind']}): "
                         f"{_part_value(p)} from Value {p['from_value'] or '-'}, {' – '.join(p['nets'])}")
    for r in doc["references"]:
        if r["nets"]:
            lines.append(f"  Reference candidates on {r['layer']}: " + ", ".join(
                f"{n['net']} ({n['kind']}, {n['overlap_length_mm']:.4g} mm)" for n in r["nets"]))
    for i in doc["issues"]:
        lines.append(f"  {i['severity']}: {i['message']}")
    if doc["blocked"]:
        lines.append("  Blocked: fix the errors above before extracting this channel.")
    if doc["ambiguous"]:
        lines.append("  Ambiguous: resolve the ambiguities above (choose the driver, the path).")
    lines.append("Paste under si: channels: of the project file, check each value and reference net, and "
                 "set confirmed: true on what you checked (nothing unconfirmed is used):")
    text = yaml.safe_dump({"si": {"channels": [doc["project_entry"]]}}, sort_keys=False, allow_unicode=True)
    lines += ["  " + t for t in text.rstrip("\n").splitlines()]
    if pair := doc.get("pair"):
        lines.append("This looks like one side of a differential pair; the other net is "
                     f"{pair['other_net']}. Propose its channel too, give both the same "
                     "reference_nets, paste under si: pairs: and set confirmed: true if they are a pair "
                     "(p and n are channel names):")
        text = yaml.safe_dump({"si": {"pairs": [pair["entry"]]}}, sort_keys=False, allow_unicode=True)
        lines += ["  " + t for t in text.rstrip("\n").splitlines()]
    return lines
