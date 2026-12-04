"""The CI workflows say what the owner decided: Windows is a required platform; and which coppermesh
each job tests (this repository's tools/mesher_rs, or PyPI's wheel)."""

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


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
    a sync after that (the wheel would come back silently: both are coppermesh 0.1.0). The job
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
    with -s; the full-suite step there leaves it out, and the macOS and Windows legs run the full suite."""
    steps = yaml.safe_load((WORKFLOWS / "tests.yml").read_text(encoding="utf-8"))["jobs"]["test"]["steps"]
    runs = [(s.get("if", ""), str(s.get("run", ""))) for s in steps if "pytest" in str(s.get("run", ""))]
    linux = [r for cond, r in runs if cond == "runner.os == 'Linux'"]
    others = [r for cond, r in runs if cond == "runner.os != 'Linux'"]
    assert others == ["uv run --no-sync pytest -q"]
    assert sorted(linux) == sorted(["uv run --no-sync pytest -q --ignore=tests/test_si_export.py",
                                    "uv run --no-sync pytest -q -s tests/test_si_export.py"])
    assert all(cond for cond, _ in runs)                                  # no step runs on every leg
