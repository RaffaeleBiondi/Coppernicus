"""A group's lines extracted only where no coupled section holds them (engine/si/group_lines.py,
service/si_group.prepare): nothing left out, the same line constants, the work counted before it is done."""

import dataclasses
import json
import math
import re

import numpy as np
import pytest
import test_si_via_holes as VH
from test_si_group import LENGTH_MM, PITCH, _own_cache, _small_pads, prepared, write_project  # noqa: F401
from test_si_group import F as FRONT

from coppernicus.crosstalk_results import crosstalk_text
from coppernicus.engine import synthetic as SY
from coppernicus.engine.si import extract as X
from coppernicus.engine.si import group_lines as GL
from coppernicus.engine.si.coupled import GroupMatrices
from coppernicus.service import Session
from coppernicus.service import si as S
from coppernicus.service import si_crosstalk as XT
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


def test_a_cut_that_is_refused_stops_the_run_by_name(tmp_path):
    """The lone end of AGG touches a foreign line: its cut has no solution, and no segment is left out or
    filled in for it."""
    third = LENGTH_MM / 3
    lines = {"VIC": [(FRONT, ((0.0, 0.0), (LENGTH_MM, 0.0)))],
             "AGG": [(FRONT, ((0.0, PITCH), (third, PITCH), (third, 9.0), (LENGTH_MM, 9.0)))],
             "SHORT": [(FRONT, ((2 * third, 9.0), (2 * third, 14.0)))]}
    ctx, _ = prepared(write_project(tmp_path, lines), "VIC")
    _, _, _, _, plans, blocked, _ = S.load_channels(ctx.project.path, ["VIC", "AGG"], Session())
    assert blocked == []
    plans = [G.with_built_legs(ctx, p) for p in plans]
    coupled = G.couple(ctx, "g", {p.name: (p, G.leg_lines(p)) for p in plans})
    G.prepare(ctx, plans[0], coupled)
    with pytest.raises(S.ChannelBlocked, match=r"net AGG, segment \d+ .*not extracted"):
        G.prepare(ctx, plans[1], coupled)


# ---------------------------------------------------------------------- over a via's clearance hole

def test_the_stretch_over_a_vias_hole_is_extracted_on_its_own(tmp_path, monkeypatch):
    """No coupled section holds it, so it must be among the line's own stretches; what the
    window there may miss is said once for the channel at most."""
    monkeypatch.setattr(SY.SiLine, "PAD", SY.SiLine.W)
    path = VH.project(tmp_path, {**VH.OTHER_VIA, **VH.POWER})
    _, proj, board, _, plans, _, _ = S.load_channels(path, ["VIC", "AGG"], Session())
    ctx = G.Context(board, proj, S.project_stackup(board, proj, "p"), S.project_settings(proj, True),
                    S.default_cache(), 1)
    plans = [G.with_built_legs(ctx, p) for p in plans]
    coupled = G.couple(ctx, "g", {p.name: (p, G.leg_lines(p)) for p in plans})
    (rim,) = ctx.cutter(plans[0].legs[0].graph, plans[0].legs[0].path, plans[0].references).via_rims
    spans = GL.covered_of(coupled.geometry, coupled.matrices, "VIC", 0)
    assert any(a <= rim.start_mm + 1e-6 and rim.end_mm - 1e-6 <= b
               for a, b in GL.stretches_outside(plans[0].legs[0].path.track_length_mm, spans))
    r = G.prepare(ctx, plans[0], coupled)
    (p,) = r.extracted[2].paths
    a, b = rim.start_mm, rim.end_mm
    over = [s for s in p.extraction.segments if s.start_mm < b - 1e-6 and s.end_mm > a + 1e-6]
    assert math.fsum(min(s.end_mm, b) - max(s.start_mm, a) for s in over) == pytest.approx(b - a, abs=1e-6)
    assert all(s.cut is not None and s.extraction.z_line_ohm > 0 for s in over)          # its own cut, solved
    assert sum(w.count("coupling window: over") for w in S.channel_warnings(r)) <= 1


def test_the_far_plane_is_said_once_for_the_stretches_alone(tmp_path):
    """The plane is two layers down: beside the coupled middle the ends of VIC alone are in the warning."""
    third = LENGTH_MM / 3
    lines = {"VIC": [(FRONT, ((0.0, 0.0), (LENGTH_MM, 0.0)))],
             "AGG": [(FRONT, ((third, PITCH), (2 * third, PITCH)))]}
    SY.save_snapshot(SY.lines_board("far", lines, planes=(SY.B,)), tmp_path / "far.kipi.json")
    path = write_project(tmp_path, lines)
    path.write_text(path.read_text().replace("board.kipi.json", "far.kipi.json"))
    _, proj, board, _, plans, blocked, _ = S.load_channels(path, ["VIC", "AGG"], Session())
    assert blocked == []
    ctx = G.Context(board, proj, S.project_stackup(board, proj, "p"), S.project_settings(proj, True),
                    S.default_cache(), 1)
    plans = [G.with_built_legs(ctx, p) for p in plans]
    coupled = G.couple(ctx, "g", {p.name: (p, G.leg_lines(p)) for p in plans})
    r = G.prepare(ctx, plans[0], coupled)
    (p,) = r.extracted[2].paths
    said = [w for w in S.channel_warnings(r) if "the plane the line faces" in w]
    alone = math.fsum(s.length_mm for s in p.extraction.segments if s.cut is not None)
    assert len(said) == 1 and 0 < alone < p.path.track_length_mm - 1
    assert f"over {alone:.3f} mm the plane" in said[0]


def test_a_stretch_whose_error_is_no_bound_is_said(beside, monkeypatch):
    """Once per line, with its length: the loss is estimated on one cut and cannot say it."""
    ctx, _, plans, coupled = beside
    assert not any("no reliable error" in w for w in S.channel_warnings(G.prepare(ctx, plans[0], coupled)))
    extract = S.extract_channel

    def unsure(*a, **k):
        ext = extract(*a, **k)
        (first, *rest) = ext.segments
        return dataclasses.replace(ext, segments=(dataclasses.replace(first, extraction=dataclasses.replace(
            first.extraction, estimate_reliable=False)), *rest))
    monkeypatch.setattr(S, "extract_channel", unsure)
    r = G.prepare(ctx, plans[0], coupled)
    mm = r.extracted[2].paths[0].extraction.segments[0].length_mm
    (said,) = [w for w in S.channel_warnings(r) if "no reliable error" in w]
    assert f"1 stretch(es), {mm:.4g} mm in all" in said


@pytest.mark.parametrize("slot_mm, beside_mm", [(4.0, None), (8.0, 3.0), (8.0, 5.0)])
def test_a_line_with_no_plane_under_part_of_it_is_refused_as_alone(tmp_path, slot_mm, beside_mm):
    """Two lines over a slot, no other plane but one ``beside_mm`` to the side: too far to be the lines'
    reference (more than half of their field ends on the solver's box). No line constants there, beside a
    neighbour too: each line gets the answer it gets alone."""
    def refusal(run):
        try:
            run()
        except S.ChannelBlocked as e:
            return str(e)
        return None
    lines = {n: [(FRONT, ((0.0, k * PITCH), (30.0, k * PITCH)))] for k, n in enumerate(("VIC", "AGG"))}
    path = write_project(tmp_path, lines)
    a, b_ = 15.0 - slot_mm / 2, 15.0 + slot_mm / 2

    def planes(b):
        for x0, x1 in ((-5.0, a), (b_, 45.0)):
            SY._si_plane(b, SY.IN1, (x0, -15.0, x1, 15.0))
        if beside_mm is not None:
            SY._si_plane(b, SY.IN1, (a, PITCH + beside_mm, b_, 15.0))
    SY.save_snapshot(SY.lines_board("slot", lines, planes=(), extra=planes), tmp_path / "board.kipi.json")
    alone = {n: refusal(lambda n=n: prepared(path, n)) for n in lines}
    assert "no reference: no line impedance" in alone["VIC"]
    _, proj, board, _, plans, _, _ = S.load_channels(path, ["VIC", "AGG"], Session())
    ctx = G.Context(board, proj, S.project_stackup(board, proj, "p"), S.project_settings(proj, quick=True),
                    S.default_cache(), 1)
    plans = [G.with_built_legs(ctx, p) for p in plans]
    coupled = G.couple(ctx, "g", {p.name: (p, G.leg_lines(p)) for p in plans})
    flags = [s.no_reference if beside_mm is None else m.no_reference == ("VIC", "AGG")
             for s, m in zip(coupled.geometry.sections, coupled.matrices)]
    assert any(flags) and not all(flags)
    assert {p.name: refusal(lambda p=p: G.prepare(ctx, p, coupled)) for p in plans} == alone


def test_no_document_of_a_group_shows_a_covered_stretchs_z0(tmp_path, monkeypatch):
    """Its constants are with the other lines held at 0 V: not the line's Z0."""
    lines = {n: [(FRONT, ((0.0, k * PITCH), (LENGTH_MM, k * PITCH)))] for k, n in enumerate(("VIC", "AGG"))}
    path = write_project(tmp_path, lines, crosstalk=[{"name": "G", "victim": "VIC", "aggressors": "auto"}])
    seen, constants = [], GL._constants
    monkeypatch.setattr(GL, "_constants", lambda *a: seen.append(constants(*a)) or seen[-1])
    doc = XT.solve_crosstalk(path, quick=True, workers=1, out_dir=tmp_path / "out")
    assert doc["groups"][0]["runs"] and seen
    for said in (json.dumps(doc), "\n".join(crosstalk_text(doc))):
        assert not re.search(r'"[^" ]*(z0|z_line)[^" ]*":', said)
        for e in seen:
            assert not re.search(rf"(?<![\d.]){re.escape(f'{e.z_line_ohm:.4g}')}\d*(?![\d.])", said)
