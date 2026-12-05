"""Task 3.2 gates: IBIS model assembly of one board pin (``engine/si/ibis/assembly.py``).

Data: the invented ``tests/data/ibis/synthetic_io33.ibs`` / ``.pkg`` (task 0.R2, generated from
``tests/si_refs/ibis_truth.py``; both read-only and allow-listed by sha256). The file has no
[Model Selector], real ball names in [Pin] and no [Model]-only Vinh, so the selector, pseudo-pin and
[Model]-Vinh cases are TEXT VARIANTS of the synthetic file built in memory (``index_ibis_text``):
no new .ibs/.pkg file is written to disk.

Every gate is exact: values read from the file text (or the truth's tables) compared at 1e-9
relative (exact by construction: the assembly copies parsed numbers, nothing is computed), names,
codes, candidates and citations by equality.

Private (``COPPERNICUS_PRIVATE_IBIS``, skips when unset): every pin of the user's files assembles
without an exception; only integer counts and our own issue codes are printed.
"""

from __future__ import annotations

import collections
import os
import time
from pathlib import Path

import pytest
from si_refs import ibis_truth as it

from coppernicus.engine.si.ibis import index_ibis_file, index_ibis_text
from coppernicus.engine.si.ibis.assembly import (
    AssemblyCache,
    Citation,
    assemble_pin,
)
from coppernicus.engine.si.ibis.driver import driver_model

IBS = it.DATA_DIR / it.IBS_FILE_NAME
PKG = it.DATA_DIR / it.PKG_FILE_NAME
FILE = it.IBS_FILE_NAME
COMP = it.COMPONENT_NAME
DRV12, DRV8 = it.MODEL_WAVEFORMS, it.MODEL_RAMP_ONLY
PKG_MODEL = it.PACKAGE_MODEL_NAME
REL = 1e-9          # exact by construction: parsed numbers copied, nothing computed
BALLS = frozenset(it.PKG_PIN_ORDER)
TEXT = IBS.read_text()

PIN_BLOCK_START = "[Pin]  signal_name  model_name"
PIN_BLOCK_END = f"[Package Model]  {PKG_MODEL}\n"
SELECTOR = "SYN_IO33_SEL"
SELECTOR_BLOCK = (f"[Model Selector] {SELECTOR}\n{DRV12}   LVCMOS 3.3 V, 12 mA, two waveforms\n"
                  f"{DRV8}    LVCMOS 3.3 V, 8 mA, ramp only\n|\n")
PSEUDO_PINS = ("[Pin]  signal_name      model_name\n"
               f"IO1    LVC33_12MA       {DRV12}\n"
               f"IO2    LVC33_8MA        {DRV8}\n"
               "P1     VCCO             POWER\n"
               "G1     GND              GND\n")
MODEL_SPEC_BLOCK = ("[Model Spec]\n| Subparameter   typ          min          max\n"
                    "Vinh             2.0          NA           NA\n"
                    "Vinl             0.8          NA           NA\n"
                    "S_overshoot_high 3.85         3.685        4.015\n"
                    "S_overshoot_low  -0.55        NA           NA\n")


def variant(old: str, new: str) -> str:
    assert TEXT.count(old) == 1, old
    return TEXT.replace(old, new)


def pseudo_pin_text() -> str:
    """The synthetic file with a pseudo-pin [Pin] (spec A12: one row per buffer, not package balls)
    and no [Package Model] keyword: the package comes from the project's .pkg, as for a vendor file
    whose package file is separate."""
    start, end = TEXT.index(PIN_BLOCK_START), TEXT.index(PIN_BLOCK_END) + len(PIN_BLOCK_END)
    return TEXT[:start] + PSEUDO_PINS + TEXT[end:]


@pytest.fixture(scope="module")
def index():
    return index_ibis_file(IBS)


@pytest.fixture(scope="module")
def pkg_index():
    return index_ibis_file(PKG)


@pytest.fixture(scope="module")
def selector_index():
    text = variant(f"[Model]          {DRV12}\n", SELECTOR_BLOCK + f"[Model]          {DRV12}\n")
    text = text.replace(f"A2     IO_A2        {DRV12}\n", f"A2     IO_A2        {SELECTOR}\n")
    return index_ibis_text(text, FILE)


@pytest.fixture(scope="module")
def pseudo_index():
    return index_ibis_text(pseudo_pin_text(), FILE)


def rlc(p):
    return (p.package.r_ohm, p.package.l_h, p.package.c_f)


def pkg_diag(pin):
    m, k = it.pkg_matrices(), it.PKG_PIN_ORDER.index(pin)
    return (m["r_ohm"][k, k], m["l_h"][k, k], m["c_f"][k, k])


def package_value(column):
    return tuple(it.PACKAGE_RLC[key][column] for key in ("r_pkg_ohm", "l_pkg_h", "c_pkg_f"))


# ------------------------------------------------------------------------------------- mapping

def test_mapping_by_pin_name_with_the_buffer_of_its_row(index, pkg_index, si_row):
    """The board pin number matched to a [Pin] name gives that row: its buffer, its signal name."""
    si_row("3.2-mapping", case="pin name to its [Pin] row and buffer")
    p = assemble_pin(index, COMP, "A1", corner="typ")
    assert p.ok and not p.issues
    assert (p.file, p.component, p.pin, p.corner) == (FILE, COMP, "A1", "typ")
    assert (p.pin_mapping, p.ibis_pin, p.signal_name) == ("pin", "A1", "IO_A1")
    assert (p.model_name, p.model_from) == (DRV12, "[Pin]")
    assert p.model is not None and p.model.name == DRV12
    assert p.buffer is not None and p.buffer.model_name == DRV12 and p.buffer.corner == "typ"
    assert p.can_drive and p.can_receive
    assert p.pin_layout == "unchecked"          # nothing to check the names against
    assert any("not checked" in a for a in p.assumptions)
    # component None or "" = the file's only component
    assert assemble_pin(index, None, "A3", corner="typ").model_name == DRV8
    assert assemble_pin(index, "", "B1", corner="typ").model_name == DRV8
    # the .pkg's [Pin Numbers] (the same balls) confirm the layout
    p = assemble_pin(index, COMP, "A1", corner="typ", package_indexes=[pkg_index])
    assert p.pin_layout == "balls" and p.pin_mapping == "pin"


def test_file_package_differs_from_the_part_warning(index):
    """Spec A12: the footprint's pad set and [Pin] disagreeing (beyond the pins used) is a warning
    naming both sides; the same set is silent."""
    same = assemble_pin(index, COMP, "A1", corner="typ", board_pins=BALLS)
    assert same.pin_layout == "balls" and not [w for w in same.warnings if "differs from your part" in w]
    more = assemble_pin(index, COMP, "A1", corner="typ", board_pins=BALLS | {"D1", ""})
    (w,) = [w for w in more.warnings if "differs from your part" in w]
    assert "1 pad(s) of your footprint are not in [Pin] (D1)" in w and more.pin_mapping == "pin"
    fewer = assemble_pin(index, COMP, "A1", corner="typ", board_pins={"A1", "A2", "A3", "B1"})
    (w,) = [w for w in fewer.warnings if "differs from your part" in w]
    assert "4 [Pin] name(s) are not pads of your footprint (B2, B3, C1, C2)" in w


# ---------------------------------------------------------------------------------- precedence

def test_package_precedence_package_model_then_pin_then_package(index, pkg_index, si_row):
    """IBIS 8.0 section 7.2: [Package Model] (the .pkg's diagonal) > [Pin] R/L/C > [Package]."""
    si_row("3.2-precedence", case="[Package Model], then [Pin], then [Package]")
    a1 = assemble_pin(index, COMP, "A1", corner="typ", package_indexes=[pkg_index])
    assert rlc(a1) == pytest.approx(pkg_diag("A1"), rel=REL, abs=0.0)
    assert a1.package_model == PKG_MODEL and PKG_MODEL in a1.package.source
    assert any("mutual" in w for w in a1.package.warnings) and a1.package_columns == ()
    no_pkg = assemble_pin(index, COMP, "A1", corner="max")         # the .pkg not supplied: [Pin]
    assert rlc(no_pkg) == pytest.approx((0.180, 3.20e-9, 0.55e-12), rel=REL, abs=0.0)
    assert any(PKG_MODEL in w and "not supplied" in w for w in no_pkg.package.warnings)
    a3 = assemble_pin(index, COMP, "A3", corner="max")             # [Pin] L only, R and C from [Package]
    assert rlc(a3) == pytest.approx((0.150, 2.85e-9, 0.40e-12), rel=REL, abs=0.0)
    # no [Pin] values: [Package], by magnitude (the file's max column is the larger)
    for corner, column in (("typ", "typ"), ("min", "max"), ("max", "min")):
        a2 = assemble_pin(index, COMP, "A2", corner=corner)
        assert rlc(a2) == pytest.approx(package_value(column), rel=REL, abs=0.0)


def test_package_corner_pairing_is_by_magnitude(index):
    """Coordinator's ruling (Step D review I, M4): [Package] R/L/C are paired by MAGNITUDE, as C_comp
    (IBIS 8.0 section 9): the slow/weak (min) corner takes the larger of the min/max columns, the
    fast/strong (max) corner the smaller, typ the typ column; the column used is reported per quantity
    and the pairing stated in the package's assumptions. On the synthetic file the max column is the
    larger one."""
    a2 = assemble_pin(index, COMP, "A2", corner="min")
    assert rlc(a2) == pytest.approx((0.250, 3.50e-9, 0.60e-12), rel=REL, abs=0.0)
    assert a2.package_columns == (("R", "max"), ("L", "max"), ("C", "max"))
    assert any("larger of min/max at the min (slow/weak) corner" in a for a in a2.package.assumptions)
    a2 = assemble_pin(index, COMP, "A2", corner="max")
    assert rlc(a2) == pytest.approx((0.150, 2.50e-9, 0.40e-12), rel=REL, abs=0.0)
    assert a2.package_columns == (("R", "min"), ("L", "min"), ("C", "min"))
    assert assemble_pin(index, COMP, "A2", corner="typ").package_columns == (("R", "typ"), ("L", "typ"),
                                                                           ("C", "typ"))
    a3 = assemble_pin(index, COMP, "A3", corner="min")                # [Pin] L: R and C only from [Package]
    assert a3.package_columns == (("R", "max"), ("C", "max"))


def test_package_and_c_comp_take_the_same_direction_on_swapped_columns():
    """Review I M4 (probe P7): L_pkg written typ 3.0, min 3.5, max 2.5 nH (its max column below its min
    column). By magnitude the min corner takes the larger L (3.5 nH, the file's min column), as C_comp
    at that corner takes its largest value (2.40 pF); the max corner the smaller (2.5 nH). A warning
    names the swapped columns. Values read from the file text: exact (1e-9)."""
    text = variant("L_pkg            3.00nH       2.50nH       3.50nH\n",
                   "L_pkg            3.00nH       3.50nH       2.50nH\n")
    idx = index_ibis_text(text, FILE)
    slow = assemble_pin(idx, COMP, "A2", corner="min")
    assert slow.ok and slow.package.l_h == pytest.approx(3.5e-9, rel=REL, abs=0.0)
    assert dict(slow.package_columns)["L"] == "min"
    assert slow.buffer.c_comp.total_f == pytest.approx(2.40e-12, rel=REL, abs=0.0)
    assert any("L_pkg" in w and "below its min column" in w and "magnitude" in w
               for w in slow.package.warnings)
    fast = assemble_pin(idx, COMP, "A2", corner="max")
    assert fast.package.l_h == pytest.approx(2.5e-9, rel=REL,
                                             abs=0.0) and dict(fast.package_columns)["L"] == "max"
    assert fast.buffer.c_comp.total_f == pytest.approx(1.60e-12, rel=REL, abs=0.0)


def test_an_na_package_column_is_reported_as_typ():
    """Review I M3 (probe P6): R_pkg NA in min and max. At the min corner R is the typ value, and the
    column reported for R is typ (not the paired column); the warning names the NA columns and the
    corner, never "NA at the max corner"."""
    text = variant("R_pkg            200.0m       150.0m       250.0m\n",
                   "R_pkg            200.0m       NA           NA\n")
    p = assemble_pin(index_ibis_text(text, FILE), COMP, "A2", corner="min")
    assert p.ok and p.package.r_ohm == pytest.approx(0.200, rel=REL, abs=0.0)
    assert p.package_columns == (("R", "typ"), ("L", "max"), ("C", "max"))
    assert "R_pkg ([Package] typ column)" in p.package.source
    assert any("R_pkg" in w and "NA in its min or max column" in w and "min corner" in w
               for w in p.package.warnings)
    assert not [w for w in p.package.warnings if "at the max corner" in w]


def test_project_package_model_replaces_the_component_one(index, pkg_index, si_row):
    """The project's package model (si.models package) wins over the component's [Package Model], with
    a warning when they differ; the same name gives no warning."""
    si_row("3.2-precedence", case="the project's package model")
    same = assemble_pin(index, COMP, "A1", corner="typ", package_model=PKG_MODEL, package_indexes=[pkg_index])
    assert same.ok and rlc(same) == pytest.approx(pkg_diag("A1"), rel=REL, abs=0.0)
    assert not [w for w in same.warnings if "replaces" in w]
    other_pkg = index_ibis_text(PKG.read_text().replace(PKG_MODEL, "OTHER_PKG8"), PKG.name)
    other = assemble_pin(index, COMP, "A1", corner="typ", package_model="OTHER_PKG8",
                         package_indexes=[other_pkg])
    assert other.ok and other.package_model == "OTHER_PKG8" and rlc(other) == pytest.approx(pkg_diag("A1"),
                                                                                             rel=REL, abs=0.0)
    assert any("OTHER_PKG8" in w and "replaces" in w and PKG_MODEL in w for w in other.warnings)


def test_a_package_model_the_project_names_that_no_file_defines_is_an_issue(index, pkg_index):
    """Review I I3 (ruling): a package model the project names that no supplied file defines is a
    BLOCKING issue for the pin (ibis_unknown_package_model) naming the project's model, with the
    package models the files define as candidates; nothing falls back silently, and the component's
    own [Package Model] is kept for the package shown (not replaced by a name that is not there)."""
    p = assemble_pin(index, COMP, "A1", corner="typ", package_model="TYPO", package_indexes=[pkg_index])
    assert not p.ok
    (issue,) = p.issues
    assert issue.code == "ibis_unknown_package_model" and issue.candidates == (PKG_MODEL,)
    assert (issue.file, issue.component, issue.pin) == (FILE, COMP, "A1")
    assert "TYPO" in issue.message and "project" in issue.message and PKG.name in issue.message
    assert "import" in issue.hint
    # Step E fix M7: with candidates, the hint names them; the component's own [Package Model] is named
    assert issue.hint.startswith(f"name one of {PKG_MODEL} as ") and "defines TYPO" in issue.hint
    assert issue.message.endswith(f"(the component's own [Package Model] is {PKG_MODEL})")
    assert p.package_model == PKG_MODEL and rlc(p) == pytest.approx(pkg_diag("A1"), rel=REL, abs=0.0)
    assert not [w for w in p.all_warnings if "TYPO" in w]           # the issue says it, once
    alone = assemble_pin(index, COMP, "A1", corner="typ", package_model="TYPO")
    (issue,) = alone.issues
    assert issue.code == "ibis_unknown_package_model" and issue.candidates == ()
    # Step E fix M7: no candidates: the hint says none is defined and what to do, names no candidate
    assert issue.hint.startswith("the files given define no package model at all: import the .pkg file "
                                 "that defines TYPO (coppernicus si ibis import)")
    assert "name one of" not in issue.hint and "candidates" not in issue.hint
    same = assemble_pin(index, COMP, "A1", corner="typ", package_model=PKG_MODEL)
    (issue,) = same.issues
    assert issue.candidates == () and issue.message.endswith("[Package Model] names it too)")
    assert "is shown" not in issue.message
    assert any(PKG_MODEL in w and "named by component" in w and "not supplied" in w
               for w in alone.package.warnings)


def test_the_package_fallback_warning_says_who_named_the_package_model(index):
    """Review I I3: a package model that is found but cannot be used falls back to [Pin]/[Package]
    (section 7.2) with a warning worded by who named it: the project, or the component's [Package
    Model]."""
    pkg_text = PKG.read_text().replace("[Number Of Pins] 8\n", "[Number Of Pins] 8\n[Number Of Sections] 2\n")
    sections = index_ibis_text(pkg_text, PKG.name)
    by_project = assemble_pin(index, COMP, "A1", corner="typ", package_model=PKG_MODEL,
                              package_indexes=[sections])
    assert by_project.ok and rlc(by_project) == pytest.approx((0.180, 3.20e-9, 0.55e-12), rel=REL, abs=0.0)
    assert any("named by the project" in w and "cannot be used" in w for w in by_project.package.warnings)
    by_file = assemble_pin(index, COMP, "A1", corner="typ", package_indexes=[sections])
    assert any(f"named by component '{COMP}'" in w and "cannot be used" in w
               for w in by_file.package.warnings)


def test_the_pkg_the_project_names_wins_over_a_package_model_in_the_ibs(pkg_index, si_row):
    """Review I M6 (ruling): when the .ibs itself defines the package model the project names, the
    project's .pkg (``package_indexes``) is searched first, as the SiModel docstring says; with no
    package model named by the project the .ibs's own definition comes first (section 7.2). The .ibs
    variant embeds the .pkg's model with A1's R diagonal changed to 999 mOhm."""
    si_row("3.2-precedence", case="the project's .pkg")
    pkg_text = PKG.read_text()
    block = pkg_text[pkg_text.index("[Define Package Model]"):pkg_text.index("[End Package Model]")
                     + len("[End Package Model]\n")]
    block = "".join(line for line in block.splitlines(True) if not line.startswith("|"))
    assert block.count("160.0m  12.0m") == 1
    idx = index_ibis_text(variant("[End]\n", block.replace("160.0m  12.0m", "999.0m  12.0m") + "[End]\n"),
                          FILE)
    project = assemble_pin(idx, COMP, "A1", corner="typ", package_model=PKG_MODEL,
                           package_indexes=[pkg_index])
    assert project.ok and project.package.r_ohm == pytest.approx(pkg_diag("A1")[0], rel=REL, abs=0.0)
    own = assemble_pin(idx, COMP, "A1", corner="typ", package_indexes=[pkg_index])
    assert own.package.r_ohm == pytest.approx(0.999, rel=REL, abs=0.0)


# ------------------------------------------------------------------------------ model selector

def test_model_selector_default_and_alternatives(selector_index, si_row):
    """IBIS 8.0 section 5 [Model Selector]: the first entry is the default; the other entries are the
    alternatives (the buffer sweep of task 3.6); the project may name another entry or the selector."""
    si_row("3.2-model-selector", case="default and alternatives")
    p = assemble_pin(selector_index, COMP, "A2", corner="typ")
    assert p.ok and (p.model_name, p.model_from) == (DRV12, "[Pin]")
    s = p.selector
    assert (s.name, s.default_model, s.chosen_model, s.chosen_by) == (SELECTOR, DRV12, DRV12, "default")
    assert s.entries == ((DRV12, "LVCMOS 3.3 V, 12 mA, two waveforms"),
                         (DRV8, "LVCMOS 3.3 V, 8 mA, ramp only"))
    assert p.alternatives == (DRV8,)
    q = assemble_pin(selector_index, COMP, "A2", corner="typ", model_name=DRV8)
    assert q.ok and (q.model_name, q.model_from) == (DRV8, "project")
    assert (q.selector.chosen_model, q.selector.chosen_by) == (DRV8, "project") and q.alternatives == (DRV12,)
    assert not [w for w in q.warnings if "differs from" in w]       # an entry of the pin's selector
    r = assemble_pin(selector_index, COMP, "A2", corner="typ", model_name=SELECTOR)
    assert r.model_name == DRV12 and r.selector.chosen_by == "default" and r.alternatives == (DRV8,)
    plain = assemble_pin(selector_index, COMP, "A1", corner="typ")
    assert plain.selector is None and plain.alternatives == ()
    other = assemble_pin(selector_index, COMP, "A1", corner="typ", model_name=DRV8)
    assert other.model_name == DRV8 and any("differs from the [Pin] model" in w for w in other.warnings)


# ---------------------------------------------------------------------- thresholds and citations

def cite(model, keyword, column):
    return Citation(file=FILE, component=COMP, model=model, keyword=keyword, column=column)


def test_vinh_vinl_and_model_spec_values_with_citations(index, si_row):
    """D8: Vinh/Vinl and every [Model Spec] entry with its citation (file, component, model, keyword,
    column). [Model Spec] Vinh/Vinl override [Model] Vinh/Vinl (IBIS 4.2 usage rules, as
    ``si_verdicts``); an NA min/max column is the typ value (cited as the typ column)."""
    si_row("3.2-thresholds", case="Vinh/Vinl and [Model Spec] with citations")
    for corner in it.CORNERS:
        p = assemble_pin(index, COMP, "A1", corner=corner)
        assert (p.vinh.name, p.vinh.unit, p.vinl.name, p.vinl.unit) == ("Vinh", "V", "Vinl", "V")
        assert p.vinh.value == pytest.approx(2.0, rel=REL, abs=0.0)
        assert p.vinl.value == pytest.approx(0.8, rel=REL, abs=0.0)
        assert p.vinh.citation == cite(DRV12, "[Model Spec] Vinh", "typ")
        assert p.vinl.citation == cite(DRV12, "[Model Spec] Vinl", "typ")
        assert (p.thresholds.vinl_v, p.thresholds.vinh_v) == pytest.approx((0.8, 2.0), rel=REL, abs=0.0)
        spec = {e.name: e for e in p.model_spec}
        assert list(spec) == ["Vinh", "Vinl", "S_overshoot_high", "S_overshoot_low"]
        high = {"typ": 3.85, "min": 3.685, "max": 4.015}[corner]
        assert spec["S_overshoot_high"].value == pytest.approx(high, rel=REL, abs=0.0)
        assert spec["S_overshoot_high"].citation == cite(DRV12, "[Model Spec] S_overshoot_high", corner)
        assert (spec["S_overshoot_high"].typ, spec["S_overshoot_high"].min,
                spec["S_overshoot_high"].max) == pytest.approx((3.85, 3.685, 4.015), rel=REL, abs=0.0)
        assert spec["S_overshoot_low"].value == pytest.approx(-0.55, rel=REL, abs=0.0)
        assert spec["S_overshoot_low"].citation == cite(DRV12, "[Model Spec] S_overshoot_low", "typ")
        assert spec["S_overshoot_low"].min is None and spec["S_overshoot_low"].unit == "V"
        assert p.overshoot.high_v == pytest.approx(high, rel=REL, abs=0.0)
    assert cite(DRV12, "[Model Spec] Vinh", "typ").text() == (
        f"IBIS {FILE}, component {COMP}, model {DRV12}, [Model Spec] Vinh (typ column)")


def test_model_vinh_without_model_spec_and_no_thresholds(index):
    """Without [Model Spec] the [Model] Vinh/Vinl are cited (no column); a model with neither gives no
    thresholds (D8 refinement: the IBIS default 0.8/2.0 V is not manufacturer data)."""
    idx = index_ibis_text(variant(MODEL_SPEC_BLOCK, ""), FILE)
    p = assemble_pin(idx, COMP, "A1", corner="min")
    assert p.vinh.value == pytest.approx(2.0, rel=REL, abs=0.0)
    assert p.vinh.citation == cite(DRV12, "[Model] Vinh", "")
    assert p.vinl.value == pytest.approx(0.8, rel=REL, abs=0.0)
    assert p.vinl.citation == cite(DRV12, "[Model] Vinl", "")
    assert p.model_spec == () and p.overshoot is None
    q = assemble_pin(index, COMP, "A3", corner="typ")                 # DRV8: no Vinh/Vinl anywhere
    assert q.ok and q.vinh is None and q.vinl is None and q.thresholds is None
    assert any("not used" in a for a in q.assumptions)


def test_unusable_thresholds_are_a_warning_not_an_exception():
    """Vinl not below Vinh (refused by ``si_verdicts``) leaves the buffer usable, with no thresholds and
    a warning (the levels are then not judged, D8)."""
    vinh = "Vinh             {}          NA           NA\n"
    text = variant(vinh.format("2.0"), vinh.format("0.5"))
    p = assemble_pin(index_ibis_text(text, FILE), COMP, "A1", corner="typ")
    assert p.ok and p.buffer is not None and p.thresholds is None and p.vinh is None and p.vinl is None
    assert any("cannot judge levels" in w for w in p.warnings)


# ------------------------------------------------------------------------------------ pseudo-pins

def test_pseudo_pin_file_needs_the_users_buffer(pseudo_index, pkg_index, si_row):
    """Spec A12: a [Pin] that lists buffers rather than balls cannot map a pad to its buffer: an issue
    naming the file and component with the candidate buffers, never a guess."""
    si_row("3.2-pseudo-pin", case="issue with candidates")
    for kwargs in ({}, {"board_pins": BALLS}, {"package_model": PKG_MODEL, "package_indexes": [pkg_index]}):
        p = assemble_pin(pseudo_index, COMP, "A1", corner="typ", **kwargs)
        assert not p.ok and p.model is None and p.buffer is None
        (issue,) = p.issues
        assert issue.code == "ibis_buffer_needed"
        assert (issue.file, issue.component, issue.pin) == (FILE, COMP, "A1")
        assert issue.candidates == (DRV12, DRV8)
        assert FILE in issue.message and COMP in issue.message and issue.hint
    assert assemble_pin(pseudo_index, COMP, "A1", corner="typ", board_pins=BALLS).pin_layout == "pseudo_pins"


def test_pseudo_pin_file_with_the_users_buffer_and_the_parts_pkg(pseudo_index, pkg_index):
    """With the user's buffer, the pad maps through the .pkg's [Pin Numbers] (its diagonal); without
    the .pkg the file's [Package] is used, paired by magnitude, with the A12 warning that it is the
    file's default package, possibly not the part's."""
    p = assemble_pin(pseudo_index, COMP, "B1", corner="min", model_name=DRV12, package_model=PKG_MODEL,
                     package_indexes=[pkg_index], board_pins=BALLS)
    assert p.ok and (p.model_name, p.model_from) == (DRV12, "project")
    assert (p.pin_layout, p.pin_mapping, p.ibis_pin) == ("pseudo_pins", "package_pin_numbers", None)
    assert rlc(p) == pytest.approx(pkg_diag("B1"), rel=REL, abs=0.0)
    assert not [w for w in p.warnings if "differs from your part" in w]
    q = assemble_pin(pseudo_index, COMP, "B1", corner="min", model_name=DRV12, board_pins=BALLS)
    assert q.ok and q.pin_mapping == "none"
    assert rlc(q) == pytest.approx(package_value("max"), rel=REL, abs=0.0)
    assert any("default package" in w and "A12" in w for w in q.package.warnings)


# ------------------------------------------------------------------------------------ issues

def test_issues_instead_of_exceptions(index):
    """POWER/GND/NC pins, unknown names and unsupported data are issues (never an exception)."""
    for pad in ("B2", "B3", "C1", "C2"):
        (issue,) = assemble_pin(index, COMP, pad, corner="typ").issues
        assert issue.code == "ibis_not_a_buffer"
    (issue,) = assemble_pin(index, COMP, "A1", corner="typ", model_name="NOPE").issues
    assert issue.code == "ibis_unknown_model" and issue.candidates == (DRV12, DRV8)
    (issue,) = assemble_pin(index, "OTHER", "A1", corner="typ").issues
    assert issue.code == "ibis_unknown_component" and issue.candidates == (COMP,)
    (issue,) = assemble_pin(index, COMP, "Z9", corner="typ").issues
    assert issue.code == "ibis_buffer_needed"
    bad = index_ibis_text(variant("Model_type       3-state\n", "Model_type       Series\n"), FILE)
    (issue,) = assemble_pin(bad, COMP, "A3", corner="typ").issues
    assert issue.code == "ibis_model_unsupported"
    two = index_ibis_text(variant("[End]\n", "[Component] SECOND\n[Manufacturer] none\n[Package]\n"
                                  "R_pkg 1 NA NA\nL_pkg 1n NA NA\nC_pkg 1p NA NA\n"
                                  f"[Pin] signal_name model_name\nX1 S {DRV8}\n[End]\n"), FILE)
    (issue,) = assemble_pin(two, None, "A1", corner="typ").issues
    assert issue.code == "ibis_unknown_component" and issue.candidates == (COMP, "SECOND")
    with pytest.raises(ValueError):
        assemble_pin(index, COMP, "A1", corner="slow")


def test_rarer_issue_paths_are_issues_too(index, pkg_index):
    """The unrecognised layout (a component without [Pin] rows), a package that cannot be made (no
    [Package] and no [Pin] R/L/C), a model ``resolve_buffer`` refuses (no [Voltage Range] nor
    reference), a model the parser could not read (a waveform without R_fixture) are issues; a package
    model the parser lists unsupported ([Number Of Sections]) falls back to [Pin] with a warning."""
    empty = index_ibis_text(variant("[End]\n", "[Component] EMPTY\n[Manufacturer] none\n[Package]\n"
                                    "R_pkg 1 NA NA\nL_pkg 1n NA NA\nC_pkg 1p NA NA\n"
                                    "[Pin] signal_name model_name\n[End]\n"), FILE)
    p = assemble_pin(empty, "EMPTY", "A1", corner="typ", model_name=DRV12)
    (issue,) = p.issues
    assert issue.code == "ibis_pin_layout_unrecognised" and p.pin_layout == "unrecognised"
    assert "EMPTY" in issue.message and FILE in issue.message
    start = TEXT.index("[Package]\n")
    no_package = TEXT[:start] + TEXT[TEXT.index(PIN_BLOCK_START):]
    p = assemble_pin(index_ibis_text(no_package, FILE), COMP, "A2", corner="typ")
    (issue,) = p.issues
    assert issue.code == "ibis_package_error" and p.package is None and p.buffer is not None
    vr = "[Voltage Range]       3.3V         3.135V       3.465V\n"
    head, tail = TEXT.rsplit(vr, 1)                                  # DRV8's (the second) only
    p = assemble_pin(index_ibis_text(head + tail, FILE), COMP, "A3", corner="typ")
    (issue,) = p.issues
    assert issue.code == "ibis_model_error" and "Voltage Range" in issue.message and p.buffer is None
    no_fixture = TEXT.replace("[Rising Waveform]\nR_fixture = 50\n", "[Rising Waveform]\n", 1)
    (issue,) = assemble_pin(index_ibis_text(no_fixture, FILE), COMP, "A1", corner="typ").issues
    assert issue.code == "ibis_model_error" and "R_fixture" in issue.message
    pkg_text = PKG.read_text().replace("[Number Of Pins] 8\n", "[Number Of Pins] 8\n[Number Of Sections] 2\n")
    sections = index_ibis_text(pkg_text, PKG.name)
    p = assemble_pin(index, COMP, "A1", corner="typ", package_indexes=[sections])
    assert p.ok and rlc(p) == pytest.approx((0.180, 3.20e-9, 0.55e-12), rel=REL, abs=0.0)
    assert any(PKG_MODEL in w and "cannot be used" in w for w in p.package.warnings)


# ------------------------------------------------------------------------------ reduced accuracy

@pytest.mark.parametrize("corner", it.CORNERS)
def test_reduced_accuracy_flags_match_the_driver(index, corner):
    """The flags come from the usable waveform tables per edge (no Ku/Kd extraction) and agree with
    ``driver_model(...).reduced_accuracy``: DRV12 (two waveforms per edge) full, DRV8 ([Ramp] only)
    reduced on both edges."""
    for pad, name in (("A1", DRV12), ("A3", DRV8)):
        p = assemble_pin(index, COMP, pad, corner=corner)
        assert p.model_name == name
        d = driver_model(p.model, corner)
        assert p.reduced_accuracy == d.reduced_accuracy
        assert len(p.reduced_accuracy_reasons) == len(d.reduced_accuracy_reasons)
    assert not [w for w in assemble_pin(index, COMP, "A1", corner=corner).warnings if "inconsistent" in w]


def test_cache_gives_the_same_result(index, pkg_index):
    cache = AssemblyCache()
    for _ in range(2):
        for pad in ("A1", "A2", "A3"):
            a = assemble_pin(index, COMP, pad, corner="min", package_indexes=[pkg_index], cache=cache)
            b = assemble_pin(index, COMP, pad, corner="min", package_indexes=[pkg_index])
            assert (a.model_name, rlc(a), a.vinh, a.warnings) == (b.model_name, rlc(b), b.vinh, b.warnings)


# ------------------------------------------------------------------------------ private files

PRIVATE = os.environ.get("COPPERNICUS_PRIVATE_IBIS")


@pytest.mark.skipif(not PRIVATE, reason="COPPERNICUS_PRIVATE_IBIS not set")
def test_private_every_pin_assembles_without_an_exception():
    """Every [Pin] row of the user's .ibs files at every corner (the buffer from its row), and every
    [Pin Numbers] pin of every package model of the user's .pkg files at every corner, once without a
    buffer and once with a user-assigned candidate buffer (the footprint taken as that package's pins),
    assembles without an exception. Confidential: only integer counts and our issue codes leave
    :func:`_private_counts`; an exception is counted, never shown."""
    counts = _private_counts(PRIVATE)
    print(f"\nprivate assembly: {counts['ibs']} .ibs, {counts['pkg_models']} package models; [Pin] rows x "
          f"corners {counts['row_calls']}: {counts['row_ok']} assembled, {counts['row_issues']} with issues; "
          f".pkg pins x corners {counts['pkg_calls']}: {counts['pkg_ok']} assembled, {counts['pkg_issues']} "
          "with issues; "
          f"issue codes {counts['codes']}; exceptions {counts['exceptions']}; {counts['seconds']:.1f} s")
    assert counts["row_calls"] > 0
    assert counts["exceptions"] == 0


def _private_counts(folder: str) -> dict:
    counts = collections.Counter()
    codes = collections.Counter()
    t0 = time.perf_counter()
    paths = sorted(Path(folder).rglob("*"))
    pkgs = []
    for path in paths:
        if path.suffix.lower() == ".pkg":
            try:
                idx = index_ibis_file(path)
                pkgs.extend((idx, name, idx.parse_package_model(name, on_error="collect").pin_numbers)
                            for name in idx.packages)
            except Exception:                                       # noqa: BLE001 (confidential)
                counts["exceptions"] += 1
    counts["pkg_models"] = len(pkgs)
    for path in paths:
        if path.suffix.lower() != ".ibs":
            continue
        counts["ibs"] += 1
        try:
            index = index_ibis_file(path)
        except Exception:                                           # noqa: BLE001 (confidential)
            counts["exceptions"] += 1
            continue
        cache = AssemblyCache()
        for comp in index.components:
            for row in comp.pins:
                for corner in it.CORNERS:
                    _count(counts, codes, "row", index, comp.name, row.pin_name, corner=corner, cache=cache)
            candidates = ()
            for pidx, name, pins in pkgs:
                kw = {"package_model": name, "package_indexes": [pidx], "board_pins": frozenset(pins),
                      "cache": cache}
                for k, pad in enumerate(pins):
                    got = _count(counts, codes, "pkg", index, comp.name, pad, corner="typ", **kw)
                    if got is not None and got.issues and got.issues[0].candidates:
                        candidates = got.issues[0].candidates
                    if not candidates:
                        continue
                    for corner in it.CORNERS:
                        _count(counts, codes, "pkg", index, comp.name, pad, corner=corner,
                               model_name=candidates[k % len(candidates)], **kw)
    keys = ("ibs", "pkg_models", "row_calls", "row_ok", "row_issues", "pkg_calls", "pkg_ok", "pkg_issues",
            "exceptions")
    out = {key: counts[key] for key in keys}                        # a Counter gives 0 when absent
    out["seconds"] = time.perf_counter() - t0
    out["codes"] = dict(sorted(codes.items()))
    return out


def _count(counts, codes, kind, *args, **kwargs):
    """One assemble_pin call counted (calls, assembled, with issues, exceptions); nothing else leaves."""
    counts[f"{kind}_calls"] += 1
    try:
        p = assemble_pin(*args, **kwargs)
    except Exception:                                               # noqa: BLE001 (confidential)
        counts["exceptions"] += 1
        return None
    if p.issues:
        counts[f"{kind}_issues"] += 1
        codes.update(i.code for i in p.issues)
    else:
        counts[f"{kind}_ok"] += 1
    return p
