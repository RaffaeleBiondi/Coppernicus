"""Lossless multiconductor transmission lines in the native transient engine: modal decomposition of
L·C and one Branin method of characteristics per mode (spec A2 "Lines in time domain", A6
"Crosstalk"; task 0.2).

Physics
-------
n signal conductors over a reference conductor (ground), uniform along z, lossless and
dispersionless (quasi-TEM, constant matrices): with V(z, t) and I(z, t) the n conductor voltages to
the reference and currents, L (H/m) the per-unit-length inductance matrix and C (F/m) the Maxwell
capacitance matrix, both symmetric and positive definite,

    ∂V/∂z = −L·∂I/∂t,        ∂I/∂z = −C·∂V/∂t.

A similarity transformation V = T_V·V_m, I = T_I·I_m that makes T_V⁻¹·L·T_I = L_m and
T_I⁻¹·C·T_V = C_m both diagonal decouples them into n two-conductor lines, the modes, each with its
own impedance Z_i = √(L_m,i/C_m,i) and velocity v_i = 1/√(L_m,i·C_m,i); the 1/v_i² are the
eigenvalues of L·C. Exact for lossless lines with constant matrices. Sources: C. R. Paul, *Analysis
of Multiconductor Transmission Lines*, 2nd ed. (Wiley-IEEE 2008): ch. 7 "Frequency-Domain Analysis of
Multiconductor Lines" (which, per a search-result summary of the publisher's chapter preview, not a
fetched page, solves the MTL equations by decoupling them with a similarity transformation) and
ch. 9 "Time-Domain Analysis of Multiconductor Lines" (the time-domain counterpart). Chapter numbers
and titles checked against a bookseller's copy of the publisher's contents listing; the number of
the decoupling section in ch. 7 is UNVERIFIED and not claimed; sec. 9.1 "The Solution for Lossless
Lines" is from a search-result snippet of the contents, not a fetched page: UNVERIFIED. The book
was not re-read for this module and no equation number is claimed: the transformation below is
derived here and checked by the tests (the modal matrices diagonal, T_Iᵀ·T_V = 1, the eigenvalues
of L·C, and the exact even/odd solution of ``tests/si_refs/crosstalk.py``).

Method: the transformation
--------------------------
L·C is not symmetric, so its eigenvectors are taken from a symmetric problem, a standard reduction
(not checked against the book to be Paul's own route): with C = Q·diag(c)·Qᵀ, C^½ = Q·diag(√c)·Qᵀ and

    C^½·L·C^½ = U·Λ·Uᵀ        (U orthogonal, Λ = diag(λ_i), λ_i = 1/v_i², ascending: fastest first),

T_V = C^-½·U and T_I = C^½·U give T_Iᵀ·T_V = 1, L_m = Λ and C_m = 1; the eigenvalues are real (a
symmetric matrix) and positive exactly when L is positive definite (Sylvester's law of inertia), the
check of ``circuit.mtl_matrix_problems``. This works where L·C has repeated eigenvalues too (a
homogeneous dielectric: L·C = μ0ε0εr·1), where the eigenvectors of L·C alone would not make L_m and
C_m diagonal.

* Normalisation (declared; the modal impedances depend on it, the port waveforms do not): the scale
  of each modal voltage is free. T_V's columns are scaled to unit length with their largest entry
  positive (entries within 1e-9 of the largest: the first), s_i = ±‖(C^-½·U)_i‖, and T_I = T_V⁻ᵀ is
  kept (T_I = C^½·U·diag(s)), so L_m,i = λ_i·s_i², C_m,i = 1/s_i², Z_i = s_i²·√λ_i, the delay
  length·√λ_i. A symmetric pair's modes are then (1, ±1)/√2 and its modal impedances the usual
  Z_even and Z_odd (V_m = (V1 ± V2)/√2, I_m = (I1 ± I2)/√2). The characteristic impedance matrix
  Z_C = T_V·diag(Z)·T_I⁻¹ = C^-½·U·Λ^½·Uᵀ·C^-½ (symmetric) does not depend on the normalisation.
* Degenerate modes (declared approximation): eigenvalues λ that agree within
  :data:`DEGENERATE_REL_TOL` = 1e-9 relative (consecutive, chained) are one velocity, and the
  eigenvectors LAPACK returns for them are any basis of their subspace, set by rounding (they differ
  between platforms). Such a cluster is rotated to the basis that diagonalises Uᵀ·C·U restricted to
  it (so the modes of a homogeneous line are C's eigenvectors: a symmetric pair's even and odd
  modes; unique only when that restriction has distinct eigenvalues: for identical uncoupled lines
  in one medium, C = c·1, the basis stays LAPACK's, the port waveforms being the same either way),
  and each mode takes the Rayleigh quotient diag(Rᵀ·Λ·R) as its λ; the coupling between the
  cluster's modes this drops is at most (cluster size − 1)·1e-9 relative. Listed in the assumptions
  of a run that has one.

Method: the engine (MNA of ``transient.py``)
-------------------------------------------
* Two branch unknowns per conductor: the currents into the line at the near and at the far end,
  leaving the end nodes in their KCL rows (as ``tline.py``'s, conductor by conductor).
* One Branin equation per mode and end, the modal form of ``tline.py``'s, the same for every step
  kind (nothing is integrated):

      (T_V⁻¹·v_near)_i − Z_i·(T_I⁻¹·i_near)_i = w_far,i(t − Td_i),
      (T_V⁻¹·v_far)_i  − Z_i·(T_I⁻¹·i_far)_i  = w_near,i(t − Td_i),
      w_end = T_V⁻¹·v_end + diag(Z)·T_I⁻¹·i_end   (the mode's v + Z·i leaving that end),

  rows that stamp the dense n × n blocks T_V⁻¹ and −diag(Z)·T_I⁻¹; multiplied by T_V they are the
  port equations v − Z_C·i = T_V·w(t − Td). ``rhs`` adds the delayed modal waves, ``commit`` records
  w after every solve (one sparse product over every line), the operating point included.
* The operating point: each conductor a short, v_near,k − v_far,k = 0 and i_near,k + i_far,k = 0.
  Before t = 0 the lines are in that DC state.
* History: ``tline.History``, one buffer per device holding every mode's two waves per solve time;
  mode i reads it at t − Td_i (each mode its own delay, its own interpolation). Every Td_i >= h is
  checked before the run (``ValueError`` naming the line and the mode otherwise).

Accuracy (declared; as ``tline.py`` per mode)
--------------------------------------------
A modal delay that is a multiple of h is read at solve times: no error from the line. Otherwise the
mode's wave is linearly interpolated: exact on linear stretches, first order at slope corners (a
ramp's ends), with the error set by Td_i mod h (``tline.py``, "Accuracy"); an ideal step arriving
through such a mode has an O(swing) error at its arrival sample that does not shrink with h. The
modal delays of an inhomogeneous line (a microstrip) differ, so one h generally divides at most one
of them: a comparison against analytic or oracle truth with an ideal step uses a homogeneous line and
h dividing its delay (the analytic gate). A comparison of the engine against itself (the decoupled
gate: an MTL against two TLines, both carrying the same arrival artefact) is outside that rule
(coordinator ruling 2026-12-02). With a finite edge, the FEM gate (``tests/test_si_mtl.py``)
measures the error against the exact even/odd solution and its order over three halvings of h.
Measured there (coupled microstrip from the FEM, Td_even 307.6 ps, Td_odd 287.0 ps, 0.5 ns ramp,
50 Ω at every port, h0 = Td_odd/50 = 5.74 ps, so the odd mode is read at solve times and
Td_even/h = 53.60, 107.20, 214.40, 428.80): max error 3.66e-4, 1.22e-4, 2.44e-4, 1.01e-5 of the
aggressor's launched swing (0.536 V) at h0 … h0/8, successive orders 1.59, −1.00, 4.60 (not
monotone: set by Td_even mod h), overall order 1.73 over the three halvings; every error within
the analytic first-order bound K·h of the interpolation (at most 0.36 of K). Relative to the victim's
own peak (13.3 mV far, 22.1 mV near) the same errors are 1.5 % and 0.24 % at h0: crosstalk results
should report their timestep error against the crosstalk peak too. With both modal delays multiples
of h the result equals the exact solution to rounding.

Limitations (declared): lossless, constant matrices, ground reference; R_dc as lumped subsections is
the IR builder's (spec A2), no shunt G (D5). As for ``TLine``, the jump times of an ideal step are not
propagated through the line: an arrival is integrated by the trapezoidal rule without
backward-Euler damping (into a stiff load it rings, ``tline.py``).

Registration: :class:`MTLDevice` is registered for ``MTL`` when this module is imported, and
``transient.py`` imports it at its end, so ``simulate`` handles MTLs without the caller importing
this module. ``tline`` is imported as a module and its ``History`` read when a run starts: importing
``tline`` first imports ``transient``, which imports this module while ``tline`` is still being
initialised.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Tuple

import numpy as np
import scipy.sparse as sp

from coppernicus.engine.si import tline
from coppernicus.engine.si.circuit import MTL, mtl_matrix_problems
from coppernicus.engine.si.transient import DcPath, Device, register_device

DEGENERATE_REL_TOL = 1e-9     # modal eigenvalues within this (relative) are one velocity (module docstring)
_TIE_REL = 1e-9               # entries within this of a column's largest are ties (the first one wins)


@dataclass(frozen=True, eq=False)
class ModalDecomposition:
    """The modes of a lossless multiconductor line (module docstring): ``t_v`` (V = T_V·V_m; unit-length
    columns, largest entry positive) and ``t_i`` (I = T_I·I_m; T_I = T_V⁻ᵀ), mode i in column i,
    fastest first (inside a degenerate cluster, in the tie-break's order); per mode
    ``velocity_m_per_s``, ``delay_s`` (over the line's length) and ``z_mode_ohm`` (in this
    normalisation); ``z_c_ohm`` the characteristic impedance matrix (Ω, symmetric,
    normalisation-free); ``degenerate`` the clusters of modes (indices) treated as one velocity, with
    the tie-break of the module docstring."""

    t_v: np.ndarray
    t_i: np.ndarray
    velocity_m_per_s: np.ndarray
    delay_s: np.ndarray
    z_mode_ohm: np.ndarray
    z_c_ohm: np.ndarray
    degenerate: Tuple[Tuple[int, ...], ...]


def _clusters(lam: np.ndarray) -> List[List[int]]:
    """Runs of consecutive (ascending) eigenvalues each within DEGENERATE_REL_TOL of the previous."""
    groups = [[0]]
    for i in range(1, len(lam)):
        if lam[i] - lam[i - 1] <= DEGENERATE_REL_TOL * lam[i]:
            groups[-1].append(i)
        else:
            groups.append([i])
    return groups


def modal_decomposition(l_h_per_m, c_f_per_m, length_m: float) -> ModalDecomposition:
    """Modes of a line with per-unit-length matrices ``l_h_per_m`` (H/m) and ``c_f_per_m`` (F/m, Maxwell),
    n × n, over ``length_m`` (m). Raises ``ValueError`` when the matrices are not n × n, finite,
    symmetric within ``circuit.MTL_SYMMETRY_REL_TOL`` (then used as (M + Mᵀ)/2), C and L positive
    definite (every modal velocity real and positive), or the length not > 0."""
    ll = np.array(l_h_per_m, dtype=float)
    cc = np.array(c_f_per_m, dtype=float)
    n = cc.shape[0] if cc.ndim == 2 else 0
    problems = mtl_matrix_problems(ll, cc, n) if n else ["c_f_per_m must be an n x n matrix"]
    if not (np.isfinite(length_m) and length_m > 0):
        problems.append(f"length_m must be a finite value > 0, got {length_m!r}")
    if problems:
        raise ValueError("invalid multiconductor line: " + "; ".join(problems))
    ll, cc = 0.5 * (ll + ll.T), 0.5 * (cc + cc.T)
    wc, qc = np.linalg.eigh(cc)
    c_half = (qc * np.sqrt(wc)) @ qc.T
    c_mhalf = (qc / np.sqrt(wc)) @ qc.T
    m = c_half @ ll @ c_half
    lam, u = np.linalg.eigh(0.5 * (m + m.T))
    if lam[0] <= 0.0:                                   # L passed the PD check: rounding only
        raise ValueError(f"invalid multiconductor line: a modal velocity is not real and positive "
                         f"(eigenvalue {lam[0]:.6g} s²/m² of C^½·L·C^½)")
    degenerate = []
    for group in _clusters(lam):
        if len(group) > 1:                              # tie-break (module docstring)
            uc = u[:, group]
            _, r = np.linalg.eigh(uc.T @ cc @ uc)
            u[:, group] = uc @ r
            lam[group] = np.einsum("ki,k,ki->i", r, lam[group], r)
            degenerate.append(tuple(group))
    a = c_mhalf @ u                                     # T_V before the normalisation
    s = np.linalg.norm(a, axis=0)
    for i in range(n):
        col = a[:, i]
        first = int(np.argmax(np.abs(col) >= (1.0 - _TIE_REL) * np.max(np.abs(col))))
        s[i] = np.copysign(s[i], col[first])
    t_v = a / s
    t_i = (c_half @ u) * s
    root = np.sqrt(lam)
    z_c = (a * root) @ a.T
    return ModalDecomposition(t_v=t_v, t_i=t_i, velocity_m_per_s=1.0 / root, delay_s=float(length_m) * root,
                              z_mode_ohm=s * s * root, z_c_ohm=0.5 * (z_c + z_c.T),
                              degenerate=tuple(degenerate))


class MTLDevice(Device):
    """Every :class:`~coppernicus.engine.si.circuit.MTL` of a circuit (module docstring). Unknowns, per
    line in order: its n near-end currents (into the line), then its n far-end currents; the branch
    row of each of those indices holds the Branin equation of the mode of the same position."""

    has_step_hooks = True

    def __init__(self, elements):
        super().__init__(elements)
        self.n_cond = [len(e.near_nodes) for e in self.elements]
        self.n_branches = 2 * sum(self.n_cond)

    def bind(self, node_index, first_branch):
        self.modes = [modal_decomposition(e.l_h_per_m, e.c_f_per_m, e.length_m) for e in self.elements]
        k1, k2, near, far = [], [], [], []
        # block entries of the Branin rows: T_V⁻¹ (node columns), −diag(Z)·T_I⁻¹ (branch columns)
        rows, cols, vals_v, vals_i = [], [], [], []
        tv_inv, zti_inv = [], []
        nxt = first_branch
        for e, n, d in zip(self.elements, self.n_cond, self.modes):
            a, b = nxt + np.arange(n), nxt + n + np.arange(n)
            nxt += 2 * n
            k1.append(a)
            k2.append(b)
            near.append(node_index(list(e.near_nodes)))
            far.append(node_index(list(e.far_nodes)))
            tv_inv.append(np.linalg.inv(d.t_v))
            zti_inv.append(d.z_mode_ohm[:, None] * np.linalg.inv(d.t_i))
        self.k1, self.k2 = np.concatenate(k1), np.concatenate(k2)
        self.k = np.concatenate([self.k1, self.k2])
        self.near, self.far = np.concatenate(near), np.concatenate(far)
        # for commit: T_V⁻¹ (modal voltages from conductor voltages), diag(Z)·T_I⁻¹ (modal Z·i from currents)
        self.tv_inv = sp.block_diag([sp.coo_array(t) for t in tv_inv], format="csr")
        self.zti_inv = sp.block_diag([sp.coo_array(t) for t in zti_inv], format="csr")
        for end_k, end_nodes in ((k1, near), (k2, far)):
            for kk, nodes, tvi, zti in zip(end_k, end_nodes, tv_inv, zti_inv):
                r = np.repeat(kk, len(kk))
                rows.append(r)
                cols.append((np.tile(nodes, len(kk)), np.tile(kk, len(kk))))
                vals_v.append(tvi.ravel())
                vals_i.append(-zti.ravel())
        self.blk_rows = np.concatenate(rows)
        self.blk_node_cols = np.concatenate([c[0] for c in cols])
        self.blk_branch_cols = np.concatenate([c[1] for c in cols])
        self.blk_v = np.concatenate(vals_v)
        self.blk_i = np.concatenate(vals_i)
        self.td = np.concatenate([d.delay_s for d in self.modes])
        m = len(self.td)
        self.w_near_cols, self.w_far_cols = np.arange(m), m + np.arange(m)
        self._td2 = np.concatenate([self.td, self.td])                       # the queries of both ends
        self._cols2 = np.concatenate([self.w_far_cols, self.w_near_cols])
        self.h = None
        self.history = None

    def prepare(self, step_s):
        short = []
        for e, d in zip(self.elements, self.modes):
            i = int(np.argmin(d.delay_s))
            if d.delay_s[i] < step_s:
                short.append(f"{e.name!r} (modal delay of mode {i + 1}: {d.delay_s[i]:.6g} s)")
        if short:
            raise ValueError(
                f"multiconductor line(s) with a modal delay shorter than the step h = {step_s:.6g} s: "
                f"{', '.join(short)}; the method of characteristics needs every modal delay >= h (its "
                f"history at t - delay must be a solve already made): use a smaller h (the IR builder's "
                f"start step is at most the shortest line it keeps: rule B)")
        self.h = float(step_s)
        self.history = tline.History(2 * len(self.td), int(np.ceil(self.td.max() / step_s)) + 3)

    def _kcl(self, a):
        a.add(self.near, self.k1, 1.0)          # each current leaves its end node into the line
        a.add(self.far, self.k2, 1.0)

    def stamp(self, kind, a, hist):
        self._kcl(a)
        a.add(self.blk_rows, self.blk_node_cols, self.blk_v)      # (T_V⁻¹·v)_i − Z_i·(T_I⁻¹·i)_i = E_i
        a.add(self.blk_rows, self.blk_branch_cols, self.blk_i)

    def stamp_dc(self, a, b):
        self._kcl(a)
        a.add(self.k1, self.near, 1.0)           # v_near,k − v_far,k = 0: each conductor a short at DC
        a.add(self.k1, self.far, -1.0)
        a.add(self.k2, self.k1, 1.0)             # i_near,k + i_far,k = 0
        a.add(self.k2, self.k2, 1.0)

    def dc_paths(self):
        return [DcPath(f"{e.name} (conductor {k + 1})", p, q, True)
                for e in self.elements for k, (p, q) in enumerate(zip(e.near_nodes, e.far_nodes))]

    def branch_names(self):
        out = []                                  # per line: its near-end currents, then its far-end ones
        for e in self.elements:
            n = len(e.near_nodes)
            out += [f"i_near({e.name}, conductor {k + 1})" for k in range(n)]
            out += [f"i_far({e.name}, conductor {k + 1})" for k in range(n)]
        return out

    def wave_columns(self):
        """The modal waves at the near ends (every line's modes in order), then at the far ends: the
        other end reads each its modal delay later."""
        modes = [f"{e.name} mode {k + 1}" for e, d in zip(self.elements, self.modes)
                 for k in range(len(d.delay_s))]
        return [f"{m} near" for m in modes] + [f"{m} far" for m in modes], self._td2

    def last_wave(self):
        return self.history.values()[-1]

    def rhs(self, b, t_s, kind):
        tol = tline.QUERY_TOL * self.h + 4.0 * math.ulp(abs(t_s))   # math.ulp is np.spacing for t >= 0
        # near-end rows read the far-end waves Td_i ago, far-end rows the near-end ones
        b[self.k] += self.history.interpolate(t_s - self._td2, self._cols2, tol)

    def commit(self, x, t_s, on_grid):
        v_near = np.where(self.near >= 0, x[self.near], 0.0)     # ground (−1) is 0 V
        v_far = np.where(self.far >= 0, x[self.far], 0.0)
        w = np.concatenate([self.tv_inv @ v_near + self.zti_inv @ x[self.k1],
                            self.tv_inv @ v_far + self.zti_inv @ x[self.k2]])
        self.history.append(t_s, w, t_s - float(self.td.max()))

    def assumptions(self) -> List[str]:
        names = [e.name for e in self.elements]
        shown = ", ".join(names[:10]) + (f" and {len(names) - 10} more" if len(names) > 10 else "")
        out = [f"lossless multiconductor lines by modal decomposition of L·C and Branin's method of "
               f"characteristics per mode ({len(names)}: {shown}): conductors referenced to ground, each a "
               f"short at DC, starting from the DC state; modes from C^½·L·C^½ (T_V columns of unit "
               f"length, T_I = T_V^-T); each mode's wave v + Z·i interpolated linearly at t - its delay "
               f"between solve times"]
        for e, d in list(zip(self.elements, self.modes))[:10]:
            out.append(f"line {e.name}: modal delays {', '.join(f'{x:.6g}' for x in d.delay_s)} s, modal "
                       f"impedances {', '.join(f'{x:.6g}' for x in d.z_mode_ohm)} ohm (fastest first)")
        degenerate = [e.name for e, d in zip(self.elements, self.modes) if d.degenerate]
        if degenerate:
            out.append(f"degenerate modes (velocities within {DEGENERATE_REL_TOL:g} relative) in "
                       f"{', '.join(degenerate[:10])}: their basis is chosen to diagonalise C within each "
                       f"cluster and each mode takes its Rayleigh quotient (mtl.py)")
        off = [e.name for e, d in zip(self.elements, self.modes)
               if not all(tline.multiple_of(x, self.h) for x in d.delay_s)]
        if off:
            out.append(f"modal delay not a multiple of h ({', '.join(off[:10])}"
                       f"{f' and {len(off) - 10} more' if len(off) > 10 else ''}): the interpolation is "
                       f"first order at a slope corner of a mode's wave, its error set by delay mod h "
                       f"(tline.py, mtl.py)")
        out.append("lines do not propagate jump times: a source's value jump arriving through a "
                   "multiconductor line is integrated by the trapezoidal rule without backward-Euler "
                   "damping (into a capacitive or stiff load, h/τ > 2, it rings; tline.py)")
        return out


register_device(MTL, MTLDevice)
