"""Task 2.8 gates: the line's DC resistance and the D5 loss estimate, ``coppernicus.engine.si.loss``.

Gates (owner-approved numbers, plan Task 2.8):
- R_dc of a rectangle = rho / (w t) to 1e-9 relative (exact by construction: the area of the
  signal conductor's polygon);
- coax: Wheeler's FEM R' against the closed form R_s/(2 pi) (1/a + 1/b), within delta/(4a) relative
  (the second-order term of the one-sided delta/2 recession, derived in
  :func:`test_coax_wheeler_resistance_against_the_closed_form`) plus the propagated extraction error;
- homogeneous medium: alpha_d = pi f sqrt(eps_r) tan_d / c to 1e-9 relative (C_tand = tan_d C exactly
  on the same mesh);
- the warning appears and does not appear on two synthetic channels either side of the threshold
  (lengths derived in the test from the formula).
"""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
import shapely
from scipy.constants import c as C0_M_PER_S
from scipy.constants import mu_0

from coppernicus.engine import meshing
from coppernicus.engine.si import loss
from coppernicus.engine.si.stackup import SiStackup
from coppernicus.engine.si.xsection import (
    Conductor,
    ConformalCoat,
    CrossSection,
    DielectricBand,
    DomainBox,
    PolygonShape,
    SegmentShape,
)
from coppernicus.engine.si.xsection_accuracy import ErrorControl

needs_rust = pytest.mark.skipif("rust" not in meshing.available(),
                                reason="the rust mesher (coppermesh, tools/mesher_rs) is not built here")

RHO = 1.7241e-8          # ohm m, the stackup default (any positive value would do)
SUBSTRATE = DielectricBand(0.0, 0.2, epsilon_r=4.3, loss_tangent=0.02, name="core")
BOX = DomainBox(-3.0, 3.0, -0.5, 3.0)


def _plane(name="reference:GND"):
    return Conductor(name, "reference", (PolygonShape.rectangle(-3.0, 3.0, -0.035, 0.0),), "GND")


def _section(*conductors) -> CrossSection:
    return CrossSection(tuple(conductors), (SUBSTRATE,), BOX)


# ---- R_dc ----------------------------------------------------------------------------------------------


def test_r_dc_of_a_rectangle_is_rho_over_w_t():
    """Gate: R_dc = rho / (w t) to 1e-9 relative (exact by construction, GC9: the shoelace area of a
    rectangle is w·t up to rounding)."""
    w, t = 0.2, 0.035
    line = Conductor("signal", "signal", (PolygonShape.rectangle(-0.1, 0.1, 0.2, 0.2 + t),), "SIG")
    r = loss.r_dc_ohm_per_m(_section(_plane(), line), RHO)
    expected = RHO / (w * 1e-3 * t * 1e-3)
    print("R_dc rectangle (ohm/m):", r, "expected", expected)
    assert r == pytest.approx(expected, rel=1e-9)


def test_r_dc_of_an_etched_trapezoid_is_rho_over_its_area():
    """The builder passes the etched shape (Task 1.5's trapezoid): A = (W + W_top)/2 · T, to 1e-9
    (exact by construction)."""
    w, t, inset = 0.2, 0.035, 0.0245 / 2          # LordOfTheOhms' 0.7·T, half on each side
    shape = PolygonShape.trapezoid(-0.1, 0.1, 0.2, 0.2 + t, inset_left_mm=inset, inset_right_mm=inset)
    line = Conductor("signal", "signal", (shape,), "SIG")
    r = loss.r_dc_ohm_per_m(_section(_plane(), line), RHO)
    area_m2 = (w + (w - 2 * inset)) / 2 * t * 1e-6
    assert r == pytest.approx(RHO / area_m2, rel=1e-9)


def test_r_dc_takes_the_line_the_first_signal_conductor():
    """The line is the first signal conductor (matrix row 0), as both cut builders name it; references
    and neighbour signal conductors (wider here) do not enter; several shapes of the line are unioned
    (two touching halves = one rectangle)."""
    t = 0.035
    halves = (PolygonShape.rectangle(-0.1, 0.0, 0.2, 0.2 + t), PolygonShape.rectangle(0.0, 0.1, 0.2, 0.2 + t))
    line = Conductor("signal", "signal", halves, "SIG")
    neighbour = Conductor("neighbour:N", "signal", (PolygonShape.rectangle(0.5, 1.5, 0.2, 0.2 + t),), "N")
    r = loss.r_dc_ohm_per_m(_section(_plane(), line, neighbour), RHO)
    assert r == pytest.approx(RHO / (0.2e-3 * t * 1e-3), rel=1e-9)


def test_r_dc_subtracts_holes():
    """A polygon with a hole: its copper area is the exterior minus the hole (to 1e-9)."""
    outer = ((-0.2, 0.1), (0.2, 0.1), (0.2, 0.5), (-0.2, 0.5))
    hole = ((-0.1, 0.2), (0.1, 0.2), (0.1, 0.4), (-0.1, 0.4))
    line = Conductor("signal", "signal", (PolygonShape(outer, holes_mm=(hole,)),), "SIG")
    r = loss.r_dc_ohm_per_m(_section(_plane(), line), RHO)
    assert r == pytest.approx(RHO / ((0.16 - 0.04) * 1e-6), rel=1e-9)


@pytest.mark.parametrize("shapes", [
    (SegmentShape((-0.1, 0.2), (0.1, 0.2)),),
    (PolygonShape.rectangle(-0.1, 0.1, 0.2, 0.235), SegmentShape((0.2, 0.3), (0.4, 0.3))),
], ids=["segment", "polygon+segment"])
def test_r_dc_refuses_zero_thickness_copper(shapes):
    """A zero-thickness segment has no copper area: no DC resistance per unit length (GC4: an error,
    not a silent number)."""
    line = Conductor("signal", "signal", shapes, "SIG")
    with pytest.raises(ValueError, match="zero-thickness"):
        loss.r_dc_ohm_per_m(_section(_plane(), line), RHO)


@pytest.mark.parametrize("rho", [0.0, -1e-8, math.nan, math.inf])
def test_r_dc_refuses_a_bad_resistivity(rho):
    line = Conductor("signal", "signal", (PolygonShape.rectangle(-0.1, 0.1, 0.2, 0.235),), "SIG")
    with pytest.raises(ValueError, match="rho_ohm_m"):
        loss.r_dc_ohm_per_m(_section(_plane(), line), rho)


def test_r_dc_needs_a_cross_section():
    with pytest.raises(TypeError, match="CrossSection"):
        loss.r_dc_ohm_per_m(PolygonShape.rectangle(-0.1, 0.1, 0.2, 0.235), RHO)


# ---- the skin depth, the knee and the slab criterion (no FEM) ----------------------------------------


def test_knee_frequency_and_skin_depth_formulas():
    """f_k = 0.35 / t_r (spec D5, A2) and delta = sqrt(rho / (pi f mu0)) (exact, 1e-12)."""
    assert loss.knee_frequency_hz(1e-9) == pytest.approx(3.5e8, rel=1e-12)
    d = loss.skin_depth_m(RHO, 1e9)
    assert d == pytest.approx(math.sqrt(RHO / (math.pi * 1e9 * mu_0)), rel=1e-12)
    for bad in (0.0, -1e-9, math.nan, math.inf):
        with pytest.raises(ValueError):
            loss.knee_frequency_hz(bad)
        with pytest.raises(ValueError):
            loss.skin_depth_m(RHO, bad)


def _slab_ratio(u):
    """R_ac/R_dc of a slab of thickness T = 2 u delta with equal fields on both faces, from the complex
    form Re[(1+j) u coth((1+j) u)] (the module's closed real form is checked against it)."""
    z = (1 + 1j) * np.asarray(u, dtype=float)
    return np.real(z / np.tanh(z))


def test_slab_crossover_is_where_wheeler_stops_under_estimating():
    """The thickness criterion's derivation (module docstring): u* is the first root of
    exp(-2u) = sin 2u + cos 2u, where the exact slab ratio f(u) meets Wheeler's thick-slab ratio u;
    below u* the slab loses more than Wheeler says (f > u), above it Wheeler is an upper estimate
    within SLAB_MARGIN (f <= u (1 + margin)); f increases from 1, so the excess not estimated below u*
    is under (u* - 1) R_dc."""
    u_star = loss.SLAB_CROSSOVER_U
    assert math.exp(-2 * u_star) == pytest.approx(math.sin(2 * u_star) + math.cos(2 * u_star), abs=1e-12)
    assert float(_slab_ratio(u_star)) == pytest.approx(u_star, rel=1e-10)
    u = np.linspace(0.01, 30.0, 300001)
    f = _slab_ratio(u)
    np.testing.assert_allclose(loss.slab_resistance_ratio(u), f, rtol=1e-12)
    below = u < u_star * (1 - 1e-9)
    assert np.all(f[below] > u[below])
    assert np.all(np.diff(f[u <= u_star]) > 0)
    above = u >= u_star
    worst = float(np.max(f[above] / u[above] - 1))
    print("slab: u* =", u_star, "worst f/u - 1 above u*:", worst, "margin", loss.SLAB_MARGIN)
    assert worst <= loss.SLAB_MARGIN
    assert loss.SLAB_MARGIN < 0.005
    assert loss.WHEELER_MIN_THICKNESS_PER_DELTA == pytest.approx(2 * u_star, rel=1e-15)


# ---- the recession (geometry only) ---------------------------------------------------------------------


def _bounds(shape):
    return shapely.Polygon(shape.exterior_mm).bounds


def test_recession_moves_every_copper_surface_by_the_depth():
    """Every conductor shrinks by the depth on each face (mitre joins: a rectangle stays one); copper
    reaching the box's wall keeps reaching it (the wall is not a copper surface), so the domain check
    continues it in both sections alike."""
    d = 0.002
    line = Conductor("signal", "signal", (PolygonShape.rectangle(-0.15, 0.15, 0.2, 0.235),), "SIG")
    rec = loss.receded(_section(_plane(), line), d)
    assert [c.name for c in rec.conductors] == ["reference:GND", "signal"]
    assert rec.dielectrics == (SUBSTRATE,) and rec.box == BOX
    (plane,), (sig,) = rec.conductors[0].shapes, rec.conductors[1].shapes
    np.testing.assert_allclose(_bounds(sig), (-0.15 + d, 0.2 + d, 0.15 - d, 0.235 - d), atol=1e-12)
    assert len(sig.exterior_mm) == 4
    np.testing.assert_allclose(_bounds(plane), (-3.0, -0.035 + d, 3.0, -d), atol=1e-12)


def test_recession_grows_holes_and_refuses_what_it_cannot_recede():
    outer = ((-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5))
    hole = ((-0.3, -0.3), (0.3, -0.3), (0.3, 0.3), (-0.3, 0.3))
    line = Conductor("signal", "signal", (PolygonShape.rectangle(-0.05, 0.05, -0.05, 0.05),), "SIG")
    shield = Conductor("shield", "reference", (PolygonShape(outer, holes_mm=(hole,)),))
    rec = loss.receded(CrossSection((line, shield), (), DomainBox(-1, 1, -1, 1)), 0.01)
    (ring,) = rec.conductors[1].shapes
    assert shapely.Polygon(ring.exterior_mm, ring.holes_mm).area == pytest.approx(0.98 ** 2 - 0.62 ** 2,
                                                                                    rel=1e-12)
    seg = Conductor("GND", "reference", (SegmentShape((-1.0, -0.5), (1.0, -0.5)),))
    with pytest.raises(ValueError, match="zero-thickness"):
        loss.receded(CrossSection((line, seg), (), DomainBox(-1, 1, -1, 1)), 0.01)
    with pytest.raises(ValueError, match="nothing left"):
        loss.receded(CrossSection((line, shield), (), DomainBox(-1, 1, -1, 1)), 0.06)


# ---- FEM gates -----------------------------------------------------------------------------------------

A_MM, B_MM, ER, TAND = 0.2, 1.0, 4.3, 0.02


def _ngon(r: float, n: int = 720):
    """A regular n-gon with its vertices on the circle of radius r (mm), as Task 0.3a's coax gate."""
    return tuple((r * math.cos(2 * math.pi * k / n), r * math.sin(2 * math.pi * k / n)) for k in range(n))


def _coax() -> CrossSection:
    """Task 0.3a's coax (a 0.2, b 1.0 mm, 720-gons, the shield an annulus to 1.2 mm, box +-1.5 mm),
    one dielectric filling the box (homogeneous), tan_d 0.02."""
    inner = Conductor("signal", "signal", (PolygonShape(_ngon(A_MM)),), "SIG")
    shield = Conductor("shield", "reference", (PolygonShape(_ngon(1.2), holes_mm=(_ngon(B_MM),)),), "GND")
    return CrossSection((inner, shield), (DielectricBand(-2.0, 2.0, epsilon_r=ER, loss_tangent=TAND),),
                        DomainBox(-1.5, 1.5, -1.5, 1.5))


STACKUP = SiStackup.empty()         # the copper defaults: rho(20 degC) = 1.7241e-8 ohm m


@pytest.fixture(scope="module", params=[1e9, 1e8], ids=["1GHz", "100MHz"])
def coax(request):
    f_k = request.param
    return f_k, loss.loss_estimate(_coax(), STACKUP, t_r_s=0.35 / f_k, temp_c=20.0)


@needs_rust
def test_coax_wheeler_resistance_against_the_closed_form(coax):
    """Gate: Wheeler's R' = omega (L_receded - L) against R_s/(2 pi) (1/a + 1/b) (the coax's surface
    resistance on both walls, R_s = rho/delta), within delta/(4a) relative plus the propagated error.

    The bound: receding both walls by delta/2 gives exactly R' = omega mu0/(2 pi) ln((b + delta/2) /
    (a - delta/2)) - (the same at delta = 0). With ln(1 + x) = x - x^2/2 + ..., R' = omega mu0/(2 pi)
    [(delta/2)(1/a + 1/b) + (delta/2)^2/2 (1/a^2 - 1/b^2) + O(delta^3)], and since omega mu0 delta/2 =
    R_s the first term is the closed form; the relative remainder is (delta/4)(1/a - 1/b) <= delta/(4a).
    The 720-gons stand for the circles (their equivalent radius differs by ~1e-5 relative: a shift of
    the closed form far below delta/(4a))."""
    f_k, est = coax
    rho = STACKUP.copper_resistivity_at(20.0)
    delta = math.sqrt(rho / (math.pi * f_k * mu_0))
    a, b = A_MM * 1e-3, B_MM * 1e-3
    closed = rho / delta / (2 * math.pi) * (1 / a + 1 / b)
    analytic = closed * delta / (4 * a)
    err = abs(est.r_ac_ohm_per_m - closed)
    print(f"coax {f_k:.3g} Hz: R' {est.r_ac_ohm_per_m:.6g} ohm/m, closed form {closed:.6g}, relative error "
          f"{err / closed:.3e}; bound delta/(4a) {analytic / closed:.3e} + propagated "
          f"{est.r_ac_error_ohm_per_m / closed:.3e} (reliable {est.r_ac_reliable})")
    assert est.r_ac_estimated
    assert est.skin_depth_m == pytest.approx(delta, rel=1e-12)
    assert err <= analytic + est.r_ac_error_ohm_per_m


@needs_rust
def test_homogeneous_dielectric_attenuation_is_the_tem_formula(coax):
    """Gate: alpha_d = omega C_tand Z0 / 2 equals pi f sqrt(eps_r) tan_d / c to 1e-9 relative in a
    homogeneous medium: C_tand = tan_d C and C = eps_r C0 hold on every mesh level (one material), so
    the extrapolated values keep them, and omega tan_d C sqrt(L/C)/2 = omega tan_d sqrt(mu0 eps0
    eps_r)/2 (GC9, exact by construction)."""
    f_k, est = coax
    expected = math.pi * f_k * math.sqrt(ER) * TAND / C0_M_PER_S
    print(f"alpha_d {est.alpha_d_np_per_m:.12g} Np/m, TEM formula {expected:.12g}")
    assert est.alpha_d_np_per_m == pytest.approx(expected, rel=1e-9)
    assert est.f_k_hz == pytest.approx(f_k, rel=1e-12)


def _microstrip(t=0.035, tand=TAND) -> CrossSection:
    """w 0.30, h 0.20 mm, eps_r 4.3 over a plane reaching the box's side walls (the production case)."""
    plane = Conductor("reference:GND", "reference", (PolygonShape.rectangle(-3.0, 3.0, -0.035, 0.0),), "GND")
    line = Conductor("signal", "signal", (PolygonShape.rectangle(-0.15, 0.15, 0.2, 0.2 + t),), "SIG")
    return CrossSection((plane, line), (DielectricBand(0.0, 0.2, epsilon_r=ER, loss_tangent=tand),),
                        DomainBox(-3.0, 3.0, -0.5, 3.0))


T_R = 1e-9


@pytest.fixture(scope="module")
def microstrip():
    return loss.loss_estimate(_microstrip(), STACKUP, t_r_s=T_R, temp_c=20.0)


@needs_rust
def test_microstrip_estimate_is_consistent(microstrip):
    """The parts add up (alpha_u = max(0, R' - R_dc)/(2 Z0) + alpha_d, the upper end with R' + its
    error), R_dc is r_dc_ohm_per_m's, and the assumptions name the model."""
    e = microstrip
    assert e.r_ac_estimated and e.r_ac_reliable
    assert e.r_dc_ohm_per_m == pytest.approx(loss.r_dc_ohm_per_m(_microstrip(), RHO), rel=1e-12)
    assert e.r_ac_ohm_per_m > e.r_dc_ohm_per_m > 0
    assert 0 < e.r_ac_error_ohm_per_m < e.r_ac_ohm_per_m
    assert e.alpha_c_np_per_m == pytest.approx((e.r_ac_ohm_per_m - e.r_dc_ohm_per_m) / (2 * e.z0_ohm),
                                               rel=1e-12)
    assert e.alpha_c_upper_np_per_m == pytest.approx(
        (e.r_ac_ohm_per_m + e.r_ac_error_ohm_per_m - e.r_dc_ohm_per_m) / (2 * e.z0_ohm), rel=1e-12)
    assert e.alpha_u_np_per_m == pytest.approx(e.alpha_c_np_per_m + e.alpha_d_np_per_m, rel=1e-12)
    assert e.alpha_u_upper_np_per_m == pytest.approx(e.alpha_c_upper_np_per_m + e.alpha_d_np_per_m, rel=1e-12)
    assert e.alpha_d_np_per_m == pytest.approx(math.pi * e.f_k_hz * e.c_tand_f_per_m * e.z0_ohm, rel=1e-12)
    assert 0 < e.effective_loss_tangent < TAND
    text = " ".join(e.assumptions)
    for phrase in ("0.35", "Wheeler", "δ/2", "roughness", "UNVERIFIED", "G = 0"):
        assert phrase in text, phrase
    print(f"microstrip t_r 1 ns: Z0 {e.z0_ohm:.4g} ohm, R_dc {e.r_dc_ohm_per_m:.4g}, "
          f"R' {e.r_ac_ohm_per_m:.4g} +- {e.r_ac_error_ohm_per_m:.3g} ohm/m, "
          f"alpha_c {e.alpha_c_np_per_m:.4g}, alpha_d {e.alpha_d_np_per_m:.4g} Np/m")


@needs_rust
def test_copper_thinner_than_the_wheeler_limit_is_not_estimated():
    """delta comparable to the copper (T < 2 u* delta, the slab criterion): R' = R_dc, no conductor
    term above DC, and an assumption says so (spec D5; Wheeler assumes delta << T)."""
    rho = STACKUP.copper_resistivity_at(20.0)
    delta_mm = math.sqrt(rho / (math.pi * loss.knee_frequency_hz(T_R) * mu_0)) * 1e3
    t = 0.9 * loss.WHEELER_MIN_THICKNESS_PER_DELTA * delta_mm
    e = loss.loss_estimate(_microstrip(t=t), STACKUP, t_r_s=T_R, temp_c=20.0)
    assert not e.r_ac_estimated and e.r_ac_reliable is None
    assert e.r_ac_ohm_per_m == e.r_dc_ohm_per_m and e.r_ac_error_ohm_per_m == 0.0
    assert e.alpha_c_np_per_m == 0.0 == e.alpha_c_upper_np_per_m
    assert e.alpha_u_np_per_m == e.alpha_d_np_per_m > 0
    assert any("conductor loss above DC is not estimated" in a for a in e.assumptions)


@needs_rust
def test_zero_thickness_reference_is_not_receded():
    """A zero-thickness reference (a segment) cannot be receded: R' = R_dc, said in the assumptions."""
    plane = Conductor("reference:GND", "reference", (SegmentShape((-3.0, 0.0), (3.0, 0.0)),), "GND")
    section = dataclasses.replace(_microstrip(), conductors=(plane, _microstrip().conductors[1]))
    e = loss.loss_estimate(section, STACKUP, t_r_s=T_R, temp_c=20.0)
    assert not e.r_ac_estimated
    assert any("zero-thickness" in a and "not estimated" in a for a in e.assumptions)


@needs_rust
def test_unreliable_extraction_marks_the_skin_estimate_unreliable():
    """Two mesh levels give no measured order (no reliable extraction estimate): R' is marked not
    reliable and a warning says the upper end is used."""
    e = loss.loss_estimate(_microstrip(), STACKUP, t_r_s=T_R, temp_c=20.0, control=ErrorControl(levels=2))
    assert e.r_ac_estimated and e.r_ac_reliable is False
    assert any("not reliable" in w for w in e.warnings)


@needs_rust
def test_fast_edge_leaves_the_skin_difference_unresolved():
    """R' grows as sqrt(f_k), its propagated error as f_k: at t_r 100 ps on the microstrip the error
    reaches R' itself (measured 1.97 R'), so R' is marked not reliable, the warning says why, and the
    upper end still carries R' plus its error (conservative)."""
    e = loss.loss_estimate(_microstrip(), STACKUP, t_r_s=100e-12, temp_c=20.0)
    print(f"t_r 100 ps: R' {e.r_ac_ohm_per_m:.4g} +- {e.r_ac_error_ohm_per_m:.4g} ohm/m")
    assert e.r_ac_estimated and e.r_ac_reliable is False
    assert e.r_ac_error_ohm_per_m >= e.r_ac_ohm_per_m
    assert any("reaches R' itself" in w for w in e.warnings)
    assert e.alpha_c_upper_np_per_m == pytest.approx(
        max(0.0, e.r_ac_ohm_per_m + e.r_ac_error_ohm_per_m - e.r_dc_ohm_per_m) / (2 * e.z0_ohm), rel=1e-12)


@needs_rust
def test_estimate_with_a_neighbour_and_a_solder_mask():
    """A neighbour signal conductor (row 1) and a conformal mask: the line is row 0, Z0 = sqrt(L00/C00)
    and alpha_d from C_tand,00 (the mask is lossless, so tan_d,eff stays below the substrate's), the
    neighbour receded with the rest; the estimate runs and stays self-consistent."""
    base = _microstrip()
    neighbour = Conductor("neighbour:N", "signal", (PolygonShape.rectangle(0.45, 0.75, 0.2, 0.235),), "N")
    coat = ConformalCoat(surface_z_mm=0.2, side="top", thickness_mm=0.02, epsilon_r=3.5)
    section = CrossSection((*base.conductors, neighbour), base.dielectrics, base.box, coats=(coat,))
    e = loss.loss_estimate(section, STACKUP, t_r_s=T_R, temp_c=20.0)
    print(f"neighbour + mask: Z0 {e.z0_ohm:.4g} ohm, R' {e.r_ac_ohm_per_m:.4g} "
          f"+- {e.r_ac_error_ohm_per_m:.4g}, reliable {e.r_ac_reliable}, "
          f"tan_d,eff {e.effective_loss_tangent:.4g}")
    assert e.r_ac_estimated and e.r_ac_ohm_per_m > e.r_dc_ohm_per_m
    assert 0 < e.effective_loss_tangent < TAND
    assert e.alpha_d_np_per_m == pytest.approx(math.pi * e.f_k_hz * e.c_tand_f_per_m * e.z0_ohm, rel=1e-12)
    assert e.r_dc_ohm_per_m == pytest.approx(loss.r_dc_ohm_per_m(base, RHO), rel=1e-12)


@needs_rust
def test_estimate_refuses_bad_input(microstrip):
    with pytest.raises(ValueError, match="t_r_s"):
        loss.loss_estimate(_microstrip(), STACKUP, t_r_s=0.0, temp_c=20.0)
    with pytest.raises(ValueError, match="temp_c"):
        loss.loss_estimate(_microstrip(), STACKUP, t_r_s=T_R, temp_c=math.nan)
    with pytest.raises(ValueError, match="resistivity"):
        loss.loss_estimate(_microstrip(), STACKUP, t_r_s=T_R, temp_c=-400.0)


# ---- the channel and its warning -----------------------------------------------------------------------


@needs_rust
def test_warning_either_side_of_the_threshold(microstrip):
    """Gate: with threshold eps = waveform_error_pct_of_swing / 100 (Q10 ruling (a)), the length at which
    the upper end reaches it is L* = -ln(1 - eps) / alpha_u,upper (A_u = 1 - exp(-alpha l)); a channel
    of 0.9 L* gives no warning, one of 1.1 L* gives it, with the numbers."""
    pct = 1.0
    eps = pct / 100
    l_star_mm = -math.log(1 - eps) / microstrip.alpha_u_upper_np_per_m * 1e3
    quiet = loss.channel_loss([microstrip], [0.9 * l_star_mm], waveform_error_pct_of_swing=pct)
    loud = loss.channel_loss([microstrip], [1.1 * l_star_mm], waveform_error_pct_of_swing=pct)
    print(f"L* {l_star_mm:.4g} mm; quiet {quiet.lost_upper_pct:.4g} %, loud {loud.lost_upper_pct:.4g} %")
    assert not quiet.warn and not quiet.warnings
    assert loud.warn
    (w,) = [w for w in loud.warnings if "edge amplitude" in w]
    assert "is lost in the copper and dielectric and is not modelled: results optimistic" in w
    assert f"{loud.lost_upper_pct:.2g} %" in w and "MHz" in w
    assert quiet.threshold_pct == loud.threshold_pct == pct


@needs_rust
def test_the_upper_end_decides(microstrip):
    """Between the lengths where the central estimate and the upper end reach the threshold, the
    warning fires (conservative: R' plus its propagated error)."""
    pct = 1.0
    lo = -math.log(1 - pct / 100) / microstrip.alpha_u_upper_np_per_m
    hi = -math.log(1 - pct / 100) / microstrip.alpha_u_np_per_m
    assert lo < hi
    res = loss.channel_loss([microstrip], [math.sqrt(lo * hi) * 1e3], waveform_error_pct_of_swing=pct)
    assert res.lost_pct < pct < res.lost_upper_pct and res.warn


@needs_rust
def test_channel_sums_the_exponents(microstrip):
    """A_u = 1 - exp(-sum alpha_k l_k) over sections (1e-12), the conductor and dielectric shares too."""
    a_d = 2 * microstrip.alpha_d_np_per_m
    other = dataclasses.replace(microstrip, alpha_d_np_per_m=a_d,
                                alpha_u_np_per_m=microstrip.alpha_c_np_per_m + a_d,
                                alpha_u_upper_np_per_m=microstrip.alpha_c_upper_np_per_m + a_d)
    res = loss.channel_loss([microstrip, other], [30.0, 12.5], waveform_error_pct_of_swing=1.0)
    x = microstrip.alpha_u_np_per_m * 0.030 + other.alpha_u_np_per_m * 0.0125
    xu = microstrip.alpha_u_upper_np_per_m * 0.030 + other.alpha_u_upper_np_per_m * 0.0125
    assert res.lost_pct == pytest.approx(100 * (1 - math.exp(-x)), rel=1e-12)
    assert res.lost_upper_pct == pytest.approx(100 * (1 - math.exp(-xu)), rel=1e-12)
    xd = microstrip.alpha_d_np_per_m * 0.030 + other.alpha_d_np_per_m * 0.0125
    assert res.dielectric_lost_pct == pytest.approx(100 * (1 - math.exp(-xd)), rel=1e-12)
    assert res.length_mm == pytest.approx(42.5, rel=1e-15)


@needs_rust
def test_channel_refuses_bad_input(microstrip):
    with pytest.raises(TypeError):
        loss.channel_loss([microstrip], [10.0])                       # the threshold is required (Q10)
    with pytest.raises(ValueError, match="lengths_mm"):
        loss.channel_loss([microstrip], [10.0, 5.0], waveform_error_pct_of_swing=1.0)
    with pytest.raises(ValueError, match="lengths_mm"):
        loss.channel_loss([microstrip], [-1.0], waveform_error_pct_of_swing=1.0)
    with pytest.raises(ValueError, match="waveform_error_pct_of_swing"):
        loss.channel_loss([microstrip], [10.0], waveform_error_pct_of_swing=0.0)
    with pytest.raises(ValueError, match="no section"):
        loss.channel_loss([], [], waveform_error_pct_of_swing=1.0)
    other = dataclasses.replace(microstrip, t_r_s=2 * T_R, f_k_hz=microstrip.f_k_hz / 2)
    with pytest.raises(ValueError, match="rise time"):
        loss.channel_loss([microstrip, other], [1.0, 1.0], waveform_error_pct_of_swing=1.0)
