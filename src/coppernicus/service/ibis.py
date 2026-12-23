"""The user's IBIS library as documents (Task 3.5; spec D15, D17, A7) and IBIS inspect (Task 3.4; spec
A5, E4 M3): the one entry of the CLI ``coppernicus si ibis import|list|library|inspect``, the MCP tools
``si_ibis_import``, ``si_ibis_list`` and ``si_ibis_inspect`` and, later, the app's library window.
The folder, the layout and the atomic copy are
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
  ``error``. Nothing is created;
* :func:`ibis_inspect`: what Coppernicus reads and uses of one .ibs or .pkg file, given by its path or
  by its name in the library (``coppernicus.engine.si.ibis.check``: every keyword used or ignored with
  the reason, the models, each pin's package, the package models, the diagnostics and limits hit), with
  the .pkg files its [Package Model]s need (next to it, or in the library). Nothing is created.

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


_IMPORT_HINT = "fix the file or ask its vendor for a valid one; nothing was imported"
_INSPECT_HINT = ("the reader refuses the file, so there is nothing to inspect beyond this error: fix the "
                 "file or ask its vendor for a valid one")       # Step E fix M6: inspect imports nothing


def _index(data: bytes, name: str, hint: str = _IMPORT_HINT) -> IbisIndex:
    try:
        return index_ibis_text(data, name)
    except IbisParseError as e:
        raise ServiceError(IBIS_INVALID, f"{name} is not a valid IBIS file: {e}", hint) from None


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


# ------------------------------------------------------------------ inspect (Task 3.4; spec A5, E4 M3)

def _library_matches(name: str, sha256: Optional[str]) -> List[LIB.LibraryEntry]:
    """The library files called ``name`` (and with that ``sha256`` when given); nothing is created."""
    folder = _folder()
    entries, _ = LIB.library_entries(folder.path)
    return [e for e in entries if e.name == name and (sha256 is None or e.sha256 == sha256)]


def _library_pkg_indexes(index: IbisIndex, ibs_name: str,
                         warnings: List[str]) -> List[Tuple[str, str, IbisIndex]]:
    """The library's .pkg files (intact ones: their bytes have the sha256 they are filed under) that
    define the package models the .ibs names and does not define, as (name, sha256, index): the one
    named like the .ibs first, then by name (the rule of the import, :func:`_pkg_candidates`)."""
    needed = [c.package_model_name for c in index.components
              if c.package_model_name and c.package_model_name not in index.packages]
    if not needed:
        return []
    entries, _ = LIB.library_entries(_folder().path)
    stem = Path(ibs_name).stem.casefold()
    pkgs = sorted((e for e in entries if _kind(e.name) == "pkg"),
                  key=lambda e: (Path(e.name).stem.casefold() != stem, e.name.casefold(), e.name, e.sha256))
    out: List[Tuple[str, str, IbisIndex]] = []
    found: set = set()
    for e in pkgs:
        if all(n in found for n in needed):
            break
        try:
            data = _read(e.path)
            if hashlib.sha256(data).hexdigest() != e.sha256:
                warnings.append(f"{e.name} ({e.sha256}) in the IBIS library has changed since it was "
                                "imported: not read for its package models")
                continue
            pkg = _index(data, e.name)
        except ServiceError as err:
            warnings.append(f"{e.name} in the IBIS library was not read for its package models: "
                            f"{err.message}")
            continue
        if any(n in pkg.packages and n not in found for n in needed):
            found.update(n for n in needed if n in pkg.packages)
            out.append((e.name, e.sha256, pkg))
    return out


def _path_pkg_indexes(source: Path, index: IbisIndex,
                      warnings: List[str]) -> List[Tuple[str, str, IbisIndex]]:
    """The .pkg files next to ``source`` that define the package models it names and does not define
    (the import's rule: :func:`_pkg_candidates`), as (name, sha256, index); nothing is copied."""
    needed = [c.package_model_name for c in index.components
              if c.package_model_name and c.package_model_name not in index.packages]
    if not needed:
        return []
    out: List[Tuple[str, str, IbisIndex]] = []
    found: set = set()
    for path in _pkg_candidates(source, warnings):
        if all(n in found for n in needed):
            break
        try:
            data = _read(path)
            pkg = _index(data, path.name)
        except ServiceError as e:
            warnings.append(f"{path.name} next to {source.name} was not read for its package models: "
                            f"{e.message}")
            continue
        if any(n in pkg.packages and n not in found for n in needed):
            found.update(n for n in needed if n in pkg.packages)
            out.append((path.name, hashlib.sha256(data).hexdigest(), pkg))
    return out


def _diag_doc(d) -> Dict[str, Any]:
    return {"severity": d.severity, "code": d.code, "message": d.message, "file": d.file, "line": d.line,
            "keyword": d.keyword}


_SPEC_SUFFIX = {"V": "v", "s": "s", "ohm": "ohm", "F": "f", "A": "a", "V*s": "v_s"}


def _spec_doc(s) -> Dict[str, Any]:
    """A [Model Spec] entry: every value key names its unit (GC3); an entry of unknown unit is flagged,
    without values (a unitless key is never written)."""
    suffix = _SPEC_SUFFIX.get(s.unit)
    if suffix is None:
        return {"subparameter": s.subparameter, "unit_known": False,
                "note": "a [Model Spec] subparameter Coppernicus does not know: its unit is unknown, so its "
                        "values are not listed (every value key names its unit)"}
    return {"subparameter": s.subparameter, "unit_known": True, f"typ_{suffix}": s.typ,
            f"min_{suffix}": s.min, f"max_{suffix}": s.max}


def _ramp_doc(c) -> Dict[str, Any]:
    return {"edge": c.edge, "corner": c.corner, "waveform": c.waveform, "line": c.line,
            "table_rate_v_per_s": c.table_rate_v_per_s, "ramp_rate_v_per_s": c.ramp_rate_v_per_s,
            "relative_difference_fraction": c.relative_difference, "tolerance_fraction": c.tolerance,
            "consistent": c.consistent}


def _keyword_doc(k) -> Dict[str, Any]:
    return {"keyword": k.keyword, "name": k.name, "occurrences": k.occurrences, "first_line": k.first_line,
            "category": k.category, "reason": k.reason, "main_occurrences": k.main_occurrences,
            "other_occurrences": [{"occurrences": u.occurrences, "category": u.category, "reason": u.reason,
                                   "first_line": u.first_line} for u in k.others]}


def _model_doc(m) -> Dict[str, Any]:
    return {"name": m.name, "line": m.line, "model_type": m.model_type, "status": m.status,
            "unsupported": list(m.unsupported),
            "error": None if m.error is None else {"code": m.error.code, "message": m.error.message,
                                                   "line": m.error.line},
            "can_drive": m.can_drive, "can_receive": m.can_receive, "reduced_accuracy": m.reduced_accuracy,
            "corners": {c.corner: {"error": c.error, "can_drive": c.can_drive,
                                   "reduced_accuracy_reasons": list(c.reduced_accuracy_reasons),
                                   "ramp_checks": [_ramp_doc(r) for r in c.ramp_checks],
                                   "warnings": list(c.warnings)} for c in m.corners},
            "model_spec": [_spec_doc(s) for s in m.model_spec]}


def _pin_doc(p) -> Dict[str, Any]:
    package = {corner: None if pk is None else {"source": pk.source, "r_ohm": pk.r_ohm, "l_h": pk.l_h,
                                                "c_f": pk.c_f,
                                                "package_columns": [list(c) for c in pk.columns]}
               for corner, pk in zip(("typ", "min", "max"), p.packages)}
    return {"pin": p.pin, "signal_name": p.signal_name, "model_name": p.model_name,
            "pin_layout": p.pin_layout, "pin_mapping": p.pin_mapping, "package_model": p.package_model,
            "package": package,
            "warnings": list(p.warnings), "issues": [{"code": c, "message": m} for c, m in p.issues]}


def _diff_pin_doc(d) -> Dict[str, Any]:
    return {"pin": d.pin, "inv_pin": d.inv_pin,
            **{f"tdelay_{c}_s": d.tdelay_s(c) for c in ("typ", "min", "max")}}


def _package_model_doc(p) -> Dict[str, Any]:
    return {"name": p.name, "file": p.file, "line": p.line, "pin_count": p.pin_count,
            "matrices": dict(p.matrices), "coupling": list(p.coupling), "status": p.status,
            "unsupported": list(p.unsupported),
            "error": None if p.error is None else {"code": p.error.code, "message": p.error.message,
                                                   "line": p.error.line}}


def ibis_inspect(source: str, *, sha256: Optional[str] = None, library_only: bool = False) -> Dict[str, Any]:
    """What Coppernicus reads and uses of one .ibs or .pkg file (spec A5, E4 M3; the listing is
    ``coppernicus.engine.si.ibis.check``'s): every keyword as used or ignored with the reason (the lines
    that start with '[' and are not keyword lines: one ignored entry, category ``malformed``), the
    models (unsupported, reduced accuracy, [Ramp] consistency, [Model Spec] with units), the package of
    each [Pin] row at each corner, the package models (mutual terms used as the diagonal: a warning),
    the reader's diagnostics and the limits hit. Nothing is written or created.

    ``source``: a file path, or the name of a file in the user's IBIS library. A file at that path wins
    (precedence: the path, then the library); a bare file name that is not a file there is looked up
    in the library, where a name held under several sha256 must be given its ``sha256`` (giving one
    looks in the library only, as does ``library_only``, the MCP tool's choice for a name). For a .ibs,
    the .pkg files that define the [Package Model]s it names are read too: next to the file (the
    import's rule), or, for a library file, among the library's .pkg files (the one named like the .ibs
    first). Errors: ``file_not_found``, ``ibis_invalid`` (the reader refuses the file: its error, with
    the code and line), ``ibis_library`` (an ambiguous name, an unusable library)."""
    from coppernicus.engine.si.ibis.check import inspect_ibis

    warnings: List[str] = []
    path = Path(source).expanduser()
    reference = None
    intact: Optional[bool] = None
    if sha256 is None and not library_only and path.is_file():
        data = _read(path)
        index = _index(data, path.name, _INSPECT_HINT)
        found_from = "path"
        digest = hashlib.sha256(data).hexdigest()
        pkgs = _path_pkg_indexes(path, index, warnings) if _kind(path.name) == "ibs" else []
    else:
        if Path(source).name != source or not source:
            raise ServiceError(E.FILE_NOT_FOUND, f"no file {source}",
                               "give the path of a .ibs or .pkg file, or the name of a file in the IBIS "
                               "library (coppernicus si ibis list)")
        matches = _library_matches(source, sha256)
        if not matches:
            what = f"{source} with sha256 {sha256}" if sha256 else source
            raise ServiceError(E.FILE_NOT_FOUND, f"no file {what} here nor in the IBIS library",
                               "give the path of a .ibs or .pkg file, or the name of a file in the IBIS "
                               "library (coppernicus si ibis list)")
        if len(matches) > 1:
            raise ServiceError(IBIS_LIBRARY, f"the IBIS library holds {len(matches)} files called {source}: "
                               + ", ".join(e.sha256 for e in matches),
                               "give the sha256 of the one to inspect (coppernicus si ibis list shows them)")
        entry = matches[0]
        data = _read(entry.path)
        index = _index(data, entry.name, _INSPECT_HINT)
        found_from = "library"
        digest = hashlib.sha256(data).hexdigest()
        intact = digest == entry.sha256
        if not intact:
            warnings.append(f"{entry.name} ({entry.sha256}) has changed since it was imported: these are "
                            "its bytes now; a project that uses it is refused (import it again from the "
                            "original)")
        reference = {"library": entry.name, "sha256": entry.sha256}
        pkgs = _library_pkg_indexes(index, entry.name, warnings) if _kind(entry.name) == "ibs" else []
    report = inspect_ibis(index, package_indexes=[pkg for _, _, pkg in pkgs])
    used_pkgs = {c.package_model_file for c in report.components}
    package_files = [{"name": name, "sha256": sha, "package_models": list(pkg.packages)}
                     for name, sha, pkg in pkgs if name in used_pkgs]
    return {"file": index.file, "kind": _kind(index.file), "from": found_from, "sha256": digest,
            "size_bytes": len(data), "reference": reference, "intact": intact,
            "ibis_ver": report.ibis_ver, "keyword_lines": report.keyword_lines,
            "keywords_used": [_keyword_doc(k) for k in report.used],
            "keywords_ignored": [_keyword_doc(k) for k in report.ignored],
            "components": [{"name": c.name, "package_model": c.package_model,
                            "package_model_file": c.package_model_file, "pins": [_pin_doc(p) for p in c.pins],
                            **({"diff_pins": [_diff_pin_doc(d) for d in c.diff_pins]} if c.diff_pins else {})}
                           for c in report.components],
            "model_selectors": [{"name": n, "default_model": d, "models": list(ms)}
                                for n, d, ms in report.model_selectors],
            "models": [_model_doc(m) for m in report.models],
            "package_models": [_package_model_doc(p) for p in report.package_models],
            "package_files": package_files,
            "diagnostics": [_diag_doc(d) for d in report.diagnostics],
            "limits_hit": [_diag_doc(d) for d in report.limits_hit],
            "assumptions": list(report.assumptions), "warnings": warnings + list(report.warnings)}
