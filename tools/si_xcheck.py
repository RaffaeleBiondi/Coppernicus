"""Run the independent cross-checks of SI 0.6 (Task 6.7); write their rows for the validation table (6.4).

    python tools/si_xcheck.py [--out FILE] [--light] [-- PYTEST_ARGS...]

Runs pytest on each module of ``tests/si_xcheck`` in turn (one process each: the heavy ones' memory is not
held together) with ``COPPERNICUS_SI_XCHECK_OUT`` set, so every check that runs records its
row; checks whose tool is absent skip cleanly (ngspice, the real Triangle package, and the dev-only darter
and atlc named by ``COPPERNICUS_XCHECK_DARTER`` / ``_PYBIS`` / ``_DARTER_PYTHON`` and
``COPPERNICUS_XCHECK_ATLC``).
The heavy checks (X4's PEEC plane, the X2b investigation: about 2 GB each) run unless ``--light``. Then adds
the recorded rows (``tests/si_xcheck/recorded_rows.json``: checks whose tool was removed after their run,
class "recorded", status the recorded run's) for every id no live row has, and the static rows (items with
no check to run: their verdict and reason). Each row: ``id``, ``reference``, ``result``, ``acceptance``,
``status`` and ``class`` (live, recorded or static). Writes them as JSON (``--out``, default standard
output) and prints a summary.

A failing check is a row with status "fail", not an error of this tool: exit 0 when pytest ran (whatever
the checks found), 2 when it could not run.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
XCHECK = ROOT / "tests" / "si_xcheck"
OUT_KEYS = ("id", "reference", "result", "acceptance", "status")


def _rows_module():
    sys.path.insert(0, str(XCHECK))
    try:
        import xcheck_rows
    finally:
        sys.path.pop(0)
    return xcheck_rows


def collect(live, recorded, static, check_row):
    """Merge: live rows first, then recorded rows whose id no live row has, then the static rows."""
    rows, seen = [], set()
    for cls, group in (("live", live), ("recorded", recorded), ("static", static)):
        for r in group:
            check_row(r)
            if cls != "live" and r["id"] in seen:
                continue
            seen.add(r["id"])
            out = {**{k: r[k] for k in OUT_KEYS}, "class": cls}
            if cls == "recorded":                      # the verdict of the recorded run, not "recorded"
                out["status"] = r.get("status_at_run", r["status"])
            rows.append(out)
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, help="write the rows here (JSON); default: standard output")
    ap.add_argument("--light", action="store_true", help="skip the heavy checks (about 2 GB each)")
    ap.add_argument("pytest_args", nargs="*", help="extra pytest arguments (after --)")
    args = ap.parse_args(argv)
    xr = _rows_module()
    with tempfile.TemporaryDirectory(prefix="coppernicus-si-xcheck-") as tmp:
        live_file = Path(tmp) / "rows.jsonl"
        env = dict(os.environ)
        env[xr.ENV_OUT] = str(live_file)
        if args.light:
            env.pop(xr.ENV_HEAVY, None)
        else:
            env[xr.ENV_HEAVY] = "1"
        # one pytest process per module, so the heavy ones' memory (about 2 GB each) is not held together
        for module in sorted(XCHECK.glob("test_xcheck_*.py")):
            cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(module),
                   *args.pytest_args]
            proc = subprocess.run(cmd, cwd=ROOT, env=env)
            if proc.returncode not in (0, 1, 5):          # 1: a check failed (a row), 5: nothing selected
                print(f"si_xcheck: pytest could not run {module.name} (exit {proc.returncode})",
                      file=sys.stderr)
                return 2
        live = [json.loads(ln) for ln in live_file.read_text(encoding="utf-8").splitlines()] \
            if live_file.exists() else []
    recorded = json.loads(xr.RECORDED_FILE.read_text(encoding="utf-8"))["rows"]
    rows = collect(live, recorded, xr.STATIC_ROWS, xr.check_row)
    text = json.dumps(rows, indent=1) + "\n"
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    counts = {}
    for r in rows:
        counts[(r["class"], r["status"])] = counts.get((r["class"], r["status"]), 0) + 1
    summary = ", ".join(f"{n} {cls} {st}" for (cls, st), n in sorted(counts.items()))
    print(f"si_xcheck: {len(rows)} rows ({summary})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
