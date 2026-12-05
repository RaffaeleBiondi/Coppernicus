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
from shapely.geometry import Point, box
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


def _budget_pieces(narrow_mm, gap_mm):
    """U1 -- 20 mm of W -- pieces of 0.1 mm track of the lengths ``narrow_mm``, ``gap_mm`` of W apart --
    W to U2 at 40 mm: short mismatched pieces close together (well inside one window of t_r)."""
    pieces = [(W, (0, 0), (20, 0))]
    x = 20.0
    for n in narrow_mm:
        pieces += [(0.1, (x, 0), (x + n, 0)), (W, (x + n, 0), (x + n + gap_mm, 0))]
        x += n + gap_mm
    return pieces + [(W, (x, 0), (40, 0))]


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
    # three pieces of 0.1 mm track (0.13, 0.15, 0.17 mm) 0.3 mm apart: each merges within eps/2, together
    # they do not
    "budget": lambda: (_line("si_build_budget", _budget_pieces((0.13, 0.15, 0.17), 0.3)), _channel()),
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
    assert math.fsum(r.r_ohm for r in rs) == pytest.approx(2.0, rel=EXACT, abs=0.0)
    assert math.fsum(t.delay_s for t in lines) == pytest.approx(1e-9, rel=EXACT, abs=0.0)
    assert len({frozenset((t.p1, t.p2)) for t in lines}) == 4 and "a" not in nodes and "b" not in nodes


@pytest.mark.parametrize("x", [0.01, 0.1, 0.5])
def test_front_plateau(x, si_row):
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
    si_row("2.1-front-exact", np.max(np.abs(plateau - exact)), EXACT * exact, case=f"x {x:g}")
    assert np.max(np.abs(plateau - exact)) <= EXACT * exact
    si_row("2.1-front-bound", abs(exact - math.exp(-x)) / math.exp(-x), x * x / (2 * n), case=f"x {x:g}")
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
def test_lossy_line_vs_ngspice_ltra(x, rl_ohm, si_row):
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
    si_row("2.1-ngspice-line", worst, 0.01 + x * x / (2 * n), case=f"x {x:g}, R_load {rl_ohm:g} ohm")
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
def test_branch_vs_ngspice_ltra_at_nominal_lengths(si_row):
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
    si_row("2.1-ngspice-branch", max(worst.values()), 0.01 + _subsection_bound(built), case="T branch")
    assert max(worst.values()) <= 0.01 + _subsection_bound(built), worst


# ----------------------------------------------------------------------------------------------- centre line


EXPECTED_PAD_TRACK_MM = {"u1_1": PAD / 2, "u2_1": PAD / 2, "u3_1": PAD / 2, "r1_1": R_PAD / 2,
                         "r1_2": R_PAD / 2, "r2_1": R_PAD, "r3_1": R_PAD, "c1_1": R_PAD}


@needs_rust
@pytest.mark.parametrize("key", ["tee", "sym", "stub", "dc", "series_r", "near", "stripline"])
def test_centre_line_is_conserved(key):
    """Boards with and without vias (the stripline's two since Step C's fix wave), with and without an
    edge: on every path the line segments plus the track over pad, via and T regions given to them add
    up to the path's centre-to-centre track length (1e-9), that track carries its delay at its line's own
    delay per metre, and the circuit's lines (the via stubs' own lines aside) hold exactly those delays;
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
            assert own + given == pytest.approx(P.path.track_length_mm, rel=EXACT, abs=0.0)
            for s in secs:
                if s.segment >= 0:
                    dpm = seg[(P.index, s.segment)].extraction.delay_s_per_m
                    assert s.region_delay_s == pytest.approx(dpm * s.region_track_mm * 1e-3, rel=EXACT,
                                                             abs=1e-24)
                else:                                   # a run: the delay per metre of a segment of its path
                    per_m = s.region_delay_s / (s.region_track_mm * 1e-3)
                    assert any(abs(per_m - x.extraction.delay_s_per_m) <= EXACT * per_m
                               for x in P.extraction.segments)
        path_lines = [e.delay_s for e in built.circuit.elements
                      if isinstance(e, TLine) and not e.name.startswith("stub:")]
        assert math.fsum(path_lines) == pytest.approx(
            math.fsum(s.delay_s + s.region_delay_s for s in built.sections), rel=EXACT, abs=0.0)
        pads = [m for m in built.lumped if m.kind == "pad"]
        assert pads
        expected = dict(EXPECTED_PAD_TRACK_MM, **({"u1_1": NEAR_T_MM / 2} if key == "near" else {}))
        if key == "near":
            runs = [s.region_track_mm for s in built.sections if s.segment < 0]
            assert runs == [pytest.approx(NEAR_T_MM / 2, rel=EXACT, abs=0.0)]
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
            assert v["c_f"] == pytest.approx(max(0.0, v["c_model_f"] - v["c_track_f"]), rel=EXACT, abs=0.0)
            cap = next(e for e in built.circuit.elements if e.name == m.elements[0])
            assert isinstance(cap, Capacitor) and cap.c_f == pytest.approx(v["c_f"], rel=EXACT, abs=0.0)


@needs_rust
@pytest.mark.parametrize("rise", [None, RISE_S])
def test_via_region_track_keeps_its_delay_and_comes_off_the_via_c(rise):
    """Step C fix wave (queued item): the pad/T centre-line rule reaches via regions. On the stripline
    (through vias of pad syn.Stripline.VIA, the path F.Cu -> In2.Cu -> F.Cu) the track over each via's
    pad is given its delay at the adjacent segment's own delay per metre, on its own side: the entry
    layer's track to the entry side of the via pi, the exit layer's to the exit side, half the pad on
    each (the board's geometry); the centre line is conserved (1e-9); C' x that track comes off that
    side's end C of the pi (C/2 each, floored at 0), the barrel's L untouched, and the circuit holds
    those C."""
    inp = inputs("stripline")
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))], rise_s=rise))
    assert built.circuit is not None, built.issues
    P = inp.paths[0]
    secs = [s for s in built.sections if s.path == P.index]
    own = math.fsum(s.end_mm - s.start_mm for s in secs if s.segment >= 0)
    given = math.fsum(s.region_track_mm for s in secs)
    assert own + given == pytest.approx(P.path.track_length_mm, rel=EXACT, abs=0.0)
    path_lines = [e.delay_s for e in built.circuit.elements                # the via stubs' own lines aside
                  if isinstance(e, TLine) and not e.name.startswith("stub:")]
    assert math.fsum(path_lines) == pytest.approx(
        math.fsum(s.delay_s + s.region_delay_s for s in built.sections), rel=EXACT, abs=0.0)
    vias = [m for m in built.lumped if m.kind == "via"]
    assert len(vias) == 2
    elements = {e.name: e for e in built.circuit.elements}
    half_pad = syn.Stripline.VIA / 2
    for m in vias:
        v = m.values
        disc = next(d for d in P.discontinuities.discontinuities if d.kind == "via" and d.items == (m.item,))
        r = P.extraction.sections.regions[disc.region]
        for side, boundary, layer in (("a", r.start_mm, disc.layers[0]), ("b", r.end_mm, disc.layers[-1])):
            assert v[f"track_{side}_mm"] == pytest.approx(half_pad, abs=1e-9), (m.item, side)
            seg = next(x for x in P.extraction.segments
                       if abs((x.end_mm if side == "a" else x.start_mm) - boundary) <= 1e-6)
            assert seg.layer == layer
            c_per_m = seg.extraction.delay_s_per_m / seg.extraction.z_line_ohm
            assert v[f"c_track_{side}_f"] == pytest.approx(c_per_m * half_pad * 1e-3, rel=EXACT, abs=0.0)
            assert v[f"c_end_{side}_f"] == pytest.approx(max(0.0, v["c_end_f"] - v[f"c_track_{side}_f"]),
                                                         rel=EXACT, abs=0.0)
            lname = next(n for n in m.elements if n.startswith("lvia:"))
            cap = elements[f"c{lname[1:]}.{side}"]                     # cvia:<tag>:<item>.a / .b
            assert isinstance(cap, Capacitor)
            assert cap.c_f == pytest.approx(v[f"c_end_{side}_f"], rel=EXACT, abs=0.0)
        lvia = elements[next(n for n in m.elements if n.startswith("lvia:"))]
        assert isinstance(lvia, Inductor) and lvia.l_h == pytest.approx(v["l_h"], rel=EXACT, abs=0.0)
    assert any("via" in a and "centre line" in a for a in built.assumptions)
    assert not any("as the via pi (no line delay of its own)" in a for a in built.assumptions)


def _one_via_board(name, width_in_mm, via_pad_mm, drill_mm, exit_layer):
    """U1.1 (F.Cu, 0, 0; a 2 mm pad) -- F.Cu track ``width_in_mm`` wide -- a through via at (20, 0) of pad
    ``via_pad_mm`` and drill ``drill_mm`` -- ``exit_layer`` track syn.SiLine.W wide -- U2.1 at (40, 0) on
    that layer (F.Cu or B.Cu); GND planes on In1.Cu and In2.Cu with the via's clearance hole, joined by a
    GND stitch via (as syn.layer_change_board)."""
    g = syn.LayerChange
    b = SyntheticBoard(name, syn.si_stackup())
    b.square_pad("U1", "1", g.NET, 0.0, 0.0, 2.0, value="DRIVER")
    b.square_pad("U2", "1", g.NET, 40.0, 0.0, g.PAD, layers=(exit_layer,), value="RECEIVER")
    b.track(g.NET, F, width_in_mm, (0.0, 0.0), (20.0, 0.0))
    b.typed_via(g.NET, 20.0, 0.0, g.LAYERS, "through", drill_mm, via_pad_mm)
    b.track(g.NET, exit_layer, g.W, (20.0, 0.0), (40.0, 0.0))
    for layer in (IN1, syn.IN2):
        b.zone(g.GND, layer, box(-5.0, -5.0, 45.0, 5.0).difference(
            Point(20.0, 0.0).buffer(g.ANTIPAD / 2, quad_segs=16)))
    b.typed_via(g.GND, *g.STITCH, g.LAYERS, "through", g.DRILL, g.VIA)
    return b.snapshot()


@needs_rust
def test_a_via_end_c_the_track_over_it_exceeds_is_floored_at_0_and_dropped():
    """Step C fix wave (via regions): a 2.0 mm F.Cu track into a 0.5 mm via pad holds more C' x length on
    the entry side (0.25 mm, half the pad) than that end's C/2: that C is floored at 0, its element dropped
    (the barrel's L and the exit end's C stay), its values kept, and a warning names the via and side."""
    board = _one_via_board("si_build_wide_into_via", 2.0, 0.5, 0.3, syn.B)
    inp = B.channel_inputs(board, _channel(), syn.si_materials(), t_r_s=RISE_S)
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    assert built.circuit is not None, built.issues
    (via,) = [m for m in built.lumped if m.kind == "via"]
    v = via.values
    assert v["c_track_a_f"] >= v["c_end_f"] > 0.0 and v["c_end_a_f"] == 0.0      # floored: exactly 0
    assert v["track_a_mm"] == pytest.approx(0.5 / 2, rel=EXACT, abs=0.0)
    assert 0.0 < v["c_end_b_f"] == pytest.approx(v["c_end_f"] - v["c_track_b_f"], rel=EXACT, abs=0.0)
    names = {e.name for e in built.circuit.elements}
    assert [n for n in via.elements if n.startswith("cvia:")] == [f"cvia:SIG/0:{via.item}.b"]
    assert f"cvia:SIG/0:{via.item}.a" not in names and f"lvia:SIG/0:{via.item}" in names
    assert any(f"via {via.item}: the track over its F.Cu side" in w and "floored at 0" in w
               for w in built.warnings)


@needs_rust
def test_track_over_a_via_with_no_pi_keeps_its_delay_and_says_so():
    """Step C fix wave (via regions): a via passed on one layer (F.Cu in and out: its barrel only a stub,
    no pi) keeps the track over its pad on the line beside it (the centre line conserved, 1e-9) and has no
    C to take that track's C' from: an assumption names the via, the length and that C."""
    board = _one_via_board("si_build_via_on_one_layer", W, syn.SiLine.VIA, syn.SiLine.DRILL, F)
    inp = B.channel_inputs(board, _channel(), syn.si_materials(), t_r_s=RISE_S)
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    assert built.circuit is not None, built.issues
    P = inp.paths[0]
    kinds = [m.kind for m in built.lumped]
    assert "via" not in kinds and "via_stub" in kinds
    own = math.fsum(s.end_mm - s.start_mm for s in built.sections if s.segment >= 0)
    given = math.fsum(s.region_track_mm for s in built.sections)
    assert own + given == pytest.approx(P.path.track_length_mm, rel=EXACT, abs=0.0)
    via_mm = math.fsum(r.length_mm for r in P.extraction.sections.regions if "via" in r.kinds)
    assert via_mm > 0.0
    text = next(a for a in built.assumptions if a.startswith("via v0:") and "has no pi" in a)
    assert f"{via_mm:.4g} mm of track over it on F.Cu keeps its delay" in text


# Step C fix wave E-M5: the chain from the project's stimulus to an accepted transient
CHAIN_EDGE_10_90_S = 0.8 * RISE_S      # the driver's 10-90 % edge: its 0-100 % ramp is RISE_S (/0.8)
CHAIN_V = 3.3                          # the driver's swing (V), the review's probe (30 ohm, 3.3 V)
CHAIN_R_OUT_OHM, CHAIN_C_IN_F = 30.0, 2e-12
CHAIN_STOP_S = 3e-9                    # ~5 round trips of the longest case (the tee's 50 mm, ~0.3 ns one way)


@needs_rust
@pytest.mark.parametrize("key", ["tee", "stripline", "dc", "stub"])
def test_project_stimulus_to_an_accepted_transient(key):
    """E-M5 (ruling C: 2.6 joins build_channel and solve.start_step): a project SiStimulus -> build_stimulus
    -> shortest_rise_0_100_s (the stimulus and the driver's edge) -> build_channel -> start_step ->
    accept_transient, with a simple driver (30 ohm, 3.3 V) and simple receivers (2 pF, a preset), as the
    review's probe ran it. h0 is min(t_r/20, the built channel's shortest line) (1e-9), that shortest line
    is the solver's own (solve.line_delays), and the accepted transient is within the target."""
    from coppernicus.engine.si import solve as so
    from coppernicus.engine.si.ibis.simple import simple_receiver
    from coppernicus.engine.si.stimulus import build_stimulus
    from coppernicus.project import SiStimulus

    stim = build_stimulus(SiStimulus(kind="step", delay_s=0.1e-9, stop_s=CHAIN_STOP_S),
                          edge_10_90_s=CHAIN_EDGE_10_90_S)
    t_r, _ = so.shortest_rise_0_100_s({"stimulus": stim.ramp_s, "U1.1": CHAIN_EDGE_10_90_S / 0.8})
    assert t_r == pytest.approx(RISE_S, rel=EXACT, abs=0.0)

    def driver(name, node):
        return simple_driver(name, node, r_out_ohm=CHAIN_R_OUT_OHM, v_high_v=CHAIN_V,
                             edge_10_90_s=CHAIN_EDGE_10_90_S, stimulus=stim)

    def receiver(name, node):
        return simple_receiver(name, node, c_in_f=CHAIN_C_IN_F, thresholds="jesd8_lvcmos33").subcircuit

    inp = inputs(key)
    the_ends = B.ChannelEnds(B.ChannelEnd("U1.1", driver),
                             tuple(B.ChannelEnd(p, receiver) for p in inp.receiver_pins), rise_s=t_r)
    built = B.build_channel(inp, ends=the_ends)
    assert built.circuit is not None, built.issues
    shortest = min(d for _, d in so.line_delays(built.circuit))
    assert shortest == pytest.approx(built.shortest_line_delay_s, rel=EXACT, abs=0.0)
    st = so.start_step(built.circuit, t_r)
    assert st.h0_s == pytest.approx(min(t_r / so.RISE_FRACTION, built.shortest_line_delay_s),
                                    rel=EXACT, abs=0.0)
    acc = so.accept_transient(built.circuit, st.h0_s, CHAIN_STOP_S, swing_v=CHAIN_V)
    assert acc.within_target, (acc.error_pct_of_swing, acc.warnings)
    print(f"\n{key}: h0 {st.h0_s:.4g} s ({st.limiting}), tau_min {st.tau_min_s:.3g} s, accepted h "
          f"{acc.step_s:.4g} s after {acc.halvings} halvings, estimate {acc.error_pct_of_swing:.3g} %")


# Step C fix wave E-M6: builder rules no test reached before
SHORT_STUB_MM = 0.5     # an open stub this long: its one line ~3.0 ps, below t_r/20 = 5 ps at RISE_S


@needs_rust
def test_an_open_stubs_only_short_line_is_a_lumped_c():
    """E-M6 (LUMPED_C): an open stub whose only line is shorter than t_r/20, with no line beside it to
    merge into, is a lumped C = tau/Z (1e-9) at its root, no line of its own; the assumption prints
    theta at the knee of the 10-90 % edge (E-M10: 2 pi 0.35 tau/(0.8 t_r)), below Task 1.6a's pi/5."""
    board = _line("si_build_short_stub", [(W, (0, 0), (40, 0)), (W, (20, 0), (20, SHORT_STUB_MM))])
    inp = B.channel_inputs(board, _channel(), syn.si_materials(), t_r_s=RISE_S)
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    assert built.circuit is not None, built.issues
    stub = [s for s in built.sections if s.path == 1]
    assert [s.how for s in stub] == [B.LUMPED_C]
    sec = stub[0]
    assert sec.line_delay_s < RISE_S / B.RISE_STEPS
    lump = next(m for m in built.lumped if m.kind == "line_c")
    assert lump.values["c_f"] == pytest.approx(sec.line_delay_s / sec.z0_ohm, rel=EXACT, abs=0.0)
    elements = {e.name: e for e in built.circuit.elements}
    (name,) = sec.elements
    assert isinstance(elements[name], Capacitor) and elements[name].a == sec.nodes[0]
    assert elements[name].c_f == pytest.approx(lump.values["c_f"], rel=EXACT, abs=0.0)
    assert not any(isinstance(e, TLine) and e.name.startswith("line:SIG/1.")      # the stub (path 1)
                   for e in built.circuit.elements)
    theta = 2 * math.pi * B.KNEE * sec.line_delay_s / (0.8 * RISE_S)
    text = next(a for a in built.assumptions if "the only line of an open stub" in a)
    assert f"tau/(0.8 t_r) = {theta:.3g} rad" in text
    assert theta < math.pi / 5


@needs_rust
def test_too_many_r_dc_subsections_for_a_short_line_are_capped_with_a_warning():
    """E-M6 (R_dc cap): on the microstrip with a 2 ns edge and a 0.01 % target, the line's R_dc needs
    n_subsections(R/(2Z), eps) = 6 pieces, but its delay (~0.24 ns) allows only floor(tau/(t_r/20)) = 2 of
    at least t_r/20: it is built in 2, and the warning says both numbers."""
    target_pct, rise = 0.01, SLOW_RISE_S
    inp = B.channel_inputs(syn.microstrip_board(), _channel(), syn.si_materials(), t_r_s=rise,
                           waveform_error_pct_of_swing=target_pct)
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))], rise_s=rise),
                            waveform_error_pct_of_swing=target_pct)
    assert built.circuit is not None, built.issues
    (sec,) = [s for s in built.sections if s.how == B.LINE]
    need = B.n_subsections(sec.line_r_dc_ohm / (2 * sec.z0_ohm), target_pct / 100)
    cap = math.floor(sec.line_delay_s / (rise / B.RISE_STEPS))
    assert need > cap >= 1
    assert sec.n_subsections == cap
    elements = {e.name: e for e in built.circuit.elements}
    assert sum(isinstance(elements[n], TLine) for n in sec.elements) == cap
    assert any(f"{need} R_dc subsections are needed" in w and f"allows {cap} pieces" in w
               for w in built.warnings)


def _branch_on_stub_board():
    """The stripline (F.Cu -> through via -> In2.Cu -> through via -> F.Cu) with one more track: B.Cu
    from the first via to an open end 3 mm away, past the layers the path uses through that via."""
    return _stripline_with_arm("si_build_branch_on_stub", syn.B)


def _stripline_with_arm(name, arm_layer):
    """The stripline with one more track: on ``arm_layer``, from the first via to an open end 3 mm away
    (syn.SiLine.W wide on an outer layer, W_INNER on In2.Cu)."""
    g = syn.Stripline
    b = SyntheticBoard(name, syn.si_stackup())
    b.square_pad("U1", "1", g.NET, g.X_PAD[0], 0.0, g.PAD, value="DRIVER")
    b.square_pad("U2", "1", g.NET, g.X_PAD[1], 0.0, g.PAD, value="RECEIVER")
    (p0, p1), (v0, v1) = g.X_PAD, g.X_VIA
    b.track(g.NET, F, g.W, (p0, 0.0), (v0, 0.0))
    b.typed_via(g.NET, v0, 0.0, g.LAYERS, "through", g.DRILL, g.VIA)
    b.track(g.NET, syn.IN2, g.W_INNER, (v0, 0.0), (v1, 0.0))
    b.typed_via(g.NET, v1, 0.0, g.LAYERS, "through", g.DRILL, g.VIA)
    b.track(g.NET, F, g.W, (v1, 0.0), (p1, 0.0))
    b.track(g.NET, arm_layer, g.W_INNER if arm_layer == syn.IN2 else g.W, (v0, 0.0), (v0, 3.0))
    for layer in (IN1, syn.B):
        plane = box(*g.PLANE)
        for x in g.X_VIA:
            plane = plane.difference(Point(x, 0.0).buffer(g.ANTIPAD / 2, quad_segs=16))
        b.zone(g.GND, layer, plane)
    return b.snapshot()


@needs_rust
def test_an_arm_through_the_barrels_stub_is_refused():
    """E-M6 (BRANCH_ON_STUB): an arm leaving a via on a layer past those the path traverses through it
    (here B.Cu, the path F.Cu -> In2.Cu) is refused, naming the arm and the via; the channel is blocked."""
    inp = B.channel_inputs(_branch_on_stub_board(), _channel(), syn.si_materials(), t_r_s=RISE_S)
    issue = _refused(inp, B.BRANCH_ON_STUB, "v0")
    assert "past the layers the path traverses" in issue.message and len(issue.items) == 2


@needs_rust
@pytest.mark.parametrize("arm_layer, side", [(F, "a"), (syn.IN2, "b")])
def test_an_arms_track_over_its_parents_via_comes_off_that_side(arm_layer, side):
    """Step C fix wave (via regions): an open arm leaving the stripline's first via on a layer the path
    traverses (F.Cu, the entry; In2.Cu, the exit) starts in its parent's via region: its track over the
    via pad (half the pad, 0.3 mm) keeps its delay on the arm's first line (each path's centre line
    conserved, 1e-9) and its C' x length comes off the pi's end on the arm's side, with the parent's own
    track there: that end holds 2 x 0.3 mm of track, C = C/2 less both lines' C' x 0.3 mm (1e-9)."""
    inp = B.channel_inputs(_stripline_with_arm("si_build_arm_at_via", arm_layer), _channel(),
                           syn.si_materials(), t_r_s=RISE_S)
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    assert built.circuit is not None, built.issues
    parent, arm = inp.paths
    assert arm.parent == parent.index and arm.skip_region is not None
    for P in (parent, arm):
        secs = [s for s in built.sections if s.path == P.index]
        own = math.fsum(s.end_mm - s.start_mm for s in secs if s.segment >= 0)
        given = math.fsum(s.region_track_mm for s in secs)
        assert own + given == pytest.approx(P.path.track_length_mm, rel=EXACT, abs=0.0)
    half_pad = syn.Stripline.VIA / 2
    disc = next(d for d in parent.discontinuities.discontinuities if d.kind == "via" and d.items == ("v0",))
    r = parent.extraction.sections.regions[disc.region]
    boundary = r.start_mm if side == "a" else r.end_mm
    own_seg = next(x for x in parent.extraction.segments
                   if abs((x.end_mm if side == "a" else x.start_mm) - boundary) <= 1e-6)
    arm_r = arm.extraction.sections.regions[arm.skip_region]
    arm_seg = next(x for x in arm.extraction.segments if abs(x.start_mm - arm_r.end_mm) <= 1e-6)
    c_track = math.fsum(x.extraction.delay_s_per_m / x.extraction.z_line_ohm * half_pad * 1e-3
                        for x in (own_seg, arm_seg))
    (via,) = [m for m in built.lumped if m.kind == "via" and m.item == "v0"]
    v = via.values
    assert v[f"track_{side}_mm"] == pytest.approx(2 * half_pad, rel=EXACT, abs=0.0)
    assert v[f"c_track_{side}_f"] == pytest.approx(c_track, rel=EXACT, abs=0.0)
    assert v[f"c_end_{side}_f"] == pytest.approx(v["c_end_f"] - c_track, rel=EXACT, abs=0.0)
    assert not any("has no pi" in a for a in built.assumptions)


ARM_CLEARANCE_MM = 0.3      # half-width of the arm's clearance in its own layer's plane (0.225 mm each side)


def _layer_change_with_arm(name, arm_layer):
    """syn.layer_change_board (F.Cu -> through via v0 at (X_VIA, 0) -> B.Cu) with one more track: on the
    inner ``arm_layer``, from the via to an open end 3 mm away (W_INNER wide); that layer's GND plane is
    cleared around it (ARM_CLEARANCE_MM), so it references the other inner layer's plane."""
    g = syn.LayerChange
    b = SyntheticBoard(name, syn.si_stackup())
    b.square_pad("U1", "1", g.NET, 0.0, 0.0, g.PAD, value="DRIVER")
    b.square_pad("U2", "1", g.NET, g.X1, 0.0, g.PAD, layers=(syn.B,), value="RECEIVER")
    b.track(g.NET, F, g.W, (0.0, 0.0), (g.X_VIA, 0.0))
    b.typed_via(g.NET, g.X_VIA, 0.0, g.LAYERS, "through", g.DRILL, g.VIA)
    b.track(g.NET, syn.B, g.W, (g.X_VIA, 0.0), (g.X1, 0.0))
    b.track(g.NET, arm_layer, g.W_INNER, (g.X_VIA, 0.0), (g.X_VIA, -3.0))
    for layer in (IN1, syn.IN2):
        plane = box(*g.PLANE).difference(Point(g.X_VIA, 0.0).buffer(g.ANTIPAD / 2, quad_segs=16))
        if layer == arm_layer:
            plane = plane.difference(box(g.X_VIA - ARM_CLEARANCE_MM, -3.0 - ARM_CLEARANCE_MM,
                                         g.X_VIA + ARM_CLEARANCE_MM, 0.0))
        b.zone(g.GND, layer, plane)
    b.typed_via(g.GND, *g.STITCH, g.LAYERS, "through", g.DRILL, g.VIA)
    return b.snapshot()


@needs_rust
@pytest.mark.parametrize("arm_layer, layer_name, side, end_name",
                         [(IN1, "In1.Cu", "a", "F.Cu"), (syn.IN2, "In2.Cu", "b", "B.Cu")],
                         ids=["in1_nearer_entry", "in2_nearer_exit"])
def test_an_arm_on_a_layer_neither_entry_nor_exit_joins_the_nearer_end_of_the_pi(arm_layer, layer_name,
                                                                                 side, end_name):
    """Step C fix E concern 5 (first branch): the path F.Cu -> via v0 -> B.Cu, and an open arm leaving v0
    on an inner layer, neither the via's entry nor its exit. The arm joins the pi end nearer in the
    stackup (F, In1, In2, B: In1.Cu is nearer F.Cu, side "a"; In2.Cu nearer B.Cu, side "b"), in both
    places the builder decides it: ``_region``'s ``side()`` starts the arm at that end's node (with the
    warning naming the layer and the end), and ``_via_side`` takes the arm's track over the via pad
    (half the pad, 0.3 mm) off that end's C, with the parent's own track there: that end holds 2 x 0.3
    mm, C = C/2 less both lines' C' x 0.3 mm, the other end only its own 0.3 mm (1e-9: sums of the
    same products)."""
    inp = B.channel_inputs(_layer_change_with_arm(f"si_build_arm_{side}", arm_layer), _channel(),
                           syn.si_materials(), t_r_s=RISE_S)
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    assert built.circuit is not None, built.issues
    parent, arm = inp.paths
    assert arm.parent == parent.index and arm.skip_region is not None
    assert parent.graph.nodes[arm.attach_node].layer == layer_name
    (via,) = [m for m in built.lumped if m.kind == "via" and m.item == "v0"]
    first = min((s for s in built.sections if s.path == arm.index), key=lambda s: s.start_mm)
    assert first.nodes[0] == via.nodes[0 if side == "a" else 1]                 # side(): the nearer end
    assert any(f"copper on {layer_name} joined at the {end_name} end of via v0's pi model" in w
               for w in built.warnings)
    half_pad = syn.LayerChange.VIA / 2
    disc = next(d for d in parent.discontinuities.discontinuities if d.kind == "via" and d.items == ("v0",))
    r = parent.extraction.sections.regions[disc.region]
    boundary = r.start_mm if side == "a" else r.end_mm
    own_seg = next(x for x in parent.extraction.segments
                   if abs((x.end_mm if side == "a" else x.start_mm) - boundary) <= 1e-6)
    arm_r = arm.extraction.sections.regions[arm.skip_region]
    arm_seg = next(x for x in arm.extraction.segments if abs(x.start_mm - arm_r.end_mm) <= 1e-6)
    assert own_seg.layer == end_name and arm_seg.layer == layer_name
    c_track = math.fsum(x.extraction.delay_s_per_m / x.extraction.z_line_ohm * half_pad * 1e-3
                        for x in (own_seg, arm_seg))
    other = "b" if side == "a" else "a"
    v = via.values
    assert v[f"track_{side}_mm"] == pytest.approx(2 * half_pad, rel=EXACT, abs=0.0)    # _via_side
    assert v[f"track_{other}_mm"] == pytest.approx(half_pad, rel=EXACT, abs=0.0)
    assert v[f"c_track_{side}_f"] == pytest.approx(c_track, rel=EXACT, abs=0.0)
    assert v[f"c_end_{side}_f"] == pytest.approx(v["c_end_f"] - c_track, rel=EXACT, abs=0.0)


@needs_rust
def test_a_through_via_with_no_copper_on_its_inner_layers_gives_no_join_warning():
    """Task 3.4 concern 1 (Step E fix wave): ``_region``'s ``side()`` mapped every node of the via region,
    the barrel's own In1.Cu / In2.Cu nodes included, and warned "copper on In1.Cu joined at the F.Cu end"
    for every through via. syn.layer_change_board (F.Cu -> through via v0 -> B.Cu, nothing on the inner
    layers but the planes of another net): no such warning; the pi model is built (the nodes still mapped).
    The arm test above keeps the warning where an inner-layer track leaves the via."""
    inp = B.channel_inputs(syn.layer_change_board(), _channel(), syn.si_materials(), t_r_s=RISE_S)
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    assert built.circuit is not None, built.issues
    assert [m for m in built.lumped if m.kind == "via" and m.item == "v0"]
    joins = [w for w in built.warnings if "joined at the" in w and "end of via" in w]
    assert joins == [], joins


def _via_in_pad_board(name):
    """syn.layer_change_board with test pad TP1 (F.Cu, 0.6 mm, at (X_VIA, 0)) on the path: the F.Cu track
    ends at the pad's centre and the through via v0 (drill 0.2, pad 0.4 mm) sits inside the pad, 0.1 mm
    past its centre (the pad and the via are one region, joined by a via-in-pad contact), then B.Cu to
    U2. The planes' holes are around the via, so most of TP1 lies over the In1.Cu plane's hole."""
    g = syn.LayerChange
    x_via = g.X_VIA + 0.1
    b = SyntheticBoard(name, syn.si_stackup())
    b.square_pad("U1", "1", g.NET, 0.0, 0.0, g.PAD, value="DRIVER")
    b.square_pad("U2", "1", g.NET, g.X1, 0.0, g.PAD, layers=(syn.B,), value="RECEIVER")
    b.square_pad("TP1", "1", g.NET, g.X_VIA, 0.0, g.PAD, value="TP")
    b.track(g.NET, F, g.W, (0.0, 0.0), (g.X_VIA, 0.0))
    b.typed_via(g.NET, x_via, 0.0, g.LAYERS, "through", 0.2, 0.4)
    b.track(g.NET, syn.B, g.W, (x_via, 0.0), (g.X1, 0.0))
    for layer in (IN1, syn.IN2):
        b.zone(g.GND, layer, box(*g.PLANE).difference(Point(x_via, 0.0).buffer(g.ANTIPAD / 2, quad_segs=16)))
    b.typed_via(g.GND, *g.STITCH, g.LAYERS, "through", g.DRILL, g.VIA)
    return b.snapshot()


@needs_rust
def test_in_a_via_in_pad_region_the_pads_node_cuts_the_pads_c():
    """Step C fix E concern 5 (second branch): in a region holding a pad and a via (a via in TP1's pad,
    the path F.Cu -> TP1 -> v0 -> B.Cu), the F.Cu track over the region beside the pad's node (half the
    pad, 0.3 mm) comes off the pad's C, not the via's: the pad's C is its model C less that line's C' x
    0.3 mm (1e-9), and the via's entry end C stays C/2 with nothing taken (exactly: no cut is added to
    it, max(0, c - 0.0) is c); the B.Cu track beside the via's B.Cu node comes off the via's exit end."""
    inp = B.channel_inputs(_via_in_pad_board("si_build_via_in_pad"), _channel(), syn.si_materials(),
                           t_r_s=RISE_S)
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    assert built.circuit is not None, built.issues
    (P,) = inp.paths
    disc = next(d for d in P.discontinuities.discontinuities if d.kind == "via" and d.items == ("v0",))
    r = P.extraction.sections.regions[disc.region]
    assert set(r.kinds) == {"pad", "via"} and r.node_items[0] == ("tp1_1",)
    seg_in = next(x for x in P.extraction.segments if abs(x.end_mm - r.start_mm) <= 1e-6)
    assert seg_in.layer == "F.Cu"
    half_pad = syn.LayerChange.PAD / 2
    c_in = seg_in.extraction.delay_s_per_m / seg_in.extraction.z_line_ohm * half_pad * 1e-3
    pad = next(m for m in built.lumped if m.kind == "pad" and m.item == "tp1_1")
    p = pad.values
    assert p["track_mm"] == pytest.approx(half_pad, rel=EXACT, abs=0.0)
    assert p["c_track_f"] == pytest.approx(c_in, rel=EXACT, abs=0.0)
    assert 0.0 < p["c_f"] == pytest.approx(p["c_model_f"] - c_in, rel=EXACT, abs=0.0)
    (via,) = [m for m in built.lumped if m.kind == "via" and m.item == "v0"]
    v = via.values
    assert v["track_a_mm"] == 0.0 and v["c_track_a_f"] == 0.0                   # no cut added: exactly 0
    assert v["c_end_a_f"] == v["c_end_f"]                                          # max(0, c - 0.0) is c
    assert v["track_b_mm"] > 0.0 and v["c_track_b_f"] > 0.0
    elements = {e.name: e for e in built.circuit.elements}
    assert elements["cvia:SIG/0:v0.a"].c_f == v["c_end_f"]                     # the same double, untouched
    assert elements["cpad:SIG/0:tp1_1"].c_f == pytest.approx(p["c_f"], rel=EXACT, abs=0.0)


@needs_rust
@pytest.mark.parametrize("end", ["path", "loop"])
def test_an_arm_coming_back_is_refused_by_the_walker_itself(end):
    """E-M6 (_arm's own refusal): an arm that comes back to the path or to itself is refused as LOOP_ARM
    by the walker, naming its items, with no path added (the proposal's PARALLEL_PATH flags such rings
    first on real boards; this checks the walker's own guard directly)."""
    from coppernicus.engine.si.discontinuities import BranchArm

    inp = inputs("tee")
    P = inp.paths[0]
    node = P.path.nodes[1]
    walker = B._Walker.__new__(B._Walker)                   # only the refusal's state is needed
    walker.issues, walker.paths = [], []
    arm = BranchArm(node=node, layer="F.Cu", items=("track#9",), length_mm=1.0, end=end, end_item="",
                    end_node=node)
    walker._arm(P.index, P.net, P.graph, P.path, arm, None)
    assert [i.kind for i in walker.issues] == [B.LOOP_ARM]
    assert walker.issues[0].items == ("track#9",) and walker.paths == []
    assert ("the path" if end == "path" else "itself") in walker.issues[0].message


@needs_rust
def test_a_pad_c_the_track_over_it_exceeds_is_floored_at_0_and_dropped():
    """E-M6 (pad C floored): a 1.0 mm track into a 0.2 mm driver pad holds more C' x length over the pad
    (0.1 mm of it) than the pad's own C: the pad's C is floored at 0, its element dropped from the
    circuit, its values kept (model C, track C, track length), and a warning says so."""
    board = _board("si_build_small_pad", [("SIG", 1.0, (0, 0), (40, 0))],
                   [("U1", "1", "SIG", 0.0, 0.0, 0.2, "DRIVER"),
                    ("U2", "1", "SIG", 40.0, 0.0, PAD, "RECEIVER")])
    inp = B.channel_inputs(board, _channel(), syn.si_materials(), t_r_s=RISE_S)
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    assert built.circuit is not None, built.issues
    pad = next(m for m in built.lumped if m.kind == "pad" and m.item == "u1_1")
    v = pad.values
    assert v["c_track_f"] >= v["c_model_f"] > 0.0
    assert v["track_mm"] == pytest.approx(0.2 / 2, rel=EXACT, abs=0.0)        # half the pad, centre to edge
    assert v["c_f"] == 0.0 and pad.elements == ()                    # floored: exactly 0 by max(0, .)
    assert not any(e.name.startswith("cpad:") and e.name.endswith(":u1_1") for e in built.circuit.elements)
    assert any(w.startswith("pad u1_1:") and "floored at 0" in w for w in built.warnings)


# ------------------------------------------------------------------------------------------------------ DC


@needs_rust
def test_dc_operating_point_is_the_resistive_divider(si_row):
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
        si_row("2.1-dc", abs(got - expect[pin]), EXACT * abs(expect[pin]), case="every probe")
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
def test_short_section_is_merged_from_the_edge_alone(si_row):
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
                                              + short[0].region_delay_s, rel=EXACT, abs=0.0)
    assert min(tline_delays(merged)) >= RISE_S / 20
    h0 = rule_b_step(merged)
    assert h0 == pytest.approx(RISE_S / 20, rel=EXACT, abs=0.0)
    assert all(s.how == B.LINE for s in kept.sections)
    tau_s = kept.shortest_line_delay_s
    assert tau_s == pytest.approx(short[0].delay_s, rel=EXACT, abs=0.0) and tau_s < h0
    stop = 0.6e-9
    m = math.ceil(h0 / tau_s)                    # the kept run's step: <= its delay, on the merged grid
    a, a2 = run(merged, h0, stop), run(merged, h0 / 2, stop)
    k, k2 = run(kept, h0 / m, stop), run(kept, h0 / m / 2, stop)
    pins = ("U2.1", "U1.1")
    worst, err_m, err_k = compare_runs(a, a2, k, k2, m, [merged.probes[p] for p in pins],
                                       [kept.probes[p] for p in pins])
    si_row("2.1-short-merged", worst, EPS / 2 + err_m + err_k, case="0.01 mm piece")
    assert worst <= EPS / 2 + err_m + err_k, (worst, err_m, err_k)


@needs_rust
def test_short_mismatched_section_is_kept_as_the_shortest_line(si_row):
    """(ii) A 0.5 mm piece of 0.1 mm track (Gamma ~ 0.26, delay ~ 2.8 ps < t_r/20): its bound is over
    eps/2, so it stays a line: the circuit's shortest line is exactly its delay (what rule B's start
    step then takes), never below eps t_r/4."""
    inp = inputs("mismatch")
    built = B.build_channel(inp, ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    kept = [s for s in built.sections if s.bound_pct_of_swing is not None]
    assert len(kept) == 1 and kept[0].how == B.LINE and kept[0].bound_pct_of_swing / 100 > EPS / 2
    assert built.shortest_line_delay_s == pytest.approx(kept[0].line_delay_s, rel=EXACT, abs=0.0)
    assert built.shortest_line_delay_s < RISE_S / 20
    si_row("2.1-short-kept", built.shortest_line_delay_s, EPS * RISE_S / 4, rule="ge",
           case="0.5 mm of 0.1 mm track")
    assert built.shortest_line_delay_s >= EPS * RISE_S / 4
    assert built.limiting_line in kept[0].elements
    assert any("kept as a line" in a for a in built.assumptions)
    h = rule_b_step(built)
    assert h == pytest.approx(kept[0].line_delay_s, rel=EXACT, abs=0.0)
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
    assert s.delay_s + s.region_delay_s == pytest.approx(tau, rel=EXACT, abs=0.0)
    bound = 3 * tau / SLOW_RISE_S
    assert s.bound_pct_of_swing / 100 == pytest.approx(bound, rel=EXACT, abs=0.0)
    if key == "floor_drop":
        assert tau <= EPS * SLOW_RISE_S / 6 and bound <= EPS / 2 and s.how == B.DROPPED
        assert any("dropped" in a for a in built.assumptions)
        lines = B.build_channel(inp, ends=ends(drv, rx, rise_s=None))
        h = rule_b_step(lines, SLOW_RISE_S)
        assert h == pytest.approx(tau, rel=EXACT, abs=0.0)
        stop = 3e-9
        a, a2 = run(built, h, stop), run(built, h / 2, stop)
        k, k2 = run(lines, h, stop), run(lines, h / 2, stop)
        pins = ("U1.1", "U2.1", "U3.1")
        worst, err_a, err_k = compare_runs(a, a2, k, k2, 1, [built.probes[p] for p in pins],
                                           [lines.probes[p] for p in pins])
        assert worst <= EPS / 2 + err_a + err_k, (worst, err_a, err_k)
    else:
        assert tau > EPS * SLOW_RISE_S / 6 and bound > EPS / 2 and s.how == B.LINE
        assert built.shortest_line_delay_s == pytest.approx(s.line_delay_s, rel=EXACT, abs=0.0)
        assert s.line_delay_s >= EPS * SLOW_RISE_S / 6


def _window_sums(points, width_s):
    """For each point (delay, value): the sum of the values within [delay, delay + width_s]."""
    pts = sorted(points)
    return [math.fsum(c for t, c in pts if t0 <= t <= t0 + width_s) for t0, _ in pts]


@needs_rust
def test_merge_budget_per_rise_time_window():
    """Short mismatched pieces close together (the "budget" board: three pieces of 0.1 mm track, 0.13,
    0.15 and 0.17 mm long, 0.3 mm apart), each merging within eps/2: the merge bounds (each merged piece's
    |Gamma| 2 tau/t_r against the line it ends up in, recomputed here from the sections; a dropped line's
    3 tau/t_r) inside any window of t_r, in delay from the driver, add up to <= eps/2; the largest
    contributors were kept as lines, each at least as large as any bound left within t_r of it, and without
    them the window would exceed eps/2. (Until Step C's fix wave this ran on the stripline's via
    transitions; with the track over the via pads now given to the segments beside them, that board no
    longer needs the window rule: see
    test_stripline_needs_no_window_rule_since_the_via_track_keeps_its_delay.)"""
    inp = inputs("budget")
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
def test_stripline_needs_no_window_rule_since_the_via_track_keeps_its_delay():
    """Step C fix wave (via regions): the 0.3 mm of track over each via pad, now kept on the segments
    beside the via, makes those segments' bounds exceed eps/2 (kept as lines), so the pieces that still
    merge sum to less than eps/2 in every window: no line is kept by the window rule (it kept 2 before,
    largest window 0.40 % of the swing), and the shortest line is no shorter than before (1.30 ps)."""
    built = B.build_channel(inputs("stripline"), ends=ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))]))
    assert built.circuit is not None, built.issues
    assert not any(s.kept_by_budget for s in built.sections)
    assert built.merge_bound_pct_of_swing / 100 <= EPS / 2
    assert built.shortest_line_delay_s >= 1.30e-12
    print(f"\nstripline: largest window {built.merge_bound_pct_of_swing:.3g} % of the swing, shortest line "
          f"{built.shortest_line_delay_s:.4g} s ({built.limiting_line})")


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
def test_branch_lattice_plateaus(si_row):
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
    si_row("2.1-branch-lattice", np.max(np.abs(at(d, edge + settle, 2 * trunk - settle) - alpha)), tol,
           case="driver")
    assert np.max(np.abs(at(d, edge + settle, 2 * trunk - settle) - alpha)) <= tol
    first = min(arms.values())
    second = at(d, 2 * trunk + edge + settle, 2 * trunk + 2 * first - settle)
    si_row("2.1-branch-lattice", np.max(np.abs(second - alpha * (1 + gamma_t))), tol, case="driver")
    assert np.max(np.abs(second - alpha * (1 + gamma_t))) <= tol
    for pin, arm in arms.items():
        v = at(built.probes[pin], trunk + arm + edge + settle, trunk + arm + 2 * first - settle)
        si_row("2.1-branch-lattice", np.max(np.abs(v - alpha * (1 + gamma_t))), tol, case="receivers")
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
        assert math.fsum(p.path.track_length_mm for p in paths) == pytest.approx(board, rel=EXACT, abs=0.0)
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
        assert m.values["c_f"] == pytest.approx(m.values["delay_s"] / m.values["z0_ohm"], rel=EXACT, abs=0.0)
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
def test_refuses_a_loop(si_row):
    si_row("2.1-refusals", case="loop arm")
    board = _line("si_build_loop", [(W, (0, 0), (40, 0)), (W, (10, 0), (10, 5)), (W, (10, 5), (30, 5)),
                                    (W, (30, 5), (30, 0))])
    inp = B.channel_inputs(board, _channel(), syn.si_materials())
    issue = _refused(inp, B.LOOP_ARM, "track#1")
    assert "ring" in issue.message


@needs_rust
def test_refuses_a_series_capacitor(si_row):
    si_row("2.1-refusals", case="series C")
    board = dc_board(series="C9", series_value="100n")
    channel = _channel(series={"C9": {"from_value": "100n", "capacitance_f": 100e-9}},
                       shunt={"R2": {"from_value": "100R", "resistance_ohm": 100.0},
                              "R3": {"from_value": "470R", "resistance_ohm": 470.0, "rail_v": RAIL_V},
                              "C1": {"from_value": "100p", "capacitance_f": 100e-12}})
    inp = B.channel_inputs(board, channel, syn.si_materials())
    issue = _refused(inp, B.SERIES_CAPACITOR, "C9")
    assert "C9" in issue.message and not inp.paths                # refused before any extraction


@needs_rust
def test_refuses_a_shunt_to_a_rail_without_rail_v(si_row):
    si_row("2.1-refusals", case="shunt without rail_v")
    inp = B.channel_inputs(dc_board(), dc_channel(rail_v=None), syn.si_materials())
    issue = _refused(inp, B.SHUNT_NEEDS_RAIL, "R3")
    assert "R3" in issue.message and "+3V3" in issue.message and "rail_v" in issue.message


@needs_rust
def test_refuses_an_unconfirmed_part(si_row):
    si_row("2.1-refusals", case="unconfirmed part")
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


@needs_rust
def test_build_takes_the_same_waveform_targets_as_the_inputs():
    """Step C fix wave E-M11: build_channel refused only a target <= 0 and took 100 % or more, which
    channel_inputs refuses; it now refuses the same range (above 0, below 100 %). The result names its
    eps as a fraction of the swing (GC3), the old name kept as an alias."""
    inp = inputs("series_r")
    the_ends = ends(thevenin(1.0, 50.0), [("U2.1", load(50.0))])
    for bad in (100.0, 150.0, 0.0, -1.0, math.nan):
        with pytest.raises(B.BuildError, match="below 100"):
            B.build_channel(inp, ends=the_ends, waveform_error_pct_of_swing=bad)
        with pytest.raises(ValueError, match="below 100"):
            B.channel_inputs(syn.series_r_board(), _channel(), syn.si_materials(),
                             waveform_error_pct_of_swing=bad)
    built = B.build_channel(inp, ends=the_ends, waveform_error_pct_of_swing=99.0)
    assert built.eps_fraction_of_swing == pytest.approx(0.99, rel=EXACT, abs=0.0)
    assert built.eps == pytest.approx(built.eps_fraction_of_swing, rel=EXACT, abs=0.0)


@needs_rust
def test_channel_inputs_asks_the_cancel_before_and_between_its_paths(monkeypatch):
    """Step E fix wave (sectperf carry): the cooperative cancel reaches channel_inputs' loops, as it does
    the extraction's. ``cancelled()`` True from the start: the engine's Cancelled, before any extraction
    (never an issue of the result). On the series-R board (two nets, so two paths: SIG_A, then SIG_B through
    R1), a cancel that turns True once the first path is extracted stops before the second path's
    extraction: extract_channel is called once."""
    from coppernicus.engine import Cancelled
    board = syn.series_r_board()
    channel = _channel(series={"R1": {"from_value": "33R", "resistance_ohm": 33.0}})
    calls = []
    real = B.extract_channel

    def counted(*a, **kw):
        calls.append(kw.get("cancelled"))
        return real(*a, **kw)
    monkeypatch.setattr(B, "extract_channel", counted)
    with pytest.raises(Cancelled):
        B.channel_inputs(board, channel, syn.si_materials(), t_r_s=RISE_S, cancelled=lambda: True)
    assert calls == []
    with pytest.raises(Cancelled):
        B.channel_inputs(board, channel, syn.si_materials(), t_r_s=RISE_S, cancelled=lambda: bool(calls))
    assert len(calls) == 1 and calls[0] is not None             # and the extraction was handed the cancel
    inp = B.channel_inputs(board, channel, syn.si_materials(), t_r_s=RISE_S, cancelled=lambda: False)
    assert not inp.blocked and len(inp.paths) == 2
