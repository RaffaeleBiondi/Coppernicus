"""SI service, differential pairs (0.7.0): ``solve_pair``'s checks (the pair and every part across it
confirmed, matching receivers, equal drives), its pure pieces, and its flow and files with the coupled
engine replaced by written values. Synthetic boards only."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from coppernicus.engine import synthetic as SY
from coppernicus.engine.board import Board
from coppernicus.engine.si import build as BU
from coppernicus.engine.si import circuit as CI
from coppernicus.engine.si import coupled as CO
from coppernicus.engine.si import stimulus as ST
from coppernicus.engine.si.measure import Edge
from coppernicus.engine.si.sections import Cut, CutCopper
from coppernicus.engine.synthetic import F
from coppernicus.project import Project
from coppernicus.results import SiCornerWaves
from coppernicus.service import ServiceError
from coppernicus.service import si as S
from coppernicus.service import si_group as G
from coppernicus.service import si_pair as SP

LENGTH_MM = 40.0
SWING_V = 1.8
Z0_OHM = 50.0
DELAY_S_PER_M = 6e-9
ERROR_PCT = 0.5                 # the lines' stated extraction error
DOC = 1e-6                      # documents round numbers to 7 significant digits


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    """Every default extraction cache in a temp dir: never the user's cache dir."""
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))


def _board(parts=()):
    """Two microstrips 0.5 mm apart, U3 to U4, over a GND plane; ``parts``: (ref, value, ((pin, net, x, y),
    ...))."""
    b = SY.SyntheticBoard("si_pair", SY.si_stackup())
    for pin, net, y in (("1", "CLK_P", 0.25), ("2", "CLK_N", -0.25)):
        b.square_pad("U3", pin, net, 0.0, y, 0.2, value="DRIVER")
        b.square_pad("U4", pin, net, LENGTH_MM, y, 0.2, value="RECEIVER")
        b.track(net, F, 0.2, (0.0, y), (LENGTH_MM, y))
    SY._si_plane(b, SY.IN1, (-5.0, -5.0, LENGTH_MM + 5.0, 5.0))
    for ref, value, pads in parts:
        for pin, net, x, y in pads:
            b.square_pad(ref, pin, net, x, y, 0.2, value=value)
    return b.snapshot()


R9 = ("R9", "100R", (("1", "CLK_P", 38.0, 0.25), ("2", "CLK_N", 38.0, -0.25)))


def _channel(name, pin, **kw):
    ch = {"name": name, "nets": [name], "reference_nets": {"In1.Cu": [{"net": "GND", "confirmed": True}]},
          "driver": {"pin": f"U3.{pin}", "confirmed": True,
                     "simple": {"r_out_ohm": Z0_OHM, "v_high_v": SWING_V, "edge_10_90_s": 1e-10}},
          "receivers": [{"pin": f"U4.{pin}", "confirmed": True, "simple": {"c_in_f": 0.0}}],
          "stimulus": {"kind": "step", "delay_s": 1e-10, "stop_s": 2e-9}}
    return {**ch, **kw}


def _given(channel):
    """The channel without the keys set to None."""
    return {k: v for k, v in channel.items() if v is not None}


def _project(tmp_path, *, parts=(), pair=None, p=None, n=None, si=None, pairs=None):
    board = tmp_path / "board.kipi.json"
    SY.save_snapshot(_board(parts), board)
    entry = {"name": "CLK", "p": "CLK_P", "n": "CLK_N", "confirmed": True, **(pair or {})}
    data = {"board": board.name,
            "si": {"channels": [_given(_channel("CLK_P", 1, **(p or {}))),
                                _given(_channel("CLK_N", 2, **(n or {})))],
                   "pairs": [entry] if pairs is None else pairs, **(si or {})}}
    path = tmp_path / "p.coppernicus.yml"
    Project.from_dict(data, path).save(path)
    return path


def _solve(path, **kw):
    kw.setdefault("out_dir", Path(path).parent / "out")
    return SP.solve_pair(path, **kw)


# ---------------------------------------------------------------------- the engine, replaced

def _segment(start_mm, end_mm, **kw):
    """One segment of a line's extraction, 50 ohm; ``kw`` changes it."""
    return SimpleNamespace(**{**dict(
        start_mm=start_mm, end_mm=end_mm, delay_s_per_m=DELAY_S_PER_M, estimate_pct=ERROR_PCT,
        estimate_reliable=True, z_ohm=Z0_OHM, layer="F.Cu", width_mm=0.2, blocking=[], kb={},
        next_neighbour=None, next_kb=None, electrically_short=False), **kw})


def _seen_line(net, length_mm):
    """A channel's extraction, one uniform segment: what ``route_line`` and the document read."""
    seg = _segment(0.0, length_mm)
    leg = SimpleNamespace(index=0, track_length_mm=length_mm, segments=[seg], regions=[])
    route = SimpleNamespace(legs=[0], offsets_mm=[0.0], receiver="U4.1" if net == "CLK_P" else "U4.2")
    return SimpleNamespace(name=net, legs=[leg], routes=[route], warnings=[], assumptions=[f"{net} alone"])


class FakeEngine:
    """The coupled engine and the members' extraction with written values: ``z`` the section's impedances,
    ``n_length_mm`` N's length, ``levels`` each driver's; ``calls`` what was asked."""

    def __init__(self, monkeypatch, *, z=None, n_length_mm=LENGTH_MM, levels=None, sections=1, corners=None):
        self.calls, self.length = [], {"CLK_P": LENGTH_MM, "CLK_N": n_length_mm}
        self.z = z or CO.PairZ(45.0, 60.0, 90.0, 30.0, 1.0, 0.5, True)
        self.levels = levels or {}
        self.merge_pct = 0.0
        self.n_sections, self.corners = sections, corners or ["nominal"]
        self.circuits, self.reliable, self.doubts = {}, True, ()
        self.between, self.error_reason = (), ""
        for name in ("_extract_member", "_prepare_member", "_impedances"):
            monkeypatch.setattr(SP, name, getattr(self, name))
        monkeypatch.setattr(G, "couple", self._couple)
        monkeypatch.setattr(G, "build", self._build)
        monkeypatch.setattr(G, "built_lines", lambda r: G.planned_lines(r.plan))
        monkeypatch.setattr(S, "channel_warnings", lambda r: [])

    def _extract_member(self, board, project, m, *rest):
        self.calls.append(("extract", m.plan.name))
        m.extraction, m.estimate = _seen_line(m.plan.name, self.length[m.plan.name]), {"text": "1 cut"}

    def _prepare_member(self, board, project, m, *rest):
        self.calls.append(("prepare", m.plan.name))
        name = m.plan.name
        m.extraction, m.estimate = _seen_line(name, self.length[name]), {"text": "1 cut"}
        m.extraction.legs[0].segments[0].estimate_reliable = self.reliable
        low, high = self.levels.get(name, (0.0, SWING_V))
        stim = ST.step(edge_10_90_s=1e-10, t0_s=1e-10, stop_s=2e-9)
        m.prepared = SimpleNamespace(
            extracted=(None, None, SimpleNamespace(paths=[])), plan=m.plan, extraction=m.extraction,
            stimulus=stim, t_r_s=1e-10, window_stop_s=2e-9,
            corners=list(self.corners), order=[], views={}, ibis=None, ecl=None,
            v_low_v=low, v_high_v=high, warnings=[],
            arrival_s={m.plan.receivers[0]: self.length[name] * 1e-3 * DELAY_S_PER_M},
            waveform_error_pct_of_swing=1.0, estimate=m.estimate)

    def _couple(self, ctx, name, members):
        self.calls.append(("couple", tuple(members)))
        copper = [CutCopper("signal", "CLK_P", "F.Cu", -0.1, 0.1, 1.5, 1.535),
                  CutCopper("neighbour", "CLK_N", "F.Cu", -0.6, -0.4, 1.5, 1.535),
                  CutCopper("reference", "GND", "In1.Cu", -3.0, 3.0, 1.2, 1.235)]
        cut = Cut(copper[0], tuple(copper[1:]), (), (-3.0, 3.0))
        each = 36.0 / max(self.n_sections, 1)
        sections = tuple(CO.CoupledSection(
            k, tuple(CO.MemberSpan(m, 0, 2.0 + k * each, 2.0 + (k + 1) * each, False)
                     for m in ("CLK_P", "CLK_N")), cut, each, nets=("CLK_P", "CLK_N"),
            layers=("F.Cu", "F.Cu"), between=self.between) for k in range(self.n_sections))
        geometry = CO.CoupledGeometry(("CLK_P", "CLK_N"), sections, assumptions=("side by side",))
        return G.Coupled(geometry, tuple(SimpleNamespace(
            error_reliable=not self.error_reason, reason=self.error_reason,
            l_h_per_m=np.eye(2) * Z0_OHM * DELAY_S_PER_M,
            c_f_per_m=np.eye(2) * DELAY_S_PER_M / Z0_OHM) for _ in sections),
                         self.doubts)

    def _impedances(self, matrices):
        return self.z

    def _build(self, ctx, coupled, members, corner, *, across_parts=()):
        """Two lines driven through their matched source resistance, each open at the far end; N's drive
        the complement of P's."""
        elements, nodes, probes = [], [], {}
        assert [m.drive for m in members] == ["own", "inverted"]
        stim = G.view(members[0].channel, corner).stimulus
        for m, s in zip(members, (stim, ST.complement(stim))):
            name, plan = m.name, m.channel.plan
            pwl = CI.Pwl(s.pwl.times_s, tuple(SWING_V * v for v in s.pwl.levels))
            nodes += [f"{name}.src", f"{name}.pad", f"{name}.rx"]
            elements += [CI.VoltageSource(f"V{name}", f"{name}.src", "0", pwl),
                         CI.Resistor(f"R{name}", f"{name}.src", f"{name}.pad", Z0_OHM),
                         CI.TLine(f"T{name}", f"{name}.pad", f"{name}.rx", Z0_OHM,
                                  self.length[name] * 1e-3 * DELAY_S_PER_M)]
            probes[name] = {plan.driver: f"{name}.pad", plan.receivers[0]: f"{name}.rx"}
        for x in across_parts:
            elements.append(CI.Resistor(x.ref, "CLK_P.rx", "CLK_N.rx", x.value))
        circuit = CI.Circuit(tuple(nodes), tuple(elements),
                             tuple(n for d in probes.values() for n in d.values()))
        self.circuits[corner] = circuit
        return SimpleNamespace(circuit=circuit, probes=probes, issues=(), assumptions=("built",), warnings=(),
                               merge_bound_pct_of_swing=self.merge_pct)


@pytest.fixture
def engine(monkeypatch):
    return FakeEngine(monkeypatch)


# ---------------------------------------------------------------------- pure pieces

def test_the_step_error_becomes_a_time_by_the_two_slopes():
    """Ramps of 1 V in 100 ps and 1 V in 200 ps: 1 mV moves the crossings by 0.1 + 0.2 ps."""
    t = np.linspace(0.0, 1e-9, 1001)
    p, n = np.clip((t - 2e-10) / 1e-10, 0, 1), 1.0 - np.clip((t - 2e-10) / 2e-10, 0, 1)
    edge = [Edge("rising", 0.0, 1e-9)]
    assert SP.skew_error_s(t, p, n, edge, 1e-3) == pytest.approx(3e-13, rel=1e-6, abs=0.0)
    assert SP.skew_error_s(t, p, np.ones_like(t), edge, 1e-3) is None
    assert SP.skew_error_s(t, p, n, [], 1e-3) is None


def test_only_the_stretches_where_a_line_runs_alone_add_their_error():
    """40 mm at 6 ns/m and 0.5 %: 36 mm beside the other line leave 4 mm, 0.12 ps; a span of 36 mm of which
    35 mm are coupled leaves 1 mm more; no coupled stretch at all: the whole line."""
    ext = _seen_line("CLK_P", 40.0)
    one_mm = 1e-3 * DELAY_S_PER_M * ERROR_PCT / 100.0
    for coupled, alone in (({0: [(2.0, 38.0, 1.0)]}, 4.0), ({0: [(2.0, 38.0, 35.0 / 36.0)]}, 5.0),
                           ({0: [(2.0, 20.0, 1.0), (20.0, 38.0, 1.0)]}, 4.0), ({}, 40.0),
                           ({0: [(0.0, 40.0, 1.0)]}, 0.0)):
        error, why = SP.delay_error_s(ext, ext.routes[0], coupled)
        assert error == pytest.approx(alone * one_mm, rel=1e-9, abs=1e-24) and why == ""


@pytest.mark.parametrize("change", [{"estimate_reliable": False}, {"estimate_pct": None},
                                    {"delay_s_per_m": None}])
def test_a_stretch_alone_without_a_reliable_error_gives_none(change):
    ext = _seen_line("CLK_P", 40.0)
    vars(ext.legs[0].segments[0]).update(change)
    error, why = SP.delay_error_s(ext, ext.routes[0], {0: [(2.0, 38.0, 1.0)]})
    assert error is None and "CLK_P" in why and "no reliable error" in why
    assert SP.delay_error_s(ext, ext.routes[0], {0: [(0.0, 40.0, 1.0)]}) == (0.0, "")     # all coupled


# ---------------------------------------------------------------------- where P and N run apart

def _lines(p=None, n=None, *, coupled=((2.0, 38.0, 1.0),), length_p=40.0, length_n=40.0, regions=()):
    """:func:`si_pair.apart_sections` of two lines given by their segments (None: one of 50 ohm)."""
    lines = []
    for net, segments, length in (("CLK_P", p, length_p), ("CLK_N", n, length_n)):
        ext = _seen_line(net, length)
        ext.legs[0].segments = segments or ext.legs[0].segments
        ext.legs[0].regions = [{"start_mm": a, "end_mm": b, "kinds": ["pad"]} for a, b in regions]
        lines.append(SP.ApartLine(net, [net], ext, ext.routes[0], {0: list(coupled)}))
    return SP.apart_sections(*lines)


def test_where_the_lines_run_apart_zdiff_is_the_sum_of_their_z0():
    """P 80 ohm at 1 %, N 60 ohm at 2 %: 140 ohm ± 2.0; in common mode 80 and 60 ohm in parallel, whose
    band ends are those of 80.8 // 61.2 and 79.2 // 58.8 ohm."""
    rows = _lines([_segment(0, 40, z_ohm=80.0, estimate_pct=1.0)],
                  [_segment(0, 40, z_ohm=60.0, estimate_pct=2.0)])
    assert [(r.start_mm, r.end_mm, r.uncoupled_p_mm, r.uncoupled_n_mm) for r in rows] == [
        (0.0, 2.0, 2.0, 2.0), (38.0, 40.0, 2.0, 2.0)]
    for r in rows:
        assert r.error_reliable and not r.blocking and not r.listed
        assert r.zdiff_ohm == pytest.approx(140.0, rel=1e-12)
        assert r.zdiff_error_ohm == pytest.approx(2.0, rel=1e-9)
        assert r.zcm_ohm == pytest.approx(80 * 60 / 140, rel=1e-12)
        low, high = 79.2 * 58.8 / (79.2 + 58.8), 80.8 * 61.2 / (80.8 + 61.2)
        assert r.zcm_error_ohm == pytest.approx(max(high - r.zcm_ohm, r.zcm_ohm - low), rel=1e-9)


def test_the_other_line_still_near_is_in_the_error():
    """Kb 0.08 to the other line: its coupling can move Z0 by 1 / sqrt(1 - 4 Kb); a third net's Kb is that
    of a quiet neighbour and adds nothing."""
    near = _lines(*([_segment(0, 40, estimate_pct=0.0, kb={f"neighbour:{x}": 0.08})]
                    for x in ("CLK_N", "CLK_P")))
    assert near[0].zdiff_error_ohm == pytest.approx(100.0 * (1 / 0.68 ** 0.5 - 1), rel=1e-9)
    other = _lines([_segment(0, 40, estimate_pct=0.0, kb={"neighbour:X": 0.08})],
                   [_segment(0, 40, estimate_pct=0.0)])
    assert other[0].zdiff_error_ohm == 0.0
    beyond = _lines([_segment(0, 40, estimate_pct=0.0, next_neighbour="X", next_kb=0.01)],
                    [_segment(0, 40, estimate_pct=0.0)])                 # the other line's is at most that
    assert beyond[0].zdiff_error_ohm == pytest.approx(50.0 * (1 / 0.96 ** 0.5 - 1), rel=1e-9)


@pytest.mark.parametrize("change, words", [
    ({"estimate_reliable": False}, "no reliable error"), ({"estimate_pct": None}, "no reliable error"),
    ({"z_ohm": None}, "no Z0"), ({"blocking": ["no reference"]}, "no reference"),
    ({"electrically_short": True}, "variation"), ({"kb": {"neighbour:CLK_P": 0.3}}, "coupling")])
def test_a_side_without_a_reliable_z0_is_not_judged(change, words):
    row = _lines(None, [_segment(0, 40, **change)])[0]
    said = "; ".join(row.blocking) + row.error_reason
    assert words in said and "CLK_N" in said and (row.blocking or not row.error_reliable)


def test_the_longer_lines_end_has_no_partner():
    """N 5 mm longer, coupled up to 38 mm of both: 5 mm of N where P has ended, named, never a value; under
    the short stretch they are only listed."""
    *_, last = _lines(length_n=45.0)
    assert (last.start_mm, last.end_mm, last.uncoupled_p_mm, last.uncoupled_n_mm) == (40.0, 45.0, 0.0, 5.0)
    assert last.zdiff_ohm is None and "5 mm of CLK_N" in last.blocking[0]
    *_, last = _lines(length_n=40.05)
    assert last.blocking == [] and last.run_mm == pytest.approx(0.05)


def test_the_copper_over_a_pad_and_a_spans_rest_are_listed_with_their_length():
    """A pad gives no line impedance, as on a single line; what a span is longer by than the coupled length
    lies in a section that is judged."""
    rows = _lines([_segment(0.5, 40)], [_segment(0.5, 40)], regions=[(0.0, 0.5)], coupled=[(2.0, 38.0, 0.9)])
    assert [(r.start_mm, r.end_mm, bool(r.listed)) for r in rows] == [
        (0.0, 0.5, True), (0.5, 2.0, False), (2.0, 38.0, True), (38.0, 40.0, False)]
    assert "pad" in rows[0].listed and "coupled section" in rows[2].listed
    assert math.fsum(r.uncoupled_p_mm for r in rows) + 0.9 * 36.0 == pytest.approx(40.0, rel=1e-12)


def test_a_line_longer_past_the_others_end_but_coupled_there_is_listed():
    """Both coupled to their ends, N's span 5 mm longer (a share of 38 / 43): past P's end N is still in the
    coupled section, so nothing lacks a partner; its rest is listed in full."""
    p, n = _seen_line("CLK_P", 40.0), _seen_line("CLK_N", 45.0)
    rows = SP.apart_sections(SP.ApartLine("CLK_P", ["CLK_P"], p, p.routes[0], {0: [(2.0, 40.0, 1.0)]}),
                             SP.ApartLine("CLK_N", ["CLK_N"], n, n.routes[0], {0: [(2.0, 45.0, 38 / 43)]}))
    assert [(r.start_mm, r.end_mm, bool(r.listed), r.blocking) for r in rows] == [
        (0.0, 2.0, False, []), (2.0, 40.0, True, []), (40.0, 45.0, True, [])]
    assert math.fsum(r.uncoupled_n_mm for r in rows) == pytest.approx(2.0 + 5.0, rel=1e-12)


def _odd(segments, spans=((2.0, 38.0, 1.0),), section_z=50.0):
    """:func:`si_pair.differing_stretches` of N, in a section of 90 ohm ± 1 and 30 ± 0.5."""
    n = _seen_line("CLK_N", 40.0)
    n.legs[0].segments = segments
    section = SimpleNamespace(zdiff_ohm=90.0, zcm_ohm=30.0, zdiff_error_ohm=1.0, zcm_error_ohm=0.5)
    return SP.differing_stretches(SP.ApartLine("CLK_N", ["CLK_N"], n, n.routes[0], {0: list(spans)}),
                                  section_z, section)


def test_a_lines_own_z0_shows_what_a_sections_cuts_did_not_see():
    """N has 50 ohm as the section says, but 80 ohm ± 0.4 over 0.5 mm: Zdiff there 90 + 30, ± 1 and 0.4. In
    common mode, two lines of 60 ohm of which one is now 90: 36 ohm."""
    (odd,) = _odd([_segment(0, 20), _segment(20, 20.5, z_ohm=80.0), _segment(20.5, 40)])
    assert (odd.start_mm, odd.end_mm, odd.line) == (20, 20.5, "CLK_N")
    assert odd.zdiff_ohm == pytest.approx(120.0) and odd.zdiff_error_ohm == pytest.approx(1.4)
    assert odd.zcm_ohm == pytest.approx(36.0) and 0.5 < odd.zcm_error_ohm < 0.6
    assert _odd([_segment(0, 40)]) == []
    assert _odd([_segment(0, 1, z_ohm=80.0), _segment(1, 40)]) == []                  # not in the section
    (cut,) = _odd([_segment(0, 2.3, z_ohm=80.0), _segment(2.3, 40)])                  # partly in it
    assert (cut.start_mm, cut.end_mm) == (2.0, 2.3)


def test_a_line_without_a_known_z0_in_a_section_is_said():
    (odd,) = _odd([_segment(0, 20), _segment(20, 21, z_ohm=None), _segment(21, 40)])
    assert odd.error_reliable is False and "CLK_N" in odd.error_reason


def test_a_stretch_cut_into_slivers_is_not_a_short_one():
    """2 mm apart in pieces of 0.05 mm: each is judged, the stretch is 2 mm."""
    cut = [_segment(0.05 * k, 0.05 * (k + 1)) for k in range(40)] + [_segment(2.0, 40.0)]
    rows = [r for r in _lines(cut) if r.end_mm <= 2.0 + 1e-9]
    assert len(rows) == 40 and all(r.run_mm == pytest.approx(2.0) for r in rows)


def test_a_line_alone_beside_a_coupled_part_of_the_other_is_judged_there():
    """P is coupled from 2 mm and N from 4 mm: 2 to 4 mm are 2 mm of N, at the same distance on P."""
    p, n = _seen_line("CLK_P", 40.0), _seen_line("CLK_N", 40.0)
    rows = SP.apart_sections(SP.ApartLine("CLK_P", ["CLK_P"], p, p.routes[0], {0: [(2.0, 38.0, 1.0)]}),
                             SP.ApartLine("CLK_N", ["CLK_N"], n, n.routes[0], {0: [(4.0, 40.0, 1.0)]}))
    assert [(r.start_mm, r.end_mm, r.uncoupled_p_mm, r.uncoupled_n_mm) for r in rows] == [
        (0.0, 2.0, 2.0, 2.0), (2.0, 4.0, 0.0, 2.0), (38.0, 40.0, 2.0, 0.0)]


def test_two_receivers_each_start_one_step_before_their_arrival(tmp_path, monkeypatch):
    """The skew error of the first receiver is no time step for the second, and a None there raises
    nothing."""
    from coppernicus.engine.si import measure as ME
    FakeEngine(monkeypatch)
    starts, real = [], ME.edge_windows
    monkeypatch.setattr(ME, "edge_windows", lambda *a, **k: starts.append(k["delay_s"]) or real(*a, **k))
    monkeypatch.setattr(SP, "skew_error_s", lambda *a: None)
    receivers, once = SP._receivers_at, []

    def twice(w, corner, times, volts, error_v, step_s):
        w.receivers = w.receivers * 2
        once.append(step_s)
        return receivers(w, corner, times, volts, error_v, step_s)
    monkeypatch.setattr(SP, "_receivers_at", twice)
    doc = _solve(_project(tmp_path, pair={"limits": {"skew_max_s": 5e-12}}))
    first, second = doc["pairs"][0]["corners"]["nominal"]["receivers"]
    assert first["skew_error_s"] is None and second["skew_error_s"] is None
    arrival = LENGTH_MM * 1e-3 * DELAY_S_PER_M
    assert starts[0] == starts[1] == pytest.approx(arrival - once[0], rel=1e-9, abs=0.0)
    assert doc["verdict"] == "not_judged"


def _path(*edges):
    """A path of track edges (id, length)."""
    steps = [SimpleNamespace(edge=SimpleNamespace(kind="track", id=i, length_mm=x)) for i, x in edges]
    return SimpleNamespace(steps=steps)


def test_a_path_of_the_circuit_is_put_on_the_legs_it_runs_over():
    """The line is one path over a trunk (edge 1, 10 mm) and an arm (2, 30 mm): two legs. A span of 38 mm of
    which 36 are coupled, from 1 to 39 mm: 9 mm of the trunk and 29 mm of the arm, each by the same share."""
    graph = SimpleNamespace(net="CLK_P")
    line = G.Line(4, graph, _path((1, 10.0), (2, 30.0)))
    plan = SimpleNamespace(legs=[SimpleNamespace(index=k, net="CLK_P", path=_path(e))
                                 for k, e in enumerate(((1, 10.0), (2, 30.0), (3, 5.0)))])
    section = CO.CoupledSection(0, (CO.MemberSpan("CLK_P", 4, 1.0, 39.0, False),
                                    CO.MemberSpan("CLK_N", 0, 2.0, 38.0, True)), None, 36.0)
    geometry = CO.CoupledGeometry(("CLK_P", "CLK_N"), (section,))
    share = pytest.approx(36.0 / 38.0)
    assert SP._coupled_spans(geometry, "CLK_P", plan, [line], [True]) == {
        0: [(1.0, 10.0, share)], 1: [(0.0, 29.0, share)]}
    assert SP._coupled_spans(geometry, "CLK_P", plan, [line], [False]) == {}       # unequal: as if alone
    m = SimpleNamespace(plan=plan, prepared=None)
    plan.routes = [SimpleNamespace(legs=[0, 1], offsets_mm=[0.0, 10.0])]
    assert SP._line_offsets(m, [line]) == {4: 0.0}


def _rx(*pins):
    return SimpleNamespace(name="CH", receivers=[SimpleNamespace(pin=p) for p in pins])


def test_receivers_are_matched_by_their_part():
    assert SP.matched_receivers(_rx("U4.1"), _rx("J1.7")) == [("U4.1", "J1.7")]
    assert SP.matched_receivers(_rx("U4.1", "U5.1"), _rx("U5.2", "U4.2")) == [("U4.1", "U4.2"),
                                                                              ("U5.1", "U5.2")]
    for p, n in ((("U4.1", "U5.1"), ("U4.2",)), (("U4.1", "U5.1"), ("U4.2", "U6.2")),
                 (("U4.1",), ("U4.2", "U5.2"))):
        with pytest.raises(S.ChannelBlocked, match="matched"):
            SP.matched_receivers(_rx(*p), _rx(*n))


def test_a_route_counts_the_track_over_a_pad_at_the_nearest_delay():
    ext = _seen_line("CLK_P", 40.0)
    leg = ext.legs[0]
    leg.segments[0].start_mm = 1.0
    leg.regions = [{"start_mm": 0.0, "end_mm": 1.0}]
    length, delay = SP.route_line(ext, ext.routes[0])
    assert length == 40.0 and delay == pytest.approx(40e-3 * DELAY_S_PER_M, rel=1e-12, abs=0.0)
    leg.segments[0].delay_s_per_m = None
    assert SP.route_line(ext, ext.routes[0]) == (40.0, None)


# ---------------------------------------------------------------------- the part across

def test_a_termination_across_the_pair_is_proposed_and_not_confirmed():
    board = Board(_board([R9, ("R8", "??", (("1", "CLK_P", 30.0, 0.25), ("2", "CLK_N", 30.0, -0.25)))]))
    got = SP.propose_across(board, ["CLK_P"], ["CLK_N"])
    assert got == {"R8": {"from_value": "??", "confirmed": False},
                   "R9": {"resistance_ohm": 100.0, "from_value": "100R", "confirmed": False}}


CONFIRMED = {"R9": {"resistance_ohm": 100.0, "from_value": "100R", "confirmed": True}}


@pytest.mark.parametrize("across, code, words", [
    ({}, "si_not_confirmed", "R9: {resistance_ohm: 100"),
    ({"R9": {**CONFIRMED["R9"], "confirmed": False}}, "si_not_confirmed", "not confirmed"),
    ({"R9": {**CONFIRMED["R9"], "from_value": "120R"}}, "si_value_changed", "100R"),
    ({"R9": {"capacitance_f": 1e-12, "from_value": "100R", "confirmed": True}}, "si_channel_invalid",
     "resistance_ohm"),
    ({"R9": {**CONFIRMED["R9"], "resistance_ohm": 0.0}}, "si_channel_invalid", "shorts"),
    ({**CONFIRMED, "R7": CONFIRMED["R9"]}, "si_channel_invalid", "R7"),
])
def test_a_part_across_that_is_not_confirmed_as_it_is_blocks_the_pair(tmp_path, engine, across, code, words):
    """Found, proposed, and neither used nor left out silently: nothing is solved."""
    path = _project(tmp_path, parts=[R9], pair={"across_parts": across})
    with pytest.raises(ServiceError) as e:
        _solve(path)
    assert e.value.code == code and words in e.value.message
    assert engine.calls == [] and not (tmp_path / "out").exists()


def test_a_confirmed_part_across_is_in_the_circuit_and_in_the_document(tmp_path, engine):
    doc = _solve(_project(tmp_path, parts=[R9], pair={"across_parts": CONFIRMED}))
    (pair,) = doc["pairs"]
    (part,) = pair["across_parts"]
    assert (part["ref"], part["resistance_ohm"], part["pins"]) == ("R9", 100.0, ["R9.1", "R9.2"])
    assert "R9" in {e.name for e in engine.circuits["nominal"].elements}


def test_an_across_part_reaches_the_builder_with_its_pins_on_p_and_n():
    board = Board(_board([R9]))
    (part,) = [p for p in SP.parts_across(board, ["CLK_P"], ["CLK_N"]) if p.ref == "R9"]
    x = SP.AcrossUse(part, "resistor", 100.0).inputs()
    assert isinstance(x, BU.PartInputs)
    assert (x.ref, x.element, x.value, x.pins, x.nets) == ("R9", "R", 100.0, ("R9.1", "R9.2"),
                                                           ("CLK_P", "CLK_N"))


# ---------------------------------------------------------------------- the checks

def test_an_unconfirmed_pair_is_not_solved(tmp_path, engine):
    with pytest.raises(ServiceError) as e:
        _solve(_project(tmp_path, pair={"confirmed": False}))
    assert e.value.code == "si_not_confirmed" and "CLK_P and CLK_N" in e.value.message
    assert engine.calls == []


def test_a_channels_own_problem_blocks_the_pair_and_is_named(tmp_path, engine):
    n = {"receivers": [{"pin": "U4.2", "confirmed": False, "simple": {"c_in_f": 0.0}}]}
    with pytest.raises(ServiceError) as e:
        _solve(_project(tmp_path, n=n))
    assert e.value.code == "si_not_confirmed" and "channel CLK_N" in e.value.message
    assert "U4.2" in e.value.message and engine.calls == []


def test_n_needs_no_stimulus_and_its_own_is_not_used(tmp_path, engine):
    """P without one is refused; N without one runs; N's own, when it differs, is a warning."""
    with pytest.raises(ServiceError, match="channel CLK_P: cannot be simulated: no stimulus"):
        _solve(_project(tmp_path, p={"stimulus": None}))
    (pair,) = _solve(_project(tmp_path, n={"stimulus": None}))["pairs"]
    assert not any("stimulus is not used" in w for w in pair["warnings"])
    (pair,) = _solve(_project(tmp_path, n={"stimulus": {"kind": "step", "stop_s": 3e-9}}))["pairs"]
    assert any("CLK_N's own stimulus is not used" in w for w in pair["warnings"])


def test_drivers_of_different_levels_are_refused_before_any_extraction(tmp_path, engine):
    n = _channel("CLK_N", 2)["driver"]
    n["simple"]["v_high_v"] = 3.3
    path = _project(tmp_path, n={"driver": n})
    with pytest.raises(ServiceError) as e:
        _solve(path)
    assert e.value.code == "si_channel_invalid" and "different levels" in e.value.message
    assert engine.calls == []
    assert _solve(path, extract_only=True)["pairs"][0]["profile"]                 # no drive needed


def test_levels_known_only_once_assembled_are_checked_too(tmp_path, monkeypatch):
    FakeEngine(monkeypatch, levels={"CLK_N": (0.0, 1.7)})
    with pytest.raises(ServiceError) as e:
        _solve(_project(tmp_path))
    assert "different levels at the nominal corner" in e.value.message


def test_a_project_without_pairs_names_the_likely_ones(tmp_path, engine):
    with pytest.raises(ServiceError) as e:
        _solve(_project(tmp_path, pairs=[]))
    assert e.value.code == "invalid_input" and "CLK_P / CLK_N" in e.value.hint
    with pytest.raises(ServiceError, match="no SI pair named X"):
        _solve(_project(tmp_path), pair="X")


@pytest.mark.parametrize("options, kw", [({"target_pct": 5}, {}), ({}, {"target_pct": 5.0})])
def test_the_accuracy_target_is_refused_for_coupled_lines(tmp_path, engine, options, kw):
    path = _project(tmp_path, si={"options": options} if options else None)
    with pytest.raises(ServiceError) as e:
        _solve(path, **kw)
    assert e.value.code == "invalid_input" and "coupled lines" in e.value.message
    assert _solve(path, quick=True)["quick"] is True
    assert _solve(path, target_pct=0)["pairs"]


# ---------------------------------------------------------------------- the run

def test_the_document_of_a_solved_pair(tmp_path, engine):
    limits = {"zdiff_min_ohm": 85, "zdiff_max_ohm": 115, "skew_max_s": 5e-12}
    said = []
    doc = _solve(_project(tmp_path, pair={"limits": limits}), said=lambda n, e: said.append((n, e["text"])))
    assert doc["kind"] == "si_pair" and doc["verdict"] == "pass" and doc["not_judged"] == []
    (pair,) = doc["pairs"]
    sec, *alone_rows = pair["profile"]
    assert [(r["coupled"], r["start_mm"], r["end_mm"], r["zdiff_ohm"], r["verdict"]) for r in alone_rows] == [
        (False, 0.0, 2.0, 2 * Z0_OHM, "pass"), (False, 38.0, 40.0, 2 * Z0_OHM, "pass")]
    assert (sec["start_mm"], sec["end_mm"], sec["layer"]) == (2.0, 38.0, "F.Cu")
    assert sec["gap_mm"] == pytest.approx(0.3) and sec["width_p_mm"] == pytest.approx(0.2)
    assert (sec["zdiff_ohm"], sec["zcm_ohm"], sec["verdict"]) == (90.0, 30.0, "pass")
    assert pair["coupled_length_mm"] == 36.0 and pair["uncoupled_length_p_mm"] == pytest.approx(4.0)
    (rx,) = pair["corners"]["nominal"]["receivers"]
    assert (rx["probe_p"], rx["probe_n"]) == ("U4.1", "U4.2")
    assert rx["v_diff_high_v"] == pytest.approx(SWING_V, rel=1e-3)
    assert rx["v_diff_low_v"] == pytest.approx(-SWING_V, rel=1e-3)
    alone = 2 * 4e-3 * DELAY_S_PER_M * ERROR_PCT / 100.0            # 4 mm of P and 4 mm of N
    assert rx["skew_s"] == pytest.approx(0.0, abs=1e-15)
    assert rx["skew_line_error_s"] == pytest.approx(alone, rel=DOC, abs=0.0)
    assert rx["skew_step_error_s"] >= 0.0
    assert rx["skew_error_s"] == pytest.approx(
        rx["skew_line_error_s"] + rx["skew_step_error_s"], rel=DOC, abs=0.0)
    assert rx["cm_peak_to_peak_v"] <= 1e-4 * SWING_V                       # a symmetric pair
    assert pair["technical_trial"] is True and any("technical trial" in a for a in doc["assumptions"])
    assert "side by side" in pair["assumptions"]
    for key in ("waveform_csv", "waveform_png", "zdiff_png"):
        assert Path(pair[key]).is_file(), key
    assert json.loads(Path(doc["summary_file"]).read_text(encoding="utf-8")) == doc
    assert doc["estimate"]["pairs"][0]["transient"]["steps"] > 0 and doc["mesher"]
    assert any("coupled section" in t for _, t in said) and any("transient" in t for _, t in said)
    assert any("Pair CLK: PASS" in line for line in SP.PR.pair_text(doc))


def test_the_extra_length_of_n_is_the_skew_and_the_delay_difference(tmp_path, monkeypatch):
    """5 mm more on N: 30 ps later, in both, with N less P's sign; over the limit: a fail."""
    FakeEngine(monkeypatch, n_length_mm=LENGTH_MM + 5.0)
    doc = _solve(_project(tmp_path, pair={"limits": {"skew_max_s": 2e-11}}))
    (pair,) = doc["pairs"]
    extra = 5e-3 * DELAY_S_PER_M
    assert pair["length_difference_mm"] == pytest.approx(5.0) and pair["delay_difference_s"] == pytest.approx(
        extra, rel=DOC, abs=0.0)
    (rx,) = pair["corners"]["nominal"]["receivers"]
    assert rx["skew_n_minus_p_s"] == pytest.approx(extra, rel=0.01, abs=0.0)
    assert doc["verdict"] == "fail" and doc["failed"][0]["item"] == "skew_s"


def test_the_lines_error_decides_a_skew_near_its_limit(tmp_path, monkeypatch):
    """30 ps of skew against 30.1 ps: the 4 + 9 mm alone at 0.5 % are 0.39 ps, so it is across the limit; with
    an error that is not reliable there, not judged and the piece named."""
    fake = FakeEngine(monkeypatch, n_length_mm=LENGTH_MM + 5.0)
    path = _project(tmp_path, pair={"limits": {"skew_max_s": 3.01e-11}})
    (v,) = _solve(path)["pairs"][0]["verdicts"]
    assert v["verdict"] == "not_judged" and "straddles" in v["reason"]
    fake.reliable = False
    doc = _solve(path)
    (v,) = doc["pairs"][0]["verdicts"]
    assert doc["verdict"] == "not_judged" and "CLK_P" in v["reason"] and "no reliable error" in v["reason"]


def test_the_bound_of_joined_sections_is_in_the_skews_error(tmp_path, engine):
    path = _project(tmp_path)
    (before,) = _solve(path)["pairs"][0]["corners"]["nominal"]["receivers"]
    engine.merge_pct = 0.5
    corner = _solve(path)["pairs"][0]["corners"]["nominal"]
    assert corner["merge_error_v"] == pytest.approx(0.005 * SWING_V, rel=DOC)
    slope = 0.8 * SWING_V / 1e-10                               # the edge's, on each of the two lines
    assert corner["receivers"][0]["skew_step_error_s"] - before["skew_step_error_s"] == pytest.approx(
        2 * 0.005 * SWING_V / slope, rel=0.01, abs=0.0)


def test_the_waveform_file_holds_the_two_drives_inverted(tmp_path, engine):
    (pair,) = _solve(_project(tmp_path))["pairs"]
    rows = list(csv.DictReader(open(pair["waveform_csv"], encoding="utf-8")))
    first, last = rows[0], rows[-1]
    assert float(first["U4.1_v"]) == pytest.approx(0.0, abs=1e-9)
    assert float(first["U4.2_v"]) == pytest.approx(SWING_V)
    assert float(last["U4.1_v"]) == pytest.approx(SWING_V)
    assert float(last["U4.2_v"]) == pytest.approx(0.0, abs=1e-9)
    assert "U3.1-U3.2_diff_v" in first


def test_extract_only_makes_no_waveform_and_does_not_pass_a_skew_limit(tmp_path, engine):
    path = _project(tmp_path, pair={"limits": {"zdiff_min_ohm": 85, "skew_max_s": 5e-12}})
    doc = _solve(path, extract_only=True)
    (pair,) = doc["pairs"]
    assert {c[0] for c in engine.calls} == {"extract", "couple"}
    assert pair["corners"] == {} and pair["waveform_csv"] == "" and Path(pair["zdiff_png"]).is_file()
    assert doc["verdict"] == "not_judged" and doc["not_judged"][0]["item"] == "skew_s"
    assert "transient" not in doc["estimate"]["pairs"][0]


def test_a_super_quick_run_has_no_verdict_and_its_disclaimer(tmp_path, engine):
    doc = _solve(_project(tmp_path, pair={"limits": {"zdiff_min_ohm": 95}}), super_quick=True)
    assert doc["verdict"] == "not_judged" and doc["super_quick"] is True and doc["disclaimer"]
    assert open(doc["pairs"][0]["waveform_csv"], encoding="utf-8").readline().startswith('"# Super quick')


def test_a_blocked_pair_leaves_the_others(tmp_path, engine):
    pairs = [{"name": "CLK", "p": "CLK_P", "n": "CLK_N", "confirmed": True},
             {"name": "BACK", "p": "CLK_N", "n": "CLK_P", "confirmed": False}]
    doc = _solve(_project(tmp_path, pairs=pairs))
    assert doc["verdict"] == "error" and [p["name"] for p in doc["pairs"]] == ["CLK", "BACK"]
    assert doc["pairs"][1]["error"]["code"] == "si_not_confirmed" and doc["pairs"][0]["corners"]
    assert _solve(_project(tmp_path, pairs=pairs), pair="CLK")["verdict"] == "not_judged"


def test_lines_that_never_run_side_by_side_are_a_warning_not_a_pass(tmp_path, monkeypatch):
    FakeEngine(monkeypatch, sections=0)
    doc = _solve(_project(tmp_path, pair={"limits": {"zdiff_max_ohm": 110}}))
    assert doc["verdict"] == "not_judged"
    (row,) = doc["pairs"][0]["profile"]                    # 40 mm at Z0(P) + Z0(N), inside the limit
    assert (row["coupled"], row["verdict"], row["zdiff_ohm"]) == (False, "pass", 2 * Z0_OHM)
    assert any("side by side nowhere" in w for w in doc["pairs"][0]["warnings"])


def test_coupling_that_is_not_modelled_is_never_a_pass(tmp_path, engine):
    engine.doubts = ("CLK_N crosses CLK_P: not coupled",)
    doc = _solve(_project(tmp_path, pair={"limits": {"zdiff_min_ohm": 80, "skew_max_s": 5e-12}}))
    (pair,) = doc["pairs"]
    assert doc["verdict"] == pair["verdict"] == "not_judged"
    assert {v["item"]: v["verdict"] for v in pair["verdicts"]} == {
        "zdiff_ohm": "pass", "skew_s": "not_judged", "coupling_modelled": "not_judged"}
    assert "CLK_N crosses CLK_P" in doc["not_judged"][-1]["reason"] and engine.doubts[0] in pair["warnings"]


def _array(ref):
    """Four resistors in one part: pins 1 and 8 on P and N, the others on no net."""
    free = [(str(k), "", 36.0 + k, 3.0) for k in range(2, 8)]
    return (ref, "4x100R", (("1", "CLK_P", 38.0, 0.25), *free, ("8", "CLK_N", 38.0, -0.25)))


@pytest.mark.parametrize("extract_only", [False, True])
def test_a_part_of_more_than_two_pins_on_both_lines_is_no_pass(tmp_path, engine, extract_only):
    """What joins the lines inside it is not known: the pair names it and does not pass."""
    limits = {"zdiff_min_ohm": 80} if extract_only else {"zdiff_min_ohm": 80, "skew_max_s": 5e-12}
    path = _project(tmp_path, parts=[_array("RN1")], pair={"limits": limits})
    doc = _solve(path, extract_only=extract_only)
    (pair,) = doc["pairs"]
    assert doc["verdict"] == pair["verdict"] == "not_judged"
    (own,) = [v for v in pair["verdicts"] if v["item"] == "coupling_modelled"]
    assert "RN1 has pins on both lines (RN1.1, RN1.8)" in own["reason"]
    assert any("RN1" in w for w in pair["warnings"])


@pytest.mark.parametrize("other, verdict", [("CLK_N", "not_judged"), ("AUX", "pass")])
def test_a_two_pin_part_that_is_no_r_c_or_l_is_no_pass_across_the_pair(tmp_path, engine, other, verdict):
    """A diode between the lines is not modelled: named, no pass. From one line to another net it is not
    across the pair."""
    y = -0.25 if other == "CLK_N" else 3.0
    diode = ("D1", "ESD", (("1", "CLK_P", 38.0, 0.25), ("2", other, 38.0, y)))
    doc = _solve(_project(tmp_path, parts=[diode], pair={"limits": {"zdiff_min_ohm": 80}}))
    (pair,) = doc["pairs"]
    assert doc["verdict"] == pair["verdict"] == verdict
    named = [v["reason"] for v in pair["verdicts"] if v["item"] == "coupling_modelled"]
    assert len(named) == (other == "CLK_N")
    assert all("D1 (Value ESD) joins CLK_P and CLK_N" in x and x in pair["warnings"] for x in named)


def test_the_pairs_own_ends_may_have_more_pins(tmp_path, engine):
    more = [(ref, value, (("3", "", x, 3.0),)) for ref, value, x in (("U3", "DRIVER", 0.0),
                                                                        ("U4", "RECEIVER", 40.0))]
    doc = _solve(_project(tmp_path, parts=more, pair={"limits": {"zdiff_min_ohm": 80}}))
    assert doc["verdict"] == "pass"


def test_an_unsymmetric_pair_is_a_stated_approximation(tmp_path, monkeypatch):
    FakeEngine(monkeypatch, z=CO.PairZ(45.0, 60.0, 90.0, 30.0, 1.0, 0.5, False))
    doc = _solve(_project(tmp_path, pair={"limits": {"zdiff_min_ohm": 80}}))
    v, *alone = doc["pairs"][0]["verdicts"]
    assert v["verdict"] == doc["verdict"] == "not_judged" and "approximation" in v["reason"]
    assert [x["verdict"] for x in alone] == ["pass", "pass"]             # 100 ohm where the lines run apart


def test_a_run_over_the_step_budget_needs_confirm_large(tmp_path, engine, monkeypatch):
    from coppernicus.engine.si import solve as so
    path = _project(tmp_path)
    monkeypatch.setattr(so, "DEFAULT_MAX_STEPS", 10)
    with pytest.raises(ServiceError) as e:
        _solve(path)
    assert e.value.code == "solve_too_large" and not (tmp_path / "out").exists()
    assert _solve(path, confirm_large=True)["pairs"][0]["corners"]


def test_a_cancelled_run_leaves_no_file(tmp_path, engine):
    with pytest.raises(ServiceError) as e:
        _solve(_project(tmp_path), cancelled=lambda: ("couple", ("CLK_P", "CLK_N")) in engine.calls)
    assert e.value.code == "cancelled" and list(tmp_path.glob("out/*")) == []


def test_the_run_hands_back_its_waves_and_extractions(tmp_path, engine):
    held = S.SiHeld()
    _solve(_project(tmp_path), held=held)
    assert set(held.extractions) == set(held.walks) == {"CLK_P", "CLK_N"}
    assert isinstance(held.waves["CLK"][0], SiCornerWaves)
    assert held.out_dir == tmp_path / "out"


def test_every_corner_is_solved_at_the_accepted_step(tmp_path, monkeypatch):
    fake = FakeEngine(monkeypatch, corners=["typ", "max"])
    doc = _solve(_project(tmp_path))
    corners = doc["pairs"][0]["corners"]
    assert list(corners) == ["typ", "max"] and set(fake.circuits) == {"typ", "max"}
    assert math.isclose(corners["typ"]["step_s"], corners["max"]["step_s"])


# ---------------------------------------------------------------------- the real members

def test_the_members_real_extraction_feeds_the_document(tmp_path, monkeypatch):
    """P and N extracted alone by the real engine at the super quick level; only the coupled part is
    replaced."""
    real = SP._extract_member
    FakeEngine(monkeypatch)
    monkeypatch.setattr(SP, "_extract_member", real)
    doc = _solve(_project(tmp_path), extract_only=True, super_quick=True, workers=1)
    (pair,) = doc["pairs"]
    assert pair["p"]["length_mm"] == pytest.approx(LENGTH_MM, rel=DOC)
    assert 4e-9 * 0.04 < pair["p"]["delay_s"] < 8e-9 * 0.04
    assert pair["delay_difference_s"] == pytest.approx(0.0, abs=2e-3 * pair["p"]["delay_s"])


def test_the_report_page_takes_the_document_and_the_waves_handed_back(tmp_path, engine):
    from coppernicus.report import write_si_pair_report
    held = S.SiHeld()
    doc = _solve(_project(tmp_path, parts=[R9], pair={"across_parts": CONFIRMED,
                                                      "limits": {"zdiff_min_ohm": 85}}), held=held)
    page = write_si_pair_report(doc, tmp_path / "r.html", project=doc["project"],
                                waves={"CLK": [("", w) for w in held.waves["CLK"]]})
    text = page.read_text(encoding="utf-8")
    assert "CLK" in text and "R9" in text and "Zdiff" in text


def test_another_net_between_p_and_n_leaves_the_section_not_judged(tmp_path, engine):
    """Its copper is only held at 0 V in the matrices: the impedances there are shown, never judged, and the
    skew, which comes from them, is no pass either."""
    engine.between = (CO.Between("GUARD", ("CLK_P", "CLK_N"), 3.0),)
    engine.doubts = ("net GUARD lies between CLK_P and CLK_N",)          # as the engine says it
    (pair,) = _solve(_project(tmp_path, pair={"limits": {"zdiff_min_ohm": 80, "skew_max_s": 5e-12}}))["pairs"]
    assert pair["verdict"] == "not_judged" and pair["profile"][0]["zdiff_ohm"] == 90.0
    assert {v["verdict"] for v in pair["verdicts"] if v.get("coupled", True)} == {"not_judged"}
    assert "copper of GUARD lies between P and N over 3 mm" in pair["verdicts"][0]["reason"]


def test_no_reference_and_a_net_between_are_both_said():
    between = (CO.Between("GUARD", ("CLK_P", "CLK_N"), 3.0),)
    assert SP._not_modelled(SimpleNamespace(no_reference=False, between=())) == []
    assert len(SP._not_modelled(SimpleNamespace(no_reference=True, between=between))) == 2


def test_the_reason_of_an_error_that_is_no_bound_is_the_verdicts(tmp_path, engine):
    engine.error_reason = "the gap is below the validated range"
    (pair,) = _solve(_project(tmp_path, pair={"limits": {"zdiff_min_ohm": 80}}))["pairs"]
    v = pair["verdicts"][0]
    assert v["verdict"] == "not_judged" and v["reason"].endswith(": the gap is below the validated range")
