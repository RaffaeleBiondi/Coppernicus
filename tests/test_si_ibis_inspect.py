"""IBIS inspect (Task 3.4; spec A5 ``ibis_inspect``, E4 M3, A12): ``engine/si/ibis/check.py`` and
``service/ibis.py`` ``ibis_inspect``, the CLI ``si ibis inspect`` and the MCP tool ``si_ibis_inspect``.

Gates (owner-approved, never relaxed):
- On the synthetic .ibs and .pkg, the keywords listed used plus those listed ignored are exactly the
  set of keyword names in the file (E4 M3 "lists every used/ignored keyword"); the expected set is
  computed here from the file's lines (a line starting with ``[``, the name up to ``]``, normalised
  as IBIS 8.0 section 3.2 rule 7: any case, ``_`` equals a space), not from the reader's scan, and
  the occurrences listed add up to the number of keyword lines (a dropped line fails it even when
  its name is listed elsewhere).
- A copy with an unknown keyword added (in the header, in a [Model], in a [Submodel] block, after
  [End], in a package model; and a copy with 250 distinct unknown ones, more than the reader's 200
  diagnostics per code) lists every one as ignored, category "unknown", never dropped.
- Private (``COPPERNICUS_PRIVATE_IBIS``): in ``tests/test_si_ibis_parser.py``, counts only.

The per-pin package and the per-model reduced accuracy and [Ramp] consistency are the assembly's own
(``assembly.assemble_pin``, ``assembly.driver_flags``): the tests compare them with ``assemble_pin``
directly, exactly (the same function of the same parsed data: equality of the same computation).
Synthetic files only (``tests/data/ibis``, read, never changed); modified copies are made in
``tmp_path``. Every test has its own home, settings folder and IBIS library (fixture ``apart``).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from coppernicus import cli
from coppernicus import ibis_library as L
from coppernicus.engine.si.ibis import assembly as A
from coppernicus.engine.si.ibis import check as C
from coppernicus.engine.si.ibis import parser as ibis_parser
from coppernicus.engine.si.ibis.parser import index_ibis_file, index_ibis_text
from coppernicus.service import ServiceError
from coppernicus.service import ibis as S

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests" / "data" / "ibis"
IBS = DATA / "synthetic_io33.ibs"
PKG = DATA / "synthetic_io33.pkg"
COMPONENT, PACKAGE_MODEL = "SYNTHETIC_IO33", "SYN_IO33_PKG8"
DRV12, DRV8 = "SYN_LVC33_DRV12", "SYN_LVC33_DRV8"


@pytest.fixture(autouse=True)
def apart(tmp_path, monkeypatch):
    """The test's own home, settings folder and library (``<tmp>/lib``, not made by the test)."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(home))
    monkeypatch.setattr(L, "_known_folder_documents", lambda: None)
    monkeypatch.setenv(L.SETTINGS_DIR_ENV, str(tmp_path / "settings"))
    monkeypatch.setenv(L.ENV_LIBRARY, str(tmp_path / "lib"))
    return home


@pytest.fixture
def src(tmp_path):
    """A folder with copies of the synthetic .ibs and the .pkg its [Package Model] names."""
    folder = tmp_path / "src"
    folder.mkdir()
    shutil.copy(IBS, folder)
    shutil.copy(PKG, folder)
    return folder


def is_keyword_line(raw: str) -> bool:
    """A line that starts with '[' and closes its name with ']' within 80 characters (IBIS keyword
    names are short; the reader's rule, written here)."""
    return raw.startswith("[") and "]" in raw and raw.index("]") <= 81


def keyword_names(path) -> list:
    """The keyword names of the file, one per keyword line, computed here (module docstring)."""
    out = []
    for raw in Path(path).read_bytes().decode("latin-1").split("\n"):
        if is_keyword_line(raw):
            out.append(" ".join(raw[1:raw.index("]")].replace("_", " ").lower().split()))
    return out


def malformed_lines(path) -> list:
    """The 1-based numbers of the lines that start with '[' and are not keyword lines, computed here."""
    return [k for k, raw in enumerate(Path(path).read_bytes().decode("latin-1").split("\n"), start=1)
            if raw.startswith("[") and not is_keyword_line(raw)]


def check_listing(doc, path) -> None:
    """The gate: used + ignored == the file's keyword names (set equality), each name in one list,
    and the occurrences add up to the keyword lines; the malformed lines (Step E fix M6), if any, are
    one ignored entry of their own with their count and first line, and no other entry."""
    names = keyword_names(path)
    bad = malformed_lines(path)
    malformed = [e for e in doc["keywords_ignored"] if e["category"] == C.MALFORMED]
    if bad:
        (m,) = malformed
        assert (m["name"], m["occurrences"], m["first_line"]) == (None, len(bad), bad[0])
    else:
        assert not malformed
    used = [e["name"] for e in doc["keywords_used"]]
    ignored = [e["name"] for e in doc["keywords_ignored"] if e["category"] != C.MALFORMED]
    assert set(used) | set(ignored) == set(names)
    assert not set(used) & set(ignored)
    assert len(used) + len(ignored) == len(set(names))
    entries = doc["keywords_used"] + [e for e in doc["keywords_ignored"] if e["category"] != C.MALFORMED]
    total = sum(e["occurrences"] for e in entries)
    assert total == len(names) == doc["keyword_lines"]
    for e in entries:
        assert e["occurrences"] == names.count(e["name"])
        assert e["occurrences"] == (sum(o["occurrences"] for o in e["other_occurrences"])
                                    + e["main_occurrences"])


def entry(doc, name):
    for key in ("keywords_used", "keywords_ignored"):
        for e in doc[key]:
            if e["name"] == name:
                return key, e
    raise AssertionError(f"{name} not listed")


def insert_after(text: str, anchor: str, new: str, *, nth: int = 1) -> str:
    """``text`` with ``new`` inserted after the line holding the ``nth`` occurrence of ``anchor``."""
    at = -1
    for _ in range(nth):
        at = text.index(anchor, at + 1)
    eol = text.index("\n", at) + 1
    return text[:eol] + new + text[eol:]


# ------------------------------------------------------------------------------------ the gates

@pytest.mark.parametrize("path", [IBS, PKG], ids=["ibs", "pkg"])
def test_every_keyword_of_the_synthetic_files_is_listed_used_or_ignored(path, si_row):
    """Gate (E4 M3): used + ignored == the file's keyword names, exactly; occurrences add up."""
    si_row("3.4-keywords", case=path.name)
    doc = S.ibis_inspect(str(path))
    check_listing(doc, path)
    assert doc["file"] == path.name and doc["from"] == "path"
    assert doc["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert all(e["category"] == "used" for e in doc["keywords_used"])
    assert all(e["category"] in C.IGNORED_CATEGORIES for e in doc["keywords_ignored"])
    assert all(e["reason"] for e in doc["keywords_used"] + doc["keywords_ignored"])


def test_the_listing_reads_as_the_reader_does():
    """Categories on the synthetic .ibs: the header's free text, [File Name]/[File Rev], [Manufacturer]
    and [Temperature Range] are informational (read and shown, no consumer); the tables, [Ramp], the
    waveforms, [Model Spec], [Package], [Pin], [Package Model], [Comment Char] and [End] are used."""
    doc = S.ibis_inspect(str(IBS))
    for name in ("date", "source", "notes", "disclaimer", "file name", "file rev", "manufacturer",
                 "temperature range"):
        key, e = entry(doc, name)
        assert (key, e["category"]) == ("keywords_ignored", "informational"), name
    for name in ("ibis ver", "comment char", "component", "package", "pin", "package model", "model",
                 "model spec", "voltage range", "pullup", "pulldown", "power clamp", "gnd clamp", "ramp",
                 "rising waveform", "falling waveform", "end"):
        key, e = entry(doc, name)
        assert key == "keywords_used", name
    assert entry(doc, "pullup")[1]["occurrences"] == 2
    assert entry(doc, "pullup")[1]["keyword"] == "[Pullup]"
    assert entry(doc, "power clamp")[1]["keyword"] == "[POWER Clamp]"     # the file's own spelling


def _unknown_copies(src: Path) -> tuple:
    ibs = src / IBS.name
    text = ibs.read_text()
    text = insert_after(text, "[File Rev]", "[Invented Header Thing]  1\n")
    text = insert_after(text, "[Voltage Range]", "[Invented_Model thing]\n")
    text = text.replace("[End]\n", "[Submodel]  SUB_X\nSubmodel_type Dynamic_clamp\n[Invented Sub Thing]\n"
                                   "[End]\n[Invented Tail Thing]\n")
    ibs.write_text(text)
    pkg = src / PKG.name
    pkg.write_text(insert_after(pkg.read_text(), "[Description]", "[Invented Package Thing]\n"))
    return ibs, pkg


def test_unknown_keywords_are_listed_as_ignored_never_dropped(src, si_row):
    """Gate: a keyword the reader does not know, in the header, in a [Model], in a [Submodel] block,
    after [End] and in a package model, is listed ignored with category "unknown"; the set equality
    holds on both copies."""
    si_row("3.4-unknown", case="one unknown keyword in each place")
    ibs, pkg = _unknown_copies(src)
    doc = S.ibis_inspect(str(ibs))
    check_listing(doc, ibs)
    for name in ("invented header thing", "invented model thing", "invented sub thing",
                 "invented tail thing"):
        key, e = entry(doc, name)
        assert (key, e["category"], e["occurrences"]) == ("keywords_ignored", "unknown", 1), name
        assert e["reason"].startswith("unknown")
    assert entry(doc, "invented model thing")[1]["keyword"] == "[Invented_Model thing]"
    assert entry(doc, "submodel")[1]["category"] == "out_of_scope"
    pdoc = S.ibis_inspect(str(pkg))
    check_listing(pdoc, pkg)
    key, e = entry(pdoc, "invented package thing")
    assert (key, e["category"]) == ("keywords_ignored", "unknown")


def test_more_unknown_keywords_than_the_readers_diagnostics_are_all_listed(src, si_row):
    """Gate: 250 distinct unknown keywords (the reader lists at most 200 diagnostics of one code):
    every one is listed, none dropped."""
    si_row("3.4-unknown", case="250 distinct unknown keywords")
    ibs = src / IBS.name
    ibs.write_text(insert_after(ibs.read_text(), "[File Rev]",
                                "".join(f"[Invented {k:03d}]\n" for k in range(250))))
    doc = S.ibis_inspect(str(ibs))
    check_listing(doc, ibs)
    unknown = [e for e in doc["keywords_ignored"] if e["category"] == "unknown"]
    assert len(unknown) == 250
    assert len([d for d in index_ibis_file(ibs).diagnostics if d.code == "ibis_unsupported_keyword"]) <= 201


def test_a_keyword_used_in_one_place_and_ignored_in_another_is_counted_both_ways(src):
    """[Add Submodel] in the second model: that model is listed unsupported (spec E1: [Submodel]/ODT,
    out of scope), its [Pullup] and the rest are not used there; [Pullup] is still used by the first
    model, so it is listed used with its other occurrence; a [Pulldown] in a [Submodel] block and
    a [Pin Numbers] outside a package model are not read."""
    ibs = src / IBS.name
    text = insert_after(ibs.read_text(), "[Voltage Range]", "[Add Submodel]\nSUB_X  All\n", nth=2)
    text = text.replace("[End]\n", "[Submodel]  SUB_X\nSubmodel_type Dynamic_clamp\n[Pulldown]\n"
                                   "-1.0  0.0  0.0  0.0\n1.0  0.0  0.0  0.0\n[Pin Numbers]\n[End]\n")
    ibs.write_text(text)
    doc = S.ibis_inspect(str(ibs))
    check_listing(doc, ibs)
    key, e = entry(doc, "add submodel")
    assert (key, e["category"]) == ("keywords_ignored", "out_of_scope")
    model = next(m for m in doc["models"] if m["name"] == DRV8)
    assert model["status"] == "unsupported" and any("Add Submodel" in r for r in model["unsupported"])
    key, e = entry(doc, "pullup")
    assert key == "keywords_used" and e["main_occurrences"] == 1
    assert [(o["category"], o["occurrences"]) for o in e["other_occurrences"]] == [("unsupported", 1)]
    key, e = entry(doc, "pulldown")
    assert key == "keywords_used"
    assert sorted((o["category"], o["occurrences"]) for o in e["other_occurrences"]) == [
        ("out_of_scope", 1), ("unsupported", 1)]
    key, e = entry(doc, "pin numbers")         # in the [Submodel] block, which the reader skips
    assert (key, e["category"]) == ("keywords_ignored", "out_of_scope")


def test_misplaced_and_after_end_keywords_are_not_read(src):
    """A package keyword outside a package model, a [Model] keyword outside a [Model] (before any) and
    a known keyword after [End] are listed ignored, category "not_read", with where they were."""
    ibs = src / IBS.name
    text = insert_after(ibs.read_text(), "[File Rev]", "[Bandwidth] 1\n[Ramp]\n")
    ibs.write_text(text.replace("[End]\n", "[End]\n[Notes] after the end\n"))
    doc = S.ibis_inspect(str(ibs))
    check_listing(doc, ibs)
    key, e = entry(doc, "bandwidth")
    assert (key, e["category"]) == ("keywords_ignored", "not_read") and "package model" in e["reason"]
    key, e = entry(doc, "ramp")
    assert key == "keywords_used"
    assert [(o["category"], o["occurrences"]) for o in e["other_occurrences"]] == [("not_read", 1)]
    key, e = entry(doc, "notes")
    assert key == "keywords_ignored" and e["category"] == "informational"
    assert [(o["category"], o["occurrences"]) for o in e["other_occurrences"]] == [("not_read", 1)]
    assert "after [End]" in e["other_occurrences"][0]["reason"]


def test_every_keyword_the_reader_names_is_known():
    """The reader's own keyword lists (parser module sets) are all classified here: none of them is
    ever reported "unknown" (a keyword the reader learns must be given its reason)."""
    reader = (ibis_parser._COMPONENT_LEVEL | ibis_parser._BLOCK_END | ibis_parser._MODEL_HANDLED
              | ibis_parser._MODEL_BLOCKING | ibis_parser._FREE_TEXT | ibis_parser._PKG_KW
              | set(ibis_parser._MATRIX_KW) | {"ibis ver", "comment char", "file name", "file rev"})
    assert reader <= C.KNOWN_KEYWORDS
    assert "invented keyword" not in C.KNOWN_KEYWORDS


# ------------------------------------------------------------------------------------ models

def test_model_spec_keys_carry_their_unit(src):
    """GC3 (ruling 3.1-7): each [Model Spec] value key names its unit (typ_v ...); a subparameter
    whose unit is not known is listed flagged, without values, never with a unitless key."""
    ibs = src / IBS.name
    ibs.write_text(insert_after(ibs.read_text(), "S_overshoot_low", "Invented_sub  1.0  NA  NA\n"))
    doc = S.ibis_inspect(str(ibs))
    model = next(m for m in doc["models"] if m["name"] == DRV12)
    spec = {s["subparameter"]: s for s in model["model_spec"]}
    assert spec["Vinh"] == {"subparameter": "Vinh", "unit_known": True, "typ_v": 2.0, "min_v": None,
                            "max_v": None}
    assert spec["S_overshoot_high"]["max_v"] == pytest.approx(4.015, rel=1e-9, abs=0.0)  # the parsed double
    flagged = spec["Invented_sub"]
    assert flagged["unit_known"] is False and set(flagged) == {"subparameter", "unit_known", "note"}
    allowed = ("_v", "_s", "_ohm", "_f", "_a", "_v_s")
    for s in model["model_spec"]:
        for k in s:
            assert k in ("subparameter", "unit_known", "note") or k.endswith(allowed), k


def test_reduced_accuracy_and_ramp_checks_are_the_assemblys(src):
    """The second model has [Ramp] only: reduced accuracy at every corner, as a driver; the first has
    two waveforms per edge and a [Ramp] consistent with them. Both equal assemble_pin's own flags for a
    pin of that model (A1: the first, A3: the second), at every corner (the same computation)."""
    doc = S.ibis_inspect(str(IBS))
    index, pkg = index_ibis_file(IBS), index_ibis_file(PKG)
    models = {m["name"]: m for m in doc["models"]}
    assert models[DRV8]["reduced_accuracy"] is True and models[DRV12]["reduced_accuracy"] is False
    for pin, name in (("A1", DRV12), ("A3", DRV8)):
        for corner in ("typ", "min", "max"):
            ap = A.assemble_pin(index, COMPONENT, pin, corner=corner, package_indexes=[pkg])
            got = models[name]["corners"][corner]
            assert got["reduced_accuracy_reasons"] == list(ap.reduced_accuracy_reasons)
            assert [c["consistent"] for c in got["ramp_checks"]] == [c.consistent for c in ap.ramp_checks]
            assert [c["relative_difference_fraction"] for c in got["ramp_checks"]] == [
                c.relative_difference for c in ap.ramp_checks]
    assert all(c["consistent"] for corner in models[DRV12]["corners"].values() for c in corner["ramp_checks"])
    assert len(models[DRV12]["corners"]["typ"]["ramp_checks"]) == 2


def test_a_ramp_the_waveforms_disagree_with_is_a_warning_with_the_numbers(src):
    """The first model's typ rising [Ramp] made twice as fast: "the file is inconsistent", with the
    table's and the [Ramp]'s 20-80 % dV/dt and their relative difference, in the model and in the
    document's warnings."""
    ibs = src / IBS.name
    ibs.write_text(ibs.read_text().replace("1.185982/263.428p", "1.185982/131.714p", 1))
    doc = S.ibis_inspect(str(ibs))
    model = next(m for m in doc["models"] if m["name"] == DRV12)
    (check,) = [c for c in model["corners"]["typ"]["ramp_checks"] if c["edge"] == "rising"]
    assert check["consistent"] is False
    assert check["ramp_rate_v_per_s"] == pytest.approx(1.185982 / 131.714e-12, rel=1e-9, abs=0.0)
    assert check["relative_difference_fraction"] > check["tolerance_fraction"]
    text = [w for w in doc["warnings"] if "inconsistent" in w]
    assert text and f"{check['ramp_rate_v_per_s']:.6g} V/s" in text[0]


def test_unsupported_and_unreadable_models_are_listed_with_the_reason(src):
    """A Series model is listed unsupported (its Model_type); a model whose table cannot be read is
    listed with its error (code, line); the others are inspected; no exception."""
    ibs = src / IBS.name
    text = ibs.read_text().replace("[End]\n", "[Model] SER_X\nModel_type Series\n[End]\n")
    ibs.write_text(text.replace("Model_type       3-state", "Model_type       3-state\nC_comp 1p 1p", 1))
    doc = S.ibis_inspect(str(ibs))
    models = {m["name"]: m for m in doc["models"]}
    assert models["SER_X"]["status"] == "unsupported"
    assert any("Series" in r for r in models["SER_X"]["unsupported"])
    assert models[DRV8]["status"] == "error" and models[DRV8]["error"]["code"] == "ibis_bad_triple"
    assert models[DRV8]["error"]["line"] > 0
    assert models[DRV12]["status"] == "usable"
    check_listing(doc, ibs)


# ------------------------------------------------------------------------------------ packages and pins

def test_package_source_per_pin_is_the_assemblys():
    """Each [Pin] row's package at each corner, with the .pkg the [Package Model] names (found next to
    the .ibs), equals assemble_pin's: the [Package Model] diagonal for its pins (section 7.2)."""
    doc = S.ibis_inspect(str(IBS))
    index, pkg = index_ibis_file(IBS), index_ibis_file(PKG)
    (comp,) = doc["components"]
    assert comp["package_model"] == PACKAGE_MODEL and comp["package_model_file"] == PKG.name
    assert [p["pin"] for p in comp["pins"]] == [p.pin_name for p in index.components[0].pins]
    for row in comp["pins"]:
        for corner in ("typ", "min", "max"):
            ap = A.assemble_pin(index, COMPONENT, row["pin"], corner=corner, package_indexes=[pkg])
            got = row["package"][corner]
            assert (got["source"], got["r_ohm"], got["l_h"], got["c_f"]) == (
                ap.package.source, ap.package.r_ohm, ap.package.l_h, ap.package.c_f)
    a1 = next(p for p in comp["pins"] if p["pin"] == "A1")
    assert f"[Package Model] {PACKAGE_MODEL} diagonal" in a1["package"]["typ"]["source"]
    assert [f["name"] for f in doc["package_files"]] == [PKG.name]


def test_package_coupling_is_a_warning_and_the_diagonal_is_used():
    """The synthetic package model has mutual R/L/C terms: listed, and a warning says 0.6 uses the
    diagonal (spec E1: package mutual coupling is a non-goal)."""
    for path in (IBS, PKG):
        doc = S.ibis_inspect(str(path))
        (pm,) = [p for p in doc["package_models"] if p["name"] == PACKAGE_MODEL]
        assert pm["status"] == "usable" and pm["pin_count"] == 8
        assert pm["coupling"] == ["R", "L", "C"]
        assert pm["matrices"] == {"resistance": "banded", "inductance": "sparse", "capacitance": "sparse"}
        assert any(PACKAGE_MODEL in w and "diagonal" in w for w in doc["warnings"])


def test_a_package_model_no_file_defines_falls_back_with_a_warning(tmp_path):
    """The .ibs alone (no .pkg next to it): the [Package Model] is defined nowhere; the warning names
    it and the pins' package comes from [Pin] / [Package], as assemble_pin does."""
    folder = tmp_path / "alone"
    folder.mkdir()
    shutil.copy(IBS, folder)
    doc = S.ibis_inspect(str(folder / IBS.name))
    assert doc["package_files"] == [] and doc["components"][0]["package_model_file"] is None
    assert any(PACKAGE_MODEL in w and "defined in none" in w for w in doc["warnings"])
    a2 = next(p for p in doc["components"][0]["pins"] if p["pin"] == "A2")
    assert "[Package]" in a2["package"]["typ"]["source"]


def test_parser_limits_and_diagnostics_are_listed(src):
    """The reader's diagnostics (0.4a) are listed; one over a specification limit (a pin name over 20
    characters) is also in limits_hit."""
    ibs = src / IBS.name
    ibs.write_text(insert_after(ibs.read_text(), "C2     NC", "PIN_NAME_OVER_TWENTY_X  NC  NC\n"))
    doc = S.ibis_inspect(str(ibs))
    assert any(d["code"] == "ibis_name_over_spec" for d in doc["limits_hit"])
    assert {d["code"] for d in doc["limits_hit"]} <= {d["code"] for d in doc["diagnostics"]}
    keys = {"severity", "code", "message", "file", "line", "keyword"}
    assert all(set(d) == keys for d in doc["diagnostics"])


# ------------------------------------------------------------------------------------ engine

def test_the_engine_lists_inline_text():
    """check.inspect_ibis on an index from text: the gate on a small inline file (invented names)."""
    text = ("[IBIS Ver] 5.1\n[File Name] t.ibs\n[File Rev] 1\n[Component] C\n[Manufacturer] M\n"
            "[Package]\nR_pkg 1m NA NA\nL_pkg 1n NA NA\nC_pkg 1p NA NA\n"
            "[Pin] signal_name model_name\n1 S IN_X\n[Model] IN_X\nModel_type Input\nVinl = 0.8\n"
            "Vinh = 2.0\nC_comp 1p NA NA\n[Voltage Range] 3.3 NA NA\n[GND_Clamp]\n-1 -1m NA NA\n0 0 NA NA\n"
            "[Weird]\n[End]\n")
    report = C.inspect_ibis(index_ibis_text(text, "t.ibs"))
    names = {k.name: k for k in report.keywords}
    assert set(names) == {"ibis ver", "file name", "file rev", "component", "manufacturer", "package", "pin",
                          "model", "voltage range", "gnd clamp", "weird", "end"}
    assert names["weird"].status == "ignored" and names["weird"].category == "unknown"
    assert names["gnd clamp"].status == "used" and names["gnd clamp"].keyword == "[GND_Clamp]"
    assert sum(k.occurrences for k in report.keywords) == report.keyword_lines == 12
    (m,) = report.models
    assert (m.status, m.can_drive, m.can_receive) == ("usable", False, True)
    assert all(c.reduced_accuracy_reasons == () for c in m.corners)


# ------------------------------------------------------------------------------------ the library

def test_a_library_file_is_inspected_by_name_and_nothing_is_created(src, tmp_path, monkeypatch):
    """A bare name not on disk is looked up in the IBIS library; its .pkg is found there; a name the
    library does not hold is file_not_found, and the library folder is never made by inspect."""
    lib = tmp_path / "lib"
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ServiceError) as e:
        S.ibis_inspect(IBS.name)
    assert e.value.code == "file_not_found" and "si ibis list" in e.value.hint
    assert not lib.exists()
    S.import_ibis(src / IBS.name)
    doc = S.ibis_inspect(IBS.name)
    assert doc["from"] == "library" and doc["intact"] is True
    assert doc["reference"] == {"library": IBS.name, "sha256": hashlib.sha256(IBS.read_bytes()).hexdigest()}
    assert [f["name"] for f in doc["package_files"]] == [PKG.name]
    assert doc["components"][0]["package_model_file"] == PKG.name
    check_listing(doc, IBS)


def test_an_existing_path_wins_over_a_library_name_and_two_copies_need_the_sha256(src, tmp_path, monkeypatch):
    """Precedence: a file at the path given is inspected even when the library holds one of that name;
    a name held under two sha256 is refused (ibis_library, both listed) unless the sha256 is given."""
    S.import_ibis(src / IBS.name)
    changed = src / IBS.name
    changed.write_text(changed.read_text().replace("[File Rev]       1.0", "[File Rev]       1.1"))
    S.import_ibis(changed)
    here = tmp_path / "here"
    here.mkdir()
    shutil.copy(changed, here)
    monkeypatch.chdir(here)
    assert S.ibis_inspect(IBS.name)["from"] == "path"
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ServiceError) as e:
        S.ibis_inspect(IBS.name)
    sha_a = hashlib.sha256(IBS.read_bytes()).hexdigest()
    sha_b = hashlib.sha256(changed.read_bytes()).hexdigest()
    assert e.value.code == "ibis_library" and sha_a in e.value.message and sha_b in e.value.message
    doc = S.ibis_inspect(IBS.name, sha256=sha_b)
    assert doc["from"] == "library" and doc["sha256"] == sha_b
    with pytest.raises(ServiceError) as e:
        S.ibis_inspect(IBS.name, sha256="0" * 64)
    assert e.value.code == "file_not_found"


def test_an_invalid_file_is_refused_with_the_readers_error(tmp_path):
    """The reader's error, code and line; the hint (Step E fix M6) is inspect's own: inspect imports
    nothing, so it does not say "nothing was imported" (import does)."""
    bad = tmp_path / "bad.ibs"
    bad.write_text("[File Name] bad.ibs\n")
    with pytest.raises(ServiceError) as e:
        S.ibis_inspect(str(bad))
    assert e.value.code == "ibis_invalid" and "ibis_missing_ibis_ver" in e.value.message
    assert "imported" not in e.value.hint and "fix the file" in e.value.hint
    with pytest.raises(ServiceError) as e:
        S.import_ibis(bad)
    assert e.value.code == "ibis_invalid" and e.value.hint.endswith("nothing was imported")


def _with_malformed(src: Path, lines: str) -> Path:
    ibs = src / IBS.name
    text = ibs.read_text()
    assert text.count("[Component]") == 1
    ibs.write_text(text.replace("[Component]", lines + "[Component]"))
    return ibs


def test_lines_that_start_with_a_bracket_and_are_not_keyword_lines_are_listed_malformed(src):
    """Step E fix M6 (review I M6): a '[' line with no ']' and one whose name is over 80 characters
    (before [Component]) are one ignored entry, category "malformed", with their line numbers (found
    here, independently), and a warning; the keyword gate holds without them; the assumption states
    the rule. The unmodified file has none: no entry, no warning."""
    ibs = _with_malformed(src, "[Foo Bar  no close\n[" + "X" * 85 + "]\n")
    bad = malformed_lines(ibs)
    assert len(bad) == 2
    doc = S.ibis_inspect(str(ibs))
    check_listing(doc, ibs)
    (e,) = [e for e in doc["keywords_ignored"] if e["category"] == "malformed"]
    assert (e["keyword"], e["name"], e["occurrences"], e["first_line"]) == ("[ (malformed)", None, 2, bad[0])
    assert e["reason"].startswith("malformed: ") and e["reason"].endswith(f"line(s) {bad[0]}, {bad[1]}")
    (w,) = [w for w in doc["warnings"] if "are not keyword lines" in w]
    assert w.startswith("2 line(s)") and f"first at line {bad[0]} ('[Foo Bar  no close')" in w
    assert any("within 80 characters" in a and "malformed" in a for a in doc["assumptions"])
    assert not any("every line that starts with '[' is a keyword line" in a for a in doc["assumptions"])
    clean = S.ibis_inspect(str(IBS))
    assert not any(e["category"] == "malformed" for e in clean["keywords_ignored"])
    assert not any("are not keyword lines" in w for w in clean["warnings"])


def test_malformed_lines_beyond_the_listed_ones_are_counted(src):
    """More malformed lines than ``MAX_MALFORMED_LISTED``: all counted, the first ones' numbers given."""
    n = ibis_parser.MAX_MALFORMED_LISTED + 5
    ibs = _with_malformed(src, "".join(f"[Broken {k}\n" for k in range(n)))
    bad = malformed_lines(ibs)
    doc = S.ibis_inspect(str(ibs))
    check_listing(doc, ibs)
    (e,) = [e for e in doc["keywords_ignored"] if e["category"] == "malformed"]
    listed = ", ".join(str(k) for k in bad[:ibis_parser.MAX_MALFORMED_LISTED])
    assert e["occurrences"] == n == len(bad)
    assert e["reason"].endswith(f"line(s) {listed} (the first {ibis_parser.MAX_MALFORMED_LISTED} of {n})")


# ------------------------------------------------------------------------------------ CLI and MCP

def test_the_cli_inspects(capsys, tmp_path):
    assert cli.main(["si", "ibis", "inspect", str(IBS), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    check_listing(doc, IBS)
    assert cli.main(["si", "ibis", "inspect", str(IBS)]) == 0
    out = capsys.readouterr().out
    assert IBS.name in out and "keywords used" in out and "keywords ignored" in out and DRV8 in out
    assert "[Temperature Range]" in out and "informational" in out
    assert cli.main(["si", "ibis", "inspect", str(tmp_path / "missing.ibs"), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "file_not_found"


def test_the_mcp_tool_is_read_only_and_takes_a_path_or_a_library_name(src, tmp_path):
    import anyio
    from mcp import Client

    from coppernicus.mcp_server import build_server
    from coppernicus.service import Session

    S.import_ibis(src / IBS.name)

    async def main():
        async with Client(build_server(Session(out_dir=tmp_path / "maps")), raise_exceptions=True) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            by_path = await client.call_tool("si_ibis_inspect", {"file": str(IBS)})
            by_name = await client.call_tool("si_ibis_inspect", {"file": IBS.name})
            relative = await client.call_tool("si_ibis_inspect", {"file": os.path.join("sub", IBS.name)})
            return tools, by_path, by_name, relative
    tools, by_path, by_name, relative = anyio.run(main)
    annotations = tools["si_ibis_inspect"].annotations
    assert annotations.read_only_hint is True and annotations.open_world_hint is False
    assert set(tools["si_ibis_inspect"].input_schema["properties"]) == {"file", "sha256"}
    assert not by_path.is_error and by_path.structured_content["from"] == "path"
    assert not by_name.is_error and by_name.structured_content["from"] == "library"
    assert relative.is_error and "absolute" in relative.content[0].text
