"""X3 (SI Task 6.7): our IBIS Ku/Kd switching coefficients against darter's (plan Task 6.7, X3; spec A6).

darter (Russ Dill, GPL-2.0-or-later, https://github.com/russdill/darter) with pybis (LGPL-2.1,
https://github.com/russdill/pybis) turns an IBIS file into ngspice subcircuits; its Python part solves, at
every time point of the union of an edge's two waveform tables, the 2x2 system
Kpu*Ipu(puref - V) + Kpd*Ipd(V - pdref) = (V_fixture - V)/R_fixture - I_gc - I_pc - C dV/dt for both fixtures
(darter.py ``fixture``; V from a cubic interpolation of the table, dV/dt by ``scipy.misc.derivative``,
C = C_comp + C_fixture, C_comp as pybis ``Range.inv``: the min corner takes the larger value, IBIS 8.0
section 9's conservative pairing, as ours). Ours (``engine/si/ibis/driver.py``) solves the same KCL on a
refined grid of the same tables (linear interpolation, its own derivative). The GPL code is RUN, never
copied: the checkout and an interpreter are named by environment variables, the test only reads darter's
output as data.

What runs, and its limits (the feasibility verdict "works with limits"):

* darter's SPICE subcircuits (``ibis_*.inc``) are generated from gEDA schematics by ``gnetlist-legacy``,
  not available here. darter reads them as ``string.Template`` texts and substitutes its tables into them:
  this test writes its own templates into a temporary folder (empty ones, and ``ibis_output.inc`` holding
  only ``$Rising_kpu_typ``-style placeholders), so darter's output carries its own Kpu/Kpd tables and
  nothing else. darter is run with that folder as its working directory and ``sys.path[0]`` empty, so its
  ``include()`` reads the templates from there (``python -c`` + ``runpy.run_path``).
* Input: a semantically equivalent copy of our synthetic file (:func:`darter_input`): the text before
  ``[Comment Char]`` (pybis 67bc053 raises on that keyword, ``str.startsWith``), without the two [Pin] rows of
  the ramp-only model SYN_LVC33_DRV8 (darter raises on a model without waveforms), then ``[End]``. The model
  compared, SYN_LVC33_DRV12, is unchanged.
* No V-T from darter's K (it would need our own circuit around it; X1 covers the circuit).

Row class (coordinator, 2026-12-05): darter states no accuracy, so the rows are "deviation recorded" with the
synthetic file's generator as the second reference (``tests/si_refs/ibis_truth``, Ku_true/Kd_true). Recorded
per corner and edge, over Ku and Kd, at darter's time points (ours interpolated linearly): max |K_ours -
K_darter|, max |K_darter - K_true|, max |K_ours - K_true| (the last gated at 2 % of full scale in 0.4b
(b)(2)). No sign or scale mapping (both solve the same equations with the file's tables).

Environment (all three, else skipped): ``COPPERNICUS_XCHECK_DARTER`` (the darter checkout: darter.py),
``COPPERNICUS_XCHECK_PYBIS`` (the pybis checkout: pybis.py), ``COPPERNICUS_XCHECK_DARTER_PYTHON`` (an
interpreter with numpy < 2, scipy < 1.12 for ``scipy.misc.derivative``, pyparsing). The run of 2026-12-05:
darter 61afe09, pybis 67bc053, CPython 3.12, numpy 1.26.4, scipy 1.11.4, pyparsing 3.3.3; its rows are in
``recorded_rows.json`` (the tools are removed after the run).
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pytest
from si_refs import ibis_truth as it
from xcheck_rows import DEVIATION, record, sha256_bytes, sha256_file

from coppernicus.engine.si.ibis import index_ibis_file
from coppernicus.engine.si.ibis.driver import driver_model

ENV_DARTER = "COPPERNICUS_XCHECK_DARTER"
ENV_PYBIS = "COPPERNICUS_XCHECK_PYBIS"
ENV_PYTHON = "COPPERNICUS_XCHECK_DARTER_PYTHON"
IBS = it.DATA_DIR / it.IBS_FILE_NAME
TRUTH = it.MODELS[it.MODEL_WAVEFORMS]
TABLES = [f"{e}_{k}_{c}" for e in ("Rising", "Falling") for k in ("kpu", "kpd") for c in it.CORNERS]
EMPTY_TEMPLATES = ("ibis_buffer", "ibis_input", "ibis_output_pullup", "ibis_output_pulldown", "ibis_vmeas",
                   "ibis_buffer_diff", "ibis_input_diff", "ibis_diff_vmeas", "ibis_terminator", "ibis_pkg",
                   "ibis_model_spec", "ibis_model_spec_s", "ibis_model_spec_d", "ibis_model_spec_ampl",
                   "ibis_model_spec_area", "ibis_dynamic_clamp")
TIMEOUT_S = 600


def darter_input(text: str) -> str:
    """Our synthetic .ibs as darter's input (module docstring): before ``[Comment Char]``, without the [Pin]
    rows of the ramp-only model, then ``[End]``. Every line kept is unchanged."""
    head = text.split("[Comment Char]", 1)[0]
    kept = [ln for ln in head.splitlines() if not re.match(rf"^\S+\s+\S+\s+{it.MODEL_RAMP_ONLY}\b", ln)]
    return "\n".join(kept) + "\n[End]\n"


def _tools():
    paths = {k: os.environ.get(k) for k in (ENV_DARTER, ENV_PYBIS, ENV_PYTHON)}
    if not all(paths.values()):
        return None
    darter = Path(paths[ENV_DARTER]) / "darter.py"
    pybis = Path(paths[ENV_PYBIS]) / "pybis.py"
    python = Path(paths[ENV_PYTHON])
    if not (darter.is_file() and pybis.is_file() and python.is_file()):
        return None
    return darter, pybis.parent, python


needs_darter = pytest.mark.skipif(
    _tools() is None, reason=f"darter is not set up ({ENV_DARTER}, {ENV_PYBIS} and {ENV_PYTHON}; dev-only "
                             "cross-check: its rows are in recorded_rows.json)")


def run_darter(darter: Path, pybis_dir: Path, python: Path, ibs_text: str) -> str:
    """darter's .lib for ``ibs_text`` (module docstring), as text."""
    with tempfile.TemporaryDirectory(prefix="coppernicus-xcheck-darter-") as tmp:
        folder = Path(tmp)
        for name in EMPTY_TEMPLATES:
            (folder / f"{name}.inc").write_text("", encoding="utf-8")
        dump = [f"* XCHECK {t}${t}" for t in TABLES] + ["* XCHECK END"]
        (folder / "ibis_output.inc").write_text("\n".join(dump) + "\n", encoding="utf-8")
        (folder / "in.ibs").write_text(ibs_text, encoding="utf-8")
        code = ("import runpy, sys; sys.path[0] = ''; sys.argv = ['darter.py', 'in.ibs', 'out.lib']; "
                f"runpy.run_path({str(darter)!r}, run_name='__main__')")
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(pybis_dir), "HOME": str(folder)}
        proc = subprocess.run([str(python), "-c", code], cwd=folder, env=env, capture_output=True, text=True,
                              timeout=TIMEOUT_S)
        assert proc.returncode == 0, (proc.stdout + proc.stderr)[-3000:]
        return (folder / "out.lib").read_text(encoding="utf-8")


def parse_tables(lib: str) -> dict:
    """{table name: (times, values)} from the dump template's lines in darter's output."""
    tables, cur = {}, None
    for ln in lib.splitlines():
        if ln.startswith("* XCHECK "):
            name = ln[len("* XCHECK "):].strip()
            cur = None if name == "END" else tables.setdefault(name, ([], []))
        elif cur is not None and ln.startswith("+") and "," in ln:
            _, t, v = [x.strip() for x in ln.lstrip("+").split(",")]
            cur[0].append(float(t))
            cur[1].append(float(v))
    return {k: (np.array(t), np.array(v)) for k, (t, v) in tables.items()}


@pytest.fixture(scope="module")
def darter_tables():
    darter, pybis_dir, python = _tools()
    text = IBS.read_text(encoding="utf-8")
    src = darter_input(text)
    lib = run_darter(darter, pybis_dir, python, src)
    tables = parse_tables(lib)
    return tables, {"ibs_sha256": sha256_file(IBS), "darter_input_sha256": sha256_bytes(src.encode("utf-8"))}


def test_xcheck_x3_darter_input_keeps_the_model():
    """The darter input drops only [Comment Char] onwards and the ramp-only model's pin rows: every kept line
    is the file's, and the compared model's whole text is there."""
    text = IBS.read_text(encoding="utf-8")
    src = darter_input(text)
    lines = text.splitlines()
    for ln in src.splitlines()[:-1]:
        assert ln in lines
    start = text.index(f"[Model]          {it.MODEL_WAVEFORMS}")
    model = text[start:text.index("[Comment Char]")]
    assert model in src
    assert it.MODEL_RAMP_ONLY not in src


@needs_darter
@pytest.mark.parametrize("corner", it.CORNERS)
def test_xcheck_x3_ku_kd_vs_darter(darter_tables, corner):
    """X3: Ku/Kd of SYN_LVC33_DRV12 at ``corner``, both edges, ours vs darter vs the truth (deviation
    recorded; module docstring). Asserted: darter's 12 tables complete and finite; the numbers are
    recorded."""
    tables, sha = darter_tables
    assert sorted(tables) == sorted(TABLES)
    model = driver_model(index_ibis_file(IBS).parse_model(it.MODEL_WAVEFORMS), corner)
    for edge in it.EDGES:
        sw = model.rising if edge == "rising" else model.falling
        e = edge.capitalize()
        t_d, kpu = tables[f"{e}_kpu_{corner}"]
        t_d2, kpd = tables[f"{e}_kpd_{corner}"]
        assert np.array_equal(t_d, t_d2) and len(t_d) > 100
        assert np.all(np.isfinite(kpu)) and np.all(np.isfinite(kpd))
        t = t_d - sw.table_t0_s                          # darter: table time; ours: time since the stimulus
        inside = (t >= sw.times_s[0]) & (t <= sw.times_s[-1])
        t, kpu, kpd = t[inside], kpu[inside], kpd[inside]
        ku_o, kd_o = np.interp(t, sw.times_s, sw.ku), np.interp(t, sw.times_s, sw.kd)
        ku_t, kd_t = TRUTH.ku(t, edge, corner), TRUTH.kd(t, edge, corner)
        d_od = max(np.abs(ku_o - kpu).max(), np.abs(kd_o - kpd).max())
        d_dt = max(np.abs(kpu - ku_t).max(), np.abs(kpd - kd_t).max())
        d_ot = max(np.abs(ku_o - ku_t).max(), np.abs(kd_o - kd_t).max())
        record({"id": f"X3 Ku/Kd vs darter {corner} {edge}",
                "reference": "darter 61afe09 + pybis 67bc053 (Python Ku/Kd extraction, run in a temporary "
                             "venv); second reference: ibis_truth Ku_true/Kd_true",
                "result": f"max |K_ours - K_darter| {d_od:.2e}; |K_darter - K_true| {d_dt:.2e}; |K_ours - "
                          f"K_true| {d_ot:.2e} (full scale 1; {int(inside.sum())} points)",
                "acceptance": "deviation recorded (darter states no accuracy; coordinator 2026-12-05)",
                "status": DEVIATION, "tool": "darter", "inputs_sha256": sha,
                "measured": {"ours_vs_darter": float(d_od), "darter_vs_truth": float(d_dt),
                             "ours_vs_truth": float(d_ot), "points": int(inside.sum())}})
        print(f"\nX3 {corner} {edge}: |o-d| {d_od:.4e}  |d-t| {d_dt:.4e}  |o-t| {d_ot:.4e}  "
              f"({int(inside.sum())} points)")
