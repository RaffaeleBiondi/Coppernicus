"""The skin factors of an accuracy target's cells from a few cuts per layer situation (0.6.2):
coppernicus.engine.si.skin_situations and its use in the service's loss estimate and its estimate."""

import dataclasses
from types import SimpleNamespace

import pytest
import si_target_cases as C
import test_si_loss as TL
import test_si_sections_batch as TB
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


def _plan(n=8, quick=None):
    """``n`` cuts of one situation, the first the weakest reference, the last the closest copper, the fourth
    the longest; their 4h values 2600 1/m up in steps of 10 (or ``quick``)."""
    plan, cuts = K.SkinPlan(), [_cut(1.0 - 0.04 * i) for i in range(n)]
    for i, c in enumerate(cuts):
        plan.add(c, 10.0 if i == 3 else 1.0, 1.0)
    plan.read({c.key: ((2600.0 + 10.0 * i if quick is None else quick[i], 3e-7 - 1e-9 * i), None)
               for i, c in enumerate(cuts)})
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
    assert first == {cuts[0].key, cuts[3].key, cuts[7].key}
    assert len(plan.cuts) == 8 and len(plan.situations) == 1
    few, _ = _plan(K.FIRST_CUTS)
    assert len(few.first()) == K.FIRST_CUTS                                 # no more cuts than that: all


def _upper(s):
    return s.factor_per_m * (1.0 + s.error_pct / 100.0)


def test_a_cut_that_is_not_solved_keeps_its_own_4h_value():
    """It takes its situation's ratio, not another cut's S: with copper close to it, S stays large; its upper
    end is the largest of the solved ratios' ends plus their spread. A solved cut keeps its own factor."""
    plan, cuts = _plan(quick=[2000.0] * 5 + [4000.0] + [2000.0, 5000.0])
    solved = {cuts[0].key: (_skin(1900.0), None), cuts[3].key: (_skin(2000.0), None),
              cuts[7].key: (_skin(5000.0, 5.0), None)}                          # ratios 0.95, 1, 1
    got = plan.factors(solved)
    assert len(got) == 8 and all(got[k] is solved[k] for k in solved)
    tight, plain = got[cuts[5].key][0], got[cuts[4].key][0]
    assert tight.factor_per_m == 4000.0 and plain.factor_per_m == 2000.0 and tight.situation_cuts == 3
    assert _upper(tight) == pytest.approx(4000.0 * (1.05 + 0.05)) and tight.reliable
    small = plan.factors(solved, largest=False)[cuts[5].key][0]
    assert _upper(small) == pytest.approx(4000.0 * 0.95 * 1.02)
    assert sum(p.factor_per_m for p in tight.parts) == 0 and tight.levels_per_m == (4000.0,) * 3


def test_an_unreliable_or_failed_cut_reaches_the_cells_that_depend_on_it():
    """One solved cut not reliable: neither are the cuts that take its situation's ratio. A failed one leaves
    the others the ratio of those that worked; with none, or without a 4h value, the reason."""
    plan, cuts = _plan()
    solved = {cuts[0].key: (_skin(2600.0, reliable=False), None), cuts[3].key: (_skin(2600.0), None)}
    weak = plan.factors(solved)[cuts[5].key][0]
    assert not weak.reliable and weak.reasons == ("weak_truncation",)
    assert "layer situation" in weak.warnings[0]
    solved[cuts[0].key] = (None, "its solve failed")
    assert plan.factors(solved)[cuts[5].key][0] is not None
    assert plan.factors({cuts[0].key: (None, "its solve failed")})[cuts[5].key] == (None, "its solve failed")
    other = K.SkinPlan()
    other.add(cuts[0], 1.0, 1.0)
    other.read({cuts[0].key: (None, "no 4h value")})
    assert not other.first() and other.factors({}) == {cuts[0].key: (None, "no 4h value")}


def test_a_cell_covers_its_own_cuts():
    """A cell's value is its median piece's, its upper end the largest among its own cuts; one of them not
    reliable or missing, so is the cell."""
    f = {"a": (_skin(2500.0), None), "b": (_skin(2600.0), None), "c": (_skin(4000.0), None),
         "weak": (_skin(2500.0, reliable=False), None), "lost": (None, "its solve failed")}
    s, _ = K.cell_factor(["a", "b", "c"], "b", f)
    assert s.factor_per_m == 2600.0 and _upper(s) == pytest.approx(4000.0 * 1.02) and s.reliable
    assert K.cell_factor(["a", "b"], "b", f)[0] is f["b"][0]
    assert not K.cell_factor(["weak", "b"], "b", f)[0].reliable
    assert K.cell_factor(["lost", "b"], "b", f) == (None, "its solve failed")


def test_more_cuts_are_the_longest_left_up_to_the_bound():
    plan, cuts = _plan(20)
    solved = {c.key: (_skin(2600.0), None) for c in plan.first()}
    rounds = 0
    while (more := plan.more(solved)):
        assert len(more) <= K.FIRST_CUTS and not {c.key for c in more} & set(solved)
        solved.update({c.key: (_skin(2600.0), None) for c in more})
        rounds += 1
    assert len(solved) == K.MAX_CUTS and rounds == 3


def _channel(ex):
    sections = tuple(None if s.cut is None else X.cut_cross_section(s.cut).section
                     for s in ex.sections.sections)
    return SimpleNamespace(paths=[SimpleNamespace(net="SIG", extraction=ex, cross_sections=sections)])


def _stack(case):
    return TB._setup(case.make, case.net, case.ends, case.thick)[4]


@pytest.mark.parametrize("net", ["GND", "NB"])
def test_a_pinched_stretch_warns_as_the_full_level_does(tmp_path, net):
    """The review's board: a stretch between copper at 0.09 mm (GND), or 0.05 mm (a neighbour on one side),
    whose cell takes the Z0 calibration of another place. Its skin factor is its own cut's: at an edge where
    the full level's estimate is above the threshold by a hair, the target warns too, and its upper end is
    not below the full level's."""
    case = C.Case(lambda: C.pinch_board(0.09) if net == "GND" else C.pinch_board(0.05, (1.0,), "NB"))
    cache, st = X.ExtractionCache(tmp_path / "c"), X.ExtractorSettings(target_pct=5.0)
    stack = _stack(case)
    full = _channel(C.extract(case, cache))
    settings = X.ExtractorSettings()
    first = service._loss(full, stack, 1.3e-9, 20.0, settings, 1.0, cache, 1)[0]
    t_r = 1.3e-9 * 0.98 * first["lost_upper_pct"]
    a = service._loss(full, stack, t_r, 20.0, settings, 1.0, cache, 1)[0]
    ex = C.extract(case, cache, st, t_r_s=t_r)
    b = service._loss(_channel(ex), stack, t_r, 20.0, st, 1.0, cache, 1)[0]
    print(net, t_r, a["lost_upper_pct"], b["lost_upper_pct"], b["skin"])
    assert 1.0 < a["lost_upper_pct"] < 1.05 and a["warn"]
    assert b["warn"] and b["lost_upper_pct"] >= a["lost_upper_pct"]
    pinch = next(s for s in ex.segments if s.start_mm <= 26.0 <= s.end_mm)
    assert pinch.loss_cuts and (pinch.cut.key in {c.key for c in pinch.loss_cuts}
                                or pinch.cell.calibration.startswith("its situation"))


def test_the_channel_solves_more_only_near_the_threshold_and_is_never_quieter(tmp_path, monkeypatch):
    """A line whose cells have 5 cuts of one situation, its edge scanned: against every cut solved, the
    warning is never lost and the upper end never lower; the cuts beyond the first are solved only where
    the estimate is close to the threshold."""
    case = C.situation_cases()["holes_under"]
    cache = X.ExtractionCache(tmp_path / "c")
    st = X.ExtractorSettings(target_pct=5.0)
    ex = C.extract(case, cache, st, t_r_s=1e-9)
    stack, inputs = _stack(case), _channel(ex)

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
    solved, quick, full, coarse = [], [], X._skin_job, X._quick_skin_job
    monkeypatch.setattr(X, "_skin_job", lambda *a: solved.append(1) or full(*a))
    monkeypatch.setattr(X, "_quick_skin_job", lambda *a: quick.append(1) or coarse(*a))
    doc = TW._solve(path, sweep=["stackup_variants"], target_pct=5, workers=1)
    est = doc["estimate"]["extraction"]
    rows = {r["run"]: r["loss_solves_count"] for r in est["runs"]}
    assert rows["nominal"] > 0 and rows["variant low_k"] == 0
    assert est["total"]["loss_solves_count"] == rows["nominal"] == len(solved)
    assert est["total"]["loss_quick_solves_count"] == len(quick) > 0
    assert "skin factor(s) for the loss estimates" in est["text"]
    total = est["total"]                             # the calibration and the range, counted too
    assert total["calibration_reps_to_solve_count"] > 0
    assert total["total_to_solve_count"] <= total["total_to_solve_max_count"]
    assert "the cells' calibration: about" in est["text"]
    assert f"at most {total['total_to_solve_max_count']}, about" in est["text"]
    solved.clear()
    quick.clear()
    again = TW._solve(path, sweep=["stackup_variants"], target_pct=5, workers=1, out_dir=tmp_path / "again")
    assert not solved and not quick and again["estimate"]["extraction"]["total"]["loss_solves_count"] == 0


def test_a_solve_s_estimate_counts_the_skin_factors(tmp_path):
    """At a target: counted, in the time and in the sum; at the other levels, and in si extract: not there."""
    path = TT._edge_project(tmp_path, 2.4e-9, "p")
    said = []
    TW._solve(path, target_pct=5, out_dir=tmp_path / "a", said=lambda c, e: said.append(e))
    est = next(e["extraction"] for e in said if e["stage"] == "extraction")
    assert est["loss_solves_count"] >= est["loss_situation_count"] >= 1
    assert est["loss_worker_memory_bytes"] > 0
    assert est["total_to_solve_count"] == (est["cuts_to_solve"] + est["relevance_to_solve_count"]
                                           + est["range_solves_count"] + est["loss_quick_solves_count"]
                                           + est["loss_solves_count"] + est["calibration_4h_to_solve_count"]
                                           + est["calibration_reps_to_solve_count"]
                                           + est["window_growth_to_solve_count"])
    assert "skin factors" in est["text"]
    said.clear()
    TW._solve(path, out_dir=tmp_path / "b", said=lambda c, e: said.append(e))
    full = next(e["extraction"] for e in said if e["stage"] == "extraction")
    assert full["loss_solves_count"] == 0 and "skin" not in full["text"]


def test_the_skin_factors_processes_are_chosen_from_their_own_cuts(monkeypatch):
    """The memory rule is asked with these cuts' own memory (the line excited alone, on the mesh they are
    solved on) and the count before the extraction's cuts lowered it, as a default one: a given count is
    lowered here too."""
    _, cuts = _plan(4)
    asked, used = [], []

    class Asked(Exception):
        pass

    def rule(count, n, solve_bytes, *a):
        asked.append((int(count), count.given, n, solve_bytes))
        return 3, "", None

    def quick(todo, *a, workers, **k):
        used.append(workers)
        return {c.key: ((2600.0, 3e-7), None) for c in todo}

    def skins(todo, *a, workers, **k):
        used.append(workers)
        raise Asked
    monkeypatch.setattr(X, "quick_skin_factors", quick)
    monkeypatch.setattr(X, "skin_factors", skins)
    monkeypatch.setattr(service, "workers_for_memory", rule)
    e = SimpleNamespace(z_line_ohm=50.0)
    segments = [SimpleNamespace(start_mm=i, end_mm=i + 1, section=0, extraction=e, cut=c, cell=i,
                                loss_cuts=(c,))
                for i, c in enumerate(cuts)]
    inputs = SimpleNamespace(paths=[SimpleNamespace(net="SIG", cross_sections=[object()],
                                                    extraction=SimpleNamespace(segments=segments))])
    stack = SimpleNamespace(copper_resistivity_at=lambda t: 1.7e-8)
    st = X.ExtractorSettings(target_pct=5.0)
    with pytest.raises(Asked):
        service._loss(inputs, stack, 1e-9, 20.0, st, 1.0, None, 1, max_workers=5)
    assert used == [3, 3]
    assert asked == [(5, False, 4, max(skin_bytes(c, st.mesh, f) for c in cuts)) for f in (0.25, 1.0)]


def test_a_solver_process_that_dies_leaves_its_cuts_failed(tmp_path, monkeypatch):
    """The system taking a worker's memory does not lose the channel: the cuts left say so, none is stored."""
    from concurrent.futures.process import BrokenProcessPool

    def died(*a, **k):
        raise BrokenProcessPool("a worker died")
    cache, cut = X.ExtractionCache(tmp_path / "c"), _cut()
    with monkeypatch.context() as mp:
        mp.setattr(X._Runner, "map", died)
        skin, why = X.skin_factors([cut], cache=cache)[cut.key]
    assert skin is None and "a solver process died" in why
    assert X.skin_stored(cut, X.ExtractorSettings(), cache) == (False, False)
