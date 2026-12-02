"""Closed-form lumped models of PCB discontinuities (spec A2 "Discontinuities", Task 1.6a).

Geometry in mm, results in SI (H, F, ohm, s, Hz). Each model returns plain dataclasses with
its validity limits as data (:class:`ValidityLimit`), the assumptions it rests on, the sources
it follows and one warning text per limit exceeded. A limit's ``provenance`` says where it
comes from: ``"source"`` (stated by the cited source), ``"derived"`` (follows from the
formula's derivation, given in ``basis``) or ``"judgement"`` (Coppernicus's choice, the reason
in ``basis``). Every model is lossless and quasi-static (declared in its assumptions).

Via, a pi model C/2 - L - C/2 (:func:`via_model`)
    L, Johnson & Graham, *High-Speed Digital Design* (Prentice Hall, 1993), ch. 7, formula
    [7.9], p. 259: L = 5.08 h [ln(4h/d) + 1] nH, h the via length and d its diameter in
    inches. 5.08 nH/in is mu0/2pi, so L = (mu0/2pi) h [ln(4h/d) + 1]. Johnson's own reading
    (sigcon.com/Pubs/news/6_04.htm): a coaxial return path at s = 2e*h, ln(4eh/d) =
    ln(2s/d); "a gross approximation that glosses over the position of the returning current".
    C, Johnson & Graham [7.6], p. 257: C = 2 pi eps0 er T D1 / (D2 - D1), T the via length, D1
    the pad and D2 the antipad (clearance) diameter. The expression is taken as reproduced by
    Texas Instruments, *High Speed Analog Design and Application Seminar*, section 5 (lit.
    SLYP173), p. 5-4 (coefficient 0.0555 pF/mm = 2 pi eps0); the book's page was not consulted.
    It is the coaxial capacitance with the pad as inner conductor and ln(D2/D1) linearised;
    Johnson (sigcon.com/Pubs/news/5_9.htm) calls it crude, "within an order of magnitude".
Via stub, an open TL stub (:func:`via_stub`)
    The stub as a coaxial line: barrel inside the antipad wall, Z0 = (eta0/2pi/sqrt(er))
    ln(D/d), delay = l sqrt(er)/c (Johnson's companion worksheet coax.mcd, "HSDD Appendix C"
    on sigcon.com, which rounds eta0/2pi to 60 ohm). Input impedance of the open end,
    Z_in = -j Z0 cot(w*delay) (Pozar, *Microwave Engineering*, ch. 2, the terminated lossless
    line). Quasi-TEM below the coaxial TE11 cutoff, k_c ~ 2/(a+b) (Pozar, ch. 3, coaxial line).
Pad, a lumped C to its reference plane (:func:`pad_capacitance`)
    Parallel plate eps0 er A/h plus fringing. For a disk of radius a, Kirchhoff's capacitor
    formula (G. Kirchhoff, Monatsber. Akad. Wiss. Berlin, 1877) through the image of the disk
    in the plane (two disks at d = 2h, the plane-to-disk C twice theirs):
    C = eps0 [er pi a^2/h + er_f 2a (ln(pi a/2h) + ln 16 - 1)]. With er_f = 1 it is the circular
    patch's effective radius (L. C. Shen et al., IEEE Trans. AP-25, 1977; Balanis, *Antenna
    Theory*, ch. 14), whose 1.7726 is ln 16 - 1. Other shapes: area plus perimeter times the
    disk's edge term per unit length at the equal-area radius (an estimate, exact for a disk).
Plane-split slot, a series L (:func:`slot_inductance`)
    L = K D ln(D/W), D the slot length, W the trace width, the trace crossing the slot's middle:
    Johnson & Graham ch. 5 (slots in ground planes, fig. 5.8), as quoted by C. Furse, ECE 5320
    lecture notes "Grounding" (University of Utah), which cite HSDD ch. 5 pp. 189-221 and print
    "5 D ln(D/W)" without units; the book's page was not consulted. K = 0.197 nH/mm, the
    constant of KiPI's ``noise/splits.py`` (re-implemented here, not imported), whose comment
    reads the 5 as 5 nH/in (0.19685 nH/mm). KiPI passes as D the distance the return current
    detours (half the gap's longest extent); the notes' D is the slot length. The caller
    chooses what it passes; the argument here is named after the notes. KiPI gives 0 for
    D <= 1.01 W, this module for D <= W.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

from scipy.constants import c as C0
from scipy.constants import epsilon_0 as EPS0
from scipy.constants import mu_0 as MU0

MM = 1e-3
MU0_OVER_2PI_H_PER_M = MU0 / (2 * math.pi)
ETA0_OVER_2PI_OHM = MU0 * C0 / (2 * math.pi)
#: KiPI's slot constant, 0.197 nH/mm (its reading of J&G's "5" as 5 nH/in = 0.19685 nH/mm), in H/m.
SLOT_H_PER_M = 0.197e-9 / MM
#: Kirchhoff's edge constant ln 16 - 1 (Balanis prints 1.7726).
KIRCHHOFF_EDGE = math.log(16.0) - 1.0
#: The long-wire log ln(4h/d) of [7.9] (judgement): the straight wire's asymptote is within
#: 5 % of the exact thin tube for h/d >= 5 ([7.9] itself is not compared).
VIA_MIN_LENGTH_OVER_DIAMETER = 5.0
#: Kirchhoff's disk is within 11 % of the exact disk (Love's equation) for a/h >= 3.
PAD_MIN_RADIUS_OVER_HEIGHT = 3.0
#: Beyond 3:1 the equal-area disk is a poor stand-in for a rectangle (judgement, unchecked).
PAD_MAX_ASPECT_RATIO = 3.0
#: lambda/10: the largest electrical length a lumped element stands for.
MAX_ELECTRICAL_LENGTH_RAD = math.pi / 5

SRC_JG_L = "Johnson & Graham, High-Speed Digital Design (1993), ch. 7, formula [7.9], p. 259"
SRC_JG_C = ("Johnson & Graham, High-Speed Digital Design (1993), ch. 7, formula [7.6], p. 257 "
            "(expression as in TI SLYP173 p. 5-4)")
SRC_JOHNSON_L = "Johnson, sigcon.com/Pubs/news/6_04.htm (via inductance; return at s = 2e*h)"
SRC_JOHNSON_C = "Johnson, sigcon.com/Pubs/news/5_9.htm (via capacitance; a crude approximation)"
SRC_COAX = "Johnson, HSDD companion worksheet coax.mcd (sigcon.com, HSDD Appendix C)"
SRC_STUB = "Pozar, Microwave Engineering, ch. 2 (open-circuited lossless line, Z_in = -j Z0 cot(beta l))"
SRC_TE11 = "Pozar, Microwave Engineering, ch. 3 (coaxial line, TE11 cutoff k_c ~ 2/(a+b))"
SRC_KIRCHHOFF = "Kirchhoff, Monatsber. Akad. Wiss. Berlin (1877): disk capacitor, here with its image"
SRC_SHEN = "Shen, Long, Allerding, Walton, IEEE Trans. AP-25 (1977); Balanis, Antenna Theory, ch. 14"
SRC_LOVE = "Love, Q. J. Mech. Appl. Math. 2 (1949): exact disk capacitor, solved numerically (tests)"
SRC_JG_SLOT = ("Johnson & Graham, High-Speed Digital Design (1993), ch. 5, slots in ground planes "
               "(fig. 5.8), as quoted by C. Furse, Univ. of Utah ECE 5320 notes 'Grounding'")
SRC_KIPI_SLOT = "KiPI noise/splits.py slot_inductance (form and 0.197 nH/mm constant)"

_LAMBDA10_BASIS = ("lambda/10: a lumped element of electrical length theta stands for a line whose "
                   "series reactance is Z0 sin(theta), not Z0 theta: 6.9 % off at theta = pi/5")


@dataclass(frozen=True)
class ValidityLimit:
    """One validity limit of a closed form: the value for this geometry and its allowed range
    (``low``/``high``, None: unbounded on that side)."""
    name: str
    value: float
    low: Optional[float]
    high: Optional[float]
    provenance: str                 # "source", "derived" or "judgement"
    basis: str
    ok: bool


@dataclass(frozen=True)
class ViaModel:
    """A via's pi model: ``c_end_f`` - ``l_h`` - ``c_end_f`` (``c_end_f`` = ``c_f`` / 2)."""
    length_mm: float
    barrel_diameter_mm: float
    pad_diameter_mm: float
    antipad_diameter_mm: float
    eps_r: float
    l_h: float
    c_f: float
    c_end_f: float
    delay_s: float                  # length * sqrt(eps_r) / c, for the electrical-length check
    limits: Tuple[ValidityLimit, ...]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]
    sources: Tuple[str, ...]


@dataclass(frozen=True)
class ViaStub:
    """A via stub as an open-ended lossless coaxial TL: ``z0_ohm`` and ``delay_s``; ``l_h`` and
    ``c_f`` are its totals (Z0*delay, delay/Z0), ``c_f`` its low-frequency equivalent."""
    length_mm: float
    barrel_diameter_mm: float
    antipad_diameter_mm: float
    eps_r: float
    z0_ohm: float
    delay_s: float
    l_h: float
    c_f: float
    f_quarter_wave_hz: float
    limits: Tuple[ValidityLimit, ...]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]
    sources: Tuple[str, ...]

    def z_in_ohm(self, f_hz: float) -> complex:
        """Input impedance of the open stub at ``f_hz`` > 0: -j Z0 cot(2 pi f delay)."""
        if not (math.isfinite(f_hz) and f_hz > 0):
            raise ValueError(f"f_hz must be a positive frequency (got {f_hz!r})")
        return -1j * self.z0_ohm / math.tan(2 * math.pi * f_hz * self.delay_s)


@dataclass(frozen=True)
class PadCapacitance:
    """A pad's lumped C to its reference plane: ``c_plate_f`` + ``c_fringe_f`` = ``c_f``."""
    shape: str                      # "circle" or "rectangle"
    height_mm: float
    eps_r: float
    eps_r_fringe: float
    area_mm2: float
    perimeter_mm: float
    radius_eq_mm: float             # sqrt(area/pi): the radius for a circle
    c_plate_f: float
    c_fringe_f: float
    c_f: float
    limits: Tuple[ValidityLimit, ...]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]
    sources: Tuple[str, ...]


@dataclass(frozen=True)
class SlotInductance:
    """The series inductance a trace sees crossing a slot in its reference plane."""
    slot_length_mm: float
    trace_width_mm: float
    l_h: float
    limits: Tuple[ValidityLimit, ...]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]
    sources: Tuple[str, ...]


# ---------------------------------------------------------------------- helpers

def _positive(name: str, value: float) -> float:
    if not (isinstance(value, (int, float)) and math.isfinite(value) and value > 0):
        raise ValueError(f"{name} must be a positive finite number (got {value!r})")
    return float(value)


def _eps(name: str, value: float) -> float:
    if not (isinstance(value, (int, float)) and math.isfinite(value) and value >= 1.0):
        raise ValueError(f"{name} must be a relative permittivity >= 1 (got {value!r})")
    return float(value)


def _f_max(value: Optional[float]) -> Optional[float]:
    return None if value is None else _positive("f_max_hz", value)


def _limit(name: str, value: float, low: Optional[float], high: Optional[float], provenance: str,
           basis: str) -> ValidityLimit:
    ok = (low is None or value >= low) and (high is None or value <= high)
    return ValidityLimit(name, float(value), low, high, provenance, basis, ok)


def _range(lim: ValidityLimit) -> str:
    if lim.low is not None and lim.high is not None:
        return f"[{lim.low:.4g}, {lim.high:.4g}]"
    return f">= {lim.low:.4g}" if lim.low is not None else f"<= {lim.high:.4g}"


def _warnings(what: str, limits: List[ValidityLimit]) -> Tuple[str, ...]:
    return tuple(f"{what}: {lim.name} = {lim.value:.4g} is outside its validity range {_range(lim)} "
                 f"({lim.provenance}: {lim.basis})" for lim in limits if not lim.ok)


def _electrical(size_mm: float, eps_r: float, f_max_hz: Optional[float], what: str,
                assumptions: List[str], limits: List[ValidityLimit]) -> None:
    """The lambda/10 limit at ``f_max_hz`` for a lumped element of extent ``size_mm`` in
    ``eps_r``, or the assumption that it was not checked."""
    if f_max_hz is None:
        assumptions.append(f"{what}'s electrical length not checked: no f_max_hz given")
        return
    theta = 2 * math.pi * f_max_hz * size_mm * MM * math.sqrt(eps_r) / C0
    limits.append(_limit("electrical_length_rad", theta, None, MAX_ELECTRICAL_LENGTH_RAD,
                         "judgement", _LAMBDA10_BASIS))


# ---------------------------------------------------------------------- via

def via_barrel_inductance_h(length_mm: float, barrel_diameter_mm: float) -> float:
    """Johnson & Graham [7.9]: (mu0/2pi) h [ln(4h/d) + 1], henries. Raises where it is not
    positive (4h/d <= 1/e)."""
    h = _positive("length_mm", length_mm)
    d = _positive("barrel_diameter_mm", barrel_diameter_mm)
    arg = math.log(4 * h / d) + 1.0
    if arg <= 0:
        raise ValueError(f"[7.9] has no positive inductance for length {h} mm and diameter {d} mm "
                         "(4h/d <= 1/e)")
    return MU0_OVER_2PI_H_PER_M * h * MM * arg


def via_pad_capacitance_f(length_mm: float, pad_diameter_mm: float, antipad_diameter_mm: float,
                          eps_r: float) -> float:
    """Johnson & Graham [7.6]: 2 pi eps0 er T D1 / (D2 - D1), farads. Raises unless the
    antipad clears the pad (D2 > D1)."""
    t = _positive("length_mm", length_mm)
    d1 = _positive("pad_diameter_mm", pad_diameter_mm)
    d2 = _positive("antipad_diameter_mm", antipad_diameter_mm)
    er = _eps("eps_r", eps_r)
    if d2 <= d1:
        raise ValueError(f"the antipad ({d2} mm) must be wider than the pad ({d1} mm): [7.6] is "
                         "singular at D2 = D1")
    return 2 * math.pi * EPS0 * er * t * MM * d1 / (d2 - d1)


def via_model(length_mm: float, barrel_diameter_mm: float, pad_diameter_mm: float,
              antipad_diameter_mm: float, eps_r: float, f_max_hz: Optional[float] = None) -> ViaModel:
    """The pi model of the ``length_mm`` of via the signal current traverses (the rest, past
    the exit layer, is a stub: :func:`via_stub`). ``f_max_hz`` (optional) is the highest
    frequency the model must hold at, for the lambda/10 limit."""
    l_h = via_barrel_inductance_h(length_mm, barrel_diameter_mm)
    c_f = via_pad_capacitance_f(length_mm, pad_diameter_mm, antipad_diameter_mm, eps_r)
    if pad_diameter_mm < barrel_diameter_mm:        # both validated positive above
        raise ValueError(f"the pad ({pad_diameter_mm} mm) is narrower than the barrel "
                         f"({barrel_diameter_mm} mm)")
    f_max = _f_max(f_max_hz)
    assumptions = [
        "pi model: half the pad/antipad capacitance at each end of the barrel inductance",
        "[7.9] places the return current coaxially at s = 2e*h from the via (Johnson: 'a gross "
        "approximation'); the real loop is set by the nearest return via or capacitor",
        "[7.6] assumes a solid cylindrical ground wall and the pad diameter all along the via "
        "(Johnson: crude, within an order of magnitude)",
        "lossless: no barrel resistance, no dielectric loss; length_mm is the traversed length",
    ]
    limits = [_limit("length_over_diameter", length_mm / barrel_diameter_mm, VIA_MIN_LENGTH_OVER_DIAMETER,
                     None, "judgement",
                     "[7.9] rests on the long-wire log ln(4h/d); a straight wire's asymptote "
                     "(mu0/2pi) h [ln(4h/d) - 1] is more than 5 % off the exact thin-tube partial "
                     "inductance (Rosa; Grover) below h/d = 5 ([7.9] itself not compared)")]
    _electrical(length_mm, eps_r, f_max, "the via", assumptions, limits)
    return ViaModel(float(length_mm), float(barrel_diameter_mm), float(pad_diameter_mm),
                    float(antipad_diameter_mm), float(eps_r), l_h, c_f, c_f / 2,
                    length_mm * MM * math.sqrt(eps_r) / C0, tuple(limits), tuple(assumptions),
                    _warnings("via", limits), (SRC_JG_L, SRC_JOHNSON_L, SRC_JG_C, SRC_JOHNSON_C))


# ---------------------------------------------------------------------- via stub

def coax_z0_ohm(inner_diameter_mm: float, outer_diameter_mm: float, eps_r: float) -> float:
    """Characteristic impedance of a coaxial line, (eta0/2pi/sqrt(er)) ln(D/d), ohms."""
    d = _positive("inner_diameter_mm", inner_diameter_mm)
    big = _positive("outer_diameter_mm", outer_diameter_mm)
    er = _eps("eps_r", eps_r)
    if big <= d:
        raise ValueError(f"the outer diameter ({big} mm) must exceed the inner ({d} mm)")
    return ETA0_OVER_2PI_OHM / math.sqrt(er) * math.log(big / d)


def via_stub(length_mm: float, barrel_diameter_mm: float, antipad_diameter_mm: float, eps_r: float,
             f_max_hz: Optional[float] = None) -> ViaStub:
    """The via past its exit layer as an open lossless TL stub, Z0 from the coaxial line of
    the barrel in the antipad wall. ``f_max_hz`` (optional) checks the TE11 cutoff."""
    ell = _positive("length_mm", length_mm)
    z0 = coax_z0_ohm(barrel_diameter_mm, antipad_diameter_mm, eps_r)
    f_max = _f_max(f_max_hz)
    delay = ell * MM * math.sqrt(eps_r) / C0
    assumptions = [
        "the planes' antipads act as one continuous coaxial outer wall of diameter "
        "antipad_diameter_mm (the planes are discrete layers; nearer return vias are not seen)",
        "lossless quasi-TEM line, open at its far end (no end capacitance)",
    ]
    limits: List[ValidityLimit] = []
    if f_max is None:
        assumptions.append("the TE11 cutoff is not checked: no f_max_hz given")
    else:
        radii_m = (barrel_diameter_mm + antipad_diameter_mm) / 2 * MM
        f_c = C0 / (math.pi * radii_m * math.sqrt(eps_r))
        limits.append(_limit("f_max_over_te11_cutoff", f_max / f_c, None, 1.0, "source",
                             f"quasi-TEM only below the coaxial TE11 cutoff, {f_c:.4g} Hz here"))
    return ViaStub(ell, float(barrel_diameter_mm), float(antipad_diameter_mm), float(eps_r), z0, delay,
                   z0 * delay, delay / z0, 1.0 / (4.0 * delay), tuple(limits), tuple(assumptions),
                   _warnings("via stub", limits), (SRC_COAX, SRC_STUB, SRC_TE11))


# ---------------------------------------------------------------------- pad

def pad_capacitance(height_mm: float, eps_r: float, *, diameter_mm: Optional[float] = None,
                    width_mm: Optional[float] = None, length_mm: Optional[float] = None,
                    eps_r_fringe: Optional[float] = None, f_max_hz: Optional[float] = None
                    ) -> PadCapacitance:
    """A pad ``height_mm`` above its reference plane: a disk (``diameter_mm``) or a rectangle
    (``width_mm`` and ``length_mm``). ``eps_r`` fills the gap under the pad; ``eps_r_fringe``
    is the permittivity the fringing field sees (default ``eps_r``: a pad in a homogeneous
    dielectric; 1 is the patch-antenna form, fringe in air)."""
    h = _positive("height_mm", height_mm)
    er = _eps("eps_r", eps_r)
    er_f = er if eps_r_fringe is None else _eps("eps_r_fringe", eps_r_fringe)
    f_max = _f_max(f_max_hz)
    rect = width_mm is not None or length_mm is not None
    disk = diameter_mm is not None
    if disk == rect or (rect and (width_mm is None or length_mm is None)):
        raise ValueError("give either diameter_mm (a disk) or both width_mm and length_mm (a rectangle)")
    limits: List[ValidityLimit] = []
    if diameter_mm is not None:
        a = _positive("diameter_mm", diameter_mm) / 2
        shape, area, perim, extent = "circle", math.pi * a * a, 2 * math.pi * a, 2 * a
        fringe_note = "Kirchhoff's disk edge"
    else:
        w = _positive("width_mm", width_mm)
        ln = _positive("length_mm", length_mm)
        shape, area, perim, extent = "rectangle", w * ln, 2 * (w + ln), math.hypot(w, ln)
        fringe_note = ("an estimate: the perimeter times Kirchhoff's disk edge term per unit length "
                       "at the equal-area radius (not checked against an exact rectangle)")
        limits.append(_limit("aspect_ratio", max(w, ln) / min(w, ln), None, PAD_MAX_ASPECT_RATIO,
                             "judgement", "the equal-area disk's edge term stands in for a compact "
                             "shape only; unchecked beyond 3:1"))
    a_eq = math.sqrt(area / math.pi)
    edge = math.log(math.pi * a_eq / (2 * h)) + KIRCHHOFF_EDGE
    if edge <= 0:
        raise ValueError(f"Kirchhoff's edge term is not positive for a pad of equal-area radius "
                         f"{a_eq:.4g} mm {h:.4g} mm above its plane (a/h <= 0.108): no estimate")
    c_plate = EPS0 * er * area * MM * MM / (h * MM)
    c_fringe = EPS0 * er_f * perim * MM / math.pi * edge
    limits.insert(0, _limit("radius_over_height", a_eq / h, PAD_MIN_RADIUS_OVER_HEIGHT, None, "derived",
                            "Kirchhoff's form is asymptotic in a/h; against the exact disk (Love's "
                            "equation, homogeneous) it is -2.3 % at a/h = 10, -10.8 % at 3, -17 % at "
                            "2 and -32 % at 1, always low"))
    assumptions = [
        f"fringing: {fringe_note}",
        f"eps_r_fringe = {er_f:g}: " + ("the fringing field in the same dielectric (exact for a pad "
                                        "inside a homogeneous dielectric; an upper bound for a "
                                        "surface pad with air above)" if eps_r_fringe is None
                                        else "as given"),
        "one infinite reference plane at height_mm; no other conductor nearby",
    ]
    _electrical(extent, er, f_max, "the pad", assumptions, limits)
    sources = (SRC_KIRCHHOFF, SRC_SHEN, SRC_LOVE)
    return PadCapacitance(shape, h, er, er_f, area, perim, a_eq, c_plate, c_fringe, c_plate + c_fringe,
                          tuple(limits), tuple(assumptions), _warnings("pad", limits), sources)


# ---------------------------------------------------------------------- plane-split slot

def slot_inductance(slot_length_mm: float, trace_width_mm: float, *, eps_r: Optional[float] = None,
                    f_max_hz: Optional[float] = None) -> SlotInductance:
    """J&G's slot inductance 0.197 nH/mm * D * ln(D/W), henries; 0 (with a warning) where the
    slot is not longer than the trace is wide. ``f_max_hz`` (optional, needs ``eps_r``) checks
    that the detour is electrically short."""
    d = _positive("slot_length_mm", slot_length_mm)
    w = _positive("trace_width_mm", trace_width_mm)
    f_max = _f_max(f_max_hz)
    if f_max is not None and eps_r is None:
        raise ValueError("f_max_hz needs eps_r (the permittivity round the slot) for the "
                         "electrical-length check")
    er = None if eps_r is None else _eps("eps_r", eps_r)
    ratio = d / w
    l_h = SLOT_H_PER_M * d * MM * math.log(ratio) if ratio > 1 else 0.0
    # strictly above 1: at D = W the form gives 0
    limits = [ValidityLimit("slot_over_trace_width", ratio, 1.0, None, "derived",
                            "ln(D/W) <= 0 for a slot no longer than the trace is wide: no inductance "
                            "given (0 returned)", ratio > 1.0)]
    assumptions = [
        "the trace crosses the slot at its middle (a crossing near an end gives less: an upper "
        "estimate there)",
        "a thin slot: its own width is not in the formula",
        "no stitching capacitor or via across the slot: the return current goes round its ends",
        "lumped series inductance: no slot-line resonance",
    ]
    _electrical(d, er if er is not None else 1.0, f_max, "the slot", assumptions, limits)
    return SlotInductance(d, w, l_h, tuple(limits), tuple(assumptions), _warnings("slot", limits),
                          (SRC_JG_SLOT, SRC_KIPI_SLOT))
