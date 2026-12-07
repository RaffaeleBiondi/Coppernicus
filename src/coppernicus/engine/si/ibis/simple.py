"""Simplified driver and receiver for the signal-integrity transient (spec A1 ``ibis/simple.py``, D8).

For a pin with no IBIS model (or when the user prefers a quick estimate) a driver is a linear
Thevenin source and a receiver a capacitance. Both are :class:`~coppernicus.engine.si.circuit.Subcircuit`
shaped like the IBIS ones of ``driver.py`` (``kind``, ``ports = (pin,)``, own nodes and elements named
after the device, ``assumptions`` and ``warnings`` as data), so
:func:`~coppernicus.engine.si.circuit.assemble` takes either.

Driver (:func:`simple_driver`): the stimulus' :class:`~coppernicus.engine.si.circuit.Pwl` (fractions of
the swing, task 2.3) scaled to ``v_low_v .. v_high_v`` is the open-circuit source voltage; ``r_out_ohm``
is in series with it to the pad; ``c_comp_f`` goes from the pad to ground. The model is linear:
"approximation: linear driver". ONE output resistance serves both edges (author decision, declared):
the asymmetric pull-up / pull-down behaviour and the clamps are what an IBIS model is for.
``edge_10_90_s`` repeats the stimulus' edge time and must agree with it (the Pwl carries the ramp); a
``pwl`` stimulus has no single edge time, so the check is skipped and the assumptions say so.

Receiver (:func:`simple_receiver`): a capacitance ``c_in_f`` from the pad to ground; no clamps, no input
resistance ("approximation: linear receiver"). Its thresholds are returned as data
(:class:`Thresholds`) for the verdicts (D8: every verdict cites a source), never used by the circuit.
A preset takes its values from KiPI's ``LOGIC_LEVELS`` table at the matching supply; the source text
cites the JESD8 document the KiPI table names for that row. Those document numbers are quoted as KiPI
states them: this module did not check them against the JESD8 documents (UNVERIFIED). A preset that
is not in the table is an error: the KiPI fallback to percentages of the supply is not used, because
it is not manufacturer or standard data (D8). Explicit ``{vinl_v, vinh_v}`` thresholds are accepted
with source "user". The rule for both forms is the project's (:func:`thresholds`, Step C fix wave I1:
``coppernicus.project.check_si_thresholds``): any finite levels with vinl_v below vinh_v (a negative
level is a level, e.g. a split-supply family). No thresholds is allowed (D8: the levels are then not
judged).

Judging thresholds (:func:`receiver_thresholds`, the public path for an IBIS receiver too): the
receiver's entered thresholds (a preset or the user's), else its IBIS model's Vinl/Vinh
(``coppernicus.si_verdicts.ibis_thresholds``), the entered ones replacing the model's with a note
(``si_verdicts.resolve_thresholds``); neither: None, not judged.

Sources: JEDEC JESD8 family (logic levels) as listed in KiPI's ``kipi.noise.model.LOGIC_LEVELS``;
Thevenin equivalent (textbook circuit theory). The Thevenin source with the stimulus ramp driving an RC
has the closed form used in the tests.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Dict, Mapping, Optional, Tuple, Union

from kipi.noise.model import LOGIC_LEVELS

from coppernicus import si_verdicts
from coppernicus.project import SiThresholds, check_si_thresholds

from ..circuit import GROUND, Capacitor, Pwl, Resistor, Subcircuit, VoltageSource
from ..stimulus import Stimulus

if TYPE_CHECKING:                   # pragma: no cover - typing only
    from .parser import Model

_TOL = 1e-9


class SimpleModelError(ValueError):
    """A simplified driver or receiver that is refused, with the reason."""


#: Preset name -> (supply V, citation as in the KiPI LOGIC_LEVELS table, quoted not verified: each says
#: UNVERIFIED, so every result citing it does; Step D review S M12, D17).
THRESHOLD_PRESETS: Dict[str, Tuple[float, str]] = {
    "jesd8_lvcmos33": (3.3, "JESD8C (LVTTL / LVCMOS, 3.3 V) as listed in KiPI LOGIC_LEVELS, UNVERIFIED"),
    "jesd8_25": (2.5, "JESD8-5 (2.5 V) as listed in KiPI LOGIC_LEVELS, UNVERIFIED"),
    "jesd8_18": (1.8, "JESD8-7 (1.8 V) as listed in KiPI LOGIC_LEVELS, UNVERIFIED"),
    "jesd8_15": (1.5, "JESD8-11 (1.5 V) as listed in KiPI LOGIC_LEVELS, UNVERIFIED"),
    "jesd8_12": (1.2, "JESD8-12 (1.2 V) as listed in KiPI LOGIC_LEVELS, UNVERIFIED"),
    "cmos5": (5.0, "5 V CMOS as listed in KiPI LOGIC_LEVELS (the table names no JESD8 document), UNVERIFIED"),
}


@dataclass(frozen=True)
class Thresholds:
    """Receiver thresholds in V: ``vinl_v`` (VIL) and ``vinh_v`` (VIH); ``vol_v``/``voh_v`` the family's
    output levels (None for user thresholds); ``supply_v`` and ``preset`` (None for user thresholds);
    ``source``: what to cite in a verdict ("user" or the preset's citation)."""

    vinl_v: float
    vinh_v: float
    vol_v: Optional[float]
    voh_v: Optional[float]
    supply_v: Optional[float]
    preset: Optional[str]
    source: str


@dataclass(frozen=True)
class SimpleReceiver:
    """``subcircuit``: the capacitive load (kind ``simple_receiver``); ``thresholds`` for verdicts
    (None: none given, the levels are not judged, D8)."""

    name: str
    pin: str
    subcircuit: Subcircuit
    thresholds: Optional[Thresholds]


def _finite(name: str, value, *, positive: bool = False, nonneg: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise SimpleModelError(f"{name} must be a finite number, got {value!r}")
    if positive and not value > 0:
        raise SimpleModelError(f"{name} must be > 0, got {value!r}")
    if nonneg and value < 0:
        raise SimpleModelError(f"{name} must be >= 0, got {value!r}")
    return float(value)


def _pin(name: str, pin) -> None:
    if not isinstance(name, str) or not name or not isinstance(pin, str) or not pin or pin == GROUND:
        raise SimpleModelError(f"name and pin must be non-empty strings and the pin not ground, "
                               f"got {name!r}, {pin!r}")


def simple_driver(name: str, pin: str, *, r_out_ohm: float, v_high_v: float, v_low_v: float = 0.0,
                  edge_10_90_s: float, c_comp_f: float = 0.0, stimulus: Stimulus) -> Subcircuit:
    """A Thevenin driver at node ``pin`` (see the module docstring). Elements: ``{name}.vsrc`` (the
    scaled stimulus Pwl from internal node ``{name}.src`` to ground), ``{name}.rout`` (``{name}.src`` to
    ``pin``) and, when ``c_comp_f`` > 0, ``{name}.ccomp`` (``pin`` to ground)."""
    _pin(name, pin)
    r = _finite("r_out_ohm", r_out_ohm, positive=True)
    vh = _finite("v_high_v", v_high_v)
    vl = _finite("v_low_v", v_low_v)
    if not vh > vl:
        raise SimpleModelError(f"v_high_v ({vh!r}) must be above v_low_v ({vl!r})")
    tr = _finite("edge_10_90_s", edge_10_90_s, positive=True)
    c = _finite("c_comp_f", c_comp_f, nonneg=True)
    if not isinstance(stimulus, Stimulus):
        raise SimpleModelError(f"stimulus must be a Stimulus (task 2.3), got {stimulus!r}")
    notes = ["approximation: linear driver (a Thevenin source behind one output resistance)",
             "one output resistance for both edges (author decision: asymmetric pull-up/pull-down "
             "behaviour and clamps are what an IBIS model is for)",
             f"output levels {vl!r} V (low) and {vh!r} V (high), r_out {r!r} ohm, c_comp {c!r} F"]
    if stimulus.edge_10_90_s is None:
        notes.append("edge_10_90_s is not checked against the stimulus (a pwl stimulus has no single edge "
                     "time); the stimulus' own ramps are used, its shortest level change being its rise "
                     "time")
    else:
        if abs(stimulus.edge_10_90_s - tr) > _TOL * tr:
            raise SimpleModelError(
                f"edge_10_90_s {tr!r} s disagrees with the stimulus' edge_10_90_s "
                f"{stimulus.edge_10_90_s!r} s (the stimulus Pwl carries the ramp)")
        notes.append(f"edge_10_90_s {tr!r} s is the stimulus' own ramp")
    swing = vh - vl
    wave = Pwl(stimulus.pwl.times_s, tuple(vl + swing * f for f in stimulus.pwl.levels))
    src = f"{name}.src"
    elements = [VoltageSource(f"{name}.vsrc", src, GROUND, wave), Resistor(f"{name}.rout", src, pin, r)]
    if c > 0.0:
        elements.append(Capacitor(f"{name}.ccomp", pin, GROUND, c))
    return Subcircuit(name=name, kind="simple_driver", ports=(pin,), nodes=(src,),
                      elements=tuple(elements), assumptions=tuple(notes))


def thresholds(spec: Union[str, Mapping, SiThresholds]) -> Thresholds:
    """A receiver's thresholds from a preset name, ``{vinl_v, vinh_v}`` or the project's
    :class:`~coppernicus.project.SiThresholds`, checked by the project's one rule
    (``check_si_thresholds``); a preset's values come from KiPI's table (see the module docstring)."""
    try:
        checked = check_si_thresholds(spec)
    except ValueError as e:
        raise SimpleModelError(f"{e} (there is no fallback to percentages of the supply: every verdict "
                               "cites a source)") from None
    if checked.preset:
        name = checked.preset
        supply, cite = THRESHOLD_PRESETS[name]
        if supply not in LOGIC_LEVELS:
            raise SimpleModelError(
                f"preset {name!r} needs a {supply} V row in KiPI's LOGIC_LEVELS, which this KiPI no "
                "longer has")
        vil, vih, vol, voh = LOGIC_LEVELS[supply]
        return Thresholds(vil, vih, vol, voh, supply, name, cite)
    return Thresholds(float(checked.vinl_v), float(checked.vinh_v), None, None, None, None, "user")


_thresholds = thresholds          # the name before Step C's fix wave


def receiver_thresholds(entered: Union[str, Mapping, SiThresholds, None] = None, *,
                        model: Optional["Model"] = None, file: str = "", corner: str = "typ"
                        ) -> Tuple[Optional[si_verdicts.Thresholds], Tuple[str, ...]]:
    """The thresholds that judge a receiver and notes (D8; Step C fix wave I1, the public path for
    an IBIS receiver too). ``entered``: the receiver's project thresholds (a preset name,
    ``{vinl_v, vinh_v}``, an SiThresholds, or None); ``model``: its IBIS model (None: a simple
    receiver), cited as ``file`` (the IBIS file's name) at ``corner``. The entered thresholds
    replace the model's Vinl/Vinh, said in a note; without either, ``(None, ...)``: not judged."""
    ent = None
    if entered is not None:
        th = thresholds(entered)
        ent = (si_verdicts.preset_thresholds(th.preset, vinl_v=th.vinl_v, vinh_v=th.vinh_v,
                                             citation=th.source)
               if th.preset else si_verdicts.user_thresholds(vinl_v=th.vinl_v, vinh_v=th.vinh_v))
    ibis, notes = None, ()
    if model is not None:
        if not isinstance(file, str) or not file:
            raise SimpleModelError("an IBIS receiver's thresholds cite its file: give file, the IBIS file's "
                                   "name")
        ibis, notes = si_verdicts.ibis_thresholds(model, file=file, corner=corner)
    chosen, more = si_verdicts.resolve_thresholds(entered=ent, ibis=ibis)
    return chosen, tuple(notes) + tuple(more)


def simple_receiver(name: str, pin: str, *, c_in_f: float,
                    thresholds: Union[str, Mapping, SiThresholds, None] = None) -> SimpleReceiver:
    """A capacitive receiver at ``pin`` with its thresholds (see the module docstring; None: none,
    the levels are not judged). The capacitor is ``{name}.cin`` from ``pin`` to ground; ``c_in_f`` =
    0 adds no element."""
    _pin(name, pin)
    c = _finite("c_in_f", c_in_f, nonneg=True)
    th = None if thresholds is None else _thresholds(thresholds)
    notes = ["approximation: linear receiver (a capacitance only: no clamps, no input resistance)",
             (f"thresholds VIL {th.vinl_v!r} V, VIH {th.vinh_v!r} V, source: {th.source}" if th is not None
              else "no thresholds given: the levels are not judged (D8)")]
    elements = (Capacitor(f"{name}.cin", pin, GROUND, c),) if c > 0.0 else ()
    sub = Subcircuit(name=name, kind="simple_receiver", ports=(pin,), nodes=(), elements=elements,
                     assumptions=tuple(notes))
    return SimpleReceiver(name, pin, sub, th)
