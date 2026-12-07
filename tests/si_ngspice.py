"""ngspice runner for the SI oracle tests (task 0.5; spec D1, D13): a developer/CI tool, never
imported by the application.

``ngspice -b -n -r <raw> <netlist>`` in a fresh temporary directory, with a timeout: ``-b`` batch
mode (the netlist's ``.tran`` runs and every vector goes to the raw file), ``-n`` skips the user's
``.spiceinit`` (home and current folder), ``-r`` the raw file, written in ASCII
(``SPICE_ASCIIRAWFILE=1``, ngspice User's Manual, environment variables; the section name is
UNVERIFIED, the effect is measured: ngspice 47 writes an ASCII raw file with it). ``-n`` does NOT stop
the system ``spinit``, the init script of ngspice's scripts folder, which a variable such as
``SPICE_SCRIPTS`` can point elsewhere (measured with ngspice 47, M1 review C: a ``spinit`` in the folder
SPICE_SCRIPTS names runs with ``-n``; a spinit can hold ``shell``). So ngspice gets only an allowlist
of the environment (:func:`ngspice_env`): PATH, HOME, the temporary folders, LANG and LC_*, SYSTEMROOT
on Windows, and SPICE_ASCIIRAWFILE; never SPICE_SCRIPTS, SPICE_LIB_DIR or any other SPICE_* or
NGSPICE_* variable. The installed system spinit still runs (it is the installation's own). The
netlist comes from :mod:`coppernicus.engine.si.spice_export`, which never writes ``.control`` or
shell-capable lines; it is checked again here before it runs. The ASCII raw reader follows the format
ngspice writes (header lines, ``Variables:``, ``Values:`` with one point per block: index, then one
value per line).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest

from coppernicus.engine.si.spice_export import SpiceNetlist, netlist_problems

NGSPICE = shutil.which("ngspice")
needs_ngspice = pytest.mark.skipif(NGSPICE is None,
                                   reason="ngspice is not installed (dev/CI oracle, spec D13)")
TIMEOUT_S = 300
#: The environment variables ngspice gets (module docstring); SYSTEMROOT on Windows only.
ENV_KEEP = ("PATH", "HOME", "TMPDIR", "TMP", "TEMP", "LANG")
ENV_KEEP_PREFIXES = ("LC_",)
ENV_KEEP_WINDOWS = ("SYSTEMROOT",)


def ngspice_env(environ=None, *, windows: bool = os.name == "nt", extra=None) -> dict:
    """The allowlisted part of ``environ`` (default ``os.environ``) for an ngspice subprocess, plus
    ``extra`` (default: ``SPICE_ASCIIRAWFILE=1``, the runner's ASCII raw file)."""
    environ = os.environ if environ is None else environ
    keep = ENV_KEEP + (ENV_KEEP_WINDOWS if windows else ())
    out = {k: v for k, v in environ.items() if k in keep or k.startswith(ENV_KEEP_PREFIXES)}
    out.update({"SPICE_ASCIIRAWFILE": "1"} if extra is None else extra)
    return out


def ngspice_version() -> str:
    """The first ``ngspice-NN`` line of ``ngspice --version`` (e.g. "ngspice-47")."""
    out = subprocess.run([NGSPICE, "--version"], capture_output=True, text=True, timeout=60,
                         env=ngspice_env()).stdout
    found = re.search(r"ngspice-[0-9A-Za-z.+\-]+", out)
    return found.group(0) if found else out.strip().splitlines()[0]


@dataclass(frozen=True)
class RawRun:
    """A transient read from an ASCII raw file: ``times_s`` and every vector by its ngspice name
    (lower case, e.g. ``v(n1_a)``, ``i(v1_vs)``); ``log`` is ngspice's stdout and stderr."""

    times_s: np.ndarray
    vectors: dict
    log: str

    def node_v(self, netlist: SpiceNetlist, node: str) -> np.ndarray:
        """The voltage of IR node ``node`` (V)."""
        return self.vectors[f"v({netlist.node_names[node]})"]


def read_ascii_raw(path: Path) -> tuple:
    """(variable names, values array points x variables) of an ASCII raw file with one real plot."""
    text = path.read_text(encoding="ascii", errors="strict")
    head, _, values = text.partition("Values:\n")
    if not values:
        raise ValueError("no 'Values:' section (not an ASCII raw file)")
    if "Flags: real" not in head:
        raise ValueError("only real (transient) raw files are read")
    n_vars = int(re.search(r"No\. Variables:\s*(\d+)", head).group(1))
    n_points = int(re.search(r"No\. Points:\s*(\d+)", head).group(1))
    names = []
    for line in head.split("Variables:\n", 1)[1].splitlines()[:n_vars]:
        _, name, _ = line.split()
        names.append(name.lower())
    tokens = values.split()
    data = np.array(tokens, dtype=float).reshape(n_points, n_vars + 1)
    if not np.array_equal(data[:, 0], np.arange(n_points)):
        raise ValueError("raw file points out of order")
    return names, data[:, 1:]


def run_ngspice(netlist: SpiceNetlist, timeout_s: float = TIMEOUT_S) -> RawRun:
    """Run ``netlist`` in ngspice (module docstring) and read its transient."""
    problems = netlist_problems(netlist.text)
    if problems:
        raise ValueError(f"refusing to run an unsafe netlist: {problems[:3]}")
    with tempfile.TemporaryDirectory(prefix="coppernicus-ngspice-") as tmp:
        folder = Path(tmp)
        (folder / "circuit.cir").write_text(netlist.text, encoding="ascii")
        env = ngspice_env()
        proc = subprocess.run([NGSPICE, "-b", "-n", "-r", "out.raw", "circuit.cir"], cwd=folder, env=env,
                              capture_output=True, text=True, timeout=timeout_s)
        log = proc.stdout + proc.stderr
        raw = folder / "out.raw"
        if proc.returncode != 0 or not raw.exists():
            raise RuntimeError(f"ngspice failed (exit {proc.returncode}):\n{log[-3000:]}")
        names, data = read_ascii_raw(raw)
    vectors = {n: data[:, j] for j, n in enumerate(names)}
    return RawRun(vectors["time"], vectors, log)
