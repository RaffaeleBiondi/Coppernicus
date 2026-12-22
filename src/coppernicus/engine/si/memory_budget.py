"""The memory an SI extraction may take on this machine, all its processes together.

Used twice, as the estimates of :mod:`coppernicus.engine.si.solve_memory`: the service chooses the worker
count from it (:func:`coppernicus.service.si.workers_for_memory`) and the extractor's pool admits its jobs
within it (:class:`coppernicus.engine.si.extract._Runner`). It never changes a number of a result.

The budget (:func:`memory_budget`; owner decision 2026-12-22) is three quarters of the machine's memory
(:data:`MEMORY_SHARE`), never more than what is available when it is read: before a run for its estimate, then
at the start of each batch of solves. :data:`MAIN_PROCESS_BYTES` of it are the main process's (the board, the
walks, the cache), the rest the solves'.

What is available (:func:`available_memory`):

* macOS: the free, speculative and inactive pages of ``vm_stat``. Its purgeable pages are left out: they are
  also counted among the active and inactive ones. Part of the inactive pages may have to be compressed or
  written out before they are free, so the figure is on the high side.
* Linux: ``MemAvailable`` of /proc/meminfo; Windows: the available physical memory (both through KiPI). A
  container's own limit is not read.

Where it cannot be read, half of the machine's memory stands in for it, and the text says so.
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from typing import Optional

#: The most of the machine's memory an extraction may take (owner decision 2026-12-22).
MEMORY_SHARE = 0.75
#: What a budget keeps for the main process (bytes; it peaked at about 0.9 GiB on a 30 mm synthetic line in
#: dense copper whose windows grew twice, and takes more on a longer one).
MAIN_PROCESS_BYTES = 2 * 2 ** 30
#: The ``vm_stat`` counts that are available memory (module docstring).
_VM_STAT_PAGES = ("free", "speculative", "inactive")
_GB = 2 ** 30


@dataclass(frozen=True)
class MemoryBudget:
    """An extraction's memory: ``total_bytes`` (None: neither the machine's memory nor what is available can
    be read, so nothing is limited), the machine's memory, what is available now, and which of them set it
    (``limited_by``: "share", "available", "stand-in", or "" without a budget)."""
    total_bytes: Optional[int]
    machine_bytes: Optional[int]
    available_bytes: Optional[int]
    limited_by: str

    @property
    def solves_bytes(self) -> Optional[int]:
        """What is left for the solves, all workers together (None: no limit)."""
        return None if self.total_bytes is None else max(self.total_bytes - MAIN_PROCESS_BYTES, 0)

    @property
    def text(self) -> str:
        if self.total_bytes is None:
            return "no memory budget: this machine's memory could not be read"
        share = "" if self.machine_bytes is None else (
            f"{MEMORY_SHARE:.0%} of this machine's {self.machine_bytes / _GB:.3g} GB")
        why = {"share": share,
               "available": "what is available now" + (f", less than {share}" if share else ""),
               "stand-in": "half of this machine's memory: what is available could not be read"}
        return (f"memory budget {self.total_bytes / _GB:.3g} GB ({why[self.limited_by]}), "
                f"{MAIN_PROCESS_BYTES / _GB:.3g} GB of it for the main process")


def _vm_stat_bytes(text: str) -> Optional[int]:
    """The available memory in ``vm_stat``'s output, None when a count or the page size is missing."""
    page = re.search(r"page size of (\d+) bytes", text)
    pages = [re.search(rf"^Pages {name}:\s+(\d+)\.", text, re.M) for name in _VM_STAT_PAGES]
    if page is None or any(m is None for m in pages):
        return None
    return int(page.group(1)) * sum(int(m.group(1)) for m in pages if m is not None)


def available_memory() -> Optional[int]:
    """The memory available now (bytes; module docstring), None where it cannot be read."""
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["/usr/bin/vm_stat"], capture_output=True, text=True, timeout=5, check=True)
        except (OSError, subprocess.SubprocessError):
            return None
        return _vm_stat_bytes(out.stdout)
    from kipi.core.memory import free_memory
    return free_memory()


def machine_memory() -> Optional[int]:
    """The machine's memory (bytes), None where it cannot be read."""
    from coppernicus.engine.ac import total_memory_bytes
    return total_memory_bytes()


def memory_budget() -> MemoryBudget:
    """The memory an extraction may take now (module docstring)."""
    machine, available = machine_memory(), available_memory()
    if not machine:
        return MemoryBudget(available, None, available, "" if available is None else "available")
    share = int(MEMORY_SHARE * machine)
    if available is None:
        return MemoryBudget(machine // 2, machine, None, "stand-in")
    if available < share:
        return MemoryBudget(available, machine, available, "available")
    return MemoryBudget(share, machine, available, "share")
