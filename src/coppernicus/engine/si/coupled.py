"""Coupled lines of a group (0.7.0): where the paths of several nets run side by side, one cross-section
per coupled stretch, and its N-conductor matrices with a stated error.

Members keep their names in the group's order; a member is a channel. Copper that is not a member is at
0 V in both solves (dielectric and vacuum) and ``L = mu0 eps0 inv(C0)`` of the members only, so
``L C = mu eps I`` holds in a homogeneous dielectric (a stripline shows no false far-end noise). It
differs from the single line's convention of ``si extract`` (neighbours carry no current) at second
order in the coupling."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, NamedTuple, Optional, Sequence, Tuple

import numpy as np

from coppernicus.engine.si.extract import ExtractionCache, ExtractorSettings
from coppernicus.engine.si.sections import Cancel, Cut, PathCutter


class MemberSpan(NamedTuple):
    """The stretch of one member's path in a coupled section (mm along its path ``path``, start < end);
    ``reversed``: its path runs against the first member's there."""
    member: str
    path: int
    start_mm: float
    end_mm: float
    reversed: bool


@dataclass(frozen=True, eq=False)
class CoupledSection:
    """A stretch where the same members run side by side: one span per member, the cut, and the coupled
    length (the shortest span; a longer member keeps its remainder as a single line)."""
    index: int
    spans: Tuple[MemberSpan, ...]
    cut: Cut
    length_mm: float


@dataclass(frozen=True, eq=False)
class CoupledGeometry:
    members: Tuple[str, ...]
    sections: Tuple[CoupledSection, ...]
    issues: Tuple[str, ...] = ()
    assumptions: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()


@dataclass(frozen=True, eq=False)
class GroupMatrices:
    """L (H/m) and Maxwell C (F/m) of ``members``, symmetric, in their order, with the absolute error of
    each term; ``error_reliable`` False: the errors are not a bound. ``level``: "full", "quick" or
    "super_quick"."""
    members: Tuple[str, ...]
    l_h_per_m: np.ndarray
    c_f_per_m: np.ndarray
    l_error_h_per_m: np.ndarray
    c_error_f_per_m: np.ndarray
    error_reliable: bool
    level: str


class Coupling(NamedTuple):
    """Weak-coupling coefficients of ``other`` onto the victim: Kb = (Lm/L + Cm/C)/4 (no unit) and
    Kf = (Cm/C - Lm/L)/(2 v) (s/m, signed), the victim line's speed, and their absolute errors."""
    kb: float
    kf_s_per_m: float
    kb_error: float
    kf_error_s_per_m: float
    speed_m_per_s: float


class PairZ(NamedTuple):
    """A pair's impedances (ohm): ``zdiff`` = 2 ``zodd``, ``zcm`` = ``zeven`` / 2, with absolute errors;
    ``symmetric`` False: unequal members, the values are a stated approximation."""
    zodd: float
    zeven: float
    zdiff: float
    zcm: float
    zdiff_error: float
    zcm_error: float
    symmetric: bool


def coupled_geometry(members: Mapping[str, Sequence[PathCutter]], *, window_mm: Optional[float] = None,
                     cancelled: Cancel = None) -> CoupledGeometry:
    raise NotImplementedError("0.7.0 Task 1")


def group_matrices(section: CoupledSection, settings: ExtractorSettings, *,
                   cache: Optional[ExtractionCache] = None) -> GroupMatrices:
    raise NotImplementedError("0.7.0 Task 1")


def coupling(m: GroupMatrices, victim: str, other: str) -> Coupling:
    raise NotImplementedError("0.7.0 Task 1")


def pair_impedances(m: GroupMatrices) -> PairZ:
    raise NotImplementedError("0.7.0 Task 1")
