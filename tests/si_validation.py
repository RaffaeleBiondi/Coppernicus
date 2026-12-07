"""Row recording for the SI validation table (Task 6.4, spec E4 and E8).

A gate test asks for the ``si_row`` fixture and calls it once per gate, just before the gate's own
assertion, with the number the assertion checks and the limit it checks it against (the same
variables or constants the assertion uses: the call never restates a tolerance and never replaces
an assertion)::

    def test_gate_x(si_row):
        err = ...
        si_row("2.5-crossing", err, bound, case="h 20 ps")
        assert err <= bound

``rule`` says how the number is judged: ``"le"`` (value <= limit, the default), ``"ge"`` (value >=
limit) or ``"info"`` (recorded, not asserted: no limit). A gate with nothing to measure (a refusal,
an exact equality of sets, an exit code) is recorded with no value: its row says whether the test
held. A call inside a loop is one row: the fixture keeps the observation with the least margin
(the largest value / limit for ``"le"``, the largest limit / value for ``"ge"``).

The row's status is the test's own outcome, never a second comparison: the hook below hands the
call phase's report to the fixture, whose teardown writes the rows. A row whose observation broke
its limit while its test passed is written ``inconsistent`` (the call does not mirror the
assertion: ``tools/si_validation_table.py`` refuses such a table). Rows are written only when
:data:`ENV_OUT` names a file (``tools/si_validation_table.py`` sets it); otherwise the fixture
records nothing and costs nothing. A skipped test that uses the fixture writes a skip line, so a row
that vanished because its tool (ngspice, the real Triangle package, the rust mesher) is absent
here is told apart from a row that vanished for any other reason.

Gate ids, their reference, acceptance text and acceptance class live in the registry of
``tools/si_validation_table.py``; this module only records. Synthetic cases and public references
only: a private gate never asks for this fixture.
"""

from __future__ import annotations

import json
import math
import os
from typing import Dict, Optional, Tuple

import pytest

#: The file the rows are appended to, one JSON object per line (set by tools/si_validation_table.py).
ENV_OUT = "COPPERNICUS_SI_VALIDATION_OUT"
RULES = ("le", "ge", "info")
FIXTURE = "si_row"
_REPORTS = pytest.StashKey[Dict[str, pytest.TestReport]]()


def _write(line: Dict) -> None:
    out = os.environ.get(ENV_OUT)
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, sort_keys=True) + "\n")


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    """Keep each phase's report on the item (the fixture's teardown reads the call phase's), and write a
    skip line for a skipped test that uses the fixture (its rows cannot be written: it never ran)."""
    report = yield
    item.stash.setdefault(_REPORTS, {})[report.when] = report
    if (report.skipped and report.when in ("setup", "call") and os.environ.get(ENV_OUT)
            and FIXTURE in getattr(item, "fixturenames", ())):
        reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else str(report.longrepr)
        _write({"nodeid": item.nodeid, "skipped": str(reason)})
    return report


def _margin(value: Optional[float], limit: Optional[float], rule: str) -> float:
    """How close an observation is to its limit: larger is worse (> 1 breaks it)."""
    if value is None or rule == "info":
        return -math.inf if value is None else abs(value)
    if not math.isfinite(value):
        return math.inf
    if rule == "le":
        return value / limit if limit > 0 else (math.inf if value > limit else 0.0)
    return limit / value if value > 0 else (math.inf if value < limit else 0.0)


def _holds(value: Optional[float], limit: Optional[float], rule: str) -> bool:
    if value is None or rule == "info":
        return True
    if not math.isfinite(value):
        return False
    return value <= limit if rule == "le" else value >= limit


class RowRecorder:
    """The fixture's value: call it as ``si_row(gate, value=None, limit=None, case="", rule="le")``."""

    def __init__(self, nodeid: str):
        self.nodeid = nodeid
        self.rows: Dict[Tuple[str, str], Dict] = {}

    def __call__(self, gate: str, value: Optional[float] = None, limit: Optional[float] = None, *,
                 case: str = "", rule: str = "le"):
        if not isinstance(gate, str) or not gate.strip():
            raise ValueError("si_row: a gate id is required")
        if rule not in RULES:
            raise ValueError(f"si_row: rule {rule!r} is not one of {RULES}")
        if value is not None:
            value = float(value)
        if rule == "info":
            limit = None
        elif value is not None:
            if limit is None:
                raise ValueError(f"si_row: gate {gate!r} has a value but no limit (rule {rule!r})")
            limit = float(limit)
        key = (gate, str(case))
        obs = {"value": value, "limit": limit, "rule": rule, "holds": _holds(value, limit, rule)}
        old = self.rows.get(key)
        if old is None:
            self.rows[key] = obs
        else:
            if old["rule"] != rule:
                raise ValueError(f"si_row: gate {gate!r} case {case!r} called with rules {old['rule']} "
                                 f"and {rule}")
            holds = old["holds"] and obs["holds"]
            if _margin(value, limit, rule) > _margin(old["value"], old["limit"], rule):
                self.rows[key] = obs
            self.rows[key]["holds"] = holds
        return value


@pytest.fixture
def si_row(request):
    """Record validation-table rows for this test (see the module docstring)."""
    recorder = RowRecorder(request.node.nodeid)
    yield recorder
    if not os.environ.get(ENV_OUT) or not recorder.rows:
        return
    call = request.node.stash.get(_REPORTS, {}).get("call")
    outcome = "failed" if call is None else call.outcome          # passed, failed or skipped
    for (gate, case), obs in recorder.rows.items():
        _write({"nodeid": recorder.nodeid, "gate": gate, "case": case, "value": obs["value"],
                "limit": obs["limit"], "rule": obs["rule"], "holds": obs["holds"], "outcome": outcome})
