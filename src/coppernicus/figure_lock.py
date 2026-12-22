"""One lock for every matplotlib drawing that depends on matplotlib's process-wide settings.

The app draws its plots in its theme's colours inside ``matplotlib.rc_context``, which changes those settings
for every thread, not only its own. The files written to disk are drawn with the plain (light) settings, and
some are written in a worker thread while the app may redraw. The app's ``theme.plotting()`` and every
function that writes a figure to a file hold this lock, so neither sees the other's settings.
"""

from __future__ import annotations

import functools
import threading
import time

FIGURE_LOCK = threading.RLock()
#: How long a worker thread leaves the lock free after a file.
YIELD_S = 0.001


def writes_figure(fn):
    """``fn`` draws a figure and writes it to a file: run it with :data:`FIGURE_LOCK` held. In a worker thread
    it then leaves the lock free for a moment: a worker that writes several files one after the other would
    otherwise take it again before the app's waiting window gets it, and hold the window until the last."""
    @functools.wraps(fn)
    def locked(*args, **kwargs):
        try:
            with FIGURE_LOCK:
                return fn(*args, **kwargs)
        finally:
            if threading.current_thread() is not threading.main_thread():
                time.sleep(YIELD_S)
    return locked
