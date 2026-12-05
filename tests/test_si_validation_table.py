"""The generated SI validation table (Task 6.4, spec E4 and E8; ``tools/si_validation_table.py``).

Gates:

* the committed table (between the markers in ``docs/signal-integrity.md``) has a row for every
  registered gate, and every gate of the plans' Gates paragraphs is registered: a row, or listed in
  PENDING (files another task is changing now), PRIVATE (never in a public table) or NOT_A_ROW
  (process gates), each with its reason;
* every registered gate's tests call the ``si_row`` fixture with its id (an AST scan), and every id a
  test records is registered;
* only Task 6.7's ruled failures fail; every "deviation recorded" row names its second reference;
* regenerating the table compares by value with the committed one, each number within its row's own
  limit (never by bytes: floats differ by platform). The default run regenerates a cheap fixed subset
  (two tool-free gate files, seconds) through the tool's own code path; the whole regeneration (every
  gate file and the cross-checks, minutes and about 2.3 GB at its peak) runs with
  ``COPPERNICUS_RELEASE_CHECK=1`` (spec E8: per release), beside the check that PENDING is empty.
"""

from __future__ import annotations

import importlib.util
import os
import re
import sys
from pathlib import Path

import pytest
import si_validation as SV

ROOT = Path(__file__).resolve().parents[1]
RELEASE = os.environ.get("COPPERNICUS_RELEASE_CHECK") == "1"
release_only = pytest.mark.skipif(not RELEASE, reason="release-time check: set COPPERNICUS_RELEASE_CHECK=1")
#: Two tool-free gate files that run in seconds: the default run regenerates their rows.
FAST_FILES = ("tests/test_si_stimulus.py", "tests/test_si_measure.py")
PLANS = (ROOT / "docs/superpowers/plans/2026-12-02-si-0.6-m0-m1.md",
         ROOT / "docs/superpowers/plans/2026-12-03-si-0.6-m2-m6.md")


def _tool():
    if "si_validation_table" in sys.modules:
        return sys.modules["si_validation_table"]
    spec = importlib.util.spec_from_file_location("si_validation_table",
                                                  ROOT / "tools" / "si_validation_table.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["si_validation_table"] = module
    spec.loader.exec_module(module)
    return module


V = _tool()


def _xcheck_statuses():
    sys.path.insert(0, str(ROOT / "tests" / "si_xcheck"))
    try:
        import xcheck_rows
    finally:
        sys.path.pop(0)
    return xcheck_rows


@pytest.fixture(scope="module")
def committed():
    return V.parse(V.DOC.read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------- the registry

def test_registry_is_consistent():
    """Every registered gate's tests call si_row with its id; every id recorded is registered; the gate,
    PENDING, PRIVATE and NOT_A_ROW sets are disjoint; every gate has a reference, an acceptance and a
    known acceptance class."""
    assert V.registry_problems() == []
    for g in V.GATES:
        assert g.reference.strip() and g.acceptance.strip(), g.id
        assert g.cls in V.ACCEPTANCE_CLASSES, (g.id, g.cls)
        assert all((ROOT / f).is_file() for f in g.files), g.id
    for gid, (f, text) in V.PENDING.items():
        assert (ROOT / f).is_file() and text.strip(), gid
    for table in (V.PRIVATE, V.NOT_A_ROW):
        assert all(reason.strip() for reason in table.values())


def _plan_tasks_with_gates():
    """The plans' "### Task ..." sections that have a Gates paragraph, each as the tuple of the task ids its
    heading names ("3.1 leftovers and 3.2: ..." names 3.1 and 3.2)."""
    tasks = set()
    for plan in PLANS:
        for section in re.split(r"(?m)^### Task ", plan.read_text(encoding="utf-8"))[1:]:
            head, body = section.split("\n", 1)
            if re.search(r"(?m)^Gates?\b", body.split("\n## ", 1)[0]):
                ids = re.findall(r"\b(\d\.\w+|[A-Z])\b", head.split(":", 1)[0])
                tasks.add(tuple(ids))
    return tasks


def test_every_plan_task_with_gates_is_registered():
    """Every task of the two SI plans with a Gates paragraph has its gates in the table, PENDING, PRIVATE
    or NOT_A_ROW (by task id; a heading naming two tasks is covered by either)."""
    tasks = _plan_tasks_with_gates()
    assert len(tasks) >= 40 and all(tasks), sorted(tasks)          # the parse found the plans' tasks
    covered = {g.task for g in V.GATES}
    covered |= {gid.split("-", 1)[0] for gid in (*V.PENDING, *V.PRIVATE, *V.NOT_A_ROW)}
    missing = sorted(ids for ids in tasks if not covered & set(ids))
    assert not missing, f"plan tasks with gates but no registry entry: {missing}"


def test_pending_listed():
    """The gates not yet in the table (their files are being changed by the section-merge work), printed
    for the coordinator (run with -s). The release check below fails while this list is not empty."""
    print("\nPENDING (rows after the section-merge merge):")
    for gid, (f, text) in sorted(V.PENDING.items()):
        print(f"  {gid}  ({f}): {text}")
    print(f"PRIVATE (counts in the ledger only): {len(V.PRIVATE)}; NOT_A_ROW (process gates): "
          f"{len(V.NOT_A_ROW)}")


@release_only
def test_release_no_pending_gates():
    """Release-time check: every gate of the plans is a row (PENDING empty)."""
    assert not V.PENDING, f"gates still pending: {sorted(V.PENDING)}"


# -------------------------------------------------------------------------------- the committed table

def test_committed_table_has_every_registered_gate(committed):
    """One row at least per registered gate; ids unique; every gate-test row's gate registered; no
    PENDING, PRIVATE or NOT_A_ROW gate in the table."""
    ids = [r["id"] for r in committed]
    assert len(ids) == len(set(ids)), "duplicate row ids"
    gates = {r["id"].split(" ", 1)[0] for r in committed if r["source"] == V.GATE_SOURCE}
    missing = [g.id for g in V.GATES if g.id not in gates]
    assert not missing, f"registered gates without a row (regenerate the table): {missing}"
    assert gates <= set(V.GATE_BY_ID), sorted(gates - set(V.GATE_BY_ID))
    assert not gates & (set(V.PENDING) | set(V.PRIVATE) | set(V.NOT_A_ROW))


def test_committed_table_columns_take_known_values(committed):
    """Each row's class, source and status come from the documented vocabularies."""
    statuses = set(_xcheck_statuses().STATUSES) | {V.PASS, V.FAIL, V.SKIPPED}
    sources = {V.GATE_SOURCE, "6.7 live", "6.7 recorded", "6.7 static"}
    for r in committed:
        assert r["class"] in V.ACCEPTANCE_CLASSES, r["id"]
        assert r["source"] in sources, r["id"]
        assert r["status"] in statuses, r["id"]
        assert all(r[k.lower()].strip() for k in V.COLUMNS), r["id"]


def test_the_cross_check_rows_are_merged(committed):
    """Task 6.7's rows are in the table with their own class: every recorded and static row, and live
    rows."""
    xr = _xcheck_statuses()
    import json
    recorded = json.loads(xr.RECORDED_FILE.read_text(encoding="utf-8"))["rows"]
    by_id = {r["id"]: r for r in committed}
    for r in xr.STATIC_ROWS:
        assert by_id[r["id"]]["source"] == "6.7 static", r["id"]
    for r in recorded:
        assert by_id[r["id"]]["source"] in ("6.7 recorded", "6.7 live"), r["id"]
    assert any(r["source"] == "6.7 live" for r in committed)


def test_only_the_ruled_failures_fail(committed):
    """A "fail" row is one of Task 6.7's ruled reference-side failures (X1b, X1c on the IBIS corners,
    X2b); any other failing gate is a finding to investigate, never a table entry."""
    unexpected = [r["id"] for r in committed if r["status"] == V.FAIL
                  and not any(p.search(r["id"]) for p in V.EXPECTED_FAIL)]
    assert not unexpected, unexpected


def test_deviation_rows_name_their_second_reference(committed):
    """Spec E4: a reference without a stated accuracy gives a "deviation recorded" row with an
    independent second reference, named in the row."""
    for r in committed:
        if r["status"] == "deviation recorded":
            assert "second reference" in r["reference"], r["id"]


def test_no_private_data_in_the_table(committed):
    """Synthetic cases and public references only: no absolute or home path, no private folder or
    variable name."""
    text = V.render(committed)
    for pattern in (r"/Users/", r"/home/", r"[A-Za-z]:\\\\", "boards_local", "COPPERNICUS_PRIVATE", "~/"):
        assert not re.search(pattern, text), pattern


# ------------------------------------------------------------------------ render, parse and compare

def _row(rid, value, limit, status="pass", unit="V"):
    return {"id": rid, "reference": "ref | with a pipe", "result": f"{V.fmt(value)} {unit}",
            "acceptance": f"≤ {V.fmt(limit)} {unit}: text", "class": V.ANALYTIC, "source": V.GATE_SOURCE,
            "status": status}


def test_render_and_parse_round_trip():
    rows = [_row("2.5-peak h 3 ps", 1.2e-6, 3e-6), {**_row("X1a si-tight CLK nominal", 0.307, 1, unit="%"),
                                                     "source": "6.7 live", "class": V.SPEC}]
    back = V.parse(V.render(rows))
    assert [{k: r[k] for k in back[0]} for r in rows] == back
    assert V.numbers(back[0]) == (1.2e-6, 3e-6)
    assert V.numbers({"result": "ours 41.3 vs KiPI 41.6: 0.628 %", "acceptance": "<= 0.368 % = min(...)"}) \
        == (0.628, 0.368)
    assert V.numbers({"result": "holds", "acceptance": "exact"}) == (None, None)


def test_compare_is_by_value_within_each_rows_limit():
    """A number moved by less than its row's limit passes (platform floats); by more, or a changed status,
    a missing or a new row, fails; a status-only row is noted; a row whose test skipped is noted."""
    old = [_row("a x", 1.0e-6, 3e-6), _row("b", 0.5, 1.0), {**_row("c", 0, 1), "acceptance": "exact",
                                                              "result": "holds"}]
    assert V.compare(old, [_row("a x", 3.9e-6, 3e-6), _row("b", 0.9, 1.0), old[2]])[0] == []
    problems, notes = V.compare(old, [_row("a x", 4.5e-6, 3e-6), _row("b", 0.5, 1.0, "fail"),
                                      _row("d", 1, 2)])
    assert any(p.startswith("a x:") for p in problems)
    assert any(p.startswith("b:") for p in problems)
    assert any(p.startswith("c:") for p in problems)          # vanished
    assert any(p.startswith("d:") for p in problems)          # new
    _, notes = V.compare(old, old)
    assert notes == ["c: status only (pass)"]
    scoped, _ = V.compare(old, [old[0]], scope={"a"})
    assert scoped == []


def test_a_skipped_gate_is_noted_not_failed():
    gate = V.GATES[0]
    nodeid = gate.tests[0] + "[x]"
    old = [{**_row(f"{gate.id} case", 0, 1), "acceptance": "exact", "result": "holds"}]
    new = V.skipped_rows({nodeid: "ngspice not installed"}, [])
    problems, notes = V.compare(old, new, skipped={nodeid: "ngspice not installed"})
    assert problems == [] and notes


def test_the_fixture_keeps_the_least_margin_and_flags_a_call_that_does_not_mirror_its_assertion():
    rec = SV.RowRecorder("tests/x.py::test_y")
    rec("g", 1.0, 4.0)
    rec("g", 2.0, 10.0)          # margin 0.2 < 0.25: the first stays
    rec("g", 3.0, 6.0)           # margin 0.5: kept
    assert rec.rows[("g", "")]["value"] == 3.0 and rec.rows[("g", "")]["holds"]
    rec("h", 0.6, 0.5, rule="ge")
    rec("h", 0.55, 0.5, rule="ge")
    assert rec.rows[("h", "")]["value"] == 0.55
    rec("g", 7.0, 6.0)
    assert not rec.rows[("g", "")]["holds"]
    with pytest.raises(ValueError):
        rec("k", 1.0)            # a value needs its limit
    with pytest.raises(ValueError):
        rec("k", 1.0, 2.0, rule="lt")
    gate = V.GATES[2]
    line = {"nodeid": gate.tests[0], "gate": gate.id, "case": "", "value": 2e-9, "limit": 1e-9, "rule": "le",
            "holds": False, "outcome": "passed"}
    with pytest.raises(ValueError, match="does not mirror"):
        V.gate_rows([line])
    rows, _ = V.gate_rows([{**line, "outcome": "failed"}])
    assert rows[0]["status"] == V.FAIL


# --------------------------------------------------------------------------------------- regenerate

def test_a_gate_test_that_fails_before_its_row_stops_the_regeneration(tmp_path):
    """A gate test that fails before its si_row call records nothing: the run stops instead of writing a
    table where that row is missing or shows the other cases' pass."""
    f = tmp_path / "test_fails_early.py"
    f.write_text("def test_fails_before_its_row():\n    assert False\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="failed without recording its row"):
        V.run_gate_tests([str(f)])


def test_a_fast_subset_regenerates_within_each_rows_limit(committed):
    """Two tool-free gate files regenerated through the tool (one pytest process each, the variable set):
    their rows equal the committed ones by value."""
    rows, skipped = V.regenerate(list(FAST_FILES), xcheck=False, pytest_args=("-p", "no:warnings"))
    scope = {g.id for g in V.GATES if set(g.files) & set(FAST_FILES)}
    assert scope and rows
    problems, _ = V.compare(committed, rows, scope, skipped)
    assert problems == []


@release_only
def test_release_the_whole_table_regenerates_within_each_rows_limit():
    """Release-time check (spec E8, "validation table regenerated and unchanged except intended"): every
    gate file and the cross-checks, compared with the committed table by value."""
    assert V.main(["--check"]) == 0
