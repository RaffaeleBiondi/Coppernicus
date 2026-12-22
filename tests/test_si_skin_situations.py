"""The skin factors of an accuracy target's cells from a few cuts per layer situation (0.6.2):
coppernicus.engine.si.skin_situations and its use in the service's loss estimate and its estimate."""

import dataclasses
from types import SimpleNamespace

import pytest
import test_si_loss as TL
import test_si_sweep as TW
import test_si_target as TT

from coppernicus.engine.si import extract as X
from coppernicus.engine.si import skin_situations as K
from coppernicus.engine.si.loss import SkinFactor
from coppernicus.engine.si.solve_memory import skin_bytes
from coppernicus.service import si as service


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("cache")))


def _cut(shift=0.0, eps=None):
    """test_si_loss's microstrip cut with GND copper ``shift`` mm beside it, or another permittivity."""
    cut = TL._cut()
    if shift:
        s = cut.signal
        beside = dataclasses.replace(s, u0_mm=s.u1_mm + shift, u1_mm=s.u1_mm + shift + 0.2, net="GND",
                                     role="reference")
        cut = dataclasses.replace(cut, copper=cut.copper + (beside,))
    if eps:
        cut = dataclasses.replace(cut, dielectrics=tuple(dataclasses.replace(b, epsilon_r=eps)
                                                         for b in cut.dielectrics))
    return cut


def _skin(value, err=2.0, reliable=True):
    return SkinFactor(value, (value,) * 3, value, value, value, 1.33, "declared", None, 1.33, err, 0.0, 0.0,
                      reliable, () if reliable else ("weak_truncation",), (),
                      () if reliable else ("weak",))


def _plan(n=8, weight=1.0):
    """``n`` cuts of one situation, the first the weakest reference, the last the closest copper."""
    plan, cuts = K.SkinPlan(), [_cut(1.0 - 0.1 * i) for i in range(n)]
    for i, c in enumerate(cuts):
        plan.add(c, 3e-7 - 1e-9 * i, 10.0 if i == 3 else 1.0, weight)
    return plan, cuts


def test_the_vacuum_cut_does_not_depend_on_the_dielectric_values():
    """Two permittivities, one cut to solve, between the same board faces; another width is another one."""
    a, b = K.vacuum_cut(_cut(eps=3.6)), K.vacuum_cut(_cut(eps=4.4))
    assert a.key == b.key and _cut(eps=3.6).key != _cut(eps=4.4).key
    assert K.skin_situation(_cut(eps=3.6)) == K.skin_situation(_cut(0.5, eps=4.4))
    wide = dataclasses.replace(_cut(), signal=dataclasses.replace(_cut().signal, u0_mm=-0.2, u1_mm=0.2))
    assert K.skin_situation(wide) != K.skin_situation(_cut())
    before, after = (X._surfaces(c) for c in (_cut(), K.vacuum_cut(_cut())))
    assert before == after


def test_the_first_cuts_are_the_extremes_and_a_long_one():
    plan, cuts = _plan()
    first = {c.key for c in plan.first()}
    assert first == {cuts[0].key, cuts[3].key, cuts[7].key} and plan.cuts == 8 and len(plan.situations) == 1
    few, _ = _plan(K.FIRST_CUTS)
    assert len(few.first()) == K.FIRST_CUTS                                 # no more cuts than that: all


def test_an_unsolved_cell_is_covered_by_its_situation():
    """Its upper end is above every solved cut's, and a solved cut keeps its own factor; one unreliable cut
    makes the cells that take the situation's value unreliable; a failed one leaves the others' value."""
    plan, cuts = _plan()
    solved = {cuts[0].key: (_skin(2500.0), None), cuts[3].key: (_skin(2600.0), None),
              cuts[7].key: (_skin(2800.0, 5.0), None)}
    got = plan.factors(solved)
    assert len(got) == 8 and all(got[k] is solved[k] for k in solved)
    other = got[cuts[5].key][0]
    end = other.factor_per_m * (1.0 + other.error_pct / 100.0)
    assert other.factor_per_m == 2600.0 and other.reliable and other.situation_cuts == 3
    assert end == pytest.approx(2800.0 * 1.05 + (2800.0 - 2500.0))
    small = plan.factors(solved, largest=False)[cuts[5].key][0]
    assert small.factor_per_m * (1.0 + small.error_pct / 100.0) == pytest.approx(2500.0 * 1.02)
    solved[cuts[0].key] = (_skin(2500.0, reliable=False), None)
    weak = plan.factors(solved)[cuts[5].key][0]
    assert not weak.reliable and weak.reasons == ("weak_truncation",)
    assert "layer situation" in weak.warnings[0]
    solved[cuts[0].key] = (None, "its solve failed")
    assert plan.factors(solved)[cuts[5].key][0] is not None
    assert plan.factors({cuts[0].key: (None, "its solve failed")})[cuts[5].key] == (None, "its solve failed")


def test_more_cuts_are_the_longest_left_up_to_the_bound():
    plan, cuts = _plan(20)
    solved = {c.key: (_skin(2600.0), None) for c in plan.first()}
    rounds = 0
    while (more := plan.more(solved)):
        assert len(more) <= K.FIRST_CUTS and not {c.key for c in more} & set(solved)
        solved.update({c.key: (_skin(2600.0), None) for c in more})
        rounds += 1
    assert len(solved) == K.MAX_CUTS and rounds == 3


def test_the_channel_solves_more_only_near_the_threshold_and_is_never_quieter(tmp_path, monkeypatch):
    """A line whose cells have 5 cuts of one situation, its edge scanned: against every cut solved, the
    warning is never lost and the upper end never lower; the cuts beyond the first are solved only where
    the estimate is close to the threshold."""
    import si_target_cases as C
    import test_si_sections_batch as TB
    case = C.situation_cases()["holes_under"]
    cache = X.ExtractionCache(tmp_path / "c")
    st = X.ExtractorSettings(target_pct=5.0)
    ex = C.extract(case, cache, st, t_r_s=1e-9)
    stack = TB._setup(case.make, case.net, case.ends, case.thick)[4]
    sections = tuple(None if s.cut is None else X.cut_cross_section(s.cut).section
                     for s in ex.sections.sections)
    inputs = SimpleNamespace(paths=[SimpleNamespace(net="SIG", extraction=ex, cross_sections=sections)])

    def loss(t_r, cuts):
        with monkeypatch.context() as mp:
            if cuts is not None:
                mp.setattr(K, "FIRST_CUTS", cuts)
                mp.setattr(K, "MAX_CUTS", cuts)
            return service._loss(inputs, stack, t_r, 20.0, st, 1.0, cache, 1)[0]
    every = loss(1e-9, 10 ** 6)
    n = every["skin"]["cut_count"]
    assert every["skin"]["solved_cut_count"] == n > K.FIRST_CUTS
    limit = 1e-9 * every["lost_upper_pct"]              # about where the upper end meets the threshold
    solved = []
    for k in (0.3, 0.97, 0.99, 1.0, 1.01, 1.03, 3.0):
        a, b = loss(k * limit, 10 ** 6), loss(k * limit, None)
        assert b["lost_upper_pct"] >= a["lost_upper_pct"] * (1 - 1e-12) and b["warn"] >= a["warn"], k
        assert a["dielectric_lost_pct"] == b["dielectric_lost_pct"]
        solved.append(b["skin"]["solved_cut_count"])
    print(n, solved)
    assert solved[0] <= K.FIRST_CUTS and solved[-1] <= K.FIRST_CUTS and solved[0] < n


def test_a_dielectric_sweep_solves_its_skin_factors_once_and_the_estimate_says_so(tmp_path, monkeypatch):
    """Before the runs the estimate counts the loss estimate's skin factors once for the nominal and a
    variant that changes a permittivity only; the runs solve that many; after them none is left."""
    low_k = [v for v in TW.VARIANTS if v["name"] == "low_k"]
    channel = TW._line_channel()
    path = TW._project(tmp_path, [channel], extra={"si": {"channels": [channel], "stackup_variants": low_k}})
    solved, original = [], X._skin_job
    monkeypatch.setattr(X, "_skin_job", lambda *a: solved.append(1) or original(*a))
    doc = TW._solve(path, sweep=["stackup_variants"], target_pct=5, workers=1)
    est = doc["estimate"]["extraction"]
    rows = {r["run"]: r["loss_solves_count"] for r in est["runs"]}
    assert rows["nominal"] > 0 and rows["variant low_k"] == 0
    assert est["total"]["loss_solves_count"] == rows["nominal"] == len(solved)
    assert "skin factor(s) for the loss estimates" in est["text"]
    solved.clear()
    again = TW._solve(path, sweep=["stackup_variants"], target_pct=5, workers=1, out_dir=tmp_path / "again")
    assert not solved and again["estimate"]["extraction"]["total"]["loss_solves_count"] == 0


def test_a_solve_s_estimate_counts_the_skin_factors(tmp_path):
    """At a target: counted, in the time and in the sum; at the other levels, and in si extract: not there."""
    path = TT._edge_project(tmp_path, 2.4e-9, "p")
    said = []
    TW._solve(path, target_pct=5, out_dir=tmp_path / "a", said=lambda c, e: said.append(e))
    est = next(e["extraction"] for e in said if e["stage"] == "extraction")
    assert est["loss_solves_count"] >= est["loss_situation_count"] >= 1
    assert est["loss_worker_memory_bytes"] > 0
    assert est["total_to_solve_count"] == (est["cuts_to_solve"] + est["relevance_to_solve_count"]
                                           + est["range_solves_count"] + est["loss_solves_count"])
    assert "skin factors" in est["text"]
    said.clear()
    TW._solve(path, out_dir=tmp_path / "b", said=lambda c, e: said.append(e))
    full = next(e["extraction"] for e in said if e["stage"] == "extraction")
    assert full["loss_solves_count"] == 0 and "skin" not in full["text"]


def test_the_skin_factors_processes_are_chosen_from_their_own_cuts(monkeypatch):
    """The memory rule is asked with these cuts' own memory (the line excited alone) and the count before the
    extraction's cuts lowered it, as a default one: a given count is lowered here too."""
    _, cuts = _plan(4)
    asked, used = [], []

    class Asked(Exception):
        pass

    def rule(count, n, solve_bytes, *a):
        asked.append((int(count), count.given, n, solve_bytes))
        return 3, "", None

    def skins(todo, *a, workers, **k):
        used.append(workers)
        raise Asked
    monkeypatch.setattr(X, "skin_factors", skins)
    monkeypatch.setattr(service, "workers_for_memory", rule)
    e = SimpleNamespace(l_h_per_m={(0, 0): 3e-7}, z_line_ohm=50.0)
    segments = [SimpleNamespace(start_mm=i, end_mm=i + 1, section=0, extraction=e, cut=c, cell=i)
                for i, c in enumerate(cuts)]
    inputs = SimpleNamespace(paths=[SimpleNamespace(net="SIG", cross_sections=[object()],
                                                    extraction=SimpleNamespace(segments=segments))])
    stack = SimpleNamespace(copper_resistivity_at=lambda t: 1.7e-8)
    st = X.ExtractorSettings(target_pct=5.0)
    with pytest.raises(Asked):
        service._loss(inputs, stack, 1e-9, 20.0, st, 1.0, None, 1, max_workers=5)
    assert used == [3] and asked == [(5, False, 4, max(skin_bytes(c, st.mesh) for c in cuts))]
