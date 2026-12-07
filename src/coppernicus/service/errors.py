"""Structured errors for the service layer: ``{code, message, hint}``.

The code is stable and machine-readable; the message says what went wrong; the hint says
what to do about it (the parts on a net, the pins of a part, the layers of a result...).
"""

from __future__ import annotations

from typing import Dict, Optional


class ServiceError(Exception):
    """An error the caller (a person, a script, an agent) can act on."""

    def __init__(self, code: str, message: str, hint: Optional[str] = None):
        super().__init__(message)
        self.code, self.message, self.hint = code, message, hint or ""

    def to_dict(self) -> Dict[str, str]:
        return {"code": self.code, "message": self.message, "hint": self.hint}

    def __str__(self) -> str:
        return self.message + (f" ({self.hint})" if self.hint else "")


# Codes. Keep them stable: scripts and agents branch on them.
FILE_NOT_FOUND = "file_not_found"
FILE_EXISTS = "file_exists"
BOARD_UNREADABLE = "board_unreadable"
BOARD_NOT_OPEN = "board_not_open"
INVALID_PROJECT = "invalid_project"
INVALID_INPUT = "invalid_input"
NET_NOT_FOUND = "net_not_found"
NO_PARTS_ON_NET = "no_parts_on_net"
PART_NOT_ON_NET = "part_not_on_net"
PIN_NOT_ON_NET = "pin_not_on_net"
MISSING_SOURCE = "missing_source"
MISSING_LOAD = "missing_load"
LAYER_NOT_FOUND = "layer_not_found"
RESULT_NOT_FOUND = "result_not_found"
RESULT_EVICTED = "result_evicted"
CUT_MISSES_COPPER = "cut_misses_copper"
INVALID_BOARD_FIELD = "invalid_board_field"
SOLVE_FAILED = "solve_failed"
MESHER_UNAVAILABLE = "mesher_unavailable"  # an unknown mesher, or one not installed here
SOLVE_TOO_LARGE = "solve_too_large"      # its estimate exceeds this machine's memory; confirm to run
CANCELLED = "cancelled"
# SI (0.6): a channel the extraction refuses before anything is solved (service/si.py)
SI_NOT_CONFIRMED = "si_not_confirmed"      # a reference net or series-part value not confirmed
SI_VALUE_CHANGED = "si_value_changed"      # a confirmed series part whose board Value changed since
SI_CHANNEL_INVALID = "si_channel_invalid"  # a pin, part, net or layer the channel cannot have
SI_CHANNEL_BLOCKED = "si_channel_blocked"  # the proposal's errors or ambiguities (copper, paths)
SI_IBIS_NOT_IN_LIBRARY = "si_ibis_not_in_library"  # an IBIS channel's model file is not in the library
SI_IBIS_INVALID = "si_ibis_invalid"        # an IBIS model, package or file that cannot be used as named
INTERNAL_ERROR = "internal_error"
