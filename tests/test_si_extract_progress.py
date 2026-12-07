"""An SI extraction's progress and its cache writes as each job finishes.

- The engine's batch counts (``engine.si.extract.BatchProgress``, through a plain callable given to
  ``extract_cuts``, ``extract_channel`` and the runner): one report when a batch starts (its cache hits
  counted as done), then one per job finished, in the order the jobs finish, up to the batch's total, in
  this process (workers=1) and in the pool (the plain pool and the memory-admitted one). A callback
  changes no result.
- The pool's jobs (cut extractions, 2h solves, coupling probes) are stored in the cache as each one
  finishes, not once the whole batch is back: a cancel mid-batch leaves the finished ones in the cache.
- The service turns the counts into throttled lines with a rough time left (``service.si._batch_lines``).
"""

from __future__ import annotations

import math
import re

import numpy as np
import pytest

from coppernicus.engine import meshing
from coppernicus.engine import synthetic as syn
from coppernicus.engine.si import extract as X
from coppernicus.engine.si.sections import Cut, CutCopper
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.si.xsection import DielectricBand, MeshSettings
from coppernicus.engine.solve import Cancelled
from coppernicus.service import si as service

needs_rust = pytest.mark.skipif("rust" not in meshing.available(),
                                reason="the rust mesher (coppermesh) is not installed")

CHEAP = X.ExtractorSettings(mesh=MeshSettings(h_near_mm=0.02))


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    """Every default extraction cache in a temp dir: never the user's cache dir."""
    monkeypatch.setenv(X.CACHE_ENV, str(tmp_path_factory.mktemp("si-cache")))


def _cuts(n: int = 4):
    """``n`` distinct small microstrip cuts (one line width each) over a plane."""
    out = []
    for k in range(n):
        half = 0.10 + 0.02 * k
        line = CutCopper("signal", "S", "F.Cu", -half, half, 0.4, 0.435)
        plane = CutCopper("reference", "GND", "In1.Cu", -2.0, 2.0, 0.165, 0.2)
        bands = (DielectricBand(0.2, 0.4, 4.3, 0.02, "d1"), DielectricBand(0.0, 0.165, 4.3, 0.02, "d2"))
        out.append(Cut(line, (plane,), bands, (-2.0, 2.0), ()))
    return out


def _check_counts(events, total, from_cache):
    """One batch's reports: the start (its hits done), then +1 per job finished, up to the total."""
    assert events, "no progress reported"
    assert len({(e.stage, e.unit, e.total, e.from_cache) for e in events}) == 1
    assert events[0].done == from_cache == events[0].from_cache and events[0].total == total
    assert [e.done for e in events] == list(range(from_cache, total + 1))


@needs_rust
@pytest.mark.parametrize("workers", [1, 2])
def test_cut_extractions_report_every_finished_cut_and_change_no_result(tmp_path, workers):
    cuts = _cuts(4)
    cache = X.ExtractionCache(tmp_path / "with")
    X.extract_cut(cuts[0], CHEAP, cache=cache)                     # one cut already in the cache
    events = []
    got = X.extract_cuts(cuts, CHEAP, cache=cache, workers=workers, progress=events.append)
    _check_counts(events, total=4, from_cache=1)
    assert events[0].stage == "cut extractions" and events[0].unit == "cuts"
    plain = X.ExtractionCache(tmp_path / "without")
    X.extract_cut(cuts[0], CHEAP, cache=plain)
    ref = X.extract_cuts(cuts, CHEAP, cache=plain, workers=workers)
    assert got.counts == ref.counts and got.failed == ref.failed
    assert list(got.extractions) == list(ref.extractions)
    for k, e in ref.extractions.items():
        f = got.extractions[k]
        for name in ("c_f_per_m", "c0_f_per_m", "l_h_per_m", "c_tand_f_per_m"):
            assert np.array_equal(getattr(e, name), getattr(f, name)), name
        assert (e.z_line_ohm, e.estimate_pct, e.warnings) == (f.z_line_ohm, f.estimate_pct, f.warnings)


@needs_rust
def test_a_batch_all_in_the_cache_is_one_report(tmp_path):
    cuts = _cuts(2)
    cache = X.ExtractionCache(tmp_path / "c")
    X.extract_cuts(cuts, CHEAP, cache=cache)
    events = []
    X.extract_cuts(cuts, CHEAP, cache=cache, progress=events.append)
    assert [(e.done, e.total, e.from_cache) for e in events] == [(2, 2, 2)]


@needs_rust
def test_a_channel_reports_its_stages_and_gives_the_same_results(tmp_path):
    board = syn.neighbour_board()
    g = net_graph(board, "SIG")
    path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)
    events = []
    got = X.extract_channel(board, g, path, ("GND",), syn.si_materials(), window_mm=0.5,
                            cache=X.ExtractionCache(tmp_path / "a"), progress=events.append)
    ref = X.extract_channel(board, g, path, ("GND",), syn.si_materials(), window_mm=0.5,
                            cache=X.ExtractionCache(tmp_path / "b"))
    stages = list(dict.fromkeys(e.stage for e in events))
    assert any(s.startswith("coupling window probes, round 1") for s in stages)
    assert "cut extractions" in stages
    batches = []                                     # split at each start report (done == from_cache)
    for e in events:
        if e.done == e.from_cache and (not batches or batches[-1][-1].done == batches[-1][-1].total):
            batches.append([])
        batches[-1].append(e)
    for b in batches:
        _check_counts(b, b[0].total, b[0].from_cache)
    assert sum(b[0].total - b[0].from_cache for b in batches if b[0].unit == "cuts"
               and b[0].stage.startswith("cut extractions")) == ref.counts["solves"]
    assert got.counts == ref.counts
    assert [(s.cut_keys, s.extraction.z_line_ohm if s.extraction else None) for s in got.segments] == \
        [(s.cut_keys, s.extraction.z_line_ohm if s.extraction else None) for s in ref.segments]


# ---- the pool: results as they finish, stored as they finish ----------------------------------------------


class _After:
    """A ``cancelled()`` that says True from its ``n``-th call on."""

    def __init__(self, n: int):
        self.n, self.calls = n, 0

    def __call__(self) -> bool:
        self.calls += 1
        return self.calls >= self.n


def test_the_pool_hands_each_result_over_as_it_finishes():
    seen = []
    runner = X._Runner(2)
    try:
        results, pooled = runner.map(math.sqrt, [(float(x),) for x in range(16)],
                                     on_result=lambda i, r, err: seen.append((i, r, err)))
    finally:
        runner.close()
    assert pooled and [r for r, _ in results] == [math.sqrt(x) for x in range(16)]
    assert sorted(seen) == [(i, math.sqrt(i), None) for i in range(16)]


def test_a_cancelled_pool_has_handed_over_what_finished():
    seen = []
    runner = X._Runner(2, _After(2))
    try:
        with pytest.raises(Cancelled):
            runner.map(math.sqrt, [(float(x),) for x in range(64)], on_result=lambda i, r, e: seen.append(i))
    finally:
        runner.close()
    assert len(seen) >= 1


@needs_rust
def test_a_cancel_mid_batch_keeps_the_finished_cuts_in_the_cache(tmp_path):
    """Two workers, cancelled once the first finished cut is stored: that cut is on disk."""
    cuts = _cuts(4)
    cache = X.ExtractionCache(tmp_path / "c")
    runner = X._Runner(2, lambda: cache.stats["writes"] >= 1)
    try:
        with pytest.raises(Cancelled):
            X._Batch(CHEAP, cache, runner).run(cuts)
    finally:
        runner.close()
    disk = X.ExtractionCache(tmp_path / "c")
    assert sum(disk.get(X.cache_key(c, CHEAP)) is not None for c in cuts) >= 1


@needs_rust
def test_a_cancel_mid_batch_keeps_the_finished_2h_solves_in_the_cache(tmp_path):
    cuts = _cuts(4)
    cache = X.ExtractionCache(tmp_path / "c")
    runner = X._Runner(2, lambda: cache.stats["writes"] >= 1)
    try:
        with pytest.raises(Cancelled):
            X.coarse_lines(cuts, CHEAP, cache, runner, {})
    finally:
        runner.close()
    disk = X.ExtractionCache(tmp_path / "c")
    assert sum(disk.get(X.cache_key(c, CHEAP, kind="2h")) is not None for c in cuts) >= 1


@needs_rust
@pytest.mark.parametrize("workers", [1, 2])
def test_2h_solves_report_and_give_the_same_values(tmp_path, workers):
    cuts = _cuts(3)
    events = []
    runner = X._Runner(workers, progress=events.append)
    try:
        got = X.coarse_lines(cuts, CHEAP, X.ExtractionCache(tmp_path / "a"), runner, {}, stage="2h solves")
    finally:
        runner.close()
    _check_counts(events, total=3, from_cache=0)
    ref = X.coarse_lines(cuts, CHEAP, X.ExtractionCache(tmp_path / "b"), X._Runner(1), {})
    assert got == ref


# ---- the service's lines -----------------------------------------------------------------------------------


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def _feed(report, clock, total, from_cache=0, step_s=0.1, stage="cut extractions", unit="cuts"):
    report(X.BatchProgress(stage, unit, from_cache, total, from_cache))
    for done in range(from_cache + 1, total + 1):
        clock.t += step_s
        report(X.BatchProgress(stage, unit, done, total, from_cache))


def test_the_lines_are_throttled_and_end_at_the_total():
    lines, clock = [], _Clock()
    report = service._batch_lines(lines.append, "CH1: extraction", clock=clock)
    _feed(report, clock, total=2000, from_cache=500, step_s=0.1)        # 150 s of solving
    assert lines[0] == "CH1: extraction, cut extractions: 500 / 2,000 cuts (25 %, 500 from the cache)"
    assert lines[-1] == "CH1: extraction, cut extractions: 2,000 / 2,000 cuts (100 %, 500 from the cache)"
    assert 3 <= len(lines) <= 2 + 150 / service.PROGRESS_EVERY_S
    pct = [int(re.search(r"\((\d+) %", s).group(1)) for s in lines]
    assert pct == sorted(set(pct))                                    # one line per whole percent at most
    left = [s for s in lines if "left" in s]
    assert left and all(re.search(r", about \d+(\.\d)? (s|min|h) left$", s) for s in left)
    for s in left:                                                    # 0.1 s a cut: the rest × 0.1 s
        done = int(re.search(r": ([\d,]+) /", s).group(1).replace(",", ""))
        n, unit = re.search(r"about (\d+(?:\.\d)?) (s|min|h) left", s).groups()
        assert float(n) * {"s": 1, "min": 60, "h": 3600}[unit] == pytest.approx(0.1 * (2000 - done), abs=30)


def test_no_time_left_before_enough_jobs_and_seconds():
    lines, clock = [], _Clock()
    report = service._batch_lines(lines.append, "CH1: extraction", clock=clock)
    _feed(report, clock, total=5, step_s=20.0)                        # 100 s but 5 jobs: never
    assert not any("left" in s for s in lines)
    lines.clear()
    _feed(report, clock, total=400, step_s=0.05)                      # 20 s: never
    assert not any("left" in s for s in lines)


def test_a_batch_from_the_cache_is_one_line_and_an_unknown_total_has_no_percent():
    lines, clock = [], _Clock()
    report = service._batch_lines(lines.append, "CH1: extraction", clock=clock)
    report(X.BatchProgress("cut extractions", "cuts", 3000, 3000, 3000))
    assert lines == ["CH1: extraction, cut extractions: 3,000 / 3,000 cuts (100 %, 3,000 from the cache)"]
    lines.clear()
    report(X.BatchProgress("coupling window probes, round 1", "probes", 0, None, 0))
    report(X.BatchProgress("coupling window probes, round 1", "probes", 1, None, 0))
    assert lines[0] == "CH1: extraction, coupling window probes, round 1: 0 probes"
    assert not any("%" in s for s in lines)


def test_no_progress_no_lines():
    assert service._batch_lines(None, "CH1: extraction") is None


@pytest.mark.parametrize("seconds, text", [(42, "about 40 s"), (59, "about 1 min"), (600, "about 10 min"),
                                           (5000, "about 83 min"), (9000, "about 2.5 h")])
def test_the_time_left_is_rounded(seconds, text):
    assert service._time_left_text(seconds) == text
