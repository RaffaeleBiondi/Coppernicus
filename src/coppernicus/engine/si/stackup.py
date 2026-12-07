"""SI stackup: per-dielectric epsilon_r and loss tangent, solder-mask properties and copper
constants, each value with where it came from and its typical range.

Why: KiPI's importer keeps epsilon_r per dielectric but drops ``loss_tangent``, and a solder mask
(``Coating``) has a thickness but no epsilon_r. The extractor needs both (D2, D6 of the design
spec), and a material sensitivity re-solves at the ends of each value's typical range.

Method: a second pass over the board file with KiPI's public s-expression helpers (as
:mod:`coppernicus.engine.kicad_fields` does). KiCad writes the stackup as ``(setup (stackup
(layer "NAME" (type ..) (thickness ..) (material ..) (epsilon_r ..) (loss_tangent ..)) ...))``;
see the KiCad board file format, dev-docs.kicad.org "Board File Format", Setup Section, "Stack Up
Settings" and "Stack Up Layer Settings". A dielectric made of several sublayers is written as
``(layer "dielectric N" <settings of the first> addsublayer <settings of the next> ...)``, the
form KiPI's own reader handles (kipi/sources/kicad_pcb/reader.py). An epsilon_r or loss_tangent
that is absent or not positive counts as not given.

Sources of a value (:class:`Material`): ``"board"`` (read from the file), ``"project"`` (an
override from the project settings, :func:`apply_overrides`) and ``"default"`` (:data:`DEFAULTS`,
each with a named citation and a typical range). Every default used is listed in
:attr:`SiStackup.assumptions`; nothing is guessed silently. Typical ranges are the span over
which a sensitivity run varies the value; where a range end is engineering judgement and not a
published figure, its citation says so.

Any board (:func:`board_si_stackup`, Task 1.8): a ``.kicad_pcb`` is read as above; any other
board (a KiPI snapshot, ODB++, HyperLynx) gives what KiPI's board model keeps: each
dielectric's thickness, material and epsilon_r (source "board" when KiPI read the stackup from
the file and the value is positive, else the cited default), never a loss tangent (the cited
default) and the solder masks' thicknesses, with the cited default epsilon_r. A board whose file
has no stackup (KiPI then makes up its thicknesses) gives no dielectrics, as a ``.kicad_pcb``
without one: nothing is guessed.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from kipi.core.model.board import BoardSnapshot
from kipi.sources.kicad_pcb.reader import KiCadFileError, load_tree
from kipi.sources.kicad_pcb.sexpr import child, children, number, value

from coppernicus.engine.board import Board, EngineError

_BOARD, _PROJECT, _DEFAULT = "board", "project", "default"


@dataclass(frozen=True)
class Material:
    """One material value: ``value``, its ``source`` ("board" | "project" | "default"), the
    ``citation`` (for a default: the named book, standard or datasheet; else where it was read)
    and the ``typical_range`` (low, high) over which it is varied for sensitivity."""

    value: float
    source: str
    citation: str
    typical_range: Tuple[float, float]


def _default(value_: float, rng: Tuple[float, float], citation: str) -> Material:
    return Material(value_, _DEFAULT, citation, rng)


#: Cited defaults (source "default"). FR-4 epsilon_r and loss tangent are at 1 GHz; the solder
#: mask epsilon_r is at 1 MHz (the vendor gives no 1 GHz value for that grade); each citation says so.
#: Every citation ships labelled UNVERIFIED (owner decision D17): the copper ones were written from
#: memory and not checked against the source; the laminate and mask ones were read from the vendors'
#: web pages but not cross-checked against an independent source (plan Task 6.7), and their range
#: ends are engineering judgement.
_UNCHECKED = ("UNVERIFIED (D17: not cross-checked against an independent source; range ends engineering "
              "judgement): ")
DEFAULTS: Dict[str, Material] = {
    "fr4_epsilon_r": _default(
        3.95, (3.8, 4.6),
        _UNCHECKED + "Isola FR406 laminate data sheet, read from the Isola Group web page for FR406 (typical "
        "values table, IPC-TM-650 methods): Dk 3.95 at 1 GHz (method 2.5.5.9); the same table gives "
        "4.00 at 100 MHz (2.5.5.3) and 3.92 at 5 and 10 GHz (2.5.5.5). FR-4 is a family: "
        "range ends are engineering judgement around that data sheet, not a standard's limits"),
    "fr4_loss_tangent": _default(
        0.0161, (0.012, 0.025),
        _UNCHECKED + "Isola FR406 laminate data sheet, read from the Isola Group web page for FR406 (typical "
        "values table, IPC-TM-650 methods): Df 0.0161 at 1 GHz (method 2.5.5.9); the same table "
        "gives 0.0130 at 100 MHz (2.5.5.3) and 0.0172 at 5 and 10 GHz (2.5.5.5). Range: "
        "lower end near the 100 MHz value, upper end engineering judgement for ordinary FR-4"),
    "solder_mask_epsilon_r": _default(
        4.3, (3.5, 4.6),
        _UNCHECKED + "Taiyo Ink PSR-4000 SP19A technical data sheet (PSR4000SP19A/CA40SP19A TD E): "
        "dielectric constant 4.3 initial, 4.6 after humidity conditioning, measured at 1 MHz (not 1 GHz) by "
        "Taiyo's own method, as read in a web search excerpt of that data sheet. Range ends are "
        "engineering judgement"),
    "copper_resistivity_ohm_m": _default(
        1.7241e-8, (1.68e-8, 2.0e-8),
        "UNVERIFIED (from memory, not checked against the documents): International Annealed Copper "
        "Standard, 100 % IACS = 58.0 MS/m = 1.7241e-8 ohm m at 20 degC (commonly cited as IEC 60028 "
        "and ASTM B193). Range: 1.68e-8 is the commonly quoted pure-copper value (CRC Handbook "
        "of Chemistry and Physics, also unverified); upper end engineering judgement for "
        "electroplated PCB copper"),
    "copper_tempco_per_k": _default(
        0.00393, (0.0038, 0.0040),
        "UNVERIFIED (from memory, not checked against the document): temperature coefficient of "
        "resistance of 100 % IACS copper at 20 degC, 0.00393 per K (commonly cited as ASTM B193). "
        "Range ends are engineering judgement"),
}


@dataclass(frozen=True)
class SubLayer:
    """One sublayer of a dielectric: thickness (mm), KiCad material name and its two values."""

    thickness_mm: float
    material: str
    epsilon_r: Material
    loss_tangent: Material


@dataclass(frozen=True)
class Dielectric:
    """A dielectric between two copper layers (``between``: upper, lower, KiCad names), as its
    sublayers from the upper copper down; ``name`` is KiCad's ("dielectric 1")."""

    name: str
    between: Tuple[str, str]
    sublayers: Tuple[SubLayer, ...]

    @property
    def thickness_mm(self) -> float:
        return sum(s.thickness_mm for s in self.sublayers)


@dataclass(frozen=True)
class SolderMask:
    """A solder mask on one side: ``layer`` is KiCad's name ("F.Mask"); ``thickness_mm`` is None
    when the file gives none."""

    layer: str
    thickness_mm: Optional[float]
    epsilon_r: Material


@dataclass(frozen=True)
class SiStackup:
    """The materials of a board for signal-integrity extraction (see the module docstring)."""

    dielectrics: Tuple[Dielectric, ...] = ()
    mask_top: Optional[SolderMask] = None
    mask_bottom: Optional[SolderMask] = None
    copper_resistivity_ohm_m: Material = field(default_factory=lambda: DEFAULTS["copper_resistivity_ohm_m"])
    copper_tempco_per_k: Material = field(default_factory=lambda: DEFAULTS["copper_tempco_per_k"])
    has_stackup: bool = True
    #: Stackup features that were dropped or defaulted while reading, one line each.
    warnings: Tuple[str, ...] = ()

    @classmethod
    def empty(cls) -> "SiStackup":
        """No board data at all: the copper constants only, at their defaults."""
        return cls(has_stackup=False)

    def copper_resistivity_at(self, temp_c: float) -> float:
        """Copper resistivity (ohm m) at ``temp_c``: rho20 (1 + alpha (T - 20 degC)), linear."""
        return self.copper_resistivity_ohm_m.value * (
            1.0 + self.copper_tempco_per_k.value * (temp_c - 20.0))

    @property
    def assumptions(self) -> List[str]:
        """One line per value that is a default, with its citation and range, and one when the
        file has no stackup. Empty when every value comes from the board or the project."""
        out: List[str] = []
        if not self.has_stackup:
            out.append("The board has no stackup section: no dielectric epsilon_r or loss tangent "
                       "is available from it")

        def line(what: str, m: Material, where: str) -> None:
            if m.source == _DEFAULT:
                lo, hi = m.typical_range
                out.append(f"{what} of {where} is a default, {m.value:g} (typical range {lo:g} to "
                           f"{hi:g}; frequency as in the citation): {m.citation}")
        for d in self.dielectrics:
            for i, s in enumerate(d.sublayers, start=1):
                where = f"{d.name} ({d.between[0]} to {d.between[1]})" + (
                    f" sublayer {i}" if len(d.sublayers) > 1 else "")
                line("epsilon_r", s.epsilon_r, where)
                line("loss tangent", s.loss_tangent, where)
        for mask in (self.mask_top, self.mask_bottom):
            if mask is not None:
                line("solder mask epsilon_r", mask.epsilon_r, mask.layer)
        line("copper resistivity", self.copper_resistivity_ohm_m, "the copper layers")
        line("copper temperature coefficient", self.copper_tempco_per_k, "the copper layers")
        return out


@dataclass(frozen=True)
class DielectricOverride:
    """A project value for the dielectric between two copper layers (KiCad names, upper first);
    it applies to every sublayer. None leaves a value as it is."""

    between: Tuple[str, str]
    epsilon_r: Optional[float] = None
    loss_tangent: Optional[float] = None


@dataclass(frozen=True)
class MaterialOverrides:
    """Project values (``si: materials:``); None leaves a value as it is."""

    dielectrics: Tuple[DielectricOverride, ...] = ()
    solder_mask_epsilon_r: Optional[float] = None
    copper_resistivity_ohm_m: Optional[float] = None
    copper_tempco_per_k: Optional[float] = None


def _project(old: Material, new: float, what: str, allow_zero: bool = False,
             citation: str = "project override", warnings: Optional[List[str]] = None) -> Material:
    """``new`` as a project value replacing ``old`` (its typical range kept); a value outside that
    range is appended to ``warnings`` (Task 1.1 minor: flagged, never refused)."""
    if not (new >= 0 if allow_zero else new > 0):
        raise EngineError(f"override of {what}: {new:g} must be "
                          f"{'not negative' if allow_zero else 'positive'}")
    lo, hi = old.typical_range
    if warnings is not None and not lo <= new <= hi:
        line = (f"{citation}: {what} = {new:g} lies outside its typical range {lo:g} to {hi:g} (used as "
                "given)")
        if line not in warnings:
            warnings.append(line)
    return Material(float(new), _PROJECT, citation, old.typical_range)


def apply_overrides(stackup: SiStackup, overrides: MaterialOverrides, *,
                    citation: str = "project override") -> SiStackup:
    """``stackup`` with the project's values, each marked source "project" with ``citation`` (a
    stackup variant names itself there, :mod:`coppernicus.engine.si.variants`). A dielectric the
    stackup does not have, or a value not positive, raises :class:`EngineError`; a value outside the
    typical range of the value it replaces is added to the stackup's warnings (Task 1.1 minor)."""
    warn: List[str] = list(stackup.warnings)

    def proj(old: Material, new: float, what: str, allow_zero: bool = False) -> Material:
        return _project(old, new, what, allow_zero, citation, warn)
    dielectrics = list(stackup.dielectrics)
    for ov in overrides.dielectrics:
        idx = [i for i, d in enumerate(dielectrics) if d.between == tuple(ov.between)]
        if not idx:
            have = ", ".join(f"{d.between[0]}..{d.between[1]}" for d in dielectrics) or "none"
            raise EngineError(f"override names the dielectric between {ov.between[0]} and "
                              f"{ov.between[1]}, which the board does not have (it has: {have})")
        d = dielectrics[idx[0]]
        where = f" of the dielectric between {d.between[0]} and {d.between[1]}"
        subs = tuple(replace(
            s,
            epsilon_r=proj(s.epsilon_r, ov.epsilon_r, "epsilon_r" + where) if ov.epsilon_r is not None
            else s.epsilon_r,
            loss_tangent=proj(s.loss_tangent, ov.loss_tangent, "loss_tangent" + where, allow_zero=True)
            if ov.loss_tangent is not None else s.loss_tangent) for s in d.sublayers)
        dielectrics[idx[0]] = replace(d, sublayers=subs)

    def mask(m: Optional[SolderMask]) -> Optional[SolderMask]:
        if m is None or overrides.solder_mask_epsilon_r is None:
            return m
        return replace(m, epsilon_r=proj(m.epsilon_r, overrides.solder_mask_epsilon_r,
                                         "solder mask epsilon_r"))
    if overrides.solder_mask_epsilon_r is not None and stackup.mask_top is None \
            and stackup.mask_bottom is None:
        raise EngineError("override of the solder mask epsilon_r, but the board stackup has no "
                          "solder mask layer to apply it to")
    rho, alpha = stackup.copper_resistivity_ohm_m, stackup.copper_tempco_per_k
    if overrides.copper_resistivity_ohm_m is not None:
        rho = proj(rho, overrides.copper_resistivity_ohm_m, "copper resistivity")
    if overrides.copper_tempco_per_k is not None:
        alpha = proj(alpha, overrides.copper_tempco_per_k, "copper temperature coefficient")
    mask_top, mask_bottom = mask(stackup.mask_top), mask(stackup.mask_bottom)
    return replace(stackup, dielectrics=tuple(dielectrics), mask_top=mask_top, mask_bottom=mask_bottom,
                   copper_resistivity_ohm_m=rho, copper_tempco_per_k=alpha, warnings=tuple(warn))


#: The warning for a solder mask the board gives no thickness (Task 1.1 minor): kept with thickness
#: None, which the extractor's conformal mask does not model (air over that surface).
_NO_MASK_THICKNESS = ("solder mask {}: the board gives no thickness: kept without one, so the extractor "
                      "does not model it (air over that surface) and its epsilon_r has no effect")


def _pick(node, head: str, what: str, name: str) -> Material:
    """The positive number of child ``head`` as a board value, else the cited default."""
    v = number(node, head, 0.0)
    if v > 0:
        return Material(v, _BOARD, f"board stackup, layer {name!r}", DEFAULTS[what].typical_range)
    return DEFAULTS[what]


def _groups(layer) -> List[list]:
    """The settings of a dielectric layer split at ``addsublayer`` (KiPI's reader does the same)."""
    groups: List[list] = [["layer"]]
    for c in layer[2:]:
        if c == "addsublayer":
            groups.append(["layer"])
        elif type(c) is list:
            groups[-1].append(c)
    return groups


def read_si_stackup(path) -> SiStackup:
    """The :class:`SiStackup` of the KiCad board at ``path`` (read only). Raises
    :class:`EngineError` for an unreadable file."""
    path = Path(path)
    try:
        root = load_tree(path)
    except (KiCadFileError, OSError) as e:
        raise EngineError(str(e)) from None
    setup = child(root, "setup")
    stack = child(setup, "stackup") if setup is not None else None
    if stack is None:
        return SiStackup(has_stackup=False)
    dielectrics: List[Dielectric] = []
    masks: Dict[str, SolderMask] = {}
    warnings: List[str] = []
    last_cu: Optional[str] = None
    pending: List[tuple] = []                  # (name, sublayers) waiting for the next copper
    for layer in children(stack, "layer"):
        if len(layer) < 2 or not isinstance(layer[1], str):
            continue
        name = layer[1]
        ltype = (value(layer, "type", "") or "").lower()
        if ltype == "copper":
            if last_cu is None and pending:
                warnings.append("dielectric layer(s) " + ", ".join(n for n, _ in pending)
                                + f" lie above the first copper layer ({name}) and are ignored")
            elif last_cu is not None:
                for dname, subs in pending:
                    dielectrics.append(Dielectric(dname, (last_cu, name), subs))
            pending, last_cu = [], name
        elif "solder mask" in ltype or name.lower().endswith(".mask"):
            # side by KiCad's name prefix ("F.Mask") or the type ("Top Solder Mask")
            side = "top" if (name.upper().startswith("F") or "top" in ltype) else "bottom"
            t = number(layer, "thickness", 0.0)
            if side in masks:
                warnings.append(f"a second {side} solder mask layer ({name}) is ignored; "
                                f"{masks[side].layer} is used")
                continue
            masks[side] = SolderMask(name, t if t > 0 else None,
                                     _pick(layer, "epsilon_r", "solder_mask_epsilon_r", name))
            if not t > 0:
                warnings.append(_NO_MASK_THICKNESS.format(name))
        elif name.startswith("dielectric") or ltype in ("core", "prepreg"):
            subs = tuple(
                SubLayer(number(g, "thickness", 0.0), value(g, "material", "") or "",
                         _pick(g, "epsilon_r", "fr4_epsilon_r", name),
                         _pick(g, "loss_tangent", "fr4_loss_tangent", name))
                for g in _groups(layer))
            if any(sub.thickness_mm <= 0 for sub in subs):
                warnings.append(f"{name} has a sublayer with no thickness (counted as 0 mm)")
            pending.append((name, subs))
        elif "silk" not in ltype and "paste" not in ltype and "silk" not in name.lower() \
                and "paste" not in name.lower():
            warnings.append(f"stackup layer {name!r} (type {ltype!r}) is not recognised and is ignored")
    if pending:
        warnings.append("dielectric layer(s) " + ", ".join(n for n, _ in pending)
                        + " lie below the last copper layer and are ignored")
    return SiStackup(tuple(dielectrics), masks.get("top"), masks.get("bottom"),
                     warnings=tuple(warnings))


# ---------------------------------------------------------------------- the default coupling window

#: The default coupling window, each side of a line, in units of h_near (the smallest dielectric
#: gap between the line's layer and an adjacent copper layer): task 0.3b's finding that an open
#: line needs about 30 h (15 h is not enough). Shared by the channel's reference nets and the
#: sections' coupling window.
DEFAULT_WINDOW_H_FACTOR = 30


def default_window_mm(board: Union[Board, BoardSnapshot], layer_id: int) -> float:
    """The default coupling window (each side) of a line on copper layer ``layer_id``:
    :data:`DEFAULT_WINDOW_H_FACTOR` x the smallest dielectric gap between that layer and an
    adjacent copper layer (from the board's copper z: the upper layer's bottom minus the lower
    layer's top), rounded to 1 µm. Raises :class:`EngineError` when the layer is not in the
    stackup or has no dielectric next to it."""
    snap = board.snapshot if isinstance(board, Board) else board
    copper = sorted(snap.stackup.copper, key=lambda c: c.index)
    idx = next((i for i, c in enumerate(copper) if c.id == layer_id), None)
    if idx is None:
        raise EngineError(f"copper layer id {layer_id} is not in the board's stackup")
    gaps = []
    if idx > 0:
        gaps.append(copper[idx - 1].z_bottom_mm - copper[idx].z_top_mm)
    if idx + 1 < len(copper):
        gaps.append(copper[idx].z_bottom_mm - copper[idx + 1].z_top_mm)
    gaps = [g for g in gaps if g > 0.0]
    if not gaps:
        raise EngineError(f"no dielectric next to {copper[idx].name}: give the window in mm")
    return round(DEFAULT_WINDOW_H_FACTOR * min(gaps), 3)


# ---------------------------------------------------------------------- any board (Task 1.8)

def board_si_stackup(board: Union[Board, BoardSnapshot]) -> SiStackup:
    """The :class:`SiStackup` of ``board``: :func:`read_si_stackup` of its file when it is a
    ``.kicad_pcb``, else built from KiPI's board model (module docstring "Any board"). Raises
    :class:`EngineError` for a KiCad file that cannot be read."""
    path = board.path if isinstance(board, Board) else None
    if path is not None and Path(path).suffix.lower() == ".kicad_pcb":
        return read_si_stackup(path)
    snap = board.snapshot if isinstance(board, Board) else board
    st = snap.stackup
    names = {c.id: c.name for c in st.copper}
    if not st.from_board:                  # KiPI made the stackup up: no thickness to trust
        return SiStackup(has_stackup=False)
    warnings: List[str] = []
    dielectrics: List[Dielectric] = []
    for i, d in enumerate(st.dielectrics, start=1):
        upper, lower = names.get(d.above_layer), names.get(d.below_layer)
        if upper is None or lower is None:
            warnings.append(f"dielectric {i} ({d.thickness_mm:g} mm) is not between two copper layers "
                            "and is ignored")
            continue
        where = f"board model, dielectric {i} ({upper} to {lower})"
        eps = (Material(float(d.epsilon_r), _BOARD, where, DEFAULTS["fr4_epsilon_r"].typical_range)
               if d.epsilon_r > 0 else DEFAULTS["fr4_epsilon_r"])
        dielectrics.append(Dielectric(f"dielectric {i}", (upper, lower),
                                      (SubLayer(float(d.thickness_mm), d.material or "", eps,
                                                DEFAULTS["fr4_loss_tangent"]),)))
    masks: Dict[str, SolderMask] = {}
    for c in st.coatings:
        if c.kind == "mask" and c.side in ("top", "bottom") and c.side not in masks:
            name = "F.Mask" if c.side == "top" else "B.Mask"
            masks[c.side] = SolderMask(name, c.thickness_mm if c.thickness_mm > 0 else None,
                                       DEFAULTS["solder_mask_epsilon_r"])
            if not c.thickness_mm > 0:
                warnings.append(_NO_MASK_THICKNESS.format(name))
    return SiStackup(tuple(dielectrics), masks.get("top"), masks.get("bottom"),
                     has_stackup=bool(dielectrics), warnings=tuple(warnings))
