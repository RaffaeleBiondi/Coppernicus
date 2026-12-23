# Signal integrity (0.6)

Coppernicus 0.6 adds signal integrity (SI) for single lines on a KiCad board: from a driver pin, it
finds the channel (the nets through series parts to the receivers), extracts the line impedance and
delay of every section from the real copper and stackup, simulates the transient with simplified or
IBIS models, measures each receiver's waveform and judges it only against manufacturer data or your
own limits. It runs from the command line (`coppernicus si ...`), from the MCP server and, from
0.6.x, in the desktop app ([In the app](#in-the-app)); it writes JSON, CSV, PNG and an offline
HTML page.

- **The app has SI pages from 0.6.x** (decision D16 of the
  [design](superpowers/specs/2026-12-02-signal-integrity-design.md)): [In the app](#in-the-app).
- **SI runs locally only.** `coppernicus.ci` and the GitHub Action have no SI input, and none is
  planned: a channel that uses an IBIS file needs the file, and a CI runner does not have your
  vendor files (they are often confidential). Run SI in the app, from the command line or from an
  agent. The project's own test workflow still checks the SI engine.
- **Crosstalk** (coupled lines, differential pairs, aggressor search) is 0.7.0.

Contents: [what 0.6.0 does and does not](#what-060-does-and-does-not) ·
[try it](#try-it-on-the-examples) · [workflow](#workflow) · [in the app](#in-the-app) ·
[commands](#commands) ·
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
  Adjacent sections that differ only in copper too far away to matter, or whose Z0 and delay agree
  within a tolerance, are extracted once, each with its bound added to the estimate. An opt-in
  quick level solves on two coarse meshes only, with a pessimistic estimate per section, an
  opt-in super quick level, coarser still, gives indicative values with no verdict, and an opt-in
  accuracy target (5 %, 0.6.1) cuts the line into rise-time cells, each with a stated error.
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
The full list is spec section E1. Frequency-dependent losses, package mutual coupling, several
drivers on one net and KiCad `SI_*` fields are planned after 1.0.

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
   `si_channel_blocked`, naming each item, D7). What the project and the board already show to be in the
   way (an unconfirmed item, a series capacitor, a shunt part to a rail without `rail_v`) is said before
   anything is extracted, all of it at once; a crosstalk group says it for its victim and its listed
   aggressors before it looks for neighbours, and only warns about another channel. A series part whose
   Value on the board later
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
   are counted in each; and their relevance-distance cuts, `relevance_to_solve_count`), then the
   transients once every run is built, before any transient (grid steps expected under rule D and
   worst case, every run repeating its acceptance). Each run is
   checked as `si solve` checks a channel, as soon as it is built: one beyond this machine's memory
   or the run budget's steps needs `--confirm-large`; the totals are reported, never refused. A
   buffer that is the nominal's own, or one already run, adds no run (`skipped_runs` says why). A
   cancel after a finished run keeps the finished runs and writes them (verdict error, exit 2).
7. **Export.** `coppernicus si export PROJECT --spice channel.cir` writes the built circuit as an
   ngspice netlist.

An AI agent does the same through the MCP tools (`si_propose_channel`, `write_project` with `si`,
`si_extract`, `si_solve`, `si_sweep`, `si_export_spice`, `si_ibis_*`); see [Agents](agents.md#signal-integrity)
and the [SI skill](../skills/analyzing-si-with-coppernicus/SKILL.md).

## In the app

The app's **Signal integrity** group has two result pages, **Channel** and **Waveforms**, and an
**SI setup** panel on the right. Open a board (or a project), choose the Signal integrity page, and
work from the top of the setup down. Everything the app does is the command line's code: the
numbers are the same (see [The same numbers](#the-same-numbers)).

1. **Propose.** In the setup's **Channel** tab choose **New channel** after picking a signal net in
   the Nets list, then its driver pin from the list of the net's pins (the proposal marks its driver
   candidates; picking another pin proposes again from it). On the Channel page's small board map the
   driver pad can be clicked instead. The proposal is a checklist: each series and shunt part with
   the value read from its KiCad Value, each reference net per layer, the driver and the receivers,
   and the issues, the blocking ones first.
2. **Tick each item.** Nothing starts confirmed. Tick **confirmed** on each thing you checked
   against the design; editing a value clears its tick. **Add to project** writes the entry with
   `confirmed: true` only on what you ticked, as [step 2 of the workflow](#workflow) does by hand.
3. **Models.** In the **Models** tab give the driver and each receiver a simplified model or an IBIS
   model: the file from your [IBIS library](#the-ibis-library-and-privacy), its component and its
   buffer (the driver's corners too), and each receiver's thresholds (from the IBIS model, a JESD8
   preset, or your own Vinl and Vinh). **IBIS library…** opens the library window to import,
   list and inspect files; a model whose file is not in the library says so and offers **Import**.
   **Extract lines** (at the target) and **Solve SI** ask for a missing file too: import it, then start
   the run again; a file that is not the one the project names is said to be another one.
   Nothing is prefilled. The **Stimulus**, **Limits** and **Sweep** tabs set the project's `stimulus`,
   `limits` and `sweeps`; a limit left empty is not judged.
4. **Level.** The **Level** box above the buttons chooses the extraction level for the next runs:
   *Super quick (indicative, no verdict)*, *Quick* or *Full*. The first time the app opens it is
   **Quick**; after that it keeps your last choice. A super quick result is never PASS or FAIL.
5. **Extract lines** (Ctrl+Shift+X) shows the **Channel** page: the Z0 profile along each route
   with your Z0 limits, a table of the sections (Z0 with its estimated error, delay, flags), the
   cross-section of the cut a selected section was solved with, the discontinuities and material
   ranges, the assumptions, and a small board map with the channel drawn on the copper (the selected
   section in another colour). Its badge and cards are the extraction's verdict.
6. **Solve SI** (Ctrl+Shift+I) shows the **Waveforms** page: the waveforms per probe with the
   corners overlaid (point at a curve and a readout gives the nearest sample's time and voltage),
   the measurements, every verdict with its source, the items **not judged** with the reason and
   what would judge them, and the notes. **Run sweep** runs the sweep kinds the channel defines
   and shows each kind's overlay and comparison.
7. **The estimate and Cancel.** Before a run the page shows its estimate (the cuts to solve, the
   transient's grid steps and memory), as the command line prints it. A run too large for this
   machine asks "Solve anyway?" (No by default). **Cancel** stops the run at its next check and the
   page keeps the result it showed, saying the run was cancelled.
8. **Stale results.** Editing anything the result depends on (a value, the stimulus, the level)
   marks the result stale: its badge is outlined dashed until you run again.
9. **Export…** on each page copies that run's files (the JSON, the CSV, the PNGs, and the HTML
   report with its interactive plots) to a folder. The ngspice export is not in the app: use
   `si export --spice` or the MCP tool.

![The Channel page on the si-relaxed example: a PASS verdict and its cards, the board map with the channel highlighted, the Z0 profile between its two limits, the section table, the cross-section of the selected cut, and the SI setup panel](images/si-1-channel.png)

![The Waveforms page on the same project: a PASS verdict and its cards, and the waveforms at the driver U1.1 and the receiver U2.1, with the receiver's VIH and VIL lines](images/si-2-waveforms.png)

The **Crosstalk** page comes with 0.7.0. SI is not in the GitHub Action (see above).

### The same numbers

The app and the command line give the same documents. The test `tests/test_app_si_numbers.py` runs
`si extract --json` and `si solve --json` as subprocesses and the app's controller in an offscreen
window on the same project files (si-relaxed, si-tight, si-line, and si-ibis with the synthetic file
imported into a temporary library), at the super quick and quick levels (and full on si-line), and
requires the two documents to be equal once file paths, timings and cache counters are taken out.
`tools/gui_check.py --only si` runs the whole flow offscreen (extract, solve, FAIL badges, a missing
IBIS file, Cancel, stale marks, super quick) in about 15 s.

## Commands

| Command | What it does | Exit codes |
|---|---|---|
| `si propose BOARD (--net NET \| --driver REF.PIN) [--window-mm W] [--json]` | The channel proposal and the entry to paste. `--window-mm`: how far from the channel's copper reference candidates are looked for (default 30 × the nearest dielectric height). | 0, or 2 on an error |
| `si extract PROJECT [--channel NAME]... [--out DIR] [--workers N] [--quick \| --super-quick] [-v] [--json]` | Per channel: routes, legs and sections (Z0, delay, L, C, R per metre, error estimate), discontinuities, material ranges, Z0 verdicts. Writes `<project>_si_summary.json` and, per channel, a CSV and a Z0 profile PNG. Prints its estimate (cuts to solve, cached ones) first. | 0 every judged section's Z0 band inside the limits (or no Z0 limit set), 1 a band outside, 3 a section with a limit not judged, 2 an error or a blocked channel |
| `si solve PROJECT [--channel NAME]... [--out DIR] [--csv PATH] [--html [PATH]] [--confirm-large] [--workers N] [--quick \| --super-quick] [-v] [--json]` | Extraction, build, accepted transient per corner, measurements, verdicts. Writes `<project>_si_solve.json` and, per channel, the waveforms CSV, a waveforms PNG and the Z0 PNG; `--csv` the verdict table, `--html` the offline page. Prints its estimate first. | 0 every judged item passed, 1 a limit or threshold failed, 3 an item not judged (a receiver without thresholds, an edge not arrived or not settled in its window, a limit held back), 2 an error or a blocked channel |
| `si sweep PROJECT [--channel NAME] [--kind KIND]... [--out DIR] [--csv PATH] [--html [PATH]] [--confirm-large] [--workers N] [--quick \| --super-quick] [-v] [--json]` | One channel solved per sweep value, one kind at a time (`corners`, `series_r_ohm`, `buffers`, `c_load_f`, `stackup_variants`; default every kind the project defines). A comparison table, one overlay PNG per kind, each run's own results. | as `si solve`, over the runs |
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

`--workers N`: processes for the cross-sections to solve. Without it, the count is chosen per
channel: the CPUs but one, at most 6 (`service.si.MAX_WORKERS`), lowered to the number of solves of
the channel's largest cut that the memory budget holds (`service.si.workers_for_memory`). The budget
(`engine/si/memory_budget.py`) is for all the extraction's processes together: three quarters of the
machine's memory, never more than what is available when it is read, 2 GiB of it for the main process.
Available is `MemAvailable` on Linux, the available physical memory on Windows, and on macOS the free,
speculative and inactive pages of `vm_stat` (on the high side: some inactive pages have to be
compressed first). Where it cannot be read, half of the machine's memory stands in. A container's own
memory limit is not read. The memory of a solve is estimated from its cut before it is meshed
(`engine/si/solve_memory.py`): the mesh nodes from the outlines of the signal copper in the window
and the level's mesh, then the bytes from the nodes and the number of signal conductors. On the 2h
meshes of 330 cuts of a dense board the nodes were 0.96 to 1.24 of the real ones for nine cuts in
ten; the bytes were fitted on 16 synthetic solves on macOS (UNVERIFIED on Linux and Windows). The
estimate printed before the run says the budget and what set it, the count and why
(`memory_budget_bytes`, `memory_budget_limited_by`, `workers`, `workers_why`, `worker_memory_bytes`); the app and the MCP server, which take no count, use the same rule. A given
N is kept; when it is over what the budget holds, the estimate and the result's warnings say so
(`workers_warning`). A channel with few cuts is extracted in one process; the packaged app uses one.

The estimate looks at the cuts of the default window; a grown window's cuts take more. So, with
several processes, the cut extractions and the 2h solves of the
[section merge](#the-relevance-distance-and-the-section-merge) also run under a memory admission
(`engine/si/extract.py`, `_Runner`): the jobs are grouped by kind and by their estimated memory (one
group per octave) and run lightest first. A job of a group not yet weighed runs alone; the largest
peak memory a worker reports after a job of the group becomes its weight. A job counts for its
group's weight or its own estimate, the larger. Jobs of weighed groups then run together while they
add up to no more than the solves' part of the budget, read again at the start of the batch, at
least one and at most N at a time. The results do not depend on the order.
A worker's peak memory never goes down, so a worker that ran a heavy job would make every later
group look as heavy: before a batch whose lightest group weighs less than the largest peak a worker
has reported, the workers are replaced by fresh ones (about a quarter of a second each), so each
weight is the job's own. The cut extractions, the 2h solves and every other batch get the same
results, bit for bit; only their grouping changes (`_Runner` in `engine/si/extract.py`).
A worker's peak memory is read with `resource` on macOS and Linux, and on Windows as its peak
working set through psapi (`GetProcessMemoryInfo`); where it cannot be read, no group is ever
weighed, so every job runs alone. On macOS the workers start with `MallocLargeCache=0` (unless your
environment sets it): the system's allocator otherwise keeps freed blocks in the process, and a
large cut's peak is about twice as high (the same time and the same results).

`-v` (and the MCP tools' progress notifications) shows each batch of solves of an extraction as it
runs: the relevance distance's cuts, each window-growth round's coupling probes, the section merge's
2h solves, the cut extractions and each subdivision round, and the material ranges, e.g.
`CH1: extraction, cut extractions: 1,234 / 16,612 cuts (7 %, 3,000 from the cache), about 25 min left`.
Cached results count as done. A line comes when a batch starts, at most once per whole percent and
per 10 s while it runs, and when it ends. The time left is a rough estimate: the time per job solved
so far in the batch times the jobs left, shown once 10 jobs were solved and 30 s went by; jobs that
differ in size make it drift, and the memory admission runs the lightest jobs first, so early in a
batch it tends to be short. Every solved cut, probe and 2h solve is stored in the cache as soon as
it finishes, not at the end of its batch, so a run stopped or cancelled midway resumes from what it
finished.

**The estimate**, printed before anything is solved and kept in each channel's `estimate` (in
`si solve`, under the channel's `extraction`): the legs, the distinct cuts at the default window,
those cached and those to solve (`distinct_cuts`, `cached_cuts`, `cuts_to_solve`), the relevance
distance's cuts ([below](#the-relevance-distance-and-the-section-merge); `relevance_cut_count`,
`relevance_to_solve_count`) and, in `si extract`, which runs the material ranges, their 2h solves:
each cut that carries a cited dielectric or mask default, at both ends of its range and at its
nominal (`ranged_defaults_count`, `range_solves_count`, `range_cached_count`).
In `si solve` and `si sweep` at the accuracy target, the skin factors of the
[loss estimate](#the-accuracy-target) are counted too: every cut on the 4h mesh
(`loss_quick_solves_count`) and the first cuts of each layer situation in full (`loss_solves_count`,
`loss_situation_count`; `loss_worker_memory_bytes`, the most one of them can take).
`total_to_solve_count` is their sum, and `time_s` counts each solve at a full cut's measured time, a skin
factor by the size of its mesh (not a bound). The counts are per distinct cut at the default window: merging can lower the real
count, and window growth or subdivision can raise it.

`--quick` (`si extract`, `si solve`, `si sweep`; the MCP tools' `quick`): the quick level, opt-in,
for exploring and comparing variants. Each cut gets two solves, on the full extraction's 4h and 2h
meshes, and the 2h values are used as they come, with a pessimistic estimate per section and its
own target, `si.options.quick_error_pct` (default 5 %). The full level stays the default and the
reference near a limit. See [the quick level](#the-quick-level).

`--super-quick` (the same commands; the MCP tools' `super_quick`; not with `--quick`): the super quick level, opt-in,
for a first look at a large board in minutes. Indicative values only, no verdict: every item is not
judged and the exit code is never 1. See [the super quick level](#the-super-quick-level).

`--target 5` (`si extract`, `si solve`, `si sweep`, `si export`; the MCP tools' `target_pct`; the
project's `si.options.target_pct`; not with `--quick` or `--super-quick`): the accuracy target, opt-in,
for one line of a dense board with verdicts, faster than the quick level cold and seconds warm. The
line is cut into cells of at most a
tenth of the edge's rise time (a single piece may be longer), each with a stated error. See [the accuracy target](#the-accuracy-target).

`--full` (the same commands; the MCP tools' `target_pct: 0`; not with another level): the full level,
the reference, even when the project sets `si.options.target_pct`. Without a level flag such a project
runs its target.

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

### ECL and LVPECL drivers

An IBIS model of type Output_ECL, I/O_ECL or 3-state_ECL can drive a channel, and Input_ECL or I/O_ECL can
receive (judged by its Vinl and Vinh, as any other). Such an output only sources current: something outside it
must pull the line down at DC. Describe that part under `shunt_parts`, with the keys above:

| Bias | `shunt_parts` |
|---|---|
| a resistor to ground | `R1: {resistance_ohm: 150, ...}` to a confirmed reference net (0 V) |
| a Thevenin pair | `R1: {resistance_ohm: 130, rail_v: 3.3, ...}` to the supply and `R2: {resistance_ohm: 82, ...}` to ground |
| a resistor to the termination voltage | `R1: {resistance_ohm: 50, rail_v: 1.3, ...}` |

- **Without a bias the channel is not solved** (`si_channel_blocked`), at any corner that lacks it. The tables
  alone would still give a waveform, from their leakage currents: it would look right and mean nothing. The
  check asks for a DC path from the pin other than the clamps, and for at least 1 % of the low-state current
  the model sources into 50 Ω to its supply less 2 V.
- The driver's low and high levels are the two DC levels of its pin on your channel.
- `rail_v` is one number for every corner. If your termination voltage follows the driver's supply, solve the
  typ corner only (`corners: [typ]`); a warning says so. Resistors to ground have no such limit.
- A resistor to a net is a shunt part when the net looks like a rail: a supply's name, copper zones or many
  pads. Otherwise it is a series part and the channel goes on through it.
- **The edge is a model of ours** (every ECL driver is marked with reduced accuracy). IBIS gives the output's
  I-V tables in its two states and the edge in one load. Between the states the output is taken as an emitter
  follower whose base moves, so its I-V curve slides from one table to the other. It gives the file's own
  waveforms back. In another load it is right as far as the part is such a follower.
- **[Diff Pin]** gives the inverting pin of each pair and the launch delay between the two pins; `si ibis
  inspect` lists them, and the driver's `diff_pin` in the result has its own.
- Not covered: a series capacitor between the driver and its receiver (AC coupling), as on any channel.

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
| `merge_tolerance_pct` | 0.1 | The section merge's tolerance on Z0 and on the delay per unit length, at least 0 (1/5 of the 0.5 % target; [below](#the-relevance-distance-and-the-section-merge)). A tolerance at or below the d_rel threshold plus the 2h noise allowance merges nothing; above 0.5 a warning. |
| `quick_error_pct` | 5 | The quick level's own target, above 0 and at most 10 (half the usual ±10 % controlled-impedance fabrication tolerance); used only by `--quick` runs, a judgement only ([below](#the-quick-level)). |
| `target_pct` | none | The accuracy target, 5 only (0.6.1): every run that asks no level runs at it ([below](#the-accuracy-target)). A run asking `--quick`, `--super-quick` or `--full` (MCP `target_pct: 0`) runs that level. |
| `copper_temp_c` | the project's `settings.copper_temp_c` | The copper temperature for its resistivity. |
| `timestep_factor` | 1 | Multiplies the start step; at most 1 (you can only tighten it). |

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
line's values and the estimate are the line's own ([below](#the-line-scoped-estimate)). The
estimate is the extraction's own, not a guaranteed bound. Over 966 coarse extractions of 9
LordOfTheOhms cuts (single and coupled microstrips and striplines, rectangular and trapezoidal, no
mask; the truth: each cut extracted again on a far finer mesh in the same box), the line-scoped
estimate was reliable on 408 and at least 0.626 × the true error (`VALIDATED_ESTIMATE_FACTOR` in
`engine/si/xsection_accuracy.py`: 0.6262 on the two capacitances it extrapolates, 0.6437 on Z and
delay; the estimate over the whole matrices 0.6281 on the same extractions, one floor for both). So
the true error of a reliable result has been up to 1/0.626 ≈ 1.60 × its estimate. Masks, floating
copper and cuts with more than one neighbour lie outside that validation. An estimate that is not
reliable is shown as "no reliable estimate", never as a bare number. A non-uniform section is split
while its Z0 or delay varies by more than half the target along it.

The `si extract` text gives, per channel, the share of the channel's length within the target.

A cut the mesher cannot mesh fails alone, not the channel. That includes a panic inside the rust
mesher (never seen so far): the cut gets no extraction, its segment says "not extracted: the rust
mesher stopped with an internal error (panic): ...", its section has no Z0 and is not judged (exit 3
when the channel has Z0 limits), and the failed cut is not cached, so the next run solves it again.
`si solve` does not solve a channel with such a segment: it reports "not extracted" for it.

### The line-scoped estimate

Each cut's line values, and the estimate judged against the target, are the line's own
(`LineExtrapolation` in `engine/si/xsection_accuracy.py`). Its self capacitance C[0,0] (the other
conductors at 0 V) and its vacuum capacitance with the other conductors carrying no charge,
1/(C0⁻¹)[0,0], are each extrapolated with their own measured order, so a neighbour's slower mesh
convergence no longer sets the order applied to the line. The section's Z, delay, C and L per metre
follow from these two, and its εeff from C[0,0] over C0[0,0], the latter extrapolated with its own
order too; the box and reliability rules are those of the matrices. On a cut with one conductor the
numbers are the matrices' own. The estimate over the whole matrices (one order for all their
elements) is kept in the document as information: it is never judged, and it never makes a section
"not within the target". The estimate's warnings are the line's own too (they begin "line"); the
matrices' estimate is one warning marked as information, and each section's document gives it with
the matrices' own C and L (`matrix_estimate_pct`, `matrix_estimate_reliable`, `matrix_c_f_per_m`,
`matrix_l_h_per_m`), while its `c_f_per_m` and `l_h_per_m` are the line's (delay / Z and delay × Z).
Results cached by an earlier extractor are solved again (`si-extract-6`: the extractor's version is
in every cache key).

### The relevance distance and the section merge

Dense copper multiplies the cross-sections: each change of the copper in a section's window starts
a new piece. The steps below cut that work. Each adds its stated bound to the estimate of the
segments it touches (`engine/si/extract.py`).

- **The relevance distance d_rel**, per layer situation (the line's layer, height and width, the
  nearest planes above and below it, every plane spanning the line, the dielectric bands and the
  solder masks). The line is solved between two extremes at distances d from its edge of 2, 3, 5, 8,
  12, 16 and 20 × h (h the smallest dielectric gap next to the layer), within the default window:
  0 V copper filling, beyond d, every copper layer that any start, middle or end cut of the
  situation's sections has (the most capacitance, the same whatever the order of the sections), and
  every plane cut at d (the least). d_rel is the first of these distances at which the spread of the
  line's Z and delay between the two extremes is at most 0.02 % (`D_REL_THRESHOLD_PCT`), there and
  at the next distance, interpolated log-linearly from the distance before. Capacitance grows with
  grounded copper, and floating copper or another conductor lies between absent and grounded, so
  copper beyond d_rel, whatever it is, moves Z by at most 0.02 %; the delay is not bounded by this
  argument, and the gates check it. On the synthetic boards d_rel is about 12 h for a microstrip and
  3 h for a stripline. Its solves have full accuracy (three mesh levels and the box, no skin factor)
  and are cached like the cuts. A situation with no plane across the line, or without two distances
  in a row within 0.02 %, has no d_rel: nothing there is pruned or held. A d_rel solve that fails
  counts as a spread above 0.02 % at its distance; it is counted (`d_rel_failures`), listed with its
  error and warned about. Each leg's document has a `relevance` entry per situation (`layer`,
  `h_mm`, `d_rel_mm`, `d_rel_over_h`, `why`, `failures`), and each channel's counts give the d_rel
  solves and their cache traffic (`d_rel_situations`, `d_rel_solves`, `d_rel_failures`, and the
  cache's counters as `d_rel_<counter>`).
- **Window growth.** Copper of another net, or a floating island, cut by the window's edge makes
  the window grow (spec A9) only when some of it lies within d_rel of the line.
- **Pruning.** A piece whose cuts agree within d_rel (the same copper there, to 0.1 µm, the same
  dielectric bands and masks) is uniform; adjacent such pieces with the same copper within d_rel,
  one window, one set of reference nets and no discontinuity between them are joined. One cut
  stands for each, and its estimate includes 0.02 %.
- **The merge.** Adjacent pieces on one layer, of one line width, with one window, one set of
  reference nets, no discontinuity between them and no blocking reason, are solved on the full
  extraction's 2h mesh.
  A run of them whose 2h Z and delay per unit length all agree within the merge band becomes one
  segment, extracted once with full accuracy from the member cut nearest the run's median Z; its
  length is the members' sum. The band is `si.options.merge_tolerance_pct` less the d_rel threshold
  (0.02 %) and the 2h level's noise allowance (`COARSE_NOISE_PCT`, 0.06 %): 0.02 % at the default
  tolerance of 0.1 %. A merged segment's estimate includes its spread at 2h, the noise allowance and
  0.02 %. When the band is not above 0, nothing merges, and the warning says so; a tolerance above
  0.5 % is warned about (merged segments may exceed the extraction target). A 2h solve that fails
  leaves its piece unmerged; it is counted (`coarse_failures`) and warned about.

A cut the mesher refuses is solved once more with its copper on the mesher's own 1 nm grid (a shift
below half a nanometre, with a warning). Only a refusal by the mesher gets this retry; any other
failure is reported as it is. The coupling probes, the 2h solves and the d_rel solves are not
retried: a refused probe leaves its segment's coupling not checked, and the 2h and d_rel failures
are counted and warned about, as above.

The document gives the tolerance, the band, the d_rel threshold and the noise allowance in the
extraction's `settings` (`merge_tolerance_pct`, `merge_band_pct`, `d_rel_threshold_pct`,
`coarse_noise_pct`), and per channel the counts of pieces before and after pruning and merging.
One warning per channel says how many pieces were joined or merged, with the tolerance and the
band, and that each such segment's estimate includes its bound.

### The far hold

In the cuts of a section whose coupling window grew to 4 × its default, another net or a floating
island all of whose copper in the cut lies beyond d_rel of the line, none of it cut by the window's
edge, is held at 0 V whole (a reference) instead of being a conductor of the matrices. Those cuts
then have far fewer conductors, and their mesh coarsens beyond d_rel. A net or island with any
copper within d_rel is not held, so no conductor is split in two. The held copper's coupling Kb is
still reported.

This is a departure from spec A2, where every other net's copper in the window is a conductor of
the matrices. The assumptions and a per-channel warning state it whenever any cut is held (the
end cuts and the halves of a split piece included; `pieces_held_far` and `sections_held_far`
count the segments and sections with a held cut). Its bound, 0.05 % on Z and delay, is the
criterion the hold was accepted on: held against not held, with the line's own extrapolation
order, the line's Z and delay agree within the d_rel threshold (0.02 %) plus the mesh noise. On a
private sample, 13 of 15 4 × cuts were judged (the other 2 needed more memory than the check
allowed) and all 13 held within 0.0152 % on Z and 0.0013 % on delay of their unheld base, with the
whole-net hold. The 0.05 % is added to the estimate of every segment with a held cut (start,
middle or end), and its error text says so. Sections at 1 × or 2 × their window are not held (the
check did not pass there), nor are windows wider than 4 × (with a raised cap; never sampled).

### The quick level

`--quick` is opt-in; the full level stays the default. Each cut is solved on two of the full
extraction's meshes, 4h and 2h, and the 2h values are used as they come: no extrapolation, no box
check, no skin factor. Each section's estimate is its own: |v_2h − v_4h| / v_4h × 2.41, the larger
over Z and delay. The factor 2.41 = 1/(√2 − 1) turns the 4h → 2h change into the error left at 2h
when the mesh convergence is monotone with an order of at least 0.5 (the extraction's lowest). The
4h solve costs about a quarter of the 2h one (0.26, measured).

The rest of the pipeline is lighter too (owner ruling 2026-12-07):

- **The merge compares the 4h mesh**, not the 2h one, with its own tolerance
  (`QUICK_MERGE_TOL_PCT`, 1 %: a fifth of the 5 % quick target, as the full level's 0.1 % is a
  fifth of its 0.5 %) and the 4h noise allowance (`COARSE_4H_NOISE_PCT`, 0.15 %): a band of
  0.83 %. The allowance was measured as the 2h one was, on the 366 mirror pairs of the synthetic
  dense board: at 4h the two images' Z differed by 0.025 % (median), 0.058 % (p90) and at most
  0.130 %, the delay by at most 0.038 %. A merged section's estimate includes its spread at 4h,
  the 0.15 % and the 0.02 %. The project's `merge_tolerance_pct` applies to the full level only.
- **Non-uniform pieces are split while they vary by more than 1 %** (`QUICK_VARIATION_LIMIT_PCT`,
  a constant: the extraction never depends on `quick_error_pct`).
- **No coupling probe where d_rel is known** and the section starts at a window at least its
  layer's default (the window d_rel is measured in, so copper beyond it lies beyond d_rel). The
  window still grows while copper cut by its edge lies within d_rel, but the coupling Kb of copper
  beyond the final window is not checked there (copper beyond d_rel moves Z by at most 0.02 %).
  `sections_not_probed` counts these sections, the quick warning says so, and each such section's
  `beyond_probed` is false: its `next_neighbour` and `next_kb` of None then mean "not checked", not
  "nothing there" (`beyond_probed` is also false at a capped or failed window and on every super quick
  section). A section without d_rel, or one whose starting window is narrower than the layer's
  default (a smaller `si.options.window_mm`, which copper within d_rel could lie wholly beyond), is
  probed as in the full level.
- **The material ranges are solved on the 4h mesh** (`nominal_4h` in each range entry). Against the
  2h ranges, on 8 synthetic boards with their dielectrics and a 20 µm mask marked cited defaults
  (1,968 range ends, ranges up to 8.8 %), the 4h ends lay within 0.018 % of the nominal Z0 and
  delay of the 2h ends (α_d identical to 1e-5 %); the declared tolerance is 0.05 %
  (`RANGE_4H_TOLERANCE_PCT`, gated by a test).

The estimate is pessimistic. Against the full extraction, each cut's estimate was at least the
actual error on every cut of the synthetic test boards (350 cuts), on the 20 reference cases of
Task 0.3 and on every cut of a private sample, and about 5 to 6 times the actual error (median
ratio 5.31 on the boards, 5.63 on the references). Through the whole quick pipeline (4h merge, 1 %
split, no probes where d_rel is known), each section's total estimate (its cut's, plus its
variation, merge, relevance and hold bounds) covered the full level's value on every one of the 138
quick sections of 23 synthetic boards (the dense board, the batch boards and the merge board,
compared with every full section each overlaps): no miss, median ratio 5.26, smallest 1.46. At the
default target 96 of the 138 sections were within it; the 42 above are pieces at the subdivision
limit, whose variation along the piece dominates their estimate, as at the full level. On those
boards the quick run took 114 s cold against 378 s for the full level (one worker; 0.30); the
quick level before this ruling took 158 s (0.42).

A quick section is within the quick target when its own estimate is at most
`si.options.quick_error_pct` (default 5 %, half the usual ±10 % fabrication tolerance; at most 10).
The target is a judgement only: it is in no cache key, the extraction does not depend on it, and
changing it solves nothing again. A section above the target is a warning, never a fail; it holds
back no verdict and changes no exit code. The Z0 verdict still uses each section's band Z0 × (1 ±
estimate), and the quick estimate is wide, so near a Z0 limit a quick run leaves more sections not
judged (exit 3). Close to a limit, run the full level: it is the reference.

Every section of a quick run is flagged `quick`, each channel has one warning, and quick results
are cached apart from full ones (the 4h solves of the merge and of the material ranges have their
own cache kind, `4h`). Every document gives the mode and the target in use
(`extraction_mode`: `mode`, `target_pct`, `target_default`, `target_key`, `text`), and its text
report and HTML page show them on one line.

### The super quick level

`--super-quick` is opt-in and cannot be combined with `--quick`. It is for a first look at a large board,
never for a decision. Every super quick document, text report, HTML page and CSV starts with this
disclaimer, and the command line prints it before solving:

> Super quick level: each cut is solved on two coarse meshes (8h, 4h) at a fixed window; coupling beyond
> the window is not checked and material ranges are not estimated. Values are indicative only: no
> verdict is given. Use --quick or the full level for any decision.

What the super quick level does (owner ruling 2026-12-07; `engine/si/extract.py`, `SUPER_QUICK_*`):

- **Each cut is solved on the 8h and 4h meshes**, the 4h values as they come (no extrapolation, no
  box check, no skin factor). Its estimate is the quick rule one level coarser:
  |v_4h − v_8h| / v_8h × 2.41, plus the section's bounds. The estimate is reported, never compared
  with a target.
- **One fixed window per layer**, the default (the window d_rel is measured in) or `window_mm`: no
  growth, no coupling probe (`beyond_probed` false), no far hold. Copper of another net cut by the
  window's edge within d_rel is held at 0 V in the cut, as at any window, and is a `super_quick_window`
  issue that blocks the section.
- **d_rel at 1 %** (`SUPER_QUICK_D_REL_THRESHOLD_PCT`) instead of 0.02 %, from the same full-accuracy
  relevance solves (read from the cache when another level ran them), so many more pieces are
  joined.
- **The merge compares the 8h mesh**, with a 3 % tolerance (`SUPER_QUICK_MERGE_TOL_PCT`) less the 1 %
  threshold and the 8h noise allowance (`COARSE_8H_NOISE_PCT`, 1 %): a band of 1 %. The 8h noise was
  measured as the 2h and 4h ones were, on the 366 mirror pairs of the dense board: 0.18 % (median),
  0.46 % (p90), at most 0.886 % on Z and 0.30 % on the delay. A 2 % tolerance would leave no band.
- **At most one halving** of a non-uniform piece, above 2 % variation; **no material ranges**.
- **No verdict.** Every section and every waveform item with a limit or threshold is `not_judged`
  with the reason "super quick level" (its value, limit and source are kept), each section is flagged
  `super_quick`, `extraction_mode` is `super_quick` with no target, and the exit code is 0 or 3, never 1.

Super quick results are cached apart from the full and quick ones (kind `super_quick`); its 8h and 4h coarse
solves share the `8h` and `4h` kinds, which are pure solves with the same numbers at every level.

On the synthetic evidence (the 23 boards and the 20 reference cases of the quick level), each super quick
section's estimate covered the full level's value: no miss on the 142 super quick sections of the boards
(median ratio 2.95, smallest 1.47; 66 of them at most 5 %), nor on the 20 references, per cut
(median 3.76, smallest 2.43, at most 8.7 %). The boards took 96 s cold against 378 s for the full
level and 114 s for the quick level (one worker); the dense board alone, 13 s against 31 s and
264 s.

### The accuracy target

`--target 5` (or `si.options.target_pct: 5`) is opt-in and cannot be combined with `--quick` or
`--super-quick` (owner decisions 2026-12-16, 0.6.1). It is for judging one line of a dense board
faster than the quick level. 5 is the only target for now: the 2 and 1 % targets need a finer profile and full-accuracy
representatives, which are not built. `quick_error_pct`, `merge_tolerance_pct` and
`max_window_factor` stay expert overrides of the other levels.

**The edge.** The cells follow the channel's edge t_r (0-100 %): the shortest of the driver's IBIS
[Ramp] over its corners, a simple driver's `edge_10_90_s` / 0.8, and the stimulus' ramp, as `si solve`
takes it. A channel with no edge time (a driver without a model, an edge that cannot be read) is never
given a default one: it runs the quick level instead, its sections judged against 5 %, and its
document says so (a warning, an assumption and `target.fallback`). A driver whose model file is not in
your IBIS library is different: `si extract` at the target stops before any solve, for every channel
asked (`si_ibis_not_in_library`, exit 3), and names the file. Import it with `coppernicus si ibis import
FILE`, or ask for the quick level with `--quick`. A file that is there but cannot be used (changed since
its import, not valid, in a library folder that is refused) stops the run in the same way
(`si_ibis_invalid`, exit 3), with its own reason and remedy.

**The cells.** Each piece of the line (the walk's sections, split while they vary along their length)
gets an 8h profile: the 8h solves of its start, middle and end cuts, averaged per length (Simpson on
L and C) where the piece is not uniform, and split while it varies by more than 1 % (up to the
pieces' minimum length). Neighbouring pieces on the same layer, width, window and references are
joined into a cell until the cell's delay would pass t_r / 10, or earlier when its averaging bound
would pass β = 0.125 % of the swing (an eighth of the 1 % waveform budget). The bound of a cell of
delay τ whose pieces' Z0 vary by ln(z_i / Z̄) is ε·τ/t_r, with ε·τ = Σ |ln(z_i / Z̄)| τ_i. A cell
never splits a piece, so a long uniform piece is one cell however long.

**The cell's value.** A cell of up to 3 pieces solves each piece's middle cut at the quick level (4h and
2h) and calibrates each piece's 8h profile by its own quick/8h ratio; a longer cell solves the middle
cuts of its lowest, median and highest 8h Z0 pieces, and of the pieces whose Z0 changes least and most
from the 4h to the 8h mesh where these are outside the three's by more than 0.1 % (one more small solve
per piece), and calibrates the whole profile by their mean ratio. The cell's Z0 and delay are its
pieces' L and C summed, so the transient sees one line per cell. A representative without a reliable
estimate (a neighbour with no reference in its cut) or that could not be solved is a cell of its own,
not judged whatever its length (owner ruling 2026-12-17: a piece under the 0.1 mm short-stretch length
too, so it holds the channel's Z0 verdict at not judged; one warning per leg counts these cells and
their length), and the rest of its cell is split around it and takes representatives of its own. A cell
of up to 3 pieces with nothing held at 0 V in its cuts can take the calibration of its situation (the
same layer, width, window and references): the mean ratio of every reliable representative solved there
(at least 3), with that situation's ratio spread, its largest representative estimate and the 8h noise
in its stated error. It takes it only where its cuts are like theirs: the 8h Z0 of each of its pieces,
and its Z0's change from the 4h to the 8h mesh (one more small solve), must both lie within the
representatives' own. With fewer than 3 in its situation, or a piece unlike them, its pieces are solved,
and the cell is split around a piece without a reliable estimate as above. A cell calibrated by its
situation solves nothing at its own cuts: its cut, its Kb and its loss estimate are another place's,
that situation's representative nearest in Z0, so a neighbour inside its own window is not in its Kb
(`cell.calibration` names the place).

In 0.6.1 any cell of the situation took the calibration. The 8h mesh's error depends on the copper close to
the line (about 6 % beside gaps of 0.05 mm, 2 % on a line with nothing beside it), so a short stretch with
copper closer than the representatives' could state less than its error: 3.4 % stated and 5.5 % measured
between two pours 0.05 mm away. A Z0 limit between the two could pass there when the full level fails it.

**The stated error** of each cell's Z0 and delay is the sum of: its representatives' own quick
estimate (the largest of them), the spread of their calibration ratios (longer cells and cells
calibrated by their situation), the 8h noise (1 %, the same cells), the pieces' length-weighted
variation, and the relevance bound (d_rel at 0.1 %). It is in each section's `estimate_pct` and
`cell.error_parts` (`cell.calibration` says how the cell was calibrated), and the text names each part. A cell
is within the target when its stated error is at most 5 %.

**Z0 limits.** A Z0 limit judges each cell's average ± its stated error, as any section's band. The
cell's pieces' lowest and highest 8h Z0 (with their place) are shown in its error text and in
`cell.extremes_not_judged`, never judged: a short excursion inside a cell is averaged by an edge of
that rise time.

**The waveform term.** One passage of an edge through a cell changes the waveform by at most about the
cell's ε·τ/t_r. Each cell's term adds its pieces' own (variation/2)·τ_i/t_r: the same bound inside a piece
the profile takes as one value (`cell.piece_variation_term_pct_of_swing`). That part follows from the bound
and is not measured: the synthetic coverage below compares the pieces' profile with the cells', and no
synthetic piece is both long and non-uniform. The extraction states 2·B for the channel, with B the sum of
the two largest cell terms (`target.waveform_bound_pct_of_swing`). It counts one passage of one edge: `si
extract` does not know the driver, so it cannot count what comes back.

What comes back can be much more. A driver far from the line's impedance reflects the change again at every
round trip, a die capacitance and a package reflect more than the driver's resistance says, and a stub or a
fast clock adds more passages. With a 5 Ω driver 2·B was passed by up to 5 times, and with a clock at the
line's resonance by up to 30 times, on random synthetic lines. No formula of the driver's resistance alone
covers these cases, so `si solve` computes the change on the channel it has built, at each corner: the
response at every probe with the circuit's lines, less the response with each line replaced by the pieces of
its cell, over the whole stimulus. It does this in the frequency domain, without time steps, in a small part
of the transient's time. An IBIS driver is taken as a resistance (its lowest between the rails, and the one
at half the swing, the worse kept), its clamps as open. The stated term is twice the computed change, or 2·B
when that is larger. On a circuit where the change cannot be computed the whole swing is stated, with a
warning.

`si solve` accepts its time step against the waveform budget less the largest corner's term (at least half
the budget) and gives both in each corner's accuracy (`segmentation_err_pct_of_swing`,
`waveform_budget_pct_of_swing`, `within_budget`).

**The window** is decided for each section as a whole, as at the full level: copper near one end of a
section grows the window of all its cells. The reasons are spec A9's, up to `max_window_factor`: copper
within d_rel cut by the window's edge, and reference copper that reaches a side wall at 2w and none at
w, both at every piece's cuts; the coupling of copper beyond the window is probed only where d_rel is
unknown. A cell whose pieces' sections settle at different windows is split there. A piece whose cut
cannot be taken at a grown window keeps its cell at the starting window, not judged ("coupling window
not checked"); the other cells go on. A piece whose 8h profile fails at its grown window is a cell of its
own (not judged when it is not uniform).

The line is walked once, at the starting window, and the cuts of a grown section are taken again where
its pieces are. Two kinds of section are walked at the wider windows too, as at the quick level: those
that start at a window narrower than their layer's default (`si.options.window_mm`), and those with a
cut whose reference copper reaches no side wall (no plane, or a plane that ends inside the window).
There, copper beyond the window changes the line's Z0, and only a walk sees where that copper starts and
ends. In 0.6.1 each cell decided from its own cuts: on such sections a cell could stay at the narrower
window and state less than its error (measured up to 5.2 % against 4.1 % stated, on the synthetic
boards below). There is no far hold. The full, quick and super quick levels keep their whole-path walks
at 2 × and 4 × (their results are unchanged).

**Cache.** The profile's solves are the `8h` kind and the representatives' the `quick` kind, shared
with the other levels; the target is in no cache key and changing it solves nothing again.

Every document gives the mode and the rule (`extraction_mode`: `mode` `target`, `target_pct`,
`cell_rule`, `text`), each channel its `target` entry (`t_r_s`, `t_r_source`, `cells_count`,
`pieces_count`, `waveform_bound_pct_of_swing`, `fallback`), and each section its `cell` (pieces,
delay over t_r, the profile, the calibration ratios, the error parts, the representatives).

On the synthetic evidence no cell's stated error fell below its measured error. The set is 61 boards, each
at t_r = 0.3, 1 and 3 ns, compared with the full level's sections over each cell
(`tools/bench/si_target_coverage.py`, which exits 1 when a stated figure is below its measured one): the 23
boards of the quick level, 5 whose window grows at the other levels, 6 with a section whose window grows for
copper at one end only, 9 with short cells between long ones, and 18 with copper 0.05 to 0.5 mm beside a
short cell, on one or both sides, ground and signal, on three widths, on a stripline and without a plane. Of
1015 cells, measured at most 3.3 %, stated over measured was 5.6 (median) and 1.2 (smallest); 828 were
within 5 %, the others above it by the sum of their parts. 86 cells had grown their window, and every cell
had the full level's window. 27 cells were calibrated by their situation, all with stated over measured of
at least 10. That rule was checked on more cases than these boards give: 1907 cuts in 26 situations, each
against random sets of representatives of its situation. No stated error fell below the measured one
(smallest ratio 1.19). The two tests of the rule are both needed: with either one alone some did. The stated
waveform term covered the change on all 1243 cases (a line, an edge and what is at its ends: drivers of 5 to
100 Ω, with and without a die capacitance and package, series resistors, open, capacitive and resistive
loads, a stub, a clock at the line's resonance), by 1.8 times at least; 2·B alone did not (0.18 times). With
the synthetic IBIS driver the change computed was 1.1 to 4.6 times the one the transient itself gives,
before it is doubled. The 23 boards took 96 s cold at t_r = 1 ns (one worker, every cache empty; measured on
another day than the other levels' figures above), the dense board alone 14 s.

`si solve` at every level extracts each leg once (the build reuses the service's extractions), and
the loss estimate's full-accuracy cuts are the sections' own, solved through the cache and the
worker pool: its numbers are the same as before.

**The loss** (0.6.2). A cell's loss is estimated with its own Z0 and delay, the target's 5 % as their
error, and the skin factor of its own cuts (its representatives', or its pieces' for a cell calibrated by
its situation). So the unmodelled-loss warning is given only when the estimate is above the threshold, or
when a stretch has no reliable estimate (no reference in its cut, copper too thin at the knee, a box change
that does not decay).

The skin factor needs only the field in vacuum. It is solved in two steps, in the worker pool, each result
cached:

1. every cell's cuts on the 4h mesh alone: light solves that already have the copper beside the line;
2. the ratio of the full level's value to that one, on a few cuts per layer situation (the line's layer,
   width and planes): the weakest reference, the narrowest window, the largest 4h value and a long one, so
   at most 4. The other cuts take the ratio, with an error that reaches the largest one solved plus their
   spread. Where the estimate and its error fall on both sides of the threshold, more cuts are solved, up to
   12 per situation; if it is still open, the warning is given.

The dielectrics and the solder mask are not in it, so a sweep over their values solves nothing again. Only
`si solve` and `si sweep` ask for it, and the estimate shown before the run counts it
(`loss_quick_solves_count`, `loss_solves_count`, `loss_situation_count`). A cell's Z0, delay, L and C, the
time step, the waveforms and the verdicts do not depend on it. How the copper varies along the cell between
its cuts is not in the error (an assumption in the result says so).

Measured with one worker at t_r = 0.3 ns, everything else cached: on a 30 mm line among dense copper it
takes 6 s (47 cuts on the 4h mesh, 6 in full), where solving one cut per cell in full took 15 s; a long line
has the same number of situations and more cells, so it gains more. A few cuts among very dense copper can
still take 1 GiB or more each: the progress lines count them, and a cancelled run keeps the ones it solved.

Against the full level, on 42 synthetic boards at three edges and on 36 lines beside copper at 0.05 to
0.3 mm with the edge moved through the threshold (432 points): the target warned wherever the full level's
estimate was above the threshold. Its upper end is up to 34 % higher than the full level's, so below the
threshold it can warn where the full level does not. In three cases (estimates of 0.46 to 0.70 % against
1 %) the full level warned and the target did not: the full level had no reliable error on a 0.09 mm
stretch or in a 0.5 mm window, not a larger loss.

### The coupling window and its cap

Each section starts at its layer's default window (30 × the nearest dielectric height, or
`window_mm`) and the window is doubled while copper is cut by its edge, reference copper reaches a
side wall only in the doubled cut, or a neighbour beyond it couples at or above Kb = 1e-3 (spec A9:
crosstalk below 0.1 % of the swing). The doubling stops at the cap, `si.options.max_window_factor`
× the starting window (default 4). The cap is a run-time bound, not a physical one: each doubling
walks the whole path at a wider window. A section that reaches the cap stops there; the coupling of
copper beyond it is not checked, and one warning per channel says how many sections reached it, the
window reached per layer, and that raising `max_window_factor` checks it. It is never a fail.

The nearest dielectric height is the distance to the next copper layer, which may be empty where the
line runs. When the plane the line faces is further away, the window covers fewer of its real heights:
one `far_plane_window` issue per path gives the length where the level looked for copper less than 30
real heights away (as far as the window; twice as far where the coupling beyond it was probed), and the
length where the line faces no plane at all. Measured on synthetic microstrips, what was left out had a
Kb of 0.006 at 5 heights (super quick), 0.0017 at 11 (quick, probed), 0.0023 at 10 (accuracy target)
and 0.0013 at 14 (quick, not probed); the full level probes as far as the quick one. The issue is a
warning and changes no value; the `window_mm` it names looks far enough. A stretch over a
via's clearance hole, of any net, is not counted. In a tight arc the cut stops at the arc's centre
(`tight_arc`), often before the plane is wide enough to count: there the plane of a confirmed reference
net is looked up on the board, the line's width and one height past it on each side.

The solve takes the cut's edges as grounded copper. In a tight arc the edge at the arc's centre is close to the
line, and Z0 comes out too low: 60.5 ohm at a radius of 0.15 mm and 75.8 ohm at 0.5 mm, for a track of 77.6 ohm
on the straight (0.13 mm wide, quick level). Where the edges hold more than 20 % of the line's charge (the
coupled sections' rule), the section keeps its value, its error is not reliable, and with a Z0 limit it is not
judged, whatever its length; at 1 mm of radius they hold 14 %, and nothing changes. The merge of sections keeps
such a piece apart, so the rest of the line is judged. In a crosstalk group, the noise from a net inside the
bend, past the arc's centre, is not counted along the arc.

Where the plane is so deep that these edges hold more than half of the charge, the arc's own cut has no
reference. When the board has a whole plane of a confirmed reference net there (the line's width and one height
past it on each side), the arc takes the Z0 and delay of a straight track over the same plane, so the line can
be solved; the section says so and is never judged. Without such a plane, or at its edge, the line is refused
with "no reference" as on any other section.

The error of Z0 and delay in all these arcs is not known, so `si solve` looks at what it could do to the
waveforms. It moves the Z0 of the line's arcs by 35 % and their delay by 20 %, each way and together, on the
channel's own circuit, and computes the largest change at the driver and the receivers, corner by corner
(`accuracy.arcs_change_pct_of_swing`; about 0.1 s). From 1 % of the swing on (`waveform_error_pct_of_swing`
when that is smaller) nothing passes: the items are not judged, and the reason names the arcs and the change. A
fail stays a fail, with the same note. The solved circuit merges a short arc into the track beside it, which
takes the arc's own Z0 away, so this check builds its circuits with nothing merged. It was checked, not proven,
on 124 synthetic cases (1 to 8 arcs, edges of 0.1 to 2 ns, drivers of 5 to 50 ohm): the computed change was 0.99
to 1.04 times the simulated one wherever that was above 0.3 % of the swing. With one IBIS driver, at its three
corners on three lines, it was 1.4 to 2.3 times. All the arcs are moved the same way: arcs whose errors have
opposite signs can, rarely, move the waveform a little more than the figure says.

A plane is open around every via that goes through it. Where the line passes over such a hole, for a few
tenths of a millimetre, the copper of a net that is not in `reference_nets` can be the first one below it. That
does not stop the run, and the net is not taken as a reference: one warning per channel gives the nets, the
number of places and their length. It holds only for a closed hole, and for no more than the hole's own size:
the hole of one via, or of two or three neighbours grown together. The opening must then be their round holes
and the webs between them that the fill left out, nothing more; a web counts as left out up to 0.25 mm,
KiCad's default minimum width of a zone's copper (the zone's own value is not read). Copper of the plane's net
that touches the plane on that layer is part of its edge. More vias in one hole, a slot, a plane's end or a
plane of the other net stop the run (`si_not_confirmed`) until the net is confirmed or moved. In the coupled
runs such a stretch is in no coupled section, as at a via; the crosstalk adds its noise to the estimate for the
pads and vias.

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
The box changes (S in the section's box, a box twice as large and one four times as large) are taken
on one mesh, so the mesh's noise at the copper cancels in them (0.6.2).
The order measured from the levels is reported (`observed_order`), never used: on the example's
line cut, a 0.3 % change of the mesh size field, or the cut's mirror image, moved it between 0.03 and
6.2, or made the levels non-monotone (the measurement recorded in `engine/si/loss.py`); the mesh
noise now moves the value and the error, not the verdict.

Not modelled, declared: copper roughness (the estimate is optimistic there), the spectrum beyond
f_k, the frequency dependence of εr and tanδ, the return path's DC resistance.

### Material defaults

A value the board does not give is a cited default, named in the assumptions with its layer, and
its effect is measured: the section is solved again at both ends of the value's typical range,
and `si extract` prints "assumed X = v (default): Z0 −a/+b % over lo-hi" with the delay range
(D6). Each end is solved on the extraction's own 2h mesh and taken as its ratio to the nominal
cut's 2h solve, applied to the nominal extraction; each range in the document gives the solve counts
of its two ends and of those nominal 2h solves (`low_end`, `high_end`, `nominal_2h`). Defaults that
several layers share are varied together, as one assumption. Not a worst case:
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

- **The skin estimate's box check has a threshold.** Whether the conductor estimate's box changes
  "decay" is judged against a ratio of 0.5. Up to 0.6.1 each box had its own mesh, and the mesh noise
  (up to about 0.2 %) could decide; since 0.6.2 the boxes share one mesh and re-meshing a cut moves its
  box changes by at most about 0.003 % (`tools/bench/si_skin_box_noise.py`, synthetic cuts), with a
  ratio of about 0.3 over a plane. A cut whose reference is so weak that its true ratio is close to
  0.5 can still fall on either side; an unreliable estimate always warns.
- **The central skin value is biased low on noisy cuts.** The order-free extrapolation multiplies
  the difference between the two finest levels by 1/(2^(1/3) − 1) ≈ 3.85 at a rectangle's corner
  order, noise included, so on a noisy cut the central conductor loss can sit a few percent below
  the value of a much finer mesh, inside its stated error. The warning uses the upper end of the
  error, so it is not weakened.
- **Waveform verdicts do not count the extraction error of ordinary sections.** It is stated
  (`accuracy.extraction_err_pct`), and only the time step has an allowance. Tight arcs, whose error is not
  known, are the exception ([above](#the-coupling-window-and-its-cap)): there a pass is held back.
- **The coupling window stops at its cap** (`max_window_factor`, default 4): copper beyond it is not
  checked, with a warning ([above](#the-coupling-window-and-its-cap)).
- **The far hold departs from spec A2.** On sections whose window grew to 4 ×, whole nets and
  floating islands beyond d_rel are held at 0 V, within a stated 0.05 % that is added to the
  estimate of every segment with a held cut, with a warning ([above](#the-far-hold)).
- **The quick level's estimate is pessimistic**, about 5 to 6 times the actual error on the
  synthetic boards: near a Z0 limit a quick run leaves more sections not judged. The full level
  is the reference there ([above](#the-quick-level)). Where d_rel is known it checks no coupling
  beyond the final window.
- **The super quick level gives no verdict.** Its windows are fixed and its material ranges are not
  estimated: use it only for a first look ([above](#the-super-quick-level)).
- **The accuracy target needs an edge.** Without one the channel runs the quick level and says so.
  A cell's Z0 is its average: a short excursion inside it is shown, not judged
  ([above](#the-accuracy-target)). Only 5 % is built. A piece whose representative has no reliable
  estimate (a neighbour without a reference in its cut) is not judged there, whatever its length, so a line
  with such pieces has a Z0 verdict of not judged; the rest of its cell is split around it and solved
  again, which adds representatives to the cold run. A cell's loss takes the skin factor of its own
  cuts ([above](#the-accuracy-target)); a stretch without a reference has no loss estimate, so a line
  with one always gets the unmodelled-loss warning, at every level.
  The waveform term of an extraction alone, 2·B, counts one passage of one edge and no reflection from the
  driver, the loads or the stubs: only `si solve` states the term for the channel
  ([above](#the-accuracy-target)).
- **Closed-form discontinuities have validity ranges.** A pad whose radius is under 3 × its
  height above the reference, for example, is outside the range of its capacitance formula: the
  result carries a warning with the formula's known error at that ratio.
- **The slot inductance is an order of magnitude.** Every slot crossing warns that J&G's series L
  may overstate the real one many times; stitch the slot or reroute rather than rely on the value
  ([the cross-check](#independent-cross-checks)).
- **The IBIS package is the diagonal** of a [Define Package Model] matrix (warning), and an IBIS
  file's default [Package] may describe another package than your part's (warning naming the pins).
- **Real boards can be slow to extract.** Dense copper multiplies the cross-sections and the
  conductors in each; the estimate printed before the extraction is a measured figure, not a
  bound.

Measured on one line of about 9 cm on a dense private board, cold cache, 2 workers on an
Apple-silicon laptop: the super quick level took about 6 minutes (under 2 GiB of memory), the quick
level about 26 minutes (under 7 GiB), and the full level more than 1 h 50 min and was stopped a
third of the way through its cut extractions (expect a few hours there; up to about 10 GiB). A warm
cache makes a second run much shorter. Start with `--super-quick` for a first look, use `--quick`
to judge, and the full level near a limit.

With `--target 5` (0.6.2, a laptop with 10 cores and 24 GB), a ~9 cm line on a dense board: about
14 min cold with the 6 workers it chose (about 7.5 GiB for the whole process tree), about 27 min with
`--workers 2` (about 4 GiB; 0.6.1 took about 12 GiB), about 30 s warm. The first `si solve` with an IBIS
driver on that extraction took under 3 min (its loss estimate is cached after that), the next ones about
45 s. About 89 % of the line's length was within the target (the quick level: about 84 %). About 8 mm of
it (pieces without a reliable estimate, most of them under 0.1 mm) was not judged, so its Z0 verdict was
not judged.

On a synthetic dense line (full level, cold, macOS) the whole process tree peaked at about 1.4 GiB with
2 workers (5.0 in 0.6.1) and 2.2 GiB with 6, with the same results. The main process takes less too when
windows grow in dense copper: 0.9 GiB instead of 4.6 on a 30 mm synthetic line whose windows were tried
at 6, 12 and 24 mm (equal copper of its cuts is kept once, and the walk drops its candidate cuts as it
goes).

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

431 rows: 395 pass, 16 fail, 14 deviation recorded, 2 UNVERIFIED, 2 gated elsewhere, 2 no feasible cross-check in 0.6.

| Id | Reference | Result | Acceptance | Class | Source | Status |
|---|---|---|---|---|---|---|
| 0.1a-rc-error h = RC/100 | RC step, V (1 - e^(-t/RC)) (Nilsson and Riedel, Electric Circuits, ch. 7) (`test_si_transient_core.py`) | 1.02e-05 V | ≤ 0.00033 V: max abs error at h = RC/100 | spec criterion | gate test | pass |
| 0.1a-rc-order three halvings | RC step, h = RC/100 to RC/800 (`test_si_transient_core.py`) | 0.00751 | ≤ 0.2: \|observed order - 2\| (trapezoidal) | spec criterion | gate test | pass |
| 0.1a-rlc-error h = 1 ps | underdamped series RLC step (Nilsson and Riedel, ch. 8) (`test_si_transient_core.py`) | 1.91e-06 V | ≤ 0.0001 V: max abs error at h = 1 ps | spec criterion | gate test | pass |
| 0.1a-rlc-order three halvings | underdamped series RLC step, h = 1 to 0.125 ps (`test_si_transient_core.py`) | 0.000297 | ≤ 0.2: \|observed order - 2\| (trapezoidal) | spec criterion | gate test | pass |
| 0.1a-lc-energy after 100 periods | LC free oscillation: energy conserved by the trapezoidal rule (`test_si_transient_core.py`) | 1.42e-12 | ≤ 1e-09: relative energy change after 100 periods (the trapezoidal rule conserves it to rounding) | analytic | gate test | pass |
| 0.1a-passive sources off | passive RLC network, sources off: stored energy never increases (`test_si_transient_core.py`) | -0.00959 | ≤ 1e-12: largest step-to-step relative energy change | analytic | gate test | pass |
| 0.1a-stiff 1 mohm into 10 pF, h/tau 100 | stiff step (h/tau = 100): no trapezoidal ringing after the BE sub-steps (`test_si_transient_core.py`) | 0 | ≤ 0: sign alternations of the capacitor current above 1e-12 V/R | analytic | gate test | pass |
| 0.1a-build-errors non-positive values | invalid circuits raise naming the element (`test_si_transient_core.py`) | holds | exact | analytic | gate test | pass |
| 0.1a-build-errors other build errors | invalid circuits raise naming the element (`test_si_transient_core.py`) | holds | exact | analytic | gate test | pass |
| 0.1b-lattice matched | lattice (bounce-diagram) plateaus, tests/si_refs/lattice.py (`test_si_tline.py`) | 1.35e-16 | ≤ 1e-06: max relative error at the plateau mid-points | spec criterion | gate test | pass |
| 0.1b-lattice parallel_termination | lattice (bounce-diagram) plateaus, tests/si_refs/lattice.py (`test_si_tline.py`) | 1.61e-16 | ≤ 1e-06: max relative error at the plateau mid-points | spec criterion | gate test | pass |
| 0.1b-lattice rs10_rl100 | lattice (bounce-diagram) plateaus, tests/si_refs/lattice.py (`test_si_tline.py`) | 4.45e-16 | ≤ 1e-06: max relative error at the plateau mid-points | spec criterion | gate test | pass |
| 0.1b-lattice rs25_open | lattice (bounce-diagram) plateaus, tests/si_refs/lattice.py (`test_si_tline.py`) | 2.73e-16 | ≤ 1e-06: max relative error at the plateau mid-points | spec criterion | gate test | pass |
| 0.1b-lattice rs25_short | lattice (bounce-diagram) plateaus, tests/si_refs/lattice.py (`test_si_tline.py`) | 6.44e-14 | ≤ 1e-06: max relative error at the plateau mid-points | spec criterion | gate test | pass |
| 0.1b-lattice series_termination_open | lattice (bounce-diagram) plateaus, tests/si_refs/lattice.py (`test_si_tline.py`) | 1.35e-16 | ≤ 1e-06: max relative error at the plateau mid-points | spec criterion | gate test | pass |
| 0.1b-noncommensurate near and far ends, every h | lattice with a delay not a multiple of h (`test_si_tline.py`) | 1.58e-05 V | ≤ 0.000118 V: the first-order interpolation bound K h | analytic | gate test | pass |
| 0.1b-ten-sections matched | 10 equal sections against the lattice oracle (`test_si_tline.py`) | 5.38e-16 | ≤ 1e-06: max relative error, every sample but the arrivals | spec criterion | gate test | pass |
| 0.1b-ten-sections parallel_termination | 10 equal sections against the lattice oracle (`test_si_tline.py`) | 9.69e-16 | ≤ 1e-06: max relative error, every sample but the arrivals | spec criterion | gate test | pass |
| 0.1b-ten-sections rs10_rl100 | 10 equal sections against the lattice oracle (`test_si_tline.py`) | 8.41e-15 | ≤ 1e-06: max relative error, every sample but the arrivals | spec criterion | gate test | pass |
| 0.1b-ten-sections rs25_open | 10 equal sections against the lattice oracle (`test_si_tline.py`) | 1.48e-14 | ≤ 1e-06: max relative error, every sample but the arrivals | spec criterion | gate test | pass |
| 0.1b-ten-sections rs25_short | 10 equal sections against the lattice oracle (`test_si_tline.py`) | 4.45e-13 | ≤ 1e-06: max relative error, every sample but the arrivals | spec criterion | gate test | pass |
| 0.1b-ten-sections series_termination_open | 10 equal sections against the lattice oracle (`test_si_tline.py`) | 6.46e-15 | ≤ 1e-06: max relative error, every sample but the arrivals | spec criterion | gate test | pass |
| 0.1b-dc parallel_termination | 200 Td run against the DC divider (`test_si_tline.py`) | 0 | ≤ 1e-09: max relative error over the last 2 Td | spec criterion | gate test | pass |
| 0.1b-dc rs10_rl100 | 200 Td run against the DC divider (`test_si_tline.py`) | 0 | ≤ 1e-09: max relative error over the last 2 Td | spec criterion | gate test | pass |
| 0.1b-dc rs25_open | 200 Td run against the DC divider (`test_si_tline.py`) | 1.35e-16 | ≤ 1e-09: max relative error over the last 2 Td | spec criterion | gate test | pass |
| 0.1c-two-point every span and reference | a 2-point table against the same circuit with a linear resistor (no Newton) (`test_si_newton.py`) | 1.27e-15 | ≤ 1e-12: max relative error (the same circuit: exact to rounding) | analytic | gate test | pass |
| 0.1c-time-scaled k ramp 0 to 1 | time-scaled table against the time-varying divider Vs/(1 + k(t)) (`test_si_newton.py`) | 4.4e-16 | ≤ 1e-09: max relative error (no reactive element: exact at every solve) | analytic | gate test | pass |
| 0.1c-clamp-h-half 100 ps edge, h 4.7 ps | clamp at the far end of an open line, h against h/2 (every sample also within the exact solution's interpolation bound) (`test_si_newton.py`) | 0.0119 V | ≤ 0.0461 V: 1 % of the swing | spec criterion | gate test | pass |
| 0.1c-clamp-h-half 100 ps edge, h 5 ps | clamp at the far end of an open line, h against h/2 (every sample also within the exact solution's interpolation bound) (`test_si_newton.py`) | 1.78e-15 V | ≤ 0.0463 V: 1 % of the swing | spec criterion | gate test | pass |
| 0.1c-clamp-h-half ideal step, h 50 ps | clamp at the far end of an open line, h against h/2 (every sample also within the exact solution's interpolation bound) (`test_si_newton.py`) | 1.33e-15 V | ≤ 0.0404 V: 1 % of the swing | spec criterion | gate test | pass |
| 0.1c-clamp-plateau ideal step, h 50 ps | the far-end plateau against the independent brentq root (`test_si_newton.py`) | 2.19e-16 | ≤ 1e-09: relative error | analytic | gate test | pass |
| 0.1c-clamp-exact ideal step, h 50 ps | every sample against the exact bounce recursion (`test_si_newton.py`) | 2.5e-13 V | ≤ 1e-09 V: max abs error | analytic | gate test | pass |
| 0.1c-no-converge V-shaped table, no root | a table with no root: Newton raises naming the time and the node (`test_si_newton.py`) | holds | exact | analytic | gate test | pass |
| 0.2-analytic-plateau victim near end | homogeneous matched coupler: NEXT plateau (tests/si_refs/crosstalk.py) (`test_si_mtl.py`) | 1.37e-16 | ≤ 1e-06: relative error | spec criterion | gate test | pass |
| 0.2-analytic-fext victim far end | homogeneous matched coupler: no far-end crosstalk (`test_si_mtl.py`) | 9.32e-17 V | ≤ 5e-07 V: 1e-6 of the launched swing | spec criterion | gate test | pass |
| 0.2-decoupled every probe | off-diagonals 0 against two independent 0.1b lines (`test_si_mtl.py`) | 8.54e-16 | ≤ 1e-09: max relative difference (the same arithmetic) | analytic | gate test | pass |
| 0.2-reciprocity pair | aggressor and victim swapped (`test_si_mtl.py`) | 2.36e-14 | ≤ 1e-09: max relative difference (reciprocity: exact to rounding) | analytic | gate test | pass |
| 0.2-reciprocity three | aggressor and victim swapped (`test_si_mtl.py`) | 1.7e-13 | ≤ 1e-09: max relative difference (reciprocity: exact to rounding) | analytic | gate test | pass |
| 0.2-fem h0 | FEM coupled microstrip against the exact pair solution (symmetric_pair_voltages) (`test_si_mtl.py`) | 0.000196 V | ≤ 0.000536 V: 1e-3 of the launched swing at h0 | spec criterion | gate test | pass |
| 0.2-fem-bound h0 to h0/8, both ends | FEM coupled microstrip, h0 to h0/8 (`test_si_mtl.py`) | 0.355 | ≤ 1: error / (K h), the analytic interpolation bound | analytic | gate test | pass |
| 0.2-fem-order three halvings | FEM coupled microstrip, overall observed order over three halvings (`test_si_mtl.py`) | 1.73 | ≥ 1: observed order | spec criterion | gate test | pass |
| 0.2-can-fail FEM pair, history held | each 0.2 gate with a deliberately broken model exceeds its tolerance (`test_si_mtl.py`) | holds | exact (the gate fails) | analytic | gate test | pass |
| 0.2-can-fail FEM pair, modal delays swapped | each 0.2 gate with a deliberately broken model exceeds its tolerance (`test_si_mtl.py`) | holds | exact (the gate fails) | analytic | gate test | pass |
| 0.2-can-fail analytic coupler, broken modal model | each 0.2 gate with a deliberately broken model exceeds its tolerance (`test_si_mtl.py`) | holds | exact (the gate fails) | analytic | gate test | pass |
| 0.2-can-fail decoupled lines, broken modal model | each 0.2 gate with a deliberately broken model exceeds its tolerance (`test_si_mtl.py`) | holds | exact (the gate fails) | analytic | gate test | pass |
| 0.2-can-fail reciprocity, broken modal model | each 0.2 gate with a deliberately broken model exceeds its tolerance (`test_si_mtl.py`) | holds | exact (the gate fails) | analytic | gate test | pass |
| 0.3a-coax 720-gon coax b/a 5, default mesh | coax (720-gons, b/a 5): C = 2 pi eps0 eps_r / ln(b/a), exact (`test_si_xsection_core.py`) | 0.000845 | ≤ 0.002: relative C error at the default mesh; decreasing over 3 refinements | spec criterion | gate test | pass |
| 0.3a-symmetric 3 signal conductors | 3 signal conductors: the Maxwell C matrix is symmetric and positive definite (`test_si_xsection_core.py`) | 7.46e-17 | ≤ 1e-09: max \|Cij - Cji\| / max \|C\|; positive definite | analytic | gate test | pass |
| 0.3a-lc stripline pair, eps_r 4.3 | homogeneous dielectric: L C = mu0 eps0 eps_r I (TEM) (`test_si_xsection_core.py`) | 1.95e-14 | ≤ 1e-09: max relative deviation of L C (an identity, global constraint 9) | analytic | gate test | pass |
| 0.3a-tand stripline pair, tan d 0.02 | homogeneous loss tangent: C_tand = tan d C (`test_si_xsection_core.py`) | 6.03e-15 | ≤ 1e-09: max relative deviation (an identity, global constraint 9) | analytic | gate test | pass |
| 0.3a-thin 8, 4, 2 um strips against the segment | a zero-thickness segment against 8, 4 and 2 um strips of its width on one mesh (`test_si_xsection_core.py`) | 0.000271 | ≤ 0.00139: \|C(t)/C_seg - 1\| extrapolated to t = 0, against half the 2 um strip's; C monotone in t | spec criterion | gate test | pass |
| 0.3a-mesh-cap max_steiner_points 10 | a forced mesh cap (max_steiner_points 10) (`test_si_xsection_core.py`) | holds | exact (CrossSectionMeshError, status cap) | analytic | gate test | pass |
| 0.3b-stripline w 0.2 mm | T = 0 centred stripline, Cohn's exact Z0 (`test_si_xsection_accuracy.py`) | 0.000222 | ≤ 0.0015: relative Z0 error | spec criterion | gate test | pass |
| 0.3b-stripline w 0.35 mm | T = 0 centred stripline, Cohn's exact Z0 (`test_si_xsection_accuracy.py`) | 6.39e-05 | ≤ 0.0015: relative Z0 error | spec criterion | gate test | pass |
| 0.3b-stripline w 0.6 mm | T = 0 centred stripline, Cohn's exact Z0 (`test_si_xsection_accuracy.py`) | 6.34e-05 | ≤ 0.0015: relative Z0 error | spec criterion | gate test | pass |
| 0.3b-coupled-stripline s 0.1 mm, even and odd | T = 0 coupled stripline, Cohn's exact even and odd Z0 (`test_si_xsection_accuracy.py`) | 0.000315 | ≤ 0.0015: max relative error of the two modes | spec criterion | gate test | pass |
| 0.3b-coupled-stripline s 0.2 mm, even and odd | T = 0 coupled stripline, Cohn's exact even and odd Z0 (`test_si_xsection_accuracy.py`) | 0.000253 | ≤ 0.0015: max relative error of the two modes | spec criterion | gate test | pass |
| 0.3b-coupled-stripline s 0.4 mm, even and odd | T = 0 coupled stripline, Cohn's exact even and odd Z0 (`test_si_xsection_accuracy.py`) | 3.78e-05 | ≤ 0.0015: max relative error of the two modes | spec criterion | gate test | pass |
| 0.3b-microstrip w 0.1 mm, Z0 and eps_eff | T = 0 microstrip, Hammerstad-Jensen Z0 and eps_eff (`test_si_xsection_accuracy.py`) | 0.000641 | ≤ 0.003: max relative error of Z0 and eps_eff (the box at most a third of the gate) | spec criterion | gate test | pass |
| 0.3b-microstrip w 0.3 mm, Z0 and eps_eff | T = 0 microstrip, Hammerstad-Jensen Z0 and eps_eff (`test_si_xsection_accuracy.py`) | 0.000216 | ≤ 0.003: max relative error of Z0 and eps_eff (the box at most a third of the gate) | spec criterion | gate test | pass |
| 0.3b-microstrip w 0.6 mm, Z0 and eps_eff | T = 0 microstrip, Hammerstad-Jensen Z0 and eps_eff (`test_si_xsection_accuracy.py`) | 0.000809 | ≤ 0.003: max relative error of Z0 and eps_eff (the box at most a third of the gate) | spec criterion | gate test | pass |
| 0.3b-microstrip w 1.0 mm, Z0 and eps_eff | T = 0 microstrip, Hammerstad-Jensen Z0 and eps_eff (`test_si_xsection_accuracy.py`) | 0.0014 | ≤ 0.003: max relative error of Z0 and eps_eff (the box at most a third of the gate) | spec criterion | gate test | pass |
| 0.3b-coupled-microstrip s 0.15 mm, even and odd | T = 0 coupled microstrip, Kirschning-Jansen even and odd Z0 (`test_si_xsection_accuracy.py`) | 0.00284 | ≤ 0.006: max relative error of the two modes (the box at most a third of the gate) | spec criterion | gate test | pass |
| 0.3b-coupled-microstrip s 0.3 mm, even and odd | T = 0 coupled microstrip, Kirschning-Jansen even and odd Z0 (`test_si_xsection_accuracy.py`) | 0.00199 | ≤ 0.006: max relative error of the two modes (the box at most a third of the gate) | spec criterion | gate test | pass |
| 0.3b-coupled-microstrip s 0.6 mm, even and odd | T = 0 coupled microstrip, Kirschning-Jansen even and odd Z0 (`test_si_xsection_accuracy.py`) | 0.00133 | ≤ 0.006: max relative error of the two modes (the box at most a third of the gate) | spec criterion | gate test | pass |
| 0.3b-thickness V2/F.Cu no mask CPWG 0.20 G 0.15, LoO and FD | t 0.035 mm: the LordOfTheOhms validated values and the ported FD reference (tests/si_refs) (`test_si_xsection_accuracy.py`) | 0.000684 | ≤ 0.005: max relative error against both | spec criterion | gate test | pass |
| 0.3b-thickness V2/F.Cu no mask SE 0.20, LoO and FD | t 0.035 mm: the LordOfTheOhms validated values and the ported FD reference (tests/si_refs) (`test_si_xsection_accuracy.py`) | 0.000509 | ≤ 0.005: max relative error against both | spec criterion | gate test | pass |
| 0.3b-thickness V2/F.Cu no mask diff 0.17/0.27, LoO and FD | t 0.035 mm: the LordOfTheOhms validated values and the ported FD reference (tests/si_refs) (`test_si_xsection_accuracy.py`) | 0.000563 | ≤ 0.005: max relative error against both | spec criterion | gate test | pass |
| 0.3b-thickness V7/inner SE 0.125, LoO and FD | t 0.035 mm: the LordOfTheOhms validated values and the ported FD reference (tests/si_refs) (`test_si_xsection_accuracy.py`) | 0.000238 | ≤ 0.005: max relative error against both | spec criterion | gate test | pass |
| 0.3b-thickness V7/inner diff 0.125/0.2, LoO and FD | t 0.035 mm: the LordOfTheOhms validated values and the ported FD reference (tests/si_refs) (`test_si_xsection_accuracy.py`) | 0.000182 | ≤ 0.005: max relative error against both | spec criterion | gate test | pass |
| 0.3b-honest pair s 0.1 | the Cohn cases' exact Z0 (both modes of a pair) (`test_si_xsection_accuracy.py`) | 0.172 % | ≥ 0.0158 %: error_estimate_pct against 0.5 x the true error | spec criterion | gate test | pass |
| 0.3b-honest pair s 0.2 | the Cohn cases' exact Z0 (both modes of a pair) (`test_si_xsection_accuracy.py`) | 0.136 % | ≥ 0.0126 %: error_estimate_pct against 0.5 x the true error | spec criterion | gate test | pass |
| 0.3b-honest pair s 0.4 | the Cohn cases' exact Z0 (both modes of a pair) (`test_si_xsection_accuracy.py`) | 0.148 % | ≥ 0.00189 %: error_estimate_pct against 0.5 x the true error | spec criterion | gate test | pass |
| 0.3b-honest single w 0.2 | the Cohn cases' exact Z0 (both modes of a pair) (`test_si_xsection_accuracy.py`) | 0.112 % | ≥ 0.0111 %: error_estimate_pct against 0.5 x the true error | spec criterion | gate test | pass |
| 0.3b-honest single w 0.35 | the Cohn cases' exact Z0 (both modes of a pair) (`test_si_xsection_accuracy.py`) | 0.0966 % | ≥ 0.00319 %: error_estimate_pct against 0.5 x the true error | spec criterion | gate test | pass |
| 0.3b-honest single w 0.6 | the Cohn cases' exact Z0 (both modes of a pair) (`test_si_xsection_accuracy.py`) | 0.0636 % | ≥ 0.00317 %: error_estimate_pct against 0.5 x the true error | spec criterion | gate test | pass |
| 0.3b-no-reference an isolated trace, no reference conductor | an isolated trace (no reference conductor) (`test_si_xsection_accuracy.py`) | holds | exact (flagged no reference, no Z0) | analytic | gate test | pass |
| 0.4a-keywords I-V tables | each keyword of the 0.6 subset from an inline fixture (invented values; IBIS 8.0) (`test_si_ibis_parser.py`) | holds | exact | analytic | gate test | pass |
| 0.4a-keywords V-T waveforms | each keyword of the 0.6 subset from an inline fixture (invented values; IBIS 8.0) (`test_si_ibis_parser.py`) | holds | exact | analytic | gate test | pass |
| 0.4a-keywords [Component], [Package], [Pin] | each keyword of the 0.6 subset from an inline fixture (invented values; IBIS 8.0) (`test_si_ibis_parser.py`) | holds | exact | analytic | gate test | pass |
| 0.4a-keywords [Define Package Model], three matrix formats | each keyword of the 0.6 subset from an inline fixture (invented values; IBIS 8.0) (`test_si_ibis_parser.py`) | holds | exact | analytic | gate test | pass |
| 0.4a-keywords [Model Selector] | each keyword of the 0.6 subset from an inline fixture (invented values; IBIS 8.0) (`test_si_ibis_parser.py`) | holds | exact | analytic | gate test | pass |
| 0.4a-keywords [Model Spec] | each keyword of the 0.6 subset from an inline fixture (invented values; IBIS 8.0) (`test_si_ibis_parser.py`) | holds | exact | analytic | gate test | pass |
| 0.4a-keywords [Model] scalars and corners | each keyword of the 0.6 subset from an inline fixture (invented values; IBIS 8.0) (`test_si_ibis_parser.py`) | holds | exact | analytic | gate test | pass |
| 0.4a-keywords [Ramp] | each keyword of the 0.6 subset from an inline fixture (invented values; IBIS 8.0) (`test_si_ibis_parser.py`) | holds | exact | analytic | gate test | pass |
| 0.4a-keywords header and free-text keywords | each keyword of the 0.6 subset from an inline fixture (invented values; IBIS 8.0) (`test_si_ibis_parser.py`) | holds | exact | analytic | gate test | pass |
| 0.4a-malformed bad number | malformed inputs give the specified errors (both C_comp forms: stored, with an info diagnostic, as amended) (`test_si_ibis_parser.py`) | holds | exact | analytic | gate test | pass |
| 0.4a-malformed both C_comp forms (an info diagnostic) | malformed inputs give the specified errors (both C_comp forms: stored, with an info diagnostic, as amended) (`test_si_ibis_parser.py`) | holds | exact | analytic | gate test | pass |
| 0.4a-malformed row count over the limit | malformed inputs give the specified errors (both C_comp forms: stored, with an info diagnostic, as amended) (`test_si_ibis_parser.py`) | holds | exact | analytic | gate test | pass |
| 0.4a-malformed unknown matrix type and other matrix errors | malformed inputs give the specified errors (both C_comp forms: stored, with an info diagnostic, as amended) (`test_si_ibis_parser.py`) | holds | exact | analytic | gate test | pass |
| 0.4b-a max, both edges and fixtures | each V-T table of the synthetic file into its own fixture (consistency, true by construction) (`test_si_ibis_driver.py`) | 1.84e-05 of the swing | ≤ 0.01 of the swing: 1 % of the table's swing | spec criterion | gate test | pass |
| 0.4b-a min, both edges and fixtures | each V-T table of the synthetic file into its own fixture (consistency, true by construction) (`test_si_ibis_driver.py`) | 4.16e-06 of the swing | ≤ 0.01 of the swing: 1 % of the table's swing | spec criterion | gate test | pass |
| 0.4b-a typ, both edges and fixtures | each V-T table of the synthetic file into its own fixture (consistency, true by construction) (`test_si_ibis_driver.py`) | 9.19e-06 of the swing | ≤ 0.01 of the swing: 1 % of the table's swing | spec criterion | gate test | pass |
| 0.4b-b-ramp max, both edges | 20-80 % dV/dt into the [Ramp] load against the file's [Ramp] (non-circular) (`test_si_ibis_driver.py`) | 8.18e-06 | ≤ 0.0315: relative; the sampling-step tolerance of the test docstring | analytic | gate test | pass |
| 0.4b-b-ramp min, both edges | 20-80 % dV/dt into the [Ramp] load against the file's [Ramp] (non-circular) (`test_si_ibis_driver.py`) | 2.41e-06 | ≤ 0.0145: relative; the sampling-step tolerance of the test docstring | analytic | gate test | pass |
| 0.4b-b-ramp typ, both edges | 20-80 % dV/dt into the [Ramp] load against the file's [Ramp] (non-circular) (`test_si_ibis_driver.py`) | 4.97e-06 | ≤ 0.0218: relative; the sampling-step tolerance of the test docstring | analytic | gate test | pass |
| 0.4b-b-kukd max, both edges | recovered Ku/Kd against the truth (tests/si_refs/ibis_truth.py) (`test_si_ibis_driver.py`) | 0.000369 | ≤ 0.02: 2 % of full scale | spec criterion | gate test | pass |
| 0.4b-b-kukd min, both edges | recovered Ku/Kd against the truth (tests/si_refs/ibis_truth.py) (`test_si_ibis_driver.py`) | 0.000219 | ≤ 0.02: 2 % of full scale | spec criterion | gate test | pass |
| 0.4b-b-kukd typ, both edges | recovered Ku/Kd against the truth (tests/si_refs/ibis_truth.py) (`test_si_ibis_driver.py`) | 0.000276 | ≤ 0.02: 2 % of full scale | spec criterion | gate test | pass |
| 0.4b-d-h-half ramp_only, every corner | C_comp under trapezoidal integration, h against h/2 (`test_si_ibis_driver.py`) | 0.000175 of the swing | ≤ 0.01 of the swing: 1 % of the swing | spec criterion | gate test | pass |
| 0.4b-d-h-half two_waveforms_cut_edge, every corner | C_comp under trapezoidal integration, h against h/2 (`test_si_ibis_driver.py`) | 0.000534 of the swing | ≤ 0.01 of the swing: 1 % of the swing | spec criterion | gate test | pass |
| 0.4b-d-flips ramp_only, every corner | C_comp current after the BE steps, the truth's Ku/Kd (`test_si_ibis_driver.py`) | 1 | ≤ 4: longest run of sign flips | spec criterion | gate test | pass |
| 0.4b-d-flips two_waveforms_cut_edge, every corner | C_comp current after the BE steps, the truth's Ku/Kd (`test_si_ibis_driver.py`) | 1 | ≤ 4: longest run of sign flips | spec criterion | gate test | pass |
| 0.4b-d-burst ramp_only, every corner | C_comp current bursts, the extracted Ku/Kd (`test_si_ibis_driver.py`) | 0.000439 of the swing | ≤ 0.01 of the swing: voltage effect a h / C_comp, 1 % of the swing | spec criterion | gate test | pass |
| 0.4b-d-burst two_waveforms_cut_edge, every corner | C_comp current bursts, the extracted Ku/Kd (`test_si_ibis_driver.py`) | 0.000222 of the swing | ≤ 0.01 of the swing: voltage effect a h / C_comp, 1 % of the swing | spec criterion | gate test | pass |
| 0.4b-can-fail gate (b) with Ku and Kd swapped | gates (b) and (d) with a deliberate fault (`test_si_ibis_driver.py`) | holds | exact (the gate fails) | analytic | gate test | pass |
| 0.4b-can-fail gate (b) with the same-named C_comp column | gates (b) and (d) with a deliberate fault (`test_si_ibis_driver.py`) | holds | exact (the gate fails) | analytic | gate test | pass |
| 0.4b-can-fail gate (d) at h = 3 C_comp R_load | gates (b) and (d) with a deliberate fault (`test_si_ibis_driver.py`) | holds | exact (the gate fails) | analytic | gate test | pass |
| 0.5-lattice matched, ideal step | ngspice on the 0.1b lattice cases, max step the native h (`test_si_ngspice_oracle.py`) | 3.52e-14 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-lattice matched, ramped source | ngspice on the 0.1b lattice cases, max step the native h (`test_si_ngspice_oracle.py`) | 1.03e-15 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-lattice parallel_termination, ideal step | ngspice on the 0.1b lattice cases, max step the native h (`test_si_ngspice_oracle.py`) | 5.86e-14 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-lattice parallel_termination, ramped source | ngspice on the 0.1b lattice cases, max step the native h (`test_si_ngspice_oracle.py`) | 1.72e-15 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-lattice rs10_rl100, ideal step | ngspice on the 0.1b lattice cases, max step the native h (`test_si_ngspice_oracle.py`) | 7.81e-14 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-lattice rs10_rl100, ramped source | ngspice on the 0.1b lattice cases, max step the native h (`test_si_ngspice_oracle.py`) | 2.3e-15 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-lattice rs25_open, ideal step | ngspice on the 0.1b lattice cases, max step the native h (`test_si_ngspice_oracle.py`) | 9.38e-14 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-lattice rs25_open, ramped source | ngspice on the 0.1b lattice cases, max step the native h (`test_si_ngspice_oracle.py`) | 2.96e-15 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-lattice rs25_short, ideal step | ngspice on the 0.1b lattice cases, max step the native h (`test_si_ngspice_oracle.py`) | 4.21e-14 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-lattice rs25_short, ramped source | ngspice on the 0.1b lattice cases, max step the native h (`test_si_ngspice_oracle.py`) | 1.68e-15 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-lattice series_termination_open, ideal step | ngspice on the 0.1b lattice cases, max step the native h (`test_si_ngspice_oracle.py`) | 7.03e-14 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-lattice series_termination_open, ramped source | ngspice on the 0.1b lattice cases, max step the native h (`test_si_ngspice_oracle.py`) | 2.07e-15 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-coupled FEM coupled microstrip | ngspice on the 0.2 two-line cases (`test_si_ngspice_oracle.py`) | 0.000366 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-coupled analytic coupler | ngspice on the 0.2 two-line cases (`test_si_ngspice_oracle.py`) | 1.13e-12 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-coupled asymmetric pair | ngspice on the 0.2 two-line cases (`test_si_ngspice_oracle.py`) | 0.00464 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-driver synthetic driver into its fixtures, every corner | ngspice on the 0.4b synthetic driver (`test_si_ngspice_oracle.py`) | 1.69e-05 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-driver two-edge driver, file, every corner | ngspice on the 0.4b synthetic driver (`test_si_ngspice_oracle.py`) | 0.00114 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-driver two-edge driver, non_uniform, every corner | ngspice on the 0.4b synthetic driver (`test_si_ngspice_oracle.py`) | 0.00155 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every sample | spec criterion | gate test | pass |
| 0.5-can-fail broken export or engine | the oracle gates with a deliberate fault (`test_si_ngspice_oracle.py`) | holds | exact (the gate fails) | analytic | gate test | pass |
| 0.5-exporter-safety grammar check | the exporter rejects or escapes node names, never emits a forbidden command (`test_si_ngspice_oracle.py`) | holds | exact | analytic | gate test | pass |
| 0.5-exporter-safety injection attempt | the exporter rejects or escapes node names, never emits a forbidden command (`test_si_ngspice_oracle.py`) | holds | exact | analytic | gate test | pass |
| 0.5-exporter-safety node names rebuilt, no forbidden command | the exporter rejects or escapes node names, never emits a forbidden command (`test_si_ngspice_oracle.py`) | holds | exact | analytic | gate test | pass |
| 0.6-functional the benchmark channel, one corner | the benchmark channel (tools/si_bench.py), one corner (`test_si_bench.py`) | holds | functional checks; the D1 time (< 5 s on the owner's Mac) is recorded in the G0 report, never asserted | recorded | gate test | pass |
| 1.1-board-values loss tangent and mask er given | synthetic .kicad_pcb text with loss tangent and mask er (`test_si_stackup.py`) | holds | exact (values and sources) | analytic | gate test | pass |
| 1.1-defaults every default cited, in its range | a missing value: the default with its citation and range, in the assumptions (`test_si_stackup.py`) | holds | exact | analytic | gate test | pass |
| 1.1-defaults missing values | a missing value: the default with its citation and range, in the assumptions (`test_si_stackup.py`) | holds | exact | analytic | gate test | pass |
| 1.2-length microstrip | path lengths of straight and arc geometry (`test_si_topology.py`) | 0 mm | ≤ 1e-09 mm: exact by construction | analytic | gate test | pass |
| 1.2-length straight + arcs (S-bend) | path lengths of straight and arc geometry (`test_si_topology.py`) | 7.11e-15 mm | ≤ 1e-09 mm: exact by construction | analytic | gate test | pass |
| 1.2-graph T branch | each synthetic board's graph (node and edge counts) (`test_si_topology.py`) | holds | exact | analytic | gate test | pass |
| 1.2-graph layer change through a via | each synthetic board's graph (node and edge counts) (`test_si_topology.py`) | holds | exact | analytic | gate test | pass |
| 1.2-graph series resistor | each synthetic board's graph (node and edge counts) (`test_si_topology.py`) | holds | exact | analytic | gate test | pass |
| 1.2-graph stripline | each synthetic board's graph (node and edge counts) (`test_si_topology.py`) | holds | exact | analytic | gate test | pass |
| 1.2-graph stub | each synthetic board's graph (node and edge counts) (`test_si_topology.py`) | holds | exact | analytic | gate test | pass |
| 1.2-issues no reference plane | the expected issues (`test_si_topology.py`) | holds | exact | analytic | gate test | pass |
| 1.2-trap blind via that does not reach | the trap boards are not connected (a through via is) (`test_si_topology.py`) | holds | exact | analytic | gate test | pass |
| 1.2-trap same xy, different layers | the trap boards are not connected (a through via is) (`test_si_topology.py`) | holds | exact | analytic | gate test | pass |
| 1.2-trap through via connects (control) | the trap boards are not connected (a through via is) (`test_si_topology.py`) | holds | exact | analytic | gate test | pass |
| 1.3-series-r series R between nets | series R between nets (`test_si_channel.py`) | holds | exact | analytic | gate test | pass |
| 1.3-unparseable blocking, the part named | an unparseable Value is a blocking error naming the part (`test_si_channel.py`) | holds | exact | analytic | gate test | pass |
| 1.3-parallel a genuine loop | an ambiguous parallel path is an issue (`test_si_channel.py`) | holds | exact | analytic | gate test | pass |
| 1.3-parallel two series parts in parallel | an ambiguous parallel path is an issue (`test_si_channel.py`) | holds | exact | analytic | gate test | pass |
| 1.3-not-confirmed every synthetic board | nothing marked confirmed by the proposal (`test_si_channel.py`) | holds | exact | analytic | gate test | pass |
| 1.4-sections layer change | the synthetic boards' sections (microstrip, stripline, layer change, no reference) (`test_si_sections.py`) | holds | exact (count, lengths to 1e-9 mm, layers; no reference marked) | analytic | gate test | pass |
| 1.4-sections microstrip | the synthetic boards' sections (microstrip, stripline, layer change, no reference) (`test_si_sections.py`) | holds | exact (count, lengths to 1e-9 mm, layers; no reference marked) | analytic | gate test | pass |
| 1.4-sections no reference marked | the synthetic boards' sections (microstrip, stripline, layer change, no reference) (`test_si_sections.py`) | holds | exact (count, lengths to 1e-9 mm, layers; no reference marked) | analytic | gate test | pass |
| 1.4-sections stripline | the synthetic boards' sections (microstrip, stripline, layer change, no reference) (`test_si_sections.py`) | holds | exact (count, lengths to 1e-9 mm, layers; no reference marked) | analytic | gate test | pass |
| 1.5-lordoftheohms V1/F.Cu SE 0.20 (mask) | LordOfTheOhms validated values with solder mask and trapezoidal etch (`test_si_extract.py`) | 0.0122 % | ≤ 0.5 %: \|Z error\| | spec criterion | gate test | pass |
| 1.5-lordoftheohms V1/F.Cu diff 0.17/0.27 (mask) | LordOfTheOhms validated values with solder mask and trapezoidal etch (`test_si_extract.py`) | 0.0325 % | ≤ 0.5 %: \|Z error\| | spec criterion | gate test | pass |
| 1.5-lordoftheohms V1/F.Cu diff 0.21/0.25 (mask) | LordOfTheOhms validated values with solder mask and trapezoidal etch (`test_si_extract.py`) | 0.0171 % | ≤ 0.5 %: \|Z error\| | spec criterion | gate test | pass |
| 1.5-lordoftheohms V7/masked trapezoid SE (F.Cu) | LordOfTheOhms validated values with solder mask and trapezoidal etch (`test_si_extract.py`) | 0.0508 % | ≤ 0.5 %: \|Z error\| | spec criterion | gate test | pass |
| 1.5-lordoftheohms V7/masked trapezoid diff + G (F.Cu) | LordOfTheOhms validated values with solder mask and trapezoidal etch (`test_si_extract.py`) | 0.0647 % | ≤ 0.5 %: \|Z error\| | spec criterion | gate test | pass |
| 1.5-lordoftheohms V7/outer CPWG 0.22 G 0.15 (mask) | LordOfTheOhms validated values with solder mask and trapezoidal etch (`test_si_extract.py`) | 0.0103 % | ≤ 0.5 %: \|Z error\| | spec criterion | gate test | pass |
| 1.5-lordoftheohms V7/outer SE 0.22 (mask) | LordOfTheOhms validated values with solder mask and trapezoidal etch (`test_si_extract.py`) | 0.0234 % | ≤ 0.5 %: \|Z error\| | spec criterion | gate test | pass |
| 1.5-lordoftheohms V7/outer diff 0.15/0.2 (mask) | LordOfTheOhms validated values with solder mask and trapezoidal etch (`test_si_extract.py`) | 0.0187 % | ≤ 0.5 %: \|Z error\| | spec criterion | gate test | pass |
| 1.5-lordoftheohms V7/outer diff 0.3/0.18 (mask) | LordOfTheOhms validated values with solder mask and trapezoidal etch (`test_si_extract.py`) | 0.0164 % | ≤ 0.5 %: \|Z error\| | spec criterion | gate test | pass |
| 1.5-lordoftheohms V7/trapezoid SE (In5) | LordOfTheOhms validated values with solder mask and trapezoidal etch (`test_si_extract.py`) | 0.0232 % | ≤ 0.5 %: \|Z error\| | spec criterion | gate test | pass |
| 1.5-lordoftheohms V7/trapezoid diff (In5) | LordOfTheOhms validated values with solder mask and trapezoidal etch (`test_si_extract.py`) | 0.0273 % | ≤ 0.5 %: \|Z error\| | spec criterion | gate test | pass |
| 1.5-cache a coppernicus version change | the extraction cache (`test_si_extract.py`) | holds | exact (a miss, a memory and a disk hit; a miss after a version or material change) | analytic | gate test | pass |
| 1.5-cache a extractor version change | the extraction cache (`test_si_extract.py`) | holds | exact (a miss, a memory and a disk hit; a miss after a version or material change) | analytic | gate test | pass |
| 1.5-cache a material change | the extraction cache (`test_si_extract.py`) | holds | exact (a miss, a memory and a disk hit; a miss after a version or material change) | analytic | gate test | pass |
| 1.5-cache a mesher version change | the extraction cache (`test_si_extract.py`) | holds | exact (a miss, a memory and a disk hit; a miss after a version or material change) | analytic | gate test | pass |
| 1.5-cache a miss, then a memory and a disk hit | the extraction cache (`test_si_extract.py`) | holds | exact (a miss, a memory and a disk hit; a miss after a version or material change) | analytic | gate test | pass |
| 1.5-floating a two-piece floating island, the identical mesh | a floating conductor against the same geometry with Q_f = 0 imposed, on the identical mesh (`test_si_extract.py`) | holds | C, C0 and V_f equal to 1e-9 relative (an identity, global constraint 9) | analytic | gate test | pass |
| 1.6a-coax C | Johnson's coax.mcd worked example (Z0, C, delay per inch) (`test_si_discontinuities.py`) | 0.00216 | ≤ 0.00219: relative; the worksheet's rounding and coefficients | spec criterion | gate test | pass |
| 1.6a-coax Z0 | Johnson's coax.mcd worked example (Z0, C, delay per inch) (`test_si_discontinuities.py`) | 0.00069 | ≤ 0.000698: relative; the worksheet's rounding and coefficients | spec criterion | gate test | pass |
| 1.6a-coax delay | Johnson's coax.mcd worked example (Z0, C, delay per inch) (`test_si_discontinuities.py`) | 6.23e-05 | ≤ 8.42e-05: relative; the worksheet's rounding and coefficients | spec criterion | gate test | pass |
| 1.6a-via-l 0.4 mm via, 1.6 mm board | TI SLYP173 p. 5-4 (secondary source applying J&G): ~1.2 nH (`test_si_discontinuities.py`) | 7.23e-12 H | ≤ 5e-11 H: two significant figures | spec criterion | gate test | pass |
| 1.6a-via-c 0.8 mm pad, 1.6 mm clearance | TI SLYP173 p. 5-4 (secondary source applying J&G): ~0.4 pF (`test_si_discontinuities.py`) | 5.54e-16 F | ≤ 5e-14 F: one significant figure | spec criterion | gate test | pass |
| 1.6a-plate 0.010 in apart, er 4.5 | Johnson's capac.mcd: 100 pF/in^2 (`test_si_discontinuities.py`) | 1.2e-12 F | ≤ 5e-12 F: two significant figures | spec criterion | gate test | pass |
| 1.6a-pad-fringing Kirchhoff disk vs Love's exact disk | Kirchhoff's disk against the exact disk (Love's equation) (`test_si_discontinuities.py`) | holds | the table's 4 decimals | spec criterion | gate test | pass |
| 1.6a-slot form and constant | J&G slot form 0.197 nH/mm D ln(D/W): no worked example (HSDD p. 194 not consulted); the independent PEEC check is row X4 (`test_si_discontinuities.py`) | holds | exact (form and constant only) | recorded | gate test | pass |
| 1.6a-validity pad a/h | validity-limit warnings emitted (`test_si_discontinuities.py`) | holds | exact | analytic | gate test | pass |
| 1.6a-validity slot | validity-limit warnings emitted (`test_si_discontinuities.py`) | holds | exact | analytic | gate test | pass |
| 1.6a-validity stub TE11 | validity-limit warnings emitted (`test_si_discontinuities.py`) | holds | exact | analytic | gate test | pass |
| 1.6a-validity via | validity-limit warnings emitted (`test_si_discontinuities.py`) | holds | exact | analytic | gate test | pass |
| 1.6b-boards closed slot | synthetic boards: the expected discontinuities (`test_si_discontinuities.py`) | holds | exact | analytic | gate test | pass |
| 1.6b-boards every region of every synthetic board | synthetic boards: the expected discontinuities (`test_si_discontinuities.py`) | holds | exact | analytic | gate test | pass |
| 1.6b-boards stripline vias, stubs, reference changes | synthetic boards: the expected discontinuities (`test_si_discontinuities.py`) | holds | exact | analytic | gate test | pass |
| 1.6b-warnings validity limits at f_max | synthetic boards: the expected warnings (`test_si_discontinuities.py`) | holds | exact | analytic | gate test | pass |
| 1.6b-warnings via without reference copper | synthetic boards: the expected warnings (`test_si_discontinuities.py`) | holds | exact | analytic | gate test | pass |
| 1.7-roundtrip every key | load, save, load of every si: key (`test_si_project.py`) | holds | exact (equal) | analytic | gate test | pass |
| 1.7-unknown-key every level of si: | an unknown key at any level is an error naming it (`test_si_project.py`) | holds | exact | analytic | gate test | pass |
| 1.7-examples every example project | the example projects load and save byte-identical (`test_si_project.py`) | holds | exact (same bytes) | analytic | gate test | pass |
| 1.8-json-shape si extract --json | the si extract document's shape, a unit in every key name (`test_si_cli.py`) | holds | exact | analytic | gate test | pass |
| 1.8-exit-codes si extract: verdict to exit code | si extract and si propose exit codes; the examples' pass/fail pair (E8) (`test_si_cli.py`) | holds | exact | analytic | gate test | pass |
| 1.8-exit-codes si propose errors exit 2 | si extract and si propose exit codes; the examples' pass/fail pair (E8) (`test_si_cli.py`) | holds | exact | analytic | gate test | pass |
| 1.8-exit-codes the SI examples: relaxed 0, tight 1 | si extract and si propose exit codes; the examples' pass/fail pair (E8) (`test_si_cli.py`) | holds | exact | analytic | gate test | pass |
| 1.8-same-numbers si extract | si extract: the same numbers from the service and the CLI (`test_si_cli.py`) | holds | exact | analytic | gate test | pass |
| 2.1-dc every probe | the t = 0 operating point = the resistive divider computed by hand from the board's geometry (`test_si_build.py`) | 1.65e-13 V | ≤ 1.18e-09 V: 1e-9 relative (exact by construction) | analytic | gate test | pass |
| 2.1-front-exact x 0.01 | lossy line between matched ends: first-arrival plateau = (1 + x/N)^-N (`test_si_build.py`) | 4.44e-16 of V/2 | ≤ 9.9e-10 of V/2: 1e-9 relative (exact algebra once the edge has passed) | analytic | gate test | pass |
| 2.1-front-exact x 0.1 | lossy line between matched ends: first-arrival plateau = (1 + x/N)^-N (`test_si_build.py`) | 8.77e-15 of V/2 | ≤ 9.05e-10 of V/2: 1e-9 relative (exact algebra once the edge has passed) | analytic | gate test | pass |
| 2.1-front-exact x 0.5 | lossy line between matched ends: first-arrival plateau = (1 + x/N)^-N (`test_si_build.py`) | 3.15e-14 of V/2 | ≤ 6.08e-10 of V/2: 1e-9 relative (exact algebra once the edge has passed) | analytic | gate test | pass |
| 2.1-front-bound x 0.01 | the same plateau vs exp(-x) (`test_si_build.py`) | 4.97e-05 relative | ≤ 5e-05 relative: x^2/(2N) (the subsection criterion) | analytic | gate test | pass |
| 2.1-front-bound x 0.1 | the same plateau vs exp(-x) (`test_si_build.py`) | 0.000497 relative | ≤ 0.0005 relative: x^2/(2N) (the subsection criterion) | analytic | gate test | pass |
| 2.1-front-bound x 0.5 | the same plateau vs exp(-x) (`test_si_build.py`) | 0.00249 relative | ≤ 0.0025 relative: x^2/(2N) (the subsection criterion) | analytic | gate test | pass |
| 2.1-ngspice-line x 0.1, R_load 50 ohm | ngspice LTRA line (R, L, C, G = 0), max step h (`test_si_build.py`) | 0.00433 of the swing | ≤ 0.0105 of the swing: 1 % of the swing (0.5 precedent) + x^2/(2N) | spec criterion | gate test | pass |
| 2.1-ngspice-line x 0.5, R_load 1e+06 ohm | ngspice LTRA line (R, L, C, G = 0), max step h (`test_si_build.py`) | 0.00374 of the swing | ≤ 0.0125 of the swing: 1 % of the swing (0.5 precedent) + x^2/(2N) | spec criterion | gate test | pass |
| 2.1-ngspice-line x 0.5, R_load 50 ohm | ngspice LTRA line (R, L, C, G = 0), max step h (`test_si_build.py`) | 0.00282 of the swing | ≤ 0.0125 of the swing: 1 % of the swing (0.5 precedent) + x^2/(2N) | spec criterion | gate test | pass |
| 2.1-short-merged 0.01 mm piece | the same channel with every section a line (`test_si_build.py`) | 0.00185 of the swing | ≤ 0.00655 of the swing: eps/2 (the merge bound) + both runs' h vs h/2 differences | analytic | gate test | pass |
| 2.1-short-kept 0.5 mm of 0.1 mm track | a short mismatched section kept as a line: the shortest line delay (`test_si_build.py`) | 2.83e-12 s | ≥ 2.5e-13 s: at least eps t_r / 4 (the derived floor; the step equals its delay exactly) | analytic | gate test | pass |
| 2.1-ngspice-branch T branch | T branch vs ngspice LTRA lines of the nominal centre-to-centre lengths (`test_si_build.py`) | 0.00803 of the swing | ≤ 0.01 of the swing: 1 % of the swing (0.5 precedent) + the subsection bound | spec criterion | gate test | pass |
| 2.1-branch-lattice driver | lattice plateaus of a matched T (tests/si_refs/lattice): V/2 then V/3 at the driver, V/3 at the receivers (`test_si_build.py`) | 0.000369 of the swing | ≤ 0.01 of the swing: 1 % of the swing + the subsection bound | spec criterion | gate test | pass |
| 2.1-branch-lattice receivers | lattice plateaus of a matched T (tests/si_refs/lattice): V/2 then V/3 at the driver, V/3 at the receivers (`test_si_build.py`) | 0.000245 of the swing | ≤ 0.01 of the swing: 1 % of the swing + the subsection bound | spec criterion | gate test | pass |
| 2.1-refusals loop arm | an issue naming the part or arm and no circuit (`test_si_build.py`) | holds | exact | analytic | gate test | pass |
| 2.1-refusals series C | an issue naming the part or arm and no circuit (`test_si_build.py`) | holds | exact | analytic | gate test | pass |
| 2.1-refusals shunt without rail_v | an issue naming the part or arm and no circuit (`test_si_build.py`) | holds | exact | analytic | gate test | pass |
| 2.1-refusals unconfirmed part | an issue naming the part or arm and no circuit (`test_si_build.py`) | holds | exact | analytic | gate test | pass |
| 2.2-accuracy line-matched | exact oracles (lattice line_voltage_v, rc_step_v, series_rlc_step), non-commensurate delays (`test_si_solve.py`) | 0.287 % of the swing | ≤ 1 % of the swing: 1 % of the swing (spec A3) | spec criterion | gate test | pass |
| 2.2-accuracy line-open | exact oracles (lattice line_voltage_v, rc_step_v, series_rlc_step), non-commensurate delays (`test_si_solve.py`) | 0.765 % of the swing | ≤ 1 % of the swing: 1 % of the swing (spec A3) | spec criterion | gate test | pass |
| 2.2-accuracy line-series | exact oracles (lattice line_voltage_v, rc_step_v, series_rlc_step), non-commensurate delays (`test_si_solve.py`) | 0.725 % of the swing | ≤ 1 % of the swing: 1 % of the swing (spec A3) | spec criterion | gate test | pass |
| 2.2-accuracy line-short | exact oracles (lattice line_voltage_v, rc_step_v, series_rlc_step), non-commensurate delays (`test_si_solve.py`) | 0.644 % of the swing | ≤ 1 % of the swing: 1 % of the swing (spec A3) | spec criterion | gate test | pass |
| 2.2-accuracy rc | exact oracles (lattice line_voltage_v, rc_step_v, series_rlc_step), non-commensurate delays (`test_si_solve.py`) | 0.452 % of the swing | ≤ 1 % of the swing: 1 % of the swing (spec A3) | spec criterion | gate test | pass |
| 2.2-accuracy rlc-zeta-0.3 | exact oracles (lattice line_voltage_v, rc_step_v, series_rlc_step), non-commensurate delays (`test_si_solve.py`) | 0.36 % of the swing | ≤ 1 % of the swing: 1 % of the swing (spec A3) | spec criterion | gate test | pass |
| 2.2-honest 0.1c blind case h 4.7 ps | the true error on the same oracles and the 0.1c blind case (`test_si_solve.py`) | 0.0414 V | ≥ 0.0107 V: at least 0.5 x the true error (the 0.3b honest-estimate precedent) | measured in M0-M1 | gate test | pass |
| 2.2-honest 0.1c blind case h 5 ps | the true error on the same oracles and the 0.1c blind case (`test_si_solve.py`) | 0.0305 V | ≥ 3.11e-15 V: at least 0.5 x the true error (the 0.3b honest-estimate precedent) | measured in M0-M1 | gate test | pass |
| 2.2-honest line-matched | the true error on the same oracles and the 0.1c blind case (`test_si_solve.py`) | 0.00394 V | ≥ 0.00143 V: at least 0.5 x the true error (the 0.3b honest-estimate precedent) | measured in M0-M1 | gate test | pass |
| 2.2-honest line-open | the true error on the same oracles and the 0.1c blind case (`test_si_solve.py`) | 0.00765 V | ≥ 0.00382 V: at least 0.5 x the true error (the 0.3b honest-estimate precedent) | measured in M0-M1 | gate test | pass |
| 2.2-honest line-series | the true error on the same oracles and the 0.1c blind case (`test_si_solve.py`) | 0.00573 V | ≥ 0.00362 V: at least 0.5 x the true error (the 0.3b honest-estimate precedent) | measured in M0-M1 | gate test | pass |
| 2.2-honest line-short | the true error on the same oracles and the 0.1c blind case (`test_si_solve.py`) | 0.00525 V | ≥ 0.00322 V: at least 0.5 x the true error (the 0.3b honest-estimate precedent) | measured in M0-M1 | gate test | pass |
| 2.2-honest rc | the true error on the same oracles and the 0.1c blind case (`test_si_solve.py`) | 0.00332 V | ≥ 0.00226 V: at least 0.5 x the true error (the 0.3b honest-estimate precedent) | measured in M0-M1 | gate test | pass |
| 2.2-honest rlc-zeta-0.3 | the true error on the same oracles and the 0.1c blind case (`test_si_solve.py`) | 0.00266 V | ≥ 0.0018 V: at least 0.5 x the true error (the 0.3b honest-estimate precedent) | measured in M0-M1 | gate test | pass |
| 2.2-tau-min RC | analytic time constant (RC; C/g) (`test_si_solve.py`) | 0 relative | ≤ 1e-09 relative: 1e-9 relative (exact eigenvalue) | analytic | gate test | pass |
| 2.2-tau-min table conductance into C | analytic time constant (RC; C/g) (`test_si_solve.py`) | 1.29e-16 relative | ≤ 1e-09 relative: 1e-9 relative (exact eigenvalue) | analytic | gate test | pass |
| 2.2-ringing h/tau = 6 flagged | a case forced to h/tau = 6, and a physical damped ring (series RLC, zeta 0.1) (`test_si_solve.py`) | holds | exact (flagged / not flagged) | analytic | gate test | pass |
| 2.2-ringing physical ring (zeta 0.1) not flagged | a case forced to h/tau = 6, and a physical damped ring (series RLC, zeta 0.1) (`test_si_solve.py`) | holds | exact (flagged / not flagged) | analytic | gate test | pass |
| 2.2-budget one pair allowed | a budget allowing one pair: within_target False with the warning (`test_si_solve.py`) | holds | exact | analytic | gate test | pass |
| 2.2-start-step no line | rule B: h0 = min(t_r/20, shortest line delay); a pad C does not lower it; no line gives t_r/20 (`test_si_solve.py`) | 0 relative | ≤ 1e-12 relative: exact by construction (global constraint 9) | analytic | gate test | pass |
| 2.2-start-step pad C between lines, limited by the line 'T2' | rule B: h0 = min(t_r/20, shortest line delay); a pad C does not lower it; no line gives t_r/20 (`test_si_solve.py`) | 0 relative | ≤ 1e-09 relative: exact by construction (global constraint 9) | analytic | gate test | pass |
| 2.2-start-step pad C between lines, limited by the rise time | rule B: h0 = min(t_r/20, shortest line delay); a pad C does not lower it; no line gives t_r/20 (`test_si_solve.py`) | 0 relative | ≤ 1e-09 relative: exact by construction (global constraint 9) | analytic | gate test | pass |
| 2.2-reference branched | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.443 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference ibis-driver | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.038 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference ibis-max-pad-c | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.172 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference ibis-via-0.15mm | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.0385 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference ibis-via-0.4mm | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.039 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference long-via | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.218 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference long-via-with-stub | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.271 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference pad-c-h0/tau-10 | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.505 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference pad-c-h0/tau-3 | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.355 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference pad-c-h0/tau-6 | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.282 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference pad-c-via-pi | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.451 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference plain-line | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.118 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference series-r-driver | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.183 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference short-via-h0/tau-10 | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.304 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference short-via-h0/tau-3 | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.385 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference short-via-h0/tau-5 | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.568 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
| 2.2-reference strong-driver-pad-c | a fine-step reference run of the same circuit (h_ref <= min(h0/16, tau_min/8), converged within 0.1 % of the swing) (`test_si_solve.py`) | 0.157 % of the swing | ≤ 0.99 % of the swing: 0.99 % of the swing (spec A3's 1 % less the reference's 0.1 %) | spec criterion | gate test | pass |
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
| 2.5-verdict-sources IBIS Vinh/Vinl and [Model Spec] | spec D8: each source path gives its verdict and names its source (`test_si_verdicts.py`) | holds | exact | analytic | gate test | pass |
| 2.5-verdict-sources JESD8 preset | spec D8: each source path gives its verdict and names its source (`test_si_verdicts.py`) | holds | exact | analytic | gate test | pass |
| 2.5-verdict-sources user thresholds and limits | spec D8: each source path gives its verdict and names its source (`test_si_verdicts.py`) | holds | exact | analytic | gate test | pass |
| 2.5-not-judged thresholds absent | spec D8 refinement: absent thresholds give not_judged with the exact reason (`test_si_verdicts.py`) | holds | exact | analytic | gate test | pass |
| 2.8-r-dc w 0.2 mm, t 0.035 mm | R_dc of a rectangle = rho / (w t) (`test_si_loss.py`) | 0 relative | ≤ 1e-09 relative: exact by construction (global constraint 9) | analytic | gate test | pass |
| 2.8-coax-r f_k 1e+08 Hz | coax: perturbational R' vs the exact R_s / (2 pi) (1/a + 1/b) (`test_si_loss.py`) | 2.28e-06 ohm/m | ≤ 9.46e-05 ohm/m: the estimate's own reported error + the 720-gons' offset (follow-up ruling 4) | analytic | gate test | pass |
| 2.8-coax-r f_k 1e+09 Hz | coax: perturbational R' vs the exact R_s / (2 pi) (1/a + 1/b) (`test_si_loss.py`) | 7.21e-06 ohm/m | ≤ 0.000299 ohm/m: the estimate's own reported error + the 720-gons' offset (follow-up ruling 4) | analytic | gate test | pass |
| 2.8-microstrip-error t_r 0.3 ns | microstrip at t_r 1 ns and 0.3 ns: the reported error of R' (`test_si_loss.py`) | 0.776 ohm/m | ≤ 2.84 ohm/m: 10 % of R' (follow-up ruling 4) | analytic | gate test | pass |
| 2.8-microstrip-error t_r 1 ns | microstrip at t_r 1 ns and 0.3 ns: the reported error of R' (`test_si_loss.py`) | 0.425 ohm/m | ≤ 1.56 ohm/m: 10 % of R' (follow-up ruling 4) | analytic | gate test | pass |
| 2.8-wheeler coax, f_k 1 MHz | Wheeler's incremental-inductance rule on the coax at 1 MHz (`test_si_loss.py`) | 0.0197 ohm/m | ≤ 0.0261 ohm/m: both errors + the two methods' exact second-order difference | analytic | gate test | pass |
| 2.8-alpha-d coax | homogeneous medium: alpha_d = pi f sqrt(eps_r) tan_d / c (`test_si_loss.py`) | 6.07e-13 relative | ≤ 1e-09 relative: exact by construction (global constraint 9) | analytic | gate test | pass |
| 2.8-warning 0.9 L* quiet, 1.1 L* warns | two channels either side of the threshold length derived from the formula (`test_si_loss.py`) | holds | exact (no warning / warning) | analytic | gate test | pass |
| P-roundtrip every transient key, load-save-load | load, save, load of every transient key (`test_si_project.py`) | holds | exact (equal) | analytic | gate test | pass |
| P-errors a driver with simple and model | an invalid key or value gives an error with a hint (`test_si_project.py`) | holds | exact | analytic | gate test | pass |
| P-errors an unknown key at every level | an invalid key or value gives an error with a hint (`test_si_project.py`) | holds | exact | analytic | gate test | pass |
| P-errors shunt to a non-reference net without rail_v | an invalid key or value gives an error with a hint (`test_si_project.py`) | holds | exact | analytic | gate test | pass |
| P-errors timestep_factor > 1 and the other option values | an invalid key or value gives an error with a hint (`test_si_project.py`) | holds | exact | analytic | gate test | pass |
| P-errors unknown preset | an invalid key or value gives an error with a hint (`test_si_project.py`) | holds | exact | analytic | gate test | pass |
| P-no-si a file without si: | a file without si: loads unchanged (`test_si_project.py`) | holds | exact | analytic | gate test | pass |
| P-save-refuses an invalid state | save refuses a state load would refuse, and writes nothing (`test_si_project.py`) | holds | exact | analytic | gate test | pass |
| 2.6-same-numbers the SI examples | service, CLI and MCP on the SI examples (one code path) (`test_si_cli.py`) | holds | exact (every number equal) | analytic | gate test | pass |
| 2.6-exit-codes a broken project 2 | si solve: tight 1, relaxed 0, no threshold 3, broken project 2 (`test_si_cli.py`) | holds | exact | analytic | gate test | pass |
| 2.6-exit-codes pass 0, fail 1, no threshold 3 | si solve: tight 1, relaxed 0, no threshold 3, broken project 2 (`test_si_cli.py`) | holds | exact | analytic | gate test | pass |
| 2.6-exit-codes the SI examples: tight 1, relaxed 0 | si solve: tight 1, relaxed 0, no threshold 3, broken project 2 (`test_si_cli.py`) | holds | exact | analytic | gate test | pass |
| 2.6-known-plateau example, driver pad | E4 M2 known answer: lattice plateaus of the built circuit's own elements (simple driver, one uniform line, open receiver) (`test_si_service.py`) | 3.41e-08 V | ≤ 0.00824 V: the 2.5 bounds + the corner's reported timestep error | analytic | gate test | pass |
| 2.6-known-plateau example, receiver | E4 M2 known answer: lattice plateaus of the built circuit's own elements (simple driver, one uniform line, open receiver) (`test_si_service.py`) | 5.25e-06 V | ≤ 0.00824 V: the 2.5 bounds + the corner's reported timestep error | analytic | gate test | pass |
| 2.6-known-plateau long, driver pad | E4 M2 known answer: lattice plateaus of the built circuit's own elements (simple driver, one uniform line, open receiver) (`test_si_service.py`) | 3.54e-09 V | ≤ 0.00839 V: the 2.5 bounds + the corner's reported timestep error | analytic | gate test | pass |
| 2.6-known-plateau long, receiver | E4 M2 known answer: lattice plateaus of the built circuit's own elements (simple driver, one uniform line, open receiver) (`test_si_service.py`) | 1.62e-05 V | ≤ 0.00839 V: the 2.5 bounds + the corner's reported timestep error | analytic | gate test | pass |
| 2.6-known-plateau microstrip, driver pad | E4 M2 known answer: lattice plateaus of the built circuit's own elements (simple driver, one uniform line, open receiver) (`test_si_service.py`) | 5.52e-08 V | ≤ 0.00846 V: the 2.5 bounds + the corner's reported timestep error | analytic | gate test | pass |
| 2.6-known-plateau microstrip, receiver | E4 M2 known answer: lattice plateaus of the built circuit's own elements (simple driver, one uniform line, open receiver) (`test_si_service.py`) | 5.21e-06 V | ≤ 0.00846 V: the 2.5 bounds + the corner's reported timestep error | analytic | gate test | pass |
| 2.6-known-delay example | E4 M2 known answer: 50 % pad-to-pad delay T + (f_r - f_d) t_r (`test_si_service.py`) | 4.14e-12 s | ≤ 6.01e-12 s: the 2.5 crossing bounds + the timestep error over the slopes + the pads' C time constants | analytic | gate test | pass |
| 2.6-known-delay long | E4 M2 known answer: 50 % pad-to-pad delay T + (f_r - f_d) t_r (`test_si_service.py`) | 9.69e-12 s | ≤ 1.21e-11 s: the 2.5 crossing bounds + the timestep error over the slopes + the pads' C time constants | analytic | gate test | pass |
| 2.6-known-delay microstrip | E4 M2 known answer: 50 % pad-to-pad delay T + (f_r - f_d) t_r (`test_si_service.py`) | 4.31e-12 s | ≤ 6.22e-12 s: the 2.5 crossing bounds + the timestep error over the slopes + the pads' C time constants | analytic | gate test | pass |
| 2.6-timestep-reported every corner of the closed-form channel | E4 M2: every corner reports its h vs h/2 error (`test_si_service.py`) | holds | exact (present, finite, consistent) | analytic | gate test | pass |
| 2.6-report every verdict with its source, the accuracy line | the HTML report's structure (`test_si_report.py`) | holds | exact | analytic | gate test | pass |
| 2.6-report one offline page, no external reference | the HTML report's structure (`test_si_report.py`) | holds | exact | analytic | gate test | pass |
| 2.6-plots decimation within the bound keeps every turn over 1 % of the swing | the interactive plots embed the document's own data (waveforms, thresholds, driver levels, Z0 sections, sweep runs), decimated within the stated bound (`test_si_plots.py`) | holds | exact | analytic | gate test | pass |
| 2.6-plots embedded Z0 sections equal the document's | the interactive plots embed the document's own data (waveforms, thresholds, driver levels, Z0 sections, sweep runs), decimated within the stated bound (`test_si_plots.py`) | holds | exact | analytic | gate test | pass |
| 2.6-plots embedded waveform samples equal the CSV | the interactive plots embed the document's own data (waveforms, thresholds, driver levels, Z0 sections, sweep runs), decimated within the stated bound (`test_si_plots.py`) | holds | exact | analytic | gate test | pass |
| 2.6-plots no external reference, no image | the interactive plots embed the document's own data (waveforms, thresholds, driver levels, Z0 sections, sweep runs), decimated within the stated bound (`test_si_plots.py`) | holds | exact | analytic | gate test | pass |
| 2.6-plots sweep overlay: nominal and each run, from the shared CSV | the interactive plots embed the document's own data (waveforms, thresholds, driver levels, Z0 sections, sweep runs), decimated within the stated bound (`test_si_plots.py`) | holds | exact | analytic | gate test | pass |
| 2.6-plots thresholds and levels equal the document's | the interactive plots embed the document's own data (waveforms, thresholds, driver levels, Z0 sections, sweep runs), decimated within the stated bound (`test_si_plots.py`) | holds | exact | analytic | gate test | pass |
| 2.6-plots-browser headless Chromium: no console error, hover readout, zoom, theme | a headless Chromium draws the plots: no console error, the hover readout, zoom and reset, the theme (`test_si_plots.py`) | holds | exact | analytic | gate test | pass |
| 2.7-ngspice si-line LINE | ngspice on the exported example channel, max step the native h (`test_si_export.py`) | 0.00171 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every native sample (0.5 precedent) | spec criterion | gate test | pass |
| 2.7-ngspice si-relaxed CLK | ngspice on the exported example channel, max step the native h (`test_si_export.py`) | 0.00307 of the swing | ≤ 0.01 of the swing: 1 % of the swing at every native sample (0.5 precedent) | spec criterion | gate test | pass |
| 2.7-safety the example channels | the 0.5 exporter-safety check on builder output (`test_si_export.py`) | holds | exact (no .control, shell, .include, absolute path) | analytic | gate test | pass |
| 3.2-mapping pin name to its [Pin] row and buffer | the synthetic .ibs/.pkg (tests/data/ibis) (`test_si_ibis_assembly.py`) | holds | exact (values read from the file text) | analytic | gate test | pass |
| 3.2-precedence [Package Model], then [Pin], then [Package] | the package precedence cases (`test_si_ibis_assembly.py`) | holds | exact | analytic | gate test | pass |
| 3.2-precedence the project's .pkg | the package precedence cases (`test_si_ibis_assembly.py`) | holds | exact | analytic | gate test | pass |
| 3.2-precedence the project's package model | the package precedence cases (`test_si_ibis_assembly.py`) | holds | exact | analytic | gate test | pass |
| 3.2-model-selector default and alternatives | [Model Selector] default and alternatives (a text variant of the synthetic file) (`test_si_ibis_assembly.py`) | holds | exact | analytic | gate test | pass |
| 3.2-thresholds Vinh/Vinl and [Model Spec] with citations | Vinh/Vinl and [Model Spec] values and citations (`test_si_ibis_assembly.py`) | holds | exact | analytic | gate test | pass |
| 3.2-pseudo-pin issue with candidates | a pseudo-pin file: an issue with the candidates (`test_si_ibis_assembly.py`) | holds | exact | analytic | gate test | pass |
| 3.5-round-trip import, list, resolve | import, list and resolve the synthetic files in a temporary library (`test_si_ibis_library.py`) | holds | exact | analytic | gate test | pass |
| 3.5-reimport same file again | re-import of the same file (`test_si_ibis_library.py`) | holds | exact (a no-op) | analytic | gate test | pass |
| 3.5-folder-once created once, on first need | the library folder (`test_si_ibis_library.py`) | holds | exact (created once, only on first need) | analytic | gate test | pass |
| 3.5-never-inside configured folder inside a project | the library is never inside a project or a repository (`test_si_ibis_library.py`) | holds | exact (refused) | analytic | gate test | pass |
| 3.5-never-inside default folder under a project | the library is never inside a project or a repository (`test_si_ibis_library.py`) | holds | exact (refused) | analytic | gate test | pass |
| 3.5-never-inside inside the analysed project or its repository | the library is never inside a project or a repository (`test_si_ibis_library.py`) | holds | exact (refused) | analytic | gate test | pass |
| 3.5-documents Linux (mocked) | the Documents folder per OS (each OS's lookup mocked; the real one on this OS) (`test_si_ibis_library.py`) | holds | exact | analytic | gate test | pass |
| 3.5-documents Windows (mocked) | the Documents folder per OS (each OS's lookup mocked; the real one on this OS) (`test_si_ibis_library.py`) | holds | exact | analytic | gate test | pass |
| 3.5-documents macOS (mocked) | the Documents folder per OS (each OS's lookup mocked; the real one on this OS) (`test_si_ibis_library.py`) | holds | exact | analytic | gate test | pass |
| 3.5-documents this OS (real lookup) | the Documents folder per OS (each OS's lookup mocked; the real one on this OS) (`test_si_ibis_library.py`) | holds | exact | analytic | gate test | pass |
| 3.5-path-shown si ibis list | si ibis list shows the library's path (`test_si_ibis_library.py`) | holds | exact | analytic | gate test | pass |
| 3.5-corrupted sha256 mismatch | a copy whose sha256 no longer matches (`test_si_ibis_library.py`) | holds | exact (detected at resolve) | analytic | gate test | pass |
| 3.5-env-override COPPERNICUS_IBIS_LIBRARY | COPPERNICUS_IBIS_LIBRARY wins over the setting and the default (`test_si_ibis_library.py`) | holds | exact | analytic | gate test | pass |
| 3.5-reexports 1.7 names through project | the 1.7 names still found through the project module (`test_si_ibis_library.py`) | holds | exact | analytic | gate test | pass |
| 3.5-windows-names reserved or invalid names, on every OS | Windows reserved and invalid file names, refused on every OS (`test_si_ibis_library.py`) | holds | exact | analytic | gate test | pass |
| 3.3-identity max | the direct 0.4b circuit of the same channel (same circuit: integration identity) (`test_si_ibis_production.py`) | 0 V | ≤ 3.46e-09 V: 1e-9 of the swing (exact by construction) | analytic | gate test | pass |
| 3.3-identity min | the direct 0.4b circuit of the same channel (same circuit: integration identity) (`test_si_ibis_production.py`) | 0 V | ≤ 3.14e-09 V: 1e-9 of the swing (exact by construction) | analytic | gate test | pass |
| 3.3-identity typ | the direct 0.4b circuit of the same channel (same circuit: integration identity) (`test_si_ibis_production.py`) | 0 V | ≤ 3.3e-09 V: 1e-9 of the swing (exact by construction) | analytic | gate test | pass |
| 3.3-gate-a max, both edges and fixtures | each V-T table of the synthetic file into its own fixture, through the production path (`test_si_ibis_production.py`) | 1.84e-05 of the swing | ≤ 0.01 of the swing: the approved 0.4b gate (a), 1 % of the table's swing | measured in M0-M1 | gate test | pass |
| 3.3-gate-a min, both edges and fixtures | each V-T table of the synthetic file into its own fixture, through the production path (`test_si_ibis_production.py`) | 4.16e-06 of the swing | ≤ 0.01 of the swing: the approved 0.4b gate (a), 1 % of the table's swing | measured in M0-M1 | gate test | pass |
| 3.3-gate-a typ, both edges and fixtures | each V-T table of the synthetic file into its own fixture, through the production path (`test_si_ibis_production.py`) | 9.19e-06 of the swing | ≤ 0.01 of the swing: the approved 0.4b gate (a), 1 % of the table's swing | measured in M0-M1 | gate test | pass |
| 3.3-corner-order max, typ, min | edge-rate ordering across corners vs ibis_truth [Ramp] (`test_si_ibis_production.py`) | holds | exact (ordering only) | analytic | gate test | pass |
| 3.4-keywords synthetic_io33.ibs | the keyword lines of the synthetic files (IBIS 8.0 section 3.2 rule 7) (`test_si_ibis_inspect.py`) | holds | exact (used + ignored = every keyword) | analytic | gate test | pass |
| 3.4-keywords synthetic_io33.pkg | the keyword lines of the synthetic files (IBIS 8.0 section 3.2 rule 7) (`test_si_ibis_inspect.py`) | holds | exact (used + ignored = every keyword) | analytic | gate test | pass |
| 3.4-unknown 250 distinct unknown keywords | copies with unknown keywords added (`test_si_ibis_inspect.py`) | holds | exact (listed as ignored, never dropped) | analytic | gate test | pass |
| 3.4-unknown one unknown keyword in each place | copies with unknown keywords added (`test_si_ibis_inspect.py`) | holds | exact (listed as ignored, never dropped) | analytic | gate test | pass |
| 3.6-series-r R 10 ohm | lattice identity: plateau = swing x Z0 / (Z0 + r_out + R) x the built R_dc factor (`test_si_sweep.py`) | 7.72e-12 V | ≤ 2.06e-09 V: 1e-9 relative (lattice identity) | analytic | gate test | pass |
| 3.6-series-r R 33 ohm | lattice identity: plateau = swing x Z0 / (Z0 + r_out + R) x the built R_dc factor (`test_si_sweep.py`) | 3.61e-12 V | ≤ 1.6e-09 V: 1e-9 relative (lattice identity) | analytic | gate test | pass |
| 3.6-series-r R 68 ohm | lattice identity: plateau = swing x Z0 / (Z0 + r_out + R) x the built R_dc factor (`test_si_sweep.py`) | 2.86e-12 V | ≤ 1.19e-09 V: 1e-9 relative (lattice identity) | analytic | gate test | pass |
| 3.6-solves-once series R and C load runs | a non-geometry sweep: solves = one run's, the later runs reuse the cuts (`test_si_sweep.py`) | holds | exact (counts) | analytic | gate test | pass |
| 3.6-stackup-hits four variants | E4 M4: the stackup sweep's cache hits reported per variant (`test_si_sweep.py`) | holds | exact (counts) | analytic | gate test | pass |
| 3.6-c-load RC-dominated receiver | the receiver rise time increases with C on an RC-dominated case (`test_si_sweep.py`) | holds | exact (sign only) | analytic | gate test | pass |
| 3.6-corner-order typ, min, max | the corner sweep's ordering vs ibis_truth [Ramp] (`test_si_sweep.py`) | holds | exact (ordering only) | analytic | gate test | pass |
| 4.1-eps-r inner stripline, eps_r 4.5 -> 3.0 | homogeneous stripline: Z0 proportional to 1/sqrt(eps_r) on one mesh (`test_si_variants.py`) | 9.81e-15 | ≤ 1e-09: relative deviation (an identity, global constraint 9) | analytic | gate test | pass |
| 4.1-mask the masks' cited default over its range | masked microstrip: a higher mask eps_r lowers Z0 (`test_si_variants.py`) | holds | exact (sign only) | analytic | gate test | pass |
| 4.1-examples-range examples/si: the channel CLK | the SI examples' board: every assumed material shows its Z0 range (`test_si_variants.py`) | holds | exact (covered, non-zero) | analytic | gate test | pass |
| 4.2-thickness the strip's core 0.2 -> 0.3 mm, Z and delay | a dielectric-thickness variant against the board written with that thickness (`test_si_variants.py`) | 0 | ≤ 1e-09: relative deviation of Z and delay (an identity, global constraint 9) | analytic | gate test | pass |
| 4.2-no-new-solves three variants (eps_r, tan d, core thickness), run twice | a variant set run twice on one cache (`test_si_variants.py`) | holds | exact (0 solves, every cut a hit) | analytic | gate test | pass |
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
| X2b microstrip w0.3 h0.2 t0.035 er4.5 Z0 | KiPI 1.0.2 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.005 (h/2 of its default 0.01) | ours 54.0031 vs KiPI 53.605: 0.743 % | <= 0.530 % = min(KiPI test tolerance, our discretisation estimate 0.108 % (x2 for C, eps_eff) + KiPI h vs h/2 0.422 %); fixed before the run | analytic | 6.7 live | fail |
| X2b microstrip w0.3 h0.2 t0.035 er4.5 eps_eff | KiPI 1.0.2 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.005 (h/2 of its default 0.01) | ours 3.19236 vs KiPI 3.19774: 0.168 % | <= 0.420 % = min(KiPI test tolerance, our discretisation estimate 0.108 % (x2 for C, eps_eff) + KiPI h vs h/2 0.204 %); fixed before the run | analytic | 6.7 live | pass |
| X2b microstrip w0.3 h0.2 t0.035 er4.5 C11 | KiPI 1.0.2 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.005 (h/2 of its default 0.01) | ours 1.10361e-10 vs KiPI 1.11275e-10: 0.821 % | <= 0.742 % = min(KiPI test tolerance, our discretisation estimate 0.108 % (x2 for C, eps_eff) + KiPI h vs h/2 0.526 %); fixed before the run | analytic | 6.7 live | fail |
| X2b microstrip w0.3 h0.2 t0.035 er4.5 C0_11 | KiPI 1.0.2 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.005 (h/2 of its default 0.01) | ours 3.45704e-11 vs KiPI 3.47979e-11: 0.654 % | <= 0.538 % = min(KiPI test tolerance, our discretisation estimate 0.108 % (x2 for C, eps_eff) + KiPI h vs h/2 0.322 %); fixed before the run | analytic | 6.7 live | fail |
| X2b stripline w0.2 b0.4 t0.035 er4.2 Z0 | KiPI 1.0.2 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours 41.3433 vs KiPI 41.0853: 0.628 % | <= 0.368 % = min(KiPI test tolerance, our discretisation estimate 0.089 % (x2 for C, eps_eff) + KiPI h vs h/2 0.279 %); fixed before the run | analytic | 6.7 live | fail |
| X2b stripline w0.2 b0.4 t0.035 er4.2 eps_eff | KiPI 1.0.2 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours 4.2 vs KiPI 4.2: 0.000 % | <= 0.178 % = min(KiPI test tolerance, our discretisation estimate 0.089 % (x2 for C, eps_eff) + KiPI h vs h/2 0.000 %); fixed before the run | analytic | 6.7 live | pass |
| X2b stripline w0.2 b0.4 t0.035 er4.2 C11 | KiPI 1.0.2 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours 1.65348e-10 vs KiPI 1.66386e-10: 0.624 % | <= 0.458 % = min(KiPI test tolerance, our discretisation estimate 0.089 % (x2 for C, eps_eff) + KiPI h vs h/2 0.280 %); fixed before the run | analytic | 6.7 live | fail |
| X2b stripline w0.2 b0.4 t0.035 er4.2 C0_11 | KiPI 1.0.2 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours 3.93686e-11 vs KiPI 3.96158e-11: 0.624 % | <= 0.458 % = min(KiPI test tolerance, our discretisation estimate 0.089 % (x2 for C, eps_eff) + KiPI h vs h/2 0.280 %); fixed before the run | analytic | 6.7 live | fail |
| X2b coupled microstrip w0.2 s0.2 h0.2 t0.035 er4.5 C11 | KiPI 1.0.2 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours 9.07074e-11 vs KiPI 9.14228e-11: 0.783 % | <= 0.711 % = min(KiPI test tolerance, our discretisation estimate 0.146 % (x2 for C, eps_eff) + KiPI h vs h/2 0.419 %); fixed before the run | analytic | 6.7 live | fail |
| X2b coupled microstrip w0.2 s0.2 h0.2 t0.035 er4.5 C0_11 | KiPI 1.0.2 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours 3.08799e-11 vs KiPI 3.10768e-11: 0.634 % | <= 0.537 % = min(KiPI test tolerance, our discretisation estimate 0.146 % (x2 for C, eps_eff) + KiPI h vs h/2 0.245 %); fixed before the run | analytic | 6.7 live | fail |
| X2b coupled microstrip w0.2 s0.2 h0.2 t0.035 er4.5 C12 | KiPI 1.0.2 kipi.noise.extract.xsection.solve, same rectangles, bands and closed box, fine_mm 0.00333333 (h/2 of its default 0.00666667) | ours -1.06015e-11 vs KiPI -1.07923e-11: 1.768 % | <= 1.420 % = min(KiPI test tolerance, our discretisation estimate 0.146 % (x2 for C, eps_eff) + KiPI h vs h/2 1.128 %); fixed before the run | analytic | 6.7 live | fail |
| X2b investigation stripline w0.2 b0.4 t0.035 er4.2 Z0 vs a third reference | LordOfTheOhms FD reference (tests/si_refs/fd.py), grids 2.5/1.25/0.625 um, observed order 1.329, Z0 41.34717 ohm (stated uncertainty +-0.1 %); second reference: the LordOfTheOhms FD solve (tests/si_refs/fd.py, stated +-0.1 % for striplines), the investigation's 'third reference' row (ours, KiPI, FD); KiPI is the reference under investigation | ours -0.009 %; KiPI fine_mm f/1..f/16: -0.911 %, -0.633 %, -0.471 %, -0.415 %, -0.425 % | recorded (investigation of a failed check) | analytic | 6.7 live | deviation recorded |
| X2b investigation microstrip w0.3 h0.2 t0.035 er4.5: KiPI vs ours as KiPI's grading is refined | KiPI kipi.noise.extract.xsection.solve, fine_mm 0.00125 (its default / 8), mesh grade 0.3 (its fixed value), 0.1, 0.05; second reference: the LordOfTheOhms FD solve (tests/si_refs/fd.py, stated +-0.1 % for striplines), the investigation's 'third reference' row (ours, KiPI, FD); KiPI is the reference under investigation | grade 0.3: C11 +0.471 %, C0_11 +0.475 %, Z0 -0.471 %, eps_eff -0.004 % (11133 triangles); grade 0.1: C11 +0.116 %, C0_11 +0.078 %, Z0 -0.097 %, eps_eff +0.037 % (36457 triangles); grade 0.05: C11 +0.070 %, C0_11 +0.037 %, Z0 -0.053 %, eps_eff +0.034 % (98943 triangles) | recorded (investigation of a failed check) | analytic | 6.7 live | deviation recorded |
| X2b investigation stripline w0.2 b0.4 t0.035 er4.2: KiPI vs ours as KiPI's grading is refined | KiPI kipi.noise.extract.xsection.solve, fine_mm 0.000833333 (its default / 8), mesh grade 0.3 (its fixed value), 0.1, 0.05; second reference: the LordOfTheOhms FD solve (tests/si_refs/fd.py, stated +-0.1 % for striplines), the investigation's 'third reference' row (ours, KiPI, FD); KiPI is the reference under investigation | grade 0.3: C11 +0.407 %, C0_11 +0.407 %, Z0 -0.405 %, eps_eff -0.000 % (9096 triangles); grade 0.1: C11 +0.046 %, C0_11 +0.046 %, Z0 -0.045 %, eps_eff -0.000 % (36768 triangles); grade 0.05: C11 +0.018 %, C0_11 +0.018 %, Z0 -0.018 %, eps_eff -0.000 % (94949 triangles) | recorded (investigation of a failed check) | analytic | 6.7 live | deviation recorded |
| X2b investigation coupled microstrip w0.2 s0.2 h0.2 t0.035 er4.5: KiPI vs ours as KiPI's grading is refined | KiPI kipi.noise.extract.xsection.solve, fine_mm 0.000833333 (its default / 8), mesh grade 0.3 (its fixed value), 0.1, 0.05; second reference: the LordOfTheOhms FD solve (tests/si_refs/fd.py, stated +-0.1 % for striplines), the investigation's 'third reference' row (ours, KiPI, FD); KiPI is the reference under investigation | grade 0.3: C11 +0.470 %, C0_11 +0.468 %, C12 +1.089 % (19714 triangles); grade 0.1: C11 +0.104 %, C0_11 +0.064 %, C12 +0.226 % (70275 triangles); grade 0.05: C11 +0.074 %, C0_11 +0.029 %, C12 +0.140 % (179594 triangles) | recorded (investigation of a failed check) | analytic | 6.7 live | deviation recorded |
| X4 harness: no-slot loop inductance vs the image method | KiPI 1.0.2 peec.loop_inductance (perfect infinite plane at the copper top face); second reference: none for the slot increment (KiPI's image method checks the PEEC harness on the unslotted loop only, row X4 harness) | image 5.165 nH; PEEC network h 0.5 mm: 4.948 nH (-4.19 %), h 0.25 mm: 5.150 nH (-0.29 %) | harness sanity bound 5 % (not an acceptance) | recorded | 6.7 live | deviation recorded |
| X4 slot D 4 mm, trace W 0.2 mm: J&G vs PEEC | PEEC on a 16 x 16 mm synthetic plane from KiPI 1.0.2's public kernels (kipi.noise.extract.peec.segment, mutual_matrix), HF current distribution solved in the test (KCL, minimum energy); second reference: none for the slot increment (KiPI's image method checks the PEEC harness on the unslotted loop only, row X4 harness) | J&G 2.361 nH with D the slot length, 0.907 nH with D the detour (D/2); PEEC 0.504 nH at h 0.25 mm (0.427 nH at h 0.5 mm: change 15.2 %); J&G / PEEC 4.69 and 1.80 | deviation recorded (J&G state no accuracy; fixed before the run) | recorded | 6.7 live | deviation recorded |
| X4 slot D 8 mm, trace W 0.2 mm: J&G vs PEEC | PEEC on a 16 x 16 mm synthetic plane from KiPI 1.0.2's public kernels (kipi.noise.extract.peec.segment, mutual_matrix), HF current distribution solved in the test (KCL, minimum energy); second reference: none for the slot increment (KiPI's image method checks the PEEC harness on the unslotted loop only, row X4 harness) | J&G 5.814 nH with D the slot length, 2.361 nH with D the detour (D/2); PEEC 0.980 nH at h 0.25 mm (0.842 nH at h 0.5 mm: change 14.1 %); J&G / PEEC 5.94 and 2.41 | deviation recorded (J&G state no accuracy; fixed before the run) | recorded | 6.7 live | deviation recorded |
| X4 sensitivity of the PEEC slot increment (what J&G's form leaves out) | the X4 PEEC model at pitch 0.5 mm; second reference: none for the slot increment (KiPI's image method checks the PEEC harness on the unslotted loop only, row X4 harness) | 0.5 mm slot width: D 4 0.427 nH, D 8 0.842 nH; 1 mm slot width: D 4 0.698 nH, D 8 1.287 nH; 2 mm slot width: D 4 1.190 nH, D 8 2.017 nH \| 0.1 mm under the trace: D 4 0.542 nH, D 8 0.971 nH; 0.4 mm under the trace: D 4 0.308 nH, D 8 0.696 nH; 0.8 mm under the trace: D 4 0.189 nH, D 8 0.528 nH | recorded (J&G's form has no slot width or trace height) | recorded | 6.7 live | deviation recorded |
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
  are verified ([below](#independent-cross-checks)), and a result's PRBS assumption line says so;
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
  0.8 mm under the trace) gave values 2 to 12 times smaller (X4). That check is not converged
  (about 15 % per halving of its mesh), and the slot increment has no independent second
  reference (KiPI's image method checks the PEEC model only on the loop without a slot), so the
  value stays an order of magnitude. Every slot crossing carries a warning that says so.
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
