# Board temperature

Copper heats up with its own losses, and hot copper conducts worse, so the drop grows. The
**board temperature** solves both together: the power tree is solved, its losses heat the board,
the board's temperature is solved, the copper is solved again at that temperature, and so on
for a few iterations (KiPI's electro-thermal co-simulation). It gives a temperature map of each
copper layer, the hottest copper of each layer, and each load's drop at the ambient and hot.

It is part of the [power tree](power-tree.md): a rail solved on its own is never heated.

<p align="center">
  <img src="images/thermal-map.png" alt="The board temperature on F.Cu of the thermal demo: the supply pad J1 at about 42 °C, the loads warmer than the plane around them, the scale from the 25 °C ambient to the 42.3 °C peak" width="640">
</p>

## Run it

- **App:** in the **Temperature** tab, tick **Electro-thermal: Solve tree heats the
  copper**, set the options, then **Solve tree** (Ctrl+T).
- **Command line:** `coppernicus solve PROJECT --thermal` (it implies `--tree`); `--tree` alone
  does it too when the project enables it. One PNG per copper layer is written next to the
  summary (`<project>_temperature_<layer>.png`), unless `--no-maps`; `<project>` is the project
  file's name without `.yml`, as for every command's files, so `demo-thermal.coppernicus.yml`
  gives `demo-thermal.coppernicus_temperature_F.Cu.png` beside
  `demo-thermal.coppernicus_tree_summary.json`. `--html` adds the
  [Board temperature section](html-report.md#board-temperature) to the tree report
  (`<project>_tree_report.html`).
- **Agents:** the MCP tool `solve_tree` with `thermal: true`, and `thermal_options` for a
  what-if (see [Agents](agents.md#board-temperature)).
- **CI:** with the Action's `tree` input, a project that enables it is solved and judged by it
  (see [CI](ci.md)).

For a boot, a pulse or a cool-down, see [Temperature over time](#temperature-over-time).

Try it on `examples/demo/demo-thermal.coppernicus.yml`: the demo rail at 8 + 6 + 1.2 A, with a
15 °C rise limit.

<p align="center">
  <img src="images/thermal-1-window.png" alt="The app after Solve tree on the thermal demo: the board temperature of F.Cu with its hottest point, 42.31 °C at J1; the Temperature tab with the electro-thermal options, the two layers over the 15 °C rise limit (FAIL), the iterations and each load's drop at the ambient and electro-thermal" width="900">
</p>

## The settings

The project file's `thermal:` block, the **Electro-thermal options** in the app. Every key is
optional and the defaults are KiPI's:

```yaml
thermal:
  enabled: true          # Solve tree also solves the temperature
  ambient_c: 25.0        # °C
  airflow_m_s: 0.0       # air speed over the board
  iterations: 3          # electro-thermal passes, at least 1
  grid_mm: 0.0           # thermal cell size; 0 = automatic (about 250 cells across)
  load_heat: false       # also the loads' own power, at their pins
  regulator_heat: output_pads   # or part_pads: where a regulator's loss goes
  output_part_heat_pct: {U5: 30} # part_pads only: % of U5's loss on its inductor (example)
  dissipation_w: {U1: 2.0}       # watts a part dissipates by itself, yours (example)
  max_temp_c: 85.0       # a limit on the hottest solved copper, °C (example)
  max_rise_c: 15.0       # a limit on its rise above the ambient (example)
```

What heats the board: each copper triangle's loss where it is, each via barrel's loss over the
layers it spans, each link's loss at its pads, each regulator's conversion loss (input − output
power) at its output pads (`output_pads`) or spread over all the pads of its own part
(`part_pads`), with `load_heat` the loads' own power, and the watts you enter for a part
([below](#what-a-part-dissipates-by-itself)). Links and regulators heat the board
whether `load_heat` is on or off. (KiPI 1.0.2's own Component heat switch turns the links',
regulators' and loads' heat on together; Coppernicus builds the heat itself from KiPI's pieces
and keeps this meaning, so its temperatures are those of 0.5.2.)

With `part_pads`, a regulator's own part is the one with its input pins. For an
external-inductor buck, whose output is held at the inductor (KiCad field `PI_SOURCE_REF`),
that is the IC, not the inductor. A buck's loss is really shared between the IC and the
inductor, and how depends on the parts. So `output_part_heat_pct` takes the share you enter,
from the parts' data, in % of the loss: it goes to the pads of the part the output is held
at, and the rest stays on the IC. The keys are regulator names as the power tree shows them
(a part with KiCad fields is named after itself). Nothing is assumed when you enter no share:
all of the loss stays on the IC. A name that is not a regulator, or a regulator whose output
is on its own part, is refused. The assumptions say where each regulator's loss went. Some of the pads can be on nets
that are not solved, so a limit does not pass while any of the board is over it
([Verdicts](#verdicts)). The board loses heat by convection from both faces, h = 10 +
3.8·v W/m²K (KiPI's; natural convection and radiation at 0 m/s).

### What a part dissipates by itself

Coppernicus calculates the losses of the copper, the links and the regulators. It does not know what a
processor, an amplifier or a transceiver turns into heat. `dissipation_w` takes it from you, in watts per
part reference, from the datasheet or a measurement. Nothing is estimated for a part you do not list.

- **Where it goes**: evenly over every copper pad of the part, on the pad's own layers (an SMD part heats its
  own side), the rule `part_pads` uses for a regulator. The split is even: a part that cools through one
  large pad heats the board more there than shown.
- **All of it goes into the board**, none from the case to the air, so the board around the part is likely
  overestimated. **The die is hotter than the board under it**: no junction temperature is estimated.
- **It is added to the other heat.** When the same part already has heat (a regulator's loss, a load's power
  with `load_heat`, a link's loss), both count, and a warning names the part with both figures. If they are
  the same heat, take one out. For a chip that is a load, either set `load_heat`, which counts its whole V·I,
  or leave it off and enter its watts here.
- **Where you see it**: as *part dissipation* in the heat by kind, with the parts and their watts, in the
  command line's text, the JSON (`dissipation_w`), the maps, the report, the app's Temperature tab and the estimate.
- **A limit does not pass while the part heats the board over it.** The part can sit on nets that the project
  does not solve, where no limit judges. So with a value above 0, a `max_temp_c` or `max_rise_c` that the grid
  peak exceeds is **not judged** ([Verdicts](#verdicts)).
- A negative or non-finite value is refused, and so is a part that is not on the board, is there twice, is
  marked DNP in KiCad, has no copper pad or is outside the outline. 0 is allowed.

The app uses the values and shows them; they are entered in the project file.

## Cost first

The thermal model is a grid over the whole board, one unknown per cell and copper layer, and
its memory grows fast with the grid. Before it solves, Coppernicus says what it will cost, from
the same estimate the app shows:

```text
Board temperature: 250 × 167 cells of 0.24 mm (automatic), 41,750 inside the board, × 2 copper layers: 83,500 unknowns; ...
```

followed by the memory of the model against this machine's. A coarser grid (`grid_mm`) lowers
it. The app asks before a solve that could exceed the memory; an agent's call is refused
(`solve_too_large`) until confirmed.

## Reading the results

On the thermal demo:

```text
Board temperature (electro-thermal: 3 iterations, settled; ambient 25 °C, airflow 0 m/s; grid 250 × 167 cells of 0.24 mm)
  grid peak 42.31 °C (rise 17.31 °C) on F.Cu at (7.32, 21.24) mm, nearest pad J1.1 (0.00 mm): shown, not judged
  history: 41.33 → 42.26 → 42.31 °C, last change 0.0513 °C
  heat 0.591 W (copper 0.414 W, vias 0.177 W)
  layer         hottest       rise  at (x, y) mm       group      nearest pad          verdict
  F.Cu         42.29 °C   17.29 °C  (7.34, 21.24)      +3V3       J1.1 0.00 mm         FAIL
  B.Cu         41.77 °C   16.77 °C  (28.68, 32.31)     +3V3       R1.2 7.53 mm         FAIL
  load drops, copper at the ambient (iteration 1) → electro-thermal:
    U1             +3V3       39.154 → 41.351 mV (+5.6 %)
    U2             +3V3       35.372 → 37.396 mV (+5.7 %)
    U3             +3V3       28.065 → 29.780 mV (+6.1 %)
```

- **The grid peak** is the hottest cell anywhere, on any layer: shown, never judged. It can sit
  on laminate, or on copper of a net that is not solved. With heat on all of a part's pads (`dissipation_w`, or a
  regulator's loss with `part_pads`), a limit it exceeds does not pass either.
- **Each layer's hottest copper** is read on the solved copper: these rows are what the limits
  judge, with the nearest pad to say where.
- **History**: the hottest temperature after each iteration. *Settled* means the last iteration
  changed no cell by more than 5 % of the peak rise (KiPI's rule). With heat on all of a part's pads,
  of the peak rise the board has without that heat: it hardly changes from one iteration to the next,
  and would hide copper that still does.
- **Load drops**: each load's drop with the copper at the ambient (iteration 1) and hot. Here the
  heat adds about 6 % to every drop.

## Verdicts

Only your `max_temp_c` and `max_rise_c` judge, and only the hottest solved copper of each layer.

- A layer over a limit **fails**, settled or not.
- Otherwise the temperature is **not judged** when the solve did not settle, ran one iteration
  (settling not checked), the power tree did not converge, or there is no solved copper; and when
  the project sets limits but the tree was solved without the temperature.
- The same when **no copper path reaches a load**, on its supply or its ground pins: its heat is
  missing, so the temperature is too low to pass a limit. The reason names the load and its
  current. (Rail by rail, a load its supply does not reach stops the rail with an error, exit 2.)
- The same when heat goes to all of a part's pads (its own watts, `dissipation_w`, or a regulator's loss
  with `regulator_heat: part_pads`) and **any cell of the board is over the limit**, while the solved
  copper is within it: some of those pads can be on nets that are not solved. The reason names the temperature, the place and the
  nearest pad. To judge that place, add its net to the project, or use the limits of the
  [temperature over time](#temperature-over-time), which judge the whole board (`max_board_c`) and the
  board under a part (`max_part_c`).
- When it is not judged, no layer under the limit reads "pass" either.
- Rail by rail (`coppernicus solve` without `--tree`, the app's F5), the temperature is not
  solved: its limits are listed as **not judged** (exit 3), never passed.
- With no limit, nothing is judged.

The board temperature counts as one more group in the tree's verdict and the exit code. The
full table is in [engine-mapping.md](engine-mapping.md#verdict-coordinators-rulings-coppernicustemperature).

## Temperature over time

The solve above gives the temperature the board settles at. `coppernicus thermal-transient`
gives how it gets there: the board's temperature over time, while the loads go through the
**states** you define (a boot, a transmission, idle, off), in one or more **timelines**.

- **Command line:** `coppernicus thermal-transient PROJECT` solves every timeline of the project;
  `--timeline NAME` (repeatable) only some, `--dt S` with another time step, `--no-maps` without
  the map images, `--html [PATH]` also [an offline page](html-report.md#the-thermal-transient-page).
- **Agents:** the MCP tool `solve_thermal_transient` (see
  [Agents](agents.md#board-temperature-over-time)).
- **App and CI:** not in this version. The app keeps the block when it saves the project.

Try it on `examples/transient/transient.coppernicus.yml`: a synthetic 100 × 80 mm board with a
linear regulator U1 and its load U2, a cold start and three boots in a row.

<p align="center">
  <img src="images/thermal-transient.png" alt="The curves of the example's timeline three boots: the board's hottest cell and the board under U1 rise higher in each boot, U1's passes its 85 °C limit in all three, then the board settles at about 50 °C; the heat of each state below" width="720">
</p>

### The settings

The `transient:` block inside `thermal:`. The ambient, the airflow, the grid and what heats the
board (`load_heat`, `regulator_heat`, `dissipation_w`) are those of the `thermal:` block; `enabled` and
`iterations` do not matter here.

```yaml
thermal:
  ambient_c: 25.0
  load_heat: true
  dissipation_w: {U3: 0.2}       # watts U3 dissipates by itself, in every state (example)
  transient:
    states:                      # the loads of each state, by rail, written as the rail's own loads
      boot:
        loads:
          +3V3:
          - {ref: U2, pins: ["1"], current: 0.5, ground: {net: GND, pins: ["2"]}}
        dissipation_w: {U3: 1.5} # in this state instead (0: none)
      idle: {}                   # the project's own loads and watts
    timelines:                   # [from s, to s, state], from 0 s, no gaps; null: nothing powered
      cold start: [[0, 60, boot], [60, 600, idle], [600, 900, null]]
    dt_s: 0.5                    # time step, s
    start_c: 25.0                # the whole board at 0 s (default: the ambient)
    save_at_s: [60, 600]         # instants whose maps are kept (default: the end of each step)
    all_layers: false            # maps of every copper layer, not only the outer two
    check_until_s: 900           # end of the time-step check (default: all of it; 0: no check). A
                                 # limit passes only when it covers the whole timeline
    probes:                      # points whose temperature is kept (layer: the top one by default)
    - {name: far corner, x_mm: 95, y_mm: 5, layer: F.Cu}
    parts:                       # a part's heat capacity, instead of its 3D model's
      J1: {heat_capacity_j_per_k: 3.0}            # the whole part, J/K
      U1: {heat_capacity_j_per_mm3_k: 2.0e-3}     # per mm³ of its 3D model's box
    limits:
      max_board_c: 105.0         # the hottest cell of any layer (example)
      max_part_c: {U1: 85.0}     # the board under a part (example)
```

`states`, `timelines` and `dt_s` are needed, the rest is optional. A rail named in a state has the
loads given there and no others (`[]`: none); a rail not named keeps the project's. `dissipation_w` goes
the same way, part by part: a part named in a state has that value there (0: none), a part not named keeps
the project's. It is heat, in watts; a part's heat *capacity* is in `parts`. In a `null` step nothing
dissipates. A state's name
that YAML reads as true or false (`on`, `off`) goes in quotes. The numbers above are examples.

### Method

`C·dT/dt + G·T = P(t)` on the grid of the board temperature solve.

- **G**, the conductances, is KiPI's own heat model of the board, the same as `solve --thermal`: a
  state held for long enough ends at the same temperatures as a one-iteration solve with its loads.
- **P**, the heat, comes from one power-tree solve per state, plus the parts' own
  [dissipation](#what-a-part-dissipates-by-itself). It stays the same while the state
  lasts: the copper is solved at `copper_temp_c`, not at the temperature it reaches.
- **C**, the heat capacity, is the copper (0.00345 J/(mm³·K)), the laminate (0.002, a typical value
  for FR-4, UNVERIFIED) and the parts. A part counts as the box of its 3D model × 0.0018 J/(mm³·K),
  one value for every part, UNVERIFIED, unless you give its own; it is spread over the board
  under its courtyard.
- **Time**: implicit Euler, with the step `dt_s` or a little less so that it fits the timeline.

A part adds **no** heat capacity when its footprint has no usable 3D model (`.wrl` or
`.step`), when the board's format has no 3D models (anything but `.kicad_pcb`), or when it is marked
**DNP** in KiCad. A warning lists these parts, with the reason and the area they cover; a value in
`parts` replaces it, for a DNP part too. The `<project>_thermal_transient_parts.csv` file lists every
part's capacity and where it comes from.

The models are read before anything is solved. A board's models are often someone else's files, so one
that is damaged, larger than 64 MB, takes more than 20 s to read or is too complex (an assembly that places
its parts more than 50,000 times or has more than 50 levels, more than 5 million points) counts as no 3D
model, with that reason; so does a placement in the board file that is not made of numbers. So does a box
out of proportion to its part, for example a file in other units: more than 5 times the courtyard's area, or
higher than 10 times the square root of that area (100 and 25 times against the pads, where there is no
courtyard). The largest in KiCad's own libraries are 3.8 and 7.8 (73 and 18.5 against the pads). A wrong
model of a likely size is not noticed: look at the boxes in the CSV.

A model path of the board or its project file that is on the network (`\\host\share`, a URL) is not opened. A
KiCad library of your own on the network, from KiCad's settings or an environment variable, is.

### What it does not say

- **It is the board's temperature, not the chip's.** A part's curve is the board under it. The die is
  hotter than that, and heats and cools faster. There is no junction-to-case or case-to-board
  resistance here, and no junction temperature is estimated.
- **The convection is one value for the whole run** (h = 10 + 3.8·v W/m²K on each face). A state cannot
  change it: a fan that starts halfway cannot be described. Solve the two cases apart to bound it.
- **The times are less certain than the settled temperatures.** They follow the heat capacities and
  the convection, which are estimates, and are not calibrated against a measurement. The report
  gives the time scale of the whole board (heat capacity / conductance to the ambient); measure one
  cooling curve of your board before you rely on a time.
- **The first seconds at a small hot part depend mostly on that part's own heat capacity**, which is an
  estimate (its box × one value per mm³). If a short peak there decides something, give the part its own
  value in `parts`, or solve with a low and a high one.
- **A part's box can be larger than its body**: tall or round parts, and the pins below the board, count as
  solid. An open or hollow part (a cell holder, a connector) is overstated the most. Its heat capacity is
  then too high, so short peaks come out **too low** and the board too slow. Such a part may need its own
  value in `parts`.
- Also not modelled: what is listed [below](#what-it-does-not-model), the heat capacity of via
  barrels, solder mask and silkscreen, and losses that follow the temperature.

### Accuracy

Each run is solved again at half the time step. The largest difference between the two, at any
cell and step, gives the **time-step error**: about twice that difference, with when and where.
**It is an estimate, not a bound.** It is always shown and never fails a limit, but a limit passes only with
**twice** the error at its place added ([below](#verdicts-over-time)). It is largest in the first step
after a change of state, at the hot spots, and fades after it. A smaller `dt_s` lowers it, about in
proportion: try `--dt` with half the step. `check_until_s` checks only the first part of long timelines (the
line then says up to when, and no limit passes on them). It is the error of the time step alone: the grid,
the capacities and the convection have their own.

It does not see a **state shorter than two time steps**: its heat is averaged over the step, at half the
step nearly as much, and its peak is lost in both. A burst of 2 s on the example, in steps of 10 s, reads
59 °C where it reaches 149 °C. A warning names such a state and the `dt_s` that resolves it (half
its length or less), with or without limits. A state without heat does not count. A step longer than the
time scale of the whole board (some minutes; the report gives it) can hide a peak too, and gets a warning.

### Cost first

The estimate is printed before anything is solved:

```text
Estimate: Temperature over time: 100 × 80 cells of 1 mm, 8,000 inside the board, × 2 copper layers: 16,000 unknowns; 3,600 time steps in 2 timelines and 7,200 half steps to check them (10,800 substitutions), after 2 power-tree solves. About 57 MB of memory: ...
```

Over this machine's memory nothing is solved (`solve_too_large`), on the command line too, unless you
confirm (`--confirm-large`, or `confirm_large` for an agent). A coarser `thermal: grid_mm` lowers it.

The time is not estimated. After the power trees it goes with the number of substitutions, each on all the
unknowns: a `dt_s` ten times smaller takes ten times as long, on a large board hours. `-v` prints the
time left; the check takes two thirds of the substitutions.

### Reading the results

On the example (`three boots`; in both timelines the board holds its limit and U1 fails):

```text
Timeline three boots: 0–60 s boot, 60–90 s no heat, 90–150 s boot, 150–180 s no heat, 180–240 s boot, 240–900 s run; 1,800 steps of 0.5 s
                                  max         at        end
  board, hottest cell        97.92 °C      240 s   50.12 °C
  probe far corner (F.Cu)    31.01 °C      317 s   28.52 °C
  board under U2             97.92 °C      240 s   50.12 °C
  board under U1             96.07 °C      240 s   49.06 °C
  ...
  time-step error about 3.13 °C (an estimate; a limit passes only with 2 times the error at its place added), at 0.5 s on F.Cu at (41.50, 40.50) mm (against the same run at half the step, checked over the whole timeline); a smaller dt_s than 0.5 s lowers it, about in proportion
  PASS the board: 97.92 °C (estimated time-step error there 3.17 °C), limit 105 °C (thermal.transient.limits.max_board_c)
  FAIL the board under U1: 96.07 °C (estimated time-step error there 3.16 °C), limit 85 °C, first over it at 31 s (thermal.transient.limits.max_part_c.U1)
```

The files, in `results/` next to the project or in `--out`: per timeline
`<project>_<timeline>_thermal_transient.csv` (every probe's and part's curve, the heat and the hottest
cell, one row per step), the `.png` of the curves and one `..._<instant>s.png` of the maps per saved
instant, all on one colour scale; `<project>_thermal_transient_parts.csv`; and
`<project>_thermal_transient_summary.json`, the document `--json` prints.

### Verdicts over time

Only the limits in `transient: limits:` judge. There is no default one, and the block's `max_temp_c`
and `max_rise_c` judge the settled temperature only (a warning says so when they are set).

- The largest value over the whole timeline is compared with the limit. Above it, the limit **fails**, with
  the first instant above it (the end of that time step).
- At it or below it, the limit **passes** only when all of this holds:
  - the largest value **plus twice the time-step error there** is within the limit. The error is that of the
    board under the part, or of the hottest place for `max_board_c`, and includes how far the run at half
    the step rises above that value between two steps. It is an estimate, so it is counted twice: over
    the timelines searched for the worst case, the peak missed was up to 1.6 times it
    ([figures](engine-mapping.md));
  - every state with heat lasts at least two time steps, and the step is not longer than the board's time
    scale ([Accuracy](#accuracy));
  - the time-step check covers the whole timeline (`check_until_s` left out, or its end);
  - the power tree of every state in the timeline converged, and copper reaches every load: the heat of a
    load that is not reached is missing, so the temperature is too low.
- Otherwise it is **not judged**, never a pass, with every reason and, when the time step is to blame, the
  `dt_s` to try (`dt_s_needed`). When it is about the error it may take a few tries: the maximum rises as
  the step shrinks.
- A board that only cools from its start is at its hottest there: nothing is added.
- Also not judged, even above the limit: a run whose energy does not balance, and a part without a curve
  (outside the board's outline).
- A fail by less than the time-step error stays a fail and gets a warning: a smaller `dt_s` could change it.
- A limit on a part that is not on the board is refused before anything is solved.
- Exit codes as for `solve`: 1 a limit exceeded, 3 a limit not judged, 0 otherwise.

## What it does not model

Heat sinks, enclosures, mounting hardware and edge clamps (convection only); the packages of
parts (a regulator's loss, like a part's own dissipation, goes into the copper at its pads, as a point: read regulator-pad
temperatures as rough; there is no junction temperature). Each laminate is
recognised by its material name (a glass style with letters glued to it, such as `PP2116` or
`1080RC65`, is prepreg), and an unknown name is taken as FR4 core; the assumptions name every
laminate and what it was taken as.

## Documentation

- [Power tree](power-tree.md): regulators, ground return, groups and verdicts.
- [Board temperature](thermal.md): the electro-thermal solve of the power tree, and the temperature over time.
- [PDN impedance](ac-impedance.md): |Z|(f) at the probes, against your targets.
- [Ripple and coupled noise](noise.md): a switcher's ripple and the noise in victim nets, against your margins.
- [Tolerance stack-up](tolerance.md): each load's DC drop, accuracy, ripple and transient, against your tolerances.
- [KiCad footprint fields](kicad-fields.md): the power data on the parts, in KiCad.
- [What-if and compare](what-if-and-compare.md): copper thickness, Pin baseline, revisions.
- [HTML report](html-report.md): the offline pages of a solve, the power tree, the impedance, the noise and the tolerance stack-up.
- [CI](ci.md): the GitHub Action for KiCad repositories.
- [Agents](agents.md): the MCP server and the `--json` command line for AI agents.
