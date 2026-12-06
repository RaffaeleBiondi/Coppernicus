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

def test_coax_worked_example_johnson_coax_mcd(si_row):
    """Johnson's coax.mcd p. 2: d1 = 0.01 in, d2 = 0.1 in, x = 20 in, er = 2.2 ->
    ZCOAX 93.144 ohm, LCOAX 233.943 nH, CCOAX 26.944 pF, PCOAX 84.72 ps/in * sqrt(er)."""
    stub = dc.via_stub(length_mm=20 * INCH_MM, barrel_diameter_mm=0.01 * INCH_MM,
                       antipad_diameter_mm=0.1 * INCH_MM, eps_r=2.2)
    # Z0: the worksheet's coefficient is 60 ohm, eta0/2pi = 59.958... (rounding 6.9e-4).
    k60 = 60.0 / ETA0_OVER_2PI
    assert stub.z0_ohm * k60 == pytest.approx(93.144, abs=5e-4)
    si_row("1.6a-coax", _rel(stub.z0_ohm, 93.144), (k60 - 1.0) + 5e-4 / 93.144, case="Z0")
    assert _rel(stub.z0_ohm, 93.144) <= (k60 - 1.0) + 5e-4 / 93.144
    # L: the worksheet's 5.08 nH/in is mu0/2pi exactly; only the printed digits round.
    assert stub.l_h * 1e9 == pytest.approx(233.943, abs=5e-4)
    # C: the worksheet's 1.41 pF/in rounds 2*pi*eps0 = 1.41305 pF/in (rounding 2.2e-3).
    k141 = 1.41e-12 / (2 * math.pi * EPS0 * INCH_M)
    assert stub.c_f * k141 * 1e12 == pytest.approx(26.944, abs=5e-4)
    si_row("1.6a-coax", _rel(stub.c_f, 26.944e-12), (1.0 - k141) + 5e-4 / 26.944, case="C")
    assert _rel(stub.c_f, 26.944e-12) <= (1.0 - k141) + 5e-4 / 26.944
    # Delay: the worksheet's 84.72 ps/in comes from c = 2.998e8 m/s, printed to 0.01 ps.
    per_inch_ps = stub.delay_s / 20 / math.sqrt(2.2) * 1e12
    si_row("1.6a-coax", _rel(per_inch_ps, 84.72), abs(2.998e8 / C0 - 1.0) + 0.005 / 84.72, case="delay")
    assert _rel(per_inch_ps, 84.72) <= abs(2.998e8 / C0 - 1.0) + 0.005 / 84.72


def test_coax_z0_function_matches_stub():
    z = dc.coax_z0_ohm(inner_diameter_mm=0.3, outer_diameter_mm=0.9, eps_r=4.0)
    stub = dc.via_stub(length_mm=1.0, barrel_diameter_mm=0.3, antipad_diameter_mm=0.9, eps_r=4.0)
    assert z == pytest.approx(stub.z0_ohm, rel=1e-9, abs=0.0)
    assert z == pytest.approx(ETA0_OVER_2PI / 2.0 * math.log(3.0), rel=1e-9, abs=0.0)


def test_open_stub_identities():
    """An open TL stub: low-frequency input impedance = its total C; first null at 1/(4 delay)."""
    stub = dc.via_stub(length_mm=1.2, barrel_diameter_mm=0.25, antipad_diameter_mm=0.7, eps_r=3.8)
    assert stub.c_f == pytest.approx(stub.delay_s / stub.z0_ohm, rel=1e-9, abs=0.0)
    assert stub.l_h == pytest.approx(stub.delay_s * stub.z0_ohm, rel=1e-9, abs=0.0)
    assert stub.f_quarter_wave_hz == pytest.approx(1.0 / (4.0 * stub.delay_s), rel=1e-9, abs=0.0)
    f = stub.f_quarter_wave_hz / 1000.0
    z_cap = 1.0 / (1j * 2 * math.pi * f * stub.c_f)
    assert abs(stub.z_in_ohm(f) / z_cap - 1.0) < 1e-5
    assert abs(stub.z_in_ohm(stub.f_quarter_wave_hz)) < 1e-9 * stub.z0_ohm
    with pytest.raises(dc.InvalidInputError):
        stub.z_in_ohm(0.0)


def test_stub_te11_warning(si_row):
    """Quasi-TEM only below the coaxial TE11 cutoff, k_c ~ 2/(a+b) (Pozar)."""
    si_row("1.6a-validity", case="stub TE11")
    kw = dict(length_mm=1.0, barrel_diameter_mm=0.3, antipad_diameter_mm=0.8, eps_r=4.0)
    fc = C0 / (math.pi * (0.15e-3 + 0.4e-3) * 2.0)
    ok = dc.via_stub(**kw, f_max_hz=0.5 * fc)
    bad = dc.via_stub(**kw, f_max_hz=1.2 * fc)
    lim = {v.name: v for v in bad.limits}["f_max_over_te11_cutoff"]
    assert lim.value == pytest.approx(1.2, rel=1e-9, abs=0.0) and not lim.ok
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

def test_via_inductance_worked_example_ti(si_row):
    """secondary source: TI SLYP173 p. 5-4 applying J&G [7.9]/[7.6]; book worked examples HSDD
    pp. 257-259, p. 194 not yet checked. 0.4 mm via, 1.6 mm board -> ~1.2 nH (two significant
    figures)."""
    si_row("1.6a-via-l", abs(dc.via_barrel_inductance_h(length_mm=1.6, barrel_diameter_mm=0.4) - 1.2e-9),
           0.05e-9, case="0.4 mm via, 1.6 mm board")
    assert abs(dc.via_barrel_inductance_h(length_mm=1.6, barrel_diameter_mm=0.4) - 1.2e-9) <= 0.05e-9


def test_via_capacitance_worked_example_ti(si_row):
    """secondary source: TI SLYP173 p. 5-4 applying J&G [7.9]/[7.6]; book worked examples HSDD
    pp. 257-259, p. 194 not yet checked. 1.6 mm clearance round a 0.8 mm pad on FR-4 -> ~0.4 pF
    (one significant figure). Board 1.6 mm (the line above it) and er = 4.5 (the slide's FR-4)
    are inferred."""
    c = dc.via_pad_capacitance_f(length_mm=1.6, pad_diameter_mm=0.8, antipad_diameter_mm=1.6, eps_r=4.5)
    si_row("1.6a-via-c", abs(c - 0.4e-12), 0.05e-12, case="0.8 mm pad, 1.6 mm clearance")
    assert abs(c - 0.4e-12) <= 0.05e-12


def test_via_inductance_is_johnsons_coaxial_reading():
    """Johnson (sigcon.com/Pubs/news/6_04.htm): [7.9] is a coaxial return at s = 2 e h; with his
    coax.mcd LCOAX (d1 = d, d2 = 2 s) the two agree exactly."""
    h, d = 1.3, 0.25
    s = 2 * math.e * h
    lcoax = MU0 / (2 * math.pi) * h * 1e-3 * math.log(2 * s / d)
    assert dc.via_barrel_inductance_h(length_mm=h, barrel_diameter_mm=d) == pytest.approx(lcoax, rel=1e-9,
                                                                                          abs=0.0)
    # 5.08 nH/in is mu0/2pi
    assert MU0 / (2 * math.pi) * INCH_M == pytest.approx(5.08e-9, rel=1e-6, abs=0.0)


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
    assert v.l_h == pytest.approx(l_h, rel=1e-9, abs=0.0)
    assert v.c_f == pytest.approx(dc.via_pad_capacitance_f(length_mm=1.6, pad_diameter_mm=0.6,
                                                           antipad_diameter_mm=1.0, eps_r=4.2),
                                  rel=1e-9, abs=0.0)
    assert v.c_end_f == pytest.approx(v.c_f / 2, rel=1e-9, abs=0.0)
    assert v.delay_s == pytest.approx(1.6e-3 * math.sqrt(4.2) / C0, rel=1e-9, abs=0.0)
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


def test_via_warnings(si_row):
    si_row("1.6a-validity", case="via")
    short = dc.via_model(length_mm=0.8, barrel_diameter_mm=0.3, pad_diameter_mm=0.6,
                         antipad_diameter_mm=1.0, eps_r=4.2)
    lim = {v.name: v for v in short.limits}["length_over_diameter"]
    assert lim.value == pytest.approx(0.8 / 0.3, rel=TOL, abs=0.0) and not lim.ok and lim.low == 5.0
    assert len(short.warnings) == 1 and "length_over_diameter" in short.warnings[0]
    kw = dict(length_mm=1.6, barrel_diameter_mm=0.3, pad_diameter_mm=0.6, antipad_diameter_mm=1.0, eps_r=4.0)
    f_lambda10 = C0 / (10 * 1.6e-3 * 2.0)            # length = lambda/10 in er = 4
    assert dc.via_model(**kw, f_max_hz=0.9 * f_lambda10).warnings == ()
    hot = dc.via_model(**kw, f_max_hz=1.1 * f_lambda10)
    el = {v.name: v for v in hot.limits}["electrical_length_rad"]
    assert el.value == pytest.approx(1.1 * math.pi / 5, rel=1e-9, abs=0.0) and not el.ok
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
    assert v.length_mm == pytest.approx(1.6, rel=1e-6, abs=0.0) and isinstance(v.length_mm, float)
    with pytest.raises(dc.InvalidInputError):
        dc.via_stub(length_mm=True, barrel_diameter_mm=0.3, antipad_diameter_mm=0.8, eps_r=4.0)
    with pytest.raises(dc.InvalidInputError):
        dc.slot_inductance(slot_length_mm=float("nan"), trace_width_mm=0.2)
    with pytest.raises(dc.InvalidInputError):
        dc.pad_capacitance(height_mm="0.1", eps_r=4.0, diameter_mm=1.0)


# ---------------------------------------------------------------------- pad capacitance

def test_plate_worked_example_johnson_capac_mcd(si_row):
    """Johnson's capac.mcd p. 1: planes 0.010 in apart in FR-4 (er 4.5) share "100 pF/in.^2"
    (printed to two significant figures: +-5 pF)."""
    p = dc.pad_capacitance(height_mm=0.010 * INCH_MM, eps_r=4.5, width_mm=INCH_MM, length_mm=INCH_MM)
    si_row("1.6a-plate", abs(p.c_plate_f - 100e-12), 5e-12, case="0.010 in apart, er 4.5")
    assert abs(p.c_plate_f - 100e-12) <= 5e-12
    assert p.c_plate_f == pytest.approx(EPS0 * 4.5 * INCH_M ** 2 / (0.010 * INCH_M), rel=1e-9, abs=0.0)


def test_pad_fringing_against_love_table_pinned(si_row):
    """Pad fringing: no worked example; Balanis ch. 14 (circular patch) worked examples not yet
    checked (open item). Independent check: Kirchhoff's disk (homogeneous dielectric) against
    the exact disk (Love's equation) at every a/h of PAD_KIRCHHOFF_ERROR_VS_EXACT, to the
    table's 4 decimals; within 11 % at the validity limit a/h = 3, beyond it at a/h = 2."""
    si_row("1.6a-pad-fringing", case="Kirchhoff disk vs Love's exact disk")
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


def test_pad_low_a_over_h_returns_with_quantified_warning(si_row):
    """I-2: below the limit the value is returned, its warning quantifying the error against
    the exact disk down to a/h = 0.1; no estimate only where the total is not positive."""
    si_row("1.6a-validity", case="pad a/h")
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
    assert p1.c_f == pytest.approx(EPS0 * er * math.pi * (a_e * 1e-3) ** 2 / (h * 1e-3), rel=1e-6, abs=0.0)
    ph = dc.pad_capacitance(height_mm=h, eps_r=er, diameter_mm=2 * a)
    d = 2 * h
    kirchhoff_pair = EPS0 * er * 1e-3 * (math.pi * a * a / d + a * (math.log(16 * math.pi * a / d) - 1))
    assert ph.c_f == pytest.approx(2 * kirchhoff_pair, rel=1e-9, abs=0.0)
    assert ph.c_f == pytest.approx(ph.c_plate_f + ph.c_fringe_f, rel=1e-9, abs=0.0)
    assert any("eps_r_fringe" in s for s in ph.assumptions)


def test_pad_rectangle_and_warnings():
    p = dc.pad_capacitance(height_mm=0.2, eps_r=4.0, width_mm=1.2, length_mm=1.0)
    assert p.c_plate_f == pytest.approx(EPS0 * 4.0 * 1.2e-3 * 1.0e-3 / 0.2e-3, rel=1e-9, abs=0.0)
    # the stated estimate: perimeter x the disk's edge term per unit length at the equal-area radius
    a_eq = math.sqrt(1.2 * 1.0 / math.pi)
    edge = math.log(math.pi * a_eq / (2 * 0.2)) + math.log(16.0) - 1.0
    assert p.c_fringe_f == pytest.approx(EPS0 * 4.0 * 2 * (1.2 + 1.0) * 1e-3 / math.pi * edge, rel=1e-9,
                                         abs=0.0)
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

def test_slot_inductance_form_and_constant(si_row):
    """Slot: no worked example; book worked example HSDD p. 194 (sec. 5.3) not yet checked
    (open item). L = 0.197 nH/mm * D * ln(D/W): KiPI's constant. The notes quoting J&G print
    "5 D ln(D/W)" without units; KiPI's comment reads it as 5 nH/in (0.19685 nH/mm). Our
    inference, checked only dimensionally: 5 nH/in is within 2 % of mu0/2pi (5.08 nH/in)."""
    si_row("1.6a-slot", case="form and constant")
    assert dc.SLOT_H_PER_M == pytest.approx(0.197e-9 / 1e-3, rel=1e-9, abs=0.0)
    assert _rel(dc.SLOT_H_PER_M, 5e-9 / INCH_M) < 1e-3
    assert _rel(5e-9 / INCH_M, MU0 / (2 * math.pi)) < 0.02
    s = dc.slot_inductance(slot_length_mm=10.0, trace_width_mm=0.2)
    assert s.l_h == pytest.approx(0.197e-9 * 10.0 * math.log(50.0), rel=1e-9, abs=0.0)
    assert s.warnings == () and s.eps_r is None
    assert any("middle" in a for a in s.assumptions)


def test_slot_scaling_and_limits(si_row):
    si_row("1.6a-validity", case="slot")
    a = dc.slot_inductance(slot_length_mm=8.0, trace_width_mm=0.25)
    b = dc.slot_inductance(slot_length_mm=24.0, trace_width_mm=0.75)
    assert b.l_h == pytest.approx(3.0 * a.l_h, rel=1e-9, abs=0.0)            # L(kD, kW) = k L(D, W)
    z = dc.slot_inductance(slot_length_mm=0.2, trace_width_mm=0.25)
    assert z.l_h == 0.0 and len(z.warnings) == 1 and "slot_over_trace_width" in z.warnings[0]
    eq = dc.slot_inductance(slot_length_mm=0.25, trace_width_mm=0.25)  # M-2: D = W is outside, "> 1"
    assert eq.l_h == 0.0 and len(eq.warnings) == 1
    assert "validity range > 1" in eq.warnings[0] and ">= 1" not in eq.warnings[0]
    hot = dc.slot_inductance(slot_length_mm=20.0, trace_width_mm=0.2, eps_r=4.0, f_max_hz=2e9)
    assert any("electrical_length_rad" in w for w in hot.warnings) and hot.eps_r == 4.0
    with pytest.raises(dc.InvalidInputError):                         # f_max needs eps_r
        dc.slot_inductance(slot_length_mm=20.0, trace_width_mm=0.2, f_max_hz=2e9)


# ====================================================================== Task 1.6b: along a channel
# Gates: synthetic boards, expected discontinuities and warnings. Every expected number is derived
# by hand from the boards' class constants (engine/synthetic.py) and si_stackup(): 1 oz copper
# (T_CU) on four layers, three 0.2 mm dielectrics (H) of εr 4.5, F.Cu on top. So the copper
# mid-planes are 2(H + T_CU) apart from F.Cu to In2.Cu and 3(H + T_CU) from F.Cu to B.Cu, and
# B.Cu's lower face is at z = 0. The planes' clearance holes are 64-gons with a vertex at angle 0
# (test_si_sections.py checks it), so a hole of diameter ANTIPAD has its nearest outline point
# ANTIPAD/2 cos(π/64) from its centre (the middle of an edge).

from coppernicus.engine import synthetic as syn  # noqa: E402
from coppernicus.engine.si import sections as sec  # noqa: E402
from coppernicus.engine.si.topology import TopologyError, net_graph  # noqa: E402
from coppernicus.engine.synthetic import IN1, F, SyntheticBoard  # noqa: E402

T_CU, H, ER = syn.OZ1, 0.2, syn.AC_ER
TOL = 1e-9
ANTIPAD_EQ = syn.SiLine.ANTIPAD * math.cos(math.pi / 64)
PAD_C = dict(height_mm=H, eps_r=ER, width_mm=syn.SiLine.PAD, length_mm=syn.SiLine.PAD,
             eps_r_fringe=(ER + 1) / 2)


def found(board, a, b, net="SIG", refs=("GND",), reverse=False, **kw):
    """The sections (Task 1.4) and the discontinuities of ``net`` from pad ``a`` to ``b`` (a pad
    (ref, pin) or a node id)."""
    g = net_graph(board, net)
    na = g.pad_nodes(*a)[0].id
    nb = b if isinstance(b, int) else g.pad_nodes(*b)[0].id
    if reverse:
        na, nb = nb, na
    cs = sec.channel_sections(board, g, g.path(na, nb), refs, syn.si_materials())
    return cs, dc.channel_discontinuities(board, g, cs, syn.si_materials(), **kw)


def kinds(d):
    return [x.kind for x in d.discontinuities]


def at(x, a, b):
    assert abs(x.start_mm - a) <= TOL and abs(x.end_mm - b) <= TOL, (x.kind, x.start_mm, x.end_mm, a, b)


def has(warnings, *words):
    return any(all(w in text for w in words) for text in warnings)


def regions_covered(cs, d):
    """Every region of Task 1.4 has its discontinuities, at the region's own start and end."""
    for i, r in enumerate(cs.regions):
        mine = [x for x in d.discontinuities if x.region == i]
        assert mine, (i, r)
        for x in mine:
            at(x, r.start_mm, r.end_mm)


def test_microstrip_pads_are_lumped_c_to_the_plane_below():
    g = syn.Microstrip
    cs, d = found(syn.microstrip_board(), ("U1", "1"), ("U2", "1"))
    assert kinds(d) == [dc.KIND_PAD, dc.KIND_PAD]
    regions_covered(cs, d)
    want = dc.pad_capacitance(**PAD_C)
    for x, item in zip(d.discontinuities, ("u1_1", "u2_1")):
        assert x.items == (item,) and x.layers == ("F.Cu", "In1.Cu")
        assert isinstance(x.model, dc.PadCapacitance)
        assert x.model.c_f == pytest.approx(want.c_f, rel=1e-9, abs=0.0)
        assert x.model.shape == "rectangle" and x.model.eps_r_fringe == pytest.approx((ER + 1) / 2,
                                                                                      rel=1e-9, abs=0.0)
        # a/h = sqrt(PAD^2/π)/H = 1.69 < 3: the limit is named in the warning
        assert has(x.warnings, "radius_over_height")
    at(d.discontinuities[0], 0.0, g.PAD / 2)
    assert not d.of_kind(dc.KIND_REFERENCE_CHANGE) and not d.of_kind(dc.KIND_SLOT)
    assert has(d.warnings, "U1.1", "radius_over_height")


def test_stripline_vias_stubs_and_the_reference_change_at_each_via(si_row):
    si_row("1.6b-boards", case="stripline vias, stubs, reference changes")
    g = syn.Stripline
    cs, d = found(syn.stripline_board(), ("U1", "1"), ("U2", "1"))
    K = dc
    assert kinds(d) == [K.KIND_PAD, K.KIND_VIA, K.KIND_VIA_STUB, K.KIND_REFERENCE_CHANGE,
                        K.KIND_VIA, K.KIND_VIA_STUB, K.KIND_REFERENCE_CHANGE, K.KIND_PAD]
    regions_covered(cs, d)
    via, stub, ref = d.discontinuities[1:4]
    v0 = g.X_VIA[0]
    at(via, v0 - g.VIA / 2, v0 + g.VIA / 2)
    # the pi model over the traversed length only (F.Cu to In2.Cu mid-planes), the antipad from the
    # plane's hole on In1.Cu (the only plane the traversed part crosses)
    traversed = 2 * (H + T_CU)
    want = dc.via_model(traversed, g.DRILL, g.VIA, ANTIPAD_EQ, ER)
    assert via.layers == ("F.Cu", "In2.Cu") and via.items == ("v0",)
    assert via.model.length_mm == pytest.approx(traversed, rel=1e-9, abs=0.0)
    assert via.model.antipad_diameter_mm == pytest.approx(ANTIPAD_EQ, rel=1e-9, abs=0.0)
    assert via.model.eps_r == pytest.approx(ER, rel=1e-9, abs=0.0)
    assert via.model.l_h == pytest.approx(want.l_h, rel=1e-9, abs=0.0)
    assert via.model.c_f == pytest.approx(want.c_f, rel=1e-9, abs=0.0)
    assert has(via.warnings, "length_over_diameter")            # h/d = 0.47/0.3 < 5
    # the stub: In2.Cu mid-plane to the barrel's end at B.Cu's lower face (z = 0)
    stub_len = H + T_CU + T_CU / 2
    want_stub = dc.via_stub(stub_len, g.DRILL, ANTIPAD_EQ, ER)
    assert stub.layers == ("In2.Cu", "B.Cu")
    assert stub.model.length_mm == pytest.approx(stub_len, rel=1e-9, abs=0.0)
    assert stub.model.z0_ohm == pytest.approx(want_stub.z0_ohm, rel=1e-9, abs=0.0)
    assert stub.model.c_f == pytest.approx(want_stub.c_f, rel=1e-9, abs=0.0)
    # the reference: F.Cu lead over GND In1.Cu; stripline between GND In1.Cu and GND B.Cu. In1.Cu
    # carries on; B.Cu's return needs a GND via joining In1.Cu and B.Cu: there is none.
    at(ref, v0 - g.VIA / 2, v0 + g.VIA / 2)
    assert len(ref.returns) == 1
    r = ref.returns[0]
    assert (r.from_ref, r.to_ref, r.stitch) == (("GND", "In1.Cu"), ("GND", "B.Cu"), None)
    assert r.search_radius_mm == dc.STITCH_SEARCH_RADIUS_MM == 50.0
    assert has(ref.warnings, "v0", "GND (B.Cu)", "50 mm", "ideal")
    # the second via, walked In2.Cu -> F.Cu: the mirror
    via1, stub1, ref1 = d.discontinuities[4:7]
    assert via1.layers == ("In2.Cu", "F.Cu") and stub1.layers == ("In2.Cu", "B.Cu")
    assert via1.model.c_f == pytest.approx(want.c_f, rel=1e-9, abs=0.0)
    r1 = ref1.returns[0]
    assert (r1.from_ref, r1.to_ref, r1.stitch) == (("GND", "B.Cu"), ("GND", "In1.Cu"), None)


def test_clearance_holes_are_the_vias_not_slots_and_are_counted_once():
    """Ruling: the line over a plane's clearance hole stays line (Task 1.4's sections are kept as
    they are), the via model counts only the via's own pad/barrel/antipad C over its region, and
    the hole is no slot, notch or split."""
    for board in (syn.stripline_board(), syn.layer_change_board()):
        cs, d = found(board, ("U1", "1"), ("U2", "1"))
        for kind in (dc.KIND_SLOT, dc.KIND_NOTCH, dc.KIND_PLANE_SPLIT):
            assert not d.of_kind(kind)
        for x in d.of_kind(dc.KIND_VIA):
            r = cs.regions[x.region]
            assert x.start_mm == r.start_mm and x.end_mm == r.end_mm
        assert abs(cs.line_length_mm + cs.region_length_mm - cs.track_length_mm) <= TOL


def test_layer_change_names_the_stitching_via_and_its_distance():
    g = syn.LayerChange
    cs, d = found(syn.layer_change_board(), ("U1", "1"), ("U2", "1"))
    assert kinds(d) == [dc.KIND_PAD, dc.KIND_VIA, dc.KIND_REFERENCE_CHANGE, dc.KIND_PAD]
    regions_covered(cs, d)
    via, ref = d.discontinuities[1:3]
    full = 3 * (H + T_CU)                                   # F.Cu to B.Cu mid-planes: no stub
    assert via.layers == ("F.Cu", "B.Cu") and via.model.length_mm == pytest.approx(full, rel=1e-9, abs=0.0)
    assert via.model.c_f == pytest.approx(dc.via_model(full, g.DRILL, g.VIA, ANTIPAD_EQ, ER).c_f, rel=1e-9,
                                          abs=0.0)
    assert not d.of_kind(dc.KIND_VIA_STUB)
    (r,) = ref.returns
    assert (r.from_ref, r.to_ref) == (("GND", "In1.Cu"), ("GND", "In2.Cu"))
    assert (r.x_mm, r.y_mm) == (g.X_VIA, 0.0)
    assert r.stitch.kind == "via" and r.stitch.item == "v1"
    assert r.stitch.distance_mm == pytest.approx(math.hypot(g.STITCH[0] - g.X_VIA, g.STITCH[1]), rel=1e-12,
                                                 abs=0.0)
    assert has(ref.warnings, "v0", "v1", "1.5 mm", "ideal")
    # a search radius below the stitching via's distance: none found, said with the radius
    _, d = found(syn.layer_change_board(), ("U1", "1"), ("U2", "1"), search_radius_mm=1.0)
    (r,) = d.of_kind(dc.KIND_REFERENCE_CHANGE)[0].returns
    assert r.stitch is None and r.search_radius_mm == 1.0
    assert has(d.warnings, "no via", "GND", "within 1 mm")


def test_reversed_path_gives_the_mirrored_discontinuities():
    g = syn.LayerChange
    cs, d = found(syn.layer_change_board(), ("U1", "1"), ("U2", "1"), reverse=True)
    L = cs.track_length_mm
    assert kinds(d) == [dc.KIND_PAD, dc.KIND_VIA, dc.KIND_REFERENCE_CHANGE, dc.KIND_PAD]
    via, ref = d.discontinuities[1:3]
    at(via, L - g.X_VIA - g.VIA / 2, L - g.X_VIA + g.VIA / 2)
    assert via.layers == ("B.Cu", "F.Cu")
    (r,) = ref.returns
    assert (r.from_ref, r.to_ref) == (("GND", "In2.Cu"), ("GND", "In1.Cu"))
    assert r.stitch.item == "v1" and r.stitch.distance_mm == pytest.approx(g.STITCH[1], rel=1e-12, abs=0.0)


def test_closed_slot_gets_johnsons_slot_inductance(si_row):
    si_row("1.6b-boards", case="closed slot")
    g = syn.Slot
    cs, d = found(syn.slot_board(), ("U1", "1"), ("U2", "1"))
    assert kinds(d) == [dc.KIND_PAD, dc.KIND_SLOT, dc.KIND_PAD]
    (slot,) = d.of_kind(dc.KIND_SLOT)
    at(slot, *g.X_SLOT)
    D = g.CLOSED[1] - g.CLOSED[0]
    want = dc.slot_inductance(D, g.W, eps_r=ER)
    assert isinstance(slot.model, dc.SlotInductance)
    assert slot.model.slot_length_mm == pytest.approx(D, rel=1e-9, abs=0.0)
    assert slot.model.trace_width_mm == pytest.approx(g.W, rel=1e-9, abs=0.0)
    assert slot.model.l_h == pytest.approx(want.l_h, rel=1e-9, abs=0.0)
    # the X4 ruling (Task 6.7 follow-up): every modelled crossing says the value is an order of magnitude
    assert slot.layers == ("F.Cu", "In1.Cu") and slot.warnings == (
        f"slot crossing: series L {slot.model.l_h * 1e9:.3g} nH from J&G's closed form, an "
        "order-of-magnitude estimate that may overstate it many times (independent PEEC check on synthetic "
        "slots: 2-12× less); stitch the slot or reroute rather than rely on the value",)
    assert slot.warnings[0] in d.warnings
    v = slot.values
    assert v["slot_length_mm"] == pytest.approx(D, rel=1e-9, abs=0.0)
    assert v["slot_width_mm"] == pytest.approx(g.X_SLOT[1] - g.X_SLOT[0], rel=1e-9, abs=0.0)
    assert v["nearer_end_mm"] == pytest.approx(D / 2, rel=1e-9, abs=0.0)
    # KiPI's noise/splits.py passes half the gap's longest extent: reported beside, not used
    assert v["kipi_detour_mm"] == pytest.approx(D / 2, rel=1e-9, abs=0.0)
    assert not d.of_kind(dc.KIND_REFERENCE_CHANGE)


def test_off_centre_slot_reports_its_crossing():
    g = syn.Slot
    _, d = found(syn.slot_board(g.OFFSET), ("U1", "1"), ("U2", "1"))
    (slot,) = d.of_kind(dc.KIND_SLOT)
    D = g.OFFSET[1] - g.OFFSET[0]
    assert slot.model.l_h == pytest.approx(dc.slot_inductance(D, g.W, eps_r=ER).l_h, rel=1e-9, abs=0.0)
    assert slot.values["nearer_end_mm"] == pytest.approx(0.0 - g.OFFSET[0], rel=1e-9, abs=0.0)
    assert any("upper estimate" in a for a in slot.assumptions)


def test_notch_and_cut_through_plane_have_no_slot_model():
    g = syn.Slot
    _, d = found(syn.slot_board(g.NOTCH), ("U1", "1"), ("U2", "1"))
    assert kinds(d) == [dc.KIND_PAD, dc.KIND_NOTCH, dc.KIND_PAD]
    (notch,) = d.of_kind(dc.KIND_NOTCH)
    at(notch, *g.X_SLOT)
    assert notch.model is None and has(notch.warnings, "no model", "GND (In1.Cu)")
    # a cut through the whole plane: two pieces, the return must leave In1.Cu; the stitching vias
    # of GND on each side are named, each from where the line leaves or reaches its piece
    _, d = found(syn.slot_board(g.SPLIT, stitches=True), ("U1", "1"), ("U2", "1"))
    (split,) = d.of_kind(dc.KIND_PLANE_SPLIT)
    at(split, *g.X_SLOT)
    assert split.model is None
    a, b = split.returns
    assert a.from_ref == a.to_ref == b.from_ref == b.to_ref == ("GND", "In1.Cu")
    (sa, sb) = g.STITCHES
    assert a.stitch.item == "v0" and (a.x_mm, a.y_mm) == (g.X_SLOT[0], 0.0)
    assert a.stitch.distance_mm == pytest.approx(math.hypot(sa[0] - g.X_SLOT[0], sa[1]), rel=1e-12, abs=0.0)
    assert b.stitch.item == "v1" and (b.x_mm, b.y_mm) == (g.X_SLOT[1], 0.0)
    assert b.stitch.distance_mm == pytest.approx(math.hypot(sb[0] - g.X_SLOT[1], sb[1]), rel=1e-12, abs=0.0)
    assert has(split.warnings, "v0", "v1", "ideal")
    _, d = found(syn.slot_board(g.SPLIT), ("U1", "1"), ("U2", "1"))
    (split,) = d.of_kind(dc.KIND_PLANE_SPLIT)
    assert [r.stitch for r in split.returns] == [None, None]
    assert has(split.warnings, "no via", "within 50 mm")


def test_no_reference_gap_between_two_pieces_is_a_plane_split():
    g = syn.NoReference
    _, d = found(syn.no_reference_board(), ("U1", "1"), ("U2", "1"))
    assert kinds(d) == [dc.KIND_PAD, dc.KIND_PLANE_SPLIT, dc.KIND_PAD]
    (split,) = d.of_kind(dc.KIND_PLANE_SPLIT)
    at(split, *g.GAP)
    assert [r.stitch for r in split.returns] == [None, None]
    assert has(split.warnings, "no via", "GND", "In1.Cu")


def test_reference_change_between_nets_names_the_nearest_capacitor():
    g = syn.SplitNets
    refs = ("GND", g.RAIL)
    _, d = found(syn.split_nets_board(), ("U1", "1"), ("U2", "1"), refs=refs)
    assert kinds(d) == [dc.KIND_PAD, dc.KIND_REFERENCE_CHANGE, dc.KIND_PAD]
    (ref,) = d.of_kind(dc.KIND_REFERENCE_CHANGE)
    at(ref, *g.GAP)
    assert ref.region is None
    (r,) = ref.returns
    assert (r.from_ref, r.to_ref) == (("GND", "In1.Cu"), (g.RAIL, "In1.Cu"))
    mid = (sum(g.GAP) / 2, 0.0)
    assert (r.x_mm, r.y_mm) == mid
    (c1, (cx, cy)) = g.CAPS[0]
    assert r.stitch.kind == "capacitor" and r.stitch.item == c1
    assert (r.stitch.x_mm, r.stitch.y_mm) == (cx, cy)
    assert r.stitch.distance_mm == pytest.approx(math.hypot(cx - mid[0], cy), rel=1e-12, abs=0.0)
    assert has(ref.warnings, "C1", "GND (In1.Cu)", "+3V3 (In1.Cu)", "ideal")
    # radius below C1's distance and above none: none named
    _, d = found(syn.split_nets_board(), ("U1", "1"), ("U2", "1"), refs=refs, search_radius_mm=2.0)
    (r,) = d.of_kind(dc.KIND_REFERENCE_CHANGE)[0].returns
    assert r.stitch is None and has(d.warnings, "no capacitor", "within 2 mm")


def test_line_running_off_its_plane_is_a_reference_change_to_none():
    """ArcEdge: the plane covers y <= Y_EDGE; on the arc (centre (S, R)) the track's inner copper
    edge, radius R - W/2, reaches y = Y_EDGE first, at angle acos((R - Y_EDGE)/(R - W/2))."""
    g = syn.ArcEdge
    _, d = found(syn.arc_edge_board(), ("U1", "1"), ("U2", "1"))
    (ref,) = d.of_kind(dc.KIND_REFERENCE_CHANGE)
    p = g.S + g.R * math.acos((g.R - g.Y_EDGE) / (g.R - g.W / 2))
    at(ref, p, p)
    (r,) = ref.returns
    assert (r.from_ref, r.to_ref, r.stitch) == (("GND", "In1.Cu"), None, None)
    assert has(ref.warnings, "no reference after")


def test_branches_are_t_nodes_with_their_arms():
    g = syn.Stub
    cs, d = found(syn.stub_board(), ("U1", "1"), ("U2", "1"))
    assert kinds(d) == [dc.KIND_PAD, dc.KIND_BRANCH, dc.KIND_PAD]
    regions_covered(cs, d)
    (br,) = d.of_kind(dc.KIND_BRANCH)
    assert br.model is None
    (arm,) = br.arms
    assert arm.items == ("track#1",) and arm.end == "open_end"
    assert arm.length_mm == pytest.approx(g.Y_END, rel=1e-12, abs=0.0)
    t = syn.TBranch
    cs, d = found(syn.t_branch_board(), ("U1", "1"), ("U2", "1"))
    regions_covered(cs, d)
    (br,) = d.of_kind(dc.KIND_BRANCH)
    (arm,) = br.arms
    down = t.JUNCTION[1] - t.CORNERS[1][1]
    run = t.U3[0] - t.CORNERS[1][0]
    assert arm.items == ("track#3", "track#4") and arm.end == "pad" and arm.end_item == "U3.1"
    assert arm.length_mm == pytest.approx(down + run, rel=1e-12, abs=0.0)


def test_via_without_reference_copper_has_no_model_and_says_so(si_row):
    si_row("1.6b-warnings", case="via without reference copper")
    cs, d = found(syn.trap_board("through"), ("U1", "1"), ("U2", "1"), refs=())
    assert kinds(d) == [dc.KIND_PAD, dc.KIND_VIA, dc.KIND_PAD]
    regions_covered(cs, d)
    via = d.of_kind(dc.KIND_VIA)[0]
    assert via.model is None and has(via.warnings, "v0", "no model", "antipad")
    for pad in d.of_kind(dc.KIND_PAD):
        assert pad.model is None and has(pad.warnings, "no model", "no reference")
    assert not d.of_kind(dc.KIND_REFERENCE_CHANGE)


def test_via_passed_on_one_layer_is_all_stub():
    """A track ends on a through via on F.Cu and another leaves it on F.Cu: no layer change, so no
    pi model; the barrel from F.Cu's mid-plane to its end at B.Cu's lower face is one open stub."""
    w = syn.SiLine
    b = SyntheticBoard("pass_through", syn.si_stackup())
    b.square_pad("U1", "1", "SIG", 0.0, 0.0, w.PAD)
    b.square_pad("U2", "1", "SIG", 20.0, 0.0, w.PAD)
    b.track("SIG", F, w.W, (0.0, 0.0), (10.0, 0.0))
    b.track("SIG", F, w.W, (10.0, 0.0), (20.0, 0.0))
    b.typed_via("SIG", 10.0, 0.0, w.LAYERS, "through", w.DRILL, w.VIA)
    b.zone("GND", IN1, box_hole((-5.0, -5.0, 25.0, 5.0), (10.0, 0.0)))
    board = b.snapshot()
    _, d = found(board, ("U1", "1"), ("U2", "1"))
    assert kinds(d) == [dc.KIND_PAD, dc.KIND_VIA_STUB, dc.KIND_PAD]
    (stub,) = d.of_kind(dc.KIND_VIA_STUB)
    length = 3 * (H + T_CU) + T_CU / 2
    assert stub.layers == ("F.Cu", "B.Cu")
    assert stub.model.length_mm == pytest.approx(length, rel=1e-9, abs=0.0)
    # the only wall is In1.Cu's hole: the stub's coaxial wall
    assert stub.model.antipad_diameter_mm == pytest.approx(ANTIPAD_EQ, rel=1e-9, abs=0.0)
    assert not d.of_kind(dc.KIND_REFERENCE_CHANGE) and not d.of_kind(dc.KIND_SLOT)


def box_hole(rect, xy):
    """A rectangle with a 64-gon clearance hole of diameter ANTIPAD at ``xy``."""
    from shapely.geometry import Point, box
    return box(*rect).difference(Point(*xy).buffer(syn.SiLine.ANTIPAD / 2, quad_segs=16))


def test_validity_limits_at_f_max_are_warnings_naming_the_limit(si_row):
    si_row("1.6b-warnings", case="validity limits at f_max")
    _, d = found(syn.stripline_board(), ("U1", "1"), ("U2", "1"), f_max_hz=100e9)
    assert d.f_max_hz == 100e9
    assert has(d.of_kind(dc.KIND_VIA)[0].warnings, "electrical_length_rad")
    assert has(d.of_kind(dc.KIND_VIA_STUB)[0].warnings, "f_max_over_te11_cutoff")
    assert has(d.of_kind(dc.KIND_PAD)[0].warnings, "electrical_length_rad")
    _, d = found(syn.stripline_board(), ("U1", "1"), ("U2", "1"))
    assert any("not checked" in a for x in d.discontinuities for a in x.assumptions)


def test_every_region_of_every_board_has_its_discontinuities(si_row):
    si_row("1.6b-boards", case="every region of every synthetic board")
    boards = [(syn.microstrip_board(), ("U2", "1")), (syn.stripline_board(), ("U2", "1")),
              (syn.layer_change_board(), ("U2", "1")), (syn.stub_board(), ("U2", "1")),
              (syn.t_branch_board(), ("U2", "1")), (syn.t_branch_board(), ("U3", "1")),
              (syn.arcs_board(), ("U2", "1")), (syn.no_reference_board(), ("U2", "1")),
              (syn.width_step_board(), ("U2", "1")), (syn.neighbour_board(), ("U2", "1")),
              (syn.arc_edge_board(), ("U2", "1")), (syn.slot_board(), ("U2", "1")),
              (syn.slot_board(syn.Slot.SPLIT, stitches=True), ("U2", "1")),
              (syn.split_nets_board(), ("U2", "1")), (syn.series_r_board(), ("R1", "1"), "SIG_A")]
    for board, end, *net in boards:
        for rev in (False, True):
            cs, d = found(board, ("U1", "1"), end, net=(net or ["SIG"])[0], reverse=rev)
            regions_covered(cs, d)
            starts = [x.start_mm for x in d.discontinuities]
            assert starts == sorted(starts)
            assert all(w in d.warnings for x in d.discontinuities for w in x.warnings)


def test_assumptions_state_the_definitions():
    _, d = found(syn.slot_board(), ("U1", "1"), ("U2", "1"))
    text = " ".join(d.assumptions)
    for words in ("slot length", "UNVERIFIED", "minimum rotated rectangle", "50 mm", "antipad",
                  "(εr + 1)/2", "capacitor"):
        assert words in text, words


def test_bad_input_raises():
    board = syn.microstrip_board()
    cs, _ = found(board, ("U1", "1"), ("U2", "1"))
    with pytest.raises(dc.InvalidInputError):
        dc.channel_discontinuities(board, net_graph(board, "SIG"), cs, syn.si_materials(), f_max_hz=0.0)
    with pytest.raises(dc.InvalidInputError):
        dc.channel_discontinuities(board, net_graph(board, "SIG"), cs, syn.si_materials(),
                                   search_radius_mm=-1.0)
    other = syn.stub_board()
    with pytest.raises(dc.InvalidInputError):
        dc.channel_discontinuities(other, net_graph(other, "SIG"), cs, syn.si_materials())
    assert TopologyError  # imported for the graph errors the caller may see


def plane_with_holes(rect, centres):
    """A rectangle with a 64-gon clearance hole of diameter ANTIPAD at each centre."""
    from shapely.geometry import Point, box
    g = box(*rect)
    for xy in centres:
        g = g.difference(Point(*xy).buffer(syn.SiLine.ANTIPAD / 2, quad_segs=16))
    return g


def test_track_on_a_via_stub_is_a_branch_and_the_stub_has_no_model():
    """F.Cu → v0 (5, 0) → In2.Cu → v1 (15, 0) → F.Cu, a GND plane on In1.Cu only, and a B.Cu track
    leaving v0 to an open end 4 mm away: v0's In2.Cu → B.Cu barrel carries that track, so it is no
    open stub (no model, warned) and the track is an arm of a branch at v0. v1's stub has no plane
    round it (In2.Cu and B.Cu carry none): no model, warned."""
    w = syn.SiLine
    b = SyntheticBoard("stub_branch", syn.si_stackup())
    b.square_pad("U1", "1", "SIG", 0.0, 0.0, w.PAD)
    b.square_pad("U2", "1", "SIG", 20.0, 0.0, w.PAD)
    b.track("SIG", F, w.W, (0.0, 0.0), (5.0, 0.0))
    b.track("SIG", syn.IN2, w.W_INNER, (5.0, 0.0), (15.0, 0.0))
    b.track("SIG", F, w.W, (15.0, 0.0), (20.0, 0.0))
    b.track("SIG", syn.B, w.W, (5.0, 0.0), (5.0, 4.0))
    for x in (5.0, 15.0):
        b.typed_via("SIG", x, 0.0, w.LAYERS, "through", w.DRILL, w.VIA)
    b.zone("GND", IN1, plane_with_holes((-5.0, -5.0, 25.0, 5.0), [(5.0, 0.0), (15.0, 0.0)]))
    cs, d = found(b.snapshot(), ("U1", "1"), ("U2", "1"))
    K = dc
    assert kinds(d) == [K.KIND_PAD, K.KIND_VIA, K.KIND_VIA_STUB, K.KIND_BRANCH, K.KIND_VIA,
                        K.KIND_VIA_STUB, K.KIND_PAD]
    regions_covered(cs, d)
    via0, stub0, br, via1, stub1 = d.discontinuities[1:6]
    assert via0.model is not None and via0.layers == ("F.Cu", "In2.Cu")
    assert stub0.model is None and has(stub0.warnings, "v0", "B.Cu", "not an open stub")
    (arm,) = br.arms
    assert arm.items == ("track#3",) and arm.layer == "B.Cu" and arm.end == "open_end"
    assert arm.length_mm == pytest.approx(4.0, rel=1e-12, abs=0.0)
    assert any("through the barrel's stub" in a for a in br.assumptions)
    assert stub1.model is None and has(stub1.warnings, "v1", "no antipad wall")
    assert not d.of_kind(dc.KIND_REFERENCE_CHANGE)       # In1.Cu above the line all along


def test_series_resistor_net_ends_on_the_resistor_pad():
    g = syn.SeriesR
    cs, d = found(syn.series_r_board(), ("U1", "1"), ("R1", "1"), net=g.NETS[0])
    assert kinds(d) == [dc.KIND_PAD, dc.KIND_PAD]
    regions_covered(cs, d)
    r1 = d.discontinuities[1]
    want = dc.pad_capacitance(**{**PAD_C, "width_mm": g.R_PAD, "length_mm": g.R_PAD})
    assert r1.items == ("r1_1",) and r1.model.c_f == pytest.approx(want.c_f, rel=1e-9, abs=0.0)


def test_antipad_walls_are_only_the_layers_own_confirmed_nets():
    """Stripline with GND confirmed on B.Cu only: In1.Cu's copper is no reference, so the traversed
    part of each via (F.Cu to In2.Cu, past In1.Cu only) has no wall and no model; the stub (In2.Cu to
    B.Cu) has B.Cu's hole for its wall."""
    g = syn.Stripline
    cs, d = found(syn.stripline_board(), ("U1", "1"), ("U2", "1"), refs={"B.Cu": ("GND",)})
    regions_covered(cs, d)
    via, stub = d.of_kind(dc.KIND_VIA)[0], d.of_kind(dc.KIND_VIA_STUB)[0]
    assert via.model is None and has(via.warnings, "v0", "no antipad wall")
    assert stub.model.antipad_diameter_mm == pytest.approx(ANTIPAD_EQ, rel=1e-9, abs=0.0)
    want = dc.via_stub(H + T_CU + T_CU / 2, g.DRILL, ANTIPAD_EQ, ER)
    assert stub.model.c_f == pytest.approx(want.c_f, rel=1e-9, abs=0.0)
    assert not d.of_kind(dc.KIND_REFERENCE_CHANGE)       # B.Cu below the line on both sides


def test_the_pad_assumption_and_the_fringe_citation_are_current():
    """M1 review A, M7: the cuts carry the solder mask since Task 1.5 (the pad model does not), and the
    fringe citation's equation number was not checked against the book (UNVERIFIED, Task 1.6b)."""
    pads = next(a for a in dc.CHANNEL_ASSUMPTIONS if a.startswith("Pads:"))
    assert "until Task 1.5" not in pads and "solder mask" in pads
    assert "UNVERIFIED" in dc.SRC_FRINGE and dc.SRC_FRINGE in pads
