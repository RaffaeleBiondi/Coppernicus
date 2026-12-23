"""The stated error of the coupling terms (0.7.0, engine/si/coupling_error.py) on a fast subset of the
campaign of tools/bench/si_coupling_error.py: stated >= true for every term of L and C, and for Kb and Kf."""

from __future__ import annotations

import itertools
import math
from dataclasses import replace
from functools import lru_cache

import numpy as np
import pytest
import si_coupling_cases as K
from scipy.constants import epsilon_0, mu_0
from si_refs import crosstalk

from coppernicus.engine.si import coupling_error as E
from coppernicus.engine.si import extract
from coppernicus.engine.si.xsection_accuracy import richardson

#: Ten small cuts of the campaign: every kind, 2 to 5 members, a mask, a pour, guards, floating copper
#: beside and between, unequal widths, etched sides. micro009 and micro042 were the hardest at quick.
CUTS = (1, 4, 7, 9, 15, 23, 28, 42, 110, 120)
MESHES = {n: K.LEVELS[n] for n in ("8h", "4h", "2h", "h", "h/2")}


@lru_cache(maxsize=None)
def _cut(i: int):
    spec = K.specs(i + 1)[i]
    return spec, K.solved_levels(K.section(spec), MESHES)


def _errors(i: int, level: str) -> E.MatrixErrors:
    spec, solves = _cut(i)
    return E.matrix_errors(*K.by_level(solves), level, K.features(spec, solves, level))


@pytest.mark.parametrize("i", CUTS)
@pytest.mark.parametrize("level", ["full", "quick"])
def test_every_stated_error_covers_the_true_one(i, level):
    got = _errors(i, level)
    assert got.error_reliable and got.reason == ""
    low = [t for t in K.compared(got, K.truth(_cut(i)[1])) if t[2] > t[1]]
    assert not low


@pytest.mark.parametrize("i", CUTS)
def test_super_quick_is_never_reliable(i):
    got = _errors(i, "super_quick")
    assert not got.error_reliable and got.reason == E.SUPER_QUICK


def test_the_subset_has_every_kind_of_cut():
    specs = [_cut(i)[0] for i in CUTS]
    assert {s.kind for s in specs} == set(K.KINDS)
    assert {len(s.widths_mm) for s in specs} == {2, 3, 4, 5}
    assert {"guard", ""} < {s.pour for s in specs} and {"beside", "between"} < {s.floating for s in specs}
    assert any(s.mask_mm for s in specs) and any(len(set(s.widths_mm)) > 1 for s in specs)


def test_a_mutual_term_that_crosses_zero_change_is_not_exact():
    """The term's own change between two meshes is zero here, its lines' changes are not."""
    fine, coarse = np.array([[100.0, -20.0], [-20.0, 100.0]]), np.array([[101.0, -20.0], [-20.0, 101.0]])
    features = E.CutFeatures(1.0, False, 0, 1, True, (0.0, 0.0), (0.0, 0.0))
    by = {"2h": fine * 1e-12, "4h": coarse * 1e-12}
    got = E.matrix_errors(by, by, "quick", features)
    assert got.c_error_f_per_m[0, 0] == pytest.approx(extract.QUICK_FACTOR * 1e-12, rel=1e-6, abs=0.0)
    assert got.c_error_f_per_m[0, 1] == pytest.approx(0.2 * extract.QUICK_FACTOR * 1e-12, rel=1e-6, abs=0.0)


def test_full_gives_the_extraction_s_own_values():
    spec, solves = _cut(CUTS[0])
    c, c0 = K.by_level(solves)
    want, _ = richardson([0.5 * (c[n] + c[n].T) for n in ("4h", "2h", "h")])
    want0, _ = richardson([0.5 * (c0[n] + c0[n].T) for n in ("4h", "2h", "h")])
    got = _errors(CUTS[0], "full")
    np.testing.assert_allclose(got.c_f_per_m, want, rtol=1e-12)
    np.testing.assert_allclose(got.l_h_per_m, K.inductance(want0), rtol=1e-9)
    np.testing.assert_allclose(_errors(CUTS[0], "quick").c_f_per_m, 0.5 * (c["2h"] + c["2h"].T), rtol=1e-12)


def test_the_box_part_covers_the_box_and_is_not_far_above_it():
    """A microstrip, doubled boxes against the formula, on L (the vacuum field reaches furthest)."""
    spec = K.Spec("box", "microstrip", (0.2, 0.2), (0.3,), 0.2)
    solves = K.solved_levels(K.section(spec), {"2h": 0.5, "4h": 0.25, "h": 1.0}, boxes=2)
    ell = {n: K.inductance(np.array(s["c0"])) for n, s in solves.items()}
    moved = np.abs(ell["box2"] - ell["h"] + 4.0 / 3.0 * (ell["box4"] - ell["box2"]))
    by, f = K.by_level(solves), K.features(spec, solves, "full")
    bare = replace(f, c_box_f_per_m=(0.0, 0.0), c0_box_f_per_m=(0.0, 0.0))
    part = (E.matrix_errors(*by, "full", f).l_error_h_per_m
            - E.matrix_errors(*by, "full", bare).l_error_h_per_m)
    assert np.all(part >= moved)
    assert np.all(part <= 1.5 * moved)


@pytest.mark.parametrize("plane, slot", [("slot", 1.0), ("none", 0.0), ("edge", -0.1)])
def test_a_member_without_a_facing_plane_is_not_reliable(plane, slot):
    spec = K.Spec("x", "microstrip", (0.2, 0.2), (0.3,), 0.2, pour="both", plane=plane, slot_mm=slot)
    features = E.cut_features(K.section(spec), (0.0, 0.0), (0.0, 0.0))
    assert not features.facing_plane
    spec_2, solves = _cut(CUTS[0])
    n = len(spec_2.widths_mm)
    got = E.matrix_errors(*K.by_level(solves), "full",
                          replace(features, c_box_f_per_m=(0.0,) * n, c0_box_f_per_m=(0.0,) * n))
    assert not got.error_reliable and got.reason == E.NO_PLANE


def test_a_slot_beside_the_members_or_a_plane_above_keeps_the_error_reliable():
    beside = K.Spec("x", "microstrip", (0.2, 0.2), (0.6,), 0.2, plane="slot", slot_mm=0.4)
    above = K.Spec("x", "stripline", (0.2, 0.2), (0.3,), 0.2, 0.2, plane="none")
    for spec in (beside, above):
        assert E.cut_features(K.section(spec), (0.0, 0.0), (0.0, 0.0)).facing_plane


def test_features_of_a_cut():
    spec = K.Spec("x", "microstrip", (0.2, 0.1), (0.15,), 0.2, mask_mm=0.02, floating="beside")
    f = E.cut_features(K.section(spec), (1e-12, 2e-12), (3e-12, 4e-12))
    assert f.gap_over_width == pytest.approx(1.5)
    assert (f.mask, f.floating, f.layers) == (True, 1, 1)
    assert f.c_box_f_per_m == (1e-12, 2e-12) and f.c0_box_f_per_m == (3e-12, 4e-12)
    broad = K.section(K.Spec("x", "broadside", (0.2, 0.2), (0.3,), 0.2, 0.2, 0.1))
    f = E.cut_features(broad, (0.0, 0.0), (0.0, 0.0))
    assert f.layers == 2 and f.gap_over_width == pytest.approx(0.5)


def _plain(change=(1.01, 1.03), **more):
    c = np.array([[100.0, -5.0], [-5.0, 100.0]]) * 1e-12
    by = {"h": c, "2h": change[0] * c, "4h": change[1] * c}
    return by, E.CutFeatures(1.0, False, 0, 1, True, (0.0, 0.0), (0.0, 0.0), **more)


@pytest.mark.parametrize("level, change", [("full", (1.01, 1.015)), ("full", (0.99, 1.03)),
                                           ("full", (1.0, 1.0)), ("quick", (1.03, 1.01)),
                                           ("quick", (1.0, 1.0))])
def test_levels_that_do_not_converge_are_not_reliable(level, change):
    by, features = _plain(change)
    got = E.matrix_errors(by, by, level, features)
    assert not got.error_reliable and E.NOT_CONVERGED in got.reason


def test_a_mesh_that_does_not_refine_or_a_near_box_is_not_reliable():
    by, features = _plain(field_edge_ratio=0.5)
    assert E.matrix_errors(by, by, "full", features).error_reliable
    got = E.matrix_errors(by, by, "full", replace(features, field_edge_ratio=0.8))
    assert not got.error_reliable and got.reason == E.NOT_REFINED
    got = E.matrix_errors(by, by, "full", replace(features, c0_box_f_per_m=(3e-11, 0.0)))
    assert not got.error_reliable and got.reason == E.NEAR_BOX


def test_wrong_input_is_refused_by_name():
    by, features = _plain()
    with pytest.raises(ValueError, match="level must be one of"):
        E.matrix_errors(by, by, "fast", features)
    with pytest.raises(ValueError, match="8h missing"):
        E.matrix_errors(by, by, "super_quick", features)
    with pytest.raises(ValueError, match="3 x 3"):
        E.matrix_errors(by, by, "full", replace(features, c_box_f_per_m=(0.0,) * 3))


def test_coupling_terms_match_the_reference_formulas():
    c = np.array([[100.0, -9.0], [-9.0, 100.0]]) * 1e-12
    ell = np.array([[3.2, 0.5], [0.5, 3.2]]) * 1e-7
    zero = np.zeros((2, 2))
    got = E.coupling_terms(ell, c, 1, 0, zero, zero)
    assert got.kb == pytest.approx(crosstalk.backward_coefficient(ell, c), rel=1e-12)
    assert got.kf_s_per_m == pytest.approx(crosstalk.forward_coefficient_s_per_m(ell, c), rel=1e-12, abs=0.0)
    assert got.kb_error == 0.0 and got.kf_error_s_per_m == 0.0
    assert got.speed_m_per_s == pytest.approx(1.0 / math.sqrt(3.2e-7 * 1e-10))
    assert E.coupling_terms(ell, c, 1, 0, ell, zero).kb_error == math.inf


def test_coupling_errors_hold_for_every_corner_of_the_terms_errors():
    c = np.array([[120.0, -9.0], [-9.0, 90.0]]) * 1e-12
    ell = mu_0 * epsilon_0 * 4.0 * np.linalg.inv(c)
    dl, dc = 0.02 * np.abs(ell), 0.03 * np.abs(c)
    zero = np.zeros((2, 2))
    got = E.coupling_terms(ell, c, 0, 1, dl, dc)
    worst_kb = worst_kf = 0.0
    for a, b, d, e in itertools.product((-1.0, 0.0, 1.0), repeat=4):
        moved_l = ell + dl * np.array([[a, b], [b, a]])
        moved_c = c + dc * np.array([[d, e], [e, d]])
        k = E.coupling_terms(moved_l, moved_c, 0, 1, zero, zero)
        worst_kb = max(worst_kb, abs(k.kb - got.kb))
        worst_kf = max(worst_kf, abs(k.kf_s_per_m - got.kf_s_per_m))
    assert worst_kb <= got.kb_error <= 1.1 * worst_kb
    assert worst_kf <= got.kf_error_s_per_m <= 1.2 * worst_kf


def _synthetic(er: float, n: int = 3, gaps=(-20.0, -4.0)):
    """n lines over two meshes ("2h", "4h"), C = er C0."""
    def c0(scale):
        off = {1: gaps[0], 2: gaps[1]}
        return 1e-12 * np.array([[(100.0 + 7 * i) * scale if i == j else off[abs(i - j)] * scale ** 2
                                  for j in range(n)] for i in range(n)])
    by0 = {"2h": c0(1.0), "4h": c0(1.02)}
    features = E.CutFeatures(1.0, False, 0, 1, True, (0.0,) * n, (0.0,) * n)
    return {k: er * m for k, m in by0.items()}, by0, features


def test_two_lines_in_one_dielectric_have_no_kf_error():
    """L C = mu eps I at every mesh level: the errors of Cm and Lm cancel, unequal lines too."""
    c, c0, features = _synthetic(4.3, 2)
    got = E.matrix_errors(c, c0, "quick", features)
    slow = np.sqrt(np.diag(got.l_h_per_m) * np.diag(got.c_f_per_m))
    assert 0 < got.kf_error_s_per_m[0, 1] <= 2 * E.KF_ROUNDING * slow.max()
    assert abs(E.kf_matrix(got.l_h_per_m, got.c_f_per_m)[0, 1]) <= got.kf_error_s_per_m[0, 1]
    mixed = {k: m * np.array([[1.0, 0.98], [0.98, 1.0]]) for k, m in c.items()}
    other = E.matrix_errors(mixed, c0, "quick", features)
    independent = E._kf_independent(other.l_h_per_m, other.c_f_per_m, other.l_error_h_per_m,
                                    other.c_error_f_per_m)
    assert other.kf_error_s_per_m[0, 1] >= E.KF_SHARE * independent[0, 1] > 1e4 * got.kf_error_s_per_m[0, 1]


def test_kf_error_from_c_alone_is_the_worst_corner_of_c_s_errors():
    c, c0, _ = _synthetic(4.3)
    c, ell = c["2h"], E._inductance(c0["2h"])
    dc = 1e-4 * np.abs(c)
    stated, worst = E._kf_from_c(ell, c, dc), np.zeros((3, 3))
    pairs = [(i, j) for i in range(3) for j in range(i, 3)]
    for signs in itertools.product((-1.0, 1.0), repeat=len(pairs)):
        d = np.zeros((3, 3))
        for (i, j), s in zip(pairs, signs):
            d[i, j] = d[j, i] = s * dc[i, j]
        moved = E.kf_matrix(E._inductance((c + d) / 4.3), c + d)
        worst = np.maximum(worst, np.abs(moved - E.kf_matrix(ell, c)))
    off = ~np.eye(3, dtype=bool)
    assert worst[off] == pytest.approx(stated[off], rel=0.01, abs=0.0)


@pytest.mark.parametrize("i", CUTS)
@pytest.mark.parametrize("level", ["full", "quick"])
def test_the_kf_error_is_never_above_the_independent_one(i, level):
    got = _errors(i, level)
    most = E._kf_independent(got.l_h_per_m, got.c_f_per_m, got.l_error_h_per_m, got.c_error_f_per_m)
    assert np.all(got.kf_error_s_per_m <= most * (1 + 1e-6)) and np.all(np.diag(got.kf_error_s_per_m) == 0)
