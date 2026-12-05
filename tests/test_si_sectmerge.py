"""SI section merging (Task sectmerge): the relevance distance d_rel, the growth trigger keyed on copper
within it, strict pruning, merging at the 2h level, the retry of a cut the mesher refuses, and the probe
skip of a growing round.

Bit-identity: with nothing pruned, merged, retried or held, the extraction is the same as the path before
section merging (``extract._SECTMERGE = False``), compared EXACTLY (``==`` on every value, key and issue,
no tolerance), as test_si_sections_batch.py does: identical means bit for bit.

Every criterion here comes from the synthetic boards of :mod:`coppernicus.engine.synthetic` (reproducible);
none from a private board.
"""

from __future__ import annotations

import math

import pytest

from coppernicus.engine import synthetic as syn
from coppernicus.engine.si import extract as X
from coppernicus.engine.si.sections import Cut, CutCopper
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.synthetic import IN1, F, SyntheticBoard

REFS = ("GND",)


def _channel(board, cache, window_mm=None, settings=None, workers=1):
    g = net_graph(board, "SIG")
    path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)
    return X.extract_channel(board, g, path, REFS, syn.si_materials(), window_mm=window_mm, settings=settings,
                             cache=cache, workers=workers)


def _both(board, tmp_path, monkeypatch, **kw):
    """(the path before section merging, with section merging), each with a fresh cache."""
    monkeypatch.setattr(X, "_SECTMERGE", False)
    old = _channel(board, X.ExtractionCache(tmp_path / "old"), **kw)
    monkeypatch.setattr(X, "_SECTMERGE", True)
    new = _channel(board, X.ExtractionCache(tmp_path / "new"), **kw)
    return old, new


def merge_board():
    """A board built to merge: the microstrip line (F.Cu, 40 mm over a GND plane on In1.Cu, h = 0.2 mm,
    d_rel about 12.5 h = 2.5 mm) with copper that starts and ends along it beyond d_rel but inside the
    default window (30 h = 6 mm): a GND pour block at 3.5-5 mm from x = 10 to 30 mm and a track of net FAR
    at 4 mm from x = 15 to 25 mm. Without pruning their ends cut the line into five sections."""
    g, b = syn.Microstrip, SyntheticBoard("si_merge", syn.si_stackup())
    syn._ends(b, g.NET, (g.X0, 0.0), (g.X1, 0.0))
    b.track(g.NET, F, g.W, (g.X0, 0.0), (g.X1, 0.0))
    syn._si_plane(b, IN1, (-5.0, -8.0, 45.0, 8.0))
    from shapely.geometry import box
    b.zone("GND", F, box(10.0, 3.5, 30.0, 5.0))
    b.track("FAR", F, 0.15, (15.0, -4.0), (25.0, -4.0))
    return b.snapshot()


# ---- d_rel ------------------------------------------------------------------------------------------------


def test_d_rel_rule_takes_two_grid_points_in_a_row_and_interpolates_the_decay():
    t = X.D_REL_THRESHOLD_PCT
    assert X._d_rel_h([(2.0, 0.01), (3.0, 0.01)]) == 2.0
    assert X._d_rel_h([(2.0, 1.0), (3.0, 0.01), (5.0, 0.03), (8.0, 0.01), (12.0, 0.01)]) == pytest.approx(
        5.0 + 3.0 * math.log(0.03 / t) / math.log(0.03 / 0.01))
    assert X._d_rel_h([(2.0, 1.0), (3.0, 0.01)]) is None             # one point below: not decided
    assert X._d_rel_h([(2.0, math.inf), (3.0, 0.01), (5.0, 0.01)]) == 3.0


def test_d_rel_of_the_synthetic_microstrip_and_stripline(tmp_path):
    """Synthetic sources of D_REL_GRID_H's comment: microstrip about 12.5 h, stripline about 2.5-3 h."""
    for make, lo, hi in ((syn.microstrip_board, 10.0, 16.0), (syn.stripline_board, 2.0, 5.0)):
        board = make()
        g = net_graph(board, "SIG")
        from coppernicus.engine.si.sections import PathCutter
        cutter = PathCutter(board, g, g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id),
                            REFS, syn.si_materials())
        base = cutter.sections(None)
        counts = {}
        rel = X._relevance(cutter, base.sections, X.ExtractorSettings(), X.ExtractionCache(tmp_path / "c"),
                           X._Runner(1), counts)
        longest = max(base.sections, key=lambda s: s.length_mm)
        r = rel[X.situation_key(longest.cut)]
        assert r.d_rel_h is not None and lo <= r.d_rel_h <= hi, (make.__name__, r.spreads)
        assert counts["d_rel_situations"] == len(rel) and counts["d_rel_solves"] > 0


def _cut(copper):
    sig = CutCopper("signal", "SIG", "F.Cu", -0.1, 0.1, 0.0, 0.035)
    return Cut(sig, tuple(copper), (), (-2.0, 2.0))


def test_the_growth_trigger_counts_clipped_copper_only_within_d_rel():
    plane = CutCopper("reference", "GND", "In1.Cu", -2.0, 2.0, -0.235, -0.2)
    far = CutCopper("neighbour", "A", "F.Cu", 1.5, 2.0, 0.0, 0.035)          # cut by the edge, beyond 1 mm
    near_a = CutCopper("neighbour", "A", "F.Cu", 0.3, 0.5, 0.0, 0.035)       # the same net within 1 mm
    near_b = CutCopper("neighbour", "B", "F.Cu", -1.9, -1.0, 0.0, 0.035)     # within 1 mm, not cut
    cut_far = _cut([plane, far])
    assert X._near_clipped(cut_far, None) == ["A"]                         # without d_rel: as before
    assert X._near_clipped(cut_far, 1.0) == []
    assert X._near_clipped(_cut([plane, far, near_a]), 1.0) == ["A"]       # a net cut by the edge, held whole
    assert X._near_clipped(_cut([plane, near_b]), 1.0) == []               # not cut by the edge at all


# ---- exactness --------------------------------------------------------------------------------------------


def _same_segments(a: X.ChannelExtraction, b: X.ChannelExtraction):
    assert len(a.segments) == len(b.segments)
    for x, y in zip(a.segments, b.segments):
        for f in ("index", "section", "start_mm", "end_mm", "uniform", "depth", "window_mm", "cut_keys",
                  "variation_pct", "blocking", "window_reasons", "next_neighbour", "next_kb"):
            assert getattr(x, f) == getattr(y, f), f
        assert (x.extraction is None) == (y.extraction is None)
        if x.extraction is not None:
            for f in ("z_line_ohm", "delay_s_per_m", "estimate_pct", "estimate_reliable", "kb", "held"):
                assert getattr(x.extraction, f) == getattr(y.extraction, f), f
            assert (x.extraction.c_f_per_m == y.extraction.c_f_per_m).all()
        assert x.estimate_pct == y.estimate_pct and x.merge_bound_pct is None and x.relevance_bound_pct is None
    assert [(i.kind, i.message) for i in a.issues] == [(i.kind, i.message) for i in b.issues]
    assert a.cuts.keys() == b.cuts.keys()


@pytest.mark.parametrize("make,window", [(syn.microstrip_board, None), (syn.neighbour_board, 0.7)])
def test_bit_identical_when_nothing_is_pruned_merged_or_retried(make, window, tmp_path, monkeypatch):
    old, new = _both(make(), tmp_path, monkeypatch, window_mm=window)
    assert new.counts["pieces_joined"] == new.counts["pieces_uniform_within_d_rel"] == 0
    assert new.counts["merge_groups"] == 0
    _same_segments(old, new)


# ---- pruning and merging ------------------------------------------------------------------------------------


def test_copper_beyond_d_rel_is_pruned_and_the_line_keeps_its_constants(tmp_path, monkeypatch):
    """Gates (brief): every original section's Z0 and delay against the segment that now covers it, within
    0.1 % plus both estimates; the leg's total delay within 0.1 %."""
    old, new = _both(merge_board(), tmp_path, monkeypatch)
    assert new.counts["pieces_joined"] >= 3 and len(new.segments) < len(old.segments)
    assert new.counts["pieces_after_merging"] == len(new.segments)
    for s in old.segments:
        m = 0.5 * (s.start_mm + s.end_mm)
        t = next(x for x in new.segments if x.start_mm - 1e-9 <= m <= x.end_mm + 1e-9)
        allow = X.MERGE_TOL_PCT + s.estimate_pct + t.estimate_pct
        assert 100 * abs(t.extraction.z_line_ohm / s.extraction.z_line_ohm - 1) <= allow
        assert 100 * abs(t.extraction.delay_s_per_m / s.extraction.delay_s_per_m - 1) <= allow
    joined = [x for x in new.segments if x.relevance_bound_pct is not None]
    assert joined and all(x.relevance_bound_pct == X.D_REL_THRESHOLD_PCT for x in joined)
    assert all("relevance distance" in x.error_text for x in joined if x.estimate_reliable)

    def total(ch):
        return math.fsum(x.length_mm * x.extraction.delay_s_per_m for x in ch.segments)
    assert 100 * abs(total(new) / total(old) - 1) <= X.MERGE_TOL_PCT
    assert math.fsum(x.length_mm for x in new.segments) == pytest.approx(
        math.fsum(x.length_mm for x in old.segments), abs=1e-9)


def test_a_tolerance_at_or_below_the_threshold_and_noise_merges_nothing(tmp_path):
    assert X.merge_band_pct(X.D_REL_THRESHOLD_PCT + X.COARSE_NOISE_PCT) <= 0.0
    st = X.ExtractorSettings(merge_tolerance_pct=X.D_REL_THRESHOLD_PCT + X.COARSE_NOISE_PCT)
    ch = _channel(merge_board(), X.ExtractionCache(tmp_path / "c"), settings=st)
    assert ch.counts["merge_groups"] == 0 and ch.counts.get("coarse_solves", 0) == 0


# ---- the retry of a refused cut ------------------------------------------------------------------------------


def test_a_cut_the_mesher_refuses_is_solved_once_more_on_the_grid(tmp_path, monkeypatch):
    real = X.extract_section
    calls = []

    def refuse_first(section, mesh, control):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the mesh covers the copper of 'reference:GND'")
        return real(section, mesh, control)
    cut = _channel(syn.microstrip_board(), X.ExtractionCache(tmp_path / "a")).segments[0].cut
    monkeypatch.setattr(X, "extract_section", refuse_first)
    e, _ = X._cut_result(cut, X.ExtractorSettings(), X.cache_key(cut))
    assert len(calls) == 2 and e.cut_key == cut.key
    assert any(w.startswith(X.SNAPPED_TEXT) for w in e.warnings)
    calls.clear()
    monkeypatch.setattr(X, "_SECTMERGE", False)
    with pytest.raises(RuntimeError, match="covers the copper"):
        X._cut_result(cut, X.ExtractorSettings(), X.cache_key(cut))
