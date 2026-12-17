"""A memory cap on the frequencies KiPI solves side by side (coppernicus.engine.ac.side_by_side_cap,
ac.max_side_by_side_gb): the seam sets and restores KiPI's constants, the key round-trips and is
refused when wrong, and the cap never changes an impedance."""

from pathlib import Path

import kipi.ac.solver.field as kfield
import numpy as np
import pytest

from coppernicus.engine import ac
from coppernicus.engine.ac import cap_bytes_of, ram_estimate, side_by_side_cap, solve_ac_rail
from coppernicus.engine.board import Board
from coppernicus.project import AcOptions, Project, ProjectError

EXAMPLES = Path(__file__).resolve().parent.parent / "examples" / "pdn"
FREE = 8_000_000_000


class _Factor:
    name = "superlu"
    nbytes = 1_000


class _System:
    n_free = 10

    class stats:
        nnz = 10


def _threads():
    return kfield.threads(_System, _Factor, 100)


@pytest.fixture()
def free_8gb(monkeypatch):
    monkeypatch.setattr(kfield, "free_memory", lambda: FREE)


def test_cap_none_leaves_kipi_constant(free_8gb):
    share, unknown = kfield.MEMORY_SHARE, kfield.UNKNOWN_MEMORY_THREADS
    with side_by_side_cap(None):
        assert (kfield.MEMORY_SHARE, kfield.UNKNOWN_MEMORY_THREADS) == (share, unknown)
    assert (kfield.MEMORY_SHARE, kfield.UNKNOWN_MEMORY_THREADS) == (share, unknown)


def test_cap_sets_and_restores_memory_share(free_8gb):
    share, unknown = kfield.MEMORY_SHARE, kfield.UNKNOWN_MEMORY_THREADS
    with side_by_side_cap(1e9):
        assert kfield.MEMORY_SHARE == pytest.approx(1e9 / FREE)
    assert (kfield.MEMORY_SHARE, kfield.UNKNOWN_MEMORY_THREADS) == (share, unknown)
    with pytest.raises(RuntimeError), side_by_side_cap(1e9):
        raise RuntimeError("the solve failed")
    assert (kfield.MEMORY_SHARE, kfield.UNKNOWN_MEMORY_THREADS) == (share, unknown)


def test_cap_never_raises_kipi_share(free_8gb):
    with side_by_side_cap(1e15):
        assert kfield.MEMORY_SHARE == ac.MEMORY_SHARE_KIPI


def test_cap_zero_solves_one_at_a_time(free_8gb, monkeypatch):
    monkeypatch.setattr(kfield, "spare", lambda: 8)
    assert _threads() >= 2                      # KiPI's own rule runs frequencies side by side
    with side_by_side_cap(0):
        assert kfield.MEMORY_SHARE == 0 and _threads() == 0


def test_cap_with_unreadable_free_memory_solves_one_at_a_time(monkeypatch):
    monkeypatch.setattr(kfield, "free_memory", lambda: None)
    monkeypatch.setattr(kfield, "spare", lambda: 8)
    assert _threads() == kfield.UNKNOWN_MEMORY_THREADS == 2
    with side_by_side_cap(1e9):
        assert _threads() == 0
    assert _threads() == 2
    assert "one at a time" in " ".join(ac.cap_assumptions(AcOptions(max_side_by_side_gb=1.0)))


def test_cap_round_trips_in_the_project(tmp_path):
    p = Project()
    assert "max_side_by_side_gb" not in p.to_dict().get("ac", {})
    for gb in (0.0, 1.5):
        p.ac = AcOptions(max_side_by_side_gb=gb)
        path = p.save(tmp_path / "c.coppernicus.yml")
        assert Project.load(path).ac.max_side_by_side_gb == gb
    p.ac = AcOptions(max_side_by_side_gb=None)
    assert "ac" not in p.to_dict() or "max_side_by_side_gb" not in p.to_dict()["ac"]
    assert cap_bytes_of(AcOptions(max_side_by_side_gb=2.0)) == 2e9 and cap_bytes_of(AcOptions()) is None


@pytest.mark.parametrize("bad", [-1, "lots", True, float("nan"), float("inf")])
def test_negative_cap_refused(bad):
    with pytest.raises(ValueError, match="max_side_by_side_gb"):
        Project.from_dict({"ac": {"max_side_by_side_gb": bad}})


def test_same_impedance_with_and_without_cap(monkeypatch):
    project = Project.load(EXAMPLES / "pdn.coppernicus.yml")
    board = Board.open(project.board_path())
    base = vars(project.ac)
    threads, real = {}, kfield.threads
    current = []

    def spy(*args):
        threads.setdefault(current[0], []).append(real(*args))
        return threads[current[0]][-1]
    monkeypatch.setattr(kfield, "threads", spy)
    z = {}
    for gb in (None, 0.0, 1.0):
        current[:] = [gb]
        project.ac = AcOptions(**{**base, "field_points_per_decade": 4, "max_side_by_side_gb": gb})
        res = solve_ac_rail(board, project, "+3V3")
        z[gb] = [np.asarray(p.z_ohm) for p in res.probes]
        assert any("max_side_by_side_gb" in line for line in res.assumptions) == (gb is not None)
    for gb in (0.0, 1.0):
        for a, b in zip(z[None], z[gb]):
            np.testing.assert_allclose(np.abs(b), np.abs(a), rtol=1e-9)
    assert threads[0.0] == [0]                       # one at a time under a cap of 0
    assert kfield.MEMORY_SHARE == ac.MEMORY_SHARE_KIPI


def test_estimate_text_names_the_cap():
    base = ram_estimate(1e5, 16e9, 8e9)
    assert "your cap" not in base.text
    capped = ram_estimate(1e5, 16e9, 8e9, cap_bytes=1e9)
    assert "up to 1 GB more here (your cap)" in capped.text and capped.threads_bytes == 1e9
    big = ram_estimate(1e5, 16e9, 8e9, cap_bytes=50e9)
    assert big.threads_bytes == base.threads_bytes
    assert "your cap is above it" in big.text and "(your cap)" not in big.text
    zero = ram_estimate(1e5, 16e9, 8e9, cap_bytes=0)
    assert "one frequency at a time (your cap of 0)" in zero.text


def test_estimate_text_with_unreadable_free_memory_says_one_at_a_time():
    est = ram_estimate(1e5, 16e9, None, cap_bytes=1e9)
    assert est.threads_bytes == 0.0
    assert "one frequency at a time" in est.text and "free memory cannot be read" in est.text
    assert "more here" not in est.text


def test_uncapped_block_takes_the_cap_lock(free_8gb):
    # an uncapped solve must wait for a capped one, which has changed MEMORY_SHARE
    import threading
    seen = []
    with side_by_side_cap(1e9):
        def other():
            with side_by_side_cap(None):
                seen.append(kfield.MEMORY_SHARE)
        t = threading.Thread(target=other)
        t.start()
        t.join(0.3)
        assert t.is_alive() and not seen          # blocked while the capped block runs
    t.join(5)
    assert seen == [ac.MEMORY_SHARE_KIPI]


def test_cap_error_is_a_project_error_in_the_editor_check():
    from coppernicus.project import check_ac
    with pytest.raises(ProjectError, match="max_side_by_side_gb"):
        check_ac([], [], AcOptions(max_side_by_side_gb=-1.0))
