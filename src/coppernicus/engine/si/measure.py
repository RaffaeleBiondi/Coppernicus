"""Measurements on simulated SI waveforms, per probe and per edge (spec D8, A1 ``measure.py``).

Input: a probe's samples ``v(t)`` (V at s, strictly increasing times, the transient's recorded grid)
and an :class:`Edge`, the window from the edge's start to the next edge's start (or the run's end),
with its direction. The caller anchors the windows: at the stimulus' edge times, or at the edge's
arrival at that probe (:func:`edge_windows` with ``delay_s``, the delay to the probe; the SI solve
does so, Step D review S I3, so a probe's window k never holds an earlier edge's response).
Windows are half-open, [start, end): a sample or a crossing exactly on the
boundary between two windows belongs to the later one; the run's last sample stays in the window
that ends there. Nothing here knows the circuit: the levels it measures against are stated by the
caller (``v_low_v``/``v_high_v``: the driver's rails or DC levels; the receiver's VIL/VIH when known).
No Qt, no service, NumPy only; plain frozen dataclasses out.

Method (each choice is in :data:`ASSUMPTIONS`, returned with every result):

* Threshold crossings: wherever ``v - level`` changes sign between two samples (a sample exactly at
  the level counts as at-or-above it), the time by linear interpolation. Every crossing is listed,
  with its direction; there is no hysteresis, so ringing about a level gives several crossings,
  flagged in :attr:`EdgeMeasurement.multiple_crossings`. Interpolation error: the remainder of linear
  interpolation is at most (h^2/8) max|v''| over the sample interval, so the crossing time is off by
  at most that divided by the slope |v'| (to first order; any numerical-analysis text, e.g. the
  interpolation-error theorem in Burden & Faires, *Numerical Analysis*, ch. 3; not re-read, no
  equation number claimed).
* Levels reached (``v_max_v``, ``v_min_v``): the sampled extremes of the window. The nearest sample
  lies within h/2 of the true peak, where v' = 0, so v(t*) - v(t* +- d) = v''(xi) d^2 / 2 <= max|v''|
  h^2/8 (Taylor's theorem): sampled peaks are never refined, never extrapolated.
* Arrival: the edge has arrived at the probe when the window's end value lies, in the edge's
  direction, more than the settling band b beyond both its start value and the stated level the edge
  leaves (rising: v_final - v_initial > b and v_final - v_low > b; falling: mirrored, from v_high).
  Otherwise ("not arrived": the edge reaches the probe after the window's end, the window holds only
  the old level or an earlier edge, or the probe does not follow the edge) the edge is not settled,
  with a note, and no verdict is made on it (ruling C1; ``coppernicus.si_verdicts``). The net move is
  used, not the largest excursion, so a bump that returns (coupled noise, an earlier edge's ringing)
  is no arrival, and an earlier overshoot decaying back to the old level is none either (the second
  test). A probe that settles part-way (a resistive divider) has arrived; a 50 %-crossing test would
  call it not arrived. An arrived edge that ends its window back within b of where it started counts
  as "not arrived" too (conservative: nothing on it is judged).
* Settled level: the window's last sample L, ACCEPTED only when the waveform stays within the
  settling band b around L (|v - L| <= b) for at least as long as it took to enter it:
  t_end - t_settle >= t_settle - t_start. Derived bound (author): for an exponential approach of
  time constant tau and swing S, band entry is at t_s = tau ln(S/b); with t_end >= 2 t_s the last
  value is within S e^(-2 t_s/tau) = b^2/S of the asymptote (5 % band: 5 % of the band). An
  exponentially decaying ringing envelope obeys the same bound; a slower (e.g. algebraic) tail is not
  covered (declared). Otherwise the edge is "not settled": no settled level, no settling time, no
  overshoot beyond the settled level, no reached level and no noise margin (never extrapolated).
* Settling band: the user's ``settling_band_v`` (a half-width), else 5 % of the stated swing
  (:data:`DEFAULT_BAND_FRACTION`; the author's choice, declared in the result: a common settling-time
  convention, five times the transient's 1 %-of-swing accuracy target of spec A3). Settling time is
  measured from the window's start (the edge's start) to the last entry into the band.
* Rise / fall time: from the first crossing of the start level to the first crossing of the end level,
  both in the edge's direction; default levels 10 % and 90 % of the stated swing, or two stated
  absolute levels; the levels are named in the result. ``t_50_s`` is the first crossing of 50 % of the
  stated swing in the edge's direction. Percentages lie strictly between 0 and 100: a waveform
  sitting exactly at the 0 % or 100 % level counts as at or above it and never crosses it.
* Ringback (rising edge): the lowest value after the first peak that follows the first VIH crossing,
  up to the settling time (the window's end when not settled), and its margin ringback - VIH; mirrored
  on a falling edge (the highest value after the first trough that follows the first VIL crossing,
  margin VIL - ringback). A waveform with no peak there is "monotonic" (no ringback).
* Noise margins from the settled level: V_high_reached - VIH (rising), VIL - V_low_reached (falling).
* Overshoot / undershoot: volts above the stated ``v_high_v`` / below ``v_low_v`` (the window's
  extremes), and beyond the settled level (rising: v_max - L; falling: L - v_min).
* Delay (plan Q5, ruling (a)): pad to pad, from the driver pad's first crossing of 50 % of its stated
  swing to the receiver pad's first crossing of 50 % of its stated swing, and to the receiver's first
  and last crossing of its threshold (VIH rising, VIL falling) in the edge's direction. No IBIS
  flight-time compensation (Vref/Rref/Cref/Vmeas test load): declared.

A quiet line (:func:`measure_quiet`) and a differential pair (:func:`measure_pair`) have their own
choices, in :data:`QUIET_ASSUMPTIONS` and :data:`PAIR_ASSUMPTIONS`.

Units: s, V. Verdicts are not made here (``coppernicus.si_verdicts``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Mapping, Optional, Sequence, Tuple

import numpy as np

RISING, FALLING = "rising", "falling"
DIRECTIONS = (RISING, FALLING)
DEFAULT_LEVELS_PCT = (10.0, 90.0)
DEFAULT_BAND_FRACTION = 0.05              # of the stated swing (author's choice, declared)
DEFAULT_BAND_FROM = "default: 5 % of the stated swing"
USER_BAND_FROM = "settling_band_v (user)"
RINGBACK_FOUND, RINGBACK_MONOTONIC, RINGBACK_NOT_MEASURED = "found", "monotonic", "not_measured"

WINDOW_ASSUMPTION = ("windows are half-open [start, end): a sample or crossing on the boundary of two "
                     "windows belongs to the later one; the run's last sample stays in the last window")

ASSUMPTIONS: Tuple[str, ...] = (
    "threshold crossings by linear interpolation between samples (time error <= (h^2/8) max|v''| / |v'|); "
    "every crossing listed, no hysteresis; a sample exactly at a level counts as at or above it",
    "levels reached (v_max_v, v_min_v) are sampled values, at most max|v''| h^2/8 from the true peak (the "
    "nearest sample lies within h/2 of it); never refined or extrapolated",
    WINDOW_ASSUMPTION,
    "arrival: the edge has arrived at the probe when the window's end value lies more than the settling "
    "band beyond both its start value and the stated level the edge leaves, in the edge's direction; "
    "otherwise it is not settled and nothing on it is judged (a bump that returns, or an earlier overshoot "
    "decaying to the old level, is no arrival)",
    "settled level: the window's last sample, accepted only when the waveform stays inside the settling band "
    "around it at least as long as it took to enter it (an exponential approach is then within band^2/swing "
    "of its asymptote); otherwise 'not settled' and nothing that needs a settled level is given (never "
    "extrapolated)",
    "settling band: a half-width (|v - settled| <= band); settling time from the edge's start to the last "
    "entry into the band",
    "rise/fall time and the 50 % time: first crossings, in the edge's direction, of the stated levels "
    "(default 10 % and 90 % of the stated swing v_low_v to v_high_v)",
    "ringback: rising edge, the lowest value after the first peak that follows the first VIH crossing, up to "
    "the settling time (the window's end when not settled), margin ringback - VIH; mirrored on a falling "
    "edge (margin VIL - the highest value after the first trough)",
    "noise margins from the settled level: V_high_reached - VIH (rising edge), VIL - V_low_reached (falling)",
    "overshoot / undershoot: volts above the stated v_high_v / below the stated v_low_v, and beyond the "
    "settled level",
    "delay (Q5 a): pad to pad, from the driver pad's first crossing of 50 % of its stated swing to the "
    "receiver's first crossing of 50 % of its stated swing, and to the receiver's first and last crossing of "
    "its threshold (VIH rising, VIL falling) in the edge's direction; no IBIS flight-time compensation "
    "(Vref/Rref/Cref/Vmeas)",
)
DEFAULT_BAND_ASSUMPTION = ("settling band: 5 % of the stated swing (no settling_band_v given; the author's "
                           "choice, declared: a common settling-time convention, five times the transient's "
                           "1 %-of-swing accuracy target)")


@dataclass(frozen=True)
class Crossing:
    """One crossing of a level: its time (s, linear interpolation) and direction (``"rising"``: from
    below the level to at-or-above it; ``"falling"``: the reverse)."""

    time_s: float
    direction: str


@dataclass(frozen=True)
class Edge:
    """One edge's window: its direction and the times it runs between (s): the edge's start (the
    stimulus' edge time, plus the delay to the probe when the window is anchored at the edge's arrival
    there) to the next edge's start (likewise) or the end of the run."""

    direction: str
    t_start_s: float
    t_end_s: float

    def __post_init__(self):
        if self.direction not in DIRECTIONS:
            raise ValueError(f"edge direction must be {RISING!r} or {FALLING!r}, not {self.direction!r}")
        a, b = self.t_start_s, self.t_end_s
        if not (math.isfinite(a) and math.isfinite(b) and b > a):
            raise ValueError(f"an edge window needs finite times t_end_s > t_start_s, got "
                             f"{self.t_start_s!r}..{self.t_end_s!r}")


@dataclass(frozen=True)
class EdgeMeasurement:
    """Everything measured on one probe over one edge's window (units in the names; ``None`` where
    a quantity does not exist or cannot be measured, the reason in ``notes``)."""

    edge: Edge
    v_low_v: float                     # the stated levels of the swing
    v_high_v: float
    swing_v: float
    v_initial_v: float                 # at the window's start
    t_final_s: float                   # the window's end (the run's last sample if it ends first)
    v_final_v: float                   # at t_final_s
    v_max_v: float                     # levels reached in the window (sampled)
    t_max_s: float
    v_min_v: float
    t_min_s: float
    overshoot_v: float                 # v_max_v - v_high_v (negative: stays below v_high)
    undershoot_v: float                # v_low_v - v_min_v
    settle_band_v: float               # half-width
    settle_band_from: str              # USER_BAND_FROM or DEFAULT_BAND_FROM
    settled: bool
    settled_level_v: Optional[float]
    settling_time_s: Optional[float]   # from the window's start
    overshoot_settled_v: Optional[float]     # rising: v_max - settled
    undershoot_settled_v: Optional[float]    # falling: settled - v_min
    level_low_v: float                 # the transition levels and their name
    level_high_v: float
    levels_name: str
    rise_time_s: Optional[float]       # rising edges only
    fall_time_s: Optional[float]       # falling edges only
    t_50_s: Optional[float]            # first crossing of 50 % of the stated swing, edge direction
    level_v: Mapping[str, float]       # each named level's voltage (limit levels included)
    crossings: Mapping[str, Tuple[Crossing, ...]]   # every crossing of each named level
    multiple_crossings: Tuple[str, ...]              # levels crossed more than once (limit levels not)
    vinl_v: Optional[float]
    vinh_v: Optional[float]
    ringback_state: str                # "found", "monotonic", "not_measured"
    ringback_v: Optional[float]
    t_ringback_s: Optional[float]
    ringback_margin_v: Optional[float]
    v_high_reached_v: Optional[float]  # rising: the settled level
    v_low_reached_v: Optional[float]   # falling: the settled level
    noise_margin_high_v: Optional[float]     # v_high_reached - VIH
    noise_margin_low_v: Optional[float]      # VIL - v_low_reached
    notes: Tuple[str, ...]
    assumptions: Tuple[str, ...]
    arrived: bool = True               # False: the edge has not reached the probe in the window (notes)

    @property
    def direction(self) -> str:
        return self.edge.direction


@dataclass(frozen=True)
class DelayMeasurement:
    """Pad-to-pad delays of one edge between a driver pad and a receiver pad (s)."""

    edge: Edge
    level_from_v: float                # 50 % of the driver pad's stated swing
    level_to_v: float                  # 50 % of the receiver pad's stated swing
    t_from_50_s: Optional[float]
    t_to_50_s: Optional[float]
    delay_50_s: Optional[float]
    threshold_name: Optional[str]      # "VIH" (rising) or "VIL" (falling); None without thresholds
    threshold_v: Optional[float]
    t_threshold_first_s: Optional[float]
    t_threshold_last_s: Optional[float]       # None when the receiver ends back beyond its threshold
    delay_threshold_first_s: Optional[float]
    delay_threshold_last_s: Optional[float]
    notes: Tuple[str, ...]
    assumptions: Tuple[str, ...]
    to_edge: Optional[Edge] = None     # the receiver's own window, when it is not ``edge`` (the driver's)


# ---------------------------------------------------------------------------- helpers

def _arrays(t_s, v_v) -> Tuple[np.ndarray, np.ndarray]:
    t = np.asarray(t_s, dtype=float)
    v = np.asarray(v_v, dtype=float)
    if t.ndim != 1 or v.shape != t.shape:
        raise ValueError(f"t_s and v_v must be 1-D of one length, got shapes {t.shape} and {v.shape}")
    if t.size < 2:
        raise ValueError("a waveform needs at least two samples")
    if not (np.all(np.isfinite(t)) and np.all(np.isfinite(v))):
        raise ValueError("t_s and v_v must be finite (a NaN or inf sample cannot be measured)")
    if np.any(np.diff(t) <= 0.0):
        raise ValueError("t_s must be strictly increasing")
    return t, v


def _finite(name: str, x: float) -> float:
    number = isinstance(x, (int, float, np.floating, np.integer)) and not isinstance(x, bool)
    if not number or not math.isfinite(x):
        raise ValueError(f"{name} must be a finite number, got {x!r}")
    return float(x)


def _thresholds(vinl_v, vinh_v) -> Tuple[Optional[float], Optional[float]]:
    if vinl_v is None and vinh_v is None:
        return None, None
    if vinl_v is None or vinh_v is None:
        raise ValueError("give both vinl_v and vinh_v, or neither")
    lo, hi = _finite("vinl_v", vinl_v), _finite("vinh_v", vinh_v)
    if not lo < hi:
        raise ValueError(f"vinl_v ({lo:g} V) must be below vinh_v ({hi:g} V)")
    return lo, hi


def _crossings(t: np.ndarray, v: np.ndarray, level: float, t_from: Optional[float],
               t_to: Optional[float], open_end: bool = False) -> Tuple[Crossing, ...]:
    above = v >= level
    out = []
    for i in np.flatnonzero(above[:-1] != above[1:]):
        v0, v1, t0, t1 = v[i], v[i + 1], t[i], t[i + 1]
        tc = min(max(t0 + (level - v0) * (t1 - t0) / (v1 - v0), t0), t1)
        late = t_to is not None and (tc > t_to or (open_end and tc >= t_to))
        if (t_from is not None and tc < t_from) or late:
            continue
        out.append(Crossing(float(tc), RISING if above[i + 1] else FALLING))
    return tuple(out)


def _first(cs: Sequence[Crossing], direction: str) -> Optional[float]:
    return next((c.time_s for c in cs if c.direction == direction), None)


def _interp_time(t0: float, v0: float, t1: float, v1: float, level: float) -> float:
    return float(min(max(t0 + (level - v0) * (t1 - t0) / (v1 - v0), t0), t1))


def _open_end(t: np.ndarray, edge: Edge) -> bool:
    """Whether the window leaves out its end (half-open): yes, unless it ends at or after the run's last
    sample, which no later window can claim."""
    return edge.t_end_s < float(t[-1])


def _window_crossings(t: np.ndarray, v: np.ndarray, level: float, edge: Edge) -> Tuple[Crossing, ...]:
    return _crossings(t, v, level, edge.t_start_s, edge.t_end_s, _open_end(t, edge))


# ---------------------------------------------------------------------------- public API

def crossings(t_s, v_v, level_v: float, *, t_from_s: Optional[float] = None,
              t_to_s: Optional[float] = None) -> Tuple[Crossing, ...]:
    """Every crossing of ``level_v`` (V) by the waveform, in time order, with its direction, by
    linear interpolation between samples; only those with ``t_from_s <= time <= t_to_s`` when given.
    A sample exactly at the level counts as at-or-above it. No hysteresis (declared)."""
    t, v = _arrays(t_s, v_v)
    return _crossings(t, v, _finite("level_v", level_v), t_from_s, t_to_s)


def edge_windows(edge_times_s: Sequence[float], directions: Sequence[str], stop_s: float, *,
                 delay_s: float = 0.0) -> Tuple[Edge, ...]:
    """The window of each edge: from its start to the next edge's start; the last one to ``stop_s``.
    ``delay_s`` (>= 0): the edge's delay to the probe, which shifts every start (the edge's arrival
    there) but not ``stop_s``."""
    times = [_finite("edge time", x) for x in edge_times_s]
    if len(times) != len(directions):
        raise ValueError("one direction per edge time")
    d = _finite("delay_s", delay_s)
    if d < 0.0:
        raise ValueError(f"delay_s must be >= 0, got {delay_s!r}")
    starts = [t + d for t in times]
    ends = starts[1:] + [_finite("stop_s", stop_s)]
    return tuple(Edge(e, a, b) for e, a, b in zip(directions, starts, ends))


def measure_edge(t_s, v_v, edge: Edge, *, v_low_v: float, v_high_v: float, vinl_v: Optional[float] = None,
                 vinh_v: Optional[float] = None, levels_pct: Tuple[float, float] = DEFAULT_LEVELS_PCT,
                 levels_v: Optional[Tuple[float, float]] = None,
                 settle_band_v: Optional[float] = None,
                 limit_levels_v: Optional[Mapping[str, float]] = None) -> EdgeMeasurement:
    """Measure one probe's waveform over one edge's window (method: module docstring).

    ``v_low_v``/``v_high_v``: the stated levels of the swing (V). ``vinl_v``/``vinh_v``: the
    receiver's input thresholds, both or neither (without them: no VIL/VIH crossings, ringback or
    noise margins). ``levels_pct``: the rise/fall levels in % of the stated swing (default 10/90), or
    ``levels_v``: two absolute levels (V). ``settle_band_v``: the user's settling band (half-width, V);
    without it 5 % of the stated swing, declared. ``limit_levels_v``: further named levels (V), e.g. a
    model's S_overshoot_high/low (``si_verdicts.overshoot_levels``), whose crossings are listed like the
    others (for the dynamic-overshoot time rule); not counted in ``multiple_crossings``.
    """
    if not isinstance(edge, Edge):
        raise ValueError("edge must be an Edge")
    t, v = _arrays(t_s, v_v)
    lo_v, hi_v = _finite("v_low_v", v_low_v), _finite("v_high_v", v_high_v)
    if not hi_v > lo_v:
        raise ValueError(f"v_high_v ({hi_v:g} V) must be above v_low_v ({lo_v:g} V)")
    swing = hi_v - lo_v
    vinl, vinh = _thresholds(vinl_v, vinh_v)
    if levels_v is not None:
        a, b = (_finite("levels_v", x) for x in levels_v)
        if not a < b:
            raise ValueError(f"levels_v must be (low, high) with low < high, got {levels_v!r}")
        names = (f"{a:g} V", f"{b:g} V")
        levels_name = f"from {a:g} V to {b:g} V (stated)"
    else:
        pa, pb = (_finite("levels_pct", x) for x in levels_pct)
        if not 0.0 < pa < pb < 100.0:
            raise ValueError(f"levels_pct must be (low, high) with 0 < low < high < 100, got {levels_pct!r} "
                             "(a waveform sitting exactly at the 0 % or 100 % level counts as at or above it "
                             "and never crosses it)")
        a, b = lo_v + pa / 100.0 * swing, lo_v + pb / 100.0 * swing
        names = (f"{pa:g} %", f"{pb:g} %")
        levels_name = f"{pa:g}-{pb:g} % of the stated swing ({lo_v:g} V to {hi_v:g} V)"
    if settle_band_v is not None:
        band = _finite("settle_band_v", settle_band_v)
        if not band > 0.0:
            raise ValueError(f"settle_band_v must be > 0, got {band!r}")
        band_from = USER_BAND_FROM
    else:
        band, band_from = DEFAULT_BAND_FRACTION * swing, DEFAULT_BAND_FROM
    before_end = (t < edge.t_end_s) if _open_end(t, edge) else (t <= edge.t_end_s)
    idx = np.flatnonzero((t >= edge.t_start_s) & before_end)
    if idx.size < 2:
        raise ValueError(f"the edge window {edge.t_start_s:g}..{edge.t_end_s:g} s holds fewer than two "
                         "samples")
    tw, vw = t[idx], v[idx]
    rising = edge.direction == RISING
    notes = []

    i_max, i_min = int(np.argmax(vw)), int(np.argmin(vw))
    v_max, v_min = float(vw[i_max]), float(vw[i_min])

    # arrival (ruling C1): the end value beyond the start value and the level the edge leaves, by more
    # than the band, in the edge's direction (module docstring)
    v_initial = float(np.interp(edge.t_start_s, t, v))
    t_final = min(edge.t_end_s, float(t[-1]))
    v_final = float(np.interp(t_final, t, v))
    moved = (v_final - v_initial) if rising else (v_initial - v_final)
    left = (v_final - lo_v) if rising else (hi_v - v_final)
    arrived = moved > band and left > band
    # settled level: the last sample, accepted by the dwell rule (module docstring)
    last = float(vw[-1])
    out = np.abs(vw - last) > band
    if not out.any():
        t_settle = edge.t_start_s
    else:
        j = int(np.flatnonzero(out)[-1])           # < len - 1: the last sample is in its own band
        edge_level = last + band if vw[j] > last else last - band
        t_settle = _interp_time(tw[j], vw[j], tw[j + 1], vw[j + 1], edge_level)
    settled = arrived and (tw[-1] - t_settle) >= (t_settle - edge.t_start_s)
    settled_level = last if settled else None
    if not arrived:
        notes.append(f"not arrived at the probe in the window: in the edge's ({edge.direction}) direction "
                     f"it ends {moved:g} V beyond its start value {v_initial:g} V and {left:g} V beyond the "
                     f"level it leaves ({lo_v if rising else hi_v:g} V), not both more than the band "
                     f"+-{band:g} V "
                     "(the edge reaches the probe after the window's end, or the probe does not follow it): "
                     "not settled; no settled level, settling time, overshoot beyond the settled level, "
                     "reached level or noise margin, and no verdict on this edge")
    elif not settled:
        notes.append(f"not settled within the window (band +-{band:g} V around its last value {last:g} V, "
                     f"entered at {t_settle:g} s): no settled level, settling time, overshoot beyond the "
                     "settled level, reached level or noise margin")

    level_v: Dict[str, float] = {names[0]: a, names[1]: b, "50 %": lo_v + 0.5 * swing}
    if vinl is not None:
        level_v["VIL"], level_v["VIH"] = vinl, vinh
    builtin = tuple(level_v)
    for name, lv in (limit_levels_v or {}).items():
        if not isinstance(name, str) or not name or name in builtin or name in ("VIL", "VIH"):
            raise ValueError(f"a limit level needs a name of its own, not one of {', '.join(builtin)}, "
                             f"VIL, VIH: got {name!r}")
        level_v[name] = _finite(f"limit_levels_v[{name!r}]", lv)
    cross = {name: _window_crossings(t, v, lv, edge) for name, lv in level_v.items()}
    multiple = tuple(name for name in builtin if len(cross[name]) > 1)

    if rising:
        t_a, t_b = _first(cross[names[0]], RISING), _first(cross[names[1]], RISING)
        start_name, end_name = names
    else:
        t_a, t_b = _first(cross[names[1]], FALLING), _first(cross[names[0]], FALLING)
        start_name, end_name = names[1], names[0]
    transition = None
    if t_a is None or t_b is None:
        missing = start_name if t_a is None else end_name
        notes.append(f"the {missing} level is never crossed {edge.direction} in the window: no "
                     f"{'rise' if rising else 'fall'} time")
    elif t_b >= t_a:
        transition = t_b - t_a
    else:
        notes.append(f"the {end_name} level is first crossed {edge.direction} at {t_b:g} s, before the "
                     f"{start_name} level (at {t_a:g} s): no {'rise' if rising else 'fall'} time")
    t_50 = _first(cross["50 %"], edge.direction)

    ring_state, ring_v, ring_t, ring_margin = RINGBACK_NOT_MEASURED, None, None, None
    nm_high = nm_low = None
    if vinl is None:
        notes.append("no input thresholds (VIL/VIH): no ringback, no noise margins")
    else:
        th_name, th = ("VIH", vinh) if rising else ("VIL", vinl)
        t_c = _first(cross[th_name], edge.direction)
        if t_c is None:
            notes.append(f"{th_name} not reached in the window: no ringback")
        else:
            t_stop = t_settle if settled else float(tw[-1])
            k = np.arange(1, len(vw) - 1)
            k = k[(tw[k] > t_c) & (tw[k] <= t_stop)]
            if rising:
                turn = k[(vw[k] >= vw[k - 1]) & (vw[k] > vw[k + 1])]
            else:
                turn = k[(vw[k] <= vw[k - 1]) & (vw[k] < vw[k + 1])]
            upto = np.flatnonzero(tw <= t_stop)
            k_end = int(upto[-1]) if upto.size else -1
            if turn.size == 0 or int(turn[0]) >= k_end:
                ring_state = RINGBACK_MONOTONIC
                notes.append(f"monotonic after the first {th_name} crossing: no ringback")
            else:
                seg = slice(int(turn[0]), k_end + 1)
                r = int(np.argmin(vw[seg]) if rising else np.argmax(vw[seg])) + int(turn[0])
                ring_state, ring_v, ring_t = RINGBACK_FOUND, float(vw[r]), float(tw[r])
                ring_margin = ring_v - th if rising else th - ring_v
        if settled:
            if rising:
                nm_high = settled_level - vinh
            else:
                nm_low = vinl - settled_level

    assumptions = ASSUMPTIONS + ((DEFAULT_BAND_ASSUMPTION,) if band_from == DEFAULT_BAND_FROM else ())
    return EdgeMeasurement(
        edge=edge, v_low_v=lo_v, v_high_v=hi_v, swing_v=swing, v_initial_v=v_initial,
        t_final_s=t_final, v_final_v=v_final,
        v_max_v=v_max, t_max_s=float(tw[i_max]), v_min_v=v_min, t_min_s=float(tw[i_min]),
        overshoot_v=v_max - hi_v, undershoot_v=lo_v - v_min,
        settle_band_v=band, settle_band_from=band_from, settled=bool(settled), settled_level_v=settled_level,
        settling_time_s=(t_settle - edge.t_start_s) if settled else None,
        overshoot_settled_v=(v_max - settled_level) if (settled and rising) else None,
        undershoot_settled_v=(settled_level - v_min) if (settled and not rising) else None,
        level_low_v=a, level_high_v=b, levels_name=levels_name,
        rise_time_s=transition if rising else None, fall_time_s=None if rising else transition,
        t_50_s=t_50, level_v=level_v, crossings=cross, multiple_crossings=multiple,
        vinl_v=vinl, vinh_v=vinh, ringback_state=ring_state, ringback_v=ring_v, t_ringback_s=ring_t,
        ringback_margin_v=ring_margin,
        v_high_reached_v=settled_level if rising else None,
        v_low_reached_v=None if rising else settled_level,
        noise_margin_high_v=nm_high, noise_margin_low_v=nm_low,
        notes=tuple(notes), assumptions=assumptions, arrived=bool(arrived))


def pad_to_pad_delay(t_s, v_from_v, v_to_v, edge: Edge, *, v_low_v: float, v_high_v: float,
                     to_v_low_v: Optional[float] = None, to_v_high_v: Optional[float] = None,
                     vinl_v: Optional[float] = None, vinh_v: Optional[float] = None,
                     to_edge: Optional[Edge] = None) -> DelayMeasurement:
    """Pad-to-pad delays of one edge (plan Q5 a): from the driver pad's (``v_from_v``) first crossing
    of 50 % of its stated swing (``v_low_v``..``v_high_v``) to the receiver pad's (``v_to_v``) first
    crossing of 50 % of its stated swing (``to_v_low_v``..``to_v_high_v``, by default the same), and
    to the receiver's first and last crossing of its threshold (VIH on a rising edge, VIL on a falling
    one) in the edge's direction. The driver's crossings are taken in ``edge``, the receiver's in
    ``to_edge`` (its own window, e.g. anchored at the edge's arrival there; default ``edge``), of the
    same direction. ``None`` where a crossing does not happen in its window (notes)."""
    if not isinstance(edge, Edge) or not (to_edge is None or isinstance(to_edge, Edge)):
        raise ValueError("edge (and to_edge, when given) must be an Edge")
    if to_edge is not None and to_edge.direction != edge.direction:
        raise ValueError(f"to_edge is {to_edge.direction}, the driver's edge {edge.direction}")
    rx_edge = edge if to_edge is None else to_edge
    t, v_from = _arrays(t_s, v_from_v)
    _, v_to = _arrays(t, v_to_v)
    lo, hi = _finite("v_low_v", v_low_v), _finite("v_high_v", v_high_v)
    to_lo = lo if to_v_low_v is None else _finite("to_v_low_v", to_v_low_v)
    to_hi = hi if to_v_high_v is None else _finite("to_v_high_v", to_v_high_v)
    if not (hi > lo and to_hi > to_lo):
        raise ValueError("each pad's stated v_high must be above its v_low")
    vinl, vinh = _thresholds(vinl_v, vinh_v)
    d = edge.direction
    notes = []
    level_from, level_to = lo + 0.5 * (hi - lo), to_lo + 0.5 * (to_hi - to_lo)
    t_from = _first(_window_crossings(t, v_from, level_from, edge), d)
    t_to = _first(_window_crossings(t, v_to, level_to, rx_edge), d)
    if t_from is None:
        notes.append(f"the driver pad does not cross 50 % of its swing ({level_from:g} V) {d} in the window")
    if t_to is None:
        notes.append(f"the receiver pad does not cross 50 % of its swing ({level_to:g} V) {d} in the window")
    delay_50 = (t_to - t_from) if (t_from is not None and t_to is not None) else None
    th_name = th = t_first = t_last = None
    if vinl is not None:
        th_name, th = ("VIH", vinh) if d == RISING else ("VIL", vinl)
        cs = _window_crossings(t, v_to, th, rx_edge)
        t_first = _first(cs, d)
        if not cs:
            notes.append(f"the receiver pad does not cross {th_name} ({th:g} V) in the window")
        elif cs[-1].direction == d:
            t_last = cs[-1].time_s
        else:
            notes.append(f"the receiver pad ends the window back beyond {th_name} ({th:g} V): no last "
                         "crossing")
    first_delay = (t_first - t_from) if (t_first is not None and t_from is not None) else None
    last_delay = (t_last - t_from) if (t_last is not None and t_from is not None) else None
    return DelayMeasurement(edge=edge, level_from_v=level_from, level_to_v=level_to, t_from_50_s=t_from,
                            t_to_50_s=t_to, delay_50_s=delay_50, threshold_name=th_name, threshold_v=th,
                            t_threshold_first_s=t_first, t_threshold_last_s=t_last,
                            delay_threshold_first_s=first_delay, delay_threshold_last_s=last_delay,
                            notes=tuple(notes),
                            assumptions=(ASSUMPTIONS[0], WINDOW_ASSUMPTION, ASSUMPTIONS[-1]),
                            to_edge=to_edge)


# ---------------------------------------------------------------------------- a quiet line, a pair

QUIET_BAND_FRACTION = 0.05            # of the larger excursion (author's choice, declared)
QUIET_BAND_FLOOR_V = 1e-3             # a band of 0 V would never accept numerical dust (author's choice)
QUIET_TAIL_FRACTION = 0.1             # of the window (author's choice, declared)

QUIET_ASSUMPTIONS: Tuple[str, ...] = (
    "peaks above and below the held level are sampled values",
    "noise ended: the waveform stays within the band (given, else 5 % of the larger peak and at least "
    "1 mV) of the held level over the last 10 % of the window (the author's choice, declared)",
)
PAIR_ASSUMPTIONS: Tuple[str, ...] = (
    "difference p - n, common mode (p + n) / 2; an edge's direction is P's, N's is the opposite one",
    "a signal's two levels are its values at the end of the last window of each direction (with one "
    "direction only, the other level is its value where the first window starts); they count as settled "
    "only when every window passes the settling rule",
    "skew: the time between the two members' own first crossings of 50 %, each midway between its own "
    "settled levels; the largest over the edges; no skew is reliable when a member does not settle, does "
    "not cross or crosses 50 % more than once",
    ASSUMPTIONS[0],
)


@dataclass(frozen=True)
class QuietNoise:
    """The noise on a line held at ``level_v``: both peaks as magnitudes (V) with their times (``None``
    when the waveform never leaves the level on that side), the last value minus the level, and whether
    the noise has returned to within ``band_v`` of the level before the window's end."""

    peak_above_v: float
    t_above_s: Optional[float]
    peak_below_v: float
    t_below_s: Optional[float]
    end_offset_v: float
    ended: bool
    level_v: float
    band_v: float
    assumptions: Tuple[str, ...] = QUIET_ASSUMPTIONS


@dataclass(frozen=True, eq=False)
class PairMeasurement:
    """A differential pair at one receiver. ``skew_s`` is a magnitude (``skew_n_minus_p_s`` has the
    sign); ``None`` when it cannot be measured, and ``skew_reason`` says why it is not reliable."""

    v_diff: np.ndarray
    v_cm: np.ndarray
    diff_edges: Tuple[EdgeMeasurement, ...]      # empty when the difference does not move
    v_diff_high_v: Optional[float]               # settled levels, None when not settled
    v_diff_low_v: Optional[float]
    cm_peak_to_peak_v: float                     # over the whole waveform
    skew_s: Optional[float]
    skew_n_minus_p_s: Optional[float]
    skew_reliable: bool
    skew_reason: str
    assumptions: Tuple[str, ...] = PAIR_ASSUMPTIONS


def measure_quiet(t_s, v_v, *, level_v: float, band_v: Optional[float] = None) -> QuietNoise:
    """The noise of a line held at ``level_v``, over the whole waveform given (the window)."""
    t, v = _arrays(t_s, v_v)
    level = _finite("level_v", level_v)
    d = v - level
    i, j = int(np.argmax(d)), int(np.argmin(d))
    above, below = max(float(d[i]), 0.0), max(float(-d[j]), 0.0)
    if band_v is None:
        band = max(QUIET_BAND_FRACTION * max(above, below), QUIET_BAND_FLOOR_V)
    else:
        band = _finite("band_v", band_v)
        if not band > 0.0:
            raise ValueError(f"band_v must be > 0, got {band!r}")
    tail_start = t[-1] - QUIET_TAIL_FRACTION * (t[-1] - t[0])
    tail = np.append(d[t >= tail_start], np.interp(tail_start, t, d))
    return QuietNoise(peak_above_v=above, t_above_s=float(t[i]) if above > 0.0 else None,
                      peak_below_v=below, t_below_s=float(t[j]) if below > 0.0 else None,
                      end_offset_v=float(d[-1]), ended=bool(np.all(np.abs(tail) <= band)),
                      level_v=level, band_v=band)


def _edge_levels(t: np.ndarray, v: np.ndarray, edges: Sequence[Edge]) -> Tuple[float, float]:
    """(low, high) of a signal that rises on rising edges (PAIR_ASSUMPTIONS)."""
    start = {}
    end = {}
    for e in edges:
        a = float(np.interp(e.t_start_s, t, v))
        b = float(np.interp(min(e.t_end_s, float(t[-1])), t, v))
        before, after = (FALLING, RISING) if e.direction == RISING else (RISING, FALLING)
        start.setdefault(before, a)
        end[after] = b
    level = {**start, **end}
    return level[FALLING], level[RISING]


def _opposite(edge: Edge) -> Edge:
    return Edge(FALLING if edge.direction == RISING else RISING, edge.t_start_s, edge.t_end_s)


def _moving(t: np.ndarray, v: np.ndarray, edges: Sequence[Edge]) -> Tuple[EdgeMeasurement, ...]:
    """Each edge measured against the signal's own levels; empty when it does not move with its edges."""
    lo, hi = _edge_levels(t, v, edges)
    if not hi > lo:
        return ()
    return tuple(measure_edge(t, v, e, v_low_v=lo, v_high_v=hi) for e in edges)


def measure_pair(t_s, v_p_v, v_n_v, edges: Sequence[Edge]) -> PairMeasurement:
    """Difference, common mode and skew of a pair's two waveforms at one receiver. ``edges``: P's
    windows there (:func:`edge_windows`)."""
    t, p = _arrays(t_s, v_p_v)
    _, n = _arrays(t, v_n_v)
    edges = tuple(edges)
    if not edges:
        raise ValueError("a pair needs at least one edge")
    diff, cm = p - n, 0.5 * (p + n)
    diff_edges = _moving(t, diff, edges)
    high = low = None
    if diff_edges and all(e.settled for e in diff_edges):
        low, high = _edge_levels(t, diff, edges)

    reasons = []
    signed = []
    members = {"p": _moving(t, p, edges), "n": _moving(t, n, tuple(_opposite(e) for e in edges))}
    for name, measured in members.items():
        if not measured:
            reasons.append(f"{name} does not move with its edges")
    for k, pn in enumerate(zip(members["p"], members["n"]), start=1):
        for name, e in zip("pn", pn):
            if not e.settled:
                reasons.append(f"{name} is not settled on edge {k}: its 50 % level is not known")
            if e.t_50_s is None:
                reasons.append(f"{name} does not cross 50 % on edge {k}")
            elif "50 %" in e.multiple_crossings:
                reasons.append(f"{name} crosses 50 % more than once on edge {k}")
        if pn[0].t_50_s is not None and pn[1].t_50_s is not None:
            signed.append(pn[1].t_50_s - pn[0].t_50_s)
    # the worst edge; none when an edge is missing, so a partial skew is never taken as the pair's
    worst = max(signed, key=abs) if len(signed) == len(edges) else None
    return PairMeasurement(v_diff=diff, v_cm=cm, diff_edges=diff_edges, v_diff_high_v=high,
                           v_diff_low_v=low, cm_peak_to_peak_v=float(np.ptp(cm)),
                           skew_s=None if worst is None else abs(worst), skew_n_minus_p_s=worst,
                           skew_reliable=not reasons and worst is not None,
                           skew_reason="; ".join(reasons))
