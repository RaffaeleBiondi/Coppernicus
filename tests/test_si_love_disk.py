"""Self-test of the oracle ``si_refs.love_disk`` (Love 1949, exact disk capacitor): converged in
its node count, and right at both ends of a/h. Kirchhoff's asymptote (Kirchhoff 1877, disk with
its image) is written out here, independently of the module under test.
"""

import math

import pytest
from si_refs.love_disk import EPS0_F_PER_M, disk_over_plane_c_f, love_pair, nodes_for


def _c_over_eps_h(a_over_h):
    """The oracle's C/(eps h) for a disk of radius a_over_h * h, h = 1 mm."""
    return disk_over_plane_c_f(a_over_h, 1.0, 1.0) / (EPS0_F_PER_M * 1e-3)


def test_converged_in_node_count():
    for kappa in (0.02, 0.2, 1.0, 20.0):
        n = nodes_for(kappa)
        assert love_pair(kappa, n) == pytest.approx(love_pair(kappa, 2 * n), rel=1e-9, abs=0.0)


def test_small_disk_far_from_plane_is_isolated_disk():
    """a/h -> 0: the isolated disk 8 eps a, with the image's correction 8 eps a / (1 - a/(pi h))
    (the image disk's potential Q/(4 pi eps 2h) at the disk)."""
    assert _c_over_eps_h(0.001) / (8 * 0.001) == pytest.approx(1.0, abs=1e-3)
    for a_over_h in (0.01, 0.04):
        assert _c_over_eps_h(a_over_h) == pytest.approx(8 * a_over_h / (1 - a_over_h / math.pi), rel=1e-5,
                                                        abs=0.0)


def test_large_disk_tends_to_plate_plus_kirchhoff_fringe():
    """a/h -> infinity: C / (eps pi a^2/h) -> 1, and the fringing excess C - eps pi a^2/h tends
    to Kirchhoff's edge term 2 eps a (ln(pi a/2h) + ln 16 - 1), from above (monotonically here)."""
    ratios, fringe = [], []
    for a_over_h in (10.0, 30.0, 100.0):
        c = _c_over_eps_h(a_over_h)
        plate = math.pi * a_over_h ** 2
        kirchhoff = 2 * a_over_h * (math.log(math.pi * a_over_h / 2) + math.log(16) - 1)
        ratios.append(c / plate)
        fringe.append((c - plate) / kirchhoff)
    assert ratios[0] > ratios[1] > ratios[2] > 1.0 and ratios[2] < 1.05
    assert fringe[0] > fringe[1] > fringe[2] > 1.0 and fringe[2] < 1.02
