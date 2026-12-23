"""Synthetic boards built in Python, with dimensions chosen so results have closed-form
answers. Used by the tests and the committed examples instead of real board files.

All dimensions in mm. Builder modelled on KiPI's ``examples/validation/make_boards.py``.
"""

from __future__ import annotations

import itertools
import math
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import shapely
from kipi.core.model.board import (
    MASK,
    BoardSnapshot,
    Coating,
    CopperLayer,
    DielectricLayer,
    Footprint,
    Net,
    Pad,
    Poly,
    Stackup,
    Track,
    Via,
    Zone,
)
from shapely.geometry import MultiPolygon, box

from coppernicus.project import (
    AcOptions,
    Aggressor,
    CapModel,
    Link,
    Load,
    Phase,
    Probe,
    Project,
    Rail,
    Source,
    Victim,
)

F, B = 3, 34                    # KiCad layer ids of F.Cu and B.Cu
OZ1 = 0.035                     # 1 oz copper


def two_layer_stackup(t_cu: float = OZ1, core: float = 1.5, er: float = 4.5,
                      mask_mm: float = 0.0) -> Stackup:
    """F.Cu and B.Cu on an FR4 core; ``mask_mm`` > 0 adds a solder mask that thick on both
    faces (outside the board: it moves no z)."""
    total = 2 * t_cu + core
    copper = [CopperLayer(F, "F.Cu", 0, t_cu, total - t_cu), CopperLayer(B, "B.Cu", 1, t_cu, 0.0)]
    coatings = [Coating(MASK, side, mask_mm) for side in ("top", "bottom")] if mask_mm > 0 else []
    return Stackup(copper, [DielectricLayer(core, "FR4", er, F, B)], total, coatings=coatings)


def _polys(geom) -> List[Poly]:
    geoms = geom.geoms if isinstance(geom, MultiPolygon) else [geom]
    return [Poly(list(g.exterior.coords)[:-1], [list(r.coords)[:-1] for r in g.interiors])
            for g in geoms if not g.is_empty]


class SyntheticBoard:
    def __init__(self, name: str, stackup: Stackup):
        self.name, self.stackup = name, stackup
        self.pads: List[Pad] = []
        self.vias: List[Via] = []
        self.tracks: List[Track] = []
        self.zones: List[Zone] = []
        self.footprints: Dict[str, Footprint] = {}
        self.nets: List[str] = []

    def _net(self, net: str):
        if net not in self.nets:
            self.nets.append(net)

    def footprint(self, ref: str, value: str = "", lib_id: str = "") -> Footprint:
        fp = self.footprints.get(ref)
        if fp is None:
            fp = self.footprints[ref] = Footprint(f"fp_{ref}", ref, value, (0.0, 0.0), "top")
            fp.footprint = lib_id
        return fp

    def pad(self, ref: str, number: str, net: str, geom, layers: Sequence[int] = (F,),
            drill: float = 0.0, value: str = "", lib_id: str = ""):
        pid = f"{ref}_{number}".lower()
        c = geom.centroid
        self.pads.append(Pad(pid, net, ref, number, (c.x, c.y), "pth" if drill else "smd",
                             (drill, drill), {lid: _polys(geom) for lid in layers}))
        fp = self.footprint(ref, value, lib_id)
        fp.position = (c.x, c.y)
        fp.pad_ids.append(pid)
        self._net(net)

    def square_pad(self, ref: str, number: str, net: str, x: float, y: float, side: float,
                   layers: Sequence[int] = (F,), **kw):
        h = side / 2
        self.pad(ref, number, net, box(x - h, y - h, x + h, y + h), layers, **kw)

    def via(self, net: str, x: float, y: float, drill: float = 0.3, dia: float = 0.6,
            layers: Sequence[int] = (F, B)):
        self.vias.append(Via(f"v{len(self.vias)}", net, (x, y), drill, dia, list(layers)))
        self._net(net)

    def track(self, net: str, layer: int, width: float, start, end):
        self.tracks.append(Track(net, layer, width, tuple(start), tuple(end)))
        self._net(net)

    def arc(self, net: str, layer: int, width: float, start, mid, end):
        """An arc track from ``start`` through ``mid`` to ``end`` (KiCad's three-point arc)."""
        self.tracks.append(Track(net, layer, width, tuple(start), tuple(end), mid=tuple(mid)))
        self._net(net)

    def typed_via(self, net: str, x: float, y: float, layers: Sequence[int], via_type: str,
                  drill: float = 0.3, dia: float = 0.6, pad_mm: Optional[Dict[int, float]] = None):
        """A via of ``via_type`` ("through", "blind", "buried", "micro") spanning ``layers``: every
        copper layer it crosses, top to bottom, as KiPI's readers list them. ``pad_mm`` gives the
        pad diameter per layer when unused pads are removed (empty: ``dia`` on every layer)."""
        self.vias.append(Via(f"v{len(self.vias)}", net, (x, y), drill, dia, list(layers), via_type,
                             pad_mm=dict(pad_mm or {})))
        self._net(net)

    def zone(self, net: str, layer: int, geom):
        self.zones.append(Zone(f"z{len(self.zones)}_{net}", net, "", 0, {layer: _polys(geom)}))
        self._net(net)

    def snapshot(self, outline=None) -> BoardSnapshot:
        nets = [Net(0, "")] + [Net(i, n) for i, n in enumerate(self.nets, start=1)]
        if outline is None:
            x0, y0, x1, y1 = self._extent()
            outline = box(x0, y0, x1, y1)
        return BoardSnapshot(f"{self.name}.kicad_pcb", "", self.stackup, nets, self.tracks,
                             self.vias, self.pads, list(self.footprints.values()), self.zones,
                             _polys(outline), source=f"coppernicus synthetic: {self.name}")

    def _extent(self):
        xs, ys = [], []
        for p in self.pads:
            for ps in p.shapes.values():
                for q in ps:
                    xs += [v[0] for v in q.outline]
                    ys += [v[1] for v in q.outline]
        for z in self.zones:
            for ps in z.filled.values():
                for q in ps:
                    xs += [v[0] for v in q.outline]
                    ys += [v[1] for v in q.outline]
        for t in self.tracks:
            xs += [t.start[0], t.end[0]]
            ys += [t.start[1], t.end[1]]
        return min(xs) - 2, min(ys) - 2, max(xs) + 2, max(ys) + 2


# ---------------------------------------------------------------------- boards

class Strip:
    """One straight track between two square SMD pads on F.Cu: R = ρL/(wt), L pad edge to
    pad edge (terminal pads are equipotential)."""
    PAD = 1.5
    X0, X1, Y = 0.0, 40.0, 0.0
    W = 0.5
    NET = "VCC"

    @classmethod
    def length(cls) -> float:
        return cls.X1 - cls.X0 - cls.PAD


def strip_board() -> BoardSnapshot:
    g, b = Strip, SyntheticBoard("strip", two_layer_stackup())
    b.square_pad("J1", "1", g.NET, g.X0, g.Y, g.PAD, value="SUPPLY")
    b.square_pad("U1", "1", g.NET, g.X1, g.Y, g.PAD, value="LOAD")
    b.track(g.NET, F, g.W, (g.X0, g.Y), (g.X1, g.Y))
    return b.snapshot()


def _q(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_strip_kicad_pcb(path, fields: Optional[Dict[str, Dict[str, str]]] = None, net: str = Strip.NET,
                          extra_parts: Sequence[tuple] = (), *, dielectric_mm: Optional[float] = None,
                          copper_mm: float = OZ1, epsilon_r: Optional[float] = None,
                          loss_tangent: Optional[float] = None, mask_mm: Optional[float] = None,
                          ground_net: Optional[str] = None) -> Path:
    """Write the strip as a small ``.kicad_pcb`` at ``path``, with footprint fields: J1 at
    x=0 and U1 at x=40 joined by the track, and any ``extra_parts`` given as (ref, x, y, net),
    each with the fields ``fields`` gives for its reference, e.g. ``{"J1": {"PI_RAIL": "VCC",
    "PI_SOURCE": "1V"}}``. Synthetic numbers only.

    For signal integrity (keyword-only; without them the file is as before, byte for byte):
    ``dielectric_mm`` writes a stackup section, F.Cu and B.Cu ``copper_mm`` thick on a core
    ``dielectric_mm`` thick with ``epsilon_r`` and ``loss_tangent`` where given (else none written:
    the SI stackup's cited defaults apply); ``mask_mm`` adds a solder mask on both sides, that thick
    (0: the mask layers with no thickness, as a file may have them), with no epsilon_r (the cited
    default); ``ground_net`` adds a filled B.Cu zone of that net over the board outline (the strip's
    reference plane)."""
    g, path, fields = Strip, Path(path), fields or {}
    ids = (f"00000000-0000-4000-8000-{n:012d}" for n in itertools.count(1))
    parts = [("J1", g.X0, g.Y, net), ("U1", g.X1, g.Y, net), *extra_parts]
    nets = sorted({p[3] for p in parts} | {net} | ({ground_net} if ground_net else set()))
    lines = ['(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")',
             "  (general (thickness 1.6))",
             '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))']
    if dielectric_mm is not None:
        lines.append(_strip_stackup(dielectric_mm, copper_mm, epsilon_r, loss_tangent, mask_mm))
    lines.append('  (net 0 "")')
    lines += [f"  (net {i} {_q(n)})" for i, n in enumerate(nets, start=1)]
    code = {n: i for i, n in enumerate(nets, start=1)}
    for ref, x, y, pnet in parts:
        props = [("Reference", ref), ("Value", "PART"), *fields.get(ref, {}).items()]
        lines.append(f'  (footprint "Synthetic:Pad" (layer "F.Cu") (uuid "{next(ids)}") (at {x} {y})')
        for name, text in props:
            lines.append(f'    (property {_q(name)} {_q(text)} (at 0 0 0) (layer "F.Fab") '
                         f'(uuid "{next(ids)}"))')
        lines.append(f'    (pad "1" smd rect (at 0 0) (size {g.PAD} {g.PAD}) (layers "F.Cu") '
                     f'(net {code[pnet]} {_q(pnet)}) (uuid "{next(ids)}"))')
        lines.append("  )")
    lines.append(f'  (segment (start {g.X0} {g.Y}) (end {g.X1} {g.Y}) (width {g.W}) (layer "F.Cu") '
                 f'(net {code[net]}) (uuid "{next(ids)}"))')
    if ground_net:
        pts = "(pts (xy -5 -5) (xy 45 -5) (xy 45 5) (xy -5 5))"
        lines += [f'  (zone (net {code[ground_net]}) (net_name {_q(ground_net)}) (layer "B.Cu") '
                  f'(uuid "{next(ids)}") (hatch edge 0.5)',
                  "    (connect_pads (clearance 0.2)) (min_thickness 0.2) (filled_areas_thickness no)",
                  "    (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))",
                  f'    (polygon {pts})', f'    (filled_polygon (layer "B.Cu") {pts}))']
    lines.append(f'  (gr_rect (start -5 -5) (end 45 5) (stroke (width 0.1) (type default)) '
                 f'(fill none) (layer "Edge.Cuts") (uuid "{next(ids)}"))')
    lines.append(")")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _strip_stackup(dielectric_mm: float, copper_mm: float, epsilon_r: Optional[float],
                   loss_tangent: Optional[float], mask_mm: Optional[float]) -> str:
    """The strip's ``(setup (stackup ...))`` (:func:`write_strip_kicad_pcb`)."""
    def mask(name: str, kind: str) -> str:
        t = f" (thickness {mask_mm})" if mask_mm else ""
        return f'    (layer "{name}" (type "{kind} Solder Mask"){t})'
    core = f'    (layer "dielectric 1" (type "core") (thickness {dielectric_mm}) (material "FR4")'
    core += (f" (epsilon_r {epsilon_r})" if epsilon_r is not None else "")
    core += (f" (loss_tangent {loss_tangent})" if loss_tangent is not None else "") + ")"
    body = ([mask("F.Mask", "Top")] if mask_mm is not None else []) + [
        f'    (layer "F.Cu" (type "copper") (thickness {copper_mm}))', core,
        f'    (layer "B.Cu" (type "copper") (thickness {copper_mm}))'] + (
        [mask("B.Mask", "Bottom")] if mask_mm is not None else [])
    return "  (setup (stackup\n" + "\n".join(body) + "))"


def via_board() -> BoardSnapshot:
    """F.Cu track J1 → via at x=20 → B.Cu track → U1 (pad on B.Cu): the via carries it all."""
    b = SyntheticBoard("via", two_layer_stackup())
    b.square_pad("J1", "1", "VCC", 0.0, 0.0, 1.5)
    b.square_pad("U1", "1", "VCC", 40.0, 0.0, 1.5, layers=(B,))
    b.track("VCC", F, 0.5, (0.0, 0.0), (20.0, 0.0))
    b.via("VCC", 20.0, 0.0)
    b.track("VCC", B, 0.5, (20.0, 0.0), (40.0, 0.0))
    return b.snapshot()


def pins_board() -> BoardSnapshot:
    """A three-pin part on VCC, plus one pin on another net."""
    b = SyntheticBoard("pins", two_layer_stackup())
    b.square_pad("J1", "1", "VCC", 0.0, 0.0, 1.5)
    for i, x in enumerate((10.0, 12.0, 14.0), start=1):
        b.square_pad("U1", str(i), "VCC", x, 0.0, 1.0)
    b.square_pad("U1", "4", "OTHER", 16.0, 0.0, 1.0)
    b.track("VCC", F, 0.5, (0.0, 0.0), (14.0, 0.0))
    return b.snapshot()


def net_tie_board() -> BoardSnapshot:
    """Net VA (J1 → NT1.1) and net VB (NT1.2 → U1), joined only by net tie NT1, whose copper
    bridge KiCad saves with no net (so it is absent here, as after import)."""
    b = SyntheticBoard("net_tie", two_layer_stackup())
    lib = "NetTie:NetTie-2_SMD_Pad0.5mm"
    b.square_pad("J1", "1", "VA", 0.0, 0.0, 1.5)
    b.square_pad("NT1", "1", "VA", 19.5, 0.0, 0.5, value="NetTie_2", lib_id=lib)
    b.square_pad("NT1", "2", "VB", 20.5, 0.0, 0.5, value="NetTie_2", lib_id=lib)
    b.square_pad("U1", "1", "VB", 40.0, 0.0, 1.5)
    b.track("VA", F, 0.5, (0.0, 0.0), (19.5, 0.0))
    b.track("VB", F, 0.5, (20.5, 0.0), (40.0, 0.0))
    return b.snapshot()


def demo_board(led_net: bool = False) -> BoardSnapshot:
    """A 60 × 40 mm two-layer demo: a supply connector on F.Cu stitched to a B.Cu plane that
    a slot squeezes into a neck along the bottom edge (KiCad y points down), three loads,
    one fed by a thin F.Cu track. Made to show voltage drop, current crowding and via
    currents at a glance.

    ``led_net`` adds LED_A, a short F.Cu feed from R1 to an LED (D1) whose name the power
    heuristic does not take for a rail, away from the +3V3 copper: the committed example
    has it, to show marking a net as a rail by hand. It does not change the +3V3 results."""
    b = SyntheticBoard("demo", two_layer_stackup())
    plane = box(2, 2, 58, 38).difference(box(28, 2, 31, 31))     # slot from the top edge
    b.zone("+3V3", B, plane)
    # Supply J1: a large F.Cu pad stitched down with four vias.
    b.square_pad("J1", "1", "+3V3", 6.0, 20.0, 4.0, value="SUPPLY")
    for dx, dy in ((-1.2, -1.2), (1.2, -1.2), (-1.2, 1.2), (1.2, 1.2)):
        b.via("+3V3", 6.0 + dx, 20.0 + dy)
    # Loads U1, U2 on the far side of the slot, each pad with two vias to the plane.
    for ref, (x, y) in (("U1", (50.0, 10.0)), ("U2", (50.0, 28.0))):
        b.square_pad(ref, "1", "+3V3", x, y, 2.5, value="LOAD")
        b.via("+3V3", x - 0.7, y)
        b.via("+3V3", x + 0.7, y)
    # U3: fed from one plane via through a thin F.Cu track.
    b.square_pad("U3", "1", "+3V3", 18.0, 33.0, 1.5, value="LOAD")
    b.via("+3V3", 18.0, 26.0)
    b.track("+3V3", F, 0.25, (18.0, 26.0), (18.0, 33.0))
    if led_net:
        b.square_pad("R1", "2", "LED_A", 36.0, 36.0, 1.0, value="330R")
        b.square_pad("D1", "1", "LED_A", 46.0, 36.0, 1.0, value="LED")
        b.track("LED_A", F, 0.3, (36.0, 36.0), (46.0, 36.0))
    return b.snapshot(outline=box(0, 0, 60, 40))


class PowerChain:
    """The dimensions of KiPI's power-chain validation board
    (``examples/validation/make_boards.py``), copied so its hand calculations hold here too.

    2 mm wide strips on F.Cu over a 2 mm ground strip on B.Cu, 1 oz copper, pads 1 mm long,
    positions along x (mm). F.Cu: J1.1, U1.1 on VIN | U1.2, U4.1, FB1.1 on +3V3 | FB1.2, U2.1
    on +3V3_F | U2.2, U3.1 on +1V8. B.Cu (GND): J1.2, U1.3, U4.2, U2.3, U3.2.

    A 12 V input J1 feeds switcher U1 (3.3 V); ferrite FB1 joins +3V3 to +3V3_F, which feeds
    LDO U2 (1.8 V), regulated at its load U3 (remote and ground sense)."""
    W = 2.0
    VIN = {"J1.1": 0.0, "U1.1": 29.0}
    V3V3 = {"U1.2": 32.0, "U4.1": 46.0, "FB1.1": 61.0}
    V3V3_F = {"FB1.2": 64.0, "U2.1": 79.0}
    V1V8 = {"U2.2": 82.0, "U3.1": 97.0}
    GND = {"J1.2": 0.0, "U1.3": 31.0, "U4.2": 46.0, "U2.3": 80.5, "U3.2": 97.0}
    V_SRC, V_SMPS, V_LDO = 12.0, 3.3, 1.8
    ETA, IQ_SMPS, IQ_LDO = 0.9, 0.005, 0.002
    R_FB = 0.05
    I_U3, I_U4 = 2.0, 0.5


def power_chain_board(island: bool = False) -> BoardSnapshot:
    """``island`` adds U9, a part whose +3V3 and GND pads sit on copper joined to nothing
    (a load that cannot be reached: disconnected)."""
    g, b = PowerChain, SyntheticBoard("power_chain", two_layer_stackup())
    for net, pins in (("VIN", g.VIN), ("+3V3", g.V3V3), ("+3V3_F", g.V3V3_F), ("+1V8", g.V1V8)):
        xs = list(pins.values())
        b.zone(net, F, box(min(xs), 0, max(xs) + 1, g.W))
        for pin, x in pins.items():
            ref, num = pin.split(".")
            b.pad(ref, num, net, box(x, 0, x + 1, g.W))
    b.zone("GND", B, box(0, 0, max(g.GND.values()) + 1, g.W))
    for pin, x in g.GND.items():
        ref, num = pin.split(".")
        b.pad(ref, num, "GND", box(x, 0, x + 1, g.W), layers=(B,))
    if island:
        b.zone("+3V3", F, box(110, 0, 113, g.W))
        b.pad("U9", "1", "+3V3", box(111, 0, 112, g.W))
        b.zone("GND", B, box(110, 0, 113, g.W))
        b.pad("U9", "2", "GND", box(111, 0, 112, g.W), layers=(B,))
    return b.snapshot()


def power_chain_project(board: str = "power_chain.kipi.json.gz") -> Project:
    """The power chain's setup as a Coppernicus project (KiPI's validation setup, without
    its load tolerances: Coppernicus sets no limit the user did not)."""
    g = PowerChain
    return Project(board=board, rails=[
        Rail("VIN", sources=[Source("J1", g.V_SRC, ["1"], ground_pins=["2"], ground_net="GND")]),
        Rail("+3V3",
             sources=[Source("U1", g.V_SMPS, ["2"], kind="smps", efficiency=g.ETA,
                             quiescent_a=g.IQ_SMPS, input_pins=["1"], input_net="VIN",
                             ground_pins=["3"], ground_net="GND")],
             loads=[Load("U4", g.I_U4, ["1"], ground_pins=["2"], ground_net="GND")]),
        Rail("+1V8",
             sources=[Source("U2", g.V_LDO, ["2"], kind="ldo", quiescent_a=g.IQ_LDO,
                             input_pins=["1"], input_net="+3V3_F", ground_pins=["3"],
                             ground_net="GND", sense_ref="U3", sense_pins=["1"], sense_net="+1V8",
                             ground_sense_ref="U3", ground_sense_pins=["2"],
                             ground_sense_net="GND")],
             loads=[Load("U3", g.I_U3, ["1"], ground_pins=["2"], ground_net="GND")]),
    ], links=[Link("FB1", "FB1", ["1"], "+3V3", ["2"], "+3V3_F", g.R_FB)])


class Pack:
    """A cell pack's return, symmetric about x = 30 mm: the negative pole is two holders, BT4
    and BT8, each with its two tabs on -V_BAT, at the two ends of a B.Cu plane; the load U1
    returns its current into the middle of the plane, fed on F.Cu from the positive holder BT1.
    1 oz copper, positions in mm."""
    POS, NEG = "+V_BAT", "-V_BAT"
    PLANE = (0.0, 0.0, 60.0, 20.0)                     # -V_BAT, B.Cu
    TAB = 3.0                                          # a square holder tab
    HOLDERS = {"BT4": ((4.0, 6.0), (4.0, 14.0)), "BT8": ((56.0, 6.0), (56.0, 14.0))}
    U1_GND = (30.0, 10.0)
    RAIL = (26.0, 0.0, 34.0, 20.0)                     # +V_BAT, F.Cu
    BT1, U1 = (30.0, 3.0), (30.0, 17.0)
    V_BAT, I_U1 = 6.4, 2.0


def pack_board() -> BoardSnapshot:
    g, b = Pack, SyntheticBoard("pack", two_layer_stackup())
    b.zone(g.NEG, B, box(*g.PLANE))
    for ref, tabs in g.HOLDERS.items():
        for number, (x, y) in enumerate(tabs, start=1):
            b.square_pad(ref, str(number), g.NEG, x, y, g.TAB, layers=(B,), value="HOLDER")
    b.square_pad("U1", "2", g.NEG, *g.U1_GND, 2.0, layers=(B,), value="LOAD")
    b.zone(g.POS, F, box(*g.RAIL))
    b.square_pad("BT1", "1", g.POS, *g.BT1, g.TAB, value="HOLDER")
    b.square_pad("U1", "1", g.POS, *g.U1, 2.0, value="LOAD")
    return b.snapshot()


def pack_project(grounds: Sequence[str] = ("BT4", "BT8"), board: str = "pack.kipi.json.gz") -> Project:
    """The pack as a project: BT1 holds +V_BAT, its ground terminal on every pad of each holder
    in ``grounds`` (the first is ``ground``, the others ``extra_ground_pins``); U1 draws 2 A."""
    g = Pack
    first, *more = grounds
    source = Source("BT1", g.V_BAT, ground_ref=first, ground_net=g.NEG,
                    extra_ground_pins=[f"{r}.*" for r in more] or None)
    return Project(board=board, rails=[Rail(g.POS, sources=[source], loads=[
        Load("U1", g.I_U1, ["1"], ground_pins=["2"], ground_net=g.NEG)])])


# ---------------------------------------------------------------------- AC boards (Task 9)
# Copied from KiPI's AC validation boards (examples/validation/make_boards.py:65-82,
# :333-449), dimensions and part values unchanged, so its hand calculations hold here too.

IN1, IN2 = 4, 5                 # KiCad layer ids of In1.Cu and In2.Cu
OZ_HALF = 0.0175
AC_ER = 4.5                     # FR4 of KiPI's validation stackup


def four_layer_stackup(copper=(OZ1, OZ_HALF, OZ_HALF, OZ1), diel=(0.2, 1.0, 0.2),
                       er: float = AC_ER) -> Stackup:
    """KiPI's validation stackup: four copper layers (or two, with one dielectric), εr 4.5."""
    ids = [F, IN1, IN2, B] if len(copper) == 4 else [F, B]
    names = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"] if len(copper) == 4 else ["F.Cu", "B.Cu"]
    total = sum(copper) + sum(diel)
    z, cu, ds = total, [], []
    for i, (lid, name, t) in enumerate(zip(ids, names, copper)):
        z -= t
        cu.append(CopperLayer(lid, name, i, t, z))
        if i < len(diel):
            z -= diel[i]
            ds.append(DielectricLayer(diel[i], "FR4", er, lid, ids[i + 1]))
    return Stackup(cu, ds, total)


class AcPlane:
    """A rail plane on F.Cu over a GND plane on In1.Cu, 0.2 mm apart. The probe U1 has a
    rail pad on the plane and a GND pad in a cut-out, with a via down to In1.Cu."""
    SIZE = 100.0
    H = 0.2
    PROBE = (5.0, 5.0)
    PAD, HOLE, GAP = 0.6, 1.2, 1.2     # pad side, GND pad cut-out side, rail pad -> GND pad
    MAX_EDGE = 2.0


class AcDecap:
    """A 50 mm plane pair (as :class:`AcPlane`) with one capacitor C1 beside the probe U1."""
    SIZE = 50.0
    PROBE = (25.0, 25.0)
    CAP = (25.0, 30.0)
    C, ESL, ESR = 10e-6, 0.5e-9, 0.02
    MAX_EDGE = 1.0


class AcFerrite:
    """+3V3 (a 40 mm plane pair with a bulk capacitor C1) feeds +3V3_F (a 15 mm plane pair
    with the probe U2) through ferrite FB1, a link of R_FB and L_FB. The source U1 has no
    ground pins."""
    SIZE_A, SIZE_B, GAP = 40.0, 15.0, 5.0
    C, ESL, ESR = 100e-6, 1e-9, 0.01
    R_FB, L_FB = 1.0, 1e-6
    MAX_EDGE = 1.0


AC_BANDWIDTH_HZ = 100.0          # KiPI's validation VRMs: 0.1 kHz, below the sweep


def _ac_part(b: SyntheticBoard, ref, xy, value, rail="+3V3", gap=AcPlane.GAP):
    """A two-pad part: rail pad at ``xy``, GND pad ``gap`` to the right with a via down to
    In1.Cu. Returns the GND pad's cut-out in the rail plane."""
    x, y = xy
    s = AcPlane.PAD / 2
    b.pad(ref, "1", rail, box(x - s, y - s, x + s, y + s), value=value)
    gx = x + gap
    b.pad(ref, "2", "GND", box(gx - s, y - s, gx + s, y + s), value=value)
    b.via("GND", gx, y, 0.3, 0.6, layers=(F, IN1))
    h = AcPlane.HOLE / 2
    return box(gx - h, y - h, gx + h, y + h)


def _ac_board(name, size, parts, rail="+3V3", er: float = AC_ER) -> SyntheticBoard:
    b = SyntheticBoard(name, four_layer_stackup((OZ1, OZ_HALF, OZ_HALF, OZ1), (AcPlane.H, 1.0, 0.2), er))
    holes = [_ac_part(b, ref, xy, value, rail) for ref, xy, value in parts]
    plane = box(0, 0, size, size)
    for h in holes:
        plane = plane.difference(h)
    b.zone(rail, F, plane)
    b.zone("GND", IN1, box(0, 0, size, size))
    return b


def ac_plane_board() -> BoardSnapshot:
    g = AcPlane
    return _ac_board("ac_plane", g.SIZE, [("U1", g.PROBE, "Probe")]).snapshot()


def ac_decap_board(er: float = AC_ER) -> BoardSnapshot:
    """``er`` 0: a stackup that gives no εr (KiPI then uses ac.default_er)."""
    g = AcDecap
    return _ac_board("ac_decap", g.SIZE, [("U1", g.PROBE, "Probe"), ("C1", g.CAP, "10u")], er=er).snapshot()


def ac_ferrite_board() -> BoardSnapshot:
    g = AcFerrite
    b = SyntheticBoard("ac_ferrite", four_layer_stackup((OZ1, OZ_HALF, OZ_HALF, OZ1), (AcPlane.H, 1.0, 0.2)))
    xb = g.SIZE_A + g.GAP                      # +3V3_F plane's left edge
    yb = (g.SIZE_A - g.SIZE_B) / 2
    holes_a = [_ac_part(b, "C1", (20.0, 20.0), "100u")]
    holes_b = [_ac_part(b, "U2", (xb + 7.0, yb + 7.5), "Probe", rail="+3V3_F")]
    b.pad("U1", "1", "+3V3", box(5 - 0.3, 20 - 0.3, 5 + 0.3, 20 + 0.3), value="Regulator")
    s = AcPlane.PAD / 2
    b.pad("FB1", "1", "+3V3", box(g.SIZE_A - 1.0 - s, 20 - s, g.SIZE_A - 1.0 + s, 20 + s),
          value="Ferrite")
    b.pad("FB1", "2", "+3V3_F", box(xb + 1.0 - s, 20 - s, xb + 1.0 + s, 20 + s))
    plane_a, plane_b = box(0, 0, g.SIZE_A, g.SIZE_A), box(xb, yb, xb + g.SIZE_B, yb + g.SIZE_B)
    for h in holes_a:
        plane_a = plane_a.difference(h)
    for h in holes_b:
        plane_b = plane_b.difference(h)
    b.zone("+3V3", F, plane_a)
    b.zone("+3V3_F", F, plane_b)
    b.zone("GND", IN1, box(0, 0, xb + g.SIZE_B, g.SIZE_A))
    return b.snapshot()


def _ac_probe(ref: str, rail: str = "+3V3") -> Probe:
    return Probe(ref, ref, rail, ["1"], ground_pins=["2"], ground_net="GND")


def ac_plane_project(board: str = "ac_plane.kipi.json.gz") -> Project:
    """KiPI's ac_plane setup: the source on the probe's pins, its sweep (to 1 GHz, past the
    first cavity mode at 706.6 MHz) and its 0.1 kHz bandwidth."""
    g = AcPlane
    return Project(board=board, rails=[Rail("+3V3", sources=[
        Source("U1", 3.3, ["1"], ground_pins=["2"], ground_net="GND")])],
        probes=[_ac_probe("U1")],
        ac=AcOptions(f_start_hz=1e3, f_stop_hz=1e9, points_per_decade=100,
                     field_points_per_decade=20, max_edge_mm=g.MAX_EDGE,
                     bandwidth_hz={"U1": AC_BANDWIDTH_HZ}))


def ac_decap_project(board: str = "ac_decap.kipi.json.gz") -> Project:
    """KiPI's ac_decap setup: the plane pair with model "10u" on C1."""
    g = AcDecap
    return Project(board=board, rails=[Rail("+3V3", sources=[
        Source("U1", 3.3, ["1"], ground_pins=["2"], ground_net="GND")])],
        probes=[_ac_probe("U1")], capacitors=[CapModel("10u", g.C, g.ESL, g.ESR, ["C1"])],
        ac=AcOptions(f_start_hz=1e3, f_stop_hz=1e9, points_per_decade=100,
                     field_points_per_decade=10, max_edge_mm=g.MAX_EDGE,
                     bandwidth_hz={"U1": AC_BANDWIDTH_HZ}))


def ac_ferrite_project(board: str = "ac_ferrite.kipi.json.gz") -> Project:
    """KiPI's ac_ferrite setup: FB1 a link of R_FB with L_FB as its series inductance, the
    probe U2 on +3V3_F, the source U1 without ground pins (the ground is the probe's)."""
    g = AcFerrite
    return Project(board=board, rails=[Rail("+3V3", sources=[Source("U1", 3.3, ["1"])])],
                   links=[Link("FB1", "FB1", ["1"], "+3V3", ["2"], "+3V3_F", g.R_FB)],
                   probes=[_ac_probe("U2", "+3V3_F")],
                   capacitors=[CapModel("100u", g.C, g.ESL, g.ESR, ["C1"])],
                   ac=AcOptions(f_start_hz=1e3, f_stop_hz=300e6, points_per_decade=100,
                                field_points_per_decade=10, max_edge_mm=g.MAX_EDGE,
                                bandwidth_hz={"U1": AC_BANDWIDTH_HZ},
                                link_esl_h={"FB1": g.L_FB}))


def save_snapshot(snapshot: BoardSnapshot, path) -> None:
    """Write a board snapshot (``*.json.gz``) that :meth:`Board.open` reads back."""
    from kipi.core.model.snapshot_io import save
    save(snapshot, str(path))


# ---------------------------------------------------------------------- noise board (Task 10)
# Copied from KiPI's coupled-noise validation board (examples/validation/make_boards.py:454-525),
# dimensions and part values unchanged, so its accuracy tests hold here too.

class CoupledNoise:
    """A 12 V to 1.8 V buck (U1, power stage) on F.Cu over a GND plane on In1.Cu, with three
    0.2 mm victims, each between two ICs with a ground pin:

    * SIG_SW beside the switch node's pour (capacitive coupling, with a like inductive part
      through its ends beside the output capacitor's via),
    * SIG_LOOP beside the hot loop's VIN track (inductive coupling dominates),
    * SIG_BURIED on In2.Cu under SIG_LOOP, behind the plane (shielded: far less noise).

    U1's output pin is L1.2 (the inductor's VOUT pad), its input U1.1 and its ground U1.2."""
    FSW, RISE = 1e6, 2e-9
    VIN, VOUT, LOAD = 12.0, 1.8, 5.0
    L, COSS = 1e-6, 300e-12
    ETA = 0.9                        # KiPI's Vrm default (dc/pi/model.py:93), which its setup keeps
    GAP = 0.2                        # victim to aggressor copper
    SW_POUR = 4.0
    C1 = (10e-6, 0.4e-9, 0.003)      # C, ESL, ESR of the input capacitor
    C2 = (47e-6, 0.6e-9, 0.002)      # ... and of the output capacitor
    VICTIMS = (("SIG_SW", "U3", "U4"), ("SIG_LOOP", "U5", "U6"), ("SIG_BURIED", "U7", "U8"))


def coupled_noise_board() -> BoardSnapshot:
    g = CoupledNoise
    b = SyntheticBoard("coupled_noise", four_layer_stackup())

    def sq(x, y, s):
        return box(x - s / 2, y - s / 2, x + s / 2, y + s / 2)

    def part(ref, value, pins, size=1.0):
        for num, net, (x, y) in pins:
            b.pad(ref, num, net, sq(x, y, size), value=value)
            if net == "GND":
                b.via("GND", x, y + size / 2, 0.3, 0.6, layers=(F, IN1))

    part("J1", "CONN", [("1", "VIN", (2, 10)), ("2", "GND", (2, 14))])
    part("C1", "10uF", [("1", "VIN", (6, 10)), ("2", "GND", (6, 14))])
    part("U1", "Power stage", [("1", "VIN", (10, 10)), ("2", "GND", (10, 14)), ("3", "SW", (12, 12))])
    part("L1", "1uH", [("1", "SW", (16, 12)), ("2", "VOUT", (20, 12))])
    part("C2", "47uF", [("1", "VOUT", (24, 12)), ("2", "GND", (24, 15))])
    part("U2", "Load", [("1", "VOUT", (28, 12)), ("2", "GND", (28, 15))])
    for net, a, c in (("VIN", (2, 10), (10, 10)), ("GND", (2, 14), (10, 14)),
                      ("SW", (12, 12), (16, 12)), ("VOUT", (20, 12), (28, 12)),
                      ("GND", (24, 15), (28, 15))):
        b.track(net, F, 1.0, a, c)
    b.zone("SW", F, sq(13.0, 12.0, g.SW_POUR))
    b.zone("GND", IN1, box(0, 0, 32, 20))
    y_sw = 12.0 + g.SW_POUR / 2 + g.GAP + 0.1
    y_loop = 10.0 - 0.5 - g.GAP - 0.1
    for net, layer, y, x0, x1, refs, dy in (
            ("SIG_SW", F, y_sw, 11.5, 24.0, ("U3", "U4"), 0.6),
            ("SIG_LOOP", F, y_loop, 3.0, 9.5, ("U5", "U6"), -0.6),
            ("SIG_BURIED", IN2, y_loop, 3.0, 9.5, ("U7", "U8"), -1.2)):
        for ref, x in zip(refs, (x0, x1)):
            b.pad(ref, "1", net, sq(x, y, 0.3), layers=(layer,), value="IC")
            b.pad(ref, "2", "GND", sq(x, y + dy, 0.3), layers=(layer,), value="IC")
            b.via("GND", x, y + dy, 0.2, 0.3, layers=(F, IN1, IN2) if layer == IN2 else (F, IN1))
        b.track(net, layer, 0.2, (x0, y), (x1, y))
    return b.snapshot()


def coupled_noise_project(board: str = "coupled_noise.kipi.json.gz", qrr_nc: Optional[float] = None,
                          logic_v: Optional[float] = None, ripple_probe: bool = True) -> Project:
    """KiPI's coupled-noise setup as a project: J1 12 V on VIN; U1 a switcher (efficiency 0.9,
    KiPI's default that its setup keeps) holding VOUT at 1.8 V at L1.2, fed at U1.1, ground
    U1.2; U2 drawing 5 A; models 10u on C1 and 47u on C2; aggressor U1 at 1 MHz, 2 ns edges,
    Coss 300 pF; the three victims as cmos lines with both ends. ``qrr_nc`` None leaves KiPI's
    stand-in (as its setup does); ``logic_v`` None sets no margin; ``ripple_probe`` adds the
    probe LOAD at U2 and names it for the ripple."""
    g = CoupledNoise
    gnd = dict(ground_pins=["2"], ground_net="GND")
    project = Project(board=board, rails=[
        Rail("VIN", sources=[Source("J1", g.VIN, ["1"], **gnd)]),
        Rail("VOUT", sources=[Source("L1", g.VOUT, ["2"], name="U1", kind="smps", efficiency=g.ETA,
                                     input_ref="U1", input_pins=["1"], input_net="VIN",
                                     ground_ref="U1", **gnd)],
             loads=[Load("U2", g.LOAD, ["1"], **gnd)])],
        capacitors=[CapModel("10u", *g.C1, ["C1"]), CapModel("47u", *g.C2, ["C2"])])
    phase = Phase(inductor="L1", inductance_h=g.L, switch_net="SW", high_side_ref="U1",
                  high_side_pins=["1"], high_side_net="VIN", low_side_ref="U1", low_side_pins=["2"],
                  low_side_net="GND", input_caps=["C1"], output_caps=["C2"], coss_f=g.COSS,
                  qrr_nc=qrr_nc)
    project.aggressors = [Aggressor("U1", vrm="U1", fsw_hz=g.FSW, rise_s=g.RISE, fall_s=g.RISE,
                                    phases=[phase], ripple_probes=["LOAD"] if ripple_probe else [])]
    if ripple_probe:
        project.probes = [Probe("LOAD", "U2", "VOUT", ["1"], **gnd)]
    project.victims = [Victim(net, preset="cmos", driver_ref=d, driver_pins=["1"], receiver_ref=r,
                              receiver_pins=["1"], logic_v=logic_v) for net, d, r in g.VICTIMS]
    return project


# ---------------------------------------------------------------------- SI boards (SI task 1.2)
# One signal net each, closed-form geometry (straights on round coordinates, quarter arcs), on a
# four-layer stackup, for the SI topology, sections and discontinuities. Each board's dimensions
# are a class, so the later SI tasks reuse the same numbers. Lines run along y = 0 unless said.

def si_stackup() -> Stackup:
    """F.Cu | 0.2 mm | In1.Cu | 0.2 mm | In2.Cu | 0.2 mm | B.Cu, 1 oz copper on every layer, εr
    :data:`AC_ER`: an F.Cu (B.Cu) line lies 0.2 mm over a plane on In1.Cu (In2.Cu), an In2.Cu
    line midway between planes on In1.Cu and B.Cu (a symmetric stripline)."""
    return four_layer_stackup(copper=(OZ1, OZ1, OZ1, OZ1), diel=(0.2, 0.2, 0.2))


class SiLine:
    """What the SI boards share (mm): the signal net and its planes' net, the track widths, the
    square SMD pad every line ends on (its centre at the track's end), the vias, and the planes'
    clearance hole around a signal via."""
    NET, GND = "SIG", "GND"
    W = 0.35                    # F.Cu / B.Cu track width
    W_INNER = 0.15              # In2.Cu (stripline) track width
    PAD = 0.6                   # square SMD pad side
    DRILL, VIA = 0.3, 0.6       # via drill and pad diameters
    ANTIPAD = 1.0               # diameter of a plane's clearance hole around a signal via
    LAYERS = (F, IN1, IN2, B)   # every layer a through via spans


def _si_plane(b: SyntheticBoard, layer: int, rect, holes=()):
    """A GND plane on ``layer`` over ``rect`` (x0, y0, x1, y1), with a clearance hole of
    :attr:`SiLine.ANTIPAD` around each point of ``holes``."""
    geom = box(*rect)
    for x, y in holes:
        geom = geom.difference(shapely.Point(x, y).buffer(SiLine.ANTIPAD / 2, quad_segs=16))
    b.zone(SiLine.GND, layer, geom)


def _ends(b: SyntheticBoard, net: str, driver, receiver, receiver_layer: int = F):
    b.square_pad("U1", "1", net, *driver, SiLine.PAD, value="DRIVER")
    b.square_pad("U2", "1", net, *receiver, SiLine.PAD, layers=(receiver_layer,), value="RECEIVER")


class Microstrip(SiLine):
    """U1.1 (X0, 0) → U2.1 (X1, 0): one straight F.Cu track over a GND plane on In1.Cu."""
    X0, X1 = 0.0, 40.0
    PLANE = (-5.0, -5.0, 45.0, 5.0)


def microstrip_board() -> BoardSnapshot:
    g, b = Microstrip, SyntheticBoard("si_microstrip", si_stackup())
    _ends(b, g.NET, (g.X0, 0.0), (g.X1, 0.0))
    b.track(g.NET, F, g.W, (g.X0, 0.0), (g.X1, 0.0))
    _si_plane(b, IN1, g.PLANE)
    return b.snapshot()


class Stripline(SiLine):
    """U1.1 (F.Cu, X_PAD[0]) → F.Cu lead → through via at X_VIA[0] → In2.Cu stripline between GND
    planes on In1.Cu and B.Cu (both with the vias' clearance holes) → through via at X_VIA[1] →
    F.Cu lead → U2.1 (F.Cu, X_PAD[1]). Each via's In2.Cu → B.Cu barrel is an open stub."""
    X_PAD = (0.0, 42.0)
    X_VIA = (1.0, 41.0)
    PLANE = (-5.0, -5.0, 47.0, 5.0)


def stripline_board() -> BoardSnapshot:
    g, b = Stripline, SyntheticBoard("si_stripline", si_stackup())
    (p0, p1), (v0, v1) = g.X_PAD, g.X_VIA
    _ends(b, g.NET, (p0, 0.0), (p1, 0.0))
    b.track(g.NET, F, g.W, (p0, 0.0), (v0, 0.0))
    b.typed_via(g.NET, v0, 0.0, g.LAYERS, "through", g.DRILL, g.VIA)
    b.track(g.NET, IN2, g.W_INNER, (v0, 0.0), (v1, 0.0))
    b.typed_via(g.NET, v1, 0.0, g.LAYERS, "through", g.DRILL, g.VIA)
    b.track(g.NET, F, g.W, (v1, 0.0), (p1, 0.0))
    for layer in (IN1, B):
        _si_plane(b, layer, g.PLANE, holes=[(x, 0.0) for x in g.X_VIA])
    return b.snapshot()


class LayerChange(SiLine):
    """U1.1 (0, 0) → F.Cu track over a GND plane on In1.Cu → through via at (X_VIA, 0) → B.Cu
    track over a GND plane on In2.Cu → U2.1, a B.Cu pad at (X1, 0): the reference plane changes
    at the via. Both planes have the via's clearance hole; a GND through via at STITCH joins them."""
    X_VIA, X1 = 20.0, 40.0
    STITCH = (20.0, 1.5)
    PLANE = (-5.0, -5.0, 45.0, 5.0)


def layer_change_board() -> BoardSnapshot:
    g, b = LayerChange, SyntheticBoard("si_layer_change", si_stackup())
    _ends(b, g.NET, (0.0, 0.0), (g.X1, 0.0), receiver_layer=B)
    b.track(g.NET, F, g.W, (0.0, 0.0), (g.X_VIA, 0.0))
    b.typed_via(g.NET, g.X_VIA, 0.0, g.LAYERS, "through", g.DRILL, g.VIA)
    b.track(g.NET, B, g.W, (g.X_VIA, 0.0), (g.X1, 0.0))
    for layer in (IN1, IN2):
        _si_plane(b, layer, g.PLANE, holes=[(g.X_VIA, 0.0)])
    b.typed_via(g.GND, *g.STITCH, g.LAYERS, "through", g.DRILL, g.VIA)
    return b.snapshot()


class Stub(SiLine):
    """U1.1 (X0, 0) → U2.1 (X1, 0): one straight F.Cu track over a GND plane on In1.Cu, and an
    open stub: a track that starts ON that track's centre-line at (X_STUB, 0), between its ends
    (the line is one segment, not two meeting there), and ends unconnected at (X_STUB, Y_END)."""
    X0, X1 = 0.0, 40.0
    X_STUB, Y_END = 20.0, 5.0
    PLANE = (-5.0, -5.0, 45.0, 10.0)


def stub_board() -> BoardSnapshot:
    g, b = Stub, SyntheticBoard("si_stub", si_stackup())
    _ends(b, g.NET, (g.X0, 0.0), (g.X1, 0.0))
    b.track(g.NET, F, g.W, (g.X0, 0.0), (g.X1, 0.0))
    b.track(g.NET, F, g.W, (g.X_STUB, 0.0), (g.X_STUB, g.Y_END))
    _si_plane(b, IN1, g.PLANE)
    return b.snapshot()


class TBranch(SiLine):
    """U1.1 (0, 0) → JUNCTION, where three track ends meet; one branch → CORNERS[0] → U2.1 at U2,
    the other → CORNERS[1] → U3.1 at U3. F.Cu over a GND plane on In1.Cu. Track lengths:
    U1 → U2 20 + 10 + 20 = 50 mm, U1 → U3 20 + 5 + 10 = 35 mm."""
    JUNCTION = (20.0, 0.0)
    CORNERS = ((20.0, 10.0), (20.0, -5.0))
    U2, U3 = (40.0, 10.0), (30.0, -5.0)
    PLANE = (-5.0, -10.0, 45.0, 15.0)


def t_branch_board() -> BoardSnapshot:
    g, b = TBranch, SyntheticBoard("si_t_branch", si_stackup())
    _ends(b, g.NET, (0.0, 0.0), g.U2)
    b.square_pad("U3", "1", g.NET, *g.U3, g.PAD, value="RECEIVER")
    b.track(g.NET, F, g.W, (0.0, 0.0), g.JUNCTION)
    for corner, end in zip(g.CORNERS, (g.U2, g.U3)):
        b.track(g.NET, F, g.W, g.JUNCTION, corner)
        b.track(g.NET, F, g.W, corner, end)
    _si_plane(b, IN1, g.PLANE)
    return b.snapshot()


class SeriesR(SiLine):
    """A series resistor between two nets: NETS[0] U1.1 (0, 0) → R1.1 at (R_X[0], 0); NETS[1]
    R1.2 at (R_X[1], 0) → U2.1 (X1, 0). R1 is a 0402 of Value VALUE. F.Cu over a GND plane on
    In1.Cu."""
    NETS = ("SIG_A", "SIG_B")
    R_X = (19.5, 20.5)
    R_PAD = 0.5
    X1 = 40.0
    VALUE = "33R"
    LIB_ID = "Resistor_SMD:R_0402_1005Metric"
    PLANE = (-5.0, -5.0, 45.0, 5.0)


def series_r_board() -> BoardSnapshot:
    g, b = SeriesR, SyntheticBoard("si_series_r", si_stackup())
    a, c = g.NETS
    b.square_pad("U1", "1", a, 0.0, 0.0, g.PAD, value="DRIVER")
    for pin, net, x in (("1", a, g.R_X[0]), ("2", c, g.R_X[1])):
        b.square_pad("R1", pin, net, x, 0.0, g.R_PAD, value=g.VALUE, lib_id=g.LIB_ID)
    b.square_pad("U2", "1", c, g.X1, 0.0, g.PAD, value="RECEIVER")
    b.track(a, F, g.W, (0.0, 0.0), (g.R_X[0], 0.0))
    b.track(c, F, g.W, (g.R_X[1], 0.0), (g.X1, 0.0))
    _si_plane(b, IN1, g.PLANE)
    return b.snapshot()


class Arcs(SiLine):
    """U1.1 (0, 0) → (S, 0) → quarter arc of radius R about (S, R) → (S + R, R) → (S + R, S + R)
    → quarter arc about (S + 2R, S + R), turning the other way → (S + 2R, S + 2R) → U2.1
    (2S + 2R, S + 2R), with S = STRAIGHT: three straights and two quarter arcs (an S-bend),
    3S + πR = 30 + 5π mm in all. F.Cu over a GND plane on In1.Cu."""
    STRAIGHT, R = 10.0, 5.0
    LENGTH = 3 * STRAIGHT + math.pi * R
    PLANE = (-5.0, -5.0, 35.0, 25.0)

    @classmethod
    def points(cls):
        """The track's vertices in order: (kind, start, mid, end), mid None for a straight."""
        s, r, h = cls.STRAIGHT, cls.R, cls.R * math.sqrt(0.5)
        return [("track", (0.0, 0.0), None, (s, 0.0)),
                ("arc", (s, 0.0), (s + h, r - h), (s + r, r)),
                ("track", (s + r, r), None, (s + r, s + r)),
                ("arc", (s + r, s + r), (s + 2 * r - h, s + r + h), (s + 2 * r, s + 2 * r)),
                ("track", (s + 2 * r, s + 2 * r), None, (2 * s + 2 * r, s + 2 * r))]


def arcs_board() -> BoardSnapshot:
    g, b = Arcs, SyntheticBoard("si_arcs", si_stackup())
    pieces = g.points()
    _ends(b, g.NET, pieces[0][1], pieces[-1][3])
    for kind, start, mid, end in pieces:
        if kind == "arc":
            b.arc(g.NET, F, g.W, start, mid, end)
        else:
            b.track(g.NET, F, g.W, start, end)
    _si_plane(b, IN1, g.PLANE)
    return b.snapshot()


class NoReference(SiLine):
    """U1.1 (X0, 0) → U2.1 (X1, 0): one straight F.Cu track; the GND plane on In1.Cu stops at
    x = GAP[0] and starts again at x = GAP[1]. No copper of any other net lies over the gap, on
    any layer: that stretch of line has no reference."""
    X0, X1 = 0.0, 40.0
    GAP = (15.0, 25.0)
    PLANES = ((-5.0, -5.0, 15.0, 5.0), (25.0, -5.0, 45.0, 5.0))


def no_reference_board() -> BoardSnapshot:
    g, b = NoReference, SyntheticBoard("si_no_reference", si_stackup())
    _ends(b, g.NET, (g.X0, 0.0), (g.X1, 0.0))
    b.track(g.NET, F, g.W, (g.X0, 0.0), (g.X1, 0.0))
    for rect in g.PLANES:
        _si_plane(b, IN1, rect)
    return b.snapshot()


class Trap(SiLine):
    """The coincident-XY trap: an F.Cu track from U1.1 (0, 0) and a B.Cu track to U2.1 (a B.Cu pad
    at (X1, 0)) end at the same point (X_MEET, 0) with no via there: NOT connected, though a
    merge by XY alone joins them. ``trap_board(via=...)`` puts a via there: "blind" spans F.Cu and
    In1.Cu only (it does not reach B.Cu: still not connected), "through" all four layers."""
    X_MEET, X1 = 20.0, 40.0
    VIAS = {"blind": (F, IN1), "through": SiLine.LAYERS}


def trap_board(via: str = "") -> BoardSnapshot:
    g, b = Trap, SyntheticBoard("si_trap", si_stackup())
    if via and via not in g.VIAS:
        raise ValueError(f"via must be '', 'blind' or 'through', not {via!r}")
    _ends(b, g.NET, (0.0, 0.0), (g.X1, 0.0), receiver_layer=B)
    b.track(g.NET, F, g.W, (0.0, 0.0), (g.X_MEET, 0.0))
    b.track(g.NET, B, g.W, (g.X_MEET, 0.0), (g.X1, 0.0))
    if via:
        b.typed_via(g.NET, g.X_MEET, 0.0, g.VIAS[via], via, g.DRILL, g.VIA)
    return b.snapshot()


# ---------------------------------------------------------------------- SI sections (SI task 1.4)
# Synthetic boards have no file for Task 1.1's reader, so their SI materials are built here; and
# three boards for geometry events the boards above do not have (a width step, neighbouring
# copper that starts and ends mid-run, a plane edge crossing an arc).

def si_materials(loss_tangent: float = 0.02):
    """The SI materials of :func:`si_stackup` in Task 1.1's form (``SiStackup``): its three 0.2 mm
    dielectrics, εr :data:`AC_ER` and ``loss_tangent``, both marked "board" (they are this
    synthetic board's own values); no solder mask."""
    from coppernicus.engine.si.stackup import DEFAULTS, Dielectric, Material, SiStackup, SubLayer

    names = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
    src = "synthetic SI stackup (si_stackup())"
    er = Material(AC_ER, "board", src, DEFAULTS["fr4_epsilon_r"].typical_range)
    tand = Material(loss_tangent, "board", src, DEFAULTS["fr4_loss_tangent"].typical_range)
    return SiStackup(tuple(Dielectric(f"dielectric {i}", (names[i - 1], names[i]),
                                      (SubLayer(0.2, "FR4", er, tand),)) for i in range(1, 4)))


class WidthStep(SiLine):
    """U1.1 (0, 0) → F.Cu track of width W to (X_STEP, 0), where a track of width W_NARROW
    continues to U2.1 (X1, 0): a width change at a plain joint. F.Cu over a GND plane on In1.Cu."""
    X_STEP, X1 = 20.0, 40.0
    W_NARROW = 0.2
    PLANE = (-5.0, -5.0, 45.0, 5.0)


def width_step_board() -> BoardSnapshot:
    g, b = WidthStep, SyntheticBoard("si_width_step", si_stackup())
    _ends(b, g.NET, (0.0, 0.0), (g.X1, 0.0))
    b.track(g.NET, F, g.W, (0.0, 0.0), (g.X_STEP, 0.0))
    b.track(g.NET, F, g.W_NARROW, (g.X_STEP, 0.0), (g.X1, 0.0))
    _si_plane(b, IN1, g.PLANE)
    return b.snapshot()


class Neighbour(SiLine):
    """The line of :class:`Microstrip` (U1.1 (X0, 0) → U2.1 (X1, 0), F.Cu over a GND plane on
    In1.Cu), and a track of net NET_AGG on F.Cu, width W, parallel at y = Y_AGG from x = X_AGG[0]
    to X_AGG[1] (no pads): neighbouring copper that starts and ends mid-run, its copper edge
    Y_AGG - W from the line's."""
    X0, X1 = 0.0, 40.0
    NET_AGG = "AGG"
    Y_AGG = 0.7
    X_AGG = (10.0, 30.0)
    PLANE = (-5.0, -5.0, 45.0, 5.0)


def neighbour_board() -> BoardSnapshot:
    g, b = Neighbour, SyntheticBoard("si_neighbour", si_stackup())
    _ends(b, g.NET, (g.X0, 0.0), (g.X1, 0.0))
    b.track(g.NET, F, g.W, (g.X0, 0.0), (g.X1, 0.0))
    b.track(g.NET_AGG, F, g.W, (g.X_AGG[0], g.Y_AGG), (g.X_AGG[1], g.Y_AGG))
    _si_plane(b, IN1, g.PLANE)
    return b.snapshot()


class ArcEdge(SiLine):
    """U1.1 (0, 0) → F.Cu straight to (S, 0) → quarter arc of radius R about (S, R) to (S + R, R)
    → straight to U2.1 (S + R, R + S). The GND plane on In1.Cu (PLANE) covers y ≤ Y_EDGE only:
    its edge y = Y_EDGE crosses the arc, where the arc's centre-line is at angle π/3 from its
    start (R - R cos φ = Y_EDGE)."""
    S, R = 10.0, 10.0
    Y_EDGE = 5.0
    PLANE = (-5.0, -5.0, 30.0, 5.0)


def arc_edge_board() -> BoardSnapshot:
    g, b = ArcEdge, SyntheticBoard("si_arc_edge", si_stackup())
    s, r, h = g.S, g.R, g.R * math.sqrt(0.5)
    _ends(b, g.NET, (0.0, 0.0), (s + r, r + s))
    b.track(g.NET, F, g.W, (0.0, 0.0), (s, 0.0))
    b.arc(g.NET, F, g.W, (s, 0.0), (s + h, r - h), (s + r, r))
    b.track(g.NET, F, g.W, (s + r, r), (s + r, r + s))
    _si_plane(b, IN1, g.PLANE)
    return b.snapshot()


# ---------------------------------------------------------------------- SI discontinuities (SI task 1.6b)
# Reference events the boards above lack: a hole across the line in its reference plane (a closed
# slot crossed at its middle or off it, a notch open at the plane's edge, a cut through the whole
# plane), and planes of two nets meeting under the line with the capacitors that join them.

class Slot(SiLine):
    """The line of :class:`Microstrip` (U1.1 (X0, 0) → U2.1 (X1, 0), one straight F.Cu track) over
    a GND plane on In1.Cu (PLANE) with a rectangular hole across the line, x from X_SLOT[0] to
    X_SLOT[1] and y over one of these ranges (:func:`slot_board`): CLOSED, a slot of length 8
    crossed at its middle; OFFSET, the same length crossed 1 mm from its lower end; NOTCH, open
    at the plane's lower edge (y = PLANE[1]); SPLIT, across the whole plane (two pieces).
    STITCHES: GND through vias, one each side of the hole (``stitches=True``)."""
    X0, X1 = 0.0, 40.0
    X_SLOT = (19.75, 20.25)
    CLOSED = (-4.0, 4.0)
    OFFSET = (-1.0, 7.0)
    NOTCH = (-11.0, 4.0)
    SPLIT = (-11.0, 11.0)
    PLANE = (-5.0, -10.0, 45.0, 10.0)
    STITCHES = ((15.0, 3.0), (26.0, -2.0))


def slot_board(hole=Slot.CLOSED, stitches: bool = False) -> BoardSnapshot:
    g, b = Slot, SyntheticBoard("si_slot", si_stackup())
    _ends(b, g.NET, (g.X0, 0.0), (g.X1, 0.0))
    b.track(g.NET, F, g.W, (g.X0, 0.0), (g.X1, 0.0))
    b.zone(g.GND, IN1, box(*g.PLANE).difference(box(g.X_SLOT[0], hole[0], g.X_SLOT[1], hole[1])))
    if stitches:
        for x, y in g.STITCHES:
            b.typed_via(g.GND, x, y, g.LAYERS, "through", g.DRILL, g.VIA)
    return b.snapshot()


class SplitNets(SiLine):
    """U1.1 (X0, 0) → U2.1 (X1, 0): one straight F.Cu track over In1.Cu planes of two nets, GND
    for x <= GAP[0] and RAIL for x >= GAP[1] (PLANES): the line's reference changes nets across
    the gap. Capacitors join GND and RAIL: each has pad 1 (GND) CAP_PITCH/2 left of its centre
    and pad 2 (RAIL) CAP_PITCH/2 right of it, CAP_PAD square, on F.Cu (CAPS: reference, centre)."""
    X0, X1 = 0.0, 40.0
    RAIL = "+3V3"
    GAP = (19.5, 20.5)
    PLANES = ((-5.0, -5.0, 19.5, 5.0), (20.5, -5.0, 45.0, 5.0))
    CAPS = (("C1", (20.0, 3.0)), ("C2", (10.0, -4.0)))
    CAP_PITCH, CAP_PAD = 1.0, 0.5


def split_nets_board() -> BoardSnapshot:
    g, b = SplitNets, SyntheticBoard("si_split_nets", si_stackup())
    _ends(b, g.NET, (g.X0, 0.0), (g.X1, 0.0))
    b.track(g.NET, F, g.W, (g.X0, 0.0), (g.X1, 0.0))
    b.zone(g.GND, IN1, box(*g.PLANES[0]))
    b.zone(g.RAIL, IN1, box(*g.PLANES[1]))
    for ref, (x, y) in g.CAPS:
        for pin, net, dx in (("1", g.GND, -g.CAP_PITCH / 2), ("2", g.RAIL, g.CAP_PITCH / 2)):
            b.square_pad(ref, pin, net, x + dx, y, g.CAP_PAD, value="100n",
                         lib_id="Capacitor_SMD:C_0402_1005Metric")
    return b.snapshot()


# ---------------------------------------------------------------------- SI coupled lines (0.7.0)
# Several nets on one board, for the coupled groups: every net a chain of straight or arc pieces from
# its own driver pad to its own receiver pad.

def lines_board(name: str, lines, *, plane=(-5.0, -15.0, 65.0, 15.0), planes=(IN1,), width=None,
                extra=None) -> BoardSnapshot:
    """Nets on :func:`si_stackup` with GND planes on ``planes`` over ``plane`` (x0, y0, x1, y1).
    ``lines``: net -> its runs in path order, each (layer, points): straight pieces through the points, a
    point (start, mid, end) an arc; the next run starts where the last ends, on another layer, through a
    through via (the planes have its clearance hole). Net k (from 1) goes from pad Dk.1 to pad Rk.1.
    ``width``: net -> track width (default :attr:`SiLine.W` outside, :attr:`SiLine.W_INNER` inside).
    ``extra(b)`` adds more copper to the :class:`SyntheticBoard`."""
    b, holes = SyntheticBoard(name, si_stackup()), []
    for k, (net, runs) in enumerate(lines.items(), start=1):
        last = None
        for layer, points in runs:
            w = (width or {}).get(net, SiLine.W if layer in (F, B) else SiLine.W_INNER)
            at = points[0]
            if last is None:
                b.square_pad(f"D{k}", "1", net, *at, SiLine.PAD, layers=(layer,), value="DRIVER")
            else:
                b.typed_via(net, *at, SiLine.LAYERS, "through", SiLine.DRILL, SiLine.VIA)
                holes.append(at)
            for p in points[1:]:
                if isinstance(p[0], tuple):
                    b.arc(net, layer, w, *p)
                    at = p[2]
                else:
                    b.track(net, layer, w, at, p)
                    at = p
            last = (layer, at)
        b.square_pad(f"R{k}", "1", net, *last[1], SiLine.PAD, layers=(last[0],), value="RECEIVER")
    for layer in planes:
        _si_plane(b, layer, plane, holes=holes)
    if extra is not None:
        extra(b)
    return b.snapshot()


class ParallelLines(SiLine):
    """Two F.Cu lines of 60 mm over a GND plane on In1.Cu: A straight along y = 0 from x = 0 to X1; B comes
    down at x = X_B[0], runs beside A at y = PITCH (copper edges PITCH - W apart) and leaves at x = X_B[1]:
    40 mm side by side."""
    NETS = ("A", "B")
    X1, X_B, PITCH, AWAY = 60.0, (10.0, 50.0), 0.7, 10.7


def parallel_lines_board() -> BoardSnapshot:
    g = ParallelLines
    (x0, x1), y = g.X_B, g.PITCH
    return lines_board("si_parallel_lines", {
        "A": [(F, ((0.0, 0.0), (g.X1, 0.0)))],
        "B": [(F, ((x0, g.AWAY), (x0, y), (x1, y), (x1, g.AWAY)))]})
