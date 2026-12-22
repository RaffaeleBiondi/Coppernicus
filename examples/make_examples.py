"""Write the committed examples: synthetic boards and their project files.

    uv run python examples/make_examples.py

then try them:

    uv run coppernicus solve examples/demo/demo.coppernicus.yml --out results/demo
    uv run coppernicus gui examples/demo/demo.coppernicus.yml
    uv run coppernicus gui examples/power_chain/power_chain.coppernicus.yml
    uv run coppernicus gui examples/fields/fields.coppernicus.yml
    uv run coppernicus ac examples/pdn/pdn.coppernicus.yml --out results/pdn
    uv run coppernicus noise examples/noise/noise.coppernicus.yml --out results/noise
    uv run coppernicus tolerance examples/tolerance/tolerance.coppernicus.yml --out results/tolerance
    uv run coppernicus thermal-transient examples/transient/transient.coppernicus.yml --out results/transient
    uv run coppernicus si extract examples/si/si-relaxed.coppernicus.yml --out results/si
    uv run coppernicus si solve examples/si/si-relaxed.coppernicus.yml --out results/si --html
    uv run coppernicus si ibis import examples/si/synthetic_io33.ibs
    uv run coppernicus si solve examples/si/si-ibis.coppernicus.yml --out results/si

``demo``: one rail, three loads, a tight drop budget. ``power_chain``: a whole power tree
(12 V input, switcher, ferrite, remote-sensed LDO, ground pins), copied from KiPI's
power-chain validation board. ``fields``: a .kicad_pcb whose parts carry the rail in KiCad
footprint fields (J1 ``PI_SOURCE``, U1 ``PI_LOAD`` and ``PI_LIMIT_DROP``), with a project
file whose own rail of the same net differs, so the fields win with a warning.

``demo.coppernicus.yml`` has a deliberately tight 0.25 % drop budget, so it fails;
``demo-relaxed.coppernicus.yml`` is the same rail with a 1 % budget, so it passes. The
GitHub Action's self-test runs both.

``demo-thermal.coppernicus.yml``: the demo rail at four times its currents with the board
temperature on (``thermal: {enabled: true, max_rise_c: 15}``); its copper heats about 17 °C
above the 25 °C ambient, so it fails:

    uv run coppernicus solve examples/demo/demo-thermal.coppernicus.yml --tree --out results/demo

``pdn``: AC impedance (Task 9) of KiPI's decoupling validation board, a 50 mm plane pair with
one 10 µF capacitor (ESL 0.5 nH, ESR 20 mΩ) on C1, the source's bandwidth 100 kHz and KiPI's
default sweep. From one solve: |Z| is 160 mΩ at the bandwidth, 22 mΩ at 1.49 MHz (the series
resonance), so ``pdn.coppernicus.yml``'s 50 mΩ target up to 10 MHz fails and
``pdn-relaxed.coppernicus.yml``'s 200 mΩ holds.

``noise``: DC-DC ripple and coupled noise (Task 10) of KiPI's coupled-noise validation board, a
12 V to 1.8 V buck at 1 MHz (2 ns edges, 1 µH, Coss 300 pF and Qrr 5 nC entered, 10 µF and
47 µF modelled) with three 0.2 mm victims, each a CMOS line on 3.3 V logic with both ends
entered. From one solve: SIG_LOOP, beside the hot loop's VIN track, picks up 655 mV (82 % of
the 0.8 V JESD8 margin), SIG_SW 33 mV, the shielded SIG_BURIED 1.4 mV, so
``noise.coppernicus.yml`` passes and ``noise-tight.coppernicus.yml`` (a 0.5 V noise margin on
every victim) fails; the ripple at the load's probe LOAD (never judged) is 18 mV p-p, 12 mV
through 20 MHz.

``tolerance``: the tolerance stack-up (Task 11) of U2 on the noise example's board (its victims
left out): U1's DC accuracy ±1 %, U2's transient ±30 mV entered (a datasheet figure), the probe
LOAD with a 1 A step at 1 A/µs and U1's bandwidth 100 kHz for KiPI's transient estimate (26 mV,
shown, never judged). From one run: DC drop 27.05 mV below, accuracy 18 mV, ripple at LOAD
7.88 / 10.57 mV, so the total is 82.94 / 58.57 mV; ``tolerance.coppernicus.yml``'s ±6 % (108 mV)
holds with every part known, and ``tolerance-tight.coppernicus.yml``'s ±3 % (54 mV) fails.

``transient``: the board's temperature over time (0.6.2) on a synthetic 100 × 80 mm two-layer board,
``transient.kicad_pcb``: 5 V from J1, the linear regulator U1 to 3.3 V, the load U2 (its own power counted,
``load_heat``). Two states, boot (U2 at 0.5 A) and run (0.15 A), in two timelines: a cold start with a
cool-down, and three boots in a row. The heat capacities of U1 and U2 come from the boxes of their 3D
models (``body_*.wrl``, next to the board), J1's is entered, C1 has no model and U3 is marked DNP, so those
two add none and are listed. The limits are invented too: 105 °C on the board holds, 85 °C under U1 is
passed in the first boot, so it fails (exit 1); every maximum is over 5 °C from its limit.

``si``: signal integrity (0.6, Tasks 1.8, 1.9 and 2.6) on a synthetic board, ``si.kicad_pcb``: a
clock from U1.1 through the series resistor R1 (Value 33R, a 0402 by the driver) to U2.1, 0.35 mm
F.Cu tracks 0.2 mm over a GND plane on In1.Cu, the dielectrics' εr 4.5 and tanδ 0.02 in the
file's stackup (as a user's board gives them), both solder masks 0.01 mm thick with no εr (so the
cited default, whose Z0 range the SI tests show). The channel CLK is entered as ``coppernicus si
propose examples/si/si.kicad_pcb --driver U1.1`` suggests it, with R1's value and the GND reference
on In1.Cu confirmed, and a simple driver (20 Ω, 3.3 V, 100 ps 10-90 %), a receiver of 2 pF with
the JESD8 LVCMOS 3.3 V thresholds the user chose, and a 100 MHz clock of two periods. Each
section's Z0 is judged with its estimated extraction error against the channel's Z0 limits: the
line is about 48.7 Ω with an estimated error of about 0.2 % (a band of about ±0.1 Ω). ``si
solve`` runs its transient: R1 and the driver make about 53 Ω at the line's start, so the
receiver sees a clean edge (overshoot about 0.02 V) about 294 ps after the driver's pad.
``si-relaxed.coppernicus.yml`` (45..55 Ω, overshoot 1 V, delay at most 1 ns) passes (exit 0);
``si-tight.coppernicus.yml`` (50.5..51.5 Ω, delay at most 0.1 ns) fails on both (exit 1).
``si-line.coppernicus.yml``: the closed-form channel LINE on the same board (U3.1 -> 40 mm of
F.Cu -> U4.1, the same driver, an open receiver), whose plateaus and delay the tests check
against their known answer. ``si-ibis.coppernicus.yml`` (Task 3.3): the channel CLK with the I/O
buffer SYN_LVC33_DRV12 of the tests' synthetic IBIS file (``synthetic_io33.ibs`` and its ``.pkg``,
copied here: invented numbers, ``tests/si_refs/ibis_truth.py``) as its driver and its receiver, the
si.models entry as ``coppernicus si ibis import`` suggests it, a 50 MHz clock of two periods, solved
at the corners typ, min and max, the receiver's thresholds and overshoot limits the file's. Import the
file into your IBIS library first (the second command above; its .pkg comes with it): it passes (exit
0), the receiver about 0.31 ns after the driver's pad at typ. The board's pads (U1.1, U2.1) are not
in the file's [Pin] (spec A12): the file's [Package] is used, with warnings saying so.
"""

import itertools
import os
import shutil
import tempfile
from pathlib import Path

from coppernicus.engine.synthetic import (
    OZ1,
    ac_decap_board,
    ac_decap_project,
    coupled_noise_board,
    coupled_noise_project,
    demo_board,
    power_chain_board,
    power_chain_project,
    save_snapshot,
    write_strip_kicad_pcb,
)
from coppernicus.project import AcOptions, Limits, Load, Project, Rail, Source, ThermalOptions

ROOT = Path(__file__).resolve().parent
HERE = ROOT / "demo"
CHAIN = ROOT / "power_chain"
FIELDS = ROOT / "fields"
# The rail of the strip in KiCad footprint fields (synthetic numbers).
STRIP_FIELDS = {"J1": {"PI_RAIL": "VCC", "PI_SOURCE": "3.3V"},
                "U1": {"PI_RAIL": "VCC", "PI_LOAD": "1A", "PI_LIMIT_DROP": "2%"}}


def demo_project(max_drop_pct: float) -> Project:
    return Project(board="demo.kipi.json.gz", rails=[Rail(
        "+3V3",
        sources=[Source("J1", 3.3, name="Supply")],
        loads=[Load("U1", 2.0), Load("U2", 1.5), Load("U3", 0.3)],
        limits=Limits(max_drop_pct=max_drop_pct),
    )])


def write_fields_example(folder: Path) -> None:
    """The strip as a .kicad_pcb with its rail in footprint fields, and a project file whose
    own VCC rail draws 1.5 A instead of the fields' 1 A: the fields win, with a warning."""
    folder.mkdir(parents=True, exist_ok=True)
    write_strip_kicad_pcb(folder / "fields.kicad_pcb", STRIP_FIELDS)
    Project(board="fields.kicad_pcb", rails=[Rail(
        "VCC", sources=[Source("J1", 3.3)], loads=[Load("U1", 1.5)])]).save(folder / "fields.coppernicus.yml")


def demo_thermal_project() -> Project:
    """The demo rail at four times its currents, with the board temperature solved and a
    15 °C limit on the copper's rise over the ambient (KiPI's defaults otherwise)."""
    return Project(board="demo.kipi.json.gz", rails=[Rail(
        "+3V3",
        sources=[Source("J1", 3.3, name="Supply")],
        loads=[Load("U1", 8.0), Load("U2", 6.0), Load("U3", 1.2)],
    )], thermal=ThermalOptions(enabled=True, max_rise_c=15.0))


def tolerance_project(tol_pct: float) -> Project:
    """The noise example's buck without its victims, for the tolerance stack-up of U2: U1's
    accuracy ±1 %, U2's tolerances (±``tol_pct``, DC ±3 %, AC ±50 mV) and its transient ±30 mV
    entered, a 1 A step at 1 A/µs on the probe LOAD and U1's bandwidth 100 kHz."""
    import dataclasses
    p = coupled_noise_project("tolerance.kipi.json.gz", qrr_nc=5.0)
    p.victims = []
    rail = p.rails[1]
    rail.sources[0] = dataclasses.replace(rail.sources[0], accuracy_pct=1.0)
    rail.loads[0] = dataclasses.replace(rail.loads[0], tol_pct=tol_pct, dc_tol_pct=3.0, ac_tol_mv=50.0,
                                        transient_mv=30.0)
    p.probes[0].step_a, p.probes[0].slew_a_per_us = 1.0, 1.0
    p.ac = AcOptions(bandwidth_hz={"U1": 100e3})
    return p


def write_tolerance_example(folder: Path, board: bool = True) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if board:
        save_snapshot(coupled_noise_board(), folder / "tolerance.kipi.json.gz")
    for name, tol_pct in (("tolerance", 6.0), ("tolerance-tight", 3.0)):
        tolerance_project(tol_pct).save(folder / f"{name}.coppernicus.yml")


SI_NETS = ("CLK_DRV", "CLK")               # the driver's side of R1, the line to the receiver
SI_R_X = (4.5, 5.5)                         # R1's pads (mm): by the driver
SI_X1 = 40.0                                # the receiver U2.1 (mm)


# The solve-level content (Task 2.6): simple models, synthetic numbers.
SI_DRIVER = {"r_out_ohm": 20.0, "v_high_v": 3.3, "edge_10_90_s": 100e-12}
SI_RECEIVER_C_F = 2e-12                     # CLK's receiver input capacitance (LINE's: none, an open end)
SI_THRESHOLDS = "jesd8_lvcmos33"            # JESD8 LVCMOS 3.3 V: VIL 0.8 V, VIH 2.0 V (the user's choice)
SI_CLOCK = {"kind": "clock", "frequency_hz": 100e6, "periods": 2, "delay_s": 0.1e-9}
SI_LINE_Y = 20.0                            # the closed-form channel LINE: U3.1 -> U4.1 (mm)
SI_ER, SI_TAN_D = 4.5, 0.02                 # the board file's dielectrics
# The IBIS example (Task 3.3): the tests' synthetic file (invented numbers, tests/si_refs/ibis_truth.py)
SI_IBIS_DATA = ROOT.parent / "tests" / "data" / "ibis"
SI_IBIS_FILES = ("synthetic_io33.ibs", "synthetic_io33.pkg")
SI_IBIS_BUFFER = "SYN_LVC33_DRV12"          # its I/O buffer: [Ramp], waveforms, Vinl/Vinh, S_overshoot
SI_IBIS_CLOCK = {**SI_CLOCK, "frequency_hz": 50e6}   # half periods of 10 ns: the min corner settles
SI_IBIS_LIMITS = {"z0_min_ohm": 45.0, "z0_max_ohm": 55.0, "delay_max_s": 1e-9, "ringback_margin_v": 0.3}
# (z0 limits, waveform limits) per project: relaxed passes, tight fails on both
SI_PROJECTS = {"si-relaxed": ((45.0, 55.0), {"overshoot_v": 1.0, "delay_max_s": 1e-9}),
               "si-tight": ((50.5, 51.5), {"overshoot_v": 1.0, "delay_max_s": 0.1e-9})}


def si_project(z0_min_ohm: float, z0_max_ohm: float, limits=None, board: str = "si.kicad_pcb") -> Project:
    """The SI example's project: the channel CLK as confirmed from ``si propose``, with Z0 limits,
    and (Task 2.6) its simple driver and receiver, a 100 MHz clock and the waveform ``limits``."""
    channel = {"name": "CLK",
               "series_parts": {"R1": {"resistance_ohm": 33.0, "from_value": "33R", "confirmed": True}},
               "reference_nets": {"In1.Cu": [{"net": "GND", "confirmed": True}]},
               "driver": {"pin": "U1.1", "confirmed": True, "simple": dict(SI_DRIVER)},
               "receivers": [{"pin": "U2.1", "confirmed": True, "thresholds": SI_THRESHOLDS,
                              "simple": {"c_in_f": SI_RECEIVER_C_F}}],
               "stimulus": dict(SI_CLOCK),
               "limits": {"z0_min_ohm": z0_min_ohm, "z0_max_ohm": z0_max_ohm, **(limits or {})}}
    return Project.from_dict({"board": board, "si": {"channels": [channel]}})


def si_line_project() -> Project:
    """The closed-form channel (E4 M2 gate): LINE, a simple driver into one uniform 40 mm line and an
    open receiver (no input capacitance), one step."""
    channel = {"name": "LINE",
               "reference_nets": {"In1.Cu": [{"net": "GND", "confirmed": True}]},
               "driver": {"pin": "U3.1", "confirmed": True, "simple": dict(SI_DRIVER)},
               "receivers": [{"pin": "U4.1", "confirmed": True, "thresholds": SI_THRESHOLDS,
                              "simple": {"c_in_f": 0.0}}],
               "stimulus": {"kind": "step", "delay_s": 0.1e-9, "stop_s": 6e-9},
               "limits": {"overshoot_v": 2.0, "delay_max_s": 1e-9}}
    return Project.from_dict({"board": "si.kicad_pcb", "si": {"channels": [channel]}})


def _q(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_si_kicad_pcb(path: Path) -> Path:
    """The SI example's board as a ``.kicad_pcb`` (plan Q8 a): U1.1 (0, 0) -> R1 -> U2.1 (module
    docstring ``si``), its dielectrics carrying εr and tanδ as a user's file does, both solder masks
    0.01 mm thick (KiCad's default) with no εr, so the masks' εr is the cited default whose range the
    materials-range gate shows (Step D review V, I1), plus the closed-form channel LINE (U3.1 -> 40 mm
    of 0.35 mm F.Cu -> U4.1 at y = 20 mm) over the same GND plane on In1.Cu. Lines joined with LF (the
    same bytes on every system); synthetic numbers only."""
    drv, clk = SI_NETS
    mask_mm = 0.01                  # both solder masks: KiCad's default thickness, no epsilon_r given
    nets = ["", drv, clk, "GND", "LINE"]
    code = {n: i for i, n in enumerate(nets)}
    ids = (f"00000000-0000-4000-8000-{n:012d}" for n in itertools.count(1))
    y1, x1, w = SI_LINE_Y, SI_X1, 0.35
    rx = (SI_R_X[0] + SI_R_X[1]) / 2
    parts = [  # (ref, footprint, value, x, y, [(pad, dx, net, size)])
        ("U1", "Synthetic:Pad", "DRIVER", 0.0, 0.0, [("1", 0.0, drv, 0.6)]),
        ("R1", "Resistor_SMD:R_0402_1005Metric", "33R", rx, 0.0,
         [("1", SI_R_X[0] - rx, drv, 0.5), ("2", SI_R_X[1] - rx, clk, 0.5)]),
        ("U2", "Synthetic:Pad", "RECEIVER", x1, 0.0, [("1", 0.0, clk, 0.6)]),
        ("U3", "Synthetic:Pad", "DRIVER", 0.0, y1, [("1", 0.0, "LINE", 0.6)]),
        ("U4", "Synthetic:Pad", "RECEIVER", x1, y1, [("1", 0.0, "LINE", 0.6)])]
    tracks = [(drv, (0.0, 0.0), (SI_R_X[0], 0.0)), (clk, (SI_R_X[1], 0.0), (x1, 0.0)),
              ("LINE", (0.0, y1), (x1, y1))]

    def diel(n: int, kind: str) -> str:
        return (f'    (layer "dielectric {n}" (type "{kind}") (thickness 0.2) (material "FR4") '
                f"(epsilon_r {SI_ER}) (loss_tangent {SI_TAN_D}))")

    def mask(name: str, side: str) -> str:
        return f'    (layer "{name}" (type "{side} Solder Mask") (thickness {mask_mm:g}))'
    cu = [f'    (layer "{name}" (type "copper") (thickness {OZ1}))'
          for name in ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")]
    lines = ['(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")',
             f"  (general (thickness {4 * OZ1 + 0.6:g}))",
             '  (layers (0 "F.Cu" signal) (1 "In1.Cu" signal) (2 "In2.Cu" signal) (31 "B.Cu" signal) '
             '(44 "Edge.Cuts" user))',
             "  (setup (stackup", mask("F.Mask", "Top"), cu[0], diel(1, "prepreg"), cu[1], diel(2, "core"),
             cu[2], diel(3, "prepreg"), cu[3], mask("B.Mask", "Bottom") + "))"]
    lines += [f"  (net {i} {_q(n)})" for i, n in enumerate(nets)]
    for ref, fp, value, x, y, pads in parts:
        lines.append(f'  (footprint {_q(fp)} (layer "F.Cu") (uuid "{next(ids)}") (at {x:g} {y:g})')
        for name, text in (("Reference", ref), ("Value", value)):
            lines.append(f'    (property {_q(name)} {_q(text)} (at 0 0 0) (layer "F.Fab") '
                         f'(uuid "{next(ids)}"))')
        for pad, dx, net, size in pads:
            lines.append(f'    (pad {_q(pad)} smd rect (at {dx:g} 0) (size {size:g} {size:g}) '
                         f'(layers "F.Cu") (net {code[net]} {_q(net)}) (uuid "{next(ids)}"))')
        lines.append("  )")
    for net, (xa, ya), (xb, yb) in tracks:
        lines.append(f'  (segment (start {xa:g} {ya:g}) (end {xb:g} {yb:g}) (width {w:g}) (layer "F.Cu") '
                     f'(net {code[net]}) (uuid "{next(ids)}"))')
    pts = f"(pts (xy -5 -5) (xy {x1 + 5:g} -5) (xy {x1 + 5:g} {y1 + 5:g}) (xy -5 {y1 + 5:g}))"
    lines += [f'  (zone (net {code["GND"]}) (net_name "GND") (layer "In1.Cu") (uuid "{next(ids)}") '
              "(hatch edge 0.5)",
              "    (connect_pads (clearance 0.2)) (min_thickness 0.2) (filled_areas_thickness no)",
              "    (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))",
              f"    (polygon {pts})", f'    (filled_polygon (layer "In1.Cu") {pts}))',
              f"  (gr_rect (start -5 -5) (end {x1 + 5:g} {y1 + 5:g}) (stroke (width 0.1) (type default)) "
              f'(fill none) (layer "Edge.Cuts") (uuid "{next(ids)}"))', ")"]
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return path


def si_ibis_models(ibs: Path) -> list:
    """The si.models entries ``coppernicus si ibis import`` suggests for the IBIS file ``ibs``, made in
    a temporary IBIS library (never the user's), so the example names the file by its sha256."""
    from coppernicus.ibis_library import ENV_LIBRARY
    from coppernicus.service.ibis import import_ibis
    before = os.environ.get(ENV_LIBRARY)
    with tempfile.TemporaryDirectory() as tmp:
        os.environ[ENV_LIBRARY] = str(Path(tmp) / "library")
        try:
            return import_ibis(ibs)["project_models"]
        finally:
            if before is None:
                os.environ.pop(ENV_LIBRARY, None)
            else:
                os.environ[ENV_LIBRARY] = before


def si_ibis_project(models: list) -> Project:
    """The IBIS example (Task 3.3): the channel CLK of ``si-relaxed`` with the synthetic file's I/O
    buffer as its driver and its receiver (``models``: the import's suggestion), at the corners typ, min
    and max (D9); the receiver's thresholds and overshoot limits are the file's."""
    (model,) = models
    ends = {"model": model["name"], "buffer": SI_IBIS_BUFFER}
    channel = {"name": "CLK",
               "series_parts": {"R1": {"resistance_ohm": 33.0, "from_value": "33R", "confirmed": True}},
               "reference_nets": {"In1.Cu": [{"net": "GND", "confirmed": True}]},
               "driver": {"pin": "U1.1", "confirmed": True, **ends},
               "receivers": [{"pin": "U2.1", "confirmed": True, **ends}],
               "stimulus": dict(SI_IBIS_CLOCK),
               "limits": dict(SI_IBIS_LIMITS)}
    return Project.from_dict({"board": "si.kicad_pcb", "si": {"models": models, "channels": [channel]}})


def write_si_example(folder: Path) -> None:
    """``si.kicad_pcb`` (the board the projects name), the pair ``si-relaxed`` (passes) and
    ``si-tight`` (fails), ``si-line`` (the closed-form channel) and ``si-ibis`` (the synthetic IBIS
    driver and receiver), with its copies of the synthetic .ibs and .pkg."""
    folder.mkdir(parents=True, exist_ok=True)
    write_si_kicad_pcb(folder / "si.kicad_pcb")
    for name, (z0, limits) in SI_PROJECTS.items():
        si_project(*z0, limits).save(folder / f"{name}.coppernicus.yml")
    si_line_project().save(folder / "si-line.coppernicus.yml")
    for name in SI_IBIS_FILES:
        shutil.copyfile(SI_IBIS_DATA / name, folder / name)
    si_ibis_project(si_ibis_models(folder / SI_IBIS_FILES[0])).save(folder / "si-ibis.coppernicus.yml")


# The transient example's parts: reference, value, x, y, courtyard (mm), attributes, 3D model, pads
# (number, dx, dy, net). Each GND pad has a via to the plane on B.Cu, U1's and U2's a copper area with more.
TRANSIENT_PARTS = [
    ("J1", "INPUT", 8.0, 40.0, (8.0, 16.0), "smd", "", [("1", 0.0, -5.0, "+5V"), ("2", 0.0, 5.0, "GND")]),
    ("U1", "LDO", 35.0, 43.0, (15.0, 11.0), "smd", "body_10x9x4.wrl",
     [("1", -6.0, -3.0, "+5V"), ("2", 6.0, -3.0, "+3V3"), ("3", 0.0, 3.0, "GND")]),
    ("U2", "LOAD", 72.0, 43.0, (15.0, 15.0), "smd", "body_14x14x2.wrl",
     [("1", -4.0, -3.0, "+3V3"), ("2", 4.0, 3.0, "GND")]),
    ("U3", "OPTION", 55.0, 30.0, (6.0, 9.0), "smd dnp", "body_10x9x4.wrl",
     [("1", 0.0, 3.0, "+3V3"), ("2", 0.0, -3.0, "GND")]),
    ("C1", "22u", 55.0, 43.0, (4.0, 9.0), "smd", "", [("1", 0.0, -3.0, "+3V3"), ("2", 0.0, 3.0, "GND")])]
TRANSIENT_MODELS = {"body_10x9x4.wrl": (10.0, 9.0, 4.0), "body_14x14x2.wrl": (14.0, 14.0, 2.0)}


def write_box_wrl(path: Path, size_mm) -> None:
    """A box centred on the origin and standing on it, in KiCad's VRML unit (0.1 inch)."""
    w, d, h = (s / 2.54 for s in size_mm)
    points = ", ".join(f"{x * w:.9g} {y * d:.9g} {z * h:.9g}"
                       for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (0, 1))
    path.write_bytes(("#VRML V2.0 utf8\nShape { geometry IndexedFaceSet { coord Coordinate { point ["
                      f"{points}] }} coordIndex [0 1 3 2 -1 4 5 7 6 -1 0 1 5 4 -1 2 3 7 6 "
                      "-1 0 2 6 4 -1 1 3 7 5 -1] } }\n"
                      ).encode("utf-8"))


def write_transient_kicad_pcb(path: Path) -> Path:
    """The transient example's board (module docstring): +5V and +3V3 areas on F.Cu, GND on B.Cu.
    Synthetic numbers only, the same bytes on every system."""
    nets = ["", "+5V", "+3V3", "GND"]
    code = {n: i for i, n in enumerate(nets)}
    ids = (f"00000000-0000-4000-8000-{n:012d}" for n in itertools.count(1))
    lines = ['(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")',
             "  (general (thickness 1.6))",
             '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user) (47 "F.CrtYd" user))',
             f'  (setup (stackup\n    (layer "F.Cu" (type "copper") (thickness {OZ1}))',
             '    (layer "dielectric 1" (type "core") (thickness 1.53) (material "FR4") (epsilon_r 4.5) '
             "(loss_tangent 0.02))", f'    (layer "B.Cu" (type "copper") (thickness {OZ1}))))']
    lines += [f"  (net {i} {_q(n)})" for i, n in enumerate(nets)]
    vias = [(x0 + 4 * i, 50.0 + 4 * j) for x0 in (29.0, 74.0) for i in range(4) for j in range(3)]
    for ref, value, x, y, (w, h), attr, model, pads in TRANSIENT_PARTS:
        lines.append(f'  (footprint "Synthetic:{ref}" (layer "F.Cu") (uuid "{next(ids)}") (at {x:g} {y:g})')
        lines += [f'    (property {_q(k)} {_q(v)} (at 0 0 0) (layer "F.Fab") (uuid "{next(ids)}"))'
                  for k, v in (("Reference", ref), ("Value", value))]
        lines += [f"    (attr {attr})",
                  f"    (fp_rect (start {-w / 2:g} {-h / 2:g}) (end {w / 2:g} {h / 2:g}) "
                  f'(stroke (width 0.05) (type default)) (fill none) (layer "F.CrtYd") (uuid "{next(ids)}"))']
        for pad, dx, dy, net in pads:
            lines.append(f'    (pad {_q(pad)} smd rect (at {dx:g} {dy:g}) (size 2 2) (layers "F.Cu") '
                         f'(net {code[net]} {_q(net)}) (uuid "{next(ids)}"))')
            vias += [(x + dx, y + dy)] if net == "GND" else []
        if model:
            lines.append(f"    (model {_q('${KIPRJMOD}/' + model)} (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) "
                         "(rotate (xyz 0 0 0)))")
        lines.append("  )")
    lines += [f'  (via (at {x:g} {y:g}) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net {code["GND"]}) '
              f'(uuid "{next(ids)}"))' for x, y in vias]
    for net, layer, (x0, y0, x1, y1) in (("+5V", "F.Cu", (5, 32, 31, 42)), ("+3V3", "F.Cu", (39, 32, 71, 42)),
                                         ("GND", "F.Cu", (27, 44, 43, 60)), ("GND", "F.Cu", (72, 44, 88, 60)),
                                         ("GND", "B.Cu", (1, 1, 99, 79))):
        pts = f"(pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1}))"
        lines += [f'  (zone (net {code[net]}) (net_name {_q(net)}) (layer "{layer}") (uuid "{next(ids)}") '
                  "(hatch edge 0.5)",
                  "    (connect_pads yes (clearance 0.2)) (min_thickness 0.2) (filled_areas_thickness no)",
                  "    (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))",
                  f"    (polygon {pts})", f'    (filled_polygon (layer "{layer}") {pts}))']
    lines += ["  (gr_rect (start 0 0) (end 100 80) (stroke (width 0.1) (type default)) (fill none) "
              f'(layer "Edge.Cuts") (uuid "{next(ids)}"))', ")"]
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return path


def transient_project() -> Project:
    """The transient example's project (module docstring)."""
    def ground(pin: str) -> dict:
        return {"net": "GND", "pins": [pin]}

    def u2(amps: float) -> dict:
        return {"ref": "U2", "pins": ["1"], "current": amps, "ground": ground("2")}
    return Project.from_dict({
        "board": "transient.kicad_pcb",
        "rails": [
            {"net": "+5V", "loads": [],
             "sources": [{"ref": "J1", "pins": ["1"], "voltage": 5.0, "ground": ground("2")}]},
            {"net": "+3V3", "loads": [u2(0.15)],
             "sources": [{"ref": "U1", "pins": ["2"], "voltage": 3.3, "kind": "ldo", "ground": ground("3"),
                          "input": {"net": "+5V", "pins": ["1"]}}]}],
        "thermal": {"grid_mm": 1.0, "load_heat": True, "transient": {
            "states": {"boot": {"loads": {"+3V3": [u2(0.5)]}}, "run": {"loads": {"+3V3": [u2(0.15)]}}},
            "timelines": {"cold start": [[0, 60, "boot"], [60, 600, "run"], [600, 900, None]],
                          "three boots": [[0, 60, "boot"], [60, 90, None], [90, 150, "boot"],
                                          [150, 180, None], [180, 240, "boot"], [240, 900, "run"]]},
            "dt_s": 0.5, "save_at_s": [60, 240, 600, 900],
            "probes": [{"name": "far corner", "x_mm": 95.0, "y_mm": 5.0}],
            "parts": {"J1": {"heat_capacity_j_per_k": 3.0}},
            "limits": {"max_board_c": 105.0, "max_part_c": {"U1": 85.0}}}}})


def write_transient_example(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    write_transient_kicad_pcb(folder / "transient.kicad_pcb")
    for name, size in TRANSIENT_MODELS.items():
        write_box_wrl(folder / name, size)
    transient_project().save(folder / "transient.coppernicus.yml")


def main(board: bool = True):
    HERE.mkdir(exist_ok=True)
    if board:
        # With LED_A, a net the power heuristic misses: right-click it to mark it as a rail.
        save_snapshot(demo_board(led_net=True), HERE / "demo.kipi.json.gz")
    demo_project(0.25).save(HERE / "demo.coppernicus.yml")
    demo_project(1.0).save(HERE / "demo-relaxed.coppernicus.yml")
    demo_thermal_project().save(HERE / "demo-thermal.coppernicus.yml")
    print(f"Wrote {HERE}")

    CHAIN.mkdir(exist_ok=True)
    save_snapshot(power_chain_board(), CHAIN / "power_chain.kipi.json.gz")
    power_chain_project("power_chain.kipi.json.gz").save(CHAIN / "power_chain.coppernicus.yml")
    print(f"Wrote {CHAIN}")

    write_fields_example(FIELDS)
    print(f"Wrote {FIELDS}")

    # AC impedance: the source U1 (pin 1, ground pin 2) and the probe U1 on the same pins.
    pdn = ROOT / "pdn"
    pdn.mkdir(exist_ok=True)
    save_snapshot(ac_decap_board(), pdn / "pdn.kipi.json.gz")
    for name, target_ohm in (("pdn", 0.05), ("pdn-relaxed", 0.2)):
        p = ac_decap_project("pdn.kipi.json.gz")
        p.probes[0].target_ohm, p.probes[0].target_hz = target_ohm, 10e6
        p.ac = AcOptions(bandwidth_hz={"U1": 100e3})
        p.save(pdn / f"{name}.coppernicus.yml")
    print(f"Wrote {pdn}")

    # DC-DC noise: every device value and both ends of each victim entered, 3.3 V logic.
    noise = ROOT / "noise"
    noise.mkdir(exist_ok=True)
    save_snapshot(coupled_noise_board(), noise / "noise.kipi.json.gz")
    for name, margin in (("noise", None), ("noise-tight", 0.5)):
        p = coupled_noise_project("noise.kipi.json.gz", qrr_nc=5.0, logic_v=3.3)
        for v in p.victims:
            v.noise_margin_v = margin
        p.save(noise / f"{name}.coppernicus.yml")
    print(f"Wrote {noise}")

    # Tolerance stack-up: the noise board's load U2 with every part of its stack-up known.
    write_tolerance_example(ROOT / "tolerance")
    print(f"Wrote {ROOT / 'tolerance'}")

    # Signal integrity: a series-terminated clock, each section's Z0 judged against the channel's
    # limits, the extraction's accuracy reported (0.6 M1).
    write_si_example(ROOT / "si")
    print(f"Wrote {ROOT / 'si'}")

    # The board's temperature over time: two load states, two timelines.
    write_transient_example(ROOT / "transient")
    print(f"Wrote {ROOT / 'transient'}")


if __name__ == "__main__":
    main()
