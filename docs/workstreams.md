# Workstreams

How the work was split, agreed with the owner (started 2026-11-24, brought up to date for
0.5.1). All five streams are done. What comes next is in
[the road to 1.0](superpowers/plans/2026-11-30-road-to-1.0.md).

## Decisions taken

- Coppernicus is GPL-3.0-or-later. It reuses KiPI's engine as a dependency pinned to v1.0.2,
  and only `src/coppernicus/engine/` imports KiPI.
- It is distributed free on GitHub. The repository is public since 2026-11-24, recreated with a
  clean history; the earlier private repository is kept as `Coppernicus-private`. Commits use
  the GitHub no-reply address (repo-local git config). Nothing about real boards or the owner's
  employer goes into the repository, commit messages included.
- Real boards live only in the git-ignored `boards_local/`. Nothing board-derived is committed.
- The agent interface is an MCP server (stdio) on an engine-independent service layer, plus
  CLI `--json`. No HTTP API. See `docs/agent-interface-brief.md`.
- Meshing: Coppernicus's own mesher (rust, `coppermesh` on PyPI) is the default. Triangle, KiPI's
  mesher, is optional: a source install gets it through `uv`, the packaged app downloads it only
  when it is chosen ([install.md](install.md#the-triangle-mesher)). The request to Triangle's
  author for a permission was dropped.
- Release files (the macOS `.dmg`, the Windows `.zip` and `SHA256SUMS.txt`) are attached to
  GitHub releases from 0.5.1 on; earlier releases have none. The release notes are the version's
  section of `CHANGELOG.md`.

## Roles

- **Coordinator:** the original planning session. It reviewed, merged to `main`, pushed, and
  dispatched the work of the other streams.
- **WS1:** a background subagent of the coordinator.
- **WS2, then WS3:** a second interactive Claude session on this folder, in its own worktree.

## WS1: agent interface and automation (done)

- `src/coppernicus/service/`: a `Session` with boards and results by id, and an LRU bound on
  result arrays that keeps summaries (8 results / 2 GB).
- The MCP server (`coppernicus mcp`), 22 tools, as `src/coppernicus/mcp_server.py` registers
  them: `open_board`, `list_nets`, `net_parts`, `board_fields`, `solve_rail`, `get_problems`,
  `render_map`, `probe`, `cut_current`, `compare_results`, `solve_project`, `solve_tree`,
  `solve_ac`, `solve_noise`, `solve_tolerance`, `solve_thermal_transient`, `compare_revisions`, `copper_step`,
  `propose_fields`, `read_project`, `write_project`, `report`. It is registered in a real host
  (Claude Code); the guide for agents is [agents.md](agents.md).
- `--json` on the commands, one unit-keyed summary format.
- The interactive offline HTML report ([html-report.md](html-report.md)).
- The GitHub Action (`action.yml`, [ci.md](ci.md)) and the repository's own tests on Ubuntu,
  macOS and Windows, all required.
- Sources and loads defined in KiCad footprint fields
  ([kicad-fields.md](kicad-fields.md)).

## WS2: GUI (done)

Pad picking, drop isolines and current arrows, the voltage between two picked points, the hover
readout, rails marked by hand, before/after comparison, drop breakdown, report export, default
load names and the macOS menu name. The Part A hand-over is done.

## WS3: KiPI's other analyses (done)

1. power tree and ground return;
2. electro-thermal (board temperature);
3. AC PDN impedance;
4. coupled noise and DC-DC ripple;
5. tolerance stack-up per load.

Each is exposed in the CLI, the MCP server, the Action and the app, with a synthetic example in
`examples/`.

## WS4: distribution and quality (done)

- Packaging: a macOS `.dmg` (Apple silicon) and a Windows `.zip`, built by the release
  workflow ([install.md](install.md)). The macOS app was tried; the Windows app is built and
  smoke-tested by CI and not tried on a real Windows computer yet.
- Triangle: the permission request is dropped; Coppernicus's own mesher is the default
  ([mesher.md](mesher.md)).
- Efficiency: SuperLU's symmetric ordering, a direct DC solve up to 400,000 unknowns and a
  faster board opening ([technical.md](technical.md#physics)).
- GitHub Actions CI for the repository's own tests (synthetic boards only).

## WS5: documentation and the local launcher (done)

- Screenshots come only from synthetic boards, made by `tools/make_docs_screenshots.py`.
- The README is the quick guide; each feature has a page in `docs/`; `docs/agents.md` and the
  skill in `skills/` cover the agents' side.
- After every merge: pytest on `main`, then one start through the local launcher
  (`tools/make_mac_launcher.sh`), then check `~/Library/Logs/Coppernicus/launcher.log`.

## Rules the streams worked by

- Changes to `engine/`, `project.py` and `results.py` are additive and backward compatible.
- `uv run pytest` and `uv run ruff check src tests examples` clean before a hand-over.
- No real board data. Commits end with the `Co-Authored-By` line.
