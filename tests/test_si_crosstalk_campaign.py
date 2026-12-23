"""A small part of the crosstalk campaign (``tests/si_refs/crosstalk_campaign.py``, whose own run takes some
minutes): what a verdict adds up holds the exact noise of all lines together, and where it does not, the
ranking says so."""

import math

import numpy as np
import pytest
from si_refs import crosstalk_campaign as Q
from test_si_crosstalk import MU0_EPS0, THREE_C, THREE_C0, _solved_peaks

from coppernicus.engine import meshing
from coppernicus.engine.si import extract as X

needs_rust = pytest.mark.skipif("rust" not in meshing.available(),
                                reason="the rust mesher (coppermesh) is not installed")


@pytest.fixture(scope="module")
def cache(tmp_path_factory):
    return X.ExtractionCache(tmp_path_factory.mktemp("campaign"))


@pytest.mark.parametrize("length_m, rise_s", [(0.03, 0.6e-9), (0.15, 0.3e-9)])
def test_the_exact_responses_are_the_transient_engine_s(length_m, rise_s):
    """Two independent ways: modes over frequency here, delays in time there; the line cut in two parts."""
    ell = MU0_EPS0 * np.linalg.inv(THREE_C0)
    z = np.sqrt(np.diag(ell) / np.diag(THREE_C))
    near, far = Q.exact_responses([Q.Row(length_m / 2, ell, THREE_C)] * 2, z, z, rise_s)
    for j in (1, 2):
        want = _solved_peaks(ell, THREE_C, length_m, rise_s, j)
        for got, peak in zip((near, far), want):
            assert 2.0 * np.abs(got[:, j]).max() == pytest.approx(abs(peak), rel=0.01)      # half is launched


def test_an_open_line_behind_a_low_ohmic_driver_rings_as_the_bounce_diagram_says():
    ell, c = np.array([[300e-9]]), np.array([[120e-12]])            # 50 ohm, 6 ns/m
    near, far = Q.exact_responses([Q.Row(0.1, ell, c)], [10.0], [math.inf], 0.2e-9)
    assert far.max() == pytest.approx(2 * 50 / 60, rel=1e-3)        # twice the launched wave
    assert abs(far[0, 0]) < 1e-3 and near.max() > 1.0


def _named(cases, *words):
    return next(c for c in cases if all(w in c.name for w in words))


@needs_rust
@pytest.mark.parametrize("words", [
    ("microstrip 12 lines, gap 0.2, w 0.35/0.12, 150 mm, 2 ns, 10",),
    ("microstrip 24 lines, gap 0.2, w 0.2, 20 mm, 0.2 ns, matched",),
    ("stripline 12 lines, gap 0.15, w 0.2, 50 mm, 1 ns, 25",)])
def test_the_judgement_of_a_bus_holds_every_line_at_once(cache, words):
    o = Q.judged(_named(Q.buses(), *words), cache)
    print(Q.table([o]))
    assert sum(a.state == "simulated" for a in o.ranking.items) == 4 and not o.hidden
    assert 0 < o.together_v <= o.any_v * (1 + 1e-9) and o.ratio < 1
    assert o.judged_v < 15 * o.truth_v
    assert all(a.elsewhere_mm == 0 for a in o.ranking.items)


@needs_rust
@pytest.mark.parametrize("layer", ["microstrip 6 lines", "stripline 12 lines"])
def test_a_line_in_between_that_is_a_member_or_that_hides_the_aggressors(cache, layer):
    for what in ("quiet member", "no channel", "no channel, quiet"):
        o = Q.judged(_named(Q.between(), f"middle {what}, {layer}", "20 mm, 0.2 ns, 10"), cache)
        print(Q.table([o]))
        assert o.ratio < 1
        assert bool(o.hidden) == (what != "quiet member") and (o.parts.hidden_v > 0) == bool(o.hidden)


@needs_rust
def test_noise_picked_up_away_from_the_victim_is_detected_and_held(cache):
    """The ranking cannot hold it, ``elsewhere_mm`` says that it can be there, and counting such a net once
    more (``elsewhere_v``) holds it."""
    for words in (("passed on by quiet lines", "microstrip, gap 0.1, 150 mm, 0.5 ns, 10"),
                  ("over 0.5 of the length, microstrip", "gap 0.1, 150 mm, 0.5 ns, 10")):
        o = Q.judged(_named(Q.gaps(), "picked up elsewhere", *words), cache)
        print(Q.table([o]))
        b = next(a for a in o.ranking.items if a.net == "B")
        assert o.bare_ratio > 1 > o.ratio and o.parts.elsewhere_v > 0
        assert b.elsewhere_mm > 70


@needs_rust
def test_copper_outside_the_window_and_a_chain_stay_under_the_judgement(cache):
    for words in (("outside a 2 mm window, quiet P0+M0,", "microstrip, gap 0.1, 100 mm, 0.3 ns, 10"),
                  ("chain over three parts, passed on", "microstrip, gap 0.1, 100 mm, 0.3 ns, 10"),
                  ("chain over three parts, passed on", "stripline, gap 0.1, 150 mm, 0.5 ns, 10")):
        o = Q.judged(_named(Q.gaps(), *words), cache)
        print(Q.table([o]))
        assert 0 < o.ratio < 1


@needs_rust
@pytest.mark.parametrize("words", [
    ("coupled from 0.1 to 0.9, microstrip 3 lines, 20 mm, 0.2 ns, 10",),
    ("coupled from 0.45 to 0.55, stripline 6 lines, 150 mm, 0.2 ns, matched",),     # NEXT saturates
    ("coupled from 0 to 0, microstrip 3 lines, 100 mm, 0.3 ns, 10",)])
def test_a_partly_coupled_solve_and_the_rest_s_estimate_hold_the_whole_line(cache, words):
    o = Q.judged(_named(Q.partly_covered(), *words), cache)
    print(Q.table([o]))
    assert o.parts.pads_vias_v > 0 and o.ratio < 1 and 1.0 <= o.ends_factor < 3.0
    assert o.parts.simulated_v < o.truth_v                      # the solve alone is not enough


@needs_rust
@pytest.mark.parametrize("name", ["In2.Cu", "B.Cu"])
def test_a_plane_several_gaps_away(cache, name):
    o = Q.judged(_named(Q.far_planes(), f"plane on {name}, 12 lines", "50 mm, 1 ns, 10"), cache)
    print(Q.table([o]))
    assert o.ratio < 1
