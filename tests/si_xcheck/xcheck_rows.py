"""Rows of the independent cross-checks (SI Task 6.7) for Task 6.4's validation table.

A row is a dict with the keys of :data:`ROW_KEYS`: ``id`` (e.g. "X1a si-ibis CLK typ"), ``reference`` (the
independent tool or text, with its version), ``result`` (the measured number, with its unit), ``acceptance``
(the number fixed before the check's first run and where it comes from), ``status`` (one of
:data:`STATUSES`). Optional keys carry provenance (``tool``, ``version``, ``date``, ``command``,
``inputs_sha256``) and the raw numbers (``measured``).

Each check module of this folder computes its numbers, records its row through :func:`record`, then asserts
(a failing check records ``status`` "fail" before its assertion fails). :func:`record` appends one JSON line
to the file named by :data:`ENV_OUT` when it is set (``tools/si_xcheck.py`` sets it); without it nothing
is written. Rows of checks whose tool is removed after the run (atlc, darter) are kept in
``recorded_rows.json`` (status "recorded", their run's status in ``status_at_run``, with their provenance;
the format and the inputs' sha256 are tested by ``test_xcheck_recorded_rows.py``); :data:`STATIC_ROWS`
are the items with no check to run (their verdict and reason). Synthetic inputs and public references only:
no board, vendor model or path in a row.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Dict, List

ENV_OUT = "COPPERNICUS_SI_XCHECK_OUT"
#: Set to run the heavy checks and investigations (about 1-2 GB each; ``tools/si_xcheck.py`` sets it).
ENV_HEAVY = "COPPERNICUS_XCHECK_HEAVY"
ROW_KEYS = ("id", "reference", "result", "acceptance", "status")
PASS, FAIL = "pass", "fail"
DEVIATION = "deviation recorded"
RECORDED = "recorded"
UNVERIFIED = "UNVERIFIED"
NOT_FEASIBLE = "no feasible cross-check in 0.6"
DONE_ELSEWHERE = "gated elsewhere"
STATUSES = (PASS, FAIL, DEVIATION, RECORDED, UNVERIFIED, NOT_FEASIBLE, DONE_ELSEWHERE)
HERE = Path(__file__).resolve().parent
RECORDED_FILE = HERE / "recorded_rows.json"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_row(row: Dict) -> None:
    """A row has every key of :data:`ROW_KEYS` as a non-empty string and a known status."""
    missing = [k for k in ROW_KEYS if not isinstance(row.get(k), str) or not row[k].strip()]
    if missing:
        raise ValueError(f"row {row.get('id')!r}: missing or empty {missing}")
    if row["status"] not in STATUSES:
        raise ValueError(f"row {row['id']!r}: unknown status {row['status']!r}")


def record(row: Dict) -> Dict:
    """Check ``row`` and append it as one JSON line to the file named by :data:`ENV_OUT` (when set)."""
    check_row(row)
    out = os.environ.get(ENV_OUT)
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    return row


def status(ok: bool) -> str:
    return PASS if ok else FAIL


def kipi_version() -> str:
    """The running KiPI's version, from its package metadata: the version a KiPI row names (the rows follow
    the KiPI the environment runs, never a version written in the test)."""
    from importlib.metadata import version
    return version("kipi")


#: Items with no check to run (the feasibility verdicts of Task 6.7, step 1).
STATIC_ROWS: List[Dict] = [
    {"id": "X1 lattice, coupled lines, IBIS driver into fixtures, example channels, lossy line, T branch",
     "reference": "ngspice (CI oracle job)",
     "result": "see the rows of test_si_ngspice_oracle, test_si_export and test_si_build",
     "acceptance": "1 % of the swing (+ the subsection bound for the LTRA cases), fixed in M0/M2",
     "status": DONE_ELSEWHERE},
    *[{"id": f"X1b {name} CLK {corner}",
       "reference": "ngspice-47, LTRA distributed RLC lines in place of the builder's lossy lines",
       "result": "no result: the ngspice LTRA run did not finish within the oracle's 300 s (first run "
                 "2026-12-05; investigated: time step collapse to about 1e-13 s near 18 ns on these "
                 "near-lossless lines; NOCONTROL does not help); not re-run (xfail, run=False)",
       "acceptance": "<= 1 % of the swing + subsection bound (fixed before the run)", "status": FAIL}
      for name, corner in (("si-relaxed", "nominal"), ("si-ibis", "typ"), ("si-ibis", "min"),
                           ("si-ibis", "max"))],
    {"id": "X2a extraction vs LordOfTheOhms",
     "reference": "LordOfTheOhms validated numbers and its FD reference (ported to tests/si_refs in M1)",
     "result": "see the M1 rows (test_si_refs, test_si_xsection_accuracy)",
     "acceptance": "the M1 gates", "status": DONE_ELSEWHERE},
    {"id": "X3' IBIS driver vs KiCad KIBIS",
     "reference": "KiCad 10.0.5 (installed, read-only)",
     "result": "not run: kicad-cli has no simulation command; the IBIS expansion lives in the GUI simulator",
     "acceptance": "n/a", "status": NOT_FEASIBLE},
    {"id": "X5 via pi closed forms (J&G [7.9] L, [7.6] C)",
     "reference": "openEMS (GPL-3.0), not installed",
     "result": "not run: no Homebrew core formula, the tap formula documented as broken; a source build "
               "(boost, CGAL, VTK, HDF5, fparser, CSXCAD) exceeds the 3 GB / 20 min envelope; Johnson calls "
               "[7.6] crude (within an order of magnitude) and [7.9] a gross approximation",
     "acceptance": "n/a: the closed forms stay labelled with their validity limits", "status": NOT_FEASIBLE},
    {"id": "X6 material defaults (eps_r, tan_d of mask and laminates, copper resistivity)",
     "reference": "the cited documents (not solver-checkable)",
     "result": "not read at the source in 0.6",
     "acceptance": "verified against the cited text, else UNVERIFIED", "status": UNVERIFIED},
    {"id": "X7 PRBS7 x^7 + x^6 + 1 citation",
     "reference": "ITU-T O.150 (05/96) has no 127-bit sequence (sections 5.1-5.8: 2^9-1 .. 2^31-1)",
     "result": "no standard text found for PRBS7; the sequence itself is checked against scipy "
               "(row X7 PRBS7)",
     "acceptance": "verified against a standard's text, else UNVERIFIED", "status": UNVERIFIED},
]
