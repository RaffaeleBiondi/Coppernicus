"""The board's temperature over time: C·dT/dt + G·T = P(t) on the grid of the board temperature
(:mod:`coppernicus.engine.thermal`)."""

from __future__ import annotations

from typing import Callable, Optional

from coppernicus.engine.board import Board, EngineError
from coppernicus.project import Project
from coppernicus.thermal_transient import (
    ThermalTransientRequest,
    ThermalTransientResult,
    TransientEstimate,
)


class TransientTooLarge(EngineError):
    """The estimate is over this machine's memory and the run was not confirmed: nothing was
    solved. ``estimate`` says what it needs."""

    def __init__(self, estimate: TransientEstimate):
        super().__init__(estimate.text)
        self.estimate = estimate


def thermal_transient_estimate(board: Board, project: Project,
                               request: ThermalTransientRequest) -> TransientEstimate:
    """What the transient would cost, without solving anything. Raises :class:`EngineError` for a
    request that cannot run (a gap in a timeline, an unknown state...)."""
    raise NotImplementedError


def solve_thermal_transient(board: Board, project: Project, request: ThermalTransientRequest, *,
                            confirm_large: bool = False,
                            progress: Optional[Callable[[str], None]] = None,
                            cancelled: Callable[[], bool] = lambda: False) -> ThermalTransientResult:
    """Every timeline of ``request`` on ``project`` (its KiCad fields already merged, as for
    ``solve_project_tree``).

    Raises :class:`TransientTooLarge` when the estimate is over this machine's memory and
    ``confirm_large`` is not set, :class:`EngineError` for what the user can fix, and
    :class:`coppernicus.engine.Cancelled` when ``cancelled()`` turns true."""
    raise NotImplementedError
