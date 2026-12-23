"""IBIS model assembly of one board pin (task 3.2; spec A2 "IBIS driver", A12, D8, D12).

What it does: given the parsed index of a .ibs file (``parser.IbisIndex``), a [Component] of it and a
board pad number, :func:`assemble_pin` finds everything a driver or receiver of that pad needs at one
corner, as plain data, without building a circuit or extracting Ku/Kd:

* the buffer: the [Model] named by the pad's [Pin] row or by the project (a [Model] or a [Model
  Selector] name), parsed and resolved at the corner (``driver.resolve_buffer``); a [Model
  Selector] gives its first entry unless the project names another (the first entry is the
  default: the design spec's IBIS research notes, ``ModelSelector.default_model_name``); the other
  entries are listed as the alternatives (the buffer sweep of task 3.6);
* the package: lumped R, L, C of the pad by IBIS 8.0 section 7.2 precedence, [Package Model] (the
  [Define Package Model]'s diagonal, in the .ibs or an external .pkg) > [Pin] R/L/C > [Package]
  (``driver.package_for_pin``, which also warns that the package model's mutual terms are ignored
  in 0.6). A package model the project names is looked up in the project's .pkg files first, then
  in the .ibs (the .pkg the project names wins: ``SiModel``); one no file defines is an issue
  (``ibis_unknown_package_model``, with the package models the files define as candidates), never
  a silent fallback, and the component's own [Package Model] is kept for the package shown;
* the input thresholds and the [Model Spec] entries with their citation (file, component, model,
  keyword, column): Vinh/Vinl by the rules already in ``coppernicus.si_verdicts`` ([Model Spec]
  Vinh/Vinl override the [Model] ones; NA min/max = typ; absent = no thresholds, the IBIS default
  0.8/2.0 V is not manufacturer data, D8 refinement);
* the reduced-accuracy flags of the model as a driver (one waveform, or [Ramp] only, for an edge at
  the corner: the cases ``driver.extract_switching`` closes with Kd = 1 - Ku), counted from the
  waveform tables with data at the corner, and the file's own [Ramp] against its waveform tables
  (``driver.ramp_consistency``; a disagreement is a warning);
* what was assumed and found (``assumptions``, ``warnings``); the package's and the buffer's own
  notes stay in ``package`` and ``buffer`` (the driver element carries them when it is built).

Ball-to-pad mapping (spec A12): the pad number is matched to a [Pin] name; when the component's [Pin]
lists none of the part's pads (checked against the footprint's pads, ``board_pins``, or else against
the [Pin Numbers] of the package model the project names) it lists pseudo-pins (one row per buffer
or I/O standard, as a real vendor file did, A12) or another package: no pad is mapped through it,
the user assigns the buffer (an issue lists the candidates when none is named; nothing is guessed),
and the package comes from the package model's [Pin Numbers] (pad number = ball name) or else from
the file's [Package], with the A12 warning that this is the file's default package, possibly not
the part's. With neither the footprint's pads nor a package model the [Pin] names are taken as the
pad numbers, said in the assumptions. When the footprint's pads and [Pin] disagree (beyond the pins
used) a warning says the file's package differs from the part, naming both sides.

Corner pairing of [Package] (coordinator's ruling, Step D review I, conservative): by MAGNITUDE, as
C_comp (IBIS 8.0 section 9: large values with slow/weak): the min (slow/weak) corner takes the larger
of the min/max columns, the max (fast/strong) corner the smaller, typ the typ column, each of R, L,
C on its own (``driver.package_for_pin``'s pairing; ``package_columns`` reports the column each
took, "typ" for an NA min/max), stated in the package's assumptions. A file whose max column is
below its min column is paired by the values, with a warning. [Pin] R/L/C and package-model
matrices have one value (no corners).

Never an exception for the file's content: an unknown component or model, a package model the
project names that no file defines, a POWER/GND/NC pad, a pad the file does not map without a named
buffer, an unsupported or unusable model, an unusable package are :class:`AssemblyIssue` entries
(code, message naming the file and component, candidates, hint) and ``AssembledPin.ok`` is False.
Only a corner outside typ/min/max (a caller's mistake) raises ``ValueError``.

Units: [Model Spec] entries carry their unit in ``unit`` ("V", "s", "ohm", "F", "A", "V*s"), by the
subparameter's definition in the IBIS [Model Spec] keyword; the later dynamic-overshoot keys
D_overshoot_area_h/l (V*s) and D_overshoot_ampl_h/l (V) are UNVERIFIED against the 8.0 text. The
values are those the parser read, in SI base units.

Sources: IBIS Version 8.0 (ibis.org/ver8.0) sections 5 ([Pin], [Package], [Model Selector]), 6.1
([Model], [Model Spec], waveforms), 7.2 ([Package Model] precedence), 9 (corners), as the parser,
the driver and the design spec cite them (this module did not re-read the specification's text);
IBIS 4.2 [Model Spec] usage rules as quoted in ``coppernicus.si_verdicts``.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Collection, Iterable, Optional, Sequence

import numpy as np

from coppernicus import si_verdicts

from .driver import (
    CORNERS,
    DRIVER_TYPES,
    ECL_REASON,
    EDGES,
    RECEIVER_TYPES,
    Buffer,
    IbisDriverError,
    LumpedPackage,
    RampCheck,
    package_for_pin,
    ramp_consistency,
    resolve_buffer,
)
from .model import Component, Model, PackageModel, Pin
from .parser import IbisIndex

#: [Pin] model names that are not buffers: the reserved words POWER, GND, NC of [Pin] (IBIS 8.0
#: section 5) and CIRCUITCALL ([Circuit Call], not supported in 0.6). Matched in any case: a choice
#: (UNVERIFIED that the specification makes them case-insensitive; a buffer named so is unlikely).
NOT_BUFFERS = ("POWER", "GND", "NC", "CIRCUITCALL")
#: Names listed in a message before "...".
MAX_LISTED = 8

_V = "V"
_SPEC_UNITS = {
    **{k: _V for k in ("vinh", "vinl", "vinh+", "vinh-", "vinl+", "vinl-", "s_overshoot_high",
                       "s_overshoot_low", "d_overshoot_high", "d_overshoot_low", "d_overshoot_ampl_h",
                       "d_overshoot_ampl_l", "pulse_high", "pulse_low", "vmeas", "vref", "vref_rising",
                       "vref_falling", "vmeas_rising", "vmeas_falling", "weak_v")},
    "d_overshoot_time": "s", "pulse_time": "s",
    "d_overshoot_area_h": "V*s", "d_overshoot_area_l": "V*s",
    **{k: "ohm" for k in ("rref", "rref_rising", "rref_falling", "rref_diff", "weak_r")},
    **{k: "F" for k in ("cref", "cref_rising", "cref_falling", "cref_diff")},
    "weak_i": "A",
}


# ------------------------------------------------------------------------------------ results

@dataclass(frozen=True)
class Citation:
    """Where a value comes from: the IBIS ``file`` (its name), ``component``, ``model``, ``keyword``
    ("[Model Spec] Vinh", "[Model] Vinl") and ``column`` ("typ" | "min" | "max"; "" for a
    [Model] scalar, which has no column)."""

    file: str
    component: str
    model: str
    keyword: str
    column: str = ""

    def text(self) -> str:
        return (f"IBIS {self.file}, component {self.component}, model {self.model}, {self.keyword}"
                + (f" ({self.column} column)" if self.column else ""))


@dataclass(frozen=True)
class CitedValue:
    """A value of the file at the corner, its unit, and its citation."""

    name: str
    value: float
    unit: str
    citation: Citation


@dataclass(frozen=True)
class ModelSpecEntry:
    """One [Model Spec] subparameter: the file's typ/min/max (None = NA) in ``unit``; ``value`` at the
    corner (an NA min/max column takes typ, ``column`` then "typ"; None and "" when typ is NA too)."""

    name: str
    unit: str
    typ: Optional[float]
    min: Optional[float]
    max: Optional[float]
    value: Optional[float]
    column: str
    citation: Citation


@dataclass(frozen=True)
class SelectorChoice:
    """The [Model Selector] of the pin: its ``entries`` ((model name, description), ...), the default
    (first) entry, the model used and who chose it ("default" or "project")."""

    name: str
    default_model: str
    entries: tuple
    chosen_model: str
    chosen_by: str


@dataclass(frozen=True)
class AssemblyIssue:
    """Why a pin cannot be (fully) assembled: ``code`` (see the module docstring), the message (names
    the file and component), the ``candidates`` the user may choose from, and a ``hint``."""

    code: str
    message: str
    file: str
    component: str
    pin: str
    candidates: tuple = ()
    hint: str = ""


@dataclass(frozen=True, eq=False)
class AssembledPin:
    """One board pad of an IBIS component at one corner (module docstring).

    ``pin_layout``: "balls" ([Pin] lists the part's pads), "pseudo_pins" (it lists none of them:
    pseudo-pins or another package, A12), "unchecked" (nothing to check it against), "unrecognised"
    (no [Pin] rows: an issue), "" (not reached).
    ``pin_mapping``: "pin" (a [Pin] row), "package_pin_numbers" (the package model's [Pin Numbers]),
    "none" (neither: the file's [Package]), "" (not reached). ``model_from``: "[Pin]" or "project".
    ``model`` and ``buffer`` are None unless the buffer is usable; ``package`` None unless the package
    is; ``package_model``: the package model used for it ("" none). ``package_columns``: for each of
    R, L, C taken from [Package], the column used at this corner (("R", "max"), ...; "typ" for an NA
    min/max), () when [Package] gave nothing.
    ``thresholds`` / ``overshoot``: as ``si_verdicts`` judges them; ``vinl`` / ``vinh`` the same values
    with the component in their citation."""

    file: str
    component: str
    pin: str
    corner: str
    pin_layout: str = ""
    pin_mapping: str = ""
    ibis_pin: Optional[str] = None
    signal_name: Optional[str] = None
    model_name: str = ""
    model_from: str = ""
    model: Optional[Model] = None
    buffer: Optional[Buffer] = None
    can_drive: bool = False
    can_receive: bool = False
    selector: Optional[SelectorChoice] = None
    alternatives: tuple = ()
    package: Optional[LumpedPackage] = None
    package_model: str = ""
    package_columns: tuple = ()
    thresholds: Optional[si_verdicts.Thresholds] = None
    overshoot: Optional[si_verdicts.OvershootLimits] = None
    vinl: Optional[CitedValue] = None
    vinh: Optional[CitedValue] = None
    model_spec: tuple = ()
    ramp_checks: tuple = ()
    reduced_accuracy_reasons: tuple = ()
    issues: tuple = ()
    assumptions: tuple = ()
    warnings: tuple = ()

    @property
    def ok(self) -> bool:
        return not self.issues

    @property
    def reduced_accuracy(self) -> bool:
        return bool(self.reduced_accuracy_reasons)

    @property
    def all_warnings(self) -> tuple:
        """This pin's warnings, then its package's and its buffer's."""
        return (self.warnings + (self.package.warnings if self.package else ())
                + (self.buffer.warnings if self.buffer else ()))


class AssemblyCache:
    """Parsed models and package models kept across :func:`assemble_pin` calls on the same index
    objects (a model is parsed once, not once per pin); keyed by the index object, held alive here."""

    def __init__(self) -> None:
        self._models: dict = {}
        self._packages: dict = {}

    def model(self, index: IbisIndex, name: str) -> Model:
        key = (id(index), name)
        if key not in self._models:
            self._models[key] = (index, index.parse_model(name, on_error="collect"))
        return self._models[key][1]

    def package_model(self, name: str, indexes: Iterable[IbisIndex]) -> Optional[PackageModel]:
        """The [Define Package Model] ``name`` from the first index defining it (as
        ``driver.find_package_model``, but a broken one is returned listed unsupported, not raised)."""
        for index in indexes:
            if name in index.packages:
                key = (id(index), name)
                if key not in self._packages:
                    self._packages[key] = (index, index.parse_package_model(name, on_error="collect"))
                return self._packages[key][1]
        return None


# ----------------------------------------------------------------------------------- assembly

def _check_corner(corner: str) -> None:
    if corner not in CORNERS:
        raise ValueError(f"corner must be one of {', '.join(CORNERS)}, got {corner!r}")


def _names(items: Sequence[str]) -> str:
    shown = ", ".join(items[:MAX_LISTED])
    return shown + (", ..." if len(items) > MAX_LISTED else "")


def buffer_candidates(index: IbisIndex) -> tuple:
    """The names a user may assign as a buffer: every [Model Selector], then every [Model] the index
    does not list unsupported, in file order."""
    return tuple(index.model_selectors) + tuple(n for n, ref in index.models.items()
                                                if not ref.unsupported_reasons)


def assemble_pin(index: IbisIndex, component: Optional[str], pin: str, *, corner: str,
                 model_name: Optional[str] = None, package_model: Optional[str] = None,
                 package_indexes: Sequence[IbisIndex] = (), board_pins: Optional[Collection[str]] = None,
                 cache: Optional[AssemblyCache] = None) -> AssembledPin:
    """Assemble board pad ``pin`` of ``component`` (None or "": the file's only one) of the .ibs
    ``index`` at ``corner`` ("typ" | "min" | "max").

    ``model_name``: the project's buffer (a [Model] or [Model Selector] name; None: the pad's [Pin]
    row); ``package_model``: the project's [Define Package Model] name, looked up in
    ``package_indexes`` (the indexes of the project's .pkg files) and then in ``index`` (none
    defines it: an ``ibis_unknown_package_model`` issue); None: the component's [Package Model], if
    any, looked up in ``index`` and then in ``package_indexes``; ``board_pins``: the pad numbers of
    the part's footprint (checks the [Pin] layout, A12); ``cache``: an :class:`AssemblyCache` to
    reuse parsed models across calls. Problems of the file's content are issues in the result
    (module docstring), never raised."""
    _check_corner(corner)
    cache = cache if cache is not None else AssemblyCache()
    file = index.file
    out: dict = {"file": file, "component": component or "", "pin": pin, "corner": corner}
    issues: list = []
    notes: list = []
    warns: list = []

    def done() -> AssembledPin:
        return AssembledPin(**out, issues=tuple(issues), assumptions=tuple(notes), warnings=tuple(warns))

    comp = _find_component(index, component, pin, issues)
    if comp is None:
        return done()
    c_name = out["component"] = comp.name
    where = f"component {c_name} of IBIS {file}"

    def issue(code: str, message: str, candidates: tuple = (), hint: str = "") -> None:
        issues.append(AssemblyIssue(code, message, file, c_name, pin, tuple(candidates), hint))

    # -- the package model and the [Pin] layout
    comp_pm = comp.package_model_name or ""
    named, pm, by_project = comp_pm, None, False
    if package_model:
        found = cache.package_model(package_model, [*package_indexes, index])
        if found is not None:
            named, pm, by_project = package_model, found, True
            if comp_pm and package_model != comp_pm:
                warns.append(f"the project's package model {package_model} replaces the [Package Model] "
                             f"{comp_pm} of {where}")
        else:
            files = [index.file, *(i.file for i in package_indexes)]
            if comp_pm == package_model:
                own = " (the component's own [Package Model] names it too)"
            else:
                own = f" (the component's own [Package Model] is {comp_pm})" if comp_pm else ""
            candidates = tuple(dict.fromkeys(n for i in (index, *package_indexes) for n in i.packages))
            imp = (f"import the .pkg file that defines {package_model} (coppernicus si ibis import) and name "
                   "it as the model's package pkg")
            # Step E fix M7: the hint by case (no candidates: say none is defined)
            if candidates:
                hint = f"name one of {', '.join(candidates)} as the model's package model, or {imp}"
            else:
                hint = f"the files given define no package model at all: {imp}"
            issue("ibis_unknown_package_model",
                  f"the package model {package_model} the project names for pad {pin} (si: models: package: "
                  f"model) is defined in none of the files given ({', '.join(files)}); it is never replaced "
                  f"silently{own}", candidates, hint=hint)
    if pm is None and named:
        pm = cache.package_model(named, [index, *package_indexes])
    pkg_pins = frozenset(pm.pin_numbers) if pm is not None and not pm.unsupported else None
    pads = frozenset(p for p in board_pins if p) if board_pins is not None else frozenset()
    rows = {p.pin_name: p for p in comp.pins}
    if not rows:
        out["pin_layout"] = "unrecognised"
        issue("ibis_pin_layout_unrecognised", f"{where} has no [Pin] rows: no pad can be mapped to a buffer",
              hint="check the file (a component lists its pins in [Pin]) or use another one")
        return done()
    layout = _layout(rows, pads, pkg_pins, named, where, pin, notes, warns)
    out["pin_layout"] = layout
    row = rows.get(pin) if layout != "pseudo_pins" else None
    if row is not None:
        mapping = "pin"
        out.update(ibis_pin=row.pin_name, signal_name=row.signal_name)
    elif pkg_pins is not None and pin in pkg_pins:
        mapping = "package_pin_numbers"
        notes.append(f"pad {pin}: mapped through the [Pin Numbers] of package model {named} (the pad "
                     "number is the ball name, spec A12)")
    else:
        mapping = "none"
    out["pin_mapping"] = mapping

    # -- the buffer
    if row is not None and row.model_name.upper() in NOT_BUFFERS:
        issue("ibis_not_a_buffer", f"pad {pin} is a {row.model_name} pin in [Pin] of {where}: it has no "
              "buffer", hint="check the pin, or whether the file describes your part's package")
    elif row is None and not model_name:
        why = (f"its [Pin] lists none of {_ref_words(pads, named)} (pseudo-pins, one row per buffer, rather "
               "than package balls, spec A12; or another package)" if layout == "pseudo_pins"
               else "it is not in its [Pin]")
        issue("ibis_buffer_needed", f"the buffer of pad {pin} cannot be taken from {where}: {why}; it is "
              "never guessed", buffer_candidates(index),
              hint="name the pad's buffer (the driver's or receiver's buffer, one of the candidates)")
    else:
        _buffer(index, row, model_name, corner, cache, out, issue, notes, warns, where, pin)

    # -- the package
    _package(comp, row, pin, corner, named, pm, by_project, mapping, where, out, issue)
    return done()


def _find_component(index: IbisIndex, component: Optional[str], pin: str,
                    issues: list) -> Optional[Component]:
    names = tuple(c.name for c in index.components)
    if component:
        for c in index.components:
            if c.name == component:
                return c
        message = f"IBIS {index.file} has no component {component}"
    elif len(names) == 1:
        return index.components[0]
    elif not names:
        message = f"IBIS {index.file} has no [Component]"
    else:
        message = f"IBIS {index.file} has {len(names)} components and none is named"
    issues.append(AssemblyIssue("ibis_unknown_component", message, index.file, component or "", pin, names,
                                "name the component of the model (one of the candidates)"))
    return None


def _ref_words(pads: frozenset, named: str) -> str:
    return "your footprint's pads" if pads else f"the [Pin Numbers] of package model {named}"


def _layout(rows: dict, pads: frozenset, pkg_pins: Optional[frozenset], named: str, where: str, pin: str,
            notes: list, warns: list) -> str:
    """The component's [Pin] layout against the part (module docstring) and its notes/warnings."""
    names = frozenset(rows)
    ref = pads or pkg_pins
    if pads and pin not in pads:
        warns.append(f"pad {pin} is not a pad of the footprint given")
    if pads and pkg_pins is not None and pads != pkg_pins:
        warns.append(f"package model {named}'s [Pin Numbers] differ from your footprint's pads: "
                     + _difference(pads, pkg_pins, "[Pin Numbers]") + ": it may describe another package")
    if not ref:
        notes.append(f"{where}: its [Pin] names are taken as your part's pad numbers (not checked: neither "
                     "the footprint's pads nor a package model's [Pin Numbers] were given)")
        return "unchecked"
    if not names & ref:
        notes.append(f"{where}: its [Pin] lists none of {_ref_words(pads, named)}: pseudo-pins (one row per "
                     "buffer or I/O standard rather than package balls, spec A12) or another package; no pad "
                     "is mapped through it")
        return "pseudo_pins"
    if pads and names != pads:
        warns.append(f"the file's package differs from your part (spec A12): {where}: "
                     + _difference(pads, names, "[Pin]") + "; a [Pin] row may not describe your pad: check "
                     "the part, or give the part's .pkg as the model's package")
    return "balls"


def _difference(pads: frozenset, names: frozenset, what: str) -> str:
    not_in_file = sorted(pads - names)
    not_on_board = sorted(names - pads)
    parts = []
    if not_in_file:
        parts.append(f"{len(not_in_file)} pad(s) of your footprint are not in {what} ({_names(not_in_file)})")
    if not_on_board:
        parts.append(f"{len(not_on_board)} {what} name(s) are not pads of your footprint "
                     f"({_names(not_on_board)})")
    return "; ".join(parts)


def _buffer(index: IbisIndex, row: Optional[Pin], model_name: Optional[str], corner: str,
            cache: AssemblyCache, out: dict, issue, notes: list, warns: list, where: str, pin: str) -> None:
    """The buffer of the pad: the selector choice, the parsed model, its resolution at the corner, the
    thresholds and [Model Spec] entries, the reduced-accuracy flags."""
    requested = model_name or row.model_name
    out["model_from"] = "project" if model_name else "[Pin]"
    sels = index.model_selectors
    row_sel = sels.get(row.model_name) if row is not None else None
    row_entries = [e.model_name for e in row_sel.entries] if row_sel is not None else []
    sel, chosen_by = None, "default"
    if requested in sels:
        sel = sels[requested]
        chosen = sel.default_model_name
    elif row_sel is not None and requested in row_entries:
        sel, chosen = row_sel, requested
        chosen_by = "project" if model_name else "default"
    else:
        chosen = requested
    if sel is not None:
        entries = tuple((e.model_name, e.description) for e in sel.entries)
        out["selector"] = SelectorChoice(sel.name, sel.default_model_name, entries, chosen, chosen_by)
        out["alternatives"] = tuple(dict.fromkeys(m for m, _ in entries if m != chosen))
        notes.append(f"[Model Selector] {sel.name} of IBIS {index.file} (the first entry is the default): "
                     f"{chosen}, "
                     + ("its default" if chosen_by == "default" else "named by the project")
                     + (f"; alternatives {', '.join(out['alternatives'])}" if out["alternatives"] else ""))
    if model_name and row is not None and chosen != row.model_name and chosen not in row_entries:
        warns.append(f"the project's buffer {model_name} differs from the [Pin] model {row.model_name} of "
                     f"pin {pin} ({where}): the project's is used")
    out["model_name"] = chosen
    if chosen not in index.models:
        via = f" (the default entry of [Model Selector] {sel.name})" if sel is not None else ""
        issue("ibis_unknown_model", f"IBIS {index.file} has no [Model] {chosen}{via}",
              buffer_candidates(index),
              hint="name one of the file's buffers (the candidates)")
        return
    model = cache.model(index, chosen)
    if model.unsupported:
        failed = any(d.severity == "error" for d in model.diagnostics)
        issue("ibis_model_error" if failed else "ibis_model_unsupported",
              f"model {chosen} of IBIS {index.file} " + ("could not be read" if failed else
                                                          "cannot be simulated in 0.6")
              + f": {'; '.join(model.unsupported)}", buffer_candidates(index),
              hint="choose another buffer (the candidates)")
        return
    try:
        buffer = resolve_buffer(model, corner)
    except IbisDriverError as e:
        issue("ibis_model_error", f"model {chosen} of IBIS {index.file}: {e}", buffer_candidates(index),
              hint="choose another buffer (the candidates)")
        return
    kind = model.model_type.lower()
    out.update(model=model, buffer=buffer, can_drive=kind in DRIVER_TYPES, can_receive=kind in RECEIVER_TYPES)
    _cited(index.file, out["component"], model, corner, out, notes, warns)
    if out["can_drive"]:
        _driver_flags(model, buffer, corner, out, warns)


def _cited(file: str, component: str, model: Model, corner: str, out: dict, notes: list,
           warns: list) -> None:
    """Vinh/Vinl, the overshoot limits and every [Model Spec] entry with their citations. Vinl/Vinh
    that ``si_verdicts`` refuses (Vinl not below Vinh) are a warning and no thresholds: the levels are
    then not judged, the buffer is still usable."""
    try:
        th, th_notes = si_verdicts.ibis_thresholds(model, file=file, corner=corner)
    except ValueError as e:
        th, th_notes = None, ()
        warns.append(f"IBIS {file}, component {component}, model {model.name}: its Vinl/Vinh at the {corner} "
                     f"corner cannot judge levels ({e}): no thresholds from the model (not judged, D8)")
    notes.extend(th_notes)
    if th is not None:
        out["thresholds"] = th
        for name, value, src in (("Vinl", th.vinl_v, th.vinl_source), ("Vinh", th.vinh_v, th.vinh_source)):
            out[name.lower()] = CitedValue(name, float(value), _V,
                                           Citation(file, component, model.name, src.keyword, src.corner))
    limits = si_verdicts.ibis_overshoot_limits(model, file=file, corner=corner)
    if limits is not None:
        out["overshoot"] = limits
        notes.extend(n for n in limits.notes if n not in notes)
    entries, typ_used = [], []
    for key, c in model.model_spec.items():
        value, column = getattr(c, corner), corner
        if value is None and corner != "typ":
            value, column = c.typ, "typ"
            typ_used.append(key)
        if value is None:
            column = ""
        entries.append(ModelSpecEntry(key, model_spec_unit(key), c.typ, c.min, c.max,
                                      None if value is None else float(value), column,
                                      Citation(file, component, model.name, f"[Model Spec] {key}", column)))
    out["model_spec"] = tuple(entries)
    if typ_used:
        notes.append(f"IBIS {file}, model {model.name}: [Model Spec] {', '.join(typ_used)} NA in the "
                     f"{corner} column: the typ value is listed (NA means the typical value)")


def model_spec_unit(name: str) -> str:
    """The unit of [Model Spec] subparameter ``name`` (any case): "V", "s", "ohm", "F", "A" or "V*s"
    (module docstring); "" for a subparameter this module does not know."""
    return _SPEC_UNITS.get(name.lower(), "")


@dataclass(frozen=True)
class DriverFlags:
    """A driver model's flags at one corner (:func:`driver_flags`): ``can_drive`` False when an edge
    has neither a waveform with data at the corner nor a [Ramp]; the reduced-accuracy reasons; the
    [Ramp] consistency checks (``driver.RampCheck``); the warnings (an edge that cannot drive, a file
    inconsistent with itself)."""

    can_drive: bool
    reduced_accuracy_reasons: tuple
    ramp_checks: tuple
    warnings: tuple


def driver_flags(model: Model, buffer: Buffer, corner: str) -> DriverFlags:
    """Reduced accuracy as a driver (one waveform or [Ramp] only for an edge at the corner, as the
    extraction closes it with Kd = 1 - Ku) and the file's own [Ramp] against its waveforms, for the
    resolved ``buffer`` of ``model`` at ``corner``: what :func:`assemble_pin` reports for a driver."""
    out: dict = {"can_drive": True}
    warns: list = []
    _driver_flags(model, buffer, corner, out, warns)
    return DriverFlags(out["can_drive"], out["reduced_accuracy_reasons"], out["ramp_checks"], tuple(warns))


def _driver_flags(model: Model, buffer: Buffer, corner: str, out: dict, warns: list) -> None:
    """Reduced accuracy as a driver (one waveform or [Ramp] only for an edge at the corner, as the
    extraction closes it with Kd = 1 - Ku; an ECL model: always, ``driver.ECL_REASON``) and the file's own
    [Ramp] against its waveforms."""
    reasons, checks = [], []
    for edge in EDGES:
        tag = f"model {model.name!r} {edge} edge at the {corner} corner"
        tables = model.rising_waveforms if edge == "rising" else model.falling_waveforms
        usable = sum(1 for w in tables
                     if np.count_nonzero(~np.isnan(np.asarray(getattr(w, f"v_{corner}_v"), float))) >= 2)
        if usable == 0:
            if model.ramp is None:
                warns.append(f"{tag}: no waveform with data at this corner and no [Ramp]: it cannot drive")
                out["can_drive"] = False
                continue
            reasons.append(f"{tag}: [Ramp] only (no waveform with data at this corner): as a driver, Ku and "
                           "Kd from the [Ramp] slope with Kd = 1 - Ku assumed")
            continue
        if buffer.ecl:
            reasons.append(f"{tag}: as a driver, {ECL_REASON}")
        elif usable == 1:
            reasons.append(f"{tag}: one waveform only: as a driver, Ku and Kd from one KCL equation with "
                           "Kd = 1 - Ku assumed (IBIS 8.0 section 6.1: two waveforms per edge are needed for "
                           "accurate modeling in most cases)")
        check: Optional[RampCheck] = ramp_consistency(model, buffer, edge)
        if check is not None:
            checks.append(check)
            if not check.consistent:
                warns.append(f"{tag}: the file is inconsistent: its own waveform {check.waveform} into the "
                             f"[Ramp] load has a 20-80 % dV/dt of {check.table_rate_v_per_s:.6g} V/s, its "
                             f"[Ramp] {check.ramp_rate_v_per_s:.6g} V/s (relative difference "
                             f"{check.relative_difference:.3g}, tolerance {check.tolerance:.3g}); a driver "
                             "follows the waveform tables")
    out["reduced_accuracy_reasons"] = tuple(reasons)
    out["ramp_checks"] = tuple(checks)


def _package(comp: Component, row: Optional[Pin], pin: str, corner: str, named: str,
             pm: Optional[PackageModel], by_project: bool, mapping: str, where: str, out: dict,
             issue) -> None:
    """The pad's package by section 7.2 precedence and the [Package] pairing by magnitude
    (``package_for_pin``), a warning for [Package] columns written max below min, and the A12
    default-package warning when the pad is not in [Pin]."""
    stand_in = dataclasses.replace(comp, package_model_name=named or None)
    if row is None:   # the pad is not a [Pin] row: no [Pin] R/L/C, the package model or [Package] only
        stand_in = dataclasses.replace(stand_in, pins=[Pin(pin, "", "")])
    out["package_model"] = named
    try:
        pkg = package_for_pin(stand_in, pin, corner, package_models=[pm] if pm is not None else [],
                              named_by="the project" if by_project else "")
    except IbisDriverError as e:
        issue("ibis_package_error", f"the package of pad {pin} ({where}): {e}",
              hint="give the part's package model (.pkg) or check the file's [Package] / [Pin]")
        return
    if pkg.columns:
        out["package_columns"] = pkg.columns
        warns = []
        p = comp.package
        used = dict(pkg.columns)
        for q, kw, c in (("R", "R_pkg", p.r_pkg_ohm), ("L", "L_pkg", p.l_pkg_h), ("C", "C_pkg", p.c_pkg_f)):
            if q in used and c.min is not None and c.max is not None and c.max < c.min:
                warns.append(f"[Package] {kw} of {where}: its max column ({c.max:g}) is below its min column "
                             f"({c.min:g}): paired by magnitude (the larger value at the min corner), not by "
                             "the column names")
        if mapping != "pin":
            warns.append(f"the [Package] values are the file's default package ({where}), which may not "
                         "be your part's (spec A12: a file's active [Package] can belong to another "
                         f"package); pad {pin} is not in its [Pin]: give the part's .pkg ([Define Package "
                         "Model] whose [Pin Numbers] are your pads) as the model's package")
        if warns:
            pkg = dataclasses.replace(pkg, warnings=pkg.warnings + tuple(warns))
    out["package"] = pkg
