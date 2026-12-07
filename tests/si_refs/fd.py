# Ported from LordOfTheOhms, scripts/fd-reference/fd.py and scripts/fd-reference/cases.py.
#
# MIT License
#
# Copyright (c) 2026 LordOfTheOhms contributors
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
"""Independent finite-difference reference for quasi-static line capacitance and impedance: a
port of LordOfTheOhms' second reference (its scripts/fd-reference/fd.py and cases.py, MIT; the
notice above is LordOfTheOhms' and covers the ported parts).

Method (unchanged from the original): uniform square grid of step d (mm) on a rectangle; nodes at
(i d, j d); relative permittivity per cell, sampled at the cell centre; the 5-point
finite-volume (box-integration) Laplacian whose edge weight is the mean permittivity of the two
cells beside the edge (cells outside the rectangle count 0); conductors are Dirichlet nodes
(zero-thickness strips are single rows of nodes; finite-thickness copper is a filled block of
nodes); the rectangle's sides are grounded (0 V); SciPy sparse direct solve; capacitance from the
field energy, C/eps0 = phi^T L phi for conductor potentials of 1 V (dimensionless per unit
length, so independent of the unit of d). Then Z0 = eta0 / sqrt(C/eps0 * C_air/eps0) and
eps_eff = C / C_air (C_air: the same geometry with every cell at eps_r = 1).

Accuracy (LordOfTheOhms docs/validation.md, section "Second reference"): first order in d at
zero thickness (observed 0.97-1.0); with three grids d = 0.01 / 0.005 / 0.0025 mm extrapolated at
the observed order, estimated uncertainty +-0.1 % (offset stripline), +-0.2 % (embedded
microstrip), +-0.3 % (CPW, CPWG) after the box-size correction of the open geometries.

What the port changes, and what it adds (marked "addition" where defined):
- ``solve`` is the original algorithm; it now takes ``open_sides`` (addition): sides of the
  rectangle left free instead of grounded. A free side has the natural zero-flux (Neumann)
  condition of this energy formulation (the half-weight boundary edges the original already
  builds), so a free side is a symmetry plane or a magnetic far wall. Default: every side
  grounded, as in the original.
- Deviation (solver ordering only): ``solve`` passes ``permc_spec="MMD_AT_PLUS_A"`` to SciPy's
  sparse direct solve (the original used the default COLAMD ordering). The matrix and the
  discretisation are unchanged; only the fill-reducing column ordering, hence rounding,
  differs. Measured on the 962,201-node row-V7 grid: Z identical to 10 digits, peak memory
  2.48 -> 1.72 GB, time 3.6 -> 1.9 s.
- Names: ``solve(nx, ny, d, ...)``, ``near(a, b, d)`` and ``ETA`` keep the original's names
  (no unit suffixes) for port fidelity; d is in mm and ETA in ohm.
- ``line_impedance`` replaces the original ``run`` (which printed); same computation, returns
  numbers instead of printing.
- The ``cases.py`` geometries (offset stripline, embedded microstrip, CPW, CPWG) are ported as
  functions with the same grids (d = 0.02/n mm) and boxes.
- ``layered_line`` (addition): a general layered cross-section (horizontal dielectric bands,
  rectangular traces of any thickness, optional coplanar ground) in a half domain with a
  symmetry plane, for single-ended, odd and even modes; every edge must fall on a grid node.
- ``richardson`` (addition): extrapolation to d -> 0 from three grids at the observed order, or
  from two at a declared order.
Independence: this module imports nothing from Coppernicus or KiPI.
Units: geometry in mm, impedance in ohm, capacitances dimensionless (C/eps0) unless named _f_per_m.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spl

ETA = 376.730313
"""Free-space impedance (ohm) as coded in the original fd.py: 1.8e-9 relative from CODATA 2018's
376.730313668 ohm and 1.1e-9 from CODATA 2022's 376.730313412 ohm."""

EPS0_F_PER_M = 8.8541878128e-12
"""Vacuum permittivity (F/m), CODATA 2018, to turn C/eps0 into F/m."""

SIDES = ("left", "right", "bottom", "top")

EpsFn = Callable[[np.ndarray, np.ndarray], np.ndarray]
CondFn = Callable[[np.ndarray, np.ndarray], Iterable[tuple[np.ndarray, float]]]


def solve(nx: int, ny: int, d: float, epsfn: EpsFn, cond: CondFn,
          open_sides: Iterable[str] = ()) -> float:
    """Capacitance per unit length over eps0 (dimensionless) of the conductors set by ``cond``.

    Grid: nx * ny nodes at x = i d, y = j d (d in mm). ``epsfn(X, Y)`` gives eps_r at the
    (nx-1) * (ny-1) cell centres. ``cond(X, Y)`` yields (mask, potential_v) pairs over the node
    coordinates: the masked nodes are held at that potential (Dirichlet). The rectangle's sides
    are held at 0 V except those named in ``open_sides`` (addition to the original), which
    are left free: zero normal flux (symmetry plane / magnetic wall).
    Returns phi^T L phi = sum over edges of w (delta phi)^2, i.e. 2 * energy / eps0, which is
    C/eps0 for one conductor at 1 V (for several at +-1 V see ``line_impedance``'s factors).
    """
    open_sides = set(open_sides)
    bad = open_sides - set(SIDES)
    if bad:
        raise ValueError(f"unknown side(s) {sorted(bad)}; use {SIDES}")
    # nodes (i,j), x=i*d, y=j*d; cells eps at centres
    xc = (np.arange(nx - 1) + 0.5) * d
    yc = (np.arange(ny - 1) + 0.5) * d
    X, Y = np.meshgrid(xc, yc, indexing="ij")
    E = epsfn(X, Y)
    idx = np.arange(nx * ny).reshape(nx, ny)
    # horizontal edges (i,j)-(i+1,j): cells (i,j-1),(i,j); zero outside the rectangle
    Ep = np.pad(E, ((0, 0), (1, 1)), constant_values=0)
    eh = 0.5 * (Ep[:, :-1] + Ep[:, 1:])  # shape nx-1, ny
    Eq = np.pad(E, ((1, 1), (0, 0)), constant_values=0)
    ev = 0.5 * (Eq[:-1, :] + Eq[1:, :])  # shape nx, ny-1
    a = np.concatenate([idx[:-1, :].ravel(), idx[:, :-1].ravel()])
    b = np.concatenate([idx[1:, :].ravel(), idx[:, 1:].ravel()])
    w = np.concatenate([eh.ravel(), ev.ravel()])
    n = nx * ny
    lap = sp.coo_matrix((np.concatenate([w, w, -w, -w]),
                         (np.concatenate([a, b, a, b]), np.concatenate([a, b, b, a]))),
                        shape=(n, n)).tocsr()
    fixed = np.zeros(n, bool)
    val = np.zeros(n)
    boundary = np.zeros((nx, ny), bool)
    if "left" not in open_sides:
        boundary[0, :] = True
    if "right" not in open_sides:
        boundary[-1, :] = True
    if "bottom" not in open_sides:
        boundary[:, 0] = True
    if "top" not in open_sides:
        boundary[:, -1] = True
    fixed[idx[boundary]] = True
    xs = np.arange(nx) * d
    ys = np.arange(ny) * d
    XN, YN = np.meshgrid(xs, ys, indexing="ij")
    for m, v in cond(XN, YN):
        fixed[idx[m]] = True
        val[idx[m]] = v
    if not fixed.any():
        raise ValueError("no Dirichlet node: the problem has no reference")
    free = ~fixed
    phi = val.copy()
    phi[free] = spl.spsolve(lap[free][:, free].tocsc(), -lap[free][:, fixed] @ val[fixed],
                            permc_spec="MMD_AT_PLUS_A")   # ordering only: see the module docstring
    return float(phi @ (lap @ phi))


def near(a: np.ndarray, b: float, d: float) -> np.ndarray:
    """Nodes whose coordinate ``a`` is within d/2 of ``b`` (the original helper)."""
    return np.abs(a - b) < d * 0.5


@dataclass(frozen=True)
class FdResult:
    """One grid's result: impedance (ohm), eps_eff, C/eps0 with and without dielectric
    (dimensionless, per conductor as scaled by the factor), node count."""

    z_ohm: float
    eps_eff: float
    c_rel: float
    c_air_rel: float
    nodes: int

    @property
    def c_f_per_m(self) -> float:
        """Capacitance per unit length (F/m)."""
        return self.c_rel * EPS0_F_PER_M


def line_impedance(nx: int, ny: int, d: float, epsfn: EpsFn, cond: CondFn, factor: float = 1.0,
                   open_sides: Iterable[str] = ()) -> FdResult:
    """The original ``run`` for one excitation: C = solve(eps) * factor, C_air = solve(1) *
    factor, Z = ETA / sqrt(C * C_air), eps_eff = C / C_air. ``factor`` scales the energy to the
    capacitance of one line (0.5 for a pair driven at +-1 V or +1/+1 V in a full domain, 2 for
    a single line in a half domain, 1 for one line of a pair in a half domain).

    Shortcut (addition): when every cell has the same eps_r, C = eps_r * C_air exactly (the
    system is linear in eps), so the second solve is skipped; the result equals the two-solve
    one to rounding (eps_eff = eps_r exactly)."""
    open_sides = tuple(open_sides)
    xc, yc = (np.arange(nx - 1) + 0.5) * d, (np.arange(ny - 1) + 0.5) * d
    cells = epsfn(*np.meshgrid(xc, yc, indexing="ij"))
    ca = solve(nx, ny, d, lambda X, Y: np.ones_like(X), cond, open_sides) * factor
    if np.all(cells == cells.flat[0]):
        c = float(cells.flat[0]) * ca
    else:
        c = solve(nx, ny, d, epsfn, cond, open_sides) * factor
    return FdResult(z_ohm=ETA / math.sqrt(c * ca), eps_eff=c / ca, c_rel=c, c_air_rel=ca, nodes=nx * ny)


# ------------------------------------------------------------------- cases.py geometries


def grid_step_mm(n: int) -> float:
    """cases.py grid step: d = 0.02 / n mm (n 2, 4, 8 -> d 0.01, 0.005, 0.0025)."""
    if n <= 0:
        raise ValueError("n must be a positive integer")
    return 0.01 / n * 2


def offset_stripline(n: int, width_mm: float, h1_mm: float, h2_mm: float, eps_r: float,
                     box_width_mm: float = 3.0) -> FdResult:
    """cases.py ``off``: zero-thickness strip of width W, H1 above the bottom plane and H2 below
    the top plane (planes at y = 0 and y = H1 + H2), homogeneous eps_r, grounded side walls
    box_width_mm apart (default 3 mm, as in the original), strip centred."""
    d = grid_step_mm(n)
    nx = int(round(box_width_mm / d)) + 1
    ny = int(round((h1_mm + h2_mm) / d)) + 1
    xm = box_width_mm / 2

    def c(X, Y):
        yield near(Y, h1_mm, d) & (np.abs(X - xm) <= width_mm / 2 + 1e-9), 1.0

    return line_impedance(nx, ny, d, lambda X, Y: np.full_like(X, eps_r), c, 1.0)


def embedded_microstrip(n: int, width_mm: float, height_mm: float, cover_mm: float, eps_r: float,
                        box_width_mm: float = 3.0) -> FdResult:
    """cases.py ``emb``: zero-thickness strip H above the plane (box bottom), dielectric eps_r up
    to H + cover, air above, grounded box box_width_mm wide and 2/3 of that tall, strip centred.
    The box truncates the open side: LordOfTheOhms corrects 3x2 -> unbounded by +0.21 % on Z0
    and +0.27 % on eps_eff (its validation.md, FD table)."""
    d = grid_step_mm(n)
    ht = box_width_mm * 2 / 3
    nx = int(round(box_width_mm / d)) + 1
    ny = int(round(ht / d)) + 1
    xm = box_width_mm / 2

    def c(X, Y):
        yield near(Y, height_mm, d) & (np.abs(X - xm) <= width_mm / 2 + 1e-9), 1.0

    return line_impedance(nx, ny, d, lambda X, Y: np.where(Y < height_mm + cover_mm, eps_r, 1.0), c, 1.0)


def cpw(n: int, width_mm: float, slot_mm: float, height_mm: float, eps_r: float,
        box_width_mm: float = 3.0, backed: bool = False) -> FdResult:
    """cases.py ``cpwf`` (backed=False: no backside metal) and ``cpwg`` (backed=True: ground
    plane under the substrate): zero-thickness centre strip W and coplanar grounds beyond the
    slots G, on a substrate of height h centred vertically in a square grounded box of side
    box_width_mm. Box-size corrections to an unbounded domain are NOT applied here
    (LordOfTheOhms: +0.47 / +0.53 % on Z0 for CPW, +0.13 / +0.17 % for CPWG at box 3 mm)."""
    d = grid_step_mm(n)
    ht = box_width_mm
    nx = int(round(box_width_mm / d)) + 1
    ny = int(round(ht / d)) + 1
    xm = box_width_mm / 2
    y0 = ht / 2

    def c(X, Y):
        yield near(Y, y0, d) & (np.abs(X - xm) <= width_mm / 2 + 1e-9), 1.0
        yield near(Y, y0, d) & (np.abs(X - xm) >= width_mm / 2 + slot_mm - 1e-9), 0.0
        if backed:
            yield near(Y, y0 - height_mm, d), 0.0

    return line_impedance(nx, ny, d, lambda X, Y: np.where((Y < y0) & (Y > y0 - height_mm), eps_r, 1.0),
                          c, 1.0)


# ---------------------------------------------------------------------- additions


def _on_grid(name: str, value: float, d: float) -> int:
    k = value / d
    if abs(k - round(k)) > 1e-6:
        raise ValueError(f"{name} = {value} mm is not a multiple of the grid step {d} mm: the edge would "
                         f"fall off the grid")
    return int(round(k))


def layered_line(d_mm: float, *, width_mm: float, thickness_mm: float, trace_bottom_mm: float,
                 height_mm: float, eps_bands: Iterable[tuple[float, float, float]],
                 mode: str = "se", gap_mm: float | None = None, coplanar_gap_mm: float | None = None,
                 half_width_mm: float = 1.5, top: str = "ground") -> FdResult:
    """(Addition) A layered cross-section in a half domain, for single-ended lines and the odd /
    even modes of a symmetric edge-coupled pair.

    Domain: x in [0, half_width_mm] (x = 0 is the symmetry plane of the line or pair), y in
    [0, height_mm]. Bottom side: ground (the reference plane). Top side: ``top`` = "ground" (a
    plane, or a grounded far boundary for an open side) or "open" (zero-flux far wall). Right
    side: zero-flux far wall. Left side (x = 0): zero flux for mode "se" and "even", grounded
    (0 V) for "odd".
    Conductors: the trace (single-ended: x in [0, W/2]; pair: x in [S/2, S/2 + W]) from y =
    trace_bottom_mm to trace_bottom_mm + thickness_mm (thickness 0: one row of nodes), held at
    1 V; with ``coplanar_gap_mm`` G, a coplanar ground of the same thickness from G beyond the
    trace edge to the right side, at 0 V. Rectangular (no trapezoid).
    Dielectric: ``eps_bands`` = (y0_mm, y1_mm, eps_r) horizontal bands; a cell takes the eps_r
    of the band containing its centre (the last band listed wins), 1 elsewhere. Cells inside
    copper do not matter (the field there is zero).
    Every edge (trace and gap edges, thickness, height, half width) must be a multiple of d_mm:
    an edge off the grid raises ValueError (it would move with d and spoil the extrapolation).
    Returned Z: single-ended Z0, or the odd / even mode impedance of one line of the pair
    (Zdiff = 2 Z_odd). Capacitance factor: 2 for "se" (half the trace in the domain), 1 for a
    pair mode.
    """
    if mode not in ("se", "odd", "even"):
        raise ValueError("mode must be 'se', 'odd' or 'even'")
    if mode != "se" and not (gap_mm and gap_mm > 0):
        raise ValueError("odd / even modes need gap_mm > 0")
    if top not in ("ground", "open"):
        raise ValueError("top must be 'ground' or 'open'")
    x0 = 0.0 if mode == "se" else gap_mm / 2
    x1 = width_mm / 2 if mode == "se" else gap_mm / 2 + width_mm
    for name, v in (("trace start", x0), ("trace edge", x1), ("thickness", thickness_mm),
                    ("trace bottom", trace_bottom_mm), ("height", height_mm), ("half width", half_width_mm)):
        _on_grid(name, v, d_mm)
    if coplanar_gap_mm is not None:
        _on_grid("coplanar ground edge", x1 + coplanar_gap_mm, d_mm)
    nx = _on_grid("half width", half_width_mm, d_mm) + 1
    ny = _on_grid("height", height_mm, d_mm) + 1
    bands = list(eps_bands)
    y_top = trace_bottom_mm + thickness_mm
    tol = 1e-9

    def epsfn(X, Y):
        e = np.ones_like(X)
        for y0, y1, er in bands:
            e = np.where((Y > y0) & (Y < y1), er, e)
        return e

    def cond(X, Y):
        rows = (Y >= trace_bottom_mm - tol) & (Y <= y_top + tol)
        yield rows & (X >= x0 - tol) & (X <= x1 + tol), 1.0
        if coplanar_gap_mm is not None:
            yield rows & (X >= x1 + coplanar_gap_mm - tol), 0.0

    open_sides = ["right"] + (["left"] if mode != "odd" else []) + (["top"] if top == "open" else [])
    return line_impedance(nx, ny, d_mm, epsfn, cond, 2.0 if mode == "se" else 1.0, open_sides)


@dataclass(frozen=True)
class Extrapolated:
    """Richardson extrapolation to d -> 0: value, order used and whether it was observed
    (three grids) or declared (two grids)."""

    value: float
    order: float
    observed: bool


def richardson(values: Iterable[float], order: float | None = None, ratio: float = 2.0) -> Extrapolated:
    """(Addition) Extrapolate grid results to d -> 0.

    Three values (coarse, medium, fine, step ratio ``ratio``): the order is observed,
    p = log_ratio((v1 - v2)/(v2 - v3)), and v = v3 + (v3 - v2)/(ratio^p - 1); ``order`` must
    then be None. Two values: ``order`` must be given (declared, not observed).
    Raises when the three values are not monotone (no asymptotic range).
    """
    v = [float(x) for x in values]
    if len(v) == 3:
        if order is not None:
            raise ValueError("three grids give the observed order: do not pass one")
        d1, d2 = v[1] - v[0], v[2] - v[1]
        if d1 == 0 or d2 == 0 or d1 * d2 < 0:
            raise ValueError(f"grid values {v} are not monotone: no observed order")
        p = math.log(d1 / d2) / math.log(ratio)
        return Extrapolated(value=v[2] + d2 / (ratio ** p - 1), order=p, observed=True)
    if len(v) == 2:
        if order is None or order <= 0:
            raise ValueError("two grids need a declared order > 0")
        return Extrapolated(value=v[1] + (v[1] - v[0]) / (ratio ** order - 1), order=order, observed=False)
    raise ValueError("richardson takes two or three grid values")
