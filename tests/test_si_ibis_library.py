"""The user's IBIS library (Task 3.5; spec D15, D17, D12, A7): ``coppernicus.ibis_library`` (the folder,
the setting, the layout, the atomic copy, the resolve) and ``coppernicus.service.ibis`` (import and
list as documents, for the CLI ``si ibis import|list`` and the MCP tools).

Gates: import, list and resolve round trip on the synthetic files in a temporary library; a re-import
is a no-op; the folder is created once, and only on first need (an import or a resolve; a listing
never creates it); the default folder is never used inside a project or the analysed project's
repository, and a configured folder there is refused (an unrelated repository is a warning: Step D
coordinator notes); the Documents folder of macOS, Windows and Linux with each lookup mocked, and the
real lookup of the OS the test runs on; the folder is shown by ``si ibis list``; a corrupted copy is
found at resolve; the environment override wins; the Windows file-name rules are checked on every OS.

Isolation: every test runs with its own home, Documents, settings folder and library (the autouse
fixture below; ``tests/conftest.py`` also points COPPERNICUS_IBIS_LIBRARY at a folder of the run):
no test reads or writes the real Documents folder or the user's settings. The IBIS files are the
synthetic ``tests/data/ibis/`` ones; broken inputs are built at run time.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest
import yaml

from coppernicus import cli
from coppernicus import ibis_library as L
from coppernicus import project as P
from coppernicus.project import IbisFileRef, IbisLibraryError, Project, ProjectError, SiModel, SiProject
from coppernicus.service import ServiceError
from coppernicus.service import ibis as S

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests" / "data" / "ibis"
IBS = DATA / "synthetic_io33.ibs"
PKG = DATA / "synthetic_io33.pkg"
SHA_IBS = hashlib.sha256(IBS.read_bytes()).hexdigest()
SHA_PKG = hashlib.sha256(PKG.read_bytes()).hexdigest()
COMPONENT, PACKAGE_MODEL = "SYNTHETIC_IO33", "SYN_IO33_PKG8"
MODELS = ["SYN_LVC33_DRV12", "SYN_LVC33_DRV8"]
# The real lookups, taken before any test replaces them (only the real-lookup test uses them).
REAL_KNOWN_FOLDER = L._known_folder_documents
REAL_HOME = Path.home()
REAL_ENV = dict(os.environ)


@pytest.fixture(autouse=True)
def apart(tmp_path, monkeypatch):
    """The test's own home (Documents under it), settings folder and library: the environment
    override points at ``<tmp>/lib``; tests of the setting or of the default remove it."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(home))
    for var in ("XDG_CONFIG_HOME", "APPDATA"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(L, "_known_folder_documents", lambda: None)
    monkeypatch.setenv(L.SETTINGS_DIR_ENV, str(tmp_path / "settings"))
    monkeypatch.setenv(L.ENV_LIBRARY, str(tmp_path / "lib"))
    return home


@pytest.fixture
def src(tmp_path):
    """A folder holding copies of the synthetic .ibs and the .pkg its [Package Model] names."""
    folder = tmp_path / "src"
    folder.mkdir()
    shutil.copy(IBS, folder)
    shutil.copy(PKG, folder)
    return folder


def _snapshot(folder: Path):
    """Every entry under ``folder`` with its inode and modification time."""
    return sorted((str(p.relative_to(folder)), p.stat().st_ino, p.stat().st_mtime_ns)
                  for p in folder.rglob("*"))


def _files(folder: Path):
    return sorted(str(p.relative_to(folder).as_posix()) for p in folder.rglob("*") if p.is_file())


# ------------------------------------------------------------------------------------- round trip

def test_import_list_resolve_round_trip(tmp_path, src):
    """Gate: import (the .pkg named by the .ibs comes with it), list, then a project made from the
    import's entries resolves to the library copies at ``<lib>/<sha256>/<name>``."""
    lib = tmp_path / "lib"
    doc = S.import_ibis(str(src / IBS.name))
    assert doc["library_folder"] == str(lib) and doc["library_source"] == "environment"
    assert doc["created_library_folder"] is True and doc["library_status"] == "ready"
    ibs, pkg = doc["files"]
    assert (ibs["name"], ibs["sha256"], ibs["kind"], ibs["status"]) == (IBS.name, SHA_IBS, "ibs", "imported")
    assert ibs["size_bytes"] == IBS.stat().st_size
    assert ibs["components"] == [COMPONENT] and ibs["models"] == MODELS and ibs["package_models"] == []
    assert ibs["reference"] == {"library": IBS.name, "sha256": SHA_IBS} and ibs["named_by"] is None
    assert (pkg["name"], pkg["sha256"], pkg["kind"]) == (PKG.name, SHA_PKG, "pkg")
    assert pkg["package_models"] == [PACKAGE_MODEL] and PACKAGE_MODEL in pkg["named_by"]
    assert (lib / SHA_IBS / IBS.name).read_bytes() == IBS.read_bytes()
    assert (lib / SHA_PKG / PKG.name).read_bytes() == PKG.read_bytes()
    assert _files(lib) == sorted([f"{SHA_IBS}/{IBS.name}", f"{SHA_PKG}/{PKG.name}"])   # no temporary left

    listed = S.list_ibis()
    assert listed["library_folder"] == str(lib) and listed["library_status"] == "ready"
    rows = {(f["name"], f["sha256"]): f for f in listed["files"]}
    assert set(rows) == {(IBS.name, SHA_IBS), (PKG.name, SHA_PKG)}
    row = rows[(IBS.name, SHA_IBS)]
    assert row["size_bytes"] == IBS.stat().st_size and row["intact"] is True
    assert row["components"] == [COMPONENT] and row["models"] == MODELS
    assert rows[(PKG.name, SHA_PKG)]["package_models"] == [PACKAGE_MODEL]

    assert doc["project_models"] == [{"name": COMPONENT, "ibis": {"library": IBS.name, "sha256": SHA_IBS},
                                      "component": COMPONENT,
                                      "package": {"model": PACKAGE_MODEL,
                                                  "pkg": {"library": PKG.name, "sha256": SHA_PKG}}}]
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "b.kicad_pcb").write_text("")
    path = proj / "p.coppernicus.yml"
    path.write_text(yaml.safe_dump({"board": "b.kicad_pcb", "si": {"models": doc["project_models"]}},
                                   sort_keys=False))
    project = Project.load(path)
    got = L.resolve_si_models(project, lib)
    assert got[COMPONENT].ibis_path == lib / SHA_IBS / IBS.name
    assert got[COMPONENT].pkg_path == lib / SHA_PKG / PKG.name
    resolved = L.resolve_project_models(project)
    assert resolved.models == got and resolved.library.path == lib and resolved.library.created is False


def test_a_package_file_imports_on_its_own(src):
    doc = S.import_ibis(str(src / PKG.name))
    assert [f["name"] for f in doc["files"]] == [PKG.name] and doc["project_models"] == []


def test_reimport_is_a_no_op(tmp_path, src):
    """Gate: the same sha256 again changes nothing in the library (same inode, same time)."""
    lib = tmp_path / "lib"
    S.import_ibis(str(src / IBS.name))
    before = _snapshot(lib)
    again = S.import_ibis(str(src / IBS.name))
    assert [f["status"] for f in again["files"]] == ["already in the library"] * 2
    assert again["created_library_folder"] is False
    assert _snapshot(lib) == before


def test_imports_of_the_same_file_at_once_are_safe(tmp_path, src):
    """Risk in the brief: two imports of one file at once (same sha256, atomic replace)."""
    errors, docs = [], []

    def run():
        try:
            docs.append(S.import_ibis(str(src / IBS.name)))
        except Exception as e:          # noqa: BLE001 - the test reports any failure
            errors.append(e)
    threads = [threading.Thread(target=run) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and len(docs) == 8
    assert _files(tmp_path / "lib") == sorted([f"{SHA_IBS}/{IBS.name}", f"{SHA_PKG}/{PKG.name}"])


# ------------------------------------------------------------------------ the folder, on first need

def test_the_folder_is_created_once_and_only_on_first_need(tmp_path, src, capsys):
    """Gate: listing and showing never create it; the first import does; a second use neither
    recreates it nor changes its contents."""
    lib = tmp_path / "lib"
    listed = S.list_ibis()
    assert listed["library_folder"] == str(lib) and listed["library_status"] == "not created yet"
    assert listed["files"] == [] and not lib.exists()
    assert cli.main(["si", "ibis", "list", "--library"]) == 0
    out = capsys.readouterr().out
    assert str(lib) in out and "not created yet" in out and not lib.exists()
    assert L.resolve_project_models(SiProject()).library is None and not lib.exists()   # no model: no need

    first = S.import_ibis(str(src / IBS.name))
    assert first["created_library_folder"] is True and lib.is_dir()
    inode, before = lib.stat().st_ino, _snapshot(lib)
    folder = L.ensure_library_folder(L.library_folder())
    assert folder.created is False and folder.exists is True
    assert S.import_ibis(str(src / IBS.name))["created_library_folder"] is False
    assert lib.stat().st_ino == inode and _snapshot(lib) == before


def test_a_first_resolve_creates_the_folder_and_says_where_it_is(tmp_path):
    """The brief: the folder is made on the first import or the first resolve; the error of a model
    not imported yet names the folder and says to import the file."""
    lib = tmp_path / "lib"
    si = SiProject(models=[SiModel("m", IbisFileRef(IBS.name, SHA_IBS))])
    with pytest.raises(IbisLibraryError) as e:
        L.resolve_project_models(si)
    assert lib.is_dir() and str(lib) in str(e.value)
    assert "not in the IBIS library" in str(e.value) and "import" in e.value.hint
    with pytest.raises(ProjectError, match="no si model nope"):
        L.resolve_project_models(si, names=["nope"])


# ----------------------------------------------------------------- never inside a project or repository

def test_the_default_folder_is_in_the_documents_folder(apart, monkeypatch):
    monkeypatch.delenv(L.ENV_LIBRARY)
    folder = L.library_folder()
    assert folder.path == apart / "Documents" / "Coppernicus" / "IBIS"
    assert (folder.source, folder.exists, folder.status, folder.warnings) == ("default", False,
                                                                              "not created yet", ())


def test_the_default_folder_under_a_project_file_is_refused(apart, monkeypatch, src):
    """Gate: the resolved default is never used inside a project (a ``*.coppernicus.yml`` in it or in
    an ancestor): refused with a hint, and nothing is created."""
    monkeypatch.delenv(L.ENV_LIBRARY)
    docs = apart / "Documents"
    docs.mkdir()
    (docs / "board.coppernicus.yml").write_text("")
    with pytest.raises(IbisLibraryError) as e:
        L.library_folder()
    assert "board.coppernicus.yml" in str(e.value) and "--set-library" in e.value.hint
    with pytest.raises(ServiceError) as e:
        S.import_ibis(str(src / IBS.name))
    assert e.value.code == S.IBIS_LIBRARY and not (docs / "Coppernicus").exists()


def test_a_repository_elsewhere_is_a_warning(apart, monkeypatch, src):
    """Coordinator notes: an ancestor .git that is not the analysed project's is a warning only."""
    monkeypatch.delenv(L.ENV_LIBRARY)
    (apart / ".git").mkdir()
    folder = L.library_folder()
    assert len(folder.warnings) == 1 and "Git repository" in folder.warnings[0]
    doc = S.import_ibis(str(src / IBS.name))
    assert any("Git repository" in w for w in doc["warnings"])


def test_a_folder_inside_the_analysed_project_or_its_repository_is_refused(tmp_path, monkeypatch):
    """Coordinator notes: refused inside the analysed project's folder or its repository (a
    worktree's .git is a file); the same folder without a project is a warning."""
    repo = tmp_path / "repo"
    (repo / "boards").mkdir(parents=True)
    (repo / ".git").write_text("gitdir: elsewhere\n")
    project_dir = repo / "boards"
    monkeypatch.setenv(L.ENV_LIBRARY, str(project_dir / "ibis"))
    with pytest.raises(IbisLibraryError, match="inside the project folder") as e:
        L.library_folder(project_dir=project_dir)
    assert "COPPERNICUS_IBIS_LIBRARY" in e.value.hint
    monkeypatch.setenv(L.ENV_LIBRARY, str(repo / "vendor" / "ibis"))
    with pytest.raises(IbisLibraryError, match="repository"):
        L.library_folder(project_dir=project_dir)
    assert L.library_folder().warnings                       # no project analysed: a warning
    project = Project(board="b.kicad_pcb", path=project_dir / "p.coppernicus.yml",
                      si=SiProject(models=[SiModel("m", IbisFileRef(IBS.name, SHA_IBS))]))
    with pytest.raises(IbisLibraryError, match="repository"):
        L.resolve_project_models(project)
    assert not (repo / "vendor").exists()


def test_a_configured_folder_inside_a_project_is_refused(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(L.ENV_LIBRARY)
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "p.coppernicus.yml").write_text("")
    with pytest.raises(IbisLibraryError, match="p.coppernicus.yml"):
        L.set_library_setting(proj / "ibis")
    assert not L.user_settings_file().exists()
    assert cli.main(["si", "ibis", "list", "--set-library", str(proj / "ibis")]) == 2
    assert "p.coppernicus.yml" in capsys.readouterr().err
    L.user_settings_file().parent.mkdir(parents=True)        # a setting written by hand: refused at use
    L.user_settings_file().write_text(json.dumps({L.SETTING_KEY: str(proj / "ibis")}))
    with pytest.raises(IbisLibraryError) as e:
        L.library_folder()
    assert "--reset-library" in e.value.hint


# ------------------------------------------------------------------------------ setting and override

def test_the_environment_wins_over_the_setting_and_the_setting_over_the_default(tmp_path, monkeypatch, apart):
    monkeypatch.delenv(L.ENV_LIBRARY)
    assert L.library_folder().source == "default"
    L.set_library_setting(tmp_path / "mine")
    assert json.loads(L.user_settings_file().read_text()) == {L.SETTING_KEY: str(tmp_path / "mine")}
    assert L.user_settings_file() == tmp_path / "settings" / L.SETTINGS_FILE_NAME
    folder = L.library_folder()
    assert (folder.path, folder.source) == (tmp_path / "mine", "setting")
    monkeypatch.setenv(L.ENV_LIBRARY, str(tmp_path / "ci"))
    folder = L.library_folder()
    assert (folder.path, folder.source) == (tmp_path / "ci", "environment")
    L.set_library_setting(None)
    monkeypatch.delenv(L.ENV_LIBRARY)
    assert L.library_folder().path == apart / "Documents" / "Coppernicus" / "IBIS"
    assert json.loads(L.user_settings_file().read_text()) == {}


def test_the_cli_shows_sets_and_resets_the_setting(tmp_path, monkeypatch, apart, capsys):
    monkeypatch.delenv(L.ENV_LIBRARY)
    assert cli.main(["si", "ibis", "list", "--set-library", str(tmp_path / "mine"), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert (doc["library_folder"], doc["library_source"]) == (str(tmp_path / "mine"), "setting")
    assert doc["settings_file"] == str(L.user_settings_file()) and not (tmp_path / "mine").exists()
    assert cli.main(["si", "ibis", "list", "--library"]) == 0
    out = capsys.readouterr().out
    assert str(tmp_path / "mine") in out and "setting" in out and "not created yet" in out
    assert cli.main(["si", "ibis", "list", "--reset-library", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert (doc["library_folder"], doc["library_source"]) == (
        str(apart / "Documents" / "Coppernicus" / "IBIS"), "default")


def test_a_setting_under_the_environment_override_says_it_does_not_apply(tmp_path):
    doc = S.set_library(str(tmp_path / "mine"))
    assert doc["library_source"] == "environment" and doc["library_folder"] == str(tmp_path / "lib")
    assert any(L.ENV_LIBRARY in w and "wins" in w for w in doc["warnings"])
    assert json.loads(L.user_settings_file().read_text()) == {L.SETTING_KEY: str(tmp_path / "mine")}


def test_an_unreadable_setting_is_an_error_with_a_hint(monkeypatch):
    monkeypatch.delenv(L.ENV_LIBRARY)
    f = L.user_settings_file()
    f.parent.mkdir(parents=True)
    f.write_text("{not json")
    with pytest.raises(IbisLibraryError) as e:
        L.library_folder()
    assert str(f) in str(e.value) and "delete" in e.value.hint


def test_the_settings_file_per_os(tmp_path):
    home = tmp_path
    assert L.user_settings_file({}, "Darwin", home) == (
        home / "Library" / "Application Support" / "Coppernicus" / L.SETTINGS_FILE_NAME)
    assert L.user_settings_file({"APPDATA": "R:\\Roaming"}, "Windows", home) == (
        Path("R:\\Roaming") / "Coppernicus" / L.SETTINGS_FILE_NAME)
    assert L.user_settings_file({}, "Windows", home) == (
        home / "AppData" / "Roaming" / "Coppernicus" / L.SETTINGS_FILE_NAME)
    assert L.user_settings_file({}, "Linux", home) == home / ".config" / "coppernicus" / L.SETTINGS_FILE_NAME
    xdg = tmp_path / "xdg"
    assert L.user_settings_file({"XDG_CONFIG_HOME": str(xdg)}, "Linux", home) == (
        xdg / "coppernicus" / L.SETTINGS_FILE_NAME)
    assert L.user_settings_file({L.SETTINGS_DIR_ENV: str(tmp_path / "s")}, "Darwin", home) == (
        tmp_path / "s" / L.SETTINGS_FILE_NAME)


def test_the_settings_folder_variable_is_the_apps():
    """The app's QSettings and this file follow one variable, which the suite's conftest sets."""
    from coppernicus.app import SETTINGS_DIR_ENV
    assert L.SETTINGS_DIR_ENV == SETTINGS_DIR_ENV


# --------------------------------------------------------------------------- the Documents folder

def test_documents_on_macos(tmp_path):
    assert L.documents_folder("Darwin", env={}, home=tmp_path) == tmp_path / "Documents"


def test_documents_on_windows_follow_the_known_folder(monkeypatch, tmp_path):
    """A redirected or cloud-synced Documents comes from the Known Folder API; ~/Documents only when
    the lookup gives nothing."""
    monkeypatch.setattr(L, "_known_folder_documents", lambda: "D:\\Sync\\Documents")
    assert L.documents_folder("Windows", env={}, home=tmp_path) == Path("D:\\Sync\\Documents")
    assert L.default_library_folder("Windows", env={}, home=tmp_path) == (
        Path("D:\\Sync\\Documents") / "Coppernicus" / "IBIS")
    monkeypatch.setattr(L, "_known_folder_documents", lambda: None)
    assert L.documents_folder("Windows", env={}, home=tmp_path) == tmp_path / "Documents"


@pytest.mark.parametrize("line, want", [
    ('XDG_DOCUMENTS_DIR="$HOME/Dokumente"', ("Dokumente",)),
    ('XDG_DOCUMENTS_DIR="$HOME/My Files/Docs"', ("My Files", "Docs")),
    ('XDG_DOCUMENTS_DIR="$HOME/a\\"b"', ('a"b',)),
    ('XDG_DOCUMENTS_DIR="$HOME/"', ()),
])
def test_documents_on_linux_follow_user_dirs(tmp_path, line, want):
    home = tmp_path / "h"
    (home / ".config").mkdir(parents=True)
    (home / ".config" / "user-dirs.dirs").write_text(
        f'# written by xdg-user-dirs-update\nXDG_DESKTOP_DIR="$HOME/Desktop"\n{line}\n')
    assert L.documents_folder("Linux", env={}, home=home) == home.joinpath(*want)


def test_documents_on_linux_absolute_xdg_config_and_fallbacks(tmp_path):
    home = tmp_path / "h"
    home.mkdir()
    assert L.documents_folder("Linux", env={}, home=home) == home / "Documents"     # no file
    xdg = tmp_path / "cfg"
    xdg.mkdir()
    (xdg / "user-dirs.dirs").write_text('XDG_DOCUMENTS_DIR="/srv/docs"\n')      # a POSIX path on every OS
    assert L.documents_folder("Linux", env={"XDG_CONFIG_HOME": str(xdg)}, home=home) == Path("/srv/docs")
    (xdg / "user-dirs.dirs").write_text('XDG_DOCUMENTS_DIR="relative/docs"\n')    # not a form the spec has
    assert L.documents_folder("Linux", env={"XDG_CONFIG_HOME": str(xdg)}, home=home) == home / "Documents"
    assert L.documents_folder("FreeBSD", env={}, home=home) == home / "Documents"


def test_the_real_lookup_of_this_os_gives_an_absolute_folder(monkeypatch):
    """The OS pass (6.5) runs this on each OS: the real lookup (Known Folder API on Windows,
    user-dirs.dirs on Linux, the home on macOS). It only computes the path: nothing under it is
    read or created."""
    monkeypatch.setattr(L, "_known_folder_documents", REAL_KNOWN_FOLDER)
    found = L.documents_folder(env=REAL_ENV, home=REAL_HOME)
    assert found.is_absolute()
    if sys.platform == "darwin":
        assert found == REAL_HOME / "Documents"
    if sys.platform != "win32":
        assert REAL_KNOWN_FOLDER() is None


# ------------------------------------------------------------------------------ names and paths

WINDOWS_BAD_NAMES = ["CON.ibs", "con.pkg", "aux.ibs", "NUL.IBS", "nul .ibs", "PRN", "COM1.ibs", "lpt9.pkg",
                     "COM\u00b9.ibs", "a.ibs.", "a.ibs ", " a.ibs", "a<b.ibs", "a>b.ibs", 'a"b.ibs',
                     "a|b.ibs", "a?b.ibs", "a*b.ibs", "a:b.ibs", "a\\b.ibs", "a/b.ibs", "a\x01b.ibs",
                     ".hidden.ibs", ""]


@pytest.mark.parametrize("name", WINDOWS_BAD_NAMES)
def test_windows_file_names_are_refused_on_every_os(tmp_path, name):
    """Gate: reserved device names, trailing dots and spaces, Windows' forbidden characters; the
    project's ``library`` entries follow the same rule (one predicate)."""
    with pytest.raises(IbisLibraryError) as e:
        L.check_library_file_name(name, tmp_path / "lib")
    assert e.value.hint and "rename" in e.value.hint
    with pytest.raises(ProjectError, match="file name"):
        Project.from_dict({"si": {"models": [{"name": "m", "ibis": {"library": name, "sha256": SHA_IBS}}]}})


def test_a_name_too_long_or_not_ibis_or_a_path_over_the_windows_limit_is_refused(tmp_path):
    with pytest.raises(IbisLibraryError, match="255"):
        L.check_library_file_name("x" * 252 + ".ibs", tmp_path)
    with pytest.raises(IbisLibraryError, match=r"\.ibs or \.pkg"):
        L.check_library_file_name("notes.txt", tmp_path)
    deep = tmp_path / ("d" * 120) / ("e" * 120)
    with pytest.raises(IbisLibraryError, match=str(L.MAX_PATH_CHARS)) as e:
        L.check_library_file_name("fpga.ibs", deep)
    assert "shorter" in e.value.hint
    L.check_library_file_name("fpga.IBS", tmp_path)              # the extension in any case
    L.check_library_file_name("x" * 251 + ".ibs")                # 255 characters, no library to add


@pytest.mark.skipif(sys.platform == "win32", reason="Windows cannot hold a file of this name")
def test_an_import_of_a_windows_reserved_name_is_refused(tmp_path):
    folder = tmp_path / "src"
    folder.mkdir()
    shutil.copy(IBS, folder / "aux.ibs")
    with pytest.raises(ServiceError) as e:
        S.import_ibis(str(folder / "aux.ibs"))
    assert e.value.code == S.IBIS_LIBRARY and "rename" in e.value.hint
    assert not (tmp_path / "lib").exists()


def test_an_import_of_another_kind_of_file_is_refused(tmp_path):
    (tmp_path / "notes.txt").write_bytes(IBS.read_bytes())
    with pytest.raises(ServiceError, match=r"\.ibs or \.pkg"):
        S.import_ibis(str(tmp_path / "notes.txt"))
    with pytest.raises(ServiceError) as e:
        S.import_ibis(str(tmp_path / "missing.ibs"))
    assert e.value.code == "file_not_found"


# --------------------------------------------------------------------------------- validation

def test_a_file_that_does_not_parse_is_refused_with_the_parsers_diagnostics(tmp_path):
    folder = tmp_path / "src"
    folder.mkdir()
    (folder / "bad.ibs").write_bytes(b"[IBIS Ver] 5.1\n[File Name] bad.ibs\n[Component] X\n"
                                     b"[Pin] signal_name model_name\nA1 sig\n")
    with pytest.raises(ServiceError) as e:
        S.import_ibis(str(folder / "bad.ibs"))
    assert e.value.code == S.IBIS_INVALID
    assert "bad.ibs:5" in e.value.message and "ibis_bad_pin_row" in e.value.message
    assert not (tmp_path / "lib").exists()                   # refused before the folder is needed


def test_the_package_file_named_by_the_ibs_is_found_next_to_it(tmp_path):
    """Rule: a [Package Model] the .ibs does not define is looked for in the .pkg files next to it
    (A7), the one named like the .ibs first, then by name; the first that defines it is imported,
    others that define it too are named in a warning; none: a warning; a .pkg that does not parse
    is skipped with a warning."""
    folder = tmp_path / "src"
    folder.mkdir()
    shutil.copy(IBS, folder)
    alone = S.import_ibis(str(folder / IBS.name))
    assert [f["name"] for f in alone["files"]] == [IBS.name]
    assert any(PACKAGE_MODEL in w and "not" in w for w in alone["warnings"])
    assert "package" not in alone["project_models"][0]
    (folder / "broken.pkg").write_bytes(b"not an IBIS file\n")
    doc = S.import_ibis(str(folder / IBS.name))
    assert any("broken.pkg" in w for w in doc["warnings"])
    shutil.copy(PKG, folder / "another.pkg")
    shutil.copy(PKG, folder / PKG.name)
    doc = S.import_ibis(str(folder / IBS.name))
    assert [f["name"] for f in doc["files"]] == [IBS.name, PKG.name]
    assert any("another.pkg" in w for w in doc["warnings"])


# ------------------------------------------------------------------------- resolve and corruption

def test_a_corrupted_copy_is_found_at_resolve_and_by_the_listing(tmp_path, src):
    """Gate: a library copy whose bytes no longer match its sha256 is an error at resolve; the
    listing marks it; importing the original again replaces it."""
    lib = tmp_path / "lib"
    S.import_ibis(str(src / IBS.name))
    copy = lib / SHA_IBS / IBS.name
    copy.write_bytes(copy.read_bytes() + b"| edited\n")
    si = SiProject(models=[SiModel("m", IbisFileRef(IBS.name, SHA_IBS))])
    with pytest.raises(IbisLibraryError, match="changed since it was imported") as e:
        L.resolve_project_models(si)
    assert "import" in e.value.hint
    row = next(f for f in S.list_ibis()["files"] if f["name"] == IBS.name)
    assert row["intact"] is False
    again = S.import_ibis(str(src / IBS.name))
    assert again["files"][0]["status"] == "replaced a changed copy"
    assert L.resolve_project_models(si).models["m"].ibis_path == copy


def test_the_listing_skips_what_is_not_a_library_file(tmp_path, src):
    lib = tmp_path / "lib"
    S.import_ibis(str(src / IBS.name))
    (lib / "stray.ibs").write_text("x")
    (lib / ".DS_Store").write_text("x")
    (lib / SHA_IBS / ".import-abcdefgh.tmp").write_text("x")       # a crashed import's leftover
    listed = S.list_ibis()
    assert sorted(f["name"] for f in listed["files"]) == sorted([IBS.name, PKG.name])
    assert any("stray.ibs" in w for w in listed["warnings"])


def test_a_file_held_open_is_retried_then_refused_with_a_hint(tmp_path, monkeypatch):
    """Risk in the brief: Windows refuses os.replace onto a file another process holds open."""
    lib = tmp_path / "lib"
    lib.mkdir()
    calls = []
    real = os.replace

    def flaky(a, b):
        calls.append(1)
        if len(calls) <= 2:
            raise PermissionError(13, "in use")
        real(a, b)
    monkeypatch.setattr(L, "_os_replace", flaky)
    monkeypatch.setattr(L, "_sleep", lambda s: None)
    stored = L.store_file_bytes(b"synthetic bytes\n", "a.ibs", lib)
    assert stored.status == "imported" and len(calls) == 3
    assert stored.path.read_bytes() == b"synthetic bytes\n"

    def held(a, b):
        raise PermissionError(13, "in use")
    monkeypatch.setattr(L, "_os_replace", held)
    with pytest.raises(IbisLibraryError) as e:
        L.store_file_bytes(b"other synthetic bytes\n", "b.ibs", lib)
    assert "open" in e.value.hint
    assert not [p for p in lib.rglob("*") if p.name.endswith(L.TEMP_SUFFIX)]


# -------------------------------------------------------------------------- compatibility, layers

def test_the_moved_functions_are_still_found_in_the_project_module():
    """The 1.7 names stay importable from coppernicus.project (tests/test_si_project.py uses them)."""
    for name in ("resolve_si_models", "ibis_library_file", "file_sha256", "ResolvedSiModel"):
        assert getattr(P, name) is getattr(L, name)
    with pytest.raises(AttributeError):
        P.no_such_name     # noqa: B018 - the module's __getattr__ refuses other names


@pytest.mark.parametrize("code", [
    "import coppernicus.ibis_library as L, coppernicus.project as p; "
    "ok = p.resolve_si_models is L.resolve_si_models",
    "from coppernicus.project import resolve_si_models, file_sha256, ibis_library_file, ResolvedSiModel; "
    "import coppernicus.ibis_library as L; ok = resolve_si_models is L.resolve_si_models",
])
def test_the_library_and_the_project_load_in_any_order_without_the_engine(code):
    """Spec A1: the library module, as the project module, imports neither the engine nor KiPI."""
    probe = (f"import sys; {code}; print(ok, any(m == 'kipi' or m.startswith('kipi.') for m in sys.modules), "
             "any(m == 'coppernicus.engine' or m.startswith('coppernicus.engine.') for m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True,
                         timeout=120)
    assert out.stdout.split() == ["True", "False", "False"]


# ------------------------------------------------------------------------------------ CLI and MCP

def test_the_cli_imports_and_lists(tmp_path, src, capsys):
    lib = tmp_path / "lib"
    assert cli.main(["si", "ibis", "import", str(src / IBS.name), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert [f["sha256"] for f in doc["files"]] == [SHA_IBS, SHA_PKG]
    assert cli.main(["si", "ibis", "import", str(src / IBS.name)]) == 0
    out = capsys.readouterr().out
    assert str(lib) in out and "already in the library" in out and COMPONENT in out
    assert cli.main(["si", "ibis", "list"]) == 0
    out = capsys.readouterr().out
    assert str(lib) in out and IBS.name in out and SHA_IBS in out and MODELS[0] in out
    assert cli.main(["si", "ibis", "list", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["files"]) == 2
    assert cli.main(["si", "ibis", "import", str(tmp_path / "missing.ibs"), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "file_not_found"
    assert cli.main(["si", "ibis"]) == 2
    assert "import" in capsys.readouterr().err


def test_the_mcp_tools_import_into_the_user_library_only(tmp_path, src):
    """D17: si_ibis_import (WRITES_FILE) takes only the file to copy, into the user library;
    si_ibis_list is read-only."""
    import anyio
    from mcp import Client

    from coppernicus.mcp_server import build_server
    from coppernicus.service import Session

    async def main():
        async with Client(build_server(Session(out_dir=tmp_path / "maps")), raise_exceptions=True) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            before = await client.call_tool("si_ibis_list", {})
            imported = await client.call_tool("si_ibis_import", {"path": str(src / IBS.name)})
            relative = await client.call_tool("si_ibis_import", {"path": IBS.name})
            after = await client.call_tool("si_ibis_list", {})
            return tools, before, imported, relative, after
    tools, before, imported, relative, after = anyio.run(main)
    assert tools["si_ibis_list"].annotations.read_only_hint is True
    annotations = tools["si_ibis_import"].annotations
    assert annotations.read_only_hint is False and annotations.destructive_hint is False
    assert set(tools["si_ibis_import"].input_schema["properties"]) == {"path"}
    assert before.structured_content["library_status"] == "not created yet"
    assert not imported.is_error and imported.structured_content["files"][0]["sha256"] == SHA_IBS
    assert relative.is_error and "absolute" in relative.content[0].text
    assert len(after.structured_content["files"]) == 2
    assert after.structured_content["library_folder"] == str(tmp_path / "lib")
