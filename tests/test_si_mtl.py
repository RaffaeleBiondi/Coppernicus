"""Task 0.2 gates: lossless multiconductor transmission lines (modal decomposition, one Branin method of
characteristics per mode) in the native transient engine.

Every expected waveform comes from the reference oracles of task 0.R1, read-only here:
``tests/si_refs/crosstalk.py`` (``symmetric_pair`` for a symmetric pair's exact even/odd modes,
``coupling_coefficient`` and ``homogeneous_next_plateau`` for the matched coupler, ``symmetric_pair_voltages``
for the exact voltages of a symmetric pair between pi terminations, the weak-coupling NEXT/FEXT formulas,
printed for information) and ``tests/si_refs/lattice.py`` (sources). The decoupled-lines gate compares with
two independent ``TLine`` elements of task 0.1b, the reciprocity gate with the swapped run itself.

Definitions fixed before measuring:

* "swing" is the aggressor's launched swing (coordinator ruling 2026-12-02): the step launched at the
  aggressor's near end before any reflection returns, EMF·Z/(Z + Rs) per mode. For the matched
  analytic coupler it is V_A = v_s/2 (its input impedance is √(Z_e·Z_o), the termination); for the FEM
  gate v_s/2·(Z_e/(50 + Z_e) + Z_o/(50 + Z_o)) (``fem_launched_swing_v``). v_s is the source EMF's
  step (1 V here).
* "relative" for whole waveforms (decoupled, reciprocity) is max |a − b| over the run divided by
  max |b|, per probe.
* Continuity: the engine's waveforms are LEFT-continuous at an ideal step (circuit.py), the oracle's
  ``Ramp`` with rise_s = 0 RIGHT-continuous; samples at the instant an ideal step arrives are left out
  of whole-waveform comparisons with an ideal step, and say so.
* "Can fail": each gate is also run with a deliberately broken modal model (``mtl.modal_decomposition``
  monkeypatched: modal impedances swapped or one 10 % high, T_I = T_V, modal delays swapped) or history
  (``History.interpolate`` a hold, for the FEM gate's K·h clause) and the test asserts the gate's own
  metric then exceeds its tolerance, so a gate that cannot fail would show up here. Where a fault is
  invisible to a gate by construction (T_I = T_V when T_V is orthogonal, swapped delays on a
  homogeneous line), that is asserted too and the gate that does see it is named.
"""

import functools
import math
import subprocess
import sys
from dataclasses import replace

import numpy as np
import pytest
from si_refs import crosstalk, lattice

from coppernicus.engine import meshing
from coppernicus.engine.si import mtl, tline
from coppernicus.engine.si import transient as tr
from coppernicus.engine.si.circuit import (
    MTL,
    Capacitor,
    Circuit,
    CircuitError,
    Dc,
    Resistor,
    Step,
    TLine,
    VoltageSource,
)

C0_M_PER_S = 299_792_458.0          # speed of light in vacuum: μ0·ε0 = 1/c0²
V_S = 1.0                           # source EMF step v_s (V)


def _symmetric_2x2_inverse(a: float, b: float) -> np.ndarray:
    """Inverse of [[a, b], [b, a]], written out so that it is exactly symmetric with equal diagonals."""
    det = a * a - b * b
    return np.array([[a / det, -b / det], [-b / det, a / det]])


def pair_circuit(ll, cc, length_m, wave, *, r_ohm, driven=0, n=2, extra=(), extra_nodes=()):
    """An n-conductor MTL "M": near nodes n1..nn, far nodes f1..fn, every port through ``r_ohm`` (a
    scalar or a dict {node: R}) to ground; the source ``wave`` in series with the near-end resistor of
    conductor ``driven``."""
    near = tuple(f"n{i + 1}" for i in range(n))
    far = tuple(f"f{i + 1}" for i in range(n))
    r = (lambda node: r_ohm[node]) if isinstance(r_ohm, dict) else (lambda node: r_ohm)
    src = near[driven]
    elements = [VoltageSource("VS", "s", "0", wave), Resistor(f"R{src}", "s", src, r(src))]
    elements += [Resistor(f"R{p}", p, "0", r(p)) for p in near + far if p != near[driven]]
    elements += [MTL("M", near, far, ll, cc, length_m)] + list(extra)
    return Circuit(nodes=("s",) + near + far + tuple(extra_nodes), elements=elements, probes=near + far)


def broken(monkeypatch, fault: str):
    """Replace mtl.modal_decomposition by one that returns a deliberately wrong modal model."""
    good = mtl.modal_decomposition

    def bad(*args, **kwargs):
        d = good(*args, **kwargs)
        if fault == "swap_z":
            return replace(d, z_mode_ohm=d.z_mode_ohm[::-1].copy())
        if fault == "scale_z":
            return replace(d, z_mode_ohm=d.z_mode_ohm * np.array([1.1] + [1.0] * (len(d.z_mode_ohm) - 1)))
        if fault == "swap_delay":
            return replace(d, delay_s=d.delay_s[::-1].copy())
        if fault == "ti_equals_tv":
            return replace(d, t_i=d.t_v.copy())
        raise AssertionError(fault)

    monkeypatch.setattr(mtl, "modal_decomposition", bad)


# ------------------------------------------------------------------- gate 1: analytic homogeneous coupler

AN_C11, AN_CM, AN_ER, AN_LEN = 100e-12, 20e-12, 4.0, 0.1
AN_C = np.array([[AN_C11, -AN_CM], [-AN_CM, AN_C11]])
AN_L = AN_ER / C0_M_PER_S ** 2 * _symmetric_2x2_inverse(AN_C11, -AN_CM)   # L = μ0ε0εr·C⁻¹, exactly symmetric
AN_TD = AN_LEN * math.sqrt(AN_ER) / C0_M_PER_S                           # both modes: homogeneous
AN_H = AN_TD / 40                                                         # h divides the (single) modal delay


def analytic_metrics():
    """GATE 1 run: ideal step 0 → 1 V at t = 0 in series with line 1's near-end resistor, all four ports
    in the scalar Z0 = √(Z_e·Z_o) (the oracle's ``PairModes.z0_ohm``), h = Td/40 (h divides the modal
    delay, so an ideal step arrives on a sample: no interpolation error), 10·Td. Returns the run, the
    plateau error (relative, victim near end, every sample with 0 < t < 2·Td), the far-end crosstalk
    (max |v(f2)| over the run, V) and the oracle values."""
    modes = crosstalk.symmetric_pair(AN_L, AN_C)
    z0 = modes.z0_ohm
    k = crosstalk.coupling_coefficient(AN_L, AN_C)
    plateau = crosstalk.homogeneous_next_plateau(k) * V_S / 2              # per volt launched, V_A = v_s/2
    res = tr.simulate(pair_circuit(AN_L, AN_C, AN_LEN, Step(0.0, V_S), r_ohm=z0), step_s=AN_H,
                      stop_s=10 * AN_TD)
    t = res.times_s
    inside = (t > 0.0) & (t < 2 * AN_TD * (1 - 1e-9))
    near2 = res.node_voltages_v["n2"][inside]
    plateau_err = float(np.max(np.abs(near2 - plateau)) / plateau)
    fext = float(np.max(np.abs(res.node_voltages_v["f2"])))
    return res, inside, plateau, plateau_err, fext, z0


def test_gate_analytic_homogeneous_coupler(si_row):
    """GATE (brief, amended 2026-12-02): homogeneous 2-line case, L = μ0ε0·εr·C⁻¹ (εr 4.0) built exactly
    from a chosen symmetric C (C11 100 pF/m, Cm 20 pF/m, 0.1 m), all four ports in √(Z_e·Z_o): far-end
    crosstalk ≤ 1e-6 of the swing (the launched swing V_A = v_s/2: the matched coupler presents the
    termination) and the near-end plateau equal to ``homogeneous_next_plateau(k)``·V_A within 1e-6
    relative."""
    res, inside, plateau, plateau_err, fext, _ = analytic_metrics()
    assert inside.sum() == 79                                       # samples h … 79·h, 2·Td = 80·h
    print(f"\nanalytic coupler: plateau {plateau:.12g} V, max relative error {plateau_err:.3g}; far-end "
          f"crosstalk max |v| {fext:.3g} V ({fext / (V_S / 2):.3g} of V_A)")
    si_row("0.2-analytic-plateau", plateau_err, 1e-6, case="victim near end")
    assert plateau_err <= 1e-6
    si_row("0.2-analytic-fext", fext, 1e-6 * (V_S / 2), case="victim far end")
    assert fext <= 1e-6 * (V_S / 2)
    # sanity (not the gate): the matched coupler's aggressor near end reads V_A over the same window
    np.testing.assert_allclose(res.node_voltages_v["n1"][inside], V_S / 2, rtol=1e-9)


def test_analytic_coupler_matches_the_exact_pair_solution_at_every_sample():
    """Beyond the gate: every sample of all four ports against ``symmetric_pair_voltages`` (pi
    terminations R_g = Z0, no R_b), except the instants m·Td where an ideal step arrives (left- vs
    right-continuity), within 1e-9 of v_s (the source EMF)."""
    res, _, _, _, _, z0 = analytic_metrics()
    t = res.times_s
    exact = crosstalk.symmetric_pair_voltages(t, l_h_per_m=AN_L, c_f_per_m=AN_C, length_m=AN_LEN,
                                              source=lattice.step(V_S), near=crosstalk.PiTermination(z0),
                                              far=crosstalk.PiTermination(z0))
    arrival = np.abs(t / AN_TD - np.rint(t / AN_TD)) < 1e-6
    for probe, want in (("n1", exact.near_1_v), ("n2", exact.near_2_v), ("f1", exact.far_1_v),
                        ("f2", exact.far_2_v)):
        err = np.abs(res.node_voltages_v[probe] - want)[~arrival]
        assert err.max() <= 1e-9 * V_S, (probe, err.max())


@pytest.mark.parametrize("fault", ["swap_z", "scale_z", "swap_delay", "ti_equals_tv"])
def test_gate_analytic_can_fail(monkeypatch, fault, si_row):
    """The analytic gate with a broken modal model. Modal impedances swapped (even ↔ odd): the plateau
    changes sign (error 2), but the far end stays 0, because the swapped model is still a matched
    homogeneous coupler (k → −k). One modal impedance 10 % high: both metrics fail. Swapped modal
    delays and T_I = T_V are no-ops here (homogeneous: one delay; a symmetric pair's T_V is orthogonal,
    so T_V⁻ᵀ = T_V): the gate cannot see them, the reciprocity gate sees T_I = T_V."""
    si_row("0.2-can-fail", case="analytic coupler, broken modal model")
    broken(monkeypatch, fault)
    _, _, _, plateau_err, fext, _ = analytic_metrics()
    print(f"\nanalytic gate, fault {fault}: plateau error {plateau_err:.3g}, far end {fext:.3g} V")
    if fault == "swap_z":
        assert plateau_err > 1e-6 and fext <= 1e-6 * (V_S / 2)
    elif fault == "scale_z":
        assert plateau_err > 1e-6 and fext > 1e-6 * (V_S / 2)
    else:
        assert plateau_err <= 1e-6 and fext <= 1e-6 * (V_S / 2)


# --------------------------------------------------------------------- gate 2: decoupled lines = TLines

DEC_LEN = 0.1
DEC_LINES = ((50.0, 1.5e8), (75.0, 2.0e8))          # (Z0 Ω, velocity m/s) of the two lines: all different
DEC_H = 13e-12                                       # not a divisor of either delay (0.667 ns, 0.5 ns)


def _decoupled_elements(as_mtl: bool):
    """Line 1: ramp 0 → 1 V over 0.2 ns behind 25 Ω, far end 100 Ω ∥ 1 pF. Line 2: an ideal step
    0 → 0.7 V at 0.1234 ns (between grid times: BE sub-steps, a mean-sampled sub-step) behind 10 Ω, far
    end 200 Ω. As one MTL with zero off-diagonals, or as two TLines with Z0 = √(l/c) and
    delay = length·√(l·c)."""
    ll = np.diag([z / v for z, v in DEC_LINES])
    cc = np.diag([1.0 / (z * v) for z, v in DEC_LINES])
    elements = [VoltageSource("VA", "a", "0", Step(0.0, 1.0, 0.0, 0.2e-9)), Resistor("RA", "a", "n1", 25.0),
                VoltageSource("VB", "b", "0", Step(0.0, 0.7, 0.1234e-9)), Resistor("RB", "b", "n2", 10.0),
                Resistor("RL1", "f1", "0", 100.0), Capacitor("CL1", "f1", "0", 1e-12),
                Resistor("RL2", "f2", "0", 200.0)]
    if as_mtl:
        elements.append(MTL("M", ("n1", "n2"), ("f1", "f2"), ll, cc, DEC_LEN))
    else:
        for i, name in enumerate(("T1", "T2")):
            l_i, c_i = ll[i, i], cc[i, i]
            elements.append(TLine(name, f"n{i + 1}", f"f{i + 1}", math.sqrt(l_i / c_i),
                                  DEC_LEN * math.sqrt(l_i * c_i)))
    return Circuit(nodes=("a", "b", "n1", "n2", "f1", "f2"), elements=elements,
                   probes=("n1", "n2", "f1", "f2"))


def decoupled_errors():
    got = tr.simulate(_decoupled_elements(True), step_s=DEC_H, stop_s=8e-9)
    ref = tr.simulate(_decoupled_elements(False), step_s=DEC_H, stop_s=8e-9)
    errs = {p: float(np.max(np.abs(got.node_voltages_v[p] - ref.node_voltages_v[p]))
                     / np.max(np.abs(ref.node_voltages_v[p]))) for p in ref.node_voltages_v}
    return got, ref, errs


def test_gate_decoupled_lines_reproduce_two_tlines(si_row):
    """GATE: off-diagonals 0 → the MTL reproduces two independent TLines within 1e-9 relative at every
    probe (two different lines, so a mode swapped between them shows; a capacitive load and an ideal
    step between grid times, so trapezoidal, BE sub-steps and interpolated history at sub-step times
    all take part). The linear run keeps its factorization count: the same as the TLine run's.

    The ideal step reaches line 2 at a non-commensurate h (DEC_H divides neither delay): against the
    exact solution its arrival sample has an O(swing) error, the same in both runs. This compares the
    engine against itself, so it is outside the carry "ideal steps only with h dividing every delay",
    which protects comparisons against analytic or oracle truth (coordinator ruling 2026-12-02)."""
    got, ref, errs = decoupled_errors()
    print(f"\ndecoupled lines vs two TLines, max relative difference per probe: "
          f"{ {p: f'{e:.3g}' for p, e in errs.items()} }; factorizations {got.n_factorizations} vs "
          f"{ref.n_factorizations}")
    si_row("0.2-decoupled", max(errs.values()), 1e-9, case="every probe")
    assert max(errs.values()) <= 1e-9
    assert got.be_intervals >= 1 and got.n_solves == ref.n_solves
    assert got.n_factorizations == ref.n_factorizations


def test_gate_decoupled_can_fail(monkeypatch, si_row):
    si_row("0.2-can-fail", case="decoupled lines, broken modal model")
    broken(monkeypatch, "swap_z")
    _, _, errs = decoupled_errors()
    print(f"\ndecoupled gate, impedances swapped: {max(errs.values()):.3g}")
    assert max(errs.values()) > 1e-9


# -------------------------------------------------------------------------------- gate 4: reciprocity

RECIP_CASES = {
    # asymmetric (L11 ≠ L22, C11 ≠ C22) and inhomogeneous (L·C not a multiple of the identity) lines
    "pair": (np.array([[420e-9, 70e-9], [70e-9, 310e-9]]), np.array([[95e-12, -14e-12], [-14e-12, 125e-12]])),
    "three": (np.array([[400e-9, 80e-9, 30e-9], [80e-9, 350e-9, 60e-9], [30e-9, 60e-9, 300e-9]]),
              np.array([[100e-12, -15e-12, -3e-12], [-15e-12, 120e-12, -12e-12], [-3e-12, -12e-12, 90e-12]])),
}
RECIP_LEN, RECIP_H, RECIP_R = 0.07, 6.1e-12, 50.0


def reciprocity_errors(ll, cc):
    """Aggressor i, victim j vs aggressor j, victim i, for every pair (i, j): near-end (NEXT) and far-end
    (FEXT) victim waveforms, max relative difference. Ramp 0 → 1 V over 0.15 ns behind 50 Ω; every port
    in 50 Ω (equal terminations at the swapped ports: reciprocity for NEXT, reciprocity plus the line's
    end-to-end symmetry for FEXT)."""
    n = ll.shape[0]
    wave = Step(0.0, V_S, 0.0, 0.15e-9)
    runs = [tr.simulate(pair_circuit(ll, cc, RECIP_LEN, wave, r_ohm=RECIP_R, driven=i, n=n), step_s=RECIP_H,
                        stop_s=6e-9).node_voltages_v for i in range(n)]
    out = {}
    for i in range(n):
        for j in range(i + 1, n):
            for end in ("n", "f"):
                a, b = runs[i][f"{end}{j + 1}"], runs[j][f"{end}{i + 1}"]
                out[f"{end}{i + 1}{j + 1}"] = float(np.max(np.abs(a - b)) / np.max(np.abs(b)))
    return out


@pytest.mark.parametrize("case", sorted(RECIP_CASES))
def test_gate_reciprocity_swapping_aggressor_and_victim(case, si_row):
    """GATE: swapping aggressor and victim gives the same coupled waveform within 1e-9 relative, near
    and far end, for an asymmetric inhomogeneous pair (a symmetric pair would pass by geometry alone)
    and a 3-conductor line (every pair)."""
    errs = reciprocity_errors(*RECIP_CASES[case])
    print(f"\nreciprocity ({case}): {', '.join(f'{k} {v:.3g}' for k, v in errs.items())}")
    si_row("0.2-reciprocity", max(errs.values()), 1e-9, case=case)
    assert max(errs.values()) <= 1e-9


def test_gate_reciprocity_can_fail(monkeypatch, si_row):
    """T_I = T_V is exact for a symmetric pair and for decoupled lines (T_V orthogonal there), so the
    other gates cannot see it; for an asymmetric pair it breaks reciprocity, and this gate shows it."""
    si_row("0.2-can-fail", case="reciprocity, broken modal model")
    broken(monkeypatch, "ti_equals_tv")
    errs = reciprocity_errors(*RECIP_CASES["pair"])
    print(f"\nreciprocity gate, T_I = T_V: {max(errs.values()):.3g}")
    assert max(errs.values()) > 1e-9


# ------------------------------------------------------------------- gate 3: FEM coupled microstrip

needs_rust = pytest.mark.skipif("rust" not in meshing.available(),
                                reason="the rust mesher (coppermesh, tools/mesher_rs) is not built here")

FEM_W, FEM_S, FEM_H, FEM_ER = 0.3, 0.3, 0.2, 4.3      # mm, mm, mm, εr; t = 0 (zero-thickness strips)
FEM_CLEARANCE_MM = 12.0                               # box from the copper (task 0.3b's open-microstrip box)
FEM_PLANE_T_MM = 0.035
FEM_LEN, FEM_RISE, FEM_R = 0.05, 0.5e-9, 50.0
FEM_STOP = 4e-9                                       # the ramp plus about 13 modal delays
PI_50 = crosstalk.PiTermination(FEM_R)                # 50 Ω from each line to ground, no R_b


@functools.lru_cache(maxsize=None)
def fem_extraction():
    from coppernicus.engine.si.xsection import (
        Conductor,
        CrossSection,
        DielectricBand,
        DomainBox,
        PolygonShape,
        SegmentShape,
    )
    from coppernicus.engine.si.xsection_accuracy import extract

    strips = (("A", -FEM_S / 2 - FEM_W, -FEM_S / 2), ("B", FEM_S / 2, FEM_S / 2 + FEM_W))
    x = FEM_S / 2 + FEM_W + FEM_CLEARANCE_MM
    plane = Conductor("GND", "reference", (PolygonShape.rectangle(-x, x, -FEM_PLANE_T_MM, 0.0),))
    signals = tuple(Conductor(n, "signal", (SegmentShape((x0, FEM_H), (x1, FEM_H)),)) for n, x0, x1 in strips)
    section = CrossSection((plane,) + signals, (DielectricBand(0.0, FEM_H, FEM_ER),),
                           DomainBox(-x, x, -FEM_PLANE_T_MM, FEM_H + FEM_CLEARANCE_MM))
    return extract(section)


def symmetrised(m: np.ndarray) -> np.ndarray:
    """The FEM matrix made an exactly symmetric pair: averaged with its transpose (equal off-diagonals),
    then the two diagonal entries replaced by their mean (L11 = L22, C11 = C22). Fed to the MTL AND to
    the oracle, which needs exact symmetry."""
    s = 0.5 * (m + m.T)
    d = 0.5 * (s[0, 0] + s[1, 1])
    s[0, 0] = s[1, 1] = d
    return s


def fem_matrices():
    ex = fem_extraction()
    return symmetrised(np.array(ex.l_h_per_m)), symmetrised(np.array(ex.c_f_per_m)), ex


def fem_errors(h):
    """Max |engine − exact| (V) over every sample of each of the four ports at step h, and the run."""
    ll, cc, _ = fem_matrices()
    res = tr.simulate(pair_circuit(ll, cc, FEM_LEN, Step(0.0, V_S, 0.0, FEM_RISE), r_ohm=FEM_R), step_s=h,
                      stop_s=FEM_STOP)
    exact = crosstalk.symmetric_pair_voltages(res.times_s, l_h_per_m=ll, c_f_per_m=cc, length_m=FEM_LEN,
                                              source=lattice.Ramp(0.0, V_S, 0.0, FEM_RISE),
                                              near=PI_50, far=PI_50)
    want = {"n1": exact.near_1_v, "n2": exact.near_2_v, "f1": exact.far_1_v, "f2": exact.far_2_v}
    return {p: float(np.max(np.abs(res.node_voltages_v[p] - w))) for p, w in want.items()}, res


@functools.lru_cache(maxsize=None)
def fem_errors_at(j: int):
    """fem_errors at h0/2**j, cached (shared by the gate's clauses; never used with a monkeypatched
    model or history)."""
    return fem_errors(fem_h0()[0] / 2 ** j)


def fem_h0():
    ll, cc, _ = fem_matrices()
    m = crosstalk.symmetric_pair(ll, cc)
    td_e, td_o = FEM_LEN / m.v_even_m_per_s, FEM_LEN / m.v_odd_m_per_s
    return min(td_e, td_o) / 50, td_e, td_o


def fem_launched_swing_v() -> float:
    """The aggressor's launched swing (V), the FEM gate's "swing" (coordinator ruling 2026-12-02): the step
    at the aggressor's near end before any reflection returns, EMF·Z/(Z + Rs) per mode, the source's
    v_s/2 into each of the even and odd modes (``symmetric_pair_voltages``' decomposition, pi
    terminations without R_b): v_s/2·(Z_e/(Rs + Z_e) + Z_o/(Rs + Z_o)), Z_e and Z_o the oracle's."""
    ll, cc, _ = fem_matrices()
    m = crosstalk.symmetric_pair(ll, cc)
    return V_S / 2 * sum(lattice.launch_factor(FEM_R, z) for z in (m.z_even_ohm, m.z_odd_ohm))


def fem_interpolation_bound_v_per_s(h: float) -> dict:
    """K per end (V/s) at step h, computed from the oracle's modes and lattice coefficients only (not from
    the engine): the analytic bound of the linear interpolation of the modal history, as
    ``tests/test_si_tline.py`` derives it for one line (task 0.1b's amended non-commensurate gate),
    applied per mode. The pi terminations without R_b decouple the modes exactly, so each mode is a scalar
    line (Z_m, Td_m) between 50 Ω ends driven by v_s/2 (the oracle's even/odd decomposition); a line's
    voltage is V_even ± V_odd, so per probe the two modes' errors add. A mode whose delay is a multiple of
    h is read at solve times: no error. For the other: the launched wave w = 2·incident has a slope
    change D_1 = 2·α·(v_s/2)/t_r at each of the source's two ramp corners (α = Z_m/(50 + Z_m),
    ``lattice.launch_factor``); on traversal m it carries D_m = D_1·|Γ|^(m−1) (Γ =
    ``lattice.reflection_coefficient``(50, Z_m), equal at both ends); interpolating across a corner errs
    by at most D_m·h/4 (both corners counted on every traversal, conservative); the error of the delayed
    wave E reaches the end's voltage through (1 + Γ)/2 and its reflected wave through Γ, so
    A_m = |Γ|·A_(m−1) + 2·D_m·h/4 and the end of traversal m (far for odd m, near for even m) gains
    (1 + Γ)/2·A_m; summed over every traversal in the window (not maximised: overlapping windows add)."""
    ll, cc, _ = fem_matrices()
    m = crosstalk.symmetric_pair(ll, cc)
    k = {"near": 0.0, "far": 0.0}
    for z, v in ((m.z_even_ohm, m.v_even_m_per_s), (m.z_odd_ohm, m.v_odd_m_per_s)):
        td = FEM_LEN / v
        if abs(td / h - round(td / h)) <= 1e-9 * td / h:
            continue
        alpha = lattice.launch_factor(FEM_R, z)
        g = lattice.reflection_coefficient(FEM_R, z)
        d1 = 2 * alpha * (V_S / 2) / FEM_RISE
        a = 0.0
        for trav in range(1, math.ceil(FEM_STOP / td) + 2):
            a = abs(g) * a + 2 * d1 * abs(g) ** (trav - 1) / 4
            k["far" if trav % 2 else "near"] += (1 + g) / 2 * a
    return k


ENDS = (("near", ("n1", "n2")), ("far", ("f1", "f2")))


def bound_ratios(errors: dict, h: float) -> dict:
    """Each end's max error over its two ports divided by K·h."""
    k = fem_interpolation_bound_v_per_s(h)
    return {end: max(errors[p] for p in probes) / (k[end] * h) for end, probes in ENDS}


@needs_rust
def test_gate_fem_coupled_microstrip_against_the_exact_pair_solution(si_row):
    """GATE (brief, amended 2026-12-02, coordinator ruling): FEM L and C of a coupled microstrip (task 0.3b's
    ``extract``: w 0.3 mm, s 0.3 mm, h 0.2 mm, εr 4.3, t 0, box 12 mm from the copper), symmetrised
    (``symmetrised``), 50 mm, 0 → 1 V ramp over 0.5 ns from t = 0 behind 50 Ω, every port in 50 Ω (pi
    terminations, no R_b), 4 ns: the four port waveforms against ``symmetric_pair_voltages`` with the same
    matrices and terminations. Max difference ≤ 1e-3 of the swing at h0 = (smallest modal delay)/50, and at
    every h of h0 … h0/8 within the analytic linear-interpolation bound K·h
    (``fem_interpolation_bound_v_per_s``, per end), with overall observed order log2(e(h0)/e(h0/8))/3 ≥ 1
    over the three halvings. Swing = the aggressor's launched swing (``fem_launched_swing_v``). The error
    is not monotone per halving (it is set by each modal delay modulo h, ``tline.py`` "Accuracy"): the
    successive orders are printed, not asserted. Printed for information: the error relative to each
    victim port's own peak, and the weak-coupling NEXT/FEXT estimates (50 Ω does not match these lines)."""
    ll, cc, ex = fem_matrices()
    h0, td_e, td_o = fem_h0()
    swing = fem_launched_swing_v()
    runs = [fem_errors_at(j) for j in range(4)]
    errs = [max(e.values()) for e, _ in runs]
    ratios = [bound_ratios(e, h0 / 2 ** j) for j, (e, _) in enumerate(runs)]
    orders = [math.log2(a / b) for a, b in zip(errs, errs[1:])]
    overall = math.log2(errs[0] / errs[3]) / 3
    m = crosstalk.symmetric_pair(ll, cc)
    weak = dict(length_m=FEM_LEN, rise_s=FEM_RISE, v_aggressor_v=swing)
    print(f"\nFEM pair: Z_e {m.z_even_ohm:.4f} Ω, Z_o {m.z_odd_ohm:.4f} Ω, Td_e {td_e * 1e12:.3f} ps, "
          f"Td_o {td_o * 1e12:.3f} ps, extraction error estimate {ex.error_estimate_pct:.3g} % "
          f"(within target: {ex.within_target}); h0 = {h0 * 1e12:.4f} ps; launched swing {swing:.6f} V")
    for j, (e, res) in enumerate(runs):
        peak = {p: float(np.max(np.abs(res.node_voltages_v[p]))) for p in ("n2", "f2")}
        print(f"  h0/{2 ** j}: Td_e/h {td_e / (h0 / 2 ** j):.4f}, max error / swing {errs[j] / swing:.4g}; "
              f"error / K·h near {ratios[j]['near']:.3f}, far {ratios[j]['far']:.3f}; information: victim "
              f"error / own peak near {e['n2'] / peak['n2']:.3g} (peak {peak['n2']:.4g} V), far "
              f"{e['f2'] / peak['f2']:.3g} (peak {peak['f2']:.4g} V)")
    print(f"  successive orders {[f'{p:.3f}' for p in orders]}, over the three halvings {overall:.3f}")
    res = runs[0][1]
    print(f"  weak-coupling estimates (information only; matched-line formulas, V_A = launched swing): "
          f"NEXT {crosstalk.next_peak_v(ll, cc, **weak):.4g} V, "
          f"FEXT {crosstalk.fext_peak_v(ll, cc, **weak):.4g} V "
          f"(modal delay spread {crosstalk.modal_delay_spread_s(ll, cc, FEM_LEN) * 1e12:.3g} ps vs rise "
          f"{FEM_RISE * 1e12:.0f} ps); engine victim peaks: near {res.node_voltages_v['n2'].max():.4g} V, "
          f"far {res.node_voltages_v['f2'].min():.4g} V")
    si_row("0.2-fem", errs[0], 1e-3 * swing, case="h0")
    assert errs[0] <= 1e-3 * swing
    si_row("0.2-fem-bound", max(r for rr in ratios for r in rr.values()), 1.0, case="h0 to h0/8, both ends")
    assert all(r <= 1.0 for rr in ratios for r in rr.values())
    si_row("0.2-fem-order", overall, 1.0, case="three halvings", rule="ge")
    assert overall >= 1.0


def chosen_modes_pair():
    """A symmetric inhomogeneous pair built from chosen modes (Z_e 60, Z_o 45 Ω; εeff 3.24 and 2.89, so
    Td_e/Td_o = 18/17 on any length): (L, C, v_even, v_odd)."""
    c0 = C0_M_PER_S
    (z_e, v_e), (z_o, v_o) = (60.0, c0 / 1.8), (45.0, c0 / 1.7)
    l_e, c_e, l_o, c_o = z_e / v_e, 1 / (z_e * v_e), z_o / v_o, 1 / (z_o * v_o)
    ll = np.array([[(l_e + l_o) / 2, (l_e - l_o) / 2], [(l_e - l_o) / 2, (l_e + l_o) / 2]])
    cc = np.array([[(c_e + c_o) / 2, -(c_o - c_e) / 2], [-(c_o - c_e) / 2, (c_e + c_o) / 2]])
    return ll, cc, v_e, v_o


def test_commensurate_modal_delays_give_the_exact_pair_solution():
    """Beyond the gate: the pair of ``chosen_modes_pair`` (Td_e/Td_o = 18/17), h = Td_o/34, so h divides
    both modal delays (Td_e = 36·h): with the FEM gate's ramp and terminations, every sample of the four
    ports equals ``symmetric_pair_voltages`` within 1e-9 of v_s (the source EMF), the ramp's 0.5 ns
    corner off the grid. The modal method adds no error of its own: what the FEM gate measures is the
    history's interpolation."""
    ll, cc, v_e, v_o = chosen_modes_pair()
    h = FEM_LEN / v_o / 34
    assert abs(FEM_LEN / v_e / h - 36) < 1e-9
    assert abs(FEM_RISE / h - round(FEM_RISE / h)) > 1e-3                 # the ramp corner off the grid
    res = tr.simulate(pair_circuit(ll, cc, FEM_LEN, Step(0.0, V_S, 0.0, FEM_RISE), r_ohm=FEM_R), step_s=h,
                      stop_s=FEM_STOP)
    exact = crosstalk.symmetric_pair_voltages(res.times_s, l_h_per_m=ll, c_f_per_m=cc, length_m=FEM_LEN,
                                              source=lattice.Ramp(0.0, V_S, 0.0, FEM_RISE),
                                              near=PI_50, far=PI_50)
    for probe, want in (("n1", exact.near_1_v), ("n2", exact.near_2_v), ("f1", exact.far_1_v),
                        ("f2", exact.far_2_v)):
        assert np.max(np.abs(res.node_voltages_v[probe] - want)) <= 1e-9 * V_S, probe


SEC_FRACTIONS = (0.25, 0.75)                          # of FEM_LEN: two unequal sections


def several_mtls_circuit(sections, *, pair=True, three=True):
    """Several MTLs in one circuit. The pair of ``chosen_modes_pair`` as ``len(sections)`` MTLs in series
    (lengths sections·FEM_LEN; junction nodes j<k>_1, j<k>_2), the FEM gate's ramp behind 50 Ω into
    conductor 1, every other port 50 Ω to ground; and an independent 3-conductor line
    (``RECIP_CASES["three"]``, RECIP_LEN, nodes tn*/tf*) driven by the same ramp in the same way. Either
    part may be left out."""
    wave = Step(0.0, V_S, 0.0, FEM_RISE)
    nodes, elements, probes = [], [], []
    if pair:
        ll, cc, _, _ = chosen_modes_pair()
        ends = [("n1", "n2")] + [(f"j{k}_1", f"j{k}_2") for k in range(1, len(sections))] + [("f1", "f2")]
        elements += [VoltageSource("VS", "s", "0", wave), Resistor("Rn1", "s", "n1", FEM_R)]
        elements += [Resistor(f"R{p}", p, "0", FEM_R) for p in ("n2", "f1", "f2")]
        elements += [MTL(f"M{k + 1}", ends[k], ends[k + 1], ll, cc, f * FEM_LEN)
                     for k, f in enumerate(sections)]
        nodes += ["s"] + [p for end in ends for p in end]
        probes += ["n1", "n2", "f1", "f2"]
    if three:
        l3, c3 = RECIP_CASES["three"]
        near, far = ("tn1", "tn2", "tn3"), ("tf1", "tf2", "tf3")
        elements += [VoltageSource("VT", "ts", "0", wave), Resistor("Rtn1", "ts", "tn1", RECIP_R)]
        elements += [Resistor(f"R{p}", p, "0", RECIP_R) for p in near[1:] + far]
        elements += [MTL("M3C", near, far, l3, c3, RECIP_LEN)]
        nodes += ["ts", *near, *far]
        probes += [*near, *far]
    return Circuit(nodes=tuple(nodes), elements=elements, probes=tuple(probes))


def several_mtls_errors():
    """Max relative difference per probe (max |a − b| / max |b|) of the several-MTL run against the
    single pair line run alone and the 3-conductor line run alone, and the pair's max |Δ| (V) against
    ``symmetric_pair_voltages`` of the whole line."""
    _, _, v_e, v_o = chosen_modes_pair()
    h = FEM_LEN / v_o / 68
    run = functools.partial(tr.simulate, step_s=h, stop_s=FEM_STOP)
    got = run(several_mtls_circuit(SEC_FRACTIONS))
    one = run(several_mtls_circuit((1.0,), three=False))
    alone = run(several_mtls_circuit((), pair=False))
    assert np.array_equal(got.times_s, one.times_s) and np.array_equal(got.times_s, alone.times_s)
    rel = {p: float(np.max(np.abs(got.node_voltages_v[p] - ref.node_voltages_v[p]))
                    / np.max(np.abs(ref.node_voltages_v[p])))
           for ref in (one, alone) for p in ref.node_voltages_v}
    ll, cc, _, _ = chosen_modes_pair()
    exact = crosstalk.symmetric_pair_voltages(got.times_s, l_h_per_m=ll, c_f_per_m=cc, length_m=FEM_LEN,
                                              source=lattice.Ramp(0.0, V_S, 0.0, FEM_RISE),
                                              near=PI_50, far=PI_50)
    oracle = {p: float(np.max(np.abs(got.node_voltages_v[p] - w)))
              for p, w in (("n1", exact.near_1_v), ("n2", exact.near_2_v), ("f1", exact.far_1_v),
                           ("f2", exact.far_2_v))}
    return rel, oracle, h, (v_e, v_o)


def test_several_mtls_in_one_circuit_two_sections_give_the_single_line():
    """Several MTLs in one circuit share one device (``MTLDevice``: block-diagonal transforms,
    concatenated branches, delays and history columns). The pair of ``chosen_modes_pair`` split into two
    unequal sections in series (1/4 and 3/4 of 50 mm, so a section given the other's length shows;
    swapping the two sections' delays leaves a uniform line, invisible by construction), with an
    independent 3-conductor line in the same circuit (a history column read across lines shows);
    h = Td_odd/68 divides every modal delay of both sections (17·h and 18·h, 51·h and 54·h). Every pair
    port within 1e-9 relative of one line of the summed length run alone, and within 1e-9 of v_s (the
    source EMF) of ``symmetric_pair_voltages`` (both exact at this h); every port of the 3-conductor line
    within 1e-9 relative of its own run alone (an engine-vs-engine check: its modal delays need not be
    multiples of h)."""
    rel, oracle, h, (v_e, v_o) = several_mtls_errors()
    for f in SEC_FRACTIONS:
        for v in (v_e, v_o):
            n = f * FEM_LEN / v / h
            assert abs(n - round(n)) < 1e-9, (f, n)
    print(f"\nseveral MTLs: max relative difference per probe {({p: f'{e:.3g}' for p, e in rel.items()})}; "
          f"pair vs exact {({p: f'{e:.3g}' for p, e in oracle.items()})} V")
    assert max(rel.values()) <= 1e-9
    assert max(oracle.values()) <= 1e-9 * V_S


@needs_rust
def test_gate_fem_can_fail(monkeypatch, si_row):
    """The FEM gate's first clause with the two modal delays swapped (even ↔ odd): the error at h0 exceeds
    1e-3 of the launched swing."""
    si_row("0.2-can-fail", case="FEM pair, modal delays swapped")
    h0, _, _ = fem_h0()
    swing = fem_launched_swing_v()
    broken(monkeypatch, "swap_delay")
    e, _ = fem_errors(h0)
    print(f"\nFEM gate, modal delays swapped: {max(e.values()) / swing:.3g} of swing")
    assert max(e.values()) > 1e-3 * swing


@needs_rust
def test_gate_fem_bound_can_fail(monkeypatch, si_row):
    """The FEM gate with a deliberately wrong history interpolation: ``History.interpolate`` monkeypatched
    to a hold (the earlier sample's value, no interpolation). A hold errs by up to the wave's slope times
    h on every ramp, not only near a slope corner: both the first clause (e(h0) ≤ 1e-3 of the launched
    swing) and the K·h clause (some step above K·h) fail."""
    si_row("0.2-can-fail", case="FEM pair, history held")
    def hold(self, q, cols, late_tol_s):
        lo, _, _ = self.brackets(q, late_tol_s)
        return self.values()[lo, cols]

    monkeypatch.setattr(tline.History, "interpolate", hold)
    h0, _, _ = fem_h0()
    swing = fem_launched_swing_v()
    errs = [fem_errors(h0 / 2 ** j)[0] for j in range(4)]
    ratios = [bound_ratios(e, h0 / 2 ** j) for j, e in enumerate(errs)]
    e0 = max(errs[0].values()) / swing
    print(f"\nFEM gate, hold in place of interpolation: error at h0 {e0:.3g} of swing; error / K·h "
          f"{[{k: f'{v:.3g}' for k, v in r.items()} for r in ratios]}")
    assert e0 > 1e-3
    assert max(r for rr in ratios for r in rr.values()) > 1.0


@needs_rust
def test_raw_fem_matrices_are_valid_lines_and_symmetrised_for_the_oracle():
    """The raw FEM L and C are symmetric matrices (to rounding) of a pair that is not exactly symmetric
    (L11 ≠ L22, C11 ≠ C22 by about 1e-5 to 1e-4, task 0.3b): the MTL accepts them as they are; the oracle
    needs an exact symmetric pair and refuses them; ``symmetrised`` makes one, used for both. A matrix
    whose off-diagonals differ beyond 1e-9 is refused (``test_invalid_matrices_raise_naming_the_line``)."""
    ex = fem_extraction()
    raw_l, raw_c = np.array(ex.l_h_per_m), np.array(ex.c_f_per_m)
    pair_circuit(raw_l, raw_c, FEM_LEN, Dc(0.0), r_ohm=FEM_R)
    mtl.modal_decomposition(raw_l, raw_c, FEM_LEN)
    with pytest.raises(ValueError, match="not a symmetric pair"):
        crosstalk.symmetric_pair(raw_l, raw_c)
    ll, cc, _ = fem_matrices()
    crosstalk.symmetric_pair(ll, cc)
    pair_circuit(ll, cc, FEM_LEN, Dc(0.0), r_ohm=FEM_R)


# ------------------------------------------------------------------------- the modal decomposition

def _offdiag_rel(m: np.ndarray) -> float:
    return float(np.max(np.abs(m - np.diag(np.diag(m)))) / np.max(np.abs(np.diag(m))))


@pytest.mark.parametrize("case", sorted(RECIP_CASES))
def test_modal_decomposition_identities(case):
    """T_Iᵀ·T_V = 1; T_V⁻¹·L·T_I and T_I⁻¹·C·T_V diagonal (the modal L and C); the modal impedances
    √(L_m/C_m), the delays length·√(eigenvalues of L·C), velocities 1/√(…), fastest first; Z_C =
    T_V·Z_m·T_I⁻¹ symmetric; T_V's columns of unit length, each with its largest entry positive."""
    ll, cc = RECIP_CASES[case]
    d = mtl.modal_decomposition(ll, cc, RECIP_LEN)
    n = ll.shape[0]
    np.testing.assert_allclose(d.t_i.T @ d.t_v, np.eye(n), atol=1e-9)
    lm = np.linalg.inv(d.t_v) @ ll @ d.t_i
    cm = np.linalg.inv(d.t_i) @ cc @ d.t_v
    assert _offdiag_rel(lm) <= 1e-9 and _offdiag_rel(cm) <= 1e-9
    np.testing.assert_allclose(d.z_mode_ohm, np.sqrt(np.diag(lm) / np.diag(cm)), rtol=1e-9)
    lam = np.sort(np.linalg.eigvals(ll @ cc).real)
    np.testing.assert_allclose(d.delay_s, RECIP_LEN * np.sqrt(lam), rtol=1e-9)
    np.testing.assert_allclose(d.velocity_m_per_s, 1.0 / np.sqrt(lam), rtol=1e-9)
    assert np.all(np.diff(d.delay_s) >= 0)
    zc = d.t_v @ np.diag(d.z_mode_ohm) @ np.linalg.inv(d.t_i)
    np.testing.assert_allclose(zc, zc.T, rtol=1e-9, atol=1e-9 * np.abs(zc).max())
    np.testing.assert_allclose(d.z_c_ohm, zc, rtol=1e-9, atol=1e-9 * np.abs(zc).max())
    np.testing.assert_allclose(np.linalg.norm(d.t_v, axis=0), 1.0, rtol=1e-9)
    for col in d.t_v.T:
        assert col[np.argmax(np.abs(col))] > 0


@pytest.mark.parametrize("homogeneous", [True, False], ids=["homogeneous", "inhomogeneous"])
def test_symmetric_pair_modes_are_even_and_odd(homogeneous):
    """A symmetric pair's modal impedances and delays are the oracle's exact even/odd ones. In the
    homogeneous case the two modes are degenerate (one velocity) and any basis is exact: the declared
    tie-break picks C's eigenvectors, the even and odd modes."""
    if homogeneous:
        ll, cc = AN_L, AN_C
    else:
        ll = np.array([[350e-9, 45e-9], [45e-9, 350e-9]])
        cc = np.array([[110e-12, -9e-12], [-9e-12, 110e-12]])
    m = crosstalk.symmetric_pair(ll, cc)
    d = mtl.modal_decomposition(ll, cc, AN_LEN)
    order = np.argsort(d.z_mode_ohm)                           # odd (lower Z) first
    np.testing.assert_allclose(d.z_mode_ohm[order], [m.z_odd_ohm, m.z_even_ohm], rtol=1e-9)
    np.testing.assert_allclose(d.delay_s[order], [AN_LEN / m.v_odd_m_per_s, AN_LEN / m.v_even_m_per_s],
                               rtol=1e-9)
    assert d.degenerate == (((0, 1),) if homogeneous else ())


# ------------------------------------------------------------------------------- checks and the engine

def _circuit_with(ll, cc, length=0.1, near=("n1", "n2"), far=("f1", "f2")):
    nodes = tuple(dict.fromkeys(p for p in near + far if p != "0"))
    elements = [MTL("M", near, far, ll, cc, length)] + [Resistor(f"R{p}", p, "0", 50.0) for p in nodes]
    return Circuit(nodes=nodes, elements=elements)


GOOD_L, GOOD_C = RECIP_CASES["pair"]


@pytest.mark.parametrize("ll, cc, match", [
    (GOOD_L + np.array([[0, 1e-12], [0, 0]]), GOOD_C, r"l_h_per_m is not symmetric"),
    (GOOD_L, GOOD_C + np.array([[0, 0], [1e-15, 0]]), r"c_f_per_m is not symmetric"),
    (GOOD_L, np.array([[95e-12, -150e-12], [-150e-12, 125e-12]]), r"c_f_per_m is not positive definite"),
    (np.array([[420e-9, 500e-9], [500e-9, 310e-9]]), GOOD_C, r"modal velocit"),
    (GOOD_L[:1, :1], GOOD_C, r"l_h_per_m must be 2 x 2"),
    (GOOD_L, np.array([[95e-12, np.nan], [np.nan, 125e-12]]), r"c_f_per_m must be finite"),
])
def test_invalid_matrices_raise_naming_the_line(ll, cc, match):
    with pytest.raises(CircuitError, match=r"'M'.*" + match):
        _circuit_with(ll, cc)
    with pytest.raises(ValueError, match=match):
        mtl.modal_decomposition(ll, cc, 0.1)


def test_invalid_length_ports_and_shorted_conductor_raise():
    with pytest.raises(CircuitError, match=r"'M'.*length_m"):
        _circuit_with(GOOD_L, GOOD_C, length=0.0)
    with pytest.raises(CircuitError, match=r"'M'.*2 near nodes and 1 far"):
        _circuit_with(GOOD_L, GOOD_C, far=("f1",))
    with pytest.raises(CircuitError, match=r"'M'.*conductor 2 has both ends on node 'n2'"):
        _circuit_with(GOOD_L, GOOD_C, far=("f1", "n2"))
    with pytest.raises(TypeError, match="near_nodes"):
        MTL("M", "n1", ("f1",), GOOD_L[:1, :1], GOOD_C[:1, :1], 0.1)


def test_modal_delay_shorter_than_the_step_raises_naming_the_line():
    c = pair_circuit(GOOD_L, GOOD_C, 1e-3, Step(0.0, 1.0, 0.0, 1e-9), r_ohm=50.0)
    shortest = mtl.modal_decomposition(GOOD_L, GOOD_C, 1e-3).delay_s.min()
    with pytest.raises(ValueError, match=r"'M'.*modal delay"):
        tr.simulate(c, step_s=1.01 * shortest, stop_s=1e-9)
    tr.simulate(c, step_s=shortest, stop_s=1e-9)                   # a delay equal to h runs


def test_mtl_is_a_dc_path_and_each_conductor_a_short_at_the_operating_point():
    """Far ends held only through the line (no resistor of their own on f1: a DC path through the
    conductor); at DC each conductor is a short, so f1 = n1 = 1 V·100/(10 + 100) through the far 100 Ω,
    and the victim stays at 0 V; the DC state holds for the whole run."""
    elements = [VoltageSource("VS", "s", "0", Dc(1.0)), Resistor("RS", "s", "n1", 10.0),
                Resistor("RF", "f1", "0", 100.0), Resistor("RN2", "n2", "0", 50.0),
                MTL("M", ("n1", "n2"), ("f1", "f2"), GOOD_L, GOOD_C, 0.07)]
    c = Circuit(nodes=("s", "n1", "n2", "f1", "f2"), elements=elements, probes=("n1", "f1", "n2", "f2"))
    res = tr.simulate(c, step_s=10e-12, stop_s=3e-9)
    for p, want in (("n1", 100 / 110), ("f1", 100 / 110), ("n2", 0.0), ("f2", 0.0)):
        np.testing.assert_allclose(res.node_voltages_v[p], want, atol=1e-12)


def test_a_loop_of_shorted_conductors_is_named():
    elements = [VoltageSource("VS", "a", "0", Dc(1.0)), Resistor("R", "a", "b", 1.0),
                MTL("M", ("b", "b"), ("c", "c"), GOOD_L, GOOD_C, 0.07), Resistor("RC", "c", "0", 1.0)]
    with pytest.raises(CircuitError, match=r"closes a loop.*'?M"):
        tr.simulate(Circuit(nodes=("a", "b", "c"), elements=elements), step_s=1e-11, stop_s=1e-10)


def test_assumptions_declare_the_modal_method():
    res = tr.simulate(pair_circuit(GOOD_L, GOOD_C, 0.07, Step(0.0, 1.0, 0.0, 1e-10), r_ohm=50.0),
                      step_s=7e-12, stop_s=1e-9)
    text = " ".join(res.assumptions)
    assert "modal decomposition" in text and "M" in text and "lines do not propagate jump times" in text
    assert "modal delay not a multiple of h" in text


def test_simulate_needs_no_import_of_mtl_in_any_import_order():
    """The MTL device registers itself: a fresh interpreter that imports only circuit and transient
    simulates an MTL, whichever of tline, mtl or transient it imports first."""
    body = ("from coppernicus.engine.si.circuit import MTL, Circuit, Resistor, VoltageSource, Dc\n"
            "from coppernicus.engine.si import transient as tr\n"
            "c = Circuit(nodes=('a', 'f'), elements=[VoltageSource('V', 'a', '0', Dc(1.0)), "
            "MTL('M', ('a',), ('f',), [[3e-7]], [[1e-10]], 0.1), Resistor('R', 'f', '0', 50.0)], "
            "probes=('f',))\n"
            "assert abs(tr.simulate(c, 1e-11, 1e-10).node_voltages_v['f'][-1] - 1.0) < 1e-12\n")
    for first in ("", "import coppernicus.engine.si.tline\n", "import coppernicus.engine.si.mtl\n"):
        done = subprocess.run([sys.executable, "-c", first + body], capture_output=True, text=True)
        assert done.returncode == 0, (first, done.stderr[-2000:])
