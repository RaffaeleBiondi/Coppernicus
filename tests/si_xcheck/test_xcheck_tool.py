"""``tools/si_xcheck.py``: the merge of live, recorded and static rows (the pytest run is the checks')."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from xcheck_rows import RECORDED, STATIC_ROWS, check_row

TOOL = Path(__file__).resolve().parents[2] / "tools" / "si_xcheck.py"


def _tool():
    spec = importlib.util.spec_from_file_location("si_xcheck_tool", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _row(i, st, **extra):
    return {"id": i, "reference": "r", "result": "x", "acceptance": "a", "status": st, **extra}


def test_xcheck_tool_merges_live_over_recorded():
    tool = _tool()
    live = [_row("X3 a", "deviation recorded", measured={"k": 1})]
    recorded = [_row("X3 a", RECORDED, status_at_run="deviation recorded"),
                _row("X2c b", RECORDED, status_at_run="pass")]
    rows = tool.collect(live, recorded, STATIC_ROWS, check_row)
    by_id = {r["id"]: r for r in rows}
    assert by_id["X3 a"]["class"] == "live" and by_id["X3 a"]["status"] == "deviation recorded"
    assert by_id["X2c b"]["class"] == "recorded" and by_id["X2c b"]["status"] == "pass"
    assert sum(r["class"] == "static" for r in rows) == len(STATIC_ROWS)
    assert all(set(r) == {"id", "reference", "result", "acceptance", "status", "class"} for r in rows)


def test_xcheck_tool_refuses_a_bad_row():
    with pytest.raises(ValueError):
        _tool().collect([_row("X9", "maybe")], [], [], check_row)
