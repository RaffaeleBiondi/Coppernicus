"""X1 (SI Task 6.7): production channels against ngspice (spec A6, D1, D13; plan Task 6.7, X1).

The 0.5 oracle ran ngspice on M0 circuits; Task 2.7 ran the exported example channels with simple drivers
(``test_si_export``) and Task 2.1 its lossy line and T branch against ngspice LTRA lines
(``test_si_build``). Here, on the channels the service builds from the synthetic example board
(``examples/si``, the IBIS example's synthetic file imported into a temporary library, never the user's):

* X1a, the same circuit in another simulator: the IBIS production channel (``si-ibis`` CLK: IBIS driver and
  receiver with their packages, 33 ohm series part, extracted lines) at each corner, and ``si-tight`` CLK,
  exported by ``si_export_spice`` and run in ngspice with its maximum step the native step h. It checks the
  integration of the same IR (its lossy lines are the builder's N lumped R_dc pieces on lossless lines in
  both runs). Acceptance, fixed before the first run: max |native - ngspice| <= 1 % of the corner's swing at
  every native sample of every probe (spec A3; the 0.5 / 2.7 precedent).
* X1b, an independent line model: the same exported netlists with every lossy line of the builder (its
  ``rdc:`` resistors and ``line:`` pieces, regrouped by name; the chain checked) replaced by ONE ngspice LTRA
  distributed RLC line (R = R_dc, L = Z0 * delay, C = delay / Z0, G = 0, LEN = 1; ngspice User's Manual,
  the lossy transmission line LTRA: RLC is one of its supported combinations). It checks the builder's
  lossy-line MODEL. Acceptance, fixed before the first run: <= 1 % of the swing + the largest x^2/(2N) of the
  channel's lines (x = R_dc / (2 Z0), N its pieces: Task 2.1's subsection bound, the test_si_build
  precedent). On these short example lines x is about 1e-4 (the loss is barely exercised: the strong-loss
  cases x = 0.1, 0.5 are test_si_build's).
* X1c, a second line model (added after X1b's first run timed out on four channels; its acceptance, the same
  as X1b's, written down before its first run): each lossy line as ONE ngspice TXL line (R, L, G = 0, C per
  metre, length 1).

First run (2026-12-05, report of Task 6.7): X1a all within; X1b within on si-line, and no result on
si-relaxed and the three IBIS corners (ngspice's LTRA time step collapses on these near-lossless lines:
timeout); X1c within on si-relaxed and si-line, and diverging on the IBIS corners (a TXL instability with the
IBIS driver). Those failures are kept (``X1B_TIMED_OUT``, ``X1C_DIVERGED``: xfail with the reason; the
acceptance unchanged).

The netlists come from the exporter (its grammar check passes on them); the only lines this module adds are
the LTRA element and model lines, each matched by a strict pattern before ngspice runs. ngspice runs as the
oracle runner does (``-b -n``, ASCII raw, an allowlisted environment). Skipped without ``ngspice``.
"""

from __future__ import annotations

import csv
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pytest
from si_ngspice import NGSPICE, TIMEOUT_S, ngspice_env, ngspice_version, read_ascii_raw, run_ngspice
from xcheck_rows import record, status

from coppernicus.engine.si.spice_export import SpiceNetlist, netlist_problems
from coppernicus.ibis_library import ENV_LIBRARY

ROOT = Path(__file__).resolve().parents[2]
SI_EXAMPLES = ROOT / "examples" / "si"
IBS = SI_EXAMPLES / "synthetic_io33.ibs"

#: X1a: max |native - ngspice| / swing (spec A3, 0.5 precedent). Fixed before the first run.
GATE_X1A_SWING = 0.01
#: X1b: max |native - ngspice LTRA| / swing <= this + the channel's subsection bound. Fixed before the
#: first run.
GATE_X1B_SWING = 0.01
GATE_X1C_SWING = 0.01        # X1c (added after X1b's first run; fixed before X1c's first run): as X1b

X1A_CASES = [("si-ibis", "CLK", "typ"), ("si-ibis", "CLK", "min"), ("si-ibis", "CLK", "max"),
             ("si-tight", "CLK", "nominal")]
X1B_CASES = [("si-relaxed", "CLK", "nominal"), ("si-line", "LINE", "nominal"), ("si-ibis", "CLK", "typ"),
             ("si-ibis", "CLK", "min"), ("si-ibis", "CLK", "max")]

#: X1b's first run (2026-12-05) failed on these channels: ngspice's LTRA run did not finish within the
#: oracle's 300 s (investigated: its time step collapses to about 1e-13 s near 18 ns on these near-lossless
#: lines, x about 1e-4; NOCONTROL does not help; a run left 9.5 min reached 18.2 of 25.1 ns). Recorded as
#: failed (a static row), not loosened; not re-run here (20 min of timeouts).
X1B_TIMED_OUT = {("si-relaxed", "CLK", "nominal"), ("si-ibis", "CLK", "typ"), ("si-ibis", "CLK", "min"),
                 ("si-ibis", "CLK", "max")}
X1B_TIMED_OUT_REASON = ("X1b first run 2026-12-05: ngspice LTRA did not finish within 300 s (time step "
                        "collapse on near-lossless lines; investigated); recorded as failed, not re-run")
#: X1c's first run failed on the IBIS channels: ngspice's TXL output diverges from the first edge (the
#: driver's pad swings -73 to +79 V at typ); the same circuit with the builder's lines (X1a) agrees within
#: 0.16 %.
X1C_DIVERGED = {("si-ibis", "CLK", c) for c in ("typ", "min", "max")}
X1C_DIVERGED_REASON = ("X1c first run 2026-12-05: ngspice TXL diverges on the IBIS channels (driver pad -73 "
                       "to +79 V); investigated: reference-side; acceptance kept")
XFAIL_X1B = pytest.mark.xfail(run=False, reason=X1B_TIMED_OUT_REASON)
#: Not strict: the divergence is the reference's and may depend on the ngspice version (CI's apt ngspice is
#: older than the brew ngspice-47 of the first run); a pass elsewhere is reported (XPASS), not an error.
XFAIL_X1C = pytest.mark.xfail(strict=False, reason=X1C_DIVERGED_REASON)


def _params(cases, marked, mark):
    return [pytest.param(*c, id="-".join(c), marks=[mark] if c in marked else []) for c in cases]


needs_ngspice = pytest.mark.skipif(NGSPICE is None,
                                   reason="ngspice is not installed (dev/CI oracle, spec D13)")
pytestmark = needs_ngspice


@pytest.fixture(scope="module")
def solved(tmp_path_factory):
    """{project name: (project path, solve document, temporary folder)}, filled on first use; the synthetic
    .ibs imported into a temporary library and a fresh cache, both for this module only."""
    from coppernicus.service import ibis as service_ibis
    folder = tmp_path_factory.mktemp("xcheck-x1")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(ENV_LIBRARY, str(folder / "library"))
        mp.setenv("COPPERNICUS_CACHE_DIR", str(folder / "cache"))
        service_ibis.import_ibis(IBS)
        yield {"folder": folder, "docs": {}}


def _solve(solved, name, channel):
    from coppernicus.service import si as service
    key = (name, channel)
    if key not in solved["docs"]:
        path = SI_EXAMPLES / f"{name}.coppernicus.yml"
        doc = service.solve_si(path, channel, out_dir=solved["folder"] / f"solve-{name}")
        (ch,) = doc["channels"]
        solved["docs"][key] = (path, ch)
    return solved["docs"][key]


def _export(solved, name, channel, corner):
    from coppernicus.service import si as service
    path, ch = _solve(solved, name, channel)
    kw = {} if corner == "nominal" else {"corner": corner}
    doc = service.si_export_spice(path, channel, solved["folder"] / f"{name}-{channel}-{corner}.cir", **kw)
    text = Path(doc["netlist_file"]).read_text(encoding="ascii")
    return ch, doc, text


def _native(ch, corner):
    """(times, {pin: volts}) of one corner from the solve's waveform CSV."""
    rows = [r for r in csv.DictReader(open(ch["waveform_csv"], encoding="utf-8")) if r["corner"] == corner]
    t = np.array([float(r["time_s"]) for r in rows])
    return t, {p: np.array([float(r[f"{p}_v"]) for r in rows]) for p in ch["probes"]}


def _swing(ch, corner):
    drv = ch["model"]["driver"]
    if drv.get("kind") == "ibis":
        return float(drv["corners"][corner]["swing_v"])
    return float(drv["v_high_v"]) - float(drv["v_low_v"])


def _worst(t, native, vectors, names, swing):
    worst = 0.0
    for pin, v in native.items():
        spice = np.interp(t, vectors["time"], vectors[f"v({names[pin]})"])
        worst = max(worst, float(np.max(np.abs(v - spice))) / swing)
    return worst


# ------------------------------------------------------------------------------------------ X1a


@pytest.mark.parametrize("name,channel,corner", X1A_CASES, ids=[f"{n}-{c}-{k}" for n, c, k in X1A_CASES])
def test_xcheck_x1a_production_channel_in_ngspice(solved, name, channel, corner):
    """X1a: the exported production channel in ngspice (max step h) vs the native waveform: <= 1 % of the
    swing at every native sample of every probe (module docstring)."""
    ch, doc, text = _export(solved, name, channel, corner)
    assert netlist_problems(text) == []
    names = {pin: vector[2:-1] for pin, vector in doc["probes"].items()}
    raw = run_ngspice(SpiceNetlist(text, names, {}, doc["step_s"], doc["stop_s"]))
    t, native = _native(ch, corner)
    assert t[1] - t[0] == pytest.approx(doc["step_s"], rel=1e-9, abs=0.0)
    swing = _swing(ch, corner)
    worst = _worst(t, native, raw.vectors, names, swing)
    version = ngspice_version()
    record({"id": f"X1a {name} {channel} {corner}",
            "reference": f"{version}, the exported netlist (same IR), max step h = {doc['step_s']:.4g} s",
            "result": f"{100 * worst:.4f} % of the swing ({swing:g} V), worst probe and sample",
            "acceptance": f"<= {100 * GATE_X1A_SWING:g} % of the swing (spec A3, 0.5 precedent; fixed before "
                          "the run)",
            "status": status(worst <= GATE_X1A_SWING), "tool": "ngspice", "version": version,
            "measured": {"worst_fraction_of_swing": worst, "swing_v": swing, "step_s": doc["step_s"]}})
    print(f"\nX1a {name}/{channel}/{corner}: {100 * worst:.4f} % of {swing:g} V ({version})")
    assert worst <= GATE_X1A_SWING


# ------------------------------------------------------------------------------------------ X1b

_PIECE = re.compile(r"^([RT])\d+_(rdc|line)_(\w+)_(\d+)$")
_NUM = r"[-+0-9.eE]+"
_LTRA_ELEMENT = re.compile(r"^O\d+_xc \w+ 0 \w+ 0 mxc\d+$")
_LTRA_MODEL = re.compile(rf"^\.model mxc\d+ LTRA R={_NUM} L={_NUM} C={_NUM} G=0 LEN=1$")


def ltra_netlist(text: str):
    """(netlist text with each builder lossy line as one LTRA line, the largest x^2/(2N), the lines' count).

    A builder lossy line is the chain ``rdc:<p>.<k>`` (R, absent when R_dc is 0) then ``line:<p>.<k>`` (T)
    for k = 0..N-1 (``build.lossy_line``); the exporter writes their names as ``R<i>_rdc_<p>_<k>`` and
    ``T<i>_line_<p>_<k>``. Each chain is checked (piece k's T starts where its R ends, piece k+1 starts where
    piece k's T ends, one Z0) and replaced by one LTRA with R = sum of the R, delay = sum of the TD."""
    lines = text.splitlines()
    groups = {}
    for i, ln in enumerate(lines):
        if not ln or ln[0] in "*.+":
            continue
        tok = ln.split()
        m = _PIECE.match(tok[0])
        if not m:
            continue
        kind, prefix, k = m.group(1), m.group(3), int(m.group(4))
        g = groups.setdefault(prefix, {})
        piece = g.setdefault(k, {})
        assert kind not in piece, f"two {kind} for piece {k} of line {prefix}"
        piece[kind] = (i, tok)
    drop, new_lines, bound = set(), [], 0.0
    for n_line, (prefix, g) in enumerate(sorted(groups.items())):
        ks = sorted(g)
        assert ks == list(range(len(ks))), f"line {prefix}: pieces {ks}"
        r_total, td_total, z0s, start, cur = 0.0, 0.0, set(), None, None
        for k in ks:
            p = g[k]
            assert "T" in p, f"line {prefix} piece {k} has no T"
            if "R" in p:
                i, (_, a, b, val) = p["R"][0], p["R"][1]
                assert cur is None or a == cur, f"line {prefix} piece {k}: R starts at {a}, not {cur}"
                start = a if start is None else start
                r_total += float(val)
                cur = b
                drop.add(i)
            i, tok = p["T"]
            _, a, ga, b, gb, z0, td = tok
            assert ga == gb == "0" and z0.startswith("Z0=") and td.startswith("TD="), tok
            assert cur is None or a == cur, f"line {prefix} piece {k}: T starts at {a}, not {cur}"
            start = a if start is None else start
            z0s.add(float(z0[3:]))
            td_total += float(td[3:])
            cur = b
            drop.add(i)
        assert len(z0s) == 1, f"line {prefix}: Z0 {sorted(z0s)}"
        (z0,) = z0s
        x = r_total / (2.0 * z0)
        bound = max(bound, x * x / (2.0 * len(ks)))
        new_lines.append(f"O{n_line}_xc {start} 0 {cur} 0 mxc{n_line}")
        new_lines.append(f".model mxc{n_line} LTRA R={r_total:.15g} L={z0 * td_total:.15g} "
                         f"C={td_total / z0:.15g} G=0 LEN=1")
    for ln in new_lines:
        assert _LTRA_ELEMENT.match(ln) or _LTRA_MODEL.match(ln), ln
    out, placed = [], False
    for i, ln in enumerate(lines):
        if i in drop:
            continue
        if ln.startswith(".tran") and not placed:
            out.extend(new_lines)
            placed = True
        out.append(ln)
    assert placed and len(groups) >= 1
    return "\n".join(out) + "\n", bound, len(groups)


_TXL_ELEMENT = re.compile(r"^Y\d+_xc \w+ 0 \w+ 0 mxc\d+$")
_TXL_MODEL = re.compile(rf"^\.model mxc\d+ txl R={_NUM} L={_NUM} G=0 C={_NUM} length=1$")


def txl_netlist(text: str):
    """X1c: :func:`ltra_netlist`'s regrouping, each line written as ONE ngspice TXL line (the single lossy
    transmission line, R L G C per metre and its length: ``Y... a 0 b 0 m`` with ``.model m txl R= L= G=0
    C= length=1``) instead of LTRA, the same R, L, C."""
    ltra, bound, n = ltra_netlist(text)
    out = []
    for ln in ltra.splitlines():
        if _LTRA_ELEMENT.match(ln):
            ln = "Y" + ln[1:]
        elif _LTRA_MODEL.match(ln):
            m = re.match(r"^\.model (mxc\d+) LTRA R=(\S+) L=(\S+) C=(\S+) G=0 LEN=1$", ln)
            name, r, ell, c = m.groups()
            ln = f".model {name} txl R={r} L={ell} G=0 C={c} length=1"
        out.append(ln)
    for ln in out:
        assert not (_LTRA_ELEMENT.match(ln) or _LTRA_MODEL.match(ln)), ln
    return "\n".join(out) + "\n", bound, n


def _run_ltra(text: str):
    """Run a netlist of the exporter's grammar plus this module's LTRA or TXL lines (checked) in ngspice, as
    the oracle runner does; returns the vectors by name."""
    added = (_LTRA_ELEMENT, _LTRA_MODEL, _TXL_ELEMENT, _TXL_MODEL)
    others = [ln for ln in text.splitlines() if not any(p.match(ln) for p in added)]
    assert netlist_problems("\n".join(others) + "\n") == []
    with tempfile.TemporaryDirectory(prefix="coppernicus-xcheck-ltra-") as tmp:
        folder = Path(tmp)
        (folder / "circuit.cir").write_text(text, encoding="ascii")
        proc = subprocess.run([NGSPICE, "-b", "-n", "-r", "out.raw", "circuit.cir"], cwd=folder,
                              env=ngspice_env(), capture_output=True, text=True, timeout=TIMEOUT_S)
        log = proc.stdout + proc.stderr
        assert proc.returncode == 0 and (folder / "out.raw").exists(), log[-3000:]
        names, data = read_ascii_raw(folder / "out.raw")
    return {n: data[:, j] for j, n in enumerate(names)}


@pytest.mark.parametrize("name,channel,corner", _params(X1B_CASES, X1B_TIMED_OUT, XFAIL_X1B))
def test_xcheck_x1b_production_channel_with_ltra_lines(solved, name, channel, corner):
    """X1b: the production channel with its lossy lines as ngspice LTRA lines vs the native waveform: <= 1 %
    of the swing + the channel's subsection bound (module docstring)."""
    ch, doc, text = _export(solved, name, channel, corner)
    ltra, bound, n_lines = ltra_netlist(text)
    names = {pin: vector[2:-1] for pin, vector in doc["probes"].items()}
    vectors = _run_ltra(ltra)
    t, native = _native(ch, corner)
    swing = _swing(ch, corner)
    worst = _worst(t, native, vectors, names, swing)
    gate = GATE_X1B_SWING + bound
    version = ngspice_version()
    record({"id": f"X1b {name} {channel} {corner}",
            "reference": f"{version}, LTRA distributed RLC lines ({n_lines}) in place of the builder's lossy "
                         f"lines, the rest of the exported netlist unchanged",
            "result": f"{100 * worst:.4f} % of the swing ({swing:g} V), worst probe and sample",
            "acceptance": f"<= {100 * GATE_X1B_SWING:g} % of the swing + subsection bound "
                          f"{100 * bound:.3g} % (Task 2.1; fixed before the run)",
            "status": status(worst <= gate), "tool": "ngspice", "version": version,
            "measured": {"worst_fraction_of_swing": worst, "subsection_bound": bound, "lines": n_lines,
                         "swing_v": swing}})
    print(f"\nX1b {name}/{channel}/{corner}: {100 * worst:.4f} % of {swing:g} V, gate "
          f"{100 * gate:.4f} % ({n_lines} LTRA lines, bound {bound:.3g}; {version})")
    assert worst <= gate


@pytest.mark.parametrize("name,channel,corner", _params(X1B_CASES, X1C_DIVERGED, XFAIL_X1C))
def test_xcheck_x1c_production_channel_with_txl_lines(solved, name, channel, corner):
    """X1c (added after X1b's first run timed out on four channels; acceptance fixed before X1c's first run,
    report section 2): X1b with each lossy line as ONE ngspice TXL line: <= 1 % of the swing + the channel's
    subsection bound."""
    ch, doc, text = _export(solved, name, channel, corner)
    txl, bound, n_lines = txl_netlist(text)
    names = {pin: vector[2:-1] for pin, vector in doc["probes"].items()}
    vectors = _run_ltra(txl)
    t, native = _native(ch, corner)
    swing = _swing(ch, corner)
    worst = _worst(t, native, vectors, names, swing)
    gate = GATE_X1C_SWING + bound
    version = ngspice_version()
    record({"id": f"X1c {name} {channel} {corner}",
            "reference": f"{version}, TXL single lossy lines ({n_lines}) in place of the builder's lossy "
                         f"lines, the rest of the exported netlist unchanged",
            "result": f"{100 * worst:.4f} % of the swing ({swing:g} V), worst probe and sample",
            "acceptance": f"<= {100 * GATE_X1C_SWING:g} % of the swing + subsection bound "
                          f"{100 * bound:.3g} % (as X1b; fixed before the run)",
            "status": status(worst <= gate), "tool": "ngspice", "version": version,
            "measured": {"worst_fraction_of_swing": worst, "subsection_bound": bound, "lines": n_lines,
                         "swing_v": swing}})
    print(f"\nX1c {name}/{channel}/{corner}: {100 * worst:.4f} % of {swing:g} V, gate "
          f"{100 * gate:.4f} % ({n_lines} TXL lines, bound {bound:.3g}; {version})")
    assert worst <= gate


def test_xcheck_x1c_txl_lines_replace_the_ltra_ones():
    text = "\n".join([
        "* t", "R1_rdc_a_0 n1 n2 1", "T2_line_a_0 n2 0 n3 0 Z0=50 TD=1e-10", "R5_load n3 0 50",
        ".tran 1e-12 1e-9 0 1e-12", ".end"])
    out, bound, n = txl_netlist(text)
    assert n == 1 and "Y0_xc n1 0 n3 0 mxc0" in out
    assert ".model mxc0 txl R=1 L=5e-09 G=0 C=2e-12 length=1" in out
    assert "LTRA" not in out and "O0_xc" not in out


def test_xcheck_x1b_regrouping_finds_the_builder_lines():
    """The regrouping of a builder lossy line (two pieces, R_dc split) into one LTRA: the chain's ends,
    R_dc summed, L and C from Z0 and the summed delay; a broken chain is refused."""
    text = "\n".join([
        "* t", "R1_rdc_a_0 n1 n2 1", "T2_line_a_0 n2 0 n3 0 Z0=50 TD=1e-10",
        "R3_rdc_a_1 n3 n4 1", "T4_line_a_1 n4 0 n5 0 Z0=50 TD=1e-10", "R5_load n5 0 50",
        ".tran 1e-12 1e-9 0 1e-12", ".end"])
    out, bound, n = ltra_netlist(text)
    assert n == 1 and "O0_xc n1 0 n5 0 mxc0" in out
    assert ".model mxc0 LTRA R=2 L=1e-08 C=4e-12 G=0 LEN=1" in out
    assert bound == pytest.approx((2 / 100) ** 2 / 4, rel=1e-12)
    assert "R5_load n5 0 50" in out and "T2_" not in out and "R3_" not in out
    with pytest.raises(AssertionError):
        ltra_netlist(text.replace("R3_rdc_a_1 n3 n4 1", "R3_rdc_a_1 n9 n4 1"))
