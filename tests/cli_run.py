"""Run a Python child (the CLI, ``-c`` code) with UTF-8 pipes on every platform: Windows decodes a
text-mode pipe with the ANSI code page otherwise."""
import os
import subprocess
import sys


def run_py(args, env=None, **kw):
    """subprocess.run([python, *args]) capturing stdout and stderr as strict UTF-8 text."""
    e = dict(os.environ if env is None else env, PYTHONIOENCODING="utf-8")
    kw.setdefault("capture_output", True)
    return subprocess.run([sys.executable, *args], env=e, text=True, encoding="utf-8", errors="strict", **kw)
