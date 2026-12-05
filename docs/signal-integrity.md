# Signal integrity (0.6)

Coppernicus 0.6 adds signal integrity (SI) for single lines on a KiCad board: from a driver pin, it
finds the channel (the nets through series parts to the receivers), extracts the line impedance and
delay of every section from the real copper and stackup, simulates the transient with simplified or
IBIS models, measures each receiver's waveform and judges it only against manufacturer data or your
own limits. It runs from the command line (`coppernicus si ...`) and from the MCP server; it writes
JSON, CSV, PNG and an offline HTML page.

- **No GUI yet.** The desktop app gets its SI pages in the 0.6.x release that follows 0.6.0
  (decision D16 of the [design](superpowers/specs/2026-12-02-signal-integrity-design.md)).
- **No SI in CI.** `coppernicus.ci` and the GitHub Action have no SI input in 0.6.0 (D17): SI
  runs locally. The project's own test workflow still checks the SI engine.
- **Crosstalk** (coupled lines, differential pairs, aggressor search) is 0.7.0.

Contents: [what 0.6.0 does and does not](#what-060-does-and-does-not) ·
[try it](#try-it-on-the-examples) · [workflow](#workflow) · [commands](#commands) ·
[project keys](#project-keys) · [verdicts](#measurements-and-verdicts-d8) · [accuracy](#accuracy) ·
[IBIS library](#the-ibis-library-and-privacy) · [SPICE export](#the-spice-export) ·
[HTML report](#the-html-report) · [known limits](#known-limits-of-06) ·
[validation](#validation) · [for maintainers](#for-maintainers).

## What 0.6.0 does and does not

**Does:**

- Proposes a channel from a net or a driver pin: nets through series parts (their values read from
  the KiCad Value field), shunt parts, the driver and receiver candidates, and the reference nets
  per layer. Nothing in a proposal is confirmed, and nothing unconfirmed is simulated (D7).
- Extracts every section of the line: Z0, delay, L, C and R per metre, each with its estimated
  extraction error, by a 2D field solve of the real cross-section (trapezoidal etch and conformal
  solder mask included). Pads, vias, via stubs, branches and slots get closed-form models.
- Estimates the effect of every material value the board does not give (a cited default): the
  extraction is repeated at both ends of its typical range (D6).
- Solves the transient with a simplified driver and receiver, or IBIS models (I-V and V-T tables,
  package R, L, C), at the IBIS corners typ, min and max (D9).
- Measures every probe (levels, overshoot, undershoot, rise and fall, settling, ringback, noise
  margins, threshold crossings) and the delays pad to pad; judges the receivers (D8).
- Sweeps one channel: IBIS corners, series resistor values, driver buffers, receiver capacitive
  load, stackup variants (D9), one kind at a time around the nominal.
- Exports the built channel as an ngspice netlist, which you run in your own simulator.
- Reports the accuracy of everything it computes: the extraction error per section, the time
  step's error per corner, and an estimate of the loss the transient does not model.

**Does not (0.6.0):** crosstalk, coupled lines and differential pairs (0.7.0); full-wave or 3D
fields; IBIS-AMI, SerDes and equalization; DDR, PCIe or USB compliance; BER, jitter and eye masks;
radiated EMC; simultaneous switching noise; SI/PI co-simulation; true differential IBIS; frequency-
dependent losses (the transient uses the DC resistance; the loss it leaves out is estimated and
warned about, D5 revised); package mutual coupling (the diagonal is used, with a warning);
IBIS [Submodel], on-die termination and [Driver Schedule]; KiCad `SI_*` fields; several drivers on
one net; a series capacitor in the channel (refused); a channel that closes a ring (refused). Plane
splits, notches and reference changes are warnings: the references are joined as one ideal 0 V.
The full list is spec section E1.

## Try it on the examples

`examples/si` holds a synthetic four-layer board (`si.kicad_pcb`: a 33 Ω series resistor between
U1 and U2 on F.Cu over a GND plane on In1.Cu, and a plain line from U3 to U4), a synthetic IBIS
file with its package file, and four projects:

```sh
uv run coppernicus si propose examples/si/si.kicad_pcb --driver U1.1
uv run coppernicus si extract examples/si/si-relaxed.coppernicus.yml --out results/si
uv run coppernicus si solve examples/si/si-relaxed.coppernicus.yml --out results/si --html   # exit 0
uv run coppernicus si solve examples/si/si-tight.coppernicus.yml --out results/si            # exit 1
uv run coppernicus si solve examples/si/si-line.coppernicus.yml --out results/si             # exit 0
uv run coppernicus si ibis import examples/si/synthetic_io33.ibs
uv run coppernicus si solve examples/si/si-ibis.coppernicus.yml --out results/si             # exit 0
```

`si-relaxed` and `si-tight` are the same channel with simplified models; the tight one asks for a
Z0 of 50.5 to 51.5 Ω and a delay of at most 0.1 ns, so it fails. `si-line` is a step into an
unloaded line. `si-ibis` uses the synthetic IBIS models: **it needs the `si ibis import` first**.
Without it the channel is not solved, the run is not judged (exit 3) and the hint says to import
the file. This holds on a CI runner too: any job that solves `si-ibis` imports the file into a
temporary library first (`COPPERNICUS_IBIS_LIBRARY`, [below](#where-the-library-is)).

## Workflow

1. **Propose.** `coppernicus si propose BOARD --driver U1.1` (or `--net CLK`; MCP
   `si_propose_channel`). It prints the channel and the `si: channels:` entry to paste into the
   project file. The proposal reads each series part's value from its KiCad Value field (`33R`,
   `22 Ω`, `10p`) and lists the reference candidates per layer with how much copper they have near
   the line. An unparseable Value, broken copper or a parallel path is listed as an issue.
2. **Confirm.** Paste the entry, check each value and reference net against the design, and add
   `confirmed: true` to what you checked: series parts, reference nets, the driver and the
   receivers (and shunt parts). `si extract` blocks a channel whose reference nets or series
   values are not confirmed (`si_not_confirmed`) and only warns about an unconfirmed driver,
   receiver or shunt part, which the extraction does not use; `si solve`, `si sweep` and
   `si export` build the circuit only when everything in the channel is confirmed (otherwise
   `si_channel_blocked`, naming each item, D7). A series part whose Value on the board later
   changes from the one it was confirmed from (`from_value`) blocks the channel until you confirm
   it again (`si_value_changed`); for a shunt part `si extract` warns.
3. **Models.** Give the driver and each receiver a model: a simplified one (`simple:`), or an IBIS
   model from your [IBIS library](#the-ibis-library-and-privacy) (`model:` and `buffer:`, with the
   model listed under `si: models:`). Give the receivers thresholds when the model has none
   (`thresholds:`, a JESD8 preset or your own levels), the stimulus, and the limits you want judged.
4. **Extract.** `coppernicus si extract PROJECT` gives the line constants of every section, the
   discontinuities, the material ranges, the extraction's accuracy, and the Z0 verdict when the
   channel has Z0 limits.
5. **Solve.** `coppernicus si solve PROJECT --html` builds the circuit, finds an accepted time step
   per corner, simulates, measures and judges. The HTML page holds the waveforms, the Z0 profile,
   the measurements, every verdict with its source, and the accuracy.
6. **Sweep.** `coppernicus si sweep PROJECT` runs the channel once per value of the sweeps the
   project defines and compares the runs. It prints its estimate in two parts: the extractions
   before any (the nominal's and each stackup variant's cuts to solve, at most: cuts shared by runs
   are counted in each), then the transients once every run is built, before any transient (grid
   steps expected under rule D and worst case, every run repeating its acceptance). Each run is
   checked as `si solve` checks a channel, as soon as it is built: one beyond this machine's memory
   or the run budget's steps needs `--confirm-large`; the totals are reported, never refused. A
   buffer that is the nominal's own, or one already run, adds no run (`skipped_runs` says why). A
   cancel after a finished run keeps the finished runs and writes them (verdict error, exit 2).
7. **Export.** `coppernicus si export PROJECT --spice channel.cir` writes the built circuit as an
   ngspice netlist.

An AI agent does the same through the MCP tools (`si_propose_channel`, `write_project` with `si`,
`si_extract`, `si_solve`, `si_sweep`, `si_export_spice`, `si_ibis_*`); see [Agents](agents.md#signal-integrity)
and the [SI skill](../skills/analyzing-si-with-coppernicus/SKILL.md).

## Commands

| Command | What it does | Exit codes |
|---|---|---|
| `si propose BOARD (--net NET \| --driver REF.PIN) [--window-mm W] [--json]` | The channel proposal and the entry to paste. `--window-mm`: how far from the channel's copper reference candidates are looked for (default 30 × the nearest dielectric height). | 0, or 2 on an error |
| `si extract PROJECT [--channel NAME]... [--out DIR] [--workers N] [-v] [--json]` | Per channel: routes, legs and sections (Z0, delay, L, C, R per metre, error estimate), discontinuities, material ranges, Z0 verdicts. Writes `<project>_si_summary.json` and, per channel, a CSV and a Z0 profile PNG. Prints its estimate (cuts to solve, cached ones) first. | 0 every judged section's Z0 band inside the limits (or no Z0 limit set), 1 a band outside, 3 a section with a limit not judged, 2 an error or a blocked channel |
| `si solve PROJECT [--channel NAME]... [--out DIR] [--csv PATH] [--html [PATH]] [--confirm-large] [--workers N] [-v] [--json]` | Extraction, build, accepted transient per corner, measurements, verdicts. Writes `<project>_si_solve.json` and, per channel, the waveforms CSV, a waveforms PNG and the Z0 PNG; `--csv` the verdict table, `--html` the offline page. Prints its estimate first. | 0 every judged item passed, 1 a limit or threshold failed, 3 an item not judged (a receiver without thresholds, an edge not arrived or not settled in its window, a limit held back), 2 an error or a blocked channel |
| `si sweep PROJECT [--channel NAME] [--kind KIND]... [--out DIR] [--csv PATH] [--html [PATH]] [--confirm-large] [--workers N] [-v] [--json]` | One channel solved per sweep value, one kind at a time (`corners`, `series_r_ohm`, `buffers`, `c_load_f`, `stackup_variants`; default every kind the project defines). A comparison table, one overlay PNG per kind, each run's own results. | as `si solve`, over the runs |
| `si export PROJECT --spice PATH [--channel NAME] [--corner C] [--confirm-large] [--workers N] [-v] [--json]` | One channel's built circuit as an ngspice netlist (`.cir`, `.sp` or `.spice`), at the corner's accepted step. | 0, or 2 on an error |
| `si ibis import FILE [--json]` | Copies a `.ibs` file (with the `.pkg` its [Package Model] names) or a `.pkg` file into your IBIS library, after reading it; prints the `si: models:` entries to paste. | 0, or 2 |
| `si ibis list [--library] [--json]` | The library folder and its files (name, sha256, size, components, models, package models, intact or changed). `--library` prints only the folder, where it comes from and whether it exists: the same as `si ibis library`. | 0, or 2 |
| `si ibis library [--set FOLDER \| --reset] [--json]` | Shows the library folder and where it comes from; `--set` saves another folder as your setting, `--reset` removes the setting. | 0, or 2 |
| `si ibis inspect FILE [--sha256 SHA] [--json]` | What Coppernicus reads and uses of a `.ibs` or `.pkg` file (a path, or the name of a library file): every keyword used or ignored with the reason, each model's status, each pin's package per corner. | 0, or 2 |

Exit code precedence for `si extract`, `si solve` and `si sweep`: 2, then 1, then 3, then 0. The
accuracy (extraction error, time step error, the loss estimate) never changes an exit code. Exit 3
follows the result's `not_judged` list: every entry there gives it. An item you set no limit for is
informational, with or without a value, and is never in that list (a value is ranked; a monotonic
edge's ringback, with no value, is shown with its reason when `ringback_margin_v` is not set). An item
with a limit or threshold that could not judge is in it (not settled, not arrived, not measured), and
so is every threshold item of a receiver without thresholds. `si extract` without a Z0 limit judges
nothing and exits 0. `--json` prints one JSON document on stdout (the same data as the MCP tools; the summary file
holds the same document); progress and estimates go to stderr. `--out` defaults to `results/` next
to the project file; outputs never overwrite an input (board, project, IBIS file).

`--workers N`: processes for the cross-sections to solve. The default is the CPUs but one, at most
6 (`service.si.MAX_WORKERS`); a channel with few cuts is extracted in one process; the packaged app
uses one.

<!-- TODO(sectmerge): the opt-in `--quick` flag of si extract / solve / sweep (one coarse solve per merged group, its stated bound, every section flagged outside the target, a separate cache kind) is being built in parallel; document it here once it is merged. Not in 7e26ddf. -->

## Project keys

SI lives under `si:` in the project file (`*.coppernicus.yml`), next to the PI keys; a file without
`si:` loads and saves exactly as before. Keys are strict (an unknown key is an error that lists the
known ones), units are in the key names, and keys at their default are not written. A key given
twice in one mapping of the `si:` block is an error. The block holds no path. The whole schema is
`coppernicus.project` (`SI_*_KEYS`, `SiProject`).

The relaxed example, as `make_examples.py` writes it:

```yaml
board: si.kicad_pcb
si:
  channels:
  - name: CLK
    series_parts:
      R1:
        resistance_ohm: 33.0
        from_value: 33R
        confirmed: true
    reference_nets:
      In1.Cu:
      - net: GND
        confirmed: true
    driver:
      pin: U1.1
      simple:
        r_out_ohm: 20.0
        v_high_v: 3.3
        edge_10_90_s: 1.0e-10
      confirmed: true
    receivers:
    - pin: U2.1
      simple:
        c_in_f: 2.0e-12
      thresholds: jesd8_lvcmos33
      confirmed: true
    stimulus:
      kind: clock
      frequency_hz: 100000000.0
      periods: 2
      delay_s: 1.0e-10
    limits:
      overshoot_v: 1.0
      delay_max_s: 1.0e-09
      z0_min_ohm: 45.0
      z0_max_ohm: 55.0
```

The IBIS example names its models instead (`si-ibis.coppernicus.yml`):

```yaml
si:
  models:
  - name: SYNTHETIC_IO33
    ibis:
      library: synthetic_io33.ibs
      sha256: 4c34dc1f64e9cc21f530ca01837fa35c1665a431293b2497e674895ea421cfd7
    component: SYNTHETIC_IO33
    package:
      pkg:
        library: synthetic_io33.pkg
        sha256: fc3f09a97cb31b8777738f272cf436ff90c19407a8e08cbee0805616556fe144
      model: SYN_IO33_PKG8
  channels:
  - name: CLK
    # series_parts and reference_nets as above
    driver:
      pin: U1.1
      model: SYNTHETIC_IO33
      buffer: SYN_LVC33_DRV12
      confirmed: true
    receivers:
    - pin: U2.1
      model: SYNTHETIC_IO33
      buffer: SYN_LVC33_DRV12
      confirmed: true
    stimulus:
      kind: clock
      frequency_hz: 50000000.0
      periods: 2
      delay_s: 1.0e-10
    limits:
      ringback_margin_v: 0.3
      delay_max_s: 1.0e-09
      z0_min_ohm: 45.0
      z0_max_ohm: 55.0
```

### `si:` top level

| Key | What it holds |
|---|---|
| `materials` | Overrides of the board's stackup values: `dielectrics` (each `{between: [UPPER, LOWER], epsilon_r, loss_tangent, source}`), `solder_mask` (`{epsilon_r, source}`), `copper` (`{resistivity_ohm_m, tempco_per_k, etch: {top_width_reduction_mm_per_mm}, source}`). `source` is your free text. The etch makes each track a trapezoid whose top is narrower than its base by k × the copper thickness (0, the default: rectangles). |
| `models` | IBIS models: `{name, ibis: {library, sha256}, component, package: {pkg: {library, sha256}, model}}`. `library` is a file name in your IBIS library, never a path; `package` is optional. `si ibis import` prints these entries. |
| `channels` | The lines to analyse (below). |
| `stackup_variants` | Named sets of changes for the stackup sweep: `{name, dielectrics, solder_mask, copper}` as `materials`, plus a dielectric's `thickness_mm` and the copper's `thickness_mm: {LAYER: mm}` and `etch`. Each must change something; names are unique. |
| `options` | Below. |

### A channel

| Key | What it holds |
|---|---|
| `name` | The channel's name (its files are named after it). |
| `nets` | Optional: the nets, when you list them yourself. |
| `series_parts` | `{REF: {resistance_ohm \| inductance_h, from_value, confirmed}}`. 0 Ω joins the pads. A series capacitor is refused in 0.6. |
| `shunt_parts` | `{REF: {resistance_ohm \| capacitance_f \| inductance_h, from_value, confirmed, rail_v}}`. A shunt part to a confirmed reference net goes to 0 V; to any other net it needs `rail_v`, the voltage of that net. |
| `reference_nets` | `{LAYER: [{net, confirmed}]}`: the planes the line refers to, per copper layer. |
| `driver` | `{pin: REF.PIN, model, buffer, corners, confirmed}` for IBIS, or `{pin, simple: {r_out_ohm, v_high_v, v_low_v, edge_10_90_s, c_comp_f}, confirmed}`. `corners` is a subset of `typ`, `min`, `max` (default all three, D9). |
| `receivers` | A list of `{pin, model, buffer, confirmed}` or `{pin, simple: {c_in_f}, confirmed}`, each with optional `thresholds`: a preset (`jesd8_lvcmos33`, `jesd8_25`, `jesd8_18`, `jesd8_15`, `jesd8_12`, `cmos5`) or `{vinl_v, vinh_v}`. Thresholds you give replace an IBIS model's Vinh/Vinl, with a note. |
| `observe` | Extra pins to measure and plot (`REF.PIN`), never judged. |
| `stimulus` | `kind` and that kind's keys (below). |
| `limits` | `overshoot_v`, `undershoot_v`, `ringback_margin_v`, `settling_band_v`, `settling_time_s`, `delay_max_s`, `delay_min_s`, `rise_time_max_s`, `fall_time_max_s` (waveforms, judged by `si solve`), and `z0_min_ohm`, `z0_max_ohm` (sections, judged by `si extract` and `si solve`). All ≥ 0; the band and the three times > 0; `delay_min_s` ≤ `delay_max_s`. |
| `sweep` | `corners`, `series_r_ohm: {REF: [ohm, ...]}`, `buffers: [model names]`, `c_load_f: [F, ...]`. |

Simplified driver: a linear source ramping from `v_low_v` (default 0) to `v_high_v` behind
`r_out_ohm` (one resistance for both edges), with the 10-90 % edge `edge_10_90_s` (the 0-100 % ramp
is that / 0.8) and an optional `c_comp_f` from the pad to ground (default 0). Simplified receiver: a
capacitor `c_in_f` from the pad to ground, no clamps. The asymmetric pull-up and pull-down and the
clamps are what an IBIS model is for.

### Stimulus kinds

| `kind` | Keys (`*` required) | Default stop |
|---|---|---|
| `step` | `delay_s`, `stop_s*` | — |
| `pulse` | `delay_s`, `width_s*`, `stop_s` | one width after the falling edge |
| `clock` | `frequency_hz*`, `duty` (0.5), `periods*`, `delay_s`, `stop_s` | one period after the last edge |
| `sequence` | `bits*` (a quoted string of 0 and 1), `ui_s*`, `delay_s`, `stop_s` | one UI after the last edge, or the end of the last bit if later |
| `pwl` | `times_s*`, `values_fraction*` (0 to 1 of the swing), `stop_s*` | — |
| `prbs` | `order*` (7, 9 or 15), `seed` (1), `bits*` (a count), `ui_s*`, `delay_s`, `stop_s` | as `sequence` |

The levels are fractions of the driver's swing; the edge comes from the driver (a simplified
driver's `edge_10_90_s`, an IBIS driver's [Ramp] or waveforms). Two edges closer than one ramp, an
ideal step and a sequence without a transition are refused. The transient runs to the later of
`stop_s` and the last edge's ramp end plus a settling allowance of 10 round trips of the channel's
total line delay, at least 10 ramps (`service.si.SETTLE_ROUND_TRIPS`); a shorter `stop_s` is
extended, with a warning. The PRBS9 and PRBS15 registers, the PRBS15 inversion included, are
verified against ITU-T O.150 §5.1 and §5.3; PRBS7 has no O.150 clause and stays UNVERIFIED (see
[Validation](#validation)).

### Options

| Key | Default | What it does |
|---|---|---|
| `extraction_error_pct` | 0.5 | The extraction's error target per section (spec A3: an order below the usual ±10 % controlled-impedance tolerance). |
| `waveform_error_pct_of_swing` | 1.0 | The time step's error target, in % of the swing (spec A3), and the threshold of the unmodelled-loss warning (plan Q10). |
| `window_mm` | per layer | The window around the channel's copper for its sections; default 30 × the nearest dielectric height of each section's layer. |
| `max_window_factor` | 4 | The coupling window's cap, as a multiple of the starting window, at least 1 ([below](#the-coupling-window-and-its-cap)). |
| `copper_temp_c` | the project's `settings.copper_temp_c` | The copper temperature for its resistivity. |
| `timestep_factor` | 1 | Multiplies the start step; at most 1 (you can only tighten it). |

<!-- TODO(sectmerge): `si.options.merge_tolerance_pct` (section merge: adjacent sections whose Z0 and delay agree within it are extracted once per group; default 0.1 %, the document reports the value and the band; at or below the relevance-distance tolerance plus the noise floor nothing merges; above 0.5 % a warning) is being built in parallel. Not in 7e26ddf. -->

`settings.copper_thickness_mm` (the PI what-if) is not applied to SI; a warning says so. A
thickness what-if for SI is a stackup variant.

## Measurements and verdicts (D8)

Every probe is measured per edge, in its own window: from the edge's arrival at that probe (the
stimulus' edge time plus the built circuit's shortest line delay to the probe) to the next edge's.

| Measurement | Definition |
|---|---|
| levels reached | the highest and lowest sample in the window |
| overshoot, undershoot | volts above the driver's high level, below its low level |
| rise, fall | first crossing of 10 % to first crossing of 90 % of the swing (or two given levels) |
| settling time | from the edge's start to the last entry into the settling band (`settling_band_v`, else 5 % of the swing, a measurement convention, `measure.DEFAULT_BAND_FRACTION`) |
| threshold crossings | every crossing of VIH and VIL, with its direction; several crossings are flagged |
| ringback | after the first peak that follows the first VIH crossing (rising; mirrored when falling), and its margin to the threshold |
| noise margin | settled level minus VIH (rising), VIL minus settled level (falling) |
| delay | pad to pad: from the driver pad's 50 % crossing to the receiver pad's 50 % crossing, and to its first and last threshold crossing (no IBIS test-load compensation) |

**What judges what.** A verdict exists only with a source, and every judged item names it:

| Source | Judges |
|---|---|
| The receiver's IBIS model: Vinh/Vinl ([Model Spec] or [Model]) | levels reached, threshold crossings, noise margins |
| The receiver's IBIS [Model Spec] S_overshoot and D_overshoot | the pad's highest and lowest voltage (IBIS 4.2 rules: beyond D_overshoot fails; between S and D the D_overshoot_time window applies) |
| A JESD8 preset you chose for the receiver (`thresholds:`) | the same items as Vinh/Vinl |
| Your own thresholds (`thresholds: {vinl_v, vinh_v}`) | the same items, replacing the model's Vinh/Vinl |
| Your `limits` | overshoot and undershoot beyond the driver's levels, ringback margin, settling time, delay, rise and fall time; `z0_min_ohm` / `z0_max_ohm` the sections' Z0 |

- An IBIS model without Vinh/Vinl gives no thresholds. The IBIS default of 0.8 / 2.0 V is not
  manufacturer data and is never used.
- An item without a source is **not judged**. When it has a value it is ranked (listed in the
  measurements), never failed.
- An edge that has not arrived at the probe inside its window is never pass or fail: every item on
  it is not judged, with the hint to lengthen the window.
- A pass that needs a settled edge (threshold crossings, noise margin, ringback, settling time) is
  not judged until the edge has settled. A fail already seen stays a fail. Levels not reached fail
  only when the edge has settled and even the settled level plus the band cannot reach the
  threshold; otherwise they are not judged.
- Only the receivers are judged. The driver's pad and the `observe` pins are measured and shown.
- A channel fails when one item fails (a Z0 section or a waveform item of any corner); else it is
  not judged when its `not_judged` list holds an entry (a limit or threshold held back, or an item
  with nothing measured, as above); else it passes when one item passed; else nothing was judged.
- Z0: each section's Z0 with its estimated error, the band Z0 × (1 ± estimate), against
  `z0_min_ohm` / `z0_max_ohm`: inside passes, outside fails, across a limit not judged. A section
  without a reliable estimate, or blocked (no reference, coupling not checked), is not judged with
  the reason. Stretches under 0.1 mm, or flagged electrically short by the extractor, are listed
  and never judged.

The JESD8 preset values are read from KiPI's logic-level table; their citation is labelled
UNVERIFIED in every result.

## Accuracy

Every number comes with an estimate of its numerical error. An accuracy shortfall is reported and
warned about, **never a fail**.

### Extraction

Each section's cross-section is solved on three mesh levels (h, 2h, 4h) and extrapolated
(Richardson), and the box around it is enlarged to estimate its truncation; the two make the
section's error estimate, compared with `extraction_error_pct` (0.5 % by default, spec A3). The
estimate is the extraction's own, not a guaranteed bound: on 9 LordOfTheOhms cuts its reliable
estimates were at least 0.648 × the true error (Task 0.3b, `engine/si/xsection_accuracy.py`), so
the true error of a reliable result has been up to 1/0.648 ≈ 1.54 × its estimate (both figures
from that module). An estimate that is
not reliable is shown as "no reliable estimate", never as a bare number. A non-uniform section is
split while its Z0 or delay varies by more than half the target along it.

The `si extract` text gives, per channel, the share of the channel's length within the target.

<!-- TODO(sectmerge): section merge (one coarse solve per distinct cut, adjacent sections whose Z0 and delay agree within si.options.merge_tolerance_pct extracted once per group, the merged counts and the tolerance reported), the relevance distance d_rel (copper beyond it makes no section events; far copper of other nets held at 0 V), and, if the matrix-wide estimate stays above target, a line-scoped error estimate: describe here, with their stated bounds, once merged. Not in 7e26ddf. -->

### The coupling window and its cap

Each section starts at its layer's default window (30 × the nearest dielectric height, or
`window_mm`) and the window is doubled while copper is cut by its edge, reference copper reaches a
side wall only in the doubled cut, or a neighbour beyond it couples at or above Kb = 1e-3 (spec A9:
crosstalk below 0.1 % of the swing). The doubling stops at the cap, `si.options.max_window_factor`
× the starting window (default 4). The cap is a run-time bound, not a physical one: each doubling
walks the whole path at a wider window. A section that reaches the cap stops there; the coupling of
copper beyond it is not checked, and one warning per channel says how many sections reached it, the
window reached per layer, and that raising `max_window_factor` checks it. It is never a fail.

### Time step

The start step is h0 = min(t_r / 20, the shortest line delay) × `timestep_factor` (rule B of the
G0 decision), t_r the shortest declared 0-100 % edge of the channel. The run at h and the run at
h/2 are compared at every common sample of every probe, and h is halved until the difference,
plus a bound on the lines' interpolation, is within `waveform_error_pct_of_swing` of the swing
(1 % by default, spec A3: an order below LVCMOS33 noise margins of about 12-20 % of the swing).
When every line delay is a multiple of h, a third run at a non-commensurate step guards against h
and h/2 agreeing while both are wrong. A sustained alternation above a tenth of the target costs
one more halving, then a warning. Each corner reports `timestep_err_v` and its % of the swing; a
later corner or sweep run reuses the accepted step (rule D) and carries the first corner's
estimate, or its own line-interpolation bound when larger. A run that would exceed its budget stops with "waveform error target not reached",
never a silent accept.

### Losses the transient does not model

The transient's lines are lossless plus their DC resistance (D5 revised: no shunt G, which would be
a DC leak FR-4 does not have). What that leaves out is estimated per section at the stimulus knee
f_k = 0.35 / t_10_90:

- **conductor loss above DC** by the perturbation method on the extraction's own field solve
  (surface current from the boundary charges; the line and its return copper);
- **dielectric loss** from each layer's loss tangent.

The share of the edge amplitude lost and not modelled, A_u, is compared at the upper end of its
error with `waveform_error_pct_of_swing`; above it, a warning says the results are optimistic. It
never changes a verdict. When a section's conductor loss cannot be estimated, or its estimate is
not reliable, the warning is given whatever A_u ("never quiet").

The conductor estimate's value and error follow an **order-free rule**: the mesh levels are
extrapolated with the order of the sharpest copper corner (1/3 for a rectangle, the low end of the
possible range, so the largest correction); the error is that correction plus the largest change
between levels (mesh noise); it is reliable when the three levels differ, the extrapolations at
both ends of the order range agree within 10 %, the field region refines and the box changes decay.
The order measured from the levels is reported (`observed_order`), never used: on the example's
line cut, a 0.3 % change of the mesh size field, or the cut's mirror image, moved it between 0.03 and
6.2, or made the levels non-monotone (the measurement recorded in `engine/si/loss.py`); the mesh
noise now moves the value and the error, not the verdict.

Not modelled, declared: copper roughness (the estimate is optimistic there), the spectrum beyond
f_k, the frequency dependence of εr and tanδ, the return path's DC resistance.

### Material defaults

A value the board does not give is a cited default, named in the assumptions with its layer, and
its effect is measured: the section is extracted again at both ends of the value's typical range,
and `si extract` prints "assumed X = v (default): Z0 −a/+b % over lo-hi" with the delay range
(D6). Defaults that several layers share are varied together, as one assumption. Not a worst case:
several defaults varied together can add up. The defaults (`engine/si/stackup.py`): FR-4 εr 3.95
(range 3.8-4.6) and loss tangent 0.0161 (0.012-0.025), solder mask εr 4.3 (3.5-4.6), copper
resistivity 1.7241e-8 Ω·m (1.68e-8 to 2.0e-8) and its temperature coefficient 0.00393 /K
(0.0038-0.0040). Every citation is labelled UNVERIFIED, and the range ends are engineering
judgement. A solder mask with a thickness but no εr takes the default; one with no thickness is not
modelled (a warning). The loss tangent and the copper values move no Z0: their range is reported
on the loss estimate and R_dc.

## The IBIS library and privacy

Vendor IBIS files often carry a confidentiality notice. Coppernicus keeps them out of your board
repositories (D12, D15):

- **Import copies the file into your IBIS library**, a folder of your own outside every project
  and repository, filed as `<library>/<sha256>/<file name>`. A `.ibs` brings the `.pkg` its
  [Package Model] names when that `.pkg` sits next to it. The file is parsed first: one that does
  not parse is refused and nothing is written. Re-importing the same bytes changes nothing.
- **A project names a model by its file name in the library and the file's sha256**, never by a
  path. Moving or deleting the original never breaks a project.
- **Nothing is re-resolved.** A model missing from the library, held only with another sha256, or
  changed since it was imported is an error whose hint says to import it. Projects load without the
  library (a PI user, a CI runner): the library is checked when SI uses the model.
- `si ibis list` marks a file whose bytes no longer match its sha256 (`intact: false`); projects
  that use it are refused until it is imported again.
- `si ibis inspect` lists every keyword of a file as used or ignored, with the reason, so nothing
  is dropped silently. A line that starts with `[` but is not a keyword line (no `]` on the line, or
  a name over 80 characters) is listed as ignored, category `malformed`, with its line numbers, and
  warned about.

Never commit a vendor file or anything read from it. The examples and the tests use synthetic IBIS
files written for the purpose (`examples/si/synthetic_io33.ibs`, `tests/data/ibis`).

### Where the library is

The first of these that is set:

1. the environment variable `COPPERNICUS_IBIS_LIBRARY` (tests and CI runners; it wins over the
   setting);
2. your setting, saved by `coppernicus si ibis library --set FOLDER` (a relative folder is made
   absolute) and removed by `--reset`. It lives in Coppernicus's per-user `settings.json` (in
   `Application Support/Coppernicus` on macOS, `%APPDATA%\Coppernicus` on Windows,
   `$XDG_CONFIG_HOME/coppernicus` on Linux; in `COPPERNICUS_SETTINGS_DIR` when that is set), a plain
   JSON file the command line and the MCP server read;
3. the default, `Coppernicus/IBIS` in your Documents folder (D17): `~/Documents` on macOS; the
   Documents known folder on Windows (a redirected or cloud-synced Documents is followed); the XDG
   documents folder on Linux, `~/Documents` when none is set.

`coppernicus si ibis library` (or `si ibis list --library`) prints the folder and where it comes
from. Reading creates nothing: the folder is made on the first import (or the first solve that
needs it), and every result says where it is. The MCP server has no tool that changes the folder.

A library folder is refused when a project file (`*.coppernicus.yml`) is in it or in a folder
above it, or when it lies inside the analysed project's folder or that project's Git repository;
inside another Git repository it is used with a warning. File names
follow the Windows rules on every OS, so a library can move between machines.

## The SPICE export

`coppernicus si export PROJECT --spice channel.cir` (MCP `si_export_spice`) solves the channel as
`si solve` does, then writes its built circuit as a plain ngspice netlist at the corner's accepted
step (`--corner`: `nominal` for simplified models; `typ`, `min` or `max` with IBIS, `typ` by
default). A channel whose IBIS file is not in your library is an error here (exit 2, with the
`coppernicus si ibis import` hint), not a channel left not judged as in `si solve` and `si sweep`
(exit 3): without the model there is no netlist to write. The header names
the Coppernicus version, the channel and the assumptions, and the probes' netlist vectors are
printed and returned (for example `v(n1_u3_1)`). The netlist holds only element lines, `.tran`,
`.options` and `.end`: never `.control`, shell commands or `.include`. Coppernicus never runs it;
run it in your own simulator, for example `ngspice -b -r channel.raw channel.cir` (batch mode keeps
the vectors only with `-r`). The lines are ngspice's lossless `T` lines with their DC resistance as
separate resistors, coupled lines as modes with controlled sources, the IBIS tables as behavioural
sources; the project's ngspice test runs these netlists against the native engine
([Validation](#validation)).

## The HTML report

`si solve --html` writes one offline page per run (`<project>_si_report.html` in `--out` by
default): the verdict, the waveforms, the Z0 profile and the sections that decide its verdict, each
corner's accuracy, the measurements and delays, every verdict with its source, the unmodelled-loss
estimate, the assumptions and the warnings. `si sweep --html` writes the sweep's page
(`<project>_<channel>_si_sweep_report.html`): the items that decide it, the comparison table, an
overlay per kind and each run's own results. See [HTML report](html-report.md#the-signal-integrity-pages).

## Known limits of 0.6

Beyond the non-goals [above](#what-060-does-and-does-not):

- **The skin estimate's box check is noisy near its threshold.** Whether the conductor estimate's
  box changes "decay" is judged against a ratio of 0.5, and the box changes are of the size of the
  mesh noise. On cuts whose ratio sits near 0.5, a small mesh change can flip the estimate between
  reliable and not reliable. The direction is not known, but an unreliable estimate always warns.
  A fix is planned for 0.6.x.
- **The central skin value is biased low on noisy cuts.** The order-free extrapolation multiplies
  the difference between the two finest levels by 1/(2^(1/3) − 1) ≈ 3.85 at a rectangle's corner
  order, noise included, so on a noisy cut the central conductor loss can sit a few percent below
  the value of a much finer mesh, inside its stated error. The warning uses the upper end of the
  error, so it is not weakened.
- **The coupling window stops at its cap** (`max_window_factor`, default 4): copper beyond it is not
  checked, with a warning ([above](#the-coupling-window-and-its-cap)).
- **Closed-form discontinuities have validity ranges.** A pad whose radius is under 3 × its
  height above the reference, for example, is outside the range of its capacitance formula: the
  result carries a warning with the formula's known error at that ratio.
- **The IBIS package is the diagonal** of a [Define Package Model] matrix (warning), and an IBIS
  file's default [Package] may describe another package than your part's (warning naming the pins).
- **Real boards can be slow to extract.** Dense copper multiplies the cross-sections and the
  conductors in each; the estimate printed before the extraction is a measured figure, not a
  bound.

<!-- TODO(sectmerge): once the section merge, d_rel and the quick mode are merged, restate the real-board cost limit above with their stated bounds. -->

## Validation

Software verification, not lab measurement: no lab measurement is a 1.0 criterion (D14). The
references are independent of the code they check (spec A6):

- **Extraction:** exact and closed-form cross-sections (Cohn stripline, coax, parallel plate, the
  homogeneous-medium identity L·C = μεI), Hammerstad-Jensen and Kirschning-Jansen microstrip, the
  LordOfTheOhms numbers and its finite-difference reference ported to Python, mesh and domain
  convergence (`tests/test_si_xsection_*.py`, `tests/si_refs/`).
- **Transient:** lattice diagrams (matched, open, short, series and parallel terminations),
  RC and LC loads, branched nets, time step convergence; the exported netlist run in ngspice at the
  native step, compared at every native sample within 1 % of the swing
  (`tests/test_si_ngspice_oracle.py`; the test skips where ngspice is not installed, and the
  project's ubuntu CI job installs it).
- **IBIS:** each V-T waveform of the synthetic files reproduced into its own fixture, I-V tables,
  corner ordering, clamps, package (`tests/test_si_ibis_*.py`).

The validation table below is generated from the gate tests and the
[independent cross-checks](#independent-cross-checks) by `tools/si_validation_table.py` (each gate
test records its row; synthetic cases and public references only). One row per gate and case:

- **Result:** the number the gate's assertion checks, with its unit, or whether the gate held
  when it has nothing to measure (a refusal, an exact equality).
- **Acceptance:** the limit the assertion checks it against, and where the limit comes from. Its
  **class** says how the number was set: a spec criterion (spec A3's 0.5 % for the extraction and
  1 % of the swing for the transient, and the plans' approved gate numbers for a comparison with an
  independent reference), measured in M0-M1 (a number an M0 or M1 gate fixed that a later gate
  carries), analytic (a bound derived for the case, or 1e-9 for an identity that holds to rounding:
  the same circuit, a property of the method) or recorded (no stated accuracy, not asserted).
- **Source:** a gate test, or a cross-check row: live (run again), recorded (its tool was removed
  after the run) or static (no check to run).
- **Status:** pass or fail (the test's own outcome), skipped (the tool it needs is absent), or a
  cross-check's verdict: deviation recorded (a reference without a stated accuracy, compared with
  a second reference), UNVERIFIED, no feasible cross-check in 0.6, or gated elsewhere.

The table is regenerated at each release and compared with the committed one by value, each number
within its row's own limit (`tools/si_validation_table.py --check`).

<!-- BEGIN si-validation-table (generated by tools/si_validation_table.py: do not edit by hand) -->

78 rows: 50 pass, 16 fail, 6 deviation recorded, 2 UNVERIFIED, 2 gated elsewhere, 2 no feasible cross-check in 0.6.

| Id | Reference | Result | Acceptance | Class | Source | Status |
|---|---|---|---|---|---|---|
| 2.3-prbs-period PRBS15 inverted | maximal-length LFSR: period 2^n - 1, 2^(n-1) ones (inverted: 2^(n-1) - 1) per period (`test_si_stimulus.py`) | holds | exact | analytic | gate test | pass |
| 2.3-prbs-period PRBS15 non-inverted | maximal-length LFSR: period 2^n - 1, 2^(n-1) ones (inverted: 2^(n-1) - 1) per period (`test_si_stimulus.py`) | holds | exact | analytic | gate test | pass |
| 2.3-prbs-period PRBS7 inverted | maximal-length LFSR: period 2^n - 1, 2^(n-1) ones (inverted: 2^(n-1) - 1) per period (`test_si_stimulus.py`) | holds | exact | analytic | gate test | pass |
| 2.3-prbs-period PRBS7 non-inverted | maximal-length LFSR: period 2^n - 1, 2^(n-1) ones (inverted: 2^(n-1) - 1) per period (`test_si_stimulus.py`) | holds | exact | analytic | gate test | pass |
| 2.3-prbs-period PRBS9 inverted | maximal-length LFSR: period 2^n - 1, 2^(n-1) ones (inverted: 2^(n-1) - 1) per period (`test_si_stimulus.py`) | holds | exact | analytic | gate test | pass |
| 2.3-prbs-period PRBS9 non-inverted | maximal-length LFSR: period 2^n - 1, 2^(n-1) ones (inverted: 2^(n-1) - 1) per period (`test_si_stimulus.py`) | holds | exact | analytic | gate test | pass |
| 2.3-prbs-seed PRBS15 | maximal-length LFSR: another seed is a cyclic shift of the same sequence (`test_si_stimulus.py`) | holds | exact | analytic | gate test | pass |
| 2.3-prbs-seed PRBS7 | maximal-length LFSR: another seed is a cyclic shift of the same sequence (`test_si_stimulus.py`) | holds | exact | analytic | gate test | pass |
| 2.3-prbs-seed PRBS9 | maximal-length LFSR: another seed is a cyclic shift of the same sequence (`test_si_stimulus.py`) | holds | exact | analytic | gate test | pass |
| 2.3-edge-times PRBS9 500 bits | edge times = delay + k x UI (`test_si_stimulus.py`) | 0 relative | ≤ 1e-09 relative: exact by construction (global constraint 9) | analytic | gate test | pass |
| 2.3-edge-times sequence | edge times = delay + k x UI (`test_si_stimulus.py`) | 0 relative | ≤ 1e-09 relative: exact by construction (global constraint 9) | analytic | gate test | pass |
| 2.3-pwl-10-90 step, clock, sequence | the Pwl crosses 10 % and 90 % of the swing edge_10_90_s apart (`test_si_stimulus.py`) | 3.88e-16 relative | ≤ 1e-09 relative: exact by construction (global constraint 9) | analytic | gate test | pass |
| 2.3-clock-duty duty 0.3, 50 % crossings | clock high time = duty x period (`test_si_stimulus.py`) | 1.38e-16 relative | ≤ 1e-09 relative: exact by construction (global constraint 9) | analytic | gate test | pass |
| 2.4-open-load clock, c_comp 0 | open load, c_comp 0: the pad waveform is the stimulus Pwl (`test_si_simple.py`) | 6.66e-16 V | ≤ 3.1e-09 V: 1e-9 of the swing (exact by construction) | analytic | gate test | pass |
| 2.4-matched-plateau Z0 50 ohm, r_out 17 ohm | lattice identity: incident plateau = swing x Z0 / (Z0 + r_out) (`test_si_simple.py`) | 0 V | ≤ 2.46e-09 V: 1e-9 relative (lattice identity) | analytic | gate test | pass |
| 2.4-ramp-rc c_comp 10 pF | analytic ramp response of r_out and C_comp, at the accepted step (`test_si_simple.py`) | 0.000253 V | ≤ 0.033 V: 1 % of the swing (spec A3) | spec criterion | gate test | pass |
| 2.4-ramp-rc c_comp 2 pF | analytic ramp response of r_out and C_comp, at the accepted step (`test_si_simple.py`) | 0.00127 V | ≤ 0.033 V: 1 % of the swing (spec A3) | spec criterion | gate test | pass |
| 2.4-presets cmos5 | KiPI LOGIC_LEVELS entries (citation UNVERIFIED) (`test_si_simple.py`) | holds | exact | analytic | gate test | pass |
| 2.4-presets jesd8_12 | KiPI LOGIC_LEVELS entries (citation UNVERIFIED) (`test_si_simple.py`) | holds | exact | analytic | gate test | pass |
| 2.4-presets jesd8_15 | KiPI LOGIC_LEVELS entries (citation UNVERIFIED) (`test_si_simple.py`) | holds | exact | analytic | gate test | pass |
| 2.4-presets jesd8_18 | KiPI LOGIC_LEVELS entries (citation UNVERIFIED) (`test_si_simple.py`) | holds | exact | analytic | gate test | pass |
| 2.4-presets jesd8_25 | KiPI LOGIC_LEVELS entries (citation UNVERIFIED) (`test_si_simple.py`) | holds | exact | analytic | gate test | pass |
| 2.4-presets jesd8_lvcmos33 | KiPI LOGIC_LEVELS entries (citation UNVERIFIED) (`test_si_simple.py`) | holds | exact | analytic | gate test | pass |
| 2.5-crossing h 20 ps | closed-form waveforms (tanh edge, sine) sampled at h (`test_si_measure.py`) | 5e-13 s | ≤ 5.01e-13 s: (h^2/8) max\|v''\| / \|v'\| (the linear-interpolation remainder over the slope) | analytic | gate test | pass |
| 2.5-crossing h 5 ps | closed-form waveforms (tanh edge, sine) sampled at h (`test_si_measure.py`) | 1.6e-15 s | ≤ 1.65e-15 s: (h^2/8) max\|v''\| / \|v'\| (the linear-interpolation remainder over the slope) | analytic | gate test | pass |
| 2.5-peak h 10 ps | closed-form Gaussian pulse sampled at h (`test_si_measure.py`) | 0.00277 V | ≤ 0.00332 V: max\|v''\| h^2 / 8 (nearest sample within h/2 of the peak) | analytic | gate test | pass |
| 2.5-peak h 3 ps | closed-form Gaussian pulse sampled at h (`test_si_measure.py`) | 0.000272 V | ≤ 0.000299 V: max\|v''\| h^2 / 8 (nearest sample within h/2 of the peak) | analytic | gate test | pass |
| 2.5-rc-rise h RC/160 | RC step (lattice.rc_step_v): 10-90 % rise = RC ln 9 (`test_si_measure.py`) | 1.18e-15 s | ≤ 2.45e-15 s: the crossing bound | analytic | gate test | pass |
| 2.5-rc-rise h RC/40 | RC step (lattice.rc_step_v): 10-90 % rise = RC ln 9 (`test_si_measure.py`) | 1.18e-14 s | ≤ 3.92e-14 s: the crossing bound | analytic | gate test | pass |
| 2.5-rc-settling band 0.033 V | RC step: settling into the band b = RC ln(swing / b) (`test_si_measure.py`) | 1.37e-15 s | ≤ 2.45e-15 s: the crossing bound | analytic | gate test | pass |
| 2.5-rc-settling band 0.165 V | RC step: settling into the band b = RC ln(swing / b) (`test_si_measure.py`) | 2.11e-15 s | ≤ 2.45e-15 s: the crossing bound | analytic | gate test | pass |
| 2.5-rlc-overshoot zeta 0.1 | series RLC step (lattice.series_rlc_step): overshoot = exp(-zeta pi / sqrt(1 - zeta^2)) (`test_si_measure.py`) | 5.63e-05 V | ≤ 0.000126 V: the peak bound max\|v''\| h^2 / 8 | analytic | gate test | pass |
| 2.5-rlc-overshoot zeta 0.3 | series RLC step (lattice.series_rlc_step): overshoot = exp(-zeta pi / sqrt(1 - zeta^2)) (`test_si_measure.py`) | 1.5e-08 V | ≤ 6.51e-05 V: the peak bound max\|v''\| h^2 / 8 | analytic | gate test | pass |
| 2.5-rlc-overshoot zeta 0.5 | series RLC step (lattice.series_rlc_step): overshoot = exp(-zeta pi / sqrt(1 - zeta^2)) (`test_si_measure.py`) | 2.08e-07 V | ≤ 2.89e-05 V: the peak bound max\|v''\| h^2 / 8 | analytic | gate test | pass |
| 2.5-rlc-overshoot zeta 0.7 | series RLC step (lattice.series_rlc_step): overshoot = exp(-zeta pi / sqrt(1 - zeta^2)) (`test_si_measure.py`) | 3.47e-07 V | ≤ 8.28e-06 V: the peak bound max\|v''\| h^2 / 8 | analytic | gate test | pass |
| 2.5-delay 50 % crossings | matched lossless line (lattice.line_voltage_v): pad-to-pad delay = line delay (`test_si_measure.py`) | 2.07e-16 relative | ≤ 1e-09 relative: exact by construction (global constraint 9) | analytic | gate test | pass |
| X1a si-ibis CLK typ | ngspice-47, the exported netlist (same IR), max step h = 1.323e-11 s | 0.0483 % of the swing (3.3 V), worst probe and sample | <= 1 % of the swing (spec A3, 0.5 precedent; fixed before the run) | spec criterion | 6.7 live | pass |
| X1a si-ibis CLK min | ngspice-47, the exported netlist (same IR), max step h = 1.323e-11 s | 0.0143 % of the swing (3.135 V), worst probe and sample | <= 1 % of the swing (spec A3, 0.5 precedent; fixed before the run) | spec criterion | 6.7 live | pass |
| X1a si-ibis CLK max | ngspice-47, the exported netlist (same IR), max step h = 1.323e-11 s | 0.1599 % of the swing (3.465 V), worst probe and sample | <= 1 % of the swing (spec A3, 0.5 precedent; fixed before the run) | spec criterion | 6.7 live | pass |
| X1a si-tight CLK nominal | ngspice-47, the exported netlist (same IR), max step h = 6.25e-12 s | 0.3070 % of the swing (3.3 V), worst probe and sample | <= 1 % of the swing (spec A3, 0.5 precedent; fixed before the run) | spec criterion | 6.7 live | pass |
| X1b si-line LINE nominal | ngspice-47, LTRA distributed RLC lines (1) in place of the builder's lossy lines, the rest of the exported netlist unchanged | 0.1860 % of the swing (3.3 V), worst probe and sample | <= 1 % of the swing + subsection bound 1.62e-05 % (Task 2.1; fixed before the run) | spec criterion | 6.7 live | pass |
| X1c si-relaxed CLK nominal | ngspice-47, TXL single lossy lines (2) in place of the builder's lossy lines, the rest of the exported netlist unchanged | 0.3841 % of the swing (3.3 V), worst probe and sample | <= 1 % of the swing + subsection bound 1.2e-05 % (as X1b; fixed before the run) | spec criterion | 6.7 live | pass |
| X1c si-line LINE nominal | ngspice-47, TXL single lossy lines (1) in place of the builder's lossy lines, the rest of the exported netlist unchanged | 0.4502 % of the swing (3.3 V), worst probe and sample | <= 1 % of the swing + subsection bound 1.62e-05 % (as X1b; fixed before the run) | spec criterion | 6.7 live | pass |
| X1c si-ibis CLK typ | ngspice-47, TXL single lossy lines (2) in place of the builder's lossy lines, the rest of the exported netlist unchanged | 2404.7971 % of the swing (3.3 V), worst probe and sample | <= 1 % of the swing + subsection bound 1.2e-05 % (as X1b; fixed before the run) | spec criterion | 6.7 live | fail |
| X1c si-ibis CLK min | ngspice-47, TXL single lossy lines (2) in place of the builder's lossy lines, the rest of the exported netlist unchanged | 951.6119 % of the swing (3.135 V), worst probe and sample | <= 1 % of the swing + subsection bound 1.2e-05 % (as X1b; fixed before the run) | spec criterion | 6.7 live | fail |
| X1c si-ibis CLK max | ngspice-47, TXL single lossy lines (2) in place of the builder's lossy lines, the rest of the exported netlist unchanged | 26042.6605 % of the swing (3.465 V), worst probe and sample | <= 1 % of the swing + subsection bound 1.2e-05 % (as X1b; fixed before the run) | spec criterion | 6.7 live | fail |
| X2b microstrip w0.3 h0.2 t0.035 er4.5 Z0 | KiPI 1.0.1 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.005 (h/2 of its default 0.01) | ours 54.0031 vs KiPI 53.605: 0.743 % | <= 0.530 % = min(KiPI test tolerance, our discretisation estimate 0.108 % (x2 for C, eps_eff) + KiPI h vs h/2 0.422 %); fixed before the run | analytic | 6.7 live | fail |
| X2b microstrip w0.3 h0.2 t0.035 er4.5 eps_eff | KiPI 1.0.1 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.005 (h/2 of its default 0.01) | ours 3.19236 vs KiPI 3.19774: 0.168 % | <= 0.420 % = min(KiPI test tolerance, our discretisation estimate 0.108 % (x2 for C, eps_eff) + KiPI h vs h/2 0.204 %); fixed before the run | analytic | 6.7 live | pass |
| X2b microstrip w0.3 h0.2 t0.035 er4.5 C11 | KiPI 1.0.1 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.005 (h/2 of its default 0.01) | ours 1.10361e-10 vs KiPI 1.11275e-10: 0.821 % | <= 0.742 % = min(KiPI test tolerance, our discretisation estimate 0.108 % (x2 for C, eps_eff) + KiPI h vs h/2 0.526 %); fixed before the run | analytic | 6.7 live | fail |
| X2b microstrip w0.3 h0.2 t0.035 er4.5 C0_11 | KiPI 1.0.1 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.005 (h/2 of its default 0.01) | ours 3.45704e-11 vs KiPI 3.47979e-11: 0.654 % | <= 0.538 % = min(KiPI test tolerance, our discretisation estimate 0.108 % (x2 for C, eps_eff) + KiPI h vs h/2 0.322 %); fixed before the run | analytic | 6.7 live | fail |
| X2b stripline w0.2 b0.4 t0.035 er4.2 Z0 | KiPI 1.0.1 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours 41.3433 vs KiPI 41.0853: 0.628 % | <= 0.368 % = min(KiPI test tolerance, our discretisation estimate 0.089 % (x2 for C, eps_eff) + KiPI h vs h/2 0.279 %); fixed before the run | analytic | 6.7 live | fail |
| X2b stripline w0.2 b0.4 t0.035 er4.2 eps_eff | KiPI 1.0.1 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours 4.2 vs KiPI 4.2: 0.000 % | <= 0.178 % = min(KiPI test tolerance, our discretisation estimate 0.089 % (x2 for C, eps_eff) + KiPI h vs h/2 0.000 %); fixed before the run | analytic | 6.7 live | pass |
| X2b stripline w0.2 b0.4 t0.035 er4.2 C11 | KiPI 1.0.1 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours 1.65348e-10 vs KiPI 1.66386e-10: 0.624 % | <= 0.458 % = min(KiPI test tolerance, our discretisation estimate 0.089 % (x2 for C, eps_eff) + KiPI h vs h/2 0.280 %); fixed before the run | analytic | 6.7 live | fail |
| X2b stripline w0.2 b0.4 t0.035 er4.2 C0_11 | KiPI 1.0.1 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours 3.93686e-11 vs KiPI 3.96158e-11: 0.624 % | <= 0.458 % = min(KiPI test tolerance, our discretisation estimate 0.089 % (x2 for C, eps_eff) + KiPI h vs h/2 0.280 %); fixed before the run | analytic | 6.7 live | fail |
| X2b coupled microstrip w0.2 s0.2 h0.2 t0.035 er4.5 C11 | KiPI 1.0.1 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours 9.07074e-11 vs KiPI 9.14228e-11: 0.783 % | <= 0.711 % = min(KiPI test tolerance, our discretisation estimate 0.146 % (x2 for C, eps_eff) + KiPI h vs h/2 0.419 %); fixed before the run | analytic | 6.7 live | fail |
| X2b coupled microstrip w0.2 s0.2 h0.2 t0.035 er4.5 C0_11 | KiPI 1.0.1 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours 3.08799e-11 vs KiPI 3.10768e-11: 0.634 % | <= 0.537 % = min(KiPI test tolerance, our discretisation estimate 0.146 % (x2 for C, eps_eff) + KiPI h vs h/2 0.245 %); fixed before the run | analytic | 6.7 live | fail |
| X2b coupled microstrip w0.2 s0.2 h0.2 t0.035 er4.5 C12 | KiPI 1.0.1 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours -1.06015e-11 vs KiPI -1.07923e-11: 1.768 % | <= 1.420 % = min(KiPI test tolerance, our discretisation estimate 0.146 % (x2 for C, eps_eff) + KiPI h vs h/2 1.128 %); fixed before the run | analytic | 6.7 live | fail |
| X7 PRBS9 vs O.150 section 5.1 | ITU-T O.150 (05/96) section 5.1 (read at the source); scipy.signal.max_len_seq as a second implementation | equal up to a cyclic shift for seeds [1, 2, 85, 511] (shifts [130, 131, 159, 0]); scipy taps [4] equal (shift 0), taps [5] = time reverse (shift 502); longest zero run 8, ones 256/511, non-inverted | exact (fixed before the run) | analytic | 6.7 live | pass |
| X7 PRBS15 vs O.150 section 5.3 | ITU-T O.150 (05/96) section 5.3 (read at the source); scipy.signal.max_len_seq as a second implementation | equal up to a cyclic shift for seeds [1, 2, 85, 32767] (shifts [15, 16, 105, 0]); scipy taps [1] equal (shift 0), taps [14] = time reverse (shift 32752); longest zero run 15, ones 16383/32767, inverted | exact (fixed before the run) | analytic | 6.7 live | pass |
| X7 PRBS7 sequence vs scipy | scipy.signal.max_len_seq (second implementation); no standard text (O.150 has no 127-bit clause: citation UNVERIFIED) | equal up to a cyclic shift (taps [1]: shift 7; taps [6] reversed: shift 0), ones 64/127 | exact (fixed before the run) | analytic | 6.7 live | pass |
| X3 Ku/Kd vs darter typ rising | darter 61afe09 + pybis 67bc053 (Python Ku/Kd extraction, run in a temporary venv); second reference: ibis_truth Ku_true/Kd_true | max \|K_ours - K_darter\| 1.50e-04; \|K_darter - K_true\| 1.26e-04; \|K_ours - K_true\| 2.51e-04 (full scale 1; 600 points) | deviation recorded (darter states no accuracy; coordinator 2026-12-05) | recorded | 6.7 recorded | deviation recorded |
| X3 Ku/Kd vs darter typ falling | darter 61afe09 + pybis 67bc053 (Python Ku/Kd extraction, run in a temporary venv); second reference: ibis_truth Ku_true/Kd_true | max \|K_ours - K_darter\| 1.95e-04; \|K_darter - K_true\| 1.39e-04; \|K_ours - K_true\| 2.76e-04 (full scale 1; 600 points) | deviation recorded (darter states no accuracy; coordinator 2026-12-05) | recorded | 6.7 recorded | deviation recorded |
| X3 Ku/Kd vs darter min rising | darter 61afe09 + pybis 67bc053 (Python Ku/Kd extraction, run in a temporary venv); second reference: ibis_truth Ku_true/Kd_true | max \|K_ours - K_darter\| 1.06e-04; \|K_darter - K_true\| 1.98e-04; \|K_ours - K_true\| 1.90e-04 (full scale 1; 600 points) | deviation recorded (darter states no accuracy; coordinator 2026-12-05) | recorded | 6.7 recorded | deviation recorded |
| X3 Ku/Kd vs darter min falling | darter 61afe09 + pybis 67bc053 (Python Ku/Kd extraction, run in a temporary venv); second reference: ibis_truth Ku_true/Kd_true | max \|K_ours - K_darter\| 1.04e-04; \|K_darter - K_true\| 1.40e-04; \|K_ours - K_true\| 2.19e-04 (full scale 1; 600 points) | deviation recorded (darter states no accuracy; coordinator 2026-12-05) | recorded | 6.7 recorded | deviation recorded |
| X3 Ku/Kd vs darter max rising | darter 61afe09 + pybis 67bc053 (Python Ku/Kd extraction, run in a temporary venv); second reference: ibis_truth Ku_true/Kd_true | max \|K_ours - K_darter\| 2.56e-04; \|K_darter - K_true\| 1.31e-04; \|K_ours - K_true\| 3.14e-04 (full scale 1; 600 points) | deviation recorded (darter states no accuracy; coordinator 2026-12-05) | recorded | 6.7 recorded | deviation recorded |
| X3 Ku/Kd vs darter max falling | darter 61afe09 + pybis 67bc053 (Python Ku/Kd extraction, run in a temporary venv); second reference: ibis_truth Ku_true/Kd_true | max \|K_ours - K_darter\| 3.19e-04; \|K_darter - K_true\| 1.31e-04; \|K_ours - K_true\| 3.69e-04 (full scale 1; 600 points) | deviation recorded (darter states no accuracy; coordinator 2026-12-05) | recorded | 6.7 recorded | deviation recorded |
| X2c shielded-microstrip Z0 vs atlc | atlc 4.6.1 (finite differences), pixel 0.0025 mm (and 0.005 mm: change 0.779 %), same closed box | ours 52.9442 ohm vs atlc 53.1180 ohm: 0.327 %; eps_eff ours 3.112 atlc 3.11 (+0.06 %), C ours 1.1114e-10 atlc 1.107e-10 (+0.40 %), L ours 3.1154e-07 atlc 3.124e-07 (-0.27 %) | <= 1.803 % = atlc's stated 1.7 % + our discretisation estimate 0.103 %; fixed before the run | analytic | 6.7 recorded | pass |
| X2c stripline Z0 vs atlc | atlc 4.6.1 (finite differences), pixel 0.00125 mm (and 0.0025 mm: change 0.374 %), same closed box | ours 41.3434 ohm vs atlc 41.4250 ohm: 0.197 %; eps_eff ours 4.2 atlc 4.2 (+0.00 %), C ours 1.6535e-10 atlc 1.65e-10 (+0.21 %), L ours 2.8262e-07 atlc 2.832e-07 (-0.20 %) | <= 1.088 % = atlc's stated 1 % + our discretisation estimate 0.088 %; fixed before the run | analytic | 6.7 recorded | pass |
| X1 lattice, coupled lines, IBIS driver into fixtures, example channels, lossy line, T branch | ngspice (CI oracle job) | see the rows of test_si_ngspice_oracle, test_si_export and test_si_build | 1 % of the swing (+ the subsection bound for the LTRA cases), fixed in M0/M2 | n/a | 6.7 static | gated elsewhere |
| X1b si-relaxed CLK nominal | ngspice-47, LTRA distributed RLC lines in place of the builder's lossy lines | no result: the ngspice LTRA run did not finish within the oracle's 300 s (first run 2026-12-05; investigated: time step collapse to about 1e-13 s near 18 ns on these near-lossless lines; NOCONTROL does not help); not re-run (xfail, run=False) | <= 1 % of the swing + subsection bound (fixed before the run) | n/a | 6.7 static | fail |
| X1b si-ibis CLK typ | ngspice-47, LTRA distributed RLC lines in place of the builder's lossy lines | no result: the ngspice LTRA run did not finish within the oracle's 300 s (first run 2026-12-05; investigated: time step collapse to about 1e-13 s near 18 ns on these near-lossless lines; NOCONTROL does not help); not re-run (xfail, run=False) | <= 1 % of the swing + subsection bound (fixed before the run) | n/a | 6.7 static | fail |
| X1b si-ibis CLK min | ngspice-47, LTRA distributed RLC lines in place of the builder's lossy lines | no result: the ngspice LTRA run did not finish within the oracle's 300 s (first run 2026-12-05; investigated: time step collapse to about 1e-13 s near 18 ns on these near-lossless lines; NOCONTROL does not help); not re-run (xfail, run=False) | <= 1 % of the swing + subsection bound (fixed before the run) | n/a | 6.7 static | fail |
| X1b si-ibis CLK max | ngspice-47, LTRA distributed RLC lines in place of the builder's lossy lines | no result: the ngspice LTRA run did not finish within the oracle's 300 s (first run 2026-12-05; investigated: time step collapse to about 1e-13 s near 18 ns on these near-lossless lines; NOCONTROL does not help); not re-run (xfail, run=False) | <= 1 % of the swing + subsection bound (fixed before the run) | n/a | 6.7 static | fail |
| X2a extraction vs LordOfTheOhms | LordOfTheOhms validated numbers and its FD reference (ported to tests/si_refs in M1) | see the M1 rows (test_si_refs, test_si_xsection_accuracy) | the M1 gates | n/a | 6.7 static | gated elsewhere |
| X3' IBIS driver vs KiCad KIBIS | KiCad 10.0.5 (installed, read-only) | not run: kicad-cli has no simulation command; the IBIS expansion lives in the GUI simulator | n/a | n/a | 6.7 static | no feasible cross-check in 0.6 |
| X5 via pi closed forms (J&G [7.9] L, [7.6] C) | openEMS (GPL-3.0), not installed | not run: no Homebrew core formula, the tap formula documented as broken; a source build (boost, CGAL, VTK, HDF5, fparser, CSXCAD) exceeds the 3 GB / 20 min envelope; Johnson calls [7.6] crude (within an order of magnitude) and [7.9] a gross approximation | n/a: the closed forms stay labelled with their validity limits | n/a | 6.7 static | no feasible cross-check in 0.6 |
| X6 material defaults (eps_r, tan_d of mask and laminates, copper resistivity) | the cited documents (not solver-checkable) | not read at the source in 0.6 | verified against the cited text, else UNVERIFIED | n/a | 6.7 static | UNVERIFIED |
| X7 PRBS7 x^7 + x^6 + 1 citation | ITU-T O.150 (05/96) has no 127-bit sequence (sections 5.1-5.8: 2^9-1 .. 2^31-1) | no standard text found for PRBS7; the sequence itself is checked against scipy (row X7 PRBS7) | verified against a standard's text, else UNVERIFIED | n/a | 6.7 static | UNVERIFIED |

<!-- END si-validation-table -->

**Unverified citations** (D17, plan Q6 a): these ship labelled UNVERIFIED, here and in each
result's assumptions, until they are checked at the source or cross-checked independently:

- the material defaults and their ranges (above);
- the JESD8 preset values (read from KiPI's table);
- the PRBS7 polynomial x^7 + x^6 + 1: ITU-T O.150 has no 127-bit sequence (the period and balance
  of every PRBS are checked exactly by the tests, independently of the citation). PRBS9 and PRBS15
  are verified ([below](#independent-cross-checks)), although a result's PRBS assumption line
  still reads UNVERIFIED for every order in 0.6.0;
- the closed-form discontinuity models' worked examples (Johnson and Graham), the slot
  inductance's D (the slot length, as quoted from the book, which was not consulted; see the
  [slot inductance](#independent-cross-checks) cross-check), the Paul sections behind the multiconductor line model, Deuflhard (the Newton step's
  monotonicity test for the IBIS buffers), Wang and Tan (the IBIS switching coefficients);
- the textbook formulas behind the loss estimate (skin depth, the perturbation method, Wheeler's
  rule, the low-loss attenuation).

### Independent cross-checks

Each check below compares Coppernicus with a tool or text written by others, on synthetic cases,
against an acceptance fixed before its first run. Its rows (ids X1-X7) are in the table above. The
tools are run by the developers' tests (`tests/si_xcheck/`, `tools/si_xcheck.py`), never bundled.

- **Extraction vs atlc** (atlc 4.6.1, an open 2D field solver): Z0 cross-checked within 0.2 % on
  a closed stripline and 0.33 % on a shielded microstrip (X2c).
- **Extraction vs KiPI's own cross-section solve:** fail, investigated, reference-side (X2b). KiPI
  grades its mesh at a fixed rate, so halving its finest element size underestimates its error.
  On the stripline, Coppernicus agrees with the LordOfTheOhms finite-difference reference within
  0.009 %.
- **Transient vs ngspice:** the production channels (the IBIS example at typ, min and max, and
  si-tight) exported and run in ngspice-47: the same circuit within 0.31 % of the swing (X1a).
- **IBIS switching coefficients vs darter** (an independent IBIS implementation): Ku and Kd within
  3.2e-4 of full scale on the synthetic file (X3). darter states no accuracy, so these rows are
  deviations recorded, with the synthetic file's own generator as the second reference.
- **PRBS:** PRBS9 and PRBS15 verified against ITU-T O.150 (05/96) §5.1 and §5.3 (X7). PRBS7
  stays UNVERIFIED: the standard has no 127-bit sequence.
- **Slot inductance:** an order-of-magnitude estimate (Johnson and Graham's closed form,
  0.197 nH/mm × D × ln(D/W), D the slot length), which ignores the slot's width and the trace's
  height. An independent PEEC check on synthetic slots (4 and 8 mm long, 0.5 to 2 mm wide, 0.1 to
  0.8 mm under the trace) gave values 2 to 12 times smaller (X4).
- **No feasible cross-check in 0.6:** KiCad's KIBIS (its command line has no simulator) and
  openEMS for the via closed forms (its build is beyond this release); the via forms stay labelled
  with their validity limits.
- **Material defaults:** data citations, not solver-checkable: they stay UNVERIFIED (X6).

## For maintainers

- `examples/make_examples.py` writes `examples/si` (board, projects, the synthetic IBIS copies) and
  the other examples. It rewrites the non-SI `*.kipi.json.gz` boards even when their content is
  unchanged, and the files then differ only in their gzip header's timestamp: compare the
  decompressed content and restore unchanged files before committing (see
  [How it works](technical.md#regenerating-the-examples)).
- A CI job or release smoke that solves `examples/si/si-ibis.coppernicus.yml` must run
  `coppernicus si ibis import examples/si/synthetic_io33.ibs` first, into a temporary library
  (`COPPERNICUS_IBIS_LIBRARY`), and must never touch the runner's Documents folder.
- The SI engine lives in `src/coppernicus/engine/si/`; the documents, verdicts and text in
  `signal_integrity.py` and `si_verdicts.py` (no engine); the service in `service/si.py`,
  `service/si_sweep.py` and `service/ibis.py`; the library in `ibis_library.py`. The project keys
  map onto the engine as [engine-mapping.md](engine-mapping.md#signal-integrity-06) describes.

## Documentation

- [Agents](agents.md#signal-integrity): the SI MCP tools and the `--json` command line.
- [The SI skill](../skills/analyzing-si-with-coppernicus/SKILL.md) for Claude Code.
- [HTML report](html-report.md#the-signal-integrity-pages): the SI solve and sweep pages.
- [Engine mapping](engine-mapping.md#signal-integrity-06): from the project keys to the engine.
- [The SI design](superpowers/specs/2026-12-02-signal-integrity-design.md): decisions D1-D17 and the architecture.
- [The 0.6 plan](superpowers/plans/2026-12-03-si-0.6-m2-m6.md) (M2-M6) and its
  [first part](superpowers/plans/2026-12-02-si-0.6-m0-m1.md) (M0-M1).
