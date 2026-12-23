"""Verdicts on SI measurements under spec D8 and its refinement (Task 2.5): pure functions.

Rules (spec D8, owner 2026-12-01; the refinement by the author):

* Verdicts only against MANUFACTURER data and the USER's limits, and every judged item cites its
  source: the receiver model's IBIS Vinh/Vinl (file, model, keyword, column) or a JESD8 preset the
  user chose for a simplified model (name and citation), or the user's own thresholds, judge the
  levels reached, multiple threshold crossings and noise margins; the model's IBIS [Model Spec]
  S_overshoot_high/low (file, model, keyword, column) judge the pad's highest/lowest voltage; the
  user's ``limits`` judge overshoot/undershoot against v_high/v_low, ringback margin, settling time,
  delay and rise/fall time. ``value`` and ``limit`` carry no unit: the unit is in the item's name.
* Without a source there is no verdict: an item is ``not_judged`` and, when it has a value, ranked
  (:func:`ranked`). An item whose limit the user did not set (``Verdict.ranked_only``) is informational
  with or without a value: it never holds a verdict back (:func:`held`; Step E review W I4, coordinator
  ruling: a monotonic edge with no ringback limit is no reason for "not judged"). An item that needs
  thresholds the receiver does not have stays held (Step D: threshold-less is exit 3). D8 refinement:
  an IBIS model without Vinh/Vinl gives no thresholds; the IBIS specification's default 0.8/2.0 V is
  not manufacturer data and is never used (only the user's thresholds or a JESD8 preset then judge the
  levels).
* [Model Spec] D_overshoot (dynamic overshoot; coordinator's ruling, 2026-12-03): a peak beyond
  D_overshoot_high/low fails, whatever its duration. A peak between S_overshoot and D_overshoot is
  judged by the IBIS 4.2 time rule: from the first crossing beyond S_overshoot in the edge's window
  the pad may stay beyond it for D_overshoot_time; after that it must be back within S_overshoot
  (the window opening once, at the first crossing, is read from the keyword's figure, where the later
  re-crossings beyond S_overshoot_low after the window are marked "Fails - Exceeds Bounds"; the prose
  only says "a time window"; opening it afresh in each edge's window is the author's choice). Without
  D_overshoot_time ("required for dynamic overshoot testing"), with the model's D_overshoot_area/ampl
  (rules of IBIS versions after 4.2, not checked), or without S_overshoot on that side ("necessary for
  testing beyond the static limit"), such a peak is ``not_judged`` with the reason.
* "attention" is a severity, never a verdict: verdicts are only ``pass``, ``fail``, ``not_judged``
  (as in ``results.py``, ``impedance.py``, ``coupled_noise.py``). :func:`combine` follows
  ``coupled_noise._combine``: fail if one fails; else not_judged if an item with a limit was not
  judged; else pass if one passed; else not_judged.
* Arrival (ruling C1, Step C review): an edge that has not reached the probe inside its window
  (``EdgeMeasurement.arrived`` False: its end value is not more than the settling band beyond both its
  start value and the level the edge leaves, in the edge's direction; ``engine/si/measure.py``) is
  never pass or fail: every item of that probe and edge
  is ``not_judged`` with that reason and the hint "lengthen the simulation window", its limit and
  source kept, so the combined verdict is not judged. The window then holds the old level or another
  edge, and any verdict on it would be attributed to the wrong edge.
* Certainty: a fail already seen in the window stays a fail; a pass that needs the edge to have
  settled (threshold crossings, noise margin, ringback, settling time, the last threshold crossing)
  is ``not_judged`` when it has not settled. "Levels reached" passes once VIH (VIL) is reached in the
  window. Not reached, it fails only when the edge has settled and even v_final + band stays below VIH
  (falling: v_final - band above VIL; band the settling band, the default 5 % or the user's): the
  settled level is known only to within the band, so the default band alone never makes a fail
  (coordinator's ruling, Step C fix wave). Otherwise it is ``not_judged`` with the hint. The same band
  rule holds for the other items that fail on the settled level: a negative noise margin fails only
  beyond the band, and a receiver with no last threshold crossing fails delay_max_s only when it settled
  where v_final +/- band cannot reach its threshold, or when it is still short of it at the window's
  end more than delay_max_s after the driver's 50 % crossing (a lower bound).

IBIS source of these rules: IBIS Version 4.2 (ibis.org/ver4.2/ver4_2.txt), keyword [Model Spec],
"Usage Rules", read verbatim in the public text file on 2026-12-03: the [Model Spec] Vinh/Vinl
"typ column values are still required and would be expected to override the Vinh and Vinl
subparameter values specified elsewhere"; "If minimum and/or maximum values are not available, the
reserved word "NA" must be used indicating the typical value by default"; the four hysteresis
subparameters "must all be defined before independent input thresholds for rising and falling edges
of the hysteresis threshold rules become effective. Otherwise the standard threshold subparameters
remain in effect"; "The static overshoot subparameters provide the DC voltage values for which the
model is no longer guaranteed to function correctly" (the keyword's example: S_overshoot_high 5.5 V
typ, S_overshoot_low -0.5 V, beside Vinh 3.5 V "70% of Vcc", so absolute pad voltages of a 5 V part);
"The dynamic overshoot values provide a time window during which the overshoot may exceed the static
overshoot limits but be below the dynamic overshoot limits.  D_overshoot_time is required for
dynamic overshoot testing.  In addition, if D_overshoot_high is specified, then S_overshoot_high is
necessary for testing beyond the static limit". The parser follows IBIS 8.0; the 8.0 text of these
rules was not re-read (a carry).

This module sits above ``engine`` and imports nothing from it at run time (measurements and IBIS
models are read by attribute), so ``signal_integrity.py`` uses it without loading KiPI.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Sequence, Tuple

if TYPE_CHECKING:                                   # type hints only: no engine import at run time
    from coppernicus.engine.si.ibis.model import Model
    from coppernicus.engine.si.measure import DelayMeasurement, EdgeMeasurement

PASS, FAIL, NOT_JUDGED = "pass", "fail", "not_judged"
RISING = "rising"                                   # = measure.RISING
CORNERS = ("typ", "min", "max")
HYSTERESIS_KEYS = ("vinh+", "vinh-", "vinl+", "vinl-")
LATER_DYNAMIC_KEYS = {"high": ("D_overshoot_area_h", "D_overshoot_ampl_h"),   # after IBIS 4.2, not checked
                      "low": ("D_overshoot_area_l", "D_overshoot_ampl_l")}
LIMIT_KEYS = ("overshoot_v", "undershoot_v", "ringback_margin_v", "settling_band_v", "settling_time_s",
              "delay_max_s", "delay_min_s", "rise_time_max_s", "fall_time_max_s")
# The line-impedance limits a channel's ``limits`` may also carry (judged by ``si extract``, not here):
# accepted and checked by :func:`check_limits` with the project's bounds, never used by the waveform rules.
Z0_LIMIT_KEYS = ("z0_min_ohm", "z0_max_ohm")
# Limits that are a band, a time span or an impedance, so cannot be 0 (the project's bounds, one rule).
LIMITS_ABOVE_ZERO = ("settling_band_v", "settling_time_s", "rise_time_max_s", "fall_time_max_s",
                     *Z0_LIMIT_KEYS)
SOURCE_KINDS = ("ibis", "preset", "user")

NO_THRESHOLDS_REASON = ("no input thresholds (IBIS Vinh/Vinl, a JESD8 preset or the user's vinl_v/vinh_v): "
                        "not judged; the IBIS default 0.8/2.0 V is not manufacturer data and is not used "
                        "(D8 refinement)")
NOT_SETTLED_REASON = "not settled by the window's end: a pass here needs the edge settled"
LENGTHEN_HINT = "lengthen the simulation window"
NOT_ARRIVED_REASON = ("the edge has not arrived at the probe in its window (its end value is not more than "
                      "the settling band beyond both its start value and the level the edge leaves): "
                      "nothing on this edge is judged; "
                      f"{LENGTHEN_HINT} (the last edge), or give the edges more time apart (an earlier "
                      "one: each probe's window ends at the next edge's arrival there)")

ASSUMPTIONS: Tuple[str, ...] = (
    "verdicts only against manufacturer data (the model's IBIS Vinh/Vinl and [Model Spec] "
    "S_overshoot_high/low, D_overshoot_high/low and D_overshoot_time), a JESD8 preset the user chose, or the "
    "user's thresholds and limits; every judged item cites its source (D8)",
    "without input thresholds (IBIS Vinh/Vinl, a JESD8 preset or the user's) levels, crossings, noise "
    "margins and ringback are not judged; the IBIS default 0.8/2.0 V is not manufacturer data (D8 "
    "refinement)",
    "[Model Spec] Vinh/Vinl override the [Model] ones; a [Model Spec] min or max column that is NA takes the "
    "typ value; all four hysteresis thresholds (Vinh+/-, Vinl+/-) replace Vinh/Vinl and are not supported in "
    "0.6, so such a model gives no thresholds (IBIS 4.2 [Model Spec] usage rules, read 2026-12-03; IBIS 8.0 "
    "not re-read)",
    "S_overshoot_high/low are absolute pad voltages, judged against each window's sampled highest/lowest "
    "value (IBIS 4.2 [Model Spec]: the DC voltages beyond which the model is no longer guaranteed to "
    "function)",
    "[Model Spec] D_overshoot: a peak beyond D_overshoot_high/low fails whatever its duration; between "
    "S_overshoot and D_overshoot the IBIS 4.2 time rule: from the first crossing beyond S_overshoot in the "
    "edge's window the pad may stay beyond it for D_overshoot_time, after which it must be back within it "
    "(opening the window once, at the first crossing, is read from the IBIS 4.2 figure; opening it afresh in "
    "each edge's window is the author's choice); without D_overshoot_time, with D_overshoot_area/ampl (later "
    "IBIS versions, not checked) or without S_overshoot on that side such a peak is not judged; a time that "
    "starts before the window or runs past its end is a lower bound (a fail when already too long, otherwise "
    "not judged)",
    "the receiver's entered thresholds (a preset or the user's) replace the model's IBIS Vinh/Vinl, with a "
    "note naming the IBIS values replaced",
    "delay, settling time, ringback, rise/fall time and overshoot/undershoot beyond v_high/v_low are judged "
    "only against the user's limits; without one they are ranked and not judged (D8)",
    "an edge that has not arrived at the probe in its window (its end value not more than the settling band "
    "beyond both its start value and the level the edge leaves) is never pass or fail: every item on it is "
    "not judged, its limit kept (ruling C1)",
    "a pass that needs the edge settled (threshold crossings, noise margin, ringback, settling time, the "
    "last threshold crossing) is not judged when it has not settled; a fail already seen in the window stays "
    "a fail; levels reached pass once VIH (VIL) is reached; not reached, they fail only when the edge has "
    "settled and even v_final + band stays below VIH (v_final - band above VIL), else they are not judged "
    "(lengthen the simulation window); the same band rule for a negative noise margin and for a missing last "
    "threshold crossing, which also fails when the receiver is still short of its threshold at the window's "
    "end more than delay_max_s after the driver's 50 % crossing (a lower bound)",
    "the default settling band (5 % of the stated swing) is for the measurement only: settling time is "
    "judged only against the user's limits.settling_time_s (D8), never against a default; the band still "
    "decides whether an edge counts as settled, which the settled-dependent items above use",
    "ringback is judged from the first peak that follows the first VIH crossing (VIL, falling), and an edge "
    "counts as settled when it stays in the band at least as long as it took to enter it (measurement "
    "assumptions)",
    "value and limit carry no unit: the unit is in the item's name (overshoot_v, settling_time_s; "
    "vih_crossings is a count)",
    "delay limits: delay_max_s judges the 50 % delay and the last threshold crossing, delay_min_s the 50 % "
    "delay and the first threshold crossing",
)


# ---------------------------------------------------------------------------- sources, thresholds

@dataclass(frozen=True)
class Source:
    """Where a limit or threshold comes from. ``kind``: ``"ibis"`` (``file`` basename, ``model``,
    ``keyword`` as "[Model Spec] Vinh" or "[Model] Vinh", ``corner`` the column used, "" for a
    [Model] scalar), ``"preset"`` (``name``, ``citation``) or ``"user"`` (``key``, e.g.
    "limits.overshoot_v" or "thresholds.vinh_v")."""

    kind: str
    file: str = ""
    model: str = ""
    keyword: str = ""
    corner: str = ""
    name: str = ""
    citation: str = ""
    key: str = ""

    def __post_init__(self):
        if self.kind not in SOURCE_KINDS:
            raise ValueError(f"source kind must be one of {', '.join(SOURCE_KINDS)}, not {self.kind!r}")

    def text(self) -> str:
        if self.kind == "ibis":
            return (f"IBIS {self.file}, model {self.model}, {self.keyword}"
                    + (f" ({self.corner} column)" if self.corner else ""))
        if self.kind == "preset":
            return f"preset {self.name}" + (f" ({self.citation})" if self.citation else "")
        return f"user {self.key}"

    def to_dict(self) -> Dict[str, str]:
        return {**{k: v for k, v in asdict(self).items() if v}, "text": self.text()}


@dataclass(frozen=True)
class Thresholds:
    """A receiver's input thresholds (V) and the source of each."""

    vinl_v: float
    vinh_v: float
    vinl_source: Source
    vinh_source: Source

    def __post_init__(self):
        for name in ("vinl_v", "vinh_v"):
            x = getattr(self, name)
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
                raise ValueError(f"{name} must be a finite number, got {x!r}")
        if not self.vinl_v < self.vinh_v:
            raise ValueError(f"Vinl ({self.vinl_v:g} V) must be below Vinh ({self.vinh_v:g} V)")


@dataclass(frozen=True)
class OvershootLimits:
    """A model's [Model Spec] overshoot limits at one corner: S_overshoot (static) and D_overshoot
    (dynamic) high/low as absolute pad voltages (V), D_overshoot_time (s), and the later-version
    dynamic keys present on each side (``later_high``/``later_low``: D_overshoot_area/ampl, rules of
    IBIS versions after 4.2, not checked)."""

    high_v: Optional[float] = None
    high_source: Optional[Source] = None
    low_v: Optional[float] = None
    low_source: Optional[Source] = None
    dynamic_high_v: Optional[float] = None
    dynamic_high_source: Optional[Source] = None
    dynamic_low_v: Optional[float] = None
    dynamic_low_source: Optional[Source] = None
    dynamic_time_s: Optional[float] = None
    dynamic_time_source: Optional[Source] = None
    later_high: Tuple[str, ...] = ()
    later_low: Tuple[str, ...] = ()
    notes: Tuple[str, ...] = ()


def _check_corner(corner: str) -> None:
    if corner not in CORNERS:
        raise ValueError(f"an IBIS corner is one of {', '.join(CORNERS)}, not {corner!r}")


def _spec(model: "Model", name: str):
    """The [Model Spec] entry ``name`` (keys as in the file, matched without case): (key, Corners)."""
    for key, value in (getattr(model, "model_spec", None) or {}).items():
        if key.lower() == name.lower():
            return key, value
    return None


def _spec_value(model: "Model", file: str, name: str, corner: str,
                notes: List[str]) -> Tuple[Optional[float], Optional[Source]]:
    """[Model Spec] ``name`` at ``corner`` and its source; a NA min/max column takes typ (noted)."""
    hit = _spec(model, name)
    if hit is None:
        return None, None
    key, c = hit
    value, column = getattr(c, corner), corner
    if value is None and corner != "typ":
        value, column = c.typ, "typ"
        if value is not None:
            notes.append(f"IBIS {file}, model {model.name}: [Model Spec] {key} is NA in the {corner} column: "
                         "its typ value is used (IBIS 4.2: NA means the typical value)")
    if value is None:
        return None, None
    return float(value), Source("ibis", file=file, model=model.name, keyword=f"[Model Spec] {key}",
                                corner=column)


def ibis_thresholds(model: "Model", *, file: str,
                    corner: str) -> Tuple[Optional[Thresholds], Tuple[str, ...]]:
    """(thresholds, notes) of an IBIS model at ``corner`` ("typ", "min", "max"): [Model Spec]
    Vinl/Vinh at that column (NA -> typ, noted) where present, else the [Model] Vinl/Vinh. ``None``
    when either is absent (the IBIS default 0.8/2.0 V is not used, D8 refinement) or when all four
    hysteresis thresholds Vinh+/Vinh-/Vinl+/Vinl- are given (they replace Vinl/Vinh; not supported in
    0.6). ``file``: the IBIS file's name as cited (basename)."""
    _check_corner(corner)
    notes: List[str] = []
    found: Dict[str, Tuple[float, Source]] = {}
    for sub in ("Vinl", "Vinh"):
        value, source = _spec_value(model, file, sub, corner, notes)
        scalar = getattr(model, f"{sub.lower()}_v", None)
        if value is not None:
            if scalar is not None:
                notes.append(f"IBIS {file}, model {model.name}: [Model Spec] {sub} overrides the [Model] "
                             f"{sub} {scalar:g} V (IBIS 4.2 [Model Spec] usage rules)")
            found[sub] = (value, source)
        elif scalar is not None:
            found[sub] = (float(scalar),
                          Source("ibis", file=file, model=model.name, keyword=f"[Model] {sub}"))
    hysteresis = [k for k in (getattr(model, "model_spec", None) or {}) if k.lower() in HYSTERESIS_KEYS]
    if len(hysteresis) == len(HYSTERESIS_KEYS):
        notes.append(f"IBIS {file}, model {model.name}: the four hysteresis thresholds "
                     f"{', '.join(hysteresis)} replace Vinl/Vinh (IBIS 4.2 [Model Spec]); hysteresis is not "
                     "supported in 0.6, so the model gives no thresholds (not judged)")
        return None, tuple(notes)
    if hysteresis:
        notes.append(f"IBIS {file}, model {model.name}: {', '.join(hysteresis)} without all four hysteresis "
                     "thresholds: Vinl/Vinh stay in effect (IBIS 4.2 [Model Spec])")
    missing = [sub for sub in ("Vinl", "Vinh") if sub not in found]
    if missing:
        notes.append(f"IBIS {file}, model {model.name}: no {' and no '.join(missing)} ([Model] or "
                     "[Model Spec]): the model gives no thresholds; the IBIS default 0.8/2.0 V is not "
                     "manufacturer data and is not used (D8 refinement)")
        return None, tuple(notes)
    (vl, sl), (vh, sh) = found["Vinl"], found["Vinh"]
    return Thresholds(vinl_v=vl, vinh_v=vh, vinl_source=sl, vinh_source=sh), tuple(notes)


def ibis_overshoot_limits(model: "Model", *, file: str, corner: str) -> Optional[OvershootLimits]:
    """The model's [Model Spec] S_overshoot_high/low, D_overshoot_high/low and D_overshoot_time at
    ``corner`` (NA -> typ, noted), with the later-version D_overshoot_area/ampl keys it gives; ``None``
    when the model has no S_overshoot or D_overshoot."""
    _check_corner(corner)
    notes: List[str] = []
    got = {name: _spec_value(model, file, name, corner, notes)
           for name in ("S_overshoot_high", "S_overshoot_low", "D_overshoot_high", "D_overshoot_low",
                        "D_overshoot_time")}
    if all(got[k][0] is None for k in ("S_overshoot_high", "S_overshoot_low", "D_overshoot_high",
                                        "D_overshoot_low")):
        return None
    later = {side: tuple(hit[0] for hit in (_spec(model, k) for k in keys) if hit is not None)
             for side, keys in LATER_DYNAMIC_KEYS.items()}
    for side, keys in later.items():
        if keys:
            notes.append(f"IBIS {file}, model {model.name}: {', '.join(keys)} are dynamic-overshoot "
                         f"rules of an IBIS version after 4.2 (not checked): a {side}-side peak between "
                         "S_overshoot and D_overshoot is not judged")
    return OvershootLimits(high_v=got["S_overshoot_high"][0], high_source=got["S_overshoot_high"][1],
                           low_v=got["S_overshoot_low"][0], low_source=got["S_overshoot_low"][1],
                           dynamic_high_v=got["D_overshoot_high"][0],
                           dynamic_high_source=got["D_overshoot_high"][1],
                           dynamic_low_v=got["D_overshoot_low"][0],
                           dynamic_low_source=got["D_overshoot_low"][1],
                           dynamic_time_s=got["D_overshoot_time"][0],
                           dynamic_time_source=got["D_overshoot_time"][1],
                           later_high=later["high"], later_low=later["low"], notes=tuple(notes))


def overshoot_levels(limits: Optional[OvershootLimits]) -> Dict[str, float]:
    """The S_overshoot levels to measure crossings of (``measure_edge(..., limit_levels_v=...)``), for
    the dynamic-overshoot time rule: {"S_overshoot_high": V, "S_overshoot_low": V}, those given."""
    if limits is None:
        return {}
    return {name: v for name, v in (("S_overshoot_high", limits.high_v), ("S_overshoot_low", limits.low_v))
            if v is not None}


def preset_thresholds(name: str, *, vinl_v: float, vinh_v: float, citation: str) -> Thresholds:
    """Thresholds of a JESD8 preset the user chose (values and citation from the preset table,
    ``ibis/simple.py``; this module keeps no table of its own)."""
    if not (name and citation):
        raise ValueError("a preset needs its name and its citation (D8: every verdict cites its source)")
    src = Source("preset", name=name, citation=citation)
    return Thresholds(vinl_v=vinl_v, vinh_v=vinh_v, vinl_source=src, vinh_source=src)


def user_thresholds(*, vinl_v: float, vinh_v: float) -> Thresholds:
    """Thresholds the user entered (a receiver's ``thresholds: {vinl_v, vinh_v}``)."""
    return Thresholds(vinl_v=vinl_v, vinh_v=vinh_v, vinl_source=Source("user", key="thresholds.vinl_v"),
                      vinh_source=Source("user", key="thresholds.vinh_v"))


def resolve_thresholds(*, entered: Optional[Thresholds] = None,
                       ibis: Optional[Thresholds] = None) -> Tuple[Optional[Thresholds], Tuple[str, ...]]:
    """The thresholds that judge a receiver, and a note: the entered ones (a preset or the user's)
    replace the model's IBIS Vinl/Vinh (declared, the IBIS values named); else the IBIS ones; else
    ``None`` (not judged)."""
    if entered is None:
        return ibis, ()
    if ibis is None:
        return entered, ()
    return entered, (f"the receiver's entered thresholds ({entered.vinh_source.text()}: Vinl "
                     f"{entered.vinl_v:g} V, Vinh {entered.vinh_v:g} V) replace the IBIS Vinl "
                     f"{ibis.vinl_v:g} V / Vinh {ibis.vinh_v:g} V ({ibis.vinh_source.text()})",)


def check_limits(limits: Optional[Mapping[str, Any]]) -> Dict[str, float]:
    """The user's channel ``limits`` checked with the project's bounds (one rule per key): known keys
    only (:data:`LIMIT_KEYS`, and :data:`Z0_LIMIT_KEYS`, which the waveform rules do not use), finite
    numbers >= 0, those of :data:`LIMITS_ABOVE_ZERO` > 0, delay_min_s <= delay_max_s, z0_min_ohm <
    z0_max_ohm."""
    if limits is None:
        return {}
    if not isinstance(limits, Mapping):
        raise ValueError("limits must be a mapping of limit names to numbers")
    out: Dict[str, float] = {}
    for key, value in limits.items():
        if key not in LIMIT_KEYS + Z0_LIMIT_KEYS:
            raise ValueError(f"unknown limit {key!r}: one of {', '.join(LIMIT_KEYS + Z0_LIMIT_KEYS)}")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"limits.{key} must be a finite number, got {value!r}")
        above = key in LIMITS_ABOVE_ZERO
        if value < 0 or (above and value == 0):
            raise ValueError(f"limits.{key} must be {'> 0' if above else '>= 0'}, got {value!r}")
        out[key] = float(value)
    if "delay_min_s" in out and "delay_max_s" in out and out["delay_min_s"] > out["delay_max_s"]:
        raise ValueError("limits.delay_min_s must not exceed limits.delay_max_s")
    if "z0_min_ohm" in out and "z0_max_ohm" in out and out["z0_min_ohm"] >= out["z0_max_ohm"]:
        raise ValueError("limits.z0_max_ohm must be above limits.z0_min_ohm")
    return out


# ---------------------------------------------------------------------------- verdict entries

@dataclass(frozen=True)
class Verdict:
    """One judged (or not judged) item of one probe and edge. The item's name carries the unit of
    ``value`` and ``limit`` ("overshoot_v", "settling_time_s"; "vih_crossings" is a count).
    ``limit_kind``: "max" (value must be <= limit) or "min" (>= limit). ``limit`` and ``source`` are
    ``None`` when nothing judges the item (ranked). ``ranked_only``: the user set no limit for the item
    (built by ``_Edge.ranked``): informational, with or without a value, never held (:func:`held`); not
    in :meth:`to_dict` (the reason says "no limit set")."""

    item: str
    probe: str
    edge: str
    edge_index: int
    value: Optional[float]
    limit: Optional[float]
    limit_kind: str
    source: Optional[Source]
    verdict: str
    reason: str = ""
    ranked_only: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {"item": self.item, "probe": self.probe, "edge": self.edge, "edge_index": self.edge_index,
                "value": self.value, "limit": self.limit, "limit_kind": self.limit_kind,
                "source": None if self.source is None else self.source.to_dict(), "verdict": self.verdict,
                "reason": self.reason}


def _ok(value: float, limit: float, kind: str) -> bool:
    return value <= limit if kind == "max" else value >= limit


def _beyond(value: float, limit: float, kind: str, unit: str) -> str:
    return f"{value:.4g} {unit} is {'above' if kind == 'max' else 'below'} its limit {limit:.4g} {unit}"


class _Edge:
    """Builds one probe and edge's entries."""

    def __init__(self, probe: str, edge: str, edge_index: int, settled: bool):
        self.base = {"probe": probe, "edge": edge, "edge_index": edge_index}
        self.settled = settled
        self.out: List[Verdict] = []

    def add(self, item, value, limit, kind, source, verdict, reason="", ranked_only=False):
        self.out.append(Verdict(item=item, value=value, limit=limit, limit_kind=kind, source=source,
                                verdict=verdict, reason=reason, ranked_only=ranked_only, **self.base))

    def ranked(self, item, value, kind, key, extra=""):
        self.add(item, value, None, kind, None, NOT_JUDGED,
                 f"no limit set (limits.{key}): ranked, not judged" + (f"; {extra}" if extra else ""),
                 ranked_only=True)

    def judge(self, item, value, limit, kind, source, unit, *, needs_settled, missing=""):
        """pass / fail against a limit; ``None`` value: not judged (``missing`` says why); a pass
        that needs the edge settled is not judged when it has not."""
        if value is None:
            self.add(item, None, limit, kind, source, NOT_JUDGED, missing)
        elif not _ok(value, limit, kind):
            self.add(item, value, limit, kind, source, FAIL, _beyond(value, limit, kind, unit))
        elif needs_settled and not self.settled:
            self.add(item, value, limit, kind, source, NOT_JUDGED, NOT_SETTLED_REASON)
        else:
            self.add(item, value, limit, kind, source, PASS)


def _user(key: str) -> Source:
    return Source("user", key=f"limits.{key}")


def _cannot_reach(v_final: float, band: float, threshold: float, rising: bool) -> bool:
    """The band rule (module docstring): even v_final + band stays below the threshold (falling: v_final -
    band above it)."""
    return v_final + band < threshold if rising else v_final - band > threshold


def _band_words(band: float, band_from: str) -> str:
    return f"the settling band +-{band:.4g} V ({band_from})"


def _not_arrived(entries: List[Verdict]) -> List[Verdict]:
    """Ruling C1: every entry of an edge that has not arrived at the probe is not judged, its limit kept."""
    return [replace(v, verdict=NOT_JUDGED, reason=NOT_ARRIVED_REASON) for v in entries]


def judge_edge(m: "EdgeMeasurement", *, probe: str, edge_index: int, thresholds: Optional[Thresholds],
               overshoot_limits: Optional[OvershootLimits] = None,
               limits: Optional[Mapping[str, Any]] = None) -> List[Verdict]:
    """Every verdict entry of one probe over one edge (rules: module docstring). ``m`` must have been
    measured with the same thresholds (``vinl_v``/``vinh_v``) and, when ``limits`` has
    settling_band_v, with that band; a mismatch is an error. When the model gives S_overshoot,
    D_overshoot and D_overshoot_time on a side (the time rule), ``m`` must also have been measured with
    ``limit_levels_v=overshoot_levels(overshoot_limits)``; otherwise this raises."""
    lim = check_limits(limits)
    if thresholds is not None and (m.vinl_v != thresholds.vinl_v or m.vinh_v != thresholds.vinh_v):
        raise ValueError(f"the edge was measured with VIL/VIH {m.vinl_v}/{m.vinh_v}, not the thresholds "
                         f"judged ({thresholds.vinl_v:g}/{thresholds.vinh_v:g} V)")
    if "settling_band_v" in lim and m.settle_band_v != lim["settling_band_v"]:
        raise ValueError(f"the edge was measured with a settling band of {m.settle_band_v:g} V, not "
                         f"limits.settling_band_v {lim['settling_band_v']:g} V")
    rising = m.edge.direction == RISING
    e = _Edge(probe, m.edge.direction, edge_index, m.settled)

    # thresholds: levels reached, multiple crossings, noise margin (D8)
    reached = m.v_max_v if rising else m.v_min_v
    level_kind = "min" if rising else "max"
    if thresholds is None:
        e.add("levels_reached_v", reached, None, level_kind, None, NOT_JUDGED, NO_THRESHOLDS_REASON)
        e.add("vil_crossings", None, None, "max", None, NOT_JUDGED, NO_THRESHOLDS_REASON)
        e.add("vih_crossings", None, None, "max", None, NOT_JUDGED, NO_THRESHOLDS_REASON)
        e.add("noise_margin_v", None, None, "min", None, NOT_JUDGED, NO_THRESHOLDS_REASON)
    else:
        name, th, src = ("VIH", thresholds.vinh_v, thresholds.vinh_source) if rising else \
            ("VIL", thresholds.vinl_v, thresholds.vinl_source)
        extreme = f"{'highest' if rising else 'lowest'} {reached:.4g} V"
        band = _band_words(m.settle_band_v, m.settle_band_from)
        if _ok(reached, th, level_kind):
            e.add("levels_reached_v", reached, th, level_kind, src, PASS)
        elif m.settled and _cannot_reach(m.v_final_v, m.settle_band_v, th, rising):
            e.add("levels_reached_v", reached, th, level_kind, src, FAIL,
                  f"{name} {th:g} V not reached: the edge settled at {m.v_final_v:.4g} V, "
                  f"{'below' if rising else 'above'} it by more than {band}, by the window's end ({extreme})")
        elif m.settled:
            e.add("levels_reached_v", reached, th, level_kind, src, NOT_JUDGED,
                  f"{name} {th:g} V not reached in the window ({extreme}); the edge settled at "
                  f"{m.v_final_v:.4g} V, within {band} of it, so its level may still reach it: "
                  f"{LENGTHEN_HINT} or narrow limits.settling_band_v")
        else:
            e.add("levels_reached_v", reached, th, level_kind, src, NOT_JUDGED,
                  f"{name} {th:g} V not reached in the window ({extreme}) and the edge has not settled "
                  f"by its end: {LENGTHEN_HINT}")
        for level, item, source in (("VIL", "vil_crossings", thresholds.vinl_source),
                                    ("VIH", "vih_crossings", thresholds.vinh_source)):
            n = len(m.crossings.get(level, ()))
            if n > 1:
                e.add(item, n, 1, "max", source, FAIL,
                      f"{level} crossed {n} times in the window (no hysteresis): the receiver may see "
                      "several edges")
            elif not m.settled:
                e.add(item, n, 1, "max", source, NOT_JUDGED, NOT_SETTLED_REASON)
            else:
                e.add(item, n, 1, "max", source, PASS)
        nm = m.noise_margin_high_v if rising else m.noise_margin_low_v
        if nm is not None and nm < 0.0 and nm + m.settle_band_v >= 0.0:
            e.add("noise_margin_v", nm, 0.0, "min", src, NOT_JUDGED,
                  f"{nm:.4g} V, below 0 but within {band} of the settled level, which is known only to "
                  f"within it: {LENGTHEN_HINT} or narrow limits.settling_band_v")
        else:
            e.judge("noise_margin_v", nm, 0.0, "min", src, "V", needs_settled=True,
                    missing=NOT_SETTLED_REASON if not m.settled else "no settled level")

    # the model's [Model Spec] overshoot limits (absolute pad voltages)
    if overshoot_limits is not None:
        _judge_overshoot(e, m, overshoot_limits)

    # the user's limits
    for item, value in (("overshoot_v", m.overshoot_v), ("undershoot_v", m.undershoot_v)):
        if item in lim:
            e.judge(item, value, lim[item], "max", _user(item), "V", needs_settled=False)
        else:
            e.ranked(item, value, "max", item)

    rb = lim.get("ringback_margin_v")
    if thresholds is None:
        e.add("ringback_margin_v", None, rb, "min", None if rb is None else _user("ringback_margin_v"),
              NOT_JUDGED,
              NO_THRESHOLDS_REASON + ("" if rb is None else "; the ringback is measured against VIH/VIL"))
    elif rb is None:
        e.ranked("ringback_margin_v", m.ringback_margin_v, "min", "ringback_margin_v",
                 "" if m.ringback_state == "found" else _ringback_words(m))
    elif m.ringback_state == "found":
        e.judge("ringback_margin_v", m.ringback_margin_v, rb, "min", _user("ringback_margin_v"), "V",
                needs_settled=True)
    elif m.ringback_state == "monotonic" and m.settled:
        e.add("ringback_margin_v", None, rb, "min", _user("ringback_margin_v"), PASS, _ringback_words(m))
    else:
        e.add("ringback_margin_v", None, rb, "min", _user("ringback_margin_v"), NOT_JUDGED,
              NOT_SETTLED_REASON if m.ringback_state == "monotonic" else _ringback_words(m))

    band = f"band +-{m.settle_band_v:.4g} V ({m.settle_band_from})"
    if "settling_time_s" in lim:
        e.judge("settling_time_s", m.settling_time_s, lim["settling_time_s"], "max", _user("settling_time_s"),
                "s", needs_settled=True, missing=f"{NOT_SETTLED_REASON}; {band}")
    else:
        e.ranked("settling_time_s", m.settling_time_s, "max", "settling_time_s",
                 band + ("" if m.settled else "; not settled"))

    item, value, key = (("rise_time_s", m.rise_time_s, "rise_time_max_s") if rising
                        else ("fall_time_s", m.fall_time_s, "fall_time_max_s"))
    why = "; ".join(n for n in m.notes if "rise time" in n or "fall time" in n) or "not measured"
    if key in lim:
        e.judge(item, value, lim[key], "max", _user(key), "s", needs_settled=False, missing=why)
    else:
        e.ranked(item, value, "max", key, f"{m.levels_name}" + ("" if value is not None else f"; {why}"))
    return e.out if getattr(m, "arrived", True) else _not_arrived(e.out)


def _judge_overshoot(e: _Edge, m: "EdgeMeasurement", ol: OvershootLimits) -> None:
    """S_overshoot / D_overshoot entries of one edge, both sides (rules: module docstring)."""
    t_v, t_src = ol.dynamic_time_s, ol.dynamic_time_source
    for side, item, value, s_v, s_src, d_v, d_src, later, kind in (
            ("high", "v_max_v", m.v_max_v, ol.high_v, ol.high_source, ol.dynamic_high_v,
             ol.dynamic_high_source, ol.later_high, "max"),
            ("low", "v_min_v", m.v_min_v, ol.low_v, ol.low_source, ol.dynamic_low_v, ol.dynamic_low_source,
             ol.later_low, "min")):
        s_name, d_name = f"S_overshoot_{side}", f"D_overshoot_{side}"
        time_rule = s_v is not None and d_v is not None and t_v is not None and not later
        if time_rule and m.level_v.get(s_name) != s_v:
            raise ValueError(f"the edge was measured without the {s_name} level {s_v:g} V that the "
                             "D_overshoot_time rule needs: measure with limit_levels_v=overshoot_levels(...)")
        if s_v is None and d_v is None:
            continue
        if d_v is not None and not _ok(value, d_v, kind):
            e.add(item, value, d_v, kind, d_src, FAIL,
                  f"{_beyond(value, d_v, kind, 'V')} ({d_name}): a peak beyond the dynamic overshoot limit "
                  "fails whatever its duration")
            continue
        if s_v is None:
            e.add(item, value, d_v, kind, d_src, NOT_JUDGED,
                  f"within {d_name} {d_v:g} V, but the model gives no {s_name}, which IBIS 4.2 makes "
                  "necessary for testing beyond the static limit: not judged")
            continue
        if _ok(value, s_v, kind):
            e.add(item, value, s_v, kind, s_src, PASS)
            continue
        beyond_s = f"{_beyond(value, s_v, kind, 'V')} ({s_name})"
        if d_v is None:
            e.add(item, value, s_v, kind, s_src, FAIL, beyond_s)
        elif later:
            e.add(item, value, s_v, kind, s_src, NOT_JUDGED,
                  f"{beyond_s}, within {d_name} {d_v:g} V; the model's {', '.join(later)} are "
                  "dynamic-overshoot rules of an IBIS version after 4.2, not checked: not judged")
        elif t_v is None:
            e.add(item, value, s_v, kind, s_src, NOT_JUDGED,
                  f"{beyond_s}, within {d_name} {d_v:g} V; the model gives no D_overshoot_time, which IBIS "
                  "4.2 requires for dynamic overshoot testing: not judged")
        else:
            e.add(item, value, d_v, kind, d_src, PASS,
                  f"beyond {s_name} {s_v:g} V and within {d_name} {d_v:g} V: the time beyond {s_name} is "
                  f"judged against D_overshoot_time (overshoot_{side}_time_s)")
            _judge_time_beyond(e, m, side, s_name, s_v, kind, t_v, t_src)


def _judge_time_beyond(e: _Edge, m: "EdgeMeasurement", side: str, s_name: str, s_v: float, kind: str,
                       t_v: float, t_src: Optional[Source]) -> None:
    """IBIS 4.2 D_overshoot_time: from the first crossing beyond S_overshoot in the window to the last
    return within it (or the window's end), against D_overshoot_time."""
    item = f"overshoot_{side}_time_s"
    into, back = (RISING, "falling") if kind == "max" else ("falling", RISING)

    def beyond(x: float) -> bool:
        return x > s_v if kind == "max" else x < s_v

    cs = m.crossings.get(s_name, ())
    began_before, still_beyond = beyond(m.v_initial_v), beyond(m.v_final_v)
    firsts = [c.time_s for c in cs if c.direction == into]
    first = m.edge.t_start_s if began_before else (firsts[0] if firsts else None)
    backs = [c.time_s for c in cs if c.direction == back and first is not None and c.time_s >= first]
    last = m.t_final_s if still_beyond else (backs[-1] if backs else None)
    if first is None or last is None:
        e.add(item, None, t_v, "max", t_src, NOT_JUDGED,
              f"no crossing of {s_name} {s_v:g} V found in the window to time the excursion from")
        return
    span = last - first
    bound = [w for w, on in (
        ("the pad was already beyond it at the window's start (it began before this edge's window)",
         began_before),
        (f"it is still beyond it at the window's end: {LENGTHEN_HINT}", still_beyond)) if on]
    what = f"beyond {s_name} {s_v:g} V for {span:.4g} s from its first crossing"
    if span > t_v:
        e.add(item, span, t_v, "max", t_src, FAIL,
              f"{what}{' (at least)' if bound else ''}, longer than D_overshoot_time {t_v:.4g} s"
              + (f"; {'; '.join(bound)}" if bound else ""))
    elif bound:
        e.add(item, span, t_v, "max", t_src, NOT_JUDGED, f"{what} (at least); " + "; ".join(bound))
    else:
        e.add(item, span, t_v, "max", t_src, PASS)


def _ringback_words(m: "EdgeMeasurement") -> str:
    if m.ringback_state == "monotonic":
        return "no ringback: monotonic after the first threshold crossing"
    return "; ".join(n for n in m.notes if "ringback" in n) or "no ringback measured"


def judge_delay(d: "DelayMeasurement", *, probe: str, edge_index: int,
                receiver_settled: Optional[bool] = None, thresholds: Optional[Thresholds] = None,
                limits: Optional[Mapping[str, Any]] = None,
                receiver: Optional["EdgeMeasurement"] = None) -> List[Verdict]:
    """The delay entries of one receiver over one edge: the 50 % pad-to-pad delay against
    delay_max_s and delay_min_s; the delay to the receiver threshold, its last crossing against
    delay_max_s (a pass needs the receiver settled) and its first crossing against delay_min_s. Without
    a limit: ranked, not judged; without thresholds the threshold delay is not judged (D8 refinement),
    the user's delay limits kept (they hold back a pass). ``d`` must have been measured with
    ``thresholds``.

    ``receiver``: the receiver's EdgeMeasurement over the same window (give it): an edge that has not
    arrived at the receiver is then never pass or fail (ruling C1), and a missing last threshold
    crossing fails delay_max_s only when certain (module docstring: settled where v_final +/- band cannot
    reach the threshold, or still short of it at the window's end more than delay_max_s after the
    driver's 50 % crossing). ``receiver_settled`` alone (its ``settled``) cannot tell those apart, so
    then a missing last crossing is not judged. One of the two is needed; given both, they must agree."""
    lim = check_limits(limits)
    rising = d.edge.direction == RISING
    if receiver is not None:
        rx_window = getattr(d, "to_edge", None) or d.edge      # the receiver's own window when shifted
        if receiver.edge != rx_window:
            raise ValueError(f"the receiver was measured over {receiver.edge}, not the delay's receiver "
                             f"window {rx_window}")
        if receiver_settled is not None and bool(receiver_settled) != receiver.settled:
            raise ValueError("receiver_settled disagrees with the receiver's measurement")
        receiver_settled = receiver.settled
    elif receiver_settled is None:
        raise ValueError("give receiver (the receiver's EdgeMeasurement) or receiver_settled")
    if thresholds is not None:
        want = thresholds.vinh_v if rising else thresholds.vinl_v
        if d.threshold_v != want:
            raise ValueError(f"the delay was measured to the threshold {d.threshold_v}, not the one judged "
                             f"({want:g} V)")
    e = _Edge(probe, d.edge.direction, edge_index, bool(receiver_settled))
    why = "; ".join(d.notes) or "not measured"
    keyed = [(k, kind) for k, kind in (("delay_max_s", "max"), ("delay_min_s", "min")) if k in lim]
    for key, kind in keyed:
        e.judge("delay_50_s", d.delay_50_s, lim[key], kind, _user(key), "s", needs_settled=False, missing=why)
    if not keyed:
        e.ranked("delay_50_s", d.delay_50_s, "max", "delay_max_s", "" if d.delay_50_s is not None else why)

    if thresholds is None:
        for key, kind in keyed:                     # one rule with ringback_margin_v: the limit is kept
            e.add("delay_threshold_s", None, lim[key], kind, _user(key), NOT_JUDGED,
                  NO_THRESHOLDS_REASON + "; the threshold delay is measured to VIH/VIL")
        if not keyed:
            e.add("delay_threshold_s", None, None, "max", None, NOT_JUDGED, NO_THRESHOLDS_REASON)
    else:
        for key, kind in keyed:
            if kind == "min":
                e.judge("delay_threshold_s", d.delay_threshold_first_s, lim[key], kind, _user(key), "s",
                        needs_settled=False, missing=why)
            elif d.delay_threshold_last_s is not None:
                e.judge("delay_threshold_s", d.delay_threshold_last_s, lim[key], kind, _user(key), "s",
                        needs_settled=True, missing=why)
            else:
                _missing_last_crossing(e, d, lim[key], receiver, why)
        if not keyed:
            e.ranked("delay_threshold_s", d.delay_threshold_last_s, "max", "delay_max_s",
                     "to the last threshold crossing"
                     + ("" if d.delay_threshold_last_s is not None else f"; {why}"))
    return e.out if receiver is None or getattr(receiver, "arrived", True) else _not_arrived(e.out)


def _missing_last_crossing(e: _Edge, d: "DelayMeasurement", limit: float,
                           receiver: Optional["EdgeMeasurement"], why: str) -> None:
    """No last threshold crossing in the window (the receiver never crossed, or ended back beyond its
    threshold) against delay_max_s: a fail only when certain (module docstring), else not judged."""
    item, src, name, th = "delay_threshold_s", _user("delay_max_s"), d.threshold_name, d.threshold_v
    rising = d.edge.direction == RISING
    if receiver is None or d.t_from_50_s is None:
        need = ("the receiver's measurement (receiver=) is needed to fail it" if receiver is None
                else "the driver does not cross 50 % in the window")
        e.add(item, None, limit, "max", src, NOT_JUDGED,
              f"no last {name} crossing in the window ({why}); {need}")
        return
    v_end, band = receiver.v_final_v, receiver.settle_band_v
    short = v_end < th if rising else v_end > th          # on the wrong side of the threshold at the end
    lower = receiver.t_final_s - d.t_from_50_s
    words = _band_words(band, receiver.settle_band_from)
    if receiver.settled and _cannot_reach(v_end, band, th, rising):
        e.add(item, None, limit, "max", src, FAIL,
              f"the receiver settled at {v_end:.4g} V, {'below' if rising else 'above'} {name} {th:g} V by "
              f"more than {words}: it never crosses it")
    elif short and lower > limit:
        e.add(item, lower, limit, "max", src, FAIL,
              f"the receiver is still {'below' if rising else 'above'} {name} {th:g} V at the window's end, "
              f"{lower:.4g} s after the driver's 50 % crossing: its last crossing comes later, so the delay "
              f"is at least that, above its limit {limit:.4g} s")
    elif not short:
        e.add(item, None, limit, "max", src, NOT_JUDGED,
              f"the receiver is beyond {name} {th:g} V for the whole window: no crossing to time ({why})")
    elif receiver.settled:
        e.add(item, None, limit, "max", src, NOT_JUDGED,
              f"the receiver settled at {v_end:.4g} V, within {words} of {name} {th:g} V, so it may still "
              f"cross it: {LENGTHEN_HINT} or narrow limits.settling_band_v")
    else:
        e.add(item, None, limit, "max", src, NOT_JUDGED,
              f"{NOT_SETTLED_REASON}; no last {name} crossing yet, {lower:.4g} s after the driver's 50 % "
              f"crossing ({why}): {LENGTHEN_HINT}")


# ---------------------------------------------------------------------------- combining, ranking

def _entry_text(v: Verdict) -> str:
    what = v.reason or (f"{v.value:.4g} against {v.limit:.4g}" if v.value is not None and v.limit is not None
                        else "")
    src = f" [{v.source.text()}]" if v.source is not None else ""
    return f"{v.item} at {v.probe} ({v.edge} edge {v.edge_index}){src}: {what}"


def combine(verdicts: Sequence[Verdict]) -> Tuple[str, str]:
    """(verdict, note) over entries, as ``coupled_noise._combine``: ``fail`` if one fails; else
    ``not_judged`` if an entry with a limit was not judged; else ``pass`` if one passed; else
    ``not_judged`` (nothing judged: the measurements are ranked)."""
    failed = [v for v in verdicts if v.verdict == FAIL]
    held = [v for v in verdicts if v.verdict == NOT_JUDGED and v.limit is not None]
    if failed:
        return FAIL, "Fail: " + "; ".join(_entry_text(v) for v in failed)
    if held:
        return NOT_JUDGED, "Not judged: " + "; ".join(_entry_text(v) for v in held)
    if any(v.verdict == PASS for v in verdicts):
        return PASS, "Pass: every item with a limit or threshold is within it"
    return NOT_JUDGED, "No limits or thresholds set: nothing is judged; the measurements are ranked"


def without_passes(verdicts: Sequence[Verdict], why: str) -> List[Verdict]:
    """``verdicts`` where ``why`` leaves no pass: a pass is not judged; a fail stays a fail and gives ``why``
    too."""
    return [replace(v, verdict=NOT_JUDGED, reason=why) if v.verdict == PASS else
            replace(v, reason=f"{v.reason}; {why}" if v.reason else why) if v.verdict == FAIL else v
            for v in verdicts]


def held(verdicts: Sequence[Verdict]) -> List[Verdict]:
    """The entries not judged that hold a verdict back ("not judged" lists), in order: every
    ``not_judged`` entry but the informational ones, i.e. the merely ranked (no limit, a value:
    :func:`ranked`) and those whose limit the user did not set (``ranked_only``, with or without a value;
    Step E review W I4). Held: a limit or threshold set that could not judge (not settled, not arrived,
    not measured), and an item that needs thresholds the receiver does not have (D8 refinement)."""
    merely = {id(v) for v in ranked(verdicts)}
    return [v for v in verdicts if v.verdict == NOT_JUDGED and not v.ranked_only and id(v) not in merely]


def ranked(verdicts: Sequence[Verdict]) -> List[Verdict]:
    """The entries nothing judges (no limit) that have a value, one group per item and limit kind (in
    first-seen order: ``levels_reached_v`` is a "min" item on rising edges and a "max" item on falling
    ones, kept apart), worst first: largest first for a "max" item (delay, settling, overshoot),
    smallest first for a "min" item (margins)."""
    items: Dict[Tuple[str, str], List[Verdict]] = {}
    for v in verdicts:
        if v.verdict == NOT_JUDGED and v.limit is None and v.value is not None:
            items.setdefault((v.item, v.limit_kind), []).append(v)
    out: List[Verdict] = []
    for group in items.values():
        out += sorted(group, key=lambda v: -v.value if v.limit_kind == "max" else v.value)
    return out
