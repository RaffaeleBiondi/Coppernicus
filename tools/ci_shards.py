"""The CI pytest shards: every ``tests/test_*.py`` file in exactly one of :data:`SHARD_COUNT` shards,
balanced by measured durations, so that each pytest job of ``.github/workflows/tests.yml`` stays well
inside its 40-minute limit (the whole suite no longer fits one job: about 43 minutes on ubuntu and over
an hour on Windows). No dependency beyond the standard library; the split is deterministic.

    python tools/ci_shards.py                 # each shard's files and its estimated time
    python tools/ci_shards.py --shard K       # shard K's files (K = 1 .. SHARD_COUNT), one per line

The test session reads ``COPPERNICUS_TEST_SHARD="K/N"`` (``tests/conftest.py``, set by the workflow's
matrix) and collects only shard K's files. A file named on the command line is always collected (pytest
never asks the hook about it): the ubuntu leg's own step for ``tests/test_si_export.py`` runs in the
shard that holds it (:data:`PINNED`).

Weights (:data:`SECONDS`), seconds of the slowest leg (Windows), each with its source:

* ``"w"``: measured on windows-latest, CI run of 2026-12-04 (pytest -q, the log's timestamp per
  progress line, split evenly over that line's tests; the run reached about half of the suite);
* ``"u"``: measured on ubuntu-latest in the same run (the job reached about nine tenths of the suite
  before its limit), times :data:`WINDOWS_PER_UBUNTU`;
* ``"l"``: measured on the development Mac (pytest --junitxml, 2026-12-05), times
  :data:`UBUNTU_PER_LOCAL` and :data:`WINDOWS_PER_UBUNTU`.

A file not in the table (a new one) weighs :data:`DEFAULT_S` and is assigned like any other: never left
out (``tests/test_workflows.py`` checks that every file is in exactly one shard). Assignment: the
pinned files first, then longest weight first (ties by name), each into the shard with the least weight
so far (the lowest number on a tie). Re-measure and update the table when a shard's job nears its
limit; a new file's real weight only moves the balance.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
SHARD_COUNT = 4
ENV = "COPPERNICUS_TEST_SHARD"

#: Seconds on Windows per second on ubuntu: the ratio of the two legs' sums over the files both
#: reached in the CI run of 2026-12-04 (2178.1 s / 1619.6 s). Per file it ranged up to about 2.4.
WINDOWS_PER_UBUNTU = 1.34
#: Seconds on ubuntu-latest per second on the development Mac: the whole suite, about 42.4 min on
#: ubuntu (38.9 min for the 91.8 % of its tests the job reached, 2026-12-04, scaled) over 17 min 47 s
#: on the Mac (2026-12-03). Per file the two disagree far more (the log's line-granular split).
UBUNTU_PER_LOCAL = 2.4
#: The least weight of a file (seconds): its collection and imports.
FLOOR_S = 1.0
#: The weight of a file the table does not have (a new test file), seconds on Windows.
DEFAULT_S = 30.0
#: Files kept in one shard: the ubuntu leg runs tests/test_si_export.py in a step of its own (-s),
#: only in this shard.
PINNED = {"tests/test_si_export.py": 1}

#: Each test file's weight: (seconds on Windows, source: "w", "u" or "l", module docstring); at least
#: FLOOR_S (collection and import). The CI log gives a progress line's time, split evenly over its
#: tests, so a file's figure is rough (a slow test lends time to its line's neighbours); a shard sums
#: about forty files, which evens much of it out.
SECONDS: Dict[str, Tuple[float, str]] = {
    "tests/test_ac.py": (306.7, "w"),
    "tests/test_ac_edge_mesher.py": (22.5, "w"),
    "tests/test_ac_integration.py": (22.5, "w"),
    "tests/test_ac_panel.py": (138.1, "w"),
    "tests/test_app_badges.py": (9.6, "w"),
    "tests/test_app_cards.py": (21.3, "w"),
    "tests/test_app_fields.py": (72.3, "w"),
    "tests/test_app_guide.py": (21.3, "w"),
    "tests/test_app_labels.py": (8.5, "w"),
    "tests/test_app_layout.py": (25.5, "w"),
    "tests/test_app_logic.py": (46.8, "w"),
    "tests/test_app_mesher.py": (29.8, "w"),
    "tests/test_app_packaged.py": (21.3, "w"),
    "tests/test_app_plots.py": (17.0, "w"),
    "tests/test_app_theme.py": (29.8, "w"),
    "tests/test_app_tolerance_stackup.py": (13.6, "w"),
    "tests/test_app_tree_report.py": (2.6, "w"),
    "tests/test_app_units.py": (6.1, "w"),
    "tests/test_app_verdict.py": (4.3, "w"),
    "tests/test_app_window.py": (4.3, "w"),
    "tests/test_bench_tools.py": (27.8, "w"),
    "tests/test_board_fields.py": (22.7, "w"),
    "tests/test_board_fields_battery.py": (3.9, "w"),
    "tests/test_board_fields_library.py": (2.5, "w"),
    "tests/test_board_fields_models.py": (10.2, "w"),
    "tests/test_bootstrap_triangle.py": (22.0, "w"),
    "tests/test_build_windows_script.py": (3.8, "w"),
    "tests/test_bundle_metadata.py": (5.7, "w"),
    "tests/test_changelog_section.py": (11.4, "w"),
    "tests/test_check_fma.py": (3.8, "w"),
    "tests/test_check_source.py": (5.7, "w"),
    "tests/test_ci.py": (15.1, "w"),
    "tests/test_cli.py": (28.4, "w"),
    "tests/test_cli_ac.py": (20.8, "w"),
    "tests/test_cli_noise.py": (9.5, "w"),
    "tests/test_cli_thermal.py": (15.7, "w"),
    "tests/test_cli_tolerance.py": (6.5, "w"),
    "tests/test_cli_tree.py": (7.0, "w"),
    "tests/test_compare.py": (3.5, "w"),
    "tests/test_compare_summaries.py": (1.0, "w"),
    "tests/test_copper_step.py": (2.5, "w"),
    "tests/test_copper_thickness.py": (8.0, "w"),
    "tests/test_crate_licences.py": (3.0, "w"),
    "tests/test_dc_direct.py": (7.7, "w"),
    "tests/test_degenerate_triangles.py": (2.4, "w"),
    "tests/test_density_default.py": (8.2, "w"),
    "tests/test_density_label.py": (5.4, "w"),
    "tests/test_docs_links.py": (1.0, "l"),
    "tests/test_docs_screenshots_examples_only.py": (1.1, "w"),
    "tests/test_docs_screenshots_focus.py": (1.0, "w"),
    "tests/test_engine.py": (3.3, "w"),
    "tests/test_estimated_draws.py": (1.0, "w"),
    "tests/test_examples.py": (1.0, "w"),
    "tests/test_fast_trim.py": (2.4, "w"),
    "tests/test_field_proposals.py": (1.9, "w"),
    "tests/test_fields.py": (1.1, "w"),
    "tests/test_frozen_one_process.py": (1.0, "w"),
    "tests/test_ground_rise.py": (1.0, "w"),
    "tests/test_ground_terminal.py": (19.5, "w"),
    "tests/test_gui_check_background.py": (11.3, "w"),
    "tests/test_gui_check_cleanup.py": (1.6, "w"),
    "tests/test_hover.py": (25.8, "w"),
    "tests/test_layer_keys.py": (4.8, "w"),
    "tests/test_local_boards.py": (1.6, "w"),
    "tests/test_mcp.py": (11.3, "w"),
    "tests/test_mcp_instructions.py": (1.0, "l"),
    "tests/test_mesh_settings.py": (35.5, "w"),
    "tests/test_mesher_fallback.py": (3.2, "w"),
    "tests/test_mesher_rs.py": (4.8, "w"),
    "tests/test_mesher_selector.py": (13.7, "w"),
    "tests/test_mesher_sliver.py": (6.9, "w"),
    "tests/test_meshing_default.py": (1.1, "w"),
    "tests/test_meshing_pool.py": (9.5, "w"),
    "tests/test_meshing_seam.py": (6.4, "w"),
    "tests/test_noise.py": (89.9, "w"),
    "tests/test_noise_integration.py": (29.2, "w"),
    "tests/test_noise_panel.py": (86.3, "w"),
    "tests/test_picking.py": (12.3, "w"),
    "tests/test_pisetup.py": (16.7, "w"),
    "tests/test_privacy_check.py": (46.9, "w"),
    "tests/test_problems.py": (8.6, "w"),
    "tests/test_project.py": (19.8, "w"),
    "tests/test_project_editing.py": (4.5, "w"),
    "tests/test_rail_panel_input.py": (1.8, "w"),
    "tests/test_regulator_heat.py": (6.7, "w"),
    "tests/test_release_workflow.py": (3.6, "w"),
    "tests/test_report.py": (22.0, "w"),
    "tests/test_report_hover.py": (7.2, "w"),
    "tests/test_report_theme.py": (19.2, "w"),
    "tests/test_revisions.py": (6.0, "w"),
    "tests/test_service.py": (28.8, "w"),
    "tests/test_settings_isolation.py": (6.0, "w"),
    "tests/test_si_bench.py": (2.9, "w"),
    "tests/test_si_build.py": (48.2, "w"),
    "tests/test_si_channel.py": (11.8, "w"),
    "tests/test_si_cli.py": (158.6, "w"),
    "tests/test_si_discontinuities.py": (41.6, "w"),
    "tests/test_si_export.py": (6.8, "w"),
    "tests/test_si_extract.py": (121.1, "w"),
    "tests/test_si_extract_cancel.py": (3.4, "w"),
    "tests/test_si_ibis_assembly.py": (9.7, "w"),
    "tests/test_si_ibis_driver.py": (69.5, "w"),
    "tests/test_si_ibis_inspect.py": (1.3, "l"),
    "tests/test_si_ibis_library.py": (37.9, "w"),
    "tests/test_si_ibis_parser.py": (1.0, "w"),
    "tests/test_si_ibis_production.py": (42.3, "l"),
    "tests/test_si_ibis_truth.py": (11.0, "u"),
    "tests/test_si_loss.py": (22.4, "u"),
    "tests/test_si_love_disk.py": (1.6, "u"),
    "tests/test_si_measure.py": (9.1, "u"),
    "tests/test_si_mtl.py": (2.9, "u"),
    "tests/test_si_newton.py": (6.4, "u"),
    "tests/test_si_ngspice_oracle.py": (20.1, "u"),
    "tests/test_si_project.py": (30.4, "u"),
    "tests/test_si_refs.py": (20.0, "u"),
    "tests/test_si_report.py": (1.0, "u"),
    "tests/test_si_sections.py": (68.1, "u"),
    "tests/test_si_sections_batch.py": (212.0, "u"),
    "tests/test_si_service.py": (63.5, "u"),
    "tests/test_si_simple.py": (15.8, "u"),
    "tests/test_si_solve.py": (57.0, "u"),
    "tests/test_si_stackup.py": (17.6, "u"),
    "tests/test_si_stimulus.py": (25.3, "u"),
    "tests/test_si_sweep.py": (89.6, "l"),
    "tests/test_si_tline.py": (3.4, "u"),
    "tests/test_si_topology.py": (2.7, "u"),
    "tests/test_si_transient_core.py": (2.0, "u"),
    "tests/test_si_variants.py": (20.8, "u"),
    "tests/test_si_verdicts.py": (27.2, "u"),
    "tests/test_si_xsection_accuracy.py": (71.4, "u"),
    "tests/test_si_xsection_core.py": (12.1, "u"),
    "tests/test_solve_tree.py": (4.0, "u"),
    "tests/test_superlu_order.py": (20.6, "u"),
    "tests/test_thermal.py": (96.6, "u"),
    "tests/test_thermal_estimate.py": (16.9, "u"),
    "tests/test_thermal_integration.py": (12.3, "u"),
    "tests/test_thermal_panel.py": (30.0, "u"),
    "tests/test_tolerance.py": (54.7, "u"),
    "tests/test_tolerance_integration.py": (67.0, "l"),
    "tests/test_tolerance_panel.py": (59.7, "l"),
    "tests/test_tree.py": (3.0, "l"),
    "tests/test_tree_ratings.py": (21.2, "l"),
    "tests/test_tree_reference.py": (6.7, "l"),
    "tests/test_tree_report_groups.py": (1.0, "l"),
    "tests/test_tree_shared_ground.py": (2.5, "l"),
    "tests/test_tree_split.py": (1.0, "l"),
    "tests/test_tree_summary_net_rail.py": (1.0, "l"),
    "tests/test_triangle_standin.py": (9.9, "l"),
    "tests/test_verdicts.py": (3.2, "l"),
    "tests/test_version_consistency.py": (1.0, "l"),
    "tests/test_wheels_workflow.py": (1.0, "l"),
    "tests/test_workflows.py": (1.0, "l"),
    "tests/test_zone_seams.py": (1.0, "l"),
}

def test_files(root: Path = ROOT) -> List[str]:
    """Every test file of the suite, as ``tests/test_*.py`` (sorted)."""
    return sorted(f"tests/{p.name}" for p in (root / "tests").glob("test_*.py"))


def weight(name: str) -> float:
    """A file's weight in seconds (:data:`SECONDS`, else :data:`DEFAULT_S`)."""
    entry = SECONDS.get(name)
    return DEFAULT_S if entry is None else entry[0]


def shards(files: Iterable[str], count: int = SHARD_COUNT) -> List[List[str]]:
    """``files`` split into ``count`` shards (module docstring): each file in exactly one, each shard's
    files sorted. Deterministic: the same files give the same shards on every machine."""
    files = sorted(set(files))
    load = [0.0] * count
    out: List[List[str]] = [[] for _ in range(count)]
    for name in files:
        if name in PINNED:
            k = PINNED[name] - 1
            out[k].append(name)
            load[k] += weight(name)
    rest = sorted((f for f in files if f not in PINNED), key=lambda f: (-weight(f), f))
    for name in rest:
        k = min(range(count), key=lambda i: (load[i], i))
        out[k].append(name)
        load[k] += weight(name)
    return [sorted(s) for s in out]


def shard(k: int, count: int = SHARD_COUNT, files: Sequence[str] | None = None) -> List[str]:
    """Shard ``k`` (1-based) of the suite's files (or of ``files``)."""
    if not 1 <= k <= count:
        raise ValueError(f"shard {k} is not one of 1..{count}")
    return shards(test_files() if files is None else files, count)[k - 1]


def parse(value: str) -> Tuple[int, int]:
    """``"K/N"`` (the environment variable) as (K, N); a ValueError for anything else."""
    try:
        k, n = (int(x) for x in value.split("/"))
    except ValueError:
        raise ValueError(f"{ENV}={value!r}: give K/N, e.g. 1/{SHARD_COUNT}") from None
    if not 1 <= k <= n:
        raise ValueError(f"{ENV}={value!r}: K must be 1..N")
    return k, n


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shard", type=int, help="print this shard's files (1-based)")
    ap.add_argument("--of", type=int, default=SHARD_COUNT, help=f"the number of shards ({SHARD_COUNT})")
    args = ap.parse_args(argv)
    files = test_files()
    split = shards(files, args.of)
    if args.shard is not None:
        if not 1 <= args.shard <= args.of:
            print(f"--shard {args.shard} is not one of 1..{args.of}", file=sys.stderr)
            return 2
        print("\n".join(split[args.shard - 1]))
        return 0
    for k, names in enumerate(split, 1):
        total = sum(weight(f) for f in names)
        new = [f for f in names if f not in SECONDS]
        print(f"shard {k}/{args.of}: {len(names)} files, about {total / 60:.1f} min on Windows"
              + (f" ({len(new)} not in the table, {DEFAULT_S:g} s each)" if new else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
