"""Quasi-TEM multiconductor cross-section: per-unit-length Maxwell C, C0, L and C_tanδ by P1 FEM.

Physics (quasi-TEM, spec A2). In a cut across uniform lines the transverse field is electrostatic:
∇·(ε∇φ) = 0 in the (x, z) plane, conductors perfect and each at a fixed potential, media
non-magnetic. Holding signal conductor j at 1 V and every other conductor at 0 V, the charge per
unit length on conductor i is the Maxwell capacitance C_ij (C_ii > 0, C_ij ≤ 0 for i ≠ j). Solved
once with the dielectrics (C) and once in vacuum (C0), the external inductance follows from the TEM
relation L = μ0ε0·C0⁻¹ (internal inductance neglected). The dielectric loss is weighted by the
field energy: C_tanδ,ij = φ_iᵀ K(ε·tanδ) φ_j, which equals tanδ·C when one tanδ fills the field
(for the attenuation estimate only; the transient uses G = 0, spec D5 REVISED).

Method. P1 (linear) triangles; the element stiffness of triangle e is ε_e/(4A_e)·(b bᵀ + c cᵀ)
with b, c the differences of its vertex coordinates (Zienkiewicz & Taylor, The Finite Element
Method, vol. 1, ch. 6; Silvester & Ferrari, Finite Elements for Electrical Engineers, 3rd ed.,
ch. 2-3). The 2D stiffness is scale-free, so coordinates in mm and ε in F/m give F/m directly.
Conductor copper is cut out of the mesh (polygons) or held on mesh edges (zero-thickness
segments); the domain box is a 0 V boundary. All N excitations share one LU factorisation per
medium (one for C, one for C0). The charge on each conductor is the stiffness residual q = Kφ
summed over its nodes, as in KiPI's ``kipi/noise/extract/xsection.py`` (re-implemented here, not
called): it equals φ_iᵀKφ_j up to the solver's backward error, so the symmetry of C is a check
of the solve, not imposed. Dielectric interfaces are mesh segments; ε is set per triangle by its
centroid.

Mesh. Coppernicus's own rust mesher through the meshing protocol (``registry.get("rust")``,
``triangulate``): a uniform pass bounded by ``h_far_mm`` and the minimum angle, then a graded
pass to the size field h(x) = clip(h_near + grading·d(x), h_near, h_far), d the distance to the
signal copper (a "sampled" field, KiPI's grading rule in form). Signal-copper outlines get a
vertex every 4·h_near before meshing (:data:`OUTLINE_SPLIT`). The input is snap-rounded to the
1 nm grid of KiPI's PCB pipeline, the resolution floor of the rust backend (no point is added
within 1 nm of another; crossing segments are rejected, so the linework is noded by GEOS
snap-rounding). Any mesh status other
than "ok" raises :class:`CrossSectionMeshError`. Error control (Richardson extrapolation over mesh
levels, the domain check) is not done here but in :mod:`coppernicus.engine.si.xsection_accuracy`;
:meth:`MeshSettings.refined` scales the whole size field for it.

Floating conductors (spec A2, Task 1.5). Copper of no net is a conductor at an unknown potential
carrying no net charge: on a perfect conductor φ is one constant V_k, and Gauss's law over it gives
Q_k = 0. In the FEM the nodes of floating conductor k are merged into one unknown (the projection
K' = Pᵀ K P, P the 0/1 map from the reduced unknowns to the mesh nodes); a free unknown's equation
is the stationarity of the energy in V_k, i.e. its residual, the conductor's net charge, is zero: the
conductor is eliminated, not grounded (Silvester & Ferrari, ch. 2-3, the floating-potential
constraint; cited, not re-read for this change). Equivalently its row and column are removed from
the Maxwell matrix with V_k chosen so that Q_k = 0 (a Kron reduction: C_ss − C_sf·C_ff⁻¹·C_fs). A
floating conductor must lie strictly inside the box and is meshed as a signal conductor (the size
field and the outline split follow it: its edges carry induced charge), so the same geometry with it
as a signal conductor gives the same mesh. The default h_near still follows the signal copper only.

Conformal coats (Task 1.5: the solder mask). A :class:`ConformalCoat` on a board surface is a
dielectric of thickness t following the copper: a flat layer t thick on the bare surface, and on
every copper outline above the surface the outline offset outward by t (mitred: square corners on a
rectangle, normal thickness t on a slanted etched side), copper excluded; the region is derived
from the (clipped) copper when the cut is prepared, so a box that grows (the domain check) coats
the continued copper too. Coat regions are meshed (their outlines are PSLG segments) and take
precedence over the dielectric bands; ε per triangle by its centroid as for the bands.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import shapely
from scipy.constants import epsilon_0, mu_0
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.linalg import splu

from coppernicus.engine.meshing import registry
from coppernicus.engine.meshing.protocol import STATUS_OK, SizeField

ROLE_SIGNAL = "signal"
ROLE_REFERENCE = "reference"
#: A charge-neutral conductor at an unknown potential (copper of no net), eliminated (Task 1.5).
ROLE_FLOATING = "floating"
ROLES = (ROLE_SIGNAL, ROLE_REFERENCE, ROLE_FLOATING)
#: Coat sides: "top" coats the copper above its surface (an upper face, e.g. F.Mask), "bottom" below.
COAT_SIDES = ("top", "bottom")
#: The name of the domain box among the references (angle brackets: never a net name).
BOX_NAME = "<domain box>"
#: The meshing backend (spec D2).
MESHER = "rust"
#: The snap grid (mm): KiPI's 1 nm noding grid, the rust backend's refinement floor.
GRID_MM = 1e-6
#: Two conductors closer than this (mm) count as touching.
TOUCH_MM = 10 * GRID_MM
#: A noded PSLG segment whose midpoint is within this (mm) of a conductor outline belongs to it.
_TAG_MM = 2 * GRID_MM
#: A mesh node within this (mm) of a conductor's PSLG segment is a node of that conductor.
_ON_SEGMENT_MM = 1e-8
#: Signal-copper outlines get a vertex every OUTLINE_SPLIT·h_near before meshing, so that the uniform
#: pass (the background of the sampled size field) is already fine at the copper; the graded pass
#: refines them to h_near. Splitting at h_near itself gave the same C (within 6e-5 on a microstrip)
#: but the mesher's constrained triangulation is slow on long runs of collinear input vertices.
OUTLINE_SPLIT = 4.0
#: Above this relative asymmetry of C or C0 the result carries a warning (the plan's gate value).
ASYMMETRY_WARN = 1e-9

#: Defaults of :class:`MeshSettings`, resolved per section (:func:`solve` returns the numbers used).
#: h_near = smallest signal feature / 30 (KiPI's w/30, applied to the smaller side, so the copper
#: thickness counts) and grading 0.1 (the P1 energy error near smooth copper grows about as
#: grading²): on a microstrip (w 0.30, h 0.20, t 0.035 mm, εr 4.3) they gave C +0.12 %, C0 +0.09 %
#: against the Richardson limit of four meshes scaled by 1, 1/2, 1/4, 1/8 (KiPI's 10 µm and 0.3:
#: +1.5 %), inside the 0.5 % target of spec A3.
#: A zero-thickness segment is the t → 0 limit of that rule: its smaller side is 0, so h_near takes
#: the floor DEFAULT_H_NEAR_MIN_MM (Task 0.3b). Its knife edge (field ~ r^-1/2) makes the error
#: O(h_near) and dominant: at length/30 (the rule before 0.3b) a T = 0 stripline (w 0.2, b 0.5 mm)
#: was still pre-asymptotic for the error control's mesh levels (4h, 2h, h): the extrapolations of
#: the triples (4h, 2h, h) and (2h, h, h/2) differed by 0.57 %; at the floor they agree within
#: 0.001 % (a self-convergence check; the mesh stays small, the size field being graded).
DEFAULT_FEATURE_DIVISIONS = 30.0
DEFAULT_H_NEAR_MIN_MM = 0.0005
DEFAULT_H_NEAR_MAX_MM = 0.02
DEFAULT_GRADING = 0.1
DEFAULT_SPAN_DIVISIONS = 40.0
DEFAULT_MIN_ANGLE_DEG = 28.0
DEFAULT_MAX_STEINER_POINTS = 2_000_000

Point = Tuple[float, float]


def _point(p) -> Point:
    return (float(p[0]), float(p[1]))


def _ring(ring) -> Tuple[Point, ...]:
    return tuple(_point(p) for p in ring)


# ---- input -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PolygonShape:
    """Copper in the cut: a simple polygon in the (x, z) plane (mm, x across the cut, z up), either
    orientation, not closed (first vertex ≠ last), optionally with holes (e.g. a coax shield)."""
    exterior_mm: Tuple[Point, ...]
    holes_mm: Tuple[Tuple[Point, ...], ...] = ()

    def __post_init__(self):            # tuples of floats: hashable, for cache keys
        object.__setattr__(self, "exterior_mm", _ring(self.exterior_mm))
        object.__setattr__(self, "holes_mm", tuple(_ring(h) for h in self.holes_mm))

    @classmethod
    def rectangle(cls, x0_mm: float, x1_mm: float, z0_mm: float, z1_mm: float) -> "PolygonShape":
        return cls(((x0_mm, z0_mm), (x1_mm, z0_mm), (x1_mm, z1_mm), (x0_mm, z1_mm)))

    @classmethod
    def trapezoid(cls, x0_mm: float, x1_mm: float, z0_mm: float, z1_mm: float, *, inset_left_mm: float,
                  inset_right_mm: float, base: str = "bottom") -> "PolygonShape":
        """An etched trace: the wide side (``base``, "bottom" at z0 or "top" at z1) spans x0..x1, the
        other side is narrower by ``inset_left_mm`` on the left and ``inset_right_mm`` on the right (each
        ≥ 0, their sum below the width). Both insets 0: the rectangle."""
        if base not in ("bottom", "top"):
            raise ValueError(f"base must be 'bottom' or 'top', not {base!r}")
        width = x1_mm - x0_mm
        if not (inset_left_mm >= 0 and inset_right_mm >= 0 and inset_left_mm + inset_right_mm < width):
            raise ValueError(f"insets {inset_left_mm}, {inset_right_mm} mm must be >= 0 and leave a narrow "
                             f"side on a {x1_mm - x0_mm} mm wide trace")
        if inset_left_mm == 0 and inset_right_mm == 0:
            return cls.rectangle(x0_mm, x1_mm, z0_mm, z1_mm)
        a, b = x0_mm + inset_left_mm, x1_mm - inset_right_mm
        if base == "bottom":
            return cls(((x0_mm, z0_mm), (x1_mm, z0_mm), (b, z1_mm), (a, z1_mm)))
        return cls(((a, z0_mm), (b, z0_mm), (x1_mm, z1_mm), (x0_mm, z1_mm)))


@dataclass(frozen=True)
class SegmentShape:
    """Zero-thickness copper: a straight segment (mm), held at the conductor's potential as mesh
    edges (field on both sides, no hole)."""
    a_mm: Point
    b_mm: Point

    def __post_init__(self):
        object.__setattr__(self, "a_mm", _point(self.a_mm))
        object.__setattr__(self, "b_mm", _point(self.b_mm))


Shape = Union[PolygonShape, SegmentShape]


@dataclass(frozen=True)
class Conductor:
    """One electrical conductor of the cut: ``role`` "signal" (a row/column of the matrices, in the
    order given), "reference" (0 V) or "floating" (charge-neutral at an unknown potential, eliminated:
    see the module docstring); its copper may be several shapes (e.g. a plane on two layers).
    ``net``: the board net it carries, for the caller (not used by the solve)."""
    name: str
    role: str
    shapes: Tuple[Shape, ...]
    net: Optional[str] = None

    def __post_init__(self):
        object.__setattr__(self, "shapes", tuple(self.shapes))


@dataclass(frozen=True)
class DielectricBand:
    """A dielectric layer filling z0_mm < z < z1_mm across the domain. Bands must not overlap;
    outside every band the medium is vacuum (εr 1, tanδ 0)."""
    z0_mm: float
    z1_mm: float
    epsilon_r: float
    loss_tangent: float = 0.0
    name: str = ""


@dataclass(frozen=True)
class DomainBox:
    """The solved region; its boundary is held at 0 V and counts as a reference (:data:`BOX_NAME`)."""
    x0_mm: float
    x1_mm: float
    z0_mm: float
    z1_mm: float


@dataclass(frozen=True)
class ConformalCoat:
    """A conformal coating (a solder mask) on the board surface at ``surface_z_mm``: on the "top" side
    it covers what lies above the surface (the bare surface with a flat layer ``thickness_mm`` thick,
    the copper above it with its outline offset outward by ``thickness_mm``), on the "bottom" side what
    lies below; see the module docstring. Takes precedence over the dielectric bands."""
    surface_z_mm: float
    side: str
    thickness_mm: float
    epsilon_r: float
    loss_tangent: float = 0.0
    name: str = ""


@dataclass(frozen=True)
class CrossSection:
    """A cut: conductors (signal order = matrix order), dielectrics, the domain box and the conformal
    coats (none by default)."""
    conductors: Tuple[Conductor, ...]
    dielectrics: Tuple[DielectricBand, ...]
    box: DomainBox
    coats: Tuple[ConformalCoat, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "conductors", tuple(self.conductors))
        object.__setattr__(self, "dielectrics", tuple(self.dielectrics))
        object.__setattr__(self, "coats", tuple(self.coats))


@dataclass(frozen=True)
class MeshSettings:
    """The mesh, explicit. ``h_near_mm``: element edge at the signal copper (None: the smallest
    signal feature / 30, clipped to 0.5-20 µm; a segment's feature is its zero thickness);
    ``grading``: growth of the edge per unit distance from the signal copper; ``h_far_mm``: the
    largest edge (None: the box's larger side / 40, at least 4·h_near); ``min_angle_deg``: the
    triangles' minimum angle; ``max_steiner_points``: the uniform pass's cap (reached:
    :class:`CrossSectionMeshError`, status "cap")."""
    h_near_mm: Optional[float] = None
    grading: float = DEFAULT_GRADING
    h_far_mm: Optional[float] = None
    min_angle_deg: float = DEFAULT_MIN_ANGLE_DEG
    max_steiner_points: int = DEFAULT_MAX_STEINER_POINTS

    def refined(self, factor: float) -> "MeshSettings":
        """The whole size field divided by ``factor`` (h_near, h_far and the grading slope), so
        h(x) → h(x)/factor everywhere: the mesh sequence for a Richardson extrapolation. Needs
        resolved settings (a result's ``settings``)."""
        if self.h_near_mm is None or self.h_far_mm is None:
            raise ValueError("refined() needs resolved settings: use a result's settings")
        if not factor > 0:
            raise ValueError(f"refinement factor must be > 0, not {factor}")
        return replace(self, h_near_mm=self.h_near_mm / factor, grading=self.grading / factor,
                       h_far_mm=self.h_far_mm / factor)


class CrossSectionMeshError(RuntimeError):
    """The mesher returned a status other than "ok" (``status``; ``info``: the backend's record)."""

    def __init__(self, status: str, info: Optional[dict] = None):
        self.status = status
        self.info = dict(info or {})
        super().__init__(f"cross-section mesh failed: mesher status {status!r} "
                         f"(not 'ok'; a cap reached means the mesh settings ask for too many elements)")


# ---- output ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class MeshStats:
    backend: str
    status: str
    nodes: int                      # nodes used by the triangles
    triangles: int
    fixed_nodes: int                # on conductors or the box
    pslg_vertices: int
    pslg_segments: int
    info: Dict[str, object] = field(default_factory=dict)   # the backend's own record
    # the mesh size where the field is (mm): each triangle's longest edge, averaged with the triangle's
    # share of the field energy (with the dielectrics, summed over the signal excitations); None when not
    # computed. The error control compares it between mesh levels (refinement where it matters).
    field_edge_mm: Optional[float] = None


@dataclass(frozen=True, eq=False)
class SurfaceCharge:
    """The vacuum solve's charge on the conductor surfaces, node by node (an additive accessor, Task 2.8:
    the skin-effect estimate of :mod:`coppernicus.engine.si.loss` reads it). Per mesh node on a
    conductor or on the box: ``owner`` its index in ``conductor_names`` (the section's conductors in
    their order, the box last, :data:`BOX_NAME`); ``xz_mm``; ``dual_length_mm`` the length of surface
    it stands for, half of each mesh-boundary edge it ends (0 on zero-thickness copper, a segment,
    whose two faces the mesh does not separate); ``charge_f_per_m`` (nodes × N) its charge per unit
    length with signal conductor j at 1 V and the other signals at 0 V, floating copper neutral, in
    vacuum: the residual q = K0·Φ0 that C0 sums per conductor (F/m, C/m per volt). Column j's signal is
    ``conductor_names[excitation_conductor[j]]``. q / dual length approximates the surface charge
    density (a P1 residual is the density weighted by the node's hat function)."""
    conductor_names: Tuple[str, ...]
    excitation_conductor: Tuple[int, ...]
    owner: np.ndarray
    xz_mm: np.ndarray
    dual_length_mm: np.ndarray
    charge_f_per_m: np.ndarray


@dataclass(frozen=True, eq=False)
class CrossSectionResult:
    """Per-unit-length matrices in SI (F/m, H/m), signal conductors in ``names`` order.

    ``c_f_per_m`` / ``c0_f_per_m``: Maxwell capacitance with the dielectrics / in vacuum, as solved
    (not symmetrised; ``c_asymmetry_rel`` = max|C − Cᵀ| / max|C|). ``l_h_per_m`` = μ0ε0·C0⁻¹.
    ``c_tand_f_per_m``: Φᵀ K(ε·tanδ) Φ. ``c_to_reference_f_per_m`` (N × R): signal i's capacitance to
    each reference of ``reference_names`` (the box last); ``c0_to_reference_f_per_m`` the same in vacuum.
    ``charge_balance_rel``: the largest net charge of an excitation over its C_ii (Gauss's check, ~0).
    ``floating_names``: the floating conductors (eliminated, not in the matrices);
    ``floating_potential_v`` (F × N): their potentials with signal j at 1 V (with the dielectrics).
    ``vacuum_surface``: the vacuum solve's charge node by node on the copper and the box
    (:class:`SurfaceCharge`)."""
    names: Tuple[str, ...]
    nets: Tuple[Optional[str], ...]
    c_f_per_m: np.ndarray
    c0_f_per_m: np.ndarray
    l_h_per_m: np.ndarray
    c_tand_f_per_m: np.ndarray
    reference_names: Tuple[str, ...]
    c_to_reference_f_per_m: np.ndarray
    c_asymmetry_rel: float
    c0_asymmetry_rel: float
    charge_balance_rel: float
    mesh: MeshStats
    settings: MeshSettings          # resolved: the numbers this mesh used
    timing_s: Dict[str, float]      # mesh_s, assemble_s, solve_s, total_s
    assumptions: Tuple[str, ...]
    warnings: Tuple[str, ...]
    c0_to_reference_f_per_m: Optional[np.ndarray] = None
    floating_names: Tuple[str, ...] = ()
    floating_potential_v: Optional[np.ndarray] = None
    vacuum_surface: Optional[SurfaceCharge] = None   # the vacuum charge on the surfaces (loss)


# ---- validation and geometry ----------------------------------------------------------------------------


@dataclass
class _Prepared:
    """A validated section: per conductor its copper clipped to the box (polygons unioned)."""
    section: CrossSection
    signals: List[int]              # conductor indices, matrix order
    references: List[int]
    polys: List[object]             # per conductor: (Multi)Polygon or empty
    segs: List[List[object]]        # per conductor: LineStrings
    box: object                     # the box polygon
    bands: List[DielectricBand]
    warnings: List[str]
    floating: List[int] = field(default_factory=list)
    coats: List[Tuple[ConformalCoat, object]] = field(default_factory=list)    # (coat, its region)

    @property
    def meshed_as_signal(self) -> List[int]:
        """The conductors the size field and the outline split follow: the signals and the floating."""
        return self.signals + self.floating


def _parts(geom) -> list:
    """The non-empty single parts of a geometry (none for an empty one)."""
    return [g for g in shapely.get_parts(geom) if not g.is_empty]


def _polygon(shape: PolygonShape, name: str):
    if len(shape.exterior_mm) < 3:
        raise ValueError(f"conductor {name!r}: a polygon needs at least 3 vertices")
    poly = shapely.Polygon(shape.exterior_mm, [h for h in shape.holes_mm])
    if not poly.is_valid or poly.area <= 0:
        raise ValueError(f"conductor {name!r}: invalid polygon ({shapely.is_valid_reason(poly)})")
    return poly


def _prepare(section: CrossSection) -> _Prepared:
    b = section.box
    if not (b.x0_mm < b.x1_mm and b.z0_mm < b.z1_mm):
        raise ValueError(f"domain box must have x0 < x1 and z0 < z1, not {b}")
    box = shapely.box(b.x0_mm, b.z0_mm, b.x1_mm, b.z1_mm)
    names = [c.name for c in section.conductors]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        raise ValueError(f"conductor names must be unique: {', '.join(map(repr, dup))} repeated")
    if BOX_NAME in names:
        raise ValueError(f"{BOX_NAME!r} is reserved for the domain box")
    warnings: List[str] = []
    polys, segs = [], []
    for c in section.conductors:
        if c.role not in ROLES:
            raise ValueError(f"conductor {c.name!r}: role must be one of {ROLES}, not {c.role!r}")
        if not c.shapes:
            raise ValueError(f"conductor {c.name!r} has no copper")
        pieces, lines = [], []
        for s in c.shapes:
            if isinstance(s, PolygonShape):
                pieces.append(_polygon(s, c.name))
            elif isinstance(s, SegmentShape):
                line = shapely.LineString([s.a_mm, s.b_mm])
                if line.length <= 0:
                    raise ValueError(f"conductor {c.name!r}: a zero-length segment")
                lines.append(line)
            else:
                raise ValueError(f"conductor {c.name!r}: unknown shape {type(s).__name__}")
        poly = shapely.union_all(pieces) if pieces else shapely.Polygon()
        whole = shapely.union_all([poly, *lines])
        if c.role in (ROLE_SIGNAL, ROLE_FLOATING):
            if not shapely.contains_properly(box, whole):
                raise ValueError(f"{c.role} conductor {c.name!r} must lie inside the domain box, "
                                 "not on or across its boundary (the box is 0 V)")
        else:
            if not box.intersects(whole) or box.intersection(whole).is_empty:
                raise ValueError(f"reference conductor {c.name!r} lies outside the domain box")
            if not box.covers(whole):
                warnings.append(f"reference conductor {c.name!r} clipped to the domain box")
                poly = shapely.union_all([g for g in _parts(poly.intersection(box))
                                          if g.geom_type == "Polygon"] or [shapely.Polygon()])
                lines = [g for line in lines for g in _parts(line.intersection(box))
                         if g.geom_type == "LineString" and g.length > 0]
            if poly.is_empty and not lines:
                raise ValueError(f"reference conductor {c.name!r} has no copper inside the domain box")
        for line in lines:
            if not poly.is_empty and shapely.relate_pattern(line, poly, "T********"):
                raise ValueError(f"conductor {c.name!r}: a segment runs inside its own polygon")
        polys.append(poly)
        segs.append(lines)
    signals = [i for i, c in enumerate(section.conductors) if c.role == ROLE_SIGNAL]
    if not signals:
        raise ValueError("the cross-section has no signal conductor")
    copper = [shapely.union_all([polys[i], *segs[i]]) for i in range(len(polys))]
    for i in range(len(copper)):
        for j in range(i + 1, len(copper)):
            if shapely.distance(copper[i], copper[j]) <= TOUCH_MM:
                raise ValueError(f"conductors {names[i]!r} and {names[j]!r} touch or overlap")
    for i in range(len(copper)):
        for j in range(len(copper)):
            if i != j and not polys[j].is_empty and any(
                    shapely.relate_pattern(line, polys[j], "T********") for line in segs[i]):
                raise ValueError(f"a segment of {names[i]!r} runs inside {names[j]!r}")
    bands = sorted(section.dielectrics, key=lambda d: d.z0_mm)
    for d in bands:
        if not d.z0_mm < d.z1_mm:
            raise ValueError(f"dielectric band {d.name or d}: z0 must be < z1")
        if not d.epsilon_r >= 1.0:
            raise ValueError(f"dielectric band {d.name or d}: epsilon_r must be >= 1")
        if not d.loss_tangent >= 0.0:
            raise ValueError(f"dielectric band {d.name or d}: loss_tangent must be >= 0")
    for lo, hi in zip(bands, bands[1:]):
        if hi.z0_mm < lo.z1_mm:
            raise ValueError(f"dielectric bands {lo.name or lo} and {hi.name or hi} overlap")
    floating = [i for i, c in enumerate(section.conductors) if c.role == ROLE_FLOATING]
    references = [i for i, c in enumerate(section.conductors) if c.role == ROLE_REFERENCE]
    coats = [(coat, _coat_region(coat, polys, segs, box, section.box)) for coat in section.coats]
    for (a, ra), (b, rb) in ((p, q) for k, p in enumerate(coats) for q in coats[k + 1:]):
        if ra.intersection(rb).area > 0:
            raise ValueError(f"conformal coats {a.name or a} and {b.name or b} overlap")
    return _Prepared(section, signals, references, polys, segs, box, bands, warnings, floating, coats)


def _coat_region(coat: ConformalCoat, polys: Sequence[object], segs: Sequence[Sequence[object]], box,
                 b: DomainBox):
    """The region of a conformal coat (module docstring): the flat layer on the surface and every copper
    outline beyond the surface offset outward by the thickness (mitred), copper excluded, in the box."""
    s, t = coat.surface_z_mm, coat.thickness_mm
    if coat.side not in COAT_SIDES:
        raise ValueError(f"coat {coat.name or coat}: side must be one of {COAT_SIDES}, not {coat.side!r}")
    if not (math.isfinite(t) and t > 0):
        raise ValueError(f"coat {coat.name or coat}: thickness_mm must be > 0, not {t!r}")
    if not coat.epsilon_r >= 1.0 or not coat.loss_tangent >= 0.0:
        raise ValueError(f"coat {coat.name or coat}: epsilon_r must be >= 1 and loss_tangent >= 0")
    if not b.z0_mm < s < b.z1_mm:
        raise ValueError(f"coat {coat.name or coat}: its surface z {s} mm is not inside the domain box")
    if coat.side == "top":
        half = shapely.box(b.x0_mm, s, b.x1_mm, b.z1_mm)
        flat = shapely.box(b.x0_mm, s, b.x1_mm, min(s + t, b.z1_mm))
    else:
        half = shapely.box(b.x0_mm, b.z0_mm, b.x1_mm, s)
        flat = shapely.box(b.x0_mm, max(s - t, b.z0_mm), b.x1_mm, s)
    copper_polys = shapely.union_all([p for p in polys if not p.is_empty] or [shapely.Polygon()])
    copper_lines = [line for lines in segs for line in lines]
    beyond = shapely.union_all([copper_polys.intersection(half)]
                               + [line.intersection(half) for line in copper_lines])
    grown = (shapely.buffer(beyond, t, join_style="mitre", cap_style="square") if not beyond.is_empty
             else shapely.Polygon())
    region = shapely.union_all([flat, grown.intersection(half)]).difference(copper_polys).intersection(box)
    return shapely.union_all([g for g in _parts(region) if g.geom_type == "Polygon" and g.area > 0]
                             or [shapely.Polygon()])


def _feature_mm(prep: _Prepared) -> float:
    """The smallest signal feature: per polygon the smaller side of its bounding box, per segment its
    zero thickness (so a section with a signal segment takes the h_near floor)."""
    sizes = []
    for i in prep.signals:
        for g in _parts(prep.polys[i]):
            x0, z0, x1, z1 = g.bounds
            sizes.append(min(x1 - x0, z1 - z0))
        sizes.extend(0.0 for _ in prep.segs[i])
    return min(sizes)


def _resolve(settings: MeshSettings, prep: _Prepared) -> Tuple[MeshSettings, List[str]]:
    notes = []
    h_near = settings.h_near_mm
    if h_near is None:
        h_near = float(np.clip(_feature_mm(prep) / DEFAULT_FEATURE_DIVISIONS, DEFAULT_H_NEAR_MIN_MM,
                               DEFAULT_H_NEAR_MAX_MM))
        notes.append(f"h_near_mm {h_near:.6g} (default: the smallest signal feature / "
                     f"{DEFAULT_FEATURE_DIVISIONS:g}, clipped to {DEFAULT_H_NEAR_MIN_MM:g}-"
                     f"{DEFAULT_H_NEAR_MAX_MM:g} mm; a zero-thickness segment counts as 0)")
    h_far = settings.h_far_mm
    if h_far is None:
        b = prep.section.box
        h_far = max(max(b.x1_mm - b.x0_mm, b.z1_mm - b.z0_mm) / DEFAULT_SPAN_DIVISIONS, 4 * h_near)
        notes.append(f"h_far_mm {h_far:.6g} (default: the box's larger side / {DEFAULT_SPAN_DIVISIONS:g}, "
                     "at least 4·h_near)")
    if not (h_near > 0 and h_far >= h_near):
        raise ValueError(f"mesh sizes must satisfy 0 < h_near_mm <= h_far_mm, not {h_near}, {h_far}")
    if not settings.grading > 0:
        raise ValueError(f"grading must be > 0, not {settings.grading}")
    if not 0 < settings.min_angle_deg <= 34:
        raise ValueError(f"min_angle_deg must be in (0, 34], not {settings.min_angle_deg}")
    return replace(settings, h_near_mm=h_near, h_far_mm=h_far), notes


def _snap(a: np.ndarray) -> np.ndarray:
    return np.round(a * (1 / GRID_MM)) / (1 / GRID_MM)


def _pslg(prep: _Prepared, s: MeshSettings, walls: Sequence[object] = ()):
    """The planar straight-line graph: (vertices (V, 2), segments (S, 2), owner per segment (−1 a
    dielectric interface, k conductor k, len(conductors) the box), hole seeds (H, 2)). ``walls``: polygons
    whose outlines are mesh edges too, outside the copper (:func:`solve_vacuum_nested`'s inner boxes;
    owner −1)."""
    b = prep.section.box
    lines = [prep.box.exterior]
    split = OUTLINE_SPLIT * s.h_near_mm
    all_polys = shapely.union_all([p for p in prep.polys if not p.is_empty])
    fine = set(prep.meshed_as_signal)
    for i, (poly, segs) in enumerate(zip(prep.polys, prep.segs)):
        signal = i in fine
        for g in _parts(poly):
            for ring in (g.exterior, *g.interiors):
                lines.append(shapely.segmentize(ring, split) if signal else ring)
        lines.extend(shapely.segmentize(line, split) if signal else line for line in segs)
    for z in sorted({z for d in prep.bands for z in (d.z0_mm, d.z1_mm)}):
        if b.z0_mm < z < b.z1_mm:
            lines.append(shapely.LineString([(b.x0_mm, z), (b.x1_mm, z)]).difference(all_polys))
    for _, region in prep.coats:
        if not region.is_empty:
            lines.append(region.boundary.difference(all_polys))
    lines.extend(w.exterior.difference(all_polys) for w in walls)
    noded = shapely.union_all([g for g in lines if not g.is_empty], grid_size=GRID_MM)
    pairs = []
    for g in _parts(noded):
        if g.geom_type in ("LineString", "LinearRing"):
            c = np.asarray(g.coords)
            pairs.append(np.stack([c[:-1], c[1:]], axis=1))
    seg_xy = _snap(np.concatenate(pairs))
    verts, inv = np.unique(seg_xy.reshape(-1, 2), axis=0, return_inverse=True)
    idx = inv.reshape(-1, 2)
    idx = idx[idx[:, 0] != idx[:, 1]]
    idx = np.unique(np.sort(idx, axis=1), axis=0)
    # Owner of each segment, by its midpoint against the (unsnapped) outlines.
    mid = shapely.points(verts[idx].mean(axis=1))
    n_c = len(prep.polys)
    owner = np.full(len(idx), -1)
    for k in range(n_c):
        outline = shapely.union_all([g.boundary for g in _parts(prep.polys[k])] + prep.segs[k])
        hit = shapely.dwithin(outline, mid, _TAG_MM)
        if np.any(hit & (owner >= 0)):
            raise ValueError(f"conductor {prep.section.conductors[k].name!r} shares an outline with "
                             "another conductor")
        owner[hit] = k
    on_box = shapely.dwithin(prep.box.exterior, mid, _TAG_MM)
    owner[on_box & (owner < 0)] = n_c
    seeds = [g.representative_point().coords[0] for p in prep.polys for g in _parts(p)]
    return verts, idx, owner, np.asarray(seeds, dtype=float).reshape(-1, 2)


def _backend():
    """The rust meshing backend through the protocol (spec D2)."""
    return registry.get(MESHER)


def _mesh(prep: _Prepared, s: MeshSettings, walls: Sequence[object] = ()):
    verts, segs, owner, seeds = _pslg(prep, s, walls)
    signal_copper = shapely.union_all([g for i in prep.meshed_as_signal
                                       for g in (prep.polys[i], *prep.segs[i]) if not g.is_empty])
    h_near, h_far, grading = s.h_near_mm, s.h_far_mm, s.grading

    def size(xy: np.ndarray) -> np.ndarray:
        d = shapely.distance(signal_copper, shapely.points(np.asarray(xy, dtype=float)))
        return np.clip(h_near + grading * d, h_near, h_far)

    max_area = math.sqrt(3) / 4 * h_far * h_far
    tri = _backend().triangulate(verts, segs, seeds, max_area, s.min_angle_deg,
                                 SizeField("sampled", max_area, source=size), np.zeros((0, 2)),
                                 first_cap=int(s.max_steiner_points))
    if tri.status != STATUS_OK:
        raise CrossSectionMeshError(tri.status, tri.info)
    pts, tris = np.asarray(tri.pts, dtype=float), np.asarray(tri.tris, dtype=np.int64)
    if len(tris) == 0:
        raise CrossSectionMeshError("no triangles", tri.info)
    used = np.unique(tris)
    remap = np.full(len(pts), -1)
    remap[used] = np.arange(len(used))
    pts, tris = pts[used], remap[tris]
    return pts, tris, verts, segs, owner, tri.info or {}


def _node_owner(pts: np.ndarray, tris: np.ndarray, verts, segs, owner, prep: _Prepared) -> np.ndarray:
    """Per mesh node: the conductor index on whose PSLG segments it lies, len(conductors) for the box,
    −1 for a free node. Every node on the mesh's boundary must be fixed."""
    n_c = len(prep.polys)
    tagged = np.flatnonzero(owner >= 0)
    tree = shapely.STRtree(shapely.linestrings(verts[segs[tagged]]))
    node_i, seg_i = tree.query(shapely.points(pts), predicate="dwithin", distance=_ON_SEGMENT_MM)
    who = owner[tagged[seg_i]]
    node = np.full(len(pts), n_c + 1)
    np.minimum.at(node, node_i, who)                    # a conductor before the box
    top = np.full(len(pts), -1)
    np.maximum.at(top, node_i, np.where(who < n_c, who, -1))
    clash = (top >= 0) & (node < n_c) & (top != node)
    if np.any(clash):
        raise ValueError("a mesh node lies on two conductors")
    node[node == n_c + 1] = -1
    edges = np.sort(np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]), axis=1)
    keys = edges[:, 0].astype(np.int64) * len(pts) + edges[:, 1]      # one integer per edge (fast unique)
    uniq, count = np.unique(keys, return_counts=True)
    boundary = uniq[count == 1]
    loose = np.unique(np.concatenate([boundary // len(pts), boundary % len(pts)]))
    loose = loose[node[loose] < 0]
    if len(loose):
        x, z = pts[loose[0]]
        raise RuntimeError(f"{len(loose)} mesh boundary node(s) on no conductor or box, e.g. at "
                           f"({x:.6f}, {z:.6f}) mm: the mesh does not close on the copper")
    return node


def _check_mesh(pts: np.ndarray, tris: np.ndarray, prep: _Prepared) -> np.ndarray:
    """Triangle areas (mm²); raises on a zero-area triangle or one inside copper."""
    x, z = pts[tris, 0], pts[tris, 1]
    area2 = (x[:, 1] - x[:, 0]) * (z[:, 2] - z[:, 0]) - (x[:, 2] - x[:, 0]) * (z[:, 1] - z[:, 0])
    if np.any(area2 == 0):
        raise RuntimeError(f"{int(np.sum(area2 == 0))} zero-area triangle(s) in the cross-section mesh")
    cent = pts[tris].mean(axis=1)
    for k, poly in enumerate(prep.polys):
        if not poly.is_empty and np.any(shapely.contains_xy(poly, cent[:, 0], cent[:, 1])):
            raise RuntimeError(f"the mesh covers the copper of {prep.section.conductors[k].name!r}")
    return 0.5 * np.abs(area2)


# ---- FEM ---------------------------------------------------------------------------------------------


def _element_matrices(pts: np.ndarray, tris: np.ndarray, area: np.ndarray) -> np.ndarray:
    """(M, 3, 3): (b bᵀ + c cᵀ)/(4A) per triangle (dimensionless)."""
    x, z = pts[tris, 0], pts[tris, 1]
    b = np.stack([z[:, 1] - z[:, 2], z[:, 2] - z[:, 0], z[:, 0] - z[:, 1]], axis=1)
    c = np.stack([x[:, 2] - x[:, 1], x[:, 0] - x[:, 2], x[:, 1] - x[:, 0]], axis=1)
    return (b[:, :, None] * b[:, None, :] + c[:, :, None] * c[:, None, :]) / (4 * area)[:, None, None]


def _assemble(ke: np.ndarray, tris: np.ndarray, weight: np.ndarray, n: int) -> csr_matrix:
    rows = np.repeat(tris, 3, axis=1).ravel()
    cols = np.tile(tris, (1, 3)).ravel()
    return coo_matrix(((ke * weight[:, None, None]).ravel(), (rows, cols)), shape=(n, n)).tocsr()


def _materials(cent: np.ndarray, bands: Sequence[DielectricBand],
               coats: Sequence[Tuple[ConformalCoat, object]] = ()):
    """εr and tanδ per triangle by its centroid (x, z): the bands, then the coats over them."""
    cent_z = cent[:, 1]
    er = np.ones(len(cent_z))
    tand = np.zeros(len(cent_z))
    for d in bands:
        inside = (cent_z > d.z0_mm) & (cent_z < d.z1_mm)
        er[inside] = d.epsilon_r
        tand[inside] = d.loss_tangent
    for coat, region in coats:
        if region.is_empty:
            continue
        inside = shapely.contains_xy(region, cent[:, 0], cent_z)
        er[inside] = coat.epsilon_r
        tand[inside] = coat.loss_tangent
    return er, tand


def _factor(kff: csr_matrix):
    """One LU of an SPD stiffness block: SuperLU in its symmetric mode (minimum degree on A + Aᵀ, the
    diagonal as pivot, no pivoting), as the engine's ``superlu_order`` factorizes its SPD systems."""
    try:
        return splu(kff.tocsc(), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0,
                    options={"SymmetricMode": True})
    except RuntimeError as e:
        raise RuntimeError(f"cross-section stiffness matrix is singular ({e}): a meshed region "
                           "touches no conductor") from None


def _potentials(k: csr_matrix, free: np.ndarray, fixed: np.ndarray, phi_fixed: np.ndarray) -> np.ndarray:
    """Φ (n, N): one LU of K_ff, N right-hand sides. K_ff is symmetric positive definite (a
    Dirichlet-held Laplacian, ε > 0)."""
    kf = k[free]
    lu = _factor(kf[:, free])
    x = _solved(lu, kf[:, fixed], phi_fixed)
    del lu, kf                          # the factor is freed before the dense Φ is made (memory only)
    phi = np.zeros((k.shape[0], phi_fixed.shape[1]))
    phi[fixed] = phi_fixed
    phi[free] = x
    return phi


def _solved(lu, k_fixed: csr_matrix, phi_fixed: np.ndarray) -> np.ndarray:
    """The factor's solution for the right-hand sides −K_f·Φ_fixed (made in place: one dense array)."""
    rhs = np.asarray(k_fixed @ phi_fixed)
    np.negative(rhs, out=rhs)
    return lu.solve(rhs)


def _potentials_floating(k: csr_matrix, free: np.ndarray, fixed: np.ndarray, phi_fixed: np.ndarray,
                         floating: Sequence[np.ndarray]) -> Tuple[np.ndarray, np.ndarray]:
    """Φ (n, N) and the floating conductors' potentials (F, N): each floating conductor's nodes merged
    into one free unknown (K' = Pᵀ K P; module docstring), so its net charge, the residual of that
    unknown, is zero. K'_ff is SPD (P has full column rank)."""
    n, nf = k.shape[0], len(free)
    rows = np.concatenate([free, *floating])
    cols = np.concatenate([np.arange(nf), *[np.full(len(g), nf + j) for j, g in enumerate(floating)]])
    p = csr_matrix((np.ones(len(rows)), (rows, cols)), shape=(n, nf + len(floating)))
    kp = csr_matrix(p.T @ k)
    lu = _factor(kp @ p)
    red = _solved(lu, kp[:, fixed], phi_fixed)
    del lu, kp
    phi = np.asarray(p @ red)
    phi[fixed] = phi_fixed
    return phi, red[nf:]


def _asymmetry(c: np.ndarray) -> float:
    return float(np.max(np.abs(c - c.T)) / np.max(np.abs(c)))


def _positive_definite(c: np.ndarray, what: str) -> None:
    eig = np.linalg.eigvalsh(0.5 * (c + c.T))
    if not np.all(eig > 0):
        raise RuntimeError(f"{what} is not positive definite (eigenvalues {eig.tolist()} F/m)")


ASSUMPTIONS = (
    "quasi-TEM: 2D electrostatics ∇·(ε∇φ) = 0 in the cut; perfect conductors; non-magnetic media (μ = μ0)",
    "L = μ0ε0·C0⁻¹: external inductance only (internal inductance and conductor loss neglected)",
    f"the domain box is held at 0 V and counted as a reference ({BOX_NAME!r}): an artificial truncation",
    "outside the dielectric bands the medium is vacuum (εr 1, tanδ 0)",
    "C_tand = Φᵀ K(ε·tanδ) Φ: energy-weighted, frequency-independent tanδ; for loss estimates only",
    "geometry snap-rounded to the 1 nm grid (the rust mesher's resolution floor)",
    "P1 triangles; ε per triangle by its centroid; one mesh, no error estimate in a single solve "
    "(error control: xsection_accuracy)",
)
FLOATING_ASSUMPTION = (
    "floating conductors: charge-neutral at an unknown potential (each one's nodes merged into one free "
    "unknown: zero net charge), eliminated from the matrices, not grounded; meshed as signal conductors")
COAT_ASSUMPTION = (
    "a flat layer on the bare surface and every copper outline beyond the surface offset outward by the "
    "thickness (mitred corners, normal thickness on a slanted side), copper excluded; over the dielectric "
    "bands")


#: Triangles per block of :func:`_field_edge_mm` (each triangle's sum is its own: the same bits).
_ENERGY_BLOCK = 20_000


def _field_edge_mm(pts: np.ndarray, tris: np.ndarray, ke: np.ndarray, eps: np.ndarray,
                   phi: np.ndarray) -> float:
    """Each triangle's longest edge (mm), averaged with the triangle's share of the field energy
    φ_eᵀ (ε_e K_e) φ_e summed over the excitations (the columns of phi)."""
    energy = np.empty(len(tris))
    for i in range(0, len(tris), _ENERGY_BLOCK):      # (T, 3, N) at once was the solve's peak memory
        at = slice(i, i + _ENERGY_BLOCK)
        pe = phi[tris[at]]                                          # (block, 3, N)
        energy[at] = np.einsum("tin,tij,tjn->t", pe, ke[at] * eps[at, None, None], pe)
    x = pts[tris]
    longest = np.max(np.stack([np.linalg.norm(x[:, 1] - x[:, 0], axis=1),
                               np.linalg.norm(x[:, 2] - x[:, 1], axis=1),
                               np.linalg.norm(x[:, 0] - x[:, 2], axis=1)], axis=1), axis=1)
    return float(np.sum(energy * longest) / np.sum(energy))


def _surface_charge(pts: np.ndarray, tris: np.ndarray, node: np.ndarray, q0: np.ndarray,
                    section: CrossSection, signals: Sequence[int]) -> SurfaceCharge:
    """:class:`SurfaceCharge` from the vacuum residual ``q0`` of the nodes on a conductor or the box (one row
    per node with ``node`` >= 0, in node order; N columns): each with half the length of every mesh-boundary
    edge (an edge of one triangle) it ends."""
    edges = np.sort(np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]), axis=1)
    keys = edges[:, 0].astype(np.int64) * len(pts) + edges[:, 1]
    uniq, count = np.unique(keys, return_counts=True)
    boundary = uniq[count == 1]
    a, b = boundary // len(pts), boundary % len(pts)
    half = 0.5 * np.linalg.norm(pts[a] - pts[b], axis=1)
    dual = np.zeros(len(pts))
    np.add.at(dual, a, half)
    np.add.at(dual, b, half)
    on = np.flatnonzero(node >= 0)

    def frozen(x: np.ndarray) -> np.ndarray:
        x = np.array(x, dtype=float if x.dtype.kind == "f" else np.int64)
        x.setflags(write=False)
        return x

    return SurfaceCharge(conductor_names=tuple(c.name for c in section.conductors) + (BOX_NAME,),
                         excitation_conductor=tuple(int(i) for i in signals), owner=frozen(node[on]),
                         xz_mm=frozen(pts[on]), dual_length_mm=frozen(dual[on]),
                         charge_f_per_m=frozen(q0))


def solve(section: CrossSection, settings: MeshSettings = MeshSettings()) -> CrossSectionResult:
    """Maxwell C, C0, L and C_tanδ (per metre) of the signal conductors of ``section`` (floating
    conductors eliminated, conformal coats meshed: see the module docstring).

    Raises ValueError on ambiguous input (overlapping bands or conductors, a signal conductor on or
    outside the box, no signal conductor, an unknown role), :class:`CrossSectionMeshError` when the
    mesher's status is not "ok", RuntimeError when the mesh or the matrices fail a check (copper
    meshed, a boundary node on no conductor, C not positive definite)."""
    t0 = time.perf_counter()
    prep = _prepare(section)
    s, notes = _resolve(settings, prep)
    pts, tris, verts, segs, owner, info = _mesh(prep, s)
    area = _check_mesh(pts, tris, prep)
    node = _node_owner(pts, tris, verts, segs, owner, prep)
    t_mesh = time.perf_counter()

    n_c = len(prep.polys)
    for i in prep.meshed_as_signal:
        if not np.any(node == i):
            raise RuntimeError(f"{section.conductors[i].role} conductor {section.conductors[i].name!r} has "
                               "no mesh node")
    ke = _element_matrices(pts, tris, area)
    er, tand = _materials(pts[tris].mean(axis=1), prep.bands, prep.coats)
    k_d = _assemble(ke, tris, epsilon_0 * er, len(pts))
    k_0 = _assemble(ke, tris, np.full(len(tris), epsilon_0), len(pts))
    k_t = _assemble(ke, tris, epsilon_0 * er * tand, len(pts))
    floats = np.zeros(n_c + 1, dtype=bool)
    floats[prep.floating] = True
    on_float = (node >= 0) & floats[node]
    fixed = np.flatnonzero((node >= 0) & ~on_float)
    free = np.flatnonzero(node < 0)
    float_nodes = [np.flatnonzero(node == i) for i in prep.floating]
    groups = prep.signals + prep.references + [n_c]               # rows of the charge sums
    row = np.empty(n_c + 1, dtype=np.int64)
    row[groups] = np.arange(len(groups))
    # The charge is read on the conductors' and the box's nodes only (``on``): the residual's other rows are
    # never made (a dense row per mesh node), and each excitation set is dropped once read.
    on = np.flatnonzero(node >= 0)
    member = csr_matrix((np.ones(len(fixed)), (row[node[fixed]], np.searchsorted(on, fixed))),
                        shape=(len(groups), len(on)))
    phi_fixed = (node[fixed][:, None] == np.asarray(prep.signals)[None, :]).astype(float)
    t_asm = time.perf_counter()

    n_s = len(prep.signals)
    v_float = None
    if float_nodes:
        phi_d, v_float = _potentials_floating(k_d, free, fixed, phi_fixed, float_nodes)
    else:
        phi_d = _potentials(k_d, free, fixed, phi_fixed)
    q_d = member @ np.asarray(k_d[on] @ phi_d)                      # (groups, N): charge per conductor
    c_tand = phi_d.T @ np.asarray(k_t @ phi_d)
    field_edge = _field_edge_mm(pts, tris, ke, epsilon_0 * er, phi_d)
    del phi_d, k_d, k_t, ke
    if float_nodes:
        phi_0, _ = _potentials_floating(k_0, free, fixed, phi_fixed, float_nodes)
    else:
        phi_0 = _potentials(k_0, free, fixed, phi_fixed)
    q0_nodes = np.asarray(k_0[on] @ phi_0)                          # (on, N): the vacuum residual per node
    del phi_0
    q_0 = member @ q0_nodes
    c, c0 = q_d[:n_s], q_0[:n_s]
    _positive_definite(c, "C")
    _positive_definite(c0, "C0")
    ell = mu_0 * epsilon_0 * np.linalg.inv(c0)
    balance = float(np.max(np.abs(q_d.sum(axis=0)) / np.diag(c)))
    t_end = time.perf_counter()

    warnings = list(prep.warnings)
    asym, asym0 = _asymmetry(c), _asymmetry(c0)
    for what, a in (("C", asym), ("C0", asym0)):
        if a > ASYMMETRY_WARN:
            warnings.append(f"{what} asymmetric by {a:.3g} of max|{what}| (above {ASYMMETRY_WARN:g})")
    mesh = MeshStats(backend=MESHER, status=STATUS_OK, nodes=len(pts), triangles=len(tris),
                     fixed_nodes=len(fixed), pslg_vertices=len(verts), pslg_segments=len(segs), info=info,
                     field_edge_mm=field_edge)
    names = [section.conductors[i].name for i in prep.references] + [BOX_NAME]
    extra = []
    if prep.floating:
        extra.append(FLOATING_ASSUMPTION)
    for coat, _ in prep.coats:
        extra.append(f"conformal coat {coat.name or coat.side}: {coat.thickness_mm:g} mm, εr "
                     f"{coat.epsilon_r:g}, tanδ {coat.loss_tangent:g}, on the {coat.side} surface at z "
                     f"{coat.surface_z_mm:g} mm: {COAT_ASSUMPTION}")
    return CrossSectionResult(
        names=tuple(section.conductors[i].name for i in prep.signals),
        nets=tuple(section.conductors[i].net for i in prep.signals),
        c_f_per_m=c, c0_f_per_m=c0, l_h_per_m=ell, c_tand_f_per_m=c_tand,
        reference_names=tuple(names), c_to_reference_f_per_m=-q_d[n_s:].T,
        c_asymmetry_rel=asym, c0_asymmetry_rel=asym0, charge_balance_rel=balance,
        mesh=mesh, settings=s,
        timing_s={"mesh_s": t_mesh - t0, "assemble_s": t_asm - t_mesh, "solve_s": t_end - t_asm,
                  "total_s": t_end - t0},
        assumptions=ASSUMPTIONS + tuple(extra) + tuple(f"mesh: {n}" for n in notes),
        warnings=tuple(warnings), c0_to_reference_f_per_m=-q_0[n_s:].T,
        floating_names=tuple(section.conductors[i].name for i in prep.floating),
        floating_potential_v=v_float,
        vacuum_surface=_surface_charge(pts, tris, node, q0_nodes, section, prep.signals))


@dataclass(frozen=True, eq=False)
class VacuumSolve:
    """One vacuum solve (:func:`solve_vacuum_nested`): the signal conductors' ``names``, C0 (F/m) and the
    charge on the copper and the box (:class:`SurfaceCharge`), as :class:`CrossSectionResult` has them;
    the domain ``box`` it was solved in, the ``nodes`` of its part of the mesh and ``field_edge_mm``
    (:class:`MeshStats`', with the vacuum field)."""
    names: Tuple[str, ...]
    c0_f_per_m: np.ndarray
    vacuum_surface: SurfaceCharge
    box: DomainBox
    nodes: int
    field_edge_mm: float


def solve_vacuum_nested(section: CrossSection, inner: Sequence[DomainBox] = (),
                        settings: MeshSettings = MeshSettings()) -> Tuple[VacuumSolve, ...]:
    """The vacuum solve of ``section`` in each box of ``inner`` and in its own box, on ONE mesh: the
    section's box is meshed once with the inner boxes' walls as mesh edges, and each inner box takes the
    triangles inside it, its wall at 0 V. So what changes from one box to the next is the domain only: the
    mesh at the copper is the same, node by node, and its noise cancels in the differences (the skin
    factor's box check, :mod:`coppernicus.engine.si.loss`). The dielectrics and coats are left out (they
    are not in the vacuum field), so their interfaces do not refine the mesh. Each inner box must hold
    every signal and floating conductor and lie strictly inside the section's box. Raises as
    :func:`solve`."""
    section = replace(section, dielectrics=(), coats=())
    prep = _prepare(section)
    s, _ = _resolve(settings, prep)
    walls = [shapely.box(b.x0_mm, b.z0_mm, b.x1_mm, b.z1_mm) for b in inner]
    for b, w in zip(inner, walls):
        if not shapely.contains_properly(prep.box, w):
            raise ValueError(f"the inner box {b} must lie strictly inside the section's box {section.box}")
        for i in prep.meshed_as_signal:
            if not shapely.contains_properly(w, shapely.union_all([prep.polys[i], *prep.segs[i]])):
                raise ValueError(f"conductor {section.conductors[i].name!r} must lie inside the inner box "
                                 f"{b}")
    pts, tris, verts, segs, owner, _ = _mesh(prep, s, walls)
    area = _check_mesh(pts, tris, prep)
    ke = _element_matrices(pts, tris, area)
    cent = pts[tris].mean(axis=1)
    mid = shapely.points(verts[segs].mean(axis=1))
    n_c = len(prep.polys)
    out = []
    for b, wall in (*zip(inner, walls), (section.box, prep.box)):
        inside = shapely.contains_xy(wall, cent[:, 0], cent[:, 1])
        used, local = np.unique(tris[inside], return_inverse=True)
        p, t = pts[used], local.reshape(-1, 3)
        own = np.where(owner == n_c, -1, owner)                 # this solve's box is ``wall``, set next
        own[(own < 0) & shapely.dwithin(wall.exterior, mid, _TAG_MM)] = n_c
        node = _node_owner(p, t, verts, segs, own, prep)
        for i in prep.meshed_as_signal:
            if not np.any(node == i):
                raise RuntimeError(f"conductor {section.conductors[i].name!r} has no mesh node")
        k_0 = _assemble(ke[inside], t, np.full(len(t), epsilon_0), len(p))
        floats = np.zeros(n_c + 1, dtype=bool)
        floats[prep.floating] = True
        fixed = np.flatnonzero((node >= 0) & ~floats[node])
        free = np.flatnonzero(node < 0)
        phi_fixed = (node[fixed][:, None] == np.asarray(prep.signals)[None, :]).astype(float)
        if prep.floating:
            phi, _ = _potentials_floating(k_0, free, fixed, phi_fixed,
                                          [np.flatnonzero(node == i) for i in prep.floating])
        else:
            phi = _potentials(k_0, free, fixed, phi_fixed)
        on = np.flatnonzero(node >= 0)                          # the charge is read on these nodes only
        q0 = np.asarray(k_0[on] @ phi)
        c0 = np.stack([q0[node[on] == i].sum(axis=0) for i in prep.signals])
        _positive_definite(c0, "C0")
        out.append(VacuumSolve(tuple(section.conductors[i].name for i in prep.signals), c0,
                               _surface_charge(p, t, node, q0, section, prep.signals), b, len(p),
                               _field_edge_mm(p, t, ke[inside], np.full(len(t), epsilon_0), phi)))
    return tuple(out)


def resolved(section: CrossSection, settings: MeshSettings = MeshSettings()) -> MeshSettings:
    """The settings :func:`solve` would use on ``section`` (the defaults resolved), without solving."""
    return _resolve(settings, _prepare(section))[0]
