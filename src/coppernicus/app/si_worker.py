"""The SI pages' background run (0.6.x Task 2.1, spec A1): one :class:`SiWorker` runs one function of the
SI service (``coppernicus.service.si`` / ``service.si_sweep``), the same the command line and the MCP
server call, so the app's numbers are theirs. It wires the service's hooks to Qt signals: ``progress``
(each line, and its whole percent when the line gives one), ``cancelled`` (asked at the service's own
checks) and ``said`` (each channel's estimate before it runs). Workers: the service's own policy (one in
the packaged app); the mesher: always the rust one, through the meshing protocol (the app's Mesher box
does not apply to SI).
"""

from __future__ import annotations

import re
import traceback
from typing import Any, Callable, Dict, Optional, Tuple

from PySide6.QtCore import QThread, Signal

from coppernicus.service import errors as E
from coppernicus.service.errors import ServiceError
from coppernicus.service.session import Session

#: The jobs a worker runs: (the service function's module and name, the hooks it takes).
JOBS: Dict[str, Tuple[str, str, Tuple[str, ...]]] = {
    "propose": ("coppernicus.service.si", "si_propose_channel", ()),
    "extract_estimate": ("coppernicus.service.si", "si_extract_estimate", ()),
    "extract": ("coppernicus.service.si", "si_extract", ("progress", "cancelled", "said")),
    "solve": ("coppernicus.service.si", "solve_si", ("progress", "cancelled", "said")),
    "sweep": ("coppernicus.service.si_sweep", "sweep_si", ("progress", "cancelled", "said")),
}
UNEXPECTED = "Unexpected error:\n"     # what ``failed`` carries first for an error that is not the service's
_PERCENT = re.compile(r"(\d+) %")


def job_function(job: str) -> Tuple[Callable[..., Any], Tuple[str, ...]]:
    """The service function of ``job`` and the hooks it takes."""
    import importlib
    module, name, hooks = JOBS[job]
    return getattr(importlib.import_module(module), name), hooks


def percent_of(text: str) -> Optional[int]:
    """The whole percent a progress line gives (its last "N %"), or None."""
    found = _PERCENT.findall(text)
    return int(found[-1]) if found else None


class SiWorker(QThread):
    """``SiWorker(job, kwargs)``: runs the service function of ``job`` (:data:`JOBS`) with ``kwargs`` and
    ``session`` (the controller's, so a board the window opened is reused; a fresh one when None).
    Signals: ``message(text)`` each progress line, ``percent(n)`` its whole percent (-1: a line without
    one), ``said(channel, estimate)``, then one of ``succeeded(document)``, ``failed(error)`` (the
    :class:`ServiceError` as it is, or a text for an unexpected error) and ``cancelled()``. ``generation``:
    set by the controller, which drops a result of an older one."""

    message = Signal(str)
    percent = Signal(int)
    said = Signal(str, object)          # channel, its estimate (a dict)
    succeeded = Signal(object)          # the service's document (a dict)
    failed = Signal(object)             # ServiceError, or str
    cancelled = Signal()

    def __init__(self, job: str, kwargs: Dict[str, Any], session: Optional[Session] = None, parent=None):
        super().__init__(parent)
        if job not in JOBS:
            raise ValueError(f"unknown SI job {job!r} (the jobs: {', '.join(JOBS)})")
        self.job = job
        self.kwargs = dict(kwargs)
        self.session = session if session is not None else Session()
        self.generation = 0
        self.fingerprints: Dict[str, str] = {}      # set by the controller: each channel's, at the start
        self.level = ""                              # set by the controller: the run's extraction level
        self._cancel = False

    def cancel(self) -> None:
        """Stop at the service's next check (it then reports ``cancelled``)."""
        self._cancel = True

    @property
    def cancel_asked(self) -> bool:
        return self._cancel

    def _progress(self, text: str) -> None:
        self.message.emit(str(text))
        pct = percent_of(str(text))
        self.percent.emit(-1 if pct is None else pct)

    def run(self) -> None:
        fn, hooks = job_function(self.job)
        kw = dict(self.kwargs, session=self.session)
        if "progress" in hooks:
            kw["progress"] = self._progress
        if "cancelled" in hooks:
            kw["cancelled"] = lambda: self._cancel
        if "said" in hooks:
            kw["said"] = lambda channel, estimate: self.said.emit(str(channel), dict(estimate))
        try:
            doc = fn(**kw)
        except ServiceError as e:
            if e.code == E.CANCELLED:
                self.cancelled.emit()
            else:
                self.failed.emit(e)
        except Exception:                                   # noqa: BLE001 - shown to the user
            self.failed.emit(UNEXPECTED + traceback.format_exc())
        else:
            self.succeeded.emit(doc)
