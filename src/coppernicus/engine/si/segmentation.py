"""What the accuracy target's cells change in the waveforms of the channel as it is built (0.6.2).

At the accuracy target a cell stands for several pieces of line of slightly different impedance: the
circuit has one line per cell, with the pieces' L and C summed. The extraction's first-order term 2·B
(:func:`coppernicus.engine.si.extract._extract_cells`) counts one passage of the edge. The distortion comes
back from the channel's ends: a source of resistance Rs sends back |Rs − Z0|/(Rs + Z0) of it at every round
trip, a driver's die capacitance and package more than its resistance says, and so do the arms of a
branched net and the next edges of a fast stimulus. No closed form in Rs alone covers these, so
:func:`cells_change` computes the change on the built circuit itself, with its lines and with each line that
stands for a cell replaced by the cell's pieces.

Method. The circuit is linear but for the buffers' tables, so the difference of the two responses is
taken in the Laplace domain, s = σ + jω: nodal admittances (a line of delay τ and impedance Z:
coth(sτ)/Z on the diagonal, −1/(Z sinh(sτ)) between its ends; the pieces of a line: the same two-port from
the product of their chain matrices), the nodes eliminated in order of least degree, all frequencies at
once; the driver's voltage is the unit ramp of 0-100 % time t_r; back in time by an FFT along σ > 0 (σ damps
what would wrap round the window), then one response per edge of the stimulus is added with its size. No time
step and no convergence to judge, and a small fraction of the transient's time.

Approximations, declared: an IBIS driver is a resistance to its rails, taken at its lowest (the steepest slope
of its tables inside the rails) and at its chord at half the swing (an ECL output's: its mean slope over the
current it conducts), the larger change kept (its switching is not followed); clamps are open (they only
absorb); a non-uniform piece is two halves, its measured variation either side of its mean, higher
first and lower first, the larger change kept; a line that also holds merged neighbours takes its own
cell's pieces, stretched over it. The caller doubles the result for these (:data:`MARGIN`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from coppernicus.engine.si.circuit import (
    GROUND,
    Capacitor,
    Circuit,
    Dc,
    Inductor,
    Resistor,
    TableConductance,
    TLine,
    VoltageSource,
)

#: The stated waveform term is at least this many times the computed change (module docstring,
#: "Approximations").
MARGIN = 2.0
#: Samples per ramp t_r. The change is made of pulses about two cells long, a fifth of t_r at most and often
#: far less: at 40 samples a peak was read up to 49 % low, at 200 at most 9 % (random chains of 20 pieces) and
#: 25 % for a clock at the line's resonance, whose edges add up. The most of the two that MAX_SAMPLES holds.
SAMPLES_PER_RAMP = (200, 800)
#: The most samples of one response: past it the window is cut (the stimulus' edges still all count).
MAX_SAMPLES = 2 ** 16
#: The range below its supply that an ECL output's tables cover (V; IBIS 8.0 section 9: "Vcc to Vcc - 2.2 V").
ECL_SPAN_V = 2.2
#: Frequencies solved at once (memory).
_CHUNK = 4096
#: e^(σ × the FFT's period): what is left of the response after one period wraps round this much smaller.
_WRAP = 1e6

#: The pieces of one line, in order from its first node: (delay over the line's, impedance over the line's)
Pieces = Tuple[Tuple[float, float], ...]


@dataclass(frozen=True)
class _Linear:
    """The circuit for small signals: two-terminal admittances, lines, the nodes at a fixed voltage (0 for a
    rail, 1 for the driver's source)."""
    branches: Tuple[Tuple[str, str, Callable[[np.ndarray], np.ndarray]], ...]
    lines: Tuple[TLine, ...]
    held: Dict[str, float]


def cell_pieces(profile: Sequence[tuple], variation_pct: Sequence[Optional[float]], cell: int,
                sign: float = 1.0) -> Pieces:
    """The pieces of ``cell`` from an extraction's ``target`` profile ((cell, start_mm, end_mm, Z, delay per
    metre) per piece) and the pieces' variation: their delays and impedances over the cell's own (L and C
    summed: its delay √(LC) is a little more than its pieces' together, a second-order part of what the cell
    changes). A piece that varies by v % is two halves, v/2 % either side of its mean, of the same L and C:
    the first the higher at ``sign`` 1, the lower at −1."""
    rows = [(p, v or 0.0) for p, v in zip(profile, variation_pct) if p[0] == cell]
    ls = math.fsum(z * d * (b - a) for (_, a, b, z, d), _ in rows)
    cs = math.fsum(d / z * (b - a) for (_, a, b, z, d), _ in rows)
    if not (ls > 0.0 and cs > 0.0):
        return ()
    z_bar, tau, out = math.sqrt(ls / cs), math.sqrt(ls * cs), []
    for (_, a, b, z, d), v in rows:
        share, x = d * (b - a) / tau, 0.005 * v * sign
        if x:
            half = 0.5 * share / math.cosh(x)
            out += [(half, z / z_bar * math.exp(x)), (half, z / z_bar * math.exp(-x))]
        else:
            out.append((share, z / z_bar))
    return tuple(out) if len(out) > 1 else ()


def line_pieces(pieces: Pieces, n: int) -> List[Pieces]:
    """``pieces`` cut into the ``n`` equal lines the builder makes of one cell (its R_dc subsections)."""
    whole = math.fsum(share for share, _ in pieces)
    out: List[Pieces] = []
    for k in range(n):
        lo, hi, at, mine = whole * k / n, whole * (k + 1) / n, 0.0, []
        for share, z in pieces:
            part = min(hi, at + share) - max(lo, at)
            if part > 1e-12:
                mine.append((part * n, z))
            at += share
        out.append(tuple(mine))
    return out


def _driver_conductances(circuit: Circuit, held: Mapping[str, float]) -> List[Tuple[str, float]]:
    """The (die node, conductance) stand-ins of an IBIS driver's switched tables: the steepest slope inside
    the rails and the smallest chord at half the swing; empty for a driver without tables. An ECL output's
    two tables both go from the supply to the die: the steepest slope over the 2.2 V below it
    (:data:`ECL_SPAN_V`) and the smallest mean slope of a table there from a tenth of its current on."""
    from coppernicus.engine.si.solve import _max_slope_in
    levels = {GROUND: 0.0, **{e.p: float(e.wave.level) for e in circuit.elements
                              if isinstance(e, VoltageSource) and isinstance(e.wave, Dc) and e.n == GROUND}}
    tables = [e for e in circuit.elements if isinstance(e, TableConductance) and e.k is not None]
    rails = [levels[n] for e in tables for n in (e.a, e.b) if n in levels]
    if len(tables) == 2 and tables[0].b == tables[1].b:      # both from a supply into the die: ECL
        return _ecl_conductances(tables)
    if not rails or max(rails) <= min(rails):
        return []
    v_lo, v_hi = min(rails), max(rails)
    steep, chord, die = 0.0, math.inf, None
    for e in tables:
        sign, rail, node = (1.0, e.b, e.a) if e.b in levels else (-1.0, e.a, e.b)
        die = node
        ends = sorted((sign * (v_lo - levels[rail]), sign * (v_hi - levels[rail])))
        v, i = np.asarray(e.v_points_v), np.asarray(e.i_points_a)
        steep = max(steep, _max_slope_in(v, i, *ends))
        half = 0.5 * max(ends, key=abs)
        chord = min(chord, abs(float(np.interp(half, v, i)) / half))
    if die is None or not steep > 0.0:
        return []
    return list(dict.fromkeys([(die, steep), (die, chord)])) if 0.0 < chord < math.inf else [(die, steep)]


def _ecl_conductances(tables: Sequence[TableConductance]) -> List[Tuple[str, float]]:
    """:func:`_driver_conductances` of an ECL output: V = rail - die, the current positive into the die."""
    from coppernicus.engine.si.solve import _max_slope_in
    steep, mean = 0.0, math.inf
    for e in tables:
        v, i = np.asarray(e.v_points_v), np.asarray(e.i_points_a)
        steep = max(steep, _max_slope_in(v, i, 0.0, ECL_SPAN_V))
        x = np.linspace(0.0, ECL_SPAN_V, 221)
        y = np.interp(x, v, i)
        on = np.flatnonzero(y >= 0.1 * y[-1])
        if y[-1] > 0.0 and on[0] < len(x) - 1:
            mean = min(mean, float((y[-1] - y[on[0]]) / (x[-1] - x[on[0]])))
    if not steep > 0.0:
        return []
    die = tables[0].b
    return [(die, steep), (die, mean)] if 0.0 < mean < math.inf else [(die, steep)]


def _linear(circuit: Circuit, driver: Optional[Tuple[str, float]]) -> _Linear:
    held: Dict[str, float] = {GROUND: 0.0}
    for e in circuit.elements:
        if isinstance(e, VoltageSource):
            held[e.p if e.n == GROUND else e.n] = 0.0 if isinstance(e.wave, Dc) else 1.0
    branches: list = []
    lines: List[TLine] = []
    for e in circuit.elements:
        if isinstance(e, Resistor):
            branches.append((e.a, e.b, lambda s, g=1.0 / e.r_ohm: np.full(s.shape, g, dtype=complex)))
        elif isinstance(e, Capacitor):
            branches.append((e.a, e.b, lambda s, c=e.c_f: s * c))
        elif isinstance(e, Inductor):
            branches.append((e.a, e.b, lambda s, x=e.l_h: 1.0 / (s * x)))
        elif isinstance(e, TLine):
            lines.append(e)
    if driver is not None:
        held["\0drive"] = 1.0
        branches.append((driver[0], "\0drive",
                         lambda s, g=driver[1]: np.full(s.shape, g, dtype=complex)))
    return _Linear(tuple(branches), tuple(lines), held)


def _two_port(s: np.ndarray, line: TLine, pieces: Pieces) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(y11, y22, y12) of ``line``, or of its ``pieces`` when it has any."""
    a = d = None
    b = c = None
    for share, ratio in pieces or ((1.0, 1.0),):
        z, th = line.z0_ohm * ratio, s * (line.delay_s * share)
        # cosh and sinh over e^θ: a long line at a large σ never overflows; the common factor cancels in y11
        # and y22 and is put back in y12
        e2 = np.exp(-2.0 * th)
        ch, sh = 0.5 * (1.0 + e2), 0.5 * (1.0 - e2)
        if a is None:
            a, b, c, d = ch, z * sh, sh / z, ch
        else:
            a, b, c, d = a * ch + b * sh / z, a * z * sh + b * ch, c * ch + d * sh / z, c * z * sh + d * ch
    total = math.fsum(share for share, _ in pieces) if pieces else 1.0
    return d / b, a / b, -np.exp(-s * (line.delay_s * total)) / b


def _transfer(net: _Linear, s: np.ndarray, pieces: Mapping[str, Pieces],
              probes: Sequence[str]) -> Dict[str, np.ndarray]:
    """V(probe)/V(driver's source) at every ``s``: the nodal equations, one node eliminated at a time."""
    diag: Dict[str, np.ndarray] = {}
    off: Dict[str, Dict[str, np.ndarray]] = {}
    rhs: Dict[str, np.ndarray] = {}
    zero = np.zeros(s.shape, dtype=complex)

    def stamp(a: str, b: str, ya, yb, yab) -> None:
        for n, y in ((a, ya), (b, yb)):
            if n not in net.held:
                diag[n] = diag.get(n, zero) + y
                off.setdefault(n, {})
                rhs.setdefault(n, zero)
        if a in net.held and b in net.held:
            return
        if a in net.held or b in net.held:
            free, fixed = (b, a) if a in net.held else (a, b)
            if net.held[fixed]:
                rhs[free] = rhs[free] - yab * net.held[fixed]
            return
        off[a][b] = off[a].get(b, zero) + yab
        off[b][a] = off[a][b]
    for a, b, y_of in net.branches:
        if a != b:
            y = y_of(s)
            stamp(a, b, y, y, -y)
    for e in net.lines:
        stamp(e.p1, e.p2, *_two_port(s, e, pieces.get(e.name, ())))
    order: list = []
    left = set(diag)
    while left:
        p = min(left, key=lambda n: (len(off[n]), n))
        left.discard(p)
        row = off.pop(p)
        for n in row:
            del off[n][p]
        names = list(row)
        for i, n in enumerate(names):
            f = row[n] / diag[p]
            diag[n] = diag[n] - f * row[n]
            rhs[n] = rhs[n] - f * rhs[p]
            for m in names[i + 1:]:
                off[n][m] = off[n].get(m, zero) - f * row[m]
                off[m][n] = off[n][m]
        order.append((p, row))
    v: Dict[str, np.ndarray] = {}
    for p, row in reversed(order):
        acc = rhs[p]
        for n, y in row.items():
            acc = acc - y * v[n]
        v[p] = acc / diag[p]
    return {n: v[n] for n in probes if n in v}


def cells_change(circuit: Circuit, pieces: Sequence[Mapping[str, Pieces]], probes: Sequence[str], *,
                 t_r_s: float, stop_s: float, steps: Sequence[Tuple[float, float]] = ((0.0, 1.0),),
                 cancel: Optional[Callable[[], bool]] = None) -> float:
    """The largest change of the voltage at ``probes`` (a fraction of the driver's swing) when each line
    of ``circuit`` named in one of ``pieces`` is replaced by its pieces there (module docstring), the
    largest over ``pieces`` (:func:`built_pieces`: the same line in two ways). ``t_r_s``: the edge's
    0-100 % ramp; ``stop_s``: the window, from the first edge (each edge's own response is followed for at
    most :data:`MAX_SAMPLES`); ``steps``: the stimulus' (time, level change in fractions of the swing), in
    order (:func:`stimulus_steps`), each taken as one ramp of ``t_r_s``. 0 when no line has pieces; NaN when
    the circuit has no answer: not a number to pass on."""
    if not any(any(way.values()) for way in pieces) or not len(steps):
        return 0.0
    if not (t_r_s > 0.0 and stop_s > 0.0):
        raise ValueError(f"t_r_s and stop_s must be positive, not {t_r_s!r}, {stop_s!r}")
    at = _grid(t_r_s, stop_s, steps)
    s = at.s
    held = _linear(circuit, None).held
    worst = 0.0
    for driver in _driver_conductances(circuit, held) or [None]:
        net = _linear(circuit, driver)
        spectra: Dict[Tuple[int, str], List[np.ndarray]] = {}
        for lo in range(0, len(s), _CHUNK):
            if cancel is not None and cancel():
                from coppernicus.engine.solve import Cancelled
                raise Cancelled("the cells' waveform change was cancelled")
            part = s[lo:lo + _CHUNK]
            with np.errstate(all="ignore"):
                one = _transfer(net, part, {}, probes)
                for k, way in enumerate(pieces):
                    other = _transfer(net, part, way, probes)
                    for p in one:
                        spectra.setdefault((k, p), []).append(one[p] - other[p])
        for got in spectra.values():
            change = at.largest(np.concatenate(got))
            if not math.isfinite(change):
                return math.nan
            worst = max(worst, change)
    return worst


def circuits_change(circuit: Circuit, nodes: Sequence[str], others: Sequence[Tuple[Circuit, Sequence[str]]],
                    *, t_r_s: float, stop_s: float, steps: Sequence[Tuple[float, float]],
                    cancel: Optional[Callable[[], bool]] = None) -> float:
    """The largest change of the voltage at ``nodes`` (a fraction of the driver's swing) from ``circuit`` to
    each of ``others``: the same channel built with other lines, and the nodes that stand for ``nodes``
    there, in the same order. The method and the other arguments are :func:`cells_change`'s; NaN when a
    circuit has no answer."""
    at = _grid(t_r_s, stop_s, steps)

    def spectra(c: Circuit, probes: Sequence[str]) -> List[List[Optional[np.ndarray]]]:
        """V(probe)/V(source) for each stand-in of the driver; None: a node at a fixed voltage."""
        out = []
        for driver in _driver_conductances(c, _linear(c, None).held) or [None]:
            net = _linear(c, driver)
            parts = []
            for lo in range(0, len(at.s), _CHUNK):
                if cancel is not None and cancel():
                    from coppernicus.engine.solve import Cancelled
                    raise Cancelled("the waveform change of a line's arcs was cancelled")
                with np.errstate(all="ignore"):
                    parts.append(_transfer(net, at.s[lo:lo + _CHUNK], {}, tuple(dict.fromkeys(probes))))
            out.append([None if p in net.held else np.concatenate([q[p] for q in parts]) if p in parts[0]
                        else np.full(at.s.shape, math.nan) for p in probes])
        return out
    base, worst = spectra(circuit, nodes), 0.0
    for other, there in others:
        moved = spectra(other, there)
        if len(moved) != len(base):
            return math.nan
        for a, b in (ab for x, y in zip(base, moved) for ab in zip(x, y, strict=True)):
            if a is None and b is None:
                continue
            change = math.nan if a is None or b is None else at.largest(a - b)
            if not math.isfinite(change):
                return math.nan
            worst = max(worst, change)
    return worst


@dataclass(frozen=True)
class _Grid:
    """The frequencies ``s`` a response is solved at, and the way back to the time window: the ramp's
    transform, the damping, the samples ``n`` of one response and ``keep`` of the window, the stimulus'
    edges."""
    s: np.ndarray
    ramp: np.ndarray
    damp: np.ndarray
    n: int
    keep: int
    starts: np.ndarray
    sizes: np.ndarray

    def largest(self, transfer: np.ndarray) -> float:
        """The largest |voltage| in the window of the stimulus through ``transfer`` (its values at ``s``)."""
        single = np.fft.irfft(transfer * self.ramp, 2 * self.n)[:self.n] * self.damp
        return _superposed(single[:self.keep], self.starts, self.sizes, self.keep)


def _grid(t_r_s: float, stop_s: float, steps: Sequence[Tuple[float, float]]) -> _Grid:
    per = min(max(MAX_SAMPLES * t_r_s / stop_s, SAMPLES_PER_RAMP[0]), SAMPLES_PER_RAMP[1])
    dt = t_r_s / per
    keep = int(math.ceil(stop_s / dt)) + 1                   # the window's samples
    n = min(MAX_SAMPLES, max(int(4 * per), keep))
    n = 2 ** int(math.ceil(math.log2(n)))                    # samples kept; the FFT's period is twice that
    period = 2 * n * dt
    sigma = math.log(_WRAP) / period
    s = sigma + 2j * math.pi * np.arange(n + 1) / period
    return _Grid(s, -np.expm1(-s * t_r_s) / (s * s * t_r_s), np.exp(sigma * dt * np.arange(n)) / dt, n, keep,
                 np.array([(t - steps[0][0]) / dt for t, _ in steps]), np.array([size for _, size in steps]))


def stimulus_steps(pwl) -> List[Tuple[float, float]]:
    """The (start time, level change) of each level-changing segment of a stimulus' ``pwl`` (levels in
    fractions of the swing)."""
    t, v = pwl.times_s, pwl.levels
    return [(t[k], v[k + 1] - v[k]) for k in range(len(t) - 1) if v[k + 1] != v[k]]


def built_pieces(sections: Sequence[object], targets: Sequence[Optional[Mapping]]
                 ) -> Tuple[Dict[str, Pieces], ...]:
    """What :func:`cells_change` takes for a built channel: TLine name -> the pieces it stands for, once with
    every varying piece's higher half first and once with its lower one (the profile does not say which; one
    alone could cancel part of what the cell's own pieces change). From a built channel's ``sections``
    (:class:`coppernicus.engine.si.build.SectionModel`) and the ``target`` of each of its paths' extractions
    (None, or a fallback to the quick level: no cells)."""
    out: Tuple[Dict[str, Pieces], ...] = ({}, {})
    for m in sections:
        target = targets[m.path]                                               # type: ignore[attr-defined]
        if not target or "profile_variation_pct" not in target or m.segment < 0:  # type: ignore[attr-defined]
            continue
        lines = [e for e in m.elements if e.startswith("line:")]               # type: ignore[attr-defined]
        if lines:
            for one, sign in zip(out, (1.0, -1.0)):
                whole = cell_pieces(target["profile"], target["profile_variation_pct"],
                                    m.segment, sign)                           # type: ignore[attr-defined]
                one.update(zip(lines, line_pieces(whole, len(lines))))
    return out if out[0] != out[1] else out[:1]


def _superposed(single: np.ndarray, starts: np.ndarray, sizes: np.ndarray, length: int) -> float:
    """The largest |value|, over the first ``length`` samples, of one edge's response repeated at ``starts``
    (samples, a start between two of them shared between both), each times its ``sizes`` entry."""
    if len(starts) == 1:
        return float(np.abs(single).max() * abs(sizes[0]))
    first = np.floor(starts).astype(int)
    impulses = np.zeros(length)
    for at, part in ((first, 1.0 - (starts - first)), (first + 1, starts - first)):
        inside = at < length
        np.add.at(impulses, at[inside], (sizes * part)[inside])
    size = 2 ** int(math.ceil(math.log2(length + len(single))))
    total = np.fft.irfft(np.fft.rfft(impulses, size) * np.fft.rfft(single, size), size)[:length]
    return float(np.abs(total).max())
