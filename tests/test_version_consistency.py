"""The release couples four version sources: pyproject.toml (the tag check), the package's
__version__ (the build scripts' file names), uv.lock and the CHANGELOG section (the release notes)."""

import importlib.util
import tomllib
from pathlib import Path

import coppernicus

ROOT = Path(__file__).resolve().parents[1]


def _changelog_section():
    script = ROOT / "tools" / "changelog_section.py"
    spec = importlib.util.spec_from_file_location("changelog_section", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.section


def _version_sources():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    [locked] = [p["version"] for p in lock["package"] if p["name"] == "coppernicus"]
    return pyproject, coppernicus.__version__, locked


def test_pyproject_package_and_lock_name_one_version():
    pyproject, package, locked = _version_sources()
    assert pyproject == package == locked


def test_the_changelog_has_a_section_for_that_version():
    version = _version_sources()[0]
    body = _changelog_section()((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), version)
    assert body, f"CHANGELOG.md has no non-empty '## {version} (' section"
