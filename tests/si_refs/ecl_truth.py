"""A synthetic ECL output known in closed form, and the IBIS text generated from it (0.7.0).

The device: one emitter follower whose base moves between two levels below the supply. Out of its pin flows

    i(V, t) = T(Vb(t) - V),   T(x) = (nVt / Re) ln(1 + e^((x - Von) / nVt))

(exponential below ``Von``, 1/Re above it), and C_comp sits on the pin. The IBIS file holds what its rules
ask of such an output (IBIS 8.0 sections 6.1 and 9): [Pullup] the I-V table with the base high, [Pulldown] the
one with the base low, both against Vtable = Vcc - Vout, currents positive into the pin; the V-T tables into
50 ohm to Vcc - 2 V; [Ramp] into the same load. The device is NOT a sum Ku·I_pu + Kd·I_pd in between, as a
real one is not: how far a driver built from the file is from it in another load is a result, not an identity.

Nothing here imports Coppernicus. Every number and name is invented for the tests.
"""

from __future__ import annotations

import math

import numpy as np
from scipy.integrate import solve_ivp
from scipy.optimize import brentq

CORNERS = ("typ", "min", "max")
VCC_V = {"typ": 4.0, "min": 3.7, "max": 4.3}
RE_OHM = {"typ": 6.0, "min": 7.0, "max": 5.0}
VON_V = {"typ": 0.78, "min": 0.82, "max": 0.74}
BASE_HIGH_BELOW_VCC_V = {"typ": 0.10, "min": 0.12, "max": 0.08}
BASE_SWING_V = {"typ": 0.80, "min": 0.76, "max": 0.84}
N_VT_V = 0.030
EDGE_S = {"typ": 160e-12, "min": 200e-12, "max": 130e-12}      # the base's whole transition
C_COMP_F = {"typ": 0.4e-12, "min": 0.3e-12, "max": 0.5e-12}    # the file's columns, by magnitude
C_USED_F = {"typ": 0.4e-12, "min": 0.5e-12, "max": 0.3e-12}    # section 9: the largest with the slow corner
R_TEST_OHM = 50.0
VTERM_DROP_V = 2.0
MODEL = "eclout"
COMPONENT = "INVENTED_CLOCK"


def follower_a(x, corner: str):
    """T(x): the current out of the emitter for a base ``x`` volts above it."""
    u = (np.asarray(x, dtype=float) - VON_V[corner]) / N_VT_V
    return N_VT_V / RE_OHM[corner] * np.logaddexp(0.0, u)


def base_v(corner: str, level: float) -> float:
    """The base voltage; ``level`` 0 low, 1 high."""
    return VCC_V[corner] - BASE_HIGH_BELOW_VCC_V[corner] - (1.0 - level) * BASE_SWING_V[corner]


def level(t_s: float, corner: str, edge: str) -> float:
    x = min(max(t_s / EDGE_S[corner], 0.0), 1.0)
    s = x * x * x * (10.0 - 15.0 * x + 6.0 * x * x)
    return s if edge == "rising" else 1.0 - s


def dc_v(corner: str, lev: float, r_ohm: float, v_load_v: float) -> float:
    """The pin's DC voltage with the base held, into ``r_ohm`` to ``v_load_v``."""
    return brentq(lambda v: float(follower_a(base_v(corner, lev) - v, corner)) - (v - v_load_v) / r_ohm,
                  v_load_v - 1.0, VCC_V[corner] + 1.0, xtol=1e-14)


def waveform_v(t_s: np.ndarray, corner: str, edge: str, r_ohm: float = R_TEST_OHM,
               v_load_v=None) -> np.ndarray:
    """The device's own pin voltage (its base moving at t = 0) into a resistive load, with C_comp."""
    v_load = VCC_V[corner] - VTERM_DROP_V if v_load_v is None else v_load_v
    c = C_USED_F[corner]

    def rate(t, v):
        i = float(follower_a(base_v(corner, level(t, corner, edge)) - v[0], corner))
        return [(i - (v[0] - v_load) / r_ohm) / c]
    v0 = dc_v(corner, level(-1.0, corner, edge), r_ohm, v_load)
    sol = solve_ivp(rate, (0.0, float(t_s[-1])), [v0], method="LSODA", t_eval=t_s, rtol=1e-9, atol=1e-11,
                    max_step=2e-12)
    return sol.y[0]


def ramp_text(corner: str, edge: str) -> str:
    t = np.arange(0.0, 1e-9, 0.25e-12)
    v = waveform_v(t, corner, edge)
    f = (v - v[0]) / (v[-1] - v[0])
    t20, t80 = (float(np.interp(x, f, t)) for x in (0.2, 0.8))
    return f"{0.6 * abs(v[-1] - v[0]):.5g}/{(t80 - t20) * 1e12:.5g}p"


def _row(first: str, values) -> str:
    return first + "".join(f"  {v:.7e}" for v in values)


def ibis_text(*, model_type: str = "Output_ECL", waveforms: int = 1, ramp: bool = True,
              pulldown_reference: bool = True, thresholds: str = "", diff_rows=("1 2 NA NA NA NA",),
              pulldown_vs_ground: bool = False) -> str:
    """The IBIS file. ``waveforms``: V-T tables per edge (0, 1, or 2: the second into 100 ohm to
    Vcc - 2 V). ``pulldown_vs_ground``: the [Pulldown] table wrongly written against ground."""
    # table voltages: coarse outside the follower's working range, fine inside
    vt = np.unique(np.round([-4.0, -2.0, 0.0, *np.arange(0.5, 2.3, 0.02), 2.5, 3.0, 8.0], 4))
    triple = lambda d: "  ".join(f"{d[c]:.6g}" for c in CORNERS)  # noqa: E731
    out = ["[IBIS Ver] 4.2", "[File Name] invented_ecl.ibs", "[File Rev] 1.0", "[Date] 2026",
           "[Source] synthetic",
           f"[Component] {COMPONENT}", "[Manufacturer] nobody", "[Package]", "R_pkg 0.05 0.04 0.06",
           "L_pkg 0.5n 0.4n 0.6n", "C_pkg 0.1p 0.08p 0.12p", "[Pin] signal_name model_name R_pin L_pin C_pin",
           f"1 OUTP {MODEL} NA NA NA", f"2 OUTN {MODEL} NA NA NA", f"3 OUT3 {MODEL} NA NA NA",
           "4 IN4 eclin NA NA NA"]
    if diff_rows:
        out += ["[Diff Pin] inv_pin vdiff tdelay_typ tdelay_min tdelay_max", *diff_rows]
    out += [f"[Model] {MODEL}", f"Model_type {model_type}", *([thresholds] if thresholds else []),
            "C_comp " + "  ".join(f"{C_COMP_F[c] * 1e12:g}p" for c in CORNERS),
            f"[Voltage Range] {triple(VCC_V)}", f"[Pullup Reference] {triple(VCC_V)}"]
    if pulldown_reference:
        out.append(f"[Pulldown Reference] {triple(VCC_V)}")
    for keyword, lev in (("Pullup", 1.0), ("Pulldown", 0.0)):
        out.append(f"[{keyword}]")
        for x in vt:
            v_pin = {c: (x if pulldown_vs_ground and lev == 0.0 else VCC_V[c] - x) for c in CORNERS}
            out.append(_row(f"{x:.4f}", [-float(follower_a(base_v(c, lev) - v_pin[c], c)) for c in CORNERS]))
    t = np.concatenate([np.arange(80) * 5e-12, np.arange(8, 21) * 50e-12])
    for edge in ("rising", "falling"):
        for r in (R_TEST_OHM, 100.0)[:waveforms]:
            vt_v = {c: VCC_V[c] - VTERM_DROP_V for c in CORNERS}
            out += [f"[{edge.title()} Waveform]", f"R_fixture = {r:g}", f"V_fixture = {vt_v['typ']:g}",
                    f"V_fixture_min = {vt_v['min']:g}", f"V_fixture_max = {vt_v['max']:g}"]
            waves = [waveform_v(t, c, edge, r) for c in CORNERS]
            out += [_row(f"{x * 1e12:.3f}p", [w[k] for w in waves]) for k, x in enumerate(t)]
    if ramp:
        out += ["[Ramp]", *(f"dV/dt_{e[0]} " + " ".join(ramp_text(c, e) for c in CORNERS)
                            for e in ("rising", "falling")), "R_load = 50"]
    out += ["[Model] eclin", "Model_type Input_ECL", "Vinl = 2.5", "Vinh = 2.8", "C_comp 0.3p 0.2p 0.4p",
            f"[Voltage Range] {triple(VCC_V)}", "[GND Clamp]", "-4.0 -0.3 -0.3 -0.3", "-0.7 -1u -1u -1u",
            "0.0 0 0 0", "8.0 0 0 0", "[End]"]
    return "\n".join(out) + "\n"


def swing_v(corner: str, r_ohm: float = R_TEST_OHM, v_load_v=None) -> float:
    v = VCC_V[corner] - VTERM_DROP_V if v_load_v is None else v_load_v
    return dc_v(corner, 1.0, r_ohm, v) - dc_v(corner, 0.0, r_ohm, v)


assert math.isclose(level(1.0, "typ", "rising"), 1.0)
