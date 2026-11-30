"""Several supplies on one ground. KiPI notes "<ground>: A, B all hold their ground pins at 0 V,
as if their grounds were tied off the board" whenever more than one source holds a ground at 0 V
(kipi/dc/pi/tree.py:239-246). When every source it names holds the same ground pads there is one
0 V reference and nothing is tied off the board: the tree drops the note. When their pads differ,
even partly, it stays, word for word. The pads compared are those KiPI held at 0 V (each source's
0 V terminal in the ground solve, extra_ground_pins included), not the project text. Synthetic
board only."""

import copy

import pytest
from kipi.dc.pi.tree import solve_tree
from shapely.geometry import box

from coppernicus.engine import Board
from coppernicus.engine.pisetup import to_pisetup
from coppernicus.engine.synthetic import B, F, SyntheticBoard, two_layer_stackup
from coppernicus.engine.tree import kipi_tree_warnings, solve_project_tree
from coppernicus.project import Load, Project, Rail, Source, ThermalOptions

NOTE = ("GND: J1 (+12V), J1 (+5V) all hold their ground pins at 0 V, as if their grounds were "
        "tied off the board")


@pytest.fixture(scope="module")
def board():
    """J1, a supply connector: +12V on pin 1, +5V on pin 2, GND on pins 3 and 4 (plated holes on
    a B.Cu ground plane). MH1, a mounting hole on the plane. U1 draws from +12V and U2 from +5V,
    40 mm away on F.Cu tracks, both returning into the plane."""
    b = SyntheticBoard("two_supplies", two_layer_stackup())
    for ref, x in (("J1", 0.0), ("U1", 40.0)):
        b.square_pad(ref, "1", "+12V", x, 0.0, 1.5)
    for ref, x, pin in (("J1", 0.0, "2"), ("U2", 40.0, "1")):
        b.square_pad(ref, pin, "+5V", x, 5.0, 1.5)
    b.track("+12V", F, 0.5, (0.0, 0.0), (40.0, 0.0))
    b.track("+5V", F, 0.5, (0.0, 5.0), (40.0, 5.0))
    for ref, pin, x, y in (("J1", "3", 0.0, 10.0), ("J1", "4", 0.0, 15.0), ("MH1", "1", 20.0, 20.0),
                           ("U1", "2", 40.0, 10.0), ("U2", "2", 40.0, 15.0)):
        b.square_pad(ref, pin, "GND", x, y, 1.5, layers=(F, B), drill=0.8)
    b.zone("GND", B, box(-1.0, 9.0, 41.0, 21.0))
    return Board(b.snapshot())


def project(ground_12, ground_5, thermal=None):
    """The two supplies from J1, each source's ground as (ref, pins, extra_ground_pins)."""
    def source(pin, volts, ground):
        ref, pins, extra = ground
        return Source("J1", volts, [pin], ground_ref=ref, ground_pins=pins, ground_net="GND",
                      extra_ground_pins=extra)
    return Project(rails=[
        Rail("+12V", sources=[source("1", 12.0, ground_12)],
             loads=[Load("U1", 1.0, ["1"], ground_pins=["2"], ground_net="GND")]),
        Rail("+5V", sources=[source("2", 5.0, ground_5)],
             loads=[Load("U2", 0.5, ["1"], ground_pins=["2"], ground_net="GND")]),
    ], thermal=thermal or ThermalOptions())


SAME = {
    "one shared pad": (("J1", ["3"], None), ("J1", ["3"], None)),
    "every pad of J1 and both its pads listed": (("J1", None, None), ("J1", ["3", "4"], None)),
    "the same two parts, named in either order": (("J1", ["3"], ["MH1.*"]), ("MH1", None, ["J1.3"])),
}
DIFFERENT = {
    "one pad each": (("J1", ["3"], None), ("J1", ["4"], None)),
    "a partial overlap": (("J1", ["3", "4"], None), ("J1", ["3"], None)),
    "a partial overlap through extra_ground_pins": (("J1", ["3"], ["MH1.*"]), ("J1", ["3"], None)),
}


def tied_off(tree):
    return [w for w in tree.warnings if "tied off the board" in w]


@pytest.mark.parametrize("grounds", SAME.values(), ids=SAME.keys())
def test_sources_holding_the_same_ground_pads_get_no_tied_off_note(board, grounds):
    tree = solve_project_tree(board, project(*grounds))
    assert tied_off(tree) == []
    assert [v.v_ground_v for v in tree.vrms] == [0.0, 0.0]


@pytest.mark.parametrize("grounds", DIFFERENT.values(), ids=DIFFERENT.keys())
def test_sources_holding_different_ground_pads_keep_kipi_s_note_unchanged(board, grounds):
    tree = solve_project_tree(board, project(*grounds))
    assert tied_off(tree) == [NOTE]


def test_source_names_holding_commas_and_colons_are_matched_whole(board):
    """KiPI joins the names with ", ", so a name holding ", " cannot be split back: the note is
    rebuilt from the ground's 0 V terminals instead."""
    def named(grounds):
        p = project(*grounds)
        p.rails[0].sources[0].name, p.rails[1].sources[0].name = "PSU: 12 V, main", "PSU: 5 V, aux"
        return p
    note = f"GND: PSU: 12 V, main, PSU: 5 V, aux{NOTE[NOTE.index(' all hold'):]}"
    assert tied_off(solve_project_tree(board, named(SAME["one shared pad"]))) == []
    assert tied_off(solve_project_tree(board, named(DIFFERENT["one pad each"]))) == [note]


def test_only_that_note_goes_and_one_it_cannot_map_stays(board):
    """Every other warning is kept, in order; a note naming a source the ground's 0 V terminals do
    not hold, or another ground, is kept: it cannot be proved false."""
    kt = solve_tree(board.snapshot, to_pisetup(board, project(*SAME["one shared pad"])))
    assert NOTE in kt.warnings and kipi_tree_warnings(kt) == [w for w in kt.warnings if w != NOTE]
    unknown = NOTE.replace("J1 (+5V)", "J9")
    elsewhere = "AGND" + NOTE[len("GND"):]
    reordered = NOTE.replace("J1 (+12V), J1 (+5V)", "J1 (+5V), J1 (+12V)")
    doctored = copy.copy(kt)
    doctored.warnings = ["first", unknown, NOTE, elsewhere, reordered, "last"]
    assert kipi_tree_warnings(doctored) == ["first", unknown, elsewhere, reordered, "last"]
    assert NOTE in kt.warnings and NOTE in doctored.warnings      # KiPI's result is not changed


def test_the_board_temperature_solve_drops_it_too(board):
    one = ThermalOptions(enabled=True, iterations=1)
    same = solve_project_tree(board, project(*SAME["one shared pad"], thermal=one))
    different = solve_project_tree(board, project(*DIFFERENT["one pad each"], thermal=one))
    assert same.thermal is not None and different.thermal is not None
    assert tied_off(same) == [] and tied_off(different) == [NOTE]
