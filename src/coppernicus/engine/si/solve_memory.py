"""The memory one 2D cross-section solve takes, estimated from its cut before it is meshed.

Used twice: the service chooses an extraction's worker count from its largest cut
(:func:`coppernicus.service.si.extraction_estimate`), and the extractor's pool admits its jobs by it
(:class:`coppernicus.engine.si.extract._Runner`). It never changes a number of a result.

**The mesh nodes** (:func:`predicted_nodes`). The mesher's element edge is h(d) = h_near + g·d at a distance d
from the signal copper (the line, its neighbours, the floating islands), at most h_far
(:class:`~coppernicus.engine.si.xsection.MeshSettings`; refining by f divides h by f). A mesh of edge h has
2/√3 nodes per h² of area, so, with ∫ dA/h² taken over a strip along the copper's outlines (length P), a
sector at the corners of each of its M shapes, and the rest of the box (area A):

    n ≈ 2/√3 · [ f²·a·P·(1/h_near − 1/h_far)/g
               + f²·b·M·2π/g²·(ln(h_far/h_near) − 1 + h_near/h_far)
               + c·A/h_far² ]

a, b and c are fitted (:data:`NODE_FACTORS`): strips of close conductors overlap, and the minimum angle adds
nodes at narrow gaps. On the 2h meshes of 330 cuts of a dense private board the estimate was 0.96 to 1.24 of
the nodes for nine cuts in ten (0.82 to 1.43 at the extremes); 0.91 to 1.08 on 15 synthetic solves (1.36 on
a sixteenth, the smallest).

**The bytes** (:func:`solve_bytes`): the mesh and its matrices (∝ n), the potentials, one column per signal
conductor (∝ n·N), and the sparse factor (fill-in ∝ n^1.28 with its minimum-degree order), fitted to the peak
memory of 16 synthetic solves (7,000 to 1.1 M nodes, 3 to 81 signal conductors; macOS arm64, a pool worker's
allocator settings, :func:`coppernicus.engine.si.extract._new_pool`): 0.89 to 1.31 of the measured peak above
50,000 nodes.
"""

from __future__ import annotations

import math
import sys

from coppernicus.engine.si.sections import ROLE_FLOATING, ROLE_NEIGHBOUR, Cut
from coppernicus.engine.si.xsection import (
    DEFAULT_FEATURE_DIVISIONS,
    DEFAULT_H_NEAR_MAX_MM,
    DEFAULT_H_NEAR_MIN_MM,
    DEFAULT_SPAN_DIVISIONS,
    MeshSettings,
)

#: The fitted factors of the outline, corner and far terms (module docstring).
NODE_FACTORS = (1.82, 0.81, 2.34)
#: A solving process before its first mesh (bytes), then per node, per node and signal conductor, and per
#: node^FILL_EXPONENT (the sparse factor): fitted (module docstring).
BASE_BYTES = 100 * 2 ** 20
BYTES_PER_NODE = 665.0
BYTES_PER_NODE_AND_SIGNAL = 9.8
FILL_BYTES = 29.7
FILL_EXPONENT = 1.28
#: A solve in the calling process (one worker) on macOS, against :func:`solve_bytes`: the allocator keeps
#: freed blocks there, as a pool worker does not (measured 1.5 to 2.3 times on 5 synthetic cuts); 1 elsewhere.
ONE_PROCESS_FACTOR = 2.3 if sys.platform == "darwin" else 1.0


def predicted_nodes(cut: Cut, mesh: MeshSettings, refinement: float = 1.0) -> tuple:
    """(the nodes of ``cut``'s mesh at ``mesh`` refined by ``refinement``, its signal conductors), estimated
    without building or meshing it (module docstring)."""
    clipped = {id(c) for c in cut.clipped()}
    held = {c.net for c in cut.copper if c.role == ROLE_NEIGHBOUR and id(c) in clipped}
    signal = [cut.signal] + [c for c in cut.copper if c.role == ROLE_NEIGHBOUR and c.net not in held]
    fine = signal + [c for c in cut.copper if c.role == ROLE_FLOATING and id(c) not in clipped]
    near = mesh.h_near_mm
    if near is None:
        feature = min(min(c.u1_mm - c.u0_mm, c.z1_mm - c.z0_mm) for c in signal)
        near = min(max(feature / DEFAULT_FEATURE_DIVISIONS, DEFAULT_H_NEAR_MIN_MM), DEFAULT_H_NEAR_MAX_MM)
    lo, hi = cut.window_mm
    zs = [z for c in cut.all_copper() for z in (c.z0_mm, c.z1_mm)]
    zs += [z for b in cut.dielectrics for z in (b.z0_mm, b.z1_mm)]
    width, height = hi - lo, max(zs) - min(zs) + (hi - lo)       # the box: half the window up and down
    far = mesh.h_far_mm
    if far is None:
        far = max(max(width, height) / DEFAULT_SPAN_DIVISIONS, 4 * near)
    g = mesh.grading
    outline = sum(2.0 * (c.u1_mm - c.u0_mm + c.z1_mm - c.z0_mm) for c in fine)
    strip = outline * (1.0 / near - 1.0 / far) / g
    corners = len(fine) * 2.0 * math.pi / g ** 2 * (math.log(far / near) - 1.0 + near / far)
    a, b, c_far = NODE_FACTORS
    nodes = 2.0 / math.sqrt(3.0) * (refinement ** 2 * (a * strip + b * corners)
                                    + c_far * width * height / far ** 2)
    return nodes, len({c.net for c in signal[1:]}) + 1


def solve_bytes(nodes: float, signals: int) -> float:
    """The peak memory (bytes) of a process that solves a mesh of ``nodes`` nodes with ``signals`` signal
    conductors (module docstring)."""
    return (BASE_BYTES + BYTES_PER_NODE * nodes + BYTES_PER_NODE_AND_SIGNAL * nodes * signals
            + FILL_BYTES * nodes ** FILL_EXPONENT)


def cut_bytes(cut: Cut, mesh: MeshSettings, refinement: float = 1.0) -> float:
    """:func:`solve_bytes` of ``cut`` solved at ``mesh`` refined by ``refinement``."""
    return solve_bytes(*predicted_nodes(cut, mesh, refinement))


def skin_bytes(cut: Cut, mesh: MeshSettings, refinement: float = 1.0) -> float:
    """:func:`solve_bytes` of ``cut``'s skin factor at ``mesh`` (the full level's finest) refined by
    ``refinement``: the line excited alone (:func:`coppernicus.engine.si.loss.skin_factor_of_section`)."""
    return solve_bytes(predicted_nodes(cut, mesh, refinement)[0], 1)
