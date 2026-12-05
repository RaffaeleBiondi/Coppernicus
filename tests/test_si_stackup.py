"""SI stackup: values and sources read from synthetic ``.kicad_pcb`` text (synthetic numbers only)."""

from __future__ import annotations

import dataclasses

import pytest

from coppernicus.engine import synthetic
from coppernicus.engine.board import Board, EngineError
from coppernicus.engine.si.stackup import (
    DEFAULT_WINDOW_H_FACTOR,
    DEFAULTS,
    DielectricOverride,
    MaterialOverrides,
    SiStackup,
    apply_overrides,
    default_window_mm,
    read_si_stackup,
)

EXACT = 1e-9        # GC9: exact-by-construction identities (the same arithmetic, a stored or parsed
                    # value, a sum of exact inputs): 1e-9 relative, no absolute floor

HEAD = '(kicad_pcb (version 20240108) (generator "pcbnew")\n  (general (thickness 1.6))\n'
LAYERS = '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal))\n'


def board(stack_body: str, tmp_path, with_stackup: bool = True):
    setup = f"  (setup (stackup {stack_body}))\n" if with_stackup else "  (setup)\n"
    p = tmp_path / "t.kicad_pcb"
    p.write_text(HEAD + LAYERS + setup + ")\n", encoding="utf-8")
    return p


FULL = (
    '(layer "F.SilkS" (type "Top Silk Screen"))'
    '(layer "F.Paste" (type "Top Solder Paste"))'
    '(layer "F.Mask" (type "Top Solder Mask") (color "Green") (thickness 0.02) (material "SM")'
    ' (epsilon_r 3.3) (loss_tangent 0))'
    '(layer "F.Cu" (type "copper") (thickness 0.035))'
    '(layer "dielectric 1" (type "core") (thickness 0.2) (material "FR4") (epsilon_r 4.2)'
    ' (loss_tangent 0.018))'
    '(layer "B.Cu" (type "copper") (thickness 0.035))'
    '(layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.015))'
)


def test_values_read_from_board_have_board_source(tmp_path, si_row):
    si_row("1.1-board-values", case="loss tangent and mask er given")
    s = read_si_stackup(board(FULL, tmp_path))
    assert len(s.dielectrics) == 1
    d = s.dielectrics[0]
    assert d.between == ("F.Cu", "B.Cu")
    sub = d.sublayers[0]
    assert (sub.thickness_mm, sub.material) == (0.2, "FR4")
    assert (sub.epsilon_r.value, sub.epsilon_r.source) == (4.2, "board")
    assert (sub.loss_tangent.value, sub.loss_tangent.source) == (0.018, "board")
    assert s.mask_top.epsilon_r.value == 3.3 and s.mask_top.epsilon_r.source == "board"
    assert s.mask_top.thickness_mm == 0.02


def test_missing_loss_tangent_and_mask_er_use_cited_defaults_listed_in_assumptions(tmp_path, si_row):
    si_row("1.1-defaults", case="missing values")
    body = (
        '(layer "F.Cu" (type "copper") (thickness 0.035))'
        '(layer "dielectric 1" (type "core") (thickness 0.2) (material "FR4") (epsilon_r 4.2))'
        '(layer "B.Cu" (type "copper") (thickness 0.035))'
        '(layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.015))'
    )
    s = read_si_stackup(board(body, tmp_path))
    sub = s.dielectrics[0].sublayers[0]
    assert sub.epsilon_r.source == "board"
    tan = sub.loss_tangent
    assert tan.source == "default" and tan.value == DEFAULTS["fr4_loss_tangent"].value
    assert tan.citation and tan.typical_range[0] < tan.value < tan.typical_range[1]
    assert s.mask_top is None                       # no top mask layer in this stackup
    assert s.mask_bottom.thickness_mm == 0.015
    assert s.mask_bottom.epsilon_r.source == "default"
    text = "\n".join(s.assumptions)
    assert "loss tangent" in text and "dielectric 1" in text
    assert "solder mask" in text and "B.Mask" in text and tan.citation[:20] in text
    assert "copper resistivity" in text


def test_zero_values_count_as_not_given(tmp_path):
    body = (FULL.replace("(epsilon_r 4.2)", "(epsilon_r 0)")
            .replace("(loss_tangent 0.018)", "(loss_tangent 0)"))
    sub = read_si_stackup(board(body, tmp_path)).dielectrics[0].sublayers[0]
    assert sub.epsilon_r.source == "default" and sub.loss_tangent.source == "default"


def test_sublayers_and_two_dielectrics(tmp_path):
    body = (
        '(layer "F.Cu" (type "copper") (thickness 0.035))'
        '(layer "dielectric 1" (type "prepreg") (thickness 0.1) (material "A") (epsilon_r 4.0)'
        ' (loss_tangent 0.01) addsublayer (thickness 0.05) (material "B") (epsilon_r 3.6))'
        '(layer "In1.Cu" (type "copper") (thickness 0.0175))'
        '(layer "dielectric 2" (type "core") (thickness 1.0) (material "FR4") (epsilon_r 4.5)'
        ' (loss_tangent 0.02))'
        '(layer "B.Cu" (type "copper") (thickness 0.035))'
    )
    s = read_si_stackup(board(body, tmp_path))
    d1, d2 = s.dielectrics
    assert d1.between == ("F.Cu", "In1.Cu") and d2.between == ("In1.Cu", "B.Cu")
    a, b = d1.sublayers
    assert (a.thickness_mm, a.epsilon_r.value, a.loss_tangent.source) == (0.1, 4.0, "board")
    assert (b.thickness_mm, b.material, b.epsilon_r.value) == (0.05, "B", 3.6)
    assert b.loss_tangent.source == "default"
    assert d1.thickness_mm == pytest.approx(0.15, rel=EXACT, abs=0.0)


def test_no_stackup_block_is_reported(tmp_path):
    s = read_si_stackup(board("", tmp_path, with_stackup=False))
    assert s.dielectrics == () and s.mask_top is None
    assert any("no stackup" in a.lower() for a in s.assumptions)


def test_overrides_apply_with_project_source(tmp_path):
    s = read_si_stackup(board(FULL, tmp_path))
    ov = MaterialOverrides(
        dielectrics=(DielectricOverride(between=("F.Cu", "B.Cu"), epsilon_r=4.4, loss_tangent=0.025),),
        solder_mask_epsilon_r=3.9, copper_resistivity_ohm_m=1.8e-8)
    t = apply_overrides(s, ov)
    sub = t.dielectrics[0].sublayers[0]
    assert (sub.epsilon_r.value, sub.epsilon_r.source) == (4.4, "project")
    assert (sub.loss_tangent.value, sub.loss_tangent.source) == (0.025, "project")
    assert t.mask_top.epsilon_r.source == "project" and t.mask_top.epsilon_r.value == 3.9
    assert t.mask_bottom.epsilon_r.value == 3.9
    assert t.copper_resistivity_ohm_m.source == "project"
    assert t.copper_tempco_per_k.source == "default"
    assert s.dielectrics[0].sublayers[0].epsilon_r.value == 4.2        # original untouched
    assert "copper resistivity" not in "\n".join(t.assumptions)


def test_override_naming_unknown_dielectric_is_an_error(tmp_path):
    s = read_si_stackup(board(FULL, tmp_path))
    with pytest.raises(EngineError, match="In1.Cu"):
        apply_overrides(s, MaterialOverrides(
            dielectrics=(DielectricOverride(between=("F.Cu", "In1.Cu"), epsilon_r=4.0),)))
    with pytest.raises(EngineError, match="epsilon_r"):
        apply_overrides(s, MaterialOverrides(
            dielectrics=(DielectricOverride(between=("F.Cu", "B.Cu"), epsilon_r=-1.0),)))


def test_copper_resistivity_temperature():
    s = SiStackup.empty()
    assert s.copper_resistivity_at(20.0) == pytest.approx(1.7241e-8, rel=1e-12, abs=0.0)
    assert s.copper_resistivity_at(120.0) == pytest.approx(1.7241e-8 * (1 + 0.00393 * 100), rel=1e-12,
                                                           abs=0.0)


def test_every_default_is_cited_and_in_range(si_row):
    si_row("1.1-defaults", case="every default cited, in its range")
    assert DEFAULTS
    for key, m in DEFAULTS.items():
        assert m.source == "default", key
        assert len(m.citation) > 30, key
        lo, hi = m.typical_range
        assert lo < m.value < hi, key


def test_unreadable_file_is_an_engine_error(tmp_path):
    p = tmp_path / "x.kicad_pcb"
    p.write_text("not a board", encoding="utf-8")
    with pytest.raises(EngineError):
        read_si_stackup(p)


def test_unusual_shapes_become_warnings(tmp_path):
    body = (
        '(layer "dielectric 0" (type "core") (thickness 0.1) (epsilon_r 4.0))'
        '(layer "F.Cu" (type "copper") (thickness 0.035))'
        '(layer "dielectric 1" (type "core") (epsilon_r 4.0))'
        '(layer "B.Cu" (type "copper") (thickness 0.035))'
        '(layer "dielectric 2" (type "core") (thickness 0.1))'
        '(layer "F.Mask" (type "Top Solder Mask"))(layer "F.Mask" (type "Top Solder Mask"))'
        '(layer "Strange" (type "weird"))'
    )
    s = read_si_stackup(board(body, tmp_path))
    text = "\n".join(s.warnings)
    assert len(s.dielectrics) == 1
    for needle in ("dielectric 0", "no thickness", "dielectric 2", "second top solder mask", "Strange"):
        assert needle in text


def test_mask_override_without_mask_is_an_error_and_zero_tangent_is_allowed(tmp_path):
    body = (
        '(layer "F.Cu" (type "copper") (thickness 0.035))'
        '(layer "dielectric 1" (type "core") (thickness 0.2) (epsilon_r 4.2))'
        '(layer "B.Cu" (type "copper") (thickness 0.035))'
    )
    s = read_si_stackup(board(body, tmp_path))
    with pytest.raises(EngineError, match="no solder mask"):
        apply_overrides(s, MaterialOverrides(solder_mask_epsilon_r=3.5))
    t = apply_overrides(s, MaterialOverrides(
        dielectrics=(DielectricOverride(between=("F.Cu", "B.Cu"), loss_tangent=0.0),)))
    assert t.dielectrics[0].sublayers[0].loss_tangent.value == 0.0


def test_judgement_and_unverified_labels_present():
    assert "UNVERIFIED" in DEFAULTS["copper_resistivity_ohm_m"].citation
    assert "UNVERIFIED" in DEFAULTS["copper_tempco_per_k"].citation
    assert "1 MHz" in DEFAULTS["solder_mask_epsilon_r"].citation
    assert "1 GHz" in DEFAULTS["fr4_epsilon_r"].citation


# ---------------------------------------------------------------------- the default window (fix round 1, I1)

def test_the_default_window_is_30_h_of_the_nearest_dielectric():
    """The SI boards: 0.2 mm between neighbouring copper layers, so 30 x 0.2 = 6 mm on every layer
    (the same definition as task 1.4's coupling window)."""
    snap = synthetic.microstrip_board()
    assert DEFAULT_WINDOW_H_FACTOR == 30
    assert [default_window_mm(snap, lid) for lid in synthetic.SiLine.LAYERS] == [6.0] * 4
    assert default_window_mm(Board(snap), synthetic.F) == 6.0


def test_the_default_window_takes_the_smaller_gap_and_rounds_to_a_micrometre():
    """F.Cu | 0.1234567 | In1.Cu | 0.3 | In2.Cu | 0.3 | B.Cu: 30 x 0.1234567 = 3.703701 -> 3.704 mm
    on F.Cu and In1.Cu (its smaller gap), 30 x 0.3 = 9 mm on In2.Cu and B.Cu."""
    stack = synthetic.four_layer_stackup(copper=(synthetic.OZ1,) * 4, diel=(0.1234567, 0.3, 0.3))
    snap = dataclasses.replace(synthetic.microstrip_board(), stackup=stack)
    assert [default_window_mm(snap, lid) for lid in synthetic.SiLine.LAYERS] == [3.704, 3.704, 9.0, 9.0]


def test_the_default_window_raises_without_a_dielectric_next_to_the_layer():
    snap = synthetic.microstrip_board()
    with pytest.raises(EngineError, match="99"):
        default_window_mm(snap, 99)
    alone = [c for c in snap.stackup.copper if c.id == synthetic.F]
    one = dataclasses.replace(snap, stackup=dataclasses.replace(snap.stackup, copper=alone))
    with pytest.raises(EngineError, match="no dielectric next to F.Cu"):
        default_window_mm(one, synthetic.F)
