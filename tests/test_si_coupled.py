"""0.7.0 Task 1: where several nets run side by side (``coupled_geometry``) and the N-conductor matrices of
each such stretch (``group_matrices``).

Every expected length is derived by hand from the synthetic boards' own coordinates. The matrices are judged
against the independent references of ``tests/si_refs`` (Cohn, Kirschning-Jansen) with the gates the pair
extraction already has, and against identities that hold exactly (one dielectric: L C = mu eps I)."""

from __future__ import annotations

import math
import random
from dataclasses import replace

import numpy as np
import pytest
import test_si_xsection_accuracy as xa
from scipy.constants import c as LIGHT
from scipy.constants import epsilon_0, mu_0
from scipy.linalg import expm
from shapely.geometry import LineString, box
from si_refs import closed_forms as cf
from si_refs import crosstalk as xt

from coppernicus.engine import meshing
from coppernicus.engine import synthetic as syn
from coppernicus.engine.si import coupled as cp
from coppernicus.engine.si import extract as X
from coppernicus.engine.si.sections import (
    Cut,
    CutCopper,
    CutMask,
    PathCutter,
    SectionsError,
    cut_point_mm,
)
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.si.xsection import resolved, solve
from coppernicus.engine.synthetic import IN1, IN2, B, F

needs_rust = pytest.mark.skipif("rust" not in meshing.available(),
                                reason="the rust mesher (coppermesh) is not installed")
SUPER_QUICK = X.ExtractorSettings(super_quick=True)
QUICK = X.ExtractorSettings(quick=True)


def _cutter(board, net, k, refs=("GND",)):
    g = net_graph(board, net)
    path = g.path(g.pad_nodes(f"D{k}", "1")[0].id, g.pad_nodes(f"R{k}", "1")[0].id)
    return PathCutter(board, g, path, refs, syn.si_materials())


def _members(board, nets, order=None):
    """One leg per net of a ``lines_board`` (net k from pad Dk.1 to Rk.1), in ``order``."""
    legs = {n: [_cutter(board, n, k)] for k, n in enumerate(nets, start=1)}
    return {n: legs[n] for n in (order or nets)}


def _cache(tmp_path):
    return X.ExtractionCache(tmp_path / "cache")


def _spans(section):
    return {s.member: s for s in section.spans}


def _conserved(g, members):
    """Each member's coupled lengths and remainders give its track length; its spans never overlap."""
    for m, legs in members.items():
        for k, leg in enumerate(legs):
            mine = [(s, sec) for sec in g.sections for s in sec.spans if s.member == m and s.path == k]
            total = leg.default.track_length_mm
            assert g.track_lengths_mm[g.members.index(m)][k] == pytest.approx(total, abs=1e-9)
            coupled = math.fsum(sec.length_mm for _, sec in mine)
            assert coupled + g.remainder_mm(m, k) == pytest.approx(total, abs=1e-6)
            assert g.remainder_mm(m, k) >= -1e-9
            ends = sorted((s.start_mm, s.end_mm) for s, _ in mine)
            assert all(0 <= a < b <= total + 1e-9 for a, b in ends)
            assert all(b <= a + 1e-6 for (_, b), (a, _) in zip(ends, ends[1:]))
            assert all(sec.length_mm <= s.end_mm - s.start_mm + 1e-9 for s, sec in mine)


# ---- geometry -------------------------------------------------------------------------------------------


def test_two_parallel_tracks_give_one_section():
    p = syn.ParallelLines
    members = _members(syn.parallel_lines_board(), p.NETS)
    g = cp.coupled_geometry(members)
    assert g.members == p.NETS and len(g.sections) == 1
    sec = g.sections[0]
    assert sec.length_mm == pytest.approx(40.0, abs=0.01)
    a, b = _spans(sec)["A"], _spans(sec)["B"]
    assert (a.start_mm, a.end_mm) == pytest.approx(p.X_B, abs=0.01) and not a.reversed
    down = p.AWAY - p.PITCH
    assert (b.start_mm, b.end_mm) == pytest.approx((down, down + 40.0), abs=0.01) and not b.reversed
    assert g.remainder_mm("A", 0) == pytest.approx(20.0, abs=0.01)
    assert g.remainder_mm("B", 0) == pytest.approx(20.0, abs=0.01)
    _conserved(g, members)
    assert sec.gap_mm("A", "B") == pytest.approx(p.PITCH - p.W, abs=1e-6)


def test_the_cut_holds_every_other_net_at_0_v_and_only_the_members_are_free():
    def other(b):
        b.track("OTHER", F, 0.35, (0.0, -0.8), (60.0, -0.8))
    p = syn.ParallelLines
    board = syn.lines_board("si_other", {
        "A": [(F, ((0.0, 0.0), (60.0, 0.0)))], "B": [(F, ((0.0, 0.7), (60.0, 0.7)))]}, extra=other)
    g = cp.coupled_geometry(_members(board, p.NETS))
    cut = max(g.sections, key=lambda s: s.length_mm).cut
    assert {cut.signal.net} | {c.net for c in cut.copper if c.role == "neighbour"} == {"A", "B"}
    zero = [c for c in cut.copper if c.role == "reference"]
    assert {c.layer for c in zero} == {"F.Cu", "In1.Cu"}        # the other track and the plane
    assert {c.role for c in cut.copper} == {"neighbour", "reference"}


def test_an_aggressor_that_leaves_and_returns_gives_two_sections():
    board = syn.lines_board("si_twice", {
        "A": [(F, ((0.0, 0.0), (60.0, 0.0)))],
        "B": [(F, ((5.0, 0.7), (20.0, 0.7), (20.0, 12.0), (35.0, 12.0), (35.0, 0.7), (55.0, 0.7)))]})
    members = _members(board, ("A", "B"))
    g = cp.coupled_geometry(members)
    assert [(round(_spans(s)["A"].start_mm, 2), round(_spans(s)["A"].end_mm, 2)) for s in g.sections] == [
        (5.3, 20.0), (35.0, 54.7)]              # B's pads (0.6 mm) are regions: not coupled
    _conserved(g, members)


def test_opposite_directions_are_reversed():
    board = syn.lines_board("si_reversed", {
        "A": [(F, ((0.0, 0.0), (60.0, 0.0)))],
        "B": [(F, ((50.0, 10.7), (50.0, 0.7), (10.0, 0.7), (10.0, 10.7)))]})
    members = _members(board, ("A", "B"))
    g = cp.coupled_geometry(members)
    assert len(g.sections) == 1
    s = _spans(g.sections[0])
    assert not s["A"].reversed and s["B"].reversed
    assert (s["B"].start_mm, s["B"].end_mm) == pytest.approx((10.0, 50.0), abs=0.01)
    _conserved(g, members)


def test_a_layer_change_splits_the_section():
    """B goes from F.Cu to In1.Cu beside A (F.Cu) over a plane on In2.Cu only: one section per layer, B's via
    and pads in none."""
    board = syn.lines_board("si_layers", {
        "A": [(F, ((0.0, 0.0), (60.0, 0.0)))],
        "B": [(F, ((5.0, 0.7), (30.0, 0.7))), (IN1, ((30.0, 0.7), (55.0, 0.7)))]}, planes=(IN2,))
    members = _members(board, ("A", "B"))
    g = cp.coupled_geometry(members)
    long = [s for s in g.sections if s.length_mm > 5.0]
    assert [s.layers for s in long] == [("F.Cu", "F.Cu"), ("F.Cu", "In1.Cu")]
    r = syn.SiLine.VIA / 2
    for s in g.sections:
        a = _spans(s)["A"]
        assert a.end_mm <= 30.0 - r + 1e-6 or a.start_mm >= 30.0 + r - 1e-6
    _conserved(g, members)


def test_a_crossing_at_90_degrees_is_listed_not_coupled():
    board = syn.lines_board("si_crossing", {
        "A": [(F, ((0.0, 0.0), (60.0, 0.0)))], "B": [(IN1, ((30.0, -10.0), (30.0, 10.0)))]}, planes=(IN2,))
    g = cp.coupled_geometry(_members(board, ("A", "B")))
    assert g.sections == ()
    assert any("B" in i and "crosses" in i and "30" in i and "not coupled" in i for i in g.issues), g.issues


@pytest.mark.parametrize("order", [("A", "B"), ("B", "A")])
def test_a_bend_keeps_each_members_length(order):
    """A 90 degree bend: B, outside, is 2 x 0.7 mm longer. One section, the coupled length is A's."""
    board = syn.lines_board("si_bend", {
        "A": [(F, ((0.0, 0.0), (30.0, 0.0), (30.0, 12.0)))],
        "B": [(F, ((0.0, -0.7), (30.7, -0.7), (30.7, 12.0)))]}, plane=(-5.0, -8.0, 40.0, 20.0))
    members = _members(board, ("A", "B"), order)
    g = cp.coupled_geometry(members)
    assert len(g.sections) == 1
    sec = g.sections[0]
    s = _spans(sec)
    assert s["B"].end_mm - s["B"].start_mm == pytest.approx(s["A"].end_mm - s["A"].start_mm + 1.4, abs=1e-6)
    assert sec.length_mm == pytest.approx(42.0 - 0.6, abs=0.01)
    assert sec.length_mm == s["A"].end_mm - s["A"].start_mm
    _conserved(g, members)


def test_a_45_degree_bend_and_concentric_arcs_keep_their_lengths():
    h = math.sqrt(0.5)
    board = syn.lines_board("si_arcs2", {
        "A": [(F, ((0.0, 0.0), (20.0, 0.0), ((20.0, 0.0), (20.0 + 5 * h, 5.0 - 5 * h), (25.0, 5.0)),
                   (25.0, 14.0)))],
        "B": [(F, ((0.0, -0.7), (20.0, -0.7), ((20.0, -0.7), (20.0 + 5.7 * h, 5.0 - 5.7 * h), (25.7, 5.0)),
                   (25.7, 14.0)))]}, plane=(-5.0, -8.0, 40.0, 22.0))
    members = _members(board, ("A", "B"))
    g = cp.coupled_geometry(members)
    assert math.fsum(s.length_mm for s in g.sections) == pytest.approx(29.0 - 0.6 + 2.5 * math.pi, abs=0.01)
    _conserved(g, members)
    t = 0.7 * math.tan(math.pi / 8)
    board = syn.lines_board("si_bend45", {
        "A": [(F, ((0.0, 0.0), (20.0, 0.0), (28.0, 8.0)))],
        "B": [(F, ((0.0, -0.7), (20.0 + t, -0.7), (28.0 + 0.7 * h, 8.0 - 0.7 * h)))]},
        plane=(-5.0, -8.0, 40.0, 20.0))
    members = _members(board, ("A", "B"))
    g = cp.coupled_geometry(members)
    assert len(g.sections) == 1
    _conserved(g, members)


def test_a_line_that_folds_back_beside_the_same_stretch_counts_it_once():
    """A passes B twice (a hairpin on both sides of it): B's stretch belongs to the closer pass, the other is
    said."""
    board = syn.lines_board("si_hairpin", {
        "A": [(F, ((0.0, -0.7), (40.0, -0.7), (40.0, 1.0), (0.0, 1.0)))],
        "B": [(F, ((0.0, 0.0), (35.0, 0.0)))]})
    members = _members(board, ("A", "B"))
    g = cp.coupled_geometry(members)
    _conserved(g, members)
    main = max(g.sections, key=lambda s: s.length_mm)
    assert main.gap_mm("A", "B") == pytest.approx(0.35, abs=1e-6) and main.length_mm > 34.0
    assert any("B" in w and "twice" in w for w in g.warnings), g.warnings


def test_a_gap_that_varies_is_cut_into_pieces_with_their_end_cuts():
    """B leaves A at 45 degrees: the pieces tile the stretch, each with its start and end cut, and the gap
    grows from piece to piece."""
    board = syn.lines_board("si_taper", {
        "A": [(F, ((0.0, 0.0), (60.0, 0.0)))], "B": [(F, ((5.0, 0.7), (30.0, 0.7), (40.0, 10.7)))]})
    members = _members(board, ("A", "B"))
    g = cp.coupled_geometry(members)
    tapers = [s for s in g.sections if s.cut_start is not None]
    assert len(tapers) >= 3
    gaps = [s.gap_mm("A", "B") for s in tapers]
    assert gaps == sorted(gaps)
    spans = [_spans(s)["A"] for s in g.sections]
    assert all(abs(x.end_mm - y.start_mm) < 1e-6 for x, y in zip(spans, spans[1:]))
    _conserved(g, members)


def _random_lines(seed):
    """Two or three lines with 45 degree bends, some beside each other, over a plane, with loose tracks."""
    rng = random.Random(seed)

    def path(x, y):
        pts, a = [(x, y)], 0.0
        for _ in range(6):
            d = rng.uniform(2, 12)
            pts.append((round(pts[-1][0] + d * math.cos(a), 4), round(pts[-1][1] + d * math.sin(a), 4)))
            a = max(-math.pi / 2, min(math.pi / 2, a + rng.choice((-1, 0, 1)) * math.pi / 4))
        return tuple(pts)
    base, lines = path(0, 0), {}
    for k in range(rng.choice((2, 3))):
        if rng.random() < 0.6:
            side = LineString(base).offset_curve(-(0.5 + 0.5 * k) if k else 0.0, join_style="mitre")
            pts = tuple((round(x, 4), round(y, 4)) for x, y in side.coords)
            pts = pts[::-1] if rng.random() < 0.3 else pts
        else:
            pts = path(rng.uniform(-2, 2), 0.6 * k)
        lines["ABC"[k]] = [(F, pts)]

    def extra(b):
        for j in range(12):
            x, y = rng.uniform(0, 40), rng.uniform(-10, 20)
            layer, dx = rng.choice((F, B)), rng.uniform(-5, 5)
            b.track(f"X{j}", layer, 0.2, (x, y), (x + dx, y + rng.uniform(-5, 5)))
    board = syn.lines_board("random", lines, planes=(IN1,), plane=(-10, -60, 90, 60), extra=extra)
    return tuple(lines), board


@pytest.mark.parametrize("seed", [24, 50, 74, 204, 316, 437, 481, 484, 557])
def test_lengths_are_conserved_on_random_boards(seed):
    """Whichever member is walked: every stretch of a path in at most one section."""
    nets, board = _random_lines(seed)
    members = _members(board, nets)
    for order in (nets, nets[::-1]):
        g = cp.coupled_geometry({n: members[n] for n in order})
        assert g.sections
        _conserved(g, members)


# ---- the plane a line faces: reach and window ---


#: F.Cu to B.Cu is 6 gaps of 0.1 mm: a plane on B.Cu alone is 6 times as far as the next copper layer.
DEEP, GAP = (0.1, 0.2, 0.23), 0.1


def _deep(monkeypatch, apart, *, planes=(B,), extra=None, **kw):
    """Two F.Cu lines of 60 mm, ``apart`` between their edges, on the stackup DEEP."""
    monkeypatch.setattr(syn, "si_stackup", lambda: syn.four_layer_stackup(copper=(syn.OZ1,) * 4, diel=DEEP))
    y = apart + syn.SiLine.W
    return _members(syn.lines_board("si_deep", {
        "A": [(F, ((0.0, 0.0), (60.0, 0.0)))], "B": [(F, ((0.0, y), (60.0, y)))]},
        planes=planes, plane=(-20.0, -40.0, 80.0, 40.0), extra=extra, **kw), ("A", "B"))


def test_a_neighbour_at_five_heights_over_a_plane_six_gaps_away_is_coupled(monkeypatch, tmp_path):
    h = sum(DEEP) + 2 * syn.OZ1
    assert h == pytest.approx(6 * GAP, abs=0.005)
    members = _deep(monkeypatch, 5 * h)
    assert 5 * h > 15 * GAP                                 # out of reach counted from the next layer
    assert [(x.height_mm, x.found) for x in cp.line_heights(members["A"][0], ("A", "B"))] == [
        (pytest.approx(h, abs=1e-6), True)]
    g = cp.coupled_geometry(members)
    assert len(g.sections) == 1 and not g.sections[0].unsure
    assert g.sections[0].length_mm == pytest.approx(60.0 - syn.SiLine.PAD, abs=0.01)
    cut = g.sections[0].cut
    assert cut.window_mm == pytest.approx((-30 * h, 30 * h), abs=2e-3)
    m = cp.group_matrices(g.sections[0], SUPER_QUICK, cache=_cache(tmp_path))
    # two wires over a plane, their centres half a track's thickness above its underside
    up, apart = h + 0.5 * syn.OZ1, 5 * h + syn.SiLine.W
    want = mu_0 / (4 * math.pi) * math.log(1 + (2 * up / apart) ** 2)
    assert np.asarray(m.l_h_per_m)[0, 1] == pytest.approx(want, rel=0.05)


def test_the_reach_is_fifteen_heights_over_the_plane(monkeypatch):
    h = sum(DEEP) + 2 * syn.OZ1
    reach = 15 * h - 1.5 * syn.SiLine.W                     # between the edges: to the neighbour's far edge
    assert len(cp.coupled_geometry(_deep(monkeypatch, reach - 0.01)).sections) == 1
    assert cp.coupled_geometry(_deep(monkeypatch, reach + 0.01)).sections == ()


def test_the_height_follows_the_plane_along_the_line(monkeypatch):
    """In1.Cu ends at x = 30: up to there the neighbour is out of reach, over B.Cu alone it is coupled."""
    def half(b):
        b.zone("GND", IN1, box(-20.0, -40.0, 30.0, 40.0))
    members = _deep(monkeypatch, 3.0, extra=half)
    heights = cp.line_heights(members["A"][0], ("A", "B"))
    assert heights[0].height_mm == pytest.approx(GAP, abs=1e-6)
    assert heights[-1].height_mm == pytest.approx(sum(DEEP) + 2 * syn.OZ1, abs=1e-6)
    g = cp.coupled_geometry(members)
    assert math.fsum(s.length_mm for s in g.sections) == pytest.approx(30.0 - 0.5 * syn.SiLine.PAD, abs=0.2)
    _conserved(g, members)


def test_a_line_that_faces_no_plane_is_never_reliable(monkeypatch, tmp_path):
    """The only 0 V copper is a track under the line, narrower than its distance: no plane."""
    def track(b):
        b.track("GND", B, 0.3, (-5.0, 0.0), (65.0, 0.0))
    g = cp.coupled_geometry(_deep(monkeypatch, 0.5, planes=(), extra=track))
    assert g.sections and all(s.unsure == cp.NO_FACING_PLANE for s in g.sections)
    assert any(cp.NO_FACING_PLANE in t for t in g.issues)
    m = cp.group_matrices(max(g.sections, key=lambda s: s.length_mm), QUICK, cache=_cache(tmp_path))
    assert not m.error_reliable and cp.NO_FACING_PLANE in m.reason
    assert m.kf_error_s_per_m[0, 1] > 0                     # stated, and under the same flag


def test_a_window_given_below_thirty_heights_is_said(monkeypatch, tmp_path):
    members = _deep(monkeypatch, 0.5)
    g = cp.coupled_geometry(members, window_mm=30 * GAP)
    assert [s.unsure for s in g.sections] == [cp.NARROW_WINDOW]
    m = cp.group_matrices(g.sections[0], QUICK, cache=_cache(tmp_path))
    assert not m.error_reliable and m.reason == cp.NARROW_WINDOW and m.kf_error_s_per_m[0, 1] > 0
    assert [s.unsure for s in cp.coupled_geometry(members, window_mm=20.0).sections] == [""]


def test_a_plane_between_two_layers_is_solved_not_assumed(tmp_path):
    """The two lines are members of the cut and the plane is 0 V copper in it: no coupling comes out, with its
    error. It bounds nothing where the plane is not (``_like``)."""
    board = syn.lines_board("si_shield", {
        "A": [(F, ((0.0, 0.0), (60.0, 0.0)))], "B": [(IN2, ((0.0, 0.3), (60.0, 0.3)))]}, planes=(IN1, B))
    g = cp.coupled_geometry(_members(board, ("A", "B")))
    (s,) = g.sections
    assert g.issues == () and s.between == ()
    assert s.length_mm == pytest.approx(60.0 - syn.SiLine.PAD, abs=0.01)
    m = cp.group_matrices(s, QUICK, cache=_cache(tmp_path))
    c = cp.coupling(m, "A", "B")
    assert m.error_reliable and abs(c.kb) <= 1e-6 and 0.0 < c.kb_error <= 1e-3
    assert cp._like([s], ("A", "B"), s.layers, (0.1, 0.1), 0.2, 5.0, ("A", "B")) == ()


def test_a_plane_between_two_layers_that_is_no_reference_is_a_doubt():
    def power(b):
        b.zone("PWR", IN1, box(-5.0, -15.0, 65.0, 15.0))
    board = syn.lines_board("si_shield_power", {
        "A": [(F, ((0.0, 0.0), (60.0, 0.0)))], "B": [(IN2, ((0.0, 0.3), (60.0, 0.3)))]},
        planes=(B,), extra=power)
    g = cp.coupled_geometry(_members(board, ("A", "B")))
    assert g.sections and all(b.net == "PWR" for s in g.sections for b in s.between)
    assert any("net PWR lies between A and B" in t for t in (*g.issues, *g.warnings))


def test_two_members_on_one_net_and_a_single_member_are_refused():
    board = syn.parallel_lines_board()
    leg = _cutter(board, "A", 1)
    with pytest.raises(SectionsError, match="net A"):
        cp.coupled_geometry({"X": [leg], "Y": [leg]})
    with pytest.raises(ValueError, match="two members"):
        cp.coupled_geometry({"X": [leg]})


def test_a_steep_jog_is_not_counted_as_coupled():
    """B leaves A at 76 degrees and is back after 0.2 mm: no cut has both there, so no section claims it."""
    board = syn.lines_board("si_jog", {
        "A": [(F, ((0.0, 0.0), (60.0, 0.0)))],
        "B": [(F, ((0.0, 0.7), (30.0, 0.7), (30.1, 1.1), (30.2, 0.7), (60.0, 0.7)))]},
        width={"A": 0.1, "B": 0.1})
    members = _members(board, ("A", "B"))
    g = cp.coupled_geometry(members)
    assert math.fsum(s.length_mm for s in g.sections) == pytest.approx(59.4 - 0.2, abs=1e-3)
    assert g.remainder_mm("A", 0) == pytest.approx(0.6 + 0.2, abs=1e-3)
    _conserved(g, members)


def _in_between(between, extra=None):
    """Two F.Cu lines 1 mm apart over 60 mm, a third net between them from x = ``between[0]`` to [1]."""
    def other(b):
        if between:
            b.track("MID", F, 0.2, (between[0], 0.5), (between[1], 0.5))
        if extra:
            extra(b)
    return syn.lines_board("si_between", {"A": [(F, ((0.0, 0.0), (60.0, 0.0)))],
                                          "B": [(F, ((0.0, 1.0), (60.0, 1.0)))]}, extra=other)


def test_a_net_between_two_members_is_named_with_its_length():
    g = cp.coupled_geometry(_members(_in_between((-1.0, 61.0)), ("A", "B")))
    found = [x for s in g.sections for x in s.between]
    assert {(x.net, x.members) for x in found} == {("MID", ("A", "B"))}
    assert math.fsum(x.length_mm for x in found) == pytest.approx(59.4, abs=0.01)
    assert any("MID" in i and "A and B" in i and "59.4" in i for i in g.issues)


@pytest.mark.parametrize("order", [("A", "B"), ("B", "A")])
def test_a_net_between_for_part_of_the_length_gives_that_part(order):
    g = cp.coupled_geometry(_members(_in_between((20.0, 32.0)), ("A", "B"), order))
    found = [x for s in g.sections for x in s.between]
    assert {(x.net, x.members) for x in found} == {("MID", order)}
    assert math.fsum(x.length_mm for x in found) == pytest.approx(12.2, abs=0.01)     # with its round ends
    hidden = [s for s in g.sections if sum(x.length_mm for x in s.between) > 0.5 * s.length_mm]
    assert math.fsum(s.length_mm for s in hidden) == pytest.approx(12.0, abs=0.2) and len(g.sections) > 1


def test_what_does_not_lie_between_is_not_named():
    def beside(b):
        b.track("OUT", F, 0.2, (-1.0, 1.6), (61.0, 1.6))                    # outside the two
        b.track("GND", F, 0.2, (-1.0, 0.5), (61.0, 0.5))                    # between, but the reference
        b.track("LOW", B, 0.2, (-1.0, 0.5), (61.0, 0.5))                    # under the plane
    g = cp.coupled_geometry(_members(_in_between(None, beside), ("A", "B")))
    assert g.sections and not any(s.between for s in g.sections)
    assert not any("lies between" in i for i in g.issues)


def test_a_net_on_a_layer_between_two_members_is_named():
    def other(b):
        b.track("MID", IN1, 0.15, (-1.0, 0.1), (61.0, 0.1))
    board = syn.lines_board("si_between_layers", {
        "A": [(F, ((0.0, 0.0), (60.0, 0.0)))], "C": [(F, ((0.0, 0.9), (60.0, 0.9)))],
        "B": [(IN2, ((0.0, 0.2), (60.0, 0.2)))]}, planes=(B,), extra=other)
    g = cp.coupled_geometry(_members(board, ("A", "C", "B")))
    assert {(x.net, x.members) for s in g.sections for x in s.between} == {("MID", ("A", "B")),
                                                                           ("MID", ("C", "B"))}


def test_members_side_by_side_without_the_first_one_are_said():
    """B and C run together over 60 mm, A beside them over 20 of them."""
    board = syn.lines_board("si_without", {
        "A": [(F, ((0.0, -10.0), (20.0, -10.0), (20.0, 0.0), (40.0, 0.0), (40.0, -10.0)))],
        "B": [(F, ((0.0, 0.7), (60.0, 0.7)))], "C": [(F, ((0.0, 1.4), (60.0, 1.4)))]})
    g = cp.coupled_geometry(_members(board, ("A", "B", "C")))
    together = math.fsum(s.length_mm for s in g.sections if len(s.spans) == 3)
    (beside,) = g.without_first
    assert beside.members == ("B", "C") and together == pytest.approx(20.0, abs=0.3)
    assert beside.length_mm + together == pytest.approx(59.4, abs=0.05)
    assert any("B and C" in a and f"{beside.length_mm:.3f}" in a for a in g.assumptions)
    assert not cp.coupled_geometry(_members(syn.parallel_lines_board(), ("A", "B"))).without_first


def test_position_of_is_the_inverse_of_a_cut_point():
    board = syn.arcs_board()
    g = net_graph(board, "SIG")
    path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)
    cutter = PathCutter(board, g, path, ("GND",), syn.si_materials())
    for edge, forward, start in cutter.track_pieces:
        for f in (0.1, 0.5, 0.9):
            at, off = cutter.position_of(cut_point_mm(edge, forward, f * edge.length_mm, 0.4), F)
            assert at == pytest.approx(start + f * edge.length_mm, abs=1e-9)
            assert off == pytest.approx(0.4, abs=1e-9)
    assert cutter.position_of((0.0, 0.0), B) is None


# ---- matrices -------------------------------------------------------------------------------------------


def _group(section, settings, members):
    """The matrices of a cross-section given directly (zero-thickness references are no board's cut)."""
    return cp.matrices_from_entry(X.coupled_entry(section, settings), section, members)


@needs_rust
@pytest.mark.parametrize("kind,s,gate", [("cohn", 0.1, 0.0015), ("cohn", 0.2, 0.0015), ("cohn", 0.4, 0.0015),
                                         ("kj", 0.15, 0.006), ("kj", 0.3, 0.006), ("kj", 0.6, 0.006)])
def test_matrices_match_cohn_and_kirschning_jansen(kind, s, gate):
    if kind == "cohn":
        sec = xa._cohn_pair(s)
        ref = cf.cohn_coupled_stripline(0.2, s, xa.STRIPLINE_B_MM, xa.STRIPLINE_ER)
    else:
        w = 0.3
        sec = xa._open_microstrip((("P", -s / 2 - w, -s / 2), ("N", s / 2, s / 2 + w)))
        ref = cf.kirschning_jansen_coupled_microstrip(w, s, xa.MICROSTRIP_H_MM, xa.MICROSTRIP_ER)
    m = _group(sec, X.ExtractorSettings(), {"P": "P", "N": "N"})
    z = cp.pair_impedances(m)
    assert z.zodd == pytest.approx(ref.z_odd_ohm, rel=gate)
    assert z.zeven == pytest.approx(ref.z_even_ohm, rel=gate)
    assert z.symmetric and z.zdiff == 2 * z.zodd and z.zcm == z.zeven / 2
    assert m.level == "full" and z.zdiff_error > 0 and z.zcm_error > 0


def _stripline_three():
    """Three In2.Cu striplines between planes on In1.Cu and B.Cu, and a track that is no member."""
    def other(b):
        b.track("OTHER", IN2, 0.15, (0.0, -0.4), (60.0, -0.4))
    return syn.lines_board("si_three", {
        "A": [(IN2, ((0.0, 0.0), (60.0, 0.0)))], "B": [(IN2, ((0.0, 0.3), (60.0, 0.3)))],
        "C": [(IN2, ((0.0, 0.65), (60.0, 0.65)))]}, planes=(IN1, B), extra=other)


@needs_rust
def test_homogeneous_stripline_has_no_forward_coupling(tmp_path):
    """One dielectric: L C = mu eps I with the 0 V rule, for three unequally spaced members with a non-member
    track beside them. Kf is then 0 for two members. A third one leaves it a rest of second order in the
    coupling, a -> b -> v: within (2 Kb)^2 of the strongest pair, in units of 1 / (2 v)."""
    g = cp.coupled_geometry(_members(_stripline_three(), ("A", "B", "C")))
    sec = max(g.sections, key=lambda s: s.length_mm)
    m = cp.group_matrices(sec, SUPER_QUICK, cache=_cache(tmp_path))
    assert m.members == ("A", "B", "C")
    lc = m.l_h_per_m @ m.c_f_per_m / (mu_0 * epsilon_0 * syn.AC_ER)
    assert np.abs(lc - np.eye(3)).max() <= 1e-9
    ks = [cp.coupling(m, v, a) for v in m.members for a in m.members if a != v]
    strongest = max(k.kb for k in ks)
    for k in ks:
        assert k.kb > 0 and abs(k.kf_s_per_m) * 2 * k.speed_m_per_s <= (2 * strongest) ** 2
    two = cp.coupled_geometry({n: v for n, v in _members(_stripline_three(), ("A", "B", "C")).items()
                               if n != "C"})
    m = cp.group_matrices(max(two.sections, key=lambda s: s.length_mm), SUPER_QUICK, cache=_cache(tmp_path))
    for v, a in (("A", "B"), ("B", "A")):
        k = cp.coupling(m, v, a)
        assert abs(k.kf_s_per_m) * 2 * k.speed_m_per_s <= 1e-9
        # The errors of Cm and Lm cancel too: far copper's part is left, not L's and C's errors.
        assert 0 < k.kf_error_s_per_m * k.speed_m_per_s <= 1.01 * cp.FAR_KF_PCT / 100


@needs_rust
def test_swapping_the_members_permutes_the_matrices(tmp_path):
    board = syn.lines_board("si_unequal", {
        "A": [(F, ((0.0, 0.0), (60.0, 0.0)))], "B": [(F, ((0.0, 0.7), (60.0, 0.7)))]},
        width={"A": 0.35, "B": 0.2})
    got = {}
    for order in (("A", "B"), ("B", "A")):
        g = cp.coupled_geometry(_members(board, ("A", "B"), order))
        sec = max(g.sections, key=lambda s: s.length_mm)
        got[order] = (sec, cp.group_matrices(sec, SUPER_QUICK, cache=_cache(tmp_path / order[0])))
    (s1, m1), (s2, m2) = got.values()
    assert m1.members == ("A", "B") and m2.members == ("B", "A")
    swap = np.ix_([1, 0], [1, 0])
    for name in ("l_h_per_m", "c_f_per_m", "l_error_h_per_m", "c_error_f_per_m"):
        x, y = getattr(m1, name), getattr(m2, name)[swap]
        assert np.abs(x - y).max() <= 1e-9 * np.abs(x).max()
        assert np.array_equal(x, x.T)
    assert m1.l_h_per_m[0, 0] < m1.l_h_per_m[1, 1]              # the wide line has the smaller inductance
    assert s1.cut.key == s2.cut.key


@needs_rust
def test_coupling_and_impedances_follow_the_oracles(tmp_path):
    """The weak-coupling coefficients and the modes of ``tests/si_refs/crosstalk.py`` on a symmetric pair."""
    g = cp.coupled_geometry(_members(syn.parallel_lines_board(), ("A", "B")))
    m = cp.group_matrices(g.sections[0], QUICK, cache=_cache(tmp_path))
    ell, c = 0.5 * (m.l_h_per_m + m.l_h_per_m[::-1, ::-1]), 0.5 * (m.c_f_per_m + m.c_f_per_m[::-1, ::-1])
    k = cp.coupling(m, "A", "B")
    assert k.kb == pytest.approx(xt.backward_coefficient(ell, c), rel=2e-3)
    assert k.kf_s_per_m == pytest.approx(xt.forward_coefficient_s_per_m(ell, c), rel=5e-3)
    assert k.kf_s_per_m < 0                                     # a microstrip: the inductive part wins
    assert LIGHT / math.sqrt(syn.AC_ER) < k.speed_m_per_s < LIGHT
    assert k.kb_error > 0 and k.kf_error_s_per_m > 0
    modes, z = xt.symmetric_pair(ell, c), cp.pair_impedances(m)
    assert z.zodd == pytest.approx(modes.z_odd_ohm, rel=1e-6)
    assert z.zeven == pytest.approx(modes.z_even_ohm, rel=1e-6)
    assert z.symmetric
    with pytest.raises(ValueError, match="member"):
        cp.coupling(m, "A", "Z")


def _exact_ends(ell, c, length_m, f_hz, share=1e-3):
    """The victim's (line 0) near and far end voltage per volt at the aggressor's (line 1) near end, over
    ``share``: the exact solution of the two lines, each matched to its own impedance, from the chain matrix
    of dV/dx = -L dI/dt, dI/dx = -C dV/dt. The mutual terms are scaled down by ``share``: what is left is the
    first order in the coupling. Also s = j 2 pi f."""
    ell, c = np.array(ell), np.array(c)
    for a in (ell, c):
        a[0, 1] *= share
        a[1, 0] *= share
    s, zero = 2j * math.pi * f_hz, np.zeros((2, 2))
    chain = expm(-s * length_m * np.block([[zero, ell], [c, zero]]))
    z = np.diag(np.sqrt(np.diag(ell) / np.diag(c)))
    to_v = chain[:2, :2] - z @ chain[2:, :2]                    # V(l) = Z I(l), V(0) = E - Z I(0)
    to_i = chain[:2, 2:] - z @ chain[2:, 2:]
    e = np.array([0.0, 2.0])
    i0 = np.linalg.solve(to_i - to_v @ z, -to_v @ e)
    v0 = e - z @ i0
    far = chain[:2, :2] @ v0 + chain[:2, 2:] @ i0
    return v0[0] / v0[1] / share, far[0] / v0[1] / share, s


def _follows_the_exact_lines(k, ell, c):
    """``k`` against :func:`_exact_ends`: Kf from a line short against the wavelength; Kb and its round trip
    1/v_v + 1/v_a from a short line and from long ones (V_near = Kb (1 - exp(-s T)))."""
    trip = 1 / k.speed_m_per_s + 1 / k.other_speed_m_per_s
    _, far, s = _exact_ends(ell, c, 0.02, 2e6)
    assert (far / (s * 0.02)).real == pytest.approx(k.kf_s_per_m, rel=1e-3, abs=0.0)
    for f_hz in (2e6, 1e9, 3.7e9, 11e9):
        near, _, s = _exact_ends(ell, c, 0.02, f_hz)
        back = 1 - np.exp(-s * 0.02 * trip)
        assert abs(near / back - k.kb) <= 1e-3 * k.kb


def test_the_coefficients_of_unequal_lines_divide_by_the_right_line():
    """Unequal impedances, equal speeds: Lm over the aggressor's L, Cm over the victim's C, as the exact lines
    say; the other division is far off."""
    ell = np.array([[300e-9, 30e-9], [30e-9, 450e-9]])
    c = np.array([[150e-12, -9e-12], [-9e-12, 100e-12]])
    none = np.zeros((2, 2))
    k = cp.coupling(cp.GroupMatrices(("V", "A"), ell, c, none, none, True, "full"), "V", "A")
    _follows_the_exact_lines(k, ell, c)
    assert k.kb == pytest.approx((30 / 450 + 9 / 150) / 4, rel=1e-12)
    assert k.kf_s_per_m == pytest.approx((9 / 150 - 30 / 450) / (2 * k.speed_m_per_s), rel=1e-12, abs=0.0)
    assert abs((30 / 300 + 9 / 100) / 4 / k.kb - 1) > 0.3
    assert k.kb_error == 0 and k.kf_error_s_per_m == 0


@needs_rust
@pytest.mark.parametrize("widths", [(0.35, 0.2), (0.35, 0.12), (0.12, 0.35)])
def test_coefficients_of_unequal_widths_follow_the_exact_lines(widths, tmp_path):
    """Microstrips of unequal width have unequal speeds: each term goes with its own line's. The victim's
    speed for both would be off by more than 4 % in Kf."""
    board = syn.lines_board("si_unequal3", {
        "V": [(F, ((0.0, 0.0), (30.0, 0.0)))], "A": [(F, ((0.0, 0.7), (30.0, 0.7)))]},
        width=dict(zip("VA", widths)))
    g = cp.coupled_geometry(_members(board, ("V", "A")))
    m = cp.group_matrices(max(g.sections, key=lambda s: s.length_mm), SUPER_QUICK, cache=_cache(tmp_path))
    ell, c = m.l_h_per_m, m.c_f_per_m
    k = cp.coupling(m, "V", "A")
    _follows_the_exact_lines(k, ell, c)
    one_speed = (-c[0, 1] / c[0, 0] - ell[0, 1] / ell[1, 1]) / (2 * k.speed_m_per_s)
    assert abs(one_speed / k.kf_s_per_m - 1) > 0.04


@needs_rust
def test_unequal_members_are_flagged(tmp_path):
    board = syn.lines_board("si_unequal2", {
        "A": [(F, ((0.0, 0.0), (30.0, 0.0)))], "B": [(F, ((0.0, 0.7), (30.0, 0.7)))]},
        width={"A": 0.35, "B": 0.15})
    g = cp.coupled_geometry(_members(board, ("A", "B")))
    m = cp.group_matrices(max(g.sections, key=lambda s: s.length_mm), SUPER_QUICK, cache=_cache(tmp_path))
    assert not cp.pair_impedances(m).symmetric


@needs_rust
def test_a_varying_stretch_carries_its_variation_in_the_error(tmp_path):
    """The middle cut's values, the change to the end cuts in the errors: the ends lie inside them."""
    board = syn.lines_board("si_taper2", {
        "A": [(F, ((0.0, 0.0), (60.0, 0.0)))], "B": [(F, ((5.0, 0.7), (30.0, 0.7), (40.0, 10.7)))]})
    g = cp.coupled_geometry(_members(board, ("A", "B")))
    sec = next(s for s in g.sections if s.cut_start is not None)
    cache = _cache(tmp_path)
    m = cp.group_matrices(sec, SUPER_QUICK, cache=cache)
    for cut in (sec.cut_start, sec.cut_end):
        end = cp.cut_matrices(cut, sec.net_of, SUPER_QUICK, cache=cache)
        assert np.all(np.abs(end.l_h_per_m - m.l_h_per_m) <= m.l_error_h_per_m * (1 + 1e-9))
        assert np.all(np.abs(end.c_f_per_m - m.c_f_per_m) <= m.c_error_f_per_m * (1 + 1e-9))
        change = np.abs(cp.kf_matrix(end.l_h_per_m, end.c_f_per_m) - cp.kf_matrix(m.l_h_per_m, m.c_f_per_m))
        assert np.all(change + end.kf_error_s_per_m <= m.kf_error_s_per_m * (1 + 1e-9)) and change[0, 1] > 0


def _antipads(b):
    """A row of small copper pads of another net between and beside the lines: many short changes."""
    for k in range(20):
        b.track("PAD", F, 0.12, (6.0 + 2.0 * k, -0.42), (6.05 + 2.0 * k, -0.42))


def _weave():
    """B weaves beside A: 0.06 mm nearer over a very short stretch, every 3 mm."""
    pts, x = [(0.0, 0.70)], 4.0
    while x < 50.0:
        pts += [(x, 0.70), (x + 0.06, 0.64), (x + 0.10, 0.64), (x + 0.16, 0.70)]
        x += 3.0
    return (*pts, (60.0, 0.70))


@needs_rust
@pytest.mark.parametrize("name", ["pads", "weave", "slots"])
def test_the_errors_cover_what_lumping_leaves_out(name, tmp_path, monkeypatch):
    """Many short changes: the length-weighted mean of L and C of the same line cut without any lumping lies
    within the lumps' part of the errors of the sections that have them."""
    lines = {"A": [(F, ((0.0, 0.0), (60.0, 0.0)))], "B": [(F, _weave() if name == "weave" else
                                                           ((0.0, 0.7), (60.0, 0.7)))]}
    if name == "slots":                                             # the plane has a 0.15 mm slot every 2 mm
        def plane(b):
            for k in range(28):
                b.zone("GND", IN1, box(2.0 * k + 2.15, -8.0, 2.0 * k + 4.0, 8.0))
        board = syn.lines_board("si_slots", lines, planes=(), extra=plane)
    else:
        board = syn.lines_board("si_lumps", lines, extra=_antipads if name == "pads" else None)
    members, cache = _members(board, ("A", "B")), _cache(tmp_path)
    lumped = cp.coupled_geometry(members)
    monkeypatch.setattr(cp, "LUMP_H", 0.0)
    fine = cp.coupled_geometry(members)
    assert len(fine.sections) > 3 * len(lumped.sections)
    assert sum(s.lumped_mm for s in lumped.sections) > 1.0 and not any(s.lumps for s in fine.sections)
    truth = cp.section_matrices(fine.sections, SUPER_QUICK, cache=cache)
    checked = 0
    for s, m in zip(lumped.sections, cp.section_matrices(lumped.sections, SUPER_QUICK, cache=cache)):
        if not s.lumps:
            continue
        alone = cp.section_matrices([replace(s, lumps=())], SUPER_QUICK, cache=cache)[0]
        a, b = s.spans[0].start_mm, s.spans[0].end_mm
        parts = [(min(b, x.spans[0].end_mm) - max(a, x.spans[0].start_mm), t) for x, t in
                 zip(fine.sections, truth)]
        parts = [(d, t) for d, t in parts if d > 0]
        assert math.fsum(d for d, _ in parts) == pytest.approx(b - a, abs=1e-3)
        for f, e in (("l_h_per_m", "l_error_h_per_m"), ("c_f_per_m", "c_error_f_per_m")):
            mean = sum(d * getattr(t, f) for d, t in parts) / (b - a)
            off, stated = np.abs(mean - getattr(m, f)), getattr(m, e) - getattr(alone, e)
            assert np.all(off <= stated * (1 + 1e-6) + 1e-9 * np.abs(mean))
            assert np.all(stated > 0)
        # Kf too: of the mean L and C, and the mean of the cuts' own
        at = np.array([cp.kf_matrix(t.l_h_per_m, t.c_f_per_m) for _, t in parts])
        mean = np.tensordot([d / (b - a) for d, _ in parts], at, axes=1)
        of_mean = cp.kf_matrix(*(sum(d * getattr(t, f) for d, t in parts) / (b - a)
                                 for f in ("l_h_per_m", "c_f_per_m")))
        stated = m.kf_error_s_per_m - alone.kf_error_s_per_m
        for x in (mean, of_mean):
            off = np.abs(x - cp.kf_matrix(m.l_h_per_m, m.c_f_per_m))
            assert np.all(off <= stated * (1 + 1e-6) + 1e-9 * np.abs(x).max()) and stated[0, 1] > 0
        checked += 1
    assert checked


def _far_cut(case, state, near_mm):
    """One of the cuts FAR_CHANGE_PCT rests on: layers bottom up at ``zs`` (0.035 mm of copper), planes on
    ``planes``, the members (layer, u0, u1). Within ``near_mm`` of the members the planes are whole; beyond,
    ``state`` says what is there."""
    zs, planes, er, members, mask = case
    mid = 0.5 * (min(m[1] for m in members) + max(m[2] for m in members))
    lo, hi = min(m[1] for m in members) - near_mm, max(m[2] for m in members) + near_mm
    w = 1.5 * (hi - mid)
    copper = []
    for k, z in enumerate(zs):
        own = k in planes or any(m[0] == k for m in members)
        there = {"none": (0, 0), "planes": (k in planes,) * 2, "full": (1, 1), "left": (k in planes, 0),
                 "left full": (1, 0), "coplanar": (own, own)}[state]
        spans = [(mid - w if there[0] else lo, mid + w if there[1] else hi)] if k in planes else [
            x for x, on in zip(((mid - w, lo), (hi, mid + w)), there) if on]
        copper += [CutCopper("reference", "0 V", f"L{k}", round(a, 6), round(b, 6), z, z + 0.035)
                   for a, b in spans]
    lines = [CutCopper("neighbour" if i else "signal", f"N{i}", f"L{k}", a, b, zs[k], zs[k] + 0.035)
             for i, (k, a, b) in enumerate(members)]
    bands = tuple(xa.DielectricBand(a + (0.035 if a == 0 else 0), b, er) for a, b in zip(zs, zs[1:]))
    return Cut(lines[0], (*lines[1:], *copper), bands, (mid - w, mid + w), mask)


def _two(layer, w, gap):
    return [(layer, -gap / 2 - w, -gap / 2), (layer, gap / 2, gap / 2 + w)]


ONE, SYM = (0.0, 0.235), (0.0, 0.235, 0.47)
FAR_CASES = {
    "microstrip": (ONE, (0,), 4.3, _two(1, 0.2, 0.2), ()),
    "microstrip, h 0.1": ((0.0, 0.135), (0,), 4.3, _two(1, 0.1, 0.1), ()),
    "microstrip, gap 3 w": (ONE, (0,), 4.3, _two(1, 0.2, 0.6), ()),
    "microstrip, w 3 h": (ONE, (0,), 4.3, _two(1, 0.6, 0.2), ()),
    "microstrip, narrow, mask": (ONE, (0,), 4.3, _two(1, 0.1, 0.1), (CutMask("F.Mask", 0.025, 3.5),)),
    "microstrip, second plane": ((0.0, 1.035, 1.27), (0, 1), 4.3, _two(2, 0.2, 0.2), ()),
    "microstrip, unequal, gap 6 h": (ONE, (0,), 4.3, [(1, -0.9, -0.6), (1, 0.6, 0.72)], ()),
    "microstrip, three": (ONE, (0,), 4.3, [(1, -0.5, -0.3), (1, -0.1, 0.1), (1, 0.3, 0.5)], ()),
    "microstrip, low er": (ONE, (0,), 2.2, _two(1, 0.2, 0.2), ()),
    "microstrip, empty layer, plane at 3 h": ((0.0, 0.435, 0.67), (0,), 4.3, _two(2, 0.2, 0.2), ()),
    "microstrip, empty layer, plane at 6 h": ((0.0, 1.035, 1.27), (0,), 4.3, _two(2, 0.2, 0.2), ()),
    "stripline": (SYM, (0, 2), 4.3, _two(1, 0.2, 0.2), ()),
    "stripline, 1 : 4": ((0.0, 0.235, 1.07), (0, 2), 4.3, _two(1, 0.2, 0.2), ()),
    "stripline, gap 6 h": (SYM, (0, 2), 4.3, _two(1, 0.2, 1.2), ()),
    "broadside": ((0.0, 0.235, 0.47, 0.705), (0, 3), 4.3, [(1, -0.1, 0.1), (2, -0.05, 0.15)], ()),
}


@needs_rust
@pytest.mark.parametrize("case", FAR_CASES)
def test_far_copper_moves_less_than_stated(case):
    """Whatever is beyond the near distance: every term within FAR_CHANGE_PCT, a margin of 1.5 on it."""
    near = cp._near_mm(_far_cut(FAR_CASES[case], "planes", 50.0))
    got = []
    for state in ("none", "planes", "full", "coplanar", "left", "left full"):
        section = X.cut_cross_section(_far_cut(FAR_CASES[case], state, near)).section
        m = solve(section, resolved(section, QUICK.mesh).refined(0.5))
        got.append((np.linalg.inv(m.c0_f_per_m), np.asarray(m.c_f_per_m)))
    ell, c = got[1][0] * mu_0 * epsilon_0, got[1][1]
    slow = np.sqrt(np.diag(ell) * np.diag(c))
    kf = np.array([cp.kf_matrix(x * mu_0 * epsilon_0, y) for x, y in got])
    assert 1.5 * 100 * (np.ptp(kf, axis=0) / np.sqrt(np.outer(slow, slow))).max() <= cp.FAR_KF_PCT
    for a in map(np.array, zip(*got)):
        own = np.sqrt(np.diag(a[1]))
        change = 100 * ((a.max(axis=0) - a.min(axis=0)) / np.outer(own, own)).max()
        assert 1.5 * change <= cp.FAR_CHANGE_PCT


@needs_rust
def test_the_entry_keeps_every_mesh_level_and_is_solved_once(tmp_path, monkeypatch):
    g = cp.coupled_geometry(_members(syn.parallel_lines_board(), ("A", "B")))
    cache = _cache(tmp_path)
    first = cp.section_matrices(g.sections, QUICK, cache=cache)[0]
    key = X.cache_key(g.sections[0].cut, QUICK, kind=X.coupled_kind(QUICK))
    entry = cache.get(key)
    assert [x["refinement"] for x in entry["levels"]] == [0.25, 0.5]
    monkeypatch.setattr(X, "solve", lambda *a, **k: pytest.fail("solved again"))
    again = cp.group_matrices(g.sections[0], QUICK, cache=X.ExtractionCache(tmp_path / "cache"))
    assert np.array_equal(first.c_f_per_m, again.c_f_per_m) and again.level == "quick"
    levels = [np.array(x["c"]) for x in entry["levels"]]
    assert np.all(again.c_error_f_per_m >= np.abs(levels[1] - levels[0]).min())
    assert again.error_reliable and not again.reason


def test_old_cache_entries_are_untouched(monkeypatch):
    """The keys 0.6.2 gives a cut, for every kind: computed with 0.6.2's own code (tag v0.6.2) for this cut,
    with the release and mesher versions fixed here."""
    monkeypatch.setattr(X.coppernicus, "__version__", "0.6.2")
    monkeypatch.setattr(X.mesher_session, "version", lambda name: "0.1.1")
    b = xa.DielectricBand(0.035, 0.235, 4.5, 0.02)
    cut = Cut(CutCopper("signal", "S", "F.Cu", -0.1, 0.1, 0.235, 0.27),
              (CutCopper("neighbour", "N", "F.Cu", 0.3, 0.5, 0.235, 0.27),
               CutCopper("reference", "GND", "B.Cu", -3.0, 3.0, 0.0, 0.035)), (b,), (-3.0, 3.0))
    got = {}
    for kind in ("extraction", "2h", "8h", "4h", "d_rel", "skin", "skin 4h", "probe -1 1"):
        got[kind] = X.cache_key(cut, kind=kind)[:16]
    got["quick"] = X.cache_key(cut, QUICK)[:16]
    got["super_quick"] = X.cache_key(cut, SUPER_QUICK)[:16]
    got["target"] = X.cache_key(cut, X.ExtractorSettings(target_pct=5.0))[:16]
    assert got == KEYS_0_6_2
    assert len({X.cache_key(cut, s, kind=X.coupled_kind(s)) for s in (X.ExtractorSettings(), QUICK,
                                                                      SUPER_QUICK)}
               | set(got.values())) == 3 + len(set(got.values()))


KEYS_0_6_2 = {
    "extraction": "ba9e2e55c7f3d8a6", "2h": "2317ca939413b0dd", "8h": "3b676cada1cb4771",
    "4h": "bc949f12a8f80b96", "d_rel": "f9fb07e70c9e8cb6", "skin": "87baf702c70ebdda",
    "skin 4h": "1e465fcf362a4e2d", "probe -1 1": "3e8e61f80da2493e", "quick": "6484cf3dd1dab1ef",
    "super_quick": "9db5c3ad9e87e9e2", "target": "6484cf3dd1dab1ef"}
