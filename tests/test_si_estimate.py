# SPDX-License-Identifier: GPL-3.0-or-later
"""The extraction estimate at the accuracy target counts every solve the run then makes: the 8h profile,
the relevance-distance cuts and the cells' calibration (4h solves and quick representatives)."""

from __future__ import annotations

import pytest
import test_si_service as T

from coppernicus.engine import meshing
from coppernicus.engine import synthetic as S
from coppernicus.service import si as service

pytestmark = pytest.mark.skipif("rust" not in meshing.available(), reason="needs the rust mesher")


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))


def _solves(counts):
    """The cuts a run solved: the relevance distance's, the 8h and 4h coarse solves and the quick ones."""
    return sum(counts.get(k, 0) for k in ("d_rel_solves", "coarse_solves", "solves"))


@pytest.mark.parametrize("board", [S.microstrip_board, S.neighbour_board], ids=["line", "neighbour"])
def test_the_estimate_at_the_target_counts_the_calibration_s_solves(tmp_path, board):
    path = T._project(tmp_path, [T._line_channel()], board=board)
    (est,) = service.si_extract_estimate(path, target_pct=5, material_ranges=False)["channels"]
    reps = est["calibration_reps_to_solve_count"]
    assert reps >= 1
    assert est["total_to_solve_count"] == (est["cuts_to_solve"] + est["relevance_to_solve_count"]
                                           + est["calibration_4h_to_solve_count"] + reps)
    assert f"at most {reps} quick representative" in est["text"] and "upper" in est["text"]
    assert est["worker_memory_bytes"] > 0
    doc = service.si_extract(path, target_pct=5, out_dir=tmp_path / "out", material_ranges=False, workers=1)
    made = _solves(doc["channels"][0]["counts"])
    assert made <= est["total_to_solve_count"] <= made + reps
    (again,) = service.si_extract_estimate(path, target_pct=5, material_ranges=False)["channels"]
    assert again["cuts_to_solve"] == 0 and again["total_to_solve_count"] <= reps
    (quick,) = service.si_extract_estimate(path, quick=True, material_ranges=False)["channels"]
    assert quick["calibration_reps_to_solve_count"] == quick["calibration_4h_to_solve_count"] == 0
