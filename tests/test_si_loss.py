"""Task 2.8 gates: the line's DC resistance and the D5 loss estimate, ``coppernicus.engine.si.loss``.

Gates (owner-approved numbers, plan Task 2.8):
- R_dc of a rectangle = rho / (w t) to 1e-9 relative (exact by construction: the area of the
  signal conductor's polygon).
"""

from __future__ import annotations

import math

import pytest

from coppernicus.engine.si import loss
from coppernicus.engine.si.xsection import (
    Conductor,
    CrossSection,
    DielectricBand,
    DomainBox,
    PolygonShape,
    SegmentShape,
)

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
