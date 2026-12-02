"""Closed-form lumped models of PCB discontinuities (spec A2 "Discontinuities", Task 1.6a).

Geometry in mm, results in SI (H, F, ohm, s, Hz). Each model returns plain dataclasses with
its validity limits as data (:class:`ValidityLimit`), the assumptions it rests on, the sources
it follows and one warning text per limit exceeded. A limit's ``provenance`` says where it
comes from: ``"source"`` (stated by the cited source), ``"derived"`` (follows from the
formula's derivation or a stated check, given in ``basis``) or ``"judgement"`` (Coppernicus's
choice, the reason in ``basis``). Every model is lossless and quasi-static (declared in its
assumptions).

Errors. Outside a validity limit a model returns its value with a warning. Two exception
types, both ``ValueError``s, tell the other cases apart: :class:`InvalidInputError` for
malformed or inconsistent input (a non-positive or non-finite size, eps_r < 1, an antipad not
clearing its pad, an ambiguous pad shape...) and :class:`NoEstimateError` for a valid geometry
where a closed form gives no positive value ([7.9] for 4h/d <= 1/e; the pad's total C, a/h <=
0.0934 for a disk in a homogeneous dielectric). The slot is the exception: where ln(D/W) <= 0
(D <= W) it returns 0 with a warning, as KiPI does (no slot longer than the trace, no detour).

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
    Worked examples: secondary source: TI SLYP173 p. 5-4 applying J&G [7.9]/[7.6]; book worked
    examples HSDD pp. 257-259, p. 194 not yet checked (open item).
    J&G's h and T are the whole via. Splitting it into the traversed part (this pi model) and
    a stub past the exit layer (:func:`via_stub`) is Coppernicus's extension, declared in both
    results' assumptions.
Via stub, an open TL stub (:func:`via_stub`)
    The stub as a coaxial line: barrel inside the antipad wall, Z0 = (eta0/2pi/sqrt(er))
    ln(D/d), delay = l sqrt(er)/c (Johnson's companion worksheet coax.mcd, "HSDD Appendix C"
    on sigcon.com, which rounds eta0/2pi to 60 ohm; its worked example is the gate). Input
    impedance of the open end, Z_in = -j Z0 cot(w*delay) (Pozar, *Microwave Engineering*,
    ch. 2, the terminated lossless line). Quasi-TEM below the coaxial TE11 cutoff, k_c ~
    2/(a+b) (Pozar, ch. 3, coaxial line).
Pad, a lumped C to its reference plane (:func:`pad_capacitance`)
    Parallel plate eps0 er A/h (Johnson's worksheet capac.mcd, its worked example the gate)
    plus fringing. For a disk of radius a, Kirchhoff's capacitor formula (G. Kirchhoff,
    Monatsber. Akad. Wiss. Berlin, 1877) through the image of the disk in the plane (two disks
    at d = 2h, the plane-to-disk C twice theirs):
    C = eps0 [er pi a^2/h + er_f 2a (ln(pi a/2h) + ln 16 - 1)]. With er_f = 1 it is the circular
    patch's effective radius (L. C. Shen et al., IEEE Trans. AP-25, 1977; Balanis, *Antenna
    Theory*, ch. 14), whose 1.7726 is ln 16 - 1. Other shapes: area plus perimeter times the
    disk's edge term per unit length at the equal-area radius (an estimate, exact for a disk).
    Fringing worked example: none; Balanis ch. 14 (circular patch) worked examples not yet
    checked (open item). Independent check instead: Love's exact disk (tests/si_refs), whose
    numbers are :data:`PAD_KIRCHHOFF_ERROR_VS_EXACT`.
Plane-split slot, a series L (:func:`slot_inductance`)
    L = K D ln(D/W), D the slot length, W the trace width, the trace crossing the slot's middle:
    Johnson & Graham ch. 5 (slots in ground planes, fig. 5.8), as quoted by C. Furse, ECE 5320
    lecture notes "Grounding" (University of Utah), which cite HSDD ch. 5 pp. 189-221 and print
    "5 D ln(D/W)" without units; the book's page was not consulted. K = 0.197 nH/mm, the
    constant of KiPI's ``noise/splits.py`` (re-implemented here, not imported), whose comment
    reads the 5 as 5 nH/in (0.19685 nH/mm). Worked example: none; book worked example HSDD
    p. 194 (sec. 5.3) not yet checked (open item).
    KiPI passes two other D: for a gap, the distance the return current detours (half the gap's
    longest extent); for a change of reference plane, the distance to the nearest capacitor
    joining the two nets, adding that capacitor's ESL. The notes' D is the slot length. The
    caller chooses what it passes; the argument here is named after the notes. KiPI gives 0
    for D <= 1.01 W, this module for D <= W.
"""

from __future__ import annotations

import math
import numbers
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
#: Kirchhoff's disk against the exact disk (Love's equation, homogeneous dielectric), as
#: (a/h, relative error): always low. Measured with tests/si_refs/love_disk.py, pinned by the
#: tests. Below a/h = 0.108 the edge term is negative; at a/h <= 0.0934 the total is <= 0.
PAD_KIRCHHOFF_ERROR_VS_EXACT: Tuple[Tuple[float, float], ...] = (
    (30.0, -0.0042), (10.0, -0.0226), (5.0, -0.0582), (3.0, -0.1082), (2.0, -0.1681),
    (1.0, -0.3165), (0.5, -0.5096), (0.2, -0.7825), (0.1, -0.9810))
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


class DiscontinuityError(ValueError):
    """Base of this module's errors."""


class InvalidInputError(DiscontinuityError):
    """Malformed or inconsistent input: no model applies to it."""


class NoEstimateError(DiscontinuityError):
    """A valid geometry where a closed form gives no positive value."""


@dataclass(frozen=True)
class ValidityLimit:
    """One validity limit of a closed form: the value for this geometry and its allowed range
    (``low``/``high``, None: unbounded on that side; ``low_strict``: the value must exceed
    ``low``)."""
    name: str
    value: float
    low: Optional[float]
    high: Optional[float]
    provenance: str                 # "source", "derived" or "judgement"
    basis: str
    ok: bool
    low_strict: bool = False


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
        f = _positive("f_hz", f_hz)
        return -1j * self.z0_ohm / math.tan(2 * math.pi * f * self.delay_s)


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
    c_fringe_f: float               # negative below a/h = 0.108 (Kirchhoff's edge term)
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
    eps_r: Optional[float]          # the one the electrical-length check used (None: unchecked)
    l_h: float
    limits: Tuple[ValidityLimit, ...]
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]
    sources: Tuple[str, ...]


# ---------------------------------------------------------------------- helpers

def _real(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real) or not math.isfinite(value):
        raise InvalidInputError(f"{name} must be a finite real number (got {value!r})")
    return float(value)


def _positive(name: str, value: float) -> float:
    v = _real(name, value)
    if v <= 0:
        raise InvalidInputError(f"{name} must be positive (got {value!r})")
    return v


def _eps(name: str, value: float) -> float:
    v = _real(name, value)
    if v < 1.0:
        raise InvalidInputError(f"{name} must be a relative permittivity >= 1 (got {value!r})")
    return v


def _f_max(value: Optional[float]) -> Optional[float]:
    return None if value is None else _positive("f_max_hz", value)


def _limit(name: str, value: float, low: Optional[float], high: Optional[float], provenance: str,
           basis: str, low_strict: bool = False) -> ValidityLimit:
    above = low is None or (value > low if low_strict else value >= low)
    ok = above and (high is None or value <= high)
    return ValidityLimit(name, float(value), low, high, provenance, basis, ok, low_strict)


def _range(lim: ValidityLimit) -> str:
    lo = "> " if lim.low_strict else ">= "
    if lim.low is not None and lim.high is not None:
        return f"{'(' if lim.low_strict else '['}{lim.low:.4g}, {lim.high:.4g}]"
    return f"{lo}{lim.low:.4g}" if lim.low is not None else f"<= {lim.high:.4g}"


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


def _jg_log(h_mm: float, d_mm: float) -> float:
    """[7.9]'s bracket ln(4h/d) + 1 (not positive for 4h/d <= 1/e)."""
    return math.log(4 * h_mm / d_mm) + 1.0


# ---------------------------------------------------------------------- via

def via_barrel_inductance_h(length_mm: float, barrel_diameter_mm: float) -> float:
    """Johnson & Graham [7.9]: (mu0/2pi) h [ln(4h/d) + 1], henries. :class:`NoEstimateError`
    where it is not positive (4h/d <= 1/e)."""
    h = _positive("length_mm", length_mm)
    d = _positive("barrel_diameter_mm", barrel_diameter_mm)
    arg = _jg_log(h, d)
    if arg <= 0:
        raise NoEstimateError(f"[7.9] has no positive inductance for length {h} mm and diameter "
                              f"{d} mm (4h/d <= 1/e)")
    return MU0_OVER_2PI_H_PER_M * h * MM * arg


def via_pad_capacitance_f(length_mm: float, pad_diameter_mm: float, antipad_diameter_mm: float,
                          eps_r: float) -> float:
    """Johnson & Graham [7.6]: 2 pi eps0 er T D1 / (D2 - D1), farads. The antipad must clear
    the pad (D2 > D1; otherwise the pad touches the plane: :class:`InvalidInputError`)."""
    t = _positive("length_mm", length_mm)
    d1 = _positive("pad_diameter_mm", pad_diameter_mm)
    d2 = _positive("antipad_diameter_mm", antipad_diameter_mm)
    er = _eps("eps_r", eps_r)
    if d2 <= d1:
        raise InvalidInputError(f"the antipad ({d2} mm) must be wider than the pad ({d1} mm): "
                                "[7.6] is singular at D2 = D1")
    return 2 * math.pi * EPS0 * er * t * MM * d1 / (d2 - d1)


def via_model(length_mm: float, barrel_diameter_mm: float, pad_diameter_mm: float,
              antipad_diameter_mm: float, eps_r: float, f_max_hz: Optional[float] = None) -> ViaModel:
    """The pi model of the ``length_mm`` of via the signal current traverses (the rest, past
    the exit layer, is a stub: :func:`via_stub`). ``f_max_hz`` (optional) is the highest
    frequency the model must hold at, for the lambda/10 limit."""
    h = _positive("length_mm", length_mm)
    d = _positive("barrel_diameter_mm", barrel_diameter_mm)
    pad = _positive("pad_diameter_mm", pad_diameter_mm)
    anti = _positive("antipad_diameter_mm", antipad_diameter_mm)
    er = _eps("eps_r", eps_r)
    f_max = _f_max(f_max_hz)
    if pad < d:
        raise InvalidInputError(f"the pad ({pad} mm) is narrower than the barrel ({d} mm)")
    c_f = via_pad_capacitance_f(h, pad, anti, er)
    l_h = via_barrel_inductance_h(h, d)
    l_pi, c_pi = l_h / (h * MM), c_f / (h * MM)                       # H/m, F/m
    l_coax = MU0_OVER_2PI_H_PER_M * math.log(anti / d)
    c_coax = 2 * math.pi * EPS0 * er / math.log(anti / d)
    assumptions = [
        "pi model: half the pad/antipad capacitance at each end of the barrel inductance",
        "[7.9] places the return current coaxially at s = 2e*h from the via (Johnson: 'a gross "
        "approximation'); the real loop is set by the nearest return via or capacitor",
        "[7.6] assumes a solid cylindrical ground wall and the pad diameter all along the via "
        "(Johnson: crude, within an order of magnitude)",
        "lossless: no barrel resistance, no dielectric loss",
        "Coppernicus's extension: J&G's h ([7.9]) and T ([7.6]) are the whole via (the board "
        "thickness); here both are length_mm, the traversed length only, and a part past the exit "
        "layer is a via_stub",
        "[7.9] is not additive over parts (L(h1) + L(h2) != L(h1 + h2)): this pi part and a stub do "
        "not sum to [7.9] for the whole via ([7.6] is linear in T and does)",
        f"the return paths differ: this pi part's at s = 2e*h ([7.9]), a stub's at the antipad wall "
        f"(coaxial); for this barrel and antipad {l_pi * 1e6:.2g} nH/mm and {c_pi * 1e9:.2g} pF/mm "
        f"here against {l_coax * 1e6:.2g} nH/mm and {c_coax * 1e9:.2g} pF/mm in a stub",
        "the h/d >= 5 limit is checked on length_mm, this part's length, not the whole via's: a "
        "short traversed part is usually outside it",
    ]
    limits = [_limit("length_over_diameter", h / d, VIA_MIN_LENGTH_OVER_DIAMETER, None, "judgement",
                     "[7.9] rests on the long-wire log ln(4h/d); a straight wire's asymptote "
                     "(mu0/2pi) h [ln(4h/d) - 1] is more than 5 % off the exact thin-tube partial "
                     "inductance (Rosa; Grover) below h/d = 5 ([7.9] itself not compared)")]
    _electrical(h, er, f_max, "the via", assumptions, limits)
    return ViaModel(h, d, pad, anti, er, l_h, c_f, c_f / 2, h * MM * math.sqrt(er) / C0, tuple(limits),
                    tuple(assumptions), _warnings("via", limits),
                    (SRC_JG_L, SRC_JOHNSON_L, SRC_JG_C, SRC_JOHNSON_C))


# ---------------------------------------------------------------------- via stub

def coax_z0_ohm(inner_diameter_mm: float, outer_diameter_mm: float, eps_r: float) -> float:
    """Characteristic impedance of a coaxial line, (eta0/2pi/sqrt(er)) ln(D/d), ohms."""
    d = _positive("inner_diameter_mm", inner_diameter_mm)
    big = _positive("outer_diameter_mm", outer_diameter_mm)
    er = _eps("eps_r", eps_r)
    if big <= d:
        raise InvalidInputError(f"the outer diameter ({big} mm) must exceed the inner ({d} mm)")
    return ETA0_OVER_2PI_OHM / math.sqrt(er) * math.log(big / d)


def via_stub(length_mm: float, barrel_diameter_mm: float, antipad_diameter_mm: float, eps_r: float,
             f_max_hz: Optional[float] = None) -> ViaStub:
    """The via past its exit layer as an open lossless TL stub, Z0 from the coaxial line of
    the barrel in the antipad wall. ``f_max_hz`` (optional) checks the TE11 cutoff."""
    ell = _positive("length_mm", length_mm)
    d = _positive("barrel_diameter_mm", barrel_diameter_mm)
    anti = _positive("antipad_diameter_mm", antipad_diameter_mm)
    er = _eps("eps_r", eps_r)
    f_max = _f_max(f_max_hz)
    z0 = coax_z0_ohm(d, anti, er)
    delay = ell * MM * math.sqrt(er) / C0
    l_coax = MU0_OVER_2PI_H_PER_M * math.log(anti / d)
    jg = _jg_log(ell, d)
    jg_text = (f"{MU0_OVER_2PI_H_PER_M * jg * 1e6:.2g} nH/mm from [7.9] at this length" if jg > 0
               else "[7.9], which has no positive value at this length")
    assumptions = [
        "the planes' antipads act as one continuous coaxial outer wall of diameter "
        "antipad_diameter_mm (the planes are discrete layers; nearer return vias are not seen)",
        "lossless quasi-TEM line, open at its far end (no end capacitance)",
        "Coppernicus's extension: the stub is the via past its exit layer; J&G's whole-via h and T "
        "([7.9], [7.6]) are not used for it, and its C adds to the traversed part's pi model",
        f"the return paths differ: the stub's at the antipad wall, the traversed part's at s = 2e*h "
        f"([7.9]); {l_coax * 1e6:.2g} nH/mm here against {jg_text}",
        "no h/d limit of its own: the coaxial form does not rest on [7.9]'s long-wire log (the "
        "h/d >= 5 limit is checked on the traversed part, in via_model)",
    ]
    limits: List[ValidityLimit] = []
    if f_max is None:
        assumptions.append("the TE11 cutoff is not checked: no f_max_hz given")
    else:
        radii_m = (d + anti) / 2 * MM
        f_c = C0 / (math.pi * radii_m * math.sqrt(er))
        limits.append(_limit("f_max_over_te11_cutoff", f_max / f_c, None, 1.0, "source",
                             f"quasi-TEM only below the coaxial TE11 cutoff, {f_c:.4g} Hz here"))
    return ViaStub(ell, d, anti, er, z0, delay, z0 * delay, delay / z0, 1.0 / (4.0 * delay),
                   tuple(limits), tuple(assumptions), _warnings("via stub", limits),
                   (SRC_COAX, SRC_STUB, SRC_TE11))


# ---------------------------------------------------------------------- pad

def _kirchhoff_error_text(a_over_h: float, checked_case: bool) -> str:
    """The exact-disk table as text, and the error at ``a_over_h`` interpolated in ln(a/h):
    "here" for a disk in a homogeneous dielectric (``checked_case``), otherwise only for such
    a disk of the same a/h."""
    table = ", ".join(f"{err:.1%} at a/h = {r:g}" for r, err in PAD_KIRCHHOFF_ERROR_VS_EXACT)
    pts = sorted(PAD_KIRCHHOFF_ERROR_VS_EXACT)                      # a/h ascending
    where = "here" if checked_case else "for a disk of this a/h in a homogeneous dielectric"
    here = ""
    if a_over_h < pts[0][0]:
        here = f"worse than {pts[0][1]:.0%} {where}"
    elif a_over_h >= pts[-1][0]:
        here = f"within {pts[-1][1]:.1%} {where}"
    else:
        for (r0, e0), (r1, e1) in zip(pts, pts[1:]):
            if r0 <= a_over_h <= r1:
                t = math.log(a_over_h / r0) / math.log(r1 / r0)
                here = f"about {e0 + t * (e1 - e0):.0%} {where} (interpolated)"
                break
    return (f"Kirchhoff's form is asymptotic in a/h and always low against the exact disk (Love's "
            f"equation, homogeneous dielectric): {table}; {here}")


def pad_capacitance(height_mm: float, eps_r: float, *, diameter_mm: Optional[float] = None,
                    width_mm: Optional[float] = None, length_mm: Optional[float] = None,
                    eps_r_fringe: Optional[float] = None, f_max_hz: Optional[float] = None
                    ) -> PadCapacitance:
    """A pad ``height_mm`` above its reference plane: a disk (``diameter_mm``) or a rectangle
    (``width_mm`` and ``length_mm``). ``eps_r`` fills the gap under the pad; ``eps_r_fringe``
    is the permittivity the fringing field sees (default ``eps_r``: a pad in a homogeneous
    dielectric; 1 is the patch-antenna form, fringe in air). Below a/h = 3 the value comes
    with a warning quantifying its error (:data:`PAD_KIRCHHOFF_ERROR_VS_EXACT`);
    :class:`NoEstimateError` where the total is not positive (a/h <= 0.0934 for a disk in a
    homogeneous dielectric)."""
    h = _positive("height_mm", height_mm)
    er = _eps("eps_r", eps_r)
    er_f = er if eps_r_fringe is None else _eps("eps_r_fringe", eps_r_fringe)
    f_max = _f_max(f_max_hz)
    rect = width_mm is not None or length_mm is not None
    disk = diameter_mm is not None
    if disk == rect or (rect and (width_mm is None or length_mm is None)):
        raise InvalidInputError("give either diameter_mm (a disk) or both width_mm and length_mm "
                                "(a rectangle)")
    limits: List[ValidityLimit] = []
    if disk:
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
    c_plate = EPS0 * er * area * MM * MM / (h * MM)
    c_fringe = EPS0 * er_f * perim * MM / math.pi * edge
    if c_plate + c_fringe <= 0:
        raise NoEstimateError(f"Kirchhoff's form gives no positive capacitance for a pad of equal-area "
                              f"radius {a_eq:.4g} mm {h:.4g} mm above its plane (a/h = {a_eq / h:.3g})")
    limits.insert(0, _limit("radius_over_height", a_eq / h, PAD_MIN_RADIUS_OVER_HEIGHT, None, "derived",
                            _kirchhoff_error_text(a_eq / h, disk and er_f == er)))
    assumptions = [
        f"fringing: {fringe_note}",
        f"eps_r_fringe = {er_f:g}: " + ("the fringing field in the same dielectric (exact for a pad "
                                        "inside a homogeneous dielectric; an upper bound for a "
                                        "surface pad with air above)" if eps_r_fringe is None
                                        else "as given"),
        "one infinite reference plane at height_mm; no other conductor nearby",
    ]
    if edge <= 0:
        assumptions.append("Kirchhoff's edge term is negative here (a/h < 0.108): c_fringe_f < 0")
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
    er = None if eps_r is None else _eps("eps_r", eps_r)
    if f_max is not None and er is None:
        raise InvalidInputError("f_max_hz needs eps_r (the permittivity round the slot) for the "
                                "electrical-length check")
    ratio = d / w
    l_h = SLOT_H_PER_M * d * MM * math.log(ratio) if ratio > 1 else 0.0
    limits = [_limit("slot_over_trace_width", ratio, 1.0, None, "derived",
                     "ln(D/W) <= 0 for a slot no longer than the trace is wide: no inductance given "
                     "(0 returned)", low_strict=True)]
    assumptions = [
        "the trace crosses the slot at its middle (a crossing near an end gives less: an upper "
        "estimate there)",
        "a thin slot: its own width is not in the formula",
        "no stitching capacitor or via across the slot: the return current goes round its ends",
        "lumped series inductance: no slot-line resonance",
    ]
    _electrical(d, er if er is not None else 1.0, f_max, "the slot", assumptions, limits)
    return SlotInductance(d, w, er, l_h, tuple(limits), tuple(assumptions), _warnings("slot", limits),
                          (SRC_JG_SLOT, SRC_KIPI_SLOT))
