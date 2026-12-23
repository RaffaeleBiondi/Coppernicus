"""Section walks kept on disk between runs (0.7).

A walk (``sections.channel_sections``: where a line's cross-section changes, and its cuts) is geometry only,
and a group walks each of its lines at several windows: on dense copper a run whose cross-sections are all
stored still spends most of its time walking again. A :class:`WalkStore` given to a
:class:`~coppernicus.engine.si.sections.PathCutter` keeps each walk in a file.

The key. A stored walk is read only for the same input. Its key is the hash of everything a walk reads, by
content: the board (stackup, nets, tracks, vias, pads, zones: every field but the names in
:data:`NOT_READ`), the line's graph and path, the reference nets, the SI stackup, the window, the stretches
walked, and the program: the versions of Coppernicus, KiPI, shapely with its GEOS and numpy, and the source of
the modules that walk (:data:`PROGRAM`). The extraction level and the project's other options are not in it: a
walk sees them only through its window. An input the key cannot spell out exactly is not stored.

The file. A compressed numpy archive without pickles: tables of the copper rectangles, the cuts and the
sections, whose numbers come back bit for bit, equal objects as one object like in a fresh walk. It is written
beside its place and renamed; one that is cut short, damaged (the archive's checksums) or of another walk (the
key is inside too) is ignored, walked again and replaced. The files take at most :data:`MAX_BYTES`, the ones
not used for longest dropped first."""

from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import zipfile
from pathlib import Path as FilePath
from typing import Any, Callable, Dict, List, Mapping, NamedTuple, Optional, Tuple

import kipi
import numpy as np
import shapely

import coppernicus
from coppernicus.engine.si import sections as Se
from coppernicus.engine.si import stackup, topology, xsection

#: The file's own layout: changes when it does.
WALK_VERSION = "si-walk-1"
FOLDER = "si-walks"
#: The files' bound: as much as the extraction cache's. A dense line's walk (1,700 sections, 260,000 copper
#: rectangles in its cuts) takes about 1 MB.
MAX_BYTES = 256 * 2 ** 20
#: Past the bound, files are dropped down to this fraction of it (not one per write).
PRUNE_FRACTION = 0.8
#: The board's fields a walk does not read: where it came from and what is printed on it.
NOT_READ = frozenset({"board_name", "project_dir", "file", "silkscreen"})
_NAME = re.compile(r"[0-9a-f]{64}\.npz")
_PLAIN = (str, int, float, bool, type(None))


class Program(NamedTuple):
    versions: Tuple[Tuple[str, str], ...]
    code: Tuple[Tuple[str, str], ...]


def _program() -> Program:
    """What a walk is computed by. The source (where there is one: a packed app has its version) makes a
    changed line of code a change, whatever the version says."""
    code = []
    for m in (Se, topology, stackup, xsection, sys.modules[__name__]):
        try:
            code.append((m.__name__, hashlib.sha256(FilePath(m.__file__).read_bytes()).hexdigest()))
        except (OSError, TypeError):
            code.append((m.__name__, "no source"))
    return Program((("coppernicus", coppernicus.__version__), ("kipi", kipi.__version__),
                    ("shapely", f"{shapely.__version__} GEOS {shapely.geos_version_string}"),
                    ("numpy", np.__version__)), tuple(code))


PROGRAM = _program()


class NotExact(TypeError):
    """An input whose content the key cannot spell out."""


def spelled(x: Any) -> str:
    """``x`` as text that is the same only for the same content: dataclasses, lists, tuples, dicts, numbers,
    strings and arrays; NotExact for anything else."""
    if isinstance(x, _PLAIN):
        return repr(x)
    if isinstance(x, np.ndarray) and x.dtype != object:
        return f"array({x.dtype.str}, {x.shape}, {hashlib.sha256(x.tobytes()).hexdigest()})"
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        inside = ", ".join(spelled(getattr(x, f.name)) for f in dataclasses.fields(x))
        return f"{type(x).__name__}({inside})"
    if type(x) in (list, tuple):
        if x and type(x[0]) in (list, tuple) and all(
                type(p) in (list, tuple) and len(p) == 2 and type(p[0]) is float and type(p[1]) is float
                for p in x):
            return f"{type(x).__name__} {x!r}"                              # a ring's points: at once
        return f"{type(x).__name__}[{', '.join(map(spelled, x))}]"
    if isinstance(x, Mapping):
        return f"dict[{', '.join(f'{spelled(k)}: {spelled(v)}' for k, v in x.items())}]"
    raise NotExact(f"a {type(x).__name__}")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


class WalkStore:
    """The walks under ``directory``, for one run: each board's content is taken once, when its first walk is
    asked, so a board changed afterwards needs a new store. ``stats``: hits, misses, writes, write errors (a
    walk not written costs time only)."""

    def __init__(self, directory: Any, *, max_bytes: int = MAX_BYTES):
        self.directory, self.max_bytes = FilePath(directory) / FOLDER, max_bytes
        self.stats = {"hits": 0, "misses": 0, "writes": 0, "write_errors": 0}
        self._boards: List[Tuple[Any, str]] = []
        self._bytes: Optional[int] = None                       # the files' size, taken at the first write

    @classmethod
    def beside(cls, cache: Any) -> Optional["WalkStore"]:
        """The store in the folder of an ``extract.ExtractionCache``; None: that one keeps nothing on disk."""
        return cls(cache.directory.parent) if cache is not None and cache.disk else None

    def walk(self, make: Callable[[], Se.ChannelSections], snap: Any, graph: Any, path: Any, references: Any,
             si: Any, window_mm: Optional[float], over: Optional[Se.Spans], shared: Any
             ) -> Se.ChannelSections:
        """The walk of these inputs, read, or made by ``make()`` and stored. ``shared``: the cutter's copper
        objects (``sections._cut_copper``)."""
        try:
            key = self.key(snap, graph, path, references, si, window_mm, over)
        except NotExact:
            return make()
        found = self._read(key, path, shared)
        if found is not None:
            self.stats["hits"] += 1
            return found
        self.stats["misses"] += 1
        found = make()
        self._write(key, found)
        return found

    def key(self, snap: Any, graph: Any, path: Any, references: Any, si: Any, window_mm: Optional[float],
            over: Optional[Se.Spans]) -> str:
        return _hash("\n".join((repr(WALK_VERSION), repr(PROGRAM), self._board(snap), spelled(graph),
                                spelled(path), spelled(references), spelled(si), spelled(window_mm),
                                spelled(None if over is None else [tuple(s) for s in over]))))

    def _board(self, snap: Any) -> str:
        for known, text in self._boards:
            if known is snap:
                return text
        text = _hash("\n".join(f"{f.name}={spelled(getattr(snap, f.name))}" for f in dataclasses.fields(snap)
                               if f.name not in NOT_READ))
        self._boards.append((snap, text))
        return text

    def _path(self, key: str) -> FilePath:
        return self.directory / key[:2] / f"{key}.npz"

    def _read(self, key: str, path: Any, shared: Any) -> Optional[Se.ChannelSections]:
        file = self._path(key)
        try:
            raw = io.BytesIO(file.read_bytes())
            with zipfile.ZipFile(raw) as doc:
                if doc.testzip() is not None:                   # before numpy reads a damaged array header
                    return None
            raw.seek(0)
            with np.load(raw, allow_pickle=False) as doc:
                found = _unpacked({k: doc[k] for k in doc.files}, key, path, shared)
            os.utime(file)                                      # used: the bound drops the oldest first
            return found
        except Exception:       # whatever a file that is not a whole walk makes zipfile, numpy or json raise
            return None

    def _write(self, key: str, found: Se.ChannelSections) -> None:
        file, tmp = self._path(key), None
        try:
            doc = _packed(found, key)
            before = file.stat().st_size if file.exists() else 0
            file.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=file.parent, prefix=".tmp-", suffix=".npz")
            with os.fdopen(fd, "wb") as f:
                np.savez_compressed(f, **doc)
            size = os.stat(tmp).st_size
            os.replace(tmp, file)
        except (OSError, TypeError, ValueError):
            self.stats["write_errors"] += 1
            if tmp is not None and os.path.exists(tmp):
                os.unlink(tmp)
            return
        self.stats["writes"] += 1
        self._bytes = (sum(s for _, s, _ in self._files()) if self._bytes is None
                       else self._bytes + size - before)
        if self._bytes > self.max_bytes:
            self._prune(file)

    def _files(self) -> List[Tuple[float, int, FilePath]]:
        """(last use, size, path) of the walks here; nothing else in the folder is counted or deleted."""
        out = []
        for f in self.directory.glob("??/*.npz"):
            if _NAME.fullmatch(f.name) and f.name.startswith(f.parent.name) and not f.is_symlink():
                try:
                    st = f.stat()
                except OSError:
                    continue
                out.append((st.st_mtime, st.st_size, f))
        return out

    def _prune(self, keep: FilePath) -> None:
        files = sorted(self._files(), key=lambda t: (t[0], t[2].name))
        total = sum(s for _, s, _ in files)
        for _, size, f in files:
            if total <= PRUNE_FRACTION * self.max_bytes:
                break
            if f != keep:
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    continue
                total -= size
        self._bytes = total


# ---- a walk as tables --------------------------------------------------------------------------------------

def _packed(w: Se.ChannelSections, key: str) -> Dict[str, np.ndarray]:
    """Rows by object, not by value: what is one object in the walk is one row. TypeError when something is
    not of the type the tables hold (the walk is then not stored)."""
    rows: Dict[str, Dict[int, int]] = {"cut": {}, "copper": {}}
    cuts: List[Se.Cut] = []
    copper: List[Se.CutCopper] = []

    def row(kind: str, items: list, x: Any) -> int:
        n = rows[kind].setdefault(id(x), len(items))
        if n == len(items):
            items.append(x)
        return n
    sections = [[s.index, s.start_mm, s.end_mm, s.layer, s.layer_id, s.width_mm,
                 [dataclasses.astuple(p) for p in s.pieces], dataclasses.astuple(s.start),
                 dataclasses.astuple(s.end), s.uniform,
                 *(row("cut", cuts, c) for c in (s.cut, s.cut_start, s.cut_end)), s.references]
                for s in w.sections]
    held = [[row("copper", copper, c) for c in cut.all_copper()] for cut in cuts]
    names: Dict[Tuple[str, str, str], int] = {}
    kinds = [names.setdefault((c.role, c.net, c.layer), len(names)) for c in copper]
    numbers = [(c.u0_mm, c.u1_mm, c.z0_mm, c.z1_mm) for c in copper]
    if not all(type(v) is float for r in numbers for v in r):
        raise TypeError("a copper's number is not a float")
    around = list({(c.dielectrics, c.masks): None for c in cuts})
    if len(around) > 1:
        raise TypeError("cuts of different dielectrics")
    bands, masks = around[0] if around else ((), ())
    head = {"key": key, "net": w.net, "references": w.reference_nets, "windows": w.window_mm,
            "sections": sections, "regions": [dataclasses.astuple(r) for r in w.regions],
            "issues": [dataclasses.astuple(i) for i in w.issues], "assumptions": w.assumptions,
            "warnings": w.warnings, "names": list(names), "bands": [dataclasses.astuple(b) for b in bands],
            "masks": [dataclasses.astuple(m) for m in masks]}
    return {"head": np.frombuffer(json.dumps(head).encode("utf-8"), np.uint8),
            "kinds": np.array(kinds, np.int32), "numbers": np.array(numbers, np.float64).reshape(-1, 4),
            "windows": np.array([c.window_mm for c in cuts], np.float64).reshape(-1, 2),
            "ends": np.cumsum([len(h) for h in held], dtype=np.int64),
            "held": np.array([i for h in held for i in h], np.int32)}


def _tuples(x: Any) -> Any:
    return tuple(map(_tuples, x)) if isinstance(x, list) else x


def _unpacked(doc: Mapping[str, np.ndarray], key: str, path: Any, shared: Any) -> Se.ChannelSections:
    """The walk of :func:`_packed`'s tables; an error the reader takes as a miss when they are not one."""
    head = json.loads(doc["head"].tobytes().decode("utf-8"))
    if head["key"] != key:
        raise ValueError("the walk of other inputs")
    names = [tuple(n) for n in head["names"]]
    copper: List[Se.CutCopper] = []
    for k, (u0, u1, z0, z1) in zip(doc["kinds"].tolist(), doc["numbers"].tolist()):
        role, net, layer = names[k]
        # as sections._cut_copper: 0.0 and -0.0 are one dict key, not the same bits
        known = (shared.setdefault((role, (net, layer, z0, z1)), {})
                 if role != Se.ROLE_SIGNAL and u0 != 0.0 and u1 != 0.0 else {})
        c = known.get((u0, u1))
        if c is None:
            c = known[u0, u1] = Se.CutCopper(role, net, layer, u0, u1, z0, z1)
        copper.append(c)
    bands = tuple(xsection.DielectricBand(*b) for b in head["bands"])
    masks = tuple(Se.CutMask(*m) for m in head["masks"])
    held, ends = [copper[i] for i in doc["held"].tolist()], doc["ends"].tolist()
    cuts = [Se.Cut(held[a], tuple(held[a + 1:b]), bands, tuple(win), masks)
            for a, b, win in zip([0, *ends], ends, doc["windows"].tolist())]
    sections = tuple(Se.Section(index, a, b, layer, layer_id, width, tuple(Se.Piece(*p) for p in pieces),
                                Se.Boundary(*_tuples(start)), Se.Boundary(*_tuples(end)), uniform,
                                cuts[mid], cuts[first], cuts[last], _tuples(refs))
                     for index, a, b, layer, layer_id, width, pieces, start, end, uniform, mid, first, last,
                     refs in head["sections"])
    return Se.ChannelSections(
        head["net"], path, {k: tuple(v) for k, v in head["references"].items()}, sections,
        tuple(Se.Region(*_tuples(r)) for r in head["regions"]),
        tuple(Se.SectionIssue(*_tuples(i)) for i in head["issues"]), tuple(head["assumptions"]),
        tuple(head["warnings"]), head["windows"])
