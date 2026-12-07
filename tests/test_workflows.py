"""The CI workflows say what the owner decided: Windows is a required platform; which coppermesh
each job tests (this repository's tools/mesher_rs, or PyPI's wheel); and the pytest job's shards
(tools/ci_shards.py) cover every test file exactly once."""

import os
from pathlib import Path

import conftest
import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
CS = conftest.ci_shards()           # tools/ci_shards.py, as the test session loads it


def test_windows_tests_are_required():
    jobs = yaml.safe_load((WORKFLOWS / "tests.yml").read_text(encoding="utf-8"))["jobs"]
    assert not any(job.get("continue-on-error") for job in jobs.values())
    assert not any("informative" in str(job.get("name", "")) for job in jobs.values())
    oses = [os for job in jobs.values() for os in job.get("strategy", {}).get("matrix", {}).get("os", [])]
    assert {"ubuntu-latest", "macos-latest", "windows-latest"} <= set(oses)
    # A hung job must not hold a required check for GitHub's 6 h default; the Windows runner
    # needs about 20 minutes for the whole suite, so 40 leaves room for it to grow.
    assert all(job.get("timeout-minutes") == 40 for job in jobs.values())


ACTION = Path(__file__).resolve().parents[1] / "action.yml"


def test_the_action_fails_on_a_limit_that_could_not_judge_unless_told_not_to():
    action = yaml.safe_load(ACTION.read_text(encoding="utf-8"))
    assert action["inputs"]["fail-on-not-judged"]["default"] == "true"
    verdict = next(s for s in action["runs"]["steps"] if s.get("name") == "Verdict")
    assert verdict["env"]["FAIL_ON_NOT_JUDGED"] == "${{ inputs.fail-on-not-judged }}"
    assert "3)" in verdict["run"] and "FAIL_ON_NOT_JUDGED" in verdict["run"]
    assert "3" in action["outputs"]["exit-code"]["description"]


def test_the_action_can_add_the_power_tree_to_the_summary():
    action = yaml.safe_load(ACTION.read_text(encoding="utf-8"))
    assert action["inputs"]["tree"]["default"] == "false"
    solve = next(s for s in action["runs"]["steps"] if s.get("id") == "solve")
    assert solve["env"]["COPPERNICUS_TREE"] == "${{ inputs.tree }}" and "--tree" in solve["run"]


def _runs(job):
    return [str(s.get("run", "")) for s in job["steps"]]


def test_the_pytest_jobs_test_this_repositorys_mesher_and_one_job_pypis_wheel():
    """uv.lock names PyPI's coppermesh. The pytest jobs (and the Triangle-free one) sync without
    it, build tools/mesher_rs into the environment, prove it with check_source.py, and never run
    a sync after that (the wheel would come back silently: both carry the same version). The job
    pypi-wheel installs as users do, uv forbidden to build coppermesh, and proves the wheel; the
    job no-rust leaves coppermesh out."""
    doc = yaml.safe_load((WORKFLOWS / "tests.yml").read_text(encoding="utf-8"))
    assert doc["env"]["COPPERNICUS_REQUIRE_RUST"] == "1"
    jobs = doc["jobs"]
    free = yaml.safe_load((WORKFLOWS / "triangle-free.yml").read_text(encoding="utf-8"))["jobs"]["test"]
    for job in (jobs["test"], free):
        runs = _runs(job)
        sync = next(i for i, r in enumerate(runs) if "uv sync" in r)
        build = next(i for i, r in enumerate(runs) if "uv pip install" in r and "./tools/mesher_rs" in r)
        assert "--no-install-package coppermesh" in runs[sync] and sync < build
        assert "tools/mesher_rs/check_source.py" in runs[build].split("./tools/mesher_rs", 1)[1]
        after = [line for r in runs[build:] for line in r.splitlines()]
        assert not any("uv sync" in line for line in after)
        assert all("--no-sync" in line for line in after if "uv run" in line)
    assert any("pytest" in r for r in _runs(jobs["test"]))
    wheel = jobs["pypi-wheel"]
    assert "COPPERNICUS_REQUIRE_RUST" not in wheel.get("env", {})          # the workflow's "1"
    runs = _runs(wheel)
    assert any("uv sync --frozen --no-build-package coppermesh" in r for r in runs)
    assert any("check_source.py --pypi" in r for r in runs)
    assert not any("./tools/mesher_rs" in r for r in runs)                  # no source build here
    no_rust = jobs["no-rust"]
    assert no_rust["env"]["COPPERNICUS_REQUIRE_RUST"] == ""
    assert any("uv sync --frozen --no-install-package coppermesh" in r for r in _runs(no_rust))


def test_the_si_oracle_must_run_on_ubuntu_and_logs_its_version():
    """The SI oracle's tests skip where ngspice is missing (tests/si_ngspice.py), so on ubuntu, where
    the job installs it, the step that installs it sets COPPERNICUS_REQUIRE_NGSPICE=1 for the later
    steps (a missing ngspice then fails tests/test_si_ngspice_oracle.py's guard, as
    COPPERNICUS_REQUIRE_RUST does for the rust mesher) and logs the package and program versions. Not
    at workflow level: the macOS and Windows legs have no ngspice."""
    doc = yaml.safe_load((WORKFLOWS / "tests.yml").read_text(encoding="utf-8"))
    assert "COPPERNICUS_REQUIRE_NGSPICE" not in doc["env"]
    steps = doc["jobs"]["test"]["steps"]
    k = next(i for i, s in enumerate(steps) if "apt-get install" in str(s.get("run", ""))
             and "ngspice" in str(s.get("run", "")))
    run = steps[k]["run"]
    assert steps[k]["if"] == "runner.os == 'Linux'"
    assert 'echo "COPPERNICUS_REQUIRE_NGSPICE=1" >> "$GITHUB_ENV"' in run
    assert "dpkg-query" in run and "ngspice --version" in run
    tests = next(i for i, s in enumerate(steps) if "pytest" in str(s.get("run", "")))
    assert k < tests


def test_the_si_export_file_runs_once_on_each_leg():
    """Review S M14: on ubuntu the SI export file (its ngspice gate included) runs once, in its own step
    with -s, in the shard that holds it (tools/ci_shards.py PINNED); the suite's step there leaves it
    out, and the macOS and Windows legs run their shard's files, the export file in the same shard."""
    steps = yaml.safe_load((WORKFLOWS / "tests.yml").read_text(encoding="utf-8"))["jobs"]["test"]["steps"]
    runs = {str(s.get("run", "")): s.get("if", "") for s in steps if "pytest" in str(s.get("run", ""))}
    pinned = CS.PINNED["tests/test_si_export.py"]
    assert runs == {"uv run --no-sync pytest -q": "runner.os != 'Linux'",
                    "uv run --no-sync pytest -q --ignore=tests/test_si_export.py": "runner.os == 'Linux'",
                    "uv run --no-sync pytest -q -s tests/test_si_export.py":
                        f"runner.os == 'Linux' && matrix.shard == {pinned}"}
    assert "tests/test_si_export.py" in CS.shard(pinned)


# ---------------------------------------------------------------------- the pytest shards

def _test_job():
    return yaml.safe_load((WORKFLOWS / "tests.yml").read_text(encoding="utf-8"))["jobs"]["test"]


def test_every_test_file_is_in_exactly_one_shard():
    """tools/ci_shards.py: the shards' union is every test_*.py under tests/, the subfolders' too (they
    once ran in every shard), each file once; a new file (not in the duration table) is assigned too,
    at the default weight, never left out, in a subfolder as well; the same files give the same shards
    (deterministic)."""
    root = Path(conftest.TESTS)
    files = CS.test_files()
    on_disk = sorted(p.relative_to(root.parent).as_posix() for p in root.rglob("test_*.py")
                     if "__pycache__" not in p.parts)
    assert files == on_disk and len(files) > 100
    assert any(f.startswith("tests/si_xcheck/") for f in files)
    split = CS.shards(files)
    assigned = [f for s in split for f in s]
    assert len(split) == CS.SHARD_COUNT and all(split)
    assert sorted(assigned) == files                                  # each once, none left out
    for new in ("tests/test_zz_a_file_written_later.py", "tests/zz_folder/test_zz_later.py"):
        grown = CS.shards(files + [new])
        assert sum(s.count(new) for s in grown) == 1 and CS.weight(new) == CS.DEFAULT_S
        assert sorted(f for s in grown for f in s) == sorted(files + [new])
    assert CS.shards(list(reversed(files))) == split
    for name, (seconds, source) in CS.SECONDS.items():                # GC4: each weight's source
        assert seconds >= CS.FLOOR_S and source in ("u", "m", "w"), name


def test_each_shard_is_estimated_well_inside_the_job_limit():
    """The shards balance the measured durations: each shard's estimated pytest time on the slowest leg
    (each file weighs the most of its three legs' times) is at most 25 minutes, leaving the 40-minute
    job room for its set-up (install, the maturin build: up to about 1.5 min in the run measured) and
    for the estimate's spread (a progress line's time is shared out over its tests, so a file's figure
    is rough)."""
    for k, names in enumerate(CS.shards(CS.test_files()), 1):
        assert sum(CS.weight(f) for f in names) <= 25 * 60, k


def test_the_workflow_runs_every_shard_of_every_leg():
    """The pytest job's matrix is every OS by every shard (1..SHARD_COUNT), the shard named in the job's
    name and handed to the test session as COPPERNICUS_TEST_SHARD="K/N"; ngspice is installed in every
    ubuntu shard (its oracle tests are in one of them); the checks that are not pytest run in shard 1."""
    job = _test_job()
    n = CS.SHARD_COUNT
    assert job["strategy"]["matrix"]["shard"] == list(range(1, n + 1))
    assert job["env"][CS.ENV] == f"${{{{ matrix.shard }}}}/{n}"
    assert "matrix.shard" in job["name"] and f"/{n})" in job["name"]
    by_name = {s.get("name", ""): s for s in job["steps"]}
    ngspice = next(s for s in job["steps"] if "apt-get install" in str(s.get("run", ""))
                   and "ngspice" in str(s.get("run", "")))
    assert "matrix.shard" not in ngspice.get("if", "")
    for name, step in by_name.items():
        if "cargo test" in str(step.get("run", "")) or "ruff check" in str(step.get("run", "")):
            assert "matrix.shard == 1" in step["if"], name


@pytest.mark.parametrize("k", range(1, CS.SHARD_COUNT + 1))
def test_the_session_collects_only_its_shard(k, monkeypatch):
    """tests/conftest.py: with COPPERNICUS_TEST_SHARD="K/N" a test file of another shard is ignored and
    one of this shard is left to pytest (None, never False: --ignore still applies to it), in tests/ and
    in its subfolders alike; a folder, a file that is not a test file (a subfolder's conftest.py or
    helper module), a file outside tests/, or a run without the variable, is never touched."""
    monkeypatch.setattr(conftest, "_SHARD_FILES", None)
    monkeypatch.setenv(CS.ENV, f"{k}/{CS.SHARD_COUNT}")
    root = Path(conftest.TESTS)
    kept = {f for f in CS.test_files() if conftest.pytest_ignore_collect(root.parent / f, None) is None}
    assert kept == set(CS.shard(k))
    ignored = {f for f in CS.test_files() if conftest.pytest_ignore_collect(root.parent / f, None)}
    assert ignored == set(CS.test_files()) - kept
    for other in (root / "data", root / "si_refs" / "ibis_truth.py", root / "si_xcheck",
                  root / "si_xcheck" / "xcheck_rows.py", root / "si_xcheck" / "conftest.py",
                  root.parent / "tools" / "test_not_a_test_file.py"):
        assert conftest.pytest_ignore_collect(other, None) is None, other
    monkeypatch.setattr(conftest, "_SHARD_FILES", None)
    monkeypatch.delenv(CS.ENV)
    assert all(conftest.pytest_ignore_collect(root.parent / f, None) is None for f in CS.test_files())
    assert os.environ.get(CS.ENV) is None
