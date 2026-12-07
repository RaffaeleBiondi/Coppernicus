"""X4 (SI Task 6.7): the slot inductance closed form of ``engine/si/discontinuities.py`` (Johnson & Graham,
L = 0.197 nH/mm * D * ln(D/W), D the slot length, W the trace width) against a PEEC model of a synthetic
slotted plane built from KiPI's public partial-inductance kernels (plan Task 6.7, X4; spec A6).

KiPI (already a dependency, GPL-3.0; run, not copied; each row names the version that ran) gives the
partial inductances of straight rectangular bars (``kipi.noise.extract.peec.segment`` and
``mutual_matrix``: Neumann's integral, a bar's
cross-section as its geometric-mean-distance radius; its own tests: Ruehli's bar within 0.5 %, Grover's
filaments 1e-6, a square loop 2 %). It has no solver of the current distribution in a plane, so the TEST
does that part:

* the plane (16 x 16 mm, 35 um copper, at z = 0) is a grid of nodes at pitch h joined by bars (width h);
* the trace (W = 0.2 mm wide, 35 um, 0.2 mm of dielectric above the plane) runs along x from -6 to +6 mm at
  y = 0, with a via (a vertical bar) to the plane at each end; 1 A flows along the trace and back through
  the plane from the node under its far end to the node under its near end;
* the slot is the open rectangle 0 < x < 0.5 mm, |y| < D/2 (crossed by the trace at its middle, J&G's
  assumption): every bar whose midpoint lies inside it, and every node left with no bar, is removed, so
  both meshes have the same copper edges;
* high-frequency (inductive) limit: the plane currents minimise the loop's magnetic energy under Kirchhoff's
  current law (a KKT system; resistance neglected, as in J&G's formula): L = I^T M I over every bar.

Recorded: Delta L = L(slotted) - L(the same plane and trace without the slot) at pitch h = 0.5 and 0.25 mm
(the discretisation measured by its change), against J&G's value. Both are the series inductance the slot
adds to the trace's loop (J&G: the inductance added in series with a trace crossing the slot; KiPI: "put
in series with the segment"; here the whole loop's inductance with and without the slot), in henries, W the
trace width on all sides. J&G's D is read two ways, both recorded (coordinator, 2026-12-05): the slot length
(our ``slot_inductance``'s reading of the Furse notes, UNVERIFIED) and the distance the return current
detours, half the slot's length for a crossing at its middle (KiPI's ``noise/splits.py``). J&G's form has
neither the slot's width nor the trace's height: their effect on the PEEC value is recorded too (pitch 0.5
mm). J&G state no accuracy (an approximation for a thin slot crossed at its middle): the rows are
"deviation recorded" (acceptance fixed before the run, report section 2). KiPI's ``noise/splits.py`` (the
source of our constant) is NOT used (circular): only its reading of D is quoted.

Heavy (the finer pitch: about 8 300 bars, a dense 4 160 x 4 160 block per direction, about 1 GB): runs only
with ``COPPERNICUS_XCHECK_HEAVY=1`` (``tools/si_xcheck.py`` sets it).
"""

from __future__ import annotations

import os

import numpy as np
import pytest
import scipy.linalg as sla
from xcheck_rows import DEVIATION, ENV_HEAVY, kipi_version, record

from coppernicus.engine.si.discontinuities import slot_inductance

PLANE_HALF_MM = 8.0
COPPER_T_MM = 0.035
TRACE_W_MM = 0.2
TRACE_Z_MM = 0.2 + COPPER_T_MM          # centre of the trace above the plane's centre plane
TRACE_HALF_LEN_MM = 6.0
SLOT_X_MM = (0.0, 0.5)
SLOT_LENGTHS_MM = (4.0, 8.0)
PITCHES_MM = (0.5, 0.25)

pytestmark = pytest.mark.skipif(not os.environ.get(ENV_HEAVY),
                                reason=f"X4 is heavy (about 1 GB, a minute): set {ENV_HEAVY}=1 to run it")


def plane_grid(h: float):
    """Nodes (n, 2) and bars of the plane grid at pitch h: x bars and y bars as (node i, node j)."""
    k = int(round(2 * PLANE_HALF_MM / h))
    xs = np.linspace(-PLANE_HALF_MM, PLANE_HALF_MM, k + 1)
    nodes = np.array([(x, y) for y in xs for x in xs])
    idx = np.arange((k + 1) ** 2).reshape(k + 1, k + 1)          # idx[row (y), col (x)]
    xbars = np.stack([idx[:, :-1].ravel(), idx[:, 1:].ravel()], axis=1)
    ybars = np.stack([idx[:-1, :].ravel(), idx[1:, :].ravel()], axis=1)
    return nodes, xbars, ybars, xs


def bar_segments(nodes, bars, h):
    from kipi.noise.extract import peec
    return [peec.segment((*nodes[i], 0.0), (*nodes[j], 0.0), h, COPPER_T_MM) for i, j in bars]


def in_slot(points, d_mm):
    x, y = points[:, 0], points[:, 1]
    return (x > SLOT_X_MM[0] + 1e-9) & (x < SLOT_X_MM[1] - 1e-9) & (np.abs(y) < d_mm / 2 - 1e-9)


class PlaneModel:
    """The partial inductances of one pitch, computed once; :meth:`loop_l` solves one slot."""

    def __init__(self, h: float):
        from kipi.noise.extract import peec
        self.h = h
        self.nodes, xb, yb, _ = plane_grid(h)
        self.bars = np.vstack([xb, yb])
        self.nx = len(xb)
        sx, sy = bar_segments(self.nodes, xb, h), bar_segments(self.nodes, yb, h)
        a, b = (-TRACE_HALF_LEN_MM, 0.0, TRACE_Z_MM), (TRACE_HALF_LEN_MM, 0.0, TRACE_Z_MM)
        self.trace = [peec.segment(a, b, TRACE_W_MM, COPPER_T_MM),                          # along +x
                      peec.segment(b, (TRACE_HALF_LEN_MM, 0.0, 0.0), TRACE_W_MM, TRACE_W_MM),   # via down
                      peec.segment((-TRACE_HALF_LEN_MM, 0.0, 0.0), a, TRACE_W_MM, TRACE_W_MM)]  # via up
        self.mxx = peec.mutual_matrix(sx, sx)
        self.myy = peec.mutual_matrix(sy, sy)
        self.mtt = float(peec.mutual_matrix(self.trace, self.trace).sum())
        self.mtx = peec.mutual_matrix(self.trace, sx).sum(axis=0)        # the trace's coupling to x bars
        self.mty = peec.mutual_matrix(self.trace, sy).sum(axis=0)        # (zero: the trace has no y part)
        self.start = self._node(-TRACE_HALF_LEN_MM, 0.0)
        self.end = self._node(TRACE_HALF_LEN_MM, 0.0)

    def _node(self, x, y):
        return int(np.argmin(np.hypot(self.nodes[:, 0] - x, self.nodes[:, 1] - y)))

    def loop_l(self, d_mm: float | None) -> float:
        """The loop inductance (H) with the slot of length ``d_mm`` (None: no slot)."""
        from scipy.sparse import csr_matrix
        mids = 0.5 * (self.nodes[self.bars[:, 0]] + self.nodes[self.bars[:, 1]])
        keep = np.ones(len(self.bars), bool) if d_mm is None else ~in_slot(mids, d_mm)
        kx, ky = np.flatnonzero(keep[:self.nx]), np.flatnonzero(keep[self.nx:])
        bars = np.vstack([self.bars[:self.nx][kx], self.bars[self.nx:][ky]])
        used = [n for n in np.unique(bars) if n != self.start]              # the start node: reference
        row = np.full(len(self.nodes), -1)
        row[used] = np.arange(len(used))
        cols = np.arange(len(bars))
        # KCL at every node but the reference: inflow - outflow = -injection (bar current flows i -> j)
        ri, rj = row[bars[:, 0]], row[bars[:, 1]]
        data = np.concatenate([-np.ones(np.sum(ri >= 0)), np.ones(np.sum(rj >= 0))])
        a = csr_matrix((data, (np.concatenate([ri[ri >= 0], rj[rj >= 0]]),
                               np.concatenate([cols[ri >= 0], cols[rj >= 0]]))), shape=(len(used), len(bars)))
        rhs = np.zeros(len(used))
        rhs[row[self.end]] = -1.0          # the far via brings 1 A into the plane; it leaves at the start
        c = np.concatenate([self.mtx[kx], self.mty[ky]])
        # minimise 1/2 I^T M I + c^T I subject to A I = rhs; M block-diagonal (x and y bars do not couple)
        fx = sla.cho_factor(self.mxx[np.ix_(kx, kx)], overwrite_a=True)
        fy = sla.cho_factor(self.myy[np.ix_(ky, ky)], overwrite_a=True)
        n = len(kx)

        def m_inv(v):
            return np.concatenate([sla.cho_solve(fx, v[:n]), sla.cho_solve(fy, v[n:])])

        minv_at = m_inv(a.T.toarray())
        minv_c = m_inv(c)
        lam = np.linalg.solve(a @ minv_at, rhs + a @ minv_c)
        cur = minv_at @ lam - minv_c
        # at the optimum I^T M I = I^T (A^T lam - c) = rhs . lam - c . I, so L = Mtt + 2 c.I + I^T M I:
        return float(self.mtt + c @ cur + rhs @ lam)


@pytest.fixture(scope="module")
def models():
    return {h: PlaneModel(h) for h in PITCHES_MM}


def test_xcheck_x4_harness_no_slot_loop_vs_image_method(models):
    """The test's network solve, checked where a closed form exists: without the slot, the loop inductance
    tends to KiPI's image-method loop (``peec.loop_inductance`` with a perfect infinite plane at the copper's
    top face, z = t/2): recorded per pitch. Harness sanity bound (not an acceptance): within 5 %, and below
    the trace's own partial inductance (the plane's return lowers it)."""
    from kipi.noise.extract import peec
    image = peec.loop_inductance(models[PITCHES_MM[0]].trace, z_plane=COPPER_T_MM / 2)
    loops = {h: m.loop_l(None) for h, m in models.items()}
    record({"id": "X4 harness: no-slot loop inductance vs the image method",
            "reference": f"KiPI {kipi_version()} peec.loop_inductance (perfect infinite plane at the copper "
                         "top face)",
            "result": f"image {image * 1e9:.3f} nH; PEEC network " + ", ".join(
                f"h {h} mm: {v * 1e9:.3f} nH ({100 * (v / image - 1):+.2f} %)" for h, v in loops.items()),
            "acceptance": "harness sanity bound 5 % (not an acceptance)", "status": DEVIATION,
            "tool": "KiPI PEEC kernels", "measured": {"image_h": image, "peec_h": {str(h): v for h, v in
                                                                                    loops.items()}}})
    for v in loops.values():
        assert 0 < v < models[PITCHES_MM[0]].mtt
        assert abs(v / image - 1) < 0.05


@pytest.mark.parametrize("d_mm", SLOT_LENGTHS_MM)
def test_xcheck_x4_slot_increment_vs_jg(models, d_mm):
    """X4: Delta L of the slot by PEEC (h and h/2) vs J&G (deviation recorded; module docstring)."""
    jg = slot_inductance(d_mm, TRACE_W_MM).l_h                 # D = the slot length (our reading)
    jg_detour = slot_inductance(d_mm / 2, TRACE_W_MM).l_h      # D = the detour, half the slot (KiPI's)
    dl = {}
    for h, m in models.items():
        dl[h] = m.loop_l(d_mm) - m.loop_l(None)
    h1, h2 = PITCHES_MM
    change = abs(dl[h2] - dl[h1]) / abs(dl[h2])
    record({"id": f"X4 slot D {d_mm:g} mm, trace W {TRACE_W_MM} mm: J&G vs PEEC",
            "reference": f"PEEC on a 16 x 16 mm synthetic plane from KiPI {kipi_version()}'s public kernels "
                         "(kipi.noise.extract.peec.segment, mutual_matrix), HF current distribution solved "
                         "in the test (KCL, minimum energy)",
            "result": f"J&G {jg * 1e9:.3f} nH with D the slot length, {jg_detour * 1e9:.3f} nH with D the "
                      f"detour (D/2); PEEC {dl[h2] * 1e9:.3f} nH at h {h2} mm ({dl[h1] * 1e9:.3f} nH at "
                      f"h {h1} mm: change {100 * change:.1f} %); J&G / PEEC {jg / dl[h2]:.2f} and "
                      f"{jg_detour / dl[h2]:.2f}",
            "acceptance": "deviation recorded (J&G state no accuracy; fixed before the run)",
            "status": DEVIATION, "tool": "KiPI PEEC kernels",
            "measured": {"jg_h": jg, "jg_detour_h": jg_detour, "peec_h": {str(h): v for h, v in dl.items()},
                         "pitch_change": change}})
    print(f"\nX4 D {d_mm}: J&G {jg * 1e9:.3f} / {jg_detour * 1e9:.3f} nH; PEEC "
          + ", ".join(f"h {h}: {v * 1e9:.3f} nH" for h, v in dl.items()))
    assert all(v > 0 for v in dl.values())


def test_xcheck_x4_sensitivity_to_slot_width_and_trace_height(models, monkeypatch):
    """What J&G's form leaves out, measured on the PEEC model at pitch 0.5 mm: Delta L for slot widths 0.5,
    1 and 2 mm (trace 0.2 mm above), and for 0.1, 0.4 and 0.8 mm of dielectric under the trace (slot 0.5 mm
    wide). Recorded (deviation), not gated."""
    import test_xcheck_x4_slot_peec as mod
    h = PITCHES_MM[0]
    base = models[h]
    l0 = base.loop_l(None)
    widths, slot_x = {}, mod.SLOT_X_MM
    for sw in (0.5, 1.0, 2.0):
        monkeypatch.setattr(mod, "SLOT_X_MM", (0.0, sw))
        widths[sw] = {d: base.loop_l(d) - l0 for d in SLOT_LENGTHS_MM}
    monkeypatch.setattr(mod, "SLOT_X_MM", slot_x)              # the slot 0.5 mm wide again
    heights = {}
    for diel in (0.1, 0.4, 0.8):
        monkeypatch.setattr(mod, "TRACE_Z_MM", diel + COPPER_T_MM)
        m = PlaneModel(h)
        lz = m.loop_l(None)
        heights[diel] = {d: m.loop_l(d) - lz for d in SLOT_LENGTHS_MM}

    def fmt(table, unit):
        return "; ".join(f"{k:g} mm {unit}: " + ", ".join(f"D {d:g} {v * 1e9:.3f} nH" for d, v in row.items())
                         for k, row in table.items())

    record({"id": "X4 sensitivity of the PEEC slot increment (what J&G's form leaves out)",
            "reference": f"the X4 PEEC model at pitch {h} mm",
            "result": fmt(widths, "slot width") + " | " + fmt(heights, "under the trace"),
            "acceptance": "recorded (J&G's form has no slot width or trace height)", "status": DEVIATION,
            "measured": {"slot_width": {str(k): {str(d): v for d, v in r.items()} for k, r in widths.items()},
                         "dielectric": {str(k): {str(d): v for d, v in r.items()}
                                        for k, r in heights.items()}}})
    print("\nX4 sensitivity: " + fmt(widths, "slot width") + " | " + fmt(heights, "under the trace"))
    assert all(v > 0 for r in (*widths.values(), *heights.values()) for v in r.values())
