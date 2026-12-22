"""tools/make_docs_screenshots.py: no process the run starts comes to the front. Each
``coppernicus`` command runs with matplotlib's file-only backend, and with a real display the
application in front is read while it runs: the run stops if the command or the run itself
came to the front. And ``--only`` runs the named scenarios alone."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "make_docs_screenshots.py"


def _tool():
    spec = importlib.util.spec_from_file_location("make_docs_screenshots", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_command_gets_the_file_backend_and_stops_the_run_if_it_comes_to_the_front(monkeypatch):
    tool = _tool()
    backend = [sys.executable, "-c", "import os; print(os.environ['MPLBACKEND'])"]
    code, out, _, read = tool.run_child(backend, 60)
    assert (code, out.strip(), read) == (0, "Agg", 0)          # not watched: no sample taken
    sleep = [sys.executable, "-c", "import time; time.sleep(1.2)"]
    monkeypatch.setattr(tool.gui_check(), "front_app", lambda: ("Safari", 1))
    code, _, _, read = tool.run_child(sleep, 60, watch_front=True)
    assert code == 0 and read >= 2                              # samples while it runs, and after
    monkeypatch.setattr(tool.gui_check(), "front_app", lambda: ("Python", os.getpid()))
    with pytest.raises(tool.Unfinished, match="came to the front"):
        tool.run_child(sleep, 60, watch_front=True)


def test_only_takes_the_names_of_the_analyses_images(capsys):
    tool = _tool()
    for argv in (["--set", "guide", "--only", "si-1-channel"], ["--set", "analyses", "--only", "nope"],
                 ["--set", "analyses", "--only", ","]):
        with pytest.raises(SystemExit) as stop:
            tool.main(argv)
        assert stop.value.code == 2
    assert "--only" in capsys.readouterr().err


def test_only_runs_the_named_scenarios(tmp_path):
    out = tmp_path / "shots"
    run = subprocess.run([sys.executable, str(TOOL), "--set", "analyses", "--only", "si-2-waveforms",
                          "--offscreen", "--out", str(out)],
                         capture_output=True, text=True, timeout=600)
    assert run.returncode == 0, run.stderr[-2000:]
    assert [p.name for p in out.iterdir()] == ["si-2-waveforms.png"]
