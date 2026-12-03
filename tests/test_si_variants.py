"""Tasks 4.1 + 4.2: material sensitivity (spec D6) and stackup variants (spec D9), and Task 1.1's two
minors (a mask without thickness warns; an override outside its typical range warns).

Gates (plan Tasks 4.1 + 4.2, owner-approved):
- homogeneous stripline, two εr values on the same mesh: Z0 ∝ 1/√εr to 1e-9 relative (C scales exactly
  with εr, C0 is unchanged): an exact identity of the FEM (the stiffness matrix with εr is εr times the
  one without, on the same mesh), GC9;
- masked microstrip: a higher mask εr strictly lowers Z0 (sign only);
- a dielectric-thickness variant equals a direct extraction of a synthetic board written with that
  thickness (``write_strip_kicad_pcb``) to 1e-9 (same geometry, same mesh: an identity, GC9);
- re-running a variant set does 0 new solves (hits = cuts x variants);
- on the examples, the assumed materials show their Z0 range (E4 M4).

Synthetic boards only (GC7).
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import box

from coppernicus.engine import meshing
from coppernicus.engine import synthetic as syn
from coppernicus.engine.board import Board, EngineError
from coppernicus.engine.si import extract as X
from coppernicus.engine.si import variants as V
from coppernicus.engine.si.sections import dielectric_bands
from coppernicus.engine.si.stackup import (
    DEFAULTS,
    DielectricOverride,
    MaterialOverrides,
    apply_overrides,
    board_si_stackup,
    read_si_stackup,
)
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.synthetic import IN1, IN2, B, SyntheticBoard, write_strip_kicad_pcb

pytestmark = pytest.mark.skipif("rust" not in meshing.available(),
                                reason="the rust mesher (coppermesh) is not installed")

EXACT = 1e-9
REPO = Path(__file__).resolve().parents[1]
STRIP_REFS = {"B.Cu": ("GND",)}


@pytest.fixture(autouse=True, scope="module")
def _cache_dir(tmp_path_factory):
    """Every default cache of this module lives in a temp dir (never the user's, never the repo)."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(X.CACHE_ENV, str(tmp_path_factory.mktemp("si-cache")))
        yield


def _fresh(tmp_path, name="cache") -> X.ExtractionCache:
    return X.ExtractionCache(tmp_path / name)


def _rel(a: float, b: float) -> float:
    return abs(a - b) / abs(b)


def _strip(tmp_path, name="s", **kw) -> Path:
    """The strip (J1 → 0.5 mm F.Cu track → U1) over a B.Cu GND zone, with a stackup section."""
    kw.setdefault("dielectric_mm", 0.2)
    return write_strip_kicad_pcb(tmp_path / f"{name}.kicad_pcb", ground_net="GND", **kw)


def _legs(board, net=syn.Strip.NET, a=("J1", "1"), z=("U1", "1")):
    g = net_graph(board, net)
    return [(g, g.path(g.pad_nodes(*a)[0].id, g.pad_nodes(*z)[0].id))]


# ====================================================================== Task 1.1 minors


def test_a_mask_without_thickness_is_a_stackup_warning(tmp_path):
    """1.1 minor: a solder mask the file gives no thickness is kept (``thickness_mm`` None: the
    extractor's mask is then not modelled) and the stackup says so in its warnings, for a .kicad_pcb
    and for a board model (KiPI snapshot) alike."""
    path = _strip(tmp_path, mask_mm=0.0)              # mask layers written without a thickness
    s = read_si_stackup(path)
    assert s.mask_top is not None and s.mask_top.thickness_mm is None
    text = "\n".join(s.warnings)
    assert "F.Mask" in text and "B.Mask" in text and "no thickness" in text
    snap = SyntheticBoard("m", syn.two_layer_stackup(mask_mm=0.02))
    snap.track("S", syn.F, 0.3, (0, 0), (5, 0))
    model = snap.snapshot()
    model.stackup.coatings[0].thickness_mm = 0.0
    st = board_si_stackup(model)
    assert st.mask_top.thickness_mm is None
    assert any("F.Mask" in w and "no thickness" in w for w in st.warnings)
    assert not any("B.Mask" in w for w in st.warnings)


def test_an_override_outside_its_typical_range_is_a_warning(tmp_path):
    """1.1 minor: a project value outside the typical range of the value it replaces is flagged (a
    warning, never refused: a lossless run, tanδ 0, is a plausible what-if)."""
    s = read_si_stackup(_strip(tmp_path, epsilon_r=4.2, loss_tangent=0.02))
    inside = apply_overrides(s, MaterialOverrides(dielectrics=(DielectricOverride(("F.Cu", "B.Cu"), 4.4),)))
    assert inside.warnings == s.warnings
    out = apply_overrides(s, MaterialOverrides(
        dielectrics=(DielectricOverride(("F.Cu", "B.Cu"), epsilon_r=6.0, loss_tangent=0.0),),
        copper_resistivity_ohm_m=3e-8))
    new = [w for w in out.warnings if w not in s.warnings]
    assert len(new) == 3
    lo, hi = DEFAULTS["fr4_epsilon_r"].typical_range
    assert any("epsilon_r" in w and "6" in w and f"{lo:g} to {hi:g}" in w for w in new)
    assert any("loss_tangent" in w for w in new) and any("resistivity" in w for w in new)
    assert out.dielectrics[0].sublayers[0].epsilon_r.value == 6.0          # applied, not refused


def test_material_default_citations_ship_labelled_unverified():
    """D17 (coordinator note): every material default's citation carries UNVERIFIED (no independent
    cross-check recorded), and so does each default's line in the stackup's assumptions."""
    for key, m in DEFAULTS.items():
        assert "UNVERIFIED" in m.citation, key
    s = board_si_stackup(syn.microstrip_board())
    lines = [a for a in s.assumptions if "is a default" in a]
    assert lines and all("UNVERIFIED" in a for a in lines)


# ====================================================================== Task 4.2: stackup variants


SUBLAYERED = (
    '(layer "F.Cu" (type "copper") (thickness 0.035))'
    '(layer "dielectric 1" (type "prepreg") (thickness 0.1) (material "A") (epsilon_r 4.0)'
    ' (loss_tangent 0.01) addsublayer (thickness 0.05) (material "B") (epsilon_r 3.6))'
    '(layer "In1.Cu" (type "copper") (thickness 0.0175))'
    '(layer "dielectric 2" (type "core") (thickness 1.0) (material "FR4") (epsilon_r 4.5)'
    ' (loss_tangent 0.02))'
    '(layer "B.Cu" (type "copper") (thickness 0.035))'
)


def _sublayered(tmp_path):
    p = tmp_path / "t.kicad_pcb"
    p.write_text('(kicad_pcb (version 20240108) (generator "pcbnew")\n  (general (thickness 1.6))\n'
                 '  (layers (0 "F.Cu" signal) (1 "In1.Cu" signal) (31 "B.Cu" signal))\n'
                 f"  (setup (stackup {SUBLAYERED}))\n)\n", encoding="utf-8")
    return read_si_stackup(p)


def test_stackup_variant_sets_materials_and_scales_sublayers(tmp_path):
    s = _sublayered(tmp_path)
    over = MaterialOverrides(dielectrics=(DielectricOverride(("F.Cu", "In1.Cu"), 4.1),))
    v = V.StackupVariant("thin", over, dielectric_thickness_mm=((("F.Cu", "In1.Cu"), 0.3),))
    out = V.stackup_variant(s, v)
    d1, d2 = out.dielectrics
    assert d1.thickness_mm == pytest.approx(0.3, rel=EXACT)
    assert [x.thickness_mm for x in d1.sublayers] == pytest.approx([0.2, 0.1], rel=EXACT, abs=0.0)
    assert all(x.epsilon_r.value == 4.1 and x.epsilon_r.source == "project" for x in d1.sublayers)
    assert all("thin" in x.epsilon_r.citation for x in d1.sublayers)
    assert d1.sublayers[0].loss_tangent == s.dielectrics[0].sublayers[0].loss_tangent   # untouched
    assert d2 == s.dielectrics[1]
    assert V.stackup_variant(s, V.StackupVariant("none")) == s


@pytest.mark.parametrize("variant, words", [
    (V.StackupVariant("x", dielectric_thickness_mm=((("F.Cu", "B.Cu"), 0.3),)), "F.Cu and B.Cu"),
    (V.StackupVariant("x", dielectric_thickness_mm=((("F.Cu", "In1.Cu"), 0.0),)), "positive"),
    (V.StackupVariant("x", MaterialOverrides(solder_mask_epsilon_r=3.0)), "solder mask"),
])
def test_stackup_variant_refuses_what_the_board_does_not_have(tmp_path, variant, words):
    with pytest.raises(EngineError, match=words):
        V.stackup_variant(_sublayered(tmp_path), variant)


def test_variant_board_restacks_every_z():
    """A thickness variant re-stacks the board (KiPI's public restack, as Board.with_copper_thickness):
    every z follows, the coatings move nothing."""
    snap = syn.microstrip_board()
    t0 = snap.stackup.copper[0].thickness_mm
    v = V.StackupVariant("t", dielectric_thickness_mm=((("F.Cu", "In1.Cu"), 0.3),),
                         copper_thickness_mm=(("F.Cu", 0.07),))
    new = V.variant_board(snap, v)
    cu = {c.name: c for c in new.stackup.copper}
    old = {c.name: c for c in snap.stackup.copper}
    assert cu["F.Cu"].thickness_mm == 0.07 and cu["In1.Cu"].thickness_mm == old["In1.Cu"].thickness_mm
    assert cu["F.Cu"].z_bottom_mm - cu["In1.Cu"].z_top_mm == pytest.approx(0.3, rel=EXACT)
    assert cu["B.Cu"].z_bottom_mm == pytest.approx(0.0, abs=1e-12)
    assert cu["In1.Cu"].z_bottom_mm == pytest.approx(old["In1.Cu"].z_bottom_mm, abs=1e-12)
    assert new.tracks is snap.tracks and snap.stackup.copper[0].thickness_mm == t0     # not mutated
    assert V.variant_board(snap, V.StackupVariant("m", MaterialOverrides(solder_mask_epsilon_r=3.0))) is snap
    with pytest.raises(EngineError, match="In9.Cu"):
        V.variant_board(snap, V.StackupVariant("t", copper_thickness_mm=(("In9.Cu", 0.07),)))
    with pytest.raises(EngineError, match="F.Cu and B.Cu"):
        V.variant_board(snap, V.StackupVariant("t", dielectric_thickness_mm=((("F.Cu", "B.Cu"), 0.3),)))


def test_a_thickness_variant_moves_the_barrels_not_the_routing():
    """The path F.Cu → through via → B.Cu re-expressed on the variant board's graph (same edges by id):
    the track length is the same, the barrel length is the variant's own z_mid(F.Cu) − z_mid(B.Cu); a
    graph of other routing is refused."""
    snap = syn.layer_change_board()
    (g, p), = _legs(snap, syn.LayerChange.NET, ("U1", "1"), ("U2", "1"))
    assert p.barrel_length_mm > 0
    v = V.StackupVariant("t", dielectric_thickness_mm=((("F.Cu", "In1.Cu"), 0.5),),
                         copper_thickness_mm=(("B.Cu", 0.07),))
    board_v = V.variant_board(snap, v)
    g2 = net_graph(board_v, g.net)
    q = V.variant_path(p, g2)
    st = board_v.stackup
    assert q.track_length_mm == p.track_length_mm and q.nodes == p.nodes
    assert q.barrel_length_mm == pytest.approx(st.layer(syn.F).z_mid_mm - st.layer(syn.B).z_mid_mm, abs=1e-12)
    assert q.barrel_length_mm > p.barrel_length_mm
    other = net_graph(syn.stripline_board(), syn.Stripline.NET)
    with pytest.raises(EngineError, match="routing"):
        V.variant_path(p, other)


def _seg_pairs(a: X.ChannelExtraction, b: X.ChannelExtraction):
    assert len(a.segments) == len(b.segments)
    return list(zip(a.segments, b.segments))


def test_a_dielectric_thickness_variant_equals_the_board_written_with_that_thickness(tmp_path):
    """Gate: the strip written with a 0.2 mm core, varied to 0.3 mm, against the strip written with a
    0.3 mm core: same cut keys (geometry and materials quantized), and the extraction equal to 1e-9
    relative (same geometry, same mesh: an identity). Two fresh caches, so both are solved, not one read
    back as the other."""
    thin = Board.open(_strip(tmp_path, "thin", dielectric_mm=0.2, epsilon_r=4.3, loss_tangent=0.02))
    thick = Board.open(_strip(tmp_path, "thick", dielectric_mm=0.3, epsilon_r=4.3, loss_tangent=0.02))
    v = V.StackupVariant("0.3 mm core", dielectric_thickness_mm=((("F.Cu", "B.Cu"), 0.3),))
    (got,) = V.extract_variants(thin, _legs(thin), STRIP_REFS, board_si_stackup(thin), [v],
                                cache=_fresh(tmp_path, "a"))
    g, p = _legs(thick)[0]
    want = X.extract_channel(thick, g, p, STRIP_REFS, board_si_stackup(thick), cache=_fresh(tmp_path, "b"))
    ext = got.legs[0].extraction
    assert ext.counts["solves"] > 0 and want.counts["solves"] > 0
    assert not any("scaled to the board's" in w for w in ext.warnings)
    for s, t in _seg_pairs(ext, want):
        assert s.cut_keys == t.cut_keys and s.window_mm == t.window_mm
        e, f = s.extraction, t.extraction
        assert e.mesh_nodes == f.mesh_nodes
        assert _rel(e.z_line_ohm, f.z_line_ohm) <= EXACT and _rel(e.delay_s_per_m, f.delay_s_per_m) <= EXACT
        for k in ("c_f_per_m", "c0_f_per_m", "l_h_per_m"):
            np.testing.assert_allclose(getattr(e, k), getattr(f, k), rtol=EXACT, atol=0.0)
    base = X.extract_channel(thin, *_legs(thin)[0], STRIP_REFS, board_si_stackup(thin),
                             cache=_fresh(tmp_path, "c"))
    # thicker dielectric: higher Z
    assert ext.segments[0].extraction.z_line_ohm > base.segments[0].extraction.z_line_ohm
    assert got.legs[0].path.barrel_length_mm == 0.0 and got.counts["solves"] == ext.counts["solves"]


def _inner_stripline():
    """A straight 0.15 mm In2.Cu track between pads on In2.Cu, GND planes on In1.Cu and B.Cu (the
    synthetic SI stackup): with a 2 mm window the planes reach both side walls, so the line's field is
    confined between them, in dielectrics 2 and 3."""
    b = SyntheticBoard("si_inner_stripline", syn.si_stackup())
    for ref, x in (("U1", 0.0), ("U2", 20.0)):
        b.square_pad(ref, "1", "SIG", x, 0.0, 0.6, layers=(IN2,))
    b.track("SIG", IN2, 0.15, (0.0, 0.0), (20.0, 0.0))
    for layer in (IN1, B):
        b.zone("GND", layer, box(-5.0, -5.0, 25.0, 5.0))
    return b.snapshot()


def test_homogeneous_stripline_z0_scales_as_one_over_root_epsilon_r(tmp_path):
    """Gate: dielectrics 2 and 3 (the whole closed region between the planes) from εr 4.5 to 3.0 by a
    variant: on the same mesh C scales by 3.0/4.5 exactly and C0 is unchanged, so Z0 scales by
    √(4.5/3.0) to 1e-9 relative (an identity, GC9)."""
    snap = _inner_stripline()
    er = 3.0
    v = V.StackupVariant("εr 3", MaterialOverrides(dielectrics=(DielectricOverride(("In1.Cu", "In2.Cu"), er),
                                                                DielectricOverride(("In2.Cu", "B.Cu"), er))))
    legs = _legs(snap, "SIG", ("U1", "1"), ("U2", "1"))
    cache = _fresh(tmp_path)
    nominal = X.extract_channel(snap, *legs[0], ("GND",), syn.si_materials(), window_mm=2.0, cache=cache)
    (var,) = V.extract_variants(snap, legs, ("GND",), syn.si_materials(), [v], window_mm=2.0, cache=cache)
    ext = var.legs[0].extraction
    pairs = _seg_pairs(ext, nominal)
    assert pairs and all(s.layer == "In2.Cu" and s.uniform for s, _ in pairs)
    k = er / syn.AC_ER
    for s, t in pairs:
        e, f = s.extraction, t.extraction
        assert s.cut_keys != t.cut_keys and e.mesh_nodes == f.mesh_nodes
        assert _rel(e.z_line_ohm, f.z_line_ohm * math.sqrt(1.0 / k)) <= EXACT
        assert _rel(e.z0_ohm, f.z0_ohm * math.sqrt(1.0 / k)) <= EXACT
        np.testing.assert_allclose(e.c_f_per_m, k * f.c_f_per_m, rtol=EXACT, atol=0.0)
        np.testing.assert_allclose(e.c0_f_per_m, f.c0_f_per_m, rtol=EXACT, atol=0.0)


def test_rerunning_a_variant_set_solves_nothing_and_hits_every_cut(tmp_path):
    """Gate: a set of three variants (εr, tanδ, core thickness) on the strip (no copper beyond the window,
    so no A9 probe: every cache lookup is a cut's), run twice on one cache: the first solves, the second
    solves nothing, misses nothing, and its cut hits are cuts × variants (each variant's distinct cuts)."""
    board = Board.open(_strip(tmp_path, epsilon_r=4.3, loss_tangent=0.02))
    st = board_si_stackup(board)
    d = ("F.Cu", "B.Cu")
    variants = [V.StackupVariant("εr 4.6", MaterialOverrides(dielectrics=(DielectricOverride(d, 4.6),))),
                V.StackupVariant("tanδ 0.012",
                                 MaterialOverrides(dielectrics=(DielectricOverride(d, None, 0.012),))),
                V.StackupVariant("0.25 mm", dielectric_thickness_mm=((d, 0.25),))]
    cache = _fresh(tmp_path)
    first = V.extract_variants(board, _legs(board), STRIP_REFS, st, variants, cache=cache)
    assert all(r.counts["solves"] > 0 and r.counts["probes"] == 0 for r in first)
    again = V.extract_variants(board, _legs(board), STRIP_REFS, st, variants, cache=cache)
    cuts = [r.counts["distinct_cuts"] for r in again]
    assert cuts == [r.counts["distinct_cuts"] for r in first]
    for r in again:
        assert (r.counts["solves"], r.counts["misses"], r.counts["probes"]) == (0, 0, 0)
        assert r.counts["cut_hits"] == r.counts["distinct_cuts"]
    assert sum(r.counts["cut_hits"] for r in again) == sum(cuts) == cuts[0] * len(variants)
    keys = [r.legs[0].extraction.segments[0].cut_keys[1] for r in again]
    assert len(set(keys)) == len(variants)                          # one cache key per variant


def test_variant_names_must_be_unique(tmp_path):
    board = syn.microstrip_board()
    v = V.StackupVariant("a")
    with pytest.raises(ValueError, match="unique"):
        V.extract_variants(board, _legs(board, "SIG", ("U1", "1"), ("U2", "1")), ("GND",),
                           syn.si_materials(), [v, v])


# ====================================================================== Task 4.1: material ranges


@pytest.fixture(scope="module")
def default_strip(tmp_path_factory):
    """The strip with a 0.2 mm core whose εr is not in the file (the cited default) and a 20 µm solder
    mask on both sides without εr (the cited default), its tanδ given: its channel and its ranges."""
    tmp = tmp_path_factory.mktemp("default_strip")
    board = Board.open(_strip(tmp, loss_tangent=0.02, mask_mm=0.02))
    st = board_si_stackup(board)
    cache = X.ExtractionCache(tmp / "cache")
    (g, p), = _legs(board)
    ext = X.extract_channel(board, g, p, STRIP_REFS, st, cache=cache)
    ranges = V.material_ranges(ext, st, temp_c=20.0, t_r_s=1e-9, cache=cache)
    return board, st, ext, {r.key: r for r in ranges}, cache


def test_every_default_used_gets_a_range_and_nothing_else(default_strip):
    _, st, _, ranges, _ = default_strip
    assert set(ranges) == {"epsilon_r:dielectric 1", "solder_mask_epsilon_r:F.Mask",
                           "solder_mask_epsilon_r:B.Mask", "copper_resistivity_ohm_m", "copper_tempco_per_k"}
    for r in ranges.values():
        assert r.source == "default"
        assert any((m.value, m.typical_range) == (r.value, (r.low, r.high)) for m in DEFAULTS.values())
        assert "UNVERIFIED" in r.text and r.text.startswith("assumed ")
        assert r.z_minus_pct is not None and r.z_plus_pct is not None and "Z0 -" in r.text


def test_masked_microstrip_a_higher_mask_epsilon_r_lowers_z0(default_strip):
    """Gate (sign only): the top mask over the F.Cu line, at the high end of its range, gives a strictly
    lower Z0 than at the low end, and the value between them."""
    _, _, ext, ranges, _ = default_strip
    r = ranges["solder_mask_epsilon_r:F.Mask"]
    assert r.sections
    for s in r.sections:
        assert s.z_high_end_ohm < s.z_ohm < s.z_low_end_ohm
        assert s.delay_high_end_s > s.delay_s > s.delay_low_end_s
    assert r.z_minus_pct > 0 and r.z_plus_pct > 0


def test_a_default_epsilon_r_range_is_re_extracted_on_the_nominal_cuts(default_strip):
    """εr of the core at its range's ends, everything else fixed: the varied cut is the nominal one with
    only that band's εr changed (the bands equal the sections' own for that stackup), same mesh; Z0 falls
    and the delay rises with εr; the text gives −a/+b and the delay range; each end's cache counts."""
    board, st, ext, ranges, _ = default_strip
    r = ranges["epsilon_r:dielectric 1"]
    seg = ext.segments[0]
    lo_st = apply_overrides(st, MaterialOverrides(dielectrics=(DielectricOverride(("F.Cu", "B.Cu"), r.low),)))
    varied = V.cut_with(seg.cut, r.key, r.low)
    assert varied.dielectrics == dielectric_bands(board, lo_st) and varied.masks == seg.cut.masks
    assert varied.copper == seg.cut.copper and varied.window_mm == seg.cut.window_mm
    assert seg.cut.key == seg.cut_keys[1] and varied.key != seg.cut.key
    s = r.sections[0]
    assert s.z_low_end_ohm > s.z_ohm > s.z_high_end_ohm and s.delay_low_end_s < s.delay_s < s.delay_high_end_s
    assert r.z_minus_pct == pytest.approx(100 * (1 - s.z_high_end_ohm / s.z_ohm), rel=EXACT)
    assert r.z_plus_pct == pytest.approx(100 * (s.z_low_end_ohm / s.z_ohm - 1), rel=EXACT)
    assert f"over {r.low:g}-{r.high:g}" in r.text and "delay -" in r.text
    assert s.z_pct == pytest.approx((r.z_minus_pct, r.z_plus_pct), rel=EXACT)     # one section
    (line,) = r.section_texts
    assert line.startswith(f"assumed {r.what} = 3.95 (default): leg 0 segment 0") and "Z0 -" in line
    assert r.counts["low"]["solves"] + r.counts["low"]["cut_hits"] == r.counts["low"]["distinct_cuts"] == 1
    assert r.loss_minus_pct is None and r.r_dc_minus_pct is None


def test_a_loss_tangent_range_feeds_only_the_loss_estimate(tmp_path):
    """tanδ at its range's ends: Z0 and the delay do not move (to round-off: the potentials do not
    depend on tanδ), the dielectric loss does, in the direction of tanδ; with an edge time the
    section's α_d at f_k (Task 2.8's estimate)."""
    board = Board.open(_strip(tmp_path, epsilon_r=4.3))
    st = board_si_stackup(board)
    cache = _fresh(tmp_path)
    ext = X.extract_channel(board, *_legs(board)[0], STRIP_REFS, st, cache=cache)
    (r,) = [x for x in V.material_ranges(ext, st, temp_c=20.0, t_r_s=5e-10, cache=cache)
            if x.key == "loss_tangent:dielectric 1"]
    s = r.sections[0]
    assert _rel(s.z_low_end_ohm, s.z_ohm) <= EXACT and _rel(s.z_high_end_ohm, s.z_ohm) <= EXACT
    assert r.z_minus_pct <= 100 * EXACT and r.z_plus_pct <= 100 * EXACT
    assert s.alpha_d_low_end_np_per_m < s.alpha_d_np_per_m < s.alpha_d_high_end_np_per_m
    assert r.loss_minus_pct > 0 and r.loss_plus_pct > 0 and "dielectric loss -" in r.text
    lo, hi = r.low, r.high
    v = st.dielectrics[0].sublayers[0].loss_tangent.value
    assert r.loss_plus_pct == pytest.approx(100 * (hi / v - 1), rel=EXACT)  # one lossy band: α_d ∝ tanδ
    assert r.loss_minus_pct == pytest.approx(100 * (1 - lo / v), rel=EXACT)
    (no_edge,) = [x for x in V.material_ranges(ext, st, temp_c=20.0, cache=cache)
                  if x.key == "loss_tangent:dielectric 1"]
    assert no_edge.sections[0].alpha_d_np_per_m is None and no_edge.loss_plus_pct == pytest.approx(
        r.loss_plus_pct, rel=EXACT)
    assert (no_edge.counts["low"]["solves"], no_edge.counts["high"]["solves"]) == (0, 0)
    assert lo < v < hi


def test_copper_ranges_scale_r_dc_only(default_strip):
    """ρ20 and α: no extraction (Z0 and the delay do not depend on them); R_dc ∝ ρ(T) = ρ20 (1 + α (T −
    20 °C)), so at 20 °C α moves nothing."""
    _, st, _, ranges, _ = default_strip
    rho = ranges["copper_resistivity_ohm_m"]
    v, (lo, hi) = st.copper_resistivity_ohm_m.value, st.copper_resistivity_ohm_m.typical_range
    assert rho.r_dc_minus_pct == pytest.approx(100 * (1 - lo / v), rel=EXACT)
    assert rho.r_dc_plus_pct == pytest.approx(100 * (hi / v - 1), rel=EXACT)
    s = rho.sections[0]
    assert s.r_dc_low_end_ohm_per_m < s.r_dc_ohm_per_m < s.r_dc_high_end_ohm_per_m
    assert (rho.z_minus_pct, rho.z_plus_pct) == (0.0, 0.0) and "R_dc -" in rho.text
    assert rho.counts["low"]["solves"] == 0 and rho.counts["high"]["solves"] == 0
    alpha = ranges["copper_tempco_per_k"]
    assert (alpha.r_dc_minus_pct, alpha.r_dc_plus_pct) == (0.0, 0.0)


def test_a_section_without_a_reference_is_not_ranged_never_zero(tmp_path):
    """No silent physics: on the line over a plane gap the gap's segment (no Z) is left out and listed;
    on a line with no reference at all, every default it uses is listed with no percentage (None, never
    0) and a "not ranged" text."""
    cache = _fresh(tmp_path)
    snap = syn.no_reference_board()
    st = board_si_stackup(snap)
    ch = X.extract_channel(snap, *_legs(snap, syn.NoReference.NET, ("U1", "1"), ("U2", "1"))[0], ("GND",),
                           st, cache=cache)
    gap = [s for s in ch.segments if s.extraction.z_line_ohm is None]
    assert gap
    for r in V.material_ranges(ch, st, temp_c=20.0, cache=cache):
        assert r.z_minus_pct is not None and len(r.sections) == len(ch.segments) - len(gap)
        assert any("no reference" in w for w in r.not_ranged)
    bare = SyntheticBoard("si_no_reference_at_all", syn.si_stackup())
    for ref, x in (("U1", 0.0), ("U2", 20.0)):
        bare.square_pad(ref, "1", "SIG", x, 0.0, 0.6)
    bare.track("SIG", syn.F, 0.15, (0.0, 0.0), (20.0, 0.0))
    bare.square_pad("J9", "1", "GND", 100.0, 100.0, 0.6)          # the reference net, far away
    bare = bare.snapshot()
    st = board_si_stackup(bare)
    ch = X.extract_channel(bare, *_legs(bare, "SIG", ("U1", "1"), ("U2", "1"))[0], ("GND",), st, cache=cache)
    assert all(s.extraction.z_line_ohm is None for s in ch.segments)
    ranges = V.material_ranges(ch, st, temp_c=20.0, cache=cache)
    assert {r.key for r in ranges} >= {"copper_resistivity_ohm_m", "copper_tempco_per_k"}
    for r in ranges:
        assert (r.z_minus_pct, r.z_plus_pct, r.loss_plus_pct, r.r_dc_plus_pct) == (None, None, None, None)
        assert "not ranged" in r.text and "Z0 -" not in r.text and r.sections == () and r.not_ranged


def test_ranges_of_a_variant_take_its_legs_and_stackup(tmp_path):
    """The ranges of a variant: material_ranges on its legs' extractions and its own SI stackup (the
    variant's εr is source "project", so only the other defaults are ranged)."""
    board = Board.open(_strip(tmp_path, loss_tangent=0.02))
    st = board_si_stackup(board)
    over = MaterialOverrides(dielectrics=(DielectricOverride(("F.Cu", "B.Cu"), 4.2),))
    v = V.StackupVariant("εr 4.2", over)
    cache = _fresh(tmp_path)
    (ve,) = V.extract_variants(board, _legs(board), STRIP_REFS, st, [v], cache=cache)
    ranges = V.material_ranges([leg.extraction for leg in ve.legs], ve.stackup, temp_c=20.0, cache=cache)
    assert {r.key for r in ranges} == {"copper_resistivity_ohm_m", "copper_tempco_per_k"}
    nominal = V.material_ranges(X.extract_channel(board, *_legs(board)[0], STRIP_REFS, st, cache=cache), st,
                                temp_c=20.0, cache=cache)
    assert "epsilon_r:dielectric 1" in {r.key for r in nominal}


def test_ranges_rerun_solve_nothing(default_strip):
    _, st, ext, _, cache = default_strip
    again = V.material_ranges(ext, st, temp_c=20.0, t_r_s=1e-9, cache=cache)
    for r in again:
        for end in ("low", "high"):
            assert r.counts[end]["solves"] == 0 and r.counts[end]["misses"] == 0
            assert r.counts[end]["cut_hits"] == r.counts[end]["distinct_cuts"]


def test_examples_show_the_z0_range_of_every_assumed_material():
    """Gate (E4 M4): on the SI example (examples/si/si.kipi.json, the channel CLK: U1.1 → R1 → U2.1 over
    GND on In1.Cu) every material the result assumes (a "default" in its assumptions) shows its Z0 range.
    There εr is the board's, so the assumed ones are the three tanδ and the copper's ρ and α: none moves
    Z0 (tanδ re-extracted, ρ and α by construction), their effects are on the loss and R_dc."""
    board = Board.open(REPO / "examples" / "si" / "si.kipi.json")
    st = board_si_stackup(board)
    refs = {"In1.Cu": ("GND",)}
    exts = [X.extract_channel(board, g, p, refs, st)
            for g, p in (_legs(board, "CLK_DRV", ("U1", "1"), ("R1", "1"))[0],
                         _legs(board, "CLK", ("R1", "2"), ("U2", "1"))[0])]
    ranges = V.material_ranges(exts, st, temp_c=20.0, t_r_s=1e-9)
    assumed = [a for a in st.assumptions if "is a default" in a]
    assert len(ranges) == len(assumed) == 5
    for r in ranges:
        assert r.z_minus_pct is not None and r.z_minus_pct <= 100 * EXACT and r.z_plus_pct <= 100 * EXACT
        assert "Z0 -0/+0 %" in r.text and "UNVERIFIED" in r.text
        assert {s.leg for s in r.sections} == {0, 1}
    by = {r.key: r for r in ranges}
    d1 = by["loss_tangent:dielectric 1"]
    assert d1.loss_minus_pct > 0 and d1.loss_plus_pct > 0
    assert len(d1.leg_delays_s) == 2
