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

import dataclasses
import hashlib
import json
import math
import os
import time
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
from coppernicus.engine.si.loss import SkinNotApplicable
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
    # the oracle's own rule; one subtraction and one division of mm values: 1e-12 relative is rounding only
    assert k == pytest.approx(X.LOO_ETCH_TOP_WIDTH_REDUCTION, rel=1e-12, abs=0.0)
    return X.ExtractorSettings(etch_top_width_reduction_mm_per_mm=k)


@pytest.mark.parametrize("case", loo.MASKED + loo.TRAPEZOID, ids=lambda c: c.case_id)
def test_lordoftheohms_mask_and_trapezoid_within_half_a_percent(case, tmp_path, si_row):
    e = X.extract_cut(_loo_cut(case), _loo_settings(case), cache=_fresh(tmp_path))
    if case.quantity == "z0":
        z = e.z0_ohm
    else:
        assert e.pair is not None, e.warnings
        z = e.pair.z_diff_ohm
    err = 100.0 * (z / case.z_ohm - 1.0)
    print(f"{case.case_id}: {z:.4f} vs {case.z_ohm:.4f} ohm ({err:+.3f} %), estimate {e.error_text}, "
          f"nodes {e.mesh_nodes}")
    si_row("1.5-lordoftheohms", abs(err), GATE_PCT, case=case.case_id)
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


def _key_oriented(cut: Cut) -> Cut:
    """``cut``, checked to be in the orientation its key stands for: cut_cross_section builds a cut in
    that orientation (a mirror-keyed one mirrored), so a test of its geometry writes the cut so."""
    assert not cut.key_is_mirror, "write the test's cut in its key's orientation (Cut.oriented)"
    return cut


def test_trapezoid_etch_geometry():
    k, t = 0.7, 0.035
    under = CutCopper("neighbour", "B", "B.Cu", -0.8, -0.5, -0.035, 0.0)
    inner = CutCopper("neighbour", "I", "In2.Cu", 0.6, 1.0, 0.1, 0.135)
    cut = _key_oriented(_band_cut(extra=(under, inner)))
    built = X.cut_cross_section(cut, X.ExtractorSettings(etch_top_width_reduction_mm_per_mm=k))
    mirrored = X.cut_cross_section(cut.mirror(), X.ExtractorSettings(etch_top_width_reduction_mm_per_mm=k))
    assert mirrored.section == built.section                  # the mirror image: built in the key's
    inset = 0.5 * k * t

    def same(got, want):
        np.testing.assert_allclose(np.array(got), np.array(want), rtol=0, atol=1e-12)

    (top,) = _outline(built, "signal")                       # top layer: wide side at the bottom
    same(top, ((-0.15, 0.4), (0.15, 0.4), (0.15 - inset, 0.435), (-0.15 + inset, 0.435)))
    (bot,) = _outline(built, "neighbour:B")                  # bottom layer: wide side at the top
    same(bot, ((-0.8 + inset, -0.035), (-0.5 - inset, -0.035), (-0.5, 0.0), (-0.8, 0.0)))
    (mid,) = _outline(built, "neighbour:I")                  # inner layer: the default, bottom
    same((mid[0], mid[2]), ((0.6, 0.1), (1.0 - inset, 0.135)))
    (plane,) = _outline(built, "reference:GND")              # cut by the window on both sides: vertical
    same(plane, PolygonShape.rectangle(-2.0, 2.0, 0.165, 0.2).exterior_mm)
    flipped = X.cut_cross_section(cut, X.ExtractorSettings(etch_top_width_reduction_mm_per_mm=k,
                                                           etch_base_by_layer=(("In2.Cu", "top"),)))
    (mid,) = _outline(flipped, "neighbour:I")
    same((mid[0], mid[2]), ((0.6 + inset, 0.1), (1.0, 0.135)))
    assert any("W_top = W − 0.7·T" in a for a in built.assumptions)


def test_etch_keeps_half_a_sliver_and_a_window_edge_vertical():
    sliver = CutCopper("reference", "GND", "F.Cu", -1.02, -1.0, 0.4, 0.435)
    edge = CutCopper("reference", "GND", "F.Cu", -2.0, -1.5, 0.4, 0.435)        # cut by the window at -2.0
    built = X.cut_cross_section(_key_oriented(_band_cut(extra=(sliver, edge))),
                                X.ExtractorSettings(etch_top_width_reduction_mm_per_mm=0.7))
    outlines = _outline(built, "reference:GND")
    s = next(o for o in outlines if o[0] == (-1.02, 0.4))
    # coordinates of the built outline, a few float operations each: 1e-12 relative (rounding only)
    assert s[2][0] - s[3][0] == pytest.approx(0.5 * 0.02, rel=1e-12, abs=0.0)
    e = next(o for o in outlines if o[0] == (-2.0, 0.4))
    assert e[3] == (-2.0, 0.435) and e[1] == (-1.5, 0.4)                     # the window's edge: vertical
    assert e[2][0] == pytest.approx(-1.5 - 0.5 * 0.7 * 0.035, rel=1e-12, abs=0.0)     # as above


def test_conformal_mask_region():
    """Flat layer t over the window plus a coat t on the sides and top of the copper above the surface:
    area W_box·t + 2·t·T (the mitred offset of a rectangle has square corners)."""
    t = 0.01
    built = X.cut_cross_section(_band_cut(masks=(CutMask("F.Mask", t, 3.3), CutMask("B.Mask", None, 3.3))))
    (coat,) = built.section.coats
    assert (coat.side, coat.surface_z_mm, coat.thickness_mm, coat.epsilon_r) == ("top", 0.4, t, 3.3)
    region = dict(xs._prepare(built.section).coats)[coat]
    # a shapely area of rectangles (unions, no curves): 1e-9 relative covers its float sums on every OS
    assert region.area == pytest.approx(4.0 * t + 2 * t * 0.035, rel=1e-9, abs=0.0)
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


def test_floating_conductor_equals_the_explicit_charge_constraint(si_row):
    """Gate: the floating island (two pieces, one conductor) vs the same geometry with the island as a
    signal conductor and Q_f = 0 imposed on its (N+1) Maxwell system, on the identical mesh."""
    si_row("1.5-floating", case="a two-piece floating island, the identical mesh")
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
    clipped = CutCopper("floating", "", "F.Cu", -2.0, -1.6, 0.4, 0.435)
    built = X.cut_cross_section(_key_oriented(_band_cut(extra=(left, right, clipped))))
    assert built.floating == ("floating:2", "floating:3") and built.held == ("held:floating 1",)
    named = _band_cut(extra=(CutCopper("neighbour", "L", "F.Cu", -0.8, -0.5, 0.4, 0.435),
                             CutCopper("neighbour", "R", "F.Cu", 0.5, 0.8, 0.4, 0.435), clipped))
    ref = X.cut_cross_section(_key_oriented(named))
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


def test_cache_miss_then_memory_and_disk_hits(tmp_path, si_row):
    si_row("1.5-cache", case="a miss, then a memory and a disk hit")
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
def test_cache_misses_after_a_version_change(change, tmp_path, monkeypatch, si_row):
    si_row("1.5-cache", case=f"a {change} version change")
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
def test_cache_misses_after_a_material_change(change, tmp_path, si_row):
    si_row("1.5-cache", case="a material change")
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


def _channel(board, window_mm=None, settings=None, cache=None, refs=REFS, workers=1, **options):
    g = net_graph(board, "SIG")
    path = g.path(g.pad_nodes("U1", "1")[0].id, g.pad_nodes("U2", "1")[0].id)
    return X.extract_channel(board, g, path, refs, syn.si_materials(), window_mm=window_mm,
                             settings=settings, cache=cache, workers=workers, **options)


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
        # the default window (30 h) and its doubling: products of mm values, 1e-12 relative (rounding only)
        assert s.window_mm == pytest.approx(1.4, rel=1e-12, abs=0.0)
        assert s.default_window_mm == pytest.approx(0.7, rel=1e-12, abs=0.0)
        assert any("AGG" in r and "cut by the 0.7 mm window" in r for r in s.window_reasons)
        assert "neighbour:AGG" in s.extraction.names and not s.extraction.held
    for s in far:
        assert s.window_mm == pytest.approx(0.7, rel=1e-12, abs=0.0) and not s.window_reasons    # as above
    kinds = {i.kind for i in ch.issues}
    assert "window_edge" not in kinds and X.WINDOW_CAP not in kinds      # Task 1.4's issue is resolved


def test_window_cap_holds_a_cut_neighbour_at_zero_volts():
    ch = _channel(syn.neighbour_board(), 0.7, settings=X.ExtractorSettings(max_window_factor=1.0))
    caps = [i for i in ch.issues if i.kind == X.WINDOW_CAP]
    assert caps and all("maximum window 0.7 mm" in i.message for i in caps)
    assert ch.counts["window_capped_sections"] == len({s.section for s in ch.segments})     # 1 ×: all
    held = [s for s in ch.segments if s.extraction.held]
    assert held
    for s in held:
        kb = dict(s.extraction.kb)["held:AGG"]
        assert kb > 1e-3                                       # AGG 0.175 mm away couples strongly
        assert any("held:AGG" in b for b in s.blocking) and not s.within_target


def test_window_grows_for_a_neighbour_coupling_beyond_it(tmp_path):
    """AGG lies entirely beyond a 0.5 mm window: the probe of the doubled cut finds Kb ≥ 1e-3 and the
    window doubles; the probe agrees with the extraction at the grown window (same Maxwell element): it is
    that extraction's coarsest (4h) level exactly, so it differs from the extrapolated Kb by exactly the
    4h level's difference from the extrapolated value (M1 review A, M9: no invented tolerance)."""
    cache = _fresh(tmp_path)
    ch = _channel(syn.neighbour_board(), 0.5, cache=cache)
    _tiles(ch)
    assert ch.counts["probes"] >= 1
    for s in ch.segments:
        assert s.window_mm == pytest.approx(1.0, rel=1e-12, abs=0.0)       # a doubled window: rounding only
        assert any("couples into the line" in r and "AGG Kb" in r for r in s.window_reasons)
    mid = next(s for s in ch.segments if s.uniform and 10.0 <= s.start_mm and s.end_mm <= 30.0)
    kb_extracted = dict(mid.extraction.kb)["neighbour:AGG"]
    cutter = PathCutter(syn.neighbour_board(), *_path(syn.neighbour_board()), REFS, syn.si_materials())
    doubled = cutter.cut(20.0, 1.0)
    assert doubled.key == mid.cut_keys[1]                     # the segment's own cut
    probe = X.probe_beyond(doubled, (-0.5, 0.5), cache=cache)
    assert probe["AGG"] >= X.DEFAULT_KB_LIMIT
    settings = X.ExtractorSettings()
    ex = extract_section(X.cut_cross_section(doubled, settings).section, settings.mesh, settings.control)
    j = ex.names.index("neighbour:AGG")
    kb_4h = X._kb(ex.levels[0].c_f_per_m, ex.levels[0].c0_f_per_m, j)
    # the same matrices through the same function (the cache's float round trip at most): EXACT relative
    assert X._kb(ex.c_f_per_m, ex.c0_f_per_m, j) == pytest.approx(kb_extracted, rel=EXACT, abs=0.0)
    assert probe["AGG"] == pytest.approx(kb_4h, rel=EXACT, abs=0.0)
    print(f"probe Kb {probe['AGG']:.6g} = the 4h level; extrapolated {kb_extracted:.6g} "
          f"({100 * (probe['AGG'] / kb_extracted - 1):.3g} %: the 4h level's discretisation)")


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
    assert seg.window_mm == pytest.approx(2.5, rel=1e-12, abs=0.0) and not seg.window_reasons     # given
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
    assert seg.window_mm == pytest.approx(6.0, rel=1e-12, abs=0.0)            # 3 mm doubled: rounding only
    assert any("reference copper reaches a side wall of the 6 mm window" in r for r in seg.window_reasons)


def test_a_reference_reaching_no_side_wall_is_judged_by_the_decay_test(tmp_path):
    """Microstrip: the plane (±5 mm) reaches no wall of the 6 mm window nor of the 12 mm one: no growth;
    Task 0.3b's decay test judges it (not weak here), and the ruling is in the assumptions."""
    ch = _channel(syn.microstrip_board(), cache=_fresh(tmp_path))
    (seg,) = ch.segments
    assert seg.window_mm == pytest.approx(6.0, rel=1e-12, abs=0.0) and not seg.window_reasons   # 30 h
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
        # one sum, as the code makes it: 1e-12 relative (rounding only)
        assert s.error_estimate_pct == pytest.approx(s.extraction.estimate_pct + s.variation_pct, rel=1e-12,
                                                     abs=0.0)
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
    factor = f"validated ≥ {X.VALIDATED_ESTIMATE_FACTOR:g}"
    assert factor in seg.error_text and "same-box discretisation" in seg.error_text
    a = seg.extraction.assumptions
    assert any(f"{X.VALIDATED_ESTIMATE_FACTOR:g}" in s and "same box's discretisation" in s and "masks" in s
               for s in a)
    assert any("Kb_j = ¼(|C_0j|/C_00 + |C0_0j|/C0_00)" in s for s in a)


def test_the_variation_is_named_in_a_split_segments_error_text(neighbour_default):
    split = next(s for s in neighbour_default.segments if s.variation_pct is not None)
    assert f"validated ≥ {X.VALIDATED_ESTIMATE_FACTOR:g}" in split.error_text
    assert "variation along the segment" in split.error_text
    whole = next(s for s in neighbour_default.segments if s.uniform)
    assert "variation" not in whole.error_text


def test_a_window_check_that_fails_is_an_issue_not_an_abort(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise ValueError("conductors touch")
    monkeypatch.setattr(X, "_probe_job", refuse)                 # the probe's solve (serial: this process)
    ch = _channel(syn.neighbour_board(), 0.5, cache=_fresh(tmp_path))
    failed = [i for i in ch.issues if i.kind == X.WINDOW_FAILED]
    assert failed and all("conductors touch" in i.message for i in failed)
    _tiles(ch)
    sections = {i.section for i in failed}
    for s in ch.segments:
        assert s.extraction is not None
        if s.section in sections:
            assert s.window_mm == pytest.approx(0.5, rel=1e-12, abs=0.0)       # the given window
            assert "coupling window not checked" in s.blocking and not s.within_target
        else:
            assert "coupling window not checked" not in s.blocking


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


# ---- fix wave: probes in the pool, the disk cache's bound, electrically short pieces ----------------------

SEGMENT_FIELDS = ("index", "section", "start_mm", "end_mm", "uniform", "depth", "window_mm", "window_reasons",
                  "cut_keys", "variation_pct", "next_neighbour", "next_kb", "blocking", "error_text",
                  "electrically_short", "reflection_bound_pct_of_swing")


def _same(a: X.ChannelExtraction, b: X.ChannelExtraction) -> None:
    """Bit-identical results: every segment field, every cut's matrices and couplings, the issues."""
    assert len(a.segments) == len(b.segments)
    for x, y in zip(a.segments, b.segments):
        for k in SEGMENT_FIELDS:
            assert getattr(x, k) == getattr(y, k), k
    assert sorted(a.cuts) == sorted(b.cuts)
    for k, e in a.cuts.items():
        f = b.cuts[k]
        for name in ("c_f_per_m", "c0_f_per_m", "l_h_per_m", "c_tand_f_per_m"):
            assert np.array_equal(getattr(e, name), getattr(f, name)), name
        assert (e.kb, e.estimate_pct, e.z_line_ohm) == (f.kb, f.estimate_pct, f.z_line_ohm)
    assert [(i.kind, i.message) for i in a.issues] == [(i.kind, i.message) for i in b.issues]


def test_coupling_probes_run_in_the_pool_with_the_serial_results(tmp_path):
    """Spec A9's probes of every section's round go to the process pool together (workers > 1): the
    same probes, the same windows, reasons and couplings, bit for bit."""
    ser = _channel(syn.neighbour_board(), 0.5, cache=X.ExtractionCache(tmp_path / "serial"))
    par = _channel(syn.neighbour_board(), 0.5, cache=X.ExtractionCache(tmp_path / "pool"), workers=2)
    assert ser.counts["probes"] == par.counts["probes"] >= 2
    assert ser.counts["probes_parallel"] == 0
    assert par.counts["probes_parallel"] == par.counts["probes"]
    assert any("coupling probes" in a for a in par.assumptions)
    _same(ser, par)


def test_a_single_uncached_cut_is_solved_once_in_this_process(tmp_path, monkeypatch):
    """workers > 1 does not start a pool for one job, and the job is not run twice."""
    def in_a_worker(*args):
        raise AssertionError("the pool's job ran in this process")
    monkeypatch.setattr(X, "_extract_worker", in_a_worker)
    ch = _channel(syn.microstrip_board(), cache=_fresh(tmp_path), workers=2)
    assert ch.counts["solves"] == ch.counts["distinct_cuts"] == 1 and ch.counts["probes_parallel"] == 0


def _entry(cache: X.ExtractionCache, key: str) -> Path:
    return cache.directory / key[:2] / f"{key}.json"


def _keys(n):
    return [hashlib.sha256(str(i).encode()).hexdigest() for i in range(n)]


def test_the_disk_cache_drops_its_oldest_entries_past_its_bound(tmp_path):
    """Past ``max_bytes`` the least recently written or read entries go first, down to a fraction of the
    bound; the entry just written stays; files not in the cache's own layout are never touched."""
    keys, data = _keys(6), {"payload": "x" * 2000}
    sizer = X.ExtractionCache(tmp_path / "size", memory=False, max_bytes=None)
    sizer.put(keys[0], data)
    size = _entry(sizer, keys[0]).stat().st_size
    cache = X.ExtractionCache(tmp_path / "c", memory=False, max_bytes=int(3.5 * size))
    stranger = cache.directory / keys[0][:2] / "notes.json"
    stranger.parent.mkdir(parents=True)
    stranger.write_text("{}")
    readme = cache.directory / "README.txt"
    readme.write_text("not an entry")
    t0 = time.time() - 1000.0

    def put(i):
        assert cache.put(keys[i], data) is None
        if _entry(cache, keys[i]).exists():
            os.utime(_entry(cache, keys[i]), (t0 + i, t0 + i))      # entry i written at t0 + i

    for i in range(4):
        put(i)
    kept = [k for k in keys[:4] if _entry(cache, k).exists()]
    gone = [k for k in keys[:4] if k not in kept]
    assert gone and keys[3] in kept
    assert max(keys.index(k) for k in gone) < min(keys.index(k) for k in kept)      # the oldest went
    assert cache.stats["evictions"] == len(gone)
    total = sum(_entry(cache, k).stat().st_size for k in kept)
    assert total <= cache.max_bytes
    assert stranger.exists() and readme.exists()
    # a read makes an entry recent: the next eviction takes the older unread one first
    oldest = kept[0]
    assert cache.get(oldest) == data
    put(4)
    put(5)
    assert _entry(cache, oldest).exists() and _entry(cache, keys[5]).exists()
    assert not _entry(cache, kept[1]).exists()


def test_the_disk_cache_bound_is_named_and_can_be_lifted(tmp_path):
    assert X.ExtractionCache(tmp_path / "d").max_bytes == X.CACHE_MAX_BYTES >= 64 * 2 ** 20
    assert 0.0 < X.CACHE_PRUNE_FRACTION < 1.0
    cache = X.ExtractionCache(tmp_path / "free", memory=False, max_bytes=None)
    for k in _keys(5):
        cache.put(k, {"payload": "x" * 2000})
    assert cache.stats["evictions"] == 0 and all(_entry(cache, k).exists() for k in _keys(5))


EDGE_S = 1e-9                        # every via transition of the stripline board is electrically short


@pytest.fixture(scope="module")
def stripline_plain(tmp_path_factory):
    return _channel(syn.stripline_board(), cache=X.ExtractionCache(tmp_path_factory.mktemp("sp")))


@pytest.fixture(scope="module")
def stripline_short(tmp_path_factory):
    cache = X.ExtractionCache(tmp_path_factory.mktemp("ss"))
    return _channel(syn.stripline_board(), cache=cache, t_r_s=EDGE_S)


def test_electrically_short_pieces_get_one_cut_and_report_their_estimate(stripline_short, stripline_plain):
    """Q13's bound with |Γ| ≤ 1: a non-uniform piece with 2τ/t_r ≤ ε/2 reflects at most ε/2 of the swing
    whatever its impedance: one cut at its middle, no subdivision, flagged, its estimate shown."""
    ch = stripline_short
    _tiles(ch)
    short = [s for s in ch.segments if s.electrically_short]
    assert short and all(s.uniform or s.electrically_short for s in ch.segments)
    limit = X.DEFAULT_WAVEFORM_ERROR_PCT_OF_SWING / 2
    for s in short:
        e = s.extraction
        assert not s.uniform and s.depth == 0 and s.variation_pct is None
        tau = s.length_mm * 1e-3 * e.delay_s_per_m
        # the bound's own formula, the same float operations: 1e-12 relative (rounding only)
        assert s.reflection_bound_pct_of_swing == pytest.approx(100 * 2 * tau / EDGE_S, rel=1e-12, abs=0.0)
        assert s.reflection_bound_pct_of_swing <= limit
        assert s.estimate_pct == e.estimate_pct and not s.within_target
        assert "electrically short" in s.error_text and "not measured" in s.error_text
    assert set(ch.cuts) == {s.cut_keys[1] for s in ch.segments}          # no end cut was solved
    assert ch.counts["solves"] < stripline_plain.counts["solves"]
    assert X.SUBDIVISION_LIMIT not in {i.kind for i in ch.issues}
    flagged = sorted({s.section for s in short})
    assert sorted(i.section for i in ch.issues if i.kind == X.ELECTRICALLY_SHORT) == flagged
    assert any("electrically short" in a and "1000 ps" in a and "1 % of the swing" in a
               for a in ch.assumptions)
    plain = {(s.start_mm, s.end_mm): s for s in stripline_plain.segments if s.uniform}
    for s in ch.segments:
        if s.uniform:                                                    # the lines themselves are untouched
            p = plain[(s.start_mm, s.end_mm)]
            assert s.cut_keys == p.cut_keys and s.reflection_bound_pct_of_swing is None
            assert np.array_equal(s.extraction.c_f_per_m, p.extraction.c_f_per_m)


def test_only_pieces_within_the_bound_are_short(stripline_plain):
    ch = _channel(syn.stripline_board(), cache=_shared(stripline_plain), t_r_s=300e-12)
    limit = X.DEFAULT_WAVEFORM_ERROR_PCT_OF_SWING / 2
    short = [s for s in ch.segments if s.electrically_short]
    chased = [s for s in ch.segments if not s.uniform and not s.electrically_short]
    assert short and chased
    assert all(s.reflection_bound_pct_of_swing <= limit for s in short)
    assert all(s.reflection_bound_pct_of_swing is not None for s in chased)
    plain = {(s.start_mm, s.end_mm): s for s in stripline_plain.segments}
    for s in chased:                                                     # split exactly as without t_r
        p = plain[(s.start_mm, s.end_mm)]
        assert (s.depth, s.variation_pct, s.cut_keys, s.blocking) == (p.depth, p.variation_pct, p.cut_keys,
                                                                       p.blocking)
        assert s.cut_keys[0] in ch.cuts and s.cut_keys[2] in ch.cuts


def test_without_an_edge_time_nothing_changes(stripline_plain):
    ch = stripline_plain
    assert not any(s.electrically_short for s in ch.segments)
    assert all(s.reflection_bound_pct_of_swing is None for s in ch.segments)
    assert X.SUBDIVISION_LIMIT in {i.kind for i in ch.issues}
    assert not any("electrically short" in a for a in ch.assumptions)
    fast = _channel(syn.stripline_board(), cache=_shared(ch), t_r_s=1e-12)       # no piece qualifies
    assert not any(s.electrically_short for s in fast.segments)
    for a, b in zip(ch.segments, fast.segments):
        assert (a.start_mm, a.end_mm, a.depth, a.cut_keys, a.variation_pct, a.error_text, a.blocking) == \
            (b.start_mm, b.end_mm, b.depth, b.cut_keys, b.variation_pct, b.error_text, b.blocking)
    assert [(i.kind, i.message) for i in fast.issues] == [(i.kind, i.message) for i in ch.issues]


def test_the_short_rule_needs_a_delay_not_a_reliable_estimate(tmp_path):
    e = X.extract_cut(_band_cut(), CHEAP, cache=_fresh(tmp_path))
    weak = dataclasses.replace(e, weak_reference=True, estimate_reliable=False)
    assert X._reflection_bound(0.05, weak, EDGE_S) == pytest.approx(2 * 0.05e-3 * e.delay_s_per_m / EDGE_S,
                                                                    rel=1e-12, abs=0.0)     # as above
    blind = dataclasses.replace(e, delay_s_per_m=None, z_line_ohm=None, no_reference=True)
    assert X._reflection_bound(0.05, blind, EDGE_S) is None
    assert X._reflection_bound(0.05, None, EDGE_S) is None


def _gap_diagonal_board():
    """A microstrip whose plane has a 10 mm gap, with a diagonal AGG track over the gap: non-uniform
    pieces with no reference (no delay)."""
    b = SyntheticBoard("si_gap_diagonal", syn.si_stackup())
    b.square_pad("U1", "1", "SIG", 0.0, 0.0, 0.6, value="DRIVER")
    b.square_pad("U2", "1", "SIG", 40.0, 0.0, 0.6, value="RECEIVER")
    b.track("SIG", F, 0.35, (0.0, 0.0), (40.0, 0.0))
    b.track("AGG", F, 0.2, (17.0, 0.8), (23.0, 1.6))
    b.zone("GND", IN1, shapely.box(-5.0, -5.0, 15.0, 5.0))
    b.zone("GND", IN1, shapely.box(25.0, -5.0, 45.0, 5.0))
    return b.snapshot()


def test_a_piece_without_a_delay_is_chased_as_before(tmp_path):
    ch = _channel(_gap_diagonal_board(), cache=_fresh(tmp_path), t_r_s=1.0)     # a delay: always short
    blind = [s for s in ch.segments if not s.uniform and s.extraction.delay_s_per_m is None]
    assert blind
    for s in blind:
        assert not s.electrically_short and s.reflection_bound_pct_of_swing is None
        assert s.cut_keys[0] in ch.cuts and s.cut_keys[2] in ch.cuts


@pytest.mark.parametrize("bad", [dict(t_r_s=0.0), dict(t_r_s=-1e-9), dict(t_r_s=float("nan")),
                                 dict(t_r_s=EDGE_S, waveform_error_pct_of_swing=0.0)])
def test_edge_time_options_are_validated(bad):
    with pytest.raises(ValueError):
        _channel(syn.microstrip_board(), **bad)


def test_the_accuracy_summary_weighs_by_length(stripline_short):
    ch = stripline_short
    acc = ch.accuracy()
    total = sum(s.length_mm for s in ch.segments)
    # sums of the same lengths in another order: 1e-12 relative (rounding only, a few dozen terms)
    assert acc["length_mm"] == pytest.approx(total, rel=1e-12, abs=0.0)
    assert acc["within_target_mm"] + acc["electrically_short_mm"] + acc["not_within_target_mm"] == \
        pytest.approx(total, rel=1e-12, abs=0.0)
    assert acc["electrically_short_mm"] == pytest.approx(sum(s.length_mm for s in ch.segments
                                                             if s.electrically_short), rel=1e-12, abs=0.0)
    assert acc["within_target_mm"] == pytest.approx(sum(s.length_mm for s in ch.segments if s.within_target),
                                                    rel=1e-12, abs=0.0)
    assert acc["electrically_short_mm"] > 0
    pct = acc["within_target_pct"] + acc["electrically_short_pct"] + acc["not_within_target_pct"]
    assert pct == pytest.approx(100.0, rel=1e-12, abs=0.0)                 # three shares of one total
    summ = ch.summary()
    assert summ["accuracy"] == acc
    assert all("electrically_short" in seg for seg in summ["segments"])


# ---- rulings on the fix wave: the edge time's definition, runs of adjacent short pieces --------------------


def test_measured_edge_times_convert_to_the_0_100_ramp_time():
    """For a linear ramp the 20-80 % time is 0.6 and the 10-90 % time 0.8 of the 0-100 % time."""
    # one division each: 1e-12 relative (rounding only)
    assert X.ramp_time_0_100_s(0.6e-9, "20-80") == pytest.approx(1e-9, rel=1e-12, abs=0.0)
    assert X.ramp_time_0_100_s(0.8e-9, "10-90") == pytest.approx(1e-9, rel=1e-12, abs=0.0)
    assert X.ramp_time_0_100_s(1e-9, "0-100") == 1e-9
    assert X.ramp_time_0_100_s(0.6e-9) == pytest.approx(1e-9, rel=1e-12, abs=0.0)    # IBIS [Ramp]: 20-80 %
    for bad in (dict(measured_s=1e-9, levels="30-70"), dict(measured_s=0.0), dict(measured_s=-1e-9),
                dict(measured_s=float("nan"))):
        with pytest.raises(ValueError):
            X.ramp_time_0_100_s(**bad)


def _short_runs(ch: X.ChannelExtraction):
    """Maximal runs of adjacent (touching) electrically short segments, in path order."""
    runs, cur = [], []
    for s in ch.segments:
        if s.electrically_short and cur and abs(s.start_mm - cur[-1].end_mm) <= 1e-6:
            cur.append(s)
            continue
        if cur:
            runs.append(cur)
        cur = [s] if s.electrically_short else []
    return runs + ([cur] if cur else [])


def _tau_s(seg) -> float:
    return seg.length_mm * 1e-3 * seg.extraction.delay_s_per_m


@pytest.fixture(scope="module")
def stripline_runs(stripline_plain):
    """The stripline board's via transitions as runs of adjacent pieces (every piece short at a 1 s edge),
    each piece's delay, and two edges: between "every piece passes alone" and "the longest run fails as a
    whole", and just above that run's own threshold (the control)."""
    every = _channel(syn.stripline_board(), cache=_shared(stripline_plain), t_r_s=1.0)
    runs = [[(s.start_mm, s.end_mm, _tau_s(s)) for s in run] for run in _short_runs(every)]
    half = X.DEFAULT_WAVEFORM_ERROR_PCT_OF_SWING / 100 / 2
    t_piece = 2 * max(t for run in runs for _, _, t in run) / half      # slowest edge any piece needs alone
    t_run = 2 * max(math.fsum(t for _, _, t in run) for run in runs) / half
    assert any(len(run) > 1 for run in runs) and t_piece < t_run          # the case exists on this board
    return runs, half, 0.5 * (t_piece + t_run), 1.01 * t_run


def test_a_run_of_short_pieces_must_pass_the_bound_as_a_whole(stripline_plain, stripline_runs):
    """Each piece passes 2τ/t_r ≤ ε/2 alone, but their reflections can add coherently: a run whose
    summed delay fails the bound is subdivided as without an edge time; a run that passes stays short."""
    runs, half, edge, _ = stripline_runs
    ch = _channel(syn.stripline_board(), cache=_shared(stripline_plain), t_r_s=edge)
    by_span = {(s.start_mm, s.end_mm): s for s in ch.segments}
    plain = {(s.start_mm, s.end_mm): s for s in stripline_plain.segments}
    failing = [run for run in runs if 2 * math.fsum(t for _, _, t in run) / edge > half]
    passing = [run for run in runs if 2 * math.fsum(t for _, _, t in run) / edge <= half]
    assert failing and passing
    for run in failing:
        assert all(2 * t / edge <= half for _, _, t in run)                # every piece alone passes
        a, b = run[0][0], run[-1][1]
        mine = [s for s in ch.segments if s.start_mm >= a - 1e-9 and s.end_mm <= b + 1e-9]
        assert mine and not any(s.electrically_short for s in mine)
        for s in mine:                                                     # chased exactly as without t_r
            p = plain[(s.start_mm, s.end_mm)]
            assert (s.depth, s.variation_pct, s.cut_keys, s.blocking) == (p.depth, p.variation_pct,
                                                                           p.cut_keys, p.blocking)
        assert any(i.kind == X.SHORT_RUN_OVER_BOUND and f"{run[0][0]:.6g}..{run[0][1]:.6g} mm" in i.message
                   for i in ch.issues)
    for run in passing:                                                    # the control within the channel
        assert all(by_span[(a, b)].electrically_short for a, b, _ in run)
    for run in _short_runs(ch):
        assert 2 * math.fsum(_tau_s(s) for s in run) / edge <= half
    assert any("adjacent short pieces" in a and "sum of their delays" in a for a in ch.assumptions)


def test_a_run_within_the_bound_as_a_whole_stays_short(stripline_plain, stripline_runs):
    """Control: just above the longest run's own threshold every run passes as a whole and every piece
    stays short; nothing is reported as a run over the bound."""
    runs, half, _, edge = stripline_runs
    ch = _channel(syn.stripline_board(), cache=_shared(stripline_plain), t_r_s=edge)
    by_span = {(s.start_mm, s.end_mm): s for s in ch.segments}
    for run in runs:
        assert 2 * math.fsum(t for _, _, t in run) / edge <= half
        assert all(by_span[(a, b)].electrically_short for a, b, _ in run)
    assert X.SHORT_RUN_OVER_BOUND not in {i.kind for i in ch.issues}


# ---- M1 review A fix wave ---------------------------------------------------------------------------------


def _first_split_section(ch: X.ChannelExtraction):
    """A non-uniform section split at least once: its index and its start and end cuts' keys."""
    k = next(s.section for s in ch.segments if not s.uniform and s.depth >= 1)
    mine = [s for s in ch.segments if s.section == k]
    return k, mine[0].cut_keys[0], mine[-1].cut_keys[2]


@pytest.mark.parametrize("how", ["fails", "no reference"])
def test_an_unmeasurable_variation_is_unknown_never_zero(how, neighbour_default, tmp_path, monkeypatch):
    """I1 (the review's probe A): both end cuts of a non-uniform section fail to extract (a solver
    refusal), or have no reference while its middle cut has one: the variation along it is not measured.
    It is unknown, never 0: the piece is split once more, and each half (one end still that cut) stays
    unknown: not within the target, blocked, no reliable estimate, an issue naming the section and why."""
    k, start, end = _first_split_section(neighbour_default)
    assert all(s.within_target for s in neighbour_default.segments if s.section == k)
    real = X._solve_cut

    def solve(cut, settings, cache, key):
        if cut.key not in (start, end):
            return real(cut, settings, cache, key)
        if how == "fails":
            raise ValueError("refused by the test")
        return dataclasses.replace(real(cut, settings, cache, key), z_line_ohm=None, delay_s_per_m=None,
                                   eps_eff_line=None, no_reference=True)

    monkeypatch.setattr(X, "_solve_cut", solve)
    ch = _channel(syn.neighbour_board(), cache=_fresh(tmp_path))
    _tiles(ch)
    mine = [s for s in ch.segments if s.section == k]
    assert [s.depth for s in mine] == [1, 1]
    why = "refused by the test" if how == "fails" else "no reference"
    for s in mine:
        assert s.extraction is not None and s.extraction.z_line_ohm is not None     # the middle has a Z
        assert s.variation_pct is None and why in s.variation_unmeasured
        assert not s.within_target and not s.estimate_reliable and s.error_estimate_pct is None
        assert any(b.startswith("variation along it not measured") and why in b for b in s.blocking)
        assert "variation along it not measured" in s.error_text
    issues = [i for i in ch.issues if i.kind == X.VARIATION_UNMEASURED]
    assert sorted(i.segment for i in issues if i.section == k) == [s.index for s in mine]
    assert all(f"section {i.section}" in i.message and why in i.message for i in issues)
    for i in issues:                    # the mirror-image section across AGG shares the two cuts' keys
        seg = ch.segments[i.segment]
        assert {seg.cut_keys[0], seg.cut_keys[2]} & {start, end} and seg.variation_unmeasured
    assert not ch.within_target


def _wedge_board():
    """A microstrip whose In1.Cu GND plane narrows from its full width at x = 15 mm to a tip under the line
    at x = 20 mm (the review's probe C); the line goes on to 30 mm with no plane under it."""
    b = SyntheticBoard("si_wedge", syn.si_stackup())
    b.square_pad("U1", "1", "SIG", 0.0, 0.0, 0.6, value="DRIVER")
    b.square_pad("U2", "1", "SIG", 30.0, 0.0, 0.6, value="RECEIVER")
    b.track("SIG", F, 0.35, (0.0, 0.0), (30.0, 0.0))
    b.zone("GND", IN1, shapely.Polygon([(-5.0, -5.0), (15.0, -5.0), (20.0, 0.0), (15.0, 5.0), (-5.0, 5.0)]))
    return b.snapshot()


def test_a_reference_ending_along_a_piece_makes_its_variation_unknown(tmp_path):
    """I1 (probe C): the piece ending at the plane's tip has a reference at its middle and none in its end
    cut: unknown. Split once more, the half between two cuts with a reference is measured; the half
    reaching the tip is still unknown: blocked, with the issue."""
    ch = _channel(_wedge_board(), cache=_fresh(tmp_path))
    _tiles(ch)
    (seg,) = [s for s in ch.segments if s.variation_unmeasured]
    assert seg.end_mm == pytest.approx(20.0, abs=1e-9) and seg.depth == 1
    assert seg.extraction.z_line_ohm is not None and ch.cuts[seg.cut_keys[2]].no_reference
    assert "no reference" in seg.variation_unmeasured and not seg.within_target
    (issue,) = [i for i in ch.issues if i.kind == X.VARIATION_UNMEASURED]
    assert issue.segment == seg.index and issue.section == seg.section
    other = [s for s in ch.segments if s.section == seg.section and s is not seg]
    assert other and all(s.variation_pct is not None and not s.variation_unmeasured for s in other)


def test_the_memory_copy_is_bounded_least_recently_used_first(tmp_path):
    """I2: the in-memory copy is bounded by the entries' JSON size (since FA-3 its own bound,
    ``memory_max_bytes``): past it the least recently stored or read entries go; a read makes an entry
    recent; storing a key again does not count it twice; a disk hit is held under the same bound."""
    keys, data = _keys(6), {"payload": "x" * 2000}
    sizer = X.ExtractionCache(memory=True, disk=False, memory_max_bytes=None)
    sizer.put(keys[0], data)
    size = sizer.memory_bytes
    assert size > 2000
    cache = X.ExtractionCache(memory=True, disk=False, memory_max_bytes=int(3.5 * size))
    for k in keys[:4]:
        cache.put(k, data)
    assert cache.memory_bytes == 3 * size <= cache.max_bytes
    assert cache.get(keys[0]) is None and cache.stats["memory_evictions"] == 1
    assert cache.get(keys[1]) == data                         # keys[1] now the most recent
    cache.put(keys[4], data)
    cache.put(keys[4], data)                                  # stored again: not counted twice
    assert cache.memory_bytes == 3 * size
    assert cache.get(keys[1]) == data and cache.get(keys[2]) is None
    assert cache.stats["memory_evictions"] == 2 and cache.stats["evictions"] == 0
    cache.clear_memory()
    assert cache.memory_bytes == 0
    writer = X.ExtractionCache(tmp_path / "c", memory=False, max_bytes=None)
    for k in keys:
        writer.put(k, data)
    reader = X.ExtractionCache(tmp_path / "c", memory=True, memory_max_bytes=int(2.5 * size))
    assert all(reader.get(k) == data for k in keys) and reader.stats["disk_hits"] == 6
    assert reader.memory_bytes == 2 * size and all(_entry(reader, k).exists() for k in keys)
    assert X.default_cache().max_bytes == X.CACHE_MAX_BYTES and X.default_cache().memory


def test_the_memory_copy_bound_is_a_quarter_of_the_disk_bound(tmp_path):
    """FA-3 (Step C fix wave): the in-memory copy's default bound is CACHE_MAX_BYTES / 4 of the entries'
    JSON (its Python objects take about 2.2 x that, stated), the disk copy's stays CACHE_MAX_BYTES; each
    is lifted on its own (max_bytes=None: the disk copy only)."""
    assert X.CACHE_MEMORY_MAX_BYTES == X.CACHE_MAX_BYTES // 4
    for cache in (X.ExtractionCache(tmp_path / "d"), X.default_cache(),
                  X.ExtractionCache(tmp_path / "free", max_bytes=None)):
        assert cache.memory_max_bytes == X.CACHE_MAX_BYTES // 4
    assert X.ExtractionCache(tmp_path / "d").max_bytes == X.CACHE_MAX_BYTES
    assert X.ExtractionCache(tmp_path / "m", memory_max_bytes=None).memory_max_bytes is None
    assert "2.2" in X.ExtractionCache.__doc__ and "CACHE_MAX_BYTES / 4" in X.ExtractionCache.__doc__
    keys, data = _keys(4), {"payload": "x" * 2000}
    sizer = X.ExtractionCache(memory=True, disk=False, memory_max_bytes=None)
    sizer.put(keys[0], data)
    size = sizer.memory_bytes
    cache = X.ExtractionCache(tmp_path / "c", max_bytes=None, memory_max_bytes=int(2.5 * size))
    for k in keys:
        cache.put(k, data)
    assert cache.memory_bytes == 2 * size and cache.stats["memory_evictions"] == 2     # the memory bound
    assert cache.stats["evictions"] == 0 and all(_entry(cache, k).exists() for k in keys)   # disk: none
    with pytest.raises(ValueError):
        X.ExtractionCache(tmp_path / "bad", memory_max_bytes=0)


def _inner_cut(layer: str) -> Cut:
    c = _band_cut()
    line = CutCopper("signal", "S", layer, -0.15, 0.15, 0.25, 0.285)
    return Cut(line, c.copper, c.dielectrics, c.window_mm)


def test_the_signal_layer_is_in_the_cut_key():
    """M1: the per-layer etch base reads the signal's layer name, so two cuts differing only in it (same z,
    an inner line) are two keys: here their trapezoids are mirror images."""
    a, b = _inner_cut("In2.Cu"), _inner_cut("In3.Cu")
    s = X.ExtractorSettings(etch_top_width_reduction_mm_per_mm=0.7, etch_base_by_layer=(("In2.Cu", "top"),))
    assert _outline(X.cut_cross_section(a, s), "signal") != _outline(X.cut_cross_section(b, s), "signal")
    assert a.key != b.key and X.cache_key(a, s) != X.cache_key(b, s)


@pytest.mark.parametrize("doc", ["[]", "1", '"x"', "null", '{"format": 1, "key": "KEY", "data": []}'])
def test_a_cache_entry_that_is_not_an_object_is_a_miss(doc, tmp_path):
    """M2: valid JSON that is not the entry's object is a miss, never an abort."""
    cache = _fresh(tmp_path)
    key = X.cache_key(_materials_cut(), CHEAP)
    path = _entry(cache, key)
    path.parent.mkdir(parents=True)
    path.write_text(doc.replace("KEY", key))
    assert cache.get(key) is None and cache.stats["misses"] == 1


@pytest.fixture(scope="module")
def materials_extraction(tmp_path_factory):
    return X.extract_cut(_materials_cut(), CHEAP, cache=X.ExtractionCache(tmp_path_factory.mktemp("mat")))


@pytest.mark.parametrize("field, value", [("z_line_ohm", "abc"), ("estimate_reliable", "yes"),
                                          ("names", "signal"), ("c_f_per_m", [[1.0, 2.0]]), ("kb", 5),
                                          ("estimate_pct", None), ("warnings", [1])])
def test_an_extraction_entry_of_wrong_types_is_solved_again(field, value, materials_extraction):
    """M2: an entry whose fields have the wrong types (or a matrix not of the names' size) is a miss."""
    e = materials_extraction
    bad = e.to_json()
    bad[field] = value
    cache = X.ExtractionCache(memory=True, disk=False)
    cache.put(e.cache_key, bad)
    again = X.extract_cut(_materials_cut(), CHEAP, cache=cache)
    assert not again.from_cache and again.z_line_ohm == e.z_line_ohm


@pytest.mark.parametrize("stored", [{"kb": {"V": "abc"}}, {"kb": {"V": None}}, {"kb": {"V": True}},
                                    {"kb": ["V"]}, {"kb": {"V": float("nan")}}, {"kb": {"V": -0.5}}])
def test_a_probe_entry_of_wrong_types_is_probed_again(stored):
    """M2: a stored probe whose couplings are not numbers in [0, 1) is a miss, in both readers."""
    far = CutCopper("neighbour", "V", "F.Cu", 1.5, 1.7, 0.4, 0.435)
    cut, window = _band_cut(extra=(far,), window=(-2.0, 2.0)), (-1.0, 1.0)
    cache = X.ExtractionCache(memory=True, disk=False)
    cache.put(X._probe_key(cut, window, CHEAP), stored)
    kb = X.probe_beyond(cut, window, CHEAP, cache=cache)
    assert set(kb) == {"V"} and 0 < kb["V"] < 1
    other = X.ExtractionCache(memory=True, disk=False)
    other.put(X._probe_key(cut, window, CHEAP), stored)
    counts = {}
    ((found, err),) = X._probe_all([(cut, window)], CHEAP, other, counts, X._Runner(1))
    assert err is None and found == kb and counts["probes"] == 1


SKIN_ERRORS = (ValueError("no surface charge"), RuntimeError("a check failed"),
               ZeroDivisionError("float division by zero"))


@pytest.mark.parametrize("error", SKIN_ERRORS, ids=lambda e: type(e).__name__)
def test_the_skin_step_never_costs_the_z(error, tmp_path, monkeypatch):
    """M3: the loss-only skin factor failing in any way leaves the cut's Z, and its None says why."""
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(X, "skin_factor", fail)
    e = X.extract_cut(_materials_cut(), CHEAP, cache=_fresh(tmp_path))
    assert e.z_line_ohm > 0 and e.skin is None
    assert any("skin-effect factor not computed" in w and str(error) in w for w in e.warnings)


@pytest.mark.parametrize("error", SKIN_ERRORS, ids=lambda e: type(e).__name__)
def test_an_unexpected_skin_failure_is_not_stored(error, tmp_path, monkeypatch):
    """M1 fix-wave concern FA-2 (Step C ruling): a skin factor failing unexpectedly (anything but
    loss.SkinNotApplicable; a bare ValueError too, as numpy's LinAlgError is one) leaves skin None with
    its reason in skin_reason, and the extraction is not stored: the next run solves the cut again and
    gets the skin factor."""
    def fail(*args, **kwargs):
        raise error
    cut, cache, real = _materials_cut(), _fresh(tmp_path), X.skin_factor
    monkeypatch.setattr(X, "skin_factor", fail)
    e = X.extract_cut(cut, CHEAP, cache=cache)
    assert e.skin is None and type(error).__name__ in e.skin_reason and str(error) in e.skin_reason
    assert any("not stored" in w for w in e.warnings)
    assert cache.get(X.cache_key(cut, CHEAP)) is None
    monkeypatch.setattr(X, "skin_factor", real)
    again = X.extract_cut(cut, CHEAP, cache=cache)
    assert not again.from_cache and again.skin is not None and again.skin_reason is None


def test_an_expected_skin_failure_is_stored_with_its_reason(tmp_path, monkeypatch):
    """SkinNotApplicable (a property of the section, as zero-thickness copper) is stored, its reason with
    it, so the loss estimate gives that reason from the cache too."""
    def fail(*args, **kwargs):
        raise SkinNotApplicable("an invented reason")
    cut, cache = _materials_cut(), _fresh(tmp_path)
    monkeypatch.setattr(X, "skin_factor", fail)
    e = X.extract_cut(cut, CHEAP, cache=cache)
    assert e.skin is None and e.skin_reason == "an invented reason" and not e.from_cache
    again = X.extract_cut(cut, CHEAP, cache=cache)
    assert again.from_cache and again.skin is None and again.skin_reason == "an invented reason"


def test_a_stored_extraction_without_its_skin_reason_is_solved_again(tmp_path):
    """An entry of the layout before skin_reason whose skin is None may hide an unexpected failure that
    was stored: it is a miss (solved again). With its skin factor such an entry still loads."""
    cut, cache = _materials_cut(), _fresh(tmp_path)
    e = X.extract_cut(cut, CHEAP, cache=cache)
    old = e.to_json()
    del old["skin_reason"]
    cache.put(e.cache_key, old)
    kept = X.extract_cut(cut, CHEAP, cache=cache)
    assert kept.from_cache and kept.skin is not None and kept.skin_reason is None
    old["skin"] = None
    cache.put(e.cache_key, old)
    again = X.extract_cut(cut, CHEAP, cache=cache)
    assert not again.from_cache and again.skin is not None


def test_the_pool_does_not_store_an_unexpected_skin_failure(tmp_path, monkeypatch):
    """The pooled path stores the worker's result in this process: not when its skin factor failed
    unexpectedly (a stand-in runner runs the "pool" here, so the patched skin_factor applies)."""
    def fail(*args, **kwargs):
        raise RuntimeError("an invented failure")

    def in_process(self, fn, jobs, on_result=None):
        out = [(fn(*job), None) for job in jobs]
        for i, (r, err) in enumerate(out):          # each result handed over as the real pool does
            if on_result is not None:
                on_result(i, r, err)
        return out, True
    monkeypatch.setattr(X, "skin_factor", fail)
    monkeypatch.setattr(X._Runner, "pooled", lambda self, n_jobs: n_jobs > 0)
    monkeypatch.setattr(X._Runner, "map", in_process)
    cache = _fresh(tmp_path)
    ch = _channel(syn.microstrip_board(), cache=cache, workers=2)
    assert ch.counts["solves"] >= 1 and ch.cuts
    assert not [e.cache_key for e in ch.cuts.values() if cache.get(e.cache_key) is not None]
    assert all(e.skin is None and "an invented failure" in e.skin_reason for e in ch.cuts.values())


def test_the_probe_keeps_floating_copper_inside_the_window_floating(tmp_path):
    """M4: a floating island inside the window stays charge-neutral in the probe, as in the extraction:
    the probe of the copper beyond is then that extraction's coarsest (4h) level exactly (grounding the
    island, the probe's old rule, shields the copper beyond it)."""
    island = CutCopper("floating", "", "F.Cu", 0.5, 0.8, 0.4, 0.435)
    far = CutCopper("neighbour", "V", "F.Cu", 1.3, 1.5, 0.4, 0.435)
    cut, window = _band_cut(extra=(island, far), window=(-2.0, 2.0)), (-1.0, 1.0)
    built = X.cut_cross_section(cut, CHEAP, beyond=window)
    roles = {c.name: c.role for c in built.section.conductors}
    assert roles["floating:1"] == xs.ROLE_FLOATING and roles["beyond:V"] == xs.ROLE_SIGNAL
    assert not any(n.startswith("other:floating") for n in roles)
    probe = X.probe_beyond(cut, window, CHEAP, cache=_fresh(tmp_path))
    ex = extract_section(X.cut_cross_section(cut, CHEAP).section, CHEAP.mesh, CHEAP.control)
    j = ex.names.index("neighbour:V")
    # the probe's 4h level re-solved with the same mesh and function: EXACT relative (rounding only)
    assert probe["V"] == pytest.approx(X._kb(ex.levels[0].c_f_per_m, ex.levels[0].c0_f_per_m, j), rel=EXACT,
                                       abs=0.0)


def test_a_section_without_a_confirmed_reference_is_not_within_the_target(tmp_path):
    """M5: Task 1.4's per-layer verdict (GND confirmed on B.Cu only: no confirmed reference under the
    F.Cu line) blocks the segment, though the solver refers the line to the unconfirmed plane."""
    ch = _channel(syn.microstrip_board(), refs={"B.Cu": ["GND"]}, cache=_fresh(tmp_path))
    (seg,) = ch.segments
    assert ch.sections.sections[0].no_reference and seg.extraction.z_line_ohm is not None
    assert any("no confirmed reference" in b for b in seg.blocking)
    assert not seg.within_target and not ch.within_target


# ---------------------------------------------------------------------- the key's orientation

def _plane_ending_in_the_window(sign: float, extra=(), window=(-2.0, 2.0)) -> Cut:
    """_band_cut's line over a plane ending 0.5 mm to one side of it (the other side cut by the window),
    mirrored when ``sign`` is -1 (``extra`` and ``window`` given for sign +1 and mirrored with it)."""
    line = CutCopper("signal", "S", "F.Cu", -0.15, 0.15, 0.4, 0.435)
    lo, hi = sorted((-2.0 * sign, 0.5 * sign))
    plane = CutCopper("reference", "GND", "In1.Cu", lo, hi, 0.165, 0.2)
    bands = (DielectricBand(0.2, 0.4, 4.3, 0.02, "d1"), DielectricBand(0.0, 0.165, 4.3, 0.02, "d2"))
    more = tuple(c if sign > 0 else c.mirrored() for c in extra)
    w = window if sign > 0 else (-window[1], -window[0])
    return Cut(line, (plane,) + more, bands, w)


def test_a_cut_and_its_mirror_image_give_the_same_extraction_whichever_is_solved(tmp_path):
    """The key is mirror-canonical (sections.Cut.canonical), so the solve must be too: each image on its own
    fresh cache stores the same entry (bar the line's net and the time). Found by the cache-order
    diagnosis: at si-extract-2 the two images gave S 2929 against 3043 1/m."""
    a, b = _plane_ending_in_the_window(1.0), _plane_ending_in_the_window(-1.0)
    assert a.key == b.key and a._canonical(1.0) != b._canonical(1.0)      # an asymmetric cut: two images
    ja = X.extract_cut(a, CHEAP, cache=X.ExtractionCache(tmp_path / "a")).to_json()
    jb = X.extract_cut(b, CHEAP, cache=X.ExtractionCache(tmp_path / "b")).to_json()
    for j in (ja, jb):
        del j["solve_s"], j["nets"]
    assert ja == jb                 # exact: the criterion is bit-identity (constraint 9 met by it)


def test_a_probe_and_its_mirror_image_share_a_key_and_a_result_with_an_asymmetric_window(tmp_path):
    """The probe's key holds its window in the key's orientation: a cut's probe at (lo, hi) and its
    mirror's at (-hi, -lo) are one problem, one key, one result; the mirror's probe at (lo, hi), a
    different problem when the window is asymmetric (an arc's frame), has a key of its own."""
    nb = CutCopper("neighbour", "N", "F.Cu", 1.3, 1.5, 0.4, 0.435)       # beyond the window, one side
    win = (-1.2, 1.0)
    a = _plane_ending_in_the_window(1.0, extra=(nb,), window=(-2.0, 2.0))
    b = _plane_ending_in_the_window(-1.0, extra=(nb,), window=(-2.0, 2.0))
    mirrored = (-win[1], -win[0])
    assert X._probe_key(a, win, CHEAP) == X._probe_key(b, mirrored, CHEAP)
    assert X._probe_key(a, win, CHEAP) != X._probe_key(b, win, CHEAP)
    ka = X.probe_beyond(a, win, CHEAP, cache=X.ExtractionCache(tmp_path / "a"))
    kb = X.probe_beyond(b, mirrored, CHEAP, cache=X.ExtractionCache(tmp_path / "b"))
    assert ka and ka == kb


def test_cut_oriented_is_the_cut_its_key_stands_for():
    a, b = _plane_ending_in_the_window(1.0), _plane_ending_in_the_window(-1.0)
    oa, ob = a.oriented(), b.oriented()
    assert oa.key == ob.key == a.key and oa.canonical() == ob.canonical()
    assert oa._canonical(1.0) == ob._canonical(1.0) == a.canonical()       # each as its key's own form
    assert (a.oriented() is a) != (b.oriented() is b)                       # exactly one is mirrored
    sym = _band_cut()
    assert sym.oriented() is sym                                           # a symmetric cut: itself


# ---------------------------------------------------------------------- the window's cap (a run-time bound)

def test_the_window_stops_at_the_cap_and_never_walks_beyond_it(monkeypatch):
    """Owner ruling 2026-12-04: the cap bounds the walks. AGG beyond a 0.5 mm window couples (Kb ≥
    1e-3), so the window doubles to 1 mm, the cap at max_window_factor 2: there it stops without
    walking or probing the doubled 2 mm window. Every section at the cap is flagged and counted, its
    reasons say so, the coupling beyond is unknown (no next neighbour, never a Kb of 0), nothing
    blocks for it, and no window_cap issue (no reason is known to hold at the cap: AGG is inside)."""
    from coppernicus.engine.si import sections as sec
    windows = []
    real = sec._channel_sections

    def walked(board, graph, path, refs, stackup, window_mm, *a, **k):
        windows.append(window_mm)
        return real(board, graph, path, refs, stackup, window_mm, *a, **k)
    monkeypatch.setattr(sec, "_channel_sections", walked)
    ch = _channel(syn.neighbour_board(), 0.5, settings=X.ExtractorSettings(max_window_factor=2.0))
    _tiles(ch)
    # never the 2 mm window; a doubled window: 1e-12 relative (rounding only)
    assert max(w for w in windows if w is not None) == pytest.approx(1.0, rel=1e-12, abs=0.0)
    capped = {s.section for s in ch.segments if s.window_capped}
    assert capped and capped == {s.section for s in ch.segments}
    assert ch.counts["window_capped_sections"] == len(capped)
    for s in ch.segments:
        assert s.window_mm == pytest.approx(1.0, rel=1e-12, abs=0.0)        # as above
        assert s.next_neighbour is None and not s.blocking
        assert any("grown to 1 mm" in r for r in s.window_reasons)
        assert any("capped at 1 mm" in r and "not checked" in r for r in s.window_reasons)
    assert not [i for i in ch.issues if i.kind in (X.WINDOW_CAP, X.COUPLING_BEYOND_WINDOW)]
    assert ch.summary()["segments"][0]["window_capped"] is True


def test_a_window_settled_below_the_cap_is_not_capped(neighbour_07):
    """The 0.7 mm window grows once (AGG cut by its edge) and settles at 1.4 mm, under the default cap
    (4 × 0.7 = 2.8 mm, whose walk the check at 1.4 mm takes): nothing capped, no window_cap issue."""
    assert neighbour_07.counts["window_capped_sections"] == 0
    assert not any(s.window_capped for s in neighbour_07.segments)
    assert X.WINDOW_CAP not in {i.kind for i in neighbour_07.issues}


# ---- a plane further than the next copper layer ------------------------------------------------------------


def _far_plane(monkeypatch, tmp_path, diel, layer, planes, width, settings, *, apart=3.05, window_mm=None,
               **options):
    """The 60 mm line A with B beside it, ``apart`` between their edges, over ``planes`` only."""
    monkeypatch.setattr(syn, "si_stackup", lambda: syn.four_layer_stackup(copper=(syn.OZ1,) * 4, diel=diel))
    y = apart + width
    board = syn.lines_board("far_plane", {
        "A": [(layer, ((0.0, 0.0), (60.0, 0.0)))], "B": [(layer, ((0.0, y), (60.0, y)))]},
        planes=planes, plane=(-30.0, -60.0, 90.0, 60.0), width={"A": width, "B": width})
    g = net_graph(board, "A")
    path = g.path(g.pad_nodes("D1", "1")[0].id, g.pad_nodes("R1", "1")[0].id)
    return X.extract_channel(board, g, path, REFS, syn.si_materials(), window_mm=window_mm, settings=settings,
                             cache=X.ExtractionCache(tmp_path / "far"), **options)


def _said(ch):
    return [i.message for i in ch.issues if i.kind == X.FAR_PLANE_WINDOW]


def test_super_quick_says_where_its_window_is_short_of_the_plane(monkeypatch, tmp_path):
    """The plane is 6 gaps away: the 30-gap window is 5 heights and misses B at 5 heights. One issue, with the
    line's length; none when the window given is 30 heights, nor with the plane on the next layer."""
    sq, diel = X.ExtractorSettings(super_quick=True), (0.1, 0.2, 0.23)
    ch = _far_plane(monkeypatch, tmp_path, diel, syn.F, (syn.B,), 0.35, sq)
    assert all(not s.extraction.kb and not s.blocking for s in ch.segments)
    (text,) = _said(ch)
    assert text.startswith("super quick level") and "window_mm of 18" in text
    assert "over 59.400 mm the plane the line faces is up to 0.6 mm" in text
    assert "only up to 5 times" in text and X.FAR_PLANE_MISSED["super quick"] in text
    assert _said(_far_plane(monkeypatch, tmp_path, diel, syn.F, (syn.B,), 0.35, sq, window_mm=18.1)) == []
    assert _said(_far_plane(monkeypatch, tmp_path, diel, syn.F, (syn.IN1,), 0.35, sq)) == []


@pytest.mark.parametrize("level", ["super_quick", "quick"])
def test_a_line_that_faces_no_plane_is_said_but_not_at_its_own_vias(level):
    settings = X.ExtractorSettings(**{level: True})
    (text,) = _said(_channel(syn.no_reference_board(), settings=settings))
    assert "over 10.000 mm the line faces no plane" in text
    assert _said(_channel(syn.layer_change_board(), settings=settings)) == []


def test_quick_with_its_probe_says_how_far_it_looked(monkeypatch, tmp_path):
    """Quick with its probe looks to twice the window: B at 5 heights over a plane 6 gaps away is found, B at
    10.8 is not (Kb 0.0017 in a wide window) and nothing else says so. With the plane on the next layer, or in
    a window of 30 heights, there is no issue."""
    q, diel = X.ExtractorSettings(quick=True), (0.1, 0.2, 0.23)

    def run(settings, diel, planes=(syn.B,), apart=3.05, **kw):
        ch = _far_plane(monkeypatch, tmp_path, diel, syn.F, planes, 0.35, settings, apart=apart, **kw)
        return ch, _said(ch)
    ch, (text,) = run(q, diel)
    assert all(s.beyond_probed and s.extraction.kb for s in ch.segments) and "up to 20 times" in text
    ch, (text,) = run(q, diel, apart=6.5)
    assert all(not s.extraction.kb and s.next_neighbour is None for s in ch.segments)
    assert text.startswith("quick level") and "over 59.400 mm" in text and "only up to 10 times" in text
    assert X.FAR_PLANE_MISSED["probed"] in text
    ch, said = run(q, diel, apart=6.5, window_mm=18.1)
    assert said == [] and all(kb > q.kb_limit for s in ch.segments for _, kb in s.extraction.kb)
    assert run(q, diel, planes=(syn.IN1,), apart=0.7)[1] == []


def test_the_accuracy_target_says_how_far_it_looked(monkeypatch, tmp_path):
    """The plane 3 gaps away: d_rel is found at the target's threshold, so nothing is probed, and the window
    is 10 heights: B at 10 heights is not seen."""
    ch = _far_plane(monkeypatch, tmp_path, (0.1, 0.05, 0.08), syn.F, (syn.B,), 0.35,
                    X.ExtractorSettings(target_pct=5), t_r_s=1e-9)
    assert all(not s.beyond_probed and s.next_neighbour is None for s in ch.segments)
    (text,) = _said(ch)
    assert text.startswith("accuracy target level") and "only up to 10 times" in text
    assert X.FAR_PLANE_MISSED["target"] in text


def test_quick_without_a_probe_misses_only_coupling_under_the_limit_at_five_heights(monkeypatch, tmp_path):
    """Between two planes 6 gaps away d_rel is found, so nothing is probed and B at 5 heights is not seen: its
    Kb, read in a window twice as wide, is under the limit. The issue says how far it looked."""
    q = X.ExtractorSettings(quick=True)
    inner = (monkeypatch, tmp_path, (0.6, 0.1, 0.465), syn.IN1, (syn.F, syn.B), 0.15, q)
    ch = _far_plane(*inner)
    assert all(not s.beyond_probed and not s.extraction.kb for s in ch.segments)
    (text,) = _said(ch)
    assert "only up to 5 times" in text and X.FAR_PLANE_MISSED["not probed"] in text
    wide = _far_plane(*inner, window_mm=6.0)
    assert all(0 < kb < q.kb_limit for s in wide.segments for _, kb in s.extraction.kb)
    assert any(s.extraction.kb for s in wide.segments)
