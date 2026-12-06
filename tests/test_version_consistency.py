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


def test_the_kipi_seams_are_written_for_the_locked_kipi():
    """One constant gates the four KiPI seams (fast_trim, ground_terminal, superlu_order, the
    meshing registry): it names the KiPI uv.lock pins and the one installed, so a KiPI move
    that forgets it fails here, not at the first default solve (the rust mesher refuses to
    install on another KiPI)."""
    import kipi

    from coppernicus.engine import fast_trim, ground_terminal, kipi_version, superlu_order
    from coppernicus.engine.meshing import registry
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    [locked] = [p["version"] for p in lock["package"] if p["name"] == "kipi"]
    assert kipi_version.KIPI_VERSION == locked == kipi.__version__
    for module in (fast_trim, ground_terminal, superlu_order, registry):
        assert module.KIPI_VERSION is kipi_version.KIPI_VERSION, module.__name__
    assert None is fast_trim.seam_problem() is ground_terminal.seam_problem() is superlu_order.seam_problem()
    assert None is superlu_order._spd_seam_problem() is registry.seam_problem()
