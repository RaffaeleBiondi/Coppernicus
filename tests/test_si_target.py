"""SI accuracy target and speed (0.6.x Task 3.2): the build takes the service's extraction (no second pass),
the loss estimate from each segment's own extraction, the target level's rise-time cells and their stated
error. Synthetic boards only."""

from __future__ import annotations

import pytest
import test_si_service as T
from test_si_service_inmemory import _stripped

from coppernicus.engine import meshing
from coppernicus.engine import synthetic as S
from coppernicus.engine.si import build as B

pytestmark = pytest.mark.skipif("rust" not in meshing.available(), reason="needs the rust mesher")


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))


# ---------------------------------------------------------------- fix 3: no second extraction pass

@pytest.mark.parametrize("board,own", [(S.microstrip_board, 0), (S.stub_board, 1)],
                         ids=["line", "stub"])
def test_the_build_takes_the_service_s_extraction_and_the_document_is_the_same(board, own, tmp_path,
                                                                               monkeypatch):
    """si solve extracts each leg once: the build takes the service's extraction of every path it shares
    (an arm the service does not walk, the stub, is extracted by the build as before), and the document is
    the one of a build that extracts every path itself (warm cache on both sides)."""
    path = T._project(tmp_path, [T._line_channel()], board=board)
    T._solve(path, out_dir=tmp_path / "warm")                     # every cut in the cache
    calls = []
    original = B.extract_channel

    def counted(*a, **k):
        calls.append(a[2])
        return original(*a, **k)
    monkeypatch.setattr(B, "extract_channel", counted)
    reused = T._solve(path, out_dir=tmp_path / "reused")
    assert len(calls) == own
    monkeypatch.setattr(B, "extraction_key", lambda *a, **k: object())      # never found: a second pass
    calls.clear()
    again = T._solve(path, out_dir=tmp_path / "again")
    assert len(calls) == own + 1
    assert _stripped(reused) == _stripped(again)


# ---------------------------------------------------------------- fix 2: the loss estimate, cached and pooled

def test_the_loss_stand_in_is_the_in_place_re_extraction_s_numbers(tmp_path):
    """A merged segment whose extraction is another section's cut: its loss estimate takes the section's cut
    extracted at full accuracy through the cache (extract_cuts), read with the matrices' estimate, which
    gives the numbers the in-place re-extraction of the section's cross-section gave (field by field)."""
    import dataclasses

    import test_si_sections_batch as TB

    from coppernicus.engine.si import extract as X
    from coppernicus.engine.si import loss as LS
    from coppernicus.engine.si.xsection import ROLE_SIGNAL
    board, g, na, nb, materials = TB._setup(S.neighbour_board, "SIG", TB.U, None)
    cache = X.ExtractionCache(tmp_path / "cache")
    settings = X.ExtractorSettings(quick=True)
    ex = X.extract_channel(board, g, g.path(na, nb), TB.REFS, materials, settings=settings, cache=cache)
    found = 0
    for seg in ex.segments:
        cut = ex.sections.sections[seg.section].cut
        xs = X.cut_cross_section(cut, settings).section
        if tuple(seg.extraction.names) == tuple(c.name for c in xs.conductors if c.role == ROLE_SIGNAL):
            continue
        found += 1
        old = LS.loss_estimate(xs, materials, t_r_s=125e-12, temp_c=20.0, control=settings.control)
        e = X.extract_cuts([cut], X.full_level_settings(settings), cache=cache).extractions[cut.key]
        e = dataclasses.replace(e, estimate_pct=e.matrix_estimate_pct,
                                estimate_reliable=e.matrix_estimate_reliable)
        new = LS.loss_estimate(xs, materials, t_r_s=125e-12, temp_c=20.0, extraction=e)
        assert repr(new) == repr(old)
    assert found


def test_the_loss_estimate_never_re_extracts_in_place_and_a_rerun_solves_nothing(tmp_path, monkeypatch):
    """si solve (quick) on the board with a merged segment of another section's cut: no loss estimate
    extracts its section in place (every stand-in comes from extract_cuts, cached), and a second run reads
    every one from the cache (no solve)."""
    from coppernicus.engine.si import extract as X
    from coppernicus.engine.si import loss as LS
    original, batches = LS.loss_estimate, []

    def no_in_place(section, stackup, **kw):
        assert kw.get("extraction") is not None, "an in-place re-extraction"
        return original(section, stackup, **kw)
    monkeypatch.setattr(LS, "loss_estimate", no_in_place)
    extract_cuts = X.extract_cuts

    def counted(cuts, *a, **k):
        out = extract_cuts(cuts, *a, **k)
        batches.append(out.counts["solves"])
        return out
    monkeypatch.setattr(X, "extract_cuts", counted)
    ch = T._line_channel()
    ch["reference_nets"] = {name: [{"net": "GND", "confirmed": True}]
                            for name in (c.name for c in S.neighbour_board().stackup.copper)}
    path = T._project(tmp_path, [ch], board=S.neighbour_board)
    first = T._solve(path, quick=True, out_dir=tmp_path / "a")
    second = T._solve(path, quick=True, out_dir=tmp_path / "b")
    assert batches[0] >= 1 and batches[1] == 0
    assert first["channels"][0]["loss"] == second["channels"][0]["loss"]
