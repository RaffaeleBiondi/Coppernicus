"""The recorded rows of SI Task 6.7 (``recorded_rows.json``): the rows of the cross-checks whose tool was
removed after the run (darter, atlc). Their format, their provenance, and that every synthetic input they
were computed from is still the same (a changed input fails here: the row is stale and must be re-run with
the tool, never edited by hand)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from xcheck_rows import RECORDED, RECORDED_FILE, STATUSES, check_row, sha256_bytes, sha256_file

REPO = Path(__file__).resolve().parents[2]
PROVENANCE = ("tool", "version", "date", "command", "inputs_sha256")
DERIVED = re.compile(r"^(?P<fn>[a-z_0-9]+)\((?P<arg>[^()]*)\)$")


def _doc():
    return json.loads(RECORDED_FILE.read_text(encoding="utf-8"))


def derived_bytes(fn: str, arg: str) -> bytes:
    """The bytes of a derived input ``fn(arg)``, recomputed by the check module that made them."""
    if fn == "darter_input":
        from test_xcheck_x3_darter import darter_input
        return darter_input((REPO / arg).read_text(encoding="utf-8")).encode("utf-8")
    if fn == "atlc_bitmap":
        from test_xcheck_x2c_atlc import bitmap_bytes
        return bitmap_bytes(arg)
    raise KeyError(f"unknown derived input {fn}({arg})")


def test_xcheck_recorded_rows_format():
    doc = _doc()
    assert doc["format"] == 1 and isinstance(doc["rows"], list) and doc["rows"]
    ids = [r["id"] for r in doc["rows"]]
    assert len(ids) == len(set(ids)), "duplicate ids"
    for row in doc["rows"]:
        check_row(row)
        assert row["status"] == RECORDED, row["id"]
        assert row.get("status_at_run") in STATUSES and row["status_at_run"] != RECORDED, row["id"]
        for k in PROVENANCE:
            assert row.get(k), f"{row['id']}: no {k}"
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["date"])
        module = row["command"].split()[0]
        assert (REPO / module).is_file(), f"{row['id']}: the command's module {module} is not in the repo"


def test_xcheck_recorded_rows_have_no_paths():
    text = RECORDED_FILE.read_text(encoding="utf-8")
    for bad in ("/Users/", "/home/", "/private/", "/var/folders", "/tmp/", ":\\\\", "~/"):
        assert bad not in text, bad


@pytest.mark.parametrize("row", _doc()["rows"], ids=lambda r: r["id"])
def test_xcheck_recorded_row_inputs_unchanged(row):
    """Every input sha256 still matches the file in the repo (or the input its module derives from it)."""
    for key, sha in row["inputs_sha256"].items():
        m = DERIVED.match(key)
        if m:
            actual = sha256_bytes(derived_bytes(m["fn"], m["arg"]))
        else:
            path = REPO / key
            assert path.is_file(), f"{row['id']}: input {key} is gone"
            actual = sha256_file(path)
        assert actual == sha, f"{row['id']}: input {key} changed since the recorded run: the row is stale"
