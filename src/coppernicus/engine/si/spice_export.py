"""SPICE netlist export of the signal-integrity circuit IR (spec D1, D13, A7; task 0.5).

The native transient engine (:mod:`coppernicus.engine.si.transient`) is the one Coppernicus runs.
This module only WRITES text: a plain ngspice netlist of the same IR (:mod:`coppernicus.engine.si.circuit`),
for the developer/CI oracle (the tests run it in ngspice, never the application) and for users who
want to simulate the channel elsewhere. Coppernicus never executes a netlist (D1: no netlist-execution
surface in the app).

Mapping (ngspice User's Manual: the element, lossless transmission line, behavioural source and
independent source chapters; chapter names and numbers UNVERIFIED, written from recall, the manual was
not consulted for this module; what was MEASURED with ngspice 47 is said so below; SPICE sign
conventions are the IR's):

* :class:`Resistor`, :class:`Capacitor`, :class:`Inductor`: ``R``, ``C``, ``L`` (initial conditions as
  ``IC=``; with any of them the ``.tran`` line takes ``uic``, which makes ngspice start every OTHER
  state from zero instead of the DC point the native engine solves: a warning in the result);
* :class:`CoupledInductors`: one ``L`` per branch and one ``K`` per pair with a mutual term,
  k = L_ij / sqrt(L_ii L_jj);
* :class:`VoltageSource`, :class:`CurrentSource`: ``V``, ``I`` with ``DC`` or ``PWL`` (a
  :class:`Step` or :class:`Pulse` is written as the PWL through its corners up to the stop time);
* :class:`TLine`: the lossless line ``T`` (``Z0``, ``TD``), referenced to ground;
* :class:`MTL`: its modal decomposition written with controlled sources (the decoupling by T_V, T_I
  of Paul, "Analysis of Multiconductor Transmission Lines", 2nd ed., whose SPICE model of a lossless
  line uses controlled sources this way; chapter and section UNVERIFIED, the book was not consulted
  for this module; the construction is checked against the native engine by the ngspice oracle and
  derived below): for each mode k one ``T`` line of the modal
  impedance and delay; at each end the modal voltage V_m = T_V⁻¹·V by a series chain of ``E`` sources
  (VCVS) and the conductor currents I = T_I·I_m by ``F`` sources (CCCS) sensing the modal line's
  current through a 0 V source. The decomposition is computed HERE, independently of ``mtl.py`` (so
  the ngspice run is an independent check of it): with C = C^½·C^½ (symmetric square root),
  C^½·L·C^½ = S·diag(μ)·Sᵀ, S orthonormal, T_V = C^-½·S·D and T_I = C^½·S·D⁻¹ (T_Vᵀ·T_I = 1), so
  modal L_m = D⁻²·μ, C_m = D², velocity 1/√μ_k, impedance √μ_k/D_k²; D_k = 1/‖C^-½·s_k‖ scales the
  modal voltages to the conductor voltages' magnitude (unit columns of T_V), keeping ngspice's
  absolute tolerances (V, A) meaningful for the modal quantities;
* :class:`TableConductance`: a behavioural current source ``B ... I = k * pwl(V(a,b), ...)`` (the
  ``pwl`` function of the B source), k(t) a ``PWL`` voltage source on its own node when it is a
  waveform. The native table is linearly extrapolated outside its points: two points are added,
  :data:`TABLE_EXTENSION_V` below the first and above the last, on the end segments' lines, so the
  netlist extrapolates the same way whatever the simulator does beyond a ``pwl``'s ends (ngspice 47
  extrapolates linearly itself, measured).

Stated choices (in every netlist's header): SPICE has no zero-time edge (a ``PULSE`` with TR = 0
takes TSTEP: UNVERIFIED, from recall; ngspice 47 accepted two PWL points at one time with a warning,
"non-increasing PWL time points", measured), so an ideal jump of a waveform at t (the IR's two PWL
points at one time, a zero rise/fall) is written as a linear ramp from t to t + r, with
r = min(:data:`JUMP_RISE_FRACTION` × step, :data:`JUMP_GAP_FRACTION` × the time from t to the
waveform's next point) (the first term alone when the jump is the last point): the value at t is the
one before the jump, as the IR's left-continuous waveforms have it, and the ramp ends at most halfway
to the next point, so every later point keeps its time and value whatever the step. Sized from the
step alone, the ramp of an IBIS driver's k(t) jump overtook the next Ku/Kd point (one extraction-grid
interval after an edge's start, e.g. 0.125 ps) at production steps (M1 review C, I1). The netlist's
header gives the shortest and the longest ramp written. ``.tran step stop 0 step``:
the maximum internal step is the native step h (the oracle compares at h). Names are rebuilt from an
index and the IR name's letters, digits and underscores (``n<i>_<name>`` for nodes, ``<letter><i>_<name>``
for elements), so no IR name can reach the netlist's syntax; the maps are returned.

Running a netlist (in its header): ``ngspice -b -r <raw file> <netlist>`` (batch mode keeps the
vectors only with ``-r``: the netlist has no ``.print`` or ``.plot`` line, which the grammar below
does not allow; without ``-r`` ngspice 47 says "no simulations run"), or interactively
``source <netlist>`` then ``run`` (both measured with ngspice 47).

Security (spec A7): the netlist holds only element lines, ``.tran``, ``.options`` and ``.end``; never
``.control``, ``shell``, ``.include``, ``.lib``, ``codemodel`` or a file-writing command. Comments are
written as ``"* "`` + printable ASCII: ngspice EXECUTES a comment line that starts with ``*#`` as a
control command (measured with ngspice 47), so no comment can start that way. Every netlist is checked
line by line against that grammar before it is returned (:func:`netlist_problems`).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from coppernicus import __version__
from coppernicus.engine.si.circuit import (
    GROUND,
    MTL,
    Capacitor,
    Circuit,
    CoupledInductors,
    CurrentSource,
    Dc,
    Inductor,
    Pulse,
    Pwl,
    Resistor,
    Step,
    Subcircuit,
    TableConductance,
    TLine,
    VoltageSource,
    assemble,
)

#: An ideal jump becomes a linear ramp of at most this fraction of the step (SPICE has no zero-time edge).
JUMP_RISE_FRACTION = 1e-2
#: ... and of at most this fraction of the time from the jump to the waveform's next point: the ramp ends
#: before that point (halfway at the latest), so the point keeps its time and value.
JUMP_GAP_FRACTION = 0.5
#: A table's end segments are extended by this much (V) on each side: the native linear extrapolation.
TABLE_EXTENSION_V = 1000.0
#: ``REL`` of every ``T`` line of a netlist with an MTL. ngspice sets a time point at the arrival of each
#: slope change larger than ``REL`` (default 1) times the slopes around it; among the many lines of a
#: coupled group these points multiply at every echo until it stops ("Timestep too small", measured with
#: ngspice 47 on four coupled lines). With 10 it ran them in a second, and the native step bounds its steps.
COUPLED_LINE_REL = 10
#: ``.options`` the caller may set (numeric values only).
ALLOWED_OPTIONS = ("reltol", "abstol", "vntol", "chgtol", "trtol")
#: Numbers per continuation line of a PWL list.
_PER_LINE = 8
_NAME_KEEP = 24

_ELEMENT_LINE = re.compile(r"^[RCLKVIEFBT][A-Za-z0-9_]* [A-Za-z0-9_ ().,=+\-*]*$")
_CONTINUATION = re.compile(r"^\+ [0-9eE+\-. ,()]*$")
_COMMAND = re.compile(r"^\.(tran|options|end)( [A-Za-z0-9_ .=+\-]*)?$")
_COMMENT = re.compile(r"^\*( [\x20-\x7e]*)?$")
_FORBIDDEN = ("shell", "control", "include", "codemodel", "write", "wrdata", "lib", "exec", "system")


class SpiceExportError(ValueError):
    """An IR the exporter cannot write (unknown element or waveform, unusable values), naming it."""


@dataclass(frozen=True)
class SpiceNetlist:
    """``text``: the netlist; ``node_names`` / ``element_names``: IR name → netlist name (ngspice
    lower-cases names: the netlist names are lower case already, so raw-file vectors read
    ``v(<node name>)``); ``step_s`` / ``stop_s`` of the ``.tran`` line; ``assumptions`` and
    ``warnings`` (text), also written in the header."""

    text: str
    node_names: Dict[str, str]
    element_names: Dict[str, str]
    step_s: float
    stop_s: float
    assumptions: Tuple[str, ...] = field(default_factory=tuple)
    warnings: Tuple[str, ...] = field(default_factory=tuple)


def _num(x: float) -> str:
    x = float(x)
    if not math.isfinite(x):
        raise SpiceExportError(f"a value is not finite: {x!r}")
    return format(x, ".17g")


def _clean(name: str) -> str:
    return re.sub(r"[^a-z0-9_]", "_", str(name).lower())[:_NAME_KEEP]


def _comment_lines(text: str) -> List[str]:
    """``text`` as comment lines: printable ASCII only, each line "* " + text (never "*#")."""
    out = []
    for line in str(text).splitlines() or [""]:
        safe = "".join(ch if " " <= ch <= "~" else "?" for ch in line)
        out.append(("* " + safe).rstrip())
    return out


def _pwl_list(points: Sequence[Tuple[float, float]]) -> List[str]:
    """``PWL(t v t v ...)`` split on continuation lines (the first line's text and the rest)."""
    nums = [f"{_num(t)} {_num(v)}" for t, v in points]
    chunks = [" ".join(nums[i:i + _PER_LINE]) for i in range(0, len(nums), _PER_LINE)]
    lines = ["PWL(" + chunks[0]] + ["+ " + c for c in chunks[1:]]
    lines[-1] += ")"
    return lines


def _separate_jumps(points: List[Tuple[float, float]], max_ramp_s: float, what: str,
                    ramps: Optional[List[float]] = None) -> List[Tuple[float, float]]:
    """Two points at one time (a jump) → the second moved later by its ramp, min(``max_ramp_s``,
    :data:`JUMP_GAP_FRACTION` × the time to the next point), ``max_ramp_s`` for a jump at the last
    point (module docstring); every other point is kept. The times are checked first, as given:
    non-decreasing, at most two at one time. Each ramp is appended to ``ramps`` when given."""
    for k in range(1, len(points)):
        if points[k][0] < points[k - 1][0]:
            raise SpiceExportError(f"{what}: PWL times decrease at point {k} ({points[k - 1][0]:.17g} s "
                                   f"then {points[k][0]:.17g} s)")
        if k > 1 and points[k][0] == points[k - 2][0]:
            raise SpiceExportError(f"{what}: three PWL points at {points[k][0]:.17g} s (a jump takes exactly "
                                   "two)")
    out: List[Tuple[float, float]] = []
    for k, (t, v) in enumerate(points):
        if k and t == points[k - 1][0]:                 # the second point of a jump
            ramp = max_ramp_s
            if k + 1 < len(points):
                ramp = min(ramp, JUMP_GAP_FRACTION * (points[k + 1][0] - t))
            if ramps is not None:
                ramps.append(ramp)
            t = t + ramp
        out.append((t, v))
    for (t0, _), (t1, _) in zip(out, out[1:]):
        if not t1 > t0:                                 # a gap below the double-precision resolution at t
            raise SpiceExportError(f"{what}: a point follows a jump closer than the jump's ramp can be "
                                   f"written ({t0:.17g} s and {t1:.17g} s are one time in double precision)")
    return out


def _clip_at_zero(points: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """The points from t = 0 on (the value at 0 interpolated, the IR's left-continuous reading)."""
    if not points or points[0][0] >= 0.0:
        return points
    ts = np.array([p[0] for p in points])
    vs = np.array([p[1] for p in points])
    k = int(np.searchsorted(ts, 0.0, side="left"))          # first point at or after 0
    if k == len(ts):
        return [(0.0, float(vs[-1]))]
    v0 = float(vs[k]) if ts[k] == 0.0 else float(vs[k - 1] + (vs[k] - vs[k - 1]) * (0.0 - ts[k - 1])
                                               / (ts[k] - ts[k - 1]))
    return [(0.0, v0)] + [p for p in points[k:] if p[0] > 0.0 or (p[0] == 0.0 and p[1] != v0)]


def waveform_points(wave, stop_s: float) -> Optional[List[Tuple[float, float]]]:
    """The waveform as PWL points (jumps as two points at one time) from t = 0, or None for a
    :class:`Dc`; raises :class:`SpiceExportError` for an unknown waveform."""
    if isinstance(wave, Dc):
        return None
    if isinstance(wave, Step):
        pts = [(wave.t0_s, wave.level0), (wave.t0_s + wave.rise_s, wave.level1)]
        if wave.t0_s > 0.0:
            pts.insert(0, (0.0, wave.level0))
    elif isinstance(wave, Pulse):
        pts = [(0.0, wave.level1)] if wave.delay_s > 0.0 else []
        k = 0
        while True:
            start = wave.delay_s + (wave.period_s or 0.0) * k
            if k > 0 and (wave.period_s is None or start >= stop_s):
                break
            r, w, f = wave.rise_s, wave.width_s, wave.fall_s       # Pulse's own edge arithmetic
            e0, e1, e2, e3 = start, start + r, start + (r + w), start + (r + w + f)
            pts += [(e0, wave.level1), (e1, wave.level2), (e2, wave.level2), (e3, wave.level1)]
            k += 1
            if wave.period_s is None:
                break
        merged: List[Tuple[float, float]] = []
        for p in pts:                                   # a corner shared by two pulses is one point
            if merged and merged[-1] == p:
                continue
            merged.append(p)
        pts = merged
    elif isinstance(wave, Pwl):
        pts = list(zip(wave.times_s, wave.levels))
        if pts[0][0] > 0.0:
            pts.insert(0, (0.0, wave.levels[0]))
    else:
        raise SpiceExportError(f"no SPICE form for the waveform {type(wave).__name__}")
    return _clip_at_zero([(float(t), float(v)) for t, v in pts])


def _source_value(wave, stop_s: float, eps: float, what: str, ramps: List[float]) -> List[str]:
    pts = waveform_points(wave, stop_s)
    if pts is None:
        return [f"DC {_num(wave.level)}"]
    if len(pts) == 1:
        return [f"DC {_num(pts[0][1])}"]
    return _pwl_list(_separate_jumps(pts, eps, what, ramps))


def _modal(l_h_per_m, c_f_per_m):
    """(T_V, T_I, modal impedances Ω, modal velocities m/s) of a lossless line (module docstring)."""
    ll = np.asarray(l_h_per_m, dtype=float)
    cc = np.asarray(c_f_per_m, dtype=float)
    ll, cc = 0.5 * (ll + ll.T), 0.5 * (cc + cc.T)
    w, u = np.linalg.eigh(cc)
    if not np.all(w > 0.0):
        raise SpiceExportError("an MTL's C matrix is not positive definite")
    c_half = (u * np.sqrt(w)) @ u.T
    c_mhalf = (u / np.sqrt(w)) @ u.T
    mu, s = np.linalg.eigh(c_half @ ll @ c_half)
    if not np.all(mu > 0.0):
        raise SpiceExportError("an MTL's modal velocities are not real and positive")
    tv0 = c_mhalf @ s
    d = 1.0 / np.linalg.norm(tv0, axis=0)
    t_v = tv0 * d
    t_i = (c_half @ s) / d
    return t_v, t_i, np.sqrt(mu) / d ** 2, 1.0 / np.sqrt(mu)


def _vdiff(a: str, b: str) -> str:
    if b == "0":
        return f"v({a})"
    if a == "0":
        return f"(-v({b}))"
    return f"v({a},{b})"


def export_spice(circuit: Circuit, *, step_s: float, stop_s: float, title: str = "",
                 assumptions: Iterable[str] = (), warnings: Iterable[str] = (),
                 options: Optional[Dict[str, float]] = None, step_points: bool = False) -> SpiceNetlist:
    """The ngspice netlist of ``circuit`` for a transient from 0 to ``stop_s`` at most ``step_s`` per
    internal step (both s). ``assumptions`` / ``warnings``: the caller's (e.g. a Subcircuit's), written
    in the header and returned with the exporter's own. ``options``: ``.options`` from
    :data:`ALLOWED_OPTIONS`, numeric values. ``step_points``: also write a 0 V PWL source with a point
    at every multiple of ``step_s`` on a node of its own, so that ngspice puts a time point on every
    native sample (each PWL point is a breakpoint; the source carries no current and touches nothing
    else): the oracle then compares at the native samples themselves, never across a lossless line's
    arrival that ngspice's own steps straddle (measured: without it, ngspice 47 stepped from 0.966 to
    1.016 ns over an arrival at 1 ns). Raises :class:`SpiceExportError` naming the element it
    cannot write."""
    h, stop = float(step_s), float(stop_s)
    if not (math.isfinite(h) and h > 0.0 and math.isfinite(stop) and stop >= h):
        raise SpiceExportError(f"step_s must be > 0 and stop_s >= step_s, got {step_s!r}, {stop_s!r}")
    eps = JUMP_RISE_FRACTION * h
    nodes = {GROUND: "0"}
    for i, n in enumerate(circuit.nodes, start=1):
        nodes[n] = f"n{i}_{_clean(n)}"
    names: Dict[str, str] = {}
    body: List[str] = []
    ramps: List[float] = []
    own_assumptions = [
        "netlist exported from the Coppernicus circuit IR; ngspice syntax, SPICE sign conventions",
        f".tran step {h:.6g} s, maximum internal step {h:.6g} s (the native step), stop {stop:.6g} s",
    ]
    own_warnings: List[str] = []
    rel = f" REL={COUPLED_LINE_REL}" if any(isinstance(e, MTL) for e in circuit.elements) else ""
    if rel:
        own_assumptions.append(
            f"every T line has REL={COUPLED_LINE_REL}, so that ngspice sets no time points of its own at the "
            "lines' echoes: with coupled lines they multiply until it stops")
    uic = False
    for idx, el in enumerate(circuit.elements, start=1):
        tag = _clean(el.name)
        if isinstance(el, (Resistor, Capacitor, Inductor)):
            letter, value = (("R", el.r_ohm) if isinstance(el, Resistor) else ("C", el.c_f)
                             if isinstance(el, Capacitor) else ("L", el.l_h))
            name = f"{letter}{idx}_{tag}"
            line = f"{name} {nodes[el.a]} {nodes[el.b]} {_num(value)}"
            ic = getattr(el, "v0_v", None) if isinstance(el, Capacitor) else getattr(el, "i0_a", None)
            if ic is not None:
                line += f" IC={_num(ic)}"
                uic = True
            body.append(line)
        elif isinstance(el, (VoltageSource, CurrentSource)):
            letter = "V" if isinstance(el, VoltageSource) else "I"
            name = f"{letter}{idx}_{tag}"
            value = _source_value(el.wave, stop, eps, f"source {el.name!r}", ramps)
            body.append(f"{name} {nodes[el.p]} {nodes[el.n]} {value[0]}")
            body += value[1:]
        elif isinstance(el, TLine):
            name = f"T{idx}_{tag}"
            body.append(f"{name} {nodes[el.p1]} 0 {nodes[el.p2]} 0 Z0={_num(el.z0_ohm)} "
                        f"TD={_num(el.delay_s)}{rel}")
        elif isinstance(el, CoupledInductors):
            name = f"L{idx}_0_{tag}"
            m = 0.5 * (np.array(el.l_h) + np.array(el.l_h).T)
            n = len(el.near_nodes)
            body += [f"L{idx}_{i}_{tag} {nodes[el.near_nodes[i]]} {nodes[el.far_nodes[i]]} {_num(m[i, i])}"
                     for i in range(n)]
            body += [f"K{idx}_{i}_{j} L{idx}_{i}_{tag} L{idx}_{j}_{tag} "
                     f"{_num(m[i, j] / math.sqrt(m[i, i] * m[j, j]))}"
                     for i in range(n) for j in range(i + 1, n) if m[i, j] != 0.0]
        elif isinstance(el, MTL):
            name = f"X{idx}_{tag}"
            body += _mtl_lines(idx, el, nodes)
        elif isinstance(el, TableConductance):
            name = f"B{idx}_{tag}"
            vs = list(map(float, el.v_points_v))
            cs = list(map(float, el.i_points_a))
            lo = cs[0] - (cs[1] - cs[0]) / (vs[1] - vs[0]) * TABLE_EXTENSION_V
            hi = cs[-1] + (cs[-1] - cs[-2]) / (vs[-1] - vs[-2]) * TABLE_EXTENSION_V
            pts = [(vs[0] - TABLE_EXTENSION_V, lo)] + list(zip(vs, cs)) + [(vs[-1] + TABLE_EXTENSION_V, hi)]
            factor = ""
            if el.k is not None:
                kpts = waveform_points(el.k, stop)
                if kpts is None or len(kpts) == 1:
                    factor = f"{_num(el.k.level if kpts is None else kpts[0][1])} * "
                else:
                    knode = f"x{idx}_k"
                    value = _pwl_list(_separate_jumps(kpts, eps, f"k(t) of {el.name!r}", ramps))
                    body.append(f"V{idx}_k {knode} 0 {value[0]}")
                    body += value[1:]
                    factor = f"v({knode}) * "
            nums = [f"{_num(v)}, {_num(c)}" for v, c in pts]
            chunks = [", ".join(nums[i:i + _PER_LINE // 2]) for i in range(0, len(nums), _PER_LINE // 2)]
            vab = _vdiff(nodes[el.a], nodes[el.b])
            body.append(f"{name} {nodes[el.a]} {nodes[el.b]} I = {factor}pwl({vab}, {chunks[0]}"
                        + ("," if len(chunks) > 1 else ")"))
            for j, c in enumerate(chunks[1:], start=1):
                body.append("+ " + c + ("," if j < len(chunks) - 1 else ")"))
        else:
            raise SpiceExportError(f"element {el.name!r}: no SPICE form for {type(el).__name__}")
        names[el.name] = name
    own_assumptions.insert(1, (
        f"ideal jumps written as linear ramps of min({JUMP_RISE_FRACTION:g} x step = {eps:.6g} s, "
        f"{JUMP_GAP_FRACTION:g} x the time to the waveform's next point) (SPICE has no zero-time edge); the "
        "value at the jump time is the one before it, as in the IR, and every later point keeps its time; "
        + (f"{len(ramps)} jump(s) written, ramps {min(ramps):.6g} to {max(ramps):.6g} s" if ramps
           else "no jump written")))
    if any(isinstance(e, TableConductance) for e in circuit.elements):
        own_assumptions.append(f"table conductances: pwl() through the table points plus one point "
                               f"{TABLE_EXTENSION_V:g} V beyond each end on the end segments' lines (the "
                               "IR's linear extrapolation)")
    if any(isinstance(e, MTL) for e in circuit.elements):
        own_assumptions.append("multiconductor lines: modal decomposition (T_V, T_I) computed by the "
                               "exporter, one T line per mode, E sources for the modal voltages, F sources "
                               "for the conductor currents")
    if step_points:
        n_steps = int(math.ceil(stop / h - 1e-9))
        value = _pwl_list([(k * h, 0.0) for k in range(n_steps + 1)])
        body.append(f"V0_steps x0_steps 0 {value[0]}")
        body += value[1:]
        own_assumptions.append(f"a 0 V PWL source with a point every {h:.6g} s on its own node puts a "
                               "simulator time point on every native sample (no effect on the circuit)")
    if uic:
        own_warnings.append("initial conditions given: .tran uses uic, so ngspice starts every other state "
                            "from zero, not from the DC operating point the native engine solves")
    opts = []
    for key, value in (options or {}).items():
        if key not in ALLOWED_OPTIONS:
            raise SpiceExportError(f"option {key!r} is not one of {ALLOWED_OPTIONS}")
        opts.append(f"{key}={_num(value)}")
    all_assumptions = tuple(own_assumptions) + tuple(assumptions)
    all_warnings = tuple(own_warnings) + tuple(warnings)
    head = [f"* Coppernicus {__version__} signal-integrity netlist (circuit IR export, task 0.5)"]
    head += _comment_lines(title) if title else []
    head += ["* Run: ngspice -b -r <raw file> <this file>  (batch mode keeps the vectors only with -r: this",
             "* netlist has no .print or .plot line), or interactive ngspice: source <this file>, then run"]
    head.append("* Assumptions:")
    for a in all_assumptions:
        head += _comment_lines("  " + a)
    if all_warnings:
        head.append("* Warnings:")
        for w in all_warnings:
            head += _comment_lines("  " + w)
    tail = ([".options " + " ".join(opts)] if opts else [])
    tail += [f".tran {_num(h)} {_num(stop)} 0 {_num(h)}" + (" uic" if uic else ""), ".end"]
    text = "\n".join(head + body + tail) + "\n"
    problems = netlist_problems(text)
    if problems:                                        # the grammar above cannot produce one: a bug
        raise SpiceExportError("unsafe netlist line(s): " + "; ".join(problems[:3]))
    return SpiceNetlist(text, {k: v for k, v in nodes.items() if k != GROUND}, names, h, stop,
                        all_assumptions, all_warnings)


def _mtl_lines(idx: int, el: MTL, nodes: Dict[str, str]) -> List[str]:
    t_v, t_i, z_m, v_m = _modal(el.l_h_per_m, el.c_f_per_m)
    tv_inv = np.linalg.inv(t_v)
    n = len(el.near_nodes)
    out: List[str] = []
    for k in range(n):
        ports = {}
        for end, terms in (("n", el.near_nodes), ("f", el.far_nodes)):
            prev = "0"
            for i, node in enumerate(terms):
                if node == GROUND or tv_inv[k, i] == 0.0:
                    continue
                top = f"x{idx}_m{k}{end}e{i}"
                out.append(f"E{idx}_m{k}{end}{i} {top} {prev} {nodes[node]} 0 {_num(tv_inv[k, i])}")
                prev = top
            port = f"x{idx}_m{k}{end}"
            out.append(f"V{idx}_m{k}{end} {prev} {port} DC 0")
            ports[end] = port
            for i, node in enumerate(terms):
                if node != GROUND and t_i[i, k] != 0.0:
                    out.append(f"F{idx}_{end}{i}_m{k} {nodes[node]} 0 V{idx}_m{k}{end} {_num(t_i[i, k])}")
        out.append(f"T{idx}_m{k} {ports['n']} 0 {ports['f']} 0 Z0={_num(z_m[k])} "
                   f"TD={_num(el.length_m / v_m[k])} REL={COUPLED_LINE_REL}")
    return out


def export_spice_items(nodes: Iterable[str], items: Iterable[object], probes: Iterable[str] = (), *,
                       step_s: float, stop_s: float, title: str = "",
                       options: Optional[Dict[str, float]] = None, step_points: bool = False) -> SpiceNetlist:
    """:func:`export_spice` of the circuit :func:`~coppernicus.engine.si.circuit.assemble` builds from
    ``items`` (IR elements and :class:`Subcircuit` devices, e.g. an IBIS driver): every Subcircuit is
    flattened into its primitive elements, and its assumptions and warnings go into the header."""
    items = list(items)
    subs = [it for it in items if isinstance(it, Subcircuit)]
    circuit = assemble(nodes, items, probes)
    assumptions = [f"{s.name} ({s.kind}): {a}" for s in subs for a in s.assumptions]
    warnings = [f"{s.name} ({s.kind}): {w}" for s in subs for w in s.warnings]
    return export_spice(circuit, step_s=step_s, stop_s=stop_s, title=title, assumptions=assumptions,
                        warnings=warnings, options=options, step_points=step_points)


def netlist_problems(text: str) -> List[str]:
    """The lines of ``text`` outside the exporter's grammar (empty when every line is safe): comments
    "* " + printable ASCII (never "*#", which ngspice runs as a control command), element lines of the
    letters R C L K V I E F B T with names, numbers and pwl/v() expressions only, continuation lines of
    numbers, and the commands .tran, .options, .end; no forbidden word on a command or continuation
    line (element lines carry the IR's names, rebuilt from letters, digits and underscores: a net named
    WRITE_EN stays a node name)."""
    out = []
    for k, line in enumerate(text.splitlines(), start=1):
        if line.startswith("*"):
            if not _COMMENT.match(line):
                out.append(f"line {k}: comment outside '* ' + printable ASCII")
            continue
        low = line.lower()
        if not (_ELEMENT_LINE.match(line) or _CONTINUATION.match(line) or _COMMAND.match(line)):
            out.append(f"line {k}: not an element, continuation or allowed command line")
        elif line.startswith(".") and not _COMMAND.match(line):
            out.append(f"line {k}: command not allowed")
        if not _ELEMENT_LINE.match(line) and any(w in _FORBIDDEN for w in re.findall(r"[a-z]+", low)):
            out.append(f"line {k}: forbidden word")          # element lines hold IR names, rebuilt safe
    return out
