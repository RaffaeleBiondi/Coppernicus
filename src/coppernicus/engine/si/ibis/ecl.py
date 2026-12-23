"""The DC bias of an ECL output in the circuit it drives (0.7.0).

An ECL output is an emitter follower: in both states it sources current, and only the circuit outside it
pulls its pin down. It needs a path at DC from the pin to a voltage below its low level: a resistor to
ground, a Thevenin pair, or 50 ohm to a termination voltage (IBIS 8.0 section 9, 3) b) measures it into 50
ohm to Vcc - 2 V). Without one the tables still give a pin voltage, where their leakage currents balance, and
a waveform that looks right and means nothing. :func:`ecl_bias` finds that before anything is simulated.

Method, on the channel's built circuit at one corner
(:func:`~coppernicus.engine.si.transient.operating_point`, lines and inductors as shorts):

* the path: every table (the driver's structures, and all clamps: a clamp is not a bias) is taken out. What
  is left is linear; when it leaves a node with no path at DC there is no bias, else it gives the pin's open
  voltage;
* the levels: the driver held low, then high, by its own switching coefficients (the first and the last of
  its rising edge). The pin's two voltages are the levels the run starts from and settles to, so they are the
  driver's stated levels: its supply references, one voltage for an ECL model, give none;
* the current its structures source in the low state must be at least :data:`MIN_LOW_CURRENT` of what they
  source in the load the type is measured in (:func:`~.driver.ecl_test_levels`): below it the output is
  cut off, and its pin follows the network and the tables' leakage, not the driver.

Two such outputs with a part between their lines (a pair's 100 ohm) do not sit at the levels each line has
alone: the one held high feeds the other through the part, and can cut it off. :func:`ecl_pair_bias` asks the
same of the pair's own circuit, in its two states, one output low and the other high.

The share is this module's own choice, declared: a gate on the model's validity, never a verdict.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import List, Sequence, Tuple

import numpy as np

from coppernicus.engine.si.circuit import Circuit, CircuitError, Dc, TableConductance

from .driver import Buffer, DriverModel, ecl_rail_wave, ecl_test_levels

#: The least low-state current, as a share of the low-state current in the type's own test load.
MIN_LOW_CURRENT = 0.01

BIAS_WAYS = ("a resistor from the line to ground, a Thevenin pair (one resistor to the supply, one to "
             "ground), or a resistor to the termination voltage (usually the supply less 2 V)")


class EclBiasError(ValueError):
    """The circuit does not bias the ECL output; the message says what was found."""


@dataclass(frozen=True)
class EclBias:
    """The bias found: the pin's voltage with the driver's structures off (``v_open_v``), the pin's
    levels with the driver held low and high (V), and the currents its structures source then (A)."""

    v_open_v: float
    v_low_v: float
    v_high_v: float
    i_low_a: float
    i_high_a: float


def _held(circuit: Circuit, name: str, buffer: Buffer, ku: float, kd: float) -> Circuit:
    new = {}
    for key, k in (("pullup", Dc(ku)), ("pulldown", Dc(kd))):
        new[f"{name}.{key}"] = {"k": k}
        new[f"{name}.R{key}"] = {"wave": ecl_rail_wave(buffer, key, k)}
    return dataclasses.replace(circuit, elements=tuple(
        dataclasses.replace(e, **new[e.name]) if e.name in new else e for e in circuit.elements))


def _state(circuit: Circuit, lines: Sequence[Tuple[str, str, DriverModel]], steps: Sequence[int]
           ) -> List[Tuple[float, float]]:
    """Each driver's pin voltage (V) and the current its structures source (A), with every one of ``lines``
    (element name, pin node, model) held where its rising edge starts (step 0) or ends (-1)."""
    from coppernicus.engine.si.transient import operating_point
    at = [(float(m.rising.ku[k]), float(m.rising.kd[k])) for (_, _, m), k in zip(lines, steps)]
    held = circuit
    for (name, _, m), (ku, kd) in zip(lines, at):
        held = _held(held, name, m.buffer, ku, kd)
    v = operating_point(held)
    out = []
    for (name, node, m), (ku, kd) in zip(lines, at):
        die = next(e.b for e in circuit.elements if e.name == f"{name}.pullup")
        out.append((v[node], -float(m.buffer.ecl_current_a(np.array([v[die]]), ku, kd)[0])))
    return out


def _least_a(b: Buffer) -> float:
    return MIN_LOW_CURRENT * ecl_test_levels(b).i_low_a


def ecl_bias(circuit: Circuit, name: str, pin_node: str, model: DriverModel) -> EclBias:
    """The bias of the ECL driver element ``name`` (its subcircuit's name) of ``model`` on ``pin_node`` of
    ``circuit``. Raises :class:`EclBiasError` when there is none (module docstring)."""
    from coppernicus.engine.si.transient import operating_point
    b = model.buffer
    what = f"model {b.model_name} is an ECL output ({b.model_type})"
    need = f"it only sources current, so the line needs {BIAS_WAYS}"
    try:                                   # a circuit with a node left floating is refused as it is made
        outside = dataclasses.replace(circuit, elements=tuple(e for e in circuit.elements
                                                              if not isinstance(e, TableConductance)))
        v_open = operating_point(outside)[pin_node]
    except CircuitError:
        raise EclBiasError(f"{what} and nothing on the line pulls its pin down at DC: {need}") from None
    ((v_low, i_low),), ((v_high, i_high),) = (_state(circuit, [(name, pin_node, model)], [k])
                                              for k in (0, -1))
    least = _least_a(b)
    if not (i_low >= least and v_high > v_low):
        raise EclBiasError(
            f"{what} and the line does not pull its pin low enough: without the driver the pin sits at "
            f"{v_open:.4g} V, and held low the driver sources {i_low * 1e3:.3g} mA at {v_low:.4g} V (at "
            f"least {least * 1e3:.3g} mA is asked, {100 * MIN_LOW_CURRENT:g} % of its low-state current in "
            f"50 ohm to Vcc - 2 V, Vcc {b.pullup_ref_v:g} V): {need}")
    return EclBias(v_open, v_low, v_high, i_low, i_high)


def ecl_pair_bias(circuit: Circuit, lines: Sequence[Tuple[str, str, DriverModel]]
                  ) -> List[Tuple[float, float]]:
    """The (low, high) levels (V) at the pins of a pair's two ECL drivers in the pair's own ``circuit``, one
    held low while the other is high. ``lines``: P's and N's (element name, pin node, model). Raises
    :class:`EclBiasError` when one is cut off in its low state."""
    first, second = (_state(circuit, lines, steps) for steps in ((0, -1), (-1, 0)))
    out = []
    for (_, _, model), (v_low, i_low), (v_high, _) in ((lines[0], first[0], second[0]),
                                                       (lines[1], second[1], first[1])):
        b, least = model.buffer, _least_a(model.buffer)
        if not (i_low >= least and v_high > v_low):
            raise EclBiasError(
                f"model {b.model_name} is an ECL output ({b.model_type}) and is cut off when it is low and "
                f"the pair's other output is high: the part across the pair feeds its pin, which stays at "
                f"{v_low:.4g} V, and it sources {i_low * 1e3:.3g} mA (at least {least * 1e3:.3g} mA is "
                "asked): each line needs a stronger pull-down")
        out.append((v_low, v_high))
    return out
