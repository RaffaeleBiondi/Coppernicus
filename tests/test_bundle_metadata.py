"""check_bundle.py: the bundle carries coppermesh's distribution metadata, at the version being
bundled, so that importlib.metadata finds it and every result names the rust mesher's version."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_bundle", ROOT / "packaging" / "check_bundle.py")
check_bundle = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_bundle)

INFO = "Contents/Resources/coppermesh-0.1.0.dist-info"


def _files(*names):
    return [Path(n) for n in names]


def test_the_matching_dist_info_passes():
    files = _files(f"{INFO}/METADATA", f"{INFO}/RECORD", "Contents/Resources/numpy-2.0.dist-info/METADATA")
    assert check_bundle.metadata_problems(files, "0.1.0") == []


def test_no_dist_info_fails_and_says_what_is_missing():
    files = _files("Contents/Resources/numpy-2.0.dist-info/METADATA")
    problems = check_bundle.metadata_problems(files, "0.1.0")
    assert len(problems) == 1
    assert "coppermesh-0.1.0.dist-info" in problems[0]


def test_a_dist_info_of_another_version_fails():
    problems = check_bundle.metadata_problems(_files("a/coppermesh-0.0.9.dist-info/METADATA"), "0.1.0")
    assert len(problems) == 1
    assert "coppermesh-0.1.0.dist-info" in problems[0] and "0.0.9" in problems[0]
