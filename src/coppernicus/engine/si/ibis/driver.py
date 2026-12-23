"""IBIS driver (Ku/Kd switching coefficients) and receiver as elements of the native transient engine
(spec A2 "IBIS driver", "Double counting"; task 0.4b).

Physics (the behavioural buffer the IBIS data describe)
-------------------------------------------------------
With the die pad voltage V and IBIS's sign convention (currents positive INTO the component; IBIS
8.0 section 3.2 rule 11), a push-pull buffer is

    I_in(V, t) = Ku(t)·I_pu(V_pu − V) + Kd(t)·I_pd(V − V_pd) + I_pc(V_pc − V) + I_gc(V − V_gc)
                 + C_comp·dV/dt

* I_pu, I_pd, I_pc, I_gc: the [Pullup], [Pulldown], [POWER Clamp], [GND Clamp] I-V tables of the
  corner (section 6.1), piecewise linear through their points and extrapolated linearly beyond them
  (as the engine's table conductance is). [Pullup] and [POWER Clamp] are "Vcc-relative",
  Vtable = Vcc − Voutput, their Vcc being the [Pullup Reference] / [POWER Clamp Reference] or else
  the [Voltage Range] of the corner; [Pulldown] and [GND Clamp] are referenced to their [...
  Reference] or else 0 V (section 6.1, the four reference keywords and the tables' "Other Notes").
* Tables minus clamps (section 6.1, [Pulldown]... "Other Notes"): the clamp tables are "constantly
  present", and [Pullup]/[Pulldown] are "the difference of the 3-stated and the enabled buffer's
  tables", so the simulator adds the four tables without double counting. Nothing is subtracted
  here: the file did it; each clamp enters once, in the driver and in the receiver.
* Ku(t), Kd(t): the switching coefficients (0 = off, 1 = fully on). The IBIS specification does not
  define them; it gives [Rising/Falling Waveform] V-T tables into known fixtures. The common
  practice, used here, is the per-time-point KCL solve of Y. Wang and H. N. Tan, "The development of
  analog SPICE behavioral model based on IBIS model", Proc. Ninth Great Lakes Symposium on VLSI
  (GLSVLSI '99), Ypsilanti MI, March 1999, pp. 101–104, doi:10.1109/GLSV.1999.757386 (the
  bibliographic record was checked; the paper's text was NOT read for this module, so its equation
  form is UNVERIFIED and no equation number is claimed). KiCad's KIBIS (kibis.cpp) was consulted
  for its two-waveform, one-waveform and ramp-only approaches through a description of its logic;
  no code was copied. darter was not consulted (the brief lists it as a reference; not done).
* C_comp: die capacitance, included in the waveforms and the [Ramp], excluded from the package
  (section 6.1 [Model], [Ramp], [Rising Waveform]). C_comp or the four C_comp_*, never both
  (section 6.1: "Under no circumstances should the EDA tool use the value of C_comp simultaneously
  with the values of the other C_comp_* subparameters"); see :func:`resolve_buffer`.
* Rails: ideal DC voltage sources, one per distinct reference voltage of an instance; supply noise
  (SSN) is not modelled in 0.6 (declared in every element's assumptions).

Method: Ku/Kd per edge (:func:`extract_switching`)
--------------------------------------------------
For each waveform k of an edge (fixture R_fixture to V_fixture, optional C_fixture and L_fixture;
IBIS 8.0 section 6.1 Figure 18: from the DUT pin, L_fixture in series, then C_fixture to ground,
then R_fixture to V_fixture; the table's voltage is taken at the DUT pin, which is the die pad since
the waveforms exclude the package), V_k(t) between the table's points is the monotone cubic
(PCHIP, Fritsch–Carlson; ``scipy.interpolate.PchipInterpolator``) through them: it passes through
every point, does not overshoot them, and gives dV_k/dt analytically (zero at a local extremum of
the data). Why not V_k(t) linear between the rows: its dV/dt, so the C_comp current subtracted
below, is then a staircase over each row interval, and Ku/Kd inherit its steps; on tables with
non-uniform rows (invented grids for the study: first steps 2 and 3 ps growing by ratios 1.035 and
1.025 up to 3 ns) that alone puts the recovered Ku/Kd 3 % of full scale off the truth at any grid
refinement, beyond the 2 % gate (the public study
``test_extraction_convergence_on_non_uniform_tables`` of the task 0.4b tests). The extraction grid is
the union of the tables' times, each interval cut into :data:`EXTRACTION_SUBSTEPS` equal parts: the
engine interpolates Ku/Kd linearly between grid times, so a grid as coarse as the tables leaves a
second-order error on a sharp edge sampled on non-uniform rows. The same public study shows the
error falling at about second order with the factor (gate (a): 1.7e-3, 1.1e-4, 7.5e-6, 2.5e-6 of the
swing for 1, 4, 16, 32): 16 is in the converged range (doubling it changes gate (a) by 5e-6 of the
swing) at no measurable run-time cost. Outside its own span a table holds its first/last value
with dV/dt = 0 (the DC states section 6.1 requires there). The fixture's current into the pad i_k(t)
follows from V_k(t): (V_fixture − V)/R_fixture − C_fixture·dV/dt without L_fixture, or the exact
first-order-hold solution of the fixture's linear state equations driven by V(t) piecewise linear on
the grid with it (from the DC state at the first row). At every grid time the KCL of each waveform,

    Ku·I_pu(V_pu − V_k) + Kd·I_pd(V_k − V_pd)
        = i_k − I_pc(V_pc − V_k) − I_gc(V_k − V_gc) − C_comp·dV_k/dt,

gives one row: two waveforms give a 2×2 system solved exactly (its condition number is returned,
above :data:`CONDITION_LIMIT` it is an error); more than two are solved by least squares (IBIS
gives no rule; declared); one waveform gives one equation, closed by Kd = 1 − Ku (the
complementary assumption, as KIBIS's one-waveform path; flagged ``reduced_accuracy``); none gives
the [Ramp]-only path: the pad waveform into the [Ramp] load (section 9, 3) b: R_load, default
50 ohm, to GND for the rising edge, to POWER for the falling edge) is taken as a straight line from
the DC level of the initial state to that of the final state at the [Ramp] slope dV/dt
(section 9, 3) d: "the EDA tool extrapolates this value to span the required voltage swing"),
starting at the stimulus, and solved with Kd = 1 − Ku (flagged ``reduced_accuracy``; the C_comp
term makes Ku/Kd jump at the ramp's two corners; KIBIS instead ramps the coefficients linearly over
the 20–80 % time / 0.6). Ku and Kd are NOT clipped to [0, 1]: their range is returned and an
excursion beyond :data:`EXCURSION_WARN` is a warning.

[Ramp] consistency (:func:`ramp_consistency`): for an edge with waveforms, the file's own waveform
into the [Ramp] load is compared with its [Ramp] from the tables alone (20-80 % dV/dt, the rows read
piecewise linearly, within the resolution of the rows); a disagreement is a warning ("the file is
inconsistent"): the driver follows the waveforms, so it then cannot reproduce the [Ramp].

The waveform times are times since the stimulus (section 6.1: tables are "time correlated" to the
input stimulus, "the first line in each waveform table should be assumed to be the reference point
in time"): the earliest first time t0 of an edge's tables is taken as the stimulus, a table time t
being t − t0 after it (``EdgeSwitching.table_t0_s``); tables of one edge that start at different
times keep their offsets, with a warning (the sentence can also be read per table).

Resources (spec A7: IBIS files are untrusted input): the parser bounds each table, the extraction
bounds its own work, grid points × waveforms used <= :data:`MAX_EXTRACTION_POINTS`, refused with an
:class:`IbisDriverError` before any array is allocated.

Driver element (:meth:`DriverModel.element`, :func:`ibis_driver`)
-----------------------------------------------------------------
Built from (model, corner, stimulus edges): a :class:`~coppernicus.engine.si.circuit.Subcircuit`
of primitive IR elements, so the engine and the SPICE exporter need nothing new:

* ``<name>.pullup``: ``TableConductance(<name>.vpu, die, Vtable, −I, k=Ku(t))`` (the current from the
  rail to the pad is minus the current into the pin; ``circuit.py`` docstring);
* ``<name>.pulldown``: ``TableConductance(die, <ref>, Vtable, I, k=Kd(t))``;
* ``<name>.power_clamp`` / ``<name>.gnd_clamp``: the same without k;
* ``<name>.c_comp`` from the die to ground (section 6.1 names no reference for C_comp; with ideal
  rails every rail gives the same dynamics), or ``<name>.c_comp_<structure>`` from the die to each
  structure's reference node;
* ``<name>.V..``: the ideal rails; the package (:class:`LumpedPackage`): die − L_pkg − R_pkg − pin,
  C_pkg from the pin to ground (the order of Figure 18's R/L/C_dut, which section 6.1 calls
  "analogous to the package parameters R_pkg, C_pkg, and L_pkg"), as lumped elements.

Ku(t)/Kd(t) of a stimulus (:meth:`DriverModel.switching`): the edges alternate (rising, falling,
...), each edge's Ku/Kd shifted to its time; before the first edge the state is the first edge's
initial one; an edge holds its last value until the next edge; at the next edge the coefficients
jump to the new edge's first values (a k(t) value jump, damped by the engine's backward-Euler
sub-steps). If the next edge comes before the previous one has settled (its Ku and Kd within
:data:`SETTLED_K` of their final values) the previous edge is cut there, with a warning naming the
jump; a jump between a settled edge's end and the next edge's start (data that do not close
exactly) is listed in the assumptions.

Receiver element (:func:`ibis_receiver`): the clamps and C_comp (C_comp_*) only, with the package.

Double counting (spec A2): the waveforms include C_comp and exclude the package, so the
extraction subtracts C_comp and uses no package; the package enters only the element; pad copper
capacitance comes from the board extraction, never from IBIS (no element here adds it).

Corners (section 9): min = slow/weak, max = fast/strong; tables, waveforms, [Ramp], references and
V_fixture_min/max are read from the corner's column; C_comp (whose min/max columns are the
smallest/largest magnitudes) is paired conservatively: the largest with the slow/weak corner, the
smallest with the fast/strong one (section 9: "The conservative approach to using IBIS data will
associate large C_comp values with slow, weak models, and the small C_comp values with fast, strong
models"); a caller may name the column instead (``c_comp_column``). [Package] R/L/C are paired the
same way, by magnitude (coordinator's ruling, Step D review I: section 9 orders their min/max columns
by magnitude and states the conservative direction only for C_comp; the same direction is taken):
the larger of min/max at the min (slow/weak) corner, the smaller at max (fast/strong), typ at typ,
each quantity on its own (``LumpedPackage.columns`` says which column each took); a caller may name
one column instead (``package_corner``). An NA min or max is the typ value, with a warning. Package
precedence (section 7.2): [Package Model] > [Pin] R/L/C > [Package]; a [Define Package Model] gives
its matrices' diagonal entries, with a warning when the mutual terms (which 0.6 ignores) are not
zero.

ECL models (Model_type Input_ECL, Output_ECL, I/O_ECL, 3-state_ECL) differ in three places (IBIS 8.0):

* [Pulldown] is Vcc-relative like [Pullup], Vtable = Vcc − Voutput (section 6.1, the tables' "Other
  Notes": for ECL models "in both of these cases, the data are referenced to the Vcc supply voltage"),
  and the two structures "share the same power reference terminal" ([Composite Current]). Both refer to
  the [Pullup Reference], else the [Voltage Range]; a [Pulldown Reference] at another voltage is not
  used, with a warning. The output is an emitter follower: both structures source current, and only a
  load to a lower voltage pulls the pad down (:mod:`.ecl` checks that the circuit has one);
* the [Ramp] load of both edges is R_load to Vterm = Vcc − 2 V (section 9, 3) b);
* between its two states an emitter follower is not two structures half on: its base moves, and its I-V
  curve with it, along the voltage axis. So one unknown Ku(t) (Kd = 1 − Ku) moves and blends the two
  tables, D being the voltage between them (:func:`_ecl_shift_v`)::

      I_in = Ku·I_pu(Vt − D(1 − Ku)) + Kd·I_pd(Vt + D(1 − Kd)),   Vt = Vcc − V

  which is each table itself in its own state, and one curve sliding by D when the two are the same curve.
  Ku(t) is found from the same KCL (bisection: the current rises with Ku; several waveforms: their
  equations summed); where the output is cut off and the KCL says nothing, Ku = 0. Ku·I_pu + Kd·I_pd with
  tables that stay in place reproduces the file's own load as well, but in another one it moved the 50 %
  crossing of a synthetic follower by up to 38 % of its 20-80 % time, the rising and the falling edge in
  opposite directions: a false skew in a pair (``tests/si_refs/ecl_truth.py``). In the element the two
  rails of the tables are sources that move with Ku. It is flagged ``reduced_accuracy``: the file does not
  say that its output is a follower with a stiff base.

Refused, with the reason (IbisDriverError): a model listed unsupported by the parser; a driver type
other than Output, I/O, 3-state or their ECL forms (a receiver: Input, I/O, 3-state or theirs); an ECL
driver whose tables do not source current into its own [Ramp] load; a driver without [Pullup] or
[Pulldown]; an I-V table whose voltages do not strictly increase (not reordered); waveforms with
R_dut/L_dut/C_dut (section 6.1 Note: "strongly discouraged"; not supported in 0.6); no waveform
and no [Ramp]; a singular KCL system.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

import numpy as np
from scipy.interpolate import PchipInterpolator
from scipy.linalg import expm
from scipy.optimize import brentq

from coppernicus.engine.si.circuit import (
    GROUND,
    Capacitor,
    Dc,
    Inductor,
    Pwl,
    Resistor,
    Subcircuit,
    TableConductance,
    VoltageSource,
)

from .model import Component, Corners, IVTable, Model, PackageModel, Waveform

CORNERS = ("typ", "min", "max")
EDGES = ("rising", "falling")
ECL_TYPES = ("input_ecl", "output_ecl", "i/o_ecl", "3-state_ecl")
DRIVER_TYPES = ("output", "i/o", "3-state", "output_ecl", "i/o_ecl", "3-state_ecl")
RECEIVER_TYPES = ("input", "i/o", "3-state", "input_ecl", "i/o_ecl", "3-state_ecl")

#: An edge has settled once its Ku and Kd are within this of their final values (dimensionless).
SETTLED_K = 1e-3
#: Ku or Kd further than this outside [0, 1] is a warning (they are never clipped).
EXCURSION_WARN = 0.05
#: A KCL system (2×2 or least squares) with a larger 2-norm condition number is refused.
CONDITION_LIMIT = 1e8
#: Interior points of a [Ramp]-only edge's Ku/Kd.
RAMP_POINTS = 200
#: Equal parts each interval of the waveform tables' union is cut into for Ku/Kd (module docstring,
#: "Method": the convergence study on public data, test_extraction_convergence_on_non_uniform_tables).
EXTRACTION_SUBSTEPS = 16
#: Work budget of one edge's extraction (spec A7, IBIS files are untrusted input): extraction grid points
#: x waveforms used. The parser bounds each table (1000 rows, 100 waveforms per model) but not their
#: product: 99 tables of 1000 rows on unshared times would make 1.6M grid points and arrays of GB. One
#: million is 15x the largest realistic case measured (two 1000-row tables on unshared times: 31,953
#: points x 2), about 24 MB for the KCL arrays; above it the extraction is refused before anything is
#: allocated (IbisDriverError with a hint). Time, measured with L_fixture (its per-point loop is the
#: cost; tables of 1000 rows on unshared random times, L_fixture 2 nH, C_fixture 3 pF, one edge at one
#: corner, on the dev Mac at load 1.8): 0.21 s for 2 tables (64k points x waveforms), 0.87 s for 4
#: (256k), 1.8 s for 6 (575k), 2.5 s for 7 (783k, the most such tables under the budget); the M1
#: review C measured up to 4.9 s per edge on a loaded machine. A driver extracts both edges at each
#: corner, so a file at the budget can cost about 5 to 10 s per corner (15 to 30 s for three corners).
MAX_EXTRACTION_POINTS = 1_000_000
#: [Ramp] R_load when the file gives none (IBIS 8.0 section 6.1 [Ramp]: "the default 50-ohm load").
DEFAULT_R_LOAD_OHM = 50.0
#: An ECL output's termination voltage below its supply (IBIS 8.0 section 9, 3) b: "Vterm = VCC - 2 V").
ECL_VTERM_DROP_V = 2.0

_TABLES = (("pullup", "[Pullup]"), ("pulldown", "[Pulldown]"), ("power_clamp", "[POWER Clamp]"),
           ("gnd_clamp", "[GND Clamp]"))
_PIECES = ("pullup", "pulldown", "power_clamp", "gnd_clamp")


#: Why an ECL driver is flagged ``reduced_accuracy``.
ECL_REASON = ("ECL output taken as an emitter follower whose base moves between its two states: Ku from one "
              "KCL equation, its two tables moved along the voltage axis and blended (the file does not give "
              "what the output does between its states in another load)")


class IbisDriverError(ValueError):
    """A model, corner, stimulus or package that cannot be built into a driver or receiver; the
    message names the model, the keyword and the reason."""


# ------------------------------------------------------------------------------------- buffer

@dataclass(frozen=True)
class CComp:
    """The die capacitance used: ``pieces_f`` ((structure, value in F), ...) with structure
    ``"c_comp"`` for C_comp or one of pullup/pulldown/power_clamp/gnd_clamp for C_comp_*;
    ``total_f`` their sum (what the waveform extraction subtracts: with ideal rails the pieces act
    as one capacitance); ``source`` "C_comp" or "C_comp_*"; ``reason`` why, and which column."""

    total_f: float
    pieces_f: tuple
    source: str
    reason: str


@dataclass(frozen=True)
class Buffer:
    """One [Model] at one corner, as the driver and receiver use it: each I-V table
    (``pullup_v_a``, ``pulldown_v_a``, ``power_clamp_v_a``, ``gnd_clamp_v_a``) as (table voltages in
    V, currents into the pin in A) of the corner's column, or None when the model has none; the four
    reference voltages (V); ``power_v`` the POWER rail of the [Ramp] falling-edge
    load ([Voltage Range], else the pull-up reference); the C_comp used; what was assumed."""

    model_name: str
    model_type: str
    corner: str
    pullup_v_a: Optional[tuple]
    pulldown_v_a: Optional[tuple]
    power_clamp_v_a: Optional[tuple]
    gnd_clamp_v_a: Optional[tuple]
    pullup_ref_v: float
    pulldown_ref_v: float
    power_clamp_ref_v: float
    gnd_clamp_ref_v: float
    power_v: float
    c_comp: CComp
    assumptions: tuple = ()
    warnings: tuple = ()
    ecl_shift_v: float = 0.0              # an ECL model's D (module docstring); 0 for any other

    @property
    def ecl(self) -> bool:
        """An ECL model: its [Pulldown] table is Vcc-relative (module docstring)."""
        return self.model_type.lower() in ECL_TYPES

    def ramp_load_v(self, edge: str) -> float:
        """The voltage the [Ramp] load of ``edge`` goes to (IBIS 8.0 section 9, 3) b): GND for the rising
        edge and POWER for the falling one; Vcc - 2 V for both edges of an ECL model."""
        if self.ecl:
            return self.pullup_ref_v - ECL_VTERM_DROP_V
        return 0.0 if edge == "rising" else self.power_v

    def table_currents_a(self, v_pad_v) -> dict:
        """Each table's current into the pin at the pad voltages (A), at its own table voltage
        (Vcc-relative for the pull-up and power clamp, and an ECL model's pull-down), Ku and Kd not
        applied."""
        v = np.asarray(v_pad_v, dtype=float)
        out = {}
        for key, ref, rel in (("pullup", self.pullup_ref_v, True),
                              ("pulldown", self.pulldown_ref_v, self.ecl),
                              ("power_clamp", self.power_clamp_ref_v, True),
                              ("gnd_clamp", self.gnd_clamp_ref_v, False)):
            table = getattr(self, f"{key}_v_a")
            x = (ref - v) if rel else (v - ref)
            out[key] = np.zeros(v.shape) if table is None else _pwl(table[0], table[1], x)
        return out

    def pad_current_a(self, v_pad_v, ku: float, kd: float) -> np.ndarray:
        """Static current into the pin: Ku·I_pu + Kd·I_pd + I_pc + I_gc (each clamp once)."""
        c = self.table_currents_a(v_pad_v)
        if self.ecl:
            return self.ecl_current_a(v_pad_v, ku, kd) + c["power_clamp"] + c["gnd_clamp"]
        return ku * c["pullup"] + kd * c["pulldown"] + c["power_clamp"] + c["gnd_clamp"]

    def ecl_current_a(self, v_pad_v, ku, kd) -> np.ndarray:
        """An ECL model's output structures alone: the two tables moved by D and blended (module
        docstring)."""
        x = self.pullup_ref_v - np.asarray(v_pad_v, dtype=float)
        return (ku * _pwl(*self.pullup_v_a, x - self.ecl_shift_v * (1.0 - ku))
                + kd * _pwl(*self.pulldown_v_a, x + self.ecl_shift_v * (1.0 - kd)))

    def dc_pad_voltage_v(self, ku: float, kd: float, r_ohm: float, v_load_v: float) -> float:
        """The DC pad voltage with constant Ku, Kd into ``r_ohm`` to ``v_load_v`` (brentq; the pad
        current is taken to rise with V, so the root is unique)."""
        def f(v: float) -> float:
            return (v_load_v - v) / r_ohm - float(self.pad_current_a(np.array([v]), ku, kd)[0])

        span = max(abs(self.pullup_ref_v), abs(self.power_clamp_ref_v), abs(v_load_v), 1.0)
        lo, hi = -10.0 * span, 10.0 * span
        if not (f(lo) > 0.0 > f(hi)):
            raise IbisDriverError(f"model {self.model_name!r} ({self.corner}): no DC pad voltage with Ku = "
                                  f"{ku:g}, Kd = {kd:g} into {r_ohm:g} ohm to {v_load_v:g} V within "
                                  f"[{lo:g}, {hi:g}] V")
        return float(brentq(f, lo, hi, xtol=1e-15, rtol=4 * np.finfo(float).eps, maxiter=500))


def _pwl(vp: np.ndarray, ip: np.ndarray, x) -> np.ndarray:
    """Piecewise linear through (vp, ip), extrapolated linearly with the end segments' slopes (the
    engine's TableConductance evaluation)."""
    x = np.asarray(x, dtype=float)
    seg = np.searchsorted(vp[1:-1], x, side="right")
    slope = np.diff(ip) / np.diff(vp)
    return ip[seg] + slope[seg] * (x - vp[seg])


def _check_corner(corner: str, what: str = "corner") -> None:
    if corner not in CORNERS:
        raise IbisDriverError(f"{what} must be one of {', '.join(CORNERS)}, got {corner!r}")


def _iv(table: Optional[IVTable], corner: str, what: str, model: str, notes: list, warns: list):
    if table is None:
        return None
    v = np.asarray(table.voltage_v, dtype=float)
    where = f"model {model!r} {what}" + (f" (line {table.line})" if table.line else "")
    if v.size < 2 or not np.all(np.isfinite(v)) or not np.all(np.diff(v) > 0.0):
        raise IbisDriverError(f"{where}: the voltages are not strictly increasing; a table conductance "
                              "needs them so (the file's rows are not reordered)")
    col = corner
    cur = np.asarray(getattr(table, f"current_{corner}_a"), dtype=float)
    if corner != "typ" and np.isnan(cur).all():
        warns.append(f"{where}: the {corner} column is all NA; the typ column is used at the {corner} corner")
        col, cur = "typ", np.asarray(table.current_typ_a, dtype=float)
    ok = ~np.isnan(cur)
    if ok.sum() < 2:
        raise IbisDriverError(f"{where}: fewer than 2 numeric rows in the {col} column")
    if not ok.all():
        notes.append(f"{where}: {int((~ok).sum())} NA row(s) of the {col} column skipped (linear "
                     "interpolation across them)")
    return v[ok].copy(), cur[ok].copy()


def _corner_value(c: Optional[Corners], corner: str, what: str, warns: list) -> Optional[float]:
    if c is None:
        return None
    v = getattr(c, corner)
    if v is None:
        if c.typ is None:
            raise IbisDriverError(f"{what}: no typ value")
        warns.append(f"{what}: NA at the {corner} corner; the typ value {c.typ:g} is used")
        v = c.typ
    return float(v)


_PAIRING = ("section 9 pairing (IBIS 8.0 section 9: the C_comp min/max columns hold the smallest/largest "
            "magnitudes, and \"the conservative approach ... will associate large C_comp values with slow, "
            "weak models, and the small C_comp values with fast, strong models\"): typ column at typ, the "
            "larger of min/max at the min (slow/weak) corner, the smaller at max (fast/strong)")
_PACKAGE_PAIRING = ("the [Package] values paired by magnitude, as C_comp (coordinator's ruling, Step D "
                    "review I; IBIS 8.0 section 9 orders the min/max columns by magnitude and gives this "
                    "conservative direction for C_comp, \"large C_comp values with slow, weak models\"): typ "
                    "column at typ, the larger of min/max at the min (slow/weak) corner, the smaller at max "
                    "(fast/strong), each of R, L, C on its own")


def _paired_value(c: Corners, corner: str, column: Optional[str], what: str, warns: list) -> tuple:
    """(value, column used) of one typ/min/max quantity (a C_comp subparameter, a [Package] R/L/C) at
    ``corner``, paired by magnitude (section 9: the larger of min/max at the min corner, the smaller at
    max, typ at typ; an NA min or max: typ, with a warning), or from ``column`` when the caller names
    one (an NA there: typ, with a warning)."""
    if column is not None:
        v = getattr(c, column)
        if v is None:
            if c.typ is None:
                raise IbisDriverError(f"{what}: no typ value")
            warns.append(f"{what}: NA in the {column} column chosen by the caller; typ used")
            return float(c.typ), "typ"
        return float(v), column
    if corner == "typ" or c.min is None or c.max is None:
        if corner != "typ":
            warns.append(f"{what}: NA in its min or max column; typ used at the {corner} corner")
        if c.typ is None:
            raise IbisDriverError(f"{what}: no typ value")
        return float(c.typ), "typ"
    big, small = (("min", c.min), ("max", c.max)) if c.min >= c.max else (("max", c.max), ("min", c.min))
    return (float(big[1]), big[0]) if corner == "min" else (float(small[1]), small[0])


def _c_comp(model: Model, corner: str, column: Optional[str], warns: list) -> CComp:
    pieces = [(s, getattr(model, f"c_comp_{s}_f")) for s in _PIECES
              if getattr(model, f"c_comp_{s}_f") is not None]
    how = (f"column {column!r} chosen by the caller (overrides the section 9 pairing)" if column is not None
           else _PAIRING)
    if pieces:
        values = [(s, *_paired_value(c, corner, column, f"model {model.name!r} C_comp_{s}", warns))
                  for s, c in pieces]
        reason = ("C_comp_* used: IBIS 8.0 section 6.1 [Model] gives each structure's die capacitance, "
                  "\"connected in parallel with their corresponding I-V tables\" (between the pad and that "
                  "table's reference node); \"under no circumstances\" together with C_comp")
        if model.c_comp_f is not None:
            reason += "; C_comp is given too and is not used"
        source = "C_comp_*"
    elif model.c_comp_f is not None:
        what = f"model {model.name!r} C_comp"
        values = [("c_comp", *_paired_value(model.c_comp_f, corner, column, what, warns))]
        reason = ("C_comp used (no C_comp_* given), between the die pad and ground (section 6.1 names no "
                  "reference for C_comp; with ideal DC rails every rail gives the same dynamics)")
        source = "C_comp"
    else:
        raise IbisDriverError(f"model {model.name!r} has neither C_comp nor C_comp_* (section 6.1 requires "
                              "one)")
    cols = ", ".join(f"{s} {v:.6g} F ({col} column)" for s, v, col in values)
    for s, v, _ in values:
        if not (math.isfinite(v) and v >= 0.0):
            raise IbisDriverError(f"model {model.name!r}: C_comp {s} must be finite and >= 0, got {v!r}")
    return CComp(total_f=float(sum(v for _, v, _ in values)), pieces_f=tuple((s, v) for s, v, _ in values),
                 source=source, reason=f"{reason}; {cols}; {how}")


def resolve_buffer(model: Model, corner: str, *, c_comp_column: Optional[str] = None) -> Buffer:
    """The model's tables, references and C_comp at ``corner`` ("typ" | "min" | "max"; section 9:
    min = slow/weak, max = fast/strong). ``c_comp_column`` names the C_comp column to use instead of
    the section 9 pairing. Raises :class:`IbisDriverError` for an unsupported model or unusable data."""
    _check_corner(corner)
    if c_comp_column is not None:
        _check_corner(c_comp_column, "c_comp_column")
    if model.unsupported:
        raise IbisDriverError(f"model {model.name!r} cannot be simulated in 0.6: "
                              f"{'; '.join(model.unsupported)}")
    notes: list = []
    warns: list = []
    tables = {key: _iv(getattr(model, key), corner, what, model.name, notes, warns) for key, what in _TABLES}
    vr = _corner_value(model.voltage_range_v, corner, f"model {model.name!r} [Voltage Range]", warns)

    def ref(attr: str, kw: str, default: Optional[float], needed: bool) -> float:
        v = _corner_value(getattr(model, attr), corner, f"model {model.name!r} [{kw}]", warns)
        if v is not None:
            notes.append(f"model {model.name!r}: [{kw}] {v:g} V at the {corner} corner")
            return v
        if default is None:
            if needed:
                raise IbisDriverError(f"model {model.name!r}: neither [{kw}] nor [Voltage Range] is given "
                                      "(section 6.1 requires one)")
            return 0.0
        return default

    pu_ref = ref("pullup_reference_v", "Pullup Reference", vr, tables["pullup"] is not None)
    pc_ref = ref("power_clamp_reference_v", "POWER Clamp Reference", vr, tables["power_clamp"] is not None)
    ecl = model.model_type.lower() in ECL_TYPES
    if ecl:
        pd_ref = pu_ref
        given = _corner_value(model.pulldown_reference_v, corner,
                              f"model {model.name!r} [Pulldown Reference]", warns)
        if given is not None and tables["pulldown"] is not None and not math.isclose(given, pu_ref,
                                                                                     abs_tol=1e-9):
            warns.append(f"model {model.name!r}: [Pulldown Reference] {given:g} V is not used: an ECL "
                         f"model's [Pulldown] table refers to the supply of its [Pullup] ({pu_ref:g} V at "
                         f"the {corner} corner; IBIS 8.0 section 6.1)")
    else:
        pd_ref = ref("pulldown_reference_v", "Pulldown Reference", 0.0, False)
    gc_ref = ref("gnd_clamp_reference_v", "GND Clamp Reference", 0.0, False)
    power = vr if vr is not None else pu_ref
    c_comp = _c_comp(model, corner, c_comp_column, warns)
    absent = [what for key, what in _TABLES if tables[key] is None]
    notes.insert(0, f"model {model.name!r} ({model.model_type}) at the {corner} corner (IBIS 8.0 section 9: "
                    "min = slow/weak, max = fast/strong): I-V tables of that column, piecewise linear, "
                    f"extrapolated linearly; [Pullup]/[POWER Clamp] Vcc-relative to {pu_ref:g} / {pc_ref:g} "
                    + (f"V, [Pulldown] Vcc-relative too (an ECL model) to {pd_ref:g} V, [GND Clamp] relative "
                       f"to {gc_ref:g} V; the clamps always " if ecl else
                       f"V, [Pulldown]/[GND Clamp] relative to {pd_ref:g} / {gc_ref:g} V; the clamps "
                       "always ") +
                    "present and [Pullup]/[Pulldown] taken as the enabled minus the 3-stated buffer "
                    "(section 6.1), so each clamp is counted once"
                    + (f"; absent tables (zero current): {', '.join(absent)}" if absent else ""))
    notes.append(f"die capacitance: {c_comp.reason}")
    shift = _ecl_shift_v(tables["pullup"], tables["pulldown"]) if ecl else 0.0
    return Buffer(model.name, model.model_type, corner, tables["pullup"], tables["pulldown"],
                  tables["power_clamp"], tables["gnd_clamp"], pu_ref, pd_ref, pc_ref, gc_ref, float(power),
                  c_comp, tuple(notes), tuple(warns), shift)


def _ecl_shift_v(pullup: Optional[tuple], pulldown: Optional[tuple]) -> float:
    """D of an ECL model: how much further below Vcc the low state's table reaches the same currents as the
    high state's, the mean at a quarter, a half and all of 20 mA (about what the high state sources into 50
    ohm to Vcc - 2 V), or of the most both tables reach when that is less. 0 when a table is absent or sources
    nothing."""
    if pullup is None or pulldown is None:
        return 0.0
    top = min(20e-3, *(0.999 * float(-t[1].min()) for t in (pullup, pulldown)))
    if not top > 0.0:
        return 0.0
    out = []
    for i in (0.25 * top, 0.5 * top, top):
        at = []
        for v, cur in (pullup, pulldown):
            hit = np.flatnonzero(-cur >= i)
            k = int(hit[0]) if hit.size else 0
            if k == 0:
                return 0.0
            at.append(v[k - 1] + (v[k] - v[k - 1]) * (i + cur[k - 1]) / (cur[k - 1] - cur[k]))
        out.append(at[1] - at[0])
    return float(np.mean(out))


# ---------------------------------------------------------------------------------- extraction

@dataclass(frozen=True)
class EdgeSwitching:
    """Ku(t), Kd(t) of one edge at one corner, at ``times_s`` (s since the stimulus; a time may appear
    twice: a value jump, the first value before it). ``method``: "two_waveforms" | "least_squares"
    | "one_waveform" | "ramp" | "follower" (an ECL model); ``waveforms_used``; ``condition_max`` the
    largest 2-norm condition number of the per-time-point KCL systems (None for one equation); ``settle_s``
    the time after which Ku and Kd stay within :data:`SETTLED_K` of their final values;
    ``reduced_accuracy_reason`` None for two or more waveforms (never None for an ECL model);
    ``table_t0_s`` the waveform-table time taken as the stimulus (the tables' first time: a table time t is
    ``t - table_t0_s`` after the stimulus; 0 for [Ramp]);
    ``ramp_check`` the file's own [Ramp] against its waveform into the [Ramp] load
    (:func:`ramp_consistency`), None when there is nothing to compare."""

    edge: str
    times_s: np.ndarray
    ku: np.ndarray
    kd: np.ndarray
    method: str
    waveforms_used: int
    condition_max: Optional[float]
    settle_s: float
    reduced_accuracy_reason: Optional[str]
    assumptions: tuple = ()
    warnings: tuple = ()
    table_t0_s: float = 0.0
    ramp_check: Optional["RampCheck"] = None


def v_fixture_for(waveform: Waveform, corner: str) -> float:
    """The fixture voltage of a corner's column: V_fixture_min / V_fixture_max where given, else
    V_fixture (IBIS 8.0 section 6.1: "V_fixture defines the voltage for typ, min, and max supply
    conditions" unless the _min/_max subparameters are given)."""
    _check_corner(corner)
    if corner == "min" and waveform.v_fixture_min_v is not None:
        return float(waveform.v_fixture_min_v)
    if corner == "max" and waveform.v_fixture_max_v is not None:
        return float(waveform.v_fixture_max_v)
    if waveform.v_fixture_v is None:
        raise IbisDriverError(f"{waveform.edge} waveform (line {waveform.line}): no V_fixture")
    return float(waveform.v_fixture_v)


def _fixture_values(w: Waveform, what: str) -> tuple:
    for f, kw in (("r_dut_ohm", "R_dut"), ("l_dut_h", "L_dut"), ("c_dut_f", "C_dut")):
        v = getattr(w, f)
        if v is not None and v != 0.0:
            raise IbisDriverError(f"{what}: {kw} is given; R_dut/L_dut/C_dut are not supported in 0.6 (IBIS "
                                  "8.0 section 6.1: their use is \"strongly discouraged\")")
    r = w.r_fixture_ohm
    if r is None or not (math.isfinite(r) and r > 0.0):
        raise IbisDriverError(f"{what}: R_fixture must be finite and > 0, got {r!r}")
    c = 0.0 if w.c_fixture_f is None else float(w.c_fixture_f)
    ell = 0.0 if w.l_fixture_h is None else float(w.l_fixture_h)
    if not (math.isfinite(c) and c >= 0.0 and math.isfinite(ell) and ell >= 0.0):
        raise IbisDriverError(f"{what}: C_fixture and L_fixture must be finite and >= 0")
    return float(r), c, ell


def _fixture_current(t: np.ndarray, v: np.ndarray, dvdt: np.ndarray, r: float, v_fix: float, c: float,
                     ell: float) -> np.ndarray:
    """Current from the fixture into the pad (A) at the times ``t`` for the pad voltage ``v``
    (Figure 18: pad - L_fixture - node x (C_fixture to ground) - R_fixture - V_fixture).

    Without L_fixture node x is the pad: i = (V_fixture − v)/R − C·dv/dt. With it the states
    (i_L, v_x) obey L·di/dt = v_x − v, C·dv_x/dt = (V_fixture − v_x)/R − i_L
    (v_x = V_fixture − R·i_L when C = 0), integrated exactly for v linear between the samples
    (first-order hold: the matrix exponential of the system augmented with the input and its
    slope), from the DC state at t[0]."""
    if ell == 0.0:
        return (v_fix - v) / r - c * dvdt
    if c > 0.0:
        a = np.array([[0.0, 1.0 / ell], [-1.0 / c, -1.0 / (r * c)]])
        b = np.array([[-1.0 / ell, 0.0], [0.0, 1.0 / (r * c)]])
        x = np.array([(v_fix - v[0]) / r, v[0]])
    else:
        a = np.array([[-r / ell]])
        b = np.array([[-1.0 / ell, 1.0 / ell]])
        x = np.array([(v_fix - v[0]) / r])
    n, m = a.shape[0], b.shape[1]
    big = np.zeros((n + 2 * m, n + 2 * m))
    big[:n, :n], big[:n, n:n + m], big[n:n + m, n + m:] = a, b, np.eye(m)
    cache: dict = {}
    out = np.empty(t.shape)
    out[0] = x[0]
    for k in range(len(t) - 1):
        dt = float(t[k + 1] - t[k])
        key = round(dt, 30)
        if key not in cache:
            e = expm(big * dt)
            cache[key] = (e[:n, :n], e[:n, n:n + m], e[:n, n + m:] / dt)
        phi, g0, g1 = cache[key]
        u0, u1 = np.array([v[k], v_fix]), np.array([v[k + 1], v_fix])
        x = phi @ x + g0 @ u0 + g1 @ (u1 - u0)
        out[k + 1] = x[0]
    return out


def _union_times(times: list) -> np.ndarray:
    """The union of the tables' times, times closer than 1e-6 of the smallest table step merged."""
    grid = np.unique(np.concatenate(times))
    steps = [float(np.diff(t).min()) for t in times if len(t) > 1]
    tol = 1e-6 * min(steps) if steps else 0.0
    return grid[np.concatenate([[True], np.diff(grid) > tol])]


def _extraction_grid(grid: np.ndarray) -> np.ndarray:
    """The union of the tables' times (:func:`_union_times`), each interval cut into
    :data:`EXTRACTION_SUBSTEPS` equal parts."""
    m = EXTRACTION_SUBSTEPS
    frac = np.arange(1, m + 1) / m
    inner = (grid[:-1, None] + np.diff(grid)[:, None] * frac[None, :]).ravel()
    inner[m - 1::m] = grid[1:]                         # the table times themselves, exactly
    return np.concatenate([grid[:1], inner])


_GRID_NOTE = ("Ku/Kd on the union of the waveform tables' times with each interval cut in "
              f"{EXTRACTION_SUBSTEPS}; each table's V(t) and dV/dt from the monotone cubic (PCHIP) through "
              "its points (V(t) linear between the rows would make dV/dt, so the C_comp current, a "
              "staircase, and Ku/Kd with it), held at its first/last (DC) value with dV/dt = 0 outside its "
              "own span")


def _waveform_on_grid(grid: np.ndarray, t: np.ndarray, v: np.ndarray) -> tuple:
    """(V, dV/dt) of one table on the extraction grid: PCHIP inside its span, held outside."""
    pchip = PchipInterpolator(t, v, extrapolate=False)
    inside = (grid >= t[0]) & (grid <= t[-1])
    x = np.clip(grid, t[0], t[-1])
    vg = np.where(inside, pchip(x), np.where(grid < t[0], v[0], v[-1]))
    dg = np.where(inside, pchip.derivative()(x), 0.0)
    return vg, dg


@dataclass(frozen=True)
class RampCheck:
    """A file's own [Ramp] against its own waveform table into the [Ramp] load, from the tables
    alone (no simulation): ``waveform`` the table's 1-based position among the edge's tables,
    ``line`` its line; the 20-80 % dV/dt of the table and of the [Ramp] (V/s); their relative
    difference; the tolerance the table's sampling resolves; ``consistent`` difference <= tolerance."""

    edge: str
    corner: str
    waveform: int
    line: Optional[int]
    table_rate_v_per_s: float
    ramp_rate_v_per_s: float
    relative_difference: float
    tolerance: float
    consistent: bool


def _first_crossing(t: np.ndarray, v: np.ndarray, level: float, rising: bool) -> Optional[tuple]:
    """(time, bracketing row interval) of the first crossing of ``level``, linear between rows."""
    s = (v - level) if rising else (level - v)
    hit = np.flatnonzero(s >= 0.0)
    if hit.size == 0 or hit[0] == 0:
        return None
    k = int(hit[0])
    return float(t[k - 1] + (t[k] - t[k - 1]) * (-s[k - 1]) / (s[k] - s[k - 1])), float(t[k] - t[k - 1])


def ramp_consistency(model: Model, buffer: Buffer, edge: str) -> Optional[RampCheck]:
    """The model's [Ramp] at the buffer's corner against its first waveform table of ``edge`` whose
    fixture is the [Ramp] load (IBIS 8.0 section 9, 3) b: R_load, default 50 ohm, to GND for the
    rising edge, to POWER for the falling edge, to Vcc - 2 V for both of an ECL model; no C_fixture,
    L_fixture or R/L/C_dut), from the file's tables only. None when the model has no [Ramp], the corner's
    [Ramp] entry is NA, or no table has that fixture and data at the corner.

    The table's 20-80 % dV/dt: 0.6 x its swing (first to last row, the DC states section 6.1 asks
    the rows to start and end at) over the time between its first crossings of the 20 % and 80 %
    levels, the rows read piecewise linearly (a table read as its data points; no interpolation rule
    for V-T rows was found in IBIS 8.0 section 6.1 for this module, UNVERIFIED that none exists
    elsewhere in the specification). Tolerance, the one of the task 0.4b gate (b)(1): the data fix a
    crossing only to the row interval that brackets it; dt is the longest interval holding the 20 %
    or the 80 % crossing over the edge's tables with data at the corner (the data the driver is
    extracted from); allowing each crossing half of it, the 20-80 % time is known within +-dt and the
    rate within dt/T, T the [Ramp]'s own 20-80 % time."""
    if model.ramp is None:
        return None
    rate = getattr(model.ramp.dv_dt_r if edge == "rising" else model.ramp.dv_dt_f, buffer.corner)
    if rate is None or not (rate.dv_v > 0.0 and rate.dt_s > 0.0):
        return None
    r_load = DEFAULT_R_LOAD_OHM if model.ramp.r_load_ohm is None else float(model.ramp.r_load_ohm)
    v_load = buffer.ramp_load_v(edge)
    tables = model.rising_waveforms if edge == "rising" else model.falling_waveforms
    for j, w in enumerate(tables):
        if (w.c_fixture_f or w.l_fixture_h or w.r_dut_ohm or w.l_dut_h or w.c_dut_f
                or w.r_fixture_ohm is None or not math.isclose(w.r_fixture_ohm, r_load, rel_tol=1e-9)):
            continue
        try:
            v_fix = v_fixture_for(w, buffer.corner)
        except IbisDriverError:
            continue
        if not math.isclose(v_fix, v_load, rel_tol=0.0, abs_tol=1e-9):
            continue
        v_all = np.asarray(getattr(w, f"v_{buffer.corner}_v"), dtype=float)
        ok = ~np.isnan(v_all)
        if ok.sum() < 2:
            continue
        t, v = np.asarray(w.time_s, dtype=float)[ok], v_all[ok]
        swing = float(v[-1] - v[0])
        if swing == 0.0:
            continue
        c20 = _first_crossing(t, v, v[0] + 0.2 * swing, swing > 0.0)
        c80 = _first_crossing(t, v, v[0] + 0.8 * swing, swing > 0.0)
        if c20 is None or c80 is None or not c80[0] > c20[0]:
            continue
        table_rate = 0.6 * abs(swing) / (c80[0] - c20[0])
        ramp_rate = rate.dv_v / rate.dt_s
        diff = abs(table_rate - ramp_rate) / ramp_rate
        dt = max(c20[1], c80[1])
        for other in tables:
            col = np.asarray(getattr(other, f"v_{buffer.corner}_v"), dtype=float)
            to = np.asarray(other.time_s, dtype=float)[~np.isnan(col)]
            if to.size > 1:
                k = np.clip(np.searchsorted(to, [c20[0], c80[0]]), 1, to.size - 1)
                dt = max(dt, float((to[k] - to[k - 1]).max()))
        tol = dt / rate.dt_s
        return RampCheck(edge, buffer.corner, j + 1, w.line, table_rate, ramp_rate, diff, tol, diff <= tol)
    return None


def _ramp_note(model: Model, buffer: Buffer, edge: str, tag: str, notes: list,
               warns: list) -> Optional[RampCheck]:
    """The [Ramp] consistency of an edge with waveforms, as a note, or as a warning when the file
    disagrees with itself (task 0.4b, coordinator ruling: the user sees it in the driver)."""
    check = ramp_consistency(model, buffer, edge)
    if check is None:
        if model.ramp is not None:
            notes.append(f"{tag}: no waveform table into the [Ramp] load with data at this corner (or the "
                         "[Ramp] entry is NA): the [Ramp] is not checked against the tables")
        return None
    where = f"waveform {check.waveform}" + (f" (line {check.line})" if check.line else "")
    text = (f"the file's own {where} into the [Ramp] load has a 20-80 % dV/dt of "
            f"{check.table_rate_v_per_s:.6g} V/s, its [Ramp] {check.ramp_rate_v_per_s:.6g} V/s: relative "
            f"difference {check.relative_difference:.3g}, tolerance {check.tolerance:.3g} (the tables' "
            "longest row interval at the crossings over the [Ramp] time; from the tables, no simulation)")
    if check.consistent:
        notes.append(f"{tag}: [Ramp] consistent with the waveform tables: {text}")
    else:
        warns.append(f"{tag}: the file is inconsistent: {text}; the driver follows the waveform tables, so "
                     "a simulation into the [Ramp] load reproduces the table, not the [Ramp]")
    return check


def _settle(times: np.ndarray, ku: np.ndarray, kd: np.ndarray) -> float:
    off = (np.abs(ku - ku[-1]) > SETTLED_K) | (np.abs(kd - kd[-1]) > SETTLED_K)
    idx = np.flatnonzero(off)
    return 0.0 if idx.size == 0 else float(times[min(idx[-1] + 1, len(times) - 1)])


def _excursion(ku: np.ndarray, kd: np.ndarray, what: str, notes: list, warns: list) -> None:
    notes.append(f"{what}: Ku in [{ku.min():.4g}, {ku.max():.4g}], Kd in [{kd.min():.4g}, {kd.max():.4g}] "
                 "(not clipped to [0, 1])")
    out = max(-ku.min(), -kd.min(), ku.max() - 1.0, kd.max() - 1.0)
    if out > EXCURSION_WARN:
        warns.append(f"{what}: Ku/Kd reach {out:.3g} outside [0, 1] (more than {EXCURSION_WARN:g}): the I-V "
                     "tables and the waveforms do not agree well; kept as solved, not clipped")


def extract_switching(model: Model, buffer: Buffer, edge: str) -> EdgeSwitching:
    """Ku(t), Kd(t) of one edge (module docstring, "Method") from the model's waveforms of that edge
    at the buffer's corner, or from its [Ramp] when it has none."""
    if edge not in EDGES:
        raise IbisDriverError(f"edge must be 'rising' or 'falling', got {edge!r}")
    if buffer.pullup_v_a is None or buffer.pulldown_v_a is None:
        raise IbisDriverError(f"model {model.name!r}: a driver needs [Pullup] and [Pulldown] "
                              "(open-drain/source drivers are not supported in 0.6)")
    corner = buffer.corner
    notes: list = []
    warns: list = []
    tag = f"model {model.name!r} {edge} edge at the {corner} corner"
    tables = model.rising_waveforms if edge == "rising" else model.falling_waveforms
    waves = []
    for j, w in enumerate(tables):
        what = f"model {model.name!r} {edge} waveform {j + 1}" + (f" (line {w.line})" if w.line else "")
        r, c_fix, l_fix = _fixture_values(w, what)
        v_all = np.asarray(getattr(w, f"v_{corner}_v"), dtype=float)
        ok = ~np.isnan(v_all)
        if ok.sum() < 2:
            warns.append(f"{what}: no data in the {corner} column; not used at this corner")
            continue
        t, v = np.asarray(w.time_s, dtype=float)[ok], v_all[ok]
        v_fix = v_fixture_for(w, corner)
        waves.append((t, v, r, v_fix, c_fix, l_fix))
        notes.append(f"{what}: fixture R_fixture {r:g} ohm to V_fixture {v_fix:g} V"
                     + (f", C_fixture {c_fix:g} F" if c_fix else "")
                     + (f", L_fixture {l_fix:g} H" if l_fix else "")
                     + (" (C_fixture/L_fixture absent: zero, section 6.1)"
                        if w.c_fixture_f is None and w.l_fixture_h is None else ""))
    if not waves:
        return _ramp_switching(model, buffer, edge, tag, notes, warns)
    check = _ramp_note(model, buffer, edge, tag, notes, warns)

    union = _union_times([wv[0] for wv in waves])
    points = (len(union) - 1) * EXTRACTION_SUBSTEPS + 1
    if points * len(waves) > MAX_EXTRACTION_POINTS:
        raise IbisDriverError(f"{tag}: the extraction would take {points} grid points x {len(waves)} "
                              f"waveforms = {points * len(waves)}, above the budget MAX_EXTRACTION_POINTS "
                              f"{MAX_EXTRACTION_POINTS} (the waveform tables are many or long, on unshared "
                              "times); hint: keep two waveform tables per edge (IBIS 8.0 section 6.1) or "
                              "re-tabulate them on fewer or common time points")
    firsts = sorted({float(wv[0][0]) for wv in waves})
    if firsts[-1] - firsts[0] > 1e-6 * float(np.diff(union).min()):
        warns.append(f"{tag}: the waveform tables start at different times ({firsts[0]:.6g} ... "
                     f"{firsts[-1]:.6g} s): the earliest is taken as the stimulus and each table keeps its "
                     "offset (section 6.1 \"the first line in each waveform table should be assumed to be "
                     "the reference point in time\" can also be read per table)")
    grid = _extraction_grid(union)
    notes.append(f"{tag}: {_GRID_NOTE}")
    if grid[0] != 0.0:
        notes.append(f"{tag}: the tables start at {grid[0]:.6g} s, taken as the stimulus (section 6.1: the "
                     "first line is the reference point in time)")
    rows_a, rows_b, pads = [], [], []
    for t, v, r, v_fix, c_fix, l_fix in waves:
        vg, dg = _waveform_on_grid(grid, t, v)
        ig = _fixture_current(grid, vg, dg, r, v_fix, c_fix, l_fix)
        cur = buffer.table_currents_a(vg)
        rows_a.append(np.stack([cur["pullup"], cur["pulldown"]], axis=1))
        pads.append(vg)
        rows_b.append(ig - cur["power_clamp"] - cur["gnd_clamp"] - buffer.c_comp.total_f * dg)
    a = np.stack(rows_a, axis=1)                       # (time, waveform, [pull-up, pull-down])
    b = np.stack(rows_b, axis=1)
    times = grid - grid[0]
    n = len(waves)
    kcl = ("per-time-point KCL of each waveform's fixture (Wang & Tan 1999): Ku·I_pu + Kd·I_pd = fixture "
           f"current - clamps - C_comp·dV/dt, C_comp {buffer.c_comp.total_f:.6g} F, dV/dt of the PCHIP "
           "through the table")
    if buffer.ecl:
        ku = _follower_ku(buffer, np.stack(pads, axis=1), b)
        kd = 1.0 - ku
        reason = f"{tag}: {ECL_REASON}"
        notes.append(f"{tag}: per-time-point KCL of the waveform's fixture ({n} waveform(s), summed), C_comp "
                     f"{buffer.c_comp.total_f:.6g} F; the two tables {buffer.ecl_shift_v:.4g} V apart")
        method, cond = "follower", None
    elif n == 1:
        den = a[:, 0, 0] - a[:, 0, 1]
        scale = np.maximum(np.abs(a[:, 0, 0]), np.abs(a[:, 0, 1]))
        bad = np.flatnonzero(np.abs(den) <= 1e-12 * np.maximum(scale, 1e-30))
        if bad.size:
            raise IbisDriverError(f"{tag}: the one-waveform equation is singular at t = {times[bad[0]]:.6g} "
                                  "s (I_pu = I_pd there)")
        ku = (b[:, 0] - a[:, 0, 1]) / den
        kd = 1.0 - ku
        reason = (f"{tag}: one waveform only: Ku and Kd from one KCL equation with Kd = 1 - Ku assumed (the "
                  "complementary closure; two waveforms per edge are needed for independent Ku and Kd, "
                  "IBIS 8.0 section 6.1: \"in most cases two [Rising Waveform] tables and two [Falling "
                  "Waveform] tables will be necessary for accurate modeling\")")
        notes.append(f"{tag}: {kcl}; one waveform, Kd = 1 - Ku")
        method, cond = "one_waveform", None
    else:
        conds = np.linalg.cond(a)
        cond = float(conds.max())
        if not math.isfinite(cond) or cond > CONDITION_LIMIT:
            k = int(np.argmax(np.nan_to_num(conds, nan=np.inf)))
            raise IbisDriverError(f"{tag}: the KCL system of the {n} waveforms is singular or "
                                  f"ill-conditioned (condition number {cond:.3g} > {CONDITION_LIMIT:g}) at "
                                  f"t = {times[k]:.6g} s")
        if n == 2:
            sol = np.linalg.solve(a, b[..., None])[..., 0]
            method = "two_waveforms"
            notes.append(f"{tag}: {kcl}; 2×2 solve, condition number <= {cond:.3g}")
        else:
            sol = (np.linalg.pinv(a) @ b[..., None])[..., 0]
            method = "least_squares"
            notes.append(f"{tag}: {kcl}; {n} waveforms: least squares in amperes (IBIS gives no rule for "
                         f"more than two), condition number <= {cond:.3g}")
        ku, kd = sol[:, 0], sol[:, 1]
        reason = None
    _excursion(ku, kd, tag, notes, warns)
    return EdgeSwitching(edge, times, ku, kd, method, n, cond, _settle(times, ku, kd), reason, tuple(notes),
                         tuple(warns), float(grid[0]), check)


def _follower_ku(buffer: Buffer, v: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Ku of an ECL output at each time (module docstring): the pads' voltages ``v`` and the currents its
    structures must carry into them ``target``, both (time, waveform). Bisection on the summed current,
    which only falls (more is sourced) as Ku rises; Ku stays within [-0.25, 1.25] (tables and waveforms are
    rounded)."""
    want = target.sum(axis=1)

    def current(ku: np.ndarray) -> np.ndarray:
        return buffer.ecl_current_a(v, ku[:, None], 1.0 - ku[:, None]).sum(axis=1)
    lo, hi = np.full(want.shape, -0.25), np.full(want.shape, 1.25)
    for _ in range(50):
        mid = 0.5 * (lo + hi)
        more = current(mid) > want
        lo, hi = np.where(more, mid, lo), np.where(more, hi, mid)
    ku = 0.5 * (lo + hi)
    nothing = -1e-3 * ecl_test_levels(buffer).i_low_a      # A: cut off, whatever Ku is below this one
    return np.where((want > nothing) & (current(np.zeros(want.shape)) > nothing), 0.0, ku)


def _ramp_switching(model: Model, buffer: Buffer, edge: str, tag: str, notes: list,
                    warns: list) -> EdgeSwitching:
    if model.ramp is None:
        raise IbisDriverError(f"{tag}: no waveform and no [Ramp]: Ku/Kd cannot be derived")
    corners = model.ramp.dv_dt_r if edge == "rising" else model.ramp.dv_dt_f
    rate = getattr(corners, buffer.corner)
    if rate is None:
        rate = corners.typ
        if rate is None:
            raise IbisDriverError(f"{tag}: [Ramp] has no typ value for this edge")
        warns.append(f"{tag}: [Ramp] NA at this corner; its typ value is used")
    if not (rate.dv_v > 0.0 and rate.dt_s > 0.0):
        raise IbisDriverError(f"{tag}: [Ramp] dV/dt must be positive, got {rate.dv_v!r}/{rate.dt_s!r}")
    r_load = model.ramp.r_load_ohm
    if r_load is None:
        r_load = DEFAULT_R_LOAD_OHM
        notes.append(f"{tag}: [Ramp] R_load absent: {DEFAULT_R_LOAD_OHM:g} ohm (section 6.1 default)")
    v_load = buffer.ramp_load_v(edge)
    start, end = ((0.0, 1.0), (1.0, 0.0)) if edge == "rising" else ((1.0, 0.0), (0.0, 1.0))
    vi = buffer.dc_pad_voltage_v(*start, r_load, v_load)
    vf = buffer.dc_pad_voltage_v(*end, r_load, v_load)
    slope = math.copysign(rate.dv_v / rate.dt_s, vf - vi)
    duration = abs(vf - vi) / abs(slope)
    s = np.linspace(0.0, duration, RAMP_POINTS + 2)
    v = vi + slope * s
    v[-1] = vf
    dvdt = np.full(s.shape, slope)
    # the line's corners: (0, value before), (0, value after), ..., (T, value before), (T, value after)
    times = np.concatenate([[0.0], s, [duration]])
    v = np.concatenate([[vi], v, [vf]])
    dvdt = np.concatenate([[0.0], dvdt, [0.0]])
    c = buffer.table_currents_a(v)
    if buffer.ecl:
        want = (v_load - v) / r_load - c["power_clamp"] - c["gnd_clamp"] - buffer.c_comp.total_f * dvdt
        ku = _follower_ku(buffer, v[:, None], want[:, None])
        reason = (f"{tag}: [Ramp] only (no waveform): the pad waveform into {r_load:g} ohm to {v_load:g} V "
                  f"(IBIS 8.0 section 9, 3) b) taken as a straight line from {vi:.6g} V to {vf:.6g} V at the "
                  f"[Ramp] slope {abs(slope):.6g} V/s ({duration:.6g} s), starting at the stimulus; "
                  f"{ECL_REASON}")
        notes.append(reason)
        _excursion(ku, 1.0 - ku, tag, notes, warns)
        return EdgeSwitching(edge, times, ku, 1.0 - ku, "ramp", 0, None, float(duration), reason,
                             tuple(notes), tuple(warns))
    a0, a1 = c["pullup"], c["pulldown"]
    rhs = (v_load - v) / r_load - c["power_clamp"] - c["gnd_clamp"] - buffer.c_comp.total_f * dvdt
    den = a0 - a1
    if np.any(np.abs(den) <= 1e-12 * np.maximum(np.maximum(np.abs(a0), np.abs(a1)), 1e-30)):
        raise IbisDriverError(f"{tag}: the [Ramp] equation is singular (I_pu = I_pd on the ramp)")
    ku = (rhs - a1) / den
    kd = 1.0 - ku
    reason = (f"{tag}: [Ramp] only (no waveform): the pad waveform into the [Ramp] load (R_load {r_load:g} "
              f"ohm to {v_load:g} V, IBIS 8.0 section 9, 3) b) taken as a straight line from {vi:.6g} V to "
              f"{vf:.6g} V at the [Ramp] slope {abs(slope):.6g} V/s ({duration:.6g} s), starting at the "
              "stimulus; Ku and Kd from one KCL equation with Kd = 1 - Ku; the C_comp current makes them "
              "jump at the line's two corners")
    notes.append(reason)
    _excursion(ku, kd, tag, notes, warns)
    return EdgeSwitching(edge, times, ku, kd, "ramp", 0, None, float(duration), reason, tuple(notes),
                         tuple(warns))


# ---------------------------------------------------------------------------- driver model

@dataclass(frozen=True)
class SwitchingWaveforms:
    """Ku(t) and Kd(t) of a stimulus as PWL waveforms (the k(t) of the pull-up and pull-down table
    conductances), the edges, and what the composition assumed or found."""

    ku: Pwl
    kd: Pwl
    edges: tuple
    assumptions: tuple = ()
    warnings: tuple = ()


def _check_edges(edges) -> tuple:
    try:
        items = tuple((float(t), e) for t, e in edges)
    except (TypeError, ValueError) as exc:
        raise IbisDriverError(f"stimulus edges must be (time_s, 'rising'|'falling') pairs: {exc}") from None
    if not items:
        raise IbisDriverError("the stimulus needs at least one edge")
    for k, (t, e) in enumerate(items):
        if e not in EDGES:
            raise IbisDriverError(f"stimulus edge {k}: edge must be 'rising' or 'falling', got {e!r}")
        if not (math.isfinite(t) and t >= 0.0):
            raise IbisDriverError(f"stimulus edge {k}: time must be finite and >= 0 s, got {t!r}")
        if k and t <= items[k - 1][0]:
            raise IbisDriverError(f"stimulus edge {k}: times must strictly increase ({items[k - 1][0]!r} "
                                  f"then {t!r})")
        if k and e == items[k - 1][1]:
            raise IbisDriverError(f"stimulus edge {k}: edges must alternate (two {e} edges in a row)")
    return items


@dataclass(frozen=True)
class DriverModel:
    """A driver [Model] at one corner: the buffer and the Ku/Kd of both edges."""

    buffer: Buffer
    rising: EdgeSwitching
    falling: EdgeSwitching

    @property
    def reduced_accuracy(self) -> bool:
        return bool(self.reduced_accuracy_reasons)

    @property
    def reduced_accuracy_reasons(self) -> tuple:
        return tuple(sw.reduced_accuracy_reason for sw in (self.rising, self.falling)
                     if sw.reduced_accuracy_reason is not None)

    @property
    def assumptions(self) -> tuple:
        return self.buffer.assumptions + self.rising.assumptions + self.falling.assumptions

    @property
    def warnings(self) -> tuple:
        return self.buffer.warnings + self.rising.warnings + self.falling.warnings

    def switching(self, edges: Sequence) -> SwitchingWaveforms:
        """Ku(t), Kd(t) of a stimulus: ``edges`` = ((time_s, "rising" | "falling"), ...), times
        >= 0 strictly increasing, directions alternating (module docstring)."""
        items = _check_edges(edges)
        pts: list = []
        notes: list = []
        warns: list = []
        mismatch = 0.0
        for k, (t0, e) in enumerate(items):
            sw = self.rising if e == "rising" else self.falling
            t_abs = t0 + sw.times_s
            if k + 1 == len(items):
                pts.extend(zip(t_abs, sw.ku, sw.kd))
                break
            t_next, e_next = items[k + 1]
            steps = np.diff(sw.times_s)
            eps = 1e-6 * float(steps[steps > 0].min())
            keep = t_abs < t_next - eps
            pts.extend(zip(t_abs[keep], sw.ku[keep], sw.kd[keep]))
            ku_cut = float(Pwl(tuple(sw.times_s), tuple(sw.ku)).at(np.array([t_next - t0]))[0])
            kd_cut = float(Pwl(tuple(sw.times_s), tuple(sw.kd)).at(np.array([t_next - t0]))[0])
            pts.append((t_next, ku_cut, kd_cut))
            nxt = self.rising if e_next == "rising" else self.falling
            jump = max(abs(ku_cut - nxt.ku[0]), abs(kd_cut - nxt.kd[0]))
            if t_next - t0 < sw.settle_s:
                warns.append(f"stimulus edge {k} ({e} at {t0:.6g} s) cut by the next edge at {t_next:.6g} s "
                             f"before it settled ({sw.settle_s:.6g} s after it): Ku/Kd jump by up to "
                             f"{jump:.4g} there")
            else:
                mismatch = max(mismatch, jump)
        # several points at one time: the first is the value before, the last the value after
        times = np.array([p[0] for p in pts])
        same_prev = np.concatenate([[False], times[1:] == times[:-1]])
        same_next = np.concatenate([times[:-1] == times[1:], [False]])
        keep = ~(same_prev & same_next)
        ku = Pwl(tuple(times[keep]), tuple(p[1] for p, kk in zip(pts, keep) if kk))
        kd = Pwl(tuple(times[keep]), tuple(p[2] for p, kk in zip(pts, keep) if kk))
        notes.append(f"Ku(t)/Kd(t) of {len(items)} stimulus edge(s): each edge's coefficients shifted to "
                     "its time, the first edge's initial state before it, each edge held at its last value "
                     "until the next, where they jump to the next edge's first values (a k(t) value jump: "
                     "the engine's backward-Euler sub-steps); edges are output transitions (Polarity and "
                     "Enable not applied)")
        if mismatch > 0.0:
            notes.append("settled edges end and the next edges start with Ku/Kd differing by up to "
                         f"{mismatch:.3g} (the rising and falling data do not close exactly): a jump there")
        return SwitchingWaveforms(ku, kd, items, tuple(notes), tuple(warns))

    def element(self, name: str, pin: str, edges: Sequence, *,
                package: Optional["LumpedPackage"] = None) -> "IbisDriver":
        """The driver element: a Subcircuit named ``name`` on the outside node ``pin`` (module
        docstring, "Driver element")."""
        sw = self.switching(edges)
        die, nodes, elements, notes, warns = _package_chain(name, pin, package)
        _buffer_network(name, die, self.buffer, nodes, elements, ku=sw.ku, kd=sw.kd)
        reasons = self.reduced_accuracy_reasons
        warns = [f"reduced accuracy: {r}" for r in reasons] + list(self.warnings) + list(sw.warnings) + warns
        notes = list(self.assumptions) + list(sw.assumptions) + notes + [_RAILS]
        sub = Subcircuit(name, "ibis_driver", (pin,), tuple(nodes), tuple(elements), tuple(notes),
                         tuple(warns))
        return IbisDriver(name, pin, sub, self, sw, package)


_RAILS = ("rails: ideal DC voltage sources at the corner's reference voltages, one per distinct voltage of "
          "this instance; supply and ground noise (SSN) not modelled in 0.6")


def driver_model(model: Model, corner: str, *, c_comp_column: Optional[str] = None) -> DriverModel:
    """Resolve a driver [Model] at ``corner`` and extract the Ku/Kd of both edges."""
    _check_corner(corner)
    if model.unsupported:
        raise IbisDriverError(f"model {model.name!r} cannot be simulated in 0.6: "
                              f"{'; '.join(model.unsupported)}")
    if model.model_type.lower() not in DRIVER_TYPES:
        raise IbisDriverError(f"model {model.name!r} has Model_type {model.model_type}: a driver must be "
                              "Output, I/O or 3-state in 0.6, or one of their ECL forms")
    buffer = resolve_buffer(model, corner, c_comp_column=c_comp_column)
    if buffer.ecl and buffer.pullup_v_a is not None and buffer.pulldown_v_a is not None:
        ecl_test_levels(buffer)
    return DriverModel(buffer, extract_switching(model, buffer, "rising"),
                       extract_switching(model, buffer, "falling"))


@dataclass(frozen=True)
class EclLevels:
    """An ECL output's DC levels in its [Ramp] load (V), and the currents it sources there (A)."""

    v_low_v: float
    v_high_v: float
    i_low_a: float
    i_high_a: float


def ecl_test_levels(buffer: Buffer) -> EclLevels:
    """The DC levels of an ECL ``buffer`` in the load its type is measured in, 50 ohm to Vcc - 2 V (IBIS 8.0
    section 9, 3) b). Raises :class:`IbisDriverError` when the tables source no current there or the high
    level is not the higher one: then they are not the tables of an ECL output (e.g. a [Pulldown] written
    relative to ground)."""
    r, vt = DEFAULT_R_LOAD_OHM, buffer.ramp_load_v("rising")
    try:
        low, high = (buffer.dc_pad_voltage_v(*k, r, vt) for k in ((0.0, 1.0), (1.0, 0.0)))
        found = "" if high > low > vt else (f"a low level of {low:.4g} V and a high level of {high:.4g} V; "
                                            f"both must be above {vt:g} V")
    except IbisDriverError as e:
        found = f"no level ({e})"
    if found:
        raise IbisDriverError(f"model {buffer.model_name!r} ({buffer.corner}): its tables are not those of "
                              f"an ECL output: into {r:g} ohm to {vt:g} V (Vcc - {ECL_VTERM_DROP_V:g} V) "
                              f"they give {found}. Check that [Pullup] and [Pulldown] are both relative to "
                              "Vcc")
    return EclLevels(low, high, (low - vt) / r, (high - vt) / r)


# ----------------------------------------------------------------------------------- package

@dataclass(frozen=True)
class LumpedPackage:
    """Package R, L, C of one pin (ohm, H, F; zero = absent), where they came from (``source``), and
    what was assumed or found. ``columns``: for each of R, L, C taken from [Package], the column it
    took at the corner, as (("R", "max"), ("C", "max")) ("typ" for an NA min/max); empty when
    [Package] gave nothing."""

    r_ohm: float
    l_h: float
    c_f: float
    source: str
    assumptions: tuple = ()
    warnings: tuple = ()
    columns: tuple = ()


def find_package_model(name: str, indexes: Iterable) -> Optional[PackageModel]:
    """The [Define Package Model] called ``name`` from the first of ``indexes`` (parser
    ``IbisIndex`` objects of the .ibs and of the .pkg next to it) that defines it; None if none does."""
    for index in indexes:
        if name in index.packages:
            return index.parse_package_model(name)
    return None


def package_for_pin(component: Component, pin_name: str, corner: str, *,
                    package_models: Iterable[PackageModel] = (),
                    package_corner: Optional[str] = None, named_by: str = "") -> LumpedPackage:
    """Lumped R/L/C of ``pin_name`` by IBIS 8.0 section 7.2 precedence: the [Package Model] the
    component names (when supplied in ``package_models`` and listing the pin: its matrices' diagonal,
    a warning when mutual terms are ignored), else the pin's [Pin] R/L/C, each absent one ("NA") from
    [Package] (section 5 [Pin]). [Package] values: paired by magnitude at ``corner``, as C_comp (module
    docstring; ``columns`` of the result), or all from the column ``package_corner`` when the caller
    names one. ``named_by``: who named the [Package Model] when it is not the component's own (e.g.
    "the project"), for the fallback warning."""
    _check_corner(corner)
    if package_corner is not None:
        _check_corner(package_corner, "package_corner")
    pin = next((p for p in component.pins if p.pin_name == pin_name), None)
    if pin is None:
        raise IbisDriverError(f"pin {pin_name!r} is not in [Pin] of component {component.name!r}")
    notes: list = []
    warns: list = []
    named = component.package_model_name
    if named:
        pm = next((m for m in package_models if m.name == named), None)
        problem = None
        if pm is None:
            problem = "was not supplied"
        elif pm.unsupported:
            problem = f"cannot be used ({'; '.join(pm.unsupported)})"
        elif pin_name not in pm.pin_numbers:
            problem = f"does not list pin {pin_name!r}"
        elif pm.inductance_h is None or pm.capacitance_f is None:
            problem = "has no inductance or capacitance matrix"
        if problem is None:
            r = pm.resistance_ohm.diagonal(pin_name) if pm.resistance_ohm is not None else 0.0
            if pm.resistance_ohm is None:
                notes.append(f"[Package Model] {named}: no [Resistance Matrix], R = 0 (section 7)")
            mats = (("R", pm.resistance_ohm), ("L", pm.inductance_h), ("C", pm.capacitance_f))
            coupled = [m for m, x in mats
                       if x is not None and x.has_coupling()]
            if coupled:
                warns.append(f"[Package Model] {named}: the mutual terms of its {'/'.join(coupled)} "
                             "matrices are ignored (0.6 uses the diagonal: no coupling between package "
                             "pins)")
            notes.append(f"package of pin {pin_name}: [Package Model] {named} diagonal (IBIS 8.0 section "
                         "7.2: preferred over [Pin] and [Package]); the capacitance is the Maxwell "
                         "diagonal, the pin's total capacitance with the other pins at AC ground")
            return _lumped(r, pm.inductance_h.diagonal(pin_name), pm.capacitance_f.diagonal(pin_name),
                           f"[Package Model] {named} diagonal, pin {pin_name}", notes, warns)
        who = named_by or f"component {component.name!r}"
        warns.append(f"[Package Model] {named}, named by {who}, {problem}: the lower-precedence "
                     "[Pin]/[Package] values are used (IBIS 8.0 section 7.2)")
    pkg = component.package
    values, parts, columns = [], [], []
    for attr, pkg_attr, kw, pkw in (("r_pin_ohm", "r_pkg_ohm", "R_pin", "R_pkg"),
                                    ("l_pin_h", "l_pkg_h", "L_pin", "L_pkg"),
                                    ("c_pin_f", "c_pkg_f", "C_pin", "C_pkg")):
        v = getattr(pin, attr)
        if v is not None:
            values.append(float(v))
            parts.append(f"{kw} ([Pin] {pin_name})")
            continue
        if pkg is None:
            raise IbisDriverError(f"pin {pin_name!r}: no {kw} and component {component.name!r} has no "
                                  "[Package]")
        value, col = _paired_value(getattr(pkg, pkg_attr), corner, package_corner, f"[Package] {pkw}", warns)
        values.append(value)
        columns.append((kw[0], col))
        parts.append(f"{pkw} ([Package] {col} column)")
    notes.append(f"package of pin {pin_name}: {', '.join(parts)} (section 5: [Pin] R/L/C override "
                 "[Package], NA = the [Package] value)")
    if columns:
        notes.append(f"package of pin {pin_name}: "
                     + (f"the [Package] {package_corner} column chosen by the caller (overrides the pairing "
                        "by magnitude)" if package_corner is not None else _PACKAGE_PAIRING))
    return _lumped(*values, "; ".join(parts), notes, warns, columns)


def _lumped(r, ell, c, source, notes, warns, columns=()) -> LumpedPackage:
    for v, what in ((r, "R"), (ell, "L"), (c, "C")):
        if v is None or not (math.isfinite(v) and v >= 0.0):
            raise IbisDriverError(f"package {what} must be finite and >= 0, got {v!r} ({source})")
    return LumpedPackage(float(r), float(ell), float(c), source, tuple(notes), tuple(warns), tuple(columns))


def _package_chain(name: str, pin: str, package: Optional[LumpedPackage]):
    """(die node, nodes, elements, notes, warnings) of the package between the die and ``pin``:
    die − L − R − pin, C from the pin to ground; zero values left out."""
    if package is None:
        return pin, [], [], ["no package: the die pad is the pin (the waveforms exclude the package)"], []
    nodes: list = []
    elements: list = []
    r, ell, c = package.r_ohm, package.l_h, package.c_f
    die = pin
    if r > 0.0 or ell > 0.0:
        die = f"{name}.die"
        nodes.append(die)
        mid = f"{name}.pkg_mid" if (r > 0.0 and ell > 0.0) else (pin if ell > 0.0 else die)
        if r > 0.0 and ell > 0.0:
            nodes.append(mid)
        if ell > 0.0:
            elements.append(Inductor(f"{name}.l_pkg", die, mid, ell))
        if r > 0.0:
            elements.append(Resistor(f"{name}.r_pkg", mid, pin, r))
    if c > 0.0:
        elements.append(Capacitor(f"{name}.c_pkg", pin, GROUND, c))
    notes = list(package.assumptions) + [
        f"package {package.source}: R {r:.6g} ohm, L {ell:.6g} H, C {c:.6g} F as lumped elements, die - L - "
        "R - pin and C from the pin to ground (IBIS 8.0 section 6.1 Figure 18's R/L/C_dut order, "
        "\"analogous to\" R_pkg/L_pkg/C_pkg); zero values left out"]
    return die, nodes, elements, notes, list(package.warnings)


def ecl_rail_wave(buffer: Buffer, key: str, k):
    """The rail (V) an ECL model's ``key`` table ("pullup", "pulldown") refers to while its coefficient is
    ``k`` (a Dc or Pwl): Vcc in the table's own state, moved by D on the way to the other."""
    way = -buffer.ecl_shift_v if key == "pullup" else buffer.ecl_shift_v

    def rail(x: float) -> float:
        return float(buffer.pullup_ref_v + way * (1.0 - x))
    return Dc(rail(k.level)) if isinstance(k, Dc) else Pwl(k.times_s, tuple(rail(x) for x in k.levels))


def _buffer_network(name: str, die: str, buffer: Buffer, nodes: list, elements: list, *, ku=None,
                    kd=None) -> None:
    """Append the buffer's rails, tables and C_comp between ``die`` and its references (the pull-up
    and pull-down only when ``ku``/``kd`` are given: a driver)."""
    rails: dict = {}

    def rail(v_ref: float, label: str) -> str:
        if v_ref == 0.0:
            return GROUND
        if v_ref not in rails:
            node = f"{name}.{label}"
            rails[v_ref] = node
            nodes.append(node)
            elements.append(VoltageSource(f"{name}.V{label[1:]}", node, GROUND, v_ref))
        return rails[v_ref]

    refs = {"pullup": lambda: rail(buffer.pullup_ref_v, "vpu"),
            "pulldown": lambda: rail(buffer.pulldown_ref_v, "vpd"),
            "power_clamp": lambda: rail(buffer.power_clamp_ref_v, "vpc"),
            "gnd_clamp": lambda: rail(buffer.gnd_clamp_ref_v, "vgc")}
    for key, k in (("pullup", ku), ("pulldown", kd), ("power_clamp", None), ("gnd_clamp", None)):
        table = getattr(buffer, f"{key}_v_a")
        if table is None or (key in ("pullup", "pulldown") and k is None):
            continue
        v, i = tuple(float(x) for x in table[0]), tuple(float(x) for x in table[1])
        if buffer.ecl and k is not None:                  # its own rail, moving with k (module docstring)
            node = f"{name}.r{key}"
            nodes.append(node)
            elements.append(VoltageSource(f"{name}.R{key}", node, GROUND, ecl_rail_wave(buffer, key, k)))
            elements.append(TableConductance(f"{name}.{key}", node, die, v, tuple(-x for x in i), k=k))
            continue
        ref = refs[key]()
        if key in ("pullup", "power_clamp"):              # Vcc-relative: current rail -> pad = -I
            elements.append(TableConductance(f"{name}.{key}", ref, die, v, tuple(-x for x in i), k=k))
        else:
            elements.append(TableConductance(f"{name}.{key}", die, ref, v, i, k=k))
    for structure, c in buffer.c_comp.pieces_f:
        if c <= 0.0:
            continue
        if structure == "c_comp":
            elements.append(Capacitor(f"{name}.c_comp", die, GROUND, c))
        else:
            elements.append(Capacitor(f"{name}.c_comp_{structure}", die, refs[structure](), c))


@dataclass(frozen=True)
class IbisDriver:
    """The driver element: ``subcircuit`` (splice it with ``circuit.assemble``), the model it came
    from, its Ku/Kd waveforms and package; ``reduced_accuracy`` with the reasons."""

    name: str
    pin: str
    subcircuit: Subcircuit
    model: DriverModel
    switching: SwitchingWaveforms
    package: Optional[LumpedPackage]

    @property
    def reduced_accuracy(self) -> bool:
        return self.model.reduced_accuracy

    @property
    def reduced_accuracy_reasons(self) -> tuple:
        return self.model.reduced_accuracy_reasons


@dataclass(frozen=True)
class IbisReceiver:
    """The receiver element: ``subcircuit`` (clamps, C_comp, rails, package) and the buffer."""

    name: str
    pin: str
    subcircuit: Subcircuit
    buffer: Buffer
    package: Optional[LumpedPackage]


def ibis_driver(name: str, pin: str, model: Model, corner: str, edges: Sequence, *,
                package: Optional[LumpedPackage] = None, c_comp_column: Optional[str] = None) -> IbisDriver:
    """The driver element of ``model`` at ``corner`` driven by the stimulus ``edges`` ((time_s,
    "rising" | "falling"), ...) on the outside node ``pin``, with an optional package."""
    return driver_model(model, corner, c_comp_column=c_comp_column).element(name, pin, edges, package=package)


def ibis_receiver(name: str, pin: str, model: Model, corner: str, *, package: Optional[LumpedPackage] = None,
                  c_comp_column: Optional[str] = None) -> IbisReceiver:
    """The receiver element of ``model`` at ``corner``: its clamps and C_comp (the output stage off),
    on the outside node ``pin``, with an optional package."""
    _check_corner(corner)
    if model.unsupported:
        raise IbisDriverError(f"model {model.name!r} cannot be simulated in 0.6: "
                              f"{'; '.join(model.unsupported)}")
    if model.model_type.lower() not in RECEIVER_TYPES:
        raise IbisDriverError(f"model {model.name!r} has Model_type {model.model_type}: a receiver must be "
                              "Input, I/O or 3-state in 0.6, or one of their ECL forms")
    buffer = resolve_buffer(model, corner, c_comp_column=c_comp_column)
    die, nodes, elements, notes, warns = _package_chain(name, pin, package)
    _buffer_network(name, die, buffer, nodes, elements)
    notes = list(buffer.assumptions) + ["receiver: the clamps and the die capacitance only; "
                                        "[Pullup]/[Pulldown] are off (Ku = Kd = 0)"] + notes + [_RAILS]
    sub = Subcircuit(name, "ibis_receiver", (pin,), tuple(nodes), tuple(elements), tuple(notes),
                     tuple(buffer.warnings) + tuple(warns))
    return IbisReceiver(name, pin, sub, buffer, package)


# ------------------------------------------------------------------------------- test loads

def waveform_fixture(name: str, pin: str, waveform: Waveform, corner: str) -> Subcircuit:
    """A waveform table's fixture as elements on ``pin`` (IBIS 8.0 section 6.1 Figure 18): L_fixture
    from the pin to node x, C_fixture from x to ground, R_fixture from x to V_fixture of the corner
    (zero C/L left out; R/L/C_dut refused)."""
    r, c, ell = _fixture_values(waveform, f"{waveform.edge} waveform (line {waveform.line})")
    v_fix = v_fixture_for(waveform, corner)
    nodes, elements = [], []
    x = pin
    if ell > 0.0:
        x = f"{name}.x"
        nodes.append(x)
        elements.append(Inductor(f"{name}.l_fixture", pin, x, ell))
    if c > 0.0:
        elements.append(Capacitor(f"{name}.c_fixture", x, GROUND, c))
    far = GROUND
    if v_fix != 0.0:
        far = f"{name}.v"
        nodes.append(far)
        elements.append(VoltageSource(f"{name}.V", far, GROUND, v_fix))
    elements.append(Resistor(f"{name}.r_fixture", x, far, r))
    return Subcircuit(name, "ibis_fixture", (pin,), tuple(nodes), tuple(elements),
                      (f"{waveform.edge} waveform fixture: R_fixture {r:g} ohm to {v_fix:g} V"
                       + (f", C_fixture {c:g} F" if c else "") + (f", L_fixture {ell:g} H" if ell else ""),))


def ramp_load(name: str, pin: str, buffer: Buffer, edge: str, r_load_ohm: float) -> Subcircuit:
    """The [Ramp] test load of an Output, I/O or 3-state model (IBIS 8.0 section 9, 3) b): ``r_load_ohm``
    to GND for the rising edge, to POWER (``buffer.power_v``) for the falling edge; of an ECL model:
    to Vcc - 2 V for both."""
    if edge not in EDGES:
        raise IbisDriverError(f"edge must be 'rising' or 'falling', got {edge!r}")
    if not (math.isfinite(r_load_ohm) and r_load_ohm > 0.0):
        raise IbisDriverError(f"R_load must be finite and > 0, got {r_load_ohm!r}")
    v_load = buffer.ramp_load_v(edge)
    nodes, elements = [], []
    far = GROUND
    if v_load != 0.0:
        far = f"{name}.v"
        nodes.append(far)
        elements.append(VoltageSource(f"{name}.V", far, GROUND, v_load))
    elements.append(Resistor(f"{name}.r_load", pin, far, r_load_ohm))
    return Subcircuit(name, "ibis_ramp_load", (pin,), tuple(nodes), tuple(elements),
                      (f"[Ramp] load for the {edge} edge: {r_load_ohm:g} ohm to {v_load:g} V (section 9, 3) "
                       "b)",))
