# Coppernicus — Signal Integrity: design (decisions D1–D16, architecture)

Status: approved by the owner on 2026-12-02. Implementation plans: docs/superpowers/plans/2026-12-02-si-0.6-m0-m1.md (M0 proofs of concept + M1); docs/superpowers/plans/2026-12-03-si-0.6-m2-m6.md (M2-M4 and M6: release 0.6.0 without the GUI, D16). Part 2 plan section 1.3 records where the built code departs from this spec; the plan and the task reports are authoritative for those points.

## Context

Extend Coppernicus (0.5.1, GPL-3.0-or-later, standalone PI suite on KiPI 1.0.1 pinned at 3ffce16) with native post-layout Signal Integrity: topology extraction, RLGC from the real geometry, IBIS drivers/receivers, transient simulation, multiconductor crosstalk. Why: one open, offline, reproducible PI+SI suite whose models are transparent and validated, starting from the real PCB (first real case: a 7-series FPGA LVCMOS33 driver, vendor IBIS supplied by the user).

Road to 1.0 (docs/superpowers/plans/2026-11-30-road-to-1.0.md): 0.5.2 = KiPI 1.0.2, then real use on the owner's boards, Windows test, 1.0. SI was not in that plan; D3/D11 put it in 0.6/0.7 before 1.0.

Provenance tags used below: **(V)** read or run by the author; **(M)** agent repo map with file references; **(R)** web research, not re-checked locally.

## Discovery

### KiPI 1.0.1 noise extraction (V/M)
- `kipi/noise/extract/xsection.py`: P1 FEM Laplace ∇·(ε∇φ)=0, dielectric bands as mesh segments, charge from the stiffness residual q=Kφ (energy-consistent). ONE excitation (victim = 1 V, all else 0 V) gives only the victim's row of the Maxwell C matrix (C11, Cm to each aggressor group). L' = μ0ε0/C0' (single conductor). No R, no G. Grounded box at ±window laterally and ±max(2, window) vertically (Dirichlet). Mesh: fine = w/30 clipped [1 µm, 20 µm], coarse = box/40, GRADE 0.3, 2 refine passes, q28. No convergence control. Cache keyed on geometry rounded to 10 µm (lateral), includes group names.
- `kipi/noise/extract/capacitive.py`: victim tracks split every segment_mm (0.5 mm default), cut perpendicular at the segment middle with window_mm (3 mm default); aggressor = switch nets; all power/ground/other zones lumped as GROUND (AC ground). Mask: uniform band, MASK_ER=3.5 hard-coded (stackup mask εr not read). Arcs as chords. Pads not part of the victim path.
- `kipi/noise/network.py`: frequency-domain exact telegrapher two-ports, R' = DC only (ρ/(w·t)), G' = ωC'·tanδ with ONE global tanδ (ac.loss_tangent 0.02). Nodes keyed on XY only (SNAP 1 µm): same XY on different layers is merged WITHOUT checking for a via (unsafe for SI topology). Weak coupling: the aggressor is an ideal source, the victim does not load it. Linear driver R, receiver R‖C (+ parallel termination).
- `kipi/noise/extract/inductive.py` + `peec.py`: PEEC partial mutual inductances (Ruehli), plane images with frequency-dependent Γ, via pieces, end drops: SMPS loop to victim EMF. Useful later for return-path / via-to-via coupling; not a per-unit-length line model.
- `kipi/noise/splits.py`: reference-plane split detection along a victim + Johnson slot inductance L ≈ 0.197 nH/mm·D·ln(D/w): reusable as a DECLARED approximation for return-path discontinuity.
- `kipi/noise/checks.py guess_ends`: driver/receiver guessed as the farthest pads (U* preferred) — a heuristic, must not be used silently for SI.
- `kipi/core/model/board.py`: DielectricLayer(thickness, material, epsilon_r, above/below layer) — NO loss tangent, NO roughness, NO dispersion; Coating(kind, side, thickness, material) — no εr; Via(layers spanned, via_type through/blind/buried/micro, pad_mm per layer, drill, filled); Pad(shapes per layer, pad_type); Track(layer, width, arcs with mid); Zone filled per layer; Net(netclass). The kicad_pcb reader reads epsilon_r, NOT loss_tangent.
- `kipi/core/model/nets.py classify_nets`: name/netclass/zone heuristics ground|power|signal.
- KiPI 1.0.1 -> 1.0.2 (gh compare 3ffce16...a859190, V): noise/extract/*, noise/network.py, noise/splits.py UNCHANGED; core/model/board.py only adds two format names. The 0.5.2 bump does not affect the SI extraction baseline.

### Numerical probe (V; run read-only, no files written)
Microstrip w=0.30, h=0.20, t=0.035 mm, εr=4.3, ground plane, KiPI xsection.solve:
- Domain: window 1/2/4/8 mm gives Z0 53.78/54.16/54.37/54.44 Ω (truncation error up to -1.2 % vs window 8; -2.4 % at 1 mm).
- Mesh (window 8): fine 0.02/0.01 (default)/0.005/0.0025/0.00125 gives 54.05/54.44/54.65/54.77/54.82 Ω (Triangle); Rust TriangleCompat 54.21/54.60/54.77/54.84/54.88 Ω. About O(h) convergence (corner singularity) to ≈54.9 Ω; both meshers converge to the same value.
- Hammerstad–Jensen (with thickness correction): 55.12 Ω, εeff 3.066 (FEM limit εeff ≈ 3.069).
- Coupled pair s=0.2 mm: C11 109.3 fF/mm, Cm 11.55 fF/mm. One solve ≈ 0.02–0.05 s.
- Conclusion: the FEM core is sound and fast; SI needs the full N×N Maxwell C (N excitations, one LU), [L]=μ0ε0[C0]^-1, convergence control (mesh + domain), R/G models, per-layer tanδ.

### Meshing (M)
- `engine/meshing/rust_backend.py` TriangleCompat emulates exactly the xsection switch strings ("pq<angle>a<area>", "rpq<angle>a" + triangle_max_area, mapped to a per-node size field): "close to, not the same as" Triangle. The `core.refine*` boolean result (cap reached) is ignored (refine()/refine_sized() return values discarded): silent under-refinement is possible (Steiner cap 8·area+50n+20000). No region attributes ('A'), not needed if ε is assigned by centroid. Better for SI: call the meshing protocol directly, not the shim.
- Rust is the default; inside `using("rust")` the noise cross-section meshes via TriangleCompat (sys.modules["triangle"] swap, registry.py:241). The patch is process-global, serialized by session._lock (RLock); code outside `using()` sees swapped globals. KIPI_VERSION guard 1.0.1.
- NO Z0 / C′ / εeff accuracy test exists in Coppernicus on any mesher; KiPI's own test_xsection.py (Z0 3 %, εeff 1 % vs HJ/Wheeler; C, Cm 3 % vs Maxwell coefficients; reciprocity 2 %) runs on real Triangle only. The cross-section Cache is created fresh per noise solve. engine/noise.py memory model 0.2 GB + 36 kB/unknown; cooperative cancel per segment.

### Environment
- KiCad 10 on the owner's Mac bundles libngspice (V; universal x86_64+arm64, ~23 MB, only system libs) + XSPICE code models incl. `tlines.cm`, `table.cm`: ngspice is buildable/bundleable for macOS arm64.

### Coppernicus architecture (M)
- project.py: NO schema version/migration; defaults omitted on save; strict nested blocks (unknown keys raise) for ac/noise/thermal/tolerance/probes/aggressors/victims; lenient top level. Units in key names only for newer keys. Board path relative via board_reference. Template for a new analysis: dataclasses + `_x_in/_x_out` pair (AcOptions, NoiseOptions).
- results.py: plain dataclasses; a per-analysis top-level module (impedance.py, coupled_noise.py) with judge / *_verdict / *_summary / *_text / write_csv / draw_* / write_png (no engine, no Qt). Verdicts pass|fail|not_judged; attention = severity, never verdict. jsonable 7 significant digits.
- service/session.py: Session (one solve at a time), ids r1/t1, LRU bounds for DC only; solve_ac/noise/tolerance STATELESS (files in out_dir); estimate + confirm_large (memory only); ServiceError{code,message,hint}.
- cli.py: argparse; exit 0/1/2/3 (precedence 2>1>3>0); `ac`/`noise` DUPLICATE Session logic (call the engine directly). mcp_server.py: official mcp SDK v2 MCPServer, `_Bridge` progress/cancel.
- ci.py/action.yml: per-project subprocess `coppernicus <x> --json`, opt-in flags, no timeouts.
- report.py: DC pages interactive (own canvas JS); AC/noise/tolerance pages static HTML + matplotlib PNG base64. No JS chart lib.
- GUI: MainWindow + Navigator/PageStack/SetupDock; a new page touches 5 places; the GUI calls the ENGINE directly (QThread workers in panels: AcWorker two-phase size/solve, cooperative cancel, _generation counter); BoardView 2D-only VTK, pad_picked(x,y) signal; matplotlib in theme; reusable: verdict.py (VerdictHeader, Card, badge), units.py (UnitEdit, parse_si), PinRefEdit.
- Cancellation is cooperative only; NOTHING kills a process or applies a timeout anywhere.
- Packaging: PyInstaller one-folder, notices.py THIRD_PARTY_NOTICES, check_bundle.py, bootstrap_triangle.py (on-demand verified download).
- Tests: 110 flat files; engine/synthetic.py closed-form boards (strip_board, coupled_noise_board); examples pass/fail pairs; coppermesh FMA-free + mesh digest checked in CI.
- No SI anywhere in Coppernicus. Victim presets (cmos/open_drain/series/parallel/lvds/analog/hiz) are the closest concept. KiPI has core/model/spice.py (vendor .SUBCKT parser/evaluator for R/L/C/D/K; refuses T/O/U lines, controlled/behavioural sources; no simulator) and touchstone.py (.sNp). No ngspice, IBIS, RLGC matrix, NEXT/FEXT anywhere in KiPI.
- engine-mapping.md per-task template (mapping, verdicts, assumptions, outputs, cost, validation, limitations): the SI section follows it.

### LordOfTheOhms (the owner's MIT-licensed impedance calculator) as validation oracle (V)
- TypeScript browser app (~1.6 kLOC solver+model). 2D finite-volume on a graded rectilinear grid, IC(0)-PCG, energy-based C, Richardson extrapolation (orders 1.5 thick Cu / 1.35 trapezoid / 1 zero-thickness), odd/even via symmetry walls, per-dielectric tanδ to energy-weighted tanδ_eff (dielectric loss α), trapezoidal etch (sliced), conformal solder mask, reference-plane selection incl. skipped layers, KiCad stackup import reading epsilon_r AND loss_tangent.
- Validation V0–V16 (docs/validation.md): Cohn exact ≤0.1 %, HJ ≤0.2 %, Kirschning–Jansen ≤0.6 %, CPW conformal maps, an independent Python FD reference (scripts/fd-reference/fd.py, 36 lines), reference formulas in tests/helpers/refs.ts (230 lines).
- Limits: only canonical single-ended / edge-coupled pair (+ coplanar ground); no arbitrary N-conductor Maxwell matrices, no board-derived cross-sections; not callable from Python without Node.
- Use for SI: (1) INDEPENDENT validation oracle (different method: FV vs P1-FEM; port the refs.ts formulas and fd.py to Python test oracles; reuse its validated numbers); (2) design features to bring into the Python FEM: Richardson with calibrated orders, energy-weighted tanδ to G matrix, trapezoid etch, conformal mask, per-layer tanδ from .kicad_pcb; (3) NOT a runtime engine (TS) unless ported.

### IBIS research (R unless noted)
- pybis2spice: upstream MIT, UNMAINTAINED (README says so, v1.2 2022); a PyPI fork 1.3.0rc13 (2026-08) adds ngspice output but has verified bugs: clamps subtracted twice, package 0 values replaced (0.01 Ω/1 nH/0.1 pF), ngspice emitter syntax error `}})`, HIGH stimulus turns both devices on, ramp fallback broken, open-drain empty slice. Ignores [Pin] RLC, Model Selector, C/L_fixture, Vinl/Vinh, 3rd+ waveforms; stimulus baked into the subckt. REJECT as dependency.
- ecdtools 0.7.0 (MIT): IBIS 6.1 subset parser; drops C/L_fixture, *_dut, [Model Spec], [Receiver Thresholds], .pkg; fixed [Pin] column order; small test corpus. Not robust enough.
- KiCad KIBIS (ibis_parser.cpp + kibis.cpp BSD-3; glue GPL): broad parser, emits ngspice with XSPICE pwl devices + B-sources, Ku/Kd 2×2 solve (fixture-paired, includes L/C_fixture), ramp fallback, per-quantity corners. C++ tied to wx/KiCad: port the LOGIC, not the code.
- darter + pybis (GPL-2+/LGPL-2.1+): Python Ku/Kd respecting reference keywords, digital IN pins (stimulus not baked); stale, gEDA-bound. Reference implementation only.
- PyIBIS-AMI parser skips waveforms (AMI-oriented). SignalIntegrity (GPL-3+) has no IBIS.
- ibischk8 (official golden parser V8.0.0): binary-only, redistribution in unmodified binary form allowed with notice, reverse engineering prohibited, NO macOS build: a validation tool for developers/CI only, not bundled.
- IBIS spec: current 8.0 (ratified 2025-12-05). The spec does NOT define Ku/Kd; the 2×2 per-time-point KCL solve is common practice (Wang & Tan 1999; KIBIS; darter; pybis2spice). [Pullup]/[Pulldown] exclude clamps (3-stated minus enabled). C_comp vs C_comp_* never both. [Pin] RLC overrides [Package]; [Model Selector] first entry = default; min = slow/weak, max = fast/strong; conservative pairing large C_comp with slow/weak. Waveforms include C_comp, exclude package.
- 7-series FPGA vendor (public user guide): LVCMOS33 only in HR banks, DRIVE 4/8/12/16 mA (default 12), SLEW SLOW/FAST (default SLOW). The vendor's tool emits per-pin [Define Package Model] matrices by default (single [Package] with an option). The IBIS download sits behind an account form and no redistribution grant was found: do NOT ship vendor IBIS files; the user supplies them. Third-party buffer-name patterns are unverified until checked on a real file (see A12).
- Conclusion: own IBIS parser + own Ku/Kd solver in Python (GPL-3), KIBIS/darter as reference implementations, ibischk8 + KiCad/ngspice as independent validation.

### Circuit simulator research (R unless noted)
- ngspice 47 (2026-08-11), ~2 releases/yr. Modified BSD + KLU LGPLv2, numparam LGPLv2+, osdi MPL-2.0, xspice PD except icm/table GPLv2+; all GPL-3-compatible (legal reading, not advice). Ship COPYING + source offer.
- Lines: T lossless (the manual itself warns lossy-with-zero-loss may be more accurate); LTRA only RLC/RC/LC/RG combinations (no G with LC: no dielectric loss); TXL single lossy RLGC transient-only; CPL ≤8 conductors, constant RLGC, transient only, all R entries clamped ≥1e-4, manual vs source disagree on matrix format, setup failures go to controlled_exit; XSPICE tlines (v45) transient = ideal delay only. NO W-element, NO frequency-dependent RLGC, NO IBIS in the ngspice core. s_xfer works in transient (macromodel path for frequency-dependent loss).
- Security: netlist `.control` and `*#` lines execute; `shell` runs system(); write/wrdata/fopen write files; codemodel/osdi load shared libs; .include any path; .spiceinit read from the netlist dir (use -n). We generate every netlist; never pass user SPICE text through unsanitized.
- libngspice in-process: a segfault kills the app; controlled_exit needs a DLL reload; parallel needs renamed DLL copies. A batch subprocess is preferred (kill = cancel, process = isolation).
- Binaries: Windows official ngspice_con.exe 47 (7.6 MB) + dll; macOS: no official, Homebrew bottles, KiCad 10 bundles universal libngspice (proof it builds for arm64); CI build unproven. `.meas` not allowed in -b with -r; the Windows spinit sets filetype=ascii (override).
- PySpice 1.5 stale (2021; devel active); InSpice licence conflict (AGPL file); spicelib GPL-3 subprocess wrapper: none needed (own thin runner + raw parser).
- Xyce: official binaries are non-free, not bundleable; no coupled MTL found. SignalIntegrity (GPL-3+, 1.6.0 2026-11): linear S-param engine, frequency-dependent RLGC (Rse, tanδ) 2 conductors max, nonlinear only by waveform relaxation, no IBIS. scikit-rf BSD-3: vector fitting + SPICE subckt export, no transient solver.
- Standard IBIS driver practice: 2EQ/2UK per-time-point solve (spec does not define it).

### Extra checks (V)
- ngspice manual text: LTRA "Any other combination will yield erroneous results" and T "lossy … with zero loss may be more accurate" confirmed; CPL section 6.4.2 "… coupled lines are supported in ngspice" (the count "8" is from the agent, source MAX_CP_TX_LINES not re-read); `shell [command]` confirmed.
- Native transient probe (in-memory): fixed-step MNA + Branin method of characteristics, lossless line Z0 50 Ω / Td 1 ns, Rs 25 Ω, open end: reflections 4.40000 / 2.93333 / 3.42222 V = lattice values exactly; Newton with clamp diodes converges; 2400 steps in 0.02 s. Toy only (no IBIS, no MTL, delays multiple of h).
- Do not quote: an interpolated "window 3 mm" error; KIBIS last-commit / single-pair details (the research agents disagree).

## Decision log

- **D1** (owner, 2026-12-01): NATIVE transient engine in engine/si (fixed-step nodal analysis, method of characteristics / modal for N-conductor lines, Newton for IBIS buffers). ngspice is NOT shipped: used by CI/dev tests as independent oracle; users can export a SPICE netlist. A backend-neutral circuit IR keeps the choice reversible. Gated by PoCs: reflections (matched/open/short/series/parallel) vs analytic ≤1e-6; two-line NEXT/FEXT vs closed form and vs ngspice; IBIS driver reproduces the file's V-T; timestep convergence; typical net < 5 s. On failure: bundled ngspice backend behind the same IR. Consequences: no binary/licence/netlist-execution surface in the app; ngspice installed only in CI (apt on ubuntu) and on dev machines; the SPICE exporter must avoid .control/shell features.
- **D2** (owner, 2026-12-01): OWN multiconductor extractor in engine/si (P1-FEM like KiPI + full Maxwell C, L = μ0ε0·C0⁻¹, G from per-layer tanδ, R, Richardson/convergence control, trapezoid etch, conformal mask), meshed directly through Coppernicus's meshing protocol (rust backend, no sys.modules swap, refine status checked). KiPI used only for the board model (BoardSnapshot: stackup, tracks, vias, pads, zones). An upstream contribution may be proposed after validation. No calls to KiPI private functions.
- **D3** (owner, 2026-12-01): SI development starts now; SI ships in 0.6 (pre-release, GitHub pre-release flag as all 0.x); 1.0 comes LATER with PI AND SI verified. Consequences: the road-to-1.0 plan is updated (1.0 criteria extended to SI: validation + real use of SI on the owner's boards + SI docs); 0.5.2 (KiPI 1.0.2) stays first. Proposal, to confirm in milestone planning: 0.6.0 = first validated SI milestones, later SI milestones as 0.6.x/0.7, then RC + 1.0. Confirmed by D16 (2026-12-03): 0.6.0 = M0-M4 + M6 without the GUI; 0.6.x = the app (M5); 0.7.0 = crosstalk; then RC + 1.0.
- **D4** (owner, 2026-12-01): differential pairs IN the crosstalk milestone: Zodd/Zeven/Zdiff/Zcm from 2×2 matrices (also in the impedance map), pseudo-differential drive with two complementary single-ended IBIS buffers, differential + common-mode voltage at the receiver, intra-pair skew. True differential IBIS (*_diff, [External Model]) out of scope.
- **D5** (SUPERSEDED by D5 REVISED below), owner, 2026-12-01: first release = CONSTANT RLGC per section, declared: R = DC copper resistance (stackup thickness, resistivity), G = ω_k·C(tanδ) at the stimulus knee f_k = 0.35/t_r, per-layer tanδ; plus a computed frequency-dependent attenuation (skin effect + dielectric) at f_k, giving an accuracy WARNING when significant (threshold to be justified in the architecture, not arbitrary). True frequency-dependent losses (rational fit + recursive convolution, roughness, causal dielectric) = later milestone.
- **D5 REVISED** (owner, 2026-12-01, after the author reopened it; see A9): G = 0 in the transient (R_dc only); dielectric loss only in the attenuation estimate + accuracy warning; causal dielectric model with the frequency-dependent milestone.
- **D6** (owner, 2026-12-01): missing physical data gets a CITED default + ESTIMATED EFFECT: documented default with source, named in assumptions with its layer; extraction re-run at the ends of the parameter's typical range (cheap), e.g. "mask εr assumed 3.5: Z0 ±x % over 3.0–4.0"; verdicts still issued with the accuracy warning; override in project/app. We read epsilon_r and loss_tangent per layer from .kicad_pcb ourselves (KiPI drops loss_tangent). Solder mask often has thickness only, no εr.
- **D7** (owner, 2026-12-01): SI configuration lives in .coppernicus.yml (app/CLI/MCP, backward compatible). From the board only the Value field of R/C along the path is read ('33R', '22 Ω', '10p'), shown to the user and CONFIRMED before use; an unparseable Value blocks the channel naming the part. KiCad SI_* fields evaluated after 0.6.
- **D8** (owner, 2026-12-01): verdicts against MANUFACTURER data + USER limits: IBIS Vinh/Vinl (or the user's JESD8 preset for simplified models, as noise victims already do) judge levels reached, multiple crossings, noise margins; IBIS [Model Spec] overshoot/undershoot limits (when present) judge overshoot; every verdict cites its source (file, model, keyword). Crosstalk max, delay, settling, etc. only with user limits, else ranked + not_judged.
  - **D8 refinement** (author): Vinh/Vinl absent means the spec fallback 0.8/2.0 V is not manufacturer data: not judged unless the user enters thresholds or a JESD8 preset.
- **D9** (owner, 2026-12-01): 0.6 sweeps = ALL FOUR: IBIS corners typ/min/max (default behaviour of every IBIS simulation), series R + drive/slew (Model Selector), receiver capacitive load, stackup properties (εr, tanδ, dielectric and copper thickness; re-extraction with a per-variant cache).
- **D10** (owner, 2026-12-01): GUI = navigator group "Signal integrity" with 3 pages (Channel: Z0 profile + sections table + cross-section view; Waveforms: plots, measurements, verdicts, sweep overlays; Crosstalk: aggressor ranking, NEXT/FEXT, responsible sections on the map). Right dock "SI setup" tabs Channel · Models · Stimulus · Sweep · Limits; IBIS library window from the Models tab. Toolbar verbs "Extract lines" (fast, shows Z0) and "Solve SI". Flow: pick a signal net or click the driver pad; Coppernicus PROPOSES the channel (through series parts, Values to confirm, ambiguities listed); then models, extract, solve, find aggressors.
- **D11** (owner, 2026-12-01): 0.6.0 = single-line SI (extraction + impedance map, transient with IBIS and simplified models, all D9 sweeps, app/CLI/MCP/report/CI); 0.7.0 = crosstalk, multiconductor lines, differential pairs, aggressor search; then release candidates and 1.0. Amended by D16: the app is not in 0.6.0; it ships as its own 0.6.x release right after it.
- **D12** (owner, 2026-12-01): the real vendor IBIS/package files provided by the owner carry a confidentiality notice: NEVER in the repo, never in public docs/tests. Private tests read the user's vendor files through the env var COPPERNICUS_PRIVATE_IBIS and skip when it is unset; nothing vendor-derived is committed.
- **D13** (owner, 2026-12-01): ngspice oracle ALSO on the dev Mac via Homebrew (`brew install ngspice`, development only, never bundled) + in CI (version pinned/recorded).
- **D14** (owner, 2026-12-01): NO lab measurement among the 1.0 criteria. 1.0 rests on software verification (maths, implementation, independent references: analytic, LordOfTheOhms, ngspice). Experimental validation optional and later.
- **D15** (owner, 2026-12-02): IBIS and .pkg files live in a user-level Coppernicus IBIS library: importing a file copies it into the library folder (by default the Coppernicus/IBIS folder in the user's Documents folder, changeable in a setting, outside every project and repository; D17), keyed by its sha256; a project's `si.models` entries reference a library model by name + sha256, so deleting or moving the original never breaks a project and vendor files never land in a board repository. A model missing from the library, or with another sha256, gives an error with a hint (import the file); nothing is silently re-resolved. Each line to simulate stays described in `.coppernicus.yml` (`si.channels`: driver and receivers, YAML with JSON syntax accepted). One driver per channel in 0.6; several possible drivers on one net (buses, bidirectional pins, one active at a time) after 0.6.
- **D16** (owner, 2026-12-03): 0.6.0 = M0-M4 + M6 WITHOUT the GUI: single-line SI with IBIS, corners and sweeps through the CLI `coppernicus si ...`, the MCP tools, the skill, the docs, the HTML report, ci.py and the GitHub Action. The GUI (M5, D10) is its own 0.6.x release right after 0.6.0, before 0.7.0 (crosstalk). Supersedes the "app" in D11's 0.6.0 scope.
- **G0 DECIDED 2026-12-03** (owner):
  - The native engine is kept; the D1 fallback to bundled ngspice is not taken. All accuracy gates passed, and only the speed gate failed, under the old start rule.
  - B: the start step is h0 = min(t_r/20, shortest line delay). Lumped sub-ps parasitics no longer set h0. The acceptance is unchanged: halve until h vs h/2 <= 1 % of swing.
  - D: the h accepted at the first corner is reused across corners and sweeps, with a single run each.
  - A: a per-step speed-up of the engine is done inside Task 2.2 for margin.
- **D17** (owner, 2026-12-03, after G0):
  - ci.py and the GitHub Action get NO SI support in 0.6.0: SI measurements are done locally with the software only. It moves to a later release. Amends D16 (which listed ci.py and the Action) and the CI mentions of A1, A5, E4.
  - Unverified citations (material defaults, worked examples, slot D, Paul sections, Deuflhard, Wang & Tan, the PRBS polynomials) ship labelled UNVERIFIED in the docs and in each result's assumptions. Independent verification is wanted wherever possible, by comparison with other solvers and tools (plan Task 6.7): "cross-checked against X within Y" only with a recorded number, otherwise "UNVERIFIED". A failed cross-check is investigated, never waived.
  - The default IBIS library folder (amends D15) is "Coppernicus/IBIS" in the user's Documents folder (macOS and Windows: the standard Documents folder; Linux: the XDG documents dir with a fallback). The app/CLI creates it when the library is first needed and says where it is (a dmg or zip cannot run install scripts); the folder can be changed in a setting.
  - Skill: a new `analyzing-si-with-coppernicus`, cross-linked with the PDN skill. MCP: a `si_ibis_import` tool (WRITES_FILE) that copies into the user library only.
- **Reference nets** (author): proposed per section, confirmed by the user, never silently classified.
- **Decided by the author** (stated to the owner as proposals, correctable at architecture review): channel semantics, discontinuity models (closed forms, declared), stimuli set (PRBS by seeded LFSR), timestep and extraction error estimates, cache keys, module layout (see Architecture).

---

# Architecture (STEP D)

## A1. Layering (one direction of imports; only engine/ imports kipi)
```
.kicad_pcb ──► engine/board.py (KiPI BoardSnapshot)  +  engine/si/stackup.py (own sexpr pass:
               epsilon_r, loss_tangent per dielectric, mask εr/thickness; KiPI's public sexpr helpers,
               as engine/kicad_fields.py already does)
        │
        ▼
engine/si/topology.py     layer-aware connectivity graph per net; channel proposal through 2-pin
                          series parts; issues list (never silent)
engine/si/sections.py     path -> uniform sections at geometry EVENTS (width/layer change, plane
                          edge, neighbour start/end, arc, branch, pad, via) — no fixed segment_mm
engine/si/xsection.py     own P1-FEM: N-conductor Maxwell C, C0, L=μ0ε0·C0⁻¹, G (tanδ-weighted
                          energy), R_dc; Richardson + domain check -> error estimate; trapezoid etch,
                          conformal mask; meshed via meshing protocol (rust), refine status checked
engine/si/discontinuities.py  vias, pads, stubs, steps, plane splits/reference changes (declared
                          closed forms, lumped/π, with validity limits)
engine/si/ibis/           parser.py (own, IBIS 8.0 subset, untrusted input) · model.py ·
                          driver.py (Ku/Kd 2EQ/2UK incl. R/L/C_fixture, references; ramp fallback
                          FLAGGED) · simple.py (declared approximate drivers/receivers) · check.py
engine/si/circuit.py      backend-neutral IR: nodes, R/L/C, sources (step/pulse/clock/sequence/
                          PWL/PRBS), MTL(n, RLGC matrices, length), IbisDriver/Receiver, probes
engine/si/transient.py    native engine: fixed-step nodal analysis (trapezoidal, BE start),
                          MTL by modal decomposition + method of characteristics (Paul), lumped
                          R subsections for constant loss, Newton for IBIS tables, cancellation,
                          h and h/2 run -> timestep error estimate
engine/si/spice_export.py IR -> plain ngspice netlist (no .control, sanitized names): user export
                          + CI oracle
engine/si/measure.py      overshoot/undershoot, ringing, rise/fall, delay, settling, threshold
                          crossings, levels, noise margins, NEXT/FEXT peaks
engine/si/crosstalk.py    aggressor search + weak-coupling screening; coupled-section assembly;
                          per-section contribution ranking
engine/si/solve.py        orchestration + estimates + caches
        │ (plain dataclasses, no kipi types)
        ▼
results.py (SI dataclasses) · signal_integrity.py (verdicts, summary JSON, text, CSV, PNG; no
engine, no Qt — like impedance.py / coupled_noise.py) · project.py `si:` section
service/si.py — ONE entry used by CLI, MCP, CI and the GUI worker (fixes today's CLI ac/noise
duplication pattern for SI) · cli.py `coppernicus si …` · mcp_server.py tools ·
report.py write_si_report (static HTML + PNG like AC/noise)
app/si_panel.py (setup dock) · app/si_pages.py (Channel/Waveforms/Crosstalk) · app/ibis_library.py
```

## A2. Physical model (quasi-TEM, declared)
- Cross-section: Laplace ∇·(ε∇φ)=0, P1 triangles, conductors = boundary nodes at fixed potential; N excitations on one factorization give the Maxwell C (εr) and C0 (vacuum); L = μ0ε0·C0⁻¹ (external inductance, non-magnetic media, perfect conductors; internal inductance neglected, declared). C_tanδ,ij = φ_iᵀ K(ε·tanδ) φ_j (energy-weighted, frequency-independent tanδ) is computed for the dielectric-attenuation ESTIMATE only: the transient uses G = 0 (D5 revised: a constant G is a non-physical DC shunt). R = diag(ρ(T)/A) DC (return-path resistance neglected, declared). A skin-effect estimate at f_k by Wheeler's incremental-inductance rule (conductors receded by δ/2, same FEM) serves ONLY the accuracy warning (D5). Non-signal copper (planes, power, other zones) = AC reference 0 V; other signal copper inside the coupling window = conductors of the matrix; floating islands = charge-neutral (eliminated), not grounded.
- Validity: quasi-TEM (cross-section ≪ λ at f_k), uniform sections, constant RLGC (D5); bends = centre-line length, no excess C (declared); width steps = impedance step only.
- Discontinuities (0.6, declared closed forms): via barrel L and pad/antipad C (Johnson & Graham, High-Speed Digital Design, ch. 7) as a π model; via stub = open TL stub (coaxial Z0 approximation); pads = lumped C to the reference (parallel plate + fringing estimate); branches = T nodes; open stubs = TL sections; plane splits = Johnson slot inductance (as KiPI noise/splits.py, reimplemented or public call); reference change at a via = warning with the nearest stitching via/capacitor named, never a silent ideal return.
- Lines in time domain: modal decomposition of L·C (Paul, Analysis of MTL, 2nd ed.): exact for lossless constant-matrix lines; constant R_dc as lumped series subsections (count from R·ℓ/Z0 and delay criteria); no shunt G (D5 revised). Sections shorter than v·h become a lumped π (declared).
- IBIS driver: I_pu, I_pd (exclude clamps per spec), clamps, C_comp (never with C_comp_*), Ku(t)/Kd(t) from two waveforms per edge by per-time-point 2×2 KCL incl. fixtures (Wang & Tan 1999; KIBIS/darter as reference implementations, BSD-3/GPL-2+, re-implemented from the spec, no code copied); one waveform / [Ramp] only gives a flagged reduced-accuracy model; package: [Pin] RLC overrides [Package]; [Define Package Model] matrices give the diagonal + warning (0.6). Corners: min = slow/weak, max = fast/strong; large C_comp with slow (spec §9).
- Double counting rules: waveform tables include C_comp and exclude package; pad copper C comes from the board extraction, never also from IBIS; package from IBIS only.

## A3. Numerical control and accuracy
- Extraction: Richardson from h and h/2 meshes (order measured, reported), domain enlarged once to check truncation; reported per section as an error estimate. Target set from manufacturing tolerance (controlled-impedance spec typ. ±10 %): numerical error target ≤0.5 % (an order below), to be confirmed in validation, not a guess on a verdict.
- Transient: start h0 = min(t_r/20, shortest line delay) (G0, 2026-12-03; lumped sub-ps parasitics no longer set h0), halve until the h vs h/2 difference is ≤1 % of the swing (an order below LVCMOS33 noise margins ≈12–20 % of swing); the difference is reported with every headline result; the h accepted at the first corner is reused across corners and sweeps (G0, 2026-12-03).
- Caches: cross-section key = quantized canonical geometry + materials + solver settings + engine version (hash); IBIS-derived models keyed by file sha256 + model + corner; per-variant caches for stackup sweeps; on-disk cache in the user cache dir, invalidated by key only.

## A4. Data model (`si:` in .coppernicus.yml, strict keys, defaults omitted, units in keys)
materials (overrides + source), models (name + sha256 of a file in the user's IBIS library (D15), component, package), channels (nets, series parts with confirmed values, driver/receivers with pin, model, buffer, corner | simple model, terminations, observe points, stimulus, limits), crosstalk groups (victim, aggressors or auto search, victim state, timing/polarity), sweeps, options (extraction tolerance, timestep factor, window). Missing file / changed sha256 gives an error with hint; nothing is silently re-resolved. Key sketch (final names fixed in the implementation plans):
```yaml
si:
  materials:                       # overrides only; board values otherwise
    dielectrics: [{between: [F.Cu, In1.Cu], epsilon_r: 4.2, loss_tangent: 0.018}]
    solder_mask: {epsilon_r: 3.5}
    copper: {resistivity_ohm_m: 1.72e-8, etch: {top_width_reduction_mm: 0.0}}
  models:
    - {name: fpga_pkg, ibis: {library: fpga.ibs, sha256: "…"}, component: FPGA,      # D15
       package: {pkg: {library: fpga.pkg, sha256: "…"}, model: fpga_pkg}}
  channels:
    - name: CLK_ADC
      nets: [CLK_ADC_R, CLK_ADC]
      series_parts: {R7: {resistance_ohm: 33, from_value: "33R", confirmed: true}}
      reference_nets: [GND]                         # confirmed by the user
      driver: {pin: U3.F8, model: fpga_pkg, buffer: LVCMOS33_SLOW_12MA, corners: [typ, min, max]}
      receivers: [{pin: U9.4, simple: {c_in_f: 3.0e-12}, thresholds: jesd8_lvcmos33}]
      observe: [U9.4, R7.1]
      stimulus: {kind: clock, frequency_hz: 2.5e7, duty: 0.5, periods: 3}
      limits: {overshoot_v: 0.5, settling_band_v: 0.1}
      sweep: {series_r_ohm: [0, 22, 33, 47], buffers: [LVCMOS33_SLOW_8MA, LVCMOS33_FAST_12MA],
              c_load_f: [0, 5.0e-12]}
  options: {extraction_error_pct: 0.5, waveform_error_pct_of_swing: 1.0}
```
The schema has no version key today: SI keys are additive and optional (old files load unchanged); a `version:` key is NOT introduced unless a breaking change appears.

## A5. Interfaces
service/si.py: si_propose_channel(net|pad), si_extract(project, channel), solve_si(project, channel, sweep=None), solve_crosstalk(project, group), ibis_inspect(path): JSON documents with assumptions, warnings, not_judged, accuracy {extraction_err_pct, timestep_err_v}, mesher, versions. CLI: `coppernicus si propose|extract|solve|sweep|export|ibis` in 0.6 (`ibis import|list|inspect`; `export --spice`), `crosstalk` in 0.7 (--json, --html, exit 0/1/2/3). MCP: same set + write_project support; heavy calls behind estimate + confirm_large. CI: no SI in ci.py or the GitHub Action in 0.6.0 (D17); the project's own tests.yml (ngspice oracle) and the release smoke of `si extract`/`si solve` on the synthetic examples remain.

## A6. Validation strategy (independent references; maths ≠ implementation ≠ physics ≠ lab)
- Extraction: exact Cohn stripline and coupled stripline, coax (exact), parallel plate, homogeneous media L·C = μεI (exact identity), Hammerstad–Jensen, Kirschning–Jansen, CPW conformal maps; LordOfTheOhms validated numbers + its FD reference ported to Python as an independent method; KiPI's own xsection as a cross-check; convergence (mesh, domain); symmetry/PD/reciprocity of matrices.
- Transient: lattice diagrams (matched/open/short/series/parallel), RC/LC analytic loads, branched nets, timestep convergence, passivity/energy; ngspice oracle in CI on the exported netlist (apt on the ubuntu runner).
- IBIS: reproduce each V-T waveform into its own fixture; I-V tables; corners ordering; clamps; package; synthetic IBIS files written by us (no vendor files in the repo); ibischk8 and KiCad KIBIS + ngspice as optional developer cross-checks.
- Crosstalk: weak-coupling closed forms (NEXT Kb = ¼(Lm/L + Cm/C); FEXT ∝ ℓ/(2v)·(Lm/L − Cm/C)·dV/dt — formulas to be checked against the cited source in the test), homogeneous stripline FEXT = 0, symmetric lines, decoupled lines, swap aggressor/victim (reciprocity), passivity, ngspice oracle (modal T + controlled sources, and CPL ≤ 8).
- Application: synthetic SI example boards in examples/ (microstrip, stripline, via, stub, branch, series R, coupled pair) + the owner's real FPGA LVCMOS33 board kept private.
- Experimental validation (lab TDR/scope on a real board): distinct from software verification, NOT a 1.0 criterion (D14); optional, later.

## A7. Packaging, licences, security
- No new runtime dependency (NumPy/SciPy/matplotlib/shapely already in). No binaries. ngspice only in CI/dev. No vendor IBIS shipped (redistribution terms unknown): user-supplied, path + sha256 recorded.
- IBIS and project-referenced files are untrusted input: size/line/table limits, strict number parsing, no eval, external .pkg only next to the .ibs; SPICE export never writes .control or shell-capable lines.

## A9. Corrections after self-review (2026-12-01)
- D5 REOPENED: a constant G = ω_k·C·tanδ in a time-domain line is a real DC shunt. Computed: C 1.07e-10 F/m, f_k 350 MHz gives G 4.71 mS/m (tanδ 0.02) and 8.24 mS/m (tanδ 0.035), i.e. typical FR-4 tanδ 0.02–0.035; a 10 cm trace then shunts 2.1 kΩ / 1.2 kΩ, with static droop 83 / 143 mV at 3.3 V through 55 Ω. Non-physical (FR-4 DC leakage is negligible); it would bias the D8 level and noise-margin verdicts. Resolution (adopted as D5 REVISED): the transient uses R_dc only, G = 0; dielectric loss only in the attenuation estimate/warning; causal dielectric (Debye/Djordjevic–Sarkar) in the later frequency-dependent milestone.
- Reference copper: NOT chosen by KiPI classify_nets silently. The channel proposal lists the reference nets (planes) per section; the user confirms (as Values, D7). A section whose only 0 V conductor is the artificial boundary reports "no reference", never a Z0 (detected by the domain-enlargement check).
- D8 refinement: see the decision log.
- M0 gates strengthened (must be able to fail): non-commensurate delays; coupled-microstrip FEXT with modal delay difference < h; chains of sections shorter than v·h; IBIS driver with C_comp under trapezoidal integration (ringing/oscillation check); export ONE netlist and run it in ngspice; pin and record the oracle ngspice version (ubuntu apt is not 47: build 47 in CI or record the apt version and its known differences).
- Fixed numbers replaced by criteria:
  - extraction target error ≤0.5 %: an order below the usual ±10 % controlled-impedance fab tolerance; verified, not assumed, by Richardson + domain checks per section;
  - transient step: start h0 = min(t_r/20, shortest line delay) (G0, 2026-12-03), halve until the h vs h/2 difference is ≤1 % of the swing (an order below LVCMOS33 noise margins ≈12–20 % of swing); reported;
  - coupling window: grown until the weak-coupling NEXT coefficient of the next neighbour is < 1e-3 (crosstalk below 0.1 % of swing), confirmed by the domain check; reported.
- IBIS design needs a REAL file before freezing the parser keyword list (see A12 for the structural lessons from one).

## A10. KiPI parts: five-way classification
1. Reused unchanged: core/model/board.py (BoardSnapshot, Stackup, CopperLayer, DielectricLayer, Via (type, layers), Pad (shapes per layer), Track (arcs), Zone), sources/* readers, core/geometry/arcs.arc_points, core/geometry/copper (net_layer_copper, poly_to_shapely), sources/kicad_pcb/sexpr helpers (as engine/kicad_fields.py does).
2. Reused through an adapter: Coppernicus engine/board.py Board.open; stackup -> SI stackup (adds tanδ per dielectric, mask εr, from our own sexpr pass); classify_nets only as the SEED of the reference-net proposal the user confirms.
3. Generalized (re-implemented in engine/si per D2): noise/extract/xsection.py (one row -> N×N, G, R, convergence, etch, conformal mask, no Triangle swap); capacitive.BoardCuts.section (cut building -> event-based sections with per-net conductor identity).
4. Extended: the noise/splits.py idea (Johnson slot inductance) -> reimplemented in discontinuities.py with reference-change detection (no dependence on KiPI noise Segment).
5. Replaced (physically/architecturally unsuitable for SI): noise/network.py (XY-only node merging, one-way weak coupling, frequency-domain only) -> topology.py + transient.py; checks.guess_ends (heuristic) -> explicit confirmation; capacitive.split_tracks fixed 0.5 mm -> event-based sections; xsection.Cache -> hashed, versioned cache. Not used in 0.6: inductive.py/peec.py (SMPS-loop specific; candidate for future via-to-via coupling).

## A11. Technology decision matrix
| Component | Options | Chosen | Facts (V = verified by the author, R = research) | Risks / PoC |
|---|---|---|---|---|
| Transient engine | native · ngspice bundled · both | native (D1) | probe exact lattice (V); ngspice lines limited, no IBIS, mac binary unproven (R+V manual) | M0 gates above; fallback ngspice behind IR |
| Oracle | ngspice 47 · Xyce · SignalIntegrity | ngspice (CI/dev) | Xyce binaries non-free (R); SignalIntegrity linear, ≤2 lines (R) | version pin; first run in M0 |
| IBIS parse+model | own · pybis2spice · ecdtools · KIBIS port | own (parser + Ku/Kd) | pybis2spice bugs/unmaintained (R); ecdtools subset (R); spec has no Ku/Kd (R) | a real vendor file needed |
| RLGC extraction | own FEM · KiPI adapter · upstream · LordOfTheOhms FV port · closed forms | own FEM (D2) | KiPI core converges (V); full C/L prototype (V) | Richardson + references |
| Closed forms | HJ, KJ, Cohn, CPW maps | validation + screening only | LordOfTheOhms refs.ts (V) | — |
| Network utilities | scikit-rf (BSD-3) | none in 0.6 | vector fitting useful later (R) | revisit in the frequency-dependent milestone |
| New runtime deps | — | none | NumPy/SciPy/shapely/matplotlib present (V) | — |

## A12. Lessons from a real vendor FPGA IBIS file (user-supplied, not redistributable)
Structural facts read from a real 7-series FPGA IBIS file and its separate package file (V), used to freeze the parser's keyword list. No vendor content is reproduced; the files stay private (D12).
- The IBIS file is a 4.2-era file using [Ramp] plus two waveforms per edge into 50 Ω fixtures; keywords seen include [Pullup]/[Pulldown]/[GND_clamp]/[POWER_clamp], [Ramp], [Model Spec] on some models, [Temperature Range], [Voltage Range], [Add Submodel]/[Submodel], [Series Pin Mapping], [R Series], [Diff Pin]. There is NO [Model Selector] and NO C_comp_*.
- Drive/slew variants are separate models named by standard/slew/drive (LVCMOS33 slow/fast × 4/8/12/16 mA exist, matching the vendor's public user guide). A drive/slew sweep is therefore a list of model names (Model Selector support kept for other vendors).
- V_fixture_min/max appear on only one waveform of a pair; the parser must handle this asymmetric case (the case that broke pybis2spice on another vendor's file).
- [Pin] lists pseudo-pins, one per I/O standard, not package balls: pin-pad mapping can NOT come from this [Pin]; the user assigns a buffer model to each FPGA pad.
- The active (uncommented) [Package] block belongs to a different package than the target part: the tool must warn "file default package ≠ your part's package" and offer the .pkg.
- The separate .pkg uses [Define Package Model], [Pin Numbers] named by ball = PCB pad number, a Banded resistance matrix of bandwidth 0 (diagonal), Sparse inductance and capacitance matrices with mutual terms, and [Comment Char]. 0.6 uses the diagonal and warns that package coupling is ignored.
- Number formats carry unit suffixes and NA (e.g. "mA", "nS", "pF", "m", "NA"); ramp values are written "a/b n".
- [Add Submodel] models (e.g. HSTL/SSTL with ODT) are reported "unsupported in 0.6".
- Private tests read the user's vendor files through the env var COPPERNICUS_PRIVATE_IBIS and skip when it is unset; nothing vendor-derived is committed.

---

# Implementation (STEP E)

## E0. Executive summary
Native SI in Coppernicus, delivered as 0.6.0 (single-line SI through CLI, MCP, report and CI, without the GUI: D16), 0.6.x (the app) and 0.7.0 (crosstalk + diff pairs), then release candidates and 1.0 with PI and SI verified. Own layer-aware topology, own N×N quasi-static extractor on the rust mesher, own IBIS parser + Ku/Kd, own fixed-step transient engine with modal method of characteristics; ngspice only as CI/dev oracle and netlist export. No new runtime dependency, no binary, no vendor model shipped. Every number carries its assumptions and an error estimate; verdicts only against manufacturer data or user limits.

## E1. Goals / non-goals
Goals: single-line and (0.7) coupled/differential SI within D1–D17. Non-goals: full-wave/3D, openEMS, IBIS-AMI, SerDes/EQ, DDR/PCIe/USB compliance, BER/jitter, eye masks, radiated EMC, SSN, SI/PI co-simulation, true differential IBIS (*_diff), frequency-dependent losses (later milestone), package mutual coupling (diagonal only in 0.6/0.7), [Submodel]/ODT, [Driver Schedule], KiCad SI_* fields (after 0.6).

## E2. Working rules for every task
- Branch `feat/si` (worktree), rebased on main regularly; merge to main only by the coordinator per release; check CI on 3 OS after every push (project rule), subject to the macOS-first rule below.
- macOS first (owner, 2026-12-02): tasks are accepted on macOS; ubuntu/windows CI failures are fixed in one dedicated OS pass in M6, before the 0.6.0 release (owner, 2026-12-03); feat/si is pushed only at milestone ends, each push after a privacy check of the full pushed diff and its commit messages (owner, 2026-12-03). This defers the "green on 3 OS" item of E4 to that pass.
- Only `src/coppernicus/engine/**` imports kipi; no KiPI private function; no sys.modules swap.
- No board-derived data, no vendor IBIS, no absolute local paths in committed files. Synthetic boards and synthetic IBIS files only. Private checks: `boards_local/` (git-ignored) and the env var `COPPERNICUS_PRIVATE_IBIS` (path to the user's vendor IBIS folder); private tests skip when it is unset.
- Units in every key name; assumptions/warnings/not_judged in every result; exit 0/1/2/3.
- Cross-platform numeric asserts with tolerances that hold on 3 OS (≥1e-6 relative for deterministic paths, measured spreads otherwise); English in code/docs.
- One full pytest per delivery; gui_check offscreen (no visible windows, never steal focus).

## E3. Milestones and tasks
The milestone and task breakdown (M0 proofs of concept and gate G0, M1
topology/sections/extraction, M2 transient with simplified models, M3 IBIS manager, M4 material
sensitivity, M6 release 0.6.0 without the GUI (D16), then M5 app as its own 0.6.x release, then 0.7.0
crosstalk/multiconductor/differential pairs) lives in the implementation plans under
docs/superpowers/plans/, written separately (2026-12-02-si-0.6-m0-m1.md for M0-M1;
2026-12-03-si-0.6-m2-m6.md for M2-M4 and M6; M5 gets its own plan). The first actions after
approval, likewise, are tracked there.

## E4. Definition of Done
Common to every milestone: its tasks' acceptance tests green on 3 OS (via the M6 OS pass of E2); validation rows recorded in a generated table (reference, result, acceptance, status; "deviation recorded" policy for references without stated accuracy, with an independent second reference); no PI regression (E5); privacy grep clean; owner review of the numbers. Per milestone:
- M0: G0 report with every gate's number (transient core, multiconductor MoC, extractor core, IBIS PoC, ngspice oracle, benchmark); owner go/no-go recorded in the decision log.
- M1: `coppernicus si propose|extract --json` works on the synthetic SI examples and on one owner board privately (no unexplained topology issue); every section has an error estimate ≤ target or a warning; references confirmed, "no reference" sections reported.
- M2: `si solve` on examples with simplified models; measurements match the synthetic known answers; h/2 error reported; ngspice oracle job green.
- M3: real vendor LVCMOS33 models pass the IBIS PoC gates privately; IBIS inspect lists every used/ignored keyword; corner/R/buffer/Cload sweeps produce comparison docs.
- M4: assumed materials show their Z0 range; stackup sweep reuses caches (hit counts reported).
- M5 (its own 0.6.x release after 0.6.0, D16): app == CLI numbers on examples; gui_check SI scenario offscreen green; no visible window.
- M6 (release 0.6.0 without the GUI, D16): OS pass done (tests green on 3 OS); release dry run green including the SI smoke steps (the project's own testing; ci.py and the Action get no SI in 0.6.0, D17); independent cross-checks recorded or items labelled UNVERIFIED (D17); docs complete for 0.6.0 features (signal-integrity.md with the generated validation table, skill, MCP instructions, agents doc, README, CHANGELOG, road to 1.0); privacy check of the pushed diff and commit messages clean.

## E3b. Effort (rough, to be re-estimated after G0)
Legend S ≤1, M 2–4, L 5–10 human-equivalent working days. Serial sum: M0 ≈ 12–24, M1 ≈ 15–30, M2 ≈ 10–19, M3 ≈ 12–24, M4 ≈ 3–5, M6 ~ 2-4, giving 0.6.0 (D16, without M5) ~ 54-106; M5 (0.6.x) ~ 16-32; 0.7.0 ≈ 20–40. With the subagent-driven workflow used for 0.5.x, calendar time is much shorter than the serial sum, but owner reviews (G0, Value/reference UX, numbers) and validation set the pace; calendar time is not estimated reliably before G0.

## E5. PI regression strategy
New code in new files; shared files touched additively (project.py, results.py, cli.py, mcp_server.py, ci.py, report.py, main_window.py). Every merge: full pytest (REQUIRE_RUST), ruff, gui_check offscreen demo + local, examples' exit codes unchanged, examples YAML md5 unchanged, the owner's private PI reference check (boards_local) unchanged, CI 3 OS.

## E6. Risks and mitigations
| Risk | Mitigation |
|---|---|
| Native engine numerically fragile | G0 gates that can fail; BE damping; h/2 error report; ngspice oracle |
| Extractor accuracy at corners | Richardson + domain checks; exact references; LordOfTheOhms FD oracle |
| Topology ambiguity on real boards | issues list, user confirmation, private run on owner boards |
| IBIS variety | real vendor file in private tests; diagnostics list; ibischk8 cross-check |
| Vendor licence leak | E2 rules; privacy grep before every push (as 0.5.1) |
| Branch drift vs main | regular rebases; additive edits |
| Scope creep | non-goals E1; milestones gated |

## E7. Deferred to later versions
Frequency-dependent losses (rational fit + recursive convolution; Debye/Djordjevic–Sarkar; roughness), package mutual coupling, [Submodel]/ODT, [Driver Schedule], true differential IBIS, KiCad SI_* fields, axisymmetric/3D via extraction, PEEC via-to-via coupling, SSN, eye/jitter, compliance, parallel sweeps in the packaged app.

## E8. Verification (end-to-end, per release)
- `uv run pytest -q` (all) and `uv run pytest tests/test_si_*.py -q`; ruff.
- `coppernicus si extract examples/si/si-tight.coppernicus.yml --json` and `si solve … --html`: exit codes as designed (pass/fail pair), report opens.
- CI ngspice oracle job green; validation table regenerated and unchanged except intended.
- App (the 0.6.x release, D16; not part of 0.6.0): gui_check offscreen scenario "si" (open example, extract, solve, pages badges).
- Private: COPPERNICUS_PRIVATE_IBIS set gives a real vendor-model parse + V-T reproduction; the owner's board in boards_local extracts/solves without errors; results never committed.
