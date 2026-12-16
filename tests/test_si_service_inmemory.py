"""The app-side bridge of the SI service (0.6.x Task 2.1, spec A1): a ``Project`` held in memory solves
as the same project loaded from its file (the in-memory path does not fork the code), a project never
saved names its files from the board's stem, a board the caller opened is adopted by the session, the
run hands back what it held (``SiHeld``: extractions, the cuts actually solved, waves), and the
waveform PNG is the same bytes after its drawing moved into ``draw_waves``. Synthetic boards only."""

from __future__ import annotations

import copy
import os
import time
from pathlib import Path

import pytest

from coppernicus.engine import Board
from coppernicus.project import Project
from coppernicus.results import SiCornerWaves
from coppernicus.service import Session, si_sweep
from coppernicus.service import si as service

ROOT = Path(__file__).resolve().parents[1]
RELAXED = ROOT / "examples" / "si" / "si-relaxed.coppernicus.yml"
BOARD = ROOT / "examples" / "si" / "si.kicad_pcb"

# What differs between two runs of the same inputs: where the files went and how long it took.
PATH_KEYS = ("summary_file", "csv_file", "png_file", "waveform_csv", "waveform_png", "z0_png", "files")
TIME_KEYS = ("total_s", "timing_s")


@pytest.fixture(scope="module")
def cache_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("si-cache")


@pytest.fixture(autouse=True)
def _isolated(cache_dir, tmp_path, monkeypatch):
    """One extraction cache for the module (warmed once: every compared run then reads it alike), the
    IBIS library in a temp folder: never the user's."""
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path / "ibis-library"))


def _stripped(doc, parent: str = ""):
    """``doc`` without its file paths and timings (a transient run's measured ``time_s`` too; an estimate's
    ``time_s`` is computed from counts and stays)."""
    if isinstance(doc, dict):
        return {k: _stripped(v, k) for k, v in doc.items()
                if k not in PATH_KEYS + TIME_KEYS and not (parent == "run" and k == "time_s")}
    if isinstance(doc, list):
        return [_stripped(v, parent) for v in doc]
    return doc


@pytest.fixture(scope="module")
def warm(cache_dir, tmp_path_factory):
    """Extract the example once at the quick level, so the compared runs all read the cache (counts,
    from_cache flags and the estimate are then the same in both)."""
    with pytest.MonkeyPatch.context() as mp:              # the caller's own value back afterwards
        mp.setenv("COPPERNICUS_CACHE_DIR", str(cache_dir))
        service.si_extract(RELAXED, quick=True, out_dir=tmp_path_factory.mktemp("warm"))
    return True


def test_extract_from_project_equals_extract_from_file(warm, tmp_path):
    from_file = service.si_extract(RELAXED, quick=True, out_dir=tmp_path / "file")
    project = Project.load(RELAXED)
    from_project = service.si_extract(project, quick=True, out_dir=tmp_path / "project")
    assert _stripped(from_project) == _stripped(from_file)
    assert Path(from_project["summary_file"]).name == Path(from_file["summary_file"]).name


def test_solve_from_project_equals_solve_from_file(warm, tmp_path):
    from_file = service.solve_si(RELAXED, quick=True, out_dir=tmp_path / "file")
    project = Project.load(RELAXED)
    from_project = service.solve_si(project, quick=True, out_dir=tmp_path / "project")
    assert _stripped(from_project) == _stripped(from_file)
    assert from_project["project"] == RELAXED.name


def test_unsaved_project_names_files_from_the_board(warm, tmp_path):
    project = Project.load(RELAXED)
    project.board = str(BOARD)                         # absolute: it no longer needs the file's folder
    project.path = None                                # never saved
    doc = service.si_extract(project, quick=True, out_dir=tmp_path)
    assert Path(doc["summary_file"]).name == f"{BOARD.stem}_si_summary.json"
    (ch,) = doc["channels"]
    assert Path(ch["csv_file"]).name == f"{BOARD.stem}_CLK_si.csv"
    assert Path(ch["png_file"]).name == f"{BOARD.stem}_CLK_si_z0.png"
    solved = service.solve_si(project, quick=True, out_dir=tmp_path / "solve")
    assert Path(solved["summary_file"]).name == f"{BOARD.stem}_si_solve.json"
    assert solved["project"] == ""                     # no project file to name


def test_held_carries_waves_and_extractions(warm, tmp_path):
    held = service.SiHeld()
    doc = service.solve_si(RELAXED, quick=True, out_dir=tmp_path, held=held)
    assert set(held.extractions) == set(held.waves) == set(held.thresholds) == {"CLK"}
    (ch,) = doc["channels"]
    assert service.SI.channel_doc(held.extractions["CLK"])["verdict"] == ch["extraction"]["verdict"]
    waves = held.waves["CLK"]
    assert [w.corner for w in waves] == list(ch["corners"])
    assert all(isinstance(w, SiCornerWaves) and len(w.times_s) > 10 for w in waves)
    assert set(waves[0].voltages_v) == set(ch["probes"])
    assert held.thresholds["CLK"] == {"U2.1": {"VIL": pytest.approx(0.8), "VIH": pytest.approx(2.0)}}
    assert held.levels["CLK"] == (pytest.approx(0.0), pytest.approx(3.3))
    assert held.out_dir == tmp_path
    assert held.cuts["CLK"]
    # each leg's walk: contiguous steps whose track spans add up to the leg's track length
    legs = {leg["index"]: leg for leg in ch["extraction"]["legs"]}
    assert set(held.walks["CLK"]) == {i for i, leg in legs.items() if leg["track_length_mm"] > 0}
    for index, walk in held.walks["CLK"].items():
        assert walk[0]["from_mm"] == 0.0
        for a, b in zip(walk, walk[1:]):
            assert b["from_mm"] == a["to_mm"]
            assert b["start_xy_mm"] == pytest.approx(a["end_xy_mm"], abs=1e-3)   # one path, end to end
        # the documents keep 7 significant digits
        assert walk[-1]["to_mm"] == pytest.approx(legs[index]["track_length_mm"], rel=1e-6)
        spans = [(s["start_mm"], s["end_mm"]) for s in legs[index]["segments"]]   # the line over its own
        assert all(0.0 <= a <= b <= walk[-1]["to_mm"] * (1 + 1e-6) for a, b in spans)   # pads is a region
    # the held documents are the ones returned: the call's document is the same with and without held
    again = service.solve_si(RELAXED, quick=True, out_dir=tmp_path / "again")
    assert _stripped(again) == _stripped(doc)


def test_held_extract_and_sweep(warm, tmp_path):
    held = service.SiHeld()
    service.si_extract(RELAXED, quick=True, out_dir=tmp_path, held=held)
    assert set(held.extractions) == set(held.cuts) == set(held.walks) == {"CLK"}
    assert not held.waves                              # an extraction has no waveforms
    project = Project.load(RELAXED)
    project.si.channels[0].sweep.c_load_f = [1e-12, 4e-12]        # no geometry change: one extraction
    swept = service.SiHeld()
    doc = si_sweep.sweep_si(project, "CLK", ["c_load_f"], quick=True, out_dir=tmp_path / "sweep", held=swept)
    labels = [label for label, _ in swept.sweep_runs["CLK"]]
    assert len(labels) == 3 and labels == [r["label"] for r in doc["runs"] if "error" not in r]
    assert set(swept.extractions) == set(swept.waves) == set(swept.thresholds) == {"CLK"}
    assert swept.cuts["CLK"] and swept.out_dir == tmp_path / "sweep"


def test_adopted_board_is_reused_until_it_changes(tmp_path):
    copy_path = tmp_path / "board.kicad_pcb"
    copy_path.write_bytes(BOARD.read_bytes())
    board = Board.open(copy_path)
    session = Session(out_dir=tmp_path / "out")
    session.adopt_board(board)
    entry = session._open_entry(copy_path)
    assert entry.board is board                         # no second read
    info = session.open_board(str(copy_path))
    assert session._entry(info["board_id"]).board is board
    time.sleep(0.01)
    copy_path.write_bytes(BOARD.read_bytes() + b"\n")   # the file changes: read again
    st = copy_path.stat()
    os.utime(copy_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert session._open_entry(copy_path).board is not board


def test_project_is_used_as_it_is(warm, tmp_path):
    """An edit held in memory reaches the run (no reload from the file)."""
    project = Project.load(RELAXED)
    edited = copy.deepcopy(project)
    edited.si.channels[0].limits.z0_min_ohm = 5.0
    edited.si.channels[0].limits.z0_max_ohm = 6.0
    doc = service.si_extract(edited, quick=True, out_dir=tmp_path)
    (ch,) = doc["channels"]
    assert ch["z0_limits"] == {"z0_min_ohm": 5.0, "z0_max_ohm": 6.0}
    assert ch["verdict"] == "fail"


def _merge_project(tmp_path) -> Path:
    """A project on test_si_sectmerge's merge board (a microstrip with copper beyond the relevance distance
    along part of it: its sections are joined), one channel SIG from U1.1 to U2.1 over GND (its pour on F.Cu
    and its plane on In1.Cu)."""
    from test_si_sectmerge import merge_board

    from coppernicus.engine import synthetic as syn
    syn.save_snapshot(merge_board(), tmp_path / "merge.kipi.json")
    refs = {layer: [{"net": "GND", "confirmed": True}] for layer in ("F.Cu", "In1.Cu")}
    channel = {"name": "SIG", "reference_nets": refs,
               "driver": {"pin": "U1.1", "confirmed": True},
               "receivers": [{"pin": "U2.1", "confirmed": True}]}
    path = tmp_path / "merge.coppernicus.yml"
    Project.from_dict({"board": "merge.kipi.json", "si": {"channels": [channel]}}, path).save(path)
    return path


@pytest.mark.parametrize("example", ["relaxed", "merge"])
def test_held_cuts_are_the_solved_cuts(example, warm, tmp_path, monkeypatch):
    """Each held cut's key is the key of the cut whose extraction gave the segment's Z; a merged or
    joined segment's cut says it is its representative (the merge board joins sections)."""
    seen = []
    real = service.extract_channel

    def recording(*args, **kwargs):
        ext = real(*args, **kwargs)
        seen.append(ext)
        return ext

    monkeypatch.setattr(service, "extract_channel", recording)
    path, name = (RELAXED, "CLK") if example == "relaxed" else (_merge_project(tmp_path), "SIG")
    held = service.SiHeld()
    service.si_extract(path, quick=True, out_dir=tmp_path / "out", held=held)
    cuts = held.cuts[name]
    segments = [s for ext in seen for s in ext.segments]
    assert len(cuts) == len(segments) and segments
    solved = representative = 0
    for leg_index, ext in zip(sorted({k[0] for k in cuts}), seen):
        for s in ext.segments:
            doc = cuts[(leg_index, s.index)]
            assert doc["key"] == s.cut.key
            if s.extraction is not None:
                assert doc["key"] == s.extraction.cut_key
                solved += 1
            merged = s.members > 1 or len(set(s.spans_sections)) > 1
            assert doc["representative"] is merged
            representative += merged
            roles = [c["role"] for c in doc["copper"]]
            assert roles[0] == "signal" and "reference" in roles
            assert doc["dielectrics"] and doc["window_mm"][0] < 0 < doc["window_mm"][1]
            assert set(doc) == {"copper", "dielectrics", "masks", "window_mm", "key", "representative"}
    assert solved
    if example == "merge":
        assert representative, "the merge board joins sections: a representative cut is held"
    else:
        assert not representative                  # one section per stretch: each its own cut


def _draw_waves_060(waves, thresholds, path, *, title="", v_low_v=None, v_high_v=None, dpi=110):
    """``write_wave_png`` as 0.6.0 wrote it (verbatim), for the byte comparison."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    path = Path(path)
    pins = list(waves[0].voltages_v) if waves else []
    n = max(1, len(pins))
    fig = Figure(figsize=(8.0, 2.4 * n + 0.6), dpi=dpi)
    FigureCanvasAgg(fig)
    for i, pin in enumerate(pins):
        ax = fig.add_subplot(n, 1, i + 1)
        for c in waves:
            ax.plot([t * 1e9 for t in c.times_s], c.voltages_v[pin], lw=1.0, label=c.corner)
        for name, v in sorted(thresholds.get(pin, {}).items()):
            ax.axhline(v, ls="--", lw=0.8, color="#d62728")
            ax.annotate(name, (1.0, v), xycoords=("axes fraction", "data"), fontsize=7, color="#d62728",
                        ha="right", va="bottom")
        for v in (v_low_v, v_high_v):
            if v is not None:
                ax.axhline(v, ls=":", lw=0.8, color="#7f7f7f")
        ax.set_ylabel(f"{pin} (V)")
        ax.grid(True, lw=0.3)
        if i == 0:
            ax.set_title(f"{title}: waveforms per probe" if title else "waveforms per probe")
            ax.legend(fontsize=7, loc="lower right")
    if pins:
        fig.axes[-1].set_xlabel("time (ns)")
    fig.tight_layout()
    fig.savefig(path)
    return path


def test_draw_waves_png_bytes_unchanged(tmp_path):
    import math

    from coppernicus import signal_integrity as SI
    times = [k * 1e-11 for k in range(200)]
    waves = [SiCornerWaves(c, 1e-11, times, {"U1.1": [3.3 * (1 - math.exp(-t / (5e-10 * f))) for t in times],
                                             "U2.1": [3.3 * (1 - math.exp(-t / (7e-10 * f))) for t in times]})
             for c, f in (("typ", 1.0), ("min", 1.3))]
    th = {"U2.1": {"VIL": 0.8, "VIH": 2.0}}
    old = _draw_waves_060(waves, th, tmp_path / "old.png", title="CLK", v_low_v=0.0, v_high_v=3.3, dpi=60)
    new = SI.write_wave_png(waves, th, tmp_path / "new.png", title="CLK", v_low_v=0.0, v_high_v=3.3, dpi=60)
    assert new.read_bytes() == old.read_bytes()
    # the sweep's overlay is the same drawing of the runs labelled
    from matplotlib.figure import Figure
    fig = Figure()
    SI.draw_sweep_waves(fig, [("nominal", waves[:1]), ("R1 = 22 Ω", waves[1:])], th, kind="series_r_ohm",
                        channel="CLK")
    labels = [t.get_text() for t in fig.axes[0].get_legend().get_texts()]
    assert labels == ["nominal", "R1 = 22 Ω"]
    assert fig.axes[0].get_title() == "CLK: sweep of series_r_ohm: waveforms per probe"


def test_draw_cut_draws_every_rectangle():
    from matplotlib.figure import Figure

    from coppernicus import signal_integrity as SI
    cut = {"copper": [{"role": "signal", "net": "CLK", "layer": "F.Cu", "u0_mm": -0.1, "u1_mm": 0.1,
                       "z0_mm": 1.5, "z1_mm": 1.535},
                      {"role": "reference", "net": "GND", "layer": "In1.Cu", "u0_mm": -2.0, "u1_mm": 2.0,
                       "z0_mm": 1.3, "z1_mm": 1.335}],
           "dielectrics": [{"name": "prepreg", "z0_mm": 1.335, "z1_mm": 1.5, "epsilon_r": 4.2,
                            "loss_tangent": 0.02}],
           "masks": [], "window_mm": [-2.0, 2.0], "key": "k", "representative": True}
    fig = Figure()
    ax = fig.add_subplot()
    SI.draw_cut(ax, cut)
    assert len(ax.patches) == 3                        # two copper rectangles and one band
    assert "representative" in ax.get_title()


def test_an_in_memory_project_gets_the_file_loaders_checks(tmp_path):
    """Review M3: a value the project file's loader refuses (here z0_max_ohm below z0_min_ohm) is refused in
    memory too, as INVALID_PROJECT, before any board is read."""
    from coppernicus.service import ServiceError
    from coppernicus.service import errors as E

    edited = copy.deepcopy(Project.load(RELAXED))
    edited.si.channels[0].limits.z0_min_ohm = 6.0
    edited.si.channels[0].limits.z0_max_ohm = 5.0
    with pytest.raises(ServiceError) as e:
        service.si_extract(edited, quick=True, out_dir=tmp_path)
    assert e.value.code == E.INVALID_PROJECT and RELAXED.name in e.value.message
    assert "z0" in e.value.message


def test_a_board_read_before_its_file_changed_is_not_adopted(tmp_path):
    """Review M2: given the stamp the caller read the file at, a board whose file changed since is not
    registered (open_board reads the file again); with the same stamp it is."""
    copy_path = tmp_path / "board.kicad_pcb"
    copy_path.write_bytes(BOARD.read_bytes())
    read_at = copy_path.stat().st_mtime_ns
    board = Board.open(copy_path)
    st = copy_path.stat()
    os.utime(copy_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))     # saved after the read
    session = Session(out_dir=tmp_path / "out")
    session.adopt_board(board, mtime_ns=read_at)
    assert session._open_entry(copy_path).board is not board
    again = Session(out_dir=tmp_path / "out2")
    again.adopt_board(board, mtime_ns=copy_path.stat().st_mtime_ns)
    assert again._open_entry(copy_path).board is board


def test_held_cuts_are_dropped_when_the_reference_run_has_its_own_extraction():
    """Review M1: the nominal's transient failed and the reference run (the first finished) has its own
    extraction: the nominal's cuts did not give its numbers, so none is held; a reference run that reused
    the nominal's extraction keeps them. The walks (the same board's copper path) stay."""
    from types import SimpleNamespace

    def done(label, *, solved, reused=False):
        ready = SimpleNamespace(extraction=f"x-{label}", thresholds={}, v_low_v=0.0, v_high_v=3.3)
        run = SimpleNamespace(label=label)
        return si_sweep._Done(run, {}, ready=ready, reused=reused, docs={} if solved else None,
                              waves=[SiCornerWaves("nominal", 1e-12, [0.0], {})] if solved else [])

    for reused, kept in ((False, False), (True, True)):
        held = service.SiHeld(cuts={"CLK": {(0, 0): {"key": "k"}}}, walks={"CLK": {0: [{"to_mm": 1.0}]}})
        runs = [done("nominal", solved=False), done("R1 = 10 ohm", solved=True, reused=reused)]
        si_sweep._hold(held, "CLK", runs, runs[1:], Path("."))
        assert ("CLK" in held.cuts) is kept and "CLK" in held.walks
        assert held.extractions["CLK"] == "x-R1 = 10 ohm"
    held = service.SiHeld(cuts={"CLK": {(0, 0): {"key": "k"}}})
    runs = [done("nominal", solved=True), done("R1 = 10 ohm", solved=True)]
    si_sweep._hold(held, "CLK", runs, runs, Path("."))
    assert "CLK" in held.cuts and held.extractions["CLK"] == "x-nominal"


def test_draw_cut_takes_a_dollar_in_a_name_and_no_epsilon():
    """Review M4: a "$" in a dielectric name from the board is drawn as text (no mathtext error), and a band
    with no epsilon_r is named without it."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from coppernicus import signal_integrity as SI
    cut = {"copper": [{"role": "signal", "net": "CLK", "layer": "F.Cu", "u0_mm": -0.1, "u1_mm": 0.1,
                       "z0_mm": 1.5, "z1_mm": 1.535}],
           "dielectrics": [{"name": "core $x^{$", "z0_mm": 1.3, "z1_mm": 1.5, "epsilon_r": 4.2},
                           {"name": "prepreg $1", "z0_mm": 1.1, "z1_mm": 1.3, "epsilon_r": None}],
           "masks": [], "window_mm": [-1.0, 1.0], "key": "k", "representative": False}
    fig = Figure()
    FigureCanvasAgg(fig)
    ax = fig.add_subplot()
    SI.draw_cut(ax, cut)
    fig.canvas.draw()                                   # mathtext would raise here on "$x^{"
    assert [t.get_text() for t in ax.texts] == ["core $x^{$ εr 4.2", "prepreg $1"]
