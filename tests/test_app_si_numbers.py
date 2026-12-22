"""App == CLI (0.6.x Task 2.5, E4 M5): the SI pages show the numbers of the command line. For each example
and level the CLI (``si extract --json`` and ``si solve --json``, as subprocesses) and the app's controller
(an offscreen window, the same project file, the same level) make their documents; they must be equal after
the file paths, the timings and the cache counters are taken out. The extraction cache is shared between
the two and by all the cases (it is keyed by the inputs, so a hit returns what a miss would have computed).
Synthetic examples; settings, cache and IBIS library in temp folders."""

import json
import os
import textwrap

import pytest
from cli_run import run_py

pytest.importorskip("PySide6")

ROOT = os.path.join(os.path.dirname(__file__), "..")
EXAMPLES = os.path.join(ROOT, "examples", "si")
IBS = os.path.join(EXAMPLES, "synthetic_io33.ibs")
FLAGS = {"super_quick": ["--super-quick"], "quick": ["--quick"], "full": [], "target": ["--target", "5"]}

# The app side: the window opens the project, Extract lines, then Solve SI, offscreen; both documents of
# every channel go to a JSON file.
APP = '''
import json, sys, time
from PySide6 import QtWidgets
from coppernicus.app.main_window import MainWindow

path, level, out = sys.argv[1:4]
app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
window = MainWindow()
window.dirty = False
assert window.open_project(path)
window.si.set_level(level)


def wait_idle(timeout=1500.0):
    end = time.monotonic() + timeout
    app.processEvents()
    while window.si.busy() or window.si_channel.running():
        app.processEvents()
        time.sleep(0.02)
        assert time.monotonic() < end, "the SI run did not end"
    app.processEvents()


got = {"extract": {}, "solve": {}, "failed": []}
window.si.failed.connect(lambda job, err: got["failed"].append([job, str(err)]))
window.extract_lines()
wait_idle()
for name in window.si.channels():
    got["extract"][name] = window.si.result(name).extract_doc
window.solve_si()
wait_idle()
for name in window.si.channels():
    got["solve"][name] = window.si.result(name).solve_doc
    got.setdefault("solve_extraction", {})[name] = window.si.result(name).extract_doc
json.dump(got, open(out, "w"), default=str)
window.close()
'''

# Keys that are about the run, not the numbers: where the files went, how long it took, what the cache did.
DROP_KEYS = {"out_dir", "files", "file", "path", "summary_file", "project", "board", "elapsed_s", "time_s",
             "seconds", "timings", "timing_s", "cache", "cache_hits", "cached", "cache_dir", "counts",
             "from_cache", "waveform_csv", "waveform_png", "z0_png", "estimate", "progress"}


def normal(x, tmp):
    """``x`` without the run's file paths, timings and cache counters."""
    if isinstance(x, dict):
        return {k: normal(v, tmp) for k, v in x.items()
                if k not in DROP_KEYS and not k.endswith("_file")}
    if isinstance(x, list):
        return [normal(v, tmp) for v in x]
    if isinstance(x, str):
        return x.replace(str(tmp), "<tmp>")
    return x


def differences(a, b, at="") -> list:
    """Where two documents differ, as "path: a != b" (the first few of each)."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = [f"{at}.{k}: only on one side" for k in set(a) ^ set(b)]
        for k in a.keys() & b.keys():
            out += differences(a[k], b[k], f"{at}.{k}")
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in differences(x, y, f"{at}[{i}]")]
    return [] if a == b else [f"{at}: {str(a)[:80]} != {str(b)[:80]}"]


@pytest.fixture(scope="module")
def cache_dir(tmp_path_factory):
    """One extraction cache for the module: the examples are one board, so its cuts are solved once."""
    return tmp_path_factory.mktemp("si-cache")


@pytest.fixture(autouse=True)
def _isolated(cache_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("COPPERNICUS_SETTINGS_DIR", str(tmp_path / "settings"))
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path / "ibis"))


def _cli(verb, project, level, out):
    run = run_py(["-m", "coppernicus", "si", verb, project, "--json",
                          "--out", str(out), *FLAGS[level]], timeout=1800)
    assert run.returncode in (0, 1, 3), run.stderr[-2000:]    # 1: a limit failed, 3: an item not judged
    return json.loads(run.stdout)


def _channels(doc):
    return {c["name"] if "name" in c else c["channel"]: c for c in doc["channels"]}


CASES = [
    ("si-relaxed", "super_quick"), ("si-relaxed", "quick"),
    ("si-tight", "super_quick"), ("si-tight", "quick"),
    ("si-line", "super_quick"), ("si-line", "quick"), ("si-line", "full"),
    ("si-ibis", "super_quick"), ("si-ibis", "quick"),
    # the accuracy target (0.6.x Task 3.2): the app's "Target 5 %" level is the CLI's --target 5
    ("si-relaxed", "target"), ("si-tight", "target"), ("si-ibis", "target"),
]


@pytest.mark.parametrize("project,level", CASES)
def test_app_numbers_equal_the_cli(project, level, tmp_path):
    if project == "si-ibis":
        from coppernicus.service import ibis
        ibis.import_ibis(IBS)                       # the temporary library (the fixture's)
    path = os.path.join(EXAMPLES, f"{project}.coppernicus.yml")
    cli_extract = _channels(_cli("extract", path, level, tmp_path / "cli-extract"))
    cli_solve = _channels(_cli("solve", path, level, tmp_path / "cli-solve"))
    result = tmp_path / "app.json"
    run = run_py(["-c", textwrap.dedent(APP), path, level, str(result)],
                         env=dict(os.environ, QT_QPA_PLATFORM="offscreen"), timeout=1800)
    assert run.returncode == 0, run.stdout + run.stderr
    app = json.loads(result.read_text())
    assert app["failed"] == [], app["failed"]
    assert set(app["extract"]) == set(cli_extract) == set(app["solve"]) == set(cli_solve)
    for name in cli_extract:
        pairs = (("extract", app["extract"][name], cli_extract[name]),
                 ("solve", app["solve"][name], cli_solve[name]),
                 # the extraction a solve made is the CLI solve's (the Channel page after Solve SI)
                 ("solve extraction", app["solve_extraction"][name], cli_solve[name].get("extraction")))
        for what, mine, theirs in pairs:
            diff = differences(normal(mine, tmp_path), normal(theirs, tmp_path))
            assert not diff, f"{what} {name}: " + "; ".join(sorted(diff)[:12])
