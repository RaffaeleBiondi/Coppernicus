"""A line over the clearance hole of one via (``engine.si.via_holes``): in no coupled section there, its noise
in the estimate, no reference taken through the hole. A slot, a plane's end and holes grown together keep
their rule. Synthetic boards only."""

from __future__ import annotations

import math

import pytest
from shapely.geometry import Point, box
from test_si_group import confirmed

from coppernicus.engine import synthetic as SY
from coppernicus.engine.si import crosstalk as K
from coppernicus.engine.si import extract as X
from coppernicus.engine.si.coupled import coupled_geometry, line_heights, section_matrices
from coppernicus.engine.si.sections import PathCutter
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.si.via_holes import via_holes
from coppernicus.engine.synthetic import IN1, IN2, B, F
from coppernicus.project import Project
from coppernicus.service import ServiceError, Session
from coppernicus.service import si as S
from coppernicus.service import si_crosstalk as XT
from coppernicus.service import si_pair as SP

PLANE = box(-5.0, -10.0, 65.0, 10.0)
LINES = {"VIC": [(F, ((0.0, 0.0), (60.0, 0.0)))], "AGG": [(F, ((0.0, 0.7), (60.0, 0.7)))]}
QUICK = X.ExtractorSettings(quick=True)
DRIVE = K.Drive(1.0, 1.25e-10, "test", False)


@pytest.fixture(scope="module", autouse=True)
def _own_cache(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))
        mp.setattr(SY.SiLine, "PAD", SY.SiLine.W)               # small pads: a line's end is an end
        yield


def round_(x, y, r):
    return Point(x, y).buffer(r, quad_segs=32)


def copper(holes=(), vias=(), power=None, strip=None):
    """GND on In1.Cu without ``holes``, ``vias`` (net, x, y), PWR on In2.Cu (``power``: its shape) and on
    In1.Cu (``strip``)."""
    def extra(b):
        gnd = PLANE
        for h in holes:
            gnd = gnd.difference(h)
        b.zone("GND", IN1, gnd)
        for net, x, y in vias:
            b.via(net, x, y, layers=(F, IN1, IN2, B))
        if power is not None:
            b.zone("PWR", IN2, power)
        if strip is not None:
            b.zone("PWR", IN1, strip)
    return extra


#: The hole of V's via (30, -0.7) reaches 0.15 mm past the victim's middle: 0.96 mm of it see what is below.
HOLE = round_(30.0, -0.7, 0.85)
OTHER_VIA = {"holes": [HOLE], "vias": [("V", 30.0, -0.7)]}
OWN_VIA = {"holes": [round_(30.0, 0.0, 0.5)], "vias": [("VIC", 30.0, 0.0)]}
GROWN = {"holes": [round_(29.6, -0.7, 0.85), round_(30.4, -0.7, 0.85)],
         "vias": [("V", 29.6, -0.7), ("W", 30.4, -0.7)]}
SLOT = {"holes": [box(29.2, -2.0, 30.8, 2.0)]}


def board(kw, lines=LINES, planes=()):
    return SY.lines_board("si_holes", lines, planes=planes, extra=None if kw is None else copper(**kw))


def cutter(snap, net, k):
    g = net_graph(snap, net)
    ends = (g.pad_nodes(*pin)[0].id for pin in ((f"D{k}", "1"), (f"R{k}", "1")))
    return PathCutter(snap, g, g.path(*ends), ("GND",), SY.si_materials())


def rims(snap, net="VIC", k=1):
    return cutter(snap, net, k).via_rims


# ---------------------------------------------------------------------- which stretch it is

@pytest.mark.parametrize("below", [None, "PWR"])
def test_the_hole_of_any_one_via_is_told_apart(below):
    power = PLANE.difference(round_(30.0, -0.7, 0.45)) if below else None
    (rim,) = rims(board({**OTHER_VIA, "power": power}))
    assert (rim.net, rim.layer, rim.bare) == ("V", "In1.Cu", True)
    assert rim.start_mm == pytest.approx(60.0 - rim.end_mm, abs=1e-6)
    assert 0.96 < rim.end_mm - rim.start_mm <= 1.7 + 1e-6              # the line's full face, inside the hole
    over = [h for h in line_heights(cutter(board({**OTHER_VIA, "power": power}), "VIC", 1)) if h.bare_rim]
    assert (over[0].start_mm, over[-1].end_mm) == pytest.approx((rim.start_mm, rim.end_mm))
    assert any(h.found for h in over) is (below == "PWR")           # PWR, further away


def test_the_lines_own_via_has_a_stretch_on_each_side():
    a, b = rims(board(OWN_VIA))
    assert (a.net, b.net) == ("VIC", "VIC")
    assert (a.start_mm, a.end_mm, b.start_mm, b.end_mm) == pytest.approx((29.5, 29.7, 30.3, 30.5), abs=1e-3)


@pytest.mark.parametrize("kw", [
    GROWN, SLOT, {"holes": [HOLE]},                                             # no via in it
    {"holes": [HOLE.union(box(29.8, -3.0, 30.2, 3.0))], "vias": [("V", 30.0, -0.7)]},    # a slot through it
    {"holes": [box(29.5, -10.0, 70.0, 10.0)], "vias": [("V", 30.0, -0.7)]},                  # the plane's end
], ids=["grown_together", "slot", "no_via", "slot_and_via", "plane_end"])
def test_what_is_not_one_vias_hole_keeps_its_rule(kw):
    snap = board(kw)
    assert rims(snap) == ()
    assert any(not h.found for h in line_heights(cutter(snap, "VIC", 1)))


def test_a_track_in_the_hole_is_no_clearance_hole():
    snap = board({**OTHER_VIA})
    assert len(via_holes(snap).at(IN1, ["GND"], Point(30.0, 0.0), 1.0)) == 1
    more = board({**OTHER_VIA})
    more.tracks.append(type(more.tracks[0])("W", IN1, 0.1, (29.6, -0.2), (30.4, -0.2)))
    assert via_holes(more).at(IN1, ["GND"], Point(30.0, 0.0), 1.0) == []


def test_a_plane_filled_with_a_slit_to_the_hole_is_read_as_its_shape():
    """KiCad joins a hole to the outline by a slit of no width."""
    b = SY.SyntheticBoard("slit", SY.si_stackup())
    b.via("V", 0.0, 0.0, layers=(F, IN1, IN2, B))
    b.zone("GND", IN1, box(-5.0, -5.0, 5.0, 5.0))
    ring = [(0.6 * math.cos(-t), 0.6 * math.sin(-t)) for t in (2 * math.pi * k / 32 for k in range(33))]
    poly = b.zones[0].filled[IN1][0]
    poly.outline = [(5.0, 0.0), (5.0, 5.0), (-5.0, 5.0), (-5.0, -5.0), (5.0, -5.0), (5.0, 0.0), *ring]
    snap = b.snapshot()
    (hole,) = via_holes(snap).at(IN1, ["GND"], Point(0.0, 0.0), 1.0)
    assert hole.net == "V" and hole.extent_mm == pytest.approx(1.2, abs=1e-2)


# ---------------------------------------------------------------------- the coupled sections and the noise

def solved(kw, lines=LINES, planes=()):
    """(the sections' matrices, the ranking, the noise outside the sections, inside) of VIC and AGG."""
    snap = board(kw, lines, planes)
    vic, agg = cutter(snap, "VIC", 1), cutter(snap, "AGG", 2)
    cache = X.default_cache()
    g = coupled_geometry({"VIC": [vic], "AGG": [agg]})
    r = K.rank_aggressors([vic], DRIVE, channels={"AGG": "AGG"}, drives={"AGG": DRIVE}, other_nets=DRIVE,
                          settings=QUICK, cache=cache)
    out = K.outside_sections(r, {"AGG": K.coupled_lengths(g).get("AGG", ())})
    return g, section_matrices(g.sections, QUICK, cache=cache), r, out


def test_a_vias_hole_leaves_the_section_and_its_noise_is_in_the_estimate():
    """The section around it is reliable, and the two parts of the noise are not below those of the same lines
    with no hole."""
    _, (plain,), r0, whole = solved({})
    g, matrices, r, out = solved(OTHER_VIA)
    (rim,) = rims(board(OTHER_VIA))
    assert [m.error_reliable for m in (plain, *matrices)] == [True] * 3 and g.issues == ()
    a, b = (s.spans[0] for s in g.sections)
    assert (a.end_mm, b.start_mm) == pytest.approx((rim.start_mm, rim.end_mm))
    assert r.unsure == "" and all(x.error_reliable for x in r.items)
    assert {"AGG", "V"} <= {x.net for x in r.items}
    assert out.open_end_v > whole.open_end_v > 0.0
    assert out.open_end_v + out.inside_v >= whole.open_end_v + whole.inside_v
    assert any("clearance hole of a via (of V)" in t for t in g.assumptions)
    assert any("clearance hole of a via (of V)" in t for t in r.assumptions)


def test_the_line_up_to_its_own_via_is_reliable_again():
    """29.3 mm of line ending at its via to B.Cu, the neighbour beside it all the way."""
    lines = {"VIC": [(F, ((0.0, 0.0), (30.0, 0.0))), (B, ((30.0, 0.0), (60.0, 0.0)))], "AGG": LINES["AGG"]}
    g, (m,), r, out = solved(None, lines, (IN1, IN2))
    (s,) = g.sections
    assert s.length_mm == pytest.approx(29.325, abs=1e-3) and m.error_reliable is True
    assert r.unsure == "" and out.open_end_v > 0.0


@pytest.mark.parametrize("kw", [GROWN, SLOT], ids=["grown_together", "slot"])
def test_a_slot_of_the_same_length_still_blocks(kw):
    g, matrices, r, _ = solved(kw)
    assert any(m.error_reliable is not True for m in matrices)
    assert any("faces no plane" in t for t in g.issues) and "faces no plane" in r.unsure


def test_a_via_that_the_ranking_does_not_hold_blocks(monkeypatch):
    monkeypatch.setattr(K, "_via_counted", lambda *a: False)
    *_, r, _ = solved(OTHER_VIA)
    assert "faces no plane" in r.unsure


def test_the_via_must_be_in_the_cuts_of_its_hole():
    snap = board(OTHER_VIA)
    vic = cutter(snap, "VIC", 1)
    (rim,) = vic.via_rims
    here = K.Stretch(rim.start_mm - 1.0, rim.end_mm + 1.0, 0.0, 0.0, 1.0)
    away = here._replace(end_mm=rim.start_mm - 0.5)

    def span(leg, s, barrel=False):
        return K._Span(leg, "F.Cu", 0.1, (s,), (s,), (True,), barrel)
    for spans, counted in (({}, False), ({"V": [span(0, here)]}, True), ({"V": [span(0, away)]}, False),
                           ({"V": [span(1, here)]}, False), ({"V": [span(0, here, True)]}, False)):
        assert K._via_counted(rim, 0, {"VIC"}, vic, spans) is counted
    assert K._via_counted(rim._replace(net="VIC"), 0, {"VIC"}, vic, {})
    assert K._via_counted(rim._replace(net="GND"), 0, {"VIC"}, vic, {})


# ---------------------------------------------------------------------- the services

def channel(k, net):
    return confirmed({
        "name": net, "reference_nets": ["GND"], "stimulus": {"kind": "step", "stop_s": 1.5e-9},
        "driver": {"pin": f"D{k}.1", "confirmed": True,
                   "simple": {"r_out_ohm": 50.0, "v_high_v": 1.0, "edge_10_90_s": 3e-10}},
        "receivers": [{"pin": f"R{k}.1", "confirmed": True, "simple": {"c_in_f": 0.0},
                       "thresholds": {"vinl_v": 0.3, "vinh_v": 0.7}}]})


def project(folder, kw):
    SY.save_snapshot(board(kw), folder / "board.kipi.json")
    path = folder / "p.coppernicus.yml"
    other = {"swing_v": 1.0, "edge_10_90_s": 3e-10, "confirmed": True}
    Project.from_dict({"board": "board.kipi.json", "si": {
        "channels": [channel(k, n) for k, n in enumerate(LINES, 1)],
        "crosstalk": [{"name": "G", "victim": "VIC", "aggressors": "auto", "other_nets": other,
                       "quiet_nets": ["PWR"], "limits": {"noise_peak_v": 0.9}}],
        "pairs": [{"name": "D", "p": "VIC", "n": "AGG", "confirmed": True}]}}, path).save(path)
    return path


POWER = {"power": PLANE.difference(round_(30.0, -0.7, 0.45))}
SEEN = {"other_via": ({**OTHER_VIA, **POWER}, "1 place(s)"),
        "own_via": ({**OWN_VIA, "power": PLANE.difference(round_(30.0, 0.0, 0.35))}, "2 place(s)")}
STOPS = {"grown_together": {**GROWN, "power": PLANE.difference(round_(30.0, -0.7, 0.6))},
         "strip": {"holes": [box(29.5, -10.0, 30.5, 10.0)], "strip": box(29.6, -10.0, 30.4, 10.0)}}
RUNS = {"extract": lambda p: S.si_extract(p, ["VIC"], super_quick=True, workers=1, out_dir=p.parent / "out"),
        "crosstalk": lambda p: XT.solve_crosstalk(p, quick=True, workers=1, out_dir=p.parent / "out"),
        "pair": lambda p: SP.solve_pair(p, extract_only=True, quick=True, workers=1,
                                        out_dir=p.parent / "out")}


def _texts(doc):
    """Every text of a document."""
    if isinstance(doc, str):
        return [doc]
    values = doc.values() if isinstance(doc, dict) else doc if isinstance(doc, (list, tuple)) else ()
    return [t for v in values for t in _texts(v)]


@pytest.mark.parametrize("run", RUNS)
@pytest.mark.parametrize("case", SEEN)
def test_copper_seen_through_a_vias_hole_does_not_stop_a_run(tmp_path, case, run):
    kw, places = SEEN[case]
    path = project(tmp_path, kw)
    doc = RUNS[run](path)
    said = {t for t in _texts(doc) if "see PWR on In2.Cu through it" in t}
    assert said and all(places in t for t in said)
    _, _, _, _, plans, blocked, _ = S.load_channels(path, ["VIC"], Session())
    assert blocked == [] and all("PWR" not in str(p.references) for p in plans)
    assert sum("through it" in w for w in plans[0].warnings) == 1                    # one per channel
    if run == "crosstalk":
        (g,) = doc["groups"]
        assert g["doubts"] == [] and g["verdict"] == "pass" and g["noise"]["pads_vias_v"] > 0.0


@pytest.mark.parametrize("run", RUNS)
@pytest.mark.parametrize("case", STOPS)
def test_copper_faced_anywhere_else_stops_the_run_as_before(tmp_path, case, run):
    path = project(tmp_path, STOPS[case])
    try:
        texts = _texts(RUNS[run](path))
    except ServiceError as e:
        texts = [str(e)]
    assert any("net PWR on" in t and "not a reference net of the channel" in t for t in texts)


def test_a_place_through_a_hole_does_not_excuse_another(tmp_path):
    kw = {**OTHER_VIA, **POWER, "holes": [HOLE, box(39.5, -1.0, 40.5, 1.0)]}
    with pytest.raises(ServiceError, match="net PWR on In2.Cu is not a reference net"):
        S.load_channels(project(tmp_path, kw), ["VIC"], Session())
