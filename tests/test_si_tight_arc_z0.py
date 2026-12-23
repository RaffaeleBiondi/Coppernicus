"""The Z0 of a tight arc: its cut stops at the arc's centre, and the solve takes that edge as a 0 V wall.
Where the walls take more of the line's charge than the coupled sections allow
(``coupling_error.BOX_SHARE_LIMIT``), the value stays and its error is no bound: with a limit the section is
not judged. Synthetic boards only."""

from __future__ import annotations

import json
import math

import pytest
from test_si_group import channel, confirmed

from coppernicus.engine import synthetic as SY
from coppernicus.engine.si import extract as X
from coppernicus.engine.si.coupling_error import BOX_SHARE_LIMIT
from coppernicus.project import Project
from coppernicus.service import si as S
from coppernicus.service import si_crosstalk as XT

PLANE = (-10.0, -10.0, 30.0, 30.0)
WIDTH = 0.13
LEVELS = {"quick": {"quick": True}, "full": {}, "target": {"target_pct": 5.0, "t_r_s": 1e-10}}


@pytest.fixture(scope="module", autouse=True)
def _own_cache(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))
        mp.setattr(SY.SiLine, "PAD", 0.2)
        yield


def corner(r, deg=90.0):
    """Right along y = 0, an arc of radius ``r`` up over ``deg`` degrees, and straight on."""
    def at(a):
        return 10.0 + r * math.sin(a), r - r * math.cos(a)
    t = math.radians(deg)
    x, y = at(t)
    return ((0.0, 0.0), (10.0, 0.0), ((10.0, 0.0), at(t / 2), (x, y)),
            (x + 10.0 * math.cos(t), y + 10.0 * math.sin(t)))


def extract(folder, points, limits, level="quick", width=WIDTH, **kw):
    """(the channel's document, its sections)."""
    SY.save_snapshot(SY.lines_board("arc", {"VIC": [(SY.F, points)]}, plane=PLANE, width={"VIC": width}),
                     folder / "board.kipi.json")
    cfg = dict(confirmed(channel(1, "VIC")), limits=limits)
    path = folder / "p.coppernicus.yml"
    Project.from_dict({"board": "board.kipi.json", "si": {"channels": [cfg]}}, path).save(path)
    d = S.si_extract(path, workers=1, out_dir=folder / "out", **LEVELS[level], **kw)["channels"][0]
    return d, [s for leg in d["legs"] for s in leg["segments"]]


def split(sections, r, deg=90.0):
    """(the sections over the arc, the others)."""
    on = [s for s in sections if abs((s["end_mm"] - s["start_mm"]) - r * math.radians(deg)) < 1e-3]
    return on, [s for s in sections if s not in on]


@pytest.mark.parametrize("limits", [{"z0_min_ohm": 70.0}, {"z0_max_ohm": 85.0}])
@pytest.mark.parametrize("level, r", [("quick", 0.15), ("quick", 0.3), ("target", 0.15), ("target", 0.3),
                                      ("full", 0.3)])
def test_a_tight_arc_is_not_judged(tmp_path, level, r, limits):
    d, sections = extract(tmp_path, corner(r), limits, level)
    (arc,), rest = split(sections, r)
    assert arc["verdict"] == "not_judged" and not arc["estimate_reliable"]
    assert "stops at the arc's centre" in arc["verdict_reason"]
    assert arc["z_ohm"] < 74.0                                   # the value stays, as solved
    assert rest and {s["verdict"] for s in rest} == {"pass"} and d["verdict"] == "not_judged"


def test_a_narrow_track_in_a_tight_arc_cannot_pass_a_maximum(tmp_path):
    """Straight, this track is above the limit. In the arc the cut's edge pulls its Z0 below it."""
    _, sections = extract(tmp_path, corner(0.15), {"z0_max_ohm": 87.0}, width=0.08)
    (arc,), rest = split(sections, 0.15)
    assert arc["z_ohm"] * (1 + arc["estimate_pct"] / 100) < 87.0 < min(s["z_ohm"] for s in rest)
    assert arc["verdict"] == "not_judged"


@pytest.mark.parametrize("points", [corner(1.0), ((0.0, 0.0), (22.0, 0.0))])
def test_a_wide_arc_and_a_straight_are_as_before(tmp_path, monkeypatch, points):
    """The same numbers and verdicts with the rule and without it."""
    keep = ("start_mm", "end_mm", "z_ohm", "delay_s_per_m", "estimate_pct", "estimate_reliable", "verdict",
            "verdict_reason", "blocking")
    got = []
    for k, limit in enumerate((BOX_SHARE_LIMIT, math.inf)):
        monkeypatch.setattr(X, "BOX_SHARE_LIMIT", limit)
        folder = tmp_path / str(k)
        folder.mkdir()
        got.append([{n: s[n] for n in keep} for s in extract(folder, points, {"z0_min_ohm": 70.0})[1]])
    assert got[0] == got[1] and {s["verdict"] for s in got[0]} == {"pass"}


def test_a_short_arc_is_listed_only_where_nothing_blocks_it(tmp_path, monkeypatch):
    """An arc under the short-stretch length: not judged where the walls block it, listed as before else."""
    seen = []
    for k, limit in enumerate((BOX_SHARE_LIMIT, math.inf)):
        monkeypatch.setattr(X, "BOX_SHARE_LIMIT", limit)
        folder = tmp_path / str(k)
        folder.mkdir()
        d, sections = extract(folder, corner(0.15, deg=30.0), {"z0_min_ohm": 70.0})
        (arc,), rest = split(sections, 0.15, deg=30.0)
        assert arc["end_mm"] - arc["start_mm"] < 0.1 and {s["verdict"] for s in rest} == {"pass"}
        seen.append((arc["verdict"], d["verdict"]))
    assert seen == [("not_judged", "not_judged"), ("short", "pass")]


def test_an_entry_stored_without_the_walls_share_is_solved_again_only_for_a_one_sided_cut(tmp_path):
    """The cache keys are those of 0.6. An older entry does not say what the walls take: for a cut that stops
    short on one side it is not enough, for any other it is used as it is."""
    full = extract(tmp_path, corner(0.3), {"z0_min_ohm": 70.0})[1]
    cache = X.default_cache()
    changed = 0
    for file in cache.directory.rglob("*.json"):
        doc = json.loads(file.read_text())
        changed += doc["data"].pop("box_share", None) is not None
        file.write_text(json.dumps(doc))
    cache.clear_memory()
    assert changed
    again = tmp_path / "again"
    again.mkdir()
    d, sections = extract(again, corner(0.3), {"z0_min_ohm": 70.0})
    assert [(s["z_ohm"], s["verdict"]) for s in sections] == [(s["z_ohm"], s["verdict"]) for s in full]
    (arc,), rest = split(sections, 0.3)
    assert not arc["from_cache"] and all(s["from_cache"] for s in rest)


# ---- a plane so deep that the arc's own cut has no reference --------------------------------------------

DEEP = [(SY.B, 0.3, 0.3), (SY.B, 0.4, 0.3), (SY.IN2, 0.3, 0.2)]                # plane's layer, radius, width
WHOLE = (-25.0, -25.0, 60.0, 60.0)


def deep_line(folder, layer, r, width, plane=WHOLE, limits=None, solve=False, points=None, **level):
    """The line of ``corner(r)`` over ``plane`` on ``layer`` alone, extracted or solved."""
    SY.save_snapshot(SY.lines_board("deep", {"VIC": [(SY.F, points or corner(r))]}, planes=(),
                                    width={"VIC": width}, extra=lambda b: SY._si_plane(b, layer, plane)),
                     folder / "board.kipi.json")
    cfg = dict(confirmed(channel(1, "VIC")), **({"limits": limits} if limits else {}))
    path = folder / "p.coppernicus.yml"
    Project.from_dict({"board": "board.kipi.json", "si": {"channels": [cfg]}}, path).save(path)
    run = S.solve_si if solve else S.si_extract
    return run(path, workers=1, out_dir=folder / "out", **(level or {"quick": True}))["channels"][0]


def segments(d):
    return [s for leg in d["legs"] for s in leg["segments"]]


@pytest.mark.parametrize("limits", [{"z0_min_ohm": 20.0}, {"z0_max_ohm": 300.0}])
@pytest.mark.parametrize("layer, r, width, level", [
    *((*x, "quick") for x in DEEP), (*DEEP[0], "target"), (*DEEP[0], "full")])
def test_an_arc_that_hides_a_deep_plane_is_taken_as_straight(tmp_path, layer, r, width, level, limits):
    d = deep_line(tmp_path, layer, r, width, limits=limits, **LEVELS[level])
    (arc,), rest = split(segments(d), r)
    assert arc["verdict"] == "not_judged" and not arc["estimate_reliable"] and not arc["no_reference"]
    assert X.AS_STRAIGHT in arc["verdict_reason"] and X.NEAR_ARC_CENTRE not in arc["verdict_reason"]
    assert arc["z_ohm"] == pytest.approx(rest[0]["z_ohm"], rel=0.02)
    assert rest and {s["verdict"] for s in rest} == {"pass"} and d["verdict"] == "not_judged"
    assert not any("no reference for" in w for w in d["warnings"])


def test_such_a_line_is_solved(tmp_path):
    d = deep_line(tmp_path, *DEEP[0], solve=True, quick=True)
    assert X.AS_STRAIGHT in json.dumps(d, default=str, ensure_ascii=False)


#: No plane but far away; one that ends past the arc's centre, less than one height from the line; one that
#: ends before the arc.
BARE = {"none": (40.0, 40.0, 60.0, 60.0), "edge": (-25.0, -25.0, 60.0, 0.5),
        "before": (-25.0, -25.0, 9.0, 60.0)}


@pytest.mark.parametrize("plane", BARE)
@pytest.mark.parametrize("level", ["quick", "target"])
def test_an_arc_without_a_whole_plane_is_still_refused(tmp_path, monkeypatch, plane, level):
    """With the same text as without the rule."""
    said = []
    for k in range(2):
        folder = tmp_path / str(k)
        folder.mkdir()
        with pytest.raises(S.ServiceError) as e:
            deep_line(folder, *DEEP[0], plane=BARE[plane], solve=True,
                      **({"quick": True} if level == "quick" else {"target_pct": 5.0}))
        said.append(str(e.value).replace(str(folder), ""))
        monkeypatch.setattr(X, "_straighten", lambda *a: None)
    assert said[0] == said[1] and "no reference" in said[0]


def test_in_a_group_such_an_arc_holds_a_pass_back(tmp_path):
    """The victim inside the bend, 0.7 mm from the aggressor, its noise far below the limit."""
    layer, r, width = DEEP[0]
    outer = ((0.0, -0.7), (10.0, -0.7), ((10.0, -0.7), (10.0 + math.sin(math.pi / 4), 0.3 - math.cos(
        math.pi / 4)), (11.0, r)), (11.0, r + 10.0))
    lines = {"VIC": [(SY.F, corner(r))], "AGG": [(SY.F, outer)]}
    SY.save_snapshot(SY.lines_board("deep", lines, planes=(), width=dict.fromkeys(lines, width),
                                    extra=lambda b: SY._si_plane(b, layer, WHOLE)),
                     tmp_path / "board.kipi.json")
    cfgs = [confirmed({k: v for k, v in channel(i, n).items() if k != "stimulus"})
            for i, n in enumerate(lines, 1)]
    for c in cfgs:
        for x in c["receivers"]:
            x["thresholds"] = {"vinl_v": 0.9, "vinh_v": 0.95}
    group = {"name": "G", "victim": "VIC", "aggressors": [{"channel": "AGG", "direction": "rise"}]}
    path = tmp_path / "p.coppernicus.yml"
    Project.from_dict({"board": "board.kipi.json", "si": {"channels": cfgs, "crosstalk": [group]}},
                      path).save(path)
    g = XT.solve_crosstalk(path, quick=True, workers=1, out_dir=tmp_path / "out")["groups"][0]
    assert g["verdict"] == "not_judged"
    assert any("0.4712 mm" in x and "no reference but the walls of the box" in x for x in g["doubts"])


def test_a_line_without_such_an_arc_never_gets_there(tmp_path, monkeypatch):
    monkeypatch.setattr(X, "_as_straight", None)
    for k, points in enumerate((corner(1.0), corner(0.15), ((0.0, 0.0), (22.0, 0.0)))):
        folder = tmp_path / str(k)
        folder.mkdir()
        assert extract(folder, points, {"z0_min_ohm": 20.0})[1]


def test_the_straight_tracks_cut():
    ref, sig = X.CutCopper("reference", "GND", "B.Cu", -6.0, 0.3, -1.0, -0.9), \
        X.CutCopper("signal", "VIC", "F.Cu", -0.1, 0.1, 0.0, 0.035)
    left = X.CutCopper("neighbour", "N", "F.Cu", -1.0, -0.8, 0.0, 0.035)
    gone = X.CutCopper("neighbour", "M", "F.Cu", 0.2, 0.3, 0.0, 0.035)
    cut = X.Cut(sig, (ref, left, gone), (), (-6.0, 0.3))
    got = X._as_straight(cut)
    assert got.window_mm == (-6.0, 6.0) and got.key == X._as_straight(cut.mirror()).key
    assert sorted((c.net, c.u0_mm, c.u1_mm) for c in got.copper) == [
        ("GND", -6.0, 6.0), ("N", -1.0, -0.8)]                           # a neighbour counts once
