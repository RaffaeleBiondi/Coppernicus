"""Aggressor search and ranking (``coppernicus.engine.si.crosstalk``): the pure estimates against the
weak-coupling oracle (``tests/si_refs/crosstalk.py``) and against the coupled-line engine, then the search on
synthetic boards (F.Cu lines over a GND plane, the 0.2 mm dielectrics of ``syn.si_stackup``)."""

import dataclasses
import math
import time

import numpy as np
import pytest
import shapely
from shapely.geometry import box
from si_refs import crosstalk as ref
from test_si_coupled import _exact_ends

from coppernicus.engine import meshing
from coppernicus.engine import synthetic as syn
from coppernicus.engine.si import coupled
from coppernicus.engine.si import crosstalk as K
from coppernicus.engine.si import extract as X
from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.circuit import MTL, Circuit, Resistor, Step, VoltageSource
from coppernicus.engine.si.coupled import coupled_geometry
from coppernicus.engine.si.crosstalk import coupled_lengths
from coppernicus.engine.si.sections import PathCutter, _arc_of
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.solve import Cancelled
from coppernicus.engine.synthetic import IN1, IN2, B, F, SyntheticBoard

needs_rust = pytest.mark.skipif("rust" not in meshing.available(),
                                reason="the rust mesher (coppermesh) is not installed")
MU0_EPS0 = 1.0 / 299_792_458.0 ** 2
L_PAIR = np.array([[300e-9, 18e-9], [18e-9, 300e-9]])               # kL 0.06
C_PAIR = np.array([[120e-12, -4.8e-12], [-4.8e-12, 120e-12]])       # kC 0.04: the microstrip sign, Kf < 0
DRIVE = K.Drive(3.3, 0.5e-9, "test", False)
WIDTH = 0.2


def _stretch(a, b, l_h, c_f):
    v = 1.0 / math.sqrt(l_h[0, 0] * c_f[0, 0])
    return K.Stretch(a, b, ref.backward_coefficient(l_h, c_f), ref.forward_coefficient_s_per_m(l_h, c_f), v)


# ---- the pure estimate ------------------------------------------------------------------------------------


@pytest.mark.parametrize("length_mm", [10.0, 35.0, 100.0, 400.0])       # saturated from 41.7 mm on
def test_a_uniform_pair_gives_the_oracle_s_next_and_fext(length_mm):
    s = [_stretch(5.0, 5.0 + length_mm, L_PAIR, C_PAIR)]
    kw = dict(length_m=length_mm / 1e3, rise_s=DRIVE.rise_s, v_aggressor_v=DRIVE.swing_v)
    assert K.next_peak_v(s, DRIVE) == pytest.approx(ref.next_peak_v(L_PAIR, C_PAIR, **kw), rel=1e-6)
    assert K.fext_peak_v(s, DRIVE) == pytest.approx(ref.fext_peak_v(L_PAIR, C_PAIR, **kw), rel=1e-6)
    assert K.fext_peak_v(s, DRIVE) < 0
    q = length_mm / 4
    parts = [_stretch(5.0 + a * q, 5.0 + (a + 1) * q, L_PAIR, C_PAIR) for a in range(4)]
    assert K.next_peak_v(parts, DRIVE) == pytest.approx(K.next_peak_v(s, DRIVE), rel=1e-9)
    assert K.fext_peak_v(parts, DRIVE) == pytest.approx(K.fext_peak_v(s, DRIVE), rel=1e-9)


def test_opposite_signs_of_kf_cancel_in_fext_and_not_in_next():
    v = 1.6e8
    one, two = K.Stretch(0.0, 10.0, 0.02, -2e-10, v), K.Stretch(10.0, 20.0, 0.02, 2e-10, v)
    assert K.fext_peak_v([one, two], DRIVE) == pytest.approx(0.0, abs=1e-15)
    assert abs(K.fext_peak_v([one], DRIVE)) > 1e-3
    assert K.next_peak_v([one, two], DRIVE) == pytest.approx(2 * K.next_peak_v([one], DRIVE), rel=1e-12)


def test_next_takes_the_best_window_of_one_ramp_time():
    v = 2e8                                             # the window: v t_r / 2 = 50 mm
    weak, strong = K.Stretch(0.0, 100.0, 0.01, 0.0, v), K.Stretch(100.0, 120.0, 0.05, 0.0, v)
    want = DRIVE.swing_v * (20 * 0.05 + 30 * 0.01) / 50
    assert K.next_peak_v([strong, weak], DRIVE) == pytest.approx(want, rel=1e-12)       # in any order
    apart = K.Stretch(200.0, 220.0, 0.05, 0.0, v)       # 80 mm further: never in one window
    assert K.next_peak_v([strong, apart], DRIVE) == pytest.approx(DRIVE.swing_v * 20 * 0.05 / 50, rel=1e-12)


def test_limits_of_the_pure_estimate():
    s = [K.Stretch(0.0, 1000.0, 0.03, -5e-10, 2e8)]
    assert K.fext_peak_v(s, DRIVE._replace(rise_s=1e-12)) == -DRIVE.swing_v / 2        # never more than half
    step = DRIVE._replace(rise_s=0.0)
    assert (K.next_peak_v(s, step), K.fext_peak_v(s, step)) == (0.03 * 3.3, -3.3 / 2)
    for f in (K.next_peak_v, K.fext_peak_v):
        assert f([], DRIVE) == 0.0


# ---- the coefficients of N conductors, against the coupled-line engine -------------------------------------


def _solved_peaks(l_h, c_f, length_m, rise_s, aggressor):
    """(near, far) signed peaks on line 0 per volt launched on ``aggressor``, every line matched to its own
    sqrt(L_jj / C_jj): the coupled-line engine."""
    n = len(l_h)
    z = [math.sqrt(l_h[j, j] / c_f[j, j]) for j in range(n)]
    near, far = tuple(f"n{j}" for j in range(n)), tuple(f"f{j}" for j in range(n))
    td = length_m * math.sqrt(l_h[0, 0] * c_f[0, 0])
    parts = [VoltageSource("VS", "s", "0", Step(0.0, 2.0, 0.0, rise_s))]
    parts += [Resistor(f"Rn{j}", "s" if j == aggressor else "0", near[j], z[j]) for j in range(n)]
    parts += [Resistor(f"Rf{j}", far[j], "0", z[j]) for j in range(n)]
    parts.append(MTL("M", near, far, l_h, c_f, length_m))
    res = tr.simulate(Circuit(nodes=("s", *near, *far), elements=parts, probes=("n0", "f0")),
                      step_s=min(rise_s, td) / 60, stop_s=3 * td + 2 * rise_s)
    out = []
    for p in ("n0", "f0"):
        x = np.asarray(res.node_voltages_v[p])
        out.append(float(x[np.argmax(np.abs(x))]))
    return out


#: Three lines in a row, line 2 behind line 1, in vacuum (F/m).
THREE_C0 = np.array([[60.0, -7.0, -0.8], [-7.0, 62.0, -7.0], [-0.8, -7.0, 60.0]]) * 1e-12
#: The same with a microstrip's dielectric.
THREE_C = np.array([[190.0, -15.0, -1.2], [-15.0, 200.0, -15.0], [-1.2, -15.0, 190.0]]) * 1e-12


def _on_line_0(c, c0, j, length_mm):
    """Conductor ``j``'s stretch beside line 0."""
    k = K.line_couplings(c, c0)
    return K.Stretch(0.0, length_mm, k.kb[j], k.kf_s_per_m[j], k.speed_m_per_s[0], k.speed_m_per_s[j],
                     k.through_s_per_m[j], k.through_end[j], k.through_level[j])


@pytest.mark.parametrize("length_m, rise_s", [(0.03, 0.6e-9), (0.15, 0.3e-9)])
def test_the_estimate_is_near_the_coupled_solve_s_peak(record_property, length_m, rise_s):
    """A recorded deviation at matched ends and weak coupling (at most 25 %), not a bound."""
    unequal_c0 = np.array([[50.0, -3.0], [-3.0, 95.0]]) * 1e-12
    unequal_c = np.array([[150.0, -6.0], [-6.0, 300.0]]) * 1e-12
    cases = {"equal pair": (MU0_EPS0 * np.linalg.inv(L_PAIR), C_PAIR, 1),
             "unequal pair": (unequal_c0, unequal_c, 1)}
    if length_m < 0.1:              # a long one: the spikes through the line between win (the next test)
        cases["behind a line"] = (THREE_C0, THREE_C, 2)
    for name, (c0, c, j) in cases.items():
        s = [_on_line_0(c, c0, j, 1e3 * length_m)]
        d = K.Drive(1.0, rise_s, "test", False)
        near, far = _solved_peaks(MU0_EPS0 * np.linalg.inv(c0), c, length_m, rise_s, j)
        peak = max(K.next_peak_v(s, d), abs(K.fext_peak_v(s, d)))
        off = abs(peak / max(abs(near), abs(far)) - 1.0)
        record_property(f"deviation, {name} {1e3 * length_m:g} mm", off)
        print(f"{name} {1e3 * length_m:g} mm: {off:.3g}")
        assert off <= 0.25, (name, peak, near, far)
        assert math.copysign(1.0, far) == math.copysign(1.0, s[0].kf_s_per_m), name


def _five():
    """Five lines of unequal widths in a row: neighbours couple, the others almost not."""
    c0 = np.diag([60.0, 75.0, 62.0, 95.0, 70.0])
    c = np.diag([190.0, 245.0, 200.0, 320.0, 225.0])
    for a in range(4):
        c0[a, a + 1] = c0[a + 1, a] = -7.0
        c[a, a + 1] = c[a + 1, a] = -15.0
    for a in range(3):
        c0[a, a + 2] = c0[a + 2, a] = -0.7
        c[a, a + 2] = c[a + 2, a] = -1.1
    return c0 * 1e-12, c * 1e-12


@pytest.mark.parametrize("length_m, rise_s", [(0.15, 0.3e-9), (0.03, 0.6e-9), (0.03, 0.1e-9), (0.4, 0.2e-9)])
def test_a_net_behind_other_lines_stays_under_its_peak_and_error(length_m, rise_s):
    """The far-end noise that comes through the lines in between: under the bound at matched ends, though far
    over the net's own estimate on a long line."""
    seen = []
    for (c0, c), js in (((THREE_C0, THREE_C), (2,)), (_five(), (2, 3, 4))):
        for j in js:
            s, d = [_on_line_0(c, c0, j, 1e3 * length_m)], K.Drive(1.0, rise_s, "test", False)
            near, far = (abs(x) for x in _solved_peaks(MU0_EPS0 * np.linalg.inv(c0), c, length_m, rise_s, j))
            bound, peak = K.through_peak_v(s, d), max(K.next_peak_v(s, d), abs(K.fext_peak_v(s, d)))
            print(f"{len(c)} lines, {j}: solved {near:.4f} {far:.4f}, peak {peak:.4f}, bound {bound:.4f}")
            assert far <= bound * (1 + 1e-3)
            assert near <= K.next_peak_v(s, d) + max(0.0, bound - abs(K.fext_peak_v(s, d)))
            assert bound <= 6 * max(near, far)                  # a bound of use
            seen.append(far / peak)
    if length_m == 0.15:
        assert max(seen) > 1.5                                  # the peak alone is not enough


def test_the_bound_through_other_lines_adds_along_the_line():
    s = _on_line_0(THREE_C, THREE_C0, 2, 40.0)
    halves = [s._replace(end_mm=15.0), s._replace(start_mm=15.0)]
    assert K.through_peak_v(halves, DRIVE) == pytest.approx(K.through_peak_v([s], DRIVE), rel=1e-12)
    assert K.through_peak_v([], DRIVE) == 0.0
    assert s.through_level == pytest.approx(1.0)                # equal lines
    most = DRIVE.swing_v * (0.5 * s.through_level + s.through_end)
    assert K.through_peak_v([s], DRIVE._replace(rise_s=0.0)) == most
    assert K.through_peak_v([s._replace(end_mm=1e5)], DRIVE) == most
    # nothing between two lines: the bound is their own far end, to the second order of the coupling
    pair = _on_line_0(C_PAIR, MU0_EPS0 * np.linalg.inv(L_PAIR), 1, 40.0)
    assert K.through_peak_v([pair], DRIVE) == pytest.approx(-K.fext_peak_v([pair], DRIVE), rel=0.05)


@pytest.mark.parametrize("part_m, rise_s", [(0.075, 0.3e-9), (0.015, 0.6e-9), (0.2, 0.2e-9)])
def test_a_line_that_takes_the_noise_first_and_passes_it_on_later_is_in_the_bound(part_m, rise_s):
    """Line 1 runs beside line 2 and away from line 0, then beside line 0 and away from line 2: no single cut
    shows the way from 2 to 0."""
    def cut(k01, k12):
        c0, c = np.diag([60.0, 62.0, 60.0]), np.diag([190.0, 200.0, 190.0])
        for a, b, k in ((0, 1, k01), (1, 2, k12)):
            c0[a, b] = c0[b, a] = -7.0 * k
            c[a, b] = c[b, a] = -15.0 * k
        return c0 * 1e-12, c * 1e-12
    cuts, n = (cut(0.05, 1.0), cut(1.0, 0.05)), range(3)
    ell = [MU0_EPS0 * np.linalg.inv(c0) for c0, _ in cuts]
    z = [math.sqrt(ell[0][k, k] / cuts[0][1][k, k]) for k in n]
    at = [tuple(f"{p}{k}" for k in n) for p in "nmf"]
    parts = [VoltageSource("VS", "s", "0", Step(0.0, 2.0, 0.0, rise_s))]
    parts += [Resistor(f"Rn{k}", "s" if k == 2 else "0", at[0][k], z[k]) for k in n]
    parts += [Resistor(f"Rf{k}", at[2][k], "0", z[k]) for k in n]
    parts += [MTL(f"M{q}", at[q], at[q + 1], ell[q], cuts[q][1], part_m) for q in (0, 1)]
    td = 2 * part_m * math.sqrt(ell[0][0, 0] * cuts[0][1][0, 0])
    res = tr.simulate(Circuit(nodes=("s", *at[0], *at[1], *at[2]), elements=parts, probes=("n0", "f0")),
                      step_s=min(rise_s, td) / 60, stop_s=2.5 * td + 2 * rise_s)
    near, far = (float(np.max(np.abs(res.node_voltages_v[p]))) for p in ("n0", "f0"))
    d, mm = K.Drive(1.0, rise_s, "test", False), 1e3 * part_m
    s = [_on_line_0(c, c0, 2, mm)._replace(start_mm=q * mm, end_mm=(q + 1) * mm)
         for q, (c0, c) in enumerate(cuts)]
    w = sum(K.line_couplings(c, c0).links_s_per_m * part_m for c0, c in cuts)
    names = (K.LINE, "B", "A")
    links = {a: {b: w[i, j] for j, b in enumerate(names) if j != i} for i, a in enumerate(names)}
    relayed = K.relayed_peak_v(links, "A", 1.0, d)
    print(f"solved {near:.4f} {far:.4f}, one cut {K.through_peak_v(s, d):.4f}, relayed {relayed:.4f}")
    assert K.through_peak_v(s, d) < far <= abs(K.fext_peak_v(s, d)) + relayed <= 3 * far
    assert near <= K.next_peak_v(s, d) + relayed


def test_couplings_of_a_pair_are_the_oracle_s_and_a_homogeneous_row_has_no_kf():
    k = K.line_couplings(C_PAIR, MU0_EPS0 * np.linalg.inv(L_PAIR))
    want = _stretch(0, 1, L_PAIR, C_PAIR)
    assert (k.kb[1], k.kf_s_per_m[1], k.speed_m_per_s[0]) == pytest.approx(
        (want.kb, want.kf_s_per_m, want.speed_m_per_s), rel=1e-6, abs=0.0)
    k = K.line_couplings(4.2 * THREE_C0, THREE_C0)
    assert np.max(np.abs(k.kf_s_per_m * k.speed_m_per_s)) < 1e-12
    assert np.max(np.abs(k.through_s_per_m * k.speed_m_per_s)) < 1e-6
    assert k.kb[1] > k.kb[2] > 0


def test_unequal_lines_follow_the_exact_solution():
    """Unequal impedances and speeds, against the exact chain matrix of two weakly coupled lines: Kf, Kb and
    the round trip of the stretch, which holds both speeds."""
    c0 = np.array([[50.0, -3.0], [-3.0, 95.0]]) * 1e-12
    c = np.array([[150.0, -6.0], [-6.0, 330.0]]) * 1e-12
    k, ell = K.line_couplings(c, c0), MU0_EPS0 * np.linalg.inv(c0)
    assert abs(k.speed_m_per_s[1] / k.speed_m_per_s[0] - 1) > 0.05
    length = 0.02
    _, far, s = _exact_ends(ell, c, length, 2e6)
    assert (far / (s * length)).real == pytest.approx(k.kf_s_per_m[1], rel=1e-3, abs=0.0)
    line = _on_line_0(c, c0, 1, 1e3 * length)
    trip = length * (1 / k.speed_m_per_s[0] + 1 / k.speed_m_per_s[1])
    near, _, s = _exact_ends(ell, c, length, 3e9)
    assert abs(near / (1 - np.exp(-s * trip)) - k.kb[1]) <= 1e-3 * k.kb[1]
    slow = K.Drive(1.0, 4 * trip, "test", False)                # NEXT = Kb x round trip / ramp time
    assert K.next_peak_v([line], slow) == pytest.approx(k.kb[1] / 4, rel=1e-9)


# ---- the search on boards ---------------------------------------------------------------------------------


@pytest.fixture
def cache(tmp_path):
    return X.ExtractionCache(tmp_path / "cache")


def _board(lines=(), extra=None, length=30.0, half=12.0, w=WIDTH, hole=None):
    """The victim SIG along y = 0 (F.Cu over In1.Cu GND) and ``lines``: (net, gap mm (its sign the side),
    x0, x1), each ``w`` wide."""
    b = SyntheticBoard("aggressors", syn.si_stackup())
    syn._ends(b, "SIG", (0.0, 0.0), (length, 0.0))
    b.track("SIG", F, w, (0.0, 0.0), (length, 0.0))
    for net, gap, x0, x1 in lines:
        y = math.copysign(abs(gap) + w, gap)
        b.track(net, F, w, (x0, y), (x1, y))
    plane = box(-5.0, -half, length + 5.0, half)
    b.zone("GND", IN1, plane if hole is None else plane.difference(hole))
    if extra is not None:
        extra(b)
    return b.snapshot()


def _cutter(board, net="SIG", ends=(("U1", "1"), ("U2", "1"))):
    g = net_graph(board, net)
    na, nb = (g.pad_nodes(*e)[0].id for e in ends)
    return PathCutter(board, g, g.path(na, nb), ("GND",), syn.si_materials())


def _rank(board, cache, **kw):
    kw = {"channels": {}, "drives": {}, "other_nets": DRIVE, "cache": cache, **kw}
    return K.rank_aggressors([_cutter(board)], DRIVE, **kw)


def _places(board, window_mm=None):
    c = _cutter(board)
    return K._places(c, window_mm, coupled.line_heights(c))


def _by_net(r):
    return {a.net: a for a in r.items}


@needs_rust
def test_three_aggressors_rank_by_distance_and_the_closest_stretch_weighs_most(cache):
    def near_end(b):                                # A2 also comes closer (half a width) over 5 mm
        b.track("A2", F, WIDTH, (24.0, -(WIDTH / 2 + WIDTH)), (29.0, -(WIDTH / 2 + WIDTH)))
    lines = [("A4", 4 * WIDTH, 5.0, 20.0), ("A1", 1 * WIDTH, 21.0, 23.0), ("A2", -2 * WIDTH, 5.0, 20.0)]
    plain = _rank(_board([("A4", 4 * WIDTH, 5.0, 20.0), ("A2", -2 * WIDTH, 5.0, 20.0),
                          ("A1", 1 * WIDTH, 21.0, 29.0)], length=30.0), cache)
    assert plain.items[0].net in ("A1", "A2")       # over unequal lengths; the same length below
    same = _rank(_board([("A4", 4 * WIDTH, 20.0, 29.0), ("A2", -2 * WIDTH, 5.0, 14.0),
                         ("A1", 1 * WIDTH, 5.0, 14.0)]), cache)
    assert [a.net for a in same.items] == ["A1", "A2", "A4"]
    for a, gap in zip(same.items, (1, 2, 4)):
        assert len(a.sections) == 1 and a.sections[0].layer == "F.Cu"
        assert a.sections[0].gap_mm == pytest.approx(gap * WIDTH, abs=1e-6)
        assert a.coupled_length_mm == pytest.approx(9.0 + WIDTH, abs=0.05)      # round track ends
        assert a.peak_v == max(a.next_v, abs(a.fext_v)) and a.fext_v < 0 < a.next_v
        assert 0 < a.error_v < 0.5 * a.peak_v and a.error_reliable
        assert a.error_v == max(a.next_error_v, a.fext_error_v) and min(a.next_error_v, a.fext_error_v) > 0
    two = _by_net(_rank(_board(lines, near_end), cache))["A2"]
    assert len(two.sections) >= 2
    best = max(two.sections, key=lambda s: s.next_v / (s.end_mm - s.start_mm))
    assert best.gap_mm == pytest.approx(WIDTH / 2, abs=1e-6)
    assert best.kb == max(s.kb for s in two.sections)
    assert two.fext_v == pytest.approx(sum(s.fext_v for s in two.sections), rel=1e-6)


@needs_rust
def test_a_left_out_net_behind_another_on_a_board_holds_the_solved_noise_in_the_total(cache):
    """150 mm of microstrip, 0.3 ns: the net behind the first neighbour is left out, and its solved noise is
    over its peak and under the total."""
    board = _board([("A1", 0.15, -2.0, 152.0), ("A2", 0.5, -2.0, 152.0)], length=150.0, w=0.15)
    d = K.Drive(1.0, 0.3e-9, "test", False)
    r = _rank(board, cache, max_aggressors=1, channels={"A1": "X", "A2": "Y"}, drives={"X": d, "Y": d})
    first, last = r.items
    assert (first.net, first.state, last.net, last.state) == ("A1", "simulated", "A2", "left_out")
    m = X.extract_cut(max(_cutter(board).default.sections, key=lambda s: s.length_mm).cut, cache=cache)
    assert list(m.nets) == ["SIG", "A1", "A2"]
    c, c0 = np.array(m.c_f_per_m), np.array(m.c0_f_per_m)
    c, c0 = 0.5 * (c + c.T), 0.5 * (c0 + c0.T)
    near, far = (abs(x) for x in _solved_peaks(MU0_EPS0 * np.linalg.inv(c0), c, 0.15, d.rise_s, 2))
    print(f"solved {near:.4f} {far:.4f}, peak {last.peak_v:.4f}, error {last.error_v:.4f}")
    assert last.peak_v < far <= r.left_out_total_v == last.peak_v + last.error_v
    assert near <= last.next_v + last.next_error_v and far <= abs(last.fext_v) + last.fext_error_v


@needs_rust
def test_states_drives_and_totals(cache):
    board = _board([(f"A{k}", (0.2 + 0.4 * k) * (1 if k % 2 else -1), 3.0, 27.0) for k in range(5)])
    fast, slow = K.Drive(3.3, 0.2e-9, "channel", False), K.Drive(1.8, 2e-9, "channel", False)
    kw = dict(channels={"A0": "X", "A1": "Y", "A2": "Y", "A4": "Z"}, drives={"X": slow, "Y": fast, "Z": slow})
    r = _rank(board, cache, max_aggressors=1, quiet_nets=["A0"], **kw)
    got = _by_net(r)
    assert {n: a.state for n, a in got.items()} == {"A0": "quiet", "A1": "simulated", "A2": "simulated",
                                                    "A3": "no_channel", "A4": "left_out"}
    assert got["A0"].peak_v > 0 and got["A0"].sections and got["A0"].drive == slow
    assert (got["A1"].channel, got["A1"].drive) == ("Y", fast)
    assert (got["A3"].channel, got["A3"].drive) == (None, DRIVE)
    assert r.left_out_total_v == pytest.approx(sum(got[n].peak_v + got[n].error_v for n in ("A3", "A4")))
    assert [a.peak_v for a in r.items] == sorted((a.peak_v for a in r.items), reverse=True)
    none = _by_net(_rank(board, cache, max_aggressors=0, **kw))
    assert {a.state for a in none.values()} == {"left_out", "no_channel"}
    alone = _rank(board, cache, other_nets=None)
    assert alone.unseen_assumed and not r.unseen_assumed        # the unseen nets' drive is assumed too
    assert _by_net(alone)["A3"].drive == DRIVE._replace(source=K.ASSUMED_SOURCE, assumed=True)


@needs_rust
def test_each_peak_has_its_own_error_and_the_smaller_peak_s_can_be_the_larger(cache, monkeypatch, tmp_path):
    """Written cut results: NEXT is the larger peak, FEXT has the larger error."""
    board, length_m, v = _board([("A", 0.5, -2.0, 32.0), ("Q", -0.5, -2.0, 32.0)]), 1e-3, 1.6e8

    kb, area = {"A": 0.05, "Q": 0.05}, {"A": 0.0, "Q": 0.0}

    def written(cut, settings):
        nets = {c.net for c in cut.copper if c.role == "neighbour"}
        return {"speed_m_per_s": v, "z_ohm": 50.0, "no_reference": False, "unseen": 0.0,
                "nets": {n: [kb[n], -1e-10, 0.001, 2e-10, v, area[n], 0.0, 1.0] for n in nets},
                "links": []}
    monkeypatch.setattr(K, "_coupling_job", written)
    r = _rank(board, cache, quiet_nets=["Q"])
    a, q = _by_net(r)["A"], _by_net(r)["Q"]
    length_m *= a.coupled_length_mm + syn.SiLine.PAD            # half of each end pad is past the track's end
    second = a.next_v ** 2 / DRIVE.swing_v
    assert a.next_error_v == pytest.approx(0.001 * 2 * length_m / v / DRIVE.rise_s * DRIVE.swing_v + second)
    assert a.fext_error_v == pytest.approx(2e-10 * length_m / DRIVE.rise_s * DRIVE.swing_v + second)
    assert a.peak_v == a.next_v > abs(a.fext_v) and a.fext_error_v > a.next_error_v
    assert a.error_v == a.fext_error_v
    assert q.state == "quiet" and r.left_out_total_v == a.peak_v + a.error_v
    # left-out channels count too, a simulated one does not
    kw = dict(channels={"A": "X", "Q": "Y"}, drives={"X": DRIVE, "Y": DRIVE})
    r = _rank(board, cache, max_aggressors=1, **kw)
    assert sorted(x.state for x in r.items) == ["left_out", "simulated"]
    assert r.left_out_total_v == sum(x.peak_v + x.error_v for x in r.items if x.state == "left_out")
    # what comes through other lines: in both errors, over the net's own far end; the peak does not move
    area["A"] = 9e-10
    more = _by_net(_rank(board, X.ExtractionCache(tmp_path / "more")))["A"]
    over = 8e-10 * length_m / DRIVE.rise_s * DRIVE.swing_v
    assert more.peak_v == a.peak_v and more.fext_error_v == pytest.approx(over + second)
    assert more.next_error_v == pytest.approx(a.next_error_v + over)
    # and does not move the order: the stronger direct neighbour is simulated, the other counts whole
    kb["Q"], area["A"], area["Q"] = 0.04, 0.0, 9e-9
    r = _rank(board, X.ExtractionCache(tmp_path / "order"), max_aggressors=1, **kw)
    first, last = r.items
    assert (first.net, first.state, last.net, last.state) == ("A", "simulated", "Q", "left_out")
    assert last.peak_v + last.error_v > first.peak_v + first.error_v
    assert r.left_out_total_v == last.peak_v + last.error_v


@needs_rust
def test_references_and_the_victim_s_own_nets_are_never_aggressors(cache):
    def pour(b):
        b.zone("GND", F, box(0.0, -3.0, 30.0, -0.4))
    board = _board([("A1", 0.2, 3.0, 27.0), ("SIG_N", 0.7, 3.0, 27.0)], pour)
    assert set(_by_net(_rank(board, cache))) == {"A1", "SIG_N"}
    assert set(_by_net(_rank(board, cache, victim_nets=["SIG_N"]))) == {"A1"}


@needs_rust
def test_a_net_on_two_layers_or_both_sides_is_one_item(cache):
    """One net left of the line on F.Cu, then under it on In2.Cu where the plane has a hole: one item whose
    stretches add up; and on both sides at once: one conductor, the two sides' Kb added."""
    def board(top, under):
        b = SyntheticBoard("two_layers", syn.si_stackup())
        syn._ends(b, "SIG", (0.0, 0.0), (30.0, 0.0))
        b.track("SIG", F, WIDTH, (0.0, 0.0), (30.0, 0.0))
        if top:
            b.track("A", F, WIDTH, (3.0, 0.5), (12.0, 0.5))
        if under:
            b.track("A", IN2, WIDTH, (17.0, 0.0), (26.0, 0.0))
        b.zone("GND", IN1, box(-5, -8, 35, 8).difference(box(15, -1.0, 28, 1.0)))
        b.zone("GND", B, box(-5, -8, 35, 8))
        return b.snapshot()
    both, top, under = (_by_net(_rank(board(*x), cache))["A"] for x in ((1, 1), (1, 0), (0, 1)))
    assert both.coupled_length_mm == pytest.approx(top.coupled_length_mm + under.coupled_length_mm, rel=1e-6)
    assert both.fext_v == pytest.approx(top.fext_v + under.fext_v, rel=1e-6)
    gaps = {round(s.gap_mm, 3) for s in both.sections}
    assert {0.3} < gaps and max(gaps) > 0.4                     # beside at 0.3 mm, and below through two gaps
    sides = _by_net(_rank(_board([("A", 0.3, 5.0, 25.0), ("A", -0.3, 5.0, 25.0)]), cache))["A"]
    one = _by_net(_rank(_board([("A", 0.3, 5.0, 25.0)]), cache))["A"]
    assert max(s.kb for s in sides.sections) == pytest.approx(2 * max(s.kb for s in one.sections), rel=0.05)


@needs_rust
def test_a_diverging_neighbour_is_integrated_along_the_section(cache):
    def slanted(b):
        b.track("A", F, WIDTH, (3.0, 0.4), (27.0, 2.4))
    a = _by_net(_rank(_board(extra=slanted), cache))["A"]
    steps = [(f"S{k}", 0.2 + 2.0 * (k + 0.5) / 24, 3.0 + k, 4.0 + k) for k in range(24)]
    fine = _by_net(_rank(_board([("A", g, x0, x1) for _, g, x0, x1 in steps]), cache))["A"]
    assert abs(a.peak_v - fine.peak_v) <= a.error_v


@needs_rust
def test_the_stated_error_holds_the_full_level_s_value(cache):
    board = syn.neighbour_board()
    a = _by_net(_rank(board, cache))["AGG"]
    cut = max((s for s in _cutter(board).default.sections if any(c.net == "AGG" for c in s.cut.copper)),
              key=lambda s: s.length_mm).cut
    full = X.extract_cut(cut, cache=cache)
    s = [_on_line_0(full.c_f_per_m, full.c0_f_per_m, 1, a.coupled_length_mm)]
    assert max(abs(a.next_v - K.next_peak_v(s, DRIVE)), abs(a.fext_v - K.fext_peak_v(s, DRIVE))) <= a.error_v


@needs_rust
@pytest.mark.parametrize("kind", ["microstrip", "stripline"])
def test_the_unseen_bound_holds_nets_just_outside_the_window(cache, kind):
    """A 2 mm window with aggressors from just outside it to 8 mm on both sides, seen with a wide window:
    their peaks added up stay under the narrow window's bound. The nets inside it lose no more than that
    either."""
    outside = [(f"O{k}{s}", s * (1.95 + 0.4 * k), 1.0, 29.0) for k in range(15) for s in (1, -1)]
    inside = [("A", 0.6, 1.0, 29.0)]

    def strip(lines):
        b = SyntheticBoard("strip", syn.si_stackup())
        b.square_pad("U1", "1", "SIG", 0.0, 0.0, 0.3, layers=(IN2,))
        b.square_pad("U2", "1", "SIG", 30.0, 0.0, 0.3, layers=(IN2,))
        b.track("SIG", IN2, WIDTH, (0.0, 0.0), (30.0, 0.0))
        for net, gap, x0, x1 in lines:
            y = math.copysign(abs(gap) + WIDTH, gap)
            b.track(net, IN2, WIDTH, (x0, y), (x1, y))
        for layer in (IN1, B):
            b.zone("GND", layer, box(-5.0, -12.0, 35.0, 12.0))
        return b.snapshot()
    board = strip if kind == "stripline" else _board
    snap = board(inside + outside)
    settings = dataclasses.replace(X.ExtractorSettings(), kb_limit=1e-9)            # list every net seen
    kw = dict(channels={}, drives={}, other_nets=DRIVE, cache=cache, settings=settings)
    near = K.rank_aggressors([_cutter(snap)], DRIVE, window_mm=2.0, **kw)
    wide = K.rank_aggressors([_cutter(snap)], DRIVE, window_mm=11.0, **kw)
    assert set(_by_net(near)) == {"A"}
    seen = _by_net(wide)
    missed = sum(a.peak_v for n, a in seen.items() if n != "A")
    assert missed > 0 and len(seen) == (31 if kind == "microstrip" else len(seen))   # a stripline's fall fast
    gained = max(0.0, seen["A"].peak_v - _by_net(near)["A"].peak_v - _by_net(near)["A"].error_v)
    assert missed + gained <= near.unseen_bound_v
    assert wide.unseen_bound_v < near.unseen_bound_v
    assert any("outside the coupling window" in t for t in near.assumptions)


@needs_rust
def test_nets_under_the_coupling_limit_go_into_the_unseen_bound(cache):
    board = _board([("A", 0.2, 3.0, 27.0), ("FAR", 5.0, 3.0, 27.0)])
    every = dataclasses.replace(X.ExtractorSettings(), kb_limit=1e-9)
    all_, some = _rank(board, cache, settings=every), _rank(board, cache)
    assert set(_by_net(all_)) == {"A", "FAR"} and set(_by_net(some)) == {"A"}
    far = _by_net(all_)["FAR"]
    assert some.unseen_bound_v == pytest.approx(all_.unseen_bound_v + far.peak_v + far.error_v, rel=1e-3)
    assert some.unseen_bound_v > all_.unseen_bound_v + 0.9 * far.peak_v
    assert set(_by_net(_rank(board, cache, quiet_nets=["FAR"]))) == {"A", "FAR"}        # quiet: listed


@needs_rust
def test_a_cut_that_cannot_be_solved_counts_whole(cache, monkeypatch):
    board = _board([("A", 0.2, 10.0, 20.0)])
    good = _rank(board, cache)
    real = K._coupling_job

    def refuse(cut, settings):
        if any(c.net == "A" for c in cut.copper):
            raise ValueError("conductors touch")
        return real(cut, settings)
    monkeypatch.setattr(K, "_coupling_job", refuse)
    bad = _rank(board, X.ExtractionCache(disk=False))
    assert not bad.items and any("could not be solved" in w for w in bad.warnings)
    assert bad.unseen_bound_v > good.unseen_bound_v + _by_net(good)["A"].peak_v


@needs_rust
def test_legs_and_routes(cache):
    """Two legs of a series-resistor line: one route adds them up, two routes take the larger one."""
    b = SyntheticBoard("legs", syn.si_stackup())
    b.square_pad("U1", "1", "SIG_A", 0.0, 0.0, 0.4)
    b.square_pad("R1", "1", "SIG_A", 10.0, 0.0, 0.4)
    b.square_pad("R1", "2", "SIG_B", 11.0, 0.0, 0.4)
    b.square_pad("U2", "1", "SIG_B", 21.0, 0.0, 0.4)
    b.track("SIG_A", F, WIDTH, (0.0, 0.0), (10.0, 0.0))
    b.track("SIG_B", F, WIDTH, (11.0, 0.0), (21.0, 0.0))
    b.track("A", F, WIDTH, (1.0, 0.5), (20.0, 0.5))
    b.zone("GND", IN1, box(-5, -8, 26, 8))
    snap = b.snapshot()
    legs = [_cutter(snap, "SIG_A", (("U1", "1"), ("R1", "1"))),
            _cutter(snap, "SIG_B", (("R1", "2"), ("U2", "1")))]
    kw = dict(channels={}, drives={}, other_nets=DRIVE, cache=cache)
    joined = K.rank_aggressors(legs, DRIVE, **kw)
    apart = K.rank_aggressors(legs, DRIVE, routes=[[0], [1]], **kw)
    single = [K.rank_aggressors([leg], DRIVE, victim_nets=["SIG_A", "SIG_B"], **kw) for leg in legs]
    assert [a.net for a in joined.items] == ["A"]               # neither leg's net attacks the other
    fext = [r.items[0].fext_v for r in single]
    assert joined.items[0].fext_v == pytest.approx(sum(fext), rel=1e-9)
    assert abs(apart.items[0].fext_v) == pytest.approx(max(map(abs, fext)), rel=1e-9)
    assert max(s.end_mm for s in joined.items[0].sections) > 10.0
    assert {s.path for s in joined.items[0].sections} == {0, 1}
    with pytest.raises(ValueError, match="routes"):
        K.rank_aggressors(legs, DRIVE, routes=[[0]], **kw)


@needs_rust
def test_the_cache_workers_progress_and_cancel(cache, tmp_path):
    board = _board([("A", 0.2, 3.0, 20.0), ("B", -0.3, 9.0, 27.0)])
    told = []
    first = _rank(board, cache, progress=told.append)
    assert told[0].from_cache == 0 and told[-1].done == told[-1].total
    walk = [p for p in told if p.stage == "aggressor search"]
    n = walk[0].total
    assert [p.done for p in walk] == list(range(n + 1))
    assert n == len({p.cut.key for p in _places(board)})       # each distinct cut once
    told.clear()
    again = _rank(board, cache, progress=told.append, settings=X.ExtractorSettings(super_quick=True))
    assert again == first and all(p.done == p.from_cache == p.total for p in told)
    assert _rank(board, X.ExtractionCache(tmp_path / "other"), workers=2) == first
    with pytest.raises(Cancelled):
        _rank(board, X.ExtractionCache(tmp_path / "third"), cancelled=lambda: True)


def test_wrong_input_is_refused(cache):
    cutter = _cutter(_board())
    kw = dict(channels={}, drives={}, cache=cache)
    for change, text in (({"channels": {"A": "X"}}, "no drive given for channel X"),
                         ({"max_aggressors": -1}, "max_aggressors"), ({"workers": 0}, "workers"),
                         ({"other_nets": DRIVE._replace(rise_s=0.0)}, "other_nets")):
        with pytest.raises(ValueError, match=text):
            K.rank_aggressors([cutter], DRIVE, **{**kw, **change})
    with pytest.raises(ValueError, match="no path"):
        K.rank_aggressors([], DRIVE, **kw)


# ---- pads, vias and branches; what a group's solve does not hold -------------------------------------------


def _via_beside(b, x=15.0, gap=0.7):
    """Net V comes from above on F.Cu, goes down a via whose pad's edge is ``gap`` from the line's, and leaves
    the same way on B.Cu."""
    y = WIDTH / 2 + gap + 0.3
    b.track("V", F, WIDTH, (x, y + 8.0), (x, y))
    b.via("V", x, y, 0.3, 0.6, (F, IN1, IN2, B))
    b.track("V", B, WIDTH, (x, y), (x, y + 8.0))


def _geometry(board, *nets):
    """The coupled geometry of SIG and ``nets``, whose tracks end on pads U1.1 and U2.1 of their own."""
    return coupled_geometry({"SIG": [_cutter(board)], **{n: [c] for n, c in nets}})


@needs_rust
def test_a_via_beside_the_line_is_estimated_where_the_group_has_no_section(cache):
    def extra(b):
        _via_beside(b)
        b.square_pad("U3", "1", "V", 15.0, 9.1, 0.4)
        b.square_pad("U4", "1", "V", 15.0, 9.1, 0.4, layers=(B,))
    board = _board(extra=extra, hole=box(14.4, 0.5, 15.6, 1.7))
    r = _rank(board, cache)
    v = _by_net(r)["V"]
    geometry = _geometry(board, ("V", _cutter(board, "V", (("U3", "1"), ("U4", "1")))))
    assert not geometry.sections and coupled_lengths(geometry) == {}
    out = K.outside_sections(r, {"V": ()})
    rest = out.nets["V"]
    assert rest.next_v == v.next_v > 0 and rest.fext_v == v.fext_v
    assert rest.next_error_v >= v.next_error_v and rest.fext_error_v >= v.fext_error_v
    assert out.open_end_v >= 2 * (v.next_v + abs(v.fext_v)) > 0


@needs_rust
def test_what_the_sections_cover_is_taken_out_and_the_two_parts_add_up(cache):
    board = _board([("A", 0.3, 5.0, 25.0), ("B", -0.3, 5.0, 25.0)])
    r = _rank(board, cache)
    a = _by_net(r)["A"]
    whole = K.outside_sections(r, {"A": ()}).nets["A"]
    none = K.outside_sections(r, {"A": [(0, 0.0, 30.0)]}).nets["A"]
    assert (whole.next_v, whole.fext_v) == (a.next_v, a.fext_v)
    assert whole.inside_v == 0.0 and none.inside_v == pytest.approx(2 * (a.next_v + abs(a.fext_v)), rel=1e-9)
    assert (none.next_v, none.fext_v, none.next_error_v, none.fext_error_v, none.length_mm) == (0,) * 5
    first = K.outside_sections(r, {"A": [(0, 12.0, 30.0)]}).nets["A"]
    last = K.outside_sections(r, {"A": [(0, -1.0, 7.0), (0, 6.0, 12.0)]}).nets["A"]     # they overlap
    assert first.fext_v + last.fext_v == pytest.approx(a.fext_v, rel=1e-9)
    assert first.next_v + last.next_v == pytest.approx(a.next_v, rel=1e-6)              # one ramp holds both
    assert first.length_mm + last.length_mm == pytest.approx(a.coupled_length_mm, abs=1e-6)
    assert K.outside_sections(r, {"NOT_THERE": ()}).nets["NOT_THERE"].next_v == 0.0
    assert K.outside_sections(r, {}).nets == {} and K.outside_sections(r, {}).open_end_v == 0.0
    with pytest.raises(ValueError, match="leg"):
        K.outside_sections(r, {"A": [(3, 0.0, 1.0)]})


@needs_rust
def test_other_copper_of_a_covered_net_still_counts(cache):
    """The net's track runs beside the line and ends in a via: the section holds the track alone."""
    def with_via(b):
        b.via("A", 25.0, 0.6, 0.3, 0.8, (F, IN1, IN2, B))
    covered, hole = {"A": [(0, 0.0, 30.0)]}, box(24.4, 0.0, 25.6, 1.2)
    plain = _rank(_board([("A", 0.4, 5.0, 25.0)], hole=hole), cache)
    ended = _rank(_board([("A", 0.4, 5.0, 25.0)], with_via, hole=hole), cache)
    assert K.outside_sections(plain, covered).nets["A"].next_v == 0.0
    rest = K.outside_sections(ended, covered).nets["A"]
    assert 0 < rest.next_v < _by_net(ended)["A"].next_v and 0.5 < rest.length_mm < 1.5
    both = _rank(_board([("A", 0.3, 5.0, 25.0), ("A", -0.6, 5.0, 25.0)]), cache)
    assert K.outside_sections(both, covered).nets["A"].next_v == _by_net(both)["A"].next_v


@needs_rust
def test_the_victim_s_own_pad_couples_more_than_its_track_alone(cache):
    """A 1.6 mm pad at the line's end, a neighbour beside it only: over the pad the estimate has the pad's
    copper, its part past the track's end included."""
    def board(pad):
        b = SyntheticBoard("pad", syn.si_stackup())
        b.square_pad("U1", "1", "SIG", 0.0, 0.0, 0.3)
        b.square_pad("U2", "1", "SIG", 30.0, 0.0, pad)
        b.track("SIG", F, WIDTH, (0.0, 0.0), (30.0, 0.0))
        b.track("A", F, WIDTH, (29.0, 1.1), (31.0, 1.1))
        b.zone("GND", IN1, box(-5, -8, 35, 8))
        return b.snapshot()
    big, small = (_by_net(_rank(board(p), cache))["A"] for p in (1.6, 0.21))
    assert big.next_v > 1.5 * small.next_v > 0
    assert not any("no coupling is estimated" in t for t in _rank(board(1.6), cache).assumptions)


@needs_rust
def test_two_vias_side_by_side_couple_along_their_barrels(cache):
    def board(both, d=1.0):
        b = SyntheticBoard("vias", syn.si_stackup())
        b.square_pad("U1", "1", "SIG", 0.0, 0.0, 0.3)
        b.square_pad("U2", "1", "SIG", 30.0, 0.0, 0.3, layers=(B,))
        b.track("SIG", F, WIDTH, (0.0, 0.0), (15.0, 0.0))
        b.via("SIG", 15.0, 0.0, 0.3, 0.6, (F, IN1, IN2, B))
        b.track("SIG", B, WIDTH, (15.0, 0.0), (30.0, 0.0))
        if both:
            b.via("V", 15.0, d, 0.3, 0.6, (F, IN1, IN2, B))
        for layer in (IN1, IN2):
            b.zone("GND", layer, box(-5, -8, 35, 8).difference(box(14.4, -0.6, 15.6, d + 0.6)))
        return b.snapshot()
    v, far = (_by_net(_rank(board(True, d), cache))["V"] for d in (1.0, 2.0))
    barrel = [s for s in v.sections if s.layer == "" and s.start_mm == s.end_mm]
    assert len(barrel) == 1 and barrel[0].start_mm == pytest.approx(15.0, abs=1e-6)
    assert barrel[0].next_v > next(s for s in far.sections if s.start_mm == s.end_mm).next_v > 0
    assert v.next_error_v >= barrel[0].next_v               # its return path is not known: 100 % error
    assert "V" not in _by_net(_rank(board(False), cache))


def test_the_barrels_mutual_inductance_is_the_double_integral():
    z = (np.arange(4000) + 0.5) * 1.6 / 4000
    want = 1e-7 * np.sum(1.0 / np.hypot(z[:, None] - z[None, :], 0.8)) * (1.6 / 4000) ** 2 * 1e-3
    assert K.barrel_mutual_h((0.0, 1.6), (0.0, 1.6), 0.8) == pytest.approx(want, rel=1e-5, abs=0.0)
    assert K.barrel_mutual_h((0.0, 0.4), (0.8, 1.6), 0.8) == pytest.approx(
        K.barrel_mutual_h((0.8, 1.6), (0.0, 0.4), 0.8), rel=1e-12, abs=0.0)


@needs_rust
def test_a_branch_off_the_path_is_estimated_and_never_covered(cache):
    """A 6 mm branch with a neighbour beside it alone: in the net's errors, whole, whatever is covered."""
    def extra(b):
        b.track("SIG", F, WIDTH, (15.0, 0.0), (15.0, 6.0))
        b.track("A", F, WIDTH, (15.5, 2.0), (15.5, 6.0))
    board = _board(extra=extra)
    r = _rank(board, cache)
    a = _by_net(r)["A"]
    assert a.next_error_v > 0 and a.fext_error_v > 0
    rest = K.outside_sections(r, {"A": [(0, 0.0, 30.0)]}).nets["A"]
    alone = _by_net(_rank(_board([("A", 0.3, 5.0, 9.0)]), cache))["A"]
    assert min(rest.next_error_v, rest.fext_error_v) >= 0.9 * (alone.next_v + abs(alone.fext_v))


@needs_rust
def test_the_victim_s_copper_that_cannot_be_solved_counts_whole(cache, monkeypatch):
    real = K._coupling_job

    def refuse(cut, settings):
        if cut.signal.u1_mm - cut.signal.u0_mm > WIDTH + 1e-6:          # over the end pads
            raise ValueError("no")
        return real(cut, settings)
    good = _rank(_board(), cache)
    monkeypatch.setattr(K, "_coupling_job", refuse)
    bad = _rank(_board(), X.ExtractionCache(disk=False))
    assert bad.unseen_bound_v > good.unseen_bound_v and any("could not be solved" in w for w in bad.warnings)


@needs_rust
def test_the_window_counts_from_the_plane_the_line_faces(cache):
    """The next copper layers are empty and the plane is on B.Cu: 30 gaps to the next layer (6 mm) are 10 real
    heights only. A line 7 mm away is in the window that counts from the plane."""
    def board(plane):
        b = SyntheticBoard("far_plane", syn.si_stackup())
        syn._ends(b, "SIG", (0.0, 0.0), (30.0, 0.0))
        b.track("SIG", F, WIDTH, (0.0, 0.0), (30.0, 0.0))
        b.track("A", F, WIDTH, (3.0, 7.0 + WIDTH), (27.0, 7.0 + WIDTH))
        if plane is not None:
            b.zone("GND", plane, box(-5.0, -25.0, 35.0, 25.0))
        else:                                       # a ground track beside the line: no plane
            b.track("GND", F, WIDTH, (0.0, -0.6), (30.0, -0.6))
        return b.snapshot()
    every = dataclasses.replace(X.ExtractorSettings(), kb_limit=1e-9)
    window = round(30 * coupled.line_heights(_cutter(board(B)))[0].height_mm, 3)
    assert window > 18.0 and {p.window_mm for p in _places(board(IN1))} == {None}
    assert {p.window_mm for p in _places(board(B))} == {window}                         # its pads' too
    assert {p.window_mm for p in _places(board(B), 4.0)} == {4.0}
    r = _rank(board(B), cache, settings=every)
    assert set(_by_net(r)) == {"A"} and _by_net(r)["A"].error_reliable and r.unsure == ""
    assert any(f"F.Cu {window:g} mm" in t for t in r.assumptions)
    assert not _rank(board(B), cache, settings=every, window_mm=6.0).items
    assert not _rank(board(IN1), cache, settings=every).items
    assert coupled.NO_FACING_PLANE in _rank(board(None), cache, settings=every).unsure  # never a pass


# ---- where a net can pick up noise unseen ------------------------------------------------------------------


def _elsewhere(board):
    c = _cutter(board)
    nets = sorted({t.net for t in board.tracks} - {"SIG", "GND"})
    return K._elsewhere_mm([c], [_places(board)], nets, {"SIG"})


def _elsewhere_by_areas(board, chord_rad=math.pi / 300):
    """The same by areas: each line buffered finely, the buffers merged."""
    def line(start, mid, end):
        if mid is None:
            return shapely.LineString([start, end])
        (cx, cy), r, first, sweep = _arc_of(start, mid, end)
        at = first + sweep * np.linspace(0, 1, max(2, math.ceil(abs(sweep) / chord_rad)) + 1)
        return shapely.LineString(np.c_[cx + r * np.cos(at), cy + r * np.sin(at)])
    half = _places(board)[0].cut.window_mm[1] / 2
    seen = line((0.0, 0.0), None, (30.0, 0.0)).buffer(half, quad_segs=256)
    lines = [(t.net, line(t.start, t.mid, t.end)) for t in board.tracks if t.net not in ("SIG", "GND")]
    out = {}
    for net in {n for n, _ in lines}:
        mine = shapely.union_all([g for n, g in lines if n == net]).difference(seen)
        near = shapely.union_all([g.buffer(half, quad_segs=256) for n, g in lines if n != net])
        length = mine.intersection(near).length
        out[net] = length if length >= half else 0.0
    return out


def _random_tracks(b, seed, count, nets, arcs):
    r = np.random.default_rng(seed)
    for _ in range(count):
        p = r.uniform([-10.0, -20.0], [70.0, 20.0])
        q = p + r.normal(0, 2, 2)
        net, layer = f"R{r.integers(nets)}", (F, B)[r.integers(2)]
        if r.random() < arcs:
            m = (p + q) / 2 + r.uniform(0.05, 0.5) * np.array([p[1] - q[1], q[0] - p[0]])
            b.arc(net, layer, 0.15, tuple(p), tuple(m), tuple(q))
        else:
            b.track(net, layer, 0.15, tuple(p), tuple(q))


@pytest.mark.parametrize("arcs", [0.0, 0.5])
def test_the_length_elsewhere_is_that_of_the_areas(arcs):
    board = _board(extra=lambda b: _random_tracks(b, 5, 150, 10, arcs))
    got, want = _elsewhere(board), _elsewhere_by_areas(board)
    assert set(got) == set(want) and max(got.values()) > 20
    for net, mm in got.items():         # an arc's chords reach a little further: never too short
        assert -1e-4 <= mm - want[net] <= (1e-3 if arcs == 0 else 2e-2), net


def test_the_length_elsewhere_of_a_track_drawn_twice_and_across_the_window():
    """A runs off along the line with B beside it: counted from the window's end, and only once."""
    def pair(b):
        for x0, x1 in ((5.0, 80.0), (5.0, 80.0), (60.0, 20.0), (40.0, 90.0)):
            b.track("A", F, WIDTH, (x0, 1.0), (x1, 1.0))
        b.track("B", F, WIDTH, (30.0, 2.0), (70.0, 2.0))
        b.track("B", F, WIDTH, (70.0, 2.0), (70.0, 2.0))         # no length
        b.track("ALONE", F, WIDTH, (0.0, 30.0), (60.0, 30.0))
    got, half = _elsewhere(_board(extra=pair)), 3.0
    first, last = 30.0 + math.sqrt(half ** 2 - 1), 70.0 + math.sqrt(half ** 2 - 1)
    assert got["A"] == pytest.approx(last - first, abs=1e-6)
    assert got["B"] == pytest.approx(70.0 - 30.0 - math.sqrt(half ** 2 - 4), abs=1e-6)
    assert got["ALONE"] == 0.0


def test_the_length_elsewhere_on_a_dense_board_takes_seconds():
    """Forty nets of short pieces and arcs side by side: by areas, minutes."""
    def bus(b):
        for k in range(40):
            y = 0.45 * (k // 2 + 1) * (1 if k % 2 else -1)
            for n in range(60):
                x = 1.0 + 1.5 * n
                b.track(f"N{k}", F, 0.12, (x, y), (x + 1.3, y))
                b.arc(f"N{k}", F, 0.12, (x + 1.3, y), (x + 1.4, y + 0.05), (x + 1.5, y))
    board = _board(extra=bus)
    start = time.perf_counter()
    got = _elsewhere(board)
    took = time.perf_counter() - start
    print(f"{len(board.tracks)} tracks: {took:.2f} s")
    assert took < 60 and min(got.values()) > 40


def test_the_length_elsewhere_reports_many_steps_and_can_be_cancelled(monkeypatch):
    monkeypatch.setattr(K, "_BARS", 5)
    monkeypatch.setattr(K, "_MANY_STEPS", 3)
    board = _board(extra=lambda b: _random_tracks(b, 5, 150, 10, 0.0))
    nets = sorted({t.net for t in board.tracks} - {"SIG", "GND"})
    seen = []
    runner = K._extract._Runner(1, None, seen.append)
    got = K._elsewhere_mm([_cutter(board)], [_places(board)], nets, {"SIG"}, runner)
    assert got == pytest.approx(_elsewhere(board), abs=1e-6)
    assert seen and seen[0].done == 0 and any(p.done == p.total for p in seen)
    with pytest.raises(Cancelled):
        K._elsewhere_mm([_cutter(board)], [_places(board)], nets, {"SIG"},
                        K._extract._Runner(1, lambda: True, None))


@pytest.mark.parametrize("rise", [1e-7, 4e-16])
def test_the_length_elsewhere_of_a_nearly_straight_arc(rise):
    def flat(b):
        b.arc("A", F, WIDTH, (5.0, 1.0), (40.0, 1.0 + rise), (75.0, 1.0))
        b.track("B", F, WIDTH, (5.0, 2.0), (75.0, 2.0))
    assert _elsewhere(_board(extra=flat))["A"] == pytest.approx(75.0 - 30.0 - math.sqrt(8.0), abs=1e-3)


@pytest.mark.parametrize("mid", [None, (60.0, 2.0)])
def test_the_length_elsewhere_sees_a_track_without_length(mid):
    """B is one dot beside A: a track, or an arc, whose ends are the same point."""
    def dot(b):
        b.track("A", F, WIDTH, (40.0, 1.0), (80.0, 1.0))
        if mid is None:
            b.track("B", F, WIDTH, (60.0, 2.0), (60.0, 2.0))
        else:
            b.arc("B", F, WIDTH, (60.0, 2.0), mid, (60.0, 2.0))
    assert _elsewhere(_board(extra=dot))["A"] == pytest.approx(2 * math.sqrt(3.0 ** 2 - 1), abs=1e-6)


def test_a_neighbour_drawn_as_a_circle_is_seen_as_its_two_half_arcs(cache):
    """A 4 mm circle whose near side runs 0.35 mm from the line, its ends on the far side: one arc, or two."""
    a, m, c, d = (15.0, 4.35), (15.0, 0.35), (17.0, 2.35), (13.0, 2.35)

    def one(b):
        b.arc("RING", F, WIDTH, a, m, a)

    def two(b):
        b.arc("RING", F, WIDTH, a, d, m)
        b.arc("RING", F, WIDTH, m, c, a)
    boards = [_board(extra=x) for x in (one, two)]
    got, want = (_rank(b, cache) for b in boards)
    ring, same = (_by_net(r)["RING"] for r in (got, want))
    assert ring.peak_v > 0 and ring.coupled_length_mm > 3
    for name in ("next_v", "fext_v", "peak_v", "error_v", "coupled_length_mm"):
        assert getattr(ring, name) == pytest.approx(getattr(same, name), rel=1e-6), name
    assert got.unseen_bound_v == pytest.approx(want.unseen_bound_v, rel=1e-6)
    assert "RING" in coupled.nets_within_reach(boards[0], _cutter(boards[0]), 14.0, 16.0)


def test_the_length_elsewhere_follows_a_circle():
    """RING beside a wide run of B, both out of the victim's window: all of its 4 mm circle counts."""
    def ring(b):
        b.arc("RING", F, WIDTH, (60.0, 0.0), (64.0, 0.0), (60.0, 0.0))
        b.track("B", F, WIDTH, (40.0, 0.0), (90.0, 0.0))
    assert _elsewhere(_board(extra=ring))["RING"] == pytest.approx(4 * math.pi, abs=1e-6)


def _about(centre, radius, *degrees):
    return [(centre[0] + radius * math.cos(math.radians(a)), centre[1] + radius * math.sin(math.radians(a)))
            for a in degrees]


@pytest.mark.parametrize("radius, degrees, reach_mm", [
    (10.0, (-135, -45, 45), 8.5), (10.0, (-135, -45, 45), 10.0),       # a semicircle
    (20.0, (-150, -80, -10), 8.1)])                                    # a bulge between two far ends
def test_an_arc_is_within_reach_by_its_nearest_point(radius, degrees, reach_mm):
    """8 mm from the line at -90 degrees, between two of the three points that give the arc."""
    board = _board(half=60.0, extra=lambda b: b.arc(
        "ARC", F, WIDTH, *_about((15.0, 8.0 + radius), radius, *degrees)))
    c = _cutter(board)
    assert coupled.nets_within_reach(board, c, 0.0, 30.0, window_mm=2 * reach_mm) == ("ARC",)
    assert coupled.nets_within_reach(board, c, 0.0, 30.0, window_mm=2 * 7.99) == ()


def test_the_nets_within_reach_are_those_of_the_board_asked():
    """The tracks' lines are kept per board: another board, or one made after it is gone, has its own."""
    def asked(net):
        board = _board([(net, 0.3, 5.0, 25.0)], extra=lambda b: b.track(
            "FAR", F, WIDTH, (0.0, 30.0), (30.0, 30.0)))
        c = _cutter(board)
        return [coupled.nets_within_reach(board, c, 0.0, 30.0, window_mm=6.0) for _ in range(2)]
    for net in ("A", "B", "A"):
        assert asked(net) == [(net,)] * 2
    bare = _board()
    assert coupled.nets_within_reach(bare, _cutter(bare), 0.0, 30.0) == ()
