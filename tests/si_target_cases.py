"""The synthetic boards the accuracy target's stated errors are checked on, shared by tests/test_si_target.py
(a few of them) and tools/bench/si_target_coverage.py (all of them). Not a test module."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, NamedTuple, Optional

import shapely
from shapely.geometry import Point, Polygon, box

from coppernicus.engine import synthetic as S

U = (("U1", "1"), ("U2", "1"))
REFS = ("GND",)


@dataclass(frozen=True)
class Case:
    make: Callable
    window_mm: Optional[float] = None        # si.options.window_mm (None: the layer's default)
    net: str = "SIG"
    ends: tuple = U
    refs: tuple = REFS
    thick: Optional[tuple] = None


def _line(name: str, plane=(-5.0, -30.0, 45.0, 30.0), layer: int = S.F, width: Optional[float] = None):
    """A straight 40 mm line with its two pads on ``layer`` over ``plane`` (In2.Cu: between two)."""
    b = S.SyntheticBoard(name, S.si_stackup())
    for ref, x in (("U1", 0.0), ("U2", 40.0)):
        b.square_pad(ref, "1", "SIG", x, 0.0, S.SiLine.PAD, layers=(layer,))
    width = width or (S.SiLine.W if layer == S.F else S.SiLine.W_INNER)
    b.track("SIG", layer, width, (0.0, 0.0), (40.0, 0.0))
    if plane is not None:
        for other in ((S.IN1,) if layer == S.F else (S.IN1, S.B)):
            S._si_plane(b, other, plane)
    return b


def one_end_board(y0: float, y1: float, far: Optional[float] = None, g0: float = 0.35, g1: float = 0.95):
    """A line whose x = 5..35 mm is one section that varies along it, and whose window grows for copper near
    one end only: a GND pour below the line whose edge runs from ``g0`` to ``g1`` (Z0 varies, so the section
    is cut into several pieces and cells), and above it another net's copper from ``y0`` (the near end) to
    ``y1``: a track, or with ``far`` a pour from there to ``far``."""
    b = _line("si_one_end")
    b.zone("GND", S.F, Polygon([(5, -g0), (35, -g1), (35, -20), (5, -20)]))
    if far is None:
        b.track("NB", S.F, 0.15, (5.0, y0), (35.0, y1))
    else:
        b.zone("NB", S.F, Polygon([(5, y0), (35, y1), (35, far), (5, far)]))
    return b.snapshot()


def weak_reference_board(y0: float = 7.0, y1: float = 13.5):
    """A line without a plane: its reference is a thin GND track that diverges from it (1 to 2.5 mm), and a
    GND pour lies beyond the default window, inside the doubled one at one end only (its edge from ``y0``
    to ``y1``): the doubled window's side wall is reached there, and the whole section's Z0 depends on it."""
    b = _line("si_weak_reference", plane=None)
    b.track("GND", S.F, 0.3, (0.0, -1.0), (40.0, -2.5))
    b.zone("GND", S.F, Polygon([(0, y0), (40, y1), (40, 40), (0, 40)]))
    return b.snapshot()


def far_start_board(x0: float = 28.0):
    """A line without a plane beside a parallel GND track (one uniform section), with a GND pour beyond the
    default window that starts at ``x0``, past the section's middle: only the walk at the doubled window sees
    it."""
    b = _line("si_far_start", plane=None)
    b.track("GND", S.F, 0.3, (0.0, -1.5), (40.0, -1.5))
    b.zone("GND", S.F, Polygon([(x0, 7), (45, 7), (45, 40), (x0, 40)]))
    return b.snapshot()


def one_end_cases():
    """Sections whose window grows for copper at one of their ends only."""
    return {
        "one_end_track_1mm": Case(lambda: one_end_board(1.2, 3.5), 1.0),
        "one_end_track_0.7mm": Case(lambda: one_end_board(0.9, 3.5, g1=0.65), 0.7),
        "one_end_pour_1mm": Case(lambda: one_end_board(1.1, 3.5, far=20.0), 1.0),
        "one_end_pour_default": Case(lambda: one_end_board(0.5, 5.5, far=20.0)),
        "weak_reference": Case(weak_reference_board),
        "far_start": Case(far_start_board),
    }


# A run of features close together (a cell of more than 3 pieces: its representatives are solved) and then
# single ones between long uniform stretches (short cells, which take the run's calibration)
RUN_THEN_SINGLE = (4.0, 5.1, 6.2, 7.3, 8.4, 13.0, 17.0, 21.0, 25.0, 29.0, 33.0)


def holes_board(offsets, radius: float = 0.5, gap: Optional[float] = None, layer: int = S.F):
    """A line beside round clearance holes in its plane, at :data:`RUN_THEN_SINGLE` along it, their centres
    ``offsets`` mm (used in turn) from its centre-line (sign: the side). ``gap``: a GND pour this far from
    the line on both sides on its own layer."""
    b = _line("si_holes", plane=None, layer=layer)
    holes = [Point(x, offsets[i % len(offsets)]).buffer(radius, quad_segs=16)
             for i, x in enumerate(RUN_THEN_SINGLE)]
    b.zone("GND", S.IN1, box(-5, -30, 45, 30).difference(shapely.union_all(holes)))
    if layer != S.F:
        S._si_plane(b, S.B, (-5, -30, 45, 30))
    if gap is not None:
        for lo, hi in ((-30.0, -gap), (gap, 30.0)):
            b.zone("GND", layer, box(-1.0, lo, 41.0, hi))
    return b.snapshot()


def fingers_board(gaps, length: float = 0.6, slant: float = 0.3, layer: int = S.F, pitch: float = 4.0):
    """A line over a plane passing GND copper on its own layer, one finger every ``pitch`` mm: ``length`` mm
    along the line, its edge ``gaps`` mm from the line's (sign: the side), ``slant`` mm further at one end."""
    b = _line("si_fingers", layer=layer)
    half = (S.SiLine.W if layer == S.F else S.SiLine.W_INNER) / 2
    for i, g in enumerate(gaps):
        x, side, d = 4.0 + pitch * i, 1.0 if g > 0 else -1.0, half + abs(g)
        b.zone("GND", layer, Polygon([(x, side * d), (x + length, side * (d + slant)),
                                      (x + length, side * 8.0), (x, side * 8.0)]))
    return b.snapshot()


def pinch_board(gap: float, sides=(1.0, -1.0), net: str = "GND", length: float = 25.0):
    """A line over a plane beside a GND pour that comes to 0.35 to 0.6 mm (x = 1..11, one side), then beside
    copper of ``net`` at ``gap`` mm for ``length`` mm on ``sides``: GND 3 mm wide, another net 0.2 mm."""
    b, half = _line("si_pinch"), S.SiLine.W / 2
    b.zone("GND", S.F, Polygon([(1, half + 0.6), (3, half + 0.35), (5, half + 0.6), (7, half + 0.4),
                                (9, half + 0.6), (11, half + 0.35), (11, 8), (1, 8)]))
    for k, side in enumerate(sides):
        a, c = side * (half + gap), side * (half + gap + (3.0 if net == "GND" else 0.2))
        b.zone(net if net == "GND" else f"{net}{k}", S.F, box(14, min(a, c), 14 + length, max(a, c)))
    return b.snapshot()


def notches_board(depths, width: float = 1.0):
    """A line over a plane whose edge runs 1.5 mm beside it, with V-shaped notches at :data:`RUN_THEN_SINGLE`
    along it, ``depths`` mm deep (used in turn) towards and under the line, ``width`` mm wide."""
    b = _line("si_notches", plane=None)
    plane = box(-5, -30, 45, 1.5)
    for i, x in enumerate(RUN_THEN_SINGLE):
        d = depths[i % len(depths)]
        plane = plane.difference(Polygon([(x, 1.6), (x + width, 1.6), (x + width / 2, 1.5 - d)]))
    b.zone("GND", S.IN1, plane)
    return b.snapshot()


def tight_board(gap: float, length: float = 25.0, sides=(1, -1), net: str = "GND", layer: int = S.F,
                width: Optional[float] = None, ext: float = 3.0, starts=(14.0,), pool_gap: float = 0.35,
                plane: bool = True):
    """A line whose x = 1..11 mm passes a GND pour on one side with an edge that varies from ``pool_gap`` to
    0.25 mm more (cells whose representatives are solved), then, at each of ``starts``, ``length`` mm of
    copper of ``net`` on its own layer, ``gap`` mm from the line on ``sides`` and ``ext`` mm wide: a cell of
    the same layer, width, window and references whose copper is not the first run's."""
    w = width or (S.SiLine.W if layer == S.F else S.SiLine.W_INNER)
    b = _line("si_tight", layer=layer, width=w, plane=(-5.0, -30.0, 45.0, 30.0) if plane else None)
    half, near, far = w / 2, pool_gap, pool_gap + 0.25
    b.zone("GND", layer, Polygon([(1, half + far), (3, half + near), (5, half + far), (7, half + near + 0.05),
                                  (9, half + far), (11, half + near), (11, 8), (1, 8)]))
    if not plane:                                    # its reference everywhere: a pour far on the other side
        b.zone("GND", layer, box(-1.0, -8.0, 41.0, -(half + 3.2)))
    for x in starts:
        for side in sides:
            lo, hi = sorted((side * (half + gap), side * (half + gap + ext)))
            name = net if net == "GND" else f"{net}{x:g}{'L' if side > 0 else 'R'}"
            b.zone(name, layer, box(x, lo, x + length, hi))
    return b.snapshot()


def tight_cases():
    """Cells beside copper closer to the line than the copper of their situation's representatives: one and
    both sides, 0.05 to 0.5 mm, ground and signal, long and short, on several widths, a stripline and a line
    without a plane."""
    pinches = dict(length=0.8, starts=(15.0, 20.0, 25.0, 30.0), ext=0.5)
    out = {f"tight_{g:g}": Case(lambda g=g: tight_board(g)) for g in (0.05, 0.075, 0.09, 0.1, 0.15, 0.3)}
    out.update({f"tight_one_side_{g:g}": Case(lambda g=g: tight_board(g, sides=(1,))) for g in (0.05, 0.1)})
    out.update({f"pinch_{g:g}": Case(lambda g=g: tight_board(g, **pinches)) for g in (0.05, 0.127, 0.5)})
    out.update(
        tight_signal=Case(lambda: tight_board(0.075, net="NB", ext=0.15)),
        pinch_signal=Case(lambda: tight_board(0.05, net="NB", **pinches)),
        tight_narrow=Case(lambda: tight_board(0.075, width=0.15)),
        tight_wide=Case(lambda: tight_board(0.075, width=0.6)),
        tight_stripline=Case(lambda: tight_board(0.05, layer=S.IN2)),
        pinch_stripline=Case(lambda: tight_board(0.1, layer=S.IN2, **pinches)),
        tight_no_plane=Case(lambda: tight_board(0.05, plane=False)))
    return out


def situation_cases():
    """Lines with short cells between long ones, on one layer, width, window and reference set: the cells
    that take their situation's calibration."""
    near, wide = (0.15, -0.2, 0.3, -0.15, 0.4, -0.25, 0.2, -0.3, 0.25), (0.4, -0.5, 0.3, -0.6, 0.45, -0.35)
    return {
        "holes_beside": Case(lambda: holes_board((0.55, -0.6, 0.65, -0.7, 0.75, -0.8))),
        "holes_under": Case(lambda: holes_board((0.0, 0.1, -0.2, 0.3, -0.4), radius=0.35)),
        "holes_coplanar": Case(lambda: holes_board((0.4, -0.5, 0.6, -0.4, 0.5, -0.6), radius=0.45, gap=0.5)),
        "holes_stripline": Case(lambda: holes_board((0.4, -0.5, 0.3, -0.45, 0.2), layer=S.IN2)),
        "fingers": Case(lambda: fingers_board(near)),
        "fingers_wide": Case(lambda: fingers_board(wide, length=1.0, slant=0.6)),
        "fingers_steep": Case(lambda: fingers_board(near, length=0.4, slant=1.0)),
        "fingers_stripline": Case(lambda: fingers_board(near, layer=S.IN2)),
        "notches": Case(lambda: notches_board((1.0, 1.2, 1.4, 1.6, 1.1))),
    }


def standard_cases():
    """The boards of the other levels' evidence, and those whose window grows there."""
    import test_si_extract as TE
    import test_si_sections_batch as TB
    import test_si_sectmerge as TS
    out = {name: Case(make, None, net, ends, refs, thick) for name, make, net, ends, refs, thick in TB.BOARDS}
    out["merge"] = Case(TS.merge_board)
    out.update(neighbour_cut=Case(S.neighbour_board, 0.7), neighbour_beyond=Case(S.neighbour_board, 0.5),
               reference_side_wall=Case(TE._reference_beyond_board, 3.0),
               narrow_probed=Case(TS._narrow_board, 1.0), hold_4x=Case(TS.hold_board))
    return out


def cell_truth(segments, x0, x1):
    """The full level's Z0 and delay of [x0, x1] (its sections' L and C summed), None where not covered."""
    L = C = n = 0.0
    for s in segments:
        a, b = max(x0, s.start_mm), min(x1, s.end_mm)
        if b <= a:
            continue
        e = s.extraction
        if e is None or e.z_line_ohm is None:
            return None
        L += e.z_line_ohm * e.delay_s_per_m * (b - a)
        C += e.delay_s_per_m / e.z_line_ohm * (b - a)
        n += b - a
    if n < 0.999 * (x1 - x0):
        return None
    return (L / C) ** 0.5, (L * C) ** 0.5 / n


def extract(case: Case, cache, settings=None, workers: int = 1, t_r_s=None):
    """One case's line, extracted at ``settings`` (None: the full level)."""
    import test_si_sections_batch as TB

    from coppernicus.engine.si import extract as X
    board, g, na, nb, materials = TB._setup(case.make, case.net, case.ends, case.thick)
    return X.extract_channel(board, g, g.path(na, nb), case.refs, materials, window_mm=case.window_mm,
                             settings=settings, cache=cache, workers=workers, t_r_s=t_r_s)


def full_windows(full, s):
    """The full level's windows over segment ``s``'s span."""
    return {f.window_mm for f in full.segments
            if min(f.end_mm, s.end_mm) - max(f.start_mm, s.start_mm) > 1e-6}


def measured_pct(full, s):
    """Segment ``s``'s measured error against the full level (the larger of Z0's and the delay's, %), None
    where the full level gives no value there."""
    truth, e = cell_truth(full.segments, s.start_mm, s.end_mm), s.extraction
    if truth is None or e is None or e.z_line_ohm is None:
        return None
    return 100 * max(abs(e.z_line_ohm / truth[0] - 1), abs(e.delay_s_per_m / truth[1] - 1))


def lossless_response(profile, t_r, rs, dt=0.5e-12):
    """A trapezoid through ``rs`` into the cascade of lossless lines ``profile`` [(start_mm, end_mm, z_ohm,
    delay_s_per_m)], open at the far end: the far and near voltages (FFT, no time step)."""
    import math

    import numpy as np
    tau = sum(d * (b - a) * 1e-3 for a, b, _, d in profile)
    span = max(40 * tau + 20 * t_r, 20e-9)
    n = int(2 ** math.ceil(math.log2(span / dt)))
    span = n * dt
    w = 2 * np.pi * np.fft.rfftfreq(n, dt)
    t = np.arange(n) * dt
    src = np.fft.rfft(np.interp(t, [0, t_r, span / 2, span / 2 + t_r, span], [0, 1, 1, 0, 0]))
    A, B, C, D = (np.ones_like(w, dtype=complex), np.zeros(w.shape, complex), np.zeros(w.shape, complex),
                  np.ones_like(w, dtype=complex))
    for a, b, z, d in profile:
        th = w * d * (b - a) * 1e-3
        c, s = np.cos(th), 1j * np.sin(th)
        A, B, C, D = A * c + B * s / z, A * z * s + B * c, C * c + D * s / z, C * z * s + D * c
    far = 1.0 / (A + rs * C)
    keep = t < span / 2
    return np.fft.irfft(src * far, n)[keep], np.fft.irfft(src * A * far, n)[keep]


def cells_profile(profile):
    """The pieces' profile averaged per cell (L and C summed), as the built circuit takes it."""
    out = []
    for c in sorted({p[0] for p in profile}):
        ps = [p for p in profile if p[0] == c]
        L = sum(z * d * (b - a) for _, a, b, z, d in ps)
        C = sum(d / z * (b - a) for _, a, b, z, d in ps)
        n = sum(b - a for _, a, b, _, _ in ps)
        out.append((ps[0][1], ps[-1][2], (L / C) ** 0.5, (L * C) ** 0.5 / n))
    return out


# ---------------------------------------------------------------- the cells' waveform term with real ends

class End(NamedTuple):
    """What is at a line's ends: the driver's resistance and, optionally, its die capacitance and package
    inductance, a series resistor at the driver's pad, a load capacitance or resistance, an open stub (Z0,
    delay) at the line's middle, and a clock of so many edges (0: one edge) at the line's own resonance."""
    rs: float
    c_comp: float = 0.0
    l_pkg: float = 0.0
    r_series: float = 0.0
    c_load: float = 0.0
    r_load: float = 0.0
    stub: tuple = ()
    edges: int = 0


ENDS = {
    "5 ohm": End(5.0), "10 ohm": End(10.0), "20 ohm": End(20.0), "50 ohm": End(50.0), "100 ohm": End(100.0),
    "5 ohm, 50 ohm load": End(5.0, r_load=50.0), "10 ohm + 33 ohm series, 4 pF": End(10.0, r_series=33.0,
                                                                                    c_load=4e-12),
    "8 ohm, 6 pF, 4 nH, 4 pF": End(8.0, 6e-12, 4e-9, c_load=4e-12),
    "20 ohm, 5 pF, 3 nH + 22 ohm series, 4 pF": End(20.0, 5e-12, 3e-9, 22.0, 4e-12),
    "10 ohm, stub": End(10.0, stub=(50.0, 0.1e-9)), "10 ohm, 20 edges": End(10.0, edges=20)}


def end_steps(profile, t_r, end: End):
    """The (time, level change) of ``end``'s stimulus: one edge, or a clock whose half period is the line's
    round trip (its quarter-wave resonance), at least t_r."""
    tau = sum(p[-1] * (p[-3] - p[-4]) * 1e-3 for p in profile)
    half = max(2.0 * tau, t_r)
    return [(k * half, (-1.0) ** k) for k in range(max(1, end.edges))]


def end_response(profile, t_r, end: End, stub_at: int, steps, stop):
    """:func:`lossless_response` with ``end`` at the line's ends (``stub_at``: the profile's row the stub is
    before): the voltages at the far end and at the pad (after the package). By chain matrices, from the
    sampled stimulus: independent of coppernicus.engine.si.segmentation."""
    import math

    import numpy as np
    dt = t_r / 400.0
    n = int(2 ** math.ceil(math.log2(2.0 * stop / dt)))
    t = np.arange(n) * dt
    fade = np.exp(-14.0 * t / t[-1])          # a real source times this has no tail to wrap round the period
    w = 2 * np.pi * np.fft.rfftfreq(n, dt) - 14.0j / t[-1]
    src = np.fft.rfft(fade * sum(size * np.clip((t - at) / t_r, 0.0, 1.0) for at, size in steps))
    A = np.ones(w.shape, complex)
    B, C, D = 0 * A, 0 * A, A.copy()

    def series(z):
        nonlocal B, D
        B, D = B + A * z, D + C * z

    def shunt(y):
        nonlocal A, C
        A, C = A + B * y, C + D * y
    shunt(1j * w * end.c_comp)
    series(1j * w * end.l_pkg)
    head = A, B, C, D                                           # the pad's chain from the source's far side
    series(end.r_series)
    for k, (a, b, z, d) in enumerate(profile):
        if end.stub and k == stub_at:
            shunt(1j * np.tan(w * end.stub[1] * (1.0 - 1e-6j)) / end.stub[0])
        th = w * d * (b - a) * 1e-3
        c, s = np.cos(th), 1j * np.sin(th)
        A, B, C, D = A * c + B * s / z, A * z * s + B * c, C * c + D * s / z, C * z * s + D * c
    y_l = 1j * w * end.c_load + (1.0 / end.r_load if end.r_load else 0.0)
    a, c = A + B * y_l, C + D * y_l                            # V1 = a V2, I1 = c V2
    far = 1.0 / (a + end.rs * c)
    keep = t < stop
    pad = far * (head[3] * a - head[1] * c)                     # back through the package (determinant 1)
    return tuple((np.fft.irfft(src * h, n) / fade)[keep] for h in (far, pad))


def end_circuit(cells, end: End, stub_at: int):
    """The same line and ends as a :class:`~coppernicus.engine.si.circuit.Circuit`, one TLine
    ``line:<cell>.0`` per cell, and its two probe nodes."""
    from coppernicus.engine.si.circuit import (
        GROUND,
        Capacitor,
        Circuit,
        Inductor,
        Resistor,
        Step,
        TLine,
        VoltageSource,
    )
    nodes, el = ["src", "die"], [VoltageSource("v", "src", GROUND, Step(0.0, 1.0, 0.0, 1e-9)),
                                 Resistor("rs", "src", "die", end.rs)]
    cur = "die"

    def add(kind, name, value):
        nonlocal cur
        nodes.append(name)
        el.append(kind(f"{name}.e", cur, name, value))
        cur = name
    if end.c_comp:
        el.append(Capacitor("cc", "die", GROUND, end.c_comp))
    if end.l_pkg:
        add(Inductor, "pad", end.l_pkg)
    pad = cur
    if end.r_series:
        add(Resistor, "ser", end.r_series)
    for k, (a, b, z, d) in enumerate(cells):
        if end.stub and k == stub_at:
            nodes.append("stub")
            el.append(TLine("stub.e", cur, "stub", end.stub[0], end.stub[1]))
        nodes.append(f"n{k}")
        el.append(TLine(f"line:{k}.0", cur, f"n{k}", z, d * (b - a) * 1e-3))
        cur = f"n{k}"
    if end.c_load:
        el.append(Capacitor("cl", cur, GROUND, end.c_load))
    if end.r_load:
        el.append(Resistor("rl", cur, GROUND, end.r_load))
    return Circuit(tuple(nodes), tuple(el), (pad, cur)), (pad, cur)


def waveform_terms(target, t_r, end: End):
    """(the measured change of the waveforms from the pieces' profile to the cells', the term ``si solve``
    states for it, the extraction's 2·B), in % of the swing, for a channel extraction's ``target`` between
    ``end``'s ends."""
    import numpy as np

    from coppernicus.engine.si import segmentation as sg
    profile, var = target["profile"], target["profile_variation_pct"]
    cells = cells_profile(profile)
    of = sorted({p[0] for p in profile})
    mid = len(of) // 2                                          # the stub: at the start of the middle cell
    steps = end_steps(profile, t_r, end)
    tau = sum(p[4] * (p[2] - p[1]) * 1e-3 for p in profile)
    stop = steps[-1][0] + max(60.0 * tau, 20.0 * t_r)
    one = end_response([p[1:] for p in profile], t_r, end, next(k for k, p in enumerate(profile)
                                                                if p[0] == of[mid]), steps, stop)
    other = end_response(cells, t_r, end, mid, steps, stop)
    dv = 100.0 * max(float(np.abs(a - b).max()) for a, b in zip(one, other))
    circuit, probes = end_circuit(cells, end, mid)
    pieces = [{f"line:{k}.0": sg.cell_pieces(profile, var, c, sign) for k, c in enumerate(of)}
              for sign in (1.0, -1.0)]
    change = sg.cells_change(circuit, pieces, probes, t_r_s=t_r, stop_s=stop, steps=steps)
    two_b = float(target["waveform_bound_pct_of_swing"])
    return dv, max(two_b, 100.0 * sg.MARGIN * change), two_b
