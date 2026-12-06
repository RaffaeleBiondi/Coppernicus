"""Task 0.3b gates: error control of the cross-section extraction (Richardson extrapolation with the
measured order, the box ×2 domain check, "no reference" detection) and its accuracy against the
independent reference oracles of ``tests/si_refs`` (Task 0.R1, read-only here).

Gates (owner-approved numbers, plan Task 0.3b; every Z0 is √(L/C) of the extrapolated result, every
extraction runs at the DEFAULT error control and mesh settings):
- T = 0 centred stripline (b 0.5 mm, w 0.2 / 0.35 / 0.6 mm, εr 4.0) vs Cohn exact: ≤ 0.15 %;
- T = 0 coupled stripline (b 0.5 mm, w 0.2 mm, s 0.1 / 0.2 / 0.4 mm): even and odd Z0 vs Cohn exact
  ≤ 0.15 %;
- T = 0 microstrip (h 0.2 mm, w 0.1 / 0.3 / 0.6 / 1.0 mm, εr 4.3): Z0 vs Hammerstad–Jensen ≤ 0.3 %,
  εeff ≤ 0.3 %;
- T = 0 coupled microstrip (h 0.2, w 0.3, s 0.15 / 0.3 / 0.6 mm, εr 4.3): even/odd Z0 vs
  Kirschning–Jansen ≤ 0.6 %;
- finite thickness (t 0.035 mm): the five LordOfTheOhms validated cases chosen by 0.R1 (V7 inner SE and
  diff, V2 F.Cu SE, diff and CPWG; rectangular, unmasked) vs their validated value AND vs the ported FD
  reference: ≤ 0.5 % (a "diff" case is judged on Zdiff = 2 Z_odd, as the oracle defines it); also the
  two other mask- and trapezoid-free LordOfTheOhms rectangles (V1 In5 SE and diff, no FD reference)
  against their validated value, ≤ 0.5 % (coordinator's ruling: every such case);
- honest estimate: on every Cohn case, ``error_estimate_pct`` ≥ 0.5 × the true error, at the defaults
  and (fix round 1) on the coarser h_near = w/30 where the order is measured;
- an isolated trace with no plane: flagged "no reference", no Z0.

Open lines (microstrip) are closed by the 0 V domain box. Its size here is a numerical choice made from
the extraction's own box ×2 check (the truncation estimate must stay below a third of the gate's
tolerance, asserted), never from the error against the reference.
"""

from __future__ import annotations

import functools
import math
from typing import Optional

import numpy as np
import pytest
import shapely
from scipy.constants import epsilon_0, mu_0
from si_refs import closed_forms as cf
from si_refs import lordoftheohms_cases as loo

from coppernicus.engine import meshing
from coppernicus.engine.si.xsection import (
    BOX_NAME,
    Conductor,
    CrossSection,
    DielectricBand,
    DomainBox,
    MeshSettings,
    PolygonShape,
    SegmentShape,
)
from coppernicus.engine.si.xsection_accuracy import (
    MAX_FIELD_EDGE_RATIO,
    TRUNCATION_RESOLVED_PCT,
    ErrorControl,
    discretisation_error_pct,
    enlarged,
    extract,
    pair_modes,
    richardson,
)

pytestmark = pytest.mark.skipif("rust" not in meshing.available(),
                                reason="the rust mesher (coppermesh, tools/mesher_rs) is not built here")

PLANE_T_MM = 0.035          # plane copper thickness (outside the field region: no effect on Z0)
STRIPLINE_B_MM = 0.5
STRIPLINE_ER = 4.0
STRIPLINE_HALF_WIDTH_MM = 3.0           # side walls 6·b from the axis: field decays as exp(−πx/b)
MICROSTRIP_H_MM = 0.2
MICROSTRIP_ER = 4.3
#: Clearance (mm) from the microstrip copper to the box's sides and top. Chosen from the box ×2 check
#: of the extraction itself: its truncation estimate stays below a third of the HJ/KJ gate tolerance
#: on every case (asserted in the tests), with room for the widest line.
OPEN_CLEARANCE_MM = 12.0


@functools.lru_cache(maxsize=None)
def _extract(section: CrossSection):
    return extract(section)


def _rel(a: float, b: float) -> float:
    return a / b - 1.0


# ---- sections ------------------------------------------------------------------------------------------


def _stripline(strips: tuple[tuple[str, float, float], ...]) -> CrossSection:
    """Zero-thickness strips (name, x0, x1) centred between two planes b apart, homogeneous εr; the
    planes fill the box's width and sit flush with its top and bottom walls."""
    b, x = STRIPLINE_B_MM, STRIPLINE_HALF_WIDTH_MM
    planes = Conductor("GND", "reference", (PolygonShape.rectangle(-x, x, -PLANE_T_MM, 0.0),
                                            PolygonShape.rectangle(-x, x, b, b + PLANE_T_MM)))
    signals = tuple(Conductor(n, "signal", (SegmentShape((x0, b / 2), (x1, b / 2)),)) for n, x0, x1 in strips)
    return CrossSection((planes,) + signals, (DielectricBand(0.0, b, STRIPLINE_ER),),
                        DomainBox(-x, x, -PLANE_T_MM, b + PLANE_T_MM))


def _cohn_single(w: float) -> CrossSection:
    return _stripline((("S", -w / 2, w / 2),))


def _cohn_pair(s: float, w: float = 0.2) -> CrossSection:
    return _stripline((("P", -s / 2 - w, -s / 2), ("N", s / 2, s / 2 + w)))


def _open_microstrip(strips: tuple[tuple[str, float, float], ...]) -> CrossSection:
    """Zero-thickness strips on a substrate h thick over a plane, air above; the box OPEN_CLEARANCE_MM
    away from the copper on the sides and the top, the plane flush with its bottom wall."""
    h, r = MICROSTRIP_H_MM, OPEN_CLEARANCE_MM
    x = max(abs(v) for _, x0, x1 in strips for v in (x0, x1)) + r
    plane = Conductor("GND", "reference", (PolygonShape.rectangle(-x, x, -PLANE_T_MM, 0.0),))
    signals = tuple(Conductor(n, "signal", (SegmentShape((x0, h), (x1, h)),)) for n, x0, x1 in strips)
    return CrossSection((plane,) + signals, (DielectricBand(0.0, h, MICROSTRIP_ER),),
                        DomainBox(-x, x, -PLANE_T_MM, h + r))


def _loo_section(case: loo.Case) -> CrossSection:
    """A LordOfTheOhms case as a cut: its trace outline(s), its bands, the base plane (and the top plane
    of a stripline, or the coplanar grounds of a CPWG: one 0 V conductor, GND), in a box with
    LordOfTheOhms' own extents (side walls at its x, the open top at its grounded far boundary). One
    boundary differs (review M7): LordOfTheOhms' side walls are zero-flux (``loo_domain``), this box's are
    0 V. Not measured here; the oracle's own domain-doubling figures (+0.0004 … +0.059 %) give its scale,
    and every case is gated against the FD reference too."""
    dom = case.loo_domain()
    x = dom["side_wall_x_mm"]
    top = case.trace_bottom_mm + case.thickness_mm
    gnd = [PolygonShape.rectangle(-x, x, -PLANE_T_MM, 0.0)]
    if case.top_plane_mm is not None:
        gnd.append(PolygonShape.rectangle(-x, x, case.top_plane_mm, case.top_plane_mm + PLANE_T_MM))
        z1 = case.top_plane_mm + PLANE_T_MM
    else:
        z1 = dom["top_ground_y_mm"]
    outlines = loo.trace_outlines_mm(case)
    if case.coplanar_gap_mm is not None:
        edge = max(px for o in outlines for px, _ in o) + case.coplanar_gap_mm
        gnd += [PolygonShape.rectangle(-x, -edge, case.trace_bottom_mm, top),
                PolygonShape.rectangle(edge, x, case.trace_bottom_mm, top)]
    names = ("S",) if len(outlines) == 1 else ("P", "N")
    signals = tuple(Conductor(n, "signal", (PolygonShape(tuple(o)),)) for n, o in zip(names, outlines))
    bands = tuple(DielectricBand(b.y0_mm, b.y1_mm, b.eps_r) for b in case.bands)
    return CrossSection((Conductor("GND", "reference", tuple(gnd)),) + signals, bands,
                        DomainBox(-x, x, -PLANE_T_MM, z1))


def _finite_microstrip(box: DomainBox) -> CrossSection:
    """w 0.30, h 0.20, t 0.035 mm, εr 4.3 over a plane filling the box's width."""
    plane = Conductor("GND", "reference", (PolygonShape.rectangle(box.x0_mm, box.x1_mm, -PLANE_T_MM, 0.0),))
    trace = Conductor("S", "signal", (PolygonShape.rectangle(-0.15, 0.15, 0.2, 0.235),))
    return CrossSection((plane, trace), (DielectricBand(0.0, 0.2, 4.3),), box)


COHN_SINGLE = (0.2, 0.35, 0.6)
COHN_PAIR = (0.1, 0.2, 0.4)


def _cohn_cases():
    """Every Cohn case as (label, extraction, ((computed Z0, exact Z0), ...))."""
    out = []
    for w in COHN_SINGLE:
        ex = _extract(_cohn_single(w))
        exact = cf.cohn_stripline_z0_ohm(w, STRIPLINE_B_MM, STRIPLINE_ER)
        out.append((f"single w {w}", ex, ((ex.z0_ohm, exact),)))
    for s in COHN_PAIR:
        ex = _extract(_cohn_pair(s))
        ref = cf.cohn_coupled_stripline(0.2, s, STRIPLINE_B_MM, STRIPLINE_ER)
        out.append((f"pair s {s}", ex, ((ex.pair.z_even_ohm, ref.z_even_ohm),
                                         (ex.pair.z_odd_ohm, ref.z_odd_ohm))))
    return out


# ---- gates ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("w", COHN_SINGLE)
def test_cohn_stripline_within_0p15_percent(w, si_row):
    ex = _extract(_cohn_single(w))
    exact = cf.cohn_stripline_z0_ohm(w, STRIPLINE_B_MM, STRIPLINE_ER)
    err = _rel(ex.z0_ohm, exact)
    print(f"Cohn w {w}: Z0 {ex.z0_ohm:.5f} vs {exact:.5f} ({100 * err:+.4f} %), estimate "
          f"{ex.error_estimate_pct:.4f} %, orders {ex.c_extrapolation.order:.3f}/"
          f"{ex.c0_extrapolation.order:.3f} ({ex.c_extrapolation.order_source}), box delta "
          f"{ex.box_delta_pct:.4f} %, "
          f"{ex.timing_s['total_s']:.3f} s")
    si_row("0.3b-stripline", abs(err), 0.0015, case=f"w {w} mm")
    assert abs(err) <= 0.0015
    assert not ex.no_reference


@pytest.mark.parametrize("s", COHN_PAIR)
def test_cohn_coupled_stripline_even_odd_within_0p15_percent(s, si_row):
    ex = _extract(_cohn_pair(s))
    ref = cf.cohn_coupled_stripline(0.2, s, STRIPLINE_B_MM, STRIPLINE_ER)
    e_even, e_odd = _rel(ex.pair.z_even_ohm, ref.z_even_ohm), _rel(ex.pair.z_odd_ohm, ref.z_odd_ohm)
    print(f"Cohn pair s {s}: even {ex.pair.z_even_ohm:.5f} ({100 * e_even:+.4f} %), odd "
          f"{ex.pair.z_odd_ohm:.5f} ({100 * e_odd:+.4f} %), estimate {ex.error_estimate_pct:.4f} %, "
          f"{ex.timing_s['total_s']:.3f} s")
    si_row("0.3b-coupled-stripline", max(abs(e_even), abs(e_odd)), 0.0015, case=f"s {s} mm, even and odd")
    assert abs(e_even) <= 0.0015
    assert abs(e_odd) <= 0.0015


@pytest.mark.parametrize("w", (0.1, 0.3, 0.6, 1.0))
def test_microstrip_vs_hammerstad_jensen_within_0p3_percent(w, si_row):
    ex = _extract(_open_microstrip((("S", -w / 2, w / 2),)))
    hj = cf.hammerstad_jensen_microstrip(w, MICROSTRIP_H_MM, MICROSTRIP_ER)
    e_z, e_eps = _rel(ex.z0_ohm, hj.z0_ohm), _rel(ex.eps_eff, hj.eps_eff)
    print(f"microstrip w {w}: Z0 {ex.z0_ohm:.4f} vs HJ {hj.z0_ohm:.4f} ({100 * e_z:+.4f} %), εeff "
          f"{ex.eps_eff:.5f} vs {hj.eps_eff:.5f} ({100 * e_eps:+.4f} %), estimate "
          f"{ex.error_estimate_pct:.4f} % (truncation {ex.truncation_error_pct:.4f} %), "
          f"{ex.timing_s['total_s']:.3f} s")
    assert ex.truncation_error_pct <= 0.3 / 3            # the box may use at most a third of the gate
    si_row("0.3b-microstrip", max(abs(e_z), abs(e_eps)), 0.003, case=f"w {w} mm, Z0 and eps_eff")
    assert abs(e_z) <= 0.003
    assert abs(e_eps) <= 0.003


@pytest.mark.parametrize("s", (0.15, 0.3, 0.6))
def test_coupled_microstrip_vs_kirschning_jansen_within_0p6_percent(s, si_row):
    w = 0.3
    ex = _extract(_open_microstrip((("P", -s / 2 - w, -s / 2), ("N", s / 2, s / 2 + w))))
    kj = cf.kirschning_jansen_coupled_microstrip(w, s, MICROSTRIP_H_MM, MICROSTRIP_ER)
    e_even, e_odd = _rel(ex.pair.z_even_ohm, kj.z_even_ohm), _rel(ex.pair.z_odd_ohm, kj.z_odd_ohm)
    print(f"coupled microstrip s {s}: even {ex.pair.z_even_ohm:.4f} vs KJ {kj.z_even_ohm:.4f} "
          f"({100 * e_even:+.4f} %), odd {ex.pair.z_odd_ohm:.4f} vs {kj.z_odd_ohm:.4f} "
          f"({100 * e_odd:+.4f} %), "
          f"estimate {ex.error_estimate_pct:.4f} % (truncation {ex.truncation_error_pct:.4f} %), "
          f"{ex.timing_s['total_s']:.3f} s")
    assert ex.truncation_error_pct <= 0.6 / 3
    si_row("0.3b-coupled-microstrip", max(abs(e_even), abs(e_odd)), 0.006, case=f"s {s} mm, even and odd")
    assert abs(e_even) <= 0.006
    assert abs(e_odd) <= 0.006


@pytest.mark.parametrize("case", loo.FINITE_THICKNESS, ids=lambda c: c.case_id)
def test_lordoftheohms_finite_thickness_within_0p5_percent(case, si_row):
    ex = _extract(_loo_section(case))
    z = ex.z0_ohm if case.quantity == "z0" else ex.pair.z_diff_ohm
    e_loo, e_fd = _rel(z, case.z_ohm), _rel(z, case.fd.z_ohm)
    print(f"{case.case_id}: {case.quantity} {z:.4f} vs LoO {case.z_ohm} ({100 * e_loo:+.4f} %) vs FD "
          f"{case.fd.z_ohm} ({100 * e_fd:+.4f} %), estimate {ex.error_estimate_pct:.4f} %, "
          f"{ex.timing_s['total_s']:.3f} s")
    si_row("0.3b-thickness", max(abs(e_loo), abs(e_fd)), 0.005, case=f"{case.case_id}, LoO and FD")
    assert abs(e_loo) <= 0.005
    assert abs(e_fd) <= 0.005


@pytest.mark.parametrize("case", loo.RECTANGLE_EXTRA, ids=lambda c: c.case_id)
def test_lordoftheohms_other_plain_rectangles_within_0p5_percent(case):
    """The other LordOfTheOhms cases that need neither a solder mask nor a trapezoidal etch (coordinator's
    ruling: gate on every such case): the inhomogeneous In5 striplines (T 0.018 mm), against the validated
    value only (0.R1 gives them no FD reference)."""
    ex = _extract(_loo_section(case))
    z = ex.z0_ohm if case.quantity == "z0" else ex.pair.z_diff_ohm
    e_loo = _rel(z, case.z_ohm)
    print(f"{case.case_id}: {case.quantity} {z:.4f} vs LoO {case.z_ohm} ({100 * e_loo:+.4f} %), estimate "
          f"{ex.error_estimate_pct:.4f} %, {ex.timing_s['total_s']:.3f} s")
    assert abs(e_loo) <= 0.005


def test_error_estimate_is_honest_on_every_cohn_case(si_row):
    """error_estimate_pct ≥ 0.5 × the true error of every Z0 (both modes of a pair)."""
    for label, ex, pairs in _cohn_cases():
        for z, exact in pairs:
            true_pct = 100 * abs(_rel(z, exact))
            print(f"{label}: estimate {ex.error_estimate_pct:.4f} % vs true {true_pct:.4f} %")
            si_row("0.3b-honest", ex.error_estimate_pct, 0.5 * true_pct, case=label, rule="ge")
            assert ex.error_estimate_pct >= 0.5 * true_pct, label


def test_isolated_trace_is_flagged_no_reference_and_gives_no_z0(si_row):
    si_row("0.3b-no-reference", case="an isolated trace, no reference conductor")
    trace = Conductor("S", "signal", (PolygonShape.rectangle(-0.1, 0.1, 0.2, 0.235),))
    section = CrossSection((trace,), (DielectricBand(0.0, 0.2, 4.3),), DomainBox(-3.0, 3.0, -0.5, 3.0))
    ex = extract(section)
    print("isolated trace: box ×2 changes C_ii by", ex.domain.delta_c_self_pct, "%, box share",
          ex.domain.box_charge_share)
    assert ex.no_reference == ("S",)
    assert ex.z0_ohm is None and ex.eps_eff is None and ex.pair is None
    assert any("no reference" in w for w in ex.warnings)


# ---- behaviour around the gates -------------------------------------------------------------------------


def test_tight_box_microstrip_keeps_its_z0_with_a_truncation_warning():
    """A plane under the trace but the box too close: the enlargement changes C by more than the target,
    yet the plane, not the box, carries the return: a truncation warning, never "no reference"."""
    box = DomainBox(-0.6, 0.6, -PLANE_T_MM, 0.6)
    ex = extract(_finite_microstrip(box))
    print("tight box: ΔC_ii", ex.domain.delta_c_self_pct, "% box share", ex.domain.box_charge_share,
          "estimate", ex.error_estimate_pct)
    assert ex.domain.delta_c_self_pct[0] > ex.target_error_pct      # the enlargement criterion alone fires
    assert ex.no_reference == ()
    assert ex.z0_ohm is not None
    assert not ex.within_target
    assert any("exceeds the target" in w for w in ex.warnings)


def test_estimate_above_target_is_returned_with_a_warning():
    ex = extract(_finite_microstrip(DomainBox(-3.0, 3.0, -PLANE_T_MM, 3.0)),
                 MeshSettings(h_near_mm=0.02, grading=0.4, h_far_mm=0.6))
    print("coarse mesh: estimate", ex.error_estimate_pct, "discretisation", ex.discretisation_error_pct)
    assert ex.discretisation_error_pct > ex.target_error_pct
    assert not ex.within_target and ex.z0_ohm is not None
    assert any("exceeds the target" in w for w in ex.warnings)


def _level_floor_pct(ex) -> float:
    """½(max level change of C + max level change of C0): the level floor, safety factor 1 (applied to
    an order that was not measured, or measured and clipped: ruling (b) as narrowed)."""
    return 0.5 * (max(ex.c_extrapolation.level_changes_pct) + max(ex.c0_extrapolation.level_changes_pct))


def test_default_extraction_reports_its_parts():
    ex = extract(_finite_microstrip(DomainBox(-4.0, 4.0, -PLANE_T_MM, 4.0)))
    print("default microstrip: estimate", ex.error_estimate_pct, "discretisation",
          ex.discretisation_error_pct, "truncation", ex.truncation_error_pct, "domain", ex.domain)
    assert ex.estimate_reliable and ex.within_target and ex.error_estimate_pct <= ex.target_error_pct == 0.5
    assert ex.error_estimate_pct == pytest.approx(ex.discretisation_error_pct + ex.truncation_error_pct,
                                                  rel=1e-12, abs=0.0)
    richardson_pct = 0.5 * (ex.c_extrapolation.correction_pct + ex.c0_extrapolation.correction_pct)
    assert ex.discretisation_error_pct == pytest.approx(richardson_pct, rel=1e-12,
                                                        abs=0.0)    # measured: no floor
    assert ex.box_delta_pct == pytest.approx(0.5 * (ex.domain.delta_c_pct + ex.domain.delta_c0_pct),
                                             rel=1e-12, abs=0.0)
    d = ex.domain                                   # a resolved first change: a second doubling (R1)
    assert ex.box_delta_pct > TRUNCATION_RESOLVED_PCT
    assert d.box_2 is not None and ex.box_check_2 is not None
    assert d.decay_ratio == pytest.approx(d.delta_2_pct / ex.box_delta_pct, rel=1e-12, abs=0.0)
    assert ex.truncation_error_pct == pytest.approx(ex.box_delta_pct + d.delta_2_pct / (1 - d.decay_ratio),
                                                    rel=1e-12, abs=0.0)
    edges = [r.mesh.field_edge_mm for r in ex.levels]
    assert edges[-1] <= MAX_FIELD_EDGE_RATIO * edges[-2]   # the field region refines (NB1)
    assert ex.c_extrapolation.order_source == "measured" and 1.0 <= ex.c_extrapolation.order <= 2.0
    assert len(ex.c_extrapolation.level_changes_pct) == 2
    assert len(ex.levels) == 3
    hs = [r.settings.h_near_mm for r in ex.levels]
    assert hs[0] == pytest.approx(4 * hs[2], rel=1e-12, abs=0.0)
    assert hs[1] == pytest.approx(2 * hs[2], rel=1e-12, abs=0.0)
    assert ex.box_check.settings == ex.levels[1].settings          # the 2h level's mesh, resolved
    assert ex.levels[2].settings.h_near_mm == pytest.approx(0.035 / 30, rel=1e-12,
                                                            abs=0.0)   # finest = 0.3a default
    assert ex.l_h_per_m[0, 0] == pytest.approx(mu_0 * epsilon_0 / ex.c0_f_per_m[0, 0], rel=1e-12, abs=0.0)
    assert ex.z0_ohm == pytest.approx(math.sqrt(ex.l_h_per_m[0, 0] / ex.c_f_per_m[0, 0]), rel=1e-12, abs=0.0)
    assert ex.eps_eff == pytest.approx(ex.c_f_per_m[0, 0] / ex.c0_f_per_m[0, 0], rel=1e-12, abs=0.0)
    assert ex.assumptions and isinstance(ex.warnings, tuple)


def test_two_levels_use_the_declared_order_and_give_no_reliable_estimate():
    """Two levels cannot measure the order (ruling (a)): the declared one is used, said so, and the result
    is never "within target"."""
    ex = extract(_finite_microstrip(DomainBox(-3.0, 3.0, -PLANE_T_MM, 3.0)),
                 control=ErrorControl(levels=2, declared_order=1.5))
    assert len(ex.levels) == 2
    for e in (ex.c_extrapolation, ex.c0_extrapolation):
        assert e.order_source == "declared" and e.order == 1.5 and e.measured_order is None
        assert not e.reliable and len(e.level_changes_pct) == 1
    assert any("declared" in a for a in ex.assumptions)
    assert not ex.estimate_reliable and not ex.within_target
    assert any("no reliable error estimate" in w for w in ex.warnings)
    assert ex.discretisation_error_pct >= _level_floor_pct(ex)


# ---- fix round 1: an estimate that cannot be trusted is never "within target" (review I1, I2) -----------


#: The review's probe: on this mesh the three levels of a w 0.6 Cohn stripline give the same C, Z0 is 26 %
#: off, and the error control used to report 0 % "within target".
UNRESOLVED_MESH = MeshSettings(h_near_mm=0.2, grading=0.8)


@pytest.mark.parametrize("levels", (3, 2))
def test_levels_giving_the_same_matrices_are_no_reliable_estimate(levels):
    ex = extract(_cohn_single(0.6), UNRESOLVED_MESH, ErrorControl(levels=levels))
    true_pct = 100 * abs(_rel(ex.z0_ohm, cf.cohn_stripline_z0_ohm(0.6, STRIPLINE_B_MM, STRIPLINE_ER)))
    print(f"unresolved mesh, {levels} levels: nodes {[r.mesh.nodes for r in ex.levels]}, estimate "
          f"{ex.error_estimate_pct:.3g} %, true {true_pct:.3g} %, warnings {ex.warnings}")
    assert true_pct > 10                                  # the case really is wrong
    assert not ex.estimate_reliable and not ex.within_target
    assert any("no reliable error estimate" in w for w in ex.warnings)
    assert any("same" in w for w in ex.warnings)          # the identical levels are named


@pytest.mark.parametrize("case", loo.RECTANGLE_EXTRA, ids=lambda c: c.case_id)
def test_coarse_lordoftheohms_in5_is_not_within_a_1_percent_target(case):
    """The review's probe: V1 In5 on h_near 0.04 mm, grading 0.6 (its two coarse levels are one mesh) is
    6.8 % (SE) / 8.2 % (Zdiff) off its validated value; it must not pass a 1 % target."""
    ex = extract(_loo_section(case), MeshSettings(h_near_mm=0.04, grading=0.6),
                 ErrorControl(target_error_pct=1.0))
    z = ex.z0_ohm if case.quantity == "z0" else ex.pair.z_diff_ohm
    true_pct = 100 * abs(_rel(z, case.z_ohm))
    print(f"{case.case_id} coarse: {z:.4f} vs {case.z_ohm} ({true_pct:.3g} %), estimate "
          f"{ex.error_estimate_pct:.3g} %, reliable {ex.estimate_reliable}, warnings {ex.warnings}")
    assert true_pct > 1.0
    assert not ex.within_target


def test_error_estimate_is_honest_on_a_coarse_cohn_mesh():
    """The honest-estimate gate on a coarser mesh where it can fail: h_near = w/30, the segment default
    before Task 0.3b (a stated rule, not a pick among trials). Every case must reach the measured branch
    (else the check is vacuous), and error_estimate_pct ≥ 0.5 × the true error of every Z0."""
    cases = [(f"single w {w}", _cohn_single(w), w) for w in COHN_SINGLE]
    cases += [(f"pair s {s}", _cohn_pair(s), 0.2) for s in COHN_PAIR]
    for label, sec, w in cases:
        ex = extract(sec, MeshSettings(h_near_mm=w / 30))
        for e in (ex.c_extrapolation, ex.c0_extrapolation):
            assert e.order_source == "measured" and e.reliable, label
        if ex.pair is None:
            pairs = ((ex.z0_ohm, cf.cohn_stripline_z0_ohm(w, STRIPLINE_B_MM, STRIPLINE_ER)),)
        else:
            s = float(label.split()[-1])
            ref = cf.cohn_coupled_stripline(0.2, s, STRIPLINE_B_MM, STRIPLINE_ER)
            pairs = ((ex.pair.z_even_ohm, ref.z_even_ohm), (ex.pair.z_odd_ohm, ref.z_odd_ohm))
        for z, exact in pairs:
            true_pct = 100 * abs(_rel(z, exact))
            print(f"{label} (h_near w/30): estimate {ex.error_estimate_pct:.4f} % vs true {true_pct:.4f} %, "
                  f"orders {ex.c_extrapolation.measured_order:.3f}/{ex.c0_extrapolation.measured_order:.3f}")
            assert ex.error_estimate_pct >= 0.5 * true_pct, label


@pytest.mark.parametrize("label", ("cohn single w 0.2", "microstrip pair"))
def test_measured_order_uses_the_richardson_correction(label):
    """Ruling (b) narrowed: an order measured on three distinct levels and used unclipped gives the
    Richardson correction, with no level floor."""
    sec = {"cohn single w 0.2": _cohn_single(0.2),
           "microstrip pair": _open_microstrip((("P", -0.45, -0.15), ("N", 0.15, 0.45)))}[label]
    ex = extract(sec)
    for e in (ex.c_extrapolation, ex.c0_extrapolation):
        assert e.reliable and e.order == e.measured_order
    richardson_pct = 0.5 * (ex.c_extrapolation.correction_pct + ex.c0_extrapolation.correction_pct)
    assert ex.discretisation_error_pct == pytest.approx(richardson_pct, rel=1e-12, abs=0.0)
    assert discretisation_error_pct(ex.c_extrapolation, ex.c0_extrapolation) == ex.discretisation_error_pct


def test_untrusted_orders_are_floored_by_the_level_changes():
    """Ruling (b) narrowed: an order not measured (two levels, identical or non-monotone levels) or
    measured and clipped (at 0.5 or 2) gives max(correction, max level change), per matrix."""
    trusted = richardson([np.array([[1.0 + 0.1 * h ** 1.5]]) for h in (4.0, 2.0, 1.0)])[1]
    cases = {"clipped at 2": [1.0, 1.2, 1.2001], "non-monotone": [1.0, 1.2, 1.1999],
             "floored at 0.5": [1.0 + 0.1 * h ** 0.3 for h in (4.0, 2.0, 1.0)], "two levels": [1.0, 1.2]}
    for label, vals in cases.items():
        info = richardson([np.array([[v]]) for v in vals])[1]
        floored = max(info.correction_pct, max(info.level_changes_pct))
        print(f"{label}: correction {info.correction_pct:.4g} %, level floor "
              f"{max(info.level_changes_pct):.4g} %")
        assert discretisation_error_pct(info, info) == pytest.approx(floored, rel=1e-12, abs=0.0), label
        assert discretisation_error_pct(info, trusted) == pytest.approx(
            0.5 * (floored + trusted.correction_pct), rel=1e-12, abs=0.0), label
    assert discretisation_error_pct(trusted, trusted) == pytest.approx(trusted.correction_pct, rel=1e-12,
                                                                       abs=0.0)


def _over_narrow_plane(height_mm: float, clearance_mm: float, eps_r: Optional[float],
                       plane_w_mm: float = 1.0) -> CrossSection:
    """A weakly referenced line: a 0.2 × 0.035 mm trace height_mm above a plane only plane_w_mm wide
    (0.035 mm thick), on a substrate of eps_r filling 0…height_mm (None: air), the box clearance_mm from
    the copper on every side. The plane does not reach the box walls: the box takes a share of the return
    charge that decays far slower than a dipole's (the review's I2)."""
    a = plane_w_mm / 2
    plane = Conductor("GND", "reference", (PolygonShape.rectangle(-a, a, -PLANE_T_MM, 0.0),))
    trace = Conductor("S", "signal", (PolygonShape.rectangle(-0.1, 0.1, height_mm, height_mm + 0.035),))
    bands = () if eps_r is None else (DielectricBand(0.0, height_mm, eps_r),)
    r = clearance_mm
    return CrossSection((plane, trace), bands,
                        DomainBox(-a - r, a + r, -PLANE_T_MM - r, height_mm + 0.035 + r))


#: The review's two probes, in this file's geometry: the 1 mm trace on a substrate in a 3 mm clearance, and
#: the 2 mm trace in air at 24 mm, the first clearance of the doubling sequence 3, 6, 12, 24 mm where the
#: box takes less than half of its return charge (below, it is "no reference").
WEAK_REFERENCE_CASES = ((1.0, 3.0, 4.3), (2.0, 24.0, None))


@pytest.mark.parametrize("height_mm, clearance_mm, eps_r", WEAK_REFERENCE_CASES)
def test_weak_reference_gets_a_second_doubling_and_no_reliable_estimate(height_mm, clearance_mm, eps_r):
    ex = extract(_over_narrow_plane(height_mm, clearance_mm, eps_r))
    d = ex.domain
    print(f"narrow plane, trace {height_mm} mm above, clearance {clearance_mm} mm, εr {eps_r}: Z0 "
          f"{ex.z0_ohm}, "
          f"box share {d.box_charge_share}, deltas {ex.box_delta_pct:.3g} / {d.delta_2_pct} %, ratio "
          f"{d.decay_ratio}, estimate {ex.error_estimate_pct:.3g} %, {ex.timing_s['total_s']:.3f} s")
    assert ex.no_reference == ()                          # a reference exists: the box takes under half
    assert d.box_2 is not None and ex.box_check_2 is not None and d.delta_2_pct > 0
    assert d.decay_ratio >= 0.5 and d.weak_reference
    assert not ex.estimate_reliable and not ex.within_target
    assert ex.z0_ohm is not None                          # the value is still returned, with the warning
    assert any("weak reference" in w for w in ex.warnings)


def test_trace_far_above_a_narrow_plane_in_a_small_box_is_no_reference():
    ex = extract(_over_narrow_plane(2.0, 3.0, None))
    assert ex.domain.box_charge_share[0] > 0.5
    assert ex.no_reference == ("S",) and ex.z0_ohm is None and not ex.within_target


def test_second_doubling_on_a_dipole_line_measures_its_decay():
    """A microstrip pair over a full plane in a ±3 mm box: the first doubling changes C0 above the target,
    so the box is doubled again; the far field is a dipole's, the measured decay ratio near ¼, and the
    truncation is the measured changes plus their geometric tail, δ1 + δ2 / (1 − r)."""
    box = DomainBox(-3.0, 3.0, -PLANE_T_MM, 3.0)
    plane = Conductor("GND", "reference", (PolygonShape.rectangle(-3.0, 3.0, -PLANE_T_MM, 0.0),))
    pair = CrossSection((plane, Conductor("A", "signal", (PolygonShape.rectangle(-0.35, -0.05, 0.2, 0.235),)),
                         Conductor("B", "signal", (PolygonShape.rectangle(0.05, 0.35, 0.2, 0.235),))),
                        (DielectricBand(0.0, 0.2, 4.3),), box)
    ex = extract(pair)
    d = ex.domain
    print(f"microstrip pair ±3 mm: deltas {ex.box_delta_pct:.4f} / {d.delta_2_pct:.4f} %, ratio "
          f"{d.decay_ratio:.3f}, truncation {ex.truncation_error_pct:.4f} %")
    assert max(d.delta_c_pct, d.delta_c0_pct) > ex.target_error_pct
    assert d.box_2 is not None and not d.weak_reference and ex.estimate_reliable
    assert 0.1 <= d.decay_ratio <= 0.4
    r = d.decay_ratio
    assert r == pytest.approx(d.delta_2_pct / ex.box_delta_pct, rel=1e-12, abs=0.0)
    assert ex.truncation_error_pct == pytest.approx(ex.box_delta_pct + d.delta_2_pct / (1 - r), rel=1e-12,
                                                    abs=0.0)


def test_coarse_symmetric_pair_keeps_its_modes():
    """The pair's symmetry tolerance is the mesh error, not the user's target (review M3): a symmetric
    Cohn pair on a coarse mesh keeps its even/odd modes."""
    ex = extract(_cohn_pair(0.4), MeshSettings(h_near_mm=0.05))
    print("coarse Cohn pair s 0.4: asymmetry", None if ex.pair is None else ex.pair.asymmetry_rel,
          "discretisation", ex.discretisation_error_pct)
    assert ex.pair is not None


@pytest.mark.parametrize("target_pct", (10.0, 15.0, 30.0))
def test_isolated_trace_is_no_reference_whatever_the_target(target_pct):
    """The no-reference rule does not depend on the user's target (review M5), and a no-reference result is
    never reliable nor within target (re-review N2): a large box, loose targets."""
    trace = Conductor("S", "signal", (PolygonShape.rectangle(-0.1, 0.1, 0.2, 0.235),))
    box = DomainBox(-100.0, 100.0, -100.0, 100.0)
    section = CrossSection((trace,), (DielectricBand(0.0, 0.2, 4.3),), box)
    ex = extract(section, control=ErrorControl(target_error_pct=target_pct))
    assert ex.no_reference == ("S",) and ex.z0_ohm is None
    assert not ex.estimate_reliable and not ex.within_target


def test_levels_that_barely_refine_are_not_reliable():
    """Re-review N1: on this mesh a ×2 finer size field adds only ~10 % nodes (1279 / 1413 / 1581) and the
    elements where the field is (the thin slab, held by the geometry) barely shrink: the level changes are
    re-meshing, not convergence, and the "measured" order near 2 is noise. A field-energy-weighted edge
    shrinking by less than MAX_FIELD_EDGE_RATIO (1/√2) on the finest pair makes the order untrusted (re-
    review 2 NB1: the measure replaces the node count): not reliable, the level floor applied, the levels
    named."""
    case = next(c for c in loo.RECTANGLE_EXTRA if c.quantity == "z0")          # V1 In5 SE 0.135
    ex = extract(_loo_section(case), MeshSettings(h_near_mm=0.005, grading=0.6))
    nodes = [r.mesh.nodes for r in ex.levels]
    edges = [r.mesh.field_edge_mm for r in ex.levels]
    print(f"barely refining levels: nodes {nodes}, field edges {edges}, orders "
          f"{ex.c_extrapolation.measured_order}/{ex.c0_extrapolation.measured_order}, estimate "
          f"{ex.error_estimate_pct:.3g} %, Z0 {ex.z0_ohm:.4f} vs LoO {case.z_ohm}")
    assert edges[-1] > MAX_FIELD_EDGE_RATIO * edges[-2]
    assert not ex.estimate_reliable and not ex.within_target
    assert not ex.c_extrapolation.reliable and not ex.c0_extrapolation.reliable
    assert ex.discretisation_error_pct >= _level_floor_pct(ex) * (1 - 1e-12)
    assert any("levels 2 and 3" in w and "barely refines" in w for w in ex.warnings)


def test_weak_reference_under_a_loose_target_is_still_weak():
    """Re-review R1: the second doubling does not depend on the user's target. The review's case: a 1 mm
    air trace over a 1 mm plane, 12 mm clearance, a 5 % target (it used to be "within target")."""
    ex = extract(_over_narrow_plane(1.0, 12.0, None), control=ErrorControl(target_error_pct=5.0))
    print(f"weak reference, 5 % target: estimate {ex.error_estimate_pct:.3g} %, ratio "
          f"{ex.domain.decay_ratio}")
    assert ex.no_reference == () and ex.domain.weak_reference
    assert not ex.estimate_reliable and not ex.within_target
    assert any("weak reference" in w for w in ex.warnings)


#: Re-review 2 C1: a 0.5 mm reference, εr 4.3, h 0.05 mm, 96 mm clearance. The first box change sits
#: under the 0.05 % trigger, but the tail is logarithmic (≥ 0.184 % measured to 6.1 m, about 0.47 % by
#: a 1/ln R fit): the reviewer's finer mesh (h_near 0.0006, grading 0.05) and the defaults.
NARROW_REFERENCE_MESHES = (MeshSettings(h_near_mm=0.0006, grading=0.05), None)


@pytest.mark.parametrize("settings", NARROW_REFERENCE_MESHES)
def test_narrow_reference_gets_a_second_doubling_under_the_trigger(settings):
    """Re-review 2 C1: no reference conductor reaches the box's side walls, so the second doubling runs
    whatever δ1; the log tail comes back weak (or at least not reliable), never "within target"."""
    ex = extract(_over_narrow_plane(0.05, 96.0, 4.3, plane_w_mm=0.5), settings)
    d = ex.domain
    print(f"0.5 mm reference at 96 mm ({settings}): δ1 {ex.box_delta_pct:.4g} %, δ2 {d.delta_2_pct} %, r "
          f"{d.decay_ratio}, estimate {ex.error_estimate_pct:.3g} %, reliable {ex.estimate_reliable}")
    if settings is not None:            # the reviewer's mesh: δ1 0.043 %, clearly under the trigger (at the
        assert ex.box_delta_pct < TRUNCATION_RESOLVED_PCT      # defaults 0.0475 %, too close to pin)
    assert d.box_2 is not None and ex.box_check_2 is not None
    assert d.decay_resolved                         # δ1 + δ2 ≈ 0.08 %: r is judged (round 3b) ...
    assert d.weak_reference and not ex.estimate_reliable    # ... and the log tail is weak
    assert not ex.within_target


def _short_plane_stripline() -> CrossSection:
    """The Cohn stripline (w 0.1) whose planes stop 0.5 mm short of the side walls, the box 0.5 mm above
    and below them: no reference reaches a side wall, but the planes hold the field (it decays as
    exp(−πx/b) along them), so both box changes are noise."""
    b, x, t = STRIPLINE_B_MM, STRIPLINE_HALF_WIDTH_MM, PLANE_T_MM
    planes = Conductor("GND", "reference", (PolygonShape.rectangle(-x + 0.5, x - 0.5, -t, 0.0),
                                            PolygonShape.rectangle(-x + 0.5, x - 0.5, b, b + t)))
    strip = Conductor("S", "signal", (SegmentShape((-0.05, b / 2), (0.05, b / 2)),))
    return CrossSection((planes, strip), (DielectricBand(0.0, b, STRIPLINE_ER),),
                        DomainBox(-x, x, -t - 0.5, b + t + 0.5))


def _short_plane_microstrip() -> CrossSection:
    """w 0.30, h 0.20, t 0.035 mm, εr 4.3, the plane 1 mm short of the side walls, 12 mm clearance on the
    sides and the top, the box 1 mm below the plane."""
    x = 0.15 + 12.0
    plane = Conductor("GND", "reference", (PolygonShape.rectangle(-x + 1.0, x - 1.0, -PLANE_T_MM, 0.0),))
    trace = Conductor("S", "signal", (PolygonShape.rectangle(-0.15, 0.15, 0.2, 0.235),))
    return CrossSection((plane, trace), (DielectricBand(0.0, 0.2, 4.3),),
                        DomainBox(-x, x, -PLANE_T_MM - 1.0, 0.235 + 12.0))


@pytest.mark.parametrize("build", (_short_plane_stripline, _short_plane_microstrip))
def test_noise_level_box_changes_do_not_judge_the_decay(build):
    """Round 3b ruling: the geometric rule runs a second doubling here, but δ1 + δ2 is under
    TRUNCATION_RESOLVED_PCT: r is noise (round 3 measured r 5·10³ and 1.2 on these two, flagged weak), so it
    is not judged, and the dipole tail δ1 + 4/3·δ2 applies: no weak reference."""
    ex = extract(build())
    d = ex.domain
    print(f"{build.__name__}: δ1 {ex.box_delta_pct:.3g} %, δ2 {d.delta_2_pct} %, r {d.decay_ratio}, estimate "
          f"{ex.error_estimate_pct:.3g} %")
    assert d.box_2 is not None
    assert ex.box_delta_pct + d.delta_2_pct <= TRUNCATION_RESOLVED_PCT
    assert d.decay_resolved is False and not d.weak_reference
    assert ex.truncation_error_pct == pytest.approx(ex.box_delta_pct + d.delta_2_pct * 4 / 3, rel=1e-12,
                                                    abs=0.0)
    assert ex.estimate_reliable and ex.within_target
    assert not any("weak reference" in w for w in ex.warnings)
    assert any("not judged" in a for a in ex.assumptions)


MASK_ER = 3.5           # a solder mask's εr (LPI masks: about 3.3-4.0); the guard does not depend on it


def _masked_microstrip(mask_mm: float, clearance_mm: float, h_mm: float = 0.2, w_mm: float = 0.3,
                       s_mm: Optional[float] = None) -> CrossSection:
    """A w_mm × 0.035 mm trace (a pair at spacing s_mm when given) on a substrate h_mm thick (εr 4.3) over
    a plane filling the box's width; a flat mask band mask_mm thick (0: none) on the substrate across the
    whole box; the box clearance_mm from the copper on the sides and the top (re-review 2 NB1's cuts)."""
    t = 0.035
    strips = ((("S", -w_mm / 2, w_mm / 2),) if s_mm is None else
              (("P", -s_mm / 2 - w_mm, -s_mm / 2), ("N", s_mm / 2, s_mm / 2 + w_mm)))
    x = max(abs(v) for _, x0, x1 in strips for v in (x0, x1)) + clearance_mm
    plane = Conductor("GND", "reference", (PolygonShape.rectangle(-x, x, -t, 0.0),))
    signals = tuple(Conductor(n, "signal", (PolygonShape.rectangle(x0, x1, h_mm, h_mm + t),))
                    for n, x0, x1 in strips)
    bands = (DielectricBand(0.0, h_mm, 4.3),) + ((DielectricBand(h_mm, h_mm + mask_mm, MASK_ER),)
                                                 if mask_mm else ())
    return CrossSection((plane,) + signals, bands, DomainBox(-x, x, -t, h_mm + t + clearance_mm))


#: Re-review 2 NB1: thin bands across the whole box (a mask, a thin substrate) hold nodes that never
#: refine, so the node count grows by less than ×2 on the finest pair (×1.65-1.99) while the field region
#: refines ×4: (mask, clearance, h, w, pair spacing). The 0.005 mm mask is at 12 mm (δ1 0.014 %), not the
#: reviewer's 6 mm: there δ1 is 0.0515 %, on the 0.05 % trigger, where r is noise (NB2; round 3b ruling).
THIN_BAND_CASES = ((0.01, 12.0, 0.2, 0.3, None), (0.005, 12.0, 0.2, 0.3, None), (0.025, 24.0, 0.2, 0.3, None),
                   (0.01, 24.0, 0.2, 0.2, 0.1), (0.0, 48.0, 0.05, 0.1, None), (0.0, 48.0, 0.05, 0.2, None))


def _z_ohm(ex) -> tuple[float, ...]:
    return (ex.z0_ohm,) if ex.z0_ohm is not None else (ex.pair.z_odd_ohm, ex.pair.z_even_ohm)


@pytest.mark.parametrize("mask_mm, clearance_mm, h_mm, w_mm, s_mm", THIN_BAND_CASES)
def test_thin_full_width_bands_do_not_make_default_meshes_unreliable(mask_mm, clearance_mm, h_mm, w_mm, s_mm):
    """Re-review 2 NB1: at the defaults these cuts are reliable and within target, and their true error is
    inside the estimate. The truth: the same section (same box, so the truncation cancels) re-extracted
    with h_near half the finest level's and grading 0.05 (the reviewer's rule); its own estimate is added
    to the measured difference, so the check holds whatever the reference's own error."""
    section = _masked_microstrip(mask_mm, clearance_mm, h_mm, w_mm, s_mm)
    ex = extract(section)
    fine = MeshSettings(h_near_mm=ex.levels[-1].settings.h_near_mm / 2, grading=0.05)
    ref = extract(section, fine)
    true_pct = max(100 * abs(a / b - 1) for a, b in zip(_z_ohm(ex), _z_ohm(ref)))
    nodes = [r.mesh.nodes for r in ex.levels]
    edges = [r.mesh.field_edge_mm for r in ex.levels]
    print(f"thin band {mask_mm} mm, h {h_mm}, w {w_mm}, s {s_mm}, {clearance_mm} mm: nodes {nodes}, field "
          f"edge ratio {edges[-1] / edges[-2]:.3f}, estimate {ex.error_estimate_pct:.3g} %, true "
          f"{true_pct:.3g} % (reference estimate {ref.error_estimate_pct:.3g} %)")
    assert ex.estimate_reliable and ex.within_target
    assert edges[-1] <= MAX_FIELD_EDGE_RATIO * edges[-2]
    assert ref.estimate_reliable
    assert true_pct + ref.error_estimate_pct <= ex.error_estimate_pct


def test_reference_segment_lying_along_a_wall_keeps_its_drawn_end():
    """Re-review N3: a segment lying along the box wall is not continued along the wall past its drawn end
    (only an end where the segment leaves the box through a wall is continued)."""
    trace = Conductor("S", "signal", (PolygonShape.rectangle(-0.15, 0.15, 0.2, 0.235),))
    for x0, x1 in ((-1.0, 1.0), (-5.0, 1.0)):
        plane = Conductor("GND", "reference", (SegmentShape((x0, 0.0), (x1, 0.0)),))
        sec = CrossSection((plane, trace), (DielectricBand(0.0, 0.2, 4.3),), DomainBox(-3.0, 3.0, 0.0, 3.0))
        big = enlarged(sec)
        gnd = next(c for c in big.conductors if c.name == "GND")
        lines = shapely.union_all([shapely.LineString([s.a_mm, s.b_mm]) for s in gnd.shapes])
        lo = max(x0, big.box.x0_mm)
        assert lines.bounds == pytest.approx((lo, 0.0, x1, 0.0), abs=1e-12), (x0, x1)


def test_noise_level_box_change_keeps_the_dipole_factor():
    """A stripline's walls decay exponentially: the first doubling's change is at the box check's noise
    (not above TRUNCATION_RESOLVED_PCT), so no second doubling runs, no decay is judged (a noise ratio
    could not tell a weak reference), and the dipole factor applies."""
    ex = _extract(_cohn_single(0.2))
    assert ex.box_delta_pct <= TRUNCATION_RESOLVED_PCT
    assert ex.domain.box_2 is None and ex.box_check_2 is None and ex.domain.decay_ratio is None
    assert not ex.domain.weak_reference and ex.estimate_reliable
    assert ex.truncation_error_pct == pytest.approx(ex.box_delta_pct / 0.75, rel=1e-12, abs=0.0)


def test_homogeneous_identity_survives_the_extrapolation():
    """One dielectric everywhere: C = εr·C0 on every mesh, so the extrapolated L·C = μ0ε0εr·I."""
    ex = _extract(_cohn_pair(0.2))
    lc = ex.l_h_per_m @ ex.c_f_per_m
    target = mu_0 * epsilon_0 * STRIPLINE_ER
    assert np.max(np.abs(lc - target * np.eye(2))) / target <= 1e-9
    assert ex.c_extrapolation.order == pytest.approx(ex.c0_extrapolation.order, rel=1e-9, abs=0.0)


def test_richardson_recovers_a_power_law_and_its_order():
    exact = np.array([[2.0, -0.5], [-0.5, 3.0]])
    a = np.array([[0.4, -0.1], [-0.1, 0.6]])
    vals = [exact + a * h ** 1.5 for h in (4.0, 2.0, 1.0)]
    ext, info = richardson(vals, declared_order=1.0)
    assert info.order_source == "measured"
    assert info.measured_order == pytest.approx(1.5, rel=1e-9, abs=0.0)
    assert info.order == pytest.approx(1.5, rel=1e-9, abs=0.0)
    assert np.max(np.abs(ext - exact)) <= 1e-9 * np.max(np.abs(exact))
    # the correction is the finest mesh's error, all modes: max |λ(ext − finest, ext)|
    assert info.correction_pct > 0 and not info.warnings


def test_richardson_order_outside_the_p1_range_is_clipped_with_a_warning():
    exact = np.array([[1.0]])
    vals = [exact + 0.1 * h ** 3.0 for h in (4.0, 2.0, 1.0)]
    _, info = richardson(vals, declared_order=1.0)
    assert info.measured_order == pytest.approx(3.0, rel=1e-9, abs=0.0)
    assert info.order == 2.0 and info.order_source == "measured"
    assert any("clipped" in w for w in info.warnings)


def test_richardson_order_below_one_is_used_not_raised():
    """Ruling (c): a measured order below the P1 range is kept (raising it would shrink the correction)."""
    exact = np.array([[1.0]])
    vals = [exact + 0.1 * h ** 0.7 for h in (4.0, 2.0, 1.0)]
    ext, info = richardson(vals, declared_order=1.0)
    assert info.order == pytest.approx(0.7, rel=1e-9, abs=0.0) and info.reliable
    assert ext[0, 0] == pytest.approx(1.0, rel=1e-9, abs=0.0)


def test_richardson_order_below_half_is_floored_and_not_reliable():
    exact = np.array([[1.0]])
    vals = [exact + 0.1 * h ** 0.3 for h in (4.0, 2.0, 1.0)]
    _, info = richardson(vals, declared_order=1.0)
    assert info.measured_order == pytest.approx(0.3, rel=1e-9, abs=0.0)
    assert info.order == 0.5                 # exact: the floor itself, assigned (a constant, no arithmetic)
    assert not info.reliable
    assert any("no reliable error estimate" in w for w in info.warnings)


def test_richardson_identical_levels_are_not_reliable():
    vals = [np.array([[1.0]]), np.array([[1.0]]), np.array([[1.0]])]
    _, info = richardson(vals, declared_order=1.0)
    assert not info.reliable and info.order_source == "declared"
    assert info.level_changes_pct == (0.0, 0.0)
    assert any("same" in w for w in info.warnings)


def test_richardson_non_monotone_levels_fall_back_to_the_declared_order():
    vals = [np.array([[1.0]]), np.array([[1.2]]), np.array([[1.1]])]
    ext, info = richardson(vals, declared_order=1.0)
    assert info.order_source == "declared" and info.order == 1.0 and info.measured_order is None
    assert not info.reliable
    assert ext[0, 0] == pytest.approx(1.1 + (1.1 - 1.2) / (2 ** 1.0 - 1), rel=1e-12, abs=0.0)
    assert any("declared" in w for w in info.warnings)
    assert info.level_changes_pct == pytest.approx((100 * 0.2 / 1.2, 100 * 0.1 / 1.1), rel=1e-12, abs=0.0)


def test_enlarged_box_doubles_the_clearance_and_continues_copper_and_bands_at_the_wall():
    """Copper drawn beyond the box keeps its drawn end (review M2): the plane drawn to ±5 mm stops there in
    the ±5.85 mm box; the band crossing the bottom wall is continued."""
    plane = Conductor("GND", "reference", (PolygonShape.rectangle(-5.0, 5.0, -0.035, 0.0),))  # wider
    island = Conductor("ISL", "reference", (PolygonShape.rectangle(1.0, 1.4, 0.2, 0.235),))   # inside
    trace = Conductor("S", "signal", (PolygonShape.rectangle(-0.15, 0.15, 0.2, 0.235),))
    bands = (DielectricBand(-1.0, -0.6, 3.0, name="below"),          # outside the box: dropped
             DielectricBand(-0.6, 0.2, 4.3, name="core"),            # crosses the bottom wall: continued
             DielectricBand(0.2, 0.3, 3.5, name="cover"))            # inside: unchanged
    sec = CrossSection((plane, island, trace), bands, DomainBox(-3.0, 3.0, -0.5, 3.0))
    big = enlarged(sec)
    b = big.box
    # clearance from the signal copper (x −0.15…0.15, z 0.2…0.235) doubled on every side
    assert (b.x0_mm, b.x1_mm) == pytest.approx((-5.85, 5.85), rel=1e-12, abs=0.0)
    assert (b.z0_mm, b.z1_mm) == pytest.approx((-1.2, 5.765), rel=1e-12, abs=0.0)
    by_name = {c.name: c for c in big.conductors}
    assert by_name["S"] == trace and by_name["ISL"] == island
    gnd = shapely.union_all([shapely.Polygon(s.exterior_mm) for s in by_name["GND"].shapes])
    assert gnd.bounds == pytest.approx((-5.0, -0.035, 5.0, 0.0), rel=1e-12, abs=0.0)
    assert gnd.area == pytest.approx(10.0 * 0.035, rel=1e-9, abs=0.0)
    names = {d.name: d for d in big.dielectrics}
    assert set(names) == {"core", "cover"}
    assert (names["core"].z0_mm, names["core"].z1_mm) == pytest.approx((-1.2, 0.2), rel=1e-12, abs=0.0)
    assert names["cover"] == bands[2]


def test_enlarged_box_continues_a_plane_at_the_bottom_wall_and_its_corners():
    box = DomainBox(-3.0, 3.0, -PLANE_T_MM, 3.0)
    big = enlarged(_finite_microstrip(box))
    gnd = shapely.union_all([shapely.Polygon(s.exterior_mm) for c in big.conductors if c.name == "GND"
                             for s in c.shapes])
    b = big.box
    assert gnd.bounds == pytest.approx((b.x0_mm, b.z0_mm, b.x1_mm, 0.0), rel=1e-12, abs=0.0)
    assert gnd.area == pytest.approx((b.x1_mm - b.x0_mm) * (0.0 - b.z0_mm), rel=1e-9,
                                     abs=0.0)   # no corner notch


def test_enlarged_box_continues_a_reference_segment_on_the_wall_along_itself():
    """A zero-thickness plane lying on the bottom wall, ending at both side walls, is continued along its
    own line to the new side walls (review M1: not diagonally to the new corners)."""
    plane = Conductor("GND", "reference", (SegmentShape((-3.0, 0.0), (3.0, 0.0)),))
    trace = Conductor("S", "signal", (PolygonShape.rectangle(-0.15, 0.15, 0.2, 0.235),))
    sec = CrossSection((plane, trace), (DielectricBand(0.0, 0.2, 4.3),), DomainBox(-3.0, 3.0, 0.0, 3.0))
    big = enlarged(sec)
    b = big.box
    gnd = next(c for c in big.conductors if c.name == "GND")
    lines = shapely.union_all([shapely.LineString([s.a_mm, s.b_mm]) for s in gnd.shapes])
    assert lines.bounds == pytest.approx((b.x0_mm, 0.0, b.x1_mm, 0.0), abs=1e-12)
    assert lines.length == pytest.approx(b.x1_mm - b.x0_mm, rel=1e-12, abs=0.0)


def _held_beside_a_short_plane(prefix: str) -> CrossSection:
    """The short-plane microstrip (its plane stops 1 mm short of both side walls) with a neighbour's copper
    on the line's layer from x = 8 mm to the right wall: copper the extractor holds at 0 V because the
    window cuts it (named ``held:…``), or the same copper as a true reference."""
    sec = _short_plane_microstrip()
    agg = Conductor(f"{prefix}AGG", "reference", (PolygonShape.rectangle(8.0, sec.box.x1_mm, 0.2, 0.235),))
    return CrossSection(sec.conductors + (agg,), sec.dielectrics, sec.box)


def test_held_copper_is_no_reference_reaching_a_wall_and_is_not_continued():
    """M1 review A, M6: copper held at 0 V at the window's edge (a neighbour cut there) reaches a side wall
    only because the window cuts it: it is not taken as a reference reaching the wall (the second
    doubling still runs: no true reference reaches a side wall), and the box check does not continue it
    to the new walls as if it were a plane; the same copper as a reference is continued."""
    from coppernicus.engine.si import xsection_accuracy as xa

    held = _held_beside_a_short_plane(xa.HELD_PREFIX)
    big = enlarged(held)
    by_name = {c.name: c for c in big.conductors}
    assert by_name[f"{xa.HELD_PREFIX}AGG"] == held.conductors[-1]
    plane = enlarged(_held_beside_a_short_plane("reference:"))
    agg = next(c for c in plane.conductors if c.name == "reference:AGG")
    assert shapely.union_all([shapely.Polygon(s.exterior_mm) for s in agg.shapes]).bounds[2] == \
        pytest.approx(plane.box.x1_mm, rel=1e-12, abs=0.0)
    ex = extract(held)
    assert ex.domain.box_2 is not None and ex.box_check_2 is not None


def test_pair_modes_need_a_symmetric_pair():
    c = np.array([[1.0e-10, -2.0e-11], [-2.0e-11, 1.0e-10]])
    c0 = c / 3.0
    modes = pair_modes(c, c0, max_asymmetry_rel=1e-3)
    assert modes.z_diff_ohm == pytest.approx(2 * modes.z_odd_ohm, rel=1e-12, abs=0.0)
    assert modes.z_common_ohm == pytest.approx(modes.z_even_ohm / 2, rel=1e-12, abs=0.0)
    assert modes.eps_eff_even == pytest.approx(3.0, rel=1e-12, abs=0.0)
    assert modes.eps_eff_odd == pytest.approx(3.0, rel=1e-12, abs=0.0)
    l_odd = mu_0 * epsilon_0 / (c0[0, 0] - c0[0, 1])
    assert modes.z_odd_ohm == pytest.approx(math.sqrt(l_odd / (c[0, 0] - c[0, 1])), rel=1e-12, abs=0.0)
    skew = c.copy()
    skew[1, 1] *= 1.01
    assert pair_modes(skew, c0, max_asymmetry_rel=1e-3) is None


def test_extraction_timing_and_its_parts():
    """Time per extracted section with error control (3 levels + the box check), at the defaults:
    a single microstrip and a microstrip pair (w 0.30, s 0.10, h 0.20, t 0.035 mm, box ±3 mm). The times
    are recorded for the M0 benchmark (printed, not judged against a wall clock); asserted: the parts add
    up, and the pair's box, too tight for the target, is reported so (review M6)."""
    box = DomainBox(-3.0, 3.0, -PLANE_T_MM, 3.0)
    single = extract(_finite_microstrip(box))
    plane = Conductor("GND", "reference", (PolygonShape.rectangle(-3.0, 3.0, -PLANE_T_MM, 0.0),))
    pair = CrossSection((plane, Conductor("A", "signal", (PolygonShape.rectangle(-0.35, -0.05, 0.2, 0.235),)),
                         Conductor("B", "signal", (PolygonShape.rectangle(0.05, 0.35, 0.2, 0.235),))),
                        (DielectricBand(0.0, 0.2, 4.3),), box)
    double = extract(pair)
    for label, ex in (("single", single), ("pair", double)):
        print(f"{label}: {ex.timing_s} nodes per level {[r.mesh.nodes for r in ex.levels]} box check "
              f"{ex.box_check.mesh.nodes}; estimate {ex.error_estimate_pct:.4f} %")
        t = ex.timing_s
        assert 0 < t["levels_s"] + t["box_check_s"] <= t["total_s"]
    assert BOX_NAME in double.levels[-1].reference_names
    assert double.domain.box_2 is not None                 # its first doubling exceeded the target
    assert double.truncation_error_pct > double.target_error_pct and not double.within_target
    assert any("exceeds the target" in w for w in double.warnings)
