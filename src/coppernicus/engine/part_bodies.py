"""The parts on a board as heat capacities: the area each one covers, and the box of its 3D model.

KiPI's board model has neither the courtyards nor the 3D models, so a KiCad board file is read
again here (with KiPI's own s-expression reader; the file is only read). A board of another format
gives each part the hull of its pads and no 3D model.

The box of a model is read from the coordinates in its file, without a CAD library:

* VRML (``.wrl``): every ``Coordinate { point [...] }``, in KiCad's unit of 0.1 inch. A
  ``Transform`` inside the file is not applied: such a part carries a note;
* STEP (``.step``, ``.stp``): the points of the body's edges (:mod:`coppernicus.engine.step_points`).

The box is taken in the footprint's frame after the footprint's own scale, rotation and offset, over
all its visible models together. It holds whatever the model draws: a through-hole part's pins below
the board count too.

A model file, and the path that names it, come from the board, often someone else's: a file that is too
large, takes too long, is damaged or holds anything unexpected counts as no 3D model, with the reason
(the bounds are in :mod:`coppernicus.engine.step_points`), and a network path is not opened.

A footprint marked DNP (do not populate) in KiCad is not on the board: ``fitted`` is False and its
reason says so; its box is still read, for a user who gives it a volumetric heat.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import shapely
from kipi.core.geometry.arcs import arc_points
from kipi.core.geometry.copper import poly_to_shapely
from kipi.core.progress import Canceled
from kipi.sources.kicad_pcb.items import Frame, at, uuid
from kipi.sources.kicad_pcb.reader import KiCadFileError, load_tree
from kipi.sources.kicad_pcb.sexpr import atoms, child, children, flag, value, xy

from coppernicus.engine.board import Board, EngineError
from coppernicus.engine.step_points import Budget, StepError, step_points
from coppernicus.thermal_transient import PartBody

VRML_UNIT_MM = 2.54                       # KiCad reads a VRML model's unit as 0.1 inch
SUFFIXES = (".wrl", ".step", ".stp")
# A box out of proportion to its part (a file in other units, points far from the body) gives no
# capacity: (its area over the part's, its height over the square root of the part's area), by where the
# part's area comes from. Over the 7,506 footprints of KiCad 10's libraries with a model, the largest are
# 3.8 and 7.8 against the courtyard, and 73 and 18.5 against the hull of the pads (a display, an upright
# resistor). A wrong box of a likely size passes: this is no check of the model.
BOX_LIMITS = {"courtyard": (5.0, 10.0), "pads": (100.0, 25.0)}
BOX_AREA_RATIO = 4.0                      # from here on the box is named in a note
NOT_FITTED = "not fitted (marked DNP in KiCad)"
MIN_BOX_MM = 1e-3                         # a thinner box is a drawing, not a body

MAX_FILE_MB = 64                          # KiCad 10's largest is 9 MB
MAX_PATH = 4096                           # characters of a model's path, its variables replaced
_CHUNK = 1 << 20

_VRML_POINTS = re.compile(rb"\bCoordinate3?\s*\{\s*point\s*\[")
_SEPARATOR = re.compile(rb"[\s,]")
_VRML_COMMENT = re.compile(rb"#[^\n]*")
_VRML_TRANSFORM = re.compile(rb"\bTransform\s*\{[^{}]*\b(?:translation|rotation|scale)\b")


class ModelError(ValueError):
    """A 3D model file that gives no box: the reason."""


# ---------------------------------------------------------------------- the box of a file

def _numbers(data: bytes, start: int, end: int, budget: Budget) -> List[np.ndarray]:
    """The numbers of ``data[start:end]``, read in pieces."""
    out = []
    while start < end:
        cut = _SEPARATOR.search(data, min(start + _CHUNK, end), end)
        stop = cut.start() if cut else end
        words = data[start:stop].replace(b",", b" ").split()
        budget.points(len(words) // 3)
        out.append(np.array(words, dtype=float))
        start = stop + 1
    return out


def _vrml_points(data: bytes, budget: Budget) -> Tuple[np.ndarray, str]:
    data = _VRML_COMMENT.sub(b"", data)
    chunks, at = [], 0
    while (head := _VRML_POINTS.search(data, at)) is not None:
        budget.tick()
        at = data.find(b"]", head.end())
        if at < 0:                         # stop here: to try the next list would be quadratic
            raise ModelError("it is cut short or damaged: a list of points in it does not end")
        numbers = _numbers(data, head.end(), at, budget)
        if sum(map(len, numbers)) % 3:
            raise ModelError("its VRML points are not triples")
        chunks += numbers
    points = np.concatenate(chunks).reshape(-1, 3) if chunks else np.zeros((0, 3))
    note = "the Transform nodes inside its VRML file are not applied" if _VRML_TRANSFORM.search(data) else ""
    return points * VRML_UNIT_MM, note


def _corners(points: np.ndarray, budget: Budget, most: int = 5_000) -> np.ndarray:
    """Points with the same convex hull, fewer where that is quick: all that a box needs, whatever the
    rotation. ``most`` at a time and for about two seconds, since a round body takes long."""
    from scipy.spatial import ConvexHull, QhullError
    until = time.monotonic() + 2.0

    def hull(p: np.ndarray) -> np.ndarray:
        budget.tick()
        if len(p) < 100 or time.monotonic() > until:
            return p
        try:
            return p[ConvexHull(p).vertices]
        except QhullError:                 # flat
            return p
    while len(points) > most:
        kept = np.concatenate([hull(points[k:k + most]) for k in range(0, len(points), most)])
        if len(kept) > len(points) / 2:
            return kept
        points = kept
    return hull(points)


def _read_bytes(path: Path, budget: Budget) -> bytes:
    too_large = f"its file is larger than {MAX_FILE_MB} MB"
    if path.stat().st_size > MAX_FILE_MB * 1e6:
        raise ModelError(too_large)
    out = bytearray()
    with open(path, "rb") as fh:
        while piece := fh.read(_CHUNK):
            budget.tick()
            out += piece
            if len(out) > MAX_FILE_MB * 1e6:
                raise ModelError(too_large)
    return bytes(out)


def read_model_points(path, check: Optional[Callable[[], None]] = None) -> Tuple[np.ndarray, str]:
    """((n, 3) points in mm whose hull holds the model, a note or ""). Raises
    :class:`ModelError`, and nothing else, for a file that gives no box, in a bounded time. ``check``
    is called now and then and may raise :class:`kipi.core.progress.Canceled`."""
    path = Path(path)
    reader = {".wrl": _vrml_points, ".step": step_points, ".stp": step_points}.get(path.suffix.lower())
    if reader is None:
        raise ModelError(f"{path.suffix or 'no suffix'} is not a format read here ({', '.join(SUFFIXES)})")
    budget = Budget(check)
    try:
        with np.errstate(all="ignore"):    # what is not finite is refused below
            points, note = reader(_read_bytes(path, budget), budget)
            if not len(points):
                raise ModelError("it holds no points")
            if not np.isfinite(points).all():
                raise ModelError("its coordinates are not finite")
            return _corners(points, budget), note
    except Canceled:
        raise
    except OSError as e:
        raise ModelError(f"it cannot be read ({e.strerror or type(e).__name__})") from None
    except (ModelError, StepError) as e:
        raise ModelError(str(e)) from None
    except ValueError:                     # a coordinate that is no number
        raise ModelError("its coordinates cannot be read") from None
    except Exception as e:                 # someone else's file: whatever it does, it is only no model
        raise ModelError(f"it cannot be read ({type(e).__name__})") from None


def place(points: np.ndarray, offset=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0),
          rotate=(0.0, 0.0, 0.0)) -> np.ndarray:
    """A model's points in its footprint's frame (x right, y up, z out of the board), as KiCad's
    3D viewer places them: scaled, turned by −x, −y, then −z degrees, moved by the offset (mm)."""
    p = np.asarray(points, dtype=float) * np.asarray(scale, dtype=float)
    for axis in range(3):
        a = -math.radians(rotate[axis])
        c, s = math.cos(a), math.sin(a)
        i, j = (axis + 1) % 3, (axis + 2) % 3
        p[:, i], p[:, j] = c * p[:, i] - s * p[:, j], s * p[:, i] + c * p[:, j]
    return p + np.asarray(offset, dtype=float)


# ---------------------------------------------------------------------- finding the file

_VARIABLE = re.compile(r"\$\{([^}]+)\}|\$\(([^)]+)\)")
_LIBRARY = re.compile(r"^(KICAD\d*_3DMODEL_DIR|KISYS3DMOD)$")
# //host/share (\\host\share), Windows' device paths (//?/, //./, /??/) and URLs, "/" for "\\".
_NETWORK = re.compile(r"\s*(//|/\?\?/|[A-Za-z][A-Za-z0-9+.\-]+:/)")


def _config_dirs() -> List[Path]:
    """KiCad's settings folders, the newest version first."""
    home = os.environ.get("KICAD_CONFIG_HOME")
    if home:
        base = Path(home)
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Preferences" / "kicad"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", "")) / "kicad"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "kicad"

    def version(p: Path):
        return tuple(int(n) for n in p.name.split("."))
    try:
        found = [p for p in base.iterdir() if re.fullmatch(r"\d+(\.\d+)*", p.name)]
    except OSError:
        return []
    return sorted(found, key=version, reverse=True)


def _install_dirs() -> List[Path]:
    """Where KiCad's installers put its 3D library."""
    if sys.platform == "darwin":
        return [Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/3dmodels")]
    if sys.platform == "win32":
        base = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "KiCad"
        return sorted(base.glob("*/share/kicad/3dmodels"), reverse=True)
    return [Path("/usr/share/kicad/3dmodels"), Path("/usr/local/share/kicad/3dmodels")]


def _json_strings(path: Path, *keys: str) -> Dict[str, str]:
    """The string values of the object at ``keys`` of a JSON file; {} without one."""
    try:
        node = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    for k in keys:
        node = node.get(k) if isinstance(node, dict) else None
    return {k: v for k, v in node.items() if isinstance(v, str)} if isinstance(node, dict) else {}


class ModelFinder:
    """Finds the file a footprint's 3D model path names. Variables, the first that has the name:
    ``variables`` (the caller's), ``KIPRJMOD`` (the board's folder), the KiCad project's text
    variables (``.kicad_pro``), the environment, KiCad's own configured paths. The path of a KiCad
    library variable that is not set, or that has no such file, is looked for in every KiCad 3D
    library known here; a file that is not there, under the same name in the other formats.

    A network path that comes from the board or its project file is refused without being looked at: on
    Windows, looking alone contacts the host it names. A variable of the user's own (the caller's, the
    environment's, KiCad's) may hold one."""

    def __init__(self, board_path: Path, variables: Optional[Mapping[str, str]] = None,
                 environ: Optional[Mapping[str, str]] = None,
                 config_dirs: Optional[Sequence[Path]] = None,
                 install_dirs: Optional[Sequence[Path]] = None):
        self.folder = Path(board_path).resolve().parent
        environ = os.environ if environ is None else environ
        configured: Dict[str, str] = {}
        for d in _config_dirs() if config_dirs is None else config_dirs:
            for k, v in _json_strings(Path(d) / "kicad_common.json", "environment", "vars").items():
                configured.setdefault(k, v)
        project = _json_strings(Path(board_path).with_suffix(".kicad_pro"), "text_variables")
        own = {"KIPRJMOD": str(self.folder), **(variables or {})}
        self.variables: Dict[str, str] = {k: v for k, v in {**configured, **environ, **project, **own}.items()
                                          if len(v) <= MAX_PATH}
        # The user's own variables that hold a network path, for a path that starts with one.
        self.network = {k for k, v in self.variables.items()
                        if (k in own or k not in project) and _NETWORK.match(v.replace("\\", "/"))}
        dirs = [Path(v) for k, v in self.variables.items() if _LIBRARY.match(k) and v
                and (k in self.network or not _NETWORK.match(v.replace("\\", "/")))]
        dirs += [Path(d) for d in (_install_dirs() if install_dirs is None else install_dirs)]
        self.libraries = list(dict.fromkeys(dirs))

    def _expand(self, text: str) -> str:
        """``text`` with its known variables replaced (one may hold another)."""
        for _ in range(5):
            new = _VARIABLE.sub(lambda m: self.variables.get(m.group(1) or m.group(2), m.group(0)), text)
            if new == text:
                break
            if len(new) > MAX_PATH:        # variables that hold each other grow without end
                raise ModelError(f"its path is longer than {MAX_PATH} characters")
            text = new
        return text

    def find(self, text: str) -> Path:
        """The file of the model path ``text``; :class:`ModelError` says why there is none."""
        if text.startswith("kicad-embed://"):
            raise ModelError("embedded in the board file, which is not read")
        text = text.replace("\\", "/")
        expanded = self._expand(text).replace("\\", "/")
        candidates = []
        unknown = _VARIABLE.search(expanded)
        first = _VARIABLE.match(text)
        if _NETWORK.match(expanded) and not (first and (first.group(1) or first.group(2)) in self.network):
            raise ModelError("a network path or a URL, which is not opened")
        if unknown is None:
            try:
                p = Path(expanded).expanduser()
            except RuntimeError:           # ~somebody, not a user here
                p = Path(expanded)
            candidates.append(p if p.is_absolute() else self.folder / p)
        if first and _LIBRARY.match(first.group(1) or first.group(2)):
            rest = self._expand(text[first.end():]).lstrip("/")
            candidates += [d / rest for d in self.libraries]
        for p in candidates:
            for q in (p, *(p.with_suffix(s) for s in SUFFIXES if p.suffix.lower() in SUFFIXES)):
                try:
                    if q.is_file():
                        return q
                except (OSError, ValueError):       # a name no file can have, a folder not ours to see
                    continue
        if unknown is not None and not candidates:
            raise ModelError(f"the path variable {unknown.group(1) or unknown.group(2)} is not set")
        raise ModelError("its file is not found")


# ---------------------------------------------------------------------- the parts of a board

def _courtyard(fp, frame: Frame, side: str):
    """The courtyard on the part's side, on the board (None without one): the area its drawn
    lines enclose, or the hull of what is drawn when they do not close."""
    layer = "B.CrtYd" if side == "bottom" else "F.CrtYd"
    lines, closed = [], []
    for node in fp:
        if type(node) is not list or not node or not str(node[0]).startswith("fp_"):
            continue
        if layer not in atoms(child(node, "layer") or ["layer"]):
            continue
        kind = node[0]
        if kind == "fp_poly":
            pts = [xy(p) for p in children(child(node, "pts") or ["pts"], "xy")]
            if len(pts) >= 3:
                closed.append(shapely.Polygon(frame.points(pts)))
        elif kind == "fp_circle":
            c, e = xy(child(node, "center")), xy(child(node, "end"))
            closed.append(shapely.Point(frame(c)).buffer(math.dist(c, e)))
        elif kind == "fp_rect":
            (x0, y0), (x1, y1) = xy(child(node, "start")), xy(child(node, "end"))
            closed.append(shapely.Polygon(frame.points([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])))
        elif kind == "fp_line":
            lines.append(shapely.LineString(frame.points([xy(child(node, "start")), xy(child(node, "end"))])))
        elif kind == "fp_arc" and child(node, "mid") is not None:
            start = xy(child(node, "start"))
            pts = [start, *arc_points(start, xy(child(node, "mid")), xy(child(node, "end")))]
            lines.append(shapely.LineString(frame.points(pts)))
    if lines:
        faces = list(shapely.get_parts(shapely.polygonize(lines)))
        closed += faces or [shapely.union_all(lines).convex_hull]
    area = shapely.union_all([shapely.make_valid(g) for g in closed]) if closed else None
    return area if area is not None and area.area > 0 else None


def _xyz(node, head: str, default: float) -> Tuple[float, float, float]:
    v = child(child(node, head) or [], "xyz")
    if v is None or len(v) <= 3:
        return (default,) * 3
    try:
        out = tuple(float(c) for c in v[1:4])
    except (TypeError, ValueError):
        out = (math.nan,) * 3
    if not all(map(math.isfinite, out)):
        raise ModelError(f"its {head} in the board file is not three finite numbers")
    return out


def _model_box(fp, finder: ModelFinder, files: dict, body: PartBody,
               check: Optional[Callable[[], None]] = None) -> None:
    """Fill ``body``'s box from the footprint's visible 3D models, or its ``reason``."""
    shown = [m for m in children(fp, "model") if len(m) > 1 and not flag(m, "hide")]
    if not shown:
        body.reason = "its 3D models are hidden" if child(fp, "model") else "no 3D model in its footprint"
        return
    placed, names, problems = [], [], []
    for m in shown:
        name = re.split(r"[/\\]", str(m[1]))[-1]
        try:
            where = _xyz(m, "offset", 0.0), _xyz(m, "scale", 1.0), _xyz(m, "rotate", 0.0)
            path = finder.find(str(m[1]))
            if path not in files:
                try:
                    files[path] = read_model_points(path, check)
                except ModelError as e:
                    files[path] = e
            if isinstance(files[path], ModelError):
                raise files[path]
        except ModelError as e:
            problems.append(f"3D model {name}: {e}")
            continue
        points, note = files[path]
        with np.errstate(all="ignore"):    # what overflows is refused below
            placed.append(place(points, *where))
        names.append(path.name)
        if note:
            body.notes.append(note)
    if not placed:
        body.reason = "; ".join(problems)
        return
    body.notes += problems
    points = np.concatenate(placed)
    with np.errstate(all="ignore"):
        size = points.max(axis=0) - points.min(axis=0)
        volume = float(np.prod(size))
    if not math.isfinite(volume):
        body.reason = f"3D model {', '.join(names)}: its size is not a finite number"
        return
    if size.min() < MIN_BOX_MM:
        body.reason = f"3D model {', '.join(names)}: its box has no volume"
        return
    most_area, most_height = BOX_LIMITS[body.area_from]
    part = f"the part's {body.area_from} ({body.area_mm2:.3g} mm²)"
    if size[0] * size[1] > most_area * body.area_mm2:
        body.reason = (f"3D model {', '.join(names)}: its box ({size[0]:.3g} × {size[1]:.3g} mm) is far "
                       f"larger than {part}")
        return
    if size[2] > most_height * math.sqrt(body.area_mm2):
        body.reason = (f"3D model {', '.join(names)}: its box is {size[2]:.3g} mm high, out of proportion to "
                       f"{part}")
        return
    body.model = ", ".join(names)
    body.box_mm = tuple(float(s) for s in size)
    body.volume_mm3 = volume
    if size[0] * size[1] > BOX_AREA_RATIO * body.area_mm2:
        body.notes.append(f"its 3D box ({size[0]:.3g} × {size[1]:.3g} mm) is much larger than "
                          f"{part}: check the model")


def part_bodies(board: Board, variables: Optional[Mapping[str, str]] = None,
                finder: Optional[ModelFinder] = None,
                check: Optional[Callable[[], None]] = None) -> List[Tuple[PartBody, object]]:
    """Every part of the board, with the shapely area it covers: its courtyard on its side, else
    the hull of its pads. A footprint with neither (a drawing, a logo) is no part. The heat
    capacity is not set here. ``check`` is called between the parts and while a model is read: it may
    raise :class:`kipi.core.progress.Canceled`."""
    nodes = {}
    kicad = board.path is not None and board.path.suffix.lower() == ".kicad_pcb"
    if kicad:
        try:
            nodes = {uuid(fp): fp for fp in children(load_tree(board.path), "footprint")}
        except (KiCadFileError, OSError) as e:
            raise EngineError(str(e)) from None
        finder = finder or ModelFinder(board.path, variables)
    pads = {p.id: p for p in board.snapshot.pads}
    out, taken, files = [], set(), {}
    for f in board.snapshot.footprints:
        if check is not None:
            check()
        fp = nodes.get(f.id)
        area, source = None, "courtyard"
        if fp is not None:
            pos, angle = at(fp)
            area = _courtyard(fp, Frame(pos, angle), "bottom" if value(fp, "layer") == "B.Cu" else "top")
        if area is None:
            source = "pads"
            copper = [poly_to_shapely(q) for pid in f.pad_ids if pid in pads
                      for qs in pads[pid].shapes.values() for q in qs]
            copper = [g for g in copper if g is not None and not g.is_empty]
            if not copper:
                continue
            area = shapely.union_all(copper).convex_hull
        base = f.reference or "(no reference)"
        name, k = base, 1
        while name in taken:
            k += 1
            name = f"{base} ({k})"
        taken.add(name)
        c = area.centroid
        body = PartBody(name, f.reference, f.side, float(c.x), float(c.y), float(area.area), source)
        if fp is not None:
            _model_box(fp, finder, files, body, check)
            if flag(child(fp, "attr") or ["attr"], "dnp"):
                body.fitted, body.reason = False, NOT_FITTED
        else:
            body.reason = ("not found in the board file" if kicad else
                           "the board's format gives no 3D models")
        out.append((body, area))
    return out
