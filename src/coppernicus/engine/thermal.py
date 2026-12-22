"""The board temperature: KiPI's electro-thermal co-simulation of the whole power tree.

Each iteration solves every rail and ground group with the copper's resistivity at its
temperature (iteration 1: at the ambient), gathers every loss on the board onto one grid
(copper and via barrels where they are dissipated, links at their pads, each regulator's
conversion loss at its pads, the loads' own power when asked) and solves the board
temperature; the next iteration solves the copper at that temperature, each layer its own.

The loop is a thin copy of KiPI's ``solve_electrothermal`` (``kipi/dc/thermal/cosim.py``
:262-313), using KiPI's own model, tree solve and heat functions, so that

* iteration 1's load drops (copper at the ambient) are kept as the baseline: no extra solve;
* ``regulator_heat: part_pads`` can spread a regulator's loss over every pad of its part (the
  part with its input pins; ``output_part_heat_pct`` moves a share to its output part's pads);
* ``dissipation_w``, the watts the user entered for a part, heat that part's pads the same way;
* the links and the regulators always heat the board, the loads only with ``load_heat``.
  KiPI 1.0.2 counts the links' I²R and the regulators' conversion loss only with its Component
  heat switch on, which counts the loads too (``heat_sources``, cosim.py:245-259): Coppernicus
  builds the heat itself from KiPI's functions (:func:`_heat`), in KiPI's order, and checks
  them first (:func:`heat_seam_problem`).

With ``regulator_heat: output_pads`` (KiPI's placement) it is bit-identical to KiPI's own
function with Component heat set to ``load_heat``, wherever that heats the same: with
``load_heat`` on, or on a board without regulator or link losses. :func:`solve_kipi_reference`
runs KiPI's function for the drift test, and refuses the other cases.
"""

from __future__ import annotations

import dataclasses
import hashlib
import inspect
import math
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Callable, Dict, List, Mapping, Optional, Tuple

import kipi
import numpy as np
import scipy.sparse as sp
import shapely
from kipi.core.geometry.copper import poly_to_shapely
from kipi.core.mesh.mesher import MeshError
from kipi.core.model.conductors import K_CU_W_MK
from kipi.core.progress import Canceled
from kipi.core.solver import direct
from kipi.dc.pi.report import layer_temps
from kipi.dc.pi.tree import solve_tree
from kipi.dc.solver import SolveError
from kipi.dc.solver.setup import REF_TEMP_C, RHO_CU_OHM_MM
from kipi.dc.thermal import cosim as _cosim
from kipi.dc.thermal import model as _model
from kipi.dc.thermal.cosim import ThermalResult, solve_electrothermal
from kipi.dc.thermal.materials import coating_k
from kipi.dc.thermal.model import (
    H_NATURAL_W_M2K,
    H_PER_M_S,
    BoardThermalModel,
    ThermalSettings,
    board_geometry,
)
from kipi.sources.kicad_pcb.items import uuid
from kipi.sources.kicad_pcb.reader import KiCadFileError, load_tree
from kipi.sources.kicad_pcb.sexpr import child, children, flag

from coppernicus.engine import superlu_order
from coppernicus.engine.ac import peak_rss_bytes
from coppernicus.engine.board import Board, EngineError
from coppernicus.engine.kipi_version import KIPI_VERSION
from coppernicus.engine.pisetup import to_pisetup
from coppernicus.engine.solve import TCR_CU, Cancelled, _Progress
from coppernicus.engine.tree import check_grounds, convert_tree, explain_tree_error, group_keys, load_drop
from coppernicus.project import Project, ThermalOptions
from coppernicus.results import BoardTemperature, LayerTemperature, TemperatureMap, TreeResult
from coppernicus.temperature import PART_DISSIPATION, apply_thermal_limits, dissipation_text, pad_heat

# KiPI's heat functions :func:`_heat` builds the heat with, taken by name: on a KiPI without
# one this module still imports (the app's thermal page imports it at start) and
# :func:`heat_seam_problem` says which one is missing (None here), never an ImportError.
_copper_heat = getattr(_cosim, "_copper_heat", None)
_Heat = getattr(_cosim, "_Heat", None)
_link_loss = getattr(_cosim, "_link_loss", None)
_vrm_heat = getattr(_cosim, "_vrm_heat", None)
load_powers = getattr(_cosim, "load_powers", None)
# KiPI's copper of a layer, every net (for the heat capacity), taken the same way.
layer_copper = getattr(_model, "_layer_copper", None)

# KiPI's settling rule (cosim.py:308): the last iteration changed no cell by more than this
# share of the peak rise.
SETTLE_SHARE = 0.05
# A change under this share of the peak rise is the temperature solve's round-off, not copper that moves.
SOLVE_ROUND_OFF = 1e-9
# KiPI's private heat functions :func:`_heat` builds the heat with (kipi/dc/thermal/cosim.py
# :123-243), with their parameters, and the _Heat methods it calls.
HEAT_SEAMS = {"_copper_heat": ["heat", "tree", "links"], "_vrm_heat": ["heat", "tree", "snap", "setup"],
              "load_powers": ["tree", "snap", "setup"], "_link_loss": ["tree"]}
HEAT_METHODS = {"__init__": ["self", "snap"], "add_pads": ["self", "kind", "pad_ids", "watts"],
                "arrays": ["self"]}
# What :func:`_heat` reads of a built _Heat (its watts by kind: a dict)...
HEAT_ATTRIBUTES = ("by_kind",)
# ...and the fields :func:`_electrothermal` gives KiPI's ThermalResult: the first ones by
# position, in this order, then the rest by keyword.
THERMAL_RESULT_POSITIONAL = ("settings", "x", "y", "temps", "history")
THERMAL_RESULT_KEYWORDS = ("heat_w", "heat_by_kind", "dielectrics", "load_heat_w", "layers", "edge_w",
                           "vrm_loss_w", "link_loss_w")
# What :func:`thermal_matrix` takes from KiPI's heat model (kipi/dc/thermal/model.py): the
# functions called or stood in for, with their parameters...
MATRIX_SEAMS = {
    "BoardThermalModel.__init__": ["self", "snap", "settings", "progress", "conductor_by_layer", "via_rules"],
    "BoardThermalModel.empty_heat": ["self"],
    "BoardThermalModel.deposit": ["self", "heat", "xy", "watts", "layers"],
    "_layer_copper": ["snap", "layer"], "direct.factorize": ["A", "warn", "superlu"]}
# ...the attributes read of a built model...
MATRIX_ATTRIBUTES = ("x", "y", "d", "inside", "layers", "dielectrics", "g_vertical", "g_conv", "g_fix",
                     "_b_fix")
# ...and the text of the two sources they are written in (BoardThermalModel, _layer_copper), SHA-256:
# KiPI's version number does not change with every commit. Not checked where the source is not
# installed (the packaged app).
MATRIX_SOURCE_SHA256 = "45d98238dbf7e4afe75bf9814c1bcb4e99d181abb65c18db4fa0ff36bb35d50e"
# A board with no pads, vias or copper: enough to build a _Heat and read its attributes.
_NO_BOARD = SimpleNamespace(pads=[], vias=[], stackup=SimpleNamespace(copper=[]))


def engine_defaults() -> ThermalOptions:
    """KiPI's defaults (``ThermalSettings``, model.py:85-100) as thermal options; the regulator
    heat at KiPI's own placement. ``load_heat`` is KiPI's Component heat (off): the loads'
    power; Coppernicus heats the board with the links and regulators whatever it is."""
    k = ThermalSettings()
    return ThermalOptions(enabled=k.enabled, ambient_c=k.ambient_c, iterations=k.iterations,
                          airflow_m_s=k.airflow_m_s, grid_mm=k.grid_mm, load_heat=k.component_heat,
                          max_temp_c=k.max_temp_c, max_rise_c=k.max_rise_c, regulator_heat="output_pads")


def thermal_settings(options: ThermalOptions) -> ThermalSettings:
    """KiPI's settings for ours. The limits are not passed: Coppernicus judges them. KiPI's
    Component heat is ``load_heat``: :func:`_heat` reads it for the loads alone."""
    return ThermalSettings(enabled=True, ambient_c=float(options.ambient_c),
                           iterations=int(options.iterations), airflow_m_s=float(options.airflow_m_s),
                           grid_mm=float(options.grid_mm), component_heat=bool(options.load_heat))


class _ThermalProgress(_Progress):
    """The engine's messages, without KiPI's advice to use its own Thermal tab (an
    unrecognized laminate is named in the assumptions instead)."""

    def message(self, text, level=20):
        if "Thermal tab" in str(text):
            if self._cancelled():
                self.cancel()
            return
        super().message(text, level)


# ---------------------------------------------------------------------- the loop

def _parts(ph) -> Tuple[str, str]:
    """(the regulator's own part, the part its output is held at) of a VRM phase: the part
    with its input pins (an external-inductor buck's IC; a "source" has none: its output's
    part), and its output's (the inductor, with PI_SOURCE_REF), the same part on an LDO."""
    own = ph.input.ref if ph.input is not None else ph.output.ref
    return own, ph.output.ref


def regulator_parts(setup) -> Dict[str, List[Tuple[str, str]]]:
    """Regulator name -> (own part, output part) of each of its phases."""
    return {v.name: [_parts(ph) for ph in v.all_phases()] for v in setup.vrms}


def check_heat_shares(setup, options: ThermalOptions) -> List[str]:
    """``output_part_heat_pct`` against the setup: a name that is no regulator, or one whose
    output is on its own part, raises :class:`EngineError`; the notes say what is not used."""
    shares = options.output_part_heat_pct
    if not shares:
        return []
    parts = regulator_parts(setup)
    for name in shares:
        if name not in parts:
            raise EngineError(f"thermal: output_part_heat_pct names {name!r}, which is not a regulator "
                              f"of the power tree (its regulators: {', '.join(sorted(parts)) or 'none'})")
        if all(own == out for own, out in parts[name]):
            raise EngineError(f"thermal: output_part_heat_pct {name}: its output is on its own part "
                              f"({parts[name][0][0]}), so there is no other part to share its loss with")
    if options.regulator_heat != "part_pads":
        return ["output_part_heat_pct is not used: it applies with regulator_heat: part_pads only "
                "(output_pads puts each regulator's loss at its output pins, KiPI's placement)."]
    return []


def _pads_of(snap, ref: str) -> List[str]:
    """The ids of a part's copper pads, all nets."""
    return [p.id for p in snap.pads if p.footprint == ref and p.shapes]


def _not_fitted(board: Board) -> set:
    """The references marked DNP in a KiCad board file, read again (KiPI's board model does not
    have the mark; the file is parsed only when it holds one). No other format gives it."""
    path = board.path
    if path is None or path.suffix.lower() != ".kicad_pcb":
        return set()
    try:
        if not re.search(r"\(attr\b[^()]*\bdnp\b", path.read_text(encoding="utf-8")):
            return set()
        marked = {uuid(fp) for fp in children(load_tree(path), "footprint")
                  if flag(child(fp, "attr") or ["attr"], "dnp")}
    except (KiCadFileError, OSError, UnicodeDecodeError) as e:
        raise EngineError(f"{path.name}: {e}") from None
    return {f.reference for f in board.snapshot.footprints if f.id in marked}


def check_dissipation(board: Board, entered: Mapping[str, Mapping[str, float]]) -> None:
    """Raises :class:`EngineError`, before anything is solved, when a part of ``entered`` (where it
    is written -> part reference -> W) cannot take its heat: not on the board, there more than once,
    marked DNP, without a copper pad, or wholly outside the board's outline."""
    entered = {where: watts for where, watts in entered.items() if watts}
    if not entered:
        return
    snap = board.snapshot
    count, missing = Counter(f.reference for f in snap.footprints), _not_fitted(board)
    outline = board_geometry(snap)
    for where, watts in entered.items():
        for ref in watts:
            problem = ""
            if not count[ref]:
                problem = "is not on the board"
            elif count[ref] > 1:
                problem = f"is on the board {count[ref]} times: which one dissipates cannot be told"
            elif ref in missing:
                problem = "is marked DNP (not fitted) in KiCad: remove its entry, or the mark"
            else:
                shapes = [poly_to_shapely(q) for p in snap.pads if p.footprint == ref
                          for qs in p.shapes.values() for q in qs]
                shapes = [g for g in shapes if g is not None and not g.is_empty]
                if not shapes:
                    problem = "has no copper pad to take its heat"
                elif not shapely.union_all(shapes).intersects(outline):
                    problem = "is outside the board's outline"
            if problem:
                raise EngineError(f"{where}: {ref} {problem}")


class _PadHeat:
    """Stands in for KiPI's _Heat: the watts each part's pads are given, by kind."""

    def __init__(self, snap):
        self.part = {p.id: p.footprint for p in snap.pads}
        self.watts: Dict[str, Dict[str, float]] = {}

    def add_pads(self, kind, pad_ids, watts):
        parts = [self.part[pid] for pid in pad_ids if pid in self.part]
        if watts > 0:
            for ref in parts:
                mine = self.watts.setdefault(ref, {})
                mine[kind] = mine.get(kind, 0.0) + watts / len(parts)

    def add_field(self, *_):               # copper: no part's
        pass

    add_hole = add_field


def dissipation_warnings(tree, snap, setup, ts: ThermalSettings, watts: Mapping[str, float]) -> List[str]:
    """The parts whose entered dissipation comes on top of heat already counted for them: a regulator's
    loss (its own part and its output's, wherever ``regulator_heat`` puts it), the power of a load
    (``load_heat``), a link's loss. The two are added: one warning per part, with both figures."""
    if not any(watts.values()):
        return []
    pads = _PadHeat(snap)
    _copper_heat(pads, tree, True)
    if ts.component_heat:
        for w, ids in load_powers(tree, snap, setup).values():
            pads.add_pads("loads", ids, w)
    counted: Dict[str, List[str]] = {}
    phases = {v.name: v.all_phases() for v in setup.vrms}
    for rep in tree.vrms:
        losses = [ph.p_loss for ph in rep.phases] if rep.phases else [rep.p_loss]
        by_part: Dict[str, float] = {}
        for ph, loss in zip(phases[rep.name], losses):
            for ref in set(_parts(ph)):
                by_part[ref] = by_part.get(ref, 0.0) + (loss or 0.0)
        for ref, w in by_part.items():
            if w > 0:
                counted.setdefault(ref, []).append(f"the conversion loss of regulator {rep.name}, {w:.3g} W")
    for ref, kinds in pads.watts.items():
        for kind, what in (("loads", "its power as a load (load_heat)"),
                           ("DC connections", "its loss as a link")):
            if kind in kinds:
                counted.setdefault(ref, []).append(f"{what}, {kinds[kind]:.3g} W")
    return [f"{ref}: the {w:g} W entered for it (dissipation_w) are added to heat already counted for it: "
            f"{'; '.join(counted[ref])}. If it is the same heat, it is counted twice and the temperature is "
            "too high: enter only what is not counted."
            for ref, w in watts.items() if w > 0 and ref in counted]


def dissipation_note(watts: Mapping[str, float]) -> str:
    """What an estimate says of the entered dissipation; "" without any."""
    return f" Part dissipation entered (dissipation_w): {dissipation_text(watts)}." if watts else ""


def _part_pads_heat(heat: _Heat, tree, snap, setup, shares: Dict[str, float]) -> None:
    """Each regulator phase's conversion loss spread evenly over every copper pad of its own
    part (all nets), each pad's share over its copper layers: KiPI's ``_vrm_heat``
    (cosim.py:233-242) with the part's pads in place of its output pads. ``shares`` (regulator
    name -> %): that share on the output part's pads instead, when it is another part."""
    vrm_by_name = {v.name: v for v in setup.vrms}

    for rep in tree.vrms:
        if rep.p_loss:
            phases = vrm_by_name[rep.name].all_phases()
            losses = [ph.p_loss for ph in rep.phases] if rep.phases else [rep.p_loss]
            pct = shares.get(rep.name, 0.0)
            for ph, loss in zip(phases, losses):
                own, out = _parts(ph)
                if out == own or not pct:
                    heat.add_pads("VRM conversion", _pads_of(snap, own), loss)
                    continue
                heat.add_pads("VRM conversion", _pads_of(snap, own), loss * (100.0 - pct) / 100.0)
                heat.add_pads("VRM conversion", _pads_of(snap, out), loss * pct / 100.0)


def heat_seam_problem() -> Optional[str]:
    """Why :func:`_heat` can't build the heat from this KiPI's functions, or None: another KiPI
    than the one it was written for; one of :data:`HEAT_SEAMS` / :data:`HEAT_METHODS` missing
    or with other parameters; a built _Heat without :data:`HEAT_ATTRIBUTES`; or a ThermalResult
    without the fields :func:`_electrothermal` gives it."""
    version = getattr(kipi, "__version__", None)
    if version != KIPI_VERSION:
        return f"written for KiPI {KIPI_VERSION}, this is KiPI {version}"
    heat_class = globals().get("_Heat")
    found = {**{name: globals().get(name) for name in HEAT_SEAMS},
             **{f"_Heat.{name}": getattr(heat_class, name, None) for name in HEAT_METHODS}}
    wanted = {**HEAT_SEAMS, **{f"_Heat.{name}": params for name, params in HEAT_METHODS.items()}}
    for name, params in wanted.items():
        try:
            got = list(inspect.signature(found[name]).parameters)
        except (TypeError, ValueError):
            return f"KiPI's {name} is not a function here"
        if got != params:
            return f"KiPI's {name} takes ({', '.join(got)}), not ({', '.join(params)})"
    try:
        heat = heat_class(_NO_BOARD)
    except Exception as e:            # any failure: this KiPI's _Heat is another one
        return f"KiPI's _Heat cannot be built here ({type(e).__name__}: {e})"
    missing = [a for a in HEAT_ATTRIBUTES if not isinstance(getattr(heat, a, None), dict)]
    if missing:
        return f"KiPI's _Heat has no {', '.join(missing)} here"
    try:
        fields = [f.name for f in dataclasses.fields(globals().get("ThermalResult"))]
    except TypeError:
        return "KiPI's ThermalResult is not a dataclass here"
    if tuple(fields[:len(THERMAL_RESULT_POSITIONAL)]) != THERMAL_RESULT_POSITIONAL:
        return (f"KiPI's ThermalResult starts ({', '.join(fields[:len(THERMAL_RESULT_POSITIONAL)])}), "
                f"not ({', '.join(THERMAL_RESULT_POSITIONAL)})")
    missing = [k for k in THERMAL_RESULT_KEYWORDS if k not in fields]
    if missing:
        return f"KiPI's ThermalResult has no {', '.join(missing)} here"
    return None


def _matrix_source_sha256() -> Optional[str]:
    """The fingerprint :data:`MATRIX_SOURCE_SHA256` is compared with; None without the source."""
    try:
        text = inspect.getsource(BoardThermalModel) + inspect.getsource(layer_copper)
    except (OSError, TypeError):
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def matrix_seam_problem() -> Optional[str]:
    """Why :func:`thermal_matrix` can't take the assembled matrix from this KiPI, or None:
    another KiPI than the one it was written for, one of :data:`MATRIX_SEAMS` missing or with other
    parameters, or another text of the model (:data:`MATRIX_SOURCE_SHA256`)."""
    version = getattr(kipi, "__version__", None)
    if version != KIPI_VERSION:
        return f"written for KiPI {KIPI_VERSION}, this is KiPI {version}"
    found = {"_layer_copper": layer_copper, "direct.factorize": getattr(direct, "factorize", None)}
    for name, params in MATRIX_SEAMS.items():
        fn = found[name] if name in found else getattr(BoardThermalModel, name.split(".")[1], None)
        try:
            got = list(inspect.signature(fn).parameters)
        except (TypeError, ValueError):
            return f"KiPI's {name} is not a function here"
        if got != params:
            return f"KiPI's {name} takes ({', '.join(got)}), not ({', '.join(params)})"
    if _matrix_source_sha256() not in (None, MATRIX_SOURCE_SHA256):
        return (f"KiPI's heat model (kipi/dc/thermal/model.py) is not the one of the KiPI {KIPI_VERSION} "
                "commit this was written for")
    return None


@dataclass
class ThermalMatrix:
    """KiPI's assembled heat model of a board: G·(T − ambient) = heat, one unknown per cell inside
    the board and copper layer. Vectors are in the matrix's order; grids are (layers, ny, nx)."""
    model: BoardThermalModel           # its grid and deposit(); its solve() is not available
    g: sp.csc_matrix                   # W/K, symmetric positive definite
    g_ambient: np.ndarray              # W/K of each unknown to the ambient (convection)
    b_fixed: np.ndarray                # W: the edge boundaries' part of the right-hand side

    @property
    def layers(self) -> int:
        return len(self.model.layers)

    def vector(self, grid: np.ndarray) -> np.ndarray:
        """The unknowns' values of a grid: the one of layer l in cell c is c · layers + l, the
        cells inside the board counted row by row."""
        return grid[:, self.model.inside].T.ravel()

    def grid(self, vector: np.ndarray) -> np.ndarray:
        """A vector as a grid, NaN outside the board."""
        out = np.full((self.layers,) + self.model.inside.shape, np.nan)
        out[:, self.model.inside] = np.asarray(vector).reshape(-1, self.layers).T
        return out


_matrix_lock = threading.Lock()


def _matrix_mismatch(m: ThermalMatrix) -> Optional[str]:
    """What the matrix taken from KiPI contradicts in the model's own conductances, or None: its
    size, its symmetry, the coupling of each cell's neighbouring layers (this pins the order of the
    unknowns) and each row's sum, which is what the unknown loses to the ambient and to a fixed
    edge."""
    model, g, nl = m.model, m.g, m.layers
    n = int(np.count_nonzero(model.inside)) * nl
    if g.shape != (n, n):
        return f"it is {g.shape[0]} × {g.shape[1]}, not {n} × {n}"
    scale = float(abs(g).max())
    if not np.isfinite(scale) or abs(g - g.T).max() > 1e-12 * scale:
        return "it is not symmetric"
    if nl > 1:
        upper = np.arange(n).reshape(-1, nl)[:, :-1]
        got = -np.asarray(g[upper.ravel(), upper.ravel() + 1]).reshape(upper.shape)
        if not np.allclose(got, model.g_vertical[:, model.inside].T, rtol=1e-9, atol=1e-12 * scale):
            return "its unknowns are not ordered by cell, then by layer"
    ties = m.g_ambient + m.vector(model.g_fix)
    if not np.allclose(np.asarray(g.sum(axis=1)).ravel(), ties, rtol=1e-6, atol=1e-12 * scale):
        return "its rows do not sum to the conductances to the ambient"
    return None


def thermal_matrix(snap, ts: ThermalSettings, progress, conductor_by_layer=None,
                   via_rules=None) -> ThermalMatrix:
    """The matrix KiPI's ``BoardThermalModel`` assembles and then keeps only as a factorization
    (model.py: ``self._solve = direct.factorize(A, ...)``).

    KiPI builds its own model; while it does, ``direct.factorize`` hands this thread's matrix over
    instead of factorizing it (other threads keep KiPI's function), so nothing of the model is
    repeated here and the steady factorization, not needed, is not paid for. What comes out is
    checked against the model's own conductances (:func:`_matrix_mismatch`). Raises
    :class:`EngineError` when KiPI is not the one this was written for or a check fails: never a
    matrix from a guess."""
    refused = ("Board temperature over time: its matrix is taken from KiPI's heat model, and here it "
               "cannot be: ")
    problem = matrix_seam_problem()
    if problem:
        raise EngineError(refused + problem)
    taken: list = []
    here = threading.get_ident()

    def no_solve(_b):
        raise RuntimeError("this heat model was built for its matrix and has no factorization")

    with _matrix_lock:
        kipis = direct.factorize

        def factorize(A, warn=None, superlu=True):
            if threading.get_ident() != here:
                return kipis(A, warn, superlu)
            taken.append(A)
            return direct.DirectFactor(no_solve, "matrix only")
        direct.factorize = factorize
        try:
            model = BoardThermalModel(snap, ts, progress, conductor_by_layer, via_rules)
        finally:
            direct.factorize = kipis
    missing = [a for a in MATRIX_ATTRIBUTES if not hasattr(model, a)]
    if missing:
        raise EngineError(refused + f"KiPI's BoardThermalModel has no {', '.join(missing)}")
    if len(taken) != 1:
        raise EngineError(refused + f"KiPI factorized {len(taken)} matrices for it, not one")
    m = ThermalMatrix(model, sp.csc_matrix(taken[0]), model.g_conv[:, model.inside].T.ravel(),
                      np.asarray(model._b_fix, dtype=float))
    problem = _matrix_mismatch(m)
    if problem:
        raise EngineError(refused + problem)
    return m


def _heat(tree, snap, setup, ts: ThermalSettings, regulator_heat: str,
          shares: Optional[Dict[str, float]] = None, dissipation: Optional[Mapping[str, float]] = None,
          on_part_pads: bool = True):
    """(xy, watts, layer ids, watts by kind) of every loss on the board: KiPI's
    ``heat_sources`` (cosim.py:245-259) with Component heat on, in its order, the loads left out
    unless ``ts.component_heat`` (``load_heat``): the copper and via barrels, the links' I²R at
    their pads, each regulator's conversion loss (at its output pins, KiPI's ``_vrm_heat``, or
    over its part's pads, :func:`_part_pads_heat`), then the loads' power at their pins and
    ``dissipation``, each part's own entered watts, spread evenly over every copper pad of the part as
    ``part_pads`` spreads a regulator's loss. ``on_part_pads`` False leaves out the heat of these two
    settings, which can be on nets that are not solved."""
    heat = _Heat(snap)
    _copper_heat(heat, tree, True)                         # links always
    if regulator_heat == "output_pads":
        _vrm_heat(heat, tree, snap, setup)                 # KiPI's own placement
    elif on_part_pads:
        _part_pads_heat(heat, tree, snap, setup, shares or {})
    if ts.component_heat:
        for watts, pads in load_powers(tree, snap, setup).values():
            heat.add_pads("loads", pads, watts)
    for ref, watts in (dissipation or {}).items() if on_part_pads else ():
        heat.add_pads(PART_DISSIPATION, _pads_of(snap, ref), watts)
    xy, w, layers = heat.arrays()
    return xy, w, layers, heat.by_kind


@dataclass
class _Run:
    tree: object                       # KiPI's tree of the last iteration, with .thermal
    first_drops: Dict[str, float]      # load name -> drop at iteration 1 (copper at ambient)
    rise_c: Optional[float] = None     # with pad_heat: the peak rise without it, else None


def _electrothermal(snap, setup, ts: ThermalSettings, progress, regulator_heat: str,
                    shares: Optional[Dict[str, float]] = None,
                    dissipation: Optional[Mapping[str, float]] = None) -> _Run:
    """KiPI's ``solve_electrothermal`` loop (cosim.py:262-312), copied: the same model, tree
    solve, heat and temperature solve, in the same order. It differs only in the heat
    (:func:`_heat`: the links and regulators whatever ``load_heat``, the regulator heat of
    ``part_pads``, the parts' ``dissipation``), in keeping iteration 1's load drops, and in leaving
    the settling warning to the caller."""
    with progress.timed("Building the board thermal model"), superlu_order.thermal_model():
        model = BoardThermalModel(snap, ts, progress, setup.settings.conductor_by_layer,
                                  setup.settings.via_rules)
    temps = np.where(model.inside, ts.ambient_c, np.nan)[None].repeat(len(model.g), 0)
    history: List[dict] = []
    tree = None
    meshes: dict = {}                 # the copper does not change between iterations
    factors: dict = {}
    heat_total = 0.0
    loads_w: Dict[str, float] = {}
    by_kind: Dict[str, float] = {}
    edge_w: list = []
    first: Dict[str, float] = {}
    n = max(1, int(ts.iterations))
    for it in range(1, n + 1):
        progress.check_cancel()
        progress.stage(f"Electro-thermal iteration {it}/{n}")
        # Iteration 1 solves the copper at ambient, not at the 20 degC reference.
        tree = solve_tree(snap, setup, progress, temperature=model.sampler(temps),
                          mesh_cache=meshes, factor_cache=factors)
        if it == 1:
            first = {ld.name: load_drop(ld)[0] for ld in tree.loads}
        xy, w, layers, by_kind = _heat(tree, snap, setup, ts, regulator_heat, shares, dissipation)
        heat = model.empty_heat()
        model.deposit(heat, xy, w, layers)
        heat_total = float(w.sum())
        if ts.component_heat:
            loads_w = {k: v[0] for k, v in load_powers(tree, snap, setup).items()}
            progress.info(f"  loads: {sum(max(v, 0.0) for v in loads_w.values()) * 1e3:.1f} mW "
                          f"({len(loads_w)} load(s))")
        progress.info(f"Solving the board temperature for {heat_total * 1e3:.1f} mW of heat")
        new = model.solve(heat)
        dt = float(np.nanmax(np.abs(new - temps)))
        temps = new
        edge_w = model.edge_heat(temps)
        history.append({"iteration": it, "heat_w": heat_total, "t_max": float(np.nanmax(temps)),
                        "dt_max": dt})
        progress.info(f"Iteration {it}: {heat_total * 1e3:.1f} mW into the board, peak "
                      f"{np.nanmax(temps):.2f} °C (ambient {ts.ambient_c:g} °C), "
                      f"max change {dt:.3f} °C")
    tree.thermal = ThermalResult(ts, model.x, model.y, temps, history, heat_w=heat_total,
                                 heat_by_kind=by_kind, dielectrics=model.dielectrics,
                                 load_heat_w=loads_w, layers=model.layers, edge_w=edge_w,
                                 vrm_loss_w=sum(v.p_loss or 0.0 for v in tree.vrms),
                                 link_loss_w=_link_loss(tree))
    rise = None
    if len(history) > 1 and pad_heat(dissipation, regulator_heat, by_kind):
        rise = _rise_of(model, _heat(tree, snap, setup, ts, regulator_heat, on_part_pads=False))
    return _Run(tree, first, rise)


def _rise_of(model: BoardThermalModel, sources) -> float:
    """The peak rise that ``sources`` (:func:`_heat`) give by themselves: one more solve of the model."""
    heat = model.empty_heat()
    model.deposit(heat, *sources[:3])
    return float(np.nanmax(model.solve(heat))) - float(model.settings.ambient_c)


def solve_thermal_tree(board: Board, project: Project, setup, thickness: Dict[str, float],
                       progress: Optional[Callable[[str], None]] = None,
                       cancelled: Callable[[], bool] = lambda: False) -> TreeResult:
    """The power tree solved electro-thermally (called by ``solve_project_tree``, which has
    checked the grounds and built the setup on the what-if board)."""
    options = project.thermal
    check_heat_shares(setup, options)                 # before the solve: a typo fails at once
    check_dissipation(board, {"thermal: dissipation_w": options.dissipation_w})
    problem = heat_seam_problem()
    if problem:
        raise EngineError(f"Board temperature: the heat is built from KiPI's own functions, and here "
                          f"it cannot be: {problem}")
    peak0 = peak_rss_bytes()
    t0 = time.perf_counter()
    try:
        run = _electrothermal(board.snapshot, setup, thermal_settings(options),
                              _ThermalProgress(progress, cancelled), options.regulator_heat,
                              options.output_part_heat_pct, options.dissipation_w)
    except Canceled as e:
        raise Cancelled("solve cancelled") from e
    except SolveError as e:
        raise EngineError(f"Power tree: {explain_tree_error(board, project, e)}") from e
    except MeshError as e:
        raise EngineError(f"Power tree: {e}") from e
    out = _finish(board, project, setup, thickness, run.tree, run.first_drops, time.perf_counter() - t0,
                  run.rise_c)
    # This process's high-water mark when the solve ended (KiPI's mesher worker processes not
    # counted), as the AC solve records it; this solve's own peak when it raised it.
    peak1 = peak_rss_bytes()
    out.stats["memory_peak_mb"] = peak1 / 1e6 if peak1 else None
    out.stats["memory_peak_raised"] = bool(peak0 and peak1 and peak1 > peak0)
    return out


def solve_kipi_reference(board: Board, project: Project) -> TreeResult:
    """The same solve through KiPI's own ``solve_electrothermal``, converted as
    :func:`solve_thermal_tree` converts ours: the drift test compares the two (KiPI's
    regulator-heat placement only; no ambient baseline, which KiPI does not keep). KiPI's
    Component heat is ``load_heat``; with it off KiPI leaves the links' and regulators' losses
    out of the heat, which Coppernicus puts in: such a solve is refused (EngineError) as no
    reference."""
    if project.thermal.regulator_heat != "output_pads":
        raise EngineError("KiPI places the regulator heat at the output pads only")
    if project.thermal.dissipation_w:
        raise EngineError("KiPI has no heat entered per part (dissipation_w): no reference")
    check_grounds(project)
    thickness = dict(project.settings.copper_thickness_mm or {})
    board = board.with_copper_thickness(thickness) if thickness else board
    setup = to_pisetup(board, project)
    # KiPI's own factorizations throughout, whatever superlu_order part is on: the reference.
    with superlu_order.kipi_path():
        kt = solve_electrothermal(board.snapshot, setup, thermal_settings(project.thermal),
                                  _ThermalProgress(None, lambda: False))
    if not project.thermal.load_heat and (kt.thermal.vrm_loss_w or kt.thermal.link_loss_w):
        raise EngineError(f"KiPI leaves the regulators' ({kt.thermal.vrm_loss_w:.3g} W) and links' "
                          f"({kt.thermal.link_loss_w:.3g} W) losses out of the heat with load_heat off "
                          "(its Component heat): no reference for Coppernicus, which puts them in")
    return _finish(board, project, setup, thickness, kt, {}, 0.0)


# ---------------------------------------------------------------------- conversion

class _PadIndex:
    """The board's pads, for the pad nearest to a point: the distance in the plane from the
    point to the pad's copper on any layer (0 on the pad), the nearest centre on a tie."""

    def __init__(self, snap):
        self.pads, geoms = [], []
        for p in snap.pads:
            polys = [g for g in (poly_to_shapely(q) for qs in p.shapes.values() for q in qs)
                     if g is not None and not g.is_empty]
            geoms.append(shapely.union_all(polys) if polys else shapely.Point(p.position))
            self.pads.append(p)
        self.tree = shapely.STRtree(geoms) if geoms else None

    def nearest(self, x: float, y: float) -> Tuple[str, str, Optional[float]]:
        if self.tree is None or not (math.isfinite(x) and math.isfinite(y)):
            return "", "", None
        found, dist = self.tree.query_nearest(shapely.Point(x, y), return_distance=True,
                                              all_matches=True)
        best = min(zip(found, dist), key=lambda kd: (
            kd[1], math.hypot(self.pads[kd[0]].position[0] - x, self.pads[kd[0]].position[1] - y)))
        pad = self.pads[int(best[0])]
        return str(pad.footprint), str(pad.number), float(best[1])


def _settled(history: List[dict], ambient_c: float, rise_c: Optional[float] = None) -> Optional[bool]:
    """KiPI's rule (cosim.py:308): settled when the last iteration changed no cell by more
    than SETTLE_SHARE of the peak rise; None after a single iteration. ``rise_c``: with heat on
    all of a part's pads (``temperature.pad_heat``), the peak rise without it. That heat hardly moves
    from one iteration to the next, and its rise would hide copper that does."""
    if len(history) < 2:
        return None
    last = history[-1]
    peak = max(last["t_max"] - ambient_c, 1e-9)
    if rise_c is None:
        return bool(last["dt_max"] <= SETTLE_SHARE * peak)
    return bool(last["dt_max"] <= max(SETTLE_SHARE * rise_c, SOLVE_ROUND_OFF * peak))


def _settled_text(settled: Optional[bool], without: str = "") -> str:
    if settled is None:
        return "one iteration: settling not checked"
    share = f"{SETTLE_SHARE * 100:g} % of the peak rise{without}"
    return f"settled: at most {share}" if settled else f"not settled: more than {share}; run more iterations"


def _rho_notes(project: Project, th: ThermalResult, settled: Optional[bool],
               without: str = "") -> List[str]:
    """A2, in place of the copper-temperature line, and A8 when copper_temp_c is set."""
    n = len(th.history)
    dt = th.history[-1]["dt_max"] if th.history else 0.0
    notes = [f"Electro-thermal: {n} iteration{'s' if n != 1 else ''}. Iteration 1 solves the copper "
             "at the ambient, each next one at the temperature the last gave, each layer its own: "
             f"ρ = ρ₂₀·(1 + α·(T − {REF_TEMP_C:g} °C)), ρ₂₀ = {RHO_CU_OHM_MM:g} Ω·mm, "
             f"α = {TCR_CU:g} /°C. Largest change of any cell in the last iteration: {dt:.3g} °C "
             f"({_settled_text(settled, without)})."]
    if project.settings.copper_temp_c != REF_TEMP_C:
        notes.append(f"copper_temp_c ({project.settings.copper_temp_c:g} °C) is not used: the "
                     "electro-thermal solve sets the copper temperature.")
    return notes


def _breakdown(by_kind: Dict[str, float]) -> str:
    return ", ".join(f"{k} {w:.3g} W" for k, w in sorted(by_kind.items(), key=lambda kv: -kv[1]))


def _part_heat_text(v, parts: List[Tuple[str, str]], shares: Dict[str, float]) -> str:
    """Where one regulator's loss went with part_pads: its own part's pads, or the share the
    user entered on its output part's."""
    own = ", ".join(dict.fromkeys(o for o, _ in parts))
    outs = ", ".join(dict.fromkeys(out for o, out in parts if out != o))
    pct = shares.get(v.name, 0.0)
    if outs and pct:
        return (f"{v.name} {v.p_loss_w:.3g} W: {100 - pct:g} % on {own}'s pads, {pct:g} % on "
                f"{outs}'s (output_part_heat_pct, entered)")
    if outs:
        return f"{v.name} {v.p_loss_w:.3g} W on {own}'s pads, none on {outs} (its output part)"
    return f"{v.name} {v.p_loss_w:.3g} W on {own}'s pads"


def dissipation_lines(entered: str) -> List[str]:
    """How the parts' own ``entered`` watts (a text; "" for none) heat the board."""
    if not entered:
        return []
    return [f"Part dissipation (dissipation_w): {entered}. The user's figures, not calculated, added to the "
            "other heat. Each part's watts are spread evenly over every copper pad of the part, on the pad's "
            "own layers, as a point in the grid cell that holds the pad centre: a part that cools through "
            "one large pad heats the board more there than shown. All of it goes into the board, none from "
            "the case to the air, so the board around the part is likely overestimated. The die is hotter "
            "than the board under it."]


def laminate_lines(dielectrics) -> List[str]:
    """What each dielectric of KiPI's heat model was taken as."""
    out = []
    for material, mm, info in dielectrics:
        name = material or "(unnamed)"
        if info.assumed:
            out.append(f"Laminate {name} ({mm:.3g} mm) not recognized: taken as FR4 core, "
                       f"{info.k_w_mk:g} / {info.k_through:g} W/m·K.")
        else:
            out.append(f"Laminate {name} ({mm:.3g} mm): taken as {info.matched}, k = "
                       f"{info.k_w_mk:g} W/m·K in-plane, {info.k_through:g} through.")
    return out


def _assumptions(board: Board, options: ThermalOptions, th: ThermalResult, tree: TreeResult,
                 h_w_m2k: float, cell_mm: float, cells: int, rho_notes: List[str],
                 parts: Optional[Dict[str, List[Tuple[str, str]]]] = None) -> List[str]:
    snap = board.snapshot
    part = options.regulator_heat == "part_pads"
    where = "spread over every copper pad of its own part" if part else "at its output pins"
    load_text = (", and each load's power at its pins" if options.load_heat
                 else "; the loads' own power is not counted (load_heat: false)")
    nx, ny, nl = len(th.x), len(th.y), len(th.layers)
    out = [
        f"Board temperature: steady state, ambient {th.settings.ambient_c:g} °C, airflow "
        f"{th.settings.airflow_m_s:g} m/s: convection h = {h_w_m2k:g} W/m²K on each face (KiPI: "
        f"{H_NATURAL_W_M2K:g} + {H_PER_M_S:g}·v; natural convection and radiation at 0 m/s).",
        *rho_notes,
        "Heat: copper and via-barrel losses of every solved group, link losses at their pads, and "
        f"each regulator's conversion loss (input − output power) {where}{load_text}: "
        f"{th.heat_w:.3g} W ({_breakdown(th.heat_by_kind)}).",
    ]
    regs = [f"{v.name} {v.p_loss_w:.3g} W" for v in tree.vrms if v.p_loss_w and v.p_loss_w > 0]
    if regs:
        if part:
            parts = parts or {}
            where_each = [_part_heat_text(v, parts.get(v.name, []), options.output_part_heat_pct)
                          for v in tree.vrms if v.p_loss_w and v.p_loss_w > 0]
            out.append(f"Regulator heat ({'; '.join(where_each)}) is spread evenly over every copper "
                       "pad of each regulator's own part, the part with its input pins (an "
                       "external-inductor buck's IC, not the inductor its output is held at), all nets, "
                       "each pad's share over its copper layers, as a point in the grid cell that "
                       "holds the pad centre (regulator_heat: part_pads). A share entered in "
                       "output_part_heat_pct goes to the output part's pads instead; none is assumed. "
                       "The package's own spreading and convection are not modelled and the split "
                       "is even, so individual pads can be over- or under-estimated.")
        else:
            out.append(f"Regulator heat ({', '.join(regs)}) goes into the copper at each "
                       "regulator's output pins, split evenly over those pads and each pad's share "
                       "over its copper layers, as a point in the grid cell that holds the pad centre "
                       "(KiPI's placement; regulator_heat: output_pads). The package's own spreading "
                       "and convection are not modelled, so temperatures at those pads are likely "
                       "overestimated: read them as an upper-bound estimate.")
    out += dissipation_lines(dissipation_text(options.dissipation_w))
    out.append(f"Grid: {nx} × {ny} cells of {cell_mm:.3g} mm ({cells} inside the board"
               f"{', automatic size' if options.grid_mm <= 0 else ''}) on {nl} copper layer"
               f"{'s' if nl != 1 else ''}. A cell is all copper or none, read at its centre: "
               "features narrower than a cell may be missed or widened. The copper of every net "
               f"spreads heat (k = {K_CU_W_MK:g} W/m·K).")
    out += laminate_lines(th.dielectrics)
    coatings = list(getattr(snap.stackup, "coatings", []) or [])
    if coatings:
        out.append("Coatings on the outer faces: " + ", ".join(
            f"{c.name.lower()} {c.thickness_mm * 1000:.3g} µm ({coating_k(c):g} W/m·K"
            f"{', where it prints' if 'silk' in c.name.lower() else ''})" for c in coatings) + ".")
    out.append("Board shape: the board outline." if snap.outline else
               "Board shape: no outline: the bounding box of the copper plus 1 mm.")
    pads = "its part's pads" if part else "its output pads"
    out.append("Not modelled: heat sinks, enclosures, mounting hardware and edge clamps (convection "
               f"only); part packages (a regulator's loss goes into the copper at {pads}; no "
               "junction temperature); transient heating.")
    heat = pad_heat(options.dissipation_w, options.regulator_heat, th.heat_by_kind)
    out.append("Board temperature is judged only against max_temp_c / max_rise_c: the hottest "
               "solved copper of each layer, its rise over the ambient. A layer over a limit fails "
               "even when the solve has not settled: the fail stands on the last iteration's "
               "temperatures, and the fail says whether they had settled; otherwise nothing is "
               "judged when the solve did not settle or ran one iteration, when the power tree did not "
               "converge, or when no copper path reaches a load (its heat is missing). The grid peak is "
               + ("shown: it can lie on laminate or on copper of a net that is not solved. With heat "
                  f"on all of a part's pads ({heat}), a limit it exceeds is not judged, never passed."
                  if heat else
                  "shown, not judged: it can lie on laminate or on copper of a net that is not solved."))
    return out


def _finish(board: Board, project: Project, setup, thickness: Dict[str, float], kt,
            first_drops: Dict[str, float], seconds: float, rise_c: Optional[float] = None) -> TreeResult:
    """KiPI's electro-thermal tree (``kt.thermal`` set) as a TreeResult with its board
    temperature, judged against the project's limits."""
    th: ThermalResult = kt.thermal
    options = project.thermal
    ambient = float(th.settings.ambient_c)
    settled = _settled(th.history, ambient, rise_c)
    heat = pad_heat(options.dissipation_w, options.regulator_heat, th.heat_by_kind)
    without = "" if rise_c is None else f" without the heat of {heat}"
    notes = _rho_notes(project, th, settled, without)
    out = convert_tree(board, project, setup, kt, seconds, thickness,
                       rho_note=notes)
    key_of = group_keys(project, kt)
    pads = _PadIndex(board.snapshot)

    maps = [TemperatureMap(int(lid), board.layer_name(lid), np.array(th.x, dtype=float),
                           np.array(th.y, dtype=float), np.array(th.temps[k], dtype=float))
            for k, lid in enumerate(th.layers)]
    rows = []
    for r in layer_temps(kt, board.snapshot):
        ref, num, dist = pads.nearest(r.x, r.y)
        rows.append(LayerTemperature(str(r.layer), float(r.t_max), float(r.rise), float(r.x), float(r.y),
                                     key_of.get(r.group, str(r.group)), None, ref, num, dist))
    k, i, j = (int(n) for n in np.unravel_index(np.nanargmax(th.temps), th.temps.shape))
    px, py, pt = float(th.x[j]), float(th.y[i]), float(th.temps[k, i, j])   # the grid peak
    peak_ref, peak_num, peak_dist = pads.nearest(px, py)
    cell_mm = float(th.x[1] - th.x[0]) if len(th.x) > 1 else float(options.grid_mm)
    cells = int(np.count_nonzero(~np.isnan(th.temps[0])))
    h_w_m2k = float(th.settings.h_w_mm2_k() * 1e6)
    drops = {ld.name: ld for ld in out.loads}
    temp = BoardTemperature(
        maps=maps, copper=rows, ambient_c=ambient, airflow_m_s=float(th.settings.airflow_m_s),
        h_w_m2k=h_w_m2k, grid_mm=cell_mm, grid_nx=len(th.x), grid_ny=len(th.y), grid_cells=cells,
        iterations=len(th.history), settled=settled,
        history=[{"iteration": int(h["iteration"]), "heat_w": float(h["heat_w"]),
                  "t_max_c": float(h["t_max"]), "dt_max_c": float(h["dt_max"])} for h in th.history],
        heat_w=float(th.heat_w), heat_by_kind_w={str(kind): float(w) for kind, w in th.heat_by_kind.items()},
        peak_c=float(pt), peak_x_mm=float(px), peak_y_mm=float(py),
        peak_layer=board.layer_name(th.layers[k]),
        peak_pad_ref=peak_ref, peak_pad_number=peak_num, peak_pad_distance_mm=peak_dist,
        loads=[{"name": name, "group": ld.group, "drop_ambient_v": float(first_drops.get(name, math.nan)),
                "drop_v": float(ld.drop_v)} for name, ld in drops.items()],
        load_heat=bool(options.load_heat), regulator_heat=str(options.regulator_heat),
        assumptions=_assumptions(board, options, th, out, h_w_m2k, cell_mm, cells,
                                 list(notes), regulator_parts(setup))
        + check_heat_shares(setup, options),
        warnings=dissipation_warnings(kt, board.snapshot, setup, th.settings, options.dissipation_w),
        dissipation_w=dict(options.dissipation_w), settle_rise_c=rise_c)
    out.warnings += temp.warnings
    if settled is False:
        last = th.history[-1]
        temp.warnings.append(
            f"Board temperature may not have settled: the last iteration still changed it by "
            f"{last['dt_max']:.2f} °C, more than {SETTLE_SHARE * 100:g} % of the "
            f"{last['t_max'] - ambient if rise_c is None else rise_c:.3g} °C peak rise"
            f"{without}; run more iterations.")
        out.warnings.append(temp.warnings[-1])        # the tree's too, as KiPI warns (cosim.py:308-311)
    out.thermal = temp
    apply_thermal_limits(out, options)
    return out


# ---------------------------------------------------------------------- cost and memory

# Above this many grid points the cells inside the board are counted from its area, not one
# by one (the estimate runs on the GUI thread).
EXACT_CELLS_MAX = 4_000_000


@dataclass(frozen=True)
class ThermalSize:
    """KiPI's thermal grid of a board before the model is built: the square cell, the grid,
    the cells inside the board and the copper layers; one unknown per cell and layer."""
    cell_mm: float
    nx: int
    ny: int
    cells: int                     # inside the board
    layers: int
    automatic: bool                # grid_mm 0: KiPI's automatic size
    exact: bool                    # counted cell by cell (False: board area / cell area)

    @property
    def unknowns(self) -> int:
        return self.cells * self.layers


def thermal_size(board: Board, options: ThermalOptions) -> ThermalSize:
    """The grid KiPI's ``BoardThermalModel`` will build (kipi/dc/thermal/model.py:194-203, the
    board shape of ``board_geometry``), without building it."""
    geom = board_geometry(board.snapshot)
    minx, miny, maxx, maxy = geom.bounds
    span = max(maxx - minx, maxy - miny)
    automatic = not options.grid_mm > 0
    d = max(span / 250.0, 0.2) if automatic else float(options.grid_mm)
    nx, ny = max(2, int(math.ceil((maxx - minx) / d))), max(2, int(math.ceil((maxy - miny) / d)))
    exact = nx * ny <= EXACT_CELLS_MAX
    if exact:
        X, Y = np.meshgrid(minx + (np.arange(nx) + 0.5) * d, miny + (np.arange(ny) + 0.5) * d)
        cells = int(np.count_nonzero(shapely.contains_xy(geom, X, Y)))
    else:
        cells = int(round(geom.area / d ** 2))
    return ThermalSize(d, nx, ny, cells, len(board.snapshot.stackup.copper), automatic, exact)


# Memory of KiPI's thermal model (its grid and one SuperLU factorization) above the process it
# is built in: the peak resident memory added by BoardThermalModel on plain square boards of 2
# to 10 copper layers (0.035 mm copper, 0.2 mm FR4), one fresh process each (macOS arm64,
# SuperLU): (copper layers, unknowns, MB). The laminate couples every cell, so the matrix is the
# full grid whatever the copper.
MEM_POINTS = ((2, 25_088, 62), (2, 100_352, 308), (2, 399_618, 1578), (4, 24_964, 99), (4, 79_524, 704),
              (4, 200_704, 1777), (6, 30_246, 200), (6, 119_286, 1206), (10, 25_000, 254),
              (10, 59_290, 804), (10, 148_840, 2297))
# Least-squares fit of those points, bytes = A · unknowns ** B · layers ** C: within -31 % to
# +20 % of each.
MEM_FIT_A, MEM_FIT_B, MEM_FIT_C = 95.9033, 1.2511, 0.9480
MEM_UNKNOWNS = (min(p[1] for p in MEM_POINTS), max(p[1] for p in MEM_POINTS))
MEM_LAYERS = (min(p[0] for p in MEM_POINTS), max(p[0] for p in MEM_POINTS))


def _size_text(n: float) -> str:
    return f"{n / 1e6:.0f} MB" if n < 1e9 else f"{n / 1e9:.3g} GB"


@dataclass(frozen=True)
class ThermalRam:
    bytes: float                   # the thermal model: its grid and one factorization
    total_bytes: Optional[float]   # this machine's memory; None when it can't be read
    risk: bool                     # it exceeds this machine's memory
    text: str


def thermal_ram_estimate(unknowns: float, layers: int, total_bytes: Optional[float]) -> ThermalRam:
    """Whether KiPI's thermal model of ``unknowns`` (cells × ``layers``) could exceed this
    machine's memory, from the fit of :data:`MEM_POINTS` (other boards may need more or less).
    The power tree's own meshes and factors come on top. With the thermal part of
    :mod:`coppernicus.engine.superlu_order` active (on, with SuperLU as KiPI's backend), the
    text says the fit overstates."""
    ram = _thermal_ram(unknowns, layers, total_bytes)
    if not superlu_order.active("thermal"):
        return ram
    return dataclasses.replace(ram, text=ram.text + (
        " The factorization runs in SuperLU's symmetric order, which takes less memory than KiPI's "
        "order this fit was measured with, so this overstates "
        f"({superlu_order.ENV}={superlu_order.OFF} restores KiPI's order)."))


def _thermal_ram(unknowns: float, layers: int, total_bytes: Optional[float]) -> ThermalRam:
    need = MEM_FIT_A * float(unknowns) ** MEM_FIT_B * float(layers) ** MEM_FIT_C
    outside = not (MEM_UNKNOWNS[0] <= unknowns <= MEM_UNKNOWNS[1]
                   and MEM_LAYERS[0] <= layers <= MEM_LAYERS[1])
    how = (f"estimated from a fit measured on synthetic square boards of {MEM_LAYERS[0]} to {MEM_LAYERS[1]} "
           f"copper layers and {MEM_UNKNOWNS[0]:,} to {MEM_UNKNOWNS[1]:,} unknowns with SuperLU, "
           "within about -30 % / +20 % of each"
           + ("; this solve is outside the measured range" if outside else "")
           + "; other boards may need more or less")
    head = (f"The board temperature's model ({int(unknowns):,} unknowns: its grid and one factorization) "
            f"needs about {_size_text(need)}")
    tail = " The power tree's own meshes and factors come on top."
    if not total_bytes:
        return ThermalRam(need, None, False, f"{head} ({how}); this machine's memory cannot be read.{tail}")
    if need > total_bytes:
        return ThermalRam(need, float(total_bytes), True, (
            f"{head}, more than this machine's {_size_text(total_bytes)} of memory ({how}), so it could "
            f"swap: a coarser grid (Grid, mm) lowers it.{tail}"))
    return ThermalRam(need, float(total_bytes), False,
                      f"{head} of this machine's {_size_text(total_bytes)} ({how}).{tail}")


def thermal_cost_text(size: ThermalSize, last: Optional[Dict[str, float]] = None) -> str:
    """A rough cost of an electro-thermal solve before it starts: KiPI's grid and its unknowns,
    and the time of the last electro-thermal solve on this computer (``last``: its
    ``seconds`` and ``unknowns``), shown as measured, not scaled."""
    how = "automatic" if size.automatic else "set"
    count = "inside the board" if size.exact else "inside the board (from its area)"
    text = (f"{size.nx} × {size.ny} cells of {size.cell_mm:.3g} mm ({how}), {size.cells:,} {count}, "
            f"× {size.layers} copper layers: {size.unknowns:,} unknowns")
    try:
        seconds, unknowns = float(last["seconds"]), int(float(last["unknowns"]))
    except (TypeError, KeyError, ValueError):
        return text + "; no earlier electro-thermal solve on this computer to compare with"
    return (text + f"; the last electro-thermal solve on this computer took {seconds:.2g} s for "
            f"{unknowns:,} unknowns")
