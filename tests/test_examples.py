"""The committed examples are complete: each project's board file is in the repository."""

import runpy
import subprocess
from pathlib import Path

import pytest
from kicad_fixture import write_strip_board

from coppernicus.board_fields import merge
from coppernicus.engine.kicad_fields import read_board_fields
from coppernicus.engine.synthetic import write_strip_kicad_pcb
from coppernicus.project import Project

ROOT = Path(__file__).resolve().parents[1]
PROJECTS = sorted((ROOT / "examples").glob("*/*.coppernicus.yml"))
FIELDS_PROJECT = ROOT / "examples" / "fields" / "fields.coppernicus.yml"


def _tracked():
    try:
        out = subprocess.run(["git", "ls-files", "examples"], cwd=ROOT, capture_output=True,
                             text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return set(out.split())


def test_every_example_board_is_committed():
    assert PROJECTS, "no example projects found"
    tracked = _tracked()
    for path in PROJECTS:
        board = Project.load(path).board_path().resolve().relative_to(ROOT).as_posix()
        assert board in tracked, f"{board} (board of {path.name}) is not in git"


def test_the_strip_kicad_pcb_writer_writes_the_test_fixture(tmp_path):
    fields = {"J1": {"PI_RAIL": "VCC", "PI_SOURCE": "1V"}, "U2": {"PI_RAIL": "GND", "PI_LOAD": "1A"}}
    extra = [("U2", 20.0, 3.0, "GND")]
    ours = write_strip_kicad_pcb(tmp_path / "a.kicad_pcb", fields, net="VCC", extra_parts=extra)
    fixture = write_strip_board(tmp_path / "b.kicad_pcb", fields, net="VCC", extra_parts=extra)
    assert ours.read_bytes() == fixture.read_bytes()
    assert write_strip_kicad_pcb(tmp_path / "c.kicad_pcb").read_bytes() == \
        write_strip_board(tmp_path / "d.kicad_pcb").read_bytes()


def test_the_fields_example_has_a_kicad_rail_over_a_different_project_rail():
    project = Project.load(FIELDS_PROJECT)
    found = read_board_fields(project.board_path())
    assert "PI_SOURCE" in found.fields["J1"]
    assert {"PI_LOAD", "PI_LIMIT_DROP"} <= set(found.fields["U1"])
    merged = merge(project, found.fields, found.pad_nets)
    origin = merged.origins["VCC"]
    assert origin.source == "fields"
    assert any(w.startswith("project file rail VCC ignored") for w in origin.warnings)


def test_make_examples_writes_the_committed_fields_example(tmp_path):
    make = runpy.run_path(str(ROOT / "examples" / "make_examples.py"))
    make["write_fields_example"](tmp_path)
    for name in ("fields.kicad_pcb", "fields.coppernicus.yml"):         # as text: any line ending
        assert (tmp_path / name).read_text(encoding="utf-8") == \
            (FIELDS_PROJECT.parent / name).read_text(encoding="utf-8"), name


def test_make_examples_writes_the_committed_transient_example(tmp_path):
    make = runpy.run_path(str(ROOT / "examples" / "make_examples.py"))
    make["write_transient_example"](tmp_path)
    folder = ROOT / "examples" / "transient"
    assert sorted(p.name for p in folder.iterdir()) == sorted(p.name for p in tmp_path.iterdir())
    for path in tmp_path.iterdir():                                     # as text: any line ending
        assert path.read_text(encoding="utf-8") == (folder / path.name).read_text(encoding="utf-8"), path.name


def test_the_si_examples_board_is_a_kicad_file_giving_its_dielectrics_eps_r_and_tan_d():
    """Plan Q8 (a), brief 2.6: the SI example projects name examples/si/si.kicad_pcb, a synthetic KiCad
    board make_examples writes, and the SI stackup reader takes every dielectric's eps_r and tan_d
    from it ("board"), as from a user's file, never a default."""
    from coppernicus.engine.board import Board
    from coppernicus.engine.si.stackup import board_si_stackup
    si = sorted((ROOT / "examples" / "si").glob("*.coppernicus.yml"))
    assert [p.name for p in si] == ["si-ibis.coppernicus.yml", "si-line.coppernicus.yml",
                                    "si-relaxed.coppernicus.yml", "si-tight.coppernicus.yml"]
    assert {Project.load(p).board_path().name for p in si} == {"si.kicad_pcb"}
    stackup = board_si_stackup(Board.open(ROOT / "examples" / "si" / "si.kicad_pcb"))
    assert len(stackup.dielectrics) == 3
    for d in stackup.dielectrics:
        for sub in d.sublayers:
            assert (sub.epsilon_r.value, sub.epsilon_r.source) == (4.5, "board")
            assert (sub.loss_tangent.value, sub.loss_tangent.source) == (0.02, "board")
