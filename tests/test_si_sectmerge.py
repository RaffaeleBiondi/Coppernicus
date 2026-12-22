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
import os
import sys

import pytest
from scipy.constants import epsilon_0, mu_0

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


def hold_board():
    """A board whose window grows to 4×: the microstrip line (F.Cu over the In1.Cu plane, h = 0.2 mm, d_rel
    about 2.5 mm, default window 6 mm) with a WIDE pour from 1 to 18 mm beside its middle 30 mm (near
    copper the 1× and 2× windows cut) and three FAR tracks at 5, 8 and 15 mm on the other side (beyond
    d_rel, inside the 4× window). Held against no hold (2 workers, cold): ΔZ −0.0077 %, Δτ +0.0028 %, 5 → 2
    matrix conductors, 178 → 16 s."""
    g, b = syn.Microstrip, SyntheticBoard("si_hold", syn.si_stackup())
    syn._ends(b, g.NET, (g.X0, 0.0), (g.X1, 0.0))
    b.track(g.NET, F, g.W, (g.X0, 0.0), (g.X1, 0.0))
    syn._si_plane(b, IN1, (-5.0, -30.0, 45.0, 30.0))
    from shapely.geometry import box
    b.zone("WIDE", F, box(g.X0 + 5.0, 1.0, g.X1 - 5.0, 18.0))
    for k, y in enumerate((-5.0, -8.0, -15.0)):
        b.track(f"FAR{k}", F, 0.15, (g.X0 + 5.0, y), (g.X1 - 5.0, y))
    return b.snapshot()


# ---- d_rel ------------------------------------------------------------------------------------------------


def test_d_rel_rule_takes_two_grid_points_in_a_row_and_interpolates_the_decay():
    t = X.D_REL_THRESHOLD_PCT
    assert X._d_rel_h([(2.0, 0.01), (3.0, 0.01)]) == 2.0
    # the rule's own interpolation written out: the same operations, 1e-12 relative covers their rounding
    assert X._d_rel_h([(2.0, 1.0), (3.0, 0.01), (5.0, 0.03), (8.0, 0.01), (12.0, 0.01)]) == pytest.approx(
        5.0 + 3.0 * math.log(0.03 / t) / math.log(0.03 / 0.01), rel=1e-12, abs=0.0)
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


def _same_segments(a: X.ChannelExtraction, b: X.ChannelExtraction, unmerged: bool = True):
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
        assert x.estimate_pct == y.estimate_pct
        assert (x.merge_bound_pct, x.relevance_bound_pct) == ((None, None) if unmerged else (
            y.merge_bound_pct, y.relevance_bound_pct))
    assert [(i.kind, i.message) for i in a.issues] == [(i.kind, i.message) for i in b.issues]
    assert a.cuts.keys() == b.cuts.keys()


@pytest.mark.parametrize("make,window", [(syn.microstrip_board, None), (syn.neighbour_board, 0.7)])
def test_bit_identical_when_nothing_is_pruned_merged_or_retried(make, window, tmp_path, monkeypatch):
    old, new = _both(make(), tmp_path, monkeypatch, window_mm=window)
    assert new.counts["pieces_joined"] == new.counts["pieces_uniform_within_d_rel"] == 0
    assert new.counts["merge_groups"] == 0
    _same_segments(old, new)


# ---- pruning and merging -----------------------------------------------------------------------------------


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


# ---- the far hold -----------------------------------------------------------------------------------------


def test_held_far_holds_only_other_net_copper_wholly_beyond_d_rel_and_not_cut_by_the_window(tmp_path):
    seg = next(x for x in _channel(merge_board(), X.ExtractionCache(tmp_path / "c")).segments
               if any(c.net == "FAR" for c in x.cut.copper))
    cut = seg.cut
    held, n = X.held_far(cut, 2.5)              # FAR lies at 4 mm (beyond); the GND block is a reference
    assert n == sum(1 for c in cut.copper if c.net == "FAR") >= 1
    assert all(c.role == "reference" and c.net == X.FAR_PREFIX + "FAR" for c in held.copper
               if c.net and c.net.endswith("FAR"))
    assert [c for c in held.copper if not (c.net or "").endswith("FAR")] == \
        [c for c in cut.copper if c.net != "FAR"]
    assert X.held_far(cut, 5.0) == (cut, 0)            # nothing beyond 5 mm
    lo, hi = cut.window_mm
    s0 = cut.signal
    edge = CutCopper("neighbour", "EDGE", s0.layer, lo, lo + 0.3, s0.z0_mm, s0.z1_mm)
    clipped = Cut(cut.signal, cut.copper + (edge,), cut.dielectrics, cut.window_mm, cut.masks)
    assert all(c.net == "EDGE" and c.role == "neighbour" for c in X.held_far(clipped, 2.5)[0].copper
               if (c.net or "").endswith("EDGE"))    # cut by the window: held whole by the extraction already


def test_the_far_hold_never_splits_a_net_or_a_floating_island():
    """Step F review C1: a net (or a floating island) with copper both within and beyond d_rel is held
    whole or not at all: its near copper floating free while its far copper is held at 0 V moved Z by up to
    1.5 % on the synthetic microstrip. Here nothing of net N (a trace within d_rel and a stretch beyond it)
    and nothing of the island straddling d_rel is held; net M and the island wholly beyond are."""
    plane = CutCopper("reference", "GND", "In1.Cu", -2.0, 2.0, -0.235, -0.2)
    n_near = CutCopper("neighbour", "N", "F.Cu", 0.3, 0.65, 0.0, 0.035)       # gap 0.2: within d_rel 1
    n_far = CutCopper("neighbour", "N", "F.Cu", -1.6, -1.2, 0.0, 0.035)       # gap 1.1: beyond it
    m_far = CutCopper("neighbour", "M", "F.Cu", 1.3, 1.5, 0.0, 0.035)         # gap 1.2: wholly beyond
    f_near = CutCopper("floating", None, "F.Cu", 0.8, 1.2, 0.0, 0.035)        # gap 0.7 ...
    f_far = CutCopper("floating", None, "F.Cu", 1.2, 1.25, 0.0, 0.035)        # ... touching it, gap 1.1
    f_alone = CutCopper("floating", None, "F.Cu", -1.9, -1.7, 0.0, 0.035)     # its own island, gap 1.6
    cut = _cut([plane, n_near, n_far, m_far, f_near, f_far, f_alone])
    held, n = X.held_far(cut, 1.0)
    by = dict(zip(cut.copper, held.copper))
    assert by[n_near] == n_near and by[n_far] == n_far                       # N: never split
    assert by[f_near] == f_near and by[f_far] == f_far                       # the straddling island too
    assert by[m_far].role == "reference" and by[m_far].net == X.FAR_PREFIX + "M"
    assert by[f_alone].role == "reference" and by[f_alone].net == X.FAR_PREFIX + "floating copper"
    assert by[plane] == plane and n == 2


def test_the_hold_counts_take_every_cut_of_every_final_piece():
    """Step F review I3: a piece held only in an end cut (or a subdivision half) counts, for the pieces and
    for its section (the assumption and the warning key on them)."""
    plane = CutCopper("reference", "GND", "In1.Cu", -2.0, 2.0, -0.235, -0.2)
    mid = _cut([plane])
    end = _cut([plane, CutCopper("reference", X.FAR_PREFIX + "M", "F.Cu", 1.3, 1.5, 0.0, 0.035)])
    final = [[X._Piece(0.0, 1.0, False, mid, mid, end)], [X._Piece(1.0, 2.0, True, mid, mid, mid)]]
    assert X._hold_counts(final) == (1, 1)
    assert X._is_held(end) and not X._is_held(mid)


def test_only_windows_grown_to_the_hold_factor_with_a_d_rel_are_held(monkeypatch):
    from types import SimpleNamespace as NS
    cut = object()
    monkeypatch.setattr(X, "situation_key", lambda c: "k" if c is cut else "none")
    rel = {"k": X.Relevance(0.2, 2.5, ())}
    grown = [(NS(cut=cut), 6.0, NS(window=24.0), []), (NS(cut=cut), 6.0, NS(window=12.0), []),
             (NS(cut=object()), 6.0, NS(window=24.0), []), (NS(cut=cut), 6.0, NS(window=48.0), [])]
    assert X._held_sections(grown, rel) == {0: 2.5}          # 4x only: not 2x, not without d_rel, not 8x
    monkeypatch.setattr(X, "HOLD_WINDOW_FACTORS", ())
    assert X._held_sections(grown, rel) == {}


def test_the_far_hold_keeps_the_line_constants_within_its_bound_and_says_so(tmp_path, monkeypatch):
    """The far hold forced on the merge board's 1x window (FAR at 4 mm, beyond d_rel ~2.5 mm) against no
    hold: Z and delay within HOLD_BOUND_PCT, one conductor fewer, FAR's Kb still reported, the assumption
    and the warning stated; at the default factor (4x) nothing on this board is held (bit-identical)."""
    from coppernicus.service.si import _merge_warning
    board = merge_board()
    monkeypatch.setattr(X, "HOLD_WINDOW_FACTORS", ())
    off = _channel(board, X.ExtractionCache(tmp_path / "off"))
    assert off.counts["sections_held_far"] == 0
    monkeypatch.setattr(X, "HOLD_WINDOW_FACTORS", (4.0,))
    _same_segments(off, _channel(board, X.ExtractionCache(tmp_path / "four")), unmerged=False)
    monkeypatch.setattr(X, "HOLD_WINDOW_FACTORS", (1.0,))
    on = _channel(board, X.ExtractionCache(tmp_path / "on"))
    assert on.counts["sections_held_far"] >= 1 and on.counts["pieces_held_far"] >= 1
    held = [x for x in on.segments if any((c.net or "").startswith(X.FAR_PREFIX) for c in x.cut.copper)]
    assert held
    # I2/I3 (Step F review): every segment with a held cut (any of its three) carries the hold's bound in
    # its estimate, and the counts are those segments and their sections
    bound = [x for x in on.segments if x.hold_bound_pct is not None]
    assert set(map(id, held)) <= set(map(id, bound))
    assert on.counts["pieces_held_far"] == len(bound)
    assert on.counts["sections_held_far"] == len({x.section for x in bound})
    for s in bound:
        assert s.hold_bound_pct == X.HOLD_BOUND_PCT
        expected = s.extraction.estimate_pct + (s.variation_pct or 0.0)       # the property's own order
        for extra in (s.merge_bound_pct, s.relevance_bound_pct, X.HOLD_BOUND_PCT):
            expected += extra or 0.0
        assert s.estimate_pct == expected
        if s.estimate_reliable:
            assert "far copper held at 0 V" in s.error_text
    assert all(x.hold_bound_pct is None for x in off.segments)
    for s in held:
        m = 0.5 * (s.start_mm + s.end_mm)
        b = next(x for x in off.segments if x.start_mm - 1e-9 <= m <= x.end_mm + 1e-9)
        assert 100 * abs(s.extraction.z_line_ohm / b.extraction.z_line_ohm - 1) <= X.HOLD_BOUND_PCT
        assert 100 * abs(s.extraction.delay_s_per_m / b.extraction.delay_s_per_m - 1) <= X.HOLD_BOUND_PCT
        assert len(s.extraction.names) == len(b.extraction.names) - 1
        assert any(n == f"reference:{X.FAR_PREFIX}FAR" and 0.0 < k < 0.01 for n, k in s.extraction.kb)
    assert X.hold_text() in on.assumptions and X.hold_text() not in off.assumptions
    w = _merge_warning(on.counts, X.ExtractorSettings())
    assert "departure from spec A2" in w and f"{X.HOLD_BOUND_PCT:g} %" in w


def test_a_window_grown_to_4x_holds_its_far_copper_by_default(tmp_path):
    ch = _channel(hold_board(), X.ExtractionCache(tmp_path / "c"))
    assert ch.counts["sections_held_far"] == 1 and ch.counts["pieces_held_far"] >= 1
    held = [x for x in ch.segments if any((c.net or "").startswith(X.FAR_PREFIX) for c in x.cut.copper)]
    assert len(held) == 1
    s = held[0]
    lo, hi = s.cut.window_mm
    # the default window 30 h = 6 mm doubled twice, and the cut's half width: exact doublings and one
    # subtraction, so 1e-12 relative (rounding only, the same on every OS)
    assert s.window_mm == pytest.approx(0.5 * (hi - lo), rel=1e-12, abs=0.0)
    assert s.window_mm == pytest.approx(4 * 6.0, rel=1e-12, abs=0.0)
    far = {c.net for c in s.cut.copper if (c.net or "").startswith(X.FAR_PREFIX)}
    assert far == {f"{X.FAR_PREFIX}FAR{k}" for k in range(3)}
    assert set(s.extraction.names) == {X.LINE, "neighbour:WIDE"}
    kb = dict(s.extraction.kb)
    assert all(0.0 < kb[f"reference:{n}"] < X.ExtractorSettings().kb_limit for n in far)
    assert s.extraction.estimate_reliable and s.estimate_pct <= 0.5
    assert X.hold_text() in ch.assumptions
    from coppernicus.service.si import _segment
    doc = _segment(s, X.ExtractorSettings())             # the document's Kb names the held far copper
    assert set(doc.kb) == {"neighbour:WIDE"} | {f"reference:{n}" for n in far}


# ---- the retry of a refused cut ----------------------------------------------------------------------------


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


def test_only_a_mesher_refusal_gets_the_snapped_retry(tmp_path, monkeypatch):
    """Step F review M7: another failure (here a check of the extrapolated matrix) is raised at once, with no
    second full extraction and no "the mesher refused" warning."""
    cut = _channel(syn.microstrip_board(), X.ExtractionCache(tmp_path / "a")).segments[0].cut
    calls = []

    def fail(section, mesh, control):
        calls.append(1)
        raise RuntimeError("the extrapolated matrix is not positive definite")
    monkeypatch.setattr(X, "extract_section", fail)
    with pytest.raises(RuntimeError, match="not positive definite"):
        X._cut_result(cut, X.ExtractorSettings(), X.cache_key(cut))
    assert len(calls) == 1
    assert X._mesher_refused(RuntimeError("the mesh covers the copper of 'signal'"))
    assert not X._mesher_refused(RuntimeError("C is not positive definite"))


# ---- review minors: the relevance situation, pruning and merging conditions, failures reported -------------


def test_d_rel_fills_every_copper_layer_of_its_situation_whatever_the_order():
    """Step F review M3: a situation's d_rel cuts fill every copper layer any of its sections' start, middle
    or end cuts has (filling more never lowers the spread: conservative), the same in either order."""
    from types import SimpleNamespace as NS
    plane = CutCopper("reference", "GND", "In1.Cu", -2.0, 2.0, -0.235, -0.2)
    a = _cut([plane])
    inner = CutCopper("neighbour", "B", "In2.Cu", 1.0, 1.5, -0.5, -0.465)
    b_end = _cut([plane, inner])
    sa, sb = NS(cut=a, cut_start=a, cut_end=a), NS(cut=a, cut_start=a, cut_end=b_end)
    assert X.situation_key(a) == X.situation_key(b_end)
    for order in ((sa, sb), (sb, sa)):
        layers = X._situation_layers(order)[X.situation_key(a)]
        assert ("In2.Cu" in {x[2] for x in layers})
        fill = X._d_rel_cuts(a, 2.0, 0.2, layers)[0][1]
        assert any(c.layer == "In2.Cu" for c in fill.copper)


def _sections_for(grown_spec):
    """grown entries (section, w0, window, blocking) of stand-in sections for _prune/_merge's conditions."""
    from types import SimpleNamespace as NS
    out = []
    for i, (refs, width) in enumerate(grown_spec):
        sec = NS(index=i, layer_id=0, width_mm=width, references=refs, end=NS(kind="joint"), cut=None)
        out.append((sec, 6.0, NS(window=6.0, failed=None, beyond_kb={}), []))
    return out


def test_pruning_joins_only_sections_with_one_set_of_references(monkeypatch):
    """Step F review M5: two adjacent pieces with one signature but different confirmed references stay
    apart (the joined piece would take its first section's no-reference verdict)."""
    cut = _cut([CutCopper("reference", "GND", "In1.Cu", -2.0, 2.0, -0.235, -0.2)])
    monkeypatch.setattr(X, "situation_key", lambda c: "k")
    rel = {"k": X.Relevance(0.2, 1.0, ())}
    for refs, joined in (((("GND",), ("GND",)), 2), ((("GND",), ("PWR",)), 0)):
        grown = _sections_for([(refs[0], 0.2), (refs[1], 0.2)])
        final = [[X._Piece(0.0, 1.0, True, cut, cut, cut)], [X._Piece(1.0, 2.0, True, cut, cut, cut)]]
        counts = {}
        X._prune(grown, final, rel, counts, X._Runner(1))
        assert counts["pieces_joined"] == joined


def test_merging_requires_one_line_width(tmp_path, monkeypatch):
    """Step F review M6: pieces of two widths are not merged (a merged segment takes its first section's
    width, hence its R_dc, for its whole length), however close their 2h values."""
    cut = _cut([CutCopper("reference", "GND", "In1.Cu", -2.0, 2.0, -0.235, -0.2)])
    monkeypatch.setattr(X, "coarse_lines", lambda cuts, *a, **k: {c.key: (50.0, 6e-9, 1e-12) for c in cuts})
    for widths, groups in (((0.2, 0.2), 1), ((0.2, 0.25), 0)):
        grown = _sections_for([(("GND",), widths[0]), (("GND",), widths[1])])
        final = [[X._Piece(0.0, 1.0, True, cut, cut, cut)], [X._Piece(1.0, 2.0, True, cut, cut, cut)]]
        counts = {}
        X._merge(grown, final, X.ExtractorSettings(), X.ExtractionCache(tmp_path / "c"), X._Runner(1), counts)
        assert counts["merge_groups"] == groups


def test_d_rel_and_2h_failures_are_counted_and_said(tmp_path, monkeypatch):
    """Step F review M4 and M12: a failed d_rel solve is in its situation's Relevance (with its error), in
    the counts and in the notes (the channel's warnings), never dropped; a failed 2h solve likewise."""
    from coppernicus.engine.si.sections import PathCutter
    board = syn.microstrip_board()
    g = net_graph(board, "SIG")
    cutter = PathCutter(board, g, g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id), REFS,
                        syn.si_materials())
    base = cutter.sections(None)

    def refuse(cut, settings, level="2h"):        # _coarse_job also takes its level (owner ruling 2026-12-07)
        raise RuntimeError("the mesh covers the copper of 'signal'")
    monkeypatch.setattr(X, "_d_rel_job", refuse)
    monkeypatch.setattr(X, "_coarse_job", refuse)
    counts, notes = {}, []
    rel = X._relevance(cutter, base.sections, X.ExtractorSettings(), X.ExtractionCache(tmp_path / "c"),
                       X._Runner(1), counts, notes)
    r = rel[X.situation_key(base.sections[0].cut)]
    assert r.d_rel_mm is None and r.failures and "covers the copper" in r.failures[0]
    assert counts["d_rel_failures"] > 0 and counts["d_rel_solves"] == 0
    assert any("relevance distance" in n and "failed" in n for n in notes)
    got = X.coarse_lines([base.sections[0].cut], X.ExtractorSettings(), X.ExtractionCache(tmp_path / "d"),
                         X._Runner(1), counts, notes)
    assert got == {base.sections[0].cut.key: None}
    assert counts["coarse_failures"] == 1 and counts["coarse_solves"] == 0
    assert any(n.startswith("a 2h solve failed") for n in notes)


# ---- memory admission --------------------------------------------------------------------------------------


def test_admitted_jobs_give_the_serial_results_and_their_classes_are_weighed(tmp_path):
    """The pool's cut extractions under the memory admission: the same extractions as one process, bit for
    bit, and every class's weight measured (a peak resident memory, bytes) where it can be read."""
    ch = _channel(syn.neighbour_board(), X.ExtractionCache(tmp_path / "a"), window_mm=0.7)
    cuts = list({s.cut.key: s.cut for s in ch.segments if s.cut is not None}.values())
    assert len(cuts) >= 3
    serial = X.extract_cuts(cuts, cache=X.ExtractionCache(tmp_path / "s"))
    runner = X._Runner(2)
    try:
        results, pooled = runner.map(X._extract_worker, [(c, X.ExtractorSettings()) for c in cuts])
    finally:
        runner.close()
    assert pooled
    for c, (out, err) in zip(cuts, results):
        assert err is None
        e = X.CutExtraction.from_json(out[0], line_net=c.signal.net, from_cache=False)
        s = serial.extractions[c.key]
        assert e.z_line_ohm == s.z_line_ohm and (e.c_f_per_m == s.c_f_per_m).all()
    classes = {X._admission_class(X._extract_worker, job, X._job_bytes(X._extract_worker, job))
               for job in ((c, X.ExtractorSettings()) for c in cuts)}
    if X._peak_rss_bytes() is not None:
        assert set(runner.weights) == classes and all(w > 0 for w in runner.weights.values())


def test_a_class_not_yet_weighed_runs_alone(monkeypatch):
    """Admission order: lightest class first; the first job of a class not yet weighed waits for an empty
    pool, then the weighed class's jobs run together (a stand-in pool whose jobs end only when waited on)."""
    import concurrent.futures as cf
    live, submitted, running_at_submit = [], [], []

    class Pool:
        def submit(self, fn, *args):
            f = cf.Future()
            running_at_submit.append(len(live))
            submitted.append(args[1].window_mm[1])
            live.append(f)
            return f

    def wait(fs, return_when):
        f = next(x for x in live if x in fs)
        live.remove(f)
        f.set_result((("ok",), 1000))
        return {f}, set(fs) - {f}

    class C:
        def __init__(self, w):
            self.window_mm = (-w, w)
    monkeypatch.setattr(cf, "wait", wait)
    monkeypatch.setattr(X, "_job_bytes", _by_window)
    runner = X._Runner(4)
    runner._pool = Pool()
    jobs = [(C(4.0), None), (C(1.0), None), (C(1.0), None), (C(2.0), None), (C(1.0), None)]
    try:
        out = runner._admitted(X._coarse_job, jobs)
    finally:
        runner._pool = None
    assert [o for o, _ in out] == [("ok",)] * 5
    assert submitted == [1.0, 1.0, 1.0, 2.0, 4.0]
    assert running_at_submit == [0, 0, 1, 0, 0]
    assert set(runner.weights.values()) == {1000}


def test_a_worker_peak_is_read_on_windows_through_psapi(monkeypatch):
    """Step F review I4: where ``resource`` is missing (Windows) the peak is psapi's PeakWorkingSetSize (a
    stand-in DLL loader here: the first Windows CI run is the real check); any failure or a non-positive
    value is None (unknown), and off Windows the reader says None."""
    import sys
    from types import SimpleNamespace as NS

    def loader(peak, ok=True):
        def info(handle, ref, cb):
            ref._obj.PeakWorkingSetSize = peak
            return 1 if ok else 0

        def current():
            return 2 ** 63                          # a pseudo handle beyond 32 bits
        return lambda name: NS(GetCurrentProcess=current) if name == "kernel32" else NS(
            GetProcessMemoryInfo=info)
    assert X._windows_peak_bytes(loader(123456789)) == 123456789
    assert X._windows_peak_bytes(loader(5, ok=False)) is None
    assert X._windows_peak_bytes(loader(0)) is None

    def broken(name):
        raise OSError("no psapi")
    assert X._windows_peak_bytes(broken) is None
    if sys.platform != "win32":
        assert X._windows_peak_bytes() is None
    monkeypatch.setitem(sys.modules, "resource", None)        # import resource -> ImportError
    monkeypatch.setattr(X, "_windows_peak_bytes", lambda: 4242)
    assert X._peak_rss_bytes() == 4242


class _StandInPool:
    """A pool whose jobs end only when waited on (test_a_class_not_yet_weighed_runs_alone's pattern)."""

    def __init__(self, peak):
        self.live, self.submitted, self.running_at_submit, self.peak = [], [], [], peak

    def submit(self, fn, *args):
        import concurrent.futures as cf
        f = cf.Future()
        self.running_at_submit.append(len(self.live))
        self.submitted.append(f)
        self.live.append(f)
        return f

    def wait(self, fs, return_when):
        f = next(x for x in self.live if x in fs)
        self.live.remove(f)
        f.set_result((("ok",), self.peak))
        return {f}, set(fs) - {f}


class _Win:
    def __init__(self, w):
        self.window_mm = (-w, w)


def _by_window(fn, job):
    """A stand-in job's expected memory (bytes): its window's width (class: its octave)."""
    lo, hi = job[0].window_mm
    return hi - lo


def test_unreadable_worker_memory_runs_the_admitted_jobs_one_at_a_time(monkeypatch):
    """I4's fallback (the ruling): a worker whose peak can't be read never weighs its class, so the
    admitted jobs run one at a time (never more than measured memory allows), as the docstring says."""
    import concurrent.futures as cf
    pool = _StandInPool(None)
    monkeypatch.setattr(cf, "wait", pool.wait)
    monkeypatch.setattr(X, "_job_bytes", _by_window)
    runner = X._Runner(4)
    runner._pool = pool
    try:
        out = runner._admitted(X._coarse_job, [(_Win(1.0), None)] * 6)
    finally:
        runner._pool = None
    assert [o for o, _ in out] == [("ok",)] * 6
    assert pool.running_at_submit == [0] * 6 and runner.weights == {}


def test_jobs_of_one_class_heavier_than_its_weight_do_not_run_together(monkeypatch):
    """A class's weight is measured on its lightest jobs: a later, heavier job counts for its own expected
    memory (0.6.1: two cuts of one class together passed the memory they were admitted under)."""
    import concurrent.futures as cf

    pool = _StandInPool(3 * GIB)
    monkeypatch.setattr(cf, "wait", pool.wait)
    monkeypatch.setattr(X, "_job_bytes", lambda fn, job: job[1])
    monkeypatch.setattr(X, "memory_budget", lambda: _budget(8 * GIB))
    runner = X._Runner(4)
    runner._pool = pool
    sizes = [5.2, 3.0, 3.1, 5.1, 3.2]                   # one octave (GiB): one class
    try:
        runner._admitted(X._coarse_job, [(_Win(1.0), x * GIB) for x in sizes])
    finally:
        runner._pool = None
    assert len(runner.weights) == 1
    # 3.0 alone (not weighed), 3.1 and 3.2 together, then 5.1 (3.2 + 5.1 > 8) and 5.2 each alone
    assert pool.running_at_submit == [0, 0, 1, 0, 0]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS's allocator setting")
def test_a_pool_worker_starts_without_macos_large_block_cache(monkeypatch):
    """The pool's workers start with MallocLargeCache=0 (half the peak of a large cut, the same bits); this
    process's own environment is as before, and a value the user set is kept."""
    monkeypatch.delenv("MallocLargeCache", raising=False)
    for given, seen in ((None, "0"), ("1", "1")):
        if given is not None:
            monkeypatch.setenv("MallocLargeCache", given)
        pool = X._new_pool(1)
        try:
            assert pool.submit(os.getenv, "MallocLargeCache").result() == seen
        finally:
            pool.shutdown()
        assert os.environ.get("MallocLargeCache") == given


GIB = 2 ** 30


def _budget(solves):
    """A memory budget with ``solves`` bytes for the solves."""
    from coppernicus.engine.si.memory_budget import MAIN_PROCESS_BYTES, MemoryBudget
    return MemoryBudget(solves + MAIN_PROCESS_BYTES, 64 * GIB, solves + MAIN_PROCESS_BYTES, "available")


_BASE = 200 * 2 ** 20                       # a stand-in worker's own memory (bytes)


def _sized_job(win, size_bytes):
    """A stand-in admitted job: it 'uses' ``size_bytes`` in the worker it runs in (_WorkerPool)."""
    _WorkerPool.current.mark = max(_WorkerPool.current.mark, _BASE + size_bytes)
    return size_bytes


class _WorkerPool:
    """A stand-in pool of ``workers`` workers, each with its own high-water mark (bytes) that never falls; a
    job takes the lowest free worker at submit and ends only when waited on, its worker's peak then read
    through X._peak_rss_bytes (the injected reader). ``running`` records how many jobs were live at each
    submit, ``over`` every submit whose live jobs' summed weights passed the budget."""
    current = None

    def __init__(self, workers, runner, budget):
        self.marks = [0] * workers
        self.live, self.running, self.over, self.runner, self.budget = [], [], [], runner, budget

    def submit(self, fn, *args):
        import concurrent.futures as cf
        busy = {w for _, w, _ in self.live}
        worker = min(set(range(len(self.marks))) - busy)
        f = cf.Future()
        self.live.append((f, worker, (fn, args)))
        self.running.append(len(self.live) - 1)
        weights = [self.runner.weights.get(X._admission_class(a[0], a[1:], _by_window(a[0], a[1:])))
                   for _, _, (_, a) in self.live]
        if len(self.live) > 1 and (None in weights or sum(weights) > self.budget):
            self.over.append(weights)
        return f

    def wait(self, fs, return_when):
        f, worker, (fn, args) = next(x for x in self.live if x[0] in fs)
        self.live.remove((f, worker, (fn, args)))
        _WorkerPool.current = self
        self._worker = worker
        f.set_result(fn(*args))
        return {f}, set(fs) - {f}

    @property
    def mark(self):
        return self.marks[self._worker]

    @mark.setter
    def mark(self, v):
        self.marks[self._worker] = v

    def shutdown(self):
        self.shut = True


def test_a_heavy_job_no_longer_makes_every_later_class_run_alone(monkeypatch):
    """Owner ruling 2026-12-07 (1): a worker's high-water mark never falls, so after a 6 GiB job a light job
    in the same worker reported 6 GiB and its class ran alone for the rest of the extraction. An admitted
    batch now starts on fresh workers when a worker of the pool reported more than its lightest class weighs:
    the light class weighs its own peak and runs two at a time, the heavy one alone, and no admission ever
    sums more than the measured weights allow (an injected peak reader; a stand-in pool of workers with their
    own marks)."""
    import concurrent.futures as cf


    def run(stale_rule=True):
        pools = []
        runner = X._Runner(2)
        budget = 10 * GIB

        def new_pool(workers):
            pools.append(_WorkerPool(workers, runner, budget))
            return pools[-1]
        monkeypatch.setattr(X, "_new_pool", new_pool)
        monkeypatch.setattr(cf, "wait", lambda fs, return_when: pools[-1].wait(fs, return_when))
        monkeypatch.setattr(X, "_ADMITTED", X._ADMITTED + (_sized_job,))
        monkeypatch.setattr(X, "_job_bytes", _by_window)
        monkeypatch.setattr(X, "_peak_rss_bytes", lambda: _WorkerPool.current.mark)
        monkeypatch.setattr(X, "memory_budget", lambda: _budget(budget))
        if not stale_rule:                                  # the rule before the ruling: never fresh workers
            monkeypatch.setattr(runner, "_stale", lambda lightest: False)
        heavy = runner.map(_sized_job, [(_Win(4.0), 6 * GIB)] * 2)[0]
        before = len(pools[-1].running)
        light = runner.map(_sized_job, [(_Win(1.0), 1 * GIB)] * 6)[0]
        assert [r for r, _ in heavy] == [6 * GIB] * 2 and [r for r, _ in light] == [1 * GIB] * 6
        assert all(not p.over for p in pools)              # never more than the measured weights allow
        return runner, pools, pools[-1].running[0 if len(pools) > 1 else before:]

    runner, pools, light_running = run()
    assert runner.restarts == 1 and len(pools) == 2 and pools[0].shut
    assert runner.weights[("_sized_job", 1)] == _BASE + 1 * GIB         # its own peak, not the heavy one's
    assert runner.weights[("_sized_job", 3)] == _BASE + 6 * GIB
    assert light_running == [0, 0, 1, 1, 1, 1]       # the first alone (not weighed yet), then two at a time
    old, _, old_running = run(stale_rule=False)
    assert old.weights[("_sized_job", 1)] == _BASE + 6 * GIB and old_running == [0] * 6     # the bug it fixes


def test_fresh_workers_only_when_a_worker_reported_more_than_the_lightest_class_weighs(monkeypatch):
    """The restart rule (X._Runner._stale): never before any peak is known (a new pool, or peaks that can't be
    read: nothing changes there), always when the lightest class is not weighed yet, and otherwise only when a
    worker's reported peak is above that class's weight."""
    runner = X._Runner(2)
    light, heavy = ("_coarse_job", 1), ("_coarse_job", 3)
    assert not runner._stale(light)
    runner._saw(None)
    assert not runner._stale(light)
    runner._saw(3 * GIB)
    assert runner._stale(light)
    runner.weights.update({light: 1 * GIB, heavy: 3 * GIB})
    assert runner._stale(light) and not runner._stale(heavy)
    runner._saw(1 * GIB)
    assert runner._pool_peak == 3 * GIB


def test_a_cancel_inside_the_admission_stops_it_and_cancels_the_running_jobs(monkeypatch):
    """Review M8: cancellation inside the memory admission (_Runner._admitted): asked before each job is
    admitted; True raises Cancelled, nothing more is submitted and the running jobs are cancelled."""
    import concurrent.futures as cf

    from coppernicus.engine.solve import Cancelled
    pool = _StandInPool(1000)
    monkeypatch.setattr(cf, "wait", pool.wait)
    monkeypatch.setattr(X, "_job_bytes", _by_window)
    runner = X._Runner(4, cancelled=lambda: len(pool.submitted) >= 1)
    runner._pool = pool
    try:
        with pytest.raises(Cancelled):
            runner._admitted(X._coarse_job, [(_Win(1.0), None)] * 5)
    finally:
        runner._pool = None
    assert len(pool.submitted) == 1 and pool.submitted[0].cancelled()


def test_a_cancel_stops_the_relevance_distance_before_any_solve(tmp_path):
    """Review M8: cancellation inside _relevance (asked per section, and by its own pool's runner)."""
    from coppernicus.engine.si.sections import PathCutter
    from coppernicus.engine.solve import Cancelled
    board = syn.microstrip_board()
    g = net_graph(board, "SIG")
    cutter = PathCutter(board, g, g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id), REFS,
                        syn.si_materials())
    base = cutter.sections(None)
    counts = {}
    cache = X.ExtractionCache(tmp_path / "c")
    with pytest.raises(Cancelled):
        X._relevance(cutter, base.sections, X.ExtractorSettings(), cache, X._Runner(1, lambda: True), counts)
    assert "d_rel_solves" not in counts and cache.stats["writes"] == 0


# ---- material ranges at the 2h level -------------------------------------------------------------------


def test_material_ranges_at_2h_match_the_full_level(tmp_path, monkeypatch):
    """The ranges' ends at the 2h level (variants.RANGE_LEVEL_ASSUMPTION) against the full extraction's,
    within 0.005 % of the nominal Z0 and delay, α_d within 0.005 % of the nominal's: the masked strip of
    test_si_variants.py (its dielectric and masks at their cited defaults) and the synthetic stripline (its
    loss tangent's)."""
    from coppernicus.engine.board import Board
    from coppernicus.engine.si import variants as V
    from coppernicus.engine.si.stackup import board_si_stackup
    from coppernicus.engine.synthetic import write_strip_kicad_pcb
    strip = Board.open(write_strip_kicad_pcb(tmp_path / "s.kicad_pcb", ground_net="GND", dielectric_mm=0.2,
                                             loss_tangent=0.02, mask_mm=0.02))
    kinds = set()
    for board, net, a, z, refs in ((strip, syn.Strip.NET, ("J1", "1"), ("U1", "1"), {"B.Cu": ("GND",)}),
                                   (syn.stripline_board(), "SIG", ("U1", "1"), ("U2", "1"), REFS)):
        st = board_si_stackup(board)
        cache = X.ExtractionCache(tmp_path / net)
        g = net_graph(board, net)
        ext = X.extract_channel(board, g, g.path(g.pad_nodes(*a)[0].id, g.pad_nodes(*z)[0].id), refs, st,
                                cache=cache)
        monkeypatch.setattr(X, "_SECTMERGE", False)
        full = {r.key: r for r in V.material_ranges(ext, st, temp_c=20.0, t_r_s=1e-9, cache=cache)}
        monkeypatch.setattr(X, "_SECTMERGE", True)
        two = {r.key: r for r in V.material_ranges(ext, st, temp_c=20.0, t_r_s=1e-9, cache=cache)}
        assert full.keys() == two.keys()
        kinds |= {r.affects for r in full.values() if r.sections}
        for k in full:
            assert len(full[k].sections) == len(two[k].sections)
            assert two[k].counts.keys() == full[k].counts.keys()
            for x, y in zip(full[k].sections, two[k].sections):
                for f, base in (("z_low_end_ohm", "z_ohm"), ("z_high_end_ohm", "z_ohm"),
                                ("delay_low_end_s", "delay_s"), ("delay_high_end_s", "delay_s")):
                    assert 100 * abs(getattr(x, f) - getattr(y, f)) / getattr(x, base) <= 0.005, (k, f)
                if x.alpha_d_np_per_m is not None:
                    for f in ("alpha_d_low_end_np_per_m", "alpha_d_high_end_np_per_m"):
                        assert 100 * abs(getattr(x, f) - getattr(y, f)) / x.alpha_d_np_per_m <= 0.005, (k, f)
    assert {V.Z0_DELAY, V.LOSS} <= kinds


# ---- (b) the line-scoped estimate ------------------------------------------------------------------------


def _xsa():
    import test_si_xsection_accuracy as xa
    return xa


def _line_ref(z_even: float, z_odd: float, eps_even: float, eps_odd: float):
    """The line's own Z and delay of a symmetric pair from its modes: C[0, 0] = (C_e + C_o) / 2 and
    L[0, 0] = (L_e + L_o) / 2, with C_m = √εm / (c·Z_m) and L_m = Z_m·√εm / c."""
    c = 1.0 / math.sqrt(mu_0 * epsilon_0)
    ce, co = math.sqrt(eps_even) / (c * z_even), math.sqrt(eps_odd) / (c * z_odd)
    le, lo = z_even * math.sqrt(eps_even) / c, z_odd * math.sqrt(eps_odd) / c
    c00, l00 = 0.5 * (ce + co), 0.5 * (le + lo)
    return math.sqrt(l00 / c00), math.sqrt(l00 * c00)


def test_one_conductor_the_line_scoped_result_is_the_matrices_bit_for_bit():
    """Task 0.3's single-line references (Cohn stripline, Hammerstad-Jensen microstrip): no result moves."""
    xa = _xsa()
    for sec in [xa._cohn_single(w) for w in xa.COHN_SINGLE] + [xa._open_microstrip((("S", -0.15, 0.15),))]:
        ex = xa._extract(sec)
        assert ex.line is not None
        assert ex.line.z_ohm == ex.z0_ohm and ex.line.eps_eff == ex.eps_eff
        assert ex.line.error_estimate_pct == ex.error_estimate_pct
        assert ex.line.estimate_reliable == ex.estimate_reliable


@pytest.mark.parametrize("kind,s,gate", [("cohn", 0.1, 0.0015), ("cohn", 0.2, 0.0015), ("cohn", 0.4, 0.0015),
                                         ("kj", 0.15, 0.006), ("kj", 0.3, 0.006), ("kj", 0.6, 0.006)])
def test_the_line_of_a_coupled_pair_against_its_modes_reference(kind, s, gate):
    """Task 0.3's coupled references (Cohn coupled stripline, Kirschning-Jansen coupled microstrip): the
    line's own Z and delay (its neighbour present) from the reference modes, within the modes' own gates;
    on the Cohn pairs (exact) the line-scoped estimate is at least half the true error, as Task 0.3's
    estimate gate asks of the matrices."""
    xa = _xsa()
    if kind == "cohn":
        ex = xa._extract(xa._cohn_pair(s))
        ref = xa.cf.cohn_coupled_stripline(0.2, s, xa.STRIPLINE_B_MM, xa.STRIPLINE_ER)
    else:
        w = 0.3
        ex = xa._extract(xa._open_microstrip((("P", -s / 2 - w, -s / 2), ("N", s / 2, s / 2 + w))))
        ref = xa.cf.kirschning_jansen_coupled_microstrip(w, s, xa.MICROSTRIP_H_MM, xa.MICROSTRIP_ER)
    z_ref, d_ref = _line_ref(ref.z_even_ohm, ref.z_odd_ohm, ref.eps_eff_even, ref.eps_eff_odd)
    e_z, e_d = abs(ex.line.z_ohm / z_ref - 1.0), abs(ex.line.delay_s_per_m / d_ref - 1.0)
    print(f"{kind} s {s}: line Z {ex.line.z_ohm:.4f} vs {z_ref:.4f} ({100 * e_z:.4f} %), delay "
          f"{100 * e_d:.4f} %, line estimate {ex.line.error_estimate_pct:.4f} % (matrix "
          f"{ex.error_estimate_pct:.4f} %), orders {ex.line.c_extrapolation.order:.3f}/"
          f"{ex.line.c0_extrapolation.order:.3f}")
    assert e_z <= gate and e_d <= gate
    if kind == "cohn":
        assert ex.line.error_estimate_pct >= 0.5 * 100 * max(e_z, e_d)


def test_homogeneous_pair_the_line_eps_eff_is_the_dielectric_s():
    """Task 0.3's homogeneous identity, line-scoped: in one dielectric C = εr·C0 on every mesh, so C[0, 0]
    and C0[0, 0] converge with one order and the line's εeff is εr after the extrapolation."""
    xa = _xsa()
    ex = xa._extract(xa._cohn_pair(0.2))
    assert abs(ex.line.eps_eff / xa.STRIPLINE_ER - 1.0) <= 1e-9


def test_the_cut_extraction_takes_the_line_scoped_values_and_keeps_the_matrix_estimate(tmp_path, monkeypatch):
    """extract._LINE_SCOPED: a cut with a neighbour gets the line's own Z, delay and estimate; the matrices'
    estimate stays as information; one conductor: the same numbers with the flag off (bit for bit)."""
    for make, window, many in ((syn.microstrip_board, None, False), (syn.neighbour_board, 0.7, True)):
        cut = next(s.cut for s in _channel(make(), X.ExtractionCache(tmp_path / make.__name__),
                                           window_mm=window).segments
                   if s.cut is not None and (len(s.extraction.names) > 1) == many)
        on, _ = X._cut_result(cut, X.ExtractorSettings(), X.cache_key(cut))
        monkeypatch.setattr(X, "_LINE_SCOPED", False)
        off, _ = X._cut_result(cut, X.ExtractorSettings(), X.cache_key(cut))
        monkeypatch.setattr(X, "_LINE_SCOPED", True)
        if not many:
            assert (on.z_line_ohm, on.delay_s_per_m, on.estimate_pct) == (off.z_line_ohm, off.delay_s_per_m,
                                                                          off.estimate_pct)
            continue
        assert on.matrix_estimate_pct == off.estimate_pct and off.matrix_estimate_pct is None
        assert abs(on.z_line_ohm / off.z_line_ohm - 1.0) * 100 <= on.estimate_pct + off.estimate_pct
        back = X.CutExtraction.from_json(on.to_json())
        assert back.matrix_estimate_pct == on.matrix_estimate_pct


def test_a_line_scoped_cut_states_its_own_estimate_and_the_matrices_as_information(tmp_path):
    """Step F review I1: the review's cut (the synthetic microstrip with a neighbour 0.9 mm from the
    window's edge: the line's estimate reliable and within the target, the matrices' not reliable) warns
    with the line's own texts only; the matrices' estimate is one information line, never "not within the
    target"; the line-scoped rule is an assumption. M10: the document's C and L are the line's own (C =
    delay / Z, L = delay · Z, so √(L/C) is its Z to rounding), the matrices' as information."""
    from coppernicus.service.si import _segment
    ch = _channel(syn.microstrip_board(), X.ExtractionCache(tmp_path / "c"))
    cut = ch.segments[0].cut
    s = cut.signal
    hi = cut.window_mm[1]
    nb = CutCopper("neighbour", "N", s.layer, hi - 1.1, hi - 0.9, s.z0_mm, s.z1_mm)
    c = Cut(s, cut.copper + (nb,), cut.dielectrics, cut.window_mm, cut.masks)
    e, _ = X._cut_result(c, X.ExtractorSettings(), X.cache_key(c))
    assert e.estimate_reliable and e.within_target
    assert e.matrix_estimate_pct is not None and not (e.matrix_estimate_reliable
                                                      and e.matrix_estimate_pct <= e.target_error_pct)
    assert not any("not within the target" in w for w in e.warnings), e.warnings
    assert not any(w.startswith(("weak reference", "estimated error", "no reliable", "C: ", "C0: "))
                   for w in e.warnings), e.warnings
    info = [w for w in e.warnings if w.startswith("matrix estimate (information, not judged")]
    assert len(info) == 1 and f"{e.matrix_estimate_pct:.3g} %" in info[0]
    assert X.LINE_SCOPED_TEXT in e.assumptions
    seg = next(x for x in _channel(syn.neighbour_board(), X.ExtractionCache(tmp_path / "n"),
                                   window_mm=0.7).segments if len(x.extraction.names) > 1)
    doc = _segment(seg, X.ExtractorSettings())
    assert doc.c_f_per_m == doc.delay_s_per_m / doc.z_ohm and doc.l_h_per_m == doc.delay_s_per_m * doc.z_ohm
    # √(L/C) = Z to a few rounding steps (1e-12 relative: the floats of d/z and d·z)
    assert math.sqrt(doc.l_h_per_m / doc.c_f_per_m) == pytest.approx(doc.z_ohm, rel=1e-12, abs=0.0)
    assert doc.matrix_c_f_per_m == float(seg.extraction.c_f_per_m[0][0])
    assert doc.matrix_estimate_pct == seg.extraction.matrix_estimate_pct is not None


# ---- the merge tolerance option -------------------------------------------------------------------------


def test_the_merge_tolerance_option_round_trips_and_is_omitted_at_its_default(tmp_path):
    """si.options.merge_tolerance_pct: default the extractor's MERGE_TOL_PCT (not written then); any number
    from 0 read back, written when set; below 0, not a number or true/false refused; the service passes it to
    the extractor."""
    from coppernicus.project import Project, SiOptions, SiProject
    from coppernicus.service import si as S
    assert SiOptions().merge_tolerance_pct == X.MERGE_TOL_PCT
    assert "si" not in Project(si=SiProject(options=SiOptions(merge_tolerance_pct=X.MERGE_TOL_PCT))).to_dict()
    for tol in (0, 0.05, 0.25, 1):
        proj = Project(board="b.kicad_pcb", si=SiProject(options=SiOptions(merge_tolerance_pct=float(tol))))
        path = tmp_path / f"p{tol}.coppernicus.yml"
        proj.save(path)
        back = Project.load(path)
        assert back.si.options.merge_tolerance_pct == tol
        assert back.to_dict()["si"]["options"] == {"merge_tolerance_pct": tol}
        assert S.project_settings(back).merge_tolerance_pct == tol
    for bad in (-0.1, "wide", True):
        path = tmp_path / "bad.coppernicus.yml"
        path.write_text(f"board: b.kicad_pcb\nsi:\n  options:\n    merge_tolerance_pct: {bad!r}\n")
        with pytest.raises(ValueError, match="merge_tolerance_pct"):
            Project.load(path)


# ---- the quick level -------------------------------------------------------------------------------------


def test_the_quick_level_is_a_4h_and_a_2h_solve_flagged_and_cached_apart(tmp_path):
    """ExtractorSettings.quick: every cut a 4h and a 2h solve (no extrapolation, no skin factor), its Z and
    delay the 2h ones, its estimate the 4h → 2h change × QUICK_FACTOR, flagged quick; never served from or
    into the full-accuracy entries; the full extraction's Z and delay within that estimate (the microstrip,
    the neighbour board)."""
    for make, window in ((syn.microstrip_board, None), (syn.neighbour_board, 0.7)):
        cache = X.ExtractionCache(tmp_path / make.__name__)
        full = _channel(make(), cache, window_mm=window)
        quick = _channel(make(), cache, window_mm=window, settings=X.ExtractorSettings(quick=True))
        assert quick.counts["cut_hits"] == 0 and quick.counts["solves"] == quick.counts["distinct_cuts"]
        again = _channel(make(), cache, window_mm=window)
        assert again.counts["solves"] == 0
        for e in quick.cuts.values():
            assert e.quick and len(e.mesh_nodes) == 2 and e.mesh_nodes[0] < e.mesh_nodes[1] and e.skin is None
            assert e.estimate_pct == e.discretisation_error_pct > 0.0
            assert e.within_target == (e.estimate_reliable and e.estimate_pct <= e.target_error_pct)
        for k, e in quick.cuts.items():
            f = full.cuts.get(k)
            if f is not None and f.z_line_ohm and e.z_line_ohm:
                assert 100 * abs(e.z_line_ohm / f.z_line_ohm - 1.0) <= e.estimate_pct
                assert 100 * abs(e.delay_s_per_m / f.delay_s_per_m - 1.0) <= e.estimate_pct
        assert all(not e.quick for e in full.cuts.values())


def test_quick_in_the_service_flags_every_section_and_warns_once_per_channel(tmp_path, monkeypatch):
    """si_extract(quick=True): the document says quick, every section entry is flagged, one quick warning
    per channel; without quick no "quick" key (the document as before)."""
    from pathlib import Path

    from coppernicus.engine.si.extract import QUICK_TEXT
    from coppernicus.service import si as S
    monkeypatch.setenv(X.CACHE_ENV, str(tmp_path / "cache"))
    project = Path(__file__).resolve().parents[1] / "examples" / "si" / "si-line.coppernicus.yml"
    doc = S.si_extract(project, out_dir=tmp_path / "q", quick=True, material_ranges=False)
    plain = S.si_extract(project, out_dir=tmp_path / "p", material_ranges=False)
    assert doc["quick"] is True and "quick" not in plain
    segs = [s for c in doc["channels"] for leg in c["legs"] for s in leg["segments"]]
    assert segs and all(s["quick"] is True for s in segs)
    assert not any("quick" in s for c in plain["channels"] for leg in c["legs"] for s in leg["segments"])
    for c in doc["channels"]:
        assert sum(1 for w in c["warnings"] if QUICK_TEXT in w) == 1


def test_the_quick_target_defaults_to_5_round_trips_and_is_refused_above_10(tmp_path):
    """si.options.quick_error_pct (owner ruling 2026-12-05): default the extractor's QUICK_TARGET_PCT, 5 (not
    written then); a set value read back, written and passed to the extractor; 0 or below, above 10 (the
    usual fabrication tolerance), not a number or true/false refused; the extractor refuses the same."""
    from coppernicus.project import QUICK_ERROR_MAX_PCT, Project, SiOptions, SiProject
    from coppernicus.service import si as S
    assert SiOptions().quick_error_pct == X.QUICK_TARGET_PCT == 5.0
    assert QUICK_ERROR_MAX_PCT == X.QUICK_TARGET_MAX_PCT == 10.0
    assert X.ExtractorSettings().quick_error_pct == 5.0
    assert "si" not in Project(si=SiProject(options=SiOptions(quick_error_pct=5.0))).to_dict()
    for t in (0.5, 2, 10):
        proj = Project(board="b.kicad_pcb", si=SiProject(options=SiOptions(quick_error_pct=float(t))))
        path = tmp_path / f"p{t}.coppernicus.yml"
        proj.save(path)
        back = Project.load(path)
        assert back.si.options.quick_error_pct == t
        assert back.to_dict()["si"]["options"] == {"quick_error_pct": t}
        assert S.project_settings(back, quick=True).quick_error_pct == t
        assert S.project_settings(back).control.target_error_pct == 0.5      # the full level's stays its own
    for bad, why in ((0, "above 0"), (-1, "above 0"), (10.5, "fabrication tolerance"), ("wide", "number"),
                     (True, "number")):
        path = tmp_path / "bad.coppernicus.yml"
        path.write_text(f"board: b.kicad_pcb\nsi:\n  options:\n    quick_error_pct: {bad!r}\n")
        with pytest.raises(ValueError, match="quick_error_pct") as e:
            Project.load(path)
        assert why in str(e.value)
    for bad in (0.0, 10.5, float("nan"), True):
        with pytest.raises(ValueError, match="quick_error_pct"):
            X.ExtractorSettings(quick_error_pct=bad)


def test_the_quick_target_is_a_judgement_only(tmp_path):
    """The quick target judges, never extracts: not in the cache key; a second run at another target reads
    every cut from the cache with the same numbers and judges them again; a section whose estimate lies
    between the full level's 0.5 % and the quick level's 5 % is within the target in quick mode and above it
    against the full level's target."""
    board = syn.microstrip_board()
    cache = X.ExtractionCache(tmp_path / "c")
    at5 = _channel(board, cache, settings=X.ExtractorSettings(quick=True))
    ests = [s.error_estimate_pct for s in at5.segments if s.error_estimate_pct is not None]
    assert ests and all(0.5 < e <= 5.0 for e in ests)          # the synthetic microstrip's: about 1.8 %
    assert all(s.within_target for s in at5.segments) and at5.within_target
    at_full = _channel(board, cache, settings=X.ExtractorSettings(quick=True, quick_error_pct=0.5))
    assert at_full.counts["solves"] == 0 and at_full.counts["cut_hits"] == at5.counts["distinct_cuts"]
    assert not any(s.within_target for s in at_full.segments)
    for a, b in zip(at5.segments, at_full.segments):
        ea, eb = a.extraction, b.extraction
        assert (ea.z_line_ohm, ea.delay_s_per_m, a.error_estimate_pct) == (eb.z_line_ohm, eb.delay_s_per_m,
                                                                           b.error_estimate_pct)
        assert b.extraction.target_error_pct == 0.5 and a.extraction.target_error_pct == 5.0
    cut = next(iter(at5.segments)).cut
    assert X.cache_key(cut, X.ExtractorSettings(quick=True)) == \
        X.cache_key(cut, X.ExtractorSettings(quick=True, quick_error_pct=0.5))
    e = X.extract_cut(cut, X.ExtractorSettings(quick=True, quick_error_pct=1.0), cache=cache)
    assert e.from_cache and e.target_error_pct == 1.0 and e.within_target == (e.estimate_pct <= 1.0)


def _quick_project(tmp_path, example: str, target=None):
    """A copy of examples/si/<example> (with its board) whose si.options.quick_error_pct is ``target``."""
    import shutil
    from pathlib import Path

    from coppernicus.project import Project
    src = Path(__file__).resolve().parents[1] / "examples" / "si"
    folder = tmp_path / f"{example}-{target}"
    folder.mkdir(exist_ok=True)
    shutil.copy(src / "si.kicad_pcb", folder / "si.kicad_pcb")
    proj = Project.load(src / f"{example}.coppernicus.yml")
    if target is not None:
        proj.si.options.quick_error_pct = float(target)
    path = folder / f"{example}.coppernicus.yml"
    proj.save(path)
    return path


def test_the_quick_target_shows_in_the_document_and_never_changes_a_verdict(tmp_path, monkeypatch):
    """si_extract(quick=True): the document, its text and the solve's page give the mode and the target in
    use (default or set); a section above the quick target is reported, never a fail: the verdicts, the
    failed and not-judged items and the exit code are the same at either target, and the second run reads
    every cut from the cache."""
    from coppernicus import cli
    from coppernicus.engine.si.extract import QUICK_TEXT
    from coppernicus.report import write_si_report
    from coppernicus.service import si as S
    from coppernicus.signal_integrity import si_text, solve_text
    monkeypatch.setenv(X.CACHE_ENV, str(tmp_path / "cache"))
    docs = {}
    for target in (None, 1.0):
        docs[target] = S.si_extract(_quick_project(tmp_path, "si-tight", target),
                                    out_dir=tmp_path / f"o{target}", quick=True, material_ranges=False)
    d5, d1 = docs[None], docs[1.0]
    assert d5["extraction_mode"] == {"mode": "quick", "target_pct": 5.0, "target_default": True,
                                     "target_key": "si.options.quick_error_pct",
                                     "text": "quick: target 5 % (default), per-section estimate, pessimistic"}
    assert d1["extraction_mode"]["text"] == "quick: target 1 % (set), per-section estimate, pessimistic"
    assert "Extraction: quick: target 5 % (default)" in "\n".join(si_text(d5))
    assert d1["stats"]["solves"] == 0
    segs = {t: [s for c in d["channels"] for leg in c["legs"] for s in leg["segments"]]
            for t, d in docs.items()}
    assert all(1.0 < s["estimate_pct"] <= 5.0 for s in segs[None])
    assert all(s["within_target"] for s in segs[None]) and not any(s["within_target"] for s in segs[1.0])
    assert all("above the 1 % target (reported, not a fail)" in s["accuracy_reason"] for s in segs[1.0])
    for key in ("verdict", "failed", "not_judged"):
        assert d5[key] == d1[key]
    assert [s["verdict"] for s in segs[None]] == [s["verdict"] for s in segs[1.0]]
    assert cli._exit_for_si(d5) == cli._exit_for_si(d1)
    warn = next(w for c in d1["channels"] for w in c["warnings"] if QUICK_TEXT in w)
    assert "quick target 1 % (set; default 5 %" in warn and "the full level" in warn
    assert "never a fail" in warn
    plain = S.si_extract(_quick_project(tmp_path, "si-tight"), out_dir=tmp_path / "full",
                         material_ranges=False)
    assert plain["extraction_mode"]["text"] == "full: target 0.5 % (default)"
    solved = S.solve_si(_quick_project(tmp_path, "si-line", 2.0), out_dir=tmp_path / "solve", quick=True)
    assert solved["extraction_mode"]["text"].startswith("quick: target 2 % (set)")
    assert "Extraction: quick: target 2 % (set)" in "\n".join(solve_text(solved))
    page = write_si_report(solved, tmp_path / "page.html").read_text(encoding="utf-8")
    assert "Extraction: quick: target 2 % (set), per-section estimate, pessimistic" in page


def test_the_quick_estimate_covers_the_layer_change_cut_the_old_constant_did_not():
    """The reason the quick level's constant bound (2.25 %) could not stay: on the synthetic layer change one
    cut's 2h value lies more than 2.25 % from the full extraction's; the per-cut estimate covers it, as every
    cut of the board."""
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        cache = X.ExtractionCache(Path(tmp))
        full = _channel(syn.layer_change_board(), cache, workers=2)
        quick = _channel(syn.layer_change_board(), cache, settings=X.ExtractorSettings(quick=True), workers=2)
    errs = []
    for k, q in quick.cuts.items():
        f = full.cuts.get(k)
        if f is None or not f.z_line_ohm or not q.z_line_ohm:
            continue
        err = 100 * max(abs(q.z_line_ohm / f.z_line_ohm - 1.0), abs(q.delay_s_per_m / f.delay_s_per_m - 1.0))
        assert err <= q.estimate_pct
        errs.append(err)
    assert errs and max(errs) > 2.25


def test_the_quick_flag_on_the_command_line():
    from coppernicus import cli
    ap = cli.build_parser()
    for cmd in ("extract", "solve", "sweep"):
        assert ap.parse_args(["si", cmd, "p.coppernicus.yml", "--quick"]).quick is True
        assert ap.parse_args(["si", cmd, "p.coppernicus.yml"]).quick is False


# ---- the faster quick level (owner ruling 2026-12-07, 2) ---------------------------------------------------


def test_the_quick_level_merges_on_4h_with_its_own_tolerance_and_noise():
    """Ruling 2b: the quick level's merge compares the 4h mesh, with QUICK_MERGE_TOL_PCT (1/5 of the 5 %
    quick target, a constant: not the full level's option nor quick_error_pct) and the 4h noise allowance
    measured as COARSE_NOISE_PCT was; the full level is unchanged (2h, its option, COARSE_NOISE_PCT)."""
    assert X.QUICK_MERGE_TOL_PCT == 1.0 and X.COARSE_4H_NOISE_PCT == 0.15
    full = X.merge_rules(X.ExtractorSettings(merge_tolerance_pct=0.3))
    assert full == ("2h", 0.3, X.COARSE_NOISE_PCT, X.D_REL_THRESHOLD_PCT)
    for quick in (X.ExtractorSettings(quick=True), X.ExtractorSettings(quick=True, quick_error_pct=1.0,
                                                                        merge_tolerance_pct=0.3)):
        rules = X.merge_rules(quick)
        assert rules == ("4h", X.QUICK_MERGE_TOL_PCT, X.COARSE_4H_NOISE_PCT, X.D_REL_THRESHOLD_PCT)
        assert rules.band_pct == pytest.approx(1.0 - 0.02 - 0.15, abs=1e-12)
    assert X.COARSE_LEVELS == {"2h": X.COARSE_REFINEMENT, "4h": X.PROBE_REFINEMENT, "8h": 0.125}


def test_a_quick_merge_reads_4h_entries_kept_apart_and_bounds_each_merged_section(tmp_path, monkeypatch):
    """Ruling 2b on the neighbour board: the quick channel's merge solves its candidates on the 4h mesh (kind
    "4h", never the 2h entries), merges pieces the full level's band keeps apart, and each merged section's
    estimate carries its 4h spread + COARSE_4H_NOISE_PCT + D_REL_THRESHOLD_PCT (at most the quick tolerance);
    the full extraction's Z and delay along the merged span lie within that estimate."""
    asked = []
    real = X.coarse_lines

    def spy(cuts, settings, cache, runner, counts, notes=None, stage="2h solves", level="2h"):
        asked.append(level)
        return real(cuts, settings, cache, runner, counts, notes, stage, level)
    monkeypatch.setattr(X, "coarse_lines", spy)
    quick = _channel(syn.neighbour_board(), X.ExtractionCache(tmp_path / "q"),
                     settings=X.ExtractorSettings(quick=True))
    assert asked and set(asked) == {"4h"}
    asked.clear()
    full = _channel(syn.neighbour_board(), X.ExtractionCache(tmp_path / "f"))
    assert set(asked) == {"2h"} and full.counts["merge_groups"] == 0
    cut = next(s.cut for s in quick.segments if s.cut is not None)
    assert X.cache_key(cut, X.ExtractorSettings(quick=True), kind="4h") != X.cache_key(
        cut, X.ExtractorSettings(quick=True), kind="2h")
    merged = [s for s in quick.segments if s.merge_bound_pct is not None]
    assert quick.counts["merge_groups"] >= 1 and merged and len(quick.segments) < len(full.segments)
    for s in merged:
        assert X.COARSE_4H_NOISE_PCT + X.D_REL_THRESHOLD_PCT <= s.merge_bound_pct <= X.QUICK_MERGE_TOL_PCT
        assert s.estimate_pct == pytest.approx(s.extraction.estimate_pct + (s.variation_pct or 0.0)
                                               + s.merge_bound_pct, abs=1e-12)
        for f in full.segments:
            if min(f.end_mm, s.end_mm) - max(f.start_mm, s.start_mm) > 1e-6:
                assert 100 * abs(s.extraction.z_line_ohm / f.extraction.z_line_ohm - 1) <= s.estimate_pct
                d = s.extraction.delay_s_per_m / f.extraction.delay_s_per_m
                assert 100 * abs(d - 1) <= s.estimate_pct


def test_the_quick_level_probes_nothing_where_d_rel_is_known(tmp_path):
    """Ruling 2a on a board whose full extraction probes (copper beyond the window, a window grown to 4x):
    where the section's relevance distance is known the quick level solves no coupling probe, the windows grow
    for their geometric reasons as in the full level, the sections are counted (sections_not_probed) and have
    no next neighbour; a situation without a d_rel keeps its probes."""
    from coppernicus.engine.si.sections import PathCutter
    board = hold_board()
    g = net_graph(board, "SIG")
    path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)
    cache = X.ExtractionCache(tmp_path / "c")
    full = _channel(board, cache)
    quick = _channel(board, cache, settings=X.ExtractorSettings(quick=True))
    assert full.counts["probes"] > 0 and quick.counts["probes"] == 0
    assert any(s.next_neighbour for s in full.segments)
    assert quick.counts["sections_not_probed"] >= 1
    assert all(s.next_neighbour is None and s.next_kb is None for s in quick.segments)
    assert not any(s.beyond_probed for s in quick.segments)
    assert [s.beyond_probed for s in full.segments] == [not s.window_capped for s in full.segments]
    assert any(s.beyond_probed for s in full.segments)
    assert [s.window_mm for s in quick.segments] == [s.window_mm for s in full.segments]
    cutter = PathCutter(board, g, path, REFS, syn.si_materials())
    counts = {"probes": 0}
    X._grow_all(cutter, cutter.sections(None).sections, None, X.ExtractorSettings(quick=True),
                X.ExtractionCache(tmp_path / "n"), counts, X._Runner(1), relevance={})
    assert counts["probes"] > 0                               # no d_rel there: probed as before


def _narrow_board():
    """The synthetic microstrip (d_rel about 2.5 mm, default window 6 mm) with a neighbour track NB at 1.5 mm
    beside its middle: within d_rel, and wholly beyond a 1 mm window (not cut by its edge)."""
    g, b = syn.Microstrip, SyntheticBoard("si_narrow", syn.si_stackup())
    syn._ends(b, g.NET, (g.X0, 0.0), (g.X1, 0.0))
    b.track(g.NET, F, g.W, (g.X0, 0.0), (g.X1, 0.0))
    syn._si_plane(b, IN1, (-5.0, -30.0, 45.0, 30.0))
    b.track("NB", F, 0.15, (g.X0 + 5.0, 1.5), (g.X1 - 5.0, 1.5))
    return b.snapshot()


def test_a_quick_section_narrower_than_its_layer_default_window_is_probed(tmp_path):
    """Review fix: d_rel is measured in the layer's default window, so the quick level skips the probes only
    from a starting window at least that wide. With si.options.window_mm narrowed to 1 mm, the neighbour at
    1.5 mm (within d_rel, wholly beyond the window, not cut by its edge) would be neither cut nor checked: the
    quick level probes it as the full level does, grows the window as the full level does, and says the
    coupling beyond was probed; at the default window it probes nothing (beyond_probed False)."""
    rel = _channel(_narrow_board(), X.ExtractionCache(tmp_path / "r")).relevance
    d_rel = next(r.d_rel_mm for r in rel if r.d_rel_mm is not None)
    assert 1.5 < d_rel < 6.0
    q = X.ExtractorSettings(quick=True)
    assert not X.quick_skips_probes(q, d_rel, 1.0, 6.0) and X.quick_skips_probes(q, d_rel, 6.0, 6.0)
    assert not X.quick_skips_probes(X.ExtractorSettings(), d_rel, 6.0, 6.0)
    assert not X.quick_skips_probes(q, None, 6.0, 6.0)
    full = _channel(_narrow_board(), X.ExtractionCache(tmp_path / "f"), window_mm=1.0)
    quick = _channel(_narrow_board(), X.ExtractionCache(tmp_path / "q"), window_mm=1.0, settings=q)
    assert quick.counts["probes"] > 0 and quick.counts["sections_not_probed"] == 0
    assert [s.window_mm for s in quick.segments] == [s.window_mm for s in full.segments]
    assert max(s.window_mm for s in quick.segments) > 1.0          # the probe found NB and the window grew
    assert all(s.beyond_probed for s in quick.segments)
    wide = _channel(_narrow_board(), X.ExtractionCache(tmp_path / "w"), settings=q)
    assert wide.counts["probes"] == 0 and not any(s.beyond_probed for s in wide.segments)


def test_the_quick_subdivision_limit_is_a_constant():
    """Ruling 2d: the quick level splits a non-uniform piece while it varies by more than
    QUICK_VARIATION_LIMIT_PCT, whatever quick_error_pct and the extraction target (the extraction does not
    depend on the judgement's target); the full level keeps variation_share × extraction_error_pct."""
    assert X.QUICK_VARIATION_LIMIT_PCT == 1.0
    for q, t in ((5.0, 0.5), (1.0, 0.5), (10.0, 2.0)):
        st = X.ExtractorSettings(quick=True, quick_error_pct=q, control=X.ErrorControl(target_error_pct=t))
        assert X.variation_limit_pct(st) == X.QUICK_VARIATION_LIMIT_PCT
    assert X.variation_limit_pct(X.ExtractorSettings()) == 0.5 * 0.5
    assert X.variation_limit_pct(X.ExtractorSettings(control=X.ErrorControl(target_error_pct=2.0))) == 1.0


def test_a_coarse_job_s_admission_class_names_its_level():
    """A 4h solve weighs less than a 2h one: its own admission class (the 2h class keeps its old name)."""
    w = _Win(1.0)
    assert X._admission_class(X._coarse_job, (w, None, "2h"), 8.0) == ("_coarse_job", 3)
    assert X._admission_class(X._coarse_job, (w, None), 8.0) == ("_coarse_job", 3)
    assert X._admission_class(X._coarse_job, (w, None, "4h"), 8.0) == ("_coarse_job 4h", 3)


def _defaulted_materials():
    """The synthetic SI stackup with its dielectrics' εr and loss tangent marked cited defaults (so that they
    are ranged) and a 20 µm top mask at the default εr."""
    from dataclasses import replace

    from coppernicus.engine.si.stackup import DEFAULTS, SolderMask
    st = syn.si_materials()
    er, tand = DEFAULTS["fr4_epsilon_r"], DEFAULTS["fr4_loss_tangent"]
    bands = tuple(replace(d, sublayers=tuple(replace(s, epsilon_r=replace(er, value=s.epsilon_r.value),
                                                     loss_tangent=replace(tand, value=s.loss_tangent.value))
                                             for s in d.sublayers)) for d in st.dielectrics)
    mask = SolderMask("F.Mask", 0.02, DEFAULTS["solder_mask_epsilon_r"])
    return replace(st, dielectrics=bands, mask_top=mask)


def test_the_quick_level_s_material_ranges_on_4h_agree_with_2h(tmp_path):
    """Ruling 2c: the quick level takes the material ranges' ends on the 4h mesh (ratios to the nominal cut
    on the same mesh, kind "4h"); their ends agree with the 2h level's within
    variants.RANGE_4H_TOLERANCE_PCT of the nominal Z0 and delay, α_d within it of the nominal's, on ranges of
    several % (the synthetic microstrip and layer change with cited defaults and a mask; the measurement over
    8 synthetic boards is in the constant's comment)."""
    from coppernicus.engine.si import variants as V
    assert V.range_level(X.ExtractorSettings(quick=True)) == "4h"
    assert V.range_level(X.ExtractorSettings()) == "2h"
    worst, widest = 0.0, 0.0
    for make in (syn.microstrip_board, syn.layer_change_board):
        st = _defaulted_materials()
        cache = X.ExtractionCache(tmp_path / make.__name__)
        board = make()
        g = net_graph(board, "SIG")
        path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)
        ext = X.extract_channel(board, g, path, REFS, st, cache=cache,
                                settings=X.ExtractorSettings(quick=True))
        two = {r.key: r for r in V.material_ranges(ext, st, temp_c=20.0, t_r_s=1e-9, cache=cache,
                                                   settings=X.ExtractorSettings())}
        four = {r.key: r for r in V.material_ranges(ext, st, temp_c=20.0, t_r_s=1e-9, cache=cache)}
        assert two.keys() == four.keys()
        for k in two:
            assert len(two[k].sections) == len(four[k].sections)
            for x, y in zip(two[k].sections, four[k].sections):
                for f, base in (("z_low_end_ohm", "z_ohm"), ("z_high_end_ohm", "z_ohm"),
                                ("delay_low_end_s", "delay_s"), ("delay_high_end_s", "delay_s")):
                    worst = max(worst, 100 * abs(getattr(x, f) - getattr(y, f)) / getattr(x, base))
                    widest = max(widest, 100 * abs(getattr(x, f) / getattr(x, base) - 1))
                if x.alpha_d_np_per_m is not None:
                    for f in ("alpha_d_low_end_np_per_m", "alpha_d_high_end_np_per_m"):
                        assert 100 * abs(getattr(x, f) - getattr(y, f)) / x.alpha_d_np_per_m \
                            <= V.RANGE_4H_TOLERANCE_PCT, (k, f)
    assert widest > 5.0 and worst <= V.RANGE_4H_TOLERANCE_PCT


# ---- the super quick level (owner ruling 2026-12-07, 3)
# ----------------------------------------------------------


def test_the_super_quick_level_s_rules_and_its_own_cache_entries(tmp_path):
    """Ruling 3: the super quick level is opt-in and not with quick; its d_rel threshold 1 %, the merge on 8h
    with a 3 % tolerance and the 8h noise allowance (band 1 %), its variation limit 2 % and at most one
    halving; its cut results stored apart from the full and quick ones (cache kind "super_quick"), its coarse
    solves sharing the "4h" / "8h" kinds (pure solves, the same numbers at every level)."""
    with pytest.raises(ValueError, match="quick and super quick"):
        X.ExtractorSettings(quick=True, super_quick=True)
    with pytest.raises(ValueError, match="super_quick"):
        X.ExtractorSettings(super_quick=1)
    d = X.ExtractorSettings(super_quick=True)
    assert X.relevance_threshold_pct(d) == X.SUPER_QUICK_D_REL_THRESHOLD_PCT == 1.0
    assert X.relevance_threshold_pct(X.ExtractorSettings()) == X.D_REL_THRESHOLD_PCT
    rules = X.merge_rules(d)
    assert rules == ("8h", X.SUPER_QUICK_MERGE_TOL_PCT, X.COARSE_8H_NOISE_PCT,
                     X.SUPER_QUICK_D_REL_THRESHOLD_PCT)
    assert (X.SUPER_QUICK_MERGE_TOL_PCT, X.COARSE_8H_NOISE_PCT) == (3.0, 1.0)
    assert rules.band_pct == pytest.approx(1.0, abs=1e-12)
    assert X.variation_limit_pct(d) == X.SUPER_QUICK_VARIATION_LIMIT_PCT == 2.0
    assert X.subdivision_depth(d) == X.SUPER_QUICK_MAX_SUBDIVISION_DEPTH == 1
    assert X.subdivision_depth(X.ExtractorSettings()) == X.ExtractorSettings().max_subdivision_depth
    cut = next(iter(_channel(syn.microstrip_board(), X.ExtractionCache(tmp_path / "c")).segments)).cut
    levels = (X.ExtractorSettings(), X.ExtractorSettings(quick=True), d)
    keys = {X.cache_key(cut, settings) for settings in levels}
    assert len(keys) == 3
    assert X.cache_key(cut, d, "4h") == X.cache_key(cut, X.ExtractorSettings(quick=True), "4h")


def test_a_super_quick_channel_is_8h_and_4h_solves_at_a_fixed_window_never_within_a_target(tmp_path):
    """Ruling 3: every super quick cut is an 8h and a 4h solve (the 4h values as they come, no skin factor),
    its estimate the 8h → 4h change × QUICK_FACTOR, flagged super_quick, never within a target; the window
    stays the starting one (no growth, no probe, no far hold) where the full level probes and grows; the full
    level's Z and delay lie within each super quick section's estimate (the hold board, the microstrip)."""
    for make, window in ((syn.microstrip_board, None), (hold_board, None)):
        cache = X.ExtractionCache(tmp_path / make.__name__)
        full = _channel(make(), cache, window_mm=window)
        super_quick = _channel(make(), cache, window_mm=window,
                               settings=X.ExtractorSettings(super_quick=True))
        assert super_quick.counts["probes"] == 0 and super_quick.counts.get("sections_held_far", 0) == 0
        assert super_quick.counts["cut_hits"] == 0                      # nothing served from the full entries
        for e in super_quick.cuts.values():
            assert e.super_quick and not e.quick and len(e.mesh_nodes) == 2 and e.skin is None
            assert e.estimate_pct == e.discretisation_error_pct > 0.0 and not e.within_target
        assert not any(s.within_target for s in super_quick.segments) and not super_quick.within_target
        w0 = {s.layer: s.window_mm for s in super_quick.segments}
        assert all(s.window_mm == w0[s.layer] and not s.window_capped for s in super_quick.segments)
        for s in super_quick.segments:
            for f in full.segments:
                apart = f.end_mm <= s.start_mm or f.start_mm >= s.end_mm
                if f.extraction is None or s.extraction is None or apart:
                    continue
                err = 100 * max(abs(s.extraction.z_line_ohm / f.extraction.z_line_ohm - 1),
                                abs(s.extraction.delay_s_per_m / f.extraction.delay_s_per_m - 1))
                assert err <= s.estimate_pct
        if make is hold_board:
            assert full.counts["probes"] > 0
            assert max(s.window_mm for s in full.segments) > max(s.window_mm for s in super_quick.segments)


def test_the_super_quick_d_rel_reads_the_full_level_s_relevance_solves(tmp_path):
    """Ruling 3: the super quick level's d_rel (1 %) comes from the same full-accuracy relevance solves as the
    full level's (0.02 %): after a full run every one is read from the cache, and each situation's d_rel is at
    most the full level's."""
    cache = X.ExtractionCache(tmp_path / "c")
    full = _channel(syn.microstrip_board(), cache)
    super_quick = _channel(syn.microstrip_board(), cache, settings=X.ExtractorSettings(super_quick=True))
    assert full.counts["d_rel_solves"] > 0 and super_quick.counts["d_rel_solves"] == 0
    assert super_quick.counts.get("d_rel_misses", 0) == 0
    rel_full = {r.layer: r.d_rel_mm for r in full.relevance}
    for r in super_quick.relevance:
        if r.d_rel_mm is not None and rel_full.get(r.layer) is not None:
            assert r.d_rel_mm <= rel_full[r.layer]


def test_super_quick_in_the_service_judges_nothing_and_carries_the_disclaimer(tmp_path, monkeypatch):
    """Ruling 3 in the service: si_extract(super_quick=True) flags the document and every section super_quick,
    gives extraction_mode "super_quick" (no target), every section not judged ("super quick level"), no
    material ranges, the disclaimer as the ``disclaimer`` key, the first warning, the text report's first line
    and the CSV's first row; a channel whose Z0 limits fail at the full level is not judged (never exit 1);
    quick and super quick together are refused."""
    from coppernicus import cli
    from coppernicus.service import ServiceError
    from coppernicus.service import si as S
    from coppernicus.signal_integrity import SUPER_QUICK_DISCLAIMER, si_text
    monkeypatch.setenv(X.CACHE_ENV, str(tmp_path / "cache"))
    project = _quick_project(tmp_path, "si-tight")
    doc = S.si_extract(project, out_dir=tmp_path / "d", super_quick=True)
    assert doc["super_quick"] is True and "quick" not in doc and doc["disclaimer"] == SUPER_QUICK_DISCLAIMER
    assert doc["warnings"][0] == SUPER_QUICK_DISCLAIMER
    assert doc["extraction_mode"]["mode"] == "super_quick" and doc["extraction_mode"]["target_pct"] is None
    assert si_text(doc)[0] == SUPER_QUICK_DISCLAIMER
    segs = [s for c in doc["channels"] for leg in c["legs"] for s in leg["segments"]]
    assert segs and all(s["super_quick"] is True and s["verdict"] == "not_judged" for s in segs)
    assert all("super quick level" in s["verdict_reason"] for s in segs if "verdict_reason" in s)
    assert all(not c.get("material_ranges") for c in doc["channels"])
    assert doc["verdict"] != "fail" and not doc["failed"] and cli._exit_for_si(doc) != 1
    for c in doc["channels"]:
        first = open(c["csv_file"], encoding="utf-8").readline()
        assert first.strip().strip('"') == f"# {SUPER_QUICK_DISCLAIMER}"
    full = S.si_extract(project, out_dir=tmp_path / "f", material_ranges=False)
    assert "super_quick" not in full and "disclaimer" not in full
    with pytest.raises(ServiceError) as e:
        S.si_extract(project, out_dir=tmp_path / "x", quick=True, super_quick=True)
    assert e.value.code == "invalid_input"


def test_a_super_quick_solve_judges_no_waveform_item_and_writes_the_disclaimer_everywhere(tmp_path,
                                                                                         monkeypatch):
    """Ruling 3: solve_si(super_quick=True): every waveform entry with a limit or threshold not judged (its
    value, limit and source kept, no outcome even in its reason), so the verdict is never a fail; the
    disclaimer heads the text report, the HTML page, the verdict CSV and the waveforms CSV."""
    from coppernicus import cli
    from coppernicus.report import write_si_report
    from coppernicus.service import si as S
    from coppernicus.signal_integrity import (
        SUPER_QUICK_DISCLAIMER,
        SUPER_QUICK_REASON,
        solve_text,
        write_solve_csv,
    )
    monkeypatch.setenv(X.CACHE_ENV, str(tmp_path / "cache"))
    doc = S.solve_si(_quick_project(tmp_path, "si-line"), out_dir=tmp_path / "s", super_quick=True)
    assert doc["super_quick"] is True and doc["warnings"][0] == SUPER_QUICK_DISCLAIMER
    entries = [v for c in doc["channels"] for corner in c.get("corners", {}).values()
               for v in corner["verdicts"]]
    assert entries and all(v["verdict"] not in ("pass", "fail") for v in entries if v["limit"] is not None)
    assert all(v["reason"] == SUPER_QUICK_REASON for v in entries if v["limit"] is not None)
    assert doc["verdict"] != "fail" and cli._exit_for_si(doc) != 1
    assert solve_text(doc)[0] == SUPER_QUICK_DISCLAIMER
    page = write_si_report(doc, tmp_path / "p.html").read_text(encoding="utf-8")
    assert page.split("<body>", 1)[1].lstrip().startswith(f"<p class=fail>{SUPER_QUICK_DISCLAIMER}</p>")
    assert open(write_solve_csv(doc, tmp_path / "v.csv"), encoding="utf-8").readline().strip().strip('"') == \
        f"# {SUPER_QUICK_DISCLAIMER}"
    waves = next(iter(doc["channels"]))["waveform_csv"]
    assert open(waves, encoding="utf-8").readline().strip().strip('"') == f"# {SUPER_QUICK_DISCLAIMER}"


def test_the_super_quick_flag_on_the_command_line(capsys):
    """--super-quick on si extract, solve and sweep; not with --quick (argparse refuses both)."""
    from coppernicus import cli
    ap = cli.build_parser()
    for cmd in ("extract", "solve", "sweep"):
        assert ap.parse_args(["si", cmd, "p.coppernicus.yml", "--super-quick"]).super_quick is True
        assert ap.parse_args(["si", cmd, "p.coppernicus.yml"]).super_quick is False
        with pytest.raises(SystemExit):
            ap.parse_args(["si", cmd, "p.coppernicus.yml", "--super-quick", "--quick"])
    capsys.readouterr()


def test_the_quick_and_super_quick_estimates_never_claim_the_full_level_s_validation(tmp_path):
    """The full level's estimate text cites its validation (≥ VALIDATED_ESTIMATE_FACTOR × the true error); a
    quick or super quick section's text gives its own rule instead, and a merged section names its own coarse
    mesh (4h quick, 8h super quick)."""
    cache = X.ExtractionCache(tmp_path / "c")
    full = _channel(syn.microstrip_board(), cache)
    assert all("validated ≥" in s.error_text for s in full.segments if s.estimate_reliable)
    for settings, rule in ((X.ExtractorSettings(quick=True), "the quick level's 4h → 2h change"),
                           (X.ExtractorSettings(super_quick=True), "the super quick level's 8h → 4h change")):
        ch = _channel(syn.microstrip_board(), cache, settings=settings)
        texts = [s.error_text for s in ch.segments if s.estimate_reliable]
        assert texts and all(rule in t and "validated ≥" not in t for t in texts)
    quick = _channel(syn.neighbour_board(), cache, window_mm=0.7, settings=X.ExtractorSettings(quick=True))
    merged = [s.error_text for s in quick.segments if s.merge_bound_pct is not None]
    assert merged and all("their 4h spread about its cut, the 4h noise" in t for t in merged)
