"""coppermesh's constructor on an SI cross-section's PSLG: a reference plane clipped to the box spans
the whole window, and signal copper above it is split every OUTLINE_SPLIT·h_near. The vertices'
Delaunay triangulation then fans from the box's far corners through the plane's strip, and each plane
edge crosses the whole fan. Recovering such an edge cost about k³ steps for k crossings (DESIGN.md §1,
"Segments"): this PSLG, about 5 200 vertices, took about 20 s in coppermesh 0.1.0, and the time grows
about ×7 per doubling. tools/mesher_rs/tests/mesh.rs has the core's own test.

Runs on coppermesh 0.1.1 or later (the release with the fix, from PyPI) or on one built from this
checkout's tools/mesher_rs, as tools/mesher_rs/check_source.py tells it (the CI's pytest jobs install
this folder); skipped on an older coppermesh, or when it has no install record to tell."""

import importlib.util
import time
from importlib import metadata
from pathlib import Path

import numpy as np
import pytest

coppermesh = pytest.importorskip("coppermesh")

from coppernicus.engine.si import xsection as X  # noqa: E402
from coppernicus.engine.si.xsection import (  # noqa: E402
    Conductor,
    ConformalCoat,
    CrossSection,
    DielectricBand,
    DomainBox,
    PolygonShape,
)

CRATE = Path(__file__).resolve().parents[1] / "tools" / "mesher_rs"


FIXED_IN = (0, 1, 1)                    # the first coppermesh release with the segment recovery fix


def _release(version: str) -> tuple:
    """A release's leading numbers ("0.1.1" -> (0, 1, 1)); () when it starts otherwise."""
    out = []
    for part in version.split("."):
        digits = "".join(ch for ch in part if ch.isdigit()) if part[:1].isdigit() else ""
        if not digits:
            break
        out.append(int(digits))
        if not part.isdigit():
            break
    return tuple(out)


def _not_this_build() -> str | None:
    """Why the installed coppermesh may lack the fix (None: it has it): a release before FIXED_IN that is
    not built from CRATE, by check_source.problem."""
    spec = importlib.util.spec_from_file_location("check_source", CRATE / "check_source.py")
    check_source = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check_source)
    try:
        dist = metadata.distribution("coppermesh")
    except metadata.PackageNotFoundError:
        return "coppermesh has no distribution metadata"
    if _release(dist.version) >= FIXED_IN:
        return None
    try:
        why = check_source.problem(dist, crate=CRATE)
    except (OSError, KeyError, TypeError, ValueError) as e:   # an unreadable install record
        return f"coppermesh's install record cannot be read ({e!r})"
    return None if why is None else f"coppermesh {dist.version} is {why}"


_WHY = _not_this_build()
if _WHY:
    pytest.skip(f"{_WHY}: the segment recovery fix is in coppermesh 0.1.1 and in tools/mesher_rs",
                allow_module_level=True)


def _section(width_mm: float) -> CrossSection:
    """A wide microstrip over a plane clipped to the box, with a solder mask (the SI extractor's shape)."""
    t, h, win = 0.035, 0.1, 3.0 + 2.0 * width_mm
    zs = (-t, h + t)
    box = DomainBox(-win, win, zs[0] - win, zs[1] + win)
    return CrossSection(
        (Conductor("line", "signal", (PolygonShape.rectangle(-width_mm / 2, width_mm / 2, h, h + t),)),
         Conductor("plane", "reference", (PolygonShape.rectangle(-win, win, -t, 0.0),))),
        (DielectricBand(0.0, h, 4.3, 0.02, "core"),), box,
        (ConformalCoat(h, "top", 0.02, 3.5, 0.0, "F.Mask"),))


def test_the_constructor_recovers_a_plane_edge_across_a_dense_fan_quickly():
    prep = X._prepare(_section(12.0))
    s, _ = X._resolve(X.MeshSettings(), prep)
    verts, segs, _, seeds = X._pslg(prep, s)
    assert len(verts) > 5000                     # copper split every 4·h_near: ~2 600 vertices per edge
    t0 = time.perf_counter()
    m = coppermesh.Mesher(np.ascontiguousarray(verts, dtype=float),
                          np.ascontiguousarray(segs, dtype=np.int64),
                          np.ascontiguousarray(seeds, dtype=float).reshape(-1, 2))
    secs = time.perf_counter() - t0
    assert secs < 5.0, f"the constructor took {secs:.1f} s"     # milliseconds now; a loose bound
    m.check()                                    # constrained Delaunay, consistent links
    pts, tris = m.export()
    assert len(tris) > 0 and m.area() > 0
