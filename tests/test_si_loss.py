"""Task 2.8 gates: the line's DC resistance and the D5 loss estimate, ``coppernicus.engine.si.loss``.

Gates (owner-approved numbers, plan Task 2.8 and its follow-up ruling):
- R_dc of a rectangle = rho / (w t) to 1e-9 relative (exact by construction: the area of the
  signal conductor's polygon);
- coax: the perturbational R' = R_s sum(rho_s^2 dl)/Q^2 against the exact R_s/(2 pi)(1/a + 1/b), within
  its own reported error (plus the 720-gons' 3e-6 offset); able to fail (the return's term dropped);
- microstrip at t_r 1 ns and 0.3 ns: reported error below 10 % of R', reliable;
- Wheeler's cross-check, where its error is below 10 % of R' (coax, 1 MHz), agrees with the primary
  within both errors plus the methods' exact second-order difference;
- homogeneous medium: alpha_d = pi f sqrt(eps_r) tan_d / c to 1e-9 relative (C_tand = tan_d C exactly
  on the same mesh);
- the warning appears and does not appear on two synthetic channels either side of the threshold
  (lengths derived in the test from the formula).
"""

from __future__ import annotations

import dataclasses
import math
import re

import numpy as np
import pytest
import shapely
from scipy.constants import c as C0_M_PER_S
from scipy.constants import mu_0

from coppernicus.engine import meshing
from coppernicus.engine.si import loss
from coppernicus.engine.si.extract import (
    CutExtraction,
    ExtractionCache,
    ExtractorSettings,
    cut_cross_section,
    extract_cut,
)
from coppernicus.engine.si.sections import Cut, CutCopper
from coppernicus.engine.si.stackup import SiStackup
from coppernicus.engine.si.xsection import (
    BOX_NAME,
    Conductor,
    ConformalCoat,
    CrossSection,
    DielectricBand,
    DomainBox,
    MeshSettings,
    PolygonShape,
    SegmentShape,
    resolved,
    solve,
    solve_vacuum_nested,
)
from coppernicus.engine.si.xsection_accuracy import ErrorControl, enlarged, extract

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


def test_r_dc_of_a_rectangle_is_rho_over_w_t(si_row):
    """Gate: R_dc = rho / (w t) to 1e-9 relative (exact by construction, GC9: the shoelace area of a
    rectangle is w·t up to rounding)."""
    w, t = 0.2, 0.035
    line = Conductor("signal", "signal", (PolygonShape.rectangle(-0.1, 0.1, 0.2, 0.2 + t),), "SIG")
    r = loss.r_dc_ohm_per_m(_section(_plane(), line), RHO)
    expected = RHO / (w * 1e-3 * t * 1e-3)
    print("R_dc rectangle (ohm/m):", r, "expected", expected)
    si_row("2.8-r-dc", abs(r - expected) / expected, 1e-9, case="w 0.2 mm, t 0.035 mm")
    assert r == pytest.approx(expected, rel=1e-9, abs=0.0)


def test_r_dc_of_an_etched_trapezoid_is_rho_over_its_area():
    """The builder passes the etched shape (Task 1.5's trapezoid): A = (W + W_top)/2 · T, to 1e-9
    (exact by construction)."""
    w, t, inset = 0.2, 0.035, 0.0245 / 2          # LordOfTheOhms' 0.7·T, half on each side
    shape = PolygonShape.trapezoid(-0.1, 0.1, 0.2, 0.2 + t, inset_left_mm=inset, inset_right_mm=inset)
    line = Conductor("signal", "signal", (shape,), "SIG")
    r = loss.r_dc_ohm_per_m(_section(_plane(), line), RHO)
    area_m2 = (w + (w - 2 * inset)) / 2 * t * 1e-6
    assert r == pytest.approx(RHO / area_m2, rel=1e-9, abs=0.0)


def test_r_dc_takes_the_line_the_first_signal_conductor():
    """The line is the first signal conductor (matrix row 0), as both cut builders name it; references
    and neighbour signal conductors (wider here) do not enter; several shapes of the line are unioned
    (two touching halves = one rectangle)."""
    t = 0.035
    halves = (PolygonShape.rectangle(-0.1, 0.0, 0.2, 0.2 + t), PolygonShape.rectangle(0.0, 0.1, 0.2, 0.2 + t))
    line = Conductor("signal", "signal", halves, "SIG")
    neighbour = Conductor("neighbour:N", "signal", (PolygonShape.rectangle(0.5, 1.5, 0.2, 0.2 + t),), "N")
    r = loss.r_dc_ohm_per_m(_section(_plane(), line, neighbour), RHO)
    assert r == pytest.approx(RHO / (0.2e-3 * t * 1e-3), rel=1e-9, abs=0.0)


def test_r_dc_subtracts_holes():
    """A polygon with a hole: its copper area is the exterior minus the hole (to 1e-9)."""
    outer = ((-0.2, 0.1), (0.2, 0.1), (0.2, 0.5), (-0.2, 0.5))
    hole = ((-0.1, 0.2), (0.1, 0.2), (0.1, 0.4), (-0.1, 0.4))
    line = Conductor("signal", "signal", (PolygonShape(outer, holes_mm=(hole,)),), "SIG")
    r = loss.r_dc_ohm_per_m(_section(_plane(), line), RHO)
    assert r == pytest.approx(RHO / ((0.16 - 0.04) * 1e-6), rel=1e-9, abs=0.0)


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
    """f_k = 0.35 / t_10_90 (spec D5, A2) with t_10_90 = 0.8 t_r, t_r the 0-100 % ramp (ruling E-M10 = V-M11:
    t_r_s is the 0-100 % ramp everywhere, loss.py converts explicitly; a linear ramp's 10-90 % time is 0.8
    of it), and delta = sqrt(rho / (pi f mu0)) (exact, 1e-12)."""
    assert loss.EDGE_10_90_PER_RAMP == 0.8
    assert loss.knee_frequency_hz(1e-9) == pytest.approx(0.35 / 0.8e-9, rel=1e-12, abs=0.0)
    d = loss.skin_depth_m(RHO, 1e9)
    assert d == pytest.approx(math.sqrt(RHO / (math.pi * 1e9 * mu_0)), rel=1e-12, abs=0.0)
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
    assert float(_slab_ratio(u_star)) == pytest.approx(u_star, rel=1e-10, abs=0.0)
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
    assert loss.SKIN_MIN_THICKNESS_PER_DELTA == pytest.approx(2 * u_star, rel=1e-15, abs=0.0)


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
                                                                                    rel=1e-12, abs=0.0)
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


def _perimeter(r: float, n: int = 720) -> float:
    return 2 * n * r * math.sin(math.pi / n)


@needs_rust
def test_vacuum_surface_charge_accessor():
    """The additive accessor the skin estimate reads (xsection.SurfaceCharge, CrossSectionResult.
    vacuum_surface): per mesh node on the copper or the box, the vacuum solve's charge (the q = K0·Φ0
    residual, F/m per excitation) and the surface length it stands for (half of each mesh-boundary edge
    to each end). Its sums per conductor are C0 and C0-to-reference (the same residual, 1e-9); the dual
    lengths add up to each meshed outline's perimeter (1e-6: the 1 nm snap rounding); the nodes lie on
    their outlines; a floating conductor's charges sum to zero (charge-neutral) but not node by node;
    zero-thickness copper (a segment, two faces not separated) has dual length 0."""
    r = solve(_coax())
    s = r.vacuum_surface
    assert s.conductor_names == ("signal", "shield", BOX_NAME) and s.excitation_conductor == (0,)
    q = s.charge_f_per_m[:, 0]
    by = np.bincount(s.owner, weights=q, minlength=3)
    c0 = r.c0_f_per_m[0, 0]
    assert by[0] == pytest.approx(c0, rel=1e-9, abs=0.0)
    assert -by[1] == pytest.approx(r.c0_to_reference_f_per_m[0, 0], rel=1e-9, abs=0.0)
    assert abs(by[2] + r.c0_to_reference_f_per_m[0, 1]) <= 1e-9 * c0
    dual = np.bincount(s.owner, weights=s.dual_length_mm, minlength=3)
    np.testing.assert_allclose(dual, [_perimeter(A_MM), _perimeter(B_MM) + _perimeter(1.2), 12.0], rtol=1e-6)
    radius = np.hypot(s.xz_mm[:, 0], s.xz_mm[:, 1])
    inner = s.owner == 0
    assert np.all(np.abs(radius[inner] - A_MM) <= 3e-6)
    assert s.charge_f_per_m.flags.writeable is False

    float_ = Conductor("floating:F", "floating", (PolygonShape.rectangle(0.5, 0.8, 0.5, 0.535),))
    seg = Conductor("reference:G2", "reference", (SegmentShape((-2.0, 1.5), (2.0, 1.5)),), "GND")
    base = _microstrip()
    r2 = solve(CrossSection((*base.conductors, float_, seg), base.dielectrics, base.box))
    s2 = r2.vacuum_surface
    k_float = s2.conductor_names.index("floating:F")
    on_float = s2.owner == k_float
    qf = s2.charge_f_per_m[on_float, 0]
    assert abs(qf.sum()) <= 1e-9 * r2.c0_f_per_m[0, 0] < np.max(np.abs(qf))
    on_seg = s2.owner == s2.conductor_names.index("reference:G2")
    assert np.any(on_seg) and np.all(s2.dual_length_mm[on_seg] == 0.0)
    assert np.all(s2.dual_length_mm[~on_seg] > 0.0)


@pytest.fixture(scope="module", params=[1e9, 1e8], ids=["1GHz", "100MHz"])
def coax(request):
    f_k = request.param
    return f_k, loss.loss_estimate(_coax(), STACKUP, t_r_s=_ramp_for(f_k), temp_c=20.0)


def _ramp_for(f_k: float) -> float:
    """The 0-100 % ramp whose knee is f_k: t_r = 0.35 / (0.8 f_k) (the gates below aim at f_k)."""
    return loss.KNEE_FACTOR / (loss.EDGE_10_90_PER_RAMP * f_k)


def _closed(f_k: float):
    """R_s = rho/delta, delta, and the coax's exact R' = R_s/(2 pi) (1/a + 1/b) (uniform surface currents
    I/(2 pi a) on the core and I/(2 pi b) on the shield: the power-loss integral in closed form)."""
    rho = STACKUP.copper_resistivity_at(20.0)
    delta = math.sqrt(rho / (math.pi * f_k * mu_0))
    rs = rho / delta
    a, b = A_MM * 1e-3, B_MM * 1e-3
    return rs, delta, rs / (2 * math.pi) * (1 / a + 1 / b)


@needs_rust
def test_coax_skin_resistance_against_the_exact_value(coax, si_row):
    """Gate (follow-up ruling 4): the perturbational R' = R_s sum(rho_s^2 dl)/Q^2 of the vacuum solve
    against the coax's exact R_s/(2 pi)(1/a + 1/b), within the estimate's own reported error plus the
    polygons' offset: the 720-gons' uniform-density value R_s (1/P_a + 1/P_b), P = 2 n r sin(pi/n), lies
    pi^2/(6 n^2) = 3.2e-6 above the circles' (their 179.5 degree vertices carry a field singularity of
    order r^-0.003, negligible). The gate can fail: the line's own term (the return dropped) misses by
    a/(a + b) = 1/6, far outside the tolerance (asserted; the code mutation is in the Task 2.8 report)."""
    f_k, est = coax
    rs, delta, exact = _closed(f_k)
    polygon = rs * (1 / (_perimeter(A_MM) * 1e-3) + 1 / (_perimeter(B_MM) * 1e-3))
    tol = est.r_ac_error_ohm_per_m + abs(polygon - exact)
    err = abs(est.r_ac_ohm_per_m - exact)
    print(f"coax {f_k:.3g} Hz: R' {est.r_ac_ohm_per_m:.9g} ohm/m, exact {exact:.9g}, error {err / exact:.3e} "
          f"relative; tolerance {tol / exact:.3e} (reported {est.r_ac_error_ohm_per_m / exact:.3e}, polygon "
          f"{abs(polygon - exact) / exact:.2e}); order observed {est.skin.observed_order}, used "
          f"{est.skin.order:.3g}; levels {est.skin.levels_per_m}")
    assert est.r_ac_estimated and est.r_ac_reliable
    assert est.skin_depth_m == pytest.approx(delta, rel=1e-12, abs=0.0)
    assert est.surface_resistance_ohm == pytest.approx(rs, rel=1e-12, abs=0.0)
    si_row("2.8-coax-r", err, tol, case=f"f_k {f_k:.3g} Hz")
    assert err <= tol
    assert abs(est.r_ac_line_ohm_per_m - exact) > tol
    assert est.r_ac_line_ohm_per_m + est.r_ac_return_ohm_per_m == pytest.approx(est.r_ac_ohm_per_m,
                                                                                rel=1e-12, abs=0.0)
    shares = {p.name: p.current_share for p in est.current_split}
    assert shares["signal"] == pytest.approx(1.0, rel=1e-9, abs=0.0)
    assert shares["shield"] == pytest.approx(1.0, rel=1e-9, abs=0.0)
    assert abs(shares[BOX_NAME]) <= 1e-9


@needs_rust
def test_homogeneous_dielectric_attenuation_is_the_tem_formula(coax, si_row):
    """Gate: alpha_d = omega C_tand Z0 / 2 equals pi f sqrt(eps_r) tan_d / c to 1e-9 relative in a
    homogeneous medium: C_tand = tan_d C and C = eps_r C0 hold on every mesh level (one material), so
    the extrapolated values keep them, and omega tan_d C sqrt(L/C)/2 = omega tan_d sqrt(mu0 eps0
    eps_r)/2 (GC9, exact by construction)."""
    f_k, est = coax
    expected = math.pi * f_k * math.sqrt(ER) * TAND / C0_M_PER_S
    print(f"alpha_d {est.alpha_d_np_per_m:.12g} Np/m, TEM formula {expected:.12g}")
    si_row("2.8-alpha-d", abs(est.alpha_d_np_per_m - expected) / expected, 1e-9, case="coax")
    assert est.alpha_d_np_per_m == pytest.approx(expected, rel=1e-9, abs=0.0)
    assert est.f_k_hz == pytest.approx(f_k, rel=1e-12, abs=0.0)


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


def test_corner_order_of_the_copper():
    """The lowest asymptotic order of sum(q^2/l) (module docstring): at a convex copper corner of angle
    theta the field fills the angle 2 pi - theta, rho_s ~ r^(pi/(2 pi - theta) - 1), and the cell at the
    corner errs by ~ h^(theta/(2 pi - theta)): 1/3 for a rectangle (1e-12), the etched trapezoid's acute
    base corners lower, a regular n-gon's vertices (theta = pi - 2 pi/n) near 1; copper corners on the box
    wall are no corner of the field (excluded: the plane's four corners lie on the side walls)."""
    assert loss.corner_order(_microstrip()) == pytest.approx(1 / 3, rel=1e-12, abs=0.0)
    inset, t = 0.0245 / 2, 0.035
    shape = PolygonShape.trapezoid(-0.15, 0.15, 0.2, 0.2 + t, inset_left_mm=inset, inset_right_mm=inset)
    etched = dataclasses.replace(_microstrip(), conductors=(
        _microstrip().conductors[0], Conductor("signal", "signal", (shape,), "SIG")))
    theta = math.atan2(t, inset)
    assert loss.corner_order(etched) == pytest.approx(theta / (2 * math.pi - theta), rel=1e-12, abs=0.0)
    n_theta = math.pi - 2 * math.pi / 720
    expected = n_theta / (2 * math.pi - n_theta)
    assert loss.corner_order(_coax()) == pytest.approx(expected, rel=1e-9, abs=0.0)
    wire = Conductor("signal", "signal", (PolygonShape(tuple((x, z + 0.5) for x, z in _ngon(0.1))),), "SIG")
    over_plane = dataclasses.replace(_microstrip(), conductors=(_microstrip().conductors[0], wire))
    assert loss.corner_order(over_plane) == pytest.approx(expected, rel=1e-9, abs=0.0)


@needs_rust
def test_microstrip_estimate_is_consistent(microstrip):
    """The parts add up: alpha_c = max(0, R' - R_dc)/(2 Z0), alpha_d = omega C_tand Z0/2; the upper ends
    take every estimate at its error's end (follow-up ruling 3): R' + its error, Z0 low by the
    extraction's estimate e, alpha_d high by 2e (the delay and tan_d,eff each within e); R_dc is
    r_dc_ohm_per_m's; the assumptions name the model."""
    e = microstrip
    assert e.r_ac_estimated and e.r_ac_reliable
    assert e.r_dc_ohm_per_m == pytest.approx(loss.r_dc_ohm_per_m(_microstrip(), RHO), rel=1e-12, abs=0.0)
    assert e.r_ac_ohm_per_m > e.r_dc_ohm_per_m > 0
    assert 0 < e.r_ac_error_ohm_per_m < e.r_ac_ohm_per_m
    assert e.r_ac_ohm_per_m == pytest.approx(e.surface_resistance_ohm * e.skin.factor_per_m, rel=1e-12,
                                             abs=0.0)
    k = 1 - e.extraction_error_pct / 100
    assert e.alpha_c_np_per_m == pytest.approx((e.r_ac_ohm_per_m - e.r_dc_ohm_per_m) / (2 * e.z0_ohm),
                                               rel=1e-12, abs=0.0)
    assert e.alpha_c_upper_np_per_m == pytest.approx(
        (e.r_ac_ohm_per_m + e.r_ac_error_ohm_per_m - e.r_dc_ohm_per_m) / (2 * e.z0_ohm * k), rel=1e-12,
        abs=0.0)
    assert e.alpha_d_np_per_m == pytest.approx(math.pi * e.f_k_hz * e.c_tand_f_per_m * e.z0_ohm, rel=1e-12,
                                               abs=0.0)
    assert e.alpha_d_upper_np_per_m == pytest.approx(
        e.alpha_d_np_per_m * (1 + 2 * e.extraction_error_pct / 100), rel=1e-12, abs=0.0)
    assert e.alpha_u_np_per_m == pytest.approx(e.alpha_c_np_per_m + e.alpha_d_np_per_m, rel=1e-12, abs=0.0)
    assert e.alpha_u_upper_np_per_m == pytest.approx(e.alpha_c_upper_np_per_m + e.alpha_d_upper_np_per_m,
                                                     rel=1e-12, abs=0.0)
    assert 0 < e.effective_loss_tangent < TAND
    assert e.wheeler_r_ohm_per_m is None and e.wheeler_error_ohm_per_m is None
    text = " ".join(e.assumptions)
    for phrase in ("0.35", "perturbation", "Pozar", "UNVERIFIED", "return current", "2.284", "roughness",
                   "G = 0", "Wheeler's cross-check not run", "curvature"):
        assert phrase in text, phrase
    print(f"microstrip t_r 1 ns: Z0 {e.z0_ohm:.4g} ohm, R_dc {e.r_dc_ohm_per_m:.4g}, "
          f"R' {e.r_ac_ohm_per_m:.4g} +- {e.r_ac_error_ohm_per_m:.3g} ohm/m, "
          f"alpha_c {e.alpha_c_np_per_m:.4g}, alpha_d {e.alpha_d_np_per_m:.4g} Np/m")


@needs_rust
def test_microstrip_skin_error_at_1_ns_and_0p3_ns(microstrip, si_row):
    """Gate (follow-up ruling 4): on the microstrip at t_r 1 ns and 0.3 ns the reported error of R' is
    below 10 % of R' (the bound fixed before running: the ruling's cross-check bound, for the same
    reason, CROSS_CHECK_MAX_ERROR_SHARE) and reliable; Wheeler's difference carried 62 % at 1 ns. The
    factor sum(rho_s^2 dl)/Q^2 is geometric, so R' scales as sqrt(f_k) exactly (R_s does) and the relative
    error is the same at both edges (1e-12)."""
    slow = microstrip
    fast = loss.loss_estimate(_microstrip(), STACKUP, t_r_s=0.3e-9, temp_c=20.0)
    for e in (slow, fast):
        print(f"t_r {e.t_r_s * 1e9:.3g} ns: R' {e.r_ac_ohm_per_m:.5g} +- {e.r_ac_error_ohm_per_m:.3g} ohm/m "
              f"({100 * e.r_ac_error_ohm_per_m / e.r_ac_ohm_per_m:.3g} %: discretisation "
              f"{e.skin.discretisation_error_pct:.3g} %, truncation {e.skin.truncation_error_pct:.3g} %), "
              f"order observed {e.skin.observed_order:.3g} (corner order {e.skin.corner_order:.3g}), "
              f"levels {e.skin.levels_per_m}")
        assert e.r_ac_estimated and e.r_ac_reliable
        si_row("2.8-microstrip-error", e.r_ac_error_ohm_per_m, 0.10 * e.r_ac_ohm_per_m,
               case=f"t_r {e.t_r_s * 1e9:.3g} ns")
        assert e.r_ac_error_ohm_per_m < 0.10 * e.r_ac_ohm_per_m
    assert fast.r_ac_ohm_per_m / slow.r_ac_ohm_per_m == pytest.approx(math.sqrt(1 / 0.3), rel=1e-12, abs=0.0)
    assert fast.r_ac_error_ohm_per_m / fast.r_ac_ohm_per_m == pytest.approx(
        slow.r_ac_error_ohm_per_m / slow.r_ac_ohm_per_m, rel=1e-12, abs=0.0)


@needs_rust
def test_current_split_of_the_microstrip(microstrip):
    """Follow-up ruling 1: the return current splits across the reference copper as the vacuum solve's
    return charge does, for a unit charge on the line and zero net charge on the other signal
    conductors (the excitation behind L00 = mu0 eps0 (C0^-1)00): the line carries share 1, the plane
    and the box the rest (1e-9); each conductor's term of R'; the terms add up to R' (1e-12); the box
    (an artificial wall, counted with the copper's R_s) takes a small share."""
    e = microstrip
    parts = {p.name: p for p in e.current_split}
    assert list(parts) == ["signal", "reference:GND", BOX_NAME]
    assert parts["signal"].current_share == pytest.approx(1.0, rel=1e-9, abs=0.0)
    returned = parts["reference:GND"].current_share + parts[BOX_NAME].current_share
    assert returned == pytest.approx(1.0, rel=1e-9, abs=0.0)
    assert 0 < parts[BOX_NAME].current_share < 0.5
    assert sum(p.r_ohm_per_m for p in parts.values()) == pytest.approx(e.r_ac_ohm_per_m, rel=1e-12, abs=0.0)
    assert parts["signal"].r_ohm_per_m == pytest.approx(e.r_ac_line_ohm_per_m, rel=1e-12, abs=0.0)
    print("current split:", [(p.name, round(p.current_share, 4), round(p.r_ohm_per_m, 4))
                             for p in e.current_split])


@needs_rust
def test_wheeler_cross_check_agrees_where_it_is_reliable(si_row):
    """Gate (follow-up ruling 4): at f_k 1 MHz (delta 66 um, inside the thickness criterion on the coax's
    0.4 mm core and 0.2 mm shield) Wheeler's error falls below 10 % of R', so it is reported (asserted:
    the gate is not vacuous). It agrees with the primary within both errors plus the two methods' exact
    difference on this geometry: receding the circles by delta/2 gives Wheeler's R_W = (omega mu0/(2 pi))
    [ln((b + delta/2)/(a - delta/2)) - ln(b/a)] exactly, the perturbation method its first-order term
    R_s/(2 pi)(1/a + 1/b) (omega mu0 delta/2 = R_s); their difference, (delta/4)(1/a - 1/b) relative to
    first order, is neither method's error. The primary without its return term would fail it."""
    f_k = 1e6
    e = loss.loss_estimate(_coax(), STACKUP, t_r_s=_ramp_for(f_k), temp_c=20.0, cross_check=True)
    rs, delta, exact_p = _closed(f_k)
    a, b = A_MM * 1e-3, B_MM * 1e-3
    exact_w = 2 * math.pi * f_k * mu_0 / (2 * math.pi) * (math.log((b + delta / 2) / (a - delta / 2))
                                                          - math.log(b / a))
    assert e.wheeler_r_ohm_per_m is not None
    assert e.wheeler_error_ohm_per_m < 0.10 * e.r_ac_ohm_per_m
    tol = e.wheeler_error_ohm_per_m + e.r_ac_error_ohm_per_m + abs(exact_w - exact_p)
    diff = abs(e.wheeler_r_ohm_per_m - e.r_ac_ohm_per_m)
    print(f"1 MHz: R' {e.r_ac_ohm_per_m:.6g} +- {e.r_ac_error_ohm_per_m:.3g}, Wheeler "
          f"{e.wheeler_r_ohm_per_m:.6g} +- {e.wheeler_error_ohm_per_m:.3g} ohm/m; difference {diff:.4g}, "
          f"tolerance {tol:.4g} (exact difference {abs(exact_w - exact_p):.4g})")
    si_row("2.8-wheeler", diff, tol, case="coax, f_k 1 MHz")
    assert diff <= tol
    assert abs(e.wheeler_r_ohm_per_m - e.r_ac_line_ohm_per_m) > tol
    assert any("Wheeler's cross-check reported" in a for a in e.assumptions)
    # delta/a = 0.33 here: the second-order difference exceeds both errors, and the estimate says so
    assert diff > e.wheeler_error_ohm_per_m + e.r_ac_error_ohm_per_m
    assert any("differs from R'" in w and "second order" in w for w in e.warnings)


@needs_rust
def test_wheeler_cross_check_is_not_reported_when_its_error_is_large(microstrip):
    """At t_r 1 ns on the microstrip Wheeler's difference of the two extrapolated L00 carries an error
    above 10 % of R' (the extractions' estimates times omega L, against a small difference): not
    reported (None), an assumption gives its error; the cross-check leaves the primary as it is."""
    e = loss.loss_estimate(_microstrip(), STACKUP, t_r_s=T_R, temp_c=20.0, cross_check=True)
    assert e.wheeler_r_ohm_per_m is None and e.wheeler_error_ohm_per_m is None
    (note,) = [a for a in e.assumptions if "Wheeler's cross-check not reported" in a]
    print(note)
    assert "% of R'" in note
    assert e.r_ac_ohm_per_m == microstrip.r_ac_ohm_per_m
    assert e.r_ac_error_ohm_per_m == microstrip.r_ac_error_ohm_per_m


@needs_rust
def test_copper_thinner_than_the_skin_limit_is_not_estimated():
    """delta comparable to the copper (T < 2 u* delta, the slab criterion): R' = R_dc, no conductor
    term above DC, and an assumption says so (spec D5; the skin estimate assumes delta << T)."""
    rho = STACKUP.copper_resistivity_at(20.0)
    delta_mm = math.sqrt(rho / (math.pi * loss.knee_frequency_hz(T_R) * mu_0)) * 1e3
    t = 0.9 * loss.SKIN_MIN_THICKNESS_PER_DELTA * delta_mm
    e = loss.loss_estimate(_microstrip(t=t), STACKUP, t_r_s=T_R, temp_c=20.0)
    assert not e.r_ac_estimated and e.r_ac_reliable is None
    assert e.r_ac_ohm_per_m == e.r_dc_ohm_per_m and e.r_ac_error_ohm_per_m == 0.0
    assert e.skin is None and e.current_split == () and e.r_ac_line_ohm_per_m is None
    assert e.alpha_c_np_per_m == 0.0 == e.alpha_c_upper_np_per_m
    assert e.alpha_u_np_per_m == e.alpha_d_np_per_m > 0
    assert any("conductor loss above DC is not estimated" in a for a in e.assumptions)
    # V-M10 with the queued 2.8 item: never quiet. Even a 1 mm channel (A_u far below 1 %) warns, with the
    # reason (the copper thinner than 2.284 delta), and the estimate says why too.
    assert "thinner than" in e.r_ac_reason and any("not estimated" in w for w in e.warnings)
    ch = loss.channel_loss([e], [1.0], waveform_error_pct_of_swing=1.0)
    assert ch.lost_upper_pct < 1.0 and ch.warn and ch.not_estimated == (0,)
    assert any("not estimated on section(s) [0]" in w and "thinner than" in w for w in ch.warnings)


@needs_rust
def test_zero_thickness_reference_is_not_estimated():
    """A zero-thickness reference (a segment): its two faces are not separated, the knife edge's rho_s^2
    is not integrable: R' = R_dc, said in the assumptions."""
    plane = Conductor("reference:GND", "reference", (SegmentShape((-3.0, 0.0), (3.0, 0.0)),), "GND")
    section = dataclasses.replace(_microstrip(), conductors=(plane, _microstrip().conductors[1]))
    e = loss.loss_estimate(section, STACKUP, t_r_s=T_R, temp_c=20.0)
    assert not e.r_ac_estimated
    assert any("zero-thickness" in a and "not estimated" in a for a in e.assumptions)


@needs_rust
def test_unreliable_levels_mark_the_skin_estimate_unreliable():
    """Two mesh levels give no measured order: R' is marked not reliable (the declared corner order is
    used) and a warning says the upper end is used."""
    e = loss.loss_estimate(_microstrip(), STACKUP, t_r_s=T_R, temp_c=20.0, control=ErrorControl(levels=2))
    assert e.r_ac_estimated and e.r_ac_reliable is False
    assert e.skin.order_source == "declared" and e.skin.order == pytest.approx(1 / 3, rel=1e-12, abs=0.0)
    assert any("not reliable" in w for w in e.warnings)
    # the queued 2.8 item: an unreliable estimate makes the channel's warning conservative (it warns, with
    # the reason), however small A_u's upper end is
    assert "two mesh levels" in e.r_ac_reason
    ch = loss.channel_loss([e], [1.0], waveform_error_pct_of_swing=1.0)
    assert ch.lost_upper_pct < 1.0 and ch.warn and ch.unreliable == (0,)
    assert any("not reliable on section(s) [0]" in w and "two mesh levels" in w for w in ch.warnings)


def _example_line_cut(mirrored: bool) -> CrossSection:
    """The SI example's line cut (examples/si, channels LINE and CLK, as the extractor builds it at the
    lossrobust fix): a 0.35 x 0.035 mm line on F.Cu over the GND plane on In1.Cu, three bands of eps_r 4.5,
    both masks, the box +-6 mm; the plane ends 1 mm inside the window on one side, so the cut seen from
    either end of the path gives two mirror images (``mirrored``), the same physics on two meshes."""
    lo, hi = (-6.0, 5.0) if mirrored else (-5.0, 6.0)
    line = Conductor("signal", "signal", (PolygonShape.rectangle(-0.175, 0.175, 0.705, 0.74),), "SIG")
    plane = Conductor("reference:GND", "reference", (PolygonShape.rectangle(lo, hi, 0.47, 0.505),), "GND")
    bands = (DielectricBand(0.035, 0.2525, 4.5, 0.02, "dielectric 3"),
             DielectricBand(0.2525, 0.4875, 4.5, 0.02, "dielectric 2"),
             DielectricBand(0.4875, 0.705, 4.5, 0.02, "dielectric 1"))
    coats = (ConformalCoat(0.705, "top", 0.01, 4.3, 0.0, "F.Mask"),
             ConformalCoat(0.035, "bottom", 0.01, 4.3, 0.0, "B.Mask"))
    return CrossSection((line, plane), bands, DomainBox(-6.0, 6.0, -5.965, 6.74), coats)


def _masked(warnings) -> tuple:
    """The warnings with every number replaced: what each says, not the values it quotes."""
    return tuple(sorted(re.sub(r"\d+(\.\d+)?(e[-+]?\d+)?", "#", w) for w in warnings))


@needs_rust
def test_the_skin_verdict_does_not_follow_the_mesh_noise():
    """lossrobust gate: S = sum(q^2/l)/Q^2 carries a re-meshing noise of the size of its level changes (a
    few 0.1 %, measured on this cut), so its observed order is noise (0.03 with the size field 0.3 % finer,
    0.74 at the default, above 4 on the mirror image). The verdict must not follow it: on the
    example's line cut, both mirror images, the whole size field scaled by 1 -0.3 %, 1 and 1 +0.3 %
    (MeshSettings.refined, the extractor's knob), the reliable flag, the reasons and the warnings (their
    numbers masked) are the same on all six meshes; set equality, exact. The intervals S (1 +- error) of
    the six overlap (a stable rule must stay honest: each mesh's estimate covers what the others find).
    Before the fix the reasons differed (the order "below the floor" on one mesh, "clipped" on the other
    image, none on a third)."""
    runs = []
    for mirrored in (False, True):
        section = _example_line_cut(mirrored)
        base = resolved(section, MeshSettings())
        for pct in (-0.3, 0.0, 0.3):
            ex = extract(section, base.refined(1.0 / (1.0 + pct / 100.0)), None)
            runs.append((mirrored, pct, loss.skin_factor(section, ex)))
    for mirrored, pct, s in runs:
        print(f"mirrored {mirrored}, h {pct:+.1f} %: S {s.factor_per_m:.5g} 1/m +- {s.error_pct:.3g} %, "
              f"levels {s.levels_per_m}, observed order {s.observed_order}, reliable {s.reliable}, "
              f"warnings {list(s.warnings)}")
    assert len({s.reliable for *_, s in runs}) == 1
    assert len({_masked(s.warnings) for *_, s in runs}) == 1
    assert len({s.reasons for *_, s in runs}) == 1
    low = max(s.factor_per_m * (1.0 - s.error_pct / 100.0) for *_, s in runs)
    high = min(s.factor_per_m * (1.0 + s.error_pct / 100.0) for *_, s in runs)
    assert low <= high


def _neighbour_and_mask(mirrored: bool) -> CrossSection:
    """The microstrip with a neighbour on one side (``mirrored``: on the other) and a solder mask."""
    base = _microstrip()
    x0, x1 = (-0.75, -0.45) if mirrored else (0.45, 0.75)
    neighbour = Conductor("neighbour:N", "signal", (PolygonShape.rectangle(x0, x1, 0.2, 0.235),), "N")
    coat = ConformalCoat(surface_z_mm=0.2, side="top", thickness_mm=0.02, epsilon_r=3.5)
    return CrossSection((*base.conductors, neighbour), base.dielectrics, base.box, coats=(coat,))


def _box_changes(s) -> tuple:
    """d1, d2 (%) of a skin factor's box check, as the rule forms them."""
    return (100.0 * abs(s.box_per_m - s.box_base_per_m) / s.box_base_per_m,
            100.0 * abs(s.box_2_per_m - s.box_per_m) / s.box_per_m)


@needs_rust
@pytest.mark.parametrize("make", [_example_line_cut, _neighbour_and_mask], ids=["example", "neighbour"])
def test_the_box_check_does_not_follow_the_mesh(make):
    """0.6.2: S's box changes are taken on one mesh (solve_vacuum_nested), so re-meshing the cut (its mirror
    image, the size field scaled by 1 -+0.3 %) does not decide whether they decay. The six meshes of each cut
    give one verdict, and d1 and d2 move by less than 0.01 % of S: 1/20 of the 0.2 % that separately meshed
    boxes moved them by, which flipped the neighbour's verdict between its two images and made both images of
    the example's cut not reliable (ratio 2.5 and 54)."""
    runs = []
    for mirrored in (False, True):
        section = make(mirrored)
        base = resolved(section, MeshSettings())
        for pct in (-0.3, 0.0, 0.3):
            runs.append(loss.skin_factor(section, extract(section, base.refined(1.0 / (1.0 + pct / 100.0)))))
    changes = np.array([_box_changes(s) for s in runs])
    print(changes)
    assert np.all(np.ptp(changes, axis=0) < 0.01)
    assert {s.reasons for s in runs} == {()}


@needs_rust
def test_the_box_check_still_refuses_a_weak_reference():
    """The rule itself is the 0.6.0 one: over a reference strip as narrow as the line the field reaches the
    box and its changes do not halve per doubling, so the estimate stays not reliable on either image."""
    strip = Conductor("reference:GND", "reference", (PolygonShape.rectangle(-0.1, 0.2, -1.035, -1.0),), "GND")
    line = Conductor("signal", "signal", (PolygonShape.rectangle(-0.15, 0.15, 0.2, 0.235),), "SIG")
    for sign in (1, -1):
        ring = tuple((sign * x, z) for x, z in strip.shapes[0].exterior_mm)
        ref = dataclasses.replace(strip, shapes=(PolygonShape(ring[::sign]),))
        section = CrossSection((ref, line), (), DomainBox(-3.0, 3.0, -3.0, 3.0))
        s = loss.skin_factor(section, extract(section))
        print(_box_changes(s), s.reasons)
        assert loss.SKIN_WEAK_TRUNCATION in s.reasons and not s.reliable


@needs_rust
def test_the_box_check_s_truncation_covers_a_much_larger_box():
    """The truncation error the check states is not below what the box really cuts off: on one mesh, S in the
    section's box against S in a box 16 x larger."""
    for section in (_microstrip(), _neighbour_and_mask(False), _example_line_cut(False)):
        big = enlarged(enlarged(enlarged(enlarged(section))))
        near, far = (float(np.sum(loss._level_factors(v)[0]))
                     for v in solve_vacuum_nested(big, (section.box,), resolved(section).refined(0.5)))
        true_pct = 100.0 * abs(far - near) / near
        s = loss.skin_factor(section, extract(section))
        print(f"box x16: {true_pct:.4f} %, stated {s.truncation_error_pct:.4f} %")
        assert s.truncation_error_pct >= 0.98 * true_pct      # 2 %: the two meshes differ far from the copper


@needs_rust
def test_nested_vacuum_solves_are_the_boxes_own_solves():
    """solve_vacuum_nested: every box's solve is the vacuum solve of the section in that box (against solve()
    without dielectrics, on its own mesh: 0.1 % of C0, the two meshes' difference), and the copper of the line
    has the same nodes in all of them; an inner box that does not hold the line is refused."""
    section = _neighbour_and_mask(False)
    big = enlarged(section)
    settings = resolved(section)
    inner, outer = solve_vacuum_nested(big, (section.box,), settings)
    for got, sec in ((inner, section), (outer, big)):
        own = solve(dataclasses.replace(sec, dielectrics=(), coats=()), settings)
        assert got.names == own.names and got.box == sec.box
        assert np.max(np.abs(got.c0_f_per_m - own.c0_f_per_m)) <= 1e-3 * np.max(own.c0_f_per_m)
        assert got.vacuum_surface.conductor_names == own.vacuum_surface.conductor_names
    a, b = inner.vacuum_surface, outer.vacuum_surface
    line = a.conductor_names.index("signal")
    assert np.array_equal(np.sort(a.xz_mm[a.owner == line], axis=0),
                          np.sort(b.xz_mm[b.owner == line], axis=0))
    with pytest.raises(ValueError, match="inner box"):
        solve_vacuum_nested(big, (DomainBox(0.0, 1.0, -0.2, 1.0),), settings)


@needs_rust
def test_one_excitation_gives_the_factor_of_all_signals(monkeypatch):
    """The other signals carry no net charge in S, as floating copper does: the solves excite the line alone
    (their memory does not grow with the number of neighbours) and S is the one of a solve per signal."""
    section = _neighbour_and_mask(False)
    asked, original = [], loss.solve_vacuum_nested

    def heard(sec, *args, **kwargs):
        asked.append([c.role for c in sec.conductors].count("signal"))
        return original(sec, *args, **kwargs)
    monkeypatch.setattr(loss, "solve_vacuum_nested", heard)
    alone = loss.skin_factor_of_section(section)
    assert asked and set(asked) == {1}
    asked.clear()
    monkeypatch.setattr(loss, "_line_excited", lambda s: s)
    each = loss.skin_factor_of_section(section)
    assert set(asked) == {2}
    assert alone.levels_per_m == pytest.approx(each.levels_per_m, rel=1e-9)
    for k in ("factor_per_m", "box_base_per_m", "box_per_m", "box_2_per_m", "error_pct"):
        assert getattr(alone, k) == pytest.approx(getattr(each, k), rel=1e-6)
    assert [p.name for p in alone.parts] == [p.name for p in each.parts]


@needs_rust
def test_a_box_check_that_cannot_be_solved_is_not_reliable(monkeypatch):
    """The box check failing never passes for a decay: the estimate is not reliable and says why, with the
    extraction's own box changes as numbers."""
    section = _microstrip()
    ex = extract(section)

    def fail(*args, **kwargs):
        raise RuntimeError("an invented mesh failure")
    monkeypatch.setattr(loss, "solve_vacuum_nested", fail)
    s = loss.skin_factor(section, ex)
    assert s.reasons == (loss.SKIN_BOX_UNSOLVED,) and not s.reliable
    assert any("an invented mesh failure" in w for w in s.warnings)
    assert s.box_base_per_m == s.levels_per_m[-2] and s.truncation_error_pct > 0


@needs_rust
def test_the_vacuum_field_alone_gives_the_skin_factor():
    """skin_factor_of_section (the target's cells): S from vacuum solves alone, without the dielectrics and
    the mask, is the extraction's S within both errors, reliable where it is."""
    for section in (_microstrip(), _neighbour_and_mask(True), _example_line_cut(True)):
        ref = loss.skin_factor(section, extract(section))
        got = loss.skin_factor_of_section(section)
        print(f"S {got.factor_per_m:.5g} +- {got.error_pct:.3g} %, extraction's {ref.factor_per_m:.5g} "
              f"+- {ref.error_pct:.3g} %")
        assert got.reliable and ref.reliable and got.corner_order == ref.corner_order
        assert abs(got.factor_per_m - ref.factor_per_m) <= (got.error_pct * got.factor_per_m
                                                            + ref.error_pct * ref.factor_per_m) / 100.0


def test_the_skin_rule_reads_no_observed_order():
    """lossrobust: S's value, error and verdict do not depend on the observed order (module docstring).
    Two level triples share the finest pair and |S_4h - S_2h|, one monotone and convergent (observed order
    log2 2.5), one not (no order): the same S = S_h + (S_h - S_2h)/(2^p_c - 1), correction, level floor,
    order spread and reasons, exactly (1e-12: the same arithmetic), only observed_order differs. The
    spread |S(2) - S(p_c)| / S decides at ORDER_SPREAD_MAX_SHARE (10 %) on either side; two levels and
    identical levels are not reliable. Values as the closed forms (1e-12, the same expressions)."""
    p_c = 1.0 / 3.0
    k_c, k_2 = 1.0 / (2.0 ** p_c - 1.0), 1.0 / 3.0
    monotone = loss._richardson_scalar([2635.0, 2610.0, 2600.0], declared=p_c)
    oscillating = loss._richardson_scalar([2585.0, 2610.0, 2600.0], declared=p_c)
    assert monotone[1] == pytest.approx(math.log2(2.5), rel=1e-12, abs=0.0) and oscillating[1] is None
    for a, b in zip(monotone[:1] + monotone[2:], oscillating[:1] + oscillating[2:]):
        assert a == pytest.approx(b, rel=1e-12, abs=0.0) if isinstance(a, float) else a == b
    s, _, corr, floor, spread, reasons, warnings = monotone
    assert s == pytest.approx(2600.0 - 10.0 * k_c, rel=1e-12, abs=0.0)
    assert corr == pytest.approx(100.0 * 10.0 * k_c / s, rel=1e-12, abs=0.0)
    assert floor == pytest.approx(100.0 * 25.0 / 2610.0, rel=1e-12, abs=0.0)
    assert spread == pytest.approx(100.0 * 10.0 * (k_c - k_2) / s, rel=1e-12, abs=0.0)
    assert reasons == [] and warnings == []
    # the spread at 10 % of S: d (k_c - k_2) / (v - d k_c) = 0.1 for d = 0.1 v / (k_c - k_2 + 0.1 k_c)
    edge = 0.1 * 2600.0 / (k_c - k_2 + 0.1 * k_c)
    for d2, flagged in ((0.99 * edge, False), (1.01 * edge, True)):
        out = loss._richardson_scalar([2600.0 + 3.0 * d2, 2600.0 + d2, 2600.0], declared=p_c)
        assert (loss.SKIN_ORDER_SPREAD in out[5]) is flagged, (d2, out[4])
    assert loss._richardson_scalar([2610.0, 2600.0], declared=p_c)[5] == [loss.SKIN_TWO_LEVELS]
    assert loss._richardson_scalar([2620.0, 2600.0, 2600.0], declared=p_c)[5] == [loss.SKIN_SAME_LEVELS]


@needs_rust
def test_a_skin_factor_of_the_old_rule_is_solved_again(tmp_path):
    """lossrobust: the verdict is stored with the cut's extraction, and the cache key does not change with
    loss.py; a stored skin factor of the layout before the fix (no reasons, no order spread: the old rule's
    verdict) does not load (TypeError, a miss), so extract_cut solves the cut again."""
    cache = ExtractionCache(tmp_path)
    e = extract_cut(_cut(), ExtractorSettings(), cache=cache)
    assert e.skin is not None and isinstance(e.skin.reasons, tuple)
    assert loss.SkinFactor.from_json(e.skin.to_json()) == e.skin
    old = e.to_json()
    del old["skin"]["reasons"], old["skin"]["order_spread_pct"]
    with pytest.raises(TypeError):
        loss.SkinFactor.from_json(old["skin"])
    before_062 = {k: v for k, v in e.skin.to_json().items() if k != "box_base_per_m"}
    with pytest.raises(TypeError):                    # its box changes were taken on separate meshes
        loss.SkinFactor.from_json(before_062)
    cache.put(e.cache_key, old)
    again = extract_cut(_cut(), ExtractorSettings(), cache=cache)
    assert not again.from_cache and again.skin == e.skin


@needs_rust
def test_estimate_with_a_neighbour_and_a_solder_mask():
    """A neighbour signal conductor (row 1) and a conformal mask: the line is row 0, Z0 = sqrt(L00/C00)
    and alpha_d from C_tand,00 (the mask is lossless, so tan_d,eff stays below the substrate's); the
    neighbour carries no net current (zero net charge) but its own induced loss, counted in R'."""
    base = _microstrip()
    neighbour = Conductor("neighbour:N", "signal", (PolygonShape.rectangle(0.45, 0.75, 0.2, 0.235),), "N")
    coat = ConformalCoat(surface_z_mm=0.2, side="top", thickness_mm=0.02, epsilon_r=3.5)
    section = CrossSection((*base.conductors, neighbour), base.dielectrics, base.box, coats=(coat,))
    e = loss.loss_estimate(section, STACKUP, t_r_s=T_R, temp_c=20.0)
    print(f"neighbour + mask: Z0 {e.z0_ohm:.4g} ohm, R' {e.r_ac_ohm_per_m:.4g} "
          f"+- {e.r_ac_error_ohm_per_m:.4g}, reliable {e.r_ac_reliable}, "
          f"tan_d,eff {e.effective_loss_tangent:.4g}; split {e.current_split}")
    assert e.r_ac_estimated and e.r_ac_ohm_per_m > e.r_dc_ohm_per_m
    assert 0 < e.effective_loss_tangent < TAND
    assert e.alpha_d_np_per_m == pytest.approx(math.pi * e.f_k_hz * e.c_tand_f_per_m * e.z0_ohm, rel=1e-12,
                                               abs=0.0)
    assert e.r_dc_ohm_per_m == pytest.approx(loss.r_dc_ohm_per_m(base, RHO), rel=1e-12, abs=0.0)
    (n,) = [p for p in e.current_split if p.name == "neighbour:N"]
    assert abs(n.current_share) <= 1e-9 and n.r_ohm_per_m > 0
    assert sum(p.r_ohm_per_m for p in e.current_split) == pytest.approx(e.r_ac_ohm_per_m, rel=1e-12, abs=0.0)


def _cut() -> Cut:
    """A cut as the extractor's tests build it: F.Cu line 0.3 x 0.035 on 0.2 mm eps_r 4.3 over a plane."""
    line = CutCopper("signal", "S", "F.Cu", -0.15, 0.15, 0.4, 0.435)
    plane = CutCopper("reference", "GND", "In1.Cu", -2.0, 2.0, 0.165, 0.2)
    bands = (DielectricBand(0.2, 0.4, 4.3, 0.02, "d1"), DielectricBand(0.0, 0.165, 4.3, 0.02, "d2"))
    return Cut(line, (plane,), bands, (-2.0, 2.0), ())


@needs_rust
def test_estimate_from_the_cut_extraction_solves_nothing(monkeypatch):
    """Follow-up ruling 1, no extra extractions: extract_cut keeps the skin factor of the cut's own vacuum
    solves with its result (an additive CutExtraction field, cached with it); loss_estimate given that
    CutExtraction solves nothing (the extraction is not called) and returns what the section's own
    extraction gives (1e-12). A cached entry without the field is another layout (KeyError: extract_cut
    solves again)."""
    settings = ExtractorSettings()
    cut_ext = extract_cut(_cut(), settings, cache=ExtractionCache(memory=False, disk=False))
    assert cut_ext.skin is not None
    section = cut_cross_section(_cut(), settings).section
    ref = loss.loss_estimate(section, STACKUP, t_r_s=T_R, temp_c=20.0)

    def no_solve(*args, **kwargs):
        raise AssertionError("loss_estimate solved again")

    monkeypatch.setattr(loss, "extract", no_solve)
    got = loss.loss_estimate(section, STACKUP, t_r_s=T_R, temp_c=20.0, extraction=cut_ext)
    for k in ("r_ac_ohm_per_m", "r_ac_error_ohm_per_m", "z0_ohm", "alpha_c_upper_np_per_m",
              "alpha_d_upper_np_per_m", "alpha_u_np_per_m"):
        assert getattr(got, k) == pytest.approx(getattr(ref, k), rel=1e-12, abs=0.0), k
    assert got.skin == ref.skin
    stale = {k: v for k, v in cut_ext.to_json().items() if k != "skin"}
    with pytest.raises(KeyError):
        CutExtraction.from_json(stale)


@needs_rust
def test_estimate_refuses_bad_input(microstrip):
    with pytest.raises(ValueError, match="t_r_s"):
        loss.loss_estimate(_microstrip(), STACKUP, t_r_s=0.0, temp_c=20.0)
    with pytest.raises(ValueError, match="temp_c"):
        loss.loss_estimate(_microstrip(), STACKUP, t_r_s=T_R, temp_c=math.nan)
    with pytest.raises(ValueError, match="resistivity"):
        loss.loss_estimate(_microstrip(), STACKUP, t_r_s=T_R, temp_c=-400.0)
    with pytest.raises(ValueError, match="extraction"):
        loss.loss_estimate(_microstrip(), STACKUP, t_r_s=T_R, temp_c=20.0, extraction=object())


# ---- the channel and its warning -----------------------------------------------------------------------


@needs_rust
def test_warning_either_side_of_the_threshold(microstrip, si_row):
    """Gate: with threshold eps = waveform_error_pct_of_swing / 100 (Q10 ruling (a)), the length at which
    the upper end reaches it is L* = -ln(1 - eps) / alpha_u,upper (A_u = 1 - exp(-alpha l)); a channel
    of 0.9 L* gives no warning, one of 1.1 L* gives it, with the numbers."""
    si_row("2.8-warning", case="0.9 L* quiet, 1.1 L* warns")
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
    warning fires (follow-up ruling 3: the upper end of the total, every estimate at its error's end)."""
    pct = 1.0
    lo = -math.log(1 - pct / 100) / microstrip.alpha_u_upper_np_per_m
    hi = -math.log(1 - pct / 100) / microstrip.alpha_u_np_per_m
    assert lo < hi
    res = loss.channel_loss([microstrip], [math.sqrt(lo * hi) * 1e3], waveform_error_pct_of_swing=pct)
    assert res.lost_pct < pct < res.lost_upper_pct and res.warn


@needs_rust
def test_channel_sums_the_exponents(microstrip):
    """A_u = 1 - exp(-sum alpha_k l_k) over sections (1e-12), the conductor and dielectric shares too."""
    a_d, a_du = 2 * microstrip.alpha_d_np_per_m, 2 * microstrip.alpha_d_upper_np_per_m
    other = dataclasses.replace(microstrip, alpha_d_np_per_m=a_d, alpha_d_upper_np_per_m=a_du,
                                alpha_u_np_per_m=microstrip.alpha_c_np_per_m + a_d,
                                alpha_u_upper_np_per_m=microstrip.alpha_c_upper_np_per_m + a_du)
    res = loss.channel_loss([microstrip, other], [30.0, 12.5], waveform_error_pct_of_swing=1.0)
    x = microstrip.alpha_u_np_per_m * 0.030 + other.alpha_u_np_per_m * 0.0125
    xu = microstrip.alpha_u_upper_np_per_m * 0.030 + other.alpha_u_upper_np_per_m * 0.0125
    assert res.lost_pct == pytest.approx(100 * (1 - math.exp(-x)), rel=1e-12, abs=0.0)
    assert res.lost_upper_pct == pytest.approx(100 * (1 - math.exp(-xu)), rel=1e-12, abs=0.0)
    xd = microstrip.alpha_d_np_per_m * 0.030 + other.alpha_d_np_per_m * 0.0125
    assert res.dielectric_lost_pct == pytest.approx(100 * (1 - math.exp(-xd)), rel=1e-12, abs=0.0)
    xdu = microstrip.alpha_d_upper_np_per_m * 0.030 + other.alpha_d_upper_np_per_m * 0.0125
    assert res.dielectric_lost_upper_pct == pytest.approx(100 * (1 - math.exp(-xdu)), rel=1e-12, abs=0.0)
    assert res.length_mm == pytest.approx(42.5, rel=1e-15, abs=0.0)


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


@needs_rust
def test_the_knee_comes_from_the_0_100_ramp(microstrip):
    """Ruling E-M10 = V-M11: loss_estimate's t_r_s is the 0-100 % ramp (the builder's and the extractor's
    t_r_s); f_k = 0.35 / (0.8 t_r), the 10-90 % edge given back, and the conversion stated."""
    assert microstrip.f_k_hz == pytest.approx(0.35 / (0.8 * T_R), rel=1e-12, abs=0.0)
    assert microstrip.edge_10_90_s == pytest.approx(0.8 * T_R, rel=1e-12, abs=0.0)
    assert any("0-100 %" in a and "0.8" in a for a in microstrip.assumptions)


@needs_rust
def test_a_cut_without_its_skin_factor_is_not_estimated_with_the_cuts_reason():
    """M1 fix-wave concern FA-2: a cut extraction whose skin factor was not computed is a section whose
    conductor loss above DC is not estimated, with the cut's own reason (not a fixed one), and the
    channel warns (V-M10)."""
    settings = ExtractorSettings()
    cut_ext = extract_cut(_cut(), settings, cache=ExtractionCache(memory=False, disk=False))
    reason = "RuntimeError: an invented failure"
    no_skin = dataclasses.replace(cut_ext, skin=None, skin_reason=reason)
    section = cut_cross_section(_cut(), settings).section
    e = loss.loss_estimate(section, STACKUP, t_r_s=T_R, temp_c=20.0, extraction=no_skin)
    assert not e.r_ac_estimated and e.r_ac_ohm_per_m == e.r_dc_ohm_per_m and reason in e.r_ac_reason
    assert any(reason in a and "not estimated" in a for a in e.assumptions)
    assert loss.channel_loss([e], [1.0], waveform_error_pct_of_swing=1.0).warn


def test_box_changes_that_grow_or_decay_slowly_are_said_so():
    """Wording (Step E fix wave, carried from the sectperf merge): when the box changes of S decay too
    slowly for a truncation estimate (ratio d2/d1 >= WEAK_REFERENCE_DECAY_RATIO, 0.5), the reason says
    they do not decay, with the ratio: "decay by only 54.3" read as a decay when the changes grew 54x.
    d1 = 0.1 %, d2 = 5.43 % (ratio 54.3, growing) and d2 = 0.07 % (ratio 0.7, decaying, too slowly); the
    truncation is then the measured changes only, d1 + d2 (the relative changes as the function forms them:
    1e-9 relative)."""
    from coppernicus.engine.si.xsection_accuracy import WEAK_REFERENCE_DECAY_RATIO
    s_2h = 1000.0
    s_box = s_2h * 1.001                               # d1 = 0.1 %
    for d2_pct, words in ((5.43, "do not decay (ratio d2/d1 = 54.3"),
                          (0.07, "do not decay fast enough (ratio d2/d1 = 0.7")):
        s_box_2 = s_box * (1.0 + d2_pct / 100.0)
        trunc, weak = loss._truncation_pct(s_2h, s_box, s_box_2)
        assert weak is not None and words in weak, weak
        assert "decay by only" not in weak and f"at least {WEAK_REFERENCE_DECAY_RATIO:g}" in weak
        assert trunc == pytest.approx(0.1 + d2_pct, rel=1e-9, abs=0.0)
    trunc, weak = loss._truncation_pct(s_2h, s_box, s_box * 1.0002)       # ratio 0.2: estimated
    assert weak is None
