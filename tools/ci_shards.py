"""The CI pytest shards: every test file under ``tests/`` (each ``tests/**/test_*.py``, the subfolders'
too) in exactly one of :data:`SHARD_COUNT` shards, balanced by measured durations, so that each pytest
job of ``.github/workflows/tests.yml`` stays well inside its 40-minute limit (the whole suite no longer
fits one job: over two hours of tests on each leg). No dependency
beyond the standard library; the split is deterministic.

    python tools/ci_shards.py                 # each shard's files and its estimated time
    python tools/ci_shards.py --shard K       # shard K's files (K = 1 .. SHARD_COUNT), one per line

The test session reads ``COPPERNICUS_TEST_SHARD="K/N"`` (``tests/conftest.py``, set by the workflow's
matrix) and collects only shard K's files; a folder, or a file that is not a test file (a subfolder's
conftest.py or helper module), is never left out. A file named on the command line is always collected
(pytest never asks the hook about it): the ubuntu leg's own step for ``tests/test_si_export.py`` runs in
the shard that holds it (:data:`PINNED`).

Weights (:data:`SECONDS`): each file's seconds on its slowest leg, the most of its three legs' times,
with that leg as its source (``"u"`` ubuntu-latest, ``"m"`` macos-latest, ``"w"`` windows-latest).
Pytest -q's progress lines, each timestamped by the log, give each line's time (from the line before, the
first line's from the step's start, the session's start-up included); it is shared out over the line's
files in proportion to their weights before (corrected for the first two files named below), each times the
share of its tests in the line. A file's time on a leg is its mean over the runs measured:

* the CI runs of 2026-12-22 (51066897386 and 51083310520, 6 shards per leg; the macOS jobs that got no
  runner give nothing, a job cut at its limit gives the files it finished);
* for a file no job of a leg finished there, the run of 2026-12-17 (50072556790, all jobs to the end);
* ``tests/test_si_export.py`` on ubuntu: its own step's time (the run of 2026-12-06).

Three files have an estimate, from their time on the development Mac times 2.4 to 3.1 (the runners take 2.2
to 2.8 times as long on the SI files): ``tests/test_si_target.py`` and ``tests/test_app_si_numbers.py``, made
cheaper after those runs, and ``tests/test_si_skin_situations.py``, new. With these weights 6 shards come to
about 28 minutes each, over the 25-minute estimate the workflow test allows, so there were 7.

The test files new in 0.7.0 (coupled lines, crosstalk, pairs), ``tests/test_examples.py``, which now solves
the crosstalk example, and ``tests/test_si_ngspice_oracle.py``, which grew, have an estimate too: their CPU
time on the development Mac (2026-12-23) times 2.8. No CI run has measured them yet. They bring 7 shards over
the 25 minutes: :data:`SHARD_COUNT` is 8.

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
SHARD_COUNT = 8
ENV = "COPPERNICUS_TEST_SHARD"

#: The least weight of a file (seconds): its collection and imports.
FLOOR_S = 1.0
#: The weight of a file the table does not have (a new test file), seconds.
DEFAULT_S = 30.0
#: Files kept in one shard: the ubuntu leg runs tests/test_si_export.py in a step of its own (-s),
#: only in this shard.
PINNED = {"tests/test_si_export.py": 1}

#: Each test file's weight: (seconds on its slowest leg, that leg: "u", "m" or "w", module docstring);
#: at least FLOOR_S (collection and import). The CI log gives a progress line's time, shared out over
#: its tests, so a file's figure is rough (a slow test lends time to its line's neighbours); a shard
#: sums about thirty files, which evens much of it out.
SECONDS: Dict[str, Tuple[float, str]] = {
    "tests/si_xcheck/test_xcheck_recorded_rows.py": (4.0, "u"),
    "tests/si_xcheck/test_xcheck_tool.py": (1.7, "w"),
    "tests/si_xcheck/test_xcheck_x1_ngspice.py": (111.7, "u"),
    "tests/si_xcheck/test_xcheck_x2b_kipi.py": (12.9, "w"),
    "tests/si_xcheck/test_xcheck_x2c_atlc.py": (2.2, "m"),
    "tests/si_xcheck/test_xcheck_x3_darter.py": (1.4, "w"),
    "tests/si_xcheck/test_xcheck_x4_slot_peec.py": (1.8, "w"),
    "tests/si_xcheck/test_xcheck_x7_prbs.py": (17.9, "m"),
    "tests/test_ac.py": (273.6, "u"),
    "tests/test_ac_edge_mesher.py": (214.8, "u"),
    "tests/test_ac_integration.py": (191.2, "w"),
    "tests/test_ac_panel.py": (45.1, "m"),
    "tests/test_ac_side_by_side_cap.py": (86.3, "m"),
    "tests/test_app_appfix3.py": (30.9, "m"),
    "tests/test_app_badges.py": (15.9, "m"),
    "tests/test_app_cards.py": (62.5, "u"),
    "tests/test_app_fields.py": (99.3, "m"),
    "tests/test_app_guide.py": (46.5, "m"),
    "tests/test_app_ibis_window.py": (4.0, "w"),
    "tests/test_app_labels.py": (12.5, "m"),
    "tests/test_app_layout.py": (9.0, "w"),
    "tests/test_app_logic.py": (8.7, "u"),
    "tests/test_app_mesher.py": (15.3, "w"),
    "tests/test_app_packaged.py": (109.8, "w"),
    "tests/test_app_plots.py": (22.1, "u"),
    "tests/test_app_si_channel.py": (246.6, "m"),
    "tests/test_app_si_frame.py": (77.4, "m"),
    "tests/test_app_si_numbers.py": (160, "w"),
    "tests/test_app_si_setup.py": (148.1, "m"),
    "tests/test_app_si_target.py": (77.7, "m"),
    "tests/test_app_si_waves.py": (251.2, "w"),
    "tests/test_app_theme.py": (66.2, "m"),
    "tests/test_app_tolerance_stackup.py": (2.2, "m"),
    "tests/test_app_tree_report.py": (21.9, "m"),
    "tests/test_app_units.py": (7.3, "w"),
    "tests/test_app_verdict.py": (6.3, "w"),
    "tests/test_app_window.py": (90.3, "m"),
    "tests/test_bench_tools.py": (27.0, "w"),
    "tests/test_board_fields.py": (19.1, "w"),
    "tests/test_board_fields_battery.py": (10.6, "w"),
    "tests/test_board_fields_library.py": (18.2, "m"),
    "tests/test_board_fields_models.py": (44.1, "u"),
    "tests/test_board_formats.py": (36.6, "w"),
    "tests/test_bootstrap_triangle.py": (25.3, "m"),
    "tests/test_build_windows_script.py": (1.1, "w"),
    "tests/test_bundle_metadata.py": (1.1, "w"),
    "tests/test_changelog_section.py": (7.1, "w"),
    "tests/test_check_fma.py": (1.0, "w"),
    "tests/test_check_source.py": (1.0, "w"),
    "tests/test_ci.py": (11.2, "m"),
    "tests/test_cli.py": (13.0, "w"),
    "tests/test_cli_ac.py": (27.9, "w"),
    "tests/test_cli_noise.py": (36.8, "w"),
    "tests/test_cli_si_coupled.py": (6, "w"),
    "tests/test_cli_thermal.py": (21.2, "w"),
    "tests/test_cli_tolerance.py": (24.1, "w"),
    "tests/test_cli_tree.py": (4.9, "u"),
    "tests/test_compare.py": (2.2, "u"),
    "tests/test_compare_summaries.py": (1.8, "w"),
    "tests/test_copper_step.py": (15.2, "m"),
    "tests/test_copper_thickness.py": (1.0, "m"),
    "tests/test_crate_licences.py": (6.8, "w"),
    "tests/test_crosstalk_results.py": (4, "w"),
    "tests/test_dc_direct.py": (16.9, "w"),
    "tests/test_degenerate_triangles.py": (1.0, "m"),
    "tests/test_density_default.py": (5.6, "m"),
    "tests/test_density_label.py": (4.6, "m"),
    "tests/test_docs_links.py": (1.1, "w"),
    "tests/test_docs_screenshots_examples_only.py": (1.0, "w"),
    "tests/test_docs_screenshots_focus.py": (3.6, "w"),
    "tests/test_engine.py": (12.8, "w"),
    "tests/test_estimated_draws.py": (1.9, "w"),
    "tests/test_examples.py": (102, "w"),
    "tests/test_fast_trim.py": (1.3, "m"),
    "tests/test_field_proposals.py": (4.2, "w"),
    "tests/test_fields.py": (2.2, "m"),
    "tests/test_frozen_one_process.py": (1.2, "w"),
    "tests/test_ground_rise.py": (1.0, "m"),
    "tests/test_ground_terminal.py": (2.0, "m"),
    "tests/test_gui_check_background.py": (17.5, "m"),
    "tests/test_gui_check_cleanup.py": (1.3, "w"),
    "tests/test_hover.py": (1.1, "w"),
    "tests/test_layer_keys.py": (17.3, "m"),
    "tests/test_local_boards.py": (1.0, "m"),
    "tests/test_mcp.py": (42.8, "m"),
    "tests/test_mcp_instructions.py": (1.0, "m"),
    "tests/test_mesh_settings.py": (6.2, "w"),
    "tests/test_mesher_fallback.py": (15.4, "u"),
    "tests/test_mesher_rs.py": (1.1, "m"),
    "tests/test_mesher_segment_recovery.py": (1.0, "u"),
    "tests/test_mesher_selector.py": (60.2, "m"),
    "tests/test_mesher_sliver.py": (1.1, "m"),
    "tests/test_meshing_default.py": (1.0, "m"),
    "tests/test_meshing_pool.py": (1.8, "w"),
    "tests/test_meshing_seam.py": (4.0, "u"),
    "tests/test_noise.py": (107.2, "w"),
    "tests/test_noise_integration.py": (74.7, "w"),
    "tests/test_noise_panel.py": (59.5, "w"),
    "tests/test_pair_results.py": (4, "w"),
    "tests/test_part_bodies.py": (1.2, "w"),
    "tests/test_part_dissipation.py": (48.6, "w"),
    "tests/test_picking.py": (1.1, "m"),
    "tests/test_pisetup.py": (1.4, "w"),
    "tests/test_privacy_check.py": (44.0, "w"),
    "tests/test_problems.py": (17.1, "u"),
    "tests/test_project.py": (1.0, "w"),
    "tests/test_project_editing.py": (2.1, "w"),
    "tests/test_project_si_coupled.py": (3, "w"),
    "tests/test_rail_panel_input.py": (17.1, "w"),
    "tests/test_regulator_heat.py": (5.0, "w"),
    "tests/test_release_workflow.py": (1.0, "w"),
    "tests/test_report.py": (87.9, "w"),
    "tests/test_report_hover.py": (2.0, "m"),
    "tests/test_report_si_coupled.py": (3, "w"),
    "tests/test_report_theme.py": (39.6, "u"),
    "tests/test_revisions.py": (16.1, "w"),
    "tests/test_service.py": (14.4, "w"),
    "tests/test_settings_isolation.py": (2.3, "w"),
    "tests/test_si_bench.py": (16.2, "w"),
    "tests/test_si_build.py": (155.2, "w"),
    "tests/test_si_build_group.py": (30, "w"),
    "tests/test_si_channel.py": (1.0, "w"),
    "tests/test_si_cli.py": (865.3, "w"),
    "tests/test_si_coupled.py": (31, "w"),
    "tests/test_si_coupling_error.py": (66, "w"),
    "tests/test_si_crosstalk.py": (46, "w"),
    "tests/test_si_crosstalk_campaign.py": (13, "w"),
    "tests/test_si_crosstalk_pair.py": (163, "w"),
    "tests/test_si_crosstalk_real.py": (142, "w"),
    "tests/test_si_crosstalk_service.py": (15, "w"),
    "tests/test_si_discontinuities.py": (14.2, "m"),
    "tests/test_si_drive_ends.py": (54, "w"),
    "tests/test_si_estimate.py": (203, "w"),
    "tests/test_si_export.py": (141.4, "u"),
    "tests/test_si_extract.py": (425.5, "w"),
    "tests/test_si_extract_cancel.py": (4.3, "w"),
    "tests/test_si_extract_progress.py": (31.2, "m"),
    "tests/test_si_group.py": (47, "w"),
    "tests/test_si_ibis_assembly.py": (25.2, "w"),
    "tests/test_si_ibis_driver.py": (85.2, "w"),
    "tests/test_si_ibis_ecl.py": (126, "w"),
    "tests/test_si_ibis_inspect.py": (10.6, "w"),
    "tests/test_si_ibis_library.py": (10.0, "w"),
    "tests/test_si_ibis_parser.py": (3.2, "m"),
    "tests/test_si_ibis_production.py": (236.9, "w"),
    "tests/test_si_ibis_truth.py": (20.4, "w"),
    "tests/test_si_loss.py": (32.2, "w"),
    "tests/test_si_love_disk.py": (1.2, "m"),
    "tests/test_si_measure.py": (16.2, "u"),
    "tests/test_si_measure_coupled.py": (1, "w"),
    "tests/test_si_memory_budget.py": (19.4, "w"),
    "tests/test_si_mesher_panic.py": (230.9, "w"),
    "tests/test_si_mtl.py": (5.9, "w"),
    "tests/test_si_newton.py": (44.8, "m"),
    "tests/test_si_ngspice_oracle.py": (126, "u"),
    "tests/test_si_pair_engine.py": (279, "w"),
    "tests/test_si_pair_service.py": (39, "w"),
    "tests/test_si_plots.py": (69.8, "w"),
    "tests/test_si_project.py": (2.9, "w"),
    "tests/test_si_refs.py": (24.7, "m"),
    "tests/test_si_report.py": (36.8, "w"),
    "tests/test_si_sections.py": (55.0, "w"),
    "tests/test_si_sections_batch.py": (426.1, "w"),
    "tests/test_si_sectmerge.py": (690.2, "w"),
    "tests/test_si_service.py": (332.2, "m"),
    "tests/test_si_service_inmemory.py": (59.5, "m"),
    "tests/test_si_simple.py": (18.8, "m"),
    "tests/test_si_skin_situations.py": (110, "w"),
    "tests/test_si_solve.py": (80.8, "u"),
    "tests/test_si_solve_memory.py": (25.5, "m"),
    "tests/test_si_stackup.py": (1.0, "u"),
    "tests/test_si_stimulus.py": (4.3, "m"),
    "tests/test_si_sweep.py": (379.2, "w"),
    "tests/test_si_target.py": (550, "w"),
    "tests/test_si_tline.py": (21.2, "w"),
    "tests/test_si_topology.py": (2.8, "m"),
    "tests/test_si_transient_core.py": (11.3, "u"),
    "tests/test_si_validation_table.py": (2.3, "u"),
    "tests/test_si_variants.py": (298.6, "w"),
    "tests/test_si_verdicts.py": (5.1, "u"),
    "tests/test_si_via_holes.py": (363, "w"),
    "tests/test_si_xsection_accuracy.py": (89.2, "u"),
    "tests/test_si_xsection_core.py": (32.0, "w"),
    "tests/test_solve_tree.py": (4.2, "m"),
    "tests/test_superlu_order.py": (81.8, "u"),
    "tests/test_thermal.py": (22.6, "u"),
    "tests/test_thermal_estimate.py": (2.9, "u"),
    "tests/test_thermal_integration.py": (9.1, "w"),
    "tests/test_thermal_panel.py": (64.6, "m"),
    "tests/test_thermal_transient.py": (5.8, "u"),
    "tests/test_thermal_transient_integration.py": (56.5, "u"),
    "tests/test_thermal_transient_project.py": (1.0, "w"),
    "tests/test_thermal_transient_report.py": (23.1, "u"),
    "tests/test_tolerance.py": (16.2, "u"),
    "tests/test_tolerance_integration.py": (70.0, "m"),
    "tests/test_tolerance_panel.py": (51.1, "m"),
    "tests/test_tree.py": (3.7, "w"),
    "tests/test_tree_ratings.py": (7.4, "m"),
    "tests/test_tree_reference.py": (12.2, "m"),
    "tests/test_tree_report_groups.py": (1.0, "u"),
    "tests/test_tree_shared_ground.py": (2.1, "m"),
    "tests/test_tree_split.py": (1.5, "m"),
    "tests/test_tree_summary_net_rail.py": (6.7, "m"),
    "tests/test_triangle_standin.py": (3.1, "m"),
    "tests/test_verdicts.py": (5.1, "m"),
    "tests/test_version_consistency.py": (1.0, "m"),
    "tests/test_wheels_workflow.py": (1.9, "w"),
    "tests/test_workflows.py": (1.8, "m"),
    "tests/test_zone_seams.py": (3.4, "w"),
}

def test_files(root: Path = ROOT) -> List[str]:
    """Every test file of the suite: each ``test_*.py`` under ``tests/``, subfolders included (as
    pytest collects them; never one in a hidden folder or ``__pycache__``), as a path from ``root``
    with forward slashes on every OS, e.g. ``tests/si_xcheck/test_xcheck_tool.py`` (sorted)."""
    tests = root / "tests"
    return sorted(p.relative_to(root).as_posix() for p in tests.rglob("test_*.py")
                  if p.is_file() and not any(part.startswith(".") or part == "__pycache__"
                                             for part in p.relative_to(tests).parts[:-1]))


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
        print(f"shard {k}/{args.of}: {len(names)} files, about {total / 60:.1f} min on the slowest leg"
              + (f" ({len(new)} not in the table, {DEFAULT_S:g} s each)" if new else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
