"""The coupling at bends that no coupled section holds (``CoupledGeometry.turns``): a steep leg after a turn,
and a stretch under 0.1 mm that a closer pass has. What is stated for it is never under the truth, and it
reaches the noise and the pair's errors. Synthetic boards only."""

from __future__ import annotations

import dataclasses
import math
from types import SimpleNamespace as NS

import numpy as np
import pytest
from shapely.geometry import LineString, box
from test_si_group import channel, confirmed

from coppernicus import pair_results as PR
from coppernicus.engine import synthetic as SY
from coppernicus.engine.si import coupled as cp
from coppernicus.engine.si import crosstalk as K
from coppernicus.engine.si import extract as X
from coppernicus.engine.si.sections import PathCutter
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.synthetic import F
from coppernicus.project import Project
from coppernicus.service import si_crosstalk as XT
from coppernicus.service import si_pair as SP

DRIVE = K.Drive(1.0, 1e-10, "test", False)
QUICK = X.ExtractorSettings(quick=True)


@pytest.fixture(scope="module", autouse=True)
def _own_cache(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))
        mp.setattr(SY.SiLine, "PAD", SY.SiLine.W)
        yield


def members(lines, **kw):
    snap = SY.lines_board("turns", {n: [(F, tuple(map(tuple, pts)))] for n, pts in lines.items()},
                          plane=(-30.0, -30.0, 60.0, 60.0), **kw)
    out = {}
    for k, n in enumerate(lines, 1):
        g = net_graph(snap, n)
        ends = (g.pad_nodes(*pin)[0].id for pin in ((f"D{k}", "1"), (f"R{k}", "1")))
        out[n] = [PathCutter(snap, g, g.path(*ends), ("GND",), SY.si_materials())]
    return out


def cross(a, b):
    return float(a[0] * b[1] - a[1] * b[0])


def beside(points, d):
    """The polyline ``points`` moved sideways by ``d`` (mm, to the left), its corners where the moved sides
    meet; a chamfer with no length left on the inside of the bend is gone, as on a board (the line would cross
    itself)."""
    pts = [np.array(p, dtype=float) for p in points]
    sides = [(a, (b - a) / np.linalg.norm(b - a)) for a, b in zip(pts, pts[1:])]
    sides = [(a + d * np.array([-t[1], t[0]]), t) for a, t in sides]
    while True:
        corners = [sides[0][0]]
        for (a, t), (b, u) in zip(sides, sides[1:]):
            corners.append(a + t * cross(b - a, u) / cross(t, u))
        end = pts[-1] - pts[-2]
        corners.append(pts[-1] + d * np.array([-end[1], end[0]]) / np.linalg.norm(end))
        gone = [k for k, (a, b) in enumerate(zip(corners, corners[1:])) if (b - a) @ sides[k][1] <= 0.0]
        if not gone:
            return [tuple(map(float, p)) for p in corners]
        del sides[gone[0]]


def path(*steps):
    """A polyline from (length, turn before it in degrees)."""
    at, way, out = np.zeros(2), 0.0, [(0.0, 0.0)]
    for length, turn in steps:
        way += math.radians(turn)
        at = at + length * np.array([math.cos(way), math.sin(way)])
        out.append((float(at[0]), float(at[1])))
    return out


def filaments(width, n=6):
    """Where ``n`` equal parts of a strip's current run across it: crowded at its edges."""
    return 0.5 * width * np.cos(math.pi * (np.arange(n) + 0.5) / n)


def side_by_side(d, wa, wb):
    """The coupling per mm of two long parallel strips, ``d`` between their middles; of thin ones
    ln(1 + (2h/d)^2), the same unit as Cm in one dielectric, and as Lm."""
    x = d + filaments(wa)[:, None] - filaments(wb)[None, :]
    return float(np.mean(np.log(1.0 + (2.0 * HEIGHT / x) ** 2)))


def true_coupling(p, q, wa, wb, n=800, ends=0.5):
    """Two straight strips ``HEIGHT`` over a plane in one dielectric, half a width longer at each end (a
    track's round end lies inside; ``ends``: of the first, in widths): the double integral (mm) of 1/r less
    the mirror image's, over all their filaments, the inner one in closed form. The current's part is this
    times the cosine of the angle."""
    (p0, p1), (q0, q1) = (np.array(x, dtype=float) for x in (p, q))
    u, v = ((b - a) / np.linalg.norm(b - a) for a, b in ((p0, p1), (q0, q1)))
    p0, p1, q0, q1 = p0 - ends * wa * u, p1 + ends * wa * u, q0 - 0.5 * wb * v, q1 + 0.5 * wb * v
    length, t = np.linalg.norm(p1 - p0), (np.arange(n) + 0.5) / n
    x = p0 + np.outer(t, p1 - p0) + filaments(wa)[:, None, None] * np.array([-u[1], u[0]])
    y = filaments(wb)[:, None, None, None] * np.array([-v[1], v[0]]) + q0
    along = (x[None] - y) @ v
    off = np.sum((x[None] - y) ** 2, axis=-1) - along ** 2
    far = np.linalg.norm(q1 - q0)

    def inner(rho2):
        rho = np.sqrt(np.maximum(rho2, 1e-12))
        return np.arcsinh((far - along) / rho) + np.arcsinh(along / rho)
    return float(np.sum(inner(off) - inner(off + 4.0 * HEIGHT ** 2))) * length / n / len(filaments(wa)) / len(
        filaments(wb))


#: The middle of a track over the plane of these boards.
HEIGHT = 0.2 + 0.5 * 0.035


def turn(rng, k):
    """A plain corner of 50 to 130 degrees, or one of 90 with a chamfer of 0.05 to 3 mm, to either side."""
    side = rng.choice([-1.0, 1.0])
    if k % 2:
        return path((12.0, 0.0), (12.0, side * rng.uniform(50.0, 130.0)))
    return path((12.0, 0.0), (10 ** rng.uniform(math.log10(0.05), math.log10(3.0)), side * 45.0),
                (12.0, side * 45.0))


def held_out(seed, count):
    """Turns drawn at random: gaps of 0.05 to 1 mm (0.25 to 5 heights), widths of 0.3 to 8 gaps up to 0.7 mm,
    the two lines' widths up to a factor 2 apart."""
    rng, out = np.random.default_rng(seed), []
    for k in range(count):
        gap = 10 ** rng.uniform(math.log10(0.05), 0.0)
        wa = min(0.7, max(0.05, gap * 10 ** rng.uniform(math.log10(0.3), math.log10(8.0))))
        wb = min(0.7, wa * 2.0 ** rng.uniform(-1.0, 1.0))
        a = turn(rng, k)
        out.append((a, beside(a, (gap + 0.5 * (wa + wb)) * rng.choice([-1.0, 1.0])), wa, wb))
    return out


def corner(chamfer, apart):
    """A corner of 90 degrees to the left in two steps, both lines 0.35 mm wide."""
    a = path((12.0, 0.0), (chamfer, 45.0), (12.0, 45.0))
    return a, beside(a, apart), 0.35, 0.35


#: Turns whose steep legs a first rule, which counted them only within reach, put too low: far apart, so that
#: most of a leg's coupling is past the reach.
TOO_LOW_ONCE = [corner(2.6637, 1.3304), corner(2.3929, -0.5734), corner(1.2465, -1.3762),
                corner(0.0925, 1.4817)]
#: Wide lines a second rule put too low by up to 2.5 %: it left out the copper past the centre-line's ends.
WIDE = [(a, beside(a, side * apart), 0.7, 0.7) for a in (path((12.0, 0.0), (12.0, 90.0)),
                                                        path((12.0, 0.0), (0.05, 45.0), (12.0, 45.0)))
        for side in (-1.0, 1.0) for apart in (0.8, 1.29)]


def compared(a, b, wa, wb):
    """(stated for the turns of A and B, the truth, the truth of the pairs of pieces that never come within
    reach), of steep pairs only, and the coupling per mm of the closest section. The stated one is a section's
    coupling by the same law, times the turn's factor and length."""
    g = cp.coupled_geometry(members({"A": a, "B": b}, width={"A": wa, "B": wb}))
    assert g.sections and not any("degrees" in t for t in g.issues), g.issues
    law = {s.index: side_by_side(s.gap_mm("A", "B") + 0.5 * (wa + wb), wa, wb) for s in g.sections}
    stated = math.fsum(t.length_mm * max(law[i] * f for i, f, _ in t.like) for t in g.turns if not t.twice)
    truth = beyond = 0.0
    for p in zip(a, a[1:]):
        for q in zip(b, b[1:]):
            u, v = (np.subtract(x[1], x[0]) / math.dist(*x) for x in (p, q))
            if abs(float(u @ v)) < math.cos(math.radians(45.0)) - 1e-6:
                c = true_coupling(p, q, wa, wb)
                near = LineString(p).distance(LineString(q)) <= 15.0 * 0.2
                truth, beyond = truth + c * near, beyond + c * (not near)
    return stated, truth, beyond, max(law.values())


@pytest.mark.parametrize("a, b, wa, wb", [*held_out(20261223, 30), *TOO_LOW_ONCE, *WIDE])
def test_what_is_stated_for_a_turn_is_not_below_the_truth(a, b, wa, wb):
    """Whole pieces, past the reach too, wide lines close together too."""
    stated, truth, _, _ = compared(a, b, wa, wb)
    assert truth > 0.0 and stated >= truth, (stated, truth)


def passed_twice(seed, count):
    """Stretches at a corner of 5 to 45 degrees between two lines, drawn at random: one of a line's own
    before its corner, from 0 to as long as the lines are apart, and the other line's leg after the corner;
    in every second one that leg starts up to as much earlier, where its copper stays 0.03 mm clear. Widths
    and gaps as in :func:`held_out`."""
    rng, out = np.random.default_rng(seed), []
    for k in range(count):
        gap = 10 ** rng.uniform(math.log10(0.05), 0.0)
        wa = min(0.7, max(0.05, gap * 10 ** rng.uniform(math.log10(0.3), math.log10(8.0))))
        wb = min(0.7, wa * 2.0 ** rng.uniform(-1.0, 1.0))
        apart = gap + 0.5 * (wa + wb)
        a = path((12.0, 0.0), (12.0, rng.uniform(5.0, 45.0)))
        b = beside(a, apart * rng.choice([-1.0, 1.0]))
        mine = [(12.0 - apart * rng.uniform(0.0, cp.TWICE_APART), 0.0), (12.0, 0.0)]
        p, q = np.array(b[1]), np.array(b[2])
        longer = [tuple(p - apart * rng.uniform() * (q - p) / np.linalg.norm(q - p)), b[2]]
        clear = LineString(mine).distance(LineString(longer)) >= 0.5 * (wa + wb) + 0.03
        out.append((mine, longer if k % 2 and clear else b[1:], wa, wb))
    return out


def stated_twice(mine, leg, wa, wb):
    """What a section of the two at their closest distance states for the stretch, by the strips' law."""
    return side_by_side(LineString(mine).distance(LineString(leg)), wa, wb) * math.dist(*mine)


@pytest.mark.parametrize("mine, leg, wa, wb", passed_twice(20261224, 40))
def test_what_is_stated_for_a_stretch_passed_twice_is_not_below_the_truth(mine, leg, wa, wb):
    assert true_coupling(mine, leg, wa, wb, ends=0.0) <= stated_twice(mine, leg, wa, wb)


def test_a_leg_that_runs_on_past_the_corner_is_taken_at_its_distance():
    """A turns by 40 degrees towards B, which has no corner and starts 1 mm further back: from A's track
    before its corner B is closer than across its cuts."""
    a = path((12.0, 0.0), (12.0, 40.0))
    p, q = (np.array(x) for x in beside(a, 0.7)[1:])
    b = [tuple(map(float, x)) for x in (p - (q - p) / np.linalg.norm(q - p), q)]
    g = cp.coupled_geometry(members({"A": a, "B": b}))
    (t,) = [t for t in g.turns if t.twice]
    mine = LineString([(t.at[0].start_mm, 0.0), (min(t.at[0].end_mm, 12.0), 0.0)])
    assert t.distance_mm == pytest.approx(mine.distance(LineString(b)), abs=1e-3)
    assert t.distance_mm < 0.45 and g.issues == () and g.warnings == ()


@pytest.mark.parametrize("wa, wb, gap, others", [
    (0.35, 0.35, 0.10, (0.25, 0.6, 1.5)), (0.12, 0.12, 0.12, (0.4, 1.2)), (0.6, 0.3, 0.08, (0.3, 1.0))])
def test_a_sections_coupling_scaled_to_a_distance_is_not_below_that_solved_there(wa, wb, gap, others):
    """Microstrips, where Cm falls with the distance otherwise than Lm: Kb of the lines ``gap`` apart times
    the factor, against Kb solved at each other gap."""
    def at(x):
        d = x + 0.5 * (wa + wb)
        g = cp.coupled_geometry(members({"A": [(0.0, 0.0), (20.0, 0.0)], "B": [(0.0, d), (20.0, d)]},
                                        width={"A": wa, "B": wb}))
        (s,) = g.sections
        return d, s, cp.coupling(cp.group_matrices(s, QUICK), "A", "B")
    _, near, kb = at(gap)
    for x in others:
        d, s, there = at(x)
        ((_, factor, _),) = cp._like([near], ("A", "B"), ("F.Cu", "F.Cu"), (wa, wb), 0.2, d, ("A", "B"))
        assert factor * (kb.kb + kb.kb_error) >= there.kb, (x, factor * kb.kb / there.kb)
        # Closer than the section, or wider than its lines: nothing bounds it.
        assert cp._like([s], ("A", "B"), ("F.Cu", "F.Cu"), (wa, wb), 0.2, d - 0.01, ("A", "B")) == ()
        assert cp._like([near], ("A", "B"), ("F.Cu", "F.Cu"), (1.1 * wa, wb), 0.2, d, ("A", "B")) == ()


@pytest.mark.parametrize("wa, wb, gap", [
    (0.1, 0.1, 0.1), (0.1, 0.1, 0.8), (0.35, 0.35, 0.35), (0.6, 0.3, 0.08), (0.7, 0.7, 0.1), (0.7, 0.7, 1.0)])
def test_a_section_beside_ground_copper_bounds_a_leg_without_it(wa, wb, gap):
    """GND 0.1 mm beside both lines lowers Kb by 10 to 40 %: scaled alone, such a section would state too
    little for a leg that leaves the copper."""
    d = gap + 0.5 * (wa + wb)

    def fill(b):
        for y in (-0.5 * wa - 6.1, d + 0.5 * wb + 0.1):
            b.zone(SY.SiLine.GND, F, box(1.0, y, 19.0, y + 6.0))

    def solved(extra):
        g = cp.coupled_geometry(members({"A": [(0.0, 0.0), (20.0, 0.0)], "B": [(0.0, d), (20.0, d)]},
                                        width={"A": wa, "B": wb}, extra=extra))
        s = max(g.sections, key=lambda x: x.length_mm)
        return s, cp.group_matrices(s, QUICK)
    s, beside_fill = solved(fill)
    bare = cp.coupling(solved(None)[1], "A", "B").kb
    (like,) = cp._like([s], ("A", "B"), ("F.Cu", "F.Cu"), (wa, wb), 0.2, d, ("A", "B"))
    one = cp.MemberSpan("A", 0, 0.0, 1.0, False), cp.MemberSpan("B", 0, 0.0, 1.0, False)
    turn = cp.Turn(one, 1.0, d, False, (like._replace(section=0),))
    assert cp.coupling(beside_fill, "A", "B").kb < 0.92 * bare
    for names in (("A", "B"), ("B", "A")):
        assert cp.turn_kb(turn, [beside_fill], *names)[0] >= 1.2 * bare


# ---------------------------------------------------------------------- what blocks, what counts

STEP_OFF = 3e-4                                        # a corner off its place by a rounding of the drawing


@pytest.mark.parametrize("steps, off, twice", [
    ([(12.0, 0.0), (12.0, 45.0)], STEP_OFF, True), ([(12.0, 0.0), (12.0, 45.0)], 0.0, False),
    ([(12.0, 0.0), (1.0, 45.0), (12.0, 45.0)], 0.0, False), ([(12.0, 0.0), (12.0, 90.0)], 0.0, False)],
    ids=["mitre off", "mitre", "two of 45", "90"])
def test_a_turn_is_counted_and_said_but_no_issue(steps, off, twice):
    """An exact mitre of 45 degrees has nothing outside its sections. The distance is the one to the other
    line, not across the cut, where it is more."""
    a = path(*steps)
    b = beside(a, 0.7)
    b[1] = (b[1][0] + off, b[1][1])
    g = cp.coupled_geometry(members({"A": a, "B": b}))
    assert g.issues == () and g.warnings == ()
    passed = [t for t in g.turns if t.twice]
    assert bool(passed) == twice
    for t in passed:
        assert 0.0 < t.length_mm <= 0.7 * 0.829 and t.distance_mm == pytest.approx(0.7, abs=1e-3)
    assert bool(g.turns) == (off > 0.0 or steps[-1][1] == 90.0 or len(steps) == 3)
    assert any("at bends of A and B" in t and "mm" in t for t in g.assumptions) == bool(g.turns)


def test_a_stretch_longer_than_the_lines_are_apart_is_a_warning(monkeypatch):
    a = path((12.0, 0.0), (12.0, 45.0))
    b = beside(a, 0.7)
    b[1] = (b[1][0] + STEP_OFF, b[1][1])
    lines = members({"A": a, "B": b})
    (t,) = [t for t in cp.coupled_geometry(lines).turns if t.twice]
    for share, warned in ((1.01, False), (0.99, True)):
        monkeypatch.setattr(cp, "TWICE_APART", share * t.length_mm / t.distance_mm)
        g = cp.coupled_geometry(lines)
        assert bool(g.warnings) == warned and any(x.twice for x in g.turns) != warned
    assert "same stretch of B twice" in g.warnings[0] and "longer than the two are apart" in g.warnings[0]


@pytest.mark.parametrize("b, words", [
    ([(0.0, 6.0), (6.0, 6.0), (10.0, 0.5)], "more than 45 degrees"),
    ([(0.0, 4.0), (4.0, 4.0), (8.0, -4.0)], "crosses"),
    ([(0.0, 0.9), (6.0, 0.9), (6.0, 0.5)], "more than 45 degrees")],
    ids=["closing in", "crossing", "closer than beside"])
def test_a_crossing_and_a_leg_that_no_section_is_as_close_as_still_block(b, words):
    g = cp.coupled_geometry(members({"A": [(0.0, 0.0), (20.0, 0.0)], "B": b}))
    assert any(words in t for t in g.issues) and not g.turns


def test_a_leg_is_bounded_by_the_section_that_comes_as_close_only():
    """B dips to 0.5 mm over 0.4 mm, a section of its own: its legs there count by that one, not by the one of
    0.9 mm."""
    g = cp.coupled_geometry(members({"A": [(0.0, 0.0), (20.0, 0.0)], "B": [
        (0.0, 0.9), (6.0, 0.9), (6.0, 0.5), (6.4, 0.5), (6.4, 6.0)]}))
    dip = next(s.index for s in g.sections if s.gap_mm("A", "B") + SY.SiLine.W < 0.6)
    assert g.issues == () and [[x.section for x in t.like] for t in g.turns] == [[dip], [dip]]


def test_the_noise_of_a_turn():
    """Both ends' noise doubled; a drive that is not known gives none; a member that does not switch adds
    nothing."""
    a = path((12.0, 0.0), (12.0, 90.0))
    g = cp.coupled_geometry(members({"A": a, "B": beside(a, 0.7)}))
    m = cp.section_matrices(g.sections, QUICK)
    got = K.turns_open_end_v(g, m, "A", {"B": DRIVE})
    want = 0.0
    for t in g.turns:
        kb, slow = cp.turn_kb(t, m, "A", "B")
        assert max(cp.coupling(x, "A", "B").kb for x in m) < kb < 0.1
        want += 4.0 * kb * 2.0 * slow * t.length_mm * 1e-3 / DRIVE.rise_s
    assert got == pytest.approx(want) and 0.0 < got < 0.1
    assert K.turns_open_end_v(g, m, "A", {"B": None}) is None and K.turns_open_end_v(g, m, "A", {}) == 0.0
    leg, twice = (K.turns_open_end_v(dataclasses.replace(g, turns=(g.turns[0]._replace(twice=x),)), m, "A",
                                     {"B": DRIVE}) for x in (False, True))
    assert twice == leg > 0.0


# ---------------------------------------------------------------------- the verdicts, solved

def _project(folder, lines, **si):
    SY.save_snapshot(SY.lines_board("turns", lines, plane=(-10.0, -10.0, 30.0, 30.0)),
                     folder / "board.kipi.json")
    path_ = folder / "p.coppernicus.yml"
    Project.from_dict({"board": "board.kipi.json", "si": {
        "channels": [confirmed(channel(k, n)) for k, n in enumerate(lines, 1)], **si}}, path_).save(path_)
    return path_


def _bent(names):
    a = path((8.0, 0.0), (1.0, 45.0), (8.0, 45.0))
    b = beside(a, 0.7)
    return {n: [(F, tuple(pts))] for n, pts in zip(names, (a, b))}


def test_a_group_with_a_bend_passes_on_the_whole_noise_only(tmp_path, monkeypatch):
    """A limit just above what it would state without the turns passes there, and not with them."""
    def run(limit):
        folder = tmp_path / f"{limit:.6f}"
        folder.mkdir(exist_ok=True)
        p = _project(folder, _bent(("VIC", "AGG")), crosstalk=[
            {"name": "G", "victim": "VIC", "limits": {"noise_peak_v": limit},
             "other_nets": {"swing_v": 1.0, "edge_10_90_s": 1e-10, "confirmed": True}}])
        (g,) = XT.solve_crosstalk(p, quick=True, out_dir=folder / "out", workers=1)["groups"]
        (v,) = [v for v in g["verdicts"] if v["item"] == "noise_peak_v"][:1]
        return g["noise"], v["verdict"]
    noise, verdict = run(0.9)
    assert verdict == "pass"
    with monkeypatch.context() as mp:
        mp.setattr(XT, "turns_open_end_v", lambda *a: 0.0)
        bare, _ = run(0.9)
        limit = bare["total_v"] + 0.1 * (noise["total_v"] - bare["total_v"])
        assert run(limit)[1] == "pass"
    assert noise["total_v"] > bare["total_v"] and noise["pads_vias_v"] > bare["pads_vias_v"]
    assert noise["simulated_v"] == bare["simulated_v"]
    assert run(limit)[1] == "not_judged"


def test_a_pair_with_a_bend_has_it_in_the_skews_error_and_does_not_pass(tmp_path, monkeypatch):
    """The sections keep their values and verdicts, Zdiff at the bend is an open point: the pair is not judged
    under limits that all else clears. The skew has the most the bend can add in its error."""
    def run():
        p = _project(tmp_path, _bent(("CP", "CN")), pairs=[
            {"name": "CLK", "p": "CP", "n": "CN", "confirmed": True,
             "limits": {"zdiff_min_ohm": 40.0, "zdiff_max_ohm": 200.0, "skew_max_s": 1e-9}}])
        (pair,) = SP.solve_pair(p, quick=True, out_dir=tmp_path / "out")["pairs"]
        (z,) = [x for x in pair["profile"] if x["coupled"]]
        (rx,) = pair["corners"]["nominal"]["receivers"]
        return pair, z, rx, {v["item"]: v for v in pair["verdicts"]}
    pair, z, rx, said = run()
    with monkeypatch.context() as mp:
        mp.setattr(SP, "_add_turns", lambda w: None)
        pair0, z0, rx0, said0 = run()
    assert pair0["verdict"] == "pass" and {v["verdict"] for v in said0.values()} == {"pass"}
    assert (z["zdiff_ohm"], z["zdiff_error_ohm"]) == (z0["zdiff_ohm"], z0["zdiff_error_ohm"])
    assert rx["skew_s"] == rx0["skew_s"] and rx["skew_line_error_s"] > rx0["skew_line_error_s"]
    assert rx["skew_error_s"] == pytest.approx(rx["skew_step_error_s"] + rx["skew_line_error_s"])
    assert pair["verdict"] == "not_judged" and said["zdiff_ohm"]["verdict"] == "pass"
    held = [v for v in said.values() if v["verdict"] == "not_judged"]
    assert {v["item"] for v in held} == {"skew_s", PR.COUPLING_ITEM}
    assert all(PR.BENDS in v["reason"] and "Zdiff at the bend is not known" in v["reason"] for v in held)
    assert any(PR.BENDS in t for t in pair["warnings"])
    assert said[PR.COUPLING_ITEM]["reason"].endswith("the coupled sections' own Zdiff is inside the limits")
    # one corner in two steps, 8 to 9 mm along the line: the stretch before it and the one after it
    assert "2 stretch(es) of CP, at 5.15 to 8.00 mm (2.85 mm long), 9.00 to 11.85 mm" in said[
        PR.COUPLING_ITEM]["reason"]


def test_the_skews_part_of_a_turn_is_all_of_it_on_both_lines(monkeypatch):
    """Kb 0.02 over 0.5 mm at 7 ns/m: 4 Kb of the delay of that length, per turn."""
    def spans(p0, p1, n0, n1):
        return cp.MemberSpan("P", 0, p0, p1, False), cp.MemberSpan("N", 0, n0, n1, False)
    monkeypatch.setattr(cp, "turn_kb", lambda *a: (0.02, 7e-9))
    monkeypatch.setattr(SP, "_line_offsets", lambda m, lines: {0: 1.0})
    turns = tuple(cp.Turn(spans(*x), 0.5, 0.3, False, (cp.Like(0, 1.0, 0.0),))
                  for x in ((9.0, 10.0, 10.0, 11.0), (12.0, 12.5, 12.0, 12.5)))
    p, n = (NS(plan=NS(name=x)) for x in "PN")
    w = NS(members=[p, n], p=p, lines={"P": [], "N": []}, turn_delay_s=0.0, open_points=[], warnings=[],
           coupled=NS(matrices=(), geometry=NS(turns=turns)))
    SP._add_turns(w)
    assert w.turn_delay_s == pytest.approx(2 * 4.0 * 0.02 * 7e-9 * 0.5e-3)
    assert w.open_points == w.warnings
    assert ("2 stretch(es) of P, at 10.00 to 11.00 mm (1.00 mm long), 13.00 to 13.50 mm (0.50 mm long)"
            in w.open_points[0])


def test_the_open_point_says_how_the_sections_stand_to_the_limits():
    def said(*own):
        return PR._sections_own([{"item": "zdiff_ohm", "coupled": True, "section": k, "verdict": v}
                                 for k, v in enumerate(own)]
                                + [{"item": "zdiff_ohm", "coupled": False, "section": 9, "verdict": "fail"},
                                   {"item": "zcm_ohm", "coupled": True, "section": 0, "verdict": "fail"}])
    assert said() == []
    assert said("pass", "pass") == ["the coupled sections' own Zdiff is inside the limits"]
    assert said("fail", "pass", "not_judged", "pass") == [
        "the coupled sections' own Zdiff: 1 outside the limits, 1 not judged, 2 inside"]
