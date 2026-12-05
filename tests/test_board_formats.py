"""Board formats new with KiPI 1.0.2: EasyEDA Pro projects (.epro2, experimental in Coppernicus)
and ODB++ copper weights written in micrometres.

tests/boards/kipi_features.epro2 is KiPI's own EasyEDA Pro sample (GPL-3.0 like this project),
copied unchanged from KiPI 1.0.2's tests/data/easyeda/features.epro2 (built by its
make_fixtures.py) and renamed: a small four-layer project made for its reader's tests. Its
copper is not wired as a working board (VOUT's two pads on F.Cu and B.Cu with no VOUT via, each
GND pad on an island of its own), so a solve on it stops at KiPI's "no copper path" check."""

import json
from pathlib import Path

import pytest

from coppernicus.cli import EXIT_OK, main
from coppernicus.engine import Board
from coppernicus.engine import board as board_module
from coppernicus.engine.board import ODB_THIN_COPPER_MM, board_file_filter
from coppernicus.engine.kicad_fields import read_board_fields
from coppernicus.engine.synthetic import strip_board

EPRO2 = Path(__file__).parent / "boards" / "kipi_features.epro2"
EXPERIMENTAL = ("EasyEDA Pro (.epro2) projects are experimental in Coppernicus: read through KiPI's "
                "new reader and tried only on KiPI's own small sample; check the stackup, nets and "
                "parts. Such a project has no KiCad fields: the rails, sources and loads come from "
                "the project file.")


def test_an_easyeda_pro_project_is_read_through_kipis_reader_and_said_to_be_experimental():
    board = Board.open(EPRO2)
    assert board.snapshot.source_format == "easyeda-epro2"
    assert [lay.name for lay in board.layers()] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert sorted(board.nets()) == ["GND", "VIN", "VOUT"] and board.power_nets() == ["GND", "VIN", "VOUT"]
    assert {p.ref: p.pins for p in board.parts_on_net("VOUT")} == {"C1": ["1"], "U1": ["3"]}
    assert board.warnings[0] == EXPERIMENTAL                 # first, before KiPI's own notes
    assert any(w.startswith("Units: EasyEDA Pro coordinates") for w in board.warnings)
    assert read_board_fields(EPRO2).fields == {}             # no KiCad fields: the project file


def test_the_file_dialogs_offer_it_marked_experimental():
    text = board_file_filter()
    assert "EasyEDA Pro (epro2, experimental) (*.epro2)" in text
    everything = text.split(";;")[0]
    assert everything.startswith("Boards (") and "*.epro2" in everything


def test_nets_and_open_board_carry_the_note(tmp_path, capsys):
    assert main(["nets", str(EPRO2), "--json"]) == EXIT_OK
    doc = json.loads(capsys.readouterr().out)
    assert doc["board"]["warnings"][0] == EXPERIMENTAL
    assert sorted(n["name"] for n in doc["nets"]) == ["GND", "VIN", "VOUT"]
    from coppernicus.service import Session
    opened = Session(out_dir=tmp_path).open_board(str(EPRO2))
    assert opened["warnings"][0] == EXPERIMENTAL


class _Source:
    def __init__(self, snap):
        self.snap = snap

    def load(self):
        return self.snap


def _opened(tmp_path, monkeypatch, source_format, thickness_mm):
    snap = strip_board()
    snap.source_format = source_format
    snap.stackup.copper[1].thickness_mm = thickness_mm
    path = tmp_path / "job.zip"
    path.write_bytes(b"")
    monkeypatch.setattr(board_module.registry, "open_board", lambda p: _Source(snap))
    return Board.open(path)


@pytest.mark.parametrize("source_format", ["odbpp", "easyeda-odb"])
def test_an_odb_copper_layer_under_about_9_um_comes_with_a_warning(tmp_path, monkeypatch, source_format):
    """KiPI 1.0.2 reads an ODB++ .copper_weight above 5 as micrometres (as EasyEDA Pro writes
    it): a heavy layer written in ounces, 6 oz, comes in 6 µm thick. Such a thin layer gets a
    warning; the copper is left as read."""
    board = _opened(tmp_path, monkeypatch, source_format, 0.006)
    [note] = [w for w in board.warnings if w.startswith("ODB++ copper layer")]
    assert note.startswith("ODB++ copper layer B.Cu comes in 6 µm thick, thinner than about 9 µm: ")
    assert "copper_thickness_mm" in note
    assert dict((lay.name, lay.thickness_mm) for lay in board.layers())["B.Cu"] == 0.006
    assert not [w for w in _opened(tmp_path, monkeypatch, source_format, 0.0175).warnings
                if w.startswith("ODB++")]                     # half an ounce: no warning
    assert ODB_THIN_COPPER_MM == 0.009


def test_a_thin_copper_layer_of_another_format_has_no_odb_warning(tmp_path, monkeypatch):
    for fmt in ("kicad-pcb", "kicad-ipc", "hyp", "easyeda-epro2", ""):
        assert not [w for w in _opened(tmp_path, monkeypatch, fmt, 0.006).warnings if w.startswith("ODB++")]


def test_a_project_file_gives_the_rails_sources_and_loads_of_an_easyeda_pro_project(tmp_path, capsys):
    """The project file names the board, the rail, its source and its load (no KiCad fields).
    KiPI's sample is not wired as a working board: VOUT's two pads sit on F.Cu and B.Cu with no
    VOUT via between them, so the solve reaches KiPI's own "no copper path" check and stops
    there, as a solve error (exit 2), not an internal one."""
    import shutil

    from coppernicus.cli import EXIT_ERROR
    from coppernicus.project import Load, Project, Rail, Source
    shutil.copy(EPRO2, tmp_path / EPRO2.name)
    path = Project(board=EPRO2.name, rails=[Rail("VOUT", sources=[Source("U1", 3.3, ["3"])],
                                                loads=[Load("C1", 0.5, ["1"])])]).save(
        tmp_path / "e.coppernicus.yml")
    assert Project.load(path).rails[0].sources[0].ref == "U1"
    assert main(["solve", str(path), "--json", "--out", str(tmp_path / "out")]) == EXIT_ERROR
    err = json.loads(capsys.readouterr().out)["error"]
    assert err["code"] == "solve_failed"
    assert err["message"].startswith("VOUT: Load C1 has no copper path to the source (U1) on VOUT")
