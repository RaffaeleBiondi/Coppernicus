"""tools/changelog_section.py prints one version's section of CHANGELOG.md (the release notes)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "changelog_section.py"

SAMPLE = """# Changelog

## Unreleased

### Added

- Not yet.

## 0.5.1 (2026-12-01)

### Fixed

- The patch.

## 0.5.10 (2026-12-02)

- Not the one.

## 0.5 (2026-11-01)

### Added

- The first.
"""


def run(version, text, tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(text, encoding="utf-8")
    return subprocess.run([sys.executable, str(SCRIPT), version, str(changelog)],
                          capture_output=True, text=True, encoding="utf-8")


def test_the_section_is_printed_without_its_heading(tmp_path):
    done = run("0.5.1", SAMPLE, tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout == "### Fixed\n\n- The patch.\n"


def test_a_version_is_not_matched_by_its_prefix_or_extension(tmp_path):
    assert run("0.5", SAMPLE, tmp_path).stdout == "### Added\n\n- The first.\n"
    assert "The patch" not in run("0.5", SAMPLE, tmp_path).stdout
    assert run("0.5.1", SAMPLE, tmp_path).stdout.count("Not the one") == 0


def test_the_last_section_runs_to_the_end_of_the_file(tmp_path):
    assert run("0.5", SAMPLE, tmp_path).stdout.endswith("- The first.\n")


def test_a_missing_section_fails_with_a_message(tmp_path):
    done = run("9.9.9", SAMPLE, tmp_path)
    assert done.returncode != 0 and done.stdout == ""
    assert "9.9.9" in done.stderr and "CHANGELOG" in done.stderr


def test_an_empty_section_fails(tmp_path):
    done = run("1.0.0", "## 1.0.0 (2027-01-01)\n\n## 0.9.0 (2026-01-01)\n- x\n", tmp_path)
    assert done.returncode != 0 and "empty" in done.stderr


def test_the_real_changelog_0_5_0_section():
    done = subprocess.run([sys.executable, str(SCRIPT), "0.5.0"], capture_output=True,
                          text=True, encoding="utf-8", cwd=ROOT)
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("### Added") and "## " not in done.stdout.replace("### ", "")
    assert "0.4.0" not in done.stdout.splitlines()[0]


def test_the_real_changelog_0_6_0_section():
    """The 0.6.0 notes (SI, Task 6.3) are one section the release workflow can read."""
    done = subprocess.run([sys.executable, str(SCRIPT), "0.6.0"], capture_output=True,
                          text=True, encoding="utf-8", cwd=ROOT)
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("### Added") and "## " not in done.stdout.replace("### ", "")
    assert "Signal integrity" in done.stdout and "0.5.2" not in done.stdout
