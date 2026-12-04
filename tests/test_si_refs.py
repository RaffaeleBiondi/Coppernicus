"""Self-tests of the SI reference oracles (tests/si_refs): each oracle against published numbers,
exact identities or an independent method, with the evidence recorded in each test's docstring.

The oracles must be right on their own: nothing here imports Coppernicus. "LoO" below is the
LordOfTheOhms impedance calculator (MIT); its docs/validation.md rows are cited as "LoO row Vn".
Its closed-form reference values come from its own implementation of the same formulas
(its tests/helpers/refs.ts), written independently of this package: agreement to the printed digits
checks the transcription of each formula here, not the formula's physics; the physics is checked
where an independent method exists (FD solver, limits, exact identities, published examples).
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy import constants
from scipy.integrate import solve_ivp
from si_refs import closed_forms as cf
from si_refs import crosstalk as xt
from si_refs import fd, lattice
from si_refs import lordoftheohms_cases as loo


def approx(expected, rel=None, abs=0.0):
    """pytest.approx with NO default absolute tolerance (pytest's 1e-12 would make relative
    checks on small SI quantities such as F/m or Laplace transforms vacuous)."""
    return pytest.approx(expected, rel=rel, abs=abs)


def _printed(value: float, printed: float, decimals: int) -> bool:
    """True if ``value`` rounds to the printed number (half a unit in its last digit, plus 1e-9)."""
    return abs(value - printed) <= 0.5 * 10.0 ** -decimals + 1e-9


# ===================================================================== constants and elliptic


def test_eta0_is_the_exact_free_space_impedance():
    """eta0 = mu0 c0 from scipy.constants (CODATA 2022 in SciPy 1.18: 376.730313412 ohm) equals
    the CODATA 2018 value LordOfTheOhms uses (376.730313668 ohm) within 1e-9 relative (measured
    6.8e-10); the FD port's 7-digit constant 376.730313 is within 2e-9 (measured 1.1e-9)."""
    assert cf.ETA0_OHM == constants.mu_0 * constants.c
    assert cf.ETA0_OHM == approx(376.730313668, rel=1e-9)
    assert fd.ETA == approx(cf.ETA0_OHM, rel=2e-9)
    assert fd.EPS0_F_PER_M == approx(constants.epsilon_0, rel=1e-9)


def test_kprime_over_k_identities_and_hilberg():
    """K'/K: exact identities (r(k) r(k') = 1; r(1/sqrt 2) = 1) to 1e-12, and Hilberg's closed
    approximation (Qucs Technical Papers ch. 12.1, eqs. (12.4)-(12.5); "exact for any practical
    purposes" there) within 1e-5 relative over k = 0.001 ... 0.999.
    Measured: max relative difference to Hilberg 2.2e-6."""
    for k in (0.01, 0.2, 0.5, 0.9, 0.999):
        kp = math.sqrt(1 - k * k)
        assert cf.kprime_over_k(k) * cf.kprime_over_k(kp) == approx(1.0, rel=1e-12)
    assert cf.kprime_over_k(1 / math.sqrt(2)) == approx(1.0, rel=1e-12)
    worst = 0.0
    for k in np.linspace(0.001, 0.999, 999):
        kp = math.sqrt(1 - k * k)
        if k <= 1 / math.sqrt(2):
            k_over_kp = math.pi / math.log(2 * (1 + math.sqrt(kp)) / (1 - math.sqrt(kp)))
        else:
            k_over_kp = math.log(2 * (1 + math.sqrt(k)) / (1 - math.sqrt(k))) / math.pi
        worst = max(worst, abs(k_over_kp * cf.kprime_over_k(k) - 1))
    assert worst < 1e-5
    with pytest.raises(ValueError):
        cf.kprime_over_k(1.0)


# ====================================================================================== coax


def test_coax_exact_identities():
    """Coax (exact TEM line): L C = mu0 eps0 eps_r and sqrt(L/C) = Z0 to 1e-12; b/a = e in air
    gives Z0 = eta0 / (2 pi) = 59.9585 ohm (Qucs eq. (13.1) with D/d = e)."""
    for a, b, er in ((0.5, 1.75, 2.25), (0.1, 3.0, 1.0)):
        c, ell = cf.coax_c_f_per_m(a, b, er), cf.coax_l_h_per_m(a, b)
        assert c * ell == approx(constants.mu_0 * constants.epsilon_0 * er, rel=1e-12)
        assert math.sqrt(ell / c) == approx(cf.coax_z0_ohm(a, b, er), rel=1e-12)
    assert cf.coax_z0_ohm(1.0, math.e, 1.0) == approx(cf.ETA0_OHM / (2 * math.pi), rel=1e-12)
    with pytest.raises(ValueError):
        cf.coax_z0_ohm(2.0, 1.0, 1.0)


# ========================================================================== Cohn stripline


@pytest.mark.parametrize(("w", "b", "er", "printed"), [
    (0.1, 0.4, 4.0, 69.9585), (0.2, 0.4, 4.0, 50.2162), (0.4, 0.4, 4.0, 32.6768),   # LoO row V4
    (0.10, 0.30, 3.9, 62.4005), (0.30, 0.30, 3.9, 33.0931), (0.20, 0.50, 4.4, 53.7978),  # row V9a
])
def test_cohn_single_matches_loo_reference_values(w, b, er, printed):
    """Cohn centred stripline (T = 0) reproduces LoO's independently coded Cohn values (rows V4
    and V9a, printed to 4 decimals, exact eta0) to the printed digits."""
    assert _printed(cf.cohn_stripline_z0_ohm(w, b, er), printed, 4)


def test_cohn_single_pozar_design_example():
    """D. M. Pozar, "Microwave Engineering", worked stripline design example (recalled, not
    re-read; edition and example number not checked): a 50 ohm stripline with b = 0.32 cm,
    eps_r = 2.20 needs W = 0.266 cm by Pozar's approximate design formula, which he states is
    within about 1 % of the exact result. Exact Cohn at that width:
    49.92 ohm (-0.17 %), inside that 1 %."""
    assert cf.cohn_stripline_z0_ohm(2.66, 3.2, 2.2) == approx(50.0, rel=0.01)


def test_fd_port_vs_cohn_single_within_fd_accuracy():
    """GATE: the ported FD solver (cases.py offset-stripline geometry, H1 = H2 = b/2, box 3 mm,
    n = 2/4/8 i.e. d = 0.01/0.005/0.0025 mm, three-grid Richardson at the observed order) against
    Cohn exact for W 0.2, b 0.4, eps_r 4: within the FD's stated +-0.1 % (LoO "Second reference":
    offset stripline). Measured: raw 49.2597 / 49.7352 / 49.9750, extrapolated 50.2191 at order
    0.99 vs Cohn 50.2162: +0.006 %. The half-domain ``layered_line`` (T = 0, d 0.005 / 0.0025 /
    0.00125): +0.0014 %."""
    cohn = cf.cohn_stripline_z0_ohm(0.2, 0.4, 4.0)
    raw = [fd.offset_stripline(n, 0.2, 0.2, 0.2, 4.0).z_ohm for n in (2, 4, 8)]
    ext = fd.richardson(raw)
    assert 0.9 < ext.order < 1.1
    assert ext.value == approx(cohn, rel=1e-3)
    raw = [fd.layered_line(d, width_mm=0.2, thickness_mm=0.0, trace_bottom_mm=0.2, height_mm=0.4,
                           eps_bands=[(0.0, 0.4, 4.0)]).z_ohm for d in (0.005, 0.0025, 0.00125)]
    assert fd.richardson(raw).value == approx(cohn, rel=1e-3)


def test_cohn_coupled_matches_loo_v3_and_single_limit():
    """Cohn coupled stripline (T = 0): LoO row V3 (W 0.15, S 0.25, b 0.4, eps_r 4: odd 55.126,
    even 61.268, 3 decimals) to the printed digits; as S -> infinity (S = 20 b) both modes equal
    the single strip to 1e-12; Z_odd < Z_single < Z_even at finite S; eps_eff = eps_r."""
    c = cf.cohn_coupled_stripline(0.15, 0.25, 0.4, 4.0)
    assert _printed(c.z_odd_ohm, 55.126, 3) and _printed(c.z_even_ohm, 61.268, 3)
    assert c.eps_eff_even == c.eps_eff_odd == 4.0
    single = cf.cohn_stripline_z0_ohm(0.15, 0.4, 4.0)
    assert c.z_odd_ohm < single < c.z_even_ohm
    far = cf.cohn_coupled_stripline(0.15, 8.0, 0.4, 4.0)
    assert far.z_odd_ohm == approx(single, rel=1e-12)
    assert far.z_even_ohm == approx(single, rel=1e-12)


def test_fd_vs_cohn_coupled_within_fd_accuracy():
    """The FD (``layered_line`` odd / even, T = 0, half width 1.5 mm, d 0.005 / 0.0025 / 0.00125
    mm, observed order) against Cohn coupled for the row V3 geometry: within +-0.1 %. Measured:
    odd 54.4341 / 54.7786 / 54.9518 -> 55.1270 (order 0.99) vs 55.1257, +0.0024 %; even
    60.6248 / 60.9448 / 61.1059 -> 61.2693 (order 0.99) vs 61.2678, +0.0025 %."""
    c = cf.cohn_coupled_stripline(0.15, 0.25, 0.4, 4.0)
    for mode, ref in (("odd", c.z_odd_ohm), ("even", c.z_even_ohm)):
        raw = [fd.layered_line(d, width_mm=0.15, thickness_mm=0.0, trace_bottom_mm=0.2, height_mm=0.4,
                               eps_bands=[(0.0, 0.4, 4.0)], mode=mode, gap_mm=0.25).z_ohm
               for d in (0.005, 0.0025, 0.00125)]
        assert fd.richardson(raw).value == approx(ref, rel=1e-3)


# ===================================================================== Hammerstad-Jensen


@pytest.mark.parametrize(("u", "printed"), [(0.5, 100.513), (1.0, 74.870), (2.0, 51.387)])
def test_hj_matches_loo_v5(u, printed):
    """Hammerstad-Jensen T = 0 (H 0.12, eps_r 3.9) reproduces LoO row V5's HJ column to the
    printed 3 decimals."""
    assert _printed(cf.hammerstad_jensen_microstrip(u * 0.12, 0.12, 3.9).z0_ohm, printed, 3)


@pytest.mark.parametrize(("u", "solver_dom1", "solver_dom2"),
                         [(0.5, 100.440, 100.465), (1.0, 74.822, 74.846), (2.0, 51.349, 51.374)])
def test_hj_vs_loo_field_solver_within_hj_accuracy(u, solver_dom1, solver_dom2):
    """Physics check independent of the shared Qucs transcription: HJ (T = 0, H 0.12, eps_r 3.9)
    against LoO's field-solver column of row V5 (domain 1 and 2) within HJ's stated 0.2 %.
    LoO records -0.073 % ... -0.025 %."""
    z = cf.hammerstad_jensen_microstrip(u * 0.12, 0.12, 3.9).z0_ohm
    assert z == approx(solver_dom1, rel=2e-3) and z == approx(solver_dom2, rel=2e-3)


def test_hj_pozar_design_example():
    """D. M. Pozar, "Microwave Engineering", worked microstrip design example (recalled, not
    re-read; edition and example number not checked): 50 ohm on d = 0.127 cm, eps_r 2.20 gives
    W/d = 3.081, eps_e = 1.87 with Pozar's simpler Hammerstad-type formulas (a different
    approximation from HJ 1980). HJ at W/d = 3.081: 50.02 ohm, eps_eff
    1.881 (+0.6 %). Two published approximations agreeing within 1 %: a sanity check only."""
    r = cf.hammerstad_jensen_microstrip(3.081 * 1.27, 1.27, 2.2)
    assert r.z0_ohm == approx(50.0, rel=0.01)
    assert r.eps_eff == approx(1.87, rel=0.01)


def test_hj_limits_and_thickness_continuity():
    """Exact limits of the HJ forms: eps_r = 1 gives eps_eff = 1 (T = 0 and T > 0); T -> 0 is
    continuous (T = 1e-9 mm vs T = 0: measured -1.3e-8 relative); thickness lowers Z0 (wider
    effective strip)."""
    for t in (0.0, 0.035):
        assert cf.hammerstad_jensen_microstrip(0.2, 0.12, 1.0, t).eps_eff == approx(1.0, abs=1e-14)
    z0 = cf.hammerstad_jensen_microstrip(0.2, 0.12, 4.17).z0_ohm
    assert cf.hammerstad_jensen_microstrip(0.2, 0.12, 4.17, 1e-9).z0_ohm == approx(z0, rel=1e-6)
    assert cf.hammerstad_jensen_microstrip(0.2, 0.12, 4.17, 0.035).z0_ohm < z0


def test_hj_thickness_correction_vs_finite_thickness_solves():
    """RECORDED, not an accuracy claim (the sources read state none for the thickness
    correction): HJ with T = 0.035 mm on LoO's F.Cu (W 0.2, H 0.12, eps_r 4.17, no mask) gives
    51.587 ohm (T = 0: 55.548). LoO row V2: 51.589 (-0.003 %); the independent FD value recorded in
    lordoftheohms_cases: 51.613 (-0.05 %). Sanity bound 1 %, labelled as such."""
    hj = cf.hammerstad_jensen_microstrip(0.2, 0.12, 4.17, 0.035).z0_ohm
    case = loo.by_id("V2/F.Cu no mask SE 0.20")
    assert hj == approx(case.z_ohm, rel=0.01)
    assert hj == approx(case.fd.z_ohm, rel=0.01)


# ===================================================================== Kirschning-Jansen

_V6 = [  # LoO row V6: H 0.12, eps_r 3.9, (W/H, S/H, KJ Z_even, KJ Z_odd), 3 decimals
    (0.5, 0.5, 126.377, 72.402), (0.5, 1, 116.047, 84.379), (0.5, 2, 107.250, 93.705),
    (1, 0.5, 91.428, 55.805), (1, 1, 85.409, 63.682), (1, 2, 79.752, 69.882),
    (2, 0.5, 60.131, 40.520), (2, 1, 57.305, 44.841), (2, 2, 54.363, 48.263),
]


@pytest.mark.parametrize(("u", "g", "z_even", "z_odd"), _V6)
def test_kj_matches_loo_v6(u, g, z_even, z_odd):
    """Kirschning-Jansen static even/odd Z (H 0.12, eps_r 3.9) reproduces LoO row V6's KJ columns
    to the printed 3 decimals (all nine W/H, S/H combinations)."""
    c = cf.kirschning_jansen_coupled_microstrip(u * 0.12, g * 0.12, 0.12, 3.9)
    assert _printed(c.z_even_ohm, z_even, 3) and _printed(c.z_odd_ohm, z_odd, 3)


_V6_SOLVER = [  # LoO row V6 field-solver columns: (W/H, S/H, Z_even, Z_odd), 3 decimals
    (0.5, 0.5, 126.519, 72.617), (0.5, 1, 115.798, 84.639), (0.5, 2, 106.934, 93.919),
    (1, 0.5, 91.309, 55.926), (1, 1, 85.154, 63.797), (1, 2, 79.600, 69.981),
    (2, 0.5, 59.926, 40.580), (2, 1, 57.123, 44.878), (2, 2, 54.331, 48.264),
]


@pytest.mark.parametrize(("u", "g", "z_even", "z_odd"), _V6_SOLVER)
def test_kj_vs_loo_field_solver_within_kj_accuracy(u, g, z_even, z_odd):
    """Physics check independent of the shared Qucs transcription: KJ static Z against LoO's
    field-solver columns of row V6 within KJ's stated 0.6 % (static impedances, inside its
    validity range). LoO records -0.341 % ... +0.307 %."""
    c = cf.kirschning_jansen_coupled_microstrip(u * 0.12, g * 0.12, 0.12, 3.9)
    assert c.z_even_ohm == approx(z_even, rel=6e-3) and c.z_odd_ohm == approx(z_odd, rel=6e-3)


def test_kj_tends_to_hj_single_line_at_wide_gap():
    """Wide-gap behaviour: KJ was fitted to reduce to the HJ single line as g -> infinity. At the
    edge of its validity (g = 10, W/H 1, eps_r 3.9) the physical coupling is far below 0.1 %, so
    Z_even and Z_odd must equal the single line within KJ's stated 0.6 %. Measured: Z_even
    +0.33 %, Z_odd -0.51 %; at g = 20 (outside validity) +0.06 % / -0.15 %."""
    single = cf.hammerstad_jensen_microstrip(0.12, 0.12, 3.9).z0_ohm
    c = cf.kirschning_jansen_coupled_microstrip(0.12, 1.2, 0.12, 3.9)
    assert c.z_even_ohm == approx(single, rel=0.006)
    assert c.z_odd_ohm == approx(single, rel=0.006)
    c20 = cf.kirschning_jansen_coupled_microstrip(0.12, 2.4, 0.12, 3.9)
    assert abs(c20.z_even_ohm - single) < abs(c.z_even_ohm - single)
    assert abs(c20.z_odd_ohm - single) < abs(c.z_odd_ohm - single)


# ======================================================================================== CPW


def test_cpw_infinite_substrate_matches_loo_v11_and_is_exact():
    """CPW on an infinitely thick substrate (exact): W 0.2, G 0.1, eps_r 4 -> 76.2009 ohm,
    eps_eff 2.5 (LoO row V11, 4 decimals); eps_eff = (eps_r + 1)/2 exactly."""
    r = cf.cpw_infinite_substrate(0.2, 0.1, 4.0)
    assert _printed(r.z0_ohm, 76.2009, 4)
    assert r.eps_eff == 2.5


def test_cpw_formulas_vs_loo_field_solver():
    """Physics check independent of the shared transcription: the exact infinite-substrate CPW
    against LoO's field solver on an 8 mm substrate (row V11, domain 1: 76.2938 ohm, eps_eff
    2.5035) within LoO's 0.3 % acceptance; the finite-substrate CPW and CPWG formulas (no
    accuracy stated) against LoO's solver for the three row-V12 cases with h >= 0.2 mm within a
    1 % band, labelled as a recorded band, not an accuracy (LoO records -0.54 % ... +0.03 %;
    at h = 0.1 mm the formulas are 1.7 % off and are not checked here)."""
    r = cf.cpw_infinite_substrate(0.2, 0.1, 4.0)
    assert r.z0_ohm == approx(76.2938, rel=3e-3) and r.eps_eff == approx(2.5035, rel=3e-3)
    for (w, g, h, er), z_cpw, z_cpwg in (((0.20, 0.10, 0.20, 4.4), 76.233, 61.467),
                                         ((0.20, 0.15, 0.30, 4.0), 87.945, 75.810),
                                         ((0.30, 0.10, 0.50, 3.9), 69.355, 64.937)):
        assert cf.cpw_finite_substrate(w, g, h, er).z0_ohm == approx(z_cpw, rel=1e-2)
        assert cf.cpwg(w, g, h, er).z0_ohm == approx(z_cpwg, rel=1e-2)


_V12 = [  # LoO rows V12a / V12b: (W, G, h, eps_r, CPW formula Z0, CPWG formula Z0), 3 decimals
    (0.20, 0.10, 0.20, 4.4, 76.651, 61.544), (0.20, 0.15, 0.30, 4.0, 88.289, 75.880),
    (0.30, 0.10, 0.50, 3.9, 69.451, 64.915), (0.15, 0.15, 0.10, 4.4, 101.916, 57.323),
]


@pytest.mark.parametrize(("w", "g", "h", "er", "z_cpw", "z_cpwg"), _V12)
def test_cpw_finite_and_cpwg_match_loo_v12(w, g, h, er, z_cpw, z_cpwg):
    """Finite-substrate CPW and CPWG partial-capacitance formulas reproduce LoO rows V12a / V12b's
    formula columns to the printed 3 decimals. (These are approximations with no stated
    accuracy: LoO records -1.7 % on Z0 against its solver and its FD for h < W + 2G.)"""
    assert _printed(cf.cpw_finite_substrate(w, g, h, er).z0_ohm, z_cpw, 3)
    assert _printed(cf.cpwg(w, g, h, er).z0_ohm, z_cpwg, 3)


def test_cpw_limits():
    """h -> infinity (h = 1000 (W + 2G)): finite-substrate CPW and CPWG both tend to the exact
    infinite-substrate CPW (to 1e-6 relative); LoO row V11 quotes +0.0033 % at h = 8 mm for the
    finite form (reproduced to 1e-5 absolute in percent). eps_r = 1: eps_eff = 1 exactly."""
    inf = cf.cpw_infinite_substrate(0.2, 0.1, 4.0)
    for fn in (cf.cpw_finite_substrate, cf.cpwg):
        r = fn(0.2, 0.1, 400.0, 4.0)
        assert r.z0_ohm == approx(inf.z0_ohm, rel=1e-6)
        assert r.eps_eff == approx(inf.eps_eff, rel=1e-6)
        assert fn(0.2, 0.1, 0.2, 1.0).eps_eff == approx(1.0, abs=1e-14)
    pct = (cf.cpw_finite_substrate(0.2, 0.1, 8.0, 4.0).z0_ohm / inf.z0_ohm - 1) * 100
    assert abs(pct - 0.0033) < 0.5e-4 + 1e-9


# ========================================================================== FD port itself


def test_fd_port_reproduces_loo_pinned_raw_values():
    """The port reproduces LoO's pinned FD raw values (its docs/validation.md, "Second
    reference" table, 3 decimals for Z0, 4 for eps_eff):
    offset stripline W 0.2, H1 0.1, H2 0.3, eps_r 4.4, n 2/4/8: 38.697 / 39.112 / 39.322;
    embedded microstrip W 0.2, H 0.1, cover 0.025, eps_r 4.4, box 3x2, d 0.005: 45.865, 3.6681;
    CPW (no backside metal) W 0.2, G 0.1, h 0.2, eps_r 4.4, box 3, d 0.01: 73.483, 2.4948;
    CPWG same geometry, d 0.01: 59.625, 2.9063.
    Measured: equal to the printed digits; the offset stripline extrapolates to 39.5338 at order
    0.99 (LoO: 39.536 at 0.98, from its rounded raw values)."""
    raw = [fd.offset_stripline(n, 0.2, 0.1, 0.3, 4.4).z_ohm for n in (2, 4, 8)]
    for v, p in zip(raw, (38.697, 39.112, 39.322)):
        assert _printed(v, p, 3)
    assert fd.richardson(raw).value == approx(39.536, rel=1e-4)
    e = fd.embedded_microstrip(4, 0.2, 0.1, 0.025, 4.4)
    assert _printed(e.z_ohm, 45.865, 3) and _printed(e.eps_eff, 3.6681, 4)
    c = fd.cpw(2, 0.2, 0.1, 0.2, 4.4)
    assert _printed(c.z_ohm, 73.483, 3) and _printed(c.eps_eff, 2.4948, 4)
    g = fd.cpw(2, 0.2, 0.1, 0.2, 4.4, backed=True)
    assert _printed(g.z_ohm, 59.625, 3) and _printed(g.eps_eff, 2.9063, 4)


def test_fd_homogeneous_shortcut_is_exact():
    """C is linear in eps: with one eps_r everywhere, the two-solve result equals eps_r * C_air
    to 1e-12 (the shortcut in line_impedance), so eps_eff = eps_r exactly."""
    d, nx, ny = 0.01, 101, 41

    def cond(X, Y):
        yield fd.near(Y, 0.2, d) & (np.abs(X - 0.5) <= 0.1 + 1e-9), 1.0

    two = fd.solve(nx, ny, d, lambda X, Y: np.full_like(X, 3.9), cond)
    air = fd.solve(nx, ny, d, lambda X, Y: np.ones_like(X), cond)
    assert two == approx(3.9 * air, rel=1e-12)
    eps_eff = fd.line_impedance(nx, ny, d, lambda X, Y: np.full_like(X, 3.9), cond).eps_eff
    assert eps_eff == approx(3.9, rel=1e-12)          # (3.9 C_air)/C_air: 3.9 to rounding, not bit-exact


def test_fd_richardson_and_grid_guards():
    """Richardson is exact for v(d) = v0 + c d^p (three grids recover v0 and p to 1e-12; two
    grids at the declared p recover v0); non-monotone grids and off-grid edges raise."""
    v = [7.0 + 0.3 * d ** 1.4 for d in (0.04, 0.02, 0.01)]
    r = fd.richardson(v)
    assert r.value == approx(7.0, rel=1e-12) and r.order == approx(1.4, rel=1e-12)
    assert fd.richardson(v[1:], order=1.4).value == approx(7.0, rel=1e-12)
    with pytest.raises(ValueError):
        fd.richardson([1.0, 1.2, 1.1])
    with pytest.raises(ValueError):
        fd.richardson([1.0, 1.2])
    with pytest.raises(ValueError):
        fd.layered_line(0.005, width_mm=0.125, thickness_mm=0.035, trace_bottom_mm=0.2, height_mm=0.375,
                        eps_bands=[(0.0, 0.375, 3.9)])   # W/2 = 0.0625 is off the 0.005 grid


def test_fd_finite_thickness_stripline_vs_loo_v7():
    """Independent second reference for LoO's finite-thickness stripline cases (row V7, innerB:
    homogeneous eps_r 3.9, base 0.2, T 0.035, planes 0.375 apart), within the FD's stated +-0.1 %
    for striplines. Measured: SE 0.125 (half width 1.0, d 0.0025 / 0.00125 / 0.000625):
    50.0291 / 50.0752 / 50.0936 -> 50.1057 (order 1.33) vs LoO 50.105 (+0.001 %); diff
    0.125/0.2 odd (d 0.005 / 0.0025 / 0.00125): 45.3707 / 45.4932 / 45.5421 -> Zdiff 91.149
    (order 1.33) vs LoO 91.150 (-0.001 %). The values are recorded in lordoftheohms_cases."""
    se = loo.by_id("V7/inner SE 0.125")
    bands = [(b.y0_mm, b.y1_mm, b.eps_r) for b in se.bands]
    raw = [fd.layered_line(d, width_mm=se.width_mm, thickness_mm=se.thickness_mm,
                           trace_bottom_mm=se.trace_bottom_mm, height_mm=se.top_plane_mm, eps_bands=bands,
                           half_width_mm=1.0).z_ohm for d in (0.0025, 0.00125, 0.000625)]
    ext = fd.richardson(raw).value
    assert ext == approx(se.z_ohm, rel=1e-3)
    assert ext == approx(se.fd.z_ohm, rel=1e-5)
    pair = loo.by_id("V7/inner diff 0.125/0.2")
    raw = [fd.layered_line(d, width_mm=pair.width_mm, thickness_mm=pair.thickness_mm,
                           trace_bottom_mm=pair.trace_bottom_mm, height_mm=pair.top_plane_mm, eps_bands=bands,
                           mode="odd", gap_mm=pair.gap_mm, half_width_mm=1.0).z_ohm
           for d in (0.005, 0.0025, 0.00125)]
    zdiff = 2 * fd.richardson(raw).value
    assert zdiff == approx(pair.z_ohm, rel=1e-3)
    assert zdiff == approx(pair.fd.z_ohm, rel=1e-5)


# ================================================================= LordOfTheOhms case table


def test_loo_case_table_is_consistent():
    """Every case: unique id, a quantity matching its topology, bands contiguous from the base
    plane, trace above the base, trapezoid top width = W - 0.7 T, mask only on open (microstrip)
    cases; the five plain cases carry an FD second reference that agrees with LoO's value within
    the FD's estimated uncertainty (+-0.1 % stripline, +-0.15 % the microstrip values computed
    here). Recorded FD vs LoO: +0.001 %, -0.001 %, +0.047 %, +0.050 %, +0.045 %."""
    ids = [c.case_id for c in loo.ALL_CASES]
    assert len(ids) == len(set(ids)) == 18
    assert len(loo.FINITE_THICKNESS) == 5
    for c in loo.ALL_CASES:
        assert c.quantity == ("zdiff" if c.gap_mm else "z0")
        assert c.bands[0].y0_mm == 0.0
        for lo, hi in zip(c.bands, c.bands[1:]):
            assert hi.y0_mm == approx(lo.y1_mm, abs=1e-12)
        assert c.bands[0].y1_mm == approx(c.trace_bottom_mm, abs=1e-12)
        if c.top_plane_mm is not None:
            assert c.bands[-1].y1_mm == approx(c.top_plane_mm, abs=1e-12)
            assert c.mask is None
        if c.width_top_mm is not None:
            assert c.width_top_mm == approx(c.width_mm - 0.7 * c.thickness_mm, abs=1e-12)
        assert c.loo_domain()["side_wall"] == "zero flux"
    for c in loo.FINITE_THICKNESS:
        tol = 1e-3 if c.top_plane_mm is not None else 1.5e-3
        assert c.fd.z_ohm == approx(c.z_ohm, rel=tol)


def test_loo_trace_outlines():
    """Outlines: rectangle area W T; exact trapezoid area (W + W_top)/2 T; the 8-slice staircase
    (half-width at each slice's mid-height) has the same area to 1e-12 (midpoint rule, linear
    taper); vertices counter-clockwise; a pair is mirror-symmetric about x = 0."""
    def area(p):
        x, y = np.array(p).T
        return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))

    rect = loo.by_id("V7/inner SE 0.125")
    (poly,) = loo.trace_outlines_mm(rect)
    assert area(poly) == approx(rect.width_mm * rect.thickness_mm, rel=1e-12)
    trap = loo.by_id("V7/masked trapezoid diff + G (F.Cu)")
    exact = (trap.width_mm + trap.width_top_mm) / 2 * trap.thickness_mm
    for slices in (None, 8):
        left, right = loo.trace_outlines_mm(trap, slices)
        assert area(left) == approx(exact, rel=1e-12) and area(right) == approx(exact, rel=1e-12)
        assert np.allclose(sorted((-x, y) for x, y in left), sorted(right), rtol=0, atol=1e-12)
    assert len(loo.trace_outlines_mm(trap, 8)[0]) == 32


# ================================================================================== lattice


def _abcd_far_end(s, *, z0, td, rs, rl, vs_s):
    """Laplace-domain far-end voltage of a lossless line from its ABCD matrix (independent of the
    lattice sum): A = D = cosh(s Td), B = Z0 sinh(s Td), C = sinh(s Td)/Z0."""
    a, b, c = math.cosh(s * td), z0 * math.sinh(s * td), math.sinh(s * td) / z0
    if math.isinf(rl):
        return vs_s / (a + rs * c)
    return vs_s * rl / (a * rl + b + rs * (c * rl + a))


def _abcd_near_end(s, *, z0, td, rs, rl, vs_s):
    a, b, c = math.cosh(s * td), z0 * math.sinh(s * td), math.sinh(s * td) / z0
    zin = a / c if math.isinf(rl) else (a * rl + b) / (c * rl + a)
    return vs_s * zin / (rs + zin)


def _laplace_piecewise_linear(fun, breaks, s):
    """Exact Laplace transform of a function that is linear between consecutive ``breaks`` (and
    whose tail beyond the last break is negligible): each piece is fitted through its 1/4 and
    3/4 points and integrated in closed form."""
    total = 0.0
    for a, b in zip(breaks[:-1], breaks[1:]):
        if b <= a:
            continue
        ta, tb = a + (b - a) / 4, a + 3 * (b - a) / 4
        fa, fb = float(fun(ta)), float(fun(tb))
        q = (fb - fa) / (tb - ta)
        p = fa - q * ta
        # integral of (p + q t) e^{-s t} over [a, b]; antiderivative -e^{-s t} ((p + q t)/s + q/s^2)
        ea, eb = math.exp(-s * a), math.exp(-s * b)
        total += ea * ((p + q * a) / s + q / s ** 2) - eb * ((p + q * b) / s + q / s ** 2)
    return total


@pytest.mark.parametrize(("rs", "rl", "rise"), [
    (25.0, math.inf, 0.0), (25.0, math.inf, 0.4e-9), (10.0, 200.0, 0.7e-9), (75.0, 0.0, 0.25e-9),
    (50.0, 50.0, 2.5e-9),
])
def test_lattice_matches_abcd_laplace_solution(rs, rl, rise):
    """GATE: the lattice sum (step and finite linear ramp, several terminations including open and
    short) equals the independent frequency-domain solution (the line's ABCD matrix) through the
    Laplace transform at real s = 0.3/Td ... 3/Td, at both ends, to 1e-9 relative. The lattice
    response is piecewise linear in t, so its transform is computed exactly piece by piece (the
    tail beyond 120 Td is below e^-36)."""
    z0, td, t0, v1 = 50.0, 1e-9, 0.2e-9, 3.3
    src = lattice.Ramp(0.0, v1, t0, rise)
    n = 60
    breaks = sorted({0.0} | {t0 + k * td + e for k in range(2 * n + 2) for e in (0.0, rise)})
    for s in (0.3 / td, 1.0 / td, 3.0 / td):
        vs_s = v1 * math.exp(-s * t0) * (1 / s if rise == 0 else (1 - math.exp(-s * rise)) / (s * s * rise))
        for pos, ref in ((1.0, _abcd_far_end), (0.0, _abcd_near_end)):
            got = _laplace_piecewise_linear(
                lambda t, pos=pos: lattice.line_voltage_v(t, z0_ohm=z0, delay_s=td, rs_ohm=rs, rl_ohm=rl,
                                                          source=src, position=pos), breaks, s)
            want = ref(s, z0=z0, td=td, rs=rs, rl=rl, vs_s=vs_s)
            assert got == approx(want, rel=1e-9)


def test_lattice_spec_probe_values():
    """The spec's probe: Rs 25, Z0 50, Td 1 ns, 3.3 V step, open far end: 4.4 V at 1 ns, then
    2.93333 V at 3 ns and 3.42222 V at 5 ns (alpha = 2/3, Gs = -1/3, GL = 1: 2.2 (1 + 1),
    then -2/3 * 2.2 ... exact fractions 4.4, 44/15, 154/45), to 1e-12."""
    kw = dict(z0_ohm=50.0, delay_s=1e-9, rs_ohm=25.0, rl_ohm=math.inf, source=lattice.step(3.3))
    v = lattice.line_voltage_v(np.array([0.5e-9, 1.5e-9, 3.5e-9, 5.5e-9]), **kw)
    assert v == approx([0.0, 4.4, 44 / 15, 154 / 45], rel=1e-12, abs=1e-12)
    assert lattice.line_voltage_v(200e-9, **kw) == approx(3.3, rel=1e-12)


def test_lattice_initial_dc_state_and_final_value():
    """A source that starts at v0 != 0: the line starts at the DC divider v0 RL/(Rs+RL)
    everywhere and settles to v1 RL/(Rs+RL) (|Gs GL| < 1), to 1e-12."""
    src = lattice.Ramp(1.0, 3.0, 1e-9, 0.3e-9)
    kw = dict(z0_ohm=60.0, delay_s=0.8e-9, rs_ohm=20.0, rl_ohm=150.0, source=src)
    for pos in (0.0, 0.37, 1.0):
        assert lattice.line_voltage_v(0.5e-9, position=pos, **kw) == approx(150 / 170, rel=1e-12)
        assert lattice.line_voltage_v(400e-9, position=pos, **kw) == approx(
            lattice.line_final_value_v(rs_ohm=20.0, rl_ohm=150.0, source=src), rel=1e-12)


def test_rc_step_vs_ode():
    """RC step (v_C = V (1 - e^-t/RC) after t0, from v_initial) against SciPy's ODE integrator
    (rtol 1e-12): agreement within 1e-9 V on a 2 V step."""
    r, c, v, t0, v_i = 50.0, 2e-12, 2.0, 0.1e-9, 0.5
    t = np.linspace(t0, t0 + 1e-9, 201)
    sol = solve_ivp(lambda _t, y: [(v - y[0]) / (r * c)], (t0, t[-1]), [v_i], t_eval=t, rtol=1e-12,
                    atol=1e-15)
    got = lattice.rc_step_v(t, r_ohm=r, c_f=c, v_step_v=v, t0_s=t0, v_initial_v=v_i)
    assert np.max(np.abs(got - sol.y[0])) < 1e-9
    assert lattice.rc_step_v(0.0, r_ohm=r, c_f=c, v_step_v=v, t0_s=t0, v_initial_v=v_i) == v_i


@pytest.mark.parametrize("r", [5.0, 2 * math.sqrt(10e-9 / 1e-12), 400.0])
def test_series_rlc_step_vs_ode(r):
    """Series RLC step (under-, critically and over-damped; L 10 nH, C 1 pF, critical R =
    2 sqrt(L/C) = 200 ohm) against SciPy's ODE integrator (rtol 1e-12): v_C within 1e-8 V and i
    within 1e-10 A on a 1 V step."""
    l_h, c_f, v = 10e-9, 1e-12, 1.0
    t = np.linspace(0.0, 2e-9, 401)

    def rhs(_t, y):                       # y = (v_C, i)
        return [y[1] / c_f, (v - r * y[1] - y[0]) / l_h]

    sol = solve_ivp(rhs, (0.0, t[-1]), [0.0, 0.0], t_eval=t, method="DOP853", rtol=1e-12, atol=1e-16)
    got = lattice.series_rlc_step(t, r_ohm=r, l_h=l_h, c_f=c_f, v_step_v=v)
    assert np.max(np.abs(got.v_c_v - sol.y[0])) < 1e-8
    assert np.max(np.abs(got.i_a - sol.y[1])) < 1e-10


def test_lc_free_oscillation_vs_ode_and_energy():
    """Lossless LC from v_C(0) = 1 V, i(0) = 2 mA: the closed form against SciPy's ODE integrator
    (within 1e-8 V / 1e-10 A), and its energy constant to 1e-12 relative."""
    l_h, c_f = 5e-9, 2e-12
    t = np.linspace(0.0, 3e-9, 301)
    sol = solve_ivp(lambda _t, y: [-y[1] / c_f, y[0] / l_h], (0.0, t[-1]), [1.0, 2e-3], t_eval=t,
                    method="DOP853", rtol=1e-12, atol=1e-16)
    got = lattice.lc_free_oscillation(t, l_h=l_h, c_f=c_f, v_c0_v=1.0, i_l0_a=2e-3)
    assert np.max(np.abs(got.v_c_v - sol.y[0])) < 1e-8
    assert np.max(np.abs(got.i_l_a - sol.y[1])) < 1e-10
    e0 = 0.5 * c_f * 1.0 + 0.5 * l_h * 4e-6
    assert np.allclose(got.energy_j, e0, rtol=1e-12, atol=0)


# ================================================================================ crosstalk


def _pair(kl, kc, z=50.0, v=1.5e8):
    """A symmetric pair whose isolated lines have Z0 = z, v (SI): L = [[L11, kl L11], ...],
    Maxwell C = [[C11, -kc C11], ...]."""
    c11, l11 = 1.0 / (z * v), z / v
    return [[l11, kl * l11], [kl * l11, l11]], [[c11, -kc * c11], [-kc * c11, c11]]


def test_pair_modes_homogeneous_identities():
    """Homogeneous pair (L = C^-1 / v^2): both modes travel at v, k = (Ze - Zo)/(Ze + Zo) =
    Cm/C11 = Lm/L11 exactly, and the weak forward coefficient is 0 (all to 1e-12)."""
    v = 1.5e8
    c = np.array([[100e-12, -12e-12], [-12e-12, 100e-12]])
    ell = np.linalg.inv(c) / v ** 2
    m = xt.symmetric_pair(ell, c)
    assert m.v_even_m_per_s == approx(v, rel=1e-12) and m.v_odd_m_per_s == approx(v, rel=1e-12)
    assert xt.coupling_coefficient(ell, c) == approx(0.12, rel=1e-12)
    assert m.k_l == approx(0.12, rel=1e-12)
    assert abs(xt.forward_coefficient_s_per_m(ell, c)) < 1e-12 * m.k_c / v
    with pytest.raises(ValueError):
        xt.symmetric_pair([[1e-7, 1e-8], [1e-8, 2e-7]], c)


def test_homogeneous_coupler_next_plateau_and_zero_fext():
    """Exact coupler result (Pozar sec. 7.6, recalled): a homogeneous pair with all four ports in
    Z0 = sqrt(Ze Zo) (no R_b) is matched at its input (near-end aggressor = v_s/2 for t < 2 Td),
    the near-end victim over 0 < t < 2 Td is k/(1 + sqrt(1 - k^2)) v_s/2, and the far-end victim
    is 0 at all times. Checked through the even/odd lattice solution to 1e-12 (k = 0.2)."""
    v = 1.5e8
    c = np.array([[100e-12, -20e-12], [-20e-12, 100e-12]])
    ell = np.linalg.inv(c) / v ** 2
    m = xt.symmetric_pair(ell, c)
    k = xt.coupling_coefficient(ell, c)
    term = xt.PiTermination(m.z0_ohm)
    length, vs = 0.15, 2.0
    td = length / v
    t = np.linspace(0.0, 9 * td, 2001)
    p = xt.symmetric_pair_voltages(t, l_h_per_m=ell, c_f_per_m=c, length_m=length, source=lattice.step(vs),
                                   near=term, far=term)
    inside = (t > 0) & (t < 2 * td)
    assert p.near_1_v[inside] == approx(vs / 2, rel=1e-12)
    assert p.near_2_v[inside] == approx(xt.homogeneous_next_plateau(k) * vs / 2, rel=1e-12)
    assert np.max(np.abs(p.far_2_v)) < 1e-12 * vs


def test_weak_coupling_formulas_are_the_small_coupling_limit():
    """GATE for the weak-coupling formulas: the exact even/odd solution of an inhomogeneous pair
    (kL = 2 s, kC = s; Z0 50 ohm, v 1.5e8 m/s, 0.1 m, matched in Z0 = sqrt(L11/C11) at all four
    ports, 50 ps ramp, V_A = 1 V) against Kb V_A (NEXT plateau, saturated: 2 Td = 1.33 ns >> tr)
    and kf length V_A / tr (FEXT peak). The relative error must be below (kL + kC)^2 and fall as
    the square of the coupling (ratio to the next-larger s between 3 and 5). Measured relative
    errors, s = 0.04 / 0.02 / 0.01: NEXT 1.30e-3 / 3.25e-4 / 8.1e-5; FEXT 8.6e-4 / 2.2e-4 / 5.6e-5.
    (At s = 0.08 the modal delay spread exceeds tr, outside the FEXT formula's validity: -6.6 %.)"""
    length, tr = 0.1, 50e-12

    def errors(s):
        ell, c = _pair(2 * s, s)
        m = xt.symmetric_pair(ell, c)
        z = math.sqrt(ell[0][0] / c[0][0])
        assert xt.modal_delay_spread_s(ell, c, length) < tr
        term = xt.PiTermination(z)
        t = np.linspace(0.0, 6 * length / m.v_m_per_s, 60001)
        p = xt.symmetric_pair_voltages(t, l_h_per_m=ell, c_f_per_m=c, length_m=length,
                                       source=lattice.Ramp(0.0, 2.0, 0.0, tr), near=term, far=term)
        t_mid = 0.5 * (tr + 2 * length / max(m.v_even_m_per_s, m.v_odd_m_per_s))
        next_exact = float(np.interp(t_mid, t, p.near_2_v))
        fext_exact = float(p.far_2_v[np.argmax(np.abs(p.far_2_v))])
        kw = dict(length_m=length, rise_s=tr, v_aggressor_v=1.0)
        return (abs(next_exact / xt.next_peak_v(ell, c, **kw) - 1),
                abs(fext_exact / xt.fext_peak_v(ell, c, **kw) - 1))

    scales = (0.04, 0.02, 0.01)
    errs = [errors(s) for s in scales]
    for s, (e_next, e_fext) in zip(scales, errs):
        assert e_next < (3 * s) ** 2 and e_fext < (3 * s) ** 2
    for (big_next, big_fext), (small_next, small_fext) in zip(errs, errs[1:]):
        assert 3 < big_next / small_next < 5 and 3 < big_fext / small_fext < 5


def test_next_unsaturated_short_line():
    """Short line (2 Td < tr): the weak NEXT peak is Kb V_A 2 Td / tr. Exact even/odd solution,
    kL = 0.02, kC = 0.01, 10 mm, 400 ps ramp: the near-end victim peak agrees within (kL + kC)^2
    relative. Measured: 0.0025 V both, relative difference -2.3e-11."""
    ell, c = _pair(0.02, 0.01)
    length, tr = 0.01, 400e-12
    m = xt.symmetric_pair(ell, c)
    assert 2 * length / m.v_m_per_s < tr
    term = xt.PiTermination(math.sqrt(ell[0][0] / c[0][0]))
    t = np.linspace(0.0, 2 * tr, 40001)
    p = xt.symmetric_pair_voltages(t, l_h_per_m=ell, c_f_per_m=c, length_m=length,
                                   source=lattice.Ramp(0.0, 2.0, 0.0, tr), near=term, far=term)
    want = xt.next_peak_v(ell, c, length_m=length, rise_s=tr, v_aggressor_v=1.0)
    assert want == approx(xt.backward_coefficient(ell, c) * 2 * length / m.v_m_per_s / tr, rel=1e-12)
    assert np.max(p.near_2_v) == approx(want, rel=0.03 ** 2)


def test_pi_termination_matches_both_modes():
    """The pi network R_g = Ze, R_b = 2 Ze Zo/(Ze - Zo) terminates both modes in their own
    impedance: an inhomogeneous pair (kL 0.15, kC 0.05) shows no reflection; the voltages at
    both ends after the last modal arrival and the ramp are constant to 1e-12 (t = Tmax + tr +
    10 ps vs 7 Tmax)."""
    ell, c = _pair(0.15, 0.05)
    pi = xt.matched_pi_termination(ell, c)
    m = xt.symmetric_pair(ell, c)
    assert pi.r_ground_ohm == approx(m.z_even_ohm, rel=1e-12)
    assert pi.odd_ohm() == approx(m.z_odd_ohm, rel=1e-12)
    length, tr = 0.1, 50e-12
    t_max = length / min(m.v_even_m_per_s, m.v_odd_m_per_s)
    t = np.array([t_max + tr + 10e-12, 7 * t_max])
    p = xt.symmetric_pair_voltages(t, l_h_per_m=ell, c_f_per_m=c, length_m=length,
                                   source=lattice.Ramp(0.0, 1.0, 0.0, tr), near=pi, far=pi)
    for v in (p.near_1_v, p.near_2_v, p.far_1_v, p.far_2_v):
        assert v[0] == approx(v[1], rel=1e-12, abs=1e-15)


def test_matched_t_termination_gives_a_clean_launch():
    """Behind the matched T network (R_s = Zo, R_sh = (Ze - Zo)/2; HHM sec. 3.8.2) the launch is
    (v_s/2, 0): a homogeneous pair (k = 0.2) shows 0 on the victim at both ends at all times,
    and an inhomogeneous pair (kL 0.15, kC 0.05) shows 0 at the near end and exactly
    (v_s/4) [r(t - Te) - r(t - To)] at the far end (r: the source ramp), to 1e-12."""
    v = 1.5e8
    c = np.array([[100e-12, -20e-12], [-20e-12, 100e-12]])
    for ell, cap in ((np.linalg.inv(c) / v ** 2, c), _pair(0.15, 0.05)):
        m = xt.symmetric_pair(ell, cap)
        tt = xt.matched_t_termination(ell, cap)
        assert tt.even_ohm() == approx(m.z_even_ohm, rel=1e-12)
        assert tt.odd_ohm() == approx(m.z_odd_ohm, rel=1e-12)
        length, vs = 0.1, 2.0
        src = lattice.Ramp(0.0, vs, 20e-12, 50e-12)
        te, to = length / m.v_even_m_per_s, length / m.v_odd_m_per_s
        t = np.linspace(0.0, 4 * max(te, to), 4001)
        p = xt.symmetric_pair_voltages(t, l_h_per_m=ell, c_f_per_m=cap, length_m=length, source=src,
                                       near=tt, far=tt)
        assert p.near_1_v == approx(src(t) / 2, rel=1e-12, abs=1e-12)
        assert np.max(np.abs(p.near_2_v)) < 1e-12 * vs
        assert p.far_2_v == approx((src(t - te) - src(t - to)) / 4, rel=1e-12, abs=1e-12 * vs)


def test_matched_pi_with_one_leg_source_couples_through_r_between():
    """The one-leg pi source (EMF in series with line 1's R_g, matched pi, HHM sec. 3.8.1): R_b
    puts (1 - Zo/Ze) v_s/4 on the victim at launch, even for a homogeneous pair, where the line
    itself adds no far-end crosstalk. k = 0.2 (Ze 83.33, Zo 55.56 ohm): 0.08333 V per volt at
    both ends, to 1e-12. This is source-network coupling, not FEXT."""
    v = 1.5e8
    c = np.array([[100e-12, -20e-12], [-20e-12, 100e-12]])
    ell = np.linalg.inv(c) / v ** 2
    m = xt.symmetric_pair(ell, c)
    pi = xt.matched_pi_termination(ell, c)
    t = np.array([0.5, 1.5, 3.5]) * 0.1 / v
    p = xt.symmetric_pair_voltages(t, l_h_per_m=ell, c_f_per_m=c, length_m=0.1, source=lattice.step(1.0),
                                   near=pi, far=pi)
    want = (1 - m.z_odd_ohm / m.z_even_ohm) / 4
    assert p.near_2_v == approx(want, rel=1e-12)
    assert p.far_2_v[1:] == approx(want, rel=1e-12) and p.far_2_v[0] == 0.0


def test_pair_dc_state_matches_nodal_analysis():
    """Independent check of the even/odd split (incl. the odd-mode Thevenin scaling): with
    mismatched networks, the late-time voltages equal a DC nodal analysis of the resistor
    network (lines as wires) to 1e-9. Pi: near R_g 30, R_b 200, source 1 V in line 1's leg;
    far R_g 80, R_b 500. T: near R_s 30, R_sh 20, source in line 1's arm; far R_s 60, R_sh 15."""
    ell, c = _pair(0.1, 0.06)
    near, far = xt.PiTermination(30.0, 200.0), xt.PiTermination(80.0, 500.0)
    p = xt.symmetric_pair_voltages(np.array([200e-9]), l_h_per_m=ell, c_f_per_m=c, length_m=0.1,
                                   source=lattice.step(1.0), near=near, far=far)
    g_g = 1 / 30 + 1 / 80
    g_b = 1 / 200 + 1 / 500
    y = np.array([[g_g + g_b, -g_b], [-g_b, g_g + g_b]])
    v1, v2 = np.linalg.solve(y, [1.0 / 30, 0.0])
    for got, want in ((p.near_1_v, v1), (p.far_1_v, v1), (p.near_2_v, v2), (p.far_2_v, v2)):
        assert float(got[0]) == approx(want, rel=1e-9)
    # T networks: near R_s 30, R_sh 20 (source 1 V in line 1's arm); far R_s 60, R_sh 15.
    # Unknowns (V1, V2, near node, far node); KCL with the EMF in the branch near node -> line 1.
    rsn, rshn, rsf, rshf = 30.0, 20.0, 60.0, 15.0
    p = xt.symmetric_pair_voltages(np.array([200e-9]), l_h_per_m=ell, c_f_per_m=c, length_m=0.1,
                                   source=lattice.step(1.0), near=xt.TTermination(rsn, rshn),
                                   far=xt.TTermination(rsf, rshf))
    a = np.array([[1 / rsn + 1 / rsf, 0, -1 / rsn, -1 / rsf],
                  [0, 1 / rsn + 1 / rsf, -1 / rsn, -1 / rsf],
                  [-1 / rsn, -1 / rsn, 2 / rsn + 1 / rshn, 0],
                  [-1 / rsf, -1 / rsf, 0, 2 / rsf + 1 / rshf]])
    v1, v2, _, _ = np.linalg.solve(a, [1.0 / rsn, 0.0, -1.0 / rsn, 0.0])
    for got, want in ((p.near_1_v, v1), (p.far_1_v, v1), (p.near_2_v, v2), (p.far_2_v, v2)):
        assert float(got[0]) == approx(want, rel=1e-9)


def test_floating_t_source_launches_no_even_mode():
    """A T source end without shunt (R_sh = math.inf: the source floats between the lines, the
    even mode sees an open) launches only the odd mode: V1 = -V2 everywhere, and line 1 equals
    the odd-mode single line (Zo, To) between R_s = 40 ohm and the far end's odd resistance
    (matched T: Zo), driven by v_s/2, to 1e-12 (kL 0.15, kC 0.05)."""
    ell, c = _pair(0.15, 0.05)
    m = xt.symmetric_pair(ell, c)
    far = xt.matched_t_termination(ell, c)
    src = lattice.Ramp(0.0, 1.0, 10e-12, 50e-12)
    t = np.linspace(0.0, 3e-9, 601)
    p = xt.symmetric_pair_voltages(t, l_h_per_m=ell, c_f_per_m=c, length_m=0.1, source=src,
                                   near=xt.TTermination(40.0, math.inf), far=far)
    assert p.near_1_v == approx(-p.near_2_v, rel=1e-12, abs=1e-15)
    assert p.far_1_v == approx(-p.far_2_v, rel=1e-12, abs=1e-15)
    odd = lattice.line_voltage_v(t, z0_ohm=m.z_odd_ohm, delay_s=0.1 / m.v_odd_m_per_s, rs_ohm=40.0,
                                 rl_ohm=m.z_odd_ohm, source=lattice.Ramp(0.0, 0.5, 10e-12, 50e-12))
    assert p.far_1_v == approx(odd, rel=1e-12, abs=1e-15)


def test_pair_without_coupling_is_a_single_line():
    """Lm = Cm = 0: the victim stays at 0 and the aggressor equals the single-line lattice
    solution, to 1e-12."""
    ell, c = _pair(0.0, 0.0)
    t = np.linspace(0.0, 5e-9, 501)
    src = lattice.Ramp(0.0, 1.0, 0.1e-9, 0.2e-9)
    p = xt.symmetric_pair_voltages(t, l_h_per_m=ell, c_f_per_m=c, length_m=0.1, source=src,
                                   near=xt.PiTermination(25.0), far=xt.PiTermination(math.inf))
    single = lattice.line_voltage_v(t, z0_ohm=50.0, delay_s=0.1 / 1.5e8, rs_ohm=25.0, rl_ohm=math.inf,
                                    source=src)
    assert np.max(np.abs(p.near_2_v)) < 1e-12 and np.max(np.abs(p.far_2_v)) < 1e-12
    assert p.far_1_v == approx(single, rel=1e-12, abs=1e-12)
