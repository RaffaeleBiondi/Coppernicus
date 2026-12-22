---
name: analyzing-pdn-with-coppernicus
description: Use when asked whether a PCB power rail "is OK" or "holds", about IR drop / voltage drop at a chip, current density, current crowding, via current, copper heating, PDN impedance, DC-DC ripple or switching noise coupled into a signal net, a chip's supply tolerance stack-up, or a what-if on copper thickness, via plating or temperature, for a KiCad (.kicad_pcb), ODB++, HyperLynx or EasyEDA Pro (.epro2, experimental) board, and the Coppernicus MCP tools (open_board, solve_rail, render_map, cut_current…) or the `coppernicus` CLI are available.
---

# Analyzing a PDN with Coppernicus

## Overview

Coppernicus solves DC current flow on the real copper (planes, tracks, pads, vias) of one net
and returns drops, current density, via currents and losses. **It gives facts, not verdicts.**
A verdict exists only against limits the user gave. Coppernicus's documented current-density
default raises attention items, never a verdict (below). Your job is to measure, explain where
and why, and ask for what is missing.
Signal lines (overshoot, ringing, reflections, a series resistor, IBIS models) are the
[SI skill](../analyzing-si-with-coppernicus/SKILL.md)'s.

## Workflow (MCP tools)

1. `open_board(path)`: absolute path. The board file is opened read-only. Never edit it.
2. `list_nets(board_id)`, then `net_parts(board_id, net)`: the parts and pins on the rail.
   Through vias touch every layer, so read `layers_with_copper` (tracks or zones) to see where
   a rail really runs, not `layers`.
3. Sources and loads come from the user, or from the parts' KiCad fields (`PI_RAIL`,
   `PI_SOURCE`, `PI_LOAD`, `PI_KIND`, `PI_INPUT`, `PI_GND`, `PI_LINK`, and the library
   symbol's `PI_VOUT`, `PI_IMAX`, `PI_FSW`; `PI_SOURCE_REF` for an external-inductor buck or,
   as a list, a battery of cell holders in parallel; `PI_GND_REF` for ground pins on another
   part or, as a list on a source, one ground terminal on several holders, every pad at 0 V;
   `PI_LINK_PINS` for a load switch), which
   `board_fields(board_id)` lists and `solve_project` / `solve_tree` use by default. Numbers
   from the fields are the designer's, not yours: say "from KiCad field PI_LOAD" when you
   report them. For a net the fields define they win over the project file's rail; report
   every `board_fields_warnings` entry (an ignored project rail and how it differs) to the user.
   - **Source** = where the rail is regulated, at its voltage. For a buck regulator, that is the
     output inductor's output pad or the output-capacitor node, not the SW pin.
   - **Loads** = the parts drawing current, with their worst-case current.
   - If the source is a connector, the drops off the board (cable, contacts, the upstream
     supply) are not included. Say so.
   - If the currents are unknown, ask for them. Meanwhile, measure **transfer resistances**
     instead of guessing currents:
     - run one solve per load, with that load at 1 A and **the other loads kept at 0 A**, so their
       drops are reported too;
     - each solve gives one column of mV per A at every load;
     - at fixed temperature the drops add up: drop_k = Σ_j R_kj · I_j.
4. `solve_rail(board_id, net, sources=[{ref, voltage_v, pins?}], loads=[{ref, current_a, pins?}], limits?)`.
   Pass `limits` only if the user gave them.
5. `get_problems(result_id, limits?)` re-judges without re-solving. Limits:
   `max_drop_pct`, `max_current_density_a_mm2`, `max_via_current_a`, and
   `max_ground_rise_mv` for a net at 0 V (a ground solved on its own: 0 V source, return pins
   as loads); a limit of the wrong kind for the net is not judged. Problem kinds: `load`,
   `hotspot`, `via`; `rise` (the copper furthest from 0 V, signed, only with
   `max_ground_rise_mv`); `return` (a ground return pin in the power tree). A load's worst pin
   voltage is `v_worst_v` (not `v_min_v`, which is the best pin on a negative rail).
6. Explain with `render_map` (field `drop`, `current` or `voltage`; `region_mm` zooms; look at the
   image), `probe(layer, x_mm, y_mm)` and `cut_current(layer, x1, y1, x2, y2)`. Use the cut to
   **measure** a neck or track width and the current through it. Do not back-compute widths
   from J or read them off a PNG.
   - A `current` map's image writes above its colour bar "Peak X A/mm² (mesh-dependent)" (the
     layer's point maximum, never judged) and, when a limit or the default applies, the
     layer's verdict line as the problem list judged it (spot means). The colour scale
     (`scale_a_mm2`) tops at the layer's 99.5th percentile: its top is not the maximum.
7. What-if: for copper weight, `copper_step(result_id, layer, "up"|"down")` moves one layer one
   standard weight (0.5, 1, 2, 3 oz) and returns the comparison; it refuses bigger jumps, which
   are design changes made in KiCad. For plating or temperature, re-solve with
   `settings={"via_plating_um": ...}` or `copper_temp_c`, then `compare_results(a, b)`.
   - `copper_thickness_mm` is an optional what-if, in mm (1 oz = 0.035, not 35). It never
     changes the board file; real changes of copper weight are made in KiCad.
   - In `solve_rail` and `write_project` it takes only a standard weight one step from the
     design's thickness on that layer (or the design's own value); anything else is refused.
     Do not try other values: use `copper_step`, or tell the user the change is made in
     KiCad. A value the user typed into their project stays as it is.
   - The stack is rebuilt around the new thickness, so via barrels get longer when it thickens.
     A net with no copper on that layer can still move slightly. Do not read that shift as a
     copper effect.
   - A project file can hold the same setting. If a result's assumptions start with
     "What-if copper thickness", say so: the numbers are not the board file's copper.
8. Power tree: `solve_tree(project_path)` solves a project's rails and grounds together
   (regulator input currents and the ground return exact; when a ground net is solved, it
   needs every load's and regulator's ground pins). Read `loads[].drop_mv` / `drop_pct`
   (supply minus ground, from nominal), the VRMs' `regulation`, and each group's problems.
   It returns `tree_id` ("t1") and each group's `result_id` ("t1:GND"): `probe`,
   `render_map` and `cut_current` take a group's id, and `report(result_ids=["t1"])` writes
   the tree's page for the user (every group's maps and the VRM and load tables). A probe on
   a group says `drop_word` ("drop", "rise" or "shift") and `drop_unit`: quote the number with
   them. For the voltage between two points, probe with `relative_to` (`{layer, x_mm, y_mm}`
   or `{pad: "U3.2"}`, `result_id` for another group of the same tree): `delta_v`, e.g. a
   chip's supply pad against its ground pad. `get_problems`, `copper_step`, `compare_results`,
   `compare_revisions` and `propose_fields` refuse tree ids (the hint says what to use).
   - Where a drop comes from: `loads[].segments` and `vrms[].segments` split each drop into
     the source's regulation, each net's copper, each link and the ground, adding up to
     `drop_mv` (`input_drop_mv`); `groups[].net_split` gives each net's range, drop or rise
     and losses, `links[].across_mv` each link's voltage. Shown, never judged: use them to say
     where the drop is, never as a verdict.
   - Another 0 V: `solve_tree(project_path, reference={ground_of: "U1"})` (or `{pads: ["U3.2"]}`)
     shows the tree from that part's ground pins: a display shift, not saved. The document's
     values stay in the solve's frame; `reference.offset_v` is what to subtract from an
     absolute voltage you quote, a probe adds `voltage_from_reference_v`, and every drop, rise
     and verdict is unchanged. `vrms[].v_out_across_v` is a regulator's output across its own
     pins, from any 0 V.
   - Board temperature: `solve_tree(project_path, thermal=true)` (or the project's
     `thermal.enabled`), with `thermal_options` for this solve. Read `thermal_estimate` first.
     If the call is refused with `solve_too_large`, tell the user the estimate and ask before
     calling again with `confirm_large: true` (or a coarser `grid_mm`); never confirm on your
     own. The temperature is judged only against the user's `max_temp_c` / `max_rise_c`.
     A chip's own heat is counted only when the user gives it, in watts (`thermal: dissipation_w`,
     or `thermal_options.dissipation_w`): ask, never guess one, and say so when none is entered. It is
     added to the other heat: a warning names a part that already had some; ask if it is the same heat.
     The limits judge the solved copper only: with entered watts, or `regulator_heat: part_pads`, one that any
     cell of the board exceeds is `not_judged`. Report the temperature and the part its reason names; it is not a pass.
   - PDN impedance |Z|(f): `solve_ac(project_path)` at the project's probes. It is heavy; each
     rail's `estimate` comes first, and `solve_too_large` means: tell the user, ask, then
     `confirm_large: true`. Judged only against each probe's own target; below the source's
     control-loop bandwidth nothing is judged. Point the user to the `png_file` of each rail.
   - Ripple and coupled noise: `solve_noise(project_path)` answers "how much ripple does this
     switcher put on its rails, and how much noise does it couple into these signal nets?"
     for the project's `aggressors:` and `victims:`. It is heavy: read each aggressor's
     `estimate` first; `solve_too_large` means tell the user the estimate and ask, then
     `confirm_large: true` (never on your own). A victim is judged only against the margin the
     user set (`noise_margin_v`, a preset's own, or the JESD8 levels of an entered `logic_v`);
     never invent a margin or pass one the user did not give. A victim with `stand_ins` (KiPI
     defaults for Coss, Qrr, a capacitor model, guessed ends, a coupling left out) is **not
     judged**, never a pass: name each reason and what to enter. One exception: a line already
     past its threshold when idle has no margin left (`margin_mv` negative, `ratio: null`):
     with the terminations the user entered (`custom`) it **fails** whatever the stand-ins; on
     a preset it is not judged (the preset's terminations may not be the line's). Report its
     margin as none left, never as a percentage. The ripple and the radiated
     estimate are never judged: report the numbers only. Point the user to `png_files` (the
     waveforms, then the H and E field maps), or `coppernicus noise PROJECT --html` for one page.
   - Board temperature over time: `solve_thermal_transient(project_path)` answers "how hot does it get
     during the boot", "does it cool down in time". It needs the project's `thermal: transient:` block
     (load states, timelines, `dt_s`; docs/thermal.md): ask the user for the currents, the durations and
     the watts the chips dissipate by themselves (`dissipation_w`, per state too), never invent them. Read `estimate` first and ask before `confirm_large`. Report `max_c` and `t_s`
     per timeline with `accuracy[].error_c` (the time-step error, an estimate and not a bound), the parts
     that add no heat capacity (`warnings`), and that these are board temperatures: the die is hotter than
     the board under it and faster, and there is no junction estimate. The times rest on estimated heat capacities, not calibrated. Judged only against the
     limits the user set in the block. A limit passes only with twice the time-step error added
     (`error_margin`), with every state resolved by the step (two steps or more) and with every load
     reached; else it is in `not_judged` with the reason, never a pass: when it gives `dt_s_needed`, solve
     again with that `dt_s` (it may take a few tries). Report a state in `accuracy[].unresolved_states` as a peak that is not known.
   - Tolerance stack-up: `solve_tolerance(project_path)` answers "does this chip's supply stay
     within its tolerance?": per load and per side, DC drop + the source's accuracy, ripple +
     transient, and their total, against the `tol_*` / `dc_tol_*` / `ac_tol_*` the user set.
     Read `estimates` first; `solve_too_large` means tell the user and ask, then
     `confirm_large: true` (or `skip_ac` / `skip_noise`). A part not known is missing, never 0,
     so a check passes only with every part known: for a `not_judged` load, name each missing
     part and its `hints` (enter the accuracy, `ripple_mv`, `transient_mv`…). KiPI's transient
     estimate is shown, never judged: never use it as the transient. Never invent a tolerance,
     an accuracy or a ripple. `coppernicus tolerance PROJECT --html` gives the user one page.
9. Before and after a change in KiCad: solve the rail (`result_a`), let the user change and save
   the board, `open_board` again (new `board_id`), solve the same rail with the same sources and
   loads (`result_b`), then `compare_revisions(result_a, result_b)`: per-load drop deltas, via
   current changes, where the drop grew or shrank most, and what could not be matched. Report its
   warnings (different currents mix copper and current).
10. Setting up a project: `write_project(project_path, board_path, rails=[...])` saves the
   rails you agreed with the user to a `*.coppernicus.yml` they can solve again (CLI, app,
   CI). Ask before `overwrite: true` (it replaces their file and drops its comments); report
   every warning, e.g. that the KiCad fields win over a rail you wrote. To move the setup into
   KiCad, `propose_fields(project_path)` gives the `PI_*` text per part (library symbol vs
   schematic instance) for the user to paste; you never edit KiCad files.
11. Hand-off: `report(result_ids?)` writes one offline HTML page for the user. It has every
   layer's maps with zoom, pan and a hover readout, plus the problems, worst values and
   assumptions. Give the user its `path`; you cannot read the page yourself.

A summary's `problems` lists every load, then the top `top` current-crowding spots and the top
`top` vias (default 5 each). Pass a larger `top` to see more vias. Vias carrying under a
millionth of the rail current, and layers whose |J| stays under a millionth of the rail's peak,
are left out as round-off.

Coordinates are in mm in KiCad's frame, with **y down**. Errors return `{"error": {code, message, hint}}`:
follow the hint. `result_evicted` means you must solve again.

**Without MCP**, use the CLI:
- `uv run --project <Coppernicus repo> coppernicus nets|parts BOARD [NET] --json`;
- `coppernicus solve PROJECT.coppernicus.yml --json --out DIR [--top N] [--html]`. The project
  YAML takes `settings: {max_edge_mm, via_plating_um, copper_temp_c, copper_thickness_mm?,
  min_edge_mm?, grading?}` (the last two advanced: the mesh at plated holes);
  `copper_thickness_mm: {B.Cu: 0.07}` is the optional what-if of step 7.
- `--tree` solves the power tree (step 8; `--thermal` with the board temperature). Its JSON
  always holds the split; `--split` prints it in the text, and `--reference U1` (or pads,
  `R12.2,NT1.*`) shows the voltages from another 0 V, verdicts unchanged.
- The mesher is rust (Coppernicus's own) by default. `mesher: "triangle"` (the solve tools'
  argument, the project's `settings.mesher`, the CLI's `--mesher triangle`) meshes with KiPI's
  Triangle: use it only when the user asks, and say so when you report. Where rust is not
  installed, a solve that names no mesher meshes with Triangle and its `warnings` say so: tell
  the user. Every result names its mesher in `mesher`; compare_results warns when two results
  were meshed differently.
- The AC mesh edge (`ac: max_edge_mm`), unset, is the mesher's default: 0.5 mm with rust, 1.0 mm
  with Triangle; AC, noise and tolerance results give it in `ac` (`max_edge_mm_used`,
  `max_edge_mm_from`). With rust, a set value coarser than 0.5 mm adds a warning (|Z| and noise
  a few percent low): report it, and suggest 0.5 mm or unset (0.25 mm for the most accurate
  noise).
- Write the YAML and the outputs outside the board's folder.
- Exit codes: 0 no limit exceeded (or none set), 1 a limit exceeded, 3 a limit that was set
  could not judge something (report each `not_judged` item), 2 an error.
- stdout and the file named by `summary_file` hold the same document. Its `problems` lists every
  load plus the top N spots and vias (`--top N`, default 5).
- A project rail also draws the regulator inputs and links it feeds, estimated at nominal
  voltages: loads named "U1 (input, estimated)" / "FB1 (link, estimated)", with
  `"estimated": true`. Say that these currents are estimates, not the user's numbers. A rail
  with no loads that feeds nothing comes back as `skipped`: say it was not solved; do not
  invent a current for it. MCP `solve_rail` has no project and draws only the loads given, so
  for a what-if on a project rail, change the project's settings and solve the project again.
- `--html` also writes an offline report for the user; its path is in `report_file`. It lets the
  user zoom and read values by hovering, but you cannot read it.
- The CLI has no cut, zoomed map or compare for you, and its only probe is the power tree's:
  `coppernicus solve PROJECT --tree --probe LAYER@X,Y` (repeatable; in `--json`, the
  document's `probes`: group, voltage, drop or rise at each point). Otherwise say that widths
  and point values were not measured. Do not estimate them from J or from a PNG, and do not
  parse the board file for geometry. For those, point the user to the MCP tools, to the
  `--html` report (hover readout), or to the app: `coppernicus gui PROJECT --solve NET`, then
  double-click or **Measure ΔV**.

## Limits: never invent them

Verdicts come only from the user's limits, and so do yours. If the user gave no limit:
- solve **without** `limits`, so the verdict is `not_judged`;
- report the numbers, with what each must be compared against (the regulator's tolerance
  budget, the fab's via-current rule, the design's temperature-rise budget);
- ask the user for the limit.

**The one built-in default: current density.** Without a `max_current_density`, every spot
whose mean |J| is above 60 A/mm² at 1 oz, scaled ×√(35 µm / t) for its layer's thickness
(42.4 at 2 oz), comes back with `severity: "attention"`, with `default_j_a_mm2` and
`thickness_mm`. It is never a verdict: the verdict, `not_judged` and the exit code ignore it.
Report it as "above Coppernicus's current-density default, not a verdict", with the value,
layer, default and thickness, and suggest the board temperature (`thermal: max_rise_c`) or a
user limit to judge it. A `max_current_density` the user sets replaces it (a fail when
exceeded, no attention items). Never pass the default as a limit. Against a user's limit the
result's assumptions say a crowding spot's mean |J| depends on the mesh, with either mesher
(typically 1-2 %, up to about 6 %, more on a spot of a few elements at a sharp corner): report a
spot within a few percent of the limit, or one of only a few elements, as one to read with care.

| Rationalization | Reality |
|---|---|
| "The user wants a quick yes/no" | A yes/no built on your own threshold is your opinion dressed as a result. Give the numbers and ask for the limit. |
| "2 % / 3 % / 5 % drop is typical" | The budget depends on the regulator's accuracy and the chip's supply tolerance. Ask. |
| "1 A per 0.3 mm via is a common rule" | It is folklore, not a standard. Report the via current; the limit is the user's or the fab's. |
| "I'll pass my limit to the tool and label it as mine" | It writes FAIL/PASS into the result and its files. Do not pass limits the user did not give. |
| "50 A/mm² is a safe screening value" | No such universal value exists. Heating depends on width, layer, board and airflow. Coppernicus's own default only raises attention items; it is not a limit. |
| "It is over the 60 A/mm² default, so it fails" | The default is attention only. Short necks often carry more without trouble, and wide copper can heat a lot below it. Give the number; the board temperature or the user's limit judges. |
| "10 % of VDD is a fine noise margin" | The margin is the receiver's. Ask, or let the user enter the victim's `logic_v` (JESD8 levels) or `noise_margin_v`. |

**Red flags:** a headline "sì, regge" or "OK" with no user limit; a table column "Soglia
(mia)"; "if you don't give me one, I'll use X %".

**Heating questions:** the board temperature is a power-tree solve (step 8, `thermal`); a rail
solved alone has none. Without it, you may give an IPC-2221 estimate for a track,
**labelled as an estimate**: I = k·ΔT^0.44·A^0.725, with A in mil² and k = 0.048 for
external or 0.024 for internal layers. It is conservative and superseded by IPC-2152. Apply it
to a measured cross-section (`cut_current`).
- Never apply it to a via barrel as if it were an isolated track.
- For a short neck inside a plane, or for currents far below the IPC charts, give it as an order
  of magnitude only. The plane spreads heat, so the formula overstates the rise.

## Answer recipe

1. **Inputs:** net, sources and loads with their currents, and who gave each number.
2. **Numbers:** the drop per load in mV and %, the copper loss per layer and in the vias, the top
   crowding spots by **mean** |J| with their area, and the top vias by current. On a ground rail
   (`v_ref_v` 0) the % is n/a (`null`): give mV only.
3. **Verdict:** only against user limits. Otherwise write "not judged", followed by what you need.
   A `not_judged` verdict with items listed means a limit was set but could not judge them
   (a % drop limit on a load of a 0 V net, a load with no voltage, a limit of the wrong kind
   for the net, a rail that was not solved): name each item and its reason; never report it as
   a pass. List attention items (the current-density default) apart from the verdict.
4. **Where and why:** the layer, the location in mm, and the cause (a neck, a slot, a single via,
   a thin track), with the cut that proves it.
5. **Assumptions** from the `assumptions` field: plating, temperature, mesh, the equal split
   across pins, and **no ground return** (solve GND as its own rail).
6. **The report path**, if you wrote one (`report` tool or `solve --html`), so the user can look
   at the maps themselves.

## Common mistakes

- Quoting the **peak** |J| at a sharp corner or via edge as a fact. It depends on the mesh.
  - Use the spot's mean |J| and its area instead.
  - A tiny spot (a few triangles at a via edge or a corner) that is flagged against a J limit
    may be a mesh effect: each spot gives its mesh element count (`elements`). A smaller
    `max_edge_mm` does not refine near holes; re-solve with the advanced settings
    `min_edge_mm` (e.g. 0.01) and `grading` (e.g. 0.1) and check whether its area and mean |J|
    hold before you call it real. The current-density default already skips spots of fewer
    than 3 elements (a numerical-resolution rule, not a physical limit).
- Calling a "current crowding" spot a defect. The spots are the copper with the highest |J|, the
  top 1 % per layer. A spot can be a whole uniform narrow track, which is a sizing question, not a
  local defect.
- Forgetting that a rail solve excludes the ground return. If the board has no ground net at
  all (`ground_nets: 0`), say that the return path cannot be modelled from this file.
- Taking the voltage from the net name without saying so.
- Writing results next to the board file, or committing board-derived data to a public repo.
