"""Coppernicus's own IBIS / .pkg reader: a subset of IBIS 8.0 for 0.6, robust against untrusted input.

What it reads (IBIS Version 8.0, ibis.org/ver8.0; section numbers below are that document's):

* header (section 4): [IBIS Ver], [File Name], [File Rev], [Comment Char], and the free text of
  [Date] [Source] [Notes] [Disclaimer] [Copyright];
* component (section 5): [Component], [Manufacturer], [Package], [Pin] (3 or 6 columns, the R/L/C
  columns in the order of the header), [Diff Pin], [Package Model], [Model Selector];
* buffer (section 6.1): [Model] with Model_type, Polarity, Enable, Vinl, Vinh, Vmeas, Cref, Rref,
  Vref, C_comp or C_comp_*; [Model Spec]; [Temperature Range]; [Voltage Range]; the four
  [... Reference] keywords; [Pullup] [Pulldown] [POWER Clamp] [GND Clamp]; [Ramp] (``a/b``, R_load);
  [Rising Waveform] / [Falling Waveform] with R/V/C/L_fixture, V_fixture_min/max, R/L/C_dut;
* packages (section 7), in a .ibs or a .pkg: [Define Package Model] with [Pin Numbers] and
  [Resistance|Inductance|Capacitance Matrix] in Full_matrix, Banded_matrix (both row
  conventions: shrinking, or wrapping round) and Sparse_matrix format.

Everything else is **listed, never dropped silently**: each unsupported keyword becomes a
``Diagnostic`` (``severity="unsupported"``, ``code="ibis_unsupported_keyword"``, the line number),
its rows are swallowed with it (they never land in the previous table), and a model that needs
one that changes its physics ([Add Submodel], [Driver Schedule], [External Model], Series or
differential model types, ...) lists the reason in ``Model.unsupported``.

Numbers (section 3.2 rule 8): an optional sign, digits, decimal point, exponent, then letters of
which only the *first* is looked at, case-sensitively: ``T G M k m u n p f`` scale (so ``M`` is
mega and ``m`` milli), any other letter is a unit and does not scale (``0.0F`` is 0 farad, not
femto; ``3fF`` is 3 femtofarad). ``NA`` is ``None`` where the keyword allows it. The conversion
is done by this module's own regular expression: Python's ``float()`` (which accepts ``nan``,
``inf``, ``1_000``) never sees the file's text, and nothing is ``eval``-ed.

Untrusted input: the limits are module constants. Those the specification states are the
specification's: a line has at most 1024 characters (section 3.2 rule 4), an I-V table 2 to 100
rows (6.1 [Pullup] ...), a waveform table at most 1000 rows and a model at most 100 waveform
tables (6.1 [Rising Waveform]); names 40 (component, model, package model) or 20 (pin) characters
are only warned about. The others (file size, rows of [Pin], matrix pins and entries, keyword
lines, ...) are Coppernicus's own and say so. Errors are :class:`IbisParseError` with the code,
the file name (not its folder) and the 1-based line.

Index and lazy models: :func:`index_ibis_text` / :func:`index_ibis_file` read the file once as
bytes, find the keyword lines with one regular expression, parse the header, components, model
selectors and package models (small) and only *index* each [Model] by byte offsets; its tables
are parsed by :meth:`IbisIndex.parse_model` when asked. Listing the models of a large file takes
tens of milliseconds. :func:`parse_ibis_text` / :func:`parse_ibis_file` (and the .pkg twins,
the grammar is the same) are index + every model.

C_comp together with C_comp_* is accepted and both are stored (section 6.1 permits it); an
``info`` diagnostic quotes the rule that a simulator never uses both at once, enforced by the
consumer. Differences from the specification, on purpose: a [Pin] row with other than 3 or
3+(R/L/C columns of the header) columns is an error; a [Number Of Pins] that differs from the
[Pin Numbers] count is an error. Vendor files in the wild (4.2-era) were checked privately
against these rules (``tests/test_si_ibis_parser.py``, ``COPPERNICUS_PRIVATE_IBIS``).
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

import numpy as np

from .model import (
    Component,
    Corners,
    Diagnostic,
    DiffPin,
    IbisFile,
    IbisHeader,
    IVTable,
    Model,
    ModelSelector,
    PackageMatrix,
    PackageModel,
    PackageRlc,
    Pin,
    Ramp,
    RampCorners,
    RampValue,
    SelectorEntry,
    Waveform,
)

# ------------------------------------------------------------------------------------ limits

MAX_FILE_BYTES = 64 * 1024 * 1024  # own
MAX_LINE_CHARS = 1024  # spec 3.2 rule 4
MAX_IV_ROWS = 100  # spec 6.1 [Pullup] ... (at least 2, at most 100)
MIN_TABLE_ROWS = 2  # spec 6.1 (I-V and waveform tables)
MAX_WAVEFORM_ROWS = 1000  # spec 6.1 [Rising Waveform]
MAX_WAVEFORMS_PER_MODEL = 100  # spec 6.1 [Rising Waveform]: per model, rising and falling together
MAX_FILE_ROWS = (
    2_000_000  # own: non-blank body lines read in one pass over a file (index; one model; one package)
)
MAX_BODY_LINES = 2_000_000  # own: non-blank lines under one keyword (matrix rows may be long)
MAX_PIN_ROWS = 100_000  # own: [Pin] rows per component
MAX_KEYWORD_LINES = 500_000  # own
MAX_MODELS = 50_000  # own
MAX_COMPONENTS = 1_000  # own
MAX_SELECTOR_ENTRIES = 10_000  # own
MAX_MODEL_SPEC_ROWS = 1_000  # own
MAX_MATRIX_PINS = 5_000  # own: pins of one package model
MAX_MATRIX_ENTRIES = 500_000  # own: stored entries of one matrix (upper triangle)
MAX_FILE_MATRIX_ENTRIES = 1_000_000  # own: stored matrix entries of all package models of a file
MAX_INFO_CHARS = 64 * 1024  # own: free-text keywords are kept up to this
MAX_NAME_CHARS = 256  # own hard cap; the spec's 40 (20 for pins) is only a warning
SPEC_NAME_CHARS = 40
SPEC_PIN_NAME_CHARS = 20
MAX_NUMBER_CHARS = 32  # own: longest numeric token
MAX_DIAGNOSTICS_PER_CODE = 200  # own: a repetitive diagnostic is summarised after this many
MAX_MALFORMED_LISTED = 20  # own: line numbers kept of the '[' lines that are not keyword lines

_COMMENT_CHARS = set("!\"#$%&'()*,:;<>?@\\^`{|}~")
_SCALE = {"T": 12, "G": 9, "M": 6, "k": 3, "m": -3, "u": -6, "n": -9, "p": -12, "f": -15}  # powers of ten
_NUM_RE = re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,4})?)([A-Za-z]{0,16})", re.ASCII)
_KW_RE = re.compile(rb"^\[([^\]\r\n]{0,80})\]([^\r\n]*)", re.M)
# a line that starts with '[' and that _KW_RE does not take (no ']' on the line, or a name over 80
# characters); anchored, the look-ahead at most 81 bytes: linear time
_MALFORMED_KW_RE = re.compile(rb"^\[(?![^\]\r\n]{0,80}\])", re.M)
_LONG_LINE_RE = re.compile(rb"^[^\r\n]{%d}" % (MAX_LINE_CHARS + 1), re.M)  # anchored: linear time
_NUL_RE = re.compile(rb"\x00")
_CTRL_RE = re.compile(rb"[\x01-\x08\x0b\x0c\x0e-\x1f]")
_BAD_BYTES = {
    "ibis_control_char": bytes([1, 2, 3, 4, 5, 6, 7, 8, 11, 12, *range(14, 32)]),
    "ibis_non_ascii": bytes(range(0x7F, 0x100)),
}
_LONE_CR_RE = re.compile(rb"\r(?!\n)")
_NON_ASCII_RE = re.compile(rb"[\x7f-\xff]")
_VER_RE = re.compile(r"^\d+\.\d+$")


class IbisParseError(Exception):
    """A file that cannot be read: ``code`` (``ibis_*``), the ``file`` name, the 1-based ``line``."""

    def __init__(
        self, code: str, message: str, file: str, line: int | None = None, keyword: str | None = None
    ):
        self.code = code
        self.message = message
        self.file = file
        self.line = line
        self.keyword = keyword
        where = f"{file}:{line}" if line else file
        super().__init__(f"{where}: {message} [{code}]")


def _err(code: str, message: str, file: str, line: int | None, keyword: str | None = None) -> IbisParseError:
    return IbisParseError(code, message, file, line, keyword)


def _show(token: str) -> str:
    return repr(token if len(token) <= 40 else token[:40] + "...")


# ------------------------------------------------------------------------------------ numbers


def parse_number(
    token: str, *, file: str, line: int | None, allow_na: bool = False, keyword: str | None = None
) -> float | None:
    """One IBIS number (spec 3.2 rule 8) as a finite float in base units; ``NA`` gives ``None``
    when ``allow_na``. Anything else (``nan``, ``inf``, ``1_000``, ``0x10``, ``1e999``, a token
    over 32 characters) raises ``ibis_bad_number``."""
    if allow_na and token.upper() == "NA":
        return None
    m = _NUM_RE.fullmatch(token) if len(token) <= MAX_NUMBER_CHARS else None
    if m is None or m.group(2)[:1] in ("e", "E"):
        raise _err("ibis_bad_number", f"not a number: {_show(token)}", file, line, keyword)
    try:  # Decimal keeps "3.5n" exactly the double nearest 3.5e-9 (a float product would not)
        value = float(Decimal(m.group(1)).scaleb(_SCALE.get(m.group(2)[:1], 0)))
    except (InvalidOperation, OverflowError):
        value = float("inf")
    if value in (float("inf"), float("-inf")):
        raise _err("ibis_bad_number", f"number out of range: {_show(token)}", file, line, keyword)
    return value


# ------------------------------------------------------------------------------------ lexing


def _norm_kw(raw: str) -> str:
    """Keyword name: case-insensitive, ``_`` equals space, runs of space collapse (spec 3.2 rule 7)."""
    return " ".join(raw.replace("_", " ").lower().split())


def _strip_comment(text: str, comment_char: str) -> str:
    cut = text.find(comment_char)
    return text if cut < 0 else text[:cut]


@dataclass
class _Kw:
    name: str
    line: int
    start: int  # offset of '['
    body_start: int  # offset of the first byte after the keyword line
    arg_raw: str
    cc_before: str
    cc_after: str


class _Source:
    """The file's bytes plus its keyword lines: gives each keyword's argument and body lines."""

    def __init__(self, data: bytes, file: str, kws: list[_Kw]):
        self.data = data
        self.file = file
        self.kws = kws
        self.rows_left = MAX_FILE_ROWS

    def end_of(self, i: int) -> int:
        return self.kws[i + 1].start if i + 1 < len(self.kws) else len(self.data)

    def arg(self, i: int) -> str:
        kw = self.kws[i]
        return _strip_comment(kw.arg_raw, kw.cc_before).strip()

    def reset_budget(self) -> None:
        """A new pass over the file (index, one model, one package model) gets a fresh row budget."""
        self.rows_left = MAX_FILE_ROWS

    def _lines(self, i: int):
        kw = self.kws[i]
        text = self.data[kw.body_start : self.end_of(i)].decode("latin-1")
        for k, raw in enumerate(io.StringIO(text, newline="")):
            s = _strip_comment(raw.rstrip("\r\n"), kw.cc_after).strip()
            if s:
                yield kw.line + 1 + k, s

    def body(self, i: int, limit: int | None = None) -> list[tuple[int, str]]:
        """The non-blank body lines of keyword ``i``, comments removed, as (line number, text).
        More than ``limit`` (default ``MAX_BODY_LINES``) of them, or more than the pass's file-wide
        row budget (``MAX_FILE_ROWS``), is ``ibis_too_many_rows``: read lazily, so a hostile file
        cannot make this build a huge list first."""
        kw = self.kws[i]
        limit = MAX_BODY_LINES if limit is None else limit
        out: list[tuple[int, str]] = []
        for item in self._lines(i):
            if len(out) >= limit or self.rows_left <= 0:
                what = (
                    f"more than {limit} rows"
                    if len(out) >= limit
                    else f"the file's {MAX_FILE_ROWS} row budget"
                )
                raise _err("ibis_too_many_rows", f"[{kw.name}]: {what}", self.file, kw.line, kw.name)
            self.rows_left -= 1
            out.append(item)
        return out

    def peek(self, i: int, n: int) -> list[tuple[int, str]]:
        """At most the first ``n`` non-blank body lines (for keywords whose body should be empty)."""
        out: list[tuple[int, str]] = []
        for item in self._lines(i):
            out.append(item)
            if len(out) >= n:
                break
        return out

    def stray(self, i: int, diags: list[Diagnostic], *, known: tuple[str, ...] = ()) -> None:
        """A keyword that takes no body: list any body text as a diagnostic, never drop it silently.
        ``known`` are sub-parameter names of the specification that 0.6 does not read."""
        kw = self.kws[i]
        for line, text in self.peek(i, 16):
            word = text.replace("=", " ").split()[0].lower() if text.replace("=", " ").split() else ""
            if word in known:
                _note(
                    diags,
                    "unsupported",
                    "ibis_unsupported_keyword",
                    f"sub-parameter {word} of [{kw.name}] is unsupported in 0.6 and ignored",
                    self.file,
                    line,
                    kw.name,
                )
            else:
                _note(
                    diags,
                    "warning",
                    "ibis_unexpected_text",
                    f"text under [{kw.name}] is not read (it takes no body)",
                    self.file,
                    line,
                    kw.name,
                )


def _tok(text: str, file: str, line: int, keyword: str) -> list[str]:
    """Tokens of a sub-parameter line (``=`` is whitespace); a line of only ``=`` is a bad row."""
    tok = text.replace("=", " ").split()
    if not tok:
        raise _err("ibis_bad_row", "line without a name or value", file, line, keyword)
    return tok


def _line_of(data: bytes, offset: int) -> int:
    return data.count(b"\n", 0, offset) + 1


def _scan(data: bytes, file: str, diags: list[Diagnostic]) -> list[_Kw]:
    if len(data) > MAX_FILE_BYTES:
        raise _err(
            "ibis_file_too_large", f"file is {len(data)} bytes, the limit is {MAX_FILE_BYTES}", file, None
        )
    if _NUL_RE.search(data):
        raise _err("ibis_binary_input", "NUL byte: not a text file", file, None)
    m = _LONE_CR_RE.search(data)
    if m:
        raise _err(
            "ibis_bad_line_ending",
            "a carriage return not followed by a line feed (spec 3.2 rule 4)",
            file,
            _line_of(data, m.start()),
        )
    m = _LONG_LINE_RE.search(data)
    if m:
        raise _err(
            "ibis_line_too_long",
            f"a line has more than {MAX_LINE_CHARS} characters",
            file,
            _line_of(data, m.start()),
        )
    for rx, code, what in (
        (_CTRL_RE, "ibis_control_char", "control character"),
        (_NON_ASCII_RE, "ibis_non_ascii", "non-ASCII byte"),
    ):
        m = rx.search(data)
        if m:
            n = len(data) - len(data.translate(None, _BAD_BYTES[code]))
            diags.append(
                Diagnostic(
                    "warning",
                    code,
                    f"{what} (spec 3.2 rule 14), {n} in the file; first here",
                    file,
                    _line_of(data, m.start()),
                )
            )
    kws: list[_Kw] = []
    cc = "|"
    last_pos, last_line = 0, 1
    for m in _KW_RE.finditer(data):
        if len(kws) >= MAX_KEYWORD_LINES:
            raise _err("ibis_too_many_keywords", f"more than {MAX_KEYWORD_LINES} keyword lines", file, None)
        last_line += data.count(b"\n", last_pos, m.start())
        last_pos = m.start()
        name = _norm_kw(m.group(1).decode("latin-1"))
        arg_raw = m.group(2).decode("latin-1")
        cc_before = cc
        if name == "comment char":
            word = arg_raw.split()[0] if arg_raw.split() else ""
            if len(word) != 6 or word[1:].lower() != "_char" or word[0] not in _COMMENT_CHARS:
                raise _err(
                    "ibis_bad_comment_char",
                    f"bad [Comment Char] argument {_show(word)}",
                    file,
                    last_line,
                    "comment char",
                )
            cc = word[0]
        nl = data.find(b"\n", m.end())
        body_start = len(data) if nl < 0 else nl + 1
        kws.append(_Kw(name, last_line, m.start(), body_start, arg_raw, cc_before, cc))
    return kws


# ------------------------------------------------------------------------------------ keyword sets

_COMPONENT_LEVEL = {
    "pin",
    "package",
    "manufacturer",
    "diff pin",
    "series pin mapping",
    "pin mapping",
    "die supply pads",
    "bus label",
    "clock pins",
    "package model",
    "alternate package models",
    "end alternate package models",
    "series switch groups",
    "interconnect model group",
    "end interconnect model group",
    "pdn domain",
    "end pdn domain",
    "pdn model",
    "end pdn model",
}
_BLOCK_END = {
    "model",
    "component",
    "model selector",
    "submodel",
    "define package model",
    "end",
    "end package model",
} | _COMPONENT_LEVEL
_MODEL_HANDLED = {
    "comment char",
    "model spec",
    "temperature range",
    "voltage range",
    "pullup reference",
    "pulldown reference",
    "power clamp reference",
    "gnd clamp reference",
    "pullup",
    "pulldown",
    "power clamp",
    "gnd clamp",
    "ramp",
    "rising waveform",
    "falling waveform",
}
# Model-level keywords whose absence of support changes what the buffer is: the model is listed
# unsupported. [Rgnd] [Rpower] [Rac] [Cac] are the termination network itself; [Receiver Thresholds]
# and [External Reference] replace the Vinl/Vinh decision levels. Left as diagnostics only (they
# refine, they do not define, the buffer): [Initial Delay], [ISSO PD]/[ISSO PU], [TTgnd]/[TTpower],
# [GND Pulse Table]/[POWER Pulse Table].
_MODEL_BLOCKING = {
    "rgnd",
    "rpower",
    "rac",
    "cac",
    "receiver thresholds",
    "external reference",
    "add submodel",
    "driver schedule",
    "composite current",
    "external model",
    "series current",
    "series mosfet",
    "c comp model",
    "end c comp model",
    "c comp corner",
}
_FREE_TEXT = {"date", "source", "notes", "disclaimer", "copyright"}
_MODEL_TYPES = {
    t.lower(): t
    for t in (
        "Input",
        "Output",
        "I/O",
        "3-state",
        "Open_drain",
        "I/O_open_drain",
        "Open_sink",
        "I/O_open_sink",
        "Open_source",
        "I/O_open_source",
        "Input_ECL",
        "Output_ECL",
        "I/O_ECL",
        "3-state_ECL",
        "Terminator",
        "Series",
        "Series_switch",
        "Input_diff",
        "Output_diff",
        "I/O_diff",
        "3-state_diff",
    )
}
_UNSUPPORTED_TYPES = {
    t.lower()
    for t in (
        "Series",
        "Series_switch",
        "Input_diff",
        "Output_diff",
        "I/O_diff",
        "3-state_diff",
    )
}
_OUTPUT_TYPES = {
    t.lower()
    for t in (
        "Output",
        "I/O",
        "3-state",
        "Open_drain",
        "I/O_open_drain",
        "Open_sink",
        "I/O_open_sink",
        "Open_source",
        "I/O_open_source",
        "Output_ECL",
        "I/O_ECL",
        "3-state_ECL",
    )
}
_SECTION_LINE_RE = re.compile(r"(len\s*=|fork\b|endfork\b)", re.I)
_MATRIX_KW = {
    "resistance matrix": "resistance_ohm",
    "inductance matrix": "inductance_h",
    "capacitance matrix": "capacitance_f",
}
_MATRIX_UNIT = {"resistance_ohm": "ohm", "inductance_h": "H", "capacitance_f": "F"}
_MATRIX_KINDS = {"full_matrix": "full", "banded_matrix": "banded", "sparse_matrix": "sparse"}
_PKG_KW = {
    "oem",
    "description",
    "number of sections",
    "number of pins",
    "pin numbers",
    "model data",
    "end model data",
    "bandwidth",
    "row",
    "manufacturer",
} | set(_MATRIX_KW)
_MODEL_SPEC_NAMES = {
    n.lower()
    for n in (
        "Vinh",
        "Vinl",
        "Vinh+",
        "Vinh-",
        "Vinl+",
        "Vinl-",
        "S_overshoot_high",
        "S_overshoot_low",
        "D_overshoot_high",
        "D_overshoot_low",
        "D_overshoot_time",
        "D_overshoot_area_h",
        "D_overshoot_area_l",
        "D_overshoot_ampl_h",
        "D_overshoot_ampl_l",
        "Pulse_high",
        "Pulse_low",
        "Pulse_time",
        "Vmeas",
        "Vref",
        "Cref",
        "Rref",
        "Cref_rising",
        "Cref_falling",
        "Rref_rising",
        "Rref_falling",
        "Vref_rising",
        "Vref_falling",
        "Vmeas_rising",
        "Vmeas_falling",
        "Rref_diff",
        "Cref_diff",
        "Weak_R",
        "Weak_I",
        "Weak_V",
    )
}
_WAVE_SUB = {
    "r_fixture": "r_fixture_ohm",
    "v_fixture": "v_fixture_v",
    "v_fixture_min": "v_fixture_min_v",
    "v_fixture_max": "v_fixture_max_v",
    "c_fixture": "c_fixture_f",
    "l_fixture": "l_fixture_h",
    "r_dut": "r_dut_ohm",
    "l_dut": "l_dut_h",
    "c_dut": "c_dut_f",
}
_MODEL_SCALARS = {
    "vinl": "vinl_v",
    "vinh": "vinh_v",
    "vmeas": "vmeas_v",
    "vref": "vref_v",
    "cref": "cref_f",
    "rref": "rref_ohm",
    "rref_diff": "rref_diff_ohm",
    "cref_diff": "cref_diff_f",
}
_MODEL_C = {
    "c_comp": "c_comp_f",
    "c_comp_pullup": "c_comp_pullup_f",
    "c_comp_pulldown": "c_comp_pulldown_f",
    "c_comp_power_clamp": "c_comp_power_clamp_f",
    "c_comp_gnd_clamp": "c_comp_gnd_clamp_f",
}
_MODEL_RANGES = {
    "temperature range": "temperature_range_c",
    "voltage range": "voltage_range_v",
    "pullup reference": "pullup_reference_v",
    "pulldown reference": "pulldown_reference_v",
    "power clamp reference": "power_clamp_reference_v",
    "gnd clamp reference": "gnd_clamp_reference_v",
}
_MODEL_TABLES = {
    "pullup": "pullup",
    "pulldown": "pulldown",
    "power clamp": "power_clamp",
    "gnd clamp": "gnd_clamp",
}


# ------------------------------------------------------------------------------------ index


@dataclass
class ModelRef:
    """A [Model] found by the index: where it is, and why it cannot be simulated (if it cannot).
    ``unsupported_reasons`` is complete without parsing the tables (keywords and Model_type)."""

    name: str
    line: int
    start_offset: int
    end_offset: int
    first_kw: int
    last_kw: int  # exclusive
    model_type: str | None = None
    unsupported_reasons: list[str] = field(default_factory=list)


@dataclass
class PackageRef:
    """A [Define Package Model] found by the index (its matrices are parsed on demand)."""

    name: str
    line: int
    first_kw: int
    last_kw: int  # exclusive


@dataclass(frozen=True)
class KeywordLine:
    """One keyword line of the file, as the reader's pass met it (:meth:`IbisIndex.keyword_lines`).

    ``name``: normalised by spec 3.2 rule 7 (any case, ``_`` equals a space, runs of spaces as one);
    ``spelled``: as written between the brackets; ``line``: 1-based. ``block``: where the pass put
    it: ``"top"`` (header, component level, model selectors, [End]; ``in_component`` after the first
    [Component]), ``"model"`` (a [Model] block, its [Model] line included; ``block_name`` the model),
    ``"submodel"`` (a [Submodel] block: not read in 0.6), ``"package"`` (a [Define Package Model]
    block; ``block_name`` the package model) or ``"after_end"`` (after [End]: not read)."""

    index: int
    name: str
    spelled: str
    line: int
    block: str
    block_name: str = ""
    in_component: bool = False


@dataclass(frozen=True)
class MalformedLines:
    """The lines of a file that start with ``[`` and are not keyword lines by the reader's rule (no
    ``]`` on the line, or a name over 80 characters): how many (``count``), the 1-based line numbers
    of the first :data:`MAX_MALFORMED_LISTED` (``lines``) and the first one's text, cut at 40
    characters (``first_text``). The reader reads such a line, if at all, as part of the body of the
    keyword line above it (:meth:`IbisIndex.malformed_keyword_lines`)."""

    count: int = 0
    lines: tuple = ()
    first_text: str = ""


def _guard(fn, *args):
    """Run a parse step; any exception that is not an IbisParseError (a bug, or a shape of hostile
    input nobody foresaw) is reported as ``ibis_internal`` so callers see one exception type."""
    try:
        return fn(*args)
    except IbisParseError:
        raise
    except (IndexError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError, MemoryError) as e:
        src = args[0]
        raise _err("ibis_internal", f"unexpected {type(e).__name__} while parsing", src.file, None) from e


class IbisIndex:
    """Header, components and model selectors parsed; each [Model] and each [Define Package Model]
    indexed (``models``, ``packages``) and parsed on demand by ``parse_model`` /
    ``parse_package_model``. ``diagnostics`` holds what the index found (unsupported keywords with
    their line, warnings); the on-demand parsers add their own to ``Model.diagnostics`` /
    ``PackageModel.diagnostics``."""

    def __init__(self, src: _Source, header: IbisHeader):
        self._src = src
        self.file = src.file
        self.header = header
        self.components: list[Component] = []
        self.model_selectors: dict[str, ModelSelector] = {}
        self.models: dict[str, ModelRef] = {}
        self.packages: dict[str, PackageRef] = {}
        self.diagnostics: list[Diagnostic] = []
        # the [Submodel] blocks the pass skipped, as keyword index ranges [first, last): keyword_lines
        self.submodel_blocks: list[tuple[int, int]] = []
        # stored matrix entries of each package model parsed so far: the file-wide budget
        # MAX_FILE_MATRIX_ENTRIES is their sum, so it holds across single parse_package_model calls;
        # parsing one again replaces its count, a failed parse holds none
        self._package_entries: dict[str, int] = {}

    def keyword_lines(self) -> list[KeywordLine]:
        """Every keyword line of the file in order, each with the block the reader's pass put it in
        (:class:`KeywordLine`): what was read and what was not can be listed without losing one,
        unlike ``diagnostics`` (summarised after ``MAX_DIAGNOSTICS_PER_CODE`` per code, one entry for
        a whole [Submodel] block or for everything after [End])."""
        src = self._src
        kws = src.kws
        n = len(kws)
        block, owner = ["top"] * n, [""] * n
        for kind, refs in (("model", self.models.values()), ("package", self.packages.values())):
            for ref in refs:
                for k in range(ref.first_kw, ref.last_kw):
                    block[k], owner[k] = kind, ref.name
        for first, last in self.submodel_blocks:
            for k in range(first, last):
                block[k] = "submodel"
        names = [kw.name for kw in kws]
        end = names.index("end") if "end" in names else n   # the pass stops at the first [End]
        for k in range(end + 1, n):
            block[k], owner[k] = "after_end", ""
        comp = names.index("component") if "component" in names[:end] else n
        out = []
        for k, kw in enumerate(kws):
            close = src.data.find(b"]", kw.start)
            spelled = src.data[kw.start + 1: close].decode("latin-1")
            out.append(KeywordLine(k, kw.name, spelled, kw.line, block[k], owner[k],
                                   block[k] == "top" and k > comp))
        return out

    def malformed_keyword_lines(self) -> MalformedLines:
        """The lines that start with ``[`` and are not keyword lines (:class:`MalformedLines`): the
        reader's keyword rule does not take them, so they are not in :meth:`keyword_lines`; listed here
        so that nothing starting with ``[`` is dropped without a word (Step E fix M6)."""
        data = self._src.data
        count, lines, first = 0, [], ""
        pos, line = 0, 1
        for m in _MALFORMED_KW_RE.finditer(data):
            count += 1
            if len(lines) >= MAX_MALFORMED_LISTED:
                continue
            line += data.count(b"\n", pos, m.start())
            pos = m.start()
            lines.append(line)
            if not first:
                eol = data.find(b"\n", m.start())
                text = data[m.start(): len(data) if eol < 0 else eol].decode("latin-1").rstrip("\r")
                first = text if len(text) <= 40 else text[:40] + "..."
        return MalformedLines(count, tuple(lines), first)

    @staticmethod
    def _check_mode(on_error: str) -> None:
        if on_error not in ("raise", "collect"):
            raise ValueError("on_error must be 'raise' or 'collect'")

    def parse_model(self, name: str, *, on_error: str = "raise") -> Model:
        """Parse one model's tables. ``on_error="collect"`` returns a stub listed as unsupported
        (with the error as the reason, and an ``error`` diagnostic in the file) instead of raising."""
        self._check_mode(on_error)
        ref = self.models[name]
        try:
            return _guard(_parse_model, self._src, ref)
        except IbisParseError as e:
            if on_error != "collect":
                raise
            diag = Diagnostic("error", e.code, e.message, e.file, e.line, e.keyword)
            return Model(
                name,
                model_type="unknown",
                unsupported=[f"{e.code}: {e.message}"],
                diagnostics=[diag],
                line=ref.line,
            )

    def parse_package_model(self, name: str, *, on_error: str = "raise") -> PackageModel:
        """Parse one package model's pins and matrices (same ``on_error`` as ``parse_model``).
        The file-wide matrix-entry budget (``MAX_FILE_MATRIX_ENTRIES``) is shared by every package
        model of this index, whether parsed one by one or by ``parse_all``: each counts once, with
        the entries of its latest parse."""
        self._check_mode(on_error)
        ref = self.packages[name]
        self._package_entries.pop(name, None)
        used = [sum(self._package_entries.values())]
        before = used[0]
        try:
            pm = _guard(_parse_package, self._src, ref, used)
            self._package_entries[name] = used[0] - before
            return pm
        except IbisParseError as e:
            if on_error != "collect":
                raise
            diag = Diagnostic("error", e.code, e.message, e.file, e.line, e.keyword)
            return PackageModel(
                name, unsupported=[f"{e.code}: {e.message}"], diagnostics=[diag], line=ref.line
            )

    def parse_all(self, *, on_error: str = "raise") -> IbisFile:
        """Every model and package model; the result's ``diagnostics`` are a copy (calling this twice
        does not pile them up)."""
        self._check_mode(on_error)
        out = IbisFile(self.file, self.header, self.components, self.model_selectors, {}, {}, [])
        for name in self.models:
            out.models[name] = self.parse_model(name, on_error=on_error)
        for name in self.packages:
            out.package_models[name] = self.parse_package_model(name, on_error=on_error)
        out.diagnostics = list(self.diagnostics)
        for m in out.models.values():
            out.diagnostics.extend(m.diagnostics)
        for pm in out.package_models.values():
            out.diagnostics.extend(pm.diagnostics)
        return out


def _parse_package(src: _Source, ref: PackageRef, entries_used: list[int]) -> PackageModel:
    return _PackageParser(src, ref, entries_used).run()


def _note(
    diags: list[Diagnostic],
    severity: str,
    code: str,
    message: str,
    file: str,
    line: int | None,
    keyword: str | None = None,
) -> None:
    n = sum(1 for d in diags if d.code == code)
    if n < MAX_DIAGNOSTICS_PER_CODE:
        diags.append(Diagnostic(severity, code, message, file, line, keyword))
    elif n == MAX_DIAGNOSTICS_PER_CODE:
        diags.append(
            Diagnostic("warning", code, "further diagnostics of this kind are not listed", file, line)
        )


def _check_name(name: str, limit: int, what: str, file: str, line: int, diags: list[Diagnostic]) -> None:
    if len(name) > MAX_NAME_CHARS:
        raise _err("ibis_name_too_long", f"{what} name over {MAX_NAME_CHARS} characters", file, line)
    if len(name) > limit:
        _note(
            diags,
            "warning",
            "ibis_name_over_spec",
            f"{what} name over the specification's {limit} characters",
            file,
            line,
        )


def index_ibis_text(text: str | bytes, filename: str = "<string>") -> IbisIndex:
    """Index (and parse the non-model parts of) IBIS / .pkg text. See the module docstring."""
    data = text.encode("utf-8") if isinstance(text, str) else bytes(text)
    return _build_index(data, filename)


def index_ibis_file(path: str | Path) -> IbisIndex:
    return _build_index(_read(path), Path(path).name)


def parse_ibis_text(text: str | bytes, filename: str = "<string>", *, on_error: str = "raise") -> IbisFile:
    """Index plus every model. ``on_error="collect"``: a model that fails is listed unsupported
    (reason = the error) and the file goes on; header, component and package errors always raise."""
    return index_ibis_text(text, filename).parse_all(on_error=on_error)


def parse_ibis_file(path: str | Path, *, on_error: str = "raise") -> IbisFile:
    return index_ibis_file(path).parse_all(on_error=on_error)


# a .pkg has the same grammar as a .ibs: the same readers, named for what the caller holds
parse_pkg_text = parse_ibis_text
parse_pkg_file = parse_ibis_file


def _read(path: str | Path) -> bytes:
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError as e:
        raise _err("ibis_unreadable", f"cannot read the file ({e.strerror})", p.name, None) from e
    if size > MAX_FILE_BYTES:
        raise _err(
            "ibis_file_too_large", f"file is {size} bytes, the limit is {MAX_FILE_BYTES}", p.name, None
        )
    with p.open("rb") as fh:
        return fh.read(MAX_FILE_BYTES + 1)


def _leading_text(data: bytes, end: int, limit: int = 16) -> list[tuple[int, str]]:
    """Non-comment, non-blank lines before the first keyword (default comment character)."""
    out = []
    for k, raw in enumerate(io.StringIO(data[:end].decode("latin-1"), newline="")):
        s = _strip_comment(raw.rstrip("\r\n"), "|").strip()
        if s:
            out.append((k + 1, s))
            if len(out) >= limit:
                break
    return out


def _run_top_level(src: _Source, idx: IbisIndex) -> None:
    _TopLevel(idx).run()


def _build_index(data: bytes, file: str) -> IbisIndex:
    diags: list[Diagnostic] = []
    kws = _scan(data, file, diags)
    src = _Source(data, file, kws)
    names = [k.name for k in kws]
    if "ibis ver" not in names:
        raise _err("ibis_missing_ibis_ver", "no [IBIS Ver] keyword", file, None)
    if names[0] != "ibis ver":
        raise _err(
            "ibis_ver_not_first", "[IBIS Ver] must be the first keyword", file, kws[0].line, kws[0].name
        )
    ver_arg = src.arg(0).split()
    if not ver_arg or not _VER_RE.match(ver_arg[0]):
        raise _err(
            "ibis_bad_ibis_ver",
            f"bad [IBIS Ver] value {_show(' '.join(ver_arg))}",
            file,
            kws[0].line,
            "ibis ver",
        )
    header = IbisHeader(ver_arg[0])
    for line, _ in _leading_text(data, kws[0].start):
        _note(
            diags,
            "warning",
            "ibis_unexpected_text",
            "text before [IBIS Ver] is not read",
            file,
            line,
        )
    if float(ver_arg[0]) > 8.0:
        _note(
            diags,
            "warning",
            "ibis_version_newer",
            f"IBIS {ver_arg[0]} is newer than the 8.0 this reads",
            file,
            kws[0].line,
        )
    idx = IbisIndex(src, header)
    idx.diagnostics = diags
    _guard(_run_top_level, src, idx)
    if header.file_name is None:
        _note(diags, "warning", "ibis_missing_keyword", "[File Name] is missing", file, None)
    if header.file_rev is None:
        _note(diags, "warning", "ibis_missing_keyword", "[File Rev] is missing", file, None)
    if "end" not in names:
        _note(diags, "warning", "ibis_missing_keyword", "[End] is missing", file, None)
    return idx


class _TopLevel:
    """The pass over the keyword lines outside the models (header, components, selectors, packages)."""

    def __init__(self, idx: IbisIndex):
        self.idx = idx
        self.src = idx._src
        self.file = idx.file
        self.diags = idx.diagnostics
        self.comp: Component | None = None

    def run(self) -> None:
        kws = self.src.kws
        n = len(kws)
        i = 0
        while i < n:
            name = kws[i].name
            if name == "end":
                if i + 1 < n:
                    _note(
                        self.diags,
                        "warning",
                        "ibis_content_after_end",
                        "keywords after [End] are not read",
                        self.file,
                        kws[i + 1].line,
                    )
                break
            if name in ("model", "submodel"):
                j = i + 1
                while j < n and kws[j].name not in _BLOCK_END:
                    j += 1
                if name == "model":
                    self._model(i, j)
                else:
                    self.idx.submodel_blocks.append((i, j))
                    self._unsupported(
                        i, "a [Submodel] block is not supported in 0.6 (its tables are ignored)"
                    )
                i = j
                continue
            if name == "define package model":
                i = self._package_block(i)
                continue
            self._dispatch(i, name)
            i += 1

    def _unsupported(self, i: int, message: str | None = None) -> None:
        kw = self.src.kws[i]
        _note(
            self.diags,
            "unsupported",
            "ibis_unsupported_keyword",
            message or f"[{kw.name}] is unsupported in 0.6 and ignored",
            self.file,
            kw.line,
            kw.name,
        )

    # ------------------------------------------------------------------ models
    def _model(self, i: int, j: int) -> None:
        src = self.src
        kw = src.kws[i]
        name = src.arg(i)
        if not name:
            raise _err("ibis_missing_name", "[Model] without a name", self.file, kw.line, "model")
        _check_name(name, SPEC_NAME_CHARS, "model", self.file, kw.line, self.diags)
        if name in self.idx.models:
            raise _err("ibis_duplicate_model", "model name defined twice", self.file, kw.line, "model")
        if len(self.idx.models) >= MAX_MODELS:
            raise _err("ibis_too_many_models", f"more than {MAX_MODELS} models", self.file, kw.line)
        reasons: list[str] = []
        for k in range(i + 1, j):
            kn = src.kws[k].name
            if kn in _MODEL_HANDLED:
                continue
            self._unsupported(k)
            if kn in _MODEL_BLOCKING:
                reasons.append(f"[{kn.title()}] is not supported in 0.6")
        mtype = None
        for _, text in src.peek(i, 200):
            tok = text.replace("=", " ").split()
            if tok and tok[0].lower() == "model_type" and len(tok) == 2:
                mtype = _MODEL_TYPES.get(tok[1].lower())
                break
        if mtype and mtype.lower() in _UNSUPPORTED_TYPES:
            reasons.insert(0, f"Model_type {mtype} is not supported in 0.6")
        end = src.end_of(j - 1)
        self.idx.models[name] = ModelRef(name, kw.line, kw.start, end, i, j, mtype, reasons)

    # ------------------------------------------------------------------ everything else
    def _dispatch(self, i: int, name: str) -> None:  # noqa: C901 (a flat keyword switch)
        src, kw = self.src, self.src.kws[i]
        h = self.idx.header
        if name == "ibis ver":
            src.stray(i, self.diags)
        elif name == "comment char":
            h.comment_char = kw.cc_after
            src.stray(i, self.diags)
        elif name == "file name":
            h.file_name = src.arg(i) or None
            src.stray(i, self.diags)
        elif name == "file rev":
            h.file_rev = src.arg(i) or None
            src.stray(i, self.diags)
        elif name in _FREE_TEXT:
            self._free_text(i, name)
        elif name == "component":
            self._component(i)
            src.stray(i, self.diags, known=("si_location", "timing_location"))
        elif name == "manufacturer":
            if self.comp is not None:
                self.comp.manufacturer = src.arg(i)
                src.stray(i, self.diags)
            else:
                self._unsupported(i, "[Manufacturer] outside a component is ignored")
        elif name == "package":
            self._package(i)
        elif name == "pin":
            self._pins(i)
        elif name == "diff pin" and self.comp is not None:
            self._diff_pins(i)
        elif name == "package model":
            # section 7.2: names a [Define Package Model] (possibly in a .pkg next to this file);
            # resolving it, and its precedence over [Pin] and [Package], is the consumer's job
            self._need_comp(i, name).package_model_name = src.arg(i)
            src.stray(i, self.diags)
        elif name == "model selector":
            self._selector(i)
        elif name in _PKG_KW or name == "end package model":
            self._unsupported(i, f"[{name}] outside [Define Package Model] is ignored")
        else:
            self._unsupported(i)

    def _need_comp(self, i: int, name: str) -> Component:
        if self.comp is None:
            raise _err(
                "ibis_keyword_outside_component",
                f"[{name}] before any [Component]",
                self.file,
                self.src.kws[i].line,
                name,
            )
        return self.comp

    def _free_text(self, i: int, name: str) -> None:
        lines = [self.src.arg(i)] + [t for _, t in self.src.body(i)]
        text = "\n".join(s for s in lines if s)
        if len(text) > MAX_INFO_CHARS:
            _note(
                self.diags,
                "warning",
                "ibis_text_truncated",
                f"[{name}] text kept to {MAX_INFO_CHARS} characters",
                self.file,
                self.src.kws[i].line,
            )
            text = text[:MAX_INFO_CHARS]
        self.idx.header.info[name] = text

    def _component(self, i: int) -> None:
        kw = self.src.kws[i]
        if len(self.idx.components) >= MAX_COMPONENTS:
            raise _err(
                "ibis_too_many_components", f"more than {MAX_COMPONENTS} components", self.file, kw.line
            )
        name = self.src.arg(i)
        if not name:
            raise _err("ibis_missing_name", "[Component] without a name", self.file, kw.line, "component")
        _check_name(name, SPEC_NAME_CHARS, "component", self.file, kw.line, self.diags)
        self.comp = Component(name, line=kw.line)
        self.idx.components.append(self.comp)

    def _package(self, i: int) -> None:
        comp = self._need_comp(i, "package")
        rows: dict[str, Corners] = {}
        for line, text in self.src.body(i, 16):
            tok = _tok(text, self.file, line, "package")
            key = tok[0].lower()
            if key not in ("r_pkg", "l_pkg", "c_pkg") or len(tok) != 4:
                raise _err(
                    "ibis_bad_package_row",
                    "expected 'R_pkg|L_pkg|C_pkg typ min max'",
                    self.file,
                    line,
                    "package",
                )
            if key in rows:
                raise _err(
                    "ibis_duplicate_subparam",
                    f"{tok[0]} given twice in [Package]",
                    self.file,
                    line,
                    "package",
                )
            rows[key] = _triple(tok[1:], self.file, line, "package")
        if len(rows) != 3:
            raise _err(
                "ibis_bad_package_row",
                "[Package] needs R_pkg, L_pkg and C_pkg",
                self.file,
                self.src.kws[i].line,
                "package",
            )
        comp.package = PackageRlc(rows["r_pkg"], rows["l_pkg"], rows["c_pkg"])

    def _pins(self, i: int) -> None:
        comp = self._need_comp(i, "pin")
        kw = self.src.kws[i]
        cols = [t.lower() for t in self.src.arg(i).split()]
        extras = cols[2:] if cols[:2] == ["signal_name", "model_name"] else []
        for c in extras:
            if c not in ("r_pin", "l_pin", "c_pin"):
                raise _err(
                    "ibis_bad_pin_header", f"unknown [Pin] column {_show(c)}", self.file, kw.line, "pin"
                )
        rows = self.src.body(i, MAX_PIN_ROWS)
        seen: set[str] = {p.pin_name for p in comp.pins}
        for line, text in rows:
            tok = text.split()
            if len(tok) not in (3, 3 + len(extras)):
                raise _err(
                    "ibis_bad_pin_row",
                    f"[Pin] row has {len(tok)} columns, expected 3 or {3 + len(extras)}",
                    self.file,
                    line,
                    "pin",
                )
            if tok[0] in seen:
                raise _err("ibis_duplicate_pin", "pin name listed twice in [Pin]", self.file, line, "pin")
            seen.add(tok[0])
            if len(tok[0]) > SPEC_PIN_NAME_CHARS:
                _note(
                    self.diags,
                    "warning",
                    "ibis_name_over_spec",
                    "pin name over the specification's 20 characters",
                    self.file,
                    line,
                )
            vals = {"r_pin": None, "l_pin": None, "c_pin": None}
            if len(tok) > 3:
                for c, t in zip(extras, tok[3:]):
                    vals[c] = parse_number(t, file=self.file, line=line, allow_na=True, keyword="pin")
            comp.pins.append(Pin(tok[0], tok[1], tok[2], vals["r_pin"], vals["l_pin"], vals["c_pin"], line))

    def _diff_pins(self, i: int) -> None:
        """[Diff Pin] (section 5): four or six columns. A row that breaks the rules is a warning and is
        left out: the file's single-ended use does not need it."""
        comp = self._need_comp(i, "diff pin")
        names = {p.pin_name for p in comp.pins}
        seen = {n for d in comp.diff_pins for n in (d.pin, d.inv_pin)}
        for line, text in self.src.body(i, MAX_PIN_ROWS):
            tok = text.split()
            why, values = "", []
            if len(tok) not in (4, 6):
                why = f"it has {len(tok)} columns, expected 4 or 6"
            elif tok[0] == tok[1] or not {tok[0], tok[1]} <= names:
                why = "its two pins are not two pins of [Pin]"
            elif {tok[0], tok[1]} & seen:
                why = "one of its pins is already in another row"
            else:
                try:
                    values = [
                        parse_number(t, file=self.file, line=line, allow_na=True, keyword="diff pin")
                        for t in tok[2:]
                    ]
                except IbisParseError as e:
                    why = str(e)
            if why:
                _note(
                    self.diags,
                    "warning",
                    "ibis_bad_diff_pin_row",
                    f"[Diff Pin] row left out: {why}",
                    self.file,
                    line,
                    "diff pin",
                )
                continue
            seen |= {tok[0], tok[1]}
            comp.diff_pins.append(DiffPin(tok[0], tok[1], *values, line=line))

    def _selector(self, i: int) -> None:
        kw = self.src.kws[i]
        name = self.src.arg(i)
        if not name:
            raise _err(
                "ibis_missing_name", "[Model Selector] without a name", self.file, kw.line, "model selector"
            )
        rows = self.src.body(i, MAX_SELECTOR_ENTRIES + 1)
        if not rows:
            raise _err(
                "ibis_empty_selector",
                "[Model Selector] without entries",
                self.file,
                kw.line,
                "model selector",
            )
        if len(rows) > MAX_SELECTOR_ENTRIES:
            raise _err(
                "ibis_too_many_rows",
                f"more than {MAX_SELECTOR_ENTRIES} selector entries",
                self.file,
                kw.line,
                "model selector",
            )
        entries = []
        for _, text in rows:
            parts = text.split(None, 1)
            entries.append(SelectorEntry(parts[0], parts[1] if len(parts) > 1 else ""))
        if name in self.idx.model_selectors:
            raise _err(
                "ibis_duplicate_selector",
                "model selector defined twice",
                self.file,
                kw.line,
                "model selector",
            )
        self.idx.model_selectors[name] = ModelSelector(name, entries, kw.line)

    def _package_block(self, i: int) -> int:
        """Index a [Define Package Model] block (parsed on demand); returns the next keyword index."""
        src = self.src
        kw = src.kws[i]
        name = src.arg(i)
        if not name:
            raise _err("ibis_missing_name", "[Define Package Model] without a name", self.file, kw.line)
        _check_name(name, SPEC_NAME_CHARS, "package model", self.file, kw.line, self.diags)
        if name in self.idx.packages:
            raise _err("ibis_duplicate_package_model", "package model defined twice", self.file, kw.line)
        n = len(src.kws)
        j = i + 1
        closed = False
        while j < n:
            kn = src.kws[j].name
            if kn == "end package model":
                j += 1
                closed = True
                break
            if kn in ("define package model", "component", "model", "model selector", "submodel", "end"):
                break
            j += 1
        if not closed:
            _note(
                self.diags,
                "warning",
                "ibis_missing_keyword",
                "[End Package Model] is missing",
                self.file,
                kw.line,
                "define package model",
            )
        self.idx.packages[name] = PackageRef(name, kw.line, i, j)
        return j


class _PackageParser:
    """One [Define Package Model] block (section 7): pins, then the R, L, C matrices."""

    def __init__(self, src: _Source, ref: PackageRef, entries_used: list[int]):
        self.src = src
        self.file = src.file
        self.ref = ref
        self.entries_used = entries_used  # one-element list: file-wide count of stored matrix entries
        self.diags: list[Diagnostic] = []
        self.pkg = PackageModel(ref.name, line=ref.line)
        self.matrix: _MatrixBuilder | None = None
        self.pin_index: dict[str, int] = {}
        self.sections = False  # [Number Of Sections] present: stubs are not read in 0.6

    def run(self) -> PackageModel:
        src = self.src
        src.reset_budget()
        pkg = self.pkg
        for i in range(self.ref.first_kw, self.ref.last_kw):
            self._keyword(i, src.kws[i].name)
        self._finish_matrix()
        if pkg.number_of_pins is None:
            _note(
                self.diags,
                "warning",
                "ibis_missing_keyword",
                "[Number Of Pins] is missing",
                self.file,
                pkg.line,
            )
        elif pkg.number_of_pins != len(pkg.pin_numbers):
            raise _err(
                "ibis_pin_count_mismatch",
                f"[Number Of Pins] is {pkg.number_of_pins}, [Pin Numbers] lists {len(pkg.pin_numbers)}",
                self.file,
                pkg.line,
                "number of pins",
            )
        if not self.sections:
            missing = [
                f"[{kind} Matrix]"
                for which, kind in (("inductance_h", "Inductance"), ("capacitance_f", "Capacitance"))
                if getattr(pkg, which) is None
            ]
            if missing:
                raise _err(
                    "ibis_missing_matrix",
                    f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} required (spec 7.3) "
                    "and missing",
                    self.file,
                    pkg.line,
                    "define package model",
                )
            if pkg.resistance_ohm is None:
                _note(
                    self.diags,
                    "info",
                    "ibis_resistance_absent",
                    "no [Resistance Matrix]: all resistances are zero (spec 7.3)",
                    self.file,
                    pkg.line,
                )
        pkg.diagnostics = self.diags
        return pkg

    def _keyword(self, i: int, name: str) -> None:
        src, kw, pkg = self.src, self.src.kws[i], self.pkg
        if name == "define package model":
            src.stray(i, self.diags)
        elif name == "end package model":
            self._finish_matrix()
            src.stray(i, self.diags)
        elif name == "manufacturer":
            pkg.manufacturer = src.arg(i)
            src.stray(i, self.diags)
        elif name == "oem":
            pkg.oem = src.arg(i)
            src.stray(i, self.diags)
        elif name == "description":
            pkg.description = src.arg(i)
            src.stray(i, self.diags)
        elif name == "number of sections":
            _int(src.arg(i), self.file, kw.line, name)
            self.sections = True
            pkg.unsupported.append(
                "[Number Of Sections]: multi-section package stubs are not read in 0.6 "
                "(pin names are, the section data are not)"
            )
            src.stray(i, self.diags)
        elif name == "number of pins":
            pkg.number_of_pins = _int(src.arg(i), self.file, kw.line, name)
            src.stray(i, self.diags)
        elif name == "pin numbers":
            self._pin_numbers(i)
        elif name == "model data":
            src.stray(i, self.diags)
        elif name == "end model data":
            self._finish_matrix()
            src.stray(i, self.diags)
        elif name in _MATRIX_KW:
            self._begin_matrix(i, name)
        elif name == "bandwidth":
            self._bandwidth(i)
            src.stray(i, self.diags)
        elif name == "row":
            self._row(i)
        elif name == "comment char":
            src.stray(i, self.diags)
        else:
            _note(
                self.diags,
                "unsupported",
                "ibis_unsupported_keyword",
                f"[{name}] is unsupported in 0.6 and ignored",
                self.file,
                kw.line,
                name,
            )

    def _pin_numbers(self, i: int) -> None:
        kw = self.src.kws[i]
        rows = self.src.body(i, 4 * MAX_MATRIX_PINS + 1 if self.sections else MAX_MATRIX_PINS + 1)
        pins: list[str] = []
        extra = False
        for line, text in rows:
            if self.sections and _SECTION_LINE_RE.match(text):
                continue  # a continuation line of a stub description (Len=..., Fork, Endfork)
            tok = text.split()
            extra = extra or (len(tok) > 1 and not self.sections)
            if tok[0] in self.pin_index:
                raise _err(
                    "ibis_duplicate_pin",
                    "pin name listed twice in [Pin Numbers]",
                    self.file,
                    line,
                    "pin numbers",
                )
            if len(pins) >= MAX_MATRIX_PINS:
                raise _err(
                    "ibis_matrix_too_large",
                    f"more than {MAX_MATRIX_PINS} package pins",
                    self.file,
                    kw.line,
                    "pin numbers",
                )
            if len(tok[0]) > SPEC_PIN_NAME_CHARS:
                _note(
                    self.diags,
                    "warning",
                    "ibis_name_over_spec",
                    "pin name over the specification's 20 characters",
                    self.file,
                    line,
                )
            self.pin_index[tok[0]] = len(pins)
            pins.append(tok[0])
        if extra:
            _note(
                self.diags,
                "warning",
                "ibis_unexpected_text",
                "text after a pin name is only allowed with [Number Of Sections]; ignored",
                self.file,
                kw.line,
                "pin numbers",
            )
        self.pkg.pin_numbers = pins

    def _begin_matrix(self, i: int, name: str) -> None:
        self._finish_matrix()
        kw = self.src.kws[i]
        words = self.src.arg(i).split()
        kind = _MATRIX_KINDS.get(words[0].lower()) if words else None
        if kind is None:
            raise _err(
                "ibis_unknown_matrix_type",
                f"unknown matrix format {_show(words[0] if words else '')}",
                self.file,
                kw.line,
                name,
            )
        which = _MATRIX_KW[name]
        if getattr(self.pkg, which) is not None:
            raise _err(
                "ibis_duplicate_keyword", f"[{name}] twice in one package model", self.file, kw.line, name
            )
        self.matrix = _MatrixBuilder(which, kind, kw.line, name, self.entries_used)

    def _bandwidth(self, i: int) -> None:
        kw = self.src.kws[i]
        b = self.matrix
        if b is None or b.kind != "banded":
            raise _err(
                "ibis_unexpected_bandwidth",
                "[Bandwidth] outside a Banded_matrix",
                self.file,
                kw.line,
                "bandwidth",
            )
        value = _int(self.src.arg(i), self.file, kw.line, "bandwidth")
        n = len(self.pin_index)
        if value < 0 or value >= max(n, 1):
            raise _err(
                "ibis_bad_bandwidth",
                f"bandwidth {value} does not fit {n} pins",
                self.file,
                kw.line,
                "bandwidth",
            )
        b.bandwidth = value

    def _row(self, i: int) -> None:
        kw = self.src.kws[i]
        b = self.matrix
        if b is None:
            raise _err("ibis_row_outside_matrix", "[Row] outside a matrix", self.file, kw.line, "row")
        b.add_row(self.src.arg(i), self.src.body(i), self.pin_index, kw.line, self.file, self.diags)

    def _finish_matrix(self) -> None:
        b, self.matrix = self.matrix, None
        if b is None:
            return
        setattr(self.pkg, b.which, b.finish(self.file, self.pin_index))


def _int(text: str, file: str, line: int, keyword: str) -> int:
    words = text.split()
    if len(words) != 1 or not words[0].isascii() or not words[0].isdigit() or len(words[0]) > 9:
        raise _err("ibis_bad_number", f"not a non-negative integer: {_show(text)}", file, line, keyword)
    return int(words[0])


def _triple(tokens: list[str], file: str, line: int, keyword: str, *, allow_typ_na: bool = False) -> Corners:
    if len(tokens) != 3:
        raise _err("ibis_bad_triple", f"expected typ min max, got {len(tokens)} values", file, line, keyword)
    typ = parse_number(tokens[0], file=file, line=line, allow_na=allow_typ_na, keyword=keyword)
    mn = parse_number(tokens[1], file=file, line=line, allow_na=True, keyword=keyword)
    mx = parse_number(tokens[2], file=file, line=line, allow_na=True, keyword=keyword)
    return Corners(typ, mn, mx)


class _MatrixBuilder:
    """Accumulates the [Row] blocks of one matrix; ``entries`` is the upper triangle, sparse."""

    def __init__(self, which: str, kind: str, line: int, keyword: str, entries_used: list[int]):
        self.which = which
        self.kind = kind
        self.line = line
        self.keyword = keyword
        self.entries_used = entries_used
        self.bandwidth: int | None = None
        self.entries: dict[tuple[str, str], float] = {}
        self.rows_seen: set[str] = set()
        self.wrap: bool | None = None  # banded: which of the two row conventions this matrix uses
        self.lower_warned = False

    def _store(self, a: str, b: str, v: float, line: int, file: str, pin_index: dict[str, int]) -> None:
        if len(self.entries) >= MAX_MATRIX_ENTRIES or self.entries_used[0] >= MAX_FILE_MATRIX_ENTRIES:
            raise _err(
                "ibis_matrix_too_large",
                f"more than {MAX_MATRIX_ENTRIES} entries in a matrix or {MAX_FILE_MATRIX_ENTRIES} in a file",
                file,
                line,
                "row",
            )
        key = (a, b) if pin_index[a] <= pin_index[b] else (b, a)  # the upper triangle
        old = self.entries.get(key)
        if old is not None:
            if old != v:
                raise _err(
                    "ibis_duplicate_matrix_entry",
                    "matrix entry given twice with different values",
                    file,
                    line,
                    "row",
                )
            return
        self.entries[key] = v
        self.entries_used[0] += 1

    def add_row(
        self,
        name: str,
        body: list[tuple[int, str]],
        pin_index: dict[str, int],
        line: int,
        file: str,
        diags: list[Diagnostic],
    ) -> None:
        if name not in pin_index:
            raise _err(
                "ibis_unknown_matrix_pin",
                f"[Row] names a pin not in [Pin Numbers]: {_show(name)}",
                file,
                line,
                "row",
            )
        if name in self.rows_seen:
            raise _err("ibis_duplicate_matrix_row", "matrix row given twice", file, line, "row")
        self.rows_seen.add(name)
        k, n = pin_index[name], len(pin_index)
        pins = list(pin_index)
        if self.kind == "sparse":
            for ln, text in body:
                tok = text.split()
                if len(tok) % 2:
                    raise _err(
                        "ibis_bad_matrix_row", "Sparse_matrix rows are 'pin value' pairs", file, ln, "row"
                    )
                for p, v in zip(tok[0::2], tok[1::2]):
                    if p not in pin_index:
                        raise _err(
                            "ibis_unknown_matrix_pin",
                            f"column names a pin not in [Pin Numbers]: {_show(p)}",
                            file,
                            ln,
                            "row",
                        )
                    if pin_index[p] < k and not self.lower_warned:
                        self.lower_warned = True
                        _note(
                            diags,
                            "warning",
                            "ibis_matrix_lower_triangle",
                            "a Sparse_matrix entry lies below the diagonal (read as its symmetric twin)",
                            file,
                            ln,
                        )
                    self._store(
                        name, p, parse_number(v, file=file, line=ln, keyword="row"), ln, file, pin_index
                    )
            if (name, name) not in self.entries:
                raise _err(
                    "ibis_missing_diagonal", "Sparse_matrix row without its diagonal entry", file, line, "row"
                )
            return
        tokens: list[tuple[int, str]] = []
        for ln, text in body:
            tokens.extend((ln, t) for t in text.split())
            if len(tokens) > n + 1:  # no legal row is longer than the matrix: stop reading a hostile one
                raise _err("ibis_bad_matrix_row", f"row has more than {n} entries", file, line, "row")
        count = len(tokens)
        wrap = False
        if self.kind == "full":
            expect = n - k
        else:
            if self.bandwidth is None:
                raise _err(
                    "ibis_missing_bandwidth",
                    "Banded_matrix without [Bandwidth] before its rows",
                    file,
                    line,
                    "row",
                )
            band = self.bandwidth
            shrink = min(band + 1, n - k)
            if count == band + 1 and count != shrink:
                wrap = True
            elif count != shrink:
                raise _err(
                    "ibis_bad_matrix_row",
                    f"banded row has {count} entries, expected {shrink} or {band + 1}",
                    file,
                    line,
                    "row",
                )
            if band + 1 != shrink:  # the region where the two conventions differ
                if self.wrap is not None and self.wrap != wrap:
                    raise _err(
                        "ibis_bad_matrix_row", "banded rows mix the two row conventions", file, line, "row"
                    )
                self.wrap = wrap
                if wrap and band > (n - 1) // 2:
                    raise _err(
                        "ibis_bad_bandwidth",
                        "wrapped banded rows need bandwidth <= (N-1)/2",
                        file,
                        line,
                        "row",
                    )
            expect = count
        if count != expect:
            raise _err(
                "ibis_bad_matrix_row", f"row has {count} entries, expected {expect}", file, line, "row"
            )
        for j, (ln, t) in enumerate(tokens):
            col = (k + j) % n if wrap else k + j
            self._store(
                name, pins[col], parse_number(t, file=file, line=ln, keyword="row"), ln, file, pin_index
            )

    def finish(self, file: str, pin_index: dict[str, int]) -> PackageMatrix:
        if self.kind == "banded" and self.bandwidth is None:
            raise _err(
                "ibis_missing_bandwidth", "Banded_matrix without [Bandwidth]", file, self.line, self.keyword
            )
        missing = len(pin_index) - len(self.rows_seen)
        if missing:
            raise _err(
                "ibis_missing_matrix_row",
                f"{missing} of {len(pin_index)} pins have no [Row] in this matrix (spec 7.3: all rows)",
                file,
                self.line,
                self.keyword,
            )
        return PackageMatrix(self.kind, self.bandwidth, self.entries, _MATRIX_UNIT[self.which], self.line)


# ------------------------------------------------------------------------------------ model parse


def _table(src: _Source, i: int, what: str) -> IVTable:
    kw = src.kws[i]
    rows = src.body(i, MAX_IV_ROWS + 1)
    if len(rows) > MAX_IV_ROWS:
        raise _err(
            "ibis_too_many_rows",
            f"[{what}] has {len(rows)} rows, the limit is {MAX_IV_ROWS}",
            src.file,
            kw.line,
            kw.name,
        )
    if len(rows) < MIN_TABLE_ROWS:
        raise _err(
            "ibis_too_few_rows", f"[{what}] needs at least {MIN_TABLE_ROWS} rows", src.file, kw.line, kw.name
        )
    cols = np.full((4, len(rows)), np.nan)
    for r, (line, text) in enumerate(rows):
        tok = text.split()
        if len(tok) != 4:
            raise _err(
                "ibis_bad_table_row", f"table row has {len(tok)} columns, expected 4", src.file, line, kw.name
            )
        cols[0, r] = parse_number(tok[0], file=src.file, line=line, keyword=kw.name)
        for c in (1, 2, 3):
            v = parse_number(tok[c], file=src.file, line=line, allow_na=True, keyword=kw.name)
            cols[c, r] = np.nan if v is None else v
    return IVTable(cols[0], cols[1], cols[2], cols[3], kw.line)


def _waveform(src: _Source, i: int, edge: str) -> Waveform:
    kw = src.kws[i]
    sub: dict[str, float | None] = {}
    rows: list[tuple[int, list[str]]] = []
    for line, text in src.body(i, MAX_WAVEFORM_ROWS + 64):
        tok = _tok(text, src.file, line, kw.name)
        key = tok[0].lower()
        if key in _WAVE_SUB:
            if rows:
                raise _err(
                    "ibis_bad_waveform", "fixture sub-parameter after the table rows", src.file, line, kw.name
                )
            if len(tok) != 2:
                raise _err("ibis_bad_waveform", f"{tok[0]} needs one value", src.file, line, kw.name)
            if _WAVE_SUB[key] in sub:
                raise _err("ibis_duplicate_subparam", f"{tok[0]} given twice", src.file, line, kw.name)
            sub[_WAVE_SUB[key]] = parse_number(tok[1], file=src.file, line=line, keyword=kw.name)
        else:
            if len(rows) >= MAX_WAVEFORM_ROWS:
                raise _err(
                    "ibis_too_many_rows",
                    f"waveform table has more than {MAX_WAVEFORM_ROWS} rows",
                    src.file,
                    line,
                    kw.name,
                )
            if len(tok) != 4:
                raise _err(
                    "ibis_bad_table_row",
                    f"waveform row has {len(tok)} columns, expected 4",
                    src.file,
                    line,
                    kw.name,
                )
            rows.append((line, tok))
    if len(rows) < MIN_TABLE_ROWS:
        raise _err(
            "ibis_too_few_rows", f"waveform needs at least {MIN_TABLE_ROWS} rows", src.file, kw.line, kw.name
        )
    cols = np.full((4, len(rows)), np.nan)
    for r, (line, tok) in enumerate(rows):
        cols[0, r] = parse_number(tok[0], file=src.file, line=line, keyword=kw.name)
        cols[1, r] = parse_number(tok[1], file=src.file, line=line, keyword=kw.name)
        for c in (2, 3):
            v = parse_number(tok[c], file=src.file, line=line, allow_na=True, keyword=kw.name)
            cols[c, r] = np.nan if v is None else v
    spelled = (("r_fixture_ohm", "R_fixture"), ("v_fixture_v", "V_fixture"))  # spec 6.1 spelling
    missing = [name for field_name, name in spelled if sub.get(field_name) is None]
    if missing:
        raise _err(
            "ibis_bad_waveform",
            f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} required (spec 6.1) and missing",
            src.file,
            kw.line,
            kw.name,
        )
    if np.any(np.diff(cols[0]) <= 0):
        raise _err(
            "ibis_bad_waveform", "waveform times are not strictly increasing", src.file, kw.line, kw.name
        )
    return Waveform(edge, cols[0], cols[1], cols[2], cols[3], line=kw.line, **sub)


def _ramp(src: _Source, i: int, diags: list[Diagnostic]) -> Ramp:
    kw = src.kws[i]
    corners: dict[str, RampCorners] = {}
    r_load = None
    for line, text in src.body(i, 64):
        tok = _tok(text, src.file, line, kw.name)
        key = tok[0].lower()
        if key == "r_load":
            if len(tok) != 2:
                raise _err("ibis_bad_ramp", "R_load needs one value", src.file, line, kw.name)
            if r_load is not None:
                raise _err("ibis_duplicate_subparam", "R_load given twice", src.file, line, kw.name)
            r_load = parse_number(tok[1], file=src.file, line=line, keyword=kw.name)
        elif key in ("dv/dt_r", "dv/dt_f"):
            if len(tok) != 4:
                raise _err("ibis_bad_ramp", f"{tok[0]} needs typ min max", src.file, line, kw.name)
            vals = []
            for k, t in enumerate(tok[1:]):
                if t.upper() == "NA" and k > 0:
                    vals.append(None)
                    continue
                parts = t.split("/")
                if len(parts) != 2:
                    raise _err(
                        "ibis_bad_ramp",
                        f"ramp value must be an explicit fraction dV/dt: {_show(t)}",
                        src.file,
                        line,
                        kw.name,
                    )
                dv = parse_number(parts[0], file=src.file, line=line, keyword=kw.name)
                dt = parse_number(parts[1], file=src.file, line=line, keyword=kw.name)
                if dt <= 0.0:
                    raise _err("ibis_bad_ramp", "ramp time must be positive", src.file, line, kw.name)
                vals.append(RampValue(dv, dt))
            if key in corners:
                raise _err("ibis_duplicate_subparam", f"{tok[0]} given twice", src.file, line, kw.name)
            corners[key] = RampCorners(*vals)
        else:
            _note(
                diags,
                "unsupported",
                "ibis_unknown_subparam",
                "unknown [Ramp] sub-parameter ignored",
                src.file,
                line,
                kw.name,
            )
    for key in ("dv/dt_r", "dv/dt_f"):
        if key not in corners:
            _note(
                diags, "warning", "ibis_missing_keyword", f"[Ramp] has no {key}", src.file, kw.line, kw.name
            )
            corners[key] = RampCorners(None)
    return Ramp(corners["dv/dt_r"], corners["dv/dt_f"], r_load, kw.line)


def _range(src: _Source, i: int, diags: list[Diagnostic]) -> Corners:
    kw = src.kws[i]
    tokens = src.arg(i).split()
    line = kw.line
    body = src.peek(i, 17)
    if tokens:
        extra = body
    else:
        if not body:
            raise _err("ibis_missing_value", f"[{kw.name}] without values", src.file, kw.line, kw.name)
        line, text = body[0]
        tokens = text.split()
        extra = body[1:]
    for ln, _ in extra:
        _note(
            diags,
            "warning",
            "ibis_unexpected_text",
            f"extra line under [{kw.name}] is not read",
            src.file,
            ln,
            kw.name,
        )
    return _triple(tokens, src.file, line, kw.name)


def _once(fields: dict, key: str, value: object, file: str, line: int) -> None:
    if key in fields:
        raise _err(
            "ibis_duplicate_subparam", f"sub-parameter {key} given twice in one [Model]", file, line, "model"
        )
    fields[key] = value


def _parse_model(src: _Source, ref: ModelRef) -> Model:  # noqa: C901 (a flat keyword switch)
    file = src.file
    kws = src.kws
    src.reset_budget()
    head = kws[ref.first_kw]
    diags: list[Diagnostic] = []
    fields: dict[str, object] = {}
    mtype = None
    for line, text in src.body(ref.first_kw, 1000):
        tok = _tok(text, file, line, "model")
        key = tok[0].lower()
        if key == "model_type":
            if len(tok) != 2 or tok[1].lower() not in _MODEL_TYPES:
                raise _err(
                    "ibis_bad_model_type",
                    f"unknown Model_type {_show(' '.join(tok[1:]))}",
                    file,
                    line,
                    "model",
                )
            if mtype is not None:
                raise _err("ibis_duplicate_subparam", "Model_type given twice", file, line, "model")
            mtype = _MODEL_TYPES[tok[1].lower()]
        elif key in ("polarity", "enable"):
            allowed = (
                {"non-inverting": "Non-Inverting", "inverting": "Inverting"}
                if key == "polarity"
                else {"active-high": "Active-High", "active-low": "Active-Low"}
            )
            if len(tok) != 2 or tok[1].lower() not in allowed:
                raise _err(
                    "ibis_bad_value", f"bad {tok[0]} value {_show(' '.join(tok[1:]))}", file, line, "model"
                )
            _once(fields, key, allowed[tok[1].lower()], file, line)
        elif key in _MODEL_SCALARS:
            if len(tok) != 2:
                raise _err("ibis_bad_value", f"{tok[0]} needs one value", file, line, "model")
            _once(
                fields,
                _MODEL_SCALARS[key],
                parse_number(tok[1], file=file, line=line, keyword="model"),
                file,
                line,
            )
        elif key in _MODEL_C:
            _once(fields, _MODEL_C[key], _triple(tok[1:], file, line, "model"), file, line)
        else:
            _note(
                diags,
                "unsupported",
                "ibis_unknown_subparam",
                "unknown [Model] sub-parameter ignored",
                file,
                line,
                "model",
            )
    if mtype is None:
        raise _err("ibis_missing_model_type", "[Model] without Model_type", file, head.line, "model")
    if fields.get("c_comp_f") is not None and any(
        fields.get(f) is not None for f in _MODEL_C.values() if f != "c_comp_f"
    ):
        _note(
            diags,
            "info",
            "ibis_c_comp_both",
            "C_comp and C_comp_* both given (IBIS 8.0 section 6.1 [Model]: permitted; under no "
            "circumstances may a tool use C_comp together with the C_comp_* values; the choice "
            "is the consumer's)",
            file,
            head.line,
            "model",
        )
    if not any(fields.get(f) is not None for f in _MODEL_C.values()):
        _note(
            diags,
            "warning",
            "ibis_missing_keyword",
            "model has neither C_comp nor C_comp_*",
            file,
            head.line,
            "model",
        )
    model = Model(ref.name, mtype, line=ref.line, **fields)  # type: ignore[arg-type]
    waves = 0
    seen: set[str] = set()
    for i in range(ref.first_kw + 1, ref.last_kw):
        kn = kws[i].name
        if kn == "comment char":
            src.stray(i, diags)
            continue
        if kn not in _MODEL_HANDLED:
            continue
        if kn in _MODEL_TABLES or kn in _MODEL_RANGES or kn in ("ramp", "model spec"):
            if kn in seen:
                raise _err("ibis_duplicate_keyword", f"[{kn}] twice in one model", file, kws[i].line, kn)
            seen.add(kn)
        if kn in _MODEL_TABLES:
            setattr(model, _MODEL_TABLES[kn], _table(src, i, kn.title()))
        elif kn in _MODEL_RANGES:
            setattr(model, _MODEL_RANGES[kn], _range(src, i, diags))
        elif kn == "ramp":
            model.ramp = _ramp(src, i, diags)
        elif kn in ("rising waveform", "falling waveform"):
            waves += 1
            if waves > MAX_WAVEFORMS_PER_MODEL:
                raise _err(
                    "ibis_too_many_waveforms",
                    f"more than {MAX_WAVEFORMS_PER_MODEL} waveform tables in a model",
                    file,
                    kws[i].line,
                    kn,
                )
            edge = "rising" if kn.startswith("rising") else "falling"
            (model.rising_waveforms if edge == "rising" else model.falling_waveforms).append(
                _waveform(src, i, edge)
            )
        elif kn == "model spec":
            rows = src.body(i, MAX_MODEL_SPEC_ROWS + 1)
            if len(rows) > MAX_MODEL_SPEC_ROWS:
                raise _err(
                    "ibis_too_many_rows",
                    f"[Model Spec] has more than {MAX_MODEL_SPEC_ROWS} rows",
                    file,
                    kws[i].line,
                    kn,
                )
            for line, text in rows:
                tok = text.split()
                if len(tok) != 4:
                    raise _err(
                        "ibis_bad_table_row", "[Model Spec] rows are 'name typ min max'", file, line, kn
                    )
                if tok[0].lower() not in _MODEL_SPEC_NAMES:
                    _note(
                        diags,
                        "unsupported",
                        "ibis_unknown_subparam",
                        "unknown [Model Spec] sub-parameter kept as is",
                        file,
                        line,
                        kn,
                    )
                model.model_spec[tok[0]] = _triple(tok[1:], file, line, kn)
    if (
        mtype.lower() in _OUTPUT_TYPES
        and model.ramp is None
        and not (model.rising_waveforms or model.falling_waveforms)
    ):
        _note(
            diags,
            "warning",
            "ibis_missing_keyword",
            "output model without [Ramp] or waveforms",
            file,
            head.line,
            "model",
        )
    if model.voltage_range_v is None and not all(
        getattr(model, f) is not None
        for f in (
            "pullup_reference_v",
            "pulldown_reference_v",
            "power_clamp_reference_v",
            "gnd_clamp_reference_v",
        )
    ):
        _note(
            diags,
            "warning",
            "ibis_missing_keyword",
            "model has no [Voltage Range] (nor all four references)",
            file,
            head.line,
            "model",
        )
    model.unsupported = [r for r in ref.unsupported_reasons if not r.startswith("Model_type ")]
    if mtype.lower() in _UNSUPPORTED_TYPES:
        model.unsupported.insert(0, f"Model_type {mtype} is not supported in 0.6")
    model.diagnostics = diags
    return model
