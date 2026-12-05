"""Board formats new with KiPI 1.0.2: EasyEDA Pro projects (.epro2, experimental in Coppernicus)
and ODB++ copper weights written in micrometres.

Provenance: tests/boards/kipi_features.epro2 is KiPI's own EasyEDA Pro sample, the file
tests/data/easyeda/features.epro2 of KiPI's repository at tag v1.0.2 (commit a8591905), built by
its make_fixtures.py, copied unchanged (sha256 8a3376ce...f609) and renamed; KiPI is
GPL-3.0-or-later, as this project is. A small four-layer project made for its reader's tests. Its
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
                "new reader and tried only on KiPI's own small sample, which is not a routed board, so "
                "no solve on a routed EasyEDA Pro board has been tried; check the stackup, nets and "
                "parts. Such a project has no KiCad fields: the rails, sources and loads come from the "
                "project file.")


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


# ---------------------------------------------------------------------- every result says them
# The board's warnings (an experimental format, a thin ODB++ layer, joined fills, KiPI's reading
# notes) reach every result that uses the board: first, and once in each warnings list, text and
# page, never a second time with an aggressor's or an AC rail's prefix.

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
NOTE = "a board warning of this test"


def _count(lines):
    return sum(NOTE in w for w in lines)


@pytest.fixture()
def noted(monkeypatch):
    """Every board opened from a file carries NOTE first, as an experimental format's note."""
    real = board_module.format_notes
    monkeypatch.setattr(board_module, "format_notes", lambda snap: [NOTE, *real(snap)])


def _copy(tmp_path, name):
    import shutil
    shutil.copytree(EXAMPLES / name, tmp_path / name)
    return tmp_path / name


def test_the_power_tree_says_them_in_its_document_text_and_page(tmp_path, capsys, noted):
    path = _copy(tmp_path, "power_chain") / "power_chain.coppernicus.yml"
    out, page = tmp_path / "out", tmp_path / "tree.html"
    assert main(["solve", str(path), "--tree", "--out", str(out), "--html", str(page)]) == EXIT_OK
    text = capsys.readouterr().out
    assert text.count(NOTE) == 1 and f"warning: {NOTE}" in text
    doc = json.loads((out / "power_chain.coppernicus_tree_summary.json").read_text(encoding="utf-8"))
    assert doc["warnings"][0] == NOTE and _count(doc["warnings"]) == 1
    assert all(NOTE not in w for g in doc["groups"] for w in g.get("warnings", []))
    assert page.read_text(encoding="utf-8").count(NOTE) == 1   # the tree's warnings, once a page


def test_a_rail_solve_says_them_once_in_its_document_and_in_its_page(tmp_path, capsys, noted):
    path = _copy(tmp_path, "demo") / "demo-relaxed.coppernicus.yml"
    out, page = tmp_path / "out", tmp_path / "rails.html"
    assert main(["solve", str(path), "--json", "--out", str(out), "--html", str(page)]) == EXIT_OK
    doc = json.loads(capsys.readouterr().out)
    assert doc["warnings"][0] == NOTE and _count(doc["warnings"]) == 1
    assert doc["rails"] and all(r["warnings"][0] == NOTE and _count(r["warnings"]) == 1
                                for r in doc["rails"])
    assert page.read_text(encoding="utf-8").count(NOTE) == len(doc["rails"])   # each rail's own


def _noted_board(snap):
    return Board(snap, None, [NOTE])


def test_the_impedance_says_them_in_its_result_text_and_page(tmp_path):
    import dataclasses

    from coppernicus.engine.ac import solve_ac_rail
    from coppernicus.engine.synthetic import ac_plane_board, ac_plane_project
    from coppernicus.impedance import ac_summary, ac_text
    from coppernicus.report import write_ac_report
    project = ac_plane_project()                      # coarse and short: a light solve
    project.ac = dataclasses.replace(project.ac, max_edge_mm=4.0, f_start_hz=1e5, f_stop_hz=1e7,
                                     points_per_decade=5, field_points_per_decade=1)
    r = solve_ac_rail(_noted_board(ac_plane_board()), project, "+3V3")
    assert r.warnings[0] == NOTE and _count(r.warnings) == 1
    doc = ac_summary([r])
    assert "".join(ac_text(doc)).count(NOTE) == 1
    assert write_ac_report(doc, tmp_path / "ac.html").read_text(encoding="utf-8").count(NOTE) == 1


def test_the_noise_says_them_in_its_result_text_and_page_and_not_in_each_victim(tmp_path):
    from coppernicus.coupled_noise import noise_summary, noise_text
    from coppernicus.engine.noise import solve_aggressor
    from coppernicus.engine.synthetic import coupled_noise_board, coupled_noise_project
    from coppernicus.project import NoiseOptions
    from coppernicus.report import write_noise_report
    project = coupled_noise_project(logic_v=3.3)
    project.noise = NoiseOptions(board_model=False)   # a light solve
    r = solve_aggressor(_noted_board(coupled_noise_board()), project, "U1")
    assert r.warnings[0] == NOTE and _count(r.warnings) == 1
    assert r.victims and all(_count(v.warnings) == 0 for v in r.victims)
    doc = noise_summary([r])
    assert "".join(noise_text(doc)).count(NOTE) == 1
    assert write_noise_report(doc, tmp_path / "noise.html").read_text(encoding="utf-8").count(NOTE) == 1


def _tolerance_project():
    import dataclasses

    from coppernicus.engine.synthetic import coupled_noise_project
    p = coupled_noise_project(qrr_nc=5.0, ripple_probe=True)
    p.victims = []
    rail = p.rails[1]
    rail.loads[0] = dataclasses.replace(rail.loads[0], tol_pct=6.0, transient_mv=30.0)
    rail.sources[0] = dataclasses.replace(rail.sources[0], accuracy_pct=1.0)
    p.ac = dataclasses.replace(p.ac, max_edge_mm=2.0)   # a coarse board model: a light noise solve
    return p


def test_the_tolerance_says_them_once_with_a_power_tree(tmp_path, capsys, noted):
    from coppernicus.cli import EXIT_NOT_JUDGED
    from coppernicus.engine.synthetic import coupled_noise_board, save_snapshot
    save_snapshot(coupled_noise_board(), tmp_path / "coupled_noise.kipi.json.gz")
    path = _tolerance_project().save(tmp_path / "t.coppernicus.yml")
    out, page = tmp_path / "out", tmp_path / "t.html"
    code = main(["tolerance", str(path), "--skip-ac", "--skip-noise", "--out", str(out), "--html", str(page)])
    assert code == EXIT_NOT_JUDGED
    text = capsys.readouterr().out
    assert text.count(NOTE) == 1
    doc = json.loads((out / "t.coppernicus_tolerance_summary.json").read_text(encoding="utf-8"))
    assert doc["warnings"][0] == NOTE and _count(doc["warnings"]) == 1
    assert page.read_text(encoding="utf-8").count(NOTE) == 1


def test_the_tolerance_says_them_once_without_a_power_tree_and_not_again_after_an_aggressor():
    """The app's stack-up with no power tree held: the board's warnings still come first, and
    the noise result used (its ripple), which carries them too, does not add "U1: <warning>"."""
    from coppernicus.engine.noise import solve_aggressor
    from coppernicus.engine.synthetic import coupled_noise_board
    from coppernicus.engine.tolerance import load_probes
    from coppernicus.tolerance import compose
    p = _tolerance_project()
    board = _noted_board(coupled_noise_board())
    r = solve_aggressor(board, p, "U1")
    assert r.warnings[0] == NOTE
    result = compose(p, None, [], [r], load_probes(board, p), board_warnings=board.warnings)
    assert [row.ripple_from for row in result.rows] == [["U1"]]      # the noise result is used
    assert result.warnings[0] == NOTE and _count(result.warnings) == 1
