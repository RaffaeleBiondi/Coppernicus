"""The aggressors of a victim line (0.7.0): every neighbouring net's weak-coupling estimate of the noise it
puts on the victim, ranked, with the sections responsible. An estimate for the choice of the nets to solve
and for the ones left out; never a verdict by itself."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple, Optional, Tuple

#: What happens to a ranked net: in the coupled solve, left out of it (over ``max_aggressors``), without a
#: channel with a confirmed driver, or declared quiet by the user.
STATES = ("simulated", "left_out", "no_channel", "quiet")


class Drive(NamedTuple):
    """An aggressor's launched swing (V) and 0-100 % ramp time (s), where they come from, and ``assumed``:
    not confirmed by the user (good for ranking, never for a pass)."""
    swing_v: float
    rise_s: float
    source: str
    assumed: bool


class AggressorSection(NamedTuple):
    """One stretch of a net beside the victim: position on the victim's path (mm), the victim's layer, the
    edge-to-edge gap, Kb, Kf and the noise this stretch alone would give (V, signed far-end)."""
    start_mm: float
    end_mm: float
    layer: str
    gap_mm: float
    kb: float
    kf_s_per_m: float
    next_v: float
    fext_v: float


@dataclass(frozen=True)
class AggressorEstimate:
    net: str
    channel: Optional[str]
    drive: Drive
    next_v: float
    fext_v: float
    peak_v: float
    coupled_length_mm: float
    sections: Tuple[AggressorSection, ...]
    state: str
    error_v: float = 0.0
    error_reliable: bool = True


@dataclass(frozen=True)
class AggressorRanking:
    """``items``: strongest first. ``left_out_total_v``: the sum of the peaks (errors included) of the nets
    that are neither simulated nor quiet; ``unseen_bound_v``: what copper outside the window or under the
    coupling limit can add at most."""
    items: Tuple[AggressorEstimate, ...]
    left_out_total_v: float
    unseen_bound_v: float
    assumptions: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()
