"""Tests of the channel circuit builder (SI Task 2.1, ``engine/si/build.py``).

Gates (plan Task 2.1 and the coordinator's fix-round rulings; tolerances owner-approved, never
relaxed):
- DC: the t = 0 operating point of a built channel (series and shunt resistors, a shunt capacitor,
  a shunt to a rail) at every probe equals a resistive divider computed here from the board's track
  lengths between pad edges (the track over a pad carries delay, not R_dc), to 1e-9 relative.
- Centre line conserved: the lines of a uniform board add up to its centre-to-centre track length
  (track over pad and T regions included) to 1e-9; each pad's C is reduced by the line's C' over the
  region (floored at 0).
- Front: a lossy line between matched lumped ends: the first-arrival plateau equals (1 + x/N)^-N to
  1e-9 relative and is within x²/(2N) of exp(-x), x in {0.01, 0.1, 0.5}.
- ngspice (skipped without it): the lossy line against an ngspice LTRA line (R, L, C, G = 0):
  <= 1 % of the swing + x²/(2N); a T branch against ngspice LTRA lines of the board's NOMINAL
  centre-to-centre lengths with Task 1.6b's pad capacitances as they are: receivers (and driver)
  <= 1 % + the subsection bound.
- Short sections (decided from t_r and eps only): (i) a 0.01 mm section is merged and no line is left
  below t_r/20; its waveform is within eps/2 + both runs' h vs h/2 differences of the same channel
  with every section a line; (ii) a short section with a large mismatch is kept, the circuit's
  shortest line is its delay (exact), >= eps t_r / 4; (iii) a short line with no neighbour is dropped
  when 3 tau/t_r <= eps/2, else kept (tau > eps t_r / 6), the drop within eps/2 + the timestep
  differences.
- Merge budget: the merge bounds inside any window of t_r (in delay along a path) add up to <= eps/2
  (the stripline's via transitions summed to 1.42 % before the rule).
- Branch: the lattice plateaus (V/2, then V/3 at the driver; V/3 at both receivers); a symmetric
  branch never puts two lines on one node pair; every piece of copper is in exactly one path.
- Refusals: a loop, a series C, a shunt to a rail without rail_v, an unconfirmed part: an issue
  naming it and no circuit.
Synthetic boards only (``engine.synthetic``).
"""

from __future__ import annotations

import dataclasses
import inspect
import math
import os
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import box
from si_ngspice import NGSPICE, needs_ngspice, read_ascii_raw
from si_refs import lattice

from coppernicus.engine import meshing
from coppernicus.engine import synthetic as syn
from coppernicus.engine.si import build as B
from coppernicus.engine.si import extract as X
from coppernicus.engine.si.circuit import (
    GROUND,
    Capacitor,
    Dc,
    Inductor,
    Resistor,
    Step,
    Subcircuit,
    TLine,
    VoltageSource,
    assemble,
)
from coppernicus.engine.si.ibis.simple import simple_driver
from coppernicus.engine.si.stimulus import step as step_stimulus
from coppernicus.engine.si.topology import TRACK_KINDS
from coppernicus.engine.si.transient import simulate
from coppernicus.engine.synthetic import IN1, F, SyntheticBoard
from coppernicus.project import SiChannel, SiDriver, SiPartValue, SiReceiver, SiReferenceNet

EXACT = 1e-9
EPS = 0.01                          # the default waveform target, 1 % of the swing
RISE_S = 100e-12                    # 0-100 % edge of the board tests
SLOW_RISE_S = 2e-9                  # the edge of the no-neighbour (eps t_r / 6) cases
W, PAD, R_PAD = syn.SiLine.W, syn.SiLine.PAD, 0.5
needs_rust = pytest.mark.skipif("rust" not in meshing.available(),
                                reason="the rust mesher (coppermesh) is not installed")


@pytest.fixture(autouse=True, scope="module")
def _cache_dir(tmp_path_factory):
    """Every default cache of this module lives in a temp dir (never the user's, never the repo)."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(X.CACHE_ENV, str(tmp_path_factory.mktemp("si-cache")))
        yield


# ---------------------------------------------------------------------------------------------- boards


def _board(name, tracks, pads, gnd=(-5.0, -40.0, 45.0, 40.0)):
    """A synthetic four-layer board: ``pads`` (ref, pin, net, x, y, side, value), F.Cu ``tracks``
    (net, width, start, end), a GND plane on In1.Cu over ``gnd``."""
    b = SyntheticBoard(name, syn.si_stackup())
    for ref, pin, net, x, y, side, value in pads:
        b.square_pad(ref, pin, net, x, y, side, value=value)
    for net, width, a, c in tracks:
        b.track(net, F, width, a, c)
    b.zone("GND", IN1, box(*gnd))
    return b.snapshot()


def _line(name, pieces, receivers=(("U2", 40.0, 0.0),)):
    """U1.1 at (0, 0) and receivers on net SIG, joined by ``pieces`` (width, start, end)."""
    pads = [("U1", "1", "SIG", 0.0, 0.0, PAD, "DRIVER")]
    pads += [(ref, "1", "SIG", x, y, PAD, "RECEIVER") for ref, x, y in receivers]
    return _board(name, [("SIG", w, a, c) for w, a, c in pieces], pads)


def _tee(name, x_t, arms):
    """U1.1 at (0, 0) -- x_t mm -- a T at (x_t, 0) -- arms (mm, up and down) to U2.1 and U3.1."""
    up, down = arms
    return _line(name, [(W, (0, 0), (x_t, 0)), (W, (x_t, 0), (x_t, up)), (W, (x_t, 0), (x_t, -down))],
                 receivers=(("U2", x_t, up), ("U3", x_t, -down)))


# DC board: U1.1 -- SIG_A -- R1 (series) -- SIG_B: R2.1, R3.1, C1.1 on the line, U2.1 at its end;
# R2 and C1 go to GND, R3 to +3V3. Pad centres along y = 0 (mm).
DC_X = {"U1": 0.0, "R1.1": 19.5, "R1.2": 20.5, "R2": 25.0, "R3": 30.0, "C1": 35.0, "U2": 40.0}
DC_VALUES = {"R1": 33.0, "R2": 100.0, "R3": 470.0, "C1": 100e-12}
RAIL_V = 3.3
TEE = (20.0, (13.7, 31.3))          # trunk and arms (mm): non-commensurate
NEAR_T_MM = 0.475


def dc_board(series="R1", series_value="33R"):
    pads = [("U1", "1", "SIG_A", 0.0, 0.0, PAD, "DRIVER"),
            (series, "1", "SIG_A", DC_X["R1.1"], 0.0, R_PAD, series_value),
            (series, "2", "SIG_B", DC_X["R1.2"], 0.0, R_PAD, series_value),
            ("U2", "1", "SIG_B", DC_X["U2"], 0.0, PAD, "RECEIVER")]
    for ref, value, other in (("R2", "100R", "GND"), ("R3", "470R", "+3V3"), ("C1", "100p", "GND")):
        pads += [(ref, "1", "SIG_B", DC_X[ref], 0.0, R_PAD, value),
                 (ref, "2", other, DC_X[ref], 1.0, R_PAD, value)]
    xs = [DC_X["R1.2"], DC_X["R2"], DC_X["R3"], DC_X["C1"], DC_X["U2"]]
    tracks = [("SIG_A", W, (0.0, 0.0), (DC_X["R1.1"], 0.0))]
    tracks += [("SIG_B", W, (x0, 0.0), (x1, 0.0)) for x0, x1 in zip(xs, xs[1:])]
    return _board(f"si_build_dc_{series}", tracks, pads, gnd=(-5.0, -5.0, 45.0, 5.0))


def _channel(receivers=("U2.1",), series=None, shunt=None, observe=(), unconfirmed=()):
    def value(ref, entry):
        v = dict(entry)
        return SiPartValue(v.pop("from_value"), confirmed=ref not in unconfirmed, **v)
    return SiChannel("ch", series_parts={r: value(r, e) for r, e in (series or {}).items()},
                     shunt_parts={r: value(r, e) for r, e in (shunt or {}).items()},
                     reference_nets=[SiReferenceNet("GND", True)], driver=SiDriver("U1.1", confirmed=True),
                     receivers=[SiReceiver(r, confirmed=True) for r in receivers], observe=list(observe))


def dc_channel(rail_v=RAIL_V, **kw):
    return _channel(series={"R1": {"from_value": "33R", "resistance_ohm": DC_VALUES["R1"]}},
                    shunt={"R2": {"from_value": "100R", "resistance_ohm": DC_VALUES["R2"]},
                           "R3": {"from_value": "470R", "resistance_ohm": DC_VALUES["R3"], "rail_v": rail_v},
                           "C1": {"from_value": "100p", "capacitance_f": DC_VALUES["C1"]}},
                    observe=("R3.1",), **kw)


_INPUTS = {}
TWO_RX = ("U2.1", "U3.1")


def inputs(key):
    """The channel inputs of the named test case (extracted once per module), with the edge passed to
    the extraction (electrically short pieces flagged, as in production)."""
    if key not in _INPUTS:
        board, channel = CASES[key]()
        t_r = SLOW_RISE_S if key.startswith("floor") else RISE_S
        _INPUTS[key] = B.channel_inputs(board, channel, syn.si_materials(), t_r_s=t_r,
                                        waveform_error_pct_of_swing=100 * EPS)
    return _INPUTS[key]


CASES = {
    "dc": lambda: (dc_board(), dc_channel()),
    "narrow": lambda: (_line("si_build_narrow", [(W, (0, 0), (20, 0)), (0.2, (20, 0), (20.01, 0)),
                                                 (W, (20.01, 0), (40, 0))]), _channel()),
    "mismatch": lambda: (_line("si_build_mismatch", [(W, (0, 0), (20, 0)), (0.1, (20, 0), (20.5, 0)),
                                                     (W, (20.5, 0), (40, 0))]), _channel()),
    "tee": lambda: (_tee("si_build_tee", *TEE), _channel(TWO_RX)),
    "sym": lambda: (_tee("si_build_sym", 20.0, (15.0, 15.0)), _channel(TWO_RX)),
    # a 0.5 mm (0.8 mm) trunk between U1's pad and the T: a line with no neighbour at t_r = 2 ns
    "floor_drop": lambda: (_tee("si_build_floor_drop", 0.5, (20.0, 25.0)), _channel(TWO_RX)),
    "floor_keep": lambda: (_tee("si_build_floor_keep", 0.8, (20.0, 25.0)), _channel(TWO_RX)),
    # the T 0.475 mm from U1's pad centre: one region holds both nodes, a run of its track has no segment
    "near": lambda: (_tee("si_build_near", NEAR_T_MM, (20.0, 25.0)), _channel(TWO_RX)),
    "stub": lambda: (syn.stub_board(), _channel()),
    "stripline": lambda: (syn.stripline_board(), _channel()),
    "slot": lambda: (syn.slot_board(), _channel()),
    "series_r": lambda: (syn.series_r_board(),
                         _channel(series={"R1": {"from_value": "33R", "resistance_ohm": 33.0}})),
}


# ------------------------------------------------------------------------------------------- end models


def thevenin(v, r_ohm, rise_s=RISE_S):
    """A driver: a source (``Dc(v)`` for rise_s None, else a 0 -> v ramp of rise_s) behind r_ohm."""
    def make(name, node):
        src = f"{name}.src"
        wave = Dc(v) if rise_s is None else Step(0.0, v, 0.0, rise_s)
        return Subcircuit(name, "test_driver", (node,), (src,),
                          (VoltageSource(f"{name}.v", src, GROUND, wave),
                           Resistor(f"{name}.r", src, node, r_ohm)))
    return make


def packaged_load(r_pkg_ohm, r_ohm):
    """A receiver with a die node: pad -- r_pkg_ohm -- die -- r_ohm -- 0 V."""
    def make(name, node):
        die = f"{name}.die"
        return Subcircuit(name, "test_receiver", (node,), (die,),
                          (Resistor(f"{name}.rpkg", node, die, r_pkg_ohm),
                           Resistor(f"{name}.r", die, GROUND, r_ohm)))
    return make


def load(r_ohm):
    def make(name, node):
        return Subcircuit(name, "test_load", (node,), (), (Resistor(f"{name}.r", node, GROUND, r_ohm),))
    return make


def ends(driver, receivers, rise_s=RISE_S):
    """``rise_s`` None: no edge given, so every section is a line (nothing merged, dropped or lumped)."""
    return B.ChannelEnds(B.ChannelEnd("U1.1", driver), tuple(B.ChannelEnd(p, m) for p, m in receivers),
                         rise_s=rise_s)


def lossy_circuit(x, n, *, z0, tau, v, rl_ohm):
    """A 0 -> v ramp of RISE_S behind z0 into the lossy line (x = R_dc/(2 z0), N = n) from node a to
    node b, loaded by rl_ohm."""
    nodes, els = B.lossy_line("l", "a", "b", z0_ohm=z0, delay_s=tau, r_ohm=2 * x * z0, n=n)
    return assemble(["s", "a", "b"] + nodes,
                    [VoltageSource("v", "s", GROUND, Step(0.0, v, 0.0, RISE_S)), Resistor("rs", "s", "a", z0),
                     *els, Resistor("rl", "b", GROUND, rl_ohm)], ["a", "b"])


def run(built, step_s, stop_s):
    return simulate(built.circuit, step_s, stop_s)


def rule_b_step(built, rise_s=RISE_S, factor=1.0):
    """Task 2.2's start step under rule B (G0), on the BUILT circuit: min(t_r/20, shortest line) x
    factor (the builder chooses no step)."""
    return min(rise_s / 20, built.shortest_line_delay_s) * factor


def tline_delays(built):
    return [e.delay_s for e in built.circuit.elements if isinstance(e, TLine)]


def uniform_delay_per_m(inp):
    """The one delay per metre of a board whose segments all share it (asserted, to 1e-9)."""
    d = [s.extraction.delay_s_per_m for p in inp.paths for s in p.extraction.segments]
    assert max(d) - min(d) <= EXACT * max(d)
    return d[0]


def compare_runs(a, a2, k, k2, m, pins_a, pins_k):
    """(max |a - k|, max |a(h) - a(h/2)|, max |k(h_k) - k(h_k/2)|) over the pins, ``k`` on a grid m
    times finer than ``a``'s."""
    worst = err_a = err_k = 0.0
    for na, nk in zip(pins_a, pins_k):
        va, va2 = a.node_voltages_v[na], a2.node_voltages_v[na][::2]
        vk, vk2 = k.node_voltages_v[nk][::m], k2.node_voltages_v[nk][::2 * m]
        worst = max(worst, float(np.max(np.abs(va - vk))))
        err_a = max(err_a, float(np.max(np.abs(va - va2))))
        err_k = max(err_k, float(np.max(np.abs(vk - vk2))))
    assert np.allclose(a.times_s, k.times_s[::m], rtol=0, atol=1e-6 * (a.times_s[1] - a.times_s[0]))
    return worst, err_a, err_k


# --------------------------------------------------------------------------------- subsections and front


def test_subsection_count_follows_the_criterion():
    assert [B.n_subsections(x, EPS) for x in (0.0, 0.01, 0.1, 0.5, 2.0)] == [1, 1, 10, 50, 200]
    for x in (0.01, 0.1, 0.5, 2.0):
        n = B.n_subsections(x, EPS)
        assert x / n <= EPS and x * x / (2 * n) <= EPS
    with pytest.raises(B.BuildError):
        B.n_subsections(-0.1, EPS)
    with pytest.raises(B.BuildError):
        B.n_subsections(0.1, 0.0)


def test_lossy_line_layout():
    nodes, els = B.lossy_line("p", "a", "b", z0_ohm=50.0, delay_s=1e-9, r_ohm=2.0, n=4)
    rs = [e for e in els if isinstance(e, Resistor)]
    lines = [e for e in els if isinstance(e, TLine)]
    assert len(rs) == len(lines) == 4 and isinstance(els[0], Resistor) and els[-1].p2 == "b"
    assert math.fsum(r.r_ohm for r in rs) == pytest.approx(2.0, rel=EXACT)
    assert math.fsum(t.delay_s for t in lines) == pytest.approx(1e-9, rel=EXACT)
    assert len({frozenset((t.p1, t.p2)) for t in lines}) == 4 and "a" not in nodes and "b" not in nodes


@pytest.mark.parametrize("x", [0.01, 0.1, 0.5])
def test_front_plateau(x):
    """Matched lumped ends: the load sees (V/2)(1 + x/N)^-N once the edge has passed, until the first
    double reflection between neighbouring subsections returns (2 tau/N later)."""
    z0, tau, v = 50.0, 10e-9, 2.0
    n = B.n_subsections(x, EPS)
    h = 5e-12
    window = 2 * tau / n
    assert RISE_S < window                     # the edge is shorter than the measurement window
    res = simulate(lossy_circuit(x, n, z0=z0, tau=tau, v=v, rl_ohm=z0), h, tau + window)
    t = res.times_s
    inside = (t >= tau + RISE_S + h / 2) & (t <= tau + window - h / 2)
    plateau = res.node_voltages_v["b"][inside] / (v / 2)
    exact = (1 + x / n) ** -n
    assert inside.sum() >= 5
    assert np.max(np.abs(plateau - exact)) <= EXACT * exact
    assert abs(exact - math.exp(-x)) / math.exp(-x) <= x * x / (2 * n)


# ------------------------------------------------------------------------------------------------- ngspice


_SAFE = re.compile(r"^(\* [ -~]*|[VROC]\w* [\w ().=+\-eE]*|\+ [0-9eE.+\- ]*|\.model \w+ LTRA [\w=.+\-eE ]*"
                   r"|\.tran [0-9eE.+\- ]*|\.end)$")


def _ngspice(body, h, stop_s):
    """Run a netlist written by this module in ngspice (``-b -n``, ASCII raw), with a 0 V PWL source
    holding a point at every multiple of ``h`` (ngspice then has a time point on every native sample)
    and maximum step ``h``; returns (times on the native grid, {node: voltage})."""
    k = int(round(stop_s / h))
    grid = [i * h for i in range(k + 1)]
    out = ["* coppernicus build test", *body, "Vgrid tgrid 0 PWL(0 0", *(f"+ {t:.15g} 0" for t in grid[1:]),
           "+ )", f".tran {h:.15g} {stop_s:.15g} 0 {h:.15g}", ".end"]
    bad = [x for x in out if not (_SAFE.match(x) or x in ("+ )", "Vgrid tgrid 0 PWL(0 0"))]
    assert not bad, bad[:3]                                        # only what this module writes
    with tempfile.TemporaryDirectory(prefix="coppernicus-build-ngspice-") as tmp:
        folder = Path(tmp)
        (folder / "c.cir").write_text("\n".join(out) + "\n", encoding="ascii")
        proc = subprocess.run([NGSPICE, "-b", "-n", "-r", "out.raw", "c.cir"], cwd=folder,
                              capture_output=True, text=True, timeout=300,
                              env=dict(os.environ, SPICE_ASCIIRAWFILE="1"))
        assert proc.returncode == 0 and (folder / "out.raw").exists(), (proc.stdout + proc.stderr)[-2000:]
        names, data = read_ascii_raw(folder / "out.raw")
    vec = {n: data[:, j] for j, n in enumerate(names)}
    t = vec["time"]
    idx = np.searchsorted(t, np.asarray(grid) - 1e-6 * h)
    idx = np.clip(idx, 0, len(t) - 1)
    assert np.max(np.abs(t[idx] - grid)) <= 1e-6 * h            # every native sample is an ngspice point
    return np.asarray(grid), {n[2:-1]: v[idx] for n, v in vec.items() if n.startswith("v(")}


def _ltra(name, a, b, *, z0, delay_per_m, r_per_m, length_m):
    return ([f"O{name} {a} 0 {b} 0 m{name}",
             f".model m{name} LTRA R={r_per_m:.15g} L={z0 * delay_per_m:.15g} C={delay_per_m / z0:.15g} G=0 "
             f"LEN={length_m:.15g}"])


@needs_ngspice
@pytest.mark.parametrize("x,rl_ohm", [(0.1, 50.0), (0.5, 50.0), (0.5, 1e6)])
def test_lossy_line_vs_ngspice_ltra(x, rl_ohm):
    """The lossy line (N lumped R_dc subsections on lossless pieces) against ngspice's distributed RLC
    line (LTRA, G = 0): matched source, matched or open end."""
    z0, tau, v, h = 50.0, 2e-9, 1.0, 5e-12
    n = B.n_subsections(x, EPS)
    stop = 5 * tau
    res = simulate(lossy_circuit(x, n, z0=z0, tau=tau, v=v, rl_ohm=rl_ohm), h, stop)
    body = [f"V1 s 0 PWL(0 0 {RISE_S:.15g} {v})", f"R1 s a {z0}", f"R2 b 0 {rl_ohm:.15g}"]
    body += _ltra("1", "a", "b", z0=z0, delay_per_m=tau, r_per_m=2 * x * z0, length_m=1.0)
    t, ref = _ngspice(body, h, stop)
    assert np.allclose(res.times_s, t, rtol=0, atol=1e-6 * h)
    worst = max(np.max(np.abs(res.node_voltages_v[k] - ref[k])) for k in ("a", "b")) / v
    assert worst <= 0.01 + x * x / (2 * n), f"{100 * worst:.4f} % of the swing"


def _subsection_bound(built):
    """The largest x²/(2N) over the built lines (their front error, a fraction of the swing)."""
    return max((s.line_r_dc_ohm / (2 * s.z0_ohm)) ** 2 / (2 * s.n_subsections)
               for s in built.sections if s.how == B.LINE)


def uniform_z_ohm(inp):
    z = [s.extraction.z_line_ohm for p in inp.paths for s in p.extraction.segments]
    assert max(z) - min(z) <= EXACT * max(z)
    return z[0]


@needs_rust
@needs_ngspice
def test_branch_vs_ngspice_ltra_at_nominal_lengths():
    """The T branch built from the board against ngspice LTRA lines of the board's NOMINAL centre-to-centre
    lengths (pad centre to T node, ``TEE``: how the board is drawn here, never the builder's spans), with the
    extracted constants (Z and delay per metre of the one uniform line, R_dc = rho/(w t) per metre), Task
    1.6b's pad capacitances as they are at the pad centres (the builder takes the line's C' over the half
    pad off them, counting that capacitance once: the reference does not), a plain node at the T: the
    receivers and the driver within 1 % of the swing + the subsection bound (2.29 % at the receivers before
    the track over the regions had its delay)."""
    inp = inputs("tee")
    z_s, r_l = 50.0, 75.0
    built = B.build_channel(inp, ends=ends(thevenin(1.0, z_s), [("U2.1", load(r_l)), ("U3.1", load(r_l))]))
    assert not built.issues
    h = rule_b_step(built)
    stop = 1.5e-9
    res = run(built, h, stop)
    z0, dpm = uniform_z_ohm(inp), uniform_delay_per_m(inp)
    rho = syn.si_materials().copper_resistivity_at(20.0)
    r_per_m = rho / (W * 1e-3 * syn.OZ1 * 1e-3)
    pads = {d.items[0]: d.model.c_f for P in inp.paths for d in P.discontinuities.discontinuities
            if d.kind == "pad"}
    assert set(pads) == {"u1_1", "u2_1", "u3_1"}
    trunk, (up, down) = TEE
    body = [f"V1 s 0 PWL(0 0 {RISE_S:.15g} 1)", f"R1 s d {z_s}", f"R2 r2 0 {r_l}", f"R3 r3 0 {r_l}"]
    for k, (item, node) in enumerate((("u1_1", "d"), ("u2_1", "r2"), ("u3_1", "r3"))):
        body.append(f"C{k} {node} 0 {pads[item]:.15g}")
    for k, (a, b, mm) in enumerate((("d", "j", trunk), ("j", "r2", up), ("j", "r3", down))):
        body += _ltra(str(k + 1), a, b, z0=z0, delay_per_m=dpm, r_per_m=r_per_m, length_m=mm * 1e-3)
    t, ref = _ngspice(body, h, stop)
    assert np.allclose(res.times_s, t, rtol=0, atol=1e-6 * h)
    probes = {"d": built.pin_nodes["U1.1"], "r2": built.ball_nodes["U2.1"], "r3": built.ball_nodes["U3.1"]}
    worst = {k: float(np.max(np.abs(res.node_voltages_v[n] - ref[k]))) for k, n in probes.items()}
    assert max(worst.values()) <= 0.01 + _subsection_bound(built), worst


# ----------------------------------------------------------------------------------------------- centre line


EXPECTED_PAD_TRACK_MM = {"u1_1": PAD / 2, "u2_1": PAD / 2, "u3_1": PAD / 2, "r1_1": R_PAD / 2,
                         "r1_2": R_PAD / 2, "r2_1": R_PAD, "r3_1": R_PAD, "c1_1": R_PAD}


@needs_rust
@pytest.mark.parametrize("key", ["tee", "sym", "stub", "dc", "series_r", "near"])
def test_centre_line_is_conserved(key):
    """Boards without vias, with and without an edge: on every path the line segments plus the track over
    pad and T regions given to them add up to the path's centre-to-centre track length (1e-9), that track
    carries its delay at its line's own delay per metre, and the circuit's lines hold exactly those delays;
    each pad's C is Task 1.6b's less the line's C' x the track over it (half the pad's side where a path
    ends on it, the whole side where it passes through: the board's geometry), floored at 0. "near": the
    T within the pad's region, one circuit node for both: the track between them goes half to each side
    (the pad's half a line of its own, no segment beside it) and only the pad's half comes off its C."""
    inp = inputs(key)
    seg = {(P.index, k): s for P in inp.paths for k, s in enumerate(P.extraction.segments)}
    receivers = [(p, load(50.0)) for p in inp.receiver_pins]
    for rise in (None, RISE_S):
        built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), receivers, rise_s=rise))
        assert built.circuit is not None, built.issues
        for P in inp.paths:
            secs = [s for s in built.sections if s.path == P.index]
            own = math.fsum(s.end_mm - s.start_mm for s in secs if s.segment >= 0)
            given = math.fsum(s.region_track_mm for s in secs)
            assert own + given == pytest.approx(P.path.track_length_mm, rel=EXACT)
            for s in secs:
                if s.segment >= 0:
                    dpm = seg[(P.index, s.segment)].extraction.delay_s_per_m
                    assert s.region_delay_s == pytest.approx(dpm * s.region_track_mm * 1e-3, rel=EXACT,
                                                             abs=1e-24)
                else:                                   # a run: the delay per metre of a segment of its path
                    per_m = s.region_delay_s / (s.region_track_mm * 1e-3)
                    assert any(abs(per_m - x.extraction.delay_s_per_m) <= EXACT * per_m
                               for x in P.extraction.segments)
        assert math.fsum(tline_delays(built)) == pytest.approx(
            math.fsum(s.delay_s + s.region_delay_s for s in built.sections), rel=EXACT)
        pads = [m for m in built.lumped if m.kind == "pad"]
        assert pads
        expected = dict(EXPECTED_PAD_TRACK_MM, **({"u1_1": NEAR_T_MM / 2} if key == "near" else {}))
        if key == "near":
            runs = [s.region_track_mm for s in built.sections if s.segment < 0]
            assert runs == [pytest.approx(NEAR_T_MM / 2)]
        for m in pads:
            v = m.values
            assert v["track_mm"] == pytest.approx(expected[m.item], abs=1e-9), m.item
            P, ri = next((P, d.region) for P in inp.paths for d in P.discontinuities.discontinuities
                         if d.kind == "pad" and d.items == (m.item,) and d.region != P.skip_region)
            r = P.extraction.sections.regions[ri]
            c_per_m = [s.extraction.delay_s_per_m / s.extraction.z_line_ohm for s in P.extraction.segments
                       if abs(s.end_mm - r.start_mm) <= 1e-6 or abs(s.start_mm - r.end_mm) <= 1e-6]
            per_mm = v["c_track_f"] / (v["track_mm"] * 1e-3)
            assert min(c_per_m) * (1 - EXACT) <= per_mm <= max(c_per_m) * (1 + EXACT), m.item
            assert v["c_f"] == pytest.approx(max(0.0, v["c_model_f"] - v["c_track_f"]), rel=EXACT)
            cap = next(e for e in built.circuit.elements if e.name == m.elements[0])
            assert isinstance(cap, Capacitor) and cap.c_f == pytest.approx(v["c_f"], rel=EXACT)


# ------------------------------------------------------------------------------------------------------ DC


@needs_rust
def test_dc_operating_point_is_the_resistive_divider():
    """Dc driver: the t = 0 operating point at every probe equals the divider computed here from the
    board's geometry (R_dc = rho(T)/(w t) x the track length between pad edges, lines and inductors
    short, capacitors open)."""
    inp = inputs("dc")
    assert not inp.issues
    v_s, r_s, r_pkg, r_l, temp = 1.8, 40.0, 2.0, 1000.0, 60.0
    e = ends(thevenin(v_s, r_s, rise_s=None), [("U2.1", packaged_load(r_pkg, r_l))], rise_s=None)
    built = B.build_channel(inp, ends=e, copper_temp_c=temp)
    assert not built.issues and built.circuit is not None
    assert built.probes["U2.1"] == "rx.U2.1.die" and built.ball_nodes["U2.1"] != built.probes["U2.1"]
    assert set(built.probes) == {"U1.1", "U2.1", "R3.1"}
    assert any(isinstance(e, Capacitor) and e.name == "part:C1" for e in built.circuit.elements)
    rail = [e for e in built.circuit.elements if isinstance(e, VoltageSource) and e.name.startswith("vrail:")]
    assert len(rail) == 1 and rail[0].wave.level == RAIL_V
    res = run(built, built.shortest_line_delay_s, built.shortest_line_delay_s)

    # hand-computed: nodes d (U1 pad), a1 (R1.1), b0 (R1.2), b1 (R2.1), b2 (R3.1), b3 (C1.1), b4 (U2 pad), die
    per_mm = syn.si_materials().copper_resistivity_at(temp) / (W * syn.OZ1 * 1e-6) * 1e-3
    half = {"U1": PAD / 2, "U2": PAD / 2}

    def piece(x0, ref0, x1, ref1):
        return per_mm * (x1 - x0 - half.get(ref0, R_PAD / 2) - half.get(ref1, R_PAD / 2))
    names = ["d", "a1", "b0", "b1", "b2", "b3", "b4", "die"]
    k = {n: i for i, n in enumerate(names)}
    g = np.zeros((8, 8))
    i_src = np.zeros(8)

    def r(a, b, ohm):
        ga = 1.0 / ohm
        for p, q in ((a, b), (b, a)):
            if p is not None:
                g[k[p], k[p]] += ga
                if q is not None:
                    g[k[p], k[q]] -= ga
    r("d", None, r_s)
    i_src[k["d"]] += v_s / r_s
    r("d", "a1", piece(DC_X["U1"], "U1", DC_X["R1.1"], "R1"))
    r("a1", "b0", DC_VALUES["R1"])
    r("b0", "b1", piece(DC_X["R1.2"], "R1", DC_X["R2"], "R2"))
    r("b1", "b2", piece(DC_X["R2"], "R2", DC_X["R3"], "R3"))
    r("b2", "b3", piece(DC_X["R3"], "R3", DC_X["C1"], "C1"))
    r("b3", "b4", piece(DC_X["C1"], "C1", DC_X["U2"], "U2"))
    r("b1", None, DC_VALUES["R2"])
    r("b2", None, DC_VALUES["R3"])
    i_src[k["b2"]] += RAIL_V / DC_VALUES["R3"]
    r("b4", "die", r_pkg)
    r("die", None, r_l)
    v = np.linalg.solve(g, i_src)
    expect = {"U1.1": v[k["d"]], "U2.1": v[k["die"]], "R3.1": v[k["b2"]]}
    for pin, node in built.probes.items():
        got = res.node_voltages_v[node][0]
        assert abs(got - expect[pin]) <= EXACT * abs(expect[pin]), (pin, got, expect[pin])
    ball = res.node_voltages_v[built.ball_nodes["U2.1"]][0]
    assert abs(ball - v[k["b4"]]) <= EXACT * abs(v[k["b4"]])


# ----------------------------------------------------------------------------------------- short sections


def test_the_builder_takes_no_step():
    """Ruling 1: the start step h0 has one owner, Task 2.2's start_step on the BUILT circuit; the builder
    decides from t_r and eps alone, so it takes no step and returns none."""
    assert "step_s" not in inspect.signature(B.build_channel).parameters
    assert not {"step_s", "suggested_step_s"} & {f.name for f in dataclasses.fields(B.BuiltChannel)}


@needs_rust
def test_short_section_is_merged_from_the_edge_alone():
    """(i) A 0.01 mm narrow piece (delay ~ 0.06 ps < t_r/20): merged; no line of the circuit is below
    t_r/20, so rule B's start step is t_r/20; the waveform within eps/2 of the same channel with every
    section a line (no edge given), plus both runs' h vs h/2 differences."""
    inp = inputs("narrow")
    e = ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))])
    merged = B.build_channel(inp, ends=e)
    kept = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))], rise_s=None))
    short = [s for s in merged.sections if s.how == B.MERGED]
    assert len(short) == 1 and short[0].end_mm - short[0].start_mm == pytest.approx(0.01, abs=1e-9)
    assert short[0].bound_pct_of_swing / 100 <= EPS / 2
    assert any("merged into segment" in a for a in merged.assumptions)
    into = next(s for s in merged.sections if s.segment == short[0].into and s.how == B.LINE)
    assert into.line_delay_s == pytest.approx(into.delay_s + into.region_delay_s + short[0].delay_s
                                              + short[0].region_delay_s, rel=EXACT)
    assert min(tline_delays(merged)) >= RISE_S / 20
    h0 = rule_b_step(merged)
    assert h0 == pytest.approx(RISE_S / 20, rel=EXACT)
    assert all(s.how == B.LINE for s in kept.sections)
    tau_s = kept.shortest_line_delay_s
    assert tau_s == pytest.approx(short[0].delay_s, rel=EXACT) and tau_s < h0
    stop = 0.6e-9
    m = math.ceil(h0 / tau_s)                    # the kept run's step: <= its delay, on the merged grid
    a, a2 = run(merged, h0, stop), run(merged, h0 / 2, stop)
    k, k2 = run(kept, h0 / m, stop), run(kept, h0 / m / 2, stop)
    pins = ("U2.1", "U1.1")
    worst, err_m, err_k = compare_runs(a, a2, k, k2, m, [merged.probes[p] for p in pins],
                                       [kept.probes[p] for p in pins])
    assert worst <= EPS / 2 + err_m + err_k, (worst, err_m, err_k)


@needs_rust
def test_short_mismatched_section_is_kept_as_the_shortest_line():
    """(ii) A 0.5 mm piece of 0.1 mm track (Gamma ~ 0.26, delay ~ 2.8 ps < t_r/20): its bound is over
    eps/2, so it stays a line: the circuit's shortest line is exactly its delay (what rule B's start
    step then takes), never below eps t_r/4."""
    inp = inputs("mismatch")
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    kept = [s for s in built.sections if s.bound_pct_of_swing is not None]
    assert len(kept) == 1 and kept[0].how == B.LINE and kept[0].bound_pct_of_swing / 100 > EPS / 2
    assert built.shortest_line_delay_s == pytest.approx(kept[0].line_delay_s, rel=EXACT)
    assert built.shortest_line_delay_s < RISE_S / 20
    assert built.shortest_line_delay_s >= EPS * RISE_S / 4
    assert built.limiting_line in kept[0].elements
    assert any("kept as a line" in a for a in built.assumptions)
    h = rule_b_step(built)
    assert h == pytest.approx(kept[0].line_delay_s, rel=EXACT)
    simulate(built.circuit, h, 50 * h)                                  # the engine takes it at that step


@needs_rust
@pytest.mark.parametrize("key,x_t", [("floor_drop", 0.5), ("floor_keep", 0.8)])
def test_short_line_with_no_neighbour_floor(key, x_t):
    """(iii) A short line with no line beside it to merge into: the trunk from U1's pad to a T x_t mm away
    (its centre line: the track over both regions included, at its one segment's delay per metre),
    t_r = 2 ns. Dropped when 3 tau/t_r <= eps/2,
    i.e. tau <= eps t_r/6, and then the waveform is within eps/2 of the same channel with the trunk a line,
    plus both runs' h vs h/2 differences; kept otherwise, and then it is the circuit's shortest line, so
    rule B's start step is >= eps t_r/6."""
    inp = inputs(key)
    tau = x_t * 1e-3 * inp.paths[0].extraction.segments[0].extraction.delay_s_per_m    # its line's L', C'
    rx = [("U2.1", load(50.0)), ("U3.1", load(50.0))]
    drv = thevenin(1.0, 50.0, rise_s=SLOW_RISE_S)
    built = B.build_channel(inp, ends=ends(drv, rx, rise_s=SLOW_RISE_S))
    assert built.circuit is not None, built.issues
    trunk = [s for s in built.sections if s.path == 0 and s.end_mm <= x_t + 1e-9]
    assert len(trunk) == 1
    s = trunk[0]
    assert s.delay_s + s.region_delay_s == pytest.approx(tau, rel=EXACT)
    bound = 3 * tau / SLOW_RISE_S
    assert s.bound_pct_of_swing / 100 == pytest.approx(bound, rel=EXACT)
    if key == "floor_drop":
        assert tau <= EPS * SLOW_RISE_S / 6 and bound <= EPS / 2 and s.how == B.DROPPED
        assert any("dropped" in a for a in built.assumptions)
        lines = B.build_channel(inp, ends=ends(drv, rx, rise_s=None))
        h = rule_b_step(lines, SLOW_RISE_S)
        assert h == pytest.approx(tau, rel=EXACT)
        stop = 3e-9
        a, a2 = run(built, h, stop), run(built, h / 2, stop)
        k, k2 = run(lines, h, stop), run(lines, h / 2, stop)
        pins = ("U1.1", "U2.1", "U3.1")
        worst, err_a, err_k = compare_runs(a, a2, k, k2, 1, [built.probes[p] for p in pins],
                                           [lines.probes[p] for p in pins])
        assert worst <= EPS / 2 + err_a + err_k, (worst, err_a, err_k)
    else:
        assert tau > EPS * SLOW_RISE_S / 6 and bound > EPS / 2 and s.how == B.LINE
        assert built.shortest_line_delay_s == pytest.approx(s.line_delay_s, rel=EXACT)
        assert s.line_delay_s >= EPS * SLOW_RISE_S / 6


def _window_sums(points, width_s):
    """For each point (delay, value): the sum of the values within [delay, delay + width_s]."""
    pts = sorted(points)
    return [math.fsum(c for t, c in pts if t0 <= t <= t0 + width_s) for t0, _ in pts]


@needs_rust
def test_merge_budget_per_rise_time_window():
    """The stripline's two via transitions, each ringed by short pieces over the clearance holes: merged
    one by one within eps/2 each, they summed to 1.42 % of the swing before the window rule. Now the merge
    bounds (each merged piece's |Gamma| 2 tau/t_r against the line it ends up in, recomputed here from
    the sections; a dropped line's 3 tau/t_r) inside any window of t_r, in delay from the driver, add up to
    <= eps/2; the largest contributors were kept as lines, each at least as large as any bound left
    within t_r of it, and without them the window would exceed eps/2."""
    inp = inputs("stripline")
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    assert built.circuit is not None, built.issues
    by_key = {(s.path, s.segment): s for s in built.sections}
    left = []
    for s in built.sections:
        if s.how == B.MERGED:
            into = by_key[(s.path, s.into)]
            c = B.reflection_bound(s.z0_ohm, into.z0_ohm, s.delay_s + s.region_delay_s, RISE_S)
            assert s.budget_pct_of_swing / 100 == pytest.approx(c, rel=EXACT, abs=1e-15)
            left.append((s.delay_from_driver_s, c))
        elif s.how == B.DROPPED:
            left.append((s.delay_from_driver_s, s.budget_pct_of_swing / 100))
    assert left
    assert max(_window_sums(left, RISE_S)) <= EPS / 2 * (1 + 1e-12)
    kept = [s for s in built.sections if s.kept_by_budget]
    assert kept and all(s.how == B.LINE for s in kept)
    for s in kept:
        near = [c for t, c in left if abs(t - s.delay_from_driver_s) <= RISE_S]
        assert s.budget_pct_of_swing / 100 >= max(near, default=0.0)
    before = left + [(s.delay_from_driver_s, s.budget_pct_of_swing / 100) for s in kept]
    assert max(_window_sums(before, RISE_S)) > EPS / 2
    assert any("window" in a for a in built.assumptions)


@needs_rust
def test_electrically_short_pieces_are_flagged_and_merged():
    """Ruling 5: channel_inputs passes the edge to the extraction, which flags the electrically short
    pieces (2 tau/t_r <= eps/2: one cut each, not subdivided); the builder merges every one of them.
    Without an edge nothing is flagged."""
    inp = inputs("stripline")
    assert inp.t_r_s == RISE_S
    short = [(P.index, k) for P in inp.paths for k, s in enumerate(P.extraction.segments)
             if s.electrically_short]
    assert short
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    how = {(s.path, s.segment): s.how for s in built.sections}
    assert all(how[k] == B.MERGED for k in short), [(k, how[k]) for k in short]
    plain = B.channel_inputs(syn.stripline_board(), _channel(), syn.si_materials())
    assert plain.t_r_s is None
    assert not any(s.electrically_short for P in plain.paths for s in P.extraction.segments)


# ------------------------------------------------------------------------------------------------- branch


@needs_rust
def test_branch_lattice_plateaus():
    """Rs = Z0, both receivers matched (R = Z0): the driver sees V/2 until the T's reflection returns
    (Gamma = (Z0/2 - Z0)/(Z0/2 + Z0) = -1/3), then V/3; each receiver V/3 (1 + Gamma) once its edge
    has arrived (``tests/si_refs/lattice``), the delays from the board's nominal centre-to-centre lengths.
    The lattice has no pad capacitance: each window ends where the first pad-capacitance echo arrives
    (the receiver pad nearest the T reflects a dip of about (Z0/2) C dV/dt, back at the T 2 tau_arm
    later). The driver is the simplified one of Task 2.4."""
    inp = inputs("tee")
    z0, dpm = uniform_z_ohm(inp), uniform_delay_per_m(inp)
    stop = 1.2e-9
    stim = step_stimulus(edge_10_90_s=0.8 * RISE_S, stop_s=stop)
    drv = lambda name, node: simple_driver(name, node, r_out_ohm=z0, v_high_v=1.0, edge_10_90_s=0.8 * RISE_S,  # noqa: E731
                                           stimulus=stim)
    built = B.build_channel(inp, ends=ends(drv, [("U2.1", load(z0)), ("U3.1", load(z0))]))
    assert not built.issues
    h = rule_b_step(built)
    res = run(built, h, stop)
    t = res.times_s
    trunk = TEE[0] * 1e-3 * dpm
    arms = {"U2.1": TEE[1][0] * 1e-3 * dpm, "U3.1": TEE[1][1] * 1e-3 * dpm}
    alpha = lattice.launch_factor(z0, z0)
    gamma_t = lattice.reflection_coefficient(z0 / 2, z0)
    edge = next(ts for ts, lv in zip(stim.pwl.times_s, stim.pwl.levels) if lv >= 1.0)    # 0-100 % ramp end
    tol = 0.01 + _subsection_bound(built)

    def at(node, t0, t1):
        sel = (t >= t0) & (t <= t1)
        assert sel.sum() >= 3
        return res.node_voltages_v[node][sel]
    settle = 20e-12                                                  # pad C x Z0/2 is ~3 ps
    d = built.probes["U1.1"]
    assert np.max(np.abs(at(d, edge + settle, 2 * trunk - settle) - alpha)) <= tol
    first = min(arms.values())
    second = at(d, 2 * trunk + edge + settle, 2 * trunk + 2 * first - settle)
    assert np.max(np.abs(second - alpha * (1 + gamma_t))) <= tol
    for pin, arm in arms.items():
        v = at(built.probes[pin], trunk + arm + edge + settle, trunk + arm + 2 * first - settle)
        assert np.max(np.abs(v - alpha * (1 + gamma_t))) <= tol, pin


@needs_rust
@pytest.mark.parametrize("key", ["sym", "tee", "stub", "stripline", "series_r", "dc", "slot", "near"])
def test_every_piece_of_copper_once_and_distinct_line_nodes(key):
    """Each track piece of the channel's nets is in exactly one path (the paths' lengths add up to the
    nets' track length), and no two lines join the same pair of nodes (the engine would refuse it)."""
    inp = inputs(key)
    assert not inp.issues, inp.issues
    for net in {p.net for p in inp.paths}:
        g = next(p.graph for p in inp.paths if p.net == net)
        board = math.fsum(e.length_mm for e in g.edges if e.kind in TRACK_KINDS)
        paths = [p for p in inp.paths if p.net == net]
        assert math.fsum(p.path.track_length_mm for p in paths) == pytest.approx(board, rel=EXACT)
        for p in paths:
            ex = p.extraction
            spans = sorted([(s.start_mm, s.end_mm) for s in ex.segments]
                           + [(r.start_mm, r.end_mm) for r in ex.sections.regions])
            assert spans[0][0] == pytest.approx(0.0, abs=1e-9)
            assert all(abs(b0 - a1) <= 1e-6 for (_, a1), (b0, _) in zip(spans, spans[1:]))
    receivers = [(p, load(50.0)) for p in inp.receiver_pins]
    for rise in (None, RISE_S):
        built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), receivers, rise_s=rise))
        assert built.circuit is not None, built.issues
        pairs = [frozenset((e.p1, e.p2)) for e in built.circuit.elements if isinstance(e, TLine)]
        assert len(pairs) == len(set(pairs))
    if key == "sym":
        res = run(built, rule_b_step(built), 0.6e-9)
        u2, u3 = (res.node_voltages_v[built.probes[p]] for p in ("U2.1", "U3.1"))
        assert np.max(np.abs(u2 - u3)) <= 1e-3                    # mirror-image arms, mesh-level Z difference


# ------------------------------------------------------------------------------------- discontinuity models


@needs_rust
def test_open_stub_via_stub_and_slot_models():
    stub = inputs("stub")
    arm = [p for p in stub.paths if p.parent is not None]
    assert len(arm) == 1 and arm[0].open_end
    built = B.build_channel(stub, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    end_node = [s for s in built.sections if s.path == arm[0].index][-1].nodes[1]

    def ends_of(el):
        return {getattr(el, k, None) for k in ("p1", "p2", "a", "b")}
    touching = [el for el in built.circuit.elements if end_node in ends_of(el)]
    assert len(touching) == 1 and isinstance(touching[0], TLine)       # an open line end

    strip = inputs("stripline")
    lines = B.build_channel(strip, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))], rise_s=None))
    lumped = B.build_channel(strip, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    stubs_line = [m for m in lines.lumped if m.kind == "via_stub"]
    stubs_c = [m for m in lumped.lumped if m.kind == "via_stub"]
    assert len(stubs_line) == len(stubs_c) == 2
    by_name = {x.name: x for x in lines.circuit.elements}
    assert all(isinstance(by_name[m.elements[0]], TLine) for m in stubs_line)
    for m in stubs_c:
        assert m.values["delay_s"] < RISE_S / 20
        assert m.values["c_f"] == pytest.approx(m.values["delay_s"] / m.values["z0_ohm"], rel=EXACT)
    vias = [m for m in lumped.lumped if m.kind == "via"]
    assert len(vias) == 2 and all(len(m.elements) == 3 for m in vias)
    assert any("reference change" in w for w in lumped.warnings)

    slot = inputs("slot")
    built = B.build_channel(slot, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    slots = [m for m in built.lumped if m.kind == "slot"]
    model = next(d.model for d in slot.paths[0].discontinuities.discontinuities if d.kind == "slot")
    assert len(slots) == 1 and slots[0].values["l_h"] == model.l_h
    assert any(isinstance(x, Inductor) and x.l_h == model.l_h for x in built.circuit.elements)


# ----------------------------------------------------------------------------------------------- refusals


def _refused(inp, kind, item):
    hits = [i for i in inp.issues if i.kind == kind]
    assert hits and any(item in i.items for i in hits), inp.issues
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [(p, load(50.0)) for p in inp.receiver_pins]))
    assert built.circuit is None and built.blocked and any(i.kind == kind for i in built.issues)
    return hits[0]


@needs_rust
def test_refuses_a_loop():
    board = _line("si_build_loop", [(W, (0, 0), (40, 0)), (W, (10, 0), (10, 5)), (W, (10, 5), (30, 5)),
                                    (W, (30, 5), (30, 0))])
    inp = B.channel_inputs(board, _channel(), syn.si_materials())
    issue = _refused(inp, B.LOOP_ARM, "track#1")
    assert "ring" in issue.message


@needs_rust
def test_refuses_a_series_capacitor():
    board = dc_board(series="C9", series_value="100n")
    channel = _channel(series={"C9": {"from_value": "100n", "capacitance_f": 100e-9}},
                       shunt={"R2": {"from_value": "100R", "resistance_ohm": 100.0},
                              "R3": {"from_value": "470R", "resistance_ohm": 470.0, "rail_v": RAIL_V},
                              "C1": {"from_value": "100p", "capacitance_f": 100e-12}})
    inp = B.channel_inputs(board, channel, syn.si_materials())
    issue = _refused(inp, B.SERIES_CAPACITOR, "C9")
    assert "C9" in issue.message and not inp.paths                # refused before any extraction


@needs_rust
def test_refuses_a_shunt_to_a_rail_without_rail_v():
    inp = B.channel_inputs(dc_board(), dc_channel(rail_v=None), syn.si_materials())
    issue = _refused(inp, B.SHUNT_NEEDS_RAIL, "R3")
    assert "R3" in issue.message and "+3V3" in issue.message and "rail_v" in issue.message


@needs_rust
def test_refuses_an_unconfirmed_part():
    channel = _channel(series={"R1": {"from_value": "33R", "resistance_ohm": 33.0}}, unconfirmed=("R1",))
    inp = B.channel_inputs(syn.series_r_board(), channel, syn.si_materials())
    issue = _refused(inp, B.UNCONFIRMED, "R1")
    assert "R1" in issue.message


@needs_rust
def test_end_models_must_match_the_channel():
    inp = inputs("series_r")
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), []))
    assert built.circuit is None and any(i.kind == B.END_MODEL and "U2.1" in i.items for i in built.issues)
    for bad in (0.0, -1e-12, math.inf):
        with pytest.raises(B.BuildError):
            B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))], rise_s=bad))
    with pytest.raises(ValueError):
        B.channel_inputs(syn.series_r_board(), _channel(), syn.si_materials(), t_r_s=0.0)
