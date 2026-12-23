"""Stimuli of the signal-integrity transient (spec A1 ``stimulus.py``, A4 ``stimulus`` key).

A stimulus is the logic waveform a driver is asked to produce, in fractions of the swing (0 = low
level, 1 = high level). Every stimulus gives two views of the same waveform:

* ``edges``: the edge list of the IBIS driver (task 0.4b), ``((t_s, "rising" | "falling"), ...)``,
  strictly increasing and alternating. ``t_s`` is the START of the 0-100 % ramp (the time the IBIS
  waveform tables are taken to begin at), not the 50 % point.
* ``pwl``: a :class:`~coppernicus.engine.si.circuit.Pwl` with levels 0..1 for the simplified driver
  (task 2.4): linear ramps, each starting at its edge time and lasting ``ramp_s``.

Ramp. The user gives the 10-90 % edge time ``edge_10_90_s``; a linear ramp spends 80 % of its time
between 10 % and 90 % of the swing, so the 0-100 % ramp is ``ramp_s = edge_10_90_s / 0.8``
(:data:`RAMP_PER_10_90`). Both numbers are in the result.

Refusals (no silent physics). An ideal step (``edge_10_90_s`` <= 0) is refused: through a line it
gives an O(swing) numerical artefact (M0 finding). Two edges closer than one 0-100 % ramp are refused
(the ramps would overlap); exactly one ramp apart (a triangle) is allowed, the next ramp then starting
where the previous one ends (a rounding difference below 1e-9 of a ramp is absorbed there).

Edge times are COMPUTED as ``delay + k x period`` (or ``x UI``), never accumulated, so they do not
drift (task 2.3 risk).

Kinds and their stop time (``stop_s``, the end of the simulation window the stimulus asks for):

* ``step``: one edge at ``t0_s``; ``stop_s`` required.
* ``pulse``: rising edge at ``delay_s``, falling at ``delay_s + width_s``; default stop one width
  after the falling edge (author decision, declared).
* ``clock``: starts low; per period k the rising edge at ``delay_s + k T`` and the falling one at
  ``delay_s + k T + duty T``; default stop one period after the last edge (spec brief).
* ``sequence``: bit k occupies ``[delay_s + k UI, delay_s + (k+1) UI)``; the line sits at the level of
  ``bits[0]`` before ``delay_s`` (no edge for the first bit) and an edge sits at ``delay_s + k UI``
  wherever ``bits[k] != bits[k-1]``. A sequence without a transition is refused. Default stop: the
  later of one UI after the last edge (spec brief) and the end of the last bit (author decision, so
  trailing equal bits are not cut off; equal to the brief's rule when the last bit is a transition).
* ``pwl``: the user's points (``times_s``, ``values`` as fractions of swing in [0, 1]); ``stop_s``
  required. Two points at one time (an ideal jump) are refused with a hint. Its rise time ``ramp_s``
  (0-100 %, Step C fix wave E-I2 ruling) is its SHORTEST segment that changes level: a segment of
  |dv| <= 1 swing over dt is no steeper than a full-swing ramp over dt, so the shortest one bounds the
  steepest edge from the safe side for the step and merge rules (declared in the assumptions);
  ``edge_10_90_s`` stays None (no single edge time). The edge list is derived only when the waveform is
  a series of monotone full-swing (0 to 1 or 1 to 0) transitions, an edge starting at the last point
  still at the old level; otherwise ``edges`` is None with a warning (an IBIS driver needs edges, a
  simplified driver does not).
* ``prbs``: a pseudo-random bit sequence from a seeded Fibonacci LFSR driven as a ``sequence``.

Project form (:func:`build_stimulus`, Step C fix wave I1). The project file's stimulus keys are the
ONE schema: :func:`build_stimulus` takes a stimulus as the project loader writes it (a mapping, or the
loaded ``SiStimulus``) and checks it with the loader's own validator
(``coppernicus.project.check_si_stimulus``), so load, save and build refuse the same; the keyword
builders below keep their own argument names (``t0_s``, ``values``) for engine callers. The edge is
the DRIVER's, given beside the stimulus: a simplified driver's ``edge_10_90_s``, or an IBIS driver's
0-100 % ramp ``ramp_0_100_s`` from its model (``extract.ramp_time_0_100_s``; the ramp-overlap check
then runs with the model's ramp, declared). Defaults as the project documents them: ``delay_s`` 0,
``duty`` 0.5, ``seed`` 1; a prbs takes the polarity default of its order (the project has no key
for it).

PRBS (:func:`prbs_bits`). The generator is the n-stage Fibonacci shift register of ITU-T O.150: the
modulo-2 sum of stage n and stage m is fed back to stage 1, the output is taken from stage n, with
(n, m) = (7, 6), (9, 5), (15, 14), i.e. x^7 + x^6 + 1, x^9 + x^5 + 1, x^15 + x^14 + 1. The seed is
the initial register content (stage i = bit i-1 of the seed), 1 .. 2^n - 1; seed 0 is refused (the
all-zero register never leaves its state). Maximal length: period 2^n - 1 and every non-zero n-bit
word once per period, so a different seed gives a cyclic shift of the same sequence. Polarity: the
non-inverted pattern has 2^(n-1) ones per period; an inverted one (every bit complemented after the
register) has 2^(n-1) - 1. Defaults (:data:`PRBS_DEFAULT_INVERTED`): PRBS7 and PRBS9 non-inverted, PRBS15
inverted (O.150 states the 2^15 - 1 pattern inverted); each result carries its polarity in
``inverted`` and ``polarity_text``.

Citations (status).

* ITU-T Recommendation O.150 (05/96), PRBS generators, read at the source by Task 6.7 (X7,
  ``tests/si_xcheck/test_xcheck_x7_prbs.py``; plan item Q6). Section 5.1, the 511-bit sequence: a
  nine-stage register whose 5th and 9th stage outputs are fed back, non-inverted signal (x^9 + x^5 + 1).
  Section 5.3, the 32 767-bit sequence: a fifteen-stage register whose 14th and 15th stage outputs are
  fed back, inverted signal (x^15 + x^14 + 1). Verified: the register written from each clause's text
  equals :func:`prbs_bits` over a whole period up to a cyclic shift, and the default polarity gives the
  clause's longest zero run (8 and 15).
* PRBS7, x^7 + x^6 + 1: the common PRBS7 of serial-link test practice. O.150 defines no 127-bit
  sequence (its sections 5.1 to 5.8 run from 2^9 - 1 to 2^31 - 1): UNVERIFIED, and the polarity
  (non-inverted) is the author's default. Its sequence is checked against SciPy's ``max_len_seq`` only.
* :data:`PRBS_CITATIONS` gives each order's status in the stimulus's assumptions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Sequence, Tuple

from coppernicus.project import SI_MAX_BITS, SI_MAX_EDGES, SiStimulus, check_si_stimulus

from .circuit import Pwl

#: 0-100 % ramp time per unit of 10-90 % edge time (a linear ramp spends 80 % of it in 10-90 %).
RAMP_PER_10_90 = 1.0 / 0.8

#: Most edges a stimulus may have (the stimulus may come from a project file: bounded work); the
#: project's bound, so the load refuses the same.
MAX_EDGES = SI_MAX_EDGES
#: Most bits of a sequence or PRBS (the project's bound).
MAX_BITS = SI_MAX_BITS

#: PRBS generator polynomials x^n + x^m + 1 as {n: (n, m)}; feedback from stages n and m.
PRBS_POLYNOMIALS: Dict[int, Tuple[int, int]] = {7: (7, 6), 9: (9, 5), 15: (15, 14)}
#: Default polarity per order (True = inverted); see the module docstring.
PRBS_DEFAULT_INVERTED: Dict[int, bool] = {7: False, 9: False, 15: True}
#: Each order's citation and its status (module docstring "Citations"), in every PRBS stimulus's assumptions.
PRBS_CITATIONS: Dict[int, str] = {
    7: "PRBS7 x^7 + x^6 + 1, the common PRBS7 of serial-link test practice: ITU-T O.150 defines no 127-bit "
       "sequence, so its citation is UNVERIFIED (its period and balance are checked by the tests)",
    9: "PRBS9 verified against ITU-T O.150 (05/96) §5.1, read at the source (Task 6.7, X7): the nine-stage "
       "register with stages 5 and 9 fed back; the clause's signal is non-inverted, the default here",
    15: "PRBS15 verified against ITU-T O.150 (05/96) §5.3, read at the source (Task 6.7, X7): the "
        "fifteen-stage register with stages 14 and 15 fed back; the clause's signal is inverted, the "
        "default here",
}

_TOL = 1e-9    # relative tolerance for "exactly one ramp apart" and stop-time comparisons


class StimulusError(ValueError):
    """A stimulus that is refused, with the reason."""


@dataclass(frozen=True)
class Stimulus:
    """One stimulus (see the module docstring). ``edges``: ((t_s, "rising"|"falling"), ...) or None
    (a ``pwl`` that is not a series of full-swing transitions). ``pwl``: levels in fractions of swing.
    ``ramp_s``: the 0-100 % ramp (for a ``pwl`` its shortest level-changing segment) and
    ``edge_10_90_s`` the 10-90 % edge time (None for ``pwl``, whose shape is the user's).
    ``initial_level_fraction_of_swing``: the level at t = 0 (``initial_level``, the old name, reads
    it). ``stop_s``: end of the window. ``bits``: the bit sequence (sequence and prbs), else None.
    ``inverted``, ``polarity_text``, ``order``, ``seed``: PRBS only. ``assumptions`` and ``warnings``
    as data."""

    kind: str
    edges: Optional[Tuple[Tuple[float, str], ...]]
    pwl: Pwl
    ramp_s: Optional[float]
    edge_10_90_s: Optional[float]
    stop_s: float
    initial_level_fraction_of_swing: float
    bits: Optional[Tuple[int, ...]] = None
    ui_s: Optional[float] = None
    inverted: Optional[bool] = None
    polarity_text: Optional[str] = None
    order: Optional[int] = None
    seed: Optional[int] = None
    assumptions: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()

    @property
    def initial_level(self) -> float:
        """The level at t = 0 in fractions of the swing (the old name of
        ``initial_level_fraction_of_swing``, kept for callers)."""
        return self.initial_level_fraction_of_swing


# ------------------------------------------------------------------------------------------ checks

def _number(name: str, value, *, positive: bool = False, nonneg: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise StimulusError(f"{name} must be a finite number, got {value!r}")
    v = float(value)
    if positive and not v > 0:
        raise StimulusError(f"{name} must be > 0, got {value!r}")
    if nonneg and v < 0:
        raise StimulusError(f"{name} must be >= 0, got {value!r}")
    return v


def _count(name: str, value, *, low: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < low:
        raise StimulusError(f"{name} must be an integer >= {low}, got {value!r}")
    return int(value)


def _ramp_of(edge_10_90_s) -> float:
    tr = _number("edge_10_90_s", edge_10_90_s)
    if not tr > 0:
        raise StimulusError(
            f"edge_10_90_s must be > 0, got {edge_10_90_s!r}: an ideal step is refused (through a line "
            "it gives an artefact of the size of the swing)")
    return tr * RAMP_PER_10_90


# ------------------------------------------------------------------------------------ the builders

def _from_toggles(kind: str, times_s: Sequence[float], initial: int, edge_10_90_s: float,
                  stop_s: Optional[float], default_stop_s: float, stop_rule: str, *,
                  assumptions: Sequence[str] = (), **extra) -> Stimulus:
    """Edges at ``times_s`` (each toggles the level, starting from ``initial``) with linear ramps."""
    ramp = _ramp_of(edge_10_90_s)
    times = [float(t) for t in times_s]
    if len(times) > MAX_EDGES:
        raise StimulusError(f"{len(times)} edges is more than the {MAX_EDGES} edges allowed")
    notes = list(assumptions)
    edges = tuple((t, "rising" if (initial + i) % 2 == 0 else "falling") for i, t in enumerate(times))
    for (a, _), (b, _) in zip(edges, edges[1:]):
        if b - a < ramp * (1.0 - _TOL):
            raise StimulusError(
                f"edges at {a!r} s and {b!r} s are {b - a!r} s apart, closer than one 0-100 % ramp "
                f"({ramp!r} s = edge_10_90_s / 0.8): the ramps would overlap")
    pts: List[Tuple[float, float]] = []
    level = float(initial)
    end_prev = None
    for t, direction in edges:
        start = t if end_prev is None else max(t, end_prev)     # absorbs a rounding gap below 1e-9 ramp
        pts.append((start, level))
        level = 1.0 if direction == "rising" else 0.0
        end_prev = start + ramp
        pts.append((end_prev, level))
    last_end = pts[-1][0]
    if stop_s is None:
        stop = default_stop_s
        notes.append(stop_rule)
    else:
        stop = _number("stop_s", stop_s, positive=True)
        notes.append("stop_s given by the caller")
    if stop < last_end * (1.0 - _TOL):
        raise StimulusError(f"stop_s {stop!r} s is before the end of the last ramp ({last_end!r} s)")
    if stop > last_end:
        pts.append((stop, level))
    notes.append(f"edge times are the start of the 0-100 % ramp; ramp {ramp!r} s = edge_10_90_s / 0.8")
    return Stimulus(kind=kind, edges=edges, pwl=Pwl(tuple(p[0] for p in pts), tuple(p[1] for p in pts)),
                    ramp_s=ramp, edge_10_90_s=float(edge_10_90_s), stop_s=stop,
                    initial_level_fraction_of_swing=float(initial), assumptions=tuple(notes), **extra)


def step(*, edge_10_90_s: float, stop_s: float, t0_s: float = 0.0, rising: bool = True) -> Stimulus:
    """One edge starting at ``t0_s`` (rising unless ``rising`` is False); ``stop_s`` required."""
    t0 = _number("t0_s", t0_s, nonneg=True)
    stop = _number("stop_s", stop_s, positive=True)
    return _from_toggles("step", [t0], 0 if rising else 1, edge_10_90_s, stop, stop, "")


def pulse(*, width_s: float, edge_10_90_s: float, delay_s: float = 0.0,
          stop_s: Optional[float] = None) -> Stimulus:
    """Rising edge at ``delay_s``, falling edge at ``delay_s + width_s``. Default stop: one width after
    the falling edge (declared)."""
    w = _number("width_s", width_s, positive=True)
    d = _number("delay_s", delay_s, nonneg=True)
    return _from_toggles("pulse", [d, d + w], 0, edge_10_90_s, stop_s, d + w + w,
                         "pulse stop_s defaulted to one width after the falling edge")


def clock(*, frequency_hz: float, duty: float, periods: int, edge_10_90_s: float, delay_s: float = 0.0,
          stop_s: Optional[float] = None) -> Stimulus:
    """``periods`` periods of a clock starting low; rising edge at ``delay_s + k T``, falling at
    ``delay_s + k T + duty T``; default stop one period after the last edge."""
    f = _number("frequency_hz", frequency_hz, positive=True)
    duty = _number("duty", duty)
    if not 0.0 < duty < 1.0:
        raise StimulusError(f"duty must be between 0 and 1 (exclusive), got {duty!r}")
    n = _count("periods", periods)
    d = _number("delay_s", delay_s, nonneg=True)
    if 2 * n > MAX_EDGES:
        raise StimulusError(f"{2 * n} edges is more than the {MAX_EDGES} edges allowed")
    T = 1.0 / f
    times: List[float] = []
    for k in range(n):
        times += [d + k * T, d + (k * T + duty * T)]
    return _from_toggles("clock", times, 0, edge_10_90_s, stop_s, times[-1] + T,
                         "clock stop_s defaulted to one period after the last edge")


def _bit_tuple(bits) -> Tuple[int, ...]:
    try:
        seq = tuple(bits)
    except TypeError:
        raise StimulusError(f"bits must be a sequence of 0 and 1, got {bits!r}") from None
    if len(seq) > MAX_BITS:
        raise StimulusError(f"{len(seq)} bits is more than the {MAX_BITS} bits allowed")
    if len(seq) < 2:
        raise StimulusError("a bit sequence needs at least 2 bits")
    out = []
    for b in seq:
        if isinstance(b, bool):
            b = int(b)
        if not isinstance(b, int) or b not in (0, 1):
            raise StimulusError(f"bits must be 0 or 1, got {b!r}")
        out.append(b)
    return tuple(out)


def _sequence(kind: str, bits: Tuple[int, ...], ui_s, edge_10_90_s, delay_s, stop_s, **extra) -> Stimulus:
    ui = _number("ui_s", ui_s, positive=True)
    d = _number("delay_s", delay_s, nonneg=True)
    times = [d + k * ui for k in range(1, len(bits)) if bits[k] != bits[k - 1]]
    if not times:
        raise StimulusError("the bit sequence has no transition (nothing to simulate)")
    default_stop = max(times[-1] + ui, d + len(bits) * ui)
    return _from_toggles(kind, times, bits[0], edge_10_90_s, stop_s, default_stop,
                         f"{kind} stop_s defaulted to the later of one UI after the last edge and the "
                         "end of the last bit", bits=bits, ui_s=ui, **extra)


def sequence(*, bits, ui_s: float, edge_10_90_s: float, delay_s: float = 0.0,
             stop_s: Optional[float] = None) -> Stimulus:
    """A bit sequence (see the module docstring for the convention and the stop time)."""
    return _sequence("sequence", _bit_tuple(bits), ui_s, edge_10_90_s, delay_s, stop_s)


def prbs_bits(order: int, seed: int, count: int, inverted: Optional[bool] = None) -> Tuple[int, ...]:
    """``count`` bits of the PRBS of ``order`` (7, 9 or 15) from the Fibonacci register seeded with
    ``seed`` (1 .. 2^order - 1), inverted or not (None: :data:`PRBS_DEFAULT_INVERTED`). See the
    module docstring for the register, the polarity and the citation status."""
    if order not in PRBS_POLYNOMIALS:
        raise StimulusError(f"PRBS order must be one of {sorted(PRBS_POLYNOMIALS)}, got {order!r}")
    n, m = PRBS_POLYNOMIALS[order]
    if isinstance(seed, bool) or not isinstance(seed, int) or not 1 <= seed < 2 ** n:
        raise StimulusError(
            f"PRBS{order} seed must be an integer from 1 to {2 ** n - 1} (0 is refused: the all-zero "
            f"register never leaves its state), got {seed!r}")
    count = _count("count", count, low=0)
    if count > MAX_BITS:
        raise StimulusError(f"{count} bits is more than the {MAX_BITS} bits allowed")
    inv = PRBS_DEFAULT_INVERTED[order] if inverted is None else bool(inverted)
    mask = (1 << n) - 1
    state = seed
    out: List[int] = []
    for _ in range(count):
        top = (state >> (n - 1)) & 1                    # stage n: the output
        fb = top ^ ((state >> (m - 1)) & 1)             # stage n xor stage m, fed to stage 1
        out.append(top ^ int(inv))
        state = ((state << 1) & mask) | fb
    return tuple(out)


def prbs(*, order: int, seed: int, bits: int, ui_s: float, edge_10_90_s: float, delay_s: float = 0.0,
         stop_s: Optional[float] = None, inverted: Optional[bool] = None) -> Stimulus:
    """A PRBS of ``order`` with ``bits`` bits (may exceed one period) at ``ui_s`` per bit."""
    count = _count("bits", bits, low=2)
    seq = prbs_bits(order, seed, count, inverted)
    inv = PRBS_DEFAULT_INVERTED[order] if inverted is None else bool(inverted)
    n, m = PRBS_POLYNOMIALS[order]
    text = (f"PRBS{order} x^{n} + x^{m} + 1, Fibonacci LFSR, seed {seed}, "
            f"{'inverted' if inv else 'non-inverted'} "
            f"({2 ** (order - 1) - (1 if inv else 0)} ones per period of {2 ** order - 1} bits)")
    s = _sequence("prbs", seq, ui_s, edge_10_90_s, delay_s, stop_s, inverted=inv, polarity_text=text,
                  order=order, seed=seed)
    cite = PRBS_CITATIONS[order]
    return Stimulus(**{**s.__dict__, "assumptions": s.assumptions + (text, cite)})


def pwl(*, times_s, values, stop_s: float) -> Stimulus:
    """A piecewise-linear stimulus: ``values`` are fractions of the swing in [0, 1]; ``stop_s``
    required. See the module docstring for the edge list derived from it."""
    try:
        ts = [_number("times_s", t, nonneg=True) for t in times_s]
        vs = [_number("values", v) for v in values]
    except TypeError:
        raise StimulusError("times_s and values must be sequences of numbers") from None
    if len(ts) != len(vs) or len(ts) < 2:
        raise StimulusError(f"pwl needs at least 2 points and as many values as times "
                            f"(got {len(ts)} times, {len(vs)} values)")
    if any(not 0.0 <= v <= 1.0 for v in vs):
        raise StimulusError("pwl values are fractions of swing and must lie between 0 and 1")
    for a, b in zip(ts, ts[1:]):
        if b < a:
            raise StimulusError("pwl times_s must be increasing")
        if b == a:
            raise StimulusError("pwl has two points at one time (an ideal jump): refused, give the change a "
                                "rise time (its end at a later time)")
    stop = _number("stop_s", stop_s, positive=True)
    if stop < ts[-1] * (1.0 - _TOL):
        raise StimulusError(f"stop_s {stop!r} s is before the last pwl point ({ts[-1]!r} s)")
    pts_t, pts_v = list(ts), list(vs)
    if stop > ts[-1]:
        pts_t.append(stop)
        pts_v.append(vs[-1])
    changes = [b - a for a, b, u, w in zip(ts, ts[1:], vs, vs[1:]) if w != u]
    if not changes:
        raise StimulusError("pwl values never change (nothing to simulate)")
    ramp = min(changes)
    edges = _pwl_edges(ts, vs)
    warnings = ()
    if edges is None:
        warnings = ("pwl is not a series of monotone full-swing transitions: no edge list (an IBIS driver "
                    "cannot use it, a simplified driver can)",)
    notes = ("pwl values are fractions of swing, as given",
             f"pwl rise time {ramp!r} s (0-100 %): its shortest segment that changes level (a segment "
             "changes at most one swing, so it is no steeper than a full-swing ramp of its length: the "
             "safe side for the step and merge rules)")
    return Stimulus(kind="pwl", edges=edges, pwl=Pwl(tuple(pts_t), tuple(pts_v)), ramp_s=ramp,
                    edge_10_90_s=None, stop_s=stop, initial_level_fraction_of_swing=vs[0],
                    assumptions=notes, warnings=warnings)


def _pwl_edges(ts: Sequence[float], vs: Sequence[float]) -> Optional[Tuple[Tuple[float, str], ...]]:
    """Edges of a pwl made only of flat stretches at 0 or 1 and monotone full-swing transitions, each
    starting at the last point still at the old level; None otherwise."""
    if vs[0] not in (0.0, 1.0):
        return None
    edges = []
    k, n = 0, len(vs)
    while k < n - 1:
        here = vs[k]
        if here not in (0.0, 1.0):
            return None
        there = vs[k + 1]
        if there == here:
            k += 1
            continue
        sign = 1.0 if here == 0.0 else -1.0
        j = k + 1
        while j < n and vs[j] not in (0.0, 1.0):
            if j + 1 >= n or sign * (vs[j + 1] - vs[j]) <= 0 or sign * (vs[j] - vs[j - 1]) <= 0:
                return None
            j += 1
        if j >= n or vs[j] == here:
            return None
        edges.append((ts[k], "rising" if sign > 0 else "falling"))
        k = j
    return tuple(edges)


# ----------------------------------------------------------------------- a line of a coupled group (0.7.0)

#: When an IBIS driver that holds its level would switch (s): after the end of any run.
HOLD_EDGE_S = 1e-3


def complement(stimulus: Stimulus) -> Stimulus:
    """The stimulus inverted: the same edge times with the other direction, every level 1 less it (the
    drive of a pair's N line from P's)."""
    flip = {"rising": "falling", "falling": "rising"}
    s, wave = stimulus, stimulus.pwl
    return replace(
        s, edges=None if s.edges is None else tuple((t, flip[d]) for t, d in s.edges),
        pwl=Pwl(wave.times_s, tuple(1.0 - v for v in wave.levels)),
        initial_level_fraction_of_swing=1.0 - s.initial_level_fraction_of_swing,
        bits=None if s.bits is None else tuple(1 - b for b in s.bits),
        inverted=None if s.inverted is None else not s.inverted,
        polarity_text=None if s.polarity_text is None else f"the complement of: {s.polarity_text}",
        assumptions=s.assumptions + ("inverted: every level and edge is the complement",))


def delayed(stimulus: Stimulus, delay_s: float) -> Stimulus:
    """The stimulus ``delay_s`` later: every edge and point moved, the start level held before them."""
    d = _number("delay_s", delay_s, nonneg=True)
    if d == 0.0:
        return stimulus
    s, wave = stimulus, stimulus.pwl
    times, levels = tuple(t + d for t in wave.times_s), wave.levels
    return replace(s, edges=None if s.edges is None else tuple((t + d, e) for t, e in s.edges),
                   pwl=Pwl((0.0, *times), (levels[0], *levels)), stop_s=s.stop_s + d,
                   assumptions=s.assumptions + (f"launched {d:.6g} s later",))


def hold(level: str, stop_s: float) -> Stimulus:
    """A driver that holds ``level`` ("low" or "high") for the whole run: no edge."""
    if level not in ("low", "high"):
        raise StimulusError(f"a held level is low or high, got {level!r}")
    stop, x = _number("stop_s", stop_s, positive=True), 1.0 if level == "high" else 0.0
    return Stimulus(kind="hold", edges=(), pwl=Pwl((0.0, stop), (x, x)), ramp_s=None, edge_10_90_s=None,
                    stop_s=stop, initial_level_fraction_of_swing=x,
                    assumptions=(f"held {level} by the driver's own model for the whole run",))


def driver_edges(stimulus: Stimulus) -> Tuple[Tuple[float, str], ...]:
    """The edges an IBIS driver model takes for ``stimulus``: its own; for a held level (which the model
    has no form for) the one edge that would leave it, at :data:`HOLD_EDGE_S`."""
    if stimulus.kind == "hold":
        return ((HOLD_EDGE_S, "falling" if stimulus.initial_level_fraction_of_swing else "rising"),)
    return stimulus.edges


# ------------------------------------------------------------------------------- project key form

def build_stimulus(spec, *, edge_10_90_s: Optional[float] = None,
                   ramp_0_100_s: Optional[float] = None) -> Stimulus:
    """A :class:`Stimulus` from the project's stimulus (Step C fix wave I1: ONE schema): ``spec`` is
    the mapping the project file holds (kind plus that kind's keys, ``coppernicus.project``'s
    ``SI_STIMULUS_KINDS``) or the loaded ``SiStimulus``; it is checked by the loader's own validator
    (``check_si_stimulus``), so a key or value the project refuses is refused here with the same
    words. The driver's edge is given beside it: ``edge_10_90_s`` for a simplified driver, or
    ``ramp_0_100_s`` (the 0-100 % ramp of an IBIS driver's model, ``extract.ramp_time_0_100_s``);
    one of the two for every kind but ``pwl``, never both. A ``pwl`` carries its own ramps (a given
    edge is not used, and said). Raises :class:`StimulusError`."""
    try:
        st = check_si_stimulus(spec)
    except ValueError as e:
        raise StimulusError(str(e)) from None
    notes: List[str] = ["stimulus from the project's keys (one schema with the project file)"]
    if st.kind == "pwl":
        if edge_10_90_s is not None or ramp_0_100_s is not None:
            notes.append("the driver's edge is not used: a pwl carries its own ramps")
        s = pwl(times_s=st.times_s, values=st.values_fraction, stop_s=st.stop_s)
        return Stimulus(**{**s.__dict__, "assumptions": tuple(notes) + s.assumptions})
    if edge_10_90_s is not None and ramp_0_100_s is not None:
        raise StimulusError("give the driver's edge as edge_10_90_s (a simplified driver) or ramp_0_100_s "
                            "(an IBIS driver's model), not both")
    if edge_10_90_s is None and ramp_0_100_s is None:
        raise StimulusError(f"a {st.kind} stimulus needs the driver's edge: edge_10_90_s (a simplified "
                            "driver's) or ramp_0_100_s (the 0-100 % ramp of an IBIS driver's model)")
    if ramp_0_100_s is not None:
        ramp = _number("ramp_0_100_s", ramp_0_100_s, positive=True)
        edge = ramp / RAMP_PER_10_90
        notes.append(f"edge from the IBIS driver's model: 0-100 % ramp {ramp!r} s (edge_10_90_s = 0.8 x "
                     "ramp); the ramp-overlap check runs with it")
    else:
        edge = edge_10_90_s
        notes.append(f"edge from the simplified driver: edge_10_90_s {edge_10_90_s!r} s")
    if st.kind == "step":
        s = step(edge_10_90_s=edge, stop_s=st.stop_s, t0_s=st.delay_s)
    elif st.kind == "pulse":
        s = pulse(width_s=st.width_s, edge_10_90_s=edge, delay_s=st.delay_s, stop_s=st.stop_s)
    elif st.kind == "clock":
        notes.append(f"duty {st.duty!r}" + (" (the project's default when not written)"
                                            if st.duty == SiStimulus("clock").duty else ""))
        s = clock(frequency_hz=st.frequency_hz, duty=st.duty, periods=st.periods, edge_10_90_s=edge,
                  delay_s=st.delay_s, stop_s=st.stop_s)
    elif st.kind == "sequence":
        s = sequence(bits=tuple(int(b) for b in st.bits), ui_s=st.ui_s, edge_10_90_s=edge,
                     delay_s=st.delay_s, stop_s=st.stop_s)
    else:
        notes.append(f"seed {st.seed!r}" + (" (the project's default when not written)"
                                            if st.seed == SiStimulus("prbs").seed else "")
                     + "; polarity: the order's default (the project has no key for it)")
        s = prbs(order=st.order, seed=st.seed, bits=st.bit_count, ui_s=st.ui_s, edge_10_90_s=edge,
                 delay_s=st.delay_s, stop_s=st.stop_s)
    return Stimulus(**{**s.__dict__, "assumptions": tuple(notes) + s.assumptions})
