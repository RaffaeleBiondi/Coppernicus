"""SI results (0.6, M1): the channel proposal and the line extraction as documents, the
extraction's accuracy verdict, text, CSV and the Z0 profile PNG (no engine, no Qt).

What is judged: only the extraction's accuracy (spec A9, owner ruling 1 of Task 1.8), against
``si.options.extraction_error_pct``. Each segment of line keeps its own estimate (Task 0.3b's
error control, Task 1.5's subdivision) and falls in one of four classes
(:func:`segment_accuracy`):

* ``within``: its estimate is a reliable bound at most the target, nothing blocks it;
* ``short``: a stretch the extractor could split no further (both halves would be under its
  ``min_segment_mm``) while the line varies along it by more than its share of the target, with a
  reliable estimate above the target: listed with its length and estimate, never a failure
  (ruling 1: the subdivision limit, not the extraction, stops it);
* ``above``: a reliable estimate above the target otherwise (a failure, exit code 1);
* ``not_judged``: something blocks it (no reference, copper coupling beyond the largest window,
  copper held at 0 V that couples, a cut not extracted or a window not checked) or its estimate is
  not reliable (an unreliable estimate is not a bound: never judged as one; exit code 3).

The accuracy is length-weighted: "x % of the channel length within the extraction target", the
length being the line's (its segments'), each leg of the channel counted once; the regions (the
line over its own pads, vias and branch points, modelled as discontinuities) are given apart. A
channel fails when one segment is above the target, else is not judged when one is not judged,
else passes; the run likewise over its channels. This is not a design verdict: no impedance,
timing or waveform limit is judged in M1.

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
import math
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import yaml

from coppernicus.results import (
    SiChannelResult,
    SiDiscontinuity,
    SiExtractionResult,
    SiLeg,
    SiProposal,
    SiRoute,
    SiSegment,
)
from coppernicus.si_verdicts import FAIL, Verdict, combine, ranked

WITHIN, SHORT, ABOVE, NOT_JUDGED = "within", "short", "above", "not_judged"
CLASSES = (WITHIN, SHORT, ABOVE, NOT_JUDGED)
TOUCH_MM = 1e-6                    # markers this close across a branch joint are one
LIMIT_KEY = "extraction_error_pct"
NOTE = ("Judged: only the extraction's estimated error against si.options.extraction_error_pct, "
        "segment by segment, length-weighted. Not a design verdict: no impedance, timing or waveform "
        "limit is judged in 0.6 M1.")


def _f(x: Optional[float]) -> Optional[float]:
    """A finite float, else None (NaN and inf are not numbers in a document)."""
    if x is None:
        return None
    x = float(x)
    return x if math.isfinite(x) else None


def route_name(route: SiRoute) -> str:
    return f"{route.driver} → {route.receiver}"


# ---------------------------------------------------------------------- accuracy

def segment_accuracy(*, within_target: bool, blocking: Sequence[str], estimate_reliable: bool,
                     estimate_pct: Optional[float], target_pct: float, at_subdivision_limit: bool,
                     length_mm: float, short_mm: float) -> Tuple[str, str]:
    """The class of one segment (module docstring) and why ("" when within the target)."""
    if blocking:
        return NOT_JUDGED, "; ".join(blocking)
    if not estimate_reliable or estimate_pct is None:
        return NOT_JUDGED, "no reliable estimate of the extraction error (not a bound)"
    if within_target or estimate_pct <= target_pct:
        return WITHIN, ""
    if at_subdivision_limit and length_mm < short_mm:
        return SHORT, (f"a {length_mm:.3g} mm stretch at the subdivision limit: estimate "
                       f"{estimate_pct:.3g} % above the {target_pct:g} % target; listed, not a failure")
    limit = " (at the subdivision limit)" if at_subdivision_limit else ""
    return ABOVE, f"estimate {estimate_pct:.3g} % above the {target_pct:g} % target{limit}"


def classify(seg: SiSegment, ch: SiChannelResult) -> Tuple[str, str]:
    return segment_accuracy(within_target=seg.within_target, blocking=seg.blocking,
                            estimate_reliable=seg.estimate_reliable, estimate_pct=seg.estimate_pct,
                            target_pct=ch.target_pct, at_subdivision_limit=seg.at_subdivision_limit,
                            length_mm=seg.length_mm, short_mm=ch.short_stretch_mm)


def _place(ch: SiChannelResult, leg: SiLeg, seg: SiSegment) -> str:
    return f"{ch.name}: {leg.net} {seg.start_mm:.3f}..{seg.end_mm:.3f} mm of leg {leg.index}"


def channel_accuracy(ch: SiChannelResult) -> Dict[str, Any]:
    """The channel's length-weighted accuracy: its line length (each leg once) in the four classes,
    the % within the target, the short stretches (each with its length and estimate), the regions'
    length (apart), the largest reliable estimate judged, and the channel's verdict."""
    lengths = {c: 0.0 for c in CLASSES}
    short: List[Dict[str, Any]] = []
    judged: List[float] = []
    for leg in ch.legs:
        for seg in leg.segments:
            cls, reason = classify(seg, ch)
            lengths[cls] += seg.length_mm
            if cls in (WITHIN, ABOVE):
                judged.append(seg.estimate_pct)                  # type: ignore[arg-type]
            if cls == SHORT:
                short.append({"leg": leg.index, "net": leg.net, "start_mm": seg.start_mm,
                              "end_mm": seg.end_mm, "length_mm": seg.length_mm,
                              "estimate_pct": seg.estimate_pct, "error_text": seg.error_text})
    line = sum(lengths.values())
    verdict = ("fail" if lengths[ABOVE] > 0 or _any(ch, ABOVE) else
               "not_judged" if lengths[NOT_JUDGED] > 0 or _any(ch, NOT_JUDGED) or line <= 0 else "pass")
    pct = 100.0 * lengths[WITHIN] / line if line > 0 else None
    return {
        "extraction_target_pct": ch.target_pct,
        "extraction_err_pct": max(judged) if judged else None,
        "line_length_mm": line,
        "within_target_length_mm": lengths[WITHIN],
        "short_length_mm": lengths[SHORT],
        "above_target_length_mm": lengths[ABOVE],
        "not_judged_length_mm": lengths[NOT_JUDGED],
        "within_target_pct": pct,
        "region_length_mm": sum(r["end_mm"] - r["start_mm"] for leg in ch.legs for r in leg.regions),
        "short_stretch_mm": ch.short_stretch_mm,
        "short_stretches": short,
        "verdict": verdict,
        "text": _accuracy_text(pct, line, lengths, ch.target_pct, len(short)),
    }


def _any(ch: SiChannelResult, cls: str) -> bool:
    """A segment of class ``cls`` (a zero-length one too)."""
    return any(classify(s, ch)[0] == cls for leg in ch.legs for s in leg.segments)


def _accuracy_text(pct: Optional[float], line: float, lengths: Dict[str, float], target: float,
                   n_short: int) -> str:
    if pct is None:
        return "no line extracted: nothing to judge"
    parts = [f"{pct:.4g} % of the channel length ({line:.4g} mm of line) within the {target:g} % target"]
    if lengths[SHORT] > 0:
        parts.append(f"{lengths[SHORT]:.3g} mm in {n_short} short stretch(es) at the subdivision limit "
                     "(listed, not failures)")
    if lengths[ABOVE] > 0:
        parts.append(f"{lengths[ABOVE]:.4g} mm above the target")
    if lengths[NOT_JUDGED] > 0:
        parts.append(f"{lengths[NOT_JUDGED]:.4g} mm not judged")
    return "; ".join(parts)


def extraction_verdict(channels: Sequence[SiChannelResult]) -> Tuple[str, str, List[Dict[str, Any]],
                                                                   List[Dict[str, Any]]]:
    """The run's verdict over ``channels`` (fail > not_judged > pass), its note, the failed
    segments ``{item, channel, net, leg, start_mm, end_mm, limit, value_pct, limit_pct, reason}`` and
    the segments not judged ``{item, channel, net, leg, start_mm, end_mm, reason}``. The CLI maps
    them to exit codes 1, 3 and 0 (``cli._exit_for``)."""
    failed: List[Dict[str, Any]] = []
    not_judged: List[Dict[str, Any]] = []
    empty = []
    for ch in channels:
        segs = [(leg, s) for leg in ch.legs for s in leg.segments]
        if not segs:
            empty.append(ch.name)
        for leg, seg in segs:
            cls, reason = classify(seg, ch)
            where = {"item": _place(ch, leg, seg), "channel": ch.name, "net": leg.net, "leg": leg.index,
                     "start_mm": seg.start_mm, "end_mm": seg.end_mm}
            if cls == ABOVE:
                failed.append({**where, "limit": LIMIT_KEY, "value_pct": seg.estimate_pct,
                               "limit_pct": ch.target_pct, "reason": reason})
            elif cls == NOT_JUDGED:
                not_judged.append({**where, "reason": reason})
    for name in empty:
        not_judged.append({"item": f"{name}: no line", "channel": name, "net": "", "leg": None,
                           "start_mm": None, "end_mm": None, "reason": "no segment of line was extracted"})
    verdict = "fail" if failed else "not_judged" if not_judged else "pass"
    return verdict, NOTE, failed, not_judged


def run_accuracy(channels: Sequence[SiChannelResult], target_pct: float) -> Dict[str, Any]:
    """The accuracy over every channel (``accuracy`` of the document): as :func:`channel_accuracy`,
    summed; ``timestep_err_v`` is None (no transient in M1)."""
    accs = [channel_accuracy(ch) for ch in channels]
    keys = ("line_length_mm", "within_target_length_mm", "short_length_mm", "above_target_length_mm",
            "not_judged_length_mm", "region_length_mm")
    out: Dict[str, Any] = {"extraction_target_pct": target_pct}
    errs = [a["extraction_err_pct"] for a in accs if a["extraction_err_pct"] is not None]
    out["extraction_err_pct"] = max(errs) if errs else None
    out["timestep_err_v"] = None
    for k in keys:
        out[k] = sum(a[k] for a in accs)
    line = out["line_length_mm"]
    out["within_target_pct"] = 100.0 * out["within_target_length_mm"] / line if line > 0 else None
    lengths = {WITHIN: out["within_target_length_mm"], SHORT: out["short_length_mm"],
               ABOVE: out["above_target_length_mm"], NOT_JUDGED: out["not_judged_length_mm"]}
    out["text"] = _accuracy_text(out["within_target_pct"], line, lengths, target_pct,
                                 sum(len(a["short_stretches"]) for a in accs))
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
    accuracy}`` (z_ohm None: no reference)."""
    out = []
    for k, idx in enumerate(route.legs):
        leg, off = ch.legs[idx], route.offsets_mm[k]
        for s in leg.segments:
            out.append({"leg": idx, "net": leg.net, "start_mm": off + s.start_mm, "end_mm": off + s.end_mm,
                        "z_ohm": s.z_ohm, "accuracy": classify(s, ch)[0]})
    return out


# ---------------------------------------------------------------------- the document

def _segment_doc(seg: SiSegment, ch: SiChannelResult) -> Dict[str, Any]:
    cls, reason = classify(seg, ch)
    return {
        "index": seg.index, "start_mm": seg.start_mm, "end_mm": seg.end_mm, "length_mm": seg.length_mm,
        "layer": seg.layer, "width_mm": seg.width_mm, "uniform": seg.uniform, "depth": seg.depth,
        "z_ohm": _f(seg.z_ohm), "delay_s_per_m": _f(seg.delay_s_per_m), "eps_eff": _f(seg.eps_eff),
        "c_f_per_m": _f(seg.c_f_per_m), "l_h_per_m": _f(seg.l_h_per_m),
        "estimate_pct": _f(seg.estimate_pct), "estimate_reliable": seg.estimate_reliable,
        "error_text": seg.error_text, "variation_pct": _f(seg.variation_pct),
        "within_target": seg.within_target, "at_subdivision_limit": seg.at_subdivision_limit,
        "accuracy": cls, "reason": reason,
        "window_mm": seg.window_mm, "default_window_mm": seg.default_window_mm,
        "window_reasons": list(seg.window_reasons), "next_neighbour": seg.next_neighbour,
        "next_kb": _f(seg.next_kb), "kb": {k: _f(v) for k, v in seg.kb.items()},
        "no_reference": seg.no_reference, "weak_reference": seg.weak_reference,
        "from_cache": seg.from_cache, "blocking": list(seg.blocking),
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
            "issues": list(leg.issues)}


def channel_doc(ch: SiChannelResult, files: Tuple[str, str] = ("", "")) -> Dict[str, Any]:
    """One channel of the document (``files``: its CSV and PNG)."""
    refs = ch.reference_nets
    return {
        "name": ch.name, "nets": list(ch.nets), "driver": ch.driver, "receivers": list(ch.receivers),
        "series_parts": [{"ref": p.ref, "nets": list(p.nets), "pins": list(p.pins),
                          "from_value": p.from_value, "resistance_ohm": p.resistance_ohm,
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
    }


def si_summary(result: SiExtractionResult, files: Dict[str, Tuple[str, str]]) -> Dict[str, Any]:
    """The ``si extract`` document (before the service stamps the mesher and the summary file):
    kind, verdict and note, failed, not_judged, accuracy, channels, assumptions, warnings,
    versions, settings, estimate, stats."""
    verdict, note, failed, not_judged = extraction_verdict(result.channels)
    return {
        "kind": "si_extraction",
        "verdict": verdict, "verdict_note": note, "failed": failed, "not_judged": not_judged,
        "accuracy": run_accuracy(result.channels, result.target_pct),
        "channels": [channel_doc(ch, files.get(ch.name, ("", ""))) for ch in result.channels],
        "assumptions": list(dict.fromkeys(result.assumptions)),
        "warnings": list(dict.fromkeys(result.warnings)),
        "versions": dict(result.versions), "settings": dict(result.settings),
        "estimate": {"channels": [dict(ch.estimate, channel=ch.name) for ch in result.channels]},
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
    not_judged); each listed entry carries its ``corner``. ``not_judged``: the entries not judged that
    are not merely ranked (a limit held back, or nothing measured, or no thresholds)."""
    entries = [v for vs in corners.values() for v in vs]
    verdict, _ = combine(entries)
    failed: List[Dict[str, Any]] = []
    not_judged: List[Dict[str, Any]] = []
    for corner, vs in corners.items():
        merely_ranked = {id(v) for v in ranked(vs)}
        for v in vs:
            if v.verdict == FAIL:
                failed.append({"corner": corner, **v.to_dict()})
            elif v.verdict == NOT_JUDGED and id(v) not in merely_ranked:
                not_judged.append({"corner": corner, **v.to_dict()})
    return verdict, SOLVE_NOTE, failed, not_judged


# ---------------------------------------------------------------------- text

def _z(z: Optional[float]) -> str:
    return "no Z (no reference)" if z is None else f"Z {z:.4g} Ω"


def _part_value(p: Dict[str, Any]) -> str:
    for key, unit in (("resistance_ohm", "Ω"), ("capacitance_f", "F"), ("inductance_h", "H")):
        if p.get(key) is not None:
            return f"{p[key]:g} {unit}"
    return "no value"


def si_text(doc: Dict[str, Any]) -> List[str]:
    """The ``si extract`` report as lines of text."""
    lines = ["SI extraction (0.6 M1): the channels' line constants and the accuracy of their extraction."]
    for ch in doc["channels"]:
        lines.append(f"Channel {ch['name']}: nets {', '.join(ch['nets'])}; driver {ch['driver']}; "
                     f"receivers {', '.join(ch['receivers'])}")
        refs = ch["reference_nets"]
        if isinstance(refs, dict):
            lines.append("  Reference nets: " + "; ".join(f"{k}: {', '.join(v) or 'none'}"
                                                          for k, v in refs.items()))
        else:
            lines.append(f"  Reference nets: {', '.join(refs)} (every layer)")
        for p in ch["series_parts"]:
            lines.append(f"  Series part {p['ref']}: {_part_value(p)} (Value {p['from_value'] or '-'}), "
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
                             f"[{s['accuracy']}{': ' + s['reason'] if s['reason'] else ''}]")
            if leg["discontinuities"]:
                lines.append("      discontinuities: " + "; ".join(
                    f"{d['kind']} {d['start_mm']:.4g}..{d['end_mm']:.4g} mm" for d in leg["discontinuities"]))
        acc = ch["accuracy"]
        lines.append(f"  Accuracy: {acc['text']}")
        for s in acc["short_stretches"]:
            lines.append(f"    short stretch: leg {s['leg']} {s['start_mm']:.4g}..{s['end_mm']:.4g} mm, "
                         f"{s['length_mm']:.3g} mm, estimate {s['estimate_pct']:.3g} %")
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
                         for e in doc.get("estimate", {}).get("channels", []))
        lines.append(f"Workers: up to {s.get('workers')} ({s.get('workers_policy', '')}); used: {used}")
    lines.append(f"Assumptions: {len(doc['assumptions'])} (in the summary)")
    for w in doc["warnings"]:
        lines.append(f"warning: {w}")
    return lines


# ---------------------------------------------------------------------- CSV and PNG

CSV_HEADER = ["route", "leg", "net", "kind", "start_mm", "end_mm", "length_mm", "layer", "width_mm", "z_ohm",
              "delay_s_per_m", "eps_eff", "estimate_pct", "estimate_reliable", "accuracy", "items", "note"]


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
        w.writerow(CSV_HEADER)
        for r in ch.routes:
            name = route_name(r)
            rows: List[Tuple[float, int, List[Any]]] = []
            for k, idx in enumerate(r.legs):
                leg, off = ch.legs[idx], r.offsets_mm[k]
                for s in leg.segments:
                    cls, reason = classify(s, ch)
                    rows.append((off + s.start_mm, 1, _row(
                        route=name, leg=idx, net=leg.net, kind="segment", start_mm=off + s.start_mm,
                        end_mm=off + s.end_mm, length_mm=s.length_mm, layer=s.layer, width_mm=s.width_mm,
                        z_ohm=_f(s.z_ohm), delay_s_per_m=_f(s.delay_s_per_m), eps_eff=_f(s.eps_eff),
                        estimate_pct=_f(s.estimate_pct), estimate_reliable=s.estimate_reliable, accuracy=cls,
                        note=reason or s.error_text)))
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
    discontinuities as shaded spans and a series part as a vertical line, each labelled."""
    prof = route_profile(ch, route)
    zs = [p["z_ohm"] for p in prof if p["z_ohm"] is not None]
    for p in prof:
        if p["z_ohm"] is None:
            ax.axvspan(p["start_mm"], p["end_mm"], color="#d62728", alpha=0.12, lw=0)
            continue
        style = "-" if p["accuracy"] == WITHIN else "--"
        ax.plot([p["start_mm"], p["end_mm"]], [p["z_ohm"]] * 2, style, color="#1f1f1f", lw=1.6)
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
    return lines
