"""A differential pair as the victim of ``si crosstalk`` (0.7.0), and a pair as an aggressor, with the real
engine on small synthetic boards at the quick level: the noise on P, on N and on their difference, the
aggressors that move apart, and the couplings on either line that must hold a pass back."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from si_ngspice import needs_ngspice, run_ngspice
from test_si_crosstalk_real import OTHER, STRIP, solve
from test_si_group import EDGE_10_90_S, LENGTH_MM, R_OUT, SWING_V, channel, confirmed

from coppernicus import crosstalk_results as X
from coppernicus.engine import synthetic as SY
from coppernicus.engine.si import coupled
from coppernicus.engine.si.spice_export import SpiceNetlist
from coppernicus.project import Project
from coppernicus.service import ServiceError
from coppernicus.service import si as S
from coppernicus.service.si_crosstalk import solve_crosstalk

PITCH = 0.35
QUAD = ("A", "P", "N", "B")
PAIR = {"name": "PAIR", "p": "P", "n": "N", "confirmed": True}
DIFF = "R2.1 - R3.1"


@pytest.fixture(scope="module", autouse=True)
def _own_cache(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))
        mp.setattr(SY.SiLine, "PAD", 0.2)
        yield


def strips(nets, spans=None, pitch=PITCH):
    """Striplines side by side, each over its (start, end) of ``spans`` or the whole length."""
    spans = spans or {}
    return {n: [(SY.IN2, tuple((x, k * pitch) for x in spans.get(n, (0.0, LENGTH_MM))))]
            for k, n in enumerate(nets)}


def project(folder, nets=QUAD, *, pair=None, lines=None, extra=None, pairs=None, without=(),
            planes=STRIP["planes"], **group):
    """Striplines ``nets`` with a channel each but for ``without``, the pair PAIR and the group G on it."""
    lines = lines or strips(nets)
    board = SY.lines_board("si_xt_pair", lines, extra=extra, planes=planes)
    SY.save_snapshot(board, folder / "board.kipi.json")
    channels = [confirmed({k: v for k, v in channel(i, n).items() if k != "stimulus"})
                for i, n in enumerate(lines, 1) if n not in without]
    cfg = {"name": "G", "victim": "PAIR", "aggressors": "auto", "other_nets": OTHER, **group}
    path = folder / "p.coppernicus.yml"
    Project.from_dict({"board": "board.kipi.json", "si": {
        "channels": channels, "pairs": pairs or [{**PAIR, **(pair or {})}], "crosstalk": [cfg]}},
        path).save(path)
    return path


def peaks(g, edge, state="low"):
    """Probe -> the largest noise either way at the receivers, in the run of ``edge``."""
    (r,) = [r for r in g["runs"] if (r["aggressor_edge"], r["victim_state"]) == (edge, state)]
    return {e["probe"]: max(e["peak_above_v"], e["peak_below_v"]) for e in r["ends"] if e["end"] == "far"}


@pytest.fixture(scope="module")
def quad(tmp_path_factory):
    """A, P, N, B side by side: A disturbs P as B disturbs N."""
    seen, solving = [], coupled.section_matrices
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(coupled, "section_matrices", lambda *a, **k: seen.append(solving(*a, **k)) or seen[-1])
        g = solve(project(tmp_path_factory.mktemp("quad"), limits={"noise_peak_v": 5.0}))
    g["matrices"] = seen[0]
    return g


def far_ends_v(m, order, way, dt_s=1e-12, n=8192):
    """The far ends' voltages of coupled lossless lines behind R_OUT, open there, each driven by ``way`` (+1
    rises, -1 falls, 0 held low): the exact line equations at each frequency of a pulse as long as the
    noise lasts, back to time. (times, net -> voltage), from ``m``'s L and C alone."""
    k = [m.members.index(x) for x in order]
    ell, c = (np.asarray(a)[np.ix_(k, k)] for a in (m.l_h_per_m, m.c_f_per_m))
    t, rise, length = np.arange(n) * dt_s, EDGE_10_90_S / 0.8, LENGTH_MM * 1e-3
    pulse = np.clip(t / rise, 0, 1) - np.clip((t - 0.5 * n * dt_s) / rise, 0, 1)
    slow, vectors = np.linalg.eig(ell @ c)                             # 1/v^2 of each mode
    back = np.linalg.inv(vectors)
    w = 2 * np.pi * np.fft.rfftfreq(n, dt_s)[:, None]
    angle = w * length * np.sqrt(slow.real)
    cosine = np.einsum("ij,fj,jk->fik", vectors, np.cos(angle), back)
    s = np.einsum("ij,fj,jk->fik", vectors, np.sinc(angle / np.pi), back)
    y = 1j * w[..., None] * length * (c @ s)                           # I(0) = (cos' + R y)^-1 y Vs
    vs = np.fft.rfft(pulse)[:, None, None] * np.asarray(way, dtype=float)[None, :, None] * SWING_V
    i0 = np.linalg.solve(cosine.transpose(0, 2, 1) + R_OUT * y, y @ vs)
    v = cosine @ (vs - R_OUT * i0) - 1j * w[..., None] * length * (s @ ell @ i0)
    half = n // 2
    return t[:half], dict(zip(order, np.fft.irfft(v[..., 0], n, axis=0).T[:, :half]))


@pytest.mark.parametrize("edge, way", [("rising", (1, 0, 0, 1)), ("A rising, B falling", (1, 0, 0, -1))])
def test_the_noise_is_that_of_the_exact_four_lines(quad, edge, way):
    """Over the whole length (the pads' 0.2 mm are not coupled in the circuit)."""
    (m,) = quad["matrices"]
    _, v = far_ends_v(m, QUAD, way)
    here = peaks(quad, edge)
    for probe, true in (("R2.1", v["P"]), ("R3.1", v["N"]), (DIFF, v["P"] - v["N"])):
        assert here[probe] == pytest.approx(np.abs(true).max(), rel=0.05, abs=1e-4), probe


def test_aggressors_that_move_apart_add_on_the_difference(quad):
    g = quad
    assert (g["verdict"], g["doubts"], g["hidden_aggressors"]) == ("pass", [], [])
    common, apart = peaks(g, "rising"), peaks(g, "A rising, B falling")
    assert common["R2.1"] == pytest.approx(common["R3.1"], rel=0.02)             # the board is its own mirror
    assert common[DIFF] < 0.05 * common["R2.1"]
    assert apart[DIFF] == pytest.approx(2.0 * apart["R2.1"], rel=0.05)
    assert g["worst"]["probe"] == DIFF and "," in g["runs"][g["worst"]["run"]]["aggressor_edge"]
    levels = {e["probe"]: e["level_v"] for e in g["runs"][0]["ends"]}
    assert [levels[p] for p in ("R2.1", "R3.1", DIFF)] == pytest.approx([0.0, SWING_V, -SWING_V], abs=1e-6)


def test_what_is_added_covers_both_lines(quad):
    """The estimates of A and B hold their noise on P and on N, and the whole is above the simulation."""
    n = quad["noise"]
    assert n["total_v"] > n["simulated_v"] and all(v is not None for v in n.values())
    nets = {a["net"]: a for a in quad["aggressors"]}
    assert nets["A"]["peak_v"] == pytest.approx(nets["B"]["peak_v"], rel=0.02)
    split = quad["victim"]["first_path_of_n"]
    on = {k: {s["path"] >= split for s in nets[k]["sections"]} for k in "AB"}
    assert on["A"] == on["B"] == {False, True}


def test_the_noise_on_p_is_that_of_p_as_a_single_victim(quad, tmp_path):
    """The same four lines with P alone as the victim and N held between: the same circuit but for N's
    level, which a linear driver does not feel."""
    single = solve(project(tmp_path, victim="P", quiet_nets=["N"]))
    assert {a["channel"]: a["switches"] for a in single["added_lines"]}.get("N", False) is False
    assert peaks(single, "rising")["R2.1"] == pytest.approx(peaks(quad, "rising")["R2.1"], rel=0.02)


# ---------------------------------------------------------------------- the wrong passes, on either line

@pytest.mark.parametrize("side", ["A", "B"])
def test_an_aggressor_left_out_on_either_line_holds_the_pass_back(quad, tmp_path, side):
    """The strongest of the two is simulated, the other is an estimate; the limit is between."""
    truth = quad["noise"]["simulated_v"]
    g = solve(project(tmp_path, without=(side,), limits={"noise_peak_v": 0.9 * truth}))
    n = g["noise"]
    assert n["simulated_v"] < 0.8 * truth < truth < n["total_v"] and g["verdict"] == "not_judged"
    assert side in {a["net"] for a in g["aggressors"] if a["state"] == "no_channel"}


def test_an_aggressor_beside_n_where_p_is_absent_is_counted(tmp_path):
    """P ends half way, B runs on beside N: the sections walk P, so the rest of B is an estimate. The same
    board with P and N swapped has it in a section: the noise there is inside what the first one adds."""
    half = strips(("P", "N", "B"), {"P": (0.0, 0.5 * LENGTH_MM)})
    found = []
    for k, (p, n) in enumerate((("P", "N"), ("N", "P"))):
        folder = tmp_path / str(k)
        folder.mkdir()
        found.append(solve(project(folder, lines=half, pair={"p": p, "n": n},
                                   limits={"noise_peak_v": 5.0})))
    short, whole = found
    assert short["noise"]["pads_vias_v"] > 2.0 * whole["noise"]["pads_vias_v"] > 0.0
    assert short["noise"]["simulated_v"] < whole["noise"]["simulated_v"] < short["noise"]["total_v"]


def test_each_line_s_stretches_are_measured_along_itself(tmp_path):
    """P starts 10 mm after N, and B runs beside both over 10 mm: all of it is in the sections of each."""
    lines = strips(("P", "N", "B"), {"P": (10.0, LENGTH_MM), "B": (10.0, 20.0)})
    g = solve(project(tmp_path, lines=lines))
    (b,) = g["aggressors"]
    assert 0.0 < g["noise"]["pads_vias_v"] < 0.3 * X.whole_noise_v(b)


def test_an_aggressor_behind_a_quiet_line_beside_n_is_not_a_pass(quad, tmp_path):
    """M, with no channel, lies between N and B."""
    g = solve(project(tmp_path, ("P", "N", "M", "B"), without=("M",), quiet_nets=["M"],
                      limits={"noise_peak_v": 0.02}))
    (h,) = g["hidden_aggressors"]
    assert (h["net"], h["hidden_by"]) == ("B", ["M"]) and g["noise"]["hidden_v"] > 0.02
    assert g["verdict"] == "not_judged"


# ---------------------------------------------------------------------- the parts across, the netlist

def resistor(b):
    """100 ohm between P and N at their receivers."""
    for pin, net, k in (("1", "P", 1), ("2", "N", 2)):
        b.square_pad("R9", pin, net, LENGTH_MM - 0.3, k * PITCH, 0.2, value="100", layers=(SY.IN2,))


ACROSS = {"across_parts": {"R9": {"resistance_ohm": 100.0, "from_value": "100", "confirmed": True}}}


def test_the_resistor_across_the_pair_is_in_the_circuit(quad, tmp_path):
    with pytest.raises(ServiceError, match="victim PAIR: R9 .* has no entry in across_parts"):
        solve(project(tmp_path, extra=resistor))
    g = solve(project(tmp_path, extra=resistor, pair=ACROSS))
    assert g["victim"]["across_parts"][0]["ref"] == "R9"
    assert not any("not in the circuit" in d for d in g["doubts"])
    edge = "A rising, B falling"
    assert peaks(g, edge)[DIFF] < 0.8 * peaks(quad, edge)[DIFF]
    low = {e["probe"]: e["level_v"] for e in g["runs"][0]["ends"]}
    assert low[DIFF] == pytest.approx(-0.5 * SWING_V, rel=0.01)               # 50 + 100 + 50 ohm


def test_the_netlist_is_the_run_with_the_largest_noise(tmp_path, monkeypatch):
    """At the quick level, only for the test's time."""
    path, out = project(tmp_path, victim_states=["low"]), tmp_path / "g.cir"
    settings = S.project_settings
    monkeypatch.setattr(S, "project_settings", lambda p, *a, **k: settings(p, True))
    doc = S.si_export_spice(path, path=out, group="G", workers=1)
    assert doc["run"] == "nominal, victim low, aggressors A rising, B falling" and doc["channel"] == "PAIR"
    assert {"D2.1", "R2.1", "D3.1", "R3.1"} <= set(doc["probes"])
    assert ".tran" in out.read_text(encoding="ascii")


# ---------------------------------------------------------------------- a pair as an aggressor

def test_a_listed_pair_of_aggressors_moves_in_opposite_directions(tmp_path):
    """V beside P and N: what the two lines do to it partly cancels, unlike the same two lines together."""
    found = {}
    for name, listed in (("pair", [{"channel": "PAIR", "direction": "rise"}]),
                         ("lines", [{"channel": n, "direction": "rise"} for n in ("P", "N")])):
        folder = tmp_path / name
        folder.mkdir()
        g = solve(project(folder, ("V", "P", "N"), victim="V", aggressors=listed, victim_states=["low"]))
        (r,) = g["runs"]
        found[name] = r["ends"][1]["peak_above_v"], [m["direction"] for m in r["moves"]]
    assert (found["pair"][1], found["lines"][1]) == (["rise", "fall"], ["rise", "rise"])
    assert 0.0 < found["pair"][0] < found["lines"][0]


def test_the_page_draws_a_pair(quad, tmp_path):
    from coppernicus.report import write_si_crosstalk_report
    doc = {"kind": "si_crosstalk", "groups": [quad], "verdict": quad["verdict"], "verdict_note": "",
           "assumptions": [], "warnings": [], "failed": [], "not_judged": [], "disclaimer": None}
    page = Path(write_si_crosstalk_report(doc, tmp_path / "r.html")).read_text(encoding="utf-8")
    assert "noise on pair PAIR" in page and DIFF in page


@needs_ngspice
def test_ngspice_runs_a_pair_groups_netlist_to_the_same_waveforms(tmp_path):
    """Four coupled lines, the worst run: within 1 % of the swing at every native sample."""
    path, held = project(tmp_path, limits={"noise_peak_v": 5.0}), S.SiHeld()
    doc = S.si_export_spice(path, group="G", path=tmp_path / "g.cir", workers=2)
    (g,) = solve_crosstalk(path, out_dir=tmp_path / "out", workers=2, held=held)["groups"]
    (k,) = [i for i, r in enumerate(g["runs"]) if r["label"] == doc["run"]]
    wave = held.waves["G"][k]
    text = (tmp_path / "g.cir").read_text(encoding="ascii")
    raw = run_ngspice(SpiceNetlist(text, {}, {}, doc["step_s"], doc["stop_s"]))
    for pin, vector in doc["probes"].items():
        if pin not in wave.voltages_v:
            continue
        theirs = np.interp(wave.times_s, raw.times_s, raw.vectors[vector])
        assert np.max(np.abs(theirs - wave.voltages_v[pin])) <= 0.01 * SWING_V, pin
    assert {"R2.1", "R3.1"} <= set(doc["probes"]) & set(wave.voltages_v)


def band(g, run):
    """(noise less its stated errors, noise with everything added) of ``run`` at its far receiver, as the
    verdict takes them."""
    factor = X.ends_factor(g["aggressors"], g["runs"], g.get("inside_v"))
    (end,) = [e for e in run["ends"] if e["end"] == "far"]
    parts = X._noise_parts(g, factor, run, end)
    return parts.least_v(), parts.total_v()


def test_a_fail_without_the_neighbour_pair_stays_one_with_the_real_engine(tmp_path):
    """V between A and the pair P, N, a limit that A alone surely exceeds: the runs with the pair held still
    give what A gives, less than with P and N on top. A limit inside the band of that run is not judged."""
    def solved(limit):
        return solve(project(tmp_path, ("A", "V", "P", "N"), victim="V", limits={"noise_peak_v": limit}))

    def far(r):
        (e,) = [e for e in r["ends"] if e["end"] == "far"]
        return max(e["peak_above_v"], e["peak_below_v"])

    g = solved(0.03)
    assert g["verdict"] == "fail" and all("it fails without the pair PAIR too" in v["reason"]
                                          for v in g["failed"])
    again = {i: r for r in g["runs_pair_still"] for i in r["repeats"]}
    assert again
    for i, r in again.items():
        assert r["aggressor_edge"].endswith("PAIR held still")
        assert 0.03 < band(g, r)[0] and far(r) < far(g["runs"][i])

    # the limit comes from the result's own bands, so a changed stated error moves it with them
    least, total = band(g, g["runs_pair_still"][0])
    with_pair = min(band(g, g["runs"][i])[0] for i in again)
    assert least < min(total, with_pair)
    limit = 0.5 * (least + min(total, with_pair))
    higher = solved(limit)
    assert higher["verdict"] == "not_judged" and not higher["failed"]
    held = [v for v in higher["not_judged"] if "list PAIR in the group's aggressors" in v["reason"]]
    assert held and all("not a sure fail" in v["reason"] for v in held)
    for r in higher["runs_pair_still"]:
        low, high = band(higher, r)
        assert low < limit < high                                  # the band lies across the limit


# ---------------------------------------------------------------------- a split plane under a pair

SPLIT = [(-5.0, 15.0), (16.0, 65.0)]


@pytest.mark.parametrize("group", [
    {}, {"victim": "A", "aggressors": [{"channel": "PAIR", "direction": "rise"}]}])
@pytest.mark.parametrize("rects", [[(-5.0, 65.0)], SPLIT])
def test_a_split_plane_under_a_pair_is_no_pass(tmp_path, group, rects):
    """On F.Cu over In1.Cu, In2.Cu whole; a pair as the victim, and as the only aggressor."""
    def extra(b):
        for x0, x1 in rects:
            SY._si_plane(b, SY.IN1, (x0, -15.0, x1, 15.0))
        SY._si_plane(b, SY.IN2, (-5.0, -15.0, 65.0, 15.0))
    lines = {n: [(SY.F, ((0.0, 0.7 * k), (LENGTH_MM, 0.7 * k)))] for k, n in enumerate(("A", "P", "N"))}
    g = solve(project(tmp_path, lines=lines, planes=(), extra=extra, limits={"noise_peak_v": 5.0}, **group))
    split = [d for d in g["doubts"] if "plane split" in d]
    if rects is SPLIT:
        assert g["verdict"] == "not_judged" and {n for n in "APN" if any(
            f"channel {n}," in d for d in split)} == set("APN")
    else:
        assert g["doubts"] == [] and (group or g["verdict"] == "pass")
