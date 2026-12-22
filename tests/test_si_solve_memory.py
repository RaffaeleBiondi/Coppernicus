"""The memory estimate of a cross-section solve (``coppernicus.engine.si.solve_memory``): its node count
against real meshes, and what it grows with."""

from __future__ import annotations

import pytest

from coppernicus.engine import meshing
from coppernicus.engine.si import extract as X
from coppernicus.engine.si import solve_memory as M
from coppernicus.engine.si.sections import (
    ROLE_FLOATING,
    ROLE_NEIGHBOUR,
    ROLE_REFERENCE,
    ROLE_SIGNAL,
    Cut,
    CutCopper,
)
from coppernicus.engine.si.xsection import DielectricBand, MeshSettings, resolved, solve

GIB = 2 ** 30


def dense_cut(n, half_mm, extra=()):
    """The line and ``n`` neighbour nets (0.12 mm tracks, on both outer layers) in a window of ±half_mm over
    two inner planes."""
    bands = tuple(DielectricBand(a, b, 4.2, 0.02) for a, b in ((0.0, 0.2), (0.2, 1.2), (1.2, 1.4)))
    copper = [CutCopper(ROLE_REFERENCE, "GND", "In1.Cu", -half_mm, half_mm, 1.1825, 1.2),
              CutCopper(ROLE_REFERENCE, "GND", "In2.Cu", -half_mm, half_mm, 0.2, 0.2175)]
    top = n // 2
    for i in range(n):
        layer, z0, m, j = ("F.Cu", 1.4, top, i) if i < top else ("B.Cu", -0.035, n - top, i - top)
        u = -(half_mm - 1) + 2 * (half_mm - 1) / m * (j + 0.5)
        if abs(u) < 0.3:
            u = 0.35 if u >= 0 else -0.35
        copper.append(CutCopper(ROLE_NEIGHBOUR, f"N{i:03d}", layer, u - 0.06, u + 0.06, z0, z0 + 0.035))
    line = CutCopper(ROLE_SIGNAL, "S", "F.Cu", -0.06, 0.06, 1.4, 1.435)
    return Cut(line, tuple(copper) + tuple(extra), bands, (-half_mm, half_mm), ())


@pytest.mark.skipif("rust" not in meshing.available(), reason="the rust mesher is not built here")
@pytest.mark.parametrize("n,half_mm,refinement", [(2, 4.0, 1.0), (12, 6.0, 0.5), (12, 6.0, 1.0),
                                                  (30, 10.0, 0.5)])
def test_the_predicted_nodes_are_near_the_mesh_s(n, half_mm, refinement):
    """Within 25 % of the mesh (0.91 to 1.08 measured on these boards), and the signal conductors exact."""
    cut, settings = dense_cut(n, half_mm), X.ExtractorSettings()
    nodes, signals = M.predicted_nodes(cut, settings.mesh, refinement)
    section = X.cut_cross_section(cut, settings).section
    r = solve(section, resolved(section, settings.mesh).refined(refinement))
    assert signals == len(r.names) == n + 1
    assert nodes == pytest.approx(r.mesh.nodes, rel=0.25, abs=0.0)


def test_held_and_floating_copper_counts_as_the_cross_section_has_it():
    """A net the window cuts is held at 0 V whole (no column, no fine mesh); a floating island is meshed
    finely but has no column."""
    mesh = MeshSettings()
    plain = M.predicted_nodes(dense_cut(4, 4.0), mesh)
    net = (CutCopper(ROLE_NEIGHBOUR, "H", "In1.Cu", 3.0, 4.0, 0.6, 0.63),
           CutCopper(ROLE_NEIGHBOUR, "H", "In1.Cu", 1.0, 1.5, 0.6, 0.63))
    held = M.predicted_nodes(dense_cut(4, 4.0, net), mesh)
    island = (CutCopper(ROLE_FLOATING, "", "In1.Cu", 1.0, 1.5, 0.6, 0.63),)
    floating = M.predicted_nodes(dense_cut(4, 4.0, island), mesh)
    assert held == plain and floating[1] == plain[1] and floating[0] > 1.1 * plain[0]


def test_the_bytes_follow_the_measured_solves():
    """Four of the fitted solves (nodes, signal conductors, measured peak GiB): within 15 %."""
    for nodes, signals, peak in ((108187, 3, 0.23), (454072, 13, 0.85), (448115, 51, 1.02),
                                 (1117307, 51, 2.64)):
        assert M.solve_bytes(nodes, signals) / GIB == pytest.approx(peak, rel=0.15, abs=0.0)


def test_the_expected_memory_grows_with_the_level_and_the_window():
    cut, wide = dense_cut(12, 6.0), dense_cut(48, 24.0)
    full, quick, target, super_quick = (X.ExtractorSettings(**k) for k in (
        {}, {"quick": True}, {"target_pct": 5.0}, {"super_quick": True}))
    sizes = [X._job_bytes(X._extract_worker, (cut, s)) for s in (super_quick, quick, full)]
    assert sizes == sorted(sizes) and sizes[2] > 1.5 * sizes[1]
    assert X._job_bytes(X._extract_worker, (cut, target)) == sizes[1]                 # a representative: 2h
    assert X._job_bytes(X._coarse_job, (cut, full)) == sizes[1]
    assert X._job_bytes(X._coarse_job, (cut, full, "4h")) == sizes[0]
    assert X._job_bytes(X._extract_worker, (wide, full)) > 2 * sizes[2]
