"""The line's losses: its DC resistance per unit length (spec A2, D5 REVISED).

R_dc (spec A2: R = diag(ρ(T)/A), DC). A uniform conductor of cross-section area A and resistivity ρ
carries a uniform current density at DC, so its resistance per unit length is ρ/A (Ohm's law for a
prism). Here A is the copper area of the line in the cut: the first signal conductor of a
:class:`~coppernicus.engine.si.xsection.CrossSection` (row 0 of the matrices; both cut builders,
:meth:`coppernicus.engine.si.sections.Cut.cross_section` and
:func:`coppernicus.engine.si.extract.cut_cross_section`, put the line there), its polygons unioned and
their holes subtracted, so an etched trapezoid (Task 1.5) counts with its etched area. ρ is the
caller's, normally ``SiStackup.copper_resistivity_at(T)`` (Task 1.1). Declared (spec A2): the return
path's resistance is neglected; the transient carries R_dc as lumped series resistors on lossless
lines (Task 2.1) and no shunt G (D5 REVISED).
"""

from __future__ import annotations

import math
import numbers

import shapely

from coppernicus.engine.si.xsection import ROLE_SIGNAL, CrossSection, PolygonShape, SegmentShape

#: mm² → m².
_MM2_TO_M2 = 1e-6

#: Declared with every R_dc (spec A2).
R_DC_ASSUMPTION = ("R_dc = ρ(T)/A of the line's copper area in the cut (uniform DC current density; the "
                   "etched shape when the cut is etched); the return path's resistance is neglected "
                   "(spec A2)")


def _line(section: CrossSection):
    """The line: the first signal conductor (matrix row 0)."""
    for c in section.conductors:
        if c.role == ROLE_SIGNAL:
            return c
    raise ValueError("the cross-section has no signal conductor: no line to take R_dc of")


def line_area_mm2(section: CrossSection) -> float:
    """The copper area (mm²) of the line (the first signal conductor): its polygons unioned, holes
    subtracted. Raises ValueError when it holds zero-thickness copper (a segment has no area)."""
    if not isinstance(section, CrossSection):
        raise TypeError(f"expected a CrossSection (xsection), not {type(section).__name__}: for a "
                        "sections.Cut use extract.cut_cross_section(cut, settings).section")
    line = _line(section)
    if any(isinstance(s, SegmentShape) for s in line.shapes):
        raise ValueError(f"the line {line.name!r} holds zero-thickness copper (a segment): it has no copper "
                         "area, so no DC resistance per unit length; give it a thickness")
    polys = [shapely.Polygon(s.exterior_mm, list(s.holes_mm)) for s in line.shapes
             if isinstance(s, PolygonShape)]
    area = float(shapely.union_all(polys).area) if polys else 0.0
    if not area > 0.0:
        raise ValueError(f"the line {line.name!r} has no copper area")
    return area


def r_dc_ohm_per_m(section: CrossSection, rho_ohm_m: float) -> float:
    """The line's DC resistance per unit length (ohm/m): ``rho_ohm_m`` / A, A the copper area of the
    line (the first signal conductor of ``section``, see :func:`line_area_mm2`) in m². ``section`` is
    a :class:`~coppernicus.engine.si.xsection.CrossSection`: for a :class:`sections.Cut` pass
    ``extract.cut_cross_section(cut, settings).section`` (the etched shape). ``rho_ohm_m``: the
    copper resistivity at the board temperature (``SiStackup.copper_resistivity_at``).

    Raises ValueError for a resistivity that is not finite and positive, a line with zero-thickness
    copper or no copper area; TypeError when ``section`` is not a CrossSection."""
    if not (isinstance(rho_ohm_m, numbers.Real) and math.isfinite(rho_ohm_m) and rho_ohm_m > 0):
        raise ValueError(f"rho_ohm_m must be finite and > 0, not {rho_ohm_m!r}")
    return float(rho_ohm_m) / (line_area_mm2(section) * _MM2_TO_M2)
