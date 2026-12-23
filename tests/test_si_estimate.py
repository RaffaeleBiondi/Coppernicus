# SPDX-License-Identifier: GPL-3.0-or-later
"""The extraction estimate at the accuracy target counts every solve the run then makes: the 8h profile,
the relevance-distance cuts and the cells' calibration (4h solves and quick representatives)."""

from __future__ import annotations

from pathlib import Path

import pytest
import si_target_cases as C
import test_si_service as T

from coppernicus.engine import meshing
from coppernicus.engine import synthetic as S
from coppernicus.service import ibis
from coppernicus.service import si as service

pytestmark = pytest.mark.skipif("rust" not in meshing.available(), reason="needs the rust mesher")


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))


def _solves(counts):
    """The cuts a run solved: the relevance distance's, the 8h and 4h coarse solves and the quick ones."""
    return sum(counts.get(k, 0) for k in ("d_rel_solves", "coarse_solves", "solves"))


def _made(channel):
    """Every solve the run made for the channel: cuts, probes and material ranges."""
    return (_solves(channel["counts"]) + channel["counts"].get("probes", 0)
            + sum(v["counts"].get("solves", 0) for r in channel.get("material_ranges") or []
                  for v in r.values() if isinstance(v, dict) and "counts" in v))


def _check(path, out, **kw):
    """The estimate at the target, the run, and the estimate's range around what it made."""
    (est,) = service.si_extract_estimate(path, target_pct=5, **kw)["channels"]
    about, most = est["total_to_solve_count"], est["total_to_solve_max_count"]
    assert about == sum(est[key] for key in (
        "cuts_to_solve", "window_growth_to_solve_count", "relevance_to_solve_count",
        "calibration_4h_to_solve_count", "calibration_reps_to_solve_count", "range_solves_count"))
    assert f"about {about} solve(s), at most {most}" in est["text"]
    assert est["time_max_s"] - est["time_s"] == pytest.approx((most - about) * service.SECONDS_PER_CUT)
    doc = service.si_extract(path, target_pct=5, out_dir=out, workers=1, **kw)
    made = _made(doc["channels"][0])
    assert made <= most
    return est, made


@pytest.mark.parametrize("board", [S.microstrip_board, S.neighbour_board], ids=["line", "neighbour"])
def test_the_estimate_at_the_target_counts_the_calibration_s_solves(tmp_path, board):
    path = T._project(tmp_path, [T._line_channel()], board=board)
    est, made = _check(path, tmp_path / "out", material_ranges=False)
    reps = est["calibration_reps_to_solve_count"]
    assert reps >= 1 and est["window_growth_to_solve_count"] == 0
    assert made <= est["total_to_solve_count"] <= made + reps
    assert est["worker_memory_bytes"] > 0
    (again,) = service.si_extract_estimate(path, target_pct=5, material_ranges=False)["channels"]
    assert again["cuts_to_solve"] == 0 and again["total_to_solve_count"] <= reps
    (quick,) = service.si_extract_estimate(path, quick=True, material_ranges=False)["channels"]
    assert quick["calibration_reps_to_solve_count"] == quick["calibration_4h_to_solve_count"] == 0
    assert quick["total_to_solve_max_count"] is None and quick["time_max_s"] is None


@pytest.mark.parametrize("ranges", [False, True], ids=["cuts", "with-material-ranges"])
def test_a_window_that_grows_is_inside_the_estimate_s_range(tmp_path, ranges):
    """The accuracy target's weak-reference board: the windows grow and the pieces multiply."""
    channel = T._line_channel()
    channel["reference_nets"] = {layer: [{"net": "GND", "confirmed": True}] for layer in ("F.Cu", "In1.Cu")}
    path = T._project(tmp_path, [channel], board=C.weak_reference_board)
    est, made = _check(path, tmp_path / "out", material_ranges=ranges)
    assert est["window_growth_to_solve_count"] > 0
    print("weak", est["total_to_solve_count"], made, est["total_to_solve_max_count"])
    # the profile splits the grown, non-uniform section: only the upper figure holds that
    assert est["total_to_solve_count"] < made <= est["total_to_solve_max_count"]


@pytest.mark.parametrize("name", ["si-line", "si-tight", "si-relaxed", "si-ibis"])
def test_the_examples_lie_inside_the_estimate_s_range(tmp_path, name, monkeypatch):
    folder = Path(__file__).resolve().parents[1] / "examples" / "si"
    project = folder / f"{name}.coppernicus.yml"
    if name == "si-ibis":
        monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path / "ibis"))
        ibis.import_ibis(folder / "synthetic_io33.ibs")
    ests = service.si_extract_estimate(project, target_pct=5)["channels"]
    doc = service.si_extract(project, target_pct=5, out_dir=tmp_path / "out", workers=1)
    for est, channel in zip(ests, doc["channels"]):
        made = _made(channel)
        print(name, est["channel"], est["total_to_solve_count"], made, est["total_to_solve_max_count"])
        assert made <= est["total_to_solve_max_count"]
        assert made <= 1.5 * est["total_to_solve_count"]
