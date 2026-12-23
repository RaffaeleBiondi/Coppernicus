"""Differential pair results (0.7.0): the ``si_pair`` document, its verdicts, text, CSVs and PNGs (no
engine, no Qt).

What is judged, only against the pair's own ``limits`` (``si: pairs: limits``):

* each coupled section's Zdiff and Zcm with their absolute error (:func:`judge_band`, the rule of
  ``si extract``'s Z0): the whole band inside the limits passes, the whole band outside fails, a band
  across a limit is not judged. An error that is not reliable, something that blocks the section, or
  unequal members (their impedances are an approximation whose own error is not known) is not judged,
  with the reason. A section under ``signal_integrity.SHORT_STRETCH_MM`` that nothing blocks is listed and
  not judged by itself. But a taper is cut into many: where touching pieces of any kind are not inside the
  limits over that length or more together, each of them counts (:func:`_runs`).
  A section passes only if what its own cut does not show would too: each line's own Z0 along it (extracted
  alone; a section goes on across a bend, where up to about a millimetre of the outer line is in none of its
  cuts), and the short changed stretches folded into it, each with its own cut.
* each stretch where P, N or both run alone, at one distance from the two drivers, by the same rule: Zdiff =
  Z0(P) + Z0(N), Zcm = the two in parallel, with both errors. A side without a reliable Z0, or a stretch of
  one line where the other has already ended, is not judged, with its length. Short is the whole stretch, not
  the pieces it is cut into. Track over a pad, via or branch is listed with its length and never judged, as
  on a single line.
* the skew between P and N at each receiver and corner, by the same rule against ``skew_max_s``; its error is
  the time step's plus the extraction's on the delays of the stretches where P or N runs alone.

Coupling between P and N that is there and not modelled (a crossing, a stretch at a steep angle, a line that
passes the same stretch twice) or a missing return path never lets a pair or its skew pass. Where a section of
the two bounds what a bend couples in all, that is in the skew's error; Zdiff at the bend is not known.

A limit that is set and that nothing could be judged against holds the
verdict back: "not judged" is never a pass. Differential input levels are measured and shown, not judged.
A super quick run gives no verdict.

A pair fails when an item fails, else is not judged when an item with a limit is not judged, else passes
when one passed, else nothing is judged; the run likewise over its pairs, and a blocked pair makes it an
``error`` (:func:`pair_summary`).
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple, Union

from coppernicus.figure_lock import writes_figure
from coppernicus.results import SiCornerWaves
from coppernicus.signal_integrity import (
    ERROR,
    FAIL,
    NOT_JUDGED,
    PASS,
    SHORT,
    SHORT_STRETCH_MM,
    SUPER_QUICK_REASON,
    blocked_doc,
    disclaimer_lines,
    disclaimer_rows,
    mode_lines,
)

LIMIT_KEYS = ("zdiff_min_ohm", "zdiff_max_ohm", "zcm_min_ohm", "zcm_max_ohm", "skew_max_s")
RULE = ("Judged against the pair's own limits: Zdiff and Zcm with their error, of each coupled section and "
        "of each stretch where the lines run apart (from Z0(P) and Z0(N) at the same distance from the "
        "drivers); and the skew at each receiver with the errors of the time step and of the lines. Inside "
        "passes, outside fails, across a limit or without a reliable error not judged.")
#: The entry that holds back a pair whose coupling is not all modelled (:func:`_held_back`).
COUPLING_ITEM = "coupling_modelled"
#: Starts the open point of a pair with coupling at bends that no section holds.
BENDS = "coupling at bends"
NO_LIMIT_NOTE = ("No limits set (si: pairs: limits): nothing is judged; the impedances, skew and waveforms "
                 "are reported.")
SUPER_QUICK_NOTE = "Super quick level: nothing is judged; every value is indicative only."
UNSYMMETRIC_REASON = ("P and N are not equal here: the impedances are an approximation whose own error is "
                      "not known")
NO_SKEW_REASON = ("extracted only, no waveform: there is no skew to judge against skew_max_s. The delay "
                  "difference given is that of the two lines, each alone: the coupling and the buffers' own "
                  "rise and fall, which the skew holds, are not in it. A run with the waveforms judges it")
TRIAL_NOTE = ("technical trial: the buffers are not known to be the pair's real driver, so the waveforms "
              "show the line, not the product")

ASSUMPTIONS = (
    "P and N are driven by two single-ended buffers: P gets its channel's stimulus, N the same stimulus "
    "inverted, each on its own channel's buffer. They start at the same time, unless their IBIS file's "
    "[Diff Pin] gives a delay between the two pins (launch_delay_p_s, launch_delay_n_s: it is in the skew). "
    "A true differential buffer (its "
    "common-mode control, its skew between outputs) is not modelled.",
    "The waveforms are a technical trial (technical_trial): a project has no way yet to say that a model is "
    "the pair's real driver. With another buffer the impedances and the lines' delays hold, the voltages, "
    "the common mode and the edges at the receiver are those of the buffer used.",
    "Zdiff = 2 Zodd and Zcm = Zeven / 2 of each coupled section, from its two-conductor L and C. Members "
    "that are not equal there have no odd and even mode: their values are an approximation, not judged.",
    "Every other net beside the pair is held at 0 V in those matrices: Zdiff and Zcm are the pair's with "
    "quiet neighbours. A neighbour that switches moves them and couples noise into the pair: neither is in "
    "this result.",
    "Lengths are track lengths from the driver to the receiver. The coupled length is the sum of the coupled "
    "sections; the rest of each line is uncoupled: it is simulated as a single line.",
    "Where P or N runs uncoupled, Zdiff = Z0(P) + Z0(N) and Zcm = the two in parallel, both taken at the "
    "same distance from the driver, each line extracted alone with the other held at 0 V. Their error adds "
    "both extractions' and what the other line's coupling there can move each Z0 by. Where one line has "
    "ended and the other goes on there is no such value. Track over a pad, via or branch has no line "
    "impedance: it is listed with its length, never judged.",
    "The delay of P and of N, and their difference (N less P), are each line's own, extracted alone, without "
    "via barrels, pads and loads. The skew is measured on the waveforms: the time between the two lines' own "
    "50 % crossings at the receiver, the worst edge. It is not the delay difference: the coupling changes "
    "when each line crosses. It holds the drivers' own too: a buffer that falls sooner than it rises gives "
    "one to equal lines, so a skew_max_s limit judges the buffers' rise and fall as well as the lines.",
    "The skew's error adds, all in absolute value: the voltage error (the accepted time step's and the one "
    "of joining short coupled sections) divided by each line's slope at its 50 % crossing; and, for every "
    "stretch where P or N runs alone, its delay times the extraction's stated error. Where equal members run "
    "side by side both have the same delay and add nothing; where they are not equal, both count as if "
    "alone. At a bend, the coupling of a steep leg or of a short stretch passed twice is in no "
    "section: the most it can delay either line is added too. "
    "A stretch without a reliable error: the skew is not judged. Via barrels, pads and loads have no "
    "stated error and are not in it.",
    "Common mode: half the sum of the two receiver voltages; its peak to peak is over the whole window. "
    "Differential input thresholds are not read from IBIS in 0.7: the levels are shown, never judged.",
)


# ---------------------------------------------------------------------- what the service gives

@dataclass
class PairMember:
    """P or N: its channel, nets and pins, and its line from the driver to the pair's first receiver:
    track length and own delay (None: not known, e.g. no reference on the way). ``coupled_mm``: how much of
    that length runs beside the other line (None: the sum of the coupled sections)."""
    channel: str
    nets: List[str]
    driver: str
    receivers: List[str]
    length_mm: float
    delay_s: Optional[float]
    coupled_mm: Optional[float] = None


@dataclass
class PairSection:
    """One coupled section: its span on P in mm from P's driver, its copper and its impedances with their
    absolute errors (None: not computed). ``blocking``: why it cannot be judged whatever its error.
    ``path``: which of P's paths it is on (a line with series parts or branches has several).
    ``error_reason``: why the errors are no bound. ``differing``: what its own cut does not show.
    ``start_n_mm``, ``end_n_mm``, ``path_n``: its span on N, from N's driver (None: not given)."""
    index: int
    start_mm: float
    end_mm: float
    length_mm: float
    layer: str
    width_p_mm: Optional[float]
    width_n_mm: Optional[float]
    gap_mm: Optional[float]
    zodd_ohm: Optional[float]
    zeven_ohm: Optional[float]
    zdiff_ohm: Optional[float]
    zcm_ohm: Optional[float]
    zdiff_error_ohm: Optional[float]
    zcm_error_ohm: Optional[float]
    error_reliable: bool
    symmetric: bool
    blocking: List[str] = field(default_factory=list)
    path: Optional[int] = None
    error_reason: str = ""
    differing: List["PairDiffering"] = field(default_factory=list)
    start_n_mm: Optional[float] = None
    end_n_mm: Optional[float] = None
    path_n: Optional[int] = None


@dataclass
class PairDiffering:
    """A stretch inside a coupled section (mm from its own line's driver) that the section's own cut does not
    show, with its Zdiff and Zcm and their absolute errors (None: not known). ``line`` a member's name: its
    own Z0 there is ``z0_ohm``, not the section's ``section_z0_ohm``. ``line`` "": a short changed stretch
    folded into the section (on P), with its own cut. ``error_reason``: as :class:`PairSection`'s."""
    line: str
    start_mm: float
    end_mm: float
    z0_ohm: Optional[float] = None
    section_z0_ohm: Optional[float] = None
    zdiff_ohm: Optional[float] = None
    zcm_ohm: Optional[float] = None
    zdiff_error_ohm: Optional[float] = None
    zcm_error_ohm: Optional[float] = None
    error_reliable: bool = False
    error_reason: str = ""


@dataclass
class PairApart:
    """One stretch where P, N or both run uncoupled: ``start_mm`` / ``end_mm`` from each line's own driver, on
    the way to P's pin ``receiver``; how much of each line is uncoupled in it; each line's Z0 there and, from
    them, Zdiff and Zcm with their absolute errors (None: not known). ``run_mm``: the whole stretch it is a
    piece of. ``listed``: why it is only listed ("": it is judged). ``blocking``, ``error_reason``: as
    :class:`PairSection`'s."""
    start_mm: float
    end_mm: float
    uncoupled_p_mm: float
    uncoupled_n_mm: float
    run_mm: float
    receiver: str = ""
    layer: str = ""
    width_p_mm: Optional[float] = None
    width_n_mm: Optional[float] = None
    z0_p_ohm: Optional[float] = None
    z0_n_ohm: Optional[float] = None
    zdiff_ohm: Optional[float] = None
    zcm_ohm: Optional[float] = None
    zdiff_error_ohm: Optional[float] = None
    zcm_error_ohm: Optional[float] = None
    error_reliable: bool = False
    blocking: List[str] = field(default_factory=list)
    error_reason: str = ""
    listed: str = ""


@dataclass
class PairReceiver:
    """The pair at one receiver and corner. ``skew_s`` is a magnitude, ``skew_n_minus_p_s`` has the sign;
    ``skew_error_s`` the error on it (None: not known, ``skew_error_reason`` says why when the lines give
    none), the sum of ``skew_step_error_s`` (the time step's) and ``skew_line_error_s`` (the extraction's, on
    the delays of the stretches where a line runs alone, and the coupling at bends that is in no section)."""
    probe_p: str
    probe_n: str
    v_diff_high_v: Optional[float]
    v_diff_low_v: Optional[float]
    cm_peak_to_peak_v: Optional[float]
    skew_s: Optional[float]
    skew_n_minus_p_s: Optional[float]
    skew_error_s: Optional[float]
    skew_reliable: bool
    skew_reason: str = ""
    skew_step_error_s: Optional[float] = None
    skew_line_error_s: Optional[float] = None
    skew_error_reason: str = ""


@dataclass
class PairCorner:
    """One corner's accepted run and its receivers. ``step_error_within_target`` None: no target known.
    ``merge_error_v``: what joining and lumping short coupled sections can move a voltage by; the skew's
    ``skew_step_error_s`` holds both errors. ``launch_s``: how much later than the stimulus P's and N's
    drivers start (their IBIS file's [Diff Pin])."""
    corner: str
    step_s: float
    step_error_v: float
    receivers: List[PairReceiver]
    step_error_within_target: Optional[bool] = None
    warnings: List[str] = field(default_factory=list)
    merge_error_v: float = 0.0
    launch_s: Tuple[float, float] = (0.0, 0.0)


@dataclass
class PairResult:
    """One pair as the service found it. ``corners`` empty: extracted only, no waveform. ``limits``: the
    :data:`LIMIT_KEYS`, None where not set. ``across_parts``: ``{ref, resistance_ohm, pins, ...}``.
    ``open_points``: coupling between P and N that is there and not modelled, or a missing return path: the
    pair is then never a pass. ``apart``: the stretches where P or N runs uncoupled."""
    name: str
    p: PairMember
    n: PairMember
    sections: List[PairSection]
    limits: Dict[str, Optional[float]]
    across_parts: List[Dict[str, Any]] = field(default_factory=list)
    corners: List[PairCorner] = field(default_factory=list)
    super_quick: bool = False
    assumptions: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    open_points: List[str] = field(default_factory=list)
    apart: List[PairApart] = field(default_factory=list)


# ---------------------------------------------------------------------- the verdicts

def _finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _f(x: Any) -> Optional[float]:
    """A finite float, else None (NaN and inf are not numbers in a document)."""
    return float(x) if x is not None and math.isfinite(x) else None


def _amount(value: float, unit: str) -> str:
    return f"{value * 1e12:.4g} ps" if unit == "s" else f"{value:.4g} {unit}"


def judge_band(value: Optional[float], error: Optional[float], reliable: bool, low: Optional[float],
               high: Optional[float], *, unit: str, blocking: Sequence[str] = (), error_reason: str = ""
               ) -> Tuple[str, str]:
    """The verdict of ``value`` ± ``error`` against the limits set (one may be None), and why ("" for a
    pass). ``error_reason``: why ``error`` is not reliable."""
    if blocking:
        return NOT_JUDGED, "; ".join(blocking)
    if not _finite(value):
        return NOT_JUDGED, "no value"
    if not reliable or not _finite(error):
        return NOT_JUDGED, "no reliable error (not a bound)" + (f": {error_reason}" if error_reason else "")
    lo, hi = value - abs(error), value + abs(error)                              # type: ignore[operator]
    band = f"{_amount(value, unit)} ± {_amount(abs(error), unit)}"               # type: ignore[arg-type]
    if low is not None and hi < low:
        return FAIL, f"{band} is below {_amount(low, unit)}"
    if high is not None and lo > high:
        return FAIL, f"{band} is above {_amount(high, unit)}"
    if low is not None and lo < low:
        return NOT_JUDGED, f"{band} straddles {_amount(low, unit)}"
    if high is not None and hi > high:
        return NOT_JUDGED, f"{band} straddles {_amount(high, unit)}"
    return PASS, ""


def _source(keys: Sequence[str]) -> Dict[str, Any]:
    return {"kind": "user", "name": ", ".join(keys), "citation": None, "text": "the user's limits"}


def _limit(limits: Mapping[str, Optional[float]], low_key: Optional[str], high_key: Optional[str]
           ) -> Optional[Dict[str, Any]]:
    """The entry's ``limit``, ``limit_kind`` and ``source`` for one quantity; None: no limit set."""
    low = limits.get(low_key) if low_key else None
    high = limits.get(high_key) if high_key else None
    if low is None and high is None:
        return None
    if low is not None and high is not None:
        return {"limit": [low, high], "limit_kind": "range", "source": _source([low_key, high_key])}
    key, value, kind = (low_key, low, "min") if low is not None else (high_key, high, "max")
    return {"limit": value, "limit_kind": kind, "source": _source([key])}


Stretch = Union[PairSection, PairApart]
#: ``PairApart.listed`` of what a line is longer by inside a coupled section.
INSIDE = "longer than the other line inside a coupled section, which has its impedance"


#: Two stretches of a line no farther apart than this touch (mm): a rounding.
TOUCH_MM = 1e-6


class _Bad(NamedTuple):
    """Something that is not inside the limits: the row it belongs to, where it is (P or N, path or None,
    start and end in mm), its verdict and why."""
    row: int
    at: List[Tuple[str, Optional[int], float, float]]
    verdict: str
    reason: str


def _hidden(r: PairResult, row: int, s: PairSection, z: str, low: Optional[float], high: Optional[float]
            ) -> List[_Bad]:
    """What a section's own cut does not show and is not inside the limits with its Zdiff or Zcm (``z``)."""
    out = []
    for x in s.differing:
        verdict, reason = judge_band(getattr(x, f"{z}_ohm"), getattr(x, f"{z}_error_ohm"), x.error_reliable,
                                     low, high, unit="ohm", error_reason=x.error_reason)
        if verdict == PASS:
            continue
        alone = "" if x.z0_ohm is None else (f"{x.line} alone has {_amount(x.z0_ohm, 'ohm')} for the "
                                             f"section's {_amount(x.section_z0_ohm, 'ohm')}: ")
        side = "n" if x.line == r.n.channel else "p"
        out.append(_Bad(row, [(side, s.path_n if side == "n" else s.path, x.start_mm, x.end_mm)], verdict,
                        f"{x.line or 'a changed stretch'} at {x.start_mm:.4g} to {x.end_mm:.4g} mm: "
                        f"{alone}{reason}"))
    return out


def _places(s: Stretch) -> List[Tuple[str, Optional[int], float, float]]:
    """Where a row is on P and on N."""
    if isinstance(s, PairApart):
        return [(x, None, s.start_mm, s.end_mm) for x in "pn" if getattr(s, f"uncoupled_{x}_mm") > 0.0]
    n = [] if s.start_n_mm is None or s.end_n_mm is None else [("n", s.path_n, s.start_n_mm, s.end_n_mm)]
    return [("p", s.path, s.start_mm, s.end_mm), *n]


def _runs(bad: Sequence[_Bad]) -> List[float]:
    """For each of ``bad``, the length of the run it is in (mm): those that touch on P or on N are one, as
    long as what they cover of the line they cover more of."""
    group = list(range(len(bad)))

    def root(k: int) -> int:
        while group[k] != k:
            group[k] = k = group[group[k]]
        return k
    for side in "pn":
        spans = sorted(((a, b, path, k) for k, x in enumerate(bad) for on, path, a, b in x.at if on == side),
                       key=lambda x: x[:2])
        for i, (_, end, path, k) in enumerate(spans):
            for start, _, other, m in spans[i + 1:]:
                if start > end + TOUCH_MM:
                    break
                if path is None or other is None or path == other:
                    group[root(k)] = root(m)
    covered: Dict[int, float] = {}
    for side in "pn":
        length: Dict[int, float] = {}
        reached: Dict[int, float] = {}
        for a, b, k in sorted((a, b, root(k)) for k, x in enumerate(bad) for on, _, a, b in x.at
                              if on == side):
            length[k] = length.get(k, 0.0) + max(0.0, b - max(a, reached.get(k, a)))
            reached[k] = max(b, reached.get(k, b))
        for k, d in length.items():
            covered[k] = max(d, covered.get(k, 0.0))
    return [covered.get(root(k), 0.0) for k in range(len(bad))]


def _is_long(run_mm: float) -> bool:
    return run_mm >= SHORT_STRETCH_MM - TOUCH_MM


def _joined(rows: Sequence[Stretch], found: Mapping[int, Tuple[str, str]], hidden: Sequence[_Bad]
            ) -> Dict[int, Tuple[str, str]]:
    """The verdict and reason of each row that is judged, from every row's own (``found``) and what lies
    ``hidden`` in the sections that pass. A short row counts only in a run of touching stretches that are not
    inside the limits, long together: it fails where coupled rows that all fail are that long, else it is not
    judged. Something hidden in such a run makes its section not judged, never a fail."""
    bad = [_Bad(k, _places(rows[k]), *x) for k, x in found.items() if x[0] != PASS]
    failing = [x for x in bad if x.verdict == FAIL and isinstance(rows[x.row], PairSection)]
    fails = {x.row: run for x, run in zip(failing, _runs(failing)) if _is_long(run)}
    out = {k: x for k, x in found.items() if not _is_short(rows[k])}
    for x, run in zip([*bad, *hidden], _runs([*bad, *hidden])):
        if found[x.row][0] == PASS:
            if _is_long(run) and out.get(x.row, (PASS,))[0] == PASS:
                out[x.row] = NOT_JUDGED, f"in a run of {run:.4g} mm not inside the limits: {x.reason}"
        elif _is_short(rows[x.row]) and _is_long(run):
            fail = x.row in fails
            out[x.row] = (FAIL if fail else NOT_JUDGED,
                          f"in a run of {fails[x.row] if fail else run:.4g} mm "
                          f"{'outside' if fail else 'not inside'} the limits, cut into pieces: {x.reason}")
    return out


def _is_short(s: Stretch) -> bool:
    length = s.run_mm if isinstance(s, PairApart) else s.length_mm
    return length < SHORT_STRETCH_MM and not s.blocking


def _numbered(r: PairResult) -> List[Tuple[int, Stretch]]:
    """The coupled sections by their own index, then the uncoupled stretches, numbered on."""
    first = max((s.index for s in r.sections), default=-1) + 1
    return [(s.index, s) for s in r.sections] + list(enumerate(r.apart, first))


def _section_entries(r: PairResult) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The Zdiff and Zcm entries, and each section's and uncoupled stretch's own verdict ("": only listed)."""
    entries: List[Dict[str, Any]] = []
    rows = _numbered(r)
    own: List[List[str]] = [[] for _ in rows]
    for z in ("zdiff", "zcm"):
        lim = _limit(r.limits, f"{z}_min_ohm", f"{z}_max_ohm")
        if lim is None:
            continue
        low, high = r.limits.get(f"{z}_min_ohm"), r.limits.get(f"{z}_max_ohm")
        found: Dict[int, Tuple[str, str]] = {}
        hidden: List[_Bad] = []
        for k, (_, s) in enumerate(rows):
            apart = isinstance(s, PairApart)
            if (apart and s.listed) or (r.super_quick and _is_short(s)):
                continue
            value, error = getattr(s, f"{z}_ohm"), getattr(s, f"{z}_error_ohm")
            blocking = list(s.blocking) + ([] if apart or s.symmetric else [UNSYMMETRIC_REASON])
            verdict, reason = judge_band(value, error, s.error_reliable, low, high, unit="ohm",
                                         blocking=blocking, error_reason=s.error_reason)
            if r.super_quick:
                verdict, reason = NOT_JUDGED, SUPER_QUICK_REASON
            elif not apart and verdict == PASS:
                hidden += _hidden(r, k, s, z, low, high)
            elif apart and reason:
                reason = f"P and N apart, {s.start_mm:.4g} to {s.end_mm:.4g} mm from the drivers: {reason}"
            found[k] = verdict, reason
        judged = _joined([s for _, s in rows], found, hidden)
        for k, (verdict, reason) in sorted(judged.items()):
            index, s = rows[k]
            own[k].append(verdict)
            entries.append({"pair": r.name, "item": f"{z}_ohm", "value": _f(getattr(s, f"{z}_ohm")),
                            "value_error": _f(getattr(s, f"{z}_error_ohm")), **lim, "verdict": verdict,
                            "reason": reason, "section": index, "coupled": isinstance(s, PairSection)})
        if not any(isinstance(rows[k][1], PairSection) for k in judged):
            entries.append({"pair": r.name, "item": f"{z}_ohm", "value": None, "value_error": None, **lim,
                            "verdict": NOT_JUDGED, "section": None, "coupled": True,
                            "reason": f"no coupled section of {SHORT_STRETCH_MM:g} mm or longer to judge"})
    verdicts = ["" if isinstance(s, PairApart) and s.listed else SHORT if _is_short(s) and not v else worst(v)
                for (_, s), v in zip(rows, own)]
    return entries, verdicts


def _skew_entries(r: PairResult) -> List[Dict[str, Any]]:
    lim = _limit(r.limits, None, "skew_max_s")
    if lim is None:
        return []
    head = {"pair": r.name, "item": "skew_s"}
    out = []
    for c in r.corners:
        for x in c.receivers:
            blocking = [] if x.skew_reliable else [x.skew_reason or "the skew could not be measured"]
            blocking += [x.skew_error_reason] if x.skew_error_reason else []
            verdict, reason = judge_band(x.skew_s, x.skew_error_s, True, None, r.limits["skew_max_s"],
                                         unit="s", blocking=blocking)
            if r.super_quick:
                verdict, reason = NOT_JUDGED, SUPER_QUICK_REASON
            out.append({**head, "value": _f(x.skew_s), "value_error": _f(x.skew_error_s), **lim,
                        "verdict": verdict, "reason": reason, "section": None, "corner": c.corner,
                        "probe_p": x.probe_p, "probe_n": x.probe_n})
    if not out:
        out.append({**head, "value": None, "value_error": None, **lim, "verdict": NOT_JUDGED,
                    "reason": NO_SKEW_REASON, "section": None, "corner": "",
                    "probe_p": "", "probe_n": ""})
    return out


def _sections_own(entries: Sequence[Mapping[str, Any]]) -> List[str]:
    """How the coupled sections' own Zdiff stands to its limits, in words: it is judged although the pair is
    held back. Empty without such limits."""
    own = [e["verdict"] for e in entries if e["item"] == "zdiff_ohm" and e.get("coupled")
           and e["section"] is not None]
    if not own:
        return []
    if set(own) == {PASS}:
        return ["the coupled sections' own Zdiff is inside the limits"]
    words = (FAIL, "outside the limits"), (NOT_JUDGED, "not judged"), (PASS, "inside")
    parts = [f"{own.count(v)} {text}" for v, text in words if v in own]
    return [f"the coupled sections' own Zdiff: {', '.join(parts)}"]


def _held_back(r: PairResult, entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """``entries`` with the pair's ``open_points``: they enter the skew and are not in its value, so a skew
    that passes is not judged; an entry of their own (no limit) holds the pair back. Without limits nothing
    is judged and nothing is added."""
    if not r.open_points or not entries:
        return entries
    why = "; ".join(r.open_points)
    bends = any(x.startswith(BENDS) for x in r.open_points)
    out = [dict(e, verdict=NOT_JUDGED, reason=f"never a pass here: {why}")
           if e["item"] == "skew_s" and e["verdict"] == PASS else e for e in entries]
    return out + [{"pair": r.name, "item": COUPLING_ITEM, "value": None, "value_error": None, "limit": None,
                   "limit_kind": None, "source": None, "verdict": NOT_JUDGED,
                   "reason": "; ".join([why, *(_sections_own(entries) if bends else [])]), "section": None}]


def worst(verdicts: Sequence[str]) -> str:
    """Fail, else not judged, else pass; nothing judged: not judged."""
    if FAIL in verdicts:
        return FAIL
    return PASS if verdicts and all(v == PASS for v in verdicts) else NOT_JUDGED


# ---------------------------------------------------------------------- the document

def _less(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return None if a is None or b is None else a - b


def _member_doc(m: PairMember) -> Dict[str, Any]:
    return {"channel": m.channel, "nets": list(m.nets), "driver": m.driver, "receivers": list(m.receivers),
            "length_mm": m.length_mm, "delay_s": _f(m.delay_s)}


def _receiver_doc(x: PairReceiver) -> Dict[str, Any]:
    return {"probe_p": x.probe_p, "probe_n": x.probe_n, "v_diff_high_v": _f(x.v_diff_high_v),
            "v_diff_low_v": _f(x.v_diff_low_v), "cm_peak_to_peak_v": _f(x.cm_peak_to_peak_v),
            "skew_s": _f(x.skew_s), "skew_n_minus_p_s": _f(x.skew_n_minus_p_s),
            "skew_error_s": _f(x.skew_error_s), "skew_step_error_s": _f(x.skew_step_error_s),
            "skew_line_error_s": _f(x.skew_line_error_s), "skew_error_reason": x.skew_error_reason,
            "skew_reliable": bool(x.skew_reliable),
            "skew_reason": x.skew_reason}


def _stretch_doc(index: int, s: Stretch, verdict: str) -> Dict[str, Any]:
    """One row of the document's ``profile``: a coupled section, or a stretch where a line runs uncoupled
    (``coupled`` False: no Zodd and Zeven, each line's Z0 instead, ``note`` why it is only listed;
    ``symmetric`` True, its values are no approximation)."""
    apart = isinstance(s, PairApart)
    return {"index": index, "start_mm": s.start_mm, "end_mm": s.end_mm,
            "length_mm": s.end_mm - s.start_mm if apart else s.length_mm, "layer": s.layer,
            "coupled": not apart, "width_p_mm": s.width_p_mm, "width_n_mm": s.width_n_mm,
            "gap_mm": None if apart else s.gap_mm,
            "zodd_ohm": None if apart else _f(s.zodd_ohm), "zeven_ohm": None if apart else _f(s.zeven_ohm),
            "zdiff_ohm": _f(s.zdiff_ohm), "zcm_ohm": _f(s.zcm_ohm),
            "zdiff_error_ohm": _f(s.zdiff_error_ohm), "zcm_error_ohm": _f(s.zcm_error_ohm),
            "error_reliable": bool(s.error_reliable), "symmetric": True if apart else bool(s.symmetric),
            "verdict": verdict, "blocking": list(s.blocking), "path": None if apart else s.path,
            "uncoupled_p_mm": s.uncoupled_p_mm if apart else 0.0,
            "uncoupled_n_mm": s.uncoupled_n_mm if apart else 0.0,
            "z0_p_ohm": _f(s.z0_p_ohm) if apart else None, "z0_n_ohm": _f(s.z0_n_ohm) if apart else None,
            "receiver": s.receiver if apart else None, "note": s.listed if apart else ""}


def _not_covered(r: PairResult, own: Sequence[str]) -> str:
    """The uncoupled lengths to the first receiver that no impedance limit judges, by why. ``own``: each
    row's verdict (:func:`_section_entries`)."""
    short = [s for (_, s), v in zip(_numbered(r), own) if isinstance(s, PairApart) and v == SHORT]
    first = r.p.receivers[0] if r.p.receivers else ""
    said = []
    for what, of in (("over pads, vias and branches", [s for s in r.apart if s.listed not in ("", INSIDE)]),
                     ("longer than the other line inside coupled sections",
                      [s for s in r.apart if s.listed == INSIDE]),
                     (f"in stretches under {SHORT_STRETCH_MM:g} mm", short)):
        p, n = (math.fsum(getattr(s, k) for s in of if s.receiver in ("", first))
                for k in ("uncoupled_p_mm", "uncoupled_n_mm"))
        if max(p, n) > 1e-6:                                                     # 1 nm: a rounding
            said.append(f"{p:.4g} mm of P and {n:.4g} mm of N {what}")
    return f" Listed, not judged against an impedance limit: {'; '.join(said)}." if said else ""


def pair_doc(r: PairResult, files: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """One pair of the document, judged. ``files``: its ``waveform_csv``, ``waveform_png`` and
    ``zdiff_png``."""
    files = files or {}
    limits = {k: r.limits.get(k) for k in LIMIT_KEYS}
    z_entries, own = _section_entries(r)
    entries = _held_back(r, z_entries + _skew_entries(r))
    verdict = worst([e["verdict"] for e in entries])
    coupled = math.fsum(s.length_mm for s in r.sections)
    beside = {k: coupled if m.coupled_mm is None else m.coupled_mm for k, m in (("p", r.p), ("n", r.n))}
    apart = {k: max(0.0, m.length_mm - beside[k]) for k, m in (("p", r.p), ("n", r.n))}
    if r.super_quick:
        note = SUPER_QUICK_NOTE
    elif not entries:
        note = NO_LIMIT_NOTE
    else:
        note = RULE + (_not_covered(r, own) if z_entries else "")
    profile = [_stretch_doc(k, s, v) for (k, s), v in zip(_numbered(r), own)]
    corners = {c.corner: {"step_s": c.step_s, "step_error_v": _f(c.step_error_v),
                          "step_error_within_target": c.step_error_within_target,
                          "merge_error_v": _f(c.merge_error_v),
                          "launch_delay_p_s": c.launch_s[0], "launch_delay_n_s": c.launch_s[1],
                          "receivers": [_receiver_doc(x) for x in c.receivers], "warnings": list(c.warnings)}
               for c in r.corners}
    return {
        "name": r.name, "p": _member_doc(r.p), "n": _member_doc(r.n),
        "verdict": verdict, "verdict_note": note,
        "profile": profile, "limits": limits, "coupled_length_mm": coupled,
        "uncoupled_length_p_mm": apart["p"], "uncoupled_length_n_mm": apart["n"],
        "length_difference_mm": r.n.length_mm - r.p.length_mm,
        "delay_difference_s": _less(_f(r.n.delay_s), _f(r.p.delay_s)),
        "across_parts": [dict(p) for p in r.across_parts], "corners": corners, "verdicts": entries,
        "waveform_csv": files.get("waveform_csv", ""), "waveform_png": files.get("waveform_png", ""),
        "zdiff_png": files.get("zdiff_png", ""), "technical_trial": True,
        "assumptions": list(dict.fromkeys(r.assumptions)), "warnings": list(dict.fromkeys(r.warnings)),
    }


def pair_summary(pairs: Sequence[Dict[str, Any]], blocked: Sequence[Dict[str, Any]],
                 requested: Sequence[str], *, project: str = "", board: str = "",
                 assumptions: Sequence[str] = (), warnings: Sequence[str] = (),
                 versions: Optional[Dict[str, Any]] = None,
                 estimate: Optional[Dict[str, Any]] = None, stats: Optional[Dict[str, Any]] = None
                 ) -> Dict[str, Any]:
    """The ``si_pair`` document of :func:`pair_doc`'s ``pairs`` and the ``blocked`` ones (each ``{name, code,
    message, hint}``, with ``verdict`` "not_judged" for an IBIS model that is not in the library), in the
    order asked for; the service then stamps the level, the mesher and the summary file."""
    failed = [v for p in pairs for v in p["verdicts"] if v["verdict"] == FAIL]
    held = [v for p in pairs for v in p["verdicts"] if v["verdict"] == NOT_JUDGED]
    held += [{"pair": b["name"], "item": b["code"], "verdict": NOT_JUDGED, "reason": b["message"]}
             for b in blocked if b.get("verdict") == NOT_JUDGED]
    errors = [b["name"] for b in blocked if b.get("verdict", ERROR) == ERROR]
    if errors:
        verdict, note = ERROR, (f"Error: {len(errors)} pair(s) not solved ({', '.join(errors)}): each one's "
                                f"entry gives its code and hint; the others ran. {RULE}")
    elif failed:
        verdict, note = FAIL, RULE
    elif held:
        verdict, note = NOT_JUDGED, RULE
    elif any(p["verdict"] == PASS for p in pairs):
        free = [p["name"] for p in pairs if not p["verdicts"]]
        verdict, note = PASS, RULE + (f" No limits set, nothing judged: {', '.join(free)}." if free else "")
    else:
        verdict, note = NOT_JUDGED, NO_LIMIT_NOTE
    rank = {n: i for i, n in enumerate(requested)}
    docs = sorted([*pairs, *(blocked_doc(b) for b in blocked)], key=lambda d: rank.get(d["name"], len(rank)))
    return {"kind": "si_pair", "project": project, "board": board,
            "verdict": verdict, "verdict_note": note, "failed": failed, "not_judged": held, "pairs": docs,
            "assumptions": list(dict.fromkeys(assumptions)), "warnings": list(dict.fromkeys(warnings)),
            "versions": dict(versions or {}), "estimate": dict(estimate or {"pairs": []}),
            "stats": dict(stats or {}), "extraction_mode": {}, "super_quick": False, "disclaimer": None,
            "summary_file": ""}


# ---------------------------------------------------------------------- text

def _num(x: Any, fmt: str = ".4g", scale: float = 1.0, unit: str = "") -> str:
    if x is None:
        return "–"
    return f"{x * scale:{fmt}}" + (f" {unit}" if unit else "")


def _with_error(value: Any, error: Any) -> str:
    return _num(value) + ("" if error is None else f" ± {_num(error, '.2g')}") + " Ω"


def _verdict_line(v: Mapping[str, Any]) -> str:
    if v["item"] == COUPLING_ITEM:
        return f"{v['verdict'].upper():10s} {v['item']}: {v['reason']}"
    scale, unit = (1e12, "ps") if v["item"].endswith("_s") else (1.0, "Ω")
    limit = v.get("limit")
    limits = " .. ".join(_num(x, scale=scale) for x in (limit if isinstance(limit, list) else [limit]))
    alone = "" if v.get("coupled", True) else " (uncoupled)"
    where = (f"section {v['section']}{alone}" if v.get("section") is not None else
             f"{v['probe_p']}/{v['probe_n']} ({v['corner']})" if v.get("probe_p") else "")
    source = (v.get("source") or {}).get("text", "")
    return (f"{v['verdict'].upper():10s} {v['item']}{' ' + where if where else ''}: "
            f"{_num(v.get('value'), scale=scale, unit=unit)} (limit {v.get('limit_kind')} {limits} {unit}"
            f"{', ' + source if source else ''})" + (f": {v['reason']}" if v.get("reason") else ""))


def _part_text(p: Mapping[str, Any]) -> str:
    value = next((f"{p[k]:g} {u}" for k, u in (("resistance_ohm", "ohm"), ("capacitance_f", "F"),
                                               ("inductance_h", "H")) if p.get(k) is not None), "no value")
    return f"{p['ref']} ({value}, {' to '.join(p['pins'])})"


def _apart_text(s: Mapping[str, Any]) -> str:
    """A stretch where P or N runs uncoupled, on one line."""
    head = (f"  section {s['index']} (uncoupled): {_num(s['start_mm'])}..{_num(s['end_mm'])} mm to "
            f"{s['receiver']}, {_num(s['uncoupled_p_mm'])} mm of P and {_num(s['uncoupled_n_mm'])} mm of N: ")
    if s["note"]:
        return head + f"{s['note']}, not judged"
    return (head + f"Z0 P {_num(s['z0_p_ohm'])} Ω, N {_num(s['z0_n_ohm'])} Ω, "
            f"Zdiff {_with_error(s['zdiff_ohm'], s['zdiff_error_ohm'])}, "
            f"Zcm {_with_error(s['zcm_ohm'], s['zcm_error_ohm'])}"
            + ("" if s["error_reliable"] else " (error not reliable)")
            + (", short stretch, not judged" if s["verdict"] == SHORT else ""))


def _inside_text(rows: Sequence[Mapping[str, Any]]) -> str:
    """The lengths only listed inside coupled sections, joined on one line."""
    first, last = rows[0]["index"], rows[-1]["index"]
    p, n = (math.fsum(s[f"uncoupled_{x}_mm"] for s in rows) for x in "pn")
    which = f"section {first}" if first == last else f"{len(rows)} of the sections {first}..{last}"
    return (f"  {which} (uncoupled): {_num(p)} mm of P and {_num(n)} mm of N in all: {INSIDE}, "
            "only listed")


def _pair_lines(p: Mapping[str, Any]) -> List[str]:
    """One solved pair's lines."""
    a, b = p["p"], p["n"]
    out = [f"Pair {p['name']}: {p['verdict'].upper()}; P {a['channel']} ({a['driver']} to "
           f"{', '.join(a['receivers'])}), N {b['channel']} ({b['driver']} to {', '.join(b['receivers'])})",
           f"  length P {_num(a['length_mm'])} mm, N {_num(b['length_mm'])} mm (N less P "
           f"{_num(p['length_difference_mm'])} mm; delay difference "
           f"{_num(p['delay_difference_s'], '.4g', 1e12)} ps, each line alone); coupled "
           f"{_num(p['coupled_length_mm'])} mm, uncoupled P {_num(p['uncoupled_length_p_mm'])} mm, N "
           f"{_num(p['uncoupled_length_n_mm'])} mm"]
    if p.get("across_parts"):
        out.append("  across the pair: " + ", ".join(_part_text(x) for x in p["across_parts"]))
    inside = [s for s in p["profile"] if s.get("note") == INSIDE]
    for s in p["profile"]:
        if s.get("note") == INSIDE:
            if s is inside[0]:
                out.append(_inside_text(inside))
            continue
        if not s["coupled"]:
            out.append(_apart_text(s))
            continue
        out.append(f"  section {s['index']}: {_num(s['start_mm'])}..{_num(s['end_mm'])} mm on {s['layer']}: "
                   f"Zdiff {_with_error(s['zdiff_ohm'], s['zdiff_error_ohm'])}, "
                   f"Zcm {_with_error(s['zcm_ohm'], s['zcm_error_ohm'])}"
                   + ("" if s["symmetric"] else " (approximation: P and N are not equal)")
                   + ("" if s["error_reliable"] else " (error not reliable)")
                   + (", short stretch, not judged" if s["verdict"] == SHORT else ""))
    for name, c in p["corners"].items():
        out.append(f"  corner {name}: step {_num(c['step_s'], '.4g', 1e12)} ps, step error "
                   f"{_num(c['step_error_v'], '.3g', 1e3)} mV"
                   + "".join(f"; {x.upper()} launches {_num(late, '.4g', 1e12)} ps later ([Diff Pin])"
                             for x in "pn" if (late := c.get(f"launch_delay_{x}_s"))))
        for x in c["receivers"]:
            error = x.get("skew_error_s")
            skew = (_num(x["skew_s"], ".4g", 1e12)
                    + ("" if error is None else f" ± {_num(error, '.2g', 1e12)}") + " ps")
            out.append(f"    {x['probe_p']}/{x['probe_n']}: difference {_num(x['v_diff_low_v'])} to "
                       f"{_num(x['v_diff_high_v'])} V, common mode "
                       f"{_num(x['cm_peak_to_peak_v'], '.3g', 1e3)} mV peak to peak, skew {skew}"
                       + ("" if x["skew_reliable"] else f" (not reliable: {x['skew_reason']})"))
    out += [f"  {_verdict_line(v)}" for v in p["verdicts"]]
    if p.get("technical_trial") and p["corners"]:
        out.append(f"  {TRIAL_NOTE}")
    out.append(f"  {p['verdict_note']}")
    files = [p[k] for k in ("waveform_csv", "waveform_png", "zdiff_png") if p.get(k)]
    if files:
        out.append(f"  files: {', '.join(files)}")
    return out + [f"  warning: {w}" for w in p.get("warnings", [])]


def pair_text(doc: Mapping[str, Any]) -> List[str]:
    """The ``si pair`` report as lines of text."""
    lines = disclaimer_lines(doc) + ["SI pair: each differential pair's impedances along the line, its "
                                     "waveforms and skew, against the pair's own limits."] + mode_lines(doc)
    for p in doc["pairs"]:
        if "error" in p:
            e = p["error"]
            label = "NOT JUDGED" if p.get("verdict") == NOT_JUDGED else "BLOCKED"
            lines += [f"{label} {p['name']} ({e['code']}): {e['message']}", f"  hint: {e['hint']}"]
        else:
            lines += _pair_lines(p)
    lines.append(f"Verdict: {doc['verdict']}. {doc['verdict_note']}")
    return lines + [f"warning: {w}" for w in doc.get("warnings", [])]


# ---------------------------------------------------------------------- CSV

PAIR_CSV_HEADER = ["pair", "row", "section", "corner", "probe_p", "probe_n", "item", "value", "value_error",
                   "limit_min", "limit_max", "source", "verdict", "reason"]


def _cell(x: Any) -> str:
    return "" if x is None else repr(x) if isinstance(x, float) else str(x)


def _limit_cells(v: Mapping[str, Any]) -> List[str]:
    limit, kind = v.get("limit"), v.get("limit_kind")
    low, high = limit if isinstance(limit, list) else (limit if kind == "min" else None,
                                                       limit if kind == "max" else None)
    return [_cell(low), _cell(high)]


def write_pair_csv(doc: Mapping[str, Any], path) -> Path:
    """The document's table, one row per coupled section (``row`` "section": its Zdiff), per stretch where a
    line runs uncoupled ("uncoupled": its Zdiff, its place and lengths in ``reason``), per receiver and
    corner ("receiver": its skew) and per verdict ("verdict"); the unit is in ``item``. A blocked pair is one
    "error" row."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerows(disclaimer_rows(doc))
        w.writerow(PAIR_CSV_HEADER)
        for p in doc["pairs"]:
            if "error" in p:
                w.writerow([p["name"], "error", "", "", "", "", p["error"]["code"], "", "", "", "", "",
                            p["verdict"], p["error"]["message"]])
                continue
            for s in p["profile"]:
                said = "" if s["coupled"] else (
                    f"{s['start_mm']:.4g} to {s['end_mm']:.4g} mm to {s['receiver']}: "
                    f"{s['uncoupled_p_mm']:.4g} mm of P and {s['uncoupled_n_mm']:.4g} mm of N uncoupled"
                    + (f"; {s['note']}" if s["note"] else ""))
                w.writerow([p["name"], "section" if s["coupled"] else "uncoupled", s["index"], "", "", "",
                            "zdiff_ohm", _cell(s["zdiff_ohm"]), _cell(s["zdiff_error_ohm"]), "", "", "",
                            s["verdict"], said])
            for corner, c in p["corners"].items():
                for x in c["receivers"]:
                    w.writerow([p["name"], "receiver", "", corner, x["probe_p"], x["probe_n"], "skew_s",
                                _cell(x["skew_s"]), _cell(x.get("skew_error_s")), "", "", "", "",
                                x["skew_reason"]])
            for v in p["verdicts"]:
                w.writerow([p["name"], "verdict", _cell(v.get("section")), v.get("corner", ""),
                            v.get("probe_p", ""), v.get("probe_n", ""), v["item"], _cell(v["value"]),
                            _cell(v["value_error"]), *_limit_cells(v),
                            (v.get("source") or {}).get("text", ""), v["verdict"], v["reason"]])
    return path


Probes = Sequence[Tuple[str, str]]


def _columns(c: SiCornerWaves, probes: Probes) -> Dict[str, Any]:
    """P, N, their difference and common mode at each pair of probes, by column name."""
    out: Dict[str, Any] = {}
    for p, n in probes:
        v_p, v_n = c.voltages_v[p], c.voltages_v[n]
        out.update({f"{p}_v": v_p, f"{n}_v": v_n, f"{p}-{n}_diff_v": v_p - v_n,
                    f"{p}-{n}_cm_v": 0.5 * (v_p + v_n)})
    return out


def write_pair_wave_csv(waves: Sequence[SiCornerWaves], probes: Probes, path, disclaimer: Optional[str] = None
                        ) -> Path:
    """A pair's waveforms: one row per sample of each corner; per pair of ``probes`` (P pin, N pin) the two
    voltages, ``<P>-<N>_diff_v`` and ``<P>-<N>_cm_v``; ``disclaimer`` (a super quick run's) the first row."""
    path = Path(path)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerows(disclaimer_rows(disclaimer))
        header = False
        for c in waves:
            cols = _columns(c, probes)
            if not header:
                w.writerow(["corner", "time_s", *cols])
                header = True
            for k, t in enumerate(c.times_s):
                w.writerow([c.corner, repr(float(t)), *[repr(float(col[k])) for col in cols.values()]])
    return path


# ---------------------------------------------------------------------- PNG

def draw_pair_waves(fig, waves: Sequence[SiCornerWaves], probes: Probes, *, title: str = "") -> None:
    """A pair's waveforms into ``fig`` (a matplotlib Figure, with the current rc): per pair of probes one
    panel with P (solid) and N (dashed), and one with their difference (solid) and common mode (dotted), a
    colour per corner."""
    n = max(1, 2 * len(probes))
    for i, (p, q) in enumerate(probes):
        lines, both = fig.add_subplot(n, 1, 2 * i + 1), fig.add_subplot(n, 1, 2 * i + 2)
        for k, c in enumerate(waves):
            t, cols, color = [x * 1e9 for x in c.times_s], _columns(c, [(p, q)]), f"C{k}"
            lines.plot(t, cols[f"{p}_v"], lw=1.0, color=color, label=f"{c.corner}: P")
            lines.plot(t, cols[f"{q}_v"], lw=1.0, ls="--", color=color, label=f"{c.corner}: N")
            both.plot(t, cols[f"{p}-{q}_diff_v"], lw=1.0, color=color, label=f"{c.corner}: P - N")
            both.plot(t, cols[f"{p}-{q}_cm_v"], lw=1.0, ls=":", color=color, label=f"{c.corner}: common mode")
        lines.set_ylabel(f"{p}, {q} (V)")
        both.set_ylabel("P - N, common mode (V)")
        for ax in (lines, both):
            ax.grid(True, lw=0.3)
            if i == 0:
                ax.legend(fontsize=7, loc="lower right")
        if i == 0 and title:
            lines.set_title(title)
    if probes:
        fig.axes[-1].set_xlabel("time (ns)")


@writes_figure
def _save(draw, size: Tuple[float, float], path, dpi: int) -> Path:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    fig = Figure(figsize=size, dpi=dpi)
    FigureCanvasAgg(fig)
    draw(fig)
    fig.tight_layout()
    fig.savefig(path)
    return Path(path)


@writes_figure
def write_pair_wave_png(waves: Sequence[SiCornerWaves], probes: Probes, path, *, title: str = "",
                        dpi: int = 110) -> Path:
    """:func:`draw_pair_waves` as a PNG (headless)."""
    size = (8.0, 4.4 * max(1, len(probes)) + 0.6)
    return _save(lambda fig: draw_pair_waves(fig, waves, probes, title=title), size, path, dpi)


_COLORS = {FAIL: "#d62728", NOT_JUDGED: "#ff7f0e"}


def draw_pair_impedance(ax, pair: Mapping[str, Any], z: str = "zdiff") -> None:
    """Zdiff (or ``z`` "zcm") of a pair's document along P: a step per section with its error as a band,
    dashed where the lines run apart, the limits dashed; red where the item fails and orange where it has a
    limit and is not judged; the lengths that are only listed stay empty."""
    verdict_at = {v["section"]: v["verdict"] for v in pair["verdicts"] if v["item"] == f"{z}_ohm"}
    for s in pair["profile"]:
        span, value, error = [s["start_mm"], s["end_mm"]], s[f"{z}_ohm"], s[f"{z}_error_ohm"]
        if value is None and s.get("note"):
            continue
        if value is None:
            ax.axvspan(*span, color="#d62728", alpha=0.12, lw=0)
            continue
        color = _COLORS.get(verdict_at.get(s["index"], ""), "#1f1f1f")
        ax.plot(span, [value] * 2, color=color, lw=1.8,
                ls="-" if s["error_reliable"] and s["coupled"] else "--")
        if error is not None:
            ax.fill_between(span, [value - error] * 2, [value + error] * 2, color=color, alpha=0.2, lw=0)
    for key in (f"{z}_min_ohm", f"{z}_max_ohm"):
        value = pair["limits"].get(key)
        if value is not None:
            ax.axhline(value, color="#d62728", lw=0.9, ls="--")
            ax.annotate(f"{key} {value:g}", (0.0, value), xycoords=("axes fraction", "data"),
                        textcoords="offset points", xytext=(2, 2), fontsize=7, color="#d62728")
    ax.set_xlim(0.0, max(pair["p"]["length_mm"], pair["n"]["length_mm"], 1e-3))
    ax.set_ylabel(f"{'Zdiff' if z == 'zdiff' else 'Zcm'} (Ω)")
    ax.margins(y=0.15)
    ax.grid(True, alpha=0.3)


@writes_figure
def write_zdiff_png(pair: Mapping[str, Any], path, dpi: int = 110) -> Path:
    """Zdiff and Zcm along P (:func:`draw_pair_impedance`), one panel each, as a PNG (headless)."""
    def draw(fig):
        for i, z in enumerate(("zdiff", "zcm")):
            draw_pair_impedance(fig.add_subplot(2, 1, i + 1), pair, z)
        fig.axes[0].set_title(f"{pair['name']}: impedances along the pair (dashed: apart)", fontsize=9)
        fig.axes[-1].set_xlabel("distance from P's driver (mm of track)")
    return _save(draw, (8.0, 5.0), path, dpi)
