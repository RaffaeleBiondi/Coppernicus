"""The board's temperature over time (coppernicus.engine.thermal_transient), on synthetic boards:
closed forms, the steady state of ``solve --thermal``, the energy balance, the time-step check, the
heat capacities, and the seam that takes the matrix from KiPI."""

import dataclasses
import math

import numpy as np
import pytest
from kipi.core.progress import NULL
from kipi.core.solver import direct
from kipi.dc.thermal.model import ThermalSettings
from shapely.geometry import box
from test_part_bodies import model, rect, write_parts_board, write_wrl

from coppernicus.engine import Board, Cancelled, thermal, thermal_transient
from coppernicus.engine.board import EngineError
from coppernicus.engine.part_bodies import part_bodies
from coppernicus.engine.synthetic import (
    IN1,
    IN2,
    B,
    F,
    SyntheticBoard,
    four_layer_stackup,
    power_chain_board,
    power_chain_project,
    strip_board,
    two_layer_stackup,
)
from coppernicus.engine.thermal import thermal_matrix
from coppernicus.engine.thermal_transient import (
    TransientTooLarge,
    solve_thermal_transient,
    thermal_transient_estimate,
)
from coppernicus.engine.tree import solve_project_tree
from coppernicus.project import Load, Project, Rail, Source, ThermalOptions
from coppernicus.thermal_transient import (
    FROM_MODEL,
    FROM_USER,
    NO_CAPACITY,
    HeatProbe,
    PartHeatOverride,
    StateHeat,
    ThermalState,
    ThermalTransientRequest,
    TimelineStep,
)

AMBIENT = 20.0


def request(timeline=((0, 100, "on"),), dt=1.0, states=None, **kw):
    steps = {"run": [TimelineStep(*s) for s in timeline]} if not isinstance(timeline, dict) else {
        k: [TimelineStep(*s) for s in v] for k, v in timeline.items()}
    return ThermalTransientRequest(states={"on": ThermalState()} if states is None else states,
                                   timelines=steps, dt_s=dt, **kw)


def ground(amps, ref, net="GND"):
    return Load(ref, amps, ["1"], ground_pins=["2"], ground_net=net)


@pytest.fixture(scope="module")
def chain():
    return Board(power_chain_board())


def chain_project(**thermal_options):
    project = power_chain_project()
    project.thermal = ThermalOptions(ambient_c=AMBIENT, iterations=1, **{"grid_mm": 1.0, **thermal_options})
    return project


# ---------------------------------------------------------------------- a uniform board

W, H, P_W = 40.0, 20.0, 0.8


@pytest.fixture(scope="module")
def plate():
    """Copper on the whole of both faces."""
    b = SyntheticBoard("plate", two_layer_stackup())
    for layer in (F, B):
        b.zone("VCC", layer, box(0, 0, W, H))
    b.square_pad("J1", "1", "VCC", 5, 10, 2.0)
    b.square_pad("U1", "1", "VCC", 35, 10, 2.0)
    return Board(b.snapshot(outline=box(0, 0, W, H)))


@pytest.fixture()
def uniform_heat(monkeypatch):
    """Every state heats every cell of the plate alike, on both faces, instead of its DC losses."""
    x, y = np.meshgrid(np.arange(0.5, W), np.arange(0.5, H))
    xy = np.tile(np.column_stack([x.ravel(), y.ravel()]), (2, 1))
    layers = np.repeat([F, B], x.size)

    def states(board, project, req, names, progress):
        return {n: (StateHeat(n, P_W, {"copper": P_W}, True), xy, np.full(len(xy), P_W / len(xy)), layers)
                for n in names}
    monkeypatch.setattr(thermal_transient, "_solve_states", states)


def plate_project():
    return Project(rails=[Rail("VCC", sources=[Source("J1", 1.0)], loads=[Load("U1", 1.0)])],
                   thermal=ThermalOptions(ambient_c=AMBIENT, grid_mm=1.0))


def test_a_uniform_board_follows_the_lumped_exponential(plate, uniform_heat):
    """T = ambient + P/G·(1 − e^(−t/τ)), G = 2·h·area, τ = C/G, C from the materials."""
    c = W * H * (2 * 0.035 * 3.45e-3 + 1.5 * 2.0e-3)
    g = 2 * 10e-6 * W * H
    tau = c / g
    r = solve_thermal_transient(plate, plate_project(), request([(0, 400, "on")], dt=2.0,
                                                                probes=[HeatProbe("mid", 20, 10)]))
    assert r.lumped_tau_s == pytest.approx(tau, rel=1e-9) and tau == pytest.approx(162.075)
    run = r.runs["run"]
    exact = AMBIENT + P_W / g * (1 - np.exp(-run.times_s / tau))
    [probe] = run.probes
    error = np.abs(probe.t_c - exact).max()
    assert error < 0.004 * P_W / g                             # dt/2τ·e⁻¹ of the final rise, about
    assert error == pytest.approx(run.check.error_c, rel=0.05)     # what the dt/2 check states
    assert run.board_max_c == pytest.approx(probe.t_c, abs=1e-9)   # the same everywhere
    for part in run.parts:
        assert part.mean_c == pytest.approx(probe.t_c, abs=1e-4)


def test_the_heat_capacities_are_the_materials(plate, uniform_heat):
    r = solve_thermal_transient(plate, plate_project(), request())
    c = r.capacity
    assert c.copper_j_per_k == pytest.approx(W * H * 0.07 * 3.45e-3, rel=1e-12)
    assert c.laminate_j_per_k == pytest.approx(W * H * 1.5 * 2.0e-3, rel=1e-12)
    assert c.laminate_check_j_per_k == pytest.approx(W * H * 1.57 * 2.0e-3, rel=1e-12)
    assert c.parts_j_per_k == 0 and c.total_j_per_k == c.copper_j_per_k + c.laminate_j_per_k
    assert not [w for w in r.warnings if "laminate" in w]


@pytest.mark.parametrize("dielectrics", ["given", "missing"])
def test_each_layer_takes_half_of_the_laminate_on_each_side(dielectrics):
    """Four layers, copper on one of them over half the board; without the dielectrics the gaps
    between the layers give the same."""
    b = SyntheticBoard("four", four_layer_stackup())
    b.zone("VCC", IN1, box(0, 0, 10, 10))
    b.square_pad("U1", "1", "VCC", 5, 5, 1.0, layers=(IN1,))
    snap = b.snapshot(outline=box(0, 0, 20, 10))
    if dielectrics == "missing":
        snap.stackup.dielectrics.clear()
    m = thermal_matrix(snap, ThermalSettings(grid_mm=1.0), NULL)
    grid, c = thermal_transient._board_capacity(Board(snap), m)
    lam = np.array([0.1, 0.1 + 0.5, 0.5 + 0.1, 0.1]) * 2.0e-3           # 0.2, 1.0, 0.2 mm
    assert grid[:, 5, 15] == pytest.approx(lam)
    assert grid[:, 5, 5] == pytest.approx(lam + np.array([0, 0.0175 * 3.45e-3, 0, 0]))
    assert c.copper_j_per_k == pytest.approx(100 * 0.0175 * 3.45e-3)
    assert [cu.id for cu in snap.stackup.copper] == [F, IN1, IN2, B]


def test_a_stackup_whose_laminate_does_not_fill_the_board_is_warned_of(chain):
    snap = power_chain_board()
    snap.stackup.dielectrics[0].thickness_mm = 3.0
    r = solve_thermal_transient(Board(snap), chain_project(), request(dt=50))
    assert any("laminate's heat capacity" in w and "stackup" in w for w in r.warnings)


# ---------------------------------------------------------------------- against solve --thermal

@pytest.mark.parametrize("options", [{}, {"load_heat": True, "regulator_heat": "part_pads"}])
def test_after_a_long_time_it_is_the_steady_board_temperature(chain, options):
    """The same board and heat (one pass, the copper at 20 °C) as ``solve --thermal``."""
    project = chain_project(**options)
    steady = solve_project_tree(chain, project, thermal=True).thermal
    r = solve_thermal_transient(chain, project, request([(0, 1e5, "on")], dt=500, check_until_s=0))
    run = r.runs["run"]
    assert r.states["on"].heat_w == pytest.approx(steady.heat_w, rel=1e-12)
    assert r.states["on"].heat_by_kind_w == pytest.approx(steady.heat_by_kind_w)
    assert run.check is None and run.board_max_c[-1] == pytest.approx(steady.peak_c, rel=1e-6)
    [saved] = run.saved
    for mine, theirs in zip(saved.maps, steady.maps, strict=True):
        assert (mine.layer_id, mine.layer_name) == (theirs.layer_id, theirs.layer_name)
        assert np.array_equal(mine.x_mm, theirs.x_mm) and np.array_equal(mine.y_mm, theirs.y_mm)
        assert np.allclose(mine.t_c, theirs.t_c, rtol=1e-6, equal_nan=True)


IDLE = ThermalState({"+3V3": [ground(0.0, "U4")], "+1V8": [ground(0.1, "U3")]})


def test_the_energy_put_in_is_stored_or_given_to_the_ambient(chain):
    """Two states and a pause, changing off the time steps."""
    r = solve_thermal_transient(chain, chain_project(), request(
        [(0, 20.3, "on"), (20.3, 31, None), (31, 60, "idle")], dt=0.7,
        states={"on": ThermalState(), "idle": IDLE}))
    run, on, idle = r.runs["run"], r.states["on"].heat_w, r.states["idle"].heat_w
    assert 0 < idle < on / 10
    e = run.energy
    assert e.heat_j == pytest.approx(20.3 * on + 29 * idle, rel=1e-9)
    assert e.stored_j > 0 and e.to_ambient_j > 0 and abs(e.residual_j) < 1e-9 * e.heat_j
    assert run.heat_w.sum() * run.dt_s == pytest.approx(e.heat_j)
    assert run.dt_s == pytest.approx(60 / 86) and len(run.times_s) == 87
    assert run.times_s[-1] == pytest.approx(60)
    assert not [w for w in r.warnings if "balance" in w]


def test_halving_the_step_changes_the_result_as_the_check_says(chain):
    """The check of the run at dt is the largest change of the run at dt/2; it halves with the step
    (first order) and is about half of the run's own error, against a run at dt/32."""
    def run(dt, probes=(), until=None):
        return solve_thermal_transient(chain, chain_project(), request(
            [(0, 60, "on")], dt=dt, probes=probes, check_until_s=until)).runs["run"]
    check = run(0.5).check
    assert check.whole_span and check.until_s == 60 and len(check.by_step_c) == 120
    assert check.by_step_c.max() == check.difference_c and check.layer == "F.Cu"
    worst = [HeatProbe("worst", check.x_mm, check.y_mm, check.layer)]
    coarse, half, fine = run(0.5, worst), run(0.25, worst), run(0.5 / 32, worst, until=0)
    gap = np.abs(coarse.probes[0].t_c - half.probes[0].t_c[::2])
    assert gap.max() == pytest.approx(check.difference_c, rel=1e-9)
    assert coarse.times_s[int(gap.argmax())] == pytest.approx(check.t_s)
    assert check.by_step_c[-1] / half.check.by_step_c[-1] == pytest.approx(2.0, rel=0.05)
    error = np.abs(coarse.probes[0].t_c - fine.probes[0].t_c[::32]).max()
    assert error == pytest.approx(check.error_c, rel=0.15) and check.error_c == 2 * check.difference_c


def test_the_check_can_cover_a_stated_part(chain):
    whole = solve_thermal_transient(chain, chain_project(), request(dt=1.0)).runs["run"]
    part = solve_thermal_transient(chain, chain_project(), request(dt=1.0, check_until_s=9.5)).runs["run"]
    assert part.check.until_s == 10.0 and part.check.whole_span is False
    assert 0 < part.check.difference_c <= whole.check.difference_c
    assert np.array_equal(part.board_max_c, whole.board_max_c)


# ---------------------------------------------------------------------- states, timelines, output

HOT = {"on": ThermalState(), "hot": ThermalState({"+3V3": [ground(2.0, "U4")]})}


def test_a_state_too_short_for_the_step_is_named(chain):
    """Its heat is averaged over the step, in the run at dt/2 nearly as much, so the check misses its peak."""
    steps = [(0, 30, None), (30, 32, "hot"), (32, 60, None)]
    r = solve_thermal_transient(chain, chain_project(load_heat=True), request(steps, dt=10, states=HOT))
    run = r.runs["run"]
    fine = solve_thermal_transient(chain, chain_project(load_heat=True),
                                   request(steps, dt=0.05, states=HOT)).runs["run"]
    assert fine.board_max_c.max() > run.board_max_c.max() + 1.5 * run.check.error_c
    assert r.short_states(run) == {"hot": 2}
    [said] = [w for w in r.warnings if "state hot lasts 2 s" in w]
    assert "a dt_s of 1 s or less" in said and "does not cover it" in said
    for timeline, dt, short in (
            ([(0, 20, "hot"), (20, 60, None)], 10, {}),                             # two steps are enough
            ([(0, 5, "hot"), (5, 20, "hot"), (20, 60, None)], 10, {}),              # one stretch
            ([(0, 30, "on"), (30, 35, None), (35, 60, "on")], 10, {}),              # a pause has no peak
            ([(0, 15, "hot"), (15, 40, "on"), (40, 47, "hot"), (47, 60, None)], 10, {"hot": 7})):
        r = solve_thermal_transient(chain, chain_project(), request(timeline, dt=dt, states=HOT))
        assert r.short_states(r.runs["run"]) == short, timeline
        assert bool([w for w in r.warnings if "averages its heat" in w]) is bool(short)


@pytest.mark.parametrize("dt", [0.05, 0.5, 5.0])
@pytest.mark.parametrize("starts, steps", [(4, 2), (4.25, 2.5), (4.5, 3), (4.75, 8.5)])
def test_a_resolved_peak_is_within_the_error_stated_there(chain, dt, starts, steps):
    """What a verdict rests on: against steps 40 times smaller, wherever the state starts and ends in a
    step, the peak missed is within the time-step error of that place, which a verdict counts twice."""
    end = starts + steps
    timeline = [(0, starts * dt, None), (starts * dt, end * dt, "hot"), (end * dt, 16 * dt, None)]
    kw = {"timeline": timeline, "states": HOT, "save_at_s": []}
    project = chain_project(load_heat=True)
    run = solve_thermal_transient(chain, project, request(dt=dt, **kw)).runs["run"]
    fine = solve_thermal_transient(chain, project, request(dt=dt / 40, check_until_s=0, **kw)).runs["run"]
    assert fine.board_max_c.max() - run.board_max_c.max() <= run.check.error_c + run.between_c
    for p in run.parts:
        assert fine.part(p.name).max_c.max() - p.max_c.max() <= p.error_c + p.between_c + 1e-3
    assert max(p.error_c for p in run.parts) <= run.check.error_c + 1e-9


def test_a_step_longer_than_the_boards_time_scale_is_named(chain):
    r = solve_thermal_transient(chain, chain_project(), request([(0, 1000, "on")], dt=200))
    assert r.step_too_long(r.runs["run"]) and r.lumped_tau_s < 200
    assert any("longer than the time scale of the whole board" in w for w in r.warnings)
    r = solve_thermal_transient(chain, chain_project(), request([(0, 1000, "on")], dt=100))
    assert not r.step_too_long(r.runs["run"]) and not [w for w in r.warnings if "time scale" in w]


@pytest.mark.parametrize("island", [False, True])
def test_a_load_no_copper_reaches_is_named(island):
    project = chain_project(load_heat=True)
    if island:
        project.rails[1].loads.append(ground(3.0, "U9"))
    r = solve_thermal_transient(Board(power_chain_board(island=True)), project, request(dt=10))
    assert r.states["on"].not_reached == (["U9 (3 A)"] if island else [])
    assert bool([w for w in r.warnings if "their heat is missing" in w]) is island


def test_a_regulator_kipi_makes_a_load_is_not_a_lost_one(chain):
    """With +1V8 excluded, KiPI adds its regulator's input as a load the project does not list."""
    project = chain_project(max_temp_c=5000.0)
    project.engine_options = {"excluded_nets": ["+1V8"]}
    assert solve_thermal_transient(chain, project, request(dt=10)).states["on"].not_reached == []
    tree = solve_project_tree(chain, project, thermal=True)
    assert "U2 (input)" in [ld.name for ld in tree.loads] and tree.not_reached == []


def test_a_state_replaces_the_loads_of_the_rails_it_names(chain):
    r = solve_thermal_transient(chain, chain_project(), request(
        [(0, 5, "on"), (5, 10, "u4 off")], states={
            "on": ThermalState(), "u4 off": ThermalState({"+3V3": []}),
            "unused": ThermalState({"+1V8": []})}))
    assert list(r.states) == ["on", "u4 off"] and r.estimate.dc_solves == 2
    alone = chain_project()
    alone.rails[1].loads = []
    heat = solve_project_tree(chain, alone, thermal=True).thermal.heat_w
    assert r.states["u4 off"].heat_w == pytest.approx(heat, rel=1e-9) and heat < r.states["on"].heat_w


def test_several_timelines_share_the_board_and_give_what_each_gives_alone(chain):
    both = {"a": [(0, 20, "on")], "b": [(0, 10, None), (10, 30, "on")]}
    r = solve_thermal_transient(chain, chain_project(), request(both, save_at_s=[0, 15, 30]))
    assert list(r.runs) == ["a", "b"]
    for name, steps in both.items():
        alone = solve_thermal_transient(chain, chain_project(), request(steps)).runs["run"]
        assert r.runs[name].board_max_c == pytest.approx(alone.board_max_c, rel=1e-12)
    assert [(s.requested_s, s.t_s) for s in r.runs["a"].saved] == [(0, 0), (15, 15)]     # it ends at 20 s
    assert [s.t_s for s in r.runs["b"].saved] == [0, 15, 30]
    first = r.runs["b"].saved[0].maps[0]
    assert np.nanmin(first.t_c) == np.nanmax(first.t_c) == AMBIENT
    assert np.all(r.runs["b"].board_max_c[:11] == AMBIENT)               # nothing powered


def test_curves_and_maps_agree(chain):
    r = solve_thermal_transient(chain, chain_project(), request(
        dt=2.0, probes=[HeatProbe("top", 32.5, 1.5), HeatProbe("bottom", 32.5, 1.5, "B.Cu")]))
    run = r.runs["run"]
    top, bottom = run.saved[-1].maps
    assert [p.probe.layer for p in run.probes] == ["F.Cu", "B.Cu"]
    assert run.probes[0].t_c[-1] == pytest.approx(top.at(32.5, 1.5), abs=1e-4)
    assert run.probes[1].t_c[-1] == pytest.approx(bottom.at(32.5, 1.5), abs=1e-4)
    assert run.board_max_c[-1] == pytest.approx(max(top.peak_c, bottom.peak_c), abs=1e-4)
    u4 = run.part("U4")                                       # 47 mm long pads at x 46 to 47
    under = top.t_c[(top.y_mm > 0) & (top.y_mm < 2)][:, (top.x_mm > 46) & (top.x_mm < 47)]
    assert u4.max_c[-1] == pytest.approx(under.max(), abs=1e-4)
    assert u4.mean_c[-1] == pytest.approx(under.mean(), abs=1e-4)
    assert len(u4.max_c) == len(run.times_s) == 51 and u4.max_c[0] == AMBIENT


def test_all_layers_and_a_warm_start():
    b = SyntheticBoard("four", four_layer_stackup())
    b.zone("VCC", IN1, box(0, 0, 20, 10))
    b.square_pad("J1", "1", "VCC", 2, 5, 1.0, layers=(IN1,))
    b.square_pad("U1", "1", "VCC", 18, 5, 1.0, layers=(IN1,))
    project = Project(rails=[Rail("VCC", sources=[Source("J1", 1.0)], loads=[Load("U1", 2.0)])],
                      thermal=ThermalOptions(ambient_c=AMBIENT, grid_mm=1.0))
    r = solve_thermal_transient(Board(b.snapshot(outline=box(0, 0, 20, 10))), project,
                                request([(0, 3000, None)], dt=10, start_c=60.0, all_layers=True,
                                        save_at_s=[0, 3000]))
    start, end = r.runs["run"].saved
    assert [m.layer_name for m in start.maps] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"] == r.layers
    assert all(np.all(m.t_c == 60.0) for m in start.maps) and r.start_c == 60.0
    assert all(AMBIENT <= m.peak_c < AMBIENT + 1e-3 for m in end.maps)    # it cools to the ambient
    assert r.runs["run"].energy.stored_j < 0 < r.runs["run"].energy.to_ambient_j and r.states == {}


# ---------------------------------------------------------------------- parts

@pytest.fixture(scope="module")
def parts_board(tmp_path_factory):
    folder = tmp_path_factory.mktemp("parts")
    write_wrl(folder / "body.wrl", (6, 6, 2))
    court = rect(-4, -4, 4, 4)
    return Board.open(write_parts_board(folder / "b.kicad_pcb", [
        ("U1", 10, 10, 0, "top", court + model("body.wrl")),
        ("U2", 30, 10, 0, "bottom", rect(-4, -4, 4, 4, "B.CrtYd") + model("body.wrl")),
        ("U3", 50, 10, 0, "top", court), ("R1", 20, 25, 0, "top", ""), ("X1", 90, 90, 0, "top", court)]))


def parts_project(board):
    return Project(rails=[], thermal=ThermalOptions(ambient_c=AMBIENT, grid_mm=1.0))


@pytest.fixture()
def no_tree(monkeypatch):
    """These boards have no rails: only what a timeline without states needs is set up."""
    from types import SimpleNamespace
    settings = SimpleNamespace(conductor_by_layer={}, via_rules=None)
    setup = SimpleNamespace(settings=settings, vrms=[])
    monkeypatch.setattr(thermal_transient, "to_pisetup", lambda b, p: setup)


def test_part_bodies_add_their_boxes_heat_capacity(parts_board, no_tree):
    def solve(**heat):
        return solve_thermal_transient(parts_board, parts_project(parts_board), request(
            [(0, 10, None)], states={}, part_heat={k: PartHeatOverride(**v) for k, v in heat.items()}))
    r = solve()
    parts = {p.name: p for p in r.parts}
    assert parts["U1"].j_per_k == pytest.approx(72 * 1.8e-3) == parts["U2"].j_per_k
    assert parts["U1"].source == FROM_MODEL and parts["U3"].source == parts["R1"].source == NO_CAPACITY
    assert r.capacity.parts_j_per_k == pytest.approx(144 * 1.8e-3)
    assert [p.name for p in r.parts_without_capacity()] == ["U3", "R1"] and "X1" not in parts
    [bare] = [w for w in r.warnings if "add no heat capacity" in w]
    assert "2 of 4 parts" in bare and "68 mm²" in bare and "U3, R1" in bare       # 64 + 4 × 1
    assert any("outside the board's outline" in w and "X1" in w for w in r.warnings)

    r = solve(U1={"j_mm3_k": 3.6e-3}, U2={"j_per_k": 0.0}, U3={"j_per_k": 1.5}, R1={"j_mm3_k": 1e-3})
    parts = {p.name: p for p in r.parts}
    assert parts["U1"].j_per_k == pytest.approx(72 * 3.6e-3) and parts["U1"].source == FROM_MODEL
    assert (parts["U2"].j_per_k, parts["U2"].source) == (0.0, FROM_USER)
    assert (parts["U3"].j_per_k, parts["U3"].source) == (1.5, FROM_USER)
    assert parts["R1"].source == NO_CAPACITY and any("given for R1 is not used" in w for w in r.warnings)
    with pytest.raises(EngineError, match="U9, not a part"):
        solve(U9={"j_per_k": 1.0})


def test_a_part_marked_dnp_adds_no_heat_capacity_unless_the_user_gives_it(tmp_path, no_tree):
    write_wrl(tmp_path / "body.wrl", (6, 6, 2))
    body = "(attr smd dnp)" + rect(-4, -4, 4, 4) + model("body.wrl")
    board = Board.open(write_parts_board(tmp_path / "b.kicad_pcb", [("U1", 10, 10, 0, "top", body)]))

    def part(**heat):
        r = solve_thermal_transient(board, parts_project(board), request(
            [(0, 10, None)], states={}, part_heat={"U1": PartHeatOverride(**heat)} if heat else {}))
        return r.parts[0], [w for w in r.warnings if "add no heat capacity" in w]
    p, [bare] = part()
    assert (p.j_per_k, p.source) == (0.0, NO_CAPACITY) and "not fitted (marked DNP in KiCad): U1" in bare
    p, bare = part(j_per_k=2.0)
    assert (p.j_per_k, p.source, p.reason, bare) == (2.0, FROM_USER, "", [])
    p, bare = part(j_mm3_k=1e-3)
    assert p.j_per_k == pytest.approx(72e-3) and p.source == FROM_MODEL and bare == []


def test_a_parts_heat_capacity_is_on_the_cells_under_it_on_its_side(parts_board):
    m = thermal_matrix(parts_board.snapshot, ThermalSettings(grid_mm=1.0), NULL)
    capacity = np.zeros(m.g.shape[0])
    cells = thermal_transient._Cells(m.model)
    thermal_transient._parts(parts_board, request(), part_bodies(parts_board), m, cells, capacity)
    grid = m.grid(capacity)
    for layer, x in ((0, 10), (1, 30)):
        on = np.argwhere(grid[layer] > 0)
        assert len(on) == 64 and grid[layer].max() == pytest.approx(72 * 1.8e-3 / 64)
        assert np.abs(m.model.x[on[:, 1]] - x).max() < 4 and np.abs(m.model.y[on[:, 0]] - 10).max() < 4
    assert grid.sum() == pytest.approx(144 * 1.8e-3)


def test_a_part_smaller_than_a_cell_takes_the_nearest_one(chain):
    m = thermal_matrix(chain.snapshot, ThermalSettings(grid_mm=1.0), NULL)
    cells = thermal_transient._Cells(m.model)
    [cell] = cells.under(box(10.05, 0.05, 10.2, 0.2))
    assert np.hypot(*(cells.xy[cell] - (10.125, 0.125))) < 0.71 and cell == cells.at(10.125, 0.125)
    assert cells.at(-50, 0) == -1


def test_the_3d_models_are_read_first_and_the_read_can_be_cancelled(parts_board, monkeypatch):
    """A bad file must not come after minutes of solves."""
    monkeypatch.setattr(thermal_transient, "_solve_states", lambda *a: pytest.fail("solved first"))
    asked = []

    def bodies(board, variables, check):
        asked.append(check)
        check()
        pytest.fail("not cancelled")
    monkeypatch.setattr(thermal_transient, "part_bodies", bodies)
    with pytest.raises(Cancelled):
        solve_thermal_transient(parts_board, parts_project(parts_board), request(), cancelled=lambda: True)
    assert len(asked) == 1


def test_a_heavy_part_heats_more_slowly(chain):
    r = [solve_thermal_transient(chain, chain_project(), request(
        dt=2.0, part_heat={"U1": PartHeatOverride(j_per_k=c)})).runs["run"].part("U1").mean_c
        for c in (0.0, 2.0)]
    assert np.all(r[1][1:] < r[0][1:] - 1)


# ---------------------------------------------------------------------- the request and the estimate

@pytest.mark.parametrize("timeline, words", [
    ([], "no steps"), ([(1, 2, "on")], "0 s is expected"), ([(0, 1, "on"), (2, 3, "on")], "without gaps"),
    ([(0, 2, "on"), (1, 3, "on")], "overlaps"), ([(0, 0, "on")], "end after it starts"),
    ([(0, 1, "off")], "'off', which is not defined"), ([(0, math.nan, "on")], "must be a number"),
])
def test_a_timeline_that_cannot_run_is_refused(chain, timeline, words):
    with pytest.raises(EngineError, match=words):
        thermal_transient_estimate(chain, chain_project(), request({"run": timeline}))


@pytest.mark.parametrize("change, words", [
    ({"dt": 0}, "above 0"), ({"dt": True}, "time step"), ({"save_at_s": [101]}, "after every timeline's end"),
    ({"save_at_s": [-1]}, "at least 0"), ({"check_until_s": -1}, "at least 0"), ({"start_c": "x"}, "start"),
    ({"states": {"on": ThermalState({"+9V": []})}}, r"\+9V, not a rail"), ({"timeline": {}}, "no timeline"),
    ({"part_heat": {"U1": PartHeatOverride()}}, "one of the two"),
    ({"part_heat": {"U1": PartHeatOverride(j_per_k=-1)}}, "at least 0"),
])
def test_a_request_that_cannot_run_is_refused(chain, change, words):
    with pytest.raises(EngineError, match=words):
        solve_thermal_transient(chain, chain_project(), request(**change))


@pytest.mark.parametrize("probe, words", [(HeatProbe("p", 500, 500), "outside the board"),
                                          (HeatProbe("p", 10, 1, "In7.Cu"), "no copper layer In7.Cu")])
def test_a_probe_off_the_board_is_refused(chain, probe, words):
    with pytest.raises(EngineError, match=words):
        solve_thermal_transient(chain, chain_project(), request(probes=[probe]))


def test_the_estimate_counts_what_will_run(chain):
    req = request({"a": [(0, 10.2, "on")], "b": [(0, 5, None)]}, check_until_s=4, save_at_s=[0, 5, 10])
    e = thermal_transient_estimate(chain, chain_project(), req)
    assert (e.unknowns, e.layers, e.cell_mm) == (1224, 2, 1.0)
    assert e.steps == {"a": 11, "b": 5} and e.check_steps == {"a": 10, "b": 8}
    assert (e.dc_solves, e.factorizations, e.risk) == (1, 2, False) and "1,224 unknowns" in e.text
    r = solve_thermal_transient(chain, chain_project(), req)
    assert {k: len(v.times_s) - 1 for k, v in r.runs.items()} == e.steps and r.estimate == e
    kept = sum(m.t_c.nbytes for v in r.runs.values() for s in v.saved for m in s.maps)
    kept += sum(c.max_c.nbytes + c.mean_c.nbytes for v in r.runs.values() for c in v.parts)
    kept += sum(v.times_s.nbytes + v.heat_w.nbytes + v.board_max_c.nbytes for v in r.runs.values())
    assert e.saved_bytes == pytest.approx(kept, rel=1e-9)
    assert e.total_bytes == e.factor_bytes + e.step_bytes + e.saved_bytes
    assert thermal_transient_estimate(chain, chain_project(), request(check_until_s=0)).factorizations == 1


def test_the_estimate_follows_the_factorizations_order(chain, monkeypatch):
    """The board temperature's fit is for KiPI's order; the symmetric one takes less."""
    fit = 2 * thermal_transient.thermal.thermal_ram_estimate(1224, 2, None).bytes
    for on, share in ((True, 0.75), (False, 1.0)):
        monkeypatch.setattr(thermal_transient.superlu_order, "active", lambda part, on=on: on)
        e = thermal_transient_estimate(chain, chain_project(), request())
        assert e.factor_bytes == pytest.approx(share * fit) and ("symmetric order" in e.text) == on


def test_over_the_machines_memory_nothing_is_solved_unless_confirmed(chain, monkeypatch):
    monkeypatch.setattr(thermal_transient, "total_memory_bytes", lambda: 1_000_000)
    calls = []
    real = thermal_transient._solve
    monkeypatch.setattr(thermal_transient, "_solve", lambda *a: calls.append(1) or real(*a))
    with pytest.raises(TransientTooLarge, match="more than this machine's 1 MB") as e:
        solve_thermal_transient(chain, chain_project(), request(dt=20))
    assert e.value.estimate.risk is True and "grid_mm" in str(e.value) and not calls
    assert solve_thermal_transient(chain, chain_project(), request(dt=20), confirm_large=True).estimate.risk


def test_it_can_be_cancelled(chain):
    said = []
    with pytest.raises(Cancelled):
        solve_thermal_transient(chain, chain_project(), request(), progress=said.append,
                                cancelled=lambda: any("Timeline" in s for s in said))


def test_the_assumptions_say_what_is_fixed_and_what_is_not_verified(chain):
    project = chain_project()
    project.settings.copper_temp_c = 60.0
    r = solve_thermal_transient(chain, project, request(dt=20))
    text = "\n".join(r.assumptions)
    for words in ("stay the same while the state lasts", "copper_temp_c (60 °C)", "UNVERIFIED",
                  "not calibrated", "implicit Euler", "junction", "Laminate FR4"):
        assert words in text
    hot, cold = r.states["on"].heat_by_kind_w, solve_thermal_transient(
        chain, chain_project(), request(dt=20)).states["on"].heat_by_kind_w
    assert hot["copper"] / cold["copper"] == pytest.approx(1 + 0.00393 * 40, rel=0.02)


# ---------------------------------------------------------------------- the matrix from KiPI

SETTINGS = ThermalSettings(grid_mm=1.0, ambient_c=AMBIENT)


@pytest.fixture()
def no_source(monkeypatch):
    """The packaged app, where KiPI's source cannot be read: the other checks stand alone."""
    monkeypatch.setattr(thermal, "_matrix_source_sha256", lambda: None)


def test_the_matrix_is_the_one_kipi_solves(chain):
    """G·(KiPI's own steady rise) = the heat, and KiPI's function is back afterwards."""
    before = direct.factorize
    m = thermal_matrix(chain.snapshot, SETTINGS, NULL)
    assert direct.factorize is before
    kipis = thermal.BoardThermalModel(chain.snapshot, SETTINGS)
    heat = kipis.empty_heat()
    kipis.deposit(heat, np.array([[32.5, 1.5], [80.0, 1.0]]), np.array([1.0, 0.5]), np.array([F, B]))
    rise = m.vector(kipis.solve(heat)) - AMBIENT
    assert np.allclose(m.g @ rise, m.vector(heat), atol=1e-9)
    assert np.array_equal(np.nan_to_num(m.grid(m.vector(heat))), heat) and not m.b_fixed.any()
    with pytest.raises(RuntimeError, match="no factorization"):
        m.model.solve(heat)


def test_the_kipi_the_matrix_is_taken_from_is_pinned(monkeypatch):
    """Fails when KiPI's heat model changes, at any commit: read kipi/dc/thermal/model.py again
    (the assembly in BoardThermalModel.__init__, _layer_copper) before updating
    MATRIX_SOURCE_SHA256."""
    assert thermal._matrix_source_sha256() == thermal.MATRIX_SOURCE_SHA256
    assert thermal.matrix_seam_problem() is None


def test_a_changed_kipi_is_refused(chain, monkeypatch):
    def refused(words):
        assert words in thermal.matrix_seam_problem()
        with pytest.raises(EngineError, match="cannot be"):
            thermal_matrix(chain.snapshot, SETTINGS, NULL)
        with pytest.raises(EngineError, match="cannot be"):
            solve_thermal_transient(chain, chain_project(), request())
    with monkeypatch.context() as p:
        p.setattr(thermal.kipi, "__version__", "9.9.9")
        refused("this is KiPI 9.9.9")
    with monkeypatch.context() as p:
        p.setattr(direct, "factorize", lambda A, warn=None: None)
        refused("direct.factorize takes (A, warn), not (A, warn, superlu)")
    with monkeypatch.context() as p:
        p.setattr(thermal, "layer_copper", None)
        refused("_layer_copper is not a function here")

    class Changed(thermal.BoardThermalModel):
        pass
    monkeypatch.setattr(thermal, "BoardThermalModel", Changed)     # the same calls, another source
    refused("is not the one of the KiPI")


def _changed(edit):
    """KiPI's model with ``edit(model)`` after it is built, as a changed assembly would leave it."""
    class Changed(thermal.BoardThermalModel):
        def __init__(self, snap, settings, progress=NULL, conductor_by_layer=None, via_rules=None):
            super().__init__(snap, settings, progress, conductor_by_layer, via_rules)
            edit(self)
    return Changed


@pytest.mark.parametrize("edit, words", [
    (lambda m: setattr(m, "g_conv", m.g_conv * 1.001), "rows do not sum"),
    (lambda m: setattr(m, "g_vertical", m.g_vertical * 1.001), "not ordered by cell"),
    (lambda m: m.inside.__setitem__(0, False), "not 1020"),
    (lambda m: delattr(m, "_b_fix"), "has no _b_fix"),
    (lambda m: direct.factorize(m._solve), "2 matrices"),
])
def test_a_matrix_that_contradicts_the_model_is_refused(chain, monkeypatch, no_source, edit, words):
    monkeypatch.setattr(thermal, "BoardThermalModel", _changed(edit))
    before = direct.factorize
    with pytest.raises(EngineError, match=words):
        thermal_matrix(chain.snapshot, SETTINGS, NULL)
    assert direct.factorize is before


def test_an_order_by_layer_first_is_refused():
    """The unknowns numbered the other way round (layer by layer) are told apart."""
    m = thermal_matrix(strip_board(), SETTINGS, NULL)
    n = m.g.shape[0]
    other = np.arange(n).reshape(-1, 2).T.ravel()
    wrong = dataclasses.replace(m, g=m.g[other][:, other].tocsc())
    assert "not ordered by cell" in thermal._matrix_mismatch(wrong)
    lopsided = m.g.tolil()
    lopsided[0, 1] *= 2
    assert "not symmetric" in thermal._matrix_mismatch(dataclasses.replace(m, g=lopsided.tocsc()))
    assert thermal._matrix_mismatch(m) is None


def test_other_threads_keep_kipis_factorization(chain, monkeypatch, no_source):
    import threading

    import scipy.sparse as sp
    got = []

    def edit(_model):
        def solve():
            got.append(direct.factorize(sp.identity(3, format="csc") * 2.0)(np.ones(3)))
        t = threading.Thread(target=solve)
        t.start()
        t.join()
    monkeypatch.setattr(thermal, "BoardThermalModel", _changed(edit))
    thermal_matrix(chain.snapshot, SETTINGS, NULL)
    assert got[0] == pytest.approx([0.5] * 3)
