"""IBIS / .pkg parser (Task 0.4a): every keyword of the 0.6 subset from small inline fixtures
(invented names and numbers), the malformed-input errors, the diagnostics for what is not
supported, the lazy model index, and a private check on the user's own vendor files
(``COPPERNICUS_PRIVATE_IBIS``, counts only: nothing from those files is printed)."""

import collections
import math
import os
import time
from pathlib import Path

import numpy as np
import pytest

from coppernicus.engine.si.ibis import parser as ibis_parser
from coppernicus.engine.si.ibis.model import Corners
from coppernicus.engine.si.ibis.parser import (
    IbisParseError,
    index_ibis_text,
    parse_ibis_text,
    parse_number,
)

EXACT = 1e-9        # GC9: exact-by-construction identities (the same arithmetic, a stored or parsed
                    # value, a sum of exact inputs): 1e-9 relative, no absolute floor

HEADER = """\
| a leading comment
[IBIS Ver]   4.2
[File Name]  demo.ibs
[File Rev]   0.3
[Date]       1-Jan-2026
[Source]     invented for the tests
[Notes]      free text
             goes on here | with a comment
[Disclaimer] synthetic test file
[Copyright]  synthetic
"""

COMPONENT = """\
[Component]  DEMOCHIP
[Manufacturer] Demo Corp.
[Package]
| variable   typ      min      max
R_pkg        250.0m   225.0m   275.0m
L_pkg        3.5nH    NA       4.5nH
C_pkg        1.2pF    1.0pF    1.5pF
[Pin]  signal_name  model_name  R_pin  L_pin  C_pin
A1     IO_A         buf_a       200m   2.5nH  NA
A2     IO_B         buf_sel
B1     VDD          POWER       NA     NA     NA
B2     GND          GND
"""

SELECTOR = """\
[Model Selector]  buf_sel
buf_x    first entry is the default
buf_y    second entry
"""

MODEL = """\
[Model]   buf_a
Model_type   I/O
Polarity     Non-Inverting
Enable       Active-High
Vinl = 0.8V
Vinh = 2.0
Vmeas = 1.5V
Cref = 5pF
Rref = 500
Vref = 0
C_comp       4.0pF   3.5pF   NA
|
[Model Spec]
| subparam  typ   min   max
Vinh        2.0   1.9   2.1
S_overshoot_high  3.8  NA  NA
|
[Temperature Range]  27  100  0
[Voltage Range]      3.3V  3.0V  3.6V
[Pullup Reference]   3.3V  3.0V  3.6V
[Pulldown Reference] 0V  0V  0V
[POWER Clamp Reference] 3.3V NA NA
[GND Clamp Reference]   0V   NA NA
[Pulldown]
| V     I(typ)   I(min)   I(max)
-3.3    -80mA    -60mA    -100mA
 0.0     0       0        0
 3.3     80mA    NA       100mA
[Pullup]
-3.3     80mA   60mA   100mA
 0       0      0      0
 3.3    -80mA  -60mA  -100mA
[GND Clamp]
-3.3   -1.0A   NA   NA
-0.7   -1.0uA  NA   NA
 0.0    0      NA   NA
[POWER Clamp]
-3.3   1.0A   NA   NA
 0     0      NA   NA
[Ramp]
| variable  typ          min          max
dV/dt_r     1.98/1.5n    1.8/2n       2.2/1.1ns
dV/dt_f     1.9/1.4n     1.7/1.9n     NA
R_load = 300ohms
[Rising Waveform]
R_fixture = 50
V_fixture = 0
V_fixture_min = 0
V_fixture_max = 0
C_fixture = 2pF
|time     V(typ)   V(min)   V(max)
0.0S      0.0V     0.0V     0.0V
1nS       1.0V     0.9V     NA
2nS       3.3V     3.0V     3.6V
[Rising Waveform]
R_fixture = 50
V_fixture = 3.3
|time     V(typ)   V(min)   V(max)
0         0.1      NA       NA
1n        3.3      NA       NA
[Falling Waveform]
R_fixture= 50
V_fixture = 3.3
0         3.3     3.0    3.6
1n        0.4     0.5    0.2
"""

END = "[End]\n"


def full(model=MODEL):
    return HEADER + COMPONENT + SELECTOR + model + END


def c3(typ, mn=None, mx=None):
    return Corners(typ, mn, mx)


# -------------------------------------------------------------------- numbers


@pytest.mark.parametrize(
    "token, expected",
    [
        ("1.5", 1.5),
        ("-50", -50.0),
        ("+2.5e-3", 2.5e-3),
        ("3.3V", 3.3),
        ("80mA", 0.08),
        ("1.0uA", 1e-6),
        ("4.0pF", 4e-12),
        ("0.0S", 0.0),
        ("2nS", 2e-9),
        ("650p", 650e-12),
        ("3.5nH", 3.5e-9),
        ("250.0m", 0.25),
        ("300ohms", 300.0),
        ("5k", 5000.0),
        ("2M", 2e6),
        ("1.2G", 1.2e9),
        ("1T", 1e12),
        ("10f", 10e-15),
        ("0.0F", 0.0),
        (".5", 0.5),
        ("7.", 7.0),
    ],
)
def test_parse_number_accepts_scale_and_unit_suffixes(token, expected):
    assert parse_number(token, file="t", line=1) == pytest.approx(expected, rel=1e-12, abs=0.0)


def test_scale_factor_is_case_sensitive_and_one_letter_only():
    # M = mega, m = milli; 'F' is the unit farad, not femto (only one letter is looked at)
    assert parse_number("2M", file="t", line=1) == 2e6
    assert parse_number("2m", file="t", line=1) == 2e-3
    assert parse_number("3F", file="t", line=1) == 3.0
    assert parse_number("3fF", file="t", line=1) == pytest.approx(3e-15, rel=EXACT, abs=0.0)


@pytest.mark.parametrize(
    "token",
    [
        "nan",
        "inf",
        "-inf",
        "Infinity",
        "1_000",
        "0x10",
        "1e999",
        "1,5",
        "--1",
        "1.2.3",
        "",
        "V",
        "1e",
        "__import__('os')",
        "5" * 60,
    ],
)
def test_parse_number_rejects_non_ibis_numbers(token):
    with pytest.raises(IbisParseError) as e:
        parse_number(token, file="t.ibs", line=7)
    assert e.value.code == "ibis_bad_number"
    assert e.value.file == "t.ibs" and e.value.line == 7


def test_na_is_none_only_where_allowed():
    assert parse_number("NA", file="t", line=1, allow_na=True) is None
    with pytest.raises(IbisParseError):
        parse_number("NA", file="t", line=1)


# -------------------------------------------------------------------- header, component


def test_header_and_free_text_keywords(si_row):
    si_row("0.4a-keywords", case="header and free-text keywords")
    f = parse_ibis_text(full(), "demo.ibs")
    h = f.header
    assert (h.ibis_ver, h.file_name, h.file_rev) == ("4.2", "demo.ibs", "0.3")
    assert h.comment_char == "|"
    assert h.info["source"].startswith("invented")
    assert "free text" in h.info["notes"]
    assert not [d for d in f.diagnostics if d.severity == "error"]


def test_component_package_and_pins(si_row):
    si_row("0.4a-keywords", case="[Component], [Package], [Pin]")
    comp = parse_ibis_text(full(), "demo.ibs").components[0]
    assert (comp.name, comp.manufacturer) == ("DEMOCHIP", "Demo Corp.")
    p = comp.package
    assert p.r_pkg_ohm == c3(0.25, 0.225, 0.275)
    assert p.l_pkg_h == c3(3.5e-9, None, 4.5e-9)
    assert p.c_pkg_f == c3(1.2e-12, 1.0e-12, 1.5e-12)
    pins = {p.pin_name: p for p in comp.pins}
    assert list(pins) == ["A1", "A2", "B1", "B2"]
    a1 = pins["A1"]
    assert (a1.signal_name, a1.model_name) == ("IO_A", "buf_a")
    assert a1.r_pin_ohm == pytest.approx(0.2, rel=EXACT, abs=0.0)
    assert a1.l_pin_h == pytest.approx(2.5e-9, rel=EXACT, abs=0.0)
    assert a1.c_pin_f is None
    assert pins["A2"].r_pin_ohm is None and pins["A2"].model_name == "buf_sel"
    assert pins["B1"].model_name == "POWER" and pins["B1"].l_pin_h is None


def test_pin_columns_follow_the_header_in_any_order():
    text = (
        HEADER
        + "[Component] C\n[Manufacturer] M\n[Pin] signal_name model_name C_pin R_pin L_pin\n1 s m 2pF 1 3nH\n"
    )
    pin = parse_ibis_text(text, "x.ibs").components[0].pins[0]
    assert (pin.c_pin_f, pin.r_pin_ohm, pin.l_pin_h) == (pytest.approx(2e-12, rel=EXACT, abs=0.0), 1.0,
                                                         pytest.approx(3e-9, rel=EXACT, abs=0.0))


def test_pin_rows_with_wrong_column_count_and_duplicates_are_errors():
    base = HEADER + "[Component] C\n[Manufacturer] M\n[Pin] signal_name model_name R_pin L_pin C_pin\n"
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(base + "1 s m 1 2\n", "x.ibs")
    assert e.value.code == "ibis_bad_pin_row" and e.value.line == HEADER.count("\n") + 4
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(base + "1 s m\n1 t m\n", "x.ibs")
    assert e.value.code == "ibis_duplicate_pin"


def test_model_selector_first_entry_is_the_default(si_row):
    si_row("0.4a-keywords", case="[Model Selector]")
    sel = parse_ibis_text(full(), "demo.ibs").model_selectors["buf_sel"]
    assert [e.model_name for e in sel.entries] == ["buf_x", "buf_y"]
    assert sel.default_model_name == "buf_x"
    assert sel.entries[1].description == "second entry"


# -------------------------------------------------------------------- model


def test_model_scalars_and_corners(si_row):
    si_row("0.4a-keywords", case="[Model] scalars and corners")
    m = parse_ibis_text(full(), "demo.ibs").models["buf_a"]
    assert (m.model_type, m.polarity, m.enable) == ("I/O", "Non-Inverting", "Active-High")
    assert m.vinl_v == pytest.approx(0.8, rel=EXACT, abs=0.0) and m.vinh_v == pytest.approx(2.0, rel=EXACT,
                                                                                            abs=0.0)
    assert m.vmeas_v == pytest.approx(1.5, rel=EXACT, abs=0.0) and m.vref_v == 0.0
    assert m.cref_f == pytest.approx(5e-12, rel=EXACT, abs=0.0) and m.rref_ohm == 500.0
    assert m.c_comp_f == c3(4e-12, 3.5e-12, None)
    assert m.c_comp_pullup_f is None
    assert m.temperature_range_c == c3(27.0, 100.0, 0.0)
    assert m.voltage_range_v == c3(3.3, 3.0, 3.6)
    assert m.pullup_reference_v == c3(3.3, 3.0, 3.6)
    assert m.pulldown_reference_v == c3(0.0, 0.0, 0.0)
    assert m.power_clamp_reference_v == c3(3.3, None, None)
    assert m.gnd_clamp_reference_v == c3(0.0, None, None)
    assert (
        m.unsupported == []
        and m.line == HEADER.count("\n") + COMPONENT.count("\n") + SELECTOR.count("\n") + 1
    )


def test_model_spec_rows(si_row):
    si_row("0.4a-keywords", case="[Model Spec]")
    m = parse_ibis_text(full(), "demo.ibs").models["buf_a"]
    assert m.model_spec["Vinh"] == c3(2.0, 1.9, 2.1)
    assert m.model_spec["S_overshoot_high"] == c3(3.8, None, None)


def test_iv_tables_exclude_nothing_and_keep_na_as_nan(si_row):
    si_row("0.4a-keywords", case="I-V tables")
    m = parse_ibis_text(full(), "demo.ibs").models["buf_a"]
    pd = m.pulldown
    assert pd.voltage_v.tolist() == [-3.3, 0.0, 3.3]
    assert pd.current_typ_a.tolist() == pytest.approx([-0.08, 0.0, 0.08], rel=EXACT, abs=0.0)
    assert np.isnan(pd.current_min_a[2]) and pd.current_max_a[2] == pytest.approx(0.1, rel=EXACT, abs=0.0)
    assert m.pullup.current_typ_a[0] == pytest.approx(0.08, rel=EXACT, abs=0.0)
    assert m.gnd_clamp.current_typ_a.tolist() == pytest.approx([-1.0, -1e-6, 0.0], rel=EXACT, abs=0.0)
    assert np.isnan(m.gnd_clamp.current_min_a).all()
    assert m.power_clamp.voltage_v.tolist() == [-3.3, 0.0]


def test_ramp_keeps_the_fraction_unreduced_and_na_corners(si_row):
    si_row("0.4a-keywords", case="[Ramp]")
    r = parse_ibis_text(full(), "demo.ibs").models["buf_a"].ramp
    assert (r.dv_dt_r.typ.dv_v, r.dv_dt_r.typ.dt_s) == (pytest.approx(1.98, rel=EXACT, abs=0.0),
                                                        pytest.approx(1.5e-9, rel=EXACT, abs=0.0))
    assert (r.dv_dt_r.min.dv_v, r.dv_dt_r.min.dt_s) == (pytest.approx(1.8, rel=EXACT, abs=0.0),
                                                        pytest.approx(2e-9, rel=EXACT, abs=0.0))
    assert r.dv_dt_r.max.dt_s == pytest.approx(1.1e-9, rel=EXACT, abs=0.0)
    assert r.dv_dt_f.max is None and r.dv_dt_f.typ.dv_v == pytest.approx(1.9, rel=EXACT, abs=0.0)
    assert r.r_load_ohm == 300.0


def test_ramp_without_slash_is_an_error():
    bad = MODEL.replace("1.98/1.5n", "1.32n")
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(bad), "demo.ibs")
    assert e.value.code == "ibis_bad_ramp"


def test_waveforms_with_asymmetric_fixture_voltages(si_row):
    si_row("0.4a-keywords", case="V-T waveforms")
    m = parse_ibis_text(full(), "demo.ibs").models["buf_a"]
    r1, r2 = m.rising_waveforms
    assert r1.r_fixture_ohm == 50.0 and r1.v_fixture_v == 0.0
    assert r1.v_fixture_min_v == 0.0 and r1.v_fixture_max_v == 0.0
    assert r1.c_fixture_f == pytest.approx(2e-12, rel=EXACT, abs=0.0) and r1.l_fixture_h is None
    assert r1.time_s.tolist() == pytest.approx([0.0, 1e-9, 2e-9], rel=EXACT, abs=0.0)
    assert r1.v_typ_v.tolist() == pytest.approx([0.0, 1.0, 3.3], rel=EXACT, abs=0.0)
    assert np.isnan(r1.v_max_v[1]) and r1.v_max_v[2] == pytest.approx(3.6, rel=EXACT, abs=0.0)
    # the second table has V_fixture_min/max on neither (and the first has both): not paired
    assert r2.v_fixture_v == 3.3 and r2.v_fixture_min_v is None and r2.v_fixture_max_v is None
    assert np.isnan(r2.v_min_v).all()
    (f1,) = m.falling_waveforms
    assert f1.r_fixture_ohm == 50.0 and f1.v_min_v.tolist() == pytest.approx([3.0, 0.5], rel=EXACT, abs=0.0)


def test_one_sided_fixture_voltage_pair():
    one = MODEL.replace("V_fixture_min = 0\n", "")
    r1 = parse_ibis_text(full(one), "demo.ibs").models["buf_a"].rising_waveforms[0]
    assert r1.v_fixture_min_v is None and r1.v_fixture_max_v == 0.0


def test_c_comp_pieces_alone_and_both_forms_stored_with_info(si_row):
    si_row("0.4a-malformed", case="both C_comp forms (an info diagnostic)")
    pieces = MODEL.replace(
        "C_comp       4.0pF   3.5pF   NA",
        "C_comp_pullup 1pF 1pF 1pF\nC_comp_pulldown 2pF NA NA\n"
        "C_comp_power_clamp 3pF NA NA\nC_comp_gnd_clamp 4pF NA NA",
    )
    m = parse_ibis_text(full(pieces), "demo.ibs").models["buf_a"]
    assert m.c_comp_f is None
    assert m.c_comp_pullup_f.typ == 1e-12 and m.c_comp_pulldown_f.typ == 2e-12
    assert m.c_comp_power_clamp_f.typ == 3e-12 and m.c_comp_gnd_clamp_f.typ == 4e-12
    both = MODEL.replace("C_comp       4.0pF", "C_comp_pullup 1pF 1pF 1pF\nC_comp       4.0pF")
    m = parse_ibis_text(full(both), "demo.ibs").models["buf_a"]
    assert m.c_comp_f.typ == 4e-12 and m.c_comp_pullup_f.typ == 1e-12
    (d,) = [x for x in m.diagnostics if x.code == "ibis_c_comp_both"]
    assert d.severity == "info" and "6.1" in d.message and d.file == "demo.ibs" and d.line


def test_bad_number_in_a_table_names_file_and_line(si_row):
    si_row("0.4a-malformed", case="bad number")
    bad = MODEL.replace(" 0.0     0       0        0", " 0.0     x1      0        0")
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(bad), "demo.ibs")
    assert e.value.code == "ibis_bad_number" and e.value.file == "demo.ibs"
    expected_line = full(bad).split("\n").index(" 0.0     x1      0        0") + 1
    assert e.value.line == expected_line
    assert "demo.ibs" in str(e.value) and str(expected_line) in str(e.value)


def test_row_count_over_the_spec_limit(si_row):
    si_row("0.4a-malformed", case="row count over the limit")
    gnd = "-3.3   -1.0A   NA   NA\n-0.7   -1.0uA  NA   NA\n 0.0    0      NA   NA\n"
    assert gnd in MODEL

    def with_rows(n):
        return MODEL.replace(gnd, "".join(f"{v / 10:.1f} 0 NA NA\n" for v in range(n)))

    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(with_rows(ibis_parser.MAX_IV_ROWS + 1)), "demo.ibs")
    assert e.value.code == "ibis_too_many_rows"
    m = parse_ibis_text(full(with_rows(ibis_parser.MAX_IV_ROWS)), "demo.ibs").models["buf_a"]
    assert len(m.gnd_clamp.voltage_v) == ibis_parser.MAX_IV_ROWS


def test_table_with_one_row_and_three_columns_are_errors():
    one = MODEL.replace(" 3.3     80mA    NA       100mA\n", "").replace(
        "-3.3    -80mA    -60mA    -100mA\n 0.0     0       0        0\n", "-3.3 -80mA -60mA -100mA\n"
    )
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(one), "demo.ibs")
    assert e.value.code == "ibis_too_few_rows"
    short = MODEL.replace(" 0.0     0       0        0", " 0.0     0       0")
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(short), "demo.ibs")
    assert e.value.code == "ibis_bad_table_row"


def test_waveform_row_limit_and_limits_are_the_specs():
    assert ibis_parser.MAX_LINE_CHARS == 1024
    assert ibis_parser.MAX_IV_ROWS == 100
    assert ibis_parser.MAX_WAVEFORM_ROWS == 1000
    assert ibis_parser.MAX_WAVEFORMS_PER_MODEL == 100
    rows = "\n".join(f"{i}n {i} NA NA" for i in range(ibis_parser.MAX_WAVEFORM_ROWS + 1))
    over = MODEL.replace(
        "[Falling Waveform]\n", "[Falling Waveform]\nR_fixture=50\nV_fixture=0\n" + rows + "\n[X]\n", 1
    )
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(over.replace("[X]\n", "")), "demo.ibs")
    assert e.value.code == "ibis_too_many_rows"


def test_too_many_waveform_tables_per_model(monkeypatch):
    monkeypatch.setattr(ibis_parser, "MAX_WAVEFORMS_PER_MODEL", 3)
    extra = "[Rising Waveform]\nR_fixture=50\nV_fixture=0\n0 0 NA NA\n1n 1 NA NA\n"
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(MODEL + extra), "demo.ibs")
    assert e.value.code == "ibis_too_many_waveforms"


def test_missing_and_unknown_model_type():
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(MODEL.replace("Model_type   I/O\n", "")), "demo.ibs")
    assert e.value.code == "ibis_missing_model_type"
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(MODEL.replace("I/O\n", "Bidir\n", 1)), "demo.ibs")
    assert e.value.code == "ibis_bad_model_type"


# -------------------------------------------------------------------- diagnostics


def test_unsupported_keywords_are_diagnostics_with_line_numbers_and_swallow_their_rows():
    text = full(MODEL + "[Receiver Thresholds]\nVth = 1.5\n0 0 0 0\n") + ""
    f = parse_ibis_text(text, "demo.ibs")
    d = [x for x in f.diagnostics if x.code == "ibis_unsupported_keyword"]
    kws = {x.keyword: x.line for x in d}
    assert "receiver thresholds" in kws
    assert text.split("\n")[kws["receiver thresholds"] - 1] == "[Receiver Thresholds]"
    assert all(x.severity == "unsupported" and x.file == "demo.ibs" for x in d)
    assert "0.6" in d[0].message
    # the swallowed rows did not land in the previous table
    assert len(f.models["buf_a"].falling_waveforms[0].time_s) == 2


def test_component_level_unsupported_keywords_do_not_corrupt_the_pin_list():
    text = full().replace(
        "B2     GND          GND\n",
        "B2     GND          GND\n[Diff Pin] inv_pin vdiff tdelay_typ tdelay_min tdelay_max\n"
        "A1 A2 100mV 0 0 0\n"
        "[Series Pin Mapping] pin_2 model_name function_table_group\nB1 B2 buf_a 1\n",
    )
    f = parse_ibis_text(text, "demo.ibs")
    assert [p.pin_name for p in f.components[0].pins] == ["A1", "A2", "B1", "B2"]
    kws = {d.keyword for d in f.diagnostics if d.code == "ibis_unsupported_keyword"}
    assert "series pin mapping" in kws and "diff pin" not in kws
    assert [(d.pin, d.inv_pin) for d in f.components[0].diff_pins] == [("A1", "A2")]


def test_add_submodel_marks_the_model_unsupported_but_parses_the_rest():
    text = full(
        MODEL.replace("[Pulldown]\n", "[Add Submodel]\n| name  mode\nsubm  Non-Driving\n[Pulldown]\n", 1)
    )
    m = parse_ibis_text(text, "demo.ibs").models["buf_a"]
    assert len(m.unsupported) == 1 and "[Add Submodel]" in m.unsupported[0] and "0.6" in m.unsupported[0]
    assert m.pulldown is not None


def test_series_models_are_unsupported_by_type():
    text = full(MODEL + "\n[Model] ser_a\nModel_type Series\nC_comp 1pF NA NA\n[R Series]  10  9  11\n")
    f = parse_ibis_text(text, "demo.ibs")
    assert f.models["ser_a"].unsupported and "Series" in f.models["ser_a"].unsupported[0]
    assert f.models["buf_a"].unsupported == []


def test_submodel_blocks_do_not_attach_their_tables_to_the_previous_model():
    text = full(MODEL + "[Submodel] sm1\nSubmodel_type Dynamic_clamp\n[GND_clamp]\n-1 -1 -1 -1\n0 0 0 0\n")
    f = parse_ibis_text(text, "demo.ibs")
    assert len(f.models["buf_a"].gnd_clamp.voltage_v) == 3
    assert any(d.keyword == "submodel" and d.severity == "unsupported" for d in f.diagnostics)


def test_keyword_spelling_comment_char_and_blank_handling():
    text = (
        "[IBIS ver] 4.2\n[File name] a.ibs\n[File Rev] 1\n[Comment Char] !_char\n"
        "[Component] C ! trailing comment\n[Manufacturer] M\n[Pin] signal_name model_name\n"
        "1 s m ! comment | not a comment now\n"
        "| this line is data now? no: a pipe is no comment, so keep it out\n"
    )
    # after [Comment Char] !_char the pipe is no longer a comment: the last line is a bad pin row
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(text, "a.ibs")
    assert e.value.code == "ibis_bad_pin_row"
    ok = text.rsplit("|", 1)[0].rsplit("\n", 1)[0] + "\n"
    f = parse_ibis_text(ok, "a.ibs")
    assert f.header.comment_char == "!"
    assert f.components[0].name == "C" and len(f.components[0].pins) == 1


def test_bad_comment_char_and_missing_ibis_ver():
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text("[IBIS Ver] 4.2\n[Comment Char] x_char\n", "a.ibs")
    assert e.value.code == "ibis_bad_comment_char"
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text("[File Name] a.ibs\n[IBIS Ver] 4.2\n", "a.ibs")
    assert e.value.code == "ibis_ver_not_first"
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text("| nothing\n", "a.ibs")
    assert e.value.code == "ibis_missing_ibis_ver"


# -------------------------------------------------------------------- untrusted input


def test_size_and_line_limits(monkeypatch):
    long_line = "[Notes] " + "x" * ibis_parser.MAX_LINE_CHARS + "\n"
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(HEADER + long_line, "a.ibs")
    assert e.value.code == "ibis_line_too_long" and e.value.line == HEADER.count("\n") + 1
    exact = "[Notes] " + "x" * (ibis_parser.MAX_LINE_CHARS - len("[Notes] ")) + "\r\n"
    parse_ibis_text(HEADER + exact, "a.ibs")
    monkeypatch.setattr(ibis_parser, "MAX_FILE_BYTES", 100)
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(), "a.ibs")
    assert e.value.code == "ibis_file_too_large"


def test_oversized_file_on_disk_is_refused_before_reading(tmp_path, monkeypatch):
    p = tmp_path / "big.ibs"
    p.write_bytes(b"[IBIS Ver] 4.2\n" + b"|" * 200 + b"\n")
    monkeypatch.setattr(ibis_parser, "MAX_FILE_BYTES", 100)
    with pytest.raises(IbisParseError) as e:
        ibis_parser.parse_ibis_file(p)
    assert e.value.code == "ibis_file_too_large" and e.value.file == "big.ibs"


def test_binary_and_non_ascii_input():
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(b"[IBIS Ver] 4.2\n\x00\x01\x02", "a.ibs")
    assert e.value.code == "ibis_binary_input"
    f = parse_ibis_text(
        b"[IBIS Ver] 4.2\n| caf\xe9 in a comment\n[File Name] a.ibs\n[File Rev] 1\n[End]\n", "a.ibs"
    )
    assert any(d.code == "ibis_non_ascii" and d.line == 2 for d in f.diagnostics)


def test_duplicate_model_names_and_pathological_counts(monkeypatch):
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(MODEL + MODEL), "demo.ibs")
    assert e.value.code == "ibis_duplicate_model"
    monkeypatch.setattr(ibis_parser, "MAX_PIN_ROWS", 2)
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(), "demo.ibs")
    assert e.value.code == "ibis_too_many_rows"


def test_collect_mode_turns_a_broken_model_into_an_unsupported_model():
    bad = MODEL.replace(" 0.0     0       0        0", " 0.0     x1      0        0")
    f = parse_ibis_text(full(bad + MODEL.replace("buf_a", "buf_b")), "demo.ibs", on_error="collect")
    assert f.models["buf_b"].unsupported == []
    assert "ibis_bad_number" in f.models["buf_a"].unsupported[0]
    assert any(d.severity == "error" and d.code == "ibis_bad_number" and d.line for d in f.diagnostics)


# -------------------------------------------------------------------- lazy index


def test_index_lists_models_without_parsing_their_tables():
    idx = index_ibis_text(full(), "demo.ibs")
    assert list(idx.models) == ["buf_a"]
    ref = idx.models["buf_a"]
    assert ref.unsupported_reasons == [] and ref.start_offset < ref.end_offset
    assert idx.header.ibis_ver == "4.2" and idx.components[0].name == "DEMOCHIP"
    m = idx.parse_model("buf_a")
    assert m.pullup is not None
    with pytest.raises(KeyError):
        idx.parse_model("nope")


def test_index_reports_unsupported_reasons_from_keywords_only():
    text = full(MODEL.replace("[Pulldown]\n", "[Add Submodel]\nsubm Non-Driving\n[Pulldown]\n", 1))
    idx = index_ibis_text(text, "demo.ibs")
    assert idx.models["buf_a"].unsupported_reasons


def test_model_slices_use_the_comment_char_in_effect_at_the_model():
    text = (
        "[IBIS Ver] 4.2\n[File Name] a.ibs\n[File Rev] 1\n[Comment Char] !_char\n"
        "[Component] C\n[Manufacturer] M\n"
        "[Pin] signal_name model_name\n1 s m\n"
        "[Model] m\nModel_type Input\nVinl = 0.8 ! comment\nVinh = 2\nC_comp 1p NA NA\n"
        "[Voltage Range] 3.3 NA NA\n"
        "[GND Clamp]\n-1 -1 NA NA\n0 0 NA NA\n[End]\n"
    )
    m = index_ibis_text(text, "a.ibs").parse_model("m")
    assert m.vinl_v == 0.8 and m.vinh_v == 2.0 and len(m.gnd_clamp.voltage_v) == 2


def test_listing_models_of_a_large_synthetic_file_is_fast():
    parts = [HEADER, COMPONENT.replace("buf_a", "m0").replace("buf_sel", "m1")]
    one = MODEL.split("[Model]   buf_a\n", 1)[1]
    for i in range(300):
        parts.append(f"[Model] m{i}\n{one}")
    t0 = time.perf_counter()
    idx = index_ibis_text("".join(parts), "big.ibs")
    assert len(idx.models) == 300
    assert time.perf_counter() - t0 < 2.0


# -------------------------------------------------------------------- packages


PKG_HEAD = """\
[IBIS Ver]   4.2
[Comment Char] |_char
[File Name]  demo.pkg
[File Rev]   1.0
[Define Package Model]  PKG1
[Manufacturer]  Demo Corp.
[OEM]           Demo Pack
[Description]   invented 4-ball package
[Number of Pins] 4
[Pin Numbers]
A1     | 1  NET_A
B1     | 2  NET_B
C1
D1
"""


def pkg_text(r, ind, c, tail="[End Package Model]\n[End]\n"):
    return PKG_HEAD + "[Model Data]\n" + r + ind + c + "[End Model Data]\n" + tail


BANDED_R = (
    "[Resistance Matrix] Banded_matrix\n[Bandwidth] 0\n[Row] A1\n0.1\n[Row] B1\n0.2\n"
    "[Row] C1\n0.3\n[Row] D1\n0.4\n"
)
SPARSE_L = (
    "[Inductance Matrix] Sparse_matrix\n[Row] A1\nA1 1n\nB1 0.1n\nD1 20p\n[Row] B1\nB1 2nH\nC1 0.2n\n"
    "[Row] C1\nC1 3n\n[Row] D1\nD1 4n\n"
)
FULL_C = (
    "[Capacitance Matrix] Full_matrix\n[Row] A1\n1p -0.1p 0 -0.01p\n[Row] B1\n2p -0.2p 0\n"
    "[Row] C1\n3p -0.3p\n[Row] D1\n4p\n"
)


def test_define_package_model_with_all_three_matrix_formats(si_row):
    si_row("0.4a-keywords", case="[Define Package Model], three matrix formats")
    f = parse_ibis_text(pkg_text(BANDED_R, SPARSE_L, FULL_C), "demo.pkg")
    pm = f.package_models["PKG1"]
    assert (pm.manufacturer, pm.oem, pm.description) == ("Demo Corp.", "Demo Pack", "invented 4-ball package")
    assert pm.number_of_pins == 4 and pm.pin_numbers == ["A1", "B1", "C1", "D1"]
    r, l_, c = pm.resistance_ohm, pm.inductance_h, pm.capacitance_f
    assert (r.kind, r.bandwidth) == ("banded", 0) and (l_.kind, c.kind) == ("sparse", "full")
    assert [r.diagonal("A1"), r.diagonal("D1")] == [0.1, 0.4]
    assert not r.has_coupling()
    assert l_.diagonal("B1") == pytest.approx(2e-9, rel=EXACT, abs=0.0)
    assert l_.value("A1", "B1") == pytest.approx(0.1e-9, rel=EXACT, abs=0.0)
    assert l_.value("B1", "A1") == pytest.approx(0.1e-9, rel=EXACT, abs=0.0)  # symmetric
    assert l_.value("A1", "D1") == pytest.approx(20e-12, rel=EXACT, abs=0.0) and l_.value("A1", "C1") == 0.0
    assert l_.has_coupling()
    assert c.diagonal("C1") == pytest.approx(3e-12, rel=EXACT, abs=0.0)
    assert c.value("A1", "B1") == pytest.approx(-0.1e-12, rel=EXACT, abs=0.0)
    assert c.value("D1", "A1") == pytest.approx(-0.01e-12, rel=EXACT, abs=0.0)
    assert c.value("B1", "D1") == 0.0


def test_pin_numbers_ignore_continuation_comments():
    f = parse_ibis_text(pkg_text(BANDED_R, SPARSE_L, FULL_C), "demo.pkg")
    assert f.package_models["PKG1"].pin_numbers == ["A1", "B1", "C1", "D1"]


def test_banded_matrix_both_row_conventions():
    # bandwidth 1, N=4: shrinking rows (2,2,2,1) or wrap-around rows (2 each)
    shrink = (
        "[Resistance Matrix] Banded_matrix\n[Bandwidth] 1\n[Row] A1\n1 .1\n[Row] B1\n2 .2\n"
        "[Row] C1\n3 .3\n[Row] D1\n4\n"
    )
    wrap = shrink.replace("[Row] D1\n4\n", "[Row] D1\n4 .4\n")
    a = parse_ibis_text(pkg_text(shrink, SPARSE_L, FULL_C), "d.pkg").package_models["PKG1"].resistance_ohm
    assert a.value("B1", "C1") == pytest.approx(0.2, rel=EXACT, abs=0.0) and a.value("A1", "D1") == 0.0
    b = parse_ibis_text(pkg_text(wrap, SPARSE_L, FULL_C), "d.pkg").package_models["PKG1"].resistance_ohm
    assert b.value("D1", "A1") == pytest.approx(0.4, rel=EXACT, abs=0.0)
    wrong = shrink.replace("[Row] B1\n2 .2\n", "[Row] B1\n2 .2 .3\n")
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(wrong, SPARSE_L, FULL_C), "d.pkg")
    assert e.value.code == "ibis_bad_matrix_row"


def test_matrix_errors(si_row):
    si_row("0.4a-malformed", case="unknown matrix type and other matrix errors")
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(
            pkg_text(BANDED_R.replace("Banded_matrix", "Triangular_matrix"), SPARSE_L, FULL_C), "d.pkg"
        )
    assert e.value.code == "ibis_unknown_matrix_type" and e.value.line is not None
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(BANDED_R, SPARSE_L, FULL_C.replace("[Row] D1\n4p\n", "[Row] D1\n")), "d.pkg")
    assert e.value.code == "ibis_bad_matrix_row"
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(BANDED_R, SPARSE_L.replace("D1 20p", "Z9 20p"), FULL_C), "d.pkg")
    assert e.value.code == "ibis_unknown_matrix_pin"
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(BANDED_R.replace("[Bandwidth] 0\n", ""), SPARSE_L, FULL_C), "d.pkg")
    assert e.value.code == "ibis_missing_bandwidth"
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(
            pkg_text(BANDED_R.replace("[Bandwidth] 0", "[Bandwidth] 9"), SPARSE_L, FULL_C), "d.pkg"
        )
    assert e.value.code == "ibis_bad_bandwidth"
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(BANDED_R + "[Row] A1\n0.1\n", SPARSE_L, FULL_C), "d.pkg")
    assert e.value.code == "ibis_duplicate_matrix_row"


def test_matrix_size_limits(monkeypatch):
    monkeypatch.setattr(ibis_parser, "MAX_MATRIX_PINS", 3)
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(BANDED_R, SPARSE_L, FULL_C), "d.pkg")
    assert e.value.code == "ibis_matrix_too_large"
    monkeypatch.setattr(ibis_parser, "MAX_MATRIX_PINS", 100)
    monkeypatch.setattr(ibis_parser, "MAX_MATRIX_ENTRIES", 5)
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(BANDED_R, SPARSE_L, FULL_C), "d.pkg")
    assert e.value.code == "ibis_matrix_too_large"


def test_pin_count_mismatch_and_absent_resistance_matrix():
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(
            pkg_text(BANDED_R, SPARSE_L, FULL_C).replace("[Number of Pins] 4", "[Number of Pins] 5"), "d.pkg"
        )
    assert e.value.code == "ibis_pin_count_mismatch"
    pm = parse_ibis_text(pkg_text("", SPARSE_L, FULL_C), "d.pkg").package_models["PKG1"]
    assert pm.resistance_ohm is None


def test_package_model_in_an_ibs_file_and_component_reference():
    text = full() + PKG_HEAD.split("\n", 4)[4].replace("[Manufacturer]", "[Manufacturer]") + ""
    text = (
        HEADER
        + COMPONENT
        + "[Package Model] PKG1\n"
        + SELECTOR
        + MODEL
        + PKG_HEAD.split("\n", 4)[4]
        + ("[Model Data]\n" + BANDED_R + SPARSE_L + FULL_C + "[End Model Data]\n[End Package Model]\n[End]\n")
    )
    f = parse_ibis_text(text, "demo.ibs")
    assert f.components[0].package_model_name == "PKG1"
    assert "PKG1" in f.package_models and "buf_a" in f.models


# -------------------------------------------------------------------- private vendor files


PRIVATE = os.environ.get("COPPERNICUS_PRIVATE_IBIS")


@pytest.mark.skipif(not PRIVATE, reason="COPPERNICUS_PRIVATE_IBIS not set")
def test_private_vendor_files_parse():
    """Counts only: no vendor name, value or path is printed."""
    folder = Path(PRIVATE)
    files = sorted(p for p in folder.rglob("*") if p.suffix.lower() in (".ibs", ".pkg"))  # subfolders too
    assert files, "no .ibs/.pkg in the private folder"
    n_models = n_ok = n_unsupported = n_pkg = 0
    unsupported_kinds = collections.Counter()
    diag_kinds = collections.Counter()
    failures = collections.Counter()
    ibs_files = [p for p in files if p.suffix.lower() == ".ibs"]
    largest = max(ibs_files, key=lambda p: p.stat().st_size, default=None)
    for p in files:
        try:
            f = ibis_parser.parse_ibis_file(p, on_error="collect")
        except IbisParseError as e:  # header level failure: report only code and line
            failures[f"{p.suffix}:{e.code}@{e.line}"] += 1
            continue
        n_pkg += len(f.package_models)
        for m in f.models.values():
            n_models += 1
            if m.unsupported:
                n_unsupported += 1
                for reason in m.unsupported:
                    unsupported_kinds[reason.split(":")[0][:40]] += 1
            else:
                n_ok += 1
        for d in f.diagnostics:
            diag_kinds[(d.severity, d.code)] += 1
    t0 = time.perf_counter()
    idx = ibis_parser.index_ibis_file(largest) if largest else None
    t_index = time.perf_counter() - t0
    errors = {k: v for k, v in diag_kinds.items() if k[0] == "error"}
    print(
        f"\nPRIVATE files={len(files)} models={n_models} parsed_ok={n_ok} unsupported={n_unsupported} "
        f"package_models={n_pkg} listing_s={t_index:.3f} listed={len(idx.models) if idx else 0}"
    )
    print("PRIVATE unsupported reasons:", dict(unsupported_kinds))
    print("PRIVATE diagnostics:", {f"{s}/{c}": v for (s, c), v in sorted(diag_kinds.items())})
    assert not failures, dict(failures)
    assert not errors, errors
    assert math.isfinite(t_index) and t_index < 2.0


def _keyword_names(path: Path) -> list:
    """The keyword names of a file, one per keyword line, computed here (as tests/test_si_ibis_inspect.py
    does, independently of the reader's scan)."""
    out = []
    for raw in path.read_bytes().decode("latin-1").split("\n"):
        if raw.startswith("[") and "]" in raw and raw.index("]") <= 81:     # a name of 80 characters at most
            out.append(" ".join(raw[1:raw.index("]")].replace("_", " ").lower().split()))
    return out


@pytest.mark.skipif(not PRIVATE, reason="COPPERNICUS_PRIVATE_IBIS not set")
def test_private_vendor_files_inspect_without_an_exception():
    """Task 3.4 (IBIS inspect) on every user .ibs/.pkg (with the .pkg files next to each): no exception,
    and the listing's gate holds on each file (used + ignored names == the file's keyword names; the
    occurrences add up to its keyword lines). Confidential: only integer counts and our own category
    and status words leave :func:`_private_inspect_counts`; an exception is counted, never shown."""
    counts = _private_inspect_counts(PRIVATE)
    print("\nPRIVATE inspect:", dict(sorted(counts.items())))
    assert counts["files"] > 0
    assert counts["exceptions"] == 0
    assert counts["gate_failed"] == 0 and counts["gate_held"] == counts["files"]


def _private_inspect_counts(folder: str) -> collections.Counter:
    from coppernicus.service.ibis import ibis_inspect

    counts = collections.Counter()
    t0 = time.perf_counter()
    for path in sorted(p for p in Path(folder).rglob("*") if p.suffix.lower() in (".ibs", ".pkg")):
        counts["files"] += 1
        try:
            doc = ibis_inspect(str(path))
            names = _keyword_names(path)
            listed = [e for e in doc["keywords_ignored"] if e["category"] != "malformed"]   # Step E fix M6
            used = {e["name"] for e in doc["keywords_used"]}
            ignored = {e["name"] for e in listed}
            total = sum(e["occurrences"] for e in doc["keywords_used"] + listed)
            held = (used | ignored == set(names) and not used & ignored and total == len(names)
                    == doc["keyword_lines"])
        except Exception:                                           # noqa: BLE001 (confidential)
            counts["exceptions"] += 1
            continue
        counts["gate_held" if held else "gate_failed"] += 1
        counts["keyword_lines"] += len(names)
        counts["names_used"] += len(used)
        for e in doc["keywords_ignored"]:
            counts[f"names_ignored_{e['category']}"] += 1
        for m in doc["models"]:
            counts[f"models_{m['status']}"] += 1
            counts["models_reduced_accuracy"] += m["reduced_accuracy"]
            counts["ramp_checks"] += sum(len(c["ramp_checks"]) for c in m["corners"].values())
            counts["ramp_checks_inconsistent"] += sum(not r["consistent"] for c in m["corners"].values()
                                                      for r in c["ramp_checks"])
        counts["pins"] += sum(len(c["pins"]) for c in doc["components"])
        counts["pins_without_package"] += sum(p["package"]["typ"] is None for c in doc["components"]
                                              for p in c["pins"])
        counts["package_models_coupled"] += sum(bool(p["coupling"]) for p in doc["package_models"])
        counts["limits_hit"] += len(doc["limits_hit"])
    counts["seconds"] = round(time.perf_counter() - t0, 1)
    return counts


# -------------------------------------------------------------------- robustness


def test_truncated_and_mutated_input_only_ever_raises_ibis_parse_error():
    import random

    text = (
        full()
        + PKG_HEAD.split("\n", 4)[4]
        + "[Model Data]\n"
        + BANDED_R
        + SPARSE_L
        + FULL_C
        + "[End Model Data]\n"
    )
    raw = text.encode()
    for cut in range(0, len(raw), 7):
        try:
            parse_ibis_text(raw[:cut], "f.ibs", on_error="collect")
        except IbisParseError:
            pass
    rng = random.Random(20261202)
    alphabet = b"[]|=/ \n\t-+.eE0123456789NAabcpnkmM\xff\x01"
    for _ in range(400):
        buf = bytearray(raw)
        for _ in range(rng.randint(1, 8)):
            buf[rng.randrange(len(buf))] = rng.choice(alphabet)
        try:
            parse_ibis_text(bytes(buf), "f.ibs", on_error="collect")
        except IbisParseError:
            pass


def test_hostile_row_floods_are_cut_off_early(monkeypatch):
    monkeypatch.setattr(ibis_parser, "MAX_BODY_LINES", 50)
    flood = "[Notes]\n" + "x\n" * 200
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(HEADER + flood, "a.ibs")
    assert e.value.code == "ibis_too_many_rows"
    row = "[Row] A1\n" + "1 " * 20 + "\n"
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(FULL_C.replace("[Row] A1\n", row, 1), SPARSE_L, BANDED_R), "d.pkg")
    assert e.value.code == "ibis_bad_matrix_row"


# -------------------------------------------------------------------- fix round 1 (review findings)


def _coll(text, name="demo.ibs"):
    return parse_ibis_text(text, name, on_error="collect")


@pytest.mark.parametrize(
    "where",
    [
        ("[Package]\n", "[Package]\n=\n"),
        ("[Rising Waveform]\nR_fixture = 50\n", "[Rising Waveform]\n==\nR_fixture = 50\n"),
        ("[Ramp]\n", "[Ramp]\n =\n"),
        ("Model_type   I/O\n", "Model_type   I/O\n=\n"),
    ],
    ids=["package", "waveform", "ramp", "model"],
)
def test_a_line_of_only_equals_signs_is_an_ibis_parse_error(where):
    old, new = where
    text = full().replace(old, new, 1)
    assert text != full()
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(text, "demo.ibs")
    assert e.value.code == "ibis_bad_row" and e.value.line
    if old != "[Package]\n":  # a component-level error always raises; a model-level one is collected
        f = _coll(text)
        assert "ibis_bad_row" in f.models["buf_a"].unsupported[0]


def test_text_under_bodyless_keywords_and_before_ibis_ver_is_listed():
    text = (
        "junk before the first keyword\n"
        "[IBIS Ver] 4.2\nstray row\n[File Name] a.ibs\n[File Rev] 1\n"
        "[Component] C\nSi_location Pin\nTiming_location Die\nrandom 1 2 3\n[Manufacturer] M\n"
        "[Pin] signal_name model_name\n1 s m\n"
        "[Model] m\nModel_type Input\nVinl = 0.8\nVinh = 2\nC_comp 1p NA NA\n"
        "[Voltage Range] 3.3 NA NA\nextra line\n[End]\n"
    )
    f = parse_ibis_text(text, "a.ibs")
    by = collections.defaultdict(list)
    for d in f.diagnostics:
        by[d.code].append(d.line)
    assert by["ibis_unexpected_text"] == [1, 3, 9, 19] or sorted(by["ibis_unexpected_text"]) == [1, 3, 9, 19]
    uns = [d for d in f.diagnostics if d.code == "ibis_unsupported_keyword"]
    assert sorted(d.line for d in uns) == [7, 8]
    assert not [d for d in f.diagnostics if d.severity == "error"]


def test_missing_matrix_data_is_never_a_silent_zero():
    no_row_c = FULL_C.replace("[Row] C1\n3p -0.3p\n", "")
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(BANDED_R, SPARSE_L, no_row_c), "d.pkg")
    assert e.value.code in ("ibis_missing_matrix_row", "ibis_bad_matrix_row")
    only_rows = FULL_C.replace("[Row] D1\n4p\n", "")
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(BANDED_R, SPARSE_L, only_rows), "d.pkg")
    assert e.value.code == "ibis_missing_matrix_row"
    no_diag = SPARSE_L.replace("[Row] A1\nA1 1n\nB1 0.1n\n", "[Row] A1\nB1 0.1n\n")
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(BANDED_R, no_diag, FULL_C), "d.pkg")
    assert e.value.code == "ibis_missing_diagonal"
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(BANDED_R, "", FULL_C), "d.pkg")
    assert e.value.code == "ibis_missing_matrix" and "Inductance" in e.value.message
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(BANDED_R, SPARSE_L, ""), "d.pkg")
    assert e.value.code == "ibis_missing_matrix" and "Capacitance" in e.value.message
    f = parse_ibis_text(pkg_text("", SPARSE_L, FULL_C), "d.pkg")
    assert any(d.code == "ibis_resistance_absent" and d.severity == "info" for d in f.diagnostics)


def test_waveform_needs_r_fixture_and_v_fixture():
    nov = MODEL.replace("R_fixture = 50\nV_fixture = 3.3\n|time", "R_fixture = 50\n|time")
    assert nov != MODEL
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(nov), "demo.ibs")
    assert e.value.code == "ibis_bad_waveform" and "V_fixture is required" in e.value.message
    nor = MODEL.replace("R_fixture = 50\nV_fixture = 3.3\n|time", "V_fixture = 3.3\n|time")
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(nor), "demo.ibs")
    assert e.value.code == "ibis_bad_waveform" and "R_fixture is required" in e.value.message


def test_termination_network_keywords_make_the_model_unsupported():
    for kw in ("[Rgnd]  100 90 110", "[Rpower] 100 90 110", "[Rac] 50 NA NA", "[Cac] 1p NA NA"):
        text = full(
            "[Model] term\nModel_type Terminator\nC_comp 1p NA NA\n[Voltage Range] 3.3 NA NA\n" + kw + "\n"
        )
        m = parse_ibis_text(text, "demo.ibs").models["term"]
        assert m.unsupported and kw.split("]")[0][1:].lower() in m.unsupported[0].lower()


SECTIONS = (
    "[IBIS Ver] 4.2\n[File Name] s.pkg\n[File Rev] 1\n[Define Package Model] P\n[Manufacturer] M\n[OEM] O\n"
    "[Description] d\n[Number Of Sections] 3\n[Number Of Pins] 2\n[Pin Numbers]\n"
    "A1 Len=0 L=2.3n /        | bond wire\n"
    "Len=1.2 L=1.0n C=2.5p /\n  Fork\n  Len=1.0 L=2.0n C=1.5p /\n  Endfork\nLen=0.5 L=1.0 C=2.5p/\n"
    "A2 Len=0 L=1.2n/ Len=0/ Len=1.2 L=2.0n C=0.5p R=0.05/\n"
    "[Model Data]\n[End Model Data]\n[End Package Model]\n[End]\n"
)


def test_multi_section_pin_numbers_in_the_specs_layout_are_unsupported_not_fatal():
    f = parse_ibis_text(SECTIONS, "s.pkg")
    pm = f.package_models["P"]
    assert pm.pin_numbers == ["A1", "A2"]
    assert pm.unsupported and "Number Of Sections" in pm.unsupported[0]
    assert pm.inductance_h is None and not [d for d in f.diagnostics if d.severity == "error"]
    # a models file with such a package still lists its models
    both = full().replace("[End]\n", "") + SECTIONS.split("\n", 3)[3]
    g = parse_ibis_text(both, "demo.ibs", on_error="collect")
    assert "buf_a" in g.models and g.package_models["P"].unsupported


def test_package_models_are_indexed_lazily_and_errors_are_collected():
    bad = pkg_text(BANDED_R, SPARSE_L, FULL_C).replace("[Row] B1\n2p -0.2p 0\n", "[Row] B1\n2p\n")
    idx = index_ibis_text(bad, "d.pkg")  # listing does not read the matrices
    assert list(idx.packages) == ["PKG1"]
    with pytest.raises(IbisParseError) as e:
        idx.parse_package_model("PKG1")
    assert e.value.code == "ibis_bad_matrix_row"
    pm = idx.parse_package_model("PKG1", on_error="collect")
    assert pm.unsupported and pm.diagnostics[0].severity == "error"
    f = parse_ibis_text(bad, "d.pkg", on_error="collect")
    assert f.package_models["PKG1"].unsupported


def test_file_wide_budgets(monkeypatch):
    two = (
        pkg_text(BANDED_R, SPARSE_L, FULL_C).replace("[End]\n", "")
        + PKG_HEAD.split("\n", 4)[4].replace("PKG1", "PKG2")
        + "[Model Data]\n"
        + BANDED_R
        + SPARSE_L
        + FULL_C
        + "[End Model Data]\n[End Package Model]\n[End]\n"
    )
    parse_ibis_text(two, "d.pkg")
    monkeypatch.setattr(ibis_parser, "MAX_FILE_MATRIX_ENTRIES", 30)
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(two, "d.pkg")
    assert e.value.code == "ibis_matrix_too_large"
    monkeypatch.setattr(ibis_parser, "MAX_FILE_MATRIX_ENTRIES", 10**6)
    monkeypatch.setattr(ibis_parser, "MAX_FILE_ROWS", 3)
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(two, "d.pkg")
    assert e.value.code == "ibis_too_many_rows"


def _two_packages() -> str:
    return (
        pkg_text(BANDED_R, SPARSE_L, FULL_C).replace("[End]\n", "")
        + PKG_HEAD.split("\n", 4)[4].replace("PKG1", "PKG2")
        + "[Model Data]\n"
        + BANDED_R
        + SPARSE_L
        + FULL_C
        + "[End Model Data]\n[End Package Model]\n[End]\n"
    )


def test_file_wide_matrix_budget_holds_for_package_models_parsed_one_by_one(monkeypatch):
    """Task 3.1 leftover (0.4a re-review minor): the file-wide matrix-entry budget also holds when the
    package models are parsed one at a time (``parse_package_model``), not only through ``parse_all``;
    parsing one package model again replaces its own count (it is not added twice)."""
    text = _two_packages()
    one = index_ibis_text(text, "d.pkg").parse_package_model("PKG1")
    n_one = sum(len(m.entries) for m in (one.resistance_ohm, one.inductance_h, one.capacitance_f))
    monkeypatch.setattr(ibis_parser, "MAX_FILE_MATRIX_ENTRIES", n_one)
    idx = index_ibis_text(text, "d.pkg")
    for _ in range(3):  # the same package again and again: its count is replaced, never summed
        idx.parse_package_model("PKG1")
    with pytest.raises(IbisParseError) as e:
        idx.parse_package_model("PKG2")
    assert e.value.code == "ibis_matrix_too_large"
    pm = idx.parse_package_model("PKG2", on_error="collect")
    assert pm.unsupported and "ibis_matrix_too_large" in pm.unsupported[0]
    idx.parse_package_model("PKG1")  # the failed one holds nothing
    monkeypatch.setattr(ibis_parser, "MAX_FILE_MATRIX_ENTRIES", 2 * n_one)
    idx.parse_package_model("PKG2")
    f = idx.parse_all()  # parse_all after single parses: each package counted once
    assert set(f.package_models) == {"PKG1", "PKG2"}
    f = idx.parse_all()
    assert not any(pm.unsupported for pm in f.package_models.values())


def test_every_missing_matrix_is_reported_and_fixture_names_are_spelled_as_the_spec():
    """Task 3.1 leftovers (0.4a re-review minors): a package model without its inductance AND its
    capacitance matrix names both in one error (not only the first); a waveform without R_fixture or
    V_fixture names it as IBIS 8.0 section 6.1 spells it (no stray "_O" from the field name)."""
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(BANDED_R, "", ""), "d.pkg")
    assert e.value.code == "ibis_missing_matrix"
    assert e.value.message == (
        "[Inductance Matrix] and [Capacitance Matrix] are required (spec 7.3) and missing"
    )
    nor = MODEL.replace("R_fixture = 50\nV_fixture = 3.3\n|time", "V_fixture = 3.3\n|time")
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(nor), "demo.ibs")
    assert e.value.message == "R_fixture is required (spec 6.1) and missing"
    neither = MODEL.replace("R_fixture = 50\nV_fixture = 3.3\n|time", "|time")
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(full(neither), "demo.ibs")
    assert e.value.message == "R_fixture and V_fixture are required (spec 6.1) and missing"


def test_package_model_keyword_names_the_package_without_an_unsupported_diagnostic():
    text = full().replace("[Pin]  signal_name", "[Package Model] PKG1\n[Pin]  signal_name", 1)
    f = parse_ibis_text(text, "demo.ibs")
    assert f.components[0].package_model_name == "PKG1"
    assert f.components[0].package is not None and f.components[0].pins  # the other two levels stay
    assert not [d for d in f.diagnostics if d.keyword == "package model"]


def test_line_endings_comment_char_in_type_and_api_hygiene():
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text("[IBIS Ver] 4.2\r[File Name] a.ibs\r", "a.ibs")
    assert e.value.code == "ibis_bad_line_ending"
    text = (
        "[IBIS Ver] 4.2\n[File Name] a.ibs\n[File Rev] 1\n[Comment Char] #_char\n"
        "[Component] C\n[Manufacturer] M\n"
        "[Pin] signal_name model_name\n1 s m\n[Model] m\nModel_type Series#c\nC_comp 1p NA NA\n[End]\n"
    )
    idx = index_ibis_text(text, "a.ibs")
    assert idx.models["m"].unsupported_reasons and idx.parse_model("m").unsupported
    f = parse_ibis_text(full(), "demo.ibs")
    g = index_ibis_text(full(), "demo.ibs")
    n1 = len(g.parse_all().diagnostics)
    assert len(g.parse_all().diagnostics) == n1 and f.diagnostics is not None
    with pytest.raises(ValueError):
        parse_ibis_text(full(), "demo.ibs", on_error="colect")
    with pytest.raises(IbisParseError):
        parse_number("٣", file="t", line=1)


def test_sparse_twins_and_duplicates_and_banded_edge_rules():
    twin = SPARSE_L.replace("[Row] B1\nB1 2nH\n", "[Row] B1\nA1 5n\nB1 2nH\n")
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(BANDED_R, twin, FULL_C), "d.pkg")
    assert e.value.code == "ibis_duplicate_matrix_entry"
    same = SPARSE_L.replace("[Row] B1\nB1 2nH\n", "[Row] B1\nA1 0.1n\nB1 2nH\n")
    m = parse_ibis_text(pkg_text(BANDED_R, same, FULL_C), "d.pkg").package_models["PKG1"].inductance_h
    assert m.value("A1", "B1") == m.value("B1", "A1") == pytest.approx(0.1e-9, rel=EXACT,
                                                                       abs=0.0) and m.unit == "H"
    wide = (
        "[Resistance Matrix] Banded_matrix\n[Bandwidth] 2\n[Row] A1\n1 .1 .1\n[Row] B1\n1 .1 .1\n"
        "[Row] C1\n1 .1 .1\n[Row] D1\n1 .1 .1\n"
    )
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(pkg_text(wide, SPARSE_L, FULL_C), "d.pkg")
    assert e.value.code == "ibis_bad_bandwidth"
    pins = [f"P{i}" for i in range(1, 7)]
    head = PKG_HEAD.split("[Pin Numbers]")[0].replace("[Number of Pins] 4", "[Number of Pins] 6")
    rows = "".join(
        f"[Row] {p}\n" + ("1 .1 .1\n" if i < 4 else ("1 .1 .1\n" if i == 4 else "1\n"))
        for i, p in enumerate(pins)
    )
    mixed = (
        head
        + "[Pin Numbers]\n"
        + "\n".join(pins)
        + "\n[Model Data]\n[Resistance Matrix] Banded_matrix\n[Bandwidth] 2\n"
        + rows
    )
    diag = "".join(f"[Row] {p}\n{p} 1n\n" for p in pins)
    tail = (
        "[Inductance Matrix] Sparse_matrix\n"
        + diag
        + "[Capacitance Matrix] Sparse_matrix\n"
        + diag.replace("1n", "1p")
    )
    with pytest.raises(IbisParseError) as e:
        parse_ibis_text(mixed + tail + "[End Model Data]\n[End Package Model]\n[End]\n", "d.pkg")
    assert e.value.code == "ibis_bad_matrix_row" and "mix" in e.value.message
