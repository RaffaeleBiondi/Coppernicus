"""Zone fills of one net that meet only along an edge (KiCad's same-net priority knockout cuts the
lower-priority fill along the higher one's): KiCad takes them as one copper, but their edges
match only to within a fraction of a nanometre, so the union of their copper keeps gaps narrower
than the 1 nm grid on which the mesher nodes the geometry. On that grid a gap open at one end
stays a cut in the copper, and a closed one (a hole ring) can collapse under its own hole seed,
which then empties the whole zone around it: the copper that is left is only what the pads'
outlines enclose. Board.open joins such fills, closing the gaps narrower than the grid, and
says so in the board's warnings; anything else stays exactly as the board file has it.
Synthetic data only."""

import pickle
from pathlib import Path

import pytest
from shapely.geometry import Polygon, box

from coppernicus.engine import Board, EngineError, meshing, solve_rail, zone_seams
from coppernicus.engine.meshing import session
from coppernicus.engine.synthetic import B, F, SyntheticBoard, save_snapshot, two_layer_stackup
from coppernicus.engine.tree import solve_project_tree
from coppernicus.project import Load, Project, Rail, Source

ROOT = Path(__file__).resolve().parents[1]
NET = "+V"
# Two fills of a 20 x 10 mm area meet along the slanted line x = 10 + y/10. Every coordinate is on
# the 1 nm grid, as a board file writes it. The left fill's edge is the line itself; the right
# fill's edge has more vertices on it, each the line's point rounded to the grid on the side named
# (0.5 nm off the line), as a knockout's intersections are rounded: where its edge is right of the
# line a gap narrower than a nanometre opens between the two fills.
LEFT = [(0, 0), (10, 0), (11, 10), (0, 10)]
RIGHT = {
    # a gap from the top edge (1 nm wide there) down to where the edges cross near y = 5
    "slit": [(10, 0), (20, 0), (20, 10), (11.000001, 10), (10.600001, 6.000005), (10.4, 4.000005)],
    # a gap closed at both ends, from y ~1.5 to ~8.5: a hole ring
    "sliver": [(10, 0), (20, 0), (20, 10), (11, 10), (10.9, 9.000005), (10.700001, 7.000005),
               (10.300001, 3.000005), (10.1, 1.000005)],
    # the very same edge
    "exact": [(10, 0), (20, 0), (20, 10), (11, 10)],
    # 1 um apart: two coppers, in KiCad as here
    "apart": [(10.001, 0), (20, 0), (20, 10), (11.001, 10)],
}


def _snapshot(kind: str, right_net: str = NET, ground: bool = False):
    """Two zones of ``NET`` on F.Cu (one zone for "one"), a 1 mm pad at each end; with ``ground``
    a GND track below them, from J1.2 to U1.2."""
    b = SyntheticBoard("seam", two_layer_stackup())
    if ground:
        b.square_pad("J1", "2", "GND", 1.0, 12.0, 1.0)
        b.square_pad("U1", "2", "GND", 19.0, 12.0, 1.0)
        b.track("GND", F, 1.0, (1.0, 12.0), (19.0, 12.0))
    if kind == "one":
        b.zone(NET, F, box(0, 0, 20, 10))
    else:
        b.zone(NET, F, Polygon(LEFT))
        b.zone(right_net, F, Polygon(RIGHT[kind]))
    b.square_pad("J1", "1", NET, 1.0, 5.0, 1.0)
    b.square_pad("U1", "1", NET, 19.0, 5.0, 1.0)
    return b.snapshot()


def _open(tmp_path, kind: str) -> Board:
    path = tmp_path / f"{kind}.kipi.json.gz"
    save_snapshot(_snapshot(kind), path)
    return Board.open(path)


def _drop_v(board: Board, mesher: str) -> float:
    with session.using(mesher):
        return solve_rail(board, Rail(NET, [Source("J1", 1.0)], [Load("U1", 1.0)])).max_drop


def _joined(warnings) -> list:
    return [w for w in warnings if "meet only along an edge" in w]


@pytest.fixture(params=["triangle", "rust"])
def mesher(request):
    if request.param not in meshing.available():
        pytest.skip(f"mesher {request.param!r} not available here")
    return request.param


@pytest.fixture
def one_zone_drop_v(tmp_path, mesher):
    return _drop_v(_open(tmp_path, "one"), mesher)


def test_a_closed_gap_no_longer_empties_the_zone(tmp_path, mesher, one_zone_drop_v):
    # Before: the hole seed of the collapsed gap emptied both fills but the pads ("no copper
    # path to the source").
    assert _drop_v(_open(tmp_path, "sliver"), mesher) == pytest.approx(one_zone_drop_v, rel=1e-6)


def test_a_gap_open_at_one_end_no_longer_cuts_the_copper(tmp_path, mesher, one_zone_drop_v):
    # Before: the current went round the end of a 5 mm cut, about 19 % more drop.
    assert _drop_v(_open(tmp_path, "slit"), mesher) == pytest.approx(one_zone_drop_v, rel=1e-6)


def test_the_join_is_said_once_in_the_boards_warnings(tmp_path):
    said = _joined(_open(tmp_path, "sliver").warnings)
    assert len(said) == 1
    assert said[0].startswith(f"{NET} on F.Cu: 2 zone fills meet only along an edge")
    assert "1 nm" in said[0] and "one copper" in said[0]


@pytest.mark.parametrize("kind", ["slit", "sliver"])
def test_the_joined_copper_is_the_two_fills(kind):
    snap = _snapshot(kind)
    zone_seams.join_touching_fills(snap)
    filled = [z for z in snap.zones if z.filled.get(F)]
    assert len(filled) == 1                                   # the larger zone holds the join
    (poly,) = filled[0].filled[F]
    assert not poly.holes
    # The whole area, its outline moved by no more than the grid.
    assert Polygon(poly.outline).symmetric_difference(box(0, 0, 20, 10)).area <= 60 * 1e-6


@pytest.mark.parametrize("kind", ["exact", "apart"])
def test_fills_that_meet_cleanly_or_stay_apart_are_left_as_they_are(kind):
    snap = _snapshot(kind)
    before = pickle.dumps(snap.zones)
    assert zone_seams.join_touching_fills(snap) == []
    assert pickle.dumps(snap.zones) == before


def test_fills_of_different_nets_are_never_joined():
    snap = _snapshot("sliver", right_net="GND")
    before = pickle.dumps(snap.zones)
    assert zone_seams.join_touching_fills(snap) == []
    assert pickle.dumps(snap.zones) == before


def test_a_fill_on_another_layer_is_not_joined():
    b = SyntheticBoard("layers", two_layer_stackup())
    b.zone(NET, F, Polygon(LEFT))
    b.zone(NET, B, Polygon(RIGHT["sliver"]))
    snap = b.snapshot()
    before = pickle.dumps(snap.zones)
    assert zone_seams.join_touching_fills(snap) == []
    assert pickle.dumps(snap.zones) == before


# Without the join (a board made from the snapshot, not opened) the collapsed gap's hole seed empties
# the zones. The rust mesher checks its own coverage: the solve stops and says where, where it said
# "no copper path" before (or, with every pad still reached, gave a result without the copper).
# Triangle is KiPI's own meshing, unchecked.
LOST = r"The mesher lost [\d.]+ mm² of the [\d.]+ mm² of copper near \("


@pytest.fixture
def rust():
    if "rust" not in meshing.available():
        pytest.skip("the rust mesher is not available here")


def test_copper_the_mesher_loses_stops_a_rail_solve(rust):
    with pytest.raises(EngineError, match=LOST):
        _drop_v(Board(_snapshot("sliver")), "rust")


@pytest.mark.parametrize("thermal", [False, True], ids=["tree", "thermal tree"])
def test_copper_the_mesher_loses_stops_a_tree_solve(rust, thermal):
    grounded = {"ground_pins": ["2"], "ground_net": "GND"}
    project = Project(rails=[Rail(NET, sources=[Source("J1", 3.3, ["1"], **grounded)],
                                  loads=[Load("U1", 1.0, ["1"], **grounded)])])
    with session.using("rust"), pytest.raises(EngineError, match="Power tree: " + LOST):
        solve_project_tree(Board(_snapshot("sliver", ground=True)), project, thermal=thermal)


@pytest.mark.parametrize("path", sorted([*ROOT.glob("examples/*/*.kipi.json.gz"),
                                         *ROOT.glob("examples/*/*.kicad_pcb")]), ids=lambda p: p.name)
def test_the_examples_have_nothing_to_join(path):
    assert _joined(Board.open(path).warnings) == []
