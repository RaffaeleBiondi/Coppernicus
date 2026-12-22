"""One lock for every matplotlib drawing that depends on matplotlib's process-wide settings.

The app draws its plots in its theme's colours inside ``matplotlib.rc_context``, which changes those settings
for every thread, not only its own. The files written to disk are drawn with the plain (light) settings, and
some are written in a worker thread while the app may redraw. The app's ``theme.plotting()`` and every
function that writes a figure to a file hold this lock, so neither sees the other's settings.
"""

from __future__ import annotations

import functools
import threading

FIGURE_LOCK = threading.RLock()


def writes_figure(fn):
    """``fn`` draws a figure and writes it to a file: run it with :data:`FIGURE_LOCK` held."""
    @functools.wraps(fn)
    def locked(*args, **kwargs):
        with FIGURE_LOCK:
            return fn(*args, **kwargs)
    return locked
