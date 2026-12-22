"""The watts a part dissipates by itself (``thermal: dissipation_w``, and per state in the transient):
the project file, where the heat goes, that it is added to the other heat with a warning, what is refused,
that the steady solve and the transient agree, and where it is shown. Synthetic boards only."""

import dataclasses
import json
from pathlib import Path

import numpy as np
import pytest
from kipi.core.progress import NULL
from kipi.dc.pi.tree import solve_tree
from shapely.geometry import box
from test_part_bodies import write_parts_board

from coppernicus import ci
from coppernicus.cli import EXIT_NOT_JUDGED, main
from coppernicus.engine import Board
from coppernicus.engine.board import EngineError
from coppernicus.engine.pisetup import to_pisetup
from coppernicus.engine.synthetic import (
    B,
    F,
    SyntheticBoard,
    coupled_noise_board,
    coupled_noise_project,
    power_chain_board,
    power_chain_project,
    save_snapshot,
    two_layer_stackup,
)
from coppernicus.engine.thermal import (
    _heat,
    check_dissipation,
    solve_kipi_reference,
    thermal_settings,
)
from coppernicus.engine.thermal_transient import solve_thermal_transient, thermal_transient_estimate
from coppernicus.engine.tree import solve_project_tree
from coppernicus.project import Load, Project, ProjectError, Rail, Source, ThermalOptions
from coppernicus.service import ServiceError, Session
from coppernicus.temperature import (
    dissipation_text,
    judge,
    temperature_text,
    thermal_summary,
    thermal_verdict,
)
from coppernicus.thermal_transient import ThermalState, ThermalTransientRequest, TimelineStep

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "transient" / "transient.coppernicus.yml"
WHERE = "thermal: dissipation_w"
KIND = "part dissipation"


@pytest.fixture(scope="module")
def chain():
    return Board(power_chain_board())


def chain_project(**options):
    project = power_chain_project()
    project.thermal = ThermalOptions(**{"enabled": True, "iterations": 1, "grid_mm": 1.0, **options})
    return project


def request(timeline=((0, 10, "on"),), dt=1.0, states=None, **kw):
    return ThermalTransientRequest(states=states or {"on": ThermalState()}, dt_s=dt,
                                   timelines={"run": [TimelineStep(*s) for s in timeline]}, **kw)


# ---------------------------------------------------------------------- the project file

STATES = {"boot": {"dissipation_w": {"U1": 3}}, "idle": {"loads": {"+3V3": []}, "dissipation_w": {"U2": 0}},
          "run": {}}


def with_states(states=STATES, **thermal):
    return Project.from_dict({"board": "b.kicad_pcb", "thermal": {**thermal, "transient": {
        "states": states, "timelines": {"t": [[0, 10, next(iter(states))]]}, "dt_s": 1}}})


def test_the_watts_are_read_and_written_back(tmp_path):
    project = with_states(dissipation_w={"U1": 2, "U2": 0.5})
    again = Project.load(project.save(tmp_path / "p.coppernicus.yml"))
    for p in (project, again):
        assert p.thermal.dissipation_w == {"U1": 2.0, "U2": 0.5}
        states = p.thermal_transient.states
        assert states["boot"] == ThermalState({}, {"U1": 3.0}) and states["run"] == ThermalState()
        assert states["idle"] == ThermalState({"+3V3": []}, {"U2": 0.0})
    assert again.to_dict() == project.to_dict()
    block = project.to_dict()["thermal"]["transient"]["states"]
    assert block["run"] == {} and block["boot"] == {"dissipation_w": {"U1": 3.0}}


@pytest.mark.parametrize("value, words", [
    ({"U1": -0.1}, "U1 must be at least 0"), ({"U1": float("nan")}, "U1 must be a finite number"),
    ({"U1": float("inf")}, "U1 must be a finite number"), ({"U1": "lots"}, "U1 must be a number"),
    ({"U1": True}, "U1 must be a number"), ({"U1": None}, "U1 must be a number"), (2.0, "must be a mapping"),
    ({1: 2.0}, "quote it"), ({"": 2.0}, "a name is empty"),
])
def test_a_value_that_is_no_dissipation_is_refused(value, words):
    with pytest.raises(ProjectError) as e:
        ThermalOptions(dissipation_w=value)
    assert words in str(e.value) and WHERE in str(e.value)
    with pytest.raises(ProjectError) as e:
        with_states({"boot": {"dissipation_w": value}})
    assert words in str(e.value) and "transient: state boot: dissipation_w" in str(e.value)


# ---------------------------------------------------------------------- where the heat goes

def test_it_is_spread_over_the_parts_pads_as_a_regulators_loss_is(chain):
    """U1: two pads on F.Cu and one on B.Cu. The watts entered for it land on the same points, in the same
    shares, as its own loss with part_pads."""
    project = chain_project(regulator_heat="part_pads")
    setup, ts = to_pisetup(chain, project), thermal_settings(project.thermal)
    tree = solve_tree(chain.snapshot, setup, NULL)
    xy, w, layers, kinds = _heat(tree, chain.snapshot, setup, ts, "part_pads")
    more_xy, more_w, more_layers, more = _heat(tree, chain.snapshot, setup, ts, "part_pads",
                                               dissipation={"U1": 0.6, "U2": 0.0})
    n = len(w)
    assert np.array_equal(more_w[:n], w) and np.array_equal(more_xy[:n], xy)     # the rest is as it was
    assert more == {**kinds, KIND: pytest.approx(0.6)}
    pads = [p for p in chain.snapshot.pads if p.footprint == "U1"]
    assert more_w[n:] == pytest.approx([0.2] * 3)
    assert {(*map(float, p), int(k)) for p, k in zip(more_xy[n:], more_layers[n:])} == {
        (*map(float, p.position), p.layers[0]) for p in pads}
    [loss] = [v.p_loss for v in tree.vrms if v.name == "U1"]
    own = {(*p, int(k)): x for p, k, x in zip(xy.tolist(), layers, w)}
    for p, k, x in zip(more_xy[n:].tolist(), more_layers[n:], more_w[n:]):
        assert own[(*p, int(k))] / loss == pytest.approx(x / 0.6)


def test_a_part_that_computes_no_loss_heats_the_board_by_its_watts(chain):
    base = solve_project_tree(chain, chain_project()).thermal
    tree = solve_project_tree(chain, chain_project(dissipation_w={"J1": 0.05}))
    t = tree.thermal
    assert t.heat_by_kind_w[KIND] == 0.05 and t.heat_w == pytest.approx(base.heat_w + 0.05, rel=1e-12)
    assert t.dissipation_w == {"J1": 0.05} and t.warnings == [] == base.warnings
    rise = t.maps[0].t_c - base.maps[0].t_c                        # largest at J1's pad on F.Cu
    i, j = np.unravel_index(np.nanargmax(rise), rise.shape)
    assert np.nanmin(rise) > 0 and abs(t.maps[0].x_mm[j] - 0.5) <= 1.0
    [line] = [a for a in t.assumptions if a.startswith("Part dissipation")]
    assert "J1 0.05 W" in line and "The die is hotter than the board under it" in line


def test_without_an_entry_nothing_changes(chain, tmp_path):
    """No key, an empty one and 0 W give the same numbers; without watts no output names them."""
    plain = solve_project_tree(chain, chain_project(iterations=2))
    zero = solve_project_tree(chain, chain_project(iterations=2, dissipation_w={"U3": 0.0}))
    assert all(np.array_equal(a.t_c, b.t_c, equal_nan=True)
               for a, b in zip(plain.thermal.maps, zero.thermal.maps, strict=True))
    assert zero.thermal.heat_by_kind_w == plain.thermal.heat_by_kind_w and not zero.warnings
    doc = thermal_summary(plain)
    assert "dissipation" not in json.dumps([doc, temperature_text(doc), plain.assumptions, plain.warnings])
    session = Session(out_dir=tmp_path)
    doc = session.solve_thermal_transient(EXAMPLE, dt_s=30.0, maps=False, html="")
    assert "dissipat" not in json.dumps(doc)
    assert "dissipat" not in Path(doc["report_file"]).read_text(encoding="utf-8")
    assert "dissipation_w" not in Path(EXAMPLE).read_text(encoding="utf-8")


# ---------------------------------------------------------------------- added to the other heat

def test_it_is_added_to_the_heat_of_the_same_part_and_said(chain):
    """A regulator (its loss at its output pins), a load with load_heat, a link: both count, with a warning
    that names the part and both figures."""
    watts = {"U1": 0.5, "U3": 0.25, "FB1": 0.1, "J1": 0.2}
    base = solve_project_tree(chain, chain_project(load_heat=True))
    tree = solve_project_tree(chain, chain_project(load_heat=True, dissipation_w=watts))
    kinds, other = tree.thermal.heat_by_kind_w, base.thermal.heat_by_kind_w
    assert kinds == {**{k: pytest.approx(w) for k, w in other.items()}, KIND: pytest.approx(1.05)}
    said = {w.split(":")[0]: w for w in tree.thermal.warnings}
    assert list(said) == ["U1", "U3", "FB1"] and set(said.values()) <= set(tree.warnings)      # not J1
    [loss] = [v.p_loss_w for v in tree.vrms if v.name == "U1"]
    assert "the 0.5 W entered" in said["U1"] and f"regulator U1, {loss:.3g} W" in said["U1"]
    assert "the 0.25 W entered" in said["U3"] and "as a load (load_heat), 3.6 W" in said["U3"]
    assert "the 0.1 W entered" in said["FB1"] and f"as a link, {other['DC connections']:.3g} W" in said["FB1"]
    # Without load_heat the load's power is not counted: nothing to warn of.
    off = solve_project_tree(chain, chain_project(dissipation_w={"U3": 0.25})).thermal
    assert off.warnings == [] and "loads" not in off.heat_by_kind_w


def test_a_bucks_loss_is_named_for_its_ic_and_its_inductor_wherever_it_is_put():
    board = Board(coupled_noise_board())
    for mode, share in (("output_pads", {}), ("part_pads", {}), ("part_pads", {"U1": 40})):
        project = coupled_noise_project()
        project.thermal = ThermalOptions(enabled=True, iterations=1, regulator_heat=mode,
                                         output_part_heat_pct=share, dissipation_w={"U1": 0.1, "L1": 0.2})
        tree = solve_project_tree(board, project)
        [loss] = [v.p_loss_w for v in tree.vrms if v.name == "U1"]
        assert [w.split(":")[0] for w in tree.thermal.warnings] == ["U1", "L1"]
        assert all(f"the conversion loss of regulator U1, {loss:.3g} W" in w for w in tree.thermal.warnings)


# ---------------------------------------------------------------------- what is refused

def refused(board, watts):
    with pytest.raises(EngineError) as e:
        check_dissipation(board, {WHERE: watts})
    assert str(e.value).startswith(f"{WHERE}: ")
    return str(e.value)


def test_a_part_that_cannot_take_the_heat_is_refused(tmp_path):
    board = Board.open(write_parts_board(tmp_path / "b.kicad_pcb", [
        ("U1", 10, 10, 0, "top", "(attr smd)"), ("U2", 20, 10, 0, "top", "(attr smd dnp)"),
        ("U3", 30, 10, 0, "top", ""), ("U3", 40, 10, 0, "top", ""), ("U4", 200, 10, 0, "bottom", "")]))
    check_dissipation(board, {WHERE: {"U1": 1.0}})
    assert "U9 is not on the board" in refused(board, {"U1": 1.0, "U9": 1.0})
    assert "U2 is marked DNP" in refused(board, {"U2": 0.0})
    assert "U3 is on the board 2 times" in refused(board, {"U3": 1.0})
    assert "U4 is outside the board's outline" in refused(board, {"U4": 1.0})


def test_a_part_without_a_copper_pad_is_refused():
    b = SyntheticBoard("bare", two_layer_stackup())
    b.zone("VCC", F, box(0, 0, 10, 10))
    b.square_pad("U1", "1", "VCC", 5, 5, 1.0)
    snap = b.snapshot(outline=box(0, 0, 10, 10))
    for pad in snap.pads:
        pad.shapes.clear()
    assert "U1 has no copper pad" in refused(Board(snap), {"U1": 1.0})


def test_an_unknown_part_is_refused_before_anything_is_solved(chain, monkeypatch):
    from coppernicus.engine import thermal, thermal_transient
    for module, name in ((thermal, "_electrothermal"), (thermal_transient, "_solve")):
        monkeypatch.setattr(module, name, lambda *a, **k: pytest.fail("solved"))
    with pytest.raises(EngineError, match="thermal: dissipation_w: U9 is not on the board"):
        solve_project_tree(chain, chain_project(dissipation_w={"U9": 1}))
    states = {"on": ThermalState(), "unused": ThermalState({}, {"U9": 1.0})}
    with pytest.raises(EngineError, match="transient: state unused: dissipation_w: U9 is not on"):
        solve_thermal_transient(chain, chain_project(), request(states=states))
    with pytest.raises(EngineError, match="state on: dissipation_w U3 must be a number at least 0"):
        solve_thermal_transient(chain, chain_project(),
                                request(states={"on": ThermalState({}, {"U3": -1.0})}))


def test_kipis_own_solve_is_no_reference_with_it(chain):
    with pytest.raises(EngineError, match="dissipation_w"):
        solve_kipi_reference(chain, chain_project(load_heat=True, dissipation_w={"U3": 1}))


# ---------------------------------------------------------------------- over time

@pytest.mark.parametrize("options", [{}, {"load_heat": True, "regulator_heat": "part_pads"}])
def test_after_a_long_time_it_is_the_steady_temperature(chain, options):
    """The same parts and watts, the project's in one run and the state's in the other."""
    watts = {"U1": 0.2, "U4": 0.3, "J1": 0.1}
    steady = solve_project_tree(chain, chain_project(**options, ambient_c=20.0, dissipation_w=watts)).thermal
    for project, state in ((chain_project(**options, ambient_c=20.0, dissipation_w=watts), ThermalState()),
                           (chain_project(**options, ambient_c=20.0, dissipation_w={"U1": 9.0, "J1": 0.1}),
                            ThermalState({}, {"U1": 0.2, "U4": 0.3}))):
        r = solve_thermal_transient(chain, project, request([(0, 1e5, "on")], dt=500, check_until_s=0,
                                                            states={"on": state}))
        on = r.states["on"]
        assert on.dissipation_w == watts and on.heat_w == pytest.approx(steady.heat_w, rel=1e-12)
        assert on.heat_by_kind_w == pytest.approx(steady.heat_by_kind_w)
        for mine, theirs in zip(r.runs["run"].saved[0].maps, steady.maps, strict=True):
            assert np.allclose(mine.t_c, theirs.t_c, rtol=1e-6, equal_nan=True)
        assert len([w for w in r.warnings if w.startswith("State on: U1: the 0.2 W entered")]) == 1


def test_a_state_names_the_parts_it_changes(chain):
    """A part named in a state has that value there, one not named keeps the project's, 0 is none; a step
    without a state has no heat at all."""
    project = chain_project(dissipation_w={"J1": 0.5, "U4": 0.25})
    states = {"as is": ThermalState(), "boot": ThermalState({}, {"J1": 2.0, "U3": 1.0}),
              "off": ThermalState({}, {"J1": 0.0, "U4": 0.0})}
    req = request([(0, 10, "as is"), (10, 15.5, "boot"), (15.5, 20, "off"), (20, 30, None)], states=states)
    r = solve_thermal_transient(chain, project, req)
    assert {n: s.dissipation_w for n, s in r.states.items()} == {
        "as is": {"J1": 0.5, "U4": 0.25}, "boot": {"J1": 2.0, "U4": 0.25, "U3": 1.0},
        "off": {"J1": 0.0, "U4": 0.0}}
    assert [r.states[n].heat_by_kind_w.get(KIND, 0.0) for n in states] == pytest.approx([0.75, 3.25, 0.0])
    run = r.runs["run"]
    assert r.dissipation_j(run) == pytest.approx(10 * 0.75 + 5.5 * 3.25) and run.heat_w[-1] == 0
    assert run.energy.balanced and run.energy.heat_j == pytest.approx(
        sum(r.states[n].heat_w * s for n, s in (("as is", 10), ("boot", 5.5), ("off", 4.5))))
    text = thermal_transient_estimate(chain, project, req).text
    assert "state as is J1 0.5 W, U4 0.25 W; state boot J1 2 W, U3 1 W, U4 0.25 W; state off" in text


# ---------------------------------------------------------------------- where it is shown

@pytest.fixture()
def heated(tmp_path):
    """The transient example with C1 dissipating 0.4 W, 1 W in the boot, and U2 on top of its load power."""
    project = Project.load(EXAMPLE)
    project.board = project.board_path().as_posix()
    project.thermal = dataclasses.replace(project.thermal, dissipation_w={"C1": 0.4, "U2": 0.2})
    project.thermal_transient.states["boot"].dissipation_w = {"C1": 1.0}
    return project.save(tmp_path / "t.coppernicus.yml")


def test_a_part_marked_dnp_in_the_example_is_refused(heated):
    project = Project.load(heated)
    project.thermal.dissipation_w["U3"] = 1.0
    project.save(heated)
    for solve in (Session().solve_thermal_transient, lambda p: Session().solve_tree(p, thermal=True)):
        with pytest.raises(ServiceError) as e:
            solve(heated)
        assert e.value.code == "solve_failed" and "U3 is marked DNP" in e.value.message


def test_the_transients_files_and_text_show_the_parts_and_their_watts(heated, tmp_path, capsys,
                                                                      monkeypatch):
    from matplotlib.axes import Axes
    titles, plain = [], Axes.set_title
    monkeypatch.setattr(Axes, "set_title", lambda ax, text, *a, **k: (titles.append(text),
                                                                      plain(ax, text, *a, **k))[1])
    main(["thermal-transient", str(heated), "--dt", "10", "--no-maps", "--html", "--out",
          str(tmp_path / "o")])
    text = capsys.readouterr().out
    assert "part dissipation (dissipation_w, entered): C1 1 W, U2 0.2 W" in text
    assert "part dissipation 1.2 W" in text and "The die is hotter than the board under it" in text
    assert "Part dissipation entered (dissipation_w): state boot C1 1 W, U2 0.2 W; state run C1 0.4 W" in text
    assert "warning: State run: U2: the 0.2 W entered" in text
    [summary] = (tmp_path / "o").glob("*_summary.json")
    doc = json.loads(summary.read_text(encoding="utf-8"))
    assert [s["dissipation_w"] for s in doc["states"]] == [{"C1": 1.0, "U2": 0.2}, {"C1": 0.4, "U2": 0.2}]
    cold = next(t for t in doc["timelines"] if t["timeline"] == "cold start")
    assert cold["energy"]["part_dissipation_j"] == pytest.approx(60 * 1.2 + 540 * 0.6)
    [own] = {t for t in titles if "dashed" in t}
    assert "part dissipation" in own and "boot: C1 1 W, U2 0.2 W\nrun: C1 0.4 W, U2 0.2 W" in own
    page = next((tmp_path / "o").glob("*.html")).read_text(encoding="utf-8")
    assert "<th>Part dissipation, entered</th>" in page and "<td>C1 1 W, U2 0.2 W</td>" in page
    assert "Of which part dissipation (J)" in page and "<td class=num>396</td>" in page


def test_the_steady_solve_shows_them_and_takes_a_what_if(heated, tmp_path):
    session = Session(out_dir=tmp_path / "s")
    doc = session.solve_tree(heated, thermal=True)
    assert doc["thermal"]["dissipation_w"] == {"C1": 0.4, "U2": 0.2}
    assert doc["thermal"]["heat_by_kind_w"][KIND] == pytest.approx(0.6)
    assert doc["thermal_estimate"]["text"].endswith("Part dissipation entered (dissipation_w): C1 0.4 W, "
                                                    "U2 0.2 W.")
    lines = temperature_text(doc["thermal"])
    assert "  part dissipation (dissipation_w, entered): C1 0.4 W, U2 0.2 W" in lines
    other = session.solve_tree(heated, thermal_options={"dissipation_w": {"C1": 1.5}})
    assert other["thermal"]["dissipation_w"] == {"C1": 1.5}
    with pytest.raises(ServiceError) as e:
        session.solve_tree(heated, thermal_options={"dissipation_w": {"C1": -1}})
    assert e.value.code == "invalid_input" and "C1 must be at least 0" in e.value.message
    assert Project.load(heated).thermal.dissipation_w == {"C1": 0.4, "U2": 0.2}


def test_write_project_keeps_them(heated, tmp_path):
    Session(out_dir=tmp_path / "s").write_project(heated, settings={"copper_temp_c": 50.0},
                                                  overwrite=True)
    again = Project.load(heated)
    assert again.settings.copper_temp_c == 50.0 and again.thermal.dissipation_w == {"C1": 0.4, "U2": 0.2}
    assert again.thermal_transient.states["boot"].dissipation_w == {"C1": 1.0}


def test_the_list_of_parts_is_largest_first_and_can_be_cut():
    watts = {"U1": 0.5, "U2": 2.25, "U3": 0.1, "U4": 0.2}
    assert dissipation_text(watts) == "U2 2.25 W, U1 0.5 W, U4 0.2 W, U3 0.1 W"
    assert dissipation_text(watts, 2) == "U2 2.25 W, U1 0.5 W, 2 more 0.3 W" and dissipation_text({}) == ""


# ---------------------------------------------------------------------- the app

def test_the_app_shows_them_and_saves_what_it_opened(heated):
    pytest.importorskip("PySide6")
    from test_app_window import run_in_window
    run_in_window(f'''
        from pathlib import Path
        from coppernicus.engine.tree import solve_project_tree
        from coppernicus.project import Project
        for kind in ("critical", "warning", "information", "question"):     # never block
            setattr(QtWidgets.QMessageBox, kind,
                    staticmethod(lambda *_a, **_k: QtWidgets.QMessageBox.Discard))
        path = Path({str(heated)!r})
        before = Project.load(path)
        window.open_project(path)
        panel = window.thermal_panel
        panel.ambient.setValue(31.0)                     # an edit in the form keeps the entries
        window.save_project()
        after = Project.load(path)
        assert after.thermal.ambient_c == 31.0
        assert after.thermal.dissipation_w == before.thermal.dissipation_w == {{"C1": 0.4, "U2": 0.2}}
        assert after.thermal_transient == before.thermal_transient
        project = window.merged.project
        text, _risk = panel.show_estimate(window.board, project.thermal)
        assert "Part dissipation entered (dissipation_w): C1 0.4 W, U2 0.2 W." in text, text
        panel.set_tree(solve_project_tree(window.board, project, thermal=True))
        shown = panel.details.text()
        assert "part dissipation 0.6 W" in shown and "in the project file: C1 0.4 W, U2 0.2 W" in shown, shown
        assert "Warning: U2: the 0.2 W entered" in panel.notes.toPlainText()
    ''')


# ---------------------------------------------------------------------- the limits of the steady solve

def off_the_rails(tmp_path, amps=0.1, long=False, **options):
    """A board whose part U7 sits on nets that are not in the project, away from the solved copper; saved,
    with its project. ``long``: a narrow rail that heats itself instead of a square one."""
    b = SyntheticBoard("sig", two_layer_stackup())
    x_part, width = (90, 100) if long else (38, 50)
    b.zone("+5V", F, box(0, 0, 60, 3) if long else box(0, 0, 20, 20))
    b.zone("GND", B, box(0, 0, 60 if long else 20, 20))
    for ref, x in (("J1", 1 if long else 2), ("U1", 57 if long else 15)):
        at = box(x, 0.5, x + 2, 2.5) if long else box(x, 8, x + 2, 12)
        b.pad(ref, "1", "+5V", at, layers=(F,))
        b.pad(ref, "2", "GND", at, layers=(B,))
    if not long:
        b.zone("SIG", F, box(35, 5, 45, 15))
        b.pad("U7", "2", "SIG2", box(41, 8, 43, 10), layers=(F,))
    b.pad("U7", "1", "SIG", box(x_part, 8, x_part + 2, 10), layers=(F,))
    save_snapshot(b.snapshot(outline=box(0, 0, width, 20)), tmp_path / "sig.kipi.json.gz")
    ground = {"ground_pins": ["2"], "ground_net": "GND"}
    project = Project(board="sig.kipi.json.gz", rails=[Rail(
        "+5V", sources=[Source("J1", 5.0, ["1"], **ground)], loads=[Load("U1", amps, ["1"], **ground)])])
    project.thermal = ThermalOptions(**{"enabled": True, "grid_mm": 1.0, **options})
    return project.save(tmp_path / "sig.coppernicus.yml")


def steady(path, **options):
    project = Project.load(path)
    project.thermal = dataclasses.replace(project.thermal, **options)
    return solve_project_tree(Board.open(project.board_path()), project)


def test_a_limit_does_not_pass_while_a_part_heats_the_board_over_it(tmp_path):
    """The reviewer's case: 2 W on U7, whose nets the project does not solve. The limit is one on the solved
    copper, which is within it; the board under U7 is far over it: not judged, naming the peak and U7."""
    path = off_the_rails(tmp_path, iterations=4, load_heat=True, max_temp_c=120.0, dissipation_w={"U7": 2.0})
    tree = steady(path)
    v = thermal_verdict(tree)
    assert tree.thermal.peak_c > 300 and max(r.t_max_c for r in tree.thermal.copper) < 120
    assert v.verdict == "not_judged" and [r.passed for r in tree.thermal.copper] == [None, None]
    [item] = v.not_judged
    assert item["limit"] == "max_temp_c" and f"reaches {tree.thermal.peak_c:.2f} °C" in item["reason"]
    assert "nearest pad U7." in item["reason"] and "dissipation_w" in item["reason"]
    assert item["reason"] in v.note
    # Only the limit the board exceeds; over both, both. One the whole board is within: a pass.
    both = judge(tree.thermal, {"max_temp_c": 1000.0, "max_rise_c": 95.0}, tree.groups)
    assert both.verdict == "not_judged" and [n["limit"] for n in both.not_judged] == ["max_rise_c"]
    assert judge(tree.thermal, {"max_temp_c": 1000.0}, tree.groups).verdict == "pass"
    # Solved copper over the limit still fails, whatever the peak.
    assert judge(tree.thermal, {"max_temp_c": 60.0}, tree.groups).verdict == "fail"
    # The same temperatures without entered watts: as before, a pass that names the peak.
    temp = dataclasses.replace(tree.thermal, dissipation_w={})
    old = judge(temp, {"max_temp_c": 120.0}, tree.groups)
    assert old.verdict == "pass" and "exceeds it but is not judged" in old.note


def test_every_output_says_not_judged(tmp_path, capsys):
    path = off_the_rails(tmp_path, iterations=4, load_heat=True, max_temp_c=120.0, dissipation_w={"U7": 2.0})
    code = main(["solve", str(path), "--thermal", "--json", "--html", "--out", str(tmp_path / "o")])
    assert code == EXIT_NOT_JUDGED
    doc = json.loads(capsys.readouterr().out)
    th = doc["thermal"]
    assert doc["verdict"] == th["verdict"] == "not_judged" and "U7." in doc["not_judged"][0]["reason"]
    assert [r["exceeds_limit"] for r in th["layers"]] == [None, None]
    page = next((tmp_path / "o").glob("*.html")).read_text(encoding="utf-8")
    assert "Board temperature not judged against max_temp_c = 120" in page
    text = "\n".join(temperature_text(th))
    assert "over a limit it stops a pass" in text and "shown, not judged" not in text
    assert "board temperature: not_judged" in text and text.count("  not judged") == 2
    mcp = Session(out_dir=tmp_path / "s").solve_tree(path)
    assert mcp["verdict"] == mcp["thermal"]["verdict"] == "not_judged"
    # The rail by rail part of the CI helper never judges a temperature: the tree's own result.
    index = ci.solve_all([str(path)], tmp_path / "ci", html=False, tree=True)
    said = ci.summary_markdown(index)
    assert index["exit_code"] == EXIT_NOT_JUDGED and "Verdict: **not_judged**. Board temperature not" in said
    assert "over a limit it stops a pass" in said and "within |" not in said.split("Board temperature")[-1]
    pytest.importorskip("PySide6")
    from coppernicus.app.thermal_panel import layer_rows, peak_text
    assert {r[-1] for r in layer_rows(th)} == {"not judged"} and "it stops a pass" in peak_text(th)


@pytest.mark.parametrize("iterations, settled, verdict", [(3, False, "not_judged"), (12, True, "fail")])
def test_a_parts_heat_does_not_hide_copper_that_still_moves(tmp_path, iterations, settled, verdict):
    """The reviewer's second case: 12 A in a narrow rail, still 3.7 °C under its final temperature after 3
    iterations. A hot part elsewhere raises the peak, not what the copper's own movement is compared with."""
    path = off_the_rails(tmp_path, amps=12.0, long=True, iterations=iterations)
    for watts in ({}, {"U7": 0.5}):
        tree = steady(path, max_temp_c=151.0, dissipation_w=watts)
        assert tree.thermal.settled is settled, watts
        assert thermal_verdict(tree).verdict == verdict, watts
    rise = tree.thermal.settle_rise_c
    assert rise < 140 < tree.thermal.peak_rise_c and thermal_summary(tree)["settle_rise_c"] == rise
    [line] = [a for a in tree.thermal.assumptions if a.startswith("Electro-thermal")]
    assert "without the parts' own dissipation" in line


def test_a_rail_without_heat_of_its_own_settles(tmp_path):
    """Nothing but the entered watts: the rail's own rise is round-off, and so is its change."""
    path = off_the_rails(tmp_path, amps=0.0, iterations=2, max_temp_c=500.0)
    for watts in ({"U7": 2.0}, {"U7": 1e-3}):
        tree = steady(path, dissipation_w=watts)
        assert tree.thermal.settled is True and thermal_verdict(tree).verdict == "pass"


def test_without_watts_the_settling_and_the_verdict_are_as_before(chain):
    for iterations in (1, 2, 3):
        t = solve_project_tree(chain, chain_project(iterations=iterations, max_temp_c=60.0)).thermal
        last, rise = t.history[-1], t.peak_c - t.ambient_c
        assert t.settled is (None if iterations == 1 else last["dt_max_c"] <= 0.05 * rise)
        assert t.settle_rise_c is None
        assert "settle_rise_c" not in thermal_summary(solve_project_tree(chain, chain_project()))
