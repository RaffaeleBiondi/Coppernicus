"""Cooperative cancellation inside an SI extraction: the ``cancelled()`` callback the service passes
is asked between the section walks' cut batches and pieces, before each window-growth round, before
each cut solved in this process and between the pool's results, so a cancel during a long
extraction stops within one walk (one cut batch), not at the next leg. A callback that never
says True changes nothing (the same results, exactly). Raises the engine's
:class:`~coppernicus.engine.solve.Cancelled`, a RuntimeError that the per-section error handling
lets through (never one section's failure)."""
from __future__ import annotations

import math

import pytest

from coppernicus.engine import meshing
from coppernicus.engine import synthetic as syn
from coppernicus.engine.si import extract as X
from coppernicus.engine.si import sections as sec
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.solve import Cancelled

REFS = ("GND",)


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    """Every default extraction cache in a temp dir: never the user's cache dir."""
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))


def _rust():
    if "rust" not in meshing.available():
        pytest.skip("the rust mesher (coppermesh) is not built")


def _path(board):
    g = net_graph(board, "SIG")
    return g, g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)


class _After:
    """A ``cancelled()`` that says True from its ``n``-th call on (n = 0: never), counting its calls."""

    def __init__(self, n: int = 0):
        self.n, self.calls = n, 0

    def __call__(self) -> bool:
        self.calls += 1
        return bool(self.n) and self.calls >= self.n


def test_a_callback_that_never_cancels_changes_nothing():
    # exact ==: the criterion is bit-identity, so constraint 9's tolerance does not apply
    board = syn.neighbour_board()
    g, path = _path(board)
    asked = _After()
    got = sec.channel_sections(board, g, path, REFS, syn.si_materials(), window_mm=1.5, cancelled=asked)
    assert got == sec.channel_sections(board, g, path, REFS, syn.si_materials(), window_mm=1.5)
    assert asked.calls >= 3                 # asked inside the walk, not only once


@pytest.mark.parametrize("n", [1, 2, 3])
def test_a_walk_stops_at_the_first_check_after_the_cancel(n):
    """The walk asks before each piece and each of its cut batches; it stops at the first question
    answered True and asks no further."""
    board = syn.neighbour_board()
    g, path = _path(board)
    asked = _After(n)
    with pytest.raises(Cancelled, match="cancelled"):
        sec.channel_sections(board, g, path, REFS, syn.si_materials(), cancelled=asked)
    assert asked.calls == n


def test_a_cutter_batch_is_not_taken_one_at_a_time_after_a_cancel():
    """PathCutter.cuts falls back to one cut at a time when a batch fails: never when it was cancelled."""
    board = syn.neighbour_board()
    g, path = _path(board)
    asked = _After()
    cutter = sec.PathCutter(board, g, path, REFS, syn.si_materials(), cancelled=asked)
    asked.n = asked.calls + 1
    with pytest.raises(Cancelled):
        cutter.cuts([(1.0, None, None), (2.0, None, None)])
    assert not cutter._cuts


def test_cancel_during_window_growth_stops_within_one_walk(monkeypatch, tmp_path):
    """A cancel when the window growth starts its first walk (walks: the cutter's default window,
    the given 0.7 mm, then 1.4 mm for the growth's doubled cuts): that walk stops at once, no
    further walk is started, nothing is solved, and the error is the cancel (not one section's
    failure)."""
    _rust()
    board = syn.neighbour_board()
    g, path = _path(board)
    walks = []
    real = sec._channel_sections

    def counted(*a, **k):
        walks.append(1)
        return real(*a, **k)
    monkeypatch.setattr(sec, "_channel_sections", counted)
    solves = []
    real_solve = X._solve_cut
    monkeypatch.setattr(X, "_solve_cut", lambda *a, **k: (solves.append(1), real_solve(*a, **k))[1])
    with pytest.raises(Cancelled):
        X.extract_channel(board, g, path, REFS, syn.si_materials(), window_mm=0.7,
                          cache=X.ExtractionCache(tmp_path / "cache"), cancelled=lambda: len(walks) >= 3)
    assert len(walks) == 3
    assert not solves


def test_cancel_while_solving_stops_before_the_next_cut(monkeypatch, tmp_path):
    _rust()
    board = syn.neighbour_board()
    g, path = _path(board)
    solves = []
    real_solve = X._solve_cut
    monkeypatch.setattr(X, "_solve_cut", lambda *a, **k: (solves.append(1), real_solve(*a, **k))[1])
    with pytest.raises(Cancelled):
        X.extract_channel(board, g, path, REFS, syn.si_materials(), cache=X.ExtractionCache(tmp_path / "c"),
                          cancelled=lambda: len(solves) >= 1)
    assert len(solves) == 1


def test_the_pool_stops_taking_results_after_a_cancel():
    asked = _After(2)
    runner = X._Runner(2, asked)
    try:
        with pytest.raises(Cancelled):
            runner.map(math.sqrt, [(float(x),) for x in range(64)])
    finally:
        runner.close()
    assert asked.calls == 2
