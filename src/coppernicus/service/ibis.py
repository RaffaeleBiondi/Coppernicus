"""The user's IBIS library as documents (Task 3.5; spec D15, D17, A7): the one entry of the CLI
``coppernicus si ibis import|list``, the MCP tools ``si_ibis_import`` and ``si_ibis_list`` and,
later, the app's library window. The folder, the layout and the atomic copy are
:mod:`coppernicus.ibis_library`'s; this module reads the files with the IBIS parser
(``coppernicus.engine.si.ibis.parser``), which is why it sits in the service layer.

Functions, each returning JSON-serialisable data (a unit in every key name: ``size_bytes``) or
raising :class:`~coppernicus.service.errors.ServiceError` (``code``, ``message``, ``hint``):

* :func:`library_info`: the library folder, where it comes from (``library_source``: "environment"
  for COPPERNICUS_IBIS_LIBRARY, "setting", "default"), ``library_status`` ("ready" or "not created
  yet") and the settings file; nothing is created;
* :func:`set_library`: save the folder as the user setting (or remove it), then :func:`library_info`;
* :func:`import_ibis`: copy a .ibs (with the .pkg its [Package Model] names) or a .pkg file into the
  library, after the parser has read it: a file that does not parse is refused with the parser's
  error (file, line, code) and nothing is written. The result gives each file's ``status``
  ("imported", "already in the library": re-importing is a no-op, "replaced a changed copy"), its
  ``reference`` (``{library, sha256}``, what a project's ``si.models`` entry names) and, for a .ibs,
  ``project_models``: one ``si: models:`` entry per component to paste, checked by the project loader;
* :func:`list_ibis`: every file of the library with its name, sha256, size, components, models and
  package models, and ``intact`` (its bytes still have the sha256 it is filed under; False: changed
  since it was imported, which resolve refuses). A file that cannot be read is listed with its
  ``error``. Nothing is created.

The source file is read once (at most the parser's ``MAX_FILE_BYTES``); those bytes are parsed,
hashed and written, so what is stored is what was checked. Reading indexes the file (header,
components, model selectors and package models parsed, each [Model] located): the model tables are
parsed when a solve uses them.

The .pkg rule (A7: an external .pkg only next to the .ibs): a [Package Model] the .ibs does not
define itself is looked for in the .pkg files of the .ibs's own folder (not below it), the one with
the .ibs's name first, then by name, at most :data:`MAX_PKG_CANDIDATES` of them; the first that
defines it is imported with the .ibs (as ``engine.si.ibis.driver.find_package_model`` takes the first
index that defines a name), and the ``project_models`` entry of a component names the .pkg imported
for its package model. Only regular files are looked at (a symbolic link is never followed), and only
those whose first keyword, in their first :data:`PKG_HEADER_BYTES`, is [IBIS Ver] (IBIS 8.0 section
4: the first keyword of every IBIS file) are read whole: another .pkg (a macOS installer package) is
skipped unread, counted in one warning. Others that define the model too are named in a warning,
not imported; a .pkg there that cannot be read is skipped with a warning; a package model no .pkg
defines is a warning (import its .pkg file). The .ibs is imported in every case.

A file already in the library under a name differing only in case is referred to by the name on
disk (``ibis_library.store_file_bytes``), with a warning.

Error codes (stable): ``file_not_found`` (no such file), ``ibis_invalid`` (the parser refuses the
file, or it is over the size limit), ``ibis_library`` (the library cannot be used as asked: the folder
refused inside a project or repository, a file name Windows cannot hold, a write that failed, an
unreadable setting).
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from coppernicus import ibis_library as LIB
from coppernicus.engine.si.ibis.parser import MAX_FILE_BYTES, IbisIndex, IbisParseError, index_ibis_text
from coppernicus.project import IbisLibraryError, Project, ProjectError
from coppernicus.service import errors as E
from coppernicus.service.errors import ServiceError

IBIS_INVALID = "ibis_invalid"
IBIS_LIBRARY = "ibis_library"
#: .pkg files read next to a .ibs to find its package models (Coppernicus's own bound).
MAX_PKG_CANDIDATES = 32
#: Bytes read from the start of a .pkg file to find its first keyword before reading it whole (own).
PKG_HEADER_BYTES = 64 * 1024
#: A keyword at the start of a line, as the IBIS reader finds them (``[`` name ``]``).
_KEYWORD_LINE = re.compile(rb"^\[([^\]\r\n]{0,80})\]", re.M)
_NO_FOLLOW = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)


@contextlib.contextmanager
def _library_errors():
    try:
        yield
    except IbisLibraryError as e:
        raise ServiceError(IBIS_LIBRARY, e.message, e.hint) from None


def _folder_doc(folder: LIB.LibraryFolder) -> Dict[str, Any]:
    return {"library_folder": str(folder.path), "library_source": folder.source,
            "library_status": folder.status, "settings_file": str(LIB.user_settings_file())}


def _folder() -> LIB.LibraryFolder:
    with _library_errors():
        return LIB.library_folder()


def library_info() -> Dict[str, Any]:
    """The library folder, its source and status, and the settings file (nothing created)."""
    folder = _folder()
    return {**_folder_doc(folder), "warnings": list(folder.warnings)}


def set_library(folder: Optional[str]) -> Dict[str, Any]:
    """Save ``folder`` as the user's IBIS library folder (None: remove the setting, the default
    again), then :func:`library_info`. A folder inside a project is refused; it is not created."""
    with _library_errors():
        LIB.set_library_setting(folder)
    doc = library_info()
    if doc["library_source"] == "environment":
        doc["warnings"].append(f"{LIB.ENV_LIBRARY} is set: it wins over the setting")
    return doc


def _read(path: Path) -> bytes:
    """The file's bytes, at most the parser's limit (a larger file is refused unread)."""
    too_large = "an IBIS or .pkg file this large is not supported"
    try:
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise ServiceError(IBIS_INVALID, f"{path.name} is {size} bytes, over the IBIS reader's limit of "
                                             f"{MAX_FILE_BYTES}", too_large)
        with path.open("rb") as f:
            data = f.read(MAX_FILE_BYTES + 1)
    except OSError as e:
        raise ServiceError(E.FILE_NOT_FOUND, f"{path} cannot be read ({e.strerror or e})",
                           "check the file and its permissions") from None
    if len(data) > MAX_FILE_BYTES:
        raise ServiceError(IBIS_INVALID, f"{path.name} is over the IBIS reader's limit of {MAX_FILE_BYTES} "
                                         "bytes", too_large)
    return data


def _index(data: bytes, name: str) -> IbisIndex:
    try:
        return index_ibis_text(data, name)
    except IbisParseError as e:
        raise ServiceError(IBIS_INVALID, f"{name} is not a valid IBIS file: {e}",
                           "fix the file or ask its vendor for a valid one; nothing was imported") from None


def _kind(name: str) -> str:
    return "pkg" if name.lower().endswith(".pkg") else "ibs"


def _contents(index: IbisIndex) -> Dict[str, List[str]]:
    return {"components": [c.name for c in index.components], "models": list(index.models),
            "package_models": list(index.packages)}


def _starts_as_ibis(path: Path) -> bool:
    """Whether the first keyword in the first :data:`PKG_HEADER_BYTES` of ``path`` is [IBIS Ver]
    (spaces and underscores alike, any case, as the reader matches keywords); the file is opened
    without following a symbolic link where the OS can. False when it cannot be read."""
    try:
        fd = os.open(path, os.O_RDONLY | _NO_FOLLOW)
        with os.fdopen(fd, "rb") as f:
            head = f.read(PKG_HEADER_BYTES)
    except OSError:
        return False
    m = _KEYWORD_LINE.search(head)
    if m is None:
        return False
    return " ".join(m.group(1).decode("latin-1").replace("_", " ").lower().split()) == "ibis ver"


def _pkg_candidates(source: Path, warnings: List[str]) -> List[Path]:
    """The .pkg files next to ``source`` to read (module docstring): regular files, never a link, the
    one named like the .ibs first, then by name, whose first keyword is [IBIS Ver]; at most
    :data:`MAX_PKG_CANDIDATES`. What is passed over is counted in a warning, never named."""
    try:
        with os.scandir(source.parent) as entries:
            found = [Path(e.path) for e in entries if Path(e.name).suffix.lower() == ".pkg"
                     and not e.is_symlink() and e.is_file(follow_symlinks=False)]
    except OSError as e:
        warnings.append(f"the folder of {source.name} cannot be listed for its .pkg files ({e})")
        return []
    found.sort(key=lambda p: (p.stem.casefold() != source.stem.casefold(), p.name.casefold(), p.name))
    candidates, not_ibis, looked = [], 0, 0
    for path in found:
        if len(candidates) == MAX_PKG_CANDIDATES:
            break
        looked += 1
        if _starts_as_ibis(path):
            candidates.append(path)
        else:
            not_ibis += 1
    if not_ibis:
        warnings.append(f"{not_ibis} .pkg file{'s' if not_ibis > 1 else ''} next to {source.name} "
                        f"{'do' if not_ibis > 1 else 'does'} not begin with [IBIS Ver] (not an IBIS package "
                        "file: an installer package, for one) and "
                        f"{'were' if not_ibis > 1 else 'was'} not read")
    if looked < len(found):
        warnings.append(f"{len(found) - looked} more .pkg file(s) next to {source.name} were not looked at: "
                        f"at most {MAX_PKG_CANDIDATES} IBIS .pkg files are read for its package models")
    return candidates


def _package_files(source: Path, index: IbisIndex, library: Path,
                   warnings: List[str]) -> List[Tuple[str, bytes, IbisIndex, str, List[str]]]:
    """The .pkg files next to ``source`` that define the package models its components name and it
    does not define (module docstring), as (name, bytes, index, named_by, the package models it was
    chosen for)."""
    needed = list(dict.fromkeys(c.package_model_name for c in index.components
                                if c.package_model_name and c.package_model_name not in index.packages))
    if not needed:
        return []
    candidates = _pkg_candidates(source, warnings)
    chosen: Dict[str, Tuple[str, bytes, IbisIndex]] = {}      # package model -> its .pkg
    also: Dict[str, List[str]] = {}
    for path in candidates:
        try:
            data = _read(path)
            pkg = _index(data, path.name)
        except ServiceError as e:
            warnings.append(f"{path.name} next to {source.name} was not read for its package models: "
                            f"{e.message}")
            continue
        for model in needed:
            if model not in pkg.packages:
                continue
            if model in chosen:
                also.setdefault(model, []).append(path.name)
                continue
            try:
                LIB.check_library_file_name(path.name, library)
            except IbisLibraryError as e:
                warnings.append(f"{path.name} defines package model {model} but is not imported: "
                                f"{e.message}; {e.hint}")
                continue
            chosen[model] = (path.name, data, pkg)
    for model in needed:
        if model not in chosen:
            warnings.append(f"package model {model} ([Package Model] of {source.name}) is not defined in the "
                            ".ibs nor in a .pkg file next to it: import the .pkg file that defines it")
        elif model in also:
            warnings.append(f"package model {model} is also defined in {', '.join(also[model])} next to "
                            f"{source.name}: {chosen[model][0]} was imported (the one named like the .ibs "
                            "first, then by name); import another one yourself if it is the right one")
    out: Dict[str, Tuple[str, bytes, IbisIndex, List[str]]] = {}
    for model, (name, data, pkg) in chosen.items():
        out.setdefault(name, (name, data, pkg, []))[3].append(model)
    return [(name, data, pkg, f"[Package Model] {', '.join(models)} of {source.name}", models)
            for name, data, pkg, models in out.values()]


def _project_models(index: IbisIndex, ibs: LIB.StoredFile, pkgs: Dict[str, LIB.StoredFile],
                    warnings: List[str]) -> List[Dict[str, Any]]:
    """One ``si: models:`` entry per component of the imported .ibs (named like the component), its
    package model with the .pkg imported for it; checked by the project loader."""
    entries = []
    for c in index.components:
        entry: Dict[str, Any] = {"name": c.name, "ibis": {"library": ibs.name, "sha256": ibs.sha256},
                                 "component": c.name}
        model = c.package_model_name
        if model and model in pkgs:
            pkg = pkgs[model]
            entry["package"] = {"model": model, "pkg": {"library": pkg.name, "sha256": pkg.sha256}}
        elif model and model in index.packages:
            entry["package"] = {"model": model}
        entries.append(entry)
    if entries:
        try:
            Project.from_dict({"si": {"models": entries}})
        except ProjectError as e:
            warnings.append(f"no si models entries are suggested for {ibs.name}: {e} (write them by hand, "
                            "with the reference of each file)")
            return []
    return entries


def _file_doc(stored: LIB.StoredFile, index: IbisIndex, named_by: Optional[str]) -> Dict[str, Any]:
    return {"name": stored.name, "sha256": stored.sha256, "size_bytes": stored.size_bytes,
            "kind": _kind(stored.name), "status": stored.status, **_contents(index),
            "reference": {"library": stored.name, "sha256": stored.sha256}, "named_by": named_by}


def import_ibis(path) -> Dict[str, Any]:
    """Copy the .ibs or .pkg file at ``path`` into the user's IBIS library (module docstring); the
    library folder is made on this first need. Returns the folder, ``created_library_folder``, the
    ``files`` imported (the .ibs first), ``project_models`` and ``warnings``."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise ServiceError(E.FILE_NOT_FOUND, f"no file {source}", "give the path of a .ibs or .pkg file")
    folder = _folder()
    warnings = list(folder.warnings)
    with _library_errors():
        LIB.check_library_file_name(source.name, folder.path)
    data = _read(source)
    index = _index(data, source.name)
    packages = _package_files(source, index, folder.path, warnings) if _kind(source.name) == "ibs" else []
    with _library_errors():
        folder = LIB.ensure_library_folder(folder)
        stored = LIB.store_file_bytes(data, source.name, folder.path)
        stored_pkgs = [(LIB.store_file_bytes(d, name, folder.path), pkg, named_by, chosen_for)
                       for name, d, pkg, named_by, chosen_for in packages]
    for s in [stored, *(s for s, *_ in stored_pkgs)]:
        if s.requested_name:
            warnings.append(f"{s.requested_name} is in the IBIS library as {s.name} (names differing only "
                            "in case are one file on Windows and macOS): the reference uses "
                            f"{s.name}")
    files = [_file_doc(stored, index, None)]
    files += [_file_doc(s, pkg, named_by) for s, pkg, named_by, _ in stored_pkgs]
    by_model = {model: s for s, _, _, chosen_for in stored_pkgs for model in chosen_for}   # the choice made
    models = _project_models(index, stored, by_model, warnings) if _kind(source.name) == "ibs" else []
    return {**_folder_doc(folder), "created_library_folder": folder.created, "files": files,
            "project_models": models, "warnings": warnings}


def list_ibis() -> Dict[str, Any]:
    """Every file of the user's IBIS library (module docstring), with the folder; nothing created."""
    folder = _folder()
    warnings = list(folder.warnings)
    entries, other = LIB.library_entries(folder.path)
    files = []
    for entry in entries:
        row: Dict[str, Any] = {"name": entry.name, "sha256": entry.sha256, "size_bytes": entry.size_bytes,
                               "kind": _kind(entry.name)}
        try:
            data = _read(entry.path)
            row["intact"] = hashlib.sha256(data).hexdigest() == entry.sha256
            row.update(_contents(_index(data, entry.name)))
        except ServiceError as e:
            row.setdefault("intact", None)
            row.update({"components": [], "models": [], "package_models": [], "error": e.message})
        if row["intact"] is False:
            warnings.append(f"{entry.name} ({entry.sha256}) has changed since it was imported: a project "
                            "that uses it is refused; import it again from the original file")
        row["reference"] = {"library": entry.name, "sha256": entry.sha256}
        files.append(row)
    if other:
        warnings.append(f"{len(other)} entr{'y' if len(other) == 1 else 'ies'} of the library folder "
                        f"{'is' if len(other) == 1 else 'are'} not a library file (<sha256>/<name>) and "
                        f"{'was' if len(other) == 1 else 'were'} passed over: {', '.join(other[:10])}"
                        + (" ..." if len(other) > 10 else ""))
    return {**_folder_doc(folder), "files": files, "warnings": warnings}
