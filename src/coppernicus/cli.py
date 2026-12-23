"""Command line.

    coppernicus                         open the app
    coppernicus gui [BOARD|PROJECT] [--solve NET] [--field drop|voltage|current]
    coppernicus nets BOARD [--all] [--json]   power and ground nets (all nets with --all)
    coppernicus parts BOARD NET [--json]      parts and pins on a net (to write sources and loads)
    coppernicus solve PROJECT [--out DIR] [--rail NET ...] [--no-maps] [--top N] [--json]
                              [--html [PATH]] [--open] [--no-board-fields]
    coppernicus solve PROJECT --tree [--out DIR] [--top N] [--json] [--html [PATH]] [--open]
                                                the whole power tree
    coppernicus solve PROJECT --thermal [--out DIR] [--top N] [--json]   power tree with board temperature
    coppernicus solve PROJECT --tree --probe LAYER@X,Y [--probe ...]     the group, voltage and drop
                                                at points of the tree (mm, KiCad frame)
    coppernicus solve PROJECT --tree --reference PART|REF.PAD[,...]      the voltages shown from 0 V
                                                at a part's ground pins or at pads (verdicts unchanged)
    coppernicus fields BOARD [--json]          the KiCad footprint fields (PI_*) of a board
    coppernicus mcp [--out DIR]               MCP server for AI agents, over stdio
    coppernicus ac PROJECT [--rail NET ...] [--out DIR] [--json]   AC PDN impedance |Z|(f) (CSV + PNG)
    coppernicus noise PROJECT [--aggressor NAME ...] [--out DIR] [--json]   DC-DC ripple and coupled noise
    coppernicus tolerance PROJECT [--skip-ac] [--skip-noise] [--out DIR] [--json] [--html [PATH]]
                                                each load's tolerance stack-up
    coppernicus thermal-transient PROJECT [--timeline NAME ...] [--dt S] [--out DIR] [--no-maps]
                              [--top N] [--json] [--html [PATH]] [--confirm-large] [-v]
                                                the board's temperature over time, per timeline
    coppernicus si propose BOARD (--net NET | --driver REF.PIN) [--window-mm W] [--json]
                                                an SI channel proposal and the project entry to paste
    coppernicus si extract PROJECT [--channel NAME ...] [--out DIR] [--workers N] [--json] [-v]
                                                the SI channels' line constants and their accuracy
    coppernicus si solve PROJECT [--channel NAME ...] [--out DIR] [--workers N] [--json]
                             [--html [PATH]] [--csv PATH] [--confirm-large] [-v]
                                                the SI channels' waveforms, measured and judged
    coppernicus si export PROJECT --spice PATH [--channel NAME | --group NAME | --pair NAME]
                              [--corner NAME] [--workers N]
                              [--confirm-large] [--json] [-v]
                                                a channel's circuit as an ngspice netlist
    coppernicus si crosstalk PROJECT [--group NAME] [--find-only] [--quick | --super-quick] [--json]
                             [--out DIR] [--workers N] [--html [PATH]] [--confirm-large] [-v]
                                                the noise coupled into each victim line
    coppernicus si pair PROJECT [--pair NAME] [--extract-only] [--quick | --super-quick] [--json]
                             [--out DIR] [--workers N] [--html [PATH]] [--confirm-large] [-v]
                                                differential pairs: Zdiff, Zcm, skew, waveforms
    coppernicus si sweep PROJECT [--channel NAME] [--kind KIND ...] [--out DIR] [--workers N] [--json]
                             [--html [PATH]] [--csv PATH] [--confirm-large] [-v]
                                                a channel solved per sweep value, compared

``solve``, ``ac``, ``noise``, ``tolerance`` and ``thermal-transient`` take ``--mesher NAME``:
``rust`` (the default, Coppernicus's coppermesh) or ``triangle`` (KiPI's own meshing). It wins over the
project's ``settings.mesher``; every summary records the mesher in ``mesher``. With neither set and the
rust mesher not installed here, the command meshes with Triangle and its summary says so in
``warnings``; a mesher that is named and cannot run here is an error (``mesher_unavailable``).
In the packaged app, ``--mesher triangle`` first downloads Triangle when it is not there yet.

``solve`` exits with 0 when every rail solved and no user limit was exceeded (or none was
set), 1 when a limit was exceeded, 3 when a limit that was set could not judge something (a
% limit on a 0 V net, a limit of the wrong kind, a rail not solved), 2 on an error (missing
file, invalid project file, part not on the net, no copper path...). Precedence: 2, 1, 3, 0.
It writes ``<project>_summary.json`` into the output folder: the same
document ``--json`` prints. ``--html`` also writes an offline, interactive HTML report.

``thermal-transient`` solves the project's ``thermal: transient:`` block and exits as ``solve``: 1 when a
limit the user set there (``limits: max_board_c, max_part_c``) was exceeded, 3 when one could not be
judged (the time-step error reaches it, a state is too short for the step, a load is not reached...).
Its estimate is printed first; over this machine's memory it solves nothing without ``--confirm-large``.

``si`` (signal integrity, 0.6) calls only the service (``coppernicus.service.si``), as the MCP
server will. ``si propose`` exits with 0 (its document says when the channel is blocked or
ambiguous), 2 on an error. ``si extract`` judges each section's Z0, with its estimated extraction
error, against the channel's ``limits: {z0_min_ohm, z0_max_ohm}``: 0 every judged section inside
them (or no Z0 limit set: nothing judged), 1 a section's band outside them, 3 a section with a
limit not judged (across a limit, no reference, no reliable estimate...) or, at the accuracy target,
a driver whose IBIS file is not in the IBIS library or cannot be used (nothing is extracted), 2 on
an error, a blocked channel included (an unconfirmed reference net or series value, a series value
whose board Value changed since it was confirmed, an engine error while it was solved: that channel
is not extracted, the others are; with ``--json`` the full document is printed, each blocked
channel's entry carrying its error); precedence 2, 1, 3, 0. Short stretches are listed, never
judged; the extraction's
accuracy is reported, never a fail. It meshes with the rust mesher only (no ``--mesher``).
``si solve`` runs each channel's transient (Task 2.6) and judges its receivers against their
thresholds and the channel's limits, with its Z0 sections as ``si extract`` judges them: 0 every
judged item passed, 1 a limit or threshold failed, 3 an item not judged (a receiver without
thresholds, an edge that has not arrived or settled in its window, a limit held back, an IBIS model
whose file is not in the IBIS library...), 2 on an error or a blocked channel (one that cannot be
simulated, an IBIS model, package or buffer the file does not give, a run beyond this machine's memory
or the run budget's steps without ``--confirm-large``); precedence 2, 1, 3, 0. A channel with an IBIS
end runs at its driver's corners (typ, min and max by default; ``si export --corner`` names one).
The time step's accuracy is reported, never a fail. It writes ``<project>_si_solve.json``
(the document ``--json`` prints) and, per channel, the waveforms' CSV and PNG and the Z0 profile PNG;
``--csv`` writes the verdict table (a ``.csv`` file) and ``--html`` an offline report (a ``.html`` or
``.htm`` file), both checked before the solve. ``si export --spice PATH`` writes one
channel's built circuit (``--channel``, needed when the project has several; ``--corner``, default
typ for a channel with an IBIS end, nominal otherwise) as an ngspice netlist at its accepted step (Task
2.7): element lines, ``.tran`` and ``.end`` only, never ``.control``, ``shell`` or ``.include``;
Coppernicus never runs it. Exit 0, or 2 on an error (a path not ending in .cir, .sp or .spice, a corner
the channel does not have, a blocked channel, an IBIS model not in the library: no netlist can be
written without it...). ``si sweep`` solves one
channel (``--channel``, needed when the project has several) once per sweep value (Task 3.6, D9):
the nominal channel, then each kind the project defines for it (or each ``--kind``: ``corners``,
``series_r_ohm``, ``buffers``, ``c_load_f``, ``stackup_variants``), one kind at a time, each run of a
channel with an IBIS end over its corners (``corners``, the default kind of such a channel, adds no
run: the nominal compared across its corners). Its estimate is printed in parts: the extractions
before any (cuts to solve, at most), then the transients once every run is built (grid steps
expected and worst case; a revised total when the first run halves its step); each run is checked
as ``si solve`` checks a channel once it is built (beyond this machine's memory or the run budget's
steps it needs ``--confirm-large``), the totals never. Exit codes as ``si solve``'s over every run
(a run that failed is 2, the others kept; a cancel after a finished run keeps the finished runs,
2; 3 when the channel's IBIS model file is not in the IBIS library: nothing is swept); it writes
``<project>_<channel>_si_sweep.json`` (the document ``--json`` prints), the comparison CSV, every run's
waveforms and one overlay PNG per kind; ``--csv`` the verdict table with a run column, ``--html`` the
offline report.

``si ibis import FILE [--json]`` copies a .ibs (with the .pkg its [Package Model] names) or a .pkg
file into the user's IBIS library after reading it; ``si ibis list [--library] [--json]`` shows the
library's folder (made or not) and files; ``si ibis library [--set FOLDER | --reset] [--json]`` shows
the folder and where it comes from, or sets or removes the folder setting first; ``si ibis inspect
FILE [--sha256 SHA] [--json]`` lists what Coppernicus reads and uses of a .ibs or .pkg file (a path,
or the name of a library file): every keyword used or ignored with the reason, the models, each pin's
package, the limits hit (``coppernicus.service.ibis``, ``coppernicus.ibis_library``). Each exits 0, or 2
on an error.

With ``--json`` a command prints one JSON document on stdout (the data the MCP tools
return, units in every key name) and nothing else; an error is printed as
``{"error": {"code", "message", "hint"}}`` with exit code 2. Progress (``-v``) goes to stderr.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import traceback
from pathlib import Path
from typing import Dict, List, Optional

from coppernicus import __version__

EXIT_OK, EXIT_LIMIT, EXIT_ERROR, EXIT_NOT_JUDGED = 0, 1, 2, 3
MESHER_HELP = ("the mesher: rust (the default) or triangle (KiPI's own); wins over the project's "
               "settings.mesher")
EXIT_CODES = ("exit codes: 0 no limit exceeded (or none set), 1 a limit exceeded, 3 a limit that "
              "was set could not judge something (listed as NOT JUDGED), 2 an error; "
              "precedence 2, 1, 3, 0")
SI_SOLVE_EXIT_CODES = ("exit codes: 0 every judged item passed, 1 a limit or threshold failed, 3 an item "
                       "not judged (a receiver without thresholds, an edge not arrived or not settled in its "
                       "window, a limit held back), 2 an error or a blocked channel; precedence 2, 1, 3, 0. "
                       "The time step's accuracy is reported, never a fail.")
# ``si extract`` (Task 1.8's fix round, module docstring): Z0 judged with its estimate band against the
# channel's limits; the extraction's accuracy is reported, never a fail.
SI_EXTRACT_EXIT_CODES = ("exit codes: 0 every judged section's Z0 band inside the channel's limits (or no "
                         "Z0 limit set: nothing judged), 1 a section's band outside them, 3 a section with a "
                         "limit not judged (across a limit, no reference, no reliable estimate), 2 an error "
                         "or a blocked channel; precedence 2, 1, 3, 0. The extraction's accuracy is "
                         "reported, never a fail.")


def _exit_for(doc) -> int:
    """The exit code of a solve document: 1 when a limit is exceeded, else 3 when a limit
    that was set could not judge something (its ``not_judged`` list), else 0. With no limit
    at all, 0: nothing to judge is not an error."""
    if doc.get("verdict") == "fail":
        return EXIT_LIMIT
    return EXIT_NOT_JUDGED if doc.get("not_judged") else EXIT_OK


def _exit_for_si(doc) -> int:
    """``si extract``'s exit code: 2 when a channel was blocked (the run's verdict ``error``), else
    as :func:`_exit_for` (precedence 2, 1, 3, 0)."""
    return EXIT_ERROR if doc.get("verdict") == "error" else _exit_for(doc)


def _print_json(doc) -> None:
    print(json.dumps(doc, indent=1, ensure_ascii=False, allow_nan=False))


def _run_json(fn) -> int:
    """Run ``fn() -> (document, exit code)`` and print the document, or the error, as JSON."""
    from coppernicus.service import ServiceError
    try:
        doc, code = fn()
    except ServiceError as e:
        _print_json({"error": e.to_dict()})
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERROR
    _print_json(doc)
    return code


def _json_nets(args) -> int:
    from coppernicus.service import Session

    def run():
        session = Session()
        board = session.open_board(args.board)
        doc = session.list_nets(board["board_id"], kind="all" if args.all else "power_or_ground",
                                limit=1_000_000)
        return {"board": board, **doc}, EXIT_OK
    return _run_json(run)


def _json_parts(args) -> int:
    from coppernicus.service import Session

    def run():
        from coppernicus.service import ServiceError
        session = Session()
        board = session.open_board(args.board)
        doc = session.net_parts(board["board_id"], args.net)
        if not doc["parts"]:                       # as the human-readable command: exit 2
            raise ServiceError("no_parts_on_net", f"No parts on net {args.net!r}",
                               "sources and loads must be parts with pads on the net")
        return {"board": board, **doc}, EXIT_OK
    return _run_json(run)



def _cmd_fields(args) -> int:
    """``fields BOARD``: the KiCad footprint fields (PI_*) of a board and the rails they make,
    each value with the field it came from. Nothing is solved."""
    from coppernicus.service import ServiceError, Session

    if args.propose:
        return _propose_fields(args)

    def run():
        session = Session()
        board = session.open_board(args.board)
        return {"board": board, **session.board_fields(board["board_id"])}, EXIT_OK
    if args.json:
        return _run_json(run)
    try:
        doc, _ = run()
    except ServiceError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERROR
    if not doc["fields"]:
        print(f"{doc['board']['name']}: no footprint has PI_* fields")
        return EXIT_OK
    for part in doc["fields"]:
        print(f"  {part['ref']:8s} " + "  ".join(f"{k}={v}" for k, v in part["fields"].items()))
    for rail in doc["rails"]:
        print(f"Rail {rail['net']}" + ("" if rail["complete"] else f": {rail['missing']}"))
        if rail["note"]:
            print(f"  {rail['note']}")
        for warning in rail.get("warnings", []):
            print(f"  warning: {warning}")
    for link in doc["links"]:
        print(f"Link {link['ref']} {link['resistance_ohm']:g} Ω between {link['net_a']} and "
              f"{link['net_b']} ({link['from']})")
    for cap in doc.get("capacitors", []):
        print(f"Capacitor {cap['ref']}: " + (cap["summary"] if cap["complete"] else
                                             f"no model: {cap['missing']}"))
    for part in doc.get("part_tolerances", []):
        print(f"Part {part['ref']}: " + "  ".join(f"{k}={v}" for k, v in part["fields"].items())
              + f" ({part['note']})")
    return EXIT_OK


def _propose_fields(args) -> int:
    """``fields --propose PROJECT``: the PI_* field text to paste into KiCad, part by part."""
    from coppernicus.service import ServiceError, Session

    def run():
        return Session().propose_fields(project_path=args.board), EXIT_OK
    if args.json:
        return _run_json(run)
    try:
        doc, _ = run()
    except ServiceError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERROR
    for part in doc["parts"]:
        print(part["ref"])
        for where, key in (("library symbol:    ", "library_symbol"),
                           ("schematic instance:", "schematic_instance")):
            if part[key]:
                print(f"  {where} " + "  ".join(f"{k}={v}" for k, v in part[key].items()))
    for n in doc["not_expressed"]:
        where = " ".join(x for x in (n["rail"] and f"rail {n['rail']}", n["part"]) if x)
        print(f"not expressed ({where}): {n['what']}; {n['reason']}")
    for a in doc["assumptions"]:
        print(f"note: {a}")
    return EXIT_OK


def _cmd_nets(args) -> int:
    if args.json:
        return _json_nets(args)
    from coppernicus.engine import Board
    board = Board.open(args.board)
    nets = board.nets() if args.all else board.power_nets()
    names = {lid.id: lid.name for lid in board.layers()}
    print(f"{board.name}: {len(board.nets())} nets, {len(board.layers())} copper layers")
    for n in nets:
        layers = ", ".join(names[i] for i in board.net_layers(n))
        print(f"  {n:28s} {board.net_kind(n):7s} {layers}")
    _print_board_warnings(board)
    return EXIT_OK


def _cmd_parts(args) -> int:
    if args.json:
        return _json_parts(args)
    from coppernicus.engine import Board
    board = Board.open(args.board)
    parts = board.parts_on_net(args.net)
    if not parts:
        print(f"No parts on net {args.net!r}", file=sys.stderr)
        return EXIT_ERROR
    print(f"{args.net}: {len(parts)} parts")
    for p in parts:
        pins = ", ".join(p.pins[:16]) + (f" … ({len(p.pins)} pins)" if len(p.pins) > 16 else "")
        print(f"  {p.ref:8s} {p.value[:24]:24s} pins {pins}")
    ties = [t for t in board.net_ties() if args.net in (t.net_a, t.net_b)]
    for t in ties:
        print(f"  net tie {t.ref}: {t.net_a} ↔ {t.net_b} (solved as a short)")
    return EXIT_OK


def _print_board_warnings(board):
    for w in board.warnings:
        print(f"  board warning: {w}")


def _cmd_solve(args) -> int:
    """Solve a project through the service layer. The human report (or, with ``--json``, the
    JSON document) goes to stdout; the same document is written to ``*_summary.json``; with
    ``--html`` an offline report is written too, rail by rail, so only one rail's full result
    is in memory at a time."""
    from coppernicus.maps import safe_file_name
    from coppernicus.problems import find_problems
    from coppernicus.service import ServiceError, Session

    if getattr(args, "probe", None):
        return _fail(args, "invalid_input", "--probe reads the power tree: add --tree",
                     "coppernicus solve PROJECT --tree --probe LAYER@X,Y")
    if getattr(args, "reference", None):
        return _fail(args, "invalid_input", "--reference shows the power tree from another 0 V: add --tree",
                     "coppernicus solve PROJECT --tree --reference U1")
    quiet = args.json
    stem = safe_file_name(Path(args.project).stem)
    out_dir = Path(args.out) if args.out else Path(args.project).resolve().parent / "results"
    html_path = None
    if args.html is not None or args.open:
        html_path = Path(args.html) if args.html else out_dir / f"{stem}_report.html"
    session = Session(out_dir=out_dir, max_results=1)        # one rail's arrays at a time
    report = {}
    said: list = []                     # the board's warnings, printed once at the top

    def on_board(info, n_rails, n_layers):
        if not quiet:
            print(f"Board: {info['name']} ({len(info['layers'])} copper layers)")
            for w in info["warnings"]:
                print(f"  board warning: {w}")
            said.extend(info["warnings"])
        if html_path is not None:
            from coppernicus.report import ReportBuilder
            report["builder"] = ReportBuilder(
                title=f"Coppernicus report: {Path(args.project).name}", board_name=info["name"],
                outline=session.board_outline(info["board_id"]), project=Path(args.project).name,
                expected_layers=n_layers, top=max(args.top, 10))

    def on_rail(rid, summary):
        res, problems = session.rail_result(rid), session.rail_problems(rid)
        if not quiet:
            _print_rail(res, problems, skip=said)
            for u in summary.get("not_judged", []):
                print(f"  NOT JUDGED {u['item']} ({u['limit']}): {u['reason']}")
            for m in summary.get("maps", []):
                print(f"    map: {m}")
        builder = report.get("builder")
        if builder is not None:
            if not builder.settings:
                builder.settings = dict(summary.get("settings", {}))
            limits = session.rail_limits(rid)
            builder.add_rail(res, limits, find_problems(res, limits, top=builder.top),
                             estimated=session.rail_estimated(rid))

    stream = sys.stderr if quiet else sys.stdout       # with --json, stdout is only the document

    def progress(message):
        print(f"    … {message}", file=stream)
    try:
        doc = session.solve_project(args.project, rails=args.rail, top=args.top,
                                    maps_dir=None if args.no_maps else out_dir, stop_on_error=True,
                                    progress=progress if args.verbose else None,
                                    on_rail=on_rail, on_board=on_board,
                                    use_board_fields=False if args.no_board_fields else None,
                                    mesher=None if args.mesher_fallback else args.mesher_name)
    except ServiceError as e:
        if quiet:
            _print_json({"error": e.to_dict()})
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERROR
    out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = out_dir / f"{stem}_summary.json"
    doc["summary_file"] = summary_path.as_posix()      # "/" in the document on every system
    size_warning = None
    if "builder" in report:
        doc["report_file"] = report["builder"].write(html_path).as_posix()
        size_warning = report["builder"].size_warning(html_path)
        if size_warning:
            doc["warnings"].append(size_warning)
    summary_path.write_text(json.dumps(doc, indent=1, ensure_ascii=False, allow_nan=False),
                            encoding="utf-8")
    if quiet:
        _print_json(doc)
    else:
        for rail in doc["rails"]:
            if "skipped" in rail:
                print(f"\nRail {rail['net']}: skipped. {rail['skipped']['message']}; "
                      f"{rail['skipped']['hint']}.")
                for u in rail.get("not_judged", []):
                    print(f"  NOT JUDGED {u['item']} ({u['limit']}): {u['reason']}")
        for u in doc.get("not_judged", []):
            if not u.get("rail"):                  # of the board, not of a rail (its temperature)
                print(f"NOT JUDGED {u['item']} ({u['limit']}): {u['reason']}")
        print(f"Summary: {summary_path}")
        if "report_file" in doc:
            print(f"Report: {doc['report_file']}")
        if size_warning:
            print(f"warning: {size_warning}")
    if args.open and "report_file" in doc:
        import webbrowser
        webbrowser.open(Path(doc["report_file"]).resolve().as_uri())
    return _exit_for(doc)


def _probe_point(text: str):
    """``--probe LAYER@X,Y`` as (layer, x_mm, y_mm); ValueError saying the form otherwise."""
    layer, at, xy = text.strip().rpartition("@")
    parts = xy.split(",")
    try:
        x, y = (float(v) for v in parts) if at and layer and len(parts) == 2 else (None, None)
    except ValueError:
        x = y = None
    if x is None or not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError(f"--probe {text!r}: give LAYER@X,Y (mm), e.g. B.Cu@97.5,1.0")
    return layer.strip(), x, y


def _cmd_solve_tree(args) -> int:
    """``solve --tree``: every rail and ground of the project solved together (regulator input
    currents, ground return). Prints the VRM, load and group tables, or with ``--json`` the
    :func:`coppernicus.power_tree.tree_summary` document, which is also written to
    ``<project>_tree_summary.json``. Exit codes as ``solve``."""
    from coppernicus import board_fields
    from coppernicus.engine import Board, EngineError
    from coppernicus.engine.kicad_fields import read_board_fields
    from coppernicus.engine.meshing.session import stamp
    from coppernicus.engine.tree import solve_project_tree, tree_reference
    from coppernicus.maps import safe_file_name, safe_name
    from coppernicus.power_tree import rating_origins, tree_summary, tree_text
    from coppernicus.project import REFERENCE_FORM, Project, ProjectError, reference_from_text
    from coppernicus.service.session import FIELD_HINT

    quiet = args.json

    def fail(code, message, hint=""):
        if quiet:
            _print_json({"error": {"code": code, "message": message, "hint": hint}})
        print(f"error: {message}", file=sys.stderr)
        return EXIT_ERROR
    if args.rail:
        return fail("invalid_input", "--tree solves the whole project: --rail does not apply to it",
                    "leave groups out with engine_options: excluded_nets")
    try:                                  # --probe LAYER@X,Y: checked before anything is solved
        probes = [_probe_point(text) for text in getattr(args, "probe", None) or ()]
    except ValueError as e:
        return fail("invalid_input", str(e), "a point is LAYER@X,Y in mm, KiCad's frame: B.Cu@97.5,1.0")
    try:                                  # --reference: its form, before anything is solved
        spec = reference_from_text(args.reference) if getattr(args, "reference", None) else None
    except ValueError as e:
        return fail("invalid_input", str(e), "--reference U1 (U1's ground pins) or --reference "
                    "R12.2,NT1.* (pads); in the project file: " + REFERENCE_FORM)
    if not Path(args.project).is_file():
        return fail("file_not_found", f"No such file: {args.project}")
    try:
        project = Project.load(args.project)
        board = Board.open(project.board_path())
    except (OSError, ProjectError) as e:
        return fail("invalid_project", str(e))
    except EngineError as e:
        return fail("board_unreadable", str(e))
    layers = [lay.name for lay in board.layers()]
    unknown = [layer for layer, _, _ in probes if layer not in layers]
    if unknown:
        return fail("invalid_input", f"--probe: no copper layer {unknown[0]!r} on this board",
                    f"copper layers: {', '.join(layers)}")
    try:                                  # the KiCad footprint fields, as Session.solve_tree
        merged = board_fields.apply(project, lambda: read_board_fields(board.path),
                                    False if args.no_board_fields else None,
                                    ties=[(t.net_a, t.net_b) for t in board.net_ties()])
    except (board_fields.FieldError, EngineError) as e:
        return fail("invalid_board_field", str(e), FIELD_HINT)
    project = merged.project
    stream = sys.stderr if quiet else sys.stdout
    estimate = None
    if args.thermal or project.thermal.enabled:   # warn before a heavy electro-thermal solve
        from coppernicus.service.session import thermal_estimate
        estimate = thermal_estimate(board, project.thermal)
        print(f"Board temperature: {estimate['text']}", file=stream, flush=True)
        if estimate["exceeds_memory"]:
            print("warning: the board temperature's model could exceed this machine's memory; "
                  "a coarser grid (thermal: grid_mm) lowers it", file=sys.stderr, flush=True)
    try:
        tree = solve_project_tree(board, project, progress=(
            (lambda m: print(f"    … {m}", file=stream)) if args.verbose else None),
            thermal=True if args.thermal else None)
    except EngineError as e:
        return fail("solve_failed", str(e), "fix the project file or the KiCad fields (PI_GND, "
                    "PI_INPUT, PI_LINK...), then solve again")
    merged.annotate(tree)
    rating_origins(tree, merged)          # where each regulator's rating was written
    spec = spec if spec is not None else project.tree_reference
    if spec is not None:                  # where its voltages are shown from (S2): a display shift
        try:
            tree.reference = tree_reference(board, tree, spec)
        except EngineError as e:
            where = "--reference" if getattr(args, "reference", None) else "the project's tree: reference"
            return fail("invalid_input", str(e), f"fix {where}: {REFERENCE_FORM}")
    doc = tree_summary(tree, top=args.top)        # with each VRM's I max, the rating judged
    if estimate is not None:
        doc["thermal_estimate"] = estimate
    stamp(doc, args.mesher_name, args.mesher_fallback)
    out_dir = Path(args.out) if args.out else Path(args.project).resolve().parent / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = safe_file_name(Path(args.project).stem)   # as ac, noise, tolerance: "demo-thermal" kept
    summary_path = out_dir / f"{stem}_tree_summary.json"
    maps = [] if tree.thermal is None or args.no_maps else tree.thermal.maps   # board temperature
    pngs = [out_dir / f"{stem}_temperature_{safe_name(m.layer_name)}.png" for m in maps]
    for m, png in zip(maps, pngs):
        from coppernicus.temperature import write_png
        write_png(tree.thermal, m.layer_name, png, board.outline())
    if pngs:                                   # as the per-rail document's "maps"
        doc["maps"] = [png.as_posix() for png in pngs]
    if probes:                                 # the readouts, only when asked for
        from coppernicus.service.session import probe_tree
        cache: dict = {}
        doc["probes"] = [probe_tree(tree, layer, x, y, cache) for layer, x, y in probes]
    if args.html is not None or args.open:     # one page: every group, the VRM and load tables
        from coppernicus.report import write_tree_report
        html_path = (Path(args.html) if args.html else
                     out_dir / f"{stem}_tree_report.html")
        doc["report_file"] = write_tree_report(
            tree, doc, html_path, outline=board.outline(), board_name=board.name,
            project=Path(args.project).name, top=max(args.top, 10),
            settings={**vars(project.settings), "mesher": args.mesher_name}).as_posix()
    doc["summary_file"] = summary_path.as_posix()      # "/" in the document on every system
    summary_path.write_text(json.dumps(doc, indent=1, ensure_ascii=False, allow_nan=False),
                            encoding="utf-8")
    if quiet:
        _print_json(doc)
    else:
        print(f"Board: {board.name} · power tree: {len(tree.groups)} groups solved "
              f"in {tree.stats['seconds']:.1f} s")
        print("\n".join(tree_text(doc, split=getattr(args, "split", False))))
        if probes:
            from coppernicus.service.session import probe_text
            print("\n".join(probe_text(p, doc.get("reference")) for p in doc["probes"]))
        print("".join(f"Map: {png}\n" for png in pngs) + f"Summary: {summary_path}")
        if "report_file" in doc:
            print(f"Report: {doc['report_file']}")
    if args.open and "report_file" in doc:
        import webbrowser
        webbrowser.open(Path(doc["report_file"]).resolve().as_uri())
    return _exit_for(doc)


def _cmd_ac(args) -> int:
    """``ac PROJECT``: the open-loop PDN impedance |Z|(f) at the project's probes, rail by rail
    (every rail with a probe, or each ``--rail``): a CSV and a PNG per rail and
    ``<project>_ac_summary.json`` in ``--out`` (default: results/ next to the project file).
    Prints the report, or with ``--json`` the summary. Exit codes as ``solve``."""
    from coppernicus import board_fields
    from coppernicus.engine import Board, EngineError
    from coppernicus.engine.ac import probe_rails, resolve_rail, solve_ac_rail
    from coppernicus.engine.kicad_fields import read_board_fields
    from coppernicus.engine.meshing.session import stamp
    from coppernicus.impedance import ac_summary, ac_text, unsolved_entries, write_csv, write_png
    from coppernicus.maps import safe_file_name, safe_name
    from coppernicus.project import Project, ProjectError
    from coppernicus.service.session import FIELD_HINT

    quiet = args.json
    hint = "fix the probes, capacitor models or ac: block of the project file, then solve again"

    def fail(code, message, hint=""):
        if quiet:
            _print_json({"error": {"code": code, "message": message, "hint": hint}})
        print(f"error: {message}".replace("\n", " "), file=sys.stderr)
        return EXIT_ERROR
    if not Path(args.project).is_file():
        return fail("file_not_found", f"No such file: {args.project}")
    try:
        project = Project.load(args.project)
        board = Board.open(project.board_path())
    except (OSError, ProjectError) as e:
        return fail("invalid_project", str(e))
    except EngineError as e:
        return fail("board_unreadable", str(e))
    try:                                  # the KiCad footprint fields, as the other solves
        merged = board_fields.apply(project, lambda: read_board_fields(board.path),
                                    False if args.no_board_fields else None,
                                    ties=[(t.net_a, t.net_b) for t in board.net_ties()])
    except (board_fields.FieldError, EngineError) as e:
        return fail("invalid_board_field", str(e), FIELD_HINT)
    project = merged.project
    stream = sys.stderr if quiet else sys.stdout
    progress = (lambda m: print(f"    … {m}", file=stream)) if args.verbose else None
    if not project.probes:
        return fail("invalid_input", "No probe in the project: nothing to solve",
                    "add a probe (probes: in the project file) on a rail that has a source")
    try:
        rails_of = probe_rails(board, project)
    except EngineError as e:
        return fail("solve_failed", str(e), hint)
    not_solved, warnings = [], []
    if args.rail:                         # the rails asked for; other probes left as chosen
        try:                              # each net to the rail it is solved with, once
            rails = list(dict.fromkeys(resolve_rail(board, project, net) for net in args.rail))
        except EngineError as e:
            return fail("solve_failed", str(e), hint)
    else:
        reached = set(rails_of.values())
        rails = [r.net for r in project.rails if r.net in reached]
        if not rails:
            return fail("invalid_input", "No rail with a source reaches the probes: " + ", ".join(
                f"{p.name} on {p.net}" for p in project.probes),
                "add the source of their rail, or a link joining their net to a rail that has one")
        not_solved, warnings = unsolved_entries(project.probes, rails_of)
    stem = safe_file_name(Path(args.project).stem)
    out_dir = Path(args.out) if args.out else Path(args.project).resolve().parent / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    results, files = [], {}
    for net in rails:
        try:                              # its cost first: a heavy solve is never a surprise
            from coppernicus.service.session import ac_estimate
            estimate = ac_estimate(board, project, net)
        except EngineError as e:
            return fail("solve_failed", str(e), hint)
        print(f"Impedance of {net}: {estimate['text']}", file=stream, flush=True)
        if estimate["exceeds_memory"]:
            print(f"warning: the AC solve of {net} could exceed this machine's memory; a coarser "
                  "AC mesh (ac: max_edge_mm) lowers it", file=sys.stderr, flush=True)
        try:
            res = solve_ac_rail(board, project, net, progress=progress)
        except EngineError as e:
            return fail("solve_failed", str(e), hint)
        merged.annotate(res)
        csv_path = out_dir / f"{stem}_{safe_name(res.rail)}_impedance.csv"
        png_path = csv_path.with_suffix(".png")
        files[res.rail] = (write_csv(res, csv_path).as_posix(), write_png(res, png_path).as_posix())
        results.append(res)
    doc = stamp(ac_summary(results, files, not_solved, warnings), args.mesher_name, args.mesher_fallback)
    summary_path = out_dir / f"{stem}_ac_summary.json"
    doc["summary_file"] = summary_path.as_posix()      # "/" in the document on every system
    if args.html is not None:                  # one offline page: each rail's |Z|(f) and probes
        from coppernicus.report import write_ac_report
        html_path = Path(args.html) if args.html else out_dir / f"{stem}_ac_report.html"
        doc["report_file"] = write_ac_report(doc, html_path, project=Path(args.project).name,
                                             board_name=board.name).as_posix()
    summary_path.write_text(json.dumps(doc, indent=1, ensure_ascii=False, allow_nan=False),
                            encoding="utf-8")
    if quiet:
        _print_json(doc)
    else:
        print(f"Board: {board.name}")             # its warnings once, then each rail's own
        print("\n".join(ac_text(doc, board.warnings_at(project.settings.copper_thickness_mm))))
        print(f"Summary: {summary_path}")
        if "report_file" in doc:
            print(f"Report: {doc['report_file']}")
    return _exit_for(doc)


def _cmd_noise(args) -> int:
    """``noise PROJECT``: the ripple and coupled noise of the project's aggressors (every one,
    or each ``--aggressor``): per aggressor a CSV, a waveforms PNG and H / E field-map PNGs,
    and ``<project>_noise_summary.json`` in ``--out`` (default: results/ next to the project
    file). Prints the report, or with ``--json`` the summary. Exit codes as ``solve``."""
    from coppernicus import board_fields
    from coppernicus.coupled_noise import noise_summary, noise_text, write_files
    from coppernicus.engine import Board, EngineError
    from coppernicus.engine.kicad_fields import read_board_fields
    from coppernicus.engine.meshing.session import stamp
    from coppernicus.engine.noise import solve_aggressor
    from coppernicus.maps import safe_file_name, safe_name
    from coppernicus.project import Project, ProjectError
    from coppernicus.service.session import FIELD_HINT, noise_estimate

    quiet = args.json
    hint = "fix the aggressors, victims or noise: block of the project file, then solve again"

    def fail(code, message, hint=""):
        if quiet:
            _print_json({"error": {"code": code, "message": message, "hint": hint}})
        print(f"error: {message}".replace("\n", " "), file=sys.stderr)
        return EXIT_ERROR
    if not Path(args.project).is_file():
        return fail("file_not_found", f"No such file: {args.project}")
    try:
        project = Project.load(args.project)
        board = Board.open(project.board_path())
    except (OSError, ProjectError) as e:
        return fail("invalid_project", str(e))
    except EngineError as e:
        return fail("board_unreadable", str(e))
    try:                                  # the KiCad footprint fields, as the other solves
        merged = board_fields.apply(project, lambda: read_board_fields(board.path),
                                    False if args.no_board_fields else None,
                                    ties=[(t.net_a, t.net_b) for t in board.net_ties()])
    except (board_fields.FieldError, EngineError) as e:
        return fail("invalid_board_field", str(e), FIELD_HINT)
    project = merged.project
    if not project.aggressors:
        return fail("invalid_input", "No aggressor in the project: nothing to solve",
                    "add an aggressor (aggressors: in the project file) on a switcher source")
    known = [a.name for a in project.aggressors]
    names = list(dict.fromkeys(args.aggressor or known))
    unknown = [n for n in names if n not in known]
    if unknown:
        return fail("invalid_input", f"No aggressor named {', '.join(unknown)}",
                    f"the project's aggressors: {', '.join(known)}")
    stream = sys.stderr if quiet else sys.stdout
    progress = (lambda m: print(f"    … {m}", file=stream)) if args.verbose else None
    stem = safe_file_name(Path(args.project).stem)
    out_dir = Path(args.out) if args.out else Path(args.project).resolve().parent / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    outline = board.outline()
    results, files, estimates = [], {}, {}
    for name in names:
        try:                              # its cost first: a heavy solve is never a surprise
            estimates[name] = estimate = noise_estimate(board, project, name, progress,
                                                        fields_rails=merged.from_fields)
        except EngineError as e:
            return fail("solve_failed", str(e), hint)
        print(f"Noise of {name}: {estimate['text']}", file=stream, flush=True)
        if estimate["exceeds_memory"]:
            print(f"warning: the noise solve of {name} could exceed this machine's memory; a coarser "
                  "AC mesh (ac: max_edge_mm) or fewer field solves (noise: field_per_decade) lowers "
                  "it", file=sys.stderr, flush=True)
        try:
            res = solve_aggressor(board, project, name, progress=progress,
                                  fields_rails=merged.from_fields)
        except EngineError as e:
            return fail("solve_failed", str(e), hint)
        merged.annotate(res)
        files[name] = write_files(res, out_dir / f"{stem}_{safe_name(name)}_noise", outline)
        results.append(res)
    doc = stamp(noise_summary(results, files), args.mesher_name, args.mesher_fallback)
    for a in doc["aggressors"]:
        a["estimate"] = estimates.get(a["aggressor"])
    summary_path = out_dir / f"{stem}_noise_summary.json"
    doc["summary_file"] = summary_path.as_posix()      # "/" in the document on every system
    if args.html is not None:            # one offline page: each aggressor's waveforms and victims
        from coppernicus.report import write_noise_report
        html_path = Path(args.html) if args.html else out_dir / f"{stem}_noise_report.html"
        doc["report_file"] = write_noise_report(doc, html_path, project=Path(args.project).name,
                                                board_name=board.name).as_posix()
    summary_path.write_text(json.dumps(doc, indent=1, ensure_ascii=False, allow_nan=False),
                            encoding="utf-8")
    if quiet:
        _print_json(doc)
    else:
        print(f"Board: {board.name}")             # its warnings once, then each aggressor's own
        print("\n".join(noise_text(doc, board.warnings_at(project.settings.copper_thickness_mm))))
        print(f"Summary: {summary_path}")
        if "report_file" in doc:
            print(f"Report: {doc['report_file']}")
    return _exit_for(doc)


def _cmd_thermal_transient(args) -> int:
    """``thermal-transient PROJECT``: the board's temperature over time, for every timeline of the
    project's ``thermal: transient:`` (or each ``--timeline``), the estimate printed before anything is
    solved. Writes each timeline's curves (CSV, PNG), a map PNG per saved instant, the parts' heat
    capacities and ``<project>_thermal_transient_summary.json`` into ``--out`` (default: results/ next
    to the project file), with ``--html`` an offline page. The run is
    :meth:`coppernicus.service.Session.solve_thermal_transient`, as the MCP tool's."""
    from coppernicus.service import ServiceError, Session
    from coppernicus.thermal_transient_doc import transient_text
    if args.html and Path(args.html).suffix.lower() not in (".html", ".htm"):
        return _fail(args, "invalid_input", f"{Path(args.html).name}: --html writes only a file named *.html "
                     "or *.htm (checked before the solve)", "give a path ending in .html")
    stream = sys.stderr if args.json else sys.stdout
    out_dir = Path(args.out) if args.out else Path(args.project).resolve().parent / "results"
    progress = (lambda m: print(f"    … {m}", file=stream, flush=True)) if args.verbose else None
    try:
        doc = Session().solve_thermal_transient(
            args.project, timelines=args.timeline, dt_s=args.dt, out_dir=out_dir,
            confirm_large=args.confirm_large, maps=not args.no_maps, top=args.top, html=args.html,
            progress=progress, said=lambda e: print(f"Estimate: {e['text']}", file=stream, flush=True),
            use_board_fields=False if args.no_board_fields else None, mesher=args.mesher)
    except ServiceError as e:
        hint = e.hint
        if e.code == "solve_too_large":
            hint = hint.replace("pass confirm_large: true", "pass --confirm-large", 1)
        return _fail(args, e.code, e.message, hint)
    except OSError as e:
        return _fail(args, "invalid_input", f"cannot write the results: {e.strerror or e}",
                     "choose another --out / --html path")
    if args.json:
        _print_json(doc)
    else:
        print(f"Board: {doc['board']}")
        print("\n".join(transient_text(doc)))
        print(f"Summary: {doc['summary_file']}")
        if "report_file" in doc:
            print(f"Report: {doc['report_file']}")
    return _exit_for(doc)


def _cmd_tolerance(args) -> int:
    """``tolerance PROJECT``: each load's tolerance stack-up (Task 11): the power tree (the DC
    drop on the worst pins), then, only where a load with a tolerance needs it, one AC solve
    per rail for KiPI's transient estimate at its probe (shown, never judged; only with a
    bandwidth given) and one noise solve per aggressor listing its probe (the ripple), each
    cost printed before anything is solved; ``--skip-ac`` / ``--skip-noise`` leave those parts
    missing. Writes ``<project>_tolerance_summary.json`` and ``<project>_tolerance.csv`` into
    ``--out`` (default: results/ next to the project file), and with ``--html`` an offline
    page. Prints the report, or with ``--json`` the summary. Exit codes as ``solve``. The run
    is :mod:`coppernicus.service.tolerance`'s, shared with the MCP ``solve_tolerance``."""
    import time

    from coppernicus import board_fields
    from coppernicus.engine import Board, EngineError
    from coppernicus.engine.kicad_fields import read_board_fields
    from coppernicus.engine.meshing.session import stamp
    from coppernicus.maps import safe_file_name
    from coppernicus.project import Project, ProjectError
    from coppernicus.service import tolerance as run
    from coppernicus.service.session import FIELD_HINT
    from coppernicus.tolerance import tolerance_summary, tolerance_text, write_csv

    quiet = args.json
    t0 = time.perf_counter()

    def fail(code, message, hint=""):
        if quiet:
            _print_json({"error": {"code": code, "message": message, "hint": hint}})
        print(f"error: {message}".replace("\n", " "), file=sys.stderr)
        return EXIT_ERROR
    if not Path(args.project).is_file():
        return fail("file_not_found", f"No such file: {args.project}")
    try:
        loaded = Project.load(args.project)
        board = Board.open(loaded.board_path())
    except (OSError, ProjectError) as e:
        return fail("invalid_project", str(e))
    except EngineError as e:
        return fail("board_unreadable", str(e))
    try:                                  # the KiCad footprint fields, as solve --tree
        merged = board_fields.apply(loaded, lambda: read_board_fields(board.path),
                                    False if args.no_board_fields else None,
                                    ties=[(t.net_a, t.net_b) for t in board.net_ties()])
    except (board_fields.FieldError, EngineError) as e:
        return fail("invalid_board_field", str(e), FIELD_HINT)
    stream = sys.stderr if quiet else sys.stdout
    progress = (lambda m: print(f"    … {m}", file=stream)) if args.verbose else None
    lines = {"thermal": ("Board temperature", "the board temperature's model could exceed this machine's "
                         "memory; a coarser grid (thermal: grid_mm) lowers it"),
             "ac": ("Impedance of {}", "the AC solve of {} could exceed this machine's memory; a coarser "
                    "AC mesh (ac: max_edge_mm) lowers it"),
             "noise": ("Noise of {}", "the noise solve of {} could exceed this machine's memory; a coarser "
                       "AC mesh (ac: max_edge_mm) or fewer field solves (noise: field_per_decade) lowers it")}

    def said(kind, name, estimate):       # each solve's cost first: a heavy solve is never a surprise
        line, risk = lines[kind]
        print(f"{line.format(name)}: {estimate['text']}", file=stream, flush=True)
        if estimate["exceeds_memory"]:
            print(f"warning: {risk.format(name)}", file=sys.stderr, flush=True)
    try:
        plan = run.plan(board, args.project, loaded, merged, skip_ac=args.skip_ac,
                        skip_noise=args.skip_noise, progress=progress, said=said, started=t0)
        result = run.solve(board, plan, progress=progress)
    except EngineError as e:
        return fail("solve_failed", str(e), "fix the project file or the KiCad fields, then solve again")
    stem = safe_file_name(Path(args.project).stem)
    out_dir = Path(args.out) if args.out else Path(args.project).resolve().parent / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = write_csv(result, out_dir / f"{stem}_tolerance.csv")
    doc = stamp(tolerance_summary(result, csv_path.as_posix()), args.mesher_name, args.mesher_fallback)
    summary_path = out_dir / f"{stem}_tolerance_summary.json"
    doc["summary_file"] = summary_path.as_posix()      # "/" in the document on every system
    if args.html is not None:            # one offline page: each load's parts and checks
        from coppernicus.report import write_tolerance_report
        html_path = Path(args.html) if args.html else out_dir / f"{stem}_tolerance_report.html"
        doc["report_file"] = write_tolerance_report(doc, html_path, project=Path(args.project).name,
                                                    board_name=board.name).as_posix()
    summary_path.write_text(json.dumps(doc, indent=1, ensure_ascii=False, allow_nan=False),
                            encoding="utf-8")
    if quiet:
        _print_json(doc)
    else:
        print(f"Board: {board.name}")
        print("\n".join(tolerance_text(doc)))
        print(f"Summary: {summary_path}")
        if "report_file" in doc:
            print(f"Report: {doc['report_file']}")
    return _exit_for(doc)


def _print_rail(res, problems, skip=()):
    """One rail's text; the warnings in ``skip`` (the board's, printed once at the top) are
    left out."""
    from coppernicus.problems import ATTENTION, FAIL, max_drop_text
    others = [n for n in res.nets if n != res.net]
    nets = f" (with {', '.join(others)} via net ties)" if others else ""
    print(f"\nRail {res.net}{nets}: solved in {res.stats['seconds']:.1f} s, "
          f"{int(res.stats['triangles']):,} triangles")
    for t in res.sources:
        print(f"  source {t.name:14s} {t.v_max:8.4f} V  delivers {t.current:7.3f} A")
    word = "rise" if res.is_rise() else "drop"  # a net at 0 V: the return current lifts it
    for t in res.loads:
        pct = res.drop_pct(t)                   # NaN on a 0 V net: no percentage there
        pct_text = f"{pct:5.2f} %" if math.isfinite(pct) else "  n/a"
        print(f"  load   {t.name:14s} {res.worst_v(t):8.4f} V  draws    {t.current:7.3f} A  "
              f"{word} {res.drop(t) * 1e3:8.2f} mV ({pct_text})")
    shares = res.loss_breakdown()
    total = sum(shares.values()) or 1.0
    split = ", ".join(f"{k} {v / total:.0%}" for k, v in sorted(shares.items(), key=lambda kv: -kv[1])
                      if v / total >= 0.01)
    print(f"  {max_drop_text(res)} · copper loss {res.power_loss * 1e3:.3g} mW ({split})")
    print("  problems (fails first, then attention items, then ranked):")
    for p in problems:
        # ATTENTION: above Coppernicus's current-density default, never a verdict
        tag = {FAIL: "FAIL", ATTENTION: "ATTENTION"}.get(p.severity, "    ")
        where = f" [{p.layer}]" if p.layer else ""
        print(f"    {tag} {p.title}{where} @ ({p.x:.2f}, {p.y:.2f}) mm")
    for a in res.assumptions:
        print(f"  assumption: {a}")
    for w in res.warnings:
        if w not in skip:
            print(f"  warning: {w}")


def _cmd_si_usage(args) -> int:
    """Bare ``si``: its usage, exit 2."""
    args.si_parser.print_help(sys.stderr)
    return EXIT_ERROR


def _cmd_si_propose(args) -> int:
    """``si propose BOARD``: the channel of ``--net`` or of the net of ``--driver`` (Task 1.3) and
    the ``si: channels:`` entry to paste, nothing confirmed (``coppernicus.service.si``)."""
    from coppernicus.service import ServiceError
    from coppernicus.service import si as service
    from coppernicus.signal_integrity import proposal_text
    try:
        doc = service.si_propose_channel(args.board, net=args.net, driver=args.driver,
                                         window_mm=args.window_mm)
    except ServiceError as e:
        return _fail(args, e.code, e.message, e.hint)
    if args.json:
        _print_json(doc)
    else:
        print("\n".join(proposal_text(doc)))
    return EXIT_OK


def _super_quick_notice(args, stream) -> None:
    """``--super-quick``: the super quick level's disclaimer, printed before anything is solved (stderr with
    ``--json``)."""
    if getattr(args, "super_quick", False):
        from coppernicus.signal_integrity import SUPER_QUICK_DISCLAIMER
        print(SUPER_QUICK_DISCLAIMER, file=stream, flush=True)


def _model_hint(e) -> None:
    """The ways out of a missing or refused IBIS file, after the error's line (docs/signal-integrity.md)."""
    if e.code in ("si_ibis_not_in_library", "si_ibis_invalid"):
        print(f"  hint: {e.hint}", file=sys.stderr)


def _cmd_si_extract(args) -> int:
    """``si extract PROJECT``: the line constants of the project's SI channels (every one, or each
    ``--channel``), a CSV and a Z profile PNG per channel and ``<project>_si_summary.json`` in
    ``--out`` (default: results/ next to the project file); prints the report, or with ``--json``
    the summary (``coppernicus.service.si.si_extract``). Exit codes: module docstring."""
    from coppernicus.service import ServiceError
    from coppernicus.service import si as service
    from coppernicus.signal_integrity import si_text
    stream = sys.stderr if args.json else sys.stdout
    out_dir = Path(args.out) if args.out else Path(args.project).resolve().parent / "results"
    progress = (lambda m: print(f"    … {m}", file=stream, flush=True)) if args.verbose else None

    def said(name, estimate):
        print(f"Extraction of {name}: {estimate['text']}", file=stream, flush=True)
    try:
        _super_quick_notice(args, stream)
        doc = service.si_extract(args.project, channels=args.channel, out_dir=out_dir, workers=args.workers,
                                 progress=progress, said=said, quick=args.quick, super_quick=args.super_quick,
                                 target_pct=args.target)
    except ServiceError as e:
        code = _fail(args, e.code, e.message, e.hint)
        _model_hint(e)
        return (EXIT_NOT_JUDGED if e.code in ("si_ibis_not_in_library", "si_ibis_invalid")
                else code)                                # as si solve (3.3)
    if args.json:
        _print_json(doc)
    else:
        print("\n".join(si_text(doc)))
        print(f"Summary: {doc['summary_file']}")
    return _exit_for_si(doc)


def _cmd_si_solve(args) -> int:
    """``si solve PROJECT``: the transient of the project's SI channels (every one, or each
    ``--channel``), measured and judged (``coppernicus.service.si.solve_si``); the waveforms' CSV and
    PNG, the Z0 PNG and ``<project>_si_solve.json`` in ``--out`` (default: results/ next to the
    project file); ``--csv`` the verdict table, ``--html`` the offline report. Exit codes: module
    docstring."""
    from coppernicus.service import ServiceError
    from coppernicus.service import si as service
    from coppernicus.signal_integrity import solve_text, write_solve_csv
    for opt, value, suffixes in (("--csv", args.csv, (".csv",)), ("--html", args.html, (".html", ".htm"))):
        if value and Path(value).suffix.lower() not in suffixes:   # never the board or the project (S M10)
            return _fail(args, "invalid_input", f"{Path(value).name}: {opt} writes only a file named "
                         + " or ".join("*" + x for x in suffixes) + " (checked before the solve)",
                         f"give a path ending in {suffixes[0]}")
    stream = sys.stderr if args.json else sys.stdout
    out_dir = Path(args.out) if args.out else Path(args.project).resolve().parent / "results"
    progress = (lambda m: print(f"    … {m}", file=stream, flush=True)) if args.verbose else None

    def said(name, estimate):
        print(f"Estimate: {estimate['text']}", file=stream, flush=True)
    try:
        _super_quick_notice(args, stream)
        doc = service.solve_si(args.project, channel=args.channel, confirm_large=args.confirm_large,
                               out_dir=out_dir, workers=args.workers, progress=progress, said=said,
                               quick=args.quick, super_quick=args.super_quick, target_pct=args.target)
        if args.csv:
            doc["csv_file"] = write_solve_csv(doc, args.csv).resolve().as_posix()
        if args.html is not None:
            from coppernicus.maps import safe_file_name
            from coppernicus.report import write_si_report
            html_path = (Path(args.html) if args.html
                         else out_dir / f"{safe_file_name(Path(args.project).stem)}_si_report.html")
            doc["report_file"] = write_si_report(doc, html_path, project=doc["project"],
                                                 board_name=doc.get("board", "")).resolve().as_posix()
    except ServiceError as e:
        return _fail(args, e.code, e.message, e.hint)
    except OSError as e:
        return _fail(args, "invalid_input", f"cannot write the report: {e.strerror or e}",
                     "choose another --csv / --html path")
    if args.json:
        _print_json(doc)
    else:
        print("\n".join(solve_text(doc)))
        print(f"Summary: {doc['summary_file']}")
        for key, label in (("csv_file", "Verdicts"), ("report_file", "Report")):
            if key in doc:
                print(f"{label}: {doc[key]}")
    return _exit_for_si(doc)


def _cmd_si_sweep(args) -> int:
    """``si sweep PROJECT``: one channel solved per sweep value (``coppernicus.service.si_sweep``); the
    document, comparison CSV, waveforms and overlays in ``--out`` (default: results/ next to the project);
    ``--csv`` the verdict table, ``--html`` the offline report. Exit codes: module docstring."""
    from coppernicus.service import ServiceError
    from coppernicus.service import si as service
    from coppernicus.signal_integrity import sweep_text, write_sweep_verdict_csv
    for opt, value, suffixes in (("--csv", args.csv, (".csv",)), ("--html", args.html, (".html", ".htm"))):
        if value and Path(value).suffix.lower() not in suffixes:   # never the board or the project (S M10)
            return _fail(args, "invalid_input", f"{Path(value).name}: {opt} writes only a file named "
                         + " or ".join("*" + x for x in suffixes) + " (checked before the sweep)",
                         f"give a path ending in {suffixes[0]}")
    stream = sys.stderr if args.json else sys.stdout
    out_dir = Path(args.out) if args.out else Path(args.project).resolve().parent / "results"
    progress = (lambda m: print(f"    … {m}", file=stream, flush=True)) if args.verbose else None

    def said(name, estimate):            # each part of the sweep's estimate, once (Step E review W M2)
        tag = {"sweep_extraction": "Estimate", "sweep": "Estimate",
               "sweep_revised": "Estimate revised"}.get(estimate.get("stage"), "Estimate")
        print(f"{tag}: {estimate['text']}", file=stream, flush=True)
    try:
        _super_quick_notice(args, stream)
        doc = service.solve_si(args.project, channel=args.channel, sweep=args.kind or True,
                               confirm_large=args.confirm_large, out_dir=out_dir, workers=args.workers,
                               progress=progress, said=said, quick=args.quick, super_quick=args.super_quick,
                               target_pct=args.target)
        if args.csv:
            doc["csv_file"] = write_sweep_verdict_csv(doc, args.csv).resolve().as_posix()
        if args.html is not None:
            from coppernicus.report import write_si_sweep_report
            summary = Path(doc["summary_file"])
            html_path = Path(args.html) if args.html else summary.with_name(summary.stem + "_report.html")
            doc["report_file"] = write_si_sweep_report(doc, html_path, project=doc["project"],
                                                       board_name=doc.get("board", "")).resolve().as_posix()
    except ServiceError as e:
        code = _fail(args, e.code, e.message, e.hint)
        _model_hint(e)
        return EXIT_NOT_JUDGED if e.code == "si_ibis_not_in_library" else code     # as si solve (3.3)
    except OSError as e:
        return _fail(args, "invalid_input", f"cannot write the report: {e.strerror or e}",
                     "choose another --csv / --html path")
    if args.json:
        _print_json(doc)
    else:
        print("\n".join(sweep_text(doc)))
        print(f"Summary: {doc['summary_file']}")
        for key, label in (("csv_file", "Verdicts"), ("report_file", "Report")):
            if key in doc:
                print(f"{label}: {doc[key]}")
    return _exit_for_si(doc)


def _cmd_si_crosstalk(args) -> int:
    """``si crosstalk PROJECT``: the noise on the victim of each ``si: crosstalk:`` group, or of
    ``--group`` (``coppernicus.service.si_crosstalk.solve_crosstalk``)."""
    from coppernicus import report
    from coppernicus.crosstalk_results import crosstalk_text
    from coppernicus.service.si_crosstalk import solve_crosstalk
    return _run_si_coupled(args, "crosstalk", solve_crosstalk, crosstalk_text,
                           report.write_si_crosstalk_report,
                           {"group": args.group, "find_only": args.find_only})


def _cmd_si_pair(args) -> int:
    """``si pair PROJECT``: each ``si: pairs:`` entry, or ``--pair``
    (``coppernicus.service.si_pair.solve_pair``)."""
    from coppernicus import report
    from coppernicus.pair_results import pair_text
    from coppernicus.service.si_pair import solve_pair
    return _run_si_coupled(args, "pair", solve_pair, pair_text, report.write_si_pair_report,
                           {"pair": args.pair, "extract_only": args.extract_only})


def _run_si_coupled(args, kind: str, solve, text, write_report, only: dict) -> int:
    """``si crosstalk`` and ``si pair``: ``solve`` (the service) with the options of ``si solve``, its
    document as text or ``--json``, ``--html`` the offline report. Exit codes: as ``si solve``'s."""
    from coppernicus.service import ServiceError
    if args.html and Path(args.html).suffix.lower() not in (".html", ".htm"):   # never the project
        return _fail(args, "invalid_input", f"{Path(args.html).name}: --html writes only a file named "
                     "*.html or *.htm (checked before the solve)", "give a path ending in .html")
    stream = sys.stderr if args.json else sys.stdout
    out_dir = Path(args.out) if args.out else Path(args.project).resolve().parent / "results"
    progress = (lambda m: print(f"    … {m}", file=stream, flush=True)) if args.verbose else None

    def said(name, estimate):
        print(f"Estimate: {estimate['text']}", file=stream, flush=True)
    from coppernicus.service.si import SiHeld
    held = SiHeld()                            # the waves and the victim's path, for the HTML page
    try:
        _super_quick_notice(args, stream)
        doc = solve(args.project, **only, confirm_large=args.confirm_large, quick=args.quick,
                    super_quick=args.super_quick, workers=args.workers, progress=progress,
                    out_dir=out_dir, said=said, held=held)
        if args.html is not None:
            from coppernicus.maps import safe_file_name
            html_path = (Path(args.html) if args.html
                         else out_dir / f"{safe_file_name(Path(args.project).stem)}_si_{kind}_report.html")
            shown = {} if not held.waves else {"waves": {n: [(w.corner, w) for w in ws]
                                                         for n, ws in held.waves.items()}}
            if kind == "crosstalk" and held.walks:
                from coppernicus.service.si_crosstalk import report_walk
                shown["walks"] = {n: report_walk(walk) for n, walk in held.walks.items()}
            doc["report_file"] = write_report(doc, html_path, project=doc["project"],
                                              board_name=doc.get("board", ""), **shown).resolve().as_posix()
    except ServiceError as e:
        code = _fail(args, e.code, e.message, e.hint)
        _model_hint(e)
        return EXIT_NOT_JUDGED if e.code == "si_ibis_not_in_library" else code     # as si solve
    except OSError as e:
        return _fail(args, "invalid_input", f"cannot write the report: {e.strerror or e}",
                     "choose another --html path")
    if args.json:
        _print_json(doc)
    else:
        print("\n".join(text(doc)))
        for key, label in (("summary_file", "Summary"), ("report_file", "Report")):
            if doc.get(key):
                print(f"{label}: {doc[key]}")
    return _exit_for_si(doc)


def _cmd_si_export(args) -> int:
    """``si export PROJECT --spice PATH``: :func:`coppernicus.service.si.si_export_spice`."""
    from coppernicus.service import ServiceError
    from coppernicus.service import si as service
    stream = sys.stderr if args.json else sys.stdout
    progress = (lambda m: print(f"    … {m}", file=stream, flush=True)) if args.verbose else None
    try:
        doc = service.si_export_spice(args.project, args.channel, args.spice, corner=args.corner,
                                      confirm_large=args.confirm_large, workers=args.workers,
                                      progress=progress, target_pct=args.target,
                                      group=args.group, pair=args.pair)
    except ServiceError as e:
        code = _fail(args, e.code, e.message, e.hint)
        _model_hint(e)
        return code
    if args.json:
        _print_json(doc)
        return EXIT_OK
    acc = doc["accuracy"]
    kind = next(k for k in ("group", "pair", "channel") if k in doc)
    run = doc["run"] if kind == "group" else f"corner {doc['corner']}"
    what = f"{kind.capitalize()} {doc[kind]}, {run}"
    print(f"{what}: .tran step {doc['step_s']:.4g} s to "
          f"{doc['stop_s']:.4g} s (the native run's timestep error {acc['timestep_err_pct_of_swing']:.3g} % "
          f"of the swing)")
    for pin, vector in doc["probes"].items():
        print(f"  {pin}: {vector}")
    for w in doc["warnings"]:
        print(f"  warning: {w}")
    print(f"Netlist: {doc['netlist_file']} ({doc['size_bytes']} bytes; run it with "
          "ngspice -b -r OUT.raw FILE)")
    return EXIT_OK


# ------------------------------------------------- si ibis (Task 3.5: the user's IBIS library, D15, D17)

_IBIS_JSON_HELP = "print a JSON document on stdout (for scripts and agents)"


def _add_si_ibis_parsers(si) -> None:
    """``si ibis import FILE``, ``si ibis list [--library]``, ``si ibis library [--set FOLDER |
    --reset]`` and ``si ibis inspect FILE [--sha256 SHA]``, over :mod:`coppernicus.service.ibis`. Exit 0,
    or 2 on an error."""
    p = si.add_parser("ibis", help="the user's IBIS library: import a .ibs or .pkg file, list the library, "
                                   "show or set its folder; inspect a file")
    sub = p.add_subparsers(dest="si_ibis_command")
    p.set_defaults(func=_cmd_si_ibis_usage, si_ibis_parser=p)
    q = sub.add_parser("import", help="copy a .ibs file (with the .pkg its [Package Model] names) or a .pkg "
                                      "file into the IBIS library, after reading it")
    q.add_argument("file", help="the .ibs or .pkg file (the original is only read)")
    q.add_argument("--json", action="store_true", help=_IBIS_JSON_HELP)
    q.set_defaults(func=_cmd_si_ibis_import)
    q = sub.add_parser("list", help="the IBIS library's folder and files (its folder is shown, made or not)")
    q.add_argument("--library", action="store_true",
                   help="show only the library folder, where it comes from and whether it is made yet")
    q.add_argument("--json", action="store_true", help=_IBIS_JSON_HELP)
    q.set_defaults(func=_cmd_si_ibis_list)
    q = sub.add_parser("library", help="the IBIS library folder and where it comes from; --set or --reset "
                                       "change the folder setting first")
    which = q.add_mutually_exclusive_group()
    which.add_argument("--set", metavar="FOLDER", dest="set_folder",
                       help="save FOLDER (made absolute) as your IBIS library folder: a user setting, "
                            "outside every project and repository (COPPERNICUS_IBIS_LIBRARY still wins); "
                            "it is made on first import")
    which.add_argument("--reset", action="store_true",
                       help="remove that setting: the default folder again (Coppernicus/IBIS in your "
                            "Documents)")
    q.add_argument("--json", action="store_true", help=_IBIS_JSON_HELP)
    q.set_defaults(func=_cmd_si_ibis_library)
    q = sub.add_parser("inspect", help="what Coppernicus reads and uses of a .ibs or .pkg file: every "
                                       "keyword used or ignored with the reason, the models, each pin's "
                                       "package")
    q.add_argument("file", help="the .ibs or .pkg file (only read), or the name of a file in the IBIS "
                                "library (a file at that path wins)")
    q.add_argument("--sha256", help="the sha256 of the library file, when the library holds several of that "
                                    "name (looks in the library only)")
    q.add_argument("--json", action="store_true", help=_IBIS_JSON_HELP)
    q.set_defaults(func=_cmd_si_ibis_inspect)


def _cmd_si_ibis_usage(args) -> int:
    args.si_ibis_parser.print_help(sys.stderr)
    return EXIT_ERROR


_IBIS_SOURCE_TEXT = {"environment": "from COPPERNICUS_IBIS_LIBRARY", "setting": "your setting",
                     "default": "the default: Coppernicus/IBIS in your Documents folder"}


def _ibis_folder_lines(doc) -> List[str]:
    lines = [f"IBIS library: {doc['library_folder']}",
             f"  ({_IBIS_SOURCE_TEXT.get(doc['library_source'], doc['library_source'])}; "
             f"{doc['library_status']}; settings file {doc['settings_file']})"]
    if doc.get("created_library_folder"):
        lines.append("  the folder was made now")
    return lines


def _ibis_file_lines(f) -> List[str]:
    lines = [f"  {f['name']}  sha256 {f['sha256']}  {f['size_bytes']} bytes"
             + (f"  {f['status']}" if "status" in f else "")
             + ("  CHANGED SINCE IMPORT" if f.get("intact") is False else "")]
    if f.get("named_by"):
        lines.append(f"      the .pkg of {f['named_by']}")
    for key in ("components", "models", "package_models"):
        if f.get(key):
            lines.append(f"      {key.replace('_', ' ')}: {', '.join(f[key])}")
    if f.get("error"):
        lines.append(f"      error: {f['error']}")
    return lines


def _cmd_si_ibis_import(args) -> int:
    """``si ibis import FILE``: :func:`coppernicus.service.ibis.import_ibis`."""
    from coppernicus.service import ServiceError
    from coppernicus.service import ibis as service
    try:
        doc = service.import_ibis(args.file)
    except ServiceError as e:
        return _fail(args, e.code, e.message, e.hint)
    if args.json:
        _print_json(doc)
        return EXIT_OK
    lines = _ibis_folder_lines(doc) + [line for f in doc["files"] for line in _ibis_file_lines(f)]
    lines += [f"  warning: {w}" for w in doc["warnings"]]
    if doc["project_models"]:
        lines.append("si: models: entries to paste into the project (YAML; rename them as you like):")
        lines += [f"  - {json.dumps(m, ensure_ascii=False)}" for m in doc["project_models"]]
    print("\n".join(lines))
    return EXIT_OK


def _cmd_si_ibis_list(args) -> int:
    """``si ibis list``: the library (:func:`coppernicus.service.ibis.list_ibis`); ``--library``
    only its folder."""
    from coppernicus.service import ServiceError
    from coppernicus.service import ibis as service
    try:
        doc = service.library_info() if args.library else service.list_ibis()
    except ServiceError as e:
        return _fail(args, e.code, e.message, e.hint)
    if args.json:
        _print_json(doc)
        return EXIT_OK
    lines = _ibis_folder_lines(doc)
    if not args.library:
        lines += [line for f in doc["files"] for line in _ibis_file_lines(f)] or ["  no file imported yet"]
    lines += [f"  warning: {w}" for w in doc["warnings"]]
    print("\n".join(lines))
    return EXIT_OK


def _cmd_si_ibis_library(args) -> int:
    """``si ibis library``: the folder and where it comes from
    (:func:`coppernicus.service.ibis.library_info`); ``--set FOLDER`` / ``--reset`` change the user
    setting first (:func:`coppernicus.service.ibis.set_library`)."""
    from coppernicus.service import ServiceError
    from coppernicus.service import ibis as service
    try:
        if args.set_folder is not None or args.reset:
            doc = service.set_library(None if args.reset else args.set_folder)
        else:
            doc = service.library_info()
    except ServiceError as e:
        return _fail(args, e.code, e.message, e.hint)
    if args.json:
        _print_json(doc)
        return EXIT_OK
    print("\n".join(_ibis_folder_lines(doc) + [f"  warning: {w}" for w in doc["warnings"]]))
    return EXIT_OK


def _ibis_inspect_lines(doc) -> List[str]:
    """``si ibis inspect`` as text: the keywords (used, then ignored with the category and reason), the
    models, the package models, the pins' package sources (counted), the limits hit and the warnings."""
    where = (f"from the IBIS library, sha256 {doc['sha256']}" if doc["from"] == "library"
             else f"sha256 {doc['sha256']}")
    lines = [f"IBIS file: {doc['file']} (IBIS {doc['ibis_ver']}; {doc['keyword_lines']} keyword lines; "
             f"{where})",
             f"  keywords used ({len(doc['keywords_used'])}):"]
    for k in doc["keywords_used"]:
        others = "; ".join(f"{o['occurrences']} {o['category']}: {o['reason']}"
                           for o in k["other_occurrences"])
        lines.append(f"    {k['keyword']} x{k['occurrences']}: {k['reason']}"
                     + (f" (also {others})" if others else ""))
    lines.append(f"  keywords ignored ({len(doc['keywords_ignored'])}):")
    for k in doc["keywords_ignored"]:
        lines.append(f"    {k['keyword']} x{k['occurrences']}: {k['category']}: {k['reason']}")
    lines.append(f"  models ({len(doc['models'])}):")
    for m in doc["models"]:
        text = f"    {m['name']} ({m['model_type']}): {m['status']}"
        if m["unsupported"]:
            text += f": {'; '.join(m['unsupported'])}"
        if m["error"]:
            text += f": {m['error']['code']} at line {m['error']['line']}"
        reduced = [c for c, v in m["corners"].items() if v["reduced_accuracy_reasons"]]
        if reduced:
            text += f"; reduced accuracy at {', '.join(reduced)}"
        bad = sum(not r["consistent"] for v in m["corners"].values() for r in v["ramp_checks"])
        if bad:
            text += f"; [Ramp] inconsistent with its waveforms in {bad} check(s)"
        lines.append(text)
    for p in doc["package_models"]:
        lines.append(f"  package model {p['name']} ({p['file']}): {p['status']}, {p['pin_count']} pins"
                     + (f", mutual terms in {'/'.join(p['coupling'])} (the diagonal is used)"
                        if p["coupling"] else ""))
    for c in doc["components"]:
        sources: Dict[str, int] = {}
        for pin in c["pins"]:
            typ = pin["package"]["typ"]
            key = "no package" if typ is None else typ["source"].split(",")[0].split(" (")[0]
            sources[key] = sources.get(key, 0) + 1
        lines.append(f"  component {c['name']}: {len(c['pins'])} pins; package (typ) from "
                     + ", ".join(f"{k} x{n}" for k, n in sources.items()))
        for d in c.get("diff_pins", ()):
            lines.append(f"    differential pair: {d['pin']}, inverting {d['inv_pin']}; {d['pin']} launched "
                         f"{d['tdelay_typ_s']:g} s after {d['inv_pin']} (typ)")
    lines += [f"  limit: {d['code']} line {d['line']}: {d['message']}" for d in doc["limits_hit"]]
    lines += [f"  warning: {w}" for w in doc["warnings"]]
    return lines


def _cmd_si_ibis_inspect(args) -> int:
    """``si ibis inspect FILE``: :func:`coppernicus.service.ibis.ibis_inspect`."""
    from coppernicus.service import ServiceError
    from coppernicus.service import ibis as service
    try:
        doc = service.ibis_inspect(args.file, sha256=args.sha256)
    except ServiceError as e:
        return _fail(args, e.code, e.message, e.hint)
    if args.json:
        _print_json(doc)
        return EXIT_OK
    print("\n".join(_ibis_inspect_lines(doc)))
    return EXIT_OK


def _cmd_mcp(args) -> int:
    from coppernicus.mcp_server import run_stdio
    return run_stdio(out_dir=args.out, log_file=args.log_file, log_level=args.log_level,
                     max_results=args.max_results, max_result_mb=args.max_result_mb)


def _cmd_gui(args) -> int:
    from coppernicus.app import run
    return run(args.path, screenshot=args.screenshot, solve_net=args.solve_net, layer=args.layer,
               field=args.field)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="coppernicus", description="DC power-integrity analysis of KiCad PCBs")
    ap.add_argument("--version", action="version", version=f"coppernicus {__version__}")
    sub = ap.add_subparsers(dest="command")

    p = sub.add_parser("gui", help="open the app")
    p.add_argument("path", nargs="?", help="a board (.kicad_pcb, ...) or project (.coppernicus.yml)")
    p.add_argument("--solve", dest="solve_net", metavar="NET", help="solve this rail of the project at start")
    p.add_argument("--field", choices=["drop", "voltage", "current"], help="map to show after --solve")
    p.add_argument("--layer", help="layer to show after --solve (default: the one with the most copper loss)")
    # Test hook (hidden): with --solve, save window and view images, then quit.
    p.add_argument("--screenshot", help=argparse.SUPPRESS)
    p.set_defaults(func=_cmd_gui)

    p = sub.add_parser("nets", help="list power and ground nets of a board")
    p.add_argument("board")
    p.add_argument("--all", action="store_true", help="list every net")
    p.add_argument("--json", action="store_true", help="print JSON (for scripts and agents)")
    p.set_defaults(func=_cmd_nets)

    p = sub.add_parser("parts", help="list parts and pins on a net")
    p.add_argument("board")
    p.add_argument("net")
    p.add_argument("--json", action="store_true", help="print JSON (for scripts and agents)")
    p.set_defaults(func=_cmd_parts)

    p = sub.add_parser("fields", help="list a board's KiCad footprint fields (PI_*) and the rails they make")
    p.add_argument("board", help="a KiCad board file (.kicad_pcb); with --propose, a project file")
    p.add_argument("--propose", action="store_true",
                   help="print the PI_* fields that describe the project's rails, to paste into KiCad")
    p.add_argument("--json", action="store_true", help="print JSON (for scripts and agents)")
    p.set_defaults(func=_cmd_fields)

    p = sub.add_parser("solve", help="solve the rails of a project file", epilog=EXIT_CODES)
    p.add_argument("project")
    p.add_argument("--out", help="folder for maps and summary (default: results/ next to the project file)")
    p.add_argument("--rail", action="append", help="solve only this net (repeatable)")
    p.add_argument("--no-maps", action="store_true", help="skip the PNG maps")
    p.add_argument("-v", "--verbose", action="store_true", help="show the engine's progress")
    p.add_argument("--json", action="store_true",
                   help="print a JSON summary on stdout instead of the report (for scripts and agents)")
    p.add_argument("--top", type=int, default=5, metavar="N",
                   help="current-crowding spots and vias listed per rail, each (default: 5; every "
                        "load is always listed)")
    p.add_argument("--html", nargs="?", const="", default=None, metavar="PATH",
                   help="also write an offline HTML report (default path: <out>/<project>_report.html)")
    p.add_argument("--open", action="store_true", help="open the HTML report in the browser (implies --html)")
    p.add_argument("--no-board-fields", action="store_true",
                   help="ignore the board's KiCad footprint fields (PI_RAIL, PI_SOURCE, PI_LOAD, ...), "
                        "as use_board_fields: false in the project file does")
    p.add_argument("--mesher", metavar="{triangle,rust}",
                   help=MESHER_HELP)
    p.set_defaults(func=_cmd_solve)
    # Power tree (Task 7): every rail and ground solved together; replaces the command run.
    p.add_argument("--tree", action="store_const", dest="func", const=_cmd_solve_tree,
                   help="solve the whole power tree: rails and grounds together, regulator input "
                        "currents, ground return (prints VRM, load and group tables)")
    p.add_argument("--thermal", action="store_true",
                   help="the power tree with the board temperature (electro-thermal; implies --tree; "
                        "writes a temperature map per copper layer)")
    p.add_argument("--probe", action="append", metavar="LAYER@X,Y",
                   help="with --tree: the group, voltage and drop (or ground rise) at this point, mm "
                        "in KiCad's frame, e.g. B.Cu@97.5,1.0 (repeatable; in the JSON as probes)")
    p.add_argument("--reference", metavar="PART|REF.PAD[,...]",
                   help="with --tree: show the voltages from 0 V at this part's ground pins (U1) or "
                        "at these pads (R12.2,NT1.*); a display shift, every verdict stays from the "
                        "solve's 0 V (replaces the project's tree: reference)")
    p.add_argument("--split", action="store_true",
                   help="with --tree: also print each drop segment by segment (regulation, each "
                        "net's copper, each link, the ground) and each net's range, entry and losses; "
                        "shown, never judged (the JSON always holds them)")

    p = sub.add_parser("mcp", help="run the MCP server for AI agents (stdio; see README)")
    p.add_argument("--out", help="folder for maps, one session-... subfolder per run "
                                 "(default: a new folder under the system temp directory)")
    p.add_argument("--log-file", help="write the server log to this file (default: stderr)")
    p.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                   help="server log level (default: INFO)")
    p.add_argument("--max-results", type=int, default=8,
                   help="solved results kept in memory with their fields (default: 8)")
    p.add_argument("--max-result-mb", type=float, default=2048,
                   help="memory bound for kept results, MB (default: 2048)")
    p.set_defaults(func=_cmd_mcp)

    p = sub.add_parser("ac", help="AC PDN impedance |Z|(f) at the project's probes (CSV + PNG)",
                       epilog=EXIT_CODES)
    p.add_argument("project")
    p.add_argument("--out",
                   help="folder for CSV, PNG and summary (default: results/ next to the project file)")
    p.add_argument("--rail", action="append",
                   help="solve only this rail (repeatable; default: every rail with a probe)")
    p.add_argument("--no-board-fields", action="store_true",
                   help="ignore the board's KiCad footprint fields (PI_*)")
    p.add_argument("-v", "--verbose", action="store_true", help="show the engine's progress")
    p.add_argument("--json", action="store_true",
                   help="print a JSON summary on stdout (for scripts and agents)")
    p.add_argument("--html", nargs="?", const="", default=None, metavar="PATH",
                   help="also write an offline HTML page of the impedance (default path: "
                        "<out>/<project>_ac_report.html)")
    p.add_argument("--mesher", metavar="{triangle,rust}",
                   help=MESHER_HELP)
    p.set_defaults(func=_cmd_ac)

    p = sub.add_parser("noise", help="DC-DC ripple and coupled noise of the project's aggressors",
                       epilog=EXIT_CODES)
    p.add_argument("project")
    p.add_argument("--aggressor", action="append",
                   help="solve only this aggressor (repeatable; default: every one)")
    p.add_argument("--out",
                   help="folder for CSV, PNG and summary (default: results/ next to the project file)")
    p.add_argument("--no-board-fields", action="store_true",
                   help="ignore the board's KiCad footprint fields (PI_*)")
    p.add_argument("--html", nargs="?", const="", default=None, metavar="PATH",
                   help="also write an offline HTML page of the ripple and noise (default path: "
                        "<out>/<project>_noise_report.html)")
    p.add_argument("-v", "--verbose", action="store_true", help="show the engine's progress")
    p.add_argument("--json", action="store_true",
                   help="print a JSON summary on stdout (for scripts and agents)")
    p.add_argument("--mesher", metavar="{triangle,rust}",
                   help=MESHER_HELP)
    p.set_defaults(func=_cmd_noise)

    p = sub.add_parser("tolerance", help="each load's tolerance stack-up: DC drop and accuracy, ripple, "
                                         "transient", epilog=EXIT_CODES)
    p.add_argument("project")
    p.add_argument("--skip-ac", action="store_true",
                   help="no AC solve: KiPI's transient estimate (shown, never judged) is left out")
    p.add_argument("--skip-noise", action="store_true",
                   help="no noise solve: the ripple of the aggressors is left missing (not judged)")
    p.add_argument("--out",
                   help="folder for the CSV and summary (default: results/ next to the project file)")
    p.add_argument("--no-board-fields", action="store_true",
                   help="ignore the board's KiCad footprint fields (PI_*)")
    p.add_argument("--html", nargs="?", const="", default=None, metavar="PATH",
                   help="also write an offline HTML page of the stack-up (default path: "
                        "<out>/<project>_tolerance_report.html)")
    p.add_argument("-v", "--verbose", action="store_true", help="show the engines' progress")
    p.add_argument("--json", action="store_true",
                   help="print a JSON summary on stdout (for scripts and agents)")
    p.add_argument("--mesher", metavar="{triangle,rust}",
                   help=MESHER_HELP)
    p.set_defaults(func=_cmd_tolerance)

    p = sub.add_parser("thermal-transient", help="the board's temperature over time: the project's load "
                                                 "states in sequence", epilog=EXIT_CODES)
    p.add_argument("project")
    p.add_argument("--timeline", action="append", metavar="NAME",
                   help="solve only this timeline (repeatable; default: all)")
    p.add_argument("--dt", type=float, metavar="S",
                   help="the time step in seconds, instead of the project's dt_s (half of it shows how much "
                        "the result depends on it)")
    p.add_argument("--out", help="folder for the CSVs, PNGs and summary (default: results/ next to the "
                                 "project file)")
    p.add_argument("--no-maps", action="store_true", help="no PNG map of the saved instants")
    p.add_argument("--top", type=int, default=10, metavar="N",
                   help="how many parts to list per timeline, the hottest first (default 10; one with a "
                        "limit always is)")
    p.add_argument("--confirm-large", action="store_true",
                   help="solve even when the estimate is over this machine's memory")
    p.add_argument("--no-board-fields", action="store_true",
                   help="ignore the board's KiCad footprint fields (PI_*)")
    p.add_argument("--html", nargs="?", const="", default=None, metavar="PATH",
                   help="also write an offline HTML page (default path: "
                        "<out>/<project>_thermal_transient_report.html)")
    p.add_argument("-v", "--verbose", action="store_true", help="show the engines' progress")
    p.add_argument("--json", action="store_true",
                   help="print a JSON summary on stdout (for scripts and agents)")
    p.add_argument("--mesher", metavar="{triangle,rust}", help=MESHER_HELP)
    p.set_defaults(func=_cmd_thermal_transient)

    p = sub.add_parser("si", help="signal integrity: propose a channel, extract its lines, solve, "
                                  "sweep and export it, crosstalk and differential pairs (0.7), manage "
                                  "the IBIS library")
    si = p.add_subparsers(dest="si_command")
    p.set_defaults(func=_cmd_si_usage, si_parser=p)
    _add_si_ibis_parsers(si)                     # si ibis import|list|library (3.5), inspect (3.4)
    q = si.add_parser("propose",help="the channel of a net or driver pin, and the project entry to paste")
    q.add_argument("board", help="a board file (.kicad_pcb, ...)")
    q.add_argument("--net", help="the channel's start net")
    q.add_argument("--driver", metavar="REF.PIN",
                   help="the driver pin (e.g. U1.1): its net starts the channel")
    q.add_argument("--window-mm", type=float, metavar="W",
                   help="how far from the channel's copper reference candidates are looked for (mm; default: "
                        "30 x the nearest dielectric)")
    q.add_argument("--json", action="store_true",
                   help="print a JSON document on stdout (for scripts and agents)")
    q.set_defaults(func=_cmd_si_propose)
    q = si.add_parser("extract", help="the SI channels' line constants, each section's Z0 judged against the "
                                      "channel's limits, and the accuracy of their extraction",
                      epilog=SI_EXTRACT_EXIT_CODES)
    q.add_argument("project")
    q.add_argument("--channel", action="append", metavar="NAME", help="a channel to extract (default: all)")
    q.add_argument("--out",
                   help="folder for the CSVs, PNGs and summary (default: results/ next to the project)")
    q.add_argument("--workers", type=int, metavar="N",
                   help="processes for the cuts to solve (default: 1 in the app, else the CPUs but one, at "
                        "most 6, fewer when the memory budget holds fewer solves of the largest cut; one "
                        "for a channel with few cuts)")
    level = q.add_mutually_exclusive_group()
    level.add_argument("--quick", action="store_true",
                       help="the quick level: a 4h and a 2h solve per section, no extrapolation, box check "
                            "or skin factor; each Z0 and delay estimated from its 4h -> 2h change, within "
                            "the target when at most si.options.quick_error_pct (default 5 %%; flagged)")
    level.add_argument("--super-quick", action="store_true",
                       help="the super quick level: an 8h and a 4h solve per section at a fixed window, no "
                            "material ranges; indicative values only, no verdict (never exit 1); not with "
                            "--quick")
    level.add_argument("--target", type=float, metavar="PCT", default=None,
                       help="the accuracy target (5): rise-time cells of at most a tenth of the channel's "
                            "edge t_r (a single piece may be longer), each Z0 judged as its average +- its "
                            "stated error; a channel with no edge time runs the quick level and says so "
                            "(default: si.options.target_pct, else the full level)")
    level.add_argument("--full", dest="target", action="store_const", const=0,
                       help="the full level (the reference), even when the project sets "
                            "si.options.target_pct (as --target 0)")
    q.add_argument("-v", "--verbose", action="store_true", help="show each leg as it is extracted")
    q.add_argument("--json", action="store_true",
                   help="print a JSON summary on stdout (for scripts and agents)")
    q.set_defaults(func=_cmd_si_extract)
    q = si.add_parser("solve", help="the SI channels' transient: each probe measured, the receivers judged "
                                    "against their thresholds and the channel's limits",
                      epilog=SI_SOLVE_EXIT_CODES)
    q.add_argument("project")
    q.add_argument("--channel", action="append", metavar="NAME", help="a channel to solve (default: all)")
    q.add_argument("--out",
                   help="folder for the waveforms, PNGs and summary (default: results/ next to the project)")
    q.add_argument("--csv", metavar="PATH",
                   help="also write the verdict table (one row per item; a .csv file)")
    q.add_argument("--html", nargs="?", const="", default=None, metavar="PATH",
                   help="also write an offline HTML report (a .html or .htm file; default path: "
                        "<out>/<project>_si_report.html)")
    q.add_argument("--confirm-large", action="store_true",
                   help="solve even when the estimate exceeds this machine's memory or the run budget's "
                        "steps")
    q.add_argument("--workers", type=int, metavar="N",
                   help="processes for the cuts to solve (as si extract)")
    level = q.add_mutually_exclusive_group()
    level.add_argument("--quick", action="store_true",
                       help="the quick level: a 4h and a 2h solve per section, no extrapolation, box check "
                            "or skin factor; each Z0 and delay estimated from its 4h -> 2h change, within "
                            "the target when at most si.options.quick_error_pct (default 5 %%; flagged)")
    level.add_argument("--super-quick", action="store_true",
                       help="the super quick level: an 8h and a 4h solve per section at a fixed window, no "
                            "material ranges; indicative values only, no verdict (never exit 1); not with "
                            "--quick")
    level.add_argument("--target", type=float, metavar="PCT", default=None,
                       help="the accuracy target (5): rise-time cells of at most a tenth of the channel's "
                            "edge t_r (a single piece may be longer), each Z0 judged as its average +- its "
                            "stated error; a channel with no edge time runs the quick level and says so "
                            "(default: si.options.target_pct, else the full level)")
    level.add_argument("--full", dest="target", action="store_const", const=0,
                       help="the full level (the reference), even when the project sets "
                            "si.options.target_pct (as --target 0)")
    q.add_argument("-v", "--verbose", action="store_true", help="show each stage")
    q.add_argument("--json", action="store_true",
                   help="print the JSON document on stdout (for scripts and agents)")
    q.set_defaults(func=_cmd_si_solve)
    q = si.add_parser("export", help="one SI channel's built circuit as an ngspice netlist (never run by "
                                     "Coppernicus)")
    q.add_argument("project")
    q.add_argument("--spice", required=True, metavar="PATH",
                   help="the netlist file to write (.cir, .sp or .spice; replaced if it exists)")
    what = q.add_mutually_exclusive_group()
    what.add_argument("--channel", metavar="NAME", help="the channel (needed when the project has several)")
    what.add_argument("--group", metavar="NAME", help="a crosstalk group of si: crosstalk:")
    what.add_argument("--pair", metavar="NAME", help="a differential pair of si: pairs:")
    q.add_argument("--corner", default=None, help="the corner (default: typ for a channel with an IBIS end, "
                                                  "nominal for simple models)")
    q.add_argument("--confirm-large", action="store_true",
                   help="solve even when the estimate exceeds this machine's memory or the run budget's "
                        "steps")
    q.add_argument("--workers", type=int, metavar="N", help="processes for the cuts to solve")
    level = q.add_mutually_exclusive_group()
    level.add_argument("--target", type=float, metavar="PCT", default=None,
                       help="the accuracy target (5), as si solve's (default: si.options.target_pct, else "
                            "the full level)")
    level.add_argument("--full", dest="target", action="store_const", const=0,
                       help="the full level, even when the project sets si.options.target_pct (as "
                            "--target 0)")
    q.add_argument("-v", "--verbose", action="store_true", help="show each stage")
    q.add_argument("--json", action="store_true",
                   help="print the JSON document on stdout (for scripts and agents)")
    q.set_defaults(func=_cmd_si_export)
    q = si.add_parser("sweep", help="one SI channel solved per sweep value (IBIS corners, series R, driver "
                                    "buffers, receiver C load, stackup variants), one kind at a time around "
                                    "the nominal, and compared",
                      epilog=SI_SOLVE_EXIT_CODES)
    q.add_argument("project")
    q.add_argument("--channel", metavar="NAME", help="the channel (needed when the project has several)")
    q.add_argument("--kind", action="append", metavar="KIND",
                   help="a kind to sweep: corners, series_r_ohm, buffers, c_load_f or stackup_variants "
                        "(default: every kind the project defines for the channel; corners for a channel "
                        "with an IBIS end)")
    q.add_argument("--out",
                   help="folder for the CSVs, PNGs and summary (default: results/ next to the project)")
    q.add_argument("--csv", metavar="PATH",
                   help="also write the verdict table (one row per item and run; a .csv file)")
    q.add_argument("--html", nargs="?", const="", default=None, metavar="PATH",
                   help="also write an offline HTML report (a .html or .htm file; default path: "
                        "<out>/<project>_<channel>_si_sweep_report.html)")
    q.add_argument("--confirm-large", action="store_true",
                   help="solve even when a run's estimate (its first pair, as si solve's channel) exceeds "
                        "this machine's memory or the run budget's steps; the sweep's totals are never "
                        "refused")
    q.add_argument("--workers", type=int, metavar="N", help="processes for the cuts to solve")
    level = q.add_mutually_exclusive_group()
    level.add_argument("--quick", action="store_true",
                       help="the quick level: a 4h and a 2h solve per section, no extrapolation, box check "
                            "or skin factor; each Z0 and delay estimated from its 4h -> 2h change, within "
                            "the target when at most si.options.quick_error_pct (default 5 %%; flagged)")
    level.add_argument("--super-quick", action="store_true",
                       help="the super quick level: an 8h and a 4h solve per section at a fixed window, no "
                            "material ranges; indicative values only, no verdict (never exit 1); not with "
                            "--quick")
    level.add_argument("--target", type=float, metavar="PCT", default=None,
                       help="the accuracy target (5): rise-time cells of at most a tenth of the channel's "
                            "edge t_r (a single piece may be longer), each Z0 judged as its average +- its "
                            "stated error; a channel with no edge time runs the quick level and says so "
                            "(default: si.options.target_pct, else the full level)")
    level.add_argument("--full", dest="target", action="store_const", const=0,
                       help="the full level (the reference), even when the project sets "
                            "si.options.target_pct (as --target 0)")
    q.add_argument("-v", "--verbose", action="store_true", help="show each run and stage")
    q.add_argument("--json", action="store_true",
                   help="print the JSON document on stdout (for scripts and agents)")
    q.set_defaults(func=_cmd_si_sweep)
    _add_si_coupled_parsers(si)
    return ap


def _add_si_coupled_parsers(si) -> None:
    """``si crosstalk`` and ``si pair`` (0.7)."""
    levels = (" Levels: full (the default), --quick and --super-quick; there is no accuracy target "
              "(the 5 % target of si solve is refused here).")
    for name, func, item, flag, helped, item_help, flag_help in (
            ("crosstalk", _cmd_si_crosstalk, "--group", "--find-only",
             "the noise neighbouring lines couple into a victim line, for each si: crosstalk: group",
             "the group to run (default: all)",
             "find and rank the neighbours only: no transient, nothing judged"),
            ("pair", _cmd_si_pair, "--pair", "--extract-only",
             "differential pairs: Zdiff, Zcm, skew and waveforms, for each si: pairs: entry",
             "the pair to run (default: all)", "the line constants only: no transient")):
        q = si.add_parser(name, help=helped, description=helped[0].upper() + helped[1:] + "." + levels,
                          epilog=SI_SOLVE_EXIT_CODES)
        q.add_argument("project")
        q.add_argument(item, metavar="NAME", help=item_help)
        q.add_argument(flag, action="store_true", help=flag_help)
        q.add_argument("--out",
                       help="folder for the CSVs, PNGs and summary (default: results/ next to the project)")
        q.add_argument("--html", nargs="?", const="", default=None, metavar="PATH",
                       help="also write an offline HTML report (a .html or .htm file; default path: "
                            f"<out>/<project>_si_{name}_report.html)")
        q.add_argument("--confirm-large", action="store_true",
                       help="solve even when the estimate exceeds this machine's memory or the run "
                            "budget's steps")
        q.add_argument("--workers", type=int, metavar="N",
                       help="processes for the cuts to solve (as si extract)")
        level = q.add_mutually_exclusive_group()
        level.add_argument("--quick", action="store_true",
                           help="the quick level: coarser solves, a pessimistic estimated error")
        level.add_argument("--super-quick", action="store_true",
                           help="the super quick level: indicative values only, no verdict; not with --quick")
        q.add_argument("-v", "--verbose", action="store_true", help="show each stage")
        q.add_argument("--json", action="store_true",
                       help="print the JSON document on stdout (for scripts and agents)")
        q.set_defaults(func=func)


def _utf8_output() -> None:
    """Reports and JSON hold Ω, ρ, µ, ≤...: write stdout and stderr as UTF-8 even where the
    locale says otherwise (Windows pipes and files default to cp1252 and would fail)."""
    for stream in (sys.stdout, sys.stderr):
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        if encoding != "utf8" and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):        # a stream that cannot change: leave it
                pass


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if not getattr(args, "func", None):
        args = build_parser().parse_args(["gui", *(argv or [])])
    args.func = _cmd_solve_tree if getattr(args, "thermal", False) else args.func
    if args.command != "mcp":                    # under MCP, stdout belongs to the SDK
        _utf8_output()
    from coppernicus.engine import EngineError
    from coppernicus.project import ProjectError
    from coppernicus.triangle_standin import TriangleNotInstalled
    try:
        if not hasattr(args, "mesher"):
            return args.func(args)
        from coppernicus.engine.meshing import session as meshing
        args.mesher_name, args.mesher_fallback = meshing.choose(args.mesher, _project_mesher(args.project))
        _fetch_triangle_if_chosen(args.mesher_name)
        try:
            with meshing.using(args.mesher_name):    # the whole command: its estimates and solves
                return args.func(args)
        except meshing.MesherUnavailable as e:
            return _fail(args, "mesher_unavailable", e.message, e.hint)
    except (EngineError, ProjectError, FileNotFoundError) as e:
        code = ("invalid_project" if isinstance(e, ProjectError) else
                "file_not_found" if isinstance(e, FileNotFoundError) else "solve_failed")
        return _fail(args, code, str(e))
    except TriangleNotInstalled as e:            # KiPI's own mesher, and only the stand-in here
        code = _fail(args, e.code, e.message, e.hint)
        print(f"  {e.hint}", file=sys.stderr)
        return code
    except Exception as e:
        # A bug. Never let it exit 1, which means "a limit was exceeded" (CI reads the code).
        if getattr(args, "verbose", False):
            traceback.print_exc(file=sys.stderr)
        return _fail(args, "internal_error", f"{type(e).__name__}: {e}",
                     "this is a bug in Coppernicus: please report it with the command you ran",
                     prefix="internal error: ")


def _fetch_triangle_if_chosen(name: str) -> None:
    """In the packaged app, which fetches Triangle only when it is chosen
    (:func:`coppernicus.bootstrap_triangle.fetch_for_mesher`): download it now, with lines on
    stderr, when the command meshes with it and only the stand-in is here. A fetch that fails
    leaves the stand-in: the mesher check then says what to do (``mesher_unavailable``)."""
    from coppernicus import bootstrap_triangle as bt
    if name != bt.PACKAGE or not bt.frozen():
        return
    try:
        bt.fetch_for_mesher(name, gui=False, stream=sys.stderr)
    except (bt.BootstrapError, OSError) as e:
        print(f"warning: the Triangle mesher could not be downloaded: {e}", file=sys.stderr)


def _project_mesher(path) -> Optional[str]:
    """The project file's ``settings.mesher``, or None (no file, or one the command itself will
    refuse with its own error)."""
    from coppernicus.project import Project
    try:
        return Project.load(path).settings.mesher
    except Exception:                    # the command reports a bad project file itself
        return None


def _fail(args, code: str, message: str, hint: str = "", prefix: str = "") -> int:
    """Exit 2 with a one-line error on stderr and, under --json, the error document on stdout."""
    if getattr(args, "json", False):
        _print_json({"error": {"code": code, "message": message, "hint": hint}})
    print(f"error: {prefix}{message}".replace("\n", " "), file=sys.stderr)
    return EXIT_ERROR
