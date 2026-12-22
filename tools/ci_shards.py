"""The CI pytest shards: every test file under ``tests/`` (each ``tests/**/test_*.py``, the subfolders'
too) in exactly one of :data:`SHARD_COUNT` shards, balanced by measured durations, so that each pytest
job of ``.github/workflows/tests.yml`` stays well inside its 40-minute limit (the whole suite no longer
fits one job: about 105 minutes of tests on ubuntu, about 90 on macOS and on Windows). No dependency
beyond the standard library; the split is deterministic.

    python tools/ci_shards.py                 # each shard's files and its estimated time
    python tools/ci_shards.py --shard K       # shard K's files (K = 1 .. SHARD_COUNT), one per line

The test session reads ``COPPERNICUS_TEST_SHARD="K/N"`` (``tests/conftest.py``, set by the workflow's
matrix) and collects only shard K's files; a folder, or a file that is not a test file (a subfolder's
conftest.py or helper module), is never left out. A file named on the command line is always collected
(pytest never asks the hook about it): the ubuntu leg's own step for ``tests/test_si_export.py`` runs in
the shard that holds it (:data:`PINNED`).

Weights (:data:`SECONDS`): each file's seconds on its slowest leg, the most of its three legs' times,
with that leg as its source (``"u"`` ubuntu-latest, ``"m"`` macos-latest, ``"w"`` windows-latest), all
measured in the CI run of 2026-12-06 (run 47640407928, 4 shards per leg: 11 of its 12 pytest jobs ran to
the end; ubuntu's shard 4 reached 93 % of its tests, so its last four files have the other legs' times
only). Pytest -q's progress lines, each timestamped by the log, give each line's time (from the line
before, the first line's from the step's start), shared out over the line's tests:

* evenly, as a rule;
* a line that spans several files and took over 100 s on some leg: evenly over its tests that are not
  near-instant on the development Mac (each 0.05 s or more there, pytest --junitxml, 2026-12-06), on
  every leg, so that a line's time goes to its slow files, not to a fast file's many tests (there the
  Mac's times only tell the near-instant tests apart: per test their ratio to the runners' varies
  widely);
* the first line: in that run the eight ``tests/si_xcheck`` files (50 tests) ran in every shard, first.
  On each leg they get 50/72 of the four shards' shortest first line (the session's start-up included),
  shared out over the files in the Mac's ratios (``test_xcheck_x1_ngspice.py`` runs ngspice only on
  ubuntu and skips elsewhere); the line's other tests get the rest;
* the ubuntu leg's ``tests/test_si_export.py``: its own step's time.

The fifteen files added after that run (0.6.x) have their times from the CI run of 2026-12-17 (run
50021918034, 5 shards per leg, measured the same way, each line's time shared out evenly; 13 of its 15
pytest jobs ran to the end: macOS shards 3 and 5 were cancelled, so their files have the other legs' times
only). ``tests/test_si_target.py`` takes that run's time scaled by its local time after and before the
tests added to it since (the step 3 fix wave, then 0.6.2: x 2.33). With these weights 5 shards came to
about 27 minutes each, over the 25-minute estimate the workflow test allows: :data:`SHARD_COUNT` is 6
since then.

The thermal transient's four files and ``tests/test_part_dissipation.py`` (0.6.2) have their times from
the development Mac (pytest --junitxml, 2026-12-22, other jobs running), until a CI run measures them.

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
SHARD_COUNT = 6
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
    "tests/si_xcheck/test_xcheck_recorded_rows.py": (4.0, "m"),
    "tests/si_xcheck/test_xcheck_tool.py": (1.0, "m"),
    "tests/si_xcheck/test_xcheck_x1_ngspice.py": (72.2, "u"),
    "tests/si_xcheck/test_xcheck_x2b_kipi.py": (8.2, "m"),
    "tests/si_xcheck/test_xcheck_x2c_atlc.py": (1.0, "m"),
    "tests/si_xcheck/test_xcheck_x3_darter.py": (1.0, "m"),
    "tests/si_xcheck/test_xcheck_x4_slot_peec.py": (1.0, "m"),
    "tests/si_xcheck/test_xcheck_x7_prbs.py": (10.3, "m"),
    "tests/test_ac.py": (341.5, "u"),
    "tests/test_ac_edge_mesher.py": (138.9, "u"),
    "tests/test_ac_integration.py": (141.5, "u"),
    "tests/test_ac_panel.py": (61.5, "m"),
    "tests/test_ac_side_by_side_cap.py": (142.8, "m"),
    "tests/test_app_appfix3.py": (12.6, "u"),
    "tests/test_app_badges.py": (7.2, "m"),
    "tests/test_app_cards.py": (40.4, "u"),
    "tests/test_app_fields.py": (188.8, "u"),
    "tests/test_app_guide.py": (21.1, "u"),
    "tests/test_app_ibis_window.py": (4.5, "m"),
    "tests/test_app_labels.py": (7.2, "m"),
    "tests/test_app_layout.py": (7.5, "m"),
    "tests/test_app_logic.py": (7.2, "m"),
    "tests/test_app_mesher.py": (8.7, "m"),
    "tests/test_app_packaged.py": (51.4, "u"),
    "tests/test_app_plots.py": (16.9, "u"),
    "tests/test_app_si_channel.py": (109.8, "w"),
    "tests/test_app_si_frame.py": (35.1, "u"),
    "tests/test_app_si_numbers.py": (107.1, "m"),
    "tests/test_app_si_setup.py": (67.2, "u"),
    "tests/test_app_si_target.py": (31.7, "m"),
    "tests/test_app_si_waves.py": (117.6, "w"),
    "tests/test_app_theme.py": (29.5, "u"),
    "tests/test_app_tolerance_stackup.py": (1.0, "w"),
    "tests/test_app_tree_report.py": (12.6, "u"),
    "tests/test_app_units.py": (13.9, "u"),
    "tests/test_app_verdict.py": (3.5, "m"),
    "tests/test_app_window.py": (40.2, "m"),
    "tests/test_bench_tools.py": (22.3, "m"),
    "tests/test_board_fields.py": (26.7, "m"),
    "tests/test_board_fields_battery.py": (11.9, "m"),
    "tests/test_board_fields_library.py": (8.1, "m"),
    "tests/test_board_fields_models.py": (63.3, "m"),
    "tests/test_board_formats.py": (42.4, "u"),
    "tests/test_bootstrap_triangle.py": (16.1, "m"),
    "tests/test_build_windows_script.py": (1.0, "w"),
    "tests/test_bundle_metadata.py": (1.0, "w"),
    "tests/test_changelog_section.py": (8.0, "m"),
    "tests/test_check_fma.py": (1.0, "w"),
    "tests/test_check_source.py": (1.0, "w"),
    "tests/test_ci.py": (5.0, "m"),
    "tests/test_cli.py": (24.8, "u"),
    "tests/test_cli_ac.py": (21.2, "u"),
    "tests/test_cli_noise.py": (40.2, "m"),
    "tests/test_cli_thermal.py": (28.7, "m"),
    "tests/test_cli_tolerance.py": (23.9, "u"),
    "tests/test_cli_tree.py": (8.3, "m"),
    "tests/test_compare.py": (4.3, "m"),
    "tests/test_compare_summaries.py": (1.0, "m"),
    "tests/test_copper_step.py": (6.2, "u"),
    "tests/test_copper_thickness.py": (1.0, "w"),
    "tests/test_crate_licences.py": (7.2, "m"),
    "tests/test_dc_direct.py": (16.6, "m"),
    "tests/test_degenerate_triangles.py": (1.0, "u"),
    "tests/test_density_default.py": (3.5, "m"),
    "tests/test_density_label.py": (6.5, "m"),
    "tests/test_docs_links.py": (1.0, "m"),
    "tests/test_docs_screenshots_examples_only.py": (1.0, "w"),
    "tests/test_docs_screenshots_focus.py": (3.6, "m"),
    "tests/test_engine.py": (7.7, "w"),
    "tests/test_estimated_draws.py": (2.1, "m"),
    "tests/test_examples.py": (1.0, "w"),
    "tests/test_fast_trim.py": (2.7, "m"),
    "tests/test_field_proposals.py": (4.4, "m"),
    "tests/test_fields.py": (2.6, "m"),
    "tests/test_frozen_one_process.py": (1.0, "m"),
    "tests/test_ground_rise.py": (1.0, "w"),
    "tests/test_ground_terminal.py": (1.7, "m"),
    "tests/test_gui_check_background.py": (24.9, "u"),
    "tests/test_gui_check_cleanup.py": (1.0, "w"),
    "tests/test_hover.py": (1.0, "m"),
    "tests/test_layer_keys.py": (18.7, "u"),
    "tests/test_local_boards.py": (1.0, "m"),
    "tests/test_mcp.py": (46.2, "w"),
    "tests/test_mcp_instructions.py": (1.0, "m"),
    "tests/test_mesh_settings.py": (7.7, "w"),
    "tests/test_mesher_fallback.py": (12.4, "u"),
    "tests/test_mesher_rs.py": (1.0, "m"),
    "tests/test_mesher_segment_recovery.py": (1.8, "u"),
    "tests/test_mesher_selector.py": (87.0, "u"),
    "tests/test_mesher_sliver.py": (1.3, "w"),
    "tests/test_meshing_default.py": (1.0, "w"),
    "tests/test_meshing_pool.py": (3.0, "w"),
    "tests/test_meshing_seam.py": (4.0, "w"),
    "tests/test_noise.py": (110.9, "w"),
    "tests/test_noise_integration.py": (77.0, "w"),
    "tests/test_noise_panel.py": (64.0, "m"),
    "tests/test_part_bodies.py": (1.0, "m"),
    "tests/test_part_dissipation.py": (31.0, "m"),
    "tests/test_picking.py": (1.0, "m"),
    "tests/test_pisetup.py": (1.0, "w"),
    "tests/test_privacy_check.py": (32.7, "w"),
    "tests/test_problems.py": (17.1, "m"),
    "tests/test_project.py": (1.0, "m"),
    "tests/test_project_editing.py": (2.1, "w"),
    "tests/test_rail_panel_input.py": (17.1, "m"),
    "tests/test_regulator_heat.py": (4.3, "m"),
    "tests/test_release_workflow.py": (1.0, "w"),
    "tests/test_report.py": (83.0, "w"),
    "tests/test_report_hover.py": (3.3, "w"),
    "tests/test_report_theme.py": (39.6, "w"),
    "tests/test_revisions.py": (23.6, "u"),
    "tests/test_service.py": (28.4, "u"),
    "tests/test_settings_isolation.py": (2.1, "w"),
    "tests/test_si_bench.py": (15.8, "w"),
    "tests/test_si_build.py": (168.6, "u"),
    "tests/test_si_channel.py": (1.0, "w"),
    "tests/test_si_cli.py": (758.8, "u"),
    "tests/test_si_discontinuities.py": (18.3, "w"),
    "tests/test_si_export.py": (141.4, "u"),
    "tests/test_si_extract.py": (531.9, "w"),
    "tests/test_si_extract_cancel.py": (3.3, "w"),
    "tests/test_si_extract_progress.py": (9.0, "w"),
    "tests/test_si_ibis_assembly.py": (19.0, "u"),
    "tests/test_si_ibis_driver.py": (65.5, "u"),
    "tests/test_si_ibis_inspect.py": (19.9, "u"),
    "tests/test_si_ibis_library.py": (23.4, "u"),
    "tests/test_si_ibis_parser.py": (7.6, "u"),
    "tests/test_si_ibis_production.py": (167.1, "u"),
    "tests/test_si_ibis_truth.py": (10.4, "u"),
    "tests/test_si_loss.py": (22.5, "u"),
    "tests/test_si_love_disk.py": (1.0, "u"),
    "tests/test_si_measure.py": (8.6, "u"),
    "tests/test_si_mesher_panic.py": (55.5, "u"),
    "tests/test_si_mtl.py": (10.5, "m"),
    "tests/test_si_newton.py": (15.4, "m"),
    "tests/test_si_ngspice_oracle.py": (22.8, "w"),
    "tests/test_si_plots.py": (90.2, "w"),
    "tests/test_si_project.py": (15.5, "u"),
    "tests/test_si_refs.py": (26.3, "w"),
    "tests/test_si_report.py": (47.6, "u"),
    "tests/test_si_sections.py": (44.0, "w"),
    "tests/test_si_sections_batch.py": (444.4, "w"),
    "tests/test_si_sectmerge.py": (413.6, "u"),
    "tests/test_si_service.py": (232.3, "u"),
    "tests/test_si_service_inmemory.py": (61.7, "w"),
    "tests/test_si_simple.py": (15.8, "w"),
    "tests/test_si_solve.py": (134.6, "w"),
    "tests/test_si_stackup.py": (1.0, "w"),
    "tests/test_si_stimulus.py": (38.7, "u"),
    "tests/test_si_sweep.py": (411.5, "u"),
    "tests/test_si_target.py": (286.6, "u"),
    "tests/test_si_tline.py": (37.0, "u"),
    "tests/test_si_topology.py": (1.5, "w"),
    "tests/test_si_transient_core.py": (23.2, "w"),
    "tests/test_si_validation_table.py": (2.0, "w"),
    "tests/test_si_variants.py": (291.5, "u"),
    "tests/test_si_verdicts.py": (4.8, "w"),
    "tests/test_si_xsection_accuracy.py": (60.5, "u"),
    "tests/test_si_xsection_core.py": (21.8, "u"),
    "tests/test_solve_tree.py": (5.2, "w"),
    "tests/test_superlu_order.py": (46.2, "u"),
    "tests/test_thermal.py": (25.4, "m"),
    "tests/test_thermal_estimate.py": (7.5, "u"),
    "tests/test_thermal_integration.py": (4.6, "w"),
    "tests/test_thermal_panel.py": (104.9, "u"),
    "tests/test_thermal_transient.py": (3.4, "m"),
    "tests/test_thermal_transient_integration.py": (38.0, "m"),
    "tests/test_thermal_transient_project.py": (1.0, "m"),
    "tests/test_tolerance.py": (30.2, "u"),
    "tests/test_tolerance_integration.py": (46.1, "u"),
    "tests/test_tolerance_panel.py": (32.4, "m"),
    "tests/test_tree.py": (8.9, "u"),
    "tests/test_tree_ratings.py": (6.0, "w"),
    "tests/test_tree_reference.py": (11.9, "w"),
    "tests/test_tree_report_groups.py": (1.1, "w"),
    "tests/test_tree_shared_ground.py": (2.4, "w"),
    "tests/test_tree_split.py": (1.0, "u"),
    "tests/test_tree_summary_net_rail.py": (4.2, "u"),
    "tests/test_triangle_standin.py": (3.0, "u"),
    "tests/test_verdicts.py": (13.1, "m"),
    "tests/test_version_consistency.py": (1.0, "m"),
    "tests/test_wheels_workflow.py": (1.7, "u"),
    "tests/test_workflows.py": (4.7, "u"),
    "tests/test_zone_seams.py": (44.0, "u"),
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
