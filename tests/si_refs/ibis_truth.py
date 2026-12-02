"""Synthetic IBIS truth model of a 3.3 V CMOS I/O buffer, and the IBIS files generated from it.

What this is
    A behavioural driver whose every ingredient is known in closed form, written out as an IBIS file
    (``tests/data/ibis/synthetic_io33.ibs``) and a package file (``synthetic_io33.pkg``). Coppernicus's
    IBIS driver (task 0.4b) is judged against it: it must reproduce the file's waveforms, the file's
    [Ramp], and recover the switching functions ``Ku_true(t)``/``Kd_true(t)`` defined here. Nothing
    here imports Coppernicus; the numbers are generic 3.3 V CMOS values written for this module, not
    taken from any vendor file.

The behavioural model (the "2EQ/2UK" structure that IBIS data describe; the IBIS specification does
not define Ku/Kd, it only defines the tables they are fitted to)
    With the pad voltage ``V``, the corner's supply ``Vcc`` and IBIS's sign convention (currents
    positive INTO the component; IBIS 5.1 Section 3 rule 11, 8.0 Section 3.2 rule 11)::

        I_in(V, t) = Ku(t) * I_pu(Vcc - V) + Kd(t) * I_pd(V) + I_pc(Vcc - V) + I_gc(V) + C_comp * dV/dt

    ``I_pu``/``I_pc`` are "Vcc relative" (Vtable = Vcc - Vpad) and ``I_pd``/``I_gc`` are referenced
    to 0 V, exactly as the [Pullup]/[POWER Clamp] and [Pulldown]/[GND Clamp] tables (IBIS 5.1
    Section 6 "[Pulldown], [Pullup], [GND Clamp], [POWER Clamp]" Other Notes; 8.0 Section 6.1). The
    [Pullup]/[Pulldown] currents EXCLUDE the clamps (the spec's rule for 3-statable buffers: the
    output tables are the enabled minus the 3-stated buffer, so the simulator may add the clamp
    tables without double counting): here the transistors and the clamps are separate functions, so
    the rule holds by construction. ``C_comp`` connects the pad to an ideal DC rail (ground here;
    with ideal rails any rail gives the same dynamics). A fixture ``R_fixture`` to ``V_fixture``
    (C_fixture = L_fixture = 0) closes the circuit, giving the ODE integrated here::

        C_comp * dV/dt = (V_fixture - V) / R_fixture
                         - [Ku I_pu(Vcc - V) + Kd I_pd(V) + I_pc(Vcc - V) + I_gc(V)]

Closed forms (the truth; the IBIS tables are samples of them, 6 significant digits)
    * Output transistors, gate fully on: odd-symmetric square law with channel-length modulation,
      ``g(v) = k (Vov v - v^2/2)(1 + lam |v|)`` for ``|v| < Vov`` and ``k Vov^2/2 (1 + lam |v|)``
      beyond, ``g(-v) = -g(v)``, ``Vov = Vcc - Vth``; ``I_pd(V) = g_n(V)``, ``I_pu(Vt) = -g_p(Vt)``
      (C1, monotonic). The corner's drive factor multiplies ``k``.
    * Clamps: a diode with series resistance in the smooth "softplus" form
      ``i_f(vf) = (nVt / Rs) [ln(1 + e^((vf - Von)/nVt)) - ln(1 + e^(-Von/nVt))]`` (exponential
      below ``Von``, ``(vf - Von)/Rs`` above, exactly 0 at 0 V); ``I_gc(V) = -i_f(-V)``,
      ``I_pc(Vt) = +i_f(-Vt)``. The corner's clamp factor multiplies it.
    * Switching: ``S(x) = e^(-1/x) / (e^(-1/x) + e^(-1/(1-x)))`` on (0, 1), 0 before, 1 after
      (C-infinity, exactly 0/1 outside its window). Rising edge: ``Ku = S((t - a_u)/d_u)``,
      ``Kd = 1 - S((t - a_d)/d_d)``; falling edge: ``Ku = 1 - S(...)``, ``Kd = S(...)``, with
      separate windows for Ku and Kd (Kd is not 1 - Ku: the 2x2 extraction is exercised).

Corners (IBIS 5.1 / 8.0 Section 9 "Notes on data derivation method")
    min = slow/weak (lowest supply, hottest for CMOS, weaker drive, slower switching), max =
    fast/strong. Voltage keywords hold the smallest magnitude in "min"; [Temperature Range] holds the
    hottest value in "min" for CMOS. "The min and max columns for all remaining keywords and
    subparameters will contain the smallest and largest magnitude values. This applies to the [Model]
    subparameter C_comp as well ... The conservative approach ... will associate large C_comp values
    with slow, weak models, and the small C_comp values with fast, strong models." So the C_comp row
    is written by magnitude (min column smallest) and the truth integrates the slow/weak ("min")
    waveforms and ramps with the LARGEST C_comp (the max column) and the fast/strong ("max") ones with
    the smallest (the min column): ``ModelTruth.c_comp_f(corner)`` gives the value used per corner.

Waveforms and [Ramp]
    [Rising/Falling Waveform] (IBIS 5.1 Section 6; 8.0 Section 6.1): two per edge, R_fixture = 50
    ohm to 0 V and to VCC, C_fixture/L_fixture 0, C_comp included, package excluded, all tables
    time-correlated to the stimulus at t = 0, first row the DC state before switching, last row the
    final DC state (both from a DC root solve). V_fixture_min/V_fixture_max are written on the
    falling waveform to VCC only: that fixture is at the corner's supply; the rising waveform to VCC
    carries V_fixture alone, so its fixture is 3.3 V at every corner (the spec: V_fixture "defines
    the voltage for typ, min, and max supply conditions" unless the _min/_max are given), and the
    truth integrates each column with exactly the fixture voltage the file declares.
    [Ramp]: "the time it takes the output to go from 20% to 80% of its final value", dV/dt = (20-80 %
    voltage swing)/(time), written as an unreduced fraction ``a/b``; the test load per Section 9 3) b
    for Output/I/O/3-state models: 50 ohm (R_load default) to GND for the rising edge, to POWER (the
    corner's Vcc) for the falling edge; C_comp included, no package. Computed from its own
    integration of the truth, root-finding the 20 % and 80 % crossings on the dense output.

Integration
    SciPy ``solve_ivp`` (DOP853, rtol 1e-10, atol 1e-13), restarted at every Ku/Kd window edge, the
    step capped at 1 ps, dense output sampled on the table grid; DC states by ``brentq`` (xtol
    1e-15). Independent of Coppernicus's engine. The cap is needed (measured, 2026-12-02): uncapped,
    DOP853 accepted an 80 ps step across the onset of a Kd window and its accepted step-end values
    were off by 3.4e-7 V (4.6e-7 V on the dense output) against RK45, Radau and LSODA, which agree
    with each other; with a 5 ps cap it is within 3.1e-9 V of Radau (0.5 ps cap), with the 1 ps cap
    within 5.2e-11 V. The tests re-integrate with Radau.

Files (IBIS 5.1 syntax, ``[IBIS Ver] 5.1``)
    Rules followed (5.1 Section 3, same rules in 8.0 Section 3.2): ASCII only, no tabs, LF line ends,
    lines <= 120 characters, keywords in column 1, lower-case file names (stem <= 40, extension 3),
    scaling suffixes (one letter read after the number: m, u, n, p, k used), ``NA`` where data are not
    given (only in min/max columns of [Pin] R/L/C and [Model Spec]); [Comment Char] changed to ``!``
    before the second model (after it, ``|`` is data; IBIS 5.1 Section 4 [Comment Char]); I-V tables
    2..100 rows spanning -Vcc..2Vcc (drivers) and -Vcc..Vcc (clamps) for the highest corner supply
    (Section 9 Table 16, 8.0 Table 17), waveform tables <= 1000 rows; [Model Spec] immediately after
    the [Model] subparameters ("must follow all other subparameters"); [Pin] rows of three or six
    columns (pin name <= 5 characters, R/L/C <= 9 characters, ``NA`` = the [Package] default);
    [Package] typ/min/max by magnitude; [Package Model] naming the [Define Package Model] of the
    separate ``.pkg`` (same folder; IBIS 5.1 Section 5 [Package Model], Section 7 "Usage Rules for
    the .Pkg File"). The ``.pkg`` holds [Number Of Pins], [Pin Numbers] (the [Pin] names, same
    order), [Model Data] with a Banded_matrix [Resistance Matrix] ([Bandwidth] 1, the variant WITHOUT
    circle-back coupling: row K holds min(B + 1, N - K + 1) entries) and Sparse_matrix
    [Inductance Matrix] and [Capacitance Matrix] (one "pin value" pair per line, column >= row,
    every row present; Maxwell capacitances: negative off-diagonal), upper half only.
    Package precedence is the EDA tool's: IBIS 8.0 Section 7.2 ranks [Package] < [Pin] <
    [Package Model] (IBIS 5.1 Section 5: "the [Package Model] data overrides the values in the
    [Package] keyword"; [Pin] R/L/C override [Package]). The three sources carry different values so
    a test can tell which one was used.

Regenerating
    ``uv run --no-sync python tests/si_refs/ibis_truth.py`` rewrites both files; the test
    ``test_files_regenerate_byte_identical`` re-renders them and compares bytes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np
from scipy.integrate import solve_ivp
from scipy.optimize import brentq

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "ibis"
IBS_FILE_NAME = "synthetic_io33.ibs"
PKG_FILE_NAME = "synthetic_io33.pkg"

CORNERS = ("typ", "min", "max")
EDGES = ("rising", "falling")

COMPONENT_NAME = "SYNTHETIC_IO33"
MANUFACTURER = "Coppernicus synthetic test data"
PACKAGE_MODEL_NAME = "SYN_IO33_PKG8"
MODEL_WAVEFORMS = "SYN_LVC33_DRV12"
MODEL_RAMP_ONLY = "SYN_LVC33_DRV8"

#: [Voltage Range] (IBIS Section 9: smallest magnitude in "min").
VCC_V = {"typ": 3.3, "min": 3.135, "max": 3.465}
#: [Temperature Range] (Section 9: for CMOS the hottest value in "min"). Metadata only: the closed
#: forms do not model temperature, the corner factors below stand for voltage, temperature and process.
TEMPERATURE_C = {"typ": 50.0, "min": 100.0, "max": 0.0}

#: Integration settings (independent of Coppernicus).
RTOL = 1e-10
ATOL_V = 1e-13
WAVEFORM_STEP_S = 5e-12
MAX_STEP_S = 1e-12  # integration step cap (see "Integration" above)
WAVEFORM_ROWS = 601
WAVEFORM_TIMES_S = np.arange(WAVEFORM_ROWS) * 5.0 * 1e-12  # 0 .. 3 ns, the file's time column
WAVEFORM_TIMES_S.setflags(write=False)
RAMP_R_LOAD_OHM = 50.0  # [Ramp] R_load default (IBIS 5.1 Section 6 [Ramp])

_V_BRACKET = (-3.5, 7.0)  # DC root bracket = the I-V table span


@dataclass(frozen=True)
class MosParams:
    """Square-law MOS output transistor with the gate fully on (Vgs = the corner's Vcc)."""

    k_a_per_v2: float
    vth_v: float
    lambda_per_v: float


@dataclass(frozen=True)
class ClampParams:
    """Clamp diode with series resistance (softplus form, see the module docstring)."""

    von_v: float
    nvt_v: float
    r_series_ohm: float


@dataclass(frozen=True)
class SwitchWindow:
    """The window over which a switching function moves between 0 and 1."""

    start_s: float
    duration_s: float

    @property
    def end_s(self) -> float:
        return self.start_s + self.duration_s


@dataclass(frozen=True)
class EdgeSwitching:
    """Typical-corner windows of Ku and Kd for one edge."""

    ku: SwitchWindow
    kd: SwitchWindow


@dataclass(frozen=True)
class CornerScale:
    """Corner factors: drive multiplies both transistors' k, clamp the clamp currents, delay the
    window starts and duration the window lengths (min = slow/weak, max = fast/strong)."""

    drive: float
    clamp: float
    delay: float
    duration: float


CORNER_SCALE = {
    "typ": CornerScale(drive=1.00, clamp=1.00, delay=1.00, duration=1.00),
    "min": CornerScale(drive=0.80, clamp=0.90, delay=1.30, duration=1.40),
    "max": CornerScale(drive=1.22, clamp=1.10, delay=0.80, duration=0.75),
}


@dataclass(frozen=True)
class Fixture:
    """A waveform test fixture (R_fixture to V_fixture; C_fixture = L_fixture = 0)."""

    edge: str
    r_fixture_ohm: float
    v_fixture_v: float
    v_fixture_min_v: float | None = None
    v_fixture_max_v: float | None = None
    write_zero_c_l: bool = False  # write "C_fixture = 0" and "L_fixture = 0" explicitly

    def v_fixture_for(self, corner: str) -> float:
        """The fixture voltage of a corner's column, as the file declares it."""
        if corner == "min" and self.v_fixture_min_v is not None:
            return self.v_fixture_min_v
        if corner == "max" and self.v_fixture_max_v is not None:
            return self.v_fixture_max_v
        return self.v_fixture_v


#: The four waveform fixtures of MODEL_WAVEFORMS, in file order.
WAVEFORM_FIXTURES = (
    Fixture("rising", 50.0, 0.0, write_zero_c_l=True),
    Fixture("rising", 50.0, 3.3, write_zero_c_l=True),
    Fixture("falling", 50.0, 0.0),
    Fixture("falling", 50.0, 3.3, v_fixture_min_v=3.135, v_fixture_max_v=3.465),
)


@dataclass(frozen=True)
class RampTruth:
    """The [Ramp] measurement of one edge and corner: 20-80 % of the swing into R_load to v_load."""

    edge: str
    corner: str
    r_load_ohm: float
    v_load_v: float
    v_initial_v: float
    v_final_v: float
    t20_s: float
    t80_s: float

    @property
    def dv_v(self) -> float:
        return abs(self.v_final_v - self.v_initial_v) * 0.6

    @property
    def dt_s(self) -> float:
        return self.t80_s - self.t20_s

    @property
    def dv_dt_v_per_s(self) -> float:
        return self.dv_v / self.dt_s


# --- closed forms -------------------------------------------------------------------------------------

def smooth_step(x: float) -> float:
    """C-infinity step: 0 for x <= 0, 1 for x >= 1, e^(-1/x) / (e^(-1/x) + e^(-1/(1-x))) between."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    a = math.exp(-1.0 / x)
    b = math.exp(-1.0 / (1.0 - x))
    return a / (a + b)


def _mos_a(v: float, k: float, v_ov: float, lam: float) -> float:
    """Odd-symmetric square-law drain current for Vds = v (gate fully on)."""
    x = abs(v)
    i = k * (v_ov * x - 0.5 * x * x) if x < v_ov else 0.5 * k * v_ov * v_ov
    i *= 1.0 + lam * x
    return i if v >= 0.0 else -i


def _softplus(x: float) -> float:
    return max(x, 0.0) + math.log1p(math.exp(-abs(x)))


def _clamp_forward_a(vf: float, d: ClampParams) -> float:
    """Diode current for a forward voltage vf (exactly 0 at vf = 0)."""
    return d.nvt_v / d.r_series_ohm * (_softplus((vf - d.von_v) / d.nvt_v) - _softplus(-d.von_v / d.nvt_v))


def _apply(fn, x):
    arr = np.asarray(x, dtype=float)
    if arr.ndim == 0:
        return fn(float(arr))
    return np.array([fn(float(v)) for v in arr.ravel()]).reshape(arr.shape)


IV_KINDS = ("pulldown", "pullup", "gnd clamp", "power clamp")


def _grid(hundredths: list[int]) -> tuple[str, ...]:
    return tuple(f"{h / 100:.2f}" for h in hundredths)


#: I-V table voltages (as printed). Drivers: -3.5 .. 7.0 V (covers -Vcc..2Vcc at the max corner),
#: 0.05 V steps over -0.5 .. 3.8 V; clamps: -3.5 .. 3.5 V, 0.05 V steps over the knee.
DRIVER_GRID = _grid([-350, -250, -150, -100] + list(range(-50, 381, 5)) + [420, 500, 600, 700])
CLAMP_GRID = _grid([-350, -300, -250, -200, -160, -130] + list(range(-120, -29, 5))
                   + [-20, -10, 0, 50, 100, 150, 200, 250, 300, 350])


@dataclass(frozen=True)
class ModelTruth:
    """One IBIS [Model]: its closed forms, switching functions, corners and simulations."""

    name: str
    model_type: str
    pulldown: MosParams
    pullup: MosParams
    gnd_clamp: ClampParams
    power_clamp: ClampParams
    c_comp_columns_f: tuple[float, float, float]  # as written: typ, min (smallest), max (largest)
    switching: dict[str, EdgeSwitching]  # typical windows per edge
    has_waveforms: bool

    # -- corners --
    def c_comp_f(self, corner: str) -> float:
        """C_comp used for a corner's waveforms and ramp (Section 9 conservative pairing): typ ->
        the typ column, min (slow/weak) -> the LARGEST (max column), max (fast/strong) -> the
        smallest (min column)."""
        typ, smallest, largest = self.c_comp_columns_f
        return {"typ": typ, "min": largest, "max": smallest}[corner]

    # -- I-V closed forms (the truth), table voltage as the IBIS table defines it --
    def _iv_scalar(self, kind: str, v_table: float, corner: str) -> float:
        vcc, s = VCC_V[corner], CORNER_SCALE[corner]
        if kind == "pulldown":
            p = self.pulldown
            return _mos_a(v_table, p.k_a_per_v2 * s.drive, vcc - p.vth_v, p.lambda_per_v)
        if kind == "pullup":
            p = self.pullup
            return -_mos_a(v_table, p.k_a_per_v2 * s.drive, vcc - p.vth_v, p.lambda_per_v)
        if kind == "gnd clamp":
            return -s.clamp * _clamp_forward_a(-v_table, self.gnd_clamp)
        if kind == "power clamp":
            return s.clamp * _clamp_forward_a(-v_table, self.power_clamp)
        raise ValueError(f"unknown I-V table {kind!r}")

    def iv_current_a(self, kind: str, v_table_v, corner: str):
        """Closed-form current (A, into the pin) of an I-V table at its own table voltage
        (Vtable = Vcc - Vpad for 'pullup' and 'power clamp', Vpad for 'pulldown' and 'gnd clamp')."""
        return _apply(lambda v: self._iv_scalar(kind, v, corner), v_table_v)

    def iv_table(self, kind: str, corner: str) -> tuple[np.ndarray, np.ndarray]:
        """(table voltages in V, currents in A) of a corner's column, exactly as printed."""
        grid = DRIVER_GRID if kind in ("pulldown", "pullup") else CLAMP_GRID
        return (np.array([float(v) for v in grid]),
                np.array([parse_number(t) for t in self._iv_column_text(kind, corner)]))

    def _iv_column_text(self, kind: str, corner: str) -> list[str]:
        grid = DRIVER_GRID if kind in ("pulldown", "pullup") else CLAMP_GRID
        unit = "A" if kind in ("pulldown", "pullup") else ""
        return [format_number(self._iv_scalar(kind, float(v), corner), 6, unit) for v in grid]

    def pad_current_a(self, v_pad_v: float, ku: float, kd: float, corner: str) -> float:
        """Static current into the pin: Ku I_pu(Vcc - V) + Kd I_pd(V) + I_pc(Vcc - V) + I_gc(V)."""
        vcc = VCC_V[corner]
        return (ku * self._iv_scalar("pullup", vcc - v_pad_v, corner)
                + kd * self._iv_scalar("pulldown", v_pad_v, corner)
                + self._iv_scalar("power clamp", vcc - v_pad_v, corner)
                + self._iv_scalar("gnd clamp", v_pad_v, corner))

    # -- switching functions --
    def window(self, edge: str, which: str, corner: str) -> SwitchWindow:
        """The Ku ('ku') or Kd ('kd') window of an edge at a corner."""
        w = getattr(self.switching[edge], which)
        s = CORNER_SCALE[corner]
        return SwitchWindow(w.start_s * s.delay, w.duration_s * s.duration)

    def _k_scalar(self, which: str, t: float, edge: str, corner: str) -> float:
        w = self.window(edge, which, corner)
        x = smooth_step((t - w.start_s) / w.duration_s)
        turning_on = (which == "ku") == (edge == "rising")
        return x if turning_on else 1.0 - x

    def ku(self, t_s, edge: str, corner: str):
        """Ku_true(t): pull-up switching function (0 = off, 1 = fully on), t from the stimulus."""
        return _apply(lambda t: self._k_scalar("ku", t, edge, corner), t_s)

    def kd(self, t_s, edge: str, corner: str):
        """Kd_true(t): pull-down switching function (0 = off, 1 = fully on), t from the stimulus."""
        return _apply(lambda t: self._k_scalar("kd", t, edge, corner), t_s)

    def switching_end_s(self, edge: str, corner: str) -> float:
        """Time after which Ku and Kd are constant."""
        return max(self.window(edge, "ku", corner).end_s, self.window(edge, "kd", corner).end_s)

    # -- DC and transient --
    def dc_pad_voltage_v(self, ku: float, kd: float, r_ohm: float, v_fixture_v: float, corner: str) -> float:
        """DC pad voltage with constant Ku, Kd into R to v_fixture (unique: the pad current rises
        monotonically with V)."""
        def f(v: float) -> float:
            return (v_fixture_v - v) / r_ohm - self.pad_current_a(v, ku, kd, corner)

        return brentq(f, *_V_BRACKET, xtol=1e-15, rtol=4 * np.finfo(float).eps, maxiter=500)

    def trajectory(self, edge: str, corner: str, r_ohm: float, v_fixture_v: float, t_end_s: float,
                   method: str = "DOP853", max_step_s: float = MAX_STEP_S) -> _Trajectory:
        """Integrate the pad voltage from the DC state before switching (t = 0) to t_end_s."""
        c = self.c_comp_f(corner)

        def rhs(t: float, y: np.ndarray) -> list[float]:
            v = float(y[0])
            ku = self._k_scalar("ku", t, edge, corner)
            kd = self._k_scalar("kd", t, edge, corner)
            return [((v_fixture_v - v) / r_ohm - self.pad_current_a(v, ku, kd, corner)) / c]

        ku0, kd0 = (0.0, 1.0) if edge == "rising" else (1.0, 0.0)
        v = self.dc_pad_voltage_v(ku0, kd0, r_ohm, v_fixture_v, corner)
        marks = {0.0, t_end_s}
        for which in ("ku", "kd"):
            w = self.window(edge, which, corner)
            marks.update(t for t in (w.start_s, w.end_s) if 0.0 < t < t_end_s)
        segments = []
        bounds = sorted(marks)
        for ta, tb in zip(bounds[:-1], bounds[1:]):
            sol = solve_ivp(rhs, (ta, tb), [v], method=method, rtol=RTOL, atol=ATOL_V,
                            dense_output=True, max_step=max_step_s)
            if not sol.success:
                raise RuntimeError(f"{self.name} {edge} {corner}: {sol.message}")
            segments.append((ta, tb, sol.sol))
            v = float(sol.y[0, -1])
        return _Trajectory(tuple(segments))

    def pad_voltage_v(self, t_s: np.ndarray, edge: str, corner: str, r_fixture_ohm: float,
                      v_fixture_v: float, method: str = "DOP853",
                      max_step_s: float = MAX_STEP_S) -> np.ndarray:
        """Pad voltage at the times t_s (s, from the stimulus) into R_fixture to V_fixture."""
        t_s = np.asarray(t_s, dtype=float)
        traj = self.trajectory(edge, corner, r_fixture_ohm, v_fixture_v, float(t_s.max()), method,
                               max_step_s)
        return traj(t_s)

    def ramp(self, edge: str, corner: str) -> RampTruth:
        """[Ramp] truth (cached): 20-80 % into 50 ohm to GND (rising) or to the corner's Vcc
        (falling), IBIS Section 9 3) b, C_comp included, no package."""
        return _ramp(self.name, edge, corner)


class _Trajectory:
    """Dense output of a piecewise integration."""

    def __init__(self, segments: tuple):
        self.segments = segments

    @property
    def t_end_s(self) -> float:
        return self.segments[-1][1]

    def __call__(self, t_s) -> np.ndarray:
        shape = np.shape(t_s)
        t = np.atleast_1d(np.asarray(t_s, dtype=float)).ravel()
        out = np.full(t.shape, np.nan)
        for k, (ta, tb, sol) in enumerate(self.segments):
            last = k == len(self.segments) - 1
            mask = (t >= ta) & ((t <= tb) if last else (t < tb))
            if mask.any():
                out[mask] = sol(t[mask])[0]
        if np.isnan(out).any():
            raise ValueError("time outside the integrated span")
        return out.reshape(shape)


_TYP_IO_CLAMPS = {
    "gnd_clamp": ClampParams(von_v=0.66, nvt_v=0.030, r_series_ohm=3.5),
    "power_clamp": ClampParams(von_v=0.70, nvt_v=0.032, r_series_ohm=4.5),
}

#: The two models of the file.
MODELS: dict[str, ModelTruth] = {
    MODEL_WAVEFORMS: ModelTruth(
        name=MODEL_WAVEFORMS,
        model_type="I/O",
        pulldown=MosParams(k_a_per_v2=0.0188, vth_v=0.88, lambda_per_v=0.06),
        pullup=MosParams(k_a_per_v2=0.0160, vth_v=0.95, lambda_per_v=0.08),
        c_comp_columns_f=(2.00e-12, 1.60e-12, 2.40e-12),
        switching={
            "rising": EdgeSwitching(ku=SwitchWindow(0.28e-9, 0.95e-9), kd=SwitchWindow(0.20e-9, 0.55e-9)),
            "falling": EdgeSwitching(ku=SwitchWindow(0.22e-9, 0.50e-9), kd=SwitchWindow(0.32e-9, 0.85e-9)),
        },
        has_waveforms=True,
        **_TYP_IO_CLAMPS,
    ),
    MODEL_RAMP_ONLY: ModelTruth(
        name=MODEL_RAMP_ONLY,
        model_type="3-state",
        pulldown=MosParams(k_a_per_v2=0.0118, vth_v=0.88, lambda_per_v=0.06),
        pullup=MosParams(k_a_per_v2=0.0100, vth_v=0.95, lambda_per_v=0.08),
        c_comp_columns_f=(1.80e-12, 1.45e-12, 2.15e-12),
        switching={
            "rising": EdgeSwitching(ku=SwitchWindow(0.40e-9, 1.60e-9), kd=SwitchWindow(0.30e-9, 0.90e-9)),
            "falling": EdgeSwitching(ku=SwitchWindow(0.32e-9, 0.85e-9), kd=SwitchWindow(0.45e-9, 1.40e-9)),
        },
        has_waveforms=False,
        **_TYP_IO_CLAMPS,
    ),
}


@cache
def waveform_v(fixture_index: int, corner: str) -> np.ndarray:
    """Truth pad voltage (V) of MODEL_WAVEFORMS on WAVEFORM_TIMES_S into WAVEFORM_FIXTURES[i]."""
    fx = WAVEFORM_FIXTURES[fixture_index]
    v = MODELS[MODEL_WAVEFORMS].pad_voltage_v(WAVEFORM_TIMES_S, fx.edge, corner, fx.r_fixture_ohm,
                                              fx.v_fixture_for(corner))
    v.setflags(write=False)  # cached: shared by every caller
    return v


@cache
def _ramp(model_name: str, edge: str, corner: str) -> RampTruth:
    m = MODELS[model_name]
    v_load = 0.0 if edge == "rising" else VCC_V[corner]
    ku0, kd0 = (0.0, 1.0) if edge == "rising" else (1.0, 0.0)
    vi = m.dc_pad_voltage_v(ku0, kd0, RAMP_R_LOAD_OHM, v_load, corner)
    vf = m.dc_pad_voltage_v(kd0, ku0, RAMP_R_LOAD_OHM, v_load, corner)
    t_end = m.switching_end_s(edge, corner) + 1.5e-9
    traj = m.trajectory(edge, corner, RAMP_R_LOAD_OHM, v_load, t_end)
    if abs(traj(t_end)[()] - vf) > 1e-9:
        raise RuntimeError(f"{model_name} {edge} {corner}: not settled at {t_end} s")
    t = np.linspace(0.0, t_end, int(round(t_end / 1e-13)) + 1)
    v = traj(t)
    times = []
    for level in (vi + 0.2 * (vf - vi), vi + 0.8 * (vf - vi)):
        s = (v - level) * np.sign(vf - vi)
        k = int(np.argmax(s >= 0.0))
        if k == 0 or np.any(s[k:] < 0.0):
            raise RuntimeError(f"{model_name} {edge} {corner}: not a single crossing of {level} V")
        times.append(brentq(lambda x, lv=level: traj(x)[()] - lv, t[k - 1], t[k], xtol=1e-22,
                            rtol=4 * np.finfo(float).eps))
    return RampTruth(edge, corner, RAMP_R_LOAD_OHM, v_load, vi, vf, times[0], times[1])


# --- package data -------------------------------------------------------------------------------------

#: [Package] values, typ/min/max by magnitude, keyed with units (the IBIS names in PACKAGE_KEYWORD).
PACKAGE_RLC = {
    "r_pkg_ohm": {"typ": 0.200, "min": 0.150, "max": 0.250},
    "l_pkg_h": {"typ": 3.00e-9, "min": 2.50e-9, "max": 3.50e-9},
    "c_pkg_f": {"typ": 0.50e-12, "min": 0.40e-12, "max": 0.60e-12},
}
PACKAGE_KEYWORD = {"r_pkg_ohm": "R_pkg", "l_pkg_h": "L_pkg", "c_pkg_f": "C_pkg"}


@dataclass(frozen=True)
class PinRow:
    """A [Pin] row; None where the row has three columns or the entry is NA ([Package] default)."""

    pin: str
    signal_name: str
    model_name: str
    r_pin_ohm: float | None
    l_pin_h: float | None
    c_pin_f: float | None
    six_columns: bool


PINS = (
    PinRow("A1", "IO_A1", MODEL_WAVEFORMS, 0.180, 3.20e-9, 0.55e-12, True),
    PinRow("A2", "IO_A2", MODEL_WAVEFORMS, None, None, None, False),
    PinRow("A3", "IO_A3", MODEL_RAMP_ONLY, None, 2.85e-9, None, True),
    PinRow("B1", "IO_B1", MODEL_RAMP_ONLY, None, None, None, False),
    PinRow("B2", "VCCO", "POWER", 0.025, 0.80e-9, None, True),
    PinRow("B3", "GND", "GND", None, None, None, False),
    PinRow("C1", "GND", "GND", None, None, None, True),
    PinRow("C2", "NC", "NC", None, None, None, False),
)

PKG_PIN_ORDER = tuple(p.pin for p in PINS)
PKG_R_BANDWIDTH = 1
_PKG_R_DIAG_OHM = (0.160, 0.172, 0.185, 0.150, 0.095, 0.090, 0.092, 0.140)
_PKG_R_BAND_OHM = (0.012, 0.010, 0.0, 0.008, 0.015, 0.014, 0.0)  # [i, i+1]
_PKG_L_DIAG_H = (3.10e-9, 3.25e-9, 3.40e-9, 2.95e-9, 2.60e-9, 2.40e-9, 2.30e-9, 2.80e-9)
_PKG_C_DIAG_F = (0.62e-12, 0.68e-12, 0.71e-12, 0.58e-12, 0.75e-12, 0.70e-12, 0.66e-12, 0.55e-12)
#: Sparse couplings (pin, pin): (mutual L in H, Maxwell C in F, negative).
_PKG_COUPLINGS = {
    ("A1", "A2"): (0.85e-9, -0.12e-12),
    ("A1", "B1"): (0.62e-9, -0.08e-12),
    ("A2", "A3"): (0.80e-9, -0.11e-12),
    ("A2", "B2"): (0.55e-9, -0.07e-12),
    ("A3", "B3"): (0.48e-9, -0.06e-12),
    ("B1", "B2"): (0.70e-9, -0.10e-12),
    ("B1", "C1"): (0.45e-9, -0.05e-12),
    ("B2", "B3"): (0.52e-9, -0.09e-12),
    ("B2", "C2"): (0.38e-9, -0.04e-12),
    ("C1", "C2"): (0.40e-9, -0.08e-12),
}


def pkg_matrices() -> dict[str, np.ndarray]:
    """Full symmetric package matrices in PKG_PIN_ORDER: 'r_ohm', 'l_h', 'c_f' (Maxwell)."""
    n = len(PKG_PIN_ORDER)
    index = {p: i for i, p in enumerate(PKG_PIN_ORDER)}
    r = np.diag(_PKG_R_DIAG_OHM)
    for i, value in enumerate(_PKG_R_BAND_OHM):
        r[i, i + 1] = r[i + 1, i] = value
    lm, cm = np.diag(_PKG_L_DIAG_H), np.diag(_PKG_C_DIAG_F)
    for (a, b), (lv, cv) in _PKG_COUPLINGS.items():
        i, j = index[a], index[b]
        lm[i, j] = lm[j, i] = lv
        cm[i, j] = cm[j, i] = cv
    assert r.shape == lm.shape == cm.shape == (n, n)
    return {"r_ohm": r, "l_h": lm, "c_f": cm}


# --- number formatting --------------------------------------------------------------------------------

_SUFFIXES = ((1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f"))
_SCALE = {s: f for f, s in _SUFFIXES if s}


def format_number(value: float, significant: int, unit: str = "") -> str:
    """Engineering notation with an IBIS scaling suffix (IBIS 5.1 Section 3 rule 8), e.g.
    -55.1234mA; magnitudes below 1e-15 print as 0."""
    if abs(value) < 1e-15:
        return "0.0" + unit
    for k, (factor, suffix) in enumerate(_SUFFIXES):
        if abs(value) >= factor or k == len(_SUFFIXES) - 1:
            text = f"{value / factor:.{significant}g}"
            if abs(float(text)) >= 1000.0 and k > 0:
                factor, suffix = _SUFFIXES[k - 1]
                text = f"{value / factor:.{significant}g}"
            if "e" in text:
                raise ValueError(f"cannot format {value!r}")
            return text + suffix + unit
    raise AssertionError("unreachable")


def parse_number(text: str) -> float:
    """Inverse of format_number (one scaling letter after the digits, the unit ignored)."""
    body = text.rstrip("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
    rest = text[len(body):]
    return float(body) * _SCALE.get(rest[:1], 1.0)


def _volts(v: float) -> str:
    text = f"{v:.6f}"
    return "0.000000" if text == "-0.000000" else text


def _ramp_text(r: RampTruth) -> str:
    return f"{r.dv_v:.6f}/{format_number(r.dt_s, 6)}"


# --- rendering ----------------------------------------------------------------------------------------

_DATE = "December 2, 2026"


def _header(lines: list[str], file_name: str, source: str) -> None:
    lines += [
        "[IBIS Ver]       5.1",
        f"[File Name]      {file_name}",
        "[File Rev]       1.0",
        f"[Date]           {_DATE}",
        f"[Source]         {source}",
        "[Disclaimer]     Synthetic data for software tests. It does not describe any real device.",
    ]


def _iv_block(lines: list[str], m: ModelTruth, kind: str, keyword: str, cc: str, note: str) -> None:
    grid = DRIVER_GRID if kind in ("pulldown", "pullup") else CLAMP_GRID
    cols = [m._iv_column_text(kind, c) for c in CORNERS]
    lines.append(f"[{keyword}]{note}")
    lines.append(f"{cc} Voltage        I(typ)        I(min)        I(max)")
    for k, v in enumerate(grid):
        lines.append(f"{v:>9}  {cols[0][k]:>12}  {cols[1][k]:>12}  {cols[2][k]:>12}")


def _model_block(lines: list[str], m: ModelTruth, cc: str) -> None:
    lines.append(f"[Model]          {m.name}")
    lines.append(f"Model_type       {m.model_type}")
    lines.append("Polarity         Non-Inverting")
    lines.append("Enable           Active-High")
    if m.model_type == "I/O":
        lines += ["Vinl = 0.8V", "Vinh = 2.0V"]
    lines.append("Vmeas = 1.65V")
    if m.has_waveforms:
        lines += ["Cref = 15pF", "Rref = 1k", "Vref = 0V"]
    lines.append(f"{cc} variable       typ          min          max")
    typ, smallest, largest = (f"{c * 1e12:.2f}pF" for c in m.c_comp_columns_f)
    lines.append(f"C_comp           {typ:<12} {smallest:<12} {largest}")
    if m.has_waveforms:
        lines += [
            "[Model Spec]",
            f"{cc} Subparameter   typ          min          max",
            "Vinh             2.0          NA           NA",
            "Vinl             0.8          NA           NA",
            "S_overshoot_high 3.85         3.685        4.015",
            "S_overshoot_low  -0.55        NA           NA",
        ]
    lines.append(cc)
    t = TEMPERATURE_C
    lines.append(f"[Temperature Range]   {t['typ']:.1f}         {t['min']:.1f}        {t['max']:.1f}")
    lines.append("[Voltage Range]       3.3V         3.135V       3.465V")
    _iv_block(lines, m, "pulldown", "Pulldown", cc, "")
    _iv_block(lines, m, "pullup", "Pullup", cc, f"         {cc} Vtable = Vcc - Vpad")
    _iv_block(lines, m, "gnd clamp", "GND Clamp", cc, "")
    _iv_block(lines, m, "power clamp", "POWER Clamp", cc, f"    {cc} Vtable = Vcc - Vpad")
    lines.append("[Ramp]")
    lines.append(f"{cc} variable  typ                     min                     max")
    for key, edge in (("dV/dt_r", "rising"), ("dV/dt_f", "falling")):
        texts = [_ramp_text(m.ramp(edge, c)) for c in CORNERS]
        lines.append(f"{key}   {texts[0]:<23} {texts[1]:<23} {texts[2]}")
    if not m.has_waveforms:
        lines.append("R_load = 50ohm")
        return
    for k, fx in enumerate(WAVEFORM_FIXTURES):
        lines.append(f"[{fx.edge.capitalize()} Waveform]")
        lines.append(f"R_fixture = {fx.r_fixture_ohm:g}")
        lines.append(f"V_fixture = {fx.v_fixture_v:g}")
        if fx.v_fixture_min_v is not None:
            lines.append(f"V_fixture_min = {fx.v_fixture_min_v:g}")
            lines.append(f"V_fixture_max = {fx.v_fixture_max_v:g}")
        if fx.write_zero_c_l:
            lines += ["C_fixture = 0pF", "L_fixture = 0nH"]
        lines.append(f"{cc} Time          V(typ)       V(min)       V(max)")
        cols = [waveform_v(k, c) for c in CORNERS]
        for i in range(WAVEFORM_ROWS):
            t_text = f"{i * 5 / 1000:.3f}ns"
            lines.append(f"{t_text:>9}  {_volts(cols[0][i]):>11}  {_volts(cols[1][i]):>11}  "
                         f"{_volts(cols[2][i]):>11}")


def render_ibs() -> str:
    """The synthetic .ibs file, as text (LF line ends)."""
    lines: list[str] = []
    _header(lines, IBS_FILE_NAME, "Synthetic behavioural truth model, tests/si_refs/ibis_truth.py")
    lines += [
        "[Notes]          Closed-form 3.3 V CMOS I/O drivers (square-law MOS, softplus clamp diodes) and",
        "                 smooth switching functions; waveforms and ramps integrated with SciPy solve_ivp",
        "                 (DOP853, rtol 1e-10). [Pullup]/[Pulldown] exclude the clamps. C_comp min/max",
        "                 columns are by magnitude; the slow/weak (min) data were generated with the",
        "                 largest C_comp and the fast/strong (max) data with the smallest (Section 9).",
        "|",
        f"[Component]      {COMPONENT_NAME}",
        f"[Manufacturer]   {MANUFACTURER}",
        "[Package]",
        "| variable       typ          min          max",
    ]
    for key, unit, scale, fmt in (("r_pkg_ohm", "", 1e3, "{:.1f}m"), ("l_pkg_h", "H", 1e9, "{:.2f}n"),
                                  ("c_pkg_f", "F", 1e12, "{:.2f}p")):
        values = [fmt.format(PACKAGE_RLC[key][c] * scale) + unit for c in CORNERS]
        lines.append(f"{PACKAGE_KEYWORD[key]:<16} {values[0]:<12} {values[1]:<12} {values[2]}")
    lines.append("[Pin]  signal_name  model_name          R_pin      L_pin      C_pin")
    lines.append("| Rows with R_pin/L_pin/C_pin override [Package] for that pin; NA = the [Package] value.")
    for p in PINS:
        row = f"{p.pin:<6} {p.signal_name:<12} {p.model_name:<19}"
        if p.six_columns:
            r = "NA" if p.r_pin_ohm is None else f"{p.r_pin_ohm * 1e3:.1f}m"
            ind = "NA" if p.l_pin_h is None else f"{p.l_pin_h * 1e9:.2f}nH"
            c = "NA" if p.c_pin_f is None else f"{p.c_pin_f * 1e12:.2f}pF"
            row += f" {r:<10} {ind:<10} {c}"
        lines.append(row.rstrip())
    lines += [f"[Package Model]  {PACKAGE_MODEL_NAME}", "|"]
    _model_block(lines, MODELS[MODEL_WAVEFORMS], "|")
    lines += ["|", "[Comment Char]   !_char", "! From here on the comment character is '!'.",
              "! A second model with [Ramp] only (no waveform tables)."]
    _model_block(lines, MODELS[MODEL_RAMP_ONLY], "!")
    lines += ["!", "[End]"]
    return "\n".join(lines) + "\n"


def render_pkg() -> str:
    """The synthetic .pkg file, as text (LF line ends)."""
    lines: list[str] = []
    _header(lines, PKG_FILE_NAME, "Synthetic package matrices, tests/si_refs/ibis_truth.py")
    m = pkg_matrices()
    n = len(PKG_PIN_ORDER)
    lines += [
        "|",
        f"[Define Package Model]  {PACKAGE_MODEL_NAME}",
        f"[Manufacturer]   {MANUFACTURER}",
        f"[OEM]            {MANUFACTURER}",
        "[Description]    8-pin synthetic package, coupled R/L/C matrices",
        f"[Number Of Pins] {n}",
        "[Pin Numbers]",
        *PKG_PIN_ORDER,
        "[Model Data]",
        "| Banded_matrix without circle-back coupling: row K lists [K,K] .. [K,min(K+B,N)].",
        "[Resistance Matrix]  Banded_matrix",
        f"[Bandwidth]      {PKG_R_BANDWIDTH}",
    ]
    for i, pin in enumerate(PKG_PIN_ORDER):
        lines.append(f"[Row]            {pin}")
        values = m["r_ohm"][i, i:min(i + PKG_R_BANDWIDTH, n - 1) + 1]
        lines.append("  ".join("0" if v == 0 else f"{v * 1e3:.1f}m" for v in values))
    for keyword, key, scale, suffix in (("Inductance Matrix", "l_h", 1e9, "nH"),
                                        ("Capacitance Matrix", "c_f", 1e12, "pF")):
        lines.append(f"[{keyword}]  Sparse_matrix")
        for i, pin in enumerate(PKG_PIN_ORDER):
            lines.append(f"[Row]            {pin}")
            lines.append("| Index   Value")
            for j in range(i, n):
                if j == i or m[key][i, j] != 0:
                    lines.append(f"{PKG_PIN_ORDER[j]:<8} {m[key][i, j] * scale:.3f}{suffix}")
    lines += ["[End Model Data]", f"[End Package Model]  | end of {PACKAGE_MODEL_NAME}", "[End]"]
    return "\n".join(lines) + "\n"


def write_files(directory: Path = DATA_DIR) -> tuple[Path, Path]:
    """Write both files into directory (default tests/data/ibis); returns their paths."""
    directory.mkdir(parents=True, exist_ok=True)
    ibs, pkg = directory / IBS_FILE_NAME, directory / PKG_FILE_NAME
    ibs.write_bytes(render_ibs().encode("ascii"))
    pkg.write_bytes(render_pkg().encode("ascii"))
    return ibs, pkg


if __name__ == "__main__":
    for path in write_files():
        print(path.name, path.stat().st_size, "bytes")
