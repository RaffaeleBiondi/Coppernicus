"""Task 0.3a gates: the multiconductor quasi-TEM cross-section solver (FEM core),
``coppernicus.engine.si.xsection``.

Gates (owner-approved numbers, plan Task 0.3a):
- coax (inner radius 0.2 mm, outer 1.0 mm, εr 4.3, both 720-gons): C within 0.2 % of 2πε/ln(b/a) at
  the default mesh, the error decreasing at each of 3 refinements;
- C symmetric (|Cij − Cji| ≤ 1e-9·max|C|) and positive definite on a 3-signal-conductor case;
- homogeneous dielectric: L·C = μ0ε0εr·I within 1e-9 relative;
- homogeneous tanδ: C_tand = tanδ·C within 1e-9 relative;
- a zero-thickness segment conductor and thin polygons of the same width: C converges to the segment's
  as the thickness → 0 (3 thicknesses, monotone);
- a forced mesh cap raises (status checked);
- the timing of a 2-conductor microstrip-pair solve at the default settings (recorded, not judged).
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.constants import epsilon_0, mu_0

from coppernicus.engine import meshing
from coppernicus.engine.meshing.protocol import Triangulation
from coppernicus.engine.si import xsection as xs
from coppernicus.engine.si.xsection import (
    Conductor,
    CrossSection,
    CrossSectionMeshError,
    DielectricBand,
    DomainBox,
    MeshSettings,
    PolygonShape,
    SegmentShape,
    solve,
)

pytestmark = pytest.mark.skipif("rust" not in meshing.available(),
                                reason="the rust mesher (coppermesh, tools/mesher_rs) is not built here")


def _ngon(r: float, n: int = 720, cx: float = 0.0, cz: float = 0.0):
    """A regular n-gon with its vertices on the circle of radius r (mm)."""
    return tuple((cx + r * math.cos(2 * math.pi * k / n), cz + r * math.sin(2 * math.pi * k / n))
                 for k in range(n))


def _coax() -> CrossSection:
    inner = Conductor("inner", "signal", (PolygonShape(_ngon(0.2)),))
    shield = Conductor("shield", "reference", (PolygonShape(_ngon(1.2), holes_mm=(_ngon(1.0),)),))
    return CrossSection(conductors=(inner, shield),
                        dielectrics=(DielectricBand(-2.0, 2.0, epsilon_r=4.3),),
                        box=DomainBox(-1.5, 1.5, -1.5, 1.5))


def _plane(x0=-3.0, x1=3.0):
    return Conductor("GND", "reference", (PolygonShape.rectangle(x0, x1, -0.035, 0.0),))


def _trace(name, x0, x1, z0=0.2, t=0.035):
    return Conductor(name, "signal", (PolygonShape.rectangle(x0, x1, z0, z0 + t),), net=name)


SUBSTRATE = DielectricBand(0.0, 0.2, epsilon_r=4.3, loss_tangent=0.02, name="core")
BOX = DomainBox(-3.0, 3.0, -0.5, 3.0)


def _microstrip() -> CrossSection:
    """w 0.30, h 0.20, t 0.035 mm, εr 4.3, over a plane."""
    return CrossSection((_plane(), _trace("A", -0.15, 0.15)), (SUBSTRATE,), BOX)


# ---- gates ------------------------------------------------------------------------------------------


def test_coax_capacitance_within_0p2_percent_and_converging(si_row):
    exact = 2 * math.pi * epsilon_0 * 4.3 / math.log(1.0 / 0.2)
    base = solve(_coax())
    errors = [base.c_f_per_m[0, 0] / exact - 1]
    for factor in (2, 4, 8):
        res = solve(_coax(), base.settings.refined(factor))
        errors.append(res.c_f_per_m[0, 0] / exact - 1)
    print("coax relative errors (default, /2, /4, /8):", errors)
    si_row("0.3a-coax", abs(errors[0]), 0.002, case="720-gon coax b/a 5, default mesh")
    assert abs(errors[0]) <= 0.002
    assert all(abs(b) < abs(a) for a, b in zip(errors, errors[1:])), errors


def test_three_signal_conductors_c_symmetric_and_positive_definite(si_row):
    section = CrossSection(
        conductors=(_plane(), _trace("A", -0.6, -0.45), _trace("B", -0.2, 0.1), _trace("C", 0.35, 0.55)),
        dielectrics=(SUBSTRATE,),
        box=DomainBox(-3.0, 3.0, -0.5, 3.0))
    res = solve(section)
    c = res.c_f_per_m
    assert res.names == ("A", "B", "C")
    assert c.shape == (3, 3)
    asym = np.max(np.abs(c - c.T))
    print("3-conductor C asymmetry / max|C|:", asym / np.max(np.abs(c)))
    si_row("0.3a-symmetric", asym / np.max(np.abs(c)), 1e-9, case="3 signal conductors")
    assert asym <= 1e-9 * np.max(np.abs(c))
    assert np.all(np.linalg.eigvalsh(0.5 * (c + c.T)) > 0)
    assert res.c_asymmetry_rel == pytest.approx(asym / np.max(np.abs(c)), rel=1e-12, abs=1e-30)


def _homogeneous(er=4.3, tand=0.02) -> CrossSection:
    """A stripline pair between two planes, one dielectric filling the whole box."""
    top = Conductor("TOP", "reference", (PolygonShape.rectangle(-2.0, 2.0, 0.4, 0.435),))
    bottom = Conductor("BOT", "reference", (PolygonShape.rectangle(-2.0, 2.0, -0.035, 0.0),))
    return CrossSection(
        conductors=(bottom, top, _trace("P", -0.25, -0.1, z0=0.18), _trace("N", 0.05, 0.25, z0=0.18)),
        dielectrics=(DielectricBand(-1.0, 1.5, epsilon_r=er, loss_tangent=tand),),
        box=DomainBox(-2.0, 2.0, -0.5, 1.0))


def test_homogeneous_dielectric_lc_is_mu0_eps0_er_identity(si_row):
    er = 4.3
    res = solve(_homogeneous(er=er))
    lc = res.l_h_per_m @ res.c_f_per_m
    target = mu_0 * epsilon_0 * er
    dev = np.max(np.abs(lc - target * np.eye(2))) / target
    print("homogeneous L·C deviation (relative):", dev)
    si_row("0.3a-lc", dev, 1e-9, case="stripline pair, eps_r 4.3")
    assert dev <= 1e-9


def test_homogeneous_loss_tangent_c_tand_is_tand_times_c(si_row):
    tand = 0.02
    res = solve(_homogeneous(tand=tand))
    c, ct = res.c_f_per_m, res.c_tand_f_per_m
    dev = np.max(np.abs(ct - tand * c)) / (tand * np.max(np.abs(c)))
    print("homogeneous C_tand deviation (relative):", dev)
    si_row("0.3a-tand", dev, 1e-9, case="stripline pair, tan d 0.02")
    assert dev <= 1e-9


def test_segment_conductor_is_the_thin_polygon_limit(si_row):
    """A zero-thickness strip (a fixed-potential mesh segment) against strips 8, 4 and 2 µm thick of
    the same width, standing on it, all on one explicit mesh: the thin strips' C falls monotonically
    toward the segment's, and to the SAME value.

    Monotone alone would also pass for a segment biased low, so the relative difference
    d(t) = C(t)/C_seg − 1 is extrapolated linearly to t = 0 from the two thinnest strips (thicknesses
    halving: d(0) ≈ 2·d(2 µm) − d(4 µm)). The thin-strip limit must land on the segment: the
    extrapolated d(0) must be within half of the remaining difference, |2·d[2] − d[1]| ≤ 0.5·d[2]
    (coordinator's ruling strengthening the plan's gate)."""
    settings = MeshSettings(h_near_mm=0.002, grading=0.1, h_far_mm=0.2)
    box = DomainBox(-3.0, 3.0, -0.5, 3.0)

    def c_of(conductor):
        res = solve(CrossSection((_plane(), conductor), (SUBSTRATE,), box), settings)
        return res.c_f_per_m[0, 0]

    c_seg = c_of(Conductor("S", "signal", (SegmentShape((-0.15, 0.2), (0.15, 0.2)),)))
    c_t = [c_of(_trace("S", -0.15, 0.15, t=t)) for t in (0.008, 0.004, 0.002)]
    d = [c / c_seg - 1 for c in c_t]
    d0 = 2 * d[2] - d[1]
    print("segment C:", c_seg, "thin polygon C (8, 4, 2 µm):", c_t, "relative differences:", d,
          "extrapolated to t = 0:", d0)
    assert c_t[0] > c_t[1] > c_t[2]
    assert abs(d[0]) > abs(d[1]) > abs(d[2])
    si_row("0.3a-thin", abs(d0), 0.5 * d[2], case="8, 4, 2 um strips against the segment")
    assert abs(d0) <= 0.5 * d[2]


def test_forced_mesh_cap_raises(si_row):
    section = _microstrip()
    si_row("0.3a-mesh-cap", case="max_steiner_points 10")
    with pytest.raises(CrossSectionMeshError) as err:
        solve(section, MeshSettings(max_steiner_points=10))
    assert err.value.status == "cap"


@pytest.mark.parametrize("status", ["cap", "graded_cap", "no_domain", "something else"])
def test_any_mesh_status_other_than_ok_raises(monkeypatch, status):
    real = xs._backend()

    class Stub:
        name = "stub"

        def triangulate(self, *args, **kw):
            pts, tris, _, info = real.triangulate(*args, **kw)
            return Triangulation(pts, tris, status, info)

    monkeypatch.setattr(xs, "_backend", lambda: Stub())
    section = _microstrip()
    with pytest.raises(CrossSectionMeshError) as err:
        solve(section)
    assert err.value.status == status


def test_microstrip_pair_default_solve_timing_recorded():
    section = CrossSection((_plane(), _trace("A", -0.35, -0.05), _trace("B", 0.05, 0.35)), (SUBSTRATE,),
                           DomainBox(-3.0, 3.0, -0.5, 3.0))
    res = solve(section)
    print("microstrip pair timing (s):", res.timing_s, "mesh:", res.mesh.nodes, "nodes",
          res.mesh.triangles, "triangles")
    assert res.timing_s["total_s"] > 0
    assert res.c_f_per_m.shape == (2, 2)


# ---- behaviour around the gates -----------------------------------------------------------------------


def test_result_units_and_physics_of_a_microstrip():
    """A single microstrip: C, C0, L > 0, εeff between 1 and εr, Z0 in the right range, C_tand
    between 0 and tanδ·C (only part of the field is in the lossy substrate)."""
    res = solve(_microstrip())
    c, c0, ell, ct = (res.c_f_per_m[0, 0], res.c0_f_per_m[0, 0], res.l_h_per_m[0, 0],
                      res.c_tand_f_per_m[0, 0])
    assert 1.0 < c / c0 < 4.3
    assert ell == pytest.approx(mu_0 * epsilon_0 / c0, rel=1e-12, abs=0.0)
    assert 45.0 < math.sqrt(ell / c) < 65.0
    assert 0.0 < ct < 0.02 * c
    assert res.reference_names == ("GND", xs.BOX_NAME)
    # Gauss: the signal's charge returns on the references (plane + box).
    assert res.c_to_reference_f_per_m[0].sum() == pytest.approx(c, rel=1e-9, abs=0.0)
    assert res.mesh.status == "ok" and res.mesh.backend == "rust"
    assert res.settings.h_near_mm is not None and res.settings.h_far_mm is not None
    assert res.assumptions and isinstance(res.warnings, tuple)


def test_signal_order_is_matrix_order():
    sec = (_plane(), _trace("B", 0.05, 0.35), _trace("A", -0.35, -0.05))
    res = solve(CrossSection(sec, (SUBSTRATE,), DomainBox(-3.0, 3.0, -0.5, 3.0)))
    assert res.names == ("B", "A")
    assert res.nets == ("B", "A")
    assert res.c_f_per_m[0, 1] < 0          # Maxwell convention: mutual terms negative


def test_refined_scales_the_whole_size_field():
    s = MeshSettings(h_near_mm=0.004, grading=0.1, h_far_mm=0.2)
    r = s.refined(2)
    assert (r.h_near_mm, r.grading, r.h_far_mm) == (0.002, 0.05, 0.1)
    assert r.min_angle_deg == s.min_angle_deg


def test_field_edge_is_the_mesh_size_where_the_field_is_and_halves_with_the_size_field():
    """MeshStats.field_edge_mm: the triangles' longest edge weighted by their share of the field energy
    (Task 0.3b re-review 2 NB1). It lies between h_near and h_far, and a ×2 finer size field halves it."""
    coarse = solve(_microstrip())
    fine = solve(_microstrip(), coarse.settings.refined(2))
    e0, e1 = coarse.mesh.field_edge_mm, fine.mesh.field_edge_mm
    print(f"field edge {e0:.5g} → {e1:.5g} mm (ratio {e1 / e0:.3f}); h_near {coarse.settings.h_near_mm:.4g}, "
          f"h_far {coarse.settings.h_far_mm:.4g}")
    assert coarse.settings.h_near_mm < e0 < coarse.settings.h_far_mm
    assert 0.4 < e1 / e0 < 0.6


@pytest.mark.parametrize("bad, message", [
    (dict(dielectrics=(DielectricBand(0.0, 0.2, 4.3), DielectricBand(0.1, 0.3, 3.5))), "overlap"),
    (dict(extra=(_trace("X", 2.9, 3.0),)), "box"),
    (dict(extra=(_trace("X", 0.1, 0.4),)), "touch"),
    (dict(extra=(_trace("A", 1.0, 1.2),)), "unique"),
    # "floating" is a role since Task 1.5 (a charge-neutral conductor); an unknown role still raises
    (dict(extra=(Conductor("F", "ground", (PolygonShape.rectangle(1.0, 1.2, 0.2, 0.235),)),)), "role"),
])
def test_ambiguous_input_raises(bad, message):
    conductors = (_plane(), _trace("A", -0.15, 0.15)) + bad.get("extra", ())
    with pytest.raises(ValueError, match=message):
        solve(CrossSection(conductors, bad.get("dielectrics", (SUBSTRATE,)), DomainBox(-3.0, 3.0, -0.5, 3.0)))


def test_reference_wider_than_the_box_is_clipped_with_a_warning():
    box = DomainBox(-3.0, 3.0, -0.5, 3.0)
    wide = solve(CrossSection((_plane(-5.0, 5.0), _trace("A", -0.15, 0.15)), (SUBSTRATE,), box))
    fit = solve(CrossSection((_plane(), _trace("A", -0.15, 0.15)), (SUBSTRATE,), box))
    assert any("clipped" in w for w in wide.warnings) and not fit.warnings
    assert wide.c_f_per_m[0, 0] == pytest.approx(fit.c_f_per_m[0, 0], rel=1e-6, abs=0.0)


def test_dielectric_interface_through_copper_is_cut_out():
    """A trace straddling the substrate/coating interface: the interface line stops at the copper
    (else the hole would stay partly meshed, which the solver's check rejects)."""
    coating = DielectricBand(0.2, 0.25, epsilon_r=3.5, name="coating")
    res = solve(CrossSection((_plane(), _trace("A", -0.15, 0.15, z0=0.18)), (SUBSTRATE, coating), BOX))
    alone = solve(CrossSection((_plane(), _trace("A", -0.15, 0.15, z0=0.18)), (SUBSTRATE,), BOX))
    assert res.c_f_per_m[0, 0] > alone.c_f_per_m[0, 0]        # more dielectric above, more C
    assert res.c0_f_per_m[0, 0] == pytest.approx(alone.c0_f_per_m[0, 0], rel=2e-3, abs=0.0)


def test_inputs_are_hashable_tuples():
    shape = PolygonShape([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]])
    assert shape.exterior_mm == ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0))
    section = CrossSection([Conductor("A", "signal", [shape])], [], DomainBox(-1.0, 2.0, -1.0, 2.0))
    assert hash(section) == hash(CrossSection((Conductor("A", "signal", (shape,)),), (),
                                              DomainBox(-1.0, 2.0, -1.0, 2.0)))


def test_no_signal_conductor_raises():
    with pytest.raises(ValueError, match="signal"):
        solve(CrossSection((_plane(),), (SUBSTRATE,), DomainBox(-3.0, 3.0, -0.5, 3.0)))


def test_the_field_edge_is_the_same_bits_in_blocks(monkeypatch):
    """The energy-weighted edge is summed by blocks of triangles (memory): the same bits as in one block."""
    section = CrossSection((_plane(), _trace("A", -0.15, 0.15), _trace("B", 0.3, 0.6)), (SUBSTRATE,), BOX)
    got = []
    for block in (10 ** 9, 20_000, 777):
        monkeypatch.setattr(xs, "_ENERGY_BLOCK", block)
        got.append(solve(section).mesh.field_edge_mm)
    assert got[0] == got[1] == got[2]
