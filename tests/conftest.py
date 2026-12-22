"""Set-up shared by every test."""

import functools
import importlib.util
import os
from pathlib import Path

import pytest

# The SI validation table's row fixture and the hook that gives it its test's outcome (Task 6.4,
# tests/si_validation.py): rows are written only when COPPERNICUS_SI_VALIDATION_OUT is set.
from si_validation import pytest_runtest_makereport, si_row  # noqa: F401

from coppernicus.triangle_standin import ensure_triangle_importable

# As the engine package does, before any test module imports KiPI (whose mesher imports triangle):
# without Triangle, the stand-in takes its place.
ensure_triangle_importable()

TESTS = Path(__file__).resolve().parent
_SHARD_FILES = None


def ci_shards():
    """tools/ci_shards.py (the CI's pytest shards), loaded by path: tools/ is not a package."""
    spec = importlib.util.spec_from_file_location("ci_shards", TESTS.parent / "tools" / "ci_shards.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pytest_ignore_collect(collection_path, config):
    """With COPPERNICUS_TEST_SHARD="K/N" (the CI's matrix), collect only shard K's test files
    (tools/ci_shards.py: every test_*.py under tests/, subfolders included, in exactly one shard).
    None, never False, for a file kept: pytest's own --ignore still applies to it. A folder, a file
    that is not a test file (a subfolder's conftest.py or helper module) and anything outside tests/
    are never touched, so a subfolder's fixtures load in every shard. Without the variable, every
    file."""
    global _SHARD_FILES
    value = os.environ.get("COPPERNICUS_TEST_SHARD")
    path = Path(collection_path)
    if not value or not (path.name.startswith("test_") and path.suffix == ".py"):
        return None
    try:
        name = path.resolve().relative_to(TESTS.parent).as_posix()
    except ValueError:                      # not in this repository
        return None
    if not name.startswith("tests/"):
        return None
    if _SHARD_FILES is None:
        cs = ci_shards()
        k, n = cs.parse(value)
        _SHARD_FILES = frozenset(cs.shards(cs.test_files(TESTS.parent), n)[k - 1])
    return True if name not in _SHARD_FILES else None


@pytest.fixture(scope="session")
def _first_memory_reading():
    from coppernicus.engine.si import memory_budget
    return functools.lru_cache(maxsize=1)(memory_budget.available_memory)


@pytest.fixture(autouse=True)
def one_memory_reading(_first_memory_reading):
    """The available memory is read once per session: an SI extraction's estimate says it, and it changes
    from one reading to the next, so two documents of the same run would differ in it.
    tests/test_si_memory_budget.py, which tests the reading, overrides this fixture.

    A patch of its own, never the test's ``monkeypatch``: an autouse fixture that asks for that one sets it
    up before a test file's own autouse fixtures, so a test's patches would be undone after their clean-up."""
    from coppernicus.engine.si import memory_budget
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(memory_budget, "available_memory", _first_memory_reading)
        yield


@pytest.fixture(scope="session")
def kipi_factorizations():
    """KiPI's own SuperLU functions (``kipi.core.solver.direct._superlu`` and
    ``_superlu_complex``), whatever :mod:`coppernicus.engine.superlu_order` has installed. The
    suite runs with the engine's default in place (thermal and dc in SuperLU's symmetric order,
    unless ``COPPERNICUS_SUPERLU_ORDER`` says otherwise)."""
    import coppernicus.engine.superlu_order as so
    return dict(so.KIPI_DIRECT)


@pytest.fixture
def kipis_method():
    """KiPI's own factorizations for one test (every superlu_order part out), for a comparison
    with KiPI to the last bit; the parts that were on, and the DC direct ceiling, are put back
    after it."""
    import coppernicus.engine.superlu_order as so
    before, ceiling = so.enabled(), so.dc_direct_max()
    so.uninstall()
    yield
    so.uninstall()
    if before:
        so.enable(*sorted(before))
    if ceiling is not None:
        so.set_dc_direct_max(ceiling)


@pytest.fixture(scope="session", autouse=True)
def app_settings_kept_apart(tmp_path_factory):
    """The app's settings (theme, hover label, solve times) go into a folder of the run, never
    the user's: COPPERNICUS_SETTINGS_DIR for this process and every child it starts (the window
    tests run in children, with this environment), and QSettings' own default for anything that
    asks Qt directly."""
    import os

    from coppernicus.app import SETTINGS_DIR_ENV
    folder = tmp_path_factory.mktemp("app-settings")
    before = os.environ.get(SETTINGS_DIR_ENV)
    os.environ[SETTINGS_DIR_ENV] = str(folder)
    try:
        from PySide6.QtCore import QSettings
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(folder))
    except ImportError:                     # no Qt: the core tests still run
        pass
    yield folder
    if before is None:
        os.environ.pop(SETTINGS_DIR_ENV, None)
    else:
        os.environ[SETTINGS_DIR_ENV] = before


@pytest.fixture(scope="session", autouse=True)
def ibis_library_kept_apart(tmp_path_factory):
    """The user's IBIS library (Task 3.5) goes into a folder of the run, never the Documents folder
    (its default, made on first need) or a folder the user set: COPPERNICUS_IBIS_LIBRARY, which wins
    over both, for this process and every child it starts."""
    import os

    from coppernicus.ibis_library import ENV_LIBRARY
    folder = tmp_path_factory.mktemp("ibis-library") / "library"
    before = os.environ.get(ENV_LIBRARY)
    os.environ[ENV_LIBRARY] = str(folder)
    yield folder
    if before is None:
        os.environ.pop(ENV_LIBRARY, None)
    else:
        os.environ[ENV_LIBRARY] = before
