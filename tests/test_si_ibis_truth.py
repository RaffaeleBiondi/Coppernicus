"""Checks of the synthetic IBIS truth model and of the files generated from it (task 0.R2).

The files ``tests/data/ibis/synthetic_io33.ibs`` and ``.pkg`` are read back here with a tiny reader of
this test's own (independent of the truth module's writer and of Coppernicus's parser) and checked
against: the IBIS 5.1 syntax rules the files claim ([IBIS Ver] 5.1; IBIS 5.1 Section 3 "General syntax
rules", Sections 4-7 keyword usage rules, Section 9 "Notes on data derivation method"; the same rules in
IBIS 8.0 Sections 3.2, 4-7 and 9), and against the truth (``si_refs.ibis_truth``): DC end points,
waveforms re-integrated with a different SciPy method, the [Ramp] 20-80 % rates, and the Ku/Kd that a
per-time-point 2x2 solve recovers from the printed tables and waveforms.
"""

from __future__ import annotations

import re

import numpy as np
import pytest
from si_refs import ibis_truth as it

IBS = it.DATA_DIR / it.IBS_FILE_NAME
PKG = it.DATA_DIR / it.PKG_FILE_NAME
DRV = it.MODEL_WAVEFORMS
RAMP_ONLY = it.MODEL_RAMP_ONLY
COLUMN = {"typ": 1, "min": 2, "max": 3}

# --- a tiny reader of this test's own -----------------------------------------------------------------

_SCALE = {"T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12,
          "f": 1e-15}
_NUM = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)([A-Za-z]*)$")


def num(text: str) -> float:
    """An IBIS number: the parser looks at one letter after the digits (IBIS 5.1 Section 3 rule 8)."""
    m = _NUM.match(text)
    assert m, f"not an IBIS number: {text!r}"
    return float(m.group(1)) * _SCALE.get(m.group(2)[:1], 1.0)


def read_blocks(path):
    """Keyword blocks ``[keyword, argument, rows, line]``; rows are the whitespace-split data lines
    under the keyword, comments removed with the comment character in force on that line."""
    comment = "|"
    blocks = []
    for lineno, raw in enumerate(path.read_text(encoding="ascii").split("\n"), 1):
        if raw.startswith("[Comment Char]"):
            arg = raw[len("[Comment Char]"):].split()[0]
            assert re.fullmatch(r"[!\"#$%&'()*,:;<>?@\\^`{|}~]_char", arg), arg
            blocks.append(["comment char", arg, [], lineno])
            comment = arg[0]
            continue
        line = raw.split(comment, 1)[0].rstrip()
        if not line.strip():
            continue
        if line.startswith("["):
            close = line.index("]")
            blocks.append([line[1:close].replace("_", " ").lower(), line[close + 1:].strip(), [], lineno])
        else:
            blocks[-1][2].append(line.split())
    return blocks


@pytest.fixture(scope="module")
def ibs():
    return read_blocks(IBS)


@pytest.fixture(scope="module")
def pkg():
    return read_blocks(PKG)


def models(blocks):
    """{model name: [blocks of that model]} (from its [Model] to the next [Model] or [End])."""
    out, current = {}, None
    for block in blocks:
        if block[0] == "model":
            current = out.setdefault(block[1], [])
        elif block[0] in ("end", "component"):
            current = None
        if current is not None and block[0] != "comment char":
            current.append(block)
    return out


def one(blocks, keyword):
    found = [b for b in blocks if b[0] == keyword]
    assert len(found) == 1, (keyword, len(found))
    return found[0]


def subparams(rows):
    """``name = value`` rows and ``name value`` rows of a block, as {name: [values]}."""
    return {r[0]: [t for t in r[1:] if t != "="] for r in rows}


def table(block):
    """An I-V or V-T table: rows of four numbers (``NA`` gives nan)."""
    rows = [r for r in block[2] if "=" not in r]
    for r in rows:
        assert len(r) == 4, r
    return np.array([[np.nan if t == "NA" else num(t) for t in r] for r in rows])


def waveforms(model_blocks):
    out = []
    for b in model_blocks:
        if b[0] in ("rising waveform", "falling waveform"):
            fixture = {r[0]: num(r[2]) for r in b[2] if len(r) == 3 and r[1] == "="}
            out.append((b[0].split()[0], fixture, table(b)))
    return out


def corner_vfix(fixture, corner):
    return fixture.get({"typ": "V_fixture", "min": "V_fixture_min", "max": "V_fixture_max"}[corner],
                       fixture["V_fixture"])


# --- regeneration -------------------------------------------------------------------------------------

def test_files_regenerate_byte_identical():
    assert IBS.read_bytes() == it.render_ibs().encode("ascii")
    assert PKG.read_bytes() == it.render_pkg().encode("ascii")


# --- IBIS 5.1 syntax rules ------------------------------------------------------------------------------

@pytest.mark.parametrize("path", [IBS, PKG], ids=["ibs", "pkg"])
def test_line_rules_of_section_3(path):
    data = path.read_bytes()
    assert all(0x20 <= b <= 0x7E or b == 0x0A for b in data)        # ASCII, no tab, no CR (rule 14, 10)
    lines = data.decode("ascii").split("\n")
    assert lines[-1] == "" and lines[-2].startswith("[End]")        # LF-terminated, [End] last
    assert all(len(line) <= 120 for line in lines)                  # rule 4 (5.1: 120 characters)
    assert lines[0].split() == ["[IBIS", "Ver]", "5.1"]             # [IBIS Ver] first (Section 4)
    for line in lines:
        if line.startswith("["):                                    # rule 6: keyword in column 1
            name = line[1:line.index("]")]
            assert name == name.strip() and "  " not in name, line
    name = path.name                                                # rule 3 (5.1) and [File Name]
    assert re.fullmatch(r"[a-z0-9_^$~!#%&\-{})(@`]{1,40}\.(ibs|pkg)", name)
    assert f"[File Name]      {name}" in lines


def test_header_component_and_pins(ibs):
    assert one(ibs, "file rev")[1] == "1.0"
    assert len(one(ibs, "date")[1]) <= 40
    component = one(ibs, "component")[1]
    assert component == it.COMPONENT_NAME and len(component) <= 40
    assert one(ibs, "manufacturer")[1] == it.MANUFACTURER and len(it.MANUFACTURER) <= 40
    assert one(ibs, "package model")[1] == it.PACKAGE_MODEL_NAME
    pins = one(ibs, "pin")
    assert pins[1].split() == ["signal_name", "model_name", "R_pin", "L_pin", "C_pin"]
    widths = {len(r) for r in pins[2]}
    assert widths == {3, 6}                                         # rows with and without R/L/C
    names = set(models(ibs))
    for row, truth in zip(pins[2], it.PINS, strict=True):
        assert len(row[0]) <= 5 and len(row[1]) <= 40 and len(row[2]) <= 40
        assert row[2] in names | {"POWER", "GND", "NC"}
        assert all(len(t) <= 9 for t in row[3:])
        assert (row[0], row[1], row[2]) == (truth.pin, truth.signal_name, truth.model_name)
        assert (len(row) == 6) == truth.six_columns
        got = [None if t == "NA" else num(t) for t in row[3:]] if len(row) == 6 else [None] * 3
        for value, want in zip(got, (truth.r_pin_ohm, truth.l_pin_h, truth.c_pin_f), strict=True):
            assert value == want if want is None else value == pytest.approx(want, rel=1e-9, abs=0.0)
    assert any("NA" in r for r in pins[2])
    package = {r[0]: [num(t) for t in r[1:]] for r in one(ibs, "package")[2]}
    for key, values in it.PACKAGE_RLC.items():
        assert package[it.PACKAGE_KEYWORD[key]] == pytest.approx([values[c] for c in it.CORNERS], rel=1e-9,
                                                                 abs=0.0)
        assert values["min"] <= values["typ"] <= values["max"]      # Section 9: by magnitude


def test_models_present_and_keyword_order(ibs):
    found = models(ibs)
    assert set(found) == {DRV, RAMP_ONLY}
    for name, blocks in found.items():
        assert len(name) <= 40
        sub = subparams(blocks[0][2])
        assert sub["Model_type"] == [it.MODELS[name].model_type]
        assert "C_comp" in sub and not any(k.startswith("C_comp_") for k in sub)
        for keyword in ("temperature range", "voltage range", "pulldown", "pullup", "gnd clamp",
                        "power clamp", "ramp"):
            one(blocks, keyword)
    drv = found[DRV]
    assert drv[1][0] == "model spec"                                # right after the [Model] subparameters
    spec = subparams(drv[1][2])
    assert num(spec["Vinh"][0]) == 2.0 and num(spec["Vinl"][0]) == 0.8
    assert "NA" in spec["Vinh"] and "NA" in spec["S_overshoot_low"]
    sub = subparams(drv[0][2])
    assert num(sub["Vinl"][0]) == 0.8 and num(sub["Vinh"][0]) == 2.0   # I/O needs Vinl/Vinh in [Model]
    assert num(sub["Rref"][0]) == 1000.0                            # the 'k' suffix
    assert "model spec" not in [b[0] for b in found[RAMP_ONLY]]


def test_comment_char_switch():
    text = IBS.read_text(encoding="ascii")
    head, sep, tail = text.partition("[Comment Char]   !_char\n")
    assert sep and "|" not in tail and "!" not in head              # after the switch '|' would be data
    assert f"[Model]          {RAMP_ONLY}" in tail and f"[Model]          {DRV}" in head
    assert re.search(r"^!", tail, re.M)                             # the new character is in use


def test_unit_suffixes_and_na_present():
    text = IBS.read_text(encoding="ascii") + PKG.read_text(encoding="ascii")
    for suffix in ("m", "u", "n", "p", "k"):
        assert re.search(rf"\d{suffix}", text), suffix
    assert " NA" in text


# --- corners (IBIS Section 9) ---------------------------------------------------------------------------

def test_corner_columns_follow_section_9(ibs):
    for name, blocks in models(ibs).items():
        truth = it.MODELS[name]
        vr = [num(t) for t in one(blocks, "voltage range")[1].split()]
        assert vr == pytest.approx([it.VCC_V[c] for c in it.CORNERS], rel=1e-9, abs=0.0)
        assert vr[1] < vr[0] < vr[2]                                # smallest magnitude in min
        tr = [num(t) for t in one(blocks, "temperature range")[1].split()]
        assert tr[1] > tr[0] > tr[2]                                # CMOS: min column is the hottest
        c_comp = [num(t) for t in subparams(blocks[0][2])["C_comp"]]
        assert c_comp == pytest.approx(list(truth.c_comp_columns_f), rel=1e-9, abs=0.0)
        assert c_comp[1] < c_comp[0] < c_comp[2]                    # by magnitude (Section 9)
        # conservative pairing (Section 9): large C_comp with slow/weak, small with fast/strong
        assert [truth.c_comp_f(c) for c in it.CORNERS] == pytest.approx(
            [c_comp[0], c_comp[2], c_comp[1]], rel=1e-9, abs=0.0)
        for kind, sign in (("pulldown", 1.0), ("pullup", -1.0)):
            t = table(one(blocks, kind))
            at_vcc = t[np.argmin(abs(t[:, 0] - 3.3))]
            assert sign * at_vcc[2] < sign * at_vcc[1] < sign * at_vcc[3]   # weak < typ < strong
        ramp = {r[0]: [num(a) / num(b) for a, b in (x.split("/") for x in r[1:4])]
                for r in one(blocks, "ramp")[2] if r[0].startswith("dV/dt")}
        for rates in ramp.values():
            assert rates[1] < rates[0] < rates[2]                   # slow < typ < fast


# --- I-V tables -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["pulldown", "pullup", "gnd clamp", "power clamp"])
def test_iv_tables(ibs, kind):
    vmax = max(it.VCC_V.values())
    for name, blocks in models(ibs).items():
        t = table(one(blocks, kind))
        assert 2 <= len(t) <= 100 and not np.isnan(t).any()
        assert np.all(np.diff(t[:, 0]) > 0)
        low, high = (-vmax, 2 * vmax) if kind in ("pulldown", "pullup") else (-vmax, vmax)
        assert t[0, 0] <= low and t[-1, 0] >= high                  # Section 9 voltage ranges
        sign = -1.0 if kind in ("pullup", "power clamp") else 1.0   # Vcc-relative tables fall
        for c in it.CORNERS:
            i = t[:, COLUMN[c]]
            assert np.all(sign * np.diff(i) >= 0), (name, kind, c)  # monotonic (Section 6 criteria)
            ref = it.MODELS[name].iv_table(kind, c)
            assert np.array_equal(t[:, 0], ref[0]) and np.allclose(i, ref[1], rtol=1e-9, atol=0)
            closed = it.MODELS[name].iv_current_a(kind, t[:, 0], c)
            assert np.allclose(i, closed, rtol=6e-6, atol=1e-18)    # 6 significant digits
            j = np.argmin(abs(t[:, 0]))
            assert i[j] == 0.0                                      # no current at 0 V across


def test_iv_tables_signs(ibs):
    vcc = it.VCC_V["typ"]
    m = it.MODELS[DRV]
    assert m.iv_current_a("pulldown", vcc, "typ") > 0               # sinks into the pin
    assert m.iv_current_a("pullup", vcc, "typ") < 0                 # sources out of the pin
    assert m.iv_current_a("gnd clamp", -1.0, "typ") < 0             # pad below GND: out of the pin
    assert m.iv_current_a("power clamp", -1.0, "typ") > 0           # pad above Vcc: into the pin


def test_table_interpolation_error_against_closed_forms():
    """The tables are samples of the closed forms: linear interpolation between rows stays within
    1e-3 of full scale for the drivers and within 1 uA for the clamps over the pad range the
    waveforms and ramp loads visit (-0.1 V .. the larger of the corner's Vcc and the 3.3 V fixture,
    plus 0.1 V)."""
    for m in it.MODELS.values():
        for c in it.CORNERS:
            vcc = it.VCC_V[c]
            v_pad = np.linspace(-0.1, max(vcc, 3.3) + 0.1, 3801)
            for kind, v_table in (("pulldown", v_pad), ("pullup", vcc - v_pad),
                                  ("gnd clamp", v_pad), ("power clamp", vcc - v_pad)):
                grid, values = m.iv_table(kind, c)
                err = np.abs(np.interp(v_table, grid, values) - m.iv_current_a(kind, v_table, c))
                if "clamp" in kind:
                    assert err.max() < 1e-6, (m.name, kind, c, err.max())
                else:
                    assert err.max() < 1e-3 * np.abs(values).max(), (m.name, kind, c, err.max())


# --- Ku/Kd truth ----------------------------------------------------------------------------------------

def test_switching_functions():
    t = it.WAVEFORM_TIMES_S
    for m in it.MODELS.values():
        for c in it.CORNERS:
            for edge in it.EDGES:
                ku, kd = m.ku(t, edge, c), m.kd(t, edge, c)
                assert np.all((ku >= 0) & (ku <= 1) & (kd >= 0) & (kd <= 1))
                first, last = (0.0, 1.0) if edge == "rising" else (1.0, 0.0)
                assert (ku[0], kd[0], ku[-1], kd[-1]) == (first, last, last, first)
                assert np.abs(ku + kd - 1.0).max() > 0.2            # Kd is not 1 - Ku
                if m.has_waveforms:                                 # settles before the last row
                    assert m.switching_end_s(edge, c) < t[-1] - 1.0e-9
                sign = 1 if edge == "rising" else -1
                assert np.all(sign * np.diff(ku) >= 0) and np.all(-sign * np.diff(kd) >= 0)


# --- waveforms ------------------------------------------------------------------------------------------

def test_waveform_tables(ibs):
    found = models(ibs)
    assert waveforms(found[RAMP_ONLY]) == []
    wfs = waveforms(found[DRV])
    assert [(e, f["V_fixture"]) for e, f, _ in wfs] == [(fx.edge, fx.v_fixture_v)
                                                         for fx in it.WAVEFORM_FIXTURES]
    with_minmax = [("V_fixture_min" in f) for _, f, _ in wfs]
    assert with_minmax.count(True) == 1                             # on one waveform of the VCC pair
    m = it.MODELS[DRV]
    for (edge, fixture, t), fx in zip(wfs, it.WAVEFORM_FIXTURES, strict=True):
        assert fixture["R_fixture"] == 50.0
        assert fixture.get("C_fixture", 0.0) == 0.0 and fixture.get("L_fixture", 0.0) == 0.0
        assert 2 <= len(t) <= 1000 and not np.isnan(t).any()
        assert np.all(np.diff(t[:, 0]) > 0)
        assert np.allclose(t[:, 0], it.WAVEFORM_TIMES_S, rtol=1e-9, atol=1e-21)
        for c in it.CORNERS:
            vfix = corner_vfix(fixture, c)
            assert vfix == fx.v_fixture_for(c)
            v0 = m.dc_pad_voltage_v(*((0.0, 1.0) if edge == "rising" else (1.0, 0.0)), 50.0, vfix, c)
            v1 = m.dc_pad_voltage_v(*((1.0, 0.0) if edge == "rising" else (0.0, 1.0)), 50.0, vfix, c)
            col = t[:, COLUMN[c]]
            assert abs(col[0] - v0) <= 5.1e-7 and abs(col[-1] - v1) <= 5.1e-7
            assert abs(col[-1] - v0) > 1.0                          # a full edge


def test_waveforms_against_an_independent_integration(ibs):
    """Radau (implicit; step capped at 1 ps) against the generator's DOP853 (unrounded: 1e-9 V) and
    against the printed columns (rounding to 1e-6 V adds at most 5e-7 V)."""
    wfs = waveforms(models(ibs)[DRV])
    m = it.MODELS[DRV]
    for k, (edge, fixture, t) in enumerate(wfs):
        for c in it.CORNERS:
            v = m.pad_voltage_v(it.WAVEFORM_TIMES_S, edge, c, 50.0, corner_vfix(fixture, c),
                                method="Radau", max_step_s=1e-12)
            assert np.abs(v - it.waveform_v(k, c)).max() < 1.0e-9, (edge, fixture, c)
            assert np.abs(v - t[:, COLUMN[c]]).max() < 5.1e-7, (edge, fixture, c)


# --- [Ramp] ---------------------------------------------------------------------------------------------

def _ramps(blocks):
    rows = one(blocks, "ramp")[2]
    rates = {r[0]: [x.split("/") for x in r[1:4]] for r in rows if r[0].startswith("dV/dt")}
    r_load = [num(r[2]) for r in rows if r[0] == "R_load"]
    return rates, r_load


def test_ramp_rows_match_the_truth(ibs):
    for name, blocks in models(ibs).items():
        rates, r_load = _ramps(blocks)
        assert r_load == ([] if name == DRV else [50.0])            # default 50 ohm, then written
        for key, edge in (("dV/dt_r", "rising"), ("dV/dt_f", "falling")):
            for c in it.CORNERS:
                a, b = rates[key][COLUMN[c] - 1]
                assert re.fullmatch(r"\d+\.\d+", a) and re.fullmatch(r"\d+(\.\d+)?[a-z]", b)
                truth = it.MODELS[name].ramp(edge, c)
                assert truth.r_load_ohm == 50.0
                assert truth.v_load_v == (0.0 if edge == "rising" else it.VCC_V[c])  # Section 9 3)b
                assert num(a) == pytest.approx(truth.dv_v, abs=5e-7)
                assert num(a) == pytest.approx(0.6 * abs(truth.v_final_v - truth.v_initial_v), abs=5e-7)
                assert num(b) == pytest.approx(truth.dt_s, rel=1e-5, abs=0.0)


def test_ramp_from_the_waveform_rows(ibs):
    """The rising waveform into 50 ohm to GND and the falling one into 50 ohm to the corner's VCC are
    the [Ramp] test loads: their printed rows give the same 20-80 % time (linear interpolation)."""
    m = it.MODELS[DRV]
    wfs = waveforms(models(ibs)[DRV])
    for edge, want_min in (("rising", False), ("falling", True)):
        _, fixture, t = next(w for w in wfs if w[0] == edge and ("V_fixture_min" in w[1]) == want_min
                             and (w[1]["V_fixture"] == 0.0) == (edge == "rising"))
        for c in it.CORNERS:
            v = t[:, COLUMN[c]]
            lo, hi = v[0] + 0.2 * (v[-1] - v[0]), v[0] + 0.8 * (v[-1] - v[0])
            s = np.sign(v[-1] - v[0])
            t20 = np.interp(s * lo, s * v, t[:, 0])
            t80 = np.interp(s * hi, s * v, t[:, 0])
            truth = m.ramp(edge, c)
            assert t80 - t20 == pytest.approx(truth.dt_s, rel=2e-3, abs=0.0), (edge, c)


# --- the files support the Ku/Kd extraction (0.4b gate b) -------------------------------------------------

def _recover(blocks, edge, corner, c_comp_f):
    """Per-time-point 2x2 KCL solve from the printed tables and the two waveforms of one edge
    (linear table interpolation, central differences); returns times, Ku, Kd."""
    vcc = it.VCC_V[corner]
    col = COLUMN[corner]
    tab = {k: table(one(blocks, k)) for k in ("pulldown", "pullup", "gnd clamp", "power clamp")}

    def iv(kind, v):
        return np.interp(v, tab[kind][:, 0], tab[kind][:, col])

    pair = [w for w in waveforms(blocks) if w[0] == edge]
    assert len(pair) == 2
    t = pair[0][2][:, 0]
    a = np.empty((len(t), 2, 2))
    rhs = np.empty((len(t), 2))
    for k, (_, fixture, w) in enumerate(pair):
        v = w[:, col]
        dvdt = np.gradient(v, t)
        a[:, k, 0] = iv("pullup", vcc - v)
        a[:, k, 1] = iv("pulldown", v)
        rhs[:, k] = ((corner_vfix(fixture, corner) - v) / fixture["R_fixture"] - c_comp_f * dvdt
                     - iv("gnd clamp", v) - iv("power clamp", vcc - v))
    kukd = np.linalg.solve(a, rhs[..., None])[..., 0]
    return t, kukd[:, 0], kukd[:, 1]


@pytest.mark.parametrize("corner", it.CORNERS)
@pytest.mark.parametrize("edge", it.EDGES)
def test_ku_kd_recoverable_from_the_files(ibs, edge, corner):
    blocks = models(ibs)[DRV]
    m = it.MODELS[DRV]
    t, ku, kd = _recover(blocks, edge, corner, m.c_comp_f(corner))
    err = max(np.abs(ku - m.ku(t, edge, corner)).max(), np.abs(kd - m.kd(t, edge, corner)).max())
    assert err < 0.005, err                                         # 0.4b's gate is 2 % of full scale


@pytest.mark.parametrize("corner", ["min", "max"])
def test_c_comp_pairing_is_detectable(ibs, corner):
    """Pairing the C_comp column of the same name with the corner (min column with the slow corner)
    instead of Section 9's conservative pairing gives Ku/Kd off by more than 0.4b's 2 % gate."""
    blocks = models(ibs)[DRV]
    m = it.MODELS[DRV]
    wrong = m.c_comp_columns_f[COLUMN[corner] - 1]
    assert wrong != m.c_comp_f(corner)
    worst = 0.0
    for edge in it.EDGES:
        t, ku, kd = _recover(blocks, edge, corner, wrong)
        worst = max(worst, np.abs(ku - m.ku(t, edge, corner)).max(), np.abs(kd - m.kd(t, edge, corner)).max())
    assert worst > 0.03, worst


# --- .pkg -----------------------------------------------------------------------------------------------

def _matrix(block_rows, kind, order, bandwidth=None):
    n = len(order)
    index = {p: i for i, p in enumerate(order)}
    out = np.zeros((n, n))
    rows_seen = []
    for pin, rows in block_rows:
        i = index[pin]
        rows_seen.append(pin)
        if kind == "banded_matrix":
            values = [num(t) for r in rows for t in r]
            assert len(values) == min(bandwidth + 1, n - i)         # the variant without circle-back
            for k, value in enumerate(values):
                out[i, i + k] = out[i + k, i] = value
        else:
            for name, value in rows:
                j = index[name]
                assert j >= i                                       # upper half only
                out[i, j] = out[j, i] = num(value)
    assert rows_seen == list(order)                                 # every row, in [Pin Numbers] order
    return out


def test_pkg_file(pkg, ibs):
    kws = [b[0] for b in pkg]
    assert "component" not in kws and "model" not in kws
    assert one(pkg, "file name")[1] == it.PKG_FILE_NAME
    assert one(pkg, "define package model")[1] == it.PACKAGE_MODEL_NAME
    assert one(pkg, "manufacturer")[1] == it.MANUFACTURER
    assert len(one(pkg, "description")[1]) < 60
    for k in ("oem", "model data", "end model data", "end package model", "end"):
        one(pkg, k)
    n = int(one(pkg, "number of pins")[1])
    order = [r[0] for r in one(pkg, "pin numbers")[2]]
    assert all(len(r) == 1 and len(r[0]) <= 5 for r in one(pkg, "pin numbers")[2])
    assert n == len(order) == len(set(order))
    assert order == [r[0] for r in one(ibs, "pin")[2]] == list(it.PKG_PIN_ORDER)
    # matrices: [Resistance Matrix] Banded_matrix + [Bandwidth], then two Sparse_matrix
    start = kws.index("model data")
    stop = kws.index("end model data")
    section, kind, bandwidth, matrices = None, None, None, {}
    for b in pkg[start + 1:stop]:
        if b[0].endswith("matrix"):
            section, kind = b[0], b[1].lower()
            matrices[section] = (kind, [])
        elif b[0] == "bandwidth":
            assert section == "resistance matrix" and not matrices[section][1]
            bandwidth = int(b[1])
        elif b[0] == "row":
            matrices[section][1].append((b[1], b[2]))
    assert [(k, v[0]) for k, v in matrices.items()] == [
        ("resistance matrix", "banded_matrix"), ("inductance matrix", "sparse_matrix"),
        ("capacitance matrix", "sparse_matrix")]
    assert bandwidth == it.PKG_R_BANDWIDTH and 0 < bandwidth < n
    truth = it.pkg_matrices()
    for section, key in (("resistance matrix", "r_ohm"), ("inductance matrix", "l_h"),
                         ("capacitance matrix", "c_f")):
        kind, rows = matrices[section]
        got = _matrix(rows, kind, order, bandwidth)
        assert np.allclose(got, truth[key], rtol=1e-9, atol=0)
        assert np.all(np.linalg.eigvalsh(got) > 0)                  # passive
    c = truth["c_f"]
    off = c[~np.eye(n, dtype=bool)]
    assert np.all(off <= 0) and np.any(off < 0)                     # Maxwell capacitance matrix
    assert np.all(np.diag(c) > -off.reshape(n, n - 1).sum(axis=1))
    r = truth["r_ohm"]
    assert np.all(np.abs(np.subtract.outer(range(n), range(n)))[r != 0] <= bandwidth)
