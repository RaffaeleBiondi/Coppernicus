"""The project file's ``thermal: transient:`` block: what it reads, writes back and refuses, and that the
KiCad footprint fields and the board-temperature options leave it alone."""

import copy
import dataclasses
import re
from pathlib import Path

import pytest
import yaml

from coppernicus.board_fields import merge
from coppernicus.project import Load, Project, ProjectError, ThermalOptions
from coppernicus.thermal_transient import HeatProbe, PartHeatOverride, TimelineStep

BLOCK = {
    "states": {"boot": {"loads": {"+3V3": [{"ref": "U2", "pins": ["1"], "current": 1.0}]}}, "idle": {}},
    "timelines": {"cold": [[0, 10, "boot"], [10, 60.5, "idle"], [60.5, 90, None]], "hot": [[0, 5, "idle"]]},
    "dt_s": 0.5, "start_c": 40, "save_at_s": [0, 10], "all_layers": True, "check_until_s": 20,
    "probes": [{"name": "edge", "x_mm": 1, "y_mm": 2},
               {"name": "in", "x_mm": 3, "y_mm": 4, "layer": "In1.Cu"}],
    "parts": {"U1": {"heat_capacity_j_per_k": 12}, "U2": {"heat_capacity_j_per_mm3_k": 2.5e-3}},
    "limits": {"max_board_c": 105, "max_part_c": {"U1": 90}}}


def load(change=None, drop=(), **thermal):
    block = {**copy.deepcopy(BLOCK), **(change or {})}
    return Project.from_dict({"board": "b.kicad_pcb",
                              "thermal": {**thermal, "transient": {k: v for k, v in block.items()
                                                                  if k not in drop}}})


def test_the_block_is_read():
    t = load().thermal_transient
    assert t.states["boot"].loads == {"+3V3": [Load("U2", 1.0, ["1"])]} and t.states["idle"].loads == {}
    assert t.timelines["cold"][1:] == [TimelineStep(10.0, 60.5, "idle"), TimelineStep(60.5, 90.0, None)]
    assert (t.dt_s, t.start_c, t.save_at_s) == (0.5, 40.0, [0.0, 10.0])
    assert (t.all_layers, t.check_until_s) == (True, 20.0)
    assert t.probes == [HeatProbe("edge", 1.0, 2.0), HeatProbe("in", 3.0, 4.0, "In1.Cu")]
    assert t.part_heat == {"U1": PartHeatOverride(j_per_k=12.0), "U2": PartHeatOverride(j_mm3_k=2.5e-3)}
    assert (t.max_board_c, t.max_part_c) == (105.0, {"U1": 90.0})


@pytest.mark.parametrize("drop", [(), (
    "start_c", "save_at_s", "all_layers", "check_until_s", "probes", "parts", "limits")])
def test_it_is_written_back_as_it_was_read(tmp_path, drop):
    project = load(drop=drop, ambient_c=40.0)
    path = project.save(tmp_path / "p.coppernicus.yml")
    again = Project.load(path)
    assert again.thermal_transient == project.thermal_transient
    assert again.thermal == ThermalOptions(ambient_c=40.0)
    block = yaml.safe_load(path.read_text(encoding="utf-8"))["thermal"]["transient"]
    assert set(block) == set(BLOCK) - set(drop)              # nothing at its default is written
    assert again.to_dict() == project.to_dict()


def test_a_project_without_it_is_saved_as_before():
    assert Project().thermal_transient is None and "thermal" not in Project().to_dict()
    assert Project.from_dict({"thermal": {"ambient_c": 40}}).to_dict()["thermal"] == {"ambient_c": 40.0}


def test_changing_the_board_temperature_options_keeps_it():
    """The app and the tools replace ``project.thermal`` as a whole."""
    project = load()
    project.thermal = ThermalOptions(enabled=True)
    assert Project.from_dict(project.to_dict()).thermal_transient == load().thermal_transient
    assert "transient" not in {f.name for f in dataclasses.fields(ThermalOptions)}


def test_the_kicad_fields_leave_it_alone():
    project = load()
    merged = merge(project, {"J1": {"PI_RAIL": "+3V3", "PI_SOURCE": "3.3V"},
                             "U2": {"PI_RAIL": "+3V3", "PI_LOAD": "1A"}},
                   {"J1": {"1": "+3V3"}, "U2": {"1": "+3V3"}}).project
    assert [r.net for r in merged.rails] == ["+3V3"] and merged.thermal_transient == project.thermal_transient


@pytest.mark.parametrize("change, words", [
    ({"foo": 1}, "unknown option"), ({"dt_s": None}, "needs its time step"), ({"dt_s": 0}, "above 0"),
    ({"dt_s": "fast"}, "dt_s"), ({"dt_s": True}, "dt_s"),
    ({"timelines": {}}, "no timeline"), ({"timelines": {"a": []}}, "no steps"),
    ({"timelines": {"a": [[1, 2, "idle"]]}}, "0 s is expected"),
    ({"timelines": {"a": [[0, 2, "idle"], [3, 4, "idle"]]}}, "without gaps"),
    ({"timelines": {"a": [[0, 2, "idle"], [1, 4, "idle"]]}}, "overlaps"),
    ({"timelines": {"a": [[0, 2, "nap"]]}}, "'nap', which is not defined"),
    ({"timelines": {"a": [[0, 2, ""]]}}, "'', which is not defined"),
    ({"timelines": {"a": [[0, 2, False]]}}, "timeline a: state"),
    ({"timelines": {"a": [[0, 2]]}}, "a step is"), ({"timelines": {"a": "idle"}}, "timeline a"),
    ({"timelines": {"a": [[0, "x", "idle"]]}}, "a step's time"),
    ({"timelines": [[0, 2, "idle"]]}, "timelines must be a mapping"),
    ({"states": {True: {}}}, "states"), ({"states": {"boot": {"load": {}}}}, "unknown state"),
    ({"states": {"boot": {"loads": {"+3V3": [{"ref": "U2"}]}}}}, "its current"),
    ({"states": {"boot": {"loads": {"+3V3": {"ref": "U2", "current": 1}}}}}, "loads of"),
    ({"save_at_s": [91]}, "after every timeline's end"), ({"save_at_s": 5}, "save_at_s"),
    ({"probes": [{"name": "a", "x_mm": 1}]}, "needs y_mm"),
    ({"probes": [{"name": "a", "x_mm": 1, "y_mm": 1}] * 2}, "two probes are named a"),
    ({"parts": {"U1": {}}}, "give one of"),
    ({"parts": {"U1": {"heat_capacity_j_per_k": 1, "heat_capacity_j_per_mm3_k": 1}}}, "give one of"),
    ({"parts": {"U1": {"heat_capacity_j_per_k": -1}}}, "heat_capacity_j_per_k"),
    ({"parts": {"U1": 3}}, "part U1"), ({"limits": {"max_c": 90}}, "unknown limit"),
    ({"limits": {"max_part_c": {"U1": "hot"}}}, "max_part_c U1"), ({"all_layers": "yes"}, "all_layers"),
])
def test_what_it_refuses(change, words):
    with pytest.raises(ProjectError) as e:
        load(change)
    assert words in str(e.value) and "thermal: transient" in str(e.value)


def test_the_unknown_options_of_the_thermal_block_name_it():
    with pytest.raises(ProjectError, match="unknown option transiet .*transient"):
        Project.from_dict({"thermal": {"transiet": {}}})


def test_the_docs_block_loads():
    text = (Path(__file__).resolve().parents[1] / "docs" / "thermal.md").read_text(encoding="utf-8")
    [block] = [b for b in re.findall(r"```yaml\n(.*?)```", text, re.S) if "transient:" in b]
    data = yaml.safe_load(block)
    t = Project.from_dict(data).thermal_transient
    assert t.states["boot"].loads["+3V3"][0].ground_net == "GND" and t.max_part_c == {"U1": 85.0}
    assert set(data["thermal"]["transient"]) == set(BLOCK)            # every key is shown


def test_write_project_keeps_it(tmp_path):
    from coppernicus.service import Session
    example = Path(__file__).resolve().parents[1] / "examples" / "transient" / "transient.coppernicus.yml"
    project = Project.load(example)
    project.board = project.board_path().as_posix()
    path = project.save(tmp_path / "p.coppernicus.yml")
    Session(out_dir=tmp_path / "o").write_project(path, settings={"copper_temp_c": 50.0}, overwrite=True)
    again = Project.load(path)
    assert again.settings.copper_temp_c == 50.0 and again.thermal_transient == project.thermal_transient
