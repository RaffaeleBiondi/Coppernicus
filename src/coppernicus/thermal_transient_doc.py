"""The board's temperature over time, read out: the verdicts against the user's limits, the
``<project>_thermal_transient_summary.json`` document, its text, and the CSV and PNG files. From
:mod:`coppernicus.thermal_transient` alone (no engine).

The document is the one source of the command line's text, the MCP tool's answer and the numbers of
the HTML report; the curves themselves are in the CSV files.

What is judged: the largest value of a curve over the whole timeline, against ``max_board_c`` (the
hottest cell of any layer) and ``max_part_c`` (the hottest cell under that part, on its side), only
those the user set.

* Over the limit: a fail; the first instant is the end of the first step over it.
* At the limit or below it: a pass only when nothing in the run can hide a higher temperature, else not
  judged, with every reason (:func:`_doubts`): the maximum plus ``ERROR_MARGIN`` times the time-step
  error there, an estimate, is over the limit; a state too short for the time step; a time step longer
  than the board's time scale; a timeline not checked against half the step to its end; a state whose
  power tree did not converge; a load no copper reaches, whose heat is missing.
* Not judged either way: a run whose energy does not balance, a part without a curve.

A fail closer to its limit than the time-step error is said in ``warnings``.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from coppernicus.figure_lock import writes_figure
from coppernicus.maps import safe_file_name
from coppernicus.temperature import PART_DISSIPATION, dissipation_text
from coppernicus.thermal_transient import (
    ERROR_MARGIN,
    MIN_STATE_STEPS,
    NO_CAPACITY,
    SavedMaps,
    ThermalRun,
    ThermalTransientOptions,
    ThermalTransientResult,
    round_down,
)

BOARD = "board"
LIMITS_AT = "thermal.transient.limits"
# What the numbers are, and what they are not: the first assumption of every document.
NOT_THE_DIE = ("These are board temperatures. A part's curve is the board under it: its die is hotter than "
               "that and heats and cools faster. No junction temperature is estimated.")
FIXED_H = ("The convection is one value for the whole run: a state of a timeline cannot change it (a fan "
           "that starts, for example).")
PLOTTED_PARTS = 6                         # curves of parts in the PNG, the limited ones first


# ---------------------------------------------------------------------- verdicts

def judge(result: ThermalTransientResult, options: ThermalTransientOptions
          ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
    """(the verdicts, the limits not judged with their reason, the notes on fails closer to their
    limit than the time-step error)."""
    verdicts: List[Dict[str, Any]] = []
    not_judged: List[Dict[str, Any]] = []
    notes: List[str] = []
    for name, run in result.runs.items():
        board_error = None if run.check is None else run.check.error_c + run.between_c
        targets = [] if options.max_board_c is None else [
            (BOARD, options.max_board_c, [run.board_max_c], [board_error], f"{LIMITS_AT}.max_board_c")]
        for ref, limit in options.max_part_c.items():
            curves = [c for c in (run.part(b.name) for b in result.parts if b.ref == ref) if c is not None]
            targets.append((ref, limit, [c.max_c for c in curves],
                            [None if c.error_c is None else c.error_c + c.between_c for c in curves],
                            f"{LIMITS_AT}.max_part_c.{ref}"))
        for target, limit, curves, errors, source in targets:
            entry = {"timeline": name, "target": target, "limit_c": float(limit), "source": source}
            broken = ("the run's energy does not balance: its linear solves are not accurate"
                      if not run.energy.balanced else "" if curves else
                      "it has no curve: it is outside the board's outline, or has no pads and no courtyard")
            if broken:
                not_judged.append({**entry, "max_c": None, "error_c": None, "reason": broken,
                                   "dt_s_needed": None})
                continue
            curve = np.max(np.asarray(curves, dtype=float), axis=0)
            top, over = float(curve.max()), np.flatnonzero(curve > limit)
            error = None if None in errors else float(max(errors))
            entry.update(max_c=top, error_c=error)
            if len(over):
                verdicts.append({**entry, "first_exceeded_s": float(run.times_s[over[0]]), "status": "fail"})
                notes += _near(name, target, top, float(limit), error)
                continue
            # A board that only cools is at its hottest at the start, which is given: the time step has
            # nothing to resolve. A state's missing heat is still a doubt.
            cools = not run.heat_w.any() and int(curve.argmax()) == 0
            reasons, dt_s = _doubts(result, run, top, float(limit), error, cools)
            if reasons:
                not_judged.append({**entry, "reason": "; ".join(reasons), "dt_s_needed": dt_s})
            else:
                verdicts.append({**entry, "first_exceeded_s": None, "status": "pass"})
    return verdicts, not_judged, notes


def _doubts(result: ThermalTransientResult, run: ThermalRun, top: float, limit: float,
            error: Optional[float], cools: bool = False) -> Tuple[List[str], Optional[float]]:
    """(why a maximum ``top`` within its limit is not a pass, none when it is one; the time step that
    would resolve what the time step is to blame for, about, or None). ``cools``: the maximum is the
    start, so nothing of the time step is a reason."""
    reasons, steps = [], []
    used = dict.fromkeys(s.state for s in run.timeline if s.state)
    for state in used:
        if not result.states[state].converged:
            reasons.append(f"the power tree of state {state} did not converge")
        if result.states[state].not_reached:
            reasons.append(f"in state {state} no copper path reaches "
                           f"{', '.join(result.states[state].not_reached)}: that heat is missing, so the "
                           "temperature is too low")
    if cools:
        return reasons, None
    for state, lasts in result.short_states(run).items():
        steps.append(round_down(lasts / MIN_STATE_STEPS))
        reasons.append(f"state {state} lasts {lasts:g} s, less than {MIN_STATE_STEPS:g} time steps of "
                       f"{run.dt_s:g} s, so its peak is not resolved (it takes a dt_s of {steps[-1]:g} s or "
                       "less)")
    end = float(run.times_s[-1])
    if run.check is None:
        reasons.append("the time-step error is not known: the check against half the step is off "
                       "(check_until_s: 0)")
    elif not run.check.whole_span:
        reasons.append(f"the time-step error is not known after {run.check.until_s:g} s: the check against "
                       f"half the step stops there (check_until_s), before the end at {end:g} s")
    if result.step_too_long(run):
        steps.append(round_down(result.lumped_tau_s))
        reasons.append(f"the time step, {run.dt_s:g} s, is longer than the time scale of the whole board, "
                       f"{result.lumped_tau_s:.3g} s, so the time-step error may be much larger than stated "
                       f"(it takes a dt_s of {steps[-1]:g} s or less)")
    margin = 0.0 if error is None else ERROR_MARGIN * error
    if top + margin > limit:
        # The error goes with the step. Half of what is left goes to the maximum, which rises as the step
        # shrinks. A step under a hundredth of this one is no advice.
        share = (limit - top) / margin / 2
        dt_s = round_down(run.dt_s * share) if share > 0.01 else None
        steps += [] if dt_s is None else [dt_s]
        reasons.append(f"its maximum, {top:.2f} °C, is within the limit, but not with {ERROR_MARGIN:g} times "
                       f"the estimated time-step error there added, {ERROR_MARGIN:g} × {error:.3g} °C: "
                       + ("it is too close to the limit for a smaller dt_s to tell" if dt_s is None else
                          f"a dt_s of about {dt_s:g} s or less could tell"))
    return reasons, min(steps, default=None)


def _near(timeline: str, target: str, top: float, limit: float, error: Optional[float]) -> List[str]:
    """What to say of a fail that the time step could be to blame for."""
    if error is not None and top - limit <= error:
        return [f"Timeline {timeline}: the maximum of {_target(target)}, {top:.2f} °C, is over its limit "
                f"({limit:g} °C) by less than the time-step error there ({error:.3g} °C): a smaller dt_s "
                "could change its verdict (fail)."]
    return []


def _target(target: str) -> str:
    return "the board" if target == BOARD else f"the board under {target}"


def _verdict(verdicts: Sequence[Mapping[str, Any]],
             not_judged: Sequence[Mapping[str, Any]]) -> Tuple[str, str]:
    """(fail / not_judged / pass, one line)."""
    failed = [v for v in verdicts if v["status"] == "fail"]
    if failed:
        return "fail", "Over the limit: " + "; ".join(
            f"{_target(v['target'])} in {v['timeline']} ({v['max_c']:.2f} °C, limit {v['limit_c']:g} °C, "
            f"first at {v['first_exceeded_s']:g} s)" for v in failed) + "."
    if not_judged:
        return "not_judged", "Not judged: " + "; ".join(
            f"{_target(e['target'])} in {e['timeline']} ({e['reason']})" for e in not_judged) + "."
    if not verdicts:
        return "not_judged", "No limits set: nothing is judged."
    return "pass", (f"Every limit holds over the whole of every timeline, with {ERROR_MARGIN:g} times the "
                    "estimated time-step error added.")


# ---------------------------------------------------------------------- the document

def _peak(run: ThermalRun, curve: np.ndarray) -> Dict[str, float]:
    k = int(np.argmax(curve))
    return {"max_c": float(curve[k]), "t_s": float(run.times_s[k]), "end_c": float(curve[-1])}


def short_states_text(short: Mapping[str, float]) -> str:
    """What the time-step error does not cover, or ""."""
    return "" if not short else (
        "not covered: the peak of " + ", ".join(f"{state} ({lasts:g} s)" for state, lasts in short.items())
        + f", shorter than {MIN_STATE_STEPS:g} time steps")


def _accuracy(name: str, run: ThermalRun, short: Mapping[str, float]) -> Dict[str, Any]:
    c = run.check
    left_out = short_states_text(short)
    span = "over the whole timeline" if c.whole_span else f"up to {c.until_s:g} s only, not after it"
    return {
        "timeline": name, "error_c": c.error_c, "difference_c": c.difference_c, "t_s": c.t_s, "x_mm": c.x_mm,
        "y_mm": c.y_mm, "layer": c.layer, "until_s": c.until_s, "whole_span": c.whole_span, "dt_s": run.dt_s,
        "unresolved_states": list(short),
        "text": (f"time-step error about {c.error_c:.3g} °C (an estimate; a limit passes only with "
                 f"{ERROR_MARGIN:g} times the error at its place added), at {c.t_s:g} s on {c.layer} at "
                 f"({c.x_mm:.2f}, {c.y_mm:.2f}) mm (against the same run at half the step, checked {span}); "
                 f"a smaller dt_s than {run.dt_s:g} s lowers it, about in proportion"
                 + (f"; {left_out}" if left_out else ""))}


def _timeline(name: str, run: ThermalRun, limited: Sequence[str], top: int, files: Mapping[str, Any],
              dissipation_j: Optional[float] = None) -> Dict[str, Any]:
    parts = sorted(({"part": p.name, **_peak(run, p.max_c)} for p in run.parts), key=lambda d: -d["max_c"])
    shown = [p for i, p in enumerate(parts) if i < top or p["part"] in limited]
    e = run.energy
    return {
        "timeline": name, "steps": [{"t0_s": s.t0_s, "t1_s": s.t1_s, "state": s.state} for s in run.timeline],
        "span_s": float(run.times_s[-1]), "dt_s": run.dt_s, "time_steps": len(run.times_s) - 1,
        "board": _peak(run, run.board_max_c),
        "probes": [{"probe": p.probe.name, "layer": p.probe.layer, "x_mm": p.probe.x_mm, "y_mm": p.probe.y_mm,
                    **_peak(run, p.t_c)} for p in run.probes],
        "parts": shown, "parts_not_listed": len(parts) - len(shown),
        "saved": [{"t_s": s.t_s, "requested_s": s.requested_s,
                   "layers": [dict(zip(("x_mm", "y_mm", "max_c"), m.hottest()), layer=m.layer_name)
                              for m in s.maps]} for s in run.saved],
        "energy": {"heat_j": e.heat_j, "stored_j": e.stored_j, "to_ambient_j": e.to_ambient_j,
                   "residual_j": e.residual_j,
                   **({} if dissipation_j is None else {"part_dissipation_j": dissipation_j})},
        **files}


def transient_summary(result: ThermalTransientResult, options: ThermalTransientOptions,
                      files: Optional[Mapping[str, Mapping[str, Any]]] = None, parts_file: str = "",
                      top: int = 10, steady_limits: Sequence[str] = ()) -> Dict[str, Any]:
    """The document (units in every key, no curves). ``files``: per timeline what :func:`write_files`
    wrote; ``top``: the hottest parts listed per timeline (one with a limit always is);
    ``steady_limits``: the names of the project's limits on the settled temperature, which judge
    nothing here."""
    verdicts, not_judged, notes = judge(result, options)
    verdict, note = _verdict(verdicts, not_judged)
    c = result.capacity
    limited = [b.name for b in result.parts if b.ref in options.max_part_c]
    bare = result.parts_without_capacity()
    warnings = list(result.warnings) + notes
    unchecked = [n for n, run in result.runs.items() if run.check is None]
    if unchecked:
        warnings.append(f"The time-step error of {', '.join(unchecked)} is not known: the check against half "
                        "the step is off (check_until_s: 0).")
    if steady_limits:
        warnings.append(f"The project's thermal {' and '.join(steady_limits)} judge the settled board "
                        "temperature (solve --thermal), not this one: set limits in thermal: transient: "
                        "limits to judge it.")
    est = result.estimate
    entered = any(s.dissipation_w for s in result.states.values())
    return {
        "kind": "thermal_transient", "verdict": verdict, "verdict_note": note, "verdicts": verdicts,
        "not_judged": not_judged, "error_margin": ERROR_MARGIN,
        "limits": {**({} if options.max_board_c is None else {"max_board_c": options.max_board_c}),
                   **({"max_part_c": dict(options.max_part_c)} if options.max_part_c else {})},
        "accuracy": [_accuracy(n, run, result.short_states(run)) for n, run in result.runs.items()
                     if run.check is not None],
        "ambient_c": result.ambient_c, "start_c": result.start_c, "airflow_m_s": result.airflow_m_s,
        "h_w_m2k": result.h_w_m2k, "grid_mm": result.grid_mm, "grid_nx": result.grid_nx,
        "grid_ny": result.grid_ny, "grid_cells": result.grid_cells, "layers": list(result.layers),
        "states": [{"state": n, "heat_w": s.heat_w, "heat_by_kind_w": dict(s.heat_by_kind_w),
                    **({"dissipation_w": dict(s.dissipation_w)} if s.dissipation_w else {}),
                    "converged": s.converged} for n, s in result.states.items()],
        "heat_capacity": {"total_j_per_k": c.total_j_per_k, "copper_j_per_k": c.copper_j_per_k,
                          "laminate_j_per_k": c.laminate_j_per_k, "parts_j_per_k": c.parts_j_per_k},
        "board_time_scale_s": result.lumped_tau_s,
        "parts_total": len(result.parts), "parts_without_capacity": len(bare), "parts_file": parts_file,
        "timelines": [_timeline(n, run, limited, top, (files or {}).get(n, {}),
                                result.dissipation_j(run) if entered else None)
                      for n, run in result.runs.items()],
        "estimate": {"unknowns": est.unknowns, "cell_mm": est.cell_mm, "layers": est.layers,
                     "steps": dict(est.steps), "check_steps": dict(est.check_steps),
                     "dc_solves": est.dc_solves, "factorizations": est.factorizations,
                     "memory_bytes": est.total_bytes, "machine_memory_bytes": est.machine_bytes,
                     "exceeds_memory": est.risk, "text": est.text},
        "warnings": warnings, "assumptions": [NOT_THE_DIE, FIXED_H, *result.assumptions],
        "stats": dict(result.stats)}


# ---------------------------------------------------------------------- text

def _steps_text(steps: Sequence[Mapping[str, Any]], shown: int = 8) -> str:
    out = [f"{s['t0_s']:g}–{s['t1_s']:g} s {s['state'] or 'no heat'}" for s in steps[:shown]]
    return ", ".join(out) + (f", … ({len(steps)} steps)" if len(steps) > shown else "")


def transient_text(doc: Mapping[str, Any]) -> List[str]:
    """The lines ``coppernicus thermal-transient`` prints, from the document."""
    c = doc["heat_capacity"]
    lines = [
        f"Board temperature over time: ambient {doc['ambient_c']:g} °C, start {doc['start_c']:g} °C, airflow "
        f"{doc['airflow_m_s']:g} m/s (h {doc['h_w_m2k']:.3g} W/m²K per face, the whole run); grid "
        f"{doc['grid_nx']} × {doc['grid_ny']} cells of {doc['grid_mm']:.3g} mm",
        f"  heat capacity {c['total_j_per_k']:.3g} J/K (copper {c['copper_j_per_k']:.3g}, laminate "
        f"{c['laminate_j_per_k']:.3g}, parts {c['parts_j_per_k']:.3g}; {doc['parts_without_capacity']} of "
        f"{doc['parts_total']} parts add none); time scale of the whole board "
        f"{doc['board_time_scale_s']:.3g} s, not calibrated"]
    for s in doc["states"]:
        kinds = sorted(s["heat_by_kind_w"].items(), key=lambda kv: -kv[1])
        lines.append(f"  state {s['state']}: {s['heat_w']:.3g} W ("
                     + ", ".join(f"{k} {w:.3g} W" for k, w in kinds) + ")"
                     + ("" if s["converged"] else ", NOT CONVERGED"))
        if s.get("dissipation_w"):
            lines.append(f"    {PART_DISSIPATION} (dissipation_w, entered): "
                         f"{dissipation_text(s['dissipation_w'])}")
    accuracy = {a["timeline"]: a for a in doc["accuracy"]}
    for t in doc["timelines"]:
        name = t["timeline"]
        lines += [f"\nTimeline {name}: {_steps_text(t['steps'])}; {t['time_steps']:,} steps of "
                  f"{t['dt_s']:g} s",
                  f"  {'':<24} {'max':>10} {'at':>10} {'end':>10}"]
        rows = [("board, hottest cell", t["board"])]
        rows += [(f"probe {p['probe']} ({p['layer']})", p) for p in t["probes"]]
        rows += [(f"board under {p['part']}", p) for p in t["parts"]]
        lines += [f"  {label:<24} {r['max_c']:>7.2f} °C {r['t_s']:>8.4g} s {r['end_c']:>7.2f} °C"
                  for label, r in rows]
        if t["parts_not_listed"]:
            lines.append(f"  {t['parts_not_listed']} cooler parts not listed (the CSV has them all)")
        lines.append(f"  {accuracy[name]['text']}" if name in accuracy else "  time-step error: not checked")
        def found(v: Mapping[str, Any]) -> str:
            if v["max_c"] is None:
                return ""
            error = ("" if v["error_c"] is None else
                     f" (estimated time-step error there {v['error_c']:.3g} °C)")
            return f": {v['max_c']:.2f} °C{error}"
        for v in (v for v in doc["verdicts"] if v["timeline"] == name):
            first = "" if v["first_exceeded_s"] is None else f", first over it at {v['first_exceeded_s']:g} s"
            lines.append(f"  {v['status'].upper()} {_target(v['target'])}{found(v)}, limit "
                         f"{v['limit_c']:g} °C{first} ({v['source']})")
        lines += [f"  NOT JUDGED {_target(e['target'])}{found(e)}, limit {e['limit_c']:g} °C: {e['reason']}"
                  for e in doc["not_judged"] if e["timeline"] == name]
        lines += [f"  {label}: {t[key]}" for key, label in (("csv_file", "CSV"), ("png_file", "Curves"))
                  if t.get(key)]
        lines += [f"  Map: {path}" for path in t.get("map_files", [])]
    lines.append("")
    lines += [f"assumption: {a}" for a in doc["assumptions"]]
    lines += [f"warning: {w}" for w in doc["warnings"]]
    if doc.get("parts_file"):
        lines.append(f"Parts' heat capacities: {doc['parts_file']}")
    lines.append(f"Verdict: {doc['verdict']}. {doc['verdict_note']}")
    return lines


# ---------------------------------------------------------------------- files

def _cell(x) -> str:
    return "" if x is None else f"{x:.7g}"


def write_curves_csv(run: ThermalRun, path) -> Path:
    """One row per time step (the first: the start): ``time_s``, ``heat_w`` (the step's mean),
    ``board_max_c``, ``probe NAME_c`` and, per part, ``part REF_max_c`` and ``part REF_mean_c`` (the
    board under it)."""
    path = Path(path)
    header = ["time_s", "heat_w", "board_max_c", *(f"probe {p.probe.name}_c" for p in run.probes),
              *(f"part {p.name}_{k}_c" for p in run.parts for k in ("max", "mean"))]
    columns = [run.times_s, run.heat_w, run.board_max_c, *(p.t_c for p in run.probes),
               *(c for p in run.parts for c in (p.max_c, p.mean_c))]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows([_cell(x) for x in row] for row in zip(*columns))
    return path


def write_parts_csv(result: ThermalTransientResult, path) -> Path:
    """One row per part: its area and heat capacity, where that comes from (``3d_model``, ``user``,
    ``none`` with the reason) and the box of its 3D model."""
    path = Path(path)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["part", "side", "x_mm", "y_mm", "area_mm2", "area_from", "heat_capacity_j_per_k",
                    "source", "reason", "model", "box_x_mm", "box_y_mm", "box_z_mm", "notes"])
        for p in result.parts:
            w.writerow([p.name, p.side, _cell(p.x_mm), _cell(p.y_mm), _cell(p.area_mm2), p.area_from,
                        "" if p.source == NO_CAPACITY else _cell(p.j_per_k), p.source, p.reason, p.model,
                        *(map(_cell, p.box_mm) if p.box_mm else ("", "", "")), "; ".join(p.notes)])
    return path


def _figure(height: float, width: float = 8.0, dpi: int = 150):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    fig = Figure(figsize=(width, height), dpi=dpi, layout="constrained")
    FigureCanvasAgg(fig)
    return fig


def _plain(text: str) -> str:
    """A name for matplotlib, which reads a pair of $ as mathematics."""
    return text.replace("$", r"\$")


@writes_figure
def write_curves_png(result: ThermalTransientResult, options: ThermalTransientOptions, run: ThermalRun,
                     path) -> Path:
    """The timeline's temperatures (the hottest cell, the probes, the parts with a limit and the
    hottest others), the limits dashed, and the heat below them."""
    path = Path(path)
    fig = _figure(6.0)
    ax, low = fig.subplots(2, 1, sharex=True, height_ratios=(4, 1))
    ax.plot(run.times_s, run.board_max_c, color="0.15", lw=1.8, label="board, hottest cell")
    for p in run.probes:
        ax.plot(run.times_s, p.t_c, ls="-.", lw=1.2, label=_plain(f"probe {p.probe.name}"))
    refs = {b.name: b.ref for b in result.parts}
    ranked = sorted(run.parts, key=lambda p: (refs[p.name] not in options.max_part_c, -float(p.max_c.max())))
    for p in ranked[:PLOTTED_PARTS]:
        [line] = ax.plot(run.times_s, p.max_c, lw=1.2, label=_plain(f"board under {p.name}"))
        if refs[p.name] in options.max_part_c:
            limit = options.max_part_c[refs[p.name]]
            ax.axhline(limit, color=line.get_color(), ls="--", lw=0.9,
                       label=_plain(f"limit of {p.name}, {limit:g} °C"))
    if options.max_board_c is not None:
        ax.axhline(options.max_board_c, color="0.15", ls="--", lw=0.9,
                   label=f"limit of the board, {options.max_board_c:g} °C")
    ax.set_ylabel("board temperature (°C)")
    error = "" if run.check is None else f" (estimated time-step error {run.check.error_c:.2g} °C)"
    left_out = short_states_text(result.short_states(run))
    ax.set_title(_plain(f"Board temperature over time — {run.name}{error}"
                        + (f"\n{left_out}" if left_out else "")), fontsize=11)
    ax.legend(fontsize=7.5)
    ax.grid(alpha=0.3)
    low.step(run.times_s[1:], run.heat_w[1:], where="pre", color="0.35", lw=1.2)
    own = {n: s.dissipation_w for n, s in result.states.items()
           if s.dissipation_w and any(step.state == n for step in run.timeline)}
    if own:
        at = [t for s in run.timeline for t in (s.t0_s, s.t1_s)]
        w = [sum(own.get(s.state, {}).values()) for s in run.timeline for _ in range(2)]
        low.plot(at, w, color="#c44e52", lw=1.2, ls="--")
        names = [f"{n}: {dissipation_text(d, 6)}" for n, d in own.items()]
        names = names[:4] + ([f"and {len(names) - 4} more states"] if len(names) > 4 else [])
        low.set_title(_plain(f"dashed: {PART_DISSIPATION}, entered, in the heat\n" + "\n".join(names)),
                      fontsize=7.5, loc="left", color="#c44e52")
    low.set_ylim(bottom=0)
    low.set_ylabel("heat (W)")
    low.set_xlabel("time (s)")
    low.grid(alpha=0.3)
    fig.savefig(path)
    return path


def map_scale(result: ThermalTransientResult) -> Tuple[float, float]:
    """(lowest, highest) °C over every saved map of every timeline: one scale, so they compare."""
    maps = [m for run in result.runs.values() for s in run.saved for m in s.maps]
    if not maps:
        return result.ambient_c, result.ambient_c
    return min(float(np.nanmin(m.t_c)) for m in maps), max(m.peak_c for m in maps)


@writes_figure
def write_maps_png(run: ThermalRun, saved: SavedMaps, scale: Tuple[float, float], path,
                   outline: Sequence[np.ndarray] = ()) -> Path:
    """The saved layers side by side at one instant, on ``scale``; each one's hottest cell marked."""
    from matplotlib import colormaps

    from coppernicus.temperature import CMAP
    path = Path(path)
    n = len(saved.maps)
    fig = _figure(5.0, 1.5 + 5.5 * n)
    lo, hi = scale[0], max(scale[1], scale[0] + 1e-9)
    axes = fig.subplots(1, n, squeeze=False)[0]
    for ax, m in zip(axes, saved.maps):
        d = m.cell_mm
        im = ax.imshow(np.ma.masked_invalid(m.t_c), cmap=colormaps[CMAP].with_extremes(bad="0.75"), vmin=lo,
                       vmax=hi, origin="upper", interpolation="nearest",
                       extent=(m.x_mm[0] - d / 2, m.x_mm[-1] + d / 2, m.y_mm[-1] + d / 2, m.y_mm[0] - d / 2))
        for ring in outline:
            closed = np.vstack([ring, ring[:1]])
            ax.plot(closed[:, 0], closed[:, 1], color="0.35", lw=0.8)
        x, y, t = m.hottest()
        ax.scatter([x], [y], marker="x", s=40, c="#00bfff", zorder=5)
        ax.set_title(_plain(f"{m.layer_name}: hottest cell {t:.2f} °C"), fontsize=10)
        ax.set_aspect("equal")
        ax.set_xlabel("x (mm)")
        ax.set_ylabel("y (mm)")
    fig.colorbar(im, ax=list(axes), label="board temperature (°C)")
    fig.suptitle(_plain(f"{run.name} at {saved.t_s:g} s"), fontsize=11)
    fig.savefig(path)
    return path


def write_files(result: ThermalTransientResult, options: ThermalTransientOptions, folder, stem: str,
                outline: Sequence[np.ndarray] = (), maps: bool = True
                ) -> Tuple[Dict[str, Dict[str, Any]], str]:
    """Every timeline's CSV and PNG of the curves and, with ``maps``, one PNG per saved instant; the
    parts' CSV. (timeline -> ``csv_file``, ``png_file``, ``map_files``, the parts' file)."""
    folder, taken = Path(folder), set()
    scale = map_scale(result)

    def named(name: str, suffix: str) -> Path:
        path, k = folder / f"{name}{suffix}", 1
        while path.name.lower() in taken:       # two timelines may give one file name
            k += 1
            path = folder / f"{name}_{k}{suffix}"
        taken.add(path.name.lower())
        return path
    files: Dict[str, Dict[str, Any]] = {}
    for name, run in result.runs.items():
        base = f"{stem}_{safe_file_name(name)}_thermal_transient"
        files[name] = {
            "csv_file": write_curves_csv(run, named(base, ".csv")).as_posix(),
            "png_file": write_curves_png(result, options, run, named(base, ".png")).as_posix(),
            "map_files": [
                write_maps_png(run, s, scale, named(f"{base}_{s.t_s:g}s", ".png"), outline).as_posix()
                for s in (run.saved if maps else ()) if s.maps]}
    parts = write_parts_csv(result, named(f"{stem}_thermal_transient_parts", ".csv"))
    return files, parts.as_posix()
