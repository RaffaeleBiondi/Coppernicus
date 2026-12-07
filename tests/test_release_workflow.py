"""The release workflow builds the packaged apps as artifacts; only its tag-only publish job writes."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"


def test_release_builds_both_apps_as_artifacts():
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = doc[True] if True in doc else doc["on"]          # YAML 1.1 reads "on" as True
    assert triggers["push"]["tags"] == ["v*"] and "workflow_dispatch" in triggers
    assert doc["permissions"] == {"contents": "read"}           # the build jobs cannot create a release
    jobs = doc["jobs"]
    assert {jobs["macos"]["runs-on"], jobs["windows"]["runs-on"]} == {"macos-latest", "windows-latest"}
    for job in (jobs["macos"], jobs["windows"]):
        steps = job["steps"]
        runs = " ".join(str(s.get("run", "")) for s in steps)
        assert "build_macos.sh" in runs or "build_windows.ps1" in runs
        assert "coppernicus-site-packages" in str(steps)          # a first start is exercised
        uses = [s.get("uses", "") for s in steps]
        assert any(u.startswith("actions/upload-artifact@") for u in uses)
        assert not any("release" in u for u in uses) and "gh release" not in runs


def test_the_frozen_app_runs_every_solve_with_its_html_page():
    """Besides solve --tree: ac, noise, tolerance and solve --thermal run frozen on both
    systems, each with --html on the runner's copy of an example, its exit code checked
    (the thermal demo fails on purpose)."""
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    for job in (doc["jobs"]["macos"], doc["jobs"]["windows"]):
        runs = [str(s.get("run", "")) for s in job["steps"]]
        for word, example, code in ((" ac ", "pdn-relaxed", 0), (" noise ", "noise", 0),
                                    (" tolerance ", "tolerance", 0), (" --thermal ", "demo-thermal", 1)):
            [run] = [r for r in runs if word in r]
            assert f"{example}.coppernicus.yml" in run and "RUNNER_TEMP" in run and "--html" in run
            assert f"(expected {code})" in run and "smoke" in run


# The SI smoke (Task 6.2): (command, example, expected exit code, its --out folder under smoke/,
# files it must write). si-tight fails on purpose (Z0 and delay limits it cannot meet).
SI_RUNS = (
    ("si extract", "si-relaxed", 0, "si-extract-relaxed", ("_si_summary.json", "_si.csv", "_si_z0.png")),
    ("si extract", "si-tight", 1, "si-extract-tight", ("_si_summary.json", "_si.csv", "_si_z0.png")),
    ("si solve", "si-relaxed", 0, "si-relaxed",
     ("_si_solve.json", "_si_report.html", "_si_waves.csv", "_si_waves.png", "_si_z0.png")),
    ("si solve", "si-tight", 1, "si-tight",
     ("_si_solve.json", "_si_report.html", "_si_waves.csv", "_si_waves.png", "_si_z0.png")),
    ("si solve", "si-ibis", 0, "si-ibis",
     ("_si_solve.json", "_si_report.html", "_si_waves.csv", "_si_waves.png", "_si_z0.png")),
)
IBIS_LIBRARY = "COPPERNICUS_IBIS_LIBRARY"


def _si_step(steps, command, example):
    [step] = [s for s in steps if f" {command} " in str(s.get("run", ""))
              and f"/si/{example}.coppernicus.yml" in str(s.get("run", "")).replace("\\", "/")]
    return step


def test_the_frozen_app_runs_the_si_example_with_its_exit_codes():
    """si extract and si solve run frozen on both systems on the runner's copy of examples/si,
    each in its own step with its own --out under smoke/ (a run's files are its own), its exit
    code checked (si-tight fails on purpose), its files checked, solve with its HTML page. Each
    step has a timeout-minutes: about 3 x the time measured locally from a source install (one
    process, as the packaged app extracts; cold cache: seconds), with the 10-minute floor of
    the other smoke steps; the release dry run (Task 6.6) revisits them."""
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    for job in (doc["jobs"]["macos"], doc["jobs"]["windows"]):
        steps = job["steps"]
        for command, example, code, out, files in SI_RUNS:
            step = _si_step(steps, command, example)
            run = str(step["run"]).replace("\\", "/")
            assert "RUNNER_TEMP" in run and f"/examples/si/{example}.coppernicus.yml" in run
            assert f"smoke/{out}" in run and f"(expected {code})" in run
            assert all(suffix in run for suffix in files), (example, command)
            assert ("--html" in run) is (command == "si solve")
            assert isinstance(step.get("timeout-minutes"), int) and step["timeout-minutes"] >= 10
            assert step["env"]["COPPERNICUS_SITE_PACKAGES"].startswith("${{ runner.temp }}")
            if code == 1 and job is doc["jobs"]["windows"]:           # the exit 1 is checked, not thrown
                assert "$PSNativeCommandUseErrorActionPreference = $false" in step["run"]


def test_the_si_ibis_example_is_solved_after_importing_into_a_runner_temporary_library():
    """si-ibis needs its synthetic IBIS file in the library: the import (the .ibs; the .pkg its
    [Package Model] names comes with it) runs first, into a library under the runner's temporary
    folder (COPPERNICUS_IBIS_LIBRARY, set on every SI step), never the Documents folder: the
    last SI step checks that the default library (Documents/Coppernicus/IBIS) did not appear."""
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    for job in (doc["jobs"]["macos"], doc["jobs"]["windows"]):
        steps = job["steps"]
        [imp] = [s for s in steps if " si ibis import " in str(s.get("run", ""))]
        run = str(imp["run"]).replace("\\", "/")
        assert "RUNNER_TEMP" in run and "/examples/si/synthetic_io33.ibs" in run and "(expected 0)" in run
        assert IBIS_LIBRARY in run and "synthetic_io33.ibs" in run and "synthetic_io33.pkg" in run
        assert isinstance(imp.get("timeout-minutes"), int) and imp["timeout-minutes"] >= 10
        solve = _si_step(steps, "si solve", "si-ibis")
        assert steps.index(imp) < steps.index(solve)
        library = imp["env"][IBIS_LIBRARY]
        assert library.startswith("${{ runner.temp }}") and "Documents" not in library
        si_steps = [imp, *(_si_step(steps, c, e) for c, e, *_ in SI_RUNS)]
        assert all(s["env"][IBIS_LIBRARY] == library for s in si_steps)
        # the default library (Documents/Coppernicus/IBIS) must not exist after the IBIS solve
        if job is doc["jobs"]["macos"]:
            assert 'test ! -e "$HOME/Documents/Coppernicus/IBIS"' in solve["run"]
        else:
            assert '[Environment]::GetFolderPath("MyDocuments")' in solve["run"]
            assert '(Join-Path $documents "Coppernicus\\IBIS")' in solve["run"]
        assert not any("Documents" in str(s["run"]) for s in si_steps if s is not solve)
        # the SI steps come after the other smoke steps, before the upload
        uses = [str(s.get("uses", "")) for s in steps]
        upload = next(i for i, u in enumerate(uses) if u.startswith("actions/upload-artifact@"))
        thermal = next(i for i, s in enumerate(steps) if " --thermal " in str(s.get("run", "")))
        assert all(thermal < steps.index(s) < upload for s in si_steps)


def test_the_bundles_hold_the_si_example_and_its_synthetic_ibis_files():
    """The smoke solves the checkout's copy of the examples; the packaged app holds the same
    files: the spec bundles every file one folder deep under examples/ (examples/*/*), the disk
    image's Examples folder and the Windows folder copy examples/ whole. examples/si stays flat
    so the spec's glob takes the SI projects, the board and the synthetic .ibs/.pkg."""
    spec = (ROOT / "packaging" / "coppernicus.spec").read_text(encoding="utf-8")
    assert '(ROOT / "examples").glob("*/*")' in spec and "*EXAMPLES," in spec
    for name in ("si.kicad_pcb", "synthetic_io33.ibs", "synthetic_io33.pkg", "si-relaxed.coppernicus.yml",
                 "si-tight.coppernicus.yml", "si-ibis.coppernicus.yml"):
        assert (ROOT / "examples" / "si" / name).is_file(), name
    assert 'for d in examples/*/; do' in (ROOT / "packaging" / "build_macos.sh").read_text(encoding="utf-8")
    windows = (ROOT / "packaging" / "build_windows.ps1").read_text(encoding="utf-8")
    assert "Copy-Item -Recurse examples dist\\Coppernicus\\examples" in windows


def test_the_frozen_app_reads_kipis_easyeda_pro_sample():
    """EasyEDA Pro (experimental from 0.5.3): the frozen app lists the nets of KiPI's sample
    (tests/boards/kipi_features.epro2) on both systems, its experimental note first."""
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert (ROOT / "tests" / "boards" / "kipi_features.epro2").is_file()
    for job in (doc["jobs"]["macos"], doc["jobs"]["windows"]):
        runs = [str(s.get("run", "")) for s in job["steps"]]
        [run] = [r for r in runs if "kipi_features.epro2" in r]
        assert " nets " in run and "--json" in run and "GND" in run and "VOUT" in run
        assert "projects are experimental" in run
    names = [s.get("name", "") for s in doc["jobs"]["macos"]["steps"]]
    assert names.index(next(n for n in names if "EasyEDA Pro" in n)) < len(names) - 1   # before the upload


def test_the_build_scripts_keep_triangle_out():
    for script in ("build_macos.sh", "build_windows.ps1"):
        text = (ROOT / "packaging" / script).read_text(encoding="utf-8")
        assert "--no-install-package triangle" in text and "check_bundle.py" in text
    spec = (ROOT / "packaging" / "coppernicus.spec").read_text(encoding="utf-8")
    assert '"triangle",' in spec                                # in PyInstaller's excludes


def test_the_build_scripts_bundle_coppermesh_and_check_it():
    """The rust mesher is in the packaged app, built from this checkout's tools/mesher_rs: the
    build environment is synced without PyPI's coppermesh, the source build goes in and
    check_source.py proves it, the spec stops without its extension, check_bundle.py and the
    FMA check run on the bundle."""
    for script in ("build_macos.sh", "build_windows.ps1"):
        text = (ROOT / "packaging" / script).read_text(encoding="utf-8")
        sync = text.index("--no-install-package coppermesh")
        build = text.index("./tools/mesher_rs")
        source = text.index("check_source.py", build)
        assert "uv sync --frozen --no-dev " in text[text.rindex("\n", 0, sync):sync]
        assert "uv pip install --python " in text[text.rindex("\n", 0, build):build]
        assert sync < build < source < text.index("PyInstaller", source)
        assert "--group" not in text and "check_fma.py" in text
    spec = (ROOT / "packaging" / "coppernicus.spec").read_text(encoding="utf-8")
    assert '"coppermesh"' in spec and "coppermesh's extension is not in the bundle" in spec
    check = (ROOT / "packaging" / "check_bundle.py").read_text(encoding="utf-8")
    assert 'RUST = "coppermesh"' in check and "python3.dll" in check


def test_both_release_jobs_install_rust_before_the_build():
    """coppermesh is built from source in the build scripts: each job installs a stable Rust
    toolchain (MSVC on Windows) with llvm-tools, for check_fma.py, before running its script."""
    jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
    for job, toolchain in (("macos", "stable"), ("windows", "stable-x86_64-pc-windows-msvc")):
        runs = [str(s.get("run", "")) for s in jobs[job]["steps"]]
        rust = next(i for i, r in enumerate(runs) if "rustup toolchain install" in r)
        build = next(i for i, r in enumerate(runs) if "build_macos.sh" in r or "build_windows.ps1" in r)
        assert rust < build
        assert f"rustup toolchain install {toolchain} " in runs[rust] and "llvm-tools" in runs[rust]
        assert f"rustup default {toolchain}" in runs[rust]


def test_the_first_start_step_reads_the_summary_file_the_cli_writes():
    """solve --tree names its summary from the project file's stem (dots kept), in results/
    next to the project; the mesher check of the first-start step must read exactly that."""
    from coppernicus.maps import safe_file_name
    name = f"{safe_file_name('power_chain.coppernicus')}_tree_summary.json"
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    for job in (doc["jobs"]["macos"], doc["jobs"]["windows"]):
        [run] = [str(s.get("run", "")) for s in job["steps"]
                 if str(s.get("name", "")).startswith("First start")]
        assert f"power_chain/results/{name}" in run.replace("\\", "/")


def _starts_with(text, prefix):
    return text.startswith(prefix)


def _evaluate(condition, event_name, ref):
    """A job's ``if:`` for one run (==, &&, startsWith only), as in test_wheels_workflow.py."""
    expr = condition.replace("&&", " and ").replace("startsWith(", "_starts_with(")
    for name, value in (("github.event_name", event_name), ("github.ref", ref)):
        expr = expr.replace(name, repr(value))
    leftover = re.sub(r"'[^']*'|\band\b|_starts_with|==|[(),\s]", "", expr)
    assert leftover == "", f"unexpected expression in {condition!r}: {leftover!r}"
    return eval(expr, {"_starts_with": _starts_with})


def test_a_tags_upload_is_never_cancelled_but_a_branch_dry_run_is():
    cancel = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["concurrency"]["cancel-in-progress"]
    assert cancel == "${{ !startsWith(github.ref, 'refs/tags/') }}"


def test_publish_attaches_the_apps_to_the_release_on_tags_only():
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    jobs = doc["jobs"]
    publish = jobs["publish"]
    assert set(publish["needs"]) == {"macos", "windows"}
    for event, ref, expected in (("push", "refs/tags/v0.5.1", True),
                                 ("workflow_dispatch", "refs/tags/v0.5.1", False),
                                 ("workflow_dispatch", "refs/heads/main", False),
                                 ("push", "refs/heads/main", False)):
        assert _evaluate(publish["if"], event, ref) is expected, (event, ref)
    assert publish["permissions"] == {"contents": "write"}
    # the only write permission in the file, and the workflow default stays read-only
    assert doc["permissions"] == {"contents": "read"}
    assert [name for name, job in jobs.items() if "permissions" in job] == ["publish"]
    steps = publish["steps"]
    # the checkout only reads files: the job's write token stays out of .git (gh uses GH_TOKEN)
    [checkout] = [s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@")]
    assert checkout["with"] == {"persist-credentials": False}
    git_words = ("git push", "git fetch", "git pull")
    assert not any(word in str(s.get("run", "")) for s in steps for word in git_words)
    downloads = [s for s in steps if str(s.get("uses", "")).startswith("actions/download-artifact@")]
    assert {s["with"]["name"] for s in downloads} == {"coppernicus-macos-arm64", "coppernicus-windows-x64"}
    runs = "\n".join(str(s.get("run", "")) for s in steps)
    # the tag must equal pyproject's version and name the two files
    assert "pyproject.toml" in runs and "github.ref_name" in str(steps)
    assert 'test "$TAG" = "v${version}"' in runs
    for name in ("Coppernicus-${version}-macos-arm64.dmg", "Coppernicus-${version}-windows-x64.zip"):
        assert name in runs and name.replace("${version}", "${VERSION}") in runs
    assert "shasum -a 256" in runs and "SHA256SUMS.txt" in runs
    # an existing release gets the files (re-runs replace them); a missing one is created
    assert "gh release view" in runs and "gh release upload" in runs and "--clobber" in runs
    assert "gh release create" in runs and "--prerelease" in runs
    assert "--json isDraft" in runs and "gh release edit" in runs and "--draft=false --prerelease" in runs
    assert "tools/changelog_section.py" in runs and "--notes-file" in runs
    assert "contents.txt" not in runs                           # the listings stay artifacts
    gh_steps = [s for s in steps if "gh release" in str(s.get("run", ""))]
    assert gh_steps and all(s["env"]["GH_TOKEN"] == "${{ github.token }}" for s in gh_steps)
    for name in ("macos", "windows"):                           # the build jobs publish nothing
        build = "\n".join(str(s.get("run", "")) + str(s.get("uses", "")) for s in jobs[name]["steps"])
        assert "gh release" not in build and "release" not in " ".join(
            str(s.get("uses", "")) for s in jobs[name]["steps"])
