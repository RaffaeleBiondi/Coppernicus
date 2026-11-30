"""The packaged app solves in one process, whatever its executable is named: KiPI's pools start
workers by running the program again, and a frozen worker would lack the mesher set-up the pools
need. ``frozen_main.one_process_only()`` sets KiPI's serial switch when ``sys.frozen`` is set."""

import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _frozen_main():
    spec = importlib.util.spec_from_file_location("frozen_main", ROOT / "packaging" / "frozen_main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def pythonlike(monkeypatch):
    """An executable KiPI's can_spawn() accepts (named like a Python), four workers free, no switch."""
    import kipi.core.workers as W
    monkeypatch.setattr(sys, "executable", "/opt/somewhere/python3")
    monkeypatch.setattr(W, "spare", lambda: 4)
    monkeypatch.setenv("KIPI_SERIAL", "x")       # so that monkeypatch undoes what the code sets
    monkeypatch.delenv("KIPI_SERIAL")
    assert W.can_spawn()
    return W


def test_unfrozen_pools_still_start(monkeypatch, pythonlike):
    monkeypatch.delattr(sys, "frozen", raising=False)
    _frozen_main().one_process_only()
    assert "KIPI_SERIAL" not in os.environ
    assert pythonlike.workers(8) == 4


def test_frozen_runs_in_one_process_even_named_python(monkeypatch, pythonlike):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    _frozen_main().one_process_only()
    assert pythonlike.workers(8) == 0


def test_frozen_overrides_a_user_setting(monkeypatch, pythonlike):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("KIPI_SERIAL", "0")
    _frozen_main().one_process_only()
    assert pythonlike.workers(8) == 0


def test_the_serial_mesher_install_restores_the_frozen_setting(monkeypatch, pythonlike):
    """registry saves KIPI_SERIAL and puts it back: with the frozen app's "1" it stays "1"."""
    from coppernicus.engine import meshing
    names = meshing.available()
    if not names:
        pytest.skip("no mesher available here")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    _frozen_main().one_process_only()
    try:
        meshing.install(names[0], stats=[])          # a stats list keeps the pools serial
        assert os.environ["KIPI_SERIAL"] == "1"
    finally:
        meshing.uninstall()
    assert os.environ["KIPI_SERIAL"] == "1"
    assert pythonlike.workers(8) == 0
