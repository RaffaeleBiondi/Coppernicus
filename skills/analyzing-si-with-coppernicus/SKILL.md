---
name: analyzing-si-with-coppernicus
description: Use when asked about signal integrity on a PCB line (integrità del segnale), overshoot or undershoot (sovraelongazione), ringing or ringback, reflections (riflessioni), termination or a series resistor value (terminazione, resistenza serie), a trace's impedance profile or delay (profilo di impedenza, ritardo), an IBIS model or a receiver's thresholds, or whether a clock or data line "is clean", for a KiCad (.kicad_pcb) board, and the Coppernicus MCP tools (si_propose_channel, si_extract, si_solve, si_sweep…) or the `coppernicus si` CLI are available.
---

# Analyzing signal integrity with Coppernicus

## Overview

Coppernicus 0.6 analyses **one line at a time**: from a driver pin through series parts to the
receivers. It extracts each section's Z0 and delay from the real copper and stackup, simulates the
transient with simplified or IBIS models, and measures every receiver's waveform. **It gives facts,
not verdicts.** A verdict exists only against the receiver's IBIS data, a JESD8 preset the user
chose, or limits the user gave. Your job is to measure, explain where and why, and ask for what is
missing. No crosstalk, coupled lines or differential pairs in 0.6 (0.7). Power rails, IR drop and
PDN noise are the [PDN skill](../analyzing-pdn-with-coppernicus/SKILL.md)'s.

## Workflow (MCP tools)

1. `si_propose_channel(board_path, driver="U1.1")` (or `net=`): the channel's nets through series
   parts, the shunt parts, the receivers, the reference nets per layer with their overlap, issues,
   and the `si: channels:` entry. **Nothing in it is confirmed.** Show it to the user: each series
   value (read from the KiCad Value field), each reference net, the driver and the receivers.
2. Models, from the user only:
   - **IBIS:** the user gives the `.ibs` file; `si_ibis_import(path)` copies it into the user's IBIS
     library and returns the `si: models:` entries. `si_ibis_list()` shows the library,
     `si_ibis_inspect(file)` what Coppernicus reads and ignores of a file, each model's status and
     each pin's package. The driver and receivers then name `model` and `buffer`.
   - **Simplified:** a driver `{r_out_ohm, v_high_v, edge_10_90_s}`, a receiver `{c_in_f}`, with
     values the user gave or read from a data sheet the user pointed to. Say they are linear
     approximations (one output resistance for both edges, no clamps).
   - **Thresholds:** an IBIS receiver's Vinh/Vinl are used when the model has them. Otherwise ask:
     a JESD8 preset the user chooses (`jesd8_lvcmos33`, `jesd8_25`, `jesd8_18`, `jesd8_15`,
     `jesd8_12`, `cmos5`) or their `{vinl_v, vinh_v}`.
3. Save what the user confirmed: `write_project(project_path, board_path, si={...})` with
   `confirmed: true` only on what the user checked, the stimulus (`step`, `pulse`, `clock`,
   `sequence`, `pwl`, `prbs`) and only the limits the user gave. Ask before `overwrite: true`.
4. `si_extract(project_path)`: per section Z0, delay, R, L, C per metre with its estimated error;
   discontinuities; the material ranges ("assumed X = v (default): Z0 −a/+b %"); the Z0 verdict
   only with the user's `z0_min_ohm` / `z0_max_ohm`. A blocked channel (an unconfirmed reference or
   series value, a Value changed since it was confirmed) names what to confirm.
5. `si_solve(project_path)`: the transient per corner (IBIS: typ, min, max), every probe measured
   (levels, overshoot, undershoot, rise, fall, settling, ringback, noise margins, threshold
   crossings) and the delays pad to pad. **Heavy:** read `estimate` first. `solve_too_large` means:
   tell the user the estimate, ask, then `confirm_large: true`. Never confirm on your own.
6. `si_sweep(project_path, channel, kinds)`: the channel once per value of the project's sweeps,
   one kind at a time around the nominal: `corners`, `series_r_ohm` (a series resistor's values),
   `buffers`, `c_load_f`, `stackup_variants`. To try other values, write them into the project
   first. Heavy, as `si_solve`. This is how to answer "which series resistor?": sweep the values
   the user wants compared, then compare overshoot, ringback and delay run by run, judged only
   against the user's limits.
7. `si_export_spice(project_path, channel, path)`: the built channel as an ngspice netlist for the
   user's own simulator. Coppernicus never runs it. Heavy, as `si_solve`.
8. Hand-off: the CLI `coppernicus si solve PROJECT --html` (or `si sweep --html`) writes one offline
   page with the waveforms, the Z0 profile and every verdict with its source. Give the user its path;
   you cannot read the page yourself. The PNGs and CSVs in each result's paths are for the user too.

Errors return `{"error": {code, message, hint}}`: follow the hint. `si_ibis_not_in_library`: the
project names a file the library does not hold; ask the user for the file and import it.
`si_not_confirmed` / `si_value_changed`, or a `si_channel_blocked` that names an unconfirmed item
(a solve needs every part, reference net, driver and receiver confirmed): the user confirms, you
do not.

**Without MCP**, use the CLI (`uv run --project <Coppernicus repo> coppernicus si ...`):
`si propose BOARD --driver U1.1 --json`, `si extract|solve|sweep PROJECT --json --out DIR`,
`si export PROJECT --spice FILE.cir`, `si ibis import|list|library|inspect`. Exit codes: 0 every
judged item passed, 1 a limit or threshold failed, 3 an item not judged (report each `not_judged`
entry), 2 an error; precedence 2, 1, 3, 0. See [Signal integrity](../../docs/signal-integrity.md).

## Verdicts: never invent a threshold or a limit

- Receivers are judged only against: the IBIS model's Vinh/Vinl and [Model Spec]
  S_overshoot/D_overshoot, a JESD8 preset the user chose, or the user's thresholds and `limits`
  (`overshoot_v`, `undershoot_v`, `ringback_margin_v`, `settling_time_s`, `delay_max_s`,
  `delay_min_s`, `rise_time_max_s`, `fall_time_max_s`, `z0_min_ohm`, `z0_max_ohm`). Each verdict
  names its source: quote it.
- Without a source an item is ranked, never failed. Report the number with what it must be compared
  against, and ask for the limit.
- **`not_judged` is an answer, not a pass.** Name each entry, its reason and what would judge it:
  thresholds to choose, a window to lengthen (the edge had not arrived or settled), a limit to set,
  a model file to import.
- Accuracy is reported, never a fail: each section's extraction error, each corner's
  `timestep_err_v`, the unmodelled-loss warning (the transient keeps only the DC resistance, so
  results are optimistic when it fires). Report them with the numbers. A section's extraction
  error is the line's own estimate; a "matrix estimate (information, not judged ...)" warning is
  information, never that error.
- **Quick level** (`quick: true` on `si_extract`, `si_solve`, `si_sweep`; opt-in): two coarse solves
  per cut and a pessimistic estimate per section (about 5 to 6 times the real error), judged against
  the project's `si.options.quick_error_pct` (default 5 %). Above it is a warning, never a fail.
  Near a Z0 limit quick leaves more sections not judged: there, run without `quick` (the full level
  is the reference). Say which mode ran (`extraction_mode`). Do not change `quick_error_pct` or
  `merge_tolerance_pct` (the section merge's tolerance, default 0.1 %) unless the user asks.
- **Super quick level** (`super_quick: true`, opt-in, not with `quick`): indicative values only,
  no verdict (every item `not_judged`). Never base a decision on it; say it is a super quick result
  and pass on its `disclaimer`.
- **Accuracy target** (`target_pct: 5` on `si_extract`, `si_solve`, `si_sweep`, `si_export_spice`, or the
  project's `si.options.target_pct`; opt-in, not with `quick` or `super_quick`): the line is cut into
  cells of at most a tenth of the edge's rise time (a single piece may be longer), each with a stated
  error; a Z0 limit judges each cell's average +- its error, its pieces' extremes are shown, not judged. Faster than quick cold,
  seconds warm; at the target's cells a piece whose representative has no reliable estimate is not judged whatever its
  length (so the line's Z0 verdict is not judged), and the rest of its cell is split around it. The
  unmodelled-loss warning means what it means at the full level: the estimated loss is above the
  threshold, or a stretch has no loss estimate (the warning says which). What the cells change in the waveforms is
  each corner's `segmentation_err_pct_of_swing` in `si_solve` (computed with the driver, loads and stubs);
  `si_extract`'s `waveform_bound_pct_of_swing` counts one passage of one edge only, so do not quote it as the
  waveforms' error. `target_pct: 0` runs the full level (the reference) on a project
  that sets `si.options.target_pct`. A channel with no edge time (no IBIS ramp, simple driver edge or stimulus rise) runs the quick level
  and says so (`target.fallback`): never invent an edge to avoid it. When the driver's model file is not in the
  library, `si_extract` at the target stops instead (`si_ibis_not_in_library`): ask the user for the file, or
  whether the quick level will do. A file there that cannot be used stops it too (`si_ibis_invalid`): give
  the user its reason and remedy.

| Rationalization | Reality |
|---|---|
| "10 % overshoot is the usual rule" | The limit is the receiver's (IBIS [Model Spec]) or the user's. Report the overshoot in volts and ask. |
| "LVCMOS33, so VIH is 2.0 V" | That is a preset the user chooses, not one you pick. The IBIS default 0.8 / 2.0 V is not manufacturer data and Coppernicus never uses it. |
| "Z0 should be 50 Ω ± 10 %" | The target is the design's. Without `z0_min_ohm` / `z0_max_ohm` the Z0 is reported, not judged. |
| "33 Ω is the standard series resistor" | Sweep `series_r_ohm` over the values the user wants compared and show the runs. |
| "The proposal looks right, I'll confirm it" | Only the user confirms series values and reference nets. |
| "The vendor's IBIS file says…" | Vendor files are often confidential: never quote their contents. Report what Coppernicus measured. |
| "It's not judged, but it looks fine" | Report it as not judged, with its reason, never as a pass. |

**Red flags:** a headline "segnale pulito" or "OK" with no source; a table column "Soglia (mia)";
`confirmed: true` the user did not give; `confirm_large: true` without asking.

## Answer recipe

1. **Channel:** driver, receivers, series and shunt parts with their values and who confirmed them;
   models and their source (IBIS file name and buffer, or simplified values and who gave them).
2. **Lines:** Z0 and delay per section with its error estimate, the discontinuities, the material
   defaults assumed and the Z0 range they cause.
3. **Waveforms:** per receiver and corner: overshoot, undershoot, ringback margin, rise and fall,
   settling, delay pad to pad, threshold crossings.
4. **Verdict:** each judged item with its source; `not_judged` entries with their reasons; ranked
   values apart, not judged.
5. **Accuracy and warnings:** the extraction mode (full, quick, super quick or target), the time step error, the
   unmodelled-loss estimate, the coupling-window cap, the far hold, reference changes, plane splits
   and slot crossings, closed-form models outside their range.
6. **Paths** of the report, PNGs and netlist, for the user.

## Common mistakes

- Reading a channel's Z0 from one section: report the profile and the sections that decide it.
- Forgetting the corners: an IBIS channel runs typ, min and max; the worst corner decides.
- Treating a material default as the board's value: the board's stackup gives the values it has;
  the rest are cited defaults whose range `si_extract` reports.
- Committing an IBIS file, its contents or board-derived results to a public repository.
- Writing results next to the board file.
