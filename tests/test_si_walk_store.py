"""The stored section walks (``engine.si.walk_store``): what is read back is the walk bit for bit, and a walk
of anything else (board, stackup, references, window, path, program) is never read."""

from __future__ import annotations

import dataclasses

import pytest
from test_si_extract import REFS

from coppernicus.engine import synthetic as SY
from coppernicus.engine.si import sections as Se
from coppernicus.engine.si import walk_store as W
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.solve import Cancelled

LINE = [(SY.F, ((0.0, 0.0), (8.0, 0.0), ((8.0, 0.0), (9.4142135, 0.5857865), (10.0, 2.0)), (10.0, 6.0))),
        (SY.B, ((10.0, 6.0), (16.0, 9.0)))]
NEXT = [(SY.F, ((0.0, 0.6), (5.0, 0.6), (8.0, 3.0)))]


def board():
    def extra(b):
        for x in (2.0, 3.1, 5.5):
            b.via("GND", x, 0.9, 0.2, 0.4)
            b.via("OTHER", x + 0.4, -0.8, 0.2, 0.4)
    return SY.lines_board("walks", {"SIG": LINE, "NEXT": NEXT}, extra=extra)


def cutter(snap, store, refs=REFS, stackup=None, ends=("D1", "R1"), cancelled=None):
    g = net_graph(snap, "SIG")
    path = g.path(*(g.pad_nodes(ref, "1")[0].id for ref in ends))
    return Se.PathCutter(snap, g, path, refs, stackup or SY.si_materials(), cancelled, store=store)


SPANS = ((1.0, 3.0), (7.0, 12.0))


def walks(c):
    """Everything a cutter walks here: the default, a wider window, and stretches of a third."""
    part = c.over(SPANS)
    return [c.default, c.sections(3.0), *(tuple(part.sections_over(4.0, a, b)) for a, b in SPANS)]


@pytest.fixture
def walked(monkeypatch):
    """How many walks were made, not read."""
    made, walk = [], Se._channel_sections

    def counted(*a, **k):
        made.append(a[5])
        return walk(*a, **k)
    monkeypatch.setattr(Se, "_channel_sections", counted)
    return made


def bits(found):
    """The numbers and their types: repr tells -0.0 from 0.0 and a numpy number from a float."""
    return [repr(x) for x in found]


def test_a_stored_walk_is_the_walk_bit_for_bit(tmp_path, walked):
    snap = board()
    want = walks(cutter(snap, None))
    n = len(walked)
    assert n == 4
    assert bits(walks(cutter(snap, W.WalkStore(tmp_path)))) == bits(want) and len(walked) == 2 * n
    got = walks(cutter(board(), W.WalkStore(tmp_path)))                   # another run, the board read again
    assert len(walked) == 2 * n
    assert got == want and bits(got) == bits(want)
    for a, b in zip(got[0].sections, want[0].sections):
        assert (a.cut is a.cut_start, a.cut is a.cut_end) == (b.cut is b.cut_start, b.cut is b.cut_end)
        assert a.cut.key == b.cut.key


def test_equal_copper_of_stored_walks_is_one_object(tmp_path):
    snap = board()
    walks(cutter(snap, W.WalkStore(tmp_path)))
    c = cutter(snap, W.WalkStore(tmp_path))
    here = {id(x) for f in (c.default, c.sections(3.0)) for s in f.sections for x in s.cut.copper}
    equal = {(x.role, x.net, x.layer, x.u0_mm, x.u1_mm, x.z0_mm, x.z1_mm)
             for f in (c.default, c.sections(3.0)) for s in f.sections for x in s.cut.copper
             if x.u0_mm != 0.0 and x.u1_mm != 0.0}
    assert len(here) <= len(equal) + 2


def _moved(items, i, **new):
    items[i] = dataclasses.replace(items[i], **new)


def _track(s):
    i = next(i for i, t in enumerate(s.tracks) if t.net == "NEXT")
    _moved(s.tracks, i, start=(s.tracks[i].start[0], s.tracks[i].start[1] + 1e-6))


def _track_width(s):
    i = next(i for i, t in enumerate(s.tracks) if t.net == "NEXT")
    _moved(s.tracks, i, width_mm=s.tracks[i].width_mm + 0.01)


def _via(s):
    _moved(s.vias, 0, position=(s.vias[0].position[0] + 0.05, s.vias[0].position[1]))


def _drill(s):
    _moved(s.vias, 0, drill_mm=s.vias[0].drill_mm + 0.05)


def _pad(s):
    pad = next(p for p in s.pads if p.net == "NEXT")
    for polys in pad.shapes.values():
        polys[0].outline = [(x, y + 0.02) for x, y in polys[0].outline]


def _zone_hole(s):
    for polys in s.zones[0].filled.values():
        polys[0].holes.append([(3.0, -0.3), (3.4, -0.3), (3.4, 0.3), (3.0, 0.3)])


def _copper_z(s):
    _moved(s.stackup.copper, 0, thickness_mm=s.stackup.copper[0].thickness_mm + 0.01)


def _net(s):
    i = next(i for i, t in enumerate(s.tracks) if t.net == "NEXT")
    _moved(s.tracks, i, net="OTHER")


BOARD_CHANGES = {"a track moved by 1 nm": _track, "a track's width": _track_width, "a via moved": _via,
                 "a via's drill": _drill, "a pad's shape": _pad, "a hole in the plane": _zone_hole,
                 "a copper thickness": _copper_z, "a track's net": _net}


@pytest.mark.parametrize("change", BOARD_CHANGES)
def test_a_changed_board_is_walked_again(tmp_path, walked, change):
    walks(cutter(board(), W.WalkStore(tmp_path)))
    snap = board()
    BOARD_CHANGES[change](snap)
    walked.clear()
    got = walks(cutter(snap, W.WalkStore(tmp_path)))
    assert len(walked) == 4
    assert bits(got) == bits(walks(cutter(snap, None)))


def test_a_board_changed_in_place_is_walked_again(tmp_path, walked):
    """A session keeps the board object: each run's store takes its content again."""
    snap = board()
    walks(cutter(snap, W.WalkStore(tmp_path)))
    _via(snap)
    walked.clear()
    walks(cutter(snap, W.WalkStore(tmp_path)))
    assert len(walked) == 4


def _er(si):
    d = si.dielectrics[0]
    sub = dataclasses.replace(d.sublayers[0], epsilon_r=dataclasses.replace(d.sublayers[0].epsilon_r,
                                                                            value=3.9))
    return dataclasses.replace(si, dielectrics=(dataclasses.replace(d, sublayers=(sub, *d.sublayers[1:])),
                                                *si.dielectrics[1:]))


@pytest.mark.parametrize("kw", [dict(refs=["GND", "OTHER"]), dict(refs={"In1.Cu": ["GND"]}),
                                dict(stackup=_er(SY.si_materials())), dict(ends=("R1", "D1"))],
                         ids=["a reference net", "references per layer", "a dielectric", "the path"])
def test_other_inputs_are_walked_again(tmp_path, walked, kw):
    snap = board()
    walks(cutter(snap, W.WalkStore(tmp_path)))
    walked.clear()
    got = walks(cutter(snap, W.WalkStore(tmp_path), **kw))
    assert len(walked) == 4
    assert bits(got) == bits(walks(cutter(snap, None, **kw)))


def test_another_window_or_stretch_is_walked_again(tmp_path, walked):
    snap = board()
    walks(cutter(snap, W.WalkStore(tmp_path)))
    walked.clear()
    c = cutter(snap, W.WalkStore(tmp_path))
    c.sections(3.001)
    assert walked == [3.001]
    c.over([(1.0, 3.0001)]).sections_over(4.0, 1.0, 3.0)
    assert walked == [3.001, 4.0]


@pytest.mark.parametrize("what", ["PROGRAM", "WALK_VERSION"])
def test_another_program_version_walks_again(tmp_path, walked, monkeypatch, what):
    snap = board()
    walks(cutter(snap, W.WalkStore(tmp_path)))
    walked.clear()
    monkeypatch.setattr(W, what, (getattr(W, what), "another"))
    walks(cutter(snap, W.WalkStore(tmp_path)))
    assert len(walked) == 4


def test_the_program_holds_the_code_the_walk_runs():
    """The versions of the packages and the walk's own source, so that a changed line of it is a change."""
    text = repr(W.PROGRAM)
    assert "coppernicus" in text and "kipi" in text and "shapely" in text and "numpy" in text
    assert {"sections", "topology", "stackup"} <= {name.rsplit(".", 1)[-1] for name, _ in W.PROGRAM.code}


def _cut_short(f):
    f.write_bytes(f.read_bytes()[:-200])


def _emptied(f):
    f.write_bytes(b"")


def _one_byte(f):
    raw = bytearray(f.read_bytes())
    raw[len(raw) // 2] ^= 0x10
    f.write_bytes(bytes(raw))


def _another_walk(f):
    others = [g for g in f.parent.parent.rglob("*.npz") if g != f]
    f.write_bytes(others[0].read_bytes())


@pytest.mark.parametrize("damage", [_cut_short, _emptied, _one_byte, _another_walk])
def test_a_damaged_file_is_walked_again_and_replaced(tmp_path, walked, damage):
    snap = board()
    want = bits(walks(cutter(snap, W.WalkStore(tmp_path))))
    files = sorted(tmp_path.rglob("*.npz"))
    assert len(files) == 4
    whole = files[0].read_bytes()
    damage(files[0])
    walked.clear()
    assert bits(walks(cutter(snap, W.WalkStore(tmp_path)))) == want
    assert len(walked) == 1
    walked.clear()
    assert bits(walks(cutter(snap, W.WalkStore(tmp_path)))) == want and walked == []
    assert len(files[0].read_bytes()) == len(whole)


@pytest.mark.parametrize("bit", [0x01, 0x10])
def test_no_flipped_bit_stops_a_run_or_changes_a_walk(tmp_path, bit):
    """In every byte: the headers of the archive and of its arrays too, not only the data."""
    snap = board()
    c = cutter(snap, W.WalkStore(tmp_path))
    want = repr(c.default)
    (file,) = tmp_path.rglob("*.npz")
    whole = file.read_bytes()
    store = W.WalkStore(tmp_path)
    for i in range(len(whole)):
        file.write_bytes(whole[:i] + bytes([whole[i] ^ bit]) + whole[i + 1:])
        got = store._read(file.stem, c._path, {})
        assert got is None or repr(got) == want, i


def test_a_stopped_walk_or_write_leaves_nothing(tmp_path, monkeypatch):
    snap = board()
    with pytest.raises(Cancelled):
        cutter(snap, W.WalkStore(tmp_path), cancelled=lambda: True)
    assert [f for f in tmp_path.rglob("*") if f.is_file()] == []

    def full(*_):
        raise OSError("no space left")
    monkeypatch.setattr(W.os, "replace", full)
    store = W.WalkStore(tmp_path)
    assert bits([cutter(snap, store).default]) == bits([cutter(snap, None).default])
    assert store.stats["write_errors"] == 1
    assert [f for f in tmp_path.rglob("*") if f.is_file()] == []


def test_the_files_stay_under_the_bound_the_oldest_go_first(tmp_path, walked):
    snap = board()
    walks(cutter(snap, W.WalkStore(tmp_path)))
    sizes = [f.stat().st_size for f in tmp_path.rglob("*.npz")]
    keep = tmp_path / "mine.txt"
    keep.write_text("not a walk")
    store = W.WalkStore(tmp_path, max_bytes=sum(sizes))
    c = cutter(snap, store)
    for w in (3.1, 3.2, 3.3):
        c.sections(w)
    left = list(tmp_path.rglob("*.npz"))
    assert sum(f.stat().st_size for f in left) <= sum(sizes) and keep.exists()
    walked.clear()
    c = cutter(snap, W.WalkStore(tmp_path))
    c.sections(3.3)
    assert 3.3 not in walked                                        # the last written stays
    c.sections(3.0)
    assert 3.0 in walked                                            # one not used since went
