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
    it): a heavy layer written in ounces, 6 or 8 oz, comes in 6 or 8 µm thick. Such a thin layer
    gets a warning; the copper is left as read. 9 oz or more written in ounces comes in at 9 µm
    or more and is not caught (the owner's threshold; a limit the CHANGELOG and docs state)."""
    board = _opened(tmp_path, monkeypatch, source_format, 0.006)
    [note] = [w for w in board.warnings if w.startswith("ODB++ copper layer")]
    assert note.startswith("ODB++ copper layer B.Cu comes in 6 µm thick, thinner than about 9 µm: ")
    assert "so a layer of 6 or 8 oz written in ounces comes in 6 or 8 µm thick" in note
    assert "copper_thickness_mm" in note
    assert dict((lay.name, lay.thickness_mm) for lay in board.layers())["B.Cu"] == 0.006

    from kipi.sources.odbpp.reader import _copper_thickness
    read = {oz: _copper_thickness({".copper_weight": str(oz)}, 1.0) for oz in (6, 8, 9, 10)}
    assert read == pytest.approx({6: 0.006, 8: 0.008, 9: 0.009, 10: 0.010})   # KiPI 1.0.2: as µm

    def odb_notes(mm):
        board = _opened(tmp_path, monkeypatch, source_format, mm)
        return [w for w in board.warnings if w.startswith("ODB++")]
    assert odb_notes(read[8])[0].startswith("ODB++ copper layer B.Cu comes in 8 µm thick")   # 8 oz
    assert not odb_notes(read[9]) and not odb_notes(read[10])   # 9 and 10 oz: not caught (the limit)
    assert not odb_notes(0.0175)                              # half an ounce: no warning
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


def test_a_rail_solve_prints_each_board_warning_once_in_its_text(tmp_path, capsys):
    """The text of ``coppernicus solve``: each of the board's warnings once, at the top
    ("board warning:"), never again under a rail; the rail's own warning stays under it. On the
    fields example (three board warnings of its own, one rail)."""
    path = _copy(tmp_path, "fields") / "fields.coppernicus.yml"
    assert main(["solve", str(path), "--no-maps", "--out", str(tmp_path / "out")]) == EXIT_OK
    text = capsys.readouterr().out
    head, rail = text.split("\nRail VCC", 1)
    warnings = Board.open(path.parent / "fields.kicad_pcb").warnings
    assert len(warnings) == 3
    for w in warnings:
        assert text.count(w) == 1 and f"  board warning: {w}" in head, w
    assert "  warning: project file rail VCC ignored: KiCad fields define it" in rail   # its own


def test_a_rail_solve_prints_them_once_over_several_rails(tmp_path, capsys, noted):
    path = _copy(tmp_path, "power_chain") / "power_chain.coppernicus.yml"
    main(["solve", str(path), "--no-maps", "--out", str(tmp_path / "out")])
    text = capsys.readouterr().out
    assert text.count("\nRail ") >= 2                   # several rails solved
    assert text.count(NOTE) == 1 and f"  board warning: {NOTE}" in text


def test_a_thermal_power_tree_says_them_once_in_its_text(tmp_path, capsys, noted):
    path = _copy(tmp_path, "demo") / "demo-thermal.coppernicus.yml"
    main(["solve", str(path), "--tree", "--no-maps", "--out", str(tmp_path / "out")])
    text = capsys.readouterr().out
    assert "Board temperature" in text and text.count(NOTE) == 1


def _noted_board(snap):
    return Board(snap, None, [NOTE])


def _quick_ac_project():
    import dataclasses

    from coppernicus.engine.synthetic import ac_plane_project
    project = ac_plane_project()                      # coarse and short: a light solve
    project.ac = dataclasses.replace(project.ac, max_edge_mm=4.0, f_start_hz=1e5, f_stop_hz=1e7,
                                     points_per_decade=5, field_points_per_decade=1)
    return project


def test_the_impedance_text_says_them_once_over_several_rails_and_the_cli_at_the_top(
        tmp_path, capsys, noted):
    """``coppernicus ac``: the board's warnings once, after the board's name, not again under
    a rail; with several rails too (each rail's warnings start with them), while a rail's own
    warning stays under each rail it belongs to."""
    import dataclasses

    from coppernicus.engine.ac import solve_ac_rail
    from coppernicus.engine.synthetic import ac_plane_board, save_snapshot
    from coppernicus.impedance import ac_summary, ac_text
    save_snapshot(ac_plane_board(), tmp_path / "ac_plane.kipi.json.gz")
    path = _quick_ac_project().save(tmp_path / "a.coppernicus.yml")
    main(["ac", str(path), "--out", str(tmp_path / "out")])
    text = capsys.readouterr().out
    head, rail = text.split("\nRail +3V3", 1)
    assert text.count(NOTE) == 1 and f"  board warning: {NOTE}" in head
    r = solve_ac_rail(_noted_board(ac_plane_board()), _quick_ac_project(), "+3V3")
    r.warnings.append("a warning of this rail")
    doc = ac_summary([r, dataclasses.replace(r, rail="+3V3B")])
    lines = ac_text(doc, board_warnings=[NOTE])
    assert "".join(lines).count(NOTE) == 1 and lines[0] == f"  board warning: {NOTE}"
    assert lines.count("  warning: a warning of this rail") == 2
    assert "".join(ac_text(ac_summary([r]))).count(NOTE) == 1       # the app's one rail: as before


def test_the_noise_text_says_them_once_over_several_aggressors_and_the_cli_at_the_top(
        tmp_path, capsys, noted):
    import dataclasses

    from coppernicus.coupled_noise import noise_summary, noise_text
    from coppernicus.engine.noise import solve_aggressor
    from coppernicus.engine.synthetic import coupled_noise_board, coupled_noise_project, save_snapshot
    from coppernicus.project import NoiseOptions
    project = coupled_noise_project(logic_v=3.3)
    project.noise = NoiseOptions(board_model=False)   # a light solve
    save_snapshot(coupled_noise_board(), tmp_path / "coupled_noise.kipi.json.gz")
    path = project.save(tmp_path / "n.coppernicus.yml")
    main(["noise", str(path), "--out", str(tmp_path / "out")])
    text = capsys.readouterr().out
    head, aggressor = text.split("\nAggressor U1", 1)
    assert text.count(NOTE) == 1 and f"  board warning: {NOTE}" in head
    r = solve_aggressor(_noted_board(coupled_noise_board()), project, "U1")
    r.warnings.append("a warning of this aggressor")
    doc = noise_summary([r, dataclasses.replace(r, aggressor="U1B")])
    lines = noise_text(doc, board_warnings=[NOTE])
    assert "".join(lines).count(NOTE) == 1 and lines[0] == f"  board warning: {NOTE}"
    assert lines.count("  warning: a warning of this aggressor") == 2
    assert "".join(noise_text(noise_summary([r]))).count(NOTE) == 1   # the app's one result: as before


def test_the_impedance_says_them_in_its_result_text_and_page(tmp_path):
    from coppernicus.engine.ac import solve_ac_rail
    from coppernicus.engine.synthetic import ac_plane_board
    from coppernicus.impedance import ac_summary, ac_text
    from coppernicus.report import write_ac_report
    r = solve_ac_rail(_noted_board(ac_plane_board()), _quick_ac_project(), "+3V3")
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


def test_the_tolerance_text_says_them_once_with_the_noise_solved(tmp_path, capsys, noted):
    """With an aggressor's noise solved too (its warnings start with the board's): still once."""
    from coppernicus.engine.synthetic import coupled_noise_board, save_snapshot
    save_snapshot(coupled_noise_board(), tmp_path / "coupled_noise.kipi.json.gz")
    path = _tolerance_project().save(tmp_path / "t.coppernicus.yml")
    main(["tolerance", str(path), "--skip-ac", "--out", str(tmp_path / "out")])
    text = capsys.readouterr().out
    assert "Noise of U1" in text and text.count(NOTE) == 1


# ---------------------------------------------------------------------- a thin ODB++ layer set
# The copper_thickness_mm setting on a thin ODB++ layer: the board's warning stays as the file
# reads it, and one more line says the setting is in effect and the thickness used; each once.

READ = "ODB++ copper layer B.Cu comes in 6 µm thick"
SET = ("ODB++ copper layer B.Cu: the copper_thickness_mm setting is in effect, so it is solved 35 µm "
       "thick, not the 6 µm the file gives.")


@pytest.fixture()
def thin_odb(monkeypatch):
    """Every board opened from a file reads as an ODB++ job whose B.Cu comes in 6 µm thick (a
    6 oz layer written in ounces, as KiPI 1.0.2 reads it)."""
    real = board_module.registry.open_board

    def opened(path):
        snap = real(path).load()
        snap.source_format = "odbpp"
        next(c for c in snap.stackup.copper if c.name == "B.Cu").thickness_mm = 0.006
        return _Source(snap)
    monkeypatch.setattr(board_module.registry, "open_board", opened)


def _read_and_set(lines):
    return sum(READ in w for w in lines), sum(SET in w for w in lines)


def test_the_warnings_at_a_thickness_are_those_its_what_if_copy_says(tmp_path, monkeypatch):
    """Board.warnings_at(t) is the what-if copy's warnings, line for line (the dedupe is by
    string): none set gives the board's own; a copy's copy says only what its thickness does."""
    board = _opened(tmp_path, monkeypatch, "odbpp", 0.006)
    assert board.warnings_at({}) == board.warnings_at(None) == board.warnings
    for t in ({"B.Cu": 0.035}, {"F.Cu": 0.07}, {"B.Cu": 0.035, "F.Cu": 0.07}, {"B.Cu": 0.006}):
        copy = board.with_copper_thickness(t)
        assert copy.warnings == board.warnings_at(t) and copy.warnings_at({}) == copy.warnings, t
    set_b = board.with_copper_thickness({"B.Cu": 0.035})
    assert sum("setting is in effect" in w for w in set_b.warnings) == 1
    assert set_b.with_copper_thickness({"B.Cu": 0.006}).warnings == board.warnings    # back: none


def test_a_thin_odb_layer_the_setting_changes_says_the_thickness_used_once(tmp_path, capsys, thin_odb):
    from coppernicus.project import Project
    folder = _copy(tmp_path, "power_chain")
    plain = folder / "power_chain.coppernicus.yml"
    project = Project.load(plain)
    project.settings.copper_thickness_mm = {"B.Cu": 0.035}
    path = project.save(folder / "set.coppernicus.yml")
    out = tmp_path / "out"
    main(["solve", str(path), "--no-maps", "--out", str(out)])
    text = capsys.readouterr().out
    assert text.count(READ) == 1 and text.count(SET) == 1    # at the top, as every rail is solved
    main(["solve", str(path), "--json", "--no-maps", "--out", str(out)])
    doc = json.loads(capsys.readouterr().out)
    assert _read_and_set(doc["warnings"]) == (1, 1)
    solved = [r for r in doc["rails"] if "warnings" in r]
    assert len(solved) >= 2 and all(_read_and_set(r["warnings"]) == (1, 1) for r in solved)
    main(["solve", str(path), "--tree", "--no-maps", "--out", str(out)])
    text = capsys.readouterr().out
    assert text.count(READ) == 1 and text.count(SET) == 1
    main(["solve", str(plain), "--json", "--no-maps", "--out", str(out)])   # no setting: the file's
    assert _read_and_set(json.loads(capsys.readouterr().out)["warnings"]) == (1, 0)


def test_a_thin_odb_layer_the_setting_changes_is_said_once_in_the_noise_and_tolerance(
        tmp_path, capsys, thin_odb):
    from coppernicus.engine.synthetic import coupled_noise_board, save_snapshot
    from coppernicus.project import NoiseOptions
    save_snapshot(coupled_noise_board(), tmp_path / "coupled_noise.kipi.json.gz")
    p = _tolerance_project()
    p.settings.copper_thickness_mm = {"B.Cu": 0.035}
    p.noise = NoiseOptions(board_model=False)         # a light noise solve
    path = p.save(tmp_path / "t.coppernicus.yml")
    out = tmp_path / "out"
    main(["noise", str(path), "--out", str(out)])
    text = capsys.readouterr().out
    assert text.count(READ) == 1 and text.count(SET) == 1
    main(["tolerance", str(path), "--skip-ac", "--out", str(out)])      # the noise solved too
    text = capsys.readouterr().out
    assert "Noise of U1" in text and text.count(READ) == 1 and text.count(SET) == 1
    doc = json.loads((out / "t.coppernicus_tolerance_summary.json").read_text(encoding="utf-8"))
    assert _read_and_set(doc["warnings"]) == (1, 1)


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
