"""X2c (SI Task 6.7): our cross-section extractor against atlc, an open finite-difference 2D solver (plan
Task 6.7, X2c; spec A6).

atlc 4.6.1 (Dr David Kirkby, GPL-2.0; https://atlc.sourceforge.net, built from the Debian pool's original
tarball; run, never copied) solves Laplace's equation by finite differences on a bitmap: each pixel is a node,
pure red is the conductor at 1 V, pure green 0 V, any other colour a dielectric (``-d rrggbb=Er`` for colours
it does not predefine); it prints Zo, C, L and the effective permittivity. Its stated accuracy (docs,
FAQ and accuracy pages): one dielectric, "errors of less than 0.3 % are typical, and largest error ever
recorded is under 1 %"; two dielectrics, up to 1.679 % (its dual-dielectric coax table); open structures are
"not properly evaluated", so only CLOSED cases are compared, with the same box on both sides.

The bitmaps are written here (:func:`bitmap_bytes`, deterministic: their sha256 are in the recorded rows) with
atlc's own pixel convention (its generators: a dimension of n pixels is n cells, a dielectric layer of h
pixels is h rows above the green border): pixel p, every dimension an integer number of pixels, the shield's
inner faces the green border's inner edges. Ours (``xsection_accuracy.extract``) gets the same interior: the
shield as four 0 V walls whose inner faces are the box, inside a slightly larger domain (the field between
the walls and the domain's edge is zero: both are at 0 V).

Cases: a closed homogeneous stripline (box 2.0 x 0.4 mm, er 4.2 throughout, trace 0.2 x 0.035 mm centred)
and a shielded microstrip (box 3.0 x 1.2 mm, substrate 0.2 mm er 4.5 on the floor, trace 0.3 x 0.035 mm on
it, air above). atlc runs at pixel p and p/2.

Acceptance (fixed before the first run; report section 2): Z0 |ours - atlc(p/2)| / atlc(p/2) <= 1 % + e_ours
(stripline, atlc's single-dielectric statement) or <= 1.7 % + e_ours (shielded microstrip, its largest
recorded two-dielectric error), e_ours our discretisation estimate; if atlc's own change from p to p/2
exceeds that stated accuracy (1 %, 1.7 %), the row is "deviation recorded" (atlc not resolved there). C, L
and eps_eff recorded.

Environment: ``COPPERNICUS_XCHECK_ATLC`` names the atlc executable (else skipped: a dev-only check; the tool
is removed after the run and its rows are in ``recorded_rows.json``).
"""

from __future__ import annotations

import os
import re
import struct
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pytest
from xcheck_rows import DEVIATION, record, sha256_bytes, status

ENV_ATLC = "COPPERNICUS_XCHECK_ATLC"
TIMEOUT_S = 1800
WALL_MM = 0.05                       # our shield walls' thickness (outside the box: no field there)
ATLC_BORDER_PX = 5                   # the green border atlc's generators draw

#: Acceptance (fixed before the first run): atlc's stated accuracy per case.
ATLC_ACC = {"stripline": 0.01, "shielded-microstrip": 0.017}


@dataclass(frozen=True)
class Case:
    """A closed cut: the box interior (width, height) with its floor at z = 0 and its centre at x = 0, the
    trace (width, thickness, bottom z), the substrate (height, er; height = box height for a homogeneous
    fill) and air (er 1) above it; the base pixel p."""
    name: str
    box_w: float
    box_h: float
    trace_w: float
    trace_t: float
    trace_z: float
    sub_h: float
    sub_er: float
    pixel: float


CASES = {
    "stripline": Case("stripline", 2.0, 0.4, 0.2, 0.035, 0.1825, 0.4, 4.2, 0.0025),
    "shielded-microstrip": Case("shielded-microstrip", 3.0, 1.2, 0.3, 0.035, 0.2, 0.2, 4.5, 0.005),
}
COLOUR_SUB = (0x12, 0x34, 0x56)      # the substrate's colour (defined with -d; not one atlc predefines)


def _px(value_mm: float, p: float) -> int:
    n = value_mm / p
    if abs(n - round(n)) > 1e-6:
        raise ValueError(f"{value_mm} mm is not a whole number of {p} mm pixels")
    return int(round(n))


def bitmap_rows(case: Case, p: float):
    """The image as rows of (r, g, b), top row first, atlc's pixel convention (module docstring)."""
    b = ATLC_BORDER_PX
    nw, nh = _px(case.box_w, p), _px(case.box_h, p)
    tw, tt, tz, sh = _px(case.trace_w, p), _px(case.trace_t, p), _px(case.trace_z, p), _px(case.sub_h, p)
    if (nw - tw) % 2:
        raise ValueError("the trace cannot be centred on whole pixels")
    x0 = (nw - tw) // 2
    width, height = nw + 2 * b, nh + 2 * b
    rows = []
    for jj in range(height):                     # jj: from the top of the image
        j = height - 1 - jj - b                  # j: interior row from the floor (0 = first row above it)
        row = []
        for ii in range(width):
            i = ii - b
            if not (0 <= i < nw and 0 <= j < nh):
                row.append((0, 255, 0))                                  # the shield (0 V)
            elif x0 <= i < x0 + tw and tz <= j < tz + tt:
                row.append((255, 0, 0))                                  # the trace (1 V)
            elif j < sh:
                row.append(COLOUR_SUB)                                   # substrate
            else:
                row.append((255, 255, 255))                              # vacuum (er 1)
        rows.append(row)
    return rows


def bmp_bytes(rows) -> bytes:
    """An uncompressed 24-bit BMP (BITMAPINFOHEADER), bottom-up rows padded to 4 bytes."""
    h, w = len(rows), len(rows[0])
    pad = (4 - (3 * w) % 4) % 4
    body = bytearray()
    for row in reversed(rows):
        for r, g, b in row:
            body += bytes((b, g, r))
        body += b"\0" * pad
    header = struct.pack("<2sIHHI", b"BM", 54 + len(body), 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, len(body), 2835, 2835, 0, 0)
    return header + info + bytes(body)


def bitmap_bytes(key: str) -> bytes:
    """The bitmap of ``"<case>@<pixel mm>"`` (the recorded rows' derived-input key)."""
    name, p = key.split("@")
    return bmp_bytes(bitmap_rows(CASES[name], float(p)))


def atlc_tool():
    path = os.environ.get(ENV_ATLC)
    return Path(path) if path and Path(path).is_file() else None


needs_atlc = pytest.mark.skipif(
    atlc_tool() is None, reason=f"atlc is not set up ({ENV_ATLC}; dev-only cross-check: its rows are in "
                                "recorded_rows.json)")
_NUM = r"([-+0-9.eE]+)"


def run_atlc(case: Case, p: float) -> dict:
    data = bmp_bytes(bitmap_rows(case, p))
    colour = "%02x%02x%02x" % COLOUR_SUB
    with tempfile.TemporaryDirectory(prefix="coppernicus-xcheck-atlc-") as tmp:
        f = Path(tmp) / "cut.bmp"
        f.write_bytes(data)
        proc = subprocess.run([str(atlc_tool()), "-s", "-S", "-d", f"{colour}={case.sub_er}", "cut.bmp"],
                              cwd=tmp, capture_output=True, text=True, timeout=TIMEOUT_S,
                              env={"PATH": os.environ.get("PATH", ""), "HOME": tmp})
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-2000:]
    vals = {}
    for key, unit in (("Er", 1.0), ("Zo", 1.0), ("C", 1e-12), ("L", 1e-9)):
        m = re.search(rf"\b{key}=\s*{_NUM}", out)
        assert m, out[-2000:]
        vals[key] = float(m.group(1)) * unit
    return {"Z0": vals["Zo"], "eps_eff": vals["Er"], "C": vals["C"], "L": vals["L"],
            "pixels": len(data), "sha256": sha256_bytes(data), "output": out.strip().splitlines()[-1]}


def ours(case: Case):
    """Ours on the same interior (module docstring): (values, e_ours, reliable)."""
    from coppernicus.engine.si import xsection as X
    from coppernicus.engine.si import xsection_accuracy as XA
    w2, h, t = case.box_w / 2, case.box_h, WALL_MM
    rect = X.PolygonShape.rectangle
    walls = (rect(-w2 - t, w2 + t, -t, 0.0), rect(-w2 - t, w2 + t, h, h + t),
             rect(-w2 - t, -w2, 0.0, h), rect(w2, w2 + t, 0.0, h))
    trace = rect(-case.trace_w / 2, case.trace_w / 2, case.trace_z, case.trace_z + case.trace_t)
    conductors = (X.Conductor("victim", X.ROLE_SIGNAL, (trace,)),
                  X.Conductor("ground", X.ROLE_REFERENCE, walls))
    bands = (X.DielectricBand(0.0, case.sub_h, case.sub_er),)
    section = X.CrossSection(conductors, bands, X.DomainBox(-w2 - 2 * t, w2 + 2 * t, -2 * t, h + 2 * t))
    e = XA.extract(section)
    vals = {"Z0": float(e.z0_ohm), "eps_eff": float(e.eps_eff), "C": float(e.c_f_per_m[0, 0]),
            "L": float(e.l_h_per_m[0, 0])}
    return vals, float(e.discretisation_error_pct) / 100.0, bool(e.c_extrapolation.reliable and
                                                                e.c0_extrapolation.reliable)


@needs_atlc
@pytest.mark.parametrize("name", sorted(CASES))
def test_xcheck_x2c_extraction_vs_atlc(name):
    """X2c: Z0 of the closed cut, ours vs atlc at p/2, within the pre-fixed acceptance (module docstring)."""
    case = CASES[name]
    a1, a2 = run_atlc(case, case.pixel), run_atlc(case, case.pixel / 2)
    mine, e_ours, reliable = ours(case)
    dev = abs(mine["Z0"] - a2["Z0"]) / a2["Z0"]
    atlc_change = abs(a1["Z0"] - a2["Z0"]) / a2["Z0"]
    acc = ATLC_ACC[name] + e_ours
    resolved = atlc_change <= ATLC_ACC[name]
    ok = dev <= acc
    others = ", ".join(f"{q} ours {mine[q]:.5g} atlc {a2[q]:.5g} ({100 * (mine[q] / a2[q] - 1):+.2f} %)"
                       for q in ("eps_eff", "C", "L"))
    record({"id": f"X2c {name} Z0 vs atlc",
            "reference": f"atlc 4.6.1 (finite differences), pixel {case.pixel / 2:g} mm "
                         f"(and {case.pixel:g} mm: change {100 * atlc_change:.3f} %), same closed box",
            "result": f"ours {mine['Z0']:.4f} ohm vs atlc {a2['Z0']:.4f} ohm: {100 * dev:.3f} %; {others}",
            "acceptance": f"<= {100 * acc:.3f} % = atlc's stated {100 * ATLC_ACC[name]:g} % + our "
                          f"discretisation estimate {100 * e_ours:.3f} %; fixed before the run",
            "status": status(ok) if (resolved and reliable) else DEVIATION, "tool": "atlc",
            "version": "4.6.1",
            "inputs_sha256": {f"atlc_bitmap({name}@{case.pixel:g})": a1["sha256"],
                              f"atlc_bitmap({name}@{case.pixel / 2:g})": a2["sha256"]},
            "measured": {"ours": mine, "atlc_p": {k: a1[k] for k in ("Z0", "eps_eff", "C", "L")},
                         "atlc_p2": {k: a2[k] for k in ("Z0", "eps_eff", "C", "L")}, "e_ours": e_ours,
                         "reliable": reliable, "atlc_change": atlc_change, "deviation": dev}})
    print(f"\nX2c {name}: ours {mine} (e_ours {100 * e_ours:.3f} %)\n  atlc p   {a1['output']}\n"
          f"  atlc p/2 {a2['output']}\n  dev {100 * dev:.3f} %  acc {100 * acc:.3f} %  atlc change "
          f"{100 * atlc_change:.3f} %")
    assert resolved and reliable, "row: deviation recorded"
    assert ok


def test_xcheck_x2c_bitmaps_follow_the_pixel_convention():
    """The bitmap writer: sizes, the border, the trace's pixel count and centring, the substrate rows."""
    case = CASES["shielded-microstrip"]
    rows = bitmap_rows(case, case.pixel)
    b = ATLC_BORDER_PX
    assert len(rows) == 240 + 2 * b and len(rows[0]) == 600 + 2 * b
    assert all(px == (0, 255, 0) for px in rows[0]) and rows[b][b] == (255, 255, 255)
    floor_row = rows[-1 - b]                                        # first interior row above the floor
    assert floor_row[b] == COLOUR_SUB and floor_row[b - 1] == (0, 255, 0)
    trace_row = rows[-1 - b - 40]                                   # 40 substrate rows below the trace
    red = [i for i, px in enumerate(trace_row) if px == (255, 0, 0)]
    assert len(red) == 60 and red[0] - b == 270 and (600 + 2 * b) - 1 - red[-1] - b == 270
    assert sum(1 for r in rows if r[b + 300] == (255, 0, 0)) == 7
    data = bitmap_bytes("shielded-microstrip@0.005")
    assert data[:2] == b"BM" and len(data) == 54 + (240 + 10) * ((3 * 610 + 3) // 4 * 4)
    with pytest.raises(ValueError):
        bitmap_rows(case, 0.003)
