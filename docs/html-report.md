# The HTML report

The report is one HTML file that holds a whole analysis: every solved rail, every copper layer
as a map you can zoom and point at, the problems, the verdict and the assumptions. It needs no
network and no installed software beyond a current browser (tested in Chromium and Chrome;
Safari and Firefox not yet),
so you can send it to someone who does not have Coppernicus, or attach it to a design review.

<p align="center">
  <img src="images/report-demo.png" alt="The HTML report of the demo board: the verdict against the 0.25 % limit, the worst values, the B.Cu drop map and a hover readout" width="820">
</p>

## Make one

- **App:** **Export report** (Ctrl+R) writes the report of every rail you have solved. The Save
  dialog starts in `results/` next to the project file. With the power tree solved, the tree's
  page ([below](#the-power-tree-report)) is written beside it, with the command line's
  `_tree_report` suffix: `demo_report.html` → `demo_tree_report.html`. With only the tree
  solved, the dialog is for the tree's page alone.
- **Command line:** `coppernicus solve PROJECT --html` writes `<out>/<project>_report.html`
  (`<out>` is `results/` next to the project file unless `--out` says otherwise); `--html PATH`
  writes it elsewhere, and `--open` also opens it in the browser.
- **Power tree:** `coppernicus solve PROJECT --tree --html` writes one page with every group of
  the tree and the tree's tables ([below](#the-power-tree-report)); an agent writes the same
  page with the MCP `report(result_ids=["t1"])` after `solve_tree`.
- **Impedance:** `coppernicus ac PROJECT --html` writes its own page ([below](#the-impedance-page)).
- **Ripple and noise:** `coppernicus noise PROJECT --html` writes its own page
  ([below](#the-noise-page)).
- **Tolerance stack-up:** `coppernicus tolerance PROJECT --html` writes its own page
  ([below](#the-tolerance-page)).
- **Signal integrity:** `coppernicus si solve PROJECT --html` and `coppernicus si sweep PROJECT
  --html` write their own pages ([below](#the-signal-integrity-pages)).
- **Temperature over time:** `coppernicus thermal-transient PROJECT --html` writes its own page
  ([below](#the-thermal-transient-page)).
- **CI:** the GitHub Action attaches the report to every run, in the `coppernicus-results`
  artifact (see [CI](ci.md)).
- **Agents:** the MCP tool `report` writes one page for the results of a session (see
  [Agents](agents.md#html-report)).

Board files are only read; the report goes where you say, never next to a board elsewhere.

Every page opens dark. The **☀ Light** button at the top right switches it to light and
**☾ Dark** switches it back. The browser keeps the choice for the next page where it allows
storage; some keep nothing for a page opened from disk. Plots (the |Z|(f) curves, the noise
waveforms) follow the page: in the dark theme they are shown inverted, their hues turned back,
so the panel goes dark and red stays red. Maps (the board-temperature and the H and E field
maps) keep their colour scales on a white panel in both themes. The PNG files written beside
the page are always light, as they are attached and printed; the app's plots follow its theme
on screen, and the app's Export writes the same light files.

## What it holds

For each rail, chosen at the top of the page:

- **The verdict**, which names the limits you set: *PASS*, *FAIL*, or *not judged* when there
  are none, or when a limit could not judge something (it then says what and why).
- **The worst values:** worst load, largest drop on the copper, copper loss and where most of
  it is, the strongest current crowding, the most loaded via.
- **The maps**, one per copper layer: **Drop** (how many mV each point is below the source),
  **Voltage** or **Current density**. Scroll to zoom, drag to pan, **Fit** to see the whole
  board; toggles show or hide the sources, the loads and the crowding spots. Point at the map:
  a label next to the pointer leads with the value of the map shown in large type, worded and
  rounded as in the app (the drop with its % of the source voltage, the voltage, or |J|), then
  the drop's side and the layer; the line under the map gives the voltage, the drop and |J|
  there with more digits. The label hides off the copper and when the pointer leaves the map.
  On **Current density**, above the colour bar: the layer's **peak** |J| (marked
  mesh-dependent) and its verdict as the problem list judges it, for example *limit 60 A/mm²: FAIL · worst spot 89.1 A/mm² over 3.02 mm²*,
  *limit 60 A/mm²: pass*, or with no limit of yours *default 60 A/mm² (attention): 3 spots
  above* or *below* ([the rule](technical.md#physics)). It follows
  the layer and the rail shown. The colour scale tops at the layer's 99.5th percentile of |J|.
- **Problems**, fails first: click a row to zoom to it. *FAIL* appears only against the limits
  you set. An amber *ATTENTION* badge marks a crowding spot above Coppernicus's
  current-density default ([why](technical.md#current-density-default)): never a verdict, and
  the verdict line counts them apart.
- **Loads and sources**, with each load's voltage at its worst pin, its drop and how it
  compares with the drop limit; **where the power is lost**, per layer, in the vias and in the
  links; the **settings**, the **assumptions** and the **warnings**.

The drop is measured the way the app shows it: below the source voltage on a positive rail,
toward 0 V on a negative one, as a rise above 0 V on a ground, and as a **ground shift** (how
far below 0 V) on a ground under a negative rail. The colour bar names which.

A link ending in `#group=NET`, for example `report.html#group=+3V3`, opens that rail instead of
the first one.

## How the maps are stored

A large board's mesh is too big to put in a page, so each layer is sampled on square cells: the
voltage at each cell centre is taken from the full-resolution triangle that holds it, and |J| is
that triangle's value. Both are kept to 16 bits and compressed.

- The readout gives the values **at the centre of the cell under the pointer**, says so, and
  states the cell size and the storage step. It never interpolates between cells.
- The summary numbers, the problems and the tables come from the full mesh, not from the cells.
- Features smaller than a cell, such as a hole or a very thin track, can look blocky or vanish
  in the map; the numbers stay exact.
- The cell size is chosen per report to keep the file under about 30 MB. The demo board's
  report is about 2 MB.

## The power tree report

`coppernicus solve PROJECT --tree --html` writes one page for the whole [power tree](power-tree.md):
a tab per group (a rail with the nets its links and net ties join, or a ground net), and below
them the tree's own tables: the regulators, the loads with the voltage across their pins, and
the links. Here, the power chain with a 1 % limit on +3V3 and on +1V8 and a 30 mV limit on GND
(limits only for the example), opened on its +3V3 group with `#group=+3V3`:

<p align="center">
  <img src="images/report-tree.png" alt="The power-tree report on the +3V3 group of the power chain: FAIL, the nets +3V3 and +3V3_F joined by the ferrite, worst load U2 (input) at 147.1 mV, 4.46 % from 3.3 V nominal, the drop map and the problems" width="820">
</p>

Shown from another 0 V (`--reference`, the project's `tree: reference`, or **0 V at** in the
app before it writes the page; see [the power tree](power-tree.md#showing-it-from-another-0-v)),
each group's **voltage map and its readout** read from that 0 V ("V = 0.0327794 V from 0 V at
U1's ground pins") and the voltage scale note says where the solve's 0 V sits. The drop or
rise map, its % and its words, the tables and every verdict stay in the solve's frame; a note
in each group says so. Without a reference the page is as before.

In a group, the **loads table and the worst-load card show what the tree judged**: the voltage
across each load's supply and ground pins (a regulator's input pins, for a regulator the group
feeds) as a mean over the pins (*Across, mean*) and at its worst pins (*Worst pins*, the lowest
supply pin minus the highest ground pin), its drop from its nominal voltage, which is taken at
the worst pins, and the tree's verdict, each by its own net's limit. A note under the table
says why the two voltages differ on a part with several pins.
The **map** is the copper drop below the group's source output, as its scale says: the two
differ by the ground's rise and by the source's own output voltage. Here U2's input is judged
at 147.06 mV (4.46 %) across its pins, against the +3V3 limit of 1 %: *FAIL*.

The loads table's **Split** column opens each drop part by part: the source's regulation, the
copper of each net on the way, each link, the ground back to the source's ground pins, and their
total, which is the drop ([where each drop comes from](power-tree.md#where-each-drop-comes-from)).
Under it, the group's **Nets** table gives each net its lowest and highest voltage, where it is
fed from (its source's pins, or the side of the link it is reached through; on a ground, the
pins holding it at 0 V), its drop from there (a ground: its rise), the point where it is
furthest from there and its copper and via loss; a row zooms the map to that point. A note
says how links in parallel or in a loop were attributed, when there are some. Both are shown,
never judged.

### Board temperature

When the tree is solved with the [board temperature](thermal.md) (`--thermal`, or a project that
enables it), the page adds a **Board temperature** section: the verdict against your
`max_temp_c` / `max_rise_c`, the grid peak with its nearest pad (shown, never judged; with
`dissipation_w` or `regulator_heat: part_pads` a limit it exceeds does not pass), the
hottest solved copper of each layer with its rise and nearest pad, each load's drop at the
ambient and electro-thermal, the watts you entered per part (`dissipation_w`), the assumptions, and each
copper layer's temperature map, all on
one scale from the ambient to the peak. The maps are kept inside the page.

<p align="center">
  <img src="images/report-thermal.png" alt="The Board temperature section of the thermal demo's tree report: FAIL against a 15 °C rise, F.Cu 42.29 °C at J1.1 and B.Cu 41.77 °C, the load drops at the ambient and electro-thermal, and the F.Cu and B.Cu temperature maps" width="820">
</p>

## The impedance page

`coppernicus ac PROJECT --html [PATH]` writes one page of the [PDN impedance](ac-impedance.md):
the verdict, and for each rail its |Z|(f) plot with the targets and the band below the source's
control-loop bandwidth, its probes with their worst |Z| against their targets, the assumptions
and the warnings. Like the other pages, everything is inside the file.

<p align="center">
  <img src="images/report-ac.png" alt="The impedance page of the pdn example: FAIL, the |Z|(f) plot of +3V3 against GND with the 50 mΩ target and the open-loop band below 100 kHz, and probe U1's worst |Z| of 159.8 mΩ at 100.1 kHz" width="760">
</p>

## The noise page

`coppernicus noise PROJECT --html [PATH]` writes one page of the
[ripple and coupled noise](noise.md) (default `<out>/<project>_noise_report.html`): the
verdict, and for each aggressor its operating point and hot loops, the waveforms plot, the H
and E field maps above the board, the ripple table (marked never judged), the victims table
(peak, what dominates, margin, % of the margin, verdict and its reason; a line already past
its threshold reads "none left: past its threshold" as its margin, and a dash as its %), the
stand-ins, the
radiated estimate (for scale, never judged), the assumptions and the warnings. Everything is
inside the file. In CI, the Action's `noise` input writes it with the other results when `html`
is on.

<p align="center">
  <img src="images/report-noise.png" alt="The noise page of noise-tight: verdict fail, the ripple table marked never judged, the victims table with SIG_LOOP 648.4 mV against a 500 mV margin, 130 %, FAIL and its reason, the stand-ins (none) and the radiated estimate for scale" width="760">
</p>

## The tolerance page

`coppernicus tolerance PROJECT --html [PATH]` writes one page of the
[tolerance stack-up](tolerance.md) (default `<out>/<project>_tolerance_report.html`): the
verdict, every failed and not-judged entry with its reason (a misspelt key or a tolerance lost
to a KiCad-fields rail included), the warnings, and for each load its four parts (mV below and
above nominal, where each came from; a missing part says "missing", with its least value where
known and what to enter, never 0), KiPI's transient estimate (shown, never judged), and its
checks (the tolerance, the total, what it allows, the margin, the verdict and its reason; an
incomplete check's total is "at least" and its margin "at most"); then the assumptions and each
solve's estimate. In CI, the Action's `tolerance` input writes it with the other results when
`html` is on.

<p align="center">
  <img src="images/report-tolerance.png" alt="The tolerance page of tolerance-tight: verdict fail, U2's four parts (DC drop 27.05 / 0 mV from the power tree, accuracy 18 / 18 mV, ripple 7.822 / 10.53 mV from the noise of U1, transient 30 / 30 mV entered), KiPI's estimate shown, never judged, and the checks: DC and AC pass, the total 82.88 / 58.53 mV against 54 / 54 mV fails" width="760">
</p>

## The thermal transient page

`coppernicus thermal-transient PROJECT --html [PATH]` writes one page of the
[board's temperature over time](thermal.md#temperature-over-time) (default
`<out>/<project>_thermal_transient_report.html`), for every timeline solved. From the top:

- **The verdict**, only against the temperature limits you set: each limit with the highest
  temperature, the estimated time-step error there (a limit passes only with twice it added), when it was
  first exceeded and where the limit comes from. A limit that could not be judged is listed with its reason, and then the page says *not judged*, or *FAIL* when another limit
  fails: never *PASS*. Without a limit it says *not judged* too.
- **The time-step error** of each timeline, from the same run at half the time step: how much, when
  and where it was largest, up to when it was checked, and the states too short for it. It is an
  estimate of the accuracy, never a verdict. It
  does not cover the heat capacities, the convection or the grid.
- **Temperature over time**, one plot per timeline, all on one temperature scale: the board's
  hottest cell, the probes, and the board under the hottest parts and under the parts with a limit.
  A click on a name hides or shows its curve; **Choose among … parts** adds others, and switches
  the parts' curves between the hottest cell and the mean. The strip along the time axis names the
  load state. Point at a curve for its value; the line under the plot then gives every curve
  shown at that time, and the time-step error there. Zoom as on the
  [signal integrity plots](#the-signal-integrity-pages).
- **Board temperature at the saved instants**: the slider goes through the saved maps of the
  timeline chosen, on one colour scale for every instant and every timeline. The instant is also
  marked on the curves, and a click on a timeline's plot shows the saved map nearest to that time.
  Point at a map for the temperature of its cell. The maps are seen from the top.
- **Timelines compared**, with two timelines or more: the same place in each of them, overlaid,
  with its highest temperature, when, and at the end.
- **The tables**: highest and final temperatures, heat capacity, heat of each load state (with the watts you
  entered per part, in a column of their own) and energy; then the assumptions. The warnings are above the plots.

A part's curve is the board's temperature under it, not the part's own.

Keyboard: Tab reaches each plot and map. On a plot, the left and right arrows move the readout
(Shift: larger steps), `+` and `−` zoom in time, `0` resets and Enter shows the nearest saved map. On
a map, the arrows read its cells, starting from the hottest.

The curves and maps are stored in small steps (the page says which, 0.001 °C or more), the tables
are the solve's own numbers. Three timelines of 600 s in steps of 0.5 s, with 120 parts and 21
saved instants each on a 320 × 200 grid, make a page of about 3.6 MB. The size is bounded: at
most 300 parts, the hottest, have a curve (and any part with a limit); a timeline of more than
4000 samples (fewer when there are very many curves) is thinned, and the page says how far its
lines pass from the samples left out; maps over 16 MB in all have their cells merged, each
showing the hottest it holds, and the page says so.

## The signal integrity pages

`coppernicus si solve PROJECT --html [PATH]` writes one page of the
[signal integrity](signal-integrity.md) solve (default `<out>/<project>_si_report.html`): the
run's verdict, the extraction's mode and target (full, or [quick](signal-integrity.md#the-quick-level)
with its own target), and for each channel its verdict (Z0 and waveforms), the waveforms plot of every
probe, the Z0 profile with the sections that decide the Z0 verdict, each corner's step and its
accuracy, the measurements per probe and edge, the delays pad to pad, every verdict with its
source, the estimate of the loss the transient leaves out, the assumptions and the warnings.

`coppernicus si sweep PROJECT --html [PATH]` writes the sweep's page (default
`<out>/<project>_<channel>_si_sweep_report.html`): the verdict and the items that decide it (each
with its run, corner and edge), the extraction's mode and target, the estimate (the extractions, then the transients expected and
worst case), the runs not run and why, a table comparing the runs, one overlay plot per kind swept,
each run's own results, and how the accepted time step was reused across the runs (rule D).

The plots are drawn by the page itself, from the document's own numbers held in the file (no library, no
network), in the page's light or dark theme:

- **Waveforms** (one panel per probe, the corners of a solve or the runs of a sweep overlaid; a sweep
  overlay holds the nominal and each run of the kind): point at a curve and the page names the curve
  (probe, corner or run), the time and the voltage of the sample nearest to the pointer, under the plot and
  in a label beside it. The receiver's thresholds (VIL, VIH) are drawn dashed and the driver's levels dotted,
  as the document gives them; each line is named with the corners it holds for when they differ (an IBIS
  driver's levels are per corner). A sweep overlay draws the nominal run's thresholds and levels. A click on a
  curve's name in the legend hides or shows it.
- **Z0 profile** (one panel per route): point at it and the page gives the position, Z0 with its
  estimate (the band the estimate spans) and the section (layer, width, extent, net), its accuracy class
  and verdict, and the discontinuity it lies over. Sections not within the extraction target are dashed; the
  Z0 limits, when set, are drawn dashed red.
- **Zoom** on both axes: drag a box, or hold Ctrl or Cmd and use the wheel to zoom about the pointer (a plain
  wheel scrolls the page). The **Reset zoom** button or a double click goes back.

The waveform samples are those of the waveform CSV the solve wrote next to the document (the page reads
the file the document names; when it is not found the page says so instead of drawing). A curve of more than
4000 samples is **decimated** to at most 4000: it keeps its first and last sample, every peak and dip that the
curve leaves by more than 1 % of the probe's swing (lowest to highest) before it turns back (a ringback dip
included), and, in each stretch of equal length, the lowest and the highest sample of every probe. When the
peaks and dips alone would take more than half of the 4000, the share is raised (2, 5, 10, 20 or 50 %), and the
page says which share was used; a curve that turns more often than that keeps only each stretch's lowest and
highest sample, and the page says that a peak and a dip inside one stretch may merge. The page states how many
curves were cut and from how many samples; the tables and the CSV hold every value. A figure that cannot be
drawn says so in its place; the other figures are still drawn. In a sweep, a run that reused the
nominal's extraction shows no Z0 profile of its own (it is the nominal's).

The plots need JavaScript; without it the tables hold the numbers. They are checked in a headless Chromium
(no console error, the hover readout, zoom and reset). The desktop app's SI pages (0.6.x) show the same
waveforms with the same hover readout and their Export… writes this page; the MCP SI tools write the
PNG and CSV files but no page.

## Documentation

- [Signal integrity](signal-integrity.md): single lines, their Z0, waveforms and verdicts.

- [Power tree](power-tree.md): regulators, ground return, groups and verdicts.
- [Board temperature](thermal.md): the electro-thermal solve of the power tree, and the temperature over time.
- [PDN impedance](ac-impedance.md): |Z|(f) at the probes, against your targets.
- [Ripple and coupled noise](noise.md): a switcher's ripple and the noise in victim nets, against your margins.
- [Tolerance stack-up](tolerance.md): each load's DC drop, accuracy, ripple and transient, against your tolerances.
- [KiCad footprint fields](kicad-fields.md): the power data on the parts, in KiCad.
- [What-if and compare](what-if-and-compare.md): copper thickness, Pin baseline, revisions.
- [HTML report](html-report.md): the offline pages of a solve, the power tree, the impedance, the noise, the tolerance stack-up and signal integrity.
- [CI](ci.md): the GitHub Action for KiCad repositories.
- [Agents](agents.md): the MCP server and the `--json` command line for AI agents.
