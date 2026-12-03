"""Task 1.5 gates: the production extractor (``coppernicus.engine.si.extract``) and the cross-section
features it needs (Task 0.3a's floating conductors and conformal coats).

Gates (plan Task 1.5, owner-approved):
- the LordOfTheOhms cases with solder mask and trapezoidal etch from ``tests/si_refs`` (read-only), each
  built as a Task 1.4 cut and run through the production extractor at its defaults (LordOfTheOhms'
  etch rule k = 0.7 for the trapezoids): Z0, or Zdiff = 2·Z_odd, ≤ 0.5 %;
- the cache: a hit, a miss, and a miss after a version change (this module's, Coppernicus's, the
  mesher's) or a material change (dielectric εr or tanδ, mask εr or thickness);
- a floating conductor vs the same geometry solved with that conductor's net charge constrained
  explicitly (the conductor as a signal of the (N+1) Maxwell matrix, Q_f = 0 imposed: the Kron
  reduction C_ss − C_sf·C_ff⁻¹·C_fs) on the identical mesh: 1e-9 relative (an exact identity, GC9).

Also: the floating shell of a coax against its closed form, the etch and mask geometry, the coupling
window's growth (spec A9) and its report, the subdivision of non-uniform sections, the wording of the
error estimate, the assumptions, and serial vs parallel extraction.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest
import shapely
from scipy.constants import epsilon_0
from si_refs import lordoftheohms_cases as loo

import coppernicus
from coppernicus.engine import meshing
from coppernicus.engine import synthetic as syn
from coppernicus.engine.si import extract as X
from coppernicus.engine.si import xsection as xs
from coppernicus.engine.si.sections import Cut, CutCopper, CutMask, PathCutter
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.si.xsection import (
    Conductor,
    ConformalCoat,
    CrossSection,
    DielectricBand,
    DomainBox,
    MeshSettings,
    PolygonShape,
    solve,
)
from coppernicus.engine.si.xsection_accuracy import extract as extract_section
from coppernicus.engine.synthetic import IN1, F, SyntheticBoard

pytestmark = pytest.mark.skipif("rust" not in meshing.available(),
                                reason="the rust mesher (coppermesh) is not installed")

PLANE_T_MM = 0.035
GATE_PCT = 0.5
EXACT = 1e-9
REFS = ("GND",)


@pytest.fixture(autouse=True, scope="module")
def _cache_dir(tmp_path_factory):
    """Every default cache of this module lives in a temp dir (never the user's, never the repo)."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(X.CACHE_ENV, str(tmp_path_factory.mktemp("si-cache")))
        yield


def _fresh(tmp_path) -> X.ExtractionCache:
    return X.ExtractionCache(tmp_path / "cache")


# ---- LordOfTheOhms cases as cuts --------------------------------------------------------------------------


def _loo_cut(case: loo.Case) -> Cut:
    """A LordOfTheOhms case as a Task 1.4 cut: its trace(s) (a pair: the line and its partner as a
    neighbour net), the base plane across the window (and the top plane of a stripline, or the coplanar
    grounds), its bands, its mask; the window is LordOfTheOhms' side walls."""
    x = case.loo_domain()["side_wall_x_mm"]
    tb, t, w = case.trace_bottom_mm, case.thickness_mm, case.width_mm
    if case.gap_mm is None:
        line = CutCopper("signal", "S", "F.Cu", -w / 2, w / 2, tb, tb + t)
        copper = []
        outer = w / 2
    else:
        g = case.gap_mm
        line = CutCopper("signal", "P", "F.Cu", -g / 2 - w, -g / 2, tb, tb + t)
        copper = [CutCopper("neighbour", "N", "F.Cu", g / 2, g / 2 + w, tb, tb + t)]
        outer = g / 2 + w
    copper.append(CutCopper("reference", "GND", "In1.Cu", -x, x, -PLANE_T_MM, 0.0))
    if case.top_plane_mm is not None:
        copper.append(CutCopper("reference", "GND", "In2.Cu", -x, x, case.top_plane_mm,
                                case.top_plane_mm + PLANE_T_MM))
    if case.coplanar_gap_mm is not None:
        e = outer + case.coplanar_gap_mm
        copper += [CutCopper("reference", "GND", "F.Cu", -x, -e, tb, tb + t),
                   CutCopper("reference", "GND", "F.Cu", e, x, tb, tb + t)]
    bands = tuple(DielectricBand(b.y0_mm, b.y1_mm, b.eps_r) for b in case.bands)
    masks = (CutMask("F.Mask", case.mask.thickness_mm, case.mask.eps_r),) if case.mask else ()
    return Cut(line, tuple(copper), bands, (-x, x), masks)


def _loo_settings(case: loo.Case) -> X.ExtractorSettings:
    if case.width_top_mm is None:
        return X.ExtractorSettings()
    k = (case.width_mm - case.width_top_mm) / case.thickness_mm
    assert k == pytest.approx(X.LOO_ETCH_TOP_WIDTH_REDUCTION, rel=1e-12)     # the oracle's own rule
    return X.ExtractorSettings(etch_top_width_reduction_mm_per_mm=k)


@pytest.mark.parametrize("case", loo.MASKED + loo.TRAPEZOID, ids=lambda c: c.case_id)
def test_lordoftheohms_mask_and_trapezoid_within_half_a_percent(case, tmp_path):
    e = X.extract_cut(_loo_cut(case), _loo_settings(case), cache=_fresh(tmp_path))
    if case.quantity == "z0":
        z = e.z0_ohm
    else:
        assert e.pair is not None, e.warnings
        z = e.pair.z_diff_ohm
    err = 100.0 * (z / case.z_ohm - 1.0)
    print(f"{case.case_id}: {z:.4f} vs {case.z_ohm:.4f} ohm ({err:+.3f} %), estimate {e.error_text}, "
          f"nodes {e.mesh_nodes}")
    assert abs(err) <= GATE_PCT
    assert e.estimate_reliable and e.within_target
    assert (e.z0_ohm is not None) == (case.quantity == "z0")


def test_the_trapezoid_moves_z_toward_the_narrow_rectangle(tmp_path):
    """The etch is applied: a trapezoid's Z lies between the rectangles of its base and top widths."""
    case = loo.by_id("V7/trapezoid SE (In5)")
    cache = _fresh(tmp_path)
    trap = X.extract_cut(_loo_cut(case), _loo_settings(case), cache=cache).z0_ohm
    rect = X.extract_cut(_loo_cut(case), X.ExtractorSettings(), cache=cache).z0_ohm
    assert rect < trap
    narrow = _loo_cut(case)
    w_top = case.width_top_mm
    narrow = Cut(CutCopper("signal", "S", "F.Cu", -w_top / 2, w_top / 2, narrow.signal.z0_mm,
                           narrow.signal.z1_mm), narrow.copper, narrow.dielectrics, narrow.window_mm)
    assert trap < X.extract_cut(narrow, X.ExtractorSettings(), cache=cache).z0_ohm


# ---- etch and mask geometry -------------------------------------------------------------------------------


def _band_cut(masks=(), extra=(), window=(-2.0, 2.0)) -> Cut:
    """F.Cu line 0.3 × 0.035 on 0.2 mm εr 4.3 over a plane on In1.Cu; a B.Cu trace under 0.2 mm more."""
    line = CutCopper("signal", "S", "F.Cu", -0.15, 0.15, 0.4, 0.435)
    plane = CutCopper("reference", "GND", "In1.Cu", window[0], window[1], 0.165, 0.2)
    bands = (DielectricBand(0.2, 0.4, 4.3, 0.02, "d1"), DielectricBand(0.0, 0.165, 4.3, 0.02, "d2"))
    return Cut(line, (plane,) + tuple(extra), bands, window, tuple(masks))


def _outline(built: X.BuiltSection, name: str):
    c = next(c for c in built.section.conductors if c.name == name)
    return [s.exterior_mm for s in c.shapes]


def test_default_etch_is_the_declared_rectangle():
    built = X.cut_cross_section(_band_cut())
    assert _outline(built, "signal") == [PolygonShape.rectangle(-0.15, 0.15, 0.4, 0.435).exterior_mm]
    assert any("rectangular copper" in a for a in built.assumptions)


def test_trapezoid_etch_geometry():
    k, t = 0.7, 0.035
    under = CutCopper("neighbour", "B", "B.Cu", 0.5, 0.8, -0.035, 0.0)
    inner = CutCopper("neighbour", "I", "In2.Cu", -1.0, -0.6, 0.1, 0.135)
    cut = _band_cut(extra=(under, inner))
    built = X.cut_cross_section(cut, X.ExtractorSettings(etch_top_width_reduction_mm_per_mm=k))
    inset = 0.5 * k * t

    def same(got, want):
        np.testing.assert_allclose(np.array(got), np.array(want), rtol=0, atol=1e-12)

    (top,) = _outline(built, "signal")                       # top layer: wide side at the bottom
    same(top, ((-0.15, 0.4), (0.15, 0.4), (0.15 - inset, 0.435), (-0.15 + inset, 0.435)))
    (bot,) = _outline(built, "neighbour:B")                  # bottom layer: wide side at the top
    same(bot, ((0.5 + inset, -0.035), (0.8 - inset, -0.035), (0.8, 0.0), (0.5, 0.0)))
    (mid,) = _outline(built, "neighbour:I")                  # inner layer: the default, bottom
    same((mid[0], mid[2]), ((-1.0, 0.1), (-0.6 - inset, 0.135)))
    (plane,) = _outline(built, "reference:GND")              # cut by the window on both sides: vertical
    same(plane, PolygonShape.rectangle(-2.0, 2.0, 0.165, 0.2).exterior_mm)
    flipped = X.cut_cross_section(cut, X.ExtractorSettings(etch_top_width_reduction_mm_per_mm=k,
                                                           etch_base_by_layer=(("In2.Cu", "top"),)))
    (mid,) = _outline(flipped, "neighbour:I")
    same((mid[0], mid[2]), ((-1.0 + inset, 0.1), (-0.6, 0.135)))
    assert any("W_top = W − 0.7·T" in a for a in built.assumptions)


def test_etch_keeps_half_a_sliver_and_a_window_edge_vertical():
    sliver = CutCopper("reference", "GND", "F.Cu", 1.0, 1.02, 0.4, 0.435)
    edge = CutCopper("reference", "GND", "F.Cu", 1.5, 2.0, 0.4, 0.435)          # cut by the window at 2.0
    built = X.cut_cross_section(_band_cut(extra=(sliver, edge)),
                                X.ExtractorSettings(etch_top_width_reduction_mm_per_mm=0.7))
    outlines = _outline(built, "reference:GND")
    s = next(o for o in outlines if o[0] == (1.0, 0.4))
    assert s[2][0] - s[3][0] == pytest.approx(0.5 * 0.02, rel=1e-12)
    e = next(o for o in outlines if o[0] == (1.5, 0.4))
    assert e[1] == (2.0, 0.4) and e[2] == (2.0, 0.435) and e[3][0] == pytest.approx(1.5 + 0.5 * 0.7 * 0.035)


def test_conformal_mask_region():
    """Flat layer t over the window plus a coat t on the sides and top of the copper above the surface:
    area W_box·t + 2·t·T (the mitred offset of a rectangle has square corners)."""
    t = 0.01
    built = X.cut_cross_section(_band_cut(masks=(CutMask("F.Mask", t, 3.3), CutMask("B.Mask", None, 3.3))))
    (coat,) = built.section.coats
    assert (coat.side, coat.surface_z_mm, coat.thickness_mm, coat.epsilon_r) == ("top", 0.4, t, 3.3)
    region = dict(xs._prepare(built.section).coats)[coat]
    assert region.area == pytest.approx(4.0 * t + 2 * t * 0.035, rel=1e-9)
    assert any("B.Mask" in w and "not modelled" in w for w in built.warnings)
    bottom = X.cut_cross_section(_band_cut(masks=(CutMask("B.Mask", t, 3.3),)))
    assert bottom.section.coats[0].side == "bottom" and bottom.section.coats[0].surface_z_mm == 0.0
    with pytest.raises(ValueError, match="side"):
        X.cut_cross_section(_band_cut(masks=(CutMask("Mask", t, 3.3),)))


def test_a_mask_lowers_z_and_follows_a_grown_box():
    cut = _band_cut()
    masked = Cut(cut.signal, cut.copper, cut.dielectrics, cut.window_mm, (CutMask("F.Mask", 0.02, 3.5),))
    a = X.cut_cross_section(cut).section
    b = X.cut_cross_section(masked).section
    s = MeshSettings(h_near_mm=0.01)
    assert solve(b, s).c_f_per_m[0, 0] > solve(a, s).c_f_per_m[0, 0]
    from coppernicus.engine.si.xsection_accuracy import enlarged
    big = enlarged(b)
    assert big.coats == b.coats and big.box.x1_mm > b.box.x1_mm


# ---- floating conductors ----------------------------------------------------------------------------------


def _kron(m: np.ndarray, n: int) -> np.ndarray:
    return m[:n, :n] - m[:n, n:] @ np.linalg.solve(m[n:, n:], m[n:, :n])


def _floating_microstrip(role: str) -> CrossSection:
    box = DomainBox(-4.0, 4.0, -0.035, 4.0)
    plane = Conductor("GND", "reference", (PolygonShape.rectangle(-4.0, 4.0, -0.035, 0.0),))
    line = Conductor("S", "signal", (PolygonShape.rectangle(-0.15, 0.15, 0.2, 0.235),))
    other = Conductor("A", "signal", (PolygonShape.rectangle(-0.9, -0.6, 0.2, 0.235),))
    island = Conductor("F", role, (PolygonShape.rectangle(0.3, 0.6, 0.2, 0.235),
                                   PolygonShape.rectangle(0.3, 0.6, 0.1, 0.12)))
    return CrossSection((plane, line, other, island), (DielectricBand(0.0, 0.2, 4.3, 0.02),), box)


def test_floating_conductor_equals_the_explicit_charge_constraint():
    """Gate: the floating island (two pieces, one conductor) vs the same geometry with the island as a
    signal conductor and Q_f = 0 imposed on its (N+1) Maxwell system, on the identical mesh."""
    a = solve(_floating_microstrip("floating"))
    b = solve(_floating_microstrip("signal"), a.settings)
    assert (a.mesh.nodes, a.mesh.triangles) == (b.mesh.nodes, b.mesh.triangles)
    assert a.names == ("S", "A") and a.floating_names == ("F",)
    for got, full in ((a.c_f_per_m, b.c_f_per_m), (a.c0_f_per_m, b.c0_f_per_m)):
        np.testing.assert_allclose(got, _kron(full, 2), rtol=EXACT, atol=0)
    v = -np.linalg.solve(b.c_f_per_m[2:, 2:], b.c_f_per_m[2:, :2])          # V_f per signal volt
    np.testing.assert_allclose(a.floating_potential_v, v, rtol=EXACT, atol=0)
    ct = b.c_tand_f_per_m
    t = np.vstack([np.eye(2), v])
    np.testing.assert_allclose(a.c_tand_f_per_m, t.T @ ct @ t, rtol=1e-8, atol=0)
    assert any("floating" in s for s in a.assumptions)


def test_floating_copper_of_a_cut_through_the_production_builder():
    """The same gate through Task 1.4's cut: net-less copper (two islands) vs the islands as neighbour
    nets, Kron-reduced; a floating island cut by the window is held at 0 V."""
    left = CutCopper("floating", "", "F.Cu", -0.8, -0.5, 0.4, 0.435)
    right = CutCopper("floating", "", "F.Cu", 0.5, 0.8, 0.4, 0.435)
    clipped = CutCopper("floating", "", "F.Cu", 1.6, 2.0, 0.4, 0.435)
    built = X.cut_cross_section(_band_cut(extra=(left, right, clipped)))
    assert built.floating == ("floating:1", "floating:2") and built.held == ("held:floating 3",)
    named = _band_cut(extra=(CutCopper("neighbour", "L", "F.Cu", -0.8, -0.5, 0.4, 0.435),
                             CutCopper("neighbour", "R", "F.Cu", 0.5, 0.8, 0.4, 0.435), clipped))
    ref = X.cut_cross_section(named)
    a = solve(built.section)
    b = solve(ref.section, a.settings)
    assert b.names == ("signal", "neighbour:L", "neighbour:R")
    np.testing.assert_allclose(a.c_f_per_m, _kron(b.c_f_per_m, 1), rtol=EXACT, atol=0)
    np.testing.assert_allclose(a.c0_f_per_m, _kron(b.c0_f_per_m, 1), rtol=EXACT, atol=0)


def _ring(r, n=720):
    return tuple((r * math.cos(2 * math.pi * k / n), r * math.sin(2 * math.pi * k / n)) for k in range(n))


def test_coax_with_a_floating_shell_matches_its_closed_form():
    """C = 2πε / (ln(r1/a) + ln(b/r2)): the shell is charge-neutral, two coaxes in series."""
    a, r1, r2, b, er = 0.2, 0.45, 0.55, 1.0, 4.3
    sec = CrossSection((Conductor("in", "signal", (PolygonShape(_ring(a)),)),
                        Conductor("shell", "floating", (PolygonShape(_ring(r2), (_ring(r1),)),)),
                        Conductor("out", "reference", (PolygonShape(_ring(1.2), (_ring(b),)),))),
                       (DielectricBand(-2.0, 2.0, er),), DomainBox(-1.5, 1.5, -1.5, 1.5))
    ex = extract_section(sec)
    exact = 2 * math.pi * epsilon_0 * er / (math.log(r1 / a) + math.log(b / r2))
    err = 100.0 * abs(ex.c_f_per_m[0, 0] / exact - 1.0)
    print(f"coax with floating shell: {err:.4f} % (estimate {ex.error_estimate_pct:.3g} %)")
    assert err <= GATE_PCT


# ---- cache ------------------------------------------------------------------------------------------------


CHEAP = X.ExtractorSettings(mesh=MeshSettings(h_near_mm=0.02))


def _materials_cut(er=4.3, tand=0.02, mask_er=3.3, mask_t=0.01, net="S") -> Cut:
    c = _band_cut()
    bands = (DielectricBand(0.2, 0.4, er, tand, "d1"), DielectricBand(0.0, 0.165, 4.3, 0.02, "d2"))
    line = CutCopper("signal", net, "F.Cu", -0.15, 0.15, 0.4, 0.435)
    return Cut(line, c.copper, bands, c.window_mm, (CutMask("F.Mask", mask_t, mask_er),))


def test_cache_miss_then_memory_and_disk_hits(tmp_path):
    cache = _fresh(tmp_path)
    first = X.extract_cut(_materials_cut(), CHEAP, cache=cache)
    assert not first.from_cache and cache.stats["misses"] == 1 and cache.stats["writes"] == 1
    again = X.extract_cut(_materials_cut(), CHEAP, cache=cache)
    assert again.from_cache and cache.stats["memory_hits"] == 1
    other = _fresh(tmp_path)                                   # a new process: the disk copy
    disk = X.extract_cut(_materials_cut(), CHEAP, cache=other)
    assert disk.from_cache and other.stats["disk_hits"] == 1 and other.stats["misses"] == 0
    for got in (again, disk):
        for k in ("c_f_per_m", "c0_f_per_m", "l_h_per_m", "c_tand_f_per_m"):
            assert np.array_equal(getattr(got, k), getattr(first, k))
        assert (got.z_line_ohm, got.estimate_pct, got.assumptions, got.warnings) == \
            (first.z_line_ohm, first.estimate_pct, first.assumptions, first.warnings)
    files = list((tmp_path / "cache").rglob("*.json"))
    assert [f.stem for f in files] == [first.cache_key]
    assert json.loads(files[0].read_text())["key"] == first.cache_key


def test_cache_hit_carries_the_current_line_net(tmp_path):
    cache = _fresh(tmp_path)
    X.extract_cut(_materials_cut(net="A"), CHEAP, cache=cache)
    hit = X.extract_cut(_materials_cut(net="B"), CHEAP, cache=cache)
    assert hit.from_cache and hit.nets[0] == "B"


@pytest.mark.parametrize("change", ["extractor", "coppernicus", "mesher"])
def test_cache_misses_after_a_version_change(change, tmp_path, monkeypatch):
    cache = _fresh(tmp_path)
    X.extract_cut(_materials_cut(), CHEAP, cache=cache)
    if change == "extractor":
        monkeypatch.setattr(X, "EXTRACTOR_VERSION", X.EXTRACTOR_VERSION + "-next")
    elif change == "coppernicus":
        monkeypatch.setattr(coppernicus, "__version__", coppernicus.__version__ + ".post1")
    else:
        version = X.mesher_session.version
        monkeypatch.setattr(X.mesher_session, "version", lambda name: f"{version(name)}-next")
    e = X.extract_cut(_materials_cut(), CHEAP, cache=cache)
    assert not e.from_cache and cache.stats["misses"] == 2


@pytest.mark.parametrize("change", [dict(er=4.5), dict(tand=0.01), dict(mask_er=3.8), dict(mask_t=0.02)],
                         ids=["dielectric er", "dielectric tand", "mask er", "mask thickness"])
def test_cache_misses_after_a_material_change(change, tmp_path):
    cache = _fresh(tmp_path)
    base = X.extract_cut(_materials_cut(), CHEAP, cache=cache)
    e = X.extract_cut(_materials_cut(**change), CHEAP, cache=cache)
    assert not e.from_cache and e.cache_key != base.cache_key
    which = "c_tand_f_per_m" if "tand" in change else "c_f_per_m"         # tanδ changes C_tand, not C
    assert getattr(e, which)[0, 0] != getattr(base, which)[0, 0]


def test_cache_misses_on_settings_that_change_the_solve(tmp_path):
    cut = _materials_cut()
    keys = {X.cache_key(cut, s) for s in (CHEAP, X.ExtractorSettings(),
                                          X.ExtractorSettings(etch_top_width_reduction_mm_per_mm=0.7),
                                          X.ExtractorSettings(control=X.ErrorControl(target_error_pct=1.0)))}
    assert len(keys) == 4
    # rectangles: the etch base rule changes nothing, nor do the channel-level options
    assert X.cache_key(cut, X.ExtractorSettings(etch_inner_base="top", kb_limit=1e-2)) == \
        X.cache_key(cut, X.ExtractorSettings())


def test_a_corrupt_cache_entry_is_a_miss(tmp_path):
    cache = _fresh(tmp_path)
    e = X.extract_cut(_materials_cut(), CHEAP, cache=cache)
    path = next((tmp_path / "cache").rglob("*.json"))
    path.write_text("{not json")
    other = _fresh(tmp_path)
    again = X.extract_cut(_materials_cut(), CHEAP, cache=other)
    assert not again.from_cache and other.stats["misses"] == 1
    assert np.array_equal(again.c_f_per_m, e.c_f_per_m)
    assert json.loads(path.read_text())["key"] == e.cache_key


def test_cache_location(monkeypatch, tmp_path):
    monkeypatch.setenv(X.CACHE_ENV, str(tmp_path / "here"))
    assert X.default_cache_dir() == tmp_path / "here"
    assert X.default_cache().directory == tmp_path / "here" / X.CACHE_SUBDIR
    monkeypatch.delenv(X.CACHE_ENV)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    for platform, expect in (("darwin", tmp_path / "Library" / "Caches" / "Coppernicus"),
                             ("linux", tmp_path / ".cache" / "coppernicus")):
        monkeypatch.setattr(X.sys, "platform", platform)
        monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
        assert X.default_cache_dir() == expect
    repo = Path(__file__).resolve().parents[1]
    assert repo not in X.default_cache_dir().parents


# ---- channels: window growth (spec A9) --------------------------------------------------------------------


def _channel(board, window_mm=None, settings=None, cache=None, refs=REFS, workers=1):
    g = net_graph(board, "SIG")
    path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)
    return X.extract_channel(board, g, path, refs, syn.si_materials(), window_mm=window_mm,
                             settings=settings, cache=cache, workers=workers)


def _tiles(ch: X.ChannelExtraction):
    """The segments cover every section exactly, in path order."""
    for s in ch.sections.sections:
        mine = [g for g in ch.segments if g.section == s.index]
        assert mine[0].start_mm == pytest.approx(s.start_mm, abs=1e-9)
        assert mine[-1].end_mm == pytest.approx(s.end_mm, abs=1e-9)
        for a, b in zip(mine, mine[1:]):
            assert a.end_mm == pytest.approx(b.start_mm, abs=1e-12)


@pytest.fixture(scope="module")
def neighbour_07(tmp_path_factory):
    return _channel(syn.neighbour_board(), 0.7, cache=X.ExtractionCache(tmp_path_factory.mktemp("n07")))


def test_window_grows_until_a_cut_neighbour_is_inside(neighbour_07):
    ch = neighbour_07
    _tiles(ch)
    near = [s for s in ch.segments if s.start_mm >= 9.8 and s.end_mm <= 30.2]       # AGG: 10 to 30 mm
    far = [s for s in ch.segments if s.end_mm <= 9.9 or s.start_mm >= 30.1]
    assert near and far
    for s in near:
        assert s.window_mm == pytest.approx(1.4) and s.default_window_mm == pytest.approx(0.7)
        assert any("AGG" in r and "cut by the 0.7 mm window" in r for r in s.window_reasons)
        assert "neighbour:AGG" in s.extraction.names and not s.extraction.held
    for s in far:
        assert s.window_mm == pytest.approx(0.7) and not s.window_reasons
    kinds = {i.kind for i in ch.issues}
    assert "window_edge" not in kinds and X.WINDOW_CAP not in kinds      # Task 1.4's issue is resolved


def test_window_cap_holds_a_cut_neighbour_at_zero_volts():
    ch = _channel(syn.neighbour_board(), 0.7, settings=X.ExtractorSettings(max_window_factor=1.0))
    caps = [i for i in ch.issues if i.kind == X.WINDOW_CAP]
    assert caps and all("maximum window 0.7 mm" in i.message for i in caps)
    held = [s for s in ch.segments if s.extraction.held]
    assert held
    for s in held:
        kb = dict(s.extraction.kb)["held:AGG"]
        assert kb > 1e-3                                       # AGG 0.175 mm away couples strongly
        assert any("held:AGG" in b for b in s.blocking) and not s.within_target


def test_window_grows_for_a_neighbour_coupling_beyond_it(tmp_path):
    """AGG lies entirely beyond a 0.5 mm window: the probe of the doubled cut finds Kb ≥ 1e-3 and the
    window doubles; the probe agrees with the extraction at the grown window (same Maxwell element)."""
    cache = _fresh(tmp_path)
    ch = _channel(syn.neighbour_board(), 0.5, cache=cache)
    _tiles(ch)
    assert ch.counts["probes"] >= 1
    for s in ch.segments:
        assert s.window_mm == pytest.approx(1.0)
        assert any("couples into the line" in r and "AGG Kb" in r for r in s.window_reasons)
    mid = next(s for s in ch.segments if s.uniform and 10.0 <= s.start_mm and s.end_mm <= 30.0)
    kb_extracted = dict(mid.extraction.kb)["neighbour:AGG"]
    cutter = PathCutter(syn.neighbour_board(), *_path(syn.neighbour_board()), REFS, syn.si_materials())
    probe = X.probe_beyond(cutter.cut(20.0, 1.0), (-0.5, 0.5), cache=cache)
    assert probe["AGG"] >= X.DEFAULT_KB_LIMIT
    assert probe["AGG"] == pytest.approx(kb_extracted, rel=0.05)


def test_probe_decides_beyond_per_island(tmp_path):
    """A neighbour via whose pad straddles the inner window's edge and whose barrel lies beyond it is one
    island, not beyond (no touching conductors in the probe); a separate island of the net is beyond."""
    pad = CutCopper("neighbour", "V", "F.Cu", 0.9, 1.3, 0.4, 0.435)
    barrel = CutCopper("neighbour", "V", "", 1.05, 1.15, 0.25, 0.435)
    cut = _band_cut(extra=(pad, barrel), window=(-2.0, 2.0))
    assert X.probe_beyond(cut, (-1.0, 1.0), CHEAP, cache=_fresh(tmp_path)) == {}
    far = CutCopper("neighbour", "V", "F.Cu", 1.5, 1.7, 0.4, 0.435)
    kb = X.probe_beyond(_band_cut(extra=(pad, barrel, far), window=(-2.0, 2.0)), (-1.0, 1.0), CHEAP,
                        cache=_fresh(tmp_path))
    assert set(kb) == {"V"} and 0 < kb["V"] < 1


def _path(board):
    g = net_graph(board, "SIG")
    return g, g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)


def _far_neighbour_board(y_agg):
    b = SyntheticBoard("si_far_neighbour", syn.si_stackup())
    b.square_pad("U1", "1", "SIG", 0.0, 0.0, 0.6, value="DRIVER")
    b.square_pad("U2", "1", "SIG", 20.0, 0.0, 0.6, value="RECEIVER")
    b.track("SIG", F, 0.35, (0.0, 0.0), (20.0, 0.0))
    b.track("AGG", F, 0.35, (-1.0, y_agg), (21.0, y_agg))
    b.zone("GND", IN1, shapely.box(-5.0, -8.0, 25.0, 8.0))
    return b.snapshot()


def test_a_weak_neighbour_beyond_the_window_is_reported_not_grown(tmp_path):
    ch = _channel(_far_neighbour_board(4.5), 2.5, cache=_fresh(tmp_path))
    (seg,) = ch.segments
    assert seg.window_mm == pytest.approx(2.5) and not seg.window_reasons
    assert seg.next_neighbour == "AGG" and 0 < seg.next_kb < X.DEFAULT_KB_LIMIT
    assert ch.summary()["segments"][0]["next_kb"] == seg.next_kb


def _reference_beyond_board():
    """The line over a narrow In1.Cu GND strip (±2 mm), and an F.Cu GND zone from y = 4 to 10."""
    b = SyntheticBoard("si_reference_beyond", syn.si_stackup())
    b.square_pad("U1", "1", "SIG", 0.0, 0.0, 0.6, value="DRIVER")
    b.square_pad("U2", "1", "SIG", 20.0, 0.0, 0.6, value="RECEIVER")
    b.track("SIG", F, 0.35, (0.0, 0.0), (20.0, 0.0))
    b.zone("GND", IN1, shapely.box(-5.0, -2.0, 25.0, 2.0))
    b.zone("GND", F, shapely.box(-5.0, 4.0, 25.0, 10.0))
    return b.snapshot()


def test_window_grows_when_the_doubled_cut_brings_reference_to_a_side_wall(tmp_path):
    ch = _channel(_reference_beyond_board(), 3.0, cache=_fresh(tmp_path))
    (seg,) = ch.segments
    assert seg.window_mm == pytest.approx(6.0)
    assert any("reference copper reaches a side wall of the 6 mm window" in r for r in seg.window_reasons)


def test_a_reference_reaching_no_side_wall_is_judged_by_the_decay_test(tmp_path):
    """Microstrip: the plane (±5 mm) reaches no wall of the 6 mm window nor of the 12 mm one: no growth;
    Task 0.3b's decay test judges it (not weak here), and the ruling is in the assumptions."""
    ch = _channel(syn.microstrip_board(), cache=_fresh(tmp_path))
    (seg,) = ch.segments
    assert seg.window_mm == pytest.approx(6.0) and not seg.window_reasons
    assert not seg.extraction.weak_reference and seg.within_target
    assert any("decay test" in a and "ruling" in a for a in ch.assumptions)


# ---- channels: subdivision, wording, cache, parallel ------------------------------------------------------


@pytest.fixture(scope="module")
def neighbour_default(tmp_path_factory):
    return _channel(syn.neighbour_board(), cache=X.ExtractionCache(tmp_path_factory.mktemp("nd")))


def test_non_uniform_sections_are_split_to_the_target(neighbour_default):
    ch = neighbour_default
    _tiles(ch)
    limit = X.DEFAULT_VARIATION_SHARE * ch.settings.control.target_error_pct
    split = [s for s in ch.segments if not s.uniform]
    assert split and all(s.depth >= 1 for s in split)
    cutter = PathCutter(syn.neighbour_board(), *_path(syn.neighbour_board()), REFS, syn.si_materials())
    for s in ch.segments:
        if s.uniform:
            assert s.variation_pct is None
            continue
        assert s.variation_pct <= limit
        assert s.cut_keys[1] == cutter.cut(0.5 * (s.start_mm + s.end_mm), s.window_mm).key
        assert s.error_estimate_pct == pytest.approx(s.extraction.estimate_pct + s.variation_pct, rel=1e-12)
    assert ch.within_target


def test_subdivision_limit_is_reported_and_carried_in_the_estimate(tmp_path):
    """Stripline lines over the via clearance holes vary by percents over 0.03-0.1 mm: split down to the
    length limit, then reported (one issue per section) and added to the segment's estimate."""
    ch = _channel(syn.stripline_board(), cache=_fresh(tmp_path))
    _tiles(ch)
    limit = X.DEFAULT_VARIATION_SHARE * ch.settings.control.target_error_pct
    issues = [i for i in ch.issues if i.kind == X.SUBDIVISION_LIMIT]
    assert issues and len({i.section for i in issues}) == len(issues)
    over = [s for s in ch.segments if s.variation_pct is not None and s.variation_pct > limit]
    assert over and {s.section for s in over} == {i.section for i in issues}
    for s in over:
        assert s.length_mm < 2 * X.DEFAULT_MIN_SEGMENT_MM or s.depth == X.DEFAULT_MAX_SUBDIVISION_DEPTH
        assert not s.within_target
    long = max(ch.segments, key=lambda s: s.length_mm)
    assert long.uniform and long.within_target and long.layer == "In2.Cu"


def test_no_reference_is_shown_without_an_estimate(tmp_path):
    ch = _channel(syn.no_reference_board(), cache=_fresh(tmp_path))
    gap = [s for s in ch.segments if s.extraction.no_reference]
    assert gap
    for s in gap:
        assert s.error_text == X.NO_RELIABLE_ESTIMATE and s.error_estimate_pct is None
        assert s.extraction.error_text == X.NO_RELIABLE_ESTIMATE and s.extraction.z_line_ohm is None
        assert "no reference" in s.blocking and not s.within_target
    assert any(i.kind == X.NO_REFERENCE for i in ch.issues)


def test_a_reliable_estimate_carries_its_validation_scope(neighbour_default):
    seg = neighbour_default.segments[0]
    assert seg.estimate_reliable
    assert "validated ≥ 0.648" in seg.error_text and "same-box discretisation" in seg.error_text
    a = seg.extraction.assumptions
    assert any("0.648" in s and "same box's discretisation" in s and "masks, trapezoids" in s for s in a)
    assert any("Kb_j = ¼(|C_0j|/C_00 + |C0_0j|/C0_00)" in s for s in a)


def test_the_variation_is_named_in_a_split_segments_error_text(neighbour_default):
    split = next(s for s in neighbour_default.segments if s.variation_pct is not None)
    assert "validated ≥ 0.648" in split.error_text and "variation along the segment" in split.error_text
    whole = next(s for s in neighbour_default.segments if s.uniform)
    assert "variation" not in whole.error_text


def test_a_window_check_that_fails_is_an_issue_not_an_abort(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise ValueError("conductors touch")
    monkeypatch.setattr(X, "probe_beyond", refuse)
    ch = _channel(syn.neighbour_board(), 0.5, cache=_fresh(tmp_path))
    failed = [i for i in ch.issues if i.kind == X.WINDOW_FAILED]
    assert failed and all("conductors touch" in i.message for i in failed)
    _tiles(ch)
    for s in ch.segments:
        assert s.extraction is not None and s.window_mm == pytest.approx(0.5)
        assert "coupling window not checked" in s.blocking and not s.within_target


def test_warm_cache_solves_nothing_and_gives_the_same_segments(neighbour_default):
    cold = neighbour_default
    again = _channel(syn.neighbour_board(), cache=X.ExtractionCache(memory=False, disk=False))
    assert again.counts["solves"] == cold.counts["solves"] > 0     # a cache that stores nothing solves again
    ch = _channel(syn.neighbour_board(), cache=_shared(cold))
    assert ch.counts["solves"] == 0 and ch.counts["probes"] == 0
    for a, b in zip(cold.segments, ch.segments):
        assert (a.start_mm, a.end_mm, a.cut_keys) == (b.start_mm, b.end_mm, b.cut_keys)
        assert np.array_equal(a.extraction.c_f_per_m, b.extraction.c_f_per_m)


def _shared(ch: X.ChannelExtraction) -> X.ExtractionCache:
    cache = X.ExtractionCache(memory=True, disk=False)
    for e in ch.cuts.values():
        cache.put(e.cache_key, e.to_json())
    return cache


def test_parallel_extraction_gives_the_serial_results(neighbour_default, tmp_path):
    par = _channel(syn.neighbour_board(), cache=_fresh(tmp_path), workers=2)
    assert par.counts["solves"] == neighbour_default.counts["solves"]
    assert any("parallel" in a for a in par.assumptions)
    for a, b in zip(neighbour_default.segments, par.segments):
        assert a.cut_keys == b.cut_keys
        assert np.array_equal(a.extraction.c_f_per_m, b.extraction.c_f_per_m)
        assert np.array_equal(a.extraction.c0_f_per_m, b.extraction.c0_f_per_m)


def test_settings_are_validated():
    for bad in (dict(etch_top_width_reduction_mm_per_mm=-0.1), dict(etch_inner_base="middle"),
                dict(kb_limit=0.0), dict(max_window_factor=0.5), dict(min_segment_mm=0.0),
                dict(variation_share=1.5), dict(etch_base_by_layer=(("In1.Cu", "side"),))):
        with pytest.raises(ValueError):
            X.ExtractorSettings(**bad)
    with pytest.raises(ValueError, match="workers"):
        _channel(syn.microstrip_board(), workers=0)


def test_round_trip_of_a_cut_extraction_is_exact(tmp_path):
    e = X.extract_cut(_materials_cut(), CHEAP, cache=_fresh(tmp_path))
    back = X.CutExtraction.from_json(json.loads(json.dumps(e.to_json())), from_cache=False)
    for k in e.__dataclass_fields__:
        a, b = getattr(e, k), getattr(back, k)
        assert np.array_equal(a, b) if isinstance(a, np.ndarray) else a == b, k


def test_conformal_coat_must_be_inside_the_box():
    sec = CrossSection((Conductor("S", "signal", (PolygonShape.rectangle(-0.1, 0.1, 0.2, 0.235),)),),
                       (DielectricBand(0.0, 0.2, 4.3),), DomainBox(-1, 1, -0.5, 1),
                       (ConformalCoat(2.0, "top", 0.01, 3.3),))
    with pytest.raises(ValueError, match="inside the domain box"):
        solve(sec)
