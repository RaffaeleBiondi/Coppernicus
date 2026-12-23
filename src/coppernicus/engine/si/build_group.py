"""The circuit of a group of coupled channels (0.7.0): every member's own line, vias, pads, parts and ends as
in ``build.py``, with the coupled stretches as N-conductor lines (``circuit.MTL``)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional, Sequence, Tuple

from coppernicus.engine.si.build import BuildIssue, ChannelEnds, ChannelInputs, PartInputs
from coppernicus.engine.si.circuit import Circuit
from coppernicus.engine.si.coupled import CoupledGeometry, GroupMatrices


@dataclass(frozen=True, eq=False)
class GroupMember:
    """One channel of the group: its extracted inputs and its driver and receivers."""
    name: str
    inputs: ChannelInputs
    ends: ChannelEnds


@dataclass(frozen=True, eq=False)
class BuiltGroup:
    """``circuit`` None when an issue blocks it. ``probes``: member -> pin -> node (the driver's pad, each
    receiver's die, each observe pin's pad). ``sections``: how each coupled section was modelled."""
    circuit: Optional[Circuit]
    probes: Dict[str, Dict[str, str]]
    sections: Tuple[Dict[str, Any], ...] = ()
    issues: Tuple[BuildIssue, ...] = ()
    assumptions: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()


def build_group(members: Sequence[GroupMember], geometry: CoupledGeometry, matrices: Sequence[GroupMatrices],
                *, across_parts: Sequence[PartInputs] = (), copper_temp_c: float = 20.0,
                eps: float = 0.01) -> BuiltGroup:
    raise NotImplementedError("0.7.0 Task 6")
