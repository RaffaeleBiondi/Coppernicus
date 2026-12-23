"""The project file: which board, which rails, their sources, loads and limits.

Engine-independent plain dataclasses, saved as YAML (``*.coppernicus.yml``). The board path
is stored relative to the project file so a project folder can be moved as a whole.

A *rail* is one power net. Its *sources* are parts whose pins are held at a fixed voltage
(a regulator output); its *loads* are parts whose pins draw a current, split equally across
the pins (that is what the engine solves). Pins are given as a list of pad numbers, glob
patterns (``"A*"``), or ``None`` / ``"all"`` for every pin of the part on the rail's net.

Version 2 adds what a whole power tree needs (every field optional, omitted from the file
while at its default, so files written before it load and save unchanged):

* a source's ``kind`` (``"source"``, ``"ldo"``, ``"smps"``), ``efficiency`` (a fraction,
  switchers) and ``quiescent_a``, and the pins of its ``input``, ``ground``, ``sense`` and
  ``ground_sense``;
* a load's ``ground`` pins, where its current returns;
* ``links``: parts that join two nets with a resistance (ferrites, sense resistors, fuses);
* ``engine_options``: an engine-specific passthrough, checked by the engine.

A pin reference is saved as a mapping ``{ref, net, pins}``; ``ref`` is omitted when it is the
terminal's own part. See ``docs/engine-mapping.md`` for how the engine reads these fields.

The AC impedance solve (Task 9) adds ``probes`` (where |Z|(f) is looked into, with an optional
target), ``capacitors`` (RLC models of the parts) and ``ac`` (the sweep, each source's control
loop bandwidth, each link's series inductance), each omitted while empty or at its default.

The DC-DC noise solve (Task 10) adds ``aggressors`` (switchers: switching frequency, edges,
phases, ripple probes), ``victims`` (signal nets, their driver, receiver, type and noise
margin) and ``noise`` (the solve's options), each omitted while empty or at its default.

The tolerance stack-up (Task 11) adds a load's tolerances (``tol_pct``, ``dc_tol_pct``,
``ac_tol_pct``, or the same in mV from nominal as ``_mv``) and entered parts (``ripple_mv``,
``transient_mv``), a source's DC accuracy (``accuracy_pct`` or ``accuracy_mv``), each a number
(± that) or a signed ``[below, above]`` as datasheets write it, and ``tolerance`` (how ripple
adds, full band or 20 MHz), each omitted while unset or at its default.

The board's temperature over time (0.6.2) adds ``thermal: transient:`` (load states, timelines, the
time step, probes, heat capacities, limits: :class:`ThermalTransientOptions`), omitted while unset. The
watts a part dissipates by itself are ``thermal: dissipation_w`` (reference -> W), and the same key in a
state of the transient; both omitted while empty.

Signal integrity (SI, Task 1.7; design spec A4, D7, D15) adds one ``si:`` block, omitted while
empty, with five optional parts, each strict (an unknown key is an error naming it) and saved
without the keys at their default:

* ``materials``: overrides of the board's stackup values (dielectrics between two copper
  layers, the solder mask, the copper), each with an optional ``source`` text;
* ``models``: IBIS models by name, each a file of the user's IBIS library (D15) given by its
  name there and its sha256, never a path. Loading checks only the form of the entries, so a
  project loads without the library (a PI user, a CI runner); before any SI use,
  :func:`coppernicus.ibis_library.resolve_si_models` finds the files (the library, its folder,
  import and listing are that module's, Task 3.5; the name is still importable from here), and a
  file missing from the library, or with another sha256, is an error with a hint; nothing is
  re-resolved;
* ``channels``: the lines to analyse, as the user confirmed them from the channel proposal
  (``coppernicus.engine.si.channel``): nets, series and shunt parts with their values, reference
  nets, one driver and the receivers; part values, reference nets, the driver and the
  receivers carry ``confirmed`` (D7, A9: nothing unconfirmed is used; the nets a user lists
  and the models are the user's own entries);
* ``stackup_variants``: named sets of material overrides the stackup sweep runs next to the base
  case (D9; Task P), each also taking a dielectric's ``thickness_mm`` and the copper's
  ``thickness_mm: {layer: mm}`` and ``etch`` (Task 3.6: ``coppernicus.service.si_sweep``);
* ``pairs`` (0.7): differential pairs of two channels, ``p`` and ``n``, with the parts across
  them, the user's Zdiff, Zcm and skew limits and ``confirmed``;
* ``crosstalk`` (0.7): victim groups: the victim (a channel or a pair), its aggressors (``auto``,
  or a list, each with its edge's ``direction`` and ``delay_s``; a pair is written as its name in
  ``channel`` and its direction is P's, N switching the other way), ``max_aggressors``,
  ``victim_states``, ``quiet_nets``, ``other_nets`` (the drive of nets with no channel, with
  ``confirmed``) and ``limits.noise_peak_v``; a pair's name is no channel's;
* ``options``: the extraction and waveform error targets, the window, the copper's temperature
  and the transient's timestep factor.

The copper's ``etch: {top_width_reduction_mm_per_mm: k}`` (Task 1.8) is the trapezoid of
``engine.si.extract``: a track's top is narrower than its base by k times the copper thickness
(W_top = W - k T; 0, the default, keeps rectangles; LordOfTheOhms' rule is 0.7); the base is
the wide side on every layer (inner layers: the bottom, the extractor's default).

A channel's ``limits`` also take ``z0_min_ohm`` and ``z0_max_ohm`` (Task 1.8's fix round), kept
apart from the waveform limits (:data:`SI_Z0_LIMIT_KEYS`): ``si extract`` judges each section's
line impedance, with its estimated extraction error, against them; either may be given alone.

Task P added what the M2 transient reads (spec A4): a channel's ``observe``, ``stimulus``,
``limits`` (the waveform limits, :data:`SI_LIMIT_KEYS`) and ``sweep``, a receiver's
``thresholds``, the simple driver and receiver models, a shunt part's ``rail_v``, the
``stackup_variants`` and the options ``copper_temp_c`` and ``timestep_factor``.

The block holds no path, so nothing in it depends on where the project or the user's library is.
Names (nets, parts, pins, layers, models) must be YAML text, and a key given twice in one mapping
of the block is an error (:func:`check_si_duplicate_keys`); outside the block it loads, the last one
winning, with a warning (:func:`duplicate_key_warnings`, :attr:`Project.load_warnings`). The
stimulus and the receiver thresholds have one schema, shared by load, save and the engine's build:
:func:`check_si_stimulus`, :func:`check_si_thresholds`.
"""

from __future__ import annotations

import dataclasses
import math
import os
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, TypeVar, Union

import yaml

from coppernicus.thermal_transient import (
    HeatProbe,
    PartHeatOverride,
    ThermalState,
    ThermalTransientOptions,
    TimelineStep,
    check_request,
)

PinSpec = Optional[List[str]]

SOURCE_KINDS = ("source", "ldo", "smps")     # ideal supply, linear regulator, switcher
# A source's pin references (input, ground and sense pins) and a load's.
SOURCE_PIN_REFS = ("input", "ground", "sense", "ground_sense")
LOAD_PIN_REFS = ("ground",)
# Task 11: a load's tolerances (each a % of nominal or mV from it, never both), its entered
# parts, a source's DC accuracy; and how several aggressors' ripple adds.
LOAD_TOLERANCE_KEYS = ("tol_pct", "tol_mv", "dc_tol_pct", "dc_tol_mv", "ac_tol_pct", "ac_tol_mv")
LOAD_PART_KEYS = ("ripple_mv", "transient_mv")
SOURCE_ACCURACY_KEYS = ("accuracy_pct", "accuracy_mv")
RIPPLE_SUMS = ("linear", "rss")


class ProjectError(ValueError):
    """The project file is malformed."""


class ProjectWarning(UserWarning):
    """Something in a project file that loads but deserves a look (a key given twice outside
    ``si:``; two copper temperatures that differ). :meth:`Project.load` issues it, and
    :attr:`Project.load_warnings` keeps the same texts."""


def tolerance_pair(value: Any, what: str) -> Optional[Tuple[float, float]]:
    """A tolerance, an accuracy or an entered part as ``(below, above)``, signed as datasheets
    write it: a number ``n`` is ± n, ``(-n, n)``; a pair ``[below, above]`` needs below ≤ 0 and
    above ≥ 0 (Coppernicus's rule; KiPI has none). 0 is a value; None stays None. Raises
    :class:`ProjectError` naming ``what``."""
    if value is None:
        return None
    shape = f"{what} must be a number (± that) or [below, above], not {value!r}"

    def number(x) -> float:
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            raise ProjectError(shape)
        if not math.isfinite(x):
            raise ProjectError(f"{what} must be finite, not {value!r}")
        return float(x)
    if isinstance(value, (list, tuple)):
        if len(value) != 2:
            raise ProjectError(shape)
        below, above = number(value[0]), number(value[1])
    else:
        x = number(value)
        if x < 0:
            raise ProjectError(f"{what}: one number is ± that, so it cannot be negative; give "
                               f"[below, above] (e.g. [{x:g}, 0])")
        below, above = -x, x
    if below > 0:
        raise ProjectError(f"{what}: below ({below:g}) must be ≤ 0 and above ≥ 0, as datasheets "
                           "write −5 / +3: [-5, 3]")
    if above < 0:
        raise ProjectError(f"{what}: above ({above:g}) must be ≥ 0 and below ≤ 0, as datasheets "
                           "write −5 / +3: [-5, 3]")
    return below, above


def _check_tolerances(terminal, keys: Sequence[str], owner: str) -> None:
    """Each of ``keys`` on ``terminal`` as a ``(below, above)`` pair (:func:`tolerance_pair`),
    and never a ``_pct`` with its ``_mv``."""
    for key in keys:
        setattr(terminal, key, tolerance_pair(getattr(terminal, key), f"{owner}: {key}"))
    for key in keys:
        if key.endswith("_pct"):
            mv = key[:-len("_pct")] + "_mv"
            if mv in keys and getattr(terminal, key) is not None and getattr(terminal, mv) is not None:
                raise ProjectError(f"{owner}: {key} and {mv} are both set: give one of them (a % of "
                                   "nominal, or mV from nominal)")


def _pair_out(pair: Tuple[float, float]):
    """A pair as written to the file: one number when symmetric (± that), else [below, above]."""
    below, above = pair
    return above if below == -above else [below, above]


def parse_pins(value: Any) -> PinSpec:
    """``None``/``"all"``/``"*"`` → every pin; ``"1, 2"`` or ``[1, "2"]`` → a list of strings."""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if text.lower() in ("", "all", "*"):
            return None
        return [p.strip() for p in text.split(",") if p.strip()]
    if isinstance(value, (int, float)):
        return [str(value)]
    if isinstance(value, (list, tuple)):
        pins = [str(p).strip() for p in value if str(p).strip()]
        return pins or None
    raise ProjectError(f"pins must be 'all', a comma-separated string or a list, not {value!r}")


def pins_text(pins: PinSpec) -> str:
    return "all" if pins is None else ", ".join(pins)


@dataclass
class Source:
    """Pins of ``ref`` held at ``voltage`` (a regulator output, a connector supply).

    For a power tree: an ``"ldo"`` or ``"smps"`` draws its input current from the pins of
    ``input`` (LDO: I_out + I_q; switcher: V_out·I_out / (efficiency·V_in) + I_q). Pin
    references (``input_*``, ``ground_*``, ``sense_*``, ``ground_sense_*``) are set when their
    ``*_net`` is; an empty ``*_ref`` means this source's own part."""
    ref: str
    voltage: float
    pins: PinSpec = None
    name: str = ""
    kind: str = "source"
    efficiency: Optional[float] = None       # fraction 0–1, switchers only
    quiescent_a: float = 0.0
    input_ref: str = ""
    input_pins: PinSpec = None
    input_net: str = ""
    ground_ref: str = ""
    ground_pins: PinSpec = None
    ground_net: str = ""
    # Remote sense: the voltage is regulated at these pins (above ground_sense, if set).
    sense_ref: str = ""
    sense_pins: PinSpec = None
    sense_net: str = ""
    ground_sense_ref: str = ""
    ground_sense_pins: PinSpec = None
    ground_sense_net: str = ""
    # Part data (neither changes a DC solve): the rated output current (KiCad field PI_IMAX;
    # shown next to I_out, and judged in the power tree: coppernicus.power_tree.judge_ratings)
    # and a switcher's fixed switching frequency (PI_FSW; the switching frequency of a noise
    # aggressor on this source that gives no fsw_hz of its own: engine.noise._source_fsw).
    current_limit_a: Optional[float] = None
    fsw_hz: Optional[float] = None
    # More pads held at the same voltage, on other parts: one terminal, not parallel sources
    # (a battery of cell holders in parallel). "REF.PAD" entries, the pad may be a glob
    # ("BT5.*": every pad of BT5 on the rail). None: the source's own pads only.
    extra_pins: Optional[List[str]] = None
    # The ground's twin: more pads of its ground terminal, on other parts of ``ground_net``
    # (a battery's negative pole on several cell holders), all held at the ground's 0 V
    # reference with its ground pins in the power tree. "REF.PAD" entries, the pad may be a
    # glob. None: its ground pins only (on ``ground_ref``).
    extra_ground_pins: Optional[List[str]] = None
    # Task 11: the DC accuracy of its set voltage, as (below, above) in % of it or in mV from
    # it (one of the two; None: not entered, and the tolerance stack-up is then not judged).
    accuracy_pct: Optional[Tuple[float, float]] = None
    accuracy_mv: Optional[Tuple[float, float]] = None

    def __post_init__(self):
        _check_tolerances(self, SOURCE_ACCURACY_KEYS, f"source {self.ref}")

    @property
    def label(self) -> str:
        return self.name or self.ref


@dataclass
class Load:
    """Pins of ``ref`` drawing ``current`` amps in total, split equally across the pins;
    with ``ground_net`` set, the current returns through those ground pins.

    Task 11: its tolerances, each (below, above) in % of nominal (the set voltage of the source
    driving its rail) or in mV from it, never both: ``tol_*`` the whole band, ``dc_tol_*`` its
    DC share, ``ac_tol_*`` its AC share; and parts entered from a datasheet or a measurement,
    ``ripple_mv`` and ``transient_mv``, (below, above) mV from nominal. None: not set."""
    ref: str
    current: float
    pins: PinSpec = None
    name: str = ""
    ground_ref: str = ""
    ground_pins: PinSpec = None
    ground_net: str = ""
    tol_pct: Optional[Tuple[float, float]] = None
    tol_mv: Optional[Tuple[float, float]] = None
    dc_tol_pct: Optional[Tuple[float, float]] = None
    dc_tol_mv: Optional[Tuple[float, float]] = None
    ac_tol_pct: Optional[Tuple[float, float]] = None
    ac_tol_mv: Optional[Tuple[float, float]] = None
    ripple_mv: Optional[Tuple[float, float]] = None
    transient_mv: Optional[Tuple[float, float]] = None

    def __post_init__(self):
        _check_tolerances(self, LOAD_TOLERANCE_KEYS + LOAD_PART_KEYS, f"load {self.ref}")

    @property
    def label(self) -> str:
        return self.name or self.ref

    def has_tolerance(self) -> bool:
        """Whether any of its tolerances is set (else it is shown, never judged)."""
        return any(getattr(self, k) is not None for k in LOAD_TOLERANCE_KEYS)


@dataclass
class Link:
    """A part joining two nets with a resistance (ferrite, sense resistor, fuse): its pins
    ``pins_a`` on ``net_a`` and ``pins_b`` on ``net_b``. Nets joined by links are solved
    together as one group in a power-tree solve."""
    name: str
    ref: str
    pins_a: PinSpec
    net_a: str
    pins_b: PinSpec
    net_b: str
    resistance_ohm: float


def pin_ref(terminal, what: str) -> Optional[Tuple[str, PinSpec, str]]:
    """``(ref, pins, net)`` of a terminal's pin reference ``what`` (``"input"``, ``"ground"``,
    …), the part defaulting to the terminal's own; ``None`` when its net is not set."""
    net = getattr(terminal, f"{what}_net")
    if not net:
        return None
    return getattr(terminal, f"{what}_ref") or terminal.ref, getattr(terminal, f"{what}_pins"), net


T = TypeVar("T", Source, Load)


def carry_over(old: Sequence[T], new: Sequence[T],
               origins: Optional[Sequence[Optional[int]]] = None) -> List[T]:
    """``new`` terminals, from an editor that shows only name, ref, pins and the value, with
    every other field (a regulator's kind, input, ground and sense pins…) taken from the
    matching ``old`` terminal.

    With ``origins`` (for each new terminal, the index in ``old`` of the row it was edited
    from, ``None`` for a new row) the match is that row, as long as it is still the same
    part: a row keeps its own fields whatever happens to its pins, and gets them back when
    its part is picked again. Without it: the same part with the same pins, else the same
    part. A terminal with no match keeps the defaults."""
    unused = list(old)
    out = []
    for i, n in enumerate(new):
        if origins is not None:
            k = origins[i] if i < len(origins) else None
            match = old[k] if k is not None and 0 <= k < len(old) and old[k].ref == n.ref else None
        else:
            match = (next((o for o in unused if o.ref == n.ref and o.pins == n.pins), None)
                     or next((o for o in unused if o.ref == n.ref), None))
            if match is not None:
                unused.remove(match)
        if match is None:
            out.append(n)
            continue
        value = "voltage" if isinstance(n, Source) else "current"
        out.append(dataclasses.replace(match, ref=n.ref, pins=n.pins, name=n.name,
                                       **{value: getattr(n, value)}))
    return out


@dataclass
class Limits:
    """Pass/fail limits set by the user. ``None`` = not checked: problems are then ranked,
    never judged."""
    max_drop_pct: Optional[float] = None
    max_current_density: Optional[float] = None    # A/mm^2
    max_via_current: Optional[float] = None         # A
    # For a ground net: the largest rise above its 0 V reference, mV (power-tree ground
    # groups, and the net solved alone: the largest deviation from its source voltage).
    max_ground_rise_mv: Optional[float] = None


@dataclass
class Rail:
    net: str
    sources: List[Source] = field(default_factory=list)
    loads: List[Load] = field(default_factory=list)
    limits: Limits = field(default_factory=Limits)
    # Nets joined to this one by net-tie footprints are solved with it, the tie a short.
    follow_net_ties: bool = True
    # Use this rail even where the board's KiCad footprint fields define the net (which
    # otherwise win; see coppernicus.board_fields). Saved only when on.
    override_board_fields: bool = False


@dataclass
class Settings:
    max_edge_mm: float = 0.5                  # largest mesh edge on planes
    # None: the engine's default plating table (IPC-6012 Class 2 minimum average, by hole
    # type); a number: that plating for every plated hole.
    via_plating_um: Optional[float] = None
    copper_temp_c: float = 20.0               # resistivity is referenced to 20 °C
    # What-if copper thickness by layer name, mm (1 oz = 0.035). Empty: the board file's.
    # The board file is never changed; real changes of copper weight are made in KiCad.
    copper_thickness_mm: Dict[str, float] = field(default_factory=dict)
    # Advanced, the mesh near plated holes (KiPI's SolveSettings): the smallest element, at a
    # hole wall, mm, and how fast elements grow away from it (mm of edge per mm of distance;
    # 0 turns the grading off). None: KiPI's defaults (0.02 mm, 0.2). Saved only when set.
    min_edge_mm: Optional[float] = None
    grading: Optional[float] = None
    # The mesher (coppernicus.engine.meshing): "rust" (the default, Coppernicus's own) or
    # "triangle" (KiPI's own). None: the app's setting, else the default. A CLI --mesher
    # or the MCP mesher argument wins over it. Saved only when set.
    mesher: Optional[str] = None

    def __post_init__(self):
        self.copper_thickness_mm = check_copper_thickness(self.copper_thickness_mm)
        self.min_edge_mm, self.grading = check_mesh_near_holes(self.min_edge_mm, self.grading)
        self.mesher = check_mesher(self.mesher)


# Where a regulator's conversion loss (input − output power) heats the board: "output_pads",
# KiPI's own placement (its output pins); "part_pads", spread evenly over every copper pad of
# its part, all nets: the part with its input pins (an external-inductor buck's IC, not the
# inductor its output is held at), with ThermalOptions.output_part_heat_pct's share, when
# entered, on the output part's pads instead.
REGULATOR_HEAT = ("output_pads", "part_pads")


@dataclass
class ThermalOptions:
    """The board temperature: an electro-thermal power-tree solve (KiPI's co-simulation),
    which heats the copper with its own losses and solves it again at that temperature.
    Defaults are KiPI's (``kipi/dc/thermal/model.py`` ThermalSettings). The limits are the
    user's and are judged by Coppernicus (:mod:`coppernicus.temperature`); ``None`` = not
    checked. Saved as a ``thermal:`` block holding only the keys not at their default."""
    enabled: bool = False          # Ctrl+T, solve --tree and solve_tree also solve the temperature
    ambient_c: float = 25.0
    iterations: int = 3            # electro-thermal passes, at least 1
    airflow_m_s: float = 0.0
    grid_mm: float = 0.0           # square cell size; 0 = automatic (KiPI: ~250 cells across)
    load_heat: bool = False        # also the loads' own power, at their pins (KiPI 1.0.2: component_heat)
    max_temp_c: Optional[float] = None
    max_rise_c: Optional[float] = None      # above ambient_c
    regulator_heat: str = "output_pads"     # see REGULATOR_HEAT
    # regulator_heat "part_pads" only: regulator name (as in the power tree) -> the share, in
    # % of its conversion loss, on the pads of the part its output is held at when that is not
    # the part with its input pins (an external-inductor buck's inductor, PI_SOURCE_REF); the
    # rest stays on the input part's pads. The user's number (from the parts' data); none
    # entered: all of it on the input part.
    output_part_heat_pct: Dict[str, float] = field(default_factory=dict)
    # Part reference -> the watts it dissipates by itself, the user's number: heat on the pads of
    # that part, added to what is computed (copper, links, regulators, loads with load_heat). Not
    # the heat capacity of a part, which is transient: parts:.
    dissipation_w: Dict[str, float] = field(default_factory=dict)

    def __post_init__(self):
        """Checked whether made by the app or loaded from a file, with the same messages:
        non-finite numbers, ``iterations`` not a whole number ≥ 1, a negative airflow or
        grid, an unknown ``regulator_heat``, an ``output_part_heat_pct`` share outside
        0–100 and a negative ``dissipation_w`` raise :class:`ProjectError`."""
        for k in ("enabled", "load_heat"):
            if not isinstance(getattr(self, k), bool):
                raise ProjectError(f"thermal: {k} must be true or false, not {getattr(self, k)!r}")
        for k in ("ambient_c", "airflow_m_s", "grid_mm", "max_temp_c", "max_rise_c"):
            value = getattr(self, k)
            if value is None and k.startswith("max_"):
                continue
            if isinstance(value, bool):
                raise ProjectError(f"thermal: {k} must be a number, not {value!r}")
            try:
                x = _number(value, f"thermal: {k}")
            except ValueError as e:
                raise ProjectError(str(e)) from None
            if k in ("airflow_m_s", "grid_mm") and x < 0:
                raise ProjectError(f"thermal: {k} cannot be negative (grid_mm 0 = automatic)")
            setattr(self, k, x)
        n = self.iterations
        if isinstance(n, bool) or not isinstance(n, (int, float)) or not float(n).is_integer() or n < 1:
            raise ProjectError(f"thermal: iterations must be a whole number, at least 1, not {n!r}")
        self.iterations = int(n)
        if self.regulator_heat not in REGULATOR_HEAT:
            raise ProjectError(f"thermal: regulator_heat must be one of {', '.join(REGULATOR_HEAT)}, "
                               f"not {self.regulator_heat!r}")
        self.output_part_heat_pct = _heat_shares(self.output_part_heat_pct)
        try:
            self.dissipation_w = _dissipation_in(self.dissipation_w, "thermal: dissipation_w")
        except ValueError as e:
            raise ProjectError(str(e)) from None


def _heat_shares(data: Any) -> Dict[str, float]:
    """``thermal: output_part_heat_pct``, checked: regulator names to a share in %, 0–100."""
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ProjectError("thermal: output_part_heat_pct maps a regulator's name (as in the power "
                           f"tree) to the % of its loss on its output part, e.g. {{U5: 30}}, not {data!r}")
    out: Dict[str, float] = {}
    for name, value in data.items():
        where = f"thermal: output_part_heat_pct {name}"
        if isinstance(value, bool):
            raise ProjectError(f"{where} must be a number, not {value!r}")
        try:
            pct = _number(value, where)
        except ValueError as e:
            raise ProjectError(str(e)) from None
        if not 0 <= pct <= 100:
            raise ProjectError(f"{where} is a share in %, 0 to 100, not {pct:g}")
        out[str(name)] = pct
    return out


def _dissipation_in(value: Any, where: str) -> Dict[str, float]:
    """``dissipation_w`` of the project or of a transient's state, checked: part references to the
    watts each dissipates by itself, 0 or more."""
    return {ref: _si_number(w, f"{where} {ref}", 0.0)
            for ref, w in _transient_names(value, where, "part references to watts, e.g. {U1: 2.0}").items()}


def _thermal_in(data: Any) -> ThermalOptions:
    """The ``thermal:`` block without its ``transient:``: unknown keys raise; the values are
    checked by :class:`ThermalOptions` itself."""
    if data is None:
        return ThermalOptions()
    if not isinstance(data, dict):
        raise ValueError(f"thermal must be a mapping of option names to values, not {data!r}")
    known = {f.name for f in dataclasses.fields(ThermalOptions)}
    unknown = [str(k) for k in data if k not in known and k != "transient"]
    if unknown:
        raise ValueError(f"thermal: unknown option {', '.join(unknown)} (known: "
                         f"{', '.join(sorted(known | {'transient'}))})")
    return ThermalOptions(**{str(k): v for k, v in data.items() if k != "transient"})


def _thermal_out(options: ThermalOptions) -> Dict[str, Any]:
    """The options not at their default, in field order (empty at the defaults)."""
    default = ThermalOptions()
    return {k: v for k, v in vars(options).items() if v != getattr(default, k)}


# ``thermal: transient:`` (0.6.2). In the file the parts' heat capacities are ``parts:`` and the
# limits a block of their own; the other keys are ThermalTransientOptions's.
TRANSIENT_KEYS = ("states", "timelines", "dt_s", "start_c", "save_at_s", "all_layers", "check_until_s",
                  "probes", "parts", "limits")
TRANSIENT_LIMIT_KEYS = ("max_board_c", "max_part_c")
# A part's key in the file -> PartHeatOverride's.
TRANSIENT_PART_KEYS = {"heat_capacity_j_per_k": "j_per_k", "heat_capacity_j_per_mm3_k": "j_mm3_k"}


def _transient_names(value: Any, where: str, what: str) -> Dict[str, Any]:
    """A mapping from names (YAML text) to anything; None is empty."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be a mapping of {what}, not {value!r}")
    out: Dict[str, Any] = {}
    for k, v in value.items():
        name = _si_name(k, where)
        if not name:
            raise ValueError(f"{where}: a name is empty")
        if name in out:
            raise ValueError(f"{where}: {name} is given twice")
        out[name] = v
    return out


def _transient_state_in(value: Any, where: str) -> ThermalState:
    d = _si_block(value, where, ("loads", "dissipation_w"), "state")
    loads = _transient_names(d.get("loads"), f"{where}: loads", "rail nets to their loads")
    out: Dict[str, List[Load]] = {}
    for net, items in loads.items():
        out[net] = []
        for ld in _si_list(items, f"{where}: loads of {net}", "loads ({ref, current, ...}; [] for none)"):
            missing = [k for k in ("ref", "current") if not isinstance(ld, dict) or ld.get(k) is None]
            if missing:
                raise ValueError(f"{where}: each load of {net} needs its part (ref) and its current, as in "
                                 f"the rail's own loads, not {ld!r}")
            out[net].append(_load_in(ld))
    return ThermalState(out, _dissipation_in(d.get("dissipation_w"), f"{where}: dissipation_w"))


def _transient_steps_in(value: Any, where: str) -> List[TimelineStep]:
    out = []
    for step in _si_list(value, where, "[from s, to s, state] steps"):
        if not isinstance(step, (list, tuple)) or len(step) != 3:
            raise ValueError(f"{where}: a step is [from s, to s, state], e.g. [0, 20, boot] (null for no "
                             f"heat), not {step!r}")
        t0, t1 = (_si_number(t, f"{where}: a step's time") for t in step[:2])
        state = None if step[2] is None else _si_name(step[2], f"{where}: state")
        out.append(TimelineStep(t0, t1, state))         # "" is no state: refused below, never no heat
    return out


def _transient_probe_in(value: Any, where: str) -> HeatProbe:
    d = _si_block(value, where, ("name", "x_mm", "y_mm", "layer"), "probe")
    name = _si_name(d.get("name"), f"{where}: name")
    missing = ([] if name else ["name"]) + [k for k in ("x_mm", "y_mm") if d.get(k) is None]
    if missing:
        raise ValueError(f"{where} needs {', '.join(missing)} (mm in KiCad's frame; layer is optional, the "
                         "top copper without it)")
    return HeatProbe(name, _si_number(d["x_mm"], f"{where}: x_mm"), _si_number(d["y_mm"], f"{where}: y_mm"),
                     _si_name(d.get("layer"), f"{where}: layer"))


def _transient_part_in(value: Any, where: str) -> PartHeatOverride:
    d = _si_block(value, where, tuple(TRANSIENT_PART_KEYS), "part")
    given = {TRANSIENT_PART_KEYS[k]: _si_number(v, f"{where}: {k}", 0.0)
             for k, v in d.items() if v is not None}
    if len(given) != 1:
        raise ValueError(f"{where}: give one of {' (the whole part) and '.join(TRANSIENT_PART_KEYS)} (its 3D "
                         "model's box)")
    return PartHeatOverride(**given)


def _thermal_transient_in(thermal: Any) -> Optional[ThermalTransientOptions]:
    """``thermal: transient:``, checked: its keys and values, and each timeline (from 0 s, no gaps
    or overlaps, states that exist). None without one. What needs the board or the rails (the
    KiCad fields' included) is checked when it is solved."""
    where = "thermal: transient"
    data = thermal.get("transient") if isinstance(thermal, dict) else None
    if data is None:
        return None
    d = _si_block(data, where, TRANSIENT_KEYS, "option")
    if d.get("dt_s") is None:
        raise ValueError(f"{where} needs its time step (dt_s, in seconds)")
    states = _transient_names(d.get("states"), f"{where}: states", "state names to {loads: ...}")
    timelines = _transient_names(d.get("timelines"), f"{where}: timelines", "names to lists of steps")
    probes = [_transient_probe_in(p, f"{where}: probe {i}")
              for i, p in enumerate(_si_list(d.get("probes"), f"{where}: probes", "probes"), start=1)]
    repeated = _si_repeats([(p.name, p.name) for p in probes])
    if repeated:
        raise ValueError(f"{where}: two probes are named {', '.join(repeated)}")
    parts = _transient_names(d.get("parts"), f"{where}: parts", "references to a heat capacity")
    limits = _si_block(d.get("limits"), f"{where}: limits", TRANSIENT_LIMIT_KEYS, "limit")
    by_part = _transient_names(limits.get("max_part_c"), f"{where}: limits: max_part_c", "references to °C")

    def number(source: Dict[str, Any], key: str) -> Optional[float]:
        return None if source.get(key) is None else _si_number(source[key], f"{where}: {key}")
    out = ThermalTransientOptions(
        states={n: _transient_state_in(v, f"{where}: state {n}") for n, v in states.items()},
        timelines={n: _transient_steps_in(v, f"{where}: timeline {n}") for n, v in timelines.items()},
        dt_s=_si_number(d["dt_s"], f"{where}: dt_s"),
        save_at_s=(None if d.get("save_at_s") is None else
                   [_si_number(t, f"{where}: save_at_s")
                    for t in _si_list(d["save_at_s"], f"{where}: save_at_s", "instants in seconds")]),
        all_layers=_si_flag(d, "all_layers", where), probes=probes, start_c=number(d, "start_c"),
        part_heat={ref: _transient_part_in(v, f"{where}: part {ref}") for ref, v in parts.items()},
        check_until_s=number(d, "check_until_s"), max_board_c=number(limits, "max_board_c"),
        max_part_c={ref: _si_number(v, f"{where}: limits: max_part_c {ref}") for ref, v in by_part.items()})
    try:
        check_request(out)
    except ValueError as e:
        raise ValueError(f"{where}: {e}") from None
    return out


def _thermal_transient_out(t: ThermalTransientOptions, load_out) -> Dict[str, Any]:
    """The ``transient:`` block, without the keys at their default (``load_out``: a load as the
    rails write it)."""
    def state_out(s: ThermalState) -> Dict[str, Any]:
        loads = {net: [load_out(ld) for ld in lds] for net, lds in s.loads.items()}
        return {**({"loads": loads} if loads else {}),
                **({"dissipation_w": dict(s.dissipation_w)} if s.dissipation_w else {})}
    out: Dict[str, Any] = {
        "states": {n: state_out(s) for n, s in t.states.items()},
        "timelines": {n: [[s.t0_s, s.t1_s, s.state] for s in steps] for n, steps in t.timelines.items()},
        "dt_s": t.dt_s}
    if t.start_c is not None:
        out["start_c"] = t.start_c
    if t.save_at_s is not None:
        out["save_at_s"] = list(t.save_at_s)
    if t.all_layers:
        out["all_layers"] = True
    if t.check_until_s is not None:
        out["check_until_s"] = t.check_until_s
    if t.probes:
        out["probes"] = [{"name": p.name, "x_mm": p.x_mm, "y_mm": p.y_mm,
                          **({"layer": p.layer} if p.layer else {})} for p in t.probes]
    if t.part_heat:
        out["parts"] = {ref: {key: getattr(o, name) for key, name in TRANSIENT_PART_KEYS.items()
                              if getattr(o, name) is not None} for ref, o in t.part_heat.items()}
    limits: Dict[str, Any] = {} if t.max_board_c is None else {"max_board_c": t.max_board_c}
    if t.max_part_c:
        limits["max_part_c"] = dict(t.max_part_c)
    if limits:
        out["limits"] = limits
    return out


@dataclass
class ToleranceOptions:
    """The tolerance stack-up (``tolerance:`` in the project file; Task 11). ``ripple_sum``:
    how several aggressors' ripple at one probe adds, "linear" (the sum of their peaks per
    side: unsynchronised switchers drift through every relative phase, so their peaks line up
    at times) or "rss" (the root sum of squares, KiPI's rule, kipi/tolerance/gather.py:201, for
    such switchers on average). ``bw_limit_20mhz``: judge the ripple through a 20 MHz bandwidth
    limit, as many datasheets measure, instead of the full band (an entered transient has no
    band; KiPI's estimate is shown both ways, never judged). Saved as a block holding only the
    keys not at their default."""
    ripple_sum: str = "linear"
    bw_limit_20mhz: bool = False

    def __post_init__(self):
        if self.ripple_sum not in RIPPLE_SUMS:
            raise ProjectError(f"tolerance: ripple_sum must be one of {', '.join(RIPPLE_SUMS)}, "
                               f"not {self.ripple_sum!r}")
        if not isinstance(self.bw_limit_20mhz, bool):
            raise ProjectError(f"tolerance: bw_limit_20mhz must be true or false, not "
                               f"{self.bw_limit_20mhz!r}")


def _tolerance_in(data: Any) -> ToleranceOptions:
    """The ``tolerance:`` block: unknown keys raise; the values are checked by
    :class:`ToleranceOptions` itself."""
    if data is None:
        return ToleranceOptions()
    if not isinstance(data, dict):
        raise ValueError(f"tolerance must be a mapping of option names to values, not {data!r}")
    known = [f.name for f in dataclasses.fields(ToleranceOptions)]
    unknown = [str(k) for k in data if k not in known]
    if unknown:
        raise ValueError(f"tolerance: unknown option {', '.join(unknown)} (known: {', '.join(known)})")
    return ToleranceOptions(**{str(k): v for k, v in data.items()})


def _tolerance_out(options: ToleranceOptions) -> Dict[str, Any]:
    """The options not at their default (empty at the defaults)."""
    default = ToleranceOptions()
    return {k: v for k, v in vars(options).items() if v != getattr(default, k)}


# ---------------------------------------------------------------------- the power tree's 0 V view

REFERENCE_FORM = ("a reference is {ground_of: REF} (that part's ground pins, e.g. U1) or "
                  "{pads: [REF.PAD, ...]} (e.g. [R12.2, NT1.*]; the pad may be a glob)")


def reference_spec(value: Any, where: str = "tree: reference") -> Optional[Dict[str, Any]]:
    """Where a power tree's voltages are shown from (S2, a display shift only), checked and
    normalised: ``{"ground_of": "U1"}`` or ``{"pads": ["R12.2", "NT1.*"]}``; None for None
    (the solve's own 0 V). Raises ValueError naming ``where``: unknown keys, both or neither
    given, an empty part, a pad that is not REF.PAD (a bare net is refused: its copper is not
    one potential). Whether the part or pads exist is checked against the solved tree
    (:func:`coppernicus.engine.tree.tree_reference`)."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be a mapping, not {value!r}: {REFERENCE_FORM}")
    unknown = [str(k) for k in value if k not in ("ground_of", "pads")]
    if unknown:
        raise ValueError(f"{where}: unknown key {', '.join(unknown)}: {REFERENCE_FORM}")
    given = [k for k in ("ground_of", "pads") if value.get(k) not in (None, "", [])]
    if len(given) != 1:
        raise ValueError(f"{where}: give {'one of ' if given else ''}ground_of or pads"
                         f"{', not both' if given else ''}: {REFERENCE_FORM}")
    if given == ["ground_of"]:
        ref = value["ground_of"]
        if not isinstance(ref, str) or not ref.strip() or "." in ref.strip():
            raise ValueError(f"{where}: ground_of is a part reference (e.g. U1), not {ref!r}; a pad "
                             "is given as pads: [REF.PAD]")
        return {"ground_of": ref.strip()}
    pads = value["pads"]
    pads = [pads] if isinstance(pads, str) else pads
    if not isinstance(pads, list):
        raise ValueError(f"{where}: pads is a list of REF.PAD entries (e.g. [R12.2, NT1.*]), not {pads!r}")
    out = []
    for e in pads:
        head, dot, pad = str(e).strip().partition(".")
        if not (head and dot and pad):
            raise ValueError(f"{where}: pads entry {e!r} is not REF.PAD (e.g. R12.2, or NT1.* for every "
                             "pad of NT1): a net is not one potential, its copper has many voltages; "
                             "give a pad on it, or ground_of: a part")
        out.append(f"{head}.{pad}")
    return {"pads": list(dict.fromkeys(out))}


def reference_from_text(text: str) -> Dict[str, Any]:
    """``--reference`` as a :func:`reference_spec`: a part reference ("U1": its ground pins),
    or pads as REF.PAD separated by commas ("R12.2,NT1.*"); "ground_of=U1" and
    "pads=R12.2,NT1.*" are accepted too. Raises ValueError saying the form."""
    text = str(text or "").strip()
    key, eq, rest = text.partition("=")
    if eq and key.strip() in ("ground_of", "pads"):
        key, text = key.strip(), rest.strip()
    else:
        key = "pads" if "." in text or "," in text else "ground_of"
    if not text:
        raise ValueError("--reference needs a part (U1: its ground pins) or pads (R12.2,NT1.*)")
    value = [p.strip() for p in text.split(",") if p.strip()] if key == "pads" else text
    return reference_spec({key: value}, "--reference")


def _tree_in(data: Any) -> Optional[Dict[str, Any]]:
    """The ``tree:`` block (the power tree's options): ``reference`` only, so far; unknown
    keys raise."""
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError(f"tree must be a mapping (tree: {{reference: ...}}), not {data!r}")
    unknown = [str(k) for k in data if k != "reference"]
    if unknown:
        raise ValueError(f"tree: unknown option {', '.join(unknown)} (known: reference)")
    return reference_spec(data.get("reference"))


# The owner's bound: a thicker value is surely µm or oz written as mm.
MAX_COPPER_MM = 1.0


def check_copper_thickness(values) -> Dict[str, float]:
    """``{layer name: thickness in mm}``, checked: each a finite number, > 0 and at most
    ``MAX_COPPER_MM``. Raises :class:`ProjectError` saying the unit."""
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise ProjectError("copper_thickness_mm must map copper layer names to mm, "
                           f"e.g. {{B.Cu: 0.07}}, not {values!r}")
    out = {}
    for layer, mm in values.items():
        x = None if isinstance(mm, bool) else _float_or_none(mm)
        if x is None or not math.isfinite(x) or x <= 0 or x > MAX_COPPER_MM:
            raise ProjectError(f"copper_thickness_mm[{layer}] = {mm!r}: give the thickness in mm, "
                               f"> 0 and at most {MAX_COPPER_MM:g} mm (1 oz copper is 0.035, not 35)")
        out[str(layer)] = x
    return out


# The range of KiPI's own "Via grading" field (kipi/dc/gui/pi_panel.py, kipi/ac/gui/panel.py):
# 0 (off) to 2 mm of edge per mm of distance.
GRADING_RANGE = (0.0, 2.0)


def check_mesher(name) -> Optional[str]:
    """``settings.mesher``: None, or a mesher's name (lower-cased). Whether it can run here is
    checked when solving, so a project naming a mesher this machine lacks still loads."""
    if name is None:
        return None
    if not isinstance(name, str) or not name.strip() or not name.strip().replace("_", "").isalnum():
        raise ProjectError(f"settings mesher = {name!r}: give a mesher's name (rust, the default; "
                           "triangle, KiPI's own), or leave it out")
    return name.strip().lower()


def check_mesh_near_holes(min_edge_mm, grading) -> Tuple[Optional[float], Optional[float]]:
    """``min_edge_mm`` and ``grading`` checked, each None (KiPI's default) or a finite number:
    ``min_edge_mm`` > 0, ``grading`` within :data:`GRADING_RANGE`. Raises
    :class:`ProjectError` naming the key."""
    out = []
    for key, value, ok, rule in (
            ("min_edge_mm", min_edge_mm, lambda x: x > 0, "a size in mm, > 0 (KiPI's default 0.02)"),
            ("grading", grading, lambda x: GRADING_RANGE[0] <= x <= GRADING_RANGE[1],
             f"from {GRADING_RANGE[0]:g} (off) to {GRADING_RANGE[1]:g} mm of edge per mm of "
             "distance (KiPI's default 0.2)")):
        if value is None:
            out.append(None)
            continue
        x = None if isinstance(value, bool) else _float_or_none(value)
        if x is None or not math.isfinite(x) or not ok(x):
            raise ProjectError(f"settings {key} = {value!r}: give {rule}, or leave it out")
        out.append(x)
    return out[0], out[1]


def _float_or_none(value) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------- AC (Task 9)

@dataclass
class Probe:
    """Where the PDN impedance |Z|(f) is looked into (AC solve): the supply pins ``pins`` of
    part ``ref`` on ``net``, against its ground pins (``ground_*``; an empty ``ground_ref``
    is ``ref``). A target is optional: ``target_ohm`` flat up to ``target_hz`` (the whole
    sweep if unset), or a mask ``target_points`` (``(Hz, Ω)`` corners joined on the log-log
    plot, applying only between its first and last points: nothing is judged outside them),
    or, with ``target_ohm`` empty, one computed from ``ac_tolerance_v``, ``step_a`` and
    ``slew_a_per_us`` (KiPI: Z = V_ac/I_step up to 1/(π·t_rise), t_rise = I_step/slew).
    Without a target the probe is ranked, never judged."""
    name: str
    ref: str
    net: str
    pins: PinSpec = None
    ground_ref: str = ""
    ground_pins: PinSpec = None
    ground_net: str = ""
    target_ohm: Optional[float] = None
    target_hz: Optional[float] = None
    target_points: List[Tuple[float, float]] = field(default_factory=list)
    ac_tolerance_v: Optional[float] = None
    step_a: Optional[float] = None
    slew_a_per_us: Optional[float] = None


@dataclass
class CapModel:
    """A capacitor model (ESR + jω·ESL + 1/(jω·C)) shared by the parts ``refs``. All three
    values are needed (> 0) before an AC solve uses it; 0 = not entered, there is no default.
    With ``rated_v`` the capacitance is derated for DC bias (``kept_at_rated_pct`` kept at
    the rated voltage; empty: KiPI's typical class II value)."""
    name: str
    capacitance_f: float = 0.0
    esl_h: float = 0.0
    esr_ohm: float = 0.0
    refs: List[str] = field(default_factory=list)
    rated_v: Optional[float] = None
    kept_at_rated_pct: Optional[float] = None
    dielectric: str = ""
    # Keep this model for its refs even where their KiCad library fields (PI_ESR, PI_ESL, ...)
    # give a complete model, which otherwise wins (coppernicus.board_fields). Saved only when on.
    override_board_fields: bool = False


@dataclass
class AcOptions:
    """The AC sweep (``ac:`` in the project file). Defaults are KiPI's ``ACSettings``
    (kipi/ac/model.py:237-257), except ``max_edge_mm``: not set by default, the solve's mesher
    gives it. ``bandwidth_hz`` maps a source (its name, or its ref) to its
    control loop bandwidth; ``link_esl_h`` maps a link (its ref, or its name) to its series
    inductance, without which a link is a plain resistance in AC."""
    f_start_hz: float = 1e3
    f_stop_hz: float = 300e6
    points_per_decade: int = 250
    field_points_per_decade: int = 20     # copper solves per decade; 0 = every sweep point
    # The AC mesh's own largest edge (settings.max_edge_mm is DC's); None: not set, the default
    # of the solve's mesher (coppernicus.engine.ac.AC_MAX_EDGE_MM). Set, it wins for any mesher,
    # and is saved even when it equals a mesher's default.
    max_edge_mm: Optional[float] = None
    loss_tangent: float = 0.02
    default_er: float = 4.3               # where the stackup gives no εr
    bandwidth_hz: Dict[str, float] = field(default_factory=dict)
    link_esl_h: Dict[str, float] = field(default_factory=dict)
    # A memory cap, in GB (1e9 bytes), on the frequencies KiPI solves side by side after the
    # first (each with its own factorization). None: KiPI's own rule (half the memory it counts
    # as free), not saved; 0: one frequency at a time. Never changes a number, only memory/time.
    max_side_by_side_gb: Optional[float] = None


_AC_INTS = ("points_per_decade", "field_points_per_decade")
PROBE_KEYS = ("name", "ref", "net", "pins", "ground", "target_ohm", "target_hz", "target_points",
              "ac_tolerance_v", "step_a", "slew_a_per_us")
CAP_KEYS = ("name", "capacitance_f", "esl_h", "esr_ohm", "refs", "rated_v", "kept_at_rated_pct",
            "dielectric", "override_board_fields")


def _known_keys(d: Dict[str, Any], keys: Sequence[str], what: str, name: str) -> None:
    unknown = [str(k) for k in d if k not in keys]
    if unknown:
        raise ValueError(f"unknown {what} key {', '.join(unknown)} in {what} {name} (the keys: "
                         f"{', '.join(keys)})")


def _probe_out(p: Probe) -> Dict[str, Any]:
    d: Dict[str, Any] = {"name": p.name, "ref": p.ref, "net": p.net, "pins": _pins_out(p.pins)}
    if p.ground_net:
        d["ground"] = _pin_ref_out(p.ground_ref, p.ground_pins, p.ground_net)
    for key in ("target_ohm", "target_hz"):
        if getattr(p, key) is not None:
            d[key] = getattr(p, key)
    if p.target_points:
        d["target_points"] = [[f, z] for f, z in p.target_points]
    for key in ("ac_tolerance_v", "step_a", "slew_a_per_us"):
        if getattr(p, key) is not None:
            d[key] = getattr(p, key)
    return d


def _cap_out(m: CapModel) -> Dict[str, Any]:
    d: Dict[str, Any] = {"name": m.name}
    for key in ("capacitance_f", "esl_h", "esr_ohm"):
        if getattr(m, key):
            d[key] = getattr(m, key)
    if m.refs:
        d["refs"] = list(m.refs)
    for key in ("rated_v", "kept_at_rated_pct"):
        if getattr(m, key) is not None:
            d[key] = getattr(m, key)
    if m.dielectric:
        d["dielectric"] = m.dielectric
    if m.override_board_fields:
        d["override_board_fields"] = True
    return d


def _ac_out(a: AcOptions) -> Dict[str, Any]:
    """The ``ac:`` block: only the keys away from their default (empty when all are)."""
    default = AcOptions()
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in vars(a).items()
           if v != getattr(default, k)}
    return out


def _positive(value: Any, what: str, allow_none: bool = True) -> Optional[float]:
    """A finite number above zero (None when empty and allowed)."""
    if value is None and allow_none:
        return None
    x = _number(value, what) if not isinstance(value, bool) else math.nan
    if not x > 0:
        raise ValueError(f"{what} must be a number above zero, not {value!r}")
    return x


def _probe_in(d: Any) -> Probe:
    if not isinstance(d, dict):
        raise ValueError(f"each probe must be a mapping, not {d!r}")
    name = str(d.get("name") or "").strip()
    if not name:
        raise ValueError("each probe needs a name")
    owner = f"probe {name}"
    _known_keys(d, PROBE_KEYS, "probe", name)
    ref, net = str(d.get("ref") or "").strip(), str(d.get("net") or "").strip()
    if not ref or not net:
        raise ValueError(f"{owner} needs its part (ref) and the net of its supply pins (net)")
    values = {k: _positive(d.get(k), f"{owner}: {k}")
              for k in ("target_ohm", "target_hz", "ac_tolerance_v", "step_a", "slew_a_per_us")}
    raw = d.get("target_points") or []
    if not isinstance(raw, list):
        raise ValueError(f"{owner}: target_points must be a list of [Hz, ohm] pairs")
    points = []
    for pt in raw:
        if not (isinstance(pt, (list, tuple)) and len(pt) == 2):
            raise ValueError(f"{owner}: target_points must be [Hz, ohm] pairs, not {pt!r}")
        points.append((_positive(pt[0], f"{owner}: target_points frequency", False),
                       _positive(pt[1], f"{owner}: target_points impedance", False)))
    if points and values["target_ohm"] is not None:
        raise ValueError(f"{owner}: give target_ohm or target_points (a mask), not both")
    if points and values["target_hz"] is not None:
        raise ValueError(f"{owner}: target_points (a mask) takes no target_hz: the mask ends at "
                         "its last point")
    if values["target_hz"] is not None and values["target_ohm"] is None:
        raise ValueError(f"{owner}: target_hz without target_ohm: give the target impedance it "
                         "applies up to")
    freqs = [f for f, _ in points]
    if len(set(freqs)) != len(freqs):
        raise ValueError(f"{owner}: two target_points are at the same frequency")
    return Probe(name=name, ref=ref, net=net, pins=parse_pins(d.get("pins")),
                 target_points=points, **_pin_ref_in(d, "ground", owner), **values)


def _cap_in(d: Any) -> CapModel:
    if not isinstance(d, dict):
        raise ValueError(f"each capacitor model must be a mapping, not {d!r}")
    name = str(d.get("name") or "").strip()
    if not name:
        raise ValueError("each capacitor model needs a name")
    owner = f"capacitor model {name}"
    _known_keys(d, CAP_KEYS, "capacitor model", name)
    values = {}
    for key in ("capacitance_f", "esl_h", "esr_ohm"):
        x = _number(d.get(key, 0.0), f"{owner}: {key}")
        if x < 0:
            raise ValueError(f"{owner}: {key} cannot be negative")
        values[key] = x
    refs = d.get("refs") or []
    if not isinstance(refs, list):
        raise ValueError(f"{owner}: refs must be a list of part references")
    kept = d.get("kept_at_rated_pct")
    if kept is not None:
        kept = _number(kept, f"{owner}: kept_at_rated_pct")
        if not 0 < kept <= 100:
            raise ValueError(f"{owner}: kept_at_rated_pct is the % of the capacitance kept at "
                             f"the rated voltage, above 0 and at most 100, not {kept:g}")
    return CapModel(name=name, refs=[str(r).strip() for r in refs if str(r).strip()],
                    rated_v=_positive(d.get("rated_v"), f"{owner}: rated_v"),
                    kept_at_rated_pct=kept, dielectric=str(d.get("dielectric") or ""),
                    override_board_fields=_flag(d, "override_board_fields", False), **values)


def _ac_options_in(d: Any) -> AcOptions:
    if not isinstance(d, dict):
        raise ValueError("ac must be a mapping of AC options")
    default = AcOptions()
    unknown = sorted(set(d) - set(vars(default)))
    if unknown:
        raise ValueError(f"unknown ac option {', '.join(map(str, unknown))} (the options: "
                         f"{', '.join(vars(default))})")
    out: Dict[str, Any] = {}
    for key in ("f_start_hz", "f_stop_hz", "max_edge_mm"):
        if key in d:              # max_edge_mm: null (or empty) is not set, as when it is left out
            out[key] = _positive(d[key], f"ac {key}", key == "max_edge_mm")
    for key in _AC_INTS:
        if key in d:
            v = d[key]
            if (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                    or v != int(v)):
                raise ValueError(f"ac {key} must be a whole number, not {v!r}")
            if v < (1 if key == "points_per_decade" else 0):
                raise ValueError(f"ac {key} must be at least "
                                 f"{1 if key == 'points_per_decade' else 0}, not {v!r}")
            out[key] = int(v)
    if d.get("max_side_by_side_gb") is not None:     # null (or empty) is not set, as when left out
        v = d["max_side_by_side_gb"]
        x = _number(v, "ac max_side_by_side_gb") if not isinstance(v, bool) else math.nan
        if not (math.isfinite(x) and x >= 0):
            raise ValueError(f"ac max_side_by_side_gb must be a number, 0 or above (GB), not {v!r}")
        out["max_side_by_side_gb"] = x
    if "loss_tangent" in d:
        out["loss_tangent"] = _number(d["loss_tangent"], "ac loss_tangent")
        if out["loss_tangent"] < 0:
            raise ValueError("ac loss_tangent cannot be negative")
    if "default_er" in d:
        out["default_er"] = _number(d["default_er"], "ac default_er")
        if out["default_er"] < 1:
            raise ValueError("ac default_er is a relative permittivity: at least 1")
    a = AcOptions(**out)
    if not a.f_stop_hz > a.f_start_hz:
        raise ValueError(f"ac f_stop_hz ({a.f_stop_hz:g}) must be above f_start_hz ({a.f_start_hz:g})")
    for key, check in (("bandwidth_hz", "above zero"), ("link_esl_h", "not negative")):
        values = d.get(key) or {}
        if not isinstance(values, dict):
            raise ValueError(f"ac {key} must map names to numbers, e.g. {{U1: 1.0e+5}}")
        parsed = {}
        for name, v in values.items():
            x = _number(v, f"ac {key}[{name}]") if not isinstance(v, bool) else math.nan
            if not (x > 0 if check == "above zero" else x >= 0):
                raise ValueError(f"ac {key}[{name}] must be a number {check}, not {v!r}")
            parsed[str(name)] = x
        setattr(a, key, parsed)
    return a


def _ac_in(data: Dict[str, Any]) -> Dict[str, Any]:
    """``probes``, ``capacitors`` and ``ac`` of a project file, checked."""
    probes = data.get("probes") or []
    caps = data.get("capacitors") or []
    if not isinstance(probes, list) or not isinstance(caps, list):
        raise ValueError("probes and capacitors must be lists")
    probes = [_probe_in(p) for p in probes]
    caps = [_cap_in(c) for c in caps]
    for what, names in (("probe", [p.name for p in probes]), ("capacitor model", [c.name for c in caps])):
        twice = sorted({n for n in names if names.count(n) > 1})
        if twice:
            raise ValueError(f"{what} names must be unique: {', '.join(twice)}")
    seen: Dict[str, str] = {}
    for c in caps:
        for ref in c.refs:
            if ref in seen:
                raise ValueError(f"{ref} is in two capacitor models ({seen[ref]}, {c.name})")
            seen[ref] = c.name
    return {"probes": probes, "capacitors": caps, "ac": _ac_options_in(data.get("ac") or {})}


def check_ac(probes: Sequence[Probe], capacitors: Sequence[CapModel],
             ac: Optional[AcOptions] = None) -> None:
    """Raise :class:`ProjectError` when these probes, capacitor models and ``ac`` options
    would not load back from a project file: the checks :meth:`Project.from_dict` makes,
    for an editor that must never write a file the loader refuses."""
    try:
        _ac_in({"probes": [_probe_out(p) for p in probes],
                "capacitors": [_cap_out(c) for c in capacitors],
                "ac": _ac_out(ac) if ac is not None else {}})
    except (KeyError, TypeError, ValueError) as e:
        raise ProjectError(str(e)) from e
    for p in probes:
        if p.ground_net and p.ground_net == p.net:
            raise ProjectError(f"probe {p.name}: its ground net is its supply net {p.net}: its ground "
                               "pins go on the ground")


# ---------------------------------------------------------------------- noise (Task 10)

# KiPI's choices (kipi/noise/model.py:22-26, :171-193); a test checks they match.
NOISE_TOPOLOGIES = ("auto", "buck", "boost")
INDUCTOR_AXES = ("vertical", "along", "across")
VICTIM_PRESETS = ("cmos", "open_drain", "series", "parallel", "lvds", "analog", "hiz")
CUSTOM_PRESET = "custom"
# A victim's terminations: written only for a "custom" victim (a named preset has its own).
TERMINATION_KEYS = ("driver_ohm", "receiver_ohm", "receiver_pf", "termination_ohm", "driver_low_ohm")
CUSTOM_REQUIRED = ("driver_ohm", "receiver_ohm", "receiver_pf")


@dataclass
class Phase:
    """One phase of a switching regulator (an aggressor): its power inductor, the switch
    node, the switching device's pins on the rail its hot loop is fed from (``high_side``:
    VIN for a buck, the output for a boost) and on its power ground (``low_side``), and the
    hot-loop capacitors. The device data are optional: empty, KiPI's stand-ins are used and
    the victims are not judged (Coss, Qrr; ``qrr_nc`` 0 is entered: a Schottky or GaN low
    side). Filled from the board only by an explicit action, never at solve."""
    inductor: str = ""
    inductance_h: float = 0.0                 # > 0 to solve; 0 = not entered
    dcr_ohm: float = 0.0
    switch_net: str = ""
    high_side_ref: str = ""
    high_side_pins: PinSpec = None
    high_side_net: str = ""
    low_side_ref: str = ""
    low_side_pins: PinSpec = None
    low_side_net: str = ""
    input_caps: List[str] = field(default_factory=list)
    output_caps: List[str] = field(default_factory=list)
    coss_f: Optional[float] = None
    qrr_nc: Optional[float] = None            # nC (``_c`` is °C in this file)
    rds_on_hs_ohm: Optional[float] = None
    rds_on_ls_ohm: Optional[float] = None
    package_l_h: float = 0.0
    inductor_axis: str = "vertical"
    inductor_shielded: bool = True


@dataclass
class Aggressor:
    """A switching regulator as a noise source: the switcher source ``vrm`` (its engine
    name, as the source combo lists them), its switching frequency and edges (required to
    solve: the spectrum hangs on them), its phases, and the probes to show its ripple at.
    ``vin_v``, ``duty`` and ``load_a`` empty: from the source feeding its input, the
    voltages and losses, and the loads on its output."""
    name: str
    vrm: str = ""
    topology: str = "auto"
    fsw_hz: Optional[float] = None
    rise_s: Optional[float] = None
    fall_s: Optional[float] = None
    vin_v: Optional[float] = None
    duty: Optional[float] = None
    load_a: Optional[float] = None
    ripple_probes: List[str] = field(default_factory=list)
    phases: List[Phase] = field(default_factory=list)
    min_ring_zeta: float = 0.05               # KiPI's floors (kipi/noise/model.py:87, :91)
    soft_edge_zeta: float = 0.5


@dataclass
class Victim:
    """A signal net the aggressors' noise couples onto, between its driver and receiver
    (pins of a part on ``net``; empty: KiPI guesses them, and it is not judged). ``preset``
    is one of VICTIM_PRESETS or "custom", whose terminations are then given here. Its noise
    margin is ``noise_margin_v``, else the preset's own (lvds, analog), else the logic levels
    of ``logic_v``; with none of them it is ranked, never judged."""
    net: str
    name: str = ""                            # "" = the net's name
    preset: str = ""
    driver_ref: str = ""
    driver_pins: PinSpec = None
    receiver_ref: str = ""
    receiver_pins: PinSpec = None
    driver_ohm: Optional[float] = None
    receiver_ohm: Optional[float] = None
    receiver_pf: Optional[float] = None
    termination_ohm: Optional[float] = None
    driver_low_ohm: Optional[float] = None
    logic_v: Optional[float] = None
    noise_margin_v: Optional[float] = None

    @property
    def label(self) -> str:
        return self.name or self.net


@dataclass
class NoiseOptions:
    """The noise solve (``noise:`` in the project file). Defaults are KiPI's
    ``NoiseSettings`` (kipi/noise/model.py:271-291); keys at their default are omitted."""
    f_max_hz: Optional[float] = None          # None: from the edges and the ringing, ≤ 3 GHz
    max_harmonics: int = 4000
    dead_time_ns: float = 20.0
    segment_mm: float = 0.5
    window_mm: float = 3.0
    board_model: bool = True
    field_per_decade: int = 10


AGGRESSOR_KEYS = ("name", "vrm", "topology", "fsw_hz", "rise_s", "fall_s", "vin_v", "duty", "load_a",
                  "ripple_probes", "phases", "min_ring_zeta", "soft_edge_zeta")
PHASE_KEYS = ("inductor", "inductance_h", "dcr_ohm", "switch_net", "high_side", "low_side",
              "input_caps", "output_caps", "coss_f", "qrr_nc", "rds_on_hs_ohm", "rds_on_ls_ohm",
              "package_l_h", "inductor_axis", "inductor_shielded")
VICTIM_KEYS = ("net", "name", "preset", "driver", "receiver", *TERMINATION_KEYS, "logic_v",
               "noise_margin_v")


def _nested_keys(d: Dict[str, Any], keys: Sequence[str], what: str, owner: str) -> None:
    unknown = [str(k) for k in d if k not in keys]
    if unknown:
        raise ValueError(f"{owner}: unknown {what} key {', '.join(unknown)} (the keys: "
                         f"{', '.join(keys)})")


def _at_least(value: Any, what: str, low: float = 0.0) -> float:
    """A finite number, at least ``low``."""
    x = _number(value, what) if not isinstance(value, bool) else math.nan
    if not x >= low:
        raise ValueError(f"{what} must be a number of at least {low:g}, not {value!r}")
    return x


def _names(value: Any, what: str) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{what} must be a list of names, not {value!r}")
    return [str(x).strip() for x in value if str(x).strip()]


def _part_pins(d: Dict[str, Any], what: str, owner: str, with_net: bool) -> Dict[str, Any]:
    """``{ref, pins}`` (and ``net`` with ``with_net``) of a phase's or victim's pin
    reference, as ``{what}_ref``/``_pins``/``_net`` fields; the part is required."""
    value = d.get(what)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{owner}: {what} must be a mapping {{ref, pins}}, not {value!r}")
    keys = ("ref", "net", "pins") if with_net else ("ref", "pins")
    _nested_keys(value, keys, what, owner)
    ref = str(value.get("ref") or "").strip()
    if not ref:
        raise ValueError(f"{owner}: {what} needs its part (ref)")
    out = {f"{what}_ref": ref, f"{what}_pins": parse_pins(value.get("pins"))}
    if with_net:
        net = str(value.get("net") or "").strip()
        if not net:
            raise ValueError(f"{owner}: {what} needs its net")
        out[f"{what}_net"] = net
    return out


def _phase_in(d: Any, owner: str) -> Phase:
    if not isinstance(d, dict):
        raise ValueError(f"{owner}: each phase must be a mapping, not {d!r}")
    _nested_keys(d, PHASE_KEYS, "phase", owner)
    out: Dict[str, Any] = {}
    for key in ("inductor", "switch_net"):
        out[key] = str(d.get(key) or "").strip()
    for key in ("inductance_h", "dcr_ohm", "package_l_h"):
        if d.get(key) is not None:
            out[key] = _at_least(d[key], f"{owner}: {key}")
    for key in ("coss_f",):
        out[key] = _positive(d.get(key), f"{owner}: {key}")
    for key in ("qrr_nc", "rds_on_hs_ohm", "rds_on_ls_ohm"):
        out[key] = None if d.get(key) is None else _at_least(d[key], f"{owner}: {key}")
    axis = d.get("inductor_axis", "vertical")
    if axis not in INDUCTOR_AXES:
        raise ValueError(f"{owner}: inductor_axis must be one of {', '.join(INDUCTOR_AXES)}, "
                         f"not {axis!r}")
    shielded = d.get("inductor_shielded", True)
    if not isinstance(shielded, bool):
        raise ValueError(f"{owner}: inductor_shielded must be true or false, not {shielded!r}")
    return Phase(**out, input_caps=_names(d.get("input_caps"), f"{owner}: input_caps"),
                 output_caps=_names(d.get("output_caps"), f"{owner}: output_caps"),
                 inductor_axis=axis, inductor_shielded=shielded,
                 **_part_pins(d, "high_side", owner, True), **_part_pins(d, "low_side", owner, True))


def _aggressor_in(d: Any) -> Aggressor:
    if not isinstance(d, dict):
        raise ValueError(f"each aggressor must be a mapping, not {d!r}")
    name = str(d.get("name") or "").strip()
    if not name:
        raise ValueError("each aggressor needs a name")
    owner = f"aggressor {name}"
    _known_keys(d, AGGRESSOR_KEYS, "aggressor", name)
    topology = d.get("topology", "auto")
    if topology not in NOISE_TOPOLOGIES:
        raise ValueError(f"{owner}: topology must be one of {', '.join(NOISE_TOPOLOGIES)}, "
                         f"not {topology!r}")
    values: Dict[str, Any] = {k: _positive(d.get(k), f"{owner}: {k}")
                              for k in ("fsw_hz", "rise_s", "fall_s", "vin_v")}
    duty = d.get("duty")
    if duty is not None:
        duty = _number(duty, f"{owner}: duty") if not isinstance(duty, bool) else math.nan
        if not 0 < duty < 1:
            raise ValueError(f"{owner}: duty is a fraction between 0 and 1 (both excluded), "
                             f"not {d.get('duty')!r}")
    load = None if d.get("load_a") is None else _at_least(d["load_a"], f"{owner}: load_a")
    for key in ("min_ring_zeta", "soft_edge_zeta"):
        if key in d:
            values[key] = _positive(d[key], f"{owner}: {key}", False)
    phases = d.get("phases") or []
    if not isinstance(phases, list):
        raise ValueError(f"{owner}: phases must be a list")
    return Aggressor(name=name, vrm=str(d.get("vrm") or "").strip(), topology=topology,
                     duty=duty, load_a=load,
                     ripple_probes=_names(d.get("ripple_probes"), f"{owner}: ripple_probes"),
                     phases=[_phase_in(ph, f"{owner}, phase {i}") for i, ph in enumerate(phases, 1)],
                     **values)


def _victim_in(d: Any) -> Victim:
    if not isinstance(d, dict):
        raise ValueError(f"each victim must be a mapping, not {d!r}")
    net = str(d.get("net") or "").strip()
    if not net:
        raise ValueError("each victim needs its net")
    name = str(d.get("name") or "").strip()
    owner = f"victim {name or net}"
    _known_keys(d, VICTIM_KEYS, "victim", name or net)
    preset = str(d.get("preset") or "").strip()
    if preset not in (*VICTIM_PRESETS, CUSTOM_PRESET):
        raise ValueError(f"{owner}: preset (the line's type) must be one of "
                         f"{', '.join(VICTIM_PRESETS)} or {CUSTOM_PRESET}, not {preset or 'missing'}")
    given = [k for k in TERMINATION_KEYS if d.get(k) is not None]
    if given and preset != CUSTOM_PRESET:
        raise ValueError(f"{owner}: {', '.join(given)} given with preset {preset}, which has its "
                         f"own terminations: set preset {CUSTOM_PRESET} to enter them")
    missing = [k for k in CUSTOM_REQUIRED if d.get(k) is None]
    if preset == CUSTOM_PRESET and missing:
        raise ValueError(f"{owner}: a {CUSTOM_PRESET} victim needs {', '.join(missing)}")
    values: Dict[str, Any] = {}
    for key in ("driver_ohm", "receiver_ohm", "termination_ohm", "driver_low_ohm", "logic_v",
                "noise_margin_v"):
        values[key] = _positive(d.get(key), f"{owner}: {key}")
    if d.get("receiver_pf") is not None:
        values["receiver_pf"] = _at_least(d["receiver_pf"], f"{owner}: receiver_pf")
    return Victim(net=net, name="" if name == net else name, preset=preset, **values,
                  **_part_pins(d, "driver", owner, False), **_part_pins(d, "receiver", owner, False))


def _noise_options_in(d: Any) -> NoiseOptions:
    if not isinstance(d, dict):
        raise ValueError("noise must be a mapping of noise options")
    default = NoiseOptions()
    unknown = sorted(str(k) for k in set(d) - set(vars(default)))
    if unknown:
        raise ValueError(f"unknown noise option {', '.join(unknown)} (the options: "
                         f"{', '.join(vars(default))})")
    out: Dict[str, Any] = {}
    if "f_max_hz" in d:
        out["f_max_hz"] = _positive(d["f_max_hz"], "noise f_max_hz")
    for key in ("segment_mm", "window_mm"):
        if key in d:
            out[key] = _positive(d[key], f"noise {key}", False)
    if "dead_time_ns" in d:
        out["dead_time_ns"] = _at_least(d["dead_time_ns"], "noise dead_time_ns")
    for key in ("max_harmonics", "field_per_decade"):
        if key in d:
            v = d[key]
            if (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                    or v != int(v) or v < 1):
                raise ValueError(f"noise {key} must be a whole number, at least 1, not {v!r}")
            out[key] = int(v)
    if "board_model" in d:
        out["board_model"] = _flag(d, "board_model", True)
    return NoiseOptions(**out)


def _noise_in(data: Dict[str, Any]) -> Dict[str, Any]:
    """``aggressors``, ``victims`` and ``noise`` of a project file, checked."""
    aggressors = data.get("aggressors") or []
    victims = data.get("victims") or []
    if not isinstance(aggressors, list) or not isinstance(victims, list):
        raise ValueError("aggressors and victims must be lists")
    aggressors = [_aggressor_in(a) for a in aggressors]
    victims = [_victim_in(v) for v in victims]
    for what, names in (("aggressor", [a.name for a in aggressors]),
                        ("victim", [v.label for v in victims])):
        twice = sorted({n for n in names if names.count(n) > 1})
        if twice:
            raise ValueError(f"{what} names must be unique: {', '.join(twice)} (a victim's name "
                             "is its net unless one is given)" if what == "victim" else
                             f"{what} names must be unique: {', '.join(twice)}")
    return {"aggressors": aggressors, "victims": victims,
            "noise": _noise_options_in(data.get("noise") or {})}


def _phase_out(ph: Phase) -> Dict[str, Any]:
    d: Dict[str, Any] = {}
    for key in ("inductor", "inductance_h", "dcr_ohm", "switch_net"):
        if getattr(ph, key):
            d[key] = getattr(ph, key)
    for what in ("high_side", "low_side"):
        if getattr(ph, f"{what}_net"):
            d[what] = _pin_ref_out(getattr(ph, f"{what}_ref"), getattr(ph, f"{what}_pins"),
                                   getattr(ph, f"{what}_net"))
    for key in ("input_caps", "output_caps"):
        if getattr(ph, key):
            d[key] = list(getattr(ph, key))
    for key in ("coss_f", "qrr_nc", "rds_on_hs_ohm", "rds_on_ls_ohm"):   # 0 is entered
        if getattr(ph, key) is not None:
            d[key] = getattr(ph, key)
    if ph.package_l_h:
        d["package_l_h"] = ph.package_l_h
    if ph.inductor_axis != "vertical":
        d["inductor_axis"] = ph.inductor_axis
    if not ph.inductor_shielded:
        d["inductor_shielded"] = False
    return d


def _aggressor_out(a: Aggressor) -> Dict[str, Any]:
    d: Dict[str, Any] = {"name": a.name}
    if a.vrm:
        d["vrm"] = a.vrm
    if a.topology != "auto":
        d["topology"] = a.topology
    for key in ("fsw_hz", "rise_s", "fall_s", "vin_v", "duty", "load_a"):
        if getattr(a, key) is not None:
            d[key] = getattr(a, key)
    if a.ripple_probes:
        d["ripple_probes"] = list(a.ripple_probes)
    if a.phases:
        d["phases"] = [_phase_out(ph) for ph in a.phases]
    default = Aggressor("")
    for key in ("min_ring_zeta", "soft_edge_zeta"):
        if getattr(a, key) != getattr(default, key):
            d[key] = getattr(a, key)
    return d


def _victim_out(v: Victim) -> Dict[str, Any]:
    d: Dict[str, Any] = {"net": v.net}
    if v.name and v.name != v.net:
        d["name"] = v.name
    d["preset"] = v.preset
    for what in ("driver", "receiver"):
        if getattr(v, f"{what}_ref"):
            d[what] = {"ref": getattr(v, f"{what}_ref"), "pins": _pins_out(getattr(v, f"{what}_pins"))}
    for key in (*TERMINATION_KEYS, "logic_v", "noise_margin_v"):
        if getattr(v, key) is not None:
            d[key] = getattr(v, key)
    return d


def _noise_out(project: "Project") -> Dict[str, Any]:
    """The ``aggressors``, ``victims`` and ``noise`` blocks, each omitted while empty (noise
    keys at their default are omitted)."""
    out: Dict[str, Any] = {}
    if project.aggressors:
        out["aggressors"] = [_aggressor_out(a) for a in project.aggressors]
    if project.victims:
        out["victims"] = [_victim_out(v) for v in project.victims]
    default = NoiseOptions()
    options = {k: v for k, v in vars(project.noise).items() if v != getattr(default, k)}
    if options:
        out["noise"] = options
    return out


# ---------------------------------------------------------------------- signal integrity (Task 1.7)

# IBIS corners (IBIS 8.0 section 9: min = slow/weak, max = fast/strong); D9: every IBIS
# simulation runs all three unless the user picks fewer.
SI_CORNERS = ("typ", "min", "max")
SI_KEYS = ("materials", "models", "channels", "pairs", "crosstalk", "stackup_variants", "options")
SI_MATERIAL_KEYS = ("dielectrics", "solder_mask", "copper")
SI_DIELECTRIC_KEYS = ("between", "epsilon_r", "loss_tangent", "source")
SI_MASK_KEYS = ("epsilon_r", "source")
SI_COPPER_KEYS = ("resistivity_ohm_m", "tempco_per_k", "source")
SI_COPPER_READ_KEYS = SI_COPPER_KEYS + ("etch",)     # etch: {top_width_reduction_mm_per_mm} (1.8)
SI_ETCH_KEYS = ("top_width_reduction_mm_per_mm",)
SI_MODEL_KEYS = ("name", "ibis", "component", "package")
SI_FILE_KEYS = ("library", "sha256")
SI_PACKAGE_KEYS = ("pkg", "model")
SI_CHANNEL_KEYS = ("name", "nets", "series_parts", "shunt_parts", "reference_nets", "driver",
                   "receivers", "observe", "stimulus", "limits", "sweep")
SI_PART_VALUE_KEYS = ("resistance_ohm", "capacitance_f", "inductance_h")
SI_PART_KEYS = (*SI_PART_VALUE_KEYS, "from_value", "confirmed")
SI_SHUNT_PART_KEYS = (*SI_PART_KEYS, "rail_v")
SI_REFERENCE_KEYS = ("net", "confirmed")
SI_DRIVER_KEYS = ("pin", "model", "buffer", "corners", "simple", "confirmed")
SI_RECEIVER_KEYS = ("pin", "model", "buffer", "simple", "thresholds", "confirmed")
SI_SIMPLE_KEYS = ("c_in_f",)
SI_SIMPLE_DRIVER_KEYS = ("r_out_ohm", "v_high_v", "v_low_v", "edge_10_90_s", "c_comp_f")
SI_THRESHOLD_KEYS = ("vinl_v", "vinh_v")
# Logic-level presets a simplified receiver may name (D8; Task 2.4 reads their values from KiPI's
# JESD8 table): the project only checks the name, so loading needs no engine.
SI_THRESHOLD_PRESETS = ("jesd8_lvcmos33", "jesd8_25", "jesd8_18", "jesd8_15", "jesd8_12", "cmos5")
SI_LIMIT_KEYS = ("overshoot_v", "undershoot_v", "ringback_margin_v", "settling_band_v",
                 "settling_time_s", "delay_max_s", "delay_min_s", "rise_time_max_s", "fall_time_max_s")
# The line-impedance limits ``si extract`` judges (Task 1.8 fix round), apart from the waveform
# limits above (coppernicus/si_verdicts.py checks only those): ohms, above 0, the minimum below the maximum.
SI_Z0_LIMIT_KEYS = ("z0_min_ohm", "z0_max_ohm")
# Limits that are a band or a time span and so cannot be 0 (a zero band or time is never met).
_SI_LIMITS_ABOVE_ZERO = ("settling_band_v", "settling_time_s", "rise_time_max_s", "fall_time_max_s")
SI_SWEEP_KEYS = ("corners", "series_r_ohm", "buffers", "c_load_f")
SI_VARIANT_KEYS = ("name", *SI_MATERIAL_KEYS)
# Differential pairs and crosstalk victim groups (0.7).
SI_PAIR_KEYS = ("name", "p", "n", "confirmed", "across_parts", "limits")
SI_PAIR_LIMIT_KEYS = ("zdiff_min_ohm", "zdiff_max_ohm", "zcm_min_ohm", "zcm_max_ohm", "skew_max_s")
SI_CROSSTALK_KEYS = ("name", "victim", "aggressors", "max_aggressors", "victim_states", "quiet_nets",
                     "other_nets", "limits")
SI_AGGRESSOR_KEYS = ("channel", "direction", "delay_s")
SI_OTHER_NETS_KEYS = ("swing_v", "edge_10_90_s", "confirmed")
SI_CROSSTALK_LIMIT_KEYS = ("noise_peak_v",)
SI_DIRECTIONS = ("rise", "fall")
SI_VICTIM_STATES = ("low", "high")
SI_MAX_AGGRESSORS = 8
# A stackup variant's dielectric and copper also take a thickness (Task 3.6; ``si.materials`` does not:
# a thickness what-if is a variant, re-stacking the board model): a dielectric's new total thickness and
# {copper layer: thickness}, mm.
SI_VARIANT_DIELECTRIC_KEYS = (*SI_DIELECTRIC_KEYS, "thickness_mm")
SI_VARIANT_COPPER_KEYS = (*SI_COPPER_READ_KEYS, "thickness_mm")
SI_STIMULUS_KINDS = {
    "step": ("delay_s", "stop_s"),
    "pulse": ("delay_s", "width_s", "stop_s"),
    "clock": ("frequency_hz", "duty", "periods", "delay_s", "stop_s"),
    "sequence": ("bits", "ui_s", "delay_s", "stop_s"),
    "pwl": ("times_s", "values_fraction", "stop_s"),
    "prbs": ("order", "seed", "bits", "ui_s", "delay_s", "stop_s"),
}
SI_PRBS_ORDERS = (7, 9, 15)
# Work bounds of a stimulus (a project file may ask for any number: bounded work). The stimulus
# builder (engine.si.stimulus) uses these, so the load and the build refuse the same (one schema,
# Step C fix wave I1).
SI_MAX_EDGES = 100_000
SI_MAX_BITS = 1_000_000
ONE_DRIVER_HINT = "several drivers on one net arrive after 0.6"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REFERENCE_ENTRY = "{net: NAME, confirmed: true|false}"
# Names Windows reserves for devices, whatever the extension, and the characters it refuses in a
# file name (Microsoft, "Naming Files, Paths, and Namespaces", which also lists the superscript
# digits): a library file name must be portable.
_WINDOWS_DEVICES = frozenset({"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                              *(f"LPT{i}" for i in range(1, 10)),
                              *(f"{d}{s}" for d in ("COM", "LPT") for s in "\u00b9\u00b2\u00b3")})
_WINDOWS_FORBIDDEN = frozenset('<>:"/\\|?*')
#: The files the IBIS library takes (0.6: IBIS and package files; spec A7), matched in any case.
LIBRARY_SUFFIXES = (".ibs", ".pkg")
#: The longest file name in bytes (UTF-8): ext4's limit (NTFS and APFS count 255 characters).
MAX_NAME_BYTES = 255


class IbisLibraryError(ProjectError):
    """A file of ``si.models`` that the IBIS library does not hold as the project references it
    (D15): missing, another version only, or changed since it was imported; or the library itself
    cannot be used as asked (``coppernicus.ibis_library``). ``message`` is what went wrong, ``hint``
    what to do; the exception's text is both, the message first."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(f"{message}; {hint}" if hint else message)
        self.message = message
        self.hint = hint


def library_file_name_problem(name: Any) -> Optional[str]:
    """Why ``name`` cannot be a file of the user's IBIS library, or None: it must be a bare file
    name, the same on Windows, macOS and Linux (no folder, drive, '..', leading '~' or '.', control
    character, character Windows refuses (``< > : " / \\ | ? *``), leading or trailing space,
    trailing dot, or Windows device name such as CON or nul.ibs), a .ibs or .pkg file
    (:data:`LIBRARY_SUFFIXES`), at most :data:`MAX_NAME_BYTES` bytes in UTF-8. One rule for a
    project's ``library`` entries and for the library's import (Task 3.5; Step D review I M7)."""
    if not isinstance(name, str) or name in ("", ".", ".."):
        return "is empty or not a file name"
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        return "holds a control character"
    if any(c in _WINDOWS_FORBIDDEN for c in name):
        return 'holds a folder, a drive or a character Windows refuses (< > : " / \\ | ? *)'
    if name != name.strip() or name.endswith("."):
        return "starts or ends with a space, or ends with a dot"
    if name.startswith(("~", ".")):
        return "starts with '~' or '.'"
    if name.split(".")[0].rstrip(" ").upper() in _WINDOWS_DEVICES:
        return "is a Windows device name (CON, PRN, AUX, NUL, COM1-9, LPT1-9, whatever the extension)"
    if PurePosixPath(name).name != name or PureWindowsPath(name).name != name:
        return "is not a bare file name"
    if not name.lower().endswith(LIBRARY_SUFFIXES):
        return "is not a .ibs or .pkg file (0.6 imports IBIS and package files)"
    if len(name.encode("utf-8", errors="surrogatepass")) > MAX_NAME_BYTES:
        return f"is longer than {MAX_NAME_BYTES} bytes in UTF-8"
    return None


@dataclass
class SiDielectric:
    """An override of the dielectric between two copper layers (``between``: KiCad names, upper
    first), applied to each of its sublayers (``engine.si.stackup.DielectricOverride``). None:
    the board's value (or the cited default) stays. ``source``: where the value comes from."""
    between: Tuple[str, str]
    epsilon_r: Optional[float] = None
    loss_tangent: Optional[float] = None
    source: str = ""
    # A stackup variant's only (Task 3.6, proposed by 4.1): the dielectric's new total thickness, mm (its
    # sublayers keep their proportions; ``engine.si.variants``). ``si.materials`` refuses it.
    thickness_mm: Optional[float] = None


@dataclass
class SiSolderMask:
    """An override of the solder mask's epsilon_r, both sides."""
    epsilon_r: Optional[float] = None
    source: str = ""


@dataclass
class SiCopper:
    """Overrides of the copper: its resistivity at 20 °C and its temperature coefficient; and
    the etch of its tracks, k of W_top = W - k T (saved as ``etch:
    {top_width_reduction_mm_per_mm}``; None: rectangles, the extractor's default)."""
    resistivity_ohm_m: Optional[float] = None
    tempco_per_k: Optional[float] = None
    source: str = ""
    etch_top_width_reduction_mm_per_mm: Optional[float] = None
    # A stackup variant's only (Task 3.6, proposed by 4.1): {copper layer name: thickness, mm}; the
    # board model is re-stacked (``engine.si.variants.variant_board``). ``si.materials`` refuses it.
    thickness_mm: Dict[str, float] = field(default_factory=dict)


@dataclass
class SiMaterials:
    """``si: materials:``, overrides only (the board's stackup values otherwise; spec D6)."""
    dielectrics: List[SiDielectric] = field(default_factory=list)
    solder_mask: SiSolderMask = field(default_factory=SiSolderMask)
    copper: SiCopper = field(default_factory=SiCopper)


@dataclass(frozen=True)
class IbisFileRef:
    """A file of the user's IBIS library (D15): its name there (a bare file name, no folder) and
    the sha256 of its bytes (64 lower-case hex digits), which keys it in the library."""
    library: str
    sha256: str


@dataclass
class SiModel:
    """An IBIS model the channels name (``si: models:``): the .ibs file ``ibis``, its
    ``component`` ("": the file's only one, checked by the consumer) and, optionally, the
    package model ``package_model`` (a [Define Package Model] name), found in the .pkg file
    ``package_pkg`` when given, else in the .ibs itself. No package model: the component's own
    [Package] / [Pin] parasitics."""
    name: str
    ibis: IbisFileRef
    component: str = ""
    package_model: str = ""
    package_pkg: Optional[IbisFileRef] = None


@dataclass
class SiPartValue:
    """A series or shunt part's value as the user confirmed it (D7): ``from_value``, the
    footprint's Value as on the board, and the value the channel uses, in one of
    ``resistance_ohm``, ``capacitance_f`` or ``inductance_h`` (a ferrite bead's or an
    unparseable Value's entered by the user). None of them: not entered yet (then it cannot be
    confirmed). 0 is a value (a 0R jumper)."""
    from_value: str = ""
    resistance_ohm: Optional[float] = None
    capacitance_f: Optional[float] = None
    inductance_h: Optional[float] = None
    confirmed: bool = False
    rail_v: Optional[float] = None      # shunt parts only: the DC voltage of the net the part ends on


@dataclass
class SiReferenceNet:
    """A reference net of a channel (spec A9), confirmed by the user or not."""
    net: str
    confirmed: bool = False


@dataclass
class SiDriver:
    """The channel's one driver (D15: one per channel in 0.6): its pin "REF.PIN", its IBIS model
    (an ``si.models`` name) and buffer (a [Model] or [Model Selector] name in that file, checked
    by the consumer), both or neither, and the ``corners`` the channel is simulated at.
    ``simple``: the alternative to model + buffer, a linear driver (saved as ``simple: {...}``).
    ``confirmed``: the user confirmed this pin as the driver (D15); the model is the user's
    entry, checked by the consumer before a simulation."""
    pin: str
    model: str = ""
    buffer: str = ""
    corners: Tuple[str, ...] = SI_CORNERS
    confirmed: bool = False
    simple: Optional["SiSimpleDriver"] = None


@dataclass
class SiReceiver:
    """A receiver: its pin "REF.PIN" and either an IBIS model and buffer, or a simple model,
    its input capacitance ``c_in_f`` (saved as ``simple: {c_in_f}``), or neither yet.
    ``thresholds``: the levels that judge it (a preset name or the user's Vinl and Vinh, D8).
    ``confirmed``: the user confirmed this pin as a receiver."""
    pin: str
    model: str = ""
    buffer: str = ""
    c_in_f: Optional[float] = None
    confirmed: bool = False
    thresholds: Optional["SiThresholds"] = None


@dataclass
class SiSimpleDriver:
    """A linear driver (``driver: simple:``): a Thevenin source swinging from ``v_low_v`` to
    ``v_high_v`` with the 10-90 % edge time ``edge_10_90_s`` behind the output resistance
    ``r_out_ohm``, with ``c_comp_f`` at the pad. An approximation (one resistance for both
    directions); IBIS models are for the asymmetric truth."""
    r_out_ohm: float
    v_high_v: float
    edge_10_90_s: float
    v_low_v: float = 0.0
    c_comp_f: float = 0.0


@dataclass
class SiThresholds:
    """A receiver's levels: a preset name (:data:`SI_THRESHOLD_PRESETS`) or the user's own
    ``vinl_v`` and ``vinh_v`` (volts)."""
    preset: str = ""
    vinl_v: Optional[float] = None
    vinh_v: Optional[float] = None


@dataclass
class SiLimits:
    """The user's limits for a channel's verdicts (D8: only against limits the user gives). All
    optional; None is no limit. Voltages in V (``overshoot_v``, ``undershoot_v``: beyond the
    rails; ``ringback_margin_v``: kept from the threshold; ``settling_band_v``: around the final
    value), times in s. ``z0_min_ohm`` / ``z0_max_ohm``: the line impedance ``si extract`` judges
    each section's Z0 against (:data:`SI_Z0_LIMIT_KEYS`), in ohms."""
    overshoot_v: Optional[float] = None
    undershoot_v: Optional[float] = None
    ringback_margin_v: Optional[float] = None
    settling_band_v: Optional[float] = None
    settling_time_s: Optional[float] = None
    delay_max_s: Optional[float] = None
    delay_min_s: Optional[float] = None
    rise_time_max_s: Optional[float] = None
    fall_time_max_s: Optional[float] = None
    z0_min_ohm: Optional[float] = None
    z0_max_ohm: Optional[float] = None

    def z0(self) -> Tuple[Optional[float], Optional[float]]:
        """The line-impedance limits ``(z0_min_ohm, z0_max_ohm)``, None where not set."""
        return self.z0_min_ohm, self.z0_max_ohm


@dataclass
class SiStimulus:
    """What the driver does in a transient (Task 2.3's kinds): ``kind`` one of
    :data:`SI_STIMULUS_KINDS`, with that kind's keys only. ``values_fraction``: the pwl's levels
    as fractions of the swing. ``bits``: a string of 0 and 1 (sequence); the prbs's ``bits`` key
    is its length, held here as ``bit_count``. ``seed`` and ``duty`` hold their defaults when not
    written: duty 0.5 (a square clock), seed 1 (any seed of a maximal-length register gives a
    cyclic shift of one sequence). Times in s, ``frequency_hz`` in Hz. The ONE schema of a
    stimulus (load, save and the engine's build): :func:`check_si_stimulus`."""
    kind: str
    delay_s: float = 0.0
    stop_s: Optional[float] = None
    width_s: Optional[float] = None
    frequency_hz: Optional[float] = None
    duty: float = 0.5
    periods: Optional[int] = None
    bits: str = ""
    bit_count: Optional[int] = None
    ui_s: Optional[float] = None
    times_s: List[float] = field(default_factory=list)
    values_fraction: List[float] = field(default_factory=list)
    order: Optional[int] = None
    seed: int = 1


# The SiStimulus fields each kind's keys are held in (the prbs's ``bits`` is its ``bit_count``).
_SI_STIMULUS_ATTRS = {kind: tuple("bit_count" if (k == "bits" and kind == "prbs") else k for k in keys)
                      for kind, keys in SI_STIMULUS_KINDS.items()}


@dataclass
class SiSweep:
    """A channel's parameter sweeps (D9; the stackup sweep is ``si.stackup_variants``): IBIS
    ``corners`` (None: the driver's), the series resistors' values ``series_r_ohm`` per part
    reference, the driver ``buffers`` (IBIS [Model] or [Model Selector] names) and the receiver's
    extra load ``c_load_f``."""
    corners: Optional[Tuple[str, ...]] = None
    series_r_ohm: Dict[str, List[float]] = field(default_factory=dict)
    buffers: List[str] = field(default_factory=list)
    c_load_f: List[float] = field(default_factory=list)

    def is_empty(self) -> bool:
        return self.corners is None and not (self.series_r_ohm or self.buffers or self.c_load_f)


@dataclass
class SiStackupVariant:
    """A named set of material overrides the stackup sweep runs next to the base case (D9);
    the same overrides as ``si.materials``, plus the thicknesses only a variant takes (Task 3.6): a
    dielectric's ``thickness_mm`` and the copper's ``thickness_mm`` {layer: mm}; the copper's ``etch``
    is the variant's extractor setting. At least one override (an etch alone, or a thickness alone,
    is one)."""
    name: str
    materials: SiMaterials = field(default_factory=SiMaterials)


ReferenceNets = Union[List[SiReferenceNet], Dict[str, List[SiReferenceNet]]]


@dataclass
class SiChannel:
    """A line to analyse (``si: channels:``), the confirmed form of a channel proposal
    (``coppernicus.engine.si.channel.ChannelProposal``). ``nets``: the nets the user lists,
    which replace the proposal's walk (a net added by hand); empty: the walk's. ``series_parts``
    and ``shunt_parts`` map a part reference to its value. ``reference_nets``: one list for every
    copper layer, or a mapping of copper layer names to lists, as written."""
    name: str
    nets: List[str] = field(default_factory=list)
    series_parts: Dict[str, SiPartValue] = field(default_factory=dict)
    shunt_parts: Dict[str, SiPartValue] = field(default_factory=dict)
    reference_nets: ReferenceNets = field(default_factory=list)
    driver: Optional[SiDriver] = None
    receivers: List[SiReceiver] = field(default_factory=list)
    observe: List[str] = field(default_factory=list)
    stimulus: Optional[SiStimulus] = None
    limits: SiLimits = field(default_factory=SiLimits)
    sweep: SiSweep = field(default_factory=SiSweep)

    def shunt_rail_v(self, ref: str, net: str) -> float:
        """The DC voltage of the net the shunt part ``ref`` ends on (``net``, found from the
        board by the caller): 0 V for a confirmed reference net of the channel, else the part's
        ``rail_v``, which then must be given. Raises :class:`ProjectError` with a hint otherwise
        (the transient has no supply model, so a rail's voltage is the user's entry)."""
        part = self.shunt_parts.get(ref)
        if part is None:
            raise ProjectError(f"channel {self.name}: {ref} is not a shunt part of it")
        refs = self.confirmed_reference_nets()
        confirmed = {n for v in refs.values() for n in v} if isinstance(refs, dict) else set(refs)
        if net in confirmed:
            if part.rail_v not in (None, 0.0):
                raise ProjectError(f"channel {self.name}: shunt part {ref} ends on the reference net "
                                   f"{net} (0 V) but gives rail_v {part.rail_v:g}; remove rail_v or "
                                   "take the net off the reference nets")
            return 0.0
        if part.rail_v is None:
            raise ProjectError(f"channel {self.name}: shunt part {ref} ends on {net}, which is not a "
                               f"confirmed reference net; give rail_v for {ref} (the DC voltage of "
                               f"{net}, V) or confirm {net} as a reference net")
        return part.rail_v

    def confirmed_reference_nets(self) -> Union[Tuple[str, ...], Dict[str, Tuple[str, ...]]]:
        """The confirmed reference nets in the shape ``engine.si.sections.channel_sections``
        takes: a tuple (every layer) or {layer name: tuple} with every layer written."""
        if isinstance(self.reference_nets, dict):
            return {layer: tuple(r.net for r in refs if r.confirmed)
                    for layer, refs in self.reference_nets.items()}
        return tuple(r.net for r in self.reference_nets if r.confirmed)

    def unconfirmed_reference_nets(self) -> Union[Tuple[str, ...], Dict[str, Tuple[str, ...]]]:
        """The reference nets not confirmed, in the shape of :meth:`confirmed_reference_nets`:
        what is left out of it, layer by layer. A net confirmed on one layer and not on another
        is in both: the engine takes a net given on any layer as reference copper wherever it
        lies (one net, one conductor), so the caller lists the unconfirmed entry as not used for
        that layer's reference verdict."""
        if isinstance(self.reference_nets, dict):
            return {layer: tuple(r.net for r in refs if not r.confirmed)
                    for layer, refs in self.reference_nets.items()}
        return tuple(r.net for r in self.reference_nets if not r.confirmed)

    def unconfirmed(self) -> List[str]:
        """What the user has not confirmed yet, one line each (series parts, shunt parts,
        reference nets, driver, receivers): nothing of it is used before it is."""
        out = [f"series part {ref}" for ref, p in self.series_parts.items() if not p.confirmed]
        out += [f"shunt part {ref}" for ref, p in self.shunt_parts.items() if not p.confirmed]
        if isinstance(self.reference_nets, dict):
            out += [f"reference net {r.net} on {layer}" for layer, refs in self.reference_nets.items()
                    for r in refs if not r.confirmed]
        else:
            out += [f"reference net {r.net}" for r in self.reference_nets if not r.confirmed]
        if self.driver is not None and not self.driver.confirmed:
            out.append(f"driver {self.driver.pin}")
        out += [f"receiver {r.pin}" for r in self.receivers if not r.confirmed]
        return out


@dataclass
class SiPairLimits:
    """The user's limits for a pair's verdicts; None is no limit. Differential and common-mode
    impedance in ohms, the skew between P and N in s."""
    zdiff_min_ohm: Optional[float] = None
    zdiff_max_ohm: Optional[float] = None
    zcm_min_ohm: Optional[float] = None
    zcm_max_ohm: Optional[float] = None
    skew_max_s: Optional[float] = None


@dataclass
class SiPair:
    """A differential pair (``si: pairs:``): the channels ``p`` and ``n``, by their names in
    ``si.channels``. ``across_parts``: the parts between P and N (a 100 ohm termination), by
    part reference. ``confirmed``: the user confirmed that the two are a pair."""
    name: str
    p: str
    n: str
    confirmed: bool = False
    across_parts: Dict[str, SiPartValue] = field(default_factory=dict)
    limits: SiPairLimits = field(default_factory=SiPairLimits)

    def unconfirmed(self) -> List[str]:
        """What the user has not confirmed of the pair itself, one line each; its two channels
        list their own (:meth:`SiChannel.unconfirmed`)."""
        out = [] if self.confirmed else [f"pair {self.name}"]
        return out + [f"part across the pair {ref}" for ref, p in self.across_parts.items()
                      if not p.confirmed]


@dataclass
class SiAggressor:
    """An aggressor the user fixed: ``channel`` names a channel or a pair, ``direction`` is its
    edge (``rise`` or ``fall``; a pair's is its P line's), ``delay_s`` its start."""
    channel: str
    direction: str
    delay_s: float = 0.0


@dataclass
class SiOtherNets:
    """The drive of the neighbouring nets with no channel: swing (V) and 10-90 % edge time (s),
    used only once ``confirmed``."""
    swing_v: float
    edge_10_90_s: float
    confirmed: bool = False


@dataclass
class SiCrosstalkLimits:
    """The user's limit on a victim's noise peak, V; None is no limit."""
    noise_peak_v: Optional[float] = None


@dataclass
class SiCrosstalk:
    """A victim group (``si: crosstalk:``): the noise on ``victim`` (a channel or a pair) from
    ``aggressors``: ``"auto"`` (the strongest neighbours, at most ``max_aggressors``), or the
    user's list. ``quiet_nets``: nets the user says never switch while it matters."""
    name: str
    victim: str
    aggressors: Union[str, List[SiAggressor]] = "auto"
    max_aggressors: int = 4
    victim_states: Tuple[str, ...] = SI_VICTIM_STATES
    quiet_nets: List[str] = field(default_factory=list)
    other_nets: Optional[SiOtherNets] = None
    limits: SiCrosstalkLimits = field(default_factory=SiCrosstalkLimits)

    def unconfirmed(self) -> List[str]:
        """What the user has not confirmed of the group itself (the channels list their own)."""
        if self.other_nets is not None and not self.other_nets.confirmed:
            return ["drive of the nets with no channel (other_nets)"]
        return []


@dataclass
class SiOptions:
    """``si: options:``. The error targets are the design spec's (A3, A9): the extraction's
    estimated error at most 0.5 % (an order below the usual ±10 % controlled-impedance
    tolerance), the waveform's h vs h/2 difference at most 1 % of the swing. ``window_mm``: the
    window around the channel's copper for its reference nets and sections; None: the default,
    ``engine.si.stackup.default_window_mm`` (30 × h_near): the extraction takes each section's
    own layer's (Task 1.5), the channel proposal the largest over the channel's layers (Task 1.3,
    the widest window proposes more candidates)."""
    extraction_error_pct: float = 0.5
    waveform_error_pct_of_swing: float = 1.0
    window_mm: Optional[float] = None
    # ``copper_temp_c``: the copper's temperature for its resistivity, degC. None (not written):
    # PI's ``settings.copper_temp_c``, one temperature for one board (Step C fix wave V-M9; see
    # :meth:`Project.si_copper_temp_c`). ``timestep_factor``: multiplies the transient's start
    # step, so at most 1: a user can only tighten (A4).
    copper_temp_c: Optional[float] = None
    timestep_factor: float = 1.0
    # ``max_window_factor``: the coupling window's cap, × its starting window (the layer's default, or
    # ``window_mm``), at least 1; the extraction's ``ExtractorSettings.max_window_factor``, default 4
    # (not written then). A run-time bound, not a physical one: each doubling walks the whole path at a
    # wider window, and the default is the largest window whose walk a real-board measurement kept under
    # a minute (21-47 s per walk at 4 ×, against 86-604 s at 8 ×). A section that reaches the cap stops
    # there, the coupling of copper beyond it not checked: a warning per channel says how many.
    max_window_factor: float = 4.0
    # ``merge_tolerance_pct`` (Task sectmerge): the section merge's tolerance on Z0 and on the delay per
    # unit length, %, at least 0; the extraction's ``ExtractorSettings.merge_tolerance_pct``, default 0.1
    # (1/5 of the 0.5 % target; not written then). Sections merge while their 2h values stay within the band
    # = the tolerance less the relevance threshold and the 2h noise; a value at or below those two merges
    # nothing (a warning says so), a value above 0.5 % gets a warning.
    merge_tolerance_pct: float = 0.1
    # ``quick_error_pct`` (owner ruling 2026-12-05): the quick level's own target, %, above 0 and at most
    # QUICK_ERROR_MAX_PCT; used only by quick runs (``extraction_error_pct`` stays the full level's). The
    # extraction's ``ExtractorSettings.quick_error_pct``, default 5 (half the usual ±10 % controlled-impedance
    # fabrication tolerance: for exploring and comparing variants, not for sign-off near a limit; not written
    # then). A judgement only: changing it never extracts again.
    quick_error_pct: float = 5.0
    # ``target_pct`` (0.6.x Task 3.2, owner decisions 2026-12-16): the accuracy target, %, one of
    # TARGET_CHOICES_PCT (first version: 5); the extraction's ``ExtractorSettings.target_pct``. None (not
    # written): no target. Set, it is the level of every run that asks for none (a run asking quick or super
    # quick takes that level instead): rise-time cells of at most a tenth of the edge's ramp (a single piece
    # may be longer), each judged as its average ± its stated error; a channel without an edge time runs the
    # quick level and says so.
    target_pct: Optional[float] = None


#: The largest ``si.options.quick_error_pct`` (= ``engine.si.extract.QUICK_TARGET_MAX_PCT``).
QUICK_ERROR_MAX_PCT = 10.0
#: The accuracy targets ``si.options.target_pct`` takes (= ``engine.si.extract.TARGETS_PCT``).
TARGET_CHOICES_PCT = (5.0,)


@dataclass
class SiProject:
    """The ``si:`` block of a project file (Task 1.7; spec A4)."""
    materials: SiMaterials = field(default_factory=SiMaterials)
    models: List[SiModel] = field(default_factory=list)
    channels: List[SiChannel] = field(default_factory=list)
    options: SiOptions = field(default_factory=SiOptions)
    stackup_variants: List[SiStackupVariant] = field(default_factory=list)
    pairs: List[SiPair] = field(default_factory=list)
    crosstalk: List[SiCrosstalk] = field(default_factory=list)

    def pair(self, name: str) -> Optional[SiPair]:
        return next((p for p in self.pairs if p.name == name), None)

    def group(self, name: str) -> Optional[SiCrosstalk]:
        """The crosstalk victim group of that name."""
        return next((g for g in self.crosstalk if g.name == name), None)

    def model(self, name: str) -> Optional[SiModel]:
        return next((m for m in self.models if m.name == name), None)

    def channel(self, name: str) -> Optional[SiChannel]:
        return next((c for c in self.channels if c.name == name), None)


# The IBIS library's file functions (Task 1.7) live in coppernicus.ibis_library since Task 3.5 (the
# 1.7 carry: no library file I/O in this module); these names still import from here. Looked up on
# first use, so this module loads without that one (which imports this one).
_IN_IBIS_LIBRARY = frozenset({"ResolvedSiModel", "file_sha256", "ibis_library_file", "resolve_si_models"})


def __getattr__(name: str) -> Any:
    """``resolve_si_models``, ``ibis_library_file``, ``file_sha256`` and ``ResolvedSiModel`` of
    :mod:`coppernicus.ibis_library`, under their 1.7 names here (PEP 562)."""
    if name in _IN_IBIS_LIBRARY:
        from coppernicus import ibis_library
        return getattr(ibis_library, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# The P suffix of a differential net name and its N counterpart: (pattern of the P name, N's suffix).
_PAIR_SUFFIXES = tuple((re.compile(pattern), n) for pattern, n in (
    (r"(.+_)P", "N"), (r"(.*\d)P", "N"), (r"(.+)\+", "-"), (r"((?:.*[_/\d])?D)P", "M")))


def propose_pairs(net_names: Sequence[str]) -> List[Tuple[str, str]]:
    """The ``(P, N)`` nets that look like differential pairs by their names: ``X_P``/``X_N``,
    ``P``/``N`` after a digit, ``+``/``-`` and ``DP``/``DM``, both names in ``net_names``. A
    proposal from names only: a project's pair is confirmed by the user, never by this."""
    names = set(net_names)
    out = []
    for name in sorted(names):
        for pattern, n in _PAIR_SUFFIXES:
            found = pattern.fullmatch(name)
            if found and found.group(1) + n in names:
                out.append((name, found.group(1) + n))
                break
    return out


_YAML_MERGE = "tag:yaml.org,2002:merge"


def check_si_duplicate_keys(text: str) -> None:
    """Refuse a key given twice in one mapping of a project file's ``si:`` section (or ``si:``
    itself twice), naming the key and both lines: YAML keeps the last of two equal keys without
    a word, so a second ``driver:`` would drop the first, a second ``R7:`` the first R7. Outside
    ``si:`` a key given twice is not refused (see :func:`duplicate_key_warnings`). The file is
    composed with PyYAML's SafeLoader (nodes only: nothing is constructed). Raises
    :class:`ProjectError`."""
    _duplicate_keys(text)


def duplicate_key_warnings(text: str) -> List[str]:
    """The keys given twice in one mapping OUTSIDE a project file's ``si:`` section, one text
    each naming the key, where it is and both lines (owner decision 2026-12-03: the file still
    loads, the last of the two winning as YAML loads it, PI's behaviour; the user is told). Inside
    ``si:`` a key given twice stays an error: this raises it as :func:`check_si_duplicate_keys`
    does."""
    return _duplicate_keys(text)


def _duplicate_keys(text: str) -> List[str]:
    """One pass over the composed file: raise for a key given twice inside ``si:`` (or ``si:``
    twice), return the warnings for the keys given twice elsewhere."""
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as e:
        raise ProjectError(f"invalid project file: {e}") from None
    if not isinstance(root, yaml.MappingNode):
        return []
    si = [(k, v) for k, v in root.value if isinstance(k, yaml.ScalarNode) and k.value == "si"]
    if len(si) > 1:
        raise ProjectError(f"invalid project file: si is given twice (line {si[0][0].start_mark.line + 1} "
                           f"and again line {si[1][0].start_mark.line + 1}); YAML would keep only the "
                           "last without a word: give one si section")
    for where, key, first, again in _repeated_keys([(v, "si") for _, v in si]):
        raise ProjectError(
            f"invalid project file: {where}: the key {key} is given twice (line {first} and again line "
            f"{again}); YAML would keep only the last without a word: remove or rename one")
    si_nodes = {id(v) for _, v in si}
    outside = [(root, "the file")]
    return [f"{where}: the key {key} is given twice (line {first} and again line {again}); the last one "
            "is used, as YAML reads it: remove or rename one"
            for where, key, first, again in _repeated_keys(outside, skip=si_nodes)]


def _repeated_keys(start, skip=frozenset()):
    """``(where, key, first line, again line)`` for each key given twice in one mapping under the
    ``(node, where)`` pairs of ``start``, skipping the nodes whose id is in ``skip`` (and what is
    under them). A merge key ``<<`` is not a key; an alias of a node already seen is not walked
    again."""
    seen: set = set(skip)
    stack = list(reversed(start))
    while stack:
        node, where = stack.pop()
        if id(node) in seen:              # an alias of a node already checked
            continue
        seen.add(id(node))
        if isinstance(node, yaml.SequenceNode):
            stack += [(item, f"{where}[{i}]") for i, item in reversed(list(enumerate(node.value)))]
        elif isinstance(node, yaml.MappingNode):
            lines: Dict[Tuple[str, str], int] = {}
            below = []
            for k, v in node.value:
                if isinstance(k, yaml.ScalarNode) and k.tag != _YAML_MERGE:
                    key = (k.tag, k.value)
                    if key in lines:
                        yield where, k.value, lines[key], k.start_mark.line + 1
                    else:
                        lines[key] = k.start_mark.line + 1
                label = k.value if isinstance(k, yaml.ScalarNode) else "?"
                below.append((v, label if where == "the file" else f"{where}.{label}"))
            stack += reversed(below)


def _si_block(value: Any, owner: str, keys: Sequence[str], what: str) -> Dict[str, Any]:
    """A nested mapping (None: empty), its keys checked."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{owner} must be a mapping ({', '.join(keys)}), not {value!r}")
    _nested_keys(value, keys, what, owner)
    return value


def _si_list(value: Any, owner: str, what: str) -> List[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{owner} must be a list of {what}, not {value!r}")
    return value


def _si_number(value: Any, what: str, low: Optional[float] = None, above: bool = False) -> float:
    """A finite number (not true/false), at least ``low`` (above it with ``above``)."""
    if isinstance(value, bool):
        raise ValueError(f"{what} must be a number, not {value!r}")
    x = _number(value, what)
    if low is not None and not (x > low if above else x >= low):
        raise ValueError(f"{what} must be {'above' if above else 'at least'} {low:g}, not {value!r}")
    return x


def _si_optional(d: Dict[str, Any], key: str, what: str, low: float, above: bool) -> Optional[float]:
    return None if d.get(key) is None else _si_number(d[key], what, low, above)


def _si_text(d: Dict[str, Any], key: str, owner: str) -> str:
    value = d.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{owner}: {key} is text (quote it: '{value}'), not {value!r}")
    return value


def _si_flag(d: Dict[str, Any], key: str, owner: str) -> bool:
    value = d.get(key, False)
    if not isinstance(value, bool):
        raise ValueError(f"{owner}: {key} must be true or false, not {value!r}")
    return value


def _si_name(value: Any, where: str) -> str:
    """A name (net, part, pin, layer, model, buffer...) as written, trimmed; None is "". Only YAML
    text is a name (GC4: nothing is turned into text silently): YAML reads an unquoted 010 as 8,
    1:20 as 80, 0x1F as 31, 2024-01-02 as a date and ON as true, so any other type is an error
    naming ``where`` (the key) and the type."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bool):
        raise ValueError(f"{where}: a name reads as {str(value).lower()} (YAML takes ON, OFF, YES, NO, "
                         "Y and N so); quote it, e.g. 'ON'")
    raise ValueError(f"{where}: {value!r} is a YAML {type(value).__name__}, not text (YAML reads an "
                     "unquoted 010, 1:20, 0x1F or 2024-01-02 so); quote it, e.g. '010'")


def _si_repeats(pairs: Sequence[Tuple[str, Any]]) -> List[str]:
    """The names given more than once among ``(name, as written)`` pairs, each with its
    spellings when they differ (" R7" and "R7" are one name once trimmed)."""
    spellings: Dict[str, List[Any]] = {}
    for name, raw in pairs:
        spellings.setdefault(name, []).append(raw)
    out = []
    for name, raws in spellings.items():
        if len(raws) > 1:
            distinct = list(dict.fromkeys(raws))
            out.append(name if len(distinct) == 1 else f"{name} ({' and '.join(map(repr, distinct))})")
    return out


def _si_place(d: Dict[str, Any], key: str, what: str, i: int) -> str:
    """How an entry is named in messages: by its ``key`` when that is usable text, else by its
    place ("si channel #2"), so its keys can be checked before any value is read (I1)."""
    raw = d.get(key)
    return f"{what} {raw.strip()}" if isinstance(raw, str) and raw.strip() else f"{what} #{i}"


def _si_materials_in(value: Any, owner: str = "si materials", variant: bool = False) -> SiMaterials:
    """``si: materials:`` (or a stackup variant's overrides, ``variant``: then a dielectric's
    ``thickness_mm`` and the copper's ``thickness_mm: {layer: mm}`` are read too, Task 3.6)."""
    d = _si_block(value, owner, SI_MATERIAL_KEYS, "materials")
    dielectrics: List[SiDielectric] = []
    for e in _si_list(d.get("dielectrics"), f"{owner}: dielectrics",
                      "{between: [UPPER, LOWER], epsilon_r, loss_tangent, source}"):
        if not isinstance(e, dict):
            raise ValueError(f"{owner}: each dielectric must be a mapping, not {e!r}")
        _nested_keys(e, SI_VARIANT_DIELECTRIC_KEYS if variant else SI_DIELECTRIC_KEYS, "dielectric", owner)
        between = e.get("between")
        layers = ([_si_name(x, f"{owner}: a dielectric's between") for x in between]
                  if isinstance(between, list) and len(between) == 2 else [])
        if not all(layers) or not layers:
            raise ValueError(f"{owner}: a dielectric's between must be two copper layer names, upper "
                             f"first (e.g. [F.Cu, In1.Cu]), not {between!r}")
        upper, lower = layers
        if upper == lower:
            raise ValueError(f"{owner}: a dielectric's between must be two different copper layers, "
                             f"not {upper} twice")
        where = f"{owner}: the dielectric between {upper} and {lower}"
        eps = _si_optional(e, "epsilon_r", f"{where}: epsilon_r", 1.0, False)
        tan = _si_optional(e, "loss_tangent", f"{where}: loss_tangent", 0.0, False)
        thick = _si_optional(e, "thickness_mm", f"{where}: thickness_mm", 0.0, True) if variant else None
        if eps is None and tan is None and thick is None:
            raise ValueError(f"{where} gives no value: set epsilon_r or loss_tangent"
                             + (" or thickness_mm" if variant else ""))
        if any(x.between == (upper, lower) for x in dielectrics):
            raise ValueError(f"{where} is given twice")
        dielectrics.append(SiDielectric((upper, lower), eps, tan, _si_text(e, "source", where),
                                        thickness_mm=thick))
    mask = SiSolderMask()
    if d.get("solder_mask") is not None:
        m = _si_block(d["solder_mask"], f"{owner}: solder_mask", SI_MASK_KEYS, "solder_mask")
        if m.get("epsilon_r") is None:
            raise ValueError(f"{owner}: solder_mask needs epsilon_r (the value it overrides)")
        mask = SiSolderMask(_si_number(m["epsilon_r"], f"{owner}: solder_mask epsilon_r", 1.0),
                            _si_text(m, "source", f"{owner}: solder_mask"))
    copper = SiCopper()
    if d.get("copper") is not None:
        c = _si_block(d["copper"], f"{owner}: copper",
                      SI_VARIANT_COPPER_KEYS if variant else SI_COPPER_READ_KEYS, "copper")
        thickness = _si_copper_thickness_in(c.get("thickness_mm"), f"{owner}: copper thickness_mm")
        etch = None
        if c.get("etch") is not None:
            e = _si_block(c["etch"], f"{owner}: copper etch", SI_ETCH_KEYS, "etch")
            if e.get("top_width_reduction_mm_per_mm") is None:
                raise ValueError(f"{owner}: copper etch needs top_width_reduction_mm_per_mm (k of "
                                 "W_top = W - k T; 0.7 is LordOfTheOhms' rule)")
            etch = _si_number(e["top_width_reduction_mm_per_mm"],
                              f"{owner}: copper etch top_width_reduction_mm_per_mm", 0.0)
        copper = SiCopper(*(_si_optional(c, k, f"{owner}: copper {k}", 0.0, True)
                            for k in ("resistivity_ohm_m", "tempco_per_k")),
                          _si_text(c, "source", f"{owner}: copper"),
                          etch_top_width_reduction_mm_per_mm=etch, thickness_mm=thickness)
        if (copper.resistivity_ohm_m is None and copper.tempco_per_k is None and etch is None
                and not thickness):
            raise ValueError(f"{owner}: copper gives no value: set resistivity_ohm_m, tempco_per_k"
                             + (", etch or thickness_mm" if variant else " or etch"))
    return SiMaterials(dielectrics, mask, copper)


def _si_copper_thickness_in(value: Any, where: str) -> Dict[str, float]:
    """A stackup variant's ``copper: thickness_mm: {LAYER: mm}`` (Task 3.6): copper layer names (checked
    against the board when the variant is applied) to positive thicknesses in mm; None: none."""
    if value is None:
        return {}
    if not isinstance(value, dict) or not value:
        raise ValueError(f"{where} maps copper layer names to thicknesses in mm, e.g. {{F.Cu: 0.035}}, not "
                         f"{value!r}")
    layers = [(_si_name(k, where), k) for k in value]
    if not all(name for name, _ in layers):
        raise ValueError(f"{where}: the keys are copper layer names (e.g. F.Cu), not {list(value)!r}")
    if twice := _si_repeats(layers):
        raise ValueError(f"{where} gives {', '.join(twice)} twice")
    return {name: _si_number(mm, f"{where} {name}", 0.0, True)
            for (name, _), mm in zip(layers, value.values())}


def _si_file_in(value: Any, owner: str, what: str) -> IbisFileRef:
    """``{library: NAME, sha256: HEX}``: a bare file name of the IBIS library (no folder, drive,
    '..' or '~': the project names no path) and the file's sha256."""
    d = _si_block(value, f"{owner}: {what}", SI_FILE_KEYS, what.split()[-1])
    name = d.get("library")
    problem = library_file_name_problem(name)
    if problem:
        raise ValueError(f"{owner}: {what} library {name!r} must be a bare file name in the IBIS library, "
                         f"the same on every OS: it {problem} (e.g. fpga.ibs)")
    sha = d.get("sha256")
    if not (isinstance(sha, str) and _SHA256.match(sha.strip().lower())):
        raise ValueError(f"{owner}: {what} sha256 must be the file's SHA-256, 64 hex digits, not {sha!r}")
    return IbisFileRef(name, sha.strip().lower())


def _si_model_in(d: Any, i: int) -> SiModel:
    if not isinstance(d, dict):
        raise ValueError(f"each si model must be a mapping, not {d!r}")
    owner = _si_place(d, "name", "si model", i)
    _nested_keys(d, SI_MODEL_KEYS, "model", owner)
    name = _si_name(d.get("name"), f"{owner}: name")
    if not name:
        raise ValueError(f"each si model needs a name ({owner} has none)")
    if d.get("ibis") is None:
        raise ValueError(f"{owner} needs its ibis file ({{library: NAME, sha256: HEX}}, a file of the "
                         "IBIS library)")
    ibis = _si_file_in(d["ibis"], owner, "ibis")
    package_model, pkg = "", None
    if d.get("package") is not None:
        p = _si_block(d["package"], f"{owner}: package", SI_PACKAGE_KEYS, "package")
        package_model = _si_name(p.get("model"), f"{owner}: package model")
        if not package_model:
            raise ValueError(f"{owner}: package needs its model (a [Define Package Model] name, in "
                             "the .pkg file pkg or else in the .ibs)")
        if p.get("pkg") is not None:
            pkg = _si_file_in(p["pkg"], owner, "package pkg")
    return SiModel(name, ibis, _si_name(d.get("component"), f"{owner}: component"), package_model, pkg)


def _si_pin(value: Any, owner: str) -> str:
    text = _si_name(value, f"{owner}: pin")
    head, dot, pad = text.partition(".")
    if not (head and dot and pad):
        raise ValueError(f"{owner}: pin {value!r} is not REF.PIN (e.g. U3.F8)")
    return text


def _si_end_in(d: Any, what: str, owner: str, models: Sequence[str], place: str) -> Dict[str, Any]:
    """A driver's or receiver's fields: pin, model and buffer (both or neither, the model one of
    ``models``), confirmed; the caller takes its own keys (corners, simple). Its keys are checked
    first, the end named ``place`` until its pin is known."""
    raw = d.get("pin")
    _nested_keys(d, SI_DRIVER_KEYS if what == "driver" else SI_RECEIVER_KEYS, what,
                 f"{owner}, {what} {raw.strip()}" if isinstance(raw, str) and raw.strip() else place)
    pin = _si_pin(raw, f"{owner}, {what}")
    end = f"{owner}, {what} {pin}"
    model, buffer = _si_name(d.get("model"), f"{end}: model"), _si_name(d.get("buffer"), f"{end}: buffer")
    if bool(model) != bool(buffer):
        raise ValueError(f"{end}: give model and buffer both (an si model and its IBIS buffer, e.g. "
                         "model: fpga, buffer: LVCMOS33_SLOW_12MA), or neither")
    if model and model not in models:
        raise ValueError(f"{end}: model {model} is not in si models (they are: "
                         f"{', '.join(models) or 'none'})")
    return {"pin": pin, "model": model, "buffer": buffer, "confirmed": _si_flag(d, "confirmed", end)}


def _one_driver(owner: str, given: Any) -> ValueError:
    pins = (", ".join(str(g.get("pin")) if isinstance(g, dict) else repr(g) for g in given)
            if isinstance(given, list) else repr(given))
    return ValueError(f"{owner}: one driver per channel in 0.6 (driver: {{pin, model, buffer}}; given: "
                      f"{pins}); {ONE_DRIVER_HINT}")


def _si_driver_in(d: Any, owner: str, models: Sequence[str]) -> SiDriver:
    if isinstance(d, list) and len(d) > 1:
        raise _one_driver(owner, d)
    if not isinstance(d, dict):
        raise ValueError(f"{owner}: driver is one mapping {{pin, model, buffer | simple, corners, "
                         f"confirmed}}, not {d!r}")
    fields = _si_end_in(d, "driver", owner, models, f"{owner}, driver")
    end = f"{owner}, driver {fields['pin']}"
    corners = SI_CORNERS
    if d.get("corners") is not None:
        raw = d["corners"]
        if not isinstance(raw, list):
            raise ValueError(f"{end}: corners is a list of typ, min or max, not {raw!r}")
        if not raw:
            raise ValueError(f"{end}: corners needs at least one of typ, min or max")
        bad = [str(c) for c in raw if c not in SI_CORNERS]
        if bad:
            raise ValueError(f"{end}: corners are typ, min or max, not {', '.join(bad)}")
        twice = sorted({c for c in raw if raw.count(c) > 1})
        if twice:
            raise ValueError(f"{end}: corner {', '.join(twice)} is given twice")
        corners = tuple(raw)
    if corners != SI_CORNERS and not fields["model"]:
        raise ValueError(f"{end}: corners are an IBIS model's: they need model and buffer")
    simple = None
    if d.get("simple") is not None:
        if fields["model"]:
            raise ValueError(f"{end}: an IBIS model (model, buffer) or a simple one (simple), not both")
        simple = _si_simple_driver_in(d["simple"], end)
    return SiDriver(corners=corners, simple=simple, **fields)


def _si_receiver_in(d: Any, owner: str, models: Sequence[str], i: int) -> SiReceiver:
    if not isinstance(d, dict):
        raise ValueError(f"{owner}: each receiver is a mapping {{pin, model, buffer | simple, confirmed}}, "
                         f"not {d!r}")
    fields = _si_end_in(d, "receiver", owner, models, f"{owner}, receiver #{i}")
    end = f"{owner}, receiver {fields['pin']}"
    c_in = None
    if d.get("simple") is not None:
        s = _si_block(d["simple"], f"{end}: simple", SI_SIMPLE_KEYS, "simple")
        if s.get("c_in_f") is None:
            raise ValueError(f"{end}: simple needs c_in_f (the input capacitance, F)")
        c_in = _si_number(s["c_in_f"], f"{end}: simple c_in_f", 0.0)
        if fields["model"]:
            raise ValueError(f"{end}: an IBIS model (model, buffer) or a simple one (simple), not both")
    thresholds = None if d.get("thresholds") is None else _si_thresholds_in(d["thresholds"], end)
    return SiReceiver(c_in_f=c_in, thresholds=thresholds, **fields)


def _si_parts_in(value: Any, key: str, what: str, owner: str) -> Dict[str, SiPartValue]:
    """``series_parts`` / ``shunt_parts``: part reference -> its value (:class:`SiPartValue`);
    only a shunt part has ``rail_v``."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{owner}: {key} maps a part reference to its value, e.g. {{R7: {{resistance_ohm: "
                         f"33, from_value: 33R, confirmed: true}}}}, not {value!r}")
    refs = [(_si_name(raw, f"{owner}: {key}"), raw) for raw in value]
    if twice := _si_repeats(refs):
        raise ValueError(f"{owner}: {key} gives {', '.join(twice)} twice: one entry per part")
    out: Dict[str, SiPartValue] = {}
    for (ref, raw_ref), entry in zip(refs, value.values()):
        if not ref or "." in ref:
            raise ValueError(f"{owner}: {raw_ref!r} in {key} is not a part reference (e.g. R7)")
        part = f"{owner}, {what} {ref}"
        if not isinstance(entry, dict):
            raise ValueError(f"{part} must be a mapping {{resistance_ohm | capacitance_f | inductance_h, "
                             f"from_value, confirmed}}, not {entry!r}")
        _nested_keys(entry, SI_SHUNT_PART_KEYS if key == "shunt_parts" else SI_PART_KEYS, what, part)
        values = {k: _si_number(entry[k], f"{part}: {k}", 0.0, k == "capacitance_f")
                  for k in SI_PART_VALUE_KEYS if entry.get(k) is not None}
        if len(values) > 1:
            raise ValueError(f"{part}: give at most one of {', '.join(SI_PART_VALUE_KEYS)} (the value the "
                             f"channel uses), not {', '.join(values)}")
        confirmed = _si_flag(entry, "confirmed", part)
        if confirmed and not values:
            raise ValueError(f"{part}: confirmed with no value: enter {', '.join(SI_PART_VALUE_KEYS)} (D7: "
                             "the value the channel uses), or leave it unconfirmed")
        rail = None if entry.get("rail_v") is None else _si_number(entry["rail_v"], f"{part}: rail_v")
        out[ref] = SiPartValue(_si_text(entry, "from_value", part), confirmed=confirmed, rail_v=rail,
                               **values)
    return out


def _si_reference_list(items: Any, owner: str, layer: str) -> List[SiReferenceNet]:
    where = f" on {layer}" if layer else ""
    if not isinstance(items, list):
        raise ValueError(f"{owner}: reference_nets{where} must be a list of {_REFERENCE_ENTRY}, "
                         f"not {items!r}")
    out = []
    for e in items:
        if not isinstance(e, dict):
            raise ValueError(f"{owner}: each reference net{where} is {_REFERENCE_ENTRY}, not {e!r}")
        _nested_keys(e, SI_REFERENCE_KEYS, "reference net", owner)
        net = _si_name(e.get("net"), f"{owner}: reference net{where}: net")
        if not net:
            raise ValueError(f"{owner}: a reference net{where} needs its net")
        out.append(SiReferenceNet(net, _si_flag(e, "confirmed", f"{owner}: reference net {net}")))
    if twice := _si_repeats([(r.net, e.get("net")) for r, e in zip(out, items)]):
        raise ValueError(f"{owner}: reference net {', '.join(twice)} is listed twice{where}")
    return out


def _si_references_in(value: Any, owner: str) -> ReferenceNets:
    if value is None:
        return []
    if isinstance(value, list):
        return _si_reference_list(value, owner, "")
    if isinstance(value, dict):
        layers = [(_si_name(raw, f"{owner}: reference_nets"), raw) for raw in value]
        if not all(layer for layer, _ in layers):
            raise ValueError(f"{owner}: reference_nets maps copper layer names (e.g. F.Cu) to lists, "
                             f"not {value!r}")
        if twice := _si_repeats(layers):
            raise ValueError(f"{owner}: reference_nets gives layer {', '.join(twice)} twice: one list "
                             "per layer")
        return {layer: _si_reference_list(nets, owner, layer)
                for (layer, _), nets in zip(layers, value.values())}
    raise ValueError(f"{owner}: reference_nets is a list of {_REFERENCE_ENTRY} (every copper layer) or a "
                     f"mapping of copper layer names to such lists, not {value!r}")


def _si_channel_in(d: Any, models: Sequence[str], i: int) -> SiChannel:
    if not isinstance(d, dict):
        raise ValueError(f"each si channel must be a mapping, not {d!r}")
    owner = _si_place(d, "name", "si channel", i)
    if "drivers" in d:
        raise _one_driver(owner, d["drivers"])
    _nested_keys(d, SI_CHANNEL_KEYS, "channel", owner)
    name = _si_name(d.get("name"), f"{owner}: name")
    if not name:
        raise ValueError(f"each si channel needs a name ({owner} has none)")
    raw_nets = d.get("nets")
    if raw_nets is not None and not isinstance(raw_nets, list):
        raise ValueError(f"{owner}: nets must be a list of net names, not {raw_nets!r}")
    nets = [_si_name(n, f"{owner}: nets") for n in raw_nets or []]
    if not all(nets):
        raise ValueError(f"{owner}: nets must be net names, not {raw_nets!r}")
    if twice := _si_repeats(list(zip(nets, raw_nets or []))):
        raise ValueError(f"{owner}: nets lists {', '.join(twice)} twice: each net once")
    series = _si_parts_in(d.get("series_parts"), "series_parts", "series part", owner)
    shunt = _si_parts_in(d.get("shunt_parts"), "shunt_parts", "shunt part", owner)
    both = [ref for ref in series if ref in shunt]
    if both:
        raise ValueError(f"{owner}: {', '.join(both)} listed as series and shunt part: a part is one or "
                         "the other")
    driver = None if d.get("driver") is None else _si_driver_in(d["driver"], owner, models)
    receivers = [_si_receiver_in(r, owner, models, i) for i, r in enumerate(_si_list(
        d.get("receivers"), f"{owner}: receivers", "{pin, model, buffer | simple, confirmed}"), 1)]
    pins = ([driver.pin] if driver else []) + [r.pin for r in receivers]
    twice = sorted({p for p in pins if pins.count(p) > 1})
    if twice:
        raise ValueError(f"{owner}: pin {', '.join(twice)} is on the channel more than once (one driver, "
                         "each receiver once)")
    observe = [_si_pin(p, f"{owner}, observe") for p in _si_list(d.get("observe"), f"{owner}: observe",
                                                                  "pins REF.PIN")]
    if twice := sorted({p for p in observe if observe.count(p) > 1}):
        raise ValueError(f"{owner}: observe lists {', '.join(twice)} twice: each pin once")
    stimulus = None if d.get("stimulus") is None else _si_stimulus_in(d["stimulus"], owner)
    limits = _si_limits_in(d.get("limits"), owner)
    sweep = _si_sweep_in(d.get("sweep"), owner)
    if driver is not None and driver.simple is not None and (sweep.buffers or sweep.corners):
        raise ValueError(f"{owner}: sweep corners and buffers are an IBIS model's: the simple driver "
                         "has neither (sweep series_r_ohm or c_load_f, or use model and buffer)")
    if both := [ref for ref in sweep.series_r_ohm if ref in shunt]:
        raise ValueError(f"{owner}: sweep series_r_ohm names {', '.join(both)}, a shunt part")
    return SiChannel(name, nets, series, shunt, _si_references_in(d.get("reference_nets"), owner),
                     driver, receivers, observe, stimulus, limits, sweep)


def _si_options_in(value: Any) -> SiOptions:
    owner = "si options"
    keys = [f.name for f in dataclasses.fields(SiOptions)]
    d = _si_block(value, owner, keys, "options")
    out: Dict[str, Any] = {}
    for key in keys:
        if d.get(key) is None:
            continue
        what = f"{owner}: {key}"
        if key == "copper_temp_c":      # a temperature: any finite value above absolute zero
            out[key] = _si_number(d[key], what, -273.15, True)
        elif key == "max_window_factor":    # a multiple of the starting window: never below it
            out[key] = _si_number(d[key], what, 1.0, False)
        elif key == "merge_tolerance_pct":  # 0 is allowed: no merge
            out[key] = _si_number(d[key], what, 0.0, False)
        elif key == "quick_error_pct":
            x = _si_number(d[key], what, 0.0, True)
            if x > QUICK_ERROR_MAX_PCT:
                raise ValueError(f"{what} is {x:g}: a target above the usual ±{QUICK_ERROR_MAX_PCT:g} % "
                                 "controlled-impedance fabrication tolerance says nothing about the line; "
                                 f"use a value in (0, {QUICK_ERROR_MAX_PCT:g}], e.g. 5 (the default)")
            out[key] = x
        elif key == "target_pct":
            x = _si_number(d[key], what, 0.0, True)
            if x not in TARGET_CHOICES_PCT:
                raise ValueError(f"{what} is {x:g}: the accuracy target is one of "
                                 f"{', '.join(f'{t:g}' for t in TARGET_CHOICES_PCT)} % (the 2 and 1 % "
                                 "targets are not built yet)")
            out[key] = x
        elif key == "timestep_factor":
            x = _si_number(d[key], what, 0.0, True)
            if x > 1.0:
                raise ValueError(f"{what} is {x:g}: it multiplies the start step, so it is at most 1 (a "
                                 "user can only tighten the step); use a value in (0, 1], e.g. 0.5")
            out[key] = x
        else:
            out[key] = _si_number(d[key], what, 0.0, True)
    return SiOptions(**out)


def _si_int(value: Any, what: str, low: int, high: Optional[int] = None) -> int:
    """A whole number (not true/false, not 2.0) from ``low`` to ``high``."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} must be a whole number, not {value!r}")
    if value < low or (high is not None and value > high):
        span = f"from {low} to {high}" if high is not None else f"at least {low}"
        raise ValueError(f"{what} must be {span}, not {value!r}")
    return value


def _si_numbers(value: Any, what: str, low: float, above: bool, owner: str) -> List[float]:
    """A non-empty list of distinct finite numbers (each at least ``low``, above it with ``above``)."""
    if not isinstance(value, list) or not value:
        raise ValueError(f"{owner}: {what} must be a non-empty list of numbers, not {value!r}")
    out = [_si_number(x, f"{owner}: {what}", low, above) for x in value]
    if len(set(out)) != len(out):
        raise ValueError(f"{owner}: {what} lists a value twice: {value!r}")
    return out


def _si_simple_driver_in(value: Any, end: str) -> SiSimpleDriver:
    owner = f"{end}: simple"
    d = _si_block(value, owner, SI_SIMPLE_DRIVER_KEYS, "simple")
    missing = [k for k in ("r_out_ohm", "v_high_v", "edge_10_90_s") if d.get(k) is None]
    if missing:
        raise ValueError(f"{owner} needs {', '.join(missing)} (a linear driver: r_out_ohm, v_high_v, "
                         "edge_10_90_s, optionally v_low_v and c_comp_f)")
    r_out = _si_number(d["r_out_ohm"], f"{owner} r_out_ohm", 0.0, True)
    edge = _si_number(d["edge_10_90_s"], f"{owner} edge_10_90_s", 0.0, True)
    high = _si_number(d["v_high_v"], f"{owner} v_high_v")
    low = 0.0 if d.get("v_low_v") is None else _si_number(d["v_low_v"], f"{owner} v_low_v")
    if not high > low:
        raise ValueError(f"{owner}: v_high_v ({high:g}) must be above v_low_v ({low:g})")
    c_comp = 0.0 if d.get("c_comp_f") is None else _si_number(d["c_comp_f"], f"{owner} c_comp_f", 0.0)
    return SiSimpleDriver(r_out, high, edge, low, c_comp)


def check_si_thresholds(value: Any, end: str = "") -> SiThresholds:
    """A receiver's thresholds checked by the ONE rule (Step C fix wave I1): a preset name of
    :data:`SI_THRESHOLD_PRESETS`, a mapping ``{vinl_v, vinh_v}`` (any finite volts, vinl_v below
    vinh_v: a negative level is a level), or an :class:`SiThresholds` (one or the other, never
    both: the file holds one). Project load and save and the engine's resolver
    (``engine.si.ibis.simple.thresholds``) call it. ``end`` names the place in messages. Raises
    ValueError (the loader reports it as a ProjectError)."""
    if isinstance(value, SiThresholds):
        owner = f"{end}: thresholds" if end else "thresholds"
        values = [k for k in SI_THRESHOLD_KEYS if getattr(value, k) is not None]
        if value.preset and values:
            raise ValueError(f"{owner} give a preset ({value.preset}) and values ({', '.join(values)}): "
                             "the file holds one or the other; keep one")
        value = value.preset if value.preset else {k: getattr(value, k) for k in SI_THRESHOLD_KEYS}
    return _si_thresholds_in(value, end)


def _si_thresholds_in(value: Any, end: str) -> SiThresholds:
    owner = f"{end}: thresholds" if end else "thresholds"
    if isinstance(value, str):
        name = value.strip()
        if name not in SI_THRESHOLD_PRESETS:
            raise ValueError(f"{owner}: unknown preset {value!r} (the presets: "
                             f"{', '.join(SI_THRESHOLD_PRESETS)}; or give {{vinl_v, vinh_v}})")
        return SiThresholds(preset=name)
    if not isinstance(value, dict):
        raise ValueError(f"{owner} is a preset name ({', '.join(SI_THRESHOLD_PRESETS)}) or "
                         f"{{vinl_v, vinh_v}}, not {value!r}")
    _nested_keys(value, SI_THRESHOLD_KEYS, "thresholds", end or "receiver")
    if value.get("vinl_v") is None or value.get("vinh_v") is None:
        raise ValueError(f"{owner} needs vinl_v and vinh_v (V), or a preset name")
    vinl = _si_number(value["vinl_v"], f"{owner} vinl_v")
    vinh = _si_number(value["vinh_v"], f"{owner} vinh_v")
    if not vinl < vinh:
        raise ValueError(f"{owner}: vinl_v ({vinl:g}) must be below vinh_v ({vinh:g})")
    return SiThresholds(vinl_v=vinl, vinh_v=vinh)


def _si_limits_in(value: Any, owner: str) -> SiLimits:
    d = _si_block(value, f"{owner}: limits", SI_LIMIT_KEYS + SI_Z0_LIMIT_KEYS, "limits")
    out: Dict[str, float] = {}
    for key in SI_LIMIT_KEYS:
        if d.get(key) is not None:
            out[key] = _si_number(d[key], f"{owner}: limits {key}", 0.0, key in _SI_LIMITS_ABOVE_ZERO)
    for key in SI_Z0_LIMIT_KEYS:
        if d.get(key) is not None:
            out[key] = _si_number(d[key], f"{owner}: limits {key}", 0.0, True)
    if "delay_min_s" in out and "delay_max_s" in out and out["delay_min_s"] > out["delay_max_s"]:
        raise ValueError(f"{owner}: limits delay_min_s ({out['delay_min_s']:g}) is above delay_max_s "
                         f"({out['delay_max_s']:g})")
    if "z0_min_ohm" in out and "z0_max_ohm" in out and out["z0_min_ohm"] >= out["z0_max_ohm"]:
        raise ValueError(f"{owner}: limits z0_max_ohm ({out['z0_max_ohm']:g}) must be above z0_min_ohm "
                         f"({out['z0_min_ohm']:g})")
    return SiLimits(**out)


def check_si_stimulus(value: Any, owner: str = "") -> SiStimulus:
    """The ONE stimulus schema (Step C fix wave I1; ruling: the project keys are the source of
    truth): a stimulus as the project file writes it (a mapping of its kind's keys,
    :data:`SI_STIMULUS_KINDS`) or an :class:`SiStimulus`, checked and returned as an SiStimulus.
    Project load, save and the engine's build (``engine.si.stimulus.build_stimulus``) call it, so
    the three refuse the same. An SiStimulus is checked as it would be written: a field of another
    kind away from its default is refused (the file could not hold it, so saving would lose it).
    The build's bounds that need no edge time are here: a sequence of 2 or more bits with a
    transition, a prbs of 2 or more bits, at most :data:`SI_MAX_BITS` bits and
    :data:`SI_MAX_EDGES` edges, a pwl that changes level and never in zero time. What needs the
    driver's edge (ramps that overlap, a stop before the last ramp ends) is the build's. Defaults
    as the file omits them: delay_s 0, duty 0.5, seed 1. ``owner`` names the place in messages
    ("si channel C"). Raises ValueError (the loader reports it as a ProjectError)."""
    if isinstance(value, SiStimulus):
        value = _si_stimulus_as_written(value, owner)
    return _si_stimulus_in(value, owner)


def _si_stimulus_as_written(st: SiStimulus, owner: str) -> Dict[str, Any]:
    """An SiStimulus as the file would hold it, refusing a field of another kind away from its
    default (written, it would be lost)."""
    where = f"{owner}: stimulus" if owner else "stimulus"
    if not isinstance(st.kind, str) or st.kind not in SI_STIMULUS_KINDS:
        raise ValueError(f"{where}: kind must be one of {', '.join(SI_STIMULUS_KINDS)}, not {st.kind!r}")
    defaults = SiStimulus(st.kind)
    own = _SI_STIMULUS_ATTRS[st.kind]
    for f in dataclasses.fields(SiStimulus):
        if f.name == "kind" or f.name in own:
            continue
        if getattr(st, f.name) != getattr(defaults, f.name):
            raise ValueError(f"{where} {st.kind}: {f.name} ({getattr(st, f.name)!r}) is not a {st.kind} "
                             f"stimulus key (its keys: {', '.join(SI_STIMULUS_KINDS[st.kind])}); the file "
                             f"could not hold it: leave it at its default ({getattr(defaults, f.name)!r})")
    return _si_stimulus_out(st)


def _si_stimulus_in(value: Any, owner: str) -> SiStimulus:
    where = f"{owner}: stimulus" if owner else "stimulus"
    if not isinstance(value, dict):
        raise ValueError(f"{where} is a mapping {{kind, ...}} (kinds: {', '.join(SI_STIMULUS_KINDS)}), "
                         f"not {value!r}")
    kind = value.get("kind")
    if not isinstance(kind, str) or kind not in SI_STIMULUS_KINDS:
        raise ValueError(f"{where}: kind must be one of {', '.join(SI_STIMULUS_KINDS)}, not {kind!r}")
    keys = SI_STIMULUS_KINDS[kind]
    _nested_keys(value, ("kind", *keys), f"{kind} stimulus", owner or "stimulus")
    where = f"{where} {kind}"
    need = {"step": ("stop_s",), "pulse": ("width_s",), "clock": ("frequency_hz", "periods"),
            "sequence": ("bits", "ui_s"), "pwl": ("times_s", "values_fraction", "stop_s"),
            "prbs": ("order", "bits", "ui_s")}[kind]
    if missing := [k for k in need if value.get(k) is None]:
        raise ValueError(f"{where} needs {', '.join(missing)} (its keys: {', '.join(keys)})")
    out: Dict[str, Any] = {"kind": kind}
    for key in ("delay_s", "stop_s", "width_s", "frequency_hz", "ui_s"):
        if key in keys and value.get(key) is not None:
            out[key] = _si_number(value[key], f"{where}: {key}", 0.0, key != "delay_s")
    if "duty" in keys and value.get("duty") is not None:
        duty = _si_number(value["duty"], f"{where}: duty")
        if not 0.0 < duty < 1.0:
            raise ValueError(f"{where}: duty must be between 0 and 1 (exclusive), not {value['duty']!r}")
        out["duty"] = duty
    if "periods" in keys:
        out["periods"] = _si_int(value["periods"], f"{where}: periods", 1)
        if 2 * out["periods"] > SI_MAX_EDGES:
            raise ValueError(f"{where}: {out['periods']} periods are {2 * out['periods']} edges, more than "
                             f"the {SI_MAX_EDGES} edges a stimulus may have (bounded work)")
    if kind == "sequence":
        bits = value["bits"]
        if isinstance(bits, list) and bits and all(b in (0, 1) and not isinstance(b, bool) for b in bits):
            bits = "".join(str(b) for b in bits)
        if not isinstance(bits, str) or not bits or set(bits) - {"0", "1"}:
            raise ValueError(f"{where}: bits is a string of 0 and 1 (quote it: '0110', as YAML reads "
                             f"an unquoted 0110 as a number), not {bits!r}")
        if len(bits) > SI_MAX_BITS:
            raise ValueError(f"{where}: bits has {len(bits)} bits, more than the {SI_MAX_BITS} a sequence "
                             "may have (bounded work)")
        if len(bits) < 2:
            raise ValueError(f"{where}: bits needs at least 2 bits (an edge sits between two), not {bits!r}")
        toggles = sum(a != b for a, b in zip(bits, bits[1:]))
        if not toggles:
            raise ValueError(f"{where}: bits has no transition (nothing to simulate), not {bits!r}")
        if toggles > SI_MAX_EDGES:
            raise ValueError(f"{where}: bits has {toggles} transitions, more than the {SI_MAX_EDGES} edges a "
                             "stimulus may have (bounded work)")
        out["bits"] = bits
    if kind == "prbs":
        order = _si_int(value["order"], f"{where}: order", 1)
        if order not in SI_PRBS_ORDERS:
            raise ValueError(f"{where}: order must be one of {', '.join(map(str, SI_PRBS_ORDERS))}, "
                             f"not {value['order']!r}")
        seed = 1 if value.get("seed") is None else _si_int(value["seed"], f"{where}: seed", 0)
        if not 1 <= seed < 2 ** order:
            raise ValueError(f"{where}: seed must be from 1 to {2 ** order - 1} (0 locks the "
                             f"register at all zeros), not {value['seed']!r}")
        count = _si_int(value["bits"], f"{where}: bits", 2)
        if count > SI_MAX_EDGES + 1:
            # n bits have at most n - 1 transitions; how many a PRBS has is known only once it is
            # generated, so the edge bound is kept by bounding the length (declared)
            raise ValueError(f"{where}: bits ({count}) is more than the {SI_MAX_EDGES + 1} bits a prbs may "
                             f"have: at most {SI_MAX_EDGES} edges (bounded work)")
        out.update(order=order, seed=seed, bit_count=count)
    if kind == "pwl":
        times = value["times_s"]
        levels = value["values_fraction"]
        if not (isinstance(times, list) and isinstance(levels, list) and len(times) == len(levels)
                and len(times) >= 2):
            raise ValueError(f"{where}: times_s and values_fraction are lists of the same length, at "
                             "least 2 points")
        t = [_si_number(x, f"{where}: times_s", 0.0) for x in times]
        v = [_si_number(x, f"{where}: values_fraction", 0.0) for x in levels]
        if any(x > 1.0 for x in v):
            raise ValueError(f"{where}: values_fraction are fractions of the swing, 0 to 1, not {levels!r}")
        for k, (a, b) in enumerate(zip(t, t[1:])):
            if b <= a and b == a and v[k] != v[k + 1]:
                raise ValueError(
                    f"{where}: times_s must increase strictly: the level changes from {v[k]:g} to "
                    f"{v[k + 1]:g} at {a:g} s in zero time (an ideal step, refused: through a line it "
                    "gives an artefact of the size of the swing); give the change a rise time, its "
                    "end at a later time")
            if b <= a:
                raise ValueError(f"{where}: times_s must increase strictly, not {times!r}")
        if all(x == v[0] for x in v):
            raise ValueError(f"{where}: values_fraction never change (nothing to simulate), not {levels!r}")
        if out["stop_s"] < t[-1]:
            raise ValueError(f"{where}: stop_s ({out['stop_s']:g}) is before the last time ({t[-1]:g})")
        out.update(times_s=t, values_fraction=v)
    if "stop_s" in out and out["stop_s"] <= out.get("delay_s", 0.0):
        raise ValueError(f"{where}: stop_s ({out['stop_s']:g}) must be after delay_s "
                         f"({out.get('delay_s', 0.0):g})")
    return SiStimulus(**out)


def _si_sweep_in(value: Any, owner: str) -> SiSweep:
    where = f"{owner}: sweep"
    d = _si_block(value, where, SI_SWEEP_KEYS, "sweep")
    corners = None
    if d.get("corners") is not None:
        raw = d["corners"]
        if not isinstance(raw, list) or not raw or any(c not in SI_CORNERS for c in raw):
            raise ValueError(f"{where}: corners is a non-empty list of typ, min or max, not {raw!r}")
        if len(set(raw)) != len(raw):
            raise ValueError(f"{where}: corners lists a corner twice")
        corners = tuple(raw)
    series: Dict[str, List[float]] = {}
    if d.get("series_r_ohm") is not None:
        raw = d["series_r_ohm"]
        if not isinstance(raw, dict) or not raw:
            raise ValueError(f"{where}: series_r_ohm maps a part reference to its list of values, e.g. "
                             f"{{R7: [0, 22, 33]}}, not {raw!r}")
        refs = [(_si_name(k, f"{where}: series_r_ohm"), k) for k in raw]
        if twice := _si_repeats(refs):
            raise ValueError(f"{where}: series_r_ohm gives {', '.join(twice)} twice")
        for (ref, _), values in zip(refs, raw.values()):
            if not ref or "." in ref:
                raise ValueError(f"{where}: {ref!r} in series_r_ohm is not a part reference (e.g. R7)")
            series[ref] = _si_numbers(values, f"series_r_ohm {ref}", 0.0, False, where)
    buffers: List[str] = []
    if d.get("buffers") is not None:
        raw = d["buffers"]
        if not isinstance(raw, list) or not raw:
            raise ValueError(f"{where}: buffers is a non-empty list of IBIS buffer names, not {raw!r}")
        buffers = [_si_name(b, f"{where}: buffers") for b in raw]
        if not all(buffers):
            raise ValueError(f"{where}: buffers are IBIS buffer names, not {raw!r}")
        if twice := _si_repeats(list(zip(buffers, raw))):
            raise ValueError(f"{where}: buffers lists {', '.join(twice)} twice")
    c_load = [] if d.get("c_load_f") is None else _si_numbers(d["c_load_f"], "c_load_f", 0.0, False, where)
    return SiSweep(corners, series, buffers, c_load)


def _si_variants_in(value: Any) -> List[SiStackupVariant]:
    out: List[SiStackupVariant] = []
    raws = _si_list(value, "si stackup_variants", "{name, dielectrics, solder_mask, copper}")
    for i, d in enumerate(raws, 1):
        if not isinstance(d, dict):
            raise ValueError(f"each si stackup variant must be a mapping, not {d!r}")
        owner = _si_place(d, "name", "si stackup variant", i)
        _nested_keys(d, SI_VARIANT_KEYS, "stackup variant", owner)
        name = _si_name(d.get("name"), f"{owner}: name")
        if not name:
            raise ValueError(f"each si stackup variant needs a name ({owner} has none)")
        materials = _si_materials_in({k: d[k] for k in SI_MATERIAL_KEYS if k in d}, owner, variant=True)
        if materials == SiMaterials():
            raise ValueError(f"{owner} overrides nothing: give dielectrics, solder_mask or copper")
        out.append(SiStackupVariant(name, materials))
    if twice := _si_repeats([(v.name, r["name"]) for v, r in zip(out, raws)]):
        raise ValueError(f"si stackup variant names must be unique: {', '.join(twice)}")
    return out


def _si_pair_limits_in(value: Any, owner: str) -> SiPairLimits:
    d = _si_block(value, f"{owner}: limits", SI_PAIR_LIMIT_KEYS, "limits")
    out = {key: _si_number(d[key], f"{owner}: limits {key}", 0.0, True)
           for key in SI_PAIR_LIMIT_KEYS if d.get(key) is not None}
    for z in ("zdiff", "zcm"):
        low, high = out.get(f"{z}_min_ohm"), out.get(f"{z}_max_ohm")
        if low is not None and high is not None and low >= high:
            raise ValueError(f"{owner}: limits {z}_max_ohm ({high:g}) must be above {z}_min_ohm "
                             f"({low:g})")
    return SiPairLimits(**out)


def _si_reference_names(c: SiChannel) -> Dict[str, set]:
    """A channel's reference nets by layer ("" for one list on every layer), confirmed or not."""
    refs = c.reference_nets if isinstance(c.reference_nets, dict) else {"": c.reference_nets}
    return {layer: {r.net for r in items} for layer, items in refs.items() if items}


def _si_pair_in(d: Any, channels: Dict[str, SiChannel], i: int) -> SiPair:
    if not isinstance(d, dict):
        raise ValueError(f"each si pair must be a mapping, not {d!r}")
    owner = _si_place(d, "name", "si pair", i)
    _nested_keys(d, SI_PAIR_KEYS, "pair", owner)
    name = _si_name(d.get("name"), f"{owner}: name")
    if not name:
        raise ValueError(f"each si pair needs a name ({owner} has none)")
    if name in channels:
        raise ValueError(f"{owner}: name {name} is a channel's name: a pair needs its own (a victim "
                         "or an aggressor is named by it)")
    ends = {}
    for key in ("p", "n"):
        ends[key] = _si_name(d.get(key), f"{owner}: {key}")
        if ends[key] not in channels:
            raise ValueError(f"{owner}: {key} must name a channel of si channels, not {ends[key]!r} "
                             f"(they are: {', '.join(channels) or 'none'})")
    p, n = ends["p"], ends["n"]
    if p == n:
        raise ValueError(f"{owner}: p and n are both {p}: a pair is two channels")
    if _si_reference_names(channels[p]) != _si_reference_names(channels[n]):
        raise ValueError(f"{owner}: the channels {p} and {n} have different reference_nets: give both "
                         "the same")
    across = _si_parts_in(d.get("across_parts"), "across_parts", "part across the pair", owner)
    for channel in (channels[p], channels[n]):
        if both := [ref for ref in across if ref in channel.series_parts or ref in channel.shunt_parts]:
            raise ValueError(f"{owner}: {', '.join(both)} is in across_parts and also a part of channel "
                             f"{channel.name}: list it once")
    return SiPair(name, p, n, _si_flag(d, "confirmed", owner), across,
                  _si_pair_limits_in(d.get("limits"), owner))


def _si_aggressor_in(d: Any, owner: str, ends: Mapping[str, Tuple[str, ...]]) -> SiAggressor:
    if not isinstance(d, dict):
        raise ValueError(f"{owner}: each of aggressors is a mapping {{channel, direction, delay_s}}, "
                         f"not {d!r}")
    _nested_keys(d, SI_AGGRESSOR_KEYS, "aggressor", owner)
    channel = _si_name(d.get("channel"), f"{owner}: aggressor channel")
    if channel not in ends:
        raise ValueError(f"{owner}: an aggressor's channel must name a channel or a pair, not "
                         f"{channel!r}")
    direction = d.get("direction")
    if direction not in SI_DIRECTIONS:
        raise ValueError(f"{owner}: aggressor {channel}: direction is rise or fall, not {direction!r}")
    delay = _si_optional(d, "delay_s", f"{owner}: aggressor {channel}: delay_s", 0.0, False)
    return SiAggressor(channel, direction, 0.0 if delay is None else delay)


def _si_crosstalk_in(d: Any, channels: Dict[str, SiChannel], pairs: Sequence[SiPair],
                     i: int) -> SiCrosstalk:
    if not isinstance(d, dict):
        raise ValueError(f"each si crosstalk group must be a mapping, not {d!r}")
    owner = _si_place(d, "name", "si crosstalk", i)
    _nested_keys(d, SI_CROSSTALK_KEYS, "crosstalk", owner)
    name = _si_name(d.get("name"), f"{owner}: name")
    if not name:
        raise ValueError(f"each si crosstalk group needs a name ({owner} has none)")
    # What each name a victim or an aggressor may take stands for: its channels.
    ends = {c: (c,) for c in channels} | {p.name: (p.p, p.n) for p in pairs}
    victim = _si_name(d.get("victim"), f"{owner}: victim")
    if victim not in ends:
        raise ValueError(f"{owner}: victim must name a channel or a pair, not {victim!r}")

    aggressors: Union[str, List[SiAggressor]] = "auto"
    raw = d.get("aggressors")
    if raw is not None and raw != "auto":
        if not isinstance(raw, list) or not raw:
            raise ValueError(f"{owner}: aggressors is auto or a non-empty list of {{channel, direction, "
                             f"delay_s}}, not {raw!r}")
        aggressors = [_si_aggressor_in(a, owner, ends) for a in raw]
    listed: Dict[str, str] = {}                 # channel -> the aggressor entry it came in with
    for a in aggressors if isinstance(aggressors, list) else []:
        for channel in ends[a.channel]:
            if channel in ends[victim]:
                raise ValueError(f"{owner}: aggressors: {a.channel} holds {channel}, part of the victim "
                                 f"{victim}: a line is not its own aggressor")
            if channel in listed:
                raise ValueError(f"{owner}: aggressors list {channel} twice ({listed[channel]} and "
                                 f"{a.channel})")
            listed[channel] = a.channel

    count = d.get("max_aggressors")
    count = 4 if count is None else count
    if type(count) is not int or not 1 <= count <= SI_MAX_AGGRESSORS:
        raise ValueError(f"{owner}: max_aggressors is a whole number from 1 to {SI_MAX_AGGRESSORS}, "
                         f"not {count!r}")

    states = d.get("victim_states")
    if states is None:
        states = list(SI_VICTIM_STATES)
    if (not isinstance(states, list) or not states or any(x not in SI_VICTIM_STATES for x in states)
            or len(set(states)) != len(states)):
        raise ValueError(f"{owner}: victim_states is a list of low, high or both, not {states!r}")

    raw_quiet = _si_list(d.get("quiet_nets"), f"{owner}: quiet_nets", "net names")
    quiet = [_si_name(net, f"{owner}: quiet_nets") for net in raw_quiet]
    if not all(quiet):
        raise ValueError(f"{owner}: quiet_nets must be net names, not {raw_quiet!r}")
    if twice := _si_repeats(list(zip(quiet, raw_quiet))):
        raise ValueError(f"{owner}: quiet_nets lists {', '.join(twice)} twice")
    for channel, entry in listed.items():
        # A channel with no nets of its own is taken from the board later: here, its name.
        if both := [net for net in quiet if net in (channels[channel].nets or [channel])]:
            raise ValueError(f"{owner}: quiet_nets: {', '.join(both)} is a net of the aggressor "
                             f"{entry}: a net is quiet or an aggressor, not both")

    other = None
    if d.get("other_nets") is not None:
        o = _si_block(d["other_nets"], f"{owner}: other_nets", SI_OTHER_NETS_KEYS, "other_nets")
        if o.get("swing_v") is None or o.get("edge_10_90_s") is None:
            raise ValueError(f"{owner}: other_nets needs swing_v and edge_10_90_s")
        other = SiOtherNets(*(_si_number(o[k], f"{owner}: other_nets {k}", 0.0, True)
                              for k in ("swing_v", "edge_10_90_s")),
                            _si_flag(o, "confirmed", f"{owner}: other_nets"))
    limits = _si_block(d.get("limits"), f"{owner}: limits", SI_CROSSTALK_LIMIT_KEYS, "limits")
    noise = _si_optional(limits, "noise_peak_v", f"{owner}: limits noise_peak_v", 0.0, True)
    return SiCrosstalk(name, victim, aggressors, count, tuple(states), quiet, other,
                       SiCrosstalkLimits(noise))


def _si_in(value: Any) -> SiProject:
    """The ``si:`` block of a project file, its form checked; no file is read (the IBIS
    library's files are found by :func:`coppernicus.ibis_library.resolve_si_models`, before any SI use)."""
    if value is None:
        return SiProject()
    if not isinstance(value, dict):
        raise ValueError(f"si must be a mapping ({', '.join(SI_KEYS)}), not {value!r}")
    _nested_keys(value, SI_KEYS, "si", "si")
    materials = _si_materials_in(value.get("materials"))
    models_raw = _si_list(value.get("models"), "si models", "{name, ibis, component, package}")
    models = [_si_model_in(m, i) for i, m in enumerate(models_raw, 1)]
    channels_raw = _si_list(value.get("channels"), "si channels", "channels")
    names = [m.name for m in models]
    channels = [_si_channel_in(c, names, i) for i, c in enumerate(channels_raw, 1)]
    for what, items, raws in (("model", models, models_raw), ("channel", channels, channels_raw)):
        if twice := _si_repeats([(x.name, raw["name"]) for x, raw in zip(items, raws)]):
            raise ValueError(f"si {what} names must be unique: {', '.join(twice)}")
    by_name = {c.name: c for c in channels}
    pairs_raw = _si_list(value.get("pairs"), "si pairs", "{name, p, n, confirmed, across_parts, limits}")
    pairs = [_si_pair_in(p, by_name, i) for i, p in enumerate(pairs_raw, 1)]
    groups_raw = _si_list(value.get("crosstalk"), "si crosstalk", "{name, victim, aggressors, ...}")
    groups = [_si_crosstalk_in(g, by_name, pairs, i) for i, g in enumerate(groups_raw, 1)]
    for what, items, raws in (("pair", pairs, pairs_raw), ("crosstalk", groups, groups_raw)):
        if twice := _si_repeats([(x.name, raw["name"]) for x, raw in zip(items, raws)]):
            raise ValueError(f"si {what} names must be unique: {', '.join(twice)}")
    variants = _si_variants_in(value.get("stackup_variants"))
    return SiProject(materials, models, channels, _si_options_in(value.get("options")), variants,
                     pairs, groups)


def _si_file_out(ref: IbisFileRef) -> Dict[str, Any]:
    return {"library": ref.library, "sha256": ref.sha256}


def _si_set(pairs) -> Dict[str, Any]:
    """The (key, value) pairs whose value is set (not None, not ""); 0 and 0.0 are values."""
    return {k: v for k, v in pairs if v is not None and v != ""}


def _si_part_out(p: SiPartValue) -> Dict[str, Any]:
    d = _si_set((k, getattr(p, k)) for k in SI_PART_VALUE_KEYS)
    d.update(_si_set([("from_value", p.from_value)]))
    if p.rail_v is not None:
        d["rail_v"] = p.rail_v
    if p.confirmed:
        d["confirmed"] = True
    return d


def _si_references_out(refs: ReferenceNets):
    def one(r: SiReferenceNet) -> Dict[str, Any]:
        return {"net": r.net, "confirmed": True} if r.confirmed else {"net": r.net}
    if isinstance(refs, dict):
        return {layer: [one(r) for r in items] for layer, items in refs.items()}
    return [one(r) for r in refs]


def _si_channel_out(c: SiChannel) -> Dict[str, Any]:
    d: Dict[str, Any] = {"name": c.name}
    if c.nets:
        d["nets"] = list(c.nets)
    for key in ("series_parts", "shunt_parts"):
        if getattr(c, key):
            d[key] = {ref: _si_part_out(p) for ref, p in getattr(c, key).items()}
    if c.reference_nets:
        d["reference_nets"] = _si_references_out(c.reference_nets)
    if c.driver is not None:
        dr = c.driver
        d["driver"] = {"pin": dr.pin, **_si_set([("model", dr.model), ("buffer", dr.buffer)])}
        if tuple(dr.corners) != SI_CORNERS:
            d["driver"]["corners"] = list(dr.corners)
        if dr.simple is not None:
            sd = dr.simple
            d["driver"]["simple"] = {"r_out_ohm": sd.r_out_ohm, "v_high_v": sd.v_high_v,
                                     **({"v_low_v": sd.v_low_v} if sd.v_low_v != 0.0 else {}),
                                     "edge_10_90_s": sd.edge_10_90_s,
                                     **({"c_comp_f": sd.c_comp_f} if sd.c_comp_f != 0.0 else {})}
        if dr.confirmed:
            d["driver"]["confirmed"] = True
    if c.receivers:
        d["receivers"] = []
        for r in c.receivers:
            rd = {"pin": r.pin, **_si_set([("model", r.model), ("buffer", r.buffer)])}
            if r.c_in_f is not None:
                rd["simple"] = {"c_in_f": r.c_in_f}
            if r.thresholds is not None:
                t = r.thresholds
                rd["thresholds"] = (t.preset if t.preset else {"vinl_v": t.vinl_v, "vinh_v": t.vinh_v})
            if r.confirmed:
                rd["confirmed"] = True
            d["receivers"].append(rd)
    if c.observe:
        d["observe"] = list(c.observe)
    if c.stimulus is not None:
        d["stimulus"] = _si_stimulus_out(c.stimulus)
    if limits := _si_set((k, getattr(c.limits, k)) for k in SI_LIMIT_KEYS + SI_Z0_LIMIT_KEYS):
        d["limits"] = limits
    if not c.sweep.is_empty():
        w = c.sweep
        d["sweep"] = {**({"corners": list(w.corners)} if w.corners is not None else {}),
                      **({"series_r_ohm": {ref: list(v) for ref, v in w.series_r_ohm.items()}}
                         if w.series_r_ohm else {}),
                      **({"buffers": list(w.buffers)} if w.buffers else {}),
                      **({"c_load_f": list(w.c_load_f)} if w.c_load_f else {})}
    return d


def _si_pair_out(p: SiPair) -> Dict[str, Any]:
    d: Dict[str, Any] = {"name": p.name, "p": p.p, "n": p.n}
    if p.confirmed:
        d["confirmed"] = True
    if p.across_parts:
        d["across_parts"] = {ref: _si_part_out(part) for ref, part in p.across_parts.items()}
    if limits := _si_set((k, getattr(p.limits, k)) for k in SI_PAIR_LIMIT_KEYS):
        d["limits"] = limits
    return d


def _si_crosstalk_out(g: SiCrosstalk) -> Dict[str, Any]:
    d: Dict[str, Any] = {"name": g.name, "victim": g.victim}
    if g.aggressors != "auto":              # an empty list is written, so the loader refuses it
        d["aggressors"] = [{"channel": a.channel, "direction": a.direction,
                            **({"delay_s": a.delay_s} if a.delay_s != 0.0 else {})}
                           for a in g.aggressors]
    if g.max_aggressors != 4:
        d["max_aggressors"] = g.max_aggressors
    if tuple(g.victim_states) != SI_VICTIM_STATES:
        d["victim_states"] = list(g.victim_states)
    if g.quiet_nets:
        d["quiet_nets"] = list(g.quiet_nets)
    if g.other_nets is not None:
        o = g.other_nets
        d["other_nets"] = {"swing_v": o.swing_v, "edge_10_90_s": o.edge_10_90_s,
                           **({"confirmed": True} if o.confirmed else {})}
    if g.limits.noise_peak_v is not None:
        d["limits"] = {"noise_peak_v": g.limits.noise_peak_v}
    return d


def _si_stimulus_out(st: SiStimulus) -> Dict[str, Any]:
    """A stimulus as written: its kind's keys, ``delay_s`` / ``duty`` / ``seed`` only when away
    from their defaults, the prbs's length under ``bits``."""
    defaults = SiStimulus(st.kind)
    out: Dict[str, Any] = {"kind": st.kind}
    for key in SI_STIMULUS_KINDS[st.kind]:
        attr = "bit_count" if (key == "bits" and st.kind == "prbs") else key
        value = getattr(st, attr)
        if value is None or value == getattr(defaults, attr) and key in ("delay_s", "duty", "seed"):
            continue
        out[key] = list(value) if isinstance(value, list) else value
    return out


def _si_materials_out(m: SiMaterials) -> Dict[str, Any]:
    materials: Dict[str, Any] = {}
    if m.dielectrics:
        keys = [k for k in SI_VARIANT_DIELECTRIC_KEYS if k != "between"]    # thickness_mm: a variant's
        materials["dielectrics"] = [{"between": list(e.between), **_si_set((k, getattr(e, k)) for k in keys)}
                                    for e in m.dielectrics]
    if mask := _si_set((k, getattr(m.solder_mask, k)) for k in SI_MASK_KEYS):
        materials["solder_mask"] = mask
    copper = _si_set((k, getattr(m.copper, k)) for k in SI_COPPER_KEYS)
    if m.copper.etch_top_width_reduction_mm_per_mm is not None:
        copper["etch"] = {"top_width_reduction_mm_per_mm": m.copper.etch_top_width_reduction_mm_per_mm}
    if m.copper.thickness_mm:                                             # a stackup variant's (Task 3.6)
        copper["thickness_mm"] = dict(m.copper.thickness_mm)
    if copper:
        materials["copper"] = copper
    return materials


def _si_out(si: SiProject) -> Dict[str, Any]:
    """The ``si:`` block as written: each part, and each key, only when set or away from its
    default (empty at the defaults, and then not written)."""
    out: Dict[str, Any] = {}
    if materials := _si_materials_out(si.materials):
        out["materials"] = materials
    if si.models:
        out["models"] = []
        for model in si.models:
            md: Dict[str, Any] = {"name": model.name, "ibis": _si_file_out(model.ibis),
                                  **_si_set([("component", model.component)])}
            if model.package_model or model.package_pkg is not None:
                md["package"] = {**({"pkg": _si_file_out(model.package_pkg)} if model.package_pkg else {}),
                                 **_si_set([("model", model.package_model)])}
            out["models"].append(md)
    if si.channels:
        out["channels"] = [_si_channel_out(c) for c in si.channels]
    if si.pairs:
        out["pairs"] = [_si_pair_out(p) for p in si.pairs]
    if si.crosstalk:
        out["crosstalk"] = [_si_crosstalk_out(g) for g in si.crosstalk]
    if si.stackup_variants:
        out["stackup_variants"] = [{"name": v.name, **_si_materials_out(v.materials)}
                                   for v in si.stackup_variants]
    default = SiOptions()
    if options := {k: v for k, v in vars(si.options).items() if v != getattr(default, k)}:
        out["options"] = options
    return out


@dataclass
class Project:
    board: str = ""
    rails: List[Rail] = field(default_factory=list)
    settings: Settings = field(default_factory=Settings)
    # The board temperature (electro-thermal power tree); saved only when not at the defaults.
    thermal: ThermalOptions = field(default_factory=ThermalOptions)
    path: Optional[Path] = None              # where it was loaded from / saved to; not saved
    # Nets the user marked as rails by hand, where the name/zone heuristic missed them.
    # Saved only when not empty, so files written before this field stay identical.
    marked_rails: List[str] = field(default_factory=list)
    links: List[Link] = field(default_factory=list)
    # Engine-specific options, passed through to the engine and checked there (KiPI:
    # ``excluded_nets``). Saved only when not empty.
    engine_options: Dict[str, Any] = field(default_factory=dict)
    # AC impedance (Task 9): probes, capacitor models, the sweep. Each saved only when set.
    probes: List[Probe] = field(default_factory=list)
    capacitors: List[CapModel] = field(default_factory=list)
    ac: AcOptions = field(default_factory=AcOptions)
    # Take rails from the board's KiCad footprint fields (PI_RAIL, PI_SOURCE, ...; see
    # coppernicus.board_fields) when it has any. On by default; saved only when off.
    use_board_fields: bool = True
    # DC-DC noise and ripple (Task 10): switchers as aggressors, signal nets as victims, the
    # solve's options. Each saved only when set.
    aggressors: List[Aggressor] = field(default_factory=list)
    victims: List[Victim] = field(default_factory=list)
    noise: NoiseOptions = field(default_factory=NoiseOptions)
    # Tolerance stack-up (Task 11): how ripple adds, full band or 20 MHz. Saved only when set.
    tolerance: ToleranceOptions = field(default_factory=ToleranceOptions)
    # Capacitors whose KiCad fields give no model (partial: PI_ESR missing...), ref -> why, set
    # by the fields merge (coppernicus.board_fields) for the AC and noise reasons. Not saved.
    capacitor_gaps: Dict[str, str] = field(default_factory=dict)
    # Where the power tree's voltages are shown from (``tree: {reference: ...}``; S2, a
    # display shift only: reference_spec). None: the solve's own 0 V. Saved only when set.
    tree_reference: Optional[Dict[str, Any]] = None
    # Signal integrity (Task 1.7): materials, IBIS models, channels, options. Saved only when set.
    si: SiProject = field(default_factory=SiProject)
    # The board's temperature over time (``thermal: transient:``); None: not set, not saved.
    thermal_transient: Optional[ThermalTransientOptions] = None
    # What the file loads with but deserves a look (ProjectWarning texts: a key given twice outside
    # si:, two copper temperatures that differ). Not saved, not part of the project's equality.
    load_warnings: List[str] = field(default_factory=list, compare=False, repr=False)

    # ------------------------------------------------------------------ queries

    def si_copper_temp_c(self) -> Tuple[float, str]:
        """The copper temperature (degC) the SI analysis uses and where it comes from (Step C fix
        wave V-M9): ``si.options.copper_temp_c`` when set, else PI's ``settings.copper_temp_c``
        (one board, one temperature)."""
        if self.si.options.copper_temp_c is None:
            return (self.settings.copper_temp_c,
                    "settings.copper_temp_c (the project's; si.options.copper_temp_c is not set)")
        return self.si.options.copper_temp_c, "si.options.copper_temp_c"
    def board_path(self) -> Path:
        p = _portable_path(self.board).expanduser()
        if not p.is_absolute() and self.path is not None:
            p = Path(self.path).parent / p
        return p

    def rail(self, net: str) -> Optional[Rail]:
        return next((r for r in self.rails if r.net == net), None)

    def ensure_rail(self, net: str) -> Rail:
        rail = self.rail(net)
        if rail is None:
            rail = Rail(net)
            self.rails.append(rail)
        return rail

    # ------------------------------------------------------------------ I/O
    def to_dict(self) -> Dict[str, Any]:
        def terminal(t, value_key):
            d: Dict[str, Any] = {}
            if t.name:
                d["name"] = t.name
            d["ref"] = t.ref
            d["pins"] = _pins_out(t.pins)
            d[value_key] = t.voltage if value_key == "voltage" else t.current
            if value_key == "voltage":            # v2 fields, only when not the default
                if t.kind != "source":
                    d["kind"] = t.kind
                if t.efficiency is not None:
                    d["efficiency"] = t.efficiency
                if t.quiescent_a:
                    d["quiescent_a"] = t.quiescent_a
                if t.current_limit_a is not None:
                    d["current_limit_a"] = t.current_limit_a
                if t.fsw_hz is not None:
                    d["fsw_hz"] = t.fsw_hz
                if t.extra_pins:
                    d["extra_pins"] = list(t.extra_pins)
            for what in (SOURCE_PIN_REFS if value_key == "voltage" else LOAD_PIN_REFS):
                if getattr(t, f"{what}_net"):
                    d[what] = _pin_ref_out(getattr(t, f"{what}_ref"), getattr(t, f"{what}_pins"),
                                           getattr(t, f"{what}_net"))
            if value_key == "voltage" and t.extra_ground_pins:
                d["extra_ground_pins"] = list(t.extra_ground_pins)
            # Task 11: tolerances, accuracy and entered parts, only when set (0 is a value).
            for key in (SOURCE_ACCURACY_KEYS if value_key == "voltage"
                        else LOAD_TOLERANCE_KEYS + LOAD_PART_KEYS):
                if getattr(t, key) is not None:
                    d[key] = _pair_out(getattr(t, key))
            return d

        rails = []
        for r in self.rails:
            rd: Dict[str, Any] = {"net": r.net,
                                  "sources": [terminal(s, "voltage") for s in r.sources],
                                  "loads": [terminal(ld, "current") for ld in r.loads]}
            limits = {k: v for k, v in vars(r.limits).items() if v is not None}
            if limits:
                rd["limits"] = limits
            if not r.follow_net_ties:
                rd["follow_net_ties"] = False
            if r.override_board_fields:
                rd["override_board_fields"] = True
            rails.append(rd)
        out: Dict[str, Any] = {"board": self.board, "settings": _settings_out(self.settings), "rails": rails}
        thermal = _thermal_out(self.thermal)
        if self.thermal_transient is not None:
            thermal["transient"] = _thermal_transient_out(self.thermal_transient,
                                                          lambda ld: terminal(ld, "current"))
        out.update({"thermal": thermal} if thermal else {})
        if self.links:
            out["links"] = [{"name": k.name, "ref": k.ref, "a": _pin_ref_out("", k.pins_a, k.net_a),
                             "b": _pin_ref_out("", k.pins_b, k.net_b),
                             "resistance_ohm": k.resistance_ohm} for k in self.links]
        if self.engine_options:
            out["engine_options"] = dict(self.engine_options)
        if self.probes:
            out["probes"] = [_probe_out(p) for p in self.probes]
        if self.capacitors:
            out["capacitors"] = [_cap_out(c) for c in self.capacitors]
        if _ac_out(self.ac):
            out["ac"] = _ac_out(self.ac)
        if self.marked_rails:
            out["marked_rails"] = list(self.marked_rails)
        if not self.use_board_fields:
            out["use_board_fields"] = False
        out.update(_noise_out(self))
        out.update({"tolerance": t} if (t := _tolerance_out(self.tolerance)) else {})
        if self.tree_reference:
            out["tree"] = {"reference": {k: (list(v) if isinstance(v, list) else v)
                                         for k, v in self.tree_reference.items()}}
        out.update({"si": s} if (s := _si_out(self.si)) else {})
        return out

    @classmethod
    def from_dict(cls, data: Dict[str, Any], path: Optional[Path] = None) -> "Project":
        if not isinstance(data, dict):
            raise ProjectError("the project file must be a mapping")
        try:
            settings = Settings(**(data.get("settings") or {}))
            thermal = _thermal_in(data.get("thermal"))
            thermal_transient = _thermal_transient_in(data.get("thermal"))
            rails = []
            for rd in data.get("rails") or []:
                rails.append(Rail(
                    net=str(rd["net"]),
                    sources=[_source_in(s) for s in rd.get("sources") or []],
                    loads=[_load_in(ld) for ld in rd.get("loads") or []],
                    limits=_limits_in(rd.get("limits") or {}, str(rd["net"])),
                    follow_net_ties=bool(rd.get("follow_net_ties", True)),
                    override_board_fields=_flag(rd, "override_board_fields", False),
                ))
            marked = data.get("marked_rails") or []
            if not isinstance(marked, list):
                raise ValueError("marked_rails must be a list of net names")
            links = [_link_in(k) for k in data.get("links") or []]
            options = data.get("engine_options") or {}
            if not isinstance(options, dict):
                raise ValueError("engine_options must be a mapping of option names to values")
            ac = _ac_in(data)
            use_fields = _flag(data, "use_board_fields", True)
            noise = _noise_in(data)
            tolerance = _tolerance_in(data.get("tolerance"))
            tree_reference = _tree_in(data.get("tree"))
            si = _si_in(data.get("si"))
        except (KeyError, TypeError, ValueError) as e:
            raise ProjectError(f"invalid project file: {e}") from e
        notes = []
        if si.options.copper_temp_c is not None and si.options.copper_temp_c != settings.copper_temp_c:
            notes.append(f"si.options.copper_temp_c ({si.options.copper_temp_c:g} degC) differs from "
                         f"settings.copper_temp_c ({settings.copper_temp_c:g} degC): the SI analysis uses "
                         f"{si.options.copper_temp_c:g} degC, the PI solves {settings.copper_temp_c:g} degC; "
                         "one board has one temperature: remove si.options.copper_temp_c to use the "
                         "settings' one")
        return cls(board=str(data.get("board", "")), rails=rails, settings=settings, path=path,
                   marked_rails=[str(n) for n in marked], links=links, engine_options=dict(options),
                   use_board_fields=use_fields, thermal=thermal,
                   thermal_transient=thermal_transient, tolerance=tolerance,
                   tree_reference=tree_reference, si=si, load_warnings=notes, **ac, **noise)

    @classmethod
    def load(cls, path) -> "Project":
        """The project in the file at ``path``. A key given twice inside ``si:`` is an error; one
        given twice elsewhere loads (the last wins, as YAML reads it) with a warning. Each warning
        is issued as a :class:`ProjectWarning` and kept in :attr:`load_warnings`."""
        path = Path(path)
        text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(text) or {}
        repeats = duplicate_key_warnings(text) if isinstance(data, dict) else []
        project = cls.from_dict(data, path)
        project.load_warnings[:0] = repeats
        for note in project.load_warnings:
            warnings.warn(f"{path.name}: {note}", ProjectWarning, stacklevel=2)
        return project

    def _check_si_writable(self) -> None:
        """Refuse to write an ``si:`` section that :meth:`load` would refuse (M1 carry), or that
        the file cannot hold (Step C fix wave V-M12: refused, never normalised): each stimulus and
        each receiver's thresholds go through the one schema (a field of another kind, or a preset
        with values, would be lost in writing), then the section as it would be written is read
        back through the same checks."""
        try:
            for channel in self.si.channels:
                owner = f"si channel {channel.name}"
                if channel.stimulus is not None:
                    check_si_stimulus(channel.stimulus, owner)
                for r in channel.receivers:
                    if r.thresholds is not None:
                        check_si_thresholds(r.thresholds, f"{owner}: receiver {r.pin}")
            _si_in(_si_out(self.si))
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise ProjectError(f"refusing to save an invalid si section (nothing written): {e}") from e

    def save(self, path=None) -> Path:
        path = Path(path) if path is not None else self.path
        if path is None:
            raise ProjectError("no path to save the project to")
        self._check_si_writable()         # before anything changes: save never writes what load refuses
        if self.board:                    # keep the board relative to the project file
            board = _portable_path(self.board).expanduser()
            if not board.is_absolute():   # relative to where the project was, or will be
                board = (Path(self.path).parent if self.path else Path(path).parent) / board
            self.board = board_reference(board, path)
        self.path = path
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(self.to_dict(), f, sort_keys=False, allow_unicode=True)
        return path


# ---------------------------------------------------------------------- file helpers

def _flag(data: Dict[str, Any], key: str, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be true or false, not {value!r}")
    return value


def _settings_out(settings: Settings) -> Dict[str, Any]:
    """The settings as written to the file; copper_thickness_mm, min_edge_mm, grading and mesher
    only when set, so a project without them is written exactly as before."""
    out = dict(vars(settings))
    for key in ("min_edge_mm", "grading", "mesher"):   # defaults: not written
        if out.get(key) is None:
            out.pop(key, None)
    if not out.get("copper_thickness_mm"):
        out.pop("copper_thickness_mm", None)
    else:
        out["copper_thickness_mm"] = dict(out["copper_thickness_mm"])
    return out


def _portable_path(text: str) -> Path:
    """A path written in a project file, with "/" or "\\" as separators (a file saved on
    Windows by an older version has backslashes), as a Path of this system."""
    if "\\" in text and os.sep == "/":
        return Path(PureWindowsPath(text).as_posix())
    return Path(text)


def _limits_in(d: Any, net: str) -> Limits:
    """A rail's limits: each one empty or a finite number (a NaN limit would pass anything)."""
    if not isinstance(d, dict):
        raise ValueError(f"rail {net}: limits must be a mapping of limit names to numbers")
    return Limits(**{k: None if v is None else _number(v, f"rail {net}: limit {k}")
                     for k, v in d.items()})


def _number(value: Any, what: str) -> float:
    """A finite number from the file (NaN and infinity are refused)."""
    try:
        x = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number, not {value!r}") from None
    except OverflowError:                 # an integer too large for a float, e.g. 10**400
        raise ValueError(f"{what} must be a finite number, not {value!r}") from None
    if not math.isfinite(x):
        raise ValueError(f"{what} must be a finite number, not {value!r}")
    return x


def board_reference(board, project_path) -> str:
    """How a project file at ``project_path`` names the board file ``board``: relative to the
    project's folder, always with "/" so that a project saved on Windows opens on macOS and
    Linux; absolute when it is on another drive (Windows)."""
    board = Path(board).resolve()
    try:
        return Path(os.path.relpath(board, Path(project_path).resolve().parent)).as_posix()
    except ValueError:
        return board.as_posix()


def _pins_out(pins: PinSpec):
    return "all" if pins is None else list(pins)


def _pin_ref_out(ref: str, pins: PinSpec, net: str) -> Dict[str, Any]:
    d: Dict[str, Any] = {"ref": ref} if ref else {}
    d["net"] = net
    d["pins"] = _pins_out(pins)
    return d


def _pin_ref_in(data: Dict[str, Any], what: str, owner: str) -> Dict[str, Any]:
    """The ``{what}_ref/_pins/_net`` fields from a nested ``{ref, net, pins}`` mapping."""
    value = data.get(what)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{owner}: {what} must be a mapping {{ref, net, pins}}, not {value!r}")
    net = str(value.get("net") or "").strip()
    if not net:
        raise ValueError(f"{owner}: {what} needs its net")
    return {f"{what}_ref": str(value.get("ref") or "").strip(),
            f"{what}_pins": parse_pins(value.get("pins")), f"{what}_net": net}


def _extra_pins_in(value: Any, ref: str, key: str = "extra_pins", part: str = "BT5",
                   where: str = "the rail") -> Optional[List[str]]:
    """A source's ``extra_pins`` (or ``extra_ground_pins``): a list of "REF.PAD" (the pad may
    be a glob)."""
    if not isinstance(value, list):
        raise ValueError(f"source {ref}: {key} is a list of REF.PAD entries (e.g. [{part}.1]), "
                         f"not {value!r}")
    out = []
    for e in value:
        head, dot, pad = str(e).strip().partition(".")
        if not (head and dot and pad):
            raise ValueError(f"source {ref}: {key} entry {e!r} is not REF.PAD (e.g. {part}.1, or "
                             f"{part}.* for every pad of {part} on {where})")
        out.append(f"{head}.{pad}")
    return out or None


def _source_in(s: Dict[str, Any]) -> Source:
    ref = str(s["ref"])
    kind = str(s.get("kind") or "source")
    if kind not in SOURCE_KINDS:
        raise ValueError(f"source {ref}: kind must be one of {', '.join(SOURCE_KINDS)}, not {kind!r}")
    efficiency = s.get("efficiency")
    if efficiency is not None:
        efficiency = _number(efficiency, f"source {ref}: efficiency")
        if not 0 < efficiency <= 1:
            raise ValueError(f"source {ref}: efficiency is a fraction between 0 and 1 "
                             f"(0.9 for 90 %), not {efficiency:g}")
    quiescent = _number(s.get("quiescent_a", 0.0), f"source {ref}: quiescent_a")
    if quiescent < 0:
        raise ValueError(f"source {ref}: quiescent_a cannot be negative")
    extra: Dict[str, Any] = {}
    for key in ("current_limit_a", "fsw_hz"):           # part data: > 0 when given
        if s.get(key) is not None:
            extra[key] = _number(s[key], f"source {ref}: {key}")
            if not extra[key] > 0:
                raise ValueError(f"source {ref}: {key} is above 0, not {extra[key]:g}")
    if s.get("extra_pins") is not None:
        extra["extra_pins"] = _extra_pins_in(s["extra_pins"], ref)
    refs: Dict[str, Any] = {}
    for what in SOURCE_PIN_REFS:
        refs.update(_pin_ref_in(s, what, f"source {ref}"))
    if s.get("extra_ground_pins") is not None:
        extra["extra_ground_pins"] = _extra_pins_in(s["extra_ground_pins"], ref, "extra_ground_pins",
                                                    "BT8", "the ground net")
        if extra["extra_ground_pins"] and not refs.get("ground_net"):
            raise ValueError(f"source {ref}: extra_ground_pins needs its ground (ground: {{ref, net, "
                             "pins}}): they are more pads of that terminal, on its net")
    extra.update({k: s[k] for k in SOURCE_ACCURACY_KEYS if s.get(k) is not None})
    return Source(ref=ref, voltage=_number(s["voltage"], f"source {ref}: voltage"),
                  pins=parse_pins(s.get("pins")),
                  name=str(s.get("name", "")), kind=kind, efficiency=efficiency,
                  quiescent_a=quiescent, **refs, **extra)


def _load_in(ld: Dict[str, Any]) -> Load:
    ref = str(ld["ref"])
    refs: Dict[str, Any] = {}
    for what in LOAD_PIN_REFS:
        refs.update(_pin_ref_in(ld, what, f"load {ref}"))
    tolerances = {k: ld[k] for k in LOAD_TOLERANCE_KEYS + LOAD_PART_KEYS if ld.get(k) is not None}
    return Load(ref=ref, current=_number(ld["current"], f"load {ref}: current"),
                pins=parse_pins(ld.get("pins")),
                name=str(ld.get("name", "")), **refs, **tolerances)


def _link_in(k: Dict[str, Any]) -> Link:
    if not isinstance(k, dict):
        raise ValueError(f"each link must be a mapping, not {k!r}")
    name = str(k.get("name") or "").strip()
    if not name:
        raise ValueError("each link needs a name")
    ref = str(k.get("ref") or "").strip()
    if not ref:
        raise ValueError(f"link {name} needs its part reference (ref)")
    if k.get("resistance_ohm") is None:
        raise ValueError(f"link {name} needs resistance_ohm")
    resistance = _number(k["resistance_ohm"], f"link {name}: resistance_ohm")
    if resistance < 0:
        raise ValueError(f"link {name}: resistance_ohm cannot be negative")
    sides = []
    for side in ("a", "b"):
        if k.get(side) is None:
            raise ValueError(f"link {name} needs side {side}: {{net, pins}}")
        if isinstance(k[side], dict) and k[side].get("ref"):
            raise ValueError(f"link {name}: side {side} cannot name a part (ref); a link is one "
                             f"part, given once as its ref ({ref})")
        d = _pin_ref_in(k, side, f"link {name}")
        sides += [d[f"{side}_pins"], d[f"{side}_net"]]
    return Link(name, ref, *sides, resistance)
