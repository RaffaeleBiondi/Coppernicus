"""Plain dataclasses for what the IBIS / .pkg parser (``parser.py``) reads.

Nothing here parses or computes anything: these are the values of the file in SI base units
(volts, amperes, ohms, farads, henries, seconds, degrees Celsius), one field per keyword
sub-parameter, the unit in the field name (``c_comp_f``, ``time_s``, ``r_pin_ohm``). A value
that is ``NA`` in the file is ``None`` (scalars, :class:`Corners`) or NaN (table columns).
Nothing is defaulted here: where the IBIS specification gives a default for an absent
sub-parameter (e.g. ``C_fixture`` = 0, ``R_load`` = 50 ohm, an absent resistance matrix = 0)
the field stays ``None`` and the consumer applies the default and records it as an assumption.

Source: IBIS Version 8.0 (ibis.org/ver8.0), section numbers in the docstrings; the 4.2-era
syntax of vendor files is a subset of it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class Corners:
    """A ``typ min max`` triple (IBIS 8.0 section 3, "typ, min, max format").

    ``min`` is the slow / weak corner of the buffer, ``max`` the fast / strong one (section 9);
    for a voltage range that is the supply tolerance, not the numeric order. ``None`` = ``NA``
    (the specification allows it for min and max, and for the typ of current columns only).
    """

    typ: float | None
    min: float | None = None
    max: float | None = None


@dataclass(frozen=True)
class RampValue:
    """One ``dV/dt`` entry, ``dv/dt`` as the file writes it (not reduced): section 6.1 [Ramp]."""

    dv_v: float
    dt_s: float


@dataclass(frozen=True)
class RampCorners:
    typ: RampValue | None
    min: RampValue | None = None
    max: RampValue | None = None


@dataclass
class Diagnostic:
    """Something the parser did not use or did not like; never raised, always listed.

    ``severity``: ``"info"`` (a spec rule the consumer applies),
    ``"unsupported"`` (a keyword or model class outside the 0.6 subset, ignored),
    ``"warning"`` (suspicious but used), ``"error"`` (only in ``on_error="collect"`` mode: what
    would have been raised). ``line`` is 1-based in the file (``None`` for a whole-file issue).
    """

    severity: str
    code: str
    message: str
    file: str
    line: int | None = None
    keyword: str | None = None


@dataclass
class IbisHeader:
    """[IBIS Ver], [File Name], [File Rev], [Comment Char] and the free-text keywords
    ([Date], [Source], [Notes], [Disclaimer], [Copyright]) in ``info`` (lower-case keys)."""

    ibis_ver: str
    file_name: str | None = None
    file_rev: str | None = None
    comment_char: str = "|"
    info: dict[str, str] = field(default_factory=dict)


@dataclass
class PackageRlc:
    """[Package] (section 5): the default per-pin parasitics, R_pkg/L_pkg/C_pkg by corner."""

    r_pkg_ohm: Corners
    l_pkg_h: Corners
    c_pkg_f: Corners


@dataclass
class Pin:
    """One [Pin] row. The R/L/C columns override [Package] for that pin; ``None`` = absent or ``NA``."""

    pin_name: str
    signal_name: str
    model_name: str
    r_pin_ohm: float | None = None
    l_pin_h: float | None = None
    c_pin_f: float | None = None
    line: int | None = None


@dataclass(frozen=True)
class DiffPin:
    """One [Diff Pin] row (section 5): the non-inverting pin, its inverting pin, the receiver's
    differential threshold and the launch delays of the non-inverting pin relative to the inverting one.
    ``None`` = ``NA`` or a column the row does not have."""

    pin: str
    inv_pin: str
    vdiff_v: float | None = None
    tdelay_typ_s: float | None = None
    tdelay_min_s: float | None = None
    tdelay_max_s: float | None = None
    line: int | None = None

    def tdelay_s(self, corner: str) -> float:
        """The launch delay at ``corner`` (section 5: ``NA`` is 0 s in the typ and min columns and the
        typ value in the max column; four columns are ``NA`` in the last two)."""
        typ = 0.0 if self.tdelay_typ_s is None else self.tdelay_typ_s
        if corner == "min":
            return 0.0 if self.tdelay_min_s is None else self.tdelay_min_s
        if corner == "max":
            return typ if self.tdelay_max_s is None else self.tdelay_max_s
        return typ


@dataclass
class Component:
    name: str
    manufacturer: str | None = None
    package: PackageRlc | None = None
    pins: list[Pin] = field(default_factory=list)
    # [Package Model] (spec 7.2): names a [Define Package Model], possibly in a .pkg next to the .ibs.
    # Resolving it is the consumer's job; its precedence is [Package Model] > [Pin] R/L/C > [Package].
    package_model_name: str | None = None
    line: int | None = None
    diff_pins: list[DiffPin] = field(default_factory=list)

    def diff_pin(self, pin_name: str) -> DiffPin | None:
        """The [Diff Pin] row ``pin_name`` is in, as either pin; None when it is in none."""
        return next((d for d in self.diff_pins if pin_name in (d.pin, d.inv_pin)), None)


@dataclass
class SelectorEntry:
    model_name: str
    description: str


@dataclass
class ModelSelector:
    """[Model Selector] (section 5): the first entry is the default for the pins that call it."""

    name: str
    entries: list[SelectorEntry]
    line: int | None = None

    @property
    def default_model_name(self) -> str:
        return self.entries[0].model_name


@dataclass(eq=False)
class IVTable:
    """[Pullup] / [Pulldown] / [POWER Clamp] / [GND Clamp] (section 6.1): voltage and typ/min/max
    current columns, NaN where the file has ``NA``. Voltages are as in the file: the [Pullup] and
    [POWER Clamp] tables are Vcc-relative (``Vtable = Vcc - Vout``), the others ground-relative
    (unless a [... Reference] keyword says otherwise); in an ECL model the [Pulldown] table is
    Vcc-relative too. The tables exclude nothing: the clamps are
    separate tables, [Pullup] and [Pulldown] are the three-state-minus-enabled structures."""

    voltage_v: np.ndarray
    current_typ_a: np.ndarray
    current_min_a: np.ndarray
    current_max_a: np.ndarray
    line: int | None = None


@dataclass(eq=False)
class Waveform:
    """One [Rising Waveform] or [Falling Waveform] table (section 6.1) with its fixture.

    ``r_fixture_ohm`` and ``v_fixture_v`` are required by the specification (6.1) and by the parser
    (a table without them is an error). The optional ``c_fixture_f``, ``l_fixture_h`` and the
    ``*_dut`` fields are ``None`` when the file does not give them; the specification then defaults
    them to zero (the consumer applies it and records the assumption). ``v_fixture_min_v`` /
    ``v_fixture_max_v`` may be present on one table of a pair only. The table includes C_comp and
    excludes the package (unless ``*_dut`` are given)."""

    edge: str  # "rising" | "falling"
    time_s: np.ndarray
    v_typ_v: np.ndarray
    v_min_v: np.ndarray
    v_max_v: np.ndarray
    r_fixture_ohm: float | None = None
    v_fixture_v: float | None = None
    v_fixture_min_v: float | None = None
    v_fixture_max_v: float | None = None
    c_fixture_f: float | None = None
    l_fixture_h: float | None = None
    r_dut_ohm: float | None = None
    l_dut_h: float | None = None
    c_dut_f: float | None = None
    line: int | None = None


@dataclass
class Ramp:
    """[Ramp] (section 6.1): 20 %-80 % slew as the explicit fractions of the file; ``r_load_ohm``
    is ``None`` when absent (the specification's default is 50 ohm)."""

    dv_dt_r: RampCorners
    dv_dt_f: RampCorners
    r_load_ohm: float | None = None
    line: int | None = None


@dataclass
class Model:
    """A [Model] section (section 6.1) with the keywords of the 0.6 subset.

    ``unsupported`` lists, in words, why this model cannot be simulated in 0.6 (e.g. it uses
    [Add Submodel], or is a Series model); an empty list means every keyword of the model that
    matters was understood (a model that uses [Add Submodel], [Rgnd], [Rpower], [Rac], [Cac],
    [Receiver Thresholds], [External Reference], a Series or differential type ... is listed here).
    Keywords that were ignored are in the file's ``diagnostics``.
    The C_comp / C_comp_* pair: both may be present (section 6.1 permits it); both are stored and
    an ``info`` diagnostic is listed. A simulator must never use C_comp together with the C_comp_*
    values (section 6.1): the consumer chooses one.
    """

    name: str
    model_type: str
    polarity: str | None = None
    enable: str | None = None
    vinl_v: float | None = None
    vinh_v: float | None = None
    vmeas_v: float | None = None
    vref_v: float | None = None
    cref_f: float | None = None
    rref_ohm: float | None = None
    rref_diff_ohm: float | None = None
    cref_diff_f: float | None = None
    c_comp_f: Corners | None = None
    c_comp_pullup_f: Corners | None = None
    c_comp_pulldown_f: Corners | None = None
    c_comp_power_clamp_f: Corners | None = None
    c_comp_gnd_clamp_f: Corners | None = None
    temperature_range_c: Corners | None = None
    voltage_range_v: Corners | None = None
    pullup_reference_v: Corners | None = None
    pulldown_reference_v: Corners | None = None
    power_clamp_reference_v: Corners | None = None
    gnd_clamp_reference_v: Corners | None = None
    pullup: IVTable | None = None
    pulldown: IVTable | None = None
    power_clamp: IVTable | None = None
    gnd_clamp: IVTable | None = None
    ramp: Ramp | None = None
    rising_waveforms: list[Waveform] = field(default_factory=list)
    falling_waveforms: list[Waveform] = field(default_factory=list)
    model_spec: dict[str, Corners] = field(default_factory=dict)  # [Model Spec], keys as in the file
    unsupported: list[str] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)  # found while parsing this model
    line: int | None = None


@dataclass
class PackageMatrix:
    """One R, L or C matrix of a [Define Package Model] (section 7).

    Only the upper triangle is stored, sparsely: ``entries[(row_pin, col_pin)]`` for the entries
    the file gives (Full, Banded and Sparse formats alike); symmetry is applied by :meth:`value`.
    Absent entries are zero. C holds Maxwell (induction) coefficients: the mutuals are negative.
    """

    kind: str  # "full" | "banded" | "sparse"
    bandwidth: int | None
    entries: dict[tuple[str, str], float]
    unit: str = ""  # "ohm" | "H" | "F": the unit of every entry (``value`` is in it)
    line: int | None = None

    def value(self, pin_a: str, pin_b: str) -> float:
        got = self.entries.get((pin_a, pin_b))
        if got is None:
            got = self.entries.get((pin_b, pin_a))
        return 0.0 if got is None else got

    def diagonal(self, pin: str) -> float:
        return self.value(pin, pin)

    def has_coupling(self) -> bool:
        """Is any off-diagonal entry non-zero (what 0.6 ignores, with a warning)."""
        return any(a != b and v != 0.0 for (a, b), v in self.entries.items())


@dataclass
class PackageModel:
    """[Define Package Model] ... [End Package Model] (section 7). ``resistance_ohm`` is
    ``None`` when the keyword is absent (the specification: all zero; an ``info`` diagnostic says so).
    ``inductance_h`` and ``capacitance_f`` are required (a missing one is an error) unless
    [Number Of Sections] is used, which makes the package unsupported in 0.6."""

    name: str
    manufacturer: str | None = None
    oem: str | None = None
    description: str | None = None
    number_of_pins: int | None = None
    pin_numbers: list[str] = field(default_factory=list)
    resistance_ohm: PackageMatrix | None = None
    inductance_h: PackageMatrix | None = None
    capacitance_f: PackageMatrix | None = None
    unsupported: list[str] = field(default_factory=list)  # why 0.6 cannot use it (e.g. multi-section stubs)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    line: int | None = None


@dataclass
class IbisFile:
    """Everything of one .ibs or .pkg file: header, components, models by name, package models
    by name, and the diagnostics (unsupported keywords with their line, warnings)."""

    file: str
    header: IbisHeader
    components: list[Component] = field(default_factory=list)
    model_selectors: dict[str, ModelSelector] = field(default_factory=dict)
    models: dict[str, Model] = field(default_factory=dict)
    package_models: dict[str, PackageModel] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)
