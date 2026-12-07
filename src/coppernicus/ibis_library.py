"""The user's IBIS library (spec D15, D17, D12, A7; Task 3.5): where it is, how a file is stored in
it, and how a project's ``si.models`` find their files there.

What it is: a folder of the user's own, outside every project and repository, holding each imported
IBIS (.ibs) or package (.pkg) file as ``<library>/<sha256>/<file name>`` (D15). A project names a file
by its name and the sha256 of its bytes, never by a path, so moving or deleting the original never
breaks a project and vendor files never land in a board repository (D12). Nothing is re-resolved:
a file missing from the library, held only with another sha256, or changed since it was imported
is an error whose hint says to import it (:func:`resolve_si_models`).

Where it is (:func:`library_folder`), the first that is set:

1. the environment variable ``COPPERNICUS_IBIS_LIBRARY`` (tests and CI; it wins over the setting);
2. the user setting ``ibis_library`` in Coppernicus's per-user settings file
   (:func:`user_settings_file`: ``~/Library/Application Support/Coppernicus/settings.json`` on
   macOS, ``%APPDATA%\\Coppernicus\\settings.json`` on Windows, ``$XDG_CONFIG_HOME/coppernicus/
   settings.json`` (``~/.config``) on Linux; inside ``COPPERNICUS_SETTINGS_DIR`` when that is set,
   as the app's own settings are). A plain JSON file rather than the app's QSettings: the CLI and
   the MCP server read it without Qt, and QSettings keeps a per-process file under
   ``COPPERNICUS_SETTINGS_DIR``. Set with ``coppernicus si ibis library --set FOLDER`` (a relative
   folder is made absolute then), removed with ``--reset``; a value that is not an absolute folder
   (after ``~`` is expanded) is refused, never taken relative to the current folder;
3. the default, ``Coppernicus/IBIS`` in the user's Documents folder (D17;
   :func:`documents_folder`): on macOS ``~/Documents``; on Windows the Known Folder API's
   FOLDERID_Documents (``SHGetKnownFolderPath``, so a redirected or cloud-synced Documents is
   followed), ``~/Documents`` only when that lookup fails; on Linux and other systems
   ``XDG_DOCUMENTS_DIR`` of ``user-dirs.dirs`` (freedesktop.org xdg-user-dirs: ``"$HOME/yyy"`` or
   ``"/yyy"``, shell-escaped), ``~/Documents`` otherwise.

The folder is refused (:class:`~coppernicus.project.IbisLibraryError` with a hint) when a
Coppernicus project file (``*.coppernicus.yml``) is in it or in one of its ancestors, or when it is
inside the analysed project's folder or that project's Git repository; inside another Git
repository it is used with a warning (Step D coordinator notes). "Inside" compares folders by
identity (device and inode of each existing ancestor), so another spelling of the same folder (its
case on a case-insensitive file system, a macOS firmlink such as ``/System/Volumes/Data/...``, a
symbolic link) is still inside; a folder not created yet is compared by its spelling, case-folded on
a case-insensitive volume. Nothing is created by reading:
the folder is made on first need (an import, or a resolve of a project with models;
:func:`ensure_library_folder`), and every result says where it is.

Storing (:func:`store_file_bytes`): the bytes are written to a temporary file in the target folder
and moved over the final name with ``os.replace`` (atomic on one file system: a reader sees the old
file or the new one, never a part; two imports of one file at once both write the same bytes).
A copy already there with the right sha256 is left alone (re-importing is a no-op); one whose bytes
changed is replaced. A copy whose name differs only in case (or Unicode normalisation) is the same
file on Windows and macOS, so on every OS the import refers to that name on disk and says so.
Windows refuses ``os.replace`` onto a file another process holds open: the move is retried a few
times (:data:`REPLACE_TRIES`), then an error says to close that program.

File names (:func:`check_library_file_name`) follow the Windows rules on every OS, so a library can
move between machines: the project's rule, shared by the loader and the import
(:func:`coppernicus.project.library_file_name_problem`: a bare portable name, a .ibs or .pkg
extension, at most 255 bytes in UTF-8), and the stored file's path (and its temporary's) within
Windows' 259-character MAX_PATH.

Reading (:func:`read_verified`): a consumer that parses a library file reads it once, through
``read_verified(ref, library)``, which returns those bytes only when they have the reference's
sha256 (so what is parsed is what was checked: no window between a check and a later read).

This module reads and copies files only; it parses nothing (``coppernicus.service.ibis`` validates
a file with the IBIS parser before storing it), and it imports neither the engine nor KiPI (spec A1),
so ``coppernicus.project`` re-exports its 1.7 names (:func:`resolve_si_models`,
:func:`ibis_library_file`, :func:`file_sha256`, :class:`ResolvedSiModel`) without loading either.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import platform
import re
import sys
import tempfile
import time
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from coppernicus.project import (  # noqa: F401 - LIBRARY_SUFFIXES and MAX_NAME_BYTES re-exported
    LIBRARY_SUFFIXES,
    MAX_NAME_BYTES,
    IbisFileRef,
    IbisLibraryError,
    Project,
    ProjectError,
    SiModel,
    SiProject,
    library_file_name_problem,
)

#: Environment variable: the library folder, over the setting and the default (tests, CI).
ENV_LIBRARY = "COPPERNICUS_IBIS_LIBRARY"
#: The app's settings folder variable (``coppernicus.app.SETTINGS_DIR_ENV``; not imported from there,
#: which would set Qt's API variable): with it set, the settings file lives in that folder.
SETTINGS_DIR_ENV = "COPPERNICUS_SETTINGS_DIR"
SETTINGS_FILE_NAME = "settings.json"
#: The settings file's key for the library folder (an absolute path).
SETTING_KEY = "ibis_library"
#: The default library, inside the Documents folder (D17).
DEFAULT_SUBFOLDERS = ("Coppernicus", "IBIS")
#: Windows' MAX_PATH (260) less the terminating NUL.
MAX_PATH_CHARS = 259
#: The largest library file :func:`read_verified` reads (the IBIS reader's own limit,
#: ``engine.si.ibis.parser.MAX_FILE_BYTES``, not imported here: this module loads no engine).
MAX_READ_BYTES = 64 * 1024 * 1024
#: A project file (``*.coppernicus.yml``): a folder holding one, or under one, is a project's.
PROJECT_SUFFIX = ".coppernicus.yml"
#: The temporary file an import writes before its atomic move (mkstemp adds 8 characters).
TEMP_PREFIX, TEMP_SUFFIX = ".import-", ".tmp"
_TEMP_NAME_CHARS = len(TEMP_PREFIX) + 8 + len(TEMP_SUFFIX)
#: os.replace attempts onto a file held open (Windows), the first wait, doubled each time (~1.5 s).
REPLACE_TRIES = 6
REPLACE_FIRST_WAIT_S = 0.05
#: KNOWNFOLDERID FOLDERID_Documents (Microsoft, "KNOWNFOLDERID").
FOLDERID_DOCUMENTS = "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_USER_DIRS_MAX_BYTES = 64 * 1024
_USER_DIRS_LINE = re.compile(r'^\s*XDG_DOCUMENTS_DIR\s*=\s*"((?:[^"\\]|\\.)*)"\s*$')
# Seams for the tests: the move and the wait between its attempts.
_os_replace = os.replace
_sleep = time.sleep


# ------------------------------------------------------------------------------ the Documents folder

def _known_folder_documents() -> Optional[str]:
    """The Documents folder from the Windows Known Folder API (``SHGetKnownFolderPath`` with
    FOLDERID_Documents, default flags), which follows a redirected or cloud-synced Documents; None
    on any other OS or when the call fails (the caller then takes ``~/Documents``). ctypes is
    loaded only here, only on Windows."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import uuid
        shell32 = ctypes.WinDLL("shell32")
        ole32 = ctypes.WinDLL("ole32")
        get_path = shell32.SHGetKnownFolderPath
        get_path.argtypes = [ctypes.c_char_p, ctypes.c_uint32, ctypes.c_void_p,
                             ctypes.POINTER(ctypes.c_void_p)]
        get_path.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole32.CoTaskMemFree.restype = None
        found = ctypes.c_void_p()
        status = get_path(uuid.UUID(FOLDERID_DOCUMENTS).bytes_le, 0, None, ctypes.byref(found))
        try:
            return ctypes.wstring_at(found.value) if status == 0 and found.value else None
        finally:
            if found.value:
                ole32.CoTaskMemFree(found)
    except (OSError, AttributeError, ValueError):
        return None


def _xdg_documents(env: Mapping[str, str], home: Path) -> Optional[Path]:
    """``XDG_DOCUMENTS_DIR`` from ``user-dirs.dirs`` in ``$XDG_CONFIG_HOME`` (``~/.config`` when
    unset or relative): ``"$HOME/yyy"`` (``"$HOME/"``: the home itself, xdg-user-dirs' way of
    turning the folder off) or an absolute ``"/yyy"``, backslash escapes undone; the last such line
    wins, as the shell that sources the file would have it. None: no file, or no line of a form
    the specification allows."""
    config = env.get("XDG_CONFIG_HOME") or ""
    base = Path(config) if config and Path(config).is_absolute() else home / ".config"
    try:
        with open(base / "user-dirs.dirs", "rb") as f:
            text = f.read(_USER_DIRS_MAX_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return None
    found = None
    for line in text.splitlines():
        m = _USER_DIRS_LINE.match(line)
        if not m:
            continue
        value = re.sub(r"\\(.)", r"\1", m.group(1))
        if value == "$HOME" or value.startswith("$HOME/"):
            found = home.joinpath(*[p for p in value[len("$HOME"):].split("/") if p])
        elif value.startswith("/"):
            found = Path(value)
    return found


def documents_folder(system: Optional[str] = None, env: Optional[Mapping[str, str]] = None,
                     home: Optional[Path] = None) -> Path:
    """The user's Documents folder on ``system`` (``platform.system()``: "Darwin", "Windows",
    "Linux"...; default this one), with ``env`` (default ``os.environ``) and ``home`` (default
    ``Path.home()``): see the module docstring. Only computed: nothing is read under it."""
    system = system or platform.system()
    env = os.environ if env is None else env
    home = Path.home() if home is None else Path(home)
    if system == "Windows":
        found = _known_folder_documents()
        return Path(found) if found else home / "Documents"
    if system == "Darwin":
        return home / "Documents"
    return _xdg_documents(env, home) or home / "Documents"


def default_library_folder(system: Optional[str] = None, env: Optional[Mapping[str, str]] = None,
                           home: Optional[Path] = None) -> Path:
    """``Coppernicus/IBIS`` in :func:`documents_folder` (D17)."""
    return documents_folder(system, env, home).joinpath(*DEFAULT_SUBFOLDERS)


# --------------------------------------------------------------------------------- the user setting

def user_settings_file(env: Optional[Mapping[str, str]] = None, system: Optional[str] = None,
                       home: Optional[Path] = None) -> Path:
    """Coppernicus's per-user settings file (module docstring), not created here."""
    env = os.environ if env is None else env
    system = system or platform.system()
    home = Path.home() if home is None else Path(home)
    if env.get(SETTINGS_DIR_ENV):
        return Path(env[SETTINGS_DIR_ENV]) / SETTINGS_FILE_NAME
    if system == "Windows":
        base = Path(env["APPDATA"]) if env.get("APPDATA") else home / "AppData" / "Roaming"
        return base / "Coppernicus" / SETTINGS_FILE_NAME
    if system == "Darwin":
        return home / "Library" / "Application Support" / "Coppernicus" / SETTINGS_FILE_NAME
    config = env.get("XDG_CONFIG_HOME") or ""
    base = Path(config) if config and Path(config).is_absolute() else home / ".config"
    return base / "coppernicus" / SETTINGS_FILE_NAME


_SET_COMMAND = "`coppernicus si ibis library --set FOLDER`"
_RESET_COMMAND = "`coppernicus si ibis library --reset`"
_SETTING_HINT = f"set it with {_SET_COMMAND}, or remove it with {_RESET_COMMAND}"


def _read_settings(path: Path) -> Dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as e:
        raise IbisLibraryError(f"the Coppernicus settings file {path} cannot be read ({e})",
                               "check the file and its permissions, or delete it") from None
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError as e:
        raise IbisLibraryError(f"the Coppernicus settings file {path} is not valid JSON ({e})",
                               "fix it, or delete it (the settings go back to their defaults)") from None
    if not isinstance(data, dict):
        raise IbisLibraryError(f"the Coppernicus settings file {path} does not hold a JSON object",
                               "fix it, or delete it (the settings go back to their defaults)")
    return data


def _write_settings(path: Path, data: Dict[str, Any]) -> None:
    """Write the settings atomically (a temporary file in the same folder, then os.replace)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings-", suffix=TEMP_SUFFIX)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, sort_keys=True, ensure_ascii=False)
                f.write("\n")
            os.replace(tmp, path)
        except BaseException:
            _remove_quietly(tmp)
            raise
    except OSError as e:
        raise IbisLibraryError(f"the Coppernicus settings file {path} cannot be written ({e})",
                               "check the permissions of its folder") from None


def library_setting(settings_file: Optional[Path] = None) -> Optional[Path]:
    """The library folder the user set (``ibis_library`` in :func:`user_settings_file`), or None. A
    value that is not an absolute folder once ``~`` is expanded (a setting written by hand) is
    refused: it would follow the current folder (:func:`set_library_setting` stores it absolute)."""
    path = settings_file or user_settings_file()
    value = _read_settings(path).get(SETTING_KEY)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise IbisLibraryError(f"the IBIS library setting in {path} is not a folder ({value!r})",
                               _SETTING_HINT)
    folder = Path(value).expanduser()
    if not folder.is_absolute():
        raise IbisLibraryError(f"the IBIS library setting in {path} is not an absolute folder ({value!r}): "
                               "it would depend on the current folder", _SETTING_HINT)
    return folder


def set_library_setting(folder: Union[str, Path, None], settings_file: Optional[Path] = None) -> List[str]:
    """Save ``folder`` (made absolute) as the user's library folder, or remove the setting with
    None (the default folder again). The folder is checked as :func:`check_library_folder` does
    (refused inside a project; the warnings are returned) and not created. Other keys of the
    settings file are kept."""
    path = settings_file or user_settings_file()
    data = _read_settings(path)
    warnings: List[str] = []
    if folder is None:
        data.pop(SETTING_KEY, None)
    else:
        if not str(folder).strip():
            raise IbisLibraryError("no folder given for the IBIS library", _SETTING_HINT)
        target = _absolute(folder)
        if target.exists() and not target.is_dir():
            raise IbisLibraryError(f"{target} is a file, not a folder", "give a folder for the IBIS library")
        warnings = check_library_folder(target, source="setting")
        data[SETTING_KEY] = str(target)
    _write_settings(path, data)
    return warnings


# ------------------------------------------------------------------------------------ the folder

@dataclass(frozen=True)
class LibraryFolder:
    """The library folder and where it comes from: ``source`` "environment"
    (COPPERNICUS_IBIS_LIBRARY), "setting" or "default"; ``exists`` when it was looked at;
    ``created`` when :func:`ensure_library_folder` made it; ``warnings`` (an enclosing Git
    repository)."""
    path: Path
    source: str
    exists: bool
    warnings: Tuple[str, ...] = ()
    created: bool = False

    @property
    def status(self) -> str:
        """"ready", or "not created yet" (it is made on first need)."""
        return "ready" if self.exists else "not created yet"


def _absolute(folder: Union[str, Path]) -> Path:
    return Path(os.path.abspath(Path(folder).expanduser()))


def _real(folder: Union[str, Path]) -> Path:
    """The folder's absolute path with symbolic links resolved where it exists (macOS /var...)."""
    return _absolute(folder).resolve(strict=False)


def _identity(folder: Path) -> Optional[Tuple[int, int]]:
    """(device, inode) of an existing folder, None when it cannot be looked at."""
    try:
        st = folder.stat()
    except OSError:
        return None
    return st.st_dev, st.st_ino


def _case_insensitive(path: Path) -> bool:
    """Whether the volume of ``path`` (its nearest existing ancestor with a letter in its name) tells
    no case apart: that ancestor spelled in the other case is the same folder."""
    for d in (path, *path.parents):
        if d.name != d.name.swapcase() and d.exists():
            other = d.with_name(d.name.swapcase())
            try:
                return other.exists() and os.path.samefile(d, other)
            except OSError:
                return False
    return False


def _spelling(path: Path, fold: bool) -> Path:
    text = unicodedata.normalize("NFC", os.path.normcase(str(path)))
    return Path(text.casefold() if fold else text)


def _inside(child: Path, parent: Path) -> bool:
    """Whether ``child`` is ``parent`` or below it. Where ``parent`` exists the folders are compared
    by identity: some existing ancestor of ``child`` (``child`` included) has the device and inode of
    ``parent``, whatever its spelling (case, firmlink, link). Otherwise by spelling (normcase, NFC),
    case-folded when the volume tells no case apart."""
    target = _identity(parent)
    if target is not None:
        return any(_identity(d) == target for d in (child, *child.parents))
    fold = _case_insensitive(parent)
    c, p = _spelling(child, fold), _spelling(parent, fold)
    return c == p or p in c.parents


def _project_file_in(folder: Path) -> Optional[Path]:
    """A Coppernicus project file directly in ``folder``, or None (an unreadable folder: None)."""
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name.lower().endswith(PROJECT_SUFFIX) and entry.is_file():
                    return folder / entry.name
    except OSError:
        return None
    return None


def _repository_of(folder: Path) -> Optional[Path]:
    """The nearest of ``folder`` and its ancestors holding ``.git`` (a folder, or a file in a
    worktree or submodule), or None."""
    return next((d for d in (folder, *folder.parents) if (d / ".git").exists()), None)


def _refusal_hint(source: str) -> str:
    if source == "environment":
        return f"set {ENV_LIBRARY} to a folder outside every project and repository"
    if source == "setting":
        return (f"choose a folder outside every project and repository with {_SET_COMMAND}, or go back to "
                f"the default with {_RESET_COMMAND}")
    return f"choose an IBIS library folder outside every project and repository with {_SET_COMMAND}"


def check_library_folder(folder: Union[str, Path], *, project_dir: Union[str, Path, None] = None,
                         source: str = "") -> List[str]:
    """Check that ``folder`` may hold the IBIS library: raise :class:`IbisLibraryError` with a hint
    when a project file (``*.coppernicus.yml``) is in it or in an ancestor, or when it is inside
    ``project_dir`` (the analysed project's folder) or that folder's Git repository; return the
    warnings (an ancestor Git repository other than the analysed project's: vendor files must
    never be committed). ``source`` ("environment", "setting", "default") chooses the hint."""
    real = _real(folder)
    shown = _absolute(folder)
    hint = _refusal_hint(source)

    def refuse(why: str) -> IbisLibraryError:
        return IbisLibraryError(f"the IBIS library folder {shown} is {why}: vendor IBIS files never go "
                                "into a board project or its repository (D12, D15)", hint)
    if project_dir is not None:
        project = _real(project_dir)
        if _inside(real, project):
            raise refuse(f"inside the project folder {project}")
        repository = _repository_of(project)
        if repository is not None and _inside(real, repository):
            raise refuse(f"inside the project's repository {repository}")
    repository = None
    for d in (real, *real.parents):
        found = _project_file_in(d)
        if found is not None:
            raise refuse(f"in a Coppernicus project's folder (the project file {found})")
        if repository is None and (d / ".git").exists():
            repository = d
    if repository is None:
        return []
    return [f"the IBIS library folder {shown} is inside the Git repository {repository}: vendor IBIS "
            "files must never be committed; make sure that repository ignores the folder, or choose a "
            "folder outside every repository"]


def library_folder(*, project_dir: Union[str, Path, None] = None, env: Optional[Mapping[str, str]] = None,
                   system: Optional[str] = None, home: Optional[Path] = None,
                   settings_file: Optional[Path] = None) -> LibraryFolder:
    """The library folder (environment variable, else the setting, else the default; module
    docstring), checked by :func:`check_library_folder` (``project_dir``: the analysed project's
    folder, when there is one). Nothing is created."""
    env = os.environ if env is None else env
    raw = (env.get(ENV_LIBRARY) or "").strip()
    if raw:
        path, source = _absolute(raw), "environment"
    else:
        setting = library_setting(settings_file or user_settings_file(env, system, home))
        if setting is not None:
            path, source = _absolute(setting), "setting"
        else:
            path, source = default_library_folder(system, env, home), "default"
    warnings = check_library_folder(path, project_dir=project_dir, source=source)
    return LibraryFolder(path, source, path.is_dir(), tuple(warnings))


def ensure_library_folder(folder: LibraryFolder) -> LibraryFolder:
    """The folder, made now (with its parents) if it is not there yet: ``created`` says so. A
    folder already there, or made meanwhile by another import, is left as it is (nothing in it is
    touched); a file there is refused."""
    path = folder.path
    if path.is_dir():
        return replace(folder, exists=True, created=False)
    try:
        path.mkdir(parents=True)
    except FileExistsError as e:
        if path.is_dir():               # made meanwhile by another import (two at once): use it
            return replace(folder, exists=True, created=False)
        if path.exists():
            raise IbisLibraryError(f"the IBIS library folder {path} is a file, not a folder",
                                   _refusal_hint(folder.source)) from None
        error = e
    except OSError as e:
        error = e
    else:
        return replace(folder, exists=True, created=True)
    raise IbisLibraryError(f"the IBIS library folder {path} cannot be created ({error})",
                           "check the permissions of its parent folder, or choose another folder: "
                           f"{_SET_COMMAND}")


# ------------------------------------------------------------------------------------ the files

def ibis_library_file(library, ref: IbisFileRef) -> Path:
    """Where the IBIS library folder ``library`` holds the file ``ref``: ``<library>/<sha256>/<name>``
    (D15)."""
    return Path(library) / ref.sha256 / ref.library


def file_sha256(path) -> str:
    """The sha256 of a file's bytes, lower-case hex."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_library_file_name(name: str, library: Union[str, Path, None] = None) -> None:
    """Raise :class:`IbisLibraryError` with a hint when ``name`` cannot be a file of the library
    (module docstring: the project's rule, shared with the loader, which includes the extension and
    the length in bytes; with ``library``, the stored file's path and its temporary's within
    Windows' MAX_PATH). Checked on every OS."""
    problem = library_file_name_problem(name)
    hint = ("rename the file and import it again: a library file name must be valid on Windows, macOS "
            "and Linux (e.g. fpga.ibs)")
    if problem is not None and problem.startswith("is not a .ibs or .pkg file"):
        hint = ("import the .ibs file (its .pkg comes with it), or a .pkg file; rename the file if its "
                "extension is wrong")
    if problem is None and library is not None:
        folder = _absolute(library) / ("0" * 64)
        longest = len(str(folder)) + 1 + max(len(name), _TEMP_NAME_CHARS)
        if longest > MAX_PATH_CHARS:
            problem = (f"would be stored at a path of {longest} characters, over Windows' limit of "
                       f"{MAX_PATH_CHARS}")
            hint = (f"choose an IBIS library folder with a shorter path ({_SET_COMMAND}), or rename the "
                    "file shorter")
    if problem:
        raise IbisLibraryError(f"{name!r} cannot be a file of the IBIS library: it {problem}", hint)


@dataclass(frozen=True)
class StoredFile:
    """A file put into the library: ``status`` "imported", "already in the library" (the same
    bytes were there: nothing written) or "replaced a changed copy". ``name`` is the name on disk;
    ``requested_name`` the name asked for when it differs from that only in case or Unicode
    normalisation (a copy already there under the other spelling, which ``name`` refers to), else
    ""."""
    name: str
    sha256: str
    size_bytes: int
    path: Path
    status: str
    requested_name: str = ""


def _name_key(name: str) -> str:
    """A name as a case- and normalisation-insensitive file system sees it (APFS's default, NTFS)."""
    return unicodedata.normalize("NFC", name).casefold()


def _stored_spelling(folder: Path, name: str) -> Optional[str]:
    """The name of the entry of ``folder`` that is ``name`` up to case and normalisation, or None."""
    key = _name_key(name)
    try:
        with os.scandir(folder) as entries:
            found = [e.name for e in entries if _name_key(e.name) == key]
    except OSError:
        return None
    return name if name in found else (sorted(found)[0] if found else None)


def _remove_quietly(path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _move_into_place(tmp: str, target: Path) -> None:
    """os.replace, retried while it is refused (a file held open on Windows), then an error."""
    wait = REPLACE_FIRST_WAIT_S
    for attempt in range(REPLACE_TRIES):
        try:
            _os_replace(tmp, target)
            return
        except PermissionError as e:
            if attempt == REPLACE_TRIES - 1:
                raise IbisLibraryError(f"{target} in the IBIS library cannot be replaced ({e})",
                                       "another program may hold it open (an editor, a simulator, another "
                                       "Coppernicus): close it and import the file again") from None
            _sleep(wait)
            wait *= 2


def store_file_bytes(data: bytes, name: str, library: Union[str, Path]) -> StoredFile:
    """Put ``data`` into the library folder ``library`` (which must exist) as
    ``<library>/<sha256>/<name>``: a temporary file in that folder, then an atomic move; nothing
    written when the same bytes are there already. The name is checked first
    (:func:`check_library_file_name`). The caller validates the content."""
    check_library_file_name(name, library)
    sha = hashlib.sha256(data).hexdigest()
    folder = Path(library) / sha
    requested = ""
    on_disk = _stored_spelling(folder, name)
    if on_disk is not None and on_disk != name:   # one file on Windows and macOS: keep the one there
        requested, name = name, on_disk
    target = folder / name
    status = "imported"
    if target.is_file():
        try:
            same = file_sha256(target) == sha
        except OSError:
            same = False
        if same:
            return StoredFile(name, sha, len(data), target, "already in the library", requested)
        status = "replaced a changed copy"
    try:
        folder.mkdir(exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=TEMP_PREFIX, suffix=TEMP_SUFFIX)
    except OSError as e:
        raise IbisLibraryError(f"{name} cannot be written into the IBIS library folder {library} ({e})",
                               "check the permissions of the library folder") from None
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _move_into_place(tmp, target)
    except OSError as e:
        _remove_quietly(tmp)
        raise IbisLibraryError(f"{name} cannot be written into the IBIS library folder {library} ({e})",
                               "check the free space and the permissions of the library folder") from None
    except BaseException:
        _remove_quietly(tmp)
        raise
    return StoredFile(name, sha, len(data), target, status, requested)


@dataclass(frozen=True)
class LibraryEntry:
    """A file of the library as laid out: its name, the sha256 its folder is named by (not checked
    here), its size and path."""
    name: str
    sha256: str
    size_bytes: int
    path: Path


def library_entries(library: Union[str, Path]) -> Tuple[List[LibraryEntry], List[str]]:
    """The files of the library folder (``<sha256>/<name>``), by name then sha256, and what else is
    there (names relative to the folder; hidden entries, a crashed import's temporary files among
    them, are passed over without a word). A folder that is not there: nothing. Reads no file."""
    root = Path(library)
    if not root.is_dir():
        return [], []
    entries: List[LibraryEntry] = []
    other: List[str] = []
    for sub in sorted(root.iterdir()):
        if sub.name.startswith("."):
            continue
        if not (sub.is_dir() and _SHA256.match(sub.name)):
            other.append(sub.name)
            continue
        for f in sorted(sub.iterdir()):
            if f.name.startswith("."):
                continue
            if f.is_file():
                entries.append(LibraryEntry(f.name, sub.name, f.stat().st_size, f))
            else:
                other.append(f"{sub.name}/{f.name}")
    entries.sort(key=lambda e: (e.name.casefold(), e.name, e.sha256))
    return entries, other


# -------------------------------------------------------------------------- a project's models

@dataclass(frozen=True)
class ResolvedSiModel:
    """An ``si.models`` entry with its files found in the IBIS library: ``ibis_path`` and, when
    it names a .pkg file, ``pkg_path``."""
    model: SiModel
    ibis_path: Path
    pkg_path: Optional[Path] = None


def _unreadable(owner: str, ref: IbisFileRef, e: OSError) -> IbisLibraryError:
    return IbisLibraryError(f"{owner}{ref.library} in the IBIS library cannot be read ({e})",
                            "check the file's permissions in the IBIS library folder")


def _changed(owner: str, ref: IbisFileRef, got: str) -> IbisLibraryError:
    return IbisLibraryError(f"{owner}{ref.library} in the IBIS library has changed since it was imported "
                            f"(its sha256 is now {got}, not {ref.sha256})",
                            f"import {ref.library} again from the file the project was made with")


def _missing(library, ref: IbisFileRef, owner: str, model: str) -> IbisLibraryError:
    """The error for a ``ref`` that is not at its place: held only with another sha256, or absent."""
    others = sorted(p.parent.name for p in Path(library).glob(f"*/{glob.escape(ref.library)}")
                    if p.is_file())
    if others:
        choose = f"the library's version for model {model}" if model else "the library's version"
        return IbisLibraryError(
            f"{owner}the IBIS library has {ref.library} only with another sha256 "
            f"({', '.join(others)}), not the one this project was made with ({ref.sha256})",
            f"import that version of {ref.library}, or choose {choose} (nothing is re-resolved silently)")
    return IbisLibraryError(f"{owner}{ref.library} (sha256 {ref.sha256}) is not in the IBIS library",
                            f"import {ref.library} into the IBIS library")


def _library_path(library, model: SiModel, ref: IbisFileRef) -> Path:
    """The library file of ``ref`` (:func:`ibis_library_file`), checked: it is there with that
    sha256. Raises :class:`IbisLibraryError` with a hint otherwise."""
    owner = f"si model {model.name}: "
    path = ibis_library_file(library, ref)
    if path.is_file():
        try:
            got = file_sha256(path)
        except OSError as e:
            raise _unreadable(owner, ref, e) from None
        if got != ref.sha256:
            raise _changed(owner, ref, got)
        return path
    raise _missing(library, ref, owner, model.name)


def read_verified(ref: IbisFileRef, library, *, owner: str = "") -> bytes:
    """The bytes of the library file ``ref`` (``<library>/<sha256>/<name>``), read once and returned
    only when they have ``ref.sha256``: a consumer parses exactly the bytes checked (no window between
    a check and a later read; Step D review I M8). Raises :class:`IbisLibraryError` with a hint, as
    :func:`resolve_si_models` does, when the file is missing, held only with another sha256, changed
    since it was imported or unreadable, and when it is larger than :data:`MAX_READ_BYTES` (refused
    unread). ``owner`` prefixes the messages (e.g. "si model fpga")."""
    prefix = f"{owner}: " if owner else ""
    path = ibis_library_file(library, ref)
    if not path.is_file():
        raise _missing(library, ref, prefix, "")
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            if size > MAX_READ_BYTES:
                raise IbisLibraryError(f"{prefix}{ref.library} in the IBIS library is {size} bytes, larger "
                                       f"than the {MAX_READ_BYTES} bytes an IBIS file may be",
                                       f"import {ref.library} again from the file the project was made with")
            data = f.read(MAX_READ_BYTES + 1)
    except OSError as e:
        raise _unreadable(prefix, ref, e) from None
    got = hashlib.sha256(data).hexdigest()
    if got != ref.sha256:
        raise _changed(prefix, ref, got)
    return data


def _models_to_resolve(si: SiProject, names: Optional[Sequence[str]]) -> List[SiModel]:
    if names is None:
        return list(si.models)
    unknown = [n for n in names if si.model(n) is None]
    if unknown:
        raise ProjectError(f"no si model {', '.join(unknown)} (si models: "
                           f"{', '.join(m.name for m in si.models) or 'none'})")
    return [si.model(n) for n in dict.fromkeys(names)]


def resolve_si_models(project: Union[Project, SiProject], library,
                      names: Optional[Sequence[str]] = None) -> Dict[str, ResolvedSiModel]:
    """The files of the project's ``si.models`` (only those named in ``names``, if given) in the
    IBIS library folder ``library`` (D15), by model name; called before any SI use (loading a
    project checks only the form of its entries, so it loads without the library). Each file
    must be at :func:`ibis_library_file` with the sha256 the project gives: a file missing, held
    only with another sha256, or changed since it was imported raises
    :class:`IbisLibraryError` with a hint; nothing is re-resolved. Models to resolve and no
    ``library`` (None), or no folder there: an error too. No models to resolve: {}, nothing read.
    A name that is no ``si.models`` entry raises :class:`ProjectError`. The folder is the caller's
    (no refusal rule, nothing created): :func:`resolve_project_models` resolves the user's own."""
    si = project.si if isinstance(project, Project) else project
    models = _models_to_resolve(si, names)
    if not models:
        return {}
    if library is None:
        raise IbisLibraryError(
            f"si models {', '.join(m.name for m in models)} reference files of the IBIS library, "
            "but no IBIS library folder was given: they cannot be resolved",
            "give the IBIS library folder the files were imported into")
    if not Path(library).is_dir():
        raise IbisLibraryError(f"there is no IBIS library folder at {library}",
                               "give the folder the IBIS files were imported into (is its name right?)")
    return {m.name: ResolvedSiModel(m, _library_path(library, m, m.ibis), None if m.package_pkg is None
                                    else _library_path(library, m, m.package_pkg))
            for m in models}


@dataclass(frozen=True)
class ResolvedLibraryModels:
    """:func:`resolve_project_models`' result: the files by model name, and the library folder used
    (None when no model needed one; ``created`` when this call made it, ``warnings`` to show)."""
    models: Dict[str, ResolvedSiModel]
    library: Optional[LibraryFolder]


def resolve_project_models(project: Union[Project, SiProject], names: Optional[Sequence[str]] = None, *,
                           project_dir: Union[str, Path, None] = None) -> ResolvedLibraryModels:
    """:func:`resolve_si_models` in the user's library (:func:`library_folder`, checked against the
    analysed project: ``project_dir``, by default the folder of the project's file when it has one),
    the folder made on this first need when it is not there yet. With no model to resolve nothing
    is looked at. An error names the library folder, so the user knows where it is."""
    si = project.si if isinstance(project, Project) else project
    if not _models_to_resolve(si, names):
        return ResolvedLibraryModels({}, None)
    if project_dir is None and isinstance(project, Project) and project.path is not None:
        project_dir = Path(project.path).parent
    folder = ensure_library_folder(library_folder(project_dir=project_dir))
    try:
        return ResolvedLibraryModels(resolve_si_models(si, folder.path, names), folder)
    except IbisLibraryError as e:
        raise IbisLibraryError(f"{e.message} (the IBIS library folder is {folder.path})", e.hint) from None
