"""What a circuit of several lines needs of one channel (0.7.0): a confirmed part across a pair that the
channel's walk does not cross, and the channel's ends built again with another drive
(``service.si.drive_ends``): inverted, held, one edge."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pytest
from test_si_pair_service import R9, SWING_V, _board, _channel

from coppernicus.engine import synthetic as SY
from coppernicus.engine.board import Board
from coppernicus.engine.si import build as BU
from coppernicus.engine.si import channel as CH
from coppernicus.engine.si import solve as so
from coppernicus.engine.si import stimulus as ST
from coppernicus.project import Project
from coppernicus.service import Session
from coppernicus.service import si as S

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "si"


@pytest.fixture(scope="module", autouse=True)
def _own_folders(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))
        mp.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path_factory.mktemp("ibis")))
        yield


def _prepared(path, channel, across=None):
    """The channel of the project at ``path`` prepared at the super quick level."""
    _, proj, board, _, (plan,), _, _ = S.load_channels(path, [channel], Session(), across_parts=across)
    return S.prepare_channel(board, proj, plan, S.project_stackup(board, proj, "p"),
                             S.project_settings(proj, super_quick=True), None, S.default_cache(), 1, None,
                             None)


def _pair_project(folder, parts=(), **channel):
    SY.save_snapshot(_board(parts), folder / "board.kipi.json")
    path = folder / "p.coppernicus.yml"
    Project.from_dict({"board": "board.kipi.json", "si": {"channels": [_channel("CLK_P", 1, **channel)]}},
                      path).save(path)
    return path


@pytest.fixture(scope="module")
def simple(tmp_path_factory):
    return _prepared(_pair_project(tmp_path_factory.mktemp("simple")), "CLK_P")


@pytest.fixture(scope="module")
def ibis(tmp_path_factory):
    """The IBIS example: a synthetic 3.3 V buffer, three corners."""
    from coppernicus.service import ibis as LIB
    LIB.import_ibis(str(EXAMPLES / "synthetic_io33.ibs"))
    return _prepared(EXAMPLES / "si-ibis.coppernicus.yml", "CLK")


# ---------------------------------------------------------------------- the part across

def test_a_part_across_is_not_walked_through_and_an_assumption_names_it():
    board = Board(_board([R9]))
    through = CH.propose_channel(board, driver="U3.1")
    assert through.nets == ("CLK_P", "CLK_N") and through.across_parts == ()
    p = CH.propose_channel(board, driver="U3.1", across_parts=["R9"])
    assert p.nets == ("CLK_P",) and p.series_parts == p.shunt_parts == ()
    (part,) = p.across_parts
    assert (part.ref, part.role, part.pins, part.nets) == ("R9", "across", ("1", "2"), ("CLK_P", "CLK_N"))
    assert [r.name for r in p.receivers] == ["U4.1"] and not p.blocked
    assert p.assumptions[:-1] == CH.ASSUMPTIONS and "R9 joins CLK_P and CLK_N" in p.assumptions[-1]


def test_a_name_that_is_not_on_the_line_changes_nothing():
    board = Board(_board())
    a, b = (CH.propose_channel(board, driver="U3.1", across_parts=x) for x in ((), ("R9",)))
    assert (a.nets, a.issues, a.assumptions, a.across_parts) == (b.nets, b.issues, b.assumptions, ())


def test_the_plan_the_inputs_and_the_extraction_leave_the_part_out(tmp_path):
    """The line with R9 across it is built alone, R9's pad on it, and says so; without the argument it is
    blocked."""
    path = _pair_project(tmp_path, [R9])
    r = _prepared(path, "CLK_P", {"CLK_P": ["R9"]})
    assert [p.ref for p in r.plan.across_parts] == ["R9"] and r.plan.parts == []
    note = CH.across_note(r.plan.across_parts[0])
    assert note in r.extraction.assumptions and note in r.assumptions
    inputs = r.extracted[2]
    assert inputs.series_parts == inputs.shunt_parts == () and "R9.1" in r.built.pin_nodes
    assert "R9" not in " ".join(e.name for e in r.built.circuit.elements if e.name.startswith("part:"))
    with pytest.raises(S.ChannelBlocked, match="CLK_N"):
        _prepared(path, "CLK_P")


def test_a_part_across_on_a_channel_without_listed_nets_blocks_by_name_unless_given(tmp_path):
    path = _pair_project(tmp_path, [R9], nets=[])
    with pytest.raises(S.ServiceError, match="R9"):
        S.load_channels(path, ["CLK_P"], Session())
    (plan,) = S.load_channels(path, ["CLK_P"], Session(), across_parts={"CLK_P": ["R9"]})[4]
    assert plan.nets == ["CLK_P"]


# ---------------------------------------------------------------------- the stimuli

@pytest.mark.parametrize("stim", [
    ST.step(edge_10_90_s=1e-10, t0_s=1e-10, stop_s=2e-9),
    ST.sequence(bits=[1, 0, 0, 1, 1], ui_s=1e-9, edge_10_90_s=1e-10),
    ST.prbs(order=7, seed=1, bits=12, ui_s=1e-9, edge_10_90_s=1e-10)])
def test_the_complement_is_the_same_edges_inverted(stim):
    c = ST.complement(stim)
    assert [t for t, _ in c.edges] == [t for t, _ in stim.edges]
    assert all({a, b} == {"rising", "falling"} for (_, a), (_, b) in zip(c.edges, stim.edges))
    assert np.allclose(np.add(c.pwl.levels, stim.pwl.levels), 1.0, atol=1e-15)
    assert c.initial_level_fraction_of_swing == 1.0 - stim.initial_level_fraction_of_swing
    assert c.bits is None or all(a + b == 1 for a, b in zip(c.bits, stim.bits))
    assert np.allclose(ST.complement(c).pwl.levels, stim.pwl.levels, atol=1e-15)
    assert ST.complement(c).edges == stim.edges


def test_a_held_level_has_no_edge():
    for level, x in (("low", 0.0), ("high", 1.0)):
        h = ST.hold(level, 2e-9)
        assert h.edges == () and set(h.pwl.levels) == {x}
        ((t, edge),) = ST.driver_edges(h)
        assert t == ST.HOLD_EDGE_S and edge == ("falling" if x else "rising")
    with pytest.raises(ST.StimulusError):
        ST.hold("up", 1e-9)


# ---------------------------------------------------------------------- the ends

def _wave(r, corner, drive, **kw):
    """(times, the driver pad's voltage, the stimulus) of the channel alone with ``drive``."""
    ends, stim = S.drive_ends(r, corner, drive, **kw)
    built = BU.build_channel(r.extracted[2], ends=ends, copper_temp_c=20.0, waveform_error_pct_of_swing=1.0)
    assert built.circuit is not None, built.issues
    v = r.views.get(corner, r)
    acc = so.accept_transient(built.circuit, v.start.h0_s, 3e-9, swing_v=v.v_high_v - v.v_low_v)
    return acc.result.times_s, acc.result.node_voltages_v[built.probes[r.plan.driver]], stim


def test_its_own_drive_gives_the_circuit_already_built(simple, ibis):
    for r, corner in ((simple, "nominal"), (ibis, "typ"), (ibis, "max")):
        v = r.views.get(corner, r)
        ends, stim = S.drive_ends(r, corner)
        assert stim is v.stimulus
        built = BU.build_channel(r.extracted[2], ends=ends, copper_temp_c=20.0,
                                 waveform_error_pct_of_swing=v.waveform_error_pct_of_swing)
        assert built.circuit == v.built.circuit


def test_a_channel_of_simple_ends_answers_for_any_corner(simple):
    assert S.drive_ends(simple, "max", "low")[1] == S.drive_ends(simple, "nominal", "low")[1]


@pytest.mark.parametrize("which, corner", [("simple", "nominal"), ("ibis", "typ"), ("ibis", "min")])
def test_a_held_driver_stays_at_its_level(which, corner, request):
    """Low stays at the low level and high at the high level through the whole run, an open line on it."""
    r = request.getfixturevalue(which)
    v = r.views.get(corner, r)
    swing = v.v_high_v - v.v_low_v
    for drive, level in (("low", v.v_low_v), ("high", v.v_high_v)):
        _, pad, stim = _wave(r, corner, drive)
        assert stim.edges == () and np.ptp(pad) <= 1e-6 * swing
        assert pad[0] == pytest.approx(level, abs=0.02 * swing)


@pytest.mark.parametrize("which, corner", [("simple", "nominal"), ("ibis", "typ"), ("ibis", "max")])
def test_one_edge_either_way_starts_at_its_delay(which, corner, request):
    r = request.getfixturevalue(which)
    v = r.views.get(corner, r)
    mid = 0.5 * (v.v_low_v + v.v_high_v)
    for drive, before, after in (("rise", v.v_low_v, v.v_high_v), ("fall", v.v_high_v, v.v_low_v)):
        t, pad, stim = _wave(r, corner, drive, delay_s=5e-10)
        assert stim.edges == ((5e-10, "rising" if drive == "rise" else "falling"),)
        early = pad[t <= 5e-10]
        assert np.ptp(early) <= 1e-6 * abs(after - before)
        assert (pad[0] > mid) == (before > mid) and (pad[-1] > mid) == (after > mid)


def test_n_of_a_pair_is_the_mirror_of_p(simple):
    """The simple driver is linear: own plus inverted is the swing at every instant."""
    t, own, _ = _wave(simple, "nominal", "own")
    _, inverted, stim = _wave(simple, "nominal", "inverted")
    assert np.max(np.abs(own + inverted - SWING_V)) <= 1e-9 * SWING_V
    assert stim.edges[0][1] == "falling"


def test_an_unknown_drive_is_refused(simple):
    with pytest.raises(ValueError, match="drive must be one of"):
        S.drive_ends(simple, "nominal", "up")
    assert dataclasses.replace(simple).ends_for is simple.ends_for
