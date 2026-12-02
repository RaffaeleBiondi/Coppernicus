"""Reference oracle: the exact capacitance of a circular disk over an infinite ground plane in a
homogeneous dielectric, from Love's integral equation solved numerically.

Source: E. R. Love, "The electrostatic field of two equal circular co-axial conducting disks",
Q. J. Mech. Appl. Math. 2 (1949), 428-451. For two coaxial disks of radius a, separation
d = kappa * a, charges +Q and -Q (Love's equation with the minus sign):

    f(x) - (1/pi) * integral_{-1}^{1} kappa f(t) / (kappa^2 + (x - t)^2) dt = 1,   |x| <= 1,
    C_pair = 4 eps a * integral_0^1 f(x) dx.

A disk at height h over a plane is half of the pair at d = 2h (its image), so
C_disk = 2 * C_pair(kappa = 2h/a). Method: Nystrom on Gauss-Legendre nodes; the kernel is smooth
for kappa > 0 and its width is kappa, so the node count grows as kappa falls.

Limits checked by tests/test_si_love_disk.py: convergence in the node count; a/h -> 0 the
isolated disk 8 eps a with its image correction, 8 eps a / (1 - a/(pi h)); a/h -> infinity the
parallel plate eps pi a^2 / h plus a fringing excess tending to Kirchhoff's edge term.

Written by Task 1.6a (recorded exception to Global Constraint 6, reviewed with that task).
"""

import math

import numpy as np

EPS0_F_PER_M = 8.8541878128e-12          # CODATA 2018


def nodes_for(kappa: float) -> int:
    """Gauss-Legendre node count for a kernel of width ``kappa`` (converged to ~1e-7)."""
    return max(400, int(math.ceil(16.0 / kappa)))


def love_pair(kappa: float, n: int | None = None) -> float:
    """C/(eps a) of the two-disk capacitor at separation ``kappa`` radii (charges +-Q)."""
    if not kappa > 0:
        raise ValueError("kappa must be positive")
    n = nodes_for(kappa) if n is None else n
    x, w = np.polynomial.legendre.leggauss(n)
    k = kappa / (kappa ** 2 + (x[:, None] - x[None, :]) ** 2) * w[None, :] / math.pi
    f = np.linalg.solve(np.eye(n) - k, np.ones(n))
    return 2.0 * float(np.sum(w * f))             # 4 * int_0^1 f = 2 * int_-1^1 f (f even)


def disk_over_plane_c_f(radius_mm: float, height_mm: float, eps_r: float, n: int | None = None) -> float:
    """Capacitance (F) of a disk of ``radius_mm`` at ``height_mm`` over an infinite plane, the
    space filled with ``eps_r`` (image method: twice the pair at d = 2h)."""
    a_m = radius_mm * 1e-3
    return 2.0 * EPS0_F_PER_M * eps_r * a_m * love_pair(2.0 * height_mm / radius_mm, n)
