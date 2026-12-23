"""A group's lines extracted only where no coupled section holds them (engine/si/group_lines.py,
service/si_group.prepare): nothing left out, the same line constants, the work counted before it is done."""

import dataclasses
import math

import numpy as np
import pytest
from test_si_group import LENGTH_MM, PITCH, _own_cache, _small_pads, prepared, write_project  # noqa: F401
from test_si_group import F as FRONT

from coppernicus.engine.si import extract as X
from coppernicus.engine.si import group_lines as GL
from coppernicus.engine.si.coupled import GroupMatrices
from coppernicus.service import si as S
from coppernicus.service import si_group as G


def matrices(*members, reliable=True):
    n = len(members)
    ell = np.full((n, n), 0.6e-7) + np.eye(n) * 3e-7
    c = np.full((n, n), -1e-11) + np.eye(n) * 1.3e-10
    return GroupMatrices(members, ell, c, 0.01 * abs(ell), 0.02 * abs(c), reliable, "quick",
                         "" if reliable else "why")


def covered(a, b, m=None):
    return GL.Covered(a, b, m or matrices("VIC", "AGG"), "VIC", ("VIC", "AGG"), "key")


@pytest.mark.parametrize("spans, left", [
    ([], [(0.0, 10.0)]),
    ([(0.0, 10.0)], []),
    ([(1.0, 2.0), (2.0, 3.0), (5.0, 10.0)], [(0.0, 1.0), (3.0, 5.0)]),
    ([(1.0, 4.0), (2.0, 3.0), (3.5, 5.0)], [(0.0, 1.0), (5.0, 10.0)]),
    ([(1e-8, 5.0), (5.0 + 1e-8, 10.0 - 1e-8)], []),
])
def test_what_the_coupled_sections_leave(spans, left):
    assert GL.stretches_outside(10.0, [covered(a, b) for a, b in spans]) == left


# ---------------------------------------------------------------------- on a board

@pytest.fixture(scope="module")
def beside(tmp_path_factory):
    """AGG beside the middle of VIC only: the ends of VIC are its own."""
    third = LENGTH_MM / 3
    lines = {"VIC": [(FRONT, ((0.0, 0.0), (LENGTH_MM, 0.0)))],
             "AGG": [(FRONT, ((third, PITCH), (2 * third, PITCH)))]}
    ctx, whole = prepared(write_project(tmp_path_factory.mktemp("beside"), lines), "VIC", "AGG")
    plans = [G.with_built_legs(ctx, r.plan) for r in whole]
    coupled = G.couple(ctx, "g", {p.name: (p, G.leg_lines(p)) for p in plans})
    return ctx, whole, plans, coupled


def test_the_built_paths_are_known_from_the_walks(beside):
    _, whole, plans, _ = beside
    for r, p in zip(whole, plans):
        assert [(x.index, x.path) for x in G.leg_lines(p)] == [(x.index, x.path) for x in G.built_lines(r)]


def test_covered_and_extracted_stretches_make_the_whole_line(beside):
    ctx, whole, plans, coupled = beside
    for r, p in zip(whole, plans):
        got = G.prepare(ctx, p, coupled)
        (mine,), (ref,) = got.extracted[2].paths, r.extracted[2].paths
        spans = GL.covered_of(coupled.geometry, coupled.matrices, p.name, 0)
        length = mine.path.track_length_mm
        outside = math.fsum(b - a for a, b in GL.stretches_outside(length, spans))
        assert spans and outside + math.fsum(c.end_mm - c.start_mm for c in spans) == pytest.approx(length)
        segments = mine.extraction.segments
        assert math.fsum(s.length_mm for s in segments) == pytest.approx(
            math.fsum(s.length_mm for s in ref.extraction.segments), abs=1e-6)
        assert [s.index for s in segments] == list(range(len(segments)))
        for s in segments:                             # each with its constants and their stated error
            z, pct = s.extraction.z_line_ohm, s.estimate_pct
            assert s.estimate_reliable and pct > 0
            for t in ref.extraction.segments:
                if min(s.end_mm, t.end_mm) - max(s.start_mm, t.start_mm) > 0.01:
                    assert z == pytest.approx(t.extraction.z_line_ohm, rel=(pct + t.estimate_pct) / 100)
        assert S.GROUP_LOSS_NOTE in got.extracted[4]
        built = G.build(ctx, coupled, [G.Member(G.prepare(ctx, q, coupled)) for q in plans], "nominal")
        assert built.circuit is not None


def test_a_stretch_in_no_section_and_not_extracted_is_an_error(beside):
    ctx, _, plans, coupled = beside
    p, (line,) = plans[0], G.leg_lines(plans[0])
    spans = GL.covered_of(coupled.geometry, coupled.matrices, "VIC", 0)
    ext = X.extract_channel(ctx.board, line.graph, line.path, p.references, ctx.stackup,
                            settings=ctx.settings, cache=ctx.cache,
                            stretches=GL.stretches_outside(line.path.track_length_mm, spans))
    assert GL.with_covered(ext, spans).segments
    short = spans[0]._replace(start_mm=spans[0].start_mm + 0.01)
    for wrong in ([short, *spans[1:]], [*spans, spans[-1]], spans[1:] or [short]):
        with pytest.raises(RuntimeError, match="VIC"):
            GL.with_covered(ext, wrong)


def test_an_error_that_is_no_bound_stays_one(beside):
    _, _, _, coupled = beside
    c = GL.covered_of(coupled.geometry, coupled.matrices, "VIC", 0)[0]
    settings = beside[0].settings
    assert GL._constants(c, settings).estimate_reliable
    loose = dataclasses.replace(c.matrices, error_reliable=False, reason="why")
    e = GL._constants(c._replace(matrices=loose), settings)
    assert not e.estimate_reliable and e.error_estimate_pct is None and e.warnings == ("why",)


def test_the_estimate_counts_only_what_is_left(beside):
    ctx, _, plans, coupled = beside
    empty = X.ExtractionCache(ctx.cache.directory / "none")
    legs = {0: GL.covered_of(coupled.geometry, coupled.matrices, "VIC", 0)}
    end = {0: [covered(0.0, LENGTH_MM * 0.9)]}                          # one lone end left: one cut

    def cuts(**kw):
        return S.extraction_estimate(ctx.board, plans[0], ctx.stackup, ctx.settings, None, empty, 1, **kw)
    whole, rest = cuts(), cuts(covered=legs)
    assert cuts(covered=end)["cuts_to_solve"] == 1 < whole["cuts_to_solve"]
    assert cuts(covered={0: [covered(0.0, LENGTH_MM)]})["total_to_solve_count"] == 0
    assert "outside the coupled sections" in rest["text"] and "outside" not in whole["text"]
