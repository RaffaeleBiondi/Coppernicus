"""Task 1.6a gates: the discontinuity closed forms of ``coppernicus.engine.si.discontinuities``.

Worked examples (numbers as printed by their source; each tolerance is the source's own
rounding: its printed digits plus the rounding of the coefficient it uses, stated per test):

- Johnson, *High-Speed Digital Design* companion worksheets ("Appendix C", sigcon.com),
  ``coax.mcd`` p. 2 (coaxial line: 93.144 ohm, 233.943 nH, 26.944 pF) and ``capac.mcd`` p. 1
  (parallel plates: "100 pF/in.^2"). Author-published worksheets.
- Via L and C: secondary source: TI SLYP173 p. 5-4 applying J&G [7.9]/[7.6]; book worked
  examples HSDD pp. 257-259, p. 194 not yet checked (accepted provisionally; open item).
- Pad fringing: no worked example; Balanis ch. 14 (circular patch) worked examples not yet
  checked (open item). Slot: no worked example; book worked example HSDD p. 194 (sec. 5.3)
  not yet checked (open item).

Independent checks where no worked example could be attributed: algebraic identities with
other published forms, limiting cases, and the exact disk capacitor from Love's integral
equation (oracle ``si_refs.love_disk``, self-tested in test_si_love_disk.py).
"""

import math

import numpy as np
import pytest
from scipy.constants import c as C0
from scipy.constants import epsilon_0 as EPS0
from scipy.constants import mu_0 as MU0
from si_refs.love_disk import disk_over_plane_c_f

from coppernicus.engine.si import discontinuities as dc

INCH_M = 0.0254
INCH_MM = 25.4
ETA0_OVER_2PI = MU0 * C0 / (2 * math.pi)


def _rel(a, b):
    return abs(a / b - 1.0)


# ---------------------------------------------------------------------- via stub: coaxial line

def test_coax_worked_example_johnson_coax_mcd():
    """Johnson's coax.mcd p. 2: d1 = 0.01 in, d2 = 0.1 in, x = 20 in, er = 2.2 ->
    ZCOAX 93.144 ohm, LCOAX 233.943 nH, CCOAX 26.944 pF, PCOAX 84.72 ps/in * sqrt(er)."""
    stub = dc.via_stub(length_mm=20 * INCH_MM, barrel_diameter_mm=0.01 * INCH_MM,
                       antipad_diameter_mm=0.1 * INCH_MM, eps_r=2.2)
    # Z0: the worksheet's coefficient is 60 ohm, eta0/2pi = 59.958... (rounding 6.9e-4).
    k60 = 60.0 / ETA0_OVER_2PI
    assert stub.z0_ohm * k60 == pytest.approx(93.144, abs=5e-4)
    assert _rel(stub.z0_ohm, 93.144) <= (k60 - 1.0) + 5e-4 / 93.144
    # L: the worksheet's 5.08 nH/in is mu0/2pi exactly; only the printed digits round.
    assert stub.l_h * 1e9 == pytest.approx(233.943, abs=5e-4)
    # C: the worksheet's 1.41 pF/in rounds 2*pi*eps0 = 1.41305 pF/in (rounding 2.2e-3).
    k141 = 1.41e-12 / (2 * math.pi * EPS0 * INCH_M)
    assert stub.c_f * k141 * 1e12 == pytest.approx(26.944, abs=5e-4)
    assert _rel(stub.c_f, 26.944e-12) <= (1.0 - k141) + 5e-4 / 26.944
    # Delay: the worksheet's 84.72 ps/in comes from c = 2.998e8 m/s, printed to 0.01 ps.
    per_inch_ps = stub.delay_s / 20 / math.sqrt(2.2) * 1e12
    assert _rel(per_inch_ps, 84.72) <= abs(2.998e8 / C0 - 1.0) + 0.005 / 84.72


def test_coax_z0_function_matches_stub():
    z = dc.coax_z0_ohm(inner_diameter_mm=0.3, outer_diameter_mm=0.9, eps_r=4.0)
    stub = dc.via_stub(length_mm=1.0, barrel_diameter_mm=0.3, antipad_diameter_mm=0.9, eps_r=4.0)
    assert z == pytest.approx(stub.z0_ohm, rel=1e-9)
    assert z == pytest.approx(ETA0_OVER_2PI / 2.0 * math.log(3.0), rel=1e-9)


def test_open_stub_identities():
    """An open TL stub: low-frequency input impedance = its total C; first null at 1/(4 delay)."""
    stub = dc.via_stub(length_mm=1.2, barrel_diameter_mm=0.25, antipad_diameter_mm=0.7, eps_r=3.8)
    assert stub.c_f == pytest.approx(stub.delay_s / stub.z0_ohm, rel=1e-9)
    assert stub.l_h == pytest.approx(stub.delay_s * stub.z0_ohm, rel=1e-9)
    assert stub.f_quarter_wave_hz == pytest.approx(1.0 / (4.0 * stub.delay_s), rel=1e-9)
    f = stub.f_quarter_wave_hz / 1000.0
    z_cap = 1.0 / (1j * 2 * math.pi * f * stub.c_f)
    assert abs(stub.z_in_ohm(f) / z_cap - 1.0) < 1e-5
    assert abs(stub.z_in_ohm(stub.f_quarter_wave_hz)) < 1e-9 * stub.z0_ohm
    with pytest.raises(dc.InvalidInputError):
        stub.z_in_ohm(0.0)


def test_stub_te11_warning():
    """Quasi-TEM only below the coaxial TE11 cutoff, k_c ~ 2/(a+b) (Pozar)."""
    kw = dict(length_mm=1.0, barrel_diameter_mm=0.3, antipad_diameter_mm=0.8, eps_r=4.0)
    fc = C0 / (math.pi * (0.15e-3 + 0.4e-3) * 2.0)
    ok = dc.via_stub(**kw, f_max_hz=0.5 * fc)
    bad = dc.via_stub(**kw, f_max_hz=1.2 * fc)
    lim = {v.name: v for v in bad.limits}["f_max_over_te11_cutoff"]
    assert lim.value == pytest.approx(1.2, rel=1e-9) and not lim.ok
    assert ok.warnings == () and len(bad.warnings) == 1 and "TE11" in bad.warnings[0]
    none = dc.via_stub(**kw)
    assert any("f_max_hz" in a for a in none.assumptions)


def test_stub_rejects_bad_geometry():
    with pytest.raises(dc.InvalidInputError):
        dc.via_stub(length_mm=1.0, barrel_diameter_mm=0.5, antipad_diameter_mm=0.5, eps_r=4.0)
    with pytest.raises(dc.InvalidInputError):
        dc.via_stub(length_mm=-1.0, barrel_diameter_mm=0.3, antipad_diameter_mm=0.8, eps_r=4.0)
    with pytest.raises(dc.InvalidInputError):
        dc.via_stub(length_mm=1.0, barrel_diameter_mm=0.3, antipad_diameter_mm=0.8, eps_r=0.5)


# ---------------------------------------------------------------------- via barrel L, pad/antipad C

def test_via_inductance_worked_example_ti():
    """secondary source: TI SLYP173 p. 5-4 applying J&G [7.9]/[7.6]; book worked examples HSDD
    pp. 257-259, p. 194 not yet checked. 0.4 mm via, 1.6 mm board -> ~1.2 nH (two significant
    figures)."""
    assert abs(dc.via_barrel_inductance_h(length_mm=1.6, barrel_diameter_mm=0.4) - 1.2e-9) <= 0.05e-9


def test_via_capacitance_worked_example_ti():
    """secondary source: TI SLYP173 p. 5-4 applying J&G [7.9]/[7.6]; book worked examples HSDD
    pp. 257-259, p. 194 not yet checked. 1.6 mm clearance round a 0.8 mm pad on FR-4 -> ~0.4 pF
    (one significant figure). Board 1.6 mm (the line above it) and er = 4.5 (the slide's FR-4)
    are inferred."""
    c = dc.via_pad_capacitance_f(length_mm=1.6, pad_diameter_mm=0.8, antipad_diameter_mm=1.6, eps_r=4.5)
    assert abs(c - 0.4e-12) <= 0.05e-12


def test_via_inductance_is_johnsons_coaxial_reading():
    """Johnson (sigcon.com/Pubs/news/6_04.htm): [7.9] is a coaxial return at s = 2 e h; with his
    coax.mcd LCOAX (d1 = d, d2 = 2 s) the two agree exactly."""
    h, d = 1.3, 0.25
    s = 2 * math.e * h
    lcoax = MU0 / (2 * math.pi) * h * 1e-3 * math.log(2 * s / d)
    assert dc.via_barrel_inductance_h(length_mm=h, barrel_diameter_mm=d) == pytest.approx(lcoax, rel=1e-9)
    # 5.08 nH/in is mu0/2pi
    assert MU0 / (2 * math.pi) * INCH_M == pytest.approx(5.08e-9, rel=1e-6)


def test_via_capacitance_tends_to_coax_with_pad_as_inner():
    """[7.6] linearises ln(D2/D1) of the coaxial C (pad as inner conductor): D2 -> D1 agrees."""
    t, d1, er = 1.6, 0.6, 4.2
    d2 = d1 * 1.001
    coax = 2 * math.pi * EPS0 * er * t * 1e-3 / math.log(d2 / d1)
    assert _rel(dc.via_pad_capacitance_f(length_mm=t, pad_diameter_mm=d1, antipad_diameter_mm=d2,
                                         eps_r=er), coax) < 1e-3
    # 1.41 pF/in is 2*pi*eps0 rounded
    assert _rel(2 * math.pi * EPS0 * INCH_M, 1.41e-12) < 3e-3


def test_via_length_over_diameter_limit_basis():
    """The basis of the limit h/d >= 5 (a judgement): [7.9] rests on the long-wire log ln(4h/d);
    against the exact partial self-inductance of a thin tube (filament pair at the radius,
    Rosa/Grover) a straight wire's asymptote ln(4h/d) - 1 is within 5 % at h/d = 5 and not at
    h/d = 4. [7.9] itself is not compared. (Documents the basis; checks no product code.)"""
    def exact(h, r):
        return h * math.log(h / r + math.sqrt(1 + (h / r) ** 2)) - math.sqrt(h * h + r * r) + r

    def asym(h, r):
        return h * (math.log(2 * h / r) - 1.0)
    assert _rel(asym(5.0, 0.5), exact(5.0, 0.5)) <= 0.05
    assert _rel(asym(4.0, 0.5), exact(4.0, 0.5)) > 0.05
    assert dc.VIA_MIN_LENGTH_OVER_DIAMETER == 5.0


def test_via_pi_model():
    v = dc.via_model(length_mm=1.6, barrel_diameter_mm=0.3, pad_diameter_mm=0.6,
                     antipad_diameter_mm=1.0, eps_r=4.2)
    l_h = dc.via_barrel_inductance_h(length_mm=1.6, barrel_diameter_mm=0.3)
    assert v.l_h == pytest.approx(l_h, rel=1e-9)
    assert v.c_f == pytest.approx(dc.via_pad_capacitance_f(length_mm=1.6, pad_diameter_mm=0.6,
                                                           antipad_diameter_mm=1.0, eps_r=4.2), rel=1e-9)
    assert v.c_end_f == pytest.approx(v.c_f / 2, rel=1e-9)
    assert v.delay_s == pytest.approx(1.6e-3 * math.sqrt(4.2) / C0, rel=1e-9)
    assert v.warnings == ()                              # h/d = 5.3, no f_max: nothing exceeded
    assert any("2e" in a or "2·e" in a for a in v.assumptions)        # Johnson's return-path caveat
    assert any("order of magnitude" in a for a in v.assumptions)      # Johnson's [7.6] caveat
    assert any("f_max_hz" in a for a in v.assumptions)                # electrical length not checked
    assert all(lim.provenance in ("source", "derived", "judgement") for lim in v.limits)


def test_via_split_declared_in_both_results():
    """I-3: the split into a traversed pi part and a stub is declared, with its numbers: for a
    0.3 mm barrel, 1 mm each, 0.6 mm pad, 1.0 mm antipad, er 4.2: 0.72 nH/mm and 0.35 pF/mm in
    the pi part ([7.9], [7.6]) against 0.24 nH/mm and 0.19 pF/mm coaxial in a stub."""
    v = dc.via_model(length_mm=1.0, barrel_diameter_mm=0.3, pad_diameter_mm=0.6,
                     antipad_diameter_mm=1.0, eps_r=4.2)
    s = dc.via_stub(length_mm=1.0, barrel_diameter_mm=0.3, antipad_diameter_mm=1.0, eps_r=4.2)
    va, sa = " | ".join(v.assumptions), " | ".join(s.assumptions)
    assert "extension" in va and "extension" in sa
    assert "not additive" in va
    assert "0.72 nH/mm" in va and "0.35 pF/mm" in va and "0.24 nH/mm" in va and "0.19 pF/mm" in va
    assert "0.24 nH/mm" in sa and "0.72 nH/mm" in sa
    assert "h/d >= 5" in va and "h/d >= 5" in sa
    # the numbers the text states are the models' own
    assert v.l_h / 1.0 * 1e9 == pytest.approx(0.718, abs=5e-4)
    assert s.l_h / 1.0 * 1e9 == pytest.approx(0.2408, abs=5e-4)
    assert v.c_f * 1e12 == pytest.approx(0.3505, abs=5e-4)
    assert s.c_f * 1e12 == pytest.approx(0.1941, abs=5e-4)
    # a stub too short for [7.9] says so instead of a number
    short = dc.via_stub(length_mm=0.02, barrel_diameter_mm=0.3, antipad_diameter_mm=1.0, eps_r=4.2)
    assert any("no positive value" in a for a in short.assumptions)


def test_via_warnings():
    short = dc.via_model(length_mm=0.8, barrel_diameter_mm=0.3, pad_diameter_mm=0.6,
                         antipad_diameter_mm=1.0, eps_r=4.2)
    lim = {v.name: v for v in short.limits}["length_over_diameter"]
    assert lim.value == pytest.approx(0.8 / 0.3) and not lim.ok and lim.low == 5.0
    assert len(short.warnings) == 1 and "length_over_diameter" in short.warnings[0]
    kw = dict(length_mm=1.6, barrel_diameter_mm=0.3, pad_diameter_mm=0.6, antipad_diameter_mm=1.0, eps_r=4.0)
    f_lambda10 = C0 / (10 * 1.6e-3 * 2.0)            # length = lambda/10 in er = 4
    assert dc.via_model(**kw, f_max_hz=0.9 * f_lambda10).warnings == ()
    hot = dc.via_model(**kw, f_max_hz=1.1 * f_lambda10)
    el = {v.name: v for v in hot.limits}["electrical_length_rad"]
    assert el.value == pytest.approx(1.1 * math.pi / 5, rel=1e-9) and not el.ok
    assert len(hot.warnings) == 1 and "electrical_length_rad" in hot.warnings[0]


def test_via_errors_are_typed():
    """Invalid input and "no estimate" are distinct exception types (both ValueErrors)."""
    assert issubclass(dc.InvalidInputError, ValueError) and issubclass(dc.NoEstimateError, ValueError)
    assert not issubclass(dc.NoEstimateError, dc.InvalidInputError)
    assert not issubclass(dc.InvalidInputError, dc.NoEstimateError)
    with pytest.raises(dc.InvalidInputError):          # antipad must clear the pad ([7.6] singular)
        dc.via_pad_capacitance_f(length_mm=1.6, pad_diameter_mm=0.8, antipad_diameter_mm=0.8, eps_r=4.0)
    with pytest.raises(dc.NoEstimateError):            # [7.9] <= 0 for 4h/d <= 1/e: valid geometry
        dc.via_barrel_inductance_h(length_mm=0.02, barrel_diameter_mm=0.3)
    with pytest.raises(dc.NoEstimateError):
        dc.via_model(length_mm=0.02, barrel_diameter_mm=0.3, pad_diameter_mm=0.6,
                     antipad_diameter_mm=1.0, eps_r=4.0)
    with pytest.raises(dc.InvalidInputError):          # pad smaller than the barrel
        dc.via_model(length_mm=1.6, barrel_diameter_mm=0.3, pad_diameter_mm=0.2,
                     antipad_diameter_mm=1.0, eps_r=4.0)
    with pytest.raises(dc.InvalidInputError):
        dc.via_model(length_mm=1.6, barrel_diameter_mm=0.3, pad_diameter_mm=0.6,
                     antipad_diameter_mm=1.0, eps_r=4.0, f_max_hz=-1.0)


def test_numeric_input_types():
    """M-3: numpy scalars are real numbers; bool is not a size."""
    v = dc.via_model(length_mm=np.float32(1.6), barrel_diameter_mm=np.float64(0.3),
                     pad_diameter_mm=np.int64(1), antipad_diameter_mm=2, eps_r=np.float32(4.0))
    assert v.length_mm == pytest.approx(1.6, rel=1e-6) and isinstance(v.length_mm, float)
    with pytest.raises(dc.InvalidInputError):
        dc.via_stub(length_mm=True, barrel_diameter_mm=0.3, antipad_diameter_mm=0.8, eps_r=4.0)
    with pytest.raises(dc.InvalidInputError):
        dc.slot_inductance(slot_length_mm=float("nan"), trace_width_mm=0.2)
    with pytest.raises(dc.InvalidInputError):
        dc.pad_capacitance(height_mm="0.1", eps_r=4.0, diameter_mm=1.0)


# ---------------------------------------------------------------------- pad capacitance

def test_plate_worked_example_johnson_capac_mcd():
    """Johnson's capac.mcd p. 1: planes 0.010 in apart in FR-4 (er 4.5) share "100 pF/in.^2"
    (printed to two significant figures: +-5 pF)."""
    p = dc.pad_capacitance(height_mm=0.010 * INCH_MM, eps_r=4.5, width_mm=INCH_MM, length_mm=INCH_MM)
    assert abs(p.c_plate_f - 100e-12) <= 5e-12
    assert p.c_plate_f == pytest.approx(EPS0 * 4.5 * INCH_M ** 2 / (0.010 * INCH_M), rel=1e-9)


def test_pad_fringing_against_love_table_pinned():
    """Pad fringing: no worked example; Balanis ch. 14 (circular patch) worked examples not yet
    checked (open item). Independent check: Kirchhoff's disk (homogeneous dielectric) against
    the exact disk (Love's equation) at every a/h of PAD_KIRCHHOFF_ERROR_VS_EXACT, to the
    table's 4 decimals; within 11 % at the validity limit a/h = 3, beyond it at a/h = 2."""
    h, er = 0.1, 4.0
    for a_over_h, err in dc.PAD_KIRCHHOFF_ERROR_VS_EXACT:
        a = a_over_h * h
        p = dc.pad_capacitance(height_mm=h, eps_r=er, diameter_mm=2 * a)
        measured = p.c_f / disk_over_plane_c_f(a, h, er) - 1.0
        assert measured == pytest.approx(err, abs=5e-5), a_over_h
        assert measured < 0.0
    table = dict(dc.PAD_KIRCHHOFF_ERROR_VS_EXACT)
    assert -0.11 <= table[3.0] and table[2.0] < -0.11
    assert dc.PAD_MIN_RADIUS_OVER_HEIGHT == 3.0


def test_pad_low_a_over_h_returns_with_quantified_warning():
    """I-2: below the limit the value is returned, its warning quantifying the error against
    the exact disk down to a/h = 0.1; no estimate only where the total is not positive."""
    p = dc.pad_capacitance(height_mm=1.5, eps_r=4.0, diameter_mm=0.3)             # a/h = 0.1
    assert p.c_f > 0 and p.c_fringe_f < 0
    assert len(p.warnings) == 1
    w = p.warnings[0]
    assert "radius_over_height" in w and "-98.1% at a/h = 0.1" in w and "-31.6% at a/h = 1" in w
    assert "-78.2% at a/h = 0.2" in w and "-51.0% at a/h = 0.5" in w
    assert any("c_fringe_f < 0" in a for a in p.assumptions)
    mid = dc.pad_capacitance(height_mm=0.2, eps_r=4.0, diameter_mm=0.6)           # a/h = 1.5
    assert "about -23% here (interpolated)" in mid.warnings[0]
    # a rectangle, or a fringe in another eps_r, is not the checked case: no "here"
    rect = dc.pad_capacitance(height_mm=0.2, eps_r=4.0, width_mm=0.5, length_mm=0.6)
    assert "for a disk of this a/h in a homogeneous dielectric (interpolated)" in rect.warnings[0]
    assert "here" not in rect.warnings[0]
    air = dc.pad_capacitance(height_mm=0.2, eps_r=4.0, diameter_mm=0.6, eps_r_fringe=1.0)
    assert "for a disk of this a/h in a homogeneous dielectric" in air.warnings[0]
    with pytest.raises(dc.NoEstimateError):                                       # a/h = 0.09
        dc.pad_capacitance(height_mm=1.5, eps_r=4.0, diameter_mm=0.27)


def test_pad_fringing_identities():
    """eps_r_fringe = 1 is Balanis's circular-patch effective radius (Shen et al.):
    C = eps0 er pi a_e^2 / h, a_e = a sqrt(1 + 2h/(pi a er) (ln(pi a/2h) + 1.7726)); and the
    homogeneous form is Kirchhoff's two-disk formula at d = 2h, doubled (images)."""
    a, h, er = 0.5, 0.12, 4.3
    p1 = dc.pad_capacitance(height_mm=h, eps_r=er, diameter_mm=2 * a, eps_r_fringe=1.0)
    a_e = a * math.sqrt(1 + 2 * h / (math.pi * a * er) * (math.log(math.pi * a / (2 * h)) + 1.7726))
    assert p1.c_f == pytest.approx(EPS0 * er * math.pi * (a_e * 1e-3) ** 2 / (h * 1e-3), rel=1e-6)
    ph = dc.pad_capacitance(height_mm=h, eps_r=er, diameter_mm=2 * a)
    d = 2 * h
    kirchhoff_pair = EPS0 * er * 1e-3 * (math.pi * a * a / d + a * (math.log(16 * math.pi * a / d) - 1))
    assert ph.c_f == pytest.approx(2 * kirchhoff_pair, rel=1e-9)
    assert ph.c_f == pytest.approx(ph.c_plate_f + ph.c_fringe_f, rel=1e-9)
    assert any("eps_r_fringe" in s for s in ph.assumptions)


def test_pad_rectangle_and_warnings():
    p = dc.pad_capacitance(height_mm=0.2, eps_r=4.0, width_mm=1.2, length_mm=1.0)
    assert p.c_plate_f == pytest.approx(EPS0 * 4.0 * 1.2e-3 * 1.0e-3 / 0.2e-3, rel=1e-9)
    # the stated estimate: perimeter x the disk's edge term per unit length at the equal-area radius
    a_eq = math.sqrt(1.2 * 1.0 / math.pi)
    edge = math.log(math.pi * a_eq / (2 * 0.2)) + math.log(16.0) - 1.0
    assert p.c_fringe_f == pytest.approx(EPS0 * 4.0 * 2 * (1.2 + 1.0) * 1e-3 / math.pi * edge, rel=1e-9)
    assert p.warnings == ()                                    # a_eq/h = 3.09, aspect 1.2
    small = dc.pad_capacitance(height_mm=0.2, eps_r=4.0, diameter_mm=0.6)          # a/h = 1.5
    assert len(small.warnings) == 1 and "radius_over_height" in small.warnings[0]
    long = dc.pad_capacitance(height_mm=0.1, eps_r=4.0, width_mm=0.3, length_mm=1.5)
    names = {v.name for v in long.limits if not v.ok}
    assert "aspect_ratio" in names
    hot = dc.pad_capacitance(height_mm=0.1, eps_r=4.0, diameter_mm=1.0, f_max_hz=40e9)
    assert any("electrical_length_rad" in w for w in hot.warnings)
    with pytest.raises(dc.InvalidInputError):
        dc.pad_capacitance(height_mm=0.1, eps_r=4.0)                            # no shape
    with pytest.raises(dc.InvalidInputError):
        dc.pad_capacitance(height_mm=0.1, eps_r=4.0, diameter_mm=1.0, width_mm=1.0, length_mm=1.0)
    with pytest.raises(dc.InvalidInputError):
        dc.pad_capacitance(height_mm=0.1, eps_r=4.0, width_mm=1.0)              # half a rectangle


# ---------------------------------------------------------------------- plane-split slot

def test_slot_inductance_form_and_constant():
    """Slot: no worked example; book worked example HSDD p. 194 (sec. 5.3) not yet checked
    (open item). L = 0.197 nH/mm * D * ln(D/W): KiPI's constant. The notes quoting J&G print
    "5 D ln(D/W)" without units; KiPI's comment reads it as 5 nH/in (0.19685 nH/mm). Our
    inference, checked only dimensionally: 5 nH/in is within 2 % of mu0/2pi (5.08 nH/in)."""
    assert dc.SLOT_H_PER_M == pytest.approx(0.197e-9 / 1e-3, rel=1e-9)
    assert _rel(dc.SLOT_H_PER_M, 5e-9 / INCH_M) < 1e-3
    assert _rel(5e-9 / INCH_M, MU0 / (2 * math.pi)) < 0.02
    s = dc.slot_inductance(slot_length_mm=10.0, trace_width_mm=0.2)
    assert s.l_h == pytest.approx(0.197e-9 * 10.0 * math.log(50.0), rel=1e-9)
    assert s.warnings == () and s.eps_r is None
    assert any("middle" in a for a in s.assumptions)


def test_slot_scaling_and_limits():
    a = dc.slot_inductance(slot_length_mm=8.0, trace_width_mm=0.25)
    b = dc.slot_inductance(slot_length_mm=24.0, trace_width_mm=0.75)
    assert b.l_h == pytest.approx(3.0 * a.l_h, rel=1e-9)            # L(kD, kW) = k L(D, W)
    z = dc.slot_inductance(slot_length_mm=0.2, trace_width_mm=0.25)
    assert z.l_h == 0.0 and len(z.warnings) == 1 and "slot_over_trace_width" in z.warnings[0]
    eq = dc.slot_inductance(slot_length_mm=0.25, trace_width_mm=0.25)  # M-2: D = W is outside, "> 1"
    assert eq.l_h == 0.0 and len(eq.warnings) == 1
    assert "validity range > 1" in eq.warnings[0] and ">= 1" not in eq.warnings[0]
    hot = dc.slot_inductance(slot_length_mm=20.0, trace_width_mm=0.2, eps_r=4.0, f_max_hz=2e9)
    assert any("electrical_length_rad" in w for w in hot.warnings) and hot.eps_r == 4.0
    with pytest.raises(dc.InvalidInputError):                         # f_max needs eps_r
        dc.slot_inductance(slot_length_mm=20.0, trace_width_mm=0.2, f_max_hz=2e9)
