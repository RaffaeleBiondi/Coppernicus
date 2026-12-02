"""Closed-form characteristic impedances of TEM and quasi-TEM lines: the reference values the
cross-section solver is judged against.

Physics: lossless, quasi-static (f -> 0) lines. Every formula gives the characteristic impedance
Z0 = sqrt(L/C) and, for the inhomogeneous lines, the effective permittivity eps_eff = C/C_air.
Geometry is in mm (only ratios enter); results are in ohm (Z0), F/m and H/m (coax) or
dimensionless (eps_eff).

Free-space impedance: the conformal-map formulas are usually printed with 30*pi = eta0/4 and
60*pi = eta0/2 (eta0 ~ 120*pi); here they use eta0 = mu0*c0 from scipy.constants (CODATA 2022
in SciPy 1.18: 376.730313412 ohm; LordOfTheOhms uses CODATA 2018's 376.730313668 ohm, 7e-10
relative away, far below every tolerance in these tests), not 120*pi (LordOfTheOhms
docs/validation.md, row V3: 120*pi biases a conformal-map reference by +0.069 % against an
exact-constant field solver). Hammerstad-Jensen
also uses eta0 (its printed value is 376.73 ohm; the difference is 8e-7 relative).

Complete elliptic integrals: ``scipy.special.ellipk(m)`` takes the PARAMETER m = k**2, not the
modulus k; ``ellipkm1(p)`` is K at m = 1 - p, used where 1 - m is the accurately known quantity.
K'(k) = K(k'), k' = sqrt(1 - k**2).

Sources (what was read for this file, and what was not):
- Qucs Technical Papers (Jahn, Margraf et al., qucs.sourceforge.net/tech), read for this file:
  ch. 11.1 "Single microstrip line", eqs. (11.4)-(11.6), (11.15)-(11.18) (Hammerstad-Jensen,
  zero thickness) and (11.22)-(11.25) (Hammerstad-Jensen strip-thickness correction);
  page "Parallel coupled microstrip lines" (node77), eqs. (11.89)-(11.99) and (11.118)-(11.129)
  (Kirschning-Jansen, static); ch. 12.1 "Coplanar waveguides (CPW)", eqs. (12.6)-(12.13);
  ch. 13.1 "Coaxial cable", eq. (13.1). The thickness-correction code of qucs-core
  (src/components/microstrip/msline.cpp, "Hammerstad" branch) and the Kirschning-Jansen code
  (mscoupled.cpp) were also read: they agree with the formulas below.
- Original papers, cited as the Qucs text cites them, NOT re-read for this file: E. Hammerstad,
  O. Jensen, "Accurate models for microstrip computer-aided design", IEEE MTT-S Int. Microwave
  Symp. Digest, 1980, pp. 407-409; M. Kirschning, R. H. Jansen, "Accurate wide-range design
  equations for the frequency-dependent characteristic of parallel coupled microstrip lines",
  IEEE Trans. MTT-32 (1984), pp. 83-90; S. B. Cohn, "Characteristic impedance of the
  shielded-strip transmission line", IRE Trans. MTT-2 (1954), pp. 52-57, and "Shielded
  coupled-strip transmission line", IRE Trans. MTT-3 (1955), pp. 29-38; C. P. Wen, "Coplanar
  waveguide: a surface strip transmission line suitable for nonreciprocal gyromagnetic device
  applications", IEEE Trans. MTT-17 (1969), pp. 1087-1090; G. Ghione, C. Naldi, "Analytical
  formulas for coplanar lines in hybrid and monolithic MICs", Electronics Letters 20 (1984),
  and "Coplanar waveguides for MMIC applications: effect of upper shielding, conductor backing,
  finite-extent ground planes, and line-to-line coupling", IEEE Trans. MTT-35 (1987).
- The Cohn formulas (single and coupled stripline) were NOT checked against a source read for
  this file: they are written from the conformal-map result as commonly reproduced (centred
  strip: Z0 sqrt(eps_r) = 30 pi K(k)/K(k'), k = sech(pi W / 2b); coupled: k_e = tanh(pi W/2b)
  tanh(pi (W+S)/2b), k_o = tanh(pi W/2b) coth(pi (W+S)/2b)), with no equation number. They are
  verified instead by the tests: against LordOfTheOhms' independently coded refs.ts values
  (its docs/validation.md, rows V3, V4, V9a), against the ported finite-difference solver (an
  independent numerical method, within its stated accuracy), and against Pozar's stripline
  design example (see the test docstrings).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from scipy import constants
from scipy.special import ellipk, ellipkm1

ETA0_OHM = constants.mu_0 * constants.c          # free-space impedance, 376.7303134 ohm
"""Free-space impedance mu0*c0 (ohm) through scipy.constants (CODATA 2022 in SciPy 1.18)."""

ETA0_PRINTED_KJ_OHM = 377.0
"""The free-space impedance as printed in the Kirschning-Jansen static impedance equations
(Qucs eqs. 11.118 and 11.123); qucs-core codes 376.73 instead (effect < 0.1 % of the
correction term, i.e. far below KJ's stated 0.6 %)."""


# ---------------------------------------------------------------------------------- results


@dataclass(frozen=True)
class LineZ0:
    """Characteristic impedance (ohm) and effective relative permittivity of one line."""

    z0_ohm: float
    eps_eff: float


@dataclass(frozen=True)
class CoupledZ0:
    """Even- and odd-mode characteristic impedances (ohm) and effective permittivities of a
    symmetric coupled pair. Even mode: both strips at +1 V; odd mode: +1 V / -1 V. The odd-mode
    impedance is per strip (Zdiff = 2 * z_odd_ohm)."""

    z_even_ohm: float
    z_odd_ohm: float
    eps_eff_even: float
    eps_eff_odd: float


# ------------------------------------------------------------------------- elliptic helpers


def kprime_over_k(k: float) -> float:
    """K'(k)/K(k) = K(sqrt(1 - k**2)) / K(k) for a modulus 0 < k < 1 (dimensionless).

    ``scipy.special.ellipk`` takes the parameter m = k**2; here m = k**2 and m1 = 1 - m are
    both formed explicitly and K(k) is taken as ``ellipkm1(m1)`` (K at m = 1 - m1), which keeps
    full precision when k is close to 1.
    """
    if not 0.0 < k < 1.0:
        raise ValueError(f"elliptic modulus must be in (0, 1), got {k!r}")
    m1 = (1.0 - k) * (1.0 + k)
    return float(ellipk(m1) / ellipkm1(m1))


def _kprime_over_k_from_m1(m1: float) -> float:
    """K'(k)/K(k) given the complementary parameter m1 = 1 - k**2 = k'**2 directly."""
    if not 0.0 < m1 < 1.0:
        raise ValueError(f"complementary parameter must be in (0, 1), got {m1!r}")
    return float(ellipk(m1) / ellipkm1(m1))


def _positive(**kw: float) -> None:
    for name, v in kw.items():
        if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
            raise ValueError(f"{name} must be a finite number > 0, got {v!r}")


def _eps(eps_r: float) -> None:
    if not (math.isfinite(eps_r) and eps_r >= 1.0):
        raise ValueError(f"eps_r must be >= 1, got {eps_r!r}")


# ------------------------------------------------------------------------------------ coax


def coax_z0_ohm(inner_radius_mm: float, outer_radius_mm: float, eps_r: float) -> float:
    """Coaxial line, Z0 (ohm) = eta0 / (2 pi sqrt(eps_r)) * ln(b/a).

    Exact for the TEM mode of a perfect-conductor coax filled with a homogeneous dielectric
    (Gauss's law: C = 2 pi eps / ln(b/a); L = mu0 ln(b/a) / (2 pi); Z0 = sqrt(L/C)).
    Source: Qucs Technical Papers ch. 13.1, eq. (13.1) (read; diameters there, D/d = b/a).
    Inputs: radii a < b in mm (only the ratio enters), relative permittivity eps_r.
    """
    _positive(inner_radius_mm=inner_radius_mm, outer_radius_mm=outer_radius_mm)
    _eps(eps_r)
    if not outer_radius_mm > inner_radius_mm:
        raise ValueError("outer radius must exceed the inner radius")
    return ETA0_OHM / (2.0 * math.pi * math.sqrt(eps_r)) * math.log(outer_radius_mm / inner_radius_mm)


def coax_c_f_per_m(inner_radius_mm: float, outer_radius_mm: float, eps_r: float) -> float:
    """Coax capacitance per unit length (F/m) = 2 pi eps0 eps_r / ln(b/a) (exact, Gauss's law)."""
    _positive(inner_radius_mm=inner_radius_mm, outer_radius_mm=outer_radius_mm)
    _eps(eps_r)
    if not outer_radius_mm > inner_radius_mm:
        raise ValueError("outer radius must exceed the inner radius")
    return 2.0 * math.pi * constants.epsilon_0 * eps_r / math.log(outer_radius_mm / inner_radius_mm)


def coax_l_h_per_m(inner_radius_mm: float, outer_radius_mm: float) -> float:
    """Coax external inductance per unit length (H/m) = mu0 ln(b/a) / (2 pi) (exact, Ampere's
    law; perfect conductors, no internal inductance)."""
    _positive(inner_radius_mm=inner_radius_mm, outer_radius_mm=outer_radius_mm)
    if not outer_radius_mm > inner_radius_mm:
        raise ValueError("outer radius must exceed the inner radius")
    return constants.mu_0 * math.log(outer_radius_mm / inner_radius_mm) / (2.0 * math.pi)


# ------------------------------------------------------------------------------- stripline


def cohn_stripline_z0_ohm(width_mm: float, plane_spacing_mm: float, eps_r: float) -> float:
    """Centred stripline, zero thickness, homogeneous dielectric: Cohn's exact conformal map.

        Z0 = eta0 / (4 sqrt(eps_r)) * K(k') / K(k),   k = tanh(pi W / 2b),  k' = sech(pi W / 2b)

    i.e. the familiar Z0 sqrt(eps_r) = 30 pi K(sech)/K(tanh) with 30 pi -> eta0/4.
    Exact (no approximation beyond T = 0 and infinitely wide planes) for a strip of width W
    centred between two planes b apart.
    Source: S. B. Cohn, IRE Trans. MTT-2 (1954) - NOT re-read for this file; no equation number
    claimed. Verified by the tests (LordOfTheOhms rows V4/V9a values, the ported FD solver,
    Pozar's stripline design example); see the module docstring.
    Inputs: width W and plane spacing b in mm, eps_r. Output: ohm.
    """
    _positive(width_mm=width_mm, plane_spacing_mm=plane_spacing_mm)
    _eps(eps_r)
    x = math.pi * width_mm / (2.0 * plane_spacing_mm)
    m1 = 1.0 / math.cosh(x) ** 2            # k'^2 = sech^2 x, exact; k^2 = tanh^2 x = 1 - m1
    return ETA0_OHM / (4.0 * math.sqrt(eps_r)) * _kprime_over_k_from_m1(m1)


def cohn_coupled_stripline(width_mm: float, gap_mm: float, plane_spacing_mm: float,
                           eps_r: float) -> CoupledZ0:
    """Edge-coupled centred stripline pair, zero thickness, homogeneous: Cohn's exact maps.

        Z_even = eta0 / (4 sqrt(eps_r)) * K(k_e') / K(k_e),  k_e = tanh(pi W/2b) tanh(pi (W+S)/2b)
        Z_odd  = eta0 / (4 sqrt(eps_r)) * K(k_o') / K(k_o),  k_o = tanh(pi W/2b) coth(pi (W+S)/2b)

    Exact for T = 0, both strips centred between planes b apart, homogeneous eps_r (both modes
    then have eps_eff = eps_r). S -> infinity gives cohn_stripline_z0_ohm for both modes.
    Source: S. B. Cohn, IRE Trans. MTT-3 (1955) - NOT re-read for this file; no equation number
    claimed. Verified by the tests (LordOfTheOhms row V3 values, the S -> infinity limit, the
    ported FD solver).
    Inputs: strip width W, gap S (edge to edge), plane spacing b, all in mm; eps_r.
    """
    _positive(width_mm=width_mm, gap_mm=gap_mm, plane_spacing_mm=plane_spacing_mm)
    _eps(eps_r)
    a = math.tanh(math.pi * width_mm / (2.0 * plane_spacing_mm))
    c = math.pi * (width_mm + gap_mm) / (2.0 * plane_spacing_mm)
    k_even = a * math.tanh(c)
    k_odd = a / math.tanh(c)
    scale = ETA0_OHM / (4.0 * math.sqrt(eps_r))
    return CoupledZ0(z_even_ohm=scale * kprime_over_k(k_even), z_odd_ohm=scale * kprime_over_k(k_odd),
                     eps_eff_even=float(eps_r), eps_eff_odd=float(eps_r))


# ------------------------------------------------------------------------------ microstrip


def _hj_z_air_ohm(u: float) -> float:
    """Hammerstad-Jensen Z_L1(u): zero-thickness microstrip in air (ohm), u = W/h.
    Qucs eqs. (11.4) and (11.6). Stated error vs the exact air line: < 0.01 % for u <= 1,
    < 0.03 % for u <= 1000 (Qucs text after HJ)."""
    fu = 6.0 + (2.0 * math.pi - 6.0) * math.exp(-((30.666 / u) ** 0.7528))
    return ETA0_OHM / (2.0 * math.pi) * math.log(fu / u + math.sqrt(1.0 + (2.0 / u) ** 2))


def _hj_eps_eff(u: float, eps_r: float) -> float:
    """Hammerstad-Jensen static eps_eff of a zero-thickness microstrip, Qucs eqs. (11.15)-(11.18).
    Stated accuracy: better than 0.2 % for eps_r < 128 and 0.01 <= u <= 100."""
    a = (1.0 + math.log((u ** 4 + (u / 52.0) ** 2) / (u ** 4 + 0.432)) / 49.0
         + math.log(1.0 + (u / 18.1) ** 3) / 18.7)
    b = 0.564 * ((eps_r - 0.9) / (eps_r + 3.0)) ** 0.053
    return (eps_r + 1.0) / 2.0 + (eps_r - 1.0) / 2.0 * (1.0 + 10.0 / u) ** (-a * b)


def hammerstad_jensen_microstrip(width_mm: float, height_mm: float, eps_r: float,
                                 thickness_mm: float = 0.0) -> LineZ0:
    """Microstrip on a dielectric of height h over a ground plane, air above: Hammerstad-Jensen.

    thickness_mm = 0 (default): the zero-thickness form,
        Z0 = Z_L1(u) / sqrt(eps_eff(u)),  u = W/h,
        Z_L1(u) = eta0/(2 pi) ln(f(u)/u + sqrt(1 + (2/u)^2)),
        f(u) = 6 + (2 pi - 6) exp(-(30.666/u)^0.7528),
        eps_eff(u) = (eps_r+1)/2 + (eps_r-1)/2 (1 + 10/u)^(-a(u) b(eps_r)),
        a(u) = 1 + ln((u^4 + (u/52)^2)/(u^4 + 0.432))/49 + ln(1 + (u/18.1)^3)/18.7,
        b(eps_r) = 0.564 ((eps_r - 0.9)/(eps_r + 3))^0.053.
    Qucs Technical Papers eqs. (11.4)-(11.6) and (11.15)-(11.18). Stated accuracy (Qucs text, for
    HJ 1980): Z_L1 within 0.01 % for u <= 1 and 0.03 % for u <= 1000; eps_eff better than 0.2 %
    for eps_r < 128 and 0.01 <= u <= 100.

    thickness_mm = T > 0: HJ's strip-thickness correction, with t = T/h (normalised),
        du_1 = (t/pi) ln(1 + 4e / (t coth^2(sqrt(6.517 u)))),
        du_r = du_1 (1 + sech(sqrt(eps_r - 1))) / 2,   u_1 = u + du_1,   u_r = u + du_r,
        Z0 = Z_L1(u_r) / sqrt(eps_eff(u_r)),
        eps_eff = eps_eff(u_r) * (Z_L1(u_1) / Z_L1(u_r))^2.
    Qucs eqs. (11.22)-(11.25) (printed there with W for u and t/h for t; the normalised form
    used here is the one in qucs-core msline.cpp, read). No accuracy is stated for the
    thickness correction in the sources read: treat it as an approximation of unstated
    accuracy (the tests record its deviation from LordOfTheOhms' finite-thickness field solves).

    Inputs: W, h, T in mm; eps_r. Quasi-static (no dispersion), lossless.
    """
    _positive(width_mm=width_mm, height_mm=height_mm)
    _eps(eps_r)
    if not (math.isfinite(thickness_mm) and thickness_mm >= 0.0):
        raise ValueError(f"thickness_mm must be >= 0, got {thickness_mm!r}")
    u = width_mm / height_mm
    if thickness_mm == 0.0:
        e = _hj_eps_eff(u, eps_r)
        return LineZ0(z0_ohm=_hj_z_air_ohm(u) / math.sqrt(e), eps_eff=e)
    t = thickness_mm / height_mm
    du1 = t / math.pi * math.log(1.0 + 4.0 * math.e / (t / math.tanh(math.sqrt(6.517 * u)) ** 2))
    dur = du1 * (1.0 + 1.0 / math.cosh(math.sqrt(eps_r - 1.0))) / 2.0
    u1, ur = u + du1, u + dur
    er_ur = _hj_eps_eff(ur, eps_r)
    z_ur, z_u1 = _hj_z_air_ohm(ur), _hj_z_air_ohm(u1)
    return LineZ0(z0_ohm=z_ur / math.sqrt(er_ur), eps_eff=er_ur * (z_u1 / z_ur) ** 2)


def kirschning_jansen_coupled_microstrip(width_mm: float, gap_mm: float, height_mm: float,
                                         eps_r: float) -> CoupledZ0:
    """Edge-coupled microstrip pair, zero thickness, static (f -> 0): Kirschning-Jansen.

    u = W/h, g = S/h; Z_L(0), eps_eff(0): the zero-thickness single line of width W
    (Hammerstad-Jensen, hammerstad_jensen_microstrip).
    Even eps_eff (11.91)-(11.94): HJ eps_eff evaluated at v = u (20 + g^2)/(10 + g^2) + g e^-g.
    Odd eps_eff (11.95)-(11.99):
        eps_o = (0.5 (eps_r+1) + a_o - eps_eff(0)) exp(-c_o g^d_o) + eps_eff(0),
        a_o = 0.7287 (eps_eff(0) - 0.5 (eps_r+1)) (1 - exp(-0.179 u)),
        b_o = 0.747 eps_r / (0.15 + eps_r),  c_o = b_o - (b_o - 0.207) exp(-0.414 u),
        d_o = 0.593 + 0.694 exp(-0.562 u).
    Even Z (11.118)-(11.122):
        Z_e = sqrt(eps_eff(0)/eps_e) Z_L(0) / (1 - Z_L(0)/377 * sqrt(eps_eff(0)) Q4),
        Q1 = 0.8695 u^0.194,  Q2 = 1 + 0.7519 g + 0.189 g^2.31,
        Q3 = 0.1975 + (16.6 + (8.4/g)^6)^-0.387 + ln(g^10 / (1 + (g/3.4)^10)) / 241,
        Q4 = (Q1/Q2) * 2 / (e^-g u^Q3 + (2 - e^-g) u^-Q3).
    Odd Z (11.123)-(11.129):
        Z_o = sqrt(eps_eff(0)/eps_o) Z_L(0) / (1 - Z_L(0)/377 * sqrt(eps_eff(0)) Q10),
        Q5 = 1.794 + 1.14 ln(1 + 0.638 / (g + 0.517 g^2.43)),
        Q6 = 0.2305 + ln(g^10 / (1 + (g/5.8)^10)) / 281.3 + ln(1 + 0.598 g^1.154) / 5.1,
        Q7 = (10 + 190 g^2) / (1 + 82.3 g^3),  Q8 = exp(-6.5 - 0.95 ln g - (g/0.15)^5),
        Q9 = ln(Q7) (Q8 + 1/16.5),  Q10 = Q4 - (Q5/Q2) u^(Q6 u^-Q9).
    Source: Qucs Technical Papers, "Parallel coupled microstrip lines", eqs. (11.89)-(11.99),
    (11.118)-(11.129) (read), citing Kirschning & Jansen, IEEE Trans. MTT-32 (1984). The 377 ohm
    is as printed (see ETA0_PRINTED_KJ_OHM).
    Validity (11.90): 0.1 <= u <= 10, 0.1 <= g <= 10, 1 <= eps_r <= 18. Stated accuracy: static
    impedances better than 0.6 % in that range (Qucs text after 11.129); no figure is stated for
    the static eps_eff. Outside the range the formulas are evaluated but no accuracy applies.
    Inputs: W, S (edge to edge), h in mm; eps_r.
    """
    _positive(width_mm=width_mm, gap_mm=gap_mm, height_mm=height_mm)
    _eps(eps_r)
    u, g = width_mm / height_mm, gap_mm / height_mm
    single = hammerstad_jensen_microstrip(width_mm, height_mm, eps_r)
    e0, zl = single.eps_eff, single.z0_ohm
    e_mean = 0.5 * (eps_r + 1.0)
    v = u * (20.0 + g * g) / (10.0 + g * g) + g * math.exp(-g)
    eps_even = _hj_eps_eff(v, eps_r)
    ao = 0.7287 * (e0 - e_mean) * (1.0 - math.exp(-0.179 * u))
    bo = 0.747 * eps_r / (0.15 + eps_r)
    co = bo - (bo - 0.207) * math.exp(-0.414 * u)
    do = 0.593 + 0.694 * math.exp(-0.562 * u)
    eps_odd = (e_mean + ao - e0) * math.exp(-co * g ** do) + e0
    q1 = 0.8695 * u ** 0.194
    q2 = 1.0 + 0.7519 * g + 0.189 * g ** 2.31
    q3 = 0.1975 + (16.6 + (8.4 / g) ** 6) ** -0.387 + math.log(g ** 10 / (1.0 + (g / 3.4) ** 10)) / 241.0
    q4 = (q1 / q2) * 2.0 / (math.exp(-g) * u ** q3 + (2.0 - math.exp(-g)) * u ** -q3)
    q5 = 1.794 + 1.14 * math.log(1.0 + 0.638 / (g + 0.517 * g ** 2.43))
    q6 = (0.2305 + math.log(g ** 10 / (1.0 + (g / 5.8) ** 10)) / 281.3
          + math.log(1.0 + 0.598 * g ** 1.154) / 5.1)
    q7 = (10.0 + 190.0 * g * g) / (1.0 + 82.3 * g ** 3)
    q8 = math.exp(-6.5 - 0.95 * math.log(g) - (g / 0.15) ** 5)
    q9 = math.log(q7) * (q8 + 1.0 / 16.5)
    q10 = q4 - (q5 / q2) * u ** (q6 * u ** -q9)
    zf = ETA0_PRINTED_KJ_OHM
    z_even = math.sqrt(e0 / eps_even) * zl / (1.0 - zl / zf * math.sqrt(e0) * q4)
    z_odd = math.sqrt(e0 / eps_odd) * zl / (1.0 - zl / zf * math.sqrt(e0) * q10)
    return CoupledZ0(z_even_ohm=z_even, z_odd_ohm=z_odd, eps_eff_even=eps_even, eps_eff_odd=eps_odd)


# ------------------------------------------------------------------------------------ CPW


def cpw_infinite_substrate(width_mm: float, slot_mm: float, eps_r: float) -> LineZ0:
    """Coplanar waveguide (centre strip W, slots G, semi-infinite grounds), zero thickness, on
    an infinitely thick substrate, air above: exact conformal map.

        k1 = W / (W + 2G),  eps_eff = (eps_r + 1)/2,  Z0 = eta0 / (4 sqrt(eps_eff)) K'(k1)/K(k1).

    Exact in the quasi-static limit: with every conductor in the interface plane, the
    air-only potential has zero normal derivative on the plane outside the conductors, so it
    also solves the two-media problem and C = (eps_r + 1)/2 * C_air.
    Source: Qucs Technical Papers ch. 12.1, eqs. (12.6)-(12.7) (read; 30 pi -> eta0/4), after
    C. P. Wen, IEEE Trans. MTT-17 (1969) (not re-read). Inputs in mm; eps_r.
    """
    _positive(width_mm=width_mm, slot_mm=slot_mm)
    _eps(eps_r)
    k1 = width_mm / (width_mm + 2.0 * slot_mm)
    e = (eps_r + 1.0) / 2.0
    return LineZ0(z0_ohm=ETA0_OHM / (4.0 * math.sqrt(e)) * kprime_over_k(k1), eps_eff=e)


def cpw_finite_substrate(width_mm: float, slot_mm: float, height_mm: float, eps_r: float) -> LineZ0:
    """CPW on a substrate of finite height h, air above and below (no backside metal), zero
    thickness: partial-capacitance conformal mapping (magnetic walls along the slot edges).

        k1 = W/(W+2G),  k2 = sinh(pi W/4h) / sinh(pi (W+2G)/4h),
        eps_eff = 1 + (eps_r - 1)/2 * K(k2)/K'(k2) * K'(k1)/K(k1),
        Z0 = eta0 / (4 sqrt(eps_eff)) K'(k1)/K(k1).

    Source: Qucs Technical Papers ch. 12.1, eqs. (12.7)-(12.9) (read). An APPROXIMATION: the
    magnetic-wall assumption; the source states no accuracy for the model (only for its K/K'
    evaluation, which is exact here). h -> infinity gives cpw_infinite_substrate.
    Inputs in mm; eps_r.
    """
    _positive(width_mm=width_mm, slot_mm=slot_mm, height_mm=height_mm)
    _eps(eps_r)
    k1 = width_mm / (width_mm + 2.0 * slot_mm)
    k2 = (math.sinh(math.pi * width_mm / (4.0 * height_mm))
          / math.sinh(math.pi * (width_mm + 2.0 * slot_mm) / (4.0 * height_mm)))
    r1 = kprime_over_k(k1)                  # K'(k1)/K(k1)
    e = 1.0 + (eps_r - 1.0) / 2.0 * r1 / kprime_over_k(k2)
    return LineZ0(z0_ohm=ETA0_OHM / (4.0 * math.sqrt(e)) * r1, eps_eff=e)


def cpwg(width_mm: float, slot_mm: float, height_mm: float, eps_r: float) -> LineZ0:
    """Conductor-backed CPW (CPWG): CPW on a substrate of height h with a ground plane under
    it, semi-infinite coplanar grounds, zero thickness: partial-capacitance conformal mapping.

        k1 = W/(W+2G),  k3 = tanh(pi W/4h) / tanh(pi (W+2G)/4h),
        q = [K(k3)/K'(k3)] / [K(k1)/K'(k1) + K(k3)/K'(k3)],
        eps_eff = 1 + q (eps_r - 1),
        Z0 = eta0 / (2 sqrt(eps_eff)) / [K(k1)/K'(k1) + K(k3)/K'(k3)].

    Source: Qucs Technical Papers ch. 12.1, eqs. (12.10)-(12.13) (read; 60 pi -> eta0/2), after
    Ghione & Naldi (not re-read). An APPROXIMATION (magnetic walls along the slot edges inside
    the substrate); no accuracy is stated by the source. h -> infinity tends to
    cpw_infinite_substrate. Inputs in mm; eps_r.
    """
    _positive(width_mm=width_mm, slot_mm=slot_mm, height_mm=height_mm)
    _eps(eps_r)
    k1 = width_mm / (width_mm + 2.0 * slot_mm)
    k3 = (math.tanh(math.pi * width_mm / (4.0 * height_mm))
          / math.tanh(math.pi * (width_mm + 2.0 * slot_mm) / (4.0 * height_mm)))
    r1 = 1.0 / kprime_over_k(k1)            # K(k1)/K'(k1)
    r3 = 1.0 / kprime_over_k(k3)
    e = 1.0 + r3 / (r1 + r3) * (eps_r - 1.0)
    return LineZ0(z0_ohm=ETA0_OHM / (2.0 * math.sqrt(e)) / (r1 + r3), eps_eff=e)
