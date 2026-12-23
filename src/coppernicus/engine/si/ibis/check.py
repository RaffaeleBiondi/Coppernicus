"""IBIS inspect (Task 3.4; spec A5 ``ibis_inspect``, E4 M3 "lists every used/ignored keyword", A12):
what Coppernicus's IBIS reader and the 0.6 analysis do with each part of one .ibs or .pkg file, as
plain data. Nothing here reads a file or builds a circuit: :func:`inspect_ibis` takes the reader's
index (``parser.IbisIndex``) and, for the [Package Model]s a .ibs names in a separate .pkg, the
indexes of those .pkg files.

What it lists:

* every keyword line of the file, grouped by keyword name (IBIS 8.0 section 3.2 rule 7: any case,
  ``_`` equals a space), each name as **used** or **ignored**, with the reason. The lines are the
  reader's own (``IbisIndex.keyword_lines``: a line that starts with ``[``), each with the block the
  reader's pass put it in, so no line is lost; the reader's ``diagnostics`` are not the source (they
  are summarised after 200 per code, one entry stands for a whole [Submodel] block or for everything
  after [End]). An occurrence is *used* when the reader reads it and the 0.6 analysis uses what it
  holds (the consumer is named in the reason); otherwise it is ignored with a category:

  - ``informational``: read and shown, no consumer in 0.6 ([Date], [Source], [Notes], the
    notice keywords, [File Name], [File Rev], [Manufacturer], [OEM], [Description], [Temperature
    Range]: the corners are the file's typ/min/max columns);
  - ``unsupported``: a keyword the reader knows and 0.6 does not read, or an occurrence inside a
    [Model] (or a package model) that 0.6 cannot use (its entry in ``models`` says why);
  - ``out_of_scope``: a non-goal of spec E1 ([Add Submodel], [Driver Schedule], everything in a
    [Submodel] block: "[Submodel]/ODT", "[Driver Schedule]");
  - ``not_read``: a known keyword where the reader does not read it (after [End], a package keyword
    outside a [Define Package Model], a [Model] keyword outside a [Model], [Manufacturer] outside
    a component, inside a model or package model that could not be read);
  - ``unknown``: a name the reader does not know (:data:`KNOWN_KEYWORDS`), anywhere: never dropped;
  - ``malformed``: the lines that start with ``[`` and are not keyword lines by the reader's rule (no
    ``]`` on the line, or a name over 80 characters; ``IbisIndex.malformed_keyword_lines``): one entry
    for all of them, ``keyword`` :data:`MALFORMED_KEYWORD` and ``name`` None, their count, the first
    line, the first line numbers in the reason, and a warning (Step E fix M6). They are not counted
    in ``keyword_lines`` (the reader's keyword lines).

  A name used in one place and ignored in another is listed once, as used, with its other
  occurrences counted by category (``other_occurrences``); an ignored name lists its most frequent
  reason first. The known names are those the reader itself carries (the parser module's keyword
  sets and the keywords its comment lists as diagnostics only) and those spec A12 names; no other
  IBIS keyword list was used, so a real IBIS keyword outside them is reported "unknown" (true of the
  reader: it does not know it);
* every [Model] with its type, whether 0.6 can use it (``Model.unsupported``: Model_type and the
  keywords that change the buffer; a model whose tables cannot be read is listed with the reader's
  error), and for a driver at each corner the reduced-accuracy reasons (one waveform, or [Ramp]
  only, for an edge) and the [Ramp] consistency checks against the waveforms ("the file is
  inconsistent" with the numbers): ``assembly.driver_flags``, the same function :func:`assemble_pin`
  uses; its [Model Spec] entries with their unit (``assembly.model_spec_unit``; a subparameter of
  unknown unit is flagged, its values are not given a unitless key);
* every [Pin] row's package at each corner (``assembly.assemble_pin``: IBIS 8.0 section 7.2
  precedence, [Package Model] > [Pin] R/L/C > [Package], with [Package] paired by magnitude as the
  coordinator ruled in Step D), with the package's warnings (mutual terms ignored) and the pin's
  issues. No footprint is given: [Pin] names are taken as the pads unless a package model's
  [Pin Numbers] say otherwise (``assemble_pin``'s layout rule, spec A12);
* every package model (in the file, and those of the .pkg files given for the [Package Model]s the
  file names): its matrices' format, the matrices with mutual terms (0.6 uses the diagonal, spec E1
  "package mutual coupling": a warning), whether 0.6 can use it;
* the reader's diagnostics (task 0.4a) and those that report a limit (``limits_hit``: a
  specification or Coppernicus limit, or the summary the reader writes after 200 of one code).

Never an exception for the file's content: a model, package model or pin that fails is listed with
its error or issue. Sources: IBIS Version 8.0 (ibis.org/ver8.0) sections 3.2, 5, 6.1, 7, as the
reader cites them; spec E1 (non-goals) and A12 (the vendor file's lessons).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from .assembly import AssemblyCache, assemble_pin, driver_flags, model_spec_unit
from .driver import CORNERS, DRIVER_TYPES, RECEIVER_TYPES, IbisDriverError, resolve_buffer
from .model import Diagnostic
from .parser import IbisIndex, KeywordLine, MalformedLines

USED = "used"
INFORMATIONAL = "informational"
UNSUPPORTED = "unsupported"
OUT_OF_SCOPE = "out_of_scope"
NOT_READ = "not_read"
UNKNOWN = "unknown"
MALFORMED = "malformed"
IGNORED_CATEGORIES = (INFORMATIONAL, UNSUPPORTED, OUT_OF_SCOPE, NOT_READ, UNKNOWN, MALFORMED)
MALFORMED_KEYWORD = "[ (malformed)"      # the listing's entry for them: no keyword name (name None)

_INFO = "read and shown; not used by the 0.6 analysis"
_FREE = "free text, kept and shown; not used by the 0.6 analysis"
_NOT_IN_06 = "unsupported in 0.6: the reader lists it and does not read it"
_LISTED_UNSUPPORTED = "the model is listed unsupported"

#: Keywords at the top level (header, component level, model selectors, [End]): (category, reason).
TOP_KEYWORDS = {
    "ibis ver": (USED, "the IBIS version: the reader's grammar (a version above 8.0 is a warning)"),
    "comment char": (USED, "the comment character the reader strips from here on"),
    "file name": (INFORMATIONAL, _INFO),
    "file rev": (INFORMATIONAL, _INFO),
    **{k: (INFORMATIONAL, _FREE) for k in ("date", "source", "notes", "disclaimer", "copyright")},
    "component": (USED, "a component: its pins, package and buffers"),
    "manufacturer": (INFORMATIONAL, _INFO),
    "package": (USED, "the component's default package R/L/C (IBIS 8.0 section 7.2: below [Package Model] "
                      "and the [Pin] R/L/C)"),
    "pin": (USED, "each pin's buffer model and its R/L/C"),
    "package model": (USED, "the package model of the component's pins (IBIS 8.0 section 7.2: preferred over "
                            "[Pin] and [Package])"),
    "model selector": (USED, "a buffer choice: the first entry is the default, the others the alternatives"),
    "end": (USED, "the end of the file: keywords after it are not read"),
    "diff pin": (USED, "the inverting pin of each differential pair and the launch delay between the two "
                       "(vdiff is not used)"),
    "series pin mapping": (UNSUPPORTED, "series models are not supported in 0.6"),
    "alternate package models": (UNSUPPORTED, "unsupported in 0.6: the component's [Package Model] alone is "
                                              "used"),
    "end alternate package models": (UNSUPPORTED, "unsupported in 0.6: the component's [Package Model] alone "
                                                  "is used"),
    **{k: (UNSUPPORTED, _NOT_IN_06) for k in (
        "pin mapping", "die supply pads", "bus label", "clock pins", "series switch groups",
        "interconnect model group", "end interconnect model group", "pdn domain", "end pdn domain",
        "pdn model", "end pdn model")},
}

#: Keywords inside a [Model] block: (category, reason). USED ones become "unsupported" (or "not_read")
#: in a model 0.6 cannot use (or could not read).
MODEL_KEYWORDS = {
    "model": (USED, "a buffer model"),
    "comment char": TOP_KEYWORDS["comment char"],
    "model spec": (USED, "the Vinh/Vinl thresholds and overshoot limits (coppernicus.si_verdicts)"),
    "temperature range": (INFORMATIONAL, "read and shown; not used (the corners are the file's typ/min/max "
                                         "columns)"),
    "voltage range": (USED, "the corner's supply voltage: the rails and the swing"),
    **{f"{k} reference": (USED, "the reference voltage of that structure at the corner")
       for k in ("pullup", "pulldown", "power clamp", "gnd clamp")},
    **{k: (USED, "an I-V table of the buffer at the corner") for k in ("pullup", "pulldown", "power clamp",
                                                                      "gnd clamp")},
    "ramp": (USED, "the edge rate: the driver's rise time, the [Ramp]-only driver, and the check against the "
                   "waveforms"),
    "rising waveform": (USED, "a V-T table: the driver's switching coefficients (Ku/Kd)"),
    "falling waveform": (USED, "a V-T table: the driver's switching coefficients (Ku/Kd)"),
    **{k: (UNSUPPORTED, f"a termination network 0.6 does not model: {_LISTED_UNSUPPORTED}")
       for k in ("rgnd", "rpower", "rac", "cac")},
    **{k: (UNSUPPORTED, "replaces the Vinl/Vinh decision levels, not supported in 0.6: "
                        f"{_LISTED_UNSUPPORTED}") for k in ("receiver thresholds", "external reference")},
    "add submodel": (OUT_OF_SCOPE, f"spec E1 non-goal ([Submodel]/ODT): {_LISTED_UNSUPPORTED}"),
    "driver schedule": (OUT_OF_SCOPE, f"spec E1 non-goal ([Driver Schedule]): {_LISTED_UNSUPPORTED}"),
    **{k: (UNSUPPORTED, f"not supported in 0.6: {_LISTED_UNSUPPORTED}") for k in (
        "composite current", "external model", "series current", "series mosfet", "c comp model",
        "end c comp model", "c comp corner")},
    **{k: (UNSUPPORTED, "not read in 0.6; it refines the buffer, which stays usable without it") for k in (
        "initial delay", "isso pd", "isso pu", "ttgnd", "ttpower", "gnd pulse table", "power pulse table")},
    "r series": (UNSUPPORTED, "a series model's element (spec A12): not read in 0.6, Series models are "
                              "unsupported"),
}

#: Keywords inside a [Define Package Model] block (IBIS 8.0 section 7): (category, reason).
PACKAGE_KEYWORDS = {
    "define package model": (USED, "a package model: the per-pin R, L, C matrices (IBIS 8.0 section 7)"),
    "end package model": (USED, "the end of a package model"),
    "comment char": TOP_KEYWORDS["comment char"],
    **{k: (INFORMATIONAL, _INFO) for k in ("manufacturer", "oem", "description")},
    "number of sections": (UNSUPPORTED, "multi-section package stubs are not read in 0.6: the package model "
                                        "is listed unsupported"),
    "number of pins": (USED, "checked against [Pin Numbers]"),
    "pin numbers": (USED, "the package pins: ball names, the PCB pad numbers (spec A12)"),
    "model data": (USED, "brackets the matrices"),
    "end model data": (USED, "brackets the matrices"),
    **{f"{k} matrix": (USED, f"the diagonal is the pin's {k}; mutual terms are ignored in 0.6 (spec E1: "
                             "package mutual coupling)")
       for k in ("resistance", "inductance", "capacitance")},
    "bandwidth": (USED, "the band of a Banded_matrix"),
    "row": (USED, "a matrix row"),
}

#: Every keyword name the reader knows (normalised); any other is "unknown".
KNOWN_KEYWORDS = frozenset(TOP_KEYWORDS) | frozenset(MODEL_KEYWORDS) | frozenset(PACKAGE_KEYWORDS) | {
    "submodel", "submodel spec"}

#: The reader's diagnostic codes that report a limit (spec or Coppernicus's own) being reached (a
#: table below the specification's minimum rows is a content error, not a limit).
LIMIT_CODES = frozenset({
    "ibis_name_over_spec", "ibis_text_truncated", "ibis_too_many_rows", "ibis_too_many_waveforms",
    "ibis_matrix_too_large", "ibis_line_too_long", "ibis_name_too_long",
    "ibis_too_many_keywords", "ibis_too_many_models", "ibis_too_many_components", "ibis_file_too_large",
})
_SUMMARY = "further diagnostics of this kind are not listed"


# ------------------------------------------------------------------------------------ results

@dataclass(frozen=True)
class KeywordUse:
    """A group of occurrences of one keyword name with one fate: ``status`` "used" | "ignored",
    ``category`` ("used" or one of :data:`IGNORED_CATEGORIES`), ``reason``, how many, the first line."""

    status: str
    category: str
    reason: str
    occurrences: int
    first_line: int


@dataclass(frozen=True)
class KeywordReport:
    """One keyword name of the file: ``keyword`` as first written ("[GND_Clamp]"), ``name`` normalised
    ("gnd clamp"), ``status`` "used" (some occurrence is used) or "ignored", the main group's
    ``category``/``reason``/``main_occurrences``, the total ``occurrences``, the first line, and the
    other groups (``others``, :class:`KeywordUse`)."""

    keyword: str
    name: Optional[str]                  # None: the malformed lines' entry (no keyword name)
    status: str
    category: str
    reason: str
    occurrences: int
    main_occurrences: int
    first_line: int
    others: tuple = ()


@dataclass(frozen=True)
class CornerReport:
    """A model at one corner: ``error`` (the buffer cannot be resolved there, the reason) or, for a
    driver, ``can_drive`` and the flags of ``assembly.driver_flags`` (reasons, ``driver.RampCheck``
    tuples, warnings)."""

    corner: str
    error: Optional[str] = None
    can_drive: bool = False
    reduced_accuracy_reasons: tuple = ()
    ramp_checks: tuple = ()
    warnings: tuple = ()


@dataclass(frozen=True)
class SpecEntry:
    """A [Model Spec] subparameter: its ``unit`` ("" not known: the values are not reported) and the
    file's typ/min/max in it (None = NA)."""

    subparameter: str
    unit: str
    typ: Optional[float]
    min: Optional[float]
    max: Optional[float]


@dataclass(frozen=True)
class ModelReport:
    """One [Model]: ``status`` "usable", "unsupported" (``unsupported`` says why) or "error" (``error``,
    the reader's diagnostic); ``can_drive``/``can_receive`` by its type; ``corners`` (typ, min, max:
    :class:`CornerReport`) for a usable model; its [Model Spec] entries; its own diagnostics."""

    name: str
    line: Optional[int]
    model_type: str
    status: str
    unsupported: tuple = ()
    error: Optional[Diagnostic] = None
    can_drive: bool = False
    can_receive: bool = False
    corners: tuple = ()
    model_spec: tuple = ()
    diagnostics: tuple = ()

    @property
    def reduced_accuracy(self) -> bool:
        return any(c.reduced_accuracy_reasons for c in self.corners)


@dataclass(frozen=True)
class PinPackage:
    """A pin's package at one corner (``driver.LumpedPackage`` values): None when it cannot be built."""

    corner: str
    source: str
    r_ohm: float
    l_h: float
    c_f: float
    columns: tuple = ()


@dataclass(frozen=True)
class PinReport:
    """One [Pin] row: its buffer model name, the layout and mapping ``assemble_pin`` found, the package
    model used, the package at each corner (:class:`PinPackage` or None), the package's warnings and
    the pin's issues ((code, message), ...) at the typ corner."""

    pin: str
    signal_name: str
    model_name: str
    pin_layout: str
    pin_mapping: str
    package_model: str
    packages: tuple
    warnings: tuple = ()
    issues: tuple = ()


@dataclass(frozen=True)
class ComponentReport:
    """A [Component]: its [Package Model] ("" none) and the name of the file defining it (None: no
    [Package Model], or no file read defines it), its pins and its differential pairs of pins."""

    name: str
    package_model: str
    package_model_file: Optional[str]
    pins: tuple = ()
    diff_pins: tuple = ()                 # model.DiffPin, one per [Diff Pin] row read


@dataclass(frozen=True)
class PackageModelReport:
    """A [Define Package Model]: the file holding it, its pin count, each matrix's format (None
    absent), the matrices with non-zero mutual terms ("R", "L", "C"), ``status`` as a model's."""

    name: str
    file: str
    line: Optional[int]
    pin_count: int
    matrices: tuple
    coupling: tuple
    status: str
    unsupported: tuple = ()
    error: Optional[Diagnostic] = None
    diagnostics: tuple = ()


@dataclass(frozen=True)
class IbisInspection:
    """Everything :func:`inspect_ibis` found (module docstring)."""

    file: str
    ibis_ver: str
    keyword_lines: int
    keywords: tuple
    components: tuple
    model_selectors: tuple
    models: tuple
    package_models: tuple
    diagnostics: tuple
    limits_hit: tuple
    assumptions: tuple
    warnings: tuple

    @property
    def used(self) -> tuple:
        return tuple(k for k in self.keywords if k.status == USED)

    @property
    def ignored(self) -> tuple:
        return tuple(k for k in self.keywords if k.status != USED)


# ------------------------------------------------------------------------------------ keywords

def _fate(kw: KeywordLine, model_status: dict, package_status: dict) -> tuple:
    """(category, reason) of one keyword line (module docstring)."""
    name = kw.name
    if name not in KNOWN_KEYWORDS:
        return UNKNOWN, "unknown: not a keyword Coppernicus's IBIS reader knows; not read"
    if kw.block == "after_end":
        return NOT_READ, "after [End]: not read"
    if kw.block == "submodel":
        return OUT_OF_SCOPE, "in a [Submodel] block, which is not read (spec E1 non-goal: [Submodel]/ODT)"
    if kw.block == "model":
        table, owner, status = MODEL_KEYWORDS, "a [Model]", model_status.get(kw.block_name, "usable")
    elif kw.block == "package":
        table, owner = PACKAGE_KEYWORDS, "a package model"
        status = package_status.get(kw.block_name, "usable")
    else:
        if name in TOP_KEYWORDS:
            if name == "manufacturer" and not kw.in_component:
                return NOT_READ, "[Manufacturer] outside a component: not read"
            return TOP_KEYWORDS[name]
        if name in PACKAGE_KEYWORDS:
            return NOT_READ, "a package model keyword outside a [Define Package Model]: not read"
        return NOT_READ, "a [Model] keyword outside a [Model]: not read"
    if name not in table:
        return NOT_READ, f"not a keyword of {owner}: not read there"
    category, reason = table[name]
    if category == USED and name != "comment char":
        what = "model" if kw.block == "model" else "package model"
        if status == "error":
            return NOT_READ, f"in a {what} that could not be read (its entry gives the reader's error)"
        if status == "unsupported":
            return UNSUPPORTED, f"in a {what} 0.6 cannot use (its entry says why): not used there"
    return category, reason


def _malformed(bad: MalformedLines) -> tuple:
    """The listing's entry and the warning for the lines that start with '[' and are not keyword lines
    (module docstring; Step E fix M6)."""
    shown = ", ".join(str(n) for n in bad.lines)
    if bad.count > len(bad.lines):
        shown += f" (the first {len(bad.lines)} of {bad.count})"
    what = ("malformed: starts with '[' but is not a keyword line by the reader's rule (no ']' on the "
            "line, or a name over 80 characters), so it is not read as a keyword: it falls in the body of "
            "the keyword line above it")
    report = KeywordReport(MALFORMED_KEYWORD, None, "ignored", MALFORMED, f"{what}; line(s) {shown}",
                           bad.count, bad.count, bad.lines[0])
    warning = (f"{bad.count} line(s) start with '[' but are not keyword lines (malformed: no ']' on the "
               f"line, or a name over 80 characters), first at line {bad.lines[0]} "
               f"({bad.first_text!r}): not read as keywords, each falls in the body of the keyword line "
               "above it; fix the file, or ask its vendor, if one was meant as a keyword")
    return report, warning


def _keywords(lines: Sequence[KeywordLine], model_status: dict, package_status: dict) -> tuple:
    groups: dict = {}
    spelled: dict = {}
    for kw in lines:
        category, reason = _fate(kw, model_status, package_status)
        spelled.setdefault(kw.name, kw.spelled)
        per = groups.setdefault(kw.name, {})
        if (category, reason) in per:
            n, first = per[(category, reason)]
            per[(category, reason)] = (n + 1, first)
        else:
            per[(category, reason)] = (1, kw.line)
    out = []
    for name, per in groups.items():
        uses = [KeywordUse(USED if c == USED else "ignored", c, r, n, first)
                for (c, r), (n, first) in per.items()]
        used = [u for u in uses if u.status == USED]
        if used:
            main = used[0]
        else:
            main = max(uses, key=lambda u: (u.occurrences, -u.first_line))   # ties: the first seen
        others = tuple(u for u in uses if u is not main)
        out.append(KeywordReport(f"[{spelled[name]}]", name, main.status, main.category, main.reason,
                                 sum(u.occurrences for u in uses), main.occurrences,
                                 min(u.first_line for u in uses), others))
    return tuple(out)


# ------------------------------------------------------------------------------------ models

def _error(diagnostics) -> Optional[Diagnostic]:
    return next((d for d in diagnostics if d.severity == "error"), None)


def _model(index: IbisIndex, name: str, cache: AssemblyCache) -> ModelReport:
    model = cache.model(index, name)
    line = index.models[name].line
    spec = tuple(SpecEntry(key, model_spec_unit(key), c.typ, c.min, c.max)
                 for key, c in model.model_spec.items())
    error = _error(model.diagnostics)
    kind = model.model_type.lower()
    base = dict(name=name, line=line, model_type=model.model_type, unsupported=tuple(model.unsupported),
                error=error, can_drive=kind in DRIVER_TYPES, can_receive=kind in RECEIVER_TYPES,
                model_spec=spec, diagnostics=tuple(model.diagnostics))
    if error is not None:
        return ModelReport(status="error", **base)
    if model.unsupported:
        return ModelReport(status="unsupported", **base)
    corners = []
    for corner in CORNERS:
        try:
            buffer = resolve_buffer(model, corner)
        except IbisDriverError as e:
            corners.append(CornerReport(corner, error=str(e)))
            continue
        if kind in DRIVER_TYPES:
            f = driver_flags(model, buffer, corner)
            corners.append(CornerReport(corner, None, f.can_drive, f.reduced_accuracy_reasons, f.ramp_checks,
                                        f.warnings + buffer.warnings))
        else:
            corners.append(CornerReport(corner, warnings=buffer.warnings))
    return ModelReport(status="usable", corners=tuple(corners), **base)


def _package_model(pm, file: str) -> PackageModelReport:
    error = _error(pm.diagnostics)
    mats = (("resistance", pm.resistance_ohm), ("inductance", pm.inductance_h),
            ("capacitance", pm.capacitance_f))
    coupling = tuple(q for q, (_, m) in zip("RLC", mats) if m is not None and m.has_coupling())
    status = "error" if error is not None else ("unsupported" if pm.unsupported else "usable")
    return PackageModelReport(pm.name, file, pm.line, len(pm.pin_numbers),
                              tuple((k, None if m is None else m.kind) for k, m in mats), coupling, status,
                              tuple(pm.unsupported), error, tuple(pm.diagnostics))


# ------------------------------------------------------------------------------------ pins

def _pins(index: IbisIndex, comp, package_indexes: Sequence[IbisIndex], cache: AssemblyCache) -> tuple:
    out = []
    for row in comp.pins:
        packages, warns, issues, typ = [], [], (), None
        for corner in CORNERS:
            ap = assemble_pin(index, comp.name, row.pin_name, corner=corner, package_indexes=package_indexes,
                              cache=cache)
            if corner == "typ":
                typ = ap
                issues = tuple((i.code, i.message) for i in ap.issues)
            if ap.package is None:
                packages.append(None)
                continue
            p = ap.package
            packages.append(PinPackage(corner, p.source, p.r_ohm, p.l_h, p.c_f, tuple(ap.package_columns)))
            warns.extend(w for w in p.warnings if w not in warns)
        out.append(PinReport(row.pin_name, row.signal_name, row.model_name, typ.pin_layout, typ.pin_mapping,
                             typ.package_model, tuple(packages), tuple(warns), issues))
    return tuple(out)


# ------------------------------------------------------------------------------------ the whole file

def inspect_ibis(index: IbisIndex, *, package_indexes: Sequence[IbisIndex] = (),
                 cache: Optional[AssemblyCache] = None) -> IbisInspection:
    """Inspect the .ibs or .pkg file of ``index`` (module docstring). ``package_indexes``: the
    indexes of the .pkg files to look in for the [Package Model]s the file names and does not define
    (the first defining a name is used, as ``assemble_pin`` looks them up)."""
    cache = cache if cache is not None else AssemblyCache()
    file = index.file
    warnings: list = []
    assumptions = [
        "keywords: a keyword line is a line that starts with '[' and closes its name with ']' within 80 "
        "characters on the same line (the reader's rule); a line that starts with '[' and does not is "
        "listed as malformed, not as a keyword; names compared as IBIS 8.0 section 3.2 rule 7 (any case, "
        "'_' equals a space)",
        "a keyword is used when the reader reads it and the 0.6 analysis uses what it holds; the reasons "
        "name the consumer or why it is ignored",
    ]
    models = tuple(_model(index, name, cache) for name in index.models)
    model_status = {m.name: m.status for m in models}
    own = [_package_model(cache.package_model(name, [index]), file) for name in index.packages]
    package_status = {p.name: p.status for p in own}
    lines = index.keyword_lines()
    keywords = _keywords(lines, model_status, package_status)
    bad = index.malformed_keyword_lines()
    if bad.count:
        report, warning = _malformed(bad)
        keywords += (report,)
        warnings.append(warning)

    components, external = [], {}
    for comp in index.components:
        named = comp.package_model_name or ""
        where: Optional[str] = file
        if named and named not in index.packages:
            where = next((i.file for i in package_indexes if named in i.packages), None)
            if where is None:
                warnings.append(f"package model {named} ([Package Model] of component {comp.name}) is "
                                "defined in none of the files read: the pins' package comes from [Pin] and "
                                "[Package] (IBIS 8.0 section 7.2); give the .pkg that defines it")
            elif named not in external:
                pidx = next(i for i in package_indexes if named in i.packages)
                external[named] = _package_model(cache.package_model(named, [pidx]), pidx.file)
        components.append(ComponentReport(comp.name, named, where if named else None,
                                          _pins(index, comp, package_indexes, cache),
                                          tuple(comp.diff_pins)))
    if components:
        assumptions.append("the package of each [Pin] row at each corner is assemble_pin's (IBIS 8.0 "
                           "section 7.2 precedence; [Package] paired by magnitude, the coordinator's Step D "
                           "ruling); no footprint is given, so the [Pin] names are taken as the pads unless "
                           "a package model's [Pin Numbers] say otherwise (spec A12)")
    package_models = tuple(own) + tuple(external.values())
    for p in package_models:
        if p.coupling:
            warnings.append(f"package model {p.name} ({p.file}): its {'/'.join(p.coupling)} matrices have "
                            "mutual terms; 0.6 uses the diagonal (no coupling between package pins, spec E1)")
    for m in models:
        for c in m.corners:
            warnings.extend(w for w in c.warnings if "inconsistent" in w and w not in warnings)
    unusable = [m for m in models if m.status != "usable"]
    if unusable:
        warnings.append(f"{len(unusable)} of {len(models)} models cannot be used in 0.6 (each one's entry "
                        "says why)")
    reduced = [m for m in models if m.reduced_accuracy]
    if reduced:
        warnings.append(f"{len(reduced)} driver model(s) have reduced accuracy at some corner (one waveform "
                        "or [Ramp] only for an edge: Kd = 1 - Ku assumed)")
    diagnostics = list(index.diagnostics)
    for m in models:
        diagnostics.extend(m.diagnostics)
    for p in package_models:
        diagnostics.extend(p.diagnostics)
    limits = tuple(d for d in diagnostics if d.code in LIMIT_CODES or d.message == _SUMMARY)
    selectors = tuple((s.name, s.default_model_name, tuple(e.model_name for e in s.entries))
                      for s in index.model_selectors.values())
    return IbisInspection(file, index.header.ibis_ver, len(lines), keywords, tuple(components),
                          selectors, models, package_models, tuple(diagnostics), limits, tuple(assumptions),
                          tuple(warnings))
