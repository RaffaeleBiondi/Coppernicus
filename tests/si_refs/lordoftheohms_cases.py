"""Finite-thickness reference cases from LordOfTheOhms' validation table (docs/validation.md of
the LordOfTheOhms impedance calculator, MIT), each cited by its validation-row id, with the
geometry, the value LordOfTheOhms validated, its stated reference and its convergence evidence.

What these numbers are. LordOfTheOhms solves the quasi-static 2-D problem with a
finite-volume field solver on a graded grid, Richardson-extrapolated between two mesh levels
(order 1.5 with copper, 1.35 for trapezoids). For finite-thickness copper its validation table
has no closed-form reference: these values are validated by the solver's T = 0 checks against
exact references (rows V3-V6, V9a, V11), by mesh convergence (rows V1c, V7: <= 0.012 %
between successive Richardson levels) and, for rows V1/V2, by regression against its original
page and legacy builder. They are NOT independent of LordOfTheOhms' own method; for the five
plain cases this module adds an independent second reference computed with the ported
finite-difference solver (``si_refs.fd``), recorded per case with how it was obtained.

Geometry convention (LordOfTheOhms'). Lengths in mm. x across the board, centred on the line
(single trace) or on the pair's axis; y up from the reference plane on the trace's BASE side
(the dielectric the trace sits on; for an inner layer whose base is the dielectric above, this
is the board's mirror image, which has the same impedance). Widths W, gaps S (edge to edge)
and coplanar gaps G are measured at the trace base. Traces and coplanar grounds are copper of
thickness T from y = trace_bottom_mm. Dielectric: horizontal bands (y0, y1, eps_r); the band
around the trace (the "fill", the cover-side dielectric) is listed explicitly; no band = air.
Coplanar grounds run from G beyond the outer trace edge to the domain's side walls.
- Trapezoid (``width_top_mm``): wide side on the base, top width W_top (S grows and G grows by
  the same inset upward). LordOfTheOhms solves it as 8 horizontal rectangular slices, slice k
  of half-width at its mid-height (a staircase); 8 vs 16 slices moves Z by <= 0.024 % (row V13).
- Solder mask (``mask``): conformal, thickness t_m and eps_r: a flat layer t_m thick on the bare
  substrate, plus a coat t_m thick on every exposed side and on the top of each trace and
  coplanar ground: each slice of the trace is grown by t_m on both sides and the top slice also
  by t_m upward (a rectangle: grown by t_m sideways and upward, square corners); a coplanar
  ground is coated from t_m before its edge, up to its top + t_m (LordOfTheOhms
  src/solver/problem.ts).
LordOfTheOhms' domain (its truncation is part of its numbers; useful when a solver of another
domain is compared at the 0.05 % level): stripline: planes at y = 0 and y = top_plane_mm, side
walls (zero flux) at x = +-(outer trace edge + 10 x the plane spacing, + G with coplanar
grounds). Microstrip: grounded far boundary at y = trace top + D, D = max(30 H, 6 W) (H = base
dielectric thickness; 30 H for every case here), zero-flux side walls at x = +-(outer trace edge
+ D, + G with coplanar grounds) (LordOfTheOhms src/solver/problem.ts). Its row V5 measures
doubling D as +0.025 ... +0.033 % on a T = 0 microstrip Z0.
Units: mm, ohm.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Band:
    """Horizontal dielectric band from y0_mm to y1_mm with relative permittivity eps_r."""

    y0_mm: float
    y1_mm: float
    eps_r: float


@dataclass(frozen=True)
class Mask:
    """Conformal solder mask: thickness (mm) and relative permittivity."""

    thickness_mm: float
    eps_r: float


@dataclass(frozen=True)
class FdReference:
    """Independent second reference from the ported finite-difference solver (si_refs.fd): the
    value, the grids (mm) and how it was extrapolated. For a "zdiff" case ``z_ohm`` is Zdiff
    (= 2 Z_odd) and ``eps_eff`` is the ODD-mode eps_eff; for a "z0" case both are the line's."""

    z_ohm: float
    eps_eff: float | None
    how: str


@dataclass(frozen=True)
class Case:
    """One LordOfTheOhms validated case. ``z_ohm`` is Z0 (``quantity`` "z0") for a single line or
    the differential impedance Zdiff = 2 Z_odd (``quantity`` "zdiff") for a pair."""

    case_id: str
    row: str                         # LordOfTheOhms validation row, e.g. "V7"
    name: str                        # the case's name in that row
    quantity: str                    # "z0" or "zdiff"
    z_ohm: float                     # the validated value
    width_mm: float                  # at the trace base
    thickness_mm: float
    trace_bottom_mm: float
    bands: tuple[Band, ...]
    top_plane_mm: float | None       # None: open (air) above
    gap_mm: float | None = None      # pair: edge-to-edge gap at the base
    coplanar_gap_mm: float | None = None
    width_top_mm: float | None = None  # trapezoid top width; None: rectangle
    mask: Mask | None = None
    eps_eff: float | None = None     # given only where exact (homogeneous) or validated
    level: str = ""                  # LordOfTheOhms mesh level of the value
    convergence: str = ""            # its mesh-convergence evidence
    reference: str = ""              # the row's stated reference
    status: str = "pass"             # the row's status
    fd: FdReference | None = None
    notes: str = ""

    @property
    def z_odd_ohm(self) -> float:
        """Odd-mode impedance of one line of a pair (ohm) = Zdiff / 2 (LordOfTheOhms' definition)."""
        if self.quantity != "zdiff":
            raise ValueError(f"{self.case_id} is a single line")
        return self.z_ohm / 2.0

    @property
    def base_height_mm(self) -> float:
        """H: distance from the base reference plane to the trace base (mm)."""
        return self.trace_bottom_mm

    def loo_domain(self) -> dict[str, float | str]:
        """LordOfTheOhms' computational domain for this case (mm): see the module docstring."""
        top = self.trace_bottom_mm + self.thickness_mm
        outer = (self.gap_mm / 2 + self.width_mm) if self.gap_mm else self.width_mm / 2
        if self.top_plane_mm is not None:
            return {"kind": "closed", "top_ground_y_mm": self.top_plane_mm,
                    "side_wall_x_mm": outer + (self.coplanar_gap_mm or 0.0) + 10 * self.top_plane_mm,
                    "side_wall": "zero flux"}
        d = max(30.0 * self.trace_bottom_mm, 6.0 * self.width_mm)
        return {"kind": "open", "top_ground_y_mm": top + d,
                "side_wall_x_mm": outer + d + (self.coplanar_gap_mm or 0.0), "side_wall": "zero flux"}


# --------------------------------------------------------------------------- geometries

# LordOfTheOhms tests/helpers/stackups.ts "innerB": 0.035 mm copper, trace on a 0.2 mm core
# (eps_r 3.9, its base, plane beyond), 0.14 mm prepreg (eps_r 3.9) to the other plane; homogeneous.
_INNER_B = dict(thickness_mm=0.035, trace_bottom_mm=0.2, top_plane_mm=0.375,
                bands=(Band(0.0, 0.2, 3.9), Band(0.2, 0.235, 3.9), Band(0.235, 0.375, 3.9)))
# LordOfTheOhms example stackup (src/model/example.ts), F.Cu: 0.035 mm copper on 0.12 mm prepreg
# 2116 (eps_r 4.17) over In1, air above; its mask is 0.01 mm, eps_r 3.3.
_FCU = dict(thickness_mm=0.035, trace_bottom_mm=0.12, top_plane_mm=None, bands=(Band(0.0, 0.12, 4.17),))
# tests/helpers/stackups.ts "outerB": 0.035 mm copper on 0.12 mm, eps_r 3.9, mask 0.01 mm / 3.3.
_OUTER_B = dict(thickness_mm=0.035, trace_bottom_mm=0.12, top_plane_mm=None, bands=(Band(0.0, 0.12, 3.9),))
# Example stackup In5: 0.018 mm copper; base = the 0.2 mm core 7628 below (eps_r 4.35) to In6;
# trace layer filled with, and covered by, the 0.14 mm prepreg 2x1080 (eps_r 3.93) up to In4.
_IN5 = dict(thickness_mm=0.018, trace_bottom_mm=0.2, top_plane_mm=0.358,
            bands=(Band(0.0, 0.2, 4.35), Band(0.2, 0.218, 3.93), Band(0.218, 0.358, 3.93)))

_V7_REF = "self (mesh convergence), row V7"
_V7_LEVEL = "rich(2,4): Richardson of mesh levels 2 and 4, order 1.5 (1.35 for trapezoids)"
_V2_REF = ("legacy builder identity, row V2 (<= 1e-9); converged per row V7 (same topologies: "
           "rich(1,2) vs rich(2,4) within 0.012 %)")
_V2_LEVEL = "q 1 = rich(1,2): Richardson of mesh levels 1 and 2, order 1.5"
_V1_LEVEL = "q 2 = rich(2,4), order 1.5"
_MASK_33 = Mask(0.01, 3.3)


def _fd_fcu(raw: str, order: str, box: str, dom2: str) -> str:
    return ("ported FD (si_refs.fd.layered_line) on this geometry in a box of half width 1.5 mm and "
            f"height 1.5 mm, top grounded: d 0.005 / 0.0025 / 0.00125 mm: {raw}, observed order {order}; "
            f"times the ratio LordOfTheOhms' domain / 1.5 mm box measured at d 0.005 ({box}); {dom2}. "
            "Computed once (about 45 s and 4-7 GB per case), not re-run by the tests. Estimated "
            "uncertainty +-0.15 % (extrapolation step ~0.1 %, box ratio from one grid)")


# ------------------------------------------------------------------- the five plain cases

FINITE_THICKNESS: tuple[Case, ...] = (
    Case(case_id="V7/inner SE 0.125", row="V7", name="inner SE 0.125", quantity="z0", z_ohm=50.105,
         width_mm=0.125, eps_eff=3.9, level=_V7_LEVEL,
         convergence="rich(1,2) 50.107, rich(2,4) 50.105 (+0.004 %)", reference=_V7_REF,
         fd=FdReference(50.1057, 3.9,
                        "layered_line, half width 1.0 mm, d 0.0025 / 0.00125 / 0.000625 mm: "
                        "50.0291 / 50.0752 / 50.0936, observed order 1.33 (test_si_refs re-runs it)"),
         notes="homogeneous stripline: eps_eff = 3.9 exactly", **_INNER_B),
    Case(case_id="V7/inner diff 0.125/0.2", row="V7", name="inner diff 0.125/0.2", quantity="zdiff",
         z_ohm=91.150, width_mm=0.125, gap_mm=0.2, eps_eff=3.9, level=_V7_LEVEL,
         convergence="rich(1,2) 91.159, rich(2,4) 91.150 (+0.011 %)", reference=_V7_REF,
         fd=FdReference(91.1490, 3.9,
                        "layered_line odd mode, half width 1.0 mm, d 0.005 / 0.0025 / 0.00125 mm: "
                        "Z_odd 45.3707 / 45.4932 / 45.5421, observed order 1.33, Zdiff = 2 Z_odd "
                        "(test_si_refs re-runs it)"),
         notes="homogeneous stripline: eps_eff = 3.9 exactly (both modes)", **_INNER_B),
    Case(case_id="V2/F.Cu no mask SE 0.20", row="V2", name="F.Cu no mask SE 0.20", quantity="z0",
         z_ohm=51.5890, width_mm=0.2, level=_V2_LEVEL, convergence="per row V7 (see reference)",
         reference=_V2_REF,
         fd=FdReference(51.613, 2.9714, _fd_fcu("Z0 51.1530 / 51.2871 / 51.3458 (extrapolated 51.3915)",
                                                "1.19", "x 1.00431", "doubling that domain adds +0.059 %")),
         **_FCU),
    Case(case_id="V2/F.Cu no mask diff 0.17/0.27", row="V2", name="F.Cu no mask diff 0.17/0.27",
         quantity="zdiff", z_ohm=103.8457, width_mm=0.17, gap_mm=0.27, level=_V2_LEVEL,
         convergence="per row V7 (see reference)", reference=_V2_REF,
         fd=FdReference(103.898, 2.6999,
                        _fd_fcu("Z_odd 51.6579 / 51.8189 / 51.8890 (extrapolated 51.9432; Zdiff = 2 Z_odd)",
                                "1.20", "x 1.00012", "doubling that domain adds +0.0004 %")),
         **_FCU),
    Case(case_id="V2/F.Cu no mask CPWG 0.20 G 0.15", row="V2", name="F.Cu no mask CPWG 0.20 G 0.15",
         quantity="z0", z_ohm=48.7153, width_mm=0.2, coplanar_gap_mm=0.15, level=_V2_LEVEL,
         convergence="per row V7 (see reference)", reference=_V2_REF,
         fd=FdReference(48.737, 2.7770, _fd_fcu("Z0 48.3837 / 48.5323 / 48.5967 (extrapolated 48.6460)",
                                                "1.21", "x 1.00187", "doubling that domain adds +0.023 %")),
         **_FCU),
)
"""The five finite-thickness (T = 0.035 mm), rectangular, unmasked cases (Task 0.3b's gate)."""

# ------------------------------------------------------------- extra rectangles (inhomogeneous)

RECTANGLE_EXTRA: tuple[Case, ...] = (
    Case(case_id="V1/In5 SE 0.135", row="V1", name="In5 SE 0.135", quantity="z0", z_ohm=50.0309,
         width_mm=0.135, level=_V1_LEVEL, convergence="row V2 at q 1: 50.0351",
         reference="original page 50.03 (row V1, +-0.02 ohm)", **_IN5),
    Case(case_id="V1/In5 diff 0.125/0.315", row="V1", name="In5 diff 0.125/0.315", quantity="zdiff",
         z_ohm=100.7861, width_mm=0.125, gap_mm=0.315, level=_V1_LEVEL,
         convergence="row V2 at q 1: 100.7958", reference="original page 100.79 (row V1, +-0.02 ohm)",
         **_IN5),
)
"""Inhomogeneous striplines (T = 0.018 mm, core 4.35 below, prepreg 3.93 around and above):
the rectangle counterparts of the In5 trapezoid cases."""

# ---------------------------------------------------------------------------- solder mask

MASKED: tuple[Case, ...] = (
    Case(case_id="V1/F.Cu SE 0.20 (mask)", row="V1", name="F.Cu SE 0.20", quantity="z0", z_ohm=50.3110,
         width_mm=0.2, mask=_MASK_33, level=_V1_LEVEL,
         convergence="row V1c: rich(4,8) 50.3121 (-0.0023 %)",
         reference="original page 50.36, re-baselined (row V1: the legacy builder left the mask walls "
                   "off the grid)", **_FCU),
    Case(case_id="V1/F.Cu diff 0.17/0.27 (mask)", row="V1", name="F.Cu diff 0.17/0.27", quantity="zdiff",
         z_ohm=100.7237, width_mm=0.17, gap_mm=0.27, mask=_MASK_33, level=_V1_LEVEL,
         convergence="row V1c: rich(4,8) 100.7262 (-0.0024 %)",
         reference="original page 100.78, re-baselined (V1)", **_FCU),
    Case(case_id="V1/F.Cu diff 0.21/0.25 (mask)", row="V1", name="F.Cu diff 0.21/0.25", quantity="zdiff",
         z_ohm=90.1313, width_mm=0.21, gap_mm=0.25, mask=_MASK_33, level=_V1_LEVEL,
         convergence="row V1c: rich(4,8) 90.1337 (-0.0026 %)",
         reference="original page 90.18, re-baselined (V1)", **_FCU),
    Case(case_id="V7/outer SE 0.22 (mask)", row="V7", name="outer SE 0.22 (masked)", quantity="z0",
         z_ohm=49.225, width_mm=0.22, mask=_MASK_33, level=_V7_LEVEL,
         convergence="rich(1,2) 49.229 (+0.008 %)", reference=_V7_REF, **_OUTER_B),
    Case(case_id="V7/outer CPWG 0.22 G 0.15 (mask)", row="V7", name="outer CPWG 0.22 G 0.15",
         quantity="z0", z_ohm=46.311, width_mm=0.22, coplanar_gap_mm=0.15, mask=_MASK_33,
         level=_V7_LEVEL, convergence="rich(1,2) 46.311 (+0.000 %)", reference=_V7_REF, **_OUTER_B),
    Case(case_id="V7/outer diff 0.15/0.2 (mask)", row="V7", name="outer diff 0.15/0.2", quantity="zdiff",
         z_ohm=104.855, width_mm=0.15, gap_mm=0.2, mask=_MASK_33, level=_V7_LEVEL,
         convergence="rich(1,2) 104.858 (+0.003 %)", reference=_V7_REF, **_OUTER_B),
    Case(case_id="V7/outer diff 0.3/0.18 (mask)", row="V7", name="outer diff 0.3/0.18", quantity="zdiff",
         z_ohm=73.495, width_mm=0.3, gap_mm=0.18, mask=_MASK_33, level=_V7_LEVEL,
         convergence="rich(1,2) 73.502 (+0.009 %)", reference=_V7_REF, **_OUTER_B),
)
"""Microstrip cases with a conformal solder mask (Task 1.5). No independent reference exists for
the mask (LordOfTheOhms row V15: sensitivity only); these are converged solver values."""

# ----------------------------------------------------------------------------- trapezoid

TRAPEZOID: tuple[Case, ...] = (
    Case(case_id="V7/trapezoid SE (In5)", row="V7", name="trapezoid SE (In5)", quantity="z0",
         z_ohm=50.988, width_mm=0.135, width_top_mm=0.135 - 0.7 * 0.018, level=_V7_LEVEL,
         convergence="rich(1,2) 50.990 (+0.004 %); row V13: 8 vs 16 slices -0.0240 %, between "
                     "rect(W) 50.035 and rect(W_top) 52.268 (q 1)", reference=_V7_REF, **_IN5),
    Case(case_id="V7/trapezoid diff (In5)", row="V7", name="trapezoid diff (In5)", quantity="zdiff",
         z_ohm=102.878, width_mm=0.125, gap_mm=0.315, width_top_mm=0.125 - 0.7 * 0.018,
         level=_V7_LEVEL, convergence="rich(1,2) 102.879 (+0.001 %)", reference=_V7_REF, **_IN5),
    Case(case_id="V7/masked trapezoid SE (F.Cu)", row="V7", name="masked trapezoid SE (F.Cu)",
         quantity="z0", z_ohm=51.251, width_mm=0.2, width_top_mm=0.2 - 0.7 * 0.035, mask=_MASK_33,
         level=_V7_LEVEL, convergence="rich(1,2) 51.252 (+0.001 %); row V13: 8 vs 16 slices +0.0203 %",
         reference=_V7_REF, **_FCU),
    Case(case_id="V7/masked trapezoid diff + G (F.Cu)", row="V7", name="masked trapezoid diff + G (F.Cu)",
         quantity="zdiff", z_ohm=102.100, width_mm=0.17, gap_mm=0.27, coplanar_gap_mm=0.2,
         width_top_mm=0.17 - 0.7 * 0.035, mask=_MASK_33, level=_V7_LEVEL,
         convergence="rich(1,2) 102.094 (-0.006 %)", reference=_V7_REF, **_FCU),
)
"""Trapezoidal-etch cases (Task 1.5): W_top = W - 0.7 T (LordOfTheOhms' default etch rule,
fraction 0.7 of the copper thickness off the top width), solved by LordOfTheOhms as an 8-slice
staircase (see the module docstring)."""

ALL_CASES: tuple[Case, ...] = FINITE_THICKNESS + RECTANGLE_EXTRA + MASKED + TRAPEZOID


def by_id(case_id: str) -> Case:
    """The case with this id (KeyError if none)."""
    for c in ALL_CASES:
        if c.case_id == case_id:
            return c
    raise KeyError(case_id)


def trace_outlines_mm(case: Case, slices: int | None = None) -> list[list[tuple[float, float]]]:
    """Trace cross-sections as closed polygons (mm, x centred on the line or pair axis; vertices
    counter-clockwise, not repeated). ``slices`` None: the exact rectangle or trapezoid;
    ``slices`` = n: LordOfTheOhms' staircase of n slices (each at the trapezoid's half-width at
    its mid-height), the geometry its trapezoid values were computed on (n = 8).
    One polygon for a single line, two (left, right) for a pair; coplanar grounds not included."""
    y0, t = case.trace_bottom_mm, case.thickness_mm
    w_top = case.width_top_mm if case.width_top_mm is not None else case.width_mm
    inset_total = case.width_mm - w_top

    def one(xa: float, xb: float) -> list[tuple[float, float]]:
        # xa < xb: base edges; each edge moves inward by inset_total/2 at the top
        if slices is None or inset_total == 0:
            return [(xa, y0), (xb, y0), (xb - inset_total / 2, y0 + t), (xa + inset_total / 2, y0 + t)]
        right, left = [], []
        for k in range(slices):                     # up the right side
            inset = inset_total * (k + 0.5) / slices / 2
            right += [(xb - inset, y0 + t * k / slices), (xb - inset, y0 + t * (k + 1) / slices)]
        for k in reversed(range(slices)):           # down the left side
            inset = inset_total * (k + 0.5) / slices / 2
            left += [(xa + inset, y0 + t * (k + 1) / slices), (xa + inset, y0 + t * k / slices)]
        return right + left

    if case.gap_mm is None:
        return [one(-case.width_mm / 2, case.width_mm / 2)]
    s2 = case.gap_mm / 2
    return [one(-s2 - case.width_mm, -s2), one(s2, s2 + case.width_mm)]
