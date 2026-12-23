"""Crosstalk results (0.7.0): the noise the neighbours of a held line put on it, judged, and its document,
text, CSV and PNG (no engine, no Qt). The document's shape: ``tests/data/si_crosstalk_doc.json``.

What is judged (owner's decisions of 2026-12-23), at each receiver of the victim, in each run made (IBIS
corner x victim held low or high x the aggressors' edge):

* ``held_level_v``: the held level with the noise towards the threshold. Held low: the highest voltage
  against Vinl; held high: the lowest one against Vinh. The thresholds are the solve's
  (:func:`coppernicus.si_verdicts.resolve_thresholds`: the user's or a preset, else the IBIS model's).
* ``noise_peak_v``: that peak alone, only against the user's ``limits.noise_peak_v``.

The peak on the other side (beyond the rail) and the driver's end are reported, never judged; but a peak on
the other side above ``noise_peak_v`` holds that item's pass back.

What is added to the simulated peak is in one place, :func:`added_noise`, with the error of joining short
coupled sections and of the time step from the run (:class:`NoiseParts` holds them all):

* ``coupling_error_v``: the errors of the simulated nets' coupling, and what they can send through lines that
  are not in the simulation (``through_v``);
* ``hidden_v``: a line that is no member is held at 0 V in the cuts, so it takes away most of the coupling of
  an aggressor behind it. That aggressor (``hidden_by``) counts with its whole estimate, as an error;
* ``left_out_v``: the neighbours not simulated;
* ``elsewhere_v``: a net that runs beside other lines away from the victim (``elsewhere_mm`` > 0) can bring
  their noise along, simulated, left out or quiet: it counts once more;
* ``chains_v``: in a stripline, noise passed on from line to line, :data:`STRIPLINE_CHAIN_SHARE` of a swing;
* ``pads_vias_v``: the coupling at the pads and vias, and along the track that is in no coupled section: the
  simulation couples only track beside track. Not given: not known, so nothing passes;
* ``unseen_v``: the bound on the copper not looked at.

The estimates are the ranking's, those of a line matched at both ends. At an open receiver the far-end noise
doubles, and the near-end noise, reflected by the victim's low-impedance driver, arrives there too and doubles
as well. So a net counts as 2 (NEXT + |FEXT|), its error the same way but for ``through_v``, which both errors
hold (:func:`open_end_error_v`), and a bound on one peak (max of the two) as 4 times it (:func:`open_end_v`,
:data:`PEAK_TO_OPEN_END`). When the simulation shows more than that for the nets it has, all are raised by the
same ratio (:func:`ends_factor`). ``elsewhere_v`` and ``chains_v`` rest on a campaign of cases solved exactly
(``tests/si_refs/crosstalk_campaign.py``), not on a proof.

A differential pair as the victim (``victim.kind`` "pair") is held in one of its two states: low is P low and
N high. The noise is measured on each line and on their difference, P less N, and the user's
``limits.noise_peak_v`` judges all three: 0.7 reads no differential threshold. A neighbour's estimate is the
sum of its noise on the two lines, and is added whole to each of the three: which sign a net not simulated
has on the second line is not known, and what one line picks up it passes on to the other. The step's and the
joining's error are those of one voltage, so the difference has them twice.

Outcomes (:func:`judge_noise`), in this order:

1. super quick, or a receiver without thresholds: not judged (as in ``si solve``, a limit of the user's then
   still judges the peak, but the group stays not judged; for a pair, whose thresholds 0.7 does not read, that
   limit alone decides);
2. the value less its errors (coupling, joining, step, hidden aggressors) is still beyond the limit: fail.
   The nets left out take no part here: they need not switch, so the simulated run alone is a real case;
3. only the value with everything added is beyond it: not judged, "straddles";
4. everything added is inside, but a neighbour's drive is assumed, an error is not reliable, a value is
   missing, the group has a doubt of its own (``doubts``: coupling the sections may miss) or the noise has not
   ended in the window: not judged, saying which;
5. else pass.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from coppernicus.figure_lock import writes_figure
from coppernicus.results import SiCornerWaves
from coppernicus.si_verdicts import (
    FAIL,
    NO_THRESHOLDS_REASON,
    NOT_JUDGED,
    PASS,
    Source,
    Thresholds,
)
from coppernicus.signal_integrity import (
    ERROR,
    SUPER_QUICK_REASON,
    _cell,
    _in_order,
    _num,
    blocked_doc,
    disclaimer_lines,
    disclaimer_rows,
    mode_lines,
)

LOW, HIGH = "low", "high"
VICTIM_STATES = (LOW, HIGH)
SIMULATED, LEFT_OUT, NO_CHANNEL, QUIET = "simulated", "left_out", "no_channel", "quiet"
HELD_LEVEL, NOISE_PEAK = "held_level_v", "noise_peak_v"
NOISE_LIMIT_KEY = "limits.noise_peak_v"

RULE = ("Judged at each receiver in every run made: the held level with the noise against the receiver's "
        "Vinl (held low) or Vinh (held high), and the peak against limits.noise_peak_v when set. A pass "
        "includes the errors of the coupling, of joining short sections and of the step, the aggressors "
        "hidden by a line not simulated, the neighbours not simulated, the noise brought from elsewhere or "
        "passed on from line to line, and the bound on the copper not looked at; the peak beyond the "
        "rail and the driver's end are reported, not judged.")
FIND_ONLY_NOTE = "Neighbours ranked only (find only): nothing was simulated, so nothing is judged."
P, N, DIFFERENCE = "p", "n", "difference"           # an end's ``signal``, for a pair
SIGNALS = {P: "noise on P", N: "noise on N", DIFFERENCE: "noise on the difference P - N"}
PAIR_REASON = ("a pair's differential thresholds are not read in 0.7: the level is not judged, only the "
               "noise against limits.noise_peak_v")
NOTHING_SIMULATED = ("no aggressor was simulated: no neighbour found has a channel with a confirmed driver")

ASSUMPTIONS: Tuple[str, ...] = (
    "crosstalk verdicts: at the victim's receivers only, against the thresholds that judge a solve (IBIS "
    "Vinl/Vinh, a preset the user chose or the user's) and the user's limits.noise_peak_v",
    "a fail needs the value less its errors (coupling, joining, step, hidden aggressors) beyond the limit; "
    "a pass needs everything added inside it (the errors, neighbours not simulated, copper not looked at), "
    "every neighbour's drive confirmed and every error reliable; anything between is not judged",
    "the neighbours not simulated are added at their full estimates, as if all peaked together with the "
    "simulated noise; nets the user declared quiet are listed and not added",
    "the ranking's estimates are those of a line matched at both ends; in the verdict a neighbour not "
    "simulated counts as at an open receiver, 2 x (near-end + far-end noise), its error the same way, and "
    "the bound on the copper not looked at 4 times; all multiplied by ends_factor when the simulated peak is "
    "above that same sum of the simulated nets: a conservative estimate, not a proven bound",
    "the estimates take each driver's open-circuit swing, larger than the edge it launches on its line",
    "a net that also runs beside other lines away from the victim counts once more, for the noise it can "
    "bring along, and a victim on an inner layer beside other nets gets 1 % of the largest swing for the "
    "noise passed on from line to line: both rest on a campaign of cases solved exactly, not on a proof",
    "noise through a return path that two nets share is not estimated: a slot in the plane they both cross, "
    "or one ground via that carries the return current of both",
    "in a tight arc the cut stops at the arc's centre: the noise from a net inside the bend, past that "
    "centre, is not counted along the arc",
)


# ---------------------------------------------------------------------------- the verdict

def _finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


@dataclass(frozen=True)
class NoiseParts:
    """The noise at one receiver towards its threshold, in V, each >= 0 or None when not known:
    ``simulated_v`` the simulated peak, then what is added to it. ``ERRORS``: the parts that make the peak
    itself uncertain, so they are also taken off it for a fail."""
    simulated_v: Optional[float]
    coupling_error_v: Optional[float]
    merge_error_v: Optional[float]
    step_error_v: Optional[float]
    hidden_v: Optional[float]
    left_out_v: Optional[float]
    elsewhere_v: Optional[float]
    chains_v: Optional[float]
    pads_vias_v: Optional[float]
    unseen_v: Optional[float]

    NAMES = {"simulated_v": "the simulated peak", "coupling_error_v": "the coupling error",
             "merge_error_v": "the error of joining short sections", "step_error_v": "the step error",
             "hidden_v": "the noise of the aggressors behind a line not simulated",
             "left_out_v": "the noise of the nets left out",
             "elsewhere_v": "the noise the neighbours bring from elsewhere",
             "chains_v": "the noise passed on from line to line",
             "pads_vias_v": "the coupling at pads and vias",
             "unseen_v": "the bound on the copper not looked at"}
    ERRORS = ("coupling_error_v", "merge_error_v", "step_error_v", "hidden_v")

    def __post_init__(self):
        for key in self.NAMES:
            x = getattr(self, key)
            if _finite(x) and x < 0.0:
                raise ValueError(f"{key} must be >= 0, got {x!r}")

    def missing(self) -> List[str]:
        """The parts not known, in words (a pass needs them all)."""
        return [words for key, words in self.NAMES.items() if not _finite(getattr(self, key))]

    def least_v(self) -> Optional[float]:
        """The simulated peak less its errors, not below 0; None when one is not known."""
        errors = self.errors_v()
        if errors is None or not _finite(self.simulated_v):
            return None
        return max(0.0, self.simulated_v - errors)

    def errors_v(self) -> Optional[float]:
        """The sum of :data:`ERRORS`; None when one is not known."""
        return _sum([getattr(self, k) for k in self.ERRORS])

    def total_v(self) -> Optional[float]:
        """Everything added; None when a part is not known."""
        return None if self.missing() else math.fsum(getattr(self, k) for k in self.NAMES)

    def to_dict(self) -> Dict[str, Optional[float]]:
        return {**{k: getattr(self, k) if _finite(getattr(self, k)) else None for k in self.NAMES},
                "total_v": self.total_v()}


@dataclass(frozen=True)
class NoiseVerdict:
    """One item at one receiver in one run, in the words of ``si_verdicts.Verdict``; ``value_with_errors``:
    with everything added. ``ranked_only``: nothing judges it and that holds no verdict back. ``signal``: for
    a pair, what the row judges (:data:`SIGNALS`)."""
    group: str
    item: str
    probe: str
    corner: str
    victim_state: str
    aggressor_edge: str
    value: Optional[float]
    value_with_errors: Optional[float]
    limit: Optional[float]
    limit_kind: str
    source: Optional[Source]
    verdict: str
    reason: str = ""
    ranked_only: bool = False
    signal: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {"group": self.group, "item": self.item, "probe": self.probe, "corner": self.corner,
                "victim_state": self.victim_state, "aggressor_edge": self.aggressor_edge, "value": self.value,
                "value_with_errors": self.value_with_errors, "limit": self.limit,
                "limit_kind": self.limit_kind, "source": source_doc(self.source), "verdict": self.verdict,
                "reason": self.reason, **({"signal": self.signal} if self.signal else {})}


def source_doc(source: Optional[Source]) -> Optional[Dict[str, Any]]:
    """A verdict's source: ``Source.to_dict`` with ``name`` and ``citation`` always there."""
    if source is None:
        return None
    name = source.name or source.key.rsplit(".", 1)[-1] or source.keyword
    return {**source.to_dict(), "name": name, "citation": source.citation or None}


def _inside(value: float, limit: float, kind: str) -> bool:
    return value <= limit if kind == "max" else value >= limit


def judge_noise(parts: NoiseParts, *, group: str, probe: str, corner: str, victim_state: str,
                aggressor_edge: str, level_v: Optional[float], thresholds: Optional[Thresholds] = None,
                limit_v: Optional[float] = None, doubts: Sequence[str] = (), left_out: Sequence[str] = (),
                other_side_v: Optional[float] = 0.0, ended: bool = True, super_quick: bool = False,
                unreliable: Sequence[str] = (), pair: bool = False) -> List[NoiseVerdict]:
    """The items of one receiver in one run (module docstring). ``level_v``: the level the victim is held at
    there; ``thresholds``: the receiver's, None when it has none; ``limit_v``: the user's noise_peak_v;
    ``doubts``: what keeps an estimate from being a bound (:func:`doubts_of`); ``left_out``: the nets behind
    ``parts.left_out_v``; ``other_side_v``: the peak away from the threshold; ``ended``: the noise is over by
    the window's end; ``unreliable``: the simulated nets whose coupling error is not reliable (a fail says
    so); ``pair``: the victim is a differential pair."""
    if victim_state not in VICTIM_STATES:
        raise ValueError(f"the victim is held low or high, not {victim_state!r}")
    if limit_v is not None and not (_finite(limit_v) and limit_v > 0.0):
        raise ValueError(f"{NOISE_LIMIT_KEY} must be a number > 0, got {limit_v!r}")
    sign = 1.0 if victim_state == LOW else -1.0
    out: List[NoiseVerdict] = []

    def add(item: str, at: Callable[[float], Optional[float]], limit: Optional[float], kind: str,
            source: Optional[Source], outcome: Tuple[str, str], ranked_only: bool = False) -> None:
        def value(x: Optional[float]) -> Optional[float]:
            return at(x) if _finite(x) else None
        out.append(NoiseVerdict(group, item, probe, corner, victim_state, aggressor_edge,
                                value(parts.simulated_v), value(parts.total_v()), limit, kind, source,
                                *outcome, ranked_only=ranked_only))

    def level_at(x: float) -> Optional[float]:
        return level_v + sign * x if _finite(level_v) else None

    def outcome(at, limit: float, kind: str, more: Sequence[str] = ()) -> Tuple[str, str]:
        if super_quick:
            return NOT_JUDGED, SUPER_QUICK_REASON
        side = "above" if kind == "max" else "below"
        least, total = parts.least_v(), parts.total_v()
        if least is not None and at(least) is not None and not _inside(at(least), limit, kind):
            trust = f"; the coupling error of {', '.join(unreliable)} is not reliable" if unreliable else ""
            return FAIL, (f"{at(parts.simulated_v):.4g} V is {side} its limit {limit:.4g} V, even less its "
                          f"stated errors ({at(least):.4g} V){trust}")
        why: List[str] = []
        if parts.missing() or at(0.0) is None:
            unknown = parts.missing() + ([] if at(0.0) is not None else ["the held level"])
            why.append(f"not known: {', '.join(unknown)}")
        elif not _inside(at(total), limit, kind):
            text = (f"straddles its limit {limit:.4g} V: {at(parts.simulated_v):.4g} V simulated, "
                    f"{at(total):.4g} V with everything added")
            if _inside(at(parts.simulated_v + parts.errors_v()), limit, kind):
                # the errors alone do not push it over
                text += "; beyond it only with the neighbours not simulated"
                text += f" ({', '.join(left_out)})" if left_out else " and the copper not looked at"
            why.append(text)
        why += list(doubts) + list(more)
        if ended is not True:
            why.append("the noise has not ended by the window's end")
        return (NOT_JUDGED, "; ".join(why)) if why else (PASS, "")

    kind = "max" if victim_state == LOW else "min"
    if thresholds is None:
        name = "Vinl" if victim_state == LOW else "Vinh"
        missing = PAIR_REASON if pair else f"receiver {probe} has no {name}: {NO_THRESHOLDS_REASON}"
        add(HELD_LEVEL, level_at, None, kind, None,
            (NOT_JUDGED, SUPER_QUICK_REASON if super_quick else missing),
            ranked_only=pair and limit_v is not None)          # for a pair the user's limit alone decides
    else:
        limit, source = ((thresholds.vinl_v, thresholds.vinl_source) if victim_state == LOW
                         else (thresholds.vinh_v, thresholds.vinh_source))
        add(HELD_LEVEL, level_at, limit, kind, source, outcome(level_at, limit, kind))
    if limit_v is not None:
        add(NOISE_PEAK, lambda x: x, limit_v, "max", Source("user", key=NOISE_LIMIT_KEY),
            outcome(lambda x: x, limit_v, "max", _other_side(parts, other_side_v, limit_v)))
    return out


def _other_side(parts: NoiseParts, other_v: Optional[float], limit: float) -> List[str]:
    """Why the peak away from the threshold holds a pass of ``noise_peak_v`` back, or nothing."""
    if not _finite(other_v):
        return ["the peak on the other side of the level is not known"]
    if parts.missing():
        return []                                      # said already
    full = other_v + (parts.total_v() - parts.simulated_v)
    if full <= limit:
        return []
    return [f"the peak on the other side of the level, {other_v:.4g} V ({full:.4g} V with everything added), "
            "is above the limit: reported, not judged"]


# ---------------------------------------------------------------------------- one group

def _reliable(a: Mapping[str, Any]) -> bool:
    """Whether a net's errors are bounds: the ranking's, and those of its coupled sections when it has any."""
    return a.get("error_reliable") is True and a.get("coupling_error_reliable", True) is True


def doubts_of(aggressors: Sequence[Mapping[str, Any]]) -> List[str]:
    """What keeps the group's estimates from being a bound, naming the nets: a drive that is assumed, an error
    that is not reliable, no estimate. Quiet nets do not count. Anything not stated counts as a doubt."""
    found: Dict[Tuple[str, str], List[str]] = {}
    for a in aggressors:
        if a.get("state") == QUIET:                    # counts only for what it can bring from elsewhere
            if a.get("elsewhere_mm") and not _reliable(a):
                found.setdefault(("its coupling error is not reliable",
                                  "their coupling errors are not reliable"), []).append(a["net"])
            continue
        if a.get("drive_assumed") is not False:
            why = "no confirmed channel" if a.get("state") == NO_CHANNEL else "not confirmed"
            found.setdefault((f"its drive is assumed ({why})", f"their drive is assumed ({why})"),
                             []).append(a["net"])
        if not all(_finite(a.get(k)) for k in ("peak_v", "next_v", "fext_v")):
            found.setdefault(("it has no noise estimate", "they have no noise estimate"), []).append(a["net"])
        elif not _reliable(a) or not _finite(a.get("error_v")):
            found.setdefault(("its coupling error is not reliable", "their coupling errors are not reliable"),
                             []).append(a["net"])
    return [f"{', '.join(nets)}: {one if len(nets) == 1 else many}" for (one, many), nets in found.items()]


def _sum(xs: Sequence[Any]) -> Optional[float]:
    return math.fsum(xs) if all(_finite(x) for x in xs) else None


def _left_out(aggressors: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    return [a for a in aggressors if a.get("state") not in (SIMULATED, QUIET)]


#: What a bound on one matched-end peak, max(NEXT, |FEXT|), can become at an open receiver: 2 (NEXT + |FEXT|)
#: with each at most that peak.
PEAK_TO_OPEN_END = 4.0


def open_end_v(a: Mapping[str, Any]) -> Optional[float]:
    """A net's noise at an open receiver: 2 (NEXT + |FEXT|) of its matched-end values; None if not known."""
    n, f = a.get("next_v"), a.get("fext_v")
    return 2.0 * (abs(n) + abs(f)) if _finite(n) and _finite(f) else None


def open_end_error_v(a: Mapping[str, Any]) -> Optional[float]:
    """The error of :func:`open_end_v`, from ``next_error_v`` and ``fext_error_v`` when given, else from
    ``error_v`` taken for each of the two. ``through_v`` (what can come through other lines) is in both errors
    but is one noise: it counts twice, not four times."""
    n, f = a.get("next_error_v", a.get("error_v")), a.get("fext_error_v", a.get("error_v"))
    if not (_finite(n) and _finite(f)):
        return None
    through = a.get("through_v")
    return max(0.0, 2.0 * (abs(n) + abs(f)) - (2.0 * through if _finite(through) else 0.0))


def _simulated_error_v(a: Mapping[str, Any]) -> Optional[float]:
    """The error of a simulated net at an open receiver: its coupled sections' (``coupling_next_error_v``,
    ``coupling_fext_error_v``; None: not known) and what it sends through lines that are not in the simulation
    (``through_v``; not given: the ranking's whole error); without its sections' errors, the ranking's."""
    ranked = open_end_error_v(a)
    if "coupling_next_error_v" not in a and "coupling_fext_error_v" not in a:
        return ranked
    n, f, through = a.get("coupling_next_error_v"), a.get("coupling_fext_error_v"), a.get("through_v")
    through = 2.0 * through if _finite(through) else ranked
    return 2.0 * (abs(n) + abs(f)) + through if _finite(n) and _finite(f) and through is not None else None


def whole_noise_v(a: Mapping[str, Any]) -> Optional[float]:
    """A net's whole estimate at an open receiver, its error included."""
    return _sum([open_end_v(a), open_end_error_v(a)])


#: Of the largest swing: what lines beside each other pass on along a stripline victim that no other part
#: holds. Twice the worst of the campaign (module docstring); a microstrip needs nothing.
STRIPLINE_CHAIN_SHARE = 0.01


def added_noise(aggressors: Sequence[Mapping[str, Any]], *, left_out_total_v: Optional[float],
                unseen_bound_v: Optional[float], ends_factor: Optional[float], stripline: Optional[bool],
                largest_swing_v: Optional[float], pads_vias_v: Optional[float]
                ) -> Dict[str, Optional[float]]:
    """What is added to a victim's simulated peak besides the errors of the run itself (V, by the names of
    :class:`NoiseParts`; module docstring). A part is None when something it needs is not known: then nothing
    passes.

    ``aggressors``: the ranked nets as the document has them (:func:`aggressor_doc`), a simulated one with
    ``hidden_by`` when a line between it and the victim is not in the simulation; ``left_out_total_v`` and
    ``unseen_bound_v``: the ranking's; ``ends_factor``: :func:`ends_factor`'s; ``stripline``: the victim runs
    beside another net on an inner layer; ``largest_swing_v``: of every net that may switch, those the ranking
    does not list included (a chain can start at one); ``pads_vias_v``: what no coupled section holds, as
    the ranking's estimate at an open receiver; None when it was not worked out (never 0 for that)."""
    simulated = [a for a in aggressors if a.get("state") == SIMULATED]
    others = _left_out(aggressors)

    def scaled(x: Optional[float]) -> Optional[float]:
        return x * ends_factor if _finite(x) and _finite(ends_factor) else None
    left = _sum([whole_noise_v(a) for a in others])
    listed = _sum([a.get(k) for a in others for k in ("peak_v", "error_v")])
    if left is not None and _finite(listed) and _finite(left_out_total_v):
        left += PEAK_TO_OPEN_END * max(0.0, left_out_total_v - listed)  # what the total has beyond the listed
    else:
        left = None
    away = [a.get("elsewhere_mm") for a in aggressors]
    elsewhere = (_sum([whole_noise_v(a) for a, mm in zip(aggressors, away) if mm > 0.0])
                 if all(_finite(mm) for mm in away) else None)
    chains: Optional[float] = 0.0 if stripline is False else None
    if stripline is True and _finite(largest_swing_v):
        chains = STRIPLINE_CHAIN_SHARE * largest_swing_v
    return {"coupling_error_v": scaled(_sum([_simulated_error_v(a) for a in simulated])),
            "hidden_v": scaled(_sum([whole_noise_v(a) for a in simulated if a.get("hidden_by")])),
            "left_out_v": scaled(left), "elsewhere_v": scaled(elsewhere), "chains_v": chains,
            "pads_vias_v": scaled(pads_vias_v),
            "unseen_v": scaled(PEAK_TO_OPEN_END * unseen_bound_v if _finite(unseen_bound_v) else None)}


#: A simulated peak under this is numerical dust: nothing is coupled (V, the author's choice).
DUST_V = 1e-6


def ends_factor(aggressors: Sequence[Mapping[str, Any]], runs: Sequence[Mapping[str, Any]],
                inside_v: Optional[float] = None) -> Optional[float]:
    """How far the simulation is above the simulated nets' own noise at an open receiver (:func:`open_end_v`):
    the largest peak at any end in any run over their sum, at least 1; None when it cannot be known (then
    nothing passes). ``inside_v``: that sum over the coupled sections only, which is what the simulation
    holds; None: over everything."""
    estimate = (inside_v if inside_v is not None
                else _sum([open_end_v(a) for a in aggressors if a.get("state") == SIMULATED]))
    peaks = [e.get(k) for r in runs for e in r["ends"] for k in ("peak_above_v", "peak_below_v")]
    if estimate is None or not peaks or _sum(peaks) is None:
        return None
    if max(peaks) <= max(estimate, DUST_V):
        return 1.0
    return max(peaks) / estimate if estimate > 0.0 else None


def held_at(end: Mapping[str, Any], run: Mapping[str, Any]) -> str:
    """The state an end is held in: the run's, but on N of a pair the opposite (its ``held``)."""
    return end.get("held") or run["victim_state"]


def towards_v(end: Mapping[str, Any], run: Mapping[str, Any]) -> Optional[float]:
    """The peak at an end towards its threshold."""
    return end.get("peak_above_v" if held_at(end, run) == LOW else "peak_below_v")


def _away_v(end: Mapping[str, Any], run: Mapping[str, Any]) -> Optional[float]:
    return end.get("peak_below_v" if held_at(end, run) == LOW else "peak_above_v")


def _noise_parts(group: Mapping[str, Any], factor: Optional[float], run: Mapping[str, Any],
                 end: Optional[Mapping[str, Any]]) -> NoiseParts:
    """A run's noise at ``end``. Lines held still in it (``runs_pair_still``) put no noise there: their
    coupling errors are no errors of its peak."""
    def parts(aggressors: Sequence[Mapping[str, Any]]) -> Dict[str, Optional[float]]:
        return added_noise(aggressors, left_out_total_v=group.get("left_out_total_v"),
                           unseen_bound_v=group.get("unseen_bound_v"), ends_factor=factor,
                           stripline=group.get("stripline"), largest_swing_v=group.get("largest_swing_v"),
                           pads_vias_v=group.get("pads_vias_v"))
    added = parts(group["aggressors"])
    still = {m["channel"] for m in run.get("moves") or () if m["direction"] in VICTIM_STATES}
    if still:
        moving = parts([a for a in group["aggressors"] if a.get("channel") not in still])
        added.update({k: moving[k] for k in ("coupling_error_v", "hidden_v")})
    pair = (group.get("victim") or {}).get("kind") == "pair"
    two = pair and (end is None or end.get("signal") == DIFFERENCE)

    def twice(x: Any, when: bool) -> Optional[float]:
        return (2.0 * x if when else x) if _finite(x) else None
    added["chains_v"] = twice(added["chains_v"], pair)     # something on each line
    return NoiseParts(simulated_v=None if end is None else towards_v(end, run),
                      merge_error_v=twice(run.get("merge_error_v"), two),
                      step_error_v=twice(run.get("step_error_v"), two), **added)


def judge_group(group: Mapping[str, Any], thresholds: Mapping[str, Mapping[str, Optional[Thresholds]]],
                limit_v: Optional[float] = None, *, super_quick: bool = False
                ) -> Tuple[List[NoiseVerdict], Optional[Dict[str, Any]], Optional[NoiseParts]]:
    """(entries, worst, its noise) of a group in the document's shape (``name``, ``victim``, ``aggressors``,
    ``runs``, ``left_out_total_v``, ``unseen_bound_v``, ``stripline``, ``largest_swing_v``,
    ``pads_vias_v``, ``inside_v``, ``doubts``), judged with ``thresholds`` (corner -> receiver -> its
    thresholds).
    ``worst``: the run and receiver with the largest simulated peak towards the threshold.
    With no run, or a receiver a run does not have, its entries are not judged."""
    runs = group["runs"]
    if not runs:
        none = [NoiseVerdict(group["name"], HELD_LEVEL, pin, "", "", "", None, None, None, "max", None,
                             NOT_JUDGED, NOTHING_SIMULATED) for pin in group["victim"]["receivers"]]
        return none, None, None
    judged = _run_judge(group, thresholds, limit_v, super_quick)
    entries: List[NoiseVerdict] = []
    of_run: List[int] = []
    worst, noise = None, None
    for i, run in enumerate(runs):
        for pin, parts, found in judged(run):
            entries += found
            of_run += [i] * len(found)
            if _finite(parts.simulated_v) and (worst is None or parts.simulated_v > worst["peak_v"]):
                worst, noise = {"run": i, "probe": pin, "peak_v": parts.simulated_v}, parts
    by_pair = _fails_by_pair(entries, of_run, runs, group.get("pairs_apart") or ())
    still = {i: r for r in group.get("runs_pair_still") or () for i in r["repeats"]}
    for k, pairs in by_pair.items():
        again = [] if of_run[k] not in still else [
            v for _, _, found in judged(still[of_run[k]]) for v in found
            if (v.probe, v.item) == (entries[k].probe, entries[k].item)]
        entries[k] = _without_pair(entries[k], pairs, again[0] if again else None)
    return entries, worst, noise


def _run_judge(group: Mapping[str, Any], thresholds: Mapping[str, Mapping[str, Optional[Thresholds]]],
               limit_v: Optional[float], super_quick: bool
               ) -> Callable[[Mapping[str, Any]], List[Tuple[str, NoiseParts, List[NoiseVerdict]]]]:
    """run -> (receiver, its noise, its entries) for each receiver of the group's victim."""
    factor = ends_factor(group["aggressors"], group["runs"], group.get("inside_v"))
    doubts = [*doubts_of(group["aggressors"]), *group.get("doubts", ())]
    left_out = [a["net"] for a in _left_out(group["aggressors"])]
    unreliable = [a["net"] for a in group["aggressors"]
                  if a.get("state") == SIMULATED and not _reliable(a)]

    def judged(run: Mapping[str, Any]) -> List[Tuple[str, NoiseParts, List[NoiseVerdict]]]:
        out = []
        ends = {e["probe"]: e for e in run["ends"]}
        for pin in group["victim"]["receivers"]:
            end = ends.get(pin)
            parts = _noise_parts(group, factor, run, end)
            found = judge_noise(
                parts, group=group["name"], probe=pin, corner=run["corner"],
                victim_state=run["victim_state"] if end is None else held_at(end, run),
                aggressor_edge=run["aggressor_edge"],
                level_v=None if end is None else end.get("level_v"),
                thresholds=thresholds.get(run["corner"], {}).get(pin), limit_v=limit_v, doubts=doubts,
                left_out=left_out, other_side_v=None if end is None else _away_v(end, run),
                ended=end is not None and end.get("ended") is True, super_quick=super_quick,
                unreliable=unreliable, pair=group["victim"].get("kind") == "pair")
            out.append((pin, parts, [replace(v, victim_state=run["victim_state"],
                                             signal=None if end is None else end.get("signal"))
                                     for v in found]))
        return out
    return judged


def _fails_by_pair(entries: Sequence[NoiseVerdict], of_run: Sequence[int], runs: Sequence[Mapping[str, Any]],
                   pairs: Sequence[Mapping[str, str]]) -> Dict[int, List[Mapping[str, str]]]:
    """The failing entries (by index; ``of_run``: each one's run) that no pair of the user's could cause, with
    the pairs whose two lines move the same way there: ``auto`` moved the lines of ``pairs`` (``name``, ``p``,
    ``n``) each for itself, and a pair's move in opposite directions. None when a run with every pair moving
    so fails too: the group fails anyway."""
    def together(run: Mapping[str, Any]) -> List[Mapping[str, str]]:
        way = {m["channel"]: m["direction"] for m in run["moves"]}
        return [x for x in pairs if way[x["p"]] == way[x["n"]]]
    failed = {k: together(runs[i]) for k, (v, i) in enumerate(zip(entries, of_run, strict=True))
              if pairs and v.verdict == FAIL}
    return failed if all(failed.values()) else {}


def runs_to_repeat(group: Mapping[str, Any], thresholds: Mapping[str, Mapping[str, Optional[Thresholds]]],
                   limit_v: Optional[float] = None) -> Dict[int, List[Mapping[str, str]]]:
    """The runs of ``group`` (:func:`judge_group`'s) whose fails are only those of :func:`_fails_by_pair`, by
    index, each with its pairs: solved again with these held still, they go into ``runs_pair_still``."""
    judged = _run_judge(group, thresholds, limit_v, False)
    found = [(i, v) for i, run in enumerate(group["runs"]) for _, _, rows in judged(run) for v in rows]
    of_run = [i for i, _ in found]
    by_pair = _fails_by_pair([v for _, v in found], of_run, group["runs"], group.get("pairs_apart") or ())
    return {of_run[k]: pairs for k, pairs in by_pair.items()}


def _without_pair(entry: NoiseVerdict, pairs: Sequence[Mapping[str, str]],
                  again: Optional[NoiseVerdict]) -> NoiseVerdict:
    """A fail of :func:`_fails_by_pair`: still one when it is there with the pairs' lines held still
    (``again``: the same entry of that run, None when nothing else moves), else not judged."""
    names = ", ".join(x["name"] for x in pairs)
    if again is not None and again.verdict == FAIL:
        return replace(entry, reason=f"{entry.reason}; it fails without the pair {names} too: "
                                     f"{again.value:.4g} V with both lines of {names} held still")
    alone = "" if again is None or again.value is None else (
        f" (held still, {again.value:.4g} V: not a sure fail)")
    return replace(entry, verdict=NOT_JUDGED, reason=(
        f"{entry.reason}; but both lines of the pair {names} move the same way in this run{alone}, and a "
        f"pair's move in opposite directions: list {names} in the group's aggressors to judge it as a pair"))


def overall(entries: Sequence[NoiseVerdict]) -> Tuple[str, List[NoiseVerdict], List[NoiseVerdict]]:
    """(verdict, failed, not judged) over entries: fail if one fails; else not judged if one is held back;
    else pass if one passed; else not judged."""
    failed = [v for v in entries if v.verdict == FAIL]
    held = [v for v in entries if v.verdict == NOT_JUDGED and not v.ranked_only]
    passed = any(v.verdict == PASS for v in entries)
    return (FAIL if failed else NOT_JUDGED if held or not passed else PASS), failed, held


def _strictest(thresholds: Mapping[str, Mapping[str, Optional[Thresholds]]]) -> Dict[str, Dict[str, float]]:
    """Per receiver, the lowest Vinl and the highest Vinh of the corners (the plot's lines)."""
    out: Dict[str, Dict[str, float]] = {}
    for by_pin in thresholds.values():
        for pin, th in by_pin.items():
            if th is not None:
                t = out.setdefault(pin, {"vinl_v": th.vinl_v, "vinh_v": th.vinh_v})
                t.update(vinl_v=min(t["vinl_v"], th.vinl_v), vinh_v=max(t["vinh_v"], th.vinh_v))
    return out


def _not_ended(receivers: Sequence[str], runs: Sequence[Mapping[str, Any]]) -> List[str]:
    """One line per end that is not judged and whose noise has not ended, with its runs."""
    late: Dict[str, List[str]] = {}
    for r in runs:
        for e in r["ends"]:
            if e["probe"] not in receivers and e.get("ended") is not True:
                late.setdefault(e["probe"], []).append(
                    f"{r['corner']}, held {r['victim_state']}, {r['aggressor_edge']}")
    return [f"the noise at {pin}, an end that is not judged, has not ended by the window's end in {len(x)} "
            f"of {len(runs)} run(s) ({'; '.join(x)}): its peaks are those of the window"
            for pin, x in late.items()]


def group_doc(*, name: str, victim: Mapping[str, Any], aggressors: Sequence[Mapping[str, Any]],
              max_aggressors: int, left_out_total_v: Optional[float], unseen_bound_v: Optional[float],
              runs: Sequence[Mapping[str, Any]] = (), sections: Sequence[Mapping[str, Any]] = (),
              thresholds: Optional[Mapping[str, Mapping[str, Optional[Thresholds]]]] = None,
              limit_v: Optional[float] = None, super_quick: bool = False, find_only: bool = False,
              waveform_csv: str = "", waveform_png: str = "", assumptions: Sequence[str] = (),
              warnings: Sequence[str] = (), doubts: Sequence[str] = (),
              added_lines: Sequence[Mapping[str, Any]] = (), stripline: Optional[bool] = None,
              largest_swing_v: Optional[float] = None, pads_vias_v: Optional[float] = None,
              inside_v: Optional[float] = None, pairs_apart: Sequence[Mapping[str, str]] = (),
              runs_pair_still: Sequence[Mapping[str, Any]] = ()) -> Dict[str, Any]:
    """One group of the document, judged. ``find_only``: only its neighbours were ranked. ``doubts``: what
    keeps the simulation itself from being complete; with one, nothing passes. ``added_lines``: the lines in
    the simulation because they run between the victim and an aggressor. ``stripline``,
    ``largest_swing_v`` and ``pads_vias_v``: as :func:`added_noise`'s (None: not known);
    ``inside_v``: as :func:`ends_factor`'s. ``pairs_apart``: the user's pairs whose two lines ``auto`` moved
    each for itself (:func:`_fails_by_pair`); ``runs_pair_still``: the runs made again with such pairs held
    still, each with the indexes of the runs it ``repeats``.
    ``hidden_aggressors`` is read from the ``hidden_by`` of the simulated nets."""
    thresholds = thresholds or {}
    g: Dict[str, Any] = {
        "name": name, "victim": dict(victim), "verdict": NOT_JUDGED, "verdict_note": FIND_ONLY_NOTE,
        "aggressors": [dict(a) for a in aggressors], "max_aggressors": max_aggressors,
        "left_out_total_v": left_out_total_v, "unseen_bound_v": unseen_bound_v,
        "stripline": stripline, "largest_swing_v": largest_swing_v, "pads_vias_v": pads_vias_v,
        "inside_v": inside_v, "doubts": list(dict.fromkeys(doubts)),
        "added_lines": [dict(a) for a in added_lines], "pairs_apart": [dict(x) for x in pairs_apart],
        "runs_pair_still": [dict(r) for r in runs_pair_still],
        "hidden_aggressors": [{"net": a["net"], "channel": a.get("channel"),
                               "hidden_by": list(a["hidden_by"]), "noise_v": whole_noise_v(a)}
                              for a in aggressors if a.get("state") == SIMULATED and a.get("hidden_by")],
        "runs": [dict(r) for r in runs], "worst": None, "noise": None, "ends_factor": None, "verdicts": [],
        "failed": [], "not_judged": [], "sections": [dict(s) for s in sections],
        "thresholds": _strictest(thresholds),
        "thresholds_by_corner": {c: {pin: {"vinl_v": th.vinl_v, "vinh_v": th.vinh_v}
                                     for pin, th in by_pin.items() if th is not None}
                                 for c, by_pin in thresholds.items()},
        "waveform_csv": waveform_csv, "waveform_png": waveform_png,
        "assumptions": list(dict.fromkeys(assumptions)), "warnings": list(dict.fromkeys(warnings))}
    if find_only:
        return g
    g["warnings"] += _not_ended(victim["receivers"], runs)
    entries, worst, noise = judge_group(g, thresholds, limit_v, super_quick=super_quick)
    verdict, failed, held = overall(entries)
    quiet = [a["net"] for a in aggressors if a.get("state") == QUIET]
    note = f"{RULE} Not counted, declared quiet by the user: {', '.join(quiet)}." if quiet else RULE
    g["not_tried"] = _not_tried(runs)
    note = f"{note} {g['not_tried']}".rstrip()
    g.update(verdict=verdict, verdict_note=note if runs else f"{NOTHING_SIMULATED.capitalize()}.",
             worst=worst, noise=None if noise is None else noise.to_dict(),
             ends_factor=ends_factor(g["aggressors"], g["runs"], inside_v),
             verdicts=[v.to_dict() for v in entries],
             failed=[v.to_dict() for v in failed], not_judged=[v.to_dict() for v in held])
    return g


def _not_tried(runs: Sequence[Mapping[str, Any]]) -> str:
    """What no run of the group tried, by its project's choice: "" when it tried all of it."""
    held = {r["victim_state"] for r in runs}
    out = [f"the victim held {s}" for s in ("low", "high") if s not in held]
    if any(r["aggressor_edge"] == "fixed" for r in runs):
        out.append("directions and delays of the aggressors other than those listed")
    return f"Not tried: {'; '.join(out)}." if runs and out else ""


REASONS = {SIMULATED: "", NO_CHANNEL: "not simulated: no confirmed channel",
           QUIET: "declared quiet by the user"}


def aggressor_doc(item: Any, max_aggressors: int, reason: str = "") -> Dict[str, Any]:
    """A ranked net (``engine.si.crosstalk.AggressorEstimate``, read by attribute) as the document gives it;
    ``reason``: why it is not simulated, when more is known than its state."""
    left = f"not simulated: beyond the {max_aggressors} strongest (max_aggressors)"
    return {"net": item.net, "channel": item.channel, "state": item.state,
            "reason": reason or REASONS.get(item.state, left), "swing_v": item.drive.swing_v,
            "rise_s": item.drive.rise_s, "drive_source": item.drive.source,
            "drive_assumed": item.drive.assumed, "next_v": item.next_v, "fext_v": item.fext_v,
            "peak_v": item.peak_v, "error_v": item.error_v, "error_reliable": item.error_reliable,
            "coupled_length_mm": item.coupled_length_mm, "sections": [s._asdict() for s in item.sections],
            **{k: getattr(item, k) for k in ("next_error_v", "fext_error_v", "through_v", "elsewhere_mm")
               if getattr(item, k, None) is not None}}


# ---------------------------------------------------------------------------- the document

def crosstalk_document(groups: Sequence[Mapping[str, Any]], blocked: Sequence[Mapping[str, Any]],
                       requested: Sequence[str], *, project: str = "", board: str = "",
                       find_only: bool = False, assumptions: Sequence[str] = (),
                       warnings: Sequence[str] = (), versions: Optional[Mapping[str, Any]] = None,
                       estimate: Optional[Mapping[str, Any]] = None, stats: Optional[Mapping[str, Any]] = None
                       ) -> Dict[str, Any]:
    """The ``si crosstalk`` document, before the service stamps the level, the mesher and the summary file:
    verdict error when a group was blocked, else fail > not judged > pass over the groups. A blocked group is
    in ``groups`` with its ``error``; one that is not judged (its IBIS file is not in the library) is no
    error, as in ``si solve``."""
    failed = [x for g in groups for x in g["failed"]]
    held = [x for g in groups for x in g["not_judged"]]
    lost = [blocked_doc(b) for b in blocked]
    held += [{"group": b["name"], "item": b["error"]["code"], "verdict": NOT_JUDGED,
              "reason": b["error"]["message"]} for b in lost if b["verdict"] == NOT_JUDGED]
    errors = [b["name"] for b in lost if b["verdict"] != NOT_JUDGED]
    verdicts = [g["verdict"] for g in groups] + [b["verdict"] for b in lost]
    verdict = next((v for v in (ERROR, FAIL, NOT_JUDGED) if v in verdicts), PASS if verdicts else NOT_JUDGED)
    note = FIND_ONLY_NOTE if find_only else RULE
    if errors:
        note = (f"Error: {len(errors)} group(s) not solved ({', '.join(errors)}): each one's entry gives its "
                f"code and hint. {note}")
    return {"kind": "si_crosstalk", "project": project, "board": board, "verdict": verdict,
            "verdict_note": note, "failed": failed, "not_judged": held, "find_only": find_only,
            "groups": _in_order([dict(g) for g in groups] + lost, requested, "name"),
            "assumptions": list(dict.fromkeys([*ASSUMPTIONS, *assumptions])),
            "warnings": list(dict.fromkeys(warnings)), "versions": dict(versions or {}),
            "estimate": dict(estimate or {"groups": []}), "stats": dict(stats or {}),
            "extraction_mode": {}, "super_quick": False, "disclaimer": None, "summary_file": ""}


# ---------------------------------------------------------------------------- text

def _mv(x: Optional[float]) -> str:
    return _num(x, ".4g", 1e3, "mV")


def _strongest(a: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    """The stretch of a neighbour that gives the most noise."""
    return max(a.get("sections") or [], key=lambda s: max(abs(s["next_v"]), abs(s["fext_v"])), default=None)


def _aggressor_line(a: Mapping[str, Any]) -> str:
    s = _strongest(a)
    where = (f"; most from {s['layer']} {_num(s['start_mm'])} to {_num(s['end_mm'])} mm, gap "
             f"{_num(s['gap_mm'])} mm") if s else ""
    trust = "" if _reliable(a) else ", error not reliable"
    drive = f"; drive {a['drive_source']}" if a["drive_assumed"] else ""
    return (f"    {a['net']}: {_mv(a['peak_v'])} +- {_mv(a['error_v'])}{trust} (near end {_mv(a['next_v'])}, "
            f"far end {_mv(a['fext_v'])}), {a['reason'] or 'simulated'}{where}{drive}")


def _verdict_line(v: Mapping[str, Any]) -> str:
    where = ", ".join(x for x in (v.get("corner"), v.get("victim_state") and f"victim {v['victim_state']}",
                                  v.get("aggressor_edge") and f"aggressors {v['aggressor_edge']}") if x)
    src = (v.get("source") or {}).get("text", "")
    what = f", {SIGNALS[v['signal']]}" if v.get("signal") else ""
    return (f"    {v['verdict'].upper():10s} {v['probe']} {v['item']}{what}{f' ({where})' if where else ''}: "
            f"{_num(v['value'])}, with everything added {_num(v['value_with_errors'])} (limit "
            f"{_num(v['limit'])}{', ' + src if src else ''})" + (f" — {v['reason']}" if v["reason"] else ""))


def crosstalk_text(doc: Mapping[str, Any]) -> List[str]:
    """The ``si crosstalk`` report as lines of text."""
    lines = disclaimer_lines(doc) + ["SI crosstalk: the noise the neighbours put on a held line, at its "
                                     "receivers."] + mode_lines(doc)
    for g in doc["groups"]:
        if "error" in g:
            label = "NOT JUDGED" if g["verdict"] == NOT_JUDGED else "BLOCKED"
            lines += [f"{label} {g['name']} ({g['error']['code']}): {g['error']['message']}",
                      f"  hint: {g['error']['hint']}"]
            continue
        lines.append(f"Group {g['name']}: {g['verdict'].upper()}; victim {g['victim']['name']}, "
                     f"{len(g['runs'])} run(s)")
        if g.get("not_tried"):
            lines.append(f"  {g['not_tried']}")
        lines.append("  neighbours, strongest first (estimated peaks):")
        lines += [_aggressor_line(a) for a in g["aggressors"]] or ["    none found"]
        lines.append(f"  not simulated: {_mv(g['left_out_total_v'])} in all; copper not looked at: at most "
                     f"{_mv(g['unseen_bound_v'])} (all at matched ends)")
        for a in g.get("added_lines", ()):
            lines.append(f"  added, it runs between the victim and {', '.join(a['beside'])}: {a['channel']} "
                         f"({'switches' if a['switches'] else 'held'})")
        for a in g.get("hidden_aggressors", ()):
            lines.append(f"  {a['net']} is behind {', '.join(a['hidden_by'])}, not in the simulation: its "
                         f"whole estimate counts as an error ({_mv(a['noise_v'])} at an open receiver)")
        if g["worst"]:
            n, run = g["noise"], g["runs"][g["worst"]["run"]]
            lines.append(f"  worst run: {run['label']}: {_mv(n['simulated_v'])} at {g['worst']['probe']}; "
                         f"with everything added {_mv(n['total_v'])} (coupling error "
                         f"{_mv(n['coupling_error_v'])}, joining {_mv(n.get('merge_error_v'))}, step error "
                         f"{_mv(n['step_error_v'])}, hidden {_mv(n.get('hidden_v'))}, not simulated "
                         f"{_mv(n['left_out_v'])}, from elsewhere {_mv(n.get('elsewhere_v'))}, line to line "
                         f"{_mv(n.get('chains_v'))}, pads and vias {_mv(n.get('pads_vias_v'))}, not "
                         f"looked at {_mv(n['unseen_v'])}; estimates taken at "
                         f"an open receiver, x {_num(g['ends_factor'], '.3g')})")
        for run in g["runs"]:
            lines += [f"    {run['label']}: {e['probe']} ({e['end']} end) held at {_num(e['level_v'])} V, "
                      f"noise +{_mv(e['peak_above_v'])} / -{_mv(e['peak_below_v'])}" for e in run["ends"]]
        lines += [_verdict_line(v) for v in g["verdicts"]]
        lines += [f"  note: {a}" for a in g["assumptions"]]
        if g["waveform_csv"]:
            lines.append(f"  files: {g['waveform_csv']}, {g['waveform_png']}")
    lines.append(f"Verdict: {doc['verdict']}. {doc['verdict_note']}")
    said = [f"warning: {g['name']}: {w}" for g in doc["groups"] for w in g.get("warnings", [])]
    return lines + list(dict.fromkeys(said + [f"warning: {w}" for w in doc["warnings"]]))


# ---------------------------------------------------------------------------- CSV and PNG

CROSSTALK_CSV_HEADER = ["group", "row", "corner", "victim_state", "aggressor_edge", "probe", "item", "value",
                        "value_with_errors", "limit", "limit_kind", "source", "verdict", "reason", "signal"]


def write_crosstalk_csv(doc: Mapping[str, Any], path) -> Path:
    """The verdict table (``--csv``), the unit in each item's name. ``row``: "verdict", an item judged or not;
    "peak", a peak at an end (reported, not judged); "neighbour", a ranked net (``probe`` the
    name, ``value`` the estimated peak, ``value_with_errors`` with its error, ``source`` its drive, ``reason``
    its state and why); "error", a blocked group. ``signal``: for a pair, what the row is of: p, n or
    difference."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerows(disclaimer_rows(dict(doc)))
        w.writerow(CROSSTALK_CSV_HEADER)

        def row(g: Mapping[str, Any], kind: str, **cells: Any) -> None:
            cells.update(group=g["name"], row=kind)
            w.writerow([_cell(cells.get(h)) for h in CROSSTALK_CSV_HEADER])
        for g in doc["groups"]:
            if "error" in g:
                row(g, "error", item=g["error"]["code"], verdict=g["verdict"], reason=g["error"]["message"])
                continue
            for v in g["verdicts"]:
                row(g, "verdict", **{**{k: v[k] for k in CROSSTALK_CSV_HEADER if k in v},
                                     "source": (v["source"] or {}).get("text", "")})
            for r in g["runs"]:
                at = {k: r[k] for k in ("corner", "victim_state", "aggressor_edge")}
                for e in r["ends"]:
                    for item in ("peak_above_v", "peak_below_v"):
                        row(g, "peak", **at, probe=e["probe"], item=item, value=e[item],
                            signal=e.get("signal"))
            for a in g["aggressors"]:
                both = _sum([a["peak_v"], a["error_v"]])
                row(g, "neighbour", probe=a["net"], item="estimated_peak_v", value=a["peak_v"],
                    value_with_errors=both, source=a["drive_source"],
                    reason=a["state"] + (f": {a['reason']}" if a["reason"] else ""))
    return path


def write_crosstalk_wave_csv(runs: Sequence[Mapping[str, Any]], waves: Sequence[SiCornerWaves], path,
                             disclaimer: Optional[str] = None) -> Path:
    """The victim's waveforms, one row per sample of each run: its corner, victim state and edge, the time,
    then each probe's ``<pin>_v``. ``waves``: one per run, in the runs' order."""
    path = Path(path)
    pins = list(waves[0].voltages_v) if waves else []
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerows(disclaimer_rows(disclaimer))
        w.writerow(["corner", "victim_state", "aggressor_edge", "time_s", *[f"{p}_v" for p in pins]])
        for run, c in zip(runs, waves, strict=True):
            cols = [c.voltages_v[p] for p in pins]
            for k, t in enumerate(c.times_s):
                w.writerow([run["corner"], run["victim_state"], run["aggressor_edge"], repr(float(t)),
                            *[repr(float(col[k])) for col in cols]])
    return path


def draw_crosstalk_waves(fig, runs: Sequence[Mapping[str, Any]], waves: Sequence[SiCornerWaves],
                         thresholds: Mapping[str, Mapping[str, float]], *, title: str = "") -> None:
    """The victim's waveforms into ``fig``: a row per probe, a column per state it is held in, one curve per
    run, with the threshold that judges that state dashed (none at the driver's end)."""
    pins = list(waves[0].voltages_v) if waves else []
    states = [s for s in VICTIM_STATES if any(r["victim_state"] == s for r in runs)]
    for i, pin in enumerate(pins):
        for j, state in enumerate(states):
            ax = fig.add_subplot(len(pins), len(states), i * len(states) + j + 1)
            for run, c in zip(runs, waves, strict=True):
                if run["victim_state"] == state:
                    ax.plot([t * 1e9 for t in c.times_s], c.voltages_v[pin], lw=1.0,
                            label=f"{run['corner']}, aggressors {run['aggressor_edge']}")
            key, name = ("vinl_v", "Vinl") if state == LOW else ("vinh_v", "Vinh")
            level = thresholds.get(pin, {}).get(key)
            if level is not None:
                ax.axhline(level, ls="--", lw=0.8, color="#d62728")
                ax.annotate(name, (1.0, level), xycoords=("axes fraction", "data"), fontsize=7,
                            color="#d62728", ha="right", va="top" if state == LOW else "bottom")
            ax.grid(True, lw=0.3)
            if j == 0:
                ax.set_ylabel(f"{pin} (V)")
            if i == 0:
                ax.set_title(f"{title}: held {state}" if title else f"held {state}", fontsize=9)
                ax.legend(fontsize=7)
            if i == len(pins) - 1:
                ax.set_xlabel("time (ns)")


@writes_figure
def write_crosstalk_png(runs: Sequence[Mapping[str, Any]], waves: Sequence[SiCornerWaves],
                        thresholds: Mapping[str, Mapping[str, float]], path, *, title: str = "",
                        dpi: int = 110) -> Path:
    """:func:`draw_crosstalk_waves` as a PNG (headless, light)."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    path = Path(path)
    n = max(1, len(waves[0].voltages_v) if waves else 0)
    fig = Figure(figsize=(10.0, 2.4 * n + 0.6), dpi=dpi)
    FigureCanvasAgg(fig)
    draw_crosstalk_waves(fig, runs, waves, thresholds, title=title)
    fig.tight_layout()
    fig.savefig(path)
    return path
