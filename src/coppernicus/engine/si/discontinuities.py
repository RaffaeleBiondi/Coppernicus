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

Along a channel (Task 1.6b, :func:`channel_discontinuities`)
    The regions of Task 1.4 (track over a pad's, via's or branch's copper) hold the lumped
    models, at the region's own start and end along the path: the region already holds that
    length, and the line sections either side (those over a via's clearance hole too) stay line,
    so nothing is counted twice; the via model counts only the via's own pad, barrel and antipad
    capacitance ([7.6] over the traversed length). A pad is a pad C; a via (or a plated pad the
    path changes layer through) is the pi model of the traversed length plus a stub per side the
    barrel goes on past it; a via passed on one layer is all stub; a branch is a T node with its
    arms (followed to their first pad, via, branch or open end; their lines are Task 1.4/1.5's).
    The line's reference, per side (above and below the track), is the nearest layer whose
    confirmed reference copper covers the track's whole width in the section's cuts (a clearance
    hole round one of the path's own barrels counts as covered there: it is that via's antipad).
    Along a layer, an interruption of that plane that resumes on the same layer and net is a
    hole: a *slot* (one connected piece of copper, the gap in one of its holes: J&G's slot L),
    a *notch* (the same piece, the gap open at its outline) or a *plane split* (separate pieces
    on that layer); only the slot has a model. Any other change of the reference, at a via or
    along a layer, is a *reference change*: never an ideal return assumed silently, but a warning
    naming the nearest element that carries the return between the two planes (a via or plated
    pad of the one net spanning both layers; a capacitor joining two nets), its distance, or
    that none lies within the search radius. Slot D: the longer side of the minimum rotated
    rectangle of the hole crossed (the slot's length, J&G ch. 5 sec. 5.3 as quoted by Furse:
    UNVERIFIED, a G0 owner item; KiPI's half-extent is reported beside it, not used). Every
    definition is stated in :data:`CHANNEL_ASSUMPTIONS`; a model outside its validity, or none,
    is a warning.
"""

from __future__ import annotations

import math
import numbers
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple, Union

import shapely
from kipi.core.geometry.copper import net_layer_copper, poly_to_shapely
from kipi.core.model.board import BoardSnapshot
from kipi.core.model.parts import is_capacitor_ref
from scipy.constants import c as C0
from scipy.constants import epsilon_0 as EPS0
from scipy.constants import mu_0 as MU0
from shapely.geometry import Point, Polygon

from coppernicus.engine.board import Board
from coppernicus.engine.si.sections import (
    REDUNDANT_COPPER,
    ChannelSections,
    Section,
    cut_point_mm,
    dielectric_bands,
)
from coppernicus.engine.si.stackup import SiStackup
from coppernicus.engine.si.topology import CONTACT, PAD, POINT, TRACK_KINDS, VIA, Edge, NetGraph
from coppernicus.engine.si.via_holes import REACH_MM, TOUCH_MM, via_holes
from coppernicus.engine.si.xsection import GRID_MM, DielectricBand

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


# ====================================================================== along a channel (Task 1.6b)

KIND_PAD, KIND_VIA, KIND_VIA_STUB, KIND_BRANCH, KIND_COPPER = "pad", "via", "via_stub", "branch", "copper"
KIND_SLOT, KIND_NOTCH, KIND_PLANE_SPLIT = "slot", "notch", "plane_split"
KIND_REFERENCE_CHANGE = "reference_change"
KINDS = (KIND_PAD, KIND_VIA, KIND_VIA_STUB, KIND_BRANCH, KIND_COPPER, KIND_SLOT, KIND_NOTCH,
         KIND_PLANE_SPLIT, KIND_REFERENCE_CHANGE)
#: How far (mm) a stitching via or capacitor is searched for round a reference change (judgement:
#: KiPI noise/splits.py's DETOUR_CAP_MM, the longest return detour its PI noise counts, so that SI
#: and PI look as far).
STITCH_SEARCH_RADIUS_MM = 50.0
#: A clearance hole round one of the path's barrels is that barrel's antipad only if its minimum
#: rotated rectangle is no longer than this times its width (judgement: a round or oval antipad is
#: 1 to 1.5; a slot through a via's antipad is longer, and stays a slot).
ANTIPAD_MAX_ASPECT = 2.0
#: Parts of the track's width left uncovered by less than this (mm) are rounding (the noding grid).
GAP_TOL_MM = GRID_MM

SRC_SLOT_D = ("Slot D: Johnson & Graham, High-Speed Digital Design (1993), ch. 5, sec. 5.3 (slotted "
              "ground planes, fig. 5.8), as quoted by C. Furse, ECE 5320 notes 'Grounding': D the "
              "slot's length, the trace crossing its middle. UNVERIFIED (the book was not consulted)")


def slot_crossing_warning(l_h: float) -> str:
    """The warning of every slot crossing with a modelled series L (Task 6.7 X4 ruling): J&G's closed form is
    an order-of-magnitude estimate, and an independent PEEC check on synthetic slots (4 and 8 mm long, 0.5
    to 2 mm wide, 0.1 to 0.8 mm under the trace) gave 2 to 12 times less with D the slot length."""
    return (f"slot crossing: series L {l_h * 1e9:.3g} nH from J&G's closed form, an order-of-magnitude "
            "estimate that may overstate it many times (independent PEEC check on synthetic slots: 2-12× "
            "less); stitch the slot or reroute rather than rely on the value")


BRANCH_NOTE = ("a T node: its arms' lines are their own sections (Tasks 1.4/1.5 on each arm, 2.1); "
               "no junction capacitance")
SRC_FRINGE = ("Pozar, Microwave Engineering, ch. 3 (microstrip: the effective permittivity's "
              "narrow-strip limit (εr + 1)/2). UNVERIFIED (its equation number in the book was not "
              "checked)")

Plane = Tuple[str, str]                 # (net, copper layer name)
_PIECE_SUFFIX = re.compile(r" \(piece \d+\)$")

CHANNEL_ASSUMPTIONS: Tuple[str, ...] = (
    "Regions hold the discontinuities: a pad's, via's or branch's model sits on its Task 1.4 region "
    "(start_mm to end_mm along the path), whose length the region already holds; the line sections "
    "either side, those over a via's clearance hole too, stay line: the via model counts only the via's "
    "own pad, barrel and antipad capacitance ([7.6] over the traversed length), never the line over the "
    "hole.",
    "The line's reference, per side (above and below the track): the nearest copper layer whose "
    "confirmed reference copper (a net listed for that layer) covers the track's whole width in each of "
    "the section's cuts (its start, middle and end); a clearance hole round one of the path's own vias or "
    "plated pads, on a layer its barrel spans, counts as covered (it is that barrel's antipad, in the "
    f"via model) when it holds no other via or hole and is at most {ANTIPAD_MAX_ASPECT:g}:1 (its minimum "
    "rotated rectangle; judgement: an oval antipad, not a slot through it). Unconfirmed copper between the "
    "line and that layer is not a reference (a neighbour in the cuts).",
    "A hole in the reference: the plane under the line (per side) stops and resumes on the same layer and "
    "net within one layer of the path, no other net's plane on that layer in between. A slot when the "
    "copper before and after is one connected piece and the gap lies in one of its holes (Johnson's slot "
    "inductance); a notch when the piece is the same but the gap is open at its outline, and a plane split "
    "when the sides are separate pieces on that layer: no model (warnings; for a split the nearest via of "
    "the net on each side is named).",
    "Slot D (J&G's slot length) is the longer side of the minimum rotated rectangle of the hole crossed "
    "(the slot's own extent: a straight slot's length); W is the narrowest track over it; εr for its "
    "electrical-length check is the series mean between the line and the plane. " + SRC_SLOT_D + ": a G0 "
    "owner item. KiPI's noise/splits.py passes half the gap's longest bounding-box extent instead "
    "(kipi_detour_mm, reported, not used): for a slot crossed at its middle that is D/2, under half this "
    "L. A crossing off the middle keeps D (Task 1.6a: an upper estimate); the distance to the nearer end "
    "is reported (nearer_end_mm).",
    "A reference change (the nearest plane on a side changes net or layer, at a via or along a layer) is "
    "never an ideal return assumed silently: a warning names the nearest element that carries the return "
    f"between the two planes within search_radius_mm (default {STITCH_SEARCH_RADIUS_MM:g} mm, KiPI "
    "noise/splits.py's longest detour counted; judgement), measured from the via's centre, or along a "
    "layer from the middle of the change: for one net on two layers a via or plated pad of that net "
    "spanning both (taken to join that net's copper on every layer it spans; the zone's connection to it "
    "is not checked); for two nets a capacitor with a pad on each (a part whose reference is C and a "
    "digit, KiPI's is_capacitor_ref), placed at the middle of those pads. Its inductance is not modelled "
    "in 0.6: the channel model joins the two references as one ideal 0 V, as the warning says.",
    "At a via the planes before and after are compared as sets: a plane only on one side must reach one "
    "on the other; a plane on both sides carries its return on through the antipad (a stripline entered "
    "from F.Cu over In1.Cu keeps In1.Cu; only B.Cu's return needs a via: warned).",
    "Vias and plated pads (Task 1.6a's split): the pi model over the length the path traverses, between "
    "the copper mid-planes of its entry and exit layers (Task 1.2's barrel length); a stub per side the "
    "barrel goes on past them, from the last traversed mid-plane to the outer face of the barrel's last "
    "copper layer (where the plating ends); a via passed on one layer is all stub. Barrel diameter: the "
    "drill; pad D1: the largest of the via's pads (a plated pad's: its equal-area diameter); antipad D2: "
    "twice the distance from the barrel's centre to the nearest confirmed reference copper surrounding "
    "it, the smallest over the layers the part spans (a 64-gon hole of diameter D gives D cos(π/64)). A "
    "part with no such layer, or a stub with a track on it, has no model (a warning).",
    "εr along a via part: the cuts' dielectric bands (Task 1.4) averaged by thickness over its z range, "
    "outer copper's air left out (the coaxial C of layers along the axis adds in parallel); between a pad "
    "or a line and its plane: the series (harmonic) mean (plates in series).",
    "Pads: a lumped C (Task 1.6a) to the nearest layer whose confirmed reference copper lies under the "
    "pad, h the dielectric between their facing faces (an inner pad: the nearer side; the other is "
    "warned); a rectangle when the pad is one (its minimum rotated rectangle), a disk when its outline is "
    "a regular polygon (twice its vertices' radius), otherwise the rectangle of the pad's area with its "
    "minimum rotated rectangle's aspect ratio (rounded and other shapes, an approximation); on an outer "
    "layer the fringing permittivity is (εr + 1)/2, the field at a conductor edge on a dielectric-air "
    "interface (judgement; " + SRC_FRINGE + "); the solder mask is not in the pad model (air above the "
    "pad's edge), though the line's cuts carry a conformal mask (Task 1.5). "
    "A plated pad's own C to the planes is not modelled (warned); its barrel is.",
    "Branches (Task 1.4's branch regions, and tracks leaving one of the path's pads or vias) are T nodes: "
    "each arm is followed through plain joints to its first pad, via, branch or open end (an open end: "
    "an open stub); its line model is its own sections (Tasks 1.4/1.5 on the arm, 2.1); the junction's "
    "excess capacitance is not modelled (as bends, spec A2).",
    "Copper of the net touching the line at no junction (Task 1.4's copper regions, or a region's items "
    "beyond its nodes) has no model: a warning.",
)


@dataclass(frozen=True)
class Stitch:
    """An element that can carry the return between two planes: a via or plated pad of their net
    ("via", "pad"), or a capacitor joining their nets ("capacitor"); its centre and its distance
    from where the change was measured."""
    kind: str
    item: str
    x_mm: float
    y_mm: float
    distance_mm: float


@dataclass(frozen=True)
class ReturnPath:
    """Where a return current must go at a reference change: from plane ``from_ref`` (net, layer;
    None: the line had no reference) to ``to_ref`` (None: it has none after), through ``stitch``,
    the nearest element within ``search_radius_mm`` of (``x_mm``, ``y_mm``) (None: none there)."""
    from_ref: Optional[Plane]
    to_ref: Optional[Plane]
    x_mm: float
    y_mm: float
    stitch: Optional[Stitch]
    search_radius_mm: float


@dataclass(frozen=True)
class BranchArm:
    """One arm of a T node: from node ``node`` on ``layer``, its track pieces' items, track length,
    and what it ends on (``end``: "open_end", "pad", "via", "branch", or "path"/"loop" where it comes
    back to the path or to itself; ``end_item``: the pad "REF.PIN" or the via's id)."""
    node: int
    layer: str
    items: Tuple[str, ...]
    length_mm: float
    end: str
    end_item: str
    end_node: int


@dataclass(frozen=True)
class Discontinuity:
    """One discontinuity along the path: ``kind`` (one of :data:`KINDS`), its stretch along the
    path's track length (mm; a region's own, a hole's or change's span), the copper layers
    involved (a via: entry, exit; a stub: where it hangs, its far layer; a pad, slot: its layer,
    its plane's), the items, the 1.6a ``model`` (None: no model, said in ``warnings``), the
    Task 1.4 ``region`` index it sits on or the ``sections`` either side of a hole or change,
    measured ``values`` (unit in each key), the ``returns`` of a reference change or split, a
    branch's ``arms``, its warnings and assumptions."""
    kind: str
    start_mm: float
    end_mm: float
    layers: Tuple[str, ...]
    items: Tuple[str, ...]
    model: Optional[Union[ViaModel, ViaStub, PadCapacitance, SlotInductance]] = None
    region: Optional[int] = None
    sections: Tuple[int, ...] = ()
    x_mm: Optional[float] = None
    y_mm: Optional[float] = None
    values: Dict[str, float] = field(default_factory=dict)
    returns: Tuple[ReturnPath, ...] = ()
    arms: Tuple[BranchArm, ...] = ()
    warnings: Tuple[str, ...] = ()
    assumptions: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ChannelDiscontinuities:
    """The discontinuities of one channel path in path order, every warning (each discontinuity's,
    labelled), the assumptions (:data:`CHANNEL_ASSUMPTIONS`), the search radius and f_max used."""
    net: str
    discontinuities: Tuple[Discontinuity, ...]
    warnings: Tuple[str, ...]
    assumptions: Tuple[str, ...]
    search_radius_mm: float
    f_max_hz: Optional[float]

    def of_kind(self, kind: str) -> Tuple[Discontinuity, ...]:
        return tuple(d for d in self.discontinuities if d.kind == kind)


def channel_discontinuities(board: Union[Board, BoardSnapshot], graph: NetGraph, channel: ChannelSections,
                            stackup: SiStackup, *, f_max_hz: Optional[float] = None,
                            search_radius_mm: float = STITCH_SEARCH_RADIUS_MM, joined_holes: bool = False
                            ) -> ChannelDiscontinuities:
    """The discontinuities of ``channel`` (Task 1.4's sections and regions of a path of ``graph``, the
    graph of one net of ``board``), with Task 1.6a's models (module docstring "Along a channel").
    ``stackup``: the SI stackup the sections were cut with. ``f_max_hz`` (optional): the highest
    frequency the models must hold at (their electrical-length and TE11 limits). ``search_radius_mm``:
    how far a stitching via or capacitor is looked for round a reference change. ``joined_holes``: the
    clearance hole of one of the path's own barrels counts as such also where it has grown together with its
    neighbours' (``engine.si.via_holes``), so that a layer change there names its return. Raises
    :class:`InvalidInputError` on a channel not of this graph or board, or a bad f_max or radius."""
    snap = board.snapshot if isinstance(board, Board) else board
    f_max = _f_max(f_max_hz)
    radius = _positive("search_radius_mm", search_radius_mm)
    if channel.net != graph.net or graph.net not in snap.net_names():
        raise InvalidInputError(f"the channel ({channel.net!r}) is not of this graph's net ({graph.net!r}) "
                                "on this board")
    for st in channel.path.steps:
        e = st.edge
        if not (0 <= e.id < len(graph.edges)) or graph.edges[e.id] != e:
            raise InvalidInputError(f"the channel's path is not a path of this graph (edge {e.id})")
    return _Finder(snap, graph, channel, stackup, f_max, radius, joined_holes).run()


# ---------------------------------------------------------------------- helpers

def _plane(p: Optional[Plane]) -> str:
    return "no reference" if p is None else f"{p[0]} ({p[1]})"


def _mrr(geom) -> Tuple[float, float, Tuple[float, float], Tuple[float, float]]:
    """The minimum rotated rectangle of ``geom``: its long and short sides, the long side's unit
    direction, its centre."""
    r = geom.minimum_rotated_rectangle
    pts = list(r.exterior.coords)[:4] if isinstance(r, Polygon) else list(r.coords)
    if len(pts) < 3:                                          # a segment or a point
        (x0, y0), (x1, y1) = pts[0], pts[-1]
        n = math.hypot(x1 - x0, y1 - y0)
        d = ((x1 - x0) / n, (y1 - y0) / n) if n > 0 else (1.0, 0.0)
        return n, 0.0, d, ((x0 + x1) / 2, (y0 + y1) / 2)
    (x0, y0), (x1, y1), (x2, y2) = pts[:3]
    a, b = math.hypot(x1 - x0, y1 - y0), math.hypot(x2 - x1, y2 - y1)
    c = r.centroid
    if a >= b:
        return a, b, ((x1 - x0) / a, (y1 - y0) / a), (c.x, c.y)
    return b, a, ((x2 - x1) / b, (y2 - y1) / b), (c.x, c.y)


def _mean_eps(bands: Sequence[DielectricBand], z0: float, z1: float, harmonic: bool) -> Optional[float]:
    """εr over z0..z1 from the bands, weighted by thickness (``harmonic``: the series mean); the gaps
    between bands (outer copper's air) are left out. None where no band overlaps."""
    lo, hi = min(z0, z1), max(z0, z1)
    num = den = 0.0
    for b in bands:
        t = min(hi, b.z1_mm) - max(lo, b.z0_mm)
        if t > 0:
            num += t
            den += t / b.epsilon_r if harmonic else t * b.epsilon_r
    if num <= 0:
        return None
    return num / den if harmonic else den / num


def _run_model(what: str, fn, *args, **kw):
    """A 1.6a model, or (None, the reason) where it gives none."""
    try:
        return fn(*args, **kw), None
    except DiscontinuityError as err:
        return None, f"{what}: no model: {err}"


class _Finder:
    """The walk of one channel (see :func:`channel_discontinuities`)."""

    def __init__(self, snap: BoardSnapshot, graph: NetGraph, cs: ChannelSections, stackup: SiStackup,
                 f_max: Optional[float], radius: float, joined: bool = False):
        self.joined = joined
        self.snap, self.graph, self.cs, self.f_max, self.radius = snap, graph, cs, f_max, radius
        self.copper = sorted(snap.stackup.copper, key=lambda c: c.index)
        self.k = {c.name: i for i, c in enumerate(self.copper)}
        self.cu_layer = {c.name: c for c in self.copper}
        self.bands = dielectric_bands(snap, stackup)
        self.listed = cs.reference_nets
        self.forward = {st.edge.id: st.forward for st in cs.path.steps}
        self.path_edges = {st.edge.id for st in cs.path.steps}
        self.pad_index = {p.id: i for i, p in enumerate(snap.pads)}
        self.via_index = {(v.id or f"via#{i}"): i for i, v in enumerate(snap.vias)}
        self.redundant = {it for i in cs.issues if i.kind == REDUNDANT_COPPER for it in i.items}
        self.item_nodes: Dict[Tuple[str, str], List[int]] = {}
        for n in graph.nodes:
            if n.kind in (PAD, VIA):
                self.item_nodes.setdefault((n.kind, n.item), []).append(n.id)
        self.barrels = self._path_barrels()
        self.holes = [tuple(v.position) for v in snap.vias] + [tuple(p.position) for p in snap.pads
                                                              if max(p.drill_mm) > 0]
        self._cu: Dict[Plane, object] = {}
        self._filled: Dict[Plane, Tuple[object, List[Polygon]]] = {}
        self._side: Dict[Tuple[int, int], Optional[Plane]] = {}
        self._cut_cache: Dict[int, list] = {}
        self.out: List[Discontinuity] = []

    # ------------------------------------------------------------------ geometry
    def _path_barrels(self) -> List[Tuple[Tuple[float, float], frozenset]]:
        """(position, KiCad layer ids its barrel spans) of the path's vias and plated pads."""
        out = []
        for n in self.cs.path.nodes:
            node = self.graph.nodes[n]
            if node.kind == VIA and node.item in self.via_index:
                v = self.snap.vias[self.via_index[node.item]]
                out.append((tuple(v.position), frozenset(v.layers)))
            elif node.kind == PAD and node.item in self.pad_index:
                p = self.snap.pads[self.pad_index[node.item]]
                if p.pad_type == "pth":
                    ids = [c.id for c in self._span_of_pad(p)]
                    out.append((tuple(p.position), frozenset(ids)))
        return out

    def _span_of_pad(self, p) -> List:
        ks = [self.k[c.name] for c in self.copper if c.id in p.shapes]
        return self.copper[min(ks):max(ks) + 1] if ks else []

    def cu(self, plane: Plane):
        """The copper of ``plane``'s net on its layer (drills not cut: a via of the net is copper)."""
        if plane not in self._cu:
            g = net_layer_copper(self.snap, plane[0], self.cu_layer[plane[1]].id, cut_drills=False)
            shapely.prepare(g)
            self._cu[plane] = g
        return self._cu[plane]

    def filled(self, plane: Plane) -> Tuple[object, List[Polygon]]:
        """``plane``'s copper with the antipads of the path's own barrels filled, and its pieces."""
        if plane not in self._filled:
            g = self.cu(plane)
            lid = self.cu_layer[plane[1]].id
            fills = [Polygon(ring) for part in shapely.get_parts(g) for ring in part.interiors
                     if self._own_antipad(Polygon(ring), lid)
                     or (self.joined and self._own_joined(Polygon(ring), lid, plane[0]))]
            f = shapely.union_all([g] + fills) if fills else g
            parts = [p for p in shapely.get_parts(f) if not p.is_empty]
            for p in parts:
                shapely.prepare(p)
            shapely.prepare(f)
            self._filled[plane] = (f, parts)
        return self._filled[plane]

    def _own_antipad(self, hole: Polygon, layer_id: int) -> bool:
        own = [xy for xy, ids in self.barrels if layer_id in ids and hole.contains(Point(xy))]
        if not own:
            return False
        for q in self.holes:
            if hole.contains(Point(q)) and not any(math.dist(q, o) <= GRID_MM for o in own):
                return False
        long, short, _, _ = _mrr(hole)
        return short > 0 and long / short <= ANTIPAD_MAX_ASPECT

    def _own_joined(self, hole: Polygon, layer_id: int, net: str) -> bool:
        return any(layer_id in ids and hole.contains(Point(xy)) and any(
            h.polygon.buffer(2 * TOUCH_MM).covers(hole)
            for h in via_holes(self.snap).at(layer_id, [net], Point(xy), REACH_MM))
            for xy, ids in self.barrels)

    def path_xy(self, p: float) -> Tuple[float, float]:
        """The centre-line point at ``p`` mm along the path's track."""
        off, last = 0.0, None
        for st in self.cs.path.steps:
            e = st.edge
            if e.kind not in TRACK_KINDS:
                continue
            last = (e, st.forward)
            if p <= off + e.length_mm:
                return cut_point_mm(e, st.forward, min(max(p - off, 0.0), e.length_mm))
            off += e.length_mm
        if last is None:
            node = self.graph.nodes[self.cs.path.nodes[0]]
            return node.xy_mm
        return cut_point_mm(last[0], last[1], last[0].length_mm)

    # ------------------------------------------------------------------ cuts
    def _cuts(self, s: Section):
        """(cut, edge, forward, s along the piece) of the section's cuts: the one cut of a uniform
        section (at its longest piece's middle), else its start, middle and end."""
        if s.index not in self._cut_cache:
            self._cut_cache[s.index] = self._section_cuts(s)
        return self._cut_cache[s.index]

    def _section_cuts(self, s: Section):
        if s.uniform:
            p = max(s.pieces, key=lambda q: q.end_mm - q.start_mm)
            e = self.graph.edges[p.edge]
            return [(s.cut, e, self.forward[p.edge], (p.start_mm + p.end_mm) / 2)]
        half, acc = s.length_mm / 2, 0.0
        mid = None
        for p in s.pieces:
            L = p.end_mm - p.start_mm
            if mid is None and acc + L >= half:
                mid = (p, p.start_mm + (half - acc))
            acc += L
        first, last = s.pieces[0], s.pieces[-1]
        mid = mid or (last, last.end_mm)
        e = self.graph.edges
        return [(s.cut_start, e[first.edge], self.forward[first.edge], first.start_mm),
                (s.cut, e[mid[0].edge], self.forward[mid[0].edge], mid[1]),
                (s.cut_end, e[last.edge], self.forward[last.edge], last.end_mm)]

    def gaps(self, s: Section, plane: Plane, middle_only: bool = False) -> List[Tuple[float, float]]:
        """The points (board xy) in the middle of each part of the track's width the plane's copper
        leaves uncovered in the section's cuts, the path's own antipads not counted."""
        net, layer = plane
        w2 = s.width_mm / 2
        out = []
        cuts = self._cuts(s)
        if middle_only and len(cuts) == 3:
            cuts = cuts[1:2]
        filled, _ = self.filled(plane)
        for cut, e, fwd, sp in cuts:
            ivs = sorted((c.u0_mm, c.u1_mm) for c in cut.copper if c.net == net and c.layer == layer)
            cur, holes = -w2, []
            for a, b in ivs:
                if a > cur + GAP_TOL_MM and cur < w2:
                    holes.append((cur, min(a, w2)))
                cur = max(cur, b)
            if cur < w2 - GAP_TOL_MM:
                holes.append((cur, w2))
            for a, b in holes:
                if b - a <= GAP_TOL_MM:
                    continue
                xy = cut_point_mm(e, fwd, sp, (a + b) / 2)
                if not shapely.dwithin(filled, Point(xy), GRID_MM):
                    out.append(xy)
        return out

    def side(self, i: int, s: Section, sign: int) -> Optional[Plane]:
        """The nearest plane covering the track on one side (sign -1: above, +1: below)."""
        key = (i, sign)
        if key not in self._side:
            k = self.k[s.layer]
            found = None
            j = k + sign
            while found is None and 0 <= j < len(self.copper):
                name = self.copper[j].name
                for net in self.listed.get(name, ()):
                    if not self.gaps(s, (net, name)):
                        found = (net, name)
                        break
                j += sign
            self._side[key] = found
        return self._side[key]

    # ------------------------------------------------------------------ stitching
    def stitch_same_net(self, net: str, layers: Sequence[str], xy, piece=None) -> Optional[Stitch]:
        """The nearest via or plated pad of ``net`` spanning every layer of ``layers`` (and lying on
        ``piece``, when given) within the radius of ``xy``."""
        want = {self.cu_layer[x].id for x in layers}
        cands = []
        for i, v in enumerate(self.snap.vias):
            if v.net == net and want <= set(v.layers):
                cands.append(("via", v.id or f"via#{i}", tuple(v.position)))
        for p in self.snap.pads:
            if p.net == net and p.pad_type == "pth" and want <= {c.id for c in self._span_of_pad(p)}:
                cands.append(("pad", p.label, tuple(p.position)))
        if piece is not None:
            cands = [c for c in cands if shapely.dwithin(piece, Point(c[2]), GRID_MM)]
        return self._nearest(cands, xy)

    def stitch_caps(self, a: str, b: str, xy) -> Optional[Stitch]:
        """The nearest capacitor with a pad on net ``a`` and one on net ``b``, at the middle of those
        two pads, within the radius of ``xy``."""
        by_ref: Dict[str, Dict[str, List]] = {}
        for p in self.snap.pads:
            if p.footprint and is_capacitor_ref(p.footprint) and p.net in (a, b):
                by_ref.setdefault(p.footprint, {}).setdefault(p.net, []).append(p.position)
        cands = []
        for ref, nets in by_ref.items():
            if a in nets and b in nets:
                pa, pb = min(nets[a]), min(nets[b])
                cands.append(("capacitor", ref, ((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2)))
        return self._nearest(cands, xy)

    def _nearest(self, cands, xy) -> Optional[Stitch]:
        best = None
        for kind, item, pos in cands:
            d = math.dist(pos, xy)
            if d <= self.radius and (best is None or (d, item) < (best.distance_mm, best.item)):
                best = Stitch(kind, item, float(pos[0]), float(pos[1]), d)
        return best

    def return_path(self, a: Optional[Plane], b: Optional[Plane], xy) -> Tuple[ReturnPath, str]:
        """The return from ``a`` to ``b`` and its sentence."""
        r = self.radius
        if a is None or b is None:
            text = (f"it had no reference before, so the return on {_plane(b)} has no plane to come from"
                    if a is None else
                    f"no reference after, so the return on {_plane(a)} has no plane to go on in")
            return ReturnPath(a, b, float(xy[0]), float(xy[1]), None, r), text
        if a[0] == b[0]:
            st = self.stitch_same_net(a[0], (a[1], b[1]), xy)
            what = f"via or plated pad of {a[0]} joining {a[1]} and {b[1]}"
        else:
            st = self.stitch_caps(a[0], b[0], xy)
            what = f"capacitor joining {a[0]} and {b[0]}"
        if st is None:
            text = (f"the return on {_plane(a)} must reach {_plane(b)}: no {what} within {r:g} mm of "
                    f"({xy[0]:.3f}, {xy[1]:.3f}) mm; the channel model joins the two as one ideal 0 V, a "
                    "return the board does not provide nearby")
        else:
            text = (f"the return on {_plane(a)} must reach {_plane(b)}: nearest {what}: {st.item}, "
                    f"{st.distance_mm:.4g} mm away (searched within {r:g} mm); the channel model joins the "
                    f"two as one ideal 0 V (the detour through {st.item} and its inductance are not "
                    "modelled in 0.6)")
        return ReturnPath(a, b, float(xy[0]), float(xy[1]), st, r), text

    # ------------------------------------------------------------------ the walk
    def add(self, d: Discontinuity):
        self.out.append(d)

    def run(self) -> ChannelDiscontinuities:
        for ri, region in enumerate(self.cs.regions):
            self._region(ri, region)
        self._layer_changes()
        self._along_layers()
        ordered = sorted(enumerate(self.out), key=lambda t: (t[1].start_mm, t[0]))
        items = tuple(d for _, d in ordered)
        warnings = tuple(w for d in items for w in d.warnings)
        return ChannelDiscontinuities(self.cs.net, items, warnings, CHANNEL_ASSUMPTIONS, self.radius,
                                      self.f_max)

    # ------------------------------------------------------------------ regions
    def _region(self, ri: int, region):
        a, b = region.start_mm, region.end_mm
        where = f"({a:.3f} to {b:.3f} mm along the path)"
        if not region.nodes:
            items = tuple(dict.fromkeys(_PIECE_SUFFIX.sub("", it) for it in region.items))
            self.add(Discontinuity(KIND_COPPER, a, b, (), items, None, ri, warnings=(
                f"copper of {self.cs.net} ({', '.join(items)}) {where}: touches the line where the "
                "topology has no junction: no model (its capacitance is not counted)",)))
            return
        groups: List[Tuple[str, str, List[int]]] = []
        for n in region.nodes:
            node = self.graph.nodes[n]
            key = (node.kind, node.item if node.kind != POINT else f"point {n}")
            if groups and groups[-1][:2] == key:
                groups[-1][2].append(n)
            else:
                groups.append((key[0], key[1], [n]))
        known = set()
        for kind, item, nodes in groups:
            if kind == POINT:
                arms = self._arms_at(nodes[0])
                known |= {it for arm in arms for it in arm.items}
                self.add(self._branch(ri, region, nodes[0], arms))
                continue
            known.add(item)
            if kind == PAD:
                p = self.snap.pads[self.pad_index[item]]
                if p.pad_type == "pth":
                    self._barrel(ri, region, PAD, item, nodes, known)
                else:
                    self.add(self._pad(ri, region, p, nodes[0]))
                    arms = [arm for m in self.item_nodes.get((PAD, item), []) for arm in self._arms_at(m)]
                    known |= {it for arm in arms for it in arm.items}
                    if arms:
                        self.add(self._branch(ri, region, nodes[0], arms))
            else:
                self._barrel(ri, region, VIA, item, nodes, known)
        extra = sorted({_PIECE_SUFFIX.sub("", it) for it in region.items} - known)
        if extra:
            self.add(Discontinuity(KIND_COPPER, a, b, (), tuple(extra), None, ri, warnings=(
                f"copper of {self.cs.net} ({', '.join(extra)}) {where}: touches the line in this region "
                "beside its pads, vias and branches: no model (its capacitance is not counted)",)))

    def _pad(self, ri, region, p, n: int) -> Discontinuity:
        node = self.graph.nodes[n]
        layer = node.layer
        a, b = region.start_mm, region.end_mm
        label = f"pad {p.label} on {layer} ({a:.3f} to {b:.3f} mm along the path)"
        geoms = [g for q in p.shapes.get(node.layer_id, []) if (g := poly_to_shapely(q)) is not None]
        shape = shapely.union_all(geoms) if geoms else Polygon()
        base = dict(region=ri, x_mm=float(p.position[0]), y_mm=float(p.position[1]))
        if shape.is_empty or shape.area <= 0:
            return Discontinuity(KIND_PAD, a, b, (layer,), (p.id,), None, warnings=(
                f"{label}: no model: it has no copper outline on {layer}",), **base)
        k = self.k[layer]
        found = []
        for sign in (1, -1):                                  # below first at a tie
            j = k + sign
            while 0 <= j < len(self.copper):
                name = self.copper[j].name
                hit = next(((net, name) for net in self.listed.get(name, ())
                            if self.cu((net, name)).intersects(shape)), None)
                if hit is not None:
                    found.append((sign, hit))
                    break
                j += sign
        if not found:
            return Discontinuity(KIND_PAD, a, b, (layer,), (p.id,), None, warnings=(
                f"{label}: no model: no reference plane under it (no confirmed reference copper under "
                "its copper on any layer)",), **base)
        me = self.cu_layer[layer]

        def gap(sign, plane):
            other = self.cu_layer[plane[1]]
            return me.z_bottom_mm - other.z_top_mm if sign > 0 else other.z_bottom_mm - me.z_top_mm
        sign, plane = min(found, key=lambda t: (gap(*t), -t[0]))
        other = self.cu_layer[plane[1]]
        h = gap(sign, plane)
        z0, z1 = (other.z_top_mm, me.z_bottom_mm) if sign > 0 else (me.z_top_mm, other.z_bottom_mm)
        eps = _mean_eps(self.bands, z0, z1, harmonic=True) or 1.0
        outer = k in (0, len(self.copper) - 1)
        eps_f = (eps + 1.0) / 2.0 if outer else None
        kw, note = self._pad_shape(shape)
        warnings, assumptions = [], [note]
        model, why = _run_model(f"{label}", pad_capacitance, h, eps, eps_r_fringe=eps_f,
                                f_max_hz=self.f_max, **kw)
        if model is None:
            warnings.append(why)
        else:
            warnings += [f"{label}: {w}" for w in model.warnings]
            assumptions += list(model.assumptions)
        covered = self.cu(plane).intersection(shape).area / shape.area
        if covered < 1.0 - 1e-9:
            warnings.append(f"{label}: only {covered:.1%} of it lies over {_plane(plane)}: its C is for the "
                            "whole pad (an upper estimate)")
        for _, pl2 in found:
            if pl2 != plane:
                warnings.append(f"{label}: it also faces {_plane(pl2)} on its other side: its C to that "
                                "plane is not counted (a low estimate)")
        values = {"height_mm": h, "eps_r": eps, "area_mm2": shape.area, "covered_fraction": covered}
        return Discontinuity(KIND_PAD, a, b, (layer, plane[1]), (p.id,), model, values=values,
                             warnings=tuple(warnings), assumptions=tuple(assumptions), **base)

    @staticmethod
    def _pad_shape(shape) -> Tuple[dict, str]:
        long, short, _, _ = _mrr(shape)
        area = shape.area
        if isinstance(shape, Polygon) and not shape.interiors and long * short > 0 \
                and abs(area - long * short) <= 1e-9 * long * short:
            return dict(width_mm=short, length_mm=long), "pad shape: a rectangle (its own outline)"
        if isinstance(shape, Polygon) and len(shape.exterior.coords) > 16:
            c = shape.centroid
            r = [math.hypot(x - c.x, y - c.y) for x, y in list(shape.exterior.coords)[:-1]]
            if max(r) - min(r) <= 1e-6 * max(r):
                return dict(diameter_mm=2 * max(r)), "pad shape: a disk (a regular polygon outline)"
        f = math.sqrt(area / (long * short)) if long * short > 0 else 1.0
        return (dict(width_mm=short * f, length_mm=long * f),
                f"pad shape: approximated by the rectangle of its area ({area:.6g} mm2) with its minimum "
                f"rotated rectangle's aspect ratio ({long:.4g} x {short:.4g} mm)")

    def _walls(self, xy, layers: Sequence) -> Dict[str, float]:
        """Per layer of ``layers``: the distance (mm) from ``xy`` to the nearest copper of a net confirmed
        for that layer that surrounds it there (none: the layer is left out)."""
        out = {}
        pt = Point(xy)
        for lay in layers:
            best = None
            for net in self.listed.get(lay.name, ()):
                g = self.cu((net, lay.name))
                if g.is_empty or shapely.dwithin(g, pt, GRID_MM):
                    continue
                if any(Polygon(part.exterior).contains(pt) for part in shapely.get_parts(g)):
                    d = g.distance(pt)
                    best = d if best is None else min(best, d)
            if best is not None:
                out[lay.name] = best
        return out

    def _barrel(self, ri, region, kind: str, item: str, nodes: List[int], known: set):
        a, b = region.start_mm, region.end_mm
        if kind == VIA:
            v = self.snap.vias[self.via_index[item]]
            xy, label = tuple(v.position), f"via {item}"
            span = [c for c in self.copper if c.id in v.layers]
            drill = v.drill_mm
            pads = [v.pad_diameter(c.id) for c in span]
            pad_d = max([drill] + pads)
            slotted = False
        else:
            p = self.snap.pads[self.pad_index[item]]
            xy, label = tuple(p.position), f"plated pad {p.label}"
            span = self._span_of_pad(p)
            dx, dy = p.drill_mm
            slotted = abs(dx - dy) > GRID_MM
            drill = max(dx, dy)
            areas = [shapely.union_all([g for q in p.shapes[c.id]
                                        if (g := poly_to_shapely(q)) is not None]).area
                     for c in span if c.id in p.shapes]
            pad_d = max([drill] + [2 * math.sqrt(x / math.pi) for x in areas])
        entry, exit_ = self.graph.nodes[nodes[0]].layer, self.graph.nodes[nodes[-1]].layer
        where = f"{label} ({a:.3f} to {b:.3f} mm along the path)"
        base = dict(region=ri, x_mm=float(xy[0]), y_mm=float(xy[1]))
        if not span:
            self.add(Discontinuity(KIND_VIA, a, b, (entry, exit_), (item,), None, warnings=(
                f"{where}: no model: it spans no copper layer of the stackup",), **base))
            return
        ka, kb = self.k[entry], self.k[exit_]
        lo, hi = min(ka, kb), max(ka, kb)
        top, bot = self.k[span[0].name], self.k[span[-1].name]
        walls = self._walls(xy, span)
        values = {f"antipad_diameter_mm@{n}": 2 * r for n, r in walls.items()}
        common = [f"{label}: barrel {drill:g} mm (the drill), pad D1 {pad_d:g} mm, spans "
                  f"{span[0].name} to {span[-1].name}; antipads (twice the distance to the surrounding "
                  "reference copper): " + (", ".join(f"{n} {2 * r:.6g} mm" for n, r in walls.items())
                                           or "none")]
        if kind == PAD:
            common.append(f"{label}: its pad's own C to the planes is not modelled (only its barrel)")
        # arms leaving the barrel's nodes: at the traversed layers a T node, past them the stub is no stub
        arms = [arm for m in self.item_nodes.get((kind, item), []) for arm in self._arms_at(m)]
        known |= {it for arm in arms for it in arm.items}
        hanging = {self.k[arm.layer] for arm in arms}
        contacts = sorted({self.graph.nodes[e.b if e.a == m else e.a].item
                           for m in self.item_nodes.get((kind, item), []) for e in self.graph.incident(m)
                           if e.kind == CONTACT and e.id not in self.path_edges})

        def part(z0, z1, k0, k1, stub: bool):
            """The model of the barrel between z0 and z1 spanning stack indices k0..k1."""
            inside = [walls[c.name] for c in span if k0 <= self.k[c.name] <= k1 and c.name in walls]
            eps = _mean_eps(self.bands, z0, z1, harmonic=False)
            length = abs(z1 - z0)
            what = f"{where} {'stub' if stub else 'traversed part'}"
            if slotted:
                return None, (f"{what}: no model: a slotted hole ({dx:g} x {dy:g} mm) is not a round "
                              "barrel"), {}
            if not inside:
                return None, (f"{what}: no model: no confirmed reference copper surrounds it on the "
                              "layers it crosses (no antipad wall: [7.6] and the coaxial stub need one)"), {}
            if eps is None:
                return None, f"{what}: no model: no dielectric along it", {}
            d2 = 2 * min(inside)
            vals = {"length_mm": length, "antipad_diameter_mm": d2, "eps_r": eps}
            if stub:
                m, why = _run_model(what, via_stub, length, drill, d2, eps, f_max_hz=self.f_max)
            else:
                m, why = _run_model(what, via_model, length, drill, pad_d, d2, eps, f_max_hz=self.f_max)
            return m, why, vals

        def emit(kind_, layers_, model, why, vals, extra_warn=()):
            warnings = list(extra_warn)
            assumptions = list(common)
            if model is None:
                warnings.append(why)
            else:
                prefix = f"{where} {'stub' if kind_ == KIND_VIA_STUB else 'traversed part'}"
                warnings += [f"{prefix}: {w}" for w in model.warnings]
                assumptions += list(model.assumptions)
            self.add(Discontinuity(kind_, a, b, layers_, (item,), model, values={**values, **vals},
                                   warnings=tuple(warnings), assumptions=tuple(assumptions), **base))

        if lo < hi:
            z_a, z_b = self.cu_layer[entry].z_mid_mm, self.cu_layer[exit_].z_mid_mm
            m, why, vals = part(z_a, z_b, lo, hi, stub=False)
            emit(KIND_VIA, (entry, exit_), m, why, vals,
                 [f"{where}: joined by a via-in-pad contact to {', '.join(contacts)}: not modelled"]
                 if contacts else [])
        for k_end, k_far, sign in ((lo, top, -1), (hi, bot, 1)):
            if k_far == k_end:
                continue
            attach, far = self.copper[k_end], self.copper[k_far]
            z_end = far.z_top_mm if sign < 0 else far.z_bottom_mm
            on_it = sorted(self.copper[x].name for x in hanging if (x - k_end) * sign > 0)
            if on_it:
                emit(KIND_VIA_STUB, (attach.name, far.name), None,
                     f"{where} stub: no model: track(s) leave the barrel past {attach.name} (on "
                     f"{', '.join(on_it)}): a branch through the via, not an open stub", {})
                continue
            m, why, vals = part(attach.z_mid_mm, z_end, min(k_end, k_far), max(k_end, k_far), stub=True)
            emit(KIND_VIA_STUB, (attach.name, far.name), m, why, vals)
        if arms:                                  # a T node; arms past the traversed layers hang on a stub
            self.add(self._branch(ri, region, nodes[0], arms, (lo, hi)))

    # ------------------------------------------------------------------ branches
    def _arms_at(self, n: int) -> List[BranchArm]:
        """The arms leaving node ``n`` by track pieces not on the path (redundant copper left out)."""
        out = []
        for e in self.graph.incident(n):
            if e.kind in TRACK_KINDS and e.id not in self.path_edges and e.item not in self.redundant:
                out.append(self._arm(n, e))
        return out

    def _arm(self, n: int, e: Edge) -> BranchArm:
        items: List[str] = []
        length, prev, seen = 0.0, n, {n}
        while True:
            if e.item not in items:
                items.append(e.item)
            length += e.length_mm
            v = e.b if e.a == prev else e.a
            node = self.graph.nodes[v]
            done = None
            if node.kind == PAD:
                done = ("pad", f"{node.ref}.{node.pin}" if node.ref else node.item)
            elif node.kind == VIA:
                done = ("via", node.item)
            elif v in self.cs.path.nodes:
                done = ("path", "")
            elif v in seen:
                done = ("loop", "")
            if done is None:
                nxt = [x for x in self.graph.incident(v)
                       if x.id != e.id and x.kind in TRACK_KINDS and x.item not in self.redundant]
                if not nxt:
                    done = ("open_end", "")
                elif len(nxt) > 1:
                    done = ("branch", "")
            if done is not None:
                return BranchArm(n, self.graph.nodes[n].layer, tuple(items), length, done[0], done[1], v)
            seen.add(v)
            prev, e = v, nxt[0]

    def _branch(self, ri, region, n: int, arms: List[BranchArm],
                traversed: Optional[Tuple[int, int]] = None) -> Discontinuity:
        """A T node at ``n`` with its ``arms``; at a barrel, ``traversed`` (the stack indices the path
        traverses) marks the arms that hang on one of its stubs."""
        node = self.graph.nodes[n]
        a, b = region.start_mm, region.end_mm
        notes = [f"arm {', '.join(arm.items)} on {arm.layer}: {arm.length_mm:.6g} mm of track to "
                 + {"open_end": "an open end (an open stub)", "pad": f"pad {arm.end_item}",
                    "via": f"via {arm.end_item} (not followed further)", "branch": "another branch",
                    "path": "the path again (a loop)", "loop": "itself (a loop)"}[arm.end]
                 + (" (it leaves the barrel past the traversed layers: through the barrel's stub)"
                    if traversed and not traversed[0] <= self.k[arm.layer] <= traversed[1] else "")
                 for arm in arms]
        return Discontinuity(KIND_BRANCH, a, b, (node.layer,), tuple(it for arm in arms for it in arm.items),
                             None, ri, x_mm=node.x_mm, y_mm=node.y_mm, arms=tuple(arms),
                             assumptions=tuple([BRANCH_NOTE] + notes))

    # ------------------------------------------------------------------ references at layer changes
    def _sides(self, i: int, s: Section) -> List[Plane]:
        return [p for p in (self.side(i, s, -1), self.side(i, s, 1)) if p is not None]

    def _layer_changes(self):
        secs = self.cs.sections
        for i in range(len(secs) - 1):
            s, t = secs[i], secs[i + 1]
            if s.layer == t.layer:
                continue
            inside = [ri for ri, r in enumerate(self.cs.regions)
                      if r.start_mm >= s.end_mm - 1e-9 and r.end_mm <= t.start_mm + 1e-9]
            barrels = [ri for ri in inside if any(self.graph.nodes[n].kind in (PAD, VIA)
                                                  for n in self.cs.regions[ri].nodes)]
            ri = (barrels or inside or [None])[-1]
            region = self.cs.regions[ri] if ri is not None else None
            before, after = self._sides(i, s), self._sides(i + 1, t)
            if set(before) == set(after):
                continue
            items = tuple(dict.fromkeys(it for its in (region.node_items if region else ()) for it in its))
            xy = None
            if region is not None:
                for n in region.nodes:
                    node = self.graph.nodes[n]
                    if node.kind in (PAD, VIA):
                        xy = node.xy_mm
                        break
            if xy is None:
                xy = self.path_xy((s.end_mm + t.start_mm) / 2)
            a, b = (region.start_mm, region.end_mm) if region is not None else (s.end_mm, t.start_mm)
            where = (f"at {'/'.join(items) or 'the layer change'} ({a:.3f} to {b:.3f} mm along the path, "
                     f"{s.layer} to {t.layer})")
            pairs: List[Tuple[Optional[Plane], Optional[Plane]]] = []
            for g in after:
                if g not in before:
                    pairs.append(self._closest_pair(before, [g], xy) if before else (None, g))
            for lost in before:
                if lost not in after:
                    pair = self._closest_pair([lost], after, xy) if after else (lost, None)
                    if pair not in pairs:
                        pairs.append(pair)
            returns, warnings = [], []
            for x, y in pairs:
                rp, text = self.return_path(x, y, xy)
                returns.append(rp)
                warnings.append(f"reference change {where}: {text}")
            self.add(Discontinuity(KIND_REFERENCE_CHANGE, a, b, (s.layer, t.layer), items, None, ri,
                                   (s.index, t.index), float(xy[0]), float(xy[1]),
                                   returns=tuple(returns), warnings=tuple(warnings)))

    def _closest_pair(self, froms: Sequence[Plane], tos: Sequence[Plane], xy) -> Tuple[Plane, Plane]:
        """Of the (from, to) pairs, the one whose stitching element is nearest (none found: the first)."""
        best, best_d = None, math.inf
        for x in froms:
            for y in tos:
                rp, _ = self.return_path(x, y, xy)
                d = rp.stitch.distance_mm if rp.stitch is not None else math.inf
                if best is None or d < best_d:
                    best, best_d = (x, y), d
        return best

    # ------------------------------------------------------------------ references along a layer
    def _along_layers(self):
        runs: List[List[Tuple[int, Section]]] = []
        for i, s in enumerate(self.cs.sections):
            if runs and runs[-1][-1][1].layer == s.layer:
                runs[-1].append((i, s))
            else:
                runs.append([(i, s)])
        for run in runs:
            changes: Dict[Tuple[int, int], List[Tuple[Optional[Plane], Optional[Plane]]]] = {}
            for sign in (-1, 1):
                v = [self.side(i, s, sign) for i, s in run]
                for ev in _side_events(v):
                    if ev[0] == "gap":
                        self._hole(run, ev[1], ev[2], ev[3])
                    else:
                        changes.setdefault((ev[3], ev[4]), []).append((ev[1], ev[2]))
            for (k, j), pairs in sorted(changes.items()):
                self._change(run, k, j, pairs)

    def _change(self, run, k: int, j: int, pairs):
        s, t = run[k][1], run[j][1]
        a, b = s.end_mm, t.start_mm               # adjacent sections: a point; a stretch with none: it
        xy = self.path_xy((a + b) / 2)
        returns, warnings = [], []
        for x, y in pairs:
            rp, text = self.return_path(x, y, xy)
            returns.append(rp)
            if x is None:
                head = f"the line reaches {_plane(y)} at {a:.3f} mm along the path on {s.layer}"
            elif y is None:
                head = f"the line leaves its reference {_plane(x)} at {a:.3f} mm along the path on {s.layer}"
            else:
                head = (f"the line's reference changes from {_plane(x)} to {_plane(y)} between {a:.3f} and "
                        f"{b:.3f} mm along the path on {s.layer}")
            warnings.append(f"reference change: {head}: {text}")
        layers = tuple(dict.fromkeys([s.layer] + [p[1] for x, y in pairs for p in (x, y) if p is not None]))
        self.add(Discontinuity(KIND_REFERENCE_CHANGE, a, b, layers, (), None, None,
                               (s.index, t.index), float(xy[0]), float(xy[1]), returns=tuple(returns),
                               warnings=tuple(warnings)))

    def _hole(self, run, plane: Plane, k: int, j: int):
        """The plane under the line stops after run[k] and resumes at run[j]: slot, notch or split."""
        s, t = run[k][1], run[j][1]
        a, b = s.end_mm, t.start_mm
        filled, parts = self.filled(plane)
        between = [x for _, x in run[k + 1:j]]

        def piece(sec: Section) -> Optional[int]:
            cuts = self._cuts(sec)
            cut, e, fwd, sp = cuts[len(cuts) // 2]
            pt = Point(cut_point_mm(e, fwd, sp))
            return next((i for i, p in enumerate(parts) if shapely.dwithin(p, pt, GRID_MM)), None)
        pa, pb = piece(s), piece(t)
        gap_pt = next((xy for x in between for xy in self.gaps(x, plane, middle_only=True)), None)
        if gap_pt is None:
            gap_pt = next((xy for x in between for xy in self.gaps(x, plane)), None)
        where = f"{_plane(plane)} under the line from {a:.3f} to {b:.3f} mm along the path on {s.layer}"
        seen = sorted({_plane(self.side(i, x, 1 if self.k[plane[1]] > self.k[s.layer] else -1))
                       for i, x in run[k + 1:j]})
        seen_note = f"over the gap the line's nearest reference on that side is {', '.join(seen)}"
        layers = (s.layer, plane[1])
        secs = (s.index, t.index)
        width = min(x.width_mm for x in between) if between else s.width_mm
        if pa is not None and pa == pb:
            hole = None
            if gap_pt is not None:
                hole = next((Polygon(r) for r in parts[pa].interiors
                             if Polygon(r).contains(Point(gap_pt))), None)
            if hole is None:
                xy = self.path_xy((a + b) / 2)
                self.add(Discontinuity(KIND_NOTCH, a, b, layers, (), None, None, secs, float(xy[0]),
                                       float(xy[1]), assumptions=(seen_note,), warnings=(
                    f"notch in {where}: the gap is open at the plane's outline (the copper either side is "
                    "one piece, joined round the gap's closed end): no model (J&G's slot inductance is for a "
                    "closed slot crossed at its middle; an open slot's D is a G0 owner item)",)))
                return
            self._slot(plane, hole, a, b, layers, secs, width, seen_note, s, where)
            return
        xy_a, xy_b = self.path_xy(a), self.path_xy(b)
        returns, texts = [], []
        for xy, idx, side in ((xy_a, pa, "before"), (xy_b, pb, "after")):
            st = self.stitch_same_net(plane[0], (plane[1],), xy, parts[idx] if idx is not None else None)
            returns.append(ReturnPath(plane, plane, float(xy[0]), float(xy[1]), st, self.radius))
            texts.append(f"{side} it no via or plated pad of {plane[0]} on its piece within "
                         f"{self.radius:g} mm" if st is None else
                         f"{side} it {st.item}, {st.distance_mm:.4g} mm away")
        mid = self.path_xy((a + b) / 2)
        self.add(Discontinuity(KIND_PLANE_SPLIT, a, b, layers, (), None, None, secs, float(mid[0]),
                               float(mid[1]), returns=tuple(returns), assumptions=(seen_note,), warnings=(
            f"plane split in {where}: the copper either side is separate pieces on {plane[1]}, so the return "
            f"must cross through other layers: nearest via of {plane[0]} " + "; ".join(texts)
            + "; no model: the channel model joins the two sides as one ideal 0 V",)))

    def _slot(self, plane, hole: Polygon, a, b, layers, secs, width, seen_note, s: Section, where):
        long, short, axis, centre = _mrr(hole)
        xy = self.path_xy((a + b) / 2)
        t = (xy[0] - centre[0]) * axis[0] + (xy[1] - centre[1]) * axis[1]
        nearer = max(0.0, long / 2 - abs(t))
        x0, y0, x1, y1 = hole.bounds
        kipi = 0.5 * max(x1 - x0, y1 - y0)
        me, other = self.cu_layer[s.layer], self.cu_layer[plane[1]]
        z0, z1 = ((other.z_top_mm, me.z_bottom_mm) if other.z_mid_mm < me.z_mid_mm
                  else (me.z_top_mm, other.z_bottom_mm))
        eps = _mean_eps(self.bands, z0, z1, harmonic=True) or 1.0
        model, why = _run_model(f"slot in {where}", slot_inductance, long, width, eps_r=eps,
                                f_max_hz=self.f_max)
        assumptions = [f"slot D = {long:.6g} mm, the longer side of the hole's minimum rotated rectangle "
                       f"({long:.6g} x {short:.6g} mm); W = {width:g} mm", seen_note,
                       f"the line crosses it {nearer:.6g} mm from its nearer end (D/2 = {long / 2:.6g} mm "
                       "at its middle)" + ("" if abs(nearer - long / 2) <= 1e-9 * long else
                                           ": off the middle, so the L is an upper estimate (Task 1.6a)"),
                       f"KiPI's D (half the hole's longest bounding-box extent) would be {kipi:.6g} mm: "
                       "not used"]
        warnings = [why] if model is None else [f"slot in {where}: {w}" for w in model.warnings]
        if model is not None and model.l_h > 0.0:
            warnings.append(slot_crossing_warning(model.l_h))
        if model is not None:
            assumptions += list(model.assumptions)
        values = {"slot_length_mm": long, "slot_width_mm": short, "nearer_end_mm": nearer,
                  "kipi_detour_mm": kipi, "eps_r": eps}
        self.add(Discontinuity(KIND_SLOT, a, b, layers, (), model, None, secs, float(xy[0]), float(xy[1]),
                               values=values, warnings=tuple(warnings), assumptions=tuple(assumptions)))


def _side_events(v: Sequence[Optional[Plane]]) -> List[tuple]:
    """The events of one side's sequence of nearest planes along a layer: ("gap", plane, k, j) where
    the plane stops after k and resumes at j (no other net's plane on its layer in between), and
    ("change", from, to, k, j) where the reference changes between k and j (j > k + 1 across a stretch
    with none; to None: lost for good after k)."""
    out: List[tuple] = []
    m = len(v)
    if not m:
        return out
    k, c = 0, v[0]
    while k < m - 1:
        if v[k + 1] == c:
            k += 1
            continue
        if c is not None:
            j = next((t for t in range(k + 1, m) if v[t] == c), None)
            if j is not None and not any(v[t] is not None and v[t][1] == c[1] and v[t][0] != c[0]
                                         for t in range(k + 1, j)):
                out.append(("gap", c, k, j))
                k = j
                continue
        if v[k + 1] is None:
            j = next((t for t in range(k + 1, m) if v[t] is not None), None)
            if j is None:
                out.append(("change", c, None, k, k + 1))
                return out
            out.append(("change", c, v[j], k, j))
            c, k = v[j], j
            continue
        out.append(("change", c, v[k + 1], k, k + 1))
        c, k = v[k + 1], k + 1
    return out
