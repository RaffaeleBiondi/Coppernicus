"""Crosstalk between two coupled lossless lines: the weak-coupling backward (NEXT) and forward
(FEXT) formulas, and exact results for a symmetric pair against which both the formulas and the
transient engine are judged.

Per-unit-length matrices (2 x 2, SI): inductance L = [[L11, Lm], [Lm, L22]] (H/m) and the Maxwell
capacitance matrix C = [[C11, -Cm], [-Cm, C22]] (F/m; C11 is the TOTAL capacitance of line 1
with line 2 grounded, Cm > 0 the mutual capacitance). Coupling ratios kL = Lm/L11 and
kC = Cm/C11 (Maxwell diagonal: the "loaded" self capacitance of the sources below; another
convention, C11 - Cm, differs only at second order in the coupling).

Weak coupling, matched lines (both lines terminated in their own Z0 at both ends, aggressor
driven by a linear ramp of 0-100 % rise time tr and amplitude V_A = the voltage launched on the
aggressor, one-way delay Td = length / v, v = 1/sqrt(L11 C11)):
  - backward (near-end) coefficient  Kb = (kL + kC) / 4;
    NEXT plateau = Kb V_A when 2 Td >= tr (saturated: lasts from tr to 2 Td), else the peak is
    Kb V_A * 2 Td / tr (the coupled length is shorter than the saturation length v tr / 2);
  - forward (far-end) coefficient  kf = (kC - kL) / (2 v)   (s/m);
    FEXT = kf * length * dV_A/dt: a pulse of height kf length V_A / tr (negative for kL > kC,
    the usual microstrip case) lasting tr, arriving at Td. Zero for a homogeneous dielectric
    (kL = kC exactly).
  Validity (stated with the formulas in the sources): weak coupling (kL, kC << 1: multiple
  coupling between the lines neglected), matched terminations, lossless, and for FEXT a
  rise time longer than the spread of the modal delays, tr >> |Td_even - Td_odd| (the
  derivative form; for a larger spread the far-end noise separates into two opposite ramps and
  no longer grows with length).
  Sources: S. H. Hall, G. W. Hall, J. A. McCall, "High-Speed Digital System Design" (Wiley,
  2000), sec. 3.4 "Crosstalk-Induced Noise", pp. 45-51 (section and pages checked against the
  publisher's table of contents; the formulas NOT re-read from the book); E. Bogatin, "Signal
  and Power Integrity - Simplified", 2nd ed. (Prentice Hall, 2009), ch. 10 (not re-read). The
  form and the sign convention above were checked against Montana State University EELE 461/561
  lecture notes, module 5 (Bogatin's notation: NEXT = V_NE/V_A = (1/4)(C_M/C_L + L_M/L_L),
  FEXT = V_FE/V_A = (1/2)(length/(vel t_rise))(C_M/C_L - L_M/L_L)), a secondary source. The
  "re-check from a book" the plan asks for could NOT be done (no copy available); instead the
  tests verify that the exact modal solution below converges to these formulas as the coupling
  goes to 0 (measured: the relative error falls as the square of the coupling).

Exact results for a SYMMETRIC pair (L11 = L22, C11 = C22): the even mode (V1 = V2) has
Z_e = sqrt((L11 + Lm)/(C11 - Cm)), v_e = 1/sqrt((L11 + Lm)(C11 - Cm)); the odd mode (V1 = -V2)
Z_o = sqrt((L11 - Lm)/(C11 + Cm)), v_o = 1/sqrt((L11 - Lm)(C11 + Cm)) (exact eigenmodes of a
symmetric pair; e.g. C. R. Paul, "Analysis of Multiconductor Transmission Lines", 2nd ed., ch. 7,
not re-read). With terminations that are symmetric between the lines the two modes decouple
exactly, each a single line solved exactly by ``lattice.line_voltage_v``; V1 = V_e + V_o,
V2 = V_e - V_o (``symmetric_pair_voltages``; derived here by superposing the excitations
(v_s/2, v_s/2) and (v_s/2, -v_s/2)):
  - pi network (a resistor R_g from each line to ground, R_b between the lines), source in
    series with line 1's R_g: even mode (Z_e, Td_e) between R_g's, driven by v_s/2; odd mode
    (Z_o, Td_o) between R_g || (R_b/2), driven by (v_s/2) (R_b/2)/(R_g + R_b/2);
  - T network (R_s in series with each line, joined to ground through a common R_sh), source
    in series with line 1's R_s: even mode between R_s + 2 R_sh, odd mode between R_s, both
    driven by v_s/2.
Either network realises the characteristic-impedance matrix: pi R_g = Z_e, R_b = 2 Z_e Z_o /
(Z_e - Z_o); T R_s = Z_o, R_sh = (Z_e - Z_o)/2 (Hall, Hall & McCall secs. 3.8.1 "Pi
termination network", p. 65, and 3.8.2 "T termination network", p. 66: titles and pages
checked, text not re-read; the values follow from the mode resistances above). The source
topology matters: behind the matched T the launch is (v_s/2, 0), so a homogeneous pair shows no
victim voltage at either end; with the source in one leg of the matched pi, R_b injects
(1 - Z_o/Z_e) v_s/4 into the victim at launch, for any dielectric.
For a HOMOGENEOUS pair terminated at all four ports in Z0 = sqrt(Z_e Z_o) (no R_b), the
near-end victim voltage over 0 < t < 2 Td for a step is exactly k/(1 + sqrt(1 - k^2)) V_A with
k = (Z_e - Z_o)/(Z_e + Z_o) and V_A = v_s/2, and the far-end victim voltage is exactly 0: the
coupled-line directional coupler (D. M. Pozar, "Microwave Engineering", 4th ed., sec. 7.6:
V3/V1 = j k tan(theta)/(sqrt(1 - k^2) + j tan(theta)), V4 = 0; recalled, not re-read).
Units: H/m, F/m, m, s, V, ohm.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from . import lattice


@dataclass(frozen=True)
class PairModes:
    """Per-unit-length entries (SI) and the exact even/odd modes of a symmetric pair."""

    l_self_h_per_m: float
    l_mutual_h_per_m: float
    c_self_f_per_m: float           # Maxwell diagonal C11 (total capacitance of one line)
    c_mutual_f_per_m: float         # -C12 > 0
    z_even_ohm: float
    z_odd_ohm: float
    v_even_m_per_s: float
    v_odd_m_per_s: float

    @property
    def k_l(self) -> float:
        """Inductive coupling ratio Lm / L11."""
        return self.l_mutual_h_per_m / self.l_self_h_per_m

    @property
    def k_c(self) -> float:
        """Capacitive coupling ratio Cm / C11 (Maxwell diagonal)."""
        return self.c_mutual_f_per_m / self.c_self_f_per_m

    @property
    def v_m_per_s(self) -> float:
        """Velocity of one line in the weak-coupling formulas, 1/sqrt(L11 C11)."""
        return 1.0 / math.sqrt(self.l_self_h_per_m * self.c_self_f_per_m)

    @property
    def z0_ohm(self) -> float:
        """sqrt(Z_e Z_o): the scalar termination that matches a homogeneous pair's coupler."""
        return math.sqrt(self.z_even_ohm * self.z_odd_ohm)


def _matrices(l_h_per_m, c_f_per_m) -> tuple[np.ndarray, np.ndarray]:
    L = np.asarray(l_h_per_m, dtype=float)
    C = np.asarray(c_f_per_m, dtype=float)
    if L.shape != (2, 2) or C.shape != (2, 2):
        raise ValueError("L and C must be 2 x 2 per-unit-length matrices")
    for name, M in (("L", L), ("C", C)):
        if abs(M[0, 1] - M[1, 0]) > 1e-12 * abs(M).max():
            raise ValueError(f"{name} is not symmetric")
        if np.any(np.linalg.eigvalsh(M) <= 0):
            raise ValueError(f"{name} is not positive definite")
    if C[0, 1] > 0:
        raise ValueError("Maxwell capacitance matrix: the off-diagonal must be <= 0")
    return L, C


def symmetric_pair(l_h_per_m, c_f_per_m) -> PairModes:
    """Even/odd modes of a symmetric pair from its 2 x 2 L (H/m) and Maxwell C (F/m) matrices.
    Raises if the matrices are not symmetric, positive definite, or the pair not symmetric
    (L11 = L22 and C11 = C22 to 1e-9 relative)."""
    L, C = _matrices(l_h_per_m, c_f_per_m)
    if abs(L[0, 0] - L[1, 1]) > 1e-9 * L[0, 0] or abs(C[0, 0] - C[1, 1]) > 1e-9 * C[0, 0]:
        raise ValueError("not a symmetric pair (L11 != L22 or C11 != C22)")
    ls, lm, cs, cm = L[0, 0], L[0, 1], C[0, 0], -C[0, 1]
    le, ce, lo, co = ls + lm, cs - cm, ls - lm, cs + cm
    return PairModes(l_self_h_per_m=ls, l_mutual_h_per_m=lm, c_self_f_per_m=cs, c_mutual_f_per_m=cm,
                     z_even_ohm=math.sqrt(le / ce), z_odd_ohm=math.sqrt(lo / co),
                     v_even_m_per_s=1.0 / math.sqrt(le * ce), v_odd_m_per_s=1.0 / math.sqrt(lo * co))


# --------------------------------------------------------------------- weak coupling


def _ratios(l_h_per_m, c_f_per_m) -> tuple[float, float, float]:
    """(kL, kC, v) for line 1 as aggressor and line 2 as victim (pair need not be symmetric:
    kL = Lm/L11, kC = Cm/C11, v = 1/sqrt(L11 C11))."""
    L, C = _matrices(l_h_per_m, c_f_per_m)
    return L[0, 1] / L[0, 0], -C[0, 1] / C[0, 0], 1.0 / math.sqrt(L[0, 0] * C[0, 0])


def backward_coefficient(l_h_per_m, c_f_per_m) -> float:
    """Weak-coupling backward (near-end) crosstalk coefficient Kb = (Lm/L11 + Cm/C11) / 4
    (dimensionless). Validity and sources: module docstring."""
    kl, kc, _ = _ratios(l_h_per_m, c_f_per_m)
    return 0.25 * (kl + kc)


def forward_coefficient_s_per_m(l_h_per_m, c_f_per_m) -> float:
    """Weak-coupling forward (far-end) crosstalk coefficient kf = (Cm/C11 - Lm/L11) / (2 v)
    (s/m), v = 1/sqrt(L11 C11). Zero for a homogeneous dielectric. Validity: module docstring."""
    kl, kc, v = _ratios(l_h_per_m, c_f_per_m)
    return (kc - kl) / (2.0 * v)


def next_peak_v(l_h_per_m, c_f_per_m, *, length_m: float, rise_s: float, v_aggressor_v: float) -> float:
    """Weak-coupling NEXT peak (V) on a matched victim for a linear 0-100 % ramp of ``rise_s`` and
    amplitude ``v_aggressor_v`` launched on the matched aggressor: Kb V_A min(1, 2 Td / tr),
    Td = length / v. Saturated (= Kb V_A) when 2 Td >= tr."""
    if not (length_m > 0 and rise_s >= 0):
        raise ValueError("need length_m > 0 and rise_s >= 0")
    _, _, v = _ratios(l_h_per_m, c_f_per_m)
    td = length_m / v
    frac = 1.0 if rise_s == 0 or 2.0 * td >= rise_s else 2.0 * td / rise_s
    return backward_coefficient(l_h_per_m, c_f_per_m) * v_aggressor_v * frac


def fext_peak_v(l_h_per_m, c_f_per_m, *, length_m: float, rise_s: float, v_aggressor_v: float) -> float:
    """Weak-coupling FEXT peak (V, signed) on a matched victim: kf * length * V_A / tr.
    Valid only for tr >> |Td_even - Td_odd| (see ``modal_delay_spread_s``) and weak coupling."""
    if not (length_m > 0 and rise_s > 0):
        raise ValueError("need length_m > 0 and rise_s > 0")
    return forward_coefficient_s_per_m(l_h_per_m, c_f_per_m) * length_m * v_aggressor_v / rise_s


def modal_delay_spread_s(l_h_per_m, c_f_per_m, length_m: float) -> float:
    """|Td_even - Td_odd| (s) of a symmetric pair over ``length_m``: the FEXT formula needs a rise
    time much longer than this."""
    m = symmetric_pair(l_h_per_m, c_f_per_m)
    return abs(length_m / m.v_even_m_per_s - length_m / m.v_odd_m_per_s)


# -------------------------------------------------------------------- exact (symmetric)


def coupling_coefficient(l_h_per_m, c_f_per_m) -> float:
    """k = (Z_e - Z_o)/(Z_e + Z_o) of a symmetric pair (exact; the coupled-line coupler's
    voltage coupling). For a homogeneous pair k = Cm/C11 exactly; for weak coupling
    k ~ (kL + kC)/2 = 2 Kb."""
    m = symmetric_pair(l_h_per_m, c_f_per_m)
    return (m.z_even_ohm - m.z_odd_ohm) / (m.z_even_ohm + m.z_odd_ohm)


def homogeneous_next_plateau(k: float) -> float:
    """Near-end victim voltage over 0 < t < 2 Td, per volt launched on the aggressor, for a
    HOMOGENEOUS symmetric pair with all four ports in Z0 = sqrt(Z_e Z_o): k / (1 + sqrt(1 - k^2))
    (exact; first pulse of the coupler's step response, module docstring)."""
    if not 0 <= k < 1:
        raise ValueError("k must be in [0, 1)")
    return k / (1.0 + math.sqrt(1.0 - k * k))


@dataclass(frozen=True)
class PiTermination:
    """Pi network at one end of a symmetric pair: ``r_ground_ohm`` R_g from each line to ground
    (0 allowed; math.inf = open), ``r_between_ohm`` R_b between the lines (math.inf = none).
    As the source end, the source EMF is in series with line 1's R_g (a one-leg source)."""

    r_ground_ohm: float
    r_between_ohm: float = math.inf

    def even_ohm(self) -> float:
        """Resistance the even mode sees: R_g (no current in R_b)."""
        return self.r_ground_ohm

    def odd_ohm(self) -> float:
        """Resistance the odd mode sees: R_g || (R_b / 2)."""
        rg, half = self.r_ground_ohm, self.r_between_ohm / 2.0
        if math.isinf(half):
            return rg
        if math.isinf(rg):
            return half
        return rg * half / (rg + half) if rg + half > 0 else 0.0

    def odd_source_scale(self) -> float:
        """Odd-mode Thevenin EMF per volt of the (v_s/2) odd excitation: (R_b/2)/(R_g + R_b/2)."""
        if math.isinf(self.r_ground_ohm):
            raise ValueError("a source in an open R_g leg launches nothing")
        half = self.r_between_ohm / 2.0
        return 1.0 if math.isinf(half) else half / (self.r_ground_ohm + half)


@dataclass(frozen=True)
class TTermination:
    """T network at one end of a symmetric pair: ``r_series_ohm`` R_s in series with each line,
    joined at a node that goes to ground through ``r_shunt_ohm`` R_sh (0: each line through R_s
    to ground; math.inf: no shunt, the lines meet only through 2 R_s, so the even mode sees an
    open). As the source end, the source EMF is in series with line 1's R_s, i.e. a Thevenin
    source behind the network; with R_sh = math.inf it floats and launches no even mode."""

    r_series_ohm: float
    r_shunt_ohm: float = 0.0

    def even_ohm(self) -> float:
        """Resistance the even mode sees: R_s + 2 R_sh (both line currents flow in R_sh)."""
        return self.r_series_ohm + 2.0 * self.r_shunt_ohm

    def odd_ohm(self) -> float:
        """Resistance the odd mode sees: R_s (no current in R_sh)."""
        return self.r_series_ohm

    def odd_source_scale(self) -> float:
        """1: both modes see the source's v_s/2 unscaled."""
        if math.isinf(self.r_series_ohm):
            raise ValueError("a source behind an open series arm launches nothing")
        return 1.0


Termination = PiTermination | TTermination


def matched_pi_termination(l_h_per_m, c_f_per_m) -> PiTermination:
    """The pi network realising the characteristic-impedance matrix of a symmetric pair:
    R_g = Z_e, R_b = 2 Z_e Z_o / (Z_e - Z_o) (math.inf when Z_e = Z_o). Matches both modes.
    Hall, Hall & McCall sec. 3.8.1 (title checked, text not re-read); derived in the module
    docstring."""
    m = symmetric_pair(l_h_per_m, c_f_per_m)
    ze, zo = m.z_even_ohm, m.z_odd_ohm
    rb = math.inf if ze == zo else 2.0 * ze * zo / (ze - zo)
    if rb < 0:
        raise ValueError("Z_e < Z_o: no passive pi realisation")
    return PiTermination(r_ground_ohm=ze, r_between_ohm=rb)


def matched_t_termination(l_h_per_m, c_f_per_m) -> TTermination:
    """The T network realising the characteristic-impedance matrix of a symmetric pair:
    R_s = Z_o, R_sh = (Z_e - Z_o)/2 (even mode: Z_o + 2 R_sh = Z_e; odd mode: Z_o). Hall, Hall
    & McCall sec. 3.8.2 "T termination network", p. 66 (title checked, text not re-read)."""
    m = symmetric_pair(l_h_per_m, c_f_per_m)
    ze, zo = m.z_even_ohm, m.z_odd_ohm
    if ze < zo:
        raise ValueError("Z_e < Z_o: no passive T realisation")
    return TTermination(r_series_ohm=zo, r_shunt_ohm=(ze - zo) / 2.0)


@dataclass(frozen=True)
class PairVoltages:
    """Exact node voltages (V) of a symmetric pair: line 1 (aggressor) and line 2 (victim) at the
    near end (source side) and the far end."""

    near_1_v: np.ndarray
    near_2_v: np.ndarray
    far_1_v: np.ndarray
    far_2_v: np.ndarray


def symmetric_pair_voltages(t_s, *, l_h_per_m, c_f_per_m, length_m: float, source: lattice.Ramp,
                            near: Termination, far: Termination) -> PairVoltages:
    """Exact voltages of a lossless symmetric pair with a symmetric termination network (pi or
    T) at each end, driven by ``source`` (EMF) in line 1's leg of the near-end network (pi: in
    series with line 1's R_g; T: in series with line 1's R_s). Even/odd decomposition into two
    exact lattice solutions (module docstring); the pair starts in its DC steady state with the
    source at ``source.v0_v``. Note: with the one-leg pi source, R_b couples the source directly
    into the victim (a matched pi gives the victim (1 - Z_o/Z_e) v_s/4 at launch even for a
    homogeneous pair); with the T source the launch is [v_s/2, 0] for a matched network."""
    if not length_m > 0:
        raise ValueError("length_m must be > 0")
    m = symmetric_pair(l_h_per_m, c_f_per_m)
    half = lattice.Ramp(v0_v=source.v0_v / 2, v1_v=source.v1_v / 2, t0_s=source.t0_s, rise_s=source.rise_s)
    odd_scale = near.odd_source_scale()
    odd_src = lattice.Ramp(v0_v=half.v0_v * odd_scale, v1_v=half.v1_v * odd_scale, t0_s=source.t0_s,
                           rise_s=source.rise_s)
    out = {}
    floating = math.isinf(near.even_ohm())       # e.g. a T source end without shunt: no even mode
    for pos in (0.0, 1.0):
        if floating:
            ve = np.zeros(np.shape(np.asarray(t_s, dtype=float)))
        else:
            ve = lattice.line_voltage_v(t_s, z0_ohm=m.z_even_ohm, delay_s=length_m / m.v_even_m_per_s,
                                        rs_ohm=near.even_ohm(), rl_ohm=far.even_ohm(), source=half,
                                        position=pos)
        vo = lattice.line_voltage_v(t_s, z0_ohm=m.z_odd_ohm, delay_s=length_m / m.v_odd_m_per_s,
                                    rs_ohm=near.odd_ohm(), rl_ohm=far.odd_ohm(), source=odd_src,
                                    position=pos)
        out[pos] = (ve + vo, ve - vo)
    return PairVoltages(near_1_v=out[0.0][0], near_2_v=out[0.0][1], far_1_v=out[1.0][0], far_2_v=out[1.0][1])
