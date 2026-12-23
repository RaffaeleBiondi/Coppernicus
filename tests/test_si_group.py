"""The step that the crosstalk and the pair services share (``service.si_group``, 0.7.0), with the real engine
on synthetic boards of parallel lines: the coupled run against the exact solution of a symmetric pair
(``si_refs.crosstalk``), the path numbers, and the doubts that keep a verdict from passing."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest
from si_refs import crosstalk as xt
from si_refs import lattice

from coppernicus.engine import synthetic as SY
from coppernicus.engine.si.coupled import Between
from coppernicus.engine.synthetic import F
from coppernicus.project import Project
from coppernicus.service import Session
from coppernicus.service import si as S
from coppernicus.service import si_group as G

R_OUT, SWING_V, EDGE_10_90_S = 50.0, 1.0, 1e-10
LENGTH_MM, PITCH = 30.0, 0.7
STEP = {"kind": "step", "stop_s": 2e-10}


@pytest.fixture(scope="module", autouse=True)
def _own_cache(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))
        yield


def channel(k, net, **over):
    """Channel ``net`` of a ``lines_board``: line k (from 1), an open receiver."""
    return {"name": net, "reference_nets": ["GND"], "stimulus": STEP,
            "driver": {"pin": f"D{k}.1", "confirmed": True,
                       "simple": {"r_out_ohm": R_OUT, "v_high_v": SWING_V, "edge_10_90_s": EDGE_10_90_S}},
            "receivers": [{"pin": f"R{k}.1", "confirmed": True, "simple": {"c_in_f": 0.0},
                           "thresholds": {"vinl_v": 0.3, "vinh_v": 0.7}}], **over}


def confirmed(ch):
    return dict(ch, reference_nets=[{"net": n, "confirmed": True} for n in ch["reference_nets"]])


def write_project(folder, lines, **si):
    """The project of a ``lines_board`` of ``lines`` with a channel per net; its path."""
    SY.save_snapshot(SY.lines_board("si_group", lines, extra=si.pop("extra", None)),
                     folder / "board.kipi.json")
    channels = si.pop("channels", None) or [channel(k, n) for k, n in enumerate(lines, 1)]
    path = folder / "p.coppernicus.yml"
    Project.from_dict({"board": "board.kipi.json",
                       "si": {"channels": [confirmed(c) for c in channels], **si}}, path).save(path)
    return path


def parallel(*nets, length=LENGTH_MM, pitch=PITCH):
    return {n: [(F, ((0.0, k * pitch), (length, k * pitch)))] for k, n in enumerate(nets)}


#: The pads of these boards: as wide as the track, so an end is a line's end and the reference has no pads.
SMALL_PAD = SY.SiLine.W


@pytest.fixture(scope="module", autouse=True)
def _small_pads():
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SY.SiLine, "PAD", SMALL_PAD)
        yield


def prepared(path, *names, **level):
    _, proj, board, _, plans, blocked, _ = S.load_channels(path, names, Session())
    assert blocked == []
    ctx = G.Context(board, proj, S.project_stackup(board, proj, "p"),
                    S.project_settings(proj, **(level or {"quick": True})), S.default_cache(), 1)
    rs = [S.prepare_channel(board, proj, p, ctx.stackup, ctx.settings, None, ctx.cache, 1, None, None)
          for p in plans]
    return ctx, rs


def couple(ctx, rs):
    return G.couple(ctx, "g", {r.plan.name: (r.plan, G.built_lines(r)) for r in rs})


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    ctx, rs = prepared(write_project(tmp_path_factory.mktemp("pair"), parallel("VIC", "AGG")), "VIC", "AGG")
    return ctx, rs, couple(ctx, rs)


def _run(ctx, coupled, members, **kw):
    built = G.build(ctx, coupled, members, "nominal")
    acc = G.run(ctx, "g", built, members, "nominal", stop_s=G.window_s(members),
                quiet_probes=[built.probes["VIC"]["R1.1"]], **kw)
    return built, acc


@pytest.mark.parametrize("held, drive", [("low", "rise"), ("high", "fall")])
def test_the_noise_of_a_run_is_the_exact_solution_of_the_pair(pair, held, drive):
    """Both lines behind 50 ohm, both ends open, the victim held: near and far noise against the exact even
    and odd modes, over the whole line (the 0.35 mm in the pads is not coupled in the circuit)."""
    ctx, (vic, agg), coupled = pair
    members = [G.Member(vic, held), G.Member(agg, drive)]
    built, acc = _run(ctx, coupled, members)
    (sec,), (m,) = coupled.geometry.sections, coupled.matrices
    ell, c = (0.5 * (a + a[::-1, ::-1]) for a in (m.l_h_per_m, m.c_f_per_m))
    assert np.allclose(ell, m.l_h_per_m, rtol=5e-3, atol=0.0)
    t = acc.result.times_s
    v0, v1 = (0.0, SWING_V) if drive == "rise" else (SWING_V, 0.0)
    ends = xt.PiTermination(R_OUT), xt.PiTermination(1e9)
    want = xt.symmetric_pair_voltages(
        t, l_h_per_m=ell, c_f_per_m=c, length_m=LENGTH_MM * 1e-3, near=ends[0], far=ends[1],
        source=lattice.Ramp(v0_v=v0, v1_v=v1, t0_s=0.0, rise_s=EDGE_10_90_S / 0.8))
    got = G.waves(built, acc, "VIC", ["D1.1", "R1.1"])
    level = 0.0 if held == "low" else SWING_V
    for pin, exact in (("D1.1", want.near_2_v), ("R1.1", want.far_2_v)):
        noise = got[pin] - level
        assert noise[0] == pytest.approx(0.0, abs=1e-6)
        peak, true = max(noise, key=abs), max(exact, key=abs)
        assert abs(true) > 0.02 and peak == pytest.approx(true, rel=0.05), pin
    assert acc.peak_v == pytest.approx(np.abs(got["R1.1"] - level).max())
    assert 0.0 < acc.peak_error_v < 0.1 * acc.peak_v
    assert sec.length_mm == pytest.approx(LENGTH_MM - SY.SiLine.PAD, abs=0.02)


def test_a_later_run_reuses_the_step_and_scales_its_error_with_the_peak(pair, monkeypatch):
    from coppernicus.engine.si import solve as so
    ctx, (vic, agg), coupled = pair
    _, first = _run(ctx, coupled, [G.Member(vic, "low"), G.Member(agg, "rise")])
    _, later = _run(ctx, coupled, [G.Member(vic, "high"), G.Member(agg, "fall")], first=first)
    assert later.reused and later.step_s == first.step_s
    assert later.peak_v == pytest.approx(first.peak_v, rel=1e-3)
    monkeypatch.setattr(so, "reuse_transient", lambda *a, **k: dataclasses.replace(
        later, peak_v=3.0 * first.peak_v, peak_error_v=first.peak_error_v))
    _, scaled = _run(ctx, coupled, [G.Member(vic, "high"), G.Member(agg, "fall")], first=first)
    assert scaled.peak_error_v == pytest.approx(3.0 * first.peak_error_v)


def test_the_estimate_counts_the_first_pair_and_the_later_runs(pair):
    ctx, (vic, agg), coupled = pair
    members = [G.Member(vic, "low"), G.Member(agg, "rise", 2e-10)]
    built = G.build(ctx, coupled, members, "nominal")
    h0, stop = G.start_step_s(ctx, built, members, "nominal"), G.window_s(members)
    assert stop == pytest.approx(max(vic.window_stop_s, agg.window_stop_s) + 2e-10, rel=1e-6, abs=0.0)
    one, four = (G.transient_estimate(built, h0, stop, n) for n in (1, 4))
    assert one["steps"] == four["steps"] > 0 and one["steps_later_runs"] == 0
    assert four["steps_later_runs"] == pytest.approx(3 * stop / h0, abs=3) and "3 later run" in four["text"]
    assert not four["exceeds_steps"] and set(four) >= {"exceeds_memory", "memory_bytes", "time_s"}


def test_the_merge_bound_in_volts_is_at_the_largest_swing_that_moves(pair):
    _, (vic, agg), coupled = pair
    built = dataclasses.make_dataclass("B", ["merge_bound_pct_of_swing"])(0.5)
    big = dataclasses.replace(agg, v_high_v=3.0)
    assert G.merge_error_v(built, [G.Member(vic, "low"), G.Member(big, "rise")], "nominal") == \
        pytest.approx(0.015)
    assert G.merge_error_v(built, [G.Member(dataclasses.replace(vic, v_high_v=9.0), "low"),
                                   G.Member(big, "rise")], "nominal") == pytest.approx(0.015)


# ---------------------------------------------------------------------- the paths

def test_the_paths_are_numbered_as_the_circuits(pair):
    ctx, rs, coupled = pair
    for r in rs:
        lines, legs = G.built_lines(r), G.planned_lines(r.plan)
        assert [x.index for x in lines] == [p.index for p in r.extracted[2].paths] == [0]
        assert [x.path.track_length_mm for x in lines] == [x.path.track_length_mm for x in legs]


def test_a_coupling_of_other_paths_is_refused(pair):
    ctx, (vic, agg), coupled = pair
    members = [G.Member(vic, "low"), G.Member(agg, "rise")]
    (sec,) = coupled.geometry.sections

    def moved(**over):
        spans = (sec.spans[0], sec.spans[1]._replace(**over))
        g = dataclasses.replace(coupled.geometry, sections=(dataclasses.replace(sec, spans=spans),))
        return dataclasses.replace(coupled, geometry=g)
    for wrong in (moved(path=1), moved(end_mm=LENGTH_MM + 1.0)):
        with pytest.raises(RuntimeError, match="AGG, path"):
            G.build(ctx, wrong, members, "nominal")
    with pytest.raises(RuntimeError, match="were coupled, not those of"):
        G.build(ctx, coupled, members[::-1], "nominal")


def test_lines_with_other_numbers_keep_them(pair):
    ctx, (vic, agg), _ = pair
    lines = [x._replace(index=2) for x in G.built_lines(agg)]
    got = G.couple(ctx, "g", {"VIC": (vic.plan, G.built_lines(vic)), "AGG": (agg.plan, lines)})
    assert [x.path for x in got.geometry.sections[0].spans] == [0, 2]
    assert got.geometry.remainder_mm("AGG", 2) == pytest.approx(SY.SiLine.PAD, abs=0.02)


# ---------------------------------------------------------------------- the doubts

def test_errors_that_are_no_bound_are_a_doubt(pair):
    _, _, coupled = pair
    sure = [dataclasses.replace(m, error_reliable=True) for m in coupled.matrices]
    assert G._doubts(["VIC"], coupled.geometry, sure) == ()
    open_ = [dataclasses.replace(m, error_reliable=False, reason="") for m in coupled.matrices]
    (text,) = G._doubts(["VIC"], coupled.geometry, open_)
    assert "not a bound on 1 of 1 coupled section(s)" in text and text.endswith("beside AGG")
    (text,) = G._doubts(["VIC"], coupled.geometry, [dataclasses.replace(m, reason="why") for m in open_])
    assert text.endswith("beside AGG (why)")


def test_a_net_in_between_is_named_and_a_doubt_only_between_two_others(pair):
    """Between the victim and a member it is counted, not doubted (service.si_crosstalk)."""
    _, _, coupled = pair
    section = coupled.geometry.sections[0]
    issue = "net MID lies between {} and {} over 1.000 mm of VIC: it is held at 0 V"
    for a, b, nets, doubts in (("VIC", "AGG", ("MID",), 0), ("AGG", "OTHER", (), 1)):
        geometry = dataclasses.replace(
            coupled.geometry, issues=(issue.format(a, b),),
            sections=(dataclasses.replace(section, between=(Between("MID", (a, b), 1.0),)),))
        assert G.lines_between(geometry, "VIC", "AGG") == nets
        assert len(G._doubts(["VIC"], geometry, coupled.matrices[:1])) == doubts


def test_an_aggressor_that_crosses_the_victim_is_a_doubt(tmp_path):
    """Beside the victim for 10 mm, then across it: the crossing is in no section."""
    lines = {"VIC": [(F, ((0.0, 0.0), (30.0, 0.0)))],
             "AGG": [(SY.B, ((5.0, 0.7), (15.0, 0.7), (15.0, -8.0)))]}
    ctx, rs = prepared(write_project(tmp_path, lines), "VIC", "AGG", super_quick=True)
    assert any(d.startswith("coupling that may be missing: AGG crosses VIC") for d in couple(ctx, rs).doubts)
