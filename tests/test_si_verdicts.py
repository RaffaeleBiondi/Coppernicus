"""Verdicts under spec D8 and its refinement (Task 2.5): every judged item cites its source.

Sources: IBIS Vinh/Vinl and [Model Spec] S_overshoot_high/low (file, model, keyword, column),
a JESD8 preset the user chose (name and citation), the user's ``limits`` and thresholds. Without
a source an item is not judged: thresholds absent -> levels, crossings, noise margins
``not_judged`` (exact reason, D8 refinement: the IBIS 0.8/2.0 V default is never used); delay,
settling, ringback, rise/fall time without a user limit -> ranked and ``not_judged``.
[Model Spec] D_overshoot (dynamic): beyond D fails; between S and D the IBIS 4.2 time rule.

The IBIS citations come from the invented synthetic file ``tests/data/ibis/synthetic_io33.ibs``
(read, never changed) and from small inline invented fixtures. The waveforms are piecewise-linear
with breakpoints on the samples, so every measured number is exact and each verdict is decided
by construction (exact comparisons on verdict and source fields).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from coppernicus.engine.si.ibis.parser import parse_ibis_file, parse_ibis_text
from coppernicus.engine.si.measure import FALLING, RISING, Edge, measure_edge, pad_to_pad_delay
from coppernicus.si_verdicts import (
    ASSUMPTIONS,
    FAIL,
    LIMIT_KEYS,
    NO_THRESHOLDS_REASON,
    NOT_JUDGED,
    PASS,
    Source,
    Thresholds,
    Verdict,
    check_limits,
    combine,
    held,
    ibis_overshoot_limits,
    ibis_thresholds,
    judge_delay,
    judge_edge,
    overshoot_levels,
    preset_thresholds,
    ranked,
    resolve_thresholds,
    user_thresholds,
)

SYNTHETIC = Path(__file__).parent / "data" / "ibis" / "synthetic_io33.ibs"
T1 = np.arange(0, 5001) * 1e-12                  # 1 ps samples, 0 .. 5 ns
EDGE = Edge(RISING, 1e-9, 5e-9)
REL = 1e-9          # exact-by-construction identities (global constraint 9)


def _pwl(points) -> np.ndarray:
    tp, vp = zip(*points)
    return np.interp(T1, np.asarray(tp, float), np.asarray(vp, float))


def _ring(peak_v=3.6, dip_v=2.6, v_high=3.3):
    """A rising edge from 0 at 1 ns: peak at 1.2 ns, ringback dip at 1.35 ns, settles at v_high."""
    return _pwl([(1.0e-9, 0.0), (1.2e-9, peak_v), (1.35e-9, dip_v), (1.5e-9, v_high + 0.1),
                 (1.65e-9, v_high - 0.05), (1.8e-9, v_high)])


def _measure(v, th: Thresholds | None, band=None, edge=EDGE, lim=None):
    return measure_edge(T1, v, edge, v_low_v=0.0, v_high_v=3.3,
                        vinl_v=None if th is None else th.vinl_v,
                        vinh_v=None if th is None else th.vinh_v, settle_band_v=band,
                        limit_levels_v=None if lim is None else overshoot_levels(lim))


def _by_item(verdicts):
    out = {}
    for x in verdicts:
        out.setdefault(x.item, []).append(x)
    return out


@pytest.fixture(scope="module")
def synthetic():
    return parse_ibis_file(SYNTHETIC)


INVENTED = """\
[IBIS Ver]   4.2
[File Name]  invented_rx.ibs
[File Rev]   1.0
[Component]  INVENTED_RX
[Manufacturer] nobody
[Package]
R_pkg 0 NA NA
L_pkg 0 NA NA
C_pkg 0 NA NA
[Pin] signal_name model_name
1  IN_DYN  rx_dyn
2  IN_PLAIN rx_plain
3  IN_HYST rx_hyst
4  IN_HALF rx_half
5  IN_FAST rx_fast
6  IN_NOTIME rx_notime
7  IN_AREA rx_area
8  IN_DONLY rx_donly
[Model] rx_dyn
Model_type Input
C_comp 1p NA NA
[Model Spec]
| sub  typ  min  max
Vinh   2.1  2.0  2.2
Vinl   0.7  NA   0.75
S_overshoot_high 3.8 NA NA
S_overshoot_low  -0.5 NA NA
D_overshoot_high 4.3 NA NA
D_overshoot_low  -1.0 NA NA
D_overshoot_time 1n NA NA
[Voltage Range] 3.3 3.0 3.6
[Model] rx_plain
Model_type Input
Vinl = 0.9
Vinh = 1.9
C_comp 1p NA NA
[Voltage Range] 3.3 3.0 3.6
[Model] rx_hyst
Model_type Input
Vinl = 0.8
Vinh = 2.0
C_comp 1p NA NA
[Model Spec]
| sub  typ  min  max
Vinh+  2.0  NA   NA
Vinh-  1.6  NA   NA
Vinl+  1.1  NA   NA
Vinl-  0.8  NA   NA
[Voltage Range] 3.3 3.0 3.6
[Model] rx_half
Model_type Input
Vinl = 0.8
Vinh = 2.0
C_comp 1p NA NA
[Model Spec]
| sub  typ  min  max
Vinh+  2.0  NA   NA
[Voltage Range] 3.3 3.0 3.6
[Model] rx_fast
Model_type Input
Vinl = 0.8
Vinh = 2.0
C_comp 1p NA NA
[Model Spec]
| sub  typ  min  max
S_overshoot_high 3.8 NA NA
D_overshoot_high 4.3 NA NA
D_overshoot_time 10p NA NA
[Voltage Range] 3.3 3.0 3.6
[Model] rx_notime
Model_type Input
Vinl = 0.8
Vinh = 2.0
C_comp 1p NA NA
[Model Spec]
| sub  typ  min  max
S_overshoot_high 3.8 NA NA
D_overshoot_high 4.3 NA NA
[Voltage Range] 3.3 3.0 3.6
[Model] rx_area
Model_type Input
Vinl = 0.8
Vinh = 2.0
C_comp 1p NA NA
[Model Spec]
| sub  typ  min  max
S_overshoot_high 3.8 NA NA
D_overshoot_high 4.3 NA NA
D_overshoot_time 1n NA NA
D_overshoot_area_h 1e-10 NA NA
[Voltage Range] 3.3 3.0 3.6
[Model] rx_donly
Model_type Input
Vinl = 0.8
Vinh = 2.0
C_comp 1p NA NA
[Model Spec]
| sub  typ  min  max
D_overshoot_high 4.3 NA NA
[Voltage Range] 3.3 3.0 3.6
[End]
"""


@pytest.fixture(scope="module")
def invented():
    return parse_ibis_text(INVENTED, "invented_rx.ibs")


# ---------------------------------------------------------------------------- IBIS sources

def test_ibis_thresholds_from_model_spec_with_file_model_keyword_and_column(synthetic):
    """The synthetic file's SYN_LVC33_DRV12 has Vinh/Vinl under [Model] and under [Model Spec]:
    [Model Spec] overrides (IBIS 4.2 [Model Spec] usage rules); its min/max columns are NA, so
    the typ column is used at every corner, and that is noted."""
    m = synthetic.models["SYN_LVC33_DRV12"]
    th, notes = ibis_thresholds(m, file=synthetic.file, corner="typ")
    assert (th.vinl_v, th.vinh_v) == (0.8, 2.0)
    assert th.vinh_source == Source(kind="ibis", file="synthetic_io33.ibs", model="SYN_LVC33_DRV12",
                                    keyword="[Model Spec] Vinh", corner="typ")
    assert th.vinl_source.keyword == "[Model Spec] Vinl"
    th_min, notes_min = ibis_thresholds(m, file=synthetic.file, corner="min")
    assert th_min.vinh_v == 2.0 and th_min.vinh_source.corner == "typ"
    assert any("NA in the min column" in n and "Vinh" in n for n in notes_min)
    assert "synthetic_io33.ibs" in th.vinh_source.text() and "SYN_LVC33_DRV12" in th.vinh_source.text()


def test_ibis_thresholds_corner_columns_and_model_keyword_fallback(invented):
    """[Model Spec] columns follow the corner (min 2.0, max 2.2 for Vinh; Vinl min NA -> typ);
    a model with Vinh/Vinl only under [Model] cites "[Model] Vinh" with no column."""
    dyn = invented.models["rx_dyn"]
    assert ibis_thresholds(dyn, file=invented.file, corner="min")[0].vinh_v == 2.0
    th_max, _ = ibis_thresholds(dyn, file=invented.file, corner="max")
    assert (th_max.vinl_v, th_max.vinh_v) == (0.75, 2.2)
    assert th_max.vinh_source.corner == "max"
    plain, _ = ibis_thresholds(invented.models["rx_plain"], file=invented.file, corner="max")
    assert (plain.vinl_v, plain.vinh_v) == (0.9, 1.9)
    assert plain.vinh_source == Source(kind="ibis", file="invented_rx.ibs", model="rx_plain",
                                       keyword="[Model] Vinh")


def test_hysteresis_thresholds_replace_vinl_vinh_and_are_not_judged(invented):
    """IBIS 4.2 [Model Spec]: all four hysteresis thresholds (Vinh+, Vinh-, Vinl+, Vinl-) replace
    Vinl/Vinh; 0.6 does not support hysteresis, so such a model gives no thresholds (not judged,
    never judged against the replaced Vinl/Vinh). With only some of them, Vinl/Vinh stay in effect."""
    th, notes = ibis_thresholds(invented.models["rx_hyst"], file=invented.file, corner="typ")
    assert th is None and any("replace Vinl/Vinh" in n for n in notes)
    half, notes = ibis_thresholds(invented.models["rx_half"], file=invented.file, corner="typ")
    assert (half.vinl_v, half.vinh_v) == (0.8, 2.0) and half.vinh_source.keyword == "[Model] Vinh"
    assert any("stay in effect" in n for n in notes)


def test_ibis_model_without_thresholds_gives_none_and_says_why(synthetic):
    """SYN_LVC33_DRV8 (3-state) has no Vinh/Vinl: no thresholds, and the IBIS default 0.8/2.0 V
    is not used (D8 refinement)."""
    th, notes = ibis_thresholds(synthetic.models["SYN_LVC33_DRV8"], file=synthetic.file, corner="typ")
    assert th is None
    assert any("no Vinh" in n for n in notes)
    with pytest.raises(ValueError):
        ibis_thresholds(synthetic.models["SYN_LVC33_DRV8"], file=synthetic.file, corner="nominal")


def test_ibis_static_overshoot_limits_follow_the_corner(synthetic):
    """S_overshoot_high has all three columns (3.85 / 3.685 / 4.015); S_overshoot_low only typ
    (-0.55 at every corner, the NA columns noted). No D_overshoot in this model."""
    m = synthetic.models["SYN_LVC33_DRV12"]
    lim = ibis_overshoot_limits(m, file=synthetic.file, corner="typ")
    assert (lim.high_v, lim.low_v) == (3.85, -0.55)
    assert lim.high_source == Source(kind="ibis", file="synthetic_io33.ibs", model="SYN_LVC33_DRV12",
                                     keyword="[Model Spec] S_overshoot_high", corner="typ")
    assert ibis_overshoot_limits(m, file=synthetic.file, corner="min").high_v == 3.685
    mx = ibis_overshoot_limits(m, file=synthetic.file, corner="max")
    assert mx.high_v == 4.015 and mx.low_v == -0.55 and mx.low_source.corner == "typ"
    assert lim.dynamic_high_v is None and lim.dynamic_low_v is None
    drv8 = synthetic.models["SYN_LVC33_DRV8"]
    assert ibis_overshoot_limits(drv8, file=synthetic.file, corner="typ") is None


# ---------------------------------------------------------------------------- the four paths

def test_ibis_path_pass_with_every_source_cited(synthetic, si_row):
    """IBIS thresholds and static overshoot limits, a clean edge (peak 3.6 V <= 3.85 V, dip 2.6 V
    above VIH): levels reached, one crossing of each threshold, noise margin 1.3 V, peak within
    S_overshoot_high, trough within S_overshoot_low: all pass, each citing file, model, keyword."""
    si_row("2.5-verdict-sources", case="IBIS Vinh/Vinl and [Model Spec]")
    m = synthetic.models["SYN_LVC33_DRV12"]
    th, _ = ibis_thresholds(m, file=synthetic.file, corner="typ")
    lim = ibis_overshoot_limits(m, file=synthetic.file, corner="typ")
    meas = _measure(_ring(), th)
    got = _by_item(judge_edge(meas, probe="U9.4", edge_index=0, thresholds=th, overshoot_limits=lim))
    for item in ("levels_reached_v", "vil_crossings", "vih_crossings", "noise_margin_v", "v_max_v",
                 "v_min_v"):
        assert [x.verdict for x in got[item]] == [PASS], item
    assert got["levels_reached_v"][0].source == th.vinh_source and got["levels_reached_v"][0].limit == 2.0
    assert got["vil_crossings"][0].source == th.vinl_source
    nm = got["noise_margin_v"][0]
    assert nm.value == pytest.approx(1.3, rel=1e-9, abs=0.0) and nm.limit == 0.0
    vmax = got["v_max_v"][0]
    assert vmax.source == lim.high_source and vmax.limit == 3.85 and vmax.limit_kind == "max"
    assert vmax.value == pytest.approx(3.6, rel=1e-9, abs=0.0)
    assert got["v_min_v"][0].source == lim.low_source and got["v_min_v"][0].limit_kind == "min"
    assert all((x.probe, x.edge, x.edge_index) == ("U9.4", RISING, 0) for xs in got.values() for x in xs)


def test_ibis_path_fails_on_peak_and_on_multiple_crossings(synthetic):
    """A peak of 4.0 V is above S_overshoot_high 3.85 V (no D_overshoot in the model): fail. A dip
    to 1.8 V crosses VIH three times: vih_crossings fails (value 3, limit 1), the levels still pass."""
    m = synthetic.models["SYN_LVC33_DRV12"]
    th, _ = ibis_thresholds(m, file=synthetic.file, corner="typ")
    lim = ibis_overshoot_limits(m, file=synthetic.file, corner="typ")
    got = _by_item(judge_edge(_measure(_ring(peak_v=4.0), th), probe="U9.4", edge_index=0,
                              thresholds=th, overshoot_limits=lim))
    vmax = got["v_max_v"][0]
    assert vmax.verdict == FAIL and vmax.source.keyword == "[Model Spec] S_overshoot_high"
    dip = _by_item(judge_edge(_measure(_ring(dip_v=1.8), th), probe="U9.4", edge_index=0,
                              thresholds=th, overshoot_limits=lim))
    assert dip["vih_crossings"][0].verdict == FAIL and dip["vih_crossings"][0].value == 3
    assert dip["vih_crossings"][0].limit == 1 and dip["levels_reached_v"][0].verdict == PASS
    assert combine([*got["v_max_v"], *dip["levels_reached_v"]])[0] == FAIL


def test_preset_path_cites_name_and_citation(si_row):
    """A JESD8 preset the user chose: the judged items cite its name and citation; a noise
    margin below 0 by more than the settling band fails (settled 1.8 V against VIH 2.0 V; default band
    0.165 V; re-pitched from 1.9 V by the Step C fix-wave band rule, which makes 1.9 V not judged)."""
    si_row("2.5-verdict-sources", case="JESD8 preset")
    th = preset_thresholds("jesd8_lvcmos33", vinl_v=0.8, vinh_v=2.0,
                           citation="JESD8C LVTTL/LVCMOS 3.3 V levels, KiPI LOGIC_LEVELS")
    assert th.vinh_source == Source(kind="preset", name="jesd8_lvcmos33",
                                    citation="JESD8C LVTTL/LVCMOS 3.3 V levels, KiPI LOGIC_LEVELS")
    low = _ring(peak_v=2.4, dip_v=1.75, v_high=1.8)
    got = _by_item(judge_edge(_measure(low, th), probe="U9.4", edge_index=1, thresholds=th))
    nm = got["noise_margin_v"][0]
    assert nm.verdict == FAIL and nm.value == pytest.approx(-0.2, rel=REL,
                                                            abs=0.0) and nm.source.kind == "preset"
    assert got["levels_reached_v"][0].verdict == PASS            # it did reach VIH (at its peak)
    assert "jesd8_lvcmos33" in nm.source.text() and "JESD8C" in nm.source.text()


def test_user_path_thresholds_and_every_limit(si_row):
    """The user's thresholds and limits: each judged item cites its key. Overshoot 0.3 V vs 0.25 V
    fails; undershoot 0 vs 0.2 passes; ringback margin 0.6 V vs 0.5 V passes; settling time
    (band 0.165 V) 0.4503 ns vs 0.5 ns passes; rise time (10-90 %) 0.1467 ns vs 0.2 ns passes."""
    si_row("2.5-verdict-sources", case="user thresholds and limits")
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    assert th.vinh_source == Source(kind="user", key="thresholds.vinh_v")
    limits = {"overshoot_v": 0.25, "undershoot_v": 0.2, "ringback_margin_v": 0.5, "settling_band_v": 0.165,
              "settling_time_s": 0.5e-9, "rise_time_max_s": 0.2e-9, "fall_time_max_s": 1e-9}
    meas = _measure(_ring(), th, band=0.165)
    got = _by_item(judge_edge(meas, probe="U9.4", edge_index=0, thresholds=th, limits=limits))
    expect = {"overshoot_v": FAIL, "undershoot_v": PASS, "ringback_margin_v": PASS, "settling_time_s": PASS,
              "rise_time_s": PASS}
    for item, verdict in expect.items():
        (x,) = got[item]
        assert x.verdict == verdict, item
        key = "limits.rise_time_max_s" if item == "rise_time_s" else f"limits.{item}"
        assert x.source == Source(kind="user", key=key)
    assert got["overshoot_v"][0].limit == 0.25
    assert got["overshoot_v"][0].value == pytest.approx(0.3, rel=REL, abs=0.0)
    assert got["ringback_margin_v"][0].limit_kind == "min"
    assert "fall_time_s" not in got                              # a rising edge has no fall time


def test_absent_thresholds_are_not_judged_exactly(si_row):
    """No IBIS Vinh/Vinl, no preset, no user thresholds: levels reached, both crossings, noise
    margin and ringback are not_judged with no limit and no source, the reason is exactly the D8
    refinement text; the overall verdict of nothing judged is not_judged."""
    si_row("2.5-not-judged", case="thresholds absent")
    meas = _measure(_ring(), None)
    got = judge_edge(meas, probe="U9.4", edge_index=0, thresholds=None)
    items = _by_item(got)
    for item in ("levels_reached_v", "vil_crossings", "vih_crossings", "noise_margin_v", "ringback_margin_v"):
        (x,) = items[item]
        want = (NOT_JUDGED, None, None, NO_THRESHOLDS_REASON)
        assert (x.verdict, x.limit, x.source, x.reason) == want, item
    assert "0.8/2.0 V" in NO_THRESHOLDS_REASON and "D8" in NO_THRESHOLDS_REASON
    assert combine(got) == (NOT_JUDGED, combine(got)[1])
    assert all(x.verdict == NOT_JUDGED for x in got)


def test_without_limits_delay_settling_ringback_rise_are_ranked_not_judged():
    """With thresholds but no user limits: delay, settling time, ringback margin, rise time,
    overshoot and undershoot are not_judged without a limit (ranked); ranked() orders them worst
    first per item (larger delay, longer settling, smaller margin first)."""
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    a = judge_edge(_measure(_ring(dip_v=2.6), th), probe="A", edge_index=0, thresholds=th)
    b = judge_edge(_measure(_ring(dip_v=2.3), th), probe="B", edge_index=0, thresholds=th)
    for x in a:
        if x.item in ("settling_time_s", "ringback_margin_v", "rise_time_s", "overshoot_v", "undershoot_v"):
            assert (x.verdict, x.limit, x.source) == (NOT_JUDGED, None, None), x.item
            assert x.reason.startswith("no limit set"), x.reason
    order = [(x.item, x.probe) for x in ranked([*a, *b]) if x.item == "ringback_margin_v"]
    assert order == [("ringback_margin_v", "B"), ("ringback_margin_v", "A")]
    assert combine([*a, *b])[0] == PASS          # ranked items do not hold back the judged passes
    t = np.arange(0, 401) * 10e-12
    drv = np.interp(t, [0.5e-9, 0.7e-9], [0.0, 3.3])
    late = pad_to_pad_delay(t, drv, np.interp(t, [1.5e-9, 1.7e-9], [0.0, 3.3]), Edge(RISING, 0, 4e-9),
                            v_low_v=0.0, v_high_v=3.3, vinl_v=0.8, vinh_v=2.0)
    early = pad_to_pad_delay(t, drv, np.interp(t, [1.0e-9, 1.2e-9], [0.0, 3.3]), Edge(RISING, 0, 4e-9),
                             v_low_v=0.0, v_high_v=3.3, vinl_v=0.8, vinh_v=2.0)
    d = [*judge_delay(early, probe="E", edge_index=0, receiver_settled=True, thresholds=th),
         *judge_delay(late, probe="L", edge_index=0, receiver_settled=True, thresholds=th)]
    assert {x.verdict for x in d} == {NOT_JUDGED} and all(x.limit is None for x in d)
    assert [x.probe for x in ranked(d) if x.item == "delay_50_s"] == ["L", "E"]


def test_delay_limits_judge_50_percent_and_threshold_delays():
    """delay_max_s judges the 50 % delay and the LAST threshold crossing; delay_min_s the 50 % delay
    and the FIRST threshold crossing; each entry cites its key."""
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    t = np.arange(0, 401) * 10e-12
    drv = np.interp(t, [0.5e-9, 0.7e-9], [0.0, 3.3])
    rcv = np.interp(t, [1.5e-9, 1.7e-9], [0.0, 3.3])
    d = pad_to_pad_delay(t, drv, rcv, Edge(RISING, 0, 4e-9), v_low_v=0.0, v_high_v=3.3, vinl_v=0.8,
                         vinh_v=2.0)
    got = judge_delay(d, probe="U9.4", edge_index=0, receiver_settled=True, thresholds=th,
                      limits={"delay_max_s": 1.02e-9, "delay_min_s": 0.98e-9})
    table = {(x.item, x.limit_kind): (x.verdict, x.source.key, x.value) for x in got}
    assert table[("delay_50_s", "max")][:2] == (PASS, "limits.delay_max_s")
    assert table[("delay_50_s", "min")][:2] == (PASS, "limits.delay_min_s")
    thr_last = 1e-9 + (2.0 / 3.3 - 0.5) * 0.2e-9                 # 1.0212 ns > 1.02 ns
    assert table[("delay_threshold_s", "max")][0] == FAIL
    assert table[("delay_threshold_s", "max")][2] == pytest.approx(thr_last, rel=1e-9, abs=0.0)
    assert table[("delay_threshold_s", "min")][0] == PASS
    unsettled = judge_delay(d, probe="U9.4", edge_index=0, receiver_settled=False, thresholds=th,
                            limits={"delay_max_s": 2e-9})
    assert {(x.item, x.verdict) for x in unsettled} == {("delay_50_s", PASS),
                                                        ("delay_threshold_s", NOT_JUDGED)}


def _dyn(model, invented, v, edge=EDGE):
    m = invented.models[model]
    th, _ = ibis_thresholds(m, file=invented.file, corner="typ")
    lim = ibis_overshoot_limits(m, file=invented.file, corner="typ")
    return _by_item(judge_edge(_measure(v, th, edge=edge, lim=lim), probe="R", edge_index=0, thresholds=th,
                               overshoot_limits=lim))


def test_dynamic_overshoot_amplitude_and_time_rule(invented, synthetic):
    """[Model Spec] D_overshoot (rx_dyn: S 3.8 V, D 4.3 V, D_overshoot_time 1 ns), the IBIS 4.2 rule
    read from its text and figure: from the first crossing beyond S_overshoot_high the pad may stay
    beyond it for D_overshoot_time, below D_overshoot_high; after that window it must be back within
    S. A peak within S passes on S. A peak of 4.0 V is beyond S from 1.19 ns to 1.2214 ns (31.4 ps,
    exact on the piecewise-linear edge): within D (pass, cites D_overshoot_high) and within
    D_overshoot_time (pass, cites D_overshoot_time). The same peak against a 10 ps D_overshoot_time
    fails. A peak beyond D (4.5 V) fails whatever its duration. Without D_overshoot (the synthetic
    model, S 3.85 V) a 4.0 V peak fails on S."""
    lim = ibis_overshoot_limits(invented.models["rx_dyn"], file=invented.file, corner="typ")
    assert lim.dynamic_high_v == 4.3 and lim.dynamic_high_source.keyword == "[Model Spec] D_overshoot_high"
    assert lim.dynamic_time_s == 1e-9 and lim.dynamic_time_source.keyword == "[Model Spec] D_overshoot_time"
    ok = _dyn("rx_dyn", invented, _ring(peak_v=3.7))
    assert [(x.verdict, x.limit, x.source.keyword) for x in ok["v_max_v"]] == \
        [(PASS, 3.8, "[Model Spec] S_overshoot_high")]
    assert "overshoot_high_time_s" not in ok
    mid = _dyn("rx_dyn", invented, _ring(peak_v=4.0))
    (amp,) = mid["v_max_v"]
    assert (amp.verdict, amp.limit, amp.source.keyword) == (PASS, 4.3, "[Model Spec] D_overshoot_high")
    (dur,) = mid["overshoot_high_time_s"]
    assert (dur.verdict, dur.limit, dur.source.keyword) == (PASS, 1e-9, "[Model Spec] D_overshoot_time")
    assert dur.value == pytest.approx((1.2 + 0.2 / 1.4 * 0.15 - 1.19) * 1e-9, rel=REL, abs=0.0)
    fast = _dyn("rx_fast", invented, _ring(peak_v=4.0))
    assert fast["overshoot_high_time_s"][0].verdict == FAIL and fast["v_max_v"][0].verdict == PASS
    high = _dyn("rx_dyn", invented, _ring(peak_v=4.5))
    (x,) = high["v_max_v"]
    assert (x.verdict, x.limit, x.source.keyword) == (FAIL, 4.3, "[Model Spec] D_overshoot_high")
    assert "whatever its duration" in x.reason
    s = synthetic.models["SYN_LVC33_DRV12"]
    sth, _ = ibis_thresholds(s, file=synthetic.file, corner="typ")
    plain = _by_item(judge_edge(_measure(_ring(peak_v=4.0), sth), probe="R", edge_index=0, thresholds=sth,
                                overshoot_limits=ibis_overshoot_limits(s, file=synthetic.file, corner="typ")))
    assert plain["v_max_v"][0].verdict == FAIL
    assert any("D_overshoot_time" in a and "IBIS 4.2" in a for a in ASSUMPTIONS)


def test_dynamic_overshoot_beyond_s_at_the_window_end(invented):
    """A pad that stays at 3.9 V (beyond S 3.8 V, within D 4.3 V): at the end of a 4 ns window it has
    been beyond S for 3.8 ns, more than D_overshoot_time (1 ns): a certain fail, the value a lower
    bound. In a 0.5 ns window it has been beyond S for only 0.31 ns: not judged, "lengthen the
    simulation window"."""
    v = _pwl([(1.0e-9, 0.0), (1.2e-9, 3.9)])
    long = _dyn("rx_dyn", invented, v)["overshoot_high_time_s"][0]
    assert long.verdict == FAIL
    assert long.value == pytest.approx(5e-9 - (1.0 + 3.8 / 3.9 * 0.2) * 1e-9, rel=REL, abs=0.0)
    short = _dyn("rx_dyn", invented, v, edge=Edge(RISING, 1e-9, 1.5e-9))["overshoot_high_time_s"][0]
    assert short.verdict == NOT_JUDGED and short.limit == 1e-9
    assert "lengthen the simulation window" in short.reason


def test_dynamic_overshoot_not_judged_without_its_time_or_with_later_rules(invented):
    """D_overshoot_high without D_overshoot_time ("required for dynamic overshoot testing", IBIS
    4.2), or with D_overshoot_area/ampl (rules of IBIS versions after 4.2, not checked): a peak
    between S and D is not judged, with the reason; the entry keeps the static limit and source, so
    it holds back a pass. Measuring without the S levels while a D_overshoot rule applies is an error."""
    for model, words in (("rx_notime", "D_overshoot_time"), ("rx_area", "D_overshoot_area")):
        x = _dyn(model, invented, _ring(peak_v=4.0))["v_max_v"][0]
        want = (NOT_JUDGED, 3.8, "[Model Spec] S_overshoot_high")
        assert (x.verdict, x.limit, x.source.keyword) == want, model
        assert words in x.reason, model
        assert combine([x])[0] == NOT_JUDGED
    m = invented.models["rx_dyn"]
    th, _ = ibis_thresholds(m, file=invented.file, corner="typ")
    with pytest.raises(ValueError):
        judge_edge(_measure(_ring(peak_v=4.0), th), probe="R", edge_index=0, thresholds=th,
                   overshoot_limits=ibis_overshoot_limits(m, file=invented.file, corner="typ"))


def test_dynamic_overshoot_window_opens_once_at_the_first_crossing(invented):
    """The IBIS 4.2 figure's failing case: after D_overshoot_time, counted from the FIRST crossing
    beyond S, a later excursion beyond S fails even when each excursion alone is short. rx_dyn
    (1 ns): beyond S 1.19-1.2214 ns, then again 2.4833-2.5167 ns: 1.3267 ns from the first crossing
    to the last return -> fail."""
    v = _pwl([(1.0e-9, 0.0), (1.2e-9, 4.0), (1.35e-9, 2.6), (2.4e-9, 3.3), (2.5e-9, 3.9), (2.6e-9, 3.3),
              (3.0e-9, 3.3)])
    (x,) = _dyn("rx_dyn", invented, v)["overshoot_high_time_s"]
    assert x.verdict == FAIL
    assert x.value == pytest.approx((2.5 + 0.1 / 0.6 * 0.1 - 1.19) * 1e-9, rel=REL, abs=0.0)


def test_dynamic_overshoot_already_beyond_at_the_window_start(invented):
    """A window that starts while the pad is beyond S (an excursion begun before it): the time from
    the window's start is a lower bound: beyond D_overshoot_time (rx_fast, 10 ps; here 21.4 ps) it
    fails; within it (rx_dyn, 1 ns) not judged, "began before this edge's window". The window is the
    next (falling) edge's, which arrives in it at 2.5 ns (ruling C1: a window that holds no arrival of
    its own edge is never judged, so the rising window starting at the peak used before is now not
    judged)."""
    late = Edge(FALLING, 1.2e-9, 5e-9)
    v = np.minimum(_ring(peak_v=4.0), _pwl([(2.5e-9, 4.0), (2.7e-9, 0.0)]))
    fast = _dyn("rx_fast", invented, v, edge=late)["overshoot_high_time_s"][0]
    assert fast.verdict == FAIL and fast.value == pytest.approx(0.2 / 1.4 * 0.15e-9, rel=REL, abs=0.0)
    slow = _dyn("rx_dyn", invented, v, edge=late)["overshoot_high_time_s"][0]
    assert slow.verdict == NOT_JUDGED and slow.limit == 1e-9
    assert "began before this edge's window" in slow.reason


def test_beyond_d_fails_first_whatever_else_the_model_gives(invented):
    """Ruling: a peak beyond D_overshoot_high fails whatever its duration, also without
    D_overshoot_time, with later-version rules, or without S_overshoot_high (which IBIS 4.2 needs to
    test beyond the static limit: within D such a peak is not judged, citing D)."""
    for model in ("rx_notime", "rx_area", "rx_donly"):
        (x,) = _dyn(model, invented, _ring(peak_v=4.5))["v_max_v"]
        assert (x.verdict, x.limit, x.source.keyword) == (FAIL, 4.3, "[Model Spec] D_overshoot_high"), model
    (y,) = _dyn("rx_donly", invented, _ring(peak_v=4.0))["v_max_v"]
    assert (y.verdict, y.limit, y.source.keyword) == (NOT_JUDGED, 4.3, "[Model Spec] D_overshoot_high")
    assert "S_overshoot_high" in y.reason


def test_dynamic_overshoot_low_side_mirrors(invented):
    """Falling edge on rx_dyn (S_overshoot_low -0.5 V, D_overshoot_low -1.0 V, 1 ns): a dip to
    -0.7 V is beyond S from 1.19 ns to 1.225 ns: within D and within D_overshoot_time (pass, kind
    "min"); a dip to -1.2 V fails on D_overshoot_low."""
    fall = Edge(FALLING, 1e-9, 5e-9)

    def dip(v_min):
        return _pwl([(1.0e-9, 3.3), (1.2e-9, v_min), (1.35e-9, 0.5), (1.6e-9, 0.0)])

    def got(v_min):
        return _dyn("rx_dyn", invented, dip(v_min), edge=fall)

    ok = got(-0.7)
    (amp,) = ok["v_min_v"]
    assert (amp.verdict, amp.limit, amp.limit_kind, amp.source.keyword) == \
        (PASS, -1.0, "min", "[Model Spec] D_overshoot_low")
    (dur,) = ok["overshoot_low_time_s"]
    assert dur.verdict == PASS and dur.source.keyword == "[Model Spec] D_overshoot_time"
    assert dur.value == pytest.approx((1.2 + 0.2 / 1.2 * 0.15 - 1.19) * 1e-9, rel=REL, abs=0.0)
    (bad,) = got(-1.2)["v_min_v"]
    assert (bad.verdict, bad.limit, bad.source.keyword) == (FAIL, -1.0, "[Model Spec] D_overshoot_low")


def test_levels_reached_fails_when_settled_below_and_is_not_judged_unsettled():
    """VIH not reached: settled below it by more than the band by the window's end -> fail (1.8 V; 1.9 V,
    within the default band 0.165 V, is not judged since the Step C fix-wave band rule); still moving at
    the window's end -> not judged with the hint "lengthen the simulation window" (the limit and source
    kept, so it holds back a pass). Mirrored on a falling edge (VIL)."""
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    low = _pwl([(1.0e-9, 0.0), (1.2e-9, 1.8)])
    (x,) = _by_item(judge_edge(_measure(low, th), probe="R", edge_index=0, thresholds=th))["levels_reached_v"]
    assert (x.verdict, x.limit, x.source.key) == (FAIL, 2.0, "thresholds.vinh_v") and "settled" in x.reason
    slow = _pwl([(1.0e-9, 0.0), (5.0e-9, 1.9)])
    meas = _measure(slow, th)
    assert meas.settled is False
    (y,) = _by_item(judge_edge(meas, probe="R", edge_index=0, thresholds=th))["levels_reached_v"]
    assert (y.verdict, y.limit) == (NOT_JUDGED, 2.0) and "lengthen the simulation window" in y.reason
    assert combine([y])[0] == NOT_JUDGED
    fall = 3.3 - _pwl([(1.0e-9, 0.0), (1.2e-9, 1.9)])           # settles at 1.4 V, VIL 0.8 V
    mf = measure_edge(T1, fall, Edge(FALLING, 1e-9, 5e-9), v_low_v=0.0, v_high_v=3.3, vinl_v=0.8, vinh_v=2.0)
    (z,) = _by_item(judge_edge(mf, probe="R", edge_index=1, thresholds=th))["levels_reached_v"]
    assert (z.verdict, z.limit, z.limit_kind) == (FAIL, 0.8, "max")


def test_settling_is_judged_only_with_the_users_settling_time():
    """The default band (5 % of the swing) serves the measurement only: without limits.settling_time_s
    the settling time is ranked and not judged, with the default band or with the user's band alone
    (D8); with settling_time_s it is judged."""
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    for band, limits, words in ((None, None, "default: 5 % of the stated swing"),
                                (0.1, {"settling_band_v": 0.1}, "settling_band_v (user)")):
        got = _by_item(judge_edge(_measure(_ring(), th, band=band), probe="R", edge_index=0, thresholds=th,
                                  limits=limits))
        (x,) = got["settling_time_s"]
        assert (x.verdict, x.limit, x.source) == (NOT_JUDGED, None, None) and words in x.reason
    judged = _by_item(judge_edge(_measure(_ring(), th, band=0.1), probe="R", edge_index=0, thresholds=th,
                                 limits={"settling_band_v": 0.1, "settling_time_s": 1e-9}))
    assert judged["settling_time_s"][0].verdict == PASS


def test_si_verdicts_lives_above_the_engine_and_never_loads_kipi():
    """signal_integrity.py imports these rules: importing them (in a fresh interpreter) loads
    neither kipi nor coppernicus.engine (spec A1: no engine there)."""
    import coppernicus.si_verdicts as here
    code = ("import sys, coppernicus.si_verdicts as v; "
            "print(v.__file__); "
            "print(any(m == 'kipi' or m.startswith('kipi.') for m in sys.modules), "
            "any(m == 'coppernicus.engine' or m.startswith('coppernicus.engine.') for m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         timeout=120).stdout.splitlines()
    assert out[0] == here.__file__                  # the same checkout's module
    assert out[1].split() == ["False", "False"]


def test_assumptions_state_the_accepted_choices():
    """Each choice the coordinator accepted is stated in the assumptions returned with the results."""
    from coppernicus.engine.si import measure
    text = " ".join(ASSUMPTIONS) + " " + " ".join(measure.ASSUMPTIONS)
    for words in ("first peak that follows the first VIH crossing", "as long as it took to enter it",
                  "5 % of the stated swing", "measurement only", "replace the model's IBIS Vinh/Vinl",
                  "delay_max_s judges the 50 % delay and the last threshold crossing",
                  "value and limit carry no unit"):
        assert words in text, words


def test_entered_thresholds_replace_the_ibis_ones_with_a_note(synthetic):
    """The receiver's entered thresholds (a preset or the user's) replace the model's Vinh/Vinl;
    the note names the IBIS values replaced. Only IBIS: the IBIS ones; none: None."""
    ib, _ = ibis_thresholds(synthetic.models["SYN_LVC33_DRV12"], file=synthetic.file, corner="typ")
    user = user_thresholds(vinl_v=1.0, vinh_v=2.2)
    th, notes = resolve_thresholds(entered=user, ibis=ib)
    assert th is user and any("replace" in n and "2 V" in n and "synthetic_io33.ibs" in n for n in notes)
    assert resolve_thresholds(entered=None, ibis=ib) == (ib, ())
    assert resolve_thresholds(entered=None, ibis=None) == (None, ())


def test_unsettled_edge_holds_back_settling_dependent_passes():
    """An RC-like edge that has not settled by the window's end: noise margin and settling time
    (with a limit) are not_judged; the crossings' pass needs the edge settled, so not_judged too;
    VIH was reached, so levels pass; a fail already seen (overshoot over its limit) stays a fail."""
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    v = _pwl([(1.0e-9, 0.0), (1.2e-9, 2.6), (2.9e-9, 2.62), (3.0e-9, 3.5)])
    meas = measure_edge(T1, v, Edge(RISING, 1e-9, 3.0e-9), v_low_v=0.0, v_high_v=3.3, vinl_v=0.8,
                        vinh_v=2.0, settle_band_v=0.1)
    assert meas.settled is False
    got = _by_item(judge_edge(meas, probe="U9.4", edge_index=0, thresholds=th,
                              limits={"settling_band_v": 0.1, "settling_time_s": 5e-9, "overshoot_v": 0.1}))
    assert got["noise_margin_v"][0].verdict == NOT_JUDGED and got["noise_margin_v"][0].limit == 0.0
    assert got["settling_time_s"][0].verdict == NOT_JUDGED and got["settling_time_s"][0].limit == 5e-9
    assert got["vih_crossings"][0].verdict == NOT_JUDGED
    assert got["levels_reached_v"][0].verdict == PASS
    assert got["overshoot_v"][0].verdict == FAIL
    assert all("not settled" in x.reason for x in (got["noise_margin_v"][0], got["settling_time_s"][0]))


def test_falling_edge_judges_vil_and_fall_time():
    """Falling edge: levels reached against VIL (kind max), noise margin VIL - settled low, the
    fall-time limit; no rise-time entry."""
    th = user_thresholds(vinl_v=1.3, vinh_v=2.5)
    v = 3.3 - _ring()
    meas = measure_edge(T1, v, Edge(FALLING, 1e-9, 5e-9), v_low_v=0.0, v_high_v=3.3, vinl_v=1.3, vinh_v=2.5)
    got = _by_item(judge_edge(meas, probe="U9.4", edge_index=1, thresholds=th,
                              limits={"fall_time_max_s": 0.05e-9, "rise_time_max_s": 1e-9}))
    lv = got["levels_reached_v"][0]
    assert (lv.verdict, lv.limit, lv.limit_kind, lv.source.key) == (PASS, 1.3, "max", "thresholds.vinl_v")
    assert got["noise_margin_v"][0].value == pytest.approx(1.3, rel=1e-9, abs=0.0)
    assert got["fall_time_s"][0].verdict == FAIL and "rise_time_s" not in got


# ---------------------------------------------------------------------------- combine, checks, shape

def _v(verdict, limit=1.0):
    src = None if limit is None else Source(kind="user", key="limits.x")
    return Verdict(item="x_v", probe="P", edge=RISING, edge_index=0, value=0.5, limit=limit, limit_kind="max",
                   source=src, verdict=verdict, reason="r")


def test_combine_fail_then_not_judged_then_pass():
    """As coupled_noise._combine: fail if one fails; else not_judged if one with a limit was not
    judged; else pass if one passed; else not_judged (nothing to judge). Ranked items (no limit)
    never hold back a pass."""
    assert combine([_v(PASS), _v(FAIL), _v(NOT_JUDGED)])[0] == FAIL
    assert combine([_v(PASS), _v(NOT_JUDGED)])[0] == NOT_JUDGED
    assert combine([_v(PASS), _v(NOT_JUDGED, limit=None)])[0] == PASS
    assert combine([_v(NOT_JUDGED, limit=None)])[0] == NOT_JUDGED
    assert combine([])[0] == NOT_JUDGED
    verdict, note = combine([_v(FAIL)])
    assert note.startswith("Fail: ")


def test_limits_and_consistency_are_checked():
    """Unknown limit keys, non-finite or negative values are refused; measurement and judgement
    must use the same thresholds and settling band (a mismatch is an error, not a silent mix)."""
    assert set(LIMIT_KEYS) == {"overshoot_v", "undershoot_v", "ringback_margin_v", "settling_band_v",
                               "settling_time_s", "delay_max_s", "delay_min_s", "rise_time_max_s",
                               "fall_time_max_s"}
    assert check_limits(None) == {}
    for bad in ({"overshoot": 0.1}, {"overshoot_v": float("nan")}, {"settling_band_v": 0.0},
                {"delay_max_s": -1e-9}, {"overshoot_v": "0.1"}):
        with pytest.raises(ValueError):
            check_limits(bad)
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    meas = _measure(_ring(), th)
    with pytest.raises(ValueError):
        judge_edge(meas, probe="P", edge_index=0, thresholds=user_thresholds(vinl_v=0.9, vinh_v=2.0))
    with pytest.raises(ValueError):
        judge_edge(meas, probe="P", edge_index=0, thresholds=th, limits={"settling_band_v": 0.1})
    with pytest.raises(ValueError):
        user_thresholds(vinl_v=2.0, vinh_v=0.8)


def test_verdict_dict_shape_and_units():
    """The entry shape Task 2.6 documents ({item, value, limit, source, verdict}) plus probe, edge,
    limit kind and reason; the item name carries the unit of value and limit."""
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    got = judge_edge(_measure(_ring(), th), probe="U9.4", edge_index=0, thresholds=th,
                     limits={"overshoot_v": 0.5})
    d = next(x for x in got if x.item == "overshoot_v").to_dict()
    assert set(d) == {"item", "probe", "edge", "edge_index", "value", "limit", "limit_kind", "source",
                      "verdict", "reason"}
    assert d["source"] == {"kind": "user", "key": "limits.overshoot_v", "text": "user limits.overshoot_v"}
    assert d["verdict"] == PASS and d["limit"] == 0.5
    units = ("_v", "_s", "_crossings")
    assert all(x.item.endswith(units) for x in got)


# ---------------------------------------------------------------------------- signal_integrity glue

def test_corner_and_solve_verdict_blocks_of_the_solve_document():
    """signal_integrity's glue (A1: verdicts there, no engine): one corner's block holds every entry
    as a dict with its source, the ranked measurements worst first, the corner's verdict and note
    (si_verdicts.combine); the channel's verdict over corners lists the failed entries and the not
    judged ones that are not merely ranked, each with its corner, as extraction_verdict does."""
    from coppernicus.signal_integrity import SOLVE_NOTE, corner_verdicts, solve_verdict
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    good = judge_edge(_measure(_ring(), th), probe="R", edge_index=0, thresholds=th,
                      limits={"overshoot_v": 0.5})
    low = judge_edge(_measure(_pwl([(1.0e-9, 0.0), (1.2e-9, 1.8)]), th), probe="R", edge_index=0,
                     thresholds=th, limits={"overshoot_v": 0.5})             # 1.8 V: beyond the band of VIH
    block = corner_verdicts(good)
    assert (block["verdict"], block["verdict_note"]) == combine(good)
    assert block["verdicts"] == [v.to_dict() for v in good]
    assert block["ranked"] == [v.to_dict() for v in ranked(good)]
    over = next(d for d in block["verdicts"] if d["item"] == "overshoot_v")
    assert over["source"] == {"kind": "user", "key": "limits.overshoot_v", "text": "user limits.overshoot_v"}
    assert {"item", "value", "limit", "source", "verdict"} <= set(over)

    verdict, note, failed, not_judged = solve_verdict({"typ": good, "min": low})
    assert (verdict, note) == ("fail", SOLVE_NOTE)
    assert [(f["corner"], f["item"]) for f in failed] == [("min", "levels_reached_v"),
                                                          ("min", "noise_margin_v")]
    held_ids = {id(v) for v in held(good)} | {id(v) for v in held(low)}
    want = [(c, v.item) for c, vs in (("typ", good), ("min", low)) for v in vs if id(v) in held_ids]
    assert [(n["corner"], n["item"]) for n in not_judged] == want
    assert not any(v.ranked_only for vs in (good, low) for v in vs if id(v) in held_ids)
    assert solve_verdict({"typ": good})[0] == combine(good)[0] == PASS
    assert solve_verdict({})[0] == NOT_JUDGED


def test_signal_integrity_never_loads_the_engine():
    """Spec A1: signal_integrity.py (with the verdict glue) imports neither coppernicus.engine nor kipi."""
    code = ("import sys, coppernicus.signal_integrity; "
            "print(any(m == 'kipi' or m.startswith('kipi.') for m in sys.modules), "
            "any(m == 'coppernicus.engine' or m.startswith('coppernicus.engine.') for m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         timeout=120).stdout.split()
    assert out == ["False", "False"]


# ---------------------------------------------------------------------------- Step C fix wave (part V)

ALL_LIMITS = {"overshoot_v": 0.5, "undershoot_v": 0.5, "ringback_margin_v": 0.2, "settling_time_s": 0.5e-9,
              "rise_time_max_s": 1e-9, "fall_time_max_s": 1e-9, "delay_max_s": 2e-9, "delay_min_s": 0.1e-9}


def _late_ramp(t, at_s):
    """An ideal 0.1 ns ramp from 0 to 3.3 V starting at ``at_s``."""
    return 3.3 * np.clip((t - at_s) / 0.1e-9, 0.0, 1.0)


def _never_judged(entries):
    assert entries, "no entries"
    for x in entries:
        assert x.verdict == NOT_JUDGED, (x.item, x.verdict, x.reason)
        assert "not arrived" in x.reason and "lengthen the simulation window" in x.reason, (x.item, x.reason)
    assert combine(entries)[0] == NOT_JUDGED


def test_an_edge_not_arrived_at_the_probe_is_never_judged(invented):
    """Review V-C1, ruling C1, with the review's probe (invented times): an edge that has not reached the
    probe inside its window is never pass or fail, every item not judged with that reason and the hint,
    every limit kept (so the combined verdict is not judged); the settling time of a waveform that never
    moved never passes. (a) a step at 0, the run stopped at 1 ns, the receiver's flight delay 1.3 ns;
    (b) a sequence 0001110 (UI 1 ns, the default stop one UI after the last edge, 7 ns) whose falling
    edge reaches the receiver at 7.3 ns; (c) the same flat window with an IBIS receiver's S/D overshoot
    limits, which a flat 0 V used to pass."""
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    t = np.linspace(0.0, 1e-9, 1001)
    m = measure_edge(t, _late_ramp(t, 1.3e-9), Edge(RISING, 0.0, 1e-9), v_low_v=0.0, v_high_v=3.3,
                     vinl_v=0.8, vinh_v=2.0)
    got = judge_edge(m, probe="U2.1", edge_index=0, thresholds=th, limits=ALL_LIMITS)
    _never_judged(got)
    held = {x.item for x in got if x.limit is not None}
    assert {"levels_reached_v", "noise_margin_v", "settling_time_s", "overshoot_v", "rise_time_s"} <= held
    seq_t = np.linspace(0.0, 7e-9, 7001)
    rx = _late_ramp(seq_t, 3e-9 + 1.3e-9) - _late_ramp(seq_t, 6e-9 + 1.3e-9)
    drv = _late_ramp(seq_t, 3e-9) - _late_ramp(seq_t, 6e-9)
    fall = Edge(FALLING, 6e-9, 7e-9)
    mf = measure_edge(seq_t, rx, fall, v_low_v=0.0, v_high_v=3.3, vinl_v=0.8, vinh_v=2.0)
    _never_judged(judge_edge(mf, probe="U2.1", edge_index=1, thresholds=th, limits=ALL_LIMITS))
    d = pad_to_pad_delay(seq_t, drv, rx, fall, v_low_v=0.0, v_high_v=3.3, vinl_v=0.8, vinh_v=2.0)
    _never_judged(judge_delay(d, probe="U2.1", edge_index=1, receiver_settled=mf.settled, receiver=mf,
                              thresholds=th, limits=ALL_LIMITS))
    rx_dyn = invented.models["rx_dyn"]
    ith, _ = ibis_thresholds(rx_dyn, file=invented.file, corner="typ")
    lim = ibis_overshoot_limits(rx_dyn, file=invented.file, corner="typ")
    mi = measure_edge(t, _late_ramp(t, 1.3e-9), Edge(RISING, 0.0, 1e-9), v_low_v=0.0, v_high_v=3.3,
                      vinl_v=ith.vinl_v, vinh_v=ith.vinh_v, limit_levels_v=overshoot_levels(lim))
    ibis = judge_edge(mi, probe="U2.1", edge_index=0, thresholds=ith, overshoot_limits=lim, limits=ALL_LIMITS)
    _never_judged(ibis)
    assert {"v_max_v", "v_min_v"} <= {x.item for x in ibis if x.limit is not None}


def test_levels_reached_fails_only_when_the_band_cannot_reach_the_threshold():
    """Queued Step C fix-wave item (2.5) with ruling C1: VIH not reached and settled fails only when even
    v_final + band stays below VIH (falling: v_final - band above VIL); otherwise not judged with the
    lengthen hint. Default band 5 % of 3.3 V = 0.165 V: settled at 1.9 V (0.1 V short of VIH 2.0 V) is
    not judged, at 1.8 V fails; with the user's band 0.05 V, 1.9 V fails. Falling, VIL 0.8 V: settled at
    0.9 V is not judged, at 1.0 V fails."""
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)

    def level(v, band=None, edge=EDGE):
        lim = None if band is None else {"settling_band_v": band}
        meas = measure_edge(T1, v, edge, v_low_v=0.0, v_high_v=3.3, vinl_v=0.8, vinh_v=2.0,
                            settle_band_v=band)
        assert meas.settled
        got = judge_edge(meas, probe="R", edge_index=0, thresholds=th, limits=lim)
        (x,) = _by_item(got)["levels_reached_v"]
        return x

    near = level(_pwl([(1.0e-9, 0.0), (1.2e-9, 1.9)]))
    assert (near.verdict, near.limit) == (NOT_JUDGED, 2.0)
    assert "lengthen the simulation window" in near.reason and "band" in near.reason
    assert level(_pwl([(1.0e-9, 0.0), (1.2e-9, 1.8)])).verdict == FAIL
    assert level(_pwl([(1.0e-9, 0.0), (1.2e-9, 1.9)]), band=0.05).verdict == FAIL
    falling = Edge(FALLING, 1e-9, 5e-9)
    assert level(3.3 - _pwl([(1.0e-9, 0.0), (1.2e-9, 2.4)]), edge=falling).verdict == NOT_JUDGED
    assert level(3.3 - _pwl([(1.0e-9, 0.0), (1.2e-9, 2.3)]), edge=falling).verdict == FAIL


def test_noise_margin_fails_only_beyond_the_band():
    """The queued band rule for the items that need a settled edge: a noise margin below 0 but within the
    band (settled 0.1 V below VIH, default band 0.165 V) is not judged with the hint; beyond the band
    (the user's band 0.05 V) it fails."""
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    low = _ring(peak_v=2.4, dip_v=1.85, v_high=1.9)
    (nm,) = _by_item(judge_edge(_measure(low, th), probe="R", edge_index=0, thresholds=th))["noise_margin_v"]
    assert (nm.verdict, nm.limit) == (NOT_JUDGED, 0.0) and nm.value == pytest.approx(-0.1, rel=REL, abs=0.0)
    assert "lengthen the simulation window" in nm.reason
    (tight,) = _by_item(judge_edge(_measure(low, th, band=0.05), probe="R", edge_index=0, thresholds=th,
                                   limits={"settling_band_v": 0.05}))["noise_margin_v"]
    assert tight.verdict == FAIL


def test_the_last_threshold_crossing_fails_only_when_certain():
    """Review V-C1 part 2 with the band rule: no last VIH crossing in the window fails delay_max_s only when
    certain: the receiver arrived and settled where even v_final + band cannot reach VIH (1.8 V; limit 4 ns,
    above the window's 3.4 ns), or it arrived and is still short of VIH at the window's end later than
    delay_max_s after the driver's 50 % crossing (a lower bound, "at least": 3.4 ns > 2 ns). Settled within
    the band (1.9 V) or the lower bound under the limit: not judged. Without the receiver's measurement
    (receiver_settled alone) a missing crossing never fails."""
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    t = np.arange(0, 401) * 10e-12
    drv = np.interp(t, [0.5e-9, 0.7e-9], [0.0, 3.3])
    edge = Edge(RISING, 0.0, 4e-9)

    def last(rcv, limit=2e-9, with_receiver=True):
        m = measure_edge(t, rcv, edge, v_low_v=0.0, v_high_v=3.3, vinl_v=0.8, vinh_v=2.0)
        d = pad_to_pad_delay(t, drv, rcv, edge, v_low_v=0.0, v_high_v=3.3, vinl_v=0.8, vinh_v=2.0)
        kw = {"receiver": m} if with_receiver else {}
        got = judge_delay(d, probe="R", edge_index=0, receiver_settled=m.settled, thresholds=th,
                          limits={"delay_max_s": limit}, **kw)
        (x,) = [x for x in got if x.item == "delay_threshold_s"]
        return x

    stuck = np.interp(t, [1.0e-9, 1.2e-9], [0.0, 1.8])
    x = last(stuck, limit=4e-9)
    assert x.verdict == FAIL and "settled" in x.reason and "never crosses" in x.reason
    near = last(np.interp(t, [1.0e-9, 1.2e-9], [0.0, 1.9]), limit=4e-9)
    assert near.verdict == NOT_JUDGED and "lengthen the simulation window" in near.reason
    slow = np.interp(t, [1.0e-9, 6.0e-9], [0.0, 3.3])               # 1.98 V at 4 ns, VIH 2.0 V
    y = last(slow)
    assert y.verdict == FAIL and "at least" in y.reason
    assert y.value == pytest.approx(4e-9 - 0.6e-9, rel=1e-9,
                                    abs=0.0)        # t_final - the driver's 50 % crossing
    assert last(slow, limit=4e-9).verdict == NOT_JUDGED
    assert last(stuck, with_receiver=False).verdict == NOT_JUDGED


def test_ranked_keeps_rising_and_falling_extremes_apart():
    """Review V-M4: without thresholds levels_reached_v is a "min" item on rising edges and a "max" item on
    falling ones; ranked() keeps the two apart (one group per item and limit kind, in first-seen order),
    each worst first."""
    def entry(probe, value, kind):
        return Verdict(item="levels_reached_v", probe=probe, edge=RISING if kind == "min" else FALLING,
                       edge_index=0, value=value, limit=None, limit_kind=kind, source=None,
                       verdict=NOT_JUDGED)
    got = ranked([entry("R1", 3.3, "min"), entry("F1", 0.0, "max"), entry("R2", 3.0, "min"),
                  entry("F2", 0.4, "max")])
    assert [x.probe for x in got] == ["R2", "R1", "F2", "F1"]


def test_a_delay_limit_without_thresholds_holds_back_like_ringback():
    """Review V-M5: one rule for a user limit on an item that needs thresholds: without thresholds the
    threshold delay keeps the user's delay limits (cited), so the combined verdict says not judged (no
    thresholds), as ringback_margin_v does; without a limit it stays ranked."""
    t = np.arange(0, 401) * 10e-12
    drv = np.interp(t, [0.5e-9, 0.7e-9], [0.0, 3.3])
    rcv = np.interp(t, [1.5e-9, 1.7e-9], [0.0, 3.3])
    d = pad_to_pad_delay(t, drv, rcv, Edge(RISING, 0, 4e-9), v_low_v=0.0, v_high_v=3.3)
    got = judge_delay(d, probe="R", edge_index=0, receiver_settled=True, thresholds=None,
                      limits={"delay_max_s": 2e-9, "delay_min_s": 0.1e-9})
    thr = [x for x in got if x.item == "delay_threshold_s"]
    assert sorted(x.source.key for x in thr) == ["limits.delay_max_s", "limits.delay_min_s"]
    assert all(x.verdict == NOT_JUDGED and x.limit is not None for x in thr)
    verdict, note = combine(got)
    assert verdict == NOT_JUDGED and "no input thresholds" in note
    (bare,) = [x for x in judge_delay(d, probe="R", edge_index=0, receiver_settled=True)
               if x.item == "delay_threshold_s"]
    assert bare.limit is None and bare.verdict == NOT_JUDGED


def test_limit_keys_presets_and_bounds_have_one_rule_with_the_project():
    """Review V-M8: the verdicts' limit keys equal the project's, the project's threshold presets equal the
    simple models' table, and each key has one bound: check_limits accepts or refuses exactly what the
    project's loader does (0, a negative value, a small positive one; the minimum above the maximum)."""
    from coppernicus import project
    from coppernicus.engine.si.ibis import simple
    from coppernicus.si_verdicts import Z0_LIMIT_KEYS
    assert LIMIT_KEYS == project.SI_LIMIT_KEYS and Z0_LIMIT_KEYS == project.SI_Z0_LIMIT_KEYS
    assert set(project.SI_THRESHOLD_PRESETS) == set(simple.THRESHOLD_PRESETS)

    def accepts(fn, limits):
        try:
            fn(limits)
        except ValueError:
            return False
        return True

    cases = [{key: value} for key in LIMIT_KEYS + Z0_LIMIT_KEYS for value in (0.0, -1.0, 1e-9)]
    cases += [{"delay_min_s": 2e-9, "delay_max_s": 1e-9}, {"z0_min_ohm": 50.0, "z0_max_ohm": 50.0},
              {"z0_min_ohm": 40.0, "z0_max_ohm": 60.0}]
    for limits in cases:
        loaded = accepts(lambda x: project._si_limits_in(x, "c"), limits)
        assert accepts(check_limits, limits) == loaded, limits


def _monotonic(v_high=3.3):
    """A clean rising edge from 0 at 1 ns to v_high at 1.2 ns, then flat: no ringback, settled."""
    return _pwl([(1.0e-9, 0.0), (1.2e-9, v_high)])


def test_an_item_with_no_limit_set_never_holds_the_verdict_back():
    """Step E review W I4 (coordinator ruling): an entry the user set no limit for is informational, with
    or without a value. A monotonic, settled edge with thresholds and an overshoot limit but no ringback
    limit: its ringback entry has no value ("no ringback") and no limit; it stays among the verdicts with
    its reason, is not ranked (no value to rank) and is never listed as not judged, so the channel's
    verdict is the judged items' pass (before: not judged, exit 3). The same for a delay not measured."""
    from coppernicus.signal_integrity import solve_verdict
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    got = judge_edge(_measure(_monotonic(), th), probe="R", edge_index=0, thresholds=th,
                     limits={"overshoot_v": 0.5})
    (rb,) = [x for x in got if x.item == "ringback_margin_v"]
    assert (rb.verdict, rb.value, rb.limit, rb.ranked_only) == (NOT_JUDGED, None, None, True)
    assert rb.reason.startswith("no limit set (limits.ringback_margin_v)") and "monotonic" in rb.reason
    assert rb not in ranked(got) and rb not in held(got)
    assert held(got) == []
    assert solve_verdict({"typ": got})[:1] == (PASS,) and solve_verdict({"typ": got})[3] == []
    assert combine(got)[0] == PASS
    t = np.arange(0, 401) * 10e-12
    flat = pad_to_pad_delay(t, np.interp(t, [0.5e-9, 0.7e-9], [0.0, 3.3]), np.zeros_like(t),
                            Edge(RISING, 0, 4e-9), v_low_v=0.0, v_high_v=3.3, vinl_v=0.8, vinh_v=2.0)
    (d50,) = [x for x in judge_delay(flat, probe="R", edge_index=0, receiver_settled=True, thresholds=th)
              if x.item == "delay_50_s"]
    assert d50.value is None and d50.ranked_only and held([d50]) == []


def test_a_limit_or_threshold_that_could_not_judge_still_holds_the_verdict_back():
    """The other side of the I4 ruling: an entry WITH a limit or threshold that could not be judged stays
    held: a ringback limit on an edge that has not settled, and a receiver with no thresholds (Step D:
    threshold-less is exit 3; its threshold items are held, never informational: the channel's verdict,
    ``signal_integrity.solve_channel_doc``, is not judged whenever this list is not empty)."""
    from coppernicus.signal_integrity import solve_verdict
    th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
    unsettled = _pwl([(1.0e-9, 0.0), (1.2e-9, 3.3), (4.9e-9, 3.3), (5.0e-9, 2.9)])   # moves at the end
    got = judge_edge(_measure(unsettled, th), probe="R", edge_index=0, thresholds=th,
                     limits={"ringback_margin_v": 0.2})
    (rb,) = [x for x in got if x.item == "ringback_margin_v"]
    assert rb.verdict == NOT_JUDGED and rb.limit == 0.2 and not rb.ranked_only and rb in held(got)
    bare = judge_edge(_measure(_monotonic(), None), probe="R", edge_index=0, thresholds=None,
                      limits={"overshoot_v": 0.5})
    _, _, _, not_judged = solve_verdict({"typ": bare})
    assert {x["item"] for x in not_judged} >= {"vil_crossings", "vih_crossings", "noise_margin_v",
                                                "ringback_margin_v"}
    assert all(x["reason"].startswith("no input thresholds") for x in not_judged)
