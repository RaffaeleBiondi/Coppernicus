"""A panic inside the rust mesher (pyo3's ``PanicException``, a ``BaseException``) fails only the cut
being meshed: the boundary in ``rust_backend`` converts it to :class:`MesherPanic`, a ``RuntimeError``
that every SI solve site already handles. The stand-in ``coppermesh`` here raises a ``BaseException``
subclass named ``PanicException`` (module ``pyo3_runtime``), as pyo3 does."""
from __future__ import annotations

import json
import pickle
import sys
import types
from pathlib import Path

import numpy as np
import pytest

from coppernicus import cli
from coppernicus.engine import meshing
from coppernicus.engine import synthetic as syn
from coppernicus.engine.meshing import protocol as proto
from coppernicus.engine.meshing import rust_backend as rb
from coppernicus.engine.si import extract as X
from coppernicus.engine.si.topology import net_graph
from coppernicus.project import Project

ROOT = Path(__file__).resolve().parents[1]
REFS = ("GND",)
TEXT = "the rust mesher stopped with an internal error (panic)"


class PanicException(BaseException):
    """What pyo3 raises for a Rust panic (``pyo3_runtime.PanicException``)."""


PanicException.__module__ = "pyo3_runtime"


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))


def _rust():
    if "rust" not in meshing.available():
        pytest.skip("the rust mesher (coppermesh) is not built")


class _Stand:
    """A ``coppermesh`` whose Mesher is the real one; ``refine`` raises ``error`` while ``armed(now)``."""

    def __init__(self, real, armed=lambda: True, error=lambda: PanicException("boom")):
        self.real, self.armed, self.error = real, armed, error
        self.Mesher = self._mesher()

    def _mesher(self):
        stand = self

        class Mesher:
            def __init__(self, *a):
                self.core = stand.real.Mesher(*a)

            def refine(self, *a, **k):
                if stand.armed():
                    raise stand.error()
                return self.core.refine(*a, **k)

            def __getattr__(self, name):
                return getattr(self.core, name)
        return Mesher


def _install(monkeypatch, armed=lambda: True, error=lambda: PanicException("boom")):
    import coppermesh
    stand = _Stand(coppermesh, armed, error)
    mod = types.ModuleType("coppermesh")
    mod.Mesher = stand.Mesher
    monkeypatch.setitem(sys.modules, "coppermesh", mod)
    return stand


class _Current:
    """The key of the cut whose cross-section was built last (a solve follows its own cut's build)."""

    def __init__(self, monkeypatch):
        self.key = None
        real = X.cut_cross_section

        def tracked(cut, *a, **k):
            self.key = cut.key
            return real(cut, *a, **k)
        monkeypatch.setattr(X, "cut_cross_section", tracked)


def _channel(board, cache, workers=1, settings=None):
    g = net_graph(board, "SIG")
    path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)
    return X.extract_channel(board, g, path, REFS, syn.si_materials(), settings=settings,
                             cache=cache, workers=workers)


def _segment_keys(ch):
    return [s.cut.key for s in ch.segments]


# ---- the boundary ----------------------------------------------------------------------------


def test_panic_is_converted_to_mesher_panic(monkeypatch):
    _rust()
    _install(monkeypatch)
    verts = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=float)
    segs = np.array([[0, 1], [1, 2], [2, 3], [3, 0]])
    m = rb._Mesh(verts, segs, np.zeros((0, 2)))
    with pytest.raises(proto.MesherPanic) as e:
        m.refine(20.0, 0.1, 1000, "area")
    assert isinstance(e.value, RuntimeError) and e.value.__cause__ is None and e.value.__suppress_context__
    assert str(e.value) == f"{TEXT}: boom; the cut is not meshed"
    assert not X._mesher_refused(e.value)
    with pytest.raises(proto.MesherPanic):                 # the other entry points go through it too
        rb.RustBackend().triangulate(verts, segs, np.zeros((0, 2)), 0.1, 20.0, None, None, first_cap=1000)
    with pytest.raises(proto.MesherPanic):
        rb.TriangleCompat().triangulate({"vertices": verts, "segments": segs}, "pq20a0.1")


@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit, GeneratorExit])
def test_keyboard_interrupt_passes_through(monkeypatch, exc):
    _rust()
    _install(monkeypatch, error=lambda: exc())
    verts = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=float)
    m = rb._Mesh(verts, np.array([[0, 1], [1, 2], [2, 3], [3, 0]]), np.zeros((0, 2)))
    with pytest.raises(exc):
        m.refine(20.0, 0.1, 1000, "area")


def test_a_baseexception_not_named_panic_passes_through(monkeypatch):
    _rust()

    class PanicException(BaseException):        # the name, but not pyo3's module
        pass
    _install(monkeypatch, error=lambda: PanicException("x"))
    verts = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=float)
    m = rb._Mesh(verts, np.array([[0, 1], [1, 2], [2, 3], [3, 0]]), np.zeros((0, 2)))
    with pytest.raises(PanicException):
        m.refine(20.0, 0.1, 1000, "area")


def test_mesher_panic_pickles():
    e = proto.MesherPanic("index out of bounds")
    back = pickle.loads(pickle.dumps(e))
    assert type(back) is proto.MesherPanic and str(back) == str(e) and back.args == e.args
    assert str(e) == f"{TEXT}: index out of bounds; the cut is not meshed"


def test_mesher_crate_unwinds_on_panic():
    """A ``panic = "abort"`` profile would end the process with nothing to convert."""
    import tomllib
    cargo = tomllib.loads((ROOT / "tools" / "mesher_rs" / "Cargo.toml").read_text())
    for name, prof in cargo.get("profile", {}).items():
        assert prof.get("panic", "unwind") == "unwind", f"profile {name} sets panic = abort"
    assert "panic" not in cargo.get("profile", {}).get("release", {})


# ---- one cut ---------------------------------------------------------------------------------


def _baseline(tmp_path):
    ch = _channel(syn.layer_change_board(), X.ExtractionCache(tmp_path / "base"))
    return ch


def _check_one_failed(ch, base, victim):
    assert len(ch.segments) == len(base.segments)
    bad = [s for s in ch.segments if s.cut.key == victim]
    assert bad
    for s in ch.segments:
        if s.cut.key == victim:
            assert s.extraction is None
            assert any(b.startswith(f"not extracted: {TEXT}") for b in s.blocking)
        else:
            assert s.extraction is not None
    issues = [i for i in ch.issues if i.kind == X.NOT_EXTRACTED]
    assert len(issues) == len(bad) and all(TEXT in i.message for i in issues)


def test_panic_in_one_cut_fails_only_that_section(tmp_path, monkeypatch):
    _rust()
    base = _baseline(tmp_path)
    victim = _segment_keys(base)[2]
    cur = _Current(monkeypatch)
    _install(monkeypatch, armed=lambda: cur.key == victim)
    ch = _channel(syn.layer_change_board(), X.ExtractionCache(tmp_path / "p"))
    _check_one_failed(ch, base, victim)


def test_panic_in_a_pooled_extraction(tmp_path, monkeypatch):
    """The same with workers=2: a replaceable pool runs the jobs here and hands back what a worker's
    future would (the exception through a pickle round trip)."""
    _rust()
    import concurrent.futures as cf
    base = _baseline(tmp_path)
    victim = _segment_keys(base)[2]
    cur = _Current(monkeypatch)
    _install(monkeypatch, armed=lambda: cur.key == victim)

    class Pool:
        def submit(self, fn, *args):
            f = cf.Future()
            try:
                f.set_result(fn(*args))
            except BaseException as err:                    # as a worker's result, pickled across
                f.set_exception(pickle.loads(pickle.dumps(err)))
            return f

        def shutdown(self):
            pass
    monkeypatch.setattr(X, "_new_pool", lambda workers: Pool())
    ch = _channel(syn.layer_change_board(), X.ExtractionCache(tmp_path / "pp"), workers=2)
    _check_one_failed(ch, base, victim)


def test_panic_in_probe_and_coarse_solves(tmp_path, monkeypatch):
    """Every cut that is not a segment's own cut panics: the probes, the 2h/4h coarse solves and the d_rel
    solves fail as a RuntimeError would, and the channel still extracts."""
    _rust()
    base = _baseline(tmp_path)
    own = set(_segment_keys(base))
    cur = _Current(monkeypatch)
    _install(monkeypatch, armed=lambda: cur.key not in own)
    ch = _channel(syn.layer_change_board(), X.ExtractionCache(tmp_path / "q"))
    assert ch.segments and all(s.extraction is not None for s in ch.segments if s.cut.key in own)
    counts = ch.counts
    failures = counts["d_rel_failures"] + counts["coarse_failures"]
    blocked = [b for s in ch.segments for b in s.blocking if "coupling window not checked" in b]
    assert failures + len(blocked) > 0
    assert all(TEXT in b for b in blocked) or any(TEXT in i.message for i in ch.issues)


def test_failed_cut_is_not_cached(tmp_path, monkeypatch):
    _rust()
    base = _baseline(tmp_path)
    victim = _segment_keys(base)[2]
    cache = X.ExtractionCache(tmp_path / "c")
    cur = _Current(monkeypatch)
    with monkeypatch.context() as mp:
        _install(mp, armed=lambda: cur.key == victim)
        broken = _channel(syn.layer_change_board(), cache)
    assert any(s.extraction is None for s in broken.segments)
    again = _channel(syn.layer_change_board(), cache)       # the mesher is back: the cut is solved now
    assert all(s.extraction is not None for s in again.segments)
    assert again.counts["misses"] >= 1


# ---- the documents ---------------------------------------------------------------------------


def _project(tmp_path, z0=(45.0, 55.0)):
    board = tmp_path / "board.kipi.json"
    syn.save_snapshot(syn.layer_change_board(), board)
    ch = {"name": "CLK", "reference_nets": [{"net": "GND", "confirmed": True}],
          "driver": {"pin": "U1.1", "confirmed": True}, "receivers": [{"pin": "U2.1", "confirmed": True}],
          "limits": {"z0_min_ohm": z0[0], "z0_max_ohm": z0[1]}}
    path = tmp_path / "p.coppernicus.yml"
    Project.from_dict({"board": board.name, "si": {"channels": [ch]}}, path).save(path)
    return path


def test_a_failed_cut_is_not_judged_and_exits_3(tmp_path, monkeypatch, capsys):
    _rust()
    path = _project(tmp_path)
    seen = []
    real = X.extract_channel

    def spy(*a, **k):
        seen.append(real(*a, **k))
        return seen[-1]
    monkeypatch.setattr("coppernicus.service.si.extract_channel", spy)     # the name the service calls

    def run(out):
        code = cli.main(["si", "extract", str(path), "--workers", "1", "--out", str(tmp_path / out),
                         "--json"])
        doc = json.loads(capsys.readouterr().out)
        return code, [s for leg in doc["channels"][0]["legs"] for s in leg["segments"]], doc
    code, segs, doc = run("ok")
    assert code == 0 and doc["verdict"] == "pass" and len(segs) > 2
    victim = seen[0].segments[2].cut.key
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "fresh"))
    cur = _Current(monkeypatch)
    _install(monkeypatch, armed=lambda: cur.key == victim)
    code, segs, doc = run("bad")
    bad = [s for s in segs if s["z_ohm"] is None]
    assert bad and code == 3 and doc["verdict"] == "not_judged"
    assert all(s["verdict"] == "not_judged" for s in bad)
    assert any(TEXT in json.dumps(s) for s in bad)
    assert {s["verdict"] for s in segs if s["z_ohm"] is not None} <= {"pass", "short"}   # no other fail


# ---- the solves ------------------------------------------------------------------------------


def test_solve_with_a_failed_cut_reports_no_line_model(tmp_path, monkeypatch):
    """The build's existing behaviour for a section with no extraction, pinned: its NO_LINE_MODEL issue
    says "not extracted" and the channel has no circuit (it is not solved)."""
    _rust()
    from coppernicus.engine.si import build as B
    sys.path.insert(0, str(ROOT / "tests"))
    import test_si_build as tb
    board, channel = tb.CASES["series_r"]()
    cache = X.ExtractionCache(tmp_path / "s")
    ok = B.channel_inputs(board, channel, syn.si_materials(), cache=cache)
    victim = ok.paths[0].extraction.segments[0].cut.key
    cur = _Current(monkeypatch)
    _install(monkeypatch, armed=lambda: cur.key == victim)
    bad = B.channel_inputs(board, channel, syn.si_materials(), cache=X.ExtractionCache(tmp_path / "t"))
    assert any(s.extraction is None for p in bad.paths for s in p.extraction.segments)
    built = B.build_channel(bad, ends=tb.ends(tb.thevenin(1.0, 50.0), [("U2.1", tb.load(50.0))]))
    assert built.circuit is None
    issues = [i for i in built.issues if i.kind == B.NO_LINE_MODEL]
    assert issues and all("not extracted" in i.message for i in issues)


def test_dc_solve_reports_a_mesher_panic(tmp_path, monkeypatch, capsys):
    """A PI solve used to crash on a panic; it now meets a RuntimeError, and the command reports it
    (exit 2, never 1: "a limit was exceeded") with the panic's text."""
    _rust()
    import shutil
    demo = ROOT / "examples" / "demo"
    for name in ("demo.kipi.json.gz", "demo.coppernicus.yml"):
        shutil.copy(demo / name, tmp_path / name)
    _install(monkeypatch)
    code = cli.main(["solve", str(tmp_path / "demo.coppernicus.yml"), "--json",
                     "--out", str(tmp_path / "out")])
    cap = capsys.readouterr()
    assert code == 2 and TEXT in cap.err and TEXT in json.loads(cap.out)["error"]["message"]
