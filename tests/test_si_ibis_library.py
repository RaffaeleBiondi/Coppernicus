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

def test_import_list_resolve_round_trip(tmp_path, src, si_row):
    """Gate: import (the .pkg named by the .ibs comes with it), list, then a project made from the
    import's entries resolves to the library copies at ``<lib>/<sha256>/<name>``."""
    si_row("3.5-round-trip", case="import, list, resolve")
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


def test_reimport_is_a_no_op(tmp_path, src, si_row):
    """Gate: the same sha256 again changes nothing in the library (same inode, same time)."""
    si_row("3.5-reimport", case="same file again")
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


def test_a_folder_made_meanwhile_by_another_import_is_used(tmp_path, monkeypatch):
    """Found by the concurrent-import gate above under load (not in the review): a folder another
    import makes between this one's "is it there" and its own creation is used as it is, not refused
    as "a file, not a folder". Forced here: the first look says "not there", the folder then exists."""
    lib = tmp_path / "lib"
    lib.mkdir()
    real_is_dir, looks = Path.is_dir, []

    def first_not_there(self):
        looks.append(self)
        return False if len(looks) == 1 else real_is_dir(self)
    monkeypatch.setattr(Path, "is_dir", first_not_there)
    folder = L.ensure_library_folder(L.LibraryFolder(lib, "environment", False))
    assert (folder.exists, folder.created) == (True, False)
    monkeypatch.setattr(Path, "is_dir", real_is_dir)
    blocker = tmp_path / "blocker"
    blocker.write_text("")
    with pytest.raises(IbisLibraryError, match="is a file, not a folder"):
        L.ensure_library_folder(L.LibraryFolder(blocker, "environment", False))


# ------------------------------------------------------------------------ the folder, on first need

def test_the_folder_is_created_once_and_only_on_first_need(tmp_path, src, capsys, si_row):
    """Gate: listing and showing never create it; the first import does; a second use neither
    recreates it nor changes its contents."""
    si_row("3.5-folder-once", case="created once, on first need")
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


def test_the_default_folder_under_a_project_file_is_refused(apart, monkeypatch, src, si_row):
    """Gate: the resolved default is never used inside a project (a ``*.coppernicus.yml`` in it or in
    an ancestor): refused with a hint, and nothing is created."""
    si_row("3.5-never-inside", case="default folder under a project")
    monkeypatch.delenv(L.ENV_LIBRARY)
    docs = apart / "Documents"
    docs.mkdir()
    (docs / "board.coppernicus.yml").write_text("")
    with pytest.raises(IbisLibraryError) as e:
        L.library_folder()
    assert "board.coppernicus.yml" in str(e.value) and "si ibis library --set" in e.value.hint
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


def test_a_folder_inside_the_analysed_project_or_its_repository_is_refused(tmp_path, monkeypatch, si_row):
    """Coordinator notes: refused inside the analysed project's folder or its repository (a
    worktree's .git is a file); the same folder without a project is a warning."""
    si_row("3.5-never-inside", case="inside the analysed project or its repository")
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


def _repo_with_project(root: Path) -> Path:
    """``Repo/.git`` and ``Repo/boards/b1/p.coppernicus.yml`` under ``root`` (probe P1's layout)."""
    project_dir = root / "Repo" / "boards" / "b1"
    project_dir.mkdir(parents=True)
    (root / "Repo" / ".git").mkdir()
    (project_dir / "p.coppernicus.yml").write_text("")
    return project_dir


def test_a_folder_in_the_project_repository_spelled_in_another_case_is_refused(tmp_path, monkeypatch):
    """Review I I1 (probe P1; ruling: folders compared by identity): on a case-insensitive file system
    (macOS, Windows) the project's repository spelled in another case is the same folder, so a library
    there is refused, not accepted with a warning. A project folder not created yet is compared by its
    spelling. Skipped where the file system tells the spellings apart."""
    project_dir = _repo_with_project(tmp_path)
    monkeypatch.setenv(L.ENV_LIBRARY, str(tmp_path / "later" / "b2" / "ibis"))
    with pytest.raises(IbisLibraryError, match="inside the project folder"):
        L.library_folder(project_dir=tmp_path / "later" / "b2")
    if not Path(str(tmp_path).swapcase()).exists():
        pytest.skip("case-sensitive file system: two spellings are two folders")
    monkeypatch.setenv(L.ENV_LIBRARY, str(tmp_path / "repo" / "lib"))
    with pytest.raises(IbisLibraryError, match="inside the project's repository"):
        L.library_folder(project_dir=project_dir)
    monkeypatch.setenv(L.ENV_LIBRARY, str(tmp_path / "REPO" / "BOARDS" / "B1" / "ibis"))
    with pytest.raises(IbisLibraryError, match="inside the project folder"):
        L.library_folder(project_dir=project_dir)


def test_a_folder_in_the_project_repository_through_a_firmlink_is_refused(tmp_path, monkeypatch):
    """Review I I1: macOS firmlinks name one folder twice (``/System/Volumes/Data/private/...`` and
    ``/private/...``); neither realpath nor resolve maps one to the other, the identity does. Skipped
    where no such second path exists."""
    project_dir = _repo_with_project(tmp_path)
    repo = (tmp_path / "Repo").resolve()
    data = Path("/System/Volumes/Data" + str(repo))
    if not (data.is_dir() and os.path.samefile(data, repo)):
        pytest.skip("no firmlinked second path to this folder")
    monkeypatch.setenv(L.ENV_LIBRARY, str(data / "lib"))
    with pytest.raises(IbisLibraryError, match="inside the project's repository"):
        L.library_folder(project_dir=project_dir)


def test_a_configured_folder_inside_a_project_is_refused(tmp_path, monkeypatch, capsys, si_row):
    si_row("3.5-never-inside", case="configured folder inside a project")
    monkeypatch.delenv(L.ENV_LIBRARY)
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "p.coppernicus.yml").write_text("")
    with pytest.raises(IbisLibraryError, match="p.coppernicus.yml"):
        L.set_library_setting(proj / "ibis")
    assert not L.user_settings_file().exists()
    assert cli.main(["si", "ibis", "library", "--set", str(proj / "ibis")]) == 2
    assert "p.coppernicus.yml" in capsys.readouterr().err
    L.user_settings_file().parent.mkdir(parents=True)        # a setting written by hand: refused at use
    L.user_settings_file().write_text(json.dumps({L.SETTING_KEY: str(proj / "ibis")}))
    with pytest.raises(IbisLibraryError) as e:
        L.library_folder()
    assert "si ibis library --reset" in e.value.hint


# ------------------------------------------------------------------------------ setting and override

def test_the_environment_wins_over_the_setting_and_the_setting_over_the_default(tmp_path, monkeypatch, apart,
                                                                                 si_row):
    si_row("3.5-env-override", case="COPPERNICUS_IBIS_LIBRARY")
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
    """Ruling (3.5, queued for the Step D fix wave): the folder setting has its own verb,
    ``si ibis library [--set PATH | --reset]``; with no option it prints the folder and where it comes
    from. ``si ibis list`` keeps listing (and ``--library``); its old setting flags are gone."""
    monkeypatch.delenv(L.ENV_LIBRARY)
    assert cli.main(["si", "ibis", "library"]) == 0
    out = capsys.readouterr().out
    assert str(apart / "Documents" / "Coppernicus" / "IBIS") in out and "default" in out
    assert cli.main(["si", "ibis", "library", "--set", str(tmp_path / "mine"), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert (doc["library_folder"], doc["library_source"]) == (str(tmp_path / "mine"), "setting")
    assert doc["settings_file"] == str(L.user_settings_file()) and not (tmp_path / "mine").exists()
    assert cli.main(["si", "ibis", "library"]) == 0
    out = capsys.readouterr().out
    assert str(tmp_path / "mine") in out and "setting" in out and "not created yet" in out
    assert cli.main(["si", "ibis", "list", "--library"]) == 0
    assert str(tmp_path / "mine") in capsys.readouterr().out
    assert cli.main(["si", "ibis", "library", "--reset", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert (doc["library_folder"], doc["library_source"]) == (
        str(apart / "Documents" / "Coppernicus" / "IBIS"), "default")
    for argv in (["si", "ibis", "list", "--set-library", str(tmp_path / "x")],
                 ["si", "ibis", "list", "--reset-library"],
                 ["si", "ibis", "library", "--set", str(tmp_path / "x"), "--reset"]):
        with pytest.raises(SystemExit) as e:
            cli.main(argv)
        assert e.value.code == 2
    capsys.readouterr()
    assert json.loads(L.user_settings_file().read_text()) == {}


def test_no_hint_names_the_old_setting_flags(tmp_path, monkeypatch):
    """The verb's hints in the library module (the setting, a refused folder, a folder that cannot be
    made, a path too long) name ``si ibis library``, never the old ``list`` flags."""
    import inspect
    text = inspect.getsource(L)
    assert "--set-library" not in text and "--reset-library" not in text
    deep = tmp_path / ("d" * 120) / ("e" * 120)
    with pytest.raises(IbisLibraryError) as e:
        L.check_library_file_name("fpga.ibs", deep)
    assert "si ibis library --set" in e.value.hint
    blocker = tmp_path / "blocker"
    blocker.write_text("")
    with pytest.raises(IbisLibraryError) as e:
        L.ensure_library_folder(L.LibraryFolder(blocker / "lib", "setting", False))
    assert "si ibis library --set" in e.value.hint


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

def test_documents_on_macos(tmp_path, si_row):
    si_row("3.5-documents", case="macOS (mocked)")
    assert L.documents_folder("Darwin", env={}, home=tmp_path) == tmp_path / "Documents"


def test_documents_on_windows_follow_the_known_folder(monkeypatch, tmp_path, si_row):
    """A redirected or cloud-synced Documents comes from the Known Folder API; ~/Documents only when
    the lookup gives nothing."""
    si_row("3.5-documents", case="Windows (mocked)")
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
def test_documents_on_linux_follow_user_dirs(tmp_path, line, want, si_row):
    si_row("3.5-documents", case="Linux (mocked)")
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


def test_the_real_lookup_of_this_os_gives_an_absolute_folder(monkeypatch, si_row):
    """The OS pass (6.5) runs this on each OS: the real lookup (Known Folder API on Windows,
    user-dirs.dirs on Linux, the home on macOS). It only computes the path: nothing under it is
    read or created."""
    si_row("3.5-documents", case="this OS (real lookup)")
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
def test_windows_file_names_are_refused_on_every_os(tmp_path, name, si_row):
    """Gate: reserved device names, trailing dots and spaces, Windows' forbidden characters; the
    project's ``library`` entries follow the same rule (one predicate)."""
    si_row("3.5-windows-names", case="reserved or invalid names, on every OS")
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
    (folder / "broken.pkg").write_bytes(b"[IBIS Ver] 5.1\n[Component] X\n[Pin] signal_name model_name\n"
                                        b"A1 sig\n")                     # an IBIS header, then refused
    doc = S.import_ibis(str(folder / IBS.name))
    assert any("broken.pkg" in w for w in doc["warnings"])
    shutil.copy(PKG, folder / "another.pkg")
    shutil.copy(PKG, folder / PKG.name)
    doc = S.import_ibis(str(folder / IBS.name))
    assert [f["name"] for f in doc["files"]] == [IBS.name, PKG.name]
    assert any("another.pkg" in w for w in doc["warnings"])


def test_the_pkg_lookup_reads_only_ibis_files_and_never_follows_a_link(tmp_path, monkeypatch):
    """Review I M2 (probe P4; ruling): the .pkg files next to a .ibs are read only when they are regular
    files (a symbolic link is never followed, A7: the .pkg next to the .ibs) whose first keyword is
    [IBIS Ver]; any other .pkg (a macOS installer package) is skipped before a whole read, counted in
    one warning, never named."""
    folder, elsewhere = tmp_path / "src", tmp_path / "elsewhere"
    folder.mkdir()
    elsewhere.mkdir()
    shutil.copy(IBS, folder)
    shutil.copy(PKG, elsewhere / "real.pkg")
    try:
        (folder / PKG.name).symlink_to(elsewhere / "real.pkg")
    except OSError:
        pytest.skip("this system cannot make a symbolic link")
    (folder / "Some Installer.pkg").write_bytes(b"xar!\x00\x1c\x00\x01" + bytes(200))
    read = []
    real_read = S._read
    monkeypatch.setattr(S, "_read", lambda path: read.append(path.name) or real_read(path))
    doc = S.import_ibis(str(folder / IBS.name))
    assert [f["name"] for f in doc["files"]] == [IBS.name] and "package" not in doc["project_models"][0]
    assert read == [IBS.name]                                    # neither .pkg was read whole
    assert not [w for w in doc["warnings"] if "Installer" in w or "real.pkg" in w]
    assert any("1 .pkg file" in w and "[IBIS Ver]" in w for w in doc["warnings"])
    assert not (tmp_path / "lib" / SHA_PKG).exists()


def test_the_suggested_package_entry_is_the_pkg_the_import_chose(tmp_path):
    """Review I I2 (probe P5): x.ibs has two components naming PA and PB; a.pkg defines PB, b.pkg PA and
    PB. The import chooses a.pkg for PB (by name) and b.pkg for PA, and says so; the paste-ready entry
    of the component naming PB points at a.pkg (the import's own choice), not at the last .pkg read."""
    folder = tmp_path / "src"
    folder.mkdir()
    text = IBS.read_text().replace(f"[Package Model]  {PACKAGE_MODEL}", "[Package Model]  PA")
    text = text.replace("[End]\n", "[Component] SECOND\n[Manufacturer] none\n[Package]\nR_pkg 1 NA NA\n"
                        "L_pkg 1n NA NA\nC_pkg 1p NA NA\n[Pin] signal_name model_name\n"
                        f"X1 S {MODELS[1]}\n[Package Model] PB\n[End]\n")
    (folder / "x.ibs").write_text(text)
    pkg = PKG.read_text()
    block = pkg[pkg.index("[Define Package Model]"):pkg.index("[End]\n")]
    (folder / "a.pkg").write_text(pkg.replace(PACKAGE_MODEL, "PB"))
    (folder / "b.pkg").write_text(pkg.replace(PACKAGE_MODEL, "PA").replace(
        "[End]\n", block.replace(PACKAGE_MODEL, "PB") + "[End]\n"))
    doc = S.import_ibis(str(folder / "x.ibs"))
    files = {f["name"]: f for f in doc["files"]}
    assert set(files) == {"x.ibs", "a.pkg", "b.pkg"}
    assert "PB" in files["a.pkg"]["named_by"] and "PA" in files["b.pkg"]["named_by"]
    assert any("PB" in w and "b.pkg" in w and "a.pkg was imported" in w for w in doc["warnings"])
    entries = {m["name"]: m for m in doc["project_models"]}
    assert entries[COMPONENT]["package"] == {"model": "PA", "pkg": {"library": "b.pkg",
                                                                    "sha256": files["b.pkg"]["sha256"]}}
    assert entries["SECOND"]["package"] == {"model": "PB", "pkg": {"library": "a.pkg",
                                                                   "sha256": files["a.pkg"]["sha256"]}}


def test_a_reimport_under_a_name_in_another_case_refers_to_the_name_on_disk(tmp_path, src):
    """Review I M1 (probe P3; ruling): the same bytes imported again under a name differing only in case
    refer to the copy on disk (on every OS: such names are one file on Windows and macOS, so a library
    holds one of them); the result says so and nothing is written."""
    lib = tmp_path / "lib"
    S.import_ibis(str(src / IBS.name))
    before = _snapshot(lib)
    upper = tmp_path / "up"
    upper.mkdir()
    shutil.copy(IBS, upper / IBS.name.upper())
    doc = S.import_ibis(str(upper / IBS.name.upper()))
    (f,) = doc["files"]
    assert (f["name"], f["status"]) == (IBS.name, "already in the library")
    assert f["reference"] == {"library": IBS.name, "sha256": SHA_IBS}
    assert doc["project_models"][0]["ibis"] == {"library": IBS.name, "sha256": SHA_IBS}
    assert any(IBS.name.upper() in w and IBS.name in w and "case" in w for w in doc["warnings"])
    assert _snapshot(lib) == before
    stored = L.store_file_bytes(b"synthetic\n", "a.ibs", lib)
    again = L.store_file_bytes(b"synthetic\n", "A.IBS", lib)
    assert (again.name, again.requested_name, again.status) == ("a.ibs", "A.IBS", "already in the library")
    assert again.path == stored.path and sorted(p.name for p in stored.path.parent.iterdir()) == ["a.ibs"]


def test_a_relative_folder_is_made_absolute_and_a_relative_setting_is_refused(tmp_path, monkeypatch, apart):
    """Review I M5 (probe P2; ruling): a relative ``--set`` folder is made absolute at set time and
    stored absolute; a setting written by hand that is not absolute (after ~ is expanded) is refused
    with the hint, never taken relative to the current folder."""
    monkeypatch.delenv(L.ENV_LIBRARY)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    assert cli.main(["si", "ibis", "library", "--set", "rel/lib", "--json"]) == 0
    stored = json.loads(L.user_settings_file().read_text())[L.SETTING_KEY]
    assert Path(stored).is_absolute() and Path(stored) == Path.cwd() / "rel" / "lib"
    L.user_settings_file().write_text(json.dumps({L.SETTING_KEY: "rel/lib"}))
    with pytest.raises(IbisLibraryError, match="absolute") as e:
        L.library_folder()
    assert "si ibis library --set" in e.value.hint
    L.user_settings_file().write_text(json.dumps({L.SETTING_KEY: "~/Documents/Coppernicus/IBIS"}))
    assert L.library_folder().path == apart / "Documents" / "Coppernicus" / "IBIS"     # ~ expanded


def test_load_and_import_share_one_name_rule(tmp_path):
    """Review I M7 (ruling: one shared validator): what import refuses, the project loader refuses too:
    another extension, and a name over 255 bytes in UTF-8 (ext4's limit; a 67-character name of
    4-byte characters is 256 bytes, which a count of characters let through)."""
    wide = "\U0001F600" * 63 + ".ibs"
    assert len(wide) == 67 and len(wide.encode("utf-8")) == 256
    for name in ("notes.txt", wide):
        assert P.library_file_name_problem(name)
        with pytest.raises(IbisLibraryError):
            L.check_library_file_name(name, tmp_path)
        entry = {"name": "m", "ibis": {"library": name, "sha256": SHA_IBS}}
        with pytest.raises(ProjectError, match="file name"):
            Project.from_dict({"si": {"models": [entry]}})
    fits = "\U0001F600" * 62 + ".ibs"                     # 252 bytes
    assert P.library_file_name_problem(fits) is None
    L.check_library_file_name(fits)


def test_read_verified_returns_the_bytes_checked_against_the_sha256(tmp_path, src, monkeypatch):
    """Review I M8 (ruling): ``read_verified(ref, library)`` reads the library file once and returns
    those bytes only when they have the reference's sha256, so a consumer parses exactly the bytes it
    verified (no window between a check and a later read); a changed, missing or other-version file
    raises as resolve does; a file over the size bound is refused unread."""
    lib = tmp_path / "lib"
    S.import_ibis(str(src / IBS.name))
    ref = IbisFileRef(IBS.name, SHA_IBS)
    assert L.read_verified(ref, lib) == IBS.read_bytes()
    si = SiProject(models=[SiModel("m", ref)])
    assert L.resolve_si_models(si, lib)["m"].ibis_path == lib / SHA_IBS / IBS.name
    copy = lib / SHA_IBS / IBS.name
    copy.write_bytes(IBS.read_bytes() + b"| edited after resolve\n")     # changed after the resolve
    with pytest.raises(IbisLibraryError, match="changed since it was imported") as e:
        L.read_verified(ref, lib)
    assert "import" in e.value.hint
    with pytest.raises(IbisLibraryError, match="not in the IBIS library"):
        L.read_verified(IbisFileRef("other.ibs", SHA_IBS), lib)
    with pytest.raises(IbisLibraryError, match="another sha256"):
        L.read_verified(IbisFileRef(IBS.name, "0" * 64), lib)
    from coppernicus.engine.si.ibis.parser import MAX_FILE_BYTES
    assert L.MAX_READ_BYTES == MAX_FILE_BYTES                   # the reader's limit, kept in step
    monkeypatch.setattr(L, "MAX_READ_BYTES", 10)
    with pytest.raises(IbisLibraryError, match="larger than"):
        L.read_verified(ref, lib)


# ------------------------------------------------------------------------- resolve and corruption

def test_a_corrupted_copy_is_found_at_resolve_and_by_the_listing(tmp_path, src, si_row):
    """Gate: a library copy whose bytes no longer match its sha256 is an error at resolve; the
    listing marks it; importing the original again replaces it."""
    si_row("3.5-corrupted", case="sha256 mismatch")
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

def test_the_moved_functions_are_still_found_in_the_project_module(si_row):
    """The 1.7 names stay importable from coppernicus.project (tests/test_si_project.py uses them)."""
    si_row("3.5-reexports", case="1.7 names through project")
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

def test_the_cli_imports_and_lists(tmp_path, src, capsys, si_row):
    si_row("3.5-path-shown", case="si ibis list")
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
