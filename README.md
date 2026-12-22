<p align="center">
  <img src="Logo/Copper%20Circuit%20Orbit%20Logo%20NEW.png" alt="Coppernicus logo" width="180">
</p>

<h1 align="center">Coppernicus</h1>

<p align="center">
  <em>See where your copper fails: a standalone DC power-integrity analyzer for KiCad PCBs.</em>
</p>

<p align="center">
  <img alt="Status: pre-alpha" src="https://img.shields.io/badge/status-pre--alpha-orange">
  <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-3776ab">
  <img alt="Tested on macOS" src="https://img.shields.io/badge/tested%20on-macOS-blue">
  <img alt="License: GPL-3.0-or-later" src="https://img.shields.io/badge/license-GPL--3.0--or--later-green">
</p>

---

> [!IMPORTANT]
> **Pre-alpha.** It works end to end, and the screens below are real, but the program is young.
> Check its results against your own judgement before you rely on them.

<p align="center">
  <img src="docs/images/guide-3-drop.png" alt="Coppernicus showing the voltage-drop map of a synthetic demo board, with the problems ranked underneath" width="900">
</p>

## What it does

You have a KiCad board and a power net, say +3V3. Coppernicus tells you:

- **how much voltage each chip really gets**, after the copper between the regulator and the
  chip has eaten its share;
- **where the copper is crowded**: thin necks, narrow tracks, overloaded vias;
- **why**: which layer loses the most, which spot, which via.

It solves the real copper geometry on every layer (planes, pours, tracks, pads and vias) and
paints the results on the board. It is a **standalone program**: it reads the `.kicad_pcb` file
directly, never changes it, and does not need KiCad to be running.

**Signal integrity (new in 0.6: command line and AI agents; the app's pages in 0.6.x).** For one
line at a time, from a driver pin through series resistors to the receivers, Coppernicus extracts
each section's impedance and delay from the real copper and stackup, simulates the waveforms with
simplified or IBIS models, and measures overshoot, ringing, ringback, settling and delay at every
receiver. It judges them only against the receiver's IBIS data, a JESD8 preset you choose or your
own limits, and gives each number its estimated error. In the app, a **Signal integrity** group of
pages (Channel, Waveforms) and an SI setup do the same, with the same numbers as the command line:
you pick a net and its driver pin, tick what the proposal read from the board, choose the models,
and run **Extract lines** and **Solve SI** at a level you choose. Crosstalk comes in 0.7. See
[signal integrity](docs/signal-integrity.md).

All the pictures on this page come from the synthetic demo board in `examples/demo`.

## Install

**Packaged app (no Python needed):** a macOS `.dmg` (Apple silicon, macOS 14+) or a Windows `.zip`,
from the [Releases page](https://github.com/RaffaeleBiondi/Coppernicus/releases) (from 0.5.1), see
[docs/install.md](docs/install.md). It meshes with Coppernicus's own mesher (rust) and needs no
download. The optional Triangle mesher (its licence forbids bundling it) is downloaded from PyPI
only if you choose it, after its licence note, and checked against a known hash.

**From source:** you need [uv](https://docs.astral.sh/uv/). It installs Python and everything else, solver
included.

```sh
git clone https://github.com/RaffaeleBiondi/Coppernicus.git
cd Coppernicus
uv sync                 # everything, the default mesher (rust) included
uv run coppernicus      # opens the app
```

No Rust toolchain is needed: the default mesher, coppermesh, comes as a prebuilt wheel from PyPI
(macOS on Apple silicon, Linux x86_64, Windows x64). To work on the mesher itself, see
[tools/mesher_rs](tools/mesher_rs/README.md#build-and-develop).

**On macOS you can get a double-clickable app.** Run `tools/make_mac_launcher.sh`. It builds
`~/Applications/Coppernicus.app` with the project icon, ready for the Dock or Launchpad. The app
starts Coppernicus from your copy of the repository (`uv run coppernicus gui`, which installs what
`uv sync` does, the rust mesher's wheel included: no Rust toolchain needed), so it always runs the
latest version you have pulled. It works only on the machine where you built it. Rebuild it if you
move the folder.

## Use it in six steps

Try it on the demo first: **Open project** → `examples/demo/demo.coppernicus.yml`.

### 1. Open a board and choose a net

Click **Open board** and choose a `.kicad_pcb` file. The list on the left shows the rails: the
power and ground nets, recognised by their names and copper pours. Untick *Rails only* to see
every net. If a rail is missing, right-click its net and choose **Mark as rail**; the choice is
saved in the project. Click the net you want to analyse.

### 2. Tell it where the current enters and leaves

The **source** is where the current enters, usually a regulator output. The **loads** are the
chips that draw the current. In the *Rail setup* panel on the right, press **Pick on board**
next to *Sources* and click the regulator's output pad on the board. Then press **Pick on
board** next to *Loads* and click the pads of each chip. Press **Esc** when you are done.

<p align="center">
  <img src="docs/images/guide-1-pick.png" alt="Picking pads on the board: the source pad is outlined in green, a load pad in red, the other pads of the net in brown" width="800">
</p>

Pads of the net are outlined while you pick. The source is green, the loads are red. A click on
a pad of another net is refused, and the status bar says why. You can also add rows with
**Add** and choose the part from a list.

### 3. Type the values

Give the source its voltage and each load its current. A load's current is split equally across
the pins you picked. To use every pin of a part, write `all`.

<p align="center">
  <img src="docs/images/guide-2-setup.png" alt="The rail setup panel: source J1 at 3.3 V, loads U1, U2, U3 with their currents, a 0.25 % drop limit" width="420">
</p>

**Limits are optional, and there are no default limits.** Without limits, Coppernicus ranks what
it finds but never says pass or fail. If you set a limit, anything beyond it is marked
**FAIL**. The limits are maximum drop (%), maximum current density (A/mm²) and maximum current
per via (A).

### 4. Solve and read the drop map

Press **Solve rail** (or **F5**). The board turns into a map of **how many millivolts each point is
below the source**. The view opens on the layer that loses the most power, and the *Layer* menu
shows the others; **+** and **−** step to the next and previous layer, as in KiCad (also **=**
and the keypad's keys; not while you type in a field). Drag to pan, use the wheel to zoom, and
press **Fit** to see the whole board.

Tick **Isolines** to draw lines of equal drop, at the same levels on every layer, and
**Arrows** to show which way the current flows. A longer arrow means more current. In the
picture at the top, the slot in the plane forces the current through the neck below it, so the
loads on the far side get less voltage.

### 5. Find where the copper is crowded

Set *Show* to **Current density (A/mm²)**. Bright areas carry a lot of current through little
copper. Above the colour bar, the layer's **peak** |J| (mesh-dependent) and its verdict, as the
problem list judges it: against your maximum current density, or Coppernicus's attention
default. **Double-click** anywhere to read the voltage, the drop and the current density at that
point in the status bar.

<p align="center">
  <img src="docs/images/guide-4-current.png" alt="Current-density map: the copper at the end of the slot is bright; the status bar shows the values at a double-clicked point" width="800">
</p>

To measure the voltage difference between two points, press **Measure ΔV** and click point A,
then point B. The status bar shows ΔV A→B and both voltages. Press **Esc** to stop.

<p align="center">
  <img src="docs/images/guide-6-measure.png" alt="Measuring ΔV between the source pad and U1's pad: the status bar shows 9.6 mV" width="800">
</p>

### 6. Read the results

The *Results* panel at the bottom has a tab for each kind of result. For the rail you solved,
**Problems** lists, in order:

- every load, with the voltage it gets;
- the most crowded spots;
- the vias that carry the most current.

Click a row to zoom to it. The first line sums the rail up: worst load, total copper loss and
where it is lost (per layer and in the vias). Underneath, the **assumptions** of the solve are
listed: via plating, copper temperature and mesh size.

<p align="center">
  <img src="docs/images/guide-5-problems.png" alt="The Problems panel: loads with their drop, crowding spots, vias, and the assumptions of the solve" width="900">
</p>

> The two FAIL rows come from the demo project's own limit, a 0.25 % maximum drop, which is
> deliberately tight. Verdicts are only against your limits. The one built-in default, on
> current density, adds amber ATTENTION rows and never a verdict
> ([why](docs/technical.md#current-density-default)).

**Loss by layer** draws the copper loss of each layer as a bar chart.

**Compare** shows what a change does. Press **Pin baseline** (Ctrl+B), change something (a
current, the via plating, or the board itself in KiCad), and solve again. The tab lists the
change in drop of every load and in loss per layer. *Show → Δ drop vs baseline* paints where
the drop grew (red) or shrank.

The other tabs, **Temperature**, **Power tree**, **Impedance**, **Ripple & noise** and
**Tolerance**, hold the analyses of a whole project; each has its guide under
[More documentation](#more-documentation).

**Export report** (Ctrl+R) writes the offline HTML report described under
[Command line](#command-line), to send to someone who does not have Coppernicus. With the power
tree solved it also writes the tree's page beside it, the one `solve --tree --html` writes
(`demo_report.html` → `demo_tree_report.html`); with only the tree solved, that page alone.

Finally, **Save project**. It writes a small `*.coppernicus.yml` file with the board path, the
rails, their sources, loads and limits. Open it again later, or use it from the command line.

### The whole power tree, ground included

One rail at a time is the quick check. When regulators feed each other (12 V → switcher →
3.3 V → LDO → 1.8 V), press **Solve tree** (Ctrl+T) to solve every rail and the ground
together. Try it on `examples/power_chain/power_chain.coppernicus.yml`.

- Each regulator is a load on the rail that feeds it. Its input current comes from its output:
  an LDO draws I_out + I_q; a switcher draws V_out·I_out / (η·V_in) + I_q.
- The return current flows in the ground copper, so ground rises above 0 V away from the
  supply. A load's drop counts both sides: nominal minus (supply pin − ground pin).
- The **Power tree** tab lists every regulator (voltages, currents, loss) and every load (the
  voltage across its pins). **Group** shows one rail or the ground net on the board.
- Click a regulator under **Sources** to set its kind (LDO or switcher), efficiency, quiescent
  current and input, ground and sense pins.
- On a ground net, **Max ground rise (mV)** is an optional limit.
- A group passes only when everything its limits apply to was judged. A load behind a regulator
  out of regulation, or a disconnected one, is listed as *not judged*, never as a pass.
- **Where each drop comes from:** every load's and regulator input's drop is split into the
  source's regulation, each net's copper, each link and the ground, parts that add up to it.
  Each net gets its voltage range, drop or rise and loss, and each link its voltage across it.
  Shown, never judged: `solve --tree --split`, the JSON and the HTML report's Split column and
  Nets table.
- **0 V at** in the Power tree tab shows the tree from another 0 V: a part's ground pins, or
  pads, as a scope grounded there would read it. It is a display shift, nothing is solved
  again: the voltages and the map move, every drop, rise and verdict stays from the solve's
  0 V. Also `tree: {reference: {ground_of: U1}}` in the project file and `--reference U1` on
  the command line. Each regulator also shows its output across its own pins (*Across* in
  the tab, `V across` on the command line), the same from any 0 V.

The details, with the power-chain example's numbers, are in the
[power tree guide](docs/power-tree.md).

A rail solved on its own (F5) also draws the regulators it feeds, with their input current
estimated at nominal voltages; its assumptions say so.

## What the numbers mean

- **Drop**: source voltage minus the voltage at a point, in mV. For a load, the worst of its pins.
- **Current density |J|**: current per copper cross-section, in A/mm². A crowding spot is ranked
  by its average |J|. The peak value at a sharp inner corner depends on the mesh, so treat it as
  a hint, not a number.
- **Via current**: the current through one plated hole. The barrel is modelled with the plating
  thickness listed in the assumptions.
- **Copper loss**: I²R power lost in the copper, per layer and in the vias.

How hot a track gets for a given current depends on the copper, the layer, the board and the
airflow, so Coppernicus does not judge it from the current density alone. The
[board temperature](docs/thermal.md) solve estimates it from the copper loss, and the
[current-density default](docs/technical.md#current-density-default) points at crowded copper
(attention only, never a verdict). Set the limits your design rules call for.

## Command line

Everything the app solves can also be run without a window, in scripts or in CI:

```sh
uv run coppernicus nets board.kicad_pcb                  # power and ground nets
uv run coppernicus parts board.kicad_pcb +3V3            # parts and pins on a net
uv run coppernicus fields board.kicad_pcb                # KiCad footprint fields (PI_*) and the rails they make
uv run coppernicus solve project.coppernicus.yml         # solve every rail of a project
uv run coppernicus solve project.coppernicus.yml --tree  # the whole power tree, ground included
uv run coppernicus ac project.coppernicus.yml            # PDN impedance |Z|(f) at the project's probes
uv run coppernicus noise project.coppernicus.yml         # DC-DC ripple and coupled noise
uv run coppernicus tolerance project.coppernicus.yml     # each load's tolerance stack-up
uv run coppernicus thermal-transient project.coppernicus.yml   # the board's temperature over time
uv run coppernicus gui project.coppernicus.yml --solve +3V3 --field current
```

With `--tree`, `--split` also prints where each drop comes from, `--reference U1` shows the
tree from U1's ground pins (verdicts stay from the solve's 0 V), and `--probe B.Cu@97.5,1.0`
(repeatable) reads the group, voltage and drop at a point; see the
[power tree guide](docs/power-tree.md).

**Signal integrity** has its own commands (the app does the same from its Signal integrity pages,
with the same numbers); the [signal integrity page](docs/signal-integrity.md) explains each:

```sh
uv run coppernicus si propose board.kicad_pcb --driver U1.1    # the channel to confirm
uv run coppernicus si extract project.coppernicus.yml           # Z0 and delay per section
uv run coppernicus si solve project.coppernicus.yml --html      # waveforms, measurements, verdicts
uv run coppernicus si sweep project.coppernicus.yml             # corners, series R, buffers, load C, stackups
uv run coppernicus si export project.coppernicus.yml --spice channel.cir   # an ngspice netlist
uv run coppernicus si ibis import part.ibs                      # into your IBIS library
```

Add `--json` to `nets`, `parts`, `fields`, `solve`, `ac`, `noise` or `tolerance` (and to the `si`
commands) to get one JSON document on stdout instead of text. The `*_summary.json` file that `solve` writes holds the
same document.

`solve` prints a report per rail and writes a PNG map per layer plus a JSON summary into
`results/`, next to the project file. It exits with **0** when everything is within your
limits, **1** when a limit is exceeded, **3** when a limit you set could not judge something
(listed as NOT JUDGED) and **2** on an error. `ac`, `noise` and `tolerance` use the same codes.

**Mesher.** `solve`, `ac`, `noise` and `tolerance` mesh with Coppernicus's own mesher, `rust`
([tools/mesher_rs](tools/mesher_rs/README.md)), by default. `--mesher triangle` uses Triangle,
KiPI's own mesher, instead: in a Python install it comes with KiPI; in the packaged app it is an
optional download, fetched with its licence note when you choose it. The flag wins over a
project's `settings.mesher`. Every summary records the mesher in `mesher`. Where the rust mesher
is not installed (coppermesh removed from the environment), a solve that names no mesher meshes
with Triangle and says so in its warnings; one that names `rust` stops with `mesher_unavailable`. In the app, the
**Mesher** box at the top of the setup panel chooses it for every solve and is kept for the next
start; a project's `settings.mesher` wins (the box then shows it, locked). The status bar and the
HTML report name the mesher each result was meshed with. See [the mesher](docs/mesher.md).

**AC mesh edge.** Unless the project sets `ac: max_edge_mm`, the AC, noise and tolerance solves
use the mesher's own default: 0.5 mm with rust (finer than KiPI's 1.0 mm, so that copper loops
are resolved as Triangle resolves them at 1.0 mm), 1.0 mm with Triangle. A value you set wins
for any mesher; with rust, one coarser than 0.5 mm gives a warning (|Z| and the noise can come
out a few percent low; 0.25 mm gives the highest noise accuracy). The results give the edge used
and where it came from (`ac.max_edge_mm_used`, `ac.max_edge_mm_from`).

**HTML report.** Add `--html` to `solve` (and `--open` to open it straight away). Coppernicus
writes one offline HTML file next to the summary. It holds every rail and copper layer as voltage
drop, voltage or current density, with zoom, pan, a label beside the pointer that leads with the
value of the map shown (as in the app) and a readout under the map, plus the problems
table (click a row to zoom), the worst values per rail and the assumptions. It needs no network,
so you can send it to a colleague. On a 10-layer board with four rails it weighs about 6 MB.

```sh
uv run coppernicus solve project.coppernicus.yml --html --open
```

<p align="center">
  <img src="docs/images/report-demo.png" alt="The offline HTML report of the demo board: summary cards, the drop map with sources, loads and hotspots, and the hover readout" width="800">
</p>

## Use it in CI

Coppernicus is also a GitHub Action. Add a workflow to your KiCad repository with
`uses: RaffaeleBiondi/Coppernicus@main` and `project: hardware/*.coppernicus.yml`. On every push
it solves the rails of your project files and writes a summary on the run's page: worst load,
drop, loss and verdict per rail. It attaches the maps and the interactive HTML report, and fails
the check when a limit you wrote in a project file is exceeded. Opt-in inputs add the power
tree (`tree`), the PDN impedance (`ac`), ripple and coupled noise (`noise`) and the tolerance
stack-up (`tolerance`). See [docs/ci.md](docs/ci.md). Signal integrity is not in the Action or
`coppernicus.ci`, and will not be: it needs your IBIS files, which a runner does not have, so it
runs locally (the app, the command line or an agent).

## Use it from an AI agent

`coppernicus mcp` is an [MCP](https://modelcontextprotocol.io) server over stdio. With it,
Claude Code, Claude Desktop or another MCP client can open a board, solve rails, read the drop
and current density, render maps, probe a point and measure a cross-section (of a rail or of
a group of the power tree), compare what-ifs, and solve a project's whole power tree (with
the board temperature), its PDN impedance, its ripple and coupled noise, and each load's
tolerance stack-up, and analyse a signal line (`si_propose_channel`, `si_extract`, `si_solve`,
`si_sweep`, `si_export_spice`, `si_ibis_*`). An agent that only has a shell can use the
[command line](#command-line) with `--json` instead. Registration, the tools, conventions and
a worked example are in [docs/agents.md](docs/agents.md).

For Claude Code there is also a skill that teaches the agent how to use these tools well. It
shows the order of the calls and the answer to give: numbers, then a verdict only against your
limits, then where and why. It also tells the agent never to invent thresholds, and to report
the current-density default's attention items as attention, never as a fail. Install it
once:

```sh
mkdir -p ~/.claude/skills
cp -r skills/analyzing-pdn-with-coppernicus ~/.claude/skills/
```

It starts by itself when you ask Claude whether a rail holds, about voltage drop, current
density, via current or copper heating, PDN impedance, a switcher's ripple or coupled noise, or
a chip's supply tolerance.

For signal integrity there is a second skill, which starts when you ask about overshoot, ringing,
reflections, termination, a series resistor, an impedance profile or an IBIS model:

```sh
cp -r skills/analyzing-si-with-coppernicus "$HOME/.claude/skills/"
```

## Project file

The app writes the project file for you, and it is also easy to edit by hand:

```yaml
board: demo.kipi.json.gz          # relative to this file; a .kicad_pcb works the same way
settings:
  max_edge_mm: 0.5                # largest mesh edge on planes
  via_plating_um: null            # null = engine table (IPC-6012 Class 2 minimum average)
  copper_temp_c: 20.0             # resistivity is referenced to 20 °C
  copper_thickness_mm:            # optional what-if, mm per copper layer (1 oz = 0.035, not 35)
    B.Cu: 0.07                    # the board file is not changed; real changes are made in KiCad
  # min_edge_mm: 0.01             # advanced: smallest element at plated-hole walls (default 0.02)
  # grading: 0.1                  # advanced: element growth away from holes, 0-2 (default 0.2)
  # mesher: triangle              # default rust (Coppernicus's own); triangle is KiPI's; --mesher wins
rails:
- net: +3V3
  sources:
  - name: Supply
    ref: J1
    pins: all                     # or a list of pad numbers; globs like "A*" work
    voltage: 3.3
  loads:
  - ref: U1
    pins: all
    current: 2.0                  # split equally across the pins
  limits:
    max_drop_pct: 0.25            # optional; also max_current_density, max_via_current
```

`copper_thickness_mm` is optional. When set, every solve of the project (app, CLI, MCP, GitHub
Action, power tree) uses that copper instead of the board file's, and the assumptions name the
overridden layers. Leave it out to solve the board as designed. A ground net takes
`max_ground_rise_mv` as its limit. Regulator details (kind, efficiency, input and ground pins)
and links such as ferrites are described in [docs/engine-mapping.md](docs/engine-mapping.md).

**Values from KiCad.** If the board's parts carry power fields, put on the symbol in the schematic
and copied to the footprint by *Update PCB from Schematic*, Coppernicus reads them by default:
`PI_RAIL: +3V3`, `PI_SOURCE: 3.3V`, `PI_LOAD: 2A`, `PI_KIND: ldo`, `PI_INPUT: VIN`, `PI_GND: GND`,
`PI_LINK: 50mOhm`… Every value needs its unit. They win over a project rail of the same net, and a
warning lists the differences. Set `override_board_fields: true` on that rail to keep yours, or
`use_board_fields: false` to ignore the fields. `coppernicus fields board.kicad_pcb` lists them.

## Status

| Feature | Status |
|---|---|
| Voltage-drop, voltage and current-density maps, one layer at a time | ✅ |
| Problems panel: loads ranked by drop, crowding spots, loaded vias; click to zoom | ✅ |
| Pass/fail only against limits you set | ✅ |
| Copper loss per layer and in the vias | ✅ |
| Net ties found automatically and solved as shorts | ✅ |
| Sources and loads picked by clicking pads ("Pick on board"); pads of another net are refused with a message | ✅ |
| Double-click readout of V, drop and \|J\| | ✅ |
| Drop isolines (the same levels on every layer) and current-flow arrows (length ∝ √\|J\|) | ✅ |
| ΔV between two clicked points ("Measure ΔV") | ✅ |
| Nets marked as rails by hand, saved in the project (right-click a net) | ✅ |
| Command line with exit codes for scripts and CI | ✅ 0 no limit exceeded (or none set), 1 a limit exceeded, 3 a limit you set could not judge something, 2 an error (a crash too) |
| AI-agent interface: MCP server (with `solve_tree` for the whole power tree) and `--json` on the CLI ([guide](docs/agents.md)) | ✅ (used from Claude Code) |
| Offline interactive HTML report (`solve --html`, MCP `report` tool); `solve --tree --html` for the whole power tree | ✅ (tested in Chromium and Chrome; Safari and Firefox not yet) |
| Power-tree report: each group's loads and worst card show the tree's judged values (across supply and ground pins, from nominal); `report.html#group=NET` opens a group | ✅ |
| GitHub Action for KiCad repositories (`uses: RaffaeleBiondi/Coppernicus@main`), job summary, artifacts; `fail-on-not-judged` (default on) fails on a limit that could not judge; opt-in `tree` adds the power tree's tables to the job summary | ✅ |
| Sources, loads, converters and links defined in KiCad footprint fields (`PI_RAIL`, `PI_SOURCE`, `PI_LOAD`, `PI_KIND`, `PI_INPUT`, `PI_GND`, `PI_LINK`…) | ✅ read by default from `.kicad_pcb` in the CLI, MCP and Action; KiCad wins over a project rail unless `override_board_fields: true` ([fields](docs/agents.md#kicad-footprint-fields)) |
| KiCad fields, second step: library-level part data without `PI_RAIL` (`PI_KIND`, `PI_EFF`, `PI_IQ`, `PI_VOUT`, `PI_IMAX`, `PI_FSW`), external-inductor bucks (`PI_SOURCE_REF`), links on multi-net parts such as load switches (`PI_LINK_PINS`); I_max judged in the power tree (below) ([how to annotate](docs/agents.md#how-to-annotate-a-kicad-library)) | ✅ |
| KiCad fields, third step: one source terminal on several parts (`PI_SOURCE_REF=BT1,BT5`, e.g. cell holders in parallel; project key `extra_pins`), ground pins on another part (`PI_GND_REF`), and a source's ground terminal on several parts (`PI_GND_REF=BT4,BT8`; project key `extra_ground_pins`), every pad held at 0 V together in the power tree | ✅ |
| Regulator ratings: a regulator or source over its rated output current (KiCad `PI_IMAX` or `current_limit_a`) fails in the power tree, naming where the rating was written; not judged while the tree has not settled or the rail is not solved; the app's Power tree tab shows I max next to I out | ✅ |
| `coppernicus fields` and the MCP `board_fields` call a rail complete as a solve does (a load net behind a link, a source feeding a link or a regulator input) and say what completes it; each power-tree problem carries its detail, place and the limit that judged it with the net it came from (`limit_pct`/`limit_mv`, `limit_from`) | ✅ |
| The app reads the KiCad fields: rails from KiCad are listed [KiCad] and read-only, with Override in project for a what-if; Project → Use KiCad footprint fields turns them off; File → Reload board (Ctrl+Shift+R). Example: `examples/fields` | ✅ |
| Before/after comparison: "Pin baseline", Compare tab (per-load, total and per-layer deltas, settings that changed), "Δ drop vs baseline" map | ✅ |
| Copper loss by layer as a chart (baseline beside current) | ✅ |
| Offline HTML report exported from the app (Export report…, Ctrl+R), with the power tree's page when the tree is solved | ✅ |
| Readout while hovering: a label next to the pointer leads with the value of the map shown as one large number (the drop and its % of the source voltage, V, \|J\|, the Δ drop or °C, as Show picks); View → Hover shows chooses the values under it (V, drop, \|J\|, layer, net) or turns it off (double-click still pins a point) | ✅ |
| The app's look: dark by default with the HTML report's colours; **☀ Light** at the right end of the toolbar (also View → ☀ Light, Ctrl+Shift+L) switches to light and back, kept for the next start; the same look on macOS, Windows and Linux (Qt's Fusion style). The plots follow the theme, in the app and in the HTML pages (files written to disk stay light). The Rail, Impedance, Ripple & noise and Tolerance pages open with their verdict and cards; a result from before a setup change is outlined dashed (solve again); every numeric field shows its unit and takes one ("50 mΩ", "50m" or "0.05") | ✅ |
| First run: a guided start (open a board, pick a net, add a source and loads, solve), ticked as you go and gone after the first solve; Help → Keyboard shortcuts (F1); shortcuts in every toolbar tooltip; icons (Phosphor Icons, MIT) | ✅ |
| The double-click reads exactly the point under the pointer, as the hover does; a ground below 0 V reads as a ground shift; a solve whose setup changed meanwhile is dropped with a message | ✅ |
| Project file v2: regulator kind (source / LDO / switcher), efficiency, quiescent current; input, ground and remote-sense pins; load ground pins; links (ferrites, sense resistors, fuses). Old project files load and save unchanged | ✅ (regulators editable in the app; links set in the project file) |
| Power tree with ground return: regulators as loads on the rail feeding them, ground rise, remote sense; Solve tree (Ctrl+T), Group selector, Power tree tab; `solve --tree` (and `--json`); MCP `solve_tree` | ✅ |
| Where each power-tree drop comes from: each load's and regulator input's drop as parts that add up to it (the source's regulation, each net's copper, each link, the ground), each net's range, drop or rise and loss, each link's voltage across it; shown, never judged ([guide](docs/power-tree.md#where-each-drop-comes-from)) | ✅ `solve --tree --split`, the JSON and MCP `solve_tree`, the HTML report's Split column and Nets table |
| The power tree shown from another 0 V (a part's ground pins, or pads): a display shift with no re-solve, verdicts always from the solve's 0 V; each regulator's output across its own pins (V across, `v_out_across_v`) ([guide](docs/power-tree.md#showing-it-from-another-0-v)) | ✅ app (0 V at), project file (`tree: reference:`), CLI (`--reference`), MCP (`reference`), HTML report |
| Power-tree groups probed, mapped and cut: MCP `solve_tree` returns `tree_id` (`t1`) and a `result_id` per group (`t1:GND`) for `probe` (`relative_to` for the voltage between two points, across groups too), `render_map` and `cut_current`, and `report` takes the tree's id; `solve --tree --probe LAYER@X,Y` on the command line | ✅ |
| A rail solved alone draws the regulator inputs and links it feeds, estimated at nominal voltages | ✅ in the app, the CLI (`solve`, `--json`, `--html`), MCP `solve_project` and the Action; MCP `solve_rail` has no project |
| Optional ground-rise limit (`max_ground_rise_mv`) on a ground net | ✅ (single-rail solves, the power tree, MCP, report and CI summary) |
| Each limit judges its own kind of net: `max_ground_rise_mv` nets at 0 V (grounds), `max_drop_pct` nets with a nonzero nominal; one set on the other kind is reported as not judged, and the rail panel disables the field that does not apply | ✅ |
| Negative rails (type a negative source voltage) and nets at 0 V solved alone show their real voltages: a negative rail's loads sit toward 0 V, a ground rises above 0 V, as in the power tree | ✅ |
| Verdicts list what a set limit could not judge (`not_judged`, with the reason), in JSON, CLI text, report and CI summary | ✅ |
| AI agents can set up and edit project files (`write_project`, `read_project`) | ✅ explicit path, no overwrite without `overwrite: true`, checked before saving |
| KiCad field proposals for a project (`propose_fields`, `coppernicus fields --propose`) | ✅ text to paste into KiCad (library symbol vs schematic instance); KiCad files are never written |
| Compare two revisions of a board (`compare_revisions`) | ✅ per-load and per-layer deltas, via currents, where the drop changed, a Δ map |
| One-step copper weight what-if for agents (`copper_step`; `solve_rail` settings follow the same rule) | ✅ 0.5 / 1 / 2 / 3 oz, one step from the design; bigger changes are made in KiCad |
| Power-tree verdicts: a group passes only when everything its limits apply to was judged. Items that cannot be judged (disconnected, behind a regulator out of regulation, not converged, 0 V nominal, a limit on a net the tree does not solve) give "not judged" and are named | ✅ |
| Regulator inputs judged as loads on the rail feeding them (across input and ground pins); limits per net, a net without its own limit takes its group's main rail's; copper judged against the strictest limit in the group, and a fail names whose limit it used | ✅ |
| What-if copper thickness per layer (`copper_thickness_mm`, optional, at most 1 mm per layer) | ✅ (project file, MCP, and the app: Solve settings → Copper thickness → Edit…; empty = board file) |
| The window fits a 1440 px screen (map bar on two rows) | ✅ |
| Cleared fields mean "not set"; the mouse wheel changes a field only when it is focused; reports fall back to `~/Documents/Coppernicus/results` on a read-only volume; packaged app: Help → Remove downloaded mesher (a mesher in use, e.g. on Windows, is removed at the next start) | ✅ |
| Board temperature (electro-thermal, with the power tree): temperature per layer, the copper heating the drop; `thermal:` in the project or `solve --thermal`; a verdict only against `max_temp_c` / `max_rise_c`. Example: `examples/demo/demo-thermal` | ✅ CLI and app: Temperature tab (options and limits, hottest copper per layer with the nearest part, history, a cost and memory estimate before solving, Cancel) and a Board temperature map with hover readout |
| Board temperature for agents and CI: MCP `solve_tree` takes `thermal` and `thermal_options`, gives a size and memory estimate first and refuses a solve over this machine's memory unless confirmed (`solve_too_large`); a Board temperature section with each layer's map in the tree report; CI judges it with the `tree` input (1 fail, 3 not judged); rail by rail its limits are listed as NOT JUDGED | ✅ |
| Board temperature over time: `coppernicus thermal-transient PROJECT` and MCP `solve_thermal_transient`: load states in sequence (a boot, idle, off), several timelines, the parts' heat capacity from their 3D models or yours; the board's temperature, not the chip's; the time-step error always shown; a verdict only against the limits you set. Example: `examples/transient` ([how](docs/thermal.md#temperature-over-time)) | ✅ CLI and MCP (CSV, PNG, JSON, HTML); not in the app or the Action yet; not calibrated against a measurement |
| AC PDN impedance \|Z\|(f) per probe: `coppernicus ac PROJECT` (CSV + PNG); a verdict only against your target (or KiPI's formula from your tolerance, step and slew). Example: `examples/pdn` | ✅ CLI and app: Impedance tab (probes, capacitor models and sweep edited and picked on the board, cost and memory estimate before solving, \|Z\|(f) plot with your target and the not-judged band, Cancel, CSV/PNG export, Ctrl+I) |
| Ripple and coupled noise: `coppernicus noise PROJECT` wraps KiPI's solve_noise: the regulators' ripple and each victim's coupled noise at its receiver, judged only against a noise margin you set; not judged while one of KiPI's defaults stands in (Coss/Qrr, a missing switch net, a listed capacitor KiPI draws no loop for, harmonics cut short). Example: `examples/noise` | ✅ CLI and app (Ripple & noise tab: aggressors, phases, victims, waveforms and field maps, Cancel, export) |
| AC PDN impedance for agents and CI: MCP `solve_ac` (CSV/PNG paths, a size and memory estimate first, refused over this machine's memory unless confirmed), `coppernicus ac --html`, the Action's opt-in `ac` input (1 fail, 3 not judged) | ✅ |
| Ripple and coupled noise for agents and CI: MCP `solve_noise` (CSV/PNG paths, a size and memory estimate first, refused over this machine's memory unless confirmed), `coppernicus noise --html`, the Action's opt-in `noise` input (1 fail, 3 not judged; the ripple and the radiated estimate are never judged) | ✅ |
| Tolerance stack-up for agents and CI: MCP `solve_tolerance` (the CLI's document, every AC and noise solve sized first, refused over this machine's memory unless confirmed), `coppernicus tolerance --html`, the Action's opt-in `tolerance` input (1 fail, 3 not judged; KiPI's transient estimate never judged) | ✅ |
| Component models in KiCad library fields: a capacitor's `PI_ESR`, `PI_ESL`, `PI_DIELECTRIC`, `PI_VRATED` (`PI_C`, else its Value) feed the AC impedance and the noise, never with a default (a missing field: not judged, naming it); a load's `PI_TOL` / `PI_DC_TOL` / `PI_AC_TOL` and a regulator's `PI_ACC` feed the tolerance stack-up ([fields](docs/kicad-fields.md)) | ✅ CLI, MCP, CI and app (the Impedance tab lists the capacitor models from KiCad fields, read-only) |
| Current-density default: spots above 60 A/mm² at 1 oz, scaled ×√(35 µm / t) per layer (≈85 at 0.5 oz, ≈42 at 2 oz), are flagged ATTENTION, never a verdict; set `max_current_density` to judge them ([why and sources](docs/technical.md#current-density-default)) | ✅ |
| Above every current-density colour bar, the layer's peak \|J\| (mesh-dependent, never judged) and its verdict as the problem list judges it; the colour scale stays at the layer's 99.5th percentile ([how](docs/technical.md#physics)) | ✅ app, PNG maps (CLI and MCP `render_map`), HTML report |
| Tolerance stack-up per load: `coppernicus tolerance PROJECT`: the DC drop on the worst pins (power tree) plus the source's DC accuracy, the ripple from the noise solve (or your `ripple_mv`) and your `transient_mv` (KiPI's estimate shown, never judged), against your `tol` / `dc_tol` / `ac_tol`; judged only with every part known, never on a KiPI stand-in or a default 0. Example: `examples/tolerance` | ✅ CLI and app (Tolerance tab: built from the results the app holds; a stale one counts as missing) |
| Our own mesher, `rust` (coppermesh), the default: the same verdicts as Triangle on every example, the same mesh bit for bit on every platform; Triangle when chosen; the AC mesh edge by mesher (rust 0.5 mm, Triangle 1.0 mm) ([guide](docs/mesher.md)) | ✅ CLI, MCP, app (Mesher box), CI |
| Packaged app: macOS `.dmg`, Windows `.zip`; the rust mesher built in; Triangle an optional download when chosen, checked against `uv.lock` ([install](docs/install.md)) | ✅ macOS built and tried; Windows built and smoke-tested by CI (the release workflow solves the examples with the built app), not yet tried on a real Windows PC; unsigned; from 0.5.1 the files and a `SHA256SUMS.txt` are attached to each GitHub release |
| Speed: SuperLU's symmetric ordering for the board temperature and DC solves (about half the time and memory of the electro-thermal solve on a large board; `COPPERNICUS_SUPERLU_ORDER=off` restores KiPI's); a DC system above KiPI's 200,000-unknown direct limit factorized directly up to 400,000 unknowns instead of solved with AMG-CG (about half the time on large rails for about a quarter more memory, equal within 1e-9; `COPPERNICUS_DC_DIRECT_MAX=0` or empty restores KiPI's rule, any other value sets the ceiling); a faster bit-identical board opening (`COPPERNICUS_FAST_TRIM=0` restores KiPI's) ([details](docs/technical.md#physics)) | ✅ on by default, each factorization checked as KiPI checks its own |
| Signal integrity for single lines: channel proposed from the board and confirmed by you, Z0 and delay per section with their estimated error, transient with simplified or IBIS models at the IBIS corners, measurements and delays pad to pad, verdicts only from IBIS data, a JESD8 preset you chose or your limits ([guide](docs/signal-integrity.md)). Example: `examples/si` | ✅ 0.6, CLI (`coppernicus si ...`), MCP and HTML report (interactive plots with a hover readout); the app's Signal integrity pages (0.6.x: SI setup, Channel with a small board map, Waveforms; the same numbers as the CLI, checked on the examples); local only, not in the Action |
| SI sweeps (IBIS corners, series resistor values, driver buffers, receiver load capacitance, stackup variants), the ngspice netlist export, and your own IBIS library outside every project | ✅ 0.6, CLI and MCP |
| Benchmark harness for every step (`tools/bench`): wall time, CPU, peak memory and a fingerprint of the result per step, compared before and after a change ([README](tools/bench/README.md)) | ✅ developer tooling |

Tested on macOS. The test suite runs in CI on Ubuntu, macOS and Windows, all required; the desktop app itself has not been tried on Windows yet (the Windows build is made and smoke-tested by CI only). The engine also reads ODB++
and HyperLynx files, which have not been tried through Coppernicus yet, and, experimental from 0.5.3,
EasyEDA Pro projects (`.epro2`, through KiPI 1.0.2's new reader, tried only on KiPI's own small sample,
which is not a routed board: no solve on a routed EasyEDA Pro board has been tried, which is why they
are experimental; their rails, sources and loads come from the project file).

## More documentation

- [Changelog](CHANGELOG.md): what changed in each release.
- [Installing the packaged app](docs/install.md).
- Feature guides: [signal integrity](docs/signal-integrity.md), [power tree](docs/power-tree.md), [KiCad fields](docs/kicad-fields.md), [what-if and compare](docs/what-if-and-compare.md), [HTML report](docs/html-report.md), [board temperature](docs/thermal.md), [PDN impedance](docs/ac-impedance.md), [ripple and coupled noise](docs/noise.md), [tolerance stack-up](docs/tolerance.md), [the mesher](docs/mesher.md), [CI](docs/ci.md), [agents](docs/agents.md).
- [How it works](docs/technical.md): architecture, physics, validation, repository layout.
- [Stage-1 analysis of KiPI](docs/kipi-analysis.md), the engine underneath.
- [The road to 1.0](docs/superpowers/plans/2026-11-30-road-to-1.0.md): what 1.0 means, what is left and the tests still to do.
- [Workstreams](docs/workstreams.md) and the [first roadmap plan](docs/superpowers/plans/2026-11-24-coppernicus-roadmap.md), both done.

## Acknowledgements

- **[KiPI](https://github.com/drewsum/KiPI)** by Drew Maatman (GPL-3.0-or-later). Its engine
  does the import, meshing and solving.
- **[padne](https://github.com/atx/padne)** by Josef Gajdusek (GPL-3.0): KiCad-native 2.5D FEM
  DC voltage-drop solver. Prior art.
- Coppernicus meshes with its own mesher, written from the published papers of Jim Ruppert
  and Jonathan Richard Shewchuk ([sources](tools/mesher_rs/DESIGN.md#sources)).
- KiPI meshes with [Triangle](https://www.cs.cmu.edu/~quake/triangle.html) by J. R. Shewchuk,
  optional in Coppernicus, whose notice reads in part: *"Private, research, and institutional use is free. […]
  Distribution of this code as part of a commercial system is permissible ONLY BY DIRECT
  ARRANGEMENT WITH THE AUTHOR."* The full text is quoted in the [analysis](docs/kipi-analysis.md).

## License

Coppernicus is free software under the **GNU General Public License v3.0 or later**. See
[LICENSE](LICENSE).
