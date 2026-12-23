"""The extraction of some stretches of a path (``extract_channel(stretches=...)``): what a crosstalk group
asks for the line outside its coupled sections. The same windows, cuts and cache keys as the whole path's
extraction gives there; nothing joined over what lies between two stretches."""

from __future__ import annotations

import math

import pytest

from coppernicus.engine import meshing
from coppernicus.engine import synthetic as syn
from coppernicus.engine.si import extract as X
from coppernicus.engine.si import sections as sec
from coppernicus.engine.si.topology import net_graph

pytestmark = pytest.mark.skipif("rust" not in meshing.available(),
                                reason="the rust mesher (coppermesh) is not installed")
REFS = ("GND",)
QUICK = X.ExtractorSettings(quick=True)


def _channel(board, cache, window_mm=None, **options):
    g = net_graph(board, "SIG")
    path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)
    return X.extract_channel(board, g, path, REFS, syn.si_materials(), window_mm=window_mm,
                             settings=options.pop("settings", QUICK), cache=cache, **options)


def _tiles(ch, stretches):
    """The segments cover each stretch's line exactly, in order, and nothing else."""
    want = [(max(a, s.start_mm), min(b, s.end_mm)) for a, b in stretches for s in ch.sections.sections
            if min(b, s.end_mm) - max(a, s.start_mm) > 1e-9]
    assert math.fsum(s.length_mm for s in ch.segments) == pytest.approx(
        math.fsum(b - a for a, b in want), abs=1e-9)
    for s in ch.segments:
        assert any(a - 1e-9 <= s.start_mm and s.end_mm <= b + 1e-9 for a, b in stretches)
    for a, b in zip(ch.segments, ch.segments[1:]):
        assert a.end_mm <= b.start_mm + 1e-9


@pytest.fixture(scope="module")
def whole(tmp_path_factory):
    cache = X.ExtractionCache(tmp_path_factory.mktemp("whole"))
    return _channel(syn.neighbour_board(), cache, 0.7), cache


def test_the_stretches_alone_are_extracted_as_on_the_whole_path(whole):
    """AGG from 10 to 30 mm: inside, outside and across its end, and two stretches of one section."""
    ch, cache = whole
    stretches = [(1.0, 2.0), (3.0, 4.0), (9.5, 12.0), (20.0, 20.01)]
    part = _channel(syn.neighbour_board(), cache, 0.7, stretches=stretches)
    _tiles(part, stretches)
    assert part.sections == ch.sections and part.relevance == ch.relevance
    assert part.counts["d_rel_misses"] == 0
    for s in part.segments:
        mid = 0.5 * (s.start_mm + s.end_mm)
        same = next(x for x in ch.segments if x.start_mm <= mid <= x.end_mm)
        assert (s.window_mm, s.window_reasons) == (same.window_mm, same.window_reasons)
        assert s.section in (same.spans_sections or (same.section,))
        assert s.error_text and s.extraction.z_line_ohm > 0
        if s.members == same.members == 1 and s.uniform and same.uniform:
            assert s.cut_keys == same.cut_keys and s.extraction.z_line_ohm == same.extraction.z_line_ohm
    assert [s for s in part.segments if s.end_mm <= 2.0] and [
        s for s in part.segments if 3.0 <= s.start_mm and s.end_mm <= 4.0]             # not joined


def test_whole_sections_as_stretches_find_every_cut_in_the_cache(whole):
    ch, cache = whole
    keep = [s for s in ch.sections.sections if s.index % 2 == 0]
    part = _channel(syn.neighbour_board(), cache, 0.7, stretches=[(s.start_mm, s.end_mm) for s in keep])
    assert part.counts["solves"] == part.counts.get("misses", 0) == 0
    assert {s.section for s in part.segments} == {s.index for s in keep}


def test_the_probe_still_finds_a_neighbour_beyond_the_window_beside_a_stretch(tmp_path):
    """AGG lies wholly beyond a 0.5 mm window (quick, a window under the default: probed): the stretch's
    window doubles for its Kb as the whole path's does, and only the stretch is walked there."""
    cache = X.ExtractionCache(tmp_path)
    ch = _channel(syn.neighbour_board(), cache, 0.5)
    walks = []
    real = sec._channel_sections

    def walked(*args):
        walks.append((args[5], args[9] if len(args) > 9 else None))
        return real(*args)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sec, "_channel_sections", walked)
        part = _channel(syn.neighbour_board(), cache, 0.5, stretches=[(15.0, 15.2)])
    (s,) = part.segments
    same = next(x for x in ch.segments if x.start_mm <= 15.0 and x.end_mm >= 15.2)
    assert any("couples into the line" in r and "AGG" in r for r in s.window_reasons)
    assert (s.window_mm, s.window_reasons, s.next_neighbour, s.next_kb) == (
        same.window_mm, same.window_reasons, same.next_neighbour, same.next_kb)
    assert [w for w, over in walks if over is None] == [None, 0.5]          # the starting window's
    assert {w for w, over in walks if over is not None} == {1.0, 2.0}


@pytest.mark.parametrize("workers", [1, 2])
def test_many_short_stretches_across_clearance_holes(tmp_path, workers):
    """Some fifty stretches of 0.01 to 0.05 mm, as between coupled sections at via holes: one segment run
    each, the same numbers in one process and in two."""
    board = syn.stripline_board()
    stretches = [(1.0 + 0.55 * k, 1.0 + 0.55 * k + 0.01 * (1 + k % 5)) for k in range(50)]
    ch = _channel(board, X.ExtractionCache(tmp_path), stretches=stretches, t_r_s=0.5e-9, workers=workers)
    _tiles(ch, [x for x in stretches])
    assert all(s.extraction is not None and s.error_text for s in ch.segments)


@pytest.mark.parametrize("stretches", [[(2.0, 1.0)], [(1.0, 3.0), (2.0, 4.0)], [(5.0, 6.0), (1.0, 2.0)]])
def test_stretches_must_be_in_order_and_apart(whole, stretches):
    with pytest.raises(ValueError, match="in order and apart"):
        _channel(syn.neighbour_board(), whole[1], 0.7, stretches=stretches)


def test_no_stretch_at_all_is_an_empty_extraction(whole):
    part = _channel(syn.neighbour_board(), whole[1], 0.7, stretches=[])
    assert part.segments == () and part.sections == whole[0].sections


def test_the_accuracy_target_s_cells_stay_in_their_stretch(tmp_path):
    stretches = [(2.0, 3.0), (4.0, 5.5), (9.0, 12.0)]
    ch = _channel(syn.neighbour_board(), X.ExtractionCache(tmp_path), stretches=stretches,
                  settings=X.ExtractorSettings(target_pct=5.0), t_r_s=0.5e-9)
    _tiles(ch, stretches)
